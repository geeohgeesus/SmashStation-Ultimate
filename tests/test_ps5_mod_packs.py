"""Incremental resource builds exercised without a game or console."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path[:0] = [str(TOOLS/"ps5"/"launcher"), str(TOOLS/"ps5"), str(TOOLS)]
import launch_io
import mod_packs as packs
import mods
import nca
import service_mods


class IncrementalTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = self.root / packs.STORE
        self.logs = []

    def begin(self, name, *before):
        (self.root/name).mkdir()
        return packs.Writer(str(self.root), name, before)

    def finish(self, writer):
        writer.finish(self.logs.append)
        self.assertEqual(launch_io.diagnostic(self.logs[-1]), self.logs[-1])

    def test_toggle_reorder_content_change_and_codec_change(self):
        codec = Mock(side_effect=lambda raw: raw[::-1])
        def run(name, before, items):
            w = self.begin(name, *before)
            placed = []
            for data, mode in items:
                resource = w.encode(data, mode, codec)
                self.assertEqual(w.payload(resource), data[::-1])
                placed.append(w.place(resource))
            self.finish(w)
            return w, placed
        a, b = (b"AAA", "game"), (b"BB", "game")
        one, _ = run("set-1", [], [a])
        two, _ = run("set-2", ["set-1"], [a,b])
        three, loc = run("set-3", ["set-2","set-1"], [b,a])
        four, _ = run("set-4", ["set-3"], [b])
        self.assertEqual([w.misses for w in (one,two,three,four)], [1,1,0,0])
        self.assertEqual([w.written for w in (one,two,three,four)], [3,2,0,0])
        self.assertEqual(len(set(loc)), 2)
        self.assertEqual(codec.call_count, 2)
        five, _ = run("set-5", ["set-4","set-1"], [(b"BBB","game"),(b"BB","stage"),a])
        self.assertEqual((five.misses, five.hits), (2,1))
        self.assertEqual(codec.call_count, 4)
        self.assertIsNone(launch_io.diagnostic(self.logs[-1]+" private-name"))

    def test_duplicates_share_physical_bytes_and_preserve_logical_order(self):
        w = self.begin("set-1")
        data = [b"abc", b"defg", b"abc"]
        locs = [w.place(w.encode(value, "raw", None)) for value in data]
        self.finish(w)
        self.assertEqual((w.misses, w.disk_bytes), (2,32))
        self.assertEqual(locs, [(2,0),(2,16),(2,0)])
        refs = [(i*16, offset, 16, layer) for i,(layer,offset) in enumerate(locs)]
        base = [(0,0,0)]
        spans, physical = mods._overlay_extents(base, 16, 16, 16, 64, 1, 0, refs, True)
        self.assertEqual((spans,physical), ([(16,48,2,0),(48,64,2,0)],0))
        entries = [(0,0,0),(4,1,0),(8,nca.LAYER_ZERO,0),(16,2,0),(48,2,0)]
        folder = self.root/"set-1"
        (folder/"overlay.bin").write_bytes(b"head")
        nca.write_layers(folder/mods.MODDED_MAP, 64, entries)
        view = service_mods.ModImage(SimpleNamespace(read=lambda pos,n: b"base"[pos:pos+n]), str(folder))
        try:
            expected = b"basehead"+bytes(8)+b"".join(v.ljust(16,b"\0") for v in data)
            self.assertEqual(view.read(0,64), expected)
            self.assertEqual(view.read(2,58), expected[2:60])
        finally:
            view.close()
        self.assertFalse(view.packs.handles)

    def test_corrupt_data_or_index_falls_back_to_new_bytes(self):
        a = self.begin("set-1")
        a.place(a.encode(b"asset","raw",None))
        self.finish(a)
        Path(a.created[0]).write_bytes(b"wrong"+bytes(11))
        b = self.begin("set-2","set-1")
        b.place(b.encode(b"asset","raw",None))
        self.finish(b)
        self.assertEqual((b.hits,b.misses), (0,1))
        (self.root/"set-2"/packs.INDEX).write_bytes(b"partial")
        c = self.begin("set-3","set-2")
        c.place(c.encode(b"asset","raw",None))
        self.finish(c)
        self.assertEqual(c.misses,1)
        packs.collect(str(self.root),["set-2"])
        self.assertTrue(all(Path(w.created[0]).exists() for w in (a,b,c)))
        with self.assertRaises(ValueError):
            packs.Reader(str(self.root/"set-2"), [(0,2,0)], 5)

    def test_legacy_selection_and_incomplete_maps_are_safe(self):
        legacy = self.root/"set-7"
        legacy.mkdir()
        (legacy/"overlay.bin").write_bytes(b"legacy")
        layer = legacy/mods.MODDED_MAP
        nca.write_layers(layer, 6, [(0,1,0)])
        image = service_mods.ModImage(None, str(legacy))
        try:
            self.assertEqual(image.read(0,6), b"legacy")
        finally:
            image.close()
        w = self.begin("set-8","set-7")
        w.place(w.encode(b"old","raw",None))
        self.finish(w)
        path = Path(w.created[0])
        for damaged in (b"short",nca.LAYER_MAGIC):
            layer.write_bytes(damaged)
            packs.collect(str(self.root),["set-7"])
            self.assertTrue(path.exists())
        nca.write_layers(layer, 6, [(0,2,0)])
        packs.collect(str(self.root),["set-7"])
        self.assertTrue(path.exists())
        nca.write_layers(layer, 6, [(0,1,0)])
        packs.collect(str(self.root),["set-7"])
        self.assertFalse(path.exists())

    def test_mounted_pending_and_failed_apply_lifetimes(self):
        a = self.begin("set-1")
        a.place(a.encode(b"mounted","raw",None))
        self.finish(a)
        b = self.begin("set-2","set-1")
        b.place(b.encode(b"next","raw",None))
        self.finish(b)
        c = self.begin("set-3","set-2","set-1")
        for data in [b"mounted",b"next",b"uncommitted"]:
            c.place(c.encode(data,"raw",None))
        self.finish(c)
        self.assertEqual(c.hits,2)
        c.discard()
        self.assertFalse(Path(c.created[0]).exists())
        (self.store/"user.bin").write_bytes(b"mine")
        packs.collect(str(self.root),["set-1","set-2"])
        self.assertTrue(Path(a.created[0]).exists() and Path(b.created[0]).exists())
        packs.collect(str(self.root),["set-2"])
        self.assertFalse(Path(a.created[0]).exists())
        self.assertTrue(Path(b.created[0]).exists())
        self.assertEqual((self.store/"user.bin").read_bytes(), b"mine")

    def test_reader_limits_handles_and_validates_all_pack_ranges(self):
        w = self.begin("set-1")
        with patch.object(packs, "PACK_SIZE", 16):
            for i in range(12):
                w.place(w.encode(bytes([i])*17, "raw", None))
        self.finish(w)
        folder = str(self.root/"set-1")
        r = packs.Reader(folder,[(32*i,i+2,0) for i in range(12)],384)
        try:
            for i in [*range(12),2,0]:
                self.assertEqual(r.read(i+2,15,4), bytes([i,i,0,0]))
                self.assertLessEqual(len(r.handles),8)
        finally:
            r.close()
        for bad in ([(0,14,0)], [(0,2,1)]):
            with self.assertRaises(ValueError):
                packs.Reader(folder,bad,32)

    def test_unchanged_indexes_are_not_compressed_or_rewritten(self):
        encode = Mock(side_effect=lambda raw: raw+b"!")
        for name,before in [("set-1",[]),("set-2",["set-1"])]:
            w = self.begin(name,*before)
            w.place(w.encode(b"index","index",encode),separate=True)
            self.finish(w)
        self.assertEqual(encode.call_count,1)
        self.assertEqual((w.written,w.disk_bytes,w.hits),(0,0,1))

    def test_new_codec_version_invalidates_cache(self):
        a = self.begin("set-1")
        a.place(a.encode(b"original","game",None))
        self.finish(a)
        with patch.object(packs,"VERSION",packs.VERSION+1):
            b = self.begin("set-2","set-1")
            b.place(b.encode(b"original","game",None))
            self.finish(b)
        self.assertEqual(b.misses,1)
