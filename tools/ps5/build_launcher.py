#!/usr/bin/env python3
"""Build a folder-format OpenSmash test app for PS5 from the port's source and PS5 CPython kit."""
import argparse
import hashlib
import json
import marshal
import os
from pathlib import Path
import shutil
import subprocess
import sys

from build_module import RUNTIME, build_module, compiler
from check_cpu import lift_probe
from launcher.art import TITLE_NAME, make_art
from launcher.compiler_headers import compile_headers
from link_boot import build_runtime_archive

ROOT = RUNTIME.parent
HERE = Path(__file__).resolve().parent
TITLE_ID = "PPSA96505"


def checked(args):
    subprocess.run(list(map(str, args)), check=True)


def frozen_modules(work, sdk, source, console=False):
    if sys.version_info[:2] != (3, 12):
        raise ValueError("Build the embedded modules with CPython 3.12 to match the target")
    lib = source / "Lib"
    modules = {f.relative_to(sdk/"cpython/Lib").as_posix():f for f in (sdk/"cpython/Lib").rglob("*.py")}
    for name in ("copy","contextlib","linecache","token","tokenize","_compression","datetime","_pydatetime","typing","string","__future__",
                 "argparse","base64","filecmp","fnmatch","gettext","glob","ipaddress","ntpath","pathlib",
                 "_markupbase","html/__init__","html/entities","html/parser",
                 "shutil","threading","queue","heapq","urllib/__init__","urllib/parse","zipfile/__init__",
                 "zipfile/_path/__init__","zipfile/_path/glob","importlib/__init__","importlib/util","importlib/_abc"):
        modules[name+".py"] = lib/(name+".py")
    for name in ("xml/__init__.py","xml/etree/__init__.py","xml/etree/ElementTree.py","xml/etree/ElementPath.py",
                 "xml/parsers/__init__.py","xml/parsers/expat.py"):
        modules[name] = lib/name
    for path in (lib/"tomllib").glob("*.py"):
        modules["tomllib/"+path.name] = path
    for name in ("paramconfig","paramconfig_kinds","game_version","lift","a64","lift_simd","regcache","partition_table","nso","funcs","nca","boot_layout",
                 "recomp","eh","arc_header","arc_index","romfs_patch","unlock_all","arc","mods","stage_mods","csk","msbt","prc","css_layout"):
        modules[name+".py"] = ROOT/"tools"/(name+".py")
    modules["patch_metadata.py"] = HERE/"patch_metadata.py"
    pin = work/"hdr_release.py"
    pin.write_text("PIN = %r\n" % json.loads((ROOT/"tools/hdr_pin.json").read_text(encoding="utf-8")))
    modules["hdr_release.py"] = pin
    modules["hdr_motion.py"] = ROOT/"tools/hdr_motion.py"
    modules["hdr_console.py"] = HERE/"launcher/hdr_console.py"
    config = json.loads((ROOT/"OpenSmash.Core/account_service.json").read_text())
    account = work/"account_service_config.py"
    account.write_text(f"KEY = {config['publishable_key']!r}\n")
    modules["account_service_config.py"] = account
    for name in ("launch_io", "launch_setup", "archive_program", "console_aes", "startup_build", "startup_program",
                 "player_files", "game_card", "game_assets", "fighter_build", "stock_roster", "addons", "compact_calls",
                 "fighter_outline","services","service_mods","mod_library","mod_compat","mod_params","unit_queue","cache_compat",
                 "build_storage", "mod_requirements", "mod_warnings", "mod_feedback", "mod_packs", "announcer_check"):
        modules[name+".py"] = HERE/"launcher"/(name+".py")
    from recomp import hle_names, hook_list, runtime_wraps
    rules = work/"boot_rules.py"
    rules.write_text(f"HLE = frozenset({sorted(hle_names())!r})\nWRAPS = {runtime_wraps()!r}\nHOOKS = {hook_list()!r}\n")
    modules["boot_rules.py"] = rules
    cache_id = hashlib.sha256()
    for path in [*(modules[n + ".py"] for n in ("a64","lift","lift_simd","regcache","nso","funcs","boot_layout","startup_build",
                                                 "recomp","eh","startup_program","boot_rules")),
                 HERE/"launcher/compile_entry.c", HERE/"launcher/build_io.c", work/"compiler-headers.bin",
                 sdk/"lib/native-compile-link.o"]:
        with path.open("rb") as stream:
            while chunk := stream.read(1 << 20):
                cache_id.update(chunk)
    identity = work/"build_identity.py"
    compiler_abi = cache_id.hexdigest()
    fighter_id = cache_id.copy()
    fighter_id.update(modules["fighter_build.py"].read_bytes())
    fighter_id.update(modules["unit_queue.py"].read_bytes())
    if console:
        fighter_id.update((HERE / "launcher/fighter_pool.c").read_bytes())
    fighter_id.update(modules["stock_roster.py"].read_bytes())
    fighter_id.update(modules["compact_calls.py"].read_bytes())
    fighter_id.update(modules["fighter_outline.py"].read_bytes())
    fighter_id.update(modules["arc_index.py"].read_bytes())
    cache_id.update(modules["player_files.py"].read_bytes())
    identity.write_text(f"COMPILER_ABI = '{compiler_abi}'\nPLAYER_ABI = '{cache_id.hexdigest()}'\n"
                        f"FIGHTER_ABI = '{fighter_id.hexdigest()}'\n")
    modules["build_identity.py"] = identity
    if console:
        modules["plugin_eh.py"] = ROOT/"tools"/"plugin_eh.py"
        modules["port_plugin.py"] = ROOT/"tools"/"port_plugin.py"
        for name in ("skyline_build", "skyline_player", "skyline_deps", "skyline_callbacks"):
            modules[name+".py"] = HERE/"launcher"/(name+".py")
        seed = os.environ.get("SSU_SKYLINE_SEED", ROOT/"tools"/"skyline_seed")
        if seed:
            from skyline import NATIVE_HOOKS
            seed = Path(seed)
            hooks = (seed/"hooks.txt").read_text(encoding="utf8").splitlines()
            hooks += [line for line in NATIVE_HOOKS if line not in hooks]
            patches = (seed/"patches.txt").read_bytes()
            payload = work/"skyline_seed_data.py"
            payload.write_text("HOOKS = %r\nPATCHES = %r\n" %
                               (("\n".join(hooks)+"\n").encode(), patches))
            modules["skyline_seed_data.py"] = payload
        for name in ("standalone", "full_program"):
            path = HERE / "launcher" / (name + ".py")
            modules[name + ".py"] = path
            fighter_id.update(path.read_bytes())
        fighter_id.update((HERE / "launcher/console_game.c").read_bytes())
        fighter_id.update((HERE / "launcher/compile_pool.c").read_bytes())
        with identity.open("a") as out:
            out.write(f"CONSOLE_ABI = '{fighter_id.hexdigest()}'\n")
            plugin_id = fighter_id.copy()
            for name in ("skyline_player", "skyline_build", "plugin_eh", "mod_compat"):
                plugin_id.update(modules[name+".py"].read_bytes())
            if "skyline_seed_data.py" in modules:
                plugin_id.update(modules["skyline_seed_data.py"].read_bytes())
            out.write(f"SKYLINE_ABI = '{plugin_id.hexdigest()}'\n")
            if os.environ.get("SSU_TEST_BATTLE_JOBS") == "1":
                if os.environ.get("SSU_TEST_FIGHT_PROFILE") != "1":
                    raise ValueError("Battle job timings require the private fight profiler")
                probe = HERE / "launcher/battle_profile.py"
                modules[probe.name] = probe
                out.write(f"BATTLE_PROFILE = '{hashlib.sha256(probe.read_bytes()).hexdigest()}'\n")
    # Frozen modules also bootstrap the interpreter before any filesystem codec exists.
    blob, table = bytearray(), []
    for filename, path in sorted(modules.items()):
        parts = filename[:-3].split("/")
        package = parts[-1] == "__init__"
        name = ".".join(parts[:-1] if package else parts)
        code = compile(path.read_bytes(), f"<frozen {name}>", "exec", dont_inherit=True)
        data = marshal.dumps(code)
        table.append(f'    {{"{name}", os_py_data + {len(blob)}, {len(data)}, {int(package)}, NULL}},')
        blob.extend(data)
    datafile = work/"frozen.bin"
    datafile.write_bytes(blob)
    assembly = work/"frozen.S"
    assembly.write_text('.section .rodata\n.globl os_py_data\n.hidden os_py_data\nos_py_data:\n'
                        + '.incbin '+json.dumps(str(datafile))+'\n.section .note.GNU-stack,"",@progbits\n')
    listing = work/"frozen.c"
    listing.write_text('#include <Python.h>\nextern const unsigned char os_py_data[];\n'
                       +'const struct _frozen opensmash_modules[] = {\n'+"\n".join(table)
                       +'\n    {NULL, NULL, 0, 0, NULL}\n};\n')
    return listing, assembly


