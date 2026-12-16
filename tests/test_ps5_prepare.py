"""PS5 backup import and update checks using original test data."""
import contextlib
import hashlib
import io
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock
import warnings
import zipfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
import arc
import gamefiles
import test_arc_table as fixture
import update
from ps5.backup_archives import expand_archives, seven_zip
from ps5.game_revision import PENDING_VERIFICATION, require_verified_data
from test_ps5_revisions import BUILD_TARGET, nso
from build_main import main_inputs


class ArchiveInputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.dump = self.folder / "dump"
        self.cache = self.dump / "ps5-archives"

    def test_nested_archives_cache_only_packages_and_retries_reuse_them(self):
        loose = self.folder / "update.nsp"
        loose.write_bytes(b"update")
        sub = self.folder / "backup" / "dlc"
        sub.mkdir(parents=True)
        with zipfile.ZipFile(sub / "two.zip", "w") as z:
            z.writestr("one.nsp", b"one")
            z.writestr("../outside.nsp", b"two")
            z.writestr("picture.png", b"art")
        self.dump.mkdir()
        with zipfile.ZipFile(self.dump / "old.zip", "w") as z:
            z.writestr("old.nsp", b"unused")
        expanded = expand_archives(self.folder, self.cache, exclude_dir=self.dump)
        self.assertEqual([p.read_bytes() for p in expanded], [b"one", b"two"])
        self.assertTrue(all(p.is_relative_to(self.cache) for p in expanded))
        times = [p.stat().st_mtime_ns for p in expanded]
        self.assertEqual(expand_archives(self.folder, self.cache, self.dump), expanded)
        self.assertEqual([p.stat().st_mtime_ns for p in expanded], times)
        _, packages = gamefiles.list_ncas(self.folder, depth=None, extra_files=expanded, exclude_dir=self.dump)
        self.assertCountEqual([Path(p) for p, name in packages], [loose, *expanded])

    def test_duplicate_member_or_truncated_archive_stops_import(self):
        archive = self.folder / "copy.zip"
        with warnings.catch_warnings(), zipfile.ZipFile(archive, "w") as z:
            warnings.simplefilter("ignore", UserWarning)
            z.writestr("same.nsp", b"one")
            z.writestr("same.nsp", b"two")
        with self.assertRaisesRegex(ValueError, "Repeated package member"):
            expand_archives(self.folder, self.cache)
        archive.write_bytes(archive.read_bytes()[:-18])
        with self.assertRaises(zipfile.BadZipFile):
            expand_archives(self.folder, self.cache)

    def test_archived_loose_nca_keeps_its_content_id(self):
        name = "0123456789abcdef" * 2 + ".cnmt.nca"
        with zipfile.ZipFile(self.folder / "content.zip", "w") as z:
            z.writestr("nested/" + name, b"metadata fixture")
        paths = expand_archives(self.folder, self.cache)
        self.assertEqual([p.name for p in paths], [name])

    @unittest.skipUnless(seven_zip(), "7-Zip required")
    def test_archived_game_card(self):
        exe = seven_zip()
        with tempfile.TemporaryDirectory() as src:
            (Path(src) / "game.xci").write_bytes(b"game card fixture")
            subprocess.run([exe, "a", str(self.folder / "backup.7z"), "game.xci"], cwd=src,
                           check=True, stdout=subprocess.DEVNULL)
        files = expand_archives(self.folder, self.cache)
        self.assertEqual([(p.suffix, p.read_bytes()) for p in files], [(".xci", b"game card fixture")])


def game_image(version):
    fighter = fixture.compress(fixture.MODULE)
    table = fixture.table_v3(fixture.NRO, len(fighter), len(fixture.MODULE), 3, version)
    data = fixture.compress(table)
    header = struct.pack("<4I", 0x10, len(table), len(data), len(data) + 0x10)
    image = fixture.romfs(fixture.flat(fixture.pieces(header, data, file_data=0x2000, files=fighter)))
    return image, len(image) - len(fighter)


