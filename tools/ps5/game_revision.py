#!/usr/bin/env python3
"""Identify the Smash revision from an extracted main executable or a patch's package metadata."""
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import game_version
from ps5.patch_metadata import PATCH, TITLE, patch_version, patch_versions


@dataclass(frozen=True)
class Revision:
    version: str
    title_version: int
    main_id: str
    text_bytes: int


OLDER_BASE = Revision("13.0.4", 1966080, game_version.MAIN_BUILD_ID_13_0_4, 0x39C7E90)
BUILD_TARGET = Revision(game_version.REQUIRED, game_version.UPDATE_TITLE_VERSION, game_version.MAIN_BUILD_ID, 0x39C8440)
REVISIONS = (OLDER_BASE, BUILD_TARGET)
UPDATE_SUFFIXES = {".nsp", ".nsz", ".zip"}
PENDING_VERIFICATION = "romfs.verify-pending"


def main_revision(path):
    with path.open("rb") as stream:
        header = stream.read(0x100)
        file_bytes = stream.seek(0, 2)
    if len(header) != 0x100 or header[:4] != b"NSO0":
        raise ValueError(f"{path.name} has no complete NSO main header")
    if struct.unpack_from("<I", header, 4)[0] != 0:
        raise ValueError(f"Unknown NSO header version in {path.name}")
    for revision in REVISIONS:
        if header[0x40:0x60] == bytes.fromhex(revision.main_id).ljust(32, b"\0"):
            if struct.unpack_from("<I", header, 0x18)[0] != revision.text_bytes:
                raise ValueError(f"The main ID is {revision.version}, but its code size differs")
            flags = struct.unpack_from("<I", header, 0x0c)[0]
            for index in range(3):
                offset, _, size = struct.unpack_from("<III", header, 0x10 + 0x10 * index)
                stored = struct.unpack_from("<I", header, 0x60 + 4 * index)[0] if flags & (1 << index) else size
                if (size and not stored) or (stored and (offset < len(header) or offset + stored > file_bytes)):
                    raise ValueError(f"The {revision.version} main has an incomplete segment")
            return revision
    raise ValueError(f"Unrecognized Smash main build ID {header[0x40:0x60].hex().upper()}")


def identify_patch(stream, *, required=True):
    stream.seek(0)
    if stream.read(4) in (b"PK\x03\x04", b"PK\x05\x06"):
        versions = set()
        try:
            with zipfile.ZipFile(stream) as archive:
                for member in archive.infolist():
                    if member.is_dir() or not member.filename.lower().endswith((".nsp", ".nsz")):
                        continue
                    with archive.open(member) as package:
                        # Seeking to the end of a deflated NSP would inflate the entire backup.
                        # The ZIP directory already records the member's uncompressed size.
                        versions.update(patch_versions(package, member.file_size))
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as error:
            raise ValueError(f"Cannot read the update ZIP: {error}") from error
    else:
        versions = patch_versions(stream, stream.seek(0, 2))
    if not versions:
        if not required:
            return None
        raise ValueError("No readable Smash patch record found. An extracted exefs/main can also identify the build.")
    if len(versions) != 1:
        raise ValueError("The input contains conflicting Smash patch versions")
    return revision_for_title_version(versions.pop())


def revision_for_title_version(value):
    for revision in REVISIONS:
        if revision.title_version == value:
            return revision
    raise ValueError(f"Unsupported Smash patch title version {value}")


def inspect_updates(paths):
    matches, problems = [], []
    for path in paths:
        try:
            with path.open("rb") as stream:
                revision = identify_patch(stream, required=False)
        except (OSError, ValueError, ET.ParseError, struct.error) as error:
            problems.append((path, str(error)))
            continue
        if revision is not None:
            matches.append((path, revision))
    return matches, problems


