"""Run the real parameter hooks against controlled guest calls and task timings."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_c(src):
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "exercise"
        subprocess.run([os.environ.get("CC", "cc"), "-O2", "-std=gnu11", "-Wall", "-Werror",
                        "-Iruntime", "-x", "c", "-", "-o", str(exe)],
                       cwd=ROOT, input=src, text=True, check=True)
        return subprocess.check_output([str(exe)], text=True)


STUB = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#define __PROSPERO__ 1
typedef uint64_t u64;
typedef int64_t i64;
typedef uint32_t u32;
typedef int32_t i32;
typedef struct Cpu { u64 x[31], sp, v[32][2]; } Cpu;
#define P(t,a) ((t*)(uintptr_t)(a))
#define st32(p,v) (*P(u32,p)=(v))
#define ld32(p) (*P(u32,p))
#define fight_xxh64(p,n,s) ((u64)(n))
static int kind, category, slot;
static u64 module[2] = {0, 1};
static unsigned originals, queries;
static u64 rt_symbol(const char *name) {
    return strstr(name, "get_kind") ? 4 : strstr(name, "get_category") ? 5 :
           strstr(name, "WorkModule") ? 6 : 0;
}
static __attribute__((noinline)) void rt_call(Cpu *c, u64 fn) {
    if (fn <= 3) {
        ++originals;
        c->x[0] = (u64)-9;
        c->x[1] = 101;
        float f = 1.25f;
        memcpy(c->v[0], &f, sizeof f);
        c->v[0][1] = 999;
    } else {
        ++queries;
        c->x[0] = fn == 4 ? kind : fn == 5 ? category : slot;
        c->x[1] = 777;
        c->v[0][1] = 456;
    }
}
"""

HELPERS = r"""
static void configure(Entry *list, u32 n) {
    orig_int = 1; orig_int64 = 2; orig_float = 3;
    entries = list; entry_n = n;
#if FAST
    param_index_build();
#endif
}
static u64 request(unsigned fn, u64 key, u64 sub) {
    Cpu c = {0};
    c.x[0] = (uintptr_t)module;
    c.x[1] = key; c.x[2] = sub;
    if (fn == 1) hook_int(&c);
    else if (fn == 2) hook_int64(&c);
    else hook_float(&c);
    assert(c.x[1] == 101 && c.v[0][1] == 999);
    return fn == 3 ? (u32)c.v[0][0] : c.x[0];
}
static u64 bits(float f) { u32 b; memcpy(&b, &f, 4); return b; }
"""


def hooks(path=ROOT / "runtime/hle_paramconfig.c", fast=True):
    src = path.read_text()
    return STUB + "\n#define FAST %d\n" % fast + src[src.index("enum { T_INT ="):src.index("/* Parse {")] + HELPERS


