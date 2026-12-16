"""Prepare the same module images and dispatch tables that the OpenSmash player loads."""
import json
import os
import re

import recomp
from boot_layout import BASES, BUILD_IDS
from launch_io import file_digest, reader
from nso import Module
from startup_build import cached_unit, object_symbols, write_atomic


def prepare_nro(folder, name, build_id, base, image_size, raw):
    """Relocate a game-supplied NRO with the same rules as the boot modules."""
    if len(raw) < 0x80 or len(raw) > image_size or raw[0x10:0x14] != b"NRO0":
        raise ValueError("Invalid game NRO for " + name)
    end = int.from_bytes(raw[0x30:0x34], "little") + int.from_bytes(raw[0x34:0x38], "little")
    if end > len(raw):
        raise ValueError("Truncated NRO data segment for " + name)
    module = Module(name, raw=raw)
    if module.build_id != build_id or module.mem_end != image_size:
        raise ValueError("The game NRO differs from the compiled " + name)
    image, _ = recomp.relocated_image(module, base)
    write_atomic(os.path.join(folder, name + ".reloc.bin"), image)


def load_table(archive, name, addresses, fingerprint, folder, compiler, abi, progress):
    base = BASES[name]
    fingerprint_bytes = bytes.fromhex(fingerprint)
    # A table depends on which guest entries were compiled, even for the same executable.
    identity = compiler.sha256(fingerprint_bytes + b"".join(a.to_bytes(8, "little") for a in addresses)).hex()
    path = os.path.join(folder, name + ".reloc.bin")
    saved = cached_unit(folder, name, identity, compiler, abi)
    if saved:
        try:
            if saved[1]["image"] == file_digest(path):
                progress("Verified " + name + " player files")
                return saved
        except (OSError, KeyError):
            pass
    progress("Preparing " + name + " for the player")
    raw = archive.read_module(name)
    if compiler.sha256(raw).hex() != fingerprint:
        raise ValueError("The update changed while preparing " + name)
    module = Module(name, raw=raw, digest=compiler.sha256)
    if not module.verified or module.build_id != BUILD_IDS[name]:
        raise ValueError("The player received an invalid " + name + " executable")
    del raw
    if not addresses or any(a - base not in module.text for a in addresses):
        raise ValueError("A compiled entry is outside the " + name + " code segment")
    image, _ = recomp.relocated_image(module, base)
    image_hash = compiler.sha256(image).hex()
    write_atomic(path, image)
    del image
    if file_digest(path) != image_hash:
        raise OSError("Incomplete player image for " + name)
    entries = [(a - base, 0) for a in addresses]
    source, imports, relocations = recomp.module_table(module, name, base, entries, ())
    table = compiler.compile_unit(source, False)
    defined, calls = object_symbols(table)
    expected = {f"f_{a:x}" for a in addresses}
    if "rt_module_" + name not in defined or not expected <= calls:
        raise ValueError("The player table dropped a compiled entry in " + name)
    receipt = {"abi": abi, "input": identity, "object": compiler.sha256(table).hex(), "image": image_hash,
               "bytes": module.mem_end, "entries": len(entries), "imports": imports, "relocations": relocations}
    write_atomic(os.path.join(folder, name + ".o"), table)
    write_atomic(os.path.join(folder, name + ".json"), json.dumps(receipt).encode())
    return table, receipt


def prepare_player(archive, build_dir, program, library_path, compiler, abi, progress):
    folder = os.path.join(build_dir, "player")
    os.makedirs(folder, exist_ok=True)
    with reader(os.path.join(build_dir, "program", "program.o")) as stream:
        code = stream.read()
    if compiler.sha256(code).hex() != program["object"]:
        raise ValueError("The compiled startup changed before linking the player")
    defined, before = object_symbols(code)
    addresses = sorted(int(s[2:], 16) for s in defined if re.fullmatch(r"f_[0-9a-f]+", s))
    if len(addresses) != program["routines"]:
        raise ValueError("The compiled startup contains an unexpected number of entries")
    names = sorted(BASES, key=BASES.get)
    tables, records = [], {}
    for i, name in enumerate(names):
        end = BASES[names[i + 1]] if i + 1 < len(names) else 1 << 64
        selected = [a for a in addresses if BASES[name] <= a < end]
        table, record = load_table(archive, name, selected, program["modules"][name], folder, compiler, abi, progress)
        tables.append(table)
        records[name] = record
    if sum(r["entries"] for r in records.values()) != len(addresses):
        raise ValueError("The player tables did not cover every compiled function")
    with reader(library_path) as stream:
        library = stream.read()
    pieces = [program["object"], compiler.sha256(library).hex(), *(r["object"] for r in records.values())]
    identity = compiler.sha256("".join(pieces).encode("ascii")).hex()
    saved = cached_unit(folder, "startup-player", identity, compiler, abi)
    if saved and saved[1].get("media"):
        return saved[1]
    progress("Linking startup to the OpenSmash player")
    combined = compiler.link_objects([code, *tables, library])
    linked, unresolved = object_symbols(combined)
    needed = {s for s in before if s.startswith(("hle_", "rt_"))}
    if not needed <= linked or not {"rt_module_" + n for n in names} <= linked:
        raise ValueError("The startup is missing a native OpenSmash function or module descriptor")
    if not defined <= linked:
        raise ValueError("The player link dropped a compiled startup definition")
    sdk = recomp.hle_names()
    if not {"hle_table", "hle_count"} <= linked or any("hle_" + name not in linked for name in sdk):
        raise ValueError("The PS5 player is missing native SDK functions used by name")
    if not {"pad_get", "pad_open", "pad_poll", "pad_players", "pad_player", "pad_player_vibrate"} <= linked:
        raise ValueError("The PS5 player is missing its native controller backend")
    graphics = {"gpu_submit", "gpu_queue_submit", "gpu_queue_wait", "present_frame",
                "gfx_backend", "vk_backend_start", "ps5_display_surface", "ssbu_glslang_version", "ssbu_hlsl_to_spirv"}
    missing = sorted(graphics - linked)
    if missing:
        raise ValueError("The PS5 player is missing graphics functions: " + ", ".join(missing))
    media = {"vpx_codec_vp9_dx", "vpx_codec_decode", "opus_decode", "opus_multistream_decode"}
    missing = sorted(media - linked)
    if missing:
        raise ValueError("The PS5 player is missing movie or audio decoders: " + ", ".join(missing))
    if any(s.startswith("d3d11_") for s in unresolved):
        raise ValueError("The PS5 player tried to link a desktop graphics backend")
    receipt = {"abi": abi, "input": identity, "object": compiler.sha256(combined).hex(),
               "modules": records, "routines": len(addresses), "bound": len(needed), "sdk_exports": len(sdk),
               "graphics": sorted(graphics), "media": sorted(media), "remaining": sorted(unresolved)}
    write_atomic(os.path.join(folder, "startup-player.o"), combined)
    write_atomic(os.path.join(folder, "startup-player.json"), json.dumps(receipt, indent=2).encode())
    return receipt
