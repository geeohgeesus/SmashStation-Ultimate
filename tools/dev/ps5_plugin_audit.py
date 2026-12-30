"""Audit SSU's GameBanana dependency buttons and collect plugin leads.

Run with an empty snapshot folder and --fetch to refresh. Without --fetch
this works offline. No mod, music, or executable downloads. A mention in a
description is a research lead only and must never authorize a download.
"""
import argparse
import collections
import csv
import html
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

import ps5_mod_catalog as catalog

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ps5/launcher"))
import mod_requirements as req

CHANNELS = {"Mod": "plugin-catalog", "Tool": "plugin-tool", "Sound": "plugin-sound"}
TERMS = re.compile(
    r"(?i)\b(?:ARCropolis|ozone|skyline|smashline|nro[ _-]?hook|CSK(?:[ _-]?collection)?|"
    r"(?:one|1)[ _-]?slot[ _-]?(?:eff(?:ects?)?|victory)|additional slots victory fix|stage[ _-]?(?:config|alts?)|"
    r"config_stage\.toml|config_param\.toml|param[ _-]?config|arc[ _-]?randomizer|acmd[ _-]?hook|Dionysus|"
    r"smashline_hook|smashline[ _-]?2|libparam_config|victory\.toml|OpenSmash)\b")
BASIC = catalog.compact


def compact(row):
    out = BASIC(row)
    body = html.unescape(str(row.get("_sText") or ""))
    body += " " + " ".join(str(f.get("_sDescription") or "") for f in out["_aFiles"])
    text = re.sub(r"<[^>]{0,1024}>", " ", body)
    out["nros"] = sorted({s.lower() for s in re.findall(
        r"(?i)(?<![\w.-])([a-z0-9_][a-z0-9_.-]{0,70}\.nro)\b", text)})
    out["repos"] = sorted({s.lower().rstrip(".,/") for s in re.findall(
        r"(?i)\bgithub\.com/([a-z0-9_-]{1,65}/[a-z0-9_.-]{1,100})", body)})
    out["references"] = sorted({int(v) for v in re.findall(r"(?i)gamebanana\.com/mods/(\d{1,9})\b", body)})
    out["terms"] = sorted({m.lower() for m in TERMS.findall(text)})
    for file in out["_aFiles"]:
        file.pop("_sDescription", None)
        file.pop("_sDownloadUrl", None)
    return out


def refresh(root):
    original = catalog.PAGE
    if any((root / folder).exists() for folder in CHANNELS.values()):
        raise SystemExit("Use a fresh directory for a new snapshot.")
    try:
        catalog.compact = compact
        for kind, folder in CHANNELS.items():
            catalog.PAGE = original + ",_sText"
            if kind != "Mod":
                catalog.PAGE = (original.replace("/Mod/", "/" + kind + "/").split("&_csvProperties=")[0] +
                                "&_csvProperties=_idRow,_sName,_aGame,_aRequirements,_aCategory,"
                                "_aRootCategory,_sText,_bIsNsfw,_bIsObsolete")
            catalog.main(root / folder)
    finally:
        catalog.compact = BASIC
        catalog.PAGE = original


def records(root, folder):
    rows, expected = {}, set()
    for file in sorted((root / folder).glob("page-*.json")):
        batch = json.loads(file.read_bytes())
        expected.add(batch["count"])
        for row in batch["rows"]:
            mid = int(row["_idRow"])
            if mid in rows or "nros" not in row:
                raise ValueError(f"Duplicate or incompatible record in {file}")
            rows[mid] = row
    if not rows or expected != {len(rows)}:
        raise ValueError(f"Incomplete or changing snapshot for {folder}. Found {len(rows)} of {sorted(expected)}")
    return rows


