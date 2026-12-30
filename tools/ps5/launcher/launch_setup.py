"""Runs under the PS5 application's private interpreter and in host tests."""
import json
import os
import struct
import xml.etree.ElementTree as ET
from contextlib import contextmanager

from game_version import MAIN_BUILD_ID, REQUIRED, UPDATE_TITLE_VERSION
from lift import Lifter
from launch_io import native, reader, report


def translator_check():
    image = struct.pack("<5I", 0x8B010000, 0xF9000040, 0xB5000040, 0xD2800120, 0xD65F03C0)
    body, unsupported, _ = Lifter(image, {0}).lift_function(0, len(image))
    if unsupported or "f_7100000000" not in body:
        raise RuntimeError("The on-console ARM64 translation check failed")


def backup_paths(root):
    selected = []
    try:
        with reader(os.path.join(root, "opensmash-paths.json")) as config:
            if config.seek(0, 2) > 32768:
                raise ValueError("Backup path configuration is too large")
            config.seek(0)
            obj = json.loads(config.read().decode("utf-8"))
            if not isinstance(obj, dict) or not isinstance(obj.get("files"), list):
                raise ValueError("Expected a list of backup paths")
            selected = [path for path in obj["files"] if isinstance(path, str)]
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        report("Backup path configuration failed")
    try:
        selected = list(selected) + [os.path.join(root, name) for name in sorted(os.listdir(root))
                                     if name.lower().endswith((".7z", ".xci", ".nsp", ".nsz", ".zip"))]
    except OSError as error:
        report("App folder enumeration failed")
    return dict.fromkeys(selected)


def program_status(root):
    for path in (os.path.join(root, "exefs", "main"), "/data/opensmash/exefs/main"):
        try:
            with reader(path) as main:
                header = main.read(0x100)
                size = main.seek(0, 2)
        except OSError as error:
            report("Main lookup failed")
            continue
        if (len(header) != 0x100 or header[:4] != b"NSO0"
                or header[0x40:0x60] != bytes.fromhex(MAIN_BUILD_ID).ljust(32, b"\0")
                or struct.unpack_from("<I", header, 0x18)[0] != 0x39C8440):
            return "Unrecognized game executable", None
        flags = struct.unpack_from("<I", header, 0x0c)[0]
        for i in range(3):
            at, _, length = struct.unpack_from("<III", header, 0x10 + 0x10*i)
            stored = struct.unpack_from("<I", header, 0x60 + 4*i)[0] if flags & (1 << i) else length
            if length and (not stored or at < 0x100 or at + stored > size):
                return "Incomplete game executable", None
        return "Version " + REQUIRED + " identified", os.path.dirname(path)
    return "Game executable pending", None


VERIFIED = "Version " + REQUIRED + " verified"
# Result screen space is limited to two status lines and four action lines.
UPDATE_HELP = {
    "missing": ("Add the 13.0.5 update", "Place the 13.0.5 .nsp beside eboot.bin. Press X to retry."),
    "addon": ("No update in the package", "Keep DLC in dlc/. Add the 13.0.5 .nsp beside eboot.bin."),
    "different title": ("Update for a different game", "Use the Smash Ultimate 13.0.5 update. Press X to retry."),
    "header": ("Unsupported update file", "Extract the original .nsp. Renaming an archive will not work."),
    "unreadable": ("Cannot read the update", "Check the file transfer and folder access. Press X to retry."),
    "metadata missing": ("Update metadata missing", "Use a complete .nsp with its original content metadata."),
    "metadata invalid": ("Invalid or incomplete update", "Check the transfer and the original .nsp. Press X to retry."),
    "old": ("Update older than 13.0.5", "Replace it with the Smash 13.0.5 .nsp. Press X to retry."),
    "new": ("Update newer than 13.0.5", "SSU requires the Smash 13.0.5 .nsp. Press X to retry."),
    "keys": ("Cannot open update metadata", "Check prod.keys beside eboot.bin and the update transfer."),
    "program missing": ("Update program missing", "Use the full 13.0.5 .nsp with its program and metadata."),
    "compressed": ("Compressed update program", "Use the uncompressed 13.0.5 update .nsp. Press X to retry."),
    "ambiguous": ("Multiple update entries", "Keep one complete 13.0.5 update beside eboot.bin."),
}


