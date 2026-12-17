"""Shared PS5 mod file checks and offline resource selection."""
import errno
import os
import re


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
