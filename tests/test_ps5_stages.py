"""Exercise the PS5 stage format with synthetic data only."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path[:0] = [str(TOOLS / "ps5" / "launcher"), str(TOOLS)]
import prc
import service_mods
import stage_mods as stages


def example():
    ui = "ui_stage_example"
    redirects = {}
    for prefix, form in (("", "normal"), ("end_", "end"), ("battle_", "battle")):
        group = "normal" if not prefix else "battle"
        resources = {"stage_load_group_hash": "stage/example/" + group}
        redirects[prefix + "original"] = [{"ui_stage_id": ui, "resources": {form: resources}}]
    return {"stage_database_entries": [{
        "ui_stage_id": ui, "clone_from_ui_stage_id": "ui_stage_original",
        "name_id": "example", "ui_series_id": "ui_series_test",
    }], "stage_resource_redirection_entries": redirects}


def parse(doc):
    return stages.parse(json.dumps(doc).encode())


class StageTests(TestCase):
    def test_clone_preserves_original(self):
        h = prc.hash40
        row = (prc.STRUCT, [(h("ui_stage_id"), (prc.HASH, h("ui_stage_original"))),
                           (h("ui_series_id"), (prc.HASH, h("ui_series_test"))),
                           (h("name_id"), (prc.STRING, "original")),
                           (h("stage_place_id"), (prc.HASH, h("original")))])
        stock = prc.write((prc.STRUCT, [(stages.DB_ROOT, (prc.LIST, [row]))]))
        plan = parse(example())
        updated = stages.apply_db(stock, plan, "stage")
        rows = dict(prc.read(updated)[1])[stages.DB_ROOT][1]
        self.assertEqual(len(rows), 2)
        self.assertEqual(dict(rows[0][1]), dict(row[1]))
        self.assertEqual(dict(rows[1][1])[h("ui_stage_id")], (prc.HASH, h("ui_stage_example")))
        self.assertEqual(dict(rows[1][1])[h("stage_place_id")], (prc.HASH, h("original")))
        with self.assertRaises(stages.StageError):
            stages.apply_db(updated, plan, "stage")

    def test_three_routes_with_shared_group(self):
        plan = parse(example())
        groups = {"stage/" + name + "/" + form for name in ("original", "example")
                  for form in ("normal", "battle")}
        stages.check_assets(plan, groups.__contains__, lambda path: True, lambda *args: False)
        data = stages.stages_bin(plan)
        self.assertEqual(data[:8], b"SSUSTG01")
        self.assertEqual(len(data), 8 + 3 * 64)
        rows = stages.read_stages_bin(data)
        self.assertEqual(len({r[1] for r in rows}), 3)
        self.assertEqual([r[2] for r in rows].count(prc.hash40("stage/example/battle")), 2)
        with self.assertRaises(stages.StageError):
            stages.read_stages_bin(data[:-1])

    def test_incomplete_pack_and_unrelated_data(self):
        self.assertIsNone(parse({"other": []}))
        doc = example()
        del doc["stage_resource_redirection_entries"]["end_original"]
        with self.assertRaises(stages.StageError):
            parse(doc)

    def test_stage_routes_match_applied_tiles(self):
        with TemporaryDirectory() as temp, patch.object(service_mods, "ROOT", temp):
            folder = Path(temp) / "set-1"
            folder.mkdir()
            book = {"enabled": ["example"], "generation": "set-1"}
            self.assertFalse(service_mods.stage_routes(book))
            (folder / "stages.bin").write_bytes(stages.stages_bin(parse(example())))
            self.assertTrue(service_mods.stage_routes(book))
            applied = folder / "applied.json"
            applied.write_text(json.dumps({"stages": ["ui_stage_example"]}))
            names, table = service_mods._net_stages(folder)
            self.assertEqual(names, ("ui_stage_example",))
            self.assertEqual(table, (folder / "stages.bin").read_bytes())
            applied.write_text(json.dumps({"stages": ["ui_stage_wrong"]}))
            with self.assertRaisesRegex(ValueError, "routes"):
                service_mods._net_stages(folder)
