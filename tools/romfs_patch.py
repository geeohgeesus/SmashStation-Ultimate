"""Read the base/update mapping and hashes for Smash's patched filesystem."""
import bisect
import struct

from game_version import needs

NODE = 0x4000


def bucket_tree(table, entry_size, fmt):
    """Entries of a BKTR bucket tree (one level of offset nodes), and the end offset."""
    if len(table) < 16:
        raise ValueError("Incomplete patch table header")
    _, sets, end = struct.unpack_from("<IIQ", table, 0)
    if sets > (NODE - 0x10) // 8:
        raise SystemExit("patch table with more than one level of offset nodes: not supported")
    out = []
    for k in range(sets):
        o = NODE * (1 + k)
        if o + 16 > len(table):
            raise ValueError("Incomplete patch table node")
        _, n, _ = struct.unpack_from("<IIQ", table, o)
        if n > (NODE - 16) // entry_size or o + 16 + n * entry_size > len(table):
            raise ValueError("Invalid patch table entry count")
        out += [struct.unpack_from(fmt, table, o + 0x10 + j * entry_size) for j in range(n)]
    return out, end


class PatchImage:
    def __init__(self, nca, *, load_hashes=True):
        self.nca = nca
        self.exefs = self.nca.section(1)
        sec = self.sec = self.nca.section(0)
        if sec is None or sec.enc_type != 4:
            raise SystemExit("the update's RomFS is not a patch (BKTR) section")
        fsh = sec.fs_header
        ind_off, ind_size = struct.unpack_from("<QQ", fsh, 0x100)
        ctr_off, ctr_size = struct.unpack_from("<QQ", fsh, 0x120)
        generation, self.secure = struct.unpack_from("<II", fsh, 0x140)
        if fsh[0x110:0x114] != b"BKTR" or fsh[0x130:0x134] != b"BKTR":
            raise SystemExit("patch tables missing")
        for off, size in ((ind_off, ind_size), (ctr_off, ctr_size)):
            if not 0 < size <= 64 << 20 or (hasattr(sec, "end") and off + size > sec.end - sec.start):
                raise ValueError("Patch table lies outside the update")
        self.ind, self.vend = bucket_tree(sec.read_raw(ind_off, ind_size), 0x14, "<QQi")
        self.ctr, self.cend = bucket_tree(sec.read_raw(ctr_off, ctr_size), 0x10, "<QIi")
        self.iv = [e[0] for e in self.ind]
        self.cv = [e[0] for e in self.ctr]
        for offsets, end in ((self.iv, self.vend), (self.cv, self.cend)):
            if (not offsets or offsets[0] != 0 or offsets[-1] >= end
                    or any(a >= b for a, b in zip(offsets, offsets[1:]))):
                raise ValueError("Invalid patch mapping offsets")
        if any(storage not in (0, 1) for _, _, storage in self.ind):
            raise ValueError("Unknown patch storage index")
        self.data_end = ind_off              # the patch's own data comes before its tables
        ivfc = fsh[0x08:0x100]
        if ivfc[:4] != b"IVFC":
            raise SystemExit("no hash tree (IVFC) on the update's RomFS")
        self.levels = [struct.unpack_from("<QQI", ivfc, 0x10 + i * 0x18) for i in range(6)]   # (offset, size, block size log2)
        self.l6, self.l6size, blocklog = self.levels[5]
        if blocklog > 24 or self.l6 + self.l6size > self.vend:
            raise ValueError("Invalid filesystem hash-block layout")
        self.block = 1 << blocklog
        self.blocks = (self.l6size + self.block - 1) // self.block
        self.hashes = self.hash_level(4) if load_hashes else None

    def hash_level(self, i):
        """Hash level i + 1 (0 = level 1 ... 4 = level 5), which the update carries whole: one
        that takes some of it from the original release isn't 13.0.5's (which carries its own)."""
        off, size, _ = self.levels[i]
        return self._read_hashes(off, size)

    def _read_hashes(self, off, size):
        out = bytearray()
        for _pv, n, st, ph in self.pieces(off, size):
            if st != 1:
                raise SystemExit(needs("this update takes some of its hashes from the original release, "
                                       "which the 13.0.5 update doesn't"))
            out += self.storage(ph, n)
        return bytes(out)

    def storage(self, off, size):
        """The patch's own data (section-relative), decrypted: each region has its own counter."""
        if off < 0 or size < 0 or off + size > self.cend:
            raise ValueError("Patch data range exceeds its storage")
        out = bytearray()
        while size:
            k = bisect.bisect_right(self.cv, off) - 1
            end = self.cv[k + 1] if k + 1 < len(self.cv) else self.cend
            n = min(size, end - off, 2 << 20)
            out += self.sec.read_raw(off, n, struct.pack(">II", self.secure, self.ctr[k][2]))
            off += n
            size -= n
        return bytes(out)

    def pieces(self, v, size):
        """(virtual offset, length, storage, physical offset) covering [v, v + size)."""
        if v < 0 or size < 0 or v + size > self.vend:
            raise ValueError("Requested data lies outside the patched image")
        while size:
            k = bisect.bisect_right(self.iv, v) - 1
            end = self.iv[k + 1] if k + 1 < len(self.iv) else self.vend
            n = min(size, end - v)
            yield v, n, self.ind[k][2], self.ind[k][1] + (v - self.ind[k][0])
            v += n
            size -= n

    def vread(self, v, size, base=None):
        """The updated section's bytes; base(orig offset, n, virtual offset) supplies base pieces."""
        out = bytearray()
        for pv, n, st, ph in self.pieces(v, size):
            if st == 1:
                out += self.storage(ph, n)
            elif base:
                out += base(ph, n, pv)
            else:
                raise LookupError(f"bytes at {pv:#x} come from the original release (at {ph:#x})")
        return bytes(out)

    def block_hash(self, b):
        """Level-6 block b's SHA-256."""
        if not 0 <= b < self.blocks:
            raise ValueError("Invalid filesystem hash-block index")
        if self.hashes is not None:
            return self.hashes[b * 32:b * 32 + 32]
        off, size, _ = self.levels[4]
        if (b + 1) * 32 > size:
            raise ValueError("Incomplete filesystem hash table")
        return self._read_hashes(off + b * 32, 32)
