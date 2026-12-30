"""Private diagnostic unit, cache boundaries and deterministic elapsed-time accounting."""
from pathlib import Path
import sys
import unittest
from test_ps5_battle import run_c

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools/ps5/launcher"))
import battle_profile as bp
import cache_compat as cc
import game_dll


class BattleJobs(unittest.TestCase):
    def test_meter_nested(self):
        run_c(r"""
#include "ps5/battle_jobs.h"
#include <assert.h>
int main(void) {
    struct JobWalk j = {0};
    struct JobSample m = {0};
    struct JobVisit v = job_begin(&j, 10);
    struct JobVisit a = job_begin(&j, 15);
    struct JobVisit b = job_begin(&j, 20);
    job_end(&j,b,21,0x22,35);
    job_end(&j,a,1,0x22,45);
    a=job_begin(&j,46);
    job_end(&j,a,22,0x3724ab0,51);
    job_end(&j,v,1,0x11,60);
    assert(job_finish(&j,80,70));
    assert(j.data.covered==50 && j.data.wall-j.data.covered==30);
    assert(j.data.site[0].self==30 && j.data.site[0].inclusive==80);
    assert(j.data.site[0].calls==2 && j.data.site[0].longest==15);
    assert(j.data.site[20].self==15 && j.data.site[21].self==5);
    job_merge(&m,&j.data);
    job_merge(&m,&j.data);
    assert(m.roots==2 && m.calls==8 && m.covered==100 && m.cpu==140);
    assert(m.site[0].calls==4 && m.site[0].self==60);
    int groups=0;
    for(int i=0;i<JOB_TARGETS;i++) if(m.targets[i].calls) {
        assert(m.targets[i].calls==2);
        groups++;
    }
    assert(groups==4 && !m.overflow);
    assert(job_band(11999999)==0 && job_band(12000000)==1);
    assert(job_band(19999999)==1 && job_band(20000000)==2);
}
""")

    def test_unwind_and_overflow(self):
        run_c(r"""
#include "ps5/battle_jobs.h"
#include <assert.h>
int main(void) {
    struct JobWalk j={0};
    struct JobVisit v=job_begin(&j,100);
    job_begin(&j,110);
    job_end(&j,v,1,4,200);
    assert(!job_finish(&j,200,200));
    job_reset(&j);
    job_end(&j,v,1,4,201);
    assert(!j.lost && !j.depth && !j.data.calls);
    for(unsigned i=1;i<=600;++i) {
        v=job_begin(&j,i*10);
        job_end(&j,v,(i%22)+1,i*4,i*10+7);
    }
    assert(job_finish(&j,7000,6010) && j.data.covered==4200 && j.data.calls==600);
    assert(j.data.overflow>0);
    assert(!job_finish(&j,3499,3499));
    job_reset(&j);
    v=job_begin(&j,5);
    job_end(&j,v,1,4,1);
    assert(!job_finish(&j,10,9));
}
""")

    def test_exact_sites(self):
        blocks = []
        for i, (entry, size) in enumerate(bp.UNITS):
            body = ["void f_%x(Cpu *c) {" % (bp.BASE + entry)]
            for site in bp.SITES:
                if entry <= site < entry + size:
                    body.append("{ x_30 = 0x%Xull; rt_lookup(t_)(c); }" % (bp.BASE + site))
            if i == 1:
                body.append("    __attribute__((musttail)) return t_(c);")
            blocks.append("\n".join(body + ["}"]))
        src = "\n".join(blocks)
        dst = bp.instrument(src)
        self.assertEqual(dst.count("rt_lookup(t_)(c);"), 20)
        self.assertEqual(dst.count(bp.GATE), 1)
        self.assertIn("0x7103725344ull; " + bp.GATE, dst)
        self.assertEqual(dst.count("return t_(c)"), 1)
        for bad in (src.replace("0x7103725080", "0x71037250F0"), src.replace("rt_lookup(t_)(c);", "", 1),
                    src.replace("return t_(c)", "return")):
            with self.assertRaises(ValueError):
                bp.instrument(bad)

    @staticmethod
    def inner_sample():
        lines = [f"GuestFn {bp.ORIGINAL};", f"void {bp.ORIGINAL}(Cpu *c) {{", "u64 x_2=999, x_30, t_=1;"]
        for i, pc in enumerate(bp.INNER, 1):
            fn = f"f_{bp.BASE + bp.DIRECT[i]:x}" if i in bp.DIRECT else "rt_lookup(t_)"
            lines.append(f"x_30 = 0x{bp.BASE + pc:x}ull; c->x[30] = x_30; {fn}(c);")
        lines.append("{ " + bp.TAIL_LOOKUP + " c->x[2] = x_2; " + bp.TAIL_RETURN + " }")
        return "\n".join(lines + ["}"])

    def test_inner_sites(self):
        result = bp.instrument_inner(self.inner_sample())
        self.assertNotIn("ssu_job_call(", result)
        self.assertEqual(result.count(bp.TAIL_RETURN), 1)
        self.assertEqual(result.count("rt_lookup(t_)"), 16)
        self.assertEqual(result.count(bp.TAIL_DISPATCH), 1)

    @staticmethod
    def method_sample(i):
        at = bp.BASE + bp.METHODS[i][0]
        lines = [f"GuestFn f_{at:x};", f"void f_{at:x}(Cpu *c) {{ u64 x_30, t_=1;"]
        for off in bp.RESUMES:
            lines.append(f"x_30 = 0x{at + off:X}ull; c->x[30] = x_30; rt_lookup(t_)(c);")
        return "\n".join(lines + ["}"])

    def test_reject_changed_callbacks(self):
        for i in range(8):
            raw = self.method_sample(i)
            dst = bp.instrument_method(raw, i)
            for n in range(3*i+1,3*i+4):
                call = bp.CALLBACK_GATE if n == 6 else f"ssu_job_call(c,t_,{n}u,rt_lookup(t_));"
                self.assertEqual(dst.count(call), 1)
            with self.assertRaises(ValueError):
                bp.instrument_method(raw.replace("rt_lookup(t_)(c);", "", 1), i)
            with self.assertRaises(ValueError):
                bp.instrument_method(raw.replace(raw.splitlines()[2], raw.splitlines()[3]), i)

    @staticmethod
    def dispatch_sample():
        return ("GuestFn f_71017f2fa0;\nvoid f_71017f2fa0(Cpu *c) { u64 x_2=selected, x_8=88; "
                + bp.TAIL_LOOKUP + " c->x[2] = x_2; c->x[8] = x_8; " + bp.TAIL_RETURN + " }")

    def test_reject_changed_dispatch(self):
        for text in ["c->x[8] = x_8;", "c->x[2] = x_2;", bp.TAIL_LOOKUP, bp.TAIL_RETURN]:
            with self.assertRaises(ValueError):
                bp.instrument_dispatch(self.dispatch_sample().replace(text, ""))

    def test_reject_inner_changes(self):
        src = self.inner_sample()
        for before, after in (("71017f308c", "71017f30a8"), ("7103726af0", "7103726af4"),
                              ("rt_lookup(t_)(c);", ""), ("rt_lookup(x_2)", "rt_lookup(x_1)"),
                              ("c->x[2] = x_2;", "c->x[2] = x_1;"), (bp.TAIL_RETURN, "return;")):
            with self.subTest(before=before), self.assertRaises(ValueError):
                bp.instrument_inner(src.replace(before, after, 1))

    def test_inner_execution_and_redirection(self):
        # Exercise the emitted code with controlled entry points. The real
        # companion is built with Clang. This harness also runs with GCC.
        aliases = "\n".join(f"#define f_{bp.BASE + n:x} step" for n in bp.DIRECT.values())
        sample = bp.instrument_inner(self.inner_sample().replace("x_2=999","x_2=0x71017f2fa0ull"))
        sample += "\n" + bp.instrument_dispatch(self.dispatch_sample())
        sample += "".join(bp.instrument_method(self.method_sample(i),i) for i in range(8))
        sample += bp.route_code()
        sample = sample.replace("__attribute__((musttail)) ", "")
        stubs = "\n".join(f"void f_{bp.BASE+n:x}(Cpu *c) {{ assert(0); }}" for n,_ in bp.METHODS)
        lookup = "\n".join(f"if (t==0x{bp.BASE+n:x}ull) return f_{bp.BASE+n:x};" for n,_ in bp.METHODS)
        choices = ",".join(f"0x{bp.BASE+n:x}ull" for n,_ in bp.METHODS)
        run_c(r"""
#include <assert.h>
typedef unsigned long long u64;
typedef struct { u64 x[31]; } Cpu;
typedef void GuestFn(Cpu *);
static unsigned lookups, next, steps, redirects, parent, methods;
static u64 selected;
static int hooked;
void step(Cpu *c) { assert(c->x[30]); ++steps; }
void f_7101850f60(Cpu *c) { assert(0); }
void ssu_profile_callback(Cpu *c) { assert(0); }
void f_71017f2fa0(Cpu *c) { assert(0); }
""" + stubs + r"""
void f_71017f3040(Cpu *c) { assert(0); }
void redirect(Cpu *c) { ++redirects; }
GuestFn *rt_lookup(u64 t) {
    ++lookups;
    if (t==1) return step;
    if (t==0x71017f3040ull) return hooked==1 ? redirect : f_71017f3040;
    if (t==0x71017f2fa0ull) return hooked==2 ? redirect : f_71017f2fa0;
    if (hooked==3) return redirect;
""" + lookup + r"""
    return redirect;
}
void ssu_job_call(Cpu *c, u64 addr, unsigned site, GuestFn *fn) {
    if (site==28) ++parent;
    else if (site==29 || site==26) assert(fn==redirect);
    else if (site==27) assert(c->x[30]==0x71017f35c8ull && c->x[2]==addr);
    else if (site==25) {
        assert(addr==selected && c->x[2]==selected && c->x[8]==88);
        assert(c->x[30]==0x71017f35c8ull);
        ++methods;
    }
    else { assert(site==++next); assert(addr==1); }
    fn(c);
}
""" + aliases + "\n" + sample + "\nvoid invoke(Cpu *c, u64 t_) " + bp.GATE + r"""
int main(void) {
    Cpu c={0};
    u64 choices[]={""" + choices + r"""};
    for (unsigned i=0;i<8;i++) {
        selected=choices[i];
        invoke(&c,0x71017f3040ull);
        assert(next==3*(i+1) && methods==i+1);
    }
    assert(steps==8*25 && parent==8 && lookups==8*22 && !redirects);
    for(hooked=1;hooked<=3;hooked++) invoke(&c,0x71017f3040ull);
    invoke(&c,0x71017f3044ull);
    selected=331; hooked=0; invoke(&c,0x71017f3040ull);
    assert(redirects==5 && methods==8 && next==24 && parent==11);
}
""")

    @staticmethod
    def step_sample():
        body = [f"GuestFn {bp.STEP_SYMBOL};", f"void {bp.STEP_SYMBOL}(Cpu *c) {{",
                "u64 x_30, t_ = 4;"]
        for resume, dest in bp.STEP_CALLS:
            run = f"f_{bp.BASE + dest:x}" if dest is not None else "rt_lookup(t_)"
            body.append(f"x_30 = 0x{bp.BASE+bp.STEP[0]+resume:x}ull; c->x[30] = x_30; {run}(c);")
        return "\n".join(body + ["}"])

    def test_step_sites_and_changed_input(self):
        original = self.step_sample()
        result = bp.instrument_step(original)
        self.assertEqual(len(set(k for k, _ in bp.STEP_CALLS)), 108)
        self.assertEqual(result.count("ssu_job_call("), 108)
        self.assertEqual(result.count("rt_lookup(t_)"), 9)
        for i, (pc, dest) in enumerate(bp.STEP_CALLS, 30):
            self.assertEqual(result.count(f",{i}u,"), 1)
        for changed in (original.replace("rt_lookup(t_)(c);", "rt_lookup(t_);", 1),
                        original.replace("0x710135f5b4", "0x710135f5e4", 1),
                        original.replace("f_71016d5e50", "f_71016d5e54", 1),
                        original.replace(original.splitlines()[-2], "")):
            with self.assertRaises(ValueError):
                bp.instrument_step(changed)

    def test_step_all_sites_and_redirect(self):
        original = (f"GuestFn {bp.CALLBACK_SYMBOL};\nvoid {bp.CALLBACK_SYMBOL}(Cpu *c) {{\n"
                    f"c->x[30] = 0x7101850f74ull; {bp.STEP_SYMBOL}(c);\n}}")
        with self.assertRaises(ValueError):
            bp.instrument_callback(original.replace("1850f74", "1850f78"))
        aliases = "\n".join(f"#define f_{bp.BASE+dest:x} step" for _, dest in bp.STEP_CALLS if dest)
        run_c(r"""
#include <assert.h>
#include "ps5/battle_jobs.h"
typedef unsigned long long u64;
typedef struct { u64 x[31]; } Cpu;
typedef void GuestFn(Cpu *);
static struct JobWalk w;
static int redirected, steps, lookups, calls;
static u64 tick;
void f_7101850f60(Cpu *c) { assert(0); }
void f_710135ca00(Cpu *c) { assert(0); }
void ssu_profile_deep_0(Cpu *c) { assert(0); }
void step(Cpu *c) { assert(c->x[30]); ++steps; }
void other(Cpu *c) { ++calls; }
GuestFn *rt_lookup(u64 dest) {
    ++lookups;
    if (dest==4) return step;
    return redirected ? other : f_7101850f60;
}
void ssu_job_call(Cpu *c, u64 addr, unsigned site, GuestFn *fn) {
    struct JobVisit v=job_enter(&w,site,++tick);
    ++job_current(&w)->reads;
    fn(c);
    job_end(&w,v,site,(uint32_t)addr,++tick);
}
""" + aliases + "\n" + bp.instrument_step(self.step_sample()) + "\n" +
              bp.instrument_callback(original) + "\nvoid invoke(Cpu *c, u64 t_) " + bp.CALLBACK_GATE + r"""
int main(void) {
    Cpu c={0};
    invoke(&c,0x7101850f60ull);
    assert(job_finish(&w,tick,tick));
    assert(steps==108 && lookups==10 && w.data.calls==110 && !w.data.overflow);
    unsigned long long mask[JOB_WORDS];
    job_mask(&w.data,mask);
    assert(mask[0]==((~0ull << 29) | 32ull) && mask[1]==~0ull && mask[2]==1023);
    for(unsigned i=29;i<137;i++) {
        struct JobRow *row=w.data.site+i;
        assert(row->calls==1 && row->reads==1 && row->self==1);
    }
    assert(w.data.site[137].inclusive==w.data.site[137].self+108);
    unsigned targets=0;
    for(unsigned i=0;i<JOB_TARGETS;i++) if(w.data.targets[i].calls) ++targets;
    assert(targets==10);
    job_reset(&w);
    redirected=1;
    invoke(&c,0x7101850f60ull);
    assert(calls==1 && steps==108 && lookups==11 && w.data.calls==1);
    assert(w.data.site[5].calls==1 && !w.data.site[137].calls);
    assert(job_finish(&w,tick,tick));
}
""")

    def test_per_callback_events_and_peak(self):
        run_c(r"""
#include <assert.h>
#include "ps5/battle_jobs.h"
int main(void) {
    struct JobWalk w={0};
    struct JobSample longest={0}, sum={0};
    for (unsigned loop=0;loop<3;++loop) {
        job_reset(&w);
        struct JobVisit p=job_enter(&w,25,1);
        ++job_current(&w)->reads;
        for(unsigned i=0;i<2;++i) {
            struct JobVisit v=job_enter(&w,24,5+i*10);
            struct JobRow *r=job_current(&w);
            r->reads+=10; r->bypass+=9; ++r->throws; r->exception_ns+=6;
            ++r->yields; ++r->waits;
            job_end(&w,v,24,10+i,9+i*12);
        }
        assert(job_current(&w)->reads==1);
        job_end(&w,p,25,42,24);
        assert(!job_current(&w));
        assert(job_finish(&w,loop==1?55:30,29));
        job_keep_longest(&longest,&w.data);
        job_merge(&sum,&w.data);
    }
    struct JobRow *r=&sum.site[23];
    assert(r->calls==6 && r->reads==60 && r->bypass==54 && r->throws==6);
    assert(r->yields==6 && r->waits==6 && r->exception_ns==36);
    assert(r->peak_at==2 && r->target==11 && r->longest==6);
    assert(longest.roots==1 && longest.wall==55 && longest.site[23].calls==2);
    assert(sum.roots==3 && sum.wall==115 && sum.site[24].self==3*(23-4-6));
    job_reset(&w);
    job_enter(&w, JOB_SITES+1, 1);
    assert(!job_current(&w) && !job_finish(&w,3,1));
}
""")

    def test_exclusive_cost_of_parent_and_repeated_calls(self):
        run_c(r"""
#include <assert.h>
#include "ps5/battle_jobs.h"
int main(void) {
    struct JobWalk w = {0};
    struct JobVisit p=job_begin(&w, 5);
    for (unsigned i=0; i<2; ++i) {
        struct JobVisit a=job_begin(&w,10+i*10);
        job_end(&w,a,22,0x3726af0,18+i*10);
    }
    struct JobVisit b=job_begin(&w,31);
    job_end(&w,b,23,0x58,37);
    job_end(&w,p,24,0x17f3040,44);
    assert(job_finish(&w,45,40));
    assert(w.data.site[21].self==16 && w.data.site[21].calls==2);
    assert(w.data.site[22].self==6 && w.data.site[23].self==17);
    assert(w.data.site[23].inclusive==39 && w.data.covered==39);
    assert(w.data.wall-w.data.covered==6 && w.data.site[24].calls==0);
}
""")

    def test_only_verified_objects_reusable(self):
        self.assertTrue(cc.compatible(cc.SKYLINE_107_PACKS, cc.SKYLINE_107_JOBS))
        self.assertFalse(cc.plugin_player_identity({"abi": cc.SKYLINE_107_PACKS},
                                                   {"abi": cc.SKYLINE_107_JOBS}))
        self.assertFalse(cc.plugin_player_identity({"abi": cc.SKYLINE_107_JOBS},
                                                   {"abi": cc.SKYLINE_107_JOBS, "battle_profile": "v1"}))

    def test_stock_bridge_and_optional_job_import(self):
        runtime = ROOT / "runtime"
        extra = (("ssu_job_call", "void ssu_job_call(Cpu *c, u64 target, unsigned site, GuestFn *run)",
                  "c, target, site, run"),)
        self.assertNotIn("ssu_job_call", game_dll.tables_text(runtime))
        self.assertNotIn("ssu_profile_tree", game_dll.funcs_text(runtime))
        t = game_dll.tables_text(runtime, extra=extra, delegates={bp.BASE+bp.UNITS[0][0]:"ssu_profile_tree"})
        self.assertIn("0x7103725030ull, ssu_profile_tree", t)
        self.assertIn("weak)) void ssu_profile_tree(Cpu *c) { f_7103725030_orig(c); }", t)
        self.assertEqual(t.count('"ssu_job_call"'), 1)
        self.assertEqual(game_dll.funcs_text(runtime, extra=extra).count('"ssu_job_call"'), 1)

    @staticmethod
    def deep_sample(pair):
        entry, size = pair
        specs = next(s for pc, n, s in bp.DEEP_UNITS if (pc, n) == pair)
        fn = f"f_{bp.BASE+entry:x}"
        lines = [f"GuestFn {fn};", f"void {fn}(Cpu *c) {{"]
        for off, dest in specs:
            call = "rt_lookup(t_)" if dest is None else f"f_{bp.BASE+dest:x}"
            lines.append(f"c->x[30] = 0x{bp.BASE+entry+off:x}ull; {call}(c);")
        return "\n".join(lines+["}"])

    def test_deep_guards_and_coverage(self):
        self.assertEqual([len(x[2]) for x in bp.DEEP_UNITS[:3]], [14,1,3])
        self.assertEqual(len(bp.DEEP_UNITS[-1][2]), 40)
        self.assertEqual(sum(len(x[2]) for x in bp.DEEP_UNITS), 273)
        self.assertEqual(len({pc+off for pc,_,s in bp.DEEP_UNITS for off,_ in s}), 273)
        body = bp.deep_code(self.deep_sample)
        self.assertEqual(body.count("ssu_job_call(c,"),273)
        self.assertEqual(body.count("rt_lookup(t_)"),91)
        self.assertEqual(body.count("return fn =="),50)
        for i in range(139,412):
            self.assertEqual(body.count(f",{i}u,"),1)
        pc,size,calls=bp.DEEP_UNITS[0]
        s=self.deep_sample((pc,size))
        for broken in [s.replace("ca54ull","ca58ull"), s.replace("15435c0","15435c4"),
                       s.replace("rt_lookup(t_)(c);","",1), s + "musttail",s+"\n"+s]:
            with self.assertRaises(ValueError):
                bp.instrument_deep(broken,pc,calls,139)

    def test_private_routes_only_when_original_is_selected(self):
        # Only the single matching lookup is used. Simulate replacement,
        # redirection, and fallback through a deliberately unknown address.
        source=bp.deep_code(self.deep_sample)
        declarations = source.split("void ssu_profile_deep_0(Cpu *c) {")[0]
        stubs="\n".join(f"void f_{bp.BASE+pc:x}(Cpu *c) {{ ++old; }}\n"
                        f"void {bp.DEEP_NAMES[pc]}(Cpu *c) {{ ++copies; }}"
                        for pc,_,_ in bp.DEEP_UNITS)
        checks="\n".join(f"assert(ssu_deep_target(0x{bp.BASE+pc:x}ull,f_{bp.BASE+pc:x})=={bp.DEEP_NAMES[pc]});\n"
                         f"assert(ssu_deep_target(0x{bp.BASE+pc:x}ull,other)==other);"
                         for pc,_,_ in bp.DEEP_UNITS[3:-1])
        run_c(r"""
#include <assert.h>
typedef unsigned long long u64;
typedef struct { u64 x[31]; } Cpu;
typedef void GuestFn(Cpu *);
static unsigned old, copies, redirected, lookups;
static int override;
void other(Cpu *c){ ++redirected; }
""" + declarations + stubs + r"""
GuestFn *rt_lookup(u64 t) { ++lookups; return override ? other : f_710135ca00; }
void ssu_job_call(Cpu *c,u64 t,unsigned site,GuestFn *fn) { assert(site==38); fn(c); }
void gate(Cpu *c,u64 t_) """ + bp.HOT_GATE + r"""
int main(void){
    Cpu c={0};
    gate(&c,0x710135ca00ull);
    gate(&c,1);
    override=1;
    gate(&c,0x710135ca00ull);
    assert(copies==1 && redirected==1 && old==1 && lookups==3);
    assert(ssu_deep_target(9,other)==other);
""" + checks + "\n}\n")

    def test_every_site_and_indirect_target(self):
        targets = set(range(1,30))
        targets.update(i for i,(_,dest) in enumerate(bp.STEP_CALLS,30) if dest is None)
        calls = [dest for _,_,specs in bp.DEEP_UNITS for _,dest in specs]
        targets.update(i for i,dest in enumerate(calls,139) if dest is None)
        flags=','.join(str(int(i in targets)) for i in range(412))
        run_c(r"""
#include "ps5/battle_jobs.h"
#include <assert.h>
static struct JobWalk w;
static const int dyn[]={""" + flags + r"""};
int main(void) {
    assert(JOB_SITES==411 && JOB_WORDS==7);
    for(unsigned i=1;i<=JOB_SITES;i++) {
        assert(job_tracks_target(i)==dyn[i]);
        struct JobVisit v=job_enter(&w,i,10*i);
        job_end(&w,v,i,i*4,10*i+2);
    }
    assert(job_finish(&w,5000,4100) && !w.data.overflow);
    unsigned long long mask[JOB_WORDS];
    job_mask(&w.data,mask);
    for(unsigned i=0;i<JOB_WORDS-1;i++)assert(mask[i]==~0ull);
    assert(mask[6]==(1ull<<27)-1);
    assert(!job_tracks_target(0) && !job_tracks_target(412));
}
""")

    def test_ordered_updates_in_slowest_frame_and_shared_targets(self):
        run_c(r"""
#include "ps5/battle_jobs.h"
#include <assert.h>
static struct JobFrame f, peak;
static struct JobWalk w;
static struct JobSample m;
int main(void){
    for(unsigned i=1;i<=JOB_FRAME_MAX;i++){
        job_reset(&w);
        struct JobVisit top=job_enter(&w,38,1);
        struct JobVisit parent=job_enter(&w,138+i,2);
        struct JobVisit sub=job_enter(&w,153,3);
        struct JobVisit child=job_enter(&w,411,4);
        job_end(&w,child,411,5,7+i);
        job_end(&w,sub,153,7,9+i);
        job_end(&w,parent,138+i,6,12+i);
        job_end(&w,top,38,0x135ca00,15+i);
        assert(job_finish(&w,16+i,16+i));
        job_frame_put(&f,&w.data,i,1);
        job_merge(&m,&w.data);
        if(i==2)job_frame_copy(&peak,&f);
    }
    struct JobRow r=m.site[37];
    assert(r.longest==4 && r.longest_inclusive==14+JOB_FRAME_MAX && r.calls==JOB_FRAME_MAX);
    unsigned groups=0;
    for(unsigned i=0;i<JOB_TARGETS;i++){
        struct JobTarget *t=&m.targets[i]; if(t->site!=153)continue;
        assert(t->target==7 && t->parent>=139 && t->calls==1 && t->self==3);
        assert(t->inclusive==t->longest_inclusive && t->inclusive==6+t->parent-138);
        ++groups;
    }
    assert(groups==JOB_FRAME_MAX && !m.overflow);
    assert(peak.valid==3 && peak.peak==2 && peak.step[0].wall==17 && peak.step[1].wall==18);
    assert(job_frame_band(&peak,0)==5 && job_frame_band(&peak,1)==3);
    job_frame_put(&f,&w.data,JOB_FRAME_MAX+1,1);
    assert(!f.peak && f.valid==(1u<<JOB_FRAME_MAX)-1);
    job_frame_reset(&f);
    job_frame_put(&f,NULL,1,1);
    job_frame_put(&f,&w.data,2,1);
    job_frame_copy(&peak,&f);
    assert(peak.valid==2 && peak.peak==2);
    job_frame_reset(&f);
    job_frame_copy(&peak,&f);
    assert(!peak.valid && !peak.peak);
}
""")
