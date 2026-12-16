"""Compile stock Smash NROs from the player's updated resource archive on the PS5."""
import json
import os
import struct

import recomp
from compact_calls import compact_landing_calls
from fighter_outline import outlined_unit
from arc_index import NRO_NAMES
from boot_layout import BUILD_IDS, NRO_BASE, NRO_SLOT
from eh import landing_pads
from funcs import functions
from launch_io import file_digest, reader, report
from lift import Lifter
from nso import Module
from startup_build import cached_unit, compile_cached, object_symbols, write_atomic
from stock_roster import MANIFEST, STOCK_MODULES, TABLE, entry_digest, object_name, table_source
from unit_queue import UnitQueue


def selected_modules(root):
    try:
        with reader(os.path.join(root, "opensmash-build.json")) as stream:
            if stream.seek(0, 2) > 8192:
                raise ValueError("Game module selection is too large")
            stream.seek(0)
            config = json.loads(stream.read())
    except FileNotFoundError:
        return []
    names = config.get("modules") if isinstance(config, dict) else None
    if not isinstance(names, list) or any(not isinstance(n, str) or n not in NRO_NAMES for n in names):
        raise ValueError("Expected a list of stock game module names in opensmash-build.json")
    return list(dict.fromkeys(names))


def stock_module_order(index):
    expected = set(STOCK_MODULES)
    present = set(index["modules"])
    if present != expected:
        raise ValueError("Incomplete 13.0.5 stock module set: " + ", ".join(sorted(expected ^ present)))
    return STOCK_MODULES


def build_order(priority, canonical):
    first = ["lua2cpp_" + name for name in priority]
    if set(first) - set(canonical):
        raise ValueError("Unknown stock module in build priority")
    return tuple(dict.fromkeys([*first, *canonical]))


def publish_stock_table(folder, order, records, compiler, abi):
    """Publish a linkable table only after every stock module has finished."""
    if tuple(order) != STOCK_MODULES or set(records) != set(order):
        raise ValueError("The stock fighter table is incomplete")
    symbols = ["rt_module_" + name for name in order]
    registry = compiler.compile_unit(table_source(), False)
    defined, missing = object_symbols(registry)
    if not {"rt_nro_modules", "rt_nro_count"} <= defined or {s for s in missing if s.startswith("rt_module_")} != set(symbols):
        raise ValueError("The PS5 compiler omitted a stock module from the player table")
    write_atomic(os.path.join(folder, TABLE), registry)
    manifest = {"abi": abi, "table": TABLE, "table_sha256": compiler.sha256(registry).hex(),
                "modules": [{"name": name, "object": object_name(name),
                             "sha256": records[name]["object"], "build_id": records[name]["build_id"],
                             "functions": records[name]["functions"], "factories": records[name]["factories"],
                             "entry_offsets_sha256": records[name]["entry_offsets_sha256"],
                             "factory_offsets": records[name]["factory_offsets"]}
                            for name in order]}
    write_atomic(os.path.join(folder, MANIFEST), json.dumps(manifest, indent=2).encode())
    return manifest


def link_fighter_library(name, folder, result, compiler, abi):
    """Link a stock module for a developer's desktop ABI check."""
    library_dir = os.path.join(folder, "player", "fighters")
    os.makedirs(library_dir, exist_ok=True)
    path = os.path.join(library_dir, name + ".so")
    receipt = os.path.join(library_dir, name + ".json")
    try:
        with reader(receipt) as stream:
            prior = json.loads(stream.read())
        if prior["abi"] == abi and prior["object"] == result["object"] and file_digest(path) == prior["library"]:
            return prior["library"]
    except (FileNotFoundError, ValueError, KeyError):
        pass
    source = '#define OPENSMASH_FIGHTER_DESCRIPTOR rt_module_' + name + '\n#include "ps5/fighter_entry.h"\n'
    bridge = compiler.compile_unit(source, False)
    with reader(os.path.join(folder, object_name(name))) as stream:
        obj = stream.read()
    if compiler.sha256(obj).hex() != result["object"]:
        raise ValueError("Object changed before linking the fighter library for " + name)
    library = compiler.link_fighter([bridge, obj])
    if (len(library) < 64 or library[:6] != b"\x7fELF\x02\x01"
            or struct.unpack_from("<HH", library, 16) != (3, 62)):
        raise ValueError("The PS5 linker did not produce a native fighter library for " + name)
    digest = compiler.sha256(library).hex()
    write_atomic(path, library)
    write_atomic(receipt, json.dumps({"abi": abi, "object": result["object"], "library": digest}).encode())
    return digest


