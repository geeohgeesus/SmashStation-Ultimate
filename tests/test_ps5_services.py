"""PS5 in-game services, without a console, game assets, or a network."""
from contextlib import nullcontext
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

PS5 = Path(__file__).resolve().parents[1] / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent)]
import service_mods as mods


@unittest.skipUnless(sys.platform.startswith("linux") and platform.machine() == "x86_64"
                     and shutil.which("clang"), "Linux x64 clang required for the pthread harness")
class NativeServices(unittest.TestCase):
    def test_http_download_completion(self):
        with tempfile.TemporaryDirectory() as out:
            exe = Path(out) / "ps5downloadtest"
            subprocess.run(["clang", "-std=gnu11", "-pthread", "-Itools/ps5/launcher",
                            "tools/ps5/launcher/online_http.c", "tools/dev/ps5downloadtest.c",
                            "-o", exe], cwd=PS5.parents[1], check=True, timeout=90)
            subprocess.run([exe], check=True, timeout=15)

    def test_local_skin_snapshots(self):
        self.run_native("live_skins", "ps5liveskinstest")

    def test_settings_worker_mods_and_login(self):
        self.run_native("services", "ps5servicestest")

    def test_shader_writes_do_not_hold_up_first_use(self):
        self.run_native("shader_writer", "ps5shaderwritertest")

    def run_native(self, module, test):
        with tempfile.TemporaryDirectory() as out:
            exe = Path(out) / test
            subprocess.run(["clang", "-std=gnu11", "-fshort-wchar", "-ffunction-sections", "-fdata-sections",
                            "-Iruntime/linux/include", "-Iruntime/macos/include", "-Iruntime", "-O1", "-pthread",
                            f"runtime/ps5/{module}.c", "runtime/linux/win32.c", f"tools/dev/{test}.c",
                            "-Wl,--gc-sections", "-o", exe], cwd=PS5.parents[1], check=True, timeout=90)
            run = subprocess.run([exe], capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)


