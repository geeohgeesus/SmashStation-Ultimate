"""Share repeated lifted C statements across the stock fighters in a compilation unit.

Direct calls still refer to the original native entry points. The read-only table
holds operands for statements emitted by the lifter. Each invocation owns its
flags and exclusive-load state, just as it does in the ordinary lifted function.
"""
import re

import recomp
from compact_calls import compact_landing_calls


_OPERAND = re.compile(
    r"\bgoto L_([0-9a-f]+);|\bf_([0-9a-f]+)\b"
    r"|\b(X|RS|RD)\((\d+)\)|c->v\[(\d+)\]"
    r"|\b0x([0-9a-fA-F]+)(ull|u)\b")
_TAIL = re.compile(r"\bTAIL\((f_[0-9a-f]+)\)")
_SPECIAL = re.compile(r'\b(?:switch|case|do|while|break|continue|static|extern|asm|RT_HOOK|'
                      r'RT_SETJMP|rt_setjmp|__try|__except|__attribute__|TAIL)\b|__builtin_')
_TRAP = re.compile(r'rt_trap\(c, 0x[0-9A-Fa-f]+ull, "[a-z ]+"\);')
_LABEL = re.compile(r"\bgoto\b")
_READ = {1: "unsigned char", 2: "uint16_t", 3: "uint32_t", 4: "uint32_t", 8: "uint64_t"}


def _width(value):
    return 1 if value < 256 else 2 if value < 65536 else 4 if value <= 0xffffffff else 8


class FighterOutliner:
    def __init__(self, base, min_steps=20):
        self.base = base
        self.min_steps = min_steps
        self.shapes = {}
        self.targets = {}
        self.program = bytearray()
        self.functions = 0

    def _statement(self, stmt):
        if "__try" in stmt:
            stmt = compact_landing_calls(stmt)
        # Tail calls leave the shared runner. The entry wrapper performs the one
        # native tail call, even across two different units or a native fallback.
        stmt = _TAIL.sub(r"{ return \1; }", stmt)
        stmt = stmt.replace("__attribute__((musttail)) return t_(c);", "return t_;")
        stmt = stmt.replace("return;", "return (GuestFn *)0;")
        if ('"' in stmt and not _TRAP.fullmatch(stmt)) or _SPECIAL.search(stmt):
            return None
        if "for (" in stmt and ("goto" in stmt or "return" in stmt):
            return None
        args = []
        def operand(match):
            label, address, reg, index, vec, literal, suffix = match.groups()
            if label:
                arg = ("label", int(label, 16), 3)
                expr = "{ ip = os_program + %s; continue; }"
            elif address:
                arg = ("target", int(address, 16), 2)
                expr = "os_targets[%s]"
            elif reg or vec is not None:
                arg = ("value", int(index if reg else vec), 1)
                expr = (reg + "(%s)") if reg else "c->v[%s]"
            else:
                value = int(literal, 16)
                if value in (0, 1, 0xffffffff, 0xffffffffffffffff):
                    return match[0]
                if suffix == "ull" and self.base <= value < self.base + 0x1000000:
                    arg = ("value", value - self.base, 3)
                    expr = "(0x%Xull + %%s)" % self.base
                else:
                    arg = ("value", value, _width(value))
                    expr = ("((unsigned long long)%s)" if suffix == "ull" else "((unsigned)%s)")
            args.append(arg)
            return expr % ("a%d" % (len(args) - 1))
        text = _OPERAND.sub(operand, stmt)
        if _LABEL.search(text):
            return None
        return (text, tuple(a[2] for a in args)), args

    def function(self, lifter, start, body):
        if len(body) < self.min_steps:
            return None
        records = []
        for pc, stmt, _ in body:
            record = self._statement(stmt)
            if record is None:
                return None
            records.append((pc, *record))
        labels = {pc for pc, _, _ in records if pc is not None}
        if any(value not in labels for _, _, args in records for kind, value, _ in args if kind == "label"):
            return None

        entry = len(self.program)
        positions, fixups = {}, []
        for pc, shape, args in records:
            if pc is not None:
                positions[pc] = len(self.program)
            opcode = self.shapes.setdefault(shape, len(self.shapes))
            if opcode < 240:
                self.program.append(opcode)
            else:
                self.program.append(240)
                self.program.extend(opcode.to_bytes(2, "little"))
            for kind, value, width in args:
                if kind == "label":
                    fixups.append((len(self.program), value))
                    value = 0
                elif kind == "target":
                    value = self.targets.setdefault(value, len(self.targets))
                self.program.extend(value.to_bytes(width, "little"))
        for at, label in fixups:
            self.program[at:at + 3] = positions[label].to_bytes(3, "little")
        self.functions += 1
        return (f"{lifter.entry(start)} {{\n    GuestFn *next = os_fighter_run(c, {entry}u);\n"
                "    if (next) { __attribute__((musttail)) return next(c); }\n}")

    def definitions(self):
        if not self.program:
            return ""
        lines = [f"GuestFn f_{addr:x};" for addr in self.targets]
        lines += ["static GuestFn *const os_targets[] = {",
                  *[f"    f_{addr:x}," for addr in self.targets], "    (GuestFn *)0", "};",
                  "static const unsigned char os_program[] ="]
        for start in range(0, len(self.program), 256):
            lines.append('"' + "".join("\\%03o" % b for b in self.program[start:start + 256]) + '"')
        lines.append(";")
        for n, ctype in _READ.items():
            lines.append(f"static inline {ctype} os_read{n}(const unsigned char *p) {{")
            if n == 3:
                lines.append("    return p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16);")
            else:
                lines.append(f"    {ctype} v; __builtin_memcpy(&v, p, {n}); return v;")
            lines.append("}")
        lines.extend(["static __attribute__((noinline)) GuestFn *os_fighter_run(Cpu *c, unsigned entry) {",
                      "    u32 nf = 0, zf = 0, cf = 0, vf = 0; u64 ex_a = 0, ex_v = 0, ex_w = 0;",
                      "    const unsigned char *ip = os_program + entry;",
                      "    for (;;) { unsigned op = *ip++;",
                      "        if (op == 240) { op = os_read2(ip); ip += 2; }",
                      "        switch (op) {"])
        for (statement, widths), opcode in self.shapes.items():
            lines.append(f"        case {opcode}: {{")
            offset = 0
            for i, width in enumerate(widths):
                lines.append(f"            const {_READ[width]} a{i} = os_read{width}(ip + {offset});")
                offset += width
            lines.extend([f"            ip += {offset};", "            " + statement, "            break;", "        }"])
        lines += ["        default: __builtin_trap();", "        }", "    }", "}", ""]
        return "\n".join(lines)


def outlined_unit(lifter, group):
    outliner = FighterOutliner(lifter.base)
    previous = lifter.outline
    lifter.outline = outliner
    try:
        source, external, unsupported = recomp.unit_source(lifter, group)
    finally:
        lifter.outline = previous
    if outliner.functions:
        head, rest = source.split("\n\n", 1)
        source = head + "\n\n" + outliner.definitions() + rest
    return source, external, unsupported
