"""Read the file table of a Switch PFS0 or HFS0 container."""
import struct


def partition_files(f, at, hfs):
    """[(name, offset in the file, size)] of the PFS0 (0x18-byte entries) or HFS0 (0x40-byte
    entries) partition at `at`; the data follows the header."""
    f.seek(at)
    head = f.read(0x10)
    magic, esz = (b"HFS0", 0x40) if hfs else (b"PFS0", 0x18)
    if head[:4] != magic:
        raise SystemExit(f"{f.name}: no {magic.decode()} partition at byte {at:#x}")
    count, strsz = struct.unpack_from("<II", head, 4)
    table = f.read(count * esz + strsz)
    strings = table[count * esz:]
    base = at + 0x10 + count * esz + strsz
    out = []
    for i in range(count):
        off, size, name_off = struct.unpack_from("<QQI", table, i * esz)
        out.append((strings[name_off:strings.index(b"\0", name_off)].decode(), base + off, size))
    return out