# Evidence labels only. Download decisions are made by the launcher.
TARGETS = {"resources": "ARCropolis", "runtime": "Skyline", "hook": "Smashline Hook",
           "loaders": "Skyline and ARCropolis", "parameters": "ParamConfig",
           "nro_hook": "NRO Hook", "smashline": "Smashline", "one_slot_eff": "One Slot Effects",
           "the_csk_collection": "The CSK Collection", **{k: p.name for k, p in req.OPTIONAL.items()}}
GAMES = {**{n: TARGETS[k] for n, k in req.SUPPORT.items()}, 38834: "One Slot Victory Theme",
         510524: "Additional Slots Victory Fix", 460711: "Stage Alts", 522124: "Extra Slot FX Fix",
         532968: "Smashline + One Slot Effects edit", 686693: "One-Slot-Effects+",
         459372: "Dynamic Antenna Script", 724961: "libchar_scale", 533936: "Motivational Quotes",
         38758: "Unshared Victory Theme", 629194: "Unshared Victory Theme"}
REPOS = {**{n: TARGETS[k] for n, k in req.REPOS.items()},
         "wuboyth/ozone": "Ozone", "propasmike/ssbu_dionysus": "Dionysus",
         "ultimate-research/acmd_hook": "ACMD Hook", "ultimate-research/params-hook-plugin": "Param Hook",
         "coolsonickirby/arc-randomizer": "ARC Randomizer", "coolsonickirby/imgui-smash": "ImGui Smash",
         "coolsonickirby/shared-files": "Shared Files", "blu-dev/lua-replace": "Lua Replace",
         "csharpm7/libspicy_spirits": "Spicy Spirits", "thatnintendonerd/stage_25m": "Stage 25m",
         "thatnintendonerd/stage_divetoheart": "Stage Dive to Heart", "blu-dev/smashline": "Smashline",
         "blu-dev/one-slot-effects": "One Slot Effects", "csharpm7/one-slot-effects": "One Slot Effects",
         "coolsonickirby/one-slot-victory-theme": "One Slot Victory Theme",
         "ssbucarlos/smush_extra_slots_effect_fix": "Extra Slot FX Fix",
         "coolsonickirby/unique-victory": "Unique Victory", "puli2004/unique-victory-result-updated-": "Unique Victory",
         "hdr-development/hdr-releases": "HDR", "hdr-development/hewdraw-remix": "HDR",
         "jam1garner/replace_music": "Replace Music", "jugeeya/ultimatetrainingmodpack": "Training Modpack",
         "ultimate-research/motion_lib": "Motion Library", "thatnintendonerd/camera_free": "Camera Free",
         "blaze240/additionalslots_victoryfix": "Additional Slots Victory Fix",
         "dewgaming/single-slot-announcer-adder": "Single Slot Announcer Adder",
         **{n + "/stage-alts-2": "Stage Alts" for n in ("blu-dev", "wuboyth", "hdr-development")}}
HINTS = {"arcropolis": "ARCropolis", "skyline": "Skyline", "ozone": "Ozone", "smashline": "Smashline",
         "smashline2": "Smashline", "smashlinehook": "Smashline Hook", "nrohook": "NRO Hook",
         "thecskcollection": "The CSK Collection", "cskcollection": "The CSK Collection",
         "csk": "The CSK Collection", "onesloteffects": "One Slot Effects", "onesloteff": "One Slot Effects",
         "oneslotvictory": "One Slot Victory Theme", "additionalslotsvictoryfix": "Additional Slots Victory Fix",
         "stageconfig": "Stage Config", "stagealts": "Stage Alts", "stagealt": "Stage Alts",
         "configstage": "Stage Config", "configparam": "ParamConfig", "paramconfig": "ParamConfig",
         "arcrandomizer": "ARC Randomizer", "acmdhook": "ACMD Hook", "dionysus": "Dionysus",
         "paramhook": "Param Hook", "smashlineplugin": "Smashline", "imguismash": "ImGui Smash",
         "spicyspirits": "Spicy Spirits", "sharefiles": "Shared Files", "ssbudionysus": "Dionysus",
         "onesloteffect": "One Slot Effects", "oneslotvictorythemes": "One Slot Victory Theme",
         "cssslotredirection": "CSS Slot Redirection", "motivation": "Motivational Quotes",
         "csscontrols": "CSS Controls", "hazardtoggle": "Hazard Toggle", "unlockcamera": "Unlock Camera"}


