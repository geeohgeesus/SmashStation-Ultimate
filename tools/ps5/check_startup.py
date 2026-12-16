#!/usr/bin/env python3
"""Run the PS5 compiler's SDK entry through the player's verified boot modules."""
import argparse
from bisect import bisect_left
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import struct
import subprocess
import sys

from build_module import RUNTIME, build_controller_platform, compiler
from link_boot import write_hle_table

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(RUNTIME.parent / "tools"))
from boot_layout import BUILD_IDS, SDK_CALLBACKS, SDK_START as START
from lift import Lifter
from nso import Module
from recomp import MODULES, functions, hle_names, import_stub_symbols

# Implementations from the full OpenSmash player linked into the startup check.
STARTUP_NATIVE = {"nninitInitializeSdkModule", "memcpy", "memmove", "memcmp", "memset",
                  "memchr", "strlen", "strcmp", "strncmp", "strchr", "strcpy",
                  "_ZN2nn4time10InitializeEv", "_ZN2nn4time8FinalizeEv", "_ZN2nn4time13IsInitializedEv",
                  "_ZN2nn7account10InitializeEv", "_ZN2nn7account12ListAllUsersEPiPNS0_3UidEi",
                  "_ZN2nn7account12GetUserCountEPi", "_ZN2nn7account13ListOpenUsersEPiPNS0_3UidEi",
                  "_ZN2nn7account16GetUserExistenceEPbRKNS0_3UidE",
                  "_ZN2nn7account22TryOpenPreselectedUserEPNS0_10UserHandleE",
                  "_ZN2nn7account9GetUserIdEPNS0_3UidERKNS0_10UserHandleE",
                  "_ZN2nn7account8OpenUserEPNS0_10UserHandleERKNS0_3UidE",
                  "_ZN2nn7account11GetNicknameEPNS0_8NicknameERKNS0_3UidE",
                  "_ZN2nn7account9CloseUserERKNS0_10UserHandleE", "_ZN2nn2fs22QueryMountRomCacheSizeEPm",
                  "_ZN2nn3hid14InitializeNpadEv", "_ZN2nn3hid21InitializeTouchScreenEv",
                  "_ZN2nn3hid19GetPlayerLedPatternERKj", "_ZN2nn3hid20GetNpadJoyAssignmentERKj",
                  "_ZN2nn3hid15GetNpadStyleSetERKj", "_ZN2nn3hid22GetNpadControllerColorEPNS0_19NpadControllerColorERKj",
                  "_ZN2nn3hid22GetNpadControllerColorEPNS0_19NpadControllerColorES2_RKj",
                  "_ZN2nn3hid24SetSupportedNpadStyleSetENS_4util10BitFlagSetILi32ENS0_12NpadStyleTagEEE",
                  "_ZN2nn3hid22SetSupportedNpadIdTypeEPKjm", "_ZN2nn3hid18SetNpadJoyHoldTypeENS0_15NpadJoyHoldTypeE",
                  "_ZN2nv18InitializeGraphicsEPvm", "NvOsDrvOpen", "NvOsDrvClose",
                  "_Z17NvOsDrvQueryEventijPN2nn2os15SystemEventTypeE",
                  "_ZN2nn2os6detail20DispatchFiberContextEPPNS1_22FiberContextForHorizonES4_", "_ZN2nn4nifm10InitializeEv"}
# Read the player's language through the same settings parser as the full player.
STARTUP_NATIVE.update(re.findall(r"^HLE\((_ZN2nn2oe\w+)\)",
                      (RUNTIME / "hle_env.c").read_text(encoding="utf-8"), re.MULTILINE))
STARTUP_NATIVE.update(re.findall(r"^HLE\((_ZN2nn(?:8settings|5prepo)\w+)\)",
                      (RUNTIME / "hle_offline.c").read_text(encoding="utf-8"), re.MULTILINE))
# These configuration and sensor queries use the PC port's docked-controller behaviour.
STARTUP_NATIVE.update(re.findall(r"^HLE\((_ZN2nn3hid\d+\w*(?:SixAxis|TouchScreen)\w*)\)",
                      (RUNTIME / "hle_hid.c").read_text(encoding="utf-8"), re.MULTILINE))
