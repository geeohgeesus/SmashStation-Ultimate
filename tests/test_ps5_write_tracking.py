"""Exercise the renderer's actual write tracking with and without the PS5 block shortcut."""
import ctypes
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(platform.system() == "Linux", "runs a native test library")
class WriteTrackingTests(unittest.TestCase):
    def test_recent_range_checks_match_the_original_log(self):
        renderer = (ROOT / "runtime/gpu_vk.c").read_text()
        start = renderer.index("static u32 block_gen[")
        end = renderer.index("/* Constant buffers of 4 KB", start)
        source = PRELUDE + renderer[start:end] + CHECKS
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "writes.so"
            kit = os.environ.get("OPENSMASH_TEST_PS5_KIT")
            if kit and platform.machine() == "x86_64":
                tools = Path(kit) / "tools/bin"
                obj = output.with_suffix(".o")
                subprocess.run([tools / "clang", "-fPIC", "-O2", "-x", "c", "-c", "-", "-o", obj],
                               input=source.encode(), check=True)
                subprocess.run([tools / "ld.lld", "-shared", "--no-undefined", obj, "-o", output], check=True)
            elif cc := shutil.which("cc"):
                subprocess.run([cc, "-fPIC", "-O2", "-shared", "-x", "c", "-", "-o", output],
                               input=source.encode(), check=True)
            else:
                self.skipTest("requires cc or OPENSMASH_TEST_PS5_KIT")
            self.assertEqual(ctypes.CDLL(str(output)).check_writes(), 0)


PRELUDE = """
#define __PROSPERO__ 1
typedef unsigned long long u64;
typedef unsigned u32;
static u64 gpu_va_contiguous(u64 address, u64 size) { return size ? address : 0; }
static void kept_written(u64 low, u64 high) { (void)low; (void)high; }
"""

CHECKS = """
static u32 seed = 314159;
static u32 draw(void) { seed = seed * 1664525u + 1013904223u; return seed; }
static int equal(u64 seq, u64 address, u64 size) {
    ps5_check_write_block = 0;
    int reference = unwritten_since(seq, address, size);
    ps5_check_write_block = 1;
    return reference == unwritten_since(seq, address, size);
}
int check_writes(void) {
    u64 base = 0x10000, other = 2;
    while (other < 1000000 && KEPT_BLOCK(other) != KEPT_BLOCK(base >> 16)) other++;
    if (other == 1000000) return 1;
    ps5_write_block_trial = 1;
    note_wrote(other << 16, 32);
    if (!unwritten_since(0, base, 32) || ps5_write_block_hits) return 2;
    note_wrote(base + 65536, 1);
    if (unwritten_since(1, base + 65535, 2)) return 3;
    note_wrote(0, 0);
    if (unwritten_since(2, base, 32)) return 4;
    for (unsigned i = 0; i < 2400; i++) {
        u64 target = base + draw() % 0x400000;
        u64 length = 1 + draw() % 0x20000;
        note_wrote(target, i % 397 ? length : 0);
        for (unsigned j = 0; j < 180; j++) {
            unsigned age = draw() % 310;
            u64 seq = write_seq > age ? write_seq - age : 0;
            u64 addr = j % 2 ? base + draw() % 0x800000 : target;
            u64 size = j % 3 ? 1 + draw() % 96 : 1 + draw() % 0x400000;
            if (!equal(seq, addr, size)) return 5;
        }
    }
    return ps5_write_block_hits > 1000 ? 0 : 6;
}
"""
