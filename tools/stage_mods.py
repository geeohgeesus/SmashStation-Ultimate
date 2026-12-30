"""Added stages: the CSK Collection's database/*.json (series_database_entries,
stage_database_entries, stage_resource_redirection_entries) checked strictly and turned into
(1) new rows of ui_stage_db.prc / ui_series_db.prc, each a copy of the stock row it clones, and
(2) <generation>/stages.bin for the runtime: b"SSUSTG01", then one struct.pack("<8Q", ui_stage_id,
    place_id, stage, effect, bank, sqb, audio, tonelabel) row per redirected form (hash40s, 0 =
    inherited), at most 96 rows.

Everything fails closed: a file that is not exactly what is expected raises StageError and no row,
tile or stages.bin comes from it. Redirects are keyed by a new ui_stage_id. A replacement
may also edit the menu or series of an existing tile without creating a redirect."""
import copy
import json
import re
import struct

import prc

MAGIC = b"SSUSTG01"
ROW = struct.Struct("<8Q")
MAX_ROWS = 96
MAX_JSON = 64 * 1024
MAX_ENTRIES = 32
MAX_STOCK_EDITS = 256   # Menu edits don't consume any of the runtime redirect slots.
STAGE_DB = "ui/param/database/ui_stage_db.prc"
SERIES_DB = "ui/param/database/ui_series_db.prc"
DB_ROOT = prc.hash40("db_root")
DATABASE = re.compile(r"^database/[a-z0-9_\-]{1,64}\.json$", re.I)

# stage_resource_redirection_entries keys: "<place>", "battle_<place>", "end_<place>"; the one
# resources key each entry has must be the form its key names
FORMS = (("battle_", "battle"), ("end_", "end"), ("", "normal"))
REQUIRED_FORMS = ("normal", "battle", "end")   # (a form left to the clone would be a half-fake stage)
# the game's directory each form of a place loads: 13.0.5 has no stage/<place>/end - end_<place> loads
# stage/<place>/battle, as battle_<place> does (checked against the game's resource table)
FORM_DIRS = {"normal": ("normal",), "battle": ("battle",), "end": ("end", "battle")}
# (JSON key, the binary's order, directory or file, path prefix, suffix)
RESOURCES = (
    ("stage_load_group_hash", "dir", "stage/", ""),
    ("effect_load_group_hash", "dir", "effect/stage/", ""),
    ("nus3bank_path_hash", "file", "sound/bank/stage/", ".nus3bank"),
    ("sqb_path_hash", "file", "sound/bank/stage/", ".sqb"),
    ("nus3audio_path_hash", "file", "sound/bank/stage/", ".nus3audio"),
    ("tonelabel_path_hash", "file", "sound/bank/stage/", ".tonelabel"),
)
RESOURCE_KEYS = tuple(r[0] for r in RESOURCES)
# sqb_path_hash may be a bare hash40 the file table has no path for: the game's stage resource rows carry
# stock SQB ids (0x27ad9b4322: rows 50-52 on 13.0.5); the runtime checks it against the table's SQBs
HASH_ONLY_OK = {"sqb_path_hash"}
# a database/*.json without these is another plugin's (fighters, music, UI...): ignored, never an error
STAGE_KEYS = ("stage_database_entries", "stage_resource_redirection_entries")

STAGE_ID = re.compile(r"^ui_stage_[a-z0-9_]{1,48}$")
SERIES_ID = re.compile(r"^ui_series_[a-z0-9_]{1,48}$")
NAME = re.compile(r"^[a-z0-9_]{1,64}$")
PLACE = re.compile(r"^(?:battle_|end_)?[a-z0-9_]{1,48}$")
PATH = re.compile(r"^[a-z0-9_\-]+(?:/[a-z0-9_\-][a-z0-9_.\-]*)*$")
HASH = re.compile(r"^0x[0-9a-f]{1,10}$")

# field: (kind, required). "set" fields go into the cloned row (with the row's own type for them).
SERIES_FIELDS = {"ui_series_id": ("series", True), "clone_from_series_id": ("series", True),
                 "name_id": ("name", True), "disp_order": ("int", False), "disp_order_sound": ("int", False),
                 "save_no": ("int", False), "is_dlc": ("bool", False), "is_use_amiibo_bg": ("bool", False),
                 "shown_as_series_in_directory": ("bool", False), "is_patch": ("bool", False),
                 "dlc_chara_id": ("character", False)}