FS_ALLOCATOR = "_ZN2nn2fs12SetAllocatorEPFPvmEPFvS1_mE"
FS_MOUNT_ROM = "_ZN2nn2fs8MountRomEPKcPvm"
GPU_IOCTLS = {"NvOsDrvIoctl": 1, "NvOsDrvIoctl2": 2, "NvOsDrvIoctl3": 3}
FS_OPEN = "_ZN2nn2fs8OpenFileEPNS0_10FileHandleEPKci"
FS_READ = ("_ZN2nn2fs8ReadFileENS0_10FileHandleElPvm", "_ZN2nn2fs8ReadFileEPmNS0_10FileHandleElPvm")
STARTUP_NATIVE.update((FS_OPEN, *FS_READ, "_ZN2nn2fs9CloseFileENS0_10FileHandleE",
                       "_ZN2nn2fs11GetFileSizeEPlNS0_10FileHandleE", "_ZN2nn2fs12GetEntryTypeEPNS0_18DirectoryEntryTypeEPKc"))


class BootModule:
    def __init__(self, name, path, replacements):
        self.name, self.base = name, MODULES[name]
        self.file = m = Module(path)
        if not m.verified or m.build_id != BUILD_IDS[name]:
            raise ValueError(f"Expected the verified Smash 13.0.5 {name} executable")
        self.sizes = dict(functions(m)[1])
        self.starts = sorted(self.sizes)
        self.stubs = import_stub_symbols(m)
        self.native = {off: sym for sym, off, _, info, _ in m.exports
                       if info & 15 == 2 and sym in replacements}
        self.lifter = Lifter(m.image, self.sizes.keys() | self.stubs.keys(), base=self.base)

    def nearby_functions(self, address):
        offset = address - self.base
        if offset not in self.sizes:
            return ()
        # Constructors register many small callbacks adjacent in the binary.
        # Compile complete functions within this 16 KiB range together. The
        # original game's control flow still chooses which callbacks execute.
        start = offset & ~0x3fff
        end = start + 0x4000
        lo, hi = bisect_left(self.starts, start), bisect_left(self.starts, end)
        return (self.base + n for n in self.starts[lo:hi]
                if n not in self.stubs and n + self.sizes[n] <= end)


def image_for_check(mod, exports, imports):
    """Apply Horizon symbol relocations in the same module order as OpenSmash's loader."""
    m = mod.file
    data = m.image.copy()
    data.extend(bytes(m.mem_end - len(data)))
    for offset, kind, index, addend in m.relocs:
        if kind == 1027:  # R_AARCH64_RELATIVE
            address = mod.base
        elif kind in (257, 1025, 1026):
            name, value, _, info, section = m.symbols[index]
            if name in exports:
                address = exports[name]
            elif section:
                address = mod.base + value
            elif info >> 4 == 2:
                address = 0
            else:
                address = imports.setdefault(name, 0xFFFF000000000000 + len(imports))
        else:
            raise ValueError(f"Unknown relocation {kind} in {mod.name}")
        struct.pack_into("<Q", data, offset, (address + addend) & ((1 << 64) - 1))
    return data


def guest_functions(mods, entry, exports, addresses):
    declarations = set(addresses)
    bodies = []
    for mod in mods:
        base = mod.base
        for addr in sorted(addresses):
            off = addr - base
            if off not in mod.sizes:
                continue
            name = mod.native.get(off)
            if name:
                if name == FS_ALLOCATOR:
                    action = "boot_open_game_files(c)"
                elif name == FS_MOUNT_ROM:
                    action = "boot_mount_game_rom(c)"
                elif name in GPU_IOCTLS:
                    action = f"boot_gpu_ioctl(c, {GPU_IOCTLS[name]})"
                elif name in STARTUP_NATIVE:
                    log = ('boot_report("Entering OpenSmash SDK initialization"); '
                           if name == "nninitInitializeSdkModule" else "")
                    if name == "NvOsDrvOpen":
                        log = 'boot_report("Game opening graphics device %.32s", (const char *)boot_address(c->x[0])); '
                    if name == FS_OPEN:
                        log = 'boot_report("Game opening file %.72s", (const char *)boot_address(c->x[1])); '
                    action = f"{log}hle_{name}(c)"
                    if name == "_ZN2nv18InitializeGraphicsEPvm":
                        action += '; boot_report("Game initialized the OpenSmash graphics driver")'
                    elif name == FS_OPEN:
                        action += '; boot_report("Game file open returned %#x", (unsigned)c->x[0])'
                    elif name in FS_READ:
                        action += '; boot_note_file_read((unsigned)c->x[0])'
                else:
                    action = f'boot_native(c, {json.dumps(name)})'
                bodies.append(f"void f_{addr:x}(Cpu *c) {{ {action}; }}")
                continue
            body, _, callees = mod.lifter.lift_function(off, mod.sizes[off])
            declarations.update(base + callee for callee in callees)
            if addr == entry:  # Supplied by the actual PS5-produced object.
                continue
            if addr in (exports.get("nninitStartup"), exports.get("nnMain")):
                label = "nninitStartup" if addr == exports.get("nninitStartup") else "nnMain"
                signature = f"void f_{addr:x}(Cpu *c)"
                if signature not in body:
                    raise ValueError(f"Could not instrument {label}")
                body = body.replace(signature, f"static void boot_body_{addr:x}(Cpu *c)", 1)
                body += (f'\nvoid f_{addr:x}(Cpu *c) {{ boot_report("Entered main module: {label}"); '
                         f'boot_body_{addr:x}(c); boot_report("Returned from main module: {label}"); }}')
            bodies.append(body)
    return declarations, bodies