def build(kit_root, sdk, source, work, startup_check=None, game_object=None, compiled_roster=None, console_runtime=None):
    kit_root, sdk, source, work = (p.resolve() for p in (kit_root,sdk,source,work))
    if (startup_check or game_object) and work == (ROOT/"build/ps5-launcher").resolve():
        raise ValueError("Provide a separate private output directory for a game test")
    if compiled_roster and not game_object:
        raise ValueError("Supply the three game boot objects for the compiled roster")
    if console_runtime and (game_object or compiled_roster or startup_check):
        raise ValueError("The console build cannot include private objects")
    kit, tools = kit_root/"kit", kit_root/"tools/bin"
    sdk_lib, native = kit/"sdk/target/lib", tools/"ps5-native-tool"
    title = work/TITLE_ID
    (title/"sce_sys").mkdir(parents=True,exist_ok=True)
    (title/"sce_module").mkdir(exist_ok=True)
    # A real file also keeps dlc/ in ZIPs built from file-only manifests.
    (title/"dlc").mkdir(exist_ok=True)
    shutil.copyfile(ROOT/"dlc/SSU - DLC.txt", title/"dlc/SSU - DLC.txt")
    meta = json.loads((kit/"title/sce_sys/param.json").read_text())
    meta.update(titleId=TITLE_ID, conceptId=TITLE_ID[4:], contentId=f"UP9000-{TITLE_ID}_00-OPENSMASHPS50001",
                contentVersion="01.000.007")
    meta["localizedParameters"] = {"defaultLanguage":"en-US","en-US":{"titleName":TITLE_NAME}}
    (title/"sce_sys/param.json").write_text(json.dumps(meta,indent=2)+"\n")
    shutil.copyfile(kit/"title/sce_module/libc.prx", title/"sce_module/libc.prx")
    make_art(ROOT, work, title)
    if not startup_check:
        media = title / "media"
        media.mkdir(exist_ok=True)
        for name in ("vulkan_pipelines.warm", "vulkan_pipelines.groups"):
            shutil.copyfile(ROOT / "media" / name, media / name)
        build_runtime_archive(kit_root, title/"opensmash-player.a", min(4, os.cpu_count() or 1), sdk,
                              console_player=bool(console_runtime))
    header_table, header_assembly = compile_headers(compiler(kit_root), kit, ROOT, work)
    listing, assembly = frozen_modules(work, sdk, source, console=bool(console_runtime))
    (title/"python.zip").unlink(missing_ok=True)
    (title/"startup-check.img").unlink(missing_ok=True)
    probe_src = work/"cpu-check"
    lift_probe(probe_src)
    probe = work/"cpu-check.o"
    build_module(probe_src,probe,kit_root)
    expat = source/"Modules/expat"
    hacl = source/"Modules/_hacl"
    seven_zip = ROOT/"third_party/lzma-sdk"
    zlib = ROOT/"third_party/zlib"
    cflags = [*compiler(kit_root),"-O2","-std=gnu11","-fdata-sections","-ffunction-sections",
              "-I",hacl,"-I",hacl/"include","-I",sdk/"include","-I",source/"Include","-I",expat,"-I",work,
              "-I",seven_zip,"-I",ROOT/"third_party/zstd","-I",zlib,"-DHAVE_EXPAT_CONFIG_H","-DXML_STATIC","-Wno-unreachable-code-generic-assoc"]
    frozen_data = work/"frozen-data.o"
    checked([*compiler(kit_root),"-c",assembly,"-o",frozen_data])
    objects = [probe, frozen_data]
    compile_sources, compile_libs = [], []
    if not game_object:
        header_data = work/"header-data.o"
        checked([*compiler(kit_root),"-c",header_assembly,"-o",header_data])
        objects.append(header_data)
        compile_sources = [header_table, HERE/"launcher/compile_entry.c"]
        compile_libs = [sdk/"lib/native-compile-link.o"]
    graphics_libs = []
    graphics_stubs = []
    roster_sources = None
    if startup_check:
        private = startup_check.resolve()
        objects.append(private/"private-startup-check.o")
        shutil.copyfile(private/"startup-check.img", title/"startup-check.img")
        cflags.append("-DOPENSMASH_PRIVATE_STARTUP_CHECK")
        graphics_flags = [*cflags, "-DSSBU_HAVE_VULKAN", "-DSSBU_STATIC_GLSLANG", "-fdeclspec",
                          "-I", RUNTIME/"linux/include", "-I", RUNTIME/"macos/include",
                          "-I", ROOT/"third_party/vulkan-headers/include", "-I", sdk/"include"]
        for path in (RUNTIME/"gpu_vulkan.c", RUNTIME/"ps5/display_surface.c", RUNTIME/"gpu_spirv.c", ROOT/"tools/glslang_shim.c"):
            obj = work/(path.stem+".o")
            checked([*graphics_flags, "-c", path, "-o", obj])
            objects.append(obj)
    if game_object:
        cflags.append("-DOPENSMASH_GAME_PLAYER")
        game_objects = [game_object] if isinstance(game_object, Path) else game_object
        objects.extend(obj.resolve() for obj in game_objects)
        if compiled_roster:
            from launcher.stock_roster import link_inputs, read_manifest
            roster_dir = compiled_roster.resolve()
            manifest = read_manifest(roster_dir)
            objects.extend(link_inputs(roster_dir, manifest=manifest))
            roster_sources = {module["name"]: module for module in manifest["modules"]}
        graphics_libs.append(title/"opensmash-player.a")
    if console_runtime:
        from game_dll import tables_text, funcs_text
        cflags += ["-DOPENSMASH_GAME_PLAYER", "-DSSU_CONSOLE_BUILD",
                   '-DSSU_PLAYER_DIR="/data/opensmash/console/13.0.5/player"']
        runtime = console_runtime.resolve()
        cc = [*compiler(kit_root), "-std=gnu11", "-O2", "-ffunction-sections", "-fdata-sections", "-femulated-tls"]
        for name, emit, obj in [("ssu-interface", tables_text, title/"ssu-interface.o"),
                                ("ssu-functions", funcs_text, work/"ssu-functions.o")]:
            src = work / (name + ".c")
            options = {}
            if os.environ.get("SSU_TEST_BATTLE_JOBS") == "1":
                options["extra"] = (("ssu_job_call", "void ssu_job_call(Cpu *c, u64 target, unsigned site, GuestFn *run)",
                                     "c, target, site, run"),)
                if emit is tables_text:
                    options["delegates"] = {0x7103725030: "ssu_profile_tree"}
            src.write_text(emit(RUNTIME, **options), encoding="utf-8")
            checked([*cc, "-fdeclspec", "-I", RUNTIME/"linux/include", "-I", RUNTIME/"macos/include",
                     "-c", src, "-o", obj])
        # Use only the same standalone game library support as BRPS64.
        # No guest objects from that project are inputs to this link.
        checked([*cc, "-DPS5_TARGET", "-DSAR_PS5_NO_RADV", "-I", runtime/"runtime/include",
                 "-I", runtime/"ps5host/include", "-c", runtime/"runtime/src/blob_load.c", "-o", work/"map-all.o"])
        checked([tools/"ld.lld", "-r", "--gc-sections", "-u", "blob_elf_map", "-u", "blob_symbol",
                 work/"map-all.o", "-o", work/"map.o"])
        objects += [work/"map.o", work/"ssu-functions.o"]
        compile_sources.append(HERE/"launcher/console_game.c")
        compile_sources.append(HERE/"launcher/frame_index.c")
        compile_sources.append(HERE/"launcher/compile_pool.c")
        compile_sources.append(HERE/"launcher/fighter_pool.c")
        graphics_libs.append(title/"opensmash-player.a")
    if startup_check or game_object or console_runtime:
        graphics_stubs = [kit/"lib/stubs/libSceAgc.so", kit/"lib/stubs/libSceAgcDriver.so"]
        graphics_libs += [*graphics_stubs, sdk/"lib/libglslang.a", sdk/"lib/libglslang-default-resource-limits.a",
                          "--whole-archive", kit/"lib/libvulkan_radeon.ps5.a", "--no-whole-archive"]
    for f in (listing,*compile_sources,HERE/"launcher/compiler_platform.c",HERE/"launcher/build_io.c",
              hacl/"Hacl_Hash_SHA2.c",hacl/"Hacl_Hash_MD5.c",HERE/"launcher/io.c",HERE/"launcher/card_archive.c",
              HERE/"launcher/online_http.c",HERE/"launcher/services_io.c",HERE/"launcher/app.c",HERE/"launcher/screen.c",source/"Modules/pyexpat.c",
              expat/"xmlparse.c",expat/"xmlrole.c",expat/"xmltok.c"):
        obj = work/f.with_suffix(".o").name
        checked([*cflags,"-c",f,"-o",obj])
        objects.append(obj)
    for f in [*(source/"Modules"/name for name in ("binascii.c","zlibmodule.c","mathmodule.c")), *sorted(zlib.glob("*.c"))]:
        obj = work/("compression-" + f.stem + ".o")
        checked([*cflags, "-DPy_BUILD_CORE_MODULE", "-DZ_PREFIX", "-Dz_errmsg=opensmash_zlib_errmsg",
                 "-DUSE_ZLIB_CRC32", "-I",source/"Include/internal","-c",f,"-o",obj])
        objects.append(obj)
    from launcher.rar_build import readers, write_notices
    rar, reader_objects = readers(work, compiler(kit_root), zlib)
    objects.extend(reader_objects)
    rar_obj = work/"mod_rar.o"
    checked([*cflags, "-I", rar, "-c", HERE/"launcher/mod_rar.c", "-o", rar_obj])
    objects.append(rar_obj)
    for f in sorted(seven_zip.glob("*.c")):
        obj = work/("7zip-" + f.stem + ".o")
        checked([*cflags, "-DZ7_EXTRACT_ONLY", "-c", f, "-o", obj])
        objects.append(obj)
    config = json.loads((kit/"kit.json").read_text())
    # Use the same allocator consistently for CPython, the translator and the
    # game. The system C library's private heap is too small for real NSO segments.
    platform_flags = [f for f in config["link"]["flags"] if f.startswith(("--defsym=", "--wrap="))]
    if game_object or console_runtime:
        platform_flags += ["--wrap=" + name for name in ("__stdoutp", "__stderrp", "printf", "fprintf", "puts", "putchar")]
    elf, image = work/"launcher.elf", work/"eboot.elf"
    link = [tools/"ld.lld","-pie","-e","_start","--eh-frame-hdr","-z","defs","-z","max-page-size=0x4000",
             "-mllvm","-emulated-tls","--gc-sections","--exclude-libs=ALL","--hash-style=gnu",
             "-L",sdk_lib,"-L",kit/"link/native","-T",HERE/"launcher/app.ld","--version-script",kit/"link/radv-platform-local.map",
             "--version-script",kit/"link/native/app-symbols.map",
             *platform_flags,"--wrap=pathconf",
             *(["--wrap=__unw_add_dynamic_eh_frame_section",
                "--wrap=_ZN9libunwind12UnwindCursorINS_17LocalAddressSpaceENS_16Registers_x86_64EE23getInfoFromDwarfSectionEmRKNS_18UnwindInfoSectionsEj",
                "--wrap=_ZN9libunwind13DwarfFDECacheINS_17LocalAddressSpaceEE7findFDEEmm"] if console_runtime else []),
             "-o",elf,kit/"obj/app_crt.o",*objects,"--start-group",
             sdk/"lib/libpython3.12.a",*compile_libs,*graphics_libs,sdk_lib/"libc++.a",
             sdk_lib/"libc++abi.a",sdk_lib/"libunwind.a",kit/"lib/libzstd.a",kit/"lib/libavutil.a",
             sdk_lib/"libps5platform.a",kit/"lib/libclang_rt.builtins-x86_64.a",
             "--end-group","--as-needed",*sorted(sdk_lib.glob("*.so"))]
    checked(link)
    # LLVM's optional TLS initializer and RADV's optional driver functions can
    # be undefined weak imports. Resolve them as ELF nulls before packaging.
    exported = set((kit/"link/exported.txt").read_text().split())
    symbols = subprocess.check_output([tools/"llvm-nm", "-D", "--undefined-only", elf], text=True)
    weak = {parts[1].split("@")[0] for line in symbols.splitlines()
            if len(parts := line.split()) == 2 and parts[0] in ("w", "v")}
    if weak - exported:
        checked([*link, *(f"--defsym={name}=0" for name in sorted(weak - exported))])
    if game_object:
        from verify_roster import verify_roster
        roster = verify_roster(elf, tools/"llvm-nm", roster_sources)
        (work/"linked-roster.json").write_text(json.dumps(roster, indent=2))
    extra_stubs = [arg for stub in graphics_stubs for arg in ("--stub", stub)]
    checked([native,"link","--in",elf,"--out",image,"--stub-dir",sdk_lib,*extra_stubs,"--module-sdk","0x02000009",
             "--companion-sdk","0x08050001","--file-name","eboot.elf"])
    checked([native,"self","--sign","--in",image,"--out",title/"eboot.bin","--magic","0x1D3D154F"])
    checked([native,"self","--inspect","--file",title/"eboot.bin"])
    licenses = title/"licenses"
    licenses.mkdir(exist_ok=True)
    write_notices(rar, licenses/"libarchive.txt")
    (licenses/"HACL-SHA1.txt").unlink(missing_ok=True)
    for src,name in [(ROOT/"LICENSE","GPL-3.0.txt"),(source/"LICENSE","CPython.txt"),(expat/"COPYING","Expat.txt"),(kit/"NOTICE.md","PS5-kit.md"),
                     (ROOT/"NOTICE.md","OpenSmash.md"),(ROOT/"OpenSmash.Launcher/Assets/Anton-OFL.txt","Anton-OFL.txt"),
                     (ROOT/"third_party/opus/COPYING","Opus.txt"),(ROOT/"third_party/libvpx/LICENSE","libvpx.txt"),
                     (ROOT/"third_party/stb/LICENSE.txt","stb-image.txt"),
                     (ROOT/"third_party/libvpx/PATENTS","libvpx-PATENTS.txt")]:
        shutil.copyfile(src,licenses/name)
    fonts = ROOT/"third_party/fonts_open"
    (title/"fonts_open").mkdir(exist_ok=True)
    for src in fonts.glob("*.ttf"):
        shutil.copyfile(src, title/"fonts_open"/src.name)
    for src in fonts.glob("LICENSE*"):
        shutil.copyfile(src,licenses/src.name)
    shutil.copyfile(ROOT/"third_party/fonts_open/README.md",licenses/"Fonts.md")
    shutil.copyfile(HERE/"launcher/PIT-STOP-LICENSE.txt",licenses/"Pit-Stop.txt")
    shutil.copyfile(HERE/"launcher/PS5-Controller-MIT.txt",licenses/"PS5-Controller-MIT.txt")
    shutil.copyfile(HERE/"launcher/FFmpeg-LGPL-2.1.txt",licenses/"FFmpeg-LGPL-2.1.txt")
    shutil.copyfile(seven_zip/"README.md", licenses/"LZMA-SDK.md")
    shutil.copyfile(zlib/"LICENSE", licenses/"zlib.txt")
    for name in ("LLVM.txt", "FreeBSD-headers.txt", "CPython-hashing.txt", "Zstandard.txt"):
        shutil.copyfile(sdk/"legal/licenses"/name,licenses/name)
    if startup_check or game_object or console_runtime:
        shutil.copytree(sdk/"legal/licenses/Mesa", licenses/"Mesa", dirs_exist_ok=True)
    if console_runtime:
        for name in ("LICENSE", "NOTICE.md"):
            shutil.copyfile(console_runtime/name, licenses/("BRPS64-" + name))
    for name in ("PS5-Vulkan-NOTICE.md", "Vulkan-Headers-MIT.txt", "Vulkan-Headers-Apache-2.0.txt", "glslang.txt"):
        shutil.copyfile(sdk/"legal/licenses"/name, licenses/name)
    for algo in ("SHA2", "MD5"):
        license_text = (hacl / f"Hacl_Hash_{algo}.c").read_text().split("*/", 1)[0]
        (licenses / f"HACL-{algo}.txt").write_text(license_text.removeprefix("/*").strip()+"\n")
    shutil.copyfile(HERE / "launcher/DejaVu.txt", licenses / "DejaVu.txt")
    return title


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--kit",required=True,type=Path)
    p.add_argument("--python-sdk",required=True,type=Path,help="PS5-built CPython 3.12 and its standard library")
    p.add_argument("--python-source",required=True,type=Path,help="matching CPython 3.12 source checkout")
    p.add_argument("--out",type=Path,default=ROOT/"build/ps5-launcher")
    private = p.add_mutually_exclusive_group()
    private.add_argument("--private-startup-check",type=Path,help="include the player's local SDK execution test")
    private.add_argument("--console-runtime",type=Path,help="BRPS64 source tree for the standalone game library interface")
    private.add_argument("--private-game-object",type=Path,action="append",
                         help="link a locally compiled game object into the PS5 player (repeat for more objects)")
    p.add_argument("--compiled-roster",type=Path,help="PS5 build directory with the complete verified stock module table and objects")
    a = p.parse_args()
    print(build(a.kit,a.python_sdk,a.python_source,a.out,a.private_startup_check,a.private_game_object,a.compiled_roster,
                a.console_runtime))