class UpgradePreparation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = self.root / "game"
        self.dump = self.root / "dump"
        self.modules = self.dump / "modules"
        self.game.mkdir()
        self.modules.mkdir(parents=True)
        # Scale the two file-size thresholds to the fixture, keeping the release's real layout.
        for name, value in (("V1_FILE_DATA", 0x2000), ("V3_TABLE_SIZE", 512)):
            p = mock.patch.object(arc, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.old, _ = game_image(0x0D0004)
        self.new, split = game_image(0x0D0005)
        (self.game / "romfs.bin").write_bytes(self.old)
        # Stand in for a parsed package. The patch carries the new table. Its fighter comes
        # from the old backup. The production updater finds the extent and checks every hash.
        self.patch = update.Patch.__new__(update.Patch)
        self.patch.l6, self.patch.l6size, self.patch.block = 0, len(self.new), 256
        self.patch.ind = [(0, 0, 1), (split, split, 0)]
        self.patch.iv, self.patch.vend = [0, split], len(self.new)
        self.patch.blocks = (len(self.new) + 255) // 256
        self.patch.hashes = b"".join(hashlib.sha256(self.new[i:i+256].ljust(256, b"\0")).digest()
                                     for i in range(0, len(self.new), 256))
        patch_data = self.new[:split]
        self.patch.storage = lambda offset, size: patch_data[offset:offset + size]
        self.patch.exefs = self.program_partition()
        self.record = dict(romfs="patch", kind="update", name="program.nca", container="update.nsp",
                           version=BUILD_TARGET.title_version, display_version=BUILD_TARGET.version)
        self.ns = runpy.run_path(str(HERE.parent / "tools/build_game.py"))["build"].__globals__
        self.ns.update(DUMP=str(self.dump), MODULES=str(self.modules), log=lambda msg="": None, run=self.tool)

    @staticmethod
    def program_partition():
        data = nso(BUILD_TARGET)
        name = b"main\0"
        pfs = (struct.pack("<4sIII", b"PFS0", 1, len(name), 0)
               + struct.pack("<QQII", 0, len(data), 0, 0) + name + data)
        return types.SimpleNamespace(read=lambda offset, size: pfs[offset:offset + size])

    def tool(self, args, failure):
        self.assertIn("--require-verified", args)
        self.assertEqual(args[2], "apply")
        cfg = args[args.index("--base") + 1]
        self.assertEqual(arc.game_data_version(cfg), 0x0D0004)
        with mock.patch.object(update, "open_patch", return_value=self.patch), contextlib.redirect_stdout(io.StringIO()):
            update.apply(types.SimpleNamespace(nsp="fixture", inner="program.nca", keys=None,
                                               base=cfg, dump=str(self.dump), require_verified=True))

    def prepare(self):
        self.ns["write_romfs_cfg"](str(self.game), None, lambda: ("update.nsp", 0, self.record, {}), ps5=True)

    def test_updated_executable_and_every_game_data_block(self):
        self.prepare()
        cfg = str(self.modules / "romfs.cfg")
        self.ns["check_game_data"](cfg, str(self.game))
        self.assertEqual((self.dump / "exefs/main").read_bytes(), nso(BUILD_TARGET))
        with contextlib.closing(update.RomfsImage(cfg)) as image:
            self.assertEqual(image.read(0, len(self.new)), self.new)
            self.assertIn(0, [entry[1] for entry in image.entries])
            base = arc.data_arc_offset(image)
            archive = arc.Arc(lambda offset, size: image.read(base + offset, size))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(arc.extract_nros(archive, str(self.dump / "nro")), 1)
            self.assertEqual((self.dump / "nro" / Path(fixture.NRO).name).read_bytes(), fixture.MODULE)
        self.assertEqual((self.game / "romfs.bin").read_bytes(), self.old)
        require_verified_data(self.modules)

    def test_unverified_output_cannot_be_consumed_and_can_be_retried(self):
        hashes = self.patch.hashes
        self.patch.hashes = bytes(32) + hashes[32:]
        with self.assertRaisesRegex(SystemExit, "failed verification"):
            self.prepare()
        with self.assertRaisesRegex(ValueError, "verification"):
            require_verified_data(self.modules)
        self.assertTrue((self.modules / "romfs.unverified.txt").is_file())
        self.patch.hashes = hashes
        self.prepare()
        require_verified_data(self.modules)
        self.assertFalse((self.modules / PENDING_VERIFICATION).exists())

    def test_old_data_needs_the_new_patch(self):
        self.record["version"] = 1966080
        self.record["display_version"] = "13.0.4"
        with self.assertRaisesRegex(self.ns["Failed"], "needs the 13.0.5 update"):
            self.prepare()
        self.assertFalse((self.modules / "romfs.cfg").exists())

    def test_old_data_with_a_new_executable_is_refused_at_compile_time(self):
        exefs = self.dump / "exefs"
        exefs.mkdir()
        (exefs / "main").write_bytes(nso(BUILD_TARGET))
        (self.modules / "romfs.cfg").write_text(f"{self.game / 'romfs.bin'}\n0\n")
        with self.assertRaisesRegex(ValueError, "game data is 13.0.4"):
            main_inputs(self.root)

    def test_current_romfs_is_used_directly(self):
        (self.game / "romfs.bin").write_bytes(self.new)
        self.ns["write_romfs_cfg"](str(self.game), None, lambda: self.fail("requested a patch"), ps5=True)
        cfg = self.modules / "romfs.cfg"
        self.assertEqual(Path(cfg.read_text().splitlines()[0]), self.game / "romfs.bin")
        self.ns["check_game_data"](str(cfg), str(self.game))


if __name__ == "__main__":
    unittest.main()
