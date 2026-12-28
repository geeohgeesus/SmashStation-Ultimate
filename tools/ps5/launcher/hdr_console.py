"""HewDraw Remix, using OpenSmash's release, folders, motion baker and lobby codes."""
import json
import os
import shutil
import stat
import time
import zipfile
from urllib.parse import urljoin, urlsplit

import service_mods as library
import mods
try:
    from hdr_release import PIN
except ImportError:  # Source-tree tests. The console freezes this exact file.
    with open(os.path.join(os.path.dirname(__file__), "../../hdr_pin.json"), encoding="utf-8") as f:
        PIN = json.load(f)

PACKAGE = PIN["package"]
KEY = "0-0-" + PACKAGE["sha256"][:32]
FOLDERS = mods.HDR_FOLDERS[:3]
STAGES = ("libstage_config.nro", "libstage_alts.nro")
PLUGIN_DIRS = ("atmosphere/contents/01006A800016E000/romfs/skyline/plugins/", "skyline/plugins/")
HOSTS = ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com")


def fetch(path, native):
    url = PACKAGE["url"]
    size = PACKAGE["size"]
    for _ in range(6):
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.hostname not in HOSTS or parts.port not in (None, 443)
                or "@" in parts.netloc or "\\" in url or any(ord(c) < 32 for c in url)):
            raise ValueError("Unexpected HDR download destination")
        status, redirect, count, _ = native.download(url, path, size)
        if status in (301, 302, 303, 307, 308) and redirect:
            url = urljoin(url, redirect)
            continue
        if (status != 200 or count != size or os.path.getsize(path) != size or
                native.file_sha256(path).hex() != PACKAGE["sha256"]):
            raise ValueError("HDR download did not match OpenSmash's pinned release")
        return
    raise ValueError("Too many HDR redirects")


def extract(source, stage, progress):
    """Stream just the PC port's resource folders and two stage modules."""
    wanted = ("ultimate/stage-alts/", *("ultimate/mods/" + m + "/" for m in FOLDERS))
    required = set(wanted)
    paths = set()
    try:
        with zipfile.ZipFile(source) as z:
            prefix = next((d for d in PLUGIN_DIRS if all(d + p in z.NameToInfo for p in STAGES)), None)
            if prefix is None:
                raise ValueError("HDR stage plugins missing")
            for i, entry in enumerate(z.infolist()):
                if progress and i % 256 == 0:
                    progress("Unpacking HDR", i, len(z.filelist))
                if entry.is_dir():
                    continue
                name = entry.filename
                if name in (prefix + STAGES[0], prefix + STAGES[1]):
                    path = "plugins/" + name[len(prefix):]
                elif name.startswith(wanted):
                    path = name.removeprefix("ultimate/") if name.startswith("ultimate/mods/") else "sd/" + name
                    for start in wanted:
                        if name.startswith(start):
                            required.discard(start)
                else:
                    continue
                parts = library.archive_path(path, inspect_plugins=True)
                if (stat.S_ISLNK(entry.external_attr >> 16) or path in paths or
                        "\\" in path or entry.orig_filename != name):
                    raise ValueError("Invalid HDR archive entry")
                paths.add(path)
                dest = os.path.join(stage, *parts)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with z.open(entry) as src, open(dest, "xb") as out:
                    shutil.copyfileobj(src, out, 256 * 1024)
    except zipfile.BadZipFile as exc:
        raise ValueError("Damaged HDR archive") from exc
    if required:
        raise ValueError("Incomplete HDR package, missing " + ", ".join(sorted(required)))


def _bake(stage, log):
    import arc
    import hdr_motion
    from launch_setup import player_filesystem
    tree = mods.Tree(stage)
    with player_filesystem(with_mods=False) as base:
        offset = arc.data_arc_offset(base)
        game = mods.Arc(lambda off, n: base.read(offset + off, n))
        written = hdr_motion.bake(tree, FOLDERS, log, get=game.get)
    with open(hdr_motion.record_path(tree), encoding="utf-8") as f:
        report = json.load(f)
    if report["skipped"]:
        raise ValueError("Some HDR motion patches failed. See launch.log for the affected moves.")
    return written


