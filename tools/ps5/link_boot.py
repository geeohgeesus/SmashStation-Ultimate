#!/usr/bin/env python3
"""Link a player's three PS5 boot objects with OpenSmash's native SDK replacements."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from build_module import RUNTIME, build_controller_platform, compiler

sys.path.insert(0, str(RUNTIME.parent / "tools"))
from recomp import hle_names
from codec_libs import build_static

BOOT_MODULES = ("main", "subsdk0", "sdk")
GRAPHICS_SOURCES = (
    "gpu.c", "gpu_backend.c", "gpu_host1x.c", "gpu_h264.c", "gpu_present.c",
    "gpu_queue.c", "gpu_renderer.c", "gpu_shader.c", "gpu_spirv.c", "gpu_texture.c",
    "gpu_aspect.c", "gpu_display.c", "gpu_interp_probe.c", "gpu_motion.c", "gpu_nvcache.c",
    "gpu_menu.c", "gpu_news.c", "gpu_overlay.c",
    "gpu_vk.c", "gpu_vp9.c", "gpu_vulkan.c", "gpu_watch.c",
)


def symbols(nm, option, objects):
    result = subprocess.check_output([nm, option, *objects], text=True)
    return {fields[-1] for line in result.splitlines() if len(fields := line.split()) >= 2}


def write_hle_table(path, symbols):
    names = sorted(symbols)
    path.write_text('\n'.join([
        '#include "host.h"', *(f"GuestFn hle_{name};" for name in names),
        "const HleEntry hle_table[] = {", *(f'    {{"{name}", hle_{name}}},' for name in names),
        "    {0, 0}", "};", f"const u32 hle_count = {len(names)};", "",
    ]), encoding="utf-8")


def build_runtime_archive(kit, output, jobs, shader_sdk=None, *, console_player=False):
    """Archive OpenSmash's native player code without any game objects."""
    if jobs < 1:
        raise ValueError("Choose at least one compiler job")
    kit, output = kit.resolve(), output.resolve()
    ar = kit / "tools/bin/llvm-ar"
    if not ar.exists():
        ar = shutil.which("llvm-ar") or shutil.which("ar")
    if not ar:
        raise ValueError("Install llvm-ar or ar to assemble the PS5 runtime library")
    declarations = re.compile(r"^HLE(?:_WRAP(?:_EXPORT)?)?\(", re.MULTILINE)
    sources = [p for p in sorted(RUNTIME.glob("*.c"))
               if p.name in ("host.c", "kernel.c", *GRAPHICS_SOURCES) or p.name.startswith(("hle_", "ipc"))
               or declarations.search(p.read_text(encoding="utf-8"))]
    sources += [RUNTIME / "linux/eh.cpp", RUNTIME / "ps5/landing.cpp", RUNTIME / "linux/win32.c", RUNTIME / "ps5/conditions.c",
                RUNTIME / "macos/memory.c", RUNTIME / "ps5/player_platform.c", RUNTIME / "linux/upnp.c", RUNTIME / "ps5/resolver.c",
                RUNTIME / "net_nex_core.c", RUNTIME / "net_nex_match.c", RUNTIME / "net_nex_ranked.c",
                RUNTIME / "net_results.c",
                RUNTIME / "ps5/display_surface.c", RUNTIME / "ps5/services.c", RUNTIME / "ps5/shader_writer.c",
                RUNTIME / "ps5/mod_browser.c", RUNTIME / "ps5/mod_images.c", RUNTIME / "ps5/live_skins.c",
                RUNTIME / "ps5/settings_view.c",
                RUNTIME / "debug_perf_session.c",
                RUNTIME / "debug_watchdog.c", RUNTIME / "net_relay.c", RUNTIME / "net_discord.c", RUNTIME / "net_region.c",
                RUNTIME.parent / "ssbu-recomp/runtime/tex_decode.c"]
    cc = [*compiler(kit), "-O2", "-fdeclspec", "-ffunction-sections", "-fdata-sections", "-femulated-tls",
          "-I", RUNTIME / "macos/include", "-I", RUNTIME / "linux/include", "-Wno-unreachable-code-generic-assoc"]
    output.parent.mkdir(parents=True, exist_ok=True)
    if console_player:
        cc += ["-DSSBU_GAME_DLL", '-DSSU_PLAYER_DIR="/data/opensmash/console/13.0.5/player"']
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, RUNTIME.parent / "tools/linux/make_overlay_font.py", work / "overlay_font.h"], check=True)
        subprocess.run([sys.executable, RUNTIME.parent / "tools/ps5/mod_font.py", work / "mod_font.h"], check=True)

        # Use the checked-in original font so end users need no font tools
        # and updating just the player also updates controller prompts.
        prompts = (RUNTIME / "ps5/dualsense.ttf").read_bytes()
        if not prompts.startswith(b"\0\1\0\0") or len(prompts) > 65536:
            raise ValueError("Invalid PS5 prompt font")
        (work / "ps5_prompt_font.h").write_text(
            "static const unsigned char ps5_prompt_font[] = {\n" +
            "".join(",".join(map(str, prompts[i:i+32])) + ",\n" for i in range(0, len(prompts), 32)) +
            "};\n", encoding="ascii")

        def compile_source(source):
            obj = work / (source.stem + ".o")
            flags = ["-std=gnu++20", "-fexceptions"] if source.suffix == ".cpp" else ["-std=gnu11"]
            if console_player and os.environ.get("SSU_MATCH_WATCH") == "1" and source.name in (
                    "host.c", "kernel.c", "gpu_queue.c", "gpu_vk.c", "ipc_vi.c", "hle_fiber.c", "win32.c",
                    "hle_fight_test.c", "hle_rb_core.c", "hle_each_frame.c", "hle_skyline.c"):
                flags += ["-DSSU_MATCH_WATCH", "-include", RUNTIME / "ps5/freeze_probe.h"]
            if source.name == "gpu_host1x.c":
                flags += ["-DSSBU_HAVE_VPX", "-I", RUNTIME.parent / "third_party/libvpx"]
            if source.name == "ipc_opus.c":
                flags.append("-DSSBU_HAVE_OPUS")
            if source.name == "player_platform.c" and os.environ.get("SSU_TEST_FRAME_TOTALS") == "1":
                flags.append("-DSSU_TEST_FRAME_TOTALS")
            if source.name == "host.c":
                flags.append("-Dmain=opensmash_player_main")
            if source.name in ("player_platform.c", "host.c", "hle_unwind.c", "hle_nv.c", "memory.c",
                               "hle_paramconfig.c", "hle_rb_core.c", "kernel.c", "hle_rb_wraps.c") and os.environ.get("SSU_TEST_FIGHT_PROFILE") == "1":
                flags.append("-DSSU_TEST_FIGHT_PROFILE")
                if os.environ.get("SSU_TEST_BATTLE_JOBS") == "1":
                    flags.append("-DSSU_TEST_BATTLE_JOBS")
            if source.name == "hle_skyline.c" and os.environ.get("SSU_TEST_LOCAL_PLUGIN"):
                module = os.environ["SSU_TEST_LOCAL_PLUGIN"]
                if os.environ.get("SSU_TEST_FIGHT_PROFILE") != "1" or not re.fullmatch(r"gb_[0-9a-f]{64}", module):
                    raise ValueError("Offline comparison requires a profiled test build and an exact plugin digest")
                flags.append(f'-DSSU_TEST_LOCAL_PLUGIN="{module}"')
            if source.name in ("net_region.c", "net_relay.c", "hle_online.c", "hle_rb_link.c", "upnp.c"):
                flags += ["-Dgetaddrinfo=opensmash_getaddrinfo", "-Dfreeaddrinfo=opensmash_freeaddrinfo"]
            if source.name in ("gpu_overlay.c", "hle_pl.c"):
                flags += ["-I", work]
            if source.name == "hle_pad.c":
                flags += ["-I", kit / "kit/src/host/ps5"]
            if source.name in GRAPHICS_SOURCES or source.name == "display_surface.c":
                flags += ["-DSSBU_HAVE_VULKAN", "-DSSBU_STATIC_GLSLANG",
                          "-I", RUNTIME.parent / "third_party/vulkan-headers/include"]
            subprocess.run([*cc, *flags, "-c", source, "-o", obj], check=True)
            return obj

        with ThreadPoolExecutor(max_workers=jobs) as pool:
            native = list(pool.map(compile_source, sources))
        native.append(build_controller_platform(cc, kit / "tools/bin/ld.lld", work))
        table = work / "hle_table.c"
        write_hle_table(table, hle_names())
        native.append(compile_source(table))
        codec_cc = compiler(kit)
        codecs = build_static(work, codec_cc[0], [*codec_cc[1:], "-ffunction-sections", "-fdata-sections"],
                              ar, arch="ps5", jobs=jobs)
        if len(codecs) != 2:
            raise ValueError("The PS5 player needs the vendored third_party/opus and third_party/libvpx sources")
        media = work / "player-codecs.o"
        subprocess.run([kit / "tools/bin/ld.lld", "-r", "--whole-archive", *codecs, "--no-whole-archive",
                        "-o", media], check=True)
        native.append(media)
        if shader_sdk is not None:
            # Keep the shader compiler with the reusable player so a user's
            # console can compile shaders encountered during a game.
            shader_sdk = shader_sdk.resolve()
            shim = work / "glslang_shim.o"
            subprocess.run([*cc, "-std=gnu11", "-I", shader_sdk / "include", "-c",
                            RUNTIME.parent / "tools/glslang_shim.c", "-o", shim], check=True)
            shader = work / "player-glslang.o"
            subprocess.run([kit / "tools/bin/ld.lld", "-r", "--gc-sections", "-u", "ssbu_hlsl_to_spirv",
                            "-u", "ssbu_glslang_version", "-u", "ssbu_spirv_free", shim, "--start-group",
                            shader_sdk / "lib/libglslang.a", shader_sdk / "lib/libglslang-default-resource-limits.a",
                            "--end-group", "-o", shader], check=True)
            native.append(shader)
        result = work / output.name
        subprocess.run([ar, "rcs", result, *native], check=True)
        os.replace(result, output)


