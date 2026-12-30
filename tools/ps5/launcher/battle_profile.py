"""Private PS5 profiling unit. Compiled locally from the verified 13.0.5 update.

Keep the normal compiler, its module objects and plugin hooks intact. The player
interface selects this alternative body only for the existing battle-tree wrap.
"""
import re

from boot_layout import BASES, BUILD_IDS

# Follow the sixth outer site through its final handoff to the live method.
SITES = (0x3725080, 0x37250F0, 0x37251C4, 0x3725270, 0x3725318, 0x3725344, 0x3725354,
         0x37254C8, 0x37254F4, 0x37244FC, 0x37256E4, 0x3725718, 0x3725828, 0x37258C4,
         0x3725978, 0x3725A28, 0x3725B84, 0x3725C78, 0x3725C88, 0x3725E50, 0x3725EE0)
UNITS = ((0x3725030, 0x4D4), (0x3724AB0, 0x16C), (0x3724430, 0x11C),
         (0x3725510, 0x21C), (0x3725730, 0x86C))
BASE = BASES["main"]
ROOT, SIZE = 0x17F3040, 0x5D0
DISPATCH = (0x17F2FA0, 12)
METHODS = ((0x1850930, 292), (0x1850D80, 292), (0x1851480, 260), (0x1851A70, 288),
           (0x1851E50, 288), (0x1852250, 288), (0x18525B0, 288), (0x1853EB0, 292))
RESUMES = (0x7C, 0xB0, 0xE8)
# Test 25 retains the outer IDs. Child i uses 29+i and 138 measures the
# remaining work of the entire step. Number by call instruction, not callee.
CALLBACK = (0x1850F60, 68)
STEP = (0x135F570, 7616)
CHILD_BASE = 29
CALLBACK_SYMBOL = f"f_{BASE + CALLBACK[0]:x}"
STEP_SYMBOL = f"f_{BASE + STEP[0]:x}"
CALLBACK_GATE = ("{ GuestFn *actual_ = rt_lookup(t_); "
                 f"if (t_ == 0x{BASE + CALLBACK[0]:x}ull && actual_ == {CALLBACK_SYMBOL}) "
                 "actual_ = ssu_profile_callback; ssu_job_call(c,t_,6u,actual_); }")
# Verified 13.0.5 return offsets relative to STEP and main-relative direct
# destinations. None means the original runtime lookup selects the function.
STEP_CALLS = (
    (0x44, None), (0x74, None), (0x98, None), (0xB4, 0x16d5e50),
    (0x144, 0x39c19c0), (0x1A0, 0x39c19d0), (0x1B4, 0x16d7730), (0x1C4, 0x135b810),
    (0x1FC, None), (0x21C, None), (0x260, 0x39c19c0), (0x2AC, 0x39c19d0),
    (0x308, None), (0x32C, 0x1755e30), (0x364, 0x39c19c0), (0x3C0, 0x39c19d0),
    (0x5B8, None), (0x5DC, 0x3a9ab0), (0x638, None), (0x66C, 0x3a9ab0),
    (0x684, None), (0x700, 0x175b360), (0x714, 0x175b760), (0x878, 0x175a230),
    (0xBA0, 0x179eec0), (0xC40, 0x1754be0), (0xCE8, 0x1696040), (0xD58, 0x15547e0),
    (0xE1C, 0x1696040), (0xE4C, 0x16b6a10), (0xEF0, 0x177ffc0), (0x1454, 0x32632a0),
    (0x1478, 0x32631a0), (0x149C, 0x15678e0), (0x14A8, 0x15678e0), (0x154C, 0x1754d50),
    (0x1568, 0x1754fd0), (0x1684, 0x39c06b0), (0x1694, 0x1764000), (0x16B0, 0x1c0),
    (0x16BC, 0x39c06c0), (0x16D4, 0x39c06b0), (0x16DC, 0x1764000), (0x16F8, 0x1c0),
    (0x1704, 0x39c06c0), (0x174C, 0x32e3c50), (0x1794, 0x32e38d0), (0x17A0, 0x366ac20),
    (0x1820, 0x392eb40), (0x1A10, 0x39c06b0), (0x1A18, 0x1764000), (0x1A34, 0x1c0),
    (0x1A40, 0x39c06c0), (0x1A50, 0x39c06b0), (0x1A58, 0x1764000), (0x1A74, 0x1c0),
    (0x1A80, 0x39c06c0), (0x1A98, 0x39c06b0), (0x1AA0, 0x1764000), (0x1ABC, 0x1c0),
    (0x1AC8, 0x39c06c0), (0x1AD8, 0x39c06b0), (0x1AE0, 0x1764000), (0x1AFC, 0x1c0),
    (0x1B08, 0x39c06c0), (0x1B18, 0x39c06b0), (0x1B20, 0x1764000), (0x1B3C, 0x1c0),
    (0x1B48, 0x39c06c0), (0x1B58, 0x39c06b0), (0x1B68, 0x1764000), (0x1B84, 0x1c0),
    (0x1B90, 0x39c06c0), (0x1BA8, 0x39c06b0), (0x1BB0, 0x1764000), (0x1BCC, 0x1c0),
    (0x1BD8, 0x39c06c0), (0x1BE8, 0x39c06b0), (0x1BF0, 0x1764000), (0x1C0C, 0x1c0),
    (0x1C18, 0x39c06c0), (0x1C28, 0x39c06b0), (0x1C30, 0x1764000), (0x1C4C, 0x1c0),
    (0x1C58, 0x39c06c0), (0x1C68, 0x39c06b0), (0x1C70, 0x1764000), (0x1C8C, 0x1c0),
    (0x1C98, 0x39c06c0), (0x1CA8, 0x39c06b0), (0x1CB0, 0x1764000), (0x1CCC, 0x1c0),
    (0x1CD8, 0x39c06c0), (0x1CE8, 0x39c06b0), (0x1CF8, 0x39c06c0), (0x1D08, 0x39c06b0),
    (0x1D10, 0x1764000), (0x1D2C, 0x1c0), (0x1D38, 0x39c06c0), (0x1D48, 0x39c06b0),
    (0x1D50, 0x1764000), (0x1D6C, 0x1c0), (0x1D78, 0x39c06c0), (0x1D88, 0x39c06b0),
    (0x1D98, 0x39c06c0), (0x1DA8, 0x39c06b0), (0x1DB8, 0x39c06c0), (0x1DC0, 0x39c2650),
)

