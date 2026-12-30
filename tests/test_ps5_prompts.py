"""Exercise the real PS5 control helpers and font reader on the build host."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime"


class Prompts(unittest.TestCase):
    def compile_run(self, source, *args):
        cc = shutil.which("cc") or shutil.which("clang")
        if not cc:
            self.skipTest("requires a host C compiler")
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "check.c"
            exe = src.with_suffix(".exe")
            src.write_text(source, encoding="utf8")
            subprocess.run([cc, "-std=c11", "-O1", "-I", str(RUNTIME), str(src), "-o", str(exe)], check=True)
            subprocess.run([str(exe), *map(str, args)], check=True)

    def test_active_menu_and_gameplay_bindings(self):
        self.compile_run(r"""
#include <assert.h>
#define SSU_PROMPT_TEST
static int cross;
static int ps5_cross_select(void) { return cross; }
#include "ps5/prompt_controls.h"
int main(void) {
    assert(ps5_prompt_symbol('O') == 'O' && ps5_prompt_symbol('X') == 'X');
    assert(!strcmp(ps5_confirm_name(), "Circle") && !strcmp(ps5_back_name(), "Cross"));
    cross = 1;
    assert(ps5_prompt_symbol('O') == 'X' && ps5_prompt_symbol('X') == 'O');
    assert(!strcmp(ps5_confirm_name(), "Cross") && !strcmp(ps5_back_name(), "Circle"));
    assert(ps5_prompt_symbol('S') == 'S' && ps5_prompt_symbol('T') == 'T');
    assert(!strcmp(ps5_control_label(0), "Circle") && !strcmp(ps5_control_label(1), "Cross"));
    for (unsigned i = 0; i < 65536; ++i) for (unsigned raw = 0; raw < 4; ++raw) {
        uint64_t mapped = i | (UINT64_C(1) << 45);
        SsuFaceGate menu = {0}, play = {0};
        assert(ps5_game_buttons(&menu, mapped, raw, 0) == ((mapped & ~UINT64_C(3)) | raw));
        assert(ps5_game_buttons(&play, mapped, raw, 1) == mapped);
    }
    SsuFaceGate first = {0}, second = {0};
    assert(ps5_game_buttons(&first, 6, 1, 0) == 5);
    assert(ps5_game_buttons(&first, 6, 1, 1) == 4);
    assert(ps5_game_buttons(&second, 6, 1, 1) == 6);
    assert(ps5_game_buttons(&first, 7, 3, 1) == 5);
    assert(ps5_game_buttons(&first, 0, 0, 1) == 0);
    assert(ps5_game_buttons(&first, 6, 1, 1) == 6);
    assert(ps5_game_buttons(&first, 6, 1, 0) == 4);
    assert(ps5_game_buttons(&first, 4, 0, 0) == 4);
    assert(ps5_game_buttons(&first, 6, 1, 0) == 5);
    char name[64] = {0};
    ps5_binding_text(name, sizeof name, "north, west,lefttrigger,eastwood");
    assert(!strcmp(name, "Triangle, Square, L2, eastwood"));
    ps5_binding_text(name, 3, "east");
    assert(!strcmp(name, "Ci"));
    return 0;
}
""")

    def test_font_maps_both_cmaps_and_preserves_physical_faces(self):
        src = (RUNTIME / "hle_pl.c").read_text(encoding="utf8")
        helpers = src[src.index("static u32 be16"):src.index("/* The file at")]
        helpers += src[src.index("/* ---- U+25A1"):src.index("/* ---- the fonts")]
        self.compile_run(r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
#define ALT_CHAR 0x25a1u
#define CHARS 0x110000u
""" + helpers + r"""
static u16 cp[2][CHARS], other[CHARS];
int main(int argc, char **argv) {
    for (int cross = 0; cross < 2; cross++) {
        u8 buf[40000] = {0};
        FILE *f = fopen(argv[1], "rb");
        assert(f);
        long n = fread(buf,1,sizeof buf,f);
        fclose(f);
        assert(add_alt_char(buf,n,n,cross) == n);
        long out = add_alt_char(buf,n,sizeof buf,cross);
        assert(out > n && out <= sizeof buf);
        u8 *entry = 0;
        for (unsigned i=0; i < be16(buf+4); i++)
            if (!memcmp(buf+12+16*i,"cmap",4)) entry = buf+12+16*i;
        assert(entry);
        u8 *s = buf+be32(entry+8), *end = s+be32(entry+12);
        assert(end == buf+out);
        read_format4(s+be32(s+8),end,cp[cross]);
        memset(other,0,sizeof other);
        read_format12(s+be32(s+16),end,other);
        assert(!memcmp(other,cp[cross],sizeof other));
        assert(other[ALT_CHAR]);
        for (int i=0; i<10; ++i) assert(other[0xe0a0+i] && other[0xe0e0+i]);
    }
    for (unsigned i=0; i<CHARS; i++) {
        int flip = i == 0xe0a0 || i == 0xe0a1 || i == 0xe0e0 || i == 0xe0e1;
        assert(cp[0][i] == cp[1][i ^ flip]);
        if (flip) assert(cp[0][i] != cp[1][i]);
    }
    assert(cp[1][0xe0fa] == cp[0][0xe0e0] && cp[1][0xe0fb] == cp[0][0xe0e1]);
    return 0;
}
""", RUNTIME / "ps5/dualsense.ttf")

    def test_diagram_respects_custom_textures_and_bounds(self):
        self.compile_run(r"""
#include <assert.h>
#include "ps5/controller_help.h"
int main(void) {
    uint8_t buffer[256*240*4+2]={0};
    buffer[0]=buffer[sizeof(buffer)-1]=81;
    assert(!ps5_stock_pad_art(NULL,256,240));
    assert(!ps5_stock_pad_art(buffer,128,240));
    assert(!ps5_stock_pad_art(buffer+1,256,240));
    ps5_pad_diagram(buffer+1);
    assert(buffer[0] == 81 && buffer[sizeof(buffer)-1] == 81);
    assert(buffer[4] == 0 && buffer[4*(96*256+52)+4] == 255);
    assert(buffer[4*(116*256+204)+3] > 225);
    return 0;
}
""")

    def test_physical_controls_only_replace_known_labels(self):
        with patch.object(sys, "path", [str(ROOT / "tools/ps5/launcher"), str(ROOT / "tools"), *sys.path]):
            import service_mods
        class Labels:
            def __init__(self):
                self.labels, self.texts = {}, []
            def set(self, name, value):
                if name not in self.labels:
                    self.labels[name] = len(self.texts)
                    self.texts.append(None)
                self.texts[self.labels[name]] = (value + "\0").encode("utf-16-le")
        msg = Labels()
        msg.set("mnu_opt_btn_button_nx_a", "\ue0e0")
        msg.set("mnu_opt_btn_button_gc_b", "\ue0e1")
        msg.set("mnu_opt_btn_button_gc_a", "custom \ue0e0")
        msg.set("mnu_top_tip_other", "\ue0e1")
        keep = msg.texts[2:]
        self.assertEqual(service_mods._physical_button_labels(msg), 2)
        self.assertEqual([t.decode("utf-16-le") for t in msg.texts[:2]], ["\ue0fa\0", "\ue0fb\0"])
        self.assertEqual(msg.texts[2:], keep)
        self.assertEqual(service_mods._physical_button_labels(msg), 0)
