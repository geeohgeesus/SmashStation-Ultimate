"""Offline PS5 compiler for pinned OpenSmash dependencies and selected guest plugins.

The caller provides the already checked standard releases, including OpenSmash's
13.0.5 conversion of CSK 6.0.1. Never accept an executable by filename alone.
Use a separate output directory so a failed experiment cannot replace a player.
"""
import json
import os
import re
import struct

import lift
import plugin_eh
import recomp
from boot_layout import NRO_BASE, NRO_LIMIT, NRO_SLOT
from eh import landing_pads
from fighter_build import build_fighter, source_groups
from full_program import unit_text
from funcs import functions, plugin_like
from launch_io import reader, file_digest, report
from mod_compat import MAX_GUEST_IMAGE
from nso import Module
from startup_build import compile_cached, object_symbols, write_atomic
from stock_roster import STOCK_MODULES

# The order is part of the link identity. A dependency never moves a stock slot.
RELEASES = {
    "nro_hook": ("libnro_hook.nro", "ca7aec03aee49fea539dcb92569fea5bc5389f77377ba2a30e4d0b7ebd0255e6"),
    "one_slot_eff": ("libone_slot_eff.nro", "ee27ab9735b06b372ae4e6f8cd208bceb42ee488b02bdf3ff1b62b72fa9a0327"),
    "smashline": ("libsmashline_plugin.nro", "2ebbdba8eb7e10167a49e89c4a5a3b9a238a0b2db04c466e0e56927aca4c9068"),
    "the_csk_collection": ("libthe_csk_collection.nro", "7971c22ace50944e995f03487811005499d5f14ea69a170fcdf0dea6f78c4ec1"),
}


SMASHLINE_200 = "d57a437000d13a85192b79941880b4e3b671d0e4a0291951d426f0f6773e6b92"


def legacy_smashline(folder):
    # A pre-update library must remain playable offline. A new download always
    # uses RELEASES. Never silently treat an unknown file as the older build.
    if "smashline" not in RELEASES:
        return False
    try:
        return file_digest(os.path.join(folder, RELEASES["smashline"][0])) == SMASHLINE_200
    except FileNotFoundError:
        return False


def dependency_hashes(legacy=False):
    return {name: SMASHLINE_200 if legacy and name == "smashline" else digest
            for name, (_, digest) in RELEASES.items()}


def _verified_modules(folder, native, plugins=(), *, legacy=False):
    from mod_compat import check_guest, guest_digest, MAX_GUEST_MODS
    if len(plugins) > MAX_GUEST_MODS:
        raise ValueError("Too many guest plugins for one player")
    for name, digest in dependency_hashes(legacy).items():
        filename = RELEASES[name][0]
        with reader(os.path.join(folder, filename)) as stream:
            raw = stream.read(NRO_SLOT + 1)
        if len(raw) > NRO_SLOT or raw[16:20] != b"NRO0" or native.sha256(raw).hex() != digest:
            raise ValueError("Unsupported standard plugin version: " + name)
        yield name, raw
        del raw
    seen = set()
    for name, path in plugins:
        digest = guest_digest(name)
        if digest in seen or name in RELEASES or name in STOCK_MODULES:
            raise ValueError("Unknown or duplicate Skyline plugin")
        seen.add(digest)
        with reader(path) as stream:
            raw = stream.read(MAX_GUEST_IMAGE + 1)
        if len(raw) > MAX_GUEST_IMAGE or raw[16:20] != b"NRO0" or native.sha256(raw).hex() != digest:
            raise ValueError("Mod plugin changed: " + name)
        if name.startswith("gb_"):
            check_guest(raw)
        yield name, raw
        del raw


def verified_sources(folder, native, plugins=()):
    return dict(_verified_modules(folder, native, plugins, legacy=legacy_smashline(folder)))


def _next_base(base, size):
    """OpenSmash modcache.place for the console's contiguous, ordered registry."""
    if (base < NRO_BASE or base % NRO_SLOT or not 0 < size <= MAX_GUEST_IMAGE or
            base + size > NRO_LIMIT):
        raise ValueError("Insufficient guest address space for the plugin image")
    return (base + size + NRO_SLOT - 1) // NRO_SLOT * NRO_SLOT