# Test 26. Each tuple identifies a verified function, size and its calls in
# instruction order. Offsets are saved returns within that function. A None
# destination is looked up at runtime. The first 14 sites are directly inside
# step call 9. Shared helpers keep a single site list across all callers.
DEEP_BASE = 138
DEEP_UNITS = (
    (0x135ca00, 684, (
        (0x54, 0x15435c0), (0x80, None), (0x94, None), (0xe0, 0x14a2cd0),
        (0x16c, None), (0x174, 0x39c2670), (0x21c, 0x137b3f0), (0x230, None),
        (0x250, 0x39c06b0), (0x260, 0x39c06c0), (0x270, 0x39c06b0), (0x278, 0x1764000),
        (0x294, 0x1c0), (0x2a0, 0x39c06c0),
    )),
    (0x15435c0, 336, (
        (0x138, None),
    )),
    (0x137b3f0, 504, (
        (0xe4, None), (0x1b8, None), (0x1f8, 0x39c2650),
    )),
    (0x13425f0, 356, (
        (0x3c, 0x15435c0), (0x5c, None), (0x70, None), (0xe4, 0x135a0f0),
        (0x11c, None), (0x124, 0x39c2670),
    )),
    (0x13427f0, 32, (
        (0x18, 0x14f8940),
    )),
    (0x13433e0, 172, (
        (0x58, 0x135a0f0),
    )),
    (0x13437b0, 488, (
        (0xc8, 0x135a0f0), (0x1e4, 0x39c1330), (0x1e8, 0x39c2650),
    )),
    (0x135d5c0, 172, (
        (0x20, 0x150fa90), (0x58, 0x135a0f0),
    )),
    (0x135d940, 184, (
        (0x64, 0x135a0f0),
    )),
    (0x14abc60, 144, (
        (0x3c, 0x135a0f0),
    )),
    (0x14abeb0, 172, (
        (0x20, 0x150e5f0), (0x58, 0x135a0f0),
    )),
    (0x14ac060, 172, (
        (0x20, 0x150e5f0), (0x58, 0x135a0f0),
    )),
    (0x14ac1a0, 392, (
        (0x44, 0x15435c0), (0x70, None), (0xa4, None), (0x108, 0x135a0f0),
        (0x140, None), (0x148, 0x39c2670),
    )),
    (0x14ac6d0, 556, (
        (0x40, 0x353c9b0), (0xa0, 0x135a0f0), (0xfc, 0x39c5ef0), (0x178, None),
        (0x1a0, 0x39c19c0), (0x1e8, 0x39c19d0),
    )),
    (0x14ac9d0, 144, (
        (0x3c, 0x135a0f0),
    )),
    (0x14acb90, 336, (
        (0x24, 0x150f300), (0x90, 0x23ee510), (0xc4, None), (0xf8, 0x135a0f0),
    )),
    (0x14acd30, 6796, (
        (0x30, 0x14f8940), (0x58, None), (0x68, None), (0x94, None),
        (0xa8, 0x14c08b0), (0xc8, None), (0xec, None), (0x10c, None),
        (0x340, None), (0x364, None), (0x378, 0x14ba030), (0x3b4, None),
        (0x40c, None), (0x414, 0x39c2670), (0x450, None), (0x458, 0x39c2670),
        (0x4a0, 0x3737a20), (0x4ac, 0x3737a20), (0x4ec, None), (0x50c, 0x14b7d40),
        (0x520, 0x13bb670), (0x534, None), (0x560, None), (0x614, 0x138b5c0),
        (0x624, None), (0x6cc, 0x17d1480), (0x6fc, 0x377a280), (0x714, None),
        (0x864, None), (0x8a4, None), (0x8bc, None), (0xa70, 0x24076d0),
        (0xafc, None), (0xb0c, None), (0xb44, None), (0xb4c, 0x39c2670),
        (0x18bc, 0x39c06b0), (0x18c4, 0x1764000), (0x18e0, 0x1c0), (0x18ec, 0x39c06c0),
        (0x18fc, 0x39c06b0), (0x1904, 0x1764000), (0x1920, 0x1c0), (0x192c, 0x39c06c0),
        (0x1a8c, 0x39c2650),
    )),
    (0x14ae8f0, 172, (
        (0x20, 0x14f7230), (0x58, 0x135a0f0),
    )),
    (0x14aea20, 184, (
        (0x64, 0x135a0f0),
    )),
    (0x14aeed0, 1216, (
        (0x6c, None), (0x210, None), (0x254, None), (0x2a0, 0x65bd80),
        (0x320, None), (0x34c, 0x3a9ab0), (0x368, None), (0x37c, None),
        (0x3b0, None), (0x3cc, 0x3a9ab0), (0x3e8, None), (0x3fc, None),
        (0x418, 0x14b7fc0), (0x450, 0x135a0f0), (0x4c0, 0x39c2650),
    )),
    (0x14af400, 216, (
        (0x58, 0x135a0f0), (0xbc, 0x39c06b0), (0xd0, 0x39c06c0),
    )),
    (0x14af550, 216, (
        (0x58, 0x135a0f0), (0xbc, 0x39c06b0), (0xd0, 0x39c06c0),
    )),
    (0x14af8a0, 644, (
        (0x3c, None), (0x9c, None), (0xe0, 0x14b9b40), (0x110, 0x135a0f0),
        (0x180, 0x177f740), (0x198, 0x24076d0), (0x27c, None), (0x284, 0x39c2650),
    )),
    (0x14b0370, 964, (
        (0x44, None), (0x70, None), (0x9c, None), (0xd8, 0x135a0f0),
        (0x1a8, 0x177e8f0), (0x1e0, None), (0x1fc, 0x1b5d600), (0x214, 0x24076d0),
        (0x280, 0x1b5d520), (0x2a8, None), (0x2b8, None), (0x2fc, None),
        (0x33c, None), (0x3b0, None), (0x3c4, 0x39c2650),
    )),
    (0x14b17f0, 144, (
        (0x3c, 0x135a0f0),
    )),
    (0x14d3790, 356, (
        (0x3c, 0x15435c0), (0x5c, None), (0x70, None), (0xe4, 0x135a0f0),
        (0x11c, None), (0x124, 0x39c2670),
    )),
    (0x14d3980, 144, (
        (0x3c, 0x135a0f0),
    )),
    (0x14d3aa0, 172, (
        (0x20, 0x150e5f0), (0x58, 0x135a0f0),
    )),
    (0x14d3cd0, 228, (
        (0x40, 0x32e5a30), (0x70, 0x135a0f0), (0xd0, 0x39c06b0), (0xe0, 0x39c06c0),
    )),
    (0x14d3f70, 208, (
        (0x30, 0x353c9b0), (0x78, 0x135a0f0),
    )),
    (0x14d4120, 208, (
        (0x30, 0x353c9b0), (0x78, 0x135a0f0),
    )),
    (0x14d43a0, 208, (
        (0x30, 0x353c9b0), (0x78, 0x135a0f0),
    )),
    (0x14d44f0, 160, (
        (0x14, 0x1502f60), (0x4c, 0x135a0f0),
    )),
    (0x14d4630, 340, (
        (0x38, 0x1502bd0), (0x78, 0x135a0f0), (0xd0, 0x135a0f0),
    )),
    (0x14d48c0, 308, (
        (0x24, 0x150f300), (0xa8, None), (0xdc, 0x135a0f0),
    )),
    (0x14d5340, 32, (
        (0x18, 0x14f8940),
    )),
    (0x14d5690, 488, (
        (0x3c, 0x15435c0), (0x5c, None), (0x90, None), (0xc4, 0x51a110),
        (0xfc, None), (0x164, 0x135a0f0), (0x19c, None), (0x1a4, 0x39c2670),
        (0x1e8, 0x39c2650),
    )),
    (0x14d5ab0, 208, (
        (0x30, 0x353c9b0), (0x78, 0x135a0f0),
    )),
    (0x14d5c10, 392, (
        (0x44, 0x15435c0), (0x70, None), (0xa4, None), (0x108, 0x135a0f0),
        (0x140, None), (0x148, 0x39c2670),
    )),
    (0x14d5e30, 172, (
        (0x20, 0x14f7230), (0x58, 0x135a0f0),
    )),
    (0x14d5fd0, 144, (
        (0x3c, 0x135a0f0),
    )),
    (0x151a2a0, 172, (
        (0x20, 0x150f300), (0x58, 0x135a0f0),
    )),
    (0x151b150, 516, (
        (0x2c, 0x14f8940), (0x4c, 0x15435c0), (0x78, None), (0x8c, None),
        (0xc8, None), (0x1a8, None), (0x1b0, 0x39c2670), (0x1f0, None),
    )),
    (0x151f2e0, 356, (
        (0x3c, 0x15435c0), (0x5c, None), (0x70, None), (0xe4, 0x135a0f0),
        (0x11c, None), (0x124, 0x39c2670),
    )),
    (0x151f500, 196, (
        (0x30, 0x150fa90), (0x70, 0x135a0f0),
    )),
    (0x151f650, 144, (
        (0x3c, 0x135a0f0),
    )),
    (0x151f770, 172, (
        (0x20, 0x150e5f0), (0x58, 0x135a0f0),
    )),
    (0x151f8a0, 160, (
        (0x14, 0x1502f60), (0x4c, 0x135a0f0),
    )),
    (0x151f9e0, 340, (
        (0x38, 0x1502bd0), (0x78, 0x135a0f0), (0xd0, 0x135a0f0),
    )),
    (0x151fc70, 308, (
        (0x24, 0x150f300), (0xa8, None), (0xdc, 0x135a0f0),
    )),
    (0x151fe80, 392, (
        (0x44, 0x15435c0), (0x70, None), (0xa4, None), (0x108, 0x135a0f0),
        (0x140, None), (0x148, 0x39c2670),
    )),
    (0x1520030, 32, (
        (0x18, 0x14f8940),
    )),
    (0x1520120, 172, (
        (0x20, 0x14f7230), (0x58, 0x135a0f0),
    )),
    (0x135a0f0, 2956, (
        (0x8c, 0x392e290), (0xb8, None), (0xc8, 0x392e290), (0x15c, 0x392e290),
        (0x198, None), (0x1a8, 0x392e290), (0x1f8, 0x392e290), (0x228, None),
        (0x238, 0x392e290), (0x254, 0x392e290), (0x288, None), (0x298, 0x392e290),
        (0x34c, 0x39c00a0), (0x380, 0x392e290), (0x3ac, None), (0x3bc, 0x392e290),
        (0x4dc, 0x392eb40), (0x510, 0x392eb40), (0x544, None), (0x554, 0x392e290),
        (0x5b8, 0x39c00a0), (0x5f4, 0x392e290), (0x624, None), (0x634, 0x392e290),
        (0x65c, 0x392eb40), (0x6a4, 0x39c00a0), (0x6e0, 0x392e290), (0x70c, None),
        (0x71c, 0x392e290), (0x7b4, 0x392e290), (0x7e0, None), (0x7f0, 0x392e290),
        (0x928, 0x392eb40), (0x994, 0x39c00a0), (0x9e0, 0x392e290), (0xa0c, None),
        (0xa1c, 0x392e290), (0xaec, 0x392eb40), (0xb54, 0x392eb40), (0xb8c, 0x39c2650),
    )),
)
HOT = DEEP_UNITS[0][0]
HOT_SYMBOL = f"f_{BASE + HOT:x}"
HOT_GATE = ("{ GuestFn *selected_ = rt_lookup(t_); "
            f"if (t_ == 0x{BASE + HOT:x}ull && selected_ == {HOT_SYMBOL}) "
            "selected_ = ssu_profile_deep_0; ssu_job_call(c,t_,38u,selected_); }")

