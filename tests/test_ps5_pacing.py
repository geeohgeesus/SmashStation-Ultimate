"""Exercise the PS5 clock with controlled time and the real wait pool with pthreads."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]



def dispatch_source(indexed, bench=False):
    src = (ROOT / "runtime/hle_skyline.c").read_text()
    defs = src[src.index("typedef void InlineNative("):src.index("HLE(A64InlineHook)")]
    csk = src[src.index("#define CSK_NAME "):src.index("static void csk_trace_hook(")]
    i = src.index("void rt_inline_hook(Cpu *c, u64 at) {")
    run = src[i:src.index("\n}", i)+2]
    return (("#define __PROSPERO__ 1\n" if indexed else "") +
            ("#define MEASURE 1\n" if bench else "") + r"""
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <assert.h>
#include <time.h>
#include <string.h>
typedef uint64_t u64;
typedef uint32_t u32;
typedef uint8_t u8;
typedef struct {
    u64 x[31], sp, v[64];
    u32 fpcr, fpsr;
    u64 tpidr, tpidrro;
    void *thread;
} Cpu;
typedef int SRWLOCK;
#define SRWLOCK_INIT 0
#define LOG(...)
#define P(t,a) ((t *)(uintptr_t)(a))
static void AcquireSRWLockExclusive(int *lk) { assert(!*lk); *lk = 1; }
static void ReleaseSRWLockExclusive(int *lk) { assert(*lk); *lk = 0; }
static void note_inline_point(u64 at) {}
static void debug_at(Cpu *c, u64 at) {}
#ifdef __PROSPERO__
typedef struct { int entry; } SsuEffectTracker;
static SsuEffectTracker ps5_effect_tracker(u64 callback) { return (SsuEffectTracker){0}; }
static int ssu_effect_apply(Cpu *c, const SsuEffectTracker *tracker) { assert(0); return 0; }
#endif
static int mods_gate = 1, gates, traces, resolutions, loaded, recurse;
static void skyline_mods_gate(const char *msg) { ++gates; }
static void csk_trace_hook(u64 at, u64 callback) { ++traces; }
static const char *rt_describe(u64 value, char *buf, size_t cap) {
    ++resolutions;
    if (value == 5 && !loaded) return "unknown";
    snprintf(buf, cap, "%s+0x%llx", value==2 || value==5 ? "the_csk_collection_" : "other", (unsigned long long)value);
    return buf;
}
""" + defs + csk + r"""
static void native(Cpu *c, u64 n) {
    c->x[1] = 10*c->x[1] + n;
    if (recurse) { recurse = 0; add_inline_hook(88, 0, native, 8); }
}
static void rt_call(Cpu *c, u64 callback) {
    u64 *p = P(u64, c->x[0]);
    p[1] = 10*p[1]+callback;
    p[32] += callback;
    p[31] = 0;
    c->x[4] = 42;
    c->sp = 0;
    c->fpcr = 9; c->fpsr = 8;
    c->tpidr = 7; c->tpidrro = 6; c->thread = NULL;
}
""" + run + r"""
int main(void) {
    u64 stack[512];
    Cpu c = {0};
    c.sp = (u64)(stack + 512);
    c.fpcr = 1; c.fpsr = 2;
    c.tpidr = 3; c.tpidrro = 4; c.thread = &c;
    add_inline_hook(88, 1, 0, 0);
    add_inline_hook(88, 0, native, 3);
    add_inline_hook(88, 2, 0, 0);
    add_inline_hook(96, 5, 0, 0);
    loaded = recurse = 1;
    rt_inline_hook(&c, 88);
    assert(c.x[1] == 132 && c.v[0] == 3 && gates == 1 && traces == 1);
    assert(c.sp == (u64)(stack + 512) && c.x[4] == 0);
    assert(c.fpcr == 1 && c.fpsr == 2);
    assert(c.tpidr == 3 && c.tpidrro == 4 && c.thread == &c);
    c.x[1] = 0;
    rt_inline_hook(&c, 88);
    assert(c.x[1] == 1328 && c.v[0] == 6);
    rt_inline_hook(&c, 96);
    assert(c.x[1] == 13285 && gates == 3);
    int resolved = resolutions;
    rt_inline_hook(&c, 96);
    assert(c.x[1] == 132855 && gates == 4);
#ifdef __PROSPERO__
    assert(resolutions == resolved);
#endif
    for (int i=0; i<595; ++i) add_inline_hook(1000+4*i, 1, 0, 0);
    int before = resolutions;
    clock_t start = clock();
    unsigned n = 2048;
#ifdef MEASURE
    n = 300000;
#endif
    u64 sum = 0;
    for (unsigned i=0; i<n; ++i) {
        c.x[1] = 0;
        rt_inline_hook(&c, 1000+4*(i % 595));
        sum += c.x[1];
    }
    assert(sum == n);
#ifdef __PROSPERO__
    assert(resolutions == before);
#endif
#ifdef MEASURE
    printf("600 registrations, %u calls, %d names formatted, %.3f ms\n",
           n, resolutions-before, 1000.*(clock()-start)/CLOCKS_PER_SEC);
#endif
    for (unsigned i=inline_n; i<4096; i++) add_inline_hook(5000+4*i, 0, native, 4);
    add_inline_hook(88, 0, native, 9);
    c.x[1] = 0;
    rt_inline_hook(&c, 88);
    assert(c.x[1] == 1328 && inline_n == 4096);
    return 0;
}
""")

@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "requires Linux cc")
class PacingTests(unittest.TestCase):
    def exercise(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "check"
            subprocess.run(["cc", "-x", "c", "-std=gnu11", "-O2", "-Werror", "-pthread",
                            "-Iruntime/linux/include", "-Iruntime/macos/include", "-Iruntime", "-o", exe, "-"],
                           cwd=ROOT, input=text, text=True, check=True, timeout=20)
            subprocess.run([exe], check=True, timeout=20)

    def test_late_frame_recovery_and_stretch(self):
        src = (ROOT / "runtime/gpu_display.c").read_text()
        begin = src.index("void display_wait_tick(void) {")
        end = src.index("\n}", begin) + 2
        self.exercise(CLOCK + src[begin:end] + TIMER_TESTS)

    def test_queue_wait_reuse_timeout_overflow_and_wake(self):
        self.exercise(WAITS)

    def test_stage_loading_does_not_sleep_per_pipeline(self):
        src = (ROOT / "runtime/gpu_vk.c").read_text()
        begin = src.index("static u64 ps5_stage_deadline")
        end = src.index("\n#endif", begin)
        self.assertNotIn("ps5_wait_for_stage_graphics", src)
        self.assertNotIn("net_match_now", src[begin:end])
        self.exercise(STAGE_STUBS + src[begin:end] + STAGE_TESTS)

    def test_present_grace_is_bounded_and_applies_to_regular_fights(self):
        src = (ROOT / "runtime/ipc_vi.c").read_text()
        begin = src.index("static int ps5_waiting_for_buffer;")
        end = src.index("\n#endif", begin)
        self.assertIn("int battle_frame = rb_fast <= 0 && game_fight_on();", src)
        self.assertIn("|| ps5_waiting_for_buffer", src)
        self.exercise(STAGE_STUBS + BUFFER_STUBS + src[begin:end] + BUFFER_TESTS)

    def test_warm_resource_bindings_use_verified_complete_modules(self):
        src = (ROOT / "runtime/gpu_vk.c").read_text()
        begin = src.index("enum { PS5_PREPARED_GRAPHICS")
        end = src.index("\n#else", begin)
        self.exercise(STAGE_STUBS + PREPARED_STUBS + src[begin:end] + PREPARED_TESTS)

    def test_frame_wait_obeys_both_deadlines(self):
        self.exercise(STAGE_STUBS + r"""
