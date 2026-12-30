"""Compile every guest function of the 13.0.5 boot modules into verified relocatable objects.

startup_program.build_program compiles only the functions startup reaches, and
player_files.prepare_player turns that program into the player memory images
(<module>.reloc.bin) and startup module tables. This module compiles the full
function set of main, subsdk0 and sdk the way tools/recomp.py's build does: the same
forwards (native SDK replacements, SDK wraps, libunwind's jumpto), Skyline hook
targets and inline hooks, code patches, exception units and full module table.

Each module has an isolated cache in <folder>/full/<name>. Nothing is written outside
those folders, so the startup program, player images and player tables are left as
they are. The images still come from the existing startup path.
"""
from bisect import bisect_right
import json
import os

import recomp
from boot_layout import BASES
from compact_calls import compact_landing_calls
from fighter_build import source_groups
from launch_io import file_digest
from startup_build import cached_unit, compile_cached, object_symbols, write_atomic
from startup_program import GameModule
from unit_queue import GIANT_SOURCE, UnitQueue

NAMES = ("main", "subsdk0", "sdk")
LINK_LIMIT = 512      # build_io.c link_objects accepts 1 to 512 inputs per link
LINK_BATCH = 64       # compiled units held in memory before an intermediate relocatable link
PART_WINDOW = 4       # LINK_BATCH groups compiled ahead of their part links (high-memory pool only)
HELD_PARTS = 256 << 20  # bytes of compiled unit objects held before a drain and the part links
UNIT_BUDGET = 25000   # guest instructions per compilation unit, as for the stock fighters
FORMAT = 1            # receipt layout of the full program objects


# 13.0.5 function starts in the battle object, fighter and position update
# paths. Use guest offsets so that moving a unit boundary can't move the
# optimization to unrelated code. Heavy animation kernels also qualify by
# their emitted vector operations, independently of the selected fighters.
BATTLE_ROOTS = frozenset((0x3A7F70, 0x3AC660, 0x3AD190, 0x3AD880, 0x614630, 0x616580,
                          0x62CB80, 0x62D800, 0x646FE0, 0x660640, 0x6D9CD0, 0x6E1E20, 0x1341280))
BATTLE_PREFIX = "#define SSU_BATTLE_MATH 1\n"


def battle_unit(name, group, source):
    # Keep exceptional-sized units on the existing, lower-memory pipeline.
    # The prefix travels with the source through every queue path and changes
    # its digest *before* looking up cached objects (including serial builds).
    if name != "main" or len(source) > GIANT_SOURCE or group[0][1] > UNIT_BUDGET * 4:
        return source
    if (any(start in BATTLE_ROOTS for start, _ in group)
            or source.count("rt_tbl(c,") >= 64 or source.count("rt_nan_any32(") >= 384):
        return BATTLE_PREFIX + source
    return source


def link_limited(objects, compiler, limit=LINK_LIMIT):
    """Link with the console linker's input limit by joining relocatable groups first."""
    if not 2 <= limit <= LINK_LIMIT:
        raise ValueError("Invalid link group size")
    objects = list(objects)
    if not objects:
        raise ValueError("Nothing to link")
    while len(objects) > limit:
        objects = [compiler.link_objects(objects[i:i + limit]) for i in range(0, len(objects), limit)]
    return compiler.link_objects(objects)


def unit_text(lifter, group):
    """recomp.unit_source for a group, with the PS5 landing helpers and a C++ exception unit when needed."""
    source, external, bad = recomp.unit_source(lifter, group)
    source = compact_landing_calls(source)
    cpp = "__try" in source
    if cpp:
        lines = source.split("\n")
        head = 0
        while head < len(lines) and lines[head].startswith("#include"):
            head += 1
        source = "\n".join([*lines[:head], 'extern "C" {', *lines[head:], "}", ""])
    return source, cpp, external, bad


def inline_points_in(points, ranges):
    """The inline hook offsets that fall inside a function, as recomp.py's _build selects them."""
    starts = [a for a, _ in ranges]
    found = set()
    for pc in points:
        i = bisect_right(starts, pc) - 1
        if i >= 0 and pc < starts[i] + ranges[i][1]:
            found.add(pc)
    return found


def plugin_state(name):
    return {"hooks": sorted(recomp.hookable(name)), "inline": sorted(recomp.inline_points(name)),
            "patches": [list(p) for p in recomp.plugin_patches(name)]}


