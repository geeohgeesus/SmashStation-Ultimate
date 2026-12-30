#!/usr/bin/env python3
"""Mods: ARCropolis-style file mods (GameBanana's kind) installed, turned on and off, and applied.

Usage:
  mods.py list                          the installed mods, as JSON
  mods.py install <archive> [--name N] [--gamebanana ID] [--title T] [--image URL]
  mods.py gamebanana <mod id> [--file FILE_ID]   download a mod's file from GameBanana and install it
  mods.py enable|disable|remove <name>
  mods.py order <name>...               the mods' order: a later one wins where two change a file
  mods.py apply                         make the game read the turned-on mods (none: the game as it is)
  mods.py vanilla                       the game as it is, without taking the mods off the list
  mods.py conflicts                     files two or more turned-on mods both change (the later one in the order wins)
  mods.py export-list <file.json>       a light list of the mods (names, order, on/off, GameBanana sources) to share
  mods.py import-list <file.json>       install what a shared list has and this folder doesn't (from GameBanana), set its order
  mods.py updates                       the GameBanana mods that have a newer file than the one installed
  (every command takes --tree <dir>: the port's folder, the default)

A mod is a folder in <tree>/mods: files at the paths the game's data.arc has them at -
fighter/mario/model/body/c00/def_mario_001_col.nutexb, ui/replace/..., sound/..., and
"stream;/..." for stream: files (music) - as ARCropolis reads them on a Switch. Its state is in
<tree>/mods/mods.json.

How it is applied, with no change to the game or the runtime. The runtime reads the game's RomFS
through a layer map (romfs.cfg, runtime/hle_fs.c): byte ranges of the image from source files.
data.arc is the image's last file; the RomFS's own tables follow it. `apply` writes
<tree>/dump/mods/overlay.bin and a second layer map in which
  - data.arc grows past its old end, and its header points at a new copy of its file table there;
  - the game reads a folder's files as one chunk (folder offsets: offset, sizes), read as a
    stream: each file (a data entry an info-to-data entry of the folder names) where the one
    before it ends, 16-aligned. So each folder a mod changes is laid out again after data.arc's
    old end, its files in their order: the unchanged ones as they were - read from the game's own
    files through the layer map, not copied (the overlay has a hole there) - and a changed one's
    new bytes in its place, the files after it moved along, files a mod adds at the end; the
    folder's data entries and its folder entry point at the new place;
  - a file the game doesn't have (a custom model's own textures, say) is added to the directory
    whose files are in its folder (fighter/mario/model/body/c00/x.nutexb: fighter/mario/c00): new
    entries at the end of the file table's tables (Table: the counts the game reads grow, no entry
    it has moves), the directory's run of files copied to the end with the new ones after it;
  - a new costume slot (c08 and up) is made from the mod's config.json, as ARCropolis does: its
    directories (new-dir-infos, new-dir-infos-base), paths that are the game's files
    (share-to-vanilla, share-to-added), the directories' files (new-dir-files) - the mod's own in
    a folder of the new directory's, the rest copies of the files they share, as the game's own
    extra costumes are; its character select entry comes from the mod's ui_chara_db.prcxml;
  - every new path is added to data.arc's search section too (Search: the game lists a folder's
    files with it - a costume's model, fighter/mario/model/body/c08/ - and finds none otherwise);
  - ARCropolis' patch files are merged into the file they patch, each turned-on mod's in order:
    .xmsbt into an .msbt (text: msbt.py), .prcx and .prcxml into a .prc (params: prc.py) - into a
    mod's whole file if one has it, else the game's (a regional file: each region's own);
  - a stream: file (music) is stored whole, its stream data entries pointed at it;
  - the RomFS's tables come after data.arc's new end, with its new size;
and romfs.cfg is switched to it (the game as it is: romfs_vanilla.cfg, kept).
  - a mod's file at a path other paths share the file of (a costume's model the fighter's other
    costumes read too) is made that path's own, as ARCropolis unshares it: the other paths keep
    the game's file (config.json's unshare-blacklist keeps a path shared);
  - a new costume slot is completed as the game's own are, whatever its config.json leaves out:
    the fighter's other slot directories (camera, result, kirbycopy, movie), a linked fighter's
    (Pyra's slot makes Mythra's and both's, fighter/element), and the like slot's files it
    doesn't list, shared to the game's (a path with no name known made from the like one's hash);
  - a new fighter of OpenSmash's own (config.json's "new-fighters": {name: donor}, which
    tools/fighter_mod.py writes; not ARCropolis'): the donor's directories copied under the new
    name, the mod's files in the donor's place (Table.clone_fighter);
Limits, as against ARCropolis on a Switch: a file in a folder the game doesn't have, with no
config.json telling of its directory, is skipped and listed.
"""
import argparse
import filecmp
import json
import os
import re
import shutil
import stat
import struct
import sys
import time
import zlib
import xml.etree.ElementTree as ET
import zipfile

try:
    import _opensmash_io as console
except ImportError:
    console = None
    import hashlib
    import ssl
    import subprocess
    import tempfile
    import urllib.request
HERE = os.path.dirname(os.path.abspath(globals().get("__file__", "/app0/tools/mods.py")))
if console is None:
    sys.path.insert(0, HERE)
import arc as _arc  # noqa: E402
# The PS5 port's Arc inherits the table layout (including extra_at) from
# ArcIndex. Host tests should exercise that same reader without the PC app.
if console is not None or (hasattr(_arc, "unzstd") and (hasattr(_arc, "ArcIndex") or "extra_at" in open(_arc.__file__, encoding="utf-8").read())):
    from arc import Arc, LOW40, hash40, romfs_entries, unzstd  # noqa: E402
else:   # (an arc.py from before the mods' fix - the file table's extra entries counted wrong: the
    # mod manager's own copy, which an installed mod manager brings without changing the build's)
    from modmanager.arc_mods import Arc, LOW40, hash40, romfs_entries, unzstd  # noqa: E402
from nca import RomfsImage, read_layers, write_layers  # noqa: E402
import msbt  # noqa: E402
import prc  # noqa: E402
import csk  # noqa: E402
import stage_mods  # noqa: E402   (added stages: database/*.json)

try:
    from compression.zstd import CompressionParameter, compress as zstd_compress   # Python 3.14

    def game_compress(data):
        """zstd as the game's own files are: a 2 MB window, no content size, no checksum. The
        game's decompressor overruns its buffers on other frames (a single-segment one, whose
        window is the whole file: a crash in a copy, loading a big modded texture)."""
        return zstd_compress(data, options={CompressionParameter.window_log: 21, CompressionParameter.content_size_flag: 0,
                                            CompressionParameter.checksum_flag: 0})
except ImportError:                                           # 3.10 to 3.13
    if console is not None:
        zstd_compress = console.zstd_compress
        def game_compress(data):
            return console.zstd_compress(data, True)
    else:
        import zstandard
        def zstd_compress(data):
            return zstandard.ZstdCompressor().compress(data)

        def game_compress(data):
            params = zstandard.ZstdCompressionParameters.from_level(3, window_log=21, write_content_size=False, write_checksum=False)
            return zstandard.ZstdCompressor(compression_params=params).compress(data)

def stage_compress(raw):
    """Match the fixed 2 MiB window in stage resource frames, even for small inputs."""
    frame = game_compress(raw)
    # One-shot zstd can shrink its window to the input. The zero descriptor
    # is a multi-segment frame with no dictionary, size or checksum. Widening
    # only that frame's window leaves its block stream and length unchanged.
    if len(frame) > 5 and frame[:5] == b"\x28\xb5\x2f\xfd\x00" and frame[5] < 0x58:
        return frame[:5] + b"\x58" + frame[6:]
    return frame


LAYER_ZERO = 0xFFFFFFFF
MODDED_MAP = "romfs_mods.layers"
# A mod's own folder holds these at its top (the game's data.arc's top folders, and ARCropolis'
# names for the stream: and prebuilt: ones)
TOP = {"fighter", "ui", "sound", "stream;", "prebuilt;", "effect", "stage", "camera", "item", "param", "assist",
       "boss", "enemy", "finding", "pokemon", "spirits", "standard", "common", "menu", "render", "shader", "snapshot",
       "fighter_pass", "miihat", "replay", "sp_enemy"}
# ...and these, which aren't data.arc's: a mod made only of them is a mod too (plugins read them from
# mods:/ - the CSK Collection's options, mods:/flags/<option>.flag and reslot.toml)
PLUGIN_DATA = {"flags"}
ROOTS = TOP | PLUGIN_DATA
# ARCropolis' patch files: merged into the game's file of the same name (or a mod's whole one) when
# mods are applied - .xmsbt into an .msbt (text), .prcx and .prcxml into a .prc (params), and the stage
# files' .stdatx / .stdatxml and .stprmx / .stprmxml (param files too, as ARCropolis' prc.rs takes them)
PATCHES = {".xmsbt": ".msbt", ".prcx": ".prc", ".prcxml": ".prc",
           ".stdatx": ".stdat", ".stdatxml": ".stdat", ".stprmx": ".stprm", ".stprmxml": ".stprm"}
# ARCropolis' regions, in the order of a regional file's data entries (the game reads to_data + 1 + its
# region). A file or a patch named <name>+<region>.<ext> (msg_name+us_en.xmsbt) is that region's only
# (ARCropolis' strip_regional): for a regional file its region's data entry, for any other file only
# when the game's region is that one - always us_en here (runtime/hle_env.c: nn::oe::GetDesiredLanguage)
REGIONS = ("jp_ja", "us_en", "us_fr", "us_es", "eu_en", "eu_fr", "eu_es", "eu_de", "eu_nl", "eu_it", "eu_ru", "kr_ko",
           "zh_cn", "zh_tw")
GAME_REGION = "us_en"
REGION_SUFFIX = re.compile(r"\+([a-z]{2}_[a-z]{2})(?=\.[^./]*$)", re.I)


def strip_region(path):
    """(path without its +<region>, the region or None)."""
    m = REGION_SUFFIX.search(path)
    if not m or m.group(1).lower() not in REGIONS:
        return path, None
    return path[:m.start()] + path[m.end():], m.group(1).lower()
SKIP_FILES = {"info.toml", "config.json", "preview.webp", "preview.png", "preview.jpg", "readme.txt", "readme.md",
              "desktop.ini", "thumbs.db"}
GAMEBANANA = "https://gamebanana.com/apiv11"


class Error(Exception):
    """Something the person can act on; the message says what."""


# ---- where things are ----------------------------------------------------------------------
class Tree:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.mods = os.path.join(self.root, "mods")
        self.state_path = os.path.join(self.mods, "mods.json")
        self.modules = os.path.join(self.root, "dump", "modules")
        self.cfg = os.path.join(self.modules, "romfs.cfg")
        self.vanilla_cfg = os.path.join(self.modules, "romfs_vanilla.cfg")
        self.work = os.path.join(self.root, "dump", "mods")

    def load(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        state.setdefault("order", [])
        state.setdefault("mods", {})
        present = [n for n in sorted(os.listdir(self.mods)) if os.path.isdir(os.path.join(self.mods, n)) and not n.startswith(".")
                   and not n.endswith(".hdr-old")   # (tools/hdr.py's copy from before while it swaps HDR's folders)
                   ] if os.path.isdir(self.mods) else []   # (.packs: the saved modpacks)
        state["order"] = [n for n in state["order"] if n in present] + [n for n in present if n not in state["order"]]
        for n in present:
            # A folder that was only just dropped in is not on until it's enabled. Vegito was
            # picked up mid-install because a missing entry used to default to on.
            state["mods"].setdefault(n, {"enabled": False})
        state["mods"] = {n: m for n, m in state["mods"].items() if n in present}
        only = state.get("hdr_only")
        if isinstance(only, dict) and not only.get("workspace"):   # (HDR only as it was before ARCropolis' workspaces: its
            # mods the only ones on, whatever turned another on; now the switches stay and ARCropolis picks: arc_workspace.py)
            allowed = set(only.get("mods") or ())
            for n, m in state["mods"].items():
                if n not in allowed:
                    m["enabled"] = False
        # HDR's folders are Play mods only when HDR itself was turned on with the user's mods (hdr.py on: "hdr_in_play").
        # Turned on any other way - a launcher's resync or a stray switch - they were in every Play game, and their files
        # went into the select screen and dump/skyline/hidden.txt (HDR's own select screen hidden in HDR mode too): off.
        if not state.get("hdr_in_play") and os.path.isfile(os.path.join(self.root, "dump", "hdr", "installed.json")):
            stray = [n for n in HDR_FOLDERS if state["mods"].get(n, {}).get("enabled")]
            for n in stray:
                state["mods"][n]["enabled"] = False
            if stray:
                try:
                    self.save(state)
                except OSError:
                    pass
        return state

    def save(self, state):
        os.makedirs(self.mods, exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1)
        os.replace(tmp, self.state_path)

    def applied(self):
        """The mods the game reads now (romfs.cfg's), or None for the game as it is."""
        try:
            with open(os.path.join(self.work, "applied.json"), encoding="utf-8") as f:
                applied = json.load(f)
        except (OSError, ValueError):
            return None
        return applied if self.is_modded() else None

    def is_modded(self):
        """Whether the game runs with mods: romfs.cfg reads them, or (the real ARCropolis, which loads
        them as the game runs from the list in dump/skyline/mods.txt) the last apply turned some on."""
        try:
            with open(self.cfg, encoding="utf-8") as f:
                if MODDED_MAP in f.read():
                    return True
        except OSError:
            return False
        try:
            with open(os.path.join(self.work, "applied.json"), encoding="utf-8") as f:
                applied = json.load(f)
        except (OSError, ValueError):
            return False
        return bool(applied.get("arcropolis") and applied.get("mods"))


def remove_folder(folder):
    """Take a mod out of mods/. A symbolic link or a junction is the link only; the folder
    it points at stays where it is."""
    try:
        st = os.lstat(folder)
    except OSError:
        return
    reparse = getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    tag = getattr(st, "st_reparse_tag", 0)
    link = stat.S_ISLNK(st.st_mode) or (
        reparse and tag in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT))
    if link:
        os.rmdir(folder)
        return
    shutil.rmtree(folder)


# ---- a mod's files ---------------------------------------------------------------------------
def arc_path(rel):
    """A file's path in data.arc from its path in a mod's folder."""
    rel = rel.replace(os.sep, "/")
    if rel.startswith("stream;/"):
        return "stream:/" + rel[len("stream;/"):]
    if rel.startswith("prebuilt;/"):
        return "prebuilt:/" + rel[len("prebuilt;/"):]
    return rel


def _support_file(path):
    """Bundled plugin settings, author backups and console setup files have no data.arc target."""
    if path.startswith("configs/") and path.endswith(".toml"):
        return True
    if path.startswith("fighter/") and "_old/" in path:
        return bool(re.match(r"fighter/[^/]+/motion/body/c[0-9]{2}_old/", path))
    if path.startswith("atmosphere/contents/"):
        parts = path.split("/", 3)
        if len(parts) == 4 and parts[2].lower() == "01006a800016e000":
            return (parts[3].startswith(("exefs/", "manual_html/"))
                    or parts[3] in ("romfs/arcropolis.toml", "romfs_metadata.bin"))
    return False


def mod_files(folder):
    """(arc path, file) of every file a mod's folder holds (not its code plugins: plugins())."""
    out = []
    for dp, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for n in sorted(files):
            if n.startswith(".") or n.lower() in SKIP_FILES:
                continue
            full = os.path.join(dp, n)
            path = arc_path(os.path.relpath(full, folder))
            if (is_plugin(path) or path.split("/", 1)[0].lower() in PLUGIN_DATA
                    or "/" not in path or _support_file(path)):
                continue   # (and a file at the mod's top - victory.toml, config_param.toml: its plugins' settings, not data.arc's)
            out.append((path, full))
    return out


def is_plugin(path):
    """A Skyline code plugin (plugin.nro, a moveset's or a new character's code): Switch code that
    tools/skyline.py recompiles into the game - not a file of data.arc's (those .nro are under prebuilt:/nro/)."""
    return path.lower().endswith(".nro") and not path.startswith("prebuilt:")


def plugins(folder):
    """The code plugins a mod's folder holds (paths in it)."""
    out = []
    for dp, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for n in files:
            rel = os.path.relpath(os.path.join(dp, n), folder)
            if is_plugin(arc_path(rel)):
                out.append(rel.replace(os.sep, "/"))
    return sorted(out)


def find_roots(top):
    """The folders under `top` laid out as data.arc is (each a mod's own folder). A pack can hold
    mods in subfolders of one that is itself a mod ("Pack/ui", "Pack/(Moveset) X/fighter"): those
    are mods of their own (install copies each without the others: nested_roots)."""
    roots = []
    for dp, dirs, _files in os.walk(top):
        if any(d.lower() in ROOTS for d in dirs):
            roots.append(dp)
        dirs[:] = [d for d in dirs if d.lower() not in ROOTS]   # (a mod's own data folders are not other mods)
    return roots


def nested_roots(root, roots):
    """The roots inside `root` (a pack's mods in its subfolders), which its own copy leaves out."""
    return [r for r in roots if r != root and os.path.commonpath([root, r]) == root]


# ---- installing ------------------------------------------------------------------------------
def extract(archive, into):
    """A .zip with Python's own reader; .7z and .rar (and the rest) with macOS's bsdtar."""
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for m in z.infolist():
                target = os.path.realpath(os.path.join(into, m.filename))
                if not target.startswith(os.path.realpath(into) + os.sep) and target != os.path.realpath(into):
                    raise Error(f"{os.path.basename(archive)} has a file outside its folder ({m.filename}): not installed")
            z.extractall(into)
        return
    r = subprocess.run(["tar", "-xf", archive, "-C", into], capture_output=True, text=True)
    if r.returncode and os.name == "nt":   # (Windows' tar may not read .7z or .rar: 7-Zip, when it's installed)
        for seven in (os.path.join(os.environ.get(v, ""), "7-Zip", "7z.exe") for v in ("ProgramFiles", "ProgramFiles(x86)")):
            if os.path.exists(seven):
                r = subprocess.run([seven, "x", "-y", f"-o{into}", archive], capture_output=True, text=True)
                break
    if r.returncode and os.name != "nt":   # (Linux's GNU tar reads neither .7z nor .rar: the unpackers it may have)
        for cmd in unpack_commands(archive, into):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True)
            except OSError:
                continue
            if not r.returncode:
                break
    if r.returncode and archive.lower().endswith(".7z"):   # (no 7-Zip: py7zr, which the installer adds)
        try:
            import py7zr
        except ImportError:
            py7zr = None
        if py7zr:
            with py7zr.SevenZipFile(archive) as z:
                outside = [n for n in z.getnames() if not os.path.realpath(os.path.join(into, n)).startswith(
                    os.path.realpath(into) + os.sep)]
                if outside:
                    raise Error(f"{os.path.basename(archive)} has a file outside its folder ({outside[0]}): not installed")
                z.extractall(into)
            return
    if r.returncode:
        if os.name == "nt":
            hint = " (install 7-Zip, from 7-zip.org, to open .7z and .rar files)"
        elif sys.platform == "darwin":
            hint = ""
        else:
            hint = (" (install 7-Zip or bsdtar from your distribution - the 7zip, p7zip or libarchive-tools package - to "
                    "open .7z and .rar files)")
        raise Error(f"cannot unpack {os.path.basename(archive)}{hint}: {(r.stderr or r.stdout).strip()[-400:]}")


# (unpacker, its arguments) for .7z, .rar and the rest where tar can't: libarchive's bsdtar, 7-Zip (7zz: 7-Zip's own
# Linux build, 7z / 7za: p7zip's), unrar, The Unarchiver's unar
UNPACKERS = (("bsdtar", ["-xf", "{archive}", "-C", "{into}"]), ("7zz", ["x", "-y", "-o{into}", "{archive}"]),
             ("7z", ["x", "-y", "-o{into}", "{archive}"]), ("7za", ["x", "-y", "-o{into}", "{archive}"]),
             ("unrar", ["x", "-o+", "-y", "{archive}", "{into}/"]), ("unar", ["-f", "-q", "-o", "{into}", "{archive}"]))


def unpack_commands(archive, into, which=shutil.which):
    """The commands that may unpack `archive` into `into`, of the unpackers installed (unrar only for a .rar)."""
    out = []
    for name, args in UNPACKERS:
        if name == "unrar" and not archive.lower().endswith(".rar"):
            continue
        exe = which(name)
        if exe:
            out.append([exe] + [a.format(archive=archive, into=into) for a in args])
    return out


def safe_name(name):
    name = re.sub(r"[^\w .()+&'-]+", "_", name).strip(" ._") or "mod"
    return name[:80]


def install(tree, archive, name=None, meta=None):
    """Unpack `archive` and add each mod folder in it; returns the names added."""
    os.makedirs(tree.mods, exist_ok=True)
    state = tree.load()
    added = []
    with tempfile.TemporaryDirectory(prefix="opensmash-mod-") as tmp:
        if os.path.isdir(archive):
            shutil.copytree(archive, os.path.join(tmp, "x"))
        else:
            os.makedirs(os.path.join(tmp, "x"))
            extract(archive, os.path.join(tmp, "x"))
        roots = find_roots(os.path.join(tmp, "x"))
        if not roots and plugins(os.path.join(tmp, "x")):   # (only code: a moveset or gameplay plugin, recompiled into the game)
            roots = [os.path.join(tmp, "x")]
        if not roots:
            raise Error(f"{os.path.basename(archive)} has no files laid out as the game's (fighter/, ui/, sound/, stream;/ ...) "
                        "and no Skyline plugin (.nro)")
        base = safe_name(name or os.path.splitext(os.path.basename(archive))[0])
        on = []   # (the game files of each of this pack's mods turned on)
        for root in roots:
            leaf = os.path.basename(root)
            label = base if len(roots) == 1 else f"{base} - {safe_name(leaf)}"
            final, k = label, 2
            old = None
            while os.path.exists(os.path.join(tree.mods, final)):
                # (the same download again - the same file, by its checksum: it replaces the copy there,
                # turned on or off as it was, not a second copy "(2)" turned on beside it, the two
                # changing the same files: Knuckles' 914)
                if (meta or {}).get("md5") and state["mods"].get(final, {}).get("md5") == meta["md5"]:
                    old = state["mods"][final]
                    shutil.rmtree(os.path.join(tree.mods, final))
                    break
                final, k = f"{label} ({k})", k + 1
            inner = {os.path.normcase(r) for r in nested_roots(root, roots)}
            shutil.copytree(root, os.path.join(tree.mods, final),
                            ignore=lambda d, names: [n for n in names if os.path.normcase(os.path.join(d, n)) in inner])
            # (a pack's choices - a moveset's Battle and Modern styles, one victory pose of several: a
            # mod most of whose files another of the pack's turned-on mods changes too is the other's
            # alternative, installed turned off; an add-on shares few. Both on, the later one's files
            # won, and both movesets' plugins ran on the one fighter)
            files = {p.lower() for p, _src in mod_files(os.path.join(tree.mods, final))}
            choice = files and any(len(files & other) >= len(files) / 2 for other in on)
            entry = {"enabled": old.get("enabled", True) if old else not choice}
            if entry["enabled"]:
                on.append(files)
            entry.update(meta or {})
            state = tree.load()
            state["mods"][final] = entry
            tree.save(state)
            added.append(final)
    return added


def gamebanana_get(path):
    ctx = ssl.create_default_context()
    try:
        import certifi   # (python.org's Python has no certificates of its own until it is told)
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    req = urllib.request.Request(GAMEBANANA + path, headers={"User-Agent": "OpenSmash mod manager"})
    with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
        return json.load(r), ctx


