/* Platform services used by the full-screen Vulkan player. The guest reads
 * the DualSense through hle_pad.c. The console does not create a desktop HWND. */
#include <windows.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "frame_profile.h"

void *gfx_window_handle(void) { return NULL; }
int gfx_window_focused(void) { return 1; }
long gfx_take_hotkeys(void) { return 0; }
SHORT GetAsyncKeyState(int key) { (void)key; return 0; }

void GetSystemInfo(SYSTEM_INFO *info) {
    memset(info, 0, sizeof *info);
    long cpus = sysconf(_SC_NPROCESSORS_ONLN);
    info->dwPageSize = 0x1000;  /* The guest write watch reports 4 KiB pages. */
    info->dwAllocationGranularity = 0x10000;
    info->dwNumberOfProcessors = cpus > 0 ? (DWORD)cpus : 1;
    info->lpMinimumApplicationAddress = (void *)0x10000;
    info->lpMaximumApplicationAddress = (void *)0x7fffffffffffULL;
}

extern char __ehdr_start[];
HMODULE GetModuleHandleW(LPCWSTR name) { return name ? NULL : (HMODULE)__ehdr_start; }

/* The PS5 build does not use Linux's procfs sampler. Track actual presentation
 * intervals when the player asks for its frame profile. */
static pthread_mutex_t profile_lock = PTHREAD_MUTEX_INITIALIZER;
static double profile_begin, profile_end, previous_frame, max_interval;
static unsigned profile_frames;
static double seconds_now(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + 1.e-9 * ts.tv_nsec;
}
void profile_start(double seconds) {
    if (seconds <= 0) return;
    pthread_mutex_lock(&profile_lock);
    previous_frame = profile_begin = seconds_now();
    profile_end = profile_begin + seconds;
    max_interval = 0;
    profile_frames = 0;
    pthread_mutex_unlock(&profile_lock);
}
void hitch_present(void) {
    ps5_frame_profile_sample(PS5_PRESENT_THREAD, 0);
    pthread_mutex_lock(&profile_lock);
    if (profile_end) {
        double now = seconds_now(), delta = now - previous_frame;
        if (delta > max_interval) max_interval = delta;
        previous_frame = now;
        ++profile_frames;
        if (now >= profile_end) {
            fprintf(stderr, "[profile] %u presents in %.3f seconds, longest interval %.2f ms\n",
                    profile_frames, now - profile_begin, 1000 * max_interval);
            profile_end = 0;
        }
    }
    pthread_mutex_unlock(&profile_lock);
}

/* Sample each clock on its owning thread. A status report only reads the counters,
 * so it never suspends the game or takes a renderer or scheduler lock. */
static int frame_profile_on;
static uint64_t fight_frame_ends, missed_refreshes, fighter_lines;
static uint64_t thread_cpu_ns[PS5_FRAME_THREADS], command_wall_ns;
static uint64_t largest_present_ns;
static unsigned cpu_clock_available[PS5_FRAME_THREADS];
enum { INTERVAL_BUCKETS = 101 };
static unsigned frame_intervals[INTERVAL_BUCKETS];
enum { PROFILE_FIGHT_WORK = 6 };
struct FightWorkTimer { uint64_t start, elapsed, calls; };
static _Thread_local struct FightWorkTimer fight_work[PS5_FIGHT_WORK_COUNT];
static _Thread_local int timing_game_thread;
static uint64_t work_report_ns[PS5_FIGHT_WORK_COUNT], work_report_calls[PS5_FIGHT_WORK_COUNT];

void ps5_frame_profile_start(void) {
    FILE *marker = fopen("/data/opensmash/performance.enabled", "r");
    if (!marker) return;
    char mode[40] = {0};
    (void)fgets(mode, sizeof mode, marker);
    fclose(marker);
    mode[strcspn(mode, "\r\n")] = 0;
    int setting = 1;
    if (!strcmp(mode, "compare-texture-descriptors")) setting = 2;
    if (!strcmp(mode, "compare-texture-samples")) setting = 3;
    if (!strcmp(mode, "compare-write-blocks")) setting = 4;
    if (!strcmp(mode, "compare-guest-reads")) setting = 5;
    if (!strcmp(mode, "profile-fight-work")) setting = PROFILE_FIGHT_WORK;
    __atomic_store_n(&frame_profile_on, setting, __ATOMIC_RELEASE);
}

int ps5_compare_descriptor_cache(void) {
    return __atomic_load_n(&frame_profile_on, __ATOMIC_ACQUIRE) == 2;
}

int ps5_compare_texture_samples(void) {
    return __atomic_load_n(&frame_profile_on, __ATOMIC_ACQUIRE) == 3;
}

int ps5_compare_write_blocks(void) {
    return __atomic_load_n(&frame_profile_on, __ATOMIC_ACQUIRE) == 4;
}

int ps5_frame_profile_enabled(void) {
    return __atomic_load_n(&frame_profile_on, __ATOMIC_ACQUIRE) != 0;
}

