"""The stock module table and link inputs shared by PS5 setup and the final player link."""
import json
import os
import struct

from arc_index import NRO_NAMES
if __package__:
    from .cache_compat import compatible
    from .launch_io import file_digest, reader
else:
    from cache_compat import compatible
    from launch_io import file_digest, reader


STOCK_MODULES = tuple(sorted("lua2cpp_" + short for short in NRO_NAMES))
TABLE = "stock-module-table.o"
MANIFEST = "stock-module-table.json"


def table_source():
    symbols = ["rt_module_" + name for name in STOCK_MODULES]
    lines = ['#include "module.h"']
    lines.extend("extern const RtModule " + symbol + ";" for symbol in symbols)
    lines.append("const RtModule *const rt_nro_modules[] = {" + ", ".join("&" + s for s in symbols) + "};")
    lines.append("const u32 rt_nro_count = sizeof(rt_nro_modules) / sizeof(rt_nro_modules[0]);")
    return "\n".join(lines) + "\n"


def object_name(name):
    return "fighters/" + name + "/" + name + ".o"


def entry_digest(offsets, sha256):
    """Fingerprint guest entry offsets independent of host addresses and linker order."""
    offsets = sorted(offsets)
    data = bytearray(4 * len(offsets))
    for i, offset in enumerate(offsets):
        struct.pack_into("<I", data, 4 * i, offset)
    return sha256(data).hex()


def read_manifest(folder):
    with reader(os.path.join(folder, MANIFEST)) as stream:
        return json.loads(stream.read())


def link_inputs(folder, expected_abi=None, *, manifest=None):
    """Return exactly the declared stock objects, in slot order, after checking the files on disk."""
    if manifest is None:
        manifest = read_manifest(folder)
    modules = manifest["modules"]
    if (manifest["table"] != TABLE or (expected_abi is not None and not compatible(manifest["abi"], expected_abi))
            or tuple(m["name"] for m in modules) != STOCK_MODULES):
        raise ValueError("The compiled stock roster is incomplete or from a different build")
    entries = [(TABLE, manifest["table_sha256"])]
    for m in modules:
        if (m["object"] != object_name(m["name"]) or m["functions"] < 1 or m["factories"] < 0
                or not m["build_id"]):
            raise ValueError("Invalid compiled module record for " + m["name"])
        entries.append((m["object"], m["sha256"]))
    paths = []
    for name, digest in entries:
        path = os.path.join(folder, name)
        if file_digest(path) != digest:
            raise ValueError("Compiled roster file changed before linking: " + name)
        paths.append(path)
    return paths
