/* Platform services used by the full-screen Vulkan player. The guest reads
 * the DualSense through hle_pad.c. The console does not create a desktop HWND. */
#include <windows.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "frame_profile.h"
#if defined(__PROSPERO__) && defined(SSU_TEST_FIGHT_PROFILE)
#define SSU_TRACE_TASKS 1
#include "battle_tasks.h"
#ifdef SSU_TEST_BATTLE_JOBS
#include "battle_jobs.h"
#endif
#endif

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
static uint64_t profile_steps[PS5_FRAME_THREADS];
static uint64_t largest_present_ns;
static unsigned cpu_clock_available[PS5_FRAME_THREADS];
enum { INTERVAL_BUCKETS = 101 };
static unsigned frame_intervals[INTERVAL_BUCKETS];
enum { PROFILE_FIGHT_WORK = 6 };
struct FightWorkTimer { uint64_t start, elapsed, calls; };
static _Thread_local struct FightWorkTimer fight_work[PS5_FIGHT_WORK_COUNT];
static _Thread_local int timing_game_thread;
static _Thread_local uint64_t peak_step_ns, unmap_ns;
static uint64_t refresh_samples, refresh_requests, refresh_saved;
uint64_t ps5_watch_faults, ps5_watch_contended;
struct SlowGame {
    uint64_t gap, steps, battle, peak, control, drain, faults, contention;
    double cpu_ms;
};
static struct SlowGame slow_game;
static pthread_mutex_t slow_lock = PTHREAD_MUTEX_INITIALIZER;
#ifdef SSU_TRACE_TASKS
extern uint32_t ps5_battle_class(struct Cpu *);
extern uint64_t ps5_battle_stack(struct Cpu *);
extern uint64_t rt_clock_ns(void);
static _Thread_local struct TaskWalk walk;
static _Thread_local uint64_t battle_root_sp, clock_cost_ns;
struct TaskFrame {
    struct TaskPeak peak;
    uint64_t groups[7];
    unsigned reads, bypass, group_active, unwound;
    uint64_t clock_ns;
};
static _Thread_local struct TaskFrame task_frame;
static struct TaskFrame slow_tasks;
static uint64_t parameter_reads, parameter_bypass;
#ifdef SSU_TEST_BATTLE_JOBS
static _Thread_local struct JobWalk jobs;
static _Thread_local struct JobFrame frame_jobs;
static struct JobFrame slow_jobs;
static struct JobSample job_bands[JOB_BANDS], longest_update;
static unsigned job_rejected, job_missed;
static uint64_t job_clock;

void ps5_time_job(struct Cpu *cpu, void (*run)(struct Cpu *), unsigned site, uint32_t target) {
    if (!timing_game_thread || !walk.depth || jobs.lost) {
        run(cpu);
        return;
    }
    struct JobVisit v = job_enter(&jobs, site, rt_clock_ns());
    run(cpu);
    job_end(&jobs, v, site, target, rt_clock_ns());
}

/* Only merge complete roots. A nonlocal unwind can bypass one or more
 * returns, in which case none of that root enters the comparison. */
static void finish_jobs(uint64_t cpu, int peak, uint64_t ordinal) {
    int ok = !walk.lost && !walk.depth && job_finish(&jobs, walk.children, cpu);
    job_frame_put(&frame_jobs, ok ? &jobs.data : NULL, ordinal, peak);
    if (pthread_mutex_trylock(&slow_lock)) {
        __atomic_fetch_add(&job_missed, 1, __ATOMIC_RELAXED);
        return;
    }
    if (ok) {
        job_merge(&job_bands[job_band(jobs.data.wall)], &jobs.data);
        job_keep_longest(&longest_update, &jobs.data);
    } else __atomic_fetch_add(&job_rejected, 1, __ATOMIC_RELAXED);
    job_clock = clock_cost_ns;
    pthread_mutex_unlock(&slow_lock);
}