# Saved return offsets in instruction order. The IDs are stable across paths.
INNER = (0x17F308C, 0x17F30A8, 0x17F30C4, 0x17F30DC, 0x17F3114, 0x17F318C,
         0x17F31D4, 0x17F3244, 0x17F326C, 0x17F328C, 0x17F32B8, 0x17F32CC,
         0x17F32E0, 0x17F339C, 0x17F33C0, 0x17F340C, 0x17F3434, 0x17F3478,
         0x17F349C, 0x17F357C, 0x17F35BC, 0x17F35C8)
DIRECT = {5: 0x39C0A80, 6: 0x392EB40, 13: 0x16BB130,
          19: 0x175E350, 20: 0x17F4BB0, 22: 0x3726AF0}
ORIGINAL = f"f_{BASE + ROOT:x}"
TAIL_LOOKUP = "GuestFn *t_ = rt_lookup(x_2);"
TAIL_RETURN = "__attribute__((musttail)) return t_(c);"
TAIL_DISPATCH = "GuestFn *t_ = ssu_profile_tail;"
GATE = ("{ GuestFn *actual_ = rt_lookup(t_); "
        f"if (t_ == 0x{BASE + ROOT:x}ull && actual_ == {ORIGINAL}) "
        "ssu_job_call(c,t_,28u,ssu_profile_update); "
        "else ssu_job_call(c,t_,29u,actual_); }")