def _find_update(paths, root, log=False):
    from archive_program import best_reason, inspect_package, personal_keys
    keys = None

    def load_keys():
        nonlocal keys
        if keys is None:
            keys = personal_keys(root, paths)
        return keys

    choice = None
    sources = set()
    failure = "missing"
    for path in paths:
        if not path.lower().endswith((".nsp", ".nsz")):
            continue
        ext = path[-4:].lower()
        try:
            with reader(path) as stream:
                reason, program = inspect_package(stream, load_keys)
                if log and program:
                    report(f"Read {ext} metadata from a {stream.seek(0, 2)}-byte file")
        except (OSError, ValueError, IndexError, KeyError, struct.error, ET.ParseError,
                SystemExit, NotImplementedError, OverflowError) as error:
            if log:
                report(f"Reading {ext} metadata failed")
            reason = "unreadable" if isinstance(error, OSError) else "metadata invalid"
            program = None
        if program:
            if choice is not None:
                # 1.0.6 ignored packages without XML. Keep its choice when a
                # newly visible copy names exactly the same program and size.
                previous = choice[1]
                if reason in sources or (program[0], program[1][1]) != (previous[0], previous[1][1]):
                    failure, choice = "ambiguous", None
                    break
            if choice is None or reason == "xml":
                choice = path, program
            sources.add(reason)
        else:
            failure = best_reason(failure, reason)
    if log:
        outcome = "verified " + ("xml" if "xml" in sources else "embedded") if choice else failure
        report("Update check: " + outcome)
    return (VERIFIED, choice) if choice else (UPDATE_HELP[failure][0], None)


def inspect_inputs(root="/app0", check_prepared=True):
    base = "Add the extracted .xci game backup"
    program = program_status(root)[0] if check_prepared else "Checking the update"
    paths = list(backup_paths(root))
    for path in paths:
        if not path.lower().endswith(".xci"):
            continue
        try:
            with reader(path) as stream:
                stream.seek(0x100)
                if stream.read(4) == b"HEAD":
                    base = "Game card image located"
                    report(f"Read .xci metadata from a {stream.seek(0, 2)}-byte file")
                    break
                base = "Invalid game card image"
        except (OSError, ValueError, struct.error):
            report("Reading .xci metadata failed")
            base = "Could not read game backup"
    update, _ = _find_update(paths, root, log=True)
    return base, update, program


def selected_update(selected, root="/app0"):
    return _find_update(selected, root)[1]


def _scan_optional_dlc(root, paths, keys, folder):
    from addons import DlcReadError, refresh_addons
    try:
        refresh_addons(root, paths, keys, folder)
    except DlcReadError as error:
        member = ": " + error.member if error.member else ""
        report("DLC scan interrupted. Keeping the previous list. " + error.package + member)
    except (ValueError, OSError) as error:
        report("DLC scan interrupted. Keeping the previous list.")


def _player_resources(image, base, info, backend, menu_text):
    from service_mods import gamebanana_menu, player_directory
    needs_lists = getattr(image, "needs_motion_lists", False)
    if not (menu_text or needs_lists):
        return image
    selected = image
    directory = None
    try:
        root, length, directory = player_directory(image)
        if menu_text:
            selected = gamebanana_menu(image, backend, root, directory)
    except (Exception, SystemExit) as error:
        report("Keeping original menu text (%s)" % type(error).__name__)
    if needs_lists:
        from game_assets import mounted_motion_reader, stock_motion_reader
        try:
            # Use the same generation for the directory, offsets and actual bytes.
            # A menu text wrapper must not hide the original mount's plugin flag.
            if directory is None:
                raise ValueError("No mounted file directory")
            selected.stock_motion = mounted_motion_reader(image, root, length, backend, directory)
            report("Mounted fighter motion directory ready")
        except (Exception, SystemExit) as error:
            report("Mounted fighter motion directory unavailable (%s)" % type(error).__name__)
            try:
                selected.stock_motion = stock_motion_reader(base, info, backend)
                report("Stock fighter motion directory ready")
            except (Exception, SystemExit) as error:
                report("Stock fighter motion directory unavailable (%s)" % type(error).__name__)
    return selected


