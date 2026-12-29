"""Identify startup entry points and verify objects produced by the PS5 compiler."""
import json
import os
import struct

from boot_layout import SDK_START
from funcs import eh_frame_functions
from launch_io import native, reader


def startup_functions(module, name):
    symbols = {s: (a, n) for s, a, n, info, _ in module.exports if info & 15 == 2}
    sizes = {a: n for a, n in symbols.values()}
    sizes.update(eh_frame_functions(module))
    first = module.dyn.get(25, 0)
    length = module.dyn.get(27, 0)
    if length % 8 or first + length > len(module.image):
        raise ValueError("Invalid static constructor table in " + name)
    relative = {off: add for off, typ, _, add in module.relocs if first <= off < first + length and typ == 1027}
    constructors = {relative.get(off, module.u64(off)) for off in range(first, first + length, 8)}
    selected = set(constructors)
    if module.dyn.get(12):
        selected.add(module.dyn[12])
    entries = {"sdk": (SDK_START,), "main": ("nninitStartup", "nnMain"), "subsdk0": ()}
    for symbol in entries[name]:
        if symbol not in symbols:
            raise ValueError(f"The {name} module has no {symbol} entry")
        selected.add(symbols[symbol][0])
    if not selected:
        raise ValueError("No startup functions in " + name)
    for a in selected:
        n = sizes.get(a, 0)
        if n <= 0 or (a | n) & 3 or a not in module.text or a + n > module.text.end:
            raise ValueError(f"Invalid {name} startup function at {a:#x}")
    return sizes, sorted(selected), len(constructors)


def object_symbols(obj):
    """Check the PS5 target ELF and distinguish translated definitions from unresolved imports."""
    if (len(obj) < 64 or obj[:6] != b"\x7fELF\x02\x01"
            or struct.unpack_from("<HH", obj, 16) != (1, 62)):
        raise ValueError("Expected an x86-64 ELF relocatable object")
    table = struct.unpack_from("<Q", obj, 40)[0]
    entsize, count = struct.unpack_from("<HH", obj, 58)
    if entsize != 64 or table < 64 or table + entsize > len(obj):
        raise ValueError("Invalid ELF section table")
    section = struct.Struct("<IIQQQQIIQQ")
    # ELF uses section zero's sh_size when the section count no longer fits e_shnum.
    if not count:
        first = section.unpack_from(obj, table)
        count = first[5]
        if first[1] != 0 or count < 0xff00:
            raise ValueError("Invalid extended ELF section count")
    if table + count * entsize > len(obj):
        raise ValueError("Invalid ELF section table")
    headers = memoryview(obj)[table:table + count * entsize]
    for _, kind, _, _, off, size, link, _, _, stride in section.iter_unpack(headers):
        if kind != 2:
            continue
        if link >= count or stride != 24 or size % stride or off + size > len(obj):
            raise ValueError("Invalid ELF symbol table")
        string_section = section.unpack_from(headers, link * entsize)
        strings, length = string_section[4:6]
        if string_section[1] != 3 or strings + length > len(obj):
            raise ValueError("Invalid ELF string table")
        defined, missing = set(), set()
        for n, info, _, sec, _, _ in struct.iter_unpack("<IBBHQQ", memoryview(obj)[off:off+size]):
            if not n or info >> 4 == 0:
                continue
            end = obj.find(b"\0", strings + n, strings + length)
            if end < 0:
                raise ValueError("Invalid ELF symbol name")
            symbol = obj[strings+n:end].decode("ascii")
            (defined if sec else missing).add(symbol)
        return defined, missing
    raise ValueError("The compiler output has no symbol table")


def write_atomic(path, data):
    if native is not None:
        native.write_atomic(path, data)
        return
    part = path + ".partial"
    stream = open(part, "wb")
    try:
        with stream:
            if stream.write(data) != len(data):
                raise OSError("Incomplete build output")
            # Match the console writer. Only sync completed outputs and
            # receipts, not every reusable compiler unit.
            name = os.path.basename(path)
            if (name.startswith(("main.", "subsdk0.", "sdk."))
                    or name in ("game.so", "ssu-build.json", "plugins-build.json")):
                stream.flush()
                os.fsync(stream.fileno())
        os.replace(part, path)
    except BaseException:
        try:
            os.unlink(part)
        except OSError:
            pass
        raise


def cached_unit(folder, name, raw_hash, compiler, abi):
    try:
        with reader(os.path.join(folder, name + ".json")) as stream:
            record = json.loads(stream.read())
        if record["input"] != raw_hash:
            return None
        from cache_compat import compatible
        if not compatible(record["abi"], abi):
            return None
        with reader(os.path.join(folder, name + ".o")) as stream:
            obj = stream.read()
        if compiler.sha256(obj).hex() != record["object"]:
            return None
        return obj, record
    except (OSError, ValueError, KeyError, TypeError):
        return None


def compile_cached(folder, name, source, cpp, compiler, abi, compact=False):
    digest = compiler.sha256(source.encode()).hex()
    saved = cached_unit(folder, name, digest, compiler, abi)
    if saved:
        return saved[0]
    obj = compiler.compile_unit(source, cpp, True) if compact else compiler.compile_unit(source, cpp)
    record = {"abi": abi, "input": digest, "object": compiler.sha256(obj).hex()}
    write_atomic(os.path.join(folder, name + ".o"), obj)
    write_atomic(os.path.join(folder, name + ".json"), json.dumps(record).encode())
    return obj