def instrument(source):
    names = {f"f_{BASE + entry:x}": "ssu_profile_tree" if not i else f"ssu_profile_branch_{i}"
             for i, (entry, _) in enumerate(UNITS)}
    for name, local in names.items():
        if source.count("void " + name + "(Cpu *c) {") != 1:
            raise ValueError("Unexpected battle function")
        source = re.sub(r"\b" + name + r"\b", local, source)
    call = "rt_lookup(t_)(c);"
    seen = set()
    lines = source.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if call not in line:
            continue
        saved = re.findall(r"(?:x_30|X\(30\)|c->x\[30\]) = (0x[0-9a-fA-F]+)ull;", line)
        if len(saved) != 1 or line.count(call) != 1:
            raise ValueError("Unrecognized battle job")
        offset = int(saved[0], 16) - BASE
        if offset not in SITES or offset in seen:
            raise ValueError("Unexpected battle job site")
        seen.add(offset)
        if offset == SITES[5]:
            # Keep every other dispatch unchanged. A redirected call runs
            # exactly what the loader resolved and is reported separately.
            lines[i] = line.replace(call, GATE)
    text = "".join(lines)
    if len(seen) != 21 or text.count("rt_lookup(t_)") != 21 or text.count("return t_(c)") != 1:
        raise ValueError("Battle job site coverage changed")
    helper = "void ssu_profile_branch_1(Cpu *c) {"
    if "return t_(c)" not in text.split(helper, 1)[1].split("\n}", 1)[0]:
        raise ValueError("Unexpected battle tail call")
    return ('#include "recomp.h"\nvoid ssu_job_call(Cpu *, u64, unsigned, GuestFn *);\n'
            f'GuestFn {ORIGINAL};\nGuestFn ssu_profile_update;\n' + text + '\n')


