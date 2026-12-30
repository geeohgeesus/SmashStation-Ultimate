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
    if re.fullmatch(r"0-[12]-[0-9a-f]{32}", key):
        return None, None, None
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


def order_plan(book, profiles=None):
    """Order required providers before their consumers. Never choose a variant,
    substitute a different version, or assign priority from an overlap alone.
    Returns a proposed folder order, moves, open issues and coverage notes.
    """
    import mod_requirements as req
    if book.get("play_mode", "regular") != "regular":
        raise ValueError("Choose Regular to edit individual mods.")
    profiles = profiles or {}
    rows = folder_rows(book)
    order = list(rows)
    active = {k: [] for k in book["enabled"]}
    for i, path in enumerate(order):
        if rows[path]["enabled"]:
            active[path.split("/")[0]].append(i)
    if any(not slots for slots in active.values()):
        raise ValueError("The active folders changed. Reopen Installed.")
    titles = {key: book["installed"][key]["title"] for key in active}
    requires = {key: set() for key in active}
    linked = {key: set() for key in active}
    issues, notes, moves = [], [], []
    support = {}
    for key in active:
        entry = book["installed"][key]
        mid = source(key)[0]
        needs = profiles.get(mid, (entry.get("guide") or {}).get("requirements"))
        if needs is None and not entry.get("standalone"):
            notes.append(titles[key] + " - no requirement list available. Check the author's instructions.")
        for rank, name, target in req.requirements({"_idRow": mid}, mid, needs or ()):
            if rank != 0 or target in req.BUILTIN:
                continue
            if target in req.SUPPORT_TITLES:
                if target not in support:
                    import skyline_deps
                    support[target] = target in skyline_deps.available(library.ROOT, {target})
                if not support[target]:
                    issues.append("%s needs %s. Check the support file in Plugins." % (titles[key], name))
                continue
            if isinstance(target, int):
                providers = [k for k in active if source(k)[0] == target]
            elif target in req.OPTIONAL:
                from mod_compat import plugin_files
                module = "gb_" + req.OPTIONAL[target].digest
                providers = [k for k in active if any(n == module and owner in active_folders(book["installed"][k])
                                for n, owner, _ in plugin_files(book["installed"][k]))]
            else:
                notes.append(titles[key] + " - verify external requirement " + name + ".")
                continue
            if key in providers:
                continue
            if not providers:
                status = req.action(target, book, set())
                issues.append("%s needs %s (%s)." % (titles[key], name,
                              "installed but off" if status == "Installed" else "no active provider"))
            elif len(providers) > 1:
                issues.append("%s needs %s. Multiple active matches, choose manually - %s" %
                              (titles[key], name, ", ".join(book["installed"][k]["file"] for k in providers)))
            else:
                parent = providers[0]
                requires[key].add(parent)
                linked[key].add(parent)
                linked[parent].add(key)

    # Sort each connected set separately. Disabled and unrelated folders
    # keep their exact slots, even if the old order interleaves packs.
    seen = set()
    for start in active:
        if start in seen or not linked[start]:
            continue
        group, pending = set(), [start]
        while pending:
            k = pending.pop()
            if k in group:
                continue
            group.add(k)
            pending.extend(linked[k] - group)
        seen.update(group)
        positions = sorted(i for k in group for i in active[k])
        waiting = {k: list(reversed(active[k])) for k in group}
        placed, picked = set(), []
        while waiting:
            ready = [k for k in waiting if requires[k] <= placed]
            if not ready:
                issues.append("Circular requirements. Order kept for " +
                              ", ".join(titles[k] for k in sorted(group, key=lambda k: active[k][0])) + ".")
                break
            k = min(ready, key=lambda k: waiting[k][-1])
            picked.append(order[waiting[k].pop()])
            if not waiting[k]:
                del waiting[k]
                placed.add(k)
        else:
            for k in sorted(group, key=lambda k: active[k][0]):
                for parent in sorted(requires[k], key=lambda p: active[p][0]):
                    if active[parent][-1] > active[k][0]:
                        moves.append(titles[parent] + " before " + titles[k])
            for i, path in zip(positions, picked):
                order[i] = path
    return order, moves, issues, notes


def save_order(book, order, progress=None):
    """Commit a preview once, only against the library it was computed for."""
    current = library.state()
    if current != book or current.get("play_mode", "regular") != "regular":
        raise ValueError("The library changed. Reopen Mod tools to check the new order.")
    rows = folder_rows(current)
    if len(order) != len(rows) or set(order) != set(rows):
        raise ValueError("The proposed order does not match the installed folders.")
    if any(a != b and not rows[a]["enabled"] for a, b in zip(rows, order)):
        raise ValueError("Auto-sort cannot move disabled folders.")
    if list(rows) != order:
        save_selection(current, order, {}, progress)


def save_selection(book, order, switches, progress=None, *, review=None):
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
    book = dict(book, installed=book["installed"].copy())
    for key, subs in selected.items():
        book["installed"][key] = dict(book["installed"][key])
        entry = book["installed"][key]
        entry["selected_folders"] = subs
        entry["selected_folders"] = active_folders(entry)
    book["folder_order"] = order
    if review:
        changed = {path.partition("/")[0] for path in order if switches.get(path) and not previous[path]["enabled"]}
        if changed and not review(dict(book, enabled=enabled), changed):
            raise InterruptedError("Selection cancelled. Installed files are unchanged.")
    return library.apply_enabled(book, enabled, progress)