def _pack(stage, log):
    pack = os.path.join(stage, "ready")
    os.mkdir(pack)
    leaves = {}
    for sub, leaf in enumerate(mods.HDR_FOLDERS):
        src = os.path.join(stage, "mods", leaf)
        if leaf == "hdr-motion" and not os.path.isdir(src):
            continue
        name = "%03d" % sub
        leaves[name] = leaf
        os.rename(src, os.path.join(pack, name))
    os.rename(os.path.join(stage, "plugins"), os.path.join(pack, "900"))
    os.rename(os.path.join(stage, "sd"), os.path.join(pack, "sd"))
    builds = {}
    plugins = library._pack_plugins(pack, ["900", *leaves], None, builds)
    if len([p for p in plugins if p[1] == "900"]) != 2 or not any(p[1] != "900" for p in plugins):
        raise ValueError("Missing HDR gameplay or stage plugins")
    log("HDR %s prepared with %d plugins" % (PIN["version"], len(plugins)))
    return {"title": "HewDraw Remix " + PIN["version"], "file": PACKAGE["name"],
            "hdr": PIN["version"], "folders": list(leaves), "leaves": leaves,
            "skyline": plugins[0][0], "plugin_files": plugins, "plugin_builds": builds}


def installed(book):
    entry = book.get("hdr_package", {})
    return entry.get("hdr") == PIN["version"] and os.path.isfile(
        os.path.join(library.ROOT, "files", KEY, "package.json"))


def install(progress):
    """Publish only after all resources, motion patches and dependencies succeed."""
    import _opensmash_io as native
    import skyline_deps
    from mod_compat import plugin_build
    if not plugin_build():
        raise ValueError("HDR needs the Skyline build of SSU")
    dest = os.path.join(library.ROOT, "files", KEY)
    receipt = os.path.join(dest, "package.json")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.isfile(receipt):
        with open(receipt, encoding="utf-8") as f:
            saved = json.load(f)
        if saved["sha256"] == PACKAGE["sha256"]:
            skyline_deps.ensure(library.ROOT, progress)
            return saved["entry"]
        raise ValueError("Installed HDR package does not match this release")
    temp = os.path.join(library.ROOT, "hdr-%d" % time.monotonic_ns())
    os.mkdir(temp)
    try:
        archive = os.path.join(temp, "release.zip")
        progress("Downloading HDR " + PIN["version"])
        fetch(archive, native)
        extract(archive, temp, progress)
        os.remove(archive)
        progress("Applying HDR motion patches")
        _bake(temp, native.log)
        progress("Checking HDR plugins")
        entry = _pack(temp, native.log)
        skyline_deps.ensure(library.ROOT, progress)
        pack = os.path.join(temp, "ready")
        with open(os.path.join(pack, "package.json"), "w", encoding="utf-8") as f:
            json.dump({"sha256": PACKAGE["sha256"], "entry": entry}, f)
        os.rename(pack, dest)
        return entry
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def switch(mode, progress):
    if mode not in ("regular", "vanilla", "hdr", "combined"):
        raise ValueError("Unknown play mode")
    book = library.state()
    before = book.get("play_mode", "regular")
    if before == mode:
        return
    if before == "regular":
        book["regular_enabled"] = list(book["enabled"])
    if before in ("hdr", "combined"):
        for key in book["enabled"]:
            if book["installed"][key].get("hdr"):
                del book["installed"][key]
    if mode in ("hdr", "combined"):
        if not installed(book):
            book["hdr_package"] = install(progress)
        book["installed"][KEY] = book["hdr_package"]
        enabled = [KEY]
        if mode == "combined":
            enabled.extend(k for k in book.get("regular_enabled", []) if k in book["installed"] and k != KEY)
    elif mode == "vanilla":
        enabled = []
    else:
        enabled = [k for k in book.pop("regular_enabled", []) if k in book["installed"]]
    book["play_mode"] = mode
    library.apply_enabled(book, enabled, progress)


def stage_sd(sky):
    """The console's SD mount stays private to its Skyline player."""
    src = os.path.join(library.ROOT, "files", KEY, "sd", "ultimate", "stage-alts")
    if not os.path.isdir(src):
        raise ValueError("Missing HDR stage settings. Repair the HDR installation.")
    dst = os.path.join(sky, "sd", "ultimate", "stage-alts")
    stamp = os.path.join(sky, "hdr-installed.txt")
    if os.path.isdir(dst) and os.path.isfile(stamp):
        with open(stamp, encoding="ascii") as f:
            if f.read() == PACKAGE["sha256"]:
                return
    os.makedirs(dst, exist_ok=True)
    for path, _, files in os.walk(src):
        target = os.path.join(dst, os.path.relpath(path, src))
        os.makedirs(target, exist_ok=True)
        for name in files:
            dest = os.path.join(target, name)
            if not os.path.exists(dest):
                shutil.copyfile(os.path.join(path, name), dest)
    from startup_build import write_atomic
    write_atomic(stamp, PACKAGE["sha256"].encode())
