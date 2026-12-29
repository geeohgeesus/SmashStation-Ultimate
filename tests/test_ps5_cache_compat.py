"""Check compiler compatibility and exception lookups without any game data."""
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path[:0] = [str(TOOLS), str(TOOLS / "ps5/launcher")]
from cache_compat import PREVIOUS, compatible
from lift import ANY_SP, Lifter, landing_starts
from startup_build import cached_unit


class VerifiedResume(unittest.TestCase):
    def test_no_mixed_receipts_or_unrelated_builds_after_logging_changes(self):
        from cache_compat import PUBLIC_105, FILTERED_TEST, STORAGE_TEST, OVERLAY_TEST, CACHE_106, stock_player_identity
        def receipt(ids):
            return dict(compiler=ids[0], fighter=ids[1], console=ids[2], program={"main": "main"}, interface="stub")
        current = receipt(CACHE_106)
        for prior in (PUBLIC_105, FILTERED_TEST, STORAGE_TEST, OVERLAY_TEST):
            stored = receipt(prior)
            self.assertTrue(stock_player_identity(stored, current))
            self.assertFalse(stock_player_identity(current, stored))
            for key in current:
                self.assertFalse(stock_player_identity(dict(stored, **{key: "changed"}), current))
                self.assertFalse(stock_player_identity(stored, dict(current, **{key: "changed"})))
            for i, abi in enumerate(prior):
                for j, new in enumerate(CACHE_106):
                    self.assertEqual(compatible(abi, new), i == j)
        mixed = dict(receipt(PUBLIC_105), fighter=FILTERED_TEST[1])
        self.assertFalse(stock_player_identity(mixed, current))

    def test_no_cross_compiler_or_reverse_reuse(self):
        self.assertEqual(len(PREVIOUS), 2)
        for current, prior in PREVIOUS.items():
            self.assertTrue(compatible(current, current))
            self.assertTrue(compatible(prior, current))
            self.assertFalse(compatible(current, prior))
            self.assertFalse(compatible(prior, "other"))
            self.assertFalse(compatible("other", current))
            for alternate in PREVIOUS:
                if current != alternate:
                    self.assertFalse(compatible(prior, alternate))

    def test_compatible_compiler_still_checks_source_and_bytes(self):
        with TemporaryDirectory() as d:
            folder = Path(d)
            compiler = SimpleNamespace(sha256=lambda b: hashlib.sha256(b).digest())
            for current, prior in PREVIOUS.items():
                data = b"synthetic test object"
                record = {"abi": prior, "input": "source", "object": hashlib.sha256(data).hexdigest()}
                (folder / "unit.json").write_text(json.dumps(record))
                (folder / "unit.o").write_bytes(data)
                self.assertEqual(cached_unit(d, "unit", "source", compiler, current), (data, record))
                self.assertIsNone(cached_unit(d, "unit", "changed", compiler, current))
                (folder / "unit.o").write_bytes(data[:-1])
                self.assertIsNone(cached_unit(d, "unit", "source", compiler, current))


class ExceptionLookup(unittest.TestCase):
    def test_all_boundaries_match_the_linear_path(self):
        sites = [(i * 16, i * 16 + 12, (i % 2) * ANY_SP + i * 4) for i in range(128)]
        linear = SimpleNamespace(sites=sites, site_starts=None, fstart=8, fend=420, base=0)
        indexed = SimpleNamespace(**vars(linear))
        indexed.site_starts = landing_starts(sites)
        self.assertIsNotNone(indexed.site_starts)
        for ret in range(0, 2080):
            self.assertEqual(Lifter.landing(indexed, ret, "call"), Lifter.landing(linear, ret, "call"))

    def test_unsorted_empty_and_overlapping_ranges_keep_the_old_path(self):
        ordered = [(i * 4, i * 4 + 4, 1) for i in range(50)]
        self.assertIsNotNone(landing_starts(ordered))
        for other in ([], ordered[:3], ordered[::-1], ordered + [(199, 203, 2)], ordered + [(200, 200, 0)]):
            self.assertIsNone(landing_starts(other))
