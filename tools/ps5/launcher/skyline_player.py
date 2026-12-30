"""Build a local Skyline player without replacing any stock player output."""
import json
import os
import re
import stat

from launch_io import file_digest, reader, report
from mod_compat import (PLUGINS, PACKAGES, MAX_GUEST_MODS, entry_stat, plugin_build,
                        guest_digest, plugin_files, active_folders, plugin_owners, ordered_folders)
from startup_build import write_atomic
from stock_roster import STOCK_MODULES, link_inputs


def _entries(names):
    import standalone
    # Only carry registrations belonging to a currently enabled plugin.
    path = os.path.join(standalone.ROOT, "player", "skyline", "dump", "skyline", "csk.json")
    try:
        with open(path, encoding="utf8") as src:
            rows = json.loads(src.read(2 << 20))
    except FileNotFoundError:
        return []
    if not isinstance(rows, list):
        raise ValueError("Invalid character registrations")
    return [row for row in rows if isinstance(row, dict) and row.get("plugin") in names
            and row.get("kind") in ("ui_chara_db", "ui_layout_db")]


def copy_entries(names, generation):
    rows = _entries(names)
    if rows:
        folder = os.path.join(generation, "dump", "skyline")
        os.makedirs(folder, exist_ok=True)
        write_atomic(os.path.join(folder, "csk.json"), json.dumps(rows, sort_keys=True).encode())


def selected(book, library, owners=None):
    """Resolve only the installed release and the matching, enabled generation."""
    sources, builds = {}, {}
    for key in book["enabled"]:
        info = book["installed"][key]
        entries = plugin_files(info)
        if not entries:
            continue
        if not re.fullmatch("[0-9]+-[0-9]+-[0-9a-f]{32}", key):
            raise ValueError("Invalid mod library key")
        folder = os.path.join(library, "files", key)
        for name, sub, rel in entries:
            digest = guest_digest(name)
            if ((key in PACKAGES or name in PLUGINS) and name != PACKAGES.get(key) or
                    not re.fullmatch("[0-9]{3,}", sub) or
                    sub not in info["folders"] and not (info.get("hdr") and sub == "900")):
                raise ValueError("Invalid plugin in the active mod list")
            root = os.path.join(folder, sub)
            parts = rel.split("/")
            if (not rel.lower().endswith(".nro") or any(c in rel for c in "\\:\0\r\n")
                    or any(p in ("", ".", "..") for p in parts)):
                raise ValueError("Invalid plugin file path")
            dirs = [folder, root]
            for part in parts[:-1]:
                dirs.append(os.path.join(dirs[-1], part))
            path = os.path.join(dirs[-1], parts[-1])
            if (not all(stat.S_ISDIR(entry_stat(p).st_mode) for p in dirs)
                    or not stat.S_ISREG(entry_stat(path).st_mode) or file_digest(path) != digest):
                raise ValueError("Reinstall the original plugin for " + info["title"])
            # Resolve legacy installs from their verified headers as well.
            # A manifest alone must never suppress a different active module.
            if name.startswith("gb_") and digest not in builds:
                with open(path, "rb") as stream:
                    header = stream.read(0x60)
                build = header[0x40:0x60].hex().rstrip("0").upper()
                if (len(header) != 0x60 or header[16:20] != b"NRO0" or not build or
                        info.get("plugin_builds", {}).get(digest, build) != build):
                    raise ValueError("Reinstall the original plugin for " + info["title"])
                builds[digest] = build
            sources.setdefault(digest, path)
    plan = plugin_owners(book, book["enabled"], builds)
    if sources:
        if len(plan) > MAX_GUEST_MODS:
            raise ValueError("This selection exceeds the player's plugin table")
        if not re.fullmatch("set-[0-9]{1,20}", book["generation"]):
            raise ValueError("Unverified plugin generation")
    # OpenSmash visits enabled mods in order, then sorted plugin paths.
    if owners is not None:
        owners.update((name, (key, sub)) for name, key, sub in plan)
    return [(name, sources[guest_digest(name)]) for name, _, _ in plan]


