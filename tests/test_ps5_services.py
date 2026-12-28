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
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

PS5 = Path(__file__).resolve().parents[1] / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent)]
import service_mods as mods


def sample_plugin(tag=1):
    """Synthetic guest module metadata. No game inputs or external plugins."""
    raw = bytearray(0x3000)
    struct.pack_into("<I", raw, 4, 0x100)
    raw[16:20] = b"NRO0"
    struct.pack_into("<I", raw, 0x18, len(raw))
    struct.pack_into("<7I", raw, 0x20, 0, 0x1000, 0x1000, 0x1000, 0x2000, 0x1000, 0)
    raw[0x40] = tag
    struct.pack_into("<4s6i", raw, 0x100, b"MOD0", 0x1f00, 0x2f00, 0x2f00, 0, 0, 0)
    struct.pack_into("<6Q", raw, 0x2000, 6, 0x1100, 5, 0x1130, 0, 0)
    struct.pack_into("<IBBHQQ", raw, 0x1118, 1, 0x12, 0, 1, 0x180, 4)
    raw[0x1131:0x1136] = b"main\0"
    return bytes(raw)


@unittest.skipUnless(sys.platform.startswith("linux") and platform.machine() == "x86_64"
                     and shutil.which("clang"), "Linux x64 clang required for the pthread harness")
