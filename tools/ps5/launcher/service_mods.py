"""Publish verified, reversible data.arc overlays from the player's mod library."""
from bisect import bisect_right
from contextlib import contextmanager, ExitStack
import json
import os
import re
import shutil
import stat
import time
from mod_compat import entry_stat

ROOT = "/data/opensmash/marketplace"
MIB = 1 << 20
_mounted = ""
_running = ()
_at_boot = ()
_net_selection = None


def state():
    try:
        with open(os.path.join(ROOT, "library.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"installed": {}, "enabled": [], "generation": ""}


def save(book):
    os.makedirs(ROOT, exist_ok=True)
    path = os.path.join(ROOT, "library.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(book, f)
    os.replace(path + ".tmp", path)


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
    if entry.get("file") == "fighter_sonic_c07_ultimate_shadow_c07_standalone_e630f.rar":
        return "[Sonic c07] " + entry["title"]
    if entry.get("costume_only"):
        return "[Costume only] " + entry["title"]
    return entry["title"]


def snapshot():
    book = state()
    return (patches(book), [(display_title(entry), k in book["enabled"], k in _running)
                            for k, entry in book["installed"].items()])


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


def _net_roots(book):
    """Map the applied overlay back to its original mod folders, in PC display names."""
    if not book["enabled"]:
        return []
    import mods
    generation = book["generation"]
    if not re.fullmatch(r"set-[0-9]{1,20}", generation):
        raise ValueError("Missing mod generation")
    if stage_routes(book):
        raise ValueError("Added stage slots require local play")
    with open(os.path.join(ROOT, generation, "applied.json"), encoding="utf-8") as f:
        applied = json.load(f)["mods"]
    paths, roots, taken = [], [], set()
    enabled = set(book["enabled"])
    if len(enabled) != len(book["enabled"]):
        raise ValueError("Duplicate mod entry")
    # Allocate names in installation order, including disabled copies, as mods.install does.
    labels = {}
    for key, entry in book["installed"].items():
        folders = entry["folders"]
        base = mods.safe_name(entry["title"] or entry["file"])
        for sub in folders:
            leaf = entry.get("leaves", {}).get(sub, sub)
            label = base if len(folders) == 1 else base + " - " + mods.safe_name(leaf)
            final, index = label, 2
            while final.casefold() in taken:
                final, index = f"{label} ({index})", index + 1
            taken.add(final.casefold())
            labels[key, sub] = final
    for key in book["enabled"]:
        entry = book["installed"][key]
        if entry.get("skyline"):
            raise ValueError("Local-only Skyline plugin: " + entry["title"])
        if entry.get("profile"):
            raise ValueError("PS5-only gameplay rule")
        if not re.fullmatch(r"[0-9]+-[0-9]+-[0-9a-f]{32}", key) or not entry["folders"]:
            raise ValueError("Invalid mod key or empty pack")
        for sub in entry["folders"]:
            if not re.fullmatch(r"[0-9]{3,}", sub):
                raise ValueError("Invalid mod folder")
            path = os.path.join(ROOT, "files", key, sub)
            if not all(stat.S_ISDIR(entry_stat(p).st_mode) for p in (os.path.dirname(path), path)):
                raise ValueError("Missing mod folder")
            paths.append(key + "/" + sub)
            roots.append((path, labels[key, sub]))
    if paths != applied or len(set(paths)) != len(paths) or len(paths) > 4096:
        raise ValueError("Mounted mods do not match the last apply")
    return roots


def _net_files(root):
    """Use the same directory API as the PS5 installer. Never follow links or
    silently omit a folder when computing the relay's view of the mount."""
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
                if depth >= 16:
                    raise ValueError("Online mod directory is too deep")
                pending.append((path, rel + "/", depth + 1))
            elif stat.S_ISREG(entry.st_mode) and entry.st_size >= 0:
                yield rel, entry.st_size
            else:
                raise ValueError("Unsupported online mod file: " + rel)


def prepare_online(book, native):
    """Freeze the JOIN list before sign-in. Never advertise a failed scan as stock."""
    global _net_selection
    _net_selection = None
    try:
        roots = _net_roots(book)
        if native.online_mods(roots, patches(book), _net_files) is not True:
            raise ValueError("Cannot verify the online mod list")
        _net_selection = (book["generation"], tuple(book["enabled"]), roots, patches(book))
        return True
    except (KeyError, OSError, TypeError, ValueError, RuntimeError, MemoryError, OverflowError) as exc:
        native.log("Keeping this session local. Mod matching failed (%s)." % exc)
        return False


def archive_path(name, *, inspect_plugins=False):
    name = name.replace("\\", "/")
    parts = name.rstrip("/").split("/")
    if len(name) > 768 or any(c in name for c in "\0\r\n:") or any(s in ("", ".", "..") or len(s.encode()) > 255 for s in parts):
        raise ValueError("Invalid mod archive path")
    if parts[-1].lower().endswith((".nso", ".prx", ".elf", ".exe", ".dll", ".so", ".dylib")):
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


def _rar_extract(native, path, folder, members, planned, progress):
    allowed = dict(planned)
    cursor = done = 0
    dest = None
    def visit(name, size):
        nonlocal cursor, done, dest
        if dest is not None:
            dest.close()
            dest = None
        if cursor >= len(members) or members[cursor] != (cursor, name, size):
            raise ValueError("The RAR directory changed during installation.")
        parts = allowed.get(cursor)
        cursor += 1
        if parts is None:
            return None
        if progress and done % max(1, len(planned)//100) == 0:
            progress("Unpacking mod", done, len(planned))
        done += 1
        target = os.path.join(folder, *parts)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        dest = open(target, "xb")
        return dest
    try:
        native.rar_visit(path, visit)
        if cursor != len(members) or done != len(planned):
            raise ValueError("Incomplete RAR archive.")
    finally:
        if dest is not None:
            dest.close()


def unpack(path, folder, confirm_costume=None, confirm_profile=None, progress=None, plugin=None):
    import zipfile
    import _opensmash_io as native
    import mod_compat
    rar = False
    info_out = {}
    with ExitStack() as stack:
        if zipfile.is_zipfile(path):
            archive = stack.enter_context(zipfile.ZipFile(path))
            info = archive.infolist()
            if len(info) > 16000 or any(stat.S_ISLNK(m.external_attr >> 16) for m in info):
                raise ValueError("Unsupported mod archive layout")
            members = [(m, m.filename, m.file_size) for m in info if not m.is_dir()]
            def extract(m, target):
                with archive.open(m) as source, open(target, "xb") as dest:
                    shutil.copyfileobj(source, dest, 256 * 1024)
        else:
            with open(path, "rb") as f:
                magic = f.read(8)
            rar = magic.startswith((b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00"))
            if rar:
                members = _rar_plan(native, path)
            elif magic.startswith(b"7z\xbc\xaf\x27\x1c"):
                archive = native.mod_7z(path)
                members = native.mod_members(archive)
                def extract(m, target):
                    native.unpack_member(archive, m, target)
            else:
                raise ValueError("Choose a ZIP, 7z or RAR file.")
        planned, names, total, plugins = [], set(), 0, []
        if len(members) > 16000:
            raise ValueError("Too many files in this mod.")
        for m, name, size in members:
            parts = archive_path(name, inspect_plugins=True)
            norm = "/".join(parts).casefold()
            total += size
            if norm in names or size < 0 or size > 384*MIB or total > 2*1024*MIB:
                raise ValueError("Duplicate paths or mod archive exceeds the installation limit")
            names.add(norm)
            if norm.endswith(".nro"):
                plugins.append((m, parts))
            else:
                planned.append((m, parts))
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
            if confirm_profile is not None and not mod_compat.plugin_build():
                profile = mod_compat.PROFILES.get(native.file_sha256(path).hex())
            if profile:
                if not confirm_profile(profile):
                    return None
                info_out["profile"] = profile
            else:
                slots, planned = mod_compat.costumes(planned)
                if not slots or confirm_costume is None:
                    raise ValueError("This fighter or moveset needs a Switch plugin SSU cannot run yet.")
                if not confirm_costume(slots):
                    return None
                info_out = {"costume_only": True, "slots": slots}
        if rar:
            _rar_extract(native, path, folder, members, planned, progress)
        else:
            step = max(1, len(planned)//100)
            for index, (m, parts) in enumerate(planned):
                if progress and index % step == 0:
                    progress("Unpacking mod", index, len(planned))
                target = os.path.join(folder, *parts)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                extract(m, target)
        if plugin:
            source = os.path.join(folder, *plugins[0][1])
            if native.file_sha256(source).hex() != mod_compat.PLUGINS[plugin]:
                raise ValueError("Unsupported plugin version. No files were installed.")
        if progress:
            progress("Checking resource folders")
    return info_out


def download(file, dest, progress=None):
    from urllib.parse import urlsplit, urljoin
    import _opensmash_io as native
    url = file.get("_sDownloadUrl", "")
    size = int(file.get("_nFilesize") or 0)
    digest = str(file.get("_sMd5Checksum") or "").lower()
    if file.get("_sAvResult") not in ("clean", None, ""):
        raise ValueError("GameBanana flagged this file")
    if size <= 0 or size > 1024*MIB or not re.fullmatch("[0-9a-f]{32}", digest):
        raise ValueError("GameBanana did not provide a verifiable download")
    for _ in range(6):
        u = urlsplit(url)
        if u.scheme != "https" or not (u.hostname == "gamebanana.com" or (u.hostname or "").endswith(".gamebanana.com")) or u.username or u.password or u.port not in (None, 443):
            raise ValueError("This file is hosted outside GameBanana")
        status, location, received, checksum = native.download(url, dest, size)
        if status in (301, 302, 303, 307, 308):
            url = urljoin(url, location)
            continue
        if status != 200:
            raise OSError("Download returned HTTP %d" % status)
        if progress:
            progress("Verifying download")
        if received != size or checksum.hex() != digest:
            raise ValueError("Download did not match GameBanana's checksum")
        return
    raise ValueError("Too many download redirects")


def install(mod, file, *, confirm_costume=None, confirm_profile=None, progress=None):
    import mods
    import mod_compat
    digest = str(file.get("_sMd5Checksum") or "").lower()
    if not re.fullmatch("[0-9a-f]{32}", digest):
        raise ValueError("Missing download checksum")
    key = "%d-%d-%s" % (int(mod["_idRow"]), int(file["_idRow"]), digest)
    book = state()
    plugin = mod_compat.PACKAGES.get(key) if mod_compat.plugin_build() else None
    existing = book["installed"].get(key)
    if existing and (not plugin or existing.get("skyline") == plugin):
        if plugin:
            import skyline_deps
            skyline_deps.ensure(ROOT, progress)
        return key
    if existing and key in book["enabled"]:
        raise ValueError("Disable the older copy and restart SSU before upgrading this mod.")
    library = os.path.join(ROOT, "files")
    os.makedirs(library, exist_ok=True)
    tmp = os.path.join(ROOT, ".install-%d" % time.monotonic_ns())
    os.mkdir(tmp)
    try:
        archive = os.path.join(tmp, "download")
        download(file, archive, progress)
        unpacked = os.path.join(tmp, "unpacked")
        os.mkdir(unpacked)
        info = unpack(archive, unpacked, confirm_costume, confirm_profile, progress, plugin)
        if info is None:
            return None
        roots = set(mods.find_roots(unpacked))
        for root, dirs, files in os.walk(unpacked):
            dirs[:] = [d for d in dirs if d.lower() not in mods.ROOTS and not d.startswith(".")]
            if "config_param.toml" in files:
                roots.add(root)
        roots = sorted(roots)
        if not any(os.path.isfile(os.path.join(r, "config_param.toml")) or mods.mod_files(r) for r in roots):
            raise ValueError("No compatible Smash resource folders in this file")
        # Move nested packages first so a parent never contains a second copy.
        pack = os.path.join(tmp, "pack")
        os.mkdir(pack)
        folders = []
        # Avoid replacing the files of an older resource-only copy until the
        # new plugin pack and its library entry are both ready.
        offset = 1000 if existing else 0
        leaves = {}
        for i, root in reversed(list(enumerate(roots))):
            folder = "%03d" % (i + offset)
            leaves[folder] = "x" if root == unpacked else os.path.basename(root)
            os.rename(root, os.path.join(pack, folder))
            folders.append(folder)
        if plugin:
            found = [f for f in folders if os.path.isfile(os.path.join(pack, f, "plugin.nro"))]
            if len(found) != 1:
                raise ValueError("The plugin does not belong to a mod root.")
            info["plugin_folder"] = found[0]
            import skyline_deps
            skyline_deps.ensure(ROOT, progress)
        if progress:
            progress("Saving to Installed")
        final = os.path.join(library, key)
        if existing:
            for sub in folders:
                os.rename(os.path.join(pack, sub), os.path.join(final, sub))
        elif not os.path.isdir(final):
            os.rename(pack, final)
        else:
            raise ValueError("Mod folder already exists without a library entry.")
        book["installed"][key] = {"title": mod["_sName"], "file": file["_sFile"],
                                  "folders": sorted(folders), "leaves": leaves, **info}
        book["installed"][key]["author"] = (mod.get("_aSubmitter") or {}).get("_sName") or ""
        book["installed"][key]["category"] = (mod.get("_aRootCategory") or {}).get("_sName") or ""
        save(book)
        return key
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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
    """Apply small read-only menu text replacements to the selected filesystem."""
    def __init__(self, image, patches):
        self.image, self.size = image, image.size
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


def gamebanana_menu(image, native):
    """Read only the player's table and two menu strings. Keep original offsets."""
    import arc
    import msbt

    class Menu(arc.Arc):
        first = None
        def _data(self, index):
            if self.first is None:
                self.first = index
            return super()._data(index)

    root = arc.data_arc_offset(image)
    directory = Menu(lambda at, n: image.read(root + at, n))
    if not directory.locate("ui/message/msg_menu.msbt"):
        return image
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
        self.overlay = open(os.path.join(folder, "overlay.bin"), "rb")
        self.lock = _thread.allocate_lock()

    def close(self):
        self.overlay.close()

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
            else:
                raise ValueError("Unknown source in mod resource map")
            if len(data) != n:
                raise OSError("Incomplete mod resource")
            chunks.append(data)
            size -= n
            at += n
            i += 1
        return b"".join(chunks)


@contextmanager
def mount(base):
    global _mounted, _running, _at_boot
    book = state()
    generation = book["generation"]
    for var in ("SSU_LOCAL_MOD_SET", "SSU_ONLINE_MOD_SET", "SSU_MOD_RULES"):
        os.environ.pop(var, None)
    online = os.environ.get("OPENSMASH_SESSION_MODE") in ("online", "ready")
    if not online and os.environ.get("SSU_PLUGIN_RECOVERY") == "1":
        yield base
        return
    plugin_set = os.environ.get("SSU_SKYLINE_GENERATION")
    needs_plugins = any(book["installed"][k].get("skyline") for k in book["enabled"])
    stages = stage_routes(book)
    if (stages or os.environ.get("SSU_STAGE_GENERATION")) and (
            online or not stages or os.environ.get("SSU_STAGE_GENERATION") != generation or
            (os.environ.get("SSU_STAGE_ONLY") == "1") != (not needs_plugins)):
        raise ValueError("Stage selection changed. Restart SSU to load the right stage files.")
    if (needs_plugins or stages or plugin_set) and (online or not (needs_plugins or stages) or plugin_set != generation):
        raise ValueError("Plugin selection changed. Restart SSU to load the correct player.")
    if online and _net_selection != (generation, tuple(book["enabled"]), _net_roots(book), patches(book)):
        raise ValueError("The mod selection changed during startup. Reopen SSU.")
    if not _mounted and os.path.isdir(ROOT):
        # The old process may have closed with its generation still mounted.
        for name in os.listdir(ROOT):
            if name != generation and re.fullmatch(r"set-[0-9]+", name):
                shutil.rmtree(os.path.join(ROOT, name), ignore_errors=True)
    if not book["enabled"]:
        yield base
        return
    if not re.fullmatch(r"set-[0-9]+", generation):
        raise ValueError("Invalid mod library generation")
    rules = {book["installed"][key].get("profile", "") for key in book["enabled"]}
    image = ModImage(base, os.path.join(ROOT, generation))
    _mounted, _running = generation, tuple(book["enabled"])
    _at_boot = _running
    try:
        # Only the currently mounted generation supplies runtime rules.
        os.environ["SSU_ONLINE_MOD_SET" if online else "SSU_LOCAL_MOD_SET"] = generation
        from mod_compat import plugin_build
        if not online and "ice_ball_c01" in rules and not plugin_build():
            os.environ["SSU_MOD_RULES"] = "ice_ball_c01"
        yield image
    finally:
        os.environ.pop("SSU_MOD_RULES", None)
        os.environ.pop("SSU_LOCAL_MOD_SET", None)
        os.environ.pop("SSU_ONLINE_MOD_SET", None)
        _mounted, _running = "", ()
        _at_boot = ()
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
        for sub in info["folders"]:
            folder = os.path.join(ROOT, "files", key, sub)
            if any(os.path.isfile(os.path.join(folder, name)) for name in ("config_param.toml", "config.json")):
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
    global _running
    if not _mounted or os.environ.get("OPENSMASH_SESSION_MODE") != "local":
        return False
    target = tuple(book["enabled"])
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
    _running = target
    return True


def enable(key, turn_on, progress=None):
    book = state()
    enabled = [k for k in book["enabled"] if k != key]
    if turn_on:
        enabled.append(key)
    return apply_enabled(book, enabled, progress)


def apply_enabled(book, enabled, progress=None, *, at_start=False):
    import mods
    from launch_setup import player_filesystem
    from nca import write_layers
    import _opensmash_io as native
    previous = book["generation"]
    plugins = [book["installed"][k]["skyline"] for k in enabled if book["installed"][k].get("skyline")]
    if plugins and any(book["installed"][k].get("profile") for k in enabled):
        raise ValueError("Disable the old local rule before enabling an original plugin.")
    if plugins:
        from mod_compat import plugin_build
        if not plugin_build():
            raise ValueError("This mod needs SSU with Skyline plugin support.")
    generation = ""
    if enabled:
        generation = "set-%d" % time.monotonic_ns()
        folder = os.path.join(ROOT, generation)
        os.mkdir(folder)
        try:
            tree = mods.Tree(folder)
            tree.mods = os.path.join(ROOT, "files")
            tree.work = tree.modules = folder
            tree.cfg = os.path.join(folder, "romfs.cfg")
            if plugins:
                from skyline_player import copy_entries
                copy_entries(plugins, folder)
            names = [k + "/" + sub for k in enabled for sub in book["installed"][k]["folders"]]
            if progress:
                progress("Checking enabled mods")
            roots = [os.path.join(tree.mods, name) for name in names]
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
                    mods.ONE_SLOT_PLUGIN = bool(plugins)
                    mods.STAGES = True
                    summary = mods._apply(tree, base, ["layered", base_map, "@backup"], {}, names,
                                          native.log, lambda _: ModImage(base, folder), progress=progress)
                finally:
                    mods.ONE_SLOT_PLUGIN, mods.STAGES = previous_effects, previous_stages
            if not summary["files"] and not params and not any(summary.get("merged", {}).values()):
                raise ValueError("No resources in this mod apply to this game")
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    if progress:
        progress("Saving mod selection")
    book.update(enabled=enabled, generation=generation)
    try:
        save(book)
    except BaseException:
        if generation:
            shutil.rmtree(folder, ignore_errors=True)
        raise
    if previous != _mounted and re.fullmatch(r"set-[0-9]+", previous):
        shutil.rmtree(os.path.join(ROOT, previous), ignore_errors=True)
    if at_start:
        return False
    # Publication is optional. The durable selection has already succeeded.
    try:
        return _try_live(book, native, progress)
    except (Exception, SystemExit) as exc:
        native.log("Saved for next launch. Live texture check stopped (%s)." % type(exc).__name__)
        return False
