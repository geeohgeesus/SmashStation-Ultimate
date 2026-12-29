"""Keep completed modules and their reusable units. Only link batches are transient."""
import errno
import json
import os
import re

from cache_compat import compatible
from launch_io import file_digest, reader, report
from startup_build import write_atomic


def clear_interrupted_outputs(player, outputs):
    # Called by the single setup thread before any writers start, including
    # on cache hits. Only SSU's exact output scratch names are eligible.
    if os.path.islink(player):
        return
    for name in outputs:
        if name != os.path.basename(name):
            continue
        path = os.path.join(player, name + ".partial")
        if os.path.isfile(path) and not os.path.islink(path):
            os.unlink(path)


def save_image(path, data, digest, *, stock=None):
    """A changed receipt can describe an identical image. Check the actual bytes."""
    try:
        with reader(path) as existing:
            same_size = existing.seek(0, 2) == len(data)
        if same_size and file_digest(path) == digest:
            if os.path.basename(path) == "game.so":
                report(f"Reused verified linked image, {len(data)} bytes")
            return
    except FileNotFoundError:
        pass
    try:
        write_atomic(path, data)
        return
    except OSError as error:
        if error.errno != errno.ENOSPC or stock is None or not reclaim_fighter_units(stock):
            raise
    # Only one retry, and only after recovering space. Never discard a player.
    write_atomic(path, data)


def reclaim_fighter_units(folder):
    """Last resort for a genuinely changed player. Never remove a fighter module."""
    from build_identity import FIGHTER_ABI
    from stock_roster import STOCK_MODULES, link_inputs, read_manifest
    parent = os.path.join(folder, "fighters")
    if os.path.islink(folder) or os.path.islink(parent):
        return 0
    try:
        manifest = read_manifest(folder)
        # Check the entire ordered roster, ABI, table and assembled file hashes.
        link_inputs(folder, FIGHTER_ABI, manifest=manifest)
    except (OSError, ValueError, TypeError, KeyError):
        return 0
    count = total = 0
    for name, module in zip(STOCK_MODULES, manifest["modules"]):
        directory = os.path.join(parent, name)
        record = os.path.join(directory, name + ".json")
        try:
            if any(os.path.islink(p) for p in (directory, record, os.path.join(directory, name + ".o"))):
                continue
            with reader(record) as stream:
                info = json.loads(stream.read(1 << 20))
            if (not isinstance(info, dict) or not compatible(info.get("abi"), FIGHTER_ABI)
                    or info.get("object") != module["sha256"] or "factory_offsets" not in info
                    or "entry_offsets_sha256" not in info):
                continue
            for leaf in os.listdir(directory):
                if not re.fullmatch(r"unit-[0-9]{4}\.(?:json|o)", leaf):
                    continue
                path = os.path.join(directory, leaf)
                if os.path.isfile(path) and not os.path.islink(path):
                    length = os.stat(path).st_size
                    os.unlink(path)
                    count += 1
                    total += length
        except (OSError, KeyError, TypeError, ValueError):
            continue
    if count:
        report(f"Reclaimed {count} temporary fighter files, {total} bytes")
    return total


def reclaim_parts(folder, abi):
    """Reclaim only numbered link batches whose assembled object is verified.

    Keep unit-NNNN files available to stage and plugin builds. The compiler
    needs only those units to regenerate a batch. A partial cleanup is safe
    to repeat, and an incomplete or incompatible module keeps all its parts.
    """
    full = os.path.join(folder, "full")
    if os.path.islink(folder) or os.path.islink(full):
        return
    count = total = 0
    for name in ("main", "subsdk0", "sdk"):
        directory = os.path.join(full, name)
        receipt = os.path.join(directory, name + ".json")
        obj = os.path.join(directory, name + ".o")
        try:
            if any(os.path.islink(p) for p in (directory, receipt, obj)):
                continue
            with reader(receipt) as stream:
                record = json.loads(stream.read(1 << 20))
            if (not isinstance(record, dict) or record.get("format") != 1 or record.get("module") != name
                    or not compatible(record.get("abi"), abi)):
                continue
            # The last link input is the module table, never a batch.
            inputs = record.get("link_inputs")
            if type(inputs) is not int or not 2 <= inputs <= 512:
                continue
            parts = [os.path.join(directory, f"part-{i:04d}." + suffix)
                     for i in range(inputs - 1) for suffix in ("o", "json")]
            pending = [p for p in parts if os.path.isfile(p) and not os.path.islink(p)]
            if not pending or file_digest(obj) != record["object"]:
                continue
            for path in pending:
                length = os.stat(path).st_size
                os.unlink(path)
                count += 1
                total += length
        except (OSError, KeyError, TypeError, ValueError):
            # Scratch cleanup must never block an otherwise usable build.
            continue
    if count:
        report(f"Reclaimed {count} temporary link files, {total} bytes")