def _common(archive, selected_paths, keys, native, cache, abi, stock):
    """Skyline also hooks lua2cpp_common. Keep the other stock modules intact."""
    from types import SimpleNamespace
    import recomp
    from boot_layout import BUILD_IDS, NRO_BASE, NRO_SLOT
    from fighter_build import read_fighter, stock_code_ranges
    from full_program import build_module, plugin_state, cached_object
    from funcs import functions
    from game_assets import fighter_index, open_updated_image, resource_info
    from game_card import card_filesystem, open_card
    from nso import Module
    from startup_program import GameModule
    name = "lua2cpp_common"
    base = NRO_BASE + STOCK_MODULES.index(name) * NRO_SLOT
    state = plugin_state(name)
    if not any(state.values()):
        raise ValueError("Missing Skyline fighter hooks")
    out = os.path.join(cache, name)
    identity = native.sha256(json.dumps([base, state, stock], sort_keys=True).encode()).hex()
    saved = cached_object(out, name, identity, native, abi)
    if saved:
        return saved
    native.progress("Compiling shared fighter hooks")
    with open_card(selected_paths) as card:
        fs, _ = card_filesystem(card, keys)
        with open_updated_image(card, fs, archive.section.nca, native) as image:
            index = fighter_index(image, resource_info(image, native), native)
            raw = read_fighter(image, index, name, native)
    boot = {n: Module(n, raw=archive.read_module(n), digest=native.sha256) for n in BUILD_IDS}
    imports = recomp.hook_imports(boot)
    module = Module(name, raw=raw)
    found, ranges = functions(module)
    sizes = dict(stock_code_ranges(module, ranges))
    forward = recomp.forwards(module, base, found, list(sizes.items()), name)
    hooks = [a for a in state["hooks"] if a in sizes and a not in forward]
    forward.update({a: ("hook", None) for a in hooks})
    mod = SimpleNamespace(name=name, base=base, module=module, sizes=sizes, entries=set(found),
                          forward=forward, full_hooks=hooks, tails=None)
    GameModule.prepare(mod, imports)
    return build_module(mod, out, identity, native.sha256(raw).hex(), state, native, abi, native.progress)


def _complete(player, identity, names):
    from cache_compat import plugin_player_identity
    try:
        with reader(os.path.join(player, "plugins-build.json")) as f:
            record = json.loads(f.read(65536))
        return (plugin_player_identity(record["identity"], identity) and set(record["files"]) == set(names) and
                all(file_digest(os.path.join(player, n)) == record["files"][n] for n in names))
    except (ValueError, TypeError, KeyError, OSError):
        return False


def _plugin_info(book, origins):
    """Keep on-screen names separate from the public IDs allowed in diagnostics."""
    info = {}
    for name, (key, _) in origins.items():
        item = book["installed"][key]
        title = " ".join(str(item.get("title") or "").split())[:65]
        ids = re.fullmatch(r"([0-9]{1,9}-[0-9]{1,9})-[0-9a-f]{32}", key)
        if item.get("hdr"):
            source = "HDR"
        elif key.startswith("0-1-"):
            source = "FTP"
        elif ids:
            source = "GameBanana " + ids[1]
        else:
            source = "local"
        info[name] = (title or source, source)
    return info


