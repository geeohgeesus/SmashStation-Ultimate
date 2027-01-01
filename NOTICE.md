# Third-party notices

[← README](README.md)

## PS5 mod archive support

The GameBanana installer uses the RAR and RAR5 readers from [libarchive 3.8.11](https://github.com/libarchive/libarchive/releases/tag/v3.8.11). The PS5 package includes the upstream distribution license and the individual reader and dependency notices in `licenses/libarchive.txt`. The [build helper](tools/ps5/launcher/rar_build.py) identifies the source archive and the compiled files.

## Online compatibility

This PS5 build incorporates networking and floating-point changes from [OpenSmash-Ultimate v0.6.4](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/releases/tag/v0.6.4) at commit 7ddc7d110e2f418abd320f94665fa43af32fc99d. The upstream authors credit AlephZeroChill’s osu-dragoon for the write-tracking helpers in runtime/rt_marks.h. SSU uses the pass-through implementation for delay-based play.

## OpenSmash-Ultimate's own source

OpenSmash-Ultimate is licensed under the GNU General Public License, version 3 or (at your option) any later version: **GPL-3.0-or-later**. [`LICENSE`](LICENSE) holds the license text. This covers both projects it brings together:

- **WindowSmash**, at the repository root, was published under GPL-3.0 only until it was merged here. Its author, SNO2207, relicensed it as GPL-3.0-or-later for OpenSmash-Ultimate.
- **ssbu-recomp**, in [`ssbu-recomp/`](ssbu-recomp/), was already GPL-3.0-or-later. [`ssbu-recomp/LICENSE`](ssbu-recomp/LICENSE) is the same text as [`LICENSE`](LICENSE).

The separately identified third-party material below keeps its own license. The GPL covers this project's own source only: it gives no rights to Super Smash Bros. Ultimate, its files, or anything built from them.

## SmashStation Ultimate for PS5

The PS5 release includes the OpenSmash-Ultimate runtime, tools and selected sources used by this port. The upstream desktop and ssbu-recomp sections below preserve attribution for the larger upstream project. For source files outside this PS5 tree, see the [upstream source at the port revision](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/tree/c08daec2ac1f08edd6c269a596e217b4b369a790).

- [Denkishi](https://github.com/Denkishi) maintains ssbu-recomp. [SNO2207](https://github.com/SNO2207) created WindowSmash. The [OpenSmash-Ultimate contributors](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/graphs/contributors) combined the two projects and maintain the upstream runtime and online services.
- [GameBanana](https://gamebanana.com/games/6498) provides the mod catalog, images, submission metadata and downloads through its API. Individual authors retain their own mod credits and terms. The SSU release includes the browser. It downloads submissions only when the player requests them.
- The [optional plugin installers](README.md#plugin-support) fetch Stage Config (ThatNintendoNerd), Param Hook (ultimate-research), Spicy Spirits (CSharpM7) and ImGui Smash (Coolsonickirby) from their projects on request. Each plugin retains its own credits and terms.
- The [button font generator](tools/ps5/prompt_font.py) uses [FontTools](https://github.com/fonttools/fonttools) to turn original symbol outlines into `runtime/ps5/dualsense.ttf`. The player embeds the generated font and draws the [connection diagram](runtime/ps5/controller_help.h) from shapes. FontTools is only needed to regenerate the font.
- The in-game overlay uses a glyph atlas built from DejaVu Sans Mono Bold. [Bitstream Vera license and DejaVu notice](tools/ps5/launcher/DejaVu.txt). [Pillow](https://github.com/python-pillow/Pillow) rasterizes fonts at build time. The Home art and setup backdrop were created for the PS5 port. [Artwork notes](tools/ps5/launcher/branding/Artwork.md)
- SSU links HACL* SHA-2 for local verification and HACL* MD5 to compare downloads against the catalog checksum. The notices for both accompany the package. The two OpenSmash Vulkan pipeline lists carry state and lookup keys. Player-supplied data provides the actual shader programs.

OpenSmash-Ultimate v0.6.0 provides the ARM64 decoder and lifter, generated-code ABI, SDK and game runtime, content preparation, texture decoding, and the upstream launcher artwork. SNO2207 developed WindowSmash. The upstream integration also credits the ssbu-recomp authors and contributors. The PS5 port adds the native setup screen, DualSense setup controls, large-file reader, revision checks, and the connection from OpenSmash's lifter to the console compiler. [OpenSmash-Ultimate v0.6.0](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/tree/v0.6.0)

| Component | Contribution to the PS5 setup app |
| --- | --- |
| Mihawk, PS5 Vulkan Template | The PS5 player uses the template’s controller code from the PS5_Longshot kit to read signed-in players’ DualSense controllers and drive rumble. OpenSmash maps those inputs through its controller settings. [Controller license](tools/ps5/launcher/PS5-Controller-MIT.txt) |
| BRPS64 | The port uses BRPS64's PS5 CPython build and compiler compatibility functions. Its Vulkan display-plane selection is adapted from BRPS64's display code. BRPS64 also provided the AudioOut format used by the OpenSmash mixer. [BRPS64 credits](https://github.com/geeohgeesus/BRPS64/blob/main/NOTICE.md) |
| FFmpeg contributors | The setup app links the PS5 build of libavutil for AES when reading the player's update package. [FFmpeg libavutil](https://ffmpeg.org/libavutil.html) · [Component license](tools/ps5/launcher/FFmpeg-LGPL-2.1.txt) |
| Igor Pavlov and the Zstandard contributors | The PS5 app uses the 7-Zip LZMA SDK to stream compressed game cards and Zstandard to read the game's resource table. [LZMA SDK sources and notice](third_party/lzma-sdk/README.md) · [Zstandard license](third_party/zstd/LICENSE) |
| Khronos Group and the glslang contributors | OpenSmash's HLSL translator uses glslang 16.6.0 to compile Vulkan shaders. The PS5 build links the library compiled by BRPS64's console toolchain. Its notices ship in `licenses/glslang.txt`. [glslang](https://github.com/KhronosGroup/glslang) · [BRPS64 build script](https://github.com/geeohgeesus/BRPS64/blob/main/tools/build_console_glslang.py) |
| Mario Kart World Pit Stop and LLVM | Adrià holds the MIT copyright for the compiler bridge. exploitizm and the Pit Stop contributors integrated the in-memory compiler on PS5. Clang and LLVM perform the native compilation. [Pit Stop compiler source](https://github.com/exploitizm/mkw-pit-stop/tree/e8981af888beb625ccd93f9aa3b579444aff2521/ps5build) · [MIT notice](tools/ps5/launcher/PIT-STOP-LICENSE.txt) |
| PS5 toolchain, heap and display | Cloudiny packaged the PS5_Longshot build kit. The application startup and platform libraries come from the public PS5 SDK and Mihawk-99's PS5_Vulkan work, including native-app boilerplate credited to BlackBearReloaded. The SDK credits John Törnblom, ps5-payload-dev and PacBrew. The setup screen's VideoOut tiling follows SwanStationPS5 and the PS5_Vulkan platform kit. [PS5 kit](https://github.com/Cloudiny/dkb-ps5-recomp/releases/tag/ps5-kit-v1) · [PS5 Vulkan](https://github.com/mihawk-99/PS5_Vulkan) · [Public SDK](https://github.com/ps5-payload-dev/sdk) |
| CPython, HACL* and Expat | CPython 3.12 embeds the upstream Python lifter. HACL* verifies executable segments using SHA-256. Expat reads the public update metadata through Python's XML parser. Each component's notice accompanies the application in `licenses/`. |
| Vulkan device check | The private player test uses OpenSmash's Vulkan device check with RADV from Mihawk-99's PS5 Mesa port and the Khronos Vulkan headers. The driver and header notices accompany this build. [PS5 Mesa](https://github.com/mihawk-99/PS5_Mesa) · [Vulkan header notices](third_party/vulkan-headers/LICENSE.md) |
| Launcher typography | The Anton Project Authors provide the heading font. The setup screen uses the open replacement fonts shipped by OpenSmash. Pillow rasterizes the interface and icon at build time. [Anton license](OpenSmash.Launcher/Assets/Anton-OFL.txt) · [Font sources and licenses](third_party/fonts_open/README.md) |

## WindowSmash (repository root)

### Optional yuzu-compatible room client

The public ENet v1.3.18 headers in `third_party/enet/include/` are by Lee Salzman under the MIT license, preserved in `third_party/enet/LICENSE`. `tools/yuzu_client_deps.py` downloads checksum-pinned ENet 1.3.18 and Zstd 1.5.7 sources and builds the optional Windows DLLs. Zstd is available under BSD-3-Clause or GPL-2.0; its upstream LICENSE and COPYING, and ENet's LICENSE, are copied beside those DLLs. No dependency DLLs are checked in.

The room, LDN and compressed UDP formats were studied from public yuzu-era and Eden 0.2.0 sources, credited to the yuzu Emulator Project and Eden Emulator Project under the licenses stated in those sources. `docs/YUZU_PROTOCOL_SOURCES.json` records the exact source revisions and hashes. The client codecs and adapter are written in C for this runtime; no emulator Core or UI source is vendored.

### libvpx

The VP9 decoder of the WebM Project's libvpx, release v1.15.2, is included as source in [`third_party/libvpx/`](third_party/libvpx/) and compiled into the game when it is built (the game's movies are VP9). [`third_party/README.md`](third_party/README.md) says exactly which files and how they were taken from the upstream release; none is modified. The upstream license and additional patent grant are kept there:

- [BSD license and copyright notice](third_party/libvpx/LICENSE)
- [Additional IP rights grant](third_party/libvpx/PATENTS)

[`runtime/gpu_vp9_tables.h`](runtime/gpu_vp9_tables.h) also contains default VP9 probability tables derived from libvpx, as its header states.

### libopus

libopus 1.5.2 (Xiph.Org Foundation and contributors) is included as source in [`third_party/opus/`](third_party/opus/) and compiled into the game when it is built (the game's music is Opus), under its [BSD license](third_party/opus/COPYING). [`third_party/README.md`](third_party/README.md) says which files. One line is changed: in `silk/x86/NSQ_del_dec_avx2.c`, a test for Microsoft's compiler now leaves clang out, so older clang-cl versions can build the file ([Local changes](third_party/README.md#local-changes)).

### Vulkan headers

The Khronos Group's Vulkan headers, Vulkan-Headers v1.4.365, are included in [`third_party/vulkan-headers/`](third_party/vulkan-headers/) for the Vulkan back end in development ([`runtime/gpu_vulkan.c`](runtime/gpu_vulkan.c)): headers only, no library is linked, and the program loads the system's Vulkan loader at run time. They are unmodified; [`third_party/README.md`](third_party/README.md) says which files and from which commit. Their license is Apache-2.0 OR MIT, with the texts kept there: [LICENSE.md](third_party/vulkan-headers/LICENSE.md), [Apache-2.0](third_party/vulkan-headers/LICENSES/Apache-2.0.txt), [MIT](third_party/vulkan-headers/LICENSES/MIT.txt).

### HDE64

The Hacker Disassembler Engine 64 (HDE64), copyright 2008-2009 Vyacheslav Patkov, is included as source in [`runtime/hde/`](runtime/hde/) and compiled into the game; [`runtime/hle_detour.c`](runtime/hle_detour.c) uses it to measure x86-64 instructions when it hooks a recompiled function. It is under the [BSD license](runtime/hde/LICENSE) kept beside it. `hde64.inc` (upstream `hde64.c`, renamed because it is compiled only through hle_detour.c) is changed so a decode stops at the 15-byte instruction limit instead of reading past it.

### Open fonts

[`third_party/fonts_open/`](third_party/fonts_open/) holds seven TrueType fonts that both runtimes use in place of a firmware font that isn't there ([`runtime/hle_pl.c`](runtime/hle_pl.c), font by font; [`ssbu-recomp/runtime/nnpl.c`](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/blob/c08daec2ac1f08edd6c269a596e217b4b369a790/ssbu-recomp/runtime/nnpl.c)). They are open-source fonts the yuzu project put together for the same purpose, taken unmodified (only renamed) from the suyu repository at commit `c0dd2ff554327657f0c6318f29b740ac7e329ea0`. [Their README](third_party/fonts_open/README.md) lists each file with the SHA-256 of its source, and the license texts are beside them. They are separate files the game reads when it runs, not compiled into it; the Linux package (`tools/linux/package_linux.py`) carries the folder as it is, with its README and license texts. The files stay as they are: WindowSmash's runtime adds U+25A1 to the character map of the copy it loads, in memory.

| Font | Copyright | License |
| :--- | :--- | :--- |
| Open Sans 1.10 (Regular, Light) | 2010-2011 Google Corporation | [Apache-2.0](third_party/fonts_open/LICENSE-Apache-2.0.txt) |
| Source Sans Pro 2.021 | 2010, 2012, 2014 Adobe Systems Incorporated, with Reserved Font Name "Source" | [OFL-1.1](third_party/fonts_open/LICENSE-OFL-1.1.txt) |
| YuzuOSSExtension 1.000 | 2019 yuzu Emulator Project | [GPL-2.0-or-later](third_party/fonts_open/LICENSE-GPL-2.0-or-later.txt) |

Open Sans is a trademark of Google. Source is a trademark of Adobe Systems Incorporated.

### SDL3

Controller input can use [SDL3](https://www.libsdl.org/) (Simple DirectMedia Layer), copyright Sam Lantinga, under the [zlib license](https://github.com/libsdl-org/SDL/blob/main/LICENSE.txt).

SDL3 is an external dependency: this repository contains no SDL source files or binaries. The runtime is compiled against the headers of the official SDL3 Windows development package (`deps/SDL3`, which `OpenSmash.exe` downloads from SDL's GitHub releases, or `SSBU_SDL3_DIR`) and loads `SDL3.dll` from the executable's folder at run time. A package that includes `SDL3.dll` should include that package's `LICENSE.txt` too.

[`runtime/hle_padusb.c`](runtime/hle_padusb.c) reads Nintendo's GameCube adapter and the Switch 2 GameCube controller over USB without SDL. It is new code, written for Windows' own USB and HID libraries, but it follows SDL's HIDAPI GameCube and Switch 2 drivers, as its header says: from the Switch 2 driver it takes the controller's start-up commands, flash addresses and stick-calibration layout. SDL's drivers are under the zlib license above. The idea of reading the adapter's pipe addresses from its descriptors (for third-party adapters on 0x82/0x01) comes from Dizi0's ssbu-recomp pull request #139, rewritten here.

### Python

`OpenSmash.exe` may put a copy of [Python](https://www.python.org/) (the embeddable package from python.org, under the [PSF license](https://docs.python.org/3/license.html)) into `deps/python`, with [pip](https://pip.pypa.io/) and the packages below, when the PC has no Python it can use. Nothing from it is distributed with OpenSmash-Ultimate.

### The compiler: LLVM, and Microsoft's C runtime and Windows SDK

`tools/msvc_deps.py` (which `OpenSmash.exe` and `python tools\build_game.py` run when the PC has no compiler) downloads two external dependencies onto the PC that builds the game. Neither is part of this repository or distributed with OpenSmash-Ultimate.

- **LLVM** (`clang-cl`, `lld-link`, `llvm-lib` and clang's headers) into `deps/llvm`, from LLVM's official release on GitHub, under the [Apache License 2.0 with LLVM exceptions](https://llvm.org/LICENSE.txt).
- **Microsoft's C runtime and Windows SDK** (headers and 64-bit libraries) into `deps/msvc`, from Microsoft's servers, under Microsoft's license terms for the Visual Studio Build Tools, which the tool shows and asks you to accept first. They are Microsoft's software, used to build the game on that PC; they are not for passing on. The game built with them links Microsoft's static C runtime, as it does when built with Visual Studio.

### Other external dependencies

These are external dependencies, not bundled implementations. Their own licenses apply when you obtain, link or distribute them.

| Dependency | Used for | How it's obtained |
| :--- | :--- | :--- |
| SDL3 | Controllers other than Xbox pads | Optional, the official Windows development package. |
| PyCryptodome (`pycryptodomex`) | Reading game packages | `requirements.txt`. |
| zstandard | Reading `data.arc` on Pythons older than 3.14 | `requirements.txt` (Python 3.14 has `compression.zstd` built in). |
| Capstone, Unicorn | Disassembly and differential tests | `tests/requirements-dev.txt`, optional. |
| vkd3d-shader (vkd3d 2.1, Wine project, LGPL-2.1-or-later) and SPIRV-Headers (Khronos, MIT) | The Linux build's HLSL to DXBC; on Windows, DXBC to SPIR-V for the Vulkan back end in development, linked statically when built | Downloaded and checked against their SHA-256 ([`tools/linux/install_linux.py`](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/blob/c08daec2ac1f08edd6c269a596e217b4b369a790/tools/linux/install_linux.py); on Windows [`tools/vkd3d_lib.py`](tools/vkd3d_lib.py), optional), never checked in. A program linked with it carries LGPL-2.1 obligations when distributed. |
| Discord Social SDK 1.10 (Discord Inc., the Discord Social SDK terms; the open-source parts inside it - function2 (BSL-1.0), jsoncpp, libuv, llhttp (MIT), minimp3 (CC0-1.0), uWebSockets (Apache-2.0), WebRTC, websocketpp - as its `License-Notices.txt` lists) | Sign-in with Discord and Rich Presence with Join (`runtime/net_discord.c`) | Never in the repository: a release puts `discord_partner_sdk.dll`, its notices (`discord_partner_sdk_notices.txt`) and the application's id (`discord.txt`) beside the program ([`tools/discord_fetch.py`](tools/discord_fetch.py), checked against its SHA-256); without them the game runs without Discord. |
| glslang 16.6.0 (Khronos, BSD-3-Clause and others as its `LICENSE.txt` lists) with SPIRV-Tools (Khronos, Apache-2.0) | The Vulkan back end's shader translator on Windows: `ssbu_glslang.dll`, made beside the program from Khronos' Windows release | Downloaded and checked against its SHA-256 by [`tools/glslang_lib.py`](tools/glslang_lib.py) (the build runs it), never checked in. |

A developer can link their own libopus or libvpx builds instead of the included sources (`SSBU_OPUS_LIBS`, `SSBU_VPX_DIR`: [`tools/cc.py`](tools/cc.py)). No binaries of any library are checked into this repository.

### Switch 2 controllers over Bluetooth LE

[`runtime/switch2_proto.h`](runtime/switch2_proto.h), the Switch 2 controllers' Bluetooth LE protocol (GATT identifiers, command framing, input reports, stick calibration, pairing, HD rumble encoding), is [seedds/mkw-neo](https://github.com/seedds/mkw-neo)'s `dm/host/switch2_proto.h` (cfa62ddc; MIT License, Copyright (c) seedds) as [adriadam10/mkw-recomp](https://github.com/adriadam10/mkw-recomp) carries it (`runtime/input/switch2_proto.h`, f430329; MIT License, Copyright (c) 2026 Adrià), unchanged but for its button-bit block. [`runtime/hle_padble.c`](runtime/hle_padble.c) follows mkw-recomp's `runtime/input/switch2.c` and `switch2_win.c` (MIT, the same notice) in the session's flow and its Windows transport, written anew for this runtime's pads and HD rumble; the WinRT vtable slots and IIDs it uses are the Windows metadata's, as mingw-w64's generated headers and microsoft/windows-rs give them. The MIT license's text: Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions: The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

### Ideas from OpenSmash Mod Manager

`tools/mods.py`'s conflict review (`conflicts`), shareable mod lists (`export-list`, `import-list`) and GameBanana update check (`updates`) follow features of [OpenSmash Mod Manager](https://github.com/TRLLZR/OpenSmash-Mod-Manager) by TRLLZR (MIT License, Copyright (c) 2026 OpenSmash-Mod-Manager Installer contributors). The code here is written anew in Python; no file of that project is copied. Thanks to TRLLZR for the design.

## ssbu-recomp (`ssbu-recomp/`)

### Code and data derived from yuzu and suyu

- [`ssbu-recomp/runtime/mx_ops.h`](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/blob/c08daec2ac1f08edd6c269a596e217b4b369a790/ssbu-recomp/runtime/mx_ops.h) is generated from suyu's `src/shader_recompiler/frontend/maxwell/maxwell.inc` (the GPU's instruction bit patterns), copyright 2021 yuzu Emulator Project, under GPL-2.0-or-later.
- **Mii data** is not in the repository. At build time, [`ssbu-recomp/tools/lifter/gen_sdktest.py`](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/blob/c08daec2ac1f08edd6c269a596e217b4b369a790/ssbu-recomp/tools/lifter/gen_sdktest.py) reads the default-Mii and colour tables from two files of a yuzu-family source tree into the SDK self-test's reference data: `src/core/hle/service/mii/types/raw_data.cpp` (Ryujinx Team and Contributors, MIT) and `src/core/hle/service/mii/mii_types.h` (yuzu Emulator Project, GPL-2.0-or-later). ssbu-recomp's installer downloads them from suyu at the commit above and checks their SHA-256 ([`ssbu-recomp/scripts/install.py`](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/blob/c08daec2ac1f08edd6c269a596e217b4b369a790/ssbu-recomp/scripts/install.py)); CI takes them from a sparse checkout of eden.

### Libraries the installer or CI downloads

None of these is in the repository. Their own licenses apply when you obtain, link or distribute them.

| Dependency | License | Used for | How it's obtained |
| :--- | :--- | :--- | :--- |
| [Dear ImGui](https://github.com/ocornut/imgui) | MIT | The settings menu | v1.91.9b source archive, pinned by SHA-256 in `ssbu-recomp/scripts/install.py`; cloned at that tag in CI. |
| [SDL3](https://www.libsdl.org/) | zlib | Controllers; the window on Linux and macOS | Windows: SDL3-devel-3.4.18-VC.zip from SDL's releases, pinned by SHA-256. macOS: Homebrew. Linux CI: built from the release-3.4.14 tag. |
| [glslang](https://github.com/KhronosGroup/glslang) | BSD-3-Clause and others, as its `LICENSE.txt` lists | Compiling shaders to SPIR-V | Windows: the glslang 16.6.0 release, pinned by SHA-256. Linux and macOS: system packages. |
| [SPIRV-Tools](https://github.com/KhronosGroup/SPIRV-Tools) | Apache-2.0 | Linked with a static glslang | With glslang. |
| [Vulkan-Headers](https://github.com/KhronosGroup/Vulkan-Headers) | Apache-2.0 (some files Apache-2.0 or MIT, as its `LICENSE.md` says) | Compiling the Vulkan renderer | Windows: the v1.4.329 source archive, pinned by SHA-256 in `ssbu-recomp/scripts/install.py`. CI on Linux and macOS: cloned at the v1.4.351 tag. |
| [libopus](https://opus-codec.org/) | BSD-3-Clause | The game's music: the runtime loads `libopus-0.dll` | Windows: MSYS2's ucrt64 package of Opus 1.6.1, fetched by `ssbu-recomp/scripts/fetch_media.py` with the package and the DLL pinned by SHA-256; the package's `COPYING` is kept beside the DLL as `LICENSE-opus.txt`. Linux and macOS: system packages. |

### FFmpeg

`ssbu-recomp/scripts/fetch_media.py` downloads `ssbu-ffmpeg-8.1.3-lgpl-win64.zip` from ssbu-recomp's `ffmpeg-8.1.3-lgpl` release: the five FFmpeg 8.1.3 DLLs that `ssbu-recomp/runtime/mf_ffmpeg.c` loads when Windows' Media Foundation can't play the game's movies, with FFmpeg's headers and `COPYING.LGPLv2.1`. FFmpeg is licensed under the GNU Lesser General Public License, version 2.1 or later (LGPL-2.1-or-later); this build has no GPL or non-free parts. It was built from FFmpeg's release source with [`ssbu-recomp/scripts/ffmpeg/build_ffmpeg_win.sh`](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/blob/c08daec2ac1f08edd6c269a596e217b4b369a790/ssbu-recomp/scripts/ffmpeg/build_ffmpeg_win.sh). It includes an H.264 decoder, and H.264 is covered by patents in some countries.

### LLVM 9

`ssbu-recomp/scripts/install.py` downloads `llvm-9.0.0-win64-portable.zip` from ssbu-recomp's `llvm-9.0.0-portable` release, pinned by SHA-256: the files of LLVM's official, signed `LLVM-9.0.0-win64.exe`, unchanged, repacked as a zip. LLVM 9 is licensed under the Apache License 2.0 with LLVM Exceptions, with the legacy University of Illinois/NCSA license for its older code.

## Game content and names

The Git source tree contains no Nintendo game binaries, translated game functions, assets, firmware fonts, keys, firmware or personal saves. Each player builds the game on their own PC from their own copy, and game-data archives, firmware fonts, keys and saves stay with the player. Material from the game was stripped from every commit of ssbu-recomp's history when it was imported (three files, and the game's values in an example in its README); [the README](README.md#ssbu-recomp-staged-code) names them.

Super Smash Bros. Ultimate and associated names are the property of their respective owners. OpenSmash-Ultimate is an independent project and is not affiliated with Nintendo.
