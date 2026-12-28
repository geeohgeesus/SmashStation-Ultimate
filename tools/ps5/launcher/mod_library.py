"""OpenSmash folder order, conflicts, GameBanana updates and portable mod lists."""
import json
import os
import re
import stat
import mods
import service_mods as library
from launch_io import reader
from mod_compat import active_folders, library_folders, ordered_folders, entry_stat
from startup_build import write_atomic


def source(key):
    match = re.fullmatch(r"([0-9]+)-([0-9]+)-([0-9a-f]{32})", key)
    if not match:
        raise ValueError("Invalid mod source in library")
    return int(match[1]), int(match[2]), match[3]


def folder_rows(book):
    """One entry per desktop folder, with an ID independent of display names."""
    labels = library.folder_labels(book)
    active = set(ordered_folders(book, book["enabled"]))
    rows = {}
    for key, sub in library_folders(book):
        mid, fid, digest = source(key)
        if not re.fullmatch("[0-9]{3,}", sub):
            raise ValueError("Invalid mod folder in library")
        entry = book["installed"][key]
        rows[key + "/" + sub] = dict(name=labels[key, sub], title=entry["title"], author=entry.get("author", ""),
                                    file=entry["file"], file_id=fid, gamebanana=mid, md5=digest,
                                    enabled=(key, sub) in active)
    return rows


def list_dir():
    return os.path.join(library.ROOT, "lists")


def export_list():
    rows = folder_rows(library.state())
    # The desktop list keys are human-readable folder names. Never export
    # the console's internal checksum/subfolder as the display name.
    named = {entry["name"]: entry for entry in rows.values()}
    data = mods.shared_list({"order": list(named), "mods": named})
    folder = list_dir()
    os.makedirs(folder, exist_ok=True)
    i = 1
    while os.path.exists(os.path.join(folder, "OpenSmash-%03d.json" % i)):
        i += 1
    path = os.path.join(folder, "OpenSmash-%03d.json" % i)
    write_atomic(path, json.dumps(data, indent=1).encode("utf-8"))
    return path


def lists():
    os.makedirs(list_dir(), exist_ok=True)
    return sorted(n for n in os.listdir(list_dir()) if n.lower().endswith(".json") and
                  stat.S_ISREG(entry_stat(os.path.join(list_dir(), n)).st_mode))


def read_list(name):
    if name not in lists():
        raise ValueError("Choose a JSON file in the lists folder.")
    with reader(os.path.join(list_dir(), name)) as f:
        raw = f.read((4 << 20) + 1)
    if len(raw) > (4 << 20):
        raise ValueError("Mod list exceeds 4 MiB.")
    data = json.loads(raw.decode("utf-8-sig"))
    if (not isinstance(data, dict) or data.get("format") != mods.LIST_FORMAT or
            data.get("version", 1) != 1 or not isinstance(data.get("mods"), list)):
        raise ValueError("Choose a version 1 OpenSmash mod list.")
    for row in data["mods"]:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"]:
            raise ValueError("A mod is missing its folder name.")
        if not isinstance(row.get("enabled", True), bool):
            raise ValueError("Expected an on or off value for each mod.")
        for field in ("gamebanana", "file_id"):
            if row.get(field) and not re.fullmatch("[1-9][0-9]{0,17}", str(row[field])):
                raise ValueError("Invalid GameBanana ID in the list.")
        if row.get("md5") and not re.fullmatch("[a-fA-F0-9]{32}", str(row["md5"])):
            raise ValueError("Invalid file checksum in the list.")
    return data["mods"]


def conflicts(book):
    # Use OpenSmash's own path normalization and winner rules.
    rows = folder_rows(book)
    class LocalTree:
        mods = os.path.join(library.ROOT, "files")
        def load(self):
            return {"order": list(rows), "mods": rows}
    for item in mods.conflicts(LocalTree()):
        yield item["path"], [rows[path]["name"] for path in item["mods"]]


def save_selection(book, order, switches, progress=None):
    previous = folder_rows(book)
    if len(order) != len(previous) or set(order) != set(previous) or not set(switches) <= set(order):
        raise ValueError("The mod library changed. Select the folders again.")
    enabled, selected = [], {}
    for path in order:
        if switches.get(path, previous[path]["enabled"]):
            key, sub = path.split("/")
            if key not in selected:
                enabled.append(key)
                selected[key] = []
            selected[key].append(sub)
    for key, subs in selected.items():
        entry = book["installed"][key]
        entry["selected_folders"] = subs
        entry["selected_folders"] = active_folders(entry)
    book["folder_order"] = order
    return library.apply_enabled(book, enabled, progress)


