#!/usr/bin/env python3
"""Cross-build the upstream synthetic boot modules and exercise a lifted function on x86-64 Linux."""
import argparse
import ctypes
import os
from pathlib import Path
import platform
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile

from build_module import RUNTIME, build_module, compiler

ROOT = RUNTIME.parent
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
from lift import Lifter


def lift_probe(folder):
    words = (
        0x8B010000,  # add x0, x0, x1
        0xF9000040,  # str x0, [x2]
        0xB5000040,  # cbnz x0, done
        0xD2800120,  # mov x0, #9
        0xD65F03C0,  # done: ret
    )
    image = struct.pack("<5I", *words)
    body, unsupported, _ = Lifter(image, {0}).lift_function(0, len(image))
    if unsupported:
        raise ValueError(f"Unexpected instruction in the test program: {unsupported}")
    folder.mkdir(exist_ok=True)
    # The test program and Smash begin at the same guest address. Keep the
    # probe in its own symbol namespace when both are linked into one player.
    (folder / "g0000.c").write_text('#include "recomp.h"\n#define f_7100000000 opensmash_probe_entry\n' + body + '\n', encoding="utf-8")
    (folder / "manifest.tsv").write_text("g0000.c\t5\t5\n", encoding="ascii")
    shutil.copyfile(HERE / "cpu_probe.c", folder / "g_module.c")


def check_arithmetic(obj, scratch):
    # The probe only uses integer arguments, registers and process memory. Require zero
    # external references when linking the PS5 object into this Linux host test library.
    shared = scratch / "probe.so"
    subprocess.run(["ld", "-shared", "--no-undefined", "-o", shared, obj], check=True)
    library = ctypes.CDLL(str(shared))
    probe = library.opensmash_cpu_check
    probe.argtypes = []
    probe.restype = ctypes.c_int
    failed = probe()
    if failed:
        raise ValueError(f"CPU check failed on case {failed}")


def link_application(probe, output, kit_root):
    kit_root = kit_root.resolve()
    kit = kit_root / "kit"
    with tempfile.TemporaryDirectory(prefix=".ps5-link-", dir=output.parent) as temp:
        work = Path(temp)
        entry = work / "main.o"
        subprocess.run([*compiler(kit_root), "-O2", "-std=gnu11", "-c", HERE / "cpu_check_main.c",
                        "-o", entry], check=True)
        subprocess.run([kit_root / "tools/bin/ld.lld", "-pie", "-e", "_start", "--eh-frame-hdr",
                        "-z", "defs", "-z", "max-page-size=0x4000", "-T", kit / "link/native/ps5-pie.ld",
                        "-o", work / "cpu-check.elf", kit / "obj/app_crt.o", entry, probe,
                        kit / "sdk/target/lib/libSceLibcInternal.so"], check=True)
        os.replace(work / "cpu-check.elf", output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "ps5-cpu-check")
    args = parser.parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        parser.error("The host execution check requires x86-64 Linux")
    with tempfile.TemporaryDirectory(prefix="opensmash-ps5-") as temp:
        scratch = Path(temp)
        fixture = runpy.run_path(str(ROOT / "tools" / "mac" / "boottest" / "boottest.py"))
        fixture["make_tree"](str(scratch))
        for module in fixture["MODULES"]:
            build_module(scratch / "build" / module, args.out / f"{module}.o", args.kit)
            print(f"PS5 object built for the synthetic {module} module", flush=True)
        lift_probe(scratch / "probe")
        obj = (args.out / "probe.o").resolve()
        build_module(scratch / "probe", obj, args.kit)
        check_arithmetic(obj, scratch)
        output = obj.parent / "cpu-check.elf"
        link_application(obj, output, args.kit)
    print("The PS5-targeted probe passed all three arithmetic, branch and memory cases on the host.")
    print(f"Linked the PS5 test application's intermediate ELF at {output}")


if __name__ == "__main__":
    main()