static void report_job_band(const struct JobSample *s, unsigned band, uint64_t cost) {
    if (!s->roots) return;
    unsigned long long mask[JOB_WORDS];
    job_mask(s, mask);
    fprintf(stderr, "[ps5-perf] Job band %u roots %u wall %.3f cpu %.3f unassigned %.3f calls %u mask %llx%016llx%016llx%016llx%016llx%016llx%016llx clock %.3f lost-targets %u\n",
            band, s->roots, s->wall / 1e6, s->cpu / 1e6, (s->wall - s->covered) / 1e6,
            s->calls, mask[6], mask[5], mask[4], mask[3], mask[2], mask[1], mask[0],
            2.0 * s->calls * cost / 1e6, s->overflow);
    for (unsigned i = 0; i < JOB_SITES; ++i) {
        const struct JobRow *r = &s->site[i];
        if (!r->calls) continue;
        /* One compact numeric row per active site. Durations in ns. Both peaks are per invocation. */
        fprintf(stderr, "[ps5-perf] Job row %u %u %u %llu %llu %llu %x %u %u %u %u %llu %u %u %llu\n",
                band, i+1, r->calls, (unsigned long long)r->self, (unsigned long long)r->inclusive,
                (unsigned long long)r->longest, r->target, r->peak_at, r->reads, r->bypass, r->throws,
                (unsigned long long)r->exception_ns, r->waits, r->yields,
                (unsigned long long)r->longest_inclusive);
    }
    /* Keep even rare runtime destinations. The table has a fixed bound. */
    for (unsigned i = 0; i < JOB_TARGETS; ++i) {
        const struct JobTarget *t = &s->targets[i];
        if (!t->calls) continue;
        fprintf(stderr, "[ps5-perf] Job target %u %u %x %u %u %llu %llu %llu\n",
                band, t->site, t->target, t->parent, t->calls, (unsigned long long)t->self,
                (unsigned long long)t->inclusive, (unsigned long long)t->longest_inclusive);
    }
}
#endif

void ps5_parameter_read(int candidate) {
    if (!timing_game_thread) return;
    ++task_frame.reads;
    task_frame.bypass += !candidate;
    if (walk.depth) {
        ++walk.rows[walk.current].reads;
        walk.rows[walk.current].bypass += !candidate;
#ifdef SSU_TEST_BATTLE_JOBS
        struct JobRow *r = job_current(&jobs);
        if (r) { ++r->reads; r->bypass += !candidate; }
#endif
    }
}
void ps5_battle_wait(int yield_request) {
    if (!timing_game_thread || !walk.depth) return;
    if (yield_request) ++walk.rows[walk.current].yields;
    else ++walk.rows[walk.current].waits;
#ifdef SSU_TEST_BATTLE_JOBS
    struct JobRow *r = job_current(&jobs);
    if (r) {
        if (yield_request) ++r->yields;
        else ++r->waits;
    }
#endif
}
void ps5_time_presentation(struct Cpu *cpu, void (*run)(struct Cpu *), unsigned group) {
    if (!timing_game_thread || !group || group > 64 || (task_frame.group_active & group)) {
        run(cpu);
        return;
    }
    task_frame.group_active |= group;
    uint64_t begin = rt_clock_ns();
    run(cpu);
    uint64_t end = rt_clock_ns();
    if (end >= begin && (task_frame.group_active & group))
        task_frame.groups[__builtin_ctz(group)] += end - begin;
    task_frame.group_active &= ~group;
}
static void visit_task(struct Cpu *cpu, void (*run)(struct Cpu *)) {
    uint32_t offset = ps5_battle_class(cpu);
    struct TaskVisit visit = task_begin(&walk, offset, rt_clock_ns());
    run(cpu);
    task_end(&walk, visit, rt_clock_ns());
}

static void report_tasks(const struct TaskFrame *f) {
    const struct TaskPeak *p = &f->peak;
    fprintf(stderr, "[ps5-perf] Frame groups ms inclusive: camera %.2f UI %.2f lighting %.2f layers %.2f recorder %.2f resolution %.2f effects %.2f\n",
            f->groups[0]/1e6, f->groups[1]/1e6, f->groups[2]/1e6, f->groups[3]/1e6,
            f->groups[4]/1e6, f->groups[5]/1e6, f->groups[6]/1e6);
    fprintf(stderr, "[ps5-perf] Battle task coverage: %u interrupted roots, %.3f ms unassigned in peak, %llu ns per clock read\n",
            f->unwound, p->unattributed/1e6, (unsigned long long)f->clock_ns);
    if (!p->visits) return;
    fprintf(stderr, "[ps5-perf] Battle task peak: update %llu, %.3f ms wall, %u visits, %u classes, %u unknown, %u lost, frame parameters %u bypassed of %u\n",
            (unsigned long long)p->ordinal, p->wall/1e6, p->visits, p->classes, p->unknown, p->lost, f->bypass, f->reads);
    for (unsigned i = 0; i < TASK_TOP && p->top[i].calls; ++i) {
        const struct TaskRow *r = &p->top[i];
        fprintf(stderr, "[ps5-perf] Battle class +0x%x: %.3f ms self, %u calls, max %.3f ms at visit %u, params %u of %u bypassed, throws %u, yields %u, wait calls %u\n",
                r->offset, r->self/1e6, r->calls, r->longest/1e6, r->longest_visit, r->bypass, r->reads, r->throws, r->yields, r->waits);
    }
}
#endif

