<p align="center">
  <img src="tools/ps5/launcher/branding/icon0.png" width="144" alt="SmashStation Ultimate icon">
</p>

<h1 align="center">SmashStation Ultimate (SSU)</h1>

<p align="center"><strong>V1.0.4</strong> · A PS5 recompiler for the Nintendo Switch version of <em>Super Smash Bros. Ultimate</em>.</p>

SmashStation Ultimate brings [OpenSmash-Ultimate](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate) to PlayStation 5. Put your own game backup and 13.0.5 update in the app folder and open **SmashStation Ultimate** from Home. The PS5 builds the game, prepares the fighter roster and saves the result. After that, the same tile starts the game. The entire build runs on the console.

<p align="center">
  <a href="https://github.com/geeohgeesus/SmashStation-Ultimate/releases/latest"><strong>Downloads</strong></a> ·
  <a href="#install-and-play">Install and play</a> ·
  <a href="#controls">Controls</a> ·
  <a href="#debug-menu">Debug menu</a> ·
  <a href="#online">Online</a> ·
  <a href="#mods">Mods and compatibility</a> ·
  <a href="#performance-and-known-issues">Performance</a> ·
  <a href="#report-a-bug">Report a bug</a> ·
  <a href="#credits-and-license">Credits</a>
</p>

## What you need

