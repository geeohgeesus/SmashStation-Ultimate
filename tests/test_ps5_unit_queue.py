"""Synthetic checks for the bounded PS5 compile pipeline. No game data, threads or native code are used."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
PS5 = TESTS.parent / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent), str(TESTS)]
import unit_queue
from unit_queue import UnitQueue, compiler_workers
from startup_build import cached_unit, compile_cached, object_symbols
import test_ps5_full_program as full_tests


def obj_for(source, cpp, compact):
    return b"OBJ" + hashlib.sha256(f"{int(cpp)}{int(compact)}{source}".encode()).digest()


class SerialCompiler:
    """The existing compile_unit API only."""

    def __init__(self):
        self.compiled = []

    def sha256(self, data):
        return hashlib.sha256(bytes(data)).digest()

    def compile_unit(self, source, cpp, compact=False):
        self.compiled.append((source, cpp, compact))
        return obj_for(source, cpp, compact)


class ParallelCompiler(SerialCompiler):
    """A fake native pool: tickets finish in any order natively, but are collected through finish_unit."""

    def __init__(self, workers=4, fail=(), finish_bytes=None):
        super().__init__()
        self.workers, self.fail = workers, set(fail)
        self.open, self.events, self.peak, self.next = {}, [], 0, 0
        self.finish_bytes = finish_bytes

    def compiler_workers(self):
        return self.workers

    def compile_unit(self, source, cpp, compact=False):
        if self.open:
            raise AssertionError("serial compile with tickets outstanding")
        self.events.append(("serial", source))
        return super().compile_unit(source, cpp, compact)

    def submit_unit(self, source, cpp, compact):
        assert isinstance(source, str) and isinstance(cpp, bool) and isinstance(compact, bool)
        self.next += 1
        self.open[self.next] = (source, cpp, compact)
        self.peak = max(self.peak, len(self.open))
        self.events.append(("submit", source))
        return self.next

    def finish_unit(self, ticket):
        source, cpp, compact = self.open.pop(ticket)
        self.events.append(("finish", source))
        if source in self.fail:
            raise RuntimeError("native compile failed: " + source)
        if self.finish_bytes is not None:
            return self.finish_bytes
        self.compiled.append((source, cpp, compact))
        return obj_for(source, cpp, compact)


def sources(count, prefix="unit"):
    return [f"/* {prefix} {i} */ int u{i};" for i in range(count)]


def run(folder, compiler, units, workers=None, cpp=False, compact=True):
    done = []
    with UnitQueue(folder, compiler, "abi-1", workers) as queue:
        for i, source in enumerate(units):
            queue.add(f"unit-{i:04d}", source, cpp, lambda obj, i=i: done.append((i, obj)), compact=compact)
            if isinstance(compiler, ParallelCompiler):
                assert len(compiler.open) <= queue.workers
        queue.drain()
        if isinstance(compiler, ParallelCompiler):
            assert not compiler.open
    return done


class UnitQueueTests(unittest.TestCase):
    def test_stock_cache_reuses_only_unchanged_units_in_both_player_variants(self):
        import standalone
        with tempfile.TemporaryDirectory() as root, patch.object(standalone, "ROOT", root):
            stock = Path(root, "full/main")
            stock.mkdir(parents=True)
            original = sources(15)
            run(str(stock), ParallelCompiler(), original)
            before = {p.name: p.read_bytes() for p in stock.iterdir()}
            changed = list(original)
            for i in (0, 5, 9, 14):
                changed[i] += " /* variant */"
            for variant, compiler in [("skyline", ParallelCompiler()), ("stage-cache", SerialCompiler())]:
                local = Path(root, "player", variant, "full/main")
                local.mkdir(parents=True)
                got = run(str(local), compiler, changed)
                self.assertEqual(got, [(i, obj_for(s, False, True)) for i, s in enumerate(changed)])
                self.assertEqual(len(compiler.compiled), 4)
                self.assertEqual(len(list(local.glob("*.o"))), 4)
                repeat = ParallelCompiler()
                self.assertEqual(run(str(local), repeat, changed), got)
                self.assertFalse(repeat.compiled)
            self.assertEqual(before, {p.name: p.read_bytes() for p in stock.iterdir()})

    def test_missing_or_bad_stock_objects_are_recompiled_in_the_variant(self):
        import standalone
        with tempfile.TemporaryDirectory() as root, patch.object(standalone, "ROOT", root):
            stock = Path(root, "full/sdk")
            local = Path(root, "player/skyline/full/sdk")
            stock.mkdir(parents=True)
            local.mkdir(parents=True)
            inputs = sources(5)
            expected = run(str(stock), SerialCompiler(), inputs)
            (stock / "unit-0000.o").write_bytes(b"truncated")
            (stock / "unit-0001.json").write_bytes(b"{")
            (stock / "unit-0002.o").unlink()
            info = stock / "unit-0003.json"
            info.write_text(json.dumps(dict(json.loads(info.read_bytes()), abi="other")))
            compiler = ParallelCompiler()
            self.assertEqual(run(str(local), compiler, inputs), expected)
            self.assertEqual(len(compiler.compiled), 4)
            self.assertFalse((local / "unit-0004.o").exists())
            self.assertEqual((stock / "unit-0000.o").read_bytes(), b"truncated")

    def test_native_reader_scope_and_local_priority(self):
        import launch_io
        import standalone
        root = "/test/console"
        primary = root + "/player/skyline/full/subsdk0/"
        stock = root + "/full/subsdk0/"
        files = {stock + "unit-0001.o": b"stock", stock + "part-0002.json": b"part",
                 stock + "unit-0002.o": b"other", primary + "unit-0002.o": b"local"}
        def size(p):
            if p.endswith("unit-0001.json"):
                raise PermissionError(p)
            if p not in files:
                raise FileNotFoundError(p)
            return len(files[p])
        backend = SimpleNamespace(size=size, read=lambda p, a, b: files[p][a:a+b])
        with patch.object(standalone, "ROOT", root), patch.object(launch_io, "native", backend):
            with launch_io.reader(primary + "unit-0001.o") as f:
                self.assertEqual(f.read(), b"stock")
            with launch_io.reader(primary + "unit-0002.o") as f:
                self.assertEqual(f.read(), b"local")
            with launch_io.reader(primary + "part-0002.json") as f:
                self.assertEqual(f.read(), b"part")
            with self.assertRaises(PermissionError):
                launch_io.reader(primary + "unit-0001.json")
            for file in ("table.o", "main.o", "subsdk0.json", "plugin.o", "unit-01.o",
                         "unit-0001.o.partial", "unit-abcd.o", "unit-0002.so"):
                self.assertIsNone(launch_io._stock_cache_file(primary + file))
            for directory in (root + "/full/subsdk0/", "/other" + primary, primary.replace("subsdk0", "unrelated"),
                              primary.replace("skyline", "custom"), primary.replace("/full/", "/plugin/")):
                self.assertIsNone(launch_io._stock_cache_file(directory + "unit-0001.o"))

    def test_wait_for_any_skips_slow_ticket_and_limits_large_sources(self):
        compiler = ParallelCompiler(workers=4)
        compiler.compiler_window = lambda: (6, True)
        compiler.wait_compiled = lambda tickets: len(tickets) - 1
        done = []
        with tempfile.TemporaryDirectory() as folder, patch.object(unit_queue, "GIANT_SOURCE", 90):
            with UnitQueue(folder, compiler, "abi-1", completion_order=True) as q:
                units = ["A"*100, *sources(9), "B"*120, "C"*181]
                for i, source in enumerate(units):
                    q.add(str(i), source, False, lambda obj, i=i: done.append(i))
                    self.assertLessEqual(sum(len(s) > 90 for s, _, _ in compiler.open.values()), 1)
            self.assertEqual(compiler.peak, 6)
            self.assertEqual(q.giant, 1)
            self.assertEqual(sorted(done), list(range(len(units))))
            self.assertEqual(done[0], 5)
            self.assertLess(done.index(0), done.index(10))
            self.assertEqual(done[-1], 11)
            self.assertFalse(compiler.open)

    def test_bad_wait_result_drains_all_tickets(self):
        compiler = ParallelCompiler(workers=4)
        compiler.wait_compiled = lambda tickets: -1
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(RuntimeError, "result index"):
            with UnitQueue(folder, compiler, "abi-1", completion_order=True) as q:
                for i, source in enumerate(sources(5)):
                    q.add(str(i), source, False, lambda obj: None)
        self.assertFalse(compiler.open)

    def test_missing_methods_or_one_worker_use_compile_cached(self):
        partial = SerialCompiler()
        partial.compiler_workers = lambda: 8
        partial.submit_unit = lambda *a: 1/0
        for compiler in (SerialCompiler(), partial, ParallelCompiler(workers=1), ParallelCompiler(workers=0)):
            self.assertEqual(compiler_workers(compiler), 1)
            with tempfile.TemporaryDirectory() as folder:
                done = run(folder, compiler, sources(5))
                self.assertEqual([i for i, _ in done], list(range(5)))
                self.assertFalse(getattr(compiler, "next", 0))
                self.assertEqual(len(compiler.compiled), 5)
                for i, source in enumerate(sources(5)):
                    self.assertEqual(cached_unit(folder, f"unit-{i:04d}", compiler.sha256(source.encode()).hex(),
                                                 compiler, "abi-1")[0], done[i][1])
        self.assertEqual(compiler_workers(ParallelCompiler(workers=64)), 10)

    def test_parallel_output_and_cache_files_match_serial(self):
        units = sources(23)
        with tempfile.TemporaryDirectory() as serial, tempfile.TemporaryDirectory() as parallel:
            want = run(serial, SerialCompiler(), units)
            compiler = ParallelCompiler(workers=4)
            got = run(parallel, compiler, units)
            self.assertEqual(got, want)
            self.assertEqual(compiler.peak, 4)
            self.assertEqual(sorted(os.listdir(serial)), sorted(os.listdir(parallel)))
            for name in os.listdir(serial):
                self.assertEqual(Path(serial, name).read_bytes(), Path(parallel, name).read_bytes(), name)
            self.assertFalse([n for n in os.listdir(parallel) if n.endswith(".partial")])

    def test_tickets_are_collected_fifo_and_callbacks_follow_completion(self):
        units = sources(12)
        compiler = ParallelCompiler(workers=3)
        log = compiler.events
        with tempfile.TemporaryDirectory() as folder, UnitQueue(folder, compiler, "abi-1") as queue:
            for i, source in enumerate(units):
                queue.add(f"unit-{i:04d}", source, False, lambda obj, s=source: log.append(("done", s)), compact=True)
            queue.drain()
        finished = [s for kind, s in log if kind == "finish"]
        self.assertEqual(finished, units)
        self.assertEqual([s for kind, s in log if kind == "done"], units)
        for source in units:
            self.assertLess(log.index(("finish", source)), log.index(("done", source)))
            self.assertLess(log.index(("submit", source)), log.index(("finish", source)))
        # Lifting is interleaved: later units are submitted before earlier ones are collected.
        self.assertLess(log.index(("submit", units[2])), log.index(("finish", units[0])))

    def test_cpp_and_compact_flags_reach_the_native_compiler(self):
        for cpp, compact in ((True, True), (False, True), (True, False), (False, False)):
            compiler = ParallelCompiler(workers=2)
            with tempfile.TemporaryDirectory() as folder:
                run(folder, compiler, sources(3), cpp=cpp, compact=compact)
            self.assertEqual({(c, k) for _, c, k in compiler.compiled}, {(cpp, compact)})

    def test_cache_hits_keep_order_and_skip_the_compiler(self):
        units = sources(10)
        with tempfile.TemporaryDirectory() as folder:
            first = run(folder, ParallelCompiler(workers=3), units)
            again = ParallelCompiler(workers=3)
            self.assertEqual(run(folder, again, units), first)
            self.assertEqual(again.next, 0)
            for i in (1, 4, 5, 9):
                os.remove(os.path.join(folder, f"unit-{i:04d}.o"))
            Path(folder, "unit-0006.o").write_bytes(b"damaged")
            mixed = ParallelCompiler(workers=3)
            self.assertEqual(run(folder, mixed, units), first)
            self.assertEqual([s for k, s in mixed.events if k == "submit"], [units[i] for i in (1, 4, 5, 6, 9)])
            changed = list(units)
            changed[3] = "/* edited */"
            redo = ParallelCompiler(workers=3)
            run(folder, redo, changed)
            self.assertEqual([s for k, s in redo.events if k == "submit"], ["/* edited */"])

    def test_failure_drains_every_ticket_and_keeps_successful_units_for_recovery(self):
        units = sources(9)
        compiler = ParallelCompiler(workers=4, fail={units[2]})
        done = []
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "native compile failed"):
                with UnitQueue(folder, compiler, "abi-1") as queue:
                    for i, source in enumerate(units):
                        queue.add(f"unit-{i:04d}", source, False, lambda obj, i=i: done.append(i), compact=True)
                    queue.drain()
            self.assertEqual(compiler.open, {})
            self.assertEqual(done, [0, 1])
            submitted = [s for k, s in compiler.events if k == "submit"]
            self.assertEqual([s for k, s in compiler.events if k == "finish"], submitted)
            self.assertFalse(Path(folder, "unit-0002.o").exists())
            self.assertFalse([n for n in os.listdir(folder) if n.endswith(".partial")])
            kept = {n[:9] for n in os.listdir(folder) if n.endswith(".json")}
            self.assertEqual(kept, {f"unit-{units.index(s):04d}" for s in submitted if s != units[2]})
            recovery = ParallelCompiler(workers=4)
            recovered = run(folder, recovery, units)
            self.assertEqual([i for i, _ in recovered], list(range(9)))
            self.assertEqual([s for k, s in recovery.events if k == "submit"],
                             [s for s in units if s == units[2] or s not in submitted])
            with tempfile.TemporaryDirectory() as clean:
                self.assertEqual(recovered, run(clean, SerialCompiler(), units))

    def test_errors_while_lifting_or_in_callbacks_still_drain(self):
        compiler = ParallelCompiler(workers=4)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "lift failed"):
                with UnitQueue(folder, compiler, "abi-1") as queue:
                    for i, source in enumerate(sources(3)):
                        queue.add(f"unit-{i:04d}", source, False, lambda obj: None)
                    raise ValueError("lift failed")
            self.assertEqual(compiler.open, {})
            self.assertEqual(len([n for n in os.listdir(folder) if n.endswith(".o")]), 3)

        def boom(obj):
            raise KeyError("callback")
        compiler = ParallelCompiler(workers=2)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(KeyError):
                with UnitQueue(folder, compiler, "abi-1") as queue:
                    for i, source in enumerate(sources(6)):
                        queue.add(f"unit-{i:04d}", source, False, boom)
            self.assertEqual(compiler.open, {})

    def test_empty_native_output_is_an_error(self):
        compiler = ParallelCompiler(workers=2, finish_bytes=b"")
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "no object"):
                run(folder, compiler, sources(4))
            self.assertEqual(compiler.open, {})
            self.assertEqual(os.listdir(folder), [])

    def test_giant_sources_drain_first_and_compile_serially(self):
        units = sources(3) + ["/* giant */" + "x" * 200] + sources(3, "after")
        compiler = ParallelCompiler(workers=3)
        with tempfile.TemporaryDirectory() as folder, patch.object(unit_queue, "GIANT_SOURCE", 100):
            done = run(folder, compiler, units)
            with tempfile.TemporaryDirectory() as clean:
                self.assertEqual(done, run(clean, SerialCompiler(), units))
        giant = units[3]
        kinds = [(k, s) for k, s in compiler.events]
        self.assertIn(("serial", giant), kinds)
        self.assertNotIn(("submit", giant), kinds)
        at = kinds.index(("serial", giant))
        self.assertEqual({s for k, s in kinds[:at] if k == "finish"}, set(units[:3]))

    def test_inflight_source_is_bounded(self):
        units = ["/*" + str(i) + "*/" + "y" * 40 for i in range(8)]
        compiler = ParallelCompiler(workers=8)
        with tempfile.TemporaryDirectory() as folder, patch.object(unit_queue, "INFLIGHT_SOURCE", 100):
            run(folder, compiler, units)
        self.assertEqual(compiler.peak, 2)


class ParallelFull(full_tests.FakeCompiler, ParallelCompiler):
    def __init__(self, workers=3, fail=()):
        full_tests.FakeCompiler.__init__(self)
        self.workers, self.fail = workers, set(fail)
        self.open, self.events, self.peak, self.next, self.finish_bytes = {}, [], 0, 0, None

    def compile_unit(self, source, cpp, compact=False):
        if self.open:
            raise AssertionError("serial compile with tickets outstanding")
        return full_tests.FakeCompiler.compile_unit(self, source, cpp, compact)

    def finish_unit(self, ticket):
        source, cpp, compact = self.open.pop(ticket)
        self.events.append(("finish", source))
        if source in self.fail:
            raise RuntimeError("native compile failed")
        return full_tests.FakeCompiler.compile_unit(self, source, cpp, compact)

    def link_objects(self, objects):
        if self.open:
            raise AssertionError("link with tickets outstanding")
        return full_tests.FakeCompiler.link_objects(self, objects)


def tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in Path(folder).rglob("*") if p.is_file()}


class FullProgramPipelineTests(unittest.TestCase):
    LAYOUT = dict(full_tests.LAYOUT, main={"functions": [4 * i for i in range(300)], "calls": {0: [4, 0x10000]},
                                          "tries": [8, 400]})

    def build(self, folder, compiler):
        runner = full_tests.FullProgramTests("test_link_limited_groups_inputs")
        with patch.object(full_tests.full_program, "UNIT_BUDGET", 1), patch.object(full_tests.full_program, "LINK_BATCH", 16):
            return runner.build(folder, compiler, self.LAYOUT)

    def test_part_and_unit_reuse_matches_a_clean_variant_link(self):
        import standalone
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as clean, \
                patch.object(standalone, "ROOT", root):
            self.build(root, ParallelFull())
            original = tree(Path(root, "full"))
            changed = dict(self.LAYOUT, main=dict(self.LAYOUT["main"], calls={
                0: [4, 0x10000], 184: [12], 420: [8], 896: [400]}))
            local = os.path.join(root, "player", "skyline")
            mixed, cold = ParallelFull(4), ParallelFull(4)
            mixed.wait_compiled = lambda tickets: len(tickets) - 1
            mixed.compiler_window = lambda: (6, True)
            with patch.object(self, "LAYOUT", changed):
                expected = self.build(clean, cold)
                actual = self.build(local, mixed)
                repeat = ParallelFull()
                self.assertEqual(self.build(local, repeat), actual)
            self.assertFalse(repeat.compiled or repeat.links or mixed.open)
            self.assertEqual({k: Path(p).read_bytes() for k, p in expected.items()},
                             {k: Path(p).read_bytes() for k, p in actual.items()})
            self.assertGreater(mixed.next, 0)
            self.assertLess(mixed.next, cold.next)
            self.assertLess(len(mixed.links), len(cold.links))
            self.assertEqual(original, tree(Path(root, "full")))
            self.assertTrue(Path(local, "full/main/main.json").is_file())

    def test_reordered_program_preserves_link_and_cache(self):
        with tempfile.TemporaryDirectory() as serial, tempfile.TemporaryDirectory() as parallel:
            plain = full_tests.FakeCompiler()
            self.build(serial, plain)
            compiler = ParallelFull(workers=4)
            compiler.wait_compiled = lambda tickets: len(tickets) - 1
            compiler.compiler_window = lambda: (6, True)
            self.build(parallel, compiler)
            self.assertEqual(compiler.peak, 6)
            self.assertEqual(tree(serial), tree(parallel))
            self.assertEqual(compiler.links, plain.links)
            self.assertFalse(compiler.open)

    def test_parallel_full_program_matches_serial(self):
        with tempfile.TemporaryDirectory() as serial, tempfile.TemporaryDirectory() as parallel:
            plain = full_tests.FakeCompiler()
            first = self.build(serial, plain)
            compiler = ParallelFull(workers=5)
            second = self.build(parallel, compiler)
            self.assertEqual({n: Path(p).relative_to(parallel) for n, p in second.items()},
                             {n: Path(p).relative_to(serial) for n, p in first.items()})
            self.assertEqual(tree(serial), tree(parallel))
            self.assertEqual(compiler.messages, plain.messages)
            self.assertEqual(compiler.links, plain.links)
            self.assertEqual(compiler.peak, 5)
            self.assertGreater(compiler.next, 300)

    def test_full_program_failure_drains_and_recovers(self):
        with tempfile.TemporaryDirectory() as folder:
            probe = ParallelFull(workers=4)
            with tempfile.TemporaryDirectory() as scratch:
                self.build(scratch, probe)
            target = [s for k, s in probe.events if k == "submit"][40]
            broken = ParallelFull(workers=4, fail={target})
            with self.assertRaises(RuntimeError):
                self.build(folder, broken)
            self.assertEqual(broken.open, {})
            self.assertFalse(Path(folder, "full", "main", "main.o").exists())
            fixed = ParallelFull(workers=4)
            result = self.build(folder, fixed)
            self.assertLess(fixed.next, probe.next)
            with open(result["main"], "rb") as stream:
                self.assertIn("rt_module_main", object_symbols(stream.read())[0])


class RosterPreparationTests(unittest.TestCase):
    def pipeline(self, folder, *, wide=True, failure=None):
        import fighter_build as fb
        names = tuple("lua2cpp_" + k for k in ("a", "b", "c", "common", "item", "d", "e", "f", "g"))
        active, submitted = set(), []

        def enqueue(name, raw, base, imports):
            self.assertEqual(base, fb.NRO_BASE + names.index(name)*fb.NRO_SLOT)
            self.assertEqual(raw, name.encode())
            if failure == "submit" and name.endswith("_b"):
                raise RuntimeError("no worker")
            active.add(name)
            submitted.append(name)
            self.assertLessEqual(len(active), 5)
            return name

        def finish(name):
            active.remove(name)
            if failure == "finish" and name.endswith("_b"):
                raise RuntimeError("worker failed")
            return name

        pool = SimpleNamespace(compiler_window=lambda: (15, wide), submit_lift=enqueue, finish_lift=finish)
        with patch.object(fb, "read_fighter", lambda image, index, name, compiler: name.encode()), \
                patch.object(fb, "report", lambda msg: None):
            result = list(fb._roster_inputs(names, names, None, {}, folder, {}, pool))
        self.assertEqual([r[0] for r in result], list(names))
        self.assertFalse(active)
        for name, _, raw, path, prepared in result:
            self.assertEqual(path, os.path.join(folder, "fighters", name))
            self.assertEqual(raw, name.encode())
            if prepared is not None:
                self.assertEqual(prepared, name)
        return result, submitted

    def test_keep_shared_and_already_built_modules_streaming(self):
        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder, "fighters", "lua2cpp_c", "lua2cpp_c.json")
            saved.parent.mkdir(parents=True)
            saved.write_bytes(b"{}")
            result, submitted = self.pipeline(folder)
            self.assertEqual(len(submitted), 6)
            self.assertEqual([r[0] for r in result if r[-1] is None],
                             ["lua2cpp_c", "lua2cpp_common", "lua2cpp_item"])

    def test_recover_in_order_on_failure_or_low_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.pipeline(folder, wide=False)[1], [])
            for stage in ("submit", "finish"):
                result, submitted = self.pipeline(folder, failure=stage)
                self.assertTrue(submitted)
                self.assertIsNone(result[1][-1])
                self.assertIsNone(result[-1][-1])


class FighterPipelineTests(unittest.TestCase):
    BASE = 0x8000000
    RANGES = [(0x10000 * i, 4 * 12500) for i in range(20)] + [(0x200000, 4 * 100001)]

    def build(self, folder, compiler, giant=None):
        import fighter_build
        base, ranges = self.BASE, self.RANGES
        module = SimpleNamespace(mem_end=0x400000, image=bytes(0x100), exports=[("create_agent_x", 0x10000, 4, 2, 1)],
                                 build_id="AB")

        def emit(kind):
            def unit(lifter, group):
                body = "".join(f"void f_{base + a:x}(Cpu *c) {{ }}\n" for a, _ in group)
                if group[0][0] == 0x40000:
                    body = "int lp_; __try { } __except (1) { }\n" + body
                pad = "/*" + "x" * 1000 + "*/\n" if kind == "outlined" else ""
                return f"/* {kind} */\n" + pad + body, set(), 0
            return unit

        def table(module, name, base, ranges, missing):
            return f"const RtModule rt_module_{name} = {{0}};", 0, 0
        with patch.object(fighter_build, "Module", lambda name, raw: module), \
                patch.object(fighter_build, "functions", lambda m: ({a for a, _ in ranges}, list(ranges))), \
                patch.object(fighter_build, "Lifter", lambda *a: SimpleNamespace(hookable=set())), \
                patch.object(fighter_build, "landing_pads", lambda m: {}), \
                patch.object(fighter_build, "outlined_unit", emit("outlined")), \
                patch.object(fighter_build.recomp, "unit_source", emit("plain")), \
                patch.object(fighter_build.recomp, "forwards", lambda *a: {}), \
                patch.object(fighter_build.recomp, "resolve_hooks", lambda *a: ({}, {})), \
                patch.object(fighter_build.recomp, "setjmp_targets", lambda m: set()), \
                patch.object(fighter_build.recomp, "hookables", lambda *a: set()), \
                patch.object(fighter_build.recomp, "code_patches", lambda m, n: []), \
                patch.object(fighter_build.recomp, "module_table", table), \
                patch.object(unit_queue, "GIANT_SOURCE", giant or unit_queue.GIANT_SOURCE):
            compiler.progress = compiler.messages.append
            return fighter_build.build_fighter("lua2cpp_common", b"raw", base, "boot", {}, folder, compiler, "abi-1")

    def test_parallel_fighter_matches_serial_including_cpp_and_giant_units(self):
        with tempfile.TemporaryDirectory() as serial, tempfile.TemporaryDirectory() as parallel:
            plain = full_tests.FakeCompiler()
            want = self.build(serial, plain)
            compiler = ParallelFull(workers=4)
            got = self.build(parallel, compiler, giant=400)
            self.assertEqual(got, want)
            self.assertEqual(got["functions"], 21)
            self.assertEqual(tree(serial), tree(parallel))
            self.assertEqual(compiler.messages, plain.messages)
            self.assertEqual(len(compiler.messages), 11)
            cpp_units = [s for s, cpp, compact in compiler.compiled if cpp]
            self.assertEqual(len(cpp_units), 1)
            self.assertIn(("submit", cpp_units[0]), compiler.events)
            outlined = [s for s, _, _ in compiler.compiled if s.startswith("/* outlined */")]
            self.assertEqual(len(outlined), 1)
            self.assertNotIn(("submit", outlined[0]), compiler.events)
            self.assertEqual(compiler.peak, 4)

    def test_fighter_failure_drains_before_raising_and_recovers(self):
        with tempfile.TemporaryDirectory() as folder:
            probe = ParallelFull(workers=3)
            with tempfile.TemporaryDirectory() as scratch:
                self.build(scratch, probe)
            submitted = [s for k, s in probe.events if k == "submit"]
            broken = ParallelFull(workers=3, fail={submitted[4]})
            with self.assertRaises(RuntimeError):
                self.build(folder, broken)
            self.assertEqual(broken.open, {})
            self.assertFalse(Path(folder, "lua2cpp_common.o").exists())
            fixed = ParallelFull(workers=3)
            self.assertEqual(self.build(folder, fixed)["functions"], 21)
            self.assertLess(fixed.next, probe.next)


if __name__ == "__main__":
    unittest.main()