def instrument_inner(source):
    """Validate the Test 23 body. Only the final handoff needs a probe here."""
    if source.count(f"void {ORIGINAL}(Cpu *c) {{") != 1 or source.count(ORIGINAL) != 2:
        raise ValueError("Unexpected inner battle function")
    lines = source.splitlines(keepends=True)
    seen = set()
    tail = False
    for i, line in enumerate(lines):
        if TAIL_RETURN in line:
            # This branch spills the destination into x2 before returning.
            # Keep its musttail and pass the destination through Cpu, with
            # no shared state between nested calls, threads or unwinds.
            if (tail or line.count(TAIL_LOOKUP) != 1 or line.count(TAIL_RETURN) != 1
                    or not re.search(r"rt_lookup\(x_2\);.*c->x\[2\] = x_2;.*return t_\(c\);", line)
                    or line.count("c->x[2] =") != 1 or re.search(r"\bx_2\s*=(?!=)", line)):
                raise ValueError("Unexpected inner tail dispatch")
            lines[i] = line.replace(TAIL_LOOKUP, TAIL_DISPATCH)
            tail = True
            continue
        calls = re.findall(r"(?:f_[0-9a-f]+|rt_lookup\(t_\))\(c\);", line)
        if not calls:
            continue
        saved = re.findall(r"\bx_30 = (0x[0-9a-fA-F]+)ull;", line)
        if len(calls) != 1 or len(saved) != 1:
            raise ValueError("Ambiguous inner battle call")
        offset = int(saved[0], 16) - BASE
        if offset not in INNER or offset in seen:
            raise ValueError("Unexpected inner battle site")
        seen.add(offset)
        site = 1 + INNER.index(offset)
        if site in DIRECT:
            at = BASE + DIRECT[site]
            run = f"f_{at:x}"
        else:
            run = "rt_lookup(t_)"
        if calls[0] != run + "(c);":
            raise ValueError("Inner battle target changed")
    if (seen != set(INNER) or not tail or source.count("rt_lookup(") != 17
            or source.count("return t_(c);") != 1):
        raise ValueError("Inner battle coverage changed")
    body = re.sub(r"\b" + ORIGINAL + r"\b", "ssu_profile_update", "".join(lines))
    return "static void ssu_profile_tail(Cpu *);\n" + body


