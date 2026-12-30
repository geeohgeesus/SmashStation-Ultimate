"""Add registered announcer calls to the final mod overlay, then audit it."""
import re
import struct
import prc

CLIP = re.compile(r"(?:sound/bank/narration|vc_narration)/(vc_narration_characall_[a-z0-9_-]{1,80})\.idsp")
STEM = "sound/bank/narration/vc_narration_characall"
SLI = "sound/param/soundlabelinfo.sli"


def names(data):
    """Validate the actual AUDI name and payload tables, not strings in samples."""
    if len(data) < 12 or data[:4] != b"NUS3" or data[8:12] != b"AUDI" or struct.unpack_from("<I", data, 4)[0] != len(data)-8:
        raise ValueError("Invalid audio header")
    chunks = {}
    at = 12
    while at < len(data):
        tag, size = struct.unpack_from("<4sI", data, at)
        at += 8
        if at + size > len(data) or tag in chunks or len(chunks) >= 32:
            raise ValueError("Invalid audio table")
        chunks[tag] = (at, at+size)
        at += size
    def chunk(tag, size):
        begin, end = chunks[tag]
        if end - begin != size:
            raise ValueError("Invalid audio count")
        return begin
    count = struct.unpack_from("<I", data, chunk(b"INDX",4))[0]
    if not 0 < count <= 8192:
        raise ValueError("Invalid audio count")
    ids, offsets, packets = (chunk(b"TNID", 4*count), chunk(b"NMOF", 4*count), chunk(b"ADOF", 8*count))
    first, last = chunks[b"TNNM"]
    start, end = chunks[b"PACK"]
    labels = {}
    for i in range(count):
        name_at = struct.unpack_from("<I", data, offsets+i*4)[0]
        payload, length = struct.unpack_from("<II", data, packets+i*8)
        if not first <= name_at < last or not start <= payload <= payload+length <= end:
            raise ValueError("Invalid audio reference")
        stop = data.index(b"\0", name_at, min(name_at + 256, last))
        label = data[name_at:stop].decode("ascii").lower()
        if length and label:
            labels[label] = struct.unpack_from("<I", data, ids+i*4)[0]
    return labels


def _target(table, key):
    import mods
    for folder, index, regions in table.region_targets(key):
        if regions and mods.GAME_REGION not in regions:
            continue
        return folder, index
    raise ValueError("No active announcer table")


def _resource(table, key):
    import mods
    folder, index = _target(table, key)
    replaced = table.replaced.get(folder, {}).get(index)
    if replaced is None:
        if table.entry("datas", index, "<4I")[2] > 24 << 20:
            raise ValueError("Oversized announcer table")
        return table.original(folder, index)
    data, size, flags = replaced
    if size > 24 << 20:
        raise ValueError("Oversized announcer table")
    if table.packs and hasattr(data, "location"):
        data = table.packs.payload(data)
    return mods.unzstd(data, "announcer index") if flags & 3 else data


def _labels(data):
    magic, version, size = struct.unpack_from("<4sII", data)
    if magic != b"SLI\0" or version != 1 or size > 131072 or len(data) != 12 + size * 16:
        raise ValueError("Invalid label table")
    return {key for key, bank, tone in struct.iter_unpack("<QII", memoryview(data)[12:])}


def _references(chosen, rows):
    clips = {}
    for key, (_, _, owner) in chosen.items():
        match = CLIP.fullmatch(key)
        if match:
            clips.setdefault(match[1], set()).add(owner)
    if not clips:
        return {}, set()
    linked = {row["label"].lower() for row in rows if row.get("kind") == "narration"
              and isinstance(row.get("label"), str)}
    call_ids = set()
    fields = {hex(prc.hash40("characall_label_c%02d" % i)) for i in range(256)}
    for row in rows:
        if row.get("kind") != "ui_chara_db" or not isinstance(row.get("set"), dict):
            continue
        for field, value in row["set"].items():
            if field not in fields or not (isinstance(value, list) and len(value) == 2
                    and value[0] == "hash40" and isinstance(value[1], str)):
                continue
            if re.fullmatch("0x[0-9a-fA-F]{1,10}", value[1]):
                call_ids.add(int(value[1],16))
    referenced = {k for k in clips if k in linked or prc.hash40(k) in call_ids}
    return clips, referenced