def gamebanana_install(tree, mod_id, file_id=None, progress=None):
    data, ctx = gamebanana_get(f"/Mod/{int(mod_id)}?_csvProperties=_sName,_aFiles,_aPreviewMedia,_aSubmitter,_aCategory")
    files = data.get("_aFiles") or []
    if not files:
        raise Error("this mod has no files to download on GameBanana")
    f = next((x for x in files if str(x.get("_idRow")) == str(file_id)), None) if file_id else files[0]
    if not f:
        raise Error(f"the mod has no file {file_id}")
    if f.get("_sAvResult") not in (None, "", "clean"):
        raise Error(f"GameBanana's virus scan of {f.get('_sFile')} says: {f.get('_sAvResult')}. Not installed.")
    images = (data.get("_aPreviewMedia") or {}).get("_aImages") or []
    image = f"{images[0]['_sBaseUrl']}/{images[0].get('_sFile530') or images[0]['_sFile']}" if images else ""
    with tempfile.TemporaryDirectory(prefix="opensmash-dl-") as tmp:
        target = os.path.join(tmp, os.path.basename(f["_sFile"]))
        req = urllib.request.Request(f["_sDownloadUrl"], headers={"User-Agent": "OpenSmash mod manager"})
        md5 = hashlib.md5()
        with urllib.request.urlopen(req, timeout=60, context=ctx) as r, open(target, "wb") as out:
            total, done = int(r.headers.get("Content-Length") or f.get("_nFilesize") or 0), 0
            while chunk := r.read(1 << 20):
                out.write(chunk)
                md5.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if f.get("_sMd5Checksum") and md5.hexdigest() != f["_sMd5Checksum"].lower():
            raise Error(f"{f['_sFile']} did not download whole (its checksum differs): try again")
        meta = {"gamebanana": int(mod_id), "title": data.get("_sName", ""), "image": image,
                "author": (data.get("_aSubmitter") or {}).get("_sName", ""),
                "category": (data.get("_aCategory") or {}).get("_sName", ""), "file": f["_sFile"], "file_id": f["_idRow"],
                "md5": f.get("_sMd5Checksum", "")}
        return install(tree, target, data.get("_sName") or f["_sFile"], meta)


# ---- sharing and checking a mod library (ideas from TRLLZR's OpenSmash Mod Manager, MIT:
# https://github.com/TRLLZR/OpenSmash-Mod-Manager - conflict review, shareable mod lists, update check) ------------
LIST_FORMAT = "opensmash-mod-list"


def conflicts(tree):
    """The data.arc paths that more than one turned-on mod has: [{"path", "mods" (in order), "wins"}], the
    mod later in the order being the one the game reads (as apply lays them)."""
    state = tree.load()
    owners = {}
    for n in state["order"]:
        if not state["mods"].get(n, {}).get("enabled"):
            continue
        for path, _src in mod_files(os.path.join(tree.mods, n)):
            owners.setdefault(path.lower(), []).append(n)
    return [{"path": p, "mods": ms, "wins": ms[-1]} for p, ms in sorted(owners.items()) if len(ms) > 1]


def shared_list(state):
    """The same portable manifest for the desktop and console launchers."""
    keep = ("title", "gamebanana", "file_id", "file", "md5", "author")
    mods = [dict({"name": n, "enabled": bool(state["mods"][n].get("enabled"))},
                 **{k: state["mods"][n][k] for k in keep if state["mods"][n].get(k) not in (None, "")})
            for n in state["order"]]
    return {"format": LIST_FORMAT, "version": 1, "mods": mods}


def export_list(tree, path):
    """Write a shareable list of the mods: what it takes to rebuild the same set elsewhere, no files."""
    data = shared_list(tree.load())
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    return data["mods"]


def import_list(tree, path, log=print, progress=None):
    """Install the mods of a shared list this folder doesn't have (those with a GameBanana source), then turn
    them on or off and order them as the list says. Returns {"installed", "already", "missing"}."""
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("format") != LIST_FORMAT or not isinstance(data.get("mods"), list):
        raise Error(f"{os.path.basename(path)} is not a mod list (made with: mods.py export-list)")
    out = {"installed": [], "already": [], "missing": []}
    names = []
    for m in data["mods"]:
        if not isinstance(m, dict) or not m.get("name"):
            continue
        state = tree.load()
        have = next((n for n, e in state["mods"].items() if n == m["name"] or
                     (m.get("gamebanana") and str(e.get("gamebanana")) == str(m["gamebanana"]) and
                      str(e.get("file_id", "")) == str(m.get("file_id", "")))), None)
        if have:
            out["already"].append(have)
        elif m.get("gamebanana"):
            log(f"downloading {m.get('title') or m['name']} from GameBanana")
            got = gamebanana_install(tree, m["gamebanana"], m.get("file_id"), progress)
            out["installed"] += got
            have = got[0] if got else None
        else:
            out["missing"].append(m["name"])
        if have:
            state = tree.load()
            state["mods"][have]["enabled"] = bool(m.get("enabled", True))
            tree.save(state)
            names.append(have)
    state = tree.load()
    state["order"] = names + [n for n in state["order"] if n not in names]
    tree.save(state)
    return out


def newest_update(files, file_id):
    if not files:
        return None
    mine = next((f for f in files if str(f.get("_idRow")) == str(file_id)), None)
    newest = max(files, key=lambda f: f.get("_tsDateAdded") or 0)
    if mine is None or (newest.get("_tsDateAdded") or 0) > (mine.get("_tsDateAdded") or 0):
        return newest


def updates(tree):
    """[{"name", "title", "installed", "newest", "file_id"}] for each GameBanana mod whose page has a file newer
    than the one installed (by GameBanana's upload date; a mod installed from a file the page no longer lists
    counts as out of date)."""
    state = tree.load()
    out = []
    for n in state["order"]:
        m = state["mods"][n]
        if not m.get("gamebanana") or not m.get("file_id"):
            continue
        data, _ctx = gamebanana_get(f"/Mod/{int(m['gamebanana'])}?_csvProperties=_aFiles")
        files = data.get("_aFiles") or []
        newest = newest_update(files, m["file_id"])
        if newest:
            out.append({"name": n, "title": m.get("title", n), "installed": m.get("file", ""), "newest": newest.get("_sFile", ""),
                        "file_id": newest.get("_idRow")})
    return out


# ---- applying --------------------------------------------------------------------------------
def disk_size(path):
    """The disk space a file takes (a sparse file's holes don't count)."""
    st = os.stat(path)
    if hasattr(st, "st_blocks"):
        return st.st_blocks * 512
    if os.name == "nt":   # (Windows: no st_blocks - the allocated size, sparse holes left out)
        try:
            import ctypes
            from ctypes import wintypes
            high = wintypes.DWORD()
            f = ctypes.windll.kernel32.GetCompressedFileSizeW
            f.argtypes, f.restype = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD
            low = f(path, ctypes.byref(high))
            if low != 0xFFFFFFFF or ctypes.GetLastError() == 0:
                return (high.value << 32) | low
        except (OSError, AttributeError):
            pass
    return st.st_size


def make_sparse(f):
    """On Windows, an NTFS file whose holes cost nothing (macOS and Linux files are so already):
    the overlay's unchanged files are holes, read from the game's own files (aliases) - without
    this Windows writes them out as zeros, gigabytes of them, slowly."""
    if os.name != "nt":
        return
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes
        dio = ctypes.windll.kernel32.DeviceIoControl
        dio.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
                        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        dio(msvcrt.get_osfhandle(f.fileno()), 0x900C4, None, 0, None, 0, ctypes.byref(wintypes.DWORD()), None)   # FSCTL_SET_SPARSE
    except (OSError, AttributeError, ImportError):
        pass   # (FAT32 or exFAT: no sparse files - only slower)


def replace_file(tmp, path):
    """os.replace, saying what to do when Windows has the file open elsewhere."""
    for _ in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.5)
    try:
        os.replace(tmp, path)
    except PermissionError:
        raise Error(f"{os.path.basename(path)} is open in another program (the game, or another OpenSmash Mods window): "
                    "close it and apply again")


def close_image(image):
    """A RomfsImage's files closed (an nca.py whose RomfsImage has no close() keeps them open, and
    Windows won't replace a file that is open: overlay.bin, at the next apply)."""
    if hasattr(image, "close"):
        image.close()
        return
    for f in [getattr(image, "f", None)] + list(getattr(image, "sources", None) or []):
        if f is not None:
            try:
                f.close()
            except OSError:
                pass


def play_vanilla(tree, log=print):
    """The game without mods, the list of mods staying as it is (Apply brings them back): romfs.cfg the
    game's own, and for the real ARCropolis no mod in sd:/ultimate/mods (dump/skyline/mods.txt), so it
    loads none and runs none of their plugins. The community plugins still load; with no mods they
    change nothing."""
    vanilla_cfg(tree)
    shutil.copyfile(tree.vanilla_cfg, tree.cfg)
    listed = os.path.join(tree.root, "dump", "skyline", "mods.txt")
    if os.path.exists(listed):
        open(listed, "w").close()
    arcropolis = os.path.exists(os.path.join(tree.root, "skyline", "plugins", "libarcropolis.nro"))
    os.makedirs(tree.work, exist_ok=True)
    with open(os.path.join(tree.work, "applied.json"), "w", encoding="utf-8") as f:
        json.dump({"mods": [], "files": 0, "skipped": {}, "arcropolis": arcropolis}, f)
    # (0.6.0) an apply the settings menu or a preset asked for (os_mods.py switch: apply_pending) is not this start's:
    # the game would run it at its start (runtime/hle_mod_switch.c mods_start) and play with the mods. The next
    # Modded start applies them anyway (nothing applied after this).
    try:
        os.remove(os.path.join(tree.work, "apply_pending"))
    except FileNotFoundError:
        pass
    log("the game as it is (the mods stay on the list: Apply to game turns them back on)")


def vanilla_cfg(tree):
    """romfs_vanilla.cfg: the game as it is (romfs.cfg, kept the first time mods are applied)."""
    if not tree.is_modded() and os.path.exists(tree.cfg):
        shutil.copyfile(tree.cfg, tree.vanilla_cfg)
    if not os.path.exists(tree.vanilla_cfg):
        raise Error("the game isn't set up here yet (no dump/modules/romfs.cfg): build it first")
    with open(tree.vanilla_cfg, encoding="utf-8") as f:
        lines = [l.rstrip("\r\n") for l in f if l.strip()]
    return lines


TABLES = ("hash_to_path", "paths", "info_indices", "dir_hash_to_info", "dirs", "folder_offsets", "child_hashes",
          "infos", "info_to_datas", "datas")
OWN_FILE = 0x1000000      # an info-to-data entry's last field for a file in its directory's own folder
SHARED_INFO = 0x300000    # a file info's flags for a copy of another directory's file (a costume sharing c00's)
REGIONAL_INFO = 0x18000   # a file info's flags for a file with one data per region or language
TEXTURE_INFO = 0x1000
# Directory slots also occur at the end of the name. Keep the separator in
# the suffix so replacing c120 in c120/camera doesn't make c00camera.
SLOT_DIR = re.compile(r"/c(\d{2,3})(?=/|$)")
SLOT_FILE = re.compile(r"/c(\d{2,3})/")
# fighters whose costume slots go together: one picked on the character select screen loads the others'
# directories of the same slot (Pyra/Mythra and both together; Pokémon Trainer and the three; Ice Climbers)
LINKED = [("eflame", "elight", "element"), ("ptrainer", "pzenigame", "pfushigisou", "plizardon"), ("popo", "nana")]
# a costume's own effects (effect/fighter/sonic/ef_sonic_c06.eff): only the One Slot Effects
# Skyline plugin reads them; added to the game as a mod's config.json says (to the costume's
# directory), the game stops loading the fighter - so they are left out, the fighter's own effects used
ONE_SLOT_PLUGIN = False   # (apply: the One Slot Effects plugin is among the standard plugins, <tree>/skyline/plugins, so
                          # a costume's own effect file goes in as a new file, as ARCropolis adds it on the console)
STAGES = False   # (apply: added stages - a mod's database/*.json, the CSK Collection's - become rows of ui_stage_db and
                 # ui_series_db and <work>/stages.bin for the runtime: tools/stage_mods.py. Set by tools/ps5/launcher/
                 # service_mods.py for a runtime that reads stages.bin; off, a database/*.json is left out as before)
STAGE_MARK = "(added stages)"   # (the patch entry that puts them into the databases)
ONE_SLOT_EFFECT = re.compile(r"^effect/fighter/[^/]+/ef_[^/]+_c\d+\.eff$", re.I)   # a costume slot in a directory's path (fighter/mario/c08, .../c08/camera)


def config_hash(value):
    """A path in config.json, or a hash40 of one ("0x..." or a number): (hash40, the path or None)."""
    if isinstance(value, int):
        return value & LOW40, None
    value = value.strip()
    if value.lower().startswith("0x"):
        return int(value, 16) & LOW40, None
    return hash40(value), value


def reslot(h, at, old, new):
    """The hash40 of a path `h` is the hash40 of, with the character at `at` `new` for `old`
    (CRC-32 is linear: a costume slot's digit changed, without the path's name)."""
    if old == new:
        return h
    n = h >> 32
    d = bytearray(n)
    d[at] = ord(old) ^ ord(new)
    return (h & 0xFFFFFFFF ^ zlib.crc32(bytes(d)) ^ zlib.crc32(bytes(n))) | n << 32


def reslot2(h, at, old, new):
    """reslot for a two-digit slot whose second digit is at `at` ("00" -> "08")."""
    return reslot(reslot(h, at, old[1], new[1]), at - 1, old[0], new[0])


# ---- hashes of paths whose text is only partly known (a new fighter's: see Table.clone_fighter) ----
# A file named by its name's hash40, as the game's data stores most names (motions: 0x17a1e0db16.nuanmb):
# ten hex digits, the hash40 of the whole name (extension included), an extension after them.
HASHED_LEAF = re.compile(r"^0x([0-9a-f]{10})(?:\.([^./]+))?$", re.I)


def crc_shift(value, n):
    """What a CRC-32 `value` adds to the CRC of a text that has `n` more bytes after it: crc32(a + b)
    = crc32(b) ^ crc_shift(crc32(a), len(b)) (CRC-32 is linear: zlib.crc32 continued over zero bytes)."""
    zeros = b"\0" * n
    return zlib.crc32(zeros, value) ^ zlib.crc32(zeros, 0)


def join_hash(head, leaf):
    """The hash40 of a text from the hash40s of its two parts (a folder with its "/", a name)."""
    n = leaf >> 32
    return ((leaf & 0xFFFFFFFF) ^ crc_shift(head & 0xFFFFFFFF, n)) | ((head >> 32) + n) << 32


def rename_hash(h, old, new):
    """The hash40 of a path that begins with the text `old`, with `new` in its place (the rest of the path
    known only by the hash: fighter/dolly/motion/body/c00/<a name> -> fighter/waluigi/...)."""
    n = (h >> 32) - len(old)
    if n < 0:
        raise ValueError("a path shorter than the text it begins with")
    crc = (h & 0xFFFFFFFF) ^ crc_shift(zlib.crc32(old.lower().encode()) ^ zlib.crc32(new.lower().encode()), n)
    return crc | (len(new) + n) << 32


def path_parts(path):
    """(hash40, its extension's, its folder's - with the "/" after it, as the file table keeps it -, its
    name's) of a data.arc path; a name written as its hash40 (HASHED_LEAF) is taken as that hash."""
    folder, leaf = path.rsplit("/", 1) if "/" in path else ("", path)
    m = HASHED_LEAF.match(leaf)
    ext = (m.group(2) or "") if m else (leaf.rsplit(".", 1)[1] if "." in leaf else "")
    parent = hash40(folder + "/")
    if m:
        name = int(m.group(1), 16)
        return join_hash(parent, name), hash40(ext), parent, name
    return hash40(path), hash40(ext), parent, hash40(leaf)


def path_hash(path):
    """A data.arc path's hash40 (its name may be written as a hash: path_parts)."""
    return path_parts(path)[0]


def swap_token(text, old, new):
    """`text` with the word `old` (not part of a longer name: se_dolly_c00, fighter/dolly/) as `new`, any case."""
    return re.sub(r"(?<![a-z0-9])" + re.escape(old) + r"(?![a-z0-9])", new, text, flags=re.I)


# a new fighter's directories and files are the donor's under these folders, with the new name in place
FIGHTER_PREFIXES = ("fighter/{}", "effect/fighter/{}", "camera/fighter/{}")
LINK_DIR = 0x10000000   # a directory's flags for one that is another's (its folder entry names that directory)


def _costume_sources(config):
    """Group alternate slots by explicit same-file shares within one fighter."""
    donors = {}
    for src, dests in config.get("share-to-added", {}).items():
        if not isinstance(src, str) or not src.startswith("fighter/"):
            continue
        old = SLOT_FILE.search(src)
        if not old or int(old[1]) < 8:
            continue
        for dst in ([dests] if isinstance(dests, str) else dests):
            new = SLOT_FILE.search(dst) if isinstance(dst, str) else None
            if (not new or new[1] == old[1] or int(new[1]) < 8 or
                    SLOT_FILE.sub("/c" + new[1] + "/", src, count=1) != dst):
                continue
            donors.setdefault((src.split("/", 2)[1], new[1]), set()).add(old[1])
    return donors


def resolve_file_shares(shares, file_index):
    """Resolve aliases independently of path hash order. None means missing or cyclic."""
    resolved, aliases = {}, {}
    for start in shares:
        trail, current = [], start
        while current not in resolved:
            value = file_index(current)
            # A provisional None also marks a visit on the current chain. Following
            # it back to itself stops the walk without allocating a fake file.
            resolved[current] = value
            if value is not None or current not in shares:
                break
            trail.append(current)
            current = shares[current][1]
        for key in trail:
            aliases[key] = resolved[key] = resolved[current]
    return aliases