def instrument_dispatch(source):
    """Retain the original dispatcher's register loads, spills and tail call."""
    symbol = f"f_{BASE + DISPATCH[0]:x}"
    if (source.count(f"void {symbol}(Cpu *c) {{") != 1 or source.count(symbol) != 2
            or source.count(TAIL_LOOKUP) != 1 or source.count(TAIL_RETURN) != 1
            or source.count("rt_lookup(") != 1
            or not re.search(r"rt_lookup\(x_2\); c->x\[2\] = x_2; c->x\[8\] = x_8;\s*"
                             + re.escape(TAIL_RETURN), source)):
        raise ValueError("Unexpected method dispatch")
    body = source.replace(symbol, "ssu_profile_dispatch").replace(
        TAIL_LOOKUP, "GuestFn *t_ = ssu_profile_route;")
    return ("static void ssu_profile_route(Cpu *);\n" + body + "\n"
            f"GuestFn {symbol};\n"
            "static void ssu_profile_tail(Cpu *c) { u64 dst_ = c->x[2]; "
            "GuestFn *actual_ = rt_lookup(dst_); "
            f"if (dst_ == 0x{BASE + DISPATCH[0]:x}ull && actual_ == {symbol}) "
            "actual_ = ssu_profile_dispatch; ssu_job_call(c,dst_,27u,actual_); }\n")


def instrument_method(source, index):
    """Assign unique IDs in method order. Preserve resolved callback pointers."""
    entry, _ = METHODS[index]
    name = f"f_{BASE + entry:x}"
    if (source.count(name) != 2 or source.count(f"void {name}(Cpu *c) {{") != 1
            or source.count("rt_lookup(") != len(RESUMES)):
        raise ValueError("Unexpected method body")
    lines = source.splitlines(keepends=True)
    call = "rt_lookup(t_)(c);"
    seen = set()
    for i, line in enumerate(lines):
        if call not in line:
            continue
        saved = re.findall(r"\bx_30 = (0x[0-9a-fA-F]+)ull;", line)
        if line.count(call) != 1 or len(saved) != 1:
            raise ValueError("Ambiguous callback")
        resume = int(saved[0], 16) - BASE - entry
        if resume not in RESUMES or resume in seen:
            raise ValueError("Unexpected callback site")
        seen.add(resume)
        site = index * len(RESUMES) + RESUMES.index(resume) + 1
        timed = CALLBACK_GATE if site == 6 else f"ssu_job_call(c,t_,{site}u,rt_lookup(t_));"
        lines[i] = line.replace(call, timed)
    if seen != set(RESUMES):
        raise ValueError("Incomplete callback coverage")
    return "".join(lines).replace(name, f"ssu_profile_method_{index}") + "\n"


def instrument_step(source):
    """Validate all 108 sites and preserve the exact call at each one."""
    if (source.count(f"void {STEP_SYMBOL}(Cpu *c) {{") != 1
            or source.count(STEP_SYMBOL) != 2 or len(STEP_CALLS) != 108
            or source.count("rt_lookup(") != 9 or "musttail" in source):
        raise ValueError("Unexpected battle step")
    lines = source.splitlines(keepends=True)
    seen = 0
    for i, line in enumerate(lines):
        lr = re.findall(r"(?:\bx_30|X\(30\)|c->x\[30\]) = (0x[0-9a-fA-F]+)ull;", line)
        calls = re.findall(r"\b(?:f_[0-9a-f]+|rt_lookup\(t_\))\(c\);", line)
        if not lr and not calls:
            continue
        if len(lr) != 1 or len(calls) != 1 or seen >= len(STEP_CALLS):
            raise ValueError("Ambiguous battle step call")
        resume, target = STEP_CALLS[seen]
        if int(lr[0], 16) != BASE + STEP[0] + resume:
            raise ValueError("Battle step call location changed")
        seen += 1
        if target is None:
            label, run = "t_", "rt_lookup(t_)"
        else:
            label, run = f"0x{BASE + target:x}ull", f"f_{BASE + target:x}"
        if calls[0] != run + "(c);":
            raise ValueError("Battle step target changed")
        if seen == 9 and target is not None:
            raise ValueError("Expected an indirect step call at site 9")
        timed = HOT_GATE if seen == 9 else f"ssu_job_call(c,{label},{CHILD_BASE+seen}u,{run});"
        lines[i] = line.replace(calls[0], timed)
    if seen != len(STEP_CALLS):
        raise ValueError("Incomplete battle step")
    return "".join(lines).replace(STEP_SYMBOL, "ssu_profile_step") + "\n"


