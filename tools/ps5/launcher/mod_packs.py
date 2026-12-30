"""Immutable resource storage shared by the mounted and next SSU selections.

Each selection owns a complete layer map. A layer refers directly to a pack
and byte range, never to an earlier selection or a mutable import folder.
"""
import json
import os
import re
import stat
import struct
import time

from mod_compat import entry_stat

PACK_SIZE = 16 << 20
MAX_INDEX = 64 << 20
INDEX = "packs.json"
STORE = "resource-packs"
PACK = re.compile(r"set-[0-9]{1,20}-[0-9]{1,8}\.bin")
SET = re.compile(r"set-[0-9]{1,20}")
HEX = re.compile("[0-9a-f]{64}")
VERSION = 1  # bump if a codec or its parameters change


def digest(data):
    try:
        import _opensmash_io as native
    except ImportError:
        import hashlib
        return hashlib.sha256(data).hexdigest()
    return native.sha256(data).hex()


def _file_digest(path):
    try:
        import _opensmash_io as native
    except ImportError:
        import hashlib
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for data in iter(lambda: f.read(1 << 20), b""):
                h.update(data)
        return h.hexdigest()
    return native.file_sha256(path).hex()


def _index(folder):
    with open(os.path.join(folder, INDEX), "rb") as f:
        checksum, raw = f.readline(66), f.read(MAX_INDEX + 1)
    if len(raw) > MAX_INDEX or checksum != (digest(raw)+"\n").encode():
        raise ValueError("Incomplete mod resource index")
    version, files, records = json.loads(raw)
    if not isinstance(files, list) or not isinstance(records, dict):
        raise ValueError("Invalid mod resource index")
    for name, size, sha in files:
        if (not PACK.fullmatch(name) or type(size) is not int or size <= 0 or not HEX.fullmatch(sha)):
            raise ValueError("Invalid mod resource pack")
    return version, files, records


def _file(root, name, size):
    path = os.path.join(root, STORE, name)
    info = entry_stat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_size != size:
        raise ValueError("Mod resource pack is missing or incomplete. Reapply mods.")
    return path


def collect(root, generations):
    """Keep both sides of a pending restart. Never guess ownership on an error."""
    directory = os.path.join(root, STORE)
    if not os.path.isdir(directory):
        return
    try:
        if not stat.S_ISDIR(entry_stat(directory).st_mode):
            return
        keep = set()
        for generation in set(generations):
            if not generation:
                continue
            if not SET.fullmatch(generation):
                return
            folder = os.path.join(root, generation)
            try:
                _, files, _ = _index(folder)
            except FileNotFoundError:
                # A legacy selection uses only overlay.bin. A missing index
                # on a selection with pack layers must not trigger cleanup.
                import mods
                from nca import read_layers
                _, entries = read_layers(os.path.join(folder, mods.MODDED_MAP))
                if any(src not in (0, 1, 0xffffffff) for _, src, _ in entries):
                    return
                continue
            keep.update(name for name, _, _ in files)
        for name in os.listdir(directory):
            if PACK.fullmatch(name) and name not in keep:
                os.unlink(os.path.join(directory, name))
    except (OSError, ValueError, TypeError, OverflowError, RecursionError, struct.error, SystemExit):
        return  # orphan cleanup can retry on next launch


class Resource:
    __slots__ = ("key", "data", "location", "size")

    def __init__(self, key, data, location):
        self.key, self.data, self.location = key, data, location
        self.size = location[2] if location else len(data)

    def __len__(self):
        return self.size