MUSIC_FIELDS = {"bgm_set_id": ("name", False), "bgm_setting_no": ("int", False),
                "bgm_selector": ("bool", False)}
SECRET_TARGETS = {"secret_stage_place_id": "stage_place_id", "secret_command_id": "secret_command_id",
                  "secret_command_id_joycon": "secret_command_id_joycon"}
STOCK_FIELDS = {"ui_stage_id": ("stage", True), "ui_series_id": ("series", False),
                "disp_order": ("int", False), **MUSIC_FIELDS,
                **{key: ("name", False) for key in SECRET_TARGETS}}
STAGE_FIELDS = {"ui_stage_id": ("stage", True), "clone_from_ui_stage_id": ("stage", True),
                "name_id": ("name", True), "ui_series_id": ("series", True), "disp_order": ("int", False),
                "is_dlc": ("bool", False), **MUSIC_FIELDS,
                "can_select": ("bool", False), "is_usable_flag": ("bool", False),
                "is_usable_amiibo": ("bool", False)}
NOT_COPIED = {"clone_from_series_id", "clone_from_ui_stage_id"}
HASH_FIELDS = {"ui_stage_id", "ui_series_id", "bgm_set_id"}
RANGES = {prc.I8: (-128, 127), prc.U8: (0, 255), prc.I16: (-32768, 32767), prc.U16: (0, 65535),
          prc.I32: (-2**31, 2**31 - 1), prc.U32: (0, 2**32 - 1)}


class StageError(ValueError):
    """A database file (or the set of them) that must not become a stage tile; the message says why."""


def hash40(text):
    return prc.hash40(text)


def is_database(path):
    """A file the CSK Collection reads from mods:/database (never a data.arc file)."""
    return bool(DATABASE.match(path.replace("\\", "/")))


def _pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise StageError(f"duplicate key {k!r}")
        out[k] = v
    return out


def _const(name):
    raise StageError(f"{name} is not allowed")


def _value(kind, v, where):
    if kind == "int":
        if type(v) is not int or not -2**31 <= v < 2**31:
            raise StageError(f"{where} must be an integer")
    elif kind == "bool":
        if type(v) is not bool:
            raise StageError(f"{where} must be true or false")
    else:
        if kind == "character" and v == "":
            return v
        rx = {"stage": STAGE_ID, "series": SERIES_ID, "name": NAME, "character": NAME}[kind]
        if type(v) is not str or not rx.match(v):
            raise StageError(f"{where} is not a valid {kind} id")
    return v


def _entry(obj, fields, where):
    if type(obj) is not dict:
        raise StageError(f"{where} must be an object")
    unknown = sorted(set(obj) - set(fields))
    if unknown:
        raise StageError(f"{where}: unsupported field {unknown[0]!r}")
    for f, (kind, required) in fields.items():
        if f in obj:
            _value(kind, obj[f], f"{where}.{f}")
        elif required:
            raise StageError(f"{where}: missing {f}")
    return dict(obj)


def _resource(key, kind, prefix, suffix, v, where):
    if type(v) is not str or not v or len(v) > 255:
        raise StageError(f"{where}.{key} must be a path or 0x hash40")
    if HASH.match(v):
        h = int(v, 16)
        if not h:
            raise StageError(f"{where}.{key} is a zero hash")
        return {"hash": h, "path": None, "kind": "hash", "want": kind}
    if not PATH.match(v) or ".." in v.split("/") or not v.startswith(prefix) or not v.endswith(suffix):
        raise StageError(f"{where}.{key}: {v!r} is not a {prefix}...{suffix} path")
    return {"hash": hash40(v), "path": v, "kind": kind, "want": kind}


