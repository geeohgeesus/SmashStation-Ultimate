"""Discover the player's Smash DLC packages before the game enumerates add-on content."""
import os
import struct
import time
from io import BytesIO

from archive_program import package_tickets
from game_card import secure_files
from game_version import MAIN_BUILD_ID, UPDATE_TITLE_VERSION
from launch_io import dlc_label, file_digest, native, reader, report
from nca import Nca, addon_line, addon_record, pfs0_entries
from patch_metadata import TITLE, package_entries
from startup_build import write_atomic
from unlock_all import LAYOUTS, SAVE, unlock, validate_fighter_save


def milestone_time(seconds):
    # The embedded player has neither datetime's math dependency nor a usable gmtime.
    days, seconds = divmod(int(seconds), 86400)
    cycles, days = divmod(days, 146097)  # Days in 400 Gregorian years.
    year = 1970 + 400 * cycles
    while True:
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        if days < 365 + leap:
            break
        days -= 365 + leap
        year += 1
    for month, length in enumerate((31, 28 + leap, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31), 1):
        if days < length:
            break
        days -= length
    hour, seconds = divmod(seconds, 3600)
    minute, second = divmod(seconds, 60)
    return year, month, days + 1, hour, minute, second


def roster_pending(save_root):
    path = os.path.join(save_root, SAVE)
    return os.path.join(os.path.dirname(os.path.dirname(path)), ".opensmash-base-roster")


def validate_roster(data):
    validate_fighter_save(data, MAIN_BUILD_ID)
    if struct.unpack_from("<II", data, 4) != (0x1b, 0xd005):
        raise ValueError("The loaded save does not have the 13.0.5 format")


def backup_roster(save_root, original):
    directory = os.path.join(save_root, "save_backups")
    os.makedirs(directory, exist_ok=True)
    if native:
        digest = native.sha256(original).hex()
    else:
        import hashlib
        digest = hashlib.sha256(original).hexdigest()
    backup = os.path.join(directory, "system_data.before-all-base-" + digest[:16] + ".bin")
    try:
        if file_digest(backup) != digest:
            raise ValueError("The roster backup did not match its original")
    except FileNotFoundError:
        write_atomic(backup, original)
        if file_digest(backup) != digest:
            raise ValueError("The roster backup was incomplete")
    return digest


def unlock_live_roster(live, save_root):
    """Called on the game's frame thread with its active 13.0.5 system save."""
    validate_roster(live)
    path = os.path.join(save_root, SAVE)
    with reader(path) as stream:
        original = stream.read(LAYOUTS[MAIN_BUILD_ID][1] + 1)
    validate_roster(original)
    now = milestone_time(time.time())
    backup_roster(save_root, original)
    # If the player closes before Smash's next autosave, the launcher finishes
    # the request against this profile's committed save on its next launch.
    write_atomic(roster_pending(save_root), b"13.0.5\n")
    added, _, _ = unlock(live, now)
    report(f"Debug menu: unlocked the active base roster ({len(added)} new entries)")
    return len(added)


def apply_base_roster(save_root, archive):
    pending = roster_pending(save_root)
    try:
        with reader(pending) as stream:
            if stream.read(16) != b"13.0.5\n":
                raise ValueError("Unrecognized roster request")
    except FileNotFoundError:
        return
    report("Base roster: checking the game version and save")
    off, _ = archive.modules["main"]
    header = archive.section.read(off, 0x60)
    if header[:4] != b"NSO0" or header[0x40:0x60] != bytes.fromhex(MAIN_BUILD_ID).ljust(32, b"\0"):
        raise ValueError("Cannot identify the game's save layout")
    path = os.path.join(save_root, SAVE)
    marker = os.path.dirname(os.path.dirname(path)) + ".commit"
    try:
        with reader(marker):
            report("Base roster: waiting for the game to finish its save commit")
            return
    except FileNotFoundError:
        pass
    try:
        with reader(path) as stream:
            size = LAYOUTS[MAIN_BUILD_ID][1]
            original = stream.read(size + 1)
    except FileNotFoundError:
        # The player removed the old save. A newly created profile starts normally.
        os.unlink(pending)
        return
    validate_roster(original)
    data = bytearray(original)
    report("Base roster: verified the save layout")
    added, marked, cleared = unlock(data, milestone_time(time.time()))
    if added or marked or cleared:
        report("Base roster: backing up the save before applying the unlocks")
        if file_digest(path) != backup_roster(save_root, original):
            raise ValueError("The original roster save changed before the update")
        write_atomic(path, data)
    os.unlink(pending)
    report(f"Base roster: all 74 save entries enabled ({len(added)} newly unlocked)")


