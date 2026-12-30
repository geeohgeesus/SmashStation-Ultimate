"""Regression checks for the console's render and frame lookup fast paths."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GPU = (ROOT / "runtime/gpu_vk.c").read_text()
PRELUDE = r"""
#include <assert.h>
#include <stdint.h>
#include <string.h>
#define __PROSPERO__ 1
#define P(t,p) ((t *)(uintptr_t)(p))
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
"""


@unittest.skipUnless(shutil.which("clang"), "clang required")
class DrawReuse(unittest.TestCase):
    def exercise(self, code):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "test"
            subprocess.run(["clang", "-std=c11", "-O2", "-x", "c", "-", "-o", str(exe)],
                           input=PRELUDE + code, text=True, check=True, timeout=30)
            subprocess.run([str(exe)], check=True, timeout=15)

    def test_read_across_pages_and_limit(self):
        code = GPU[GPU.index("static int read_mapped_gpu("):GPU.index("static void kept_written(")]
        self.exercise(r"""
static u8 memory[16384], result[16384];
static int gone, fault, hole, translations;
static u64 gpu_va_to_guest(u64 va) {
    translations++;
    if (hole && (va & 0x3000) == 0x1000) return 0;
    return (uintptr_t)(memory + (va & 0x3fff));
}
static u64 gpu_va_contiguous(u64 va, u32 n) { return 0; }
static int middle(void *addr, u32 n) {
    u8 *p = addr;
    return p < memory + 8192 && p+n > memory+4096;
}
static int gone_in(void *addr, u32 n) { return gone && middle(addr,n); }
static int guest_read(void *dst, void *src, u32 n) {
    if (fault && middle(src,n)) return 0;
    memcpy(dst,src,n);
    return 1;
}
""" + code + r"""
int main(void) {
    memset(memory,91,sizeof(memory));
    assert(read_mapped_gpu(0,12288,result,(uintptr_t)memory)==1);
    assert(!memcmp(memory,result,12288) && !translations);
    for (int mode=0; mode<3; mode++) {
        gone = mode==0; fault = mode==1; hole = mode==2;
        memset(result,77,sizeof(result));
        assert(!read_mapped_gpu(4021,4500,result,hole ? 0 : (uintptr_t)(memory+4021)));
        for (int i=0; i<4500; i++)
            assert(result[i] == ((4021+i)/4096==1 ? 0 : 91));
        assert(result[4500]==77);
    }
    memset(result,77,sizeof(result));
    u64 end=1ull<<40;
    assert(!read_mapped_gpu(end-9,24,result,(uintptr_t)memory));
    for (int i=0;i<24;i++) assert(result[i]==(i<9 ? 91 : 0));
    read_gpu(end, 9, result);
    for (int i=0;i<24;i++) assert(!result[i]);
    assert(result[24]==77);
}
""")

    def test_resident_replacement_and_negative_cache(self):
        start = GPU.index("typedef struct { u64 va, size, revision;")
        defs = GPU[start:GPU.index("#endif", start)]
        lookup = GPU[GPU.index("static Resident *resident_covering("):GPU.index("/* The region holding")]
        self.exercise(r"""
typedef struct { u64 va, size; int buf; } Resident;
static Resident residents[64];
static u32 nresidents = 64;
""" + defs + lookup + r"""
int main(void) {
    assert(!resident_covering(4096,8));
    residents[0]=(Resident){4096,128,1}; ++resident_revision;
    assert(resident_covering(4096,8)==residents);
    residents[0].buf=0; ++resident_revision;
    assert(!resident_covering(4096,8));
    assert(!resident_covering((1ull<<40)-8,9));
    u32 r=33;
    for (int i=0;i<100000;i++) {
        r=1664525u*r+1013904223u;
        if (!(i%47)) {
            residents[r>>26]=(Resident){r&0xffffu, (r>>8)&8191, (r>>19)&1};
            ++resident_revision;
        }
        u64 va=(r>>3)&65535, n=1+(r>>24);
        Resident *want=NULL;
        for (int j=0;j<64;j++) {
            Resident *v=residents+j;
            if (v->buf && v->va<=va && va+n<=v->va+v->size) { want=v; break; }
        }
        assert(resident_covering(va,n)==want);
        assert(resident_covering(va,n)==want);
    }
}
""")

    def test_frame_lookup_collisions_and_gaps(self):
        src = (ROOT / "tools/ps5/launcher/frame_index.c").read_text()
        start = src.index("static uintptr_t player_frame(")
        lookup = src[start:src.index("uintptr_t indexed_find(", start)]
        self.exercise(r"""
typedef struct { uintptr_t start,end,fde; } Frame;
static Frame ranges[4096];
static size_t published;
""" + lookup + r"""
int main(void) {
    for (uintptr_t i=0; i<4096; i++) ranges[i]=(Frame){i*64+4,i*64+36,i+9};
    assert(!player_frame(4));
    published=4096;
    for (uint32_t j=0;j<262144;j++) {
        uintptr_t pc=(j*1664525u+1013904223u)&262143;
        uintptr_t want=(pc%64>=4 && pc%64<36) ? pc/64+9 : 0;
        assert(player_frame(pc)==want && player_frame(pc)==want);
    }
}
""")
