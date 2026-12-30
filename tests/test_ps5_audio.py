"""Verify stream table edits using dummy data, including a regional movie."""
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path[:0] = [str(TOOLS), str(TOOLS / "ps5/launcher")]
import mods
import service_mods
from arc_index import ArcIndex, hash40


ROOT = "stream:/sound/bgm/"
SONG = ROOT + "bgm_test.nus3audio"
BANK = ROOT + "bgm_test.nus3bank"
ORIGINAL = ROOT + "bgm_old.nus3audio"
MOVIE = "stream:/movie/intro.webm"


def fixture():
    header = bytearray(0x58)
    header += struct.pack("<4I", 2, 2, 6, 3)
    header += struct.pack("<QI", hash40("bgm") | (1 << 40), 0)
    header += struct.pack("<QI", hash40("movie") | (1 << 40), 1)
    ids = (hash40(ORIGINAL), hash40(MOVIE) | (1 << 40))
    header += mods.sorted_hashes(struct.pack("<QQ", *ids))
    header += struct.pack("<QIQI", ids[0], 0, ids[1], 2)
    header += struct.pack("<6I", 0, 1, 1, 2, 1, 2)
    header += struct.pack("<6Q", 100, 512, 101, 1024, 102, 2048)
    header += struct.pack("<4I", 0, 1, 0, 0)
    struct.pack_into("<I", header, 0, len(header))
    return ArcIndex(bytes(header), 0)


class MusicStreams(unittest.TestCase):
    def setUp(self):
        self.base = fixture()
        self.table = mods.Table(self.base)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = self.root/"stream;"/"sound"/"bgm"
        folder.mkdir(parents=True)
        for name, tag in ((SONG, b"AUDI"), (BANK, b"BANK")):
            (folder/name.split("/")[-1]).write_bytes(b"NUS3" + struct.pack("<I", 8) + tag + bytes(4))
        self.chosen = {p: (p, src, "test") for p, src in mods.mod_files(self.root)}
        self.data = bytearray(4096)

    def place(self, data, align):
        self.data.extend(bytes(-len(self.data) % align))
        pos = len(self.data)
        self.data.extend(data)
        return pos

    def test_music_roundtrip_preserves_movie_variants_and_replacements(self):
        self.assertEqual(self.table.to_bytes(), self.base.t)
        self.assertEqual(set(self.chosen), {SONG, BANK})
        self.assertIsNone(self.table.stream_targets(SONG))
        for path in (SONG, BANK):
            self.assertIsNone(self.table.add_bgm(path, self.chosen, self.place))
        self.table.put("stream_datas", 0, "<QQ", 90, 64)
        packed = self.table.to_bytes()
        self.assertEqual(self.table.to_bytes(), packed)
        idx = ArcIndex(packed, 0)
        rebuilt = mods.Table(idx)
        self.assertEqual(idx._entry("stream_datas", 0, "<QQ"), (90, 64))
        self.assertEqual(rebuilt.stream_targets(ORIGINAL), [0])
        self.assertEqual(rebuilt.stream_targets(MOVIE), [1, 2])
        self.assertEqual(rebuilt.stream_targets(SONG), [3])
        self.assertEqual(rebuilt.stream_targets(BANK), [4])
        self.assertEqual(struct.unpack_from("<QI", packed, 0x58+28), (hash40("movie") | (1 << 40), 3))
        self.assertEqual(packed[idx.bucket_table-8:], self.base.t[self.base.bucket_table-8:])
        idx.read = lambda offset, n: self.data[offset:offset+n]
        sources = [(p, src) for p, src, _ in self.chosen.values()]
        mods.check_bgm(idx, sources)
        self.data[-1] ^= 1
        with self.assertRaisesRegex(mods.Error, "data check failed"):
            mods.check_bgm(idx, sources)
        damaged = bytearray(packed)
        struct.pack_into("<Q", damaged, idx.tab["stream_hash_to_entry"][0], 0)
        idx.t = damaged
        with self.assertRaisesRegex(mods.Error, "index check failed"):
            mods.check_bgm(idx, sources)

    def test_bad_pair_leaves_no_partial_stream(self):
        self.assertEqual(self.table.add_bgm(SONG, {SONG:self.chosen[SONG]}, self.place), "stream_pair")
        for bad in (b"bad bank", Path(self.chosen[SONG][1]).read_bytes(), b"NUS3"+bytes([50,0,0,0])+b"BANK"):
            Path(self.chosen[BANK][1]).write_bytes(bad)
            for path in (BANK, SONG):
                self.assertEqual(self.table.add_bgm(path, self.chosen, self.place), "stream_format")
        self.assertEqual(self.table.add_bgm("stream:/unknown", {}, self.place), "stream")
        self.assertEqual(self.table.to_bytes(), self.base.t)
        self.assertEqual(len(self.data), 4096)

    def test_audio_upgrade_runs_once_for_active_folder(self):
        key = "3-2-" + "a"*32
        book = dict(enabled=[key], installed={key:dict(folders=["000"])}, generation="set-5",
                    stage_layout=service_mods.STAGE_LAYOUT, roster_layout=service_mods.ROSTER_LAYOUT,
                    resource_layout=service_mods.RESOURCE_LAYOUT)
        folder = self.root/"files"/key/"000"
        folder.mkdir(parents=True)
        with patch.object(service_mods, "ROOT", str(self.root)), patch.object(service_mods, "state", return_value=book), \
                patch.object(service_mods, "apply_enabled") as apply, patch.dict(os.environ, OPENSMASH_SESSION_MODE="local"):
            service_mods.refresh_stage_layout(Mock())
            apply.assert_not_called()
            (self.root/"stream;").rename(folder/"stream;")
            report = self.root/"set-5"/"applied.json"
            report.parent.mkdir()
            report.write_text('{"skipped":{}}')
            service_mods.refresh_stage_layout(Mock())
            apply.assert_not_called()
            report.write_text('{"skipped":{"test":["stream:/sound/bgm/bgm_test.nus3audio"]}}')
            service_mods.refresh_stage_layout(Mock())
            apply.assert_called_once_with(book, [key], at_start=True)
            book["stream_layout"] = service_mods.STREAM_LAYOUT
            service_mods.refresh_stage_layout(Mock())
            self.assertEqual(apply.call_count, 1)
