"""Exercise the PC and PS5 relay paths on identical and mismatched synthetic installs."""
import json
import os
from pathlib import Path
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import errno

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/ps5/launcher"))
from service_mods import _net_files


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("clang"), "Linux clang required")
class ModMatching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.exe = Path(cls.work) / "compare"
        root = Path(__file__).resolve().parents[1]
        def compile_test(folder, source, binary, *extra):
            subprocess.run(["clang", "-std=gnu11", "-fshort-wchar", "-ffunction-sections", "-fdata-sections",
                            "-Iruntime/linux/include", "-Iruntime/macos/include", "-Iruntime", "-O1", "-pthread",
                            root / "tools/dev" / source, *extra, "runtime/linux/win32.c", "-Wl,--gc-sections", "-lm",
                            "-o", binary], cwd=folder, check=True, timeout=90)
        compile_test(root, "ps5netmodtest.c", cls.exe)
        cls.reference = os.environ.get("SSU_PC_REFERENCE")
        if os.environ.get("SSU_OPENSMASH_SOURCE"):
            cls.reference = Path(cls.work) / "desktop"
            compile_test(os.environ["SSU_OPENSMASH_SOURCE"], "ps5netmodtest.c", cls.reference, "-DSSU_REFERENCE")
        cls.settings = Path(cls.work) / "lobby"
        compile_test(root, "ps5lobbytest.c", cls.settings, "-DOPENSMASH_PS5_STARTUP",
                     "runtime/hle_settings.c", "runtime/hle_config.c")

    def fixture(self, names, patches=-1, result="same", change=None, layout=None, desktop_only=()):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "dump/modules").mkdir(parents=True)
        (root / "dump/mods").mkdir()
        (root / "dump/modules/romfs.cfg").write_text("romfs_mods.layers")
        (root / "dump/mods/applied.json").write_text(json.dumps({"mods": names}))
        pairs = []
        for i, name in enumerate(names):
            path = root / "files" / f"{i:03d}"
            for folder, file in [(root / "mods" / name, "Body.NUTEXB"), (path, "body.nutexb")]:
                (folder / "fighter").mkdir(parents=True)
                (folder / "fighter" / file).write_bytes(b"x" * (i + 1))
            for excluded in ("info.toml", ".cache", "Preview.png", "README.md"):
                (path / excluded).write_bytes(b"ignored")
            for extra in desktop_only:
                f = root / "mods" / name / extra
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b"inert desktop test fixture")
            if layout is not None:
                for folder in (root / "mods" / name, path):
                    (folder / "fighter" / ("body.nutexb" if folder == path else "Body.NUTEXB")).unlink()
                    for rel, size in layout:
                        f = folder / rel
                        f.parent.mkdir(parents=True, exist_ok=True)
                        with f.open("wb") as out:
                            out.truncate(size)
            pairs.append((str(path), name))
        if change:
            change(path)
        args = [result, str(patches), *(s for pair in reversed(pairs) for s in pair)]
        records = []
        for i, (folder, _) in enumerate(reversed(pairs)):
            records.extend(f"{i} {size} {rel}\n" for rel, size in _net_files(folder))
        return root, args, "".join(records).encode()

    def compare(self, names, patches=-1, result="same", change=None, layout=None, desktop_only=()):
        root, args, records = self.fixture(names, patches, result, change, layout, desktop_only)
        def run(exe):
            p = subprocess.run([exe, *args], cwd=root, capture_output=True, input=records,
                               timeout=10, env={"LC_ALL": "C"})
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout
        out = run(self.exe)
        if self.reference:
            self.assertEqual(out, run(self.reference))
        return bytes.fromhex(out.split()[1].decode())

    def room(self, desktop_hosts, mismatch=None, vanilla=False):
        if not os.environ.get("SSU_OPENSMASH_SOURCE"):
            self.skipTest("Paired client test needs an upstream source checkout")
        names = [] if vanilla else ["Costume", "Arena"]
        def change(path):
            if mismatch == "resource":
                (path / "fighter/body.nutexb").write_bytes(b"different length")
            if mismatch == "plugin":
                (path / "plugin.nro").unlink()
        root, args, records = self.fixture(
            names, patches=int(bool(names)), result="room", change=change if names else None,
            layout=[("fighter/body.nutexb", 9), ("plugin.nro", 41)],
            desktop_only=("native/effects.dll",))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = str(sock.getsockname()[1])
        env = {"LC_ALL": "C", "SSBU_NET_BIND": "127.0.0.1", "SSBU_NET_ROOM": "compat",
               "SSBU_NET_PORT": port, "SSBU_NET_UPNP": "0", "SSBU_NET_LAN": "0", "SSBU_NET_DIRECT": "0"}
        pc = [self.reference, *args]
        console = [self.exe, *args]
        if mismatch == "patches":
            console[2] = "0"
        # The console receives the launcher's records only, with no desktop
        # mod directory to accidentally fall back to during room negotiation.
        console_dir = root / "files"
        console_dir.mkdir(exist_ok=True)
        host, peer = (pc, console) if desktop_hosts else (console, pc)
        def directory(cmd):
            return root if cmd is pc else console_dir
        with tempfile.TemporaryFile() as stream:
            stream.write(records)
            stream.seek(0)
            with subprocess.Popen(host, cwd=directory(host), env={**env, "SSBU_NET_HOST": "1"},
                                  stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as server:
                try:
                    self.assertTrue(select.select([server.stdout], [], [], 5)[0], "room startup timed out")
                    ready = server.stdout.readline()
                    if ready != b"JOINED\n":
                        self.fail((ready, server.communicate(timeout=3)))
                    client = subprocess.run(peer, cwd=directory(peer), input=records, capture_output=True,
                                            timeout=8, env={**env, "SSBU_NET_RELAY": "127.0.0.1:" + port})
                    if mismatch:
                        self.assertEqual(client.returncode, 2, (client.stdout, client.stderr))
                        self.assertIn(b"other mods", client.stdout)
                        self.assertNotIn(b"JOINED", client.stdout)
                    else:
                        self.assertEqual(client.returncode, 0, (client.stdout, client.stderr))
                        self.assertIn(b"RECEIVED", client.stdout)
                        out, err = server.communicate(timeout=3)
                        self.assertEqual(server.returncode, 0, (out, err))
                        self.assertIn(b"RECEIVED", out)
                finally:
                    if server.poll() is None:
                        server.terminate()
                        server.communicate(timeout=3)

    def test_guest_rounding_restored(self):
        subprocess.run([self.exe, "fp"], check=True, timeout=5)

    def test_join_versions_and_lobby_notices(self):
        # Use a local test responder, no account, external lobby, or player data.
        root, args, _ = self.fixture([], patches=0, result="room")
        for override in (None, "2", "3", "3oops"):
            protocol = 3 if override == "3" else 2
            for reason, words, expected in [
                    (8, b"Install the current release", b"Update SSU"),
                    (6, b"update OpenSmash to 0.6.4", b"Update SSU"),
                    (7, b"Invalid login", b"Sign in again"),
                    (6, b"Mods differ", b"OTHER")]:
                with self.subTest(override=override, reason=reason, words=words), \
                        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.bind(("127.0.0.1", 0))
                    sock.settimeout(4)
                    env = {"LC_ALL": "C", "SSBU_NET_BIND": "127.0.0.1",
                           "SSBU_NET_RELAY": "127.0.0.1:" + str(sock.getsockname()[1]),
                           "SSU_TEST_NOTICE": "1",
                           "SSBU_NET_UPNP": "0", "SSBU_NET_LAN": "0", "SSBU_NET_DIRECT": "0"}
                    if override is not None:
                        env["SSBU_NET_PROTOCOL"] = override
                    with subprocess.Popen([self.exe, *args], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as client:
                        try:
                            join, sender = sock.recvfrom(4096)
                            self.assertEqual(join[:4], b"SN" + bytes([protocol, 1]))
                            start = 116 if protocol == 3 else 118
                            if protocol == 2:
                                self.assertEqual(join[116:118], b"WS")
                            self.assertEqual(int.from_bytes(join[start:start+4], "big"), 5)
                            self.assertEqual(join[-4:], b"CV\x00\x03")
                            sock.sendto(join[:3] + b"\x03" + join[4:12] + bytes([reason])
                                        + words.ljust(64, bytes(1)), sender)
                            out, err = client.communicate(timeout=4)
                            self.assertEqual(client.returncode, 2, (out, err))
                            self.assertIn(expected, out)
                            self.assertNotIn(words, out)
                        finally:
                            if client.poll() is None:
                                client.terminate()
                                client.communicate(timeout=3)

    def test_crossplay_loopback_in_both_directions(self):
        for desktop_hosts in (True, False):
            for vanilla in (True, False):
                with self.subTest(desktop_hosts=desktop_hosts, vanilla=vanilla):
                    self.room(desktop_hosts, vanilla=vanilla)

    def test_crossplay_rejects_mismatched_mods_in_both_directions(self):
        for desktop_hosts in (True, False):
            for mismatch in ("resource", "plugin", "patches"):
                with self.subTest(desktop_hosts=desktop_hosts, mismatch=mismatch):
                    self.room(desktop_hosts, mismatch)

    def check_protocol(self, saved, menu, launch, **extra):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            user = root / "player"
            plugin = user / "skyline/dump/modules"
            plugin.mkdir(parents=True)
            config = user / "config/online_protocol.txt"
            # A stale desktop/legacy preference must not override SSU's shared config.
            (user / "online_protocol.txt").write_text("3")
            if saved is not None:
                config.parent.mkdir()
                config.write_bytes(saved)
            for player in (user, plugin):
                env = {"LC_ALL": "C", "SSU_CONFIG_ROOT": str(user), "SSU_PLAYER_DIR": str(player),
                       "SSBU_REGION_TEST_PINGS": "eu=200,na-east=100,sa=50", **extra}
                subprocess.run([self.settings, player, "protocol", f"{menu}{launch}"],
                               cwd=root, check=True, timeout=10, env=env)
                self.assertEqual(config.read_bytes() if config.exists() else None, saved)
                self.assertFalse((plugin / "config").exists())

    def test_netplay_defaults_to_two(self):
        for saved in (None, b"", b"# preference only\n", b"invalid", b"3oops", b"0", b"4"):
            with self.subTest(saved=saved):
                self.check_protocol(saved, 2, 2)

    def test_netplay_upgrade_keeps_explicit_selection(self):
        for saved, expected in [(b"2", 2), (b"3", 3), (b"# comment\r\n  3  \r\n", 3)]:
            with self.subTest(saved=saved):
                self.check_protocol(saved, expected, expected)

    def test_netplay_overrides_do_not_rewrite_preferences(self):
        self.check_protocol(b"3", 3, 2, SSBU_NET_PROTOCOL="2")
        self.check_protocol(b"2", 2, 3, SSBU_NET_PROTOCOL="3")
        self.check_protocol(b"3", 3, 3, SSBU_NET_PROTOCOL="oops")
        self.check_protocol(b"3", 3, 2, SSU_HDR_MODE="1")

    def test_lobby_settings_survive_player_switch_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            user = root / "player"
            plugin = user / "skyline/dump/modules"
            plugin.mkdir(parents=True)
            for setting in ("auto Squad", "lan", "host Friends", "127.0.0.1:39420 Custom", "off", "auto"):
                for player, operation, env in [(user, "save", {}), (plugin, "load", {"SSU_HDR_MODE": "1"}),
                                              (plugin, "load", {"SSU_HDR_MODE": "1", "SSU_HDR_NO_QUEUE": "1"}),
                                              (plugin, "load", {}), (user, "load", {})]:
                    subprocess.run([self.settings, player, operation, setting], check=True, cwd=root,
                                   timeout=10, env={**env, "SSU_CONFIG_ROOT": str(user), "SSU_PLAYER_DIR": str(player), "LC_ALL": "C",
                                                    "SSBU_REGION_TEST_PINGS": "eu=200,na-east=100,sa=50"})
            self.assertFalse((plugin / "config").exists())
            self.assertFalse((root / "config").exists())

    def test_vanilla_and_patch_marker(self):
        self.assertEqual(self.compare([]), b"\0")
        self.assertIn(b"ARCropolis code patches", self.compare([], 1))
        self.assertNotIn(b"ARCropolis", self.compare(["Costume"], 0))
        self.assertEqual(self.compare(["Costume"]), self.compare(["Costume"], 1))

    def test_desktop_only_libraries_do_not_partition_console_and_pc(self):
        layout = [("fighter/a/skin.bin", 21), ("plugin.nro", 39)]
        libraries = ("native/effects.dll", "native/audio.SO", "tools/helpers.DyLib")
        for mode in (0, 1):
            plain = self.compare(["Mixed"], patches=mode, layout=layout)
            for names in [(lib,) for lib in libraries] + [libraries]:
                with self.subTest(patches=mode, libraries=names):
                    self.assertEqual(plain, self.compare(["Mixed"], patches=mode, layout=layout, desktop_only=names))
        for path in ("fighter/a/skin.bin", "plugin.nro"):
            self.compare(["Mixed"], result="different", layout=layout, desktop_only=libraries,
                         change=lambda p: (p / path).unlink())

    def test_duplicate_build_remains_two_folders_across_platforms(self):
        layout = [("plugin.nro", 12288), ("fighter/test.bin", 1)]
        joined = self.compare(["Pack - One", "Pack - Two"], layout=layout, desktop_only=["native/extra.dll"])
        self.assertEqual(joined[0], 3)  # two folders plus code patches
        self.assertIn(b"Pack - One", joined)
        self.assertIn(b"Pack - Two", joined)

    def test_nested_costume_pack(self):
        layout = [(f"fighter/sonic/model/body/c01/Layer {i}.NUTEXB", i * 4096) for i in range(95)]
        layout.extend([("config.json", 72), ("info.toml", 123), ("preview.webp", 200)])
        self.assertEqual(self.compare(["Skin + Echo option"], layout=layout)[0], 2)

    def test_hdr_profile_matches_desktop_without_console_support_folders(self):
        names = ["hdr", "hdr-assets", "hdr-stages", "hdr-motion"]
        result = self.compare(names, layout=[("fighter/test/motion/body/c00/motion_list.bin", 160)])
        for name in names:
            self.assertIn(name.encode(), result)
        self.assertNotIn(b"900", result)
        self.assertNotIn(b"SSU_", result)

    def test_restricted_title_metadata_uses_descriptors(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "fighter").mkdir()
        (root / "config.json").write_bytes(b"{}")
        (root / "fighter/model.bin").write_bytes(b"test")
        expected = sorted(_net_files(root))
        with patch("os.lstat", side_effect=PermissionError(errno.EPERM, "Operation not permitted")):
            self.assertEqual(sorted(_net_files(root)), expected)
            with patch("os.open", side_effect=PermissionError(errno.EACCES, "Denied")):
                with self.assertRaises(PermissionError):
                    list(_net_files(root))
            (root / "alias").symlink_to(root / "config.json")
            with self.assertRaises(OSError):
                list(_net_files(root))
            (root / "alias").unlink()
            (root / "alias").symlink_to(root / "fighter", target_is_directory=True)
            with self.assertRaises(OSError):
                list(_net_files(root))

    def test_match_desktop_depth_boundary_and_still_validate_links(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        link = root / "loop"
        link.symlink_to(root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            list(_net_files(root))
        link.unlink()
        deep = root / ("sub/" * 17)
        deep.mkdir(parents=True)
        (deep / "ignored.bin").write_bytes(b"x")
        self.assertEqual(list(_net_files(root)), [])
        (deep / "loop").symlink_to(root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            list(_net_files(root))
        visible = "sub/" * 16 + "boundary.bin"
        outside = "sub/" * 17 + "extra.bin"
        self.compare(["Nested"], layout=[(visible, 1), (outside, 2)], change=lambda p: (p / outside).unlink())
        self.compare(["Nested"], layout=[(visible, 1), (outside, 2)], change=lambda p: (p / visible).unlink(),
                     result="different")

    def test_multiroot_and_overflow(self):
        self.assertEqual(self.compare(["Reskin - Body", "Reskin - HUD", "Étoile"])[0], 4)
        names = [f"Costume {i:02}" for i in range(36)]
        self.assertEqual(self.compare(names[:31])[0], 32)
        self.assertIn(b"and 6 more", self.compare(names))
        self.compare(names, result="different", change=lambda p: (p / "config.json").write_bytes(b"{}"))

    def test_missing_plugin_and_changed_file_do_not_match(self):
        self.compare(["Reskin"], result="different", change=lambda p: (p / "fighter/body.nutexb").write_bytes(b"other"))
        self.compare(["Pack"], result="different", change=lambda p: (p / "plugin.nro").write_bytes(b"fixture"))
        with self.assertRaises(FileNotFoundError):
            self.compare(["Missing"], change=shutil.rmtree)
        self.compare(["Empty"], result="different", change=lambda p: (p / "fighter/body.nutexb").unlink())

    def test_present_but_no_hashed_files_still_has_a_named_entry(self):
        empty = self.compare(["Options"], patches=0, layout=[])
        self.assertEqual(empty[0], 1)
        self.assertIn(b"Options", empty)
        self.assertEqual(empty, self.compare(["Options"], patches=0,
                         layout=[("info.toml", 12), ("README.md", 40), ("Preview.png", 5)]))
        self.assertNotEqual(empty, self.compare([], patches=0))

    def test_large_library_and_utf8_names(self):
        for count in (31, 32, 33, 64, 128):
            with self.subTest(count=count):
                names = [f"Costume {i:03}" for i in range(count)]
                self.assertEqual(self.compare(names, patches=0)[0], min(count, 32))
        self.compare(["Étoile, 🌙", "スキン", "Space + space", "𝄞", "¡Mod!"], layout=[("fighter/c00/á.bin", 3)])

    def test_plugin_stage_and_combo_match_desktop_without_extra_entries(self):
        guest = [("plugin.nro", 81920)]
        stage = [("database/stage.json", 337), ("stage/test/model.numdlb", 1190)]
        for pack in [guest, stage, guest + stage + [("config_param.toml", 90)]]:
            with self.subTest(pack=pack):
                self.assertEqual(self.compare(["Test mod"], layout=pack)[0], 2)
                self.assertEqual(self.compare(["Test mod"], layout=pack, patches=0)[0], 1)
        self.compare(["Test mod"], layout=guest, result="different",
                     change=lambda p: (p / "plugin.nro").write_bytes(b"changed"))
        self.compare(["Test mod"], layout=stage, result="different",
                     change=lambda p: (p / "database/stage.json").unlink())
