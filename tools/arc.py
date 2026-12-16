#!/usr/bin/env python3
"""Minimal reader for the game's data.arc: file lookup by path, extraction.

Usage:
  arc.py info [--romfs-cfg <romfs.cfg>]
  arc.py get  <arc path>... --out <dir> [--romfs-cfg <romfs.cfg>]
  arc.py nro  [--out <dir>] [--romfs-cfg <romfs.cfg>]

data.arc is read in place inside the game's RomFS, found through romfs.cfg (default
dump/modules/romfs.cfg, the file the runtime reads; plain or layered, see nca.RomfsImage).
Paths are the archive's own, e.g. "prebuilt:/nro/release/lua2cpp_mario.nro"; `get` writes each
file under its base name. `nro` extracts every module in prebuilt:/nro/release/ that is not
compiled in yet (not in dump/nro/bases.txt) into dump/nro, where the next `recomp.py all` picks
it up - the same place the runtime saves an NRO the game hands over (runtime/hle_ro.c). The
archive stores only hashes of names, so `nro` knows a module by the names in NRO_NAMES.

Layout (smash-arc's naming): a header, then a zstd-compressed file system table; a path's
hash40 (crc32 of the lowercase path | length << 32) picks a bucket, a binary search in the
bucket gives the path, and path -> file info index -> file info -> info-to-data -> folder
offset + file data locate the bytes. The table's header holds the game version (data_version:
13.0.5's is 0x0D0005, tools/game_version.py). Early releases of the game (the original 1.0.0,
and others before the table's version field) store the table in other forms and layouts
(table_form); those are not 13.0.5's, and are refused.
"""
import argparse
import os
import struct
import sys
try:
    from compression.zstd import ZstdError, decompress as zstd_decompress   # Python 3.14
except ImportError:                                                          # 3.10 to 3.13: the zstandard package
    try:
        from _opensmash_io import zstd_decompress, zstd_prefix
        ZstdError = ValueError
    except ImportError:
        import zstandard
        from zstandard import ZstdError

        def zstd_decompress(data):
            return zstandard.ZstdDecompressor().decompressobj().decompress(data)

if "__file__" in globals():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nca import RomfsImage, romfs_entries  # noqa: E402
from arc_header import DAMAGED, MAGIC, V1_FILE_DATA, V3_TABLE_SIZE, VERSION_FIELD, ZSTD_TABLE, read_data_version, readable  # noqa: E402
from arc_header import table_form as _table_form  # noqa: E402
from arc_index import ArcIndex, LOW40, NRO_DIR, NRO_NAMES, hash40  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(globals().get("__file__", "/app0/tools/arc.py"))))
NOT_13 = ("This game data is not version 13.0.5's ({}): OpenSmash needs version 13.0.5 of the game. Put the "
          "game's 13.0.5 update (an .nsp file) next to the game and set it up again.")


def table_form(read):
    return _table_form(read, V1_FILE_DATA, V3_TABLE_SIZE)


def form_text(form, layout):
    """A table form for a person (what a bug report should quote)."""
    return f"data.arc: {form} file table, {layout} layout"


def zstd_head(data, size):
    """At least the first `size` bytes `data` decompresses to, of a zstd frame given in part."""
    if "zstd_prefix" in globals():
        return zstd_prefix(data, size)
    try:
        from compression.zstd import ZstdDecompressor   # Python 3.14
        return ZstdDecompressor().decompress(data, max_length=size)
    except ImportError:
        return zstandard.ZstdDecompressor().decompressobj().decompress(data)


def data_version(read):
    return read_data_version(read, zstd_head, ZstdError, table_form)


def unzstd(data, what):
    """zstd_decompress; data that is not zstd is a damaged copy, said plainly."""
    try:
        return zstd_decompress(data)
    except ZstdError as e:
        raise SystemExit(DAMAGED.format(f"{what} could not be decompressed: {e}"))


def data_arc_offset(image):
    """Where data.arc starts in a RomFS image."""
    found = [off for path, off, _ in romfs_entries(image) if path == "data.arc"]
    if not found:
        raise SystemExit("no data.arc in the game's RomFS")
    return found[0]


def game_data_version(cfg):
    """data_version of data.arc in the RomFS a romfs.cfg reads (its files closed again)."""
    image = RomfsImage(cfg)
    try:
        base = data_arc_offset(image)
        return data_version(lambda off, size: image.read(base + off, size))
    finally:
        image.close()


