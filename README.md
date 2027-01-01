<p align="center">
  <img src="tools/ps5/launcher/branding/icon0.png" width="144" alt="SmashStation Ultimate icon">
</p>

<h1 align="center">SmashStation Ultimate (SSU)</h1>

<p align="center"><strong>V1.0.9</strong> · A PS5 recompiler for the Nintendo Switch version of <em>Super Smash Bros. Ultimate</em>.</p>

SmashStation Ultimate brings [OpenSmash-Ultimate](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate) to PlayStation 5. Open SSU from Home to build the game from your own backup and 13.0.5 update. The PS5 compiles the game and saves the result. After that, the same tile starts the game.

<p align="center">
  <a href="https://github.com/geeohgeesus/SmashStation-Ultimate/releases/tag/v1.0.9"><strong>SSU 1.0.9 release</strong></a> ·
  <a href="#install-and-play">Install and play</a> ·
  <a href="#controls">Controls</a> ·
  <a href="#debug-menu">Debug menu</a> ·
  <a href="#online">Online</a> ·
  <a href="#mods">Mods and compatibility</a> ·
  <a href="#performance-and-known-issues">Performance</a> ·
  <a href="#report-a-bug">Report a bug</a> ·
  <a href="#credits-and-license">Credits</a>
</p>

## What's new in 1.0.9

**Online play is back.** SSU fixes the OpenSmash version error that could leave **Online** unresponsive after sign-in. **Local Wireless** opens the OpenSmash sign-in page when needed and lists compatible rooms over the internet.

**Only seeing yourself online?** On your PS5, open **Settings → Online**. Once connected, check the **Now** row for your active netplay version. Version **2** is the default. Updates keep your saved choice.