void ps5_refresh_charge(uint64_t requested, uint64_t allowed) {
    if (!__atomic_load_n(&frame_profile_on, __ATOMIC_RELAXED)) return;
    __atomic_fetch_add(&refresh_samples, 1, __ATOMIC_RELAXED);
    if (requested) __atomic_fetch_add(&refresh_requests, requested, __ATOMIC_RELAXED);
    if (requested > allowed) __atomic_fetch_add(&refresh_saved, requested - allowed, __ATOMIC_RELAXED);
}
void ps5_profile_unmap(uint64_t ns) {
    if (timing_game_thread) unmap_ns += ns;
}
static uint64_t work_report_ns[PS5_FIGHT_WORK_COUNT], work_report_calls[PS5_FIGHT_WORK_COUNT];

#ifdef SSU_TEST_FIGHT_PROFILE
/* Only aggregate durations on the game thread. No stack, exception payload,
 * addresses or names are collected. Count cleanup transfers independently. */
static _Thread_local uint64_t guest_started, landing_started;
static uint64_t guest_ns, native_ns, guest_transfers, native_landings;
static uint64_t throw_cpu_ns(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)) return 0;
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}
void ps5_throw_begin(void) {
#ifdef SSU_TRACE_TASKS
    if (timing_game_thread && walk.depth) ++walk.rows[walk.current].throws;
#ifdef SSU_TEST_BATTLE_JOBS
    if (timing_game_thread && walk.depth) {
        struct JobRow *r = job_current(&jobs);
        if (r) ++r->throws;
    }
#endif
#endif
    guest_started = timing_game_thread ? throw_cpu_ns() : 0;
}
void ps5_throw_transfer(uint64_t target_sp) {
    uint64_t now = timing_game_thread ? throw_cpu_ns() : 0;
#ifdef SSU_TRACE_TASKS
    /* A landing at or above the root caller on the descending guest stack
     * bypasses visit_task's epilogue. Close that sample here, so the next
     * update in the same picture is an independent root. */
    if (timing_game_thread && walk.depth && battle_root_sp && target_sp >= battle_root_sp) {
        struct FightWorkTimer *timer = &fight_work[PS5_BATTLE_TASKS];
        if (timer->start && now > timer->start) timer->elapsed += now - timer->start;
        timer->start = battle_root_sp = 0;
        ++task_frame.unwound;
        task_reset(&walk);
#ifdef SSU_TEST_BATTLE_JOBS
        __atomic_fetch_add(&job_rejected, 1, __ATOMIC_RELAXED);
        job_reset(&jobs);
#endif
    }
#else
    (void)target_sp;
#endif
    if (guest_started && now >= guest_started) {
#ifdef SSU_TEST_BATTLE_JOBS
        struct JobRow *r = job_current(&jobs);
        if (r) r->exception_ns += now - guest_started;
#endif
        __atomic_fetch_add(&guest_ns, now - guest_started, __ATOMIC_RELAXED);
        __atomic_fetch_add(&guest_transfers, 1, __ATOMIC_RELAXED);
    }
    guest_started = 0;
    landing_started = now;
}
void ps5_throw_landed(void) {
    if (!landing_started) return;
    uint64_t now = throw_cpu_ns();
    if (now >= landing_started) {
#ifdef SSU_TEST_BATTLE_JOBS
        struct JobRow *r = job_current(&jobs);
        if (r) r->exception_ns += now - landing_started;
#endif
        __atomic_fetch_add(&native_ns, now - landing_started, __ATOMIC_RELAXED);
        __atomic_fetch_add(&native_landings, 1, __ATOMIC_RELAXED);
    }
    landing_started = 0;
}
#endif

