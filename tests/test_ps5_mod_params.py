"""PS5 parameter override preparation, without a console or mod code."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import errno

PS5 = Path(__file__).resolve().parents[1] / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5.parent)]
import mod_params
import paramconfig


class ModParams(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.stage = self.root / "stage"
        self.stage.mkdir()
        self.output = self.stage / "paramconfig.json"
        self.logs = []

    def pack(self, name, text=None):
        folder = self.root / name
        folder.mkdir()
        if text is not None:
            (folder / "config_param.toml").write_text(text, encoding="utf-8", newline="\n")
        return str(folder.resolve())

    def prepare(self, folders):
        return mod_params.prepare(folders, str(self.output.resolve()), self.logs.append)

    def saved(self):
        return json.loads(self.output.read_text(encoding="utf-8"))

    def test_no_config_writes_empty_entries_and_returns_zero(self):
        folder = self.pack("plain")
        self.assertEqual(self.prepare([folder]), 0)
        self.assertEqual(self.saved(), {"entries": []})

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs descriptor-based metadata")
    def test_config_when_lstat_is_denied(self):
        root = self.pack("first", 'kind = "luigi"\nslots = [-1]\n[[param_int]]\nparam = "jump_count"\nvalue = 3\n')
        with patch("os.lstat", side_effect=PermissionError(errno.EPERM, "Operation not permitted")):
            self.assertEqual(self.prepare([root]), 1)
        self.assertEqual(self.saved()["entries"][0][-1], 3)

    def test_stock_fighter_rows_match_upstream_and_keep_folder_order(self):
        first = self.pack("first", 'kind = "luigi"\nslots = [-1]\n\n[[param_float]]\nparam = "walk_speed_max"\nvalue = 1.5\n')
        second = self.pack("second", 'kind = "mario"\nslots = [0, 1]\n\n[[param_int]]\nparam = "jump_count"\nvalue = 3\n')
        expected = []
        for folder in (first, second):
            data = paramconfig.read_toml(os.path.join(folder, "config_param.toml"))
            expected.extend(paramconfig.entries_from_toml(data))
        self.assertEqual(self.prepare([first, second]), len(expected))
        self.assertEqual(self.saved()["entries"], expected)
        self.assertEqual(expected[0][0], 9)
        self.assertEqual(self.output.read_bytes().endswith(b"\n"), True)

    def test_unknown_custom_fighter_name_is_dropped_by_upstream(self):
        folder = self.pack("custom", 'kind = "waluigi"\nslots = [0]\n\n[[param_int]]\nparam = "jump_count"\nvalue = 3\n')
        self.assertEqual(self.prepare([folder]), 0)
        self.assertEqual(self.saved(), {"entries": []})

    def test_invalid_toml_and_nonfinite_values_are_skipped(self):
        bad = self.pack("bad", "kind = [")
        infinite = self.pack("inf", 'kind = "luigi"\nslots = [-1]\n\n[[param_float]]\nparam = "walk_speed_max"\nvalue = inf\n')
        good = self.pack("good", 'kind = "luigi"\nslots = [-1]\n\n[[param_int]]\nparam = "jump_count"\nvalue = 2\n')
        self.assertEqual(self.prepare([bad, infinite, good]), 1)
        row = self.saved()["entries"][0]
        self.assertEqual(row[0], 9)
        self.assertEqual(row[2], 0)
        self.assertEqual(row[5], 2)

    def test_relative_and_parent_paths_are_rejected(self):
        folder = self.pack("plain")
        with self.assertRaises(ValueError):
            mod_params.prepare(["relative-pack"], str(self.output.resolve()), self.logs.append)
        with self.assertRaises(ValueError):
            mod_params.prepare([folder], "paramconfig.json", self.logs.append)
        escaped = str(self.stage.resolve()) + os.sep + ".." + os.sep + "paramconfig.json"
        with self.assertRaises(ValueError):
            mod_params.prepare([folder], escaped, self.logs.append)
        self.assertFalse(self.output.exists())

    def test_oversized_toml_is_skipped(self):
        folder = Path(self.pack("huge"))
        (folder / "config_param.toml").write_bytes(b"#" * (mod_params.MAX_TOML_BYTES + 1))
        self.assertEqual(self.prepare([str(folder.resolve())]), 0)
        self.assertEqual(self.saved(), {"entries": []})


if __name__ == "__main__":
    unittest.main()
