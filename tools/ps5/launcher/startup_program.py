"""Compile startup calls and callbacks using the PC port's SDK and exception rules."""
from collections import deque
import json
import os

import recomp
from boot_layout import BASES, BUILD_IDS, SDK_CALLBACKS
from eh import landing_pads
from funcs import code_addresses, functions
from lift import Lifter
from nso import Module
from startup_build import cached_unit, compile_cached, object_symbols, startup_functions, write_atomic


class GameModule:
    def __init__(self, name, raw, sha256):
        self.name, self.base = name, BASES[name]
        self.module = m = Module(name, raw=raw, digest=sha256)
        if not m.verified or m.build_id != BUILD_IDS[name]:
            raise ValueError("Invalid 13.0.5 executable or segment hashes for " + name)
        found, ranges = functions(m)
        self.entries, self.sizes = set(found), dict(ranges)
        self.stubs = recomp.stub_symbols(m, self.sizes)
        self.forward = recomp.forwards(m, self.base, found, ranges, name)
        self.tails = recomp.tail_graph(m, self.sizes, self.entries, recomp.native_only(self.forward))

    def prepare(self, imports):
        m = self.module
        exact, callers = recomp.resolve_hooks(m, self.base, self.sizes, self.name, self.entries, imports,
                                              recomp.native_only(self.forward))
        jumps = recomp.setjmp_targets(m)
        self.lifter = Lifter(m.image, self.entries, self.base, self.forward, jumps, landing_pads(m), exact, callers,
                             recomp.hookables(self.base, jumps), recomp.code_patches(m, self.name))
        del self.tails


def get_units(modules, progress):
    exports = {}
    queue = deque()
    hook_addresses = set()
    for module in modules:
        for symbol, addr, _, _, _ in module.module.exports:
            exports.setdefault(symbol, module.base + addr)
        queue.extend(module.base + a for a in startup_functions(module.module, module.name)[1])
        hook_addresses.update(module.base + a for a in module.lifter.hookable)
    queue.extend(exports[symbol] for symbol in SDK_CALLBACKS if symbol in exports)
    seen, dyn_imports = set(), set()
    bodies, decls, instructions = [], set(), 0
    while queue or bodies:
        if queue:
            addr = queue.popleft()
            if addr in seen:
                continue
            mod = next((m for m in modules if addr - m.base in m.module.text), None)
            if mod is None or addr - mod.base not in mod.sizes:
                raise ValueError(f"Unknown startup function at {addr:#x}")
            seen.add(addr)
            off = addr - mod.base
            symbol = mod.stubs.get(off)
            if symbol is not None:
                if symbol in exports:
                    queue.append(exports[symbol])
                else:
                    dyn_imports.add(symbol)
            body, unsupported, calls = mod.lifter.lift_function(off, mod.sizes[off])
            if unsupported:
                raise ValueError(f"Unsupported startup instructions in {mod.name} at {off:#x}: {unsupported}")
            callees = {mod.base + c for c in calls}
            callbacks = {mod.base + a for a in code_addresses(mod.module, off, off + mod.sizes[off])
                         if a in mod.sizes}
            queue.extend(sorted((callees | callbacks) - seen))
            bodies.append(body)
            decls.add(addr)
            decls.update(callees)
            instructions += mod.sizes[off] // 4
        if instructions >= 4000 or (not queue and bodies):
            cpp = any("__try" in s for s in bodies)
            declarations = [f"GuestFn f_{a:x};" for a in sorted(decls)]
            declarations.extend(f"extern RtHook rt_hook_{a:x};" for a in sorted(hook_addresses & decls))
            source = '\n'.join(['#include "recomp.h"', '#include "hookable.h"',
                                'extern "C" {' if cpp else '', *declarations, *bodies, '}' if cpp else '', ''])
            yield source, cpp
            progress(f"Compiled {len(seen)} startup functions")
            bodies, decls, instructions = [], set(), 0
    return seen, sorted(dyn_imports)


def build_program(archive, folder, compiler, abi, progress):
    folder = os.path.join(folder, "program")
    os.makedirs(folder, exist_ok=True)
    raw, fingerprints = {}, {}
    for name in BASES:
        progress("Reading " + name + " from your update")
        raw[name] = archive.read_module(name)
        fingerprints[name] = compiler.sha256(raw[name]).hex()
    identity = compiler.sha256(json.dumps(fingerprints, sort_keys=True).encode()).hex()
    saved = cached_unit(folder, "program", identity, compiler, abi)
    if saved:
        progress("Verified the existing startup build")
        return saved[1]
    modules = []
    for name in BASES:
        progress("Finding functions in " + name)
        modules.append(GameModule(name, raw.pop(name), compiler.sha256))
    imports = recomp.hook_imports({m.name:m.module for m in modules}, {m.name:(m.stubs, m.tails) for m in modules})
    for mod in modules:
        mod.prepare(imports)
    units = []
    generated = get_units(modules, progress)
    while True:
        try:
            source, cpp = next(generated)
        except StopIteration as done:
            functions_built, imports = done.value
            break
        unit = f"unit-{len(units):04d}"
        units.append(compile_cached(folder, unit, source, cpp, compiler, abi))
    progress("Linking the game and SDK startup calls")
    combined = compiler.link_objects(units)
    defined, missing = object_symbols(combined)
    if any(s.startswith("f_") for s in missing) or any(f"f_{a:x}" not in defined for a in functions_built):
        raise ValueError("The linked startup program has an unresolved guest function")
    receipt = {"abi":abi, "input":identity, "modules":fingerprints, "routines":len(functions_built),
               "runtime_symbols":sorted(missing), "guest_imports":imports, "object":compiler.sha256(combined).hex()}
    write_atomic(os.path.join(folder, "program.o"), combined)
    write_atomic(os.path.join(folder, "program.json"), json.dumps(receipt, indent=2).encode())
    return receipt
