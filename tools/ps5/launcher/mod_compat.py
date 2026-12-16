"""Choose an offline resource set before any member of a mixed package is written."""
import re

# A matching release selects a built-in game rule. Downloaded code never becomes
# executable, and a mod name or a file ID alone cannot turn on a gameplay rule.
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
