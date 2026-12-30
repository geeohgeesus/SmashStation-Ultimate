"""UI results for a single SSU session. Never stored in the online mod list."""
import json
import os
import stat
from mod_compat import ordered_folders, plugin_files, guest_digest, entry_stat

# Keep the numeric values aligned with runtime/ps5/services.h.
OFF, START, LOADED, STOP, PARTIAL, FAILED, SKIPPED, CHANGED = range(1, 9)
LABELS = ("", "Off", "Starts after restart", "Loaded", "Off after restart",
          "Partly loaded", "Failed", "Skipped", "Changes after restart")
REASONS = {
    "overridden": "a later folder replaces the same file. Check Load order",
    "stream": "the target stream is missing and this stream type cannot be added",
    "stream_pair": "a new music track needs matching .nus3audio and .nus3bank files",
    "stream_format": "the new audio or bank file has an invalid NUS3 header",
    "stream_name": "the music stream path exceeds 255 bytes",
    "effects": "the effect requires One Slot Effects",
    "folder": "the game has no matching folder. Check the pack's config.json",
    "empty_slot": "the costume slot reuses another file",
    "target": "the original file is missing",
    "merge": "a patch could not merge with the selected files",
    "region": "the file targets another game language",
    "unknown": "no reason recorded in this older build. Check SSU Log/launch.log",
}
ORDER_HELP = "Open Installed > Options > Mod tools to check conflicts or sort folders. The last replacement wins."


def _resource_results(report):
    grouped = {}
    results = report.get("resource_results", {})
    for folder, values in results.items():
        target = grouped.setdefault(folder.partition("/")[0], {})
        for name, value in values.items():
            if (name in ("resources", "unresolved_share", "shared", "loose_voice") or name in REASONS) and type(value) is int and value > 0:
                target[name] = target.get(name, 0) + value
    # Existing overlays predate reason codes. Never infer a complete failure from these.
    for folder, paths in report.get("skipped", {}).items():
        if folder not in results and isinstance(paths, list) and paths:
            target = grouped.setdefault(folder.partition("/")[0], {})
            target["unknown"] = target.get("unknown", 0) + len(paths)
    return grouped


def mounted(book, folder):
    """Only call after opening a verified overlay. Read once, off the render thread."""
    try:
        with open(os.path.join(folder, "applied.json"), "rb") as f:
            raw = f.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("Oversized resource report")
        counts = _resource_results(json.loads(raw.decode("utf-8")))
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, MemoryError):
        return {k: (LOADED, "Mounted. No per-file report available for this selection.") for k in book["enabled"]}
    results = {}
    for key in book["enabled"]:
        entry = book["installed"][key]
        stats = counts.get(key, {})
        reasons = [(code, stats[code]) for code in REASONS if stats.get(code)]
        missing = stats.get("unresolved_share", 0)
        shared = stats.get("shared", 0)
        sharing = (" %d identical file%s shared with other folders." %
                   (shared, "" if shared == 1 else "s")) if shared else ""
        if stats.get("loose_voice"):
            sharing += " The announcer name is missing from the active voice bank. A loose clip was found."
        if not reasons and not missing:
            results[key] = (LOADED, "Mounted for this session." + sharing)
            continue
        total = stats.get("resources", 0)
        skipped = sum(n for _, n in reasons)
        state = PARTIAL
        if total and skipped == total and not (entry.get("skyline") or entry.get("profile")
                or entry.get("hdr") or stats.get("unknown")):
            state = SKIPPED if stats.get("overridden", 0) + stats.get("region", 0) == total else FAILED
        details = ["%d skipped because %s." % (n, REASONS[c]) for c, n in reasons]
        if missing:
            details.append("%d shared file reference%s unresolved. Check dependencies and costume slots." %
                           (missing, "" if missing == 1 else "s"))
        results[key] = (state, " ".join(details) + sharing)
    return results


def recovery(book):
    reason = os.environ.get("SSU_RECOVERY_STEP", "Skyline startup failed.")
    return {key: (SKIPPED, reason + " SSU opened without mods. Check SSU Log/launch.log.")
            for key in book["enabled"]}


