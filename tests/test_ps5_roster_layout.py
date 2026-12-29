"""Roster placement fixtures contain only synthetic configuration rows."""
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path[:0] = [str(TOOLS), str(TOOLS/"ps5/launcher")]
import csk
import css_layout
import mods
import prc
import service_mods


def db(rows):
    entries = prc.List((prc.STRUCT, prc.Struct([
        (mods.UI_CHARA_ID, (prc.HASH, uid)),
        (prc.hash40("disp_order"), (prc.I8, position)),
        (prc.hash40("is_boss"), (prc.BOOL, boss)),
    ])) for uid, position, boss in rows)
    return prc.write((prc.STRUCT, prc.Struct([(csk.DB_ROOT, (prc.LIST, entries))])))


class RosterLayout(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.table = Mock()
        self.table.file_targets.return_value = [(1, 1)]
        self.table.original.return_value = db([(1, 0, False), (2, 1, False), (3, -1, False)])
        self.path = self.root/"roster.prc"
        self.chosen = {csk.CHARA_DB:(csk.CHARA_DB, self.path, "roster")}

    def test_repeated_sort_order_and_hidden_reserves(self):
        rows = [(1, 1, False), (2, 0, False), (3, -1, False), (4, 2, True)]
        rows += [(i, 127, False) for i in range(5, 65)]
        rows += [(5, 87, False), (88, -1, False)]
        self.path.write_bytes(db(rows))
        self.assertEqual(mods.roster_additions(self.table, self.chosen, {}, {}, []), 60)
        for tournament in (True, False):
            for count in range(92, 152):
                sizes, tile = css_layout.plan(count, tournament)
                self.assertEqual(sum(sizes), count)
                self.assertLessEqual(len(sizes), 13)
                self.assertIn(tile, range(9, 100))

    def test_patches_change_visibility_and_preserve_load_order(self):
        path = self.root/"entry.prcxml"
        path.write_text('<struct><list hash="db_root"><struct index="2">'
                        '<sbyte hash="disp_order">1</sbyte></struct></list></struct>')
        changes = {csk.CHARA_DB:[("ui_chara_db.prcxml",path,"pack",None)]}
        self.assertEqual(mods.roster_additions(self.table, {}, changes, {}, []), 1)
        changes[csk.CHARA_DB].append(("late.prcx",self.path,"later",None))
        self.path.write_bytes(db([(1,0,False),(2,1,False),(3,-1,False)]))
        self.assertEqual(mods.roster_additions(self.table, {}, changes, {}, []), 0)

    def test_invalid_roster_is_not_published(self):
        self.path.write_bytes(b"incomplete")
        with self.assertRaisesRegex(mods.Error, "character roster"):
            mods.roster_additions(self.table, self.chosen, {}, {}, [])
        self.table.reset_mock()
        self.assertEqual(mods.roster_additions(self.table, {}, {}, {}, []), 0)
        self.table.original.assert_not_called()

    def test_installed_grid_wins_and_no_duplicate_plugin_slots(self):
        tree = mods.Tree(str(self.root))
        folder = self.root/"generated"
        with patch.object(mods, "select_screen_count", return_value=(60,True)):
            self.assertEqual(mods.select_screen(tree, [], self.table, folder, Mock(), roster_extra=60), [])
        with patch.object(mods, "select_screen_count", return_value=(60,False)), \
                patch.object(css_layout, "write_mod") as write:
            self.table.original.return_value = b"fixture"
            folder.mkdir(exist_ok=True)
            write.side_effect = lambda *args: folder.mkdir(exist_ok=True)
            self.assertEqual(len(mods.select_screen(tree, [], self.table, folder, Mock(), roster_extra=60)), 2)
            self.assertEqual(write.call_args.args[1],151)

    def test_active_ftp_roster_rebuilds_once(self):
        key = "0-1-" + "a"*32
        book = dict(enabled=[key], installed={key:dict(folders=["000"])}, stage_layout=service_mods.STAGE_LAYOUT)
        src = self.root/"files"/key/"000"/csk.CHARA_DB
        src.parent.mkdir(parents=True)
        src.write_bytes(b"test")
        with patch.object(service_mods, "ROOT", str(self.root)), patch.object(service_mods, "state", return_value=book), \
                patch.object(service_mods, "apply_enabled") as apply, patch.dict(os.environ, OPENSMASH_SESSION_MODE="local"):
            service_mods.refresh_stage_layout(Mock())
            apply.assert_called_once_with(book, [key], at_start=True)
            book["roster_layout"] = service_mods.ROSTER_LAYOUT
            service_mods.refresh_stage_layout(Mock())
            self.assertEqual(apply.call_count, 1)