def link_boot(folder, kit, jobs, shader_sdk=None):
    folder, kit = folder.resolve(), kit.resolve()
    nm = kit / "tools/bin/llvm-nm"
    guest = [folder / (name + ".o") for name in BOOT_MODULES]
    for name, obj in zip(BOOT_MODULES, guest):
        if "rt_module_" + name not in symbols(nm, "--defined-only", [obj]):
            raise ValueError(f"{obj.name} lacks the {name} module descriptor")
    references = {name for name in symbols(nm, "--undefined-only", guest) if name.startswith("hle_")}
    if not references:
        raise ValueError("The boot objects reference no OpenSmash SDK replacements")
    output = folder / "boot-core.o"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        library = Path(tmp) / "player.a"
        build_runtime_archive(kit, library, jobs, shader_sdk)
        result = Path(tmp) / output.name
        subprocess.run([kit / "tools/bin/ld.lld", "-r", *guest, library, "-o", result], check=True)
        remaining = sorted(n for n in symbols(nm, "--undefined-only", [result]) if n.startswith("hle_"))
        if remaining:
            raise ValueError("Unresolved SDK replacements: " + ", ".join(remaining))
        os.replace(result, output)
    print(f"Linked all {len(references)} SDK replacement references into {output}")
    print("This relocatable object still needs the PS5 player runtime and platform libraries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="private folder containing main.o, subsdk0.o and sdk.o")
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--shader-sdk", type=Path, help="console SDK with its glslang headers and static libraries")
    parser.add_argument("-j", "--jobs", type=int, default=1)
    args = parser.parse_args()
    try:
        link_boot(args.folder, args.kit, args.jobs, args.shader_sdk)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