int main(void) {
    assert(ps5_progress_wait_ms(12, 0) == 11);
    assert(ps5_progress_wait_ms(6.5, 47000000) == 2);
    assert(!ps5_progress_wait_ms(1.99, 0));
    assert(!ps5_progress_wait_ms(12, 49999999));
    assert(!ps5_progress_wait_ms(12, 51000000));
    assert(!ps5_progress_wait_ms(-1, 0));
}
""")

    def test_compute_jobs_go_first_and_have_a_bounded_wait(self):
        src = (ROOT / "runtime/gpu_vk.c").read_text()
        queue = src[src.index("static void enqueue_job("):src.index("static void makers_start(")]
        start = src.index("static CONDITION_VARIABLE ps5_compute_ready")
        wait = src[start:src.index("\n#endif", start)]
        self.exercise(STAGE_STUBS + JOB_STUBS + queue + wait + JOB_TESTS)

    def test_battle_cache_reserves_space_for_compute_and_warm_lists(self):
        src = (ROOT / "runtime/ps5/shader_writer.c").read_text()
        state = src[src.index("#define CACHE_BUDGET"):src.index("static DWORD WINAPI write_loop")]
        queue = src[src.index("static int enqueue("):src.index("/* Defer disk")]
        self.exercise(CACHE_STUBS + state + queue + CACHE_TESTS)


    def test_compute_wakeup_precedes_cache_bookkeeping(self):
        src = (ROOT / "runtime/gpu_vk.c").read_text()
        start = src.index("static CONDITION_VARIABLE ps5_compute_ready")
        notify = src[start:src.index("\n#endif", start)]
        result = src[src.index("static void shader_result("):src.index("static void shader_make(")]
        body = src[src.index("static void shader_job(Job *j) {"):src.index("static int make_log_left(void);", start)]
        self.assertIn("shader_result(s, 2);", body)
        self.assertLess(body.index("shader_result(s, 1);"), body.index("warm_list_compute("))
        self.assertLess(body.index("shader_make(s, hlsl);"), body.index("warm_list_compute("))
        self.exercise(STAGE_STUBS + JOB_STUBS + notify + r"""
