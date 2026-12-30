"""A synthetic game card exercises the PS5 base reader without any game assets."""
from io import BytesIO
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

PS5 = Path(__file__).resolve().parents[1] / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent)]
from game_card import base_filesystem, card_partition
from game_assets import UpdatedFilesystem, resource_block_cache
from patch_metadata import TITLE
from romfs_patch import bucket_tree


def partition(name, payload):
    strings = name.encode() + b"\0"
    entry = struct.pack("<QQI", 0, len(payload), 0).ljust(64, b"\0")
    return struct.pack("<4sIII", b"HFS0", 1, len(strings), 0) + entry + strings + payload


def sample(title=TITLE, data_offset=0x100):
    program = bytearray(0x1000)
    program[0x200:0x204] = b"NCA3"
    struct.pack_into("<QQ", program, 0x208, len(program), title)
    struct.pack_into("<II", program, 0x240, 6, 8)
    program[0x403:0x405] = bytes((3, 1))
    struct.pack_into("<QQ", program, 0x400 + 0x18 + 5 * 0x18, 0, 0x400)
    struct.pack_into("<10Q", program, 0xc00, 80, 80, 4, 84, 24, 108, 4, 112, 32, data_offset)
    card = bytearray(0x200)
    card[0x100:0x104] = b"HEAD"
    struct.pack_into("<Q", card, 0x130, len(card))
    stream = BytesIO(card + partition("secure", partition("base.nca", program)))
    stream.name = "test.xci"
    return stream


