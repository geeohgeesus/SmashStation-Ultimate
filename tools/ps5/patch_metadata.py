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
        yield stream.read(length)


def patch_versions(stream, size):
    versions = set()
    for xml in package_records(stream, package_entries(stream, size)):
        version = patch_version(xml)
        if version is not None:
            versions.add(version)
    return versions
