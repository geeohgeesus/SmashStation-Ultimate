"""Offline interoperability fixtures for the console mod library, HDR modes and Skyline."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

PS5 = Path(__file__).resolve().parents[1] / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent)]
import hdr_console as hdr
import hdr_motion
import mod_compat as compat
import mod_library as library
import mods
import service_mods as service
import skyline_callbacks as callbacks

A = "9-20-" + "a" * 32
B = "8-11-" + "b" * 32
C = "9-25-" + "c" * 32
ORDER = [A + "/001", B + "/000", A + "/000"]


def publish(book, enabled, progress=None):
    book["enabled"] = list(enabled)
    service.save(book)


def record(name, leaves):
    return {"title": name, "file": name + ".zip", "folders": list(leaves), "leaves": leaves}


class Workspace(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(service, "ROOT", str(self.root)))
        self.book = {"installed": {A: record("Pack", {"000": "Red", "001": "Blue"}),
                                   B: record("Other", {"000": "x"})},
                     "enabled": [A, B], "folder_order": list(ORDER), "generation": "set-20"}
        service.save(self.book)

    def test_sort_required_first_keeps_variants_disabled_slots_and_unrelated_order(self):
        book = self.book
        d = "14-13-" + "d"*32
        book["installed"][d] = record("Separate", {"000":"Single"})
        book["enabled"].append(d)
        book["folder_order"].insert(1, d+"/000")
        book["installed"][A]["selected_folders"] = ["001"]
        service.save(book)
        deps = {9:[(0,"Other",8),(1,"Optional",45),(0,"Skyline","runtime")],8:[],14:[]}
        order, moves, issues, notes = library.order_plan(book, deps)
        self.assertEqual(order, [B+"/000",d+"/000",A+"/001",A+"/000"])
        self.assertEqual((moves, issues, notes), (["Other before Pack"], [], []))
        self.assertEqual(book, service.state())
        with patch.object(service, "apply_enabled", publish):
            library.save_order(book, order)
        after = service.state()
        self.assertEqual(set(after["enabled"]), {A,B,d})
        self.assertEqual(after["installed"][A]["selected_folders"], ["001"])
        self.assertEqual(library.order_plan(after, deps), (order, [], [], []))
        with self.assertRaisesRegex(ValueError, "changed"):
            library.save_order(book, order)

    def test_sort_cycle_does_not_block_independent_chain(self):
        d, e, f = [str(i)+"-11-"+ch*32 for i,ch in zip((11,12,13),"def")]
        for k in (d,e,f):
            self.book["installed"][k] = record(k[:2], {"000":"Single"})
            self.book["enabled"].append(k)
            self.book["folder_order"].append(k+"/000")
        rules = {8:[(0,"Pack",9)],9:[(0,"Other",8)],11:[(0,"12",12)],12:[(0,"13",13)],13:[]}
        order, moves, issues, notes = library.order_plan(self.book,rules)
        self.assertEqual(order, ORDER+[f+"/000",e+"/000",d+"/000"])
        self.assertEqual(len(moves),2)
        self.assertEqual(len(issues),1)
        self.assertIn("Circular", issues[0])
        self.assertEqual(notes, [])

    def test_sort_missing_ambiguous_and_optional_requirements(self):
        self.book["installed"][C] = record("Other Pack", {"000":"Single"})
        self.book["enabled"].append(C)
        self.book["folder_order"].append(C+"/000")
        rules = {8:[(0,"Pack",9),(0,"Missing",90),(1,"Option",91),
                    (0,"External",None),(0,"CSK","the_csk_collection")],9:[]}
        with patch("skyline_deps.available", return_value=set()):
            order, moves, issues, notes = library.order_plan(self.book, rules)
        self.assertEqual((order,moves), (self.book["folder_order"],[]))
        self.assertEqual(len(issues),3)
        for phrase in ("Multiple active","Missing","CSK"):
            self.assertIn(phrase, " ".join(issues))
        self.assertNotIn("Option"," ".join(issues))
        self.assertIn("External"," ".join(notes))

    def test_sort_disabled_provider_and_failed_apply_leave_selection_untouched(self):
        book = self.book
        book["enabled"] = [A]
        order, moves, issues, _ = library.order_plan(book, {9:[(0,"Other",8)]})
        self.assertEqual((order, moves), (ORDER,[]))
        self.assertIn("installed but off",issues[0])
        book["enabled"].append(B)
        with patch.object(service, "apply_enabled", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                library.save_order(book, [ORDER[1],ORDER[0],ORDER[2]])
        self.assertEqual(service.state(),book)

    def test_pc_list_round_trip_across_interleaved_variants(self):
        book = self.book
        book["installed"][A]["selected_folders"] = ["001"]
        service.save(book)
        path = Path(library.export_list())
        rows = library.read_list(path.name)
        expected = ["Pack - Blue", "Other", "Pack - Red"]
        self.assertEqual([r["name"] for r in rows], expected)
        self.assertEqual([r["enabled"] for r in rows], [True, True, False])
        self.assertNotIn(A, path.read_text())
        desktop = mods.Tree(str(self.root / "pc"))
        for name in expected:
            (Path(desktop.mods) / name).mkdir(parents=True)
        desktop.save({"order": expected[::-1], "mods": {r["name"]: {"enabled": True} for r in rows}})
        with patch.object(mods, "gamebanana_install", side_effect=AssertionError("unexpected download")):
            result = mods.import_list(desktop, str(path))
        self.assertEqual(result["already"], expected)
        self.assertEqual(desktop.load()["order"], expected)
        self.assertFalse(desktop.load()["mods"]["Pack - Red"]["enabled"])
        deskfile = path.with_name("pc.json")
        mods.export_list(desktop, deskfile)
        book["enabled"] = []
        book["folder_order"] = ORDER[::-1]
        service.save(book)
        with patch.object(service, "apply_enabled", publish):
            self.assertEqual(library.import_list(library.read_list("pc.json"), self.fail), (0, 3, []))
        final = service.state()
        self.assertEqual(final["folder_order"], ORDER)
        self.assertEqual(compat.ordered_folders(final, final["enabled"]), [(A, "001"), (B, "000")])

    def test_order_shared_between_conflicts_plugins_and_join(self):
        for i, sub in enumerate(ORDER):
            file = self.root / "files" / sub / "fighter/common/file.bin"
            file.parent.mkdir(parents=True)
            file.write_bytes(bytes([i]))
            k, s = sub.split("/")
            info = self.book["installed"][k]
            info["skyline"] = True
            info.setdefault("plugin_files", []).insert(0, ["gb_" + str(i % 2) * 64, s, "plugin.nro"])
        self.assertEqual(list(library.conflicts(self.book)), [
            ("fighter/common/file.bin", ["Pack - Blue", "Other", "Pack - Red"])])
        owners = compat.plugin_owners(self.book, [A, B])
        self.assertEqual([row[1:] for row in owners], [(A, "001"), (B, "000")])
        gen = self.root / "set-20"
        gen.mkdir()
        (gen / "applied.json").write_text(json.dumps({"mods": ORDER}))
        roots = service._net_roots(self.book)
        self.assertEqual([name for _, name in roots], ["Pack - Blue", "Other", "Pack - Red"])

    def test_toggling_does_not_promote_a_pack_or_change_the_winner(self):
        self.book.pop("folder_order")
        self.book["enabled"] = []
        service.save(self.book)
        with patch.object(service, "apply_enabled", side_effect=publish):
            for key, on in [(B, True), (A, True), (A, False), (A, True)]:
                service.enable(key, on)
            latest = service.state()
            self.assertEqual(latest["enabled"], [A, B])
            self.assertEqual(latest["folder_order"], [A + "/000", A + "/001", B + "/000"])
            latest["folder_order"] = ORDER
            service.save(latest)
            service.enable(A, False)
            service.enable(A, True)
        final = service.state()
        self.assertEqual(["/".join(pair) for pair in compat.ordered_folders(final, final["enabled"])], ORDER)

    def test_existing_activation_order_survives_first_edit(self):
        self.book.pop("folder_order")
        self.book["enabled"] = [B, A]
        service.save(self.book)
        with patch.object(service, "apply_enabled", side_effect=publish):
            service.enable(B, False)
            service.enable(B, True)
        self.assertEqual(service.state()["enabled"], [B, A])

    def test_no_unintended_replacement_on_cancel_or_changed_file(self):
        want = [{"name": "after", "gamebanana": 9, "file_id": 25, "md5": "c" * 32}]
        for result, exc in ((None, InterruptedError), (A, ValueError), (C[:-1] + "0", ValueError)):
            with self.assertRaises(exc):
                library.import_list(want, lambda *_: result)
            self.assertEqual(service.state(), self.book)
        with self.assertRaisesRegex(ValueError, "two versions"):
            library.import_list(want + [dict(want[0], md5="b" * 32)], self.fail)

    def test_unknown_variant_does_not_replace_a_known_one(self):
        with patch.object(service, "apply_enabled", publish):
            result = library.import_list([dict(name=n, gamebanana=9, file_id=20, enabled=False)
                                          for n in ("Pack - Red", "Unknown")], self.fail)
        self.assertEqual(result, (0, 1, ["Unknown"]))
        self.assertEqual(service.state()["installed"][A]["selected_folders"], ["001"])

    def test_catalog_updates_keep_selected_variant_and_previous_download(self):
        self.book["installed"][A]["selected_folders"] = ["001"]
        def lookup(mid):
            if mid == 8:
                raise OSError()
            return {"_aFiles": [{"_idRow": 25, "_tsDateAdded": 200, "_sFile": "Pack_v2.zip"},
                                {"_idRow": 20, "_tsDateAdded": 100, "_sFile": "Pack.zip"}]}
        updates, offline = library.updates(self.book, lookup)
        self.assertEqual((updates[0][0], updates[0][2]["_idRow"], offline), (A, 25, ["Other"]))
        self.book["installed"][C] = record("Pack", {"001": "Red", "000": "Blue"})
        service.save(self.book)
        with patch.object(service, "apply_enabled", publish):
            library.replace_version(A, C)
        updated = service.state()
        self.assertIn(A, updated["installed"])
        self.assertEqual(updated["enabled"], [C, B])
        self.assertEqual(updated["installed"][C]["selected_folders"], ["000"])

    def test_newest_file_does_not_turn_a_skin_into_a_fighter(self):
        def file(fid, name, when, **extra):
            return dict(_idRow=fid, _sFile=name, _tsDateAdded=when, **extra)
        skin = file(20, "shadow_c07.zip", "90")
        echo = file(29, "shadow_echo.rar", "108")
        update = file(26, "shadow_c07_v2.1.7z", "105")
        old = file(35, "shadow_old.zip", "133", _sDescription="(Outdated)")
        archived = file(36,"shadow.zip", "159", _bIsArchived=True)
        p = {"_aFiles": [skin, old, archived, file(42,"config.json",160),echo]}
        entry = dict(file="shadow_c07.zip")
        self.assertEqual(library.update_files(p,A,entry), [])
        p["_aFiles"].append(update)
        files = library.archives(p)
        self.assertEqual([f["_idRow"] for f in files],[29,26,20,35])
        self.assertEqual([f["_ssuRank"] for f in files],["Newest","","","Older"])
        self.assertEqual([f["_idRow"] for f in library.update_files(p,A,entry)], [26])
        self.assertNotIn("_ssuRank", echo)
        self.assertEqual(library.update_files({"_aFiles":[echo]}, A, dict(entry, uploaded=110)), [])

    def test_update_stops_at_unverified_newest_and_preserves_slots(self):
        self.book["installed"].pop(B)
        current = dict(_idRow=20,_sFile="Pack.zip",_tsDateAdded=100)
        latest = dict(_idRow=29,_sFile="Pack_v3.zip",_tsDateAdded=300,_sAvResult="unknown")
        page = {"_aFiles":[current,dict(_idRow=23,_sFile="Pack_v2.zip",_tsDateAdded=200),latest]}
        self.assertEqual(library.updates(self.book, lambda _:page), ([],["Pack"]))
        self.assertEqual(library.archives(page)[0]["_ssuRank"], "Unavailable")
        latest["_sAvResult"] = "clean"
        self.assertEqual([f["_idRow"] for _,_,f in library.updates(self.book, lambda _:page)[0]],[29])
        self.assertNotEqual(library._variant("Pack_p2_c01_v1.0.rar"),library._variant("Pack_p2_c02_v1.1.rar"))
        self.assertNotEqual(library._variant("Pack_p2_v1.0.rar"),library._variant("Pack_p1_v1.1.rar"))
        self.assertEqual(library.updates(self.book, lambda _:{"_aFiles":[dict(current,_bIsArchived=True)]}),
                         ([],["Pack"]))

    def test_obsolete_submissions_do_not_offer_clean_archives_as_updates(self):
        self.book["installed"].pop(B)
        page = dict(_bIsObsolete=True, _aFiles=[dict(_idRow=35, _tsDateAdded=200,
                    _sFile="Pack.zip", _sAvResult="clean")])
        self.assertEqual(library.archives(page)[0]["_ssuRank"], "Obsolete")
        self.assertEqual(library.updates(self.book, lambda _:page), ([], ["Pack"]))

    def test_newest_variant_precedes_revised_contents_at_old_id(self):
        prior = dict(_idRow=20, _sFile="Pack_v1.zip", _tsDateAdded=50, _sMd5Checksum="f"*32)
        later = dict(_idRow=30, _sFile="Pack_v2.zip", _tsDateAdded=80, _sMd5Checksum="b"*32)
        found = library.update_files({"_aFiles":[prior, later]}, A, dict(file="Pack_v1.zip"))
        self.assertEqual([f["_idRow"] for f in found], [30])

    def test_replaced_file_with_the_same_id_and_updated_checksum(self):
        f = dict(_idRow=20, _sFile="Pack.zip", _tsDateAdded=50, _sMd5Checksum="f"*32)
        self.book["installed"].pop(B)
        def lookup(_):
            return {"_aFiles":[f]}
        found, _ = library.updates(self.book, lookup)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][2]["_sMd5Checksum"], "f"*32)
        self.book["installed"]["9-20-" + "f"*32] = record("Pack", {"000":"Red"})
        self.assertEqual(library.updates(self.book, lookup), ([], []))

    def test_manifest_validation_before_download(self):
        folder = Path(library.list_dir())
        folder.mkdir()
        for field, value in (("enabled", 1), ("md5", "xyz"), ("gamebanana", "/private"), ("file_id", -9)):
            (folder / "bad.json").write_text(json.dumps({"format": mods.LIST_FORMAT, "version": 1,
                "mods": [{"name": "a", field: value}]}))
            with self.assertRaises(ValueError):
                library.read_list("bad.json")
        with self.assertRaises(ValueError):
            library.read_list("../library.json")

    def test_vanilla_and_hdr_restore_regular_mods_and_order(self):
        special = dict(record("HDR", {"000": "hdr"}), hdr=hdr.PIN["version"])
        with patch.object(service, "apply_enabled", publish), patch.object(hdr, "install", return_value=special):
            hdr.switch("vanilla", None)
            self.assertEqual(service.state()["enabled"], [])
            hdr.switch("hdr", None)
            current = service.state()
            self.assertEqual(current["enabled"], [hdr.KEY])
            self.assertEqual(service.folder_labels(current)[hdr.KEY, "000"], "hdr")
            self.assertNotIn(hdr.KEY + "/000", library.folder_rows(current))
            hdr.switch("combined", None)
            combined = service.state()
            self.assertEqual(combined["enabled"], [hdr.KEY, A, B])
            order = compat.ordered_folders(combined, combined["enabled"])
            self.assertEqual(["/".join(pair) for pair in order], [hdr.KEY + "/000", *ORDER])
            hdr.switch("regular", None)
        final = service.state()
        self.assertEqual(final["enabled"], [A, B])
        self.assertEqual(final["folder_order"], ORDER)
        self.assertNotIn(hdr.KEY, final["installed"])
        self.assertEqual(final["hdr_package"], special)

    def test_hdr_failed_apply_leaves_last_generation_published(self):
        with patch.object(service, "apply_enabled", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                hdr.switch("vanilla", None)
        self.assertEqual(service.state(), self.book)

    def test_hdr_download_checks_redirect_size_and_hash(self):
        body = b"local fixture"
        path = self.root / "download"
        path.write_bytes(body)
        native = Mock()
        native.file_sha256.return_value = hashlib.sha256(body).digest()
        with patch.dict(hdr.PACKAGE, size=len(body), sha256=hashlib.sha256(body).hexdigest()):
            success = (200, "", len(body), None)
            native.download.side_effect = [(302, "https://release-assets.githubusercontent.com/a", 0, None), success]
            hdr.fetch(str(path), native)
            for answer in ((302, "https://example.org/untrusted", 0, None), (200, "", len(body)-1, None), success):
                native.download.side_effect = [answer]
                native.file_sha256.return_value = bytes(32)
                with self.assertRaises(ValueError):
                    hdr.fetch(str(path), native)

    def test_hdr_real_layout_stages_and_folder_names(self):
        from test_ps5_services import sample_plugin
        import skyline_player
        archive = self.root / "hdr.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for i, p in enumerate(hdr.STAGES):
                z.writestr(hdr.PLUGIN_DIRS[0] + p, sample_plugin(i + 1))
            z.writestr("ultimate/mods/hdr/plugin.nro", sample_plugin(3))
            z.writestr("ultimate/stage-alts/a/stage.toml", b"stage")
            for name in hdr.FOLDERS:
                z.writestr("ultimate/mods/" + name + "/fighter/test/a.bin", b"mod")
            z.writestr(hdr.PLUGIN_DIRS[0] + "other.nro", b"not needed")
        hdr.extract(archive, str(self.root), None)
        self.assertFalse((self.root / "plugins/other.nro").exists())
        native = SimpleNamespace(sha256=lambda b: hashlib.sha256(b).digest())
        with patch.dict(sys.modules, _opensmash_io=native):
            info = hdr._pack(str(self.root), lambda _: None)
        dest = self.root / "files" / hdr.KEY
        dest.parent.mkdir()
        (self.root / "ready").rename(dest)
        book = dict(installed={hdr.KEY: info}, generation="set-1", enabled=[hdr.KEY], play_mode="hdr")
        self.assertEqual(list(service.folder_labels(book).values()), list(hdr.FOLDERS))
        paths = skyline_player.selected(book, str(self.root))
        self.assertEqual(len(paths), 3)
        self.assertEqual([Path(p).parent.name for n, p in paths], ["900", "900", "000"])
        self.assertEqual(len(compat.ordered_folders(book, book["enabled"])), 3)
        sky = self.root / "skyline"
        hdr.stage_sd(str(sky))
        f = sky / "sd/ultimate/stage-alts/a/stage.toml"
        self.assertEqual(f.read_bytes(), b"stage")
        f.write_bytes(b"custom")
        hdr.stage_sd(str(sky))
        self.assertEqual(f.read_bytes(), b"custom")

    def test_hdr_rejects_missing_resources_or_traversal(self):
        for i, extra in enumerate(("valid.bin", "../../outside")):
            archive = self.root / "broken.zip"
            with zipfile.ZipFile(archive, "w") as z:
                for name in hdr.STAGES:
                    z.writestr(hdr.PLUGIN_DIRS[1] + name, b"x")
                z.writestr("ultimate/mods/hdr/" + extra, b"x")
            with self.assertRaises(ValueError):
                hdr.extract(archive, str(self.root / str(i)), None)
        self.assertFalse((self.root / "outside").exists())

    def test_guest_placement_after_a_multi_slot_image_matches_desktop(self):
        from test_ps5_services import sample_plugin
        import struct
        import modcache
        import skyline_build as player
        from boot_layout import NRO_BASE, NRO_SLOT, NRO_LIMIT
        large = bytearray(sample_plugin())
        struct.pack_into("<I", large, 0x38, NRO_SLOT + 1)
        self.assertTrue(compat.check_guest(bytes(large)))
        base, rows = NRO_BASE, []
        for i, size in enumerate((NRO_SLOT, NRO_SLOT + 1, 4096, 2 * NRO_SLOT, 3 * NRO_SLOT + 100)):
            self.assertEqual(base, modcache.place("guest", size, rows))
            rows.append([str(i), hex(base), hex(base + size), ""])
            base = player._next_base(base, size)
        self.assertEqual(base, modcache.place("last", 100, rows))
        with self.assertRaises(ValueError):
            player._next_base(NRO_LIMIT - NRO_SLOT, NRO_SLOT + 1)
        with self.assertRaises(ValueError):
            player._next_base(NRO_BASE, compat.MAX_GUEST_IMAGE + 1)

    def test_motion_baker_uses_console_hash_and_writes_costumes(self):
        tree = mods.Tree(str(self.root))
        rel = Path("fighter/test/motion/body")
        folder = self.root / "mods/hdr" / rel
        (folder / "c08").mkdir(parents=True)
        (folder / "motion_patch.yaml").write_text("test_move:\n  game_script: game_example\n")
        original = hdr_motion.write(123, {})
        get = Mock(return_value=original)
        native = SimpleNamespace(sha256=lambda b: hashlib.sha256(b).digest())
        with patch.object(hdr_motion, "native", native):
            count = hdr_motion.bake(tree, hdr.FOLDERS, lambda _: None, get=get)
            self.assertEqual(count, 9)
            get.assert_called_once_with("fighter/test/motion/body/c00/motion_list.bin")
            for i in range(count):
                path = self.root / "mods/hdr-motion" / rel / ("c%02d" % i) / "motion_list.bin"
                key, rows = hdr_motion.read(path.read_bytes())
                self.assertEqual(key, 123)
                self.assertEqual(rows[hdr_motion.hash40("test_move")]["game_script"], hdr_motion.hash40("game_example"))
            self.assertTrue(hdr_motion.current(tree, hdr.FOLDERS))

    def test_gamebanana_accepts_large_verified_transfer(self):
        size = (1 << 30) + 234
        digest = "ab" * 16
        native = Mock()
        native.download.return_value = (200, None, size, bytes.fromhex(digest))
        item = {"_sDownloadUrl": "https://gamebanana.com/dl/1", "_nFilesize": size, "_sMd5Checksum": digest}
        with patch.dict(sys.modules, _opensmash_io=native):
            service.download(item, "unused")
            native.download.assert_called_once_with(item["_sDownloadUrl"], "unused", size)
            with self.assertRaises(ValueError):
                service.download(dict(item, _nFilesize=size + 1), "unused")

    def test_callback_cycle_reuses_original_input_and_checks_output(self):
        fake = SimpleNamespace(ROOT=str(self.root))
        self.enterContext(patch.dict(sys.modules, standalone=fake))
        self.enterContext(patch.object(callbacks, "_current", None))
        self.enterContext(patch.object(service, "_mounted_image", object()))
        old, new = str(self.root / "set-20"), str(self.root / "set-21")
        self.assertIsNone(callbacks.prepare(self.book, ["a"]))
        callbacks.arm(old)
        sky = Path(callbacks.directory())
        key = "0123456789"
        (sky / "callbacks.txt").write_text(key + " 40\n")
        src, dest = (sky / "arc" / (key + ext) for ext in (".in", ".out"))
        table = Mock(replaced={})
        table.original.return_value = b"initial"
        table.entry.side_effect = lambda name, *_: {"paths": (0,), "info_indices": (0, 0),
            "infos": (0, 0, 0, 0), "info_to_datas": (1, 2, 0)}[name]
        with patch("arc.data_arc_offset", return_value=0), patch.object(mods, "Arc"), patch.object(mods, "Table", return_value=table):
            callbacks.begin()
        self.assertEqual(src.read_bytes(), b"initial")
        dest.write_bytes(b"changed")
        callbacks.finish()
        receipt = callbacks.prepare(self.book, ["a"])
        self.assertTrue(callbacks.changed(receipt, old))
        self.assertIsNone(callbacks.prepare(dict(self.book, folder_order=ORDER[::-1]), ["a"]))
        self.assertIsNone(callbacks.prepare(self.book, ["b"]))
        self.assertEqual(receipt, callbacks.prepare(self.book, ["a"]))
        callbacks.stage(receipt, new)
        self.assertFalse(callbacks.changed(receipt, new))
        mods.plugin_file_callbacks(mods.Tree(new), table, lambda _: None)
        table.replace.assert_called_once_with(1, 2, b"changed")
        dest.write_bytes(b"corrupt")
        self.assertIsNone(callbacks.prepare(self.book, ["a"]))
        callbacks.arm(new)
        self.assertFalse(dest.exists())
        self.assertEqual(src.read_bytes(), b"initial")
        with patch("arc.data_arc_offset", side_effect=AssertionError("would reapply the hook")):
            callbacks.begin()

    def test_invalid_callback_records_never_stage_paths(self):
        f = self.root / "callbacks.txt"
        for line in ("../outside 5", "0000000000 -1", "0000000000 0 0"):
            f.write_text(line)
            with self.assertRaises(ValueError):
                callbacks._records(str(self.root))


if __name__ == "__main__":
    unittest.main()