def source_groups(ranges, budget=8000):
    group, instructions = [], 0
    for start, size in ranges:
        if group and instructions + size // 4 > budget:
            yield group
            group, instructions = [], 0
        group.append((start, size))
        instructions += size // 4
    if group:
        yield group


def stock_code_ranges(module, ranges):
    # The PC discovery pass includes the 128-byte NRO header as entry zero. For
    # stock headers beginning with UDF #0, entering at zero traps immediately.
    # The following size fields and build ID are data and can contain any words.
    if ranges and ranges[0] == (0, 0x80) and module.image[0x10:0x14] == b"NRO0" and module.u32(0) == 0:
        return [(0, 4), *ranges[1:]]
    return ranges


def read_fighter(image, index, name, compiler):
    entry = index["modules"][name]
    size, stored, offset = entry["size"], entry["stored"], entry["offset"]
    if not 0x80 <= size <= NRO_SLOT or not 0 < stored <= NRO_SLOT or not 0 <= offset <= index["archive_size"] - stored:
        raise ValueError("Invalid stock module range for " + name)
    raw = image.read(index["archive_offset"] + offset, stored)
    if len(raw) != stored:
        raise ValueError("Incomplete archive read for " + name)
    if entry["compressed"]:
        raw = compiler.zstd_table(raw, size)
    if len(raw) != size or raw[0x10:0x14] != b"NRO0":
        raise ValueError("Invalid NRO header or size for " + name)
    start, length = struct.unpack_from("<II", raw, 0x30)
    if start + length > len(raw):
        raise ValueError("Truncated data segment for " + name)
    return raw


def _generate(name, raw, base, imports, accept):
    """Lift one module. No filesystem, compiler, linker or user interface calls."""
    module = Module(name, raw=raw)
    if not 0 < module.mem_end <= NRO_SLOT:
        raise ValueError("Stock module exceeds its guest address slot: " + name)
    found, ranges = functions(module)
    ranges = stock_code_ranges(module, ranges)
    sizes = dict(ranges)
    forward = recomp.forwards(module, base, found, ranges, name)
    exact, callers = recomp.resolve_hooks(module, base, sizes, name, set(found), imports, recomp.native_only(forward))
    jumps = recomp.setjmp_targets(module)
    lifter = Lifter(module.image, set(found), base, forward, jumps, landing_pads(module), exact, callers,
                    recomp.hookables(base, jumps), recomp.code_patches(module, name))
    # All eight fighters share the common frame code, and active items run every frame.
    usual_emit = recomp.unit_source if name in ("lua2cpp_common", "lua2cpp_item") else outlined_unit
    unit_budget = 25000
    calls = set()
    for i, group in enumerate(source_groups(ranges, budget=unit_budget)):
        # The item registration routine alone is over 200,000 guest instructions.
        emit = outlined_unit if group[0][1] > 4 * unit_budget else usual_emit
        source, external, unsupported = emit(lifter, group)
        if unsupported:
            raise ValueError(f"{name} has {unsupported} untranslated instructions in unit {i}")
        source = compact_landing_calls(source)
        cpp = "__try" in source
        if cpp:
            source = '#include "recomp.h"\nextern "C" {\n' + source + '}\n'
        calls.update(external)
        accept(source, cpp, len(group), len(ranges))
    if not ranges or calls.difference(sizes):
        raise ValueError("Incomplete set of stock game functions for " + name)
    table, import_count, relocations = recomp.module_table(module, name, base, ranges, ())
    wrapper_bodies = {f"f_{base + a:x}_orig" for a, kind in forward.items() if isinstance(kind, tuple)}
    wrapper_bodies.update(f"f_{base + a:x}_body" for a in lifter.hookable)
    factories = {symbol: address for symbol, address, _, flags, _ in module.exports
                 if "create_agent_" in symbol and flags & 15 == 2}
    return (table, import_count, relocations, tuple(sizes), wrapper_bodies, factories,
            module.build_id, len(module.exports))


