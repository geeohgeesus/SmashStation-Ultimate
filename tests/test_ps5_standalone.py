"""The standalone cache must be reproducible without a previous player or game files."""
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

    def run_build(self, missing=None):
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

        ids = SimpleNamespace(COMPILER_ABI="c", FIGHTER_ABI="f", CONSOLE_ABI="s")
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

    def test_no_link_or_receipt_for_missing_fighter(self):
        with self.assertRaisesRegex(ValueError, "Incomplete roster"):
            self.run_build(stock.STOCK_MODULES[4])
        self.assertEqual([], self.links)
        self.assertFalse((self.work/"player/ssu-build.json").exists())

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


