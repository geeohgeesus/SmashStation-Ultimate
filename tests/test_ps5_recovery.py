"""Exercise the PS5 save and reporting paths against temporary host files."""
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r'''
#include <assert.h>
#include <signal.h>
#include "ps5/session_log.h"
#include "ps5/romfs.h"
void (*ps5_startup_note)(const char *);
#define SSU_SAVE_SESSION
#define OPENSMASH_TEST_STREAM_ROMFS
#include "hle_fs.c"
void rb_guest_writing(void *p, u64 n) { (void)p; (void)n; }
void mod_refresh_file_opened(const char *path) { assert(0); }
int save_language_wanted(const char **code) { assert(0); return -1; }
static const unsigned char sample[] = "abcdefghijklmnopqrstuvwxyz";
static const unsigned char *motion(const char *p, size_t *n) {
    if (strcmp(p, "fighter/fox/motion/body/c00/motion_list.bin")
            && strcmp(p, "fighter/mario/motion/body/c38/motion_list.bin")) return NULL;
    *n = sizeof(sample)-1;
    return sample;
}

static SsuFaultLog record;
static void synthetic_fault(int sig) {
    ssu_record_fault(&record, sig, 31, 8, 0x2345, 0);
    _exit(5);
}

int main(int argc, char **argv) {
    assert(argc == 3);
    const char *action = argv[1], *path = argv[2];
    if (!strcmp(action, "motion")) {
        const char *key = "arc:/fighter/fox/motion/body/c00/motion_list.bin";
        Handle file = {.kind = FILE_ENTRY, .mode = OPEN_READ};
        assert(stock_motion_file(key, OPEN_READ, &file) == R_NOT_MOUNTED);
        ps5_stock_motion = motion;
        assert(!stock_motion_file(key, OPEN_READ, NULL));
        assert(stock_motion_file(key, OPEN_WRITE, &file) == R_UNSUPPORTED);
        assert(stock_motion_file("mods:/fighter/fox/motion/body/c00/motion_list.bin", OPEN_READ, &file) == R_NOT_MOUNTED);
        assert(stock_motion_file("arc:/fighter/fox/motion/body/c07/motion_list.bin", OPEN_READ, &file) == R_PATH_NOT_FOUND);
        assert(stock_motion_file("arc:/fighter/../motion/body/c00/motion_list.bin", OPEN_READ, &file));
        assert(!stock_motion_file(key, OPEN_READ, &file));
        assert(file_size(&file) == 26 && !file.host && !file.accessor);
        char buf[32] = {0};
        assert(read_at(&file, 4, buf, 6) == 6 && !memcmp(buf, "efghij", 6));
        assert(read_at(&file, 24, buf, 5) == 2 && !memcmp(buf, "yz", 2));
        assert(read_at(&file, 26, buf, 7) == 0 && read_at(&file, -1, buf, 1) == ~0ull);
        assert(read_at(&file, 27, buf, 1) == ~0ull);
        const char *shared = "arc:/fighter/mario/motion/body/c38/motion_list.bin";
        assert(!stock_motion_file(shared, OPEN_READ, NULL));
        assert(!stock_motion_file(shared, OPEN_READ, &file));
        assert(read_at(&file, 0, buf, 26) == 26 && !memcmp(buf, sample, 26));
        assert(stock_motion_file(shared, OPEN_WRITE, &file) == R_UNSUPPORTED);
        assert(stock_motion_file("mods:/fighter/mario/motion/body/c38/motion_list.bin", OPEN_READ, &file) == R_NOT_MOUNTED);
        ps5_unmount_romfs();
        assert(!ps5_stock_motion);
        return 0;
    }
    if (!strcmp(action, "privacy")) {
        assert(!strcmp(ssu_plugin_error("arbitrary", "192.0.2.4"), "Plugin error dialog"));
        assert(!strcmp(ssu_plugin_error("ingame-dev has panicked!", "secret/path/ruzstd/src"),
                       "Ingame Dev panic in decompression"));
        assert(!strcmp(ssu_plugin_error("ingame-dev has panicked!", "private message"),
                       "Ingame Dev panic unclassified"));
        char untrusted[1500];
        memset(untrusted, 'a', sizeof untrusted);
        assert(!strcmp(ssu_plugin_error("ingame-dev has panicked!", untrusted),
                       "Ingame Dev panic unclassified"));
        FILE *raw = ssu_discard_stream(path);
        assert(raw);
        fprintf(raw, "pad opened for user 19876543 at 192.0.2.4\n");
        fputs("untrusted guest text\n", raw);
        fclose(raw);
        assert(ssu_performance_format("[ps5-perf] Fight timing: %llu, %.2f ms\n"));
        assert(!ssu_performance_format("pad opened for user %d"));
        assert(!ssu_performance_format("[guest] terminating"));
        assert(!ssu_performance_format("[ps5-perf] %.*s"));
        assert(!ssu_performance_format("[ps5-perf] %s"));
        assert(!ssu_performance_format("[ps5-perf] %c"));
        return 0;
    }
    if (!strcmp(action, "location")) {
        record = (SsuFaultLog){ssu_fault_open(path), 123, 35, 2100};
        assert(record.fd >= 0);
        ssu_record_fault(&record, SIGSEGV, 1, 8, 0x2345, 0xabcde);
        close(record.fd);
        return 0;
    }
    if (!strcmp(action, "fault") || !strcmp(action, "next")) {
        FILE *log = ssu_session_log(path, "launch.log");
        assert(log);
        fprintf(log, "%s\n", action);
        fflush(log);
        record = (SsuFaultLog){ssu_fault_open(path), 123, 35, 2100};
        assert(record.fd >= 0);
        if (!strcmp(action, "fault")) {
            signal(SIGSYS, synthetic_fault);
            raise(SIGSYS);  /* Test the logger without making a denied OS call. */
            return 10;
        }
        return 0;
    }
    InitializeCriticalSection(&lock);
    InitializeCriticalSection(&jlock);
    u32 result = journal_mount("save", path);
    if (!strcmp(action, "busy")) return result != R_MOUNT_EXISTS;
    if (!strcmp(action, "invalid")) return result != R_HOST_FAILURE;
    assert(!result);
    struct Mount *m = mount_named("save");
    assert(m && m->session >= 0);
    if (!strcmp(action, "hold")) {
        /* A second open/close of the same inode must leave the session held. */
        char other[1024];
        assert(snprintf(other, sizeof other, "%s.session", path) < (int)sizeof other);
        int fd = open(other, O_RDONLY);
        assert(fd >= 0 && close(fd) == 0);
        puts("ready");
        fflush(stdout);
        getchar();
        _exit(0);  /* Deliberately skip normal unmount. */
    }
    close(m->session);
    return 0;
}
'''


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "Linux C compiler required")
class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.runner = work / "recover"
        source = work / "recover.c"
        source.write_text(HARNESS)
        subprocess.run(["cc", "-std=gnu11", "-O1", "-Wno-format", "-ffunction-sections", "-fdata-sections", "-fshort-wchar",
                        "-Iruntime/linux/include", "-Iruntime/macos/include", "-Iruntime", source,
                        "runtime/linux/win32.c", "-Wl,--gc-sections", "-pthread", "-lm", "-o", cls.runner],
                       cwd=ROOT, check=True)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.save = self.root / "profile"
        self.save.mkdir()
        (self.save / "file").write_bytes(b"imported")

    def test_repeated_shutdown_records_once_without_masking_other_workers(self):
        test = self.root / "shutdown"
        host = (ROOT / "runtime/host.c").read_text()
        start = host.index("sa.sa_flags = SA_SIGINFO | SA_ONSTACK | SA_RESETHAND;")
        policy = host[start:host.index("\n", host.index("if (sigaction(SIGSYS,", start))]
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-Iruntime", "-x", "c", "-", "-o", test],
                       cwd=ROOT, check=True, text=True, input=r"""
#include "ps5/session_log.h"
#include <assert.h>
#include <signal.h>
#define ps5_note(s) abort()
#include <stdlib.h>
static volatile sig_atomic_t calls;
static void failed_exit(int sig, siginfo_t *info, void *ctx) { ++calls; }
int main(void) {
    SsuFaultWorkers seen = {0};
    assert(ssu_first_worker_fault(&seen, 27));
    for (int i = 0; i < 10000; i++) assert(!ssu_first_worker_fault(&seen, 27));
    for (int i = 1; i < SSU_FAULT_WORKERS; i++) assert(ssu_first_worker_fault(&seen, 27+i));
    assert(!ssu_first_worker_fault(&seen, 200));
    struct sigaction sa = {0}, state = {0};
    sa.sa_sigaction = failed_exit;
    sigemptyset(&sa.sa_mask);
""" + policy + r"""
    assert(raise(SIGSYS) == 0);
    assert(calls == 1);
    assert(!sigaction(SIGSYS, NULL, &state) && state.sa_handler == SIG_DFL);
    return 0;
}
""")
        subprocess.run([test], timeout=4, check=True)

    def test_unmounted_arc_stock_motion_files_are_read_only(self):
        subprocess.run([self.runner, "motion", self.save], timeout=5, check=True)

    def test_guest_fault_has_only_known_reasons_and_code_sites(self):
        host = (ROOT / "runtime/host.c").read_text()
        first = host.index("static void ps5_trap_site(")
        site = host[first:host.index("\n}", first) + 2]
        test = self.root / "trap"
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-Iruntime", "-x", "c", "-", "-o", test],
                       cwd=ROOT, check=True, text=True, input=r"""
#include "ps5/session_log.h"
#include <assert.h>
typedef unsigned u32;
typedef unsigned long long u64;
typedef struct { u64 base, text_size; } RtModule;
static const RtModule one = {0x1000, 0x100}, *modules[] = {&one};
static const RtModule clones[] = {{0x2000, 0x40}};
static u32 module_count = 1, clone_count = 1;
""" + site + r"""
int main(void) {
    char name[48];
    ps5_trap_site(0x10ff, name, sizeof name);
    assert(!strcmp(name, "module 0+0xff"));
    ps5_trap_site(0x2020, name, sizeof name);
    assert(!strcmp(name, "clone 0+0x20"));
    ps5_trap_site(0x1100, name, sizeof name);
    assert(!strcmp(name, "unknown"));
    ps5_trap_site(0, name, sizeof name);
    assert(!strcmp(name, "unknown"));
    assert(!strcmp(ssu_trap_reason("jump table miss"), "jump table miss"));
    assert(!strcmp(ssu_trap_reason("udf private-text"), "unclassified"));
    assert(!strcmp(ssu_trap_reason(NULL), "unclassified"));
    return 0;
}
""")
        subprocess.run([test], check=True)

    def test_match_dispatch_and_cached_line_callbacks(self):
        src = (ROOT / "runtime/hle_skyline.c").read_text()
        rules = src[src.index("static int has_slot(Costume"):src.index("static const char *slots_text")]
        test = self.root / "dispatch"
        subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Werror", "-Iruntime", "-x", "c", "-", "-o", test],
                       cwd=ROOT, check=True, text=True, input=r"""
#include "ps5/dispatch_trace.h"
#include <assert.h>
typedef uint64_t u64;
typedef uint32_t u32;
typedef struct { u32 n; u32 *slots; } Costume;
typedef struct { u64 agent, function; int line; u32 ran; Costume costume; } LineCallback;
static LineCallback lines[32], acmd[1], statuses[1];
static u32 acmd_n, status_n, line_n, reads;
static u64 script_version;
enum {LINE_MAIN=1};
#define AcquireSRWLockShared(x) (++reads)
#define ReleaseSRWLockShared(x) ((void)0)
""" + rules + r"""
#include "ps5/line_plan.h"
int main(void) {
    struct SsuDispatchTrace trace = {0};
    struct SsuDispatchScope calls[24];
    for (unsigned i = 0; i < 24; ++i) calls[i] = ssu_enter_call(&trace, 101 + i);
    for (unsigned i = 24; i; --i) {
        assert(trace.depth == i);
        for (unsigned j = 0; j < i && j < 8; ++j)
            assert(trace.call[(i-1-j)%8] == 100 + i - j);
        ssu_leave_call(&trace, calls[i-1]);
    }
    assert(trace.depth == 0 && !trace.call[0]);
    lines[line_n++] = (LineCallback){1,100,LINE_MAIN};
    lines[line_n++] = (LineCallback){1,101,2};
    lines[line_n++] = (LineCallback){9,102,LINE_MAIN};
    ++script_version;
    Ps5LinePlan a = ps5_lines_for(1,120,9);
    assert(a.count == 2 && a.call[0].function == 100 && a.call[1].function == 102);
    for (int i=0; i<20000; ++i) assert(ps5_lines_for(1,120,9).count == 2);
    assert(reads==1);
    u32 slot = 120;
    acmd[acmd_n++] = (LineCallback){1,110,0,0,{1,&slot}};
    ++script_version;
    Ps5LinePlan b = ps5_lines_for(1,120,9);
    assert(b.count == 1 && b.call[0].function == 102);
    assert(ps5_lines_for(1,66,9).count == 2);
    assert(ps5_lines_for(2,120,9).count == 1);
    for (int i=0; i<18; ++i) lines[line_n++] = (LineCallback){1,200+i,LINE_MAIN,0,{1,&slot}};
    ++script_version;
    Ps5LinePlan large = ps5_lines_for(1,120,9);
    assert(large.count == PS5_LINE_BATCH && large.call[0].index == 2);
    /* Reentry into a colliding slot and growth while a callback runs. */
    assert(ps5_lines_for(33,120,9).count == 1);
    lines[line_n++] = (LineCallback){9,300,LINE_MAIN};
    ++script_version;
    unsigned seen=0;
    for (;;) {
        for (unsigned i=0; i<large.count; ++i,++seen)
            assert(large.call[i].function == (seen ? 199+seen : 102));
        if (large.next == large.limit) break;
        ps5_fill_lines(&large);
    }
    assert(seen == 19);
    assert(ps5_lines_for(1,120,9).limit == line_n);
    assert(a.count == 2 && a.call[0].function == 100);
    return 0;
}
""")
        subprocess.run([test], check=True)

    def test_frame_profile_keeps_zero_present_windows_and_numeric_reports(self):
        platform = (ROOT / "runtime/ps5/player_platform.c").read_text()
        test = self.root / "zero"
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-pthread", "-Iruntime", "-x", "c", "-", "-o", test],
                       cwd=ROOT, check=True, text=True, input=r"""
#include "ps5/session_log.h"
#include "ps5/frame_profile.h"
#include <pthread.h>
#include <time.h>
#include <assert.h>
#define SSU_TEST_FIGHT_PROFILE 1
#define fopen(a,b) NULL
static double seconds_now(void) { return 0.0; }
int game_fight_on(void) { return 1; }
void ps5_vk_profile_report(void) {}
void ps5_guest_reads_save_mask(int enabled) {}
""" + platform[platform.index("static int frame_profile_on;"):] + r"""
int main(void) {
    ps5_frame_profile_start();
    assert(ps5_frame_profile_enabled());
    ps5_match_change(1);
    ps5_match_sample(1, 2);
    ps5_match_change(0);
    ps5_match_sample(0, 0);
    assert(ps5_match_mark.round == 1 && !ps5_match_mark.active && ps5_match_mark.after == 1);
    assert(ps5_match_mark.frames == 1 && ps5_match_mark.missed == 2);
    ps5_match_change(1);
    assert(ps5_match_mark.round == 2 && ps5_match_mark.active && !ps5_match_mark.after);
    assert(!ps5_match_mark.frames && !ps5_match_mark.missed);
    timing_game_thread = 1;
    unsigned first = ps5_profile_plugin_begin(6);
    unsigned inner = ps5_profile_plugin_begin(8);
    assert(ps5_match_mark.in_plugin == 8);
    ps5_profile_plugin_end(inner);
    assert(ps5_match_mark.in_plugin == 6);
    ps5_profile_plugin_end(first);
    assert(ps5_match_mark.in_plugin == 0 && ps5_match_mark.last_plugin == 8);
    ps5_frame_profile_report(100);
    ps5_frame_profile_sample(PS5_GAME_THREAD, 0);
    ps5_refresh_charge(2, 1);
    ps5_profile_unmap(3000000);
    ps5_watch_faults += 7;
    ps5_watch_contended++;
    fight_work[PS5_BATTLE_TASKS].elapsed = 28000000;
    fight_work[PS5_BATTLE_TASKS].calls = 2;
    peak_step_ns = 16000000;
    struct timespec pause = {0, 40000000};
    nanosleep(&pause, NULL);
    ps5_frame_profile_sample(PS5_GAME_THREAD, 0);
    ps5_frame_profile_fighter_line();
    ps5_command_begin();
    ps5_frame_profile_sample(PS5_COMMAND_THREAD, 75000000);
    ps5_frame_profile_report(100);
    ps5_frame_profile_report(100);
    return 0;
}
""")
        lines = subprocess.run([test], check=True, capture_output=True, text=True).stderr
        self.assertIn("game=2 fighter=1 command=1 present_calls=0 presented=0", lines)
        self.assertEqual(lines.count("Slow fight frame:"), 1)
        self.assertIn("2 updates, 28.00 ms battle, 16.00 ms longest update", lines)
        self.assertIn("3.00 ms unmap drain, process 7 write faults, 1 lock contests", lines)
        self.assertEqual(lines.count("Refresh accounting: 1 frames, 2 requested, 1 already covered"), 1)
        self.assertIn("game=0 fighter=0 command=0 present_calls=0 presented=0", lines)
        self.assertIn("Longest command 75.0 ms", lines)
        for src in (platform, (ROOT / "runtime/gpu_vk.c").read_text()):
            for start in ("Longest command ", "Vulkan at ", "Fight progress: "):
                if '"[ps5-perf] ' + start in src:
                    fmt = src.split('"[ps5-perf] ' + start, 1)[1].split('\\n"', 1)[0]
                    self.assertNotIn("%s", fmt)

    def test_worker_report_is_private_bounded_and_local(self):
        code = (ROOT / "runtime/kernel.c").read_text()
        start = code.index("enum { R_OK =")
        results = code[start:code.index("};", start) + 2]
        test = self.root / "worker"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-Iruntime", "-x", "c", "-", "-o", test],
                       cwd=ROOT, check=True, text=True, input=results + r"""
#include "ps5/worker_history.h"
#include <assert.h>
#include <string.h>
static char last[256];
static void capture(const char *s) { snprintf(last, sizeof last, "%s", s); }
int main(void) {
    SsuWorkerHistory a = {0}, b = {0};
    ssu_worker_record(&a, 0x1e, 123456789);     /* clock */
    ssu_worker_record(&a, 0x25, 123456789);     /* thread ID */
    ssu_worker_record(&a, 0x27, 123456789);     /* free-form debug output */
    assert(!a.count);
    ssu_worker_record(&a, 0x18, R_TIMEOUT);
    ssu_worker_record(&a, 0x1c, R_CANCELLED);
    ssu_worker_record(&a, 0x01, R_OUT_OF_MEMORY);
    ssu_worker_record(&a, 0x21, 123456789);
    ssu_worker_report(&a, capture);
    assert(!strcmp(last, "Worker calls (oldest first, hex): 18=timeout 1c=cancel 01=memory 21=other"));
    ssu_worker_report(&b, capture);
    assert(!strcmp(last, "Worker calls: none recorded"));
    for (int i=0;i<15;i++) ssu_worker_record(&a, 0x34, R_TIMEOUT);
    ssu_worker_record(&a, 0x35, R_OK);
    ssu_worker_report(&a, capture);
    assert(a.count == 16 && !strstr(last, "other") && !strstr(last, "memory"));
    assert(strstr(last, "34=timeout 35=ok") && !strstr(last, "123456789"));
    return 0;
}
""")
        subprocess.run([test], check=True)

    def test_raw_console_text_is_discarded_without_creating_a_file(self):
        folder = self.root / "logs"
        folder.mkdir()
        subprocess.run([self.runner, "privacy", folder], check=True)
        self.assertEqual(list(folder.iterdir()), [])

    def test_fault_keeps_instruction_and_access_addresses(self):
        subprocess.run([self.runner, "location", self.root], check=True)
        notes = (self.root / "faults.log").read_text()
        self.assertIn("pc=0x2345", notes)
        self.assertIn("0xabcde", notes)

    def test_loader_retry_after_denials_and_no_duplicate_mapping(self):
        source = self.root / "retry.c"
        source.write_text(r'''
#include "tools/ps5/launcher/console_game.c"
void opensmash_log(const char *fmt, ...) {}
static int attempts, partial;
int blob_elf_map(int fd, void *(*resolve)(const char *, int, void *), void *ctx, void **base) {
    ++attempts;
    if (partial || attempts <= 2) {
        host_log_sync("guest", "Mprotect rx rc=0x%08x va=%p len=%llu",
                      0x8002000dU, (void *)0, 1ULL);
        if (partial) *base = &attempts;
        return -1;
    }
    *base = &attempts;
    return 0;
}
void *blob_symbol(void *base, const char *name) { return base; }
void __unw_add_dynamic_eh_frame_section(uintptr_t p) {}
int main(int argc, char **argv) {
    const char *path = "test/game.so";
    partial = argc > 1;
    if (ssu_game_library(path) || !ssu_player_memory_denied()) return 1;
    if (ssu_game_library(path) || !ssu_player_memory_denied()) return 2;
    if (partial) return attempts != 1;
    if (attempts != 2 || !ssu_game_library(path) || ssu_player_memory_denied()) return 3;
    return !ssu_game_library(path) || attempts != 3;
}
''')
        exe = self.root / "retry"
        subprocess.run(["cc", "-std=gnu11", "-O2", "-ffunction-sections", "-fdata-sections", "-fshort-wchar",
                        "-I.", "-Iruntime/linux/include", "-Iruntime/macos/include", "-Iruntime",
                        '-DSSU_PLAYER_DIR="test"', source, "-Wl,--gc-sections", "-o", exe], cwd=ROOT, check=True)
        (self.root / "test").mkdir()
        (self.root / "test/game.so").touch()
        for flags in ([], ["partial"]):
            subprocess.run([exe, *flags], cwd=self.root, check=True)

    def test_loader_keeps_only_known_steps_and_numeric_results(self):
        source = self.root / "loader_log.c"
        source.write_text(r'''
#include <stdarg.h>
#include <stdio.h>
void opensmash_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    putchar('\n');
}
void host_log_sync(const char *, const char *, ...);
int main(void) {
    const char *protect = "Mprotect rx rc=0x%08x va=%p len=%llu";
    host_log_sync("guest", "AllocateDirectMemory rc=0x%08x bytes=%zu", 0U, (size_t)123456);
    host_log_sync("guest", protect, 0x8002000dU, (void *)0xabcdef, 987654ULL);
    host_log_sync("guest", "JitCreateSharedMemory rx rc=0x%08x", 0x80020001U);
    host_log_sync("guest", protect, 0U, (void *)0x12345, 555ULL);
    host_log_sync("guest", "Mprotect rx rc=0x%08x va=%p len=%llu %s", 1U, NULL, 0ULL, "private");
    host_log_sync("guest", "user %d ip %s", 1234, "192.0.2.1");
    host_log_sync("untrusted", protect, 1U, NULL, 0ULL);
    host_log_sync(NULL, NULL);
    return 0;
}
''')
        exe = self.root / "loader-log"
        subprocess.run(["cc", "-std=gnu11", "-O1", "-ffunction-sections", "-fdata-sections", "-fshort-wchar",
                        "-Iruntime/linux/include", "-Iruntime/macos/include", "-Iruntime",
                        '-DSSU_PLAYER_DIR="test"', source, "tools/ps5/launcher/console_game.c",
                        "-Wl,--gc-sections", "-o", exe], cwd=ROOT, check=True)
        self.assertEqual(subprocess.check_output([exe], text=True).splitlines(), [
            "Player loader allocation result 0x00000000",
            "Player loader memory protection result 0x8002000d",
            "Player loader shared memory 2 result 0x80020001",
            "Player loader memory protection result 0x00000000",
        ])

    def test_abrupt_exit_and_relaunch(self):
        with subprocess.Popen([self.runner, "hold", self.save], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as first:
            try:
                self.assertEqual(first.stdout.readline(), b"ready\n")
                work = self.root / f"profile.work.{first.pid}"
                (work / "file").write_bytes(b"uncommitted")
                subprocess.run([self.runner, "busy", self.save], check=True, timeout=5)
                self.assertTrue(work.is_dir())
            finally:
                first.communicate(b"\n", timeout=5)
        unrelated = self.root / "profile.work.manual"
        unrelated.mkdir()
        subprocess.run([self.runner, "recover", self.save], check=True, timeout=5)
        self.assertFalse(work.exists())
        self.assertTrue(unrelated.is_dir())
        self.assertEqual((self.save / "file").read_bytes(), b"imported")

    def test_forced_exit_releases_lock_without_losing_decided_commit(self):
        with subprocess.Popen([self.runner, "hold", self.save], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as first:
            try:
                self.assertEqual(first.stdout.readline(), b"ready\n")
                work = self.root / f"profile.work.{first.pid}"
                (work / "file").write_bytes(b"confirmed")
                marker = self.root / "profile.commit"
                marker.write_text(f"ssbu-save-journal 1\nW\t{first.pid}\nF\tfile\nE\n")
                subprocess.run([self.runner, "busy", self.save], check=True, timeout=5)
                self.assertTrue(marker.exists())
                self.assertEqual((self.save / "file").read_bytes(), b"imported")
            finally:
                first.kill()
                first.wait(timeout=5)
        subprocess.run([self.runner, "recover", self.save], check=True, timeout=5)
        self.assertFalse(marker.exists())
        self.assertFalse(work.exists())
        self.assertEqual((self.save / "file").read_bytes(), b"confirmed")

    def test_decided_commit_recovered_before_cleanup(self):
        work = self.root / "profile.work.12345678"
        work.mkdir()
        (work / "file").write_bytes(b"committed")
        marker = self.root / "profile.commit"
        marker.write_bytes(b"ssbu-save-journal 1\nW\t12345678\nF\tfile\nE\n")
        subprocess.run([self.runner, "recover", self.save], check=True)
        self.assertFalse(marker.exists())
        self.assertFalse(work.exists())
        self.assertEqual((self.save / "file").read_bytes(), b"committed")

    def test_failed_commit_keeps_work_and_original(self):
        work = self.root / "profile.work.12345678"
        work.mkdir()
        (work / "file").write_bytes(b"waiting")
        marker = self.root / "profile.commit"
        marker.write_bytes(b"ssbu-save-journal 1\nW\t12345678\nF\t../file\nE\n")
        subprocess.run([self.runner, "invalid", self.save], check=True)
        self.assertTrue(marker.exists())
        self.assertEqual((work / "file").read_bytes(), b"waiting")
        self.assertEqual((self.save / "file").read_bytes(), b"imported")

    def test_fatal_signal_survives_reopen_and_log_rotation(self):
        first = subprocess.run([self.runner, "fault", self.root], timeout=5)
        self.assertEqual(first.returncode, 5)
        subprocess.run([self.runner, "next", self.root], check=True)
        self.assertEqual((self.root / "previous/launch.log").read_text(), "fault\n")
        self.assertEqual((self.root / "launch.log").read_text(), "next\n")
        notes = (self.root / "faults.log").read_text()
        self.assertIn(f"run=123 signal={int(signal.SIGSYS)} ", notes)
        self.assertIn("tid=8 pc=0x2345", notes)
        self.assertIn("last_status_s=35 frames=2100", notes)
        subprocess.run([self.runner, "next", self.root], check=True)
        self.assertEqual((self.root / "faults.log").read_text(), notes)
        self.assertEqual((self.root / "previous/launch.log").read_text(), "next\n")