def prepare_fighter(name, raw, base, imports):
    """Return plain data owned by this worker. Only the parent can publish files."""
    units = []
    spec = _generate(name, raw, base, imports, lambda *unit: units.append(unit))
    return units, spec


def build_fighter(name, raw, base, boot_hash, imports, folder, compiler, abi, prepared=None):
    os.makedirs(folder, exist_ok=True)
    fingerprint = compiler.sha256(raw).hex()
    identity = compiler.sha256(f"{name} {base:x} {fingerprint} {boot_hash}".encode()).hex()
    saved = cached_unit(folder, name, identity, compiler, abi)
    if saved and "factory_offsets" in saved[1] and "entry_offsets_sha256" in saved[1]:
        return saved[1]
    objects, complete = [], 0

    def compiled(slot, obj, count, total):
        nonlocal complete
        objects[slot] = obj
        complete += count
        compiler.progress(f"{name}: {complete} of {total} functions compiled")

    def submit(source, cpp, count, total):
        index = len(objects)
        objects.append(None)
        queue.add(f"unit-{index:04d}", source, cpp,
                  lambda obj: compiled(index, obj, count, total), compact=True)

    with UnitQueue(folder, compiler, abi, completion_order=True) as queue:
        if prepared is None:
            spec = _generate(name, raw, base, imports, submit)
        else:
            units, spec = prepared
            for unit in units:
                submit(*unit)
    table, import_count, relocations, sizes, wrapper_bodies, factories, build_id, export_count = spec
    objects.append(compile_cached(folder, "table", table, False, compiler, abi))
    obj = compiler.link_objects(objects)
    defined, missing = object_symbols(obj)
    entries = {f"f_{base + a:x}" for a in sizes}
    if {s for s in defined - wrapper_bodies if s.startswith("f_")} != entries or "rt_module_" + name not in defined or any(
            s.startswith("f_") for s in missing):
        raise ValueError("The linked module does not contain all guest functions for " + name)
    for symbol, address in factories.items():
        if f"f_{base + address:x}" not in defined:
            raise ValueError(f"{name} has no compiled entry for {symbol}")
    result = {"abi": abi, "input": identity, "source_sha256": fingerprint, "object": compiler.sha256(obj).hex(),
              "base": base, "build_id": build_id, "functions": len(entries), "exports": export_count,
              "factories": len(factories), "factory_offsets": factories,
              "entry_offsets_sha256": entry_digest(sizes, compiler.sha256),
              "imports": import_count, "relocations": relocations, "runtime_symbols": sorted(missing)}
    write_atomic(os.path.join(folder, name + ".o"), obj)
    write_atomic(os.path.join(folder, name + ".json"), json.dumps(result, indent=2).encode())
    return result


