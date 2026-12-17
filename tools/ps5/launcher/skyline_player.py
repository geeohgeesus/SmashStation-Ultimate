"""Build a local Skyline player without replacing any stock player output."""
import json
import os
import re
import stat

from launch_io import file_digest, reader, report
from mod_compat import PLUGINS, PACKAGES, entry_stat, plugin_build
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


def selected(book, library):
    """Resolve only the installed release and the matching, enabled generation."""
    sources = {}
    for key in book["enabled"]:
        info = book["installed"][key]
        name = info.get("skyline")
        if not name:
            continue
        sub = info.get("plugin_folder", "")
        if (name not in PLUGINS or name != PACKAGES.get(key) or name in sources or
                not re.fullmatch("[0-9]{3,}", sub) or sub not in info["folders"]):
            raise ValueError("Invalid or duplicate plugin in the active mod list")
        folder = os.path.join(library, "files", key)
        root = os.path.join(folder, sub)
        path = os.path.join(root, "plugin.nro")
        if (not all(stat.S_ISDIR(entry_stat(p).st_mode) for p in (folder, root))
                or not stat.S_ISREG(entry_stat(path).st_mode) or file_digest(path) != PLUGINS[name]):
            raise ValueError("Reinstall the original plugin for " + info["title"])
        sources[name] = path
    if sources:
        if not re.fullmatch("set-[0-9]{1,20}", book["generation"]):
            raise ValueError("Unverified plugin generation")
        if any(book["installed"][k].get("profile") for k in book["enabled"]):
            raise ValueError("Disable the old local rule before using an original plugin.")
    return [(n, sources[n]) for n in PLUGINS if n in sources]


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
    try:
        with reader(os.path.join(player, "plugins-build.json")) as f:
            record = json.loads(f.read(16384))
        return (record["identity"] == identity and set(record["files"]) == set(names) and
                all(file_digest(os.path.join(player, n)) == record["files"][n] for n in names))
    except (ValueError, TypeError, KeyError, OSError):
        return False


def _build(archive, root, paths, keys, native, folder, plugins):
    import recomp
    import skyline_seed_data as seed
    import skyline_build as sky
    from build_identity import CONSOLE_ABI, FIGHTER_ABI, SKYLINE_ABI
    from full_program import build_full_program, plugin_state
    from standalone import linked_player, MODULES
    stock = os.path.join(folder, "player")
    # Share the application loader's fixed location, but keep the two
    # sets of compiler inputs and cached objects separate.
    cache = os.path.join(stock, "skyline" if plugins else "stage-cache")
    player = os.path.join(stock, "skyline", "dump", "modules")
    stage_hooks = b"main 184a698 inline\nmain 178a9d4 inline\n"
    hooks = seed.HOOKS if plugins else stage_hooks
    patches = seed.PATCHES if plugins else b""
    data = os.path.join(cache, "dump", "skyline")
    os.makedirs(player, exist_ok=True)
    os.makedirs(os.path.join(data, "sd"), exist_ok=True)
    import service_mods
    import skyline_deps
    names = [*sky.RELEASES, *(n for n, _ in plugins)] if plugins else []
    outputs = ["game.so", *(name + ".reloc.bin" for name in (*MODULES, *names))]
    identity = {"abi": SKYLINE_ABI, "stock": file_digest(os.path.join(stock, "ssu-build.json")),
                "modules": names, "hooks": native.sha256(hooks).hex(),
                "patches": native.sha256(patches).hex()}
    if _complete(player, identity, outputs):
        report("Verified local Skyline player and images for " + ", ".join(names))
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
        if plugins and not all(plugin_state(n)["hooks"] for n in ("main", "sdk", "lua2cpp_common")):
            raise ValueError("Missing OpenSmash plugin hook list")
        extra, images = [], {}
        if plugins:
            deps = skyline_deps.location(service_mods.ROOT, root)
            extra, images = sky.build_dependencies(deps, player, native, SKYLINE_ABI, plugins)
        if list(images) != names:
            raise ValueError("Wrong linked plugin order")
        program = build_full_program(archive, cache, native, CONSOLE_ABI, native.progress)
        roster = link_inputs(folder, FIGHTER_ABI)[1:]
        if plugins:
            common = STOCK_MODULES.index("lua2cpp_common")
            roster[common] = _common(archive, paths, keys, native, cache, SKYLINE_ABI, file_digest(roster[common]))
    finally:
        recomp.TREE = original
    hashes = {n + ".reloc.bin": file_digest(p) for n, p in images.items()}
    for name in MODULES:
        image = name + ".reloc.bin"
        with reader(os.path.join(stock, image)) as stream:
            raw = stream.read()
        write_atomic(os.path.join(player, image), raw)
        hashes[image] = native.sha256(raw).hex()
        del raw
    native.progress("Linking the verified Skyline player")
    objects = []
    for path in [os.path.join(root, "ssu-interface.o"), *(program[n] for n in MODULES), *roster, *extra]:
        with reader(path) as f:
            obj = f.read()
        if obj[:6] != b"\x7fELF\x02\x01" or obj[16:20] != b"\x01\x00\x3e\x00":
            raise ValueError("Invalid plugin link input")
        objects.append(obj)
    game = native.link_player(objects)
    del objects, obj
    if not linked_player(game) or not all((n + "\0").encode() in game for n in names):
        raise ValueError("Incomplete plugin player link")
    hashes["game.so"] = native.sha256(game).hex()
    write_atomic(os.path.join(player, "game.so"), game)
    del game
    if any(file_digest(os.path.join(player, n)) != hashes[n] for n in outputs):
        raise ValueError("Incomplete plugin player files")
    write_atomic(os.path.join(player, "plugins-build.json"),
                 json.dumps({"identity": identity, "files": hashes}, sort_keys=True).encode())
    return player