class NativeServices(unittest.TestCase):
    def test_parallel_download_assembly_and_continuation(self):
        source = (PS5 / "launcher/services_io.c").read_text()
        begin = source.index("typedef struct {\n    FILE *file;")
        end = source.index("PyObject *smash_download(", begin)
        with tempfile.TemporaryDirectory() as out:
            Path(out, "range_writer.inc").write_text(source[begin:end])
            exe = Path(out) / "ps5rangetest"
            subprocess.run(["clang", "-std=gnu11", "-O2", "-pthread", "-Itools/ps5/launcher", "-I" + out,
                            "tools/ps5/launcher/online_http.c", "tools/dev/ps5rangetest.c",
                            "-o", exe], cwd=PS5.parents[1], check=True, timeout=90)
            subprocess.run([exe], check=True, timeout=15)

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
        self.native.sha256.side_effect = lambda data: hashlib.sha256(data).digest()
        self.native.file_sha256.side_effect = lambda path: hashlib.sha256(Path(path).read_bytes()).digest()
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

    def test_unpacked_zip_and_progress_match_the_originals(self):
        archive = self.root / "fixture.zip"
        base = "sample/fighter/test/"
        data = {base + "a.bin": bytes(range(256)) * 32769, base + "b.bin": b"",
                base + "c.bin": b"tail" * 502}
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as f:
            for name, content in data.items():
                f.writestr(name, content)
        output = self.root / "unpacked"
        with patch.object(mods.os, "makedirs", wraps=os.makedirs) as mkdir:
            mods.unpack(archive, output, progress=self.s._progress)
        self.assertEqual(sum(Path(call.args[0]) == output / base for call in mkdir.call_args_list), 1)
        self.assertEqual({k: (output / k).read_bytes() for k in data}, data)
        log = [call.args[0] for call in self.native.log.call_args_list]
        for key in ("Mod manifest ZIP", "Mod selection", "Mod extraction ZIP", "pipelined"):
            self.assertTrue(any(key in line for line in log), key)
        events = [c.args for c in self.native.mod_view.call_args_list if c.args[1] == "unpack_kib"]
        self.assertGreater(len(events), 0)
        self.assertEqual(events[0][3], (sum(map(len, data.values())) + 1023) // 1024)

    def test_mod_writer_failure_is_reported_before_staging_is_deleted(self):
        import threading
        target = self.root / "conflict"
        target.write_bytes(b"old")
        size = 20 * mods._UNPACK_BLOCK
        with self.assertRaises(FileExistsError):
            with mods._ModOutput(self.root, None, 1, size, True) as writer:
                writer.begin(["conflict"], size)
                for _ in range(20):
                    writer.write(b"x" * mods._UNPACK_BLOCK)
        self.assertFalse(writer.worker.is_alive())
        self.assertEqual(target.read_bytes(), b"old")
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("unavailable")):
            with mods._ModOutput(self.root, None, 1, size, True) as out:
                self.assertIsNone(out.worker)
                out.begin(["fallback"], size)
                for _ in range(20):
                    out.write(b"y" * mods._UNPACK_BLOCK)
        self.assertEqual((self.root / "fallback").stat().st_size, size)

    def test_rar_truncation_never_publishes_partial_install(self):
        archive = self.root / "test.rar"
        archive.write_bytes(b"Rar!\x1a\x07\x01\x00" + bytes(64))
        def incomplete(path, visit):
            sink = visit("pack/fighter/m.bin", 9 * mods.MIB)
            if sink is not None:
                sink.write(b"small")
        self.native.rar_visit.side_effect = incomplete
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            mods.unpack(archive, self.root / "stage")

    def test_solid_7z_members_stay_in_archive_order_with_selected_plugin(self):
        archive = self.root / "fixture.7z"
        archive.write_bytes(b"7z\xbc\xaf\x27\x1c" + bytes(64))
        self.native.mod_members.return_value = [
            (1, "a/fighter/model", 1), (2, "a/plugin.nro", 1), (5, "a/fighter/body", 1)]
        order = []
        def extract(handle, index, path):
            order.append(index)
            Path(path).write_bytes(bytes([index]))
        self.native.unpack_member.side_effect = extract
        with patch("mod_compat.plugin_build", return_value=True):
            info = mods.unpack(archive, self.root / "out", confirm_plugins=lambda *_: "full")
        self.assertTrue(info["check_plugins"])
        self.assertEqual(order, [1, 2, 5])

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
        self.assertNotIn("SSBU_NET_RELAY", os.environ)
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

    def test_pending_portrait_does_not_exclude_a_named_plugin_from_the_lobby(self):
        import skyline_player as sp
        book, key = self.online_pack()
        (self.root / "files" / key / "000" / "plugin.nro").write_bytes(sample_plugin())
        book["installed"][key].update(skyline="ultimate_shadow", plugin_folder="000")
        os.environ["SSU_SKYLINE_GENERATION"] = book["generation"]
        os.environ["SSU_SKYLINE_NAMES"] = "ultimate_shadow"
        with patch.object(sp, "selected", return_value=[("ultimate_shadow", "fixture")]), \
                patch.object(sp, "_entries", return_value=[]):
            self.assertTrue(mods.prepare_online(book, self.native))
            roots, _, walk = self.native.online_mods.call_args.args
            self.assertEqual(len(roots), 1)
            self.assertIn("plugin.nro", dict(walk(roots[0][0])))
            self.native.log.assert_called_with("Shadow roster entry pending. Reopen SSU before using this fighter.")
            # A different linked player must still be rejected.
            os.environ["SSU_SKYLINE_NAMES"] = "different"
            self.assertFalse(mods.prepare_online(book, self.native))
            self.native.online_mods.assert_called_once()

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

    def install_guest(self, files, answer="full", av="clean"):
        import mod_compat
        import skyline_deps
        post = {"_idRow": 41, "_sName": "Test gameplay pack"}
        file = dict(self.archive(files), _sAvResult=av)
        with patch.object(mod_compat, "plugin_build", return_value=True), \
                patch.object(skyline_deps, "ensure") as deps:
            key = mods.install(post, file, confirm_plugins=lambda count, slots: answer)
            if key and answer == "full":
                deps.assert_called_once_with(str(self.root), None)
            return key

    def start_plugins(self, key):
        import skyline_player as sp
        import skyline_callbacks
        import standalone
        import mod_compat
        book = mods.state()
        book.update(enabled=[key], generation="set-321")
        mods.save(book)
        folder = self.root / book["generation"]
        folder.mkdir(exist_ok=True)
        (folder/"applied.json").write_text(json.dumps({
            "stages": [], "mods": [key+"/"+s for s in mod_compat.active_folders(book["installed"][key])]}))
        os.environ["OPENSMASH_SESSION_MODE"] = "local"
        self.enterContext(patch.object(standalone, "ROOT", str(self.root)))
        self.enterContext(patch.object(sp, "file_digest", lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()))
        player = self.root / "player/skyline/dump/modules"
        (player.parent/"skyline").mkdir(parents=True, exist_ok=True)
        with patch.object(sp, "plugin_build", return_value=True), \
                patch.object(sp, "reader", lambda p: open(p, "rb")), \
                patch.object(skyline_callbacks, "reader", lambda p: open(p, "rb")), \
                patch.object(sp, "write_atomic", lambda p, data: Path(p).write_bytes(data)), \
                patch.object(sp, "_build", return_value=str(player)) as build:
            sp.prepare(None, "", [], None, self.native, str(self.root))
        self.assertEqual(build.call_args.args[-1], sp.selected(book, str(self.root)))
        self.assertEqual(len(build.call_args.args[-1]), len(mod_compat.plugin_owners(book, [key])))
        self.assertEqual([n for n, _ in build.call_args.args[-1]], list(build.call_args.kwargs["owners"]))
        return book

    def test_same_build_different_copies_preserve_first_owner_and_both_online_folders(self):
        import skyline_player as sp
        data = sample_plugin()
        other = data[:-1] + b"\x01"
        key = self.install_guest({"One/plugin.nro": data, "Two/plugin.nro": other,
                                  "One/fighter/one.bin": b"a", "Two/ui/two.bin": b"b"})
        book = self.start_plugins(key)
        entry = book["installed"][key]
        self.assertEqual(len(entry["plugin_builds"]), 2)
        self.assertEqual(len(set(entry["plugin_builds"].values())), 1)
        self.assertEqual(self.s.home(4), "ready")
        roots, _, walk = self.native.online_mods.call_args.args
        self.assertEqual(len(roots), 2)
        for path, _ in roots:
            self.assertIn(("plugin.nro", len(data)), list(walk(path)))
        for order in [entry["folders"], list(reversed(entry["folders"]))]:
            book["folder_order"] = [key + "/" + sub for sub in order]
            owners = {}
            selected = sp.selected(book, str(self.root), owners)
            self.assertEqual(len(selected), 1)
            name, path = selected[0]
            self.assertEqual(Path(path).parent.name, order[-1])
            self.assertEqual(owners[name], (key, order[0]))
            self.assertEqual(name, "gb_" + hashlib.sha256(Path(path).read_bytes()).hexdigest())
        entry.pop("plugin_builds")
        self.assertEqual(sp.selected(book, str(self.root)), selected)
        (Path(roots[0][0])/"plugin.nro").write_bytes(sample_plugin(2))
        with self.assertRaisesRegex(ValueError, "Reinstall"):
            sp.selected(book, str(self.root))

    def test_shared_plugin_runs_once_but_both_packs_match_and_verify(self):
        import skyline_player as sp
        data = sample_plugin()
        key = self.install_guest({"One/plugin.nro": data, "Two/plugin.nro": data,
                                  "One/fighter/first.bin": b"a", "Two/ui/second.bin": b"b"})
        book = self.start_plugins(key)
        self.assertEqual(len(sp.selected(book, str(self.root))), 1)
        self.assertEqual(self.s.home(4), "ready")
        roots, _, walk = self.native.online_mods.call_args.args
        self.assertEqual(len(roots), 2)
        for path, _ in roots:
            self.assertIn(("plugin.nro", len(data)), list(walk(path)))
        (Path(roots[1][0])/"plugin.nro").write_bytes(sample_plugin(2))
        with self.assertRaisesRegex(ValueError, "Reinstall"):
            sp.selected(book, str(self.root))

    def test_template_guest_names_match_opensmash_build_copies(self):
        import skyline_build as sb
        import skyline
        from nso import Module
        taken = set()
        on_pc = SimpleNamespace(nro=self.root)
        results = []
        for tag, title in enumerate(["First - Cyclone", "Second - Cyclone", "Third 88", "VeryLongCharacterName"], 1):
            data = bytearray(sample_plugin(tag))
            struct.pack_into("<I14s", data, 0x1004, 14, b"smashline_test")
            original = bytes(data)
            guest = Module("sample", raw=original)
            desired = skyline.identity(guest, skyline.mod_slug(title), on_pc)
            expected = skyline.with_module_name(original, guest, desired)
            actual = sb._moveset_copy("example", original, title, taken)
            self.assertEqual(actual, expected)
            self.assertEqual(guest.module_name(), "smashline_test")
            results.append(Module("copy", raw=actual).module_name())
            with (self.root/"bases.txt").open("a") as out:
                out.write(f"{desired} 0 0 {guest.build_id}\n")
        self.assertEqual(len(set(results)), len(results))
        self.assertEqual(results[:3], ["cyclone", "cyclone_", "n_88"])
        self.assertEqual(sb._moveset_copy("example", sample_plugin(), "Example", taken), sample_plugin())

    def test_download_multiple_guest_plugins_and_late_login(self):
        import skyline_player as sp
        import skyline_build as sb
        key = self.install_guest({"A/plugin.nro": sample_plugin(1), "B/plugin.nro": sample_plugin(2),
                                  "A/fighter/effect.bin": b"fx", "B/ui/test.bin": b"ui"})
        self.assertNotIn(key, mods.state()["enabled"])
        book = self.start_plugins(key)
        chosen = sp.selected(book, str(self.root))
        self.assertEqual(len(chosen), 2)
        with patch.object(sb, "RELEASES", {}), patch.object(sb, "reader", lambda p: open(p, "rb")):
            self.assertEqual(set(sb.verified_sources("", self.native, chosen)), {n for n, p in chosen})
        self.assertEqual(self.s.home(4), "ready")
        roots, patches, walk = self.native.online_mods.call_args.args
        self.assertEqual(len(roots), 2)
        self.assertEqual(patches, -1)
        self.assertEqual(sum(rel == "plugin.nro" for root, _ in roots for rel, _ in walk(root)), 2)
        with patch.object(mods, "ModImage", return_value=Mock()), mods.mount(None):
            self.assertEqual(os.environ["SSU_MATCHED_GAMEPLAY_SET"], "set-321")
            self.assertTrue(self.s.in_game("online"))
            self.assertFalse(mods._try_live(book, self.native))
        self.assertNotIn("SSU_MATCHED_GAMEPLAY_SET", os.environ)
        Path(chosen[0][1]).write_bytes(sample_plugin(3))
        with self.assertRaisesRegex(ValueError, "Reinstall"), mods.mount(None):
            self.fail("Changed plugin mounted")
        self.assertEqual(self.s.home(4), "local")
        self.native.online_mods.assert_called_once()

    def test_legacy_pack_can_mount_beside_unrelated_plugins_in_both_modes(self):
        import mod_compat
        key = self.install_guest({"example/plugin.nro": sample_plugin(1)})
        book = self.start_plugins(key)
        original = "thevisitorluigiiceball"
        old = next(k for k, v in mod_compat.PACKAGES.items() if v == original)
        folder = self.root / "files" / old / "000"
        folder.mkdir(parents=True)
        (folder / "effect.bin").write_bytes(b"fx")
        book["installed"][old] = dict(title="Old pack", folders=["000"], profile="ice_ball_c01")
        book["enabled"].append(old)
        mods.save(book)
        names = [k + "/" + s for k, s in mod_compat.ordered_folders(book, book["enabled"])]
        (self.root / book["generation"] / "applied.json").write_text(json.dumps({"mods": names}))
        with patch.object(mods, "ModImage", return_value=Mock()):
            with mods.mount(None):
                self.assertEqual(os.environ["SSU_MOD_RULES"], "ice_ball_c01")
            self.assertEqual(self.s.home(4), "ready")
            roots, mode, walk = self.native.online_mods.call_args.args
            self.assertEqual([Path(p) for p, _ in roots], [self.root / "files" / n for n in names])
            self.assertEqual(mode, -1)
            self.assertEqual(list(walk(str(folder))), [("effect.bin", 2)])
            with mods.mount(None):
                self.assertEqual(os.environ["SSU_MOD_RULES"], "ice_ball_c01")
                self.assertEqual(os.environ["SSU_MATCHED_GAMEPLAY_SET"], book["generation"])
                self.assertTrue(self.s.in_game("online"))
        self.assertNotIn("SSU_MOD_RULES", os.environ)
        for name in (original, "gb_" + mod_compat.PLUGINS[original]):
            self.assertEqual(mods._legacy_rule(book, [name], verify=True), "")

    def test_plugin_identity_is_local_and_relay_uses_desktop_paths_and_sizes(self):
        signatures = []
        for tag in (1, 2, 1):
            key = self.install_guest({"pack/plugin.nro": sample_plugin(tag)})
            self.start_plugins(key)
            self.assertEqual(self.s.home(4), "ready")
            roots, mode, walk = self.native.online_mods.call_args.args
            self.assertEqual(len(roots), 1)
            self.assertEqual(list(walk(roots[0][0])), [("pack/plugin.nro", len(sample_plugin()))])
            signatures.append(mods.state()["installed"][key]["skyline"])
        self.assertNotEqual(signatures[0], signatures[1])
        self.assertEqual(signatures[0], signatures[2])

    def test_desktop_variant_defaults_folder_choice_and_named_plugins(self):
        spec = importlib.util.spec_from_file_location("desktop_mods", PS5.parent/"mods.py")
        desktop = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"_opensmash_io": None}), patch.object(sys, "path", sys.path[:]):
            spec.loader.exec_module(desktop)
        import mod_compat
        import skyline_player as sp
        files = {
            "Battle/fighter/test.bin": b"b", "Modern/fighter/test.bin": b"m",
            "Battle/logic/style.nro": sample_plugin(2), "Modern/logic/style.nro": sample_plugin(1),
            "Battle/logic/libsmashline_plugin.nro": b"provided by the runtime",
            "Add-on/ui/test.bin": b"ui",
        }
        zip_path = self.root/"styles.zip"
        with zipfile.ZipFile(zip_path, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        tree = desktop.Tree(str(self.root/"pc"))
        desktop.install(tree, str(zip_path), "Test gameplay pack")
        expected = desktop.seen(tree, tree.load())
        self.assertEqual(len(expected), 2)
        key = self.install_guest(files)
        book = self.start_plugins(key)
        roots = mods._net_roots(book)
        self.assertEqual([label for _, label in roots], expected)
        for path, label in roots:
            self.assertEqual(sorted(mods._net_files(path)), sorted(mods._net_files(os.path.join(tree.mods, label))))
        chosen = sp.selected(book, str(self.root))
        self.assertEqual(len(chosen), 1)
        self.assertTrue(chosen[0][1].endswith("/logic/style.nro"))
        entry = book["installed"][key]
        switches = [(self.s.X, i+1) for i, sub in enumerate(entry["folders"]) if entry["leaves"][sub] != "Add-on"]
        with patch.object(self.s, "menu", side_effect=switches+[(self.s.X, 0)]):
            choice = self.s._choose_folders(entry)
        self.assertNotEqual(choice, mod_compat.active_folders(entry))
        with patch.object(mods, "apply_enabled") as apply:
            mods.enable(key, True, folders=choice)
            modified = apply.call_args.args[0]
        other = sp.selected(modified, str(self.root))
        self.assertEqual(len(other), 1)
        self.assertNotEqual(chosen[0][0], other[0][0])
        with self.assertRaisesRegex(ValueError, "last apply"):
            mods._net_roots(modified)
        self.assertEqual(mods.state(), book)
        with self.assertRaises(ValueError):
            mods.enable(key, True, folders=["999"])
        broken = entry["plugin_files"]
        for record in broken:
            record[2] = "../style.nro"
        with self.assertRaisesRegex(ValueError, "path"):
            sp.selected(book, str(self.root))

    def test_multi_page_choices_and_cancel(self):
        folders = ["%03d" % i for i in range(8)]
        entry = {"folders": folders, "selected_folders": ["000"]}
        with patch.object(self.s, "menu", side_effect=[(self.s.X, 6), (self.s.X, 3),
                                                       (self.s.X, 4), (self.s.X, 0)]):
            self.assertEqual(self.s._choose_folders(entry), ["000", "007"])
        with patch.object(self.s, "menu", side_effect=[(self.s.X, 1), (self.s.BACK, 0)]):
            self.assertIsNone(self.s._choose_folders(entry))
        self.assertEqual(entry["selected_folders"], ["000"])

    def test_plugin_download_cancel_costume_and_bad_guest(self):
        full = {"pack/plugin.nro": sample_plugin(),
                "pack/fighter/luigi/model/body/c01/model.numdlb": b"shirt"}
        self.assertIsNone(self.install_guest(full, answer=None))
        self.assert_no_new_install()
        key = self.install_guest(full, answer="costume")
        self.assertTrue(mods.state()["installed"][key]["costume_only"])
        self.assertFalse(any(p.endswith(".nro") for p in self.installed_names(key)))
        self.assertEqual(self.install_guest(full), key)
        self.assertTrue(mods.state()["installed"][key]["skyline"].startswith("gb_"))
        for data in (b"unknown", sample_plugin()[:260], sample_plugin().replace(b"main\0", b'bad"\0')):
            with self.assertRaises(ValueError):
                self.install_guest({"bad/plugin.nro": data})
        with self.assertRaises(ValueError):
            self.install_guest({"bad/plugin.nro": sample_plugin()}, av="flagged")
        self.assertTrue(self.install_guest({"pack/plugin.nro": sample_plugin()}, av=None))
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_added_stage_online_after_link_and_mismatch(self):
        from test_ps5_stages import stages, parse, example
        book, key = self.online_pack()
        folder = self.root / book["generation"]
        applied = json.loads((folder / "applied.json").read_text())
        applied["stages"] = ["ui_stage_example"]
        (folder / "applied.json").write_text(json.dumps(applied))
        route = folder / "stages.bin"
        route.write_bytes(stages.stages_bin(parse(example())))
        self.assertEqual(self.s.home(4), "local")
        self.native.online_mods.assert_not_called()
        os.environ.update(SSU_SKYLINE_GENERATION="set-123", SSU_STAGE_ONLY="1",
                          SSU_STAGE_GENERATION="set-123")
        self.s.read_private.return_value = "saved"
        self.assertEqual(self.s.home(4), "online")
        self.assertEqual(len(self.native.online_mods.call_args.args), 3)
        old = self.native.online_mods.call_args
        with patch.object(mods, "ModImage", return_value=Mock()), mods.mount(None):
            self.assertEqual(os.environ["SSU_MATCHED_GAMEPLAY_SET"], "set-123")
        changed = bytearray(route.read_bytes())
        changed[24] ^= 1
        route.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, "selection changed"), mods.mount(None):
            self.fail("Stage route changed during sign-in")
        self.assertEqual(self.s.home(4), "online")
        self.assertEqual(old, self.native.online_mods.call_args)
        route.unlink()
        for k in ("SSU_SKYLINE_GENERATION", "SSU_STAGE_ONLY", "SSU_STAGE_GENERATION"):
            del os.environ[k]
        self.assertEqual(self.s.home(4), "local")

    def test_plugin_recovery_cannot_join_unmodded(self):
        os.environ["SSU_PLUGIN_RECOVERY"] = "1"
        self.s.read_private.return_value = "saved"
        self.assertEqual(self.s.home(4), "local")
        self.native.online_mods.assert_not_called()
        self.s.get_ticket.assert_not_called()
        self.assertFalse(self.s.in_game("online"))
        with mods.mount("base") as mounted:
            self.assertEqual(mounted, "base")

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
            self.native.choose.side_effect = [(self.s.X, 1), (self.s.X, 0), (self.s.BACK, 0)]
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

    def test_settings_batch_keeps_priority_and_builds_once(self):
        s = self.s
        book = mods.state()
        book["installed"]["two"] = {"title": "Two", "folders": ["000", "001"], "file": "two.zip"}
        book["installed"]["three"] = {"title": "Three", "folders": ["000"], "file": "three.zip"}
        book["enabled"] = ["three"]
        book["folder_order"] = ["two/001", "one/000", "two/000", "three/000"]
        mods.save(book)
        edits = [(s.X, 1), (s.X, 2), (s.X, 3), (s.X, 0)]
        with patch.object(s, "menu", side_effect=edits) as menu, patch.object(s, "notice"), \
             patch.object(s, "_choose_folders", return_value=["001"]), \
             patch.object(mods, "apply_enabled", return_value=False) as apply:
            s.in_game("toggle", 0)
        apply.assert_called_once()
        updated, enabled = apply.call_args.args[:2]
        self.assertEqual(enabled, ["two", "one"])
        self.assertEqual(updated["installed"]["two"]["selected_folders"], ["001"])
        self.assertEqual(menu.call_args.args[1][0], "Apply changes (3)")
        self.assertEqual(updated["folder_order"], book["folder_order"])
        self.assertEqual(mods.state(), book)

    def test_compact_and_sparse_mod_maps_read_identical_game_bytes(self):
        import mods as desktop
        from nca import write_layers
        import random
        rng = random.Random(10910)
        original = rng.randbytes(768)
        base = SimpleNamespace(read=lambda at, n: original[at:at+n])
        start, arc_at, head = 768, 64, 256
        layers = [(0, 0, 0), (380, 0, 380)]
        for count in (0, 1, 3, 100):
            changes = [rng.randbytes(rng.randrange(0, 38)) for _ in range(count + 1)]
            aliases = []
            expected = original + changes[0]
            sparse = packed = bytes(head) + changes[0]
            for i in range(count):
                at, n = rng.randrange(280, 346), rng.randrange(40, 141)
                aliases.append((len(expected) - arc_at, at, n))
                expected += original[arc_at+at:arc_at+at+n] + changes[i+1]
                sparse += bytes(n) + changes[i+1]
                packed += changes[i+1]
            for compact, payload in ((False, sparse), (True, packed)):
                spans, meta = desktop._overlay_extents(layers, start, arc_at, start, len(expected),
                                                        1, head, aliases, compact)
                self.assertEqual(meta, len(payload))
                tail = b"test metadata"
                spans.append((len(expected), len(expected)+len(tail), 1, meta))
                entries = desktop.split_layers(layers, start, spans)
                write_layers(str(self.root / desktop.MODDED_MAP), len(expected)+len(tail), entries)
                (self.root / "overlay.bin").write_bytes(payload + tail)
                image = mods.ModImage(base, str(self.root))
                try:
                    self.assertEqual(image.read(0, image.size), expected + tail)
                    for _ in range(20):
                        offset = rng.randrange(image.size)
                        length = rng.randrange(1, image.size - offset + 1)
                        self.assertEqual(image.read(offset, length), (expected+tail)[offset:offset+length])
                finally:
                    image.close()
        with self.assertRaisesRegex(desktop.Error, "span"):
            desktop._overlay_extents(layers, start, arc_at, start, start+20, 1, head,
                                     [(start-arc_at, 31, 21)], True)

    def test_batch_back_discard_undo_and_folder_cancel_do_not_write(self):
        s = self.s
        book = mods.state()
        book["installed"]["many"] = {"title": "Two", "folders": ["000", "001"], "file": "two.zip"}
        mods.save(book)
        for edits in ([(s.X, 1), (s.BACK, 1), (s.X, 2)],
                      [(s.X, 1), (s.X, 1), (s.X, 0)], [(s.X, 2), (s.BACK, 2)]):
            with self.subTest(edits=edits), patch.object(s, "menu", side_effect=edits), \
                 patch.object(s, "_choose_folders", return_value=None), patch.object(mods, "apply_enabled") as apply:
                s.toggle("one")
                apply.assert_not_called()
                self.assertEqual(mods.state(), book)

    def test_card_batch_can_correct_failure_across_pages(self):
        s = self.s
        book = mods.state()
        for n in range(2, 10):
            book["installed"][str(n)] = {"title": str(n), "folders": ["000"], "file": "file.zip"}
        mods.save(book)
        edits = [(s.RIGHT, 0), (s.X, 2), (s.X, 0), (s.X, 2), (s.BACK, 2), (s.X, 0)]
        self.native.mod_view.return_value = (s.X, 0, "")
        with patch.object(s, "menu", side_effect=edits), patch.object(s, "notice") as notice, \
             patch.object(mods, "apply_enabled", side_effect=[ValueError("conflict"), True]) as apply:
            s.toggle("one", s._local_card("one", book))
        self.assertEqual([c.args[1] for c in apply.call_args_list], [["one", "9"], ["one"]])
        notice.assert_called_once_with("Change selection and retry", "conflict")
        self.assertIn("Textures change", self.native.mod_view.call_args.args[-1])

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
                archive.writestr(name, paths[name] if isinstance(paths, dict) else b"test resource")
        payload = buffer.getvalue()
        digest = hashlib.md5(payload, usedforsecurity=False).digest()
        def receive(url, path, limit):
            self.assertEqual(limit, len(payload))
            Path(path).write_bytes(payload)
            return 200, "", len(payload), digest
        self.native.download.side_effect = receive
        return {"_idRow": 3, "_sFile": "skin.zip", "_sDownloadUrl": "https://gamebanana.com/test",
                "_sMd5Checksum": digest.hex(), "_nFilesize": len(payload), "_sAvResult": "clean"}

    def test_support_retry_keeps_verified_archive(self):
        import mod_compat, skyline_deps
        file = self.archive({"pack/plugin.nro": sample_plugin()})
        post = {"_idRow": 2, "_sName": "Plugin example"}
        failure = ValueError("Could not download support file test.")
        failure.__cause__ = OSError("send failed")
        s = self.s
        replies = iter([(s.X, 0, ""), (s.X, 0, "")])
        self.native.mod_view.side_effect = lambda kind, *_: next(replies) if kind == s.CONFIRM else (0, 0, "")
        with patch.object(mod_compat, "plugin_build", return_value=True), \
                patch.object(skyline_deps, "ensure", side_effect=[failure, None]) as deps, \
                patch.object(mods, "unpack", wraps=mods.unpack) as unpack:
            key = s._install_file(post, file, (2, "Plugin example"))
        self.native.download.assert_called_once()
        unpack.assert_called_once()
        self.assertEqual(deps.call_count, 2)
        self.assertTrue(mods.state()["installed"][key]["skyline"])
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_support_retry_cancel_cleans_up_and_checksum_failures_are_final(self):
        import mod_compat, skyline_deps
        file = self.archive({"pack/plugin.nro": sample_plugin()})
        post = {"_idRow": 2, "_sName": "Plugin example"}
        retry = Mock(return_value=False)
        failure = ValueError("Could not download support file test.")
        failure.__cause__ = OSError("send failed")
        with patch.object(mod_compat, "plugin_build", return_value=True), \
                patch.object(skyline_deps, "ensure", side_effect=[failure, ValueError("bad checksum")]):
            for error in (InterruptedError, ValueError):
                with self.assertRaises(error):
                    mods.install(post, file, confirm_plugins=lambda *_: "full", retry_support=retry)
                self.assert_no_new_install()
        retry.assert_called_once()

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

    def test_mixed_pack_keeps_console_resources_and_never_extracts_host_libraries(self):
        post = {"_idRow": 2, "_sName": "Multi-platform"}
        body = "pack/fighter/example/sample.bin"
        libraries = ["pack/helper.DLL", "pack/test.so", "pack/native.dylib"]
        key = mods.install(post, self.archive([body, *libraries]))
        folder = self.root / "files" / key / "000"
        self.assertEqual(list(mods._net_files(folder)), [("fighter/example/sample.bin", len(b"test resource"))])
        self.assertEqual(mods.state()["installed"][key]["desktop_libraries"], 3)
        with self.assertRaisesRegex(ValueError, "desktop libraries"):
            mods.install(post, self.archive(libraries))
        with self.assertRaisesRegex(ValueError, "Invalid mod archive path"):
            mods.install(post, self.archive([body, "../helper.dll"]))

    def test_prebuilt_nro_is_resource_and_flags_are_mod_data(self):
        post = {"_idRow": 2, "_sName": "Resources"}
        for path in ("prebuilt;/nro/test.nro", "flags/feature.flag"):
            key = mods.install(post, self.archive(["pack/" + path]))
            self.assertTrue((self.root / "files" / key / "000" / path).is_file())
            self.assertNotIn("skyline", mods.state()["installed"][key])

    def test_mixed_pack_preserves_folder_labels_for_desktop_matching(self):
        post = {"_idRow": 2, "_sName": "Pack"}
        key = mods.install(post, self.archive(["One/fighter/sample.bin", "Two/ui/extra.dll"]))
        book = mods.state()
        names = mods.folder_labels(book)
        self.assertEqual({name for (k, sub), name in names.items() if k == key}, {"Pack - One", "Pack - Two"})
        for (k, sub), name in names.items():
            if k == key and name == "Pack - Two":
                self.assertEqual(list(mods._net_files(self.root / "files" / k / sub)), [])

    def test_costume_only_rejects_plugin_only_extra_slot_traversal_exe_and_absent_callback(self):
        post = {"_idRow": 2, "_sName": "Rejected costume"}
        body = "pack/fighter/luigi/model/body/c01/model.numdlb"
        cases = [
            (["pack/plugin.nro"], True),
            (["pack/plugin.nro", "pack/fighter/luigi/model/body/c08/model.numdlb"], True),
            (["pack/plugin.nro", body, "pack/../../escape"], True),
            (["pack/plugin.nro", body, "pack/helper.exe"], True),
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