def startup_call_targets(mods, entry, exports, stubs, known, chosen, target):
    # A newly reached SDK routine often calls a second helper before returning.
    # Compile those direct dependencies together, resolving inter-module stubs
    # through the same export table used when dispatching the real game.
    frontier = {target}
    result = {target}
    for _ in range(2):
        refs, _ = guest_functions(mods, entry, exports, frontier)
        targets = {exports.get(stubs[a]) if a in stubs else a for a in refs}
        frontier = (targets & known) - chosen - result
        if not frontier:
            break
        result.update(frontier)
    return result


def guest_unit(declarations, definitions):
    return "\n".join([
        '#include "boot_memory.h"', '#include "recomp.h"', "#include <string.h>",
        "_Noreturn void boot_missing(u64);", "_Noreturn void boot_import(const char *);",
        "_Noreturn void boot_reached(const char *, ...);", "void boot_report(const char *, ...);",
        "void boot_open_game_files(Cpu *);", "void boot_mount_game_rom(Cpu *);", "void boot_note_file_read(unsigned);",
        "void boot_gpu_ioctl(Cpu *, unsigned);",
        "void rt_call(Cpu *, u64);", "void boot_native(Cpu *, const char *);",
        *(f"GuestFn hle_{name};" for name in sorted(STARTUP_NATIVE)),
        *(f"GuestFn f_{addr:x};" for addr in sorted(declarations)), *definitions, "",
    ])


def guest_dispatch(mods, entry, exports, stubs, chosen, declarations, imports, digest, entry_digest):
    bodies, segments = [], []
    image_size = 0
    for mod in mods:
        m = mod.file
        segments.append(f"    {{0x{mod.base:x}ull, {m.mem_end}, {m.rodata.mem}, {m.data.mem}, {image_size}}},")
        image_size += m.mem_end
    for addr in sorted(declarations - chosen):
        name = stubs.get(addr)
        dest = exports.get(name)
        if dest in chosen:
            action = f"f_{dest:x}(c)"
        elif name and dest is None:
            action = f"boot_import({json.dumps(name)})"
        else:
            action = f"boot_missing(0x{(addr if dest is None else dest):x}ull)"
        bodies.append(f"void f_{addr:x}(Cpu *c) {{ {action}; }}")
    cases = [f"    case 0x{addr:x}ull: return f_{addr:x};" for addr in sorted(declarations)]
    cases.extend(f"    case 0x{addr:x}ull: boot_import({json.dumps(name)});" for name, addr in imports.items())
    initializers = []
    if len(mods) == len(BUILD_IDS):
        for mod in reversed(mods):
            address = mod.base + mod.file.dyn[12]  # DT_INIT in the verified boot module.
            initializers += [f'    boot_report("Starting static constructors for {mod.name}");',
                             f"    rt_call(c, 0x{address:x}ull);",
                             f'    boot_report("Finished static constructors for {mod.name}");']
    else:
        initializers.append('    boot_reached("Guest requested initialization of all three boot modules");')
    return guest_unit(declarations, [*bodies,
        f"void boot_start(Cpu *c) {{ f_{entry:x}(c); }}",
        "void boot_initialize_modules(Cpu *c) {", *initializers, "}",
        "GuestFn *boot_resolve(u64 a) { switch (a) {", *cases, "    default: return 0;\n} }",
        "u64 rt_symbol(const char *name) {",
        *(f'    if (!strcmp(name, {json.dumps(name)})) return 0x{exports[name]:x}ull;'
          for name in SDK_CALLBACKS if name in exports), "    return 0;\n}",
        f"const size_t boot_image_size = {image_size};", f"const size_t boot_segment_count = {len(mods)};",
        "const BootSegment boot_segments[] = {", *segments, "};",
        "const u8 boot_image_digest[32] = {" + ",".join(str(b) for b in digest) + "};",
        "const u8 boot_entry_digest[32] = {" + ",".join(str(b) for b in entry_digest) + "};",
    ])


