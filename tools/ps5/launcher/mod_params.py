"""Prepare PS5 parameter overrides from enabled mod packs.

Reads each pack's config_param.toml with upstream paramconfig.entries_from_toml
and writes the JSON runtime/hle_paramconfig.c loads:
{"entries":[[kind,slot,type,param,sub,value],...]}
"""
import json
import math
import os
import stat
import paramconfig
from mod_compat import entry_stat

CONFIG_NAME = "config_param.toml"
MAX_FOLDERS = 256
MAX_TOML_BYTES = 2 << 20
MAX_ENTRIES = 65536
MAX_JSON_BYTES = 32 << 20
I32_MIN, I32_MAX = -(1 << 31), (1 << 31) - 1
U32_MAX = (1 << 32) - 1
HASH_MAX = (1 << 53) - 1
F32_MAX = 3.4028234663852886e38


def _log(log, message):
    if callable(log):
        log(message)


def _parts(path):
    return path.replace("\\", "/").split("/")


def _absolute(path, label):
    if not isinstance(path, str) or not path or "\0" in path:
        raise ValueError("Invalid " + label)
    if not os.path.isabs(path):
        raise ValueError(label + " must be an absolute path")
    if any(part in (".", "..") for part in _parts(path)):
        raise ValueError("Unsafe " + label)
    return os.path.normpath(path)


def _inside(parent, child):
    parent = os.path.normcase(os.path.realpath(parent))
    child = os.path.normcase(os.path.realpath(child))
    try:
        return os.path.commonpath([parent, child]) == parent
    except ValueError:
        return False


def _as_int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _kind(value):
    value = _as_int(value)
    if value is None:
        return None
    if I32_MIN <= value <= I32_MAX:
        return value
    # Upstream writes fighter kind "none" as 4294967295, which is -1 as i32.
    if 0 <= value <= U32_MAX:
        signed = value - (1 << 32)
        if I32_MIN <= signed <= I32_MAX:
            return signed
    return None


def _slot(value):
    value = _as_int(value)
    if value is None or not I32_MIN <= value <= I32_MAX:
        return None
    return value


def _hash(value):
    value = _as_int(value)
    if value is None or value < 0 or value > HASH_MAX:
        return None
    return value


def _value(typ, value):
    if isinstance(value, bool):
        return None
    if typ == 0:
        if isinstance(value, int) and I32_MIN <= value <= I32_MAX:
            return value
        return None
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or abs(number) > F32_MAX:
        return None
    return number


def _row(row):
    if not isinstance(row, (list, tuple)) or len(row) != 6:
        return None
    kind = _kind(row[0])
    slot = _slot(row[1])
    typ = _as_int(row[2])
    param = _hash(row[3])
    sub = _hash(row[4])
    if kind is None or slot is None or typ not in (0, 1, 2, 3) or param is None or sub is None:
        return None
    value = _value(typ, row[5])
    if value is None:
        return None
    return [kind, slot, typ, param, sub, value]


def _read_toml(path, log, label):
    try:
        info = entry_stat(path)
    except FileNotFoundError:
        return None
    except OSError as error:
        _log(log, "paramconfig: %s: %s" % (label, error))
        return None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        _log(log, "paramconfig: %s: config_param.toml is not a regular file" % label)
        return None
    if info.st_size > MAX_TOML_BYTES:
        _log(log, "paramconfig: %s: config_param.toml exceeds the size limit" % label)
        return None
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_TOML_BYTES + 1)
    except OSError as error:
        _log(log, "paramconfig: %s: %s" % (label, error))
        return None
    if len(data) > MAX_TOML_BYTES:
        _log(log, "paramconfig: %s: config_param.toml exceeds the size limit" % label)
        return None
    if not paramconfig.tomllib:
        raise RuntimeError("tomllib is needed to read config_param.toml (Python 3.11+)")
    try:
        return paramconfig.tomllib.loads(data.decode("utf-8"))
    except Exception as error:
        _log(log, "paramconfig: %s: %s" % (label, error))
        return None


def prepare(folders, output, log):
    """Write paramconfig JSON for the enabled pack roots. Returns the entry count."""
    output = _absolute(output, "output")
    parent = os.path.dirname(output)
    if not parent or not os.path.isdir(parent) or os.path.islink(parent):
        raise ValueError("Output must be inside an existing staging folder")
    if os.path.lexists(output) and (os.path.islink(output) or not os.path.isfile(output)):
        raise ValueError("Unsafe output")
    if not isinstance(folders, (list, tuple)):
        raise ValueError("folders must be a list of absolute pack roots")
    if len(folders) > MAX_FOLDERS:
        raise ValueError("Too many enabled packs")

    roots = []
    for folder in folders:
        root = _absolute(folder, "pack root")
        if os.path.islink(root) or not os.path.isdir(root):
            raise ValueError("Pack root must be a directory")
        roots.append(root)

    rows = []
    found = False
    for root in roots:
        path = os.path.join(root, CONFIG_NAME)
        # lexists uses lstat, which a PS5 title may be denied even on its own
        # config files. _read_toml also rejects links and non-regular files.
        if not os.path.isfile(path):
            continue
        found = True
        if not _inside(root, path):
            _log(log, "paramconfig: %s: config_param.toml is outside the pack" % root)
            continue
        data = _read_toml(path, log, root)
        if data is None:
            continue
        if not isinstance(data, dict):
            _log(log, "paramconfig: %s: config_param.toml is not a table" % root)
            continue
        try:
            part = paramconfig.entries_from_toml(data)
        except Exception as error:
            _log(log, "paramconfig: %s: %s" % (root, error))
            continue
        kept = 0
        for row in part:
            if len(rows) >= MAX_ENTRIES:
                _log(log, "paramconfig: entry limit reached")
                break
            clean = _row(row)
            if clean is None:
                _log(log, "paramconfig: %s: skipped an invalid override" % root)
                continue
            rows.append(clean)
            kept += 1
        if kept:
            _log(log, "paramconfig: %s: %d override(s) from config_param.toml" % (root, kept))
        if len(rows) >= MAX_ENTRIES:
            break

    payload = json.dumps({"entries": rows}, separators=(",", ":"), allow_nan=False) + "\n"
    encoded = payload.encode("utf-8")
    if len(encoded) > MAX_JSON_BYTES:
        raise ValueError("Parameter override JSON exceeds the runtime size limit")
    tmp = output + ".tmp"
    if os.path.lexists(tmp) and os.path.islink(tmp):
        raise ValueError("Unsafe output")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)
    os.replace(tmp, output)
    if not rows and not found:
        _log(log, "paramconfig: no config_param.toml overrides")
    return len(rows)
