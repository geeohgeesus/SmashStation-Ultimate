"""Read the boot modules directly from the selected player's 13.0.5 update."""
import os
import xml.etree.ElementTree as ET

from game_version import UPDATE_TITLE_VERSION
from launch_io import reader
from patch_metadata import PATCH, TITLE, package_entries, package_records, patch_version


def update_program(stream):
    entries = package_entries(stream, stream.seek(0, 2))
    names = {name.lower(): (off, size) for name, off, size in entries}
    if len(names) != len(entries):
        raise ValueError("The update has duplicate entries")
    programs = set()
    for xml in package_records(stream, entries):
        if patch_version(xml) == UPDATE_TITLE_VERSION:
            for content in ET.fromstring(xml).findall("Content"):
                if content.findtext("Type") == "Program":
                    ident = (content.findtext("Id") or "").lower()
                    if len(ident) != 32 or any(c not in "0123456789abcdef" for c in ident):
                        raise ValueError("Invalid program ID in the update metadata")
                    programs.add(ident + ".nca")
    if not programs:
        return None
    if len(programs) != 1 or not programs.issubset(names):
        raise ValueError("The 13.0.5 update must contain its unique program")
    name = programs.pop()
    return name, names[name], entries


def personal_keys(app, paths):
    candidates = [p for p in paths if os.path.basename(p).lower() == "prod.keys"]
    if len(candidates) > 1:
        raise ValueError("Select a single prod.keys for this backup")
    for path in candidates or (os.path.join(app, "prod.keys"), os.path.join(app, "keys", "prod.keys")):
        try:
            with reader(path) as stream:
                if stream.seek(0, 2) > 2 << 20:
                    raise ValueError("Unexpected prod.keys file size")
                stream.seek(0)
                lines = stream.read().decode("utf-8").lstrip("\ufeff").splitlines()
        except FileNotFoundError:
            continue
        keys = {}
        for line in lines:
            name, sep, value = line.partition("=")
            if sep:
                try:
                    keys[name.strip().lower()] = bytes.fromhex(value.strip())
                except ValueError:
                    continue
        return keys
    return {}


def package_tickets(stream, entries):
    from nca import common_ticket
    tickets = {}
    for name, off, size in entries:
        if name.lower().endswith(".tik") and 0 < size <= 65536:
            stream.seek(off)
            ticket = common_ticket(stream.read(size))
            if ticket:
                tickets[ticket[0]] = ticket[1]
    return tickets


class UpdateExeFS:
    def __init__(self, stream, program, keys):
        from nca import Nca, pfs0_entries
        _, (start, length), entries = program
        tickets = package_tickets(stream, entries)
        try:
            nca = Nca(stream.name, offset=start, stream=stream, prod=keys, title_keys=tickets)
            if nca.content_type != 0 or nca.title_id not in (TITLE, PATCH) or not 0 < nca.size <= length:
                raise ValueError("The update's program does not belong to Smash")
            self.section = nca.section(1)
            sec = self.section
            if (sec is None or sec.start < 0xC00 or sec.end > length or sec.end <= sec.start
                    or sec.data_off + sec.data_size > sec.end - sec.start or sec.data_size < 16):
                raise ValueError("Invalid program ExeFS section")
            from struct import unpack_from
            header = sec.read(0, 16)
            if len(header) != 16 or header[:4] != b"PFS0":
                raise ValueError("The update's executable table could not be opened")
            count, strings = unpack_from("<II", header, 4)
            if count > 4096 or 16 + count * 24 + strings > min(sec.data_size, 4 << 20):
                raise ValueError("Invalid program ExeFS table")
            self.modules = {}
            for name, pos, size in pfs0_entries(sec):
                if name not in ("main", "subsdk0", "sdk"):
                    continue
                if name in self.modules or not 256 <= size <= 64 << 20 or pos + size > sec.data_size:
                    raise ValueError("Invalid boot module in the update")
                self.modules[name] = pos, size
        except SystemExit as exc:
            raise ValueError(str(exc)) from None
        if self.modules.keys() != {"main", "subsdk0", "sdk"}:
            raise ValueError("The update lacks one of its boot modules")

    def read_module(self, name):
        off, size = self.modules[name]
        # Keep intermediate encrypted and decrypted buffers below the console I/O limit.
        result = bytearray()
        while len(result) < size:
            count = min(size - len(result), 2 << 20)
            chunk = self.section.read(off + len(result), count)
            if len(chunk) != count:
                raise ValueError("Incomplete read of the update's " + name)
            result.extend(chunk)
        return result