def import_list(rows, fetch, progress=None):
    """Fetch each missing pack once. Never turn on a partial selection after a failed download."""
    requested = {}
    for row in rows:
        if row.get("gamebanana"):
            ident = int(row["gamebanana"]), int(row.get("file_id") or 0)
            checksum = str(row.get("md5") or "").lower()
            if checksum and requested.get(ident) and requested[ident] != checksum:
                raise ValueError("The list requests two versions of the same file.")
            requested[ident] = checksum or requested.get(ident, "")
    book = library.state()
    downloaded = 0
    for (mid, fid), digest in requested.items():
        have = [source(k) for k in book["installed"]]
        if any(m == mid and (not fid or f == fid) and (not digest or d == digest) for m, f, d in have):
            continue
        key = fetch(mid, fid, digest)
        if not key:
            raise InterruptedError("Import canceled. Your active selection is unchanged.")
        got, file_id, md5 = source(key)
        if got != mid or fid and fid != file_id or digest and digest != md5:
            raise ValueError("Downloaded file differs from the shared list.")
        downloaded += 1
        book = library.state()
    present = folder_rows(book)
    group_sizes = {}
    for entry in present.values():
        group = entry["gamebanana"], entry["file_id"]
        group_sizes[group] = 1 + group_sizes.get(group, 0)
    changes, missing = {}, []
    for row in rows:
        mid, fid = int(row.get("gamebanana") or 0), int(row.get("file_id") or 0)
        digest = str(row.get("md5") or "").lower()
        choices = [p for p, e in present.items() if p not in changes
                   and (not mid or mid == e["gamebanana"]) and (not fid or fid == e["file_id"])
                   and (not digest or digest == e["md5"])]
        path = next((p for p in choices if present[p]["name"] == row["name"]), None)
        if (path is None and mid and len(choices) == 1 and
                group_sizes.get((mid, present[choices[0]]["file_id"]), 0) == 1):
            path = choices[0]
        if path is None:
            missing.append(row["name"])
        else:
            changes[path] = row.get("enabled", True)
    if changes:
        # Import-list on desktop keeps the unlisted folders and their switches.
        order = list(changes) + [p for p in present if p not in changes]
        save_selection(book, order, changes, progress)
    return downloaded, len(changes), missing


def updates(book, lookup, progress=None):
    pages, newer, unavailable = {}, [], []
    for key, entry in book["installed"].items():
        mid, fid, _ = source(key)
        if mid not in pages:
            if progress:
                progress("Checking " + entry["title"])
            try:
                pages[mid] = lookup(mid)
            except (OSError, KeyError, ValueError):
                pages[mid] = None
                unavailable.append(entry["title"])
        page = pages[mid]
        if page:
            latest = mods.newest_update(page.get("_aFiles") or [], fid)
            if latest and not any(source(k)[:2] == (mid, int(latest["_idRow"])) for k in book["installed"]):
                newer.append((key, page, latest))
    return newer, unavailable


def replace_version(old, new, progress=None):
    """Match pack variants by leaf name and keep the original download disabled."""
    book = library.state()
    if old == new or old not in book["enabled"]:
        return
    old_entry, new_entry = book["installed"][old], book["installed"][new]
    if source(old)[0] != source(new)[0]:
        raise ValueError("Update belongs to a different GameBanana page.")
    rows = folder_rows(book)
    changes = {old + "/" + sub: False for sub in old_entry["folders"]}
    mapping = {}
    for sub in active_folders(old_entry):
        choices = [s for s in new_entry["folders"] if (len(new_entry["folders"]) == len(old_entry["folders"]) == 1 or
                   new_entry.get("leaves", {}).get(s, s) == old_entry.get("leaves", {}).get(sub, sub))]
        if len(choices) != 1 or choices[0] in mapping.values():
            raise ValueError("New folder choices differ. Download saved. Select the variants in Installed.")
        mapping[sub] = choices[0]
    changes.update({new + "/" + s: s in mapping.values() for s in new_entry["folders"]})
    order = list(rows)
    for src, dst in mapping.items():
        a, b = order.index(old + "/" + src), order.index(new + "/" + dst)
        order[a], order[b] = order[b], order[a]
    return save_selection(book, order, changes, progress)