def hint(s):
    name = re.sub(r"[\s_\[\]-]", "", s.casefold()).removeprefix("lib").removesuffix(".nro").removesuffix(".toml")
    return HINTS.get(name.replace("1slot", "oneslot"))


def classify(raw):
    parsed = req._requirement(raw)
    if not parsed:
        return
    _, label, target = parsed
    target = req.SUPPORT.get(target, target)
    if isinstance(raw, list):
        url = raw[1] if len(raw) > 1 else ""
    else:
        url = raw.get("_sUrl") or raw.get("_sLink") or raw.get("_sProfileUrl")
    try:
        location = urlsplit(str(url or "").strip())
        repo = "/".join(location.path.lower().strip("/").split("/")[:2]) if location.hostname == "github.com" else ""
    except ValueError:
        repo = ""
    component = TARGETS.get(target) or GAMES.get(target) or REPOS.get(repo) or hint(label)
    if not component and label.lower().startswith(("slot redirection plugin", "css redirection")):
        component = "CSS Slot Redirection"
    if not component and label.lower().startswith("libsmashline_hook.nro "):
        component = "Smashline Hook"
    if target in req.BUILTIN:
        action = "SSU built-in handling"
    elif target in req.SUPPORT_TITLES:
        action = "Verified support installer"
    elif target in req.OPTIONAL:
        action = "Optional plugin installer"
    elif isinstance(target, int):
        action = "GameBanana listing"
    else:
        action = "External or version-specific"
    return label, component, action, target


def safe(value):
    # All names and labels are untrusted CSV cells.
    clean = " ".join(str(value).replace("\x00", "").split())
    return "'" + clean if clean.startswith(("=", "+", "-", "@")) else clean


def write_csv(root, name, header, rows):
    with (root / name).open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(header)
        writer.writerows([[safe(v) for v in row] for row in rows])


def review_note(raw, component):
    """Keep version hints, never log arbitrary author URLs or query strings."""
    if isinstance(raw, list):
        url = raw[1] if len(raw) > 1 else ""
    else:
        url = raw.get("_sUrl") or raw.get("_sLink") or raw.get("_sProfileUrl")
    where = str(url or "").strip().lower().split("?")[0].split("#")[0]
    tag = re.search(r"/releases/(?:tag|download)/([\w.+-]{1,32})(?:/|$)", where)
    version = tag[1] if tag else ""
    if component == "Ozone":
        note = "Loader requirement. Check plugin features and the SSU runtime."
    elif version:
        note = "Version-specific link. Verify before mapping to the current plugin."
    elif not where:
        note = "Name only. Verify which release the author intended."
    elif component == "Stage Alts":
        note = "Check the selected variant and the stage-alts configuration outside HDR."
    elif component == "Dionysus":
        note = "Check which variant uses the expansion and validate its supporting files."
    elif component == "CSS Slot Redirection":
        note = "Check the selected folder and whether the plugin is bundled."
    else:
        note = "Review the source, compatible version and install layout."
    return version, note