class _PluginLifter(lift.Lifter):
    """Extra plugin instructions belong to the Skyline cache, independent of the base game."""

    def simd_three_diff(self, w):
        # PMULL / PMULL2 on one 64-bit lane. Neither input may be overwritten
        # until both halves of the widened result have been computed.
        if (w >> 29) & 1 or (w >> 22) & 3 != 3 or (w >> 12) & 15 != 14:
            return super().simd_three_diff(w)
        lane, rd, rn, rm = (w >> 30) & 1, w & 31, (w >> 5) & 31, (w >> 16) & 31
        return (f"{{ u64 a_ = c->v[{rn}].d[{lane}], b_ = c->v[{rm}].d[{lane}]; "
                "V128 r_ = {0}; r_.d[0] = (b_ & 1) ? a_ : 0; "
                "for (int i_ = 1; i_ < 64; ++i_) if ((b_ >> i_) & 1) { "
                "r_.d[0] ^= a_ << i_; r_.d[1] ^= a_ >> (64 - i_); } "
                f"c->v[{rd}] = r_; }}")

    def simd_three_same(self, w, scalar):
        # UQSUB. Only the unsigned form clamps a negative result to zero.
        q, unsigned, size, opcode = (w >> 30) & 1, (w >> 29) & 1, (w >> 22) & 3, (w >> 11) & 31
        if opcode != 5 or not unsigned or (size == 3 and not (scalar or q)):
            return super().simd_three_same(w, scalar)
        rd, rn, rm = w & 31, (w >> 5) & 31, (w >> 16) & 31
        field = ("b", "h", "s", "d")[size]
        lanes = 1 if scalar else (8 << q) >> size
        # Copy inputs before writing an aliased destination. Preserve the cumulative
        # saturation flag and all other FPSR bits, including the saved NZCV flags.
        return (f"{{ V128 a_ = c->v[{rn}], b_ = c->v[{rm}], r_ = {{0}}; "
                f"for (int i_ = 0; i_ < {lanes}; i_++) {{ "
                f"if (a_.{field}[i_] < b_.{field}[i_]) c->fpsr |= 1u << 27; "
                f"else r_.{field}[i_] = a_.{field}[i_] - b_.{field}[i_]; "
                f"}} c->v[{rd}] = r_; }}")


def _prepare(name, raw, base):
    # Supply the original verified bytes throughout. Desktop recomp reopens
    # .nro paths to synthesize unwind tables. Here those tables stay in RAM.
    mod = Module(name, raw=raw)
    found, ranges = functions(mod)
    if not ranges or not plugin_like(mod, found, recomp.sizes_of(mod)):
        raise ValueError("Unexpected Skyline module layout: " + name)
    offsets = dict(ranges)
    forward = recomp.unwind_jumpto(mod, found)
    forward.update(recomp.resolve_wraps(mod, base, offsets, name))
    callees, callers = recomp.resolve_hooks(mod, base, offsets, name, set(found), None, recomp.native_only(forward))
    jumps = recomp.setjmp_targets(mod)
    pads = landing_pads(mod)
    for address, sites in recomp.adr_landing_pads(mod, ranges).items():
        pads.setdefault(address, []).extend(sites)
    translator = _PluginLifter(mod.image, set(found), base, forward, jumps, pads, callees, callers,
                               recomp.hookables(base, jumps), recomp.code_patches(mod, name))
    translator.xfer = True
    # The desktop compiler runs each plugin in its own process. In the embedded
    # interpreter this pass runs after the stock translation workers drain.
    saved = lift.REGCACHE, lift.DYNAMIC_JUMPS
    units, calls = [], set()
    try:
        lift.REGCACHE, lift.DYNAMIC_JUMPS = False, True
        for group in source_groups(ranges, budget=8000):
            source, cpp, external, bad = unit_text(translator, group)
            if bad:
                raise ValueError("Incomplete Skyline translation: " + name)
            calls.update(external)
            units.append((source, cpp, len(group), len(ranges)))
    finally:
        lift.REGCACHE, lift.DYNAMIC_JUMPS = saved
    if calls.difference(offsets):
        raise ValueError("Missing Skyline code targets: " + name)
    image, _ = recomp.relocated_image(mod, base)
    at, data, hdr = plugin_eh.tables(mod, ranges)
    offset, patch = plugin_eh.mod0_patch(mod, at, hdr)
    if at + len(data) > MAX_GUEST_IMAGE or offset + len(patch) > len(image):
        raise ValueError("Skyline image exceeds its slot: " + name)
    image = image.ljust(at, b"\0") + data
    image[offset:offset + len(patch)] = patch
    mod.mem_end = len(image)
    table, imports, relocs = recomp.module_table(mod, name, base, ranges, ())
    wrappers = {f"f_{base + a:x}_orig" for a, item in forward.items() if isinstance(item, tuple)}
    wrappers.update(f"f_{base + a:x}_body" for a in translator.hookable)
    return image, (units, (table, imports, relocs, tuple(offsets), wrappers, {}, mod.build_id, len(mod.exports)))


def registry_source(plugins=RELEASES):
    from mod_compat import guest_digest
    for name in plugins:
        if name not in RELEASES:
            guest_digest(name)
    names = (*STOCK_MODULES, *plugins)
    lines = ['#include "module.h"']
    lines.extend("extern const RtModule rt_module_" + name + ";" for name in names)
    lines.append("const RtModule *const rt_nro_modules[] = {" +
                 ", ".join("&rt_module_" + name for name in names) + "};")
    lines.append("const u32 rt_nro_count = sizeof(rt_nro_modules) / sizeof(rt_nro_modules[0]);")
    return "\n".join(lines) + "\n"