def inspect(table, chosen, rows, count_result, log):
    clips, referenced = _references(chosen, rows)
    if not clips:
        return
    try:
        voices = names(_resource(table, STEM + ".nus3audio"))
        missing = referenced.difference(voices)
        for key in missing:
            for owner in clips[key]:
                count_result(owner, "loose_voice")
        log("Announcer clips %d, linked %d, missing from audio bank %d" %
            (len(clips), len(referenced), len(missing)))
        tones = _resource(table, STEM + ".nus3bank")
        if tones[:4] != b"NUS3" or tones[8:12] != b"BANK":
            raise ValueError("Unsupported tone format")
        labels = _labels(_resource(table, SLI))
        log("Announcer references %d, absent tone names %d, absent sound labels %d" %
            (len(referenced), sum(k.encode("ascii")+b"\0" not in tones for k in referenced),
             sum(prc.hash40(k) not in labels for k in referenced)))
    except (ValueError, KeyError, AttributeError, TypeError, IndexError, struct.error, OSError, RuntimeError, OverflowError):
        log("Announcer index check unavailable")

AUDIO, BANK = STEM + ".nus3audio", STEM + ".nus3bank"
TARGETS = (AUDIO, BANK, SLI)
MAX_BANK = 24 << 20
U32 = struct.Struct("<I")
PAIR = struct.Struct("<II")
LABEL = struct.Struct("<QII")


def _chunks(raw, kind):
    if (len(raw) < 12 or raw[:4] != b"NUS3" or raw[8:12] != kind
            or U32.unpack_from(raw, 4)[0] != len(raw)-8):
        raise ValueError("Unexpected announcer format")
    at, chunks = 12, {}
    while at < len(raw):
        tag, size = struct.unpack_from("<4sI", raw, at)
        at += 8
        if at + size > len(raw) or tag in chunks or len(chunks) >= 32:
            raise ValueError("Invalid announcer section")
        chunks[tag] = raw[at:at+size]
        at += size
    return chunks


def _toc(chunks):
    records = [struct.pack("<4sI", tag, len(data)) for tag, data in chunks.items() if tag != b"TOC "]
    return U32.pack(len(records)) + b"".join(records)


def _container(chunks, kind):
    if list(chunks)[-2:] != [b"JUNK", b"PACK"] or any(chunks[b"JUNK"]):
        raise ValueError("Unexpected announcer padding")
    # The two formats align PACK to 16 bytes. Only BANK carries a section directory.
    pos = 12 + 8 * len(chunks) + sum(len(v) for k, v in chunks.items() if k not in (b"PACK", b"JUNK"))
    chunks[b"JUNK"] = bytes(-pos % 16)
    if kind == b"BANK":
        chunks[b"TOC "] = _toc(chunks)
    size = pos + len(chunks[b"JUNK"]) + len(chunks[b"PACK"])
    if size > MAX_BANK:
        raise ValueError("Announcer data too large")
    return b"NUS3" + U32.pack(size-8) + kind + b"".join(
        tag + U32.pack(len(data)) + data for tag, data in chunks.items())


