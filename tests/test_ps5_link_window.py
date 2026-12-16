"""Compare PS5 scheduling windows using synthetic modules and independent compiler instances."""
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PS5 = ROOT / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent), str(ROOT / "tests")]
import full_program as candidate
import unit_queue
from startup_build import cached_unit
import test_ps5_full_program as full_tests

_spec = importlib.util.spec_from_file_location("one_group", PS5 / "launcher/full_program.py")
baseline = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(baseline)
baseline.PART_WINDOW = 1

LAYOUT = {"main": {"functions": [4 * i for i in range(45)], "calls": {0: [4, 0x100000]},
                   "tries": [8, 4 * 30]},
          "subsdk0": {"functions": [0, 4]}, "sdk": {"functions": [0, 4, 8], "calls": {4: [8]}}}
BATCH = 4  # synthetic LINK_BATCH: main has 45 units = 11 full groups and a 1-unit tail


class RecordingCompiler(full_tests.FakeCompiler):
    """FakeCompiler that records every link input and whether tickets were open."""

    def __init__(self, drop=()):
        super().__init__(drop)
        self.link_inputs, self.open_at_link = [], []

    def link_objects(self, objects):
        self.link_inputs.append(tuple(hashlib.sha256(o).hexdigest() for o in objects))
        self.open_at_link.append(len(getattr(self, "open", {})))
        return super().link_objects(objects)


class SerialCompiler(RecordingCompiler):
    """Only the existing compile_unit API."""


