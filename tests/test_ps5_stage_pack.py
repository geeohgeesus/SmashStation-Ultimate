"""Synthetic slot and readback fixtures for the PS5 stage packer."""
import json
import ctypes
import os
import shutil
import struct
import subprocess
from pathlib import Path
import sys
import sysconfig
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path[:0] = [str(TOOLS), str(TOOLS / "ps5/launcher")]
import mods
import service_mods


class StagePack(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def table(self):
        t = mods.Table.__new__(mods.Table)
        t.arc = SimpleNamespace(file_section=0, regions=1)
        t.size = dict(datas=16, dirs=52, folder_offsets=28, infos=16,
                      info_indices=8, info_to_datas=12, paths=32)
        t.tabs = {key: bytearray() for key in t.size}
        t.added, t.replaced, t.vanilla_ii = {}, {}, {}
        t.new_files, t.unshared, t.extended_dirs = {}, {}, set()
        t.keep_shared, t.new_dirs, t.stage_dirs, t.based = set(), {}, set(), set()
        t.dir_names_new, t.listed_in, t.slot_donors, t.texture_names = {}, {}, {}, {}
        t.owned = t.folder_readers = None
        t.path_infos = {}
        t.ii_paths = {0: []}
        return t

    def texture_folder(self):
        # A shared texture followed by an owned material. There is no
        # owned texture whose flags the packer can copy for the new file.
        t = self.table()
        t.arc.buckets, t.arc.bucket_table, t.head = 1, 0, bytearray(8)
        t.size["hash_to_path"] = 8
        t.tabs["hash_to_path"] = bytearray()
        t.new_paths, t.path_names, t.notes = [], [], []
        t.new_children, t.shares, t.unshared, t.listed, t.based = {}, {}, {}, {}, set()
        t.append("dirs", "<QQQ7I", 0, 0, 0, 0, 0, 0, 2, 0, 0, 0x4000000)
        t.append("folder_offsets", "<QIIIII", 0, 4, 16, 0, 2, 1)
        t.append("datas", "<4I", 0, 0, 0, 0)
        t.append("datas", "<4I", 0, 4, 4, 0)
        t.base_datas = 2
        for i, (ext, flags) in enumerate((("nutexb", 0x1000), ("numatb", 0x10))):
            t.append("paths", "<4Q", mods.hash40("orig." + ext) | (i << 40), mods.hash40(ext), 0, 0)
            t.append("info_indices", "<2I", 1-i, i)
            t.append("infos", "<4I", i, i, i, flags)
            t.append("info_to_datas", "<3I", 1-i, i, mods.OWN_FILE if i else 0x3000000)
        path = "stage/demo/model/sky/frost.nutexb"
        t.new_files = {0: [(path, b"texture")]}
        t.stage_dirs.add(0)
        with patch.object(t, "complete_slots"), patch.object(mods, "stage_compress", return_value=b"frame"):
            t.commit_files()
        return t, path

    def test_added_stage_texture_does_not_inherit_material_flags(self):
        t, path = self.texture_folder()
        first, count = t.entry("dirs", 0, "<QQQ7I")[5:7]
        self.assertEqual(count, 3)
        self.assertEqual([t.entry("infos", first+j, "<4I")[3] for j in range(count)],
                         [0x1000, 0x10, 0x1000])
        self.assertEqual(t.file_targets(path), [(0, 2)])

    def legacy_texture_folder(self):
        from arc_index import ArcIndex
        t, path = self.texture_folder()
        i = t.entry("dirs", 0, "<QQQ7I")[5] + 2
        # Recreate a pre-fix record. The model next to it must stay 0x10.
        struct.pack_into("<I", t.tabs["infos"], 16*i + 12, 0x10)
        index = ArcIndex.__new__(ArcIndex)
        index.tab, index.t = {}, b""
        for name, tab in t.tabs.items():
            index.tab[name] = len(index.t), t.size[name], t.count(name)
            index.t += bytes(tab)
        index.header = (0, 0, 0, 0, 12)
        return index, path, index.tab["infos"][0] + 16*i + 12

    def test_repair_legacy_texture_index_only(self):
        import arc
        import zlib
        index, path, pos = self.legacy_texture_folder()
        added = {"mod": [path, "fighter/demo/test.nutexb", "stage/demo/mat.numatb"]}
        report = dict(stage_ranges=[[4, 11, 1]], added=added)
        summary = self.root / "applied.json"
        summary.write_text(json.dumps(report))
        names = set()
        ranges = service_mods._read_stage_ranges(self.root, 9999, legacy_textures=names)
        self.assertEqual(names, {mods.hash40(path)})
        self.assertEqual(mods.misplaced_stage_textures(index, names), [pos])
        original = b"x"*12 + struct.pack("<4I", 16, len(index.t), 500, 500) + bytes(500) + b"end"
        image = SimpleNamespace(read=lambda p, n: original[p:p+n], size=len(original), stage_ranges=ranges)
        native = Mock()
        native.zstd_compress.side_effect = lambda data, _, level: bytes(501) if level == 3 else zlib.compress(data)
        native.zstd_decompress.side_effect = zlib.decompress
        with patch.object(arc, "data_arc_offset", return_value=0), patch.object(arc, "Arc", return_value=index):
            fixed = service_mods._repair_stage_textures(image, names, native)
            self.assertEqual(fixed.stage_ranges, ranges)
            self.assertEqual(fixed.size, image.size)
            self.assertEqual(fixed.read(len(original)-3, 3), b"end")
            size = struct.unpack("<I", fixed.read(20, 4))[0]
            table = zlib.decompress(fixed.read(28, size))
            expected = bytearray(index.t)
            struct.pack_into("<I", expected, pos, 0x1000)
            self.assertEqual(table, expected)
            self.assertEqual(image.read(0, image.size), original)
            native.log.assert_called_once_with("Stage texture flags corrected: 1")
            index.t = table
            self.assertIs(service_mods._repair_stage_textures(fixed, names, native), fixed)
        summary.write_text(json.dumps(dict(report, stage_texture_flags=1)))
        names.clear()
        self.assertEqual(service_mods._read_stage_ranges(self.root, 9999, legacy_textures=names), ranges)
        self.assertFalse(names)

    def test_new_selection_rejects_texture_with_ordinary_flags_even_if_bytes_match(self):
        index, path, _ = self.legacy_texture_folder()
        src = self.root / "texture"
        src.write_bytes(b"ok")
        index.get = lambda h: b"ok"
        with patch.object(mods, "romfs_entries", return_value=[("data.arc", 0, 10)]), \
                patch.object(mods, "Arc", return_value=index), patch.object(mods, "close_image"):
            with self.assertRaisesRegex(mods.Error, "stage texture flags"):
                mods.check("test", {path: (path, str(src), "demo")}, {}, {"demo": [path]},
                           SimpleNamespace(work=self.root), lambda _: Mock(), verify_stages=True)

    def test_legacy_repair_does_not_touch_shared_or_regional_files(self):
        index, path, pos = self.legacy_texture_folder()
        for flags in (0x1000, 0x9010, 0x300010):
            data = bytearray(index.t)
            struct.pack_into("<I", data, pos, flags)
            index.t = data
            self.assertFalse(mods.misplaced_stage_textures(index, {mods.hash40(path)}))
        self.assertFalse(mods.added_stage_textures({"demo": ["fighter/a.nutexb", "stage/test.nuanmb"]}))

    def test_two_imports_sharing_one_record_keep_their_own_bytes_and_order(self):
        t = self.table()
        paths = ["stage/demo/model.numdlb", "stage/demo/model.nusrcmdlb"]
        t.path_index = paths.index
        t.append("dirs", "<QQQ7I", 0, 0, 0, 0, 0, 0, 3, 0, 0, 0)
        t.append("folder_offsets", "<QIIIII", 0, 4, 16, 0, 3, 1)
        t.append("info_indices", "<2I", 1, 0)
        t.append("info_to_datas", "<3I", 1, 3, 0x3000000)
        for i, path in enumerate(paths):
            t.append("paths", "<Q", mods.hash40(path))
            t.ii_paths[0].append(mods.hash40(path))
            t.path_infos[i] = (0, i)
            t.append("infos", "<4I", i, 0, 0, 0x10)
            t.append("datas", "<4I", 0, 0, 0, 0)
        t.append("infos", "<4I", 2, 1, 1, 0x10)
        t.append("info_to_datas", "<3I", 0, 2, mods.OWN_FILE)
        t.append("datas", "<4I", 0, 4, 4, 0)
        t.append("datas", "<4I", 0, 1, 1, 0)
        t.base_datas = 4
        data = bytearray()
        def write(raw, alignment):
            data.extend(bytes(-len(data) % alignment))
            start = len(data)
            data.extend(raw)
            return start
        with patch.object(mods, "game_compress", side_effect=lambda data: data):
            self.assertTrue(t.stage_replacement(paths[1], b"B"*17))
            self.assertTrue(t.stage_replacement(paths[0], b"A"*13))
            self.assertFalse(t.stage_replacement(paths[1], b"overwrite"))
        t.rebuild_folders(lambda at, size, align: write(b"."*size, align), write)
        self.assertEqual(t.stage_dirs, {0})
        t.pack_resource_ranges()
        run = [t.entry("infos", n, "<4I")[2] for n in range(3)]
        self.assertEqual(run, list(range(run[0], run[0] + 3)))
        for j in range(3):
            self.assertEqual(t.entry("info_to_datas", run[0]+j, "<3I"), (0, j, mods.OWN_FILE))
        old_count = t.count("info_to_datas")
        t.pack_resource_ranges()
        self.assertEqual(t.count("info_to_datas"), old_count)
        self.assertEqual(data, b"A"*13 + bytes(3) + b"B"*17 + bytes(15) + b"."*16)
        self.assertEqual(t.entry("folder_offsets", 0, "<QIIIII"), (0, 34, 64, 0, 3, 1))
        self.assertEqual(t.entry("info_to_datas", 0, "<3I"), (1, 3, 0x3000000))
        self.assertEqual(t.count("infos"), 3)
        self.assertEqual(t.file_targets(paths[0]), [(0, 0)])
        self.assertEqual(t.file_targets(paths[1]), [(0, 1)])

    def test_linked_stage_folder_counts_raw_bytes_and_pads_only_storage(self):
        for length in (1, 15, 16, 17, 4097):
            with self.subTest(length=length):
                t = self.table()
                t.append("dirs", "<QQQ7I", 0, 0, 0, 0, 0, 0, 2, 0, 0, 0)
                t.stage_dirs.add(0)
                t.append("folder_offsets", "<QIIIII", 0, 3, 16, 0, 1, 1)
                t.append("datas", "<4I", 0, 3, 3, 0)
                t.append("info_to_datas", "<3I", 0, 0, mods.OWN_FILE)
                t.base_datas = 1
                t.append("datas", "<4I", 0, length, length, 0)
                t.added[0] = [(1, b"x"*length, length, 0)]
                t.rebuild_folders(lambda a, b, c: 0, lambda b, a: 16)
                self.assertEqual(t.entry("folder_offsets", 0, "<QIIIII"),
                                 (0, 3 + length, 16 + mods.align(length, 16), 0, 2, 1))

    def test_six_extended_directories_keep_empty_slots_and_neighbors(self):
        t = self.table()
        for d in range(6):
            t.append("dirs", "<QQQ7I", d << 40, 0, 0, 0, 0, 0, 3, 0, 0, 0)
            t.append("folder_offsets", "<QIIIII", 0, 8, 32, 2*d, 3, 9)
            t.append("datas", "<4I", 0, 4, 4, 0)
            t.append("datas", "<4I", 0, 0, 0, 0)
            t.append("info_to_datas", "<3I", d, 2*d, mods.OWN_FILE)
            t.stage_dirs.add(d)
        t.base_datas = t.count("datas")
        for d in range(6):
            idx = t.append("datas", "<4I", 4, 4, 4, 0)
            t.append("info_to_datas", "<3I", d, idx, mods.OWN_FILE)
            t.added[d] = [(idx, b"new!", 4, 0)]
        original = bytes(t.tabs["datas"])
        t._extend_folder_ranges(t.stage_dirs)
        self.assertEqual(t.tabs["datas"][:len(original)], original)
        for d in range(6):
            _, _, _, start, count, _ = t.entry("folder_offsets", d, "<QIIIII")
            self.assertEqual(count, 3)
            self.assertEqual(t.entry("info_to_datas", d, "<3I")[1], start)
            self.assertEqual(t.entry("info_to_datas", 6+d, "<3I")[1], start+2)
            self.assertEqual(t.entry("datas", start+1, "<4I"), (0, 0, 0, 0))
            self.assertEqual(t.entry("datas", start+2, "<4I"), (4, 4, 4, 0))

    def test_stage_windows_and_block_streams(self):
        for raw in (b"small", bytes(range(256))*128, b"large" * 500000):
            compressed = mods.game_compress(raw)
            frame = mods.stage_compress(raw)
            self.assertEqual(frame[:6], b"\x28\xb5\x2f\xfd\x00\x58")
            self.assertEqual(frame[6:], compressed[6:])
            self.assertEqual(mods.unzstd(frame, "stage test"), raw)
        for marker in (b"\x28\xb5\x2f\xfd\x20\x02", b"\x28\xb5\x2f\xfd\x00\x60", b"plain"):
            with patch.object(mods, "game_compress", return_value=marker):
                self.assertEqual(mods.stage_compress(b"input"), marker)

    def test_links_keep_shared_dependencies_and_skip_regional_directories(self):
        t = self.table()
        for d in range(2):
            t.append("dirs", "<QQQ7I", d << 40, 0, 0, 0, 0, 2*d, 2, 0, 0, 0)
            t.append("infos", "<4I", 0, 0, 2, 0x8000 if d else 0x10)
            t.append("infos", "<4I", 1, 1, 0, 0x10)
            t.stage_dirs.add(d)
        for row in [(1, 3, 0x3000000), (4, 1, 0x3000000), (0, 7, mods.OWN_FILE), (4, 2, mods.OWN_FILE)]:
            t.append("info_to_datas", "<3I", *row)
        original = bytes(t.tabs["info_to_datas"])
        regional = bytes(t.tabs["infos"][32:])
        t._pack_file_links(t.stage_dirs, fighter=False)
        self.assertEqual(t.tabs["infos"][32:], regional)
        self.assertEqual(t.tabs["info_to_datas"][:len(original)], original)
        self.assertEqual(t.entry("info_to_datas", 4, "<3I"), (0, 7, mods.OWN_FILE))
        self.assertEqual(t.entry("info_to_datas", 5, "<3I"), (1, 3, 0x3000000))

    def fighter_extension(self, *, regional=False):
        # An existing fighter folder, a neighbouring folder, then the new
        # effect. Merely incrementing the count exposes the neighbour's file.
        t = self.table()
        parent = mods.hash40("fighter/demo")
        t.dirs_by_hash = {parent: 1}
        t.append("dirs", "<QQQ7I", mods.hash40("fighter/demo/cmn"), 0, parent, 0, 0, 0, 2, 0, 0, 0)
        t.append("dirs", "<QQQ7I", parent | 1 << 40, 0, mods.hash40("fighter"), 0, 0, 2, 1, 0, 0, 0)
        t.append("folder_offsets", "<QIIIII", 0, 32, 32, 0, 2, 0xffffff)
        t.append("folder_offsets", "<QIIIII", 32, 11, 16, 1, 1, 0xffffff)
        for data in [(0, 6, 6, 0), (0, 11, 11, 0), (4, 13, 13, 3)]:
            t.append("datas", "<4I", *data)
        t.base_datas = 2
        t.append("info_to_datas", "<3I", 0, 0, mods.OWN_FILE)
        if regional:
            t.append("info_to_datas", "<3I", 1, 1, 0x3000000)
        neighbour = t.append("info_to_datas", "<3I", 1, 1, mods.OWN_FILE)
        effect = t.append("info_to_datas", "<3I", 0, 2, mods.OWN_FILE)
        t.append("infos", "<4I", 0, 0, 0, 0x8010 if regional else 0x10)
        t.append("infos", "<4I", 1, 1, effect, 0x1000)
        t.append("infos", "<4I", 2, 2, neighbour, 0x10)
        t.extended_dirs.add(0)
        t.added[0] = [(2, b"E"*13, 13, 3)]
        return t

    def test_fresh_costume_keeps_its_own_and_shared_links_in_file_order(self):
        # The allocator emits owned links first. The file order here is a
        # shared regional bank, a private texture and another shared file.
        t = self.table()
        t.base_datas = 1
        t.dirs_by_hash = {}
        t.append("dirs", "<QQQ7I", mods.hash40("fighter/test/c120"), 0, mods.hash40("fighter"),
                 0, 0, 0, 3, 0, 0, 0)
        t.append("folder_offsets", "<QIIIII", 0, 7, 16, 1, 3, 0xffffff)
        for length in (3, 0, 7, 0):
            t.append("datas", "<4I", 0, length, length, 0)
        t.new_dirs[0] = 22
        t.extended_dirs.add(0)
        t.added[0] = [(2, b"texture", 7, 0)]
        for row in ((0, 2, mods.OWN_FILE), (1, 0, 20), (2, 0, 21), (1, 0, 22)):
            t.append("info_to_datas", "<3I", *row)
        for j, (at, flags) in enumerate(((1, 0x308010), (0, 0x1000), (3, 0x300010))):
            t.append("infos", "<4I", j, j, at, flags)
        original = bytes(t.tabs["datas"])
        t.pack_resource_ranges()
        self.assertEqual([t.entry("infos", i, "<4I")[2] for i in range(3)], [4, 6, 7])
        self.assertEqual([t.entry("info_to_datas", i, "<3I") for i in range(4, 8)],
                         [(1, 0, 20), (2, 0, 21), (0, 2, mods.OWN_FILE), (1, 0, 22)])
        self.assertEqual(original, t.tabs["datas"])
        before = bytes(t.tabs["info_to_datas"])
        t.pack_resource_ranges()
        self.assertEqual(before, t.tabs["info_to_datas"])

    def test_camera_files_live_in_the_new_target_and_keep_the_original_link(self):
        t = self.table()
        t.based, t.new_dirs = {0}, {0: 2, 1: 4}
        t.dir_names_new[0] = "fighter/demo/c120/camera"
        t.dir_names = {4: "fighter/demo/camera/c00"}
        t.dirs_by_hash = {mods.hash40(k):v for k, v in {
            "fighter/demo/camera/c120":1, "fighter/demo/c06/camera":2,
            "fighter/demo/camera/c06":3, "fighter/demo/camera/c00":4}.items()}
        for i, flags in enumerate((mods.LINK_DIR, 0, mods.LINK_DIR)):
            t.append("dirs", "<QQQ7I", i | (int(i == 1) << 40), 0, 0, 0, 0, 0, 0, 0, 0, flags)
        t.append("folder_offsets", "<QIIIII", 0, 0, 0, 0, 0, 3)
        t.append("folder_offsets", "<QIIIII", 0, 0, 0, 0, 0, 0xffffff)
        camera = "camera/fighter/demo/c120/"
        original = bytes(t.tabs["folder_offsets"])
        self.assertEqual(t._slot_camera_destination(0, []), 0)
        self.assertEqual(t._slot_camera_destination(0, ["camera/fighter/other/c120/action.kime"]), 0)
        self.assertEqual(original, t.tabs["folder_offsets"])
        a, b = camera+"a.kime", camera+"b.kime"
        t.shares = {mods.path_hash(a): (a, 42)}
        with patch.object(t, "path_index_of", return_value=0):
            self.assertEqual(t._slot_camera_destination(0, [a, b]), 1)
        self.assertEqual(t.entry("dirs", 0, "<Q")[0] >> 40, 2)
        self.assertEqual(t.entry("dirs", 2, "<Q")[0] >> 40, 0)
        self.assertEqual(t.entry("folder_offsets", 2, "<QIIIII"), (0, 0, 0, 0, 0, 1))
        self.assertEqual(original, t.tabs["folder_offsets"][:len(original)])
        self.assertEqual(t.shares[mods.path_hash(a)], (a, 42))
        self.assertEqual(t.shares[mods.path_hash(b)], (b, mods.path_hash("camera/fighter/demo/c00/b.kime")))

    def test_effect_added_to_existing_fighter_has_one_sequential_range(self):
        t = self.fighter_extension()
        self.assertEqual(t.entry("datas", 1, "<4I")[1], 11)
        t.pack_resource_ranges()
        start, count = t.entry("folder_offsets", 0, "<QIIIII")[3:5]
        self.assertEqual(count, 2)
        first = t.entry("infos", 0, "<4I")[2]
        for j, size in enumerate((6, 13)):
            self.assertEqual(t.entry("datas", start+j, "<4I")[1], size)
            self.assertEqual(t.entry("infos", j, "<4I")[2], first+j)
            self.assertEqual(t.entry("info_to_datas", first+j, "<3I"), (0, start+j, mods.OWN_FILE))
        self.assertEqual(t.entry("datas", 1, "<4I"), (0, 11, 11, 0))
        self.assertEqual(t.entry("info_to_datas", 1, "<3I"), (1, 1, mods.OWN_FILE))
        done = {k:bytes(v) for k, v in t.tabs.items()}
        t.pack_resource_ranges()
        self.assertEqual(t.tabs, done)

    def test_full_commit_remembers_fighter_after_releasing_input_buffers(self):
        t = self.table()
        t.arc.buckets, t.arc.bucket_table, t.head = 1, 0, bytearray(8)
        t.size["hash_to_path"] = 8
        t.tabs["hash_to_path"] = bytearray()
        t.new_paths, t.path_names, t.notes, t.slots = [], [], [], {}
        t.new_children, t.shares, t.listed, t.based = {}, {}, {}, set()
        parent = mods.hash40("fighter/demo")
        t.dirs_by_hash = {parent: 1}
        t.append("dirs", "<QQQ7I", mods.hash40("fighter/demo/cmn"), 0, parent, 0, 0, 0, 1, 0, 0, 0)
        t.append("dirs", "<QQQ7I", parent | 1 << 40, 0, mods.hash40("fighter"), 0, 0, 1, 1, 0, 0, 0)
        for j, size in enumerate((6, 11)):
            t.append("folder_offsets", "<QIIIII", 16*j, size, 16, j, 1, 0xffffff)
            t.append("datas", "<4I", 0, size, size, 0)
            t.append("paths", "<4Q", mods.hash40(f"stock{j}.prc") | (j << 40), mods.hash40("prc"), 0, 0)
            t.append("info_indices", "<2I", j, j)
            t.append("infos", "<4I", j, j, j, 0x10)
            t.append("info_to_datas", "<3I", j, j, mods.OWN_FILE)
        t.base_datas = 2
        path = "effect/fighter/demo/transplant/example/ef_example.eff"
        t.listed_in[mods.path_hash(path)] = 0
        self.assertIsNone(t.add_file(path, b"E"*13))
        with patch.object(mods, "game_compress", side_effect=lambda x: x):
            t.commit_files()
        self.assertFalse(t.new_files)
        t.rebuild_folders(lambda at, n, align: 0, lambda data, align: 16)
        self.assertEqual(t.file_targets(path), [(0, 2)])
        t.pack_resource_ranges()
        first, count = t.entry("folder_offsets", 0, "<QIIIII")[3:5]
        self.assertEqual(count, 2)
        self.assertEqual(t.file_targets(path), [(0, first + 1)])
        self.assertEqual(t.entry("datas", first+1, "<4I"), (4, 13, 13, 3))
        self.assertEqual(t.entry("datas", 1, "<4I"), (0, 11, 11, 0))

    def test_unshared_fighter_keeps_every_region_and_all_aliases(self):
        t = self.fighter_extension(regional=True)
        alias = t.append("info_to_datas", "<3I", 0, 0, 17)
        t.pack_resource_ranges()
        start = t.entry("folder_offsets", 0, "<QIIIII")[3]
        first = t.entry("infos", 0, "<4I")[2]
        self.assertEqual(t.entry("info_to_datas", first, "<3I"), (0, start, mods.OWN_FILE))
        self.assertEqual(t.entry("info_to_datas", first+1, "<3I"), (1, 1, 0x3000000))
        self.assertEqual(t.entry("infos", 1, "<4I")[2], first+2)
        self.assertEqual(t.entry("info_to_datas", first+2, "<3I"), (0, start+1, mods.OWN_FILE))
        self.assertEqual(t.entry("info_to_datas", alias, "<3I"), (0, start, 17))

    def test_skip_new_costumes_patch_layouts_and_unrelated_directories(self):
        for variant in ("new", "patch", "unrelated", "cycle", "outside"):
            t = self.fighter_extension()
            if variant == "new":
                t.new_dirs[0] = 1
            elif variant == "patch":
                t.put("folder_offsets", 0, "<QIIIII", 0, 32, 32, 0, 1, 0xffffff)
            elif variant == "outside":
                t.append("info_to_datas", "<3I", 0, 1, mods.OWN_FILE)
            else:
                parent = mods.hash40("fighter/demo" if variant == "cycle" else "ui")
                t.put("dirs", 1, "<QQQ7I", 1 << 40, 0, parent, 0, 0, 2, 1, 0, 0, 0)
            before = {k:bytes(v) for k, v in t.tabs.items()}
            t.pack_resource_ranges()
            self.assertEqual(t.tabs, before, variant)

    def test_fighter_region_cannot_read_past_original_links(self):
        t = self.fighter_extension(regional=True)
        t.arc.regions = t.count("info_to_datas")
        with self.assertRaisesRegex(mods.Error, "fighter directory 0"):
            t.pack_resource_ranges()

    def test_late_bad_stage_substitution_prevents_publication(self):
        src = self.root/"resource"
        src.write_bytes(b"good")
        names = ["ui/misc/%d" % n for n in range(9)] + [p + "demo" for p in mods.STAGE_PATHS]
        chosen = {name: (name, str(src), "demo") for name in names}
        image = Mock()
        with patch.object(mods, "romfs_entries", return_value=[("data.arc", 0, 10)]), \
                patch.object(mods, "Arc") as archive, patch.object(mods, "close_image") as close:
            archive.return_value.get.side_effect = lambda value: b"bad" if value == mods.path_hash(names[-1]) else b"good"
            with self.assertRaisesRegex(mods.Error, "stage file"):
                mods.check("test", chosen, {}, {}, SimpleNamespace(work=self.root), lambda _: image, verify_stages=True)
            self.assertEqual(archive.return_value.get.call_count, 12)
            close.assert_called_once_with(image)
            self.assertFalse((self.root/"check.cfg").exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "host extension uses Linux")
    def test_native_index_accepts_both_wrapper_and_archive_ranges(self):
        cc = shutil.which(os.environ.get("CC", "clang")) or shutil.which("cc")
        headers = [Path(sysconfig.get_path("include")), *(Path(s) for s in os.environ.get("CPATH", "").split(os.pathsep) if s)]
        if not cc or not any((h / "Python.h").is_file() for h in headers):
            self.skipTest("needs a C compiler and Python headers")
        launcher = TOOLS / "ps5/launcher"
        app = (launcher / "app.c").read_text()
        body = app[app.index("static void load_mod_ranges("):app.index("static void log_resource_read(")]
        code = '#include <Python.h>\n#include "resource_trace.h"\n' + body + """
unsigned probe(PyObject *fs) {
    load_stage_ranges(fs, 4096);
    return ssu_range_count * 10 + ssu_stage_kind(256, 1);
}
unsigned mod_probe(PyObject *fs) {
    load_mod_ranges(fs, 4096);
    return ssu_mod_count * 10 + ssu_mod_at(256, 1);
}
"""
        lib = self.root / "ranges.so"
        subprocess.run([cc, "-shared", "-fPIC", "-I", headers[0], "-I", launcher,
                        "-x", "c", "-", "-o", lib], input=code, text=True, check=True)
        probe = ctypes.PyDLL(str(lib)).probe
        probe.argtypes = [ctypes.py_object]
        probe.restype = ctypes.c_uint
        valid = ((0, 128, 1), (256, 512, 2))
        for rows in (valid, list(valid), [list(r) for r in valid]):
            self.assertEqual(probe(SimpleNamespace(stage_ranges=rows)), 22)
        for bad in (valid * 4097, [(0, 4097, 1)], [valid[0], None], "text",
                    [(10, 20, 2), (12, 25, 1)], [(0, 1, 2**32+1)]):
            self.assertEqual(probe(SimpleNamespace(stage_ranges=bad)), 0)
        self.assertEqual(probe(SimpleNamespace()), 0)
        mod_probe = ctypes.PyDLL(str(lib)).mod_probe
        mod_probe.argtypes = [ctypes.py_object]
        mod_probe.restype = ctypes.c_uint
        good = ((0, 200, 0, 0, 0), (256, 512, 25, 100, 1))
        self.assertEqual(mod_probe(SimpleNamespace(mod_read_ranges=good)), 22)
        for invalid in (None, ((),), ((0, 512, 1, 2, 8),), ((-1, 40, 1, 2, 1),),
                        ((10, 30, 0, 1, 1),), ((0, 5000, 1, 1, 2),),
                        good + ((500, 600, 1, 3, 1),), ((0, 10, 1, 2**40, 3),)):
            self.assertEqual(mod_probe(SimpleNamespace(mod_read_ranges=invalid)), 0)
        self.assertEqual(mod_probe(SimpleNamespace()), 0)

    def test_live_trace_resolves_mounted_offsets_without_reading_assets_or_logging_paths(self):
        private = "fighter/test/c120/private.bin"
        sound = "sound/bank/example.bin"
        shared = "ui/shared.bin"
        spans = {mods.path_hash(private): (80, 30, 120, True),
                 mods.path_hash(sound): (10, 40, 40, False),
                 mods.path_hash(shared): (30, 25, 25, False)}
        index = SimpleNamespace(locate_hash=spans.get)
        manifest = self.root/"applied.json"
        manifest.write_text(json.dumps({"added": {"first/000": [sound, private],
                                                    "second/000": [shared, "stream:/ignored"]}}))
        resolve = service_mods._mod_read_ranges
        tags = resolve(self.root, ["second", "first"], index, 400, 1000)
        self.assertEqual(tags, ((410, 455, 0, 0, 0), (480, 510, 2, 2, 1)))
        self.assertFalse(resolve(self.root, ["first"], index, 400, 1000))
        base = SimpleNamespace(size=1000, mod_read_ranges=tags)
        self.assertEqual(service_mods.MenuTextImage(base, [(0,b"sample")]).mod_read_ranges, tags)
        manifest.write_text("{")
        self.assertFalse(resolve(self.root, ["first"], index, 400, 1000))

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "Linux C compiler required")
    def test_load_tasks_pair_setup_calls_and_sample_only_scoped_waits(self):
        exe = str(self.root / "load_tasks")
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-I", str(TOOLS.parent/"runtime/ps5"), "-x", "c", "-", "-o", exe],
                       input=r"""
#include <assert.h>
#include <string.h>
#include "load_tasks.h"
SsuLoadTask ssu_load_tasks[SSU_TASKS];
_Thread_local SsuLoadTask *ssu_current_load;
static unsigned calls, pending, done, pre, stages;
static void capture(const char *line) {
    ++calls;
    pending += strstr(line, "fighter 8 started=1 returned=0 wait=condition kind=64 costume=120") != NULL;
    done += strstr(line, "fighter 8 started=1 returned=1 wait=none") != NULL;
    pre += strstr(line, "pre-battle started=1 returned=1") != NULL;
    stages += strstr(line, "stage route started=1 returned=1") != NULL;
}
int main(void) {
    assert(!ssu_setup_wait(0x18));
    SsuLoadTask *a = ssu_setup_begin(SSU_PRE_BATTLE, 0, 0);
    SsuLoadTask *b = ssu_setup_begin(7, 64, 120);
    assert(!ssu_setup_wait(0x19));
    unsigned *wait = ssu_setup_wait(0x1c);
    assert(wait);
    ssu_setup_report(capture);
    assert(pending == 1);
    __atomic_sub_fetch(wait, 1, __ATOMIC_RELAXED);
    ssu_setup_end(b);
    assert(ssu_current_load == &ssu_load_tasks[SSU_PRE_BATTLE]);
    ssu_setup_end(a);
    ssu_setup_end(ssu_setup_begin(SSU_STAGE_ROUTE, 0, 0));
    ssu_setup_report(capture);
    unsigned count = calls;
    ssu_setup_report(capture);
    assert(calls == count && done == 1 && stages == 1 && pre == 1 && !ssu_current_load);
    return 0;
}
""", text=True, check=True)
        subprocess.run([exe], check=True, timeout=10)

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "Linux C compiler required")
    def test_live_trace_reports_blocked_read_before_worker_exit_and_fight_transition(self):
        exe = str(self.root / "load_progress")
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-I", str(TOOLS/"ps5/launcher"), "-x", "c", "-", "-o", exe],
                       input=r"""
#include <assert.h>
#include <stdarg.h>
#include <pthread.h>
#include "resource_trace.h"
static int pending, active, histories, starts, ends, fighter;
static void capture(const char *format, ...) {
    char row[1536];
    va_list ap;
    va_start(ap, format);
    int n = vsnprintf(row, sizeof row, format, ap);
    va_end(ap);
    assert(n > 0 && (size_t)n < sizeof row && !strstr(row, "private"));
    pending += strstr(row, "waiting for Python") != NULL;
    active += strstr(row, "reading, byte 420 length 20, #25/708 fighter") != NULL;
    histories += strstr(row, "oldest first") != NULL;
    starts += strstr(row, "fight started") != NULL;
    ends += strstr(row, "fight ended") != NULL;
    fighter += strstr(row, "fighterReads #25+1") != NULL;
}
static void *record(void *unused) {
    (void)unused;
    ssu_record_read(100, 410, 20, 1);
    ssu_record_read(110, 810, 20, 0);
    return NULL;
}
int main(void) {
    ssu_mod_count = 2;
    ssu_mod_ranges[0] = (struct ssu_mod_range){400, 640, 25, 708, 1};
    ssu_mod_ranges[1] = (struct ssu_mod_range){800, 900, 4, 3, 2};
    assert(!ssu_mod_at(0, 400) && ssu_mod_at(390, 11) == 1);
    assert(!ssu_mod_at(639, 162) && !ssu_mod_at(640, 160) && ssu_mod_at(800, 1) == 2);
    assert(!ssu_mod_at(UINT64_MAX, 2));
    pthread_t thread;
    assert(!pthread_create(&thread, NULL, record, NULL));
    assert(!pthread_join(thread, NULL));
    const char *status = "10 frames presented, fight=0, shaders=1, textures=6988, private";
    struct ssu_pending *a = ssu_begin_read(1000, 420, 20);
    struct ssu_pending *b = ssu_begin_read(2000, 810, 40);
    assert(ssu_read_wait().count == 2 && ssu_read_wait().offset == 420);
    ssu_load_sample(status, 5000000000ull, capture);
    assert(pending == 1 && histories == 1 && fighter == 1);
    ssu_read_acquired(a);
    ssu_load_sample("310 frames presented, fight=0, textures=6988,", 10000000000ull, capture);
    assert(active == 1 && histories == 1 && fighter == 1);
    ssu_end_read(a);
    assert(ssu_read_wait().offset == 810);
    ssu_end_read(b);
    assert(!ssu_read_wait().count);
    for (int i=0;i<2;++i) ssu_load_sample("610 frames presented, fight=1,", 15000000000ull, capture);
    assert(starts == 1);
    for (int i=0;i<6;++i) ssu_load_sample(status, 20000000000ull+i*5000000000ull, capture);
    assert(ends == 1 && histories == 2);
    struct ssu_history h;
    assert(ssu_read_snapshot(&h) && h.completed == 2 && h.failures == 1);
    assert(h.last_mod.mod == 2 && h.last_fighter.mod == 1);
    ssu_mod_ranges[2] = (struct ssu_mod_range){910, 960, 25, 709, 1};
    ssu_mod_ranges[3] = (struct ssu_mod_range){970, 990, 64, 710, 1};
    ssu_mod_ranges[4] = (struct ssu_mod_range){990, 1010, 2, 711, 1};
    ssu_mod_count = 5;
    ssu_record_read(120, 400, 590, 1);
    assert(ssu_read_snapshot(&h) && h.multi_reads == 1);
    assert(h.last_mod.mod == 2 && h.last_fighter.mod == 1);
    assert(h.fighter_reads[24] == 2 && h.fighter_reads[63] == 1 && h.fighter_reads[1] == 0);
    struct ssu_pending *all[SSU_READ_SLOTS];
    for (unsigned i=0; i<SSU_READ_SLOTS; ++i)
        assert((all[i] = ssu_begin_read(i+1, i, 128)));
    assert(!ssu_begin_read(1000,1,2) && ssu_read_wait().overflow == 1);
    for (unsigned i=0; i<SSU_READ_SLOTS; ++i) ssu_end_read(all[i]);
    assert(!ssu_read_wait().count);
    return 0;
}
""", text=True, check=True)
        subprocess.run([exe], check=True, timeout=10)

    def test_shared_stage_data_keeps_distinct_regions_and_marks_the_overlap(self):
        ranges = [(80, 90, 4), (20, 30, 2), (0, 40, 1), (0, 40, 1), (25, 50, 3)]
        (self.root / "applied.json").write_text(json.dumps({"stage_ranges":ranges}))
        self.assertEqual(service_mods._read_stage_ranges(self.root, 100),
                         ((0, 20, 1), (20, 40, 5), (40, 50, 3), (80, 90, 4)))

    def test_diagnostics_label_stored_ranges_without_retaining_filenames(self):
        src = self.root/"resource"
        src.write_bytes(b"good")
        names = [p + "private" for p in mods.STAGE_PATHS] + ["other/resource"]
        chosen = {name:(name, str(src), "demo") for name in names}
        spans = []
        with patch.object(mods, "romfs_entries", return_value=[("data.arc", 1000, 1024)]), \
                patch.object(mods, "Arc") as archive, patch.object(mods, "close_image"):
            archive.return_value.get.return_value = b"good"
            archive.return_value.locate_hash.side_effect = [(n*8,3,4,True) for n in range(4)]
            count = mods.check("test", chosen, {}, {}, SimpleNamespace(work=self.root), lambda _: Mock(),
                               verify_stages=True, stage_ranges=spans)
        self.assertEqual(count, 4)
        self.assertEqual(spans, [[1000+n*8,1003+n*8,n+1] for n in range(4)])
        path = self.root/"applied.json"
        self.assertEqual(service_mods._read_stage_ranges(self.root, 2000), ())
        path.write_text(json.dumps({"stage_ranges":[spans[0],*spans]}))
        self.assertEqual(service_mods._read_stage_ranges(self.root, 2000), tuple(map(tuple, spans)))
        self.assertEqual(service_mods._read_stage_ranges(self.root, 1001), ())
        for bad in ([[1, 7, 5]], [[-1, 8, 1]], [[0, 1, "private"]], 5, [None], [[0,1,2]]*8193):
            path.write_text(json.dumps({"stage_ranges":bad}))
            self.assertEqual(service_mods._read_stage_ranges(self.root, 2000), ())

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "Linux C compiler required")
    def test_resource_history_boundaries_and_stop_on_another_worker(self):
        exe = str(self.root/"read_trace")
        subprocess.run([os.environ.get("CC","cc"), "-std=c11", "-O2", "-Wall", "-Werror", "-pthread",
                        "-I", str(TOOLS/"ps5/launcher"), "-x", "c", "-", "-o", exe],
                       input=r"""
#include <assert.h>
#include <pthread.h>
#include "resource_trace.h"
static void *worker(void *unused) {
    assert(!ssu_worker_last.time);
    for (int i=1; i<=20; ++i) ssu_record_read(100+i, 500+i, 20, i!=20);
    assert(!ssu_worker_last.ok);
    return NULL;
}
int main(void) {
    struct ssu_history h;
    assert(!ssu_stage_kind(0, 200));
    ssu_ranges[0]=(struct ssu_stage_range){100,140,1};
    ssu_ranges[1]=(struct ssu_stage_range){160,190,2};
    ssu_range_count=2;
    assert(!ssu_stage_kind(0,100) && !ssu_stage_kind(100,0));
    assert(ssu_stage_kind(0,101)==1 && ssu_stage_kind(139,1)==1);
    assert(!ssu_stage_kind(140,20) && ssu_stage_kind(140,21)==2);
    assert(ssu_stage_kind(100,61)==SSU_STAGE_MIXED);
    assert(ssu_stage_kind(100,60)==1);
    assert(!ssu_stage_kind(UINT64_MAX,2));
    ssu_record_read(96,100,61,1);
    ssu_record_read(98,130,3,1);
    ssu_record_read(99,170,1,1);
    pthread_t other;
    assert(!pthread_create(&other,NULL,worker,NULL));
    assert(!pthread_join(other,NULL));
    assert(ssu_worker_last.offset==170 && ssu_worker_last.ok);
    assert(ssu_read_snapshot(&h) && h.count==SSU_READ_HISTORY);
    assert(h.reads[h.next].offset==509 && h.last_stage.kind==2);
    assert(h.stage_reads[1]==1 && h.stage_reads[2]==1 && h.stage_reads[SSU_STAGE_MIXED]==1);
    assert(h.last_stage_file.offset==130 && h.last_stage_file.time==98);
    assert(!h.reads[(h.next+SSU_READ_HISTORY-1)%SSU_READ_HISTORY].ok);
    atomic_flag_test_and_set(&ssu_trace_busy);
    assert(!ssu_read_snapshot(&h));
    return 0;
}
""", text=True, check=True)
        subprocess.run([exe],check=True,timeout=10)

    def test_two_and_three_digit_costumes_keep_the_fighter_template_and_separator(self):
        t = self.table()
        t.dir_names = {}
        stock = {mods.hash40(name): i for i, name in enumerate((
            "fighter/luigi/c00", "fighter/example/c00", "fighter/example/c00/camera",
            "fighter/example/result/c00", "fighter/example/kirbycopy/c00"))}
        t.dir_index = stock.get
        for slot in ("95", "120", "127"):
            self.assertEqual(t.like_dir("fighter/example/c" + slot), 1)
            self.assertEqual(t.like_dir("fighter/example/c" + slot + "/camera"), 2)
            self.assertEqual(t.like_dir("fighter/example/result/c" + slot), 3)
            self.assertEqual(t.like_dir("fighter/example/kirbycopy/c" + slot), 4)
        self.assertEqual(t.like_dir("fighter/example/c120_old"), 0)

    def test_extra_slot_shares_only_existing_unambiguous_content(self):
        t = self.table()
        h = mods.hash40
        d = 9
        t.dir_names_new = {d: "fighter/test/c121"}
        t.new_dirs = {d: 2}
        t.shares, t.texture_names, t.listed, t.listed_in = {}, {}, {}, {}
        t.dir_index = lambda key: d
        def p(slot, file):
            return "fighter/test/model/body/c" + slot + "/" + file
        def decl(slot, name):
            return p(slot, name + ".nutexb")
        names = ["real", "shared", "ambiguous", "mapped", "fx_nor_trans"]
        files = [decl(slot, name) for slot in ("120", "121") for name in names]
        files += [decl("122", "ambiguous"), decl("121", "absent"), decl("121", "loop")]
        pairs = {decl("120", "real"): [decl("121", "real")],
                 decl("122", "mapped"): [decl("121", "mapped")],
                 decl("121", "loop"): [decl("121", "loop")],
                 decl("120", "fx_trans_nor"): [decl("121", "fx_trans_nor")]}
        t.use_config({"share-to-added": pairs, "new-dir-files": {"fighter/test/c121": files}})
        t.path_index_of = {h(decl("00", "loop")): 1}.get
        supplied = {h(decl("120", n)) for n in names} | {h(decl("122", "ambiguous"))}
        t._repair_slot_shares(supplied)
        self.assertEqual(t.shares[h(decl("121", "shared"))][1], h(decl("120", "shared")))
        self.assertEqual(t.shares[h(decl("121", "fx_nor_trans"))][1], h(decl("120", "fx_nor_trans")))
        self.assertNotIn(h(decl("121", "fx_trans_nor")), t.shares)
        self.assertNotIn(h(decl("121", "ambiguous")), t.shares)
        self.assertNotIn(h(decl("121", "absent")), t.shares)
        self.assertEqual(t.shares[h(decl("121", "mapped"))][1], h(decl("122", "mapped")))
        self.assertEqual(t.shares[h(decl("121", "loop"))][1], h(decl("00", "loop")))

    def test_upgrade_rebuilds_active_mod_config_once_before_play(self):
        key = "3-2-" + "a"*32
        book = dict(enabled=[key], installed={key: dict(folders=["000"])}, generation="set-5",
                    stage_layout=service_mods.STAGE_LAYOUT, roster_layout=service_mods.ROSTER_LAYOUT)
        folder = self.root / "files" / key / "000"
        folder.mkdir(parents=True)
        (folder / "config.json").write_text("{}")
        with patch.object(service_mods, "ROOT", str(self.root)), patch.object(service_mods, "state", return_value=book), \
                patch.object(service_mods, "apply_enabled") as apply, patch.dict(os.environ, OPENSMASH_SESSION_MODE="online"):
            service_mods.refresh_stage_layout(Mock())
            apply.assert_not_called()
            os.environ["OPENSMASH_SESSION_MODE"] = "local"
            service_mods.refresh_stage_layout(Mock())
            apply.assert_called_once_with(book, [key], at_start=True)
            book["resource_layout"] = service_mods.RESOURCE_LAYOUT
            service_mods.refresh_stage_layout(Mock())
            self.assertEqual(apply.call_count, 1)

    def test_only_active_old_stage_selections_upgrade(self):
        key = "1-3-" + "a"*32
        book = dict(enabled=[key], installed={key: dict(folders=["000"])}, generation="set-5", stage_layout=2)
        with patch.object(service_mods, "ROOT", str(self.root)), patch.object(service_mods, "state", return_value=book), \
                patch.object(service_mods, "apply_enabled") as apply, patch.dict(os.environ, OPENSMASH_SESSION_MODE="local"):
            native = Mock()
            service_mods.refresh_stage_layout(native)
            apply.assert_not_called()
            (self.root/"files"/key/"000"/"stage").mkdir(parents=True)
            service_mods.refresh_stage_layout(native)
            apply.assert_called_once_with(book, [key], at_start=True)
            book["stage_layout"] = service_mods.STAGE_LAYOUT
            service_mods.refresh_stage_layout(native)
            self.assertEqual(apply.call_count, 1)

    def test_existing_fighter_only_install_updates_resource_index_once(self):
        key = "1-2-" + "c"*32
        book = dict(enabled=[key], installed={key: dict(folders=["000"])}, generation="set-7",
                    stage_layout=service_mods.STAGE_LAYOUT, resource_layout=1,
                    roster_layout=service_mods.ROSTER_LAYOUT, stream_layout=service_mods.STREAM_LAYOUT)
        (self.root/"files"/key/"000"/"fighter"/"demo").mkdir(parents=True)
        with patch.object(service_mods, "ROOT", str(self.root)), patch.object(service_mods, "state", return_value=book), \
                patch.object(service_mods, "apply_enabled") as apply, patch.dict(os.environ, OPENSMASH_SESSION_MODE="local"):
            native = Mock()
            service_mods.refresh_stage_layout(native)
            apply.assert_called_once_with(book, [key], at_start=True)
            book["resource_layout"] = service_mods.RESOURCE_LAYOUT
            service_mods.refresh_stage_layout(native)
            self.assertEqual(apply.call_count, 1)
