"""End-to-end update selection with generated public metadata and dummy modules."""
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import os
import struct
import sys
import tempfile
import unittest

PS5 = Path(__file__).resolve().parents[1] / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent)]
import archive_program
import launch_io
import launch_setup
from game_version import UPDATE_TITLE_VERSION
from patch_metadata import PATCH, TITLE

IDENT = "12" * 16
BOOT = {name: name.encode().ljust(513, b"-") for name in ("main", "sdk", "subsdk0")}


def partition(files):
    names, table, data = bytearray(), bytearray(), bytearray()
    for name, content in files:
        table += struct.pack("<QQII", len(data), len(content), len(names), 0)
        names += name.encode() + b"\0"
        data += content
    return struct.pack("<4sIII", b"PFS0", len(files), len(names), 0) + table + names + data


def container(kind, title, files):
    section = partition(files)
    header = bytearray(0xc00)
    header[0x200:0x204] = b"NCA3"
    header[0x205] = kind
    end = (len(header) + len(section) + 511) // 512
    struct.pack_into("<QQ", header, 0x208, end * 512, title)
    struct.pack_into("<II", header, 0x240, 6, end)
    header[0x402:0x405] = bytes((1, 2, 1))
    struct.pack_into("<QQ", header, 0x440, 0, len(section))
    return (header + section).ljust(end * 512, b"\0")


PROGRAM = container(0, TITLE, BOOT.items())


def binary_record(version=UPDATE_TITLE_VERSION, owner=TITLE, title=PATCH, kind=0x81,
                  program=IDENT, size=len(PROGRAM), content_type=1, count=1):
    record = bytearray(0x20 + 0x18 + 0x38)
    struct.pack_into("<QIBxHH", record, 0, title, version, kind, 0x18, count)
    struct.pack_into("<Q", record, 0x20, owner)
    record[0x58:0x68] = bytes.fromhex(program)
    record[0x68:0x6d] = size.to_bytes(5, "little")
    record[0x6e] = content_type
    return bytes(record)


def xml_record(version=UPDATE_TITLE_VERSION, ident=IDENT, owner=TITLE):
    return (f"<ContentMeta><Type>Patch</Type><Id>0x{PATCH:016x}</Id><OriginalId>0x{owner:016x}</OriginalId>"
            f"<Version>{version}</Version><Content><Type>Program</Type><Id>{ident}</Id>"
            "</Content></ContentMeta>").encode()


def fixture(xml=None, embedded=None, program="nca", container_id=PATCH):
    items = []
    if xml is not None:
        items.append(("record.CNMT.XML", xml))
    if embedded is not None:
        items.append(("record.cnmt.nca", container(1, container_id, [("Patch.CNMT", embedded)])))
    if program:
        items.append((IDENT + "." + program, PROGRAM))
    return partition(items)


def xml_update():
    return fixture(xml=xml_record())