@contextmanager
def player_filesystem(root="/app0", compile_entry=False, with_mods=True):
    from addons import apply_base_roster
    from archive_program import UpdateExeFS, personal_keys
    from game_assets import open_updated_image, resource_info
    from game_card import card_filesystem, open_card
    paths = list(backup_paths(root))
    match = selected_update(paths, root)
    if match is None:
        raise ValueError("Select one readable 13.0.5 update package")
    path, program = match
    keys = personal_keys(root, paths)
    # Building an overlay opens another reader while the player is running.
    # That reader must never rewrite the live add-on list or roster.
    if with_mods:
        _scan_optional_dlc(root, paths, keys, os.environ.get("SSU_PLAYER_DIR", "/data/opensmash/build/13.0.5/player"))
    with reader(path) as update, open_card(paths) as card:
        if card is None:
            raise ValueError("Place the extracted .xci beside the app")
        report("Player opened the extracted XCI for direct reads")
        archive = UpdateExeFS(update, program, keys)
        if with_mods:
            try:
                apply_base_roster(os.environ.get("SSBU_DATA_ROOT", "/data/opensmash/build"), archive)
            except (ValueError, OSError, ImportError) as error:
                report("Base roster setup failed")
        if compile_entry:
            translate_sdk(archive.read_module("sdk"), "sdk")
        base, _ = card_filesystem(card, keys)
        with open_updated_image(card, base, archive.section.nca, native) as image:
            info = resource_info(image, native)
            report(f"Player opened data.arc from the selected backup and update ({info['size']} bytes)")
            if with_mods:
                from service_mods import mount
                with mount(image) as mounted:
                    selected = _player_resources(mounted, image, info, native,
                                                 not os.path.isfile('/data/opensmash/original-menu-text.enabled'))
                    try:
                        yield selected
                    finally:
                        # All native file handles have been released by this point.
                        # Drop borrowed buffers and break the reader -> image cycle.
                        if hasattr(selected, "stock_motion"):
                            del selected.stock_motion
            else:
                yield image


def build_from_backup(base_status, update_status, root="/app0", folder="/data/opensmash/build/13.0.5", *, full=False):
    if base_status != "Game card image located":
        return "Game executable pending", "Place the extracted Smash .xci beside the app"
    if update_status != VERIFIED:
        for status, action in UPDATE_HELP.values():
            if update_status == status:
                return "Game executable pending", action
        return "Game executable pending", UPDATE_HELP["missing"][1]
    from archive_program import UpdateExeFS, personal_keys
    from build_identity import COMPILER_ABI, FIGHTER_ABI, PLAYER_ABI
    from fighter_build import build_stock, selected_modules
    from player_files import prepare_player
    from startup_program import build_program
    selected = list(backup_paths(root))
    current, match = _find_update(selected, root, log=False)
    if match is None:
        return "Game executable pending", current + ". Press X to rescan."
    path, program = match
    with reader(path) as stream:
        native.progress("Opening the verified update's executable files")
        try:
            keys = personal_keys(root, selected)
            archive = UpdateExeFS(stream, program, keys)
        except ValueError as error:
            if "owner's prod.keys" in str(error):
                return "Personal keys needed", "Place your prod.keys beside eboot.bin, then press X"
            raise
        native.progress("Checking supplied DLC for the player")
        _scan_optional_dlc(root, selected, keys, os.path.join(folder, "player"))
        if full:
            import standalone
            if standalone.build(archive, root, selected, keys, native, folder):
                import skyline_player
                step = "stage and roster setup"
                try:
                    import service_mods
                    service_mods.refresh_stage_layout(native)
                    step = "Skyline startup"
                    skyline_player.prepare(archive, root, selected, keys, native, folder)
                except (Exception, SystemExit) as error:
                    if os.environ.get("OPENSMASH_SESSION_MODE") != "local":
                        raise
                    os.environ.pop("SSU_SKYLINE_GENERATION", None)
                    os.environ["SSU_PLAYER_DIR"] = os.path.join(folder, "player")
                    os.environ["SSU_PLUGIN_RECOVERY"] = "1"
                    # Session-only diagnostics use fixed categories, never raw exception paths.
                    import errno
                    reason = ("Console storage is full." if isinstance(error, OSError) and error.errno == errno.ENOSPC else
                              "A file is missing." if isinstance(error, FileNotFoundError) else
                              "Insufficient memory." if isinstance(error, MemoryError) else
                              "A file could not be read or written." if isinstance(error, OSError) else "")
                    os.environ["SSU_RECOVERY_STEP"] = (step + " failed. " + reason).strip()
                    report("Skyline startup failed. Using the verified local game without mods")
                    native.progress("Plugin build failed. Opening without mods. See launch.log")
                return "Console build verified", "Ready to play"
            raise ValueError("The full player was not linked")
        result = build_program(archive, folder, native, COMPILER_ABI, native.progress)
        report(f"Local startup program: {result['routines']} functions, all direct guest calls linked, "
               f"{len(result['runtime_symbols'])} player runtime symbols. Output SHA-256 {result['object']}")
        player = prepare_player(archive, folder, result, os.path.join(root, "opensmash-player.a"), native,
                                PLAYER_ABI, native.progress)
        report(f"Player startup: {player['routines']} entries in three module tables, {player['bound']} native "
               f"OpenSmash functions bound. Output SHA-256 {player['object']}")
        report(f"Player can resolve {player['sdk_exports']} native SDK exports by name")
        report("PS5 graphics link: " + ", ".join(player["graphics"]))
        native.progress("Compiling the full fighter roster from your backup")
        count = build_stock(selected_modules(root), selected, keys, archive, folder, native, FIGHTER_ABI)
        report(f"Wrote {count} stock module objects and the table for the player link")
        return "Version " + REQUIRED + " verified", f"{count} stock modules compiled. Player link pending."