def module_identity(name, fingerprints, state, compiler):
    record = {"format": FORMAT, "module": name, "base": BASES[name], "modules": fingerprints, "plugins": state,
              "unit_budget": UNIT_BUDGET, "link_batch": LINK_BATCH}
    if name == "main":
        record["battle_math"] = BATTLE_PREFIX
    return compiler.sha256(json.dumps(record, sort_keys=True).encode()).hex()


def cached_object(out, name, identity, compiler, abi):
    saved = cached_unit(out, name, identity, compiler, abi)
    if saved and saved[1].get("format") == FORMAT and saved[1].get("module") == name:
        return os.path.join(out, name + ".o")
    return None


def link_part(out, index, objects, compiler, abi):
    """One cached intermediate relocatable object of at most LINK_LIMIT units."""
    digest = compiler.sha256("\n".join(compiler.sha256(o).hex() for o in objects).encode()).hex()
    name = f"part-{index:04d}"
    saved = cached_unit(out, name, digest, compiler, abi)
    if saved:
        return saved[0]
    obj = link_limited(objects, compiler)
    object_symbols(obj)
    record = {"abi": abi, "input": digest, "object": compiler.sha256(obj).hex(), "units": len(objects)}
    write_atomic(os.path.join(out, name + ".o"), obj)
    write_atomic(os.path.join(out, name + ".json"), json.dumps(record).encode())
    return obj


def build_module(mod, out, identity, fingerprint, state, compiler, abi, progress, *, reuse_from=None):
    os.makedirs(out, exist_ok=True)
    name, base, lifter = mod.name, mod.base, mod.lifter
    ranges = sorted(mod.sizes.items())
    if not ranges:
        raise ValueError("No functions found in " + name)
    hooks = mod.full_hooks
    inline = inline_points_in(state["inline"], ranges)
    lifter.inline = inline
    groups = list(source_groups(ranges, budget=UNIT_BUDGET))
    groups_held, held, parts, calls, untranslated, done = [], 0, [], set(), 0, 0

    reused = 0

    def compiled(batch, slot, obj, external, bad, count):
        nonlocal untranslated, done, held
        batch[slot] = obj
        held += len(obj)
        calls.update(external)
        untranslated += bad
        done += count
        progress(f"{name}: {done} of {len(ranges)} functions compiled")

    def link_ready(queue, final=False):
        """Link finished LINK_BATCH groups in order. Only after every ticket was collected."""
        nonlocal held
        if not queue.idle:
            raise RuntimeError("Part link requested while compile tickets are outstanding")
        while groups_held:
            batch = groups_held[0]
            if any(obj is None for obj in batch) or (len(batch) < LINK_BATCH and not final):
                break
            parts.append(link_part(out, len(parts), batch, compiler, abi))
            held -= sum(len(obj) for obj in batch)
            del groups_held[0]

    # Native workers compile earlier units while later ones are lifted. The parts keep
    # their LINK_BATCH boundaries. With the high-memory pool, several groups stay in
    # flight: the queue drains only when PART_WINDOW groups or HELD_PARTS bytes are
    # held, and the finished groups are then linked in order. Serial, low-memory and
    # older compilers still collect every unit and link at each boundary.
    with UnitQueue(out, compiler, abi, completion_order=True) as queue:
        window = PART_WINDOW if queue.wide else 1
        for i, group in enumerate(groups):
            if i and i % LINK_BATCH == 0:
                if window == 1 or len(groups_held) >= window or held >= HELD_PARTS:
                    queue.drain()
                    link_ready(queue)
                groups_held.append([])
            elif not groups_held:
                groups_held.append([])
            source, cpp, external, bad = unit_text(lifter, group)
            source = battle_unit(name, group, source)
            # Native jobs can finish out of order. Reserve the original link
            # position before add(), which can return a cache hit immediately.
            batch = groups_held[-1]
            slot = len(batch)
            batch.append(None)
            key = f"unit-{i:04d}"
            # Both paths generate compact units with the same compiler.
            # Only borrow an object when this exact post-hook source,
            # compatible ABI and the on-disk object digest all agree.
            shared = None
            if reuse_from is not None:
                digest = compiler.sha256(source.encode()).hex()
                shared = cached_unit(reuse_from, key, digest, compiler, abi)
            if shared:
                compiled(batch, slot, shared[0], external, bad, len(group))
                reused += 1
                del shared
            else:
                queue.add(key, source, cpp,
                          lambda obj, batch=batch, slot=slot, external=external, bad=bad, count=len(group):
                          compiled(batch, slot, obj, external, bad, count), compact=True)
            del source
            # Memory limit reached inside a group: drain, then link the earlier
            # finished groups in order, never the one still being filled.
            if window > 1 and held >= HELD_PARTS and len(groups_held) > 1:
                queue.drain()
                link_ready(queue)
        queue.drain()
        link_ready(queue, final=True)
        if groups_held or held:
            raise RuntimeError("Incomplete object group after draining the compiler")
    del groups_held, batch
    if reused:
        progress(f"Reused {reused} verified {name} units from the base game")
    missing = sorted(calls.difference(mod.sizes))
    table, import_count, relocations = recomp.module_table(mod.module, name, base, ranges, missing, hooks)
    parts.append(compile_cached(out, "table", table, False, compiler, abi))
    progress(f"Linking the full {name} program")
    link_inputs = len(parts)
    obj = link_limited(parts, compiler)
    del parts
    defined, unresolved = object_symbols(obj)
    entries = {f"f_{base + a:x}" for a in mod.sizes}
    stubs = {f"f_{base + a:x}" for a in missing}
    bodies = {f"f_{base + a:x}_orig" for a, kind in mod.forward.items() if isinstance(kind, tuple)}
    bodies.update(f"f_{base + a:x}_body" for a in lifter.hookable)
    guest = {s for s in defined if s.startswith("f_")}
    if (guest - bodies != entries | stubs or not {f"f_{base + a:x}_orig" for a in hooks} <= defined
            or "rt_module_" + name not in defined or any(s.startswith("f_") for s in unresolved)):
        raise ValueError("The linked full program does not contain every guest function of " + name)
    digest = compiler.sha256(obj).hex()
    receipt = {"abi": abi, "input": identity, "object": digest, "format": FORMAT, "module": name, "base": base,
               "build_id": mod.module.build_id, "source_sha256": fingerprint, "functions": len(entries),
               "units": len(groups), "link_inputs": link_inputs, "missing_calls": len(missing),
               "untranslated": untranslated, "unresolved_jump_tables": len(getattr(lifter, "unresolved", ())),
               "forwards": len(mod.forward), "hooks": len(hooks), "inline_hooks": len(inline),
               "imports": import_count, "relocations": relocations, "runtime_symbols": sorted(unresolved)}
    path = os.path.join(out, name + ".o")
    write_atomic(path, obj)
    del obj
    if file_digest(path) != digest:
        raise OSError("Incomplete full program object for " + name)
    write_atomic(os.path.join(out, name + ".json"), json.dumps(receipt, indent=2).encode())
    return path