def _build(archive, root, paths, keys, native, folder, plugins, *, owners, plugin_info=None, standard=False):
    import recomp
    from build_storage import clear_interrupted_outputs, reclaim_parts, save_image
    import skyline_seed_data as seed
    import skyline_build as sky
    from build_identity import CONSOLE_ABI, FIGHTER_ABI, SKYLINE_ABI
    from full_program import build_full_program, plugin_state
    from standalone import linked_player, MODULES
    stock = os.path.join(folder, "player")
    # Share the application loader's fixed location, but keep the two
    # sets of compiler inputs and cached objects separate.
    with_support = bool(plugins) or standard
    cache = os.path.join(stock, "skyline" if with_support else "stage-cache")
    player = os.path.join(stock, "skyline", "dump", "modules")
    stage_hooks = b"main 184a698 inline\nmain 178a9d4 inline\n"
    hooks = seed.HOOKS if with_support else stage_hooks
    patches = seed.PATCHES if with_support else b""
    data = os.path.join(cache, "dump", "skyline")
    os.makedirs(player, exist_ok=True)
    os.makedirs(os.path.join(data, "sd"), exist_ok=True)
    import service_mods
    import skyline_deps
    names = [*sky.RELEASES, *(n for n, _ in plugins)] if with_support else []
    deps = skyline_deps.location(service_mods.ROOT, root) if with_support else None
    legacy = with_support and sky.legacy_smashline(deps)
    outputs = ["game.so", *(name + ".reloc.bin" for name in (*MODULES, *names))]
    clear_interrupted_outputs(player, (*outputs, "plugins-build.json"))
    identity = {"abi": SKYLINE_ABI, "stock": file_digest(os.path.join(stock, "ssu-build.json")),
                "plugin_labels": owners,
                "modules": names, "hooks": native.sha256(hooks).hex(),
                "inputs": [guest_digest(n) for n, _ in plugins],
                "dependencies": list(sky.dependency_hashes(legacy).values()) if with_support else [],
                "patches": native.sha256(patches).hex()}
    import build_identity
    profile = getattr(build_identity, "BATTLE_PROFILE", None)
    if profile:
        identity["battle_profile"] = profile
    if _complete(player, identity, outputs):
        reclaim_parts(cache, CONSOLE_ABI)
        report("Verified local Skyline player and %d images" % len(names))
        return player
    # Only the build-time seed may affect generated code. A plugin's runtime
    # log of hook requests is never treated as an input from another mod set.
    original = recomp.TREE
    try:
        recomp.TREE = cache
        write_atomic(os.path.join(data, "hooks.txt"), hooks)
        write_atomic(os.path.join(data, "patches.txt"), patches)
        if not {0x184a698, 0x178a9d4} <= set(plugin_state("main")["inline"]):
            raise ValueError("Missing stage load callbacks")
        if with_support and not all(plugin_state(n)["hooks"] for n in ("main", "sdk", "lua2cpp_common")):
            raise ValueError("Missing OpenSmash plugin hook list")
        extra, images = [], {}
        if with_support:
            extra, images = sky.build_dependencies(deps, player, native, SKYLINE_ABI, plugins,
                                                   owners=owners, legacy=legacy, plugin_info=plugin_info)
        if list(images) != names:
            raise ValueError("Wrong linked plugin order")
        program = build_full_program(archive, cache, native, CONSOLE_ABI, native.progress, reuse_from=folder)
        reclaim_parts(cache, CONSOLE_ABI)
        if profile:
            from battle_profile import compile_jobs
            timers = compile_jobs(archive, native, cache, CONSOLE_ABI)
        roster = link_inputs(folder, FIGHTER_ABI)[1:]
        if with_support:
            common = STOCK_MODULES.index("lua2cpp_common")
            roster[common] = _common(archive, paths, keys, native, cache, SKYLINE_ABI, file_digest(roster[common]))
    finally:
        recomp.TREE = original
    hashes = {n + ".reloc.bin": file_digest(p) for n, p in images.items()}
    for name in MODULES:
        image = name + ".reloc.bin"
        with reader(os.path.join(stock, image)) as stream:
            raw = stream.read()
        hashes[image] = native.sha256(raw).hex()
        save_image(os.path.join(player, image), raw, hashes[image])
        del raw
    native.progress("Linking the verified Skyline player")
    objects = []
    for path in [os.path.join(root, "ssu-interface.o"), *(program[n] for n in MODULES), *roster, *extra]:
        with reader(path) as f:
            obj = f.read()
        if obj[:6] != b"\x7fELF\x02\x01" or obj[16:20] != b"\x01\x00\x3e\x00":
            raise ValueError("Invalid plugin link input")
        objects.append(obj)
    if profile:
        objects.append(timers)
    game = native.link_player(objects)
    del objects, obj
    if not linked_player(game) or not all((n + "\0").encode() in game for n in names):
        raise ValueError("Incomplete plugin player link")
    hashes["game.so"] = native.sha256(game).hex()
    save_image(os.path.join(player, "game.so"), game, hashes["game.so"], stock=folder)
    del game
    if any(file_digest(os.path.join(player, n)) != hashes[n] for n in outputs):
        raise ValueError("Incomplete plugin player files")
    write_atomic(os.path.join(player, "plugins-build.json"),
                 json.dumps({"identity": identity, "files": hashes}, sort_keys=True).encode())
    return player