def _roster_inputs(selection, order, image, index, folder, imports, compiler):
    """Prepare a few independent fighters ahead. Keep the big shared modules streaming."""
    from collections import deque
    depth = 0
    if (callable(getattr(compiler, "submit_lift", None)) and callable(getattr(compiler, "finish_lift", None))
            and callable(getattr(compiler, "compiler_window", None))):
        slots, wide = compiler.compiler_window()
        if wide and slots >= 6:
            depth = min(5, slots // 2)
    if depth:
        report(f"Preparing up to {depth} independent fighter modules in parallel")
    pending = deque()
    names = iter(selection)

    def feed():
        nonlocal depth
        while len(pending) < max(1, depth):
            name = next(names, None)
            if name is None:
                break
            address = NRO_BASE + order.index(name) * NRO_SLOT
            raw = read_fighter(image, index, name, compiler)
            output = os.path.join(folder, "fighters", name)
            ticket = None
            if (depth and name not in ("lua2cpp_common", "lua2cpp_item") and len(raw) <= 4 << 20
                    and not os.path.exists(os.path.join(output, name + ".json"))):
                try:
                    ticket = compiler.submit_lift(name, raw, address, imports)
                except (RuntimeError, MemoryError):
                    report("Fighter worker unavailable. Continuing on the setup thread.")
                    depth = 0
            pending.append((name, address, raw, output, ticket))

    feed()
    next_lift = getattr(compiler, "next_lift", None)
    completed = 0
    while pending:
        # Later modules can finish before the first. Compile those now and
        # refill the slot. Addresses and final table order always come from
        # the canonical roster, independently of the order of completion.
        slot = 0
        if depth and callable(next_lift) and pending[0][4] is not None:
            ready = [i for i, entry in enumerate(pending) if entry[4] is not None]
            tickets = tuple(pending[i][4] for i in ready)
            index_ready = next_lift(tickets, False)
            if index_ready == -1 and len(ready) < len(pending):
                slot = next(i for i, entry in enumerate(pending) if entry[4] is None)
            else:
                if index_ready == -1:
                    compiler.progress(f"Preparing fighters ({completed}/{len(selection)} complete)")
                    index_ready = next_lift(tickets, True)
                if not 0 <= index_ready < len(ready):
                    raise RuntimeError("Invalid fighter completion index")
                slot = ready[index_ready]
            del tickets
        name, address, raw, output, ticket = pending[slot]
        del pending[slot]
        prepared = None
        if ticket is not None:
            try:
                prepared = compiler.finish_lift(ticket)
            except (RuntimeError, MemoryError):
                # Run the same translator in the parent. A bad module must
                # still fail its normal checks and never enter the roster.
                report("Fighter preparation retry on setup thread: " + name)
                depth = 0
        if depth:
            feed()
        yield name, address, raw, output, prepared
        completed += 1
        del prepared, raw, ticket
        if not depth:
            feed()


def build_stock(priority, paths, keys, archive, folder, compiler, abi):
    from game_assets import fighter_index, open_updated_image, resource_info
    from game_card import card_filesystem, open_card
    compiler.progress("Reading the game's cross-module function bindings")
    boot, hashes = {}, {}
    for name, ident in BUILD_IDS.items():
        raw = archive.read_module(name)
        boot[name] = Module(name, raw=raw, digest=compiler.sha256)
        if not boot[name].verified or boot[name].build_id != ident:
            raise ValueError("Unexpected boot executable for the fighter build: " + name)
        hashes[name] = compiler.sha256(raw).hex()
    imports = recomp.hook_imports(boot)
    boot_hash = compiler.sha256(json.dumps(hashes, sort_keys=True).encode()).hex()
    del boot, raw
    with open_card(paths) as card:
        if card is None:
            raise ValueError("The fighter build requires the extracted game card")
        base, _ = card_filesystem(card, keys)
        with open_updated_image(card, base, archive.section.nca, compiler) as image:
            index = fighter_index(image, resource_info(image, compiler), compiler)
            order = stock_module_order(index)
            write_atomic(os.path.join(folder, "fighter-modules.json"), json.dumps(index, sort_keys=True).encode())
            selection = build_order(priority, order)
            records = {}
            inputs = _roster_inputs(selection, order, image, index, folder, imports, compiler)
            for number, (name, address, raw, output, prepared) in enumerate(inputs, 1):
                compiler.progress(f"Game module {number} of {len(selection)}: {name}")
                result = build_fighter(name, raw, address, boot_hash, imports, output, compiler, abi, prepared)
                records[name] = result
                report(f"{name}: verified {result['functions']} compiled functions and {result['exports']} exports. "
                       f"Output SHA-256 {result['object']}")
    publish_stock_table(folder, order, records, compiler, abi)
    return len(selection)