def import_list(rows, fetch, progress=None, *, review=None):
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
        save_selection(book, order, changes, progress, review=review)
    return downloaded, len(changes), missing


def _number(value):
    return int(value) if str(value).isascii() and str(value).isdigit() and len(str(value)) <= 12 else 0


def _superseded(file):
    return bool(re.search(r"\b(outdated|obsolete|deprecated|old version|previous version)\b",
                          str(file.get("_sDescription") or ""), re.I))


def archives(page):
    """Prefer current files, newest upload first. Keep distinct variants selectable."""
    import mod_warnings
    common = mod_warnings.profile(page)
    files = [f for f in page.get("_aFiles") or [] if isinstance(f, dict) and not f.get("_bIsArchived")
             and str(f.get("_sFile", "")).lower().endswith(library.IMPORT_FORMATS)]
    files.sort(key=lambda f: (_superseded(f), -_number(f.get("_tsDateAdded")), -_number(f.get("_idRow"))))
    result = []
    for i, f in enumerate(files):
        badge = ""
        if f.get("_sAvResult") not in ("clean", "", None):
            badge = "Unavailable"
        elif page.get("_bIsObsolete"):
            badge = "Obsolete"
        elif _superseded(f):
            badge = "Older"
        elif not i and len(files) > 1 and _number(f.get("_tsDateAdded")):
            badge = "Newest"
        row = dict(f, _ssuRank=badge)
        row["_ssuWarnings"] = mod_warnings.download(row, common)
        result.append(row)
    return result


def unavailable_reason(page):
    rows = page.get("_aFiles") or []
    if rows and all(isinstance(f,dict) and f.get("_bIsArchived") for f in rows):
        return "All downloads are archived. The author has no current file here."
    return ("No ZIP, 7z, RAR or NRO file is listed." if rows else
            "There are no current downloads on this GameBanana page.")


def _variant(filename):
    # Only collapse explicit version suffixes. Slot numbers and labels such as
    # "Echo" and "WiFi" are part of the identity of a file.
    stem = os.path.splitext(filename)[0].casefold()
    return re.sub(r"[-_ .]+(?:v(?:ersion)?[-_ .]*[0-9]+(?:[._-][0-9]+)*|[0-9]+(?:[._][0-9]+){1,3})$", "", stem)


def update_files(page, key, entry):
    _, fid, checksum = source(key)
    files = [f for f in archives(page) if f["_ssuRank"] not in ("Older", "Obsolete") and _number(f.get("_idRow"))]
    current = next((f for f in files if _number(f["_idRow"]) == fid), None)
    new_digest = str((current or {}).get("_sMd5Checksum") or "").lower()
    date = _number(entry.get("uploaded")) or _number((current or {}).get("_tsDateAdded"))
    newer = []
    for f in files:
        uploaded, candidate = _number(f.get("_tsDateAdded")), _number(f["_idRow"])
        if candidate == fid or str(f.get("_sMd5Checksum") or "").lower() == checksum:
            continue
        if (date and uploaded and (uploaded,candidate) <= (date,fid)) or (not (date and uploaded) and candidate <= fid):
            continue
        newer.append(f)
    old = _variant(entry.get("file") or (current or {}).get("_sFile", ""))
    same = [f for f in newer if old and _variant(f["_sFile"]) == old]
    # An author can fix an older upload in place and publish a newer release
    # on the same page. Prefer the newer release of the selected variant.
    if current and not same and re.fullmatch("[0-9a-f]{32}", new_digest) and new_digest != checksum:
        return [current]
    # An active sibling upload is not evidence of a replacement. If the old
    # file disappeared, offer the surviving choices for explicit review.
    choices = {}
    for file in (same if same or current else newer):
        # Multiple versions of the same file share one update row. Preserve
        # named alternatives when the author uses identical filenames.
        label = str(file.get("_sDescription") or "").strip().casefold()
        label = re.sub(r"\b(?:version\s*|v)?\d+(?:[._]\d+)+\b", "", label).strip()
        choices.setdefault((_variant(file["_sFile"]), label), file)
    return list(choices.values())


def updates(book, lookup, progress=None):
    pages, newer, unavailable = {}, [], []
    for key, entry in book["installed"].items():
        mid, _, _ = source(key)
        if not mid or key in book.get("pending_delete", ()):
            continue
        if mid not in pages:
            if progress:
                progress("Checking " + entry["title"])
            try:
                pages[mid] = lookup(mid)
            except (OSError, KeyError, ValueError, RuntimeError, TypeError, AttributeError):
                pages[mid] = None
        page = pages[mid]
        if not page:
            unavailable.append(entry["title"])
        else:
            choices = update_files(page, key, entry)
            if not any(f["_ssuRank"] in ("", "Newest") for f in archives(page)) or (
                    choices and choices[0]["_ssuRank"] == "Unavailable"):
                if entry["title"] not in unavailable:
                    unavailable.append(entry["title"])
                continue
            for latest in choices:
                if latest["_ssuRank"] == "Unavailable":
                    continue
                candidate = int(latest["_idRow"])
                digest = str(latest.get("_sMd5Checksum") or "").lower()
                if not any(source(k)[:2] == (mid, candidate) and (not digest or source(k)[2] == digest)
                           for k in book["installed"]):
                    newer.append((key, page, latest))
    return newer, unavailable


def replace_version(old, new, progress=None, *, review=None):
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
    return save_selection(book, order, changes, progress, review=review)
