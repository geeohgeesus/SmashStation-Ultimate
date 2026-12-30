"""Synthetic call names and silent buffers, independent of any game dump."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock
import os
import struct
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path[:0] = [str(TOOLS), str(TOOLS/"ps5/launcher")]
import announcer_check as vc
import launch_io
import prc
import service_mods


def idsp(hz=48000, channels=1):
    data = bytearray(256 + channels * 16)
    struct.pack_into(">4sIIII", data, 0, b"IDSP", 0, channels, hz, 28)
    struct.pack_into(">II", data, 40, 256, 16)
    return bytes(data)


def fixture():
    name = "vc_narration_characall_one"
    label = name.encode()+b"\0"
    payload = idsp()
    audio = vc._container({
        b"INDX":vc.U32.pack(1), b"TNID":vc.U32.pack(0), b"NMOF":vc.U32.pack(72),
        b"ADOF":vc.PAIR.pack(128, len(payload)), b"TNNM":label.ljust(32, b"\0"),
        b"JUNK":b"", b"PACK":payload}, b"AUDI")
    row = bytes(12)+bytes([len(label)])+label
    row += bytes(-len(row) % 4)+bytes(292)
    bank = vc._container({b"TOC ":bytes(36), b"BINF":vc.U32.pack(201),
                          b"TONE":vc.U32.pack(1)+vc.PAIR.pack(12,len(row))+row,
                          b"JUNK":b"", b"PACK":bytes(16)}, b"BANK")
    labels = struct.pack("<4sIIQII",b"SLI\0",1,1,prc.hash40(name),201,0)
    return audio,bank,labels


class Narration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.name = "vc_narration_characall_future_09"
        self.clip = idsp(44100,2)
        self.files = {}
        for i,(prefix,raw) in enumerate([("vc_narration/",idsp()),("sound/bank/narration/",self.clip)]):
            src = self.root/str(i)
            src.write_bytes(raw)
            path = prefix+self.name+".idsp"
            self.files[path] = (path,str(src),str(i))
        self.data = fixture()
        def replace(f,i,data):
            self.table.replaced[f][i] = (data,len(data),0)
        self.table = SimpleNamespace(region_targets=lambda key:[(0,5,{"jp_ja"}),(1,vc.TARGETS.index(key),{"us_en"})],
            replaced={1:{i:(data,len(data),0) for i,data in enumerate(self.data)}},
            replace=replace, packs=None)
        self.messages = []

    def merge(self):
        return vc.merge(self.table,self.files,[],["0","1"],self.messages.append)

    def test_first_apply_and_repeat_with_legacy_and_standard_paths(self):
        out, items = self.merge()
        self.assertEqual(items, [list(self.files.values())[1]])
        self.assertEqual(vc.names(out[vc.AUDIO])[self.name],1)
        a = vc._chunks(out[vc.AUDIO],b"AUDI")
        for i,clip in enumerate([idsp(),self.clip]):
            p,n = vc.PAIR.unpack_from(a[b"ADOF"],i*8)
            self.assertEqual(p%16,0)
            self.assertEqual(out[vc.AUDIO][p:p+n],clip)
        bank,keys,tones = vc._tone_rows(vc._chunks(out[vc.BANK],b"BANK"))
        self.assertEqual((bank,keys[1]),(201,self.name))
        self.assertEqual(struct.unpack_from("<III",tones[1],len(tones[1])-104),(44100,2,28))
        self.assertIn((prc.hash40(self.name),201,1),vc.LABEL.iter_unpack(out[vc.SLI][12:]))
        self.assertEqual(self.merge(),({},[]))
        self.assertNotIn(0,self.table.replaced)
        self.assertEqual(vc._references(self.files,[dict(kind="ui_chara_db",
            set={hex(prc.hash40("characall_label_c05")):["hash40",hex(prc.hash40(self.name))]})])[1],{self.name})

    def test_missing_invalid_or_oversized_does_not_replace_tables(self):
        for data in [b"IDSP", bytes(2*1024*1024+1), None]:
            p = self.root/"1"
            if data is None:
                p.unlink()
            else:
                p.write_bytes(data)
            self.assertEqual(self.merge(),({},[]))
        for msg in self.messages:
            self.assertEqual(launch_io.diagnostic(msg),msg)
            self.assertIsNone(launch_io.diagnostic(msg+" unknown"))

    def test_partial_label_does_not_overwrite_original(self):
        a,b,s = self.data
        first = next(vc.LABEL.iter_unpack(s[12:]))
        q = [first,(prc.hash40(self.name),202,0)]
        s = s[:8]+vc.U32.pack(2)+b"".join(vc.LABEL.pack(*e) for e in sorted(q))
        self.assertEqual(vc._link(a,b,s,[(self.name,self.clip)]),({},[]))
        with self.assertRaises(ValueError):
            vc._link(a,b[:-8],s,[(self.name,self.clip)])

    def test_packing_failure_rolls_back_all_three(self):
        real = self.table.replace
        def fail(f,i,data):
            real(f,i,data)
            if i==1:
                raise OSError("write failed")
        self.table.replace = fail
        with self.assertRaises(OSError):
            self.merge()
        self.assertEqual(tuple(vc._resource(self.table,k) for k in vc.TARGETS),self.data)

    def test_upgrade_only_once_for_selected_folders(self):
        key = "17-23-"+"a"*32
        book = dict(enabled=[key], installed={key:dict(folders=["000"])},
                    stage_layout=service_mods.STAGE_LAYOUT, roster_layout=service_mods.ROSTER_LAYOUT,
                    resource_layout=service_mods.RESOURCE_LAYOUT, stream_layout=service_mods.STREAM_LAYOUT)
        folder = self.root/"files"/key/"000"/"vc_narration"
        folder.mkdir(parents=True)
        with patch.object(service_mods,"ROOT",str(self.root)), patch.object(service_mods,"state",return_value=book), \
                patch.object(service_mods,"apply_enabled") as update, patch.dict(os.environ,OPENSMASH_SESSION_MODE="local"):
            service_mods.refresh_stage_layout(Mock())
            update.assert_not_called()
            (folder/(self.name+".idsp")).write_bytes(self.clip)
            service_mods.refresh_stage_layout(Mock())
            update.assert_called_once_with(book,book["enabled"],at_start=True)
            book["announcer_layout"]=service_mods.ANNOUNCER_LAYOUT
            service_mods.refresh_stage_layout(Mock())
            self.assertEqual(update.call_count,1)