def _append_audio(audio, clips):
    ch = _chunks(audio, b"AUDI")
    if list(ch) != [b"INDX", b"TNID", b"NMOF", b"ADOF", b"TNNM", b"JUNK", b"PACK"]:
        raise ValueError("Unknown announcer audio layout")
    old = U32.unpack(ch[b"INDX"])[0]
    count = old + len(clips)
    if count > 8192 or list(U32.iter_unpack(ch[b"TNID"])) != [(i,) for i in range(old)]:
        raise ValueError("Unrecognized tone IDs")
    # Keep all existing strings and packets intact, including shared payloads.
    old_names = 56 + 16*old
    old_pack = len(audio) - len(ch[b"PACK"])
    labels = bytearray(ch[b"TNNM"])
    payload = bytearray(ch[b"PACK"])
    loc = [x-old_names for x, in U32.iter_unpack(ch[b"NMOF"])]
    packets = [(x-old_pack, n) for x, n in PAIR.iter_unpack(ch[b"ADOF"])]
    for label, clip in clips:
        loc.append(len(labels))
        labels.extend(label.encode("ascii")+b"\0")
        payload.extend(bytes(-len(payload) % 16))
        packets.append((len(payload), len(clip)))
        payload.extend(clip)
    labels.extend(bytes(-len(labels) % 4))
    name_base = 56 + 16*count
    pack_base = (name_base+len(labels)+16+15) & ~15
    ch[b"INDX"] = U32.pack(count)
    ch[b"TNID"] += b"".join(U32.pack(i) for i in range(old, count))
    ch[b"NMOF"] = b"".join(U32.pack(name_base+x) for x in loc)
    ch[b"ADOF"] = b"".join(PAIR.pack(pack_base+x, n) for x, n in packets)
    ch[b"TNNM"], ch[b"PACK"] = bytes(labels), bytes(payload)
    return _container(ch, b"AUDI")


def _tone_rows(ch):
    if _toc(ch) != ch.get(b"TOC "):
        raise ValueError("Invalid bank directory")
    bank = U32.unpack_from(ch[b"BINF"], len(ch[b"BINF"])-4)[0]
    data = ch[b"TONE"]
    count = U32.unpack_from(data)[0]
    if not 1 <= count <= 8192:
        raise ValueError("Invalid tone count")
    records, names = [], []
    cursor = 4 + 8*count
    for i in range(count):
        pos, size = PAIR.unpack_from(data, 4+8*i)
        if pos != cursor or size < 16 or pos+size > len(data):
            raise ValueError("Unexpected tone bounds")
        r = data[pos:pos+size]
        end = 13+r[12]
        if r[12] < 2 or end > size or r[end-1]:
            raise ValueError("Unexpected tone name")
        names.append(r[13:end-1].decode("ascii").lower())
        records.append(r)
        cursor += size
    if cursor != len(data):
        raise ValueError("Unexpected tone suffix")
    return bank, names, records