class Table:
    """data.arc's file table, to change: each of its tables a list of entries of its own, so files
    can be added (add_file); bytes() puts the table together again.

    How the game reads it (f_710374f910, after it reads the table): the header's counts give each
    table's place - infos, info-to-datas and datas each hold the game's own entries, a patch's
    (the header's 0x28), then extra ones (0x4C, 0x50, 0x54) - and a last section, after datas, maps
    path hashes to the extra entries; the game's per-file state (one per path, per info index, per
    folder) is allocated from the same counts. A new file's entries go at the end of each table:
    a path and an info index (their tables have no extra part), and an info, an info-to-data and a
    data after the extra ones, their counts grown - no entry the game has moves. A directory's files
    are a run of infos (its start and count), so a directory that gets files has its run copied to
    the end, the new files after it.

    A mod's new directories (ARCropolis' config.json: a new costume slot, fighter/mario/c08 and its
    camera/c08, kirbycopy/c08 ...) are made as the game's own extra costumes are (c06 is mostly
    c00's): a directory (dirs, and its hash in dir_hash_to_info, sorted), in its parent's children
    (the parent's run of child hashes copied to the end, the new one after it), a folder of its own
    (an extra folder: the header's 0x40) whose chunk holds the mod's files (and whose range of data
    entries has one for each of the directory's files, empty for one it shares, as the game's
    folders have), and a file info for each file it doesn't have of its own, a copy of the file it shares (share-to-vanilla): flags with
    SHARED_INFO, and an info-to-data whose last field names the shared file's info index."""

    def __init__(self, arc):
        self.arc = arc
        t = arc.t
        self.head = bytearray(t[:arc.tab["hash_to_path"][0]])   # the header, regions, streams, buckets
        self.size = {}
        self.tabs = {}
        for name in TABLES:
            o, size, count = arc.tab[name]
            self.size[name] = size
            self.tabs[name] = bytearray(t[o:o + size * count])
        self.extra = bytes(t[arc.extra_at:])
        self.base_datas = self.count("datas")
        self.streams = None
        self.new_streams = {}   # normalized BGM path -> (size, absolute data.arc offset)
        self.owned = None
        self.parents = None
        self.replaced = {}   # folder -> {data index: (stored bytes, size, flags)}
        self.added = {}      # folder -> [(data index, stored bytes, size, flags)], in the order they go
        self.new_files = {}  # directory -> [(path, bytes)]
        self.extended_dirs = set()  # changed directories retained after payloads are released
        self.stage_dirs = set()  # original stage directories with new slots or localized imports
        self.new_paths = []  # (hash40, path index)
        self.dirs_by_hash = None
        self.new_dirs = {}      # a new directory -> the existing one it is made like (its flags, its files' flags)
        self.based = set()      # new directories that are another's (new-dir-infos-base: its folder and files)
        self.new_children = {}  # directory -> [child hash40 | index << 40] it gets
        self.listed = {}        # directory -> [(hash40, path)]: the files config.json gives it (new-dir-files)
        self.listed_in = {}     # file hash40 -> the directory config.json gives it to
        self.shares = {}        # new path hash40 -> (path, the hash40 of the file it is)
        self.notes = []         # what was left out, for the log
        self.missing_shares = []
        self.slot_donors = {}
        self.texture_names = {}
        self.path_names = []    # the new paths (for the search section)
        self.ii_paths = None    # info index index -> how many paths name it
        self.path_infos = None  # path index -> (directory, info) of the directory's entry for it
        self.vanilla_ii = {}    # path index -> the info index index it named before it was unshared
        self.keep_shared = set()   # hash40s of paths not to unshare (config.json's unshare-blacklist)
        self.unshared = {}      # directory -> [(path index, info index index, bytes, flags)]: files made its own
        self.folder_readers = None   # folder -> (up to 2 of) the directories that read files from it
        self.kept_shared = []   # paths a mod changes that stayed shared (unshare: they'd stop matches loading)
        self.crowded = set()    # files (info index indices) one mod has different versions of for 2+ costumes
        self.reshare_left = []  # hash40s of paths reshare left on a mod's shared sound bank (they can't be made their own)
        self.dir_names = {}     # the game's directory a new one is made like -> its path
        self.dir_names_new = {}  # a new directory -> its path, from config.json
        self.slots = {}         # a new costume slot's directory (made like the game's c00..c07 one) -> its slot ("08")
        self.like_paths = []    # (new path hash40, the game's path hash40 it is made from, at, old, new): for the search section
        self.clone_paths = []   # (new path hash40, the donor's path hash40, old text, new text): a new fighter's, for the search section
        self.clone_dirs = []    # (new directory hash40, the donor's, old text, new text): the same, for its directories
        self.search = None      # the search section, when a new fighter needs it read early (clone_fighter)

    def count(self, table):
        return len(self.tabs[table]) // self.size[table]

    def entry(self, table, index, fmt):
        if table in self.tabs:
            return struct.unpack_from(fmt, self.tabs[table], index * self.size[table])
        o, size, _ = self.arc.tab[table]
        return struct.unpack_from(fmt, self.head, o + index * size)

    def put(self, table, index, fmt, *values):
        if table in self.tabs:
            struct.pack_into(fmt, self.tabs[table], index * self.size[table], *values)
            return
        o, size, _ = self.arc.tab[table]
        struct.pack_into(fmt, self.head, o + index * size, *values)

    def append(self, table, fmt, *values):
        index = self.count(table)
        self.tabs[table] += struct.pack(fmt, *values).ljust(self.size[table], b"\0")
        return index

    def path_index(self, path):
        return self.path_index_of(path_hash(path))   # (a name written as its hash: path_parts)

    def path_index_of(self, h):
        start, count = struct.unpack_from("<2I", self.head, self.arc.bucket_table + (h % self.arc.buckets) * 8)
        lo, hi = start, start + count
        while lo < hi:
            mid = (lo + hi) // 2
            v = self.entry("hash_to_path", mid, "<Q")[0]
            if v & LOW40 == h:
                return v >> 40
            lo, hi = (mid + 1, hi) if v & LOW40 < h else (lo, mid)
        return None

    def file_targets(self, path):
        """The (folder, data) entries of a file (one per region for a regional file), or None."""
        p = self.path_index(path)
        if p is None:
            return None
        full = self.entry("paths", p, "<Q")[0]
        info = self.entry("info_indices", full >> 40, "<2I")[1]
        _, _, to_data, flags = self.entry("infos", info, "<4I")
        out = []
        # (a regional file: an empty entry, then one per region - the game reads to_data + 1 + its region)
        for r in range(1, self.arc.regions + 1) if flags & 0x8000 else (0,):
            folder, data, _ = self.entry("info_to_datas", to_data + r, "<3I")
            out.append((folder, data))
        return sorted(set(out))

    def region_targets(self, path):
        """[(folder, data, regions)] of a file: for a regional file each data entry with the regions that
        read it (two regions can share one, the same text), for any other file its one entry with None;
        [] for a path the game doesn't have."""
        p = self.path_index(path)
        if p is None:
            return []
        full = self.entry("paths", p, "<Q")[0]
        info = self.entry("info_indices", full >> 40, "<2I")[1]
        _, _, to_data, flags = self.entry("infos", info, "<4I")
        if not flags & 0x8000:
            folder, data, _ = self.entry("info_to_datas", to_data, "<3I")
            return [(folder, data, None)]
        by = {}
        for r in range(1, self.arc.regions + 1):
            folder, data, _ = self.entry("info_to_datas", to_data + r, "<3I")
            by.setdefault((folder, data), set()).add(REGIONS[r - 1] if r - 1 < len(REGIONS) else f"region {r - 1}")
        return [(f, d, rs) for (f, d), rs in sorted(by.items())]

    def original(self, folder, data):
        """A file's bytes as the game has them (its folder and data entries)."""
        offset, stored, size, flags = self.arc._entry("datas", data, "<4I")
        raw = self.arc.read(self.arc.file_section + self.arc._entry("folder_offsets", folder, "<Q")[0] + offset * 4, stored)
        return unzstd(raw, f"data entry {data}") if flags & 3 else raw

    packs = None

    def packed(self, raw, codec=None):
        if self.packs is None or not raw:
            return codec(raw) if codec else raw
        mode = "raw" if codec is None else "stage" if codec is stage_compress else "game"
        return self.packs.encode(raw, mode, codec)

    def replace(self, folder, data, raw, *, stage=False):
        """A file's new bytes (stored as the original is: zstd-compressed or not)."""
        flags = self.entry("datas", data, "<4I")[3]
        compress = stage_compress if stage else game_compress
        stored = self.packed(raw, compress if flags & 3 else None)
        self.replaced.setdefault(folder, {})[data] = (stored, len(raw), flags)

    def sharers(self, path):
        """The hash40s of the paths that are the same file as `path` (its own too: one path names
        each info index index of a file no other shares), or None for a path the game doesn't have."""
        p = self.path_index(path)
        if p is None:
            return None
        if self.ii_paths is None:
            self.ii_paths = {}
            for v, _ext, _parent, _name in struct.iter_unpack("<4Q", self.tabs["paths"]):
                self.ii_paths.setdefault(v >> 40, []).append(v & LOW40)
        return self.ii_paths.get(self.entry("paths", p, "<Q")[0] >> 40, [])

    def unshare(self, path, raw):
        """A mod's file at a path other paths share the file of (a costume's model other costumes
        read from the fighter's common folder, a copy of c00's texture): the path made a file of its
        own, as ARCropolis unshares it - a new info index index the path names, a file in its
        directory's folder (commit_files: the directory's run of infos copied to the end, the new
        file after it, its data after the folder's files, as an added file's) - so the other paths
        read the game's file still. The directory's entry for the shared file stays as it was (the
        game reads the files of a folder its directory has in their order). A regional file (flag
        0x8000: a fighter's voice bank, which the costumes of a fighter share as they share a model)
        gets one data entry for every region (commit_files). Returns False where it can't be (the
        other regional kind, 0x10000; a path in no directory): the shared file is changed then."""
        if self.path_infos is None:
            self.path_infos = {}
            info_path = [e[0] for e in struct.iter_unpack("<4I", self.tabs["infos"])]
            for d, e in enumerate(struct.iter_unpack("<QQQ7I", self.tabs["dirs"])):
                for i in range(e[5], e[5] + e[6]):
                    self.path_infos.setdefault(info_path[i], (d, i))
        if path is None:
            return False
        p = self.path_index(path)
        if p is None or hash40(path) in self.keep_shared or p not in self.path_infos:
            return False
        d, i = self.path_infos[p]
        _p, ii, _to_data, fflags = self.entry("infos", i, "<4I")
        full = self.entry("paths", p, "<Q")[0]
        if fflags & 0x10000 or ii != full >> 40:
            return False
        # Where unsharing makes matches never finish loading, the file stays shared - the mod's file
        # for every costume that shares it, as before unsharing - and is listed (self.kept_shared):
        # - a file can't be made a directory's own when other directories read files from that
        #   directory's folder too (a c00 costume's folder, which c01-c07 read most of their files
        #   from): seen, Uncensored Pyra/Mythra's c00 files hung c07, Mr. L's hung Luigi's c01;
        # - nor a file it reads from another folder (the fighter's common one, c00's) when one mod has
        #   different versions of that file for two or more costumes (self.crowded, from apply's first
        #   look): seen, Blaziken's c01-c06 copies of one texture hung Captain Falcon's c00, Jotaro
        #   Kujo's c04 texture (its other costumes' differ) hung Terry's c00. One costume of a mod
        #   making it its own is fine (Swimsuit Pyra/Mythra's c07, Ultimate Shadow's c07), also beside
        #   another mod's c00 version of the same file (Uncensored Pyra/Mythra's).
        if self.unshare_risk(path) is not None:
            self.kept_shared.append(path)
            return False
        self._unshare_at(p, d, fflags, raw)
        return True

    def stage_replacement(self, path, raw):
        """Fill the stage directory's reserved slot for an imported file.

        Name lookup can address a shared dependency, while a whole-folder load
        reads a variant-specific copy. Even two different model formats can
        name the same dependency. Replacing that shared record loses a file.
        Use the existing empty slot in directory order, never a second entry
        with the same name. Other directory layouts use the usual path.
        """
        p = self.path_index(path)
        if p is None or p not in self.path_infos or hash40(path) in self.keep_shared:
            return False
        d, i = self.path_infos[p]
        _p, ii, td, flags = self.entry("infos", i, "<4I")
        full = self.entry("paths", p, "<Q")[0]
        if flags & REGIONAL_INFO or ii != full >> 40 or d in self.new_dirs:
            return False
        directory = self.entry("dirs", d, "<QQQ7I")
        folder = directory[0] >> 40
        source, _, kind = self.entry("info_to_datas", td, "<3I")
        if source == folder or kind >> 24 != 3 or self.folder_read_by_others(folder, d):
            return False
        _, _, end, start, count, dependency = self.entry("folder_offsets", folder, "<QIIIII")
        if source != dependency or count != directory[6] or start + count > self.base_datas:
            return False
        slot = start + i - directory[5]
        owned = self.folder_files().setdefault(folder, set())
        if slot in owned or any(self.entry("datas", slot, "<4I")):
            return False
        # Anchor a zero-length original before the next real file. The folder
        # writer expands it and shifts following byte offsets in one pass.
        next_offset = min((self.entry("datas", j, "<4I")[0] for j in owned if j > slot), default=end // 4)
        self.put("datas", slot, "<4I", next_offset, 0, 0, 3)
        owned.add(slot)
        self.stage_dirs.add(d)
        self.replace(folder, slot, raw, stage=True)
        new_td = self.append("info_to_datas", "<3I", folder, slot, OWN_FILE)
        new_ii = self.append("info_indices", "<2I", d, i)
        self.put("infos", i, "<4I", p, new_ii, new_td, flags & ~SHARED_INFO)
        self.put("paths", p, "<Q", (full & LOW40) | new_ii << 40)
        self.vanilla_ii[p] = ii
        self.ii_paths[ii].remove(full & LOW40)
        self.ii_paths[new_ii] = [full & LOW40]
        return True

    def _unshare_at(self, p, d, fflags, raw):
        """Path index p, in directory d, made a file of its own (unshare's, checked there): raw is its
        bytes, or for a regional file a list of them, one for each entry of its run."""
        full = self.entry("paths", p, "<Q")[0]
        ii = full >> 40
        new_ii = self.append("info_indices", "<2I", d, 0)
        self.unshared.setdefault(d, []).append((p, new_ii, raw, fflags & ~SHARED_INFO))
        self.put("paths", p, "<Q", (full & LOW40) | new_ii << 40)
        self.vanilla_ii[p] = ii
        self.ii_paths[ii].remove(full & LOW40)
        self.ii_paths[new_ii] = [full & LOW40]

    def reshare(self, path, wanted):
        """The other way round, for a sound bank unshare keeps shared (its costume's folder is one the
        other costumes read: a fighter's c00): each other path that shares it and that no mod gives a
        file of its own is made its own with the game's bytes (each region's, for a regional voice
        bank), so the shared file can take the mod's for `path` alone - as ARCropolis'
        reshare_dependent_files leaves the other costumes the game's. Kept shared, the c00 mod's voice
        and sounds were every costume's that shares them (seen: Bowser's c04-c06, with no mod, spoke
        with c00's). Only sound banks: they are read one by one, not with their directory's folder,
        and the copies go into the other costumes' own folders. Models made so hung the match (in a
        folder no directory read yet). A path that can't be (unshare's rules and risks for it: the
        bank's own path without a costume, vc_koopa.nus3audio, is in the shared sound folder) keeps the
        shared one, and is in self.reshare_left. Returns how many paths were made their own, or None."""
        own = hash40(path)
        others = [h for h in self.sharers(path) or [] if h != own and h not in wanted]
        if not others:
            return None
        plan = []
        for h in others:
            p = self.path_index_of(h)
            ok = p is not None and h not in self.keep_shared and p in self.path_infos
            if ok:
                d, i = self.path_infos[p]
                _p, ii, _td, fflags = self.entry("infos", i, "<4I")
                ok = not (fflags & 0x10000 or ii != self.entry("paths", p, "<Q")[0] >> 40 or self.unshare_risk_index(p) is not None)
            if ok:
                plan.append((p, d, fflags))
            else:
                self.reshare_left.append(h)
        if not plan:
            return None
        sp = self.path_index(path)
        info = self.entry("info_indices", self.entry("paths", sp, "<Q")[0] >> 40, "<2I")[1]
        _p, _ii, td, sflags = self.entry("infos", info, "<4I")
        run = [self.entry("info_to_datas", td + r, "<3I")[:2] for r in range(self.arc.regions + 1 if sflags & 0x8000 else 1)]
        got = {}
        for fd in run:   # (a regional run's first entry is an empty one: no bytes to read)
            if fd not in got:
                got[fd] = self.original(*fd) if self.entry("datas", fd[1], "<4I")[2] else b""
        raws = [got[fd] for fd in run]
        raw = raws if sflags & 0x8000 else raws[0]
        for p, d, fflags in plan:
            self._unshare_at(p, d, fflags | (sflags & 0x8000), raw)
        return len(plan)

    def unshare_risk(self, path):
        """Why unsharing `path` would stop matches loading ("folder", "crowded"), or None (see unshare)."""
        return self.unshare_risk_index(self.path_index(path))

    def unshare_risk_index(self, p):
        if p is None or p not in (self.path_infos or {}):
            return None
        d, i = self.path_infos[p]
        _p, ii, to_data, _fl = self.entry("infos", i, "<4I")
        folder = self.entry("dirs", d, "<Q")[0] >> 40
        if self.folder_read_by_others(folder, d):
            return "folder"
        if self.entry("info_to_datas", to_data, "<3I")[0] != folder and ii in self.crowded:
            return "crowded"
        return None

    def note_unshare_candidates(self, paths):
        """apply's first look at the paths it will try to unshare, [(path, mod)]: the files one mod has
        two or more of them share (self.crowded)."""
        self.unshare(None, None)   # (builds path_infos)
        count = {}
        for path, mod in paths:
            p = self.path_index(path)
            if p is None or p not in self.path_infos:
                continue
            ii = self.entry("infos", self.path_infos[p][1], "<4I")[1]
            count[(ii, mod)] = count.get((ii, mod), 0) + 1
        self.crowded = {ii for (ii, _mod), n in count.items() if n > 1}

    def folder_read_by_others(self, folder, d):
        """Whether a directory other than `d` reads files from `folder`."""
        if self.folder_readers is None:
            self.folder_readers = {}
            infos = self.tabs["infos"]
            for dd, e in enumerate(struct.iter_unpack("<QQQ7I", self.tabs["dirs"])):
                for i in range(e[5], e[5] + e[6]):
                    f = self.entry("info_to_datas", struct.unpack_from("<I", infos, i * 16 + 8)[0], "<3I")[0]
                    r = self.folder_readers.setdefault(f, set())
                    if len(r) < 2:
                        r.add(dd)
        return bool(self.folder_readers.get(folder, set()) - {d})

    # ---- new files and directories ----
    def dir_index(self, h):
        """A directory's index from its path's hash40 (a new one's too), or None."""
        if self.dirs_by_hash is None:
            self.dirs_by_hash = {v & LOW40: v >> 40 for (v,) in struct.iter_unpack("<Q", self.tabs["dir_hash_to_info"])}
        return self.dirs_by_hash.get(h)

    def like_dir(self, path):
        """The game's directory a new one is made like: the same path with another costume slot
        (c00 first: fighter/mario/c08 -> fighter/mario/c00), else Luigi's c00 (as ARCropolis)."""
        if SLOT_DIR.search(path):
            for k in range(8):
                like = SLOT_DIR.sub(f"/c0{k}", path, count=1)
                d = self.dir_index(hash40(like))
                if d is not None and d not in self.new_dirs:
                    self.dir_names[d] = like
                    return d
        return self.dir_index(hash40("fighter/luigi/c00"))

    def add_dir(self, path, base=None):
        """A directory the game doesn't have (config.json's new-dir-infos), and its parents; with a
        `base` (new-dir-infos-base), one that is the base's: its folder, files and children.
        Returns its index, or None (the base or a parent can't be made)."""
        path = path.strip("/")
        h = hash40(path)
        d = self.dir_index(h)
        if d is not None:
            return d
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        p = None
        if parent:
            p = self.dir_index(hash40(parent))
            if p is None:
                p = self.add_dir(parent)
            if p is None:
                return None
        like = self.dir_index(hash40(base.strip("/"))) if base else self.like_dir(path)
        if like is None:
            self.notes.append(f"{path}: its base {base} isn't a directory of the game's")
            return None
        d = self.new_dir(h, hash40(path.rsplit("/", 1)[-1]), hash40(parent) if parent else 0, p, like, bool(base))
        self.dir_names_new[d] = path
        m = SLOT_DIR.search(path)
        if not base and m and SLOT_DIR.search(self.dir_path(like) or ""):
            # The anonymous path reslotter only accepts equal-width names.
            # Three-digit slots use their declared paths, never a truncated ID.
            if len(m[1]) == 2:
                self.slots[d] = m[1]
        return d

    def dir_path(self, d):
        """A directory's path from config.json, or None (the game's names are hashes)."""
        return self.dir_names.get(d)

    def new_dir(self, h, name, parent, p, like, based):
        """A new directory's entries: hash40 `h`, its name's and its parent's hash40s, its parent's
        index `p` (or None), made like directory `like` - with `based`, one that is like's (its
        folder, files and children), else one with a folder of its own, its files to come."""
        lpath, _name, _parent, re1, re2, start, n, cstart, ccount, flags = self.entry("dirs", like, "<QQQ7I")
        if based:
            folder = lpath >> 40
        else:   # (a folder of its own, its chunk empty until the mod's files are laid in it)
            lfo = self.entry("folder_offsets", lpath >> 40, "<QIIIII")
            folder = self.append("folder_offsets", "<QIIIII", 0, 0, 0, 0, 0, lfo[5] if n else 0xFFFFFF)
            start, n, cstart, ccount = 0, 0, 0, 0
        d = self.append("dirs", "<QQQ7I", h | folder << 40, name, parent, re1, re2, start, n, cstart, ccount, flags)
        self.append("dir_hash_to_info", "<Q", h | d << 40)
        self.dirs_by_hash[h] = d
        self.new_dirs[d] = like
        if based:
            self.based.add(d)
        if p is not None:
            self.new_children.setdefault(p, []).append(h | d << 40)
        return d

    def _slot_camera_destination(self, d, files):
        """A cNN/camera link points to a camera/cNN directory, never to file data.

        Some packs explicitly list their camera files on the link, reusing
        c00's link record. Give the link a private target record and attach
        the files to the corresponding new directory. Leave deliberate aliases
        alone unless both sides and the listed camera paths agree.
        """
        if d not in self.based or not files:
            return d
        match = re.fullmatch(r"fighter/([^/]+)/c(\d{2,3})/camera", self.dir_names_new.get(d, ""))
        if not match:
            return d
        fighter, slot = match.groups()
        prefix = f"camera/fighter/{fighter}/c{slot}/"
        if not all(isinstance(p, str) and p.startswith(prefix) for p in files):
            return d
        target = self.dir_index(hash40(f"fighter/{fighter}/camera/c{slot}"))
        if target not in self.new_dirs or target in self.based:
            return d
        link = self.entry("dirs", d, "<QQQ7I")
        if not (link[9] & LINK_DIR) or link[6] or self.entry("dirs", target, "<QQQ7I")[9] & LINK_DIR:
            return d
        source = self.entry("folder_offsets", link[0] >> 40, "<QIIIII")
        # A pack can reuse a different stock colour for each slot, even
        # though like_dir picks the first available colour as its template.
        if source[4] or not any(
            self.new_dirs[d] == self.dir_index(hash40(f"fighter/{fighter}/c0{k}/camera"))
            and source[5] == self.dir_index(hash40(f"fighter/{fighter}/camera/c0{k}"))
            for k in range(8)
        ):
            return d
        folder = self.append("folder_offsets", "<QIIIII", 0, 0, 0, 0, 0, target)
        self.put("dirs", d, "<QQQ7I", (link[0] & LOW40) | folder << 40, *link[1:])
        # complete_files used to fill the unlisted target from its template.
        # Keep those fallbacks for a listed clip the pack does not supply.
        # Explicit shares and files supplied by the mod still take precedence.
        like = self.dir_path(self.new_dirs[target])
        if like:
            template = "camera/fighter/" + fighter + "/" + like.rsplit("/", 1)[1] + "/"
            for path in files:
                donor = path_hash(template + path[len(prefix):])
                if self.path_index_of(donor) is not None:
                    self.shares.setdefault(path_hash(path), (path, donor))
        return target

    def use_config(self, config):
        """ARCropolis' config.json (the turned-on mods', merged): new directories made now; files
        shared and given to directories when the files are committed."""
        self.slot_donors = _costume_sources(config)
        for path in config.get("new-dir-infos", []):
            if self.add_dir(path) is None:
                self.notes.append(f"new directory {path} not made")
        for path, base in sorted(config.get("new-dir-infos-base", {}).items()):
            if self.add_dir(path, base) is None:
                self.notes.append(f"new directory {path} not made")
        self.keep_shared = {config_hash(p)[0] for p in config.get("unshare-blacklist", [])}
        for key in ("share-to-vanilla", "share-to-added"):
            for target, news in config.get(key, {}).items():
                th, source = config_hash(target)
                for new in [news] if isinstance(news, str) else news:
                    nh, np = config_hash(new)
                    if np:   # (a path entry needs the path's own parts: a bare hash can't be one)
                        self.shares.setdefault(nh, (np, th))
                        suffix = "_trans_nor.nutexb"
                        if (source and source.startswith("fighter/") and np.startswith("fighter/") and source.endswith(suffix)
                                and np.endswith(suffix) and self.shares[nh][1] == th):
                            self.texture_names[nh] = (path_hash(source[:-len(suffix)] + "_nor_trans.nutexb"),
                                                      path_hash(np[:-len(suffix)] + "_nor_trans.nutexb"))
        for dpath, files in config.get("new-dir-files", {}).items():
            d = self.dir_index(config_hash(dpath.strip("/") if isinstance(dpath, str) else dpath)[0])
            if d is None:
                if files:
                    self.notes.append(f"new-dir-files: {dpath} isn't a directory")
                continue
            if STAGES:
                d = self._slot_camera_destination(d, files)
            for f in files:
                fh, fp = config_hash(f)
                if fp and ONE_SLOT_EFFECT.match(fp) and not ONE_SLOT_PLUGIN:
                    continue
                self.listed.setdefault(d, []).append((fh, fp))
                self.listed_in.setdefault(fh, d)

    def clone_fighter(self, name, donor, paths, read_search, dependency=True):
        """A new fighter (OpenSmash's own fighters, runtime/hle_fighter_registry.c: the game builds its paths
        with the new name - fighter/waluigi/c00, fighter/waluigi/param/vl.prc, sound/bank/fighter/se_waluigi_c00.*)
        made of the donor fighter's directories: config.json's "new-fighters" {name: donor}.

        Each of the donor's directories under fighter/<donor> (its colours c01-c07 too, not the extra costume
        slots, c08 and up) gets
        a copy under the new name: its own folder (as a new costume slot has), its parent's copy for parent,
        a copy of a directory that is another's (a link: c00/cmn, c00/camera) naming that one's copy. Its
        files are the donor's under the new name: a file in a folder under fighter/<donor>, effect/fighter/<donor>
        or camera/fighter/<donor> gets the same path with the new name in it (its hash made from the donor's,
        as most names are only hashes: rename_hash), a file of the mod's own at that path, else a copy of the
        donor's (shared, as a costume shares c00's); a file elsewhere (sound/bank/fighter/se_<donor>_c00.*) is
        the mod's when the mod has it under the new name, else the donor's own path, kept. A file of the mod's
        no directory has goes to the copy of the directory with files in the folder the donor's name gives,
        else to c00's copy. A file of a colour c01-c07 the mod has no file for is the mod's c00 file when it has
        that one (a mod with one costume dresses every colour as itself), else the donor's. With `dependency`, the donor's c00 (each colour's directory) is one more child of c00's (that colour's) copy: the game loads
        it too, so a path the engine still builds with the donor's name finds its file loaded.
        `paths`: the mod's files' data.arc paths. Returns the number of directories made, or None."""
        prefixes = [(p.format(donor), p.format(name)) for p in FIGHTER_PREFIXES]
        top = self.dir_index(hash40(prefixes[0][0]))
        if top is None:
            self.notes.append(f"new fighter {name}: {prefixes[0][0]} isn't a directory of the game's")
            return None
        if self.dir_index(hash40(prefixes[0][1])) is not None:
            self.notes.append(f"new fighter {name}: the game already has {prefixes[0][1]}")
            return None
        if self.search is None:
            self.search = Search(*read_search)
        search = self.search
        parent_of = {}
        for i in range(len(search.folders) // 32):
            fh, fp = struct.unpack_from("<QQ", search.folders, i * 32)
            parent_of[fh & LOW40] = fp & LOW40
        by_prefix = {hash40(o): (o, n) for o, n in prefixes}
        memo = {}

        def prefix_of(folder):
            """The (donor's, new) prefix a search folder is under, or None."""
            chain = []
            found = None
            while folder and folder not in memo:
                if folder in by_prefix:
                    found = by_prefix[folder]
                    break
                chain.append(folder)
                folder = parent_of.get(folder, 0)
            else:
                found = memo.get(folder)
            for f in chain:
                memo[f] = found
            return found

        def search_folder(h):
            at = search.path_at.get(h)
            if at is None:
                return None
            p = struct.unpack_from("<I", search.indices, at * 4)[0]
            return struct.unpack_from("<4Q", search.paths, p * 32)[1] & LOW40

        # the mod's files by the donor's path their name gives (the word <name> as <donor>)
        theirs = {}
        for path in paths:
            dp = swap_token(path, name, donor)
            if dp.lower() != path.lower():
                theirs[path_hash(dp)] = path
        slots = {hash40(f"c{k:02d}") for k in range(8, 256)}   # (the colours c01-c07 are copied too)
        colours = {hash40(f"c{k:02d}"): f"{k:02d}" for k in range(1, 8)}
        own_paths = {path_hash(p) for p in paths}
        old_top, new_top = prefixes[0]
        clones = {}   # donor directory -> its copy
        recoloured = 0
        links = []
        todo = [(top, None, None)]
        while todo:
            d, np, colour = todo.pop(0)
            dpath, dname, dparent, re1, re2, start, n, cstart, ccount, flags = self.entry("dirs", d, "<QQQ7I")
            dh = dpath & LOW40
            if d == top:
                nh, nname, nparent = hash40(new_top), hash40(new_top.rsplit("/", 1)[1]), dparent & LOW40
                np = self.dir_index(nparent)
            else:
                nh, nname, nparent = rename_hash(dh, old_top, new_top), dname & LOW40, rename_hash(dparent & LOW40, old_top, new_top)
            lfo = self.entry("folder_offsets", dpath >> 40, "<QIIIII")
            folder = self.append("folder_offsets", "<QIIIII", 0, 0, 0, 0, 0, lfo[5] if n or flags & LINK_DIR else NO_CHILD)
            nd = self.append("dirs", "<QQQ7I", nh | folder << 40, nname, nparent, re1, re2, 0, 0, 0, 0, flags)
            self.append("dir_hash_to_info", "<Q", nh | nd << 40)
            self.dirs_by_hash[nh] = nd
            self.new_dirs[nd] = d
            clones[d] = nd
            self.clone_dirs.append((nh, dh, old_top, new_top))
            if np is not None:
                self.new_children.setdefault(np, []).append(nh | nd << 40)
            if d == top:
                self.dir_names_new[nd] = new_top
            if flags & LINK_DIR:
                links.append((nd, folder, lfo[5]))
                continue
            for i in range(start, start + n):
                p = self.entry("infos", i, "<4I")[0]
                h = self.entry("paths", p, "<Q")[0] & LOW40
                pre = prefix_of(search_folder(h))
                if pre:
                    _v, ext, fparent, fname = self.entry("paths", p, "<4Q")
                    new = rename_hash(h, *pre)
                    self.listed.setdefault(nd, []).append((new, None))
                    self.listed_in.setdefault(new, nd)
                    self.shares.setdefault(new, ((ext & LOW40, rename_hash(fparent & LOW40, *pre), fname & LOW40), h))
                    self.clone_paths.append((new, h) + pre)
                    if colour and new not in own_paths:   # (another colour: the mod's own c00 file when it has one)
                        for a in range(2, new >> 32):
                            c = reslot2(new, a, colour, "00")
                            if c in own_paths:
                                self.shares[new] = (self.shares[new][0], c)
                                recoloured += 1
                                break
                elif h in theirs:
                    new = path_hash(theirs[h])
                    self.listed.setdefault(nd, []).append((new, theirs[h]))
                    self.listed_in.setdefault(new, nd)
                else:   # (the donor's own path, in the copy as it is)
                    self.listed.setdefault(nd, []).append((h, "="))
            for k in range(cstart, cstart + ccount):
                c = self.entry("child_hashes", k, "<Q")[0] >> 40
                cname = self.entry("dirs", c, "<QQ")[1] & LOW40
                if cname not in slots:
                    todo.append((c, nd, colours.get(cname, colour)))
        for nd, folder, target in links:   # (a link to a directory that has a copy: to the copy)
            self.put("folder_offsets", folder, "<QIIIII", 0, 0, 0, 0, 0, clones.get(target, target))
        c00 = self.dir_index(hash40(old_top + "/c00"))
        for k in range(8):   # (each colour's copy depends on the donor's directory of that colour, as c00's)
            ck = self.dir_index(hash40(f"{old_top}/c{k:02d}"))
            if ck in clones:
                self.dir_names_new[clones[ck]] = f"{new_top}/c{k:02d}"
                if dependency:
                    self.new_children.setdefault(clones[ck], []).append(hash40(f"{old_top}/c{k:02d}") | ck << 40)
        # the mod's files no copy lists: to the copy with files of their folder's (by the donor's name), else c00's
        for path in paths:
            h = path_hash(path)
            if h in self.listed_in or not any(path.lower().startswith(n.lower() + "/") for _o, n in prefixes):
                continue
            folder = swap_token(path.rsplit("/", 1)[0], name, donor)
            found = [clones[d] for d in sorted(self.directories_of(hash40(folder + "/"))) if d in clones]
            d = found[0] if found else clones.get(c00)
            if d is not None:
                self.listed.setdefault(d, []).append((h, path))
                self.listed_in[h] = d
        # a c00 file of the mod's that no colour copy lists at its own colour's path (an article the donor doesn't
        # have, such as Waluigi's diceblock): the same file at c01-c07 too, in that colour's copy, so a fighter in
        # another colour finds it among its loaded files
        for path in paths:
            if "/c00/" not in path.lower() or not any(path.lower().startswith(n.lower() + "/") for _o, n in prefixes):
                continue
            at = path.lower().index("/c00/")
            for k in range(1, 8):
                ck = self.dir_index(hash40(f"{old_top}/c{k:02d}"))
                if ck not in clones:
                    continue
                alt = f"{path[:at]}/c{k:02d}/{path[at + 5:]}"
                h, ext, parent, leaf = path_parts(alt)
                if h in self.listed_in or h in own_paths:
                    continue
                self.listed.setdefault(clones[ck], []).append((h, None))
                self.listed_in[h] = clones[ck]
                self.shares[h] = ((ext, parent, leaf), path_hash(path))
                recoloured += 1
                self.path_names.append(alt)   # (the search section lists it too: the game finds its folder by it)
        self.notes.append(f"new fighter {name}: {len(clones)} directories of {donor}'s copied under the new name "
                          f"({sum(1 for d in clones.values() for _x in self.listed.get(d, ()))} files"
                          + (f"; {recoloured} files of colours 1-7 are the mod's c00 ones" if recoloured else "") + ")")
        return len(clones)

    def directories_of(self, parent):
        """The directories whose files are in folder `parent` (a hash40 of "a/b/c/"): (directory,
        whether it has a file there of its own, not another directory's)."""
        if self.parents is None:
            self.parents = {}
            info_path = [e[0] for e in struct.iter_unpack("<4I", self.tabs["infos"])]
            info_index = [e[1] for e in struct.iter_unpack("<4I", self.tabs["infos"])]
            ii_dir = [e[0] for e in struct.iter_unpack("<2I", self.tabs["info_indices"])]
            path_parent = [e[2] & LOW40 for e in struct.iter_unpack("<4Q", self.tabs["paths"])]
            for d, e in enumerate(struct.iter_unpack("<QQQ7I", self.tabs["dirs"])):
                start, n = e[5], e[6]
                for i in range(start, start + n):
                    found = self.parents.setdefault(path_parent[info_path[i]], {})
                    found[d] = found.get(d, False) or ii_dir[info_index[i]] == d
            for d, files in self.listed.items():   # (a new directory's files, as config.json gives them)
                for _h, path in files:
                    if path and "/" in path:
                        self.parents.setdefault(hash40(path.rsplit("/", 1)[0] + "/"), {}).setdefault(d, True)
        return self.parents.get(parent, {})

    def add_file(self, path, raw):
        """Add a file the game doesn't have to its directory (the one config.json gives it to, else
        the one whose files are in its folder); returns None, or why it can't be added."""
        if "/" not in path or ":" in path:
            return "not in a folder of data.arc's"
        d = self.listed_in.get(path_hash(path))
        if d is None:
            folder_path = path.rsplit("/", 1)[0] + "/"
            found = self.directories_of(hash40(folder_path))
            own = sorted(d for d, mine in found.items() if mine) or sorted(found)
            if not own:
                return f"a folder the game doesn't have ({folder_path}: a new costume slot needs the mod's config.json)"
            d = own[0]
        self.new_files.setdefault(d, []).append((path, raw))
        if path.lower().startswith("stage/") and d not in self.new_dirs:
            self.stage_dirs.add(d)
        return None

    def new_path(self, path, ii):
        """A path entry for a new file, naming file info index `ii`."""
        h, ext, parent, name = path_parts(path)
        p = self.append("paths", "<4Q", h | ii << 40, ext | 0xFFFFFF << 40, parent, name)
        self.new_paths.append((h, p))
        self.path_names.append(path)
        return p

    def new_path_hashed(self, h, parts, ii):
        """new_path for a path known by its hash40s only: (extension, folder, name)."""
        ext, parent, name = parts
        p = self.append("paths", "<4Q", h | ii << 40, ext | 0xFFFFFF << 40, parent, name)
        self.new_paths.append((h, p))
        return p

    def file_flags(self, d):
        """extension hash40 -> a file info's flags of one of the directory's own files (or of the
        directory a new one is made like), None -> any of them."""
        out = {}
        for dd in (d, self.new_dirs.get(d)):
            if dd is None:
                continue
            _dp, _n, _p, _r1, _r2, start, n, _cs, _cc, _fl = self.entry("dirs", dd, "<QQQ7I")
            for i in range(start, start + n):
                p, ii, _td, fflags = self.entry("infos", i, "<4I")
                if self.entry("info_indices", ii, "<2I")[0] == dd and not fflags & SHARED_INFO:
                    out.setdefault(self.entry("paths", p, "<4Q")[1] & LOW40, fflags)
                    out.setdefault(None, fflags)
            if out:
                break
        return out

    def _repair_slot_shares(self, own):
        """Use only declared names and an unambiguous existing file. Never invent content."""
        listed = self.listed_in
        for d, entries in self.listed.items():
            directory = self.dir_names_new.get(d, "")
            if d not in self.new_dirs or not directory.startswith("fighter/"):
                continue
            for h, path in entries:
                # Supplied bytes and explicit non-self aliases win.
                if (not path or not path.startswith("fighter/") or h in own or
                        (h in self.shares and self.shares[h][1] != h)):
                    continue
                slot = SLOT_FILE.search(path)
                if not slot or int(slot[1]) < 8 or not directory.endswith("/c" + slot[1]):
                    continue
                choices = self.slot_donors.get((path.split("/", 2)[1], slot[1]), ())
                matches = set()
                for donor in choices:
                    target = path_hash(SLOT_FILE.sub("/c" + donor + "/", path, count=1))
                    if target in own and target in listed:
                        matches.add(target)
                if len(matches) == 1:
                    self.shares[h] = (path, matches.pop())
                elif not matches:
                    # Same fallback as missing_shares for a listed file in a new slot.
                    target = path_hash(SLOT_FILE.sub("/c00/", path, count=1))
                    if self.path_index_of(target) is not None:
                        self.shares[h] = (path, target)

        # A reslotter can transpose two suffixes in both sides of an unused
        # share. Suppress it only when the declared pair already resolves to
        # real bytes under the other spelling and nothing uses the stale name.
        if self.texture_names:
            referenced = {target for _, target in self.shares.values()}
            for h, (src, dst) in self.texture_names.items():
                if h not in self.shares or h in referenced:
                    continue
                stale = self.shares[h][1]
                if any(x in listed or x in own or self.path_index_of(x) is not None for x in (h, stale)):
                    continue
                if src in own and src in listed and dst in listed and self.shares.get(dst, (None, None))[1] == src:
                    del self.shares[h]

    def complete_slots(self):
        """A new costume slot as the game's own are, whatever config.json leaves out (a reslotter's
        list of names misses some of the game's files): for a new fighter/<f>/cNN, each of the
        fighter's directories with a costume directory of the slot it is made like (camera/c00,
        result/c00, kirbycopy/c00, movie/c00) gets its cNN too, and each new slot directory's
        files - and children (cmn, camera: the like one's) - that config.json doesn't give it are
        the files the like one has, shared. A path the game has no name for is made from the like
        one's hash40 (reslot), the digit's place found where another of the game's slots has it."""
        if not self.slots:
            return
        known = {v & LOW40 for (v,) in struct.iter_unpack("<Q", self.tabs["hash_to_path"])}
        for d, slot in list(self.slots.items()):   # (a linked fighter's slot: Mythra's and both's for Pyra's)
            m = re.fullmatch(r"fighter/([^/]+)/c(\d\d)", self.dir_names_new.get(d, ""))
            for group in LINKED if m else ():
                for other in group if m.group(1) in group else ():
                    path = f"fighter/{other}/c{slot}"
                    if self.dir_index(hash40(path)) is None and self.dir_index(hash40(f"fighter/{other}/c00")) is not None:
                        if self.add_dir(path) is not None:
                            self.notes.append(f"made {path}, as config.json didn't (the fighter goes with {m.group(1)})")
        for d, slot in list(self.slots.items()):
            path = self.dir_names_new.get(d, "")
            if not re.fullmatch(r"fighter/[^/]+/c\d\d", path):
                continue
            like = self.new_dirs[d]
            old = self.dir_path(like)[-2:]
            fighter = self.dir_index(hash40(path.rsplit("/", 1)[0]))
            name = hash40(f"c{old}")
            for c in self.children(fighter):
                for g in self.children(c):
                    gh, gname = self.entry("dirs", g, "<QQ")
                    if gname & LOW40 != name or g in self.new_dirs:
                        continue
                    gh &= LOW40
                    nh = reslot2(gh, (gh >> 32) - 1, old, slot)
                    if self.dir_index(nh) is None:
                        self.slots[self.new_dir(nh, hash40(f"c{slot}"), self.entry("dirs", c, "<Q")[0] & LOW40, c, g, False)] = slot
                        self.notes.append(f"made {path.rsplit('/', 1)[0]}/<{hex(gh)}>: c{slot}, as config.json didn't")
        positions = {}
        for d, slot in self.slots.items():
            like = self.new_dirs[d]
            dh = self.entry("dirs", d, "<Q")[0] & LOW40
            lh = self.entry("dirs", like, "<Q")[0] & LOW40
            at = (lh >> 32) - 1
            old = None
            for k in range(8):   # (which of the game's slots `like` is)
                if reslot2(dh, at, slot, f"0{k}") == lh:
                    old = f"0{k}"
            if old is None:
                continue
            kids = {self.entry("dirs", k, "<Q")[0] & LOW40 for k in self.children(d)}
            for k in self.children(like):
                kh, kname = self.entry("dirs", k, "<QQ")
                nh = reslot2(kh & LOW40, at, old, slot)
                if nh not in kids and self.dir_index(nh) is None:
                    self.new_dir(nh, kname, dh, d, k, True)
            self.complete_files(d, like, old, slot, known, positions)

    def children(self, d):
        """A directory's child directories (the new ones too)."""
        _p, _n, _pa, _r1, _r2, _s, _c, cstart, ccount, _f = self.entry("dirs", d, "<QQQ7I")
        out = [self.entry("child_hashes", i, "<Q")[0] >> 40 for i in range(cstart, cstart + ccount)]
        return out + [v >> 40 for v in self.new_children.get(d, ())]

    def complete_files(self, d, like, old, slot, known, positions):
        """The files of `like` new slot directory `d` has no path for (config.json's new-dir-files
        doesn't list them), shared to the game's (as share-to-vanilla would)."""
        have = {h for h, _p in self.listed.get(d, ())} | {hash40(p) for p, _r in self.new_files.get(d, ())}
        _lp, _n, _p, _r1, _r2, start, n, _cs, _cc, _fl = self.entry("dirs", like, "<QQQ7I")
        missing = added = 0
        for i in range(start, start + n):
            v, ext, parent, name = self.entry("paths", self.entry("infos", i, "<4I")[0], "<4Q")
            h, ext, parent, name = v & LOW40, ext & LOW40, parent & LOW40, name & LOW40
            # (the place other slots of the game's have the file at - the most of them, as a name
            # can have digits of its own: def_light_001_col)
            # Every new costume using this template shares the same stock offsets.
            if (h, old) not in positions:
                votes = {a: sum(reslot2(h, a, old, f"0{k}") in known for k in "01234567" if f"0{k}" != old)
                         for a in range(1, h >> 32)}
                positions[h, old] = max(votes, key=lambda a: (votes[a], a)) if votes and max(votes.values()) else None
            at = positions[h, old]
            if at is None:   # (no other slot has it: a file of this slot's only)
                missing += 1
                continue
            nh = reslot2(h, at, old, slot)
            if nh in have:
                continue
            plen = parent >> 32
            if at < plen:
                parent = reslot2(parent, at, old, slot)
            elif (h >> 32) == plen + (name >> 32):
                name = reslot2(name, at - plen, old, slot)
            else:
                missing += 1
                continue
            have.add(nh)
            added += 1
            self.listed.setdefault(d, []).append((nh, None))
            self.listed_in.setdefault(nh, d)
            if nh not in self.shares:   # (a path two directories list - result/c00's motion_list.bin and c00's - is shared once)
                self.shares[nh] = ((ext, parent, name), h)
                self.like_paths.append((nh, h, at, old, slot))
        name = self.dir_names_new.get(d) or hex(self.entry("dirs", d, "<Q")[0] & LOW40)
        if added:
            self.notes.append(f"{name}: {added} of the game's files shared to it, as config.json didn't list them")
        if missing:
            self.notes.append(f"{name}: {missing} of {self.dir_path(like) or 'its like'}'s files left out (no other costume has them)")

    def commit_files(self, progress=None):
        """The added files' and directories' entries: each directory that gets files has its run of
        infos copied to the end, its new files after (the mod's own, in its folder's chunk, and
        copies of the files it shares); then the new directories in their parents' children."""
        regions = self.arc.regions
        if progress:
            progress("Checking costume slots")
        self.complete_slots()
        own = {}   # hash40 -> (directory, path, bytes, path index, info index index)
        for d in sorted(self.new_files):
            for path, raw in sorted(self.new_files[d]):
                ii = self.append("info_indices", "<2I", d, 0)
                own[path_hash(path)] = (d, path, raw, self.new_path(path, ii), ii)
        self._repair_slot_shares(own)

        def file_index(h):
            if h in own:
                return own[h][4]
            tp = self.path_index_of(h)
            if tp is not None:
                # Keep the original slot even when a mod unshared the stock file.
                return self.vanilla_ii.get(tp, self.entry("paths", tp, "<Q")[0] >> 40)
            return None

        shared = {}   # hash40 -> (path index, info index index) of a new path that is another file
        for nh, tii in sorted(resolve_file_shares(self.shares, file_index).items()):
            np, th = self.shares[nh]
            if tii is None:
                self.notes.append(f"{np}: the file it shares isn't the game's or the mod's")
                self.missing_shares.append((nh, th))
                continue
            shared[nh] = (self.new_path(np, tii) if isinstance(np, str) else self.new_path_hashed(nh, np, tii), tii)

        # each directory's new files, in order (the listed ones by path, then the rest)
        plans = {}
        for d in sorted(set(self.new_files) | set(self.listed) | set(self.unshared)):
            _dp, _n, _p, _r1, _r2, start, n, _cs, _cc, _fl = self.entry("dirs", d, "<QQQ7I")
            have = {self.entry("paths", self.entry("infos", i, "<4I")[0], "<Q")[0] & LOW40 for i in range(start, start + n)}
            plan = []
            for h, path in sorted(set(self.listed.get(d, ())), key=lambda x: (x[1] or "", x[0])):
                if h in have:
                    continue
                if h in own and own[h][0] == d:
                    plan.append(("own", h))
                elif h in own or h in shared:
                    plan.append(("share", h))
                elif path and self.path_index_of(h) is not None:
                    plan.append(("share", h))   # (a file of the game's, listed in the directory as it is)
                else:
                    self.notes.append(f"{path or hex(h)}: listed in a new directory, but the mod doesn't have it")
                    continue
                have.add(h)
            plan += [("own", path_hash(path)) for path, _raw in sorted(self.new_files.get(d, ())) if path_hash(path) not in have]
            plan += [("unshared", u) for u in self.unshared.get(d, ())]
            if plan:
                plans[d] = plan

        # the mod's own files' data, in each directory's order: a directory that is another's (its
        # folder that one's) gets a folder of its own for them. A new directory's folder has a data
        # entry for each of its files, in their order (its range: start, count), as the game's own
        # folders have - empty for a file it shares
        place = {}   # hash40 -> (folder, data, info-to-data, flags)
        total = sum(kind in ("own", "unshared") for plan in plans.values() for kind, _ in plan)
        done = 0
        for d, plan in plans.items():
            dir_path, name, parent, re1, re2, start, n, cstart, ccount, flags = self.entry("dirs", d, "<QQQ7I")
            fresh = d in self.new_dirs and d not in self.based and n == 0
            if not fresh and not any(kind in ("own", "unshared") for kind, _h in plan):
                continue
            folder = dir_path >> 40
            if d in self.based:
                res = self.entry("folder_offsets", folder, "<QIIIII")[5]
                folder = self.append("folder_offsets", "<QIIIII", 0, 0, 0, 0, 0, res)
                self.put("dirs", d, "<QQQ7I", (dir_path & LOW40) | folder << 40, name, parent, re1, re2, start, n, cstart, ccount, flags)
                self.based.discard(d)
                self.new_dirs.setdefault(d, None)
            sibling = self.file_flags(d)
            first = None
            for kind, h in plan:
                if progress and kind in ("own", "unshared"):
                    if done % max(1, total // 100) == 0:
                        progress("Packing new and shared files", done, total)
                    done += 1
                if kind == "unshared":
                    # (a regional file: its run as the game's are, an entry before the regions' - the game
                    # reads to_data + 1 + its region - and one for each region: the mod's one file, or
                    # with reshare the game's own bytes of each, one data entry for each distinct one)
                    p, _ii, raw, fflags = h
                    raws = raw if isinstance(raw, list) else [raw] * (regions + 1 if fflags & 0x8000 else 1)
                    datas = {}
                    to_data = None
                    for r in raws:
                        if id(r) not in datas:
                            stored = self.packed(r, game_compress)
                            datas[id(r)] = self.append("datas", "<4I", 0, len(stored), len(r), 3)
                            first = datas[id(r)] if first is None else first
                            self.added.setdefault(folder, []).append((datas[id(r)], stored, len(r), 3))
                        e = self.append("info_to_datas", "<3I", folder, datas[id(r)], OWN_FILE)
                        to_data = e if to_data is None else to_data
                    place[("unshared", p)] = (folder, datas[id(raws[0])], to_data, fflags)
                    continue
                if kind != "own":
                    if fresh:
                        data = self.append("datas", "<4I", 0, 0, 0, 0)
                        first = data if first is None else first
                    continue
                path, raw = own[h][1], own[h][2]
                leaf = path.rsplit("/", 1)[-1]
                ext = leaf.rsplit(".", 1)[1].lower() if "." in leaf else ""
                # A stage can import all of its textures and own only materials.
                # An unrelated file's generic flags cannot describe a texture.
                default = TEXTURE_INFO if ext in ("nutexb", "eff") else sibling.get(None, 0x10)
                fflags = sibling.get(hash40(ext), default)
                stored = self.packed(raw, stage_compress if path.lower().startswith(STAGE_PATHS) else game_compress)
                data = self.append("datas", "<4I", 0, len(stored), len(raw), 3)
                first = data if first is None else first
                to_data = self.append("info_to_datas", "<3I", folder, data, OWN_FILE)
                self.added.setdefault(folder, []).append((data, stored, len(raw), 3))
                place[h] = (folder, data, to_data, fflags & ~(SHARED_INFO | REGIONAL_INFO))
            fo = list(self.entry("folder_offsets", folder, "<QIIIII"))
            if d in self.new_dirs and fo[2] == 0 and fo[3] == 0:
                fo[3] = first   # (its first data entry)
                self.put("folder_offsets", folder, "<QIIIII", *fo)

        if progress:
            progress("Updating resource directories")
        own_ii = {o[4]: h for h, o in own.items()}
        like_runs = {}   # directory -> {info index index: (flags, info-to-data)} of its run

        def copy_of(tii, d):
            """A copy in directory `d` of the file at info index index `tii`: (flags, info-to-data
            entries), as the game's costumes copy c00's - from the entry the directory `d` is made
            like has for it (else the file's own): its own file shared (SHARED_INFO, the last field
            the info index index), a file it reads from its folder's dependency (the folder entry's
            last field) as it is, one from another folder shared; None for a mod's file in no
            directory."""
            if tii in own_ii:
                if own_ii[tii] not in place:
                    return None
                folder, data, _td, fflags = place[own_ii[tii]]
                return fflags | SHARED_INFO, [(folder, data, tii)]
            like = self.new_dirs.get(d)
            if like is not None and like not in like_runs:
                _lp, _n, _p, _r1, _r2, lstart, ln, _cs, _cc, _fl = self.entry("dirs", like, "<QQQ7I")
                like_runs[like] = {}
                for i in range(lstart, lstart + ln):
                    _p, ii, td, fflags = self.entry("infos", i, "<4I")
                    like_runs[like].setdefault(ii, (fflags, td))
            fflags, td = like_runs.get(like, {}).get(tii) or self.entry("infos", self.entry("info_indices", tii, "<2I")[1], "<4I")[3:1:-1]
            run = [self.entry("info_to_datas", td + r, "<3I") for r in range(regions + 1 if fflags & 0x8000 else 1)]
            dep = self.entry("folder_offsets", self.entry("dirs", d, "<Q")[0] >> 40, "<QIIIII")[5]
            if run[0][2] >> 24 == 1 or (run[0][2] >> 24 == 3 and run[0][0] != dep):
                return fflags | SHARED_INFO, [(run[0][0], run[0][1], tii)] * len(run)
            return fflags, run   # (already another's, or its folder's dependency's: the same entries)

        for d, plan in plans.items():
            dir_path, name, parent, re1, re2, start, n, cstart, ccount, flags = self.entry("dirs", d, "<QQQ7I")
            new_start = self.count("infos")
            for i in range(start, start + n):
                p, ii, to_data, fflags = self.entry("infos", i, "<4I")
                moved = self.append("infos", "<4I", p, ii, to_data, fflags)
                in_dir, info = self.entry("info_indices", ii, "<2I")
                if info == i:
                    self.put("info_indices", ii, "<2I", in_dir, moved)
            for kind, h in plan:
                if kind == "unshared":
                    p, ii, _raw, _fl = h
                    _folder, _data, to_data, fflags = place[("unshared", p)]
                    self.put("info_indices", ii, "<2I", d, self.append("infos", "<4I", p, ii, to_data, fflags))
                    continue
                if kind == "own":
                    _d, _path, _raw, p, ii = own[h]
                    _folder, _data, to_data, fflags = place[h]
                    info = self.append("infos", "<4I", p, ii, to_data, fflags)
                    self.put("info_indices", ii, "<2I", d, info)
                    continue
                p, tii = shared[h] if h in shared else (own[h][3], own[h][4]) if h in own else (None, None)
                if p is None:
                    p = self.path_index_of(h)
                    tii = self.entry("paths", p, "<Q")[0] >> 40
                copy = copy_of(tii, d)
                if copy is None:
                    continue
                fflags, run = copy
                to_data = self.count("info_to_datas")
                for e in run:
                    self.append("info_to_datas", "<3I", *e)
                self.append("infos", "<4I", p, tii, to_data, fflags)
            count = self.count("infos") - new_start
            self.put("dirs", d, "<QQQ7I", dir_path, name, parent, re1, re2, new_start, count, cstart, ccount, flags)
            folder = dir_path >> 40
            if d in self.new_dirs and d not in self.based:   # (a new folder counts its directory's files)
                fo = list(self.entry("folder_offsets", folder, "<QIIIII"))
                fo[4] = count - len(self.added.get(folder, ()))
                self.put("folder_offsets", folder, "<QIIIII", *fo)
        for h, o in own.items():
            if h not in place:
                self.notes.append(f"{o[1]}: in no directory")
        self.extended_dirs = set(plans)
        self.new_files = {}
        self.unshared = {}

        # new directories in their parents' children: the parent's run copied to the end, the new after
        for p in sorted(self.new_children):
            dir_path, name, parent, re1, re2, start, n, cstart, ccount, flags = self.entry("dirs", p, "<QQQ7I")
            kids = [self.entry("child_hashes", i, "<Q")[0] for i in range(cstart, cstart + ccount)] + self.new_children[p]
            new_start = self.count("child_hashes")
            for k in kids:
                self.append("child_hashes", "<Q", k)
            self.put("dirs", p, "<QQQ7I", dir_path, name, parent, re1, re2, start, n, new_start, len(kids), flags)
        self.new_children = {}

        if self.new_paths:   # each bucket's paths sorted by hash, the new ones among them
            if progress:
                progress("Indexing new file paths")
            old = self.tabs["hash_to_path"]
            new = bytearray()
            by_bucket = {}
            for h, p in self.new_paths:
                by_bucket.setdefault(h % self.arc.buckets, []).append(h | p << 40)
            for b in range(self.arc.buckets):
                at = self.arc.bucket_table + b * 8
                start, n = struct.unpack_from("<2I", self.head, at)
                struct.pack_into("<2I", self.head, at, len(new) // 8, n + len(by_bucket.get(b, ())))
                if b in by_bucket:
                    values = list(struct.unpack_from(f"<{n}Q", old, start * 8)) + by_bucket[b]
                    new += struct.pack(f"<{len(values)}Q", *sorted(values, key=lambda v: v & LOW40))
                else:
                    new += old[start * 8:(start + n) * 8]
            self.tabs["hash_to_path"] = new
            self.new_paths = []

    def to_bytes(self):
        """The table, its counts as its tables have grown."""
        fs = list(struct.unpack_from("<22I", self.head, 0))
        assert self.count("hash_to_path") == self.count("paths")
        assert self.count("dirs") == self.count("dir_hash_to_info")
        fs[1] = self.count("paths")
        fs[2] = self.count("info_indices")
        fs[3] = self.count("dirs")
        fs[5] = self.count("child_hashes")
        fs[16] = self.count("folder_offsets") - fs[4] - fs[9]   # 0x40: extra folders
        fs[19] = self.count("infos") - fs[6] - fs[10]          # 0x4C: extra infos
        fs[20] = self.count("info_to_datas") - fs[7] - fs[10]  # 0x50: extra info-to-datas
        fs[21] = self.count("datas") - fs[8] - fs[10]          # 0x54: extra datas
        # (the game finds a directory by a binary search of its hash)
        self.tabs["dir_hash_to_info"] = bytearray(sorted_hashes(self.tabs["dir_hash_to_info"]))
        struct.pack_into("<I", self.head, self.arc.bucket_table - 8, fs[1])   # (the buckets' entry count)
        head = self._stream_head() if self.new_streams else self.head
        fs[0] = len(head) + sum(len(v) for v in self.tabs.values()) + len(self.extra)
        struct.pack_into("<22I", head, 0, *fs)
        return bytes(head) + b"".join(self.tabs[name] for name in TABLES) + self.extra

    def _stream_head(self):
        """Extend the BGM directory on serialization. All earlier edits (including
        stock replacements) still use the original offsets in self.head."""
        pos = 0x58 + self.arc.regions * 12
        q, count, indices, datas = struct.unpack_from("<4I", self.head, pos)
        extra = len(self.new_streams)
        if max(count, indices, datas) + extra >= 1 << 24:
            raise Error("Too many audio streams. Previous selection kept.")
        groups = [struct.unpack_from("<QI", self.head, pos+16+12*i) for i in range(q)]
        bgm = [i for i, (word, _) in enumerate(groups) if word & LOW40 == hash40("bgm")]
        if len(bgm) != 1:
            raise Error("Missing or ambiguous BGM directory. Previous selection kept.")
        word, start = groups[bgm[0]]
        at = start + (word >> 40)
        if at > count:
            raise Error("Invalid BGM directory. Previous selection kept.")
        # A stream entry points into the variant index array. Preserve every
        # existing data ID, including shared, localized movie and sound entries.
        split = self.entry("stream_entries", at, "<QI")[0] >> 40 if at < count else indices
        if split > indices:
            raise Error("Invalid BGM variant range. Previous selection kept.")
        head = self.head[:pos]
        head += struct.pack("<4I", q, count+extra, indices+extra, datas+extra)
        for i, (word, first) in enumerate(groups):
            if i == bgm[0]:
                word += extra << 40
            elif first >= at:
                first += extra
            head += struct.pack("<QI", word, first)
        items = [self.entry("stream_entries", i, "<QI") for i in range(count)]
        items = [(word + ((extra << 40) if word >> 40 >= split else 0), flags) for word, flags in items]
        keys = sorted(self.new_streams)
        items[at:at] = [(hash40(path) | ((split+i) << 40), 0) for i, path in enumerate(keys)]
        if len({word & LOW40 for word, _ in items}) != len(items):
            raise Error("Duplicate BGM stream identifier. Previous selection kept.")
        lookup = b"".join(struct.pack("<Q", (word & LOW40) | (i << 40))
                          for i, (word, _) in enumerate(items))
        head += sorted_hashes(lookup)
        head += b"".join(struct.pack("<QI", *item) for item in items)
        insert = self.arc.tab["stream_indices"][0] + split*4
        end = self.arc.tab["stream_datas"][0] + datas*16
        head += self.head[self.arc.tab["stream_indices"][0]:insert]
        head += b"".join(struct.pack("<I", datas+i) for i in range(extra))
        head += self.head[insert:end]
        head += b"".join(struct.pack("<QQ", *self.new_streams[path]) for path in keys)
        head += self.head[end:]   # group count and file buckets
        return head

    def folder_files(self):
        """folder -> the file data entries in its chunk: the ones its info-to-data entries name
        (the folder's own range of data entries counts other folders' too)."""
        if self.owned is None:
            self.owned = {}
            for folder, data, _ in struct.iter_unpack("<3I", self.tabs["info_to_datas"]):
                if data < self.base_datas:   # (unused entries name no data; added files come after)
                    self.owned.setdefault(folder, set()).add(data)
        return self.owned

    def rebuild_folders(self, alias, place, progress=None):
        """Each folder a mod changes, laid out again: its files in their order, a changed file's
        new bytes in its place, the unchanged ones' original bytes (`alias`: read from the game's
        files, not copied), added files at the end; the folder and its files' entries pointed there.
        The game reads a folder's chunk as one stream, each file where the one before ends
        (16-aligned): its loader (f_7103544a70) steps through the chunk by each file's stored
        size, not by the file's offset. So a changed file has to stay in its place, the files
        after it moved along (a file put after the chunk: the files read after it are read from
        the wrong place - a hang, or a crash in the loader's copy)."""
        if progress:
            progress("Locating changed folders")
        owned = self.folder_files()
        stage_folders = {self.entry("dirs", d, "<QQQ7I")[0] >> 40 for d in self.stage_dirs}
        changed_folders = sorted(set(self.replaced) | set(self.added))
        for serial, folder in enumerate(changed_folders):
            if progress and serial % max(1, len(changed_folders) // 100) == 0:
                progress("Writing changed folders", serial, len(changed_folders))
            off, decomp, comp, start, count, res = self.entry("folder_offsets", folder, "<QIIIII")
            files = [(o, d) for o, _, d in sorted((self.entry("datas", d, "<4I")[0] * 4, self.entry("datas", d, "<4I")[1] > 0, d)
                                                  for d in owned.get(folder, ()))]   # (an empty file before a file at its offset)
            changes = self.replaced.get(folder, {})
            added = self.added.get(folder, [])
            # the chunk in pieces: runs of unchanged files (old offsets [a, b), the files) and changed files
            # (an empty file, stored size 0, is in the run it is at the end of)
            pieces, pos = [], 0
            for in_folder, d in files:
                if in_folder != pos:
                    raise Error(f"folder {folder}'s files aren't laid out one after another (file data {d})")
                pos = align(pos + self.entry("datas", d, "<4I")[1], 0x10)
                if d in changes:
                    pieces.append(("new", d) + changes[d])
                elif pieces and pieces[-1][0] == "old":
                    pieces[-1][2] = pos
                    pieces[-1][3].append((in_folder, d))
                else:
                    pieces.append(["old", in_folder, pos, [(in_folder, d)]])
            if pos != comp:
                raise Error(f"folder {folder}'s files don't make up its data")
            pieces += [("new",) + a for a in added]
            base, end, grow = None, None, 0
            for piece in pieces:
                if piece[0] == "old":
                    _, a, b, members = piece
                    where = alias(self.arc.file_section + off + a, b - a, 0x10)
                    base = where if base is None else base
                    for in_folder, d in members:
                        o, stored, size, flags = self.entry("datas", d, "<4I")
                        self.put("datas", d, "<4I", (where + in_folder - a - base) // 4, stored, size, flags)
                    where_end = where + b - a
                else:
                    _, d, stored, size, flags = piece
                    where = place(stored, 0x10)
                    base = where if base is None else base
                    if d < self.base_datas:
                        grow += size - self.entry("datas", d, "<4I")[2]
                    elif folder in stage_folders and res != NO_CHILD:
                        # Linked stage folders count raw payload bytes. Alignment
                        # applies to the stored stream, including its final file.
                        grow += size
                    else:
                        grow += align(size, 0x10)
                    self.put("datas", d, "<4I", (where - base) // 4, len(stored), size, flags)
                    where_end = align(where + len(stored), 0x10)
                if end is not None and where != end:   # (alias and place pad to 0x10, as the chunk is)
                    raise Error(f"folder {folder}: a file isn't where the one before it ends")
                end = where_end
            self.put("folder_offsets", folder, "<QIIIII", base - self.arc.file_section, max(0, decomp + grow),
                     end - base, start, count + len(added), res)

    def _fighter_dirs(self, candidates):
        """Fighter folders that gained payloads, including unshared files.

        Use the destination directory. A transplanted effect lives under
        effect/ on disk but its config can put it in fighter/<kind>/cmn.
        """
        root = hash40("fighter")
        for d in candidates:
            path, _, parent = self.entry("dirs", d, "<3Q")
            if not self.added.get(path >> 40):
                continue
            seen = set()
            parent &= LOW40
            while parent and parent not in seen:
                if parent == root:
                    yield d
                    break
                seen.add(parent)
                p = self.dir_index(parent)
                if p is None:
                    break
                parent = self.entry("dirs", p, "<3Q")[2] & LOW40

    def _extended_fighter_dirs(self):
        return self._fighter_dirs(self.extended_dirs - self.new_dirs.keys())

    def pack_resource_ranges(self):
        """Make sequential and named lookups agree for the PS5 overlay."""
        fighters = set(self._extended_fighter_dirs())
        moved = self._extend_folder_ranges(self.stage_dirs | fighters)
        self._pack_file_links(self.stage_dirs, fighter=False)
        # New costumes have contiguous data slots from commit_files, but
        # it allocates owned links before shared links. Their file order
        # can interleave both. Pack the links without moving their data.
        fresh = set()
        for d in self._fighter_dirs(self.extended_dirs & self.new_dirs.keys()):
            row = self.entry("dirs", d, "<QQQ7I")
            if d in self.based or row[9] & LINK_DIR:
                continue
            _, _, _, first, count, _ = self.entry("folder_offsets", row[0] >> 40, "<QIIIII")
            if first >= self.base_datas and count == row[6] and first + count <= self.count("datas"):
                fresh.add(d)
        self._pack_file_links((fighters & moved) | fresh, fighter=True)

    def _pack_file_links(self, directories, *, fighter):
        """Keep the directory's file-to-data links in the same order as its files.

        An import localized in place points to a new link at the table tail.
        A directory extension also appends links. A per-path lookup follows
        each pointer, but a sequential reader needs a single run. Copy the
        final links after slot relocation, retaining other directories' links
        and the indices of the dependencies they still use.
        """
        for d in sorted(directories):
            directory = self.entry("dirs", d, "<QQQ7I")
            start, count = directory[5:7]
            if count < 2:
                continue
            rows = [self.entry("infos", i, "<4I") for i in range(start, start + count)]
            # Fighter voice banks have a default followed by one link
            # per region. Keep the other locale format and regional stage
            # directories untouched.
            skip = 0x10000 if fighter else REGIONAL_INFO
            if any(flags & skip for _, _, _, flags in rows):
                continue
            runs = [self.arc.regions + 1 if flags & 0x8000 else 1 for _, _, _, flags in rows]
            end = self.count("info_to_datas")
            if any(row[2] + n > end for row, n in zip(rows, runs)):
                raise Error(f"{'fighter' if fighter else 'stage'} directory {d} has an invalid file link")
            if all(rows[j][2] + runs[j] == rows[j+1][2] for j in range(count-1)):
                continue
            for j, (p, ii, td, flags) in enumerate(rows):
                index = self.count("info_to_datas")
                for r in range(runs[j]):
                    link = self.entry("info_to_datas", td + r, "<3I")
                    self.append("info_to_datas", "<3I", *link)
                self.put("infos", start + j, "<4I", p, ii, index, flags)

    def _extend_folder_ranges(self, directories):
        """Publish contiguous data records for extended slot-based folders.

        rebuild_folders places the bytes correctly but newly allocated records
        live at the table tail. Growing the old count in place includes records
        of the *next* folder. Copy metadata only, retaining any shared holes.
        Patch folders use a different index space and are not slot based.
        """
        moves, moved = {}, set()
        for d in sorted(directories):
            directory = self.entry("dirs", d, "<QQQ7I")
            folder = directory[0] >> 40
            extra = self.added.get(folder)
            if not extra or folder in moves:
                continue
            off, size, stored, start, count, dep = self.entry("folder_offsets", folder, "<QIIIII")
            old = count - len(extra)
            if old < 0 or start + old > self.base_datas or count != directory[6]:
                continue
            indices = list(range(start, start + old)) + [data for data, *_ in extra]
            if not self.folder_files().get(folder, set()).issubset(indices):
                continue
            if len(set(indices)) != count:
                continue
            first = self.count("datas")
            moves[folder] = {idx: self.append("datas", "<4I", *self.entry("datas", idx, "<4I"))
                             for idx in indices}
            self.put("folder_offsets", folder, "<QIIIII", off, size, stored, first, count, dep)
            moved.add(d)
        if moves:
            for i, (folder, data, kind) in enumerate(struct.iter_unpack("<3I", self.tabs["info_to_datas"])):
                if folder in moves and data in moves[folder]:
                    self.put("info_to_datas", i, "<3I", folder, moves[folder][data], kind)
            self.owned = None
        return moved

    def add_bgm(self, key, chosen, place):
        """Register both members of a new music stream or leave both out.
        Existing names always use the replacement path, even for a lone file."""
        if not re.fullmatch(r"stream:/sound/bgm/[^/]+\.(?:nus3audio|nus3bank)", key):
            return "stream"
        stem = key.rsplit(".", 1)[0]
        pair = [stem + ext for ext in (".nus3audio", ".nus3bank")]
        for path in pair:
            if len(path.encode()) > 255:
                return "stream_name"
            if self.stream_targets(path):
                continue
            if path not in chosen:
                return "stream_pair"
            src = chosen[path][1]
            with open(src, "rb") as f:
                header = f.read(12)
            tag = b"AUDI" if path.endswith(".nus3audio") else b"BANK"
            if (len(header) != 12 or header[:4] != b"NUS3" or header[8:] != tag
                    or int.from_bytes(header[4:8], "little") + 8 > os.path.getsize(src)):
                return "stream_format"
        with open(chosen[key][1], "rb") as f:
            data = f.read()
        self.new_streams[key] = (len(data), place(self.packed(data), 0x10))
        return None

    def stream_targets(self, path):
        """The stream-data entries of a stream: file (each of its variants), or None."""
        if self.streams is None:
            self.streams = {}
            for i in range(self.arc.tab["stream_entries"][2]):
                full, flags = self.entry("stream_entries", i, "<QI")
                self.streams[full & LOW40] = (full >> 40, flags)
        found = self.streams.get(hash40(path))
        if not found:
            return None
        index, flags = found
        nidx = self.arc.tab["stream_indices"][2]
        out = []
        for r in range((14 if flags & 1 else 5) if flags & 3 else 1):
            if index + r < nidx:
                out.append(self.entry("stream_indices", index + r, "<I")[0])
        return sorted(set(out))


def mod_config(tree, names, *, share_owners=None):
    """The turned-on mods' config.json (ARCropolis'), merged in their order: new-dir-infos,
    new-dir-infos-base, share-to-vanilla, share-to-added, new-dir-files (what a mod adding a costume
    slot has, as the reslotter writes it), unshare-blacklist (paths whose file stays shared)."""
    out = {"new-dir-infos": [], "new-dir-infos-base": {}, "share-to-vanilla": {}, "share-to-added": {}, "new-dir-files": {},
           "unshare-blacklist": [], "new-fighters": {}}
    for name in names:
        path = os.path.join(tree.mods, name, "config.json")
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding="utf-8-sig") as f:
                cfg = json.load(f)
        except (OSError, ValueError) as e:
            raise Error(f"{name}: its config.json can't be read ({e})")
        # Some ARCropolis maps spell the share keys with underscores.
        # Resolve aliases before Table.use_config builds the actual archive, not just during validation.
        if STAGES and os.path.isdir(os.path.join(tree.mods, name, "database")):
            for key in ("share-to-vanilla", "share-to-added", "new-dir-infos", "new-dir-files", "new-dir-infos-base"):
                alias = key.replace("-", "_")
                if alias in cfg:
                    if key in cfg and cfg[alias] != cfg[key]:
                        raise Error(f"{name}: ambiguous {key} entries")
                    cfg[key] = cfg[alias]
        out["new-dir-infos"] += [d for d in cfg.get("new-dir-infos", []) if d not in out["new-dir-infos"]]
        out["unshare-blacklist"] += [p for p in cfg.get("unshare-blacklist", []) if p not in out["unshare-blacklist"]]
        out["new-dir-infos-base"].update(cfg.get("new-dir-infos-base", {}))
        out["new-fighters"].update(cfg.get("new-fighters", {}))   # (OpenSmash's own: {name: donor}, Table.clone_fighter)
        for key in ("share-to-vanilla", "share-to-added", "new-dir-files"):
            for k, v in (cfg.get(key) or {}).items():
                have = out[key].setdefault(k, [])
                items = [v] if isinstance(v, str) else v
                if share_owners is not None and key != "new-dir-files":
                    target = config_hash(k)[0]
                    for item in items:
                        share_owners.setdefault((config_hash(item)[0], target), name)
                have += [x for x in items if x not in have]
    return out


NO_CHILD = 0xFFFFFF
SEARCH_FOLDER = 0x400000   # a search path entry's parent index for a folder (a folder's child folder)


def sorted_hashes(table):
    """Stable by low 40 bits. The high 24 bits carry the original index."""
    if console is not None and hasattr(console, "sort_hashes"):
        return console.sort_hashes(table)
    return b"".join(sorted((table[i:i + 8] for i in range(0, len(table), 8)),
                           key=lambda e: int.from_bytes(e, "little") & LOW40))


class Search:
    """data.arc's search section (the header's sixth field: zstd-compressed as the file table is):
    every path by folder - folders (a lookup by hash, sorted), paths (a lookup by hash, sorted, to a
    place in a list of path indices) - each folder's files and folders a linked list of paths. The
    game lists a folder's files with it (a costume's model: fighter/mario/model/body/c08/), so a
    mod's new paths are added to it as ARCropolis adds them (a new folder made, its parents too).

    A folder: its path (hash40, its index the number of its folders), its parent's (index: the
    number of its files), its name, and its first child (the low 32 bits of the last field, the
    number of children above them). A path: its own (index: the next in its folder's list), its
    folder's (index SEARCH_FOLDER for a folder), its name, its extension."""

    def __init__(self, read, at):
        offset, _decomp, comp, _ = struct.unpack("<4I", read(at, 16))
        s = unzstd(read(at + offset, comp), "data.arc's search section")
        _size, nf, ni, npaths = struct.unpack_from("<QIII", s, 0)
        o = 0x14
        parts = []
        for count, size in ((nf, 8), (nf, 32), (ni, 8), (ni, 4), (npaths, 32)):
            parts.append(bytearray(s[o:o + count * size]))
            o += count * size
        self.folder_lookup, self.folders, self.path_lookup, self.indices, self.paths = parts
        self.folder_at = {v & LOW40: v >> 40 for (v,) in struct.iter_unpack("<Q", self.folder_lookup)}
        self.path_at = {v & LOW40: v >> 40 for (v,) in struct.iter_unpack("<Q", self.path_lookup)}
        self.added = 0

    def add_path(self, entry, h):
        """A path entry at the end of the paths, and its place in the path indices; returns that place."""
        p = len(self.paths) // 32
        self.paths += struct.pack("<4Q", *entry)
        at = len(self.indices) // 4
        self.indices += struct.pack("<I", p)
        self.path_lookup += struct.pack("<Q", h | at << 40)
        self.path_at[h] = at
        return at

    def link(self, folder, entry, h, is_folder):
        """A path first in a folder's list of children; the folder's counts grown."""
        path, parent, name, ext = struct.unpack_from("<4Q", self.folders, folder * 32)
        at = self.add_path((entry[0] | (ext & NO_CHILD) << 40,) + tuple(entry[1:]), h)
        if is_folder:
            path += 1 << 40
        else:
            parent += 1 << 40
        ext = ((ext >> 32) + 1) << 32 | at
        struct.pack_into("<4Q", self.folders, folder * 32, path, parent, name, ext)

    def folder(self, path):
        """The folder of a path ("a/b/c", no slash at the end), made (and its parents) if new."""
        h = hash40(path)
        if h in self.folder_at:
            return self.folder_at[h]
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        f = len(self.folders) // 32
        self.folders += struct.pack("<4Q", h, hash40(parent), hash40(path.rsplit("/", 1)[-1]), NO_CHILD)
        self.folder_lookup += struct.pack("<Q", h | f << 40)
        self.folder_at[h] = f
        if parent:
            self.link(self.folder(parent), (h, hash40(parent) | SEARCH_FOLDER << 40, hash40(path.rsplit("/", 1)[-1]), 0), h, True)
        return f

    def add_file(self, path):
        """A file's path, in its folder (a new path: one the section doesn't have)."""
        h, ext, _parent, name = path_parts(path)
        if h in self.path_at or "/" not in path:
            return
        folder = path.rsplit("/", 1)[0]
        self.link(self.folder(folder), (h, hash40(folder), name, ext), h, False)
        self.added += 1

    def clone_folder(self, h, old, new):
        """The copy of folder `h` (under the text `old`) under `new`, made (and its parents) if new; its
        index, or None (no such folder). Table.clone_fighter: the rest of the path known by hash only."""
        top = h == hash40(old)
        nh = hash40(new) if top else rename_hash(h, old, new)
        if nh in self.folder_at:
            return self.folder_at[nh]
        if top:
            return self.folder(new)
        f = self.folder_at.get(h)
        if f is None:
            return None
        _path, parent, name, _ext = struct.unpack_from("<4Q", self.folders, f * 32)
        parent &= LOW40
        pf = self.clone_folder(parent, old, new)
        if pf is None:
            return None
        np = hash40(new) if parent == hash40(old) else rename_hash(parent, old, new)
        nf = len(self.folders) // 32
        self.folders += struct.pack("<4Q", nh, np, name & LOW40, NO_CHILD)
        self.folder_lookup += struct.pack("<Q", nh | nf << 40)
        self.folder_at[nh] = nf
        self.link(pf, (nh, np | SEARCH_FOLDER << 40, name & LOW40, 0), nh, True)
        return nf

    def add_clone(self, nh, h, old, new):
        """A new fighter's path known by its hash40 only, the copy of the donor's path `h` (clone_folder)."""
        if nh in self.path_at or h not in self.path_at:
            return
        p = struct.unpack_from("<I", self.indices, self.path_at[h] * 4)[0]
        _path, folder, name, ext = struct.unpack_from("<4Q", self.paths, p * 32)
        folder &= LOW40
        f = self.clone_folder(folder, old, new)
        if f is None:
            return
        nfolder = hash40(new) if folder == hash40(old) else rename_hash(folder, old, new)
        self.link(f, (nh, nfolder, name & LOW40, ext & LOW40), nh, False)
        self.added += 1

    def folder_like(self, h, like, at, old, new):
        """The folder of hash40 `h`, made (and its parents) if new from folder `like` - the game's
        one whose path is h's with `old` for the slot `new` at `at` (Table.complete_slots)."""
        if h in self.folder_at:
            return self.folder_at[h]
        f = self.folder_at[like]
        _path, parent, name, _ext = struct.unpack_from("<4Q", self.folders, f * 32)
        parent &= LOW40
        plen = parent >> 32 if parent else -1
        if at < plen:
            parent = reslot2(parent, at, old, new)
            self.folder_like(parent, self.folders_parent(f), at, old, new)
        elif at > plen:
            name = reslot2(name & LOW40, at - plen - 1, old, new)
        nf = len(self.folders) // 32
        self.folders += struct.pack("<4Q", h, parent, name & LOW40, NO_CHILD)
        self.folder_lookup += struct.pack("<Q", h | nf << 40)
        self.folder_at[h] = nf
        if parent:
            self.link(self.folder_at[parent], (h, parent | SEARCH_FOLDER << 40, name & LOW40, 0), h, True)
        return nf

    def folders_parent(self, f):
        return struct.unpack_from("<4Q", self.folders, f * 32)[1] & LOW40

    def add_like(self, h, like, at, old, new):
        """A path known by its hash40 only, made from the game's path `like` (Table.complete_slots)."""
        if h in self.path_at or like not in self.path_at:
            return
        p = struct.unpack_from("<I", self.indices, self.path_at[like] * 4)[0]
        _path, folder, name, ext = struct.unpack_from("<4Q", self.paths, p * 32)
        folder &= LOW40
        flen = folder >> 32
        if at < flen:
            new_folder = reslot2(folder, at, old, new)
            self.folder_like(new_folder, folder, at, old, new)
            folder = new_folder
        else:
            name = reslot2(name & LOW40, at - flen - 1, old, new)
        self.link(self.folder_at[folder], (h, folder, name & LOW40, ext & LOW40), h, False)
        self.added += 1

    def to_bytes(self):
        """The section (uncompressed), its lookups sorted by hash."""
        body = sorted_hashes(self.folder_lookup) + self.folders + sorted_hashes(self.path_lookup) + self.indices + self.paths
        return struct.pack("<QIII", 0x14 + len(body), len(self.folders) // 32, len(self.indices) // 4, len(self.paths) // 32) + body


def align(n, a):
    return (n + a - 1) // a * a


def split_layers(entries, size, overrides):
    """Layer entries (at, src, off) over [0, size) with `overrides` (at, end, src, off) - apart from
    each other - laid on top: one sweep over both, in order."""
    spans = []
    for k, (at, src, off) in enumerate(entries):
        end = entries[k + 1][0] if k + 1 < len(entries) else size
        if at < end:
            spans.append((at, end, src, off))
    overrides = sorted(o for o in overrides if o[0] < o[1])
    out, i = [], 0
    for at, end, src, off in spans:
        pos = at
        while i < len(overrides) and overrides[i][1] <= pos:
            i += 1
        j = i
        while pos < end:
            if j < len(overrides) and overrides[j][0] < end:
                oat, oend = overrides[j][0], overrides[j][1]
                if oat > pos:
                    out.append((pos, src, off if src == LAYER_ZERO else off + (pos - at)))
                pos = max(pos, oend)
                j += 1
            else:
                out.append((pos, src, off if src == LAYER_ZERO else off + (pos - at)))
                pos = end
    out += [(oat, osrc, ooff) for oat, _oend, osrc, ooff in overrides]
    out.sort()
    return out


def pieces(entries, size, a, b, to):
    """Layer overrides that put image bytes [a, b) (as `entries` lay them) at `to` on."""
    out = []
    for k, (at, src, off) in enumerate(entries):
        end = entries[k + 1][0] if k + 1 < len(entries) else size
        lo, hi = max(at, a), min(end, b)
        if lo < hi:
            out.append((to + lo - a, to + hi - a, src, off if src == LAYER_ZERO else off + (lo - at)))
    return out


def apply(tree, log=print):
    """Make romfs.cfg read the turned-on mods (or the game as it is, when none is on)."""
    global ONE_SLOT_PLUGIN
    ONE_SLOT_PLUGIN = os.path.exists(os.path.join(tree.root, "skyline", "plugins", "libone_slot_eff.nro"))
    lines = vanilla_cfg(tree)
    state = tree.load()
    on = [n for n in state["order"] if state["mods"].get(n, {}).get("enabled")]
    prcxml_redirects(tree, on, log)
    if os.path.exists(os.path.join(tree.root, "skyline", "plugins", "libarcropolis.nro")):
        # the real ARCropolis is among the standard plugins: it reads the turned-on mods from
        # sd:/ultimate/mods (runtime/hle_fs.c) as the game loads, so the game keeps its own data
        characters_mod(tree, log)
        hide_shadowed_sources(tree, seen(tree, state), log)
        missing_shares(tree, on, log)
        hdr = hdr_seen(tree)
        shutil.rmtree(os.path.join(tree.mods, HDR_SHARES), ignore_errors=True)
        if hdr:   # (HDR's workspace has HDR's folders only: the costumes they list without shipping get a folder of their own)
            missing_shares(tree, list(hdr), log, HDR_SHARES)
        select_screen_arcropolis(tree, on, log)
        sync_plugins(tree, log)
        shutil.copyfile(tree.vanilla_cfg, tree.cfg)
        write_applied(tree, state, on)
        log(f"{len(on)} mod(s) on: ARCropolis loads them as the game runs (the game's own data stays as it is)"
            + (" - HDR mode: ARCropolis' HDR workspace, HewDraw Remix alone" if hdr_mode(state) else ""))
        return {"mods": on, "files": 0, "skipped": {}}
    if not on:
        sync_plugins(tree, log)
        shutil.copyfile(tree.vanilla_cfg, tree.cfg)
        os.makedirs(tree.work, exist_ok=True)
        with open(os.path.join(tree.work, "applied.json"), "w", encoding="utf-8") as f:
            json.dump({"mods": [], "files": 0, "skipped": {}}, f)
        log("no mod is turned on: the game as it is")
        return {"mods": [], "files": 0, "skipped": {}}
    if lines[0] != "layered":
        raise Error("the game's data isn't read through a layer map here (romfs.cfg): mods need it (run the installer again)")
    image = RomfsImage(tree.vanilla_cfg)
    try:
        result = _apply(tree, image, lines, state, on, log)
    finally:
        close_image(image)
    sync_plugins(tree, log)
    return result


def stage_prepare(table, config, added, stage_files, log):
    """The turned-on mods' database/*.json (added stages) as one checked plan (tools/stage_mods.py), or
    None without any. Anything wrong stops the apply (Error): never a tile that loads another stage."""
    if not stage_files:
        return None
    parsed = []
    try:
        for name, path, src in stage_files:
            with open(src, "rb") as f:
                raw = f.read(stage_mods.MAX_JSON + 1)
            one = stage_mods.parse(raw, f"{name}: {path}")
            if one is None:
                log(f"{name}: {path}: not an added stage (another plugin's database file): left alone")
                continue
            parsed.append((name, path, one))
        if not parsed:
            return None
        plan = stage_mods.combine(parsed)
        stock = []
        for db, field in ((stage_mods.STAGE_DB, "ui_stage_id"), (stage_mods.SERIES_DB, "ui_series_id")):
            targets = table.file_targets(db)
            if not targets:
                raise stage_mods.StageError(f"the game has no {db}")
            stock.append(stage_mods.db_ids(table.original(*targets[0]), field))
        stage_mods.check_stock(plan, *stock)
        new = stage_new_files(table, config, added)
        new_hashes = {stage_mods.hash40(p) for p in new}
        stage_mods.check_assets(plan, lambda p: table.dir_index(stage_mods.hash40(p)) is not None,
                                lambda p: p in new or table.path_index(p) is not None,
                                lambda h, want: (table.dir_index(h) is not None if want == "dir" else
                                                 h in new_hashes or table.path_index_of(h) is not None))
        stage_mods.rows(plan)
        if plan["redirects"] and console is not None and hasattr(console, "progress"):
            import standalone
            stage_mods.verify_resource_rows(plan, os.path.join(standalone.ROOT, "player", "main.reloc.bin"))
    except (OSError, stage_mods.StageError, prc.Error, struct.error) as e:
        raise Error(f"added stages: {e}")
    log(f"stage database: {len(plan['stages'])} added, {len(plan['stock_edits'])} existing tiles edited, "
        f"{len(plan['redirects'])} redirected forms")
    return plan


def stage_new_files(table, config, added):
    """The paths (lower case) this apply gives the game that its table can't find yet (new files go in at
    commit_files): the files the mods added, and config.json's shares whose source is there - share-to-vanilla
    a file of the game's, share-to-added one the mods added. A share given as a bare hash makes no path
    (Table.use_config), and new-dir-files only lists files (one the mod lacks is left out), so neither counts."""
    new = {p.lower() for v in added.values() for p in v}
    added_now = set(new)
    for key in ("share-to-vanilla", "share-to-added"):
        for source, targets in (config or {}).get(key, {}).items():
            sh, sp = config_hash(source)
            there = (table.path_index_of(sh) is not None) if key == "share-to-vanilla" else (sp is not None and sp.lower() in added_now)
            if not there:
                continue
            for target in [targets] if isinstance(targets, str) else targets:
                _th, tp = config_hash(target)
                if tp:
                    new.add(tp.lower())
    return new


def write_stages(tree, plan):
    """<work>/stages.bin (tools/stage_mods.py's format) for a plan; without one, none (a stale one removed)."""
    path = os.path.join(tree.work, "stages.bin")
    if not plan or not plan["redirects"]:
        if os.path.exists(path):
            os.remove(path)
        return
    with open(path + ".tmp", "wb") as f:
        f.write(stage_mods.stages_bin(plan))
    replace_file(path + ".tmp", path)


def plugin_file_callbacks(tree, table, log, *, only=None):
    """Files Skyline plugins change as the game loads them (ARCropolis' file callbacks, which the
    runtime runs when it starts: runtime/hle_skyline.c). For each file listed in
    dump/skyline/callbacks.txt, its bytes as the mods make it go to dump/skyline/arc/<hash>.in; what the
    plugins made of those bytes (<hash>.out, from the last start) goes in the game's data. A .out made
    from other bytes is dropped (tools/skyline.py probe starts the game again and applies)."""
    folder = os.path.join(tree.root, "dump", "skyline", "arc")
    listed = os.path.join(tree.root, "dump", "skyline", "callbacks.txt")
    if not os.path.exists(listed):
        return
    os.makedirs(folder, exist_ok=True)
    with open(listed, encoding="utf-8") as stream:
        requests = stream.readlines()
    for line in requests:
        parts = line.split()
        if not parts:
            continue
        if only is not None and parts[0] not in only:
            continue
        h = int(parts[0], 16)
        p = table.path_index_of(h)
        if p is None:
            log(f"Skyline plugins: a file callback for {h:#012x}, which the game doesn't have: left out")
            continue
        full = table.entry("paths", p, "<Q")[0]
        info = table.entry("info_indices", full >> 40, "<2I")[1]
        _, _, to_data, flags = table.entry("infos", info, "<4I")
        targets = sorted({tuple(table.entry("info_to_datas", to_data + r, "<3I")[:2])
                          for r in (range(1, table.arc.regions + 1) if flags & 0x8000 else (0,))})
        f0, d0 = targets[0]
        if d0 in table.replaced.get(f0, {}):
            stored, _size, dflags = table.replaced[f0][d0]
            if table.packs and hasattr(stored, "location"):
                stored = table.packs.payload(stored)
            data = unzstd(stored, "a modded file") if dflags & 3 else stored
        else:
            data = table.original(f0, d0)
        src, out = os.path.join(folder, f"{h:010x}.in"), os.path.join(folder, f"{h:010x}.out")
        matches = False
        if os.path.exists(src):
            with open(src, "rb") as stream:
                matches = stream.read() == data
        if not matches:
            with open(src, "wb") as f:
                if f.write(data) != len(data):
                    raise OSError("Incomplete plugin callback input")
            if os.path.exists(out):
                os.remove(out)   # (made from other bytes)
        if os.path.exists(out):
            with open(out, "rb") as stream:
                new = stream.read()
            for folder_i, d in targets:
                table.replace(folder_i, d, new)
            log(f"Skyline plugins: {h:#012x} changed by a plugin's file callback ({len(data)} -> {len(new)} bytes)")


CHARACTERS = ".characters"   # (mods/.characters: the plugins' new characters as a mod ARCropolis loads last)
# HewDraw Remix's folders (tools/hdr.py: its three and the motion lists written for them). Once it is installed they are
# always among the folders ARCropolis sees, whatever their switches say: the launcher's HDR mode is an ARCropolis
# workspace of their own (tools/arc_workspace.py), so it changes nothing here and needs no apply or build
HDR_FOLDERS = ("hdr", "hdr-assets", "hdr-stages", "hdr-motion")
HDR_SHARES = ".hdr-shares"   # (missing_shares for HDR's folders alone: in HDR's workspace, where .characters isn't)


def hdr_seen(tree):
    """HDR's folders there are (HDR_FOLDERS), when it is installed (dump/hdr/installed.json); else ()."""
    if not os.path.isfile(os.path.join(tree.root, "dump", "hdr", "installed.json")):
        return ()
    return tuple(m for m in HDR_FOLDERS if os.path.isdir(os.path.join(tree.mods, m)))


def seen(tree, state):
    """The mods folders ARCropolis is shown (dump/skyline/mods.txt), in order: the turned-on ones and HDR's."""
    always = set(hdr_seen(tree))
    return [n for n in state["order"] if n in always or state["mods"].get(n, {}).get("enabled")]


def hdr_mode(state):
    """The launcher's HDR mode is on (ARCropolis' HDR workspace the active one): mods.json's marker."""
    only = state.get("hdr_only")
    return isinstance(only, dict) and bool(only.get("workspace"))


def online_mods(tree, state, on):
    """The mods the game plays with, for applied.json (the online mod set, runtime/net_relay.c): HDR's in HDR mode."""
    return list(hdr_seen(tree)) if hdr_mode(state) else on


def write_applied(tree, state, on):
    os.makedirs(tree.work, exist_ok=True)
    with open(os.path.join(tree.work, "applied.json"), "w", encoding="utf-8") as f:
        json.dump({"mods": online_mods(tree, state, on), "files": 0, "skipped": {}, "arcropolis": True}, f)


def characters_mod(tree, log):
    """With the real ARCropolis: the select-screen entries Skyline plugins add (dump/skyline/csk.json,
    the CSK Collection's API, which runs natively) merged into the game's ui_chara_db / ui_layout_db,
    as files of a mod of their own (mods/.characters, hidden from the menu; the runtime lists it to
    ARCropolis last, runtime/hle_fs.c). The mods' own .prcxml patches go on top, as ARCropolis does."""
    folder = os.path.join(tree.mods, CHARACTERS)
    entries = csk.load(tree.root)
    shutil.rmtree(folder, ignore_errors=True)
    hidden_path = os.path.join(tree.root, "dump", "skyline", "hidden.txt")
    hidden = []   # (mods' own copies of the files made here: the runtime hides them from ARCropolis)
    if not entries:
        open(hidden_path, "w").close()
        return
    state = tree.load()
    on = [n for n in state["order"] if state["mods"].get(n, {}).get("enabled")]
    entries = csk.limit_new(entries, log)
    image = RomfsImage(tree.vanilla_cfg)
    try:
        arc_at = next(o for p, o, s in romfs_entries(image) if p == "data.arc")
        table = Table(Arc(lambda off, n: image.read(arc_at + off, n)))
        for target in csk.targets(entries):
            found = table.file_targets(target)
            if not found:
                continue
            base = table.original(*found[0])
            for name in on:   # (a mod's whole copy of the file: the last one, with the characters added to it)
                for root in find_roots(os.path.join(tree.mods, name)) or [os.path.join(tree.mods, name)]:
                    own = os.path.join(root, *target.split("/"))
                    if os.path.isfile(own):
                        with open(own, "rb") as f:
                            base = f.read()
                        hidden.append(os.path.relpath(own, tree.mods).replace(os.sep, "/"))
            data, notes = csk.apply(base, entries, "ui_layout_db" if target == csk.LAYOUT_DB else "ui_chara_db")
            out = os.path.join(folder, *target.split("/"))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as f:
                f.write(data)
            for note in notes:
                log(f"Skyline plugins: {note}")
    finally:
        close_image(image)
    with open(hidden_path, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(h + "\n" for h in hidden)
    if hidden:
        log("the new characters' select-screen files include these mods' own copies: " + ", ".join(hidden))


def motion_list_text_unreadable(path):
    """Whether ARCropolis' motion_list reader turns down this motion_list.yml: an older format, whose
    motions' flags lack unk_800, unk_1000 and unk_2000 (Knuckles': "list.wait.flags: missing field
    `unk_800`"). One in the current format is the mod's own motion list, often newer than the .bin
    beside it (Electivire's and Zeraora's name their moves' scripts only there)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return False
    flags = len(re.findall(r"^\s*flags:\s*$", text, re.M))
    return any(len(re.findall(rf"^\s*{k}:", text, re.M)) < flags for k in ("unk_800", "unk_1000", "unk_2000"))


COLOR_START = prc.hash40("color_start_index")
UI_CHARA_ID = prc.hash40("ui_chara_id")
CHARA_DB = ("ui", "param", "database", "ui_chara_db.prcxml")


def prcxml_redirects(tree, on, log):
    """The characters the turned-on mods add with their ui_chara_db.prcxml alone - no plugin, so no
    CSK Collection call - on another fighter's extra costumes (Popple: Mario's c24-c31, its
    color_start_index 24), into dump/skyline/prcxml_redirects.txt, a line each: the ui_chara hash40
    and its first costume. runtime/hle_skyline.c adds them to the characters it redirects, as the
    CSK Collection does on the console; without it such a character played its fighter's c00."""
    found = {}
    for name in on:
        for root in find_roots(os.path.join(tree.mods, name)) or [os.path.join(tree.mods, name)]:
            path = os.path.join(root, *CHARA_DB)
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "rb") as f:
                    kind, db = prc.read_xml(f.read())
            except (prc.Error, ET.ParseError, ValueError) as e:
                log(f"{name}: its {'/'.join(CHARA_DB)} could not be read ({e}): its characters keep costume 0")
                continue
            if kind != prc.STRUCT:
                continue
            for _key, (list_kind, entries) in db:
                if list_kind != prc.LIST:
                    continue
                for entry_kind, entry in entries:
                    if entry_kind != prc.STRUCT:
                        continue
                    fields = dict(entry)
                    chara, start = fields.get(UI_CHARA_ID, (None, 0))[1], fields.get(COLOR_START, (None, 0))[1]
                    if chara and start:
                        found[chara] = start
    path = os.path.join(tree.root, "dump", "skyline", "prcxml_redirects.txt")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(f"{chara:#x} {start}\n" for chara, start in found.items())
    if found:
        log(f"{len(found)} character(s) of .prcxml files on their own costumes (prcxml_redirects.txt)")


def hide_shadowed_sources(tree, on, log):
    """A mod that ships a file both whole and as ARCropolis' text source next to it - Knuckles'
    fighter/sonic/motion/body/c120/motion_list.bin and motion_list.yml - has ARCropolis build the
    file from the text, and a .yml of an older format than this ARCropolis reads (missing a field)
    then left the file unloaded and the match crashed. For such a .yml the whole file is what the
    mod's author tested: it is added to dump/skyline/hidden.txt (runtime/hle_fs.c hides it from
    ARCropolis). A .yml ARCropolis reads stays, as on the console: it is the motion list the mod uses."""
    hidden_path = os.path.join(tree.root, "dump", "skyline", "hidden.txt")
    shadowed = []
    for name in on:
        for root in find_roots(os.path.join(tree.mods, name)) or [os.path.join(tree.mods, name)]:
            for dp, _dirs, files in os.walk(root):
                lower = {f.lower() for f in files}
                for f in files:
                    stem, ext = os.path.splitext(f)
                    if (f.lower() == "motion_list.yml" and (stem + ".bin").lower() in lower
                            and motion_list_text_unreadable(os.path.join(dp, f))):
                        shadowed.append(os.path.relpath(os.path.join(dp, f), tree.mods).replace(os.sep, "/"))
    if not shadowed:
        return
    with open(hidden_path, "a", encoding="utf-8", newline="\n") as f:
        f.writelines(h + "\n" for h in shadowed)
    log(f"{len(shadowed)} text source(s) left to the whole file beside them (ARCropolis would build that "
        "file from the text): " + ", ".join(shadowed[:5]) + (" ..." if len(shadowed) > 5 else ""))


ARRANGEMENT = ("ui", "param", "menu", "chara_icon_arrangement.prc")
GAME_ROOM = 4   # new fighters the game's own select screen has room for (91 tiles, the game's fighters fill 87)


def new_characters(tree, names):
    """([mods among `names` whose plugin adds a select-screen entry (the CSK Collection's API)],
    whether one of them gives the select screen a bigger arrangement)."""
    new, arranged = [], False
    for name in names:
        for root in find_roots(os.path.join(tree.mods, name)) or [os.path.join(tree.mods, name)]:
            arranged |= os.path.isfile(os.path.join(root, *ARRANGEMENT))
            nro = os.path.join(root, "plugin.nro")
            if os.path.isfile(nro) and name not in new:
                with open(nro, "rb") as f:
                    if b"add_chara_db_entry_info" in f.read():
                        new.append(name)
    return new, arranged


def select_screen_count(tree, on):
    """(how many fighters the turned-on mods add to the select screen, whether one of them brings its
    own arrangement): the entries Skyline plugins add (dump/skyline/csk.json; before the game's first
    start with them, one a plugin) and OpenSmash's own new fighters (config.json's new-fighters)."""
    new, arranged = new_characters(tree, on)
    entries = [e for e in csk.load(tree.root) if e.get("kind") == "ui_chara_db"]
    return (len(entries) if entries else len(new)) + len(mod_config(tree, on)["new-fighters"]), arranged


def _visible_roster(data):
    """Count one slot per fighter. Some large rosters share display order 127."""
    kind, root = prc.read(data)
    if kind != prc.STRUCT:
        raise prc.Error("no character database")
    kind, rows = dict(root).get(csk.DB_ROOT, (None, None))
    if kind != prc.LIST:
        raise prc.Error("no character list")
    order, boss = prc.hash40("disp_order"), prc.hash40("is_boss")
    result = set()
    for row_kind, row in rows:
        if row_kind != prc.STRUCT:
            continue
        fields = dict(row)
        chara = fields.get(UI_CHARA_ID, (None, 0))[1]
        position = fields.get(order, (None, -1))[1]
        if chara and 0 <= position < 255 and not fields.get(boss, (None, False))[1]:
            result.add(chara)
    return result


def roster_additions(table, chosen, patches, regional, entries):
    """Measure the winning SSU database including its patches and CSK edits."""
    key = csk.CHARA_DB
    whole = regional.get(key, {}).get(GAME_REGION) or chosen.get(key)
    edits = [(path, src) for path, src, _name, region in patches.get(key, ())
             if src and region in (None, GAME_REGION)]
    if not whole and not edits:
        return 0
    targets = table.file_targets(key)
    if not targets:
        return 0
    stock = table.original(*targets[0])
    data = stock
    if whole:
        with open(whole[1], "rb") as f:
            data = f.read()
    for path, src in edits:
        with open(src, "rb") as f:
            patch = f.read()
        try:
            data = prc.patch_bytes(data, patch, xml=path.lower().endswith("xml"))
        except (prc.Error, ValueError, struct.error, ET.ParseError):
            # The merger below skips these patches and records them in its report.
            continue
    try:
        if any(entry.get("kind") == "ui_chara_db" for entry in entries):
            data, _notes = csk.apply(data, entries, "ui_chara_db")
        return len(_visible_roster(data) - _visible_roster(stock))
    except (prc.Error, ValueError, IndexError, KeyError, TypeError, struct.error, RecursionError) as exc:
        raise Error("Cannot read the mod's character roster. Previous selection kept.") from exc


def select_screen(tree, on, table, folder, log, *, roster_extra=0):
    """The select screen for as many fighters as the mods add (tools/css_layout.py): the game's holds 91
    tiles and its own fighters fill 87, so past 4 new fighters its layout and table are made again for
    91 + their number of tiles, smaller tiles the more there are, into `folder` (the game's layout, or a
    turned-on mod's own copy of it, as the base; kept in dump/mods/select_screen and made again when
    what it is made from changes). runtime/hle_select_screen.c hides the tiles past 91 the rows
    do not use. Nothing is made when a mod brings its own arrangement (it is used as it is) or the
    game's screen has room. [(data.arc path, file)] of the files made."""
    import css_layout
    extra, arranged = select_screen_count(tree, on)
    # Plugin entries may be identical to fighters already in the database.
    extra = max(extra, roster_extra)
    paths = [css_layout.LAYOUT, css_layout.ARRANGEMENT]
    if extra <= GAME_ROOM or arranged:
        if arranged and extra > GAME_ROOM:
            log(f"{extra} new fighters: a mod's own select screen arrangement is used")
        shutil.rmtree(folder, ignore_errors=True)
        return []
    tiles = min(css_layout.GAME_TILES + extra, css_layout.MAX_TILES)
    base = None
    for name in on:   # (a mod's own copy of the screen's layout - a theme -: the last one, as it would win)
        for root in find_roots(os.path.join(tree.mods, name)) or [os.path.join(tree.mods, name)]:
            own = os.path.join(root, *css_layout.LAYOUT.split("/"))
            if os.path.isfile(own):
                base = own
    if base:
        with open(base, "rb") as f:
            layout = f.read()
    else:
        layout = table.original(*table.file_targets(css_layout.LAYOUT)[0])
    arrangement = table.original(*table.file_targets(css_layout.ARRANGEMENT)[0])
    identity = layout + arrangement + str((tiles, css_layout.VERSION)).encode()
    key = console.sha256(identity).hex() if console else hashlib.sha1(identity).hexdigest()
    stamp = os.path.join(folder, "made.txt")
    files = [(p, os.path.join(folder, *p.split("/"))) for p in paths]
    try:
        with open(stamp, encoding="utf-8") as f:
            same = f.read().strip() == key and all(os.path.isfile(src) for _p, src in files)
    except OSError:
        same = False
    if not same:
        shutil.rmtree(folder, ignore_errors=True)
        css_layout.write_mod(folder, tiles, layout, arrangement)
        with open(stamp, "w", encoding="utf-8") as f:
            f.write(key + "\n")
    log(f"{extra} new fighters: the select screen made for {tiles} tiles" + (f" (on {os.path.relpath(base, tree.mods)})" if base else ""))
    return files


def select_screen_arcropolis(tree, on, log):
    """select_screen with the real ARCropolis: the files go in mods/.characters, which it loads last
    (characters_mod), and the mods' own copies of the layout are hidden from it (dump/skyline/hidden.txt)."""
    image = RomfsImage(tree.vanilla_cfg)
    try:
        arc_at = next(o for p, o, s in romfs_entries(image) if p == "data.arc")
        table = Table(Arc(lambda off, n: image.read(arc_at + off, n)))
        made = select_screen(tree, on, table, os.path.join(tree.work, "select_screen"), log)
    finally:
        close_image(image)
    if not made:
        return
    top = os.path.join(tree.mods, CHARACTERS)
    for path, src in made:   # (from the folder of its own into .characters itself, where ARCropolis reads)
        out = os.path.join(top, *path.split("/"))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copyfile(src, out)
    hidden_path = os.path.join(tree.root, "dump", "skyline", "hidden.txt")
    try:
        with open(hidden_path, encoding="utf-8") as f:
            hidden = [l.strip() for l in f if l.strip()]
    except OSError:
        hidden = []
    for name in on:
        for root in find_roots(os.path.join(tree.mods, name)) or [os.path.join(tree.mods, name)]:
            for path, _src in made:
                own = os.path.join(root, *path.split("/"))
                rel = os.path.relpath(own, tree.mods).replace(os.sep, "/")
                if os.path.isfile(own) and rel not in hidden:
                    hidden.append(rel)
    os.makedirs(os.path.dirname(hidden_path), exist_ok=True)
    with open(hidden_path, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(h + "\n" for h in hidden)


def missing_shares(tree, on, log, into=CHARACTERS):
    """With the real ARCropolis: files a mod's config.json lists as a new costume's (new-dir-files) that
    the mod doesn't ship and nothing shares to it (Sans' c120 lists Palutena's wings and portal and
    ships neither: their weapons' set-up then reads a model that never loaded, a crash). Each is shared
    from the game's own file of the base costume (c00), in mods/.characters/config.json."""
    shares, found = {}, 0
    image = RomfsImage(tree.vanilla_cfg)
    try:
        arc_at = next(o for p, o, s in romfs_entries(image) if p == "data.arc")
        game = Arc(lambda off, n: image.read(arc_at + off, n))
        for name in on:
            for root in find_roots(os.path.join(tree.mods, name)) or [os.path.join(tree.mods, name)]:
                try:
                    with open(os.path.join(root, "config.json"), encoding="utf-8-sig") as f:
                        cfg = json.load(f)
                except (OSError, ValueError):
                    continue
                if not isinstance(cfg, dict) or not isinstance(cfg.get("new-dir-files"), dict):
                    continue
                shared = {t for key in ("share-to-vanilla", "share-to-added")
                          for v in (cfg.get(key) or {}).values() for t in (v if isinstance(v, list) else [v])}
                for files in cfg["new-dir-files"].values():
                    for path in files if isinstance(files, list) else []:
                        if path in shared or os.path.isfile(os.path.join(root, *path.split("/"))):
                            continue
                        m = SLOT_FILE.search(path)
                        source = path[:m.start()] + "/c00/" + path[m.end():] if m and int(m.group(1)) >= 8 else None
                        if source and game.locate(source) is not None and path not in shares.setdefault(source, []):
                            shares[source].append(path)
                            found += 1
    finally:
        close_image(image)
    if not found:
        return
    folder = os.path.join(tree.mods, into)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"share-to-vanilla": {s: t for s, t in shares.items() if t}}, f, indent=1)
    log(f"{found} file(s) mods list for new costumes without shipping them: the game's own (c00) used")


def sync_plugins(tree, log):
    """The turned-on mods' Skyline plugins, recompiled and listed for the game to load (tools/skyline.py).
    Each plugin.nro is also compiled into build/plugins/<name>.dll here, so adding a mod or
    downloading one makes the DLL. The game is not linked."""
    try:
        import skyline
        skyline.sync(tree.root, log)
        skyline.cache_mod_plugins(tree.root, skyline.build_jobs(), log, quiet=True)
    except (Exception, SystemExit) as e:   # (the mods' files are applied either way)
        log(f"Skyline plugins: not updated: {e}")


def _overlay_extents(base, meta_at, arc_at, start, end, src, head, aliases, compact):
    """Map the logical extension to consecutive writes and unchanged base spans."""
    spans = []
    pos, physical = start, head
    for alias in sorted(aliases):
        where, original, n = alias[:3]
        boundary = arc_at + where
        if boundary < pos or n < 0 or boundary + n > end:
            raise Error("Invalid mod folder span")
        if boundary > pos:
            spans.append((pos, boundary, src, physical))
            physical += boundary - pos
        if len(alias) == 4:
            # Consecutive resources in the same immutable pack read in one I/O.
            source = alias[3]
            if (spans and spans[-1][1] == boundary and spans[-1][2] == source and
                    spans[-1][3] + boundary - spans[-1][0] == original):
                first, _, _, offset = spans.pop()
                spans.append((first, boundary+n, source, offset))
            else:
                spans.append((boundary, boundary+n, source, original))
        else:
            spans += pieces(base, meta_at, arc_at + original, arc_at + original + n, boundary)
        pos = boundary + n
        if not compact:
            physical += n
    if pos < end:
        spans.append((pos, end, src, physical))
    return spans, physical + end - pos


def _apply(tree, image, lines, state, on, log, open_image=RomfsImage, *, progress=None, compact_overlay=False):
    # Report phases without filenames or mod paths. Buffered write time is a
    # subset of these phases, not a measurement of the drive's throughput.
    phase_start = time.monotonic_ns()
    write_ns = payload_bytes = 0

    def completed_phase(phase):
        nonlocal phase_start
        if compact_overlay:
            now = time.monotonic_ns()
            log("Mod apply phase %s: %d ms" % (phase, (now-phase_start)//1000000))
            phase_start = now

    def tracked(stage, items):
        if not progress or not items:
            yield from items
            return
        count = len(items)
        step = max(1, count // 100)
        for i, item in enumerate(items):
            if i % step == 0:
                progress(stage, i, count)
            yield item
        progress(stage, count, count)

    if progress:
        progress("Reading game files")
    t0 = time.time()
    size, entries = read_layers(lines[1])
    sources = lines[2:]
    if len(sources) >= 8:
        raise Error("romfs.cfg already has 8 sources")
    rhdr = list(struct.unpack("<10Q", image.read(0, 0x50)))
    arc_at, arc_size = next((o, s) for p, o, s in romfs_entries(image) if p == "data.arc")
    meta_at = rhdr[1]
    if arc_at + arc_size > meta_at or rhdr[3] < meta_at or rhdr[5] < meta_at or rhdr[7] < meta_at or rhdr[7] + rhdr[8] > size:
        raise Error("the game's RomFS isn't laid out as expected (data.arc last, its tables after it)")
    arc = Arc(lambda off, n: image.read(arc_at + off, n))
    log("reading the game's file table")
    table = Table(arc)
    packs = getattr(tree, "packs", None) if compact_overlay else None
    if packs is not None:
        if len(sources) != 1:
            raise Error("Shared mod packs require a single base image")
        table.packs = packs
    share_owners = {} if compact_overlay else None
    config = mod_config(tree, on, share_owners=share_owners)
    table.use_config(config)
    if config["new-fighters"]:   # (OpenSmash's own fighters under their own names: Table.clone_fighter)
        all_paths = sorted({p for n in on for p, _src in mod_files(os.path.join(tree.mods, n))})
        for fighter, donor in sorted(config["new-fighters"].items()):
            log(f"new fighter {fighter}: made of {donor}'s directories")
            table.clone_fighter(fighter.lower(), donor.lower(), all_paths, (arc.read, arc.header[5]))

    # every file the turned-on mods hold (a later mod wins), sorted into kinds; patches, every mod's
    # in order, by the file they patch
    chosen = {}
    patches = {}
    regional = {}   # path -> {region: (path, file, mod)}: whole files for one region (a later mod wins)
    stage_files = []   # (mod, path, file): database/*.json, read by stage_prepare (STAGES only)
    # Compact per-folder results. Never put filenames or exception text in the reason codes.
    outcomes = {name: {} for name in on}
    announcer_digests = {}
    linked_clips = set()
    earlier = {}  # full replacements only. Keep the last source as the single physical winner.

    def count_result(name, event):
        if name in outcomes:
            counts = outcomes[name]
            counts[event] = counts.get(event, 0) + 1

    def skip(name, path, reason):
        skipped.setdefault(name, []).append(path)
        count_result(name, reason)

    for name in on:
        for plugin in plugins(os.path.join(tree.mods, name)):
            log(f"{name}: {plugin} is a Skyline code plugin (a moveset, a new character...): recompiled into the game "
                "(tools/skyline.py)")
        for path, src in mod_files(os.path.join(tree.mods, name)):
            count_result(name, "resources")
            if STAGES and stage_mods.is_database(path):
                stage_files.append((name, path, src))
                continue
            base, region = strip_region(path)
            stem, ext = os.path.splitext(base)
            if ext.lower() in PATCHES:
                patches.setdefault((stem + PATCHES[ext.lower()]).lower(), []).append((path, src, name, region))
            elif region:   # (a whole file for one region: msg_name+us_en.msbt)
                previous = regional.get(base.lower(), {}).get(region)
                if previous and compact_overlay:
                    earlier.setdefault((base.lower(), region), []).append(previous)
                regional.setdefault(base.lower(), {})[region] = (path, src, name)
            else:
                if compact_overlay and path.lower() in chosen:
                    earlier.setdefault((path.lower(), ""), []).append(chosen[path.lower()])
                chosen[path.lower()] = (path, src, name)
    # A full roster replacement can add many visible fighters without a plugin.
    # An explicit arrangement (including a 91+ layout pack) owns its own grid.
    csk_entries = getattr(tree, "ps5_registrations", None) if compact_overlay else None
    if csk_entries is None:
        csk_entries = csk.load(tree.root)
    roster_extra = 0
    if compact_overlay and "/".join(ARRANGEMENT) not in chosen:
        roster_extra = roster_additions(table, chosen, patches, regional, csk_entries)
    for path, src in select_screen(tree, on, table, os.path.join(tree.work, "select_screen"), log,
                                   roster_extra=roster_extra):
        chosen[path.lower()] = (path, src, "the select screen")
    # the characters plugins add to the select screen (the CSK Collection's API: dump/skyline/csk.json)
    for target in csk.targets(csk_entries):
        patches.setdefault(target, []).append(("csk.json", None, "Skyline plugins", None))
    os.makedirs(tree.work, exist_ok=True)
    overlay_path = os.path.join(tree.work, "overlay.bin")
    tmp_path = overlay_path + ".tmp"
    skipped = {}
    added = {}
    merged = {}
    changed = 0
    unshared = 0
    reshared = 0   # sound banks kept the mod's for one costume by giving the others the game's (Table.reshare)
    kept_shared = {}   # mod -> paths it changes for every costume sharing them (Table.unshare)
    wanted = {hash40(path): src for path, src, _name in chosen.values()}

    def same_file(a, b):
        return a == b or filecmp.cmp(a, b, shallow=False)
    completed_phase("index")
    HEAD = 0x100   # overlay: [0, 0x50) the RomFS header, [0x50, 0x88) data.arc's, from HEAD data.arc's new bytes
    grow_at = align(arc_size, 0x10)   # data.arc's new bytes start here (data.arc offsets)
    with open(tmp_path, "wb", buffering=2 * 1024 * 1024 if compact_overlay else -1) as out:
        if not compact_overlay:
            make_sparse(out)
        out.write(b"\0" * HEAD)
        out.write(b"\0" * (grow_at - arc_size))
        at = grow_at

        def place(data, a, *, index=False):
            nonlocal at, write_ns, payload_bytes
            pad = align(at, a) - at
            if compact_overlay:
                started = time.monotonic_ns()
            out.write(b"\0" * pad)
            at += pad
            where = at
            if packs is not None and hasattr(data, "location"):
                layer, offset = packs.place(data, separate=index)
                # Keep the last index's real end in the archive header. Any
                # padding after it belongs to the enclosing file system.
                size = len(data) if index else align(len(data), 16)
                aliases.append((where, offset, size, layer))
                at += size
                return where
            out.write(data)
            if compact_overlay:
                write_ns += time.monotonic_ns() - started
                payload_bytes += len(data)
            at += len(data)
            return where

        aliases = []   # (data.arc offset, the original's data.arc offset, size): read from the game's own files

        def alias(original, size, a):
            nonlocal at
            pad = align(at, a) - at
            out.write(b"\0" * pad)
            at += pad
            where = at
            # Keep the game's logical layout. On PS5 the layer map reads
            # unchanged bytes from the base and the file needs no holes.
            if not compact_overlay:
                out.seek(size, os.SEEK_CUR)
            at += size
            aliases.append((where, original, size))
            return where

        # (first, the paths that would be unshared: see Table.unshare)
        candidates = []
        for key in tracked("Checking shared files", sorted(chosen)):
            path, src, name = chosen[key]
            if path.startswith("stream:/") or table.file_targets(path) is None:
                continue
            sharers = table.sharers(path) or []
            if any(h not in wanted or not same_file(wanted[h], src) for h in sharers):
                candidates.append((path, name))
        table.note_unshare_candidates(candidates)
        for key in tracked("Applying mod files", sorted(chosen)):
            path, src, name = chosen[key]
            if path.startswith("stream:/"):
                targets = table.stream_targets(path)
                if not targets:
                    why = table.add_bgm(key, chosen, place)
                    if why:
                        skip(name, path, why)
                    else:
                        added.setdefault(name, []).append(path)
                        changed += 1
                    continue
                with open(src, "rb") as f:
                    data = f.read()
                where = place(table.packed(data), 0x10)
                for d in targets:
                    table.put("stream_datas", d, "<QQ", len(data), where)
                changed += 1
                continue
            targets = table.file_targets(path)
            with open(src, "rb") as f:
                data = f.read()
            if targets is None and ONE_SLOT_EFFECT.match(path) and not ONE_SLOT_PLUGIN:
                skip(name, path, "effects")
                log(f"{name}: {path.rsplit('/', 1)[1]} left out: one-slot effects need the One Slot Effects plugin "
                    "- this costume uses the fighter's own effects")
                continue
            if targets is None:   # a file the game doesn't have: added to its folder's directory
                why = table.add_file(path, data)
                if why:
                    skip(name, path, "folder")
                    log(f"{name}: {path} not added: {why}")
                else:
                    added.setdefault(name, []).append(path)
                continue
            # (a data entry of size 0 is a costume slot reusing another's file: the game sizes the
            # file's buffer from that other one, so new bytes here overrun it - left as it is)
            targets = [(f, d) for f, d in targets if table.entry("datas", d, "<4I")[2]]
            if not targets:
                skip(name, path, "empty_slot")
                continue
            if compact_overlay and path.lower().startswith("stage/") and table.stage_replacement(path, data):
                unshared += 1
                changed += 1
                continue
            # a file other paths share: the mod's for this path only (unless the mods give every one
            # of them the same file)
            kept = len(table.kept_shared)
            if any(h not in wanted or not same_file(wanted[h], src) for h in table.sharers(path)) and table.unshare(path, data):
                unshared += 1
                changed += 1
                continue
            if len(table.kept_shared) > kept and path.lower().startswith("sound/"):
                n = table.reshare(path, wanted)
                if n:   # (the other costumes keep the game's sounds; the shared bank takes the mod's, below)
                    table.kept_shared.pop()
                    reshared += 1
                    log(f"{name}: {path}: {n} other costume{'s' if n > 1 else ''} sharing it made {'their' if n > 1 else 'its'} own "
                        "with the game's file, so the mod's is this costume's only")
            if len(table.kept_shared) > kept:
                kept_shared.setdefault(name, []).append(path)
            for folder, d in targets:
                table.replace(folder, d, data, stage=compact_overlay and path.lower().startswith(STAGE_PATHS))
            changed += 1
        # added stages (database/*.json): checked against the game's databases and the files now in the
        # table, else the whole apply stops (no tile without its stage, no stage without its tile)
        stage_plan = stage_prepare(table, config, added, stage_files, log) if STAGES else None
        if stage_plan:
            patches.setdefault(stage_mods.STAGE_DB, []).append((STAGE_MARK, None, "added stages", None))
            if stage_plan["series"]:
                patches.setdefault(stage_mods.SERIES_DB, []).append((STAGE_MARK, None, "added stages", None))
        # patches, and whole files for one region, by the file they are for: each data entry (a regional
        # file: each region's own text) gets the patches for every region or for its own, over the mod's
        # whole file for its region, else the mod's whole file, else the game's own
        for key in tracked("Merging patches", sorted(set(patches) | set(regional))):
            plist = patches.get(key, [])
            whole = chosen.get(key)
            mine = regional.get(key, {})
            targets = [(f, d, rs) for f, d, rs in table.region_targets(whole[0] if whole else key)
                       if table.entry("datas", d, "<4I")[2]]
            if not targets:
                if any(p[0] == STAGE_MARK for p in plist):
                    raise Error(f"Missing stage database target: {key}")
                for path, _src, name, _region in plist:
                    skip(name, path, "target")
                    log(f"{name}: {path} not merged: the game has no {key}")
                for path, _src, name in mine.values():
                    skip(name, path, "target")
                    log(f"{name}: {path} left out: the game has no {key}")
                continue
            if whole:
                with open(whole[1], "rb") as f:
                    whole_data = f.read()
            used = set()   # (a region's file or a patch that went into some data entry)
            failed = set()
            for folder, d, regions in targets:
                rs = regions or {GAME_REGION}   # (a file with one text for all: the game's region's)
                own = next((mine[r] for r in sorted(rs) if r in mine), None)
                todo = [e for e in plist if e[3] is None or e[3] in rs]
                if not own and not todo:
                    continue
                if own:
                    with open(own[1], "rb") as f:
                        data = f.read()
                    used.add((own[2], own[0]))
                else:
                    data = whole_data if whole else table.original(folder, d)
                for path, src, name, _region in todo:
                    if src is None and path == STAGE_MARK:   # (added stages: tools/stage_mods.py)
                        try:
                            data = stage_mods.apply_db(data, stage_plan, "stage" if key == stage_mods.STAGE_DB else "series")
                        except (stage_mods.StageError, prc.Error, ValueError, KeyError, struct.error) as e:
                            raise Error(f"added stages can't be put into {key}: {e}")
                        continue
                    if src is None:   # (csk.json: the plugins' characters)
                        try:
                            data, notes = csk.apply(data, csk_entries, "ui_layout_db" if key == csk.LAYOUT_DB else "ui_chara_db")
                        except (prc.Error, ValueError, KeyError, struct.error) as e:
                            raise Error(f"the Skyline plugins' characters can't be merged into {key}: {e}")
                        for note in notes:
                            log(f"Skyline plugins: {note}")
                        continue
                    if path in failed:
                        continue
                    with open(src, "rb") as f:
                        patch = f.read()
                    try:
                        if path.lower().endswith(".xmsbt"):
                            data = msbt.patch_bytes(data, patch)
                        else:
                            data = prc.patch_bytes(data, patch, xml=path.lower().endswith("xml"))
                        used.add((name, path))
                    except (msbt.Error, prc.Error, ValueError, struct.error, ET.ParseError) as e:
                        # one patch that can't be merged is left out, the others still go in (as
                        # ARCropolis leaves out a patch it can't read): before, it stopped the whole apply
                        # (seen: a mod's ui_series_db.prcx against another mod's whole ui_series_db.prc)
                        failed.add((name, path))
                        log(f"{name}: {path} left out: it can't be merged into {key}: {e}")
                table.replace(folder, d, data)
            for path, _src, name, _region in plist:
                if (name, path) in used:
                    merged.setdefault(name, []).append(path)
                if (name, path) in failed:
                    skip(name, path, "merge")
                elif (name, path) not in used and _src is not None:
                    skip(name, path, "region")
                    log(f"{name}: {path} left out: the game reads the {GAME_REGION} text of {key}")
            for path, _src, name in mine.values():
                if (name, path) in used:
                    changed += 1
                else:
                    skip(name, path, "region")
                    log(f"{name}: {path} left out: the game reads the {GAME_REGION} text of {key}")
        plugin_file_callbacks(tree, table, log)
        if compact_overlay:
            import announcer_check
            import mod_packs
            try:
                banks, calls = announcer_check.merge(table, chosen, csk_entries, on, log)
            except (ValueError, KeyError, IndexError, struct.error, SystemExit):
                # A custom bank can have its own layout. Retain the original
                # three tables and report the unlinked clips in the audit.
                log("Announcer merge unavailable")
            else:
                announcer_digests = {k: mod_packs.digest(v) for k, v in banks.items()}
                del banks
                for path, _src, name in calls:
                    linked_clips.add(path.lower())
                    merged.setdefault(name, []).append(path)
                    # A legacy vc_narration clip is an input to the bank.
                    # It does not need its own directory in the game's archive.
                    if path in skipped.get(name, ()) and outcomes[name].get("folder"):
                        skipped[name].remove(path)
                        outcomes[name]["folder"] -= 1
                        if not skipped[name]:
                            del skipped[name]
                        if not outcomes[name]["folder"]:
                            del outcomes[name]["folder"]
                changed += len(announcer_digests)
            try:
                announcer_check.inspect(table, chosen, csk_entries, count_result, log)
            except (Exception, SystemExit):
                # A third-party resource reader can also raise its own error.
                # This optional diagnostic must not invalidate the overlay.
                log("Announcer index check unavailable")
        if table.kept_shared:
            log(f"{len(table.kept_shared)} file{'s' if len(table.kept_shared) > 1 else ''} kept shared with the fighter's other "
                "costumes (made a costume's own, they'd stop those costumes' matches loading): the mod's version shows on "
                "every costume that shares it - " + ", ".join(table.kept_shared[:3]) + (" ..." if len(table.kept_shared) > 3 else ""))
        completed_phase("resources")
        if progress:
            progress("Building the file table")
        log(f"building the file table ({sum(len(v) for v in table.new_files.values())} new files)")
        table.commit_files(progress=progress)
        if share_owners:
            for pair in table.missing_shares:
                count_result(share_owners.get(pair), "unresolved_share")
            share_owners.clear()
        unlisted = [n for n in table.notes if n.endswith("listed in a new directory, but the mod doesn't have it")]
        for note in table.notes:
            if note not in unlisted:
                log(f"config.json: {note}")
        if unlisted:   # (a reslotter's config often lists files the mod leaves out: harmless)
            log(f"config.json lists {len(unlisted)} file{'s' if len(unlisted) > 1 else ''} its mod doesn't have (left out)")
        log(f"laying out the changed folders ({len(set(table.replaced) | set(table.added))})")
        completed_phase("packing")
        table.rebuild_folders(alias, place, progress=progress)
        completed_phase("folders")
        if compact_overlay:
            table.pack_resource_ranges()

        def index_bytes(raw):
            z = zstd_compress(raw)
            return struct.pack("<4I", 0x10, len(raw), len(z), align(len(z), 4)) + z

        def place_index(raw):
            encoded = packs.encode(raw, "index", index_bytes) if packs else index_bytes(raw)
            return place(encoded, 0x10, index=True)

        # the table (and the search section, with the new paths), then data.arc's new end
        hdr = list(arc.header)
        if table.path_names or table.like_paths or table.clone_paths:
            if progress:
                progress("Reading the search index")
            search = table.search or Search(arc.read, arc.header[5])
            for nh, h, old, new in table.clone_dirs:   # (a new fighter's directories that are folders here too)
                if h in search.folder_at:
                    search.clone_folder(h, old, new)
            for clone in table.clone_paths:
                search.add_clone(*clone)
            for path in table.path_names:
                search.add_file(path)
            for like in table.like_paths:
                search.add_like(*like)
            if progress:
                progress("Sorting the search index")
            t = search.to_bytes()
            hdr[5] = place_index(t)
        if progress:
            progress("Writing the file table")
        log("writing the new file table")
        t = table.to_bytes()
        if progress:
            progress("Compressing the file table")
        table_at = place_index(t)
        new_arc_size = at
        hdr[4] = table_at

        # the RomFS's tables after data.arc's new end, data.arc's size in them
        new_meta_at = align(arc_at + new_arc_size, 0x10)
        out.write(b"\0" * (new_meta_at - (arc_at + new_arc_size)))
        meta = bytearray(image.read(meta_at, size - meta_at))
        fmo, fms = rhdr[7] - meta_at, rhdr[8]
        o, found = fmo, False
        while o < fmo + fms:
            _p, _s, foff, fsize, _h, nlen = struct.unpack_from("<IIQQII", meta, o)
            if meta[o + 0x20:o + 0x20 + nlen] == b"data.arc":
                struct.pack_into("<Q", meta, o + 0x10, new_arc_size)
                found = True
                break
            o += 0x20 + align(nlen, 4)
        if not found:
            raise Error("data.arc's entry isn't in the RomFS's file table")
        meta_in_overlay = out.tell()
        out.write(meta)
        delta = new_meta_at - meta_at
        for k in (1, 3, 5, 7):
            rhdr[k] += delta
        out.seek(0)
        out.write(struct.pack("<10Q", *rhdr))
        out.write(struct.pack("<7Q", *hdr))
    replace_file(tmp_path, overlay_path)
    if packs is not None:
        packs.finish(log)
        write_ns += packs.write_ns
        payload_bytes += packs.disk_bytes
    completed_phase("tables")
    if compact_overlay:
        log("Mod buffered writes: %d bytes in %d ms" % (payload_bytes, write_ns//1000000))
        log("Mod audio streams added: %d" % len(table.new_streams))

    # the layer map: the game's, with the two headers, the new bytes and the tables from the overlay
    src = len(sources)
    new_size = new_meta_at + len(meta)
    base = [(a, s, o) for a, s, o in entries if a < meta_at]
    extension, physical_end = _overlay_extents(base, meta_at, arc_at, arc_at + arc_size,
                                                new_meta_at, src, HEAD, aliases, compact_overlay)
    if physical_end != meta_in_overlay:
        raise Error("Mod layer map does not match the written file")
    overrides = [(0, 0x50, src, 0), (arc_at, arc_at + 0x38, src, 0x50),
                 *extension, (new_meta_at, new_size, src, meta_in_overlay)]
    layers = split_layers(base, meta_at, overrides)
    map_path = os.path.join(tree.modules, MODDED_MAP)
    write_layers(map_path, new_size, layers)
    cfg_text = "layered\n" + map_path + "\n" + "".join(s + "\n" for s in sources) + overlay_path + "\n"
    if progress:
        progress("Verifying changes")
    log("checking the modded files read back right")
    completed_phase("mapping")
    stage_ranges = []
    verified_stages = check(cfg_text, {k: v for k, v in chosen.items()
                                      if k not in patches and (not compact_overlay or k not in regional)
                                      and k not in announcer_digests and k not in linked_clips},
                            skipped, added, tree, open_image, verify_stages=compact_overlay,
                            stage_ranges=stage_ranges, announcer_digests=announcer_digests)
    if announcer_digests:
        log("Announcer tables verified 3")
    completed_phase("verification")
    with open(tree.cfg + ".tmp", "w", encoding="utf-8") as f:
        f.write(cfg_text)
    replace_file(tree.cfg + ".tmp", tree.cfg)
    written = disk_size(overlay_path)
    if packs is not None:
        written += packs.disk_bytes
    write_stages(tree, stage_plan if STAGES else None)
    summary = {"mods": on, "files": changed, "added": added, "merged": merged, "skipped": skipped, "kept_shared": kept_shared,
               "bytes": written, "stage_checks": verified_stages, "roster_additions": roster_extra,
               "stages": [e["ui_stage_id"] for e in (stage_plan or {}).get("stages", [])]}
    if compact_overlay:
        if earlier:
            from mod_feedback import record_shared
            record_shared(earlier, chosen, regional, skipped, count_result)
        summary["resource_results"] = outcomes
        summary["shared_results"] = 1
    if stage_ranges:
        summary["stage_ranges"] = sorted(stage_ranges)
        summary["stage_texture_flags"] = 1
    with open(os.path.join(tree.work, "applied.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    log(f"{len(on)} mod(s), {changed} files changed ({unshared} unshared, {reshared} reshared), {sum(len(v) for v in added.values())} added, "
        f"{sum(len(v) for v in merged.values())} merged, "
        f"{sum(len(v) for v in skipped.values())} skipped, {written / 1048576:.1f} MB written, in {time.time() - t0:.0f} s")
    return summary


STAGE_PATHS = ("stage/", "effect/stage/", "ui/replace/stage/", "ui/replace_patch/stage/")


def added_stage_textures(added):
    return {path_hash(path) for group in added.values() if isinstance(group, list)
            for path in group if isinstance(path, str) and path.lower().startswith("stage/")
            and path.lower().endswith(".nutexb")}


def misplaced_stage_textures(index, wanted):
    """Return flag offsets only for added, owned textures classified as ordinary files."""
    if not wanted:
        return []
    start, stride, count = index.tab["paths"]
    if stride != 32:
        raise Error("Unexpected stage path layout")
    records = memoryview(index.t)[start:start + count * stride]
    ext = hash40("nutexb")
    offsets = []
    for p, (full, extension) in enumerate(struct.iter_unpack("<QQ16x", records)):
        if full & LOW40 not in wanted or extension & LOW40 != ext:
            continue
        ii = full >> 40
        directory, i = index._entry("info_indices", ii, "<2I")
        owner, link, td, flags = index._entry("infos", i, "<4I")
        if (owner, link, flags) != (p, ii, 0x10):
            continue
        folder, _, kind = index._entry("info_to_datas", td, "<3I")
        row = index._entry("dirs", directory, "<QQQ7I")
        if kind == OWN_FILE and folder == row[0] >> 40 and row[5] <= i < row[5] + row[6]:
            base, width, _ = index.tab["infos"]
            offsets.append(base + width * i + 12)
    return offsets


def check_bgm(arc, sources):
    """Check the game's sorted lookup, quick directory and virtual file reads
    for newly registered audio, before committing the replacement overlay."""
    if not sources:
        return
    pos = 0x58 + arc.regions * 12
    groups, count, indices, datas = struct.unpack_from("<4I", arc.t, pos)
    ranges = [struct.unpack_from("<QI", arc.t, pos+16+12*i) for i in range(groups)]
    bgm = [(first, first+(word >> 40)) for word, first in ranges if word & LOW40 == hash40("bgm")]
    invalid = "Audio stream index check failed. Previous selection kept."
    if len(bgm) != 1:
        raise Error(invalid)
    start, stop = bgm[0]
    lookup = {}
    last = -1
    for i in range(count):
        word, = arc._entry("stream_hash_to_entry", i, "<Q")
        h, entry = word & LOW40, word >> 40
        if h <= last or entry >= count or arc._entry("stream_entries", entry, "<Q")[0] & LOW40 != h:
            raise Error(invalid)
        lookup[h] = entry
        last = h
    for path, src in sources:
        entry = lookup.get(hash40(path), -1)
        if not start <= entry < stop:
            raise Error(invalid)
        word, flags = arc._entry("stream_entries", entry, "<QI")
        if flags or word >> 40 >= indices:
            raise Error(invalid)
        data, = arc._entry("stream_indices", word >> 40, "<I")
        if data >= datas:
            raise Error(invalid)
        size, offset = arc._entry("stream_datas", data, "<QQ")
        if not size or size != os.path.getsize(src):
            raise Error(invalid)
        with open(src, "rb") as f:
            for at in range(0, size, 1<<20):
                n = min(1<<20, size-at)
                if arc.read(offset+at, n) != f.read(n):
                    raise Error("Audio stream data check failed. Previous selection kept.")


def check(cfg_text, chosen, skipped, added, tree, open_image=RomfsImage, *, verify_stages=False,
          stage_ranges=None, announcer_digests=None):
    """Read back new resources, a general sample and each PS5 stage substitution."""
    probe = os.path.join(tree.work, "check.cfg")
    with open(probe, "w", encoding="utf-8") as f:
        f.write(cfg_text)
    image = None
    try:
        image = open_image(probe)
        arc_at = next(o for p, o, _s in romfs_entries(image) if p == "data.arc")
        arc = Arc(lambda off, n: image.read(arc_at + off, n))
        bad = set(p for v in skipped.values() for p in v)
        if announcer_digests:
            import announcer_check
            import mod_packs
            # A read-only view of the newly packed archive avoids copying its
            # 50+ MiB table to select the same language as the merger.
            class Mounted(Table):
                def __init__(self, arc):
                    self.arc, self.head, self.entry = arc, arc.t, arc._entry
                    self.replaced = {}
            view = Mounted(arc)
            for key, expected in announcer_digests.items():
                if mod_packs.digest(announcer_check._resource(view, key)) != expected:
                    raise Error("Announcer verification failed. Previous selection kept.")
        new = set(p for v in added.values() for p in v)
        check_bgm(arc, [(p, src) for p, src, _ in chosen.values() if p in new and p.startswith("stream:/")])
        if verify_stages and misplaced_stage_textures(arc, added_stage_textures(added)):
            raise Error("Invalid stage texture flags. Previous selection kept.")
        checked = stages = 0
        for path, src, _name in chosen.values():
            if path in bad or path.startswith("stream:/"):
                continue
            stage = verify_stages and path.lower().startswith(STAGE_PATHS)
            if path not in new:
                if checked >= 8 and not stage and _name != "the select screen":
                    continue
                checked += 1
            try:
                data = arc.get(path_hash(path))
            except (SystemExit, ValueError, struct.error) as exc:
                raise Error("Mod resource failed its archive check. Previous selection kept.") from exc
            with open(src, "rb") as f:
                if data is None or any(data[i:i+(1<<20)] != f.read(1<<20) for i in range(0, len(data), 1<<20)) or f.read(1):
                    if stage:
                        raise Error("A stage file changed during packing. Check overlapping mods. Previous selection kept.")
                    raise Error(f"check failed: {path} doesn't read back as the mod has it (nothing was changed)")
            del data
            stages += stage
            if stage and stage_ranges is not None and len(stage_ranges) < 8192:
                # Locations in the final virtual image, including compressed reads.
                # This index only labels diagnostics. Verification includes every file.
                where = arc.locate_hash(path_hash(path))
                if where and where[1]:
                    begin = arc_at + where[0]
                    kind = next(i for i, prefix in enumerate(STAGE_PATHS, 1) if path.lower().startswith(prefix))
                    stage_ranges.append([begin, begin + where[1], kind])
        return stages
    finally:
        if image is not None:
            close_image(image)
        os.remove(probe)


# ---- the command line ------------------------------------------------------------------------
def listing(tree):
    state = tree.load()
    applied = tree.applied()
    out = []
    for n in state["order"]:
        m = state["mods"][n]
        files = mod_files(os.path.join(tree.mods, n))
        out.append({"name": n, "enabled": bool(m.get("enabled")), "files": len(files),
                    "added": len((applied or {}).get("added", {}).get(n, [])),
                    "merged": len((applied or {}).get("merged", {}).get(n, [])),
                    "skipped": len((applied or {}).get("skipped", {}).get(n, [])),
                    "kept_shared": len((applied or {}).get("kept_shared", {}).get(n, [])),
                    **{k: v for k, v in m.items() if k != "enabled"}})
    return {"mods": out, "applied": (applied or {}).get("mods"), "modded": tree.is_modded()}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command")
    ap.add_argument("args", nargs="*")
    ap.add_argument("--tree", default=os.path.dirname(HERE))
    ap.add_argument("--name")
    ap.add_argument("--file")
    ap.add_argument("--gamebanana")
    ap.add_argument("--title")
    ap.add_argument("--image")
    ap.add_argument("--json", action="store_true", help="results as one line of JSON (the Mods app reads it)")
    a = ap.parse_args()
    tree = Tree(a.tree)

    def say(text):
        print(json.dumps({"log": text}) if a.json else text, flush=True)

    try:
        if a.command == "list":
            print(json.dumps(listing(tree), indent=None if a.json else 1))
            return 0
        if a.command == "install":
            meta = {k: v for k, v in (("gamebanana", a.gamebanana), ("title", a.title), ("image", a.image)) if v}
            for path in a.args:
                say(f"installed: {', '.join(install(tree, path, a.name, meta))}")
        elif a.command == "gamebanana":
            last = [0.0]

            def progress(done, total):
                if a.json and time.time() - last[0] > 0.25:
                    last[0] = time.time()
                    print(json.dumps({"progress": done / total if total else 0}), flush=True)
            say(f"installed: {', '.join(gamebanana_install(tree, a.args[0], a.file, progress))}")
        elif a.command in ("enable", "disable"):
            state = tree.load()
            for n in a.args:
                if n not in state["mods"]:
                    raise Error(f"no mod called {n}")
                state["mods"][n]["enabled"] = a.command == "enable"
            tree.save(state)
        elif a.command == "remove":
            state = tree.load()
            for n in a.args:
                if n in state["mods"]:
                    remove_folder(os.path.join(tree.mods, n))
            tree.save(tree.load())
        elif a.command == "order":
            state = tree.load()
            state["order"] = [n for n in a.args if n in state["mods"]] + [n for n in state["order"] if n not in a.args]
            tree.save(state)
        elif a.command == "apply":
            result = apply(tree, say)
            if a.json:
                print(json.dumps({"result": result}), flush=True)
        elif a.command == "conflicts":
            found = conflicts(tree)
            if a.json:
                print(json.dumps({"conflicts": found}), flush=True)
            else:
                for c in found:
                    print(f"{c['path']}: {', '.join(c['mods'])} (the game reads {c['wins']}'s)")
                print(f"{len(found)} file{'s' if len(found) != 1 else ''} changed by more than one turned-on mod")
        elif a.command == "export-list":
            if not a.args:
                raise Error("export-list needs the file to write")
            say(f"{len(export_list(tree, a.args[0]))} mods written to {a.args[0]}")
        elif a.command == "import-list":
            if not a.args:
                raise Error("import-list needs a list file")
            got = import_list(tree, a.args[0], say)
            if a.json:
                print(json.dumps({"result": got}), flush=True)
            say(f"{len(got['installed'])} installed, {len(got['already'])} already here, {len(got['missing'])} with no source to download"
                + (f": {', '.join(got['missing'])}" if got["missing"] else ""))
        elif a.command == "updates":
            found = updates(tree)
            if a.json:
                print(json.dumps({"updates": found}), flush=True)
            else:
                for u in found:
                    print(f"{u['title']}: {u['installed']} -> {u['newest']} (mods.py gamebanana <id> --file {u['file_id']})")
                print(f"{len(found)} mod{'s' if len(found) != 1 else ''} with a newer file on GameBanana")
        elif a.command == "vanilla":
            vanilla_cfg(tree)
            shutil.copyfile(tree.vanilla_cfg, tree.cfg)
            say("the game as it is (the mods stay on the list)")
        else:
            raise Error(f"unknown command {a.command}")
    except Error as e:
        print(json.dumps({"error": str(e)}) if a.json else f"error: {e}", flush=True)
        return 1
    except (OSError, urllib.error.URLError) as e:
        print(json.dumps({"error": str(e)}) if a.json else f"error: {e}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
