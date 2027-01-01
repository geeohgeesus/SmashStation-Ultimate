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
SSU_MATCH_WATCH=1 python tools/ps5/build_launcher.py --kit "$KIT" \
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
export OPENSMASH_TEST_PS5_KIT="$KIT"
export PYTHONPATH="$PWD/tests:$PYTHONPATH"
python -m unittest \
  test_ps5_cache_compat test_ps5_link_window test_ps5_services test_ps5_mod_params \
  test_ps5_prompts test_ps5_update_detection \
  test_ps5_launcher test_ps5_fighter_outline test_ps5_game_card test_ps5_revisions \
  test_mod_switch.Headers test_ps5_full_program test_ps5_unit_queue \
  test_ps5_standalone test_gpu_hotpaths test_ps5_texture_samples \
  test_ps5_skyline test_ps5_wireless test_ps5_startup_wait test_ps5_net_mods test_ps5_pacing test_ps5_stages test_ps5_library \
  test_ps5_recovery test_ps5_build_output test_ps5_roster_layout test_ps5_stage_pack
cc -std=c11 -Wall -Werror tests/test_stage_routes.c -o "$out/test_stage_routes"
"$out/test_stage_routes"
cc -std=c11 -Wall -Wextra -Werror tests/test_csk_roster.c -o "$out/test_csk_roster"
"$out/test_csk_roster"
```

## DualSense menu controls

The player embeds `runtime/ps5/dualsense.ttf`. To rebuild the original symbols, run `python tools/ps5/prompt_font.py` with fontTools installed. A normal build uses the checked-in font. The two stock connection icons use the drawing code in `runtime/ps5/controller_help.h`.

**Experimental → Cross to select** saves `ps5_cross_select` for the next launch. The active setting stays fixed for the session so the game font and navigation change together. This option changes menu input from a DualSense. Physical button labels in the Controls editor stay fixed. Match input, including in-match pause controls, retains the player's bindings.

For a hardware check, try each layout after closing SSU from PS5 Home and reopening it. Test both controllers in Settings, the mod browser, fighter selection, a match and the results screen. Hold the selection button through the transition into a fight and check for an unintended move. Repeat with a custom layout.

## Match timing and mod builds

Online and offline matches use the same stage and battle frame timing. Network synchronization still uses the game clock. PS5 uses delay-based netplay. The renderer can show a full-size colour pass from the current frame while a few effects finish compiling. Normally it needs 15 completed draws for each pending draw. After a held frame it can accept three completed draws per pending draw if at least 64 draws completed. A partial frame can show some effects late.

During a fight the display can wait up to 2 ms for a frame the game has already started. The wait comes out of the existing readiness budget. The renderer also prioritizes up to 128 recent compute pipelines in the menu and reserves 8 MiB of cache queue space for compute data and warm-up records. These changes can help repeat matches. A shader encountered for the first time may still stall.

For a before-and-after test, use the same stage, fighters and mods. Compare the first and second match. In `SSU Log/player.log`, `Stage graphics` reports frames presented and held, longest hold and presentation gap, partial frames, recoveries and missing composites. Compare these separately from `Fight pauses`, `Fight refreshes` and the counts of prepared shaders used in play.

When building a different plugin selection the compiler can reuse matching units from the stock build. It verifies the compiler identity, generated input and compiled object before reusing a unit. The initial stock build still has to compile. The plugin build identity changed in 1.0.5, so the first launch with plugins may take longer.

Overlapping roster entries now apply fields in registration order, including partial updates. The older Freeze Ball resource pack can run alongside unrelated plugins. If the original Freeze Ball plugin is active it takes precedence. Only the actual mod files and OpenSmash patch setting contribute to matchmaking. A resource-only copy and a copy containing a plugin have different file lists.

## Activating and extracting mods

Use the switches in **Settings → Mods** to change several mods at once. Choose folders for packs with multiple variants. **Pending** marks unsaved changes. Switch a mod back to undo one edit or choose **Discard changes** to restore all saved switches. Choose **Apply changes** or leave the tab to save the selection together. A failed build keeps the edits available for correction and the previous selection active. The **Enable** and **Disable** buttons on an **Installed** card save that mod directly. Reopen SSU for changes that require a restart.

The PS5 writes changed resources consecutively in the new overlay. References to unchanged game data use the existing layer map. This removes seeks across gaps between files while preserving the offsets that the game reads. A running match continues to use its mounted files.

The installer groups interleaved download chunks into writes of up to 2 MiB. Each of three connections can buffer one block. If that allocation fails, the installer writes chunks directly. The full file must still pass verification before extraction.

RAR and ZIP packs with at least 8 MiB of selected contents use a writer thread with a 4 MiB queue. The decoder can keep running during a disk write. Small packs and systems without an available worker use the serial writer. The 7z reader follows archive order so a selected plugin can share the cached solid block with the files around it.

The unpacking bar shows decoded megabytes. The installer waits for the writer to close every file before registering the pack. `SSU Log/launch.log` reports manifest checks, user selection and extraction separately. The extraction rate uses uncompressed bytes. The logged write wait measures the time the decoder spent waiting on the output queue and final close.

## Mod downloads and match startup

**Files & requirements** reads the requirements listed by the mod author. The original download stays visible while you page through required, recommended and optional items. A linked mod with multiple files opens a file chooser. SSU checks the submission and game IDs and applies the usual download checks and plugin prompts. Support files are checked against the versions bundled in the SSU release manifest. Some external tools and version-specific requirements need separate attention.

The browser refreshes file details when a mod is opened. It excludes archived files, sorts current uploads by upload date and file ID, and puts files marked outdated by the author last. When the author marks a whole submission obsolete, SSU displays the author's notice and excludes it from update suggestions. Enable ordinary mods separately in **Installed**. The updater compares the installed file and variant before offering replacements. An unavailable download leaves the installed files intact.

**Mod warnings** appear in red on the details page and before installation. Highlight a file and press **Triangle** to read its notices. **L1 / R1** change pages. **Back** returns to the same file. **Square** shows the full description. SSU reads GameBanana flags and looks for warning text in the listing and download notes. Check the original listing for instructions that appear only in images, links or comments.

**Character select layouts** arrange slots for fighters installed separately. A preset can reserve empty slots for missing fighters. Check its notices before using Random. SSU sizes the grid from the active roster when no layout is selected. A separate layout takes priority.

On the first offline launch with an older active stage or roster pack, SSU checks whether to rebuild the layout. A new stage texture without a suitable reference gets texture flags. The loader also corrects affected entries in older selections in memory, leaving the original mod files intact. The packer gives shared stage imports their own reserved records when possible and keeps extended folders contiguous. Before publishing the selection, SSU reads back direct stage replacements and additions. Regional overrides and merge patches have separate processing. A failed check leaves the previous selection in place.

Hold **R1** and click the **touchpad**, then use **L1 / R1** to select **Game → FPS counter**. The counter shows successful Vulkan presentations over the last second. Taller bars show longer gaps. The game frame count in `player.log` can stay still while the mod browser is drawing.

`Stage FPS low` covers startup. Each `Fight FPS low` gives the lowest rolling one-second rate observed since the last report during combat. Both use completed frame presentations even with the counter hidden. The first interval across a phase change is excluded. A phase needs one full second of samples to report a low.

GameBanana file servers that confirm exact byte ranges can send archives of at least 8 MiB in three parts. SSU falls back to one stream if the server ignores ranges. Transfer speed depends on the host. The download screen shows MB/s and `SSU Log/launch.log` records transfer, verification and unpack times separately.

* **Resume download** keeps completed ranges in the open installer after repeated interruptions. SSU checks the complete archive before opening it.
* **Retry support files** keeps the verified mod and extracted files while retrying missing plugin dependencies.
* Cancelling discards the staged install. These choices apply to the current attempt and do not restore downloads from earlier versions or after a restart.

The PS5 reuses a 256 KiB buffer for graphics command lists. Larger lists still use a temporary allocation and every list gets a fresh checked copy. The bounded shader cache writer queues optional writes until combat ends or the player closes the game. For a graphics command job lasting at least 50 ms, `Longest command` reports the longest job in that interval, including its thread CPU time and waits on the renderer lock and graphics fences. These measurements can overlap.

## Frame timing

`Same command` gives more detail for the job in `Longest command`. Draw time includes texture conversion. Compute time includes the wait for the compiler. `Fight refreshes` distinguishes an empty queue from a queued picture that was still drawing at the deadline. Counts accumulate over each reporting interval. These measurements help distinguish recurring stalls from first-use costs.

During a fight, the normal status report in `SSU Log/player.log` includes a `Fight pauses` line if a measured interval reaches 50 ms. Each pair gives the count and longest interval in milliseconds since the previous report. The three measurements cover the time between game frame ends, the duration of individual graphics command jobs and the time between successful Vulkan presentations. A single pause can affect several measurements. An interval shows where the delay was observed and by itself cannot establish what caused it.

The PS5 clock releases a late tick immediately and spaces the following tick from the recovery point. Intentional network delays still apply. The queue waits reuse up to 64 native conditions. Additional concurrent waiters use temporary conditions until the burst clears.

## Added stages

`tools/stage_mods.py` parses compatible CSK stage definitions. The mod installer validates the clone and resource entries, applies stage and series rows to the overlay, and writes the three form mappings to `stages.bin` in the same mod set. Each record maps a UI stage and a stage place to resource hashes. The PS5 loader checks the active set before reading the file. Online sessions use the installed stage folders for OpenSmash matching.

On hardware, check the `[stages]` messages in `player.log`. Registration confirms that the runtime read the mappings. Test the added tile in each form, then choose the original stage in the same form and confirm the original resources return. Also try a replacement-only pack and check that it uses its existing tile.

## Plugin builds and cross-platform play

Local Wireless uses the OpenSmash room service and account prompt. Match the region and netplay version on each console, then use **Create a Room** and **Rooms List** in the game. The standard lobby uses version 2. A previously saved version 3 preference still selects its separate lobby.

The desktop reference for this comparison is [OpenSmash v0.6.4](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/tree/7ddc7d110e2f418abd320f94665fa43af32fc99d). On Linux, set `SSU_OPENSMASH_SOURCE` to the absolute path of an unmodified checkout before running the tests above. The network tests compile the reference directly from that checkout and compare its JOIN mod bytes and Battle Arena key against the SSU code. With the variable unset the tests compare the two paths in the local tree.

With the reference checkout present, two additional tests run the desktop and SSU relay clients in separate processes on loopback. Each takes a turn hosting. Both ends must exchange game datagrams in a room with no mods and a room with matching synthetic packs and a desktop-only library. Changing a shared resource size, removing a plugin or toggling patches on one side must produce the usual mod mismatch.

| Check | Expected result |
|---|---|
| Desktop libraries appear only on PC | Mixed packs keep their original folder names. The shared files produce identical JOIN data and arena keys. Windows extension behavior still needs a separate gameplay check. |
| Two folders include the same plugin build | Both folders count online. The first folder owns the plugin's position and the last copy supplies its contents. All copies undergo local verification. |
| A player disables and re-enables a pack | The original load order and conflict winner survive. Changing the order deliberately changes which files win. |
| A folder has only metadata | Its named entry survives with a zero sum. Missing folders or failed reads still stop the selection from being advertised. |
| Public, private, custom, host and offline settings | Both players read the same writable configuration. HDR selects protocol 2 for the session without changing the saved protocol, private code or custom destination. |

The comparison uses synthetic files and local clients. Desktop Windows extensions require a console implementation of their functionality. PS5 uses delay-based play and native CSK registration. A first-run roster entry can require a restart before the fighter is available.

The launcher embeds OpenSmash’s 13.0.5 hook and patch lists from `tools/skyline_seed/`. No downloaded plugins or game images belong in the package. The in-game installer verifies each supported archive and its original plugin. It retrieves the four pinned dependencies into `/data/opensmash/marketplace/skyline/plugins/` and checks the final modules again before compiling. Use the same download again to repair missing dependencies.

The plugin build lives under `/data/opensmash/console/13.0.5/player/skyline/`. OpenSmash registers the mod's character and layout through its native CSK API. The next launch applies those entries to the active mod set. The Switch CSK module stays in the verified link layout but its desktop file callbacks do not run. The regular game remains available when the plugins are disabled.

The installer keeps the OpenSmash folder names and relative paths used for matchmaking. When a pack contains multiple choices, folders that share at least half of their resource paths with one previously selected folder start disabled. The user can change these defaults. The player links the four dependencies followed by the active plugins in mod and file order. The current linked table has room for 60 additional modules. Compilation and run-time compatibility vary by mod.

The launcher prepares the player before online setup. It checks the active folders, plugins, stage routes and roster against the applied files, then supplies the original mod paths, sizes and active patch setting to the OpenSmash relay. Console build IDs, plugin digests and generated tables stay local. If the build fails, the launcher logs the problem and offers local recovery. Test cross-play with identical downloads and variants on both devices. Check a mismatched variant and a mismatched patch setting as well.

### Testing mod profiles

1. On one console, select a pack with two variants and a separate replacement. Change their order, inspect **File conflicts** and export the list. Import it on the other console and compare names, enabled variants and order.
2. Launch a plugin that registers file changes. Check the registration count in `launch.log` and reopen SSU. Check that its change appears exactly once. Change the active pack and check that the previous output is gone.
3. With the same mods on desktop and PS5, verify the lobby, play through a fight and confirm the result on both screens. Repeat with a different variant to check that OpenSmash reports the difference.
4. Choose HDR. Check the package version, motion report, stage settings and first fight. Compare the regional queue with OpenSmash. Then test Combined with a cosmetic pack. Return to Regular and check that the original variants and order are restored.

The HDR installer uses the pinned release and verifies its size and SHA-256 before unpacking it. Stage helper modules are separate from the mod folders advertised to the lobby. The linked registry keeps the four dependencies in fixed positions. In HDR mode the runtime starts NRO Hook, Smashline and the HDR modules, with native ARCropolis support. An additional plugin image can span several 16 MiB slots up to the current 64 MiB working limit.

## Console build and resume

The first launch validates the supplied update, prepares three program images, translates and compiles the program and all 98 stock fighter and shared modules, then links the local player. SSU checks the saved files before writing the completion record. A later launch checks the build identity, roster count and output hashes before reusing that player.

When a plugin or stage build lacks a numbered unit or intermediate link file, SSU also looks in the stock cache for that module. It checks the generated source or ordered link inputs, compiler compatibility and object checksum before reuse. Changed units compile into the selected variant's own folder. This saves work when changing player variants on a console that already has a stock build. A first installation with an empty cache still compiles from scratch.

When the game requests a stock module, the PS5 loader validates its build ID, layout and relocation records, then fills the player's final buffer directly. This avoids several temporary copies during startup. The launcher test compares the result with OpenSmash's Python builder on generated modules. The compiler, stock player, fighter and console build IDs match 1.0.4. SSU reuses a valid stock build. Plugin builds have a separate ID.

For update detection, match the on-screen prompt with the `Update check` entry in `launch.log`. Setup, compilation and game mounting use the same selection rules. SSU checks the XML record first and reads the embedded patch metadata when necessary. The required Smash 13.0.5 program must be present. The filename and package size cannot verify the revision.

For a crash, check `PPSA96505/SSU Log/` or the fallback `/data/SSU Log/`. SSU 1.0.6 and later rotate the three session logs to `previous/` on launch. Match the run number to `faults.log` and the latest detailed report when available. If a signal occurred during shutdown, check `last-stopped.txt` for the original error. A hard stop can leave only the last completed milestone. In `launch.log`, compare module initialization, save recovery, DLC names and counts, heap use and periodic rendering statistics. Check `player.log` for frame timing and `player-stdout.log` for runtime events. Include whether the failure followed compilation or reused a saved build.

If the player fails to start after the build has finished, include the **Player loader** lines in `launch.log`. Supported memory setup calls report the step and numeric result. A refusal leaves the saved build in place.

Only the new sessions marked **Filtered diagnostics** use the restricted logger. Earlier logs remain unchanged. Check user-chosen DLC names for personal information before sharing any files.

The launcher and player both scan optional DLC. Test loose packages, a deflated ZIP and a solid 7z, including subfolders and Unicode filenames. Check the package counts and final add-on count in `PPSA96505/SSU Log/launch.log`. A damaged archive should leave the last complete add-on list intact. Keep the base game and update extracted for direct reads.

For a bug report, follow the [log and privacy instructions](../README.md#report-a-bug). See the [third-party notices](../NOTICE.md) for component credits and licensing.