void ps5_frame_profile_refresh(uint64_t missed) {
    __atomic_fetch_add(&fight_frame_ends, 1, __ATOMIC_RELAXED);
    __atomic_fetch_add(&missed_refreshes, missed, __ATOMIC_RELAXED);
}

void ps5_frame_profile_fighter_line(void) {
    __atomic_fetch_add(&fighter_lines, 1, __ATOMIC_RELAXED);
}

int game_fight_on(void);
/* Each timer measures its outermost call on the thread that ends battle frames.
 * The two categories are inclusive. A nested collector can appear in both. */
void ps5_time_fight_work(enum Ps5FightWork work, struct Cpu *cpu, void (*run)(struct Cpu *)) {
    if (__atomic_load_n(&frame_profile_on, __ATOMIC_RELAXED) != PROFILE_FIGHT_WORK || !timing_game_thread) {
        run(cpu);
        return;
    }
    struct FightWorkTimer *timer = &fight_work[work];
    struct timespec t;
    if (timer->start || clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) != 0) {
        run(cpu);
        return;
    }
    timer->start = (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
    timer->calls++;
    run(cpu);
    if (timer->start && clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) == 0) {
        uint64_t now = (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
        if (now >= timer->start) timer->elapsed += now - timer->start;
    }
    timer->start = 0;
}