def status(key, book, running, results, started):
    on = key in book["enabled"]
    if key in running:
        code, detail = results.get(key, (LOADED, "Mounted for this session."))
        if not on:
            return (STOP, detail + " Disabled for the next launch.") if code not in (FAILED, SKIPPED) else (OFF, detail)
        if started and book["generation"] != started[0]:
            # Compare priority only within the shared folders. Adding a new mod
            # must not mark every unrelated, running mod as changed.
            current = ordered_folders(book, book["enabled"])
            old = started[1]
            before = [p for p in old if p[0] == key]
            after = [p for p in current if p[0] == key]
            shared = set(old).intersection(current)
            def positions(rows):
                earlier, found = 0, []
                for pair in rows:
                    if pair in shared:
                        if pair[0] == key:
                            found.append(earlier)
                        earlier += 1
                return found
            if before != after or positions(old) != positions(current):
                return CHANGED, detail + " Restart SSU for the new folders or priority."
        return code, detail
    if on and key in results and results[key][0] in (FAILED, SKIPPED):
        return results[key]
    if on:
        return START, "Saved. Close and reopen SSU to load this mod."
    return OFF, "Choose Enable to use this mod."


# Installed folders are immutable. Reuse their normalized replacement paths
# across switch edits, bounded so a large library cannot stay resident.
_cache = {}


def forget_paths():
    _cache.clear()


def _paths(root, pair):
    import mods
    import stage_mods
    folder = os.path.join(root, "files", *pair)
    if folder in _cache:
        return _cache[folder]
    paths = {}
    for path, src in mods.mod_files(folder):
        base, region = mods.strip_region(path)
        if os.path.splitext(base)[1].lower() in mods.PATCHES or stage_mods.is_database(path):
            continue  # merged, not replaced
        paths[base.lower(), region or ""] = src
    if len(paths) <= 20000 and paths:
        if len(_cache) >= 256 or sum(map(len, _cache.values())) + len(paths) > 30000:
            forget_paths()
        _cache[folder] = paths
    return paths


def _same_resource(files, budget):
    """Return None for unverified overlaps. Never infer equality from size."""
    try:
        sizes = [entry_stat(src) for src in files]
        if not all(stat.S_ISREG(s.st_mode) for s in sizes):
            return None
        size = sizes[0].st_size
        if any(s.st_size != size for s in sizes):
            return False
        cost = 2 * (len(files) - 1) * size
        if budget is not None:
            if cost > budget[0]:
                return None
            budget[0] -= cost
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        for peer in files[1:]:
            with os.fdopen(os.open(files[0], flags), "rb") as left, os.fdopen(os.open(peer, flags), "rb") as right:
                remaining = size
                while remaining:
                    n = min(65536, remaining)
                    a, b = left.read(n), right.read(n)
                    if len(a) != n or len(b) != n:
                        return None
                    if a != b:
                        return False
                    remaining -= n
                if left.read(1) or right.read(1):
                    return None
        return True
    except (OSError, ValueError):
        return None


def record_shared(earlier, chosen, regional, skipped, count_result):
    """Compare each earlier owner against the actual final source for its slot.
    Count a shared success only when the winning file also mounted.
    """
    omitted = {owner: set(paths) for owner, paths in skipped.items()}
    for (base, region), copies in earlier.items():
        final = regional[base][region] if region else chosen[base]
        path, winner, name = final
        used = path not in omitted.get(name, ())
        for _, src, owner in copies:
            same = _same_resource((src, winner), None) if used else False
            count_result(owner, "shared" if same else "overridden")


