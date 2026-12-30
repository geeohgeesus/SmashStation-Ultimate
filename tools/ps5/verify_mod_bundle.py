"""Exercise SSU's packaged Python modules without a desktop module search path.
Run with a trusted local CPython 3.12 build directory and its LLVM symbol list.
"""
import sys
import marshal
import _frozen_importlib as bootstrap
import _frozen_importlib_external as external

root = sys.argv[1]
with open(root + "/PPSA96505/dlc/SSU - DLC.txt", encoding="utf-8") as instructions:
    assert ".nsp" in instructions.read(), "Missing the packaged dlc folder instructions"
native = {line.strip() for line in open(root + "/ssu-mod-symbols.txt")}
required = set("""ps5_cache_records ps5_mod_choose ps5_mod_draw ps5_mod_progress ps5_mod_pump
ps5_publish_skins ps5_skin_upload ps5_service_open paramconfig_install select_screen_install
ssu_mod_import rt_code_patches_on smash_mod_7z smash_mod_members smash_mod_view ps5_mod_files""".split())
if missing := required - native:
    raise SystemExit("Missing linked functions " + ", ".join(sorted(missing)))
blob = open(root + "/frozen.bin","rb").read()
table = {}
for text in open(root + "/frozen.c"):
    if ", os_py_data + " not in text:
        continue
    name, fields = text.split(", os_py_data + ")
    start, size, package = map(int, fields.split(",")[:3])
    table[name.split('"')[1]] = start, size, bool(package)

class Frozen:
    def find_spec(self, name, path=None, target=None):
        if name in table:
            return bootstrap.ModuleSpec(name, self, is_package=table[name][2])
        if "PyInit_" + name in native:
            if name == "_opensmash_io":
                return bootstrap.ModuleSpec(name, self)
            return external.PathFinder.find_spec(name)
        raise ModuleNotFoundError("Not in PS5 build: " + name, name=name)

    def create_module(self, spec):
        return None

    def exec_module(self, mod):
        if mod.__name__ == "_opensmash_io":
            def no_call(*a, **kw):
                raise AssertionError("native functions require the console")
            mod.zstd_compress = mod.zstd_decompress = mod.zstd_prefix = no_call
            return
        start, size, _ = table[mod.__name__]
        code = marshal.loads(blob[start:start+size])
        exec(code, vars(mod))

sys.meta_path[:] = [bootstrap.BuiltinImporter, bootstrap.FrozenImporter, Frozen()]
import arc, services, service_mods, mods, mod_compat, mod_params, mod_requirements, css_layout, csk, prc, msbt, paramconfig
import mod_library, hdr_console, hdr_motion, hdr_release
import mod_warnings, mod_feedback, mod_packs
assert mod_packs.Writer and mod_packs.Reader
assert mod_feedback.saved_guide({"_idRow": 1}, {})["requirements"] == []
assert mod_warnings.download({"_sDescription": "Not compatible with Squad Strike"})
assert hdr_release.PIN["package"]["size"] < 2**31 and hdr_motion.hash40("motion") == hdr_motion.MAGIC
assert hdr_motion.read(hdr_motion.write(1, {})) == (1, {})
assert mod_library.source(hdr_console.KEY) == (0, 0, hdr_release.PIN["package"]["sha256"][:32])
assert b"\xef\xbb\xbfok".decode("utf-8-sig") == "ok"
import zipfile, io, xml.etree.ElementTree as ET
from urllib.parse import urlsplit
print("resource imports ready",len(table))
assert services._description({"_sText": "<b>Skin</b> &amp; sound"}) == "Skin & sound"
assert paramconfig.tomllib, "tomllib absent"
values = paramconfig.tomllib.loads('kind="luigi"\nslots=[1]\n[[param_int]]\nparam="jump_count"\nvalue=3\n')
entries = paramconfig.entries_from_toml(values)
assert entries and entries[0][-1] == 3
assert ET.fromstring("<fighter/>").tag=="fighter"
assert urlsplit("https://gamebanana.com/").hostname=="gamebanana.com"
data=io.BytesIO()
with zipfile.ZipFile(data,"w",zipfile.ZIP_DEFLATED) as archive:
    archive.writestr("fighter/skin.nutexb",b"synthetic")
with zipfile.ZipFile(data) as archive:
    assert archive.read("fighter/skin.nutexb")==b"synthetic"
print("TOML, XML, HTTPS URL, deflated ZIP OK")
if "standalone" in table:
    import standalone, full_program, launch_setup, build_identity
    if "skyline_player" in table:
        import skyline_player, skyline_build, plugin_eh, skyline_deps, port_plugin, skyline_callbacks
        assert set(skyline_deps.DOWNLOADS) == set(skyline_build.RELEASES)
        assert len(skyline_build.RELEASES) == 4 and build_identity.SKYLINE_ABI
        assert mod_compat.plugin_build() == ("skyline_seed_data" in table)
    assert full_program.NAMES == standalone.MODULES
    assert len(standalone.STOCK_MODULES) == 98
    assert build_identity.CONSOLE_ABI and callable(launch_setup.console_player)
    for name in standalone.MODULES:
        full_program.plugin_state(name)
    print("Standalone launcher, CPU compiler and roster imports OK")