def _moveset_copy(name, raw, label, taken):
    """Port tools/skyline.py's template naming to the in-memory build copy.

    Smashline reads the embedded name. A unique linker symbol alone cannot
    distinguish two unrelated movesets still named smashline_test.
    """
    module = Module(name, raw=raw)
    current = module.module_name()
    if not label or (current != "smashline_test" and not current.startswith("smashline_test_")):
        taken.add(current)
        return raw
    start = module.rodata.mem + 4
    size = struct.unpack_from("<I", raw, start)[0]
    if size > module.rodata.size - 8 or len(current.encode("ascii", "ignore")) != size:
        raise ValueError("Invalid moveset name")
    words = re.findall(r"[A-Za-z0-9]+", label)
    slug = (words[-1] if words else "plugin").lower()
    base = (slug if slug[0].isalpha() else "n_" + slug)[:size]
    chosen = base
    for i in range(1, size+1):
        if chosen not in taken:
            break
        chosen = base[:size-i] + "_" * i
    taken.add(chosen)
    data = chosen.encode("ascii")
    return raw[:start] + struct.pack("<I", len(data)) + data.ljust(size, b"\0") + raw[start+4+size:]


def _plugin_size(work, name, raw, base, native, abi, path):
    """Only reuse a verified object and image built together at this slot."""
    from cache_compat import compatible
    try:
        with reader(os.path.join(work, name + ".json")) as stream:
            record = json.loads(stream.read(2 << 20))
        fingerprint = native.sha256(raw).hex()
        # Same identity as build_fighter, including any moveset name edits.
        identity = native.sha256(f"{name} {base:x} {fingerprint} skyline-v1".encode()).hex()
        if (record["input"] == identity and record["base"] == base and
                record["source_sha256"] == fingerprint and compatible(record["abi"], abi) and
                "factory_offsets" in record and "entry_offsets_sha256" in record and
                record["skyline_image"] == file_digest(path) and
                record["object"] == file_digest(os.path.join(work, name + ".o"))):
            return os.stat(path).st_size
    except (KeyError, OSError, ValueError, TypeError, RecursionError):
        pass
    return None


def build_dependencies(folder, output, native, abi, plugins=(), *, owners=None, legacy=False, plugin_info=None):
    from build_storage import save_image
    sources = []
    objects, images = [], {}
    taken = set(STOCK_MODULES) | set(RELEASES)
    os.makedirs(output, exist_ok=True)
    base = NRO_BASE + len(STOCK_MODULES) * NRO_SLOT
    for name, raw in _verified_modules(folder, native, plugins, legacy=legacy):
        sources.append(name)
        title, source = (plugin_info or {}).get(name, (name, "built-in") if name in RELEASES else ("Local plugin", "local"))
        count = f"{len(sources)}/{len(RELEASES) + len(plugins)}"
        report(f"Skyline plugin {count} {source} preparing")
        native.progress(f"Checking plugin {count}: {title}")
        if name not in RELEASES and owners:
            raw = _moveset_copy(name, raw, owners[name], taken)
        work = os.path.join(output, name)
        obj = os.path.join(work, name + ".o")
        path = os.path.join(output, name + ".reloc.bin")
        size = _plugin_size(work, name, raw, base, native, abi, path)
        if size is not None:
            following = _next_base(base, size)
            report(f"Skyline plugin {count} {source} reused")
        else:
            native.progress(f"Compiling plugin {count}: {title}")
            image, prepared = _prepare(name, raw, base)
            following = _next_base(base, len(image))
            result = build_fighter(name, raw, base, "skyline-v1", {}, work, native, abi, prepared=prepared)
            if file_digest(obj) != result["object"]:
                raise ValueError("Skyline object changed: " + name)
            sha = native.sha256(image).hex()
            save_image(path, image, sha)
            if file_digest(path) != sha:
                raise ValueError("Skyline image changed: " + name)
            if result.get("skyline_image") != sha:
                write_atomic(os.path.join(work, name + ".json"),
                             json.dumps(dict(result, skyline_image=sha), indent=2).encode())
            del image, prepared
        objects.append(obj)
        images[name] = path
        report(f"Skyline plugin {count} {source} ready")
        base = following
        del raw
    table = compile_cached(output, "skyline-registry", registry_source(sources), False, native, abi)
    defined, missing = object_symbols(table)
    expected = {"rt_module_" + name for name in (*STOCK_MODULES, *sources)}
    if not {"rt_nro_count", "rt_nro_modules"} <= defined or {s for s in missing if s.startswith("rt_module_")} != expected:
        raise ValueError("Incomplete combined Skyline module table")
    return [os.path.join(output, "skyline-registry.o"), *objects], images
