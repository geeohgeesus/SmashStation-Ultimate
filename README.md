<p align="center">
  <img src="tools/ps5/launcher/branding/icon0.png" width="104" alt="SmashStation Ultimate">
</p>

<h1 align="center">SmashStation Ultimate</h1>

<p align="center">
  <strong><a href="https://github.com/geeohgeesus/SmashStation-Ultimate/releases/latest">Get SSU for PS5</a></strong> ·
  <a href="#install-and-play">Install</a> ·
  <a href="#update-an-existing-installation">Update</a> ·
  <a href="#features-and-player-guide">Player guide</a> ·
  <a href="#benchmarks">Benchmarks</a> ·
  <a href="https://github.com/geeohgeesus/SmashStation-Ultimate/releases">Release notes</a>
</p>

**SmashStation Ultimate (SSU)** runs a personal backup of *Super Smash Bros. Ultimate* on PlayStation 5. SSU brings [OpenSmash-Ultimate](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate) to PS5 with local multiplayer, DualSense controls, online rooms and a built-in GameBanana mod browser.

The PS5 compiles the game on first launch. After that, play from the same Home tile. **No game files are included.**

SSU was tested on a **base PS5 running firmware 13.60** and a **PS5 Pro running firmware 14.42**. [See the benchmarks](#benchmarks).

## Gameplay on PS5 Pro

**PS5 Pro · Firmware 14.42 · 1080p at 59.94 fps**

This 28-second clip shows eight CPU fighters in one arena during an overnight stress test. The match ran for an estimated **14 hours**. The counter in the upper left shows the game’s frame rate over the last second.

https://github.com/user-attachments/assets/e4f7050e-3f3f-469a-a6ef-329341306f55

<details>
<summary>Video won’t play? Open the 720p version (H.264)</summary>

https://github.com/user-attachments/assets/c88b2fa3-73bf-4565-9723-e4b5b6094304

</details>

## Features and player guide

| Task | Where to start |
| --- | --- |
| Set up SSU | [What you need](#what-you-need) · [First install](#new-installation) · [Add DLC](#add-dlc) · [Resume a build](#first-build) |
| Play on the couch | [Start a local match](#local-play) · [Assign controllers](#controls) · [Remap buttons](#customize-a-dualsense) |
| Adjust the game | [Open Settings](#debug-menu) · [Use × to select](#use-cross-to-select) · [Unlock fighters](#unlock-all-base-fighters) · [Show FPS](#fps-counter) |
| Play online | [Sign in](#online) · [Host or join a room](#play-with-friends) · [Private lobbies](#private-lobbies) · [Match mods](#playing-with-the-same-mods) |
| Find a mod | [Browse GameBanana](#installing-mods) · [Check compatibility](#mod-compatibility) · [Import via FTP](#importing-and-deleting-mods) · [Install plugins](#plugin-support) |
| Manage installed mods | [See what loaded](#check-which-mods-loaded) · [Fix conflicts and set load order](#manage-mod-library) · [Share a list](#share-a-mod-list) · [Try HDR](#play-modes) |
| Get help | [Setup messages](#if-setup-cannot-verify-the-update) · [Troubleshooting](#troubleshooting) · [Report a bug](#report-a-bug) · [Credits](#credits-and-license) |

For fixes, new features and improvements in each version, see [all SSU releases](https://github.com/geeohgeesus/SmashStation-Ultimate/releases).

<a name="performance-and-known-issues"></a>

## Benchmarks

SSU targets **60 FPS**. These tests measure frames displayed during gameplay, excluding menus and loading screens. Stage, fighter lineup, mods and first-time effects can change the results.

### Overnight gameplay on base PS5 and PS5 Pro

**SSU `1.0.9-test.5` · Regular mode · 25 mods enabled**

Both consoles ran the same mods in the same order with matching patch settings. The player reported using the same custom stage and fighters. Each sample covers one continuous match. Both matches were still running at 10 AM EST on January 1, 2027.

| Measurement | Base PS5 | PS5 Pro |
| --- | ---: | ---: |
| Firmware | 13.60 | 14.42 |
| Recorded gameplay | 8 h 40 m 23 s | 8 h 42 m 27 s |
| Frames displayed | 1,872,725 | 1,880,796 |
| **Average FPS** | **59.98** | **60.00** |
| Lowest one-second FPS | 0.6 | 56.5 |
| Intervals averaging at least 59 FPS | 6,203 of 6,215 (99.81%) | 6,250 of 6,250 (100%) |
| Average FPS after the first minute | 59.99 | 60.00 |
| Lowest one-second FPS after the first minute | 52.6 | 56.5 |

Average FPS is the number of frames displayed divided by elapsed gameplay time, rounded to two decimal places. The full samples include the opening pauses. The Pro averaged 60.00 FPS despite brief dips within the roughly five-second intervals.

The base PS5 recorded the 0.6 FPS minimum during the first 18 seconds of gameplay. The player reported pressing the FPS counter control twice around that time. The logs do not establish the cause. The last two rows start at the first sample after one minute of gameplay.

### Average gameplay FPS

**Base PS5 · Firmware 13.60 · Eight fighters · 25 mods enabled**

Each build ran three matches. The low is the slowest one-second reading during combat.

| SSU build | Average FPS | Lowest one-second FPS |
| --- | ---: | ---: |
| [1.0.7](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/tag/v1.0.7) | 58.10 | 33.7 |
| [1.0.8](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/tag/v1.0.8) | **59.73** | **50.7** |

### PS5 Pro gameplay sample

**PS5 Pro · Firmware 14.42 · 25 mods enabled**

A diagnostic build based on SSU 1.0.8 (`1.0.9-test.1` in the logs) averaged **59.96 FPS** over **2 h 19 m 42 s** of recorded gameplay. The lowest one-second reading, **41.9 FPS**, came in the first minute of the sample.

SSU displayed 502,576 frames during the sample. The log recorded frame counts at roughly five-second intervals. **1,655 of 1,672 intervals (99.0%) averaged at least 59 FPS.** The saved logs cover only part of the [overnight test](#gameplay-on-ps5-pro).

### Endurance tests

**SSU 1.0.5 · Eight CPU fighters · One continuous match per console**

Each match ran on a single stage without a crash, freeze or restart during the time shown.

| Console | Firmware | Time in match | Average FPS |
| --- | --- | ---: | ---: |
| PS5 Pro | 14.42 | 14 h 36 m 39 s | **57.67** |
| Base PS5 | 13.60 | 8 h 42 m | **54.89** |

[Turn on the counter](#fps-counter) to check frame rates during a match.

## What you need

- A PS5 that can launch folder-based homebrew. Start **ShadowMount** to register the Home tile and mount SSU. See [ShadowMountPlus](https://github.com/drakmor/ShadowMountPlus).
- The PS5 app from [the latest release](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/latest). Expand **Assets** and select `PPSA96505.zip`. The optional `SHA256SUMS.txt` file lets you verify the download.
- A personal **`.xci` game backup** and **one complete 13.0.5 update `.nsp`**. A 13.0.4 backup works with the separate 13.0.5 update. Keep the original program and metadata inside the update.
- `prod.keys` from the same Switch used for the backup if the game, update or DLC is encrypted. Extracting a ZIP or 7z can still leave encrypted files inside.

DLC is optional. Online play requires an internet connection and an OpenSmash account. You can play local matches without signing in. GameBanana downloads require internet access.

## Install and play

### New installation

1. Extract `PPSA96505.zip` once. Open the included **PPSA96505** folder and find `eboot.bin`.
2. Place the extracted `.xci`, the 13.0.5 update `.nsp` and any required `prod.keys` **beside `eboot.bin`**. Keep all the app files. Put optional DLC in `dlc/`.
3. Copy the entire **PPSA96505** folder to `/data/homebrew/` on the PS5. If you already have the app, copy the game files into the existing folder.
4. Start ShadowMount and open **SmashStation Ultimate** from Home. SSU checks the update and DLC, builds the game and starts it automatically.

Check the folder depth if setup cannot find a file. There should be only one `PPSA96505` in the path. The example below shows the key files. Filenames may differ.

```text
/data/homebrew/PPSA96505/
├── eboot.bin
├── Smash Ultimate.xci
├── Smash Ultimate Update 13.0.5.nsp
├── prod.keys                     (if required)
├── dlc/
│   └── Fighter Pack 01.nsp       (optional)
├── SSU Log/                      (created at launch)
└── …other files from the SSU package
```

Keep the game, update, DLC and keys in place after setup. SSU checks them again at startup.

### First build

Allow **about an hour on a base PS5**. SSU compiles the main program, two SDK modules and 98 fighter and shared modules. A large module can take several minutes. The percentage resets for each module, so **Game module 27 of 98** means module 27 is starting.

Leave SSU open while it links, saves and verifies the game. The **Loading game** screen stays up while the game initializes. Later launches reuse the verified build.

If the build stops, [save the logs](#report-a-bug) and open the same tile with the same files. SSU checks completed batches and resumes compatible work under `/data/opensmash/console/13.0.5/`.

### Update an existing installation

1. Close SSU from PS5 Home. Open [Releases](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/latest), read the update notes and extract `PPSA96505.zip`.
2. **Merge** the extracted folder’s contents into `/data/homebrew/PPSA96505/`. Overwrite matching app files. Keep the game, update, keys and DLC in place.
3. Keep **`/data/opensmash/`** intact. It contains the compiled game, settings, mods and saves. Saves are under `/data/opensmash/build/save/`.
4. Launch the same tile. Allow the file checks and any changed plugins to finish. SSU reuses a compatible build.

### Add DLC

Put the `.nsp` or `.nsz` packages in `dlc/` and reopen SSU. Subfolders are fine. Existing DLC beside `eboot.bin` can stay there. Keep one copy of each package. SSU selects the newest version of each matching add-on.

<details>
<summary>ZIP and 7z archives, large packs and failed scans</summary>

A ZIP or 7z can contain several DLC packages. Extract password-protected archives, nested archives, packages over 384 MiB and archives that report an oversized block. Move the original archive outside the app folder after extracting it.

If a scan fails, SSU keeps the last complete list. Check `launch.log` for the failed package. DLC fighters need separate packages even if you unlock the base roster.

</details>

### If setup cannot verify the update

Keep the `.xci` and the 13.0.5 `.nsp` beside `eboot.bin`. SSU checks the contents. Spaces, brackets, version labels and non-English names are fine. A file ending in `.nsp.zip` still needs extraction. Wait for any file transfer to finish.

| Setup message | What to check |
| --- | --- |
| Update older or newer than 13.0.5, or for a different game | Check the original update. A name such as `[v2031616]` alone cannot verify it. |
| Update metadata or program missing | Use a complete copy of the original update. Keep the program and original metadata inside the NSP. SSU can read `.cnmt.xml` or embedded `.cnmt.nca` metadata. |
| Cannot open update metadata | Check that the transfer completed and that `prod.keys` is readable beside `eboot.bin`. |
| Multiple update entries | Keep one complete 13.0.5 update beside the app. Move extra copies outside the SSU folder. |
| Compressed update program | Use an uncompressed update NSP. Compressed DLC is supported separately. |

Press **×** to rescan. If the same message returns, include the **Update check** line from [`launch.log`](#report-a-bug) in the report. Keep game files and keys private.

## Local play

For a match on one PS5, choose **Smash** from the game’s main menu. Pick the rules and stage, then join on the fighter selection screen. Use the player panels to add CPU opponents, set their levels and pick their fighters. Confirm when the lineup is ready.

Playing with another controller? Connect it to the PS5 first. If the wrong person is Player 1, use **Switch player** below. For a friend on another system, use [Online or Local Wireless](#online).

## Controls

| Action | DualSense |
| --- | --- |
| Move through menus | D-pad or left stick |
| Select / Back | **○ / ×** by default |
| Open Controllers | Hold **R1** and click the **touchpad** |
| Open Debug | Hold **L1** and click the **touchpad** |
| Open Settings on the current tab | Hold **Options + touchpad** together for about a second |
| Change tabs / adjust a value | **L1 / R1** to switch tabs, **Left / Right** to adjust |
| Rescan files during setup | **×**, even if you changed the menu controls |

Press the touchpad down on the same controller as the shoulder button. Swiping won’t open Settings.

### Customize a DualSense

1. Hold **R1** and click the **touchpad**. Choose **Controllers → Customize controllers** and select the DualSense.
2. Under **Buttons**, select a binding and press the new control. Press **□** on a binding to restore its default.
3. Use **Test inputs** to see what the game receives. If a stick drifts, increase **Sticks → Stick dead zone** a little and test again. **Trigger press point** changes how far you have to press L2 or R2.
4. Open **Rumble** to adjust the strength and use **Test rumble**. **D-pad moves** lets you tap to walk or double-tap to dash. Turning it on replaces D-pad taunts.

With at least two controllers connected, choose **Controllers → Switch player**. Press Select on the controller for Player 1, then Player 2, and continue in order.

### Use Cross to select

Open **Settings → Experimental → Cross to select**, turn it on, then close SSU from PS5 Home and reopen it. **×** now selects and **○** goes back in game menus, Settings and the mod browser. Attacks, specials, custom bindings and in-match pause controls stay the same.

## Debug menu

The shortcuts above open the same Settings panel on different tabs. Look for a **gold mark** beside a setting. It means the change takes effect next launch. Finish the match, close SSU from PS5 Home and reopen it.

### Unlock all base fighters

Once the game has created a save, hold **L1** and click the **touchpad**. Under **Debug**, select **Unlock all base fighters** and follow the prompt. SSU backs up the roster and unlocks the base challengers and Mii fighter types for the active save. DLC fighters still require separate packages. Skip this option to unlock fighters through play.

### Language and sound

On the **Game** tab, change **Interface language** for SSU’s menus and **Game language** for the game itself. Reopen SSU after changing the game language. **Volume** adjusts the game’s overall sound alongside the in-game audio settings.

### FPS counter

Open **Settings → Game → FPS counter**. The top-left number counts frames displayed over the last second. Taller bars mean longer gaps between frames. The [benchmarks](#benchmarks) below measure gameplay over longer runs.

## Online

Choose **Online** or **Local Wireless** from the game’s main menu. Each player needs an [OpenSmash account](https://account.opensmashultimate.com/). If prompted, let the verification check finish, sign in and return to the game. An existing valid session takes you straight through.

**Local Wireless uses OpenSmash rooms over the internet.** You can play with friends on different networks. For a match on a single PS5, use [local play](#local-play).

### Play with friends

1. Open **Settings → Online**. Check **Now** for the connection status and active netplay version. Leave **Netplay version** on **2** for standard rooms.
2. Choose the same **Server region** as the other players. **Auto** picks the lowest ping on each console, so friends in different places can end up in different regions. Pick the same region manually if needed. Reopen SSU after changing region or netplay version.
3. To host, choose **Local Wireless → Create a Room**. To join, choose **Local Wireless → Rooms List** and select the host’s room.
4. For an arena instead, go to **Online → Battle Arenas** and create or find an arena there.

### Private lobbies

In **Settings → Online → Play online in**, choose **Private lobby**. Enter an agreed **Lobby code** using letters and digits without spaces. Close SSU from Home and reopen it. Players who use that code, region and netplay version can now create or find rooms in that lobby. Switch back to the official public lobby and reopen SSU to return to the public list.

<details>
<summary>Server region, input delay, the Lobby tab and experimental netplay</summary>

| Setting | How to use it |
| --- | --- |
| **Online → Now** | Check the live status after signing in. A saved change may still be waiting for a restart. |
| **Play online in** | Select the official lobby or a private lobby. To use a custom server, select that option and enter the address and port under **Server**. Choose **Offline** to turn off netplay. |
| Player nickname | Set the name other players see. Keep personal details out of it. |
| **Input delay** | Start with **Auto**. SSU chooses a delay based on the connection. A lower value responds sooner but can stutter on a slow connection. Changes apply to the next match. |
| **Direct connections** | The official lobby always uses a relay. On a private server, a direct connection can reveal the console’s IP address to other players. |
| **Netplay version 2** | The default. Find rooms in **Local Wireless** or use **Battle Arenas**. HewDraw Remix uses version 2. |
| **Netplay version 3** | Experimental and separate from version 2. Where supported, **Settings → Lobby → Rooms** shows room compatibility. Select a joinable room to put it first in **Local Wireless → Rooms List**, then join it there. For matchmaking, select **Find a match** and follow the host or join prompt. |

PS5 uses delay-based netplay. SSU keeps the saved netplay version across updates. Lobby changes and signing out take effect on the next launch.

</details>

### Playing with the same mods

PS5 and PC players can use the same OpenSmash rooms. If the game reports a mismatch, compare the following with the host.

1. **Downloads and variants.** Use the same mod versions, selected folders, costumes, stage slots, plugins and load order. A skin and a full moveset can share a name. Compare the GameBanana file IDs.
2. **Code patches.** Leave **ARCropolis code patches** on **Auto** unless the mod requires a different setting. The active patch state needs to match.
3. **What actually loaded.** Apply changes, close and reopen SSU, then check **Settings → Mods** for the **running now** count. Open **Installed** to see each mod’s status. With netplay 3, check **Lobby → Rooms** for differences.

For an unmodded match, choose [Vanilla](#play-modes), set code patches to **Auto** or **Off** and restart. SSU saves the Regular mod selection.

<details>
<summary>Matching a PC mod pack or troubleshooting a failed plugin</summary>

OpenSmash [excludes desktop libraries from matching](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/blob/v0.6.4/runtime/net_relay.c#L1966-L1998). SSU skips `.dll`, `.so` and `.dylib` files in mixed packs. Use a compatible `.nro` where available. PC-only gameplay changes can still cause a desync. Matching uses paths and file sizes, so different files of the same size can look identical.

If a plugin fails to build, check `SSU Log/launch.log`. The regular player remains available for local play while you repair the installation.

</details>

## Mods

Choose the **GameBanana** shopping bag beside **Online** on the main menu, or open **Settings → Mods → Browse GameBanana**. Both open the same library. Use **Regular** play mode to edit the selection.

### Installing mods

| In the browser | Control |
| --- | --- |
| Change category | **R3**. Pick **All** to clear a category or **Plugins** to see plugins. |
| Search the current category | **△**. Use Back to clear the search. |
| Switch between GameBanana and Installed | **□** |
| Change pages | **L1 / R1** on GameBanana, **Left / Right** in Installed |
| Read a file’s description or warnings | **□** for the description, **△** for warnings. Use **L1 / R1** to turn pages. |
| Open Mod tools | **Options** in Installed |

1. **Choose the download.** Open a mod and highlight a file. **Newest** marks the latest active upload when the date is available. A costume, moveset and separate fighter can all appear on one page. Check the file description before choosing.
2. **Read the requirements below the files.** Scroll with **Left / Right**. The red warnings and compatibility notes follow the highlighted file. **Already built in SSU** needs no extra download. **Download** installs a supported requirement. **External** means you need to check the author’s instructions. Enable separately installed mods in **Installed**.
3. **Download and enable.** Confirm the file. SSU verifies and unpacks it. New downloads start **off**. Press **□** on the grid, select the mod in **Installed** and choose **Enable**. If **Mod folders** appears, toggle the variants you want and choose **Enable selected**.
4. **Check the result.** Review any [conflicts](#manage-mod-library). If SSU shows **Next launch**, let it finish applying changes, then close and reopen SSU. [Confirm what loaded](#check-which-mods-loaded) before starting a match.

The browser accepts ZIP, 7z and single-file RAR archives, including RAR5. If a transfer stops, choose **Resume download** while the installer is open. **Retry support files** retries a failed dependency. Cancelling or closing SSU discards an unfinished installation.

### Check which mods loaded

Open **Settings → Mods**. **Installed** counts downloads, **On** counts the selection for the next launch and **running now** counts the mods active in this session. Open the individual mod in **Installed** to see why its status differs.

| Status | What to do |
| --- | --- |
| **Loaded** | The mod is active. Choose the fighter, costume color or stage the author specifies. |
| **Starts after restart**, **Changes after restart** or **Off after restart** | Close SSU from Home and reopen it to apply the saved selection. |
| **Partly loaded**, **Skipped** or **Failed** | Read the reason on the mod page. Check missing requirements, selected folders and conflicts before retrying. |

To change several mods together, use the switches in **Settings → Mods**. Choose **Apply changes** or leave the tab to save the pending changes. Switch a mod back to undo a single edit, or choose **Discard changes** before leaving the tab. The **Installed** browser saves individual changes directly.

SSU reuses unchanged packs and compatible compiled modules. A new moveset, plugin or different load order can still require a rebuild.

### Manage mod library

Press **Options** in **Installed** for **Mod tools**, or open **Settings → Mods → Manage mod library → Mod tools and load order**.

1. **Check for updates and conflicts** lists shared files, available updates and items needing review. Choose **Check conflicts offline** to skip online checks.
2. **Auto-sort enabled mods** puts known requirements before the mods that use them. Review the moves, choose **Save order** and restart. Sorting keeps the same mods and variants enabled.
3. For a specific override, choose **Manual load order**, select a folder, choose its new position and select **Save order**. When two mods replace the same file with different versions, **the last replacement wins**. Identical files can be shared.
4. Check conflicts again. Two different rosters or movesets may still compete for the same slot. Choose one if the authors do not support combining them.

To update a download, choose **Manage mod library → Check for updates**. Review the file and variant before installing. SSU keeps the previous download and matches folder names when possible.

To switch everything off, choose **Manage mod library → Disable all mods → Disable and keep downloads**, then reopen SSU. To temporarily play without mods and keep the selection, use **Vanilla** instead.

### Share a mod list

Choose **Manage mod library → Export OpenSmash list**. The JSON file under `/data/opensmash/marketplace/lists/` contains names, download IDs and selections. It does not contain the mod files.

To use a friend’s list, place their JSON in the same folder and choose **Import OpenSmash list**. SSU looks for missing downloads on GameBanana. Check unmatched folders and any exact file ID or checksum requirements before applying the selection.

### Play modes

Open **Settings → Mods → Manage mod library → Play mode**. Choose the mode, then close and reopen SSU.

| Mode | What loads |
| --- | --- |
| **Regular** | Selected mods. Use this mode to edit the library. |
| **Vanilla** | The base game. SSU remembers the regular selection for later. |
| **HDR** | HewDraw Remix only. |
| **Combined** | HewDraw Remix first, then the regular mods. Check for conflicts. |

**HewDraw Remix (HDR)** is experimental. The installer downloads [v0.50.12](https://github.com/HDR-Development/HDR-Releases/releases/tag/v0.50.12), the [version selected by OpenSmash](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/blob/v0.6.3/tools/hdr_pin.json). Choose **Download HDR** and confirm **Download and install HDR**. Allow space for the 1.4 GB download, extraction and compilation. **HDR Quickplay** uses the community lobby code for the selected region in HDR mode. To change this, open **Manage mod library → HDR Quickplay** in HDR mode and restart. Private rooms keep the existing code.

### Importing and deleting mods

Start SSU once to create `/data/opensmash/ultimate/mods/`. Use **Regular** play mode to edit installed mods.

1. Copy the contents of an existing `ultimate/mods/` folder into that directory. Use a separate folder for each mod, such as `ultimate/mods/Example costume/fighter/`. ZIP, 7z and single-file RAR packs can go there too. For a standalone plugin, copy its `.nro` file directly into `ultimate/mods/`.
2. After the transfer finishes, open **Settings → Mods → Manage mod library → Import FTP mods**. Select a mod or choose **Import all new mods**. SSU checks the files, asks before installing plugins and stores a separate copy. Leave room for that copy.
3. Enable the imported mods in **Settings → Mods** and choose **Apply changes**. Restart if prompted. Import skips names that already have a library copy.

To remove a mod, open **GameBanana**, press **□** for **Installed**, select the mod and choose **Delete → Delete installed copy**. SSU disables the mod and removes it from the library. Files still in use are removed on restart. The original FTP files stay in place. To replace an import with a newer copy of the same name, delete the installed copy first and import again after any requested restart.

### Mod compatibility

**Check the file you choose.** A single GameBanana page can offer both a costume and a version with custom moves. The browser lists files for other platforms too.

| Mod type | How to use it |
| --- | --- |
| Skins, costumes and portraits | Pick the specified fighter and color. Slot `c00` is the first color and `c01` is the second. Different fighters can use the same slot number. A mod marked **Costume only** changes the appearance and leaves the original moveset in place. |
| Effects, UI, sound and music | SSU can replace existing resources. Some costume-specific effects require [One Slot Effects](#plugin-support). |
| Stage replacements | Select the **original stage tile**. For example, [Mushroom Kingdom (Super Mario Bros. 3)](https://gamebanana.com/mods/482508) uses the Mushroom Kingdom tile. |
| Extra stage slots | **Experimental.** Compatible packs can add a separate tile to Stage Select. See [added stages](#added-stages). |
| Parameter edits | SSU reads compatible `config_param.toml` overrides and PRC patches. A pack that also needs custom code may work only in part. |
| Fighters and custom movesets | SSU builds compatible Skyline plugins on the console. See [plugin support](#plugin-support) and [tested mod examples](#tested-mod-examples). |
| HewDraw Remix (HDR) | An experimental installer and dedicated play modes are available under [Play modes](#play-modes). |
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

### Tested mod examples

| GameBanana mod | Tested download | What to expect |
| --- | --- | --- |
| [Ultimate Shadow the Hedgehog](https://gamebanana.com/mods/425829) | **Echo Fighter Version** (file `1181016`) | Shadow appears as a separate fighter on the selection screen. The smaller Sonic c07 download changes Sonic’s eighth costume. |
| [Blue Metal Luigi](https://gamebanana.com/mods/748285) | File `1911601` | The author's attack script can freeze opponents. Try Luigi’s second color first. |

**Using a separate Shadow moveset?** Some packs add a separate fighter and can register the same slot as the Echo Fighter version. Start with one version enabled. Check the author’s instructions before combining them.

### Installing a mod with custom code

1. Disable any older costume-only or local-rule copy, close SSU from Home and reopen it. Select the download and choose **Install full mod** or **Install original plugin** when prompted.
2. After SSU verifies the support files, choose **Enable** in **Installed**, close SSU and reopen it.
3. Allow several minutes for the PS5 to build a separate player for mods with custom code. It reuses existing fighter libraries. If a new portrait is missing after the first launch, reopen SSU once more to apply the roster entries.
4. For online play, check **Running now** and [match the other players’ selections](#playing-with-the-same-mods).

## Troubleshooting

### Known issues

| What you see | What to try |
| --- | --- |
| SSU asks for the game or keys again | Check for a nested `PPSA96505` folder and hidden extensions. Confirm `prod.keys` is spelled exactly as shown. [Check the update](#if-setup-cannot-verify-the-update), then press **×** to rescan. |
| A long wait after the launcher | Leave **Loading game** open during initialization. If the screen stays black or stops at the title, copy [the startup logs](#report-a-bug) before reopening. Keep the compiled game. |
| **Player memory permission denied** | Save the **Player loader** lines from `launch.log` and include the PS5 model and firmware. |
| Online opens sign-in but the lobby never appears | Check **Settings → Online → Now**. Finish sign-in if prompted. If the status asks for a newer OpenSmash version, check the [latest SSU release](https://github.com/geeohgeesus/SmashStation-Ultimate/releases/latest) for compatibility. |
| The lobby shows only you | Check the selected lobby, region, private code and active netplay version. After reopening SSU, [compare the running mods](#playing-with-the-same-mods) with the host. |
| A new fighter is missing or a match hangs | Check **Installed** for a reason, check the chosen variant and restart once after plugin registration. Try **Vanilla** to isolate a mod conflict without losing the selection. |
| A match freezes, crashes or won’t reopen | Keep the current and previous logs. Include the stage, lineup and match number. Save `freeze.log` if present, even if the picture or audio continued. |
| A stage or effect appears late | First-time effects can cause short dips. Repeat the same stage and lineup to compare. A replacement projectile may still show part of its original tint. |

### Untested

Testing has yet to cover eight physical controllers, every firmware version, HewDraw Remix gameplay and all combinations of mods, stages and DLC. The Local Wireless tests covered room discovery and sign-in handling. A full match on the public 1.0.9 package remains unverified.

## Report a bug

1. Open **`/data/homebrew/PPSA96505/SSU Log/`** beside `eboot.bin` in a file manager or FTP client. If the app folder is read-only, check `/data/SSU Log/`.
2. Copy the relevant logs **before relaunching**. If you already reopened SSU once, check `previous/` before another launch. Older builds through 1.0.4 wrote logs under `/data/opensmash/`.
3. [Open a bug report](https://github.com/geeohgeesus/SmashStation-Ultimate/issues/new?template=bug_report.yml). Include the SSU version, PS5 model, firmware, steps to reproduce and what you last saw. For mods, include the source, file ID, selected folders, full plugin or costume-only choice, fighter, color and stage where relevant.

| Problem | Useful evidence |
| --- | --- |
| Setup, build, DLC, mods or launch | `launch.log`. Include the **Update check** line and on-screen message for an update error. |
| Intro, graphics, stutter or in-game failure | `player.log` and relevant lines from `player-stdout.log` |
| Freeze | `freeze.log` if present, plus the matching player log |
| Crash | Match the run number in `launch.log` with `faults.log`, `last-crash.txt` or `last-stopped.txt` where available. Include the console error. |

**Protect personal information.** Look for **Filtered diagnostics** at the top of `launch.log`. Check even filtered logs for custom DLC names. Attach only relevant excerpts. Remove names, email addresses, identifying paths, network addresses, account or session details and keys. Never upload game files, DLC, `prod.keys`, saves, the account folder or the compiled game.

## Credits and license

**Huge shout out to [@DrFedarov](https://github.com/DrFedarov)** for finding the source of CPU spikes in busy matches and contributing [PS5 fiber stack reuse](https://github.com/geeohgeesus/SmashStation-Ultimate/pull/9). See the [benchmark comparison](#average-gameplay-fps).

**Huge thanks to [@Denkishi](https://github.com/Denkishi), [@SNO2207](https://github.com/SNO2207) and the entire [OpenSmash-Ultimate team](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/graphs/contributors).** Their work on [ssbu-recomp](https://github.com/Denkishi/ssbu-recomp) and WindowSmash made this port possible. The original PS5 port built on [OpenSmash-Ultimate v0.6.0](https://github.com/OpenSmash-Ultimate/OpenSmash-Ultimate/tree/c08daec2ac1f08edd6c269a596e217b4b369a790), including its ARM64 translator, runtime, graphics and audio systems, controller settings, mod support and online services. See [Releases](https://github.com/geeohgeesus/SmashStation-Ultimate/releases) for details about compatibility with later OpenSmash versions.

**Special thanks to [GameBanana](https://gamebanana.com/games/6498), its team and the mod creators.** GameBanana hosts the catalog, previews and downloads that make the in-game browser possible. The creators do the work behind every costume, effect and other submission. Their credits appear in the browser, and their downloads remain on GameBanana.

Thanks to ThatNintendoNerd for [Stage Config](https://github.com/ThatNintendoNerd/stage_config), ultimate-research for [Param Hook](https://github.com/ultimate-research/params-hook-plugin), CSharpM7 for [Spicy Spirits](https://github.com/CSharpM7/libspicy_spirits) and Coolsonickirby for [ImGui Smash](https://github.com/Coolsonickirby/imgui-smash). SSU downloads these [optional plugins](#plugin-support) separately when selected.

Thanks to the creators of the [tested mods](#tested-mod-examples) and the teams behind [NRO Hook](https://github.com/ultimate-research/nro-hook-plugin), [One Slot Effects](https://gamebanana.com/mods/549058), [Smashline](https://github.com/HDR-Development/smashline) and [The CSK Collection](https://gamebanana.com/mods/499008).

SSU adds the on-console compiler and resume path, PS5 display and audio integration, DualSense shortcuts, save-aware roster unlock, in-game account sign-in and the controller-driven GameBanana browser. The PS5 build also includes custom Home artwork, startup screen, settings layout and adjustments for loading custom costumes.

| Contributors | What SSU uses |
| --- | --- |
| [@geeohgeesus](https://github.com/geeohgeesus) · [BRPS64](https://github.com/geeohgeesus/BRPS64) | PS5 port and integration. BRPS64 supplies the embedded Python toolchain, compiler support and game-library loader. Its display and audio work informed the PS5 output paths. |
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
