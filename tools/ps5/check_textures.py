#!/usr/bin/env python3
"""Cross-compile the Vulkan renderer's texture decoder and check known pixels on x86-64 Linux."""
import argparse
import ctypes
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

from build_module import RUNTIME, compiler


def check_decoding(lib):
    byte = ctypes.c_ubyte
    decode = lib.tex_decode_rgba8
    decode.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    decode.restype = ctypes.c_int
    red, green = bytes([255, 0, 0, 255]), bytes([0, 255, 0, 255])
    # Four alternating BC1 indices per row. The last column and two rows must be clipped.
    bc1 = bytes.fromhex("00f8 e007 44444444")
    # ASTC 4x4 LDR constant block with four 16-bit color channels.
    astc = bytes.fromhex("fcfd ffff ffff ffff 0000 8080 ffff ffff")
    for name, fmt, w, h, block, expected in [
        ("BC1", 0x41, 3, 2, bc1, (red + green + red) * 2),
        ("ASTC", 0x79, 4, 4, astc, bytes([0, 128, 255, 255]) * 16),
    ]:
        guard = bytes([0xCA] * 16)
        dst = (byte * (len(expected) + len(guard))).from_buffer_copy(bytes(len(expected)) + guard)
        if decode(fmt, (byte * len(block)).from_buffer_copy(block), w, h, dst) or bytes(dst) != expected + guard:
            raise ValueError(f"{name} produced the wrong pixels or wrote beyond the image edge")

    untile = lib.tex_bl_to_linear
    untile.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 5
    untile.restype = None
    tiled = (byte * 2048)()
    expected = bytearray(65 * 9)
    # These marker positions span two 64-byte tiles horizontally and two 8-row tiles vertically.
    for offset, x, y, value in [(0, 0, 0, 11), (16, 0, 1, 22), (512, 64, 0, 33),
                                 (1024, 0, 8, 44), (1536, 64, 8, 55)]:
        tiled[offset] = expected[65 * y + x] = value
    linear = (byte * len(expected))()
    untile(linear, tiled, 65, 9, 1, 0, 0)
    if bytes(linear) != expected:
        raise ValueError("Tiled texture rows did not land at the expected coordinates")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=RUNTIME.parent / "build/ps5-texture-check")
    args = parser.parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        parser.error("The host execution check requires x86-64 Linux")
    source = RUNTIME.parent / "ssbu-recomp/runtime/tex_decode.c"
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.resolve()) as temp:
        work = Path(temp)
        obj = work / "tex_decode.o"
        subprocess.run([*compiler(args.kit), "-O2", "-std=gnu11", "-ffunction-sections", "-fdata-sections",
                        "-Wno-unreachable-code-generic-assoc", "-c", source, "-o", obj], check=True)
        # Only expose the two tested functions to the host. File and image-writing code stays out.
        symbols = work / "exports.map"
        symbols.write_text("{ global: tex_decode_rgba8; tex_bl_to_linear; local: *; };\n")
        shared = work / "texture.so"
        subprocess.run(["ld", "-shared", "--gc-sections", "--no-undefined", "--version-script", symbols,
                        "-o", shared, obj, "-l:libc.so.6", "-l:libm.so.6"], check=True)
        check_decoding(ctypes.CDLL(str(shared)))
        os.replace(obj, args.out / "tex_decode.o")
    print("PS5-targeted decoder passed BC1, ASTC and tiled-layout checks on the host.")


if __name__ == "__main__":
    main()