| Requirement | Details |
| --- | --- |
| Console | A PS5 that can launch folder-based homebrew. Test system — base PS5, firmware **13.60**. |
| Required launcher | **ShadowMount** must be running to register the Home tile and mount the app. [ShadowMountPlus](https://github.com/drakmor/ShadowMountPlus) |
| Player | [PPSA96505.zip](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/latest/download/PPSA96505.zip) · [SHA256SUMS.txt](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/latest/download/SHA256SUMS.txt) |
| Game | Your own extracted **`.xci`** game card backup and **one 13.0.5 update `.nsp`**. A 13.0.4 backup works with the separate 13.0.5 update. SSU targets 13.0.5 only. The update package must include its original `.cnmt.xml` metadata and program. SSU reads both inside the NSP. |
| Encrypted files | Your own Switch’s **`prod.keys`** if the game, update or DLC is encrypted. Extracting a ZIP or 7z archive can still leave encrypted game files inside. |
| Optional DLC | Your own extracted DLC packages, one `.nsp` per file. |
| Online and mods | An internet connection for OpenSmash services and GameBanana downloads. Online play requires an OpenSmash account. |

The download contains the PS5 app and build tools. You supply the game, update, DLC and any required keys. Keep these files private.

## Install and play

**Updating from 1.0.0 through 1.0.3?** Close SSU from PS5 Home, extract [PPSA96505.zip](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/download/v1.0.4/PPSA96505.zip) and copy `eboot.bin`, `opensmash-player.a` and `sce_sys/param.json` into the same locations in your existing `PPSA96505` folder. Keep your game files and `/data/opensmash/` in place. SSU reuses a valid compiled game.

### New installation

1. Start **ShadowMount**. Extract **`PPSA96505.zip`** once. The ZIP already contains the `PPSA96505` folder.
2. Open that folder and find **`eboot.bin`**. Put your extracted `.xci`, 13.0.5 update `.nsp`, individual DLC `.nsp` files and any required `prod.keys` **right beside it**. Keep all the app files from the ZIP.
3. Copy the whole **`PPSA96505`** folder to **`/data/homebrew/`** on the PS5. If the app is already there, copy only your own files into `/data/homebrew/PPSA96505/`.
4. Open **SmashStation Ultimate** from Home. SSU checks the update, scans the supplied DLC and starts compiling automatically. Leave the app open through the final link and verification. The game starts automatically when the build passes.

**Example folder layout** (game filenames can vary)

```text
/data/homebrew/PPSA96505/
├── eboot.bin
├── Smash Ultimate.xci
├── Smash Ultimate Update 13.0.5.nsp
├── Fighter Pack 01.nsp           (optional)
├── Fighter Pack 02.nsp           (optional)
├── prod.keys                     (required for encrypted files)
└── …other files from the SSU ZIP
```

**Keep the backup, update, DLC and keys in place after setup.** SSU reads them again when it starts. It also scans an optional `dlc/` folder inside `PPSA96505`. Only use one copy of each file. Avoid a second nested `PPSA96505` folder.

### First build

Allow **about an hour** for the first build on a base PS5. Testing took roughly 54 minutes of active build time across several runs that resumed saved work. The time for an uninterrupted build with all the latest changes has yet to be measured. Later launches reuse the verified build.

The PS5 compiles the main program, two SDK modules and 98 fighter and shared modules. **Game module 27 of 98** means the 27th module is starting. The function percentage tracks the current module and resets for the next one. SSU prepares several fighters in parallel and uses the next one that’s ready. A large shared module can take several minutes. Leave SSU open while it links, saves and verifies the game.

<details>
<summary>Resuming a build, updating SSU or fixing missing files</summary>

- If setup stops, open the same tile with the same files. SSU rechecks completed batches and resumes compatible work. It stores the build in `/data/opensmash/console/13.0.5/`.
- If the game or update is missing, check for an extra folder, an archive that still needs extracting or more than one 13.0.5 update. If setup asks for keys, check the exact filename `prod.keys`, including hidden extensions. Keep the metadata inside the original update package. Press **X** to rescan from setup or close and reopen the app.
- To update SSU, close it and copy the new app files over the existing folder. Preserve your personal files and `/data/opensmash/`. Game saves live under `/data/opensmash/build/save/`.

</details>

## Controls

| Where | DualSense | Action |
| --- | --- | --- |
| Setup | X | Rescan after correcting a missing file |
| Game menus, settings and mods | D-pad or left stick | Move the selection |
| Game menus, settings and mods | Circle / X | Select / go back with the default layout |
| Settings | L1 / R1 | Change tabs |
| Settings | D-pad left / right | Change a value |
| Mod browser | Triangle / Square | Search / switch between GameBanana and Installed |
| GameBanana | L1 / R1 | Previous / next page |
| Mod file list | Square | Read the author's description. Use L1 / R1 to turn pages and X to return. |
| Mod download | X | Cancel and return to the file list |

## Debug menu

All three shortcuts open the **same in-game Settings menu**. Click the touchpad down on the same controller. A swipe won’t open it.

| Shortcut | Where it opens |
| --- | --- |
| Hold **L1** and click the **touchpad** | **Debug**, the quickest route to the fighter unlock |
| Hold **R1** and click the **touchpad** | **Controllers**, for player assignments, button mapping, sticks and rumble |
| Hold **Options + touchpad** together for about one second | **Settings**, on the current tab |

Use **L1 / R1** to move between **Controllers**, **Online**, **Game**, **Lobby**, **Mods**, **Experimental** and **Debug**. The panel explains the selected option. A gold marker means the change takes effect on the next launch.

**Unlock all base fighters** is optional. Once a save exists, open **Debug**, highlight the action and press **Circle**. It unlocks the base challengers and Mii fighter types on the active save. SSU backs up the existing roster before applying the change. DLC fighters still require their own packages. Leave this setting alone to unlock fighters by playing.

## Online

Choose **Online** on the game’s main menu. SSU uses the same OpenSmash account and lobby service as the PC release. An existing valid session goes straight through. If you’re signed out, the game opens the [OpenSmash account page](https://account.opensmashultimate.com/). Let the verification check finish before entering your details. Complete sign-in and return to the game.

- **Battle Arenas** opens the arena list. A private PS5-to-PC 1v1 worked in testing. Each player needs a separate account.
- **Local Wireless** also shows rooms through OpenSmash. The PS5 test confirmed room discovery.
- **Settings → Online** has account controls, regional lobby information and sign-out. Sign-out takes effect on the next launch.

### Playing with the same mods

These steps apply to [compatible resource mods](#mod-compatibility). **Added stage slots and mods that run custom code stay local**, even when everyone has the same files.

1. Both players should install the **same files** and enable the same mods, including reskins. Leave **ARCropolis code patches** on **Auto** on both systems unless a mod requires another setting. The active patch state must match.
2. Close SSU from PS5 Home and reopen it. PC players should also restart after changes. **Settings → Mods → Running now** shows what the current session is using. Changes for the next launch leave the current online session unchanged.
3. Check **Settings → Lobby → Rooms** for missing or different mods. A costume-only install can differ from a PC install with the full plugin. If a mod uses an SSU-only gameplay rule or SSU cannot verify its files, the session stays local.

For an unmodded room, disable all mods, set code patches to **Auto** or **Off**, then restart. OpenSmash runs these services independently of Nintendo Switch Online and PlayStation Network.

## Mods

### Mod compatibility

**Check the file you choose.** A single GameBanana page can offer both a costume and a version with custom moves. The browser lists files for other platforms too.

| Mod type | What works in v1.0.4 |
| --- | --- |
| Skins, costumes and portraits | Compatible replacements use the fighter and color listed by the author. A mod marked **Costume only** changes the appearance and leaves the original moveset in place. |
| Effects, UI, sound and music | SSU can replace existing resources. Some costume-specific effects require [One Slot Effects](#plugin-support-for-local-play). |
| Stage replacements | Select the **original stage tile**. For example, [Mushroom Kingdom (Super Mario Bros. 3)](https://gamebanana.com/mods/482508) uses the Mushroom Kingdom tile. |
| Extra stage slots | **Experimental, local play only.** Compatible packs can add their own tile to Stage Select. See [added stages](#added-stages). |
| Parameter edits | SSU reads compatible `config_param.toml` overrides and PRC patches. A pack that also needs custom code may work only in part. |
| Fighters and custom movesets | **Local play only** for mods that run custom code. See [plugin support](#plugin-support-for-local-play) and [tested mod examples](#tested-mod-examples). |
| Other Switch plugins and overhauls | Unrecognized `.nro` files and full overhauls such as HDR are unsupported in v1.0.4. |

**Online play** requires matching enabled resource mods and active patch settings. Disable local-only mods and restart before joining a room. See [playing with the same mods](#playing-with-the-same-mods).

### Added stages

Enable the **added slot** download in **Installed**, close SSU from PS5 Home and reopen it. Allow time for SSU to update the mod files and prepare the local player. You can use an added stage without installing a fighter mod. Keep your existing compiled game.

- **Already enabled in 1.0.3?** SSU checks for skipped stage entries on the next local launch. If the tile is still missing, disable and re-enable the mod, then restart SSU.
- **Tested on PS5.** [Granny’s House](https://gamebanana.com/mods/739916) (Celeste Prologue, file `1915315`) appeared as a separate tile in Stage Select. We played a local match on it.
- **Pack requirements.** SSU checks the stage entries, selection images and resource mappings for Normal, Battlefield and Ω forms. Packs with missing files, conflicting IDs or unsupported database fields may fail to enable.
- **Going online?** Disable added stages and other local-only mods, then restart SSU. A stage replacement that uses an existing tile follows the regular resource matching rules.

### Installing mods

The browser accepts ZIP, 7z and single-file RAR archives, including RAR5. Check the author’s slot and dependency notes before downloading.

Select the **GameBanana** shopping bag beside **Online** on the main menu. It replaces the Nintendo eShop shortcut and opens a grid of mod previews. **Settings → Mods** opens the same library.

1. Browse the picture grid or press **Triangle** to search. Select a mod with **Circle** to see its files. When a description is available, press **Square** to read it and **X** to return to your selected file.
2. Choose a file and confirm. Press **X** during the download to cancel. A stalled transfer may take until the current network read returns. SSU removes the partial file. Completed downloads are checked, unpacked and added to **Installed** with the new mod switched **off**.
3. From the grid, press **Square** to open **Installed**, select the mod and choose **Enable**. For a costume, select the fighter and color listed by the author. Slot `c00` is the first color, `c01` the second.
4. If SSU says **Next launch**, finish the match, close the app from Home and reopen it. To undo the change, choose **Disable** in the same library. Mods marked **Enable for local play** must be disabled before playing online.

If a download stalls, SSU waits up to 30 seconds for more data. If it times out, note the percentage, dismiss the message and select the same file to retry. SSU checks the expected size and checksum before unpacking.

**Installed** counts downloads. **On** counts mods selected for the next launch. **Running now** shows what the current game has loaded. Leave **ARCropolis code patches** on **Auto** for extra costume slots when playing with mods.

### Plugin support for local play

Some mods include a `plugin.nro` file that runs custom code. When you install a supported version, SSU automatically downloads and verifies four shared dependencies.

| Dependency | What SSU uses it for |
| --- | --- |
| NRO Hook | Lets plugins respond when the game loads a module. |
| One Slot Effects | Applies effects to individual costume slots. |
| Smashline | Runs custom fighter and attack scripts. |
| The CSK Collection | OpenSmash handles character and layout registration. SSU also reads compatible stage and series entries from a mod’s `database/*.json` files. |

**Version limits.** SSU checks both the download and the mod’s `plugin.nro` against a [list of verified versions](tools/ps5/launcher/mod_compat.py). In v1.0.4, only the two files below pass those checks for custom code. Resource-only mods and added stage packs without custom code do not need to be on that list.

### Tested mod examples

| GameBanana mod | Tested download | What to expect |
| --- | --- | --- |
| [Ultimate Shadow the Hedgehog](https://gamebanana.com/mods/425829) | **Echo Fighter Version** (file `1181016`) | Shadow gets his own selectable fighter portrait. The smaller Sonic c07 download changes Sonic’s eighth costume. |
| [Blue Metal Luigi](https://gamebanana.com/mods/748285) | File `1911601` | The author's attack script can freeze opponents. Try Luigi’s second color first. |

### Installing a mod with custom code

1. Disable any older costume-only or local-rule copy, close SSU from Home and reopen it. Select the tested download and choose **Install original plugin** when prompted.
2. After SSU verifies the support files, choose **Enable** in **Installed**, close SSU and reopen it.
3. Allow several minutes for the PS5 to build a separate player for mods with custom code. It reuses your existing fighter libraries. If a new portrait is missing after the first launch, reopen SSU once more to apply the roster entries.
4. To play online, disable mods that run custom code and added stage slots, then restart SSU. Matching resource mods still work under the [online rules](#playing-with-the-same-mods).

## Performance and known issues

These results cover development builds on a base PS5 running firmware 13.60.

| Area | PS5 testing |
| --- | --- |
| Local play | Two DualSense controllers worked together. Eight-fighter matches with CPU opponents also ran. |
| Frame rate | SSU targets 60 fps. On Big Battlefield, active gameplay averaged 60 fps in a 1v1, 59.9 with four fighters and 48.1 with eight. These are single local matches with CPU opponents. Large fights, interactive stages and first-time effects can still stutter. |
| Loading | Large modules can appear idle during the build. Custom costumes and mod file checks can also pause the game briefly. |
| Graphics | Some stages and effects can appear late. A costume-specific projectile tint can still show part of the original effect. |
| Online | Sign-in, room discovery and an unmodded private PS5-to-PC match were tested. Version 1.0.2 passed local relay tests for matching mods and refusal of different mods or patch settings. A live modded PS5-to-PC match still needs confirmation. |
| Mods | A successful download confirms the archive passed the installer checks. Individual costumes, effects and dependencies still vary by mod. |

### Untested

The hardware tests do not cover every mode, stage, character combination or DLC package. Eight physical controllers, every online matchmaking mode, other firmware versions and PS5 Pro have not been verified.

## Report a bug

[Open a bug report](https://github.com/geeohgeesus/SmashStation-Ultimate/issues/new?template=bug_report.yml). Include your SSU version, PS5 model and firmware, the last thing on screen and steps to reproduce it. For a mod issue, include the GameBanana link, file ID or filename, and whether you chose **Install original plugin** or **Costume only**. Mention the fighter and color or the stage tile you selected.

**Copy the relevant log before reopening SSU.** Each launch replaces the previous logs. Use your PS5 file manager or FTP client to copy the log to a device where you can review it.

| Problem | Log |
| --- | --- |
| Setup, build, DLC detection or launch | `/data/opensmash/launch.log` |
| Game crash, freeze, rendering or in-game settings | `/data/opensmash/player.log` |

Attach only the relevant, redacted excerpt. Remove player names, email addresses, file paths that identify you, network addresses, session details and keys. Never upload your game, DLC, `prod.keys`, save, account folder or compiled game files.

## Credits and license

**Huge thanks to [@Denkishi](https://github.com/Denkishi), [@SNO2207](https://github.com/SNO2207) and the entire [OpenSmash-Ultimate team](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/graphs/contributors).** Their work on [ssbu-recomp](https://github.com/Denkishi/ssbu-recomp) and WindowSmash made this port possible. SSU builds on [OpenSmash-Ultimate v0.6.0](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/tree/c08daec2ac1f08edd6c269a596e217b4b369a790), including its ARM64 translator, runtime, graphics and audio systems, controller settings, mod support and online services.

**Special thanks to [GameBanana](https://gamebanana.com/games/6498), its team and the mod creators.** GameBanana hosts the catalog, previews and downloads that make the in-game browser possible. The creators do the work behind every costume, effect and other submission. Their credits appear in the browser, and their downloads remain on GameBanana.

Thanks to the creators of the [tested mods](#tested-mod-examples) and the teams behind [NRO Hook](https://github.com/ultimate-research/nro-hook-plugin), [One Slot Effects](https://gamebanana.com/mods/549058), [Smashline](https://github.com/HDR-Development/smashline) and [The CSK Collection](https://gamebanana.com/mods/499008).

SSU adds the on-console compiler and resume path, PS5 display and audio integration, DualSense shortcuts, save-aware roster unlock, in-game account sign-in and the controller-driven GameBanana browser. The PS5 build also includes its own Home artwork, startup screen, settings layout and adjustments for loading custom costumes.

| Contributors | What SSU uses |
| --- | --- |
| [@geeohgeesus](https://github.com/geeohgeesus) · [BRPS64](https://github.com/geeohgeesus/BRPS64) | PS5 port and integration. BRPS64 supplies the embedded Python toolchain, compiler support and game-library loader. Its display and audio work informed the PS5 output paths. |
| [@exploitizm](https://github.com/exploitizm), [Pit Stop contributors](https://github.com/exploitizm/mkw-pit-stop/tree/e8981af888beb625ccd93f9aa3b579444aff2521/ps5build) and Adrià ([@adriadam10](https://github.com/adriadam10)) | The in-memory Clang and LLD bridge used to compile and link on PS5. [MIT notice](tools/ps5/launcher/PIT-STOP-LICENSE.txt) |
| [@Cloudiny](https://github.com/Cloudiny) | Packaged the [PS5 build kit](https://github.com/Cloudiny/dkb-ps5-recomp/releases/tag/ps5-kit-v1) used for the toolchain and platform libraries. |
| [@mihawk-99](https://github.com/mihawk-99), BlackBearReloaded and the Mesa contributors | [PS5 Vulkan](https://github.com/mihawk-99/PS5_Vulkan), [PS5 Mesa](https://github.com/mihawk-99/PS5_Mesa), native application startup and [controller support](tools/ps5/launcher/PS5-Controller-MIT.txt). |
| John Törnblom and the [PS5 SDK](https://github.com/ps5-payload-dev/sdk) and [PacBrew](https://github.com/ps5-payload-dev/pacbrew-repo) contributors | The PS5 development environment and platform libraries behind the kit. |
| VoidWhisper and [@drakmor](https://github.com/drakmor) | ShadowMount and [ShadowMountPlus](https://github.com/drakmor/ShadowMountPlus) provide Home registration and folder mounting. |
| [libarchive contributors](https://github.com/libarchive/libarchive), including Tim Kientzle, Andres Mejia and Grzegorz Antoniak | RAR and RAR5 archive readers used by the PS5 mod installer. The source version and checksum are [pinned in the build](tools/ps5/launcher/rar_build.py). |
| [ARCropolis](https://github.com/Raytwo/ARCropolis) contributors and [@TRLLZR](https://github.com/TRLLZR) | The Smash mod ecosystem and conventions supported by OpenSmash. [OpenSmash Mod Manager](https://github.com/TRLLZR/OpenSmash-Mod-Manager) inspired features in the upstream mod tools. |

Additional thanks to the [LLVM](https://llvm.org/), [CPython](https://github.com/python/cpython), [Khronos](https://github.com/KhronosGroup/glslang), [FFmpeg](https://ffmpeg.org/), [WebM](https://www.webmproject.org/), [Opus](https://opus-codec.org/), [7-Zip](https://www.7-zip.org/), [zlib](https://zlib.net/), [Zstandard](https://github.com/facebook/zstd), [stb](https://github.com/nothings/stb) and [Pillow](https://github.com/python-pillow/Pillow) contributors, the Anton authors and the teams behind the [open replacement fonts](third_party/fonts_open/README.md).

[Build the PS5 app](docs/PS5.md) · [Full third-party notices](NOTICE.md) · [GPL-3.0-or-later](LICENSE)

SmashStation Ultimate is an independent community port. *Super Smash Bros. Ultimate* and its characters belong to their respective owners. Nintendo, PlayStation, PS5 and DualSense are trademarks of their respective owners. SSU is unaffiliated with Nintendo and Sony Interactive Entertainment.
