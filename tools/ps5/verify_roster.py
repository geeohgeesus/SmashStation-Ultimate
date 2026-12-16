"""Verify callable fighter code in the final PS5 player, after linker garbage collection."""
import hashlib
import mmap
import re
import struct
import subprocess

from arc_index import NRO_NAMES
from boot_layout import NRO_BASE, NRO_SLOT
from launcher.stock_roster import entry_digest


def player_symbols(nm, elf):
    stock, routines = {}, {}
    guest = re.compile(r"f_([0-9a-f]+)$")
    with subprocess.Popen([nm, "--defined-only", "--format=posix", elf],
                          stdout=subprocess.PIPE, text=True) as proc:
        for line in proc.stdout:
            fields = line.split()
            if len(fields) < 3:
                continue
            name, kind, value = fields[:3]
            if name.startswith(("rt_module_lua2cpp_", "rt_nro_")):
                stock[name] = int(value, 16)
            elif kind in ("t", "T") and (match := guest.fullmatch(name)):
                routines[int(match[1], 16)] = int(value, 16)
        if proc.wait():
            raise ValueError("Could not read symbols from the linked player")
    return stock, routines


class PlayerImage:
    def __init__(self, data):
        self.data = data
        if data[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<HH", data, 16) != (3, 62):
            raise ValueError("Expected a linked x86-64 player PIE")
        start = struct.unpack_from("<Q", data, 32)[0]
        stride, count = struct.unpack_from("<HH", data, 54)
        self.segments = []
        dynamic = {}
        for i in range(count):
            kind, flags, offset, addr, _, size, _, _ = struct.unpack_from("<II6Q", data, start + stride * i)
            if kind == 1:
                self.segments.append((addr, addr + size, offset, flags))
            elif kind == 2:
                dynamic = dict(struct.iter_unpack("<QQ", data[offset:offset + size]))
        if 7 not in dynamic or dynamic.get(9) != 24:
            raise ValueError("The player is missing its relocation table")
        start = self.offset(dynamic[7], dynamic[8])
        relocs = memoryview(data)[start:start + dynamic[8]]
        self.relative = {addr: value for addr, info, value in struct.iter_unpack("<QQq", relocs) if info == 8}

    def offset(self, addr, size, executable=False):
        for start, end, offset, flags in self.segments:
            if start <= addr and addr + size <= end and (not executable or flags & 1):
                return offset + addr - start
        raise ValueError(f"Player address {addr:#x} is outside the expected load segment")

    def number(self, addr, fmt="<Q"):
        return struct.unpack_from(fmt, self.data, self.offset(addr, struct.calcsize(fmt)))[0]

    def pointer(self, addr):
        # This PIE uses R_X86_64_RELATIVE for pointers into the same player.
        if addr not in self.relative:
            raise ValueError(f"Unbound player pointer at {addr:#x}")
        return self.relative[addr]

    def string(self, addr):
        offset = self.offset(addr, 1)
        end = self.data.find(b"\0", offset, offset + 4096)
        if end < 0:
            raise ValueError("Unterminated module name or export in player")
        return self.data[offset:end].decode("ascii")


def verify_source_bindings(name, source, linked):
    """Check the final dispatch and fighter factories against the player's original module."""
    if "entry_offsets_sha256" not in source or "factory_offsets" not in source:
        raise ValueError(f"Run setup again to record the source entries for {name}")
    if (source["build_id"] != linked["build_id"] or source["functions"] != linked["functions"]
            or source["entry_offsets_sha256"] != linked["entry_offsets_sha256"]):
        raise ValueError("The linked game function table differs from the backup for " + name)
    expected, actual = source["factory_offsets"], linked["factory_offsets"]
    if expected != actual or source["factories"] != len(actual):
        mismatch = sorted(k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k))
        raise ValueError(f"The linked fighter factories differ from the backup for {name}: " +
                         ", ".join(mismatch or ["export count"]))


def verify_roster(elf, nm, source_records=None):
    symbols, code = player_symbols(nm, elf)
    expected = sorted("lua2cpp_" + short for short in NRO_NAMES)
    if source_records is not None and set(source_records) != set(expected):
        raise ValueError("The source verification records must cover all stock modules")
    modules = {}
    with open(elf, "rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        image = PlayerImage(data)
        if image.number(symbols["rt_nro_count"], "<I") != len(expected):
            raise ValueError("The linked player has an incomplete stock roster")
        for slot, name in enumerate(expected):
            descriptor = image.pointer(symbols["rt_nro_modules"] + slot * 8)
            base = NRO_BASE + slot * NRO_SLOT
            if (descriptor != symbols.get("rt_module_" + name)
                    or image.string(image.pointer(descriptor)) != name
                    or image.number(descriptor + 8) != base):
                raise ValueError("Incorrect stock module or address slot for " + name)
            table = image.pointer(descriptor + 40)
            count = image.number(descriptor + 48, "<I")
            if not count:
                raise ValueError("No game functions in " + name)
            entries = set()
            for i in range(count):
                addr = image.number(table + i * 16)
                fn = image.pointer(table + i * 16 + 8)
                if not base <= addr < base + NRO_SLOT or addr in entries or code.get(addr) != fn:
                    raise ValueError(f"{name} is missing the compiled entry for {addr:#x}")
                image.offset(fn, 1, executable=True)
                entries.add(addr)
            factories = {}
            count_exports = image.number(descriptor + 64, "<I")
            if count_exports:
                exports = image.pointer(descriptor + 56)
                for i in range(count_exports):
                    symbol = image.string(image.pointer(exports + i * 16))
                    if "create_agent_" in symbol:
                        target = image.number(exports + i * 16 + 8)
                        if target not in entries:
                            raise ValueError(f"{name} has no callable code for {symbol}")
                        if symbol in factories and factories[symbol] != target - base:
                            raise ValueError(f"{name} has conflicting addresses for {symbol}")
                        factories[symbol] = target - base
            modules[name] = {"build_id": image.string(image.pointer(descriptor + 112)),
                             "functions": count, "factories": list(factories), "factory_offsets": factories,
                             "entry_offsets_sha256": entry_digest((a - base for a in entries),
                                                                  lambda data: hashlib.sha256(data).digest())}
            if source_records is not None:
                verify_source_bindings(name, source_records[name], modules[name])
    return modules