#define __PROSPERO__ 1
#define SHADER_COMPUTE 2
typedef struct { int stage; volatile LONG state; } VShader;
""" + result + r"""
int main(void) {
    VShader s = {SHADER_COMPUTE, 0};
    shader_result(&s, 1);
    assert(wakes == 1 && !jobs_lock && s.state == 1);
    ps5_wait_compute(&s.state);
    assert(!waited);
    shader_result(&s, 2);
    assert(wakes == 2 && s.state == 2 && !jobs_lock);
    return 0;
}
""")

    def test_buffer_release_timeout_turn_and_rollback(self):
        src = (ROOT / "runtime/ipc_vi.c").read_text()
        i = src.index("        int slot = -1;", src.index("case DEQUEUE_BUFFER:"))
        j = src.index("        if (slot >= 0) slot = rb_dequeue_pick", i)
        self.exercise(r"""
#include <stdint.h>
#include <stdlib.h>
#include <assert.h>
#define __PROSPERO__ 1
#define FREE 0
#define ACQUIRED 1
#define SLOTS 3
typedef uint64_t u64;
typedef unsigned DWORD;
struct { struct { int has_buffer, state; } slots[3]; int lock, freed; } queue;
int rb_fast, vi_reacq = -1, queue_holder = 7, queue_held_since, delay, release, turn;
void (*kernel_pace_hook)(int);
int GetCurrentThreadId(void) { return 7; }
int GetTickCount64(void) { return 5; }
int vi_turn_pick(u64 mask, int lowest) { return turn ? (mask & 4 ? 2 : -1) : lowest; }
int SleepConditionVariableSRW(int *cv, int *lock, DWORD ms, int flags) {
    assert(!queue_holder && lock == &queue.lock && cv == &queue.freed && !flags);
    delay += ms;
    if (release) queue.slots[2].state = FREE;
    return release;
}
int attempt(void) {
""" + src[i:j] + r"""
    return slot;
}
int main(void) {
    unsetenv("SSBU_VI_DEQUEUE_WAIT_MS");
    queue.slots[2].has_buffer = 1;
    assert(attempt() == 2 && !delay);
    queue.slots[2].state = 1;
    rb_fast = 1;
    assert(attempt() == -1 && !delay);
    rb_fast = 0;
    assert(attempt() == -1 && delay == 2 && queue_holder == 7 && queue_held_since == 5);
    queue.slots[0].has_buffer = 1;
    release = turn = 1;
    assert(attempt() == 2 && delay == 4);
    assert(attempt() == 2 && delay == 4);
    return 0;
}
""")

    def test_indexed_plugin_dispatch_keeps_order_and_context(self):
        self.exercise(dispatch_source(True))


    def test_busy_graphics_queue_keeps_one_maker_for_compute_in_fight(self):
        src = (ROOT / "runtime/gpu_vk.c").read_text()
        i = src.index("static CONDITION_VARIABLE compute_jobs_cv")
        j = src.index("\n#endif", i)
        k = src.index("static DWORD WINAPI maker_main(")
        l = src.index("static void makers_start(", k)
        self.exercise(STAGE_STUBS + JOB_STUBS + r"""