def compile_startup_services(cc, linker, work, platform):
    # Link the real platform calls used by both the RomFS mount and guest
    # threads. The rest of the desktop shim has no place in the boot check.
    posix = work / f"{platform}-posix.o"
    file_api = work / f"{platform}-startup-posix.o"
    subprocess.run([*cc, "-std=gnu11", "-O1", "-DOPENSMASH_PS5_STARTUP", "-fdeclspec", "-fno-jump-tables", "-ffunction-sections", "-fdata-sections",
                    "-I", RUNTIME / "linux/include", "-I", RUNTIME / "macos/include",
                    "-c", RUNTIME / "linux/win32.c", "-o", posix], check=True)
    api = ("CreateDirectoryA", "GetLastError", "SetLastError", "CreateFiberEx", "ConvertThreadToFiberEx",
           "DeleteFiber", "SwitchToFiber", "GetFiberData", "IsThreadAFiber", "boot_detach_host_fiber",
           "CreateFileA", "ReadFile", "WriteFile", "CloseHandle", "GetFileSizeEx", "GetFileAttributesA",
           "GetFileAttributesExA", "DeleteFileA", "RemoveDirectoryA", "FindClose", "FindFirstFileA",
           "FindNextFileA", "MoveFileExA", "Sleep", "InitOnceBeginInitialize", "InitOnceComplete",
           "rand_s", "rt_unix_path", "rt_win32_error")
    subprocess.run([linker, "-r", "--gc-sections", *(flag for name in api for flag in ("-u", name)),
                    posix, "-o", file_api], check=True)
    parts = [file_api]
    if platform == "ps5":
        parts.append(build_controller_platform(cc, linker, work))
    table = work / f"{platform}-native-table.c"
    write_hle_table(table, STARTUP_NATIVE)
    for source in (table, HERE / "launcher/boot_native.c", HERE / "launcher/boot_thread.c", HERE / "launcher/boot_ipc.c", HERE / "launcher/boot_fs.c", RUNTIME / "ps5/conditions.c",
                   RUNTIME / "hle_init.c", RUNTIME / "hle_libc.c", RUNTIME / "hle_env.c",
                   RUNTIME / "hle_settings.c", RUNTIME / "hle_config.c", RUNTIME / "hle_fiber.c", RUNTIME / "gpu_display.c",
                   RUNTIME / "hle_skyline.c", RUNTIME / "hle_net.c", RUNTIME / "hle_hid.c",
                   RUNTIME / "hle_offline.c", HERE / "launcher/boot_gpu.c", RUNTIME / "gpu.c"):
        obj = work / f"{platform}-{source.stem}-full.o"
        memory = (["-include", HERE / "launcher/boot_memory.h"]
                  if source.name in ("hle_libc.c", "hle_env.c", "hle_fiber.c", "hle_net.c", "hle_hid.c", "hle_offline.c", "boot_gpu.c", "boot_fs.c", "gpu.c") else [])
        if platform == "ps5" and source.name == "boot_native.c":
            memory += ["-I", Path(cc[cc.index("-isysroot") + 1]).parent / "src/host/ps5"]
        subprocess.run([*cc, "-std=gnu11", "-O1", "-DOPENSMASH_PS5_STARTUP", "-fdeclspec", "-ffunction-sections", "-fdata-sections",
                        "-fno-jump-tables", "-I", RUNTIME / "macos/include", "-I", RUNTIME / "linux/include",
                        "-I", RUNTIME, *memory, "-c", source, "-o", obj], check=True)
        parts.append(obj)
    part = work / f"{platform}-startup-services.o"
    mount = ["-u", "ps5_mount_romfs", "-u", "ps5_unmount_romfs", "-u", "boot_open_gamepads"] if platform == "ps5" else []
    subprocess.run([linker, "-r", "--gc-sections", *mount, "-u", "boot_thread_begin", "-u", "boot_thread_query",
                    "-u", "boot_thread_lifecycle", "-u", "boot_thread_sleep",
                    "-u", "boot_thread_end", "-u", "boot_ipc_connect", "-u", "boot_ipc_request",
                    "-u", "boot_region", "-u", "boot_forget_region", "-u", "kernel_add_region", "-u", "boot_open_game_files",
                    "-u", "boot_mount_game_rom", "-u", "boot_note_file_read", "-u", "boot_gpu_ioctl",
                    "-u", "boot_release_game_mounts", "-u", "boot_release_game_devices", "-u", "boot_release_fibers",
                    "-u", "boot_close_handle", "-u", "boot_signal", "-u", "boot_native",
                    *parts, "-o", part], check=True)
    return part


