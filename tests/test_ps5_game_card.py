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
