"""Read the resource archive header independently of the host decompression library."""
import struct

MAGIC = 0xABCDEF9876543210
# the file system table's forms (ArcCross's rules: github.com/Ploaj/ArcCross, ArcCross/ARC.cs)
ZSTD_TABLE = 0x10             # the table header's first field when the table is zstd-compressed
V1_FILE_DATA = 0x8824AF68     # file data starting before this: the original release's layout (1.0.0)
V3_TABLE_SIZE = 0x2992DD4     # a table this long or longer has the version field (13.0.5's is 0x31EA858)
VERSION_FIELD = 60            # the table's version field (Arc: after the counts and the region count)
DAMAGED = "This copy of the game looks damaged or incomplete ({}). Copy the game's files again."


def table_form(read, v1_file_data=V1_FILE_DATA, v3_table_size=V3_TABLE_SIZE):
    """How data.arc's file system table is stored, from `read(offset, size)` over data.arc:
    (form, layout, size). form: "zstd", or "uncompressed" or "raw" (early releases); layout:
    "v3" (with the version field: later releases, 13.0.5 among them), "v2" (an early
    release's, without it) or "v1" (the original release's, other structures altogether); size:
    the table's, uncompressed. Only zstd and v3 is read here (readable)."""
    hdr = struct.unpack("<7Q", read(0, 0x38))
    if hdr[0] != MAGIC:
        raise SystemExit(DAMAGED.format("data.arc does not begin as the game's does"))
    data_offset, decompressed, compressed, _ = struct.unpack("<4I", read(hdr[4], 16))
    if data_offset == ZSTD_TABLE:
        form, size = "zstd", decompressed
    elif data_offset > ZSTD_TABLE:
        form, size = "uncompressed", data_offset   # (the table itself, whose first field is its size)
    elif compressed:
        form, size = "raw", compressed
    else:   # (zeros: a copy cut short)
        raise SystemExit(DAMAGED.format("data.arc's file table is not there"))
    layout = "v1" if hdr[2] < v1_file_data else "v3" if size >= v3_table_size else "v2"
    return form, layout, size


def readable(form, layout):
    """Whether this reader reads a table of this form: 13.0.5's (zstd, with the version field)."""
    return form == "zstd" and layout == "v3"


def read_data_version(read, decode_prefix, decode_error=ValueError, detect_form=table_form):
    """data.arc's version field (0x0D0005 for 13.0.5), from `read(offset, size)` over data.arc,
    reading only the table's start; None for an early release's table, which has none."""
    form, layout, _size = detect_form(read)
    if not readable(form, layout):
        return None
    hdr = struct.unpack("<7Q", read(0, 0x38))
    data_start, _decomp, comp, _ = struct.unpack("<4I", read(hdr[4], 16))
    try:
        head = decode_prefix(read(hdr[4] + data_start, min(comp, 0x40000)), VERSION_FIELD + 4)
    except decode_error as e:
        raise SystemExit(DAMAGED.format(f"data.arc's file table could not be decompressed: {e}"))
    if len(head) < VERSION_FIELD + 4:
        raise SystemExit(DAMAGED.format("data.arc's file table is cut short"))
    return struct.unpack_from("<I", head, VERSION_FIELD)[0]
