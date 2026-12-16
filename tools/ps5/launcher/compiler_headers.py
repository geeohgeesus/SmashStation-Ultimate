"""Embed only the headers actually required by OpenSmash's generated C."""
import json
from pathlib import Path
import shlex
import subprocess


def compile_headers(compiler, kit, root, work):
    include = kit/"sdk/target/include"
    builtin = Path(subprocess.check_output([compiler[0], "-print-resource-dir"],text=True).strip())/"include"
    roots = [("/br/game", root/"runtime"), ("/br/cxx",include/"c++/v1"), ("/br/include",include), ("/br/builtin",builtin)]
    names = set()
    for language, standard in (("c","gnu11"), ("c++","gnu++20")):
        deps = subprocess.check_output([*compiler, "-x", language, "-std=" + standard, "-M", "-MT", "entry", "-"],
                                       input=('#include "recomp.h"\n#include "hookable.h"\n#include "module.h"\n'
                                              '#include "ps5/fighter_entry.h"\n'), text=True)
        names.update(Path(p) for p in shlex.split(deps.split(":",1)[1].replace("\\\n"," ")))
    blob, table = bytearray(), []
    for file in sorted(names):
        virtual = next((prefix+"/"+file.relative_to(directory).as_posix()
                        for prefix,directory in roots if file.is_relative_to(directory)),None)
        if not virtual:
            raise ValueError(f"Compiler header outside the PS5 toolchain: {file}")
        data = file.read_bytes()
        table.append(f'  {{{json.dumps(virtual)}, header_bytes + {len(blob)}, {len(data)}}},')
        blob.extend(data+b"\0")
    path = work/"compiler-headers.bin"
    path.write_bytes(blob)
    assembly = work/"headers.S"
    assembly.write_text('.section .rodata\n.globl header_bytes\n.hidden header_bytes\nheader_bytes:\n'
                        +'.incbin '+json.dumps(str(path))+'\n.section .note.GNU-stack,"",@progbits\n')
    src = work/"headers.c"
    src.write_text('#include <stddef.h>\nextern const char header_bytes[];\n'
                  +'const struct {const char *path, *data; size_t size;} opensmash_headers[]={\n'
                  +'\n'.join(table)+'\n};\nconst int opensmash_header_count='+str(len(table))+';\n')
    return src, assembly