class BattleTests(unittest.TestCase):
    def test_families_collisions_priority_and_live_slot(self):
        run_c(hooks() + r"""
int main(void) {
    Entry list[] = {
        {.type=T_INT, .param=1, .sub=0, .slot=-1, .kind=7, .v.i=-10},
        {.type=T_INT, .param=1, .sub=0, .slot=1, .kind=7, .v.i=12},
        {.type=T_INT_MUL, .param=1, .slot=2, .kind=7, .v.f=2.5f},
        {.type=T_FLOAT, .param=1, .slot=1, .kind=7, .v.f=3.5f},
        {.type=T_FLOAT, .param=1, .slot=-1, .kind=7, .v.f=5},
        {.type=T_ATTR_MUL, .param=1, .slot=2, .kind=7, .v.f=2},
        {.type=T_FLOAT, .param=1025, .slot=-1, .kind=-7, .v.f=9},
        {.type=T_FLOAT, .param=1, .sub=2, .slot=-1, .kind=7, .v.f=8}
    };
    kind=7; slot=1;
    configure(NULL,0);
    assert(request(1,1,0)==(u64)-9);
    configure(list,8);
    assert(param_bucket(1,0)==param_bucket(1025,0));
    assert(request(1,1025,0)==(u32)-9);
    assert(request(2,1,2)==(u64)-9);
    assert(request(3,2049,0)==bits(1.25f));
    assert(!queries && originals==4);
    assert(request(1,1,0)==(u32)-10);
    assert(request(2,1,0)==(u64)-10);
    assert(request(3,1,0)==bits(3.5f));
    assert(request(3,1,2)==bits(8));
    slot=2;
    assert(request(1,1,0)==(u32)-22);
    assert(request(2,1,0)==(u64)-22);
    assert(request(3,1,0)==bits(2.5f));
    slot=88;
    assert(request(3,1,0)==bits(5));
    category=CAT_WEAPON;
    assert(request(3,1025,0)==bits(9));
    slot=INVALID_COLOR;
    assert(request(3,1025,0)==bits(1.25f));
    module[1]=0;
    assert(request(1,1,0)==(u32)-9);
    module[1]=1;
    configure(list+7,1);
    queries=0;
    assert(request(3,1,0)==bits(1.25f));
    assert(!queries && originals==16);
    list[7].slot=120; category=0; slot=120;
    configure(list+7,1);
    assert(request(3,1,2)==bits(8));
    slot=56; /* same bit as 120, still requires an exact slot match */
    assert(request(3,1,2)==bits(1.25f));
    slot=127; queries=0;
    assert(request(3,1,2)==bits(1.25f) && queries==2);
    list[7].slot=-1;
    configure(list+7,1);
    assert(request(3,1,2)==bits(8));
    return 0;
}
""")

    def test_reference_linear_lookup(self):
        run_c(hooks() + r"""
static u32 state = 7603;
static u32 rnd(void) { state=state*1664525u+1013904223u; return state >> 8; }
int main(void) {
    Entry list[640]={0};
    for (unsigned i=0; i<640; ++i) {
        Entry *e=&list[i];
        e->kind=(int)(rnd()%7)-3; e->slot=(int)(rnd()%5)-1;
        e->type=rnd()%4; e->param=1024*(rnd()%7)+3; e->sub=rnd()%3;
        if (!e->type) e->v.i=(int)(rnd()%100)-50; else e->v.f=(float)(rnd()%24)/8;
    }
    configure(list,640);
    for(unsigned i=0; i<16000; ++i) {
        u64 p=1024*(rnd()%9)+3, s=rnd()%4;
        int f=1+rnd()%3;
        slot=rnd()%6; category=rnd()%2; kind=rnd()%5;
        int k=category ? -kind : kind;
        u64 expected=f==1 ? (u32)-9 : f==2 ? (u64)-9 : bits(1.25f);
        for(int mul=1; mul>=0; --mul) {
            int type=f==3 ? (mul ? T_ATTR_MUL:T_FLOAT) : (mul ? T_INT_MUL:T_INT);
            Entry *e=list;
            for(; e<list+640; ++e)
                if(e->type==type && e->kind==k && (e->slot==-1 || e->slot==slot)
                   && e->param==p && e->sub==s) break;
            if(e==list+640) continue;
            if(f==3) expected=bits(mul ? 1.25f*e->v.f:e->v.f);
            else {
                i64 v=mul ? (i64)(-9.f*e->v.f):e->v.i;
                expected=f==1 ? (u32)v:(u64)v;
            }
            break;
        }
        assert(request(f,p,s)==expected);
    }
    assert(originals==16000 && queries>0 && queries<16000*3);
    return 0;
}
""")

    def test_task_self_time_ranking_and_unwind(self):
        run_c(r"""
#include <assert.h>
#include "ps5/battle_tasks.h"
int main(void) {
    struct TaskWalk w={0};
    struct TaskPeak peak;
    task_reset(&w);
    struct TaskVisit a=task_begin(&w,8,100);
    struct TaskVisit b=task_begin(&w,16,110);
    struct TaskVisit c=task_begin(&w,8,130);
    task_end(&w,c,140);
    task_end(&w,b,155);
    struct TaskVisit d=task_begin(&w,24,156);
    task_end(&w,d,160);
    task_end(&w,a,185);
    task_rank(&peak,&w,2);
    assert(peak.visits==4 && peak.classes==3 && !peak.lost && peak.ordinal==2);
    assert(peak.top[0].offset==8 && peak.top[0].calls==2 && peak.top[0].self==46);
    assert(peak.top[0].longest==36 && peak.top[0].longest_visit==1);
    assert(peak.top[1].offset==16 && peak.top[1].self==35 && peak.top[2].self==4);
    assert(peak.wall==85 && !peak.unattributed && !w.depth);
    task_reset(&w);
    a=task_begin(&w,8,2);
    task_begin(&w,16,5);
    task_end(&w,a,40);
    assert(!w.depth && w.lost && !w.rows[a.index].self);
    task_rank(&peak,&w,1);
    assert(peak.unattributed==38 && peak.lost==1);
    task_reset(&w);
    task_end(&w,a,50);
    assert(!w.visits && !w.lost && !w.depth);
    for (unsigned i=0;i<500;i++) {
        a=task_begin(&w,i*8,0);
        task_end(&w,a,i+1);
    }
    task_rank(&peak,&w,3);
    assert(peak.lost && peak.unknown==1 && peak.visits==500 && peak.classes<=TASK_CLASSES+1);
    for(unsigned i=1; i<TASK_TOP; ++i) assert(peak.top[i-1].self>=peak.top[i].self);
    return 0;
}
""")


if __name__ == "__main__":
    unittest.main()