class ParallelCompiler(RecordingCompiler):
    """Fake native pool with completion-order collection."""

    def __init__(self, workers=4, wide=True, window=True, wait=True, fail=(), pick="last"):
        super().__init__()
        self.workers, self.wide, self.fail, self.pick = workers, wide, set(fail), pick
        self.open, self.events, self.peak, self.next = {}, [], 0, 0
        if window:
            self.compiler_window = lambda: (workers + workers // 2, self.wide)
        if wait:
            self.wait_compiled = self._wait

    def _wait(self, tickets):
        self.events.append(("wait", len(tickets)))
        return len(tickets) - 1 if self.pick == "last" else 0

    def compiler_workers(self):
        return self.workers

    def compile_unit(self, source, cpp, compact=False):
        if self.open:
            raise AssertionError("serial compile with tickets outstanding")
        self.events.append(("serial", source))
        return super().compile_unit(source, cpp, compact)

    def submit_unit(self, source, cpp, compact):
        self.next += 1
        self.open[self.next] = (source, cpp, compact)
        self.peak = max(self.peak, len(self.open))
        self.events.append(("submit", source))
        return self.next

    def finish_unit(self, ticket):
        source, cpp, compact = self.open.pop(ticket)
        self.events.append(("finish", source))
        if source in self.fail:
            raise RuntimeError("native compile failed")
        return super().compile_unit(source, cpp, compact)


def build(module, folder, compiler, layout=LAYOUT, batch=BATCH, hooks=None):
    hooks = hooks or {}
    with patch.object(module, "GameModule", full_tests.game_modules(layout)), \
            patch.object(module.recomp, "hook_imports", lambda mods, graphs=None: set()), \
            patch.object(module.recomp, "hookable", lambda name: hooks.get(name, [])), \
            patch.object(module.recomp, "inline_points", lambda name: []), \
            patch.object(module.recomp, "plugin_patches", lambda name: []), \
            patch.object(module, "UNIT_BUDGET", 1), \
            patch.object(module, "LINK_BATCH", batch):
        return module.build_full_program(full_tests.Archive(), folder, compiler, "abi-1", compiler.messages.append)


def tree(folder):
    root = Path(folder, "full")
    return {str(p.relative_to(root)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


class DrainSpy:
    """Counts UnitQueue.drain calls and checks the queue state afterwards."""

    def __init__(self):
        self.calls = []
        self.original = unit_queue.UnitQueue.drain

    def __enter__(self):
        spy = self

        def drain(queue):
            spy.original(queue)
            spy.calls.append((len(queue._pending), queue.outstanding))
        unit_queue.UnitQueue.drain = drain
        return self

    def __exit__(self, *exc):
        unit_queue.UnitQueue.drain = self.original
        return False


class LinkSpy:
    def __init__(self, module):
        self.module, self.original, self.parts, self.open_at_part = module, module.link_part, [], []

    def __enter__(self):
        spy = self

        def link_part(out, index, objects, compiler, abi):
            spy.parts.append((index, tuple(hashlib.sha256(o).hexdigest() for o in objects)))
            spy.open_at_part.append(len(getattr(compiler, "open", {})))
            if any(o is None for o in objects):
                raise AssertionError("part linked with an unfinished unit")
            return spy.original(out, index, objects, compiler, abi)
        self.module.link_part = link_part
        return self

    def __exit__(self, *exc):
        self.module.link_part = self.original
        return False


def run(module, compiler, **kw):
    with tempfile.TemporaryDirectory() as folder, DrainSpy() as drains, LinkSpy(module) as links:
        result = build(module, folder, compiler, **kw)
        files = tree(folder)
    return result, files, list(links.parts), list(links.open_at_part), len(drains.calls)


class ReducedBarrierTests(unittest.TestCase):
    def compare(self, make, **kw):
        base = run(baseline, make(), **kw)
        cand = run(candidate, make(), **kw)
        self.assertEqual(cand[1], base[1], "cache files differ from the current full_program")
        self.assertEqual(cand[2], base[2], "part link groups differ from the current full_program")
        self.assertEqual([n for n, _ in cand[0].items()], ["main", "subsdk0", "sdk"])
        self.assertFalse(any(cand[3]), "candidate linked a part with tickets outstanding")
        return base, cand

    def test_out_of_order_completions_keep_parts_and_caches_identical(self):
        for pick in ("last", "first"):
            base, cand = self.compare(lambda: ParallelCompiler(workers=4, wide=True, pick=pick))
            main_parts = [p for p in cand[2]]
            sizes = [len(objs) for _, objs in main_parts]
            self.assertEqual(sizes[:11], [BATCH] * 11)
            self.assertEqual(sizes[11], 45 - 11 * BATCH)
            self.assertEqual([i for i, _ in main_parts[:12]], list(range(12)))
            self.assertLess(cand[4], base[4], "candidate should drain less often")

    def test_several_groups_in_flight_before_a_drain(self):
        with patch.object(candidate, "PART_WINDOW", 4):
            base, cand = self.compare(lambda: ParallelCompiler(workers=4, wide=True))
        # baseline: one drain per boundary (11 boundaries in main) plus the ends.
        self.assertLessEqual(cand[4], base[4] - 6)

    def test_window_of_one_matches_baseline_drains(self):
        with patch.object(candidate, "PART_WINDOW", 1):
            base, cand = self.compare(lambda: ParallelCompiler(workers=4, wide=True))
        self.assertEqual(cand[4], base[4])

    def test_cached_second_run_matches(self):
        with tempfile.TemporaryDirectory() as fb, tempfile.TemporaryDirectory() as fc:
            build(baseline, fb, ParallelCompiler(workers=4))
            build(candidate, fc, ParallelCompiler(workers=4))
            again_b, again_c = ParallelCompiler(workers=4), ParallelCompiler(workers=4)
            rb, rc = build(baseline, fb, again_b), build(candidate, fc, again_c)
            self.assertEqual(tree(fb), tree(fc))
            self.assertEqual(list(rb), list(rc))
            self.assertEqual(again_c.next, 0, "cached run submitted units")
            self.assertEqual(again_c.link_inputs, [])
            self.assertEqual(again_b.link_inputs, [])
            # Damaged module object: parts and units come back from their caches.
            Path(rc["main"]).write_bytes(b"damaged")
            repair = ParallelCompiler(workers=4)
            with LinkSpy(candidate) as links:
                build(candidate, fc, repair)
            self.assertEqual(repair.next, 0)
            self.assertEqual(tree(fb), tree(fc))
            self.assertTrue(links.parts)

    def test_held_object_limit_bounds_groups_in_flight(self):
        with patch.object(candidate, "HELD_PARTS", 1):
            base, cand = self.compare(lambda: ParallelCompiler(workers=4, wide=True))
        # Outputs already match. The count can differ by one because a mid-group limit
        # drain replaces the drain at the following boundary.
        self.assertGreaterEqual(cand[4], base[4] - 1, "a tiny held-object limit should drain at nearly every boundary")
        with patch.object(candidate, "HELD_PARTS", 1), patch.object(candidate, "PART_WINDOW", 4):
            wide = run(candidate, ParallelCompiler(workers=4, wide=True))
        with patch.object(candidate, "PART_WINDOW", 1):
            one = run(candidate, ParallelCompiler(workers=4, wide=True))
        self.assertEqual(wide[2], one[2])

    def test_outstanding_tickets_and_held_groups_stay_bounded(self):
        compiler = ParallelCompiler(workers=4, wide=True)
        seen = []
        original = candidate.link_part

        def link_part(out, index, objects, comp, abi):
            seen.append(len(comp.open))
            return original(out, index, objects, comp, abi)
        submit = compiler.submit_unit

        def submit_unit(source, cpp, compact):
            ticket = submit(source, cpp, compact)
            self.assertLessEqual(len(compiler.open), 6)
            return ticket
        compiler.submit_unit = submit_unit
        with tempfile.TemporaryDirectory() as folder, patch.object(candidate, "link_part", link_part):
            build(candidate, folder, compiler)
        self.assertFalse(any(seen))
        self.assertFalse(compiler.open)

    def test_low_memory_and_serial_fallbacks_behave_like_baseline(self):
        makers = {
            "low-memory wide=False": lambda: ParallelCompiler(workers=4, wide=False),
            "no compiler_window": lambda: ParallelCompiler(workers=4, window=False),
            "no wait_compiled": lambda: ParallelCompiler(workers=4, wait=False),
            "one worker": lambda: ParallelCompiler(workers=1),
            "serial API": SerialCompiler,
        }
        for label, make in makers.items():
            with self.subTest(label):
                base, cand = self.compare(make)
                self.assertEqual(cand[4], base[4], label + ": drain count differs")

    def test_giant_sources_keep_serial_handling_and_outputs(self):
        for wide in (True, False):
            with self.subTest(wide=wide), patch.object(unit_queue, "GIANT_SOURCE", 40):
                base_c, cand_c = ParallelCompiler(workers=4, wide=wide), ParallelCompiler(workers=4, wide=wide)
                base, cand = run(baseline, base_c), run(candidate, cand_c)
                self.assertEqual(cand[1], base[1])
                self.assertEqual(cand[2], base[2])
                self.assertEqual([e for e in cand_c.events if e[0] == "serial"],
                                 [e for e in base_c.events if e[0] == "serial"])
                self.assertTrue([e for e in cand_c.events if e[0] == "serial"])
                self.assertFalse(any(cand[3]))

    def test_failure_drains_tickets_links_nothing_concurrently_and_recovers(self):
        probe = ParallelCompiler(workers=4, wide=True)
        with tempfile.TemporaryDirectory() as scratch:
            build(candidate, scratch, probe)
        submitted = [s for k, s in probe.events if k == "submit"]
        for position in (2, 4 * 5 + 1, 4 * 9):
            with self.subTest(position=position), tempfile.TemporaryDirectory() as folder:
                broken = ParallelCompiler(workers=4, wide=True, fail={submitted[position]})
                with LinkSpy(candidate) as links, self.assertRaises(RuntimeError):
                    build(candidate, folder, broken)
                self.assertFalse(broken.open, "tickets left open after failure")
                self.assertFalse(any(links.open_at_part))
                self.assertFalse(Path(folder, "full", "main", "main.o").exists())
                out = Path(folder, "full", "main")
                cached = [p for p in out.glob("unit-*.o")]
                self.assertGreater(len(cached), 0, "successful units were not cached")
                fixed = ParallelCompiler(workers=4, wide=True)
                build(candidate, folder, fixed)
                self.assertLess(fixed.next, probe.next, "recovery recompiled cached units")
                with tempfile.TemporaryDirectory() as fresh:
                    build(baseline, fresh, ParallelCompiler(workers=4, wide=True))
                    self.assertEqual(tree(folder), tree(fresh))

    def test_hooks_layout_matches_baseline(self):
        self.compare(lambda: ParallelCompiler(workers=3, wide=True), hooks={"main": [4, 0x999]})


if __name__ == "__main__":
    unittest.main()
