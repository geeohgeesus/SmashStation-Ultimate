"""Shared PS5 mod file checks and resource selection."""
import errno
import os
import re
import struct


def entry_stat(path):
    """The title can open its files even when the PS5 refuses lstat.

    Keep the no-symlink guarantee on both paths. O_NONBLOCK prevents a
    special file from hanging the scan before its type can be checked.
    """
    try:
        return os.lstat(path)
    except PermissionError as exc:
        if exc.errno != errno.EPERM or not hasattr(os, "O_NOFOLLOW"):
            raise
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        return os.fstat(fd)
    finally:
        os.close(fd)

# Pinned guest modules, identified by the unpacked plugin.nro, never by a
# submission name. The runtime gets the original ACMD and CSK registrations.
PLUGINS = {
    "thevisitorluigiiceball": "840eaf2d55b0ebe32e0a7a98f14df31fed21426f3775ad769b40ac743c1e279f",
    "ultimate_shadow": "4da43e95eaebef7ce7a5f716c9a1503ebb3546f24add7210280d072a071e9b16",
}

# Archive identity selects the installer UI. The extracted code is checked
# against PLUGINS before it can be installed and again before compilation.
PACKAGES = {
    "748285-1911601-a4caf9afcea96357b944d67615d46320": "thevisitorluigiiceball",
    "425829-1181016-fe97bd1fa13f52caa8fee1ede9feed63": "ultimate_shadow",
}

# The runtime has 64 linked plugin entries, including four dependencies.
MAX_GUEST_MODS = 60
# Separate the maximum working image from address alignment. The title
# reader accepts 64 MiB at a time. A guest can occupy multiple 16 MiB slots.
MAX_GUEST_IMAGE = 64 << 20

# tools/skyline.py::turned_on skips copies of the runtime and standard
# plugins in a mod. They still belong to the original pack on disk.
PROVIDED = {"libsmashline_plugin.nro", "libsmashline_hook.nro", "libparam_config.nro",
            "libarcropolis.nro", "libnro_hook.nro", "libthe_csk_collection.nro",
            "libskyline.nro", "libone_slot_eff.nro"}


def active_folders(info):
    folders = info["folders"]
    selected = info.get("selected_folders", folders)
    if (not isinstance(selected, list) or not selected or
            len(set(selected)) != len(selected) or not set(selected).issubset(folders)):
        raise ValueError("Invalid mod folder selection")
    return [sub for sub in folders if sub in selected]


def guest_digest(name):
    """Only the engine's own identifiers may be used as module/path names."""
    if name in PLUGINS:
        return PLUGINS[name]
    if isinstance(name, str) and re.fullmatch(r"gb_[0-9a-f]{64}", name):
        return name[3:]
    raise ValueError("Unknown SSU plugin identity")


def plugin_files(info):
    if not info.get("skyline"):
        return []
    if "plugin_files" in info:
        enabled = set(active_folders(info))
        if info.get("hdr"):
            enabled.add("900")
        return [(name, sub, rel) for name, sub, rel in info["plugin_files"] if sub in enabled]
    return [(info["skyline"], info.get("plugin_folder", ""), "plugin.nro"),
            *((name, sub, "plugin.nro") for name, sub in info.get("extra_plugins", {}).items())]


def plugin_entries(info):
    return [(name, sub) for name, sub, _ in plugin_files(info)]


def library_folders(book):
    """Include disabled variants. Preserve the active order on first edit,
    then append newly installed folders without changing existing priority."""
    pairs = [(key, sub) for key, entry in book["installed"].items() if not entry.get("hdr")
             for sub in entry["folders"]]
    order = book.get("folder_order") or [key + "/" + sub for key in book["enabled"]
                                         for sub in book["installed"][key]["folders"]]
    ranks = {path: i for i, path in enumerate(order)}
    pairs.sort(key=lambda p: ranks.get("/".join(p), len(order)))
    return pairs


def ordered_folders(book, enabled):
    """Preserve legacy activation order until a folder order is explicitly saved."""
    pairs = [(k, sub) for k in enabled for sub in active_folders(book["installed"][k])]
    order = book.get("folder_order", ())
    if order:
        ranks = {path: i for i, path in enumerate(order)}
        pairs.sort(key=lambda pair: -1 if book["installed"][pair[0]].get("hdr") else
                   ranks.get("/".join(pair), len(order)))
    return pairs


def ordered_plugins(book, enabled):
    items = [(key, *item) for key in enabled for item in plugin_files(book["installed"][key])]
    if book.get("folder_order") and book.get("play_mode") != "hdr":
        ranks = {pair: i for i, pair in enumerate(ordered_folders(book, enabled))}
        items.sort(key=lambda item: -1 if item[2] == "900" and book["installed"][item[0]].get("hdr")
                   else ranks.get((item[0], item[2]), len(ranks)))
    return items


