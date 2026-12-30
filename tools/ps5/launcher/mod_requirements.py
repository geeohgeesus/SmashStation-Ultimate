"""GameBanana author requirements. Never use an author's link as a download URL."""
import re
from urllib.parse import urlsplit


# Standalone plugins are installed into the user's library. The standard
# dependency set is linked into every Skyline player, even when an individual
# mod is disabled, so optional plugins must never be added to that set.
class Plugin:
    def __init__(self, name, repo, tag, filename, size, digest, purpose, archive=None):
        self.name, self.repo, self.tag = name, repo, tag
        self.title = name + " " + tag.lstrip("v")
        self.filename, self.size, self.digest = filename, size, digest
        self.purpose = purpose
        self.asset, self.checksum = archive or (filename, digest)
        self.url = "https://github.com/%s/releases/download/%s/%s" % (repo, tag, self.asset)

    @property
    def key(self):
        return "0-2-" + self.digest[:32]


OPTIONAL = {
    "stage_config": Plugin("Stage Config", "ThatNintendoNerd/stage_config", "v1.1.1", "libstage_config.nro",
                           197024, "c9432a26a760bf47c624d3de352367ccfff0422d377bccdd754d7015579fc689",
                           "For stages that use config_stage.toml.",
                           ("release.zip", "81ffbbdc266c9c023797cf743a89418a27d04f8c51fe5e960c5292f1dfb3e916")),
    "param_hook": Plugin("Param Hook", "ultimate-research/params-hook-plugin", "v13.0.5", "libparam_hook.nro",
                         53248, "3ed7a2945084176cbb7742d99878f1e8d3a0992feb0fef74be2cfbc68ac8fb88",
                         "For plugins that share parameter file callbacks."),
    "spicy_spirits": Plugin("Spicy Spirits", "CSharpM7/libspicy_spirits", "1.1", "libspicy_spirits.nro",
                            102400, "8209da64e5617a8665f3e99ebc869e0202e2d2ba72bf9ebcc8c9666976755dd2",
                            "Requires a compatible Spirit Battle mod."),
    "imgui_smash": Plugin("ImGui Smash", "Coolsonickirby/imgui-smash", "v1.1.0", "libimgui_smash.nro",
                          1257472, "824c8267182ae4e60b98f8d4a50d43ac7b1e6dd5bb3ca735269d215dd59c90fe",
                          "For mods with custom windows. Display and input are experimental."),
}


# These are already part of the verified SSU support set. Installing them as
# additional user plugins would put the same module in two different slots.
SUPPORT = {499008: "the_csk_collection", 549058: "one_slot_eff", 394173: "one_slot_eff"}
SUPPORT_INFO = {
    "the_csk_collection": ("The CSK Collection", "6.0.1 for 13.0.5"),
    "one_slot_eff": ("One Slot Effects", "for 13.0.5"),
    "smashline": ("Smashline", "2.0.1"),
    "nro_hook": ("NRO Hook", "0.4.0"),
}
SUPPORT_TITLES = {key: " ".join(info) for key, info in SUPPORT_INFO.items()}
REPOS = {
    **{p.repo.lower(): target for target, p in OPTIONAL.items()},
    "hdr-development/smashline": "smashline",
    "ultimate-research/nro-hook-plugin": "nro_hook",
    "raytwo/arcropolis": "resources",
    "csharpm7/lib_paramconfig": "parameters",
    "skyline-dev/skyline": "runtime",
    "blu-dev/smashline_hook": "hook",
}
BUILTIN = {
    "resources": "SSU reads compatible ARCropolis mod folders directly. Install the mod itself and enable it in Installed.",
    "parameters": "SSU processes supported config_param.toml overrides when you apply mods.",
    "runtime": "SSU loads compatible Skyline plugins. Install the mod itself and enable it in Installed.",
    "loaders": "SSU supports both Skyline and ARCropolis. Install the mod itself and enable it in Installed.",
    "hook": "SSU provides the standard Smashline hook through its plugin runtime. Check the mod's version requirements.",
}
NAMES = {
    **{label: target for target, p in OPTIONAL.items() for label in
       (target, p.name.casefold(), p.filename, p.filename[:-4])},
    "[stage_config]": "stage_config", "params_hook plugin": "param_hook", "imgui-smash": "imgui_smash",
    "arcropolis": "resources", "libarcropolis.nro": "resources",
    "skyline": "runtime", "libskyline.nro": "runtime",
    "param config": "parameters", "libparam_config.nro": "parameters",
    "smashline 2": "smashline", "libsmashline_plugin.nro": "smashline",
    "nro hook": "nro_hook", "nro_hook": "nro_hook", "libnro_hook.nro": "nro_hook",
    "one slot effects": "one_slot_eff", "libone_slot_eff.nro": "one_slot_eff",
    "the csk collection": "the_csk_collection", "libthe_csk_collection.nro": "the_csk_collection",
}
LABELS = ("Required", "Recommended", "Optional")