void ps5_frame_profile_start(void) {
    FILE *marker = fopen("/data/opensmash/performance.enabled", "r");
    if (!marker) {
#ifdef SSU_TEST_FIGHT_PROFILE
        __atomic_store_n(&frame_profile_on, PROFILE_FIGHT_WORK, __ATOMIC_RELEASE);
#elif defined(SSU_TEST_FRAME_TOTALS)
        /* Private performance comparisons need frame totals, without tracing
         * individual tasks, exceptions, plugin calls or parameter reads. */
        __atomic_store_n(&frame_profile_on, 1, __ATOMIC_RELEASE);
#endif
        return;
    }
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

/* Keep transition state independently of the 5 s reporter. These plain
 * counters are all the fault path needs. No guest reads or unwinding there. */
struct Ps5MatchMark ps5_match_mark;
#define MARK(field,v) __atomic_store_n(&ps5_match_mark.field, (v), __ATOMIC_RELAXED)
#define SEEN(field) __atomic_load_n(&ps5_match_mark.field, __ATOMIC_RELAXED)
void ps5_match_change(int active) {
    if (active) {
        MARK(frames,0); MARK(missed,0); MARK(after,0); MARK(roots,0);
        MARK(in_plugin,0); MARK(last_plugin,0);
        __atomic_add_fetch(&ps5_match_mark.round, 1u, __ATOMIC_RELAXED);
    }
    MARK(active, (unsigned)active);
    fprintf(stderr, "[ps5-perf] Round %u active=%u frames=%u missed=%u battle steps=%u\n",
            SEEN(round), SEEN(active), SEEN(frames), SEEN(missed), SEEN(roots));
}
void ps5_match_sample(int active, uint64_t missed) {
    if (active) {
        MARK(frames, SEEN(frames) + 1);
        MARK(missed, SEEN(missed) + (unsigned)missed);
    } else if (SEEN(round)) {
        MARK(after, SEEN(after) + 1);
    }
}
static _Thread_local uint64_t plugin_start, plugin_ns, plugin_count;
unsigned ps5_profile_plugin_begin(unsigned number) {
    if (!timing_game_thread) return UINT32_MAX;
    unsigned previous = SEEN(in_plugin);
    MARK(last_plugin, number);
    MARK(in_plugin, number);
    if (previous) return previous;
    plugin_start = 0;
    struct timespec t;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) == 0)
        plugin_start = (uint64_t)t.tv_sec * 1000000000ull + t.tv_nsec;
    return previous;
}
void ps5_profile_plugin_end(unsigned previous) {
    if (previous == UINT32_MAX) return;
    MARK(in_plugin, previous);
    if (previous) return;
    struct timespec t;
    if (plugin_start && clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) == 0) {
        uint64_t stop = (uint64_t)t.tv_sec * 1000000000ull + t.tv_nsec;
        if (stop >= plugin_start) { plugin_ns += stop - plugin_start; ++plugin_count; }
    }
    plugin_start = 0;
}
#undef MARK
#undef SEEN

void ps5_frame_profile_refresh(uint64_t missed) {
    __atomic_fetch_add(&fight_frame_ends, 1, __ATOMIC_RELAXED);
    __atomic_fetch_add(&missed_refreshes, missed, __ATOMIC_RELAXED);
}

void ps5_frame_profile_fighter_line(void) {
    __atomic_fetch_add(&fighter_lines, 1, __ATOMIC_RELAXED);
}

int game_fight_on(void);
static uint64_t fight_gaps[PS5_FRAME_THREADS];
static unsigned fight_low_tenths;
static unsigned display_empty, display_pending, display_late;
void ps5_display_late_frame(void) {
    __atomic_fetch_add(&display_late, 1, __ATOMIC_RELAXED);
}
static uint64_t display_wait_us;
void ps5_display_wait(int empty, int pending, uint64_t us) {
    if (!game_fight_on()) return;
    if (empty) __atomic_fetch_add(&display_empty, 1, __ATOMIC_RELAXED);
    if (pending) __atomic_fetch_add(&display_pending, 1, __ATOMIC_RELAXED);
    if (us) __atomic_fetch_add(&display_wait_us, us, __ATOMIC_RELAXED);
}

/* This timestamp comes from successful Vulkan presents. The earlier
 * hitch_present hook also runs on frames the renderer cannot submit. */
