"""Compare the two stock-fighter code generators with a small source-free program."""
import ctypes
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools/ps5/launcher"), str(ROOT / "tools/ps5"), str(ROOT / "tools")]
import recomp
from compact_calls import compact_landing_calls
from fighter_outline import FighterOutliner, outlined_unit
from lift import Lifter


class FighterOutlineTests(unittest.TestCase):
    def test_control_flow_that_needs_a_native_frame_stays_native(self):
        out = FighterOutliner(0)
        self.assertIsNone(out._statement("if (!RT_SETJMP(*rt_setjmp(c))) X(0) = 0;"))
        self.assertIsNone(out._statement("switch (X(0)) { case 1: goto L_a; }"))
        self.assertIsNone(out.function(None, 0, [(0, "goto L_10;", False)] * 20))
        self.assertFalse(out.program)

    @unittest.skipUnless(sys.platform.startswith("linux"), "runs two native Linux test libraries")
    def test_calls_branches_memory_flags_and_landing_match_native(self):
        # Sixteen NOPs make the first two functions large enough to use the production
        # size pass. The third function is a native tail target. Only test-owned data
        # is read or written, and the helper can deliver the source's exception edge.
        base = 0x7253000000
        nop, ret = 0xd503201f, 0xd65f03c0
        main = [nop] * 16 + [
            0xb4000081, 0x91000c00, 0xf1000421, 0x54ffffc1,   # cbz; add 3; subs 1; b.ne
            0x9400002c, 0xf9000060, 0x1400004a,                # bl 0x100; str; b 0x180
            0x91004c00, 0x17fffffd]                            # landing: add 19; b store
        callee = [nop] * 18 + [0x91002c00, ret]
        tail = [0x91001c00, ret]
        image = bytearray(0x188)
        group = [(0, len(main) * 4), (0x100, len(callee) * 4), (0x180, len(tail) * 4)]
        for (offset, _), words in zip(group, (main, callee, tail)):
            struct.pack_into("<%dI" % len(words), image, offset, *words)
        lifter = Lifter(image, {addr for addr, size in group}, base, pads={0: [(80, 84, 92)]})
        helper = """
int rt_ps5_call_landing(Cpu *c, GuestFn *fn, u64 sp, u64 lp) {
    fn(c);
    return c->x[4] && sp == c->sp && lp == 0x725300005cull;
}
"""
        kit = os.environ.get("OPENSMASH_TEST_PS5_KIT")
        if kit and platform.machine() != "x86_64":
            self.skipTest("the cross-compiled routines use x86-64")
        if not kit and not shutil.which("clang"):
            self.skipTest("needs clang or OPENSMASH_TEST_PS5_KIT")
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)
            for kind, emit in (("plain", recomp.unit_source), ("outlined", outlined_unit)):
                src, external, bad = emit(lifter, group)
                self.assertEqual((external, bad), (set(), 0))
                if kind == "outlined":
                    self.assertEqual(src.count("GuestFn *next = os_fighter_run"), 2)
                src = compact_landing_calls(src) + helper
                libpath = path / (kind + ".so")
                if kit:
                    from build_module import compiler
                    obj = path / (kind + ".o")
                    subprocess.run([*compiler(Path(kit)), "-O2", "-x", "c", "-c", "-", "-o", obj],
                                   input=src.encode(), check=True, capture_output=True)
                    subprocess.run([Path(kit) / "tools/bin/ld.lld", "-shared", "-Bsymbolic",
                                    "--no-undefined", obj, "-o", libpath], check=True)
                else:
                    subprocess.run(["clang", "-D__PROSPERO__", "-I", ROOT / "runtime", "-O2", "-fPIC",
                                    "-shared", "-Wl,-Bsymbolic", "-x", "c", "-", "-o", libpath],
                                   input=src.encode(), check=True, capture_output=True)
                lib = ctypes.CDLL(str(libpath))
                run = getattr(lib, "f_%x" % base)
                run.argtypes = [ctypes.c_void_p]
                run.restype = None
                for count in (0, 1, 6, 341):
                    for unwind in (False, True):
                        cpu = (ctypes.c_uint64 * 100)()
                        value = ctypes.c_uint64()
                        cpu[0], cpu[1], cpu[3], cpu[4] = 23, count, ctypes.addressof(value), unwind
                        cpu[31] = 0x12345000
                        run(cpu)
                        expected = 23 + 3 * count + 11 + 19 * unwind
                        self.assertEqual((value.value, cpu[0], cpu[1], cpu[30], cpu[31]),
                                         (expected, expected + 7, 0, base + 84, 0x12345000))