class PlayerServices(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(mods, "ROOT", str(self.root)))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.native = Mock()
        self.native.online_mods.return_value = True
        self.enterContext(patch.object(mods, "_net_selection", None))
        self.enterContext(patch.dict(sys.modules, {
            "_opensmash_io": self.native,
            "account_service_config": SimpleNamespace(KEY="fixture"),
        }))
        spec = importlib.util.spec_from_file_location("ps5_menu", PS5 / "launcher/services.py")
        self.s = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.s)
        self.s.read_private = Mock(return_value="")
        self.s.get_ticket = Mock(return_value=("Test player", 2000000000))
        self.s.signin = Mock(return_value="example")
        self.thread = self.enterContext(patch("_thread.start_new_thread"))
        self.book = {"installed": {"one": {"title": "Sample", "file": "effect.zip", "folders": ["000"]}},
                     "enabled": [], "generation": ""}
        mods.save(self.book)

    def test_rar_uses_validated_paths_and_detects_a_changed_manifest(self):
        for signature in (b"Rar!\x1a\x07\0", b"Rar!\x1a\x07\x01\0"):
            archive = self.root / "download"
            archive.write_bytes(signature + bytes(32))
            folder = self.root / ("version%d" % len(signature))
            def entries(path, visit):
                out = visit("pack\\fighter\\model.bin", 3)
                if out is not None:
                    out.write(b"abc")
            self.native.rar_visit.side_effect = entries
            self.assertEqual(mods.unpack(archive, folder), {})
            self.assertEqual((folder / "pack/fighter/model.bin").read_bytes(), b"abc")
            self.native.rar_visit.side_effect = lambda path, visit: visit("../unsafe", 1)
            with self.assertRaisesRegex(ValueError, "Invalid mod archive path"):
                mods.unpack(archive, folder)
            self.assertFalse((self.root / "unsafe").exists())
            choices = iter(["normal", "new"])
            self.native.rar_visit.side_effect = lambda path, visit: visit(next(choices), 3)
            with self.assertRaisesRegex(ValueError, "changed"):
                mods.unpack(archive, folder)
            self.assertFalse((folder / "new").exists())

    def test_gamebanana_reads_do_not_change_neighboring_bytes(self):
        source = bytes(range(32))
        img = SimpleNamespace(size=32, read=lambda pos, length: source[pos:pos+length])
        wrapped = mods.MenuTextImage(img, [(23, b"abc"), (3, b"DEF")])
        expected = source[:3] + b"DEF" + source[6:23] + b"abc" + source[26:]
        for pos in range(32):
            for length in (0, 1, 3, 8, 32):
                self.assertEqual(wrapped.read(pos, length), expected[pos:pos+length])

    def test_gamebanana_frame_consumes_exactly_one_stream(self):
        try:
            import zstandard as zstd
        except ImportError:
            self.skipTest("zstandard unavailable")
        text = b"Menu text" * 5000
        for write_size in (False, True):
            compressed = zstd.ZstdCompressor(write_content_size=write_size).compress(text)
            for gap in [0, 1, 2, 3, 4, 5, 6, 7, 8, 55, 1000]:
                frame = mods._menu_frame(compressed, len(compressed) + gap)
                if gap in (1, 2, 5):
                    self.assertIsNone(frame)
                    continue
                self.assertEqual(len(frame), len(compressed) + gap)
                dec = zstd.ZstdDecompressor().decompressobj()
                self.assertEqual(dec.decompress(frame), text)
                self.assertTrue(dec.eof)
                self.assertFalse(dec.unused_data)

    def test_patches_change_without_spawning_or_enabling_a_mod(self):
        with patch("subprocess.Popen", side_effect=AssertionError("desktop helper")):
            self.assertEqual(mods.snapshot(), (-1, [("Sample", False, False)]))
            for expected in (1, 0, -1):
                self.assertTrue(self.s.in_game("patch", 1))
                self.assertEqual(mods.snapshot(), (expected, [("Sample", False, False)]))
            self.assertTrue(self.s.in_game("patch", -1))
            self.assertEqual(mods.patches(mods.state()), 0)
        self.native.choose.assert_not_called()

    def test_disabled_installation_does_not_block_signed_in_play(self):
        self.s.read_private.return_value = "saved"
        self.assertEqual(self.s.home(4), "online")
        self.assertTrue(self.s.in_game("online"))
        self.s.get_ticket.assert_called_once_with("saved")
        self.thread.assert_called_once()
        self.native.choose.assert_not_called()
        self.s.signin.assert_not_called()

    def test_unsigned_boot_no_prompt_cancel_and_retry(self):
        self.assertEqual(self.s.home(4), "ready")
        self.native.choose.assert_not_called()
        self.s.signin.assert_not_called()
        self.s.signin.side_effect = ["", "new"]
        self.assertFalse(self.s.in_game("online"))
        self.assertEqual(os.environ["OPENSMASH_SESSION_MODE"], "ready")
        self.assertTrue(self.s.in_game("online"))
        self.s.get_ticket.assert_called_once_with("new")
        self.assertEqual(os.environ["OPENSMASH_SESSION_MODE"], "online")

    def test_expired_session_prompts_only_on_selection(self):
        self.s.read_private.return_value = "old"
        self.s.get_ticket.side_effect = [self.s.SessionExpired(), self.s.SessionExpired(), ("Test player", 2000000000)]
        self.assertEqual(self.s.home(4), "ready")
        self.s.signin.assert_not_called()
        self.assertTrue(self.s.in_game("online"))
        self.s.signin.assert_called_once()

    def test_forced_patches_without_mods_are_reported_to_the_lobby(self):
        self.s.read_private.return_value = "saved"
        mods.change_patches(1)
        self.assertEqual(self.s.home(4), "online")
        self.native.online_mods.assert_called_once_with([], 1, mods._net_files)

    def test_unverified_set_remains_local(self):
        self.s.read_private.return_value = "saved"
        self.book.update(enabled=["one"], generation="set-123")
        mods.save(self.book)
        self.assertEqual(self.s.home(4), "local")
        self.assertFalse(self.s.in_game("online"))
        self.s.get_ticket.assert_not_called()
        self.s.signin.assert_not_called()

    def online_pack(self, paths=("pack/fighter/test.bin",)):
        key = mods.install({"_idRow": 4, "_sName": "Sky: blue"}, self.archive(paths))
        book = mods.state()
        book.update(enabled=[key], generation="set-123")
        mods.save(book)
        folder = self.root / "set-123"
        folder.mkdir()
        (folder / "applied.json").write_text(json.dumps({"mods": [
            key + "/" + part for part in book["installed"][key]["folders"]]}))
        return book, key

    def test_same_overlay_for_late_login_and_next_start_changes(self):
        book, key = self.online_pack(("pack/Body/fighter/body.bin", "pack/HUD/ui/icon.bin"))
        self.assertEqual(self.s.home(4), "ready")
        self.native.online_mods.assert_called_once_with([
            (str(self.root / "files" / key / "000"), "Sky_ blue - Body"),
            (str(self.root / "files" / key / "001"), "Sky_ blue - HUD")], -1, mods._net_files)
        image = Mock()
        with patch.object(mods, "ModImage", return_value=image), mods.mount(None) as mounted:
            self.assertIs(mounted, image)
            self.assertTrue(self.s.in_game("online"))
            self.assertEqual(os.environ["SSU_ONLINE_MOD_SET"], "set-123")
            self.assertNotIn("SSU_LOCAL_MOD_SET", os.environ)
            self.assertNotIn("SSU_MOD_RULES", os.environ)
            book.update(enabled=[], generation="")
            mods.save(book)
            self.assertFalse(mods._try_live(book, self.native))
            self.assertEqual(mods.snapshot()[1][-1], ("Sky: blue", False, True))
            self.native.online_mods.assert_called_once()
        self.assertNotIn("SSU_ONLINE_MOD_SET", os.environ)
        image.close.assert_called_once()

    def test_existing_reskin_and_boot_selection_check(self):
        book, key = self.online_pack()
        book["installed"][key].pop("leaves")
        book["code_patches"] = False
        mods.save(book)
        self.s.read_private.return_value = "saved"
        self.assertEqual(self.s.home(4), "online")
        self.native.online_mods.assert_called_once_with([(str(self.root / "files" / key / "000"), "Sky_ blue")], 0, mods._net_files)
        with patch.object(mods, "ModImage", return_value=Mock()), mods.mount(None):
            self.assertEqual(mods.snapshot()[1][-1], ("Sky: blue", True, True))
        mods.change_patches(1)
        with self.assertRaisesRegex(ValueError, "selection changed"), mods.mount(None):
            self.fail("mounted a different patch selection")

    def test_failed_scan_and_local_rules_never_join_vanilla(self):
        book, key = self.online_pack()
        self.s.read_private.return_value = "saved"
        self.native.online_mods.return_value = False
        self.assertEqual(self.s.home(4), "local")
        self.native.online_mods.return_value = True
        book["installed"][key]["profile"] = "ice_ball_c01"
        mods.save(book)
        self.assertEqual(self.s.home(4), "local")
        with patch.object(mods, "ModImage", return_value=Mock()), mods.mount(None):
            self.assertEqual(os.environ["SSU_MOD_RULES"], "ice_ball_c01")
            self.assertNotIn("SSU_ONLINE_MOD_SET", os.environ)
        book["installed"][key].pop("profile")
        mods.save(book)
        (self.root / "set-123/applied.json").write_text('{"mods":[]}')
        self.assertEqual(self.s.home(4), "local")
        self.s.get_ticket.assert_not_called()
        self.native.online_mods.assert_called_once()

    def test_changes_keep_mounted_overlay_alive_until_relaunch(self):
        self.book.update(enabled=["one"], generation="set-123")
        mods.save(self.book)
        folder = self.root / "set-123"
        folder.mkdir()
        (folder / "overlay.bin").write_bytes(b"test")
        image = Mock()
        with patch.object(mods, "ModImage", return_value=image), mods.mount(object()) as mounted, \
                patch.dict(sys.modules, {"mods": Mock(), "launch_setup": Mock(), "nca": Mock()}):
            self.assertIs(mounted, image)
            self.assertEqual(mods.snapshot()[1], [("Sample", True, True)])
            self.native.choose.side_effect = [(self.s.X, 1), (0, 0), (self.s.BACK, 0)]
            self.assertTrue(self.s.in_game("toggle", 0))
            self.assertEqual(mods.snapshot()[1], [("Sample", False, True)])
            self.assertEqual((folder/"overlay.bin").read_bytes(), b"test")
        image.close.assert_called_once()
        with mods.mount(None):
            self.assertEqual(mods.snapshot()[1], [("Sample", False, False)])
            self.assertFalse(folder.exists())

    def test_live_textures_rebase_and_clear_without_switching_the_mounted_image(self):
        setup, overlay = Mock(), Mock()
        setup.player_filesystem.return_value = nullcontext(object())
        overlay.mod_files.return_value = [("fighter/luigi/model/body/c01/a.nutexb", "a")]
        self.native.local_skins.return_value = True
        self.book.update(enabled=["one"], generation="set-234")
        os.environ["OPENSMASH_SESSION_MODE"] = "local"
        with patch.dict(sys.modules, {"mods": overlay, "launch_setup": setup}), \
                patch.object(mods, "_mounted", "set-123"), patch.object(mods, "_at_boot", ()), \
                patch.object(mods, "_running", ()), patch.object(mods, "_textures", side_effect=[[b"a"], [b"b"]]):
            self.assertTrue(mods._try_live(self.book, self.native))
            self.native.local_skins.assert_called_once_with([(b"a", b"b")])
            self.assertEqual(mods._mounted, "set-123")
            self.book["enabled"] = []
            self.assertTrue(mods._try_live(self.book, self.native))
            self.native.local_skins.assert_called_with([])
            self.book["enabled"] = ["one"]
            overlay.mod_files.return_value.append(("fighter/luigi/model/body/c01/a.numdlb", "b"))
            self.assertFalse(mods._try_live(self.book, self.native))
            overlay.mod_files.return_value.pop()
            self.book["installed"]["one"]["profile"] = "ice_ball_c01"
            self.assertFalse(mods._try_live(self.book, self.native))
            self.book["installed"]["one"].pop("profile")
            os.environ["OPENSMASH_SESSION_MODE"] = "online"
            self.assertFalse(mods._try_live(self.book, self.native))
            self.assertEqual(self.native.local_skins.call_count, 2)

    def test_failed_commit_preserves_original_book_and_removes_new_overlay(self):
        overlay = Mock()
        overlay._apply.return_value = {"files": 1}
        setup = Mock()
        setup.player_filesystem.return_value = nullcontext(SimpleNamespace(size=1))
        with patch.dict(sys.modules, {"mods": overlay, "launch_setup": setup, "nca": Mock()}), \
                patch.object(mods, "save", side_effect=OSError("full")), self.assertRaises(OSError):
            mods.enable("one", True)
        setup.player_filesystem.assert_called_once_with(with_mods=False)
        self.assertEqual(mods.state(), self.book)
        self.assertFalse(list(self.root.glob("set-*")))

    def test_shop_and_settings_share_the_same_library(self):
        self.s.public_json = Mock(return_value={"_aRecords": [], "_aMetadata": {"_nRecordCount": 0}})
        self.native.mod_view.side_effect = [(0, 0, ""), (self.s.INSTALLED, 0, ""), (self.s.BACK, 0, "")]
        self.assertTrue(self.s.in_game("mods"))
        pages = self.native.mod_view.call_args_list
        self.assertEqual(pages[1].args[0], self.s.CATALOG)
        self.assertEqual(pages[2].args[0], self.s.LIBRARY)
        self.assertEqual(pages[2].args[5], [(0,"Sample","","",1)])

    def test_preview_hosts_and_formats(self):
        root = "https://images.gamebanana.com/img/ss/mods"
        pic = {"_sBaseUrl":root, "_sFile530":"530-90_img.jpg","_sFile":"orig.png"}
        item = {"_aPreviewMedia":{"_aImages":[pic]}}
        self.assertEqual(list(self.s._preview_urls(item)), [root+"/530-90_img.jpg",root+"/orig.png"])
        for name in ("../test.jpg", "file.exe", "//host/x.jpg", "bad.png?x=3"):
            pic["_sFile530"] = name
            self.assertEqual(list(self.s._preview_urls(item)), [root+"/orig.png"])
        pic["_sBaseUrl"] = "https://images.gamebanana.com.example.org/img/ss/mods"
        self.assertEqual(list(self.s._preview_urls(item)), [])

    def test_paging_search_and_return(self):
        s = self.s
        s._previews = Mock()
        page = [{"_sName":str(i), "_idRow":i+100} for i in range(8)]
        s.public_json = Mock(side_effect=[{"_aRecords":p, "_aMetadata":{"_nRecordCount":9}}
                                         for p in [page, page[:1], []]])
        self.native.mod_view.side_effect = [(0,0,""),(s.NEXT,3,""),(0,0,""),(s.PREV,0,""),
                                            (s.SEARCH,5,""),(s.DONE,0,"ABC 1"),(0,0,""),
                                            (s.BACK,0,""),(s.BACK,0,"")]
        s.catalog()
        calls = self.native.mod_view.call_args_list
        self.assertEqual(len(calls[1].args[5]),8)
        self.assertEqual(calls[3].args[2:4],(2,2))
        self.assertEqual(calls[5].args[0],s.KEYBOARD)
        self.assertEqual(s.public_json.call_count,3)
        self.assertIn("contains,ABC%201",s.public_json.call_args.args[0])
        self.assertEqual(calls[-1].args[1],"")

    def archive(self, paths):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in paths:
                archive.writestr(name, b"test resource")
        payload = buffer.getvalue()
        digest = hashlib.md5(payload, usedforsecurity=False).digest()
        def receive(url, path, limit):
            self.assertEqual(limit, len(payload))
            Path(path).write_bytes(payload)
            return 200, "", len(payload), digest
        self.native.download.side_effect = receive
        return {"_idRow": 3, "_sFile": "skin.zip", "_sDownloadUrl": "https://gamebanana.com/test",
                "_sMd5Checksum": digest.hex(), "_nFilesize": len(payload), "_sAvResult": "clean"}

    def test_browser_install_appears_once_in_settings_and_starts_disabled(self):
        post = {"_idRow": 2, "_sName": "Second costume"}
        file = self.archive(["pack/fighter/sample/model/body/c01/test.nutexb", "pack/ui/replace/test.bntx"])
        self.s.public_json = Mock(side_effect=[
            {"_aRecords": [post], "_aMetadata": {"_nRecordCount": 1}},
            {"_aGame": {"_idRow": 6498}, "_aFiles": [file]},
            {"_aRecords": [post], "_aMetadata": {"_nRecordCount": 1}},
        ])
        self.s._previews = Mock()
        selections = iter([(self.s.X, 0, ""), (self.s.X, 0, ""), (self.s.X, 0, ""),
                           (self.s.BACK, 0, ""), (self.s.BACK, 0, "")])
        self.native.mod_view.side_effect = lambda kind, *_: next(selections) if kind!=self.s.WAIT else (0,0,"")
        self.assertTrue(self.s.in_game("browse"))
        self.assertEqual(mods.snapshot(), (-1, [("Sample", False, False), ("Second costume", False, False)]))
        key = mods.install(post, file)
        self.native.download.assert_called_once()
        self.assertEqual(len(mods.state()["installed"]), 2)
        path = self.root / "files" / key / "000/fighter/sample/model/body/c01/test.nutexb"
        self.assertEqual(path.read_bytes(), b"test resource")

    def test_description_and_return_to_chosen_file(self):
        s = self.s
        post = {"_idRow": 2, "_sName": "Sky"}
        files = [{"_sFile": "test.zip"}, {"_sFile": "alternate.rar"}]
        profile = {"_aGame": {"_idRow": 6498}, "_aFiles": files,
                   "_sText": "<h1>Sky &amp; stars</h1><script>ignore</script><p>" + "Sky ☀ " * 230 + "</p>"}
        s.public_json = Mock(return_value=profile)
        self.native.mod_view.side_effect = [(0, 0, ""), (s.INSTALLED, 1, ""),
                                            (s.NEXT, 0, ""), (s.BACK, 0, ""), (s.BACK, 1, "")]
        s.mod_files(post, (2, "Sky"))
        views = [c.args for c in self.native.mod_view.call_args_list]
        self.assertEqual([v[0] for v in views], [s.WAIT, s.FILES, s.ABOUT, s.ABOUT, s.FILES])
        self.assertTrue(views[1][-1].startswith("Sky & stars Sky"))
        self.assertNotIn("ignore", views[1][-1])
        self.assertEqual(views[3][2], 2)
        self.assertTrue(all(len(row.encode()) < 192 for v in views[2:4] for row in v[6]))
        self.assertEqual(views[-1][4], 1)
        self.assertEqual(s._description({"_sText": None, "_sDescription": "Simple"}), "Simple")
        self.assertEqual(s._description({}), "")
        self.native.download.assert_not_called()

    def test_cancel_discards_partial_file_and_returns_to_files(self):
        s = self.s
        file = self.archive(["fighter/skin.bin"])
        s.public_json = Mock(return_value={"_aGame": {"_idRow": 6498}, "_aFiles": [file]})
        def download(url, path, limit):
            Path(path).write_bytes(b"partial")
            raise InterruptedError("Cancelled")
        def choose(kind, *_):
            return (s.BACK if kind == s.FILES and self.native.download.called else s.X), 0, ""
        self.native.download.side_effect = download
        self.native.mod_view.side_effect = choose
        s.mod_files({"_idRow": 2, "_sName": "Test"}, (2, "Test"))
        self.assertEqual([c.args[0] for c in self.native.mod_view.call_args_list if c.args[0] != s.WAIT],
                         [s.FILES, s.CONFIRM, s.FILES])
        self.assertEqual(mods.state(), self.book)
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_download_timeout_allows_retry_from_file_list(self):
        post = {"_idRow": 2, "_sName": "Retry costume"}
        file = self.archive(["pack/ui/image.bntx"])
        receive = self.native.download.side_effect

        def download(url, path, size):
            if self.native.download.call_count == 1:
                Path(path).write_bytes(b"partial")
                raise TimeoutError("Download timed out at 50%. Select the file to retry.")
            return receive(url, path, size)

        def choose(kind, *_):
            if kind == s.NOTICE and self.native.download.call_count == 1:
                self.assert_no_new_install()
            return s.X, 0, ""

        self.native.download.side_effect = download
        s = self.s
        s.public_json = Mock(return_value={"_aGame": {"_idRow": 6498}, "_aFiles": [file]})
        self.native.mod_view.side_effect = choose
        s.mod_files(post, (2, "Retry costume"))
        views = [call.args for call in self.native.mod_view.call_args_list if call.args[0] != s.WAIT]
        self.assertEqual([v[0] for v in views], [s.FILES, s.CONFIRM, s.NOTICE] * 2)
        self.assertIn("50%", views[2][-1])
        self.assertEqual(self.native.download.call_count, 2)
        self.assertEqual(len(mods.state()["installed"]), 2)
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_wrong_size_or_checksum_blocks_unpack(self):
        post = {"_idRow": 2, "_sName": "Incomplete"}
        file = self.archive(["pack/ui/image.bntx"])
        for bad in ({"_sMd5Checksum": "0" * 32}, {"_nFilesize": file["_nFilesize"] + 1}):
            with self.subTest(bad=bad), patch.object(mods, "unpack") as unpack:
                self.native.download.side_effect = None
                self.native.download.return_value = (200, "", file["_nFilesize"], bytes.fromhex(file["_sMd5Checksum"]))
                with self.assertRaisesRegex(ValueError, "checksum"):
                    mods.install(post, {**file, **bad})
                unpack.assert_not_called()
                self.assert_no_new_install()

    def test_invalid_archive_leaves_no_partial_install_and_keeps_first_mod(self):
        post = {"_idRow": 2, "_sName": "Bad archive"}
        for bad in ("../escape", "pack/plugin.nro", "pack/../../escape", "PACK/UI/IMAGE.BNTX"):
            with self.subTest(bad=bad):
                file = self.archive(["pack/ui/image.bntx", bad])
                with self.assertRaises(ValueError):
                    mods.install(post, file)
                self.assertEqual(mods.state(), self.book)
                self.assertFalse(list(self.root.glob(".install-*")))
                self.assertFalse(list((self.root / "files").iterdir()))


    def costume_zip(self, paths):
        return self.archive(paths)

    def assert_no_new_install(self):
        self.assertEqual(mods.state(), self.book)
        self.assertFalse(list(self.root.glob(".install-*")))
        files = self.root / "files"
        self.assertFalse(files.exists() and any(files.iterdir()))

    def installed_names(self, key):
        base = self.root / "files" / key
        return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())

    def test_costume_only_accepts_existing_slot_and_skips_plugin_code(self):
        post = {"_idRow": 2, "_sName": "Blue Metal Luigi"}
        body = "pack/fighter/luigi/model/body/c01/model.numdlb"
        file = self.costume_zip([
            "pack/plugin.nro",
            body,
            "pack/fighter/luigi/script/body/c01/script.bin",
            "pack/config_param.toml",
            "pack/param/fighter/luigi/c01/param.bin",
            "pack/ui/replace/chara/chara_2/chara_2_mario_00.bntx",
            "pack/ui/replace/chara/chara_2/chara_2_luigi_01.bntx",
        ])
        seen = []

        def confirm(labels):
            seen.append(labels)
            return True

        key = mods.install(post, file, confirm_costume=confirm)
        self.assertEqual(len(seen), 1)
        self.assertIsInstance(seen[0], list)
        self.assertTrue(any("c01" in str(label).lower() for label in seen[0]))
        entry = mods.state()["installed"][key]
        self.assertIs(entry["costume_only"], True)
        self.assertNotIn(key, mods.state()["enabled"])
        kept = self.root / "files" / key / "000/fighter/luigi/model/body/c01/model.numdlb"
        self.assertEqual(kept.read_bytes(), b"test resource")
        names = self.installed_names(key)
        self.assertFalse(any(name.lower().endswith(".nro") for name in names))
        self.assertFalse(any("/script/" in name.lower() for name in names))
        self.assertFalse(any(name.lower().endswith("config_param.toml") or "/param/" in name.lower() for name in names))
        self.assertFalse(any("chara_2_mario_00.bntx" in name.lower() for name in names))
        self.assertIn("000/fighter/luigi/model/body/c01/model.numdlb", names)

    def test_costume_only_decline_returns_none_and_leaves_no_install(self):
        post = {"_idRow": 2, "_sName": "Blue Metal Luigi"}
        file = self.costume_zip([
            "pack/plugin.nro",
            "pack/fighter/luigi/model/body/c01/model.numdlb",
        ])
        seen = []

        def confirm(labels):
            seen.append(labels)
            return False

        self.assertIsNone(mods.install(post, file, confirm_costume=confirm))
        self.assertEqual(len(seen), 1)
        self.assertIsInstance(seen[0], list)
        self.assert_no_new_install()

    def test_costume_only_rejects_plugin_only_extra_slot_traversal_dll_and_absent_callback(self):
        post = {"_idRow": 2, "_sName": "Rejected costume"}
        body = "pack/fighter/luigi/model/body/c01/model.numdlb"
        cases = [
            (["pack/plugin.nro"], True),
            (["pack/plugin.nro", "pack/fighter/luigi/model/body/c08/model.numdlb"], True),
            (["pack/plugin.nro", body, "pack/../../escape"], True),
            (["pack/plugin.nro", body, "pack/helper.dll"], True),
            (["pack/plugin.nro", body], False),
        ]
        for paths, with_callback in cases:
            with self.subTest(paths=paths, callback=with_callback):
                file = self.costume_zip(paths)
                kwargs = {"confirm_costume": (lambda labels: True)} if with_callback else {}
                with self.assertRaises(ValueError):
                    mods.install(post, file, **kwargs)
                self.assert_no_new_install()


if __name__ == "__main__":
    unittest.main()
