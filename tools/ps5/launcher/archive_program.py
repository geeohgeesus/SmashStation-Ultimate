"""Read the boot modules directly from the selected player's 13.0.5 update."""
import os
import struct
import xml.etree.ElementTree as ET

from game_version import UPDATE_TITLE_VERSION
from launch_io import reader
from patch_metadata import (PATCH, TITLE, embedded_patch, embedded_records, package_entries,
                            package_records, patch_version)


def _xml_record(xml):
    root = ET.fromstring(xml)
    if root.findtext("Type") != "Patch":
        return None
    version = patch_version(xml)
    if version is None:
        return "different title", ()
    programs = []
    for item in root.findall("Content"):
        if item.findtext("Type") == "Program":
            ident = (item.findtext("Id") or "").strip().lower()
            if len(ident) != 32 or any(c not in "0123456789abcdef" for c in ident):
                raise ValueError("Invalid program ID in update metadata")
            programs.append((ident, None))
    return version, programs


def _binary_records(stream, entries, load_keys, errors):
    from nca import Nca, pfs0_entries
    tickets = None
    for name, offset, size in entries:
        if not name.lower().endswith(".cnmt.nca"):
            continue
        # Mixed packages can also contain unreadable DLC. Discard the entire
        # bad record, then continue looking for independently valid metadata.
        nca = None
        try:
            if size < 0xc00:
                raise ValueError("Incomplete metadata container")
            if tickets is None:
                tickets = package_tickets(stream, entries)
            try:
                keys = load_keys()
            except (ValueError, OSError):
                errors.add("keys")
                return
            nca = Nca(getattr(stream, "name", ""), offset=offset, stream=stream,
                      prod=keys, title_keys=tickets)
            if nca.title_id != PATCH:
                if nca.title_id & 0xfff == 0x800:
                    yield "different title", ()
                continue
            records = [embedded_patch(*entry) for entry in embedded_records(nca, size, pfs0_entries)]
            if not records:
                errors.add("metadata missing")
            yield from records
        except SystemExit as error:
            errors.add("keys" if "key" in str(error).lower() else "metadata invalid")
        except OSError:
            errors.add("unreadable")
        except (ValueError, IndexError, KeyError, struct.error, NotImplementedError, OverflowError) as error:
            # An unreadable directory in an encrypted container can be a key
            # mismatch or a bad transfer. Never print a backend error or path.
            encrypted = nca is not None and not nca.plaintext
            errors.add("keys" if encrypted and "directory" in str(error) else "metadata invalid")


# Prefer a precise failure on the matching update over an unrelated package.
FAILURES = ("missing", "addon", "different title", "header", "unreadable", "metadata missing",
            "metadata invalid", "keys", "old", "new", "program missing", "compressed", "ambiguous")


def best_reason(left, right):
    return max((left, right), key=FAILURES.index)


def _find_program(records, entries, names):
    reason = "addon"
    matches = set()
    for record in records:
        if record is None:
            continue
        version, programs = record
        if version == "different title":
            reason = best_reason(reason, version)
        elif version != UPDATE_TITLE_VERSION:
            reason = best_reason(reason, "old" if version < UPDATE_TITLE_VERSION else "new")
        elif len(programs) > 1:
            return "ambiguous", None
        elif not programs:
            reason = best_reason(reason, "program missing")
        else:
            ident, expected = programs[0]
            name = ident + ".nca"
            if name not in names:
                reason = best_reason(reason, "compressed" if ident + ".ncz" in names else "program missing")
            elif not names[name][1] or (expected is not None and names[name][1] != expected):
                return "metadata invalid", None
            else:
                matches.add(name)
    if len(matches) > 1:
        return "ambiguous", None
    if matches:
        name = matches.pop()
        return "verified", (name, names[name], entries)
    return reason, None


def inspect_package(stream, load_keys):
    """Use the same package selection rules for first boot, relink and live mounting."""
    size = stream.seek(0, 2)
    stream.seek(0)
    if stream.read(4) != b"PFS0":
        return "header", None
    entries = package_entries(stream, size)
    names = {name.lower(): (off, length) for name, off, length in entries}
    if len(names) != len(entries):
        return "ambiguous", None
    reason = "metadata missing"
    if any(name.endswith(".cnmt.xml") for name in names):
        try:
            records = (_xml_record(xml) for xml in package_records(stream, entries))
            reason, program = _find_program(records, entries, names)
        except (ET.ParseError, ValueError, LookupError):
            reason, program = "metadata invalid", None
        if program:
            return "xml", program
        if reason == "ambiguous":
            return reason, None
    if any(name.endswith(".cnmt.nca") for name in names):
        errors = set()
        records = _binary_records(stream, entries, load_keys, errors)
        result, program = _find_program(records, entries, names)
        if program:
            return "embedded", program
        for error in errors:
            result = best_reason(result, error)
        if reason == "metadata missing":
            return result, None
        reason = best_reason(reason, result)
    return reason, None


def update_program(stream, keys=None):
    reason, program = inspect_package(stream, lambda: keys or {})
    if reason in ("metadata invalid", "ambiguous", "program missing", "header"):
        raise ValueError("Invalid or incomplete update program")
    return program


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
