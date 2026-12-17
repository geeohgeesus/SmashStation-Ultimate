# Building the SmashStation Ultimate player

For the installable app, see [Install and play](../README.md#install-and-play). This guide covers rebuilding the PS5 player from source. The console compiles each player's copy of the game on first launch.

## Host and dependencies

Use an x86-64 Linux system or WSL2 with a Linux filesystem and Python 3.12. The embedded interpreter requires matching bytecode.

1. Check out [BRPS64](https://github.com/geeohgeesus/BRPS64) beside this repository. Follow its [build guide](https://github.com/geeohgeesus/BRPS64/blob/main/BUILD-ON-WSL.md) to prepare the [PS5 kit](https://github.com/Cloudiny/dkb-ps5-recomp/releases/tag/ps5-kit-v1), patched CPython 3.12.8 source and the staged console SDK. Stop once `.deps/console-sdk` is ready. SSU uses BRPS64's library loader and toolchain.
2. Check the [compiler dependency manifest](https://github.com/geeohgeesus/BRPS64/blob/main/config/console-sdk.json). The target SDK provides `native-compile-link.o` (Clang and LLD 21.1.8), `libpython3.12.a`, the glslang libraries and their headers. The release build used prepared target libraries. A full rebuild of LLVM from pristine sources has not been tested here.
3. The launcher build fetches [libarchive 3.8.11](https://github.com/libarchive/libarchive/releases/tag/v3.8.11) and checks its SHA-256 before building the two RAR readers. To build offline, put the original `libarchive-3.8.11.tar.xz` in `~/.cache/ssu-sources/` or set `SSU_SOURCE_CACHE` to the directory containing that archive.
4. From the SSU repository root, prepare the host environment. On Ubuntu, install the packages below in addition to the BRPS64 prerequisites.

```sh
sudo apt-get install python3.12-venv clang build-essential fonts-dejavu-core
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export BRPS64="$(realpath ../BRPS64)"
export KIT="$BRPS64/.deps/ps5-kit"
export SDK="$BRPS64/.deps/console-sdk"
export CPY="$BRPS64/.deps/cpython-src"
export PYTHONPATH="$PWD/tools:$PWD/tools/ps5:$PWD/tools/ps5/launcher"
```

The kit root must contain `kit/kit.json` and `tools/bin/llvm-nm`. Adjust the paths above for a different checkout layout.

## Build and verify

Use an empty output directory. The command generates the interface object from the runtime, freezes the launcher's Python modules and packages the PS5 app, compiler, open fonts, artwork and notices.

```sh
out="$PWD/build/ssu-v1"
python tools/ps5/build_launcher.py --kit "$KIT" \
  --python-sdk "$SDK" --python-source "$CPY" \
  --console-runtime "$BRPS64" --out "$out"
"$KIT/tools/bin/llvm-nm" --defined-only "$out/launcher.elf" \
  | awk '{print $3}' > "$out/ssu-mod-symbols.txt"
python -IS tools/ps5/verify_mod_bundle.py "$out"
```

Only `$out/PPSA96505/` belongs in the player ZIP. The files one level up are developer intermediates. Build the release from the clean output folder. An installed copy can contain private files, game data or generated code and must stay on the player's system.

## Run the port tests

From the same environment, run the test set below. The tests use synthetic fixtures. The cross-compiler tests need the PS5 kit. A hardware play test is still needed for the controller, video output, online services and game compatibility.

```sh
export OPENSMASH_PS5_KIT="$KIT"
export PYTHONPATH="$PWD/tests:$PYTHONPATH"
python -m unittest \
  test_ps5_cache_compat test_ps5_link_window test_ps5_services test_ps5_mod_params \
  test_ps5_launcher test_ps5_fighter_outline test_ps5_game_card test_ps5_revisions \
  test_mod_switch.Headers test_ps5_full_program test_ps5_unit_queue \
  test_ps5_standalone test_gpu_hotpaths test_ps5_texture_samples \
  test_ps5_skyline test_ps5_net_mods test_ps5_stages
cc -std=c11 -Wall -Werror tests/test_stage_routes.c -o "$out/test_stage_routes"
"$out/test_stage_routes"
```

## Added stages

For local play, `tools/stage_mods.py` parses compatible CSK stage definitions. The mod installer validates the clone and resource entries, applies stage and series rows to the overlay, and writes the three form mappings to `stages.bin` in the same mod set. Each record maps a UI stage and a stage place to resource hashes. The PS5 loader checks the active set before reading the file. SSU keeps added slots out of online sessions.

On hardware, check the `[stages]` messages in `player.log`. Registration confirms that the runtime read the mappings. Test the added tile in each form, then choose the original stage in the same form and confirm the original resources return. Also try a replacement-only pack and check that it uses its existing tile.

## Local plugin builds

The launcher embeds OpenSmash’s 13.0.5 hook and patch lists from `tools/skyline_seed/`. No downloaded plugins or game images belong in the package. The in-game installer verifies each supported archive and its original plugin. It retrieves the four pinned dependencies into `/data/opensmash/marketplace/skyline/plugins/` and checks the final modules again before compiling. Use the same download again to repair missing dependencies.

The local plugin build lives under `/data/opensmash/console/13.0.5/player/skyline/`. OpenSmash registers the mod's character and layout through its native CSK API. The next launch applies those entries to the active mod set. The Switch CSK module stays in the verified link layout but its desktop file callbacks do not run. Plugin sessions stay local. The regular game remains available when the plugins are disabled.

## Console build and resume

The first launch validates the supplied update, prepares three program images, translates and compiles the program and all 98 stock fighter and shared modules, then links the local player. SSU checks the saved files before writing the completion record. A later launch checks the build identity, roster count and output hashes before reusing that player.

For a bug report, follow the [log and privacy instructions](../README.md#report-a-bug). See the [third-party notices](../NOTICE.md) for component credits and licensing.
