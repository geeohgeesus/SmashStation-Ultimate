"""Battle code generation, incremental upgrade and scalar/SIMD equivalence."""
from pathlib import Path
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PS5 = ROOT / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(ROOT / "tools")]
import full_program as fp
import cache_compat as cache
from startup_build import cached_unit


class BattleMath(unittest.TestCase):
    def test_target_starts_follow_groups_and_never_change_other_modules(self):
        marker = fp.BATTLE_PREFIX
        normal = [(0, 8), (16, 16)]
        actual = [*normal, (0x62CB80, 0x100)]
        source = '#include "recomp.h"\n'
        self.assertEqual(fp.battle_unit("main", actual, source), marker + source)
        self.assertEqual(fp.battle_unit("main", normal, source), source)
        for text in ("rt_tbl(c," * 64, "rt_nan_any32(" * 384):
            self.assertEqual(fp.battle_unit("main", normal, text), marker + text)
            for name in ("sdk", "subsdk0", "lua2cpp_common"):
                self.assertEqual(fp.battle_unit(name, actual, text), text)
        with patch.object(fp, "GIANT_SOURCE", 2):
            self.assertEqual(fp.battle_unit("main", actual, source), source)
        huge = [(0x62CB80, fp.UNIT_BUDGET * 4 + 4)]
        self.assertEqual(fp.battle_unit("main", huge, source), source)

    def test_previously_linked_players_need_the_new_main(self):
        before = (*cache.CACHE_106[:3], cache.SKYLINE_107_JOBS)
        after = cache.BATTLE_107
        for i, old in enumerate(before):
            for j, new in enumerate(after):
                self.assertEqual(cache.compatible(old, new), i == j)
                self.assertFalse(cache.compatible(new, old))
        def player(ids):
            return dict(zip(("compiler", "fighter", "console"), ids))
        self.assertFalse(cache.stock_player_identity(player(before), player(after)))
        self.assertFalse(cache.plugin_player_identity({"abi": before[3]}, {"abi": after[3]}))
        self.assertTrue(cache.stock_player_identity(player(after), player(after)))

    def test_previous_objects_are_used_only_for_unchanged_input(self):
        compiler = SimpleNamespace(sha256=lambda b: hashlib.sha256(b).digest())
        def digest(blob):
            return compiler.sha256(blob).hex()
        def key(name):
            return fp.module_identity(name, {}, {}, compiler)
        for name in fp.NAMES:
            current = key(name)
            with patch.object(fp, "BATTLE_PREFIX", "revision"):
                self.assertEqual(current == key(name), name != "main")
        with tempfile.TemporaryDirectory() as temp:
            src, obj = b"sample", b"old object"
            record = {"abi": cache.CACHE_106[2], "input": digest(src), "object": digest(obj)}
            folder = Path(temp)
            (folder / "unit.o").write_bytes(obj)
            (folder / "unit.json").write_text(json.dumps(record))
            def read(blob):
                return cached_unit(temp, "unit", digest(blob), compiler, cache.BATTLE_107[2])
            self.assertEqual(read(src)[0], obj)
            self.assertIsNone(read(fp.BATTLE_PREFIX.encode() + src))
            (folder / "unit.o").write_bytes(b"other object")
            self.assertIsNone(read(src))

    @unittest.skipUnless(shutil.which("clang") and platform.machine() in ("x86_64", "AMD64"),
                         "x86-64 clang required")
    def test_cc1_uses_the_same_marker_as_the_unit_queue(self):
        native = r'''
#include <assert.h>
#include <string.h>
#include <stddef.h>
#include "compile_entry.c"
const struct SourceFile opensmash_headers[1] = {{0}};
const int opensmash_header_count = 0;
void opensmash_log(const char *s, ...) {}
static int seen;
void *cc1_compile_with(const char *const *args, int n, const char *path,
                       const char *source, size_t len, const struct SourceFile *h, int count,
                       size_t *out, char **diag) {
    seen = 0;
    assert(n < 50);
    for (int i=0;i<n;i++) {
        assert(strcmp(args[i], "-ffast-math") && strcmp(args[i], "-ffinite-math-only"));
        if (!strcmp(args[i], "-O2")) seen |= 1;
        if (!strcmp(args[i], "-vectorize-slp")) seen |= 2;
        if (!strcmp(args[i], "-vectorize-loops")) seen |= 4;
        if (!strcmp(args[i], "-relaxed-aliasing")) seen |= 8;
        if (!strcmp(args[i], "-ffp-contract=off")) seen |= 16;
        if (!strcmp(args[i], "-O1")) seen |= 32;
    }
    return NULL;
}
int main(void) {
    const char marked[] = PREFIX "void run(void){}";
    size_t size;
    for (int cpp=0; cpp<=1; ++cpp) {
        opensmash_compile_unit(marked, sizeof(marked)-1, &size, cpp, 1); assert(seen==31);
        opensmash_compile_unit(marked, sizeof(marked)-1, &size, cpp, 0); assert(seen==48);
        opensmash_compile_unit(marked, 3, &size, cpp, 1); assert(seen==48);
        opensmash_compile_unit("void f();", 9, &size, cpp, 1); assert(seen==48);
    }
}
'''
        self.run_native(native.replace("PREFIX", json.dumps(fp.BATTLE_PREFIX)), "-DSSU_CONSOLE_BUILD")

    @unittest.skipUnless(shutil.which("clang") and platform.machine() in ("x86_64", "AMD64"),
                         "x86-64 clang required")
    def test_shuffle_and_block_copy_match_portable_helpers(self):
        native = r'''
#include <assert.h>
#include <string.h>
#include "recomp.h"
#if !defined(__SSSE3__) || !defined(SSU_BATTLE_MATH)
#error Fast path not selected
#endif
int main(void) {
    Cpu original = {0};
    for (int r=0;r<32;r++) for (int k=0;k<16;k++)
        original.v[r].b[k] = (unsigned char)(r * 39 + k * 13 + 1);
    for (int rn=29;rn<=31;rn++) for (int len=1;len<=4;len++)
    for (int q=0;q<=1;q++) for (int tbx=0;tbx<=1;tbx++)
    for (int mode=0;mode<6;mode++) for (int first=0;first<256;first+=8) {
        int rd = mode<4 ? (rn+mode)&31 : 15;
        int rm = mode==4 ? rd : mode==5 ? rn : 13;
        Cpu actual = original;
        for (int i=0;i<16;i++) actual.v[rm].b[i]=(unsigned char)(first+i);
        Cpu expected = actual;
        for (int i=0;i<(8<<q);i++) {
            int k=actual.v[rm].b[i];
            if (k<16*len) expected.v[rd].b[i]=actual.v[(rn+k/16)&31].b[k%16];
            else if (!tbx) expected.v[rd].b[i]=0;
        }
        if (!q) expected.v[rd].d[1]=0;
        rt_tbl(&actual,rd,rn,len,rm,q,tbx);
        assert(!memcmp(&actual,&expected,sizeof(actual)));
    }
    for (int width=1;width<=8;width*=2) for (int rpt=1;rpt<=4;rpt++)
    for (int q=0;q<=1;q++) for (int load=0;load<=1;load++) {
        unsigned char memory[70], copy[70];
        for (int i=0;i<70;i++) memory[i]=copy[i]=(unsigned char)(i*9);
        Cpu actual=original, expected=original;
        int n=8<<q;
        for(int r=0;r<rpt;r++) {
            V128 *v = &expected.v[(31+r)&31];
            if (load) { memset(v,0,sizeof(*v)); memcpy(v,copy+1+n*r,n); }
            else memcpy(copy+1+n*r,v,n);
        }
        rt_ldst_multi(&actual,load,31,rpt,1,width,q,(u64)(uintptr_t)(memory+1));
        assert(!memcmp(&actual,&expected,sizeof(actual)) && !memcmp(memory,copy,sizeof(memory)));
    }
}
'''
        self.run_native(fp.BATTLE_PREFIX + native, "-mssse3", "-fno-strict-aliasing", "-ffp-contract=off")

    def run_native(self, text, *flags):
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / "test"
            if sys.platform == "win32":
                binary = binary.with_suffix(".exe")
            subprocess.run(["clang", "-std=gnu11", "-O2", *flags, "-I", str(ROOT / "runtime"),
                            "-I", str(PS5 / "launcher"), "-x", "c", "-", "-o", str(binary)],
                           input=text, text=True, check=True, cwd=folder)
            subprocess.run([str(binary)], cwd=folder, check=True)


if __name__ == "__main__":
    unittest.main()
