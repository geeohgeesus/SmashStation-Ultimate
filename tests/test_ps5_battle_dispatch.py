"""CPU dispatch regression tests. No console, game image or mod files needed."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CC = shutil.which("clang") or shutil.which("cc")


@unittest.skipUnless(CC, "C compiler required")
class BattleDispatch(unittest.TestCase):
    def check_c(self, src, *flags):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "case"
            subprocess.run([CC, "-std=gnu11", "-O2", "-I", str(ROOT / "runtime"),
                            *flags, "-x", "c", "-", "-o", str(exe)],
                           input=src, text=True, check=True)
            subprocess.run([str(exe)], check=True, timeout=15)

    def test_lookup(self):
        host = (ROOT / "runtime/host.c").read_text()
        lookup = host[host.index("#define LOOKUP_CACHE "):host.index("void rt_call(Cpu *c, u64 guest_addr) {")]
        src = r"""
#include <stdlib.h>
#include <assert.h>
#include "recomp.h"
#include "guest_address.h"
#define SLOT_BASE 0x7000000000ull
#define SLOT_SHIFT 24
#define SLOT_COUNT 1024
#define CLONE_FLAG 0x8000u
struct Mod { u64 base, text_size; const char *name; };
struct Mod *modules[1];
GuestFn **code[1];
u16 slot_module[SLOT_COUNT];
struct Clone { u64 base, text_size; GuestFn **code, **odd; char *name; } clones[1];
struct Native { GuestFn *fn; const char *name; } natives[3];
u32 native_count;
_Thread_local u32 last_native;
_Noreturn void rt_fatal(const char *s,...){abort();}
char *rt_describe(u64 a,char*b,int i){return b;}
u64 rt_moved_in_13_0_5(u64 a){return a+4;}
void stub(Cpu*c){c->x[1]++;}
void other(Cpu*c){c->x[1]--;}
""" + lookup + r"""
static void unresolved(Cpu*c){c->x[1]=last_native;}
int main(void) {
    Cpu cpu={0};
    RtCache cache={0};
    natives[0].fn=stub;
    natives[1].fn=natives[2].fn=unresolved;
    native_count=3;
    rt_lookup_cached(NATIVE_BASE+16,&cache)(&cpu);
    assert(cpu.x[1]==1 && !cache.fn);
    rt_lookup_cached(NATIVE_BASE+32,&cache)(&cpu);
    assert(cpu.x[1]==2 && !cache.fn);
    assert(rt_lookup(NATIVE_BASE)==stub);
#ifdef __PROSPERO__
    assert(last_native==2);
#else
    assert(last_native==0);
#endif
    struct Mod mod={0x7100000000ull,8,"main"};
    GuestFn *maincode[2]={NULL,stub};
    slot_module[256]=1;modules[0]=&mod;code[0]=maincode;
    assert(rt_lookup(mod.base)==stub && rt_lookup(mod.base+4)==stub);
    maincode[1]=other;
    memset(lookup_cache,0,sizeof lookup_cache);
    assert(rt_lookup(mod.base+4)==other && rt_lookup(mod.base)==other);
    GuestFn *normal[]={stub,other},*odd[]={other,stub};
    clones[0]=(struct Clone){SLOT_BASE,8,normal,odd,"custom"};
    slot_module[0]=CLONE_FLAG|1;
    assert(rt_lookup(SLOT_BASE)==stub && rt_lookup(SLOT_BASE+1)==other);
    assert(rt_lookup(SLOT_BASE+4)==other && rt_lookup(SLOT_BASE+5)==stub);
    assert(rt_lookup_cached(SLOT_BASE+5,&cache)==stub && cache.fn==stub);
    return 0;
}
"""
        self.check_c(src, "-D__PROSPERO__")
        self.check_c(src)

    def test_tracker_integrity_and_fallback(self):
        self.check_c(r"""
#include <assert.h>
#include <stdlib.h>
#include "ps5/effect_tracker.h"
static void set(Cpu *c) {abort();}
static void clear(Cpu *c) {abort();}
static void changed(Cpu *c) {abort();}
int main(void) {
    static _Alignas(16) u8 data[0x60000];
    static GuestFn *table[0x1f000/4];
    u64 base=(u64)(uintptr_t)data-RT_MEMBASE;
    u64 at=base+0x9bb4, end=base+0x9bf4;
    RtFunc funcs[]={{at,set},{end,clear}};
    RtSym exports[]={{"set_current_exe_obj",at},{"unset_current_exe_obj",end}};
    RtModule mod={.name="one_slot_eff",.base=base,.image_size=sizeof data,.text_size=0x1f000,
                  .funcs=funcs,.func_count=2,.exports=exports,.export_count=2,
                  .build_id="094A6F4BC185149F38FCE2212966BEA994063E57BC0E4D60DB8FEF4709D096A4"};
    table[0x9bb4/4]=set; table[0x9bf4/4]=clear;
    SsuEffectTracker a=ssu_effect_binding(&mod,at,table), b=ssu_effect_binding(&mod,end,table);
    Cpu c={0};
    for(unsigned i=0;i<256;i++) {
        c.sp=base+0x58000+(i&15);c.x[0]=base+0x100;
        st32(c.x[0]+8,0x80123400u+i);
        c.x[2]=i+65536;c.fpsr=i*2;c.fpcr=i;
        Cpu before=c;
        assert(ssu_effect_apply(&c,&a));
        assert(ld32(base+0x52fb0)==0x80123400u+i);
        assert(memcmp(&c,&before,sizeof c)==0);
        assert(!memcmp(data+0x57c00,&before,offsetof(Cpu,fpcr)));
        c.x[0]=0;
        assert(ssu_effect_apply(&c,&b));
        assert(ld32(base+0x52fb0)==0x50000000u);
    }
    table[0x9bb4/4]=changed;
    assert(!ssu_effect_apply(&c,&a));
    assert(!ssu_effect_binding(&mod,at+4,table).entry);
    exports[0].name="other";
    assert(!ssu_effect_binding(&mod,at,table).entry);
    mod.image_size=0x52fb0;
    assert(!ssu_effect_binding(&mod,end,table).entry);
    mod.image_size=sizeof data;mod.build_id="different";
    assert(!ssu_effect_binding(&mod,end,table).entry);
    return 0;
}
""", "-D__PROSPERO__")