def staged_updates(folder):
    if not folder.is_dir():
        raise NotADirectoryError(f"Cannot open the backup folder {folder}")
    paths, problems = [], []

    def unreadable(error):
        problems.append((Path(error.filename), error.strerror))

    for directory, _, names in os.walk(folder, onerror=unreadable):
        for name in names:
            path = Path(directory, name)
            if path.suffix.lower() in UPDATE_SUFFIXES and not path.is_symlink() and path.is_file():
                paths.append(path)
    matches, file_problems = inspect_updates(sorted(paths))
    return matches, problems + file_problems


def target_update(folder):
    found, problems = staged_updates(folder)
    matches = [path for path, rev in found if rev == BUILD_TARGET]
    if len(matches) == 1:
        return matches[0]
    if matches:
        choices = ", ".join(str(path.relative_to(folder)) for path in matches)
        raise ValueError(f"Multiple {BUILD_TARGET.version} updates in {folder}: {choices}. Select one update file.")
    message = f"No readable Smash {BUILD_TARGET.version} update in {folder}"
    if found:
        message += ". Available versions: " + ", ".join(sorted({rev.version for _, rev in found}))
    if problems:
        path, problem = problems[0]
        message += f". Could not read {path}: {problem}"
    raise ValueError(message)


def require_build_target(revision):
    if revision != BUILD_TARGET:
        raise ValueError(f"The PS5 build targets {BUILD_TARGET.version}. Apply the {BUILD_TARGET.version} update "
                         f"to the {revision.version} backup before compiling.")


def require_verified_data(modules):
    if (Path(modules) / PENDING_VERIFICATION).exists():
        raise ValueError("The update did not finish verification. Run game-data preparation again.")
    report = Path(modules) / "romfs.unverified.txt"
    if report.exists():
        raise ValueError(f"The updated game data contains unverified blocks. See {report}.")


def check_prepared_inputs(main, modules, *, update=None, require_image=True):
    """Check the executable and any staged game data before using a prepared tree."""
    revision = select_revision(main, update)
    require_build_target(revision)
    require_verified_data(modules)
    cfg = Path(modules) / "romfs.cfg"
    if require_image or cfg.exists():
        import arc
        try:
            version = arc.game_data_version(str(cfg))
        except (SystemExit, OSError, ValueError, IndexError, struct.error) as e:
            raise ValueError(f"Cannot verify the prepared game data in {cfg}: {e}") from e
        if version != game_version.DATA_ARC_VERSION:
            found = game_version.version_text(version) if version is not None else "an earlier release"
            raise ValueError(f"The prepared game data is {found}. Apply the {BUILD_TARGET.version} update before compiling.")
    return revision


def select_revision(main=None, update=None):
    detected = main_revision(main) if main is not None else None
    if update is not None:
        if update.is_dir():
            update = target_update(update)
        with update.open("rb") as stream:
            patch = identify_patch(stream)
        if detected is not None and detected != patch:
            raise ValueError(f"Mixed revisions: main is {detected.version}, update is {patch.version}. "
                             "Apply the update before compiling.")
        return patch
    if detected is None:
        raise ValueError("Supply --main or --update")
    return detected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, help="extracted exefs/main")
    parser.add_argument("--update", type=Path, help="update package, ZIP or folder containing updates")
    parser.add_argument("--list-updates", type=Path, metavar="FOLDER", help="list Smash updates in a backup folder")
    args = parser.parse_args()
    if args.list_updates is not None and (args.main or args.update):
        parser.error("--list-updates takes a folder on its own")
    try:
        if args.list_updates is not None:
            found, problems = staged_updates(args.list_updates)
            for path, problem in problems:
                print(f"{path}: {problem}", file=sys.stderr)
            for path, rev in found:
                print(f"{rev.version}\t{path.relative_to(args.list_updates)}")
            if not found:
                raise ValueError("No readable Smash updates found")
            return
        revision = select_revision(args.main, args.update)
    except (OSError, ValueError, ET.ParseError, struct.error) as error:
        parser.exit(1, f"{error}\n")
    print(f"Super Smash Bros. Ultimate {revision.version} (patch {revision.title_version})")


if __name__ == "__main__":
    main()
