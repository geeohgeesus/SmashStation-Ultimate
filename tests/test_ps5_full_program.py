"""Synthetic checks for the full CPU compilation of the PS5 boot modules. No game data is used."""
from collections import Counter
import hashlib
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

PS5 = Path(__file__).resolve().parents[1] / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent)]
import full_program
from boot_layout import BASES
from startup_build import object_symbols

_DEFINE = re.compile(r"\bvoid (f_[0-9a-f]+(?:_orig|_body)?)\(Cpu \*c\) \{")
_MODULE = re.compile(r"\bconst RtModule (rt_module_\w+) =")
_REFER = re.compile(r"\b(f_[0-9a-f]+(?:_orig|_body)?|(?:hle|rt)_[A-Za-z0-9_]+)\b")


def elf(defined, missing):
    """A minimal x86-64 relocatable ELF whose symbol table object_symbols reads."""
    names = sorted(defined) + sorted(set(missing) - set(defined))
    strings, symbols = bytearray(b"\0"), [bytes(24)]
    for name in names:
        symbols.append(struct.pack("<IBBHQQ", len(strings), 0x10, 0, 1 if name in defined else 0, 0, 0))
        strings += name.encode() + b"\0"
    table = b"".join(symbols)
    offset = 64 + len(table) + len(strings)
    offset += -offset % 8
    header = bytearray(64)
    header[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<HH", header, 16, 1, 62)
    struct.pack_into("<Q", header, 40, offset)
    struct.pack_into("<HH", header, 58, 64, 3)
    section = struct.Struct("<IIQQQQIIQQ")
    body = bytes(header) + table + bytes(strings)
    body += bytes(offset - len(body))
    return body + bytes(64) + section.pack(0, 2, 0, 0, 64, len(table), 2, 0, 8, 24) \
        + section.pack(0, 3, 0, 0, 64 + len(table), len(strings), 0, 0, 1, 0)


class FakeCompiler:
    def __init__(self, drop=()):
        self.compiled, self.links, self.drop, self.messages = [], [], set(drop), []

    def sha256(self, data):
        return hashlib.sha256(bytes(data)).digest()

    def compile_unit(self, source, cpp, compact=False):
        self.compiled.append((source, cpp, compact))
        defined = set(_DEFINE.findall(source)) | set(_MODULE.findall(source))
        return elf(defined, set(_REFER.findall(source)) - defined)

    def link_objects(self, objects):
        if not isinstance(objects, list) or not 1 <= len(objects) <= 512:
            raise ValueError("Invalid link input count")
        self.links.append(len(objects))
        defined, missing = set(), set()
        for obj in objects:
            have, need = object_symbols(obj)
            if have & defined:
                raise ValueError("Duplicate symbol " + min(have & defined))
            defined |= have
            missing |= need
        defined -= self.drop
        return elf(defined, missing - defined)


class FakeLifter:
    def __init__(self, base, forward, calls, tries):
        self.base, self.forward, self.calls, self.tries = base, forward, calls, tries
        self.hookable, self.inline, self.unresolved = set(), set(), []

    def lift_function(self, start, size):
        name, head = f"f_{self.base + start:x}", ""
        if isinstance(self.forward.get(start), tuple):
            head = f"void {name}(Cpu *c) {{ rt_lookup(0x{self.base + start:X}ull)(c); }}\n"
            name += "_orig"
        callees = set(self.calls.get(start, ()))
        body = "".join(f"f_{self.base + c:x}(c); " for c in sorted(callees))
        if start in self.tries:
            body = "int lp_ = 0; __try { " + body + "} __except (1) { lp_ = 1; } "
        return head + f"void {name}(Cpu *c) {{ {body}}}", Counter(), callees


def game_modules(layout, failure=None):
    class FakeGameModule:
        def __init__(self, name, raw, sha256):
            if failure:
                raise failure
            if raw != (name + "-executable").encode():
                raise ValueError("unexpected executable")
            spec = layout[name]
            self.name, self.base = name, BASES[name]
            self.sizes = {a: 4 for a in spec["functions"]}
            self.entries, self.stubs, self.tails = set(self.sizes), {}, {}
            self.forward, self.calls, self.tries = {}, spec.get("calls", {}), set(spec.get("tries", ()))
            self.module = SimpleNamespace(relocs=[], symbols=[], path=name, mem_end=0x100000,
                                          text=SimpleNamespace(end=0x80000), dyn={}, build_id=name.upper() + "00",
                                          exports=[(name + "_entry", 0, 4, 0x12, 1)])

        def prepare(self, imports):
            self.lifter = FakeLifter(self.base, self.forward, self.calls, self.tries)
            del self.tails
    return FakeGameModule


class Archive:
    def __init__(self):
        self.reads = []

    def read_module(self, name):
        self.reads.append(name)
        return (name + "-executable").encode()


LAYOUT = {"main": {"functions": [0, 4, 8, 0x10], "calls": {0: [4, 0x100]}, "tries": [8]},
          "subsdk0": {"functions": [0, 4]}, "sdk": {"functions": [0, 4, 8], "calls": {4: [8]}}}


class FullProgramTests(unittest.TestCase):
    def build(self, folder, compiler, layout=LAYOUT, hooks=None, inline=None, failure=None, reuse_from=None):
        hooks, inline = hooks or {}, inline or {}
        with patch.object(full_program, "GameModule", game_modules(layout, failure)), \
                patch.object(full_program.recomp, "hook_imports", lambda mods, graphs=None: set()), \
                patch.object(full_program.recomp, "hookable", lambda name: hooks.get(name, [])), \
                patch.object(full_program.recomp, "inline_points", lambda name: inline.get(name, [])), \
                patch.object(full_program.recomp, "plugin_patches", lambda name: []):
            return full_program.build_full_program(Archive(), folder, compiler, "abi-1", compiler.messages.append,
                                                  reuse_from=reuse_from)

    def test_skyline_borrows_only_matching_verified_units(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(full_program, "UNIT_BUDGET", 1):
            root = Path(folder)
            stock = root / "base"
            self.build(stock, FakeCompiler())
            units = stock / "full/main"
            # One damaged object and one new optimization marker must recompile.
            damaged = units / "unit-0001.o"
            damaged.write_bytes(b"damaged")
            before = {p: p.read_bytes() for p in stock.rglob("*") if p.is_file()}
            compiler = FakeCompiler()
            with patch.object(full_program, "BATTLE_ROOTS", frozenset([8])):
                sky = self.build(root / "plugin", compiler, reuse_from=stock)
            changed = [text for text, _, compact in compiler.compiled if compact]
            self.assertEqual(len(changed), 2)
            self.assertEqual(sum(s.startswith(full_program.BATTLE_PREFIX) for s in changed), 1)
            self.assertEqual(before, {p: p.read_bytes() for p in stock.rglob("*") if p.is_file()})
            self.assertFalse((root / "plugin/full/main/unit-0000.o").exists())
            self.assertTrue((root / "plugin/full/main/unit-0001.o").exists())
            self.assertTrue((root / "plugin/full/main/unit-0002.o").exists())
            self.assertTrue(any("Reused 2 verified main" in line for line in compiler.messages))
            self.assertTrue(all(Path(path).exists() for path in sky.values()))

    def test_returns_each_module_as_a_verified_relocatable_object(self):
        compiler = FakeCompiler()
        with tempfile.TemporaryDirectory() as folder:
            result = self.build(folder, compiler)
            self.assertEqual(list(result), ["main", "subsdk0", "sdk"])
            for name, path in result.items():
                self.assertIsInstance(path, str)
                self.assertEqual(Path(path), Path(folder, "full", name, name + ".o"))
                with open(path, "rb") as stream:
                    defined, missing = object_symbols(stream.read())
                base = BASES[name]
                self.assertIn("rt_module_" + name, defined)
                self.assertTrue({f"f_{base + a:x}" for a in LAYOUT[name]["functions"]} <= defined)
                self.assertFalse({s for s in missing if s.startswith("f_")})
                self.assertTrue(Path(folder, "full", name, name + ".json").is_file())
            main = full_program.cached_unit(os.path.join(folder, "full", "main"), "main",
                                            full_program.module_identity("main", {
                                                n: compiler.sha256((n + "-executable").encode()).hex()
                                                for n in full_program.NAMES},
                                                {"hooks": [], "inline": [], "patches": []}, compiler),
                                            compiler, "abi-1")
            self.assertIsNotNone(main)
            self.assertEqual(main[1]["functions"], 4)
            self.assertEqual(main[1]["missing_calls"], 1)

    def test_calls_to_nowhere_get_the_module_table_trap_stub(self):
        compiler = FakeCompiler()
        with tempfile.TemporaryDirectory() as folder:
            result = self.build(folder, compiler)
            with open(result["main"], "rb") as stream:
                defined, _ = object_symbols(stream.read())
            self.assertIn(f"f_{BASES['main'] + 0x100:x}", defined)
            table = next(s for s, cpp, _ in compiler.compiled if "rt_module_main" in s)
            self.assertIn("no code at call target", table)

    def test_exception_units_keep_includes_outside_the_c_linkage_block(self):
        compiler = FakeCompiler()
        with tempfile.TemporaryDirectory() as folder:
            self.build(folder, compiler)
        units = [(s, cpp, compact) for s, cpp, compact in compiler.compiled if "__try" in s]
        self.assertEqual(len(units), 1)
        source, cpp, compact = units[0]
        self.assertTrue(cpp and compact)
        self.assertLess(source.index('#include "recomp.h"'), source.index('extern "C" {'))
        self.assertTrue(source.rstrip().endswith("}"))
        plain = [cpp for s, cpp, _ in compiler.compiled if "__try" not in s]
        self.assertFalse(any(plain))

    def test_skyline_hooks_and_inline_points_follow_recomp(self):
        compiler = FakeCompiler()
        hook = 4
        with tempfile.TemporaryDirectory() as folder:
            result = self.build(folder, compiler, hooks={"main": [hook, 0x999]}, inline={"main": [8, 0x999]})
            with open(result["main"], "rb") as stream:
                defined, _ = object_symbols(stream.read())
            receipt = full_program.cached_unit(os.path.dirname(result["main"]), "main",
                                               full_program.module_identity("main", {
                                                   n: compiler.sha256((n + "-executable").encode()).hex()
                                                   for n in full_program.NAMES},
                                                   {"hooks": [hook, 0x999], "inline": [8, 0x999], "patches": []},
                                                   compiler), compiler, "abi-1")[1]
        name = f"f_{BASES['main'] + hook:x}"
        self.assertTrue({name, name + "_orig"} <= defined)
        table = next(s for s, cpp, _ in compiler.compiled if "rt_module_main" in s)
        self.assertIn(name + "_orig}", table)
        self.assertEqual((receipt["hooks"], receipt["inline_hooks"]), (1, 1))

    def test_links_never_exceed_the_console_input_limit(self):
        layout = dict(LAYOUT, main={"functions": [4 * i for i in range(1030)]})
        for batch in (512, 2):
            compiler = FakeCompiler()
            with tempfile.TemporaryDirectory() as folder, patch.object(full_program, "UNIT_BUDGET", 1), \
                    patch.object(full_program, "LINK_BATCH", batch):
                result = self.build(folder, compiler, layout)
                with open(result["main"], "rb") as stream:
                    defined, _ = object_symbols(stream.read())
            self.assertLessEqual(max(compiler.links), 512)
            self.assertEqual(len({s for s in defined if s.startswith("f_")}), 1030)

    def test_link_limited_groups_inputs(self):
        compiler = FakeCompiler()
        objects = [elf({f"f_{i:x}"}, ()) for i in range(1500)]
        combined = full_program.link_limited(objects, compiler)
        self.assertEqual(len(object_symbols(combined)[0]), 1500)
        self.assertLessEqual(max(compiler.links), 512)
        self.assertGreater(len(compiler.links), 1)
        with self.assertRaises(ValueError):
            full_program.link_limited([], compiler)
        with self.assertRaises(ValueError):
            full_program.link_limited(objects, compiler, limit=513)

    def test_existing_startup_and_player_files_are_left_alone(self):
        compiler = FakeCompiler()
        with tempfile.TemporaryDirectory() as folder:
            kept = {Path(folder, "program", "program.o"): b"startup", Path(folder, "player", "main.reloc.bin"): b"image",
                    Path(folder, "player", "main.o"): b"table"}
            for path, data in kept.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            self.build(folder, compiler)
            for path, data in kept.items():
                self.assertEqual(path.read_bytes(), data)
            written = {p.relative_to(folder).parts[0] for p in Path(folder).rglob("*") if p.is_file()}
            self.assertEqual(written, {"program", "player", "full"})

    def test_second_run_uses_the_isolated_caches(self):
        compiler = FakeCompiler()
        with tempfile.TemporaryDirectory() as folder:
            first = self.build(folder, compiler)
            stamps = {n: os.path.getmtime(p) for n, p in first.items()}
            again = FakeCompiler()
            self.assertEqual(self.build(folder, again), first)
            self.assertEqual((again.compiled, again.links), ([], []))
            Path(first["main"]).write_bytes(b"damaged")
            repaired = FakeCompiler()
            self.assertEqual(self.build(folder, repaired), first)
            self.assertEqual(repaired.compiled, [])
            self.assertTrue(repaired.links)
            with open(first["main"], "rb") as stream:
                self.assertIn("rt_module_main", object_symbols(stream.read())[0])
            for name in ("subsdk0", "sdk"):
                self.assertEqual(os.path.getmtime(first[name]), stamps[name])

    def test_a_dropped_guest_function_is_rejected(self):
        compiler = FakeCompiler(drop={f"f_{BASES['main'] + 4:x}"})
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                self.build(folder, compiler)
            self.assertFalse(Path(folder, "full", "main", "main.o").exists())

    def test_recompiler_exits_become_value_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "hooks.txt mismatch"):
                self.build(folder, FakeCompiler(), failure=SystemExit("hooks.txt mismatch"))


if __name__ == "__main__":
    unittest.main()