def prepare(archive, root, paths, keys, native, folder):
    import service_mods
    for var in ("SSU_SKYLINE_GENERATION", "SSU_STAGE_ONLY", "SSU_STAGE_GENERATION"):
        os.environ.pop(var, None)
    book = service_mods.state()
    plugins = selected(book, service_mods.ROOT)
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
    if not plugins and not stages:
        return
    if os.environ.get("OPENSMASH_SESSION_MODE") != "local" or not plugin_build():
        raise ValueError("This plugin requires local play with Skyline enabled")
    player = _build(archive, root, paths, keys, native, folder, plugins)
    if service_mods.state() != book:
        raise ValueError("Plugin selection changed during compilation")
    # First launch runs the plugins. On the next launch merge their actual
    # database entries, once, through OpenSmash's normal resource builder.
    import csk
    names = [n for n, _ in plugins]
    if plugins and _entries(names) != csk.load(os.path.join(service_mods.ROOT, book["generation"])):
        native.progress("Applying character registrations")
        service_mods.apply_enabled(book, book["enabled"], at_start=True)
    folders = []
    for key in book["enabled"]:
        for sub in book["installed"][key]["folders"]:
            if not re.fullmatch("[0-9]+-[0-9]+-[0-9a-f]{32}", key) or not re.fullmatch("[0-9]{3,}", sub):
                raise ValueError("Invalid plugin resource folder")
            folders.append(key + "/" + sub)
    sky = os.path.join(os.path.dirname(player), "skyline")
    write_atomic(os.path.join(sky, "mods.txt"), ("\n".join(folders) + "\n").encode())
    os.environ["SSU_PLAYER_DIR"] = player
    os.environ["SSU_SKYLINE_GENERATION"] = book["generation"]
    if service_mods.stage_routes(book):
        os.environ["SSU_STAGE_GENERATION"] = book["generation"]
        if not plugins:
            os.environ["SSU_STAGE_ONLY"] = "1"
        report("Verified local stage selection for " + book["generation"])
    if plugins:
        report("Original local plugin selection verified: " + ", ".join(names))