def report(root, dest):
    dest.mkdir(parents=True, exist_ok=True)
    by_type = {kind: records(root, folder) for kind, folder in CHANNELS.items()}
    summary = {"scanned": {k: len(v) for k, v in by_type.items()}}
    found = collections.defaultdict(lambda: collections.defaultdict(set))
    details, leads, binaries = [], [], collections.defaultdict(set)
    potential, review = [], []
    for kind, table in by_type.items():
        for mid, row in table.items():
            link = f"https://gamebanana.com/{kind.lower()}s/{mid}"
            title = row.get("_sName") or "Name unavailable"
            linked = set()
            for raw in row.get("_aRequirements") or []:
                info = classify(raw)
                if info is None:
                    continue
                label, component, route, target = info
                if component:
                    linked.add(component)
                    found[component][kind].add(link)
                    found[component][route].add(link)
                    if kind == "Mod" and target is None:
                        version, note = review_note(raw, component)
                        review.append((component, title, mid, label, version, note, link))
                # Retain all author declarations, including unresolved non-plugins.
                details.append((kind, mid, title, label, component or "", route, link))
            tags = {REPOS.get(x) for x in row["repos"]}
            tags.update(hint(n) for n in row["terms"] + row["nros"])
            tags.update(GAMES.get(n) for n in row["references"])
            tags.discard(None)
            for component in tags - linked:
                found[component]["mention"].add(link)
            for name in row["nros"]:
                binaries[name].add(link)
            if (row["nros"] or row["category"] == "Skyline" or
                    re.search(r"\b(?:OpenSmash|plugin|smashline|dionysus|skyline)\b",title,re.I)):
                potential.append((kind, title, row.get("category", ""), "Yes" if row.get("_bIsObsolete") else "",
                                  ", ".join(row["nros"]), link))
            if linked or tags or row["nros"]:
                leads.append((kind, title, ", ".join(sorted(linked)), ", ".join(sorted(tags - linked)),
                              ", ".join(row["nros"]), link))
    counts = []
    for name, parts in found.items():
        direct = parts["Mod"] | parts["Sound"] | parts["Tool"]
        counts.append((name, len(parts["Mod"]), len(parts["Sound"]), len(parts["Tool"]),
                       len(parts["mention"]), len(parts["External or version-specific"]),
                       len(parts["Optional plugin installer"]),
                       ", ".join(sorted(k for k, items in parts.items() if k not in (*CHANNELS, "mention") and items)),
                       min(direct or parts["mention"])))
    counts.sort(key=lambda r: (-sum(r[1:4]), -r[4], r[0]))
    write_csv(dest, "components.csv", ["Component", "Mods declaring", "Sounds declaring", "Tools declaring",
              "Mentions only", "External declarations", "Local optional installer", "SSU routes", "Example"], counts)
    write_csv(dest, "requirements.csv", ["Type", "ID", "Listing", "Requirement", "Component", "SSU route", "Source"],
              details)
    write_csv(dest, "leads.csv", ["Type", "Listing", "Declared", "Mention only", "Plugin filenames", "Source"], leads)
    write_csv(dest, "candidates.csv", ["Type", "Listing", "Category", "Marked obsolete", "Plugin filenames", "Source"],
              potential)
    write_csv(dest, "filenames.csv", ["Filename mentioned", "Listings", "Example"],
              [(n, len(v), min(v)) for n, v in sorted(binaries.items(), key=lambda e: (-len(e[1]), e[0]))])
    write_csv(dest, "needs-review.csv", ["Component", "Mod", "ID", "Listed requirement", "Linked tag",
              "Review", "Source"], sorted(review))
    summary.update(declarations=len(details), listings_declaring=len({r[-1] for r in details}),
                   recognized_component_listings=len({r[-1] for r in details if r[4]}),
                   candidates=len(potential), filename_hints=len(binaries), linked_or_mentioned=len(leads),
                   mod_listings_recognized=len({r[1] for r in details if r[0] == "Mod" and r[4]}),
                   mod_listings_for_review=len({r[2] for r in review}),
                   review_groups=len({r[0] for r in review}),
                   versioned_mod_references=len({(r[0], r[2]) for r in review if r[4]}))
    (dest / "scan.json").write_text(json.dumps(summary, indent=2)+"\n", encoding="utf8")
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fetch", action="store_true", help="Read public metadata into a fresh snapshot")
    options = parser.parse_args()
    if options.fetch:
        refresh(options.snapshot)
    report(options.snapshot, options.output)
