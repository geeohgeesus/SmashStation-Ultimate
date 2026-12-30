"""Read game resources from the original backup and update, verifying each requested block."""
import os
import re
import struct
from _thread import allocate_lock
from contextlib import contextmanager

from arc_header import ZSTD_TABLE, read_data_version
from arc_index import ArcIndex, LOW40, NRO_DIR, NRO_NAMES, hash40
from game_version import DATA_ARC_VERSION
from launch_io import ArchivedCardReader, native, report
from nca import romfs_entries
from romfs_patch import PatchImage


def filesystem_header(image, size):
    raw = image.read(0, 80)
    if len(raw) != 80:
        raise ValueError("Incomplete RomFS header")
    fields = struct.unpack("<10Q", raw)
    if (fields[0] != 80 or not 80 <= fields[9] <= size
            or any(fields[i] < 80 or fields[i] + fields[i + 1] > size for i in (1, 3, 5, 7))):
        raise ValueError("Could not read the RomFS directory layout")
    return raw, fields


class ResourceBlockCache:
    def __init__(self, path):
        self.path = path
        self.stream = None
        if native is None:
            self.stream = open(path, "r+b", buffering=0,
                               opener=lambda name, flags: os.open(name, flags | os.O_CREAT, 0o600))
        else:
            try:
                self.size = native.size(path)
            except FileNotFoundError:
                self.size = 0

    def read_at(self, offset, length):
        if self.stream is not None:
            self.stream.seek(offset)
            return self.stream.read(length)
        return native.read(self.path, offset, length) if offset + length <= self.size else b""

    def write_at(self, offset, data):
        if self.stream is not None:
            self.stream.seek(offset)
            return self.stream.write(data)
        count = native.store_cache_block(self.path, offset, data)
        self.size = max(self.size, offset + count)
        return count


@contextmanager
def resource_block_cache(path):
    cache = None
    if path is not None:
        try:
            cache = ResourceBlockCache(path)
        except OSError as error:
            report(f"Resource cache could not open (error {error.errno})")
    try:
        yield cache
    finally:
        if cache is not None and cache.stream is not None:
            try:
                cache.stream.close()
            except OSError:
                pass


class UpdatedFilesystem:
    def __init__(self, patch, base, digest, cache=None, cache_bytes=64 << 20):
        self.patch = patch
        self.base = base
        self.digest = digest
        self.size = patch.l6size
        self.lock = allocate_lock()
        self.last_index = None
        self.last_block = None
        self.cache = cache
        self.cache_slots = cache_bytes // patch.block

    def _base_bytes(self, offset, size, virtual_offset):
        if offset < 0 or offset + size > self.base.end - self.base.start:
            raise ValueError("The update references data outside this base game")
        return self.base.read_raw(offset, size)

    def read(self, offset, size):
        # Both archive streams seek, and the decoder and its block cache have one cursor.
        with self.lock:
            return self._read(offset, size)

    def _verified_block(self, index):
        patch = self.patch
        start = index * patch.block
        length = min(patch.block, self.size - start)
        virtual = patch.l6 + start
        expected = patch.block_hash(index)
        padding = bytes(patch.block - length)
        # Only base-game reads pay for seeks inside the compressed game card.
        cacheable = self.cache is not None and self.cache_slots and any(
            storage == 0 for _, _, storage, _ in patch.pieces(virtual, length))
        if cacheable:
            slot = (index % self.cache_slots) * patch.block
            try:
                data = self.cache.read_at(slot, length)
                if len(data) == length and self.digest(data + padding) == expected:
                    return data
            except OSError as error:
                report(f"Resource cache read failed (error {error.errno})")
                self.cache = None
        data = patch.vread(virtual, length, self._base_bytes)
        if len(data) != length or self.digest(data + padding) != expected:
            raise ValueError(f"Base and update could not reconstruct filesystem block {index}")
        if cacheable and self.cache is not None:
            try:
                if self.cache.write_at(slot, data) != length:
                    self.cache = None
            except OSError as error:
                report(f"Resource cache write failed (error {error.errno})")
                self.cache = None
        return data

    def _read(self, offset, size):
        patch = self.patch
        if offset < 0 or size < 0 or offset + size > patch.l6size:
            raise ValueError("Read outside the updated RomFS")
        out = bytearray()
        while size:
            index, within = divmod(offset, patch.block)
            if self.last_index != index:
                self.last_block = self._verified_block(index)
                self.last_index = index
            take = min(size, len(self.last_block) - within)
            out.extend(self.last_block[within:within + take])
            offset += take
            size -= take
        return bytes(out)