def _roster_conflicts(book, changed, label):
    """Warn about different character definitions even if their files match."""
    from mod_compat import plugin_owners
    owners = {module: (key, sub) for module, key, sub in plugin_owners(book, book["enabled"])}
    if len(owners) < 2:
        return []
    import skyline_callbacks
    import csk
    try:
        rows = skyline_callbacks.ordered_registrations(owners)
    except (OSError, ValueError):
        # A running game may still be writing this optional diagnostic.
        return ["Character registrations unavailable. Check again after restarting SSU."]
    seen, lines = {}, []
    for row in rows:
        if row.get("kind") != "ui_chara_db":
            continue
        fields = row.get("set")
        if not isinstance(fields, dict):
            continue
        try:
            # Only compare actual definitions, never partial label/layout patches.
            uid = int(row["ui_chara_id"], 16)
            kind = int(fields["fighter_kind"][1], 16)
            start = fields.get("color_start_index", fields.get(hex(csk.COLOR_START)))
            slot = int(start[1]) if start else None
            if not (0 < uid < 1 << 40 and 0 < kind < 1 << 40):
                continue
        except (TypeError, KeyError, IndexError, ValueError):
            continue
        pair = owners[row["plugin"]]
        seen.setdefault(uid, {})[pair] = (kind, slot)
    for group in seen.values():
        final = next(reversed(group))
        kind, slot = group[final]
        for prior, (other_kind, other_slot) in group.items():
            if prior == final or not changed.intersection((prior[0], final[0])):
                continue
            different_slots = slot is not None and other_slot is not None and slot != other_slot
            if kind == other_kind and not different_slots:
                continue
            reason = "different base fighters" if kind != other_kind else "different starting costumes"
            slots = " (c%02d vs c%02d)" % (other_slot, slot) if different_slots else ""
            lines.append("%s and %s register the same character with %s%s. "
                         "%s is last in the current order. Choose one version to avoid mixing them."
                         % (label(prior), label(final), reason, slots, label(final)))
    return lines


def overlaps(book, changed, root, *, identical=None, full=False):
    """Check only newly selected folders against the actual proposed order."""
    from mod_requirements import OPTIONAL
    folders = ordered_folders(book, book["enabled"])
    if len(folders) < 2:
        return []
    def title(key):
        return book["installed"][key]["title"]
    def label(pair):
        key, sub = pair
        entry = book["installed"][key]
        suffix = ""
        if len(entry["folders"]) > 1:
            suffix = " / " + entry.get("leaves", {}).get(sub, sub)
        return title(key) + suffix
    lines = []
    for key in book["enabled"]:
        entry = book["installed"][key]
        if key in changed and entry.get("plugin_variants"):
            selected = [label(pair) for pair in folders if pair[0] == key]
            if len(selected) > 1:
                lines.append("These folders contain alternate versions of one plugin. Pick one in Mod folders. "
                             + ", ".join(selected))
    roster = {k.split("-", 1)[0]: k for k in book["enabled"]}
    if {"642813", "573626"} <= roster.keys() and changed.intersection((roster["642813"], roster["573626"])):
        lines.append("%s and %s both change the roster. Try one layout at a time. Neither supplies the fighters."
                     % (title(roster["642813"]), title(roster["573626"])))
    lines.extend(_roster_conflicts(book, changed, label))
    # Only retain paths of interest and their owners. Later folders in the
    # proposed order own full replacements. Merged patches never enter here.
    wanted = set()
    for pair in folders:
        if pair[0] in changed:
            wanted.update(_paths(root, pair))
    owners = {}
    if wanted:
        for pair in folders:
            found = _paths(root, pair)
            for path in wanted.intersection(found):
                owners.setdefault(path, []).append((pair, found[path]))
    groups = {}
    # Compare small voice files first. A huge pack must not turn a switch
    # press into a scan of gigabytes of texture data.
    budget = None if full else [32 << 20]
    shared = [path for path, sources in owners.items() if len(sources) > 1]
    for path in sorted(shared, key=lambda p: (not p[0].endswith(".idsp"), p)):
        final, winner = owners[path][-1]
        others = []
        unchecked = False
        for pair, source in owners[path][:-1]:
            same = _same_resource((source, winner), budget)
            if same:
                if identical is not None:
                    identical.append(path[0])
                continue
            unchecked |= same is None
            others.append(pair)
        if others:
            groups.setdefault((tuple(others + [final]), unchecked), []).append(path[0])
    for (pairs, unchecked), paths in sorted(groups.items()):
        names = [label(p) for p in pairs]
        if len(set(names)) != len(names):
            names = [label(p) + " (" + book["installed"][p[0]]["file"] + ")" for p in pairs]
        lines.append("%s takes priority over %s for %d shared %s. %sExample - %s"
                     % (names[-1], ", ".join(names[:-1]), len(paths), "file" if len(paths)==1 else "files",
                        "Contents not compared. " if unchecked else "", min(paths)))
    # Distinct plugin files with the same module build ID share one slot.
    builds, libraries = {}, {}
    services = {"libstage_alts.nro", *(p.filename for p in OPTIONAL.values())}
    for key, sub in folders:
        entry = book["installed"][key]
        for module, owner, path in plugin_files(entry):
            if owner != sub:
                continue
            digest = guest_digest(module)
            ident = entry.get("plugin_builds", {}).get(digest)
            # Alternative releases may have different build IDs while
            # providing the same service. Generic plugin.nro is not unique.
            filename = path.rsplit("/", 1)[-1].casefold()
            if filename in services:
                if filename in libraries:
                    prior, old_digest, old_id = libraries[filename]
                    if (old_digest != digest and (not ident or ident != old_id)
                            and (key in changed or prior in changed)):
                        lines.append("%s and %s include different builds of %s. Enable only one version."
                                     % (title(prior), title(key), filename))
                libraries[filename] = key, digest, ident
            if ident:
                if ident in builds:
                    prior, old_digest = builds[ident]
                    if digest != old_digest and (key in changed or prior in changed):
                        lines.append("%s and %s supply different versions of the same plugin. Only the later copy runs."
                                     % (title(prior), title(key)))
                builds[ident] = key, digest
    return lines