def _target(url):
    if not isinstance(url, str) or len(url) > 2048 or "\\" in url or any(ord(c) < 32 for c in url):
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    host = parts.netloc.lower()
    if not host and not parts.scheme and parts.path.startswith("/mods/"):
        host = "gamebanana.com"
    elif parts.scheme not in ("https", "http", ""):
        return None
    if host in ("gamebanana.com", "www.gamebanana.com"):
        match = re.fullmatch(r"/mods/([1-9][0-9]{0,8})/?", parts.path)
        if match:
            return int(match[1])
    if host == "github.com":
        path = parts.path.lower().rstrip("/")
        if path == "/csharpm7/lib_paramconfig/releases/tag/4.3":
            return "parameters"
        # A tagged loader URL describes a requirement. Never download the
        # Switch loader or treat an arbitrary versioned plugin as installed.
        match = re.fullmatch(r"/([^/]+/[^/]+)/releases/(?:tag/[\w.+-]+|download/[\w.+-]+/[\w.+-]+)", path)
        if match:
            repo = REPOS.get(match[1])
            if repo in OPTIONAL:
                selected = OPTIONAL[repo]
                if path in ("/%s/releases/tag/%s" % (match[1], selected.tag.lower()),
                            urlsplit(selected.url).path.lower()):
                    return repo
            if repo in ("resources", "runtime"):
                return repo
            if path == "/ultimate-research/nro-hook-plugin/releases/tag/v0.4.0":
                return "nro_hook"
        match = re.fullmatch(r"/([^/]+/[^/]+)(?:/releases(?:/latest)?|/tags)?", path)
        if match:
            return REPOS.get(match[1])
    return None


def _loader_label(name):
    """Recognize only loader names, never plugins that mention a loader."""
    text = re.sub(r"^\d+\.\s*", "", name.strip(" []").casefold())
    text = re.sub(r"\b(?:acropolis|arcopolis|arcroplis)\b", "arcropolis", text)
    if re.fullmatch(r"(skyline|arcropolis)\s*(?:&|/|and)\s*(arcropolis|skyline)", text):
        return "loaders"
    text = re.sub(r"^(?:latest |you must be on |super smash bros\. ultimate with )", "", text)
    text = re.sub(r"\s*\((?:latest|lastest verison|due to patch3audio use)\)$", "", text)
    text = text.replace(" in order for the different slots to work properly.", "")
    match = re.fullmatch(r"(skyline|arcropolis)(?: (?:latest version|mod|\(?(?:version )?v?\d+(?:\.\d+)*"
                         r"(?: beta \d+(?:\.\d+)*)?(?:\+| (?:and|or) (?:up|higher|later|above))?\)?))?", text)
    return NAMES[match[1]] if match else None