def resource_span(image):
    _, header = filesystem_header(image, image.size)
    if max(header[4], header[8]) > 8 << 20:
        raise ValueError("Unexpected Smash filesystem directory size")
    entry = next(((offset, size) for name, offset, size in romfs_entries(image) if name == "data.arc"), None)
    if entry is None:
        raise ValueError("The updated filesystem has no data.arc")
    start, length = entry
    if length < 512 or start + length > image.size:
        raise ValueError("The game resource archive extends outside the filesystem")
    return start, length


def resource_info(image, backend):
    start, length = resource_span(image)

    def read(offset, size):
        if offset < 0 or size < 0 or offset + size > length:
            raise ValueError("Read outside data.arc")
        return image.read(start + offset, size)

    version = read_data_version(read, backend.zstd_prefix)
    if version != DATA_ARC_VERSION:
        raise ValueError("The resource archive does not identify as Smash 13.0.5")
    return {"offset": start, "size": length, "version": version, "header": backend.sha256(read(0, 512)).hex()}


def _resource_index(image, info, backend):
    """Use the same checked stock directory for fighter modules and motion lists."""
    def read(offset, size):
        if offset < 0 or size < 0 or offset + size > info["size"]:
            raise ValueError("Fighter directory extends outside data.arc")
        data = image.read(info["offset"] + offset, size)
        if len(data) != size:
            raise ValueError("Incomplete read of the fighter directory")
        return data

    header = struct.unpack("<7Q", read(0, 0x38))
    entry, size, packed, _ = struct.unpack("<4I", read(header[4], 16))
    if entry != ZSTD_TABLE or not 0 < size <= (64 << 20) or not 0 < packed <= (64 << 20):
        raise ValueError("Invalid Smash resource table dimensions")
    frame = read(header[4] + entry, packed)
    table = backend.zstd_table(frame, size)
    if len(table) != size:
        raise ValueError("Incomplete Smash resource table")
    index = ArcIndex(table, header[2])
    if index.version != DATA_ARC_VERSION:
        raise ValueError("The fighter directory is from a different update")
    return index, frame


def fighter_index(image, info, backend):
    """Locate the modules in this player's updated archive without copying their contents."""
    index, frame = _resource_index(image, info, backend)
    modules = {}
    for fighter in NRO_NAMES:
        name = "lua2cpp_" + fighter
        where = index.locate_hash(hash40(NRO_DIR + name + ".nro"))
        if where is None:
            raise ValueError("Missing game module " + name)
        offset, stored, raw, compressed = where
        if not stored or raw < 0x80 or offset + stored > info["size"] or (not compressed and stored != raw):
            raise ValueError("Invalid archive entry for " + name)
        modules[name] = {"offset": offset, "stored": stored, "size": raw, "compressed": compressed}
    return {"version": index.version, "archive_offset": info["offset"], "archive_size": info["size"],
            "table_sha256": backend.sha256(frame).hex(), "modules": modules}


def _valid_motion_list(raw):
    # Bound every variable-length record before handing these bytes to a plugin.
    if len(raw) < 24:
        return False
    magic, _, count = struct.unpack_from("<3Q", raw)
    if magic != hash40("motion") or not 0 < count <= (len(raw) - 24) // 24:
        return False
    pos = 24
    for _ in range(count):
        if pos + 24 > len(raw):
            return False
        animations, scripts = struct.unpack_from("<BI", raw, pos + 19)
        if animations > 3 or scripts % 4:
            return False
        pos = ((pos + 24 + 9 * animations + 3) & ~3) + scripts
    return pos == len(raw)


def stock_motion_reader(image, info, backend):
    """Only for an unmodified image when the mounted directory is unavailable."""
    index, _ = _resource_index(image, info, backend)
    keys = (hash40("fighter/%s/motion/body/c%02d/motion_list.bin" % (name, slot))
            for name in (*NRO_NAMES, "ptrainer_low") for slot in range(8))
    return _motion_reader(image, info["offset"], info["size"], backend, index, keys)