def saved_guide(mod, file):
    """Keep plain text for offline use. Never store a download URL or HTML here."""
    import mod_requirements as req
    from mod_warnings import _plain
    mid = int(mod["_idRow"])
    description = next((_plain(mod.get(field)) for field in ("_sText", "_sDescription", "_sBlurb")
                        if isinstance(mod.get(field), str) and mod[field]), "")
    return {"description": description[:16384], "file_note": _plain(file.get("_sDescription"))[:4096],
            "requirements": req.requirements(mod, mid), "version": _plain(mod.get("_sVersion"))[:80]}


def guide_rows(mid, guide, book, root, *, key=None, file=None, result=None, update=False, ready=None, inline=False):
    import mod_requirements as req
    entry = book["installed"].get(key, {})
    needs = guide.get("requirements", ())
    support = {target for _, _, target in needs if target in req.SUPPORT_TITLES}
    if ready is None:
        ready = set()
        if support:
            import skyline_deps
            ready = skyline_deps.available(root, support)
    lines = []
    if result:
        code, reason = result
        lines.append(LABELS[code] + " - " + reason)
    if mid in (642813, 573626):
        lines.append("Layout only. Install fighters separately, including any portraits or announcer files they require.")
        lines.append("Use one layout at a time. Missing fighters can leave blank slots and freeze Random."
                     if mid == 642813 else "Use one layout at a time. This layout does not support Squad Strike.")
    if mid == 686693:
        lines.append("The files in configs are optional templates. Put the chosen TOML files at the root of a mod folder for FTP import. Avoid overlapping fighter slots.")
    if mid == 447919 and (file or entry.get("file") or "").lower() == "effect.zip":
        lines.append("Effects only. The stage is a separate download on this page.")
    if entry.get("costume_only"):
        lines.append("Costume only. Uses an existing fighter. Slots - " + ", ".join(entry.get("slots") or [])[:256])
    if entry.get("desktop_libraries"):
        lines.append("Desktop libraries cannot run on PS5. Features that rely on them may be unavailable.")
    if update:
        lines.append("A newer download is available. Compare variants in Manage mod library > Check for updates.")
    if needs:
        for rank, name, target in needs:
            act = req.action(target, book, ready)
            if mid == 642813 and target == 573626:
                lines.append("Alternative layout - %s. Choose one." % name)
                continue
            if inline:
                status = {"Built in": "Already built in SSU", "Download": "Download needed" if rank == 0 else "Available",
                          "External": "See author instructions"}.get(act, act)
                if act == "Installed" and req.switchable(target):
                    status = "Installed, currently off"
                lines.append("%s - %s (%s)" % (req.LABELS[rank], name, status))
                continue
            if act == "Built in":
                advice = "Already built in SSU."
            elif act == "Installed":
                advice = "Installed. Enable in Installed." if req.switchable(target) else "Installed. Loaded automatically when needed."
            elif act == "Enabled":
                advice = "Enabled. Check Installed for the current load result."
            elif act == "Download":
                advice = "Missing. Select Download in Files & Requirements."
            else:
                advice = "External. See the author's instructions on GameBanana."
            lines.append("%s - %s. %s" % (req.LABELS[rank], name, advice))
    elif mid and inline:
        lines.append("No requirements listed. Check the author's notes.")
    elif mid:
        lines.append("Check the author's notes for version, DLC and variant instructions. Requirements may be listed separately.")
    else:
        lines.append("Local import. Check the pack's original instructions for dependencies and compatible versions.")
    if file:
        lines.append("Selected file - " + file)
    if guide.get("version"):
        lines.append("Author's listed version - " + guide["version"])
    if guide.get("file_note"):
        lines.append("Author's file notes - " + guide["file_note"])
    if len(entry.get("folders", ())) > 1:
        from mod_compat import active_folders
        lines.append("Selected folders - " + ", ".join(entry.get("leaves", {}).get(s, s) for s in active_folders(entry)))
    if inline and guide.get("description"):
        lines.append("Author's instructions - " + guide["description"])
    lines.append("Enable in Installed. Choose matching folders when prompted. If marked for restart, close and reopen SSU.")
    lines.append("Check Installed for the result, then try the selected fighter, costume or stage. A loaded pack may still have in-game issues.")
    lines.append(ORDER_HELP)
    lines.append("SSU uses game version 13.0.5. Online players need matching mods, variants, order and code patches. Check the author's restrictions.")
    if mid:
        lines.append("Compatibility is unverified unless tested. Author's listing - gamebanana.com/mods/%d" % mid)
    if not inline and guide.get("description"):
        lines.append("Author's instructions - " + guide["description"])
    return lines