def console_player(base, update):
    import standalone
    from build_storage import clear_interrupted_outputs
    # Only prepare online services after the linked player and mod set agree.
    os.environ["OPENSMASH_SESSION_MODE"] = "local"
    os.environ.pop("SSU_PLUGIN_RECOVERY", None)
    os.environ.pop("SSU_RECOVERY_STEP", None)
    os.environ.pop("SSU_SKYLINE_GENERATION", None)
    os.environ["SSU_PLAYER_DIR"] = os.path.join(standalone.ROOT, "player")
    os.makedirs(os.environ["SSU_PLAYER_DIR"], exist_ok=True)
    # A previous interrupted final save can otherwise block the tiny DLC
    # index written before standalone.build gets a chance to run.
    player = os.environ["SSU_PLAYER_DIR"]
    clear_interrupted_outputs(player, (*standalone.OUTPUTS, "ssu-build.json"))
    if not any(os.path.islink(p) for p in (player, os.path.join(player, "skyline"),
                                           os.path.join(player, "skyline", "dump"))):
        clear_interrupted_outputs(os.path.join(player, "skyline", "dump", "modules"),
                                  (*standalone.OUTPUTS, "plugins-build.json"))
    result, action = build_from_backup(base, update, folder=standalone.ROOT, full=True)
    report("Console build verified" if result == "Console build verified" else "Console build incomplete")
    return result == "Console build verified", action


def translate_startup(root="/app0"):
    _, exefs = program_status(root)
    if not exefs:
        return None
    path = os.path.join(exefs, "sdk")
    with reader(path) as stream:
        if not 0 < stream.seek(0, 2) <= 64 << 20:
            raise ValueError("Unexpected SDK executable size")
        stream.seek(0)
        raw = stream.read()
    return translate_sdk(raw, path)


def translate_sdk(raw, path):
    from nso import Module
    sdk = Module(path, raw=raw, digest=native.sha256 if native else None)
    if not sdk.verified or sdk.build_id != "5FD4F531C1195E9E5510C9E73F22CD39612839F8":
        raise ValueError("The SDK executable does not match 13.0.5")
    symbol = "_ZN2nn4init5StartEmmPFvvES2_"
    start, size = next((off, n) for name, off, n, info, _ in sdk.exports if name == symbol and info & 15 == 2)
    if size == 0 or size % 4 or start < sdk.text.mem or start + size > sdk.text.end:
        raise ValueError("Invalid SDK startup function")
    entries = {off for _, off, _, info, _ in sdk.exports if info & 15 == 2}
    # A tail branch can reference a private routine which is absent from the export table.
    # For this single-function translation, record direct branch targets outside the body.
    for pc in range(start, start + size, 4):
        word = sdk.u32(pc)
        if word & 0x7c000000 == 0x14000000:
            delta = ((word & 0x03ffffff) ^ 0x02000000) - 0x02000000
            dest = pc + delta * 4
            if dest in sdk.text and not start <= dest < start + size:
                entries.add(dest)
    lifter = Lifter(sdk.image, entries, base=0x7109000000)
    body, unsupported, _ = lifter.lift_function(start, size)
    if unsupported:
        raise ValueError(f"SDK startup contains unsupported instructions: {unsupported}")
    if native:
        declarations = [f"GuestFn f_{lifter.base + offset:x};" for offset in sorted(lifter.callees)]
        native.save_entry('\n'.join(['#include "recomp.h"', *declarations, body, '']))
    report(f"Translated nn::init::Start from the verified retail SDK: {size // 4} instructions")
    return size // 4
