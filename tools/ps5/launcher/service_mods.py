"""Publish verified, reversible data.arc overlays from the player's mod library."""
from bisect import bisect_right
from contextlib import contextmanager, ExitStack
import json
import os
import re
import shutil
import stat
import time
from mod_compat import entry_stat, active_folders, ordered_folders, plugin_entries, plugin_owners, plugin_files

ROOT = "/data/opensmash/marketplace"
MIB = 1 << 20
_mounted = ""
_mounted_image = None
_running = ()
_at_boot = ()
_results = {}
_load_order = ()
_net_selection = None
_net_error = ""


def state():
    try:
        with open(os.path.join(ROOT, "library.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"installed": {}, "enabled": [], "generation": ""}


def save(book):
    os.makedirs(ROOT, exist_ok=True)
    path = os.path.join(ROOT, "library.json")
    tmp = path + ".tmp"
    f = open(tmp, "w", encoding="utf-8")
    try:
        with f:
            json.dump(book, f)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def patches(book):
    value = book.get("code_patches")
    return int(value) if isinstance(value, bool) else -1


def change_patches(direction):
    """The desktop helper isn't present. Store this in the PS5 library."""
    book = state()
    choices = (-1, 1, 0)
    value = choices[(choices.index(patches(book)) + direction) % len(choices)]
    if value == -1:
        book.pop("code_patches", None)
    else:
        book["code_patches"] = bool(value)
    save(book)


def display_title(entry):
    if entry.get("skyline") == "ultimate_shadow":
        return "[Echo Fighter] " + entry["title"]
    if entry.get("skyline") == "thevisitorluigiiceball":
        return "[Original plugin] " + entry["title"]
    if entry.get("skyline"):
        return "[Skyline] " + entry["title"]
    if entry.get("file") == "fighter_sonic_c07_ultimate_shadow_c07_standalone_e630f.rar":
        return "[Sonic c07] " + entry["title"]
    if entry.get("costume_only"):
        return "[Costume only] " + entry["title"]
    return entry["title"]


def result(key, book):
    import mod_feedback
    return mod_feedback.status(key, book, _running, _results, _load_order)


def snapshot(pending=None, *, details=False):
    import mod_feedback
    book = state()
    rows = []
    for key, entry in book["installed"].items():
        changed = pending is not None and key in pending
        enabled = pending[key] is not None if changed else key in book["enabled"]
        code = result(key, book)[0] if details else 0
        active = key in _running and _results.get(key, (0,))[0] not in (mod_feedback.SKIPPED, mod_feedback.FAILED)
        row = (display_title(entry), enabled, active)
        if pending is not None:
            row += (changed,)
        rows.append((*row, code) if details else row)
    return patches(book), rows


def stage_routes(book):
    gen = book.get("generation", "")
    if not book["enabled"] or not re.fullmatch(r"set-[0-9]{1,20}", gen):
        return False
    try:
        st = entry_stat(os.path.join(ROOT, gen, "stages.bin"))
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(st.st_mode) or not 72 <= st.st_size <= 6152 or st.st_size % 64 != 8:
        raise ValueError("Invalid stage resources. Re-enable your stage mod.")
    return True


def folder_labels(book):
    """Allocate PC display names in install order, including disabled copies."""
    import mods
    labels, taken = {}, set()
    # Reserve the literal names looked up by HDR's plugins before catalog titles.
    for key, entry in sorted(book["installed"].items(), key=lambda item: not item[1].get("hdr")):
        folders = entry["folders"]
        base = mods.safe_name(entry["title"] or entry["file"])
        for sub in folders:
            leaf = entry.get("leaves", {}).get(sub, sub)
            label = base if len(folders) == 1 else base + " - " + mods.safe_name(leaf)
            if entry.get("hdr"):
                if leaf not in mods.HDR_FOLDERS:
                    raise ValueError("Invalid HDR resource folder")
                label = leaf
            final, index = label, 2
            while final.casefold() in taken:
                final, index = f"{label} ({index})", index + 1
            taken.add(final.casefold())
            labels[key, sub] = final
    return labels


def _net_roots(book, *, stages=()):
    """Map the applied overlay back to its original mod folders, in PC display names."""
    if not book["enabled"]:
        return []
    generation = book["generation"]
    if not re.fullmatch(r"set-[0-9]{1,20}", generation):
        raise ValueError("Missing mod generation")
    with open(os.path.join(ROOT, generation, "applied.json"), encoding="utf-8") as f:
        record = json.load(f)
    applied = record["mods"]
    if not isinstance(record.get("stages", []), list) or tuple(record.get("stages", [])) != stages:
        raise ValueError("The applied stages do not match the active stage table")
    paths, roots = [], []
    if len(set(book["enabled"])) != len(book["enabled"]):
        raise ValueError("Duplicate mod entry")
    labels = folder_labels(book)
    for key in book["enabled"]:
        entry = book["installed"][key]
        if not re.fullmatch(r"[0-9]+-[0-9]+-[0-9a-f]{32}", key) or not entry["folders"]:
            raise ValueError("Invalid mod key or empty pack")
        for sub in active_folders(entry):
            if not re.fullmatch(r"[0-9]{3,}", sub):
                raise ValueError("Invalid mod folder")
            path = os.path.join(ROOT, "files", key, sub)
            if not all(stat.S_ISDIR(entry_stat(p).st_mode) for p in (os.path.dirname(path), path)):
                raise ValueError("Missing mod folder")
            paths.append(key + "/" + sub)
            roots.append((path, labels[key, sub]))
    if book.get("folder_order"):
        by_path = dict(zip(paths, roots))
        paths = ["/".join(pair) for pair in ordered_folders(book, book["enabled"])]
        roots = [by_path[p] for p in paths]
    if paths != applied or len(set(paths)) != len(paths) or len(paths) > 4096:
        raise ValueError("Mounted mods do not match the last apply")
    return roots


def _net_files(root):
    """Validate the tree without following links. Match desktop mod_tree_hash's
    depth boundary when reporting files to the relay."""
    pending = [(root, "", 0)]
    while pending:
        folder, prefix, depth = pending.pop()
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            rel = prefix + name
            if len(os.fsencode(path)) >= 1024 or "\\" in name:
                raise ValueError("Invalid online mod path")
            entry = entry_stat(path)
            if stat.S_ISDIR(entry.st_mode):
                pending.append((path, rel + "/", depth + 1))
            elif stat.S_ISREG(entry.st_mode) and entry.st_size >= 0:
                if depth <= 16:
                    yield rel, entry.st_size
            else:
                raise ValueError("Unsupported online mod file: " + rel)


def effects_only(book):
    """Standard plugin support for an overlay with slot effects but no guest code."""
    generation = book.get("generation", "")
    return bool(book["enabled"] and generation and generation == book.get("effects_generation")
                and re.fullmatch(r"set-[0-9]{1,20}", generation))


def _slot_effects(roots):
    import mods
    for root in roots:
        for folder, _, names in os.walk(os.path.join(root, "effect", "fighter")):
            if any(mods.ONE_SLOT_EFFECT.match(os.path.relpath(os.path.join(folder, name), root))
                   for name in names if name.lower().endswith(".eff")):
                return True
    return False


def _check_player(book):
    generation = book["generation"]
    needs_plugins = any(plugin_entries(book["installed"][k]) for k in book["enabled"])
    standard = effects_only(book)
    if (standard and needs_plugins or
            os.environ.get("SSU_EFFECTS_GENERATION") != (generation if standard else None)):
        raise ValueError("Effect selection changed. Restart SSU to load the correct player.")
    needs_plugins = needs_plugins or standard
    stages = stage_routes(book)
    if (os.environ.get("SSU_STAGE_GENERATION") != (generation if stages else None) or
            (os.environ.get("SSU_STAGE_ONLY") == "1") != (stages and not needs_plugins)):
        raise ValueError("Stage selection changed. Restart SSU to load the right stage files.")
    if os.environ.get("SSU_SKYLINE_GENERATION") != (generation if needs_plugins or stages else None):
        raise ValueError("Plugin selection changed. Restart SSU to load the correct player.")
    return needs_plugins, stages


def _net_stages(folder):
    import stage_mods
    with open(os.path.join(folder, "stages.bin"), "rb") as f:
        data = f.read(6153)
    rows = stage_mods.read_stages_bin(data)
    with open(os.path.join(folder, "applied.json"), encoding="utf-8") as f:
        stages = json.load(f)["stages"]
    if not isinstance(stages, list) or not stages or not all(isinstance(s, str) for s in stages):
        raise ValueError("Invalid added stage list")
    expected = {stage_mods.hash40(s) for s in stages}
    targets = {(r[0], r[1]) for r in rows}
    if (len(expected) != len(stages) or len(targets) != len(rows) or
            {r[0] for r in rows} != expected or
            any(not all(r[:3]) or max(r) >= 1 << 40 for r in rows)):
        raise ValueError("Invalid added stage routes")
    return tuple(stages), data


def _legacy_rule(book, plugins, *, verify=False):
    """The original Freeze Ball plugin supersedes its old resource-pack fallback.
    Other plugins can coexist. The fallback never adds a lobby entry."""
    from mod_compat import PACKAGES, PLUGINS
    original = "thevisitorluigiiceball"
    rule = ""
    for key in book["enabled"]:
        profile = book["installed"][key].get("profile")
        if not profile:
            continue
        if verify and (profile != "ice_ball_c01" or PACKAGES.get(key) != original):
            raise ValueError("Unrecognized legacy mod profile")
        if profile == "ice_ball_c01":
            rule = profile
    if rule and (original in plugins or "gb_" + PLUGINS[original] in plugins):
        return ""
    return rule


def _online_selection(book):
    """Confirm the local player uses what the relay will advertise.
    Generated stage routes, CSK records and guest IDs stay on this console."""
    if os.environ.get("SSU_PLUGIN_RECOVERY") == "1":
        raise ValueError("Mod build failed. Check launch.log and reopen SSU.")
    needs_plugins, stages = _check_player(book)
    generation = book["generation"]
    folder = os.path.join(ROOT, generation)
    stage_ids, table = _net_stages(folder) if stages else ((), b"")
    roots = _net_roots(book, stages=stage_ids)
    plugins, registrations = (), []
    if needs_plugins:
        import csk
        import skyline_player
        plugins = tuple(name for name, _ in skyline_player.selected(book, ROOT))
        if os.environ.get("SSU_SKYLINE_NAMES", "") != ",".join(plugins):
            raise ValueError("The active plugins differ from the linked player. Restart SSU.")
        registrations = csk.load(folder)
        if registrations != skyline_player._entries(plugins):
            raise ValueError("Character registrations changed. Reopen SSU.")
    rule = _legacy_rule(book, plugins, verify=True)
    return (generation, tuple(book["enabled"]), roots, patches(book), plugins, registrations, table, rule)


def prepare_online(book, native):
    """Freeze the JOIN list before sign-in. Never advertise a failed scan as stock."""
    global _net_selection, _net_error
    _net_selection = None
    _net_error = ""
    try:
        selection = _online_selection(book)
        # A first-run character registration can take another launch to
        # appear. It doesn't change the files used for OpenSmash matching.
        if "ultimate_shadow" in selection[4] and not any(row.get("plugin") == "ultimate_shadow" and
                row.get("kind") == "ui_chara_db" for row in selection[5]):
            native.log("Shadow roster entry pending. Reopen SSU before using this fighter.")
        # Every category uses the same OpenSmash traversal and code-patch
        # setting. Never add console-only records to the room list.
        if native.online_mods(selection[2], selection[3], _net_files) is not True:
            raise ValueError("Cannot verify the online mod list")
        _net_selection = selection
        return True
    except (KeyError, OSError, TypeError, ValueError, RuntimeError, MemoryError, OverflowError, ImportError) as exc:
        _net_error = str(exc) if isinstance(exc, ValueError) else ""
        native.log("Keeping this session local. Mod matching failed (%s)." % type(exc).__name__)
        return False


def online_error():
    return _net_error or "SSU could not verify the current mod selection. Reopen SSU and check launch.log."


DESKTOP_LIBRARIES = (".dll", ".so", ".dylib")
IMPORT_FORMATS = (".zip", ".7z", ".rar", ".nro")
CONFIG_FILES = ("config_param.toml", "config_stage.toml")


def archive_path(name, *, inspect_plugins=False, classify_desktop=False):
    name = name.replace("\\", "/")
    parts = name.rstrip("/").split("/")
    if len(name) > 768 or any(c in name for c in "\0\r\n:") or any(s in ("", ".", "..") or len(s.encode()) > 255 for s in parts):
        raise ValueError("Invalid mod archive path")
    if parts[-1].lower().endswith((".nso", ".prx", ".elf", ".exe")) or (
            not classify_desktop and parts[-1].lower().endswith(DESKTOP_LIBRARIES)):
        raise ValueError("This archive includes unsupported executable files.")
    if not inspect_plugins and parts[-1].lower().endswith(".nro"):
        raise ValueError("This mod requires a Switch plugin.")
    return parts


def _rar_plan(native, path):
    # The native reader never writes a filename supplied by an archive.
    # Verify the entire manifest before opening even one destination.
    manifest = []
    def scan(name, size):
        manifest.append((len(manifest), name, size))
    native.rar_visit(path, scan)
    return manifest


_UNPACK_BLOCK = 512 * 1024
_UNPACK_WRITERS = 4


class _ModOutput:
    """One decoder, independent file writers. Never split a member across writers."""

    def __init__(self, folder, progress, count, total, threaded):
        self.folder = folder
        self.progress = progress
        self.count = count
        self.total = total
        self.threaded = threaded
        self.created = set()
        self.pending = self.blocks = self.error = self.file = None
        self.workers = []
        self.can_expand = False
        self.written = self.files = self.left = self.next_update = 0
        self.wait = 0.

    @property
    def worker(self):
        return self.workers[0] if self.workers else None

    def __enter__(self):
        if self.threaded and (self.total >= 8 * MIB or self.count >= 128):
            from queue import Queue
            # Each pending file holds up to 1 MiB, whole or streamed. Up
            # to four pending and four active files, regardless of mod size.
            self.pending = Queue(4)
            self._start_writers(1)
            self.can_expand = bool(self.workers) and self.count >= 16
        return self

    def _start_writers(self, count):
        from threading import Thread
        for i in range(len(self.workers), count):
            worker = Thread(target=self._run, name="SSU mod writer %d" % i)
            try:
                worker.start()
            except (RuntimeError, OSError):
                break  # Use the writers already running, or fall back to serial.
            self.workers.append(worker)

    def _finish(self):
        if self.blocks is not None:
            self._put(self.blocks, None)
            self.blocks = None
        if self.file is not None:
            out, self.file = self.file, None
            out.close()

    @staticmethod
    def _open(path, size):
        return open(path, "xb", buffering=max(8192, min(size, 2 * MIB)))

    @staticmethod
    def _store(out, data):
        if out.write(data) != len(data):
            raise OSError("Short write while unpacking mod")

    def _run(self):
        while (job := self.pending.get()) is not None:
            path, size, chunks = job
            try:
                if self.error is None:
                    with self._open(path, size) as out:
                        for data in chunks:
                            self._store(out, data)
            except BaseException as exc:
                if self.error is None:
                    self.error = exc
            # Drain the same iterator after open/write failure, or when a
            # sibling failed. Never strand the decoder on a full stream.
            if self.error is not None:
                for _ in chunks:
                    pass

    def _put(self, queue, item):
        start = time.monotonic()
        if self.can_expand and queue is self.pending:
            # Only add writers if a full queue of independent files
            # stalls the decoder. One big file cannot benefit from this.
            from queue import Full
            try:
                queue.put(item, timeout=0.002)
            except Full:
                self.can_expand = False
                self._start_writers(_UNPACK_WRITERS)
                queue.put(item)
        else:
            queue.put(item)
        self.wait += time.monotonic() - start

    def _join(self):
        start = time.monotonic()
        for _ in self.workers:
            self.pending.put(None)
        for worker in self.workers:
            worker.join()
        self.wait += time.monotonic() - start

    def __exit__(self, kind, value, trace):
        self._finish()
        if self.workers:
            self._join()
        if kind is None:
            if self.error is not None:
                raise self.error
            if self.left or self.files != self.count or self.written != self.total:
                raise ValueError("Incomplete mod archive")

    def target(self, parts):
        parent = tuple(parts[:-1])
        if parent not in self.created:
            os.makedirs(os.path.join(self.folder, *parent), exist_ok=True)
            self.created.add(parent)
        return os.path.join(self.folder, *parts)

    def copy(self, source, parts, size):
        # Most textures, UI entries and animations can be dispatched in
        # one shot. The extra byte detects a growing FTP file.
        if self.workers and size <= MIB:
            data = source.read(size + 1)
            if len(data) != size:
                raise ValueError("Unexpected mod member size")
            self.begin(parts, size, complete=data)
        else:
            self.begin(parts, size)
            shutil.copyfileobj(source, self, _UNPACK_BLOCK)

    def begin(self, parts, size, *, direct=False, complete=None):
        if self.left:
            raise ValueError("Incomplete mod member")
        self._finish()
        if self.error is not None:
            raise self.error
        self.left = size
        self.files += 1
        self._update()
        # The decoder alone owns the directory cache, even for siblings
        # being written concurrently.
        path = self.target(parts)
        if direct:
            return path
        if complete is not None:
            self._put(self.pending, (path, size, iter((complete,))))
            self.advance(len(complete))
        elif self.workers:
            from queue import Queue
            blocks = Queue(8 if self.count == 1 else 2)
            self._put(self.pending, (path, size, iter(blocks.get, None)))
            self.blocks = blocks
        else:
            self.file = self._open(path, size)
        return self

    def _update(self):
        if self.progress and time.monotonic() >= self.next_update:
            self.next_update = time.monotonic() + 0.1
            self.progress("Unpacking mod", self.written // 1024, (self.total + 1023) // 1024)

    def write(self, data):
        n = len(data)
        if n > self.left or n > _UNPACK_BLOCK:
            raise ValueError("Unexpected mod member size")
        if self.blocks is None:
            self._store(self.file, data)
        else:
            self._put(self.blocks, data)
            if self.error is not None:
                raise self.error
        self.advance(n)
        return n

    def advance(self, n):
        self.left -= n
        self.written += n
        self._update()


def _rar_extract(native, path, output, members, planned):
    allowed = dict(planned)
    cursor = 0
    def visit(name, size):
        nonlocal cursor
        if cursor >= len(members) or members[cursor] != (cursor, name, size):
            raise ValueError("The RAR directory changed during installation.")
        parts = allowed.get(cursor)
        cursor += 1
        if parts is None:
            return None
        return output.begin(parts, size)
    native.rar_visit(path, visit)
    if cursor != len(members):
        raise ValueError("Incomplete RAR archive.")


def ftp_folder():
    """The drop folder belongs to the player. Only read from it during import."""
    path = os.path.dirname(ROOT)
    for name in ("ultimate", "mods"):
        path = os.path.join(path, name)
        os.makedirs(path, exist_ok=True)
        if not stat.S_ISDIR(entry_stat(path).st_mode):
            raise ValueError("The FTP mods path must be a real directory.")
    return path


def ftp_sources():
    folder = ftp_folder()
    sources = []
    for name in sorted(os.listdir(folder), key=str.casefold):
        if name.startswith(".") or name == "__MACOSX":
            continue
        mode = entry_stat(os.path.join(folder, name)).st_mode
        if stat.S_ISDIR(mode) or (stat.S_ISREG(mode) and name.lower().endswith(IMPORT_FORMATS)):
            sources.append(name)
    return sources


def _folder_members(path):
    # Use the same file and plugin rules as GameBanana. Do not traverse links
    # or silently skip an unreadable directory and install half of a mod.
    def walk(folder, prefix):
        if len(prefix) > 768:
            raise ValueError("FTP folder path too long.")
        for name in sorted(os.listdir(folder)):
            if name.startswith(".") or name == "__MACOSX":
                continue
            if "\\" in name:
                raise ValueError("Invalid FTP file name.")
            filename = os.path.join(folder, name)
            info = entry_stat(filename)
            if stat.S_ISDIR(info.st_mode):
                walk(filename, prefix + name + "/")
            elif stat.S_ISREG(info.st_mode):
                members.append((filename, prefix + name, info.st_size))
                if len(members) > 16000:
                    raise ValueError("Too many files in this mod.")
            else:
                raise ValueError("FTP mods cannot contain links or special files.")
    members = []
    walk(path, "")
    return members


def unpack(path, folder, confirm_costume=None, confirm_profile=None, progress=None, plugin=None,
           confirm_plugins=None, *, standalone=None):
    import zipfile
    import _opensmash_io as native
    import mod_compat
    started = time.monotonic()
    fmt = "ZIP"
    info_out = {}
    with ExitStack() as stack:
        source_info = entry_stat(path)
        if stat.S_ISDIR(source_info.st_mode):
            fmt = "folder"
            members = _folder_members(path)
        elif standalone is not None:
            # Feed a loose NRO through the same approval and guest validation
            # as a plugin inside an archive. Never treat the label as a path.
            parts = archive_path(standalone, inspect_plugins=True)
            if (parts != [standalone] or standalone.startswith(".") or
                    not standalone.lower().endswith(".nro") or not stat.S_ISREG(source_info.st_mode)):
                raise ValueError("Choose a single .nro plugin file.")
            if standalone.lower() in mod_compat.PROVIDED:
                raise ValueError("SSU already manages this support plugin. Enable the mod that needs it.")
            if not 0x80 <= source_info.st_size <= mod_compat.MAX_GUEST_IMAGE:
                raise ValueError("Invalid or oversized Switch plugin.")
            fmt = "NRO"
            members = [(path, standalone, source_info.st_size)]
        elif zipfile.is_zipfile(path):
            archive = stack.enter_context(zipfile.ZipFile(path))
            info = archive.infolist()
            if len(info) > 16000 or any(stat.S_ISLNK(m.external_attr >> 16) for m in info):
                raise ValueError("Unsupported mod archive layout")
            members = [(m, m.filename, m.file_size) for m in info if not m.is_dir()]
        else:
            with open(path, "rb") as f:
                magic = f.read(8)
            if magic.startswith((b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00")):
                fmt = "RAR"
                members = _rar_plan(native, path)
            elif magic.startswith(b"7z\xbc\xaf\x27\x1c"):
                fmt = "7z"
                archive = native.mod_7z(path)
                members = native.mod_members(archive)
            else:
                raise ValueError("Choose a ZIP, 7z, RAR or NRO file.")
        planned, names, total, plugins = [], set(), 0, []
        desktop_dirs = set()
        if len(members) > 16000:
            raise ValueError("Too many files in this mod.")
        for m, name, size in members:
            parts = archive_path(name, inspect_plugins=True, classify_desktop=True)
            norm = "/".join(parts).casefold()
            total += size
            if norm in names or size < 0 or size > 384*MIB or total > 2*1024*MIB:
                raise ValueError("Duplicate paths or mod archive exceeds the installation limit")
            names.add(norm)
            # OpenSmash excludes host libraries from the shared mod signature.
            # Validate their paths and sizes but never unpack one on PS5.
            if norm.endswith(DESKTOP_LIBRARIES):
                info_out["desktop_libraries"] = info_out.get("desktop_libraries", 0) + 1
                if len(parts) > 1:
                    desktop_dirs.add(tuple(parts[:-1]))
                continue
            # As in mods.is_plugin(), prebuilt;/nro is an archive resource.
            if norm.endswith(".nro") and "prebuilt;" not in parts[:-1]:
                plugins.append((m, parts))
            else:
                planned.append((m, parts))
        scanned = time.monotonic()
        if progress:
            native.log("Mod manifest %s: %d files, %.2f s" % (fmt, len(members), scanned - started))
        if plugin:
            if (plugin not in mod_compat.PLUGINS or len(plugins) != 1 or
                    plugins[0][1][-1] != "plugin.nro"):
                raise ValueError("Unexpected plugin layout. Check the mod version.")
            if not confirm_profile or not confirm_profile(plugin):
                return None
            planned.append(plugins[0])
            info_out["skyline"] = plugin
        elif plugins:
            profile = None
            if fmt != "folder" and confirm_profile is not None and not mod_compat.plugin_build():
                profile = mod_compat.PROFILES.get(native.file_sha256(path).hex())
            choice = None
            if confirm_plugins and mod_compat.plugin_build():
                slots, _ = mod_compat.costumes(planned)
                choice = confirm_plugins(len(plugins), slots)
                if choice != "full" and not (choice == "costume" and slots):
                    return None
            if choice == "full":
                planned.extend(plugins)
            elif profile:
                if not confirm_profile(profile):
                    return None
                info_out["profile"] = profile
            else:
                slots, planned = mod_compat.costumes(planned)
                if not slots or (choice != "costume" and confirm_costume is None):
                    raise ValueError("This pack needs Switch plugin support.")
                if choice != "costume" and not confirm_costume(slots):
                    return None
                info_out.update(costume_only=True, slots=slots)
        if not planned and info_out.get("desktop_libraries"):
            raise ValueError("Only desktop libraries found. Choose a resource or Switch plugin download.")
        sizes = {m: size for m, _, size in members}
        stage_settings = [parts[:-1] for _, parts in planned if parts[-1] == "config_stage.toml"]
        if stage_settings:
            info_out["stage_settings"] = stage_settings
        unpack_size = sum(sizes[m] for m, _ in planned)
        selected = time.monotonic()
        if progress:
            native.log("Mod selection: %.2f s. Extracting %d files, %d bytes" %
                       (selected - scanned, len(planned), unpack_size))
        # PC discovers pack roots by directory. A library can be the only
        # member of one subfolder of a mixed pack. Keep its place and label.
        if not info_out.get("costume_only"):
            for directory in sorted(desktop_dirs):
                os.makedirs(os.path.join(folder, *directory), exist_ok=True)
        with _ModOutput(folder, progress, len(planned), unpack_size, fmt != "7z") as output:
            if fmt == "RAR":
                _rar_extract(native, path, output, members, planned)
            elif fmt in ("folder", "NRO"):
                for m, parts in planned:
                    with open(m, "rb") as source:
                        output.copy(source, parts, sizes[m])
                        if source.tell() != sizes[m]:
                            raise ValueError("FTP files changed during import. Finish copying and try again.")
            elif fmt == "7z":
                # The SDK caches one solid block. Appending a selected plugin
                # out of order can otherwise decompress that block twice.
                for m, parts in sorted(planned, key=lambda entry: entry[0]):
                    target = output.begin(parts, sizes[m], direct=True)
                    native.unpack_member(archive, m, target)
                    output.advance(sizes[m])
            else:
                for m, parts in sorted(planned, key=lambda entry: entry[0].header_offset):
                    with archive.open(m) as source:
                        output.copy(source, parts, sizes[m])
        if progress:
            elapsed = time.monotonic() - selected
            native.log("Mod extraction %s: %d bytes, %.2f s, %.2f MB/s, %s, %.2f s waiting for writes" %
                       (fmt, output.written, elapsed, output.written / max(elapsed, 0.000001) / 1e6,
                        ("pipelined x%d" % len(output.workers)) if output.workers else "serial", output.wait))
        if plugin:
            source = os.path.join(folder, *plugins[0][1])
            if native.file_sha256(source).hex() != mod_compat.PLUGINS[plugin]:
                raise ValueError("Unsupported plugin version. No files were installed.")
        elif plugins and choice == "full":
            info_out["check_plugins"] = True
            # Some authors put the moveset alongside the resource folder.
            # Remember only code already approved by the full-install prompt.
            info_out["plugin_paths"] = [parts for _, parts in plugins
                                        if parts[-1].lower() not in mod_compat.PROVIDED]
        if progress:
            progress("Checking resource folders")
    return info_out


def _download_host(url):
    from urllib.parse import urlsplit
    if not isinstance(url, str) or "\\" in url or any(ord(c) < 32 for c in url):
        raise ValueError("Invalid GameBanana download address")
    u = urlsplit(url)
    if (u.scheme != "https" or not (u.hostname == "gamebanana.com" or (u.hostname or "").endswith(".gamebanana.com"))
            or "@" in u.netloc or u.port not in (None, 443)):
        raise ValueError("This file is hosted outside GameBanana")


def download_info(file):
    """Offline metadata checks shared by the installer and catalog tests."""
    url = file.get("_sDownloadUrl", "")
    size = int(file.get("_nFilesize") or 0)
    digest = str(file.get("_sMd5Checksum") or "").lower()
    if file.get("_sAvResult") not in ("clean", None, ""):
        raise ValueError("GameBanana flagged this file")
    if size <= 0 or size > 0x7fffffff or not re.fullmatch("[0-9a-f]{32}", digest):
        raise ValueError("GameBanana did not provide a verifiable download")
    _download_host(url)
    return url, size, digest


def download(file, dest, progress=None):
    from urllib.parse import urljoin
    import _opensmash_io as native
    url, size, digest = download_info(file)
    for _ in range(6):
        status, location, received, checksum = native.download(url, dest, size)
        if status in (301, 302, 303, 307, 308):
            url = urljoin(url, location)
            _download_host(url)
            continue
        if status != 200:
            raise OSError("Download returned HTTP %d" % status)
        if progress:
            progress("Verifying download")
        if received != size or checksum.hex() != digest:
            raise ValueError("Download did not match GameBanana's checksum")
        return
    raise ValueError("Too many download redirects")


def _default_folders(pack, folders):
    """Match tools/mods.py install. Keep add-ons on, overlap variants off."""
    import mods
    selected, active = [], []
    for sub in folders:
        files = {p.lower() for p, _ in mods.mod_files(os.path.join(pack, sub))}
        if files and any(len(files & other) * 2 >= len(files) for other in active):
            continue
        selected.append(sub)
        active.append(files)
    return selected


def _restore_fighter_ai(unpacked):
    """Restore the missing fighter/ only for an unambiguous fighter AI tree."""
    from paramconfig_kinds import FIGHTERS
    for root, dirs, _ in os.walk(unpacked):
        if os.path.basename(root).casefold() == "fighter":
            dirs.clear()
            continue
        if any(d.casefold() == "fighter" for d in dirs):
            continue
        for fighter in sorted(set(dirs).intersection(FIGHTERS)):
            folder = os.path.join(root, fighter)
            if not os.path.isfile(os.path.join(folder, "ai", "param", "attack_list_param.prc")):
                continue
            if os.listdir(folder) != ["ai"]:
                continue
            target = os.path.join(root, "fighter")
            os.makedirs(target, exist_ok=True)
            os.rename(folder, os.path.join(target, fighter))
            dirs.remove(fighter)


def _restore_ui_directory(unpacked):
    """Older spirit packs contain the contents of ui/ without the directory."""
    for root, dirs, _ in os.walk(unpacked):
        # Never wrap an existing UI tree or an unrelated param directory.
        if os.path.basename(root).casefold() == "ui":
            dirs.clear()
            continue
        if ("ui" in dirs or "param" not in dirs or "message" not in dirs or
                not os.path.isfile(os.path.join(root, "message", "msg_spirits.msbt")) or
                not os.path.isfile(os.path.join(root, "param", "database", "ui_spirit_db.prc"))):
            continue
        ui = os.path.join(root, "ui")
        os.mkdir(ui)
        for leaf in ("param", "param_patch", "message", "replace", "replace_patch"):
            if leaf in dirs:
                dirs.remove(leaf)
                os.rename(os.path.join(root, leaf), os.path.join(ui, leaf))


def _stage_roots(unpacked, roots, settings):
    """Stage Config only reads the top of each enabled mod directory."""
    if not settings:
        return roots
    found = dict.fromkeys(roots)
    for parts in settings:
        if any(p.casefold() in ("templates", "examples", "configs") for p in parts):
            continue
        path = os.path.join(unpacked, *parts)
        if parts and parts[-1].casefold() == "stage":
            # find_roots treats a wrapper called Stage as a resource folder.
            # Avoid an extra empty parent and leave genuine sibling data alone.
            parent = os.path.dirname(path)
            if parent in found and os.listdir(parent) == [parts[-1]]:
                del found[parent]
        found[path] = None
    # Preserve existing resource order. If settings wrap a resource root,
    # move that wrapper ahead of its children so extraction stays inside-out.
    result = {}
    for path in found:
        chain = []
        while path and path not in result:
            if path in found:
                chain.append(path)
            if path == unpacked or path == os.path.dirname(path):
                break
            path = os.path.dirname(path)
        result.update(dict.fromkeys(reversed(chain)))
    return list(result)


def _sibling_plugins(unpacked, paths, pack, final, offset, folders, leaves):
    """Keep approved code left outside resource roots selectable with the pack."""
    import mods
    remaining = [p for p in paths if os.path.isfile(os.path.join(unpacked, *p))]
    if not remaining:
        return set()
    # An alternative is a separate choice. Never default to both copies
    # of the same plugin just because the author used different wrappers.
    taken = {os.path.basename(rel).casefold() for sub in folders
             for rel in mods.plugins(os.path.join(pack, sub))}
    optional = re.compile(r"(?:^|[^a-z0-9])(?:optional|alt|alternate|alternative|wi[-_ ]?fi)(?:$|[^a-z0-9])", re.I)
    groups = {}
    for parts in sorted(remaining, key=lambda p: "/".join(p).casefold()):
        name = parts[-1].casefold()
        variant = optional.search("/".join(parts)) or name in taken
        if not variant:
            taken.add(name)
        group = tuple(parts[:-1]) if variant else None
        groups.setdefault(group, []).append(parts)
    off = set()
    extra = offset + len(folders)
    for group, entries in groups.items():
        while os.path.exists(os.path.join(final, "%03d" % extra)):
            extra += 1
        sub = "%03d" % extra
        extra += 1
        for parts in entries:
            dst = os.path.join(pack, sub, *parts)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.rename(os.path.join(unpacked, *parts), dst)
        folders.append(sub)
        leaves[sub] = "Shared plugins"
        if group is not None:
            off.add(sub)
            leaves[sub] = "Optional - " + "/".join(entries[0])[-72:]
    return off


def _pack_plugins(pack, folders, plugin, builds):
    import mod_compat
    import mods
    import _opensmash_io as native
    records = []
    for sub in folders:
        root = os.path.join(pack, sub)
        for rel in mods.plugins(root):
            if os.path.basename(rel).lower() in mod_compat.PROVIDED:
                continue
            name = plugin or mod_compat.identify_guest(os.path.join(root, rel), native, builds)
            records.append([name, sub, rel])
    if plugin and len(records) != 1:
        raise ValueError("The plugin does not belong to a mod root.")
    return records


def _support_files(progress, retry):
    import skyline_deps
    while True:
        try:
            return skyline_deps.ensure(ROOT, progress)
        except ValueError as exc:
            # Leave the verified archive and unpacked folders in this install's
            # staging directory while retrying only missing support files.
            if retry is None or not isinstance(exc.__cause__, OSError):
                raise
            if not retry(str(exc)):
                raise InterruptedError("Support download cancelled") from exc


def ftp_key(name):
    import _opensmash_io as native
    # A stable local identity, never advertised as a GameBanana checksum.
    return "0-1-" + native.sha256(os.fsencode(name)).hex()[:32]


def install(mod, file, *, confirm_costume=None, confirm_profile=None, progress=None, confirm_plugins=None,
            retry_support=None, ftp_name=None, optional=None):
    import mods
    import mod_compat
    if optional is not None:
        import mod_requirements as req
        if optional not in req.OPTIONAL or ftp_name is not None or not mod_compat.plugin_build():
            raise ValueError("Choose a supported plugin in a Skyline-capable SSU build.")
        # Synthetic IDs stay separate from FTP imports and GameBanana.
        selected = req.OPTIONAL[optional]
        key = selected.key
        mod = {"_idRow": 0, "_sName": selected.title, "_sVersion": selected.tag,
               "_aSubmitter": {"_sName": selected.repo.split("/")[0]}, "_aRootCategory": {"_sName": "Skyline"},
               "_sDescription": selected.purpose + " Enable with the mod and restart SSU."}
        file = {"_sFile": selected.filename}
        notices = ()
    elif ftp_name is not None:
        if not ftp_name or ftp_name.startswith(".") or "/" in ftp_name or "\\" in ftp_name or "\0" in ftp_name:
            raise ValueError("Select a folder or archive under ultimate/mods.")
        archive = os.path.join(ftp_folder(), ftp_name)
        mode = entry_stat(archive).st_mode
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ValueError("Invalid FTP mod source.")
        key = ftp_key(ftp_name)
    else:
        digest = str(file.get("_sMd5Checksum") or "").lower()
        if not re.fullmatch("[0-9a-f]{32}", digest):
            raise ValueError("Missing download checksum")
        key = "%d-%d-%s" % (int(mod["_idRow"]), int(file["_idRow"]), digest)
        import mod_warnings
        notices = file.get("_ssuWarnings")
        if notices is None:
            notices = mod_warnings.download(file, mod_warnings.profile(mod))
    import mod_feedback
    mod_feedback.forget_paths()
    book = state()
    if key in book.get("pending_delete", ()):
        raise ValueError("Restart SSU to finish deleting this mod before reinstalling.")
    plugin = mod_compat.PACKAGES.get(key) if mod_compat.plugin_build() else None
    existing = book["installed"].get(key)
    offer_plugins = confirm_plugins if mod_compat.plugin_build() else None
    upgrade = existing and existing.get("costume_only") and offer_plugins
    if existing and not upgrade and (not plugin or existing.get("skyline") == plugin):
        if existing.get("skyline"):
            _support_files(progress, retry_support)
        if ftp_name is None and existing.get("warnings") != list(notices):
            existing["warnings"] = list(notices)
            save(book)
        return key
    if existing and key in book["enabled"]:
        raise ValueError("Disable the older copy and restart SSU before upgrading this mod.")
    library = os.path.join(ROOT, "files")
    os.makedirs(library, exist_ok=True)
    tmp = os.path.join(ROOT, ".install-%d" % time.monotonic_ns())
    os.mkdir(tmp)
    try:
        if progress:
            import _opensmash_io as native
        if ftp_name is None:
            archive = os.path.join(tmp, "download")
            start = time.monotonic()
            if optional is not None:
                import skyline_deps
                skyline_deps.optional_plugin(optional, archive)
            else:
                download(file, archive, progress)
            if progress:
                native.log("Mod archive verified in %.2f s including redirects and transfer" % (time.monotonic() - start))
        unpacked = os.path.join(tmp, "unpacked")
        os.mkdir(unpacked)
        filename = selected.asset if optional is not None else (ftp_name or str(file.get("_sFile") or ""))
        raw_plugin = filename.lower().endswith(".nro") and stat.S_ISREG(entry_stat(archive).st_mode)
        info = unpack(archive, unpacked, confirm_costume, confirm_profile, progress, plugin, offer_plugins,
                      standalone=filename if raw_plugin else None)
        if info is None:
            if progress:
                native.log("Mod selection cancelled before extraction")
            return None
        if upgrade and info.get("costume_only"):
            return key
        check_plugins = info.pop("check_plugins", False) or bool(plugin)
        plugin_paths = info.pop("plugin_paths", ())
        _restore_ui_directory(unpacked)
        _restore_fighter_ai(unpacked)
        roots = _stage_roots(unpacked, mods.find_roots(unpacked), info.pop("stage_settings", ()))
        # A code-only pack may ship two builds of the same filename in
        # sibling option folders. Give each a switch, defaulting to one.
        variants = False
        if not roots and check_plugins and mods.plugins(unpacked):
            variants = (len(plugin_paths) > 1 and all(len(p) == 2 for p in plugin_paths)
                        and len({p[-1].casefold() for p in plugin_paths}) == 1)
            roots = ([os.path.join(unpacked, p[0]) for p in plugin_paths] if variants else [unpacked])
        if not roots:
            roots = [root for root, _, files in os.walk(unpacked) if "config_param.toml" in files]
        if not roots and any("Cargo.toml" in files and os.path.isfile(os.path.join(root, "src", "lib.rs"))
                             for root, _, files in os.walk(unpacked)):
            raise ValueError("This is plugin source code. Choose the playable download containing a compiled .nro file.")
        if not roots and any(re.fullmatch(r"0x[0-9a-f]{8}\.prc", f, re.I)
                             for _, _, files in os.walk(unpacked) for f in files):
            raise ValueError("This legacy parameter mod lacks the game folder and file path. Choose an ARCropolis version.")
        if not roots or not (check_plugins or any(any(os.path.isfile(os.path.join(r, cfg)) for cfg in CONFIG_FILES) or
                                                   any(os.path.isdir(os.path.join(r, p)) for p in mods.PLUGIN_DATA) or
                                                   mods.mod_files(r) for r in roots)):
            raise ValueError("No compatible Smash resource folders in this file")
        # Move nested packages first so a parent never contains a second copy.
        pack = os.path.join(tmp, "pack")
        os.mkdir(pack)
        folders = []
        # Avoid replacing the files of an older resource-only copy until the
        # new plugin pack and its library entry are both ready.
        final = os.path.join(library, key)
        offset = 0
        if existing:
            # An interrupted upgrade can have left unpublished subfolders.
            # Only claim fresh names, even if an old folder looks empty.
            offset = 1000
            occupied = set(os.listdir(final))
            while any("%03d" % (offset + i) in occupied for i in range(len(roots))):
                offset += len(roots)
        leaves = {}
        for i, root in reversed(list(enumerate(roots))):
            folder = "%03d" % (i + offset)
            leaves[folder] = "x" if root == unpacked else os.path.basename(root)
            os.rename(root, os.path.join(pack, folder))
            folders.append(folder)
        folders.reverse()
        off = _sibling_plugins(unpacked, plugin_paths, pack, final, offset, folders, leaves)
        if variants:
            info["plugin_variants"] = True
            info["selected_folders"] = folders[:1]
        elif len(folders) > 1:
            info["selected_folders"] = [s for s in _default_folders(pack, folders) if s not in off]
        if check_plugins:
            builds = {}
            records = _pack_plugins(pack, folders, plugin, builds)
            if records:
                info["skyline"] = records[0][0]
                info["plugin_files"] = records
                if builds:
                    info["plugin_builds"] = builds
        if raw_plugin:
            from skyline_build import RELEASES
            if len(info.get("plugin_files", ())) != 1:
                raise ValueError("Expected one standalone Switch plugin.")
            if any(info["skyline"] == "gb_" + digest for _, digest in RELEASES.values()):
                raise ValueError("SSU already manages this support plugin. Enable the mod that needs it.")
            info["standalone"] = True
        if optional is not None and [row[0] for row in info.get("plugin_files", ())] != ["gb_" + selected.digest]:
            raise ValueError(selected.title + " verification failed. No changes were made.")
        if info.get("skyline"):
            _support_files(progress, retry_support)
        if progress:
            progress("Saving to Installed")
        book["installed"][key] = {"title": mod["_sName"], "file": file["_sFile"],
                                  "folders": folders, "leaves": leaves, **info}
        if ftp_name is None:
            book["installed"][key]["warnings"] = list(notices)
            book["installed"][key]["guide"] = mod_feedback.saved_guide(mod, file)
        if ftp_name is None and str(file.get("_tsDateAdded") or "").isdecimal():
            book["installed"][key]["uploaded"] = int(file["_tsDateAdded"])
        book["installed"][key]["author"] = (mod.get("_aSubmitter") or {}).get("_sName") or ""
        book["installed"][key]["category"] = (mod.get("_aRootCategory") or {}).get("_sName") or ""
        if ftp_name is not None:
            book["installed"][key]["category"] = "FTP import"
        # Publish only after all metadata is ready. On any failed move or
        # save, return this attempt's folders to its own scratch directory.
        moved = []
        if existing:
            moves = [(os.path.join(pack, sub), os.path.join(final, sub)) for sub in folders]
        elif not os.path.isdir(final):
            moves = [(pack, final)]
        else:
            raise ValueError("Mod folder already exists without a library entry.")
        try:
            for src, dst in moves:
                os.rename(src, dst)
                moved.append((src, dst))
            save(book)
        except BaseException:
            for src, dst in reversed(moved):
                try:
                    os.rename(dst, src)
                except OSError:
                    # Keep the original failure and never remove older files.
                    pass
            raise
        return key
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _managed_key(key):
    return isinstance(key, str) and re.fullmatch(r"(?:[1-9][0-9]*-[0-9]+|0-[12])-[0-9a-f]{32}", key)


def _remove_pack(path):
    # shutil.rmtree can require lstat even when the title can read its own
    # folder. Use the console's no-follow checks on every child as well.
    for name in os.listdir(path):
        child = os.path.join(path, name)
        try:
            if stat.S_ISDIR(entry_stat(child).st_mode):
                _remove_pack(child)
            else:
                os.unlink(child)
        except FileNotFoundError:
            continue
    os.rmdir(path)


def collect_deletes(book):
    # The boot overlay can still read files until SSU exits. A failed cleanup
    # stays queued, including a crash after publishing the new library.
    pending = book.get("pending_delete", [])
    keep = []
    for key in pending:
        if not _managed_key(key) or key in book["installed"]:
            continue
        if key in _at_boot or key in _running:
            keep.append(key)
            continue
        parent = os.path.join(ROOT, "files")
        path = os.path.join(parent, key)
        try:
            if not all(stat.S_ISDIR(entry_stat(p).st_mode) for p in (ROOT, parent, path)):
                keep.append(key)
                continue
            _remove_pack(path)
        except FileNotFoundError:
            pass
        except OSError:
            keep.append(key)
    if keep != pending:
        book["pending_delete"] = keep
        save(book)
    return keep


def delete_mod(key, progress=None):
    import mod_feedback
    mod_feedback.forget_paths()
    book = state()
    if (not _managed_key(key) or key not in book["installed"] or book["installed"][key].get("hdr")
            or book.get("play_mode", "regular") != "regular"):
        raise ValueError("Select an installed mod in Regular mode.")
    del book["installed"][key]
    if "folder_order" in book:
        book["folder_order"] = [p for p in book["folder_order"] if not p.startswith(key + "/")]
    if "regular_enabled" in book:
        book["regular_enabled"] = [k for k in book["regular_enabled"] if k != key]
    book.setdefault("pending_delete", []).append(key)
    # Do not touch any files until the replacement overlay and library are durable.
    if key in book["enabled"]:
        apply_enabled(book, [k for k in book["enabled"] if k != key], progress)
    else:
        save(book)
    return key not in collect_deletes(book)


def _menu_frame(frame, length):
    """Keep the resource length exact using empty blocks inside one Zstd frame."""
    # The game streams exactly one frame. A trailing skippable frame leaves
    # unconsumed bytes and prevents completion on the console.
    gap = length - len(frame)
    if gap < 0 or gap in (1, 2, 5) or frame[:4] != b"\x28\xb5\x2f\xfd" or len(frame) < 6:
        return None
    descriptor = frame[4]
    single = bool(descriptor & 32)
    header = 5 + int(not single) + (0, 1, 2, 4)[descriptor & 3]
    header += (int(single), 2, 4, 8)[descriptor >> 6]
    rle = gap % 3
    raw = (gap - 4*rle) // 3
    return frame[:header] + bytes(3*raw) + b"\x02\0\0\0"*rle + frame[header:]


class MenuTextImage:
    """Apply read-only replacements without changing the mounted files or their offsets."""
    def __init__(self, image, patches):
        self.image, self.size = image, image.size
        self.stage_ranges = getattr(image, "stage_ranges", ())
        self.mod_read_ranges = getattr(image, "mod_read_ranges", ())
        self.patches = sorted(patches)
        self.start = self.patches[0][0]
        self.end = self.patches[-1][0] + len(self.patches[-1][1])

    def read(self, offset, size):
        data = self.image.read(offset, size)
        stop = offset + len(data)
        if offset >= self.end or stop <= self.start:
            return data
        for pos, patch in self.patches:
            lo, hi = max(offset, pos), min(stop, pos + len(patch))
            if lo < hi:
                data = data[:lo-offset] + patch[lo-pos:hi-pos] + data[hi-offset:]
        return data


def _mod_read_ranges(folder, enabled, directory, root, size):
    """Join this mount's applied entries to stored offsets, without reading their data.

    The trace refers to the enabled position and a one-based entry in the
    flattened 'added' lists. Neither a filename nor a library key reaches C.
    """
    if not enabled:
        return ()
    try:
        import mods
        with open(os.path.join(folder, "applied.json"), "rb") as f:
            raw = f.read(2 * MIB + 1)
        if len(raw) > 2 * MIB:
            return ()
        added = json.loads(raw).get("added", {})
        positions = {key: index for index, key in enumerate(enabled, 1)}
        spans, ordinal = [], 0
        categories = ("fighter/", "effect/fighter/", "camera/fighter/", "sound/", "ui/", "stage/")
        for pack, paths in added.items():
            slot = positions.get(pack.partition("/")[0])
            if not slot or not isinstance(paths, list) or ordinal + len(paths) > 16384:
                return ()
            for path in paths:
                ordinal += 1
                if not isinstance(path, str) or len(path) > 768 or path.startswith("stream:/"):
                    continue
                loc = directory.locate_hash(mods.path_hash(path))
                if not loc:
                    continue
                offset, stored = loc[:2]
                start = root + offset
                if offset < 0 or not (0 < stored <= size - start):
                    continue
                kind = next((i for i, prefix in enumerate(categories, 1) if path.startswith(prefix)), 7)
                spans.append((start, start + stored, slot, ordinal, kind))
        result = []
        for span in sorted(spans):
            if result and result[-1][1] > span[0]:
                # Shared bytes cannot reliably be credited to either mod.
                last = result[-1]
                result[-1] = (last[0], max(last[1], span[1]), 0, 0, 0)
            else:
                result.append(span)
        return tuple(result)
    except (Exception, SystemExit):
        # Diagnostics must never prevent an otherwise valid mount.
        return ()


def player_directory(image):
    """Open the mounted file table once for the menu and any motion consumer."""
    import arc
    from game_assets import resource_span

    class Menu(arc.Arc):
        first = None
        def _data(self, index):
            if self.first is None:
                self.first = index
            return super()._data(index)

    root, length = resource_span(image)

    def read(at, n):
        if at < 0 or n < 0 or at + n > length:
            raise ValueError("Read outside the mounted archive")
        return image.read(root + at, n)

    return root, length, Menu(read)


def _physical_button_labels(msg):
    """Keep the Controls diagram on physical buttons when menu A/B swap.

    Match only exact button labels, never a private-use character in a user's
    message, another language's prose, or a custom layout.
    """
    changed = 0
    for kind in ("nx", "gc"):
        for button, old, icon in (("a", "\ue0e0", "\ue0fa"), ("b", "\ue0e1", "\ue0fb")):
            label = "mnu_opt_btn_button_%s_%s" % (kind, button)
            if label in msg.labels and msg.texts[msg.labels[label]] == (old + "\0").encode("utf-16-le"):
                msg.set(label, icon)
                changed += 1
    return changed


def gamebanana_menu(image, native, root, directory):
    """Read only the player's menu strings. Keep original offsets."""
    import msbt

    if not directory.locate("ui/message/msg_menu.msbt"):
        return image
    if _mounted and _running and re.fullmatch(r"set-[0-9]+", _mounted):
        image.mod_read_ranges = _mod_read_ranges(os.path.join(ROOT, _mounted), _running,
                                                 directory, root, image.size)
    patches = {}
    for region in range(directory.regions):
        entry = directory._data(directory.first + region)
        if not entry:
            continue
        at, length, size, flags = entry
        if at in patches or not (0 < size <= 2*MIB and 0 < length <= 2*MIB):
            continue
        buf = image.read(root + at, length)
        raw = native.zstd_decompress(buf) if flags & 3 else buf
        if len(raw) != size or not raw.startswith(b"MsgStdBn"):
            continue
        msg = msbt.Msbt(raw)
        text = raw
        if _physical_button_labels(msg):
            physical = msg.to_bytes()
            if len(physical) == len(raw):
                text = physical
        for label in ("mnu_top_tip_eshop", "mnu_top_help_eshop"):
            if label not in msg.labels:
                continue
            old = msg.texts[msg.labels[label]]
            value = "GameBanana"
            if label == "mnu_top_help_eshop" and "downloadable".encode("utf-16-le") in old:
                value = "Browse and install GameBanana mods."
            new = value.encode("utf-16-le") + b"\0\0"
            if len(new) <= len(old) and text.count(old) == 1:
                text = text.replace(old, new.ljust(len(old), b"\0"), 1)
        if raw == text:
            continue
        if flags & 3:
            frame = native.zstd_compress(text, True, 15)
            frame = _menu_frame(frame, length)
            if frame is None:
                continue
        else:
            frame = text
        if len(frame) == length:
            patches[at] = frame
    native.log("GameBanana menu label prepared in %d languages" % len(patches))
    return MenuTextImage(image, [(root + at, data) for at, data in patches.items()]) if patches else image


class ModImage:
    def __init__(self, base, folder):
        import _thread
        from nca import read_layers
        import mods
        self.base = base
        self.size, self.entries = read_layers(os.path.join(folder, mods.MODDED_MAP))
        self.offsets = [e[0] for e in self.entries]
        if not self.offsets or self.offsets[0] != 0:
            raise ValueError("Invalid mod resource map")
        self.packs = None
        if any(source not in (0, 1, 0xffffffff) for _, source, _ in self.entries):
            import mod_packs
            self.packs = mod_packs.Reader(folder, self.entries, self.size)
        self.overlay = open(os.path.join(folder, "overlay.bin"), "rb")
        self.lock = _thread.allocate_lock()

    def close(self):
        self.overlay.close()
        if self.packs:
            self.packs.close()

    def read(self, at, size):
        if at < 0 or size < 0 or at + size > self.size:
            raise ValueError("Read outside the mod resource map")
        i = bisect_right(self.offsets, at) - 1
        chunks = []
        while size:
            begin, source, offset = self.entries[i]
            end = self.offsets[i+1] if i+1 < len(self.offsets) else self.size
            n = min(size, end-at)
            offset += at-begin
            if source == 0:
                data = self.base.read(offset, n)
            elif source == 1:
                with self.lock:
                    self.overlay.seek(offset)
                    data = self.overlay.read(n)
            elif source == 0xffffffff:
                data = bytes(n)
            elif self.packs:
                with self.lock:
                    data = self.packs.read(source, offset, n)
            else:
                raise ValueError("Unknown source in mod resource map")
            if len(data) != n:
                raise OSError("Incomplete mod resource")
            chunks.append(data)
            size -= n
            at += n
            i += 1
        return b"".join(chunks)


def _read_stage_ranges(folder, size, *, legacy_textures=None):
    """Optional read diagnostics from this exact generation. Avoid unbounded input."""
    try:
        with open(os.path.join(folder, "applied.json"), "rb") as f:
            raw = f.read(2 * 1024 * 1024 + 1)
        if len(raw) <= 2 * 1024 * 1024 and b'"stage_ranges"' in raw:
            summary = json.loads(raw)
            ranges = summary.get("stage_ranges")
            if legacy_textures is not None and not summary.get("stage_texture_flags"):
                import mods
                legacy_textures.update(mods.added_stage_textures(summary.get("added", {})))
            if isinstance(ranges, list) and len(ranges) <= 8192:
                # Aliases may give the same bytes different uses. Split only at
                # boundaries and mark the shared part instead of losing a label.
                events = []
                for start, end, kind in ranges:
                    if (any(type(n) is not int for n in (start, end, kind))
                            or not 0 <= start < end <= size or not 1 <= kind <= 4):
                        return ()
                    events.extend(((start, kind, 1), (end, kind, -1)))
                result, active, prev = [], [0] * 5, 0
                for point, kind, change in sorted(events):
                    if point > prev and any(active):
                        present = [i for i, count in enumerate(active) if count]
                        label = present[0] if len(present) == 1 else 5  # shared
                        if result and result[-1][1:] == (prev, label):
                            result[-1] = (result[-1][0], point, label)
                        elif len(result) < 8192:
                            result.append((prev, point, label))
                        else:
                            return ()  # Never publish an incomplete diagnostic index.
                    active[kind] += change
                    prev = point
                return tuple(result)
    except (OSError, ValueError, TypeError, RecursionError, AttributeError):
        pass
    return ()


def _repair_stage_textures(image, wanted, native):
    """Correct older selections in memory. Preserve the original overlay and all file offsets."""
    import arc
    import mods
    import struct
    root = arc.data_arc_offset(image)
    index = arc.Arc(lambda pos, n: image.read(root + pos, n))
    offsets = mods.misplaced_stage_textures(index, wanted)
    if not offsets:
        return image
    at = root + index.header[4]
    skip, rawlen, limit, _ = struct.unpack("<4I", image.read(at, 16))
    if skip != 16 or rawlen != len(index.t) or at + skip + limit > image.size:
        raise ValueError("Stage index is incomplete. Reapply the selected mods.")
    table = bytearray(index.t)
    del index
    for offset in offsets:
        struct.pack_into("<I", table, offset, mods.TEXTURE_INFO)
    # Level 1 can grow past the original table by a few bytes after the flag edits.
    for level in (3, 9):
        frame = native.zstd_compress(table, False, level)
        if len(frame) <= limit:
            break
    else:
        raise ValueError("Stage index needs more space. Reapply the selected mods.")
    if native.zstd_decompress(frame) != table:
        raise ValueError("Stage index verification failed. Reapply the selected mods.")
    record = struct.pack("<4I", skip, rawlen, len(frame), (len(frame) + 3) & ~3) + frame
    native.log("Stage texture flags corrected: %d" % len(offsets))
    return MenuTextImage(image, [(at, record)])


@contextmanager
def mount(base):
    global _mounted, _running, _at_boot, _mounted_image, _results, _load_order
    import mod_feedback
    _results, _load_order = {}, ()
    book = state()
    generation = book["generation"]
    for var in ("SSU_LOCAL_MOD_SET", "SSU_ONLINE_MOD_SET", "SSU_MATCHED_GAMEPLAY_SET", "SSU_MOD_RULES"):
        os.environ.pop(var, None)
    online = os.environ.get("OPENSMASH_SESSION_MODE") in ("online", "ready")
    if not online and os.environ.get("SSU_PLUGIN_RECOVERY") == "1":
        _results = mod_feedback.recovery(book)
        try:
            yield base
        finally:
            _results = {}
        return
    needs_plugins, stages = _check_player(book)
    if online and _net_selection != _online_selection(book):
        raise ValueError("The mod selection changed during startup. Reopen SSU.")
    if not _mounted and os.path.isdir(ROOT):
        # The old process may have closed with its generation still mounted.
        import mod_packs
        for name in os.listdir(ROOT):
            if name != generation and re.fullmatch(r"set-[0-9]+", name):
                shutil.rmtree(os.path.join(ROOT, name), ignore_errors=True)
        mod_packs.collect(ROOT, [generation])
    if not book["enabled"]:
        yield base
        return
    if not re.fullmatch(r"set-[0-9]+", generation):
        raise ValueError("Invalid mod library generation")
    linked = os.environ["SSU_SKYLINE_NAMES"].split(",") if needs_plugins and os.environ.get("SSU_SKYLINE_NAMES") else ()
    rule = _legacy_rule(book, linked)
    folder = os.path.join(ROOT, generation)
    image = ModImage(base, folder)
    legacy_textures = set()
    _mounted_image = image
    _mounted, _running = generation, tuple(book["enabled"])
    _at_boot = _running
    try:
        image.stage_ranges = _read_stage_ranges(folder, image.size, legacy_textures=legacy_textures)
        selected = image
        if legacy_textures:
            import _opensmash_io as native
            selected = _repair_stage_textures(image, legacy_textures, native)
        # Only prepare the motion directory for a linked consumer. Inactive
        # variants and older imports with only a digest cannot change priority.
        selected.needs_motion_lists = any(
            name in linked and (rel.rsplit("/", 1)[-1].lower() == "libingame_dev.nro"
                                or name == "gb_144b1437f655ca1c2e6de5d4d254a6d031eeb918c1d563460f9c8e0c071976fc")
            for key in _running for name, _, rel in plugin_files(book["installed"][key]))
        _results = mod_feedback.mounted(book, folder)
        _load_order = (generation, ordered_folders(book, _running))
        # Only the currently mounted generation supplies runtime rules.
        os.environ["SSU_ONLINE_MOD_SET" if online else "SSU_LOCAL_MOD_SET"] = generation
        if online and (needs_plugins or stages or rule):
            os.environ["SSU_MATCHED_GAMEPLAY_SET"] = generation
        if rule:
            os.environ["SSU_MOD_RULES"] = rule
        yield selected
    finally:
        os.environ.pop("SSU_MOD_RULES", None)
        os.environ.pop("SSU_MATCHED_GAMEPLAY_SET", None)
        os.environ.pop("SSU_LOCAL_MOD_SET", None)
        os.environ.pop("SSU_ONLINE_MOD_SET", None)
        _mounted, _running = "", ()
        _mounted_image = None
        _at_boot = ()
        _results, _load_order = {}, ()
        image.close()


def _texture_paths(book):
    """Only replace existing costume textures. A mixed pack stays atomic on restart."""
    import mods
    enabled = tuple(book["enabled"])
    if [k for k in enabled if k in _at_boot] != [k for k in _at_boot if k in enabled]:
        return None
    paths = set()
    for key in set(_at_boot) ^ set(enabled):
        info = book["installed"][key]
        if info.get("profile") or info.get("skyline") or not info["folders"]:
            return None
        for sub in active_folders(info):
            folder = os.path.join(ROOT, "files", key, sub)
            if any(os.path.isfile(os.path.join(folder, name)) for name in (*CONFIG_FILES, "config.json")):
                return None
            items = mods.mod_files(folder)
            if not items:
                return None
            for path, _ in items:
                if not re.fullmatch(r"fighter/[a-z0-9_]+/model/[\w/-]+/c0[0-7]/[\w.-]+\.nutexb", path):
                    return None
                paths.add(path)
                if len(paths) > 96:
                    return None
    return sorted(paths)


def _textures(base, generation, paths):
    import arc
    import struct
    image = ModImage(base, os.path.join(ROOT, generation)) if generation else base
    try:
        off = arc.data_arc_offset(image)
        directory = arc.Arc(lambda start, n: image.read(off + start, n))
        sizes = [directory.locate(path) for path in paths]
        if not all(sizes) or sum(row[2] for row in sizes) > 32*MIB:
            return None
        # A common model can own a single texture for multiple costumes.
        # Never replace such a texture live. Count only the requested paths.
        ids = {arc.hash40(path) for path in paths}
        start, stride, count = directory.tab["paths"]
        if stride != 32:
            return None
        records = memoryview(directory.t)[start:start + count*stride]
        wanted = {v >> 40 for (v,) in struct.iter_unpack("<Q24x", records) if (v & ((1 << 40)-1)) in ids}
        if len(wanted) != len(paths) or sum((v >> 40) in wanted for (v,) in struct.iter_unpack("<Q24x", records)) != len(paths):
            return None
        return [directory.get(path) for path in paths]
    finally:
        if image is not base:
            image.close()


def _try_live(book, native, progress=None):
    global _running, _results, _load_order
    if not _mounted or os.environ.get("OPENSMASH_SESSION_MODE") != "local":
        return False
    target = tuple(book["enabled"])
    if any(k not in book["installed"] or len(book["installed"][k]["folders"]) > 1
           for k in set(target) | set(_at_boot)):
        # A stable pack ID need not mean the same component folders are mounted.
        return False
    if target == _running:
        return True
    paths = _texture_paths(book)
    if paths is None:
        return False
    pairs = []
    if paths:
        from launch_setup import player_filesystem
        if progress:
            progress("Checking costume textures for live play")
        with player_filesystem(with_mods=False) as base:
            before = _textures(base, _mounted, paths)
            if not before:
                return False
            after = _textures(base, book["generation"], paths)
            if not after:
                return False
        pairs = [(old, new) for old, new in zip(before, after) if old != new]
        if not pairs:
            return False
    if native.local_skins(pairs) is not True:
        return False
    import mod_feedback
    _results = mod_feedback.mounted(book, os.path.join(ROOT, book["generation"]))
    _load_order = (book["generation"], ordered_folders(book, target))
    _running = target
    return True


def enable(key, turn_on, progress=None, folders=None):
    book = state()
    if turn_on and folders is None:
        folders = active_folders(book["installed"][key])
    return apply_changes(book, {key: folders if turn_on else None}, progress)


def preview_changes(book, changes):
    """Build one selection from all switches. None disables a pack."""
    from mod_compat import library_folders
    # Keep the original snapshot usable for retries if a build fails.
    book = dict(book, installed=book["installed"].copy())
    # Changing a switch must not change which mod wins an overlap. Freeze
    # the full order (including disabled folders) before editing membership.
    book["folder_order"] = ["/".join(pair) for pair in library_folders(book)]
    enabled = [k for k in book["enabled"] if k not in changes]
    for key, folders in changes.items():
        if folders is not None:
            entry = dict(book["installed"][key], selected_folders=folders)
            entry["selected_folders"] = active_folders(entry)
            book["installed"][key] = entry
            enabled.append(key)
    enabled = list(dict.fromkeys(k for k, _ in ordered_folders(book, enabled)))
    return book, enabled


def apply_changes(book, changes, progress=None):
    book, enabled = preview_changes(book, changes)
    return apply_enabled(book, enabled, progress)


STAGE_LAYOUT = 3
ROSTER_LAYOUT = 1
RESOURCE_LAYOUT = 3
STREAM_LAYOUT = 1
ANNOUNCER_LAYOUT = 1


def _skipped_music(generation):
    """Avoid a slow rebuild if the active pack only replaced existing music."""
    if not re.fullmatch(r"set-[0-9]{1,20}", generation):
        return True
    try:
        with open(os.path.join(ROOT, generation, "applied.json"), "rb") as f:
            report = f.read(2 * MIB + 1)
        if len(report) <= 2 * MIB:
            groups = json.loads(report)["skipped"]
            return any(p.lower().startswith("stream:/sound/bgm/") for paths in groups.values() for p in paths)
    except (OSError, AttributeError, ValueError, TypeError, KeyError):
        pass
    return True


def refresh_stage_layout(native):
    """Repack affected selections once, before plugin setup and online matching."""
    book = state()
    stages = book.get("stage_layout", 0) < STAGE_LAYOUT
    roster = book.get("roster_layout", 0) < ROSTER_LAYOUT
    resources = book.get("resource_layout", 0) < RESOURCE_LAYOUT
    streams = book.get("stream_layout", 0) < STREAM_LAYOUT
    voices = book.get("announcer_layout", 0) < ANNOUNCER_LAYOUT
    if not book["enabled"] or not (stages or roster or resources or streams or voices):
        return
    if os.environ.get("OPENSMASH_SESSION_MODE") != "local":
        return
    for key, sub in ordered_folders(book, book["enabled"]):
        if not re.fullmatch(r"[0-9]+-[0-9]+-[0-9a-f]{32}", key) or not re.fullmatch(r"[0-9]{3,}", sub):
            continue
        folder = os.path.join(ROOT, "files", key, sub)
        stage = stages and os.path.isdir(folder) and any(name.lower() == "stage" for name in os.listdir(folder))
        database = os.path.join(folder, "ui", "param", "database")
        layout = roster and os.path.isdir(database) and any(
            name.lower() in ("ui_chara_db.prc", "ui_chara_db.prcx", "ui_chara_db.prcxml")
            for name in os.listdir(database))
        upgrade = resources and (os.path.isfile(os.path.join(folder, "config.json"))
                                 or os.path.isdir(os.path.join(folder, "database"))
                                 or os.path.isdir(os.path.join(folder, "fighter"))
                                 or _slot_effects([folder]))
        music = streams and os.path.isdir(os.path.join(folder, "stream;", "sound", "bgm"))
        if music and not _skipped_music(book.get("generation", "")):
            streams = music = False
        calls = voices and any(
            os.path.isdir(loc) and any(name.lower().startswith("vc_narration_characall_")
                                       and name.lower().endswith(".idsp") for name in os.listdir(loc))
            for loc in (os.path.join(folder, "sound", "bank", "narration"),
                        os.path.join(folder, "vc_narration")))
        if stage or layout or upgrade or music or calls:
            native.progress("Updating stage files" if stage else
                            "Updating character select layout" if layout else
                            "Updating announcer calls" if calls else
                            "Updating music streams" if music else "Updating mod resource links")
            apply_enabled(book, book["enabled"], at_start=True)
            return


def apply_enabled(book, enabled, progress=None, *, at_start=False, callbacks=None):
    import mods
    import mod_packs
    from launch_setup import player_filesystem
    from nca import write_layers
    import _opensmash_io as native
    previous = book["generation"]
    mode = book.get("play_mode", "regular")
    hdr = [k for k in enabled if book["installed"][k].get("hdr")]
    if (mode in ("hdr", "combined") and (len(hdr) != 1 or hdr != enabled[:1]) or
            mode == "hdr" and len(enabled) != 1 or mode == "regular" and hdr or
            mode == "vanilla" and enabled):
        raise ValueError("Choose Regular in Play mode before changing the enabled mods.")
    from mod_compat import MAX_GUEST_MODS
    plugins = [name for name, _, _ in plugin_owners(book, enabled)]
    if len(plugins) > MAX_GUEST_MODS:
        raise ValueError("This selection exceeds the player's plugin table")
    if plugins:
        from mod_compat import plugin_build
        if not plugin_build():
            raise ValueError("This mod needs SSU with Skyline plugin support.")
    generation = ""
    packs = None
    standard = False
    if enabled:
        generation = "set-%d" % time.monotonic_ns()
        folder = os.path.join(ROOT, generation)
        os.mkdir(folder)
        try:
            tree = mods.Tree(folder)
            packs = mod_packs.Writer(ROOT, generation, [previous, _mounted])
            tree.packs = packs
            tree.mods = os.path.join(ROOT, "files")
            tree.work = tree.modules = folder
            tree.cfg = os.path.join(folder, "romfs.cfg")
            if plugins:
                from skyline_player import copy_entries
                import skyline_callbacks
                copy_entries(plugins, folder)
                skyline_callbacks.stage_roster(tree, plugins)
                if callbacks:
                    skyline_callbacks.stage(callbacks, folder)
            names = ["/".join(pair) for pair in ordered_folders(book, enabled)]
            if progress:
                progress("Checking enabled mods")
            roots = [os.path.join(tree.mods, name) for name in names]
            standard = not plugins and mode == "regular" and _slot_effects(roots)
            if standard:
                from mod_compat import plugin_build
                if not plugin_build():
                    raise ValueError("This pack needs One Slot Effects support.")
                _support_files(progress, None)
            params = 0
            if any(os.path.isfile(os.path.join(p, "config_param.toml")) for p in roots):
                import mod_params
                params = mod_params.prepare(roots, os.path.join(folder, "paramconfig.json"), native.log)
                if not params:
                    raise ValueError("This pack has no usable parameter overrides. Check launch.log.")
            if any(os.path.isfile(os.path.join(p, "ui", "param", "database", "ui_chara_db.prcxml")) for p in roots):
                mods.prcxml_redirects(tree, names, native.log)
            if progress:
                progress("Opening game resources")
            base_map = os.path.join(folder, "base.layers")
            with player_filesystem(with_mods=False) as base:
                write_layers(base_map, base.size, [(0, 0, 0)])
                previous_effects, previous_stages = mods.ONE_SLOT_PLUGIN, mods.STAGES
                try:
                    mods.ONE_SLOT_PLUGIN = (bool(plugins) or standard) and mode != "hdr"
                    mods.STAGES = True
                    summary = mods._apply(tree, base, ["layered", base_map, "@backup"], {}, names,
                                          native.log, lambda _: ModImage(base, folder), progress=progress,
                                          compact_overlay=True)
                except mods.Error as exc:
                    raise ValueError(str(exc)) from exc
                finally:
                    mods.ONE_SLOT_PLUGIN, mods.STAGES = previous_effects, previous_stages
            if not plugins and not summary["files"] and not params and not any(summary.get("merged", {}).values()):
                raise ValueError("No resources in this mod apply to this game")
            if type(summary.get("bytes")) is int:
                native.log("Mod overlay written: %d bytes" % summary["bytes"])
        except BaseException as exc:
            if packs is not None:
                packs.discard()
            if isinstance(exc, OSError):
                for filename in ("overlay.bin.tmp", "overlay.bin"):
                    try:
                        staged = os.path.getsize(os.path.join(folder, filename))
                    except OSError:
                        continue
                    native.log("Mod overlay staged before failure: %d bytes" % staged)
                    break
            shutil.rmtree(folder, ignore_errors=True)
            raise
    try:
        if progress:
            progress("Saving mod selection")
        selection = dict(enabled=enabled, generation=generation, effects_generation=generation if standard else "",
                         resource_layout=RESOURCE_LAYOUT, stream_layout=STREAM_LAYOUT,
                         announcer_layout=ANNOUNCER_LAYOUT,
                         stage_layout=STAGE_LAYOUT,
                         roster_layout=ROSTER_LAYOUT)
        save(dict(book, **selection))
    except BaseException:
        if packs is not None:
            packs.discard()
        if generation:
            shutil.rmtree(folder, ignore_errors=True)
        raise
    book.update(selection)
    if previous != _mounted and re.fullmatch(r"set-[0-9]+", previous):
        shutil.rmtree(os.path.join(ROOT, previous), ignore_errors=True)
    mod_packs.collect(ROOT, [generation, _mounted])
    if at_start:
        return False
    # Publication is optional. The durable selection has already succeeded.
    try:
        return _try_live(book, native, progress)
    except (Exception, SystemExit) as exc:
        native.log("Saved for next launch. Live texture check stopped (%s)." % type(exc).__name__)
        return False
