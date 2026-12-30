"""Hardware setup regressions, using generated files without game data."""
import os
import hashlib
import ctypes
import shutil
import subprocess
from io import BytesIO
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

PS5 = Path(__file__).resolve().parents[1] / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent)]
import launch_io
import launch_setup
from archive_program import UpdateExeFS, update_program
from startup_build import cached_unit, object_symbols, write_atomic
from game_version import UPDATE_TITLE_VERSION
from patch_metadata import patch_versions
from test_ps5_revisions import BUILD_TARGET, nso, package
from test_ps5_update_detection import xml_update


class LauncherTests(unittest.TestCase):
    def test_host_commit_failure_discards_only_unpublished_output(self):
        with tempfile.TemporaryDirectory() as root, patch("startup_build.native", None):
            path = Path(root, "game.so")
            path.write_bytes(b"committed")
            for step in ("fsync", "replace"):
                with self.subTest(step=step), patch.object(os, step, side_effect=OSError("full")), \
                        self.assertRaisesRegex(OSError, "full"):
                    write_atomic(str(path), b"new")
                self.assertEqual(path.read_bytes(), b"committed")
                self.assertFalse(Path(str(path) + ".partial").exists())
            write_atomic(str(path), b"retry")
            self.assertEqual(path.read_bytes(), b"retry")

    def test_release_layout_needs_no_path_override(self):
        """Use only the files shown in the PS5 install guide."""
        from addons import refresh_addons
        from archive_program import personal_keys
        from game_card import open_card
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp, "PPSA96505")
            app.mkdir()
            (app / "eboot.bin").touch()
            (app / "Game backup.xci").write_bytes(bytes(256) + b"HEAD")
            (app / "Update 13.0.5.nsp").write_bytes(xml_update())
            (app / "DLC 01.nsp").write_bytes(package(0, kind="AddOnContent"))
            (app / "DLC 02.NSP").write_bytes(package(0, kind="AddOnContent"))
            root = str(app)
            paths = list(launch_setup.backup_paths(root))
            self.assertEqual(launch_setup.inspect_inputs(root, check_prepared=False)[:2],
                             ("Game card image located", "Version 13.0.5 verified"))
            with open_card(paths) as card:
                self.assertEqual(Path(card.name).name, "Game backup.xci")
            self.assertEqual(personal_keys(root, paths), {})
            (app / "prod.keys").write_text("dummy = a1b2\n")
            keys = personal_keys(root, paths)
            self.assertEqual(keys, {"dummy": bytes.fromhex("a1b2")})
            with patch("addons.package_addons", return_value=[]) as scan:
                refresh_addons(root, paths, keys, str(Path(tmp, "player")))
            self.assertEqual({Path(call.args[0]).name for call in scan.call_args_list},
                             {"Game backup.xci", "Update 13.0.5.nsp", "DLC 01.nsp", "DLC 02.NSP"})

    def test_compact_landing_keeps_the_register_reload_and_original_call_order(self):
        from compact_calls import compact_landing_calls
        for callee, helper in (("f_1234", "rt_ps5_call_landing(c, f_1234"),
                               ("rt_lookup(t_)", "rt_ps5_lookup_landing(c, t_")):
            original = ("{ u64 sp_ = x_sp; int lp_ = 0; __try { c->x[0] = x_0; " + callee
                        + "(c); x_1 = c->x[1]; } __except (rt_eh_filter(GetExceptionInformation(), sp_, 0x98ull))"
                        " { lp_ = 1; } if (lp_) { x_sp = c->sp; goto L_98; } }")
            result = compact_landing_calls(original)
            self.assertNotIn("__try", result)
            self.assertIn("if (" + helper + ", sp_, 0x98ull)) { x_sp = c->sp; goto L_98; }", result)
            self.assertLess(result.index("c->x[0] ="), result.index(helper))
            self.assertLess(result.index("goto"), result.index("x_1 ="))
            self.assertEqual(compact_landing_calls(original.replace(callee, "unknown_call")), original.replace(callee, "unknown_call"))

    def test_roster_milestones_use_utc_across_leap_days(self):
        from addons import milestone_time
        from datetime import datetime, timezone
        for year, month, day in ((1969, 12, 31), (1970, 1, 1), (2000, 2, 29), (2100, 3, 1), (2400, 2, 29)):
            moment = datetime(year, month, day, 23, 59, 58, tzinfo=timezone.utc)
            stamp = (moment - datetime(1970, 1, 1, tzinfo=timezone.utc)).total_seconds()
            with patch.dict(sys.modules, {"datetime": None, "math": None}):
                self.assertEqual(milestone_time(stamp), (year, month, day, 23, 59, 58))

    def test_debug_roster_changes_live_then_survives_closing_before_autosave(self):
        from addons import apply_base_roster, roster_pending, unlock_live_roster
        from game_version import MAIN_BUILD_ID
        from unlock_all import LAYOUTS, SAVE, STARTERS
        _, size, flags, _, _ = LAYOUTS[MAIN_BUILD_ID]
        data = bytearray(size)
        struct.pack_into("<III", data, 0, size, 0x1b, 0xd005)
        for n in STARTERS:
            data[flags + n * 8] = 1
        data[1000] = 98
        header = b"NSO0" + bytes(0x3c) + bytes.fromhex(MAIN_BUILD_ID).ljust(32, b"\0")
        archive = SimpleNamespace(modules={"main": (0, 0x60)}, section=SimpleNamespace(read=lambda off, n: header))
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, SAVE)
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
            apply_base_roster(root, archive)
            self.assertEqual(path.read_bytes(), data)
            live = bytearray(data)
            self.assertEqual(unlock_live_roster(memoryview(live), root), 66)
            self.assertTrue(all(live[flags + n * 8] == 1 for n in range(74)))
            self.assertEqual(live[flags + 74 * 8:flags + 86 * 8], data[flags + 74 * 8:flags + 86 * 8])
            self.assertEqual(path.read_bytes(), data)
            # A separate field saved by the game after the request survives recovery.
            data[1000] = 99
            path.write_bytes(data)
            apply_base_roster(root, archive)
            saved = path.read_bytes()
            self.assertEqual(saved[1000], 99)
            self.assertTrue(all(saved[flags + n * 8] == 1 for n in range(74)))
            self.assertFalse(Path(roster_pending(root)).exists())

    @staticmethod
    def addon_package(owner, index, version=0):
        from test_nca_containers import partition
        title = owner + 0x1000 + index
        cnmt = bytearray(0x2c)
        struct.pack_into("<QIB", cnmt, 0, title, version, 0x82)
        struct.pack_into("<QI", cnmt, 0x20, owner, UPDATE_TITLE_VERSION)
        directory = partition([("meta.cnmt", bytes(cnmt))], False)
        nca = bytearray(0xe00)
        nca[0x200:0x204] = b"NCA3"
        nca[0x205] = 1
        struct.pack_into("<QQ", nca, 0x208, len(nca), title)
        struct.pack_into("<II", nca, 0x240, 6, 7)
        nca[0x402:0x405] = bytes((1, 2, 1))
        struct.pack_into("<QQ", nca, 0x440, 0, len(directory))
        nca[0xc00:0xc00+len(directory)] = directory
        return partition([("meta.cnmt.nca", bytes(nca))], False)

    def test_dlc_discovery_ignores_other_titles_and_retains_the_last_complete_scan(self):
        from addons import refresh_addons
        from patch_metadata import TITLE
        addon = self.addon_package
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dlc, player = root / "dlc", root / "player"
            dlc.mkdir()
            (dlc / "p.nsp").write_bytes(addon(TITLE, 1))
            (dlc / "p-new.nsp").write_bytes(addon(TITLE, 1, 2 << 16))
            (dlc / "unrelated.nsp").write_bytes(addon(TITLE + 0x20000, 2))
            bundle = root / "update-and-dlc.nsp"
            bundle.write_bytes(addon(TITLE, 2))
            records = refresh_addons(tmp, [str(bundle)], {}, str(player))
            self.assertEqual(records, {1: (TITLE, 1, 2 << 16, UPDATE_TITLE_VERSION),
                                       2: (TITLE, 2, 0, UPDATE_TITLE_VERSION)})
            config = player / "aoc.cfg"
            original = config.read_bytes()
            (dlc / "partial.nsp").write_bytes(b"PFS0")
            with self.assertRaisesRegex(ValueError, "partial.nsp"):
                refresh_addons(tmp, [str(bundle)], {}, str(player))
            self.assertEqual(config.read_bytes(), original)

    def test_dlc_mixed_loose_zip_and_subfolders_with_console_reads(self):
        from addons import refresh_addons
        from patch_metadata import TITLE
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nested = root / "DLC" / "Fighters [v2] – 追加"
            nested.mkdir(parents=True)
            (nested / "A & B ™.NsP").write_bytes(self.addon_package(TITLE, 1))
            with zipfile.ZipFile(root / "Packs ® [01].ZIP", "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("a/一.nsp", self.addon_package(TITLE, 2))
                z.writestr("b/一.nsp", self.addon_package(TITLE, 3))
                z.writestr("__MACOSX/._一.nsp", b"ignore")
                z.writestr("../outside.txt", b"ignore")
                z.writestr("data.xci", b"ignore")
            with zipfile.ZipFile(nested / "Extra.zip", "w", zipfile.ZIP_STORED) as z:
                z.writestr("A & B ™.NSP", self.addon_package(TITLE, 1, 2 << 16))
                z.writestr("C.nsp", self.addon_package(TITLE + 0x20000, 4))
            expected = {i: (TITLE, i, (2 << 16) if i == 1 else 0, UPDATE_TITLE_VERSION) for i in (1, 2, 3)}
            logs = []
            backend = SimpleNamespace(size=os.path.getsize, log=logs.append,
                                      read=lambda p, pos, n: Path(p).read_bytes()[pos:pos+n])
            with patch.object(launch_io, "native", backend):
                paths = launch_setup.backup_paths(tmp)
                records = refresh_addons(tmp, paths, {}, str(root / "player"))
            self.assertEqual(records, expected)
            self.assertEqual(sum("DLC archive" in msg for msg in logs), 2)
            self.assertFalse((root / "a").exists())
            self.assertFalse((root / "outside.txt").exists())
            self.assertTrue((root / "player" / "aoc.cfg").is_file())

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "Linux C compiler required")
    def test_large_dlc_scans_reach_player_without_truncation(self):
        from addons import refresh_addons
        from patch_metadata import TITLE
        # Compile the real count/list entry points with a one-thread host and
        # synthetic output buffer. Reopen in a fresh process for each scan.
        source = (PS5.parents[1] / "runtime/hle_env.c").read_text()
        code = source[source.index("enum { AOC_END"):source.index("HLE(_ZN2nn3pdm30Query")]
        harness = r'''
            #include <stdio.h>
            #include <stdlib.h>
            #include <stdint.h>
            #include <assert.h>
            typedef int32_t i32;
            typedef uint32_t u32;
            typedef int BOOL, INIT_ONCE;
            typedef struct { uintptr_t x[3]; } Cpu;
            #define INIT_ONCE_STATIC_INIT 0
            #define InitOnceBeginInitialize(p,f,a,b) (*(a) = !*(p))
            #define InitOnceComplete(p,f,a) (*(p) = 1)
            #define HLE(name) static void name(Cpu *c)
            static void st32(uintptr_t p, u32 v) { *(u32 *)p = v; }
            static char *rt_data_dir;
        ''' + code + r'''
            int main(int argc, char **argv) {
                assert(argc == 3);
                rt_data_dir = argv[1];
                unsigned total = atoi(argv[2]);
                Cpu c = {0};
                _ZN2nn3aoc17CountAddOnContentEv(&c);
                assert(c.x[0] == total);
                for (unsigned at = 0; at < total; at += 31) {
                    u32 page[32] = {0};
                    c = (Cpu){{(uintptr_t)page, at, 31}};
                    _ZN2nn3aoc16ListAddOnContentEPiii(&c);
                    assert(c.x[0] == (total - at < 31 ? total - at : 31));
                    for (unsigned j = 0; j < c.x[0]; ++j)
                        assert(page[j] == (at+j+1 == total ? 4095 : at+j+1));
                    assert(!page[c.x[0]]);
                }
                c = (Cpu){{0,total,1}};
                _ZN2nn3aoc16ListAddOnContentEPiii(&c);
                assert(!c.x[0]);
            }
        '''
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "count"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-x", "c", "-", "-o", exe],
                           input=harness.encode(), check=True)
            for count in (100, 200, 256, 513):
                with self.subTest(count=count):
                    app = root / str(count)
                    dlc = app / "dlc" / "extra"
                    dlc.mkdir(parents=True)
                    player = app / "player"
                    with zipfile.ZipFile(dlc / "Batch.zip", "w", zipfile.ZIP_DEFLATED) as z:
                        for i in range(1, count):
                            payload = self.addon_package(TITLE, i)
                            if i % 2:
                                (dlc / f"Item {i}.nsp").write_bytes(payload)
                            else:
                                z.writestr(f"sub/{i}.nsp", payload)
                        z.writestr("latest.nsp", self.addon_package(TITLE, 1, 2 << 16))
                        z.writestr("sparse.nsp", self.addon_package(TITLE, 4095))
                    records = refresh_addons(str(app), [], {}, str(player))
                    self.assertEqual(len(records), count)
                    self.assertEqual(records[1][2], 2 << 16)
                    with (player / "aoc.cfg").open("a") as f:
                        f.write("1 duplicate\n-1\n4096\n2junk\n")
                    subprocess.run([exe, player, str(count)], check=True)

    def test_failed_dlc_zip_keeps_prior_list_and_reports_member(self):
        from addons import refresh_addons
        from patch_metadata import TITLE
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            player = root / "player"
            bundle = root / "Packs.zip"
            with zipfile.ZipFile(bundle, "w") as z:
                z.writestr("good.nsp", self.addon_package(TITLE, 1))
            paths = list(launch_setup.backup_paths(tmp))
            refresh_addons(tmp, paths, {}, str(player))
            config = player / "aoc.cfg"
            complete = config.read_bytes()
            with zipfile.ZipFile(bundle, "a") as z:
                z.writestr("new.nsp", self.addon_package(TITLE, 2))
                z.writestr("bad.nsp", b"PFS0")
            with patch.object(launch_setup, "report") as log:
                launch_setup._scan_optional_dlc(tmp, paths, {}, str(player))
            self.assertIn("Packs.zip: bad.nsp", log.call_args.args[0])
            self.assertEqual(config.read_bytes(), complete)
            with patch("addons._MEMBER_LIMIT", 12):
                with self.assertRaisesRegex(ValueError, "good.nsp.*Extract"):
                    refresh_addons(tmp, paths, {}, str(player))
            bundle.write_bytes(b"PK")
            with self.assertRaisesRegex(ValueError, "Packs.zip"):
                refresh_addons(tmp, paths, {}, str(player))
            self.assertEqual(config.read_bytes(), complete)

    def test_stock_nro_header_keeps_its_trap_without_lifting_metadata(self):
        from fighter_build import stock_code_ranges
        raw = bytearray(0x84)
        raw[0x10:0x14] = b"NRO0"
        module = SimpleNamespace(image=raw, u32=lambda at: struct.unpack_from("<I", raw, at)[0])
        ranges = [(0, 0x80), (0x80, 4)]
        self.assertEqual(stock_code_ranges(module, ranges), [(0, 4), (0x80, 4)])
        struct.pack_into("<I", raw, 0, 0x14000020)
        self.assertEqual(stock_code_ranges(module, ranges), ranges)

    def test_fighter_build_selection_accepts_only_stock_names(self):
        from fighter_build import selected_modules
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(selected_modules(folder), [])
            config = Path(folder, "opensmash-build.json")
            config.write_text('{"modules":["richter","pichu","richter"]}')
            self.assertEqual(selected_modules(folder), ["richter", "pichu"])
            config.write_text('{"modules":["../some-file"]}')
            with self.assertRaises(ValueError):
                selected_modules(folder)

    def test_priority_never_excludes_a_stock_fighter_or_random_cpu(self):
        from fighter_build import build_order, stock_module_order
        from stock_roster import STOCK_MODULES
        index = {"modules": dict.fromkeys(STOCK_MODULES)}
        canonical = stock_module_order(index)
        order = build_order(["sonic", "luigi", "sonic"], canonical)
        self.assertEqual(order[:2], ("lua2cpp_sonic", "lua2cpp_luigi"))
        self.assertEqual(sorted(order), list(canonical))
        self.assertEqual(len(order), 98)
        for missing in ("lua2cpp_shizue", "lua2cpp_common", "lua2cpp_trail"):
            broken = dict(index["modules"])
            del broken[missing]
            with self.assertRaisesRegex(ValueError, missing):
                stock_module_order({"modules": broken})

    def test_final_link_rejects_changed_missing_and_repeated_modules(self):
        import json
        from stock_roster import MANIFEST, STOCK_MODULES, TABLE, link_inputs, object_name
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = b"registry"
            (root / TABLE).write_bytes(registry)
            modules = []
            for name in STOCK_MODULES:
                path = root / object_name(name)
                path.parent.mkdir(parents=True)
                payload = name.encode()
                path.write_bytes(payload)
                modules.append({"name": name, "object": object_name(name), "functions": 1, "factories": 1,
                                "sha256": hashlib.sha256(payload).hexdigest(), "build_id": "abc"})
            manifest = {"table": TABLE, "table_sha256": hashlib.sha256(registry).hexdigest(),
                        "abi": "test", "modules": modules}
            record = root / MANIFEST
            record.write_text(json.dumps(manifest))
            self.assertEqual(len(link_inputs(root, "test")), len(STOCK_MODULES) + 1)
            record.write_text(json.dumps(dict(manifest, modules=modules[:-1] + modules[:1])))
            with self.assertRaisesRegex(ValueError, "incomplete"):
                link_inputs(root, "test")
            record.write_text(json.dumps(manifest))
            (root / object_name("lua2cpp_shizue")).write_bytes(b"damaged")
            with self.assertRaisesRegex(ValueError, "shizue"):
                link_inputs(root, "test")
            (root / object_name("lua2cpp_shizue")).unlink()
            with self.assertRaises(FileNotFoundError):
                link_inputs(root, "test")

    def test_console_reader_can_reload_an_object_larger_than_one_native_read(self):
        data = b"0123456789abcdef"
        reads = []
        def chunk_at(path, offset, size):
            reads.append(size)
            return data[offset:offset + size]
        backend = SimpleNamespace(size=lambda _: len(data), read=chunk_at)
        with patch.object(launch_io, "native", backend), patch.object(launch_io.ConsoleReader, "max_read", 5):
            with launch_io.reader("item.o") as f:
                self.assertEqual(f.read(), data)
                self.assertEqual(f.read(), b"")
            self.assertEqual(reads, [5, 5, 5, 1])

    def test_source_roster_detects_a_misdirected_ai_factory_and_a_replaced_entry(self):
        from stock_roster import entry_digest
        from verify_roster import verify_source_bindings

        def entries(offsets):
            return entry_digest(offsets, lambda data: hashlib.sha256(data).digest())

        name = "lua2cpp_shizue"
        ai = "create_agent_fighter_ai_action_shizue"
        fighter = "create_agent_fighter_shizue"
        source = {"build_id": "1234", "functions": 2, "entry_offsets_sha256": entries([4, 8]),
                  "factories": 2, "factory_offsets": {ai: 4, fighter: 8}}
        linked = dict(source, entry_offsets_sha256=entries([8, 4]))
        verify_source_bindings(name, source, linked)
        with self.assertRaisesRegex(ValueError, ai):
            verify_source_bindings(name, source, dict(linked, factory_offsets={ai: 8, fighter: 4}))
        with self.assertRaisesRegex(ValueError, ai):
            verify_source_bindings(name, source, dict(linked, factory_offsets={fighter: 8}))
        with self.assertRaisesRegex(ValueError, "function table"):
            verify_source_bindings(name, source, dict(linked, entry_offsets_sha256=entries([4, 12])))
        with self.assertRaisesRegex(ValueError, "Run setup again"):
            verify_source_bindings(name, {"build_id": "1234"}, linked)

    def test_large_compiler_objects_use_the_extended_section_count(self):
        header_size = section_size = 64
        count = 0xff02
        strings = b"\0compiled\0required\0"
        strings_at = header_size + section_size * count
        symbols_at = strings_at + len(strings)
        obj = bytearray(symbols_at + 3 * 24)
        obj[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<HH", obj, 16, 1, 62)
        struct.pack_into("<Q", obj, 40, header_size)
        struct.pack_into("<H", obj, 58, section_size)
        struct.pack_into("<Q", obj, header_size + 32, count)
        struct.pack_into("<IIQQQQIIQQ", obj, header_size + (count - 2) * section_size,
                         0, 3, 0, 0, strings_at, len(strings), 0, 0, 1, 0)
        struct.pack_into("<IIQQQQIIQQ", obj, header_size + (count - 1) * section_size,
                         0, 2, 0, 0, symbols_at, 72, count - 2, 1, 8, 24)
        obj[strings_at:symbols_at] = strings
        struct.pack_into("<IBBHQQ", obj, symbols_at + 24, 1, 0x12, 0, 1, 0, 0)
        struct.pack_into("<IBBHQQ", obj, symbols_at + 48, 10, 0x10, 0, 0, 0, 0)
        self.assertEqual(object_symbols(obj), ({"compiled"}, {"required"}))
        struct.pack_into("<Q", obj, header_size + 32, count + 50)
        with self.assertRaisesRegex(ValueError, "Invalid ELF section table"):
            object_symbols(obj)

    def test_runtime_module_relocates_from_the_game_and_rejects_a_mismatch(self):
        from player_files import prepare_nro
        from test_plugin_untouched import nro
        ident = "1234" * 8
        raw = bytearray(nro(build_id=bytes.fromhex(ident)))
        base = 0x7220000000
        struct.pack_into("<I", raw, 0x38, 16)
        struct.pack_into("<6Q", raw, 0x2a0, 7, 0x2d0, 8, 24, 0, 0)
        struct.pack_into("<QQq", raw, 0x2d0, 0x2f8, 1027, 0x208)
        with tempfile.TemporaryDirectory() as folder:
            prepare_nro(folder, "sample", ident, base, len(raw) + 16, raw)
            path = Path(folder, "sample.reloc.bin")
            result = path.read_bytes()
            self.assertEqual(len(result), len(raw) + 16)
            self.assertEqual(struct.unpack_from("<Q", result, 0x2f8)[0], base + 0x208)
            self.assertEqual(result[-16:], bytes(16))
            with self.assertRaises(ValueError):
                prepare_nro(folder, "sample", "AAAA", base, len(result), raw)
            self.assertEqual(path.read_bytes(), result)

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "Linux C compiler required")
    def test_stock_player_prepares_directly_in_the_final_buffer(self):
        """Compare the console reader with the Python builder on generated modules."""
        from test_plugin_untouched import nro
        from nso import Module
        import recomp
        with tempfile.TemporaryDirectory() as folder:
            lib = Path(folder, "stock.so")
            wrapper = '''#include "stock_image.h"
                const char *load(unsigned char *out, size_t size, const unsigned char *raw,
                                 size_t bytes, const char *id, uint64_t base) {
                    return ssu_stock_image(out, size, raw, bytes, id, base);
                }
            '''
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2", "-fPIC", "-shared",
                            "-I", str(PS5.parents[1] / "runtime/ps5"), "-x", "c", "-", "-o", lib],
                           input=wrapper.encode(), check=True)
            load = ctypes.CDLL(str(lib)).load
            load.restype = ctypes.c_char_p
            load.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
                             ctypes.c_char_p, ctypes.c_uint64]
            base = 0x7220000000
            for length in (0x500, 1396736, 13348864):
                raw = bytearray(nro(build_id=b"\x12\x30"))
                raw.extend(b"\x5a" * (length - len(raw)))
                struct.pack_into("<I", raw, 0x18, length)
                struct.pack_into("<II", raw, 0x34, length - 0x280, 64)
                # Both tables, signed addends, an ignored import, an unaligned
                # write at the data boundary and a relocation into zero-fill.
                struct.pack_into("<14Q", raw, 0x280, 5, 0x440, 6, 0x428, 7, 0x380, 8, 72, 23, 0x400, 2, 24, 0, 0)
                struct.pack_into("<IBBHQQ", raw, 0x428, 1, 0, 0, 1, 0, 0)
                raw[0x440:0x446] = b"\0test\0"
                struct.pack_into("<QQq", raw, 0x380, length + 56, 1027, 44)
                struct.pack_into("<QQq", raw, 0x398, length - 32, 1026, 21)
                struct.pack_into("<QQq", raw, 0x3b0, length - 4, 1027, -35)
                struct.pack_into("<QQq", raw, 0x400, length - 16, (1 << 32) | 1027, 57)
                plain = bytes(raw)
                module = Module("sample", raw=raw)
                expected, count = recomp.relocated_image(module, base)
                self.assertEqual(count, 3)
                output = bytearray(b"\xaa" * (len(expected) + 1))
                image = (ctypes.c_ubyte * len(output)).from_buffer(output)
                src = (ctypes.c_ubyte * length).from_buffer(raw)
                self.assertIsNone(load(image, len(expected), src, length, b"123", base))
                self.assertEqual(raw, plain)
                self.assertEqual(output[:-1], expected)
                self.assertEqual(output[-1], 0xaa)
                if length != 0x500:
                    continue
                original = bytes(output)
                for offset, fmt, bad in [(4, "<I", length), (0x10, "<I", 0), (0x34, "<I", length),
                                         (0x40, "<I", 0), (0x244, "<i", -2048), (0x24c, "<i", length),
                                         (0x288, "<Q", length + 1), (0x2b8, "<Q", 25),
                                         (0x2c8, "<Q", 2**64 - 1), (0x400, "<Q", length + 57),
                                         (0x410, "<q", -base - 1)]:
                    with self.subTest(offset=offset):
                        raw[:] = plain
                        struct.pack_into(fmt, raw, offset, bad)
                        self.assertIsNotNone(load(image, len(expected), src, length, b"123", base))
                        self.assertEqual(output, original)

    def test_player_reuses_verified_images_and_repairs_a_damaged_image(self):
        from boot_layout import BASES, BUILD_IDS
        from player_files import load_table
        base = BASES["main"]
        raw = bytes(16)
        digest = lambda data: hashlib.sha256(data).digest()
        compiler = SimpleNamespace(sha256=digest, compile_unit=lambda src, cpp: b"table")
        archive = SimpleNamespace(read_module=lambda name: raw)
        module = SimpleNamespace(verified=True, build_id=BUILD_IDS["main"], path="main", image=raw,
                                 mem_end=32, text=range(4), relocs=[(8, 1027, 0, 4)])
        with tempfile.TemporaryDirectory() as tmp, patch("player_files.Module", return_value=module) as parse, \
                patch("player_files.recomp.module_table", return_value=("source", 0, 0)), \
                patch("player_files.object_symbols", return_value=({"rt_module_main"}, {f"f_{base:x}"})):
            def prepare():
                return load_table(archive, "main", [base], digest(raw).hex(), tmp, compiler, "test", lambda _: None)
            _, first = prepare()
            image = Path(tmp) / "main.reloc.bin"
            expected = bytes(8) + struct.pack("<Q", base + 4) + bytes(16)
            self.assertEqual(image.read_bytes(), expected)
            self.assertEqual(prepare()[1], first)
            self.assertEqual(parse.call_count, 1)
            image.write_bytes(bytes(len(expected)))
            self.assertEqual(prepare()[1], first)
            self.assertEqual(parse.call_count, 2)
            self.assertEqual(image.read_bytes(), expected)

    def test_embedded_signed_offset_is_data_and_an_independent_call_stays_a_call(self):
        from funcs import bl_targets
        from lift import Lifter
        # Save LR, point it at -4, read the displacement and restore the caller's LR.
        words = (0xaa1e03e9, 0x94000002, 0xfffffffc, 0xb94003c4, 0x93407c84, 0x8b1e0080, 0xaa0903fe, 0xd65f03c0)
        image = struct.pack("<8I", *words)
        self.assertEqual(bl_targets(image, 0, 0, len(image)), set())
        _, unsupported, calls = Lifter(image, {0}).lift_function(0, len(image))
        self.assertFalse(unsupported)
        self.assertFalse(calls)
        # A second caller targeting the same label still establishes an entry.
        two_callers = image + struct.pack("<I", 0x94000000 | ((12 - len(image)) // 4 & 0x3ffffff))
        self.assertEqual(bl_targets(two_callers, 0, 0, len(two_callers)), {12})
        # A normal call forward by eight bytes whose callee returns is not the literal convention.
        ordinary = struct.pack("<5I", 0x94000002, 0xd503201f, 0xd65f03c0, 0xd503201f, 0xd65f03c0)
        self.assertEqual(bl_targets(ordinary, 0, 0, len(ordinary)), {8})

    def test_update_supplies_all_three_module_bytes_without_prepared_files(self):
        def partition(files):
            names, table, data = bytearray(), bytearray(), bytearray()
            for name, content in files:
                table += struct.pack("<QQII", len(data), len(content), len(names), 0)
                names += name.encode() + b"\0"
                data += content
            return struct.pack("<4sIII", b"PFS0", len(files), len(names), 0) + table + names + data

        boot = [(name, name.encode().ljust(513, b"\x91")) for name in ("main", "sdk", "subsdk0")]
        files = partition(boot)
        header = bytearray(0xc00)
        header[0x200:0x204] = b"NCA3"
        end = (len(header) + len(files) + 511) // 512
        struct.pack_into("<QQ", header, 0x208, end * 512, 0x01006A800016E000)
        struct.pack_into("<II", header, 0x240, 6, end)
        header[0x402:0x405] = bytes((1, 2, 1))
        struct.pack_into("<QQ", header, 0x440, 0, len(files))
        program = (header + files).ljust(end * 512, b"\0")
        ident = "12" * 16
        xml = (f"<ContentMeta><Type>Patch</Type><Id>0x01006a800016e800</Id><OriginalId>0x01006a800016e000</OriginalId>"
               f"<Version>{UPDATE_TITLE_VERSION}</Version><Content><Type>Program</Type><Id>{ident}</Id></Content></ContentMeta>")
        package_data = partition([("record.cnmt.xml", xml.encode()), (ident + ".nca", program)])
        stream = BytesIO(package_data)
        stream.name = "test.nsp"
        selected = update_program(stream)
        self.assertEqual(selected[0], ident + ".nca")
        archive = UpdateExeFS(stream, selected, {})
        self.assertEqual(dict(boot), {name: archive.read_module(name) for name, _ in boot})
        with self.assertRaises(ValueError):
            update_program(BytesIO(package_data[:-1]))

    def test_cache_requires_matching_source_compiler_and_output_hash(self):
        from json import dumps
        digest = lambda data: hashlib.sha256(data).digest()
        compiler = SimpleNamespace(sha256=digest)
        with tempfile.TemporaryDirectory() as folder:
            obj = b"local compiler output"
            record = {"abi":"v2", "input":"update", "object":digest(obj).hex()}
            write_atomic(os.path.join(folder, "sdk.json"), dumps(record).encode())
            write_atomic(os.path.join(folder, "sdk.o"), obj)
            self.assertEqual(cached_unit(folder, "sdk", "update", compiler, "v2"), (obj, record))
            self.assertIsNone(cached_unit(folder, "sdk", "other update", compiler, "v2"))
            self.assertIsNone(cached_unit(folder, "sdk", "update", compiler, "v3"))
            Path(folder, "sdk.o").write_bytes(b"incomplete")
            self.assertIsNone(cached_unit(folder, "sdk", "update", compiler, "v2"))

    def test_normal_setup_does_not_consult_a_prepared_executable(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(launch_setup, "program_status", side_effect=AssertionError("prepared executable accessed")):
                self.assertEqual(launch_setup.inspect_inputs(folder, check_prepared=False)[2], "Checking the update")

    def test_compile_neighbors_stay_inside_the_module_range_and_skip_import_stubs(self):
        from check_startup import BootModule

        module = BootModule.__new__(BootModule)
        module.base = 0x100000
        module.sizes = {0x3ff0: 16, 0x4000: 32, 0x4020: 16, 0x4100: 16, 0x7ff0: 48, 0x8040: 24}
        module.starts = sorted(module.sizes)
        module.stubs = {0x4020: "imported"}
        self.assertEqual(set(module.nearby_functions(0x104100)), {0x104000, 0x104100})
        self.assertFalse(tuple(module.nearby_functions(0x204100)))

    def test_console_compiles_pointer_and_named_callbacks(self):
        from boot_layout import SDK_CALLBACKS
        from nso import Segment
        from startup_program import get_units

        image = bytearray(0x40)
        # ADR x1, +0x20 selects the worker. ADR x2, +0x2c points to data.
        struct.pack_into("<III", image, 0, 0x10000101, 0x10000162, 0xd65f03c0)
        struct.pack_into("<I", image, 0x20, 0xd65f03c0)
        struct.pack_into("<I", image, 0x30, 0xd65f03c0)
        binary = SimpleNamespace(exports=[(SDK_CALLBACKS[-1], 0x30, 4, 0x12, 1)], text=Segment("text", 0, len(image)),
                                 u32=lambda at: struct.unpack_from("<I", image, at)[0])
        visits = []
        def lift(at, size):
            visits.append(at)
            return "void test(void) {}", [], set()
        module = SimpleNamespace(module=binary, name="sdk", base=0x1000, sizes={0:12, 0x20:4, 0x30:4},
                                 stubs={}, lifter=SimpleNamespace(hookable=[], lift_function=lift))
        with patch("startup_program.startup_functions", return_value=({}, [0], 0)):
            list(get_units([module], lambda message: None))
        self.assertCountEqual(visits, [0, 0x20, 0x30])

    def test_startup_image_binds_the_main_module_and_preserves_weak_imports(self):
        from check_startup import image_for_check

        module = SimpleNamespace(name="sdk", base=0x4000, file=SimpleNamespace(
            image=bytearray(32), mem_end=48,
            symbols=[("external", 0, 0, 0x12, 0), ("weak", 0, 0, 0x22, 0),
                     ("local", 0x80, 0, 0x12, 1), ("missing", 0, 0, 0x12, 0)],
            relocs=[(0, 1026, 0, 0), (8, 1025, 1, 0), (16, 257, 2, 4),
                    (24, 1027, 0, 0x20), (32, 1026, 3, 0), (40, 1025, 3, 0)]))
        missing = {}
        image = image_for_check(module, {"external": 0x1800}, missing)
        self.assertEqual(struct.unpack("<6Q", image),
                         (0x1800, 0, 0x4084, 0x4020, missing["missing"], missing["missing"]))
        self.assertEqual(len(module.file.image), 32)

    def test_patch_metadata_past_four_gib(self):
        xml = package(UPDATE_TITLE_VERSION).split(b"\0<", 1)[1]
        xml = b"<" + xml
        names = b"large.nca\0info.cnmt.xml\0"
        skip = (1 << 32) + 17
        header = (struct.pack("<4sIII", b"PFS0", 2, len(names), 0)
                  + struct.pack("<QQII", 0, skip, 0, 0)
                  + struct.pack("<QQII", skip, len(xml), len(b"large.nca\0"), 0) + names)
        xml_start = len(header) + skip
        total = xml_start + len(xml)
        offsets = []

        class Storage:
            def size(self, path):
                return total

            def read(self, path, offset, length):
                offsets.append(offset)
                if offset >= xml_start:
                    return xml[offset - xml_start:offset - xml_start + length]
                if offset + length <= len(header):
                    return header[offset:offset + length]
                raise AssertionError("The scanner tried to read the large content file")

        with patch.object(launch_io, "native", Storage()):
            stream = launch_io.ConsoleReader("generated.nsp")
            self.assertEqual(patch_versions(stream, total), {UPDATE_TITLE_VERSION})
            self.assertIn(xml_start, offsets)
            self.assertEqual(stream.seek(-2, os.SEEK_END), total - 2)
            with self.assertRaises(ValueError):
                stream.seek(0, -1)

    def test_folder_error_keeps_independent_executable_result(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "exefs").mkdir()
            (root / "exefs/main").write_bytes(nso(BUILD_TARGET))
            (root / "opensmash-paths.json").write_text('{"files":123}')
            with patch.object(launch_setup.os, "listdir", side_effect=PermissionError("unreadable directory")):
                self.assertEqual(launch_setup.inspect_inputs(temp), (
                    "Add the extracted .xci game backup", "Add the 13.0.5 update", "Version 13.0.5 identified"))

    def test_console_reads_only_the_extracted_game_card(self):
        from game_card import open_card
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "backup.7z"
            archive.write_bytes(bytes.fromhex("377abcaf271c"))
            with open_card([str(archive)]) as card:
                self.assertIsNone(card)
            self.assertIn(".xci", launch_setup.inspect_inputs(temp, False)[0])
            raw = root / "backup.xci"
            raw.write_bytes(bytes(0x100) + b"HEAD")
            with open_card([str(archive), str(raw)]) as card:
                self.assertEqual(card.name, str(raw))
                self.assertEqual(card.tell(), 0)
            self.assertEqual(launch_setup.inspect_inputs(temp, False)[0], "Game card image located")

    def test_valid_update_survives_another_bad_input(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "a.nsp").write_bytes(b"PFS0")
            (root / "b.nsp").write_bytes(xml_update())
            (root / "c.nsp").write_bytes(b"PFS0")
            self.assertEqual(launch_setup.inspect_inputs(temp)[1], "Version 13.0.5 verified")

    def test_console_input_error_with_escaped_filename_does_not_stop_scan(self):
        # Strict UTF-8 logging used to fail at offsets 41-43 on this input.
        bad = "/app0/" + "D" * 17 + "\udce2\udc80\udc93.nsp"
        files = {"/app0/base.xci": bytes(256) + b"HEAD",
                 "/app0/update.nsp": xml_update(),
                 "/app0/remaining.nsp": b"last"}
        lines = []

        def size(path):
            if path == bad:
                raise OSError("unreadable input")
            return len(files[path])

        def log(text):
            lines.append(text.encode("utf-8").decode("utf-8"))

        backend = SimpleNamespace(size=size, read=lambda p, off, n: files[p][off:off+n], log=log)
        paths = ["/app0/base.xci", "/app0/update.nsp", bad, "/app0/remaining.nsp"]
        with patch.object(launch_io, "native", backend), patch.object(launch_setup, "backup_paths", return_value=paths):
            self.assertEqual(launch_setup.inspect_inputs("/app0", False)[:2],
                             ("Game card image located", "Version 13.0.5 verified"))
        self.assertIn("Reading .nsp metadata failed", lines)
        self.assertIn("Update check: verified xml", lines)
        self.assertNotIn("Read .nsp metadata from a 4-byte file", lines)

    def test_console_report_keeps_public_dlc_labels_but_no_directories_or_raw_text(self):
        messages = []
        with patch.object(launch_io, "native", SimpleNamespace(log=messages.append)):
            launch_io.report("DLC archive /private/owner/Café – 追加.zip: 7 packages checked")
            launch_io.report(r"DLC package C:\Users\Owner\Fighter Pack 2.nsp")
            launch_io.report("DLC scan interrupted. Keeping the previous list. Packs.zip: broken.nsp")
            for item in ("pad for user 19876543", "user@invalid.test", "https://invalid.test/?token=abcd",
                         "Lobby 192.0.2.4", "FTP import installed: token", "Guest data\nsecond line",
                         "local-name\0.nsp", "Mod transfer: user name", "Enabled #1: FTP my-name, 1 folders, 0 plugins"):
                launch_io.report(item)
        self.assertEqual(messages, ["DLC archive Café – 追加.zip: 7 packages checked",
                                    "DLC package Fighter Pack 2.nsp",
                                    "DLC scan interrupted. Keeping the previous list. Packs.zip: broken.nsp"])
        for line in messages:
            self.assertEqual(launch_io.diagnostic(line), line)

    def test_private_dlc_labels_are_withheld(self):
        self.assertEqual(launch_io.dlc_label("Pack #3 & Stage (v123456) [01006A800016F123].7z"),
                         "Pack #3 & Stage.7z")
        for item in ("192.0.2.4.zip", "2001:db8::2.7z", "PSN-Jane.nsp", "Fighter_12345678.nsp",
                     "token-Private.zip", "a@b.test.zip", "Fighter\0name.nsp", "bad\udce2.nsp", "AA-BB-CC-DD-EE-FF.nsp",
                     "additional\naccount.nsp", "call (555) 000-0123.nsz", "0123456789abcdef.nsp"):
            with self.subTest(item=repr(item)):
                self.assertEqual(launch_io.diagnostic("DLC package " + item), "DLC package [private package]")
        for line in ("Mods: mode regular, 6 installed, 2 enabled, 0 pending removal, plugin recovery off",
                     "Enabled #2: GameBanana 12345-67890, 1 folders, 0 plugins",
                     "Enabled #3: FTP, 2 folders, 0 plugins",
                     "Mod #3 skipped resources=12 audio=4",
                     "Mod apply phase folders: 583202 ms",
                     "Mod buffered writes: 1204813824 bytes in 7252 ms",
                     "Mod audio streams added: 10",
                     "Applied 3 mod changes together in 0.03 s"):
            self.assertEqual(launch_io.diagnostic(line), line)
        for line in ("Mod apply phase local-name: 123 ms", "Mod audio streams added: Test file",
                     "Mod buffered writes: 123 bytes in 1 ms file.zip"):
            self.assertIsNone(launch_io.diagnostic(line))

    def test_missing_sdk_never_returns_a_successful_translation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "exefs").mkdir()
            (root / "exefs/main").write_bytes(nso(BUILD_TARGET))
            with self.assertRaises(FileNotFoundError):
                launch_setup.translate_startup(temp)


if __name__ == "__main__":
    unittest.main()
