"""Exercise the actual PS5 first-present code against a fake clock and display."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / "runtime"
VK = (SRC/"gpu_vk.c").read_text()

def extract(start, end="\n}"):
    pos=VK.index(start)
    return VK[pos:VK.index(end,pos)+len(end)]

class Startup(unittest.TestCase):
    def run_c(self, body):
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder)/"check"
            subprocess.run(["clang", "-std=gnu11", "-O2", "-Wall", "-Werror", "-x", "c",
                            "-o", str(exe), "-"],input=body,text=True,check=True)
            env=os.environ.copy()
            env.pop("SSBU_SHADER_PREWARM_WAIT",None)
            subprocess.run([str(exe)],env=env,check=True,capture_output=True,timeout=5)

    def test_optional_wait_and_overrides(self):
        self.run_c(r"""
#include <stdio.h>
#include <stdlib.h>
#include <assert.h>
#define __PROSPERO__
typedef unsigned long long u64;
typedef long LONG;
typedef struct { LONG done; unsigned n; } WarmGroup;
static WarmGroup warm_groups[1];
#define WG_BOOT 0
static int warm_running=1, warm_urgent=1, warm_ngroups=1;
static unsigned warm_nrecords=256, warm_threads_all=14, warm_threads_bg=4;
static long long vk_stat_warm_pipelines;
static int paused, complete_at;
static u64 elapsed;
#define GetTickCount64() elapsed
#define InterlockedExchange(p,v) (*(p)=(v))
static void prepare_wait(void) { }
static void watchdog_pause(int on) { assert(on!=paused); paused=on; }
static void display_loading_note(const char *s) { (void)s; }
static void Sleep(int ms) {
    assert(paused && warm_urgent && ms>0);
    elapsed+=ms;
    if (complete_at && elapsed >= (u64)complete_at) warm_groups[0].done=100;
    assert(elapsed < 1000);
}
""" + extract("static int warm_group_left(const WarmGroup *g) {","; }") + "\n" +
        extract("static void vk_warm_gate(void) {") + r"""
static void check_wait(const char *option, int done, int end, int expected) {
    if (option) setenv("SSBU_SHADER_PREWARM_WAIT",option,1);
    else unsetenv("SSBU_SHADER_PREWARM_WAIT");
    warm_groups[0]=(WarmGroup){done,100};
    elapsed=0; complete_at=end; warm_urgent=1;
    vk_warm_gate();
    assert(!paused && !warm_urgent && elapsed==(u64)expected);
    assert(warm_running && warm_groups[0].done==(end && expected>=end ? 100 : done));
}
int main(void) {
    check_wait(NULL,100,0,0);
    check_wait(NULL,10,40,40);
    check_wait(NULL,0,0,240);
    check_wait("",0,0,240);
    check_wait("0",0,0,0);
    check_wait("0.40",0,0,400);
    warm_nrecords=0; check_wait(NULL,0,0,0);
}
""")

    def test_boot_and_fight_workers(self):
        a=VK.index("        u32 active = warm_urgent")
        b=VK.index("        if (!worker && id >= active)",a)
        self.run_c(r"""
#include <assert.h>
#define __PROSPERO__
#define WG_BOOT 0
typedef unsigned u32;
typedef struct { int open; } Group;
static Group warm_groups[1];
static int warm_group_open(Group *g) { return g->open; }
static u32 warm_threads_all=14, warm_threads_bg=4;
static u32 count(int warm_urgent, int vk_gated, int boot) {
  warm_groups[0].open=boot;
""" + VK[a:b] + r"""
  return active;
}
int main(void) {
  assert(count(1,0,1)==14);
  assert(count(1,0,0)==4);
  assert(count(0,1,0)==4);
  assert(count(1,1,0)==14);
}
""")

    def test_deferred_display(self):
        a=VK.index("        /* An empty guest buffer")
        b=VK.index("#else",a)
        self.run_c(r"""
#include <assert.h>
typedef unsigned long long u64;
static int vk_gated, ps5_late_display, has_source, made, bound, warmed;
static u64 ps5_gate_ns;
#define InterlockedExchange(p,v) (*(p)=(v))
static u64 rt_now_ns(void) { static u64 ticks; return ++ticks; }
static int find_color(int g) { assert(g); return has_source; }
static void vk_warm_gate(void) { assert(!bound); ++warmed; }
static void bind_ps5_display(void) { assert(vk_gated && has_source && !made); ++bound; ps5_late_display=0; }
static void make_swapchain(void) { assert(!ps5_late_display); ++made; }
static void first_or_recreated_frame(int guest) {
""" + VK[a:b] + r"""
}
int main(void) {
    ps5_late_display=1;
    first_or_recreated_frame(1);
    assert(!bound && !warmed && !made);
    has_source=1;
    first_or_recreated_frame(1);
    first_or_recreated_frame(1);
    assert(bound==1 && warmed==1 && made==2 && ps5_gate_ns==1);
    vk_gated=bound=warmed=made=0;
    first_or_recreated_frame(1);
    assert(!bound && warmed==1 && made==1);
}
""")

    def test_display_and_worker_order(self):
        owner=extract('static VkResult take_ps5_display(')
        self.assertLess(owner.index('ps5_loading_screen(1)'),owner.index('ps5_display_surface('))
        self.assertEqual(VK.count('ps5_display_surface('),1)
        self.assertIn('if (vk_surface) read_present_modes();',VK)
        bound=extract('static void bind_ps5_display(void) {')
        self.assertLess(bound.index('vkGetPhysicalDeviceSurfaceSupportKHR'),bound.index('read_present_modes()'))
        self.assertIn('if (ps5_loading_screen) (void)gpu_threaded();',(SRC/"host.c").read_text())
        self.assertIn('if (ps5_loading_screen) ps5_prepare_renderer();',(SRC/"gpu_queue.c").read_text())
        self.assertIn('void ps5_prepare_renderer(void) { start(); }',(SRC/"gpu_backend.c").read_text())
