"""Build the entire linked game locally. No development build path is a fallback."""
import json
import os
import struct

from launch_io import file_digest, reader, report
from build_storage import clear_interrupted_outputs, reclaim_parts, save_image
from startup_build import write_atomic
from stock_roster import STOCK_MODULES, link_inputs

ROOT = "/data/opensmash/console/13.0.5"
MODULES = ("main", "subsdk0", "sdk")
OUTPUTS = ("game.so", "main.reloc.bin", "subsdk0.reloc.bin", "sdk.reloc.bin")


def linked_player(data):
    """Validate the game interface and shared object before publishing it."""
    if (len(data) < 64 or data[:7] != b"\x7fELF\x02\x01\x01" or
            struct.unpack_from("<HH", data, 16) != (3, 62)):
        return False
    ph = struct.unpack_from("<Q", data, 32)[0]
    stride, count = struct.unpack_from("<HH", data, 54)
    if stride != 56 or not 1 <= count <= 64 or ph + stride * count > len(data):
        return False
    executable, dynamic = False, False
    for i in range(count):
        kind, flags, offset, addr, _, size, span, align = struct.unpack_from("<II6Q", data, ph + i*stride)
        if offset + size > len(data):
            return False
        if kind == 1:
            if (size > span or flags & 3 == 3 or align < 16384 or
                    (addr - offset) % 16384 or addr + span > 2**31):
                return False
            executable |= bool(flags & 1 and size)
        dynamic |= kind == 2 and size > 0
    return bool(executable and dynamic and b"rt_game_tables\0" in data and b"ssu_eh_start\0" in data)


def cached_player(player, identity):
    try:
        with reader(os.path.join(player, "ssu-build.json")) as inp:
            record = json.loads(inp.read(16384))
        from cache_compat import stock_player_identity
        return (stock_player_identity(record["identity"], identity) and record["roster"] == len(STOCK_MODULES) and
                all(file_digest(os.path.join(player, name)) == record["files"][name] for name in OUTPUTS))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def build(archive, root, selected, keys, native, folder=ROOT):
    from build_identity import COMPILER_ABI, FIGHTER_ABI, CONSOLE_ABI
    from boot_layout import BASES, BUILD_IDS
    from fighter_build import build_stock, selected_modules
    from full_program import build_full_program
    from nso import Module
    import recomp

    player = os.path.join(folder, "player")
    os.makedirs(player, exist_ok=True)
    clear_interrupted_outputs(player, (*OUTPUTS, "ssu-build.json"))
    bridge = os.path.join(root, "ssu-interface.o")
    native.progress("Checking your local game build")
    hashes = {name: native.sha256(archive.read_module(name)).hex() for name in MODULES}
    identity = {"compiler": COMPILER_ABI, "fighter": FIGHTER_ABI, "console": CONSOLE_ABI,
                "program": hashes, "interface": file_digest(bridge)}
    if cached_player(player, identity):
        reclaim_parts(folder, CONSOLE_ABI)
        report("SSU console build and local player images verified")
        return True
    # Keep an interrupted compile resumable. The receipt is the final commit.
    images = {}
    for name in MODULES:
        native.progress("Preparing the " + name + " image")
        raw = archive.read_module(name)
        module = Module(name, raw=raw, digest=native.sha256)
        if not module.verified or module.build_id != BUILD_IDS[name] or native.sha256(raw).hex() != hashes[name]:
            raise ValueError("13.0.5 module changed during preparation: " + name)
        image, _ = recomp.relocated_image(module, BASES[name])
        output = name + ".reloc.bin"
        images[output] = native.sha256(image).hex()
        save_image(os.path.join(player, output), image, images[output])
        del image, module, raw
    native.progress("Compiling the full game and SDK")
    program = build_full_program(archive, folder, native, CONSOLE_ABI, native.progress)
    if set(program) != set(MODULES):
        raise ValueError("Incomplete full-game module set")
    reclaim_parts(folder, CONSOLE_ABI)
    native.progress("Compiling all fighter modules")
    count = build_stock(selected_modules(root), selected, keys, archive, folder, native, FIGHTER_ABI)
    if count != len(STOCK_MODULES):
        raise ValueError("Incomplete roster for the console player")
    native.progress("Checking all fighter modules before linking")
    paths = [bridge, *(program[name] for name in MODULES), *link_inputs(folder, FIGHTER_ABI)]
    objects = []
    for path in paths:
        with reader(path) as src:
            obj = src.read()
        if len(obj) < 64 or obj[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<HH", obj, 16) != (1, 62):
            raise ValueError("Expected a verified PS5 object for " + os.path.basename(path))
        objects.append(obj)
    native.progress("Linking the game with the full roster")
    report("Console linker received all three game modules and %d stock modules" % count)
    linked = native.link_player(objects)
    del objects, obj
    if not linked_player(linked):
        raise ValueError("Player link failed its game interface check")
    native.progress("Saving the local game build")
    images["game.so"] = native.sha256(linked).hex()
    save_image(os.path.join(player, "game.so"), linked, images["game.so"], stock=folder)
    del linked
    for name in OUTPUTS:
        if file_digest(os.path.join(player, name)) != images[name]:
            raise OSError("Local build failed verification for " + name)
    record = {"identity": identity, "files": images, "roster": count}
    write_atomic(os.path.join(player, "ssu-build.json"), json.dumps(record, sort_keys=True).encode())
    report("Console player linked and verified. Roster count %d." % count)
    return True