class Writer:
    def __init__(self, root, generation, previous):
        if not SET.fullmatch(generation):
            raise ValueError("Invalid mod selection")
        self.root, self.generation = root, generation
        self.directory = os.path.join(root, STORE)
        self.created = []
        self.available, self.validated, self.resources = {}, {}, {}
        self.files, self.ids, self.records = [], {}, {}
        self.buffer, self.pending = bytearray(), None
        self.reused = self.written = self.hits = self.misses = 0
        self.write_ns = self.disk_bytes = 0
        for old in dict.fromkeys(previous):
            if not SET.fullmatch(old or ""):
                continue
            try:
                version, files, records = _index(os.path.join(root, old))
                if version != VERSION:
                    continue
                for key, (index, offset, size) in records.items():
                    if (type(index) is int and 0 <= index < len(files) and
                            type(offset) is int and type(size) is int and offset >= 0 and size > 0 and
                            offset % 16 == 0 and offset + ((size+15) & ~15) <= files[index][1]):
                        self.available.setdefault(key, (tuple(files[index]), offset, size))
            except (OSError, ValueError, TypeError, OverflowError, RecursionError):
                continue  # legacy, damaged or stale index: rebuild from installed files

    def _valid(self, pack):
        if pack not in self.validated:
            name, size, sha = pack
            try:
                self.validated[pack] = _file_digest(_file(self.root, name, size)) == sha
            except (OSError, ValueError):
                self.validated[pack] = False
        return self.validated[pack]

    def encode(self, raw, kind, compress):
        # Hash the resolved bytes after any patches, locale and plugin edits.
        # The same raw input can legitimately need different encodings.
        key = kind + digest(raw)
        if key not in self.resources:
            loc = self.available.get(key)
            if loc and self._valid(loc[0]):
                self.resources[key] = Resource(key, None, loc)
            else:
                self.resources[key] = Resource(key, compress(raw) if compress else raw, None)
        return self.resources[key]

    def payload(self, resource):
        if resource.data is not None:
            return resource.data
        (name, total, _), offset, size = resource.location
        with open(_file(self.root, name, total), "rb") as f:
            f.seek(offset)
            value = f.read(size)
        if len(value) != size:
            raise OSError("Incomplete packed mod file")
        return value

    def _store(self, index, data):
        name = "%s-%d.bin" % (self.generation, index)
        os.makedirs(self.directory, exist_ok=True)
        if not stat.S_ISDIR(entry_stat(self.directory).st_mode):
            raise ValueError("Invalid mod pack folder")
        path = os.path.join(self.directory, name)
        started = time.monotonic_ns()
        padding = bytes(-len(data) % 16)
        with open(path, "xb") as f:
            self.created.append(path)
            if f.write(data) != len(data) or (padding and f.write(padding) != len(padding)):
                raise OSError("Incomplete mod pack write")
        self.write_ns += time.monotonic_ns() - started
        self.disk_bytes += len(data) + len(padding)
        # Keep large streams out of the staging bytearray. Hash the padding
        # too, without allocating a second copy of the stream.
        sha = _file_digest(path) if padding else digest(data)
        self.files[index] = (name, len(data) + len(padding), sha)

    def _flush(self):
        if not self.buffer:
            return
        self._store(self.pending, self.buffer)
        self.buffer, self.pending = bytearray(), None

    def place(self, resource, *, separate=False):
        """Return the layer source and offset. Sources 0 and 1 are reserved."""
        key = resource.key
        if key in self.records:
            index, offset, _ = self.records[key]
        elif resource.location:
            pack, offset, _ = resource.location
            if pack not in self.ids:
                self.ids[pack] = len(self.files)
                self.files.append(pack)
            index = self.ids[pack]
            self.reused += len(resource)
            self.hits += 1
        else:
            if separate or len(self.buffer) + len(resource) > PACK_SIZE:
                self._flush()
            if separate or len(resource) >= PACK_SIZE:
                index, offset = len(self.files), 0
                self.files.append(None)
                self._store(index, resource.data)
            else:
                if self.pending is None:
                    self.pending = len(self.files)
                    self.files.append(None)
                index, offset = self.pending, len(self.buffer)
                self.buffer.extend(resource.data)
                self.buffer.extend(bytes(-len(resource) % 16))
            resource.data = None
            self.written += len(resource)
            self.misses += 1
        self.records[key] = (index, offset, len(resource))
        return index+2, offset

    def finish(self, log):
        self._flush()
        raw = json.dumps([VERSION, self.files, self.records], separators=(",", ":")).encode()
        if len(raw) > MAX_INDEX:
            raise ValueError("Mod resource index is too large")
        with open(os.path.join(self.root, self.generation, INDEX), "xb") as f:
            f.write((digest(raw)+"\n").encode())
            f.write(raw)
        log("Mod packs: %d reused (%d bytes), %d written (%d bytes)" %
            (self.hits, self.reused, self.misses, self.written))

    def discard(self):
        for path in self.created:
            try:
                os.unlink(path)
            except OSError:
                pass


class Reader:
    """Open only the recently used packs. Caller holds the ModImage lock."""
    def __init__(self, folder, entries, total):
        root = os.path.dirname(folder)
        try:
            _, files, _ = _index(folder)
            self.paths = [_file(root, name, size) for name, size, _ in files]
        except (OSError, TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise ValueError("Missing mod resource pack. Reapply mods.") from exc
        self.handles = {}
        for i, (at, source, offset) in enumerate(entries):
            if source in (0, 1, 0xffffffff):
                continue
            end = entries[i+1][0] if i+1 < len(entries) else total
            if not 0 <= source-2 < len(files) or end < at or offset + end-at > files[source-2][1]:
                raise ValueError("Invalid mod resource pack range")

    def read(self, source, offset, size):
        f = self.handles.pop(source, None)
        if f is None:
            if len(self.handles) >= 8:
                self.handles.pop(next(iter(self.handles))).close()
            f = open(self.paths[source-2], "rb")
        self.handles[source] = f
        f.seek(offset)
        return f.read(size)

    def close(self):
        for f in self.handles.values():
            f.close()
        self.handles.clear()