def parse(raw, label="database"):
    """One database/*.json's bytes -> {"series": [...], "stages": [...], "redirects": [...]}, or None for a
    file that is not about stages (no stage_database_entries / stage_resource_redirection_entries: another
    plugin's database file, left alone). A file that names either is checked in full and fails closed."""
    if type(raw) is not bytes:
        raise StageError(f"{label}: not bytes")
    if not any(k.encode() in raw for k in STAGE_KEYS):
        return None
    if not raw or len(raw) > MAX_JSON:
        raise StageError(f"{label}: empty or larger than {MAX_JSON} bytes")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise StageError(f"{label}: has a byte order mark")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_const)
    except StageError as e:
        raise StageError(f"{label}: {e}") from None
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        raise StageError(f"{label}: not valid JSON ({e})") from None
    if type(doc) is not dict:
        raise StageError(f"{label}: the top level must be an object")
    if not any(k in doc for k in STAGE_KEYS):
        return None   # (the names were only in a value or a nested object: not a stage file)
    known = {"series_database_entries", "stage_database_entries", "stage_resource_redirection_entries"}
    unknown = sorted(set(doc) - known)
    if unknown:
        raise StageError(f"{label}: unsupported section {unknown[0]!r} (only added stages are supported)")
    series_in = doc.get("series_database_entries", [])
    stages_in = doc.get("stage_database_entries")
    red_in = doc.get("stage_resource_redirection_entries")
    if type(series_in) is not list or len(series_in) > MAX_ENTRIES:
        raise StageError(f"{label}: series_database_entries must be a list of at most {MAX_ENTRIES}")
    if type(stages_in) is not list or not 1 <= len(stages_in) <= MAX_ENTRIES + MAX_STOCK_EDITS:
        raise StageError(f"{label}: expected a non-empty list of stage entries within the database limits")
    edits, stages, aliases = [], [], []
    for i, e in enumerate(stages_in):
        where = f"{label}: stage_database_entries[{i}]"
        if not isinstance(e, dict) or not e.keys() <= STOCK_FIELDS.keys():
            stages.append(_entry(e, STAGE_FIELDS, where))
            continue
        # Some layouts repeat the same setting under both stage_X and ui_stage_X.
        # Never infer an ID from a short name alone or let it override a real row.
        short = isinstance(e.get("ui_stage_id"), str) and e["ui_stage_id"].startswith("stage_")
        if short:
            e = dict(e, ui_stage_id="ui_" + e["ui_stage_id"])
        edit = _entry(e, STOCK_FIELDS, where)
        if len(edit) < 2 or (edit.keys() & MUSIC_FIELDS.keys() and "ui_series_id" not in edit):
            raise StageError(f"{where}: incomplete stock stage edit")
        if edit.keys() & SECRET_TARGETS.keys() and not SECRET_TARGETS.keys() <= edit.keys():
            raise StageError(f"{where}: incomplete alternate stage selection")
        (aliases if short else edits).append(edit)
    if len(stages) > MAX_ENTRIES or len(edits) + len(aliases) > MAX_STOCK_EDITS:
        raise StageError(f"{label}: at most {MAX_ENTRIES} added stages and {MAX_STOCK_EDITS} stock edits")
    if len({e["ui_stage_id"] for e in aliases}) != len(aliases) or any(e not in edits for e in aliases):
        raise StageError(f"{label}: short stage ID needs one identical full entry")
    if not stages and "stage_resource_redirection_entries" not in doc:
        red_in = {}
    elif type(red_in) is not dict or not red_in:
        raise StageError(f"{label}: stage_resource_redirection_entries must be a non-empty object")
    series = [_entry(e, SERIES_FIELDS, f"{label}: series_database_entries[{i}]") for i, e in enumerate(series_in)]
    seen = set()
    for e in series:
        if e["ui_series_id"] == e["clone_from_series_id"] or e["ui_series_id"] in seen:
            raise StageError(f"{label}: {e['ui_series_id']} is duplicated or clones itself")
        seen.add(e["ui_series_id"])
    by_id = {}
    for e in stages:
        if e["ui_stage_id"] == e["clone_from_ui_stage_id"] or e["ui_stage_id"] in by_id:
            raise StageError(f"{label}: {e['ui_stage_id']} is duplicated or clones itself")
        by_id[e["ui_stage_id"]] = e
    edit_ids = {e["ui_stage_id"] for e in edits}
    if len(edit_ids) != len(edits) or edit_ids.intersection(by_id):
        raise StageError(f"{label}: duplicate stock stage edit")
    redirects = []
    for place, items in red_in.items():
        where = f"{label}: stage_resource_redirection_entries[{place!r}]"
        if type(place) is not str or not PLACE.match(place):
            raise StageError(f"{where}: not a stage place id")
        prefix, form = next((p, f) for p, f in FORMS if place.startswith(p))
        base = place[len(prefix):]
        if type(items) is not list or not 1 <= len(items) <= MAX_ENTRIES:
            raise StageError(f"{where} must be a list of 1 to {MAX_ENTRIES} entries")
        for i, item in enumerate(items):
            w = f"{where}[{i}]"
            if type(item) is not dict or set(item) != {"ui_stage_id", "resources"}:
                raise StageError(f"{w} must have exactly ui_stage_id and resources")
            sid = _value("stage", item["ui_stage_id"], f"{w}.ui_stage_id")
            if sid not in by_id:
                raise StageError(f"{w}: {sid} is not one of this file's stage_database_entries")
            if base != by_id[sid]["clone_from_ui_stage_id"][len("ui_stage_"):]:
                raise StageError(f"{w}: {place} is not the place of {by_id[sid]['clone_from_ui_stage_id']}, which {sid} clones")
            res = item["resources"]
            if type(res) is not dict or list(res) != [form]:
                raise StageError(f"{w}.resources must have exactly the {form!r} form")
            group = res[form]
            if type(group) is not dict or not group or set(group) - set(RESOURCE_KEYS):
                raise StageError(f"{w}.resources.{form} has unsupported or no resources")
            if "stage_load_group_hash" not in group:
                raise StageError(f"{w}.resources.{form}: missing stage_load_group_hash")
            values = {}
            for key, kind, pre, suf in RESOURCES:
                if key in group:
                    values[key] = _resource(key, kind, pre, suf, group[key], f"{w}.resources.{form}")
            redirects.append({"ui_stage_id": sid, "place": place, "base": base, "form": form, "resources": values})
    pairs = [(r["ui_stage_id"], r["form"]) for r in redirects]
    if len(set(pairs)) != len(pairs):
        raise StageError(f"{label}: a stage form is redirected twice")
    for sid in by_id:
        missing = [f for f in REQUIRED_FORMS if (sid, f) not in pairs]
        if missing:
            raise StageError(f"{label}: {sid} has no {', '.join(missing)} resources (it would load the stage it clones)")
    return {"series": series, "stages": stages, "redirects": redirects, "stock_edits": edits}