void ps5_present_interval(uint64_t ns) {
    static struct Ps5FpsWindow window;
    if (!game_fight_on()) {
        if (window.started) window = (struct Ps5FpsWindow){0};
        return;
    }
    if (window.started) ps5_record_gap(&fight_gaps[PS5_PRESENT_THREAD], ns);
    unsigned rate = ps5_fps_tenths(&window, ns);
    if (!rate) return;
    unsigned prev = __atomic_load_n(&fight_low_tenths, __ATOMIC_RELAXED);
    while ((!prev || rate < prev) && !__atomic_compare_exchange_n(&fight_low_tenths, &prev, rate,
            0, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {}
}

static void report_fight_gaps(void) {
    unsigned low = __atomic_exchange_n(&fight_low_tenths, 0, __ATOMIC_RELAXED);
    if (low)
        fprintf(stderr, "[ps5-perf] Fight FPS low (rolling 1 s) %u.%u\n", low / 10, low % 10);
    uint64_t g = __atomic_exchange_n(&fight_gaps[PS5_GAME_THREAD], 0, __ATOMIC_RELAXED);
    uint64_t c = __atomic_exchange_n(&fight_gaps[PS5_COMMAND_THREAD], 0, __ATOMIC_RELAXED);
    uint64_t p = __atomic_exchange_n(&fight_gaps[PS5_PRESENT_THREAD], 0, __ATOMIC_RELAXED);
    if (g || c || p)
        fprintf(stderr, "[ps5-perf] Fight pauses >=50 ms (count, max ms) game %u %.1f, command job %u %.1f, Vulkan present interval %u %.1f\n",
                (unsigned)(g >> 32), (uint32_t)g / 1000.0, (unsigned)(c >> 32), (uint32_t)c / 1000.0,
                (unsigned)(p >> 32), (uint32_t)p / 1000.0);
    unsigned empty = __atomic_exchange_n(&display_empty, 0, __ATOMIC_RELAXED);
    unsigned pending = __atomic_exchange_n(&display_pending, 0, __ATOMIC_RELAXED);
    uint64_t wait_us = __atomic_exchange_n(&display_wait_us, 0, __ATOMIC_RELAXED);
    unsigned late = __atomic_exchange_n(&display_late, 0, __ATOMIC_RELAXED);
    if (p || empty || pending || late)
        fprintf(stderr, "[ps5-perf] Fight refreshes: %u empty, %u still drawing, %.1f ms total readiness wait, %u late arrivals presented\n",
                empty, pending, wait_us / 1000.0, late);
}

/* Each timer measures its outermost call on the thread that ends battle frames.
 * Values are inclusive. Fighter control may run inside a battle task. */
void ps5_time_fight_work(enum Ps5FightWork work, struct Cpu *cpu, void (*run)(struct Cpu *)) {
    if (__atomic_load_n(&frame_profile_on, __ATOMIC_RELAXED) != PROFILE_FIGHT_WORK || !timing_game_thread) {
        run(cpu);
        return;
    }
    struct FightWorkTimer *timer = &fight_work[work];
#ifdef SSU_TRACE_TASKS
    if (work == PS5_BATTLE_TASKS && timer->start && walk.depth) {
        visit_task(cpu, run);
        return;
    }
#endif
    struct timespec t;
    if (timer->start || clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) != 0) {
        run(cpu);
        return;
    }
    timer->start = (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
    timer->calls++;
    if (work == PS5_BATTLE_TASKS)
        __atomic_add_fetch(&ps5_match_mark.roots, 1u, __ATOMIC_RELAXED);
#ifdef SSU_TRACE_TASKS
    if (work == PS5_BATTLE_TASKS) {
        task_reset(&walk);
#ifdef SSU_TEST_BATTLE_JOBS
        job_reset(&jobs);
#endif
        battle_root_sp = ps5_battle_stack(cpu);
        visit_task(cpu, run);
        battle_root_sp = 0;
    } else
#endif
    run(cpu);
    if (timer->start && clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) == 0) {
        uint64_t now = (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
        if (now >= timer->start) {
            uint64_t elapsed = now - timer->start;
            timer->elapsed += elapsed;
#ifdef SSU_TEST_BATTLE_JOBS
            if (work == PS5_BATTLE_TASKS) finish_jobs(elapsed, elapsed > peak_step_ns, timer->calls);
#endif
            if (work == PS5_BATTLE_TASKS && elapsed > peak_step_ns) {
                peak_step_ns = elapsed;
#ifdef SSU_TRACE_TASKS
                task_rank(&task_frame.peak, &walk, timer->calls);
#endif
            }
        }
    }
    timer->start = 0;
}

/* Attribute the longest slow submission to one job. A presenter can wait for
 * a fence too, so never charge another thread's wait to the queue worker. */
struct CommandSample { uint64_t elapsed, cpu, lock, fence, draw, dispatch, compile_wait, textures; };
static _Thread_local struct CommandSample job;
static struct CommandSample slowest;

static uint64_t command_cpu(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)) return UINT64_MAX;
    return (uint64_t)t.tv_sec * 1000000000ull + t.tv_nsec;
}
void ps5_command_begin(void) { job = (struct CommandSample){.cpu = command_cpu()}; }
void ps5_command_lock_wait(uint64_t ns) { job.lock += ns; }
void ps5_command_fence_wait(uint64_t ns) { job.fence += ns; }
void ps5_command_draw_time(uint64_t ns) { job.draw += ns; }
void ps5_command_dispatch_time(uint64_t ns) { job.dispatch += ns; }
void ps5_command_compile_wait(uint64_t ns) { job.compile_wait += ns; }
void ps5_command_texture_time(uint64_t ns) { job.textures += ns; }
static void slow_command(uint64_t ns) {
    uint64_t end = command_cpu();
    job.cpu = (end != UINT64_MAX && end >= job.cpu) ? end - job.cpu : UINT64_MAX;
    job.elapsed = ns;
    pthread_mutex_lock(&slow_lock);
    if (ns > slowest.elapsed) slowest = job;
    pthread_mutex_unlock(&slow_lock);
}
static void report_slow_command(void) {
    pthread_mutex_lock(&slow_lock);
    struct CommandSample peak = slowest;
    slowest = (struct CommandSample){0};
    pthread_mutex_unlock(&slow_lock);
    if (peak.elapsed) {
        /* Only numeric formats pass the console's privacy filter. */
        fprintf(stderr, "[ps5-perf] Longest command %.1f ms, CPU %.1f ms (-1 unavailable), renderer lock %.1f ms, GPU fences %.1f ms\n",
                peak.elapsed / 1e6, peak.cpu == UINT64_MAX ? -1.0 : peak.cpu / 1e6, peak.lock / 1e6, peak.fence / 1e6);
        fprintf(stderr, "[ps5-perf] Same command: draws %.1f ms (texture conversion %.1f), compute %.1f ms (compiler wait %.1f)\n",
                peak.draw / 1e6, peak.textures / 1e6, peak.dispatch / 1e6, peak.compile_wait / 1e6);
    }
}