def download_lines(mid, guide, file, warnings, book, root, *, key=None, ready=None, result=None):
    """Build the selected archive's inline information without installing or enabling it."""
    import mod_requirements as req
    issues = []
    if key:
        from service_mods import preview_changes
        from mod_compat import active_folders
        candidate, enabled = preview_changes(book, {key: active_folders(book["installed"][key])})
        issues = overlaps(dict(candidate, enabled=enabled), {key}, root)
    else:
        other = {642813: 573626, 573626: 642813}.get(mid)
        for enabled in book["enabled"]:
            if other and enabled.startswith(str(other) + "-"):
                issues.append(book["installed"][enabled]["title"] + " also changes the roster. Enable only one layout.")
    # Avoid repeating the same file note after its red warning.
    if guide.get("file_note") in warnings:
        guide = dict(guide, file_note="")
    rows = []
    if warnings:
        rows.append(("!", "Warning - " + warnings[0]))
    rows.extend(("!", "Conflict - " + issue) for issue in issues)
    if not issues:
        rows.append((" ", "No overlap found in selected folders." if key else
                     "File conflicts are checked when enabling this mod."))
    info = guide_rows(mid, guide, book, root, key=key, file=file.get("_sFile"),
                      result=result, ready=ready, inline=True)
    extra = warnings[1:]
    for line in info:
        if mid == 573626 and line.startswith("Use one layout") and any("squad strike" in w.lower() for w in warnings):
            if issues:
                continue
            line = "Use one roster layout at a time."
        if extra and line.startswith(("Selected file - ", "Author's ", "Enable in Installed.")):
            rows.extend(("!", "Warning - " + warning) for warning in extra)
            extra = ()
        color = "+" if line.startswith(req.LABELS + ("Alternative layout", "Selected file", "Author's listed version")) else " "
        if line.startswith(("Failed", "Partly loaded", "Skipped", "Use one layout", "Desktop libraries")):
            color = "!"
        rows.append((color, line))
    return rows