def package_addons(path, keys, payload=None):
    with (reader(path) if payload is None else BytesIO(payload)) as stream:
        if path.lower().endswith(".xci"):
            entries = [(name, off, size) for name, (off, size) in secure_files(stream).items()]
        else:
            entries = package_entries(stream, stream.seek(0, 2))
        tickets = package_tickets(stream, entries)
        for name, off, size in entries:
            if not name.lower().endswith(".cnmt.nca"):
                continue
            nca = Nca(path, offset=off, stream=stream, prod=keys, title_keys=tickets)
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
            for filename, at, length in pfs0_entries(section):
                if not filename.lower().endswith(".cnmt"):
                    continue
                if length < 0x20 or at + length > section.data_size:
                    raise ValueError("Truncated content metadata entry")
                record = addon_record(section.read(at, min(length, 0x2c)))
                if record and record[0] == TITLE:
                    owner, index, version, required = record
                    if nca.title_id != owner + 0x1000 + index or required > UPDATE_TITLE_VERSION:
                        raise ValueError("Add-on identity or required game version does not match")
                    yield record


_PACKAGES = (".nsp", ".nsz")
_SOURCES = _PACKAGES + (".xci", ".zip", ".7z")
_MEMBER_LIMIT = 384 << 20  # Match the console's 7z reader.
_SCAN_ERRORS = (OSError, ValueError, IndexError, struct.error, SystemExit)


def _package_name(name):
    parts = name.replace("\\", "/").split("/")
    return (name.lower().endswith(_PACKAGES) and "__MACOSX" not in parts
            and not parts[-1].startswith("._"))


def _directory_error(error):
    raise error  # An incomplete scan must never replace a working aoc.cfg.


def _sources(root, paths):
    # An update or game card can also contain add-on metadata.
    packages = dict.fromkeys(p for p in paths if p.lower().endswith(_SOURCES))
    for name in sorted(os.listdir(root)):
        if name.lower() != "dlc":
            continue
        directory = os.path.join(root, name)
        if os.path.islink(directory) or not os.path.isdir(directory):
            continue
        for current, dirs, files in os.walk(directory, onerror=_directory_error):
            dirs[:] = sorted(d for d in dirs if d != "__MACOSX")
            for filename in sorted(files):
                if filename.startswith("._") or not filename.lower().endswith(_SOURCES):
                    continue
                path = os.path.join(current, filename)
                if not os.path.islink(path):
                    packages[path] = None
    return packages


def _archive_entries(path):
    # Bind each member to its archive index. Names are labels, never paths to
    # create on disk. Keep the archive open to reuse the cached solid block.
    if path.lower().endswith(".7z"):
        if native is None:
            raise ValueError("The 7z reader requires the console launcher")
        archive = native.mod_7z(path)
        for index, name, size in native.mod_members(archive):
            if _package_name(name):
                yield name, size, lambda i=index: native.unpack_member(archive, i)
        return

    import zipfile
    import zlib
    try:
        with reader(path) as source, zipfile.ZipFile(source) as archive:
            if len(archive.filelist) > 16000:
                raise ValueError("Too many ZIP entries")
            for item in archive.infolist():
                if not item.is_dir() and _package_name(item.filename):
                    yield item.filename, item.file_size, lambda entry=item: archive.read(entry)
    except (zipfile.BadZipFile, zlib.error, RuntimeError, EOFError) as error:
        raise ValueError(f"Cannot read ZIP directory: {error}") from None


class DlcReadError(ValueError):
    def __init__(self, path, error):
        super().__init__(f"{os.path.basename(path)}: {error}")
        self.package = dlc_label(path)
        self.member = error.package if isinstance(error, DlcReadError) else ""


def _scan_source(path, keys):
    if not path.lower().endswith((".zip", ".7z")):
        found = False
        for record in package_addons(path, keys):
            found = True
            yield record
        if found:
            report(f"DLC package {dlc_label(path)}")
        return
    count = 0
    for name, size, read in _archive_entries(path):
        try:
            if size > _MEMBER_LIMIT:
                raise ValueError("Extract this package into dlc/ (over 384 MiB)")
            payload = read()
            if len(payload) != size:
                raise ValueError("Incomplete archive member")
            yield from package_addons(name, keys, payload)
            del payload
            count += 1
        except (Exception, SystemExit) as error:
            raise DlcReadError(name, error) from None
    report(f"DLC archive {dlc_label(path)}: {count} packages checked")


def refresh_addons(root, paths, keys, folder):
    records = {}
    for path in _sources(root, paths):
        try:
            for record in _scan_source(path, keys):
                index, version = record[1:3]
                if index not in records or records[index][2] < version:
                    records[index] = record
        except _SCAN_ERRORS as error:
            raise DlcReadError(path, error) from None
    output = os.path.join(folder, "aoc.cfg")
    prefix = b"# OpenSmash PS5 add-on content from the selected packages\n"
    data = prefix + "".join(addon_line(*records[i]) for i in sorted(records)).encode("ascii")
    try:
        with reader(output) as old:
            current = old.read(len(data) + 1)
    except FileNotFoundError:
        current = b""
    if data != current and (records or current.startswith(prefix)):
        os.makedirs(folder, exist_ok=True)
        write_atomic(output, data)
    report(f"DLC scan: {len(records)} Smash add-on contents from the selected backup and DLC folder")
    return records
