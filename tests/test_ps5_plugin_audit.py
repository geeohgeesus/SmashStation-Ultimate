"""Offline checks for the public plugin dependency inventory."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/dev"))
import ps5_plugin_audit as audit


class PluginInventory(unittest.TestCase):
    def test_mentions_are_not_dependencies(self):
        record = audit.compact({"_idRow": 43, "_aGame": {"_idRow": 6498},
                                "_sText": '<a href="https://github.com/ThatNintendoNerd/stage_config">Info</a>'
                                          ' about config_stage.toml and plugin.nro',
                                "_sName": "=a", "_aRequirements": [["Skyline", ""], ["SKYLINE", ""]]})
        self.assertNotIn("_sText", record)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for kind, sub in audit.CHANNELS.items():
                (root/sub).mkdir()
                (root/sub/"page-0001.json").write_text(json.dumps({"count": 1, "rows": [record]}))
            audit.report(root, root/"out")
            with (root/"out/components.csv").open(encoding="utf-8-sig") as f:
                groups = {row["Component"]: row for row in csv.DictReader(f)}
            self.assertEqual(groups["Stage Config"]["Mods declaring"], "0")
            self.assertEqual(groups["Stage Config"]["Mentions only"], "3")
            self.assertEqual(groups["Skyline"]["Mods declaring"], "1")
            self.assertEqual(groups["Skyline"]["Mentions only"], "0")
            self.assertEqual(audit.safe("  =a"), "'=a")

    def test_versioned_links_are_counted_but_not_automatically_approved(self):
        root = "https://github.com/ThatNintendoNerd/stage_config"
        self.assertEqual(audit.classify(["stage_config", root+"/releases/tag/v1.1.0"])[1:3],
                         ("Stage Config", "External or version-specific"))
        self.assertEqual(audit.classify(["stage_config", root+"/releases/latest"])[1:3],
                         ("Stage Config", "Optional plugin installer"))
        self.assertEqual(audit.classify(["Stage Config", "https://example.org/other"])[3], None)

    def test_partial_or_duplicate_snapshots_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"mod").mkdir()
            for n in (1, 2):
                (root/"mod"/f"page-{n}.json").write_text(json.dumps(
                    {"count": 2, "rows": [{"_idRow": 4, "nros": []}]}))
                with self.assertRaises(ValueError):
                    audit.records(root, "mod")
