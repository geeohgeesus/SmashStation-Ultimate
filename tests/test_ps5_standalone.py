"""The standalone cache must be reproducible without a previous player or game files."""
import errno
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

PS5 = Path(__file__).resolve().parents[1] / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent)]
import standalone as target
import stock_roster as stock
from boot_layout import BUILD_IDS


def synthetic(shared=False):
    image = bytearray(240)
    image[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HH", image, 16, 3 if shared else 1, 62)
    if shared:
        struct.pack_into("<Q", image, 32, 64)
        struct.pack_into("<HH", image, 54, 56, 2)
        struct.pack_into("<II6Q", image, 64, 1, 5, 0, 0, 0, 240, 240, 16384)
        struct.pack_into("<II6Q", image, 120, 2, 4, 176, 176, 0, 64, 64, 8)
        image += b"rt_game_tables\0ssu_eh_start\0"
    return bytes(image)


class TestStandalone(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Path(tmp.name) / "app"
        self.app.mkdir()
        (self.app / "ssu-interface.o").write_bytes(synthetic())
        self.work = Path(tmp.name) / "empty"
        self.links = []
        self.native = SimpleNamespace(
            sha256=lambda s: hashlib.sha256(s).digest(), progress=lambda s: None,
            link_player=lambda objects: self.links.append(len(objects)) or synthetic(True))
        self.archive = SimpleNamespace(read_module=lambda n: n.encode())

    def run_build(self, missing=None, family=("c", "f", "s")):
        def full(archive, folder, compiler, abi, progress):
            result = {}
            for n in target.MODULES:
                p = Path(folder) / (n+".o")
                p.write_bytes(synthetic())
                result[n] = str(p)
            return result

        def roster(priority, paths, keys, archive, folder, compiler, abi):
            def put(n):
                p = Path(folder)/n
                p.parent.mkdir(exist_ok=True, parents=True)
                p.write_bytes(synthetic())
                return target.file_digest(str(p))
            manifest = dict(abi=abi, table=stock.TABLE, table_sha256=put(stock.TABLE), modules=[])
            for name in stock.STOCK_MODULES:
                if name == missing:
                    continue
                obj = stock.object_name(name)
                manifest["modules"].append(dict(name=name, object=obj, functions=1, factories=0,
                    build_id="synthetic", sha256=put(obj)))
            (Path(folder)/stock.MANIFEST).write_text(json.dumps(manifest))
            return len(manifest["modules"])

        def module(name, **kwargs):
            return SimpleNamespace(verified=True, build_id=BUILD_IDS[name])

        ids = SimpleNamespace(COMPILER_ABI=family[0], FIGHTER_ABI=family[1], CONSOLE_ABI=family[2])
        with patch.dict(sys.modules, {"build_identity": ids}), patch("nso.Module", module), \
                patch("recomp.relocated_image", return_value=(b"image", 0)), \
                patch("full_program.build_full_program", full), patch("fighter_build.build_stock", roster):
            return target.build(self.archive, str(self.app), [], None, self.native, str(self.work))

    def test_cold_then_warm_then_damaged_cache(self):
        self.assertFalse(self.work.exists())
        self.assertTrue(self.run_build())
        self.assertEqual(self.links, [103])  # interface + 3 programs + roster table + 98 modules
        self.assertTrue(self.run_build())
        self.assertEqual(self.links, [103])
        (self.work/"player/sdk.reloc.bin").write_bytes(b"broken")
        self.assertTrue(self.run_build())
        self.assertEqual(self.links, [103, 103])
        self.assertEqual((self.work/"player/sdk.reloc.bin").read_bytes(), b"image")

    def test_logging_update_reuses_whole_player_and_stock_roster(self):
        from cache_compat import PUBLIC_105, FILTERED_TEST, STORAGE_TEST, OVERLAY_TEST, CACHE_106
        for family in (PUBLIC_105, FILTERED_TEST, STORAGE_TEST, OVERLAY_TEST):
            self.work = self.app / family[2]
            self.links.clear()
            with self.subTest(compiler=family[0]):
                self.assertTrue(self.run_build(family=family))
                self.assertTrue(self.run_build(family=CACHE_106))
                self.assertEqual(self.links, [103])
                files = stock.link_inputs(str(self.work), CACHE_106[1])
                self.assertEqual(len(files), 99)
                Path(files[-1]).write_bytes(b"broken")
                with self.assertRaisesRegex(ValueError, "changed"):
                    stock.link_inputs(str(self.work), CACHE_106[1])
                (self.work/"player/sdk.reloc.bin").write_bytes(b"broken")
                self.assertTrue(self.run_build(family=CACHE_106))
                self.assertEqual(self.links, [103, 103])

    def test_log_only_upgrade_rechecks_the_plugin_configuration_and_files(self):
        from cache_compat import PUBLIC_105, FILTERED_TEST, STORAGE_TEST, OVERLAY_TEST, CACHE_106
        from skyline_player import _complete
        path = self.app / "game.so"
        for family in (PUBLIC_105, FILTERED_TEST, STORAGE_TEST, OVERLAY_TEST):
            path.write_bytes(synthetic(True))
            prior = dict(abi=family[3], stock="stock", modules=["example"], inputs=["mod"], hooks="hooks")
            rec = dict(identity=prior, files={path.name: target.file_digest(str(path))})
            (self.app/"plugins-build.json").write_text(json.dumps(rec))
            current = dict(prior, abi=CACHE_106[3])
            self.assertTrue(_complete(str(self.app), current, [path.name]))
            for field, value in (("stock", "bad"), ("modules", []), ("inputs", ["other"]), ("hooks", "different"),
                                 ("abi", CACHE_106[2])):
                self.assertFalse(_complete(str(self.app), dict(current, **{field: value}), [path.name]))
            path.write_bytes(b"changed")
            self.assertFalse(_complete(str(self.app), current, [path.name]))

    def test_no_link_or_receipt_for_missing_fighter(self):
        with self.assertRaisesRegex(ValueError, "Incomplete roster"):
            self.run_build(stock.STOCK_MODULES[4])
        self.assertEqual([], self.links)
        self.assertFalse((self.work/"player/ssu-build.json").exists())

    def test_full_disk_remnant_reuses_all_images_and_only_replaces_changes(self):
        import build_storage
        from cache_compat import PUBLIC_105, CACHE_106
        self.run_build(family=PUBLIC_105)
        player = self.work / "player"
        (player/"game.so.partial").write_bytes(b"abandoned")
        (player/"other.partial").write_bytes(b"untouched")
        with patch.object(build_storage, "write_atomic", wraps=build_storage.write_atomic) as writes:
            self.assertTrue(self.run_build(family=CACHE_106))
            self.assertFalse((player/"game.so.partial").exists())
            self.assertEqual((player/"other.partial").read_bytes(), b"untouched")
            writes.assert_not_called()
            self.assertEqual(self.links, [103])
            (player/"main.reloc.bin").write_bytes(b"imagd")
            self.assertTrue(self.run_build(family=CACHE_106))
            self.assertEqual([Path(c.args[0]).name for c in writes.call_args_list], ["main.reloc.bin"])
            self.assertEqual((player/"main.reloc.bin").read_bytes(), b"image")

    def test_prune_only_verified_intermediates_and_keep_variant_units(self):
        from build_storage import reclaim_parts
        root = self.work / "full" / "main"
        root.mkdir(parents=True)
        for name in ("part-0000.o", "part-0001.o", "part-0000.json", "part-0001.json",
                     "main.o", "unit-0000.o", "unit-0000.json", "table.o", "part-9202.o"):
            (root/name).write_bytes(b"test")
        record = dict(abi="test", module="main", format=1, link_inputs=3, object="incorrect")
        (root/"main.json").write_text(json.dumps(record))
        reclaim_parts(str(self.work), "test")
        self.assertTrue((root/"part-0000.o").exists())
        record["object"] = target.file_digest(str(root/"main.o"))
        (root/"main.json").write_text(json.dumps(record))
        reclaim_parts(str(self.work), "different")
        self.assertTrue((root/"part-0000.o").exists())
        (root/"part-0000.o").unlink()  # previous interrupted cleanup
        reclaim_parts(str(self.work), "test")
        reclaim_parts(str(self.work), "test")
        self.assertEqual({p.name for p in root.iterdir()},
                         {"main.o", "main.json", "unit-0000.o", "unit-0000.json", "table.o", "part-9202.o"})

    def test_never_retry_forever_or_overwrite_receipt_when_disk_full(self):
        import build_storage
        self.assertTrue(self.run_build())
        player = self.work/"player"
        old = {p.name:p.read_bytes() for p in player.iterdir()}
        new = synthetic(True) + b"changed"
        self.native.link_player = lambda _: new
        for code, freed, expected in ((errno.ENOSPC, 0, 1), (errno.ENOSPC, 1024, 2), (errno.EIO, 1024, 1)):
            with patch.object(build_storage, "write_atomic", side_effect=OSError(code, "simulated")) as write, \
                    patch.object(build_storage, "reclaim_fighter_units", return_value=freed) as cleanup:
                with self.assertRaises(OSError) as err:
                    self.run_build(family=("changed", "f", "s"))
                self.assertEqual(err.exception.errno, code)
                self.assertEqual(write.call_count, expected)
                self.assertEqual(cleanup.call_count, int(code == errno.ENOSPC))
                self.assertEqual({p.name:p.read_bytes() for p in player.iterdir()}, old)

    def test_disk_retry_checks_entire_roster_and_retains_all_assembled_objects(self):
        from build_storage import reclaim_fighter_units, save_image
        import build_storage
        self.run_build()
        root = self.work/"fighters"/stock.STOCK_MODULES[0]
        obj = root / (stock.STOCK_MODULES[0] + ".o")
        rec = obj.with_suffix(".json")
        rec.write_text(json.dumps(dict(abi="f", object=target.file_digest(str(obj)), factory_offsets={},
                                       entry_offsets_sha256="test")))
        scratch = root/"unit-0001.o"
        scratch.write_bytes(b"transient")
        (root/"notes.o").write_bytes(b"keep")
        last = self.work/stock.object_name(stock.STOCK_MODULES[-1])
        native_write = build_storage.write_atomic
        calls = []
        def once(path, data):
            calls.append(path)
            if len(calls) == 1:
                raise OSError(errno.ENOSPC, "simulated")
            native_write(path, data)
        with patch.dict(sys.modules, {"build_identity":SimpleNamespace(FIGHTER_ABI="f")}):
            last.write_bytes(b"corrupt")
            self.assertFalse(reclaim_fighter_units(str(self.work)))
            self.assertTrue(scratch.exists())
            last.write_bytes(synthetic())
            game = str(self.work/"player/game.so")
            data = synthetic(True)[:-1] + b"!"
            with patch.object(build_storage, "write_atomic", side_effect=once):
                save_image(game, data, hashlib.sha256(data).hexdigest(), stock=str(self.work))
            self.assertEqual(calls, [game, game])
            self.assertEqual(Path(game).read_bytes(), data)
            self.assertFalse(scratch.exists())
            self.assertEqual(len(stock.link_inputs(str(self.work), "f")), 99)
            self.assertTrue(rec.exists())
            self.assertTrue((root/"notes.o").exists())

    def test_corrupt_or_incomplete_link_never_published(self):
        for data in (synthetic(), synthetic(True)[:-12], synthetic(True)[:185], b""):
            self.assertFalse(target.linked_player(data))
        invalid = bytearray(synthetic(True))
        struct.pack_into("<I", invalid, 68, 7)
        self.native.link_player = lambda _: bytes(invalid)
        with self.assertRaisesRegex(ValueError, "interface check"):
            self.run_build()
        self.assertFalse((self.work/"player/game.so").exists())
        self.assertFalse((self.work/"player/ssu-build.json").exists())


class CollectorTests(unittest.TestCase):
    def test_slow_first_fighter_does_not_hold_the_other_slots(self):
        import fighter_build as fb
        names = tuple("lua2cpp_" + str(i) for i in range(12))
        active, progress, waits = set(), [], []

        def enqueue(name, raw, base, imports):
            self.assertEqual(base, fb.NRO_BASE + names.index(name)*fb.NRO_SLOT)
            active.add(name)
            self.assertLessEqual(len(active), 5)
            return name

        def choose(tickets, wait):
            if len(tickets) == 1:
                if wait:
                    self.assertTrue(progress)
                    waits.append(tickets[0])
                    return 0
                return -1
            return 1

        def finish(ticket):
            active.remove(ticket)
            return ticket

        pool = SimpleNamespace(compiler_window=lambda: (15, True), submit_lift=enqueue,
                               next_lift=choose, finish_lift=finish, progress=progress.append)
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(fb, "read_fighter", lambda *args: b"test"), \
                patch.object(fb, "report", lambda msg: None):
            rows = list(fb._roster_inputs(names, names, None, {}, folder, {}, pool))
        self.assertEqual([row[0] for row in rows], [*names[1:], names[0]])
        self.assertEqual(waits, [names[0]])
        self.assertEqual(len(progress), 1)
        self.assertFalse(active)
        self.assertEqual({row[0]: row[-1] for row in rows}, {n: n for n in names})
        for name, base, *_ in rows:
            self.assertEqual(base, fb.NRO_BASE + names.index(name)*fb.NRO_SLOT)

    def test_current_scheduler_accepts_only_known_earlier_build_ids(self):
        from cache_compat import compatible, PREVIOUS, FIRST_PARALLEL
        for current, legacy in FIRST_PARALLEL.items():
            self.assertTrue(compatible(legacy, current))
            self.assertTrue(compatible(PREVIOUS[current], current))
            self.assertFalse(compatible(current, legacy))
            for other in FIRST_PARALLEL:
                if other != current:
                    self.assertFalse(compatible(legacy, other))
            self.assertFalse(compatible("unrelated", current))

    def test_player_script_is_a_positional_input(self):
        src = (PS5 / "launcher/build_io.c").read_text()
        self.assertIn('lld_mem_input("/br/player.ld", script,', src)
        self.assertIn('args[argc++] = "/br/player.ld";', src)
        self.assertNotIn('args[argc++] = "-T";', src)
        self.assertNotIn('--version-script=/br/', src)
        self.assertIn("ssu_eh_start = ADDR(.eh_frame)", src)
        self.assertIn("global: rt_game_tables; ssu_eh_start;", src)