def combine(parsed):
    """[(mod, file, parse())] of every enabled mod in order -> one plan; ids clashing across files fail."""
    plan = {"series": [], "stages": [], "redirects": [], "sources": [], "stock_edits": []}
    owner = {}
    for mod, path, one in parsed:
        if one is None:
            continue
        for kind, key in (("series", "ui_series_id"), ("stages", "ui_stage_id"), ("stock_edits", "ui_stage_id")):
            for e in one.get(kind, ()):
                if e[key] in owner:
                    raise StageError(f"{mod}: {path}: {e[key]} is also defined by {owner[e[key]]}")
                owner[e[key]] = f"{mod}: {path}"
                plan[kind].append(e)
        plan["redirects"].extend(one["redirects"])
        plan["sources"].append((mod, path))
    if len(plan["redirects"]) > MAX_ROWS:
        raise StageError(f"{len(plan['redirects'])} redirected stage forms: at most {MAX_ROWS}")
    return plan


def db_ids(data, id_field):
    """The id hash40s of a stock database's rows (ui_stage_db: ui_stage_id; ui_series_db: ui_series_id)."""
    rows = dict(prc.read(data)[1]).get(DB_ROOT)
    if not rows or rows[0] != prc.LIST:
        raise StageError("the database has no db_root list")
    key = hash40(id_field)
    out = set()
    for kind, row in rows[1]:
        if kind == prc.STRUCT:
            v = dict(row).get(key)
            if v and v[0] == prc.HASH:
                out.add(v[1])
    return out


