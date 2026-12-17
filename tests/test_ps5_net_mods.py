"""Exercise the PC and PS5 relay paths on identical and mismatched synthetic installs."""
import json
import os
from pathlib import Path
import shutil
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
        subprocess.run(["clang", "-std=gnu11", "-fshort-wchar", "-ffunction-sections", "-fdata-sections",
                        "-Iruntime/linux/include", "-Iruntime/macos/include", "-Iruntime", "-O1", "-pthread",
                        "tools/dev/ps5netmodtest.c", "runtime/linux/win32.c", "-Wl,--gc-sections", "-lm",
                        "-o", cls.exe], cwd=Path(__file__).resolve().parents[1], check=True, timeout=90)

    def compare(self, names, patches=-1, result="same", change=None, layout=None):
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
            for excluded in ("info.toml", ".cache", "Preview.png", "README.md", "native.dll", "a.so", "b.dylib"):
                (path / excluded).write_bytes(b"ignored")
            if layout:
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
            try:
                records.extend(f"{i} {size} {rel}\n" for rel, size in _net_files(folder))
            except FileNotFoundError:
                if result != "invalid":
                    raise
        def run(exe):
            p = subprocess.run([exe, *args], cwd=root, capture_output=True, input="".join(records).encode(),
                               timeout=10, env={"LC_ALL": "C"})
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout
        out = run(self.exe)
        if os.environ.get("SSU_PC_REFERENCE"):
            self.assertEqual(out, run(os.environ["SSU_PC_REFERENCE"]))
        return bytes.fromhex(out.split()[1].decode())

    def test_vanilla_and_patch_marker(self):
        self.assertEqual(self.compare([]), b"\0")
        self.assertIn(b"ARCropolis code patches", self.compare([], 1))
        self.assertNotIn(b"ARCropolis", self.compare(["Costume"], 0))
        self.assertEqual(self.compare(["Costume"]), self.compare(["Costume"], 1))

    def test_nested_costume_pack(self):
        layout = [(f"fighter/sonic/model/body/c01/Layer {i}.NUTEXB", i * 4096) for i in range(95)]
        layout.extend([("config.json", 72), ("info.toml", 123), ("preview.webp", 200)])
        self.assertEqual(self.compare(["Skin + Echo option"], layout=layout)[0], 2)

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

    def test_no_fallback_on_link_or_depth_limit(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        link = root / "loop"
        link.symlink_to(root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            list(_net_files(root))
        link.unlink()
        (root / ("sub/" * 17)).mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "too deep"):
            list(_net_files(root))

    def test_multiroot_and_overflow(self):
        self.assertEqual(self.compare(["Reskin - Body", "Reskin - HUD", "Étoile"])[0], 4)
        names = [f"Costume {i:02}" for i in range(36)]
        self.assertEqual(self.compare(names[:31])[0], 32)
        self.assertIn(b"and 6 more", self.compare(names))
        self.compare(names, result="different", change=lambda p: (p / "config.json").write_bytes(b"{}"))

    def test_missing_plugin_and_changed_file_do_not_match(self):
        self.compare(["Reskin"], result="different", change=lambda p: (p / "fighter/body.nutexb").write_bytes(b"other"))
        self.compare(["Pack"], result="different", change=lambda p: (p / "plugin.nro").write_bytes(b"fixture"))
        self.compare(["Missing"], result="invalid", change=shutil.rmtree)
        self.compare(["Empty"], result="invalid", change=lambda p: (p / "fighter/body.nutexb").unlink())
