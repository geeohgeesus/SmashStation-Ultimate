"""Run the PS5 refresh code and page scanner on ordinary x86-64 hosts."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def run_c(program):
    with tempfile.TemporaryDirectory() as scratch:
        exe = Path(scratch) / "unit"
        subprocess.run([os.getenv("CC") or "cc", "-std=gnu11", "-Wall", "-Werror",
                        "-O2", "-Iruntime", "-x", "c", "-", "-o", exe],
                       cwd=ROOT, input=program, check=True, text=True)
        subprocess.run([exe], cwd=scratch, check=True, timeout=20)


CLOCK = r"""
#include <assert.h>
#include <stdio.h>
#include "ps5/refresh_accounting.h"
static uint64_t tick(uint64_t n) { return 1000000000ull + (n * 1000000000ull + 30) / 60; }
"""


class RefreshAccounting(unittest.TestCase):
    def test_no_double_charge_or_burst_after_early_frames(self):
        run_c(CLOCK + r"""
int main(void) {
    struct Ps5RefreshClock s = {0};
    assert(!ps5_elapsed_misses(&s, tick(0), 0));
    for (unsigned n = 0; n < 12000; n += 2) {
        assert(!ps5_elapsed_misses(&s, tick(n) + 10000000, 0));
        assert(!ps5_elapsed_misses(&s, tick(n+2), 1));
    }
    /* A stalled frame still gets its requested recovery. */
    assert(ps5_elapsed_misses(&s, tick(12000) + 92000000, 5) == 5);
    assert(!ps5_elapsed_misses(&s, tick(12000) + 100000000, 0));
    return 0;
}
""")

    def test_true_60_45_30_and_20_and_delayed_notifications(self):
        run_c(CLOCK + r"""
int main(void) {
    int rates[] = {60,45,30,20};
    for (int r = 0; r < 4; r++) {
        struct Ps5RefreshClock s = {0};
        ps5_elapsed_misses(&s, tick(0), 0);
        for (int i = 1; i <= rates[r]*180; i++) {
            uint64_t now = tick(0) + (uint64_t)i * 1000000000ull / rates[r];
            unsigned raw = (i*60)/rates[r] - ((i-1)*60)/rates[r] - 1;
            assert(ps5_elapsed_misses(&s, now, raw) == raw);
        }
    }
    struct Ps5RefreshClock s = {0};
    ps5_elapsed_misses(&s, tick(0), 0);
    assert(ps5_elapsed_misses(&s, tick(3), 0) == 0);
    assert(ps5_elapsed_misses(&s, tick(4), 2) == 2);
    assert(ps5_elapsed_misses(&s, tick(4), 3) == 3 && !s.credit);
    assert(ps5_elapsed_misses(&s, tick(2), 3) == 3 && !s.credit);
    assert(ps5_elapsed_misses(&s, tick(99), 9) == 9 && !s.credit);
    assert(ps5_elapsed_misses(&s, tick(100), 19) == 19 && !s.credit);
    return 0;
}
""")

    def test_round_totals_with_synthetic_miss_placements(self):
        run_c(CLOCK + r"""
/* Aggregate inputs only. The trace did not record individual timestamps. */
int main(void) {
    const unsigned rows[][3] = {{8270,2354,165810},{7923,2556,165510},
                                 {8790,1865,165540},{226,91,5016}};
    for (int j = 0; j < 4; j++) {
        uint64_t frames = rows[j][0], raw = rows[j][1], ms = rows[j][2];
        for (int pattern = 0; pattern < 3; pattern++) {
            struct Ps5RefreshClock s = {0};
            uint64_t count = 0, prev = 0;
            ps5_elapsed_misses(&s, tick(0), 0);
            for (uint64_t i = 1; i <= frames; i++) {
                uint64_t floor = i * raw / frames;
                if (pattern == 1 && i != frames) floor = floor / 2 * 2;
                if (pattern == 2 && i != frames) floor = floor / 3 * 3;
                uint64_t n = floor - prev;
                uint64_t now = tick(0) + i * ms * 1000000ull / frames;
                uint64_t kept = ps5_elapsed_misses(&s, now, n);
                assert(kept <= n);
                count += 1 + kept;
                prev = floor;
            }
            uint64_t want = (ms * 60 + 500) / 1000;
            assert(count <= want + 1 && count + 3 >= want);
        }
    }
    return 0;
}
""")

    def test_game_hook_status_and_clock_ownership(self):
        source = (ROOT / "runtime/hle_frame_rate.c").read_text()
        start = source.index("void ps5_account_refresh(")
        hook = source[start:source.index("\n#endif", start)]
        run_c(CLOCK + r"""
