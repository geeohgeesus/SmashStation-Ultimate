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
    def test_stock_series_change_creates_no_extra_stage_or_route(self):
        import mods
        from types import SimpleNamespace
        change = {"ui_stage_id": "ui_stage_original", "ui_series_id": "ui_series_retro"}
        series = {"ui_series_id": "ui_series_retro", "clone_from_series_id": "ui_series_other",
                  "name_id": "retro", "shown_as_series_in_directory": False,
                  "is_patch": False, "dlc_chara_id": ""}
        one = parse({"stage_database_entries": [change], "series_database_entries": [series]})
        plan = stages.combine([("Theme", "database/theme.json", one)])
        h = prc.hash40
        stages.check_stock(plan, {h("ui_stage_original")}, {h("ui_series_other")})
        self.assertEqual(stages.rows(plan), [])
        self.assertEqual(len(stages.tiles(plan)), 2)
        with self.assertRaisesRegex(stages.StageError, "missing select-screen image"):
            stages.check_assets(plan, lambda x: True, lambda x: False, lambda *a: True)
        with TemporaryDirectory() as temp:
            route = Path(temp) / "stages.bin"
            route.write_bytes(stages.stages_bin(parse(example())))
            mods.write_stages(SimpleNamespace(work=temp), plan)
            self.assertFalse(route.exists())
        row = [(h("ui_stage_id"), (prc.HASH, h("ui_stage_original"))),
               (h("ui_series_id"), (prc.HASH, h("ui_series_other"))),
               (h("stage_place_id"), (prc.HASH, h("original")))]
        stock = prc.write((prc.STRUCT, [(stages.DB_ROOT, (prc.LIST, [(prc.STRUCT, row)]))]))
        def read(data):
            return [dict(r) for _, r in dict(prc.read(data)[1])[stages.DB_ROOT][1]]
        result = read(stages.apply_db(stock, plan, "stage"))
        expected = read(stock)
        expected[0][h("ui_series_id")] = (prc.HASH, h("ui_series_retro"))
        self.assertEqual(result, expected)
        self.assertEqual(read(stock)[0][h("ui_series_id")], (prc.HASH, h("ui_series_other")))

    def test_stock_music_fields_preserve_types_and_leave_clones_alone(self):
        h = prc.hash40
        doc = example()
        edit = {"ui_stage_id": "ui_stage_original", "ui_series_id": "ui_series_retro",
                "bgm_set_id": "bgmsmashbtl", "bgm_setting_no": 2, "bgm_selector": True}
        doc["stage_database_entries"].append(edit)
        row = (prc.STRUCT, [(h("ui_stage_id"), (prc.HASH, h("ui_stage_original"))),
                            (h("ui_series_id"), (prc.HASH, h("ui_series_other"))),
                            (h("bgm_set_id"), (prc.HASH, h("old_set"))),
                            (h("bgm_setting_no"), (prc.U8, 6)),
                            (h("bgm_selector"), (prc.BOOL, False)),
                            (h("name_id"), (prc.STRING, "original"))])
        stock = prc.write((prc.STRUCT, [(stages.DB_ROOT, (prc.LIST, [row]))]))
        updated = stages.apply_db(stock, parse(doc), "stage")
        before, clone = [dict(r) for _, r in dict(prc.read(updated)[1])[stages.DB_ROOT][1]]
        self.assertEqual(before[h("bgm_set_id")], (prc.HASH, h("bgmsmashbtl")))
        self.assertEqual(before[h("bgm_setting_no")], (prc.U8, 2))
        self.assertEqual(before[h("bgm_selector")], (prc.BOOL, True))
        for field in stages.MUSIC_FIELDS:
            self.assertEqual(clone[h(field)], dict(row[1])[h(field)])
        for bad in ({"bgm_set_id": "../bad"}, {"bgm_setting_no": 256},
                    {"bgm_setting_no": True}, {"bgm_selector": 1}, {"bgm_select": False}):
            with self.subTest(bad=bad), self.assertRaises(stages.StageError):
                stages.apply_db(stock, parse({"stage_database_entries": [dict(edit, **bad)]}), "stage")

    def test_stock_series_change_and_new_tile_keep_distinct_routes(self):
        doc = example()
        doc["stage_database_entries"].append({"ui_stage_id": "ui_stage_original",
                                              "ui_series_id": "ui_series_other"})
        one = parse(doc)
        self.assertEqual(len(one["stages"]), 1)
        self.assertEqual(len(one["stock_edits"]), 1)
        self.assertEqual({r[0] for r in stages.rows(one)}, {prc.hash40("ui_stage_example")})
        del doc["stage_resource_redirection_entries"]
        with self.assertRaises(stages.StageError):
            parse(doc)

    def test_edits_do_not_use_redirect_capacity(self):
        doc = {"stage_database_entries": [{"ui_stage_id": f"ui_stage_tile_{i}", "disp_order": -1}
                                          for i in range(43)],
               "stage_resource_redirection_entries": {}}
        for i in range(stages.MAX_ENTRIES + 1):
            item = json.loads(json.dumps(example()).replace("ui_stage_example", f"ui_stage_new_{i}"))
            doc["stage_database_entries"].extend(item["stage_database_entries"])
            for place, group in item["stage_resource_redirection_entries"].items():
                doc["stage_resource_redirection_entries"].setdefault(place, []).extend(group)
            if i + 1 == stages.MAX_ENTRIES:
                plan = parse(doc)
                self.assertEqual(len(plan["stock_edits"]), 43)
                self.assertEqual(len(stages.rows(plan)), 96)
        with self.assertRaisesRegex(stages.StageError, "added stages"):
            parse(doc)

    def test_short_tile_name_requires_an_identical_full_entry(self):
        full = {"ui_stage_id": "ui_stage_random_normal", "disp_order": -1}
        short = dict(full, ui_stage_id="stage_random_normal")
        for order in ([short, full], [full, short]):
            plan = parse({"stage_database_entries": order})
            self.assertEqual(plan["stock_edits"], [full])
            self.assertEqual(stages.rows(plan), [])
        for bad in ([short], [short, short, full], [short, dict(full, disp_order=0)],
                    [full, dict(short, disp_order=True)], [full, full], [{"ui_stage_id": "ui_stage_a"}]):
            with self.subTest(entries=bad), self.assertRaises(stages.StageError):
                parse({"stage_database_entries": bad})

    def test_menu_selection_must_reference_stock_targets(self):
        h = prc.hash40
        edit = dict(ui_stage_id="ui_stage_a", disp_order=-1, secret_stage_place_id="test",
                    secret_command_id="test_cmd", secret_command_id_joycon="test_cmd")
        row = [(h("ui_stage_id"), (prc.HASH, h("ui_stage_a"))),
               (h("stage_place_id"), (prc.HASH, h("test"))), (h("disp_order"), (prc.I8, 42)),
               (h("secret_stage_place_id"), (prc.HASH, h("default"))),
               (h("secret_command_id"), (prc.HASH, h("test_cmd"))),
               (h("secret_command_id_joycon"), (prc.HASH, h("test_cmd")))]
        stock = prc.write((prc.STRUCT, [(stages.DB_ROOT, (prc.LIST, [(prc.STRUCT, row)]))]))
        def change(item):
            plan = parse({"stage_database_entries": [item]})
            stages.check_stock(plan, {h("ui_stage_a")}, set())
            return stages.apply_db(stock, plan, "stage")
        updated = dict(dict(prc.read(change(edit))[1])[stages.DB_ROOT][1][0][1])
        self.assertEqual(updated[h("disp_order")], (prc.I8, -1))
        self.assertEqual(updated[h("secret_stage_place_id")], (prc.HASH, h("test")))
        for field in ("ui_stage_id", *stages.SECRET_TARGETS):
            with self.subTest(field=field), self.assertRaises(stages.StageError):
                change(dict(edit, **{field: "ui_stage_missing"}))
        with self.assertRaises(stages.StageError):
            change(dict(edit, disp_order=128))
        del edit["secret_command_id"]
        with self.assertRaises(stages.StageError):
            change(edit)

    def test_reject_duplicate_or_unknown_series_changes(self):
        edit = {"ui_stage_id": "ui_stage_original", "ui_series_id": "ui_series_other"}
        doc = {"stage_database_entries": [edit]}
        one = parse(doc)
        with self.assertRaises(stages.StageError):
            stages.combine([("First", "a", one), ("Second", "b", one)])
        with self.assertRaises(stages.StageError):
            stages.check_stock(one, set(), {prc.hash40("ui_series_other")})
        with self.assertRaises(stages.StageError):
            stages.check_stock(one, {prc.hash40("ui_stage_original")}, set())
        with self.assertRaises(stages.StageError):
            parse(dict(doc, stage_resource_redirection_entries=None))
        with self.assertRaises(stages.StageError):
            parse({"stage_database_entries": [edit, edit]})
        with self.assertRaises(stages.StageError):
            parse({"stage_database_entries": [dict(edit, name_id="no_clone")]})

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