def deep_call(site, target):
    if target is None:
        # Resolve exactly once. Only substitute a copy if the original function
        # is still selected. Runtime overrides must retain their own behavior.
        return f"ssu_job_call(c,t_,{site}u,ssu_deep_target(t_,rt_lookup(t_)));"
    run = DEEP_NAMES.get(target, f"f_{BASE+target:x}")
    return f"ssu_job_call(c,0x{BASE+target:x}ull,{site}u,{run});"


DEEP_NAMES = {entry: f"ssu_profile_deep_{i}" for i, (entry, _, _) in enumerate(DEEP_UNITS)}


def instrument_deep(source, entry, specs, first):
    """Verify and time each pair of saved return and actual call in a private copy."""
    name = f"f_{BASE+entry:x}"
    header = f"void {name}(Cpu *c) {{"
    if (source.count(header) != 1 or source.count(name) != 2 or "musttail" in source
            or source.count("rt_lookup(") != sum(t is None for _, t in specs)):
        raise ValueError("Unexpected deep battle method")
    lines = source.splitlines(keepends=True)
    seen = 0
    for i, line in enumerate(lines):
        saved = re.findall(r"(?:\bx_30|X\(30\)|c->x\[30\]) = (0x[0-9a-fA-F]+)ull;", line)
        calls = re.findall(r"\b(?:f_[0-9a-f]+|rt_lookup\(t_\))\(c\);", line)
        if not saved and not calls:
            continue
        if len(calls) != 1 or len(saved) != 1 or seen >= len(specs):
            raise ValueError("Ambiguous deep call")
        resume, dest = specs[seen]
        expected = "rt_lookup(t_)" if dest is None else f"f_{BASE + dest:x}"
        if int(saved[0], 16) != BASE + entry + resume or calls[0] != expected + "(c);":
            raise ValueError("Unexpected deep call location or destination")
        lines[i] = line.replace(calls[0], deep_call(first + seen, dest))
        seen += 1
    if seen != len(specs):
        raise ValueError("Incomplete deep method coverage")
    return "".join(lines).replace(header, f"void {DEEP_NAMES[entry]}(Cpu *c) {{") + "\n"


def deep_code(translate):
    """Share each verified method across callers without altering public symbols."""
    if (len(DEEP_NAMES) != 54 or len(DEEP_UNITS) != len(DEEP_NAMES)
            or len(DEEP_UNITS[0][2]) != 14 or HOT != 0x135ca00):
        raise ValueError("Unexpected deep battle profile")
    decl = [f"GuestFn {HOT_SYMBOL};"]
    cases, bodies = [], []
    first = DEEP_BASE + 1
    for entry, size, calls in DEEP_UNITS:
        local = DEEP_NAMES[entry]
        decl.append(f"GuestFn {local};")
        # The first three and the last are reached by specific enclosing
        # calls. Only the 50 candidate methods use this virtual dispatch.
        if entry not in (HOT, 0x15435c0, 0x137b3f0, 0x135a0f0):
            old = f"f_{BASE+entry:x}"
            decl.append(f"GuestFn {old};")
            cases.append(f"case 0x{BASE+entry:x}ull: return fn == {old} ? {local} : fn;")
        bodies.append(instrument_deep(translate((entry, size)), entry, calls, first))
        first += len(calls)
    if first != 412 or len(cases) != 50:
        raise ValueError("Incomplete deep battle profile")
    return "\n".join(decl + [
        "static GuestFn *ssu_deep_target(u64 dst, GuestFn *fn) { switch (dst) {",
        *cases, "default: return fn; } }\n", *bodies])


def instrument_callback(source):
    """Visit the timed step through the real callback's direct call only."""
    call = STEP_SYMBOL + "(c);"
    if (source.count(f"void {CALLBACK_SYMBOL}(Cpu *c) {{") != 1
            or source.count(CALLBACK_SYMBOL) != 2 or source.count(call) != 1
            or not any(call in line and f"0x{BASE + CALLBACK[0] + 20:x}ull" in line.lower()
                       for line in source.splitlines())):
        raise ValueError("Unexpected battle callback")
    timed = f"ssu_job_call(c,0x{BASE+STEP[0]:x}ull,138u,ssu_profile_step);"
    return (source.replace(CALLBACK_SYMBOL, "ssu_profile_callback").replace(call, timed)
            + f"\nGuestFn {CALLBACK_SYMBOL};\n")


