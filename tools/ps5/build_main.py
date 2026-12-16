#!/usr/bin/env python3
"""Compile the main module of a game tree prepared for the PS5 build target."""
import argparse
from pathlib import Path
import re
import struct
import subprocess
import xml.etree.ElementTree as ET

from build_module import build_module
from game_revision import check_prepared_inputs


def main_inputs(tree, update=None):
    revision = check_prepared_inputs(tree / "dump/exefs/main", tree / "dump/modules", update=update, require_image=False)
    folder = tree / "build/main"
    # tools/recomp.py writes this short declaration last, after potentially large tables.
    with (folder / "g_module.c").open("rb") as source:
        size = source.seek(0, 2)
        source.seek(max(0, size - 4096))
        tail = source.read()
    descriptor = re.search(
        rb'const\s+RtModule\s+rt_module_main\s*=\s*\{\s*"main",\s*0x[\da-f]+ull,'
        rb'\s*0x[\da-f]+ull,\s*0x([\da-f]+)ull,[^}]*?relocs,\s*\d+,\s*"([\da-f]+)",?\s*\};\s*$',
        tail, re.IGNORECASE,
    )
    if not descriptor or descriptor[2].decode().upper() != revision.main_id or int(descriptor[1], 16) != revision.text_bytes:
        raise ValueError(f"The generated main module does not match the selected {revision.version} executable")
    return folder, tree / "build-ps5" / revision.version / "main.o"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tree", type=Path, help="OpenSmash game tree containing dump/exefs/main and build/main")
    parser.add_argument("--update", type=Path, help="check an update file or find the matching update in a backup folder")
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("-j", "--jobs", type=int, default=1)
    args = parser.parse_args()
    try:
        folder, output = main_inputs(args.tree, args.update)
        build_module(folder, output, args.kit, args.jobs)
    except (OSError, ValueError, ET.ParseError, struct.error, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
    print(output)


if __name__ == "__main__":
    main()