#include <stdlib.h>
#include <string.h>
typedef uint64_t u64;
typedef uint32_t u32;
static u64 last_ns, requested, allowed;
static u32 FR_SPEED, FR_STEP = 60;
static int rt_refresh_mult = 1, written, rb_on, rb_fast, fixed, rb_fight, catchup, replay, menu, bad;
static double speed = 1.0;
#define rb_net_fixed_clock() fixed
#define rb_net_fight_now() rb_fight
#define rb_vi_catchup() catchup
#define input_seq_on() replay
#define menu_is_open() menu
#define display_speed() speed
#define checked() (!bad)
#define ld32(p) _Generic((p), u32: (u32)(p), default: *(u32*)(uintptr_t)(p))
#define ld64(p) (*(u64*)(uintptr_t)(p))
#define st64(p,v) (*(u64*)(uintptr_t)(p)=(v))
#define st32(p,v) (*(u32*)(uintptr_t)(p)=(v))
static void ps5_refresh_charge(u64 n, u64 a) { requested += n; allowed += a; }
""" + hook + r"""
int main(void) {
    u32 status = 0; u64 count = 0;
    u64 args[8] = {(uintptr_t)&status,0,(uintptr_t)&count};
    const char *modes[] = {"local","online","ready"};
    for (int j=0; j<3; j++) {
        setenv("OPENSMASH_SESSION_MODE",modes[j],1);
        ps5_account_refresh(args,0);
        count = status = 0;
        last_ns = tick(0); ps5_account_refresh(args,1);
        last_ns += 10000000; ps5_account_refresh(args,1);
        count=1; status=j==0 ? 0xF0044007u : j==1 ? 0xF0044005u : 0;
        last_ns = tick(2); ps5_account_refresh(args,1);
        assert(!count && !status && requested == j+1 && !allowed);
    }
    last_ns=tick(5); count=2; status=0xF0044005u;
    ps5_account_refresh(args,1);
    assert(count==2 && status==0xF0044005u && allowed==2);
    last_ns+=1000000; count=1; status=0x12345678;
    ps5_account_refresh(args,1);
    assert(count==1 && status==0x12345678);
    int *flags[] = {&written,&rb_on,&rb_fast,&fixed,&rb_fight,&catchup,&replay,&menu,&bad};
    for (unsigned i=0; i<sizeof flags/sizeof *flags; i++) {
        *flags[i]=1; count=1; status=0xF0044007u;
        for (int k=0;k<3;k++) { last_ns+=1000000; ps5_account_refresh(args,1); }
        assert(count==1 && status==0xF0044007u);
        *flags[i]=0;
        last_ns+=1000000; ps5_account_refresh(args,1);
        assert(count==1 && status==0xF0044007u);
    }
    for (int k=0;k<5;k++) {
        last_ns+=1000000;
        rt_refresh_mult=k==0 ? 2:1; speed=k==1 ? 0.5:1;
        FR_SPEED=k==2; FR_STEP=k==3 ? 30:60;
        ps5_account_refresh(args,k!=4);
        assert(count==1 && status==0xF0044007u);
    }
    return 0;
}
""")

    def test_bitmap_matches_exact_ranges_order_and_reset(self):
        run_c(r"""
#include <assert.h>
#include <stdlib.h>
#include "ps5/watch_bitmap.h"
static unsigned seed=71;
static unsigned rnd(void) { seed = seed*1664525+1013904223; return seed; }
int main(void) {
    unsigned char a[1024], b[1024];
    for (int r=0; r<12000; ++r) {
        size_t bytes = 1 + rnd()%sizeof a, end=bytes*8-(rnd()%8), lo=rnd()%(end+1);
        for (size_t j=0; j<bytes; ++j)
            a[j]=b[j]=r%4==0 ? 0 : r%4==1 ? 255 : r%4==2 ? rnd()>>24 : (rnd()%197==0);
        size_t p=lo, q=lo, limit = r%7 ? rnd()%130 : end+1;
        while (limit--) {
            while (p<end && !(a[p/8] & (1u<<(p%8)))) ++p;
            q=ps5_next_page(b,q,end);
            assert(p==q);
            if (q==end) break;
            if (r&4) {
                a[p/8] &= ~(1u<<(p%8)); b[q/8] &= ~(1u<<(q%8));
            }
            ++q; ++p;
        }
        assert(!memcmp(a,b,bytes));
    }
    assert(ps5_next_page(NULL,0,0)==0);
    return 0;
}
""")
