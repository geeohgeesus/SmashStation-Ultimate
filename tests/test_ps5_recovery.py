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
#include "hle_fs.c"
void rb_guest_writing(void *p, u64 n) { (void)p; (void)n; }

static SsuFaultLog record;
static void synthetic_fault(int sig) {
    ssu_record_fault(&record, sig, 31, 8, 0x2345, 0);
    _exit(5);
}

int main(int argc, char **argv) {
    assert(argc == 3);
    const char *action = argv[1], *path = argv[2];
    if (!strcmp(action, "privacy")) {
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