def check_stock(plan, stage_ids, series_ids):
    """New ids not the game's; clones the game's; a stage's series the game's or an added one."""
    new_series = {hash40(e["ui_series_id"]) for e in plan["series"]}
    for e in plan["series"]:
        if hash40(e["ui_series_id"]) in series_ids:
            raise StageError(f"{e['ui_series_id']} is one of the game's series")
        if hash40(e["clone_from_series_id"]) not in series_ids:
            raise StageError(f"{e['clone_from_series_id']} (cloned by {e['ui_series_id']}) is not one of the game's series")
    for e in plan["stages"]:
        if hash40(e["ui_stage_id"]) in stage_ids:
            raise StageError(f"{e['ui_stage_id']} is one of the game's stages")
        if hash40(e["clone_from_ui_stage_id"]) not in stage_ids:
            raise StageError(f"{e['clone_from_ui_stage_id']} (cloned by {e['ui_stage_id']}) is not one of the game's stages")
        if hash40(e["ui_series_id"]) not in series_ids | new_series:
            raise StageError(f"{e['ui_stage_id']}: series {e['ui_series_id']} does not exist")
    for e in plan.get("stock_edits", ()):
        if hash40(e["ui_stage_id"]) not in stage_ids:
            raise StageError(f"{e['ui_stage_id']}: a menu edit needs an existing stage")
        if "ui_series_id" in e and hash40(e["ui_series_id"]) not in series_ids | new_series:
            raise StageError(f"{e['ui_stage_id']}: series {e['ui_series_id']} does not exist")


def tiles(plan):
    """The select-screen images each added stage and series must ship (a tile without them is broken)."""
    out = []
    for e in plan["stages"]:
        stem = e["ui_stage_id"][len("ui_stage_"):]
        out += [f"ui/replace/stage/stage_{n}/stage_{n}_{stem}.bntx" for n in range(5)]
    for e in plan["series"]:
        stem = e["ui_series_id"][len("ui_series_"):]
        out += [f"ui/replace/series/series_{n}/series_{n}_{stem}.bntx" for n in range(2)]
    return out


def check_assets(plan, has_dir, has_file, has_hash):
    """Every place a redirect replaces is a stage form the game has; every resource and tile is there
    (the game's, or added by the mods): else the stage would load broken. has_hash(h, "dir" | "file"):
    a resource given as a bare hash40 must be a directory (load groups) or a file (sound) as its key says."""
    for r in plan["redirects"]:
        dirs = [f"stage/{r['base']}/{d}" for d in FORM_DIRS[r["form"]]]
        if not any(has_dir(d) for d in dirs):
            raise StageError(f"{r['ui_stage_id']}: the game has no {' or '.join(dirs)} to redirect")
        for key, v in r["resources"].items():
            if v["kind"] == "hash" and key in HASH_ONLY_OK:
                continue   # (a stock SQB id: the runtime checks it)
            ok = has_hash(v["hash"], v["want"]) if v["kind"] == "hash" else (has_dir if v["kind"] == "dir" else has_file)(v["path"])
            if not ok:
                raise StageError(f"{r['ui_stage_id']} ({r['form']}): {key} {v['path'] or hex(v['hash'])} is missing")
    for path in tiles(plan):
        if not has_file(path):
            raise StageError(f"missing select-screen image {path}")


def rows(plan):
    """[(ui_stage_id, place_id, stage, effect, bank, sqb, audio, tonelabel)] in file order; 0 = inherited."""
    out = []
    for r in plan["redirects"]:
        res = r["resources"]
        out.append((hash40(r["ui_stage_id"]), hash40(r["place"]),
                    *(res[k]["hash"] if k in res else 0 for k in RESOURCE_KEYS)))
    if len(out) > MAX_ROWS:
        raise StageError(f"{len(out)} rows: at most {MAX_ROWS}")
    if len({(a, b) for a, b, *_ in out}) != len(out):
        raise StageError("duplicate stage rows")
    return out


def stages_bin(plan):
    return MAGIC + b"".join(ROW.pack(*row) for row in rows(plan))