def prepare(archive, root, paths, keys, native, folder):
    import service_mods
    for var in ("SSU_SKYLINE_GENERATION", "SSU_SKYLINE_NAMES", "SSU_STAGE_ONLY", "SSU_STAGE_GENERATION",
                "SSU_EFFECTS_GENERATION"):
        os.environ.pop(var, None)
    book = service_mods.state()
    origins = {}
    plugins = selected(book, service_mods.ROOT, origins)
    # Upgrade an enabled added-stage pack that 1.0.3 listed as skipped.
    # Generations built with stage support record "stages", even if empty.
    if (book["enabled"] and os.environ.get("OPENSMASH_SESSION_MODE") == "local"
            and re.fullmatch(r"set-[0-9]{1,20}", book.get("generation", ""))):
        old = os.path.join(service_mods.ROOT, book["generation"], "applied.json")
        with reader(old) as f:
            applied = json.load(f)
        if "stages" not in applied and any(str(p).lower().startswith("database/") and str(p).lower().endswith(".json")
                                           for paths in applied.get("skipped", {}).values() for p in paths):
            native.progress("Registering added stages")
            service_mods.apply_enabled(book, book["enabled"], at_start=True)
    stages = service_mods.stage_routes(book)
    standard = service_mods.effects_only(book)
    if standard and plugins:
        raise ValueError("Reapply mods to refresh the effect selection.")
    if not plugins and not stages and not standard:
        return
    if not plugin_build():
        raise ValueError("This mod requires a build with Skyline support")
    if os.environ.get("OPENSMASH_SESSION_MODE") != "local":
        raise ValueError("Cannot change the linked player after online setup")
    labels = service_mods.folder_labels(book) if plugins else {}
    owners = {name: labels.get(pair, "hdr") for name, pair in origins.items()}
    player = _build(archive, root, paths, keys, native, folder, plugins, owners=owners,
                    plugin_info=_plugin_info(book, origins), standard=standard)
    if service_mods.state() != book:
        raise ValueError("Plugin selection changed during compilation")
    # First launch runs the plugins. On the next launch merge their actual
    # database entries, once, through OpenSmash's normal resource builder.
    import csk
    names = [n for n, _ in plugins]
    if plugins:
        import skyline_callbacks
        generation = os.path.join(service_mods.ROOT, book["generation"])
        previous = skyline_callbacks.prepare(book, names)
        if _entries(names) != csk.load(generation) or skyline_callbacks.changed(previous, generation):
            native.progress("Applying character and file registrations")
            service_mods.apply_enabled(book, book["enabled"], at_start=True, callbacks=previous)
            generation = os.path.join(service_mods.ROOT, book["generation"])
        skyline_callbacks.arm(generation)
    folders = []
    for key in book["enabled"]:
        for sub in active_folders(book["installed"][key]):
            if not re.fullmatch("[0-9]+-[0-9]+-[0-9a-f]{32}", key) or not re.fullmatch("[0-9]{3,}", sub):
                raise ValueError("Invalid plugin resource folder")
            folders.append(key + "/" + sub)
    if book.get("folder_order"):
        folders = ["/".join(pair) for pair in ordered_folders(book, book["enabled"])]
    sky = os.path.join(os.path.dirname(player), "skyline")
    if book.get("play_mode") in ("hdr", "combined"):
        import hdr_console
        hdr_console.stage_sd(sky)
    labels = service_mods.folder_labels(book)
    aliases = []
    for path in folders:
        label = labels[tuple(path.split("/"))]
        if (label not in ("", ".", "..") and len(label.encode()) <= 255
                and not any(c in label for c in "/\\:\0\t\r\n")):
            aliases.append(path + "\t" + label + "\n")
    write_atomic(os.path.join(sky, "mod_labels.txt"), "".join(aliases).encode())
    write_atomic(os.path.join(sky, "mods.txt"), ("\n".join(folders) + "\n").encode())
    os.environ["SSU_PLAYER_DIR"] = player
    os.environ["SSU_SKYLINE_GENERATION"] = book["generation"]
    if standard:
        os.environ["SSU_EFFECTS_GENERATION"] = book["generation"]
    if names:
        os.environ["SSU_SKYLINE_NAMES"] = ",".join(names)
    if service_mods.stage_routes(book):
        os.environ["SSU_STAGE_GENERATION"] = book["generation"]
        if not plugins and not standard:
            os.environ["SSU_STAGE_ONLY"] = "1"
        report("Verified stage selection")
    if plugins:
        report("Original plugin selection verified, %d plugins" % len(names))
