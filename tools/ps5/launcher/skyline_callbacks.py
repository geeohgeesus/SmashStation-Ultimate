"""Bridge the player's registered file callbacks to OpenSmash's overlay builder."""
import json
import os
import re
from launch_io import reader, file_digest, report
from startup_build import write_atomic

_current = None


def directory():
    import standalone
    return os.path.join(standalone.ROOT, "player", "skyline", "dump", "skyline")


def _read(path, max_bytes):
    with reader(path) as src:
        raw = src.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("Invalid callback registration size")
    return raw


def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _records(folder):
    data = _read(os.path.join(folder, "callbacks.txt"), 16384)
    result = {}
    for line in data.decode("ascii").splitlines():
        if not re.fullmatch("[0-9a-f]{10} [0-9a-f]{1,16}", line):
            raise ValueError("Invalid file callback entry")
        key, _ = line.split()
        result.setdefault(key, None)
    return data, list(result)


def _receipt(folder, identity):
    records, keys = _records(folder)
    files = {}
    for key in keys:
        for ext in (".in", ".out"):
            name = key + ext
            path = os.path.join(folder, "arc", name)
            if os.path.isfile(path):
                files[name] = file_digest(path)
        if key + ".out" in files and key + ".in" not in files:
            raise ValueError("File callback output has no input")
    return {"selection": identity, "records": records.decode("ascii"), "files": files}


def prepare(book, names):
    """Accept a completed pass only for the same ordered plugin and resource set."""
    from mod_compat import ordered_folders
    global _current
    _current = {"names": list(names), "folders": ["/".join(p) for p in ordered_folders(book, book["enabled"])]}
    folder = directory()
    os.makedirs(os.path.join(folder, "arc"), exist_ok=True)
    path = os.path.join(folder, "callbacks.ready")
    try:
        saved = json.loads(_read(path, 2 << 20))
        if saved.get("selection") == _current and saved == _receipt(folder, _current):
            return saved
    except (OSError, ValueError, AttributeError):
        pass
    return None


def stage(receipt, generation):
    """Copy only previously verified results into the new, unpublished overlay."""
    if not receipt:
        return
    import shutil
    target = os.path.join(generation, "dump", "skyline")
    os.makedirs(os.path.join(target, "arc"), exist_ok=True)
    write_atomic(os.path.join(target, "callbacks.txt"), receipt["records"].encode("ascii"))
    for name, digest in receipt["files"].items():
        if not re.fullmatch(r"[0-9a-f]{10}\.(in|out)", name):
            raise ValueError("Invalid callback filename")
        dest = os.path.join(target, "arc", name)
        with reader(os.path.join(directory(), "arc", name)) as src, open(dest, "wb") as dst:
            shutil.copyfileobj(src, dst, 256 << 10)
        if file_digest(dest) != digest:
            raise ValueError("Callback output changed during apply")
    write_atomic(os.path.join(target, "callbacks.applied"), json.dumps(receipt).encode())


def ordered_registrations(names):
    # Only carry registrations belonging to a currently enabled plugin.
    path = os.path.join(directory(), "csk.json")
    try:
        rows = json.loads(_read(path, 2 << 20))
    except FileNotFoundError:
        return []
    if not isinstance(rows, list):
        raise ValueError("Invalid character registrations")
    # This file comes from the previous run. Follow the newly selected order,
    # keeping the registration order inside each plugin and ignoring old ones.
    by_plugin = {name: [] for name in names}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("plugin"), str):
            continue
        bucket = by_plugin.get(row["plugin"])
        if bucket is None:
            continue
        if row.get("kind") in ("ui_chara_db", "ui_layout_db"):
            bucket.append(row)
        elif row.get("kind") == "narration" and isinstance(row.get("label"), str) and re.fullmatch(
                r"vc_narration_characall_[A-Za-z0-9_-]{1,80}", row["label"]):
            bucket.append({key: row[key] for key in ("kind", "plugin", "label")})
    return [row for bucket in by_plugin.values() for row in bucket]


def stage_roster(tree, names):
    # Keep the raw CSK receipt for the linked player's equality checks.
    # This ordered view feeds only the resource overlay, never compilation.
    tree.ps5_registrations = ordered_registrations(names)
    if tree.ps5_registrations:
        folder = os.path.join(tree.root, "dump", "skyline")
        os.makedirs(folder, exist_ok=True)
        write_atomic(os.path.join(folder, "roster.applied"),
                     json.dumps(tree.ps5_registrations, separators=(",", ":")).encode())


def changed(receipt, generation):
    path = os.path.join(generation, "dump", "skyline", "callbacks.applied")
    try:
        applied = json.loads(_read(path, 2 << 20))
    except FileNotFoundError:
        applied = None
    if applied != receipt:
        return True
    if not _current or not _current["names"]:
        return False
    path = os.path.join(generation, "dump", "skyline", "roster.applied")
    try:
        roster = json.loads(_read(path, 4 << 20))
    except FileNotFoundError:
        roster = []
    return roster != ordered_registrations(_current["names"])


def arm(generation):
    """The previous run's applied .in files are the pre-callback bytes, even on later launches."""
    folder = directory()
    _remove(os.path.join(folder, "callbacks.ready"))
    arc = os.path.join(folder, "arc")
    for name in os.listdir(arc):
        if re.fullmatch(r"[0-9a-f]{10}\.(in|out)", name):
            _remove(os.path.join(arc, name))
    source = os.path.join(generation, "dump", "skyline", "arc")
    if os.path.isdir(source):
        import shutil
        for name in os.listdir(source):
            if re.fullmatch(r"[0-9a-f]{10}\.in", name):
                with reader(os.path.join(source, name)) as src, open(os.path.join(arc, name), "wb") as dst:
                    shutil.copyfileobj(src, dst, 256 << 10)


def begin():
    """Once the plugins register, supply their requested files from this actual mounted overlay."""
    import service_mods
    import mods
    from arc import data_arc_offset
    from types import SimpleNamespace
    folder = directory()
    _, keys = _records(folder)
    if not _current or service_mods._mounted_image is None:
        raise ValueError("No active mod overlay for callbacks")
    missing = [h for h in keys if not os.path.isfile(os.path.join(folder, "arc", h + ".in"))]
    if missing:
        # Keep inputs from the previous apply intact. Passing the already
        # edited bytes back to a callback would apply an edit twice.
        image = service_mods._mounted_image
        at = data_arc_offset(image)
        table = mods.Table(mods.Arc(lambda off, n: image.read(at + off, n)))
        tree = SimpleNamespace(root=os.path.dirname(os.path.dirname(folder)))
        mods.plugin_file_callbacks(tree, table, report, only=set(missing))
    report("Prepared %d registered plugin file requests" % len(keys))


def finish():
    if not _current:
        raise ValueError("No active callback selection")
    folder = directory()
    receipt = _receipt(folder, _current)
    write_atomic(os.path.join(folder, "callbacks.ready"), json.dumps(receipt).encode())
    report("Completed file callbacks for %d resources" % len(receipt["records"].splitlines()))
