"""Read the public revision record from a Smash update without unpacking its game data."""
from io import BytesIO
import struct
import xml.etree.ElementTree as ET

from partition_table import partition_files

TITLE = 0x01006A800016E000
PATCH = 0x01006A800016E800


def patch_version(xml):
    root = ET.fromstring(xml)
    if root.findtext("Type") != "Patch":
        return None
    if int(root.findtext("Id") or "0", 16) != PATCH or int(root.findtext("OriginalId") or "0", 16) != TITLE:
        return None
    return int(root.findtext("Version") or "-1")


def package_entries(stream, size):
    stream.seek(0)
    header = stream.read(16)
    if len(header) != 16 or header[:4] != b"PFS0":
        raise ValueError("Expected an NSP package with a PFS0 table")
    count, strings = struct.unpack_from("<II", header, 4)
    table_size = 24 * count + strings
    if table_size > min(size - 16, 16 * 1024 * 1024):
        raise ValueError("Invalid patch file table size")
    table = stream.read(table_size)
    if len(table) != table_size:
        raise ValueError("Incomplete patch file table")
    entries = partition_files(BytesIO(header + table), 0, False)
    for name, offset, length in entries:
        if offset + length > size:
            raise ValueError("Package is incomplete: a file extends past its end")
    return entries


def package_records(stream, entries):
    for name, offset, length in sorted(entries, key=lambda entry: entry[1]):
        if not name.lower().endswith(".cnmt.xml"):
            continue
        if length > 1024 * 1024:
            raise ValueError("Invalid patch metadata range")
        stream.seek(offset)
        record = stream.read(length)
        if len(record) != length:
            raise ValueError("Incomplete patch metadata")
        yield record


def embedded_records(nca, size, list_files):
    """Bound every read within the selected metadata entry, for both updates and DLC."""
    section = nca.section(1)
    if (nca.content_type != 1 or not 0xc00 <= nca.size <= size or section is None
            or not 0xc00 <= section.start < section.end <= nca.size
            or not 16 <= section.data_size <= section.end - section.start - section.data_off):
        raise ValueError("Invalid content metadata container")
    header = section.read(0, 16)
    if len(header) != 16 or header[:4] != b"PFS0":
        raise ValueError("Invalid content metadata directory")
    count, strings = struct.unpack_from("<II", header, 4)
    if 16 + 24 * count + strings > min(4 << 20, section.data_size):
        raise ValueError("Content metadata directory exceeds its section")
    for filename, at, length in list_files(section):
        if filename.lower().endswith(".cnmt"):
            if length < 0x20 or at + length > section.data_size:
                raise ValueError("Truncated content metadata entry")
            yield section, at, length


def embedded_patch(section, at, length):
    """Read only a packaged patch's header and content table, never its history."""
    def read(off, count):
        if off + count > length:
            raise ValueError("Incomplete patch record")
        data = section.read(at + off, count)
        if len(data) != count:
            raise ValueError("Incomplete patch record")
        return data

    header = read(0, 0x20)
    title, version, kind = struct.unpack_from("<QIB", header)
    if kind != 0x81:
        return None
    if title != PATCH:
        return "different title", ()
    extra, count, references = struct.unpack_from("<HHH", header, 0x0e)
    start = 0x20 + extra
    if extra < 0x18 or start + count * 0x38 + references * 0x10 > length:
        raise ValueError("Invalid patch content table")
    if struct.unpack("<Q", read(0x20, 8))[0] != TITLE:
        return "different title", ()
    programs = []
    # PackagedContentInfo, read in batches so large tables stay cheap on the console.
    for first in range(0, count, 128):
        records = read(start + first * 0x38, min(count - first, 128) * 0x38)
        for i in range(0, len(records), 0x38):
            if records[i + 0x36] == 1:
                ident = records[i + 0x20:i + 0x30].hex()
                size = int.from_bytes(records[i + 0x30:i + 0x35], "little")
                programs.append((ident, size))
                if len(programs) > 1:
                    raise ValueError("Multiple patch programs")
    return version, programs


def patch_versions(stream, size):
    versions = set()
    for xml in package_records(stream, package_entries(stream, size)):
        version = patch_version(xml)
        if version is not None:
            versions.add(version)
    return versions