class Arc(ArcIndex):
    def __init__(self, source):
        """`source`: a romfs.cfg, or read(offset, size) over data.arc's own bytes."""
        if isinstance(source, str):
            image = RomfsImage(source)
            base = data_arc_offset(image)
            self.read = lambda off, size: image.read(base + off, size)
        else:
            self.read = source
        form, layout, _size = table_form(self.read)
        if not readable(form, layout):
            raise SystemExit(NOT_13.format(form_text(form, layout)))
        hdr = self.header = struct.unpack("<7Q", self.read(0, 0x38))
        data_start, decomp, comp, _ = struct.unpack("<4I", self.read(hdr[4], 16))
        t = unzstd(self.read(hdr[4] + data_start, comp), "data.arc's file table")
        if len(t) != decomp:
            raise SystemExit(DAMAGED.format("data.arc's file table did not decompress whole"))

        super().__init__(t, hdr[2])

    def files_by_path(self):
        """(path hash40, region) -> where its data is, for every path (each region's variant of
        a regional file)."""
        out = {}
        for i in range(self.tab["paths"][2]):
            full = self._entry("paths", i, "<Q")[0]
            try:
                info = self._entry("info_indices", full >> 40, "<2I")[1]
                to_data, flags = self._entry("infos", info, "<4I")[2:]
            except struct.error:
                continue
            # (a regional file: an empty entry, then one per region - the game reads to_data + 1 + its region)
            for r in range(self.regions) if flags & 0x8000 else (0,):
                where = self._data(to_data + 1 + r if flags & 0x8000 else to_data)
                if where:
                    out[(full & LOW40, r)] = where
        return out

    def reachable(self):
        """Where the data of every info-to-data entry is: everything a file can lead to."""
        out = []
        for i in range(self.tab["info_to_datas"][2]):
            where = self._data(i)
            if where:
                out.append(where)
        return out

    def streams(self):
        """(stream hash40, variant) -> (offset in data.arc, size): the stream: files (music,
        movies), which are stored uncompressed outside the file section."""
        out = {}
        nidx, ndat = self.tab["stream_indices"][2], self.tab["stream_datas"][2]
        for i in range(self.tab["stream_entries"][2]):
            full, flags = self._entry("stream_entries", i, "<QI")
            index = full >> 40
            for r in range((14 if flags & 1 else 5) if flags & 3 else 1):   # localized / regional variants
                if index + r >= nidx:
                    break
                d = self._entry("stream_indices", index + r, "<I")[0]
                if d < ndat:
                    size, offset = self._entry("stream_datas", d, "<QQ")
                    out[(full & LOW40, r)] = (offset, size)
        return out

    def locate(self, path):
        """Look up a file by path or hash40."""
        return self.locate_hash(path if isinstance(path, int) else hash40(path))

    def get(self, path):
        where = self.locate(path)
        if where is None:
            return None
        off, stored, size, compressed = where
        data = self.read(off, stored)
        if compressed:
            data = unzstd(data, path if isinstance(path, str) else hex(path))
        if len(data) != size:
            raise SystemExit(f"{path}: {len(data)} bytes, the table says {size}")
        return data


def extract_nros(arc, out):
    """Every module of NRO_DIR not in `out` yet (by name, or in its bases.txt) into `out`;
    returns how many were written."""
    manifest = os.path.join(out, "bases.txt")
    known = {l.split()[0] for l in open(manifest)} if os.path.exists(manifest) else set()
    os.makedirs(out, exist_ok=True)
    n = 0
    for name in NRO_NAMES:
        module = "lua2cpp_" + name
        if module in known or os.path.exists(os.path.join(out, module + ".nro")):
            continue
        data = arc.get(NRO_DIR + module + ".nro")
        if data is None:
            continue                              # a fighter newer than this data.arc
        with open(os.path.join(out, module + ".nro"), "wb") as f:
            f.write(data)
        print(f"  {module}.nro ({len(data)})")
        n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["info", "get", "nro"])
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--out")
    ap.add_argument("--romfs-cfg")
    a = ap.parse_args()
    arc = Arc(a.romfs_cfg or os.path.join(ROOT, "dump", "modules", "romfs.cfg"))
    if a.cmd == "info":
        v = arc.version
        print(f"data.arc version {v >> 16}.{(v >> 8) & 0xFF}.{v & 0xFF}, {arc.buckets} buckets")
    elif a.cmd == "get":
        if not a.out:
            raise SystemExit("get needs --out <dir>")
        os.makedirs(a.out, exist_ok=True)
        for path in a.paths:
            data = arc.get(path)
            if data is None:
                print(f"  {path}: not in the archive")
                continue
            with open(os.path.join(a.out, path.rsplit("/", 1)[-1]), "wb") as f:
                f.write(data)
            print(f"  {path} ({len(data)})")
    elif a.cmd == "nro":
        extract_nros(arc, a.out or os.path.join(ROOT, "dump", "nro"))


if __name__ == "__main__":
    main()