def _requirement(row):
    if isinstance(row, dict):
        name = row.get("_sName")
        link = row.get("_sUrl") or row.get("_sLink") or row.get("_sProfileUrl")
        kind = row.get("_sImportance") or row.get("_nImportance")
    elif isinstance(row, (tuple, list)) and row:
        name = row[0]
        link = row[1] if len(row) > 1 else None
        # ProfilePage expands the numeric importance and state fields into
        # state label/color and importance label/color, in that order.
        kind = row[4] if len(row) >= 5 else row[2] if len(row) >= 3 else None
    else:
        return None
    if not isinstance(name, str):
        return None
    name = " ".join(name[:256].replace("\0", " ").encode("utf-8", "replace").decode().split())
    if not name:
        return None
    rank = {"required": 0, "1": 0, "recommended": 1, "2": 1, "optional": 2}.get(str(kind).strip().lower())
    if rank is None:
        rank = 2 if re.search(r"\boptional\b", name, re.I) else 1 if re.search(r"\brecommended\b", name, re.I) else 0
    # An explicit link to an older build must never silently select a newer
    # one. Only map an exact support name when the author supplied no URL.
    target = NAMES.get(name.casefold()) if not link else _target(link)
    if target is None:
        # Authors also use tutorial URLs, nonstandard links and blank links
        # for the loaders. A label can only select an explanation here.
        target = _loader_label(name)
    if target == 394173:
        # The author link now says OUTDATED and only offers the 13.0.2 file.
        # Tell players which release the support button will actually fetch.
        name = "One Slot Effects (13.0.5 update for old link)"
    return rank, name, target


def requirements(mod, parent, existing=(), *, inherited=0):
    """Merge explicit rows only. Child pages can extend the same flat list."""
    rows = mod.get("_aRequirements")
    if not isinstance(rows, list):
        rows = []
    found = {}
    entries = list(existing)
    # The +60 author links this alternative in the description only. Keep
    # SSU's automatic layout unless the player chooses the separate pack.
    if str(mod.get("_idRow", parent)) == "642813":
        entries.append((2, "Ultimate CSS 91+ (no Squad Strike)", 573626))
    # The Classic route's author names the fighter in the description.
    if str(mod.get("_idRow", parent)) == "764329":
        entries.append((inherited, "Conker (Moveset)", 719884))
    for raw in rows[:256]:
        item = _requirement(raw)
        if item:
            rank, name, target = item
            entries.append((max(inherited, rank), name, target))
    for entry in entries:
        if entry is None:
            continue
        rank, name, target = entry
        target = SUPPORT.get(target, target)
        if target == SUPPORT.get(parent, parent):
            continue
        key = target or ("manual", name.casefold())
        if key not in found or rank < found[key][0]:
            found[key] = (rank, name, target)
    return sorted(list(found.values())[:256], key=lambda item: item[0])


def provider(book, target):
    """An enabled pack can already supply the identical plugin. Never
    offer to toggle an unrelated pack just because it contains a copy."""
    from mod_compat import plugin_files
    selected = OPTIONAL[target]
    module = "gb_" + selected.digest
    for key in book.get("enabled", ()):
        if any(name == module for name, _, _ in plugin_files(book["installed"][key])):
            return key
    pending = book.get("pending_delete", ())
    if selected.key in book["installed"] and selected.key not in pending:
        return selected.key
    for key, item in book["installed"].items():
        if key not in pending and item.get("standalone") and item.get("skyline") == module:
            return key
    return None


def switchable(target):
    return isinstance(target, int) or target in OPTIONAL


def action(target, book, ready):
    if target is None:
        return "External"
    if target in BUILTIN:
        return "Built in"
    if target in OPTIONAL:
        key = provider(book, target)
        if key is None:
            return "Download"
        return "Enabled" if key in book["enabled"] else "Installed"
    if isinstance(target, str):
        return "Installed" if target in ready else "Download"
    installed = [key for key in book["installed"] if key.startswith(str(target) + "-")
                 and key not in book.get("pending_delete", ())]
    if any(key in book["enabled"] for key in installed):
        return "Enabled"
    return "Installed" if installed else "Download"