def route_code():
    # One lookup per invocation. An unrecognized or redirected method is
    # timed under a separate label and always runs the original destination.
    declarations, cases = [], []
    for i, (entry, _) in enumerate(METHODS):
        name = f"f_{BASE + entry:x}"
        declarations.append(f"GuestFn {name};")
        cases.append(f"case 0x{BASE + entry:x}ull: if (actual_ == {name}) {{ "
                     f"ssu_job_call(c,dst_,25u,ssu_profile_method_{i}); return; }} break;")
    return "\n".join(declarations + [
        "static void ssu_profile_route(Cpu *c) { u64 dst_ = c->x[2];",
        "GuestFn *actual_ = rt_lookup(dst_); switch (dst_) {", *cases,
        "} ssu_job_call(c,dst_,26u,actual_); }\n"])


def profile_units(engine, inline, outer):
    from full_program import unit_text, inline_points_in

    def translate(pair):
        entry, size = pair
        engine.inline = inline_points_in(inline, [pair])
        if (engine.inline or entry in engine.forward or entry in engine.hookable
                or any(entry <= k < entry + size for k in engine.patches)):
            raise ValueError("Battle method has a hook or patch")
        body, cpp, _, bad = unit_text(engine, [pair])
        if cpp or bad:
            raise ValueError(f"Incomplete battle method translation at {entry:x}")
        return body

    blocks = [instrument(outer), instrument_inner(translate((ROOT, SIZE))),
              instrument_dispatch(translate(DISPATCH)),
              deep_code(translate), instrument_step(translate(STEP)),
              instrument_callback(translate(CALLBACK))]
    blocks.extend(instrument_method(translate(pair), i) for i, pair in enumerate(METHODS))
    return "\n".join(blocks + [route_code()])


def build_source(raw, digest):
    import recomp
    from eh import landing_pads
    from funcs import functions
    from lift import Lifter
    from nso import Module
    from full_program import unit_text, inline_points_in
    module = Module("main", raw=raw, digest=digest)
    if not module.verified or module.build_id != BUILD_IDS["main"]:
        raise ValueError("Battle profiling needs the verified 13.0.5 main module")
    # Include PLT entries just as the full program does. The shared battle
    # helper calls imported routines outside the exception frame table.
    found, ranges = functions(module)
    sizes = dict(ranges)
    required = UNITS + ((ROOT, SIZE), DISPATCH) + METHODS + (CALLBACK, STEP)
    required += tuple((a, n) for a, n, _ in DEEP_UNITS)
    if any(sizes.get(a) != n for a, n in required):
        raise ValueError("Battle function sizes changed")
    entries = {a for a, _ in required}
    jumps = recomp.setjmp_targets(module)
    slots = recomp.hookables(BASE, jumps)
    if entries & (slots | set(recomp.hookable("main"))):
        raise ValueError("Battle profile conflicts with a hook")
    # Only the private copies get distinct names. External calls keep the
    # regular link symbols, including their wrappers and dispatch slots.
    engine = Lifter(module.image, set(found), base=BASE, setjmp=jumps, pads=landing_pads(module),
                    hookable=slots, patches=recomp.code_patches(module, "main"),
                    inline=inline_points_in(recomp.inline_points("main"), sorted(UNITS)))
    text, cpp, _, bad = unit_text(engine, UNITS)
    if cpp or bad:
        raise ValueError("Unexpected battle unit or incomplete translation")
    return profile_units(engine, recomp.inline_points("main"), text)


def compile_jobs(archive, native, cache, abi):
    from startup_build import compile_cached, object_symbols
    native.progress("Preparing battle timers for 273 deeper calls")
    source = build_source(archive.read_module("main"), native.sha256)
    obj = compile_cached(cache, "battle-jobs", source, False, native, abi, compact=True)
    defined, missing = object_symbols(obj)
    expected = {"ssu_profile_tree", "ssu_profile_update", "ssu_profile_dispatch"}
    expected.update(f"ssu_profile_method_{i}" for i in range(len(METHODS)))
    expected.update(("ssu_profile_callback", "ssu_profile_step"))
    expected.update(f"ssu_profile_deep_{i}" for i in range(len(DEEP_UNITS)))
    if not expected <= set(defined) or "ssu_job_call" not in missing:
        raise ValueError("Incomplete battle instrumentation")
    return obj