def console_functions(program, module_paths, known, nm):
    """Reuse the regular PS5 compiler's function list for this exact set of modules."""
    record = json.loads(program.with_suffix(".json").read_text())
    with program.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if record["object"] != digest:
        raise ValueError("The console startup object does not match its build receipt")
    for name, path in module_paths:
        if path is None:
            raise ValueError("The console startup object requires all three boot modules")
        with path.open("rb") as stream:
            if record["modules"].get(name) != hashlib.file_digest(stream, "sha256").hexdigest():
                raise ValueError(f"The console startup object was compiled from a different {name} module")
    symbols = subprocess.check_output([nm, "--defined-only", "--extern-only", program], text=True)
    addresses = {int(a, 16) for a in re.findall(r"^\S+\s+\w\s+f_([0-9a-f]+)$", symbols, re.MULTILINE)}
    if not addresses or len(addresses) != record["routines"] or not addresses <= known:
        raise ValueError("The console startup object contains unexpected guest entries")
    return addresses


def build(module_paths, entry_object, kit, python_source, work, content=None, program=None):
    work.mkdir(parents=True, exist_ok=True)
    replacements = hle_names()
    mods = [BootModule(name, path, replacements) for name, path in module_paths if path is not None]
    exports, stubs, known = {}, {}, set()
    for mod in mods:
        for name, off, _, _, _ in mod.file.exports:
            exports.setdefault(name, mod.base + off)
        stubs.update((mod.base + off, name) for off, name in mod.stubs.items())
        known.update(mod.base + off for off in mod.sizes)
    entry = exports[START]
    symbols = subprocess.check_output(["nm", "-g", "--defined-only", entry_object], text=True).splitlines()
    if [line.split()[-1] for line in symbols] != [f"f_{entry:x}"]:
        raise ValueError("Expected the entry object produced by the OpenSmash console compiler")
    imports, initializers, image_hash = {}, {}, hashlib.sha256()
    image = work / "startup-check.img"
    with image.with_suffix(".partial").open("wb") as stream:
        for mod in mods:
            data = image_for_check(mod, exports, imports)
            # When the real loader enters this module's constructors, their
            # relocated DT_INIT_ARRAY already identifies the upcoming targets.
            offset, size = mod.file.dyn.get(25, 0), mod.file.dyn.get(27, 0)
            if size % 8 or offset + size > len(data):
                raise ValueError(f"Invalid constructor table in {mod.name}")
            initializers[mod.name] = set(struct.unpack_from(f"<{size // 8}Q", data, offset)) & known
            stream.write(data)
            image_hash.update(data)
            del data
    image.with_suffix(".partial").replace(image)
    entry_digest = hashlib.sha256(entry_object.read_bytes()).digest()
    cc = [*compiler(kit), "-std=gnu11", "-O1", "-I", HERE / "launcher", "-Wno-unreachable-code-generic-assoc", "-Wno-parentheses-equality"]
    harness = HERE / "launcher/boot_check.c"
    host = work / "host.c"
    host.write_text('#include <stdio.h>\nextern const char *rt_data_dir;\nconst char *opensmash_check_startup(const char *);\n'
                    'int main(int argc, char **argv) { if (argc != 3) return 2; setvbuf(stdout, NULL, _IOLBF, 0); rt_data_dir = argv[2]; '
                    'puts(opensmash_check_startup(argv[1])); return 0; }\n')
    host_cc = shlex.split(os.environ.get("HOST_CC", "clang"))
    linker = kit / "tools/bin/ld.lld"
    host_kernel = compile_startup_services(host_cc, linker, work, "host")
    host_obj = work / "host-check-runtime.o"
    subprocess.run([*host_cc, "-std=gnu11", "-O1", "-Wno-attributes", "-I", RUNTIME, "-c", harness, "-o", host_obj], check=True)
    chosen = {entry}
    if program:
        chosen.update(console_functions(program, module_paths, known, kit / "tools/bin/llvm-nm"))
    cache = work / "startup-functions.json"
    identity = [*[mod.file.build_id for mod in mods], entry_digest.hex()]
    if cache.exists():
        try:
            record = json.loads(cache.read_text())
            if record["identity"] == identity:
                chosen.update(n for n in record["functions"] if type(n) is int and n in known)
        except (OSError, KeyError, TypeError, ValueError):
            pass  # Discovery always works without a cache.
    compiled, declarations = set(), set()
    functions_obj = work / "startup-functions.o"
    new_source, new_obj = work / "startup-functions-new.c", work / "startup-functions-new.o"
    dispatch = work / "startup-dispatch.o"
    while True:
        # Keep the existing guest code when a new call is reached. Newly
        # resolved calls only change the dispatcher and their own definitions.
        fresh = chosen - compiled
        referenced, bodies = guest_functions(mods, entry, exports, fresh)
        declarations.update(referenced)
        new_source.write_text(guest_unit(referenced, bodies))
        subprocess.run([*cc, "-c", new_source, "-o", new_obj], check=True)
        if compiled:
            merged = work / "startup-functions-merged.o"
            subprocess.run([linker, "-r", functions_obj, new_obj, "-o", merged], check=True)
            merged.replace(functions_obj)
        else:
            new_obj.replace(functions_obj)
        compiled.update(fresh)
        source = work / "sdk-callees.c"
        source.write_text(guest_dispatch(mods, entry, exports, stubs, chosen, declarations,
                                         imports, image_hash.digest(), entry_digest))
        subprocess.run([*cc, "-c", source, "-o", dispatch], check=True)
        test = work / "boot-check-host"
        subprocess.run([*host_cc, host, host_obj, host_kernel, entry_object, functions_obj, dispatch, "-lm", "-o", test], check=True)
        run = subprocess.run([test, image, str(content or "")], timeout=30, text=True, stdout=subprocess.PIPE)
        if run.returncode:
            print("\n".join(run.stdout.splitlines()[-40:]), flush=True)
            run.check_returncode()
        missing = re.search(r"Guest call needs implementation at (0x[0-9a-f]+)", run.stdout)
        if not missing:
            print(run.stdout, flush=True)
            if not any(marker in run.stdout for marker in ("Retail startup reached guest SVC",
                        "SDK reached module initialization", "Guest runtime boundary: Guest requested",
                        "Guest runtime boundary: SDK called game entry")):
                raise ValueError("The SDK stopped unexpectedly during startup")
            break
        target = int(missing.group(1), 16)
        if target in chosen or target not in known:
            raise ValueError(f"Reached an external or unknown function: {missing.group(1)}")
        chosen.update(startup_call_targets(mods, entry, exports, stubs, known, chosen, target))
        for mod in mods:
            chosen.update(mod.nearby_functions(target))
        for name in re.findall(r"^Starting static constructors for (\w+)$", run.stdout, re.MULTILINE):
            chosen.update(initializers.pop(name, ()))
        cache.with_suffix(".tmp").write_text(json.dumps({"identity": identity, "functions": sorted(chosen)}))
        cache.with_suffix(".tmp").replace(cache)
    hacl = python_source / "Modules/_hacl"
    harness_obj = work / "boot-check-runtime.o"
    subprocess.run([*cc, "-I", hacl, "-I", hacl/"include", "-c", harness, "-o", harness_obj], check=True)
    console_kernel = compile_startup_services(cc, linker, work, "ps5")
    output = work / "private-startup-check.o"
    subprocess.run([linker, "-r", entry_object, functions_obj, dispatch, harness_obj, console_kernel, "-o", output], check=True)
    print(f"Tested the console-built entry with {len(chosen)} functions linked across {len(mods)} modules. Private check: {output}", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sdk-module", type=Path, required=True)
    p.add_argument("--main-module", type=Path, help="bind the game's main program and run its startup")
    p.add_argument("--subsdk-module", type=Path, help="bind the game's subsdk0 module")
    p.add_argument("--content-dir", type=Path, help="private host-side folder with a readable prepared romfs.cfg")
    p.add_argument("--entry-object", type=Path, required=True)
    p.add_argument("--program-object", type=Path, help="regular PS5 compiler's program.o beside its matching program.json")
    p.add_argument("--kit", type=Path, required=True)
    p.add_argument("--python-source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True, help="private working directory for game-derived files")
    args = p.parse_args()
    paths = [("main", args.main_module), ("subsdk0", args.subsdk_module), ("sdk", args.sdk_module)]
    build(paths, args.entry_object, args.kit, args.python_source, args.out.resolve(), args.content_dir, args.program_object)