def read_stages_bin(data):
    """(for tests and the runtime's mirror) the rows of a stages.bin; StageError when malformed."""
    if data[:8] != MAGIC or (len(data) - 8) % ROW.size or (len(data) - 8) // ROW.size > MAX_ROWS:
        raise StageError("not a valid stages.bin")
    return [ROW.unpack_from(data, 8 + i * ROW.size) for i in range((len(data) - 8) // ROW.size)]


def _set(row, field, value):
    key = hash40(field)
    for i, (k, (kind, _old)) in enumerate(row):
        if k != key:
            continue
        if kind == prc.HASH:
            v = hash40(value)
        elif kind == prc.STRING:
            if type(value) is not str:
                raise StageError(f"{field} must be text")
            v = value
        elif kind == prc.BOOL:
            if type(value) is not bool:
                raise StageError(f"{field} must be true or false")
            v = value
        elif kind in RANGES:
            lo, hi = RANGES[kind]
            if type(value) is not int or not lo <= value <= hi:
                raise StageError(f"{field} {value!r} does not fit the database's {prc.NAMES[kind]}")
            v = value
        else:
            raise StageError(f"{field} has a type the database can't take here")
        row[i] = (k, (kind, v))
        return
    raise StageError(f"the cloned row has no {field}")


def apply_db(data, plan, kind):
    """Clone from untouched rows, then apply explicit menu edits to the overlay."""
    id_field, clone_field, entries = (("ui_stage_id", "clone_from_ui_stage_id", plan["stages"]) if kind == "stage"
                                      else ("ui_series_id", "clone_from_series_id", plan["series"]))
    root = prc.read(data)
    top = dict(root[1])
    rows_param = top.get(DB_ROOT)
    if not rows_param or rows_param[0] != prc.LIST:
        raise StageError("the database has no db_root list")
    key = hash40(id_field)
    index = {}
    for kind_, row in rows_param[1]:
        if kind_ == prc.STRUCT and dict(row).get(key, (0, None))[0] == prc.HASH:
            index.setdefault(dict(row)[key][1], row)
    pending = []
    if kind == "stage":
        targets = {}
        for edit in plan.get("stock_edits", ()):
            original = index.get(hash40(edit["ui_stage_id"]))
            if original is None:
                raise StageError(f"{edit['ui_stage_id']} is not in the database")
            for field, source in SECRET_TARGETS.items():
                if field in edit:
                    if source not in targets:
                        targets[source] = {dict(row).get(hash40(source)) for row in index.values()}
                    if (prc.HASH, hash40(edit[field])) not in targets[source]:
                        raise StageError(f"{edit['ui_stage_id']}: unknown {field} {edit[field]}")
            pending.append((original, edit))
    for e in entries:
        if hash40(e[id_field]) in index:
            raise StageError(f"{e[id_field]} is already in the database")
        base = index.get(hash40(e[clone_field]))
        if base is None:
            raise StageError(f"{e[clone_field]} is not in the database")
        row = copy.deepcopy(base)
        for field, value in e.items():
            if field not in NOT_COPIED:
                _set(row, field, value)
        rows_param[1].append((prc.STRUCT, row))
        index[hash40(e[id_field])] = row
    for original, edit in pending:
        for field in STOCK_FIELDS:
            if field != "ui_stage_id" and field in edit:
                _set(original, field, edit[field])
    return prc.write(root)


def verify_resource_rows(plan, image):
    """Check the requested places and raw sound sequence IDs against the player's 13.0.5 image.
    SQB identifiers need not be physical files. No game table is packaged with the launcher.
    """
    record = struct.Struct("<II8Q")
    with open(image, "rb") as f:
        f.seek(0x454a7e8)
        raw = f.read(364 * record.size)
    if len(raw) != 364 * record.size:
        raise StageError("Truncated stage resource table")
    places, sequences = {}, set()
    for i in range(364):
        index, _, form, place, stage, effect, bank, sqb, audio, label = record.unpack_from(raw, i * record.size)
        if index != i:
            raise StageError("Unknown stage resource table")
        places[place] = form
        sequences.add(sqb)
    for redirect in plan["redirects"]:
        want = {"normal": 0, "end": 1, "battle": 2}[redirect["form"]]
        if places.get(hash40(redirect["place"])) != want:
            raise StageError("Unknown stage form " + redirect["place"])
        sqb = redirect["resources"].get("sqb_path_hash")
        if sqb and sqb["kind"] == "hash" and sqb["hash"] not in sequences:
            raise StageError("Unknown stock sound sequence for " + redirect["ui_stage_id"])
