"""Plugin builds and ordinary resource-only installs must stay independent."""
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path[:0] = [str(TOOLS/"ps5"/"launcher"), str(TOOLS/"ps5"), str(TOOLS)]
import mod_compat
import skyline_player as sp
import skyline_build as sb
import standalone


class SkylineTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = self.root/"library"
        self.book = dict(enabled=[], installed={}, generation="set-123")

    def test_profile_order_and_tamper(self):
        for key, name in reversed(list(sp.PACKAGES.items())):
            self.book["enabled"].append(key)
            self.book["installed"][key] = dict(title=name, skyline=name, folders=["000"], plugin_folder="000")
            path = self.lib/"files"/key/"000"/"plugin.nro"
            path.parent.mkdir(parents=True)
            path.write_bytes(name.encode())
            self.enterContext(patch.dict(mod_compat.PLUGINS, {name: hashlib.sha256(path.read_bytes()).hexdigest()}))
        self.assertEqual([n for n, _ in sp.selected(self.book, self.lib)], list(reversed(sp.PLUGINS)))
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Reinstall"):
            sp.selected(self.book, self.lib)

    def test_old_and_new_smashline_use_distinct_receipts_and_exact_digests(self):
        import skyline_deps
        from types import SimpleNamespace
        self.assertIn("/v2.0.1/", skyline_deps.DOWNLOADS["smashline"][0])
        old = b"0"*16 + b"NRO0" + b"old"
        new = b"0"*16 + b"NRO0" + b"new"
        path = self.root/"libsmashline_plugin.nro"
        native = SimpleNamespace(sha256=lambda data: hashlib.sha256(data).digest())
        releases = {"smashline": (path.name, hashlib.sha256(new).hexdigest())}
        with patch.object(sb, "RELEASES", releases), patch.object(sb, "SMASHLINE_200", hashlib.sha256(old).hexdigest()):
            self.assertNotEqual(sb.dependency_hashes(True), sb.dependency_hashes(False))
            self.assertFalse(sb.legacy_smashline(self.root))
            path.write_bytes(old)
            self.assertTrue(sb.legacy_smashline(self.root))
            self.assertEqual(sb.verified_sources(self.root,native)["smashline"],old)
            path.write_bytes(new)
            self.assertFalse(sb.legacy_smashline(self.root))
            self.assertEqual(sb.verified_sources(self.root,native)["smashline"],new)
            with self.assertRaises(ValueError):
                list(sb._verified_modules(self.root,native,legacy=True))
            path.write_bytes(b"0"*16 + b"NRO0" + b"other")
            with self.assertRaises(ValueError):
                sb.verified_sources(self.root,native)

    def test_single_slot_never_creates_an_echo(self):
        self.book["enabled"] = ["skin"]
        self.book["installed"]["skin"] = {"folders": ["000"]}
        self.assertEqual(sp.selected(self.book, self.lib), [])
        self.assertNotIn("ultimate_shadow", sb.registry_source())
        self.assertIn("rt_module_ultimate_shadow", sb.registry_source([*sb.RELEASES, "ultimate_shadow"]))

    def test_no_stale_character_entries(self):
        p = self.root/"player"/"skyline"/"dump"/"skyline"
        p.mkdir(parents=True)
        row = {"plugin":"ultimate_shadow", "kind":"ui_chara_db"}
        (p/"csk.json").write_text(json.dumps([row, dict(row, plugin="unrelated")]))
        with patch.object(standalone, "ROOT", str(self.root)):
            self.assertEqual(sp._entries(["thevisitorluigiiceball"]), [])
            self.assertEqual(sp._entries(["ultimate_shadow"]), [row])

    def test_cached_plugin_links_require_every_image(self):
        names = ["game.so", "p.reloc.bin"]
        digests = {}
        for name in names:
            (self.root/name).write_bytes(name.encode())
            digests[name] = hashlib.sha256(name.encode()).hexdigest()
        (self.root/"plugins-build.json").write_text(json.dumps(dict(identity="A", files=digests)))
        self.assertTrue(sp._complete(self.root,"A",names))
        self.assertFalse(sp._complete(self.root,"B",names))
        (self.root/names[1]).unlink()
        self.assertFalse(sp._complete(self.root,"A",names))
