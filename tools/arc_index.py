"""Look up files in the resource archive's decompressed directory table."""
import struct

try:
    from binascii import crc32
except ImportError:
    # The embedded PS5 Python has no binascii module. Only path names need hashing.
    def crc32(data):
        value = 0xffffffff
        for byte in data:
            value ^= byte
            for _ in range(8):
                value = (value >> 1) ^ (0xedb88320 if value & 1 else 0)
        return value ^ 0xffffffff


def hash40(path):
    data = path.lower().encode()
    return crc32(data) | (len(data) << 32)


NRO_DIR = "prebuilt:/nro/release/"
# Every module in 13.0.5's NRO_DIR (98): the fighters, plus common, item, element (shared by
# Pyra/Mythra), koopag (Giga Bowser), ptrainer, and the Mii enemies of Spirits/Classic.
NRO_NAMES = ("bayonetta brave buddy captain chrom cloud common daisy dedede demon diddy dolly donkey duckhunt "
             "edge eflame element elight falco fox gamewatch ganon gaogaen gekkouga ike inkling item jack kamui "
             "ken kirby koopa koopag koopajr krool link littlemac lucario lucas lucina luigi mario mariod marth "
             "master metaknight mewtwo miienemyf miienemyg miienemys miifighter miigunner miiswordsman murabito "
             "nana ness pacman packun palutena peach pfushigisou pichu pickel pikachu pikmin pit pitb plizardon "
             "popo ptrainer purin pzenigame reflet richter ridley robot rockman rosetta roy ryu samus samusd "
             "sheik shizue shulk simon snake sonic szerosuit tantan toonlink trail wario wiifit wolf yoshi "
             "younglink zelda").split()
LOW40 = (1 << 40) - 1


class ArcIndex:
    def __init__(self, table, file_section):
        self.t, self.file_section = table, file_section
        t = table
        (_size, paths, info_indices, folders, offsets_1, child_hashes, infos, info_to_datas, datas,
         offsets_2, datas_2) = struct.unpack_from("<11I", t, 0)
        # the extra folders, infos, info-to-datas and datas: entries a patch added after each table's
        # own ones, which the table's last section (after datas, see mods.py) indexes; the counts
        # the game itself reads (f_710374f910)
        (self.regions, _, _, self.version, extra_folders, _, _, extra_infos, extra_2,
         extra_datas) = struct.unpack_from("<BBHIIIIIII", t, 56)
        o = 0x58 + self.regions * 12                 # header, then one 12-byte entry per region
        quick_dirs, stream_hashes, stream_indices, stream_datas = struct.unpack_from("<4I", t, o)
        o += 16 + quick_dirs * 12
        self.tab = {}   # name -> (offset, entry size, count)
        for name, count, size in (("stream_hash_to_entry", stream_hashes, 8), ("stream_entries", stream_hashes, 12),
                                  ("stream_indices", stream_indices, 4), ("stream_datas", stream_datas, 16)):
            self.tab[name] = (o, size, count)
            o += count * size
        groups, self.buckets = struct.unpack_from("<2I", t, o)
        self.bucket_table = o + 8
        o = self.bucket_table + self.buckets * 8
        for name, count, size in (("hash_to_path", groups, 8), ("paths", paths, 32), ("info_indices", info_indices, 8),
                                  ("dir_hash_to_info", folders, 8), ("dirs", folders, 0x34),
                                  ("folder_offsets", offsets_1 + offsets_2 + extra_folders, 0x1C),
                                  ("child_hashes", child_hashes, 8), ("infos", infos + datas_2 + extra_infos, 16),
                                  ("info_to_datas", info_to_datas + datas_2 + extra_2, 12),
                                  ("datas", datas + datas_2 + extra_datas, 16)):
            self.tab[name] = (o, size, count)
            o += count * size
        if o > len(t):
            raise struct.error("Incomplete archive file table")
        self.extra_at = o   # the extra section (patch-added files by hash), to the table's end

    def _entry(self, table, index, fmt):
        offset, size, count = self.tab[table]
        if not 0 <= index < count:
            raise struct.error(f"{table} index outside archive table")
        return struct.unpack_from(fmt, self.t, offset + index * size)

    def _data(self, to_data):
        """(offset in data.arc, stored size, size, flags) of an info-to-data entry, or None."""
        try:
            folder, data, _ = self._entry("info_to_datas", to_data, "<3I")
            folder_offset = self._entry("folder_offsets", folder, "<Q")[0]
            in_folder, stored, size, flags = self._entry("datas", data, "<4I")
        except struct.error:   # an index past its table
            return None
        return self.file_section + folder_offset + in_folder * 4, stored, size, flags

    def locate_hash(self, h):
        """Return the archive offset, stored size, original size, and compression flag."""
        if not self.buckets:
            return None
        start, count = struct.unpack_from("<2I", self.t, self.bucket_table + (h % self.buckets) * 8)
        lo, hi = start, start + count
        while lo < hi:
            mid = (lo + hi) // 2
            v = self._entry("hash_to_path", mid, "<Q")[0]
            if v & LOW40 == h:
                break
            lo, hi = (mid + 1, hi) if v & LOW40 < h else (lo, mid)
        else:
            return None
        full = self._entry("paths", v >> 40, "<Q")[0]
        info = self._entry("info_indices", full >> 40, "<2I")[1]
        _, _, to_data, flags = self._entry("infos", info, "<4I")
        where = self._data(to_data + 1 if flags & 0x8000 else to_data)   # (a regional file: its first region's)
        if where is None:
            return None
        offset, stored, size, flags = where
        return offset, stored, size, bool(flags & 3)