def plugin_owners(book, enabled, builds=None):
    """Match skyline.module_of and place. A shared build keeps its first
    position and owner, but the last enabled copy supplies its contents."""
    if builds is None:
        builds = {digest: bid for key in enabled
                  for digest, bid in book["installed"][key].get("plugin_builds", {}).items()}
    owners = {}
    for key, name, sub, _ in ordered_plugins(book, enabled):
        digest = guest_digest(name)
        identity = ("build", builds[digest]) if digest in builds else ("file", digest)
        if identity in owners:
            old, first_key, first_sub = owners[identity]
            if digest != guest_digest(old):
                owners[identity] = (name, first_key, first_sub)
        else:
            owners[identity] = (name, key, sub)
    return list(owners.values())


def check_guest(raw):
    """Preflight a user-selected Switch mod before the offline compiler sees it.

    Package filenames and symbol strings must never supply host source code.
    This is a format check, not a trust decision or a compatibility guarantee.
    """
    from nso import Module
    if not 0x80 <= len(raw) <= MAX_GUEST_IMAGE or raw[16:20] != b"NRO0":
        raise ValueError("This file is not a supported Switch plugin.nro")
    text, ts, ro, rs, data, ds, bss = struct.unpack_from("<7I", raw, 0x20)
    end = data + ds
    if not (text == 0 and 0x80 <= ts <= ro < ro+rs <= data < end <= len(raw)
            and end + bss <= MAX_GUEST_IMAGE):
        raise ValueError("Invalid or oversized Switch plugin segments")
    try:
        mod = Module("plugin", raw=raw)
    except (KeyError, IndexError, OverflowError, struct.error, TypeError, ValueError) as exc:
        raise ValueError("Invalid Switch plugin module table") from exc
    if (not end <= mod.mem_end <= MAX_GUEST_IMAGE or mod.build_id == "0" or
            not any(s[0] == "main" and 0x80 <= s[1] < ts and not s[1] % 4 for s in mod.exports)):
        raise ValueError("The plugin needs a valid Switch entry point and build ID")
    if any(not re.fullmatch(r"[A-Za-z0-9_.$@-]{0,8192}", s[0]) for s in mod.symbols):
        raise ValueError("Unsupported Switch plugin symbol")
    if any(not 0 <= off <= end-8 or sym >= len(mod.symbols) for off, _, sym, _ in mod.relocs):
        raise ValueError("Invalid Switch plugin relocation")
    return mod.build_id


def identify_guest(path, native, builds=None):
    with open(path, "rb") as src:
        raw = src.read(MAX_GUEST_IMAGE + 1)
    build = check_guest(raw)
    digest = native.sha256(raw).hex()
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Could not verify the selected mod")
    if builds is not None:
        builds[digest] = build
    return "gb_" + digest

def plugin_build():
    try:
        import skyline_seed_data
    except ImportError:
        return False
    return bool(skyline_seed_data.HOOKS and skyline_seed_data.PATCHES)

# Older installations contain only resources and a local profile.
PROFILES = {
    "d534a58f134bfe00578fa778b41512dc0abfa102fa87e745347446f1853e57f5": "ice_ball_c01",
}

_MODEL = re.compile(r"fighter/([a-z0-9_]+)/model/([a-z0-9_]+)/c(0[0-7])/[^/]+\."
                    r"(numdlb|numshb|numshexb|nusktb|numatb|nuhlpb|nuanmb|nusrcmdlb|nutexb|xmb)")
_PORTRAIT = re.compile(r"ui/replace/chara/(chara_[0-9]+)/\1_([a-z0-9_]+)_(0[0-7])\.bntx")


def costumes(plan):
    """Select models and slot-specific portraits in the same package only.

    Don't apply a custom fighter's scripts, CSS, sound, params or global effects
    as a partial install. Require a stock fighter, a body and a standard slot.
    """
    from paramconfig_kinds import FIGHTERS
    slots = set()
    candidates = []
    for member, parts in plan:
        for offset, part in enumerate(parts):
            if part not in ("fighter", "ui"):
                continue
            root = tuple(parts[:offset])
            rel = "/".join(parts[offset:])
            m = _MODEL.fullmatch(rel)
            if m:
                fighter, piece, slot, ext = m.groups()
                if piece == "body" and fighter in FIGHTERS and ext in ("numdlb", "nutexb", "numatb", "numshb"):
                    slots.add((root, fighter, slot))
            else:
                m = _PORTRAIT.fullmatch(rel)
                if not m:
                    break
                _, fighter, slot = m.groups()
            candidates.append(((root, fighter, slot), (member, parts)))
            break
    labels = sorted({fighter + " c" + slot for _, fighter, slot in slots})
    return labels, [entry for key, entry in candidates if key in slots]