class GameCardTests(unittest.TestCase):
    def motion_reader(self, directory, read, unpack):
        import game_assets
        from types import SimpleNamespace
        from arc_index import hash40
        mapping = {hash40("fighter/fox/motion/body/%s/motion_list.bin" % slot): where
                   for slot, where in directory.items()}
        with patch.object(game_assets, "_resource_index",
                          return_value=(SimpleNamespace(locate_hash=mapping.get), None)):
            return game_assets.stock_motion_reader(SimpleNamespace(read=read), {"offset": 63, "size": 1024},
                                                   SimpleNamespace(zstd_table=unpack))

    def test_stock_motion_shared_compressed_and_uncompressed(self):
        from concurrent.futures import ThreadPoolExecutor
        from arc_index import hash40
        from unittest.mock import Mock
        raw = struct.pack("<3Q2QHBBI", hash40("motion"), 4, 1, 2, 1, 0, 3, 1, 4) + bytes(16)
        where = (10, 17, len(raw), True)
        read = Mock(side_effect=[bytes(17), raw])
        unpack = Mock(return_value=raw)
        get = self.motion_reader({"c00": where, "c07": where,
                                  "c01": (92, len(raw), len(raw), False)}, read, unpack)
        read.assert_not_called()
        path = "fighter/fox/motion/body/c%02d/motion_list.bin"
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(get, [path % i for i in (0, 7)] * 20))
        self.assertTrue(all(row is raw for row in rows))
        read.assert_called_once_with(73, 17)
        self.assertIs(get(path % 1), raw)
        unpack.assert_called_once_with(bytes(17), len(raw))

    def test_stock_motion_bounds_and_missing_costume(self):
        from unittest.mock import Mock
        read = Mock(side_effect=AssertionError("unexpected game read"))
        invalid = dict(c00=(0, 24, 24, False), c01=(0, 11, 24, False),
                       c02=(1020, 8, 28, True), c03=(0, 15, 262145, True),
                       c04=(-1, 24, 24, False), c80=(0, 24, 24, False))
        get = self.motion_reader(invalid, read, None)
        for slot in ("c01", "c02", "c03", "c04", "c07", "c80", "c120", "../c00", "c00/.."):
            self.assertIsNone(get("fighter/fox/motion/body/%s/motion_list.bin" % slot))
        read.assert_not_called()

    def test_stock_motion_bad_reads_are_never_cached(self):
        from unittest.mock import Mock
        from arc_index import hash40
        raw = struct.pack("<3Q2QHBBI", hash40("motion"), 7, 1, 9, 5, 0, 0, 0, 0)
        read = Mock(side_effect=[b"short", bytes(48), raw[:-4] + bytes([4, 0, 0, 0]), raw])
        get = self.motion_reader({"c00": (0, 48, 48, False)}, read, None)
        path = "fighter/fox/motion/body/c00/motion_list.bin"
        for _ in range(3):
            self.assertIsNone(get(path))
        self.assertEqual(get(path), raw)
        self.assertEqual(get(path), raw)
        self.assertEqual(read.call_count, 4)

    def mounted_lists(self, records, *, menu=True, menu_error=False):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from arc_index import hash40
        import game_assets
        import launch_setup
        import service_mods
        table = {hash40(f"fighter/{fighter}/motion/body/c{slot:02d}/motion_list.bin"): entry
                 for (fighter, slot), entry in records.items()}
        paths = b"".join(struct.pack("<4Q", key | 1 << 40, 0, 0, hash40("motion_list.bin")) for key in table)
        index = SimpleNamespace(version=game_assets.DATA_ARC_VERSION, locate_hash=table.get, t=paths,
                                tab={"paths": (0, 32, len(table))})
        # The modded directory and files extend well past the stock size.
        mounted = SimpleNamespace(needs_motion_lists=True, size=8192, read=Mock())
        base = SimpleNamespace(read=Mock(side_effect=AssertionError("stock bytes requested")))
        backend = SimpleNamespace(zstd_table=Mock())
        menu_layer = SimpleNamespace(image=mounted)
        with patch.object(service_mods, "player_directory", return_value=(1024, 4096, index)) as opened, \
                patch.object(service_mods, "gamebanana_menu", return_value=menu_layer,
                             side_effect=ValueError() if menu_error else None) as label, \
                patch.object(game_assets, "NRO_NAMES", ["mario", "fox"]):
            selected = launch_setup._player_resources(mounted, base, {"offset": 32, "size": 512}, backend, menu)
        opened.assert_called_once_with(mounted)
        self.assertEqual(label.call_count, int(menu))
        self.assertIs(selected, menu_layer if menu and not menu_error else mounted)
        base.read.assert_not_called()
        return selected.stock_motion, mounted.read, backend.zstd_table

    def test_conker_c38_uses_its_mounted_c32_share_before_source_is_opened(self):
        from arc_index import hash40
        raw = struct.pack("<3Q2QHBBI", hash40("motion"), 7, 1, 9, 5, 0, 0, 0, 0)
        records = {("mario", slot): (3072, 20, 48, True) for slot in range(32, 40)}
        records["mario", 0] = (64, 48, 48, False)
        key = "fighter/mario/motion/body/c%02d/motion_list.bin"
        for menu, broken in [(True, False), (False, False), (True, True)]:
            get, read, unpack = self.mounted_lists(records, menu=menu, menu_error=broken)
            read.return_value = b"A" * 20
            unpack.return_value = raw
            with patch("game_assets.report") as note:
                for slot in (38, 38, 32, 33, 34, 35, 36, 37, 39):
                    self.assertIs(get(key % slot), raw)
                self.assertIsNone(get(key % 40))
                self.assertIsNone(get("fighter/fox/motion/body/c38/motion_list.bin"))
                self.assertEqual(sum(c.args[0] == "Archive motion mario c38 ready bytes=48"
                                     for c in note.call_args_list), 1)
            read.assert_called_once_with(4096, 20)
            unpack.assert_called_once_with(b"A" * 20, 48)

    def test_mounted_mapping_wins_including_standalone_overrides_and_top_slot(self):
        from arc_index import hash40
        raw = lambda k: struct.pack("<3Q2QHBBI", hash40("motion"), k, 1, 9, 5, 0, 0, 0, 0)
        files = {1024 + 48*i: raw(i) for i in range(4)}
        # Two different costumes can share c03 while c38 has its own file.
        slots = {0: 0, 3: 1, 33: 1, 38: 2, 255: 3}
        get, read, unpack = self.mounted_lists({("mario", slot): (48*i, 48, 48, False)
                                                for slot, i in slots.items()})
        read.side_effect = lambda offset, size: files[offset]
        for slot, which in slots.items():
            self.assertIs(get(f"fighter/mario/motion/body/c{slot:02d}/motion_list.bin"), files[1024 + 48*which])
        self.assertEqual(read.call_count, 4)
        unpack.assert_not_called()

    def test_bad_mod_aliases_never_fall_through_to_an_unrelated_list(self):
        get, read, unpack = self.mounted_lists({("mario", 0): (0, 48, 48, False),
                                                ("mario", 38): (4080, 48, 48, False),
                                                ("mario", 39): (64, 12, 48, True),
                                                ("mario", 256): (0, 48, 48, False)})
        key = "fighter/mario/motion/body/%s/motion_list.bin"
        read.return_value = bytes(12)
        unpack.side_effect = [ValueError(), bytes(48)]
        with patch("game_assets.report") as log:
            for slot in ["c38", "c39", "c39", "c40", "c038", "c256", "user", "../c00"]:
                self.assertIsNone(get(key % slot))
            self.assertIsNone(get("fighter/private_name/motion/body/c38/motion_list.bin"))
        self.assertEqual(read.call_count, 2)
        self.assertEqual([x.args[0] for x in log.call_args_list],
                         ["Archive motion mario c38 invalid-entry bytes=0", "Archive motion mario c39 read-error bytes=0",
                          "Archive motion mario c39 invalid-data bytes=0", "Archive motion mario c40 missing bytes=0",
                          "Archive motion custom c38 missing bytes=0"])

    def test_brand_new_fighter_folder_loads_without_exposing_a_custom_name(self):
        from arc_index import hash40
        raw = struct.pack("<3Q2QHBBI", hash40("motion"), 7, 1, 9, 5, 0, 0, 0, 0)
        get, read, _ = self.mounted_lists({("new_fighter", 120): (3000, 48, 48, False)})
        read.return_value = raw
        with patch("game_assets.report") as log:
            self.assertIs(get("fighter/new_fighter/motion/body/c120/motion_list.bin"), raw)
            self.assertIsNone(get("fighter/new_fighter/motion/sword/c120/motion_list.bin"))
            self.assertIsNone(get("fighter/new_fighter/motion/body/c120/other.bin"))
        read.assert_called_once_with(4024, 48)
        log.assert_called_once_with("Archive motion custom c120 ready bytes=48")

    def test_repeated_aliases_cannot_hide_a_later_lookup_failure(self):
        from arc_index import hash40
        get, read, _ = self.mounted_lists({("fox", n): (3000, 48, 48, False) for n in range(95)})
        read.return_value = struct.pack("<3Q2QHBBI", hash40("motion"), 7, 1, 9, 5, 0, 0, 0, 0)
        with patch("game_assets.report") as log:
            for n in range(95):
                self.assertIsNotNone(get(f"fighter/fox/motion/body/c{n:02}/motion_list.bin"))
            self.assertIsNone(get("fighter/fox/motion/body/c95/motion_list.bin"))
        self.assertEqual(log.call_count, 65)
        self.assertEqual(log.call_args.args, ("Archive motion fox c95 missing bytes=0",))
        read.assert_called_once()

    def test_motion_diagnostic_only_includes_known_game_labels(self):
        from launch_io import diagnostic
        for msg in ["Archive motion mario c38 ready bytes=44160", "Archive motion ptrainer_low c00 missing bytes=0",
                    "Archive motion custom c120 ready bytes=48",
                    "Mounted fighter motion directory ready"]:
            self.assertEqual(diagnostic(msg), msg)
        for msg in ["Archive motion private_user c38 ready bytes=44160", "Archive motion mario c256 ready bytes=1",
                    "Archive motion fox c03 missing bytes=0 /private", "Archive motion mario c00 ready bytes=262145"]:
            self.assertIsNone(diagnostic(msg))

    def test_no_directory_when_both_menu_and_consumer_are_off(self):
        from types import SimpleNamespace
        import launch_setup
        from unittest.mock import patch
        image = SimpleNamespace(needs_motion_lists=False)
        with patch("service_mods.player_directory") as directory:
            self.assertIs(launch_setup._player_resources(image, None, {}, None, False), image)
        directory.assert_not_called()

    def test_fighter_directory_uses_archive_relative_offsets_and_rejects_missing_entries(self):
        import game_assets
        import test_arc_table as archive
        from types import SimpleNamespace

        with patch.object(archive.arc, "V3_TABLE_SIZE", 0):
            parts = archive.readable_arc()
        read = archive.reader(parts)
        start = 4096
        length = archive.FILE_DATA + len(parts[archive.FILE_DATA])
        image = SimpleNamespace(read=lambda at, size: read(at - start, size))
        backend = SimpleNamespace(zstd_table=lambda data, size: archive.arc.zstd_decompress(data),
                                  sha256=lambda data: hashlib.sha256(data).digest())
        info = {"offset": start, "size": length}
        with patch.object(game_assets, "NRO_NAMES", ["mario"]):
            result = game_assets.fighter_index(image, info, backend)
            span = result["modules"]["lua2cpp_mario"]
            self.assertEqual(result["archive_offset"], start)
            self.assertEqual(span, {"offset": archive.FILE_DATA, "stored": len(parts[archive.FILE_DATA]),
                                    "size": len(archive.MODULE), "compressed": True})
            with self.assertRaisesRegex(ValueError, "Invalid archive entry for lua2cpp_mario"):
                game_assets.fighter_index(image, {**info, "size": length - 1}, backend)
        with patch.object(game_assets, "NRO_NAMES", ["mario", "pichu"]):
            with self.assertRaisesRegex(ValueError, "Missing game module lua2cpp_pichu"):
                game_assets.fighter_index(image, info, backend)

    def test_archive_path_hashes_match_with_the_ps5_python_modules(self):
        import arc_index
        import builtins
        import runpy

        host_import = builtins.__import__

        def embedded_import(name, *args, **kwargs):
            if name == "binascii":
                raise ImportError(name)
            return host_import(name, *args, **kwargs)

        with patch("builtins.__import__", embedded_import):
            embedded = runpy.run_path(arc_index.__file__)
        for name in arc_index.NRO_NAMES:
            path = arc_index.NRO_DIR + "lua2cpp_" + name + ".nro"
            self.assertEqual(embedded["hash40"](path), arc_index.hash40(path))

    def test_locates_the_base_program_and_reads_its_real_filesystem(self):
        metadata = base_filesystem(sample(), {})
        self.assertEqual((metadata["entries"], metadata["size"]), (1, 1024))
        self.assertEqual(struct.unpack("<10Q", metadata["header"])[-1], 0x100)

    def test_rejects_a_different_game_or_invalid_romfs(self):
        with self.assertRaisesRegex(ValueError, "Smash base program"):
            base_filesystem(sample(title=TITLE + 1), {})
        with self.assertRaisesRegex(ValueError, "RomFS"):
            base_filesystem(sample(data_offset=0x401), {})

    def test_partition_entry_stays_inside_its_parent(self):
        table = partition("secure", b"abc")
        with self.assertRaisesRegex(ValueError, "partition entry"):
            card_partition(BytesIO(table), 0, len(table) - 1)

    def test_update_reads_across_verified_blocks_and_checks_the_final_partial_block(self):
        class Patch:
            l6, l6size, block = 40, 22, 16

            def vread(self, at, size, base):
                return b"a" * size if at == self.l6 else base(2, size, at)

            def block_hash(self, index):
                block = b"a" * 16 if index == 0 else b"b" * 6 + bytes(10)
                return hashlib.sha256(block).digest()

        class Base:
            start, end = 100, 108

            def read_raw(self, offset, size):
                return (b"xx" + b"b" * 6)[offset:offset + size]

        reader = UpdatedFilesystem(Patch(), Base(), lambda data: hashlib.sha256(data).digest())
        self.assertEqual(reader.read(14, 8), b"aa" + b"b" * 6)
        self.assertEqual(reader.read(22, 0), b"")
        with self.assertRaisesRegex(ValueError, "outside"):
            reader.read(21, 2)
        invalid = UpdatedFilesystem(Patch(), Base(), lambda data: bytes(32))
        with self.assertRaisesRegex(ValueError, "block 1"):
            invalid.read(16, 1)

    def test_cached_blocks_survive_reopen_and_recover_from_eviction_or_corruption(self):
        original = b"ABCDabcdefghij"
        calls = []

        class Patch:
            l6, l6size, block = 0, len(original), 4

            def pieces(self, offset, size):
                yield offset, size, 0, offset

            def block_hash(self, index):
                block = original[index * 4:index * 4 + 4].ljust(4, b"\x00")
                return hashlib.sha256(block).digest()

            def vread(self, offset, size, base):
                calls.append(offset)
                return original[offset:offset + size]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "game-blocks.cache"

            def read(offset, size):
                with resource_block_cache(path) as cache:
                    image = UpdatedFilesystem(Patch(), None, lambda b: hashlib.sha256(b).digest(),
                                              cache, cache_bytes=8)
                    return image.read(offset, size)

            self.assertEqual(read(0, 8), original[:8])
            self.assertEqual(read(0, 8), original[:8])
            self.assertEqual(calls, [0, 4])
            self.assertEqual(read(12, 2), b"ij")
            self.assertEqual(read(12, 2), b"ij")
            self.assertEqual(read(4, 4), b"abcd")
            with path.open("r+b") as stream:
                stream.write(b"oops")
            self.assertEqual(read(0, 4), b"ABCD")
            self.assertEqual(calls, [0, 4, 12, 4, 0])
            self.assertLessEqual(path.stat().st_size, 8)

    def test_truncated_update_bucket_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "patch table node"):
            bucket_tree(struct.pack("<IIQ", 0, 1, 512), 20, "<QQi")
