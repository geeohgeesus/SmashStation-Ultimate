"""Audit a saved GameBanana index with the SSU installer's metadata and filename checks.

Use ps5_mod_catalog.py and optionally ps5_mod_manifests.py to prepare the input.
No downloads are made here. Listings do not prove that an archive or match will load.
"""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys

TOOLS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TOOLS / "ps5/launcher"), str(TOOLS)]
import service_mods as installer
import mod_library
import mod_requirements as req
import mods


def inspect_list(path):
    names = path.read_text(encoding="utf8",errors="replace").splitlines()
    paths, roots, arenas, flags = set(), set(), set(), set()
    if len(names) > 16000:
        flags.add("Over entry limit")
    for name in names:
        if not name or name.endswith(("/", "\\")):
            continue
        try:
            parts = installer.archive_path(name, inspect_plugins=True, classify_desktop=True)
        except (ValueError, UnicodeError):
            flags.add("Path needs review")
            continue
        norm = "/".join(parts).casefold()
        if norm in paths:
            flags.add("Duplicate path")
        paths.add(norm)
        if norm.endswith(installer.DESKTOP_LIBRARIES):
            flags.add("Desktop libraries")
        if norm.endswith(".nro") and "prebuilt;" not in parts[:-1]:
            flags.add("Plugin")
        if norm.endswith((".zip",".7z",".rar")):
            flags.add("Nested archive")
        if parts[-1].lower() == "config.json":
            flags.add("Config")
        if parts[-1].lower() == "config_param.toml":
            flags.add("Param config")
        for i, piece in enumerate(parts[:-1]):
            if piece.lower() not in mods.ROOTS:
                continue
            roots.add("/".join(parts[:i]))
            if piece.lower() == "stage" and len(parts) > i+2:
                arenas.add(parts[i+1].lower())
            break
    if len(arenas) > 1:
        flags.add("Multiple stage folders")
    if len(roots) > 1:
        flags.add("Multiple roots")
    if not roots and not flags.intersection(("Plugin","Param config")):
        flags.add("No standard root")
    return flags, len(paths)


def file_status(f):
    if f.get("_bIsArchived"):
        return "Archived"
    if not str(f.get("_sFile","")).lower().endswith((".zip",".7z",".rar")):
        return "Other format"
    try:
        installer.download_info(f)
        if not str(f["_idRow"]).isdecimal():
            return "Missing file ID"
    except (ValueError, KeyError, TypeError, OverflowError):
        if f.get("_sAvResult") not in (None,"","clean"):
            return "File scan status"
        if isinstance(f.get("_nFilesize"),int) and f["_nFilesize"] > 0x7fffffff:
            return "Over download limit"
        return "Check metadata"
    return "Candidate"


def field(s):
    s = " ".join(str(s or "").split())
    return "'" + s if s.startswith(("=","+","-","@")) else s


def run(folder):
    pages = sorted(folder.glob("page-*.json"))
    if not pages:
        raise ValueError("No index pages")
    raw = [json.loads(p.read_text(encoding="utf8")) for p in pages]
    expected = raw[0]["count"]
    total = sum(len(p["rows"]) for p in raw)
    index = {row["_idRow"]:row for p in raw for row in p["rows"]}
    summary = dict(expected=expected,pages=len(pages),records=total,unique=len(index))
    files, by_mod, targets, extensions, patterns = (Counter() for _ in range(5))
    num_lists = num_paths = 0
    grouped = defaultdict(Counter)
    with (folder/"SSU-catalog.csv").open("w",encoding="utf-8-sig",newline="") as out:
        sheet = csv.writer(out)
        sheet.writerow(["Submission","Name","Category","Current download metadata","Eligible files","All files",
                        "Required","Other requirements","External or missing targets","File lists read",
                        "Layout observations","Submission page","Author marked obsolete",
                        "Why no eligible file","First file ID","Sort basis"])
        for mid, mod in sorted(index.items()):
            counts, flags = Counter(), set()
            seen = 0
            for f in mod["_aFiles"]:
                counts[file_status(f)] += 1
                extensions[Path(f["_sFile"]).suffix.lower()[:15]] += 1
                ident = str(f.get("_idRow"))
                if not ident.isdecimal() or f.get("_bIsArchived"):
                    continue
                path = folder/"lists"/(ident+".txt")
                if path.is_file():
                    kinds,n = inspect_list(path)
                    num_lists += 1
                    num_paths += n
                    patterns.update(kinds)
                    flags.update(kinds)
                    seen += 1
            files.update(counts)
            cases = []
            if not counts["Candidate"]:
                cases.append("No current archive")
            elif counts["Candidate"] >= 2:
                cases.append("File choice")
            else:
                cases.append("One file")
            if mod.get("_bIsObsolete"):
                cases.append("Obsolete")
            if seen:
                cases.append("List checked")
            deps = req.requirements(mod, mid)
            needed = [s for rank,s,_ in deps if not rank]
            others = [s for rank,s,_ in deps if rank]
            if deps:
                cases.append("Lists dependencies")
            unknown = []
            for rank, name, dest in deps:
                if dest in req.BUILTIN:
                    label = "Built in"
                elif isinstance(dest,str):
                    label = "Support file"
                elif dest in index:
                    label = "Linked submission"
                    if not any(file_status(f) == "Candidate" for f in index[dest]["_aFiles"]):
                        label = "Linked without archive"
                        unknown.append(name)
                else:
                    label = "Outside index" if dest else "External or text"
                    unknown.append(name)
                targets[label] += 1
            if unknown:
                cases.append("Review dependencies")
            if "No standard root" in flags:
                cases.append("Nonstandard")
            by_mod.update(cases)
            group = mod["category"] or "Uncategorized"
            grouped[group].update(cases+["Count"])
            ranked = mod_library.archives(mod)
            first = ranked[0] if ranked else {}
            reason = ""
            if mod.get("_bIsObsolete"):
                reason = "Author marked obsolete"
            elif not counts["Candidate"]:
                reason = " | ".join(sorted(counts)) or "No files"
            elif first.get("_ssuRank") in ("Unavailable", "Older"):
                reason = "Top file " + first["_ssuRank"].lower()
            elif first and file_status(first) != "Candidate":
                reason = file_status(first)
            if reason:
                first = {}
            basis = ("Upload date and ID" if first.get("_tsDateAdded") else "File ID") if first else ""
            sheet.writerow([mid,field(mod.get("_sName")),field(group),cases[0],counts["Candidate"],len(mod["_aFiles"]),
                            field(" | ".join(needed)),field(" | ".join(others)),field(" | ".join(unknown)),seen,
                            field(" | ".join(sorted(flags))),"https://gamebanana.com/mods/"+str(mid),
                            "Yes" if mod.get("_bIsObsolete") else "", reason, field(first.get("_idRow")), basis])
    summary.update(submissions=by_mod,files=files,extensions=extensions,requirements=targets,
                   manifests=num_lists,paths=num_paths,layouts=patterns,categories=grouped)
    (folder/"summary.json").write_text(json.dumps(summary,indent=2,sort_keys=True),encoding="utf8")
    print({k:v for k,v in summary.items() if k!="categories"})
    print("Stages", grouped["Stages"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    run(parser.parse_args().folder)