def _idsp(data):
    if len(data) < 64 or data[:4] != b"IDSP":
        raise ValueError("Unsupported voice clip")
    channels, rate, samples = struct.unpack_from(">III", data, 8)
    start, stride = struct.unpack_from(">II", data, 40)
    if (channels not in (1, 2) or not 8000 <= rate <= 96000 or samples == 0 or
            start < 64 or stride < (samples+13)//14*8 or start+stride*channels > len(data)):
        raise ValueError("Invalid voice clip")
    return rate, channels, samples


def _append_tones(ch, records, clips):
    # Reuse the native character-call routing and mix. IDSP varies by mod.
    template = records[0]
    body = template[(13+template[12]+3)&~3:]
    if len(body) != 292:
        raise ValueError("Unknown call parameters")
    for name, clip in clips:
        text = name.encode("ascii")+b"\0"
        row = template[:12] + bytes([len(text)]) + text
        props = bytearray(body)
        struct.pack_into("<III", props, 188, *_idsp(clip))
        records.append(row+bytes(-len(row) % 4)+props)
    offset = 4+len(records)*8
    index = bytearray(U32.pack(len(records)))
    for row in records:
        index.extend(PAIR.pack(offset, len(row)))
        offset += len(row)
    ch[b"TONE"] = bytes(index)+b"".join(records)
    return _container(ch, b"BANK")


def _link(audio, bank, labels, clips):
    old = names(audio)
    chunks = _chunks(bank, b"BANK")
    bank_id, keys, records = _tone_rows(chunks)
    if not bank_id or len(old) != len(keys) or any(old.get(k) != i for i, k in enumerate(keys)):
        raise ValueError("Audio and tone tables differ")
    seen = _labels(labels)
    entries = list(LABEL.iter_unpack(labels[12:]))
    if (not any(i == bank_id and t < len(keys) and prc.hash40(keys[t]) == h for h,i,t in entries)
            or any(x[0] > y[0] for x,y in zip(entries, entries[1:]))):
        raise ValueError("Unrecognized announcer labels")
    added = []
    for name, clip in clips:
        h = prc.hash40(name)
        if name in old or h in seen:
            continue
        entries.append((h, bank_id, len(old)+len(added)))
        seen.add(h)
        added.append((name, clip))
    if not added:
        return {}, []
    merged = _append_audio(audio, added)
    tones = _append_tones(chunks, records, added)
    entries.sort(key=lambda e:e[0])  # Binary search, preserve duplicate-key precedence.
    sli = labels[:8]+U32.pack(len(entries))+b"".join(LABEL.pack(*e) for e in entries)
    check = names(merged)
    _, tone_names, _ = _tone_rows(_chunks(tones, b"BANK"))
    if (len(check) != len(old)+len(added) or not old.items() <= check.items()
            or any(check.get(k) != i for i,k in enumerate(tone_names))
            or not seen <= _labels(sli)):
        raise ValueError("Incomplete announcer merge")
    return {AUDIO:merged, BANK:tones, SLI:sli}, [k for k,_ in added]


def merge(table, chosen, rows, order, log):
    # A new plugin may register its roster after this first apply. Prepare
    # valid loose calls now so they work as soon as the roster references them.
    wanted, _ = _references(chosen, rows)
    if not wanted:
        return {}, []
    # Standard and legacy clip folders can supply the same name. Resolve it
    # once in the user's regular file order before assigning tone numbers.
    rank = {owner:i for i,owner in enumerate(order)}
    selected = {}
    for path, src, owner in chosen.values():
        m = CLIP.fullmatch(path.lower())
        if m and m[1] in wanted:
            name = m[1]
            if name not in selected or rank.get(owner,-1) >= rank.get(selected[name][2],-1):
                selected[name] = path, src, owner
    audio = _resource(table, AUDIO)
    known = names(audio)
    budget = MAX_BANK-len(audio)
    clips = []
    unreadable = oversized = invalid = 0
    for name in sorted(selected):
        if name in known:
            continue
        try:
            with open(selected[name][1], "rb") as f:
                raw = f.read(min(2 << 20, max(0,budget))+1)
        except OSError:
            unreadable += 1
            continue
        if len(raw) > min(2 << 20, budget):
            oversized += 1
            continue
        try:
            _idsp(raw)
        except ValueError:
            invalid += 1
            continue
        clips.append((name,raw))
        budget -= len(raw)
    if unreadable or oversized or invalid:
        log("Announcer clips unreadable %d, over budget %d, invalid %d" % (unreadable, oversized, invalid))
    if not clips:
        return {}, []
    result, linked = _link(audio, _resource(table,BANK), _resource(table,SLI), clips)
    if len(linked) < len(clips):
        log("Announcer labels already assigned %d" % (len(clips)-len(linked)))
    if not result:
        return {}, []
    targets = {key:_target(table,key) for key in result}
    if len(set(targets.values())) != 3:
        raise ValueError("Overlapping announcer tables")
    previous = {k:table.replaced.get(f,{}).get(i) for k,(f,i) in targets.items()}
    try:
        for k,(f,i) in targets.items():
            table.replace(f,i,result[k])
    except BaseException:
        for k,(f,i) in targets.items():
            if previous[k] is not None:
                table.replaced.setdefault(f,{})[i] = previous[k]
            elif f in table.replaced:
                table.replaced[f].pop(i,None)
                if not table.replaced[f]:
                    del table.replaced[f]
        raise
    log("Announcer calls added %d" % len(linked))
    return result, [selected[k] for k in linked]