void ps5_frame_profile_sample(enum Ps5FrameThread role, uint64_t command_ns) {
    if (role == PS5_GAME_THREAD) {
        static _Thread_local uint64_t previous_fight_ns;
        struct timespec stamp;
        if (game_fight_on() && !clock_gettime(CLOCK_MONOTONIC, &stamp)) {
            uint64_t now = (uint64_t)stamp.tv_sec * 1000000000ull + stamp.tv_nsec;
            if (previous_fight_ns && now > previous_fight_ns)
                ps5_record_gap(&fight_gaps[role], now - previous_fight_ns);
            previous_fight_ns = now;
        } else previous_fight_ns = 0;
    } else if (role == PS5_COMMAND_THREAD && command_ns >= 50000000ull && game_fight_on()) {
        ps5_record_gap(&fight_gaps[role], command_ns);
        slow_command(command_ns);
    }
    int mode = __atomic_load_n(&frame_profile_on, __ATOMIC_ACQUIRE);
    if (!mode) return;
    __atomic_add_fetch(&profile_steps[role], 1, __ATOMIC_RELAXED);
    static _Thread_local uint64_t previous_cpu[PS5_FRAME_THREADS], previous_wall[PS5_FRAME_THREADS];
    struct timespec t;
    double cpu_ms = -1;
    uint64_t steps = 0;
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
#ifdef SSU_TRACE_TASKS
            if (timing_game_thread && !clock_cost_ns) {
                uint64_t first = rt_clock_ns(), last = first;
                for (unsigned i = 0; i < 64; ++i) last = rt_clock_ns();
                clock_cost_ns = last > first ? (last - first + 63) / 64 : 1;
            }
            task_frame.clock_ns = clock_cost_ns;
#endif
#ifdef SSU_TEST_FIGHT_PROFILE
            guest_started = landing_started = 0;
#endif
            fight_work[PS5_LINE_PLUGIN].elapsed += plugin_ns;
            fight_work[PS5_LINE_PLUGIN].calls += plugin_count;
            plugin_ns = plugin_count = 0;
            for (unsigned i = 0; i < PS5_FIGHT_WORK_COUNT; ++i) {
                struct FightWorkTimer *timer = &fight_work[i];
#ifdef SSU_TRACE_TASKS
                /* An exception can unwind past an outer timer. Never keep a
                 * partial tree alive past its frame boundary. */
                if (i == PS5_BATTLE_TASKS && walk.depth) {
                    timer->start = battle_root_sp = 0;
                    ++task_frame.unwound;
                    task_reset(&walk);
#ifdef SSU_TEST_BATTLE_JOBS
                    __atomic_fetch_add(&job_rejected, 1, __ATOMIC_RELAXED);
                    job_reset(&jobs);
#endif
                }
#endif
                if (timer->start && now >= timer->start) {
                    timer->elapsed += now - timer->start;
                    timer->start = timing_game_thread ? now : 0;
                }
                frame_work[i] = timer->elapsed;
                if (i == PS5_BATTLE_TASKS) steps = timer->calls;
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
        if (role == PS5_GAME_THREAD) {
            static _Thread_local uint64_t prev_faults, prev_waits;
            uint64_t faults = __atomic_load_n(&ps5_watch_faults, __ATOMIC_RELAXED);
            uint64_t waits = __atomic_load_n(&ps5_watch_contended, __ATOMIC_RELAXED);
            /* Save the longest interval for the reporter. No per-frame I/O
             * or waiting on the reporter in the frame-end hook. */
            if (previous && now > previous && now - previous >= 33333333 && game_fight_on() &&
                !pthread_mutex_trylock(&slow_lock)) {
                if (now - previous > slow_game.gap) {
                    slow_game = (struct SlowGame){now - previous, steps, frame_work[PS5_BATTLE_TASKS],
                        peak_step_ns, frame_work[PS5_FIGHTER_CONTROL], unmap_ns,
                        faults - prev_faults, waits - prev_waits, cpu_ms};
#ifdef SSU_TRACE_TASKS
                    slow_tasks = task_frame;
#ifdef SSU_TEST_BATTLE_JOBS
                    job_frame_copy(&slow_jobs, &frame_jobs);
#endif
#endif
                }
                pthread_mutex_unlock(&slow_lock);
            }
#ifdef SSU_TRACE_TASKS
            __atomic_fetch_add(&parameter_reads, task_frame.reads, __ATOMIC_RELAXED);
            __atomic_fetch_add(&parameter_bypass, task_frame.bypass, __ATOMIC_RELAXED);
            task_frame = (struct TaskFrame){0};
#ifdef SSU_TEST_BATTLE_JOBS
            job_frame_reset(&frame_jobs);
#endif
#endif
            prev_faults = faults;
            prev_waits = waits;
            peak_step_ns = unmap_ns = 0;
            return;
        }
        if (previous && now >= previous) {
            uint64_t gap = now - previous;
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
    report_fight_gaps();
    report_slow_command();
    if (!__atomic_load_n(&frame_profile_on, __ATOMIC_ACQUIRE)) return;
#if defined(SSU_TRACE_TASKS) && defined(SSU_TEST_BATTLE_JOBS)
    /* Keep large snapshots off the app thread's stack. Only status
     * readers serialize here. The game never waits on this mutex. */
    static pthread_mutex_t report_lock = PTHREAD_MUTEX_INITIALIZER;
    static struct JobSample bands[JOB_BANDS], longest;
    static struct JobFrame frame;
    pthread_mutex_lock(&report_lock);
#endif
    pthread_mutex_lock(&slow_lock);
    struct SlowGame peak = slow_game;
#ifdef SSU_TRACE_TASKS
    struct TaskFrame tasks = slow_tasks;
#ifdef SSU_TEST_BATTLE_JOBS
    memcpy(bands, job_bands, sizeof job_bands);
    job_frame_copy(&frame, &slow_jobs);
    longest = longest_update;
    longest_update.roots = 0;
    memset(job_bands, 0, sizeof job_bands);
    job_frame_reset(&slow_jobs);
    unsigned rejected = __atomic_exchange_n(&job_rejected, 0, __ATOMIC_RELAXED);
    uint64_t cost = job_clock;
#endif
#endif
    slow_game = (struct SlowGame){0};
    pthread_mutex_unlock(&slow_lock);
#ifdef SSU_TRACE_TASKS
    unsigned long long reads = __atomic_exchange_n(&parameter_reads, 0, __ATOMIC_RELAXED);
    unsigned long long bypass = __atomic_exchange_n(&parameter_bypass, 0, __ATOMIC_RELAXED);
    if (reads) fprintf(stderr, "[ps5-perf] Parameter lookups: %llu bypassed of %llu game-thread reads\n", bypass, reads);
    if (peak.gap) report_tasks(&tasks);
#ifdef SSU_TEST_BATTLE_JOBS
    unsigned missed = __atomic_exchange_n(&job_missed, 0, __ATOMIC_RELAXED);
    if (rejected || missed || peak.gap || bands[0].roots || bands[1].roots || bands[2].roots) {
        fprintf(stderr, "[ps5-perf] Job coverage rejected %u missed %u clock-ns %llu\n",
                rejected, missed, (unsigned long long)cost);
        for (unsigned i = 0; i < JOB_BANDS; ++i) report_job_band(&bands[i], i, cost);
        report_job_band(&longest, JOB_BANDS + 1, cost);
        if (peak.gap) {
            unsigned long long extra = peak.steps > JOB_FRAME_MAX ? peak.steps - JOB_FRAME_MAX : 0;
            fprintf(stderr, "[ps5-perf] Job frame steps %llu valid %x peak %u overflow %llu\n",
                    (unsigned long long)peak.steps, frame.valid, frame.peak, extra);
            for (unsigned i = 0; i < JOB_FRAME_MAX; ++i)
                if (frame.valid & (1u << i))
                    report_job_band(&frame.step[i], job_frame_band(&frame, i), cost);
        }
    }
    pthread_mutex_unlock(&report_lock);
#endif
#endif
    if (peak.gap) {
        fprintf(stderr, "[ps5-perf] Slow fight frame: %.2f ms elapsed, %.2f ms game-thread CPU, %llu updates, %.2f ms battle, %.2f ms longest update\n",
                peak.gap / 1e6, peak.cpu_ms, (unsigned long long)peak.steps, peak.battle / 1e6, peak.peak / 1e6);
        fprintf(stderr, "[ps5-perf] Slow frame work: %.2f ms control, %.2f ms unmap drain, process %llu write faults, %llu lock contests\n",
                peak.control / 1e6, peak.drain / 1e6, (unsigned long long)peak.faults, (unsigned long long)peak.contention);
    }
    unsigned long long samples = __atomic_exchange_n(&refresh_samples, 0, __ATOMIC_RELAXED);
    unsigned long long requests = __atomic_exchange_n(&refresh_requests, 0, __ATOMIC_RELAXED);
    unsigned long long saved = __atomic_exchange_n(&refresh_saved, 0, __ATOMIC_RELAXED);
    if (samples || requests || saved)
        fprintf(stderr, "[ps5-perf] Refresh accounting: %llu frames, %llu requested, %llu already covered\n", samples, requests, saved);
    ps5_vk_profile_report();
    extern unsigned long long ssu_index_lookups(void) __attribute__((weak));
    if (ssu_index_lookups)
        fprintf(stderr, "[ps5-perf] Local frame lookups %llu\n", ssu_index_lookups());
    static uint64_t last_frames, last_cpu[PS5_FRAME_THREADS], last_command_ns;
    static int started;
    uint64_t count = frames - last_frames;
#ifdef SSU_TEST_FIGHT_PROFILE
    uint64_t gc = __atomic_exchange_n(&guest_transfers, 0, __ATOMIC_RELAXED);
    uint64_t nc = __atomic_exchange_n(&native_landings, 0, __ATOMIC_RELAXED);
    uint64_t gt = __atomic_exchange_n(&guest_ns, 0, __ATOMIC_RELAXED);
    uint64_t nt = __atomic_exchange_n(&native_ns, 0, __ATOMIC_RELAXED);
    if (count && (gc || nc))
        fprintf(stderr, "[ps5-perf] Exception CPU per present: guest %.3f ms (%llu starts), native %.3f ms (%llu landings)\n",
                gt / (1e6 * count), (unsigned long long)gc, nt / (1e6 * count), (unsigned long long)nc);
#endif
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
    /* Do not suppress a window with zero presents. A stalled game thread,
     * queue and presenter must be distinguishable without taking their locks. */
    uint64_t steps[PS5_FRAME_THREADS];
    for (unsigned i = 0; i < PS5_FRAME_THREADS; ++i)
        steps[i] = __atomic_exchange_n(&profile_steps[i], 0, __ATOMIC_RELAXED);
    if (started && game_fight_on())
        fprintf(stderr, "[ps5-perf] Fight progress: game=%llu fighter=%llu command=%llu present_calls=%llu presented=%llu\n",
                (unsigned long long)steps[PS5_GAME_THREAD], (unsigned long long)lines,
                (unsigned long long)steps[PS5_COMMAND_THREAD], (unsigned long long)steps[PS5_PRESENT_THREAD],
                (unsigned long long)count);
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
        if (started && count && fight_ends && (calls[PS5_FIGHTER_CONTROL] || calls[PS5_LINE_PLUGIN]))
            fprintf(stderr, "[ps5-perf] Fighter control %.3f ms (%llu calls), mod line callbacks %.3f ms (%llu calls), per present, inclusive\n",
                    ns[PS5_FIGHTER_CONTROL]/(1e6*count), (unsigned long long)calls[PS5_FIGHTER_CONTROL],
                    ns[PS5_LINE_PLUGIN]/(1e6*count), (unsigned long long)calls[PS5_LINE_PLUGIN]);
        if (started && count && fight_ends)
            fprintf(stderr, "[ps5-perf] Battle work per present: task tree %.2f ms (%llu calls), inclusive game-thread CPU\n",
                    ns[PS5_BATTLE_TASKS] / (1e6 * count), (unsigned long long)calls[PS5_BATTLE_TASKS]);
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