#define __PROSPERO__ 1
#define WINAPI
#define INFINITE 0xffffffffu
#include <setjmp.h>
static jmp_buf idle;
static int order[10], count;
static void InterlockedDecrement(int *n) { --*n; }
static int sleep_until_ready(int *cv, int *lock, DWORD ms, int flags) {
    assert(ms == INFINITE && *lock);
    ReleaseSRWLockExclusive(lock);
    longjmp(idle, 1);
}
#define SleepConditionVariableSRW sleep_until_ready
""" + src[i:j] + src[k:l] + r"""
static Job list[5];
static void run(Job *j) { order[count++] = j - list; }
static void drain(int reserved) {
    if (!setjmp(idle)) maker_main(reserved ? &compute_jobs_cv : NULL);
    assert(!jobs_lock);
}
int main(void) {
    for (int i = 0; i < 5; i++) list[i].run = run;
    fighting = has_compute_maker = 1;
    job_add(list);
    job_add(list+1);
    drain(1);
    assert(count == 0 && jobs_pending == 2);
    enqueue_job(list+2, 1);
    enqueue_job(list+3, 1);
    job_add(list+4);
    drain(1);
    assert(count == 2 && order[0] == 3 && order[1] == 2 && !last_urgent);
    assert(jobs_pending == 3 && jobs_head == list && jobs_tail == list+4);
    drain(0);
    assert(count == 5 && order[2] == 0 && order[3] == 1 && order[4] == 4 && !jobs_pending);
    fighting = 0;
    job_add(list);
    drain(1);
    assert(!jobs_pending && order[5] == 0);
    has_compute_maker = 0;
    fighting = 1;
    enqueue_job(list+1, 1);
    drain(0);
    assert(order[6] == 1 && !jobs_pending && !last_urgent && !jobs_head);
    return 0;
}
""")

    def test_large_texture_fast_path_matches_decoder(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "tex"
            subprocess.run(["cc", "-std=gnu11", "-O2", "-Iruntime", "-o", exe, "-x", "c", "-",
                            "ssbu-recomp/runtime/tex_decode.c", "-lm"], cwd=ROOT,
                           input=TEXTURE_TEST, text=True, check=True, timeout=25)
            subprocess.run([exe], check=True, timeout=20)

    def test_logged_lows_separate_the_fight_from_stage_entry(self):
        src = (ROOT / "runtime/ps5/player_platform.c").read_text()
        begin = src.index("static uint64_t fight_gaps")
        end = src.index("\n}", src.index("static void report_fight_gaps(", begin)) + 2
        self.exercise(STAGE_STUBS + src[begin:end] + FIGHT_LOWS)

    def test_command_timing_preserves_one_jobs_waits(self):
        src = (ROOT / "runtime/ps5/player_platform.c").read_text()
        begin = src.index("struct CommandSample {")
        end = src.index("void ps5_frame_profile_sample(", begin)
        shared = next(s for s in src.splitlines() if s.startswith("static pthread_mutex_t slow_lock ="))
        self.exercise(STAGE_STUBS + "#include <pthread.h>\n" + shared + "\n" + src[begin:end] + COMMAND_TESTS)

    def test_fps_uses_completed_present_intervals(self):
        src = (ROOT / "runtime/gpu_overlay.c").read_text()
        begin = src.index("static double history[HISTORY]")
        end = src.index("\n#ifndef __PROSPERO__", begin)
        hud = src.index("static void hud(const char *detail) {")
        self.exercise(HUD_STUBS + src[begin:end] + "\n" + src[hud:src.index("\n}", hud)+2] + HUD_TESTS)


CACHE_STUBS = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ps5/shader_writer.h"
typedef int SRWLOCK, CONDITION_VARIABLE;
typedef unsigned long long ULONGLONG;
#define SRWLOCK_INIT 0
#define CONDITION_VARIABLE_INIT 0
static void AcquireSRWLockExclusive(int *p) { assert(!*p); *p = 1; }
static void ReleaseSRWLockExclusive(int *p) { assert(*p); *p = 0; }
static void WakeConditionVariable(int *p) { ++*p; }
static int write_cache(const char *path, const void *p, size_t n) { return 1; }
'''

CACHE_TESTS = r'''
int main(void) {
    const size_t cost = sizeof(Entry) + 1;
    store_file = write_cache;
    pending = CACHE_BUDGET - cost;
    assert(ps5_cache_shader("full", NULL, 0, "a", 1));
    assert(pending == CACHE_BUDGET);
    assert(!ps5_cache_shader("full", NULL, 0, "b", 1));
    assert(ps5_cache_compute("compute", "h", 1, "c", 1));
    assert(tail->bytes == 2 && !memcmp(tail->data, "hc", 2));
    assert(!ps5_cache_shader("more", NULL, 0, "d", 1));
    pending = CACHE_BUDGET + COMPUTE_RESERVE - cost;
    assert(ps5_cache_records(write_cache, "r", 1));
    assert(tail->append == write_cache && pending == CACHE_BUDGET + COMPUTE_RESERVE);
    assert(!ps5_cache_records(write_cache, "r", 1));
    assert(!ps5_cache_compute("full", NULL, 0, "e", 1));
    assert(changed == 3 && !lock);
    while (head) { Entry *p = head; head = head->next; free(p); }
    return 0;
}
'''

STAGE_STUBS = r'''
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "ps5/frame_profile.h"
typedef int LONG;
typedef unsigned u32;
typedef unsigned long long u64;
static u64 clock_ns = 1000;
static int fighting, online, saves, deferred;
static int game_fight_on(void) { return fighting; }
static int net_match_now(void) { return online; }
static u64 rt_clock_ns(void) { return clock_ns; }
static void Sleep(int t) { clock_ns += t*1000000ull; }
int ps5_frame_profile_enabled(void) { return 0; }
static void ps5_save_stage_picks(void) { ++saves; }
static void ps5_defer_shader_writes(unsigned ms) { deferred = ms; }
'''

STAGE_TESTS = r'''
int main(void) {
    assert(!ps5_stage_missing());
    ps5_begin_stage_load(30.);
    assert(deferred == 30000);
    for (int f = 0; f < 27; ++f) {
        u64 before = clock_ns;
        for (int k = 0; k < 520; ++k) {
            assert(ps5_stage_missing());
        }
        assert(ps5_incomplete_stage_frame(0, 0) && clock_ns == before);
        assert(!ps5_incomplete_stage_frame(0, 0));
        clock_ns += 16666667;
    }
    ps5_stage_present(130000000);
    ps5_stage_present(16666667);
    assert(ps5_entry.held == 27 && ps5_entry.worst_run == 27 && !ps5_entry.run);
    assert(ps5_entry.shown == 2 && ps5_entry.longest_ns == 130000000);
    assert(!ps5_entry.low_tenths);
    for (int i = 0; i < 60; ++i) ps5_stage_present(16666667);
    assert(ps5_entry.low_tenths == 600);
    ps5_stage_present(150000000);
    assert(ps5_entry.low_tenths == 520);
    assert(ps5_stage_missing());
    assert(ps5_incomplete_stage_frame(0, 4000)); /* stale composite */
    assert(ps5_stage_missing());
    assert(ps5_incomplete_stage_frame(1, 14));   /* too little drawn */
    assert(ps5_stage_missing());
    assert(!ps5_incomplete_stage_frame(1, 15));
    assert(ps5_entry.partial == 1 && !ps5_entry.missing);
    ps5_stage_present(16666667);
    for (int i = 0; i < 79; ++i) {
        assert(ps5_stage_missing());
        assert(!ps5_incomplete_stage_frame(1, 420));
        ps5_stage_present(16666667);
    }
    assert(ps5_entry.partial == 80 && !ps5_entry.run);
    assert(ps5_stage_missing());
    fighting = 1;
    assert(!ps5_incomplete_stage_frame(0, 0) && !ps5_stage_missing());
    ps5_finish_stage_load();
    assert(!deferred && saves == 1 && !ps5_entry.low_tenths);
    fighting = 0;
    ps5_begin_stage_load(.002);
    assert(ps5_stage_missing());
    clock_ns += 3000000;
    assert(!ps5_incomplete_stage_frame(0, 0) && !ps5_stage_missing());
    ps5_begin_stage_load(.005);
    assert(ps5_stage_missing());
    ps5_begin_stage_load(.010);
    assert(!ps5_incomplete_stage_frame(0, 0));
    for (online = 0; online <= 1; ++online) {
        ps5_begin_stage_load(.01 + online);
        u64 before = clock_ns;
        for (int draw = 0; draw < 24; draw++) assert(ps5_stage_missing());
        assert(ps5_incomplete_stage_frame(1, 96));  /* missed the first refresh */
        for (int draw = 0; draw < 24; draw++) assert(ps5_stage_missing());
        assert(!ps5_incomplete_stage_frame(1, 96)); /* a new full-screen scene */
        assert(ps5_entry.recovered == 1 && clock_ns == before);
        ps5_stage_present(16666667);
        assert(ps5_stage_missing() && ps5_incomplete_stage_frame(0, 4096));
        for (int draw = 0; draw < 33; draw++) assert(ps5_stage_missing());
        assert(ps5_incomplete_stage_frame(1, 96)); /* too much missing */
    }
    ps5_finish_stage_load();
    ps5_finish_stage_load();
    assert(saves == 2);
    return 0;
}
'''

BUFFER_STUBS = r'''
enum { FREE, DEQUEUED, QUEUED, SLOTS = 3 };
typedef struct { long long QuadPart; } LARGE_INTEGER;
static struct { struct { int state; u64 queued_at; } slots[SLOTS]; int lock, queued; } queue;
static double ready_poll_ms = 12;
static unsigned queue_holder = 5, queue_held_since, waits, deliver;
static unsigned GetTickCount64(void) { return 77; }
static unsigned GetCurrentThreadId(void) { return 5; }
static void QueryPerformanceCounter(LARGE_INTEGER *t) { t->QuadPart = 123; }
static void SleepConditionVariableSRW(int *cv, int *lock, int ms, int flags) {
    assert(cv == &queue.queued && lock == &queue.lock && ms == 2 && !flags && !queue_holder);
    ++waits;
    if (deliver) {
        queue.slots[2].state = QUEUED; queue.slots[2].queued_at = 10;
        queue.slots[0].state = QUEUED; queue.slots[0].queued_at = 12;
    }
}
'''
BUFFER_TESTS = r'''
int main(void) {
    LARGE_INTEGER start = {0};
    assert(ps5_late_buffer(1,&start) == -1 && !waits);
    queue.slots[2].state = DEQUEUED;
    assert(ps5_late_buffer(0,&start) == -1 && !waits);
    ready_poll_ms = 1;
    assert(ps5_late_buffer(1,&start) == -1 && !waits);
    ready_poll_ms = 12;
    assert(ps5_late_buffer(1,&start) == -1 && waits == 1);
    assert(queue_holder == 5 && !ps5_waiting_for_buffer);
    deliver = 1;
    assert(ps5_late_buffer(1,&start) == 2 && waits == 2);
    assert(queue_held_since == 77 && start.QuadPart == 123 && !ps5_waiting_for_buffer);
    assert(ps5_late_buffer(1,&start) == -1 && waits == 2);
    return 0;
}
'''

PREPARED_STUBS = r'''
#include <stdlib.h>
typedef long long LONG64;
enum { SHADER_COMPUTE = 2, WARM_READY = 3 };
typedef struct { int stage, ntables, stores; } ShaderInfo;
typedef struct { u64 hash, table_hash; u32 vs_outputs, stage; } WarmKey;
typedef struct { WarmKey k; LONG state; const ShaderInfo *prepared; int module, compute; } WarmShader;
typedef struct { u64 hash; u32 vs_outputs; int stage, module, compute, glslang; LONG translated, state; ShaderInfo info; } VShader;
static WarmShader warm;
static LONG64 vk_stat_shaders, vk_stat_warm_taken;
static int valid;
static char *translation_load(VShader *v) {
    if (!valid) return NULL;
    v->info = (ShaderInfo){v->stage,0,47};
    return malloc(1);
}
static WarmShader *warm_find(const WarmKey *k) { return memcmp(k,&warm.k,sizeof(*k)) ? NULL : &warm; }
static int InterlockedIncrement(volatile LONG *p) { return ++*p; }
static void InterlockedIncrement64(volatile LONG64 *p) { ++*p; }
static void InterlockedExchange(volatile LONG *p, LONG v) { *p = v; }
'''
PREPARED_TESTS = r'''
int main(void) {
    for (int stage = 0; stage <= SHADER_COMPUTE; ++stage) {
        warm = (WarmShader){.k={91,0,6,stage},.module=17};
        VShader s = {.stage=stage, .hash=91, .vs_outputs=6, .glslang=1};
        valid=0; ps5_prepare_bindings(&warm);
        assert(!warm.prepared);
        valid=1; warm.k.table_hash=4; ps5_prepare_bindings(&warm);
        assert(!warm.prepared);
        warm.k.table_hash=0; ps5_prepare_bindings(&warm);
        assert(warm.prepared && !ps5_take_prepared(&s));
        warm.state=WARM_READY;
        if (stage == SHADER_COMPUTE) {
            assert(!ps5_take_prepared(&s));
            warm.compute=18;
        }
        s.vs_outputs++;
        assert(!ps5_take_prepared(&s) && !s.state);
        s.vs_outputs--;
        assert(ps5_take_prepared(&s) && s.state == 1 && s.translated);
        assert(s.module == 17 && s.compute == warm.compute && s.info.stores == 47);
    }
    assert(ps5_prepared_hits[0] == 2 && ps5_prepared_hits[1] == 1);
    assert(vk_stat_warm_taken == 3 && vk_stat_shaders == 3);
    return 0;
}
'''

FIGHT_LOWS = r'''
int main(void) {
    ps5_present_interval(900000000ull);
    fighting = 1;
    ps5_present_interval(800000000ull);
    for (int i=0; i<59; ++i) ps5_present_interval(16666667);
    assert(!fight_low_tenths && !fight_gaps[PS5_PRESENT_THREAD]);
    ps5_present_interval(16666667);
    assert(fight_low_tenths == 600);
    ps5_present_interval(150000000);
    for (int i=0; i<300; ++i) ps5_present_interval(16666667);
    assert(fight_low_tenths == 520);
    assert((fight_gaps[PS5_PRESENT_THREAD] >> 32) == 1);
    ps5_display_wait(1, 0, 0);
    ps5_display_wait(0, 1, 12000);
    ps5_display_late_frame();
    assert(display_late == 1);
    assert(display_empty == 1 && display_pending == 1 && display_wait_us == 12000);
    report_fight_gaps();
    assert(!display_empty && !display_pending && !display_wait_us && !display_late);
    assert(!fight_low_tenths && !fight_gaps[PS5_PRESENT_THREAD]);
    ps5_present_interval(16666667);
    assert(fight_low_tenths == 600);
    fighting = 0;
    ps5_present_interval(500000000);
    report_fight_gaps();
    fighting = 1;
    ps5_present_interval(500000000);
    for (int i=0; i<50; ++i) ps5_present_interval(20000000);
    assert(fight_low_tenths == 500 && !fight_gaps[PS5_PRESENT_THREAD]);
    return 0;
}
'''

COMMAND_TESTS = r'''
static void *other(void *arg) {
    ps5_command_draw_time(90000000);
    ps5_command_fence_wait(200000000);
    ps5_command_lock_wait(120000000);
    return NULL;
}
int main(void) {
    pthread_t presenter;
    ps5_command_begin();
    ps5_command_fence_wait(2000000);
    ps5_command_draw_time(50000000);
    ps5_command_dispatch_time(8000000);
    ps5_command_compile_wait(7000000);
    ps5_command_texture_time(40000000);
    ps5_command_lock_wait(1000000);
    assert(!pthread_create(&presenter, NULL, other, NULL));
    assert(!pthread_join(presenter, NULL));
    ps5_command_fence_wait(3000000);
    slow_command(61000000);
    ps5_command_begin();
    assert(!job.fence && !job.lock);
    ps5_command_lock_wait(40000000);
    slow_command(56000000);
    assert(slowest.elapsed == 61000000 && slowest.fence == 5000000 && slowest.lock == 1000000);
    assert(slowest.draw == 50000000 && slowest.dispatch == 8000000);
    assert(slowest.compile_wait == 7000000 && slowest.textures == 40000000);
    report_slow_command();
    assert(!slowest.elapsed && !slowest.fence && !slowest.lock);
    return 0;
}
'''

JOB_STUBS = r'''
typedef unsigned DWORD;
typedef int CONDITION_VARIABLE;
#define CONDITION_VARIABLE_INIT 0
typedef struct Job { struct Job *next; void (*run)(struct Job *); } Job;
static Job *jobs_head, *jobs_tail;
static int jobs_lock, jobs_cv, jobs_pending, nmakers = 2, wakes, runs, mode;
static volatile LONG result;
static uint64_t waited;
static void AcquireSRWLockExclusive(int *lock) { assert(!*lock); *lock = 1; }
static void ReleaseSRWLockExclusive(int *lock) { assert(*lock); *lock = 0; }
static void WakeConditionVariable(int *cv) { ++wakes; }
static void WakeAllConditionVariable(int *cv) { assert(jobs_lock); ++wakes; }
static void InterlockedIncrement(int *p) { ++*p; }
static void InterlockedExchange(volatile LONG *p, LONG v) { assert(jobs_lock); *p = v; }
void ps5_command_compile_wait(uint64_t ns) { waited = ns; }
static int SleepConditionVariableSRW(int *cv, int *lock, unsigned ms, int flags) {
    assert(*lock && ms && ms <= 250);
    if (mode == 1) { clock_ns += 1000000; result = 1; return 1; }
    if (mode == 2) { clock_ns += 5000000; mode = 0; return 1; }
    clock_ns += ms * 1000000ull;
    return 0;
}
'''
JOB_TESTS = r'''
static void ps5_compute_job(Job *j) {
    ++runs;
    int before = wakes;
    ps5_publish_compute(&result, 1);
    assert(result == 1 && wakes == before + 1 && !jobs_lock);
}
int main(void) {
    Job first = {0}, second = {0}, compute = {0, ps5_compute_job};
    job_add(&first);
    enqueue_job(&compute, 1);
    job_add(&second);
    assert(jobs_pending == 3 && jobs_head == &compute && jobs_tail == &second);
    assert(compute.next == &first && first.next == &second && !second.next);
    compute.run(&compute);
    ps5_wait_compute(&result);
    assert(!waited && !jobs_lock && wakes == 4 && runs == 1);
    result = 0; mode = 2;
    ps5_wait_compute(&result);
    assert(waited == 250000000 && !result && !jobs_lock);
    mode = 1;
    ps5_wait_compute(&result);
    assert(waited == 1000000 && result && !jobs_lock);
    nmakers = 0;
    enqueue_job(&compute, 1);
    assert(runs == 2 && jobs_pending == 3);
    int before = wakes;
    ps5_publish_compute(&result, 2);
    ps5_wait_compute(&result);
    assert(result == 2 && wakes == before + 1 && !waited && !jobs_lock);
}
'''

TEXTURE_TEST = r'''
#include <assert.h>
#include "ps5/texture_alpha.h"
static uint32_t seed = 639;
static uint8_t byte(void) {
    seed = seed * 1664525u + 1013904223u;
    return seed >> 24;
}
int main(void) {
    unsigned formats[] = {0x46, 0x47, 0x48, 0x4e};
    uint8_t blocks[3*16] = {0}, pixels[64];
    int positive = 0, negative = 0;
    assert(ps5_bc_needs_rgba(0x4e, blocks, 17));
    assert(ps5_bc_needs_rgba(0x76, blocks, 16));
    for (int f = 0; f < 4; ++f) {
        int nf = formats[f];
        for (int i = 0; i < 32768; ++i) {
            uint8_t *block = blocks + 16;
            for (int j = 0; j < 16; ++j) block[j] = byte();
            if (i & 8) memset(block + 1, 0, 7);
            if (nf == 0x4e) {
                int mode = i % 8;
                block[0] = (block[0] & (0xfeu << mode)) | (1u << mode);
            }
            if (nf == 0x48 && (i & 8)) {
                block[0] = 1;
                memset(block + 8, 0, 8);
            }
            assert(!tex_decode_block_rgba8(nf, block, pixels, 16));
            int fix = 0;
            for (int p = 0; p < 64; p += 4)
                if (pixels[p] <= 1 && pixels[p+1] <= 1 && pixels[p+2] <= 1 && pixels[p+3] == 1) fix = 1;
            assert(ps5_bc_needs_rgba(nf, blocks, sizeof blocks) == fix);
            if (fix) positive++; else negative++;
        }
    }
    assert(positive > 100 && negative > 100);
}
'''

HUD_STUBS = r'''
#include <stdio.h>
#include <string.h>
#include <assert.h>
#define __PROSPERO__ 1
#define HISTORY 240
#define TEXT_W 12
#define TEXT_H 24
#define RGBA(...) 0
#define rect(...) ((void)0)
#define lines_of(...) 0
static char readout[100];
static float text(float x, float y, unsigned c, const char *msg) {
    if (strstr(msg," FPS")) snprintf(readout, sizeof readout, "%s", msg);
    return y + TEXT_H;
}
'''
HUD_TESTS = r'''
int main(void) {
    overlay_present_interval(0);
    assert(!filled);
    for (int i=0; i<300; ++i) overlay_present_interval(16666667);
    hud(NULL);
    assert(filled == HISTORY && strstr(readout, "60.0 FPS"));
    overlay_present_interval(150000000);
    hud(NULL);
    assert(strstr(readout, "52.0 FPS") && strstr(readout, "150.0 ms"));
    for (int i=0; i<60; ++i) overlay_present_interval(16666667);
    hud(NULL);
    assert(strstr(readout, "60.0 FPS"));
    return 0;
}
'''


CLOCK = r'''
#include <assert.h>
#include <stdio.h>
#include "ps5/frame_profile.h"
#define __PROSPERO__ 1
typedef struct { long long QuadPart; } LARGE_INTEGER;
typedef void *HANDLE;
typedef long long LONG64;
enum { FALSE, PACING_DISPLAY, PACING_VRR };
static struct { int pacing; } cfg;
static long long t, sleep_ns, oversleep, tick_stretch_us;
static int mult_now = 1, tearing, tf_hz, tick_mult;
#define load() ((void)0)
#define display_refresh_mult() mult_now
#define display_frame_rate() (60 * mult_now)
#define InterlockedExchange(p,v) (*(p) = (v))
#define InterlockedExchange64(p,v) __atomic_exchange_n((p),(v),__ATOMIC_RELAXED)
#define gfx_window_handle() 0
#define monitor_hz() 60
#define vblank_tick(m) 0
#define QueryPerformanceCounter(p) ((p)->QuadPart = t)
#define QueryPerformanceFrequency(p) ((p)->QuadPart = 1000000000LL)
#define CreateWaitableTimerExW(...) ((HANDLE)1)
#define timeBeginPeriod(x) ((void)0)
#define SetWaitableTimer(h,d,...) (sleep_ns = -(d)->QuadPart * 100)
#define WaitForSingleObject(...) do { t += sleep_ns + 500000 + oversleep; oversleep = 0; } while (0)
#define YieldProcessor() (t += 1000)
'''

TIMER_TESTS = r'''
static long long step(void) {
    long long start = t;
    display_wait_tick();
    return t - start;
}
int main(void) {
    for (int i = 0; i < 600; ++i) step();
    assert(t >= 10000000000LL && t < 10000001000LL);
    t += 130000000;
    assert(step() == 0);                     /* overdue, no extra refresh */
    long long elapsed = step();
    assert(elapsed >= 16665000 && elapsed <= 16668000);
    oversleep = 120000000;
    assert(step() > 130000000);
    assert(step() > 16665000);               /* no burst */
    t += 2000000;
    elapsed = step();
    assert(elapsed > 14664000 && elapsed < 14669000);
    t += 130000000;
    tick_stretch_us = 2500;
    assert(step() == 2500000 && !tick_stretch_us);
    mult_now = 2;
    elapsed = step();
    assert(elapsed > 8332000 && elapsed < 8335000);
    mult_now = 1;
    assert(step() > 16665000);
    uint64_t c = 0;
    ps5_record_gap(&c, 49999999);
    assert(!c);
    ps5_record_gap(&c, 50000000);
    ps5_record_gap(&c, 145800000);
    ps5_record_gap(&c, 120000000);
    assert((c >> 32) == 3 && (uint32_t)c == 145800);
    return 0;
}
'''

WAITS = r'''
#include <assert.h>
#include <unistd.h>
#include <windows.h>
static _Thread_local DWORD error;
void SetLastError(DWORD code) { error = code; }
static int inits, destroys;
static int make(pthread_cond_t *cv, const pthread_condattr_t *a) {
    ++inits;
    return pthread_cond_init(cv, a);
}
static int drop(pthread_cond_t *cv) {
    __atomic_fetch_add(&destroys, 1, __ATOMIC_RELAXED);
    return pthread_cond_destroy(cv);
}
#define pthread_cond_init make
#define pthread_cond_destroy drop
#define OPENSMASH_PS5_STARTUP 1
#include "ps5/conditions.c"
static CONDITION_VARIABLE cv = CONDITION_VARIABLE_INIT, other = CONDITION_VARIABLE_INIT;
static SRWLOCK lock = SRWLOCK_INIT;
static unsigned ready, done;
static void *worker(void *arg) {
    AcquireSRWLockExclusive(&lock);
    ++ready;
    assert(SleepConditionVariableSRW(arg, &lock, 5000, 0));
    ++done;
    ReleaseSRWLockExclusive(&lock);
    return NULL;
}
static unsigned counter(unsigned *value) {
    AcquireSRWLockExclusive(&lock);
    unsigned v = *value;
    ReleaseSRWLockExclusive(&lock);
    return v;
}
int main(void) {
    enum { N = 68 };
    pthread_t threads[N];
    for (int i = 0; i < N; ++i)
        assert(!pthread_create(&threads[i], NULL, worker, i == 0 ? &other : &cv));
    while (counter(&ready) < N) usleep(1000);
    WakeConditionVariable(&cv);
    while (!counter(&done)) usleep(1000);
    assert(counter(&done) == 1);
    WakeAllConditionVariable(&cv);
    while (counter(&done) < N - 1) usleep(1000);
    assert(counter(&done) == N - 1);
    WakeAllConditionVariable(&other);
    for (int i = 0; i < N; ++i) pthread_join(threads[i], NULL);
    assert(!waiting && done == N && inits == N && destroys == N - used_slots);
    CRITICAL_SECTION cs;
    InitializeCriticalSection(&cs);
    EnterCriticalSection(&cs);
    for (int i = 0; i < 200; ++i) {
        assert(!SleepConditionVariableCS(&cv, &cs, 0) && error == WAIT_TIMEOUT);
    }
    LeaveCriticalSection(&cs);
    DeleteCriticalSection(&cs);
    AcquireSRWLockShared(&lock);
    assert(!SleepConditionVariableSRW(&cv, &lock, 1, CONDITION_VARIABLE_LOCKMODE_SHARED));
    assert(error == WAIT_TIMEOUT && pthread_rwlock_trywrlock(&lock.l) != 0);
    ReleaseSRWLockShared(&lock);
    assert(inits == N && !waiting);
    return 0;
}
'''
