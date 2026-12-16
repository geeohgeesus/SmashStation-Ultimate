"""PS5 revision detection and build selection, using metadata-only fixtures."""
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/ps5"))
from build_main import main_inputs
from game_revision import (BUILD_TARGET, OLDER_BASE, PENDING_VERIFICATION, REVISIONS,
                           select_revision, staged_updates, target_update)


def nso(revision):
    header = bytearray(0x100)
    header[:4] = b"NSO0"
    header[0x40:0x60] = bytes.fromhex(revision.main_id).ljust(32, b"\0")
    struct.pack_into("<I", header, 0x0c, 1)
    struct.pack_into("<III", header, 0x10, 0x100, 0, revision.text_bytes)
    struct.pack_into("<I", header, 0x60, 4)
    return header + b"test"


def package(version, parent="01006a800016e000", kind="Patch"):
    xml = (f"<ContentMeta><Type>{kind}</Type><Id>0x01006a800016e800</Id><Version>{version}</Version>"
           f"<OriginalId>0x{parent}</OriginalId></ContentMeta>").encode()
    name = b"info.cnmt.xml\0"
    return (struct.pack("<4sIII", b"PFS0", 1, len(name), 0) +
            struct.pack("<QQII", 0, len(xml), 0, 0) + name + xml)


def descriptor(revision):
    return ('const RtModule rt_module_main = {\n'
            f'    "main", 0x7100000000ull, 0x6000000ull, 0x{revision.text_bytes:X}ull, 0x0ull,\n'
            f'    funcs, 1, exports, 0, imports, import_weak, 0, relocs, 0, "{revision.main_id}",\n}};\n')


class RevisionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.main = self.root / "dump/exefs/main"
        self.main.parent.mkdir(parents=True)
        self.update = self.root / "renamed.nsp"
        self.generated = self.root / "build/main/g_module.c"
        self.generated.parent.mkdir(parents=True)

    def test_either_revision_alone(self):
        for rev in REVISIONS:
            with self.subTest(rev=rev.version):
                self.main.write_bytes(nso(rev))
                self.update.write_bytes(package(rev.title_version))
                self.generated.write_text(descriptor(rev))
                self.assertEqual(select_revision(main=self.main), rev)
                self.assertEqual(select_revision(update=self.update), rev)
                if rev == BUILD_TARGET:
                    self.assertEqual(main_inputs(self.root, self.update),
                                     (self.generated.parent, self.root / "build-ps5" / rev.version / "main.o"))
                else:
                    with self.assertRaisesRegex(ValueError, "Apply the 13.0.5 update"):
                        main_inputs(self.root, self.update)

    def test_mixed_update_or_generated_code(self):
        for first, second in (REVISIONS, REVISIONS[::-1]):
            self.main.write_bytes(nso(first))
            self.update.write_bytes(package(second.title_version))
            with self.assertRaisesRegex(ValueError, "Mixed revisions"):
                select_revision(self.main, self.update)
            self.generated.write_text(descriptor(second))
            with self.assertRaisesRegex(ValueError, "generated main|Apply the 13.0.5 update"):
                main_inputs(self.root)

    def test_partial_and_unverified_data_stop_even_a_matching_compiler_input(self):
        self.main.write_bytes(nso(BUILD_TARGET))
        self.generated.write_text(descriptor(BUILD_TARGET))
        modules = self.root / "dump/modules"
        modules.mkdir()
        for name in (PENDING_VERIFICATION, "romfs.unverified.txt"):
            marker = modules / name
            marker.touch()
            with self.assertRaisesRegex(ValueError, "verif"):
                main_inputs(self.root)
            marker.unlink()

    def test_zipped_update_alongside_dlc(self):
        archive = self.root / "update.zip"
        for rev in REVISIONS:
            for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                with self.subTest(rev=rev.version, compression=compression):
                    with zipfile.ZipFile(archive, "w", compression) as z:
                        z.writestr("notes.txt", "test fixture")
                        z.writestr("extras/fighter.nsp", package(0, kind="AddOnContent"))
                        z.writestr("game/renamed.NSP", package(rev.title_version))
                    self.main.write_bytes(nso(rev))
                    self.generated.write_text(descriptor(rev))
                    self.assertEqual(select_revision(update=archive), rev)
                    if rev == BUILD_TARGET:
                        self.assertEqual(main_inputs(self.root, archive)[1].parent.name, rev.version)
                    else:
                        with self.assertRaisesRegex(ValueError, "Apply the 13.0.5 update"):
                            main_inputs(self.root, archive)

    def test_older_backup_folder_and_new_update(self):
        old_folder = self.root / "older backup"
        old_folder.mkdir()
        old_patch = old_folder / "misnamed-13.0.5.nsp"
        old_patch.write_bytes(package(OLDER_BASE.title_version))
        (old_folder / "fighter.nsp").write_bytes(package(0, kind="AddOnContent"))
        with self.assertRaisesRegex(ValueError, "No readable Smash 13.0.5"):
            target_update(self.root)
        archive = self.root / "new copy.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Update/renamed.nsp", package(BUILD_TARGET.title_version))
        self.assertEqual(target_update(self.root), archive)
        found, problems = staged_updates(self.root)
        self.assertEqual(dict(found), {archive: BUILD_TARGET, old_patch: OLDER_BASE})
        self.assertEqual(problems, [])
        self.main.write_bytes(nso(OLDER_BASE))
        with self.assertRaisesRegex(ValueError, "Apply the update"):
            main_inputs(self.root, self.root)
        self.main.write_bytes(nso(BUILD_TARGET))
        self.generated.write_text(descriptor(OLDER_BASE))
        with self.assertRaisesRegex(ValueError, "generated main"):
            main_inputs(self.root, self.root)
        self.generated.write_text(descriptor(BUILD_TARGET))
        self.assertEqual(main_inputs(self.root, self.root)[1].parent.name, "13.0.5")
        self.update.write_bytes(package(BUILD_TARGET.title_version))
        with self.assertRaisesRegex(ValueError, "Multiple 13.0.5 updates"):
            target_update(self.root)

    def test_metadata_arrives_before_a_truncated_program(self):
        xml = package(BUILD_TARGET.title_version).split(b"<ContentMeta>", 1)[1]
        xml = b"<ContentMeta>" + xml
        names = b"info.cnmt.xml\0program.nca\0"
        entries = struct.pack("<QQII", 0, len(xml), 0, 0) + struct.pack("<QQII", len(xml), 4096, 14, 0)
        self.update.write_bytes(struct.pack("<4sIII", b"PFS0", 2, len(names), 0) + entries + names + xml)
        found, problems = staged_updates(self.root)
        self.assertEqual(found, [])
        self.assertIn("incomplete", problems[0][1])

    def test_zip_refuses_mixed_or_unfinished_input(self):
        archive = self.root / "update.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for rev in REVISIONS:
                z.writestr(f"{rev.version}.nsp", package(rev.title_version))
        with self.assertRaisesRegex(ValueError, "conflicting"):
            select_revision(update=archive)
        archive.write_bytes(archive.read_bytes()[:-25])
        with self.assertRaisesRegex(ValueError, "Cannot read the update ZIP"):
            select_revision(update=archive)

    @unittest.skipUnless(os.environ.get("OPENSMASH_PS5_KIT"), "requires a PS5 cross-compiler kit")
    def test_only_the_updated_game_can_reach_the_ps5_compiler(self):
        import test_arc_table as arc_fixture
        repo = Path(__file__).resolve().parents[1]
        boot = runpy.run_path(str(repo / "tools/mac/boottest/boottest.py"))
        boot["make_tree"](str(self.root))
        # The boot fixture normally writes an empty placeholder for the data. Give the PS5
        # compiler the same versioned RomFS table it checks in a prepared game tree.
        parts = arc_fixture.readable_arc()
        del parts[arc_fixture.FILE_DATA]
        image = self.root / "dump/romfs.bin"
        image.write_bytes(arc_fixture.romfs(arc_fixture.flat(parts)))
        (self.root / "dump/modules/romfs.cfg").write_text(f"{image}\n0\n")
        template = self.generated.read_text()
        for rev in REVISIONS:
            self.main.write_bytes(nso(rev))
            self.update.write_bytes(package(rev.title_version))
            # Keep the boot test's own code and tables, changing only its synthetic descriptor.
            source = template.replace(REVISIONS[1].main_id, rev.main_id)
            source = source.replace("0x20000ull, 0x8000ull,", f"0x6000000ull, 0x{rev.text_bytes:X}ull,")
            self.generated.write_text(source)
            update = self.update
            if rev.version == "13.0.5":
                update = self.root / "new update.zip"
                with zipfile.ZipFile(update, "w", zipfile.ZIP_DEFLATED) as z:
                    z.write(self.update, "Update/game.nsp")
            proc = subprocess.run([sys.executable, str(repo / "tools/ps5/build_main.py"), str(self.root),
                                   "--update", str(update), "--kit", os.environ["OPENSMASH_PS5_KIT"]],
                                  capture_output=True, text=True)
            obj = self.root / "build-ps5" / rev.version / "main.o"
            if rev == OLDER_BASE:
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("Apply the 13.0.5 update", proc.stderr)
                self.assertFalse(obj.exists())
            else:
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(obj.read_bytes()[:4], b"\x7fELF")

    def test_checks_full_id_and_code_size(self):
        for index in (0x5f, 0x18):
            data = nso(REVISIONS[0])
            data[index] ^= 1
            self.main.write_bytes(data)
            with self.assertRaises(ValueError):
                select_revision(main=self.main)
        self.main.write_bytes(nso(REVISIONS[0])[:-1])
        with self.assertRaisesRegex(ValueError, "incomplete segment"):
            select_revision(main=self.main)

    def test_wrong_title_dlc_and_truncated_package(self):
        for data in (package(1966080, parent="0100000000000000"),
                     package(1966080, kind="AddOnContent"), package(123),
                     package(1966080)[:-1], b"PFS0"):
            self.update.write_bytes(data)
            with self.assertRaises(ValueError):
                select_revision(update=self.update)


if __name__ == "__main__":
    unittest.main()