**Playing with friends?** Make sure your region and netplay version match your friends’ settings. To host, choose **Local Wireless → Create a Room**. To join, open **Local Wireless → Rooms List** and select your friend’s room. [See the online guide](#online).

**Startup is easier to follow.** An animated loading screen stays visible while SSU hands off to the game. If a match freezes, include `freeze.log` when available with your [bug report](#report-a-bug).

[1.0.9 release notes](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/tag/v1.0.9) · [Update an existing installation](#update-an-existing-installation) · [Troubleshoot first setup](#if-setup-cannot-verify-the-update)

## What you need

| Requirement | Details |
| --- | --- |
| Console | A PS5 that can launch folder-based homebrew. Gameplay for 1.0.8 was tested on a **base PS5 running 13.60**. See [PS5 Pro results for 1.0.5](#average-gameplay-fps). |
| Required launcher | Run **ShadowMount** to register the Home tile and mount the app. See [ShadowMountPlus](https://github.com/drakmor/ShadowMountPlus). |
| Player | Open **Assets** on the [SSU 1.0.9 release page](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/tag/v1.0.9) for `PPSA96505.zip` and its checksum, `SHA256SUMS.txt`. |
| Game | Your own extracted **`.xci`** game card backup and **one 13.0.5 update `.nsp`**. A 13.0.4 backup works with the separate 13.0.5 update. Keep the program and original metadata inside the update package. SSU reads either `.cnmt.xml` or embedded `.cnmt.nca` metadata. |
| Encrypted files | Your own Switch’s **`prod.keys`** if the game, update or DLC is encrypted. Extracting a ZIP or 7z archive can still leave encrypted game files inside. |
| Optional DLC | Extracted packages (`.nsp` or `.nsz`), ZIP archives or 7z archives. |
| Online and mods | An internet connection for OpenSmash services and GameBanana downloads. Online play requires an OpenSmash account. |

The download contains the PS5 app and build tools. You supply the game, update, DLC and any required keys. Keep these files private.

## Install and play

### Update an existing installation

1. Close SSU from PS5 Home. Open the [1.0.9 release page](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/tag/v1.0.9), expand **Assets** and download `PPSA96505.zip`. Extract it once.
2. **Merge** the contents of the extracted `PPSA96505` folder into `/data/homebrew/PPSA96505/`. Overwrite matching app files. Keep your game files, DLC, keys and everything under `/data/opensmash/`, including saves, settings, mods and the compiled game.
3. Launch SSU from the same Home tile. SSU reuses compatible builds from 1.0.7 and 1.0.8. Keep the app open while it checks your files and prepares any changed mods or plugins.

Your existing DLC can stay beside `eboot.bin`. Use the included `dlc/` folder for new packs and keep just one copy of each file.

### New installation

1. Start **ShadowMount**. Open the [1.0.9 release page](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/tag/v1.0.9), expand **Assets** and download `PPSA96505.zip`. Extract it once. The ZIP already contains the `PPSA96505` folder.
2. Open that folder and find **`eboot.bin`**. Put your extracted `.xci`, the extracted 13.0.5 update `.nsp` and any required `prod.keys` **right beside it**. Drop optional DLC into the included **`dlc/`** folder. Keep all the app files from the ZIP.
3. Copy the whole **`PPSA96505`** folder to **`/data/homebrew/`** on the PS5. If the app is already there, copy only your own files into `/data/homebrew/PPSA96505/`.
4. Open **SmashStation Ultimate** from Home. SSU checks the update, scans the supplied DLC and starts compiling automatically. Leave the app open through the final link and verification. The game starts automatically when the build passes.

**Example folder layout** (game filenames can vary)

```text
/data/homebrew/PPSA96505/
├── eboot.bin
├── Smash Ultimate.xci
├── Smash Ultimate Update 13.0.5.nsp
├── dlc/                          (included)
│   ├── SSU - DLC.txt
│   └── Fighter Pack 01.nsp        (example)
├── SSU Log/                      (created at launch)
├── prod.keys                     (required for encrypted files)
└── …other files from the SSU ZIP
```

**Keep the backup, update, DLC and keys in place after setup.** SSU reads them again when it starts. Keep the original extensions. Spaces, symbols, accented letters and non-Latin filenames are supported. Avoid a second nested `PPSA96505` folder.

SSU scans for `.nsp` and `.nsz` packages beside the app and inside `dlc/`, including subfolders. A ZIP or 7z can contain several packages in folders. Extract password-protected archives, archives inside other archives, packages larger than 384 MiB and any archive that reports an oversized block. Move the original archive out of the app folder after extraction. SSU selects the newest version of each matching add-on. If a scan fails, it preserves the last complete list and records the error in `launch.log`.

### First build

Allow **about an hour** for the first build on a base PS5. The time varies with your console and files. Later launches reuse the verified build.

The PS5 compiles the main program, two SDK modules and 98 fighter and shared modules. **Game module 27 of 98** means the 27th module is starting. The function percentage tracks the current module and resets for the next one. SSU prepares several fighters in parallel and uses the next one that’s ready. A large shared module can take several minutes. Leave SSU open while it links, saves and verifies the game.

<details>
<summary>Resuming a build, updating SSU or fixing missing files</summary>

- If setup stops, open the same tile with the same files. SSU rechecks completed batches and resumes compatible work. It stores the build in `/data/opensmash/console/13.0.5/`.
- If the game or update is missing, check for an extra folder, an archive that still needs extracting or more than one 13.0.5 update. If setup asks for keys, check the exact filename `prod.keys`, including hidden extensions. Keep the metadata inside the original update package. Press **X** to rescan from setup or close and reopen the app.
- Keep `/data/opensmash/` in place when updating SSU. Game saves live under `/data/opensmash/build/save/`. If a build fails, [copy the logs](#report-a-bug) before reopening the app.

</details>

### If setup cannot verify the update

Keep the `.xci` and the 13.0.5 `.nsp` beside `eboot.bin`. SSU checks the contents. Spaces, brackets, version labels and non-English names are fine. A file ending in `.nsp.zip` still needs extraction. Wait for any file transfer to finish.

| Setup message | What to check |
| --- | --- |
| Update older or newer than 13.0.5, or for a different game | Check the original update. A name such as `[v2031616]` alone cannot verify it. |
| Update metadata or program missing | Use a complete copy of the original update. Leave the files inside the NSP. |
| Cannot open update metadata | Check that the transfer completed and your own `prod.keys` is readable beside `eboot.bin`. |
| Multiple update entries | Keep one complete 13.0.5 update beside the app. Move extra copies outside the SSU folder. |
| Compressed update program | Use an uncompressed update NSP. Compressed DLC is supported separately. |

Press **X** to rescan. If the same message returns, include the **Update check** line from [`launch.log`](#report-a-bug) in the report. Keep game files and keys private.

## Controls

By default, **○ selects** and **× goes back**. To swap them, hold **L1** and click the **touchpad**, then use **L1 / R1** to open **Experimental**. Turn on **Cross to select**. Close SSU from PS5 Home and reopen it. **× now selects** and **○ goes back** in game menus, Settings and the mod browser.

The change leaves attacks, specials, custom bindings and in-match pause controls alone. Setup still uses **×** to rescan. The table below shows the default layout.

| Where | DualSense | Action |
| --- | --- | --- |
| Setup | X | Rescan after correcting a missing file |
| Game menus, settings and mods | D-pad or left stick | Move the selection |
| Game menus, settings and mods | Circle / X | Select / go back with the default layout |
| Settings | L1 / R1 | Change tabs |
| Settings | D-pad left / right | Change a value |
| Mod browser | Triangle / Square | Search / switch between GameBanana and Installed |
| GameBanana | L1 / R1 | Previous / next page |
| Mod file list | Square | Read the author’s description. |
| Mod file list | Triangle | Read warnings for the highlighted file, when available. |
| Description or warnings | L1 / R1, then X | Turn pages and return to the selected file. |
| Mod download | X | Cancel and return to the file list |
| Installed mods | D-pad left / right | Previous / next page |

## Debug menu

All three shortcuts open the **same in-game Settings menu**. Click the touchpad down on the same controller. A swipe won’t open it.

| Shortcut | Where it opens |
| --- | --- |
| Hold **L1** and click the **touchpad** | **Debug**, the quickest route to the fighter unlock |
| Hold **R1** and click the **touchpad** | **Controllers**, for player assignments, button mapping, sticks and rumble |
| Hold **Options + touchpad** together for about one second | **Settings**, on the current tab |

Use **L1 / R1** to move between **Controllers**, **Online**, **Game**, **Lobby**, **Mods**, **Experimental** and **Debug**. The panel explains the selected option. A gold marker means the change takes effect on the next launch.

**Unlock all base fighters** is optional. Once a save exists, open **Debug**, highlight the action and press **Select** (Circle by default). It unlocks the base challengers and Mii fighter types on the active save. SSU backs up the existing roster before applying the change. DLC fighters still require their own packages. Leave this setting alone to unlock fighters by playing.

### FPS counter

Hold **R1** and click the **touchpad**. Use **L1 / R1** to reach **Game**, then turn on **FPS counter**. The top-left display shows frames presented over the last second. Taller bars mean longer gaps between frames. The counter works on both console models.

## Online

Choose **Online** or **Local Wireless** on the game’s main menu. SSU uses the same OpenSmash account and lobby service as the PC release. An existing valid session goes straight through. If you’re signed out, the game opens the [OpenSmash account page](https://account.opensmashultimate.com/). Let the verification check finish before entering your details. Complete sign-in and return to the game.

- **Battle Arenas** opens the arena list. Each player needs a separate account.
- **Local Wireless → Rooms List** shows compatible OpenSmash rooms in your lobby over the internet. Choose **Create a Room** to host. To play with friends, set the same region and netplay version. For a private lobby, select **Settings → Online → Play online in → Private lobby** and use the same code, then close and reopen SSU.
- **Settings → Online → Netplay version** defaults to **2**, the standard OpenSmash setting. Updates keep your saved choice. **Now** shows the active version once you join the lobby. Version 3 has a separate room browser and its own rooms. If you see few players, check that everyone uses the same region and version. Close SSU from PS5 Home and reopen it after changing versions.
- **Settings → Online** saves your lobby, private code and region for the next launch. The regular and plugin players share those settings. Sign-out takes effect on the next launch.

### Playing with the same mods

PS5 and PC use the same OpenSmash rooms and mod matching rules. This includes compatible movesets, added fighters and extra stage slots.

1. Install the **same downloads** as the other players. Match their enabled mods, variants and load order, including reskins. Leave **ARCropolis code patches** on **Auto** unless a mod requires another setting. The active patch state must match.
2. Close SSU from PS5 Home and reopen it. PC players should also restart after changes. **Settings → Mods → Running now** shows what the current session is using. Changes for the next launch leave the current online session unchanged.
3. With netplay version 3, use **Settings → Lobby → Rooms** to check for missing or different mods. On version 2, compare your active mods with the host. A costume-only install can differ from a full plugin install. Compare file IDs if the names look identical. OpenSmash uses file paths and sizes for matching, so different releases of the same size can look alike.

OpenSmash [excludes desktop libraries from mod matching](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/blob/v0.6.4/runtime/net_relay.c#L1966-L1998). SSU skips `.dll`, `.so` and `.dylib` files in mixed packs and keeps compatible resources and Switch plugins. A PC-only extension that changes gameplay can still cause a desync. When available, use the same compatible `.nro` as the other players.

If a plugin fails to build, check `SSU Log/launch.log`. SSU keeps the regular player available for local play while you repair the installation. The launcher only advertises a mod selection it can load.

For an unmodded room, choose **Vanilla** in [Manage mod library](#manage-mod-library), set code patches to **Auto** or **Off** and restart. OpenSmash runs these services independently of Nintendo Switch Online and PlayStation Network.

## Mods

### Mod compatibility

**Check the file you choose.** A single GameBanana page can offer both a costume and a version with custom moves. The browser lists files for other platforms too.

| Mod type | Support in 1.0.9 |
| --- | --- |
| Skins, costumes and portraits | Compatible replacements use the fighter and color listed by the author. A mod marked **Costume only** changes the appearance and leaves the original moveset in place. |
| Effects, UI, sound and music | SSU can replace existing resources. Some costume-specific effects require [One Slot Effects](#plugin-support). |
| Stage replacements | Select the **original stage tile**. For example, [Mushroom Kingdom (Super Mario Bros. 3)](https://gamebanana.com/mods/482508) uses the Mushroom Kingdom tile. |
| Extra stage slots | **Experimental.** Compatible packs can add their own tile to Stage Select. See [added stages](#added-stages). |
| Parameter edits | SSU reads compatible `config_param.toml` overrides and PRC patches. A pack that also needs custom code may work only in part. |
| Fighters and custom movesets | SSU builds compatible Skyline plugins on the console. See [plugin support](#plugin-support) and [tested mod examples](#tested-mod-examples). |
| HewDraw Remix (HDR) | An experimental installer and dedicated play modes are available in [Manage mod library](#manage-mod-library). |
| Other Switch plugins | You can install additional compatible `.nro` plugins. Some plugins require features or dependencies that SSU lacks. |

For **online play**, see [playing with the same mods](#playing-with-the-same-mods).

### Character select layouts

SSU sizes the character select screen (CSS) for supported roster changes, including packs that replace the full roster. An enabled custom layout takes priority. Use one layout at a time.

A preset can display names or blank slots for missing fighters. Install the corresponding fighters and any separate portraits or announcer files the author specifies. Check the author’s warnings before using Random or Squad Strike.

### Added stages

Choose the **added slot** download in **Installed** and select **Enable**. Close SSU from PS5 Home and reopen it. SSU prepares the stage files using the existing base build. You can use an added stage without installing a fighter mod.

- **Missing tile after updating?** Disable and re-enable the pack, apply the changes and restart SSU.
- **Tested on PS5.** [Granny’s House](https://gamebanana.com/mods/739916) (Celeste Prologue, file `1915315`) appeared as a separate tile in Stage Select and loaded for a local match.
- **Pack requirements.** SSU checks the stage entries, selection images and resource mappings for Normal, Battlefield and Ω forms. Packs with missing files, conflicting IDs or unsupported database fields may fail to enable.
- **Going online?** Enable the same stage pack and variants as the other players, then restart.

### Installing mods

The browser accepts ZIP, 7z and single-file RAR archives, including RAR5. SSU refreshes file details when you open a mod. **Newest** marks the latest active upload when dates are available. Archived files are hidden. Check the author's file descriptions when a page offers multiple versions, such as a costume and an Echo fighter.

Select the **GameBanana** shopping bag beside **Online** on the main menu. It replaces the Nintendo eShop shortcut and opens a grid of mod previews. **Settings → Mods** opens the same library.

**Filter the grid with R3 → Categories.** Choose **All**, **Plugins**, **Characters & Skins**, **Movesets & Gameplay**, **Stages**, **Music Packs**, **UI & CSS** or another category. Search within that category with **Triangle**. The same filters are available in **Installed**.

**Read the details under the downloads.** Press **Left / Right** to scroll. Requirements, compatibility notes and warnings change with the highlighted file. Press **Triangle** to expand a warning. Check the author’s instructions for anything listed only in images or comments.

- **Already built in SSU** means the relevant support is included. No separate loader download is needed.
- **Download** installs a supported requirement and returns to the mod page. Enable separately installed mods in **Installed**.
- **External** means SSU has no verified installer for that requirement. Check the author’s instructions before continuing.

1. Select a mod with **Circle**, then highlight the file that matches the desired variant. Press **Square** to read the description when available and **X** to return.
2. Choose a file and confirm. SSU checks the completed download, unpacks it and adds it to **Installed** with the new mod switched **off**. Press **X** during the download to cancel.
3. From the grid, press **Square** to open **Installed**, select the mod and choose **Enable**. Review any conflict warning. For a costume, choose the fighter and color listed by the author. Slot `c00` is the first color and `c01` is the second. Different fighters can use the same slot number.
4. If **Mod folders** appears, review the selected variants and add-ons. SSU starts with OpenSmash’s defaults. Press **Circle** to toggle a folder, then choose **Enable selected**. Press **X** to cancel.
5. **Installed** saves the selected mod directly. To change several mods together, use the switches in **Settings → Mods**. Each change shows **Pending**. Choose **Apply changes** or leave the tab to save them together. Switch a mod back to undo one edit or choose **Discard changes** to undo them all.
6. If SSU says **Next launch**, finish the match, close SSU from Home and reopen it. Check **Settings → Mods → Running now** to confirm which mods loaded.

**Interrupted download?** Choose **Resume download** to keep the parts already received. If a plugin dependency fails, choose **Retry support files** to keep the downloaded mod. Both options apply while the installer is open. Cancelling or closing SSU discards the unfinished install.

**Installed** counts downloads. **On** counts mods selected for the next launch. **Running now** shows what the current game has loaded. Leave **ARCropolis code patches** on **Auto** for extra costume slots when playing with mods.

### Check which mods loaded

Open a mod in **Installed** to see its status. **Loaded** means the current session is using the mod. **Starts after restart**, **Changes after restart** and **Off after restart** describe the next launch. For **Partly loaded**, **Skipped** or **Failed**, read the reason on the mod page before trying again.

SSU reuses unchanged resource packs and compatible compiled modules. A new moveset, changed plugin or different load order can still require a rebuild. Let **Apply changes** finish before closing SSU.

### Importing and deleting mods

Start SSU once to create `/data/opensmash/ultimate/mods/`. Use **Regular** play mode to edit installed mods.

1. Copy the contents of an existing `ultimate/mods/` folder into that directory. Each mod gets its own folder, such as `ultimate/mods/My costume/fighter/`. ZIP, 7z and single-file RAR packs can go there too. For a standalone plugin, copy its `.nro` file directly into `ultimate/mods/`.
2. After the transfer finishes, open **Settings → Mods → Manage mod library → Import FTP mods**. Select a mod or choose **Import all new mods**. SSU checks the files, asks before installing plugins and stores a separate copy. Leave room for that copy.
3. Enable the imported mods in **Settings → Mods** and choose **Apply changes**. Restart if prompted. Import skips names that already have a library copy.

To remove a mod, open **GameBanana**, press **Square** for **Installed**, select the mod and choose **Delete → Delete installed copy**. SSU disables the mod and removes it from the library. Files still in use are removed on restart. The original FTP files stay in place. To replace an import with a newer copy of the same name, delete the installed copy first and import again after any requested restart.

### Manage mod library

Open **Installed** and press **Options** for **Mod tools**, or use **Settings → Mods → Manage mod library → Mod tools and load order**. Choose **Regular** to edit the main selection.

- **Check for updates and conflicts** compares enabled folders and checks GameBanana for updates. Review variants and missing requirements before downloading. **Check conflicts offline** works without a connection.
- **Auto-sort enabled mods** puts known requirements before the mods that use them. Review the proposed moves and choose **Save order** to accept. The same mods and variants stay enabled. Review any remaining conflicts and restart SSU.
- **Manual load order** lets you choose which folder takes priority. Identical files can be shared. When two folders supply different versions of the same replacement, the last folder wins. Sorting cannot combine two incompatible rosters or movesets.
- **Check for updates** in Manage mod library keeps the previous download and matches selected folders by name when possible. Shared lists that specify a file ID or checksum still require an exact match.
- **Export OpenSmash list** writes a JSON file under `/data/opensmash/marketplace/lists/`. Place a list from another player there and choose **Import OpenSmash list**. The list contains names, download IDs and selections. It contains no mod data. Missing downloads come from GameBanana. SSU reports any unmatched folders.
- **Play mode** offers Regular, Vanilla, HDR and Combined. Vanilla remembers your regular selection. HDR runs HewDraw Remix on its own. Combined loads it first, then your regular mods. Restart SSU after a mode change.

**HewDraw Remix (HDR)** is experimental. The installer downloads [v0.50.12](https://github.com/HDR-Development/HDR-Releases/releases/tag/v0.50.12), the release [pinned by OpenSmash](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/blob/v0.6.3/tools/hdr_pin.json). Allow space for a 1.4 GB download, unpacked files and compilation. **HDR Quickplay** uses the community lobby code for your region in HDR mode. You can switch that off. A private room keeps its own code.

### Plugin support

Some mods include one or more `.nro` files that run third-party code. **Only install plugins from authors you trust.** SSU checks the archive, verifies the selected plugin files before compilation and retrieves four shared dependencies. These checks cannot guarantee that a plugin will work.

| Dependency | What SSU uses it for |
| --- | --- |
| NRO Hook | Lets plugins respond when the game loads a module. |
| One Slot Effects | Applies effects to individual costume slots. |
| Smashline | Runs custom fighter and attack scripts. |
| The CSK Collection | OpenSmash handles character and layout registration. SSU also reads compatible stage and series entries from a mod’s `database/*.json` files. |

The browser can also install supported versions of [Stage Config](https://github.com/ThatNintendoNerd/stage_config), [Param Hook](https://github.com/ultimate-research/params-hook-plugin), [Spicy Spirits](https://github.com/CSharpM7/libspicy_spirits) and [ImGui Smash](https://github.com/Coolsonickirby/imgui-smash) from a mod’s requirements. These optional plugins are downloaded separately. The **Plugins** category shows GameBanana listings, including plugins that may need additional support.

SSU recognizes the [two releases below](#tested-mod-examples) by their archive and plugin checksums. Other compatible plugins use the **Install full mod** option. Choose **Install costume only** when available if you want just the appearance.

Some plugins register file changes or character data on their first launch. Reopen SSU once after registration to apply those changes. If you change the active plugins or their folder order, SSU checks the new set before reusing any file changes.

### Tested mod examples

| GameBanana mod | Tested download | What to expect |
| --- | --- | --- |
| [Ultimate Shadow the Hedgehog](https://gamebanana.com/mods/425829) | **Echo Fighter Version** (file `1181016`) | Shadow gets his own selectable fighter portrait. The smaller Sonic c07 download changes Sonic’s eighth costume. |
| [Blue Metal Luigi](https://gamebanana.com/mods/748285) | File `1911601` | The author's attack script can freeze opponents. Try Luigi’s second color first. |

**Using a separate Shadow moveset?** Some packs add their own fighter and can register the same slot as the Echo Fighter version. Start with one version enabled. Check the author’s instructions before combining them.

### Installing a mod with custom code

1. Disable any older costume-only or local-rule copy, close SSU from Home and reopen it. Select the download and choose **Install full mod** or **Install original plugin** when prompted.
2. After SSU verifies the support files, choose **Enable** in **Installed**, close SSU and reopen it.
3. Allow several minutes for the PS5 to build a separate player for mods with custom code. It reuses your existing fighter libraries. If a new portrait is missing after the first launch, reopen SSU once more to apply the roster entries.
4. For online play, check **Running now** and [match the other players’ selections](#playing-with-the-same-mods).

## Performance and known issues

### Average gameplay FPS

**Base PS5 · Firmware 13.60 · Eight fighters · 25 mods enabled**

| SSU version | Average FPS | Lowest one-second FPS |
| --- | ---: | ---: |
| 1.0.7 | 58.10 | 33.7 |
| **1.0.8** | **59.73** | **50.7** |

**Huge shout out to [@DrFedarov](https://github.com/DrFedarov) for tracking down and fixing a source of stutter in busy fights!** His 1.0.8 fix in [PR #9](https://github.com/geeohgeesus/SmashStation-Ultimate/pull/9) lets SSU reuse memory for game tasks, so the CPU spends less time allocating and freeing it during a match.

Each average covers gameplay across three matches, excluding menus and loading screens. Results can vary with the stage, fighters and mods.

**Earlier endurance tests**

SSU 1.0.5 ran for **over 14 hours on PS5 Pro** and **over 8 hours on base PS5** without a crash, freeze or restart. Each match ran on one stage with eight CPU fighters.

| Console | Firmware | Continuous gameplay | Average FPS |
| --- | --- | ---: | ---: |
| Base PS5 | 13.60 | 8h 42m | **54.89** |
| PS5 Pro | 14.42 | 14h 36m 39s | **57.67** |

Each average covers the full gameplay time shown, excluding menus and stage loading.

SSU targets **60 FPS**. Stage layout, fighter count, mods and shaders encountered for the first time can all affect performance.

### Known issues

| Area | PS5 testing |
| --- | --- |
| Frame pacing | Short dips can still occur during busy matches, stage entry or new effects. Include the fighter lineup and stage when reporting a slowdown. |
| Update detection | [#8](https://github.com/geeohgeesus/SmashStation-Ultimate/issues/8) reported repeated update prompts on a PS5 Slim. SSU now reads embedded update metadata. If setup stops again, check the [setup message](#if-setup-cannot-verify-the-update). |
| Modded matches | [#7](https://github.com/geeohgeesus/SmashStation-Ultimate/issues/7) reported a match stuck loading with custom fighters. Loading and plugin fixes were tested with 25 mods. Other combinations can still conflict. |
| Startup | [#4](https://github.com/geeohgeesus/SmashStation-Ultimate/issues/4) reported a memory setup failure after a successful build on 1.0.4. If **Player memory permission denied** appears, keep the build and include the **Player loader** lines from `launch.log` in the report. |
| Relaunch | [#6](https://github.com/geeohgeesus/SmashStation-Ultimate/issues/6) reported a mid-match crash followed by repeated startup crashes on 1.0.5. Recovery has changed in 1.0.6. The cause of the original crash is still under investigation. |
| Title screen | An earlier base PS5 test stopped during the intro. The next launch reached a match. If this happens, [save the logs](#report-a-bug) before retrying. |
| Graphics | Some stages and effects can appear late. A costume-specific projectile tint can still show part of the original effect. |
| Online | PS5 uses delay-based netplay. Check [mod selections](#playing-with-the-same-mods) if a room reports a mismatch. |
| Mods | A successful download confirms the archive passed the installer checks. Individual costumes, effects and dependencies still vary by mod. |

### Untested

Testing has yet to cover eight physical controllers, all firmware versions, HDR gameplay and every combination of stages, fighters, DLC and mods.

## Report a bug

[Open a bug report](https://github.com/geeohgeesus/SmashStation-Ultimate/issues/new?template=bug_report.yml). Include your SSU version, PS5 model and firmware, what you last saw and the steps to reproduce it. For a mod issue, say whether it came from GameBanana or FTP. Include the listing and file ID when available, selected folders and whether you installed the plugin or only the costume. Mention the fighter, color or stage you selected.

Open `/data/homebrew/PPSA96505/SSU Log/` beside `eboot.bin` in your PS5 file manager or FTP client. SSU 1.0.6 and later keep the prior run under `previous/`. If the game has already reopened once, look there. Copy the relevant logs before a second restart. On older versions, copy them before reopening.

Look for **Filtered diagnostics** at the top of `launch.log`. These logs keep DLC names, public GameBanana IDs, timing, memory setup results and crash details. They omit controller user IDs, account details, IP addresses and local folder paths. Check any custom DLC names before posting. Logs created by older builds may still contain personal information.

| Problem | Log |
| --- | --- |
| Setup, game build, DLC detection, mod install or launch | `launch.log`. For an update prompt, include the **Update check** line and the on-screen message. |
| Intro crash, in-game crash, freeze, graphics or performance | `player.log` and any relevant lines from `player-stdout.log` |
| Match freezes while the picture or sound continues | Include `freeze.log` if present, the stage, the fighters and the round number. |
| Crash in 1.0.6 or later | Match the run number in `launch.log` to `faults.log` and `last-crash.txt` or `last-stopped.txt`, when present. Include the final status lines and the console error message. |

If the app folder is read-only, check `/data/SSU Log/`. Versions through 1.0.4 wrote logs under `/data/opensmash/`. Keep that folder for your saves and compiled game.

Attach only the relevant, redacted excerpt. Remove player names, email addresses, file paths that identify you, network addresses, session details and keys. Never upload your game, DLC, `prod.keys`, save, account folder or compiled game files.

## Credits and license

**Huge thanks to [@Denkishi](https://github.com/Denkishi), [@SNO2207](https://github.com/SNO2207) and the entire [OpenSmash-Ultimate team](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/graphs/contributors).** Their work on [ssbu-recomp](https://github.com/Denkishi/ssbu-recomp) and WindowSmash made this port possible. SSU builds on [OpenSmash-Ultimate v0.6.0](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/tree/c08daec2ac1f08edd6c269a596e217b4b369a790), including its ARM64 translator, runtime, graphics and audio systems, controller settings, mod support and online services.

**Special thanks to [GameBanana](https://gamebanana.com/games/6498), its team and the mod creators.** GameBanana hosts the catalog, previews and downloads that make the in-game browser possible. The creators do the work behind every costume, effect and other submission. Their credits appear in the browser, and their downloads remain on GameBanana.

Thanks to ThatNintendoNerd for [Stage Config](https://github.com/ThatNintendoNerd/stage_config), ultimate-research for [Param Hook](https://github.com/ultimate-research/params-hook-plugin), CSharpM7 for [Spicy Spirits](https://github.com/CSharpM7/libspicy_spirits) and Coolsonickirby for [ImGui Smash](https://github.com/Coolsonickirby/imgui-smash). SSU downloads these [optional plugins](#plugin-support) separately when selected.

Thanks to the creators of the [tested mods](#tested-mod-examples) and the teams behind [NRO Hook](https://github.com/ultimate-research/nro-hook-plugin), [One Slot Effects](https://gamebanana.com/mods/549058), [Smashline](https://github.com/HDR-Development/smashline) and [The CSK Collection](https://gamebanana.com/mods/499008).

SSU adds the on-console compiler and resume path, PS5 display and audio integration, DualSense shortcuts, save-aware roster unlock, in-game account sign-in and the controller-driven GameBanana browser. The PS5 build also includes its own Home artwork, startup screen, settings layout and adjustments for loading custom costumes.

| Contributors | What SSU uses |
| --- | --- |
| [@geeohgeesus](https://github.com/geeohgeesus) · [BRPS64](https://github.com/geeohgeesus/BRPS64) | PS5 port and integration. BRPS64 supplies the embedded Python toolchain, compiler support and game-library loader. Its display and audio work informed the PS5 output paths. |
| [@DrFedarov](https://github.com/DrFedarov) | [PS5 fiber stack reuse](https://github.com/geeohgeesus/SmashStation-Ultimate/pull/9) to reduce CPU spikes during fights in SSU 1.0.8. |
| [FontTools contributors](https://github.com/fonttools/fonttools) | SSU’s [font generator](tools/ps5/prompt_font.py) uses FontTools to build the original DualSense button symbols. SSU draws the [controller diagram](runtime/ps5/controller_help.h) in the game. |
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