class UpdateDetection(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        (self.root / "Game.XcI").write_bytes(bytes(256) + b"HEAD")
        self.update = self.root / "Whatever [13.0.5].nsp"

    def scan(self, data):
        self.update.write_bytes(data)
        return launch_setup.inspect_inputs(str(self.root), False)[:2]

    def assertFailure(self, data, reason):
        base, status = self.scan(data)
        self.assertEqual(status, launch_setup.UPDATE_HELP[reason][0])
        result, action = launch_setup.build_from_backup(base, status, str(self.root))
        self.assertEqual(result, "Game executable pending")
        self.assertEqual(action, launch_setup.UPDATE_HELP[reason][1])
        paths = list(launch_setup.backup_paths(str(self.root)))
        self.assertIsNone(launch_setup.selected_update(paths, str(self.root)))

    def test_embedded_only_reaches_the_same_boot_modules_as_xml(self):
        for data in [xml_update(), fixture(embedded=binary_record()),
                     fixture(xml=xml_record(3), embedded=binary_record()),
                     fixture(xml=b"<broken>", embedded=binary_record())]:
            with self.subTest(length=len(data)):
                self.assertEqual(self.scan(data)[1], launch_setup.VERIFIED)
                path, program = launch_setup.selected_update(list(launch_setup.backup_paths(str(self.root))),
                                                            str(self.root))
                with open(path, "rb") as stream:
                    archive = archive_program.UpdateExeFS(stream, program, {})
                    self.assertEqual({name: archive.read_module(name) for name in BOOT}, BOOT)

    def test_embedded_mount_for_normal_and_mod_overlay_readers(self):
        self.scan(fixture(embedded=binary_record()))
        seen = []
        def open_image(card, base, nca, backend):
            seen.append(nca.title_id)
            return nullcontext(SimpleNamespace())
        with patch("game_card.card_filesystem", return_value=(object(), None)), \
                patch("game_assets.open_updated_image", open_image), \
                patch("game_assets.resource_info", return_value={"size": 999}), \
                patch("launch_setup._scan_optional_dlc") as dlc, patch("addons.apply_base_roster"), \
                patch("service_mods.mount", side_effect=nullcontext), \
                patch("launch_setup._player_resources", side_effect=lambda mounted, *args: mounted):
            for enabled in (False, True):
                with launch_setup.player_filesystem(str(self.root), with_mods=enabled):
                    pass
            dlc.assert_called_once()
        self.assertEqual(seen, [TITLE, TITLE])

    def test_names_are_opaque_and_unicode_is_preserved(self):
        names = ["Not an update [v1.0] (1) # + & !.NsP", "刘備 – Édition 日本語 ™ 🟡.NSP",
                 "A\u0301.nsp", "MULTI.nsp.nsp", "space " * 32 + ".nsp", "a.nsp"]
        for name in names:
            with self.subTest(name=name):
                for data in (fixture(embedded=binary_record()), xml_update()):
                    target = self.root / name
                    target.write_bytes(data)
                    try:
                        self.assertEqual(launch_setup.inspect_inputs(str(self.root), False)[1],
                                         launch_setup.VERIFIED)
                        match = launch_setup.selected_update(list(launch_setup.backup_paths(str(self.root))),
                                                             str(self.root))
                        self.assertEqual(match[0], str(target))
                    finally:
                        target.unlink()

    @unittest.skipUnless(os.name == "posix", "raw byte names require a POSIX filesystem")
    def test_raw_byte_names_and_long_component(self):
        for name in (b"Special \xff \xe2\x80.nsp", b"A" * 251 + b".NSP"):
            target = self.root / os.fsdecode(name)
            target.write_bytes(fixture(embedded=binary_record()))
            try:
                self.assertEqual(launch_setup.inspect_inputs(str(self.root), False)[1], launch_setup.VERIFIED)
                selected = launch_setup.selected_update(list(launch_setup.backup_paths(str(self.root))), str(self.root))
                self.assertEqual(os.fsencode(os.path.basename(selected[0])), name)
            finally:
                target.unlink()

    def test_filename_cannot_override_version_or_title(self):
        for record, why in ((binary_record(version=1), "old"), (binary_record(version=0xffffffff), "new"),
                            (binary_record(title=TITLE), "different title"),
                            (binary_record(owner=PATCH), "different title"), (binary_record(kind=0x82), "addon"),
                            (binary_record(size=9), "metadata invalid"),
                            (binary_record(content_type=3), "program missing"),
                            (binary_record(program="11"*16), "program missing"),
                            (binary_record(count=3), "metadata invalid"),
                            (binary_record()[:-1], "metadata invalid")):
            with self.subTest(reason=why):
                self.assertFailure(fixture(embedded=record), why)
        self.assertFailure(fixture(xml=xml_record(1)), "old")
        self.assertFailure(fixture(xml=xml_record(owner=PATCH)), "different title")
        self.assertFailure(fixture(xml=xml_record(), program=None), "program missing")
        self.assertFailure(fixture(embedded=binary_record(), program="ncz"), "compressed")
        self.assertFailure(fixture(), "metadata missing")
        self.assertFailure(fixture(xml=b"<oops>"), "metadata invalid")
        self.assertFailure(xml_update()[:-1], "metadata invalid")
        self.assertFailure(b"PK\x03\x04", "header")
        self.assertFailure(fixture(embedded=binary_record(), container_id=PATCH + 0x2000), "different title")

    def test_one_update_among_dlc_and_unreadable_files(self):
        (self.root / "a.nsp").write_bytes(b"broken")
        (self.root / "z.nsz").write_bytes(fixture(embedded=binary_record(kind=0x82), container_id=TITLE + 0x1001))
        self.assertEqual(self.scan(fixture(embedded=binary_record()))[1], launch_setup.VERIFIED)
        (self.root / "other.NSP").write_bytes(fixture(embedded=binary_record()))
        self.assertFailure(fixture(embedded=binary_record()), "ambiguous")

    def test_preserve_prior_xml_choice_for_equivalent_embedded_copy(self):
        self.update.write_bytes(xml_update())
        second = self.root / "copy.NSP"
        second.write_bytes(fixture(embedded=binary_record()))
        for paths in ([self.update, second], [second, self.update]):
            choice = launch_setup.selected_update(list(map(str, paths)), str(self.root))
            self.assertEqual(choice[0], str(self.update))
        second.write_bytes(xml_update())
        self.assertFailure(xml_update(), "ambiguous")
        other = fixture(embedded=binary_record()).replace(IDENT.encode(), b"43" * 16)
        second.write_bytes(other.replace(bytes.fromhex(IDENT), b"C" * 16))
        self.assertFailure(xml_update(), "ambiguous")

    def test_unreadable_dlc_cannot_hide_valid_update_record(self):
        broken = ("bad.cnmt.nca", bytes(0x100))
        meta = ("patch.cnmt.nca", container(1, PATCH, [("update.cnmt", binary_record())]))
        for entries in ([broken, meta], [meta, broken]):
            data = partition(entries + [(IDENT + ".nca", PROGRAM)])
            self.assertEqual(self.scan(data)[1], launch_setup.VERIFIED)
            self.assertEqual(launch_setup.selected_update([str(self.update)], str(self.root))[1][0], IDENT + ".nca")

    def test_version_and_unreadable_metadata_diagnostics(self):
        for err in [OSError("read error"), ValueError("invalid input")]:
            with patch("archive_program.personal_keys", side_effect=err):
                self.assertFailure(fixture(embedded=binary_record()), "keys")
                self.assertFailure(fixture(xml=xml_record(1), embedded=binary_record()), "old")
        with patch("nca.Nca", return_value=SimpleNamespace(title_id=PATCH, plaintext=False)), \
                patch("archive_program.embedded_records", side_effect=ValueError("Invalid content metadata directory")):
            self.assertFailure(fixture(embedded=binary_record()), "keys")

    def test_versioned_names_from_reddit_with_both_package_layouts(self):
        # Model both directory layouts with sparse files. Neither size nor
        # the public title/version label can substitute for the metadata.
        (self.root / "Game.XcI").rename(self.root / "Super Smash Bros Ultimate [01006A800016E000][v0].xci")
        path = self.root / "Super Smash Bros Ultimate [01006A800016E800][v2031616] (3.66 GB).nsp"
        self.check_update_layouts(path)

    def test_issue_8_exact_filenames_and_sizes(self):
        card = self.root / "Super Smash Bros Ultimate [01006A800016E000][v0] (13.63 GB).xci"
        (self.root / "Game.XcI").rename(card)
        with card.open("r+b") as stream:
            stream.truncate(14638770688)
        self.assertEqual(card.stat().st_size, 14638770688)
        self.check_update_layouts(self.root / "Smash Ultimate Update 13.0.5.nsp")

    def check_update_layouts(self, path):
        record = container(1, PATCH, [("patch.cnmt", binary_record())])
        contents = [("a"*32 + ".cnmt.nca", record.ljust(11264, b"\0")), (IDENT + ".nca", PROGRAM),
                    ("b"*32 + ".nca", b""), ("c"*32 + ".nca", b""),
                    ("d"*32 + ".tik", b""), ("e"*32 + ".cert", b"")]
        for xml, expected, source in [(True, 3931902540, "xml"), (False, 3931900816, "embedded")]:
            files = contents.copy()
            if xml:
                files.append(("f"*32 + ".cnmt.xml", xml_record().ljust(1660)))
            files.append(("0"*32 + ".nca", b""))
            raw = bytearray(partition(files))
            n, strings = struct.unpack_from("<II", raw, 4)
            end = 16 + n * 24 + strings
            pad = -end % 16
            raw[end:end] = bytes(pad)
            struct.pack_into("<I", raw, 8, strings + pad)
            filler = 3931900352 - 11264 - len(PROGRAM)
            struct.pack_into("<Q", raw, 16 + (n - 1) * 24 + 8, filler)
            with open(path, "wb") as stream:
                stream.write(raw)
                stream.truncate(len(raw) + filler)
            self.assertEqual(path.stat().st_size, expected)
            with open(path, "rb") as stream:
                self.assertEqual(archive_program.inspect_package(stream, dict)[0], source)
            self.assertEqual(launch_setup.inspect_inputs(str(self.root), False)[:2],
                             ("Game card image located", launch_setup.VERIFIED))
            with open(path, "r+b") as stream:
                stream.write(b"XXXX")
            self.assertEqual(launch_setup.inspect_inputs(str(self.root), False)[1],
                             launch_setup.UPDATE_HELP["header"][0])

    def test_xml_path_never_requires_metadata_keys(self):
        with patch("archive_program.personal_keys", side_effect=AssertionError("unexpected key lookup")):
            self.assertEqual(self.scan(fixture(xml=xml_record(), embedded=binary_record()))[1],
                             launch_setup.VERIFIED)

    def test_unknown_or_unreadable_metadata_cannot_exit_or_leak(self):
        for error in (SystemExit("needs owner's prod.keys"), ValueError("private path"),
                      NotImplementedError("unsupported"), IndexError("missing")):
            with patch("nca.Nca", side_effect=error):
                self.assertFailure(fixture(embedded=binary_record()),
                                   "keys" if isinstance(error, SystemExit) else "metadata invalid")
                (self.root / "second.nsp").write_bytes(xml_update())
                self.assertEqual(launch_setup.inspect_inputs(str(self.root), False)[1], launch_setup.VERIFIED)
                (self.root / "second.nsp").unlink()

    def test_filtered_diagnostics_distinguish_reason_without_filenames(self):
        for outcome in [*launch_setup.UPDATE_HELP, "verified xml", "verified embedded"]:
            tag = "Update check: " + outcome
            self.assertEqual(launch_io.diagnostic(tag), tag)
            self.assertIsNone(launch_io.diagnostic(tag + " /private/secret"))
        for data, reason in [(b"invalid", "header"), (fixture(), "metadata missing"),
                             (fixture(xml=xml_record(0)), "old"), (xml_update(), "verified xml"),
                             (fixture(embedded=binary_record()), "verified embedded")]:
            logs = []
            files = {"/app0/\udce2\udc80\udc93.nsp": data, "/app0/顔.XCI": bytes(256) + b"HEAD"}
            def size(path):
                if path not in files:
                    raise FileNotFoundError(path)
                return len(files[path])
            native = SimpleNamespace(log=logs.append, size=size,
                                     read=lambda p, off, n: files[p][off:off+n])
            with patch.object(launch_io, "native", native), \
                    patch.object(launch_setup, "backup_paths", return_value=list(files)):
                launch_setup.inspect_inputs("/app0", False)
            self.assertIn("Update check: " + reason, logs)
            self.assertEqual(any("Read .nsp metadata" in s for s in logs), reason.startswith("verified"))
            self.assertNotIn("/app0", "\n".join(logs))
            "\n".join(logs).encode("ascii")

    def test_incomplete_transfers_and_extra_extensions_are_ignored(self):
        for suffix in (".part", ".zip", ".7z", ".txt", ".bak"):
            (self.root / ("Update.nsp" + suffix)).write_bytes(xml_update())
        self.assertEqual(launch_setup.inspect_inputs(str(self.root), False)[1], launch_setup.UPDATE_HELP["missing"][0])

    def test_binary_records_with_duplicate_programs_are_rejected(self):
        record = bytearray(binary_record(count=2))
        record.extend(record[-0x38:])
        self.assertFailure(fixture(embedded=bytes(record)), "metadata invalid")
        with self.assertRaises(ValueError):
            archive_program.update_program(BytesIO(xml_update()[:-2]))