void ps5_frame_profile_sample(enum Ps5FrameThread role, uint64_t command_ns) {
    int mode = __atomic_load_n(&frame_profile_on, __ATOMIC_ACQUIRE);
    if (!mode) return;
    static _Thread_local uint64_t previous_cpu[PS5_FRAME_THREADS], previous_wall[PS5_FRAME_THREADS];
    struct timespec t;
    double cpu_ms = -1;
    uint64_t frame_work[PS5_FIGHT_WORK_COUNT] = {0};
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) == 0) {
        uint64_t now = (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
        if (previous_cpu[role] && now >= previous_cpu[role]) {
            uint64_t cpu = now - previous_cpu[role];
            __atomic_fetch_add(&thread_cpu_ns[role], cpu, __ATOMIC_RELAXED);
            cpu_ms = cpu / 1e6;
        }
        previous_cpu[role] = now;
        __atomic_store_n(&cpu_clock_available[role], 1, __ATOMIC_RELAXED);
        if (role == PS5_GAME_THREAD && mode == PROFILE_FIGHT_WORK) {
            timing_game_thread = game_fight_on();
            for (unsigned i = 0; i < PS5_FIGHT_WORK_COUNT; ++i) {
                struct FightWorkTimer *timer = &fight_work[i];
                if (timer->start && now >= timer->start) {
                    timer->elapsed += now - timer->start;
                    timer->start = timing_game_thread ? now : 0;
                }
                frame_work[i] = timer->elapsed;
                __atomic_fetch_add(&work_report_ns[i], timer->elapsed, __ATOMIC_RELAXED);
                __atomic_fetch_add(&work_report_calls[i], timer->calls, __ATOMIC_RELAXED);
                timer->elapsed = timer->calls = 0;
            }
        }
    }
    if (role == PS5_COMMAND_THREAD)
        __atomic_fetch_add(&command_wall_ns, command_ns, __ATOMIC_RELAXED);
    if ((role == PS5_PRESENT_THREAD || role == PS5_GAME_THREAD) && clock_gettime(CLOCK_MONOTONIC, &t) == 0) {
        uint64_t now = (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
        uint64_t previous = previous_wall[role];
        previous_wall[role] = now;
        if (previous && now >= previous) {
            uint64_t gap = now - previous;
            if (role == PS5_GAME_THREAD) {
                if (gap >= 250000000 && game_fight_on()) {
                    fprintf(stderr, "[ps5-perf] Slow fight frame: %.2f ms elapsed, %.2f ms game-thread CPU\n",
                            gap / 1e6, cpu_ms);
                    if (mode == PROFILE_FIGHT_WORK)
                        fprintf(stderr, "[ps5-perf] Slow frame work: battle task tree %.2f ms, Lua collector %.2f ms (inclusive CPU)\n",
                                frame_work[PS5_BATTLE_TASKS] / 1e6, frame_work[PS5_LUA_GC] / 1e6);
                }
                return;
            }
            uint64_t ms = gap / 1000000;
            unsigned bin = ms < INTERVAL_BUCKETS ? (unsigned)ms : INTERVAL_BUCKETS - 1;
            __atomic_fetch_add(&frame_intervals[bin], 1, __ATOMIC_RELAXED);
            uint64_t maximum = __atomic_load_n(&largest_present_ns, __ATOMIC_RELAXED);
            while (gap > maximum && !__atomic_compare_exchange_n(&largest_present_ns, &maximum, gap,
                    0, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {}
        }
    }
}

void ps5_frame_profile_report(uint64_t frames) {
    if (!__atomic_load_n(&frame_profile_on, __ATOMIC_ACQUIRE)) return;
    ps5_vk_profile_report();
    extern unsigned long long ssu_index_lookups(void) __attribute__((weak));
    if (ssu_index_lookups)
        fprintf(stderr, "[ps5-perf] Local frame lookups %llu\n", ssu_index_lookups());
    static uint64_t last_frames, last_cpu[PS5_FRAME_THREADS], last_command_ns;
    static int started;
    uint64_t count = frames - last_frames;
    last_frames = frames;
    double cpu_ms[PS5_FRAME_THREADS];
    for (unsigned i = 0; i < PS5_FRAME_THREADS; ++i) {
        uint64_t now = __atomic_load_n(&thread_cpu_ns[i], __ATOMIC_RELAXED);
        cpu_ms[i] = count && __atomic_load_n(&cpu_clock_available[i], __ATOMIC_RELAXED)
                  ? (double)(now - last_cpu[i]) / (1e6 * count) : -1.0;
        last_cpu[i] = now;
    }
    uint64_t now = __atomic_load_n(&command_wall_ns, __ATOMIC_RELAXED);
    double command_ms = count ? (double)(now - last_command_ns) / (1e6 * count) : 0;
    last_command_ns = now;
    unsigned bins[INTERVAL_BUCKETS], total = 0, sum = 0, p50 = 0, p95 = 0;
    for (unsigned i = 0; i < INTERVAL_BUCKETS; ++i) {
        bins[i] = __atomic_exchange_n(&frame_intervals[i], 0, __ATOMIC_RELAXED);
        total += bins[i];
    }
    for (unsigned i = 0; i < INTERVAL_BUCKETS && total; ++i) {
        if (sum < (total + 1) / 2) p50 = i;
        if (sum < (total * 95 + 99) / 100) p95 = i;
        sum += bins[i];
    }
    double worst_ms = __atomic_exchange_n(&largest_present_ns, 0, __ATOMIC_RELAXED) / 1e6;
    uint64_t fight_ends = __atomic_exchange_n(&fight_frame_ends, 0, __ATOMIC_RELAXED);
    uint64_t late = __atomic_exchange_n(&missed_refreshes, 0, __ATOMIC_RELAXED);
    uint64_t lines = __atomic_exchange_n(&fighter_lines, 0, __ATOMIC_RELAXED);
    if (started && count && fight_ends)
        fprintf(stderr, "[ps5-perf] Fight timing: %llu presents, %llu game frame ends, %llu missed refreshes reported, "
                "%llu fighter updates\n", (unsigned long long)count, (unsigned long long)fight_ends,
                (unsigned long long)late, (unsigned long long)lines);
    if (__atomic_load_n(&frame_profile_on, __ATOMIC_ACQUIRE) == PROFILE_FIGHT_WORK) {
        uint64_t ns[PS5_FIGHT_WORK_COUNT], calls[PS5_FIGHT_WORK_COUNT];
        for (unsigned i = 0; i < PS5_FIGHT_WORK_COUNT; ++i) {
            ns[i] = __atomic_exchange_n(&work_report_ns[i], 0, __ATOMIC_RELAXED);
            calls[i] = __atomic_exchange_n(&work_report_calls[i], 0, __ATOMIC_RELAXED);
        }
        if (started && count && fight_ends)
            fprintf(stderr, "[ps5-perf] Battle work per present: task tree %.2f ms (%llu calls), Lua collector %.2f ms (%llu calls), inclusive game-thread CPU\n",
                    ns[PS5_BATTLE_TASKS] / (1e6 * count), (unsigned long long)calls[PS5_BATTLE_TASKS],
                    ns[PS5_LUA_GC] / (1e6 * count), (unsigned long long)calls[PS5_LUA_GC]);
    }
    if (started && count && total)
        fprintf(stderr, "[ps5-perf] %llu presents; ms/present: game-thread CPU %.2f, command-thread CPU %.2f, "
                "present-thread CPU %.2f, command job elapsed %.2f; present interval ms p50 %u, p95 %u, max %.2f "
                "(1 ms buckets, 100 = 100+, CPU -1 = unavailable), %u intervals at least 100 ms\n",
                (unsigned long long)count, cpu_ms[0], cpu_ms[1], cpu_ms[2], command_ms, p50, p95, worst_ms,
                bins[INTERVAL_BUCKETS - 1]);
    if (__atomic_load_n(&frame_profile_on, __ATOMIC_ACQUIRE) == 5) {
        static unsigned interval;
        static double previous_report;
        double report = seconds_now();
        /* ABBA balances the two implementations across a changing fight. */
        if (previous_report) fprintf(stderr, "[ps5-perf] Guest reads over %.3f s: %s\n", report - previous_report,
                             interval == 1 || interval == 2 ? "mask saved on each read" : "mask restored on fault");
        interval = (interval + 1) & 3;
        ps5_guest_reads_save_mask(interval == 1 || interval == 2);
        previous_report = report;
    }
    started = 1;
}