def build_full_program(archive, folder, compiler, abi, progress, *, reuse_from=None):
    """Compile main, subsdk0 and sdk completely. Returns {name: verified relocatable .o path}."""
    root = os.path.join(folder, "full")
    raw, fingerprints = {}, {}
    for name in NAMES:
        progress("Reading " + name + " from your update")
        raw[name] = archive.read_module(name)
        fingerprints[name] = compiler.sha256(raw[name]).hex()
    outputs, identities = {}, {}
    try:
        states = {name: plugin_state(name) for name in NAMES}
        for name in NAMES:
            identities[name] = module_identity(name, fingerprints, states[name], compiler)
            path = cached_object(os.path.join(root, name), name, identities[name], compiler, abi)
            if path:
                progress("Verified the existing full build of " + name)
                outputs[name] = path
        if len(outputs) == len(NAMES):
            return {name: outputs[name] for name in NAMES}
        modules = []
        for name in NAMES:
            progress("Finding functions in " + name)
            modules.append(GameModule(name, raw.pop(name), compiler.sha256))
        for mod in modules:
            # recomp.py _build: a Skyline hook target is reached through the dispatch table.
            mod.full_hooks = [off for off in states[mod.name]["hooks"] if off in mod.sizes and off not in mod.forward]
            mod.forward.update({off: ("hook", None) for off in mod.full_hooks})
        imports = recomp.hook_imports({m.name: m.module for m in modules}, {m.name: (m.stubs, m.tails) for m in modules})
        for mod in modules:
            mod.prepare(imports)
        for mod in modules:
            if mod.name not in outputs:
                shared = os.path.join(reuse_from, "full", mod.name) if reuse_from is not None else None
                outputs[mod.name] = build_module(mod, os.path.join(root, mod.name), identities[mod.name],
                                                 fingerprints[mod.name], states[mod.name], compiler, abi, progress,
                                                 reuse_from=shared)
            mod.lifter = None
    except SystemExit as exc:
        raise ValueError(str(exc)) from None
    return {name: outputs[name] for name in NAMES}