def mounted_motion_reader(image, start, length, backend, index):
    """Use the same paths, shared entries and winning files as the mounted game."""
    if index.version != DATA_ARC_VERSION or start < 0 or length < 512 or start + length > image.size:
        raise ValueError("Invalid mounted fighter directory")
    # The mounted table includes custom fighter folders absent from NRO_NAMES.
    # Path records store hash40s for the path, extension, parent and filename.
    # Scan the filename column once. Keep only the lookup results, not the table.
    offset, stride, count = index.tab["paths"]
    if stride != 32 or offset < 0 or count < 0 or offset + count * stride > len(index.t):
        raise ValueError("Invalid mounted fighter paths")
    paths = memoryview(index.t)[offset:offset + count * stride]
    leaf = hash40("motion_list.bin")
    keys = (full & LOW40 for full, name in struct.iter_unpack("<Q16xQ", paths) if name & LOW40 == leaf)
    return _motion_reader(image, start, length, backend, index, keys)


def _motion_reader(image, start, length, backend, index, keys):
    """Resolve exact fighter lists only. Never infer a share from a costume number.

    The native file handles borrow the bytes returned here until RomFS unmounts.
    Never replace or evict a cached value. Shared costume entries reuse one buffer.
    """
    entries = {}
    for key in keys:
        try:
            where = index.locate_hash(key)
        except struct.error:
            entries[key] = None
            continue
        if not where:
            continue
        at, packed, size, compressed = where
        if (0 < packed <= 262144 and 24 <= size <= 262144
                and 0 <= at <= length - packed and (compressed or packed == size)):
            entries[key] = where
        else:
            entries[key] = None
    # Capture only the small directory above, never the full archive index.
    cache = {}
    lock = allocate_lock()
    remaining = 8 << 20
    successes, failures = set(), set()
    known = set(NRO_NAMES) | {"ptrainer_low"}
    body = re.compile(r"fighter/([a-z0-9_]{1,31})/motion/body/c([0-9]{2}|[1-9][0-9]{2})/motion_list\.bin")

    def note(match, outcome, size=0):
        # Only fixed game labels and canonical costume numbers can enter the log.
        # Repeated reads and long runs cannot exhaust the miss diagnostics.
        events = successes if outcome == "ready" else failures
        key = (match[0], outcome)
        if len(events) >= 64 or key in events:
            return
        events.add(key)
        label = match[1] if match[1] in known else "custom"
        report("Archive motion %s c%s %s bytes=%d" % (label, match[2], outcome, size))

    def resolve(path):
        nonlocal remaining
        match = body.fullmatch(path)
        if not match or int(match[2]) > 255:
            return None
        key = hash40(path)
        with lock:
            where = entries.get(key)
            if where is None:
                note(match, "invalid-entry" if key in entries else "missing")
                return None
            if where in cache:
                note(match, "ready", len(cache[where]))
                return cache[where]
            at, packed, size, compressed = where
            if size > remaining:
                note(match, "budget")
                return None
            try:
                buf = image.read(start + at, packed)
                if len(buf) != packed:
                    note(match, "short-read")
                    return None
                raw = backend.zstd_table(buf, size) if compressed else buf
            except (Exception, SystemExit):
                note(match, "read-error")
                return None
            if not isinstance(raw, bytes) or len(raw) != size or not _valid_motion_list(raw):
                note(match, "invalid-data")
                return None
            cache[where] = raw
            remaining -= size
            note(match, "ready", size)
            return raw
    return resolve


def updated_image(base, update, backend, cache=None):
    return UpdatedFilesystem(PatchImage(update, load_hashes=False), base, backend.sha256, cache)


@contextmanager
def open_updated_image(card, base, update, backend):
    path = "/data/opensmash/game-blocks.cache" if isinstance(card, ArchivedCardReader) else None
    with resource_block_cache(path) as cache:
        image = updated_image(base, update, backend, cache)
        if cache is not None:
            # Check a complete block contributed by the base card. Pick the lowest
            # physical offset so setup does not walk far into a compressed stream.
            patch = image.patch
            earliest = None
            for virtual, length, storage, physical in patch.pieces(patch.l6, image.size):
                skip = (patch.l6 - virtual) % patch.block
                if storage == 0 and skip + patch.block <= length:
                    block = (physical + skip, virtual + skip - patch.l6)
                    if earliest is None or block < earliest:
                        earliest = block
            if earliest is not None:
                image.read(earliest[1], 1)
                report("Verified a resource block contributed by the base game")
        yield image


def resource_archive(base, update, backend, card=None):
    with open_updated_image(card, base, update, backend) as image:
        info = resource_info(image, backend)
        info["fighter_index"] = fighter_index(image, info, backend)
        return info
