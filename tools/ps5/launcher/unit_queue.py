"""Bounded native compile pipeline for the PS5 launcher builds.

The native compiler can run several compilations at once through three calls:
compiler_workers() -> 1..10, submit_unit(source, cpp, compact) -> ticket and
finish_unit(ticket) -> object bytes (blocking, raises on failure). UnitQueue keeps
lifting on the Python thread and lets the native workers compile behind it:

* the source window is bounded by INFLIGHT_SOURCE and by native queue capacity;
* callbacks run in submission order by default. Index-aware callers may opt in
  to collecting any finished job while slower jobs are still running;
* every completed unit is cached exactly as startup_build.compile_cached writes it
  (same file names, digests and receipt), each file written atomically;
* the high-memory pool may run one large job alongside the small ones. Oversize
  sources and large jobs on low-memory systems still drain the queue first;
* drain() collects every ticket. Callers drain before any link or serial compile.
  On an error every outstanding ticket is still finished, successful units are kept in
  the cache for the next run, and the first error is raised.

Without the three calls, or with one worker, every unit goes through compile_cached.
No Python threads are used.
"""
from collections import deque
import json
import os

from startup_build import cached_unit, compile_cached, write_atomic

MAX_WORKERS = 10
GIANT_SOURCE = 4 << 20       # characters before extra headroom is required
INFLIGHT_SOURCE = 48 << 20   # characters of submitted sources not yet collected
PENDING_PER_WORKER = 2       # completed cache hits plus tickets held, per worker


def compiler_workers(compiler):
    """The native worker count, or 1 when the parallel API is not available."""
    calls = [getattr(compiler, n, None) for n in ("compiler_workers", "submit_unit", "finish_unit")]
    if not all(callable(c) for c in calls):
        return 1
    workers = calls[0]()
    if isinstance(workers, bool) or not isinstance(workers, int):
        raise ValueError("The PS5 compiler reported an invalid worker count")
    return max(1, min(workers, MAX_WORKERS))


def store_unit(folder, name, digest, obj, compiler, abi):
    """The cache files of startup_build.compile_cached, each written atomically."""
    record = {"abi": abi, "input": digest, "object": compiler.sha256(obj).hex()}
    write_atomic(os.path.join(folder, name + ".o"), obj)
    write_atomic(os.path.join(folder, name + ".json"), json.dumps(record).encode())


class _Unit:
    __slots__ = ("name", "digest", "ticket", "obj", "size", "done")

    def __init__(self, name, digest, ticket, obj, size, done):
        self.name, self.digest, self.ticket, self.obj, self.size, self.done = name, digest, ticket, obj, size, done


class UnitQueue:
    """Compile cached units with bounded native parallelism."""

    def __init__(self, folder, compiler, abi, workers=None, *, completion_order=False):
        self.folder, self.compiler, self.abi = folder, compiler, abi
        self.workers = compiler_workers(compiler) if workers is None else max(1, min(int(workers), MAX_WORKERS))
        self.parallel = self.workers > 1
        self._wait = getattr(compiler, "wait_compiled", None) if completion_order and self.parallel else None
        self._slots, self._wide = self.workers, False
        if self._wait and callable(getattr(compiler, "compiler_window", None)):
            slots, wide = compiler.compiler_window()
            self._slots = min(self.workers + self.workers // 2, max(self.workers, slots))
            self._wide = bool(wide)
        self._pending = deque()
        self._tickets = 0
        self._inflight = 0
        self.submitted = self.cache_hits = self.giant = 0

    @property
    def wide(self):
        return self.parallel and self._wide

    @property
    def idle(self):
        return not self._pending and not self._tickets

    @property
    def outstanding(self):
        return self._tickets

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        if kind is None:
            self.drain()
        else:
            self._abandon()
        return False

    def add(self, name, source, cpp, done, compact=False):
        """Compile one unit and deliver its object exactly once on success."""
        if not self.parallel:
            done(compile_cached(self.folder, name, source, cpp, self.compiler, self.abi, compact=compact))
            return
        if len(source) > min(INFLIGHT_SOURCE, GIANT_SOURCE * (2 if self._wide else 1)):
            self.drain()
            self.giant += 1
            done(compile_cached(self.folder, name, source, cpp, self.compiler, self.abi, compact=compact))
            return
        digest = self.compiler.sha256(source.encode()).hex()
        saved = cached_unit(self.folder, name, digest, self.compiler, self.abi)
        if saved:
            self.cache_hits += 1
            if self._wait or not self._pending:
                done(saved[0])
                return
            self._make_room(0, False)
            self._pending.append(_Unit(name, digest, None, saved[0], 0, done))
            return
        size = len(source)
        self._make_room(size, True)
        try:
            ticket = self.compiler.submit_unit(source, cpp, bool(compact))
        except BaseException:
            self._abandon()
            raise
        self.submitted += 1
        self._tickets += 1
        self._inflight += size
        self._pending.append(_Unit(name, digest, ticket, None, size, done))

    def drain(self):
        """Collect every outstanding unit before the next link or serial compile."""
        while self._pending:
            self._collect()

    def _make_room(self, size, ticket):
        while self._pending and (len(self._pending) >= self.workers * PENDING_PER_WORKER or ticket and (
                self._tickets >= self._slots or self._inflight + size > INFLIGHT_SOURCE or
                size > GIANT_SOURCE and any(u.size > GIANT_SOURCE for u in self._pending))):
            self._collect()

    def _finish(self, unit):
        ticket, unit.ticket = unit.ticket, None
        self._tickets -= 1
        self._inflight -= unit.size
        obj = self.compiler.finish_unit(ticket)
        if isinstance(obj, (bytearray, memoryview)):
            obj = bytes(obj)
        if not isinstance(obj, bytes) or not obj:
            raise ValueError("The PS5 compiler returned no object for " + unit.name)
        store_unit(self.folder, unit.name, unit.digest, obj, self.compiler, self.abi)
        return obj

    def _collect(self):
        try:
            if self._wait and len(self._pending) > 1:
                idx = self._wait(tuple(u.ticket for u in self._pending))
                if not 0 <= idx < len(self._pending):
                    raise RuntimeError("Invalid native compiler result index")
                unit = self._pending[idx]
                del self._pending[idx]
            else:
                unit = self._pending.popleft()
            obj = unit.obj if unit.ticket is None else self._finish(unit)
            unit.obj = None
            unit.done(obj)
        except BaseException:
            self._abandon()
            raise

    def _abandon(self):
        """Finish every outstanding ticket after an error, keeping successful units in the cache."""
        while self._pending:
            unit = self._pending.popleft()
            unit.obj = None
            if unit.ticket is not None:
                try:
                    self._finish(unit)
                except Exception:
                    pass
