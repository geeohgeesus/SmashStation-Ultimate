import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "posix" and shutil.which("cc"), "requires a POSIX C compiler")
class TextureSampleTests(unittest.TestCase):
    def test_renderer_hash_with_fragmented_and_released_pages(self):
        renderer = (ROOT / "runtime/gpu_vk.c").read_text()
        hash_code = renderer[renderer.index("static u64 sample_hash("):renderer.index("static void warn_texture(")]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "samples.c"
            program = Path(directory) / "samples"
            source.write_text(PRELUDE + hash_code + EXERCISE)
            subprocess.run(["cc", "-std=gnu11", "-O2", "-I", str(ROOT), str(source), "-o", str(program)], check=True)
            subprocess.run([str(program)], check=True)


PRELUDE = r'''
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <ucontext.h>
#include <unistd.h>
#include "runtime/ps5/guest_buffer.inc"

#define __PROSPERO__ 1
#define P(T, n) ((T *)(uintptr_t)(n))
typedef uint64_t u64;
typedef uint32_t u32;
enum { PAGES = 64, PAGE = 4096 };
static uint8_t *base;
static int layout[PAGES], known_missing[PAGES], reclaimed = -1;
static struct { uint64_t fault; } gone;
static u64 gpu_va_to_guest(u64 va) {
    if (va / PAGE >= PAGES || layout[va / PAGE] < 0) return 0;
    return (uintptr_t)(base + layout[va / PAGE] * PAGE + va % PAGE);
}
static int gone_in(const void *src, size_t n) {
    size_t off = (const uint8_t *)src - base;
    return known_missing[off / PAGE] || known_missing[(off + n - 1) / PAGE];
}
static void gone_note(void) {
    size_t page = ((uint8_t *)(uintptr_t)gone.fault - base) / PAGE;
    if (page >= PAGES) abort();
    known_missing[page] = 1;
}
static void signal_fault(int sig, siginfo_t *info, void *context) {
    const ucontext_t *interrupted = context;
    guest_buffer_fault((uintptr_t)info->si_addr, &interrupted->uc_sigmask);
    _exit(128 + sig);
}
static void read_gpu(u64 va, u32 n, void *dst) {
    uint8_t *out = dst;
    for (u32 i = 0; i < n; i++) {
        const uint8_t *p = P(const uint8_t, gpu_va_to_guest(va + i));
        out[i] = p && (p - base) / PAGE != reclaimed && !gone_in(p, 1) ? *p : 0;
    }
}
'''

EXERCISE = r'''
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "check failed at %d\n", __LINE__); return 1; } } while (0)
int main(void) {
    base = mmap(NULL, PAGE * PAGES, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    CHECK(base != MAP_FAILED);
    for (unsigned i = 0; i < PAGE * PAGES; i++) base[i] = (uint8_t)((i * 97) ^ (i >> 8));
    struct sigaction sa = {0};
    sa.sa_sigaction = signal_fault; sa.sa_flags = SA_SIGINFO; sigemptyset(&sa.sa_mask);
    sigaddset(&sa.sa_mask, SIGUSR2);
    CHECK(sigaction(SIGSEGV, &sa, NULL) == 0 && sigaction(SIGBUS, &sa, NULL) == 0);
    const u32 offsets[] = {0, 3, 63, 4091, 4096, 8200};
    ps5_sample_trial = 1;
    for (int mode = 0; mode < 3; mode++) {
        for (int p = 0; p < PAGES; p++)
            layout[p] = mode == 0 ? p : mode == 1 ? (p * 13) % PAGES : p % 3 ? (p * 13) % PAGES : -1;
        u32 seed = 1059;
        for (unsigned i = 1; i <= 400; i++) {
            seed = seed * 1664525u + 1013904223u;
            u64 size = i <= 260 ? i : 261 + seed % (PAGE * 55);
            for (unsigned k = 0; k < sizeof offsets / sizeof *offsets; k++) {
                u64 va = offsets[k], start = mode == 0 ? gpu_va_to_guest(va) : 0;
                CHECK(texture_sample_hash(va, size, start) == sample_hash(va, size));
            }
        }
    }
    for (int p = 0; p < PAGES; p++) layout[p] = p;
    reclaimed = 2;
    CHECK(mprotect(base + reclaimed * PAGE, PAGE, PROT_NONE) == 0);
    uint64_t direct = ps5_sample_direct;
    u64 expected = sample_hash(0, 4 * PAGE);
    CHECK(texture_sample_hash(0, 4 * PAGE, 0) == expected);
    CHECK(known_missing[reclaimed] && ps5_sample_direct == direct + 1);
    CHECK(texture_sample_hash(0, 4 * PAGE, 0) == expected);
    CHECK(ps5_sample_direct == direct + 1 && ps5_sample_fast && ps5_sample_checked && !ps5_sample_failed);
    uint64_t word = 5, copy = 0, fault = 0;
    CHECK(rt_checked_guest_buffer(&copy, &word, sizeof word, 0, &fault) == 1 && copy == 5);
    CHECK(rt_checked_guest_buffer(&copy, &word, sizeof word, 1, &fault) == 1);
    word = 1;
    CHECK(rt_checked_guest_buffer(&copy, &word, sizeof word, 1, &fault) == 0);
    sigset_t original, before, after;
    CHECK(pthread_sigmask(SIG_SETMASK, NULL, &original) == 0);
    before = original;
    sigaddset(&before, SIGUSR1);
    sigdelset(&before, SIGUSR2);
    sigdelset(&before, SIGSEGV);
    sigdelset(&before, SIGBUS);
    CHECK(pthread_sigmask(SIG_SETMASK, &before, NULL) == 0);
    for (int baseline = 0; baseline <= 1; ++baseline) {
        ps5_guest_reads_save_mask(baseline);
        for (int compare = 0; compare <= 1; ++compare) {
            const void *released = base + reclaimed * PAGE;
            CHECK(rt_checked_guest_buffer(&copy, released, sizeof copy, compare, &fault) == -1);
            CHECK(fault == (uintptr_t)released);
            CHECK(pthread_sigmask(SIG_SETMASK, NULL, &after) == 0);
            CHECK(sigismember(&after, SIGUSR1) && !sigismember(&after, SIGUSR2));
            CHECK(!sigismember(&after, SIGSEGV) && !sigismember(&after, SIGBUS));
            CHECK(rt_checked_guest_buffer(&copy, &word, sizeof copy, 0, &fault) == 1 && copy == word);
        }
    }
    CHECK(pthread_sigmask(SIG_SETMASK, &original, NULL) == 0);
    return munmap(base, PAGE * PAGES) != 0;
}
'''
