"""PS5 in-game services, without a console, game assets, or a network."""
from contextlib import nullcontext
import hashlib
import importlib.util
import io
import errno
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

PS5 = Path(__file__).resolve().parents[1] / "tools/ps5"
sys.path[:0] = [str(PS5 / "launcher"), str(PS5), str(PS5.parent)]
import service_mods as mods
# Load the host compiler before mocks install the console-only IO module.
import recomp


def sample_plugin(tag=1):
    """Synthetic guest module metadata. No game inputs or external plugins."""
    raw = bytearray(0x3000)
    struct.pack_into("<I", raw, 4, 0x100)
    raw[16:20] = b"NRO0"
    struct.pack_into("<I", raw, 0x18, len(raw))
    struct.pack_into("<7I", raw, 0x20, 0, 0x1000, 0x1000, 0x1000, 0x2000, 0x1000, 0)
    raw[0x40] = tag
    struct.pack_into("<4s6i", raw, 0x100, b"MOD0", 0x1f00, 0x2f00, 0x2f00, 0, 0, 0)
    struct.pack_into("<6Q", raw, 0x2000, 6, 0x1100, 5, 0x1130, 0, 0)
    struct.pack_into("<IBBHQQ", raw, 0x1118, 1, 0x12, 0, 1, 0x180, 4)
    raw[0x1131:0x1136] = b"main\0"
    return bytes(raw)


@unittest.skipUnless(sys.platform.startswith("linux") and platform.machine() == "x86_64"
                     and shutil.which("clang"), "Linux x64 clang required for the pthread harness")
class NativeServices(unittest.TestCase):
    def test_parallel_download_assembly_and_continuation(self):
        source = (PS5 / "launcher/services_io.c").read_text()
        begin = source.index("typedef struct {\n    FILE *file;")
        end = source.index("PyObject *smash_download(", begin)
        with tempfile.TemporaryDirectory() as out:
            Path(out, "range_writer.inc").write_text(source[begin:end])
            exe = Path(out) / "ps5rangetest"
            subprocess.run(["clang", "-std=gnu11", "-O2", "-pthread", "-Itools/ps5/launcher", "-I" + out,
                            "tools/ps5/launcher/online_http.c", "tools/dev/ps5rangetest.c",
                            "-o", exe], cwd=PS5.parents[1], check=True, timeout=90)
            subprocess.run([exe], check=True, timeout=15)

    def test_http_download_completion(self):
        with tempfile.TemporaryDirectory() as out:
            exe = Path(out) / "ps5downloadtest"
            subprocess.run(["clang", "-std=gnu11", "-pthread", "-Itools/ps5/launcher",
                            "tools/ps5/launcher/online_http.c", "tools/dev/ps5downloadtest.c",
                            "-o", exe], cwd=PS5.parents[1], check=True, timeout=90)
            subprocess.run([exe], check=True, timeout=15)

    def test_local_skin_snapshots(self):
        self.run_native("live_skins", "ps5liveskinstest")

    def test_settings_worker_mods_and_login(self):
        self.run_native("services", "ps5servicestest")

    def test_warning_overlay_tracks_row_and_uses_red_type(self):
        with tempfile.TemporaryDirectory() as out:
            exe = Path(out)/"warning-view"
            Path(out, "windows.h").write_text("#define GetTickCount64() 0ull\n")
            subprocess.run(["clang","-std=gnu11","-D__PROSPERO__", "-I"+out, "-Iruntime", "-x","c","-","-o",exe],
                           cwd=PS5.parents[1], check=True, text=True, input=r"""
#include <assert.h>
#include "ps5/mod_browser.c"
static int red, in_alert, cross;
int ps5_cross_select(void) { return cross; }
void mod_images_sync(const Ps5ServiceView *v) {}
int mod_image_draw(int id, float x, float y, float w, float h, int fit) { return 1; }
int ps5_mod_download_cancel_state(void) { return 0; }
void ovl_rect(float x,float y,float w,float h,unsigned c) {}
void ovl_quad_soft(const float p[8],unsigned c) {}
float ovl_mod_glyph(float x,float y,float px,unsigned color,int title,unsigned cp) {
    if (color==WARNING_TEXT) {
        assert((color&255)>((color>>8)&255)*2);
        assert(y+px<951*scale && x<1920*scale);
        ++red;
        if(y>830*scale && x>1024*scale) ++in_alert;
    }
    return px*.55f;
}
int main(void) {
    Ps5ServiceView v = {.kind=MOD_FILES, .count=5, .card_count=1};
    strcpy(v.rows[PS5_WARNING_ROW(4)],"Not compatible with Squad Strike");
    ps5_mod_draw(&v,1920,1080);
    assert(!red);
    v.index=4;
    ps5_mod_draw(&v,1920,1080);
    assert(in_alert>10);
    red=in_alert=0;
    strcpy(v.query,"requirements");
    cross = 1;
    ps5_mod_draw(&v,1280,720);
    assert(in_alert>10);
    for (int count=1;count<=5;++count) {
        v.count=count; v.index=count-1;
        int row=PS5_DETAIL_ROW(count,v.index);
        assert(row+PS5_DETAIL_LINES(count)<PS5_WARNING_ROW(0));
        strcpy(v.rows[row],"1 / 4");
        for (int i=1;i<=PS5_DETAIL_LINES(count);++i)
            strcpy(v.rows[row+i],"!Conflict - Test files overlap");
        red=in_alert=0;
        ps5_mod_draw(&v,1280,720);
        assert(in_alert>10);
        ps5_mod_draw(&v,1920,1080);
    }
    v.kind=MOD_CONFIRM; v.index=0; v.count=2; red=in_alert=0;
    strcpy(v.rows[PS5_WARNING_ROW(0)],"Read this warning before play");
    ps5_mod_draw(&v,1920,1080);
    assert(in_alert>10);
    v.kind=MOD_ABOUT; v.count=4; red=in_alert=0;
    strcpy(v.query,"warnings");
    strcpy(v.rows[3],"A final warning on page four");
    ps5_mod_draw(&v,1920,1080);
    assert(red>20);
    strcpy(v.query,"conflict");
    strcpy(v.hint,"Cancel to keep the current selection.");
    red=0;
    ps5_mod_draw(&v,1280,720);
    assert(red>20);
    v=(Ps5ServiceView){.kind=MOD_LIBRARY,.card_count=8,.count=8};
    for(int i=0;i<8;++i) {
        v.cards[i].installed=i+1;
        strcpy(v.cards[i].name,"Example mod");
    }
    red=0;
    ps5_mod_draw(&v,1920,1080);
    assert(red>5);
    assert(!strcmp(state_text(SSU_MOD_LOADED),"LOADED"));
    assert(!strcmp(state_text(SSU_MOD_START),"NEXT LAUNCH"));
    assert(!strcmp(state_text(SSU_MOD_SKIPPED),"SKIPPED"));
    return 0;
}
""")
            subprocess.run([exe],check=True,timeout=10)

    def test_shader_writes_do_not_hold_up_first_use(self):
        self.run_native("shader_writer", "ps5shaderwritertest")

    def run_native(self, module, test):
        with tempfile.TemporaryDirectory() as out:
            exe = Path(out) / test
            subprocess.run(["clang", "-std=gnu11", "-fshort-wchar", "-ffunction-sections", "-fdata-sections",
                            "-Iruntime/linux/include", "-Iruntime/macos/include", "-Iruntime", "-O1", "-pthread",
                            f"runtime/ps5/{module}.c", "runtime/linux/win32.c", f"tools/dev/{test}.c",
                            "-Wl,--gc-sections", "-o", exe], cwd=PS5.parents[1], check=True, timeout=90)
            run = subprocess.run([exe], capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)


class PlayerServices(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "marketplace"
        self.enterContext(patch.object(mods, "ROOT", str(self.root)))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.native = Mock()
        self.native.sha256.side_effect = lambda data: hashlib.sha256(data).digest()
        self.native.file_sha256.side_effect = lambda path: hashlib.sha256(Path(path).read_bytes()).digest()
        self.native.online_mods.return_value = True
        self.enterContext(patch.object(mods, "_net_selection", None))
        self.enterContext(patch.dict(sys.modules, {
            "_opensmash_io": self.native,
            "account_service_config": SimpleNamespace(KEY="fixture"),
        }))
        spec = importlib.util.spec_from_file_location("ps5_menu", PS5 / "launcher/services.py")
        self.s = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.s)
        self.s.read_private = Mock(return_value="")
        self.s.get_ticket = Mock(return_value=("Test player", 2000000000))
        self.s.signin = Mock(return_value="example")
        self.thread = self.enterContext(patch("_thread.start_new_thread"))
        self.book = {"installed": {"one": {"title": "Sample", "file": "effect.zip", "folders": ["000"]}},
                     "enabled": [], "generation": ""}
        mods.save(self.book)

    def test_feedback_displays_saved_mounted_and_pending_disable_separately(self):
        import mod_feedback as fb
        self.book["enabled"] = ["one"]
        mods.save(self.book)
        self.assertEqual(self.s._local_card("one", self.book)[4], fb.START)
        with patch.object(mods, "_running", ("one",)):
            self.assertEqual(self.s._local_card("one", self.book)[4], fb.LOADED)
            self.assertEqual(self.s.settings_snapshot(1)[1][0], ("Sample", True, True, False, fb.LOADED))
            self.book["enabled"] = []
            self.assertEqual(self.s._local_card("one", self.book)[4], fb.STOP)
        self.assertEqual(self.s._local_card("one", self.book)[4], fb.OFF)

    def test_recovery_shows_skipped_and_reason_without_claiming_it_is_running(self):
        import mod_feedback as fb
        self.book["enabled"] = ["one"]
        mods.save(self.book)
        os.environ["SSU_PLUGIN_RECOVERY"] = "1"
        with mods.mount("stock"):
            self.assertEqual(self.s.settings_snapshot(1)[1][0], ("Sample", True, False, False, fb.SKIPPED))
            self.assertIn("Skyline startup failed", mods.result("one", self.book)[1])
        self.assertFalse(mods._results)

    def test_announcer_checks_final_bank_after_replacements_without_publishing_text(self):
        import announcer_check as vc
        import launch_io
        import prc
        import mod_feedback as fb
        def chunk(tag, data):
            return tag + struct.pack("<I",len(data)) + data
        # No game audio. One opaque test byte and one synthetic index.
        label = "vc_narration_characall_example"
        extra = "vc_narration_characall_extra"
        raw = label.encode()+b"\0"
        body = (b"AUDI"+chunk(b"INDX",struct.pack("<I",1))+chunk(b"TNID",struct.pack("<I",0))+
                chunk(b"NMOF",struct.pack("<I",72))+chunk(b"ADOF",struct.pack("<II",80+len(raw),1))+
                chunk(b"TNNM",raw)+chunk(b"PACK",b"x"))
        audio = b"NUS3"+struct.pack("<I",len(body))+body
        self.assertEqual(vc.names(audio), {label:0})
        data = bytearray(audio)
        struct.pack_into("<I",data,56,0xffffffff)
        with self.assertRaises(ValueError):
            vc.names(data)
        contents = {1:audio, 2:b"NUS3"+bytes(4)+b"BANK"+raw,
                    3:struct.pack("<4sIIQII",b"SLI\0",1,1,prc.hash40(label),1,0)}
        table = SimpleNamespace(
            region_targets=lambda key:[(1,{vc.STEM+".nus3audio":1,vc.STEM+".nus3bank":2,vc.SLI:3}[key],None)],
            replaced={1:{i:(b,len(b),0) for i,b in contents.items()}},packs=None)
        rows=[dict(kind="narration",label=label),dict(kind="narration",label=label),
              dict(kind="ui_chara_db",set={"0x1337fc912e":["hash40",hex(prc.hash40(extra))]})]
        chosen={"sound/bank/narration/"+label+".idsp":("", "", "one/000"),
                "vc_narration/"+extra+".idsp":("", "", "two/000")}
        messages, stats = [], {}
        vc.inspect(table,chosen,rows,lambda owner, key:stats.update({owner:{key:1}}),messages.append)
        self.assertEqual(stats, {"two/000":{"loose_voice":1}})
        self.assertIn("linked 2, missing from audio bank 1", messages[0])
        self.assertIn("absent tone names 1, absent sound labels 1", messages[1])
        for line in messages:
            self.assertEqual(launch_io.diagnostic(line), line)
            self.assertIsNone(launch_io.diagnostic(line+" private"))
        (self.root/"applied.json").write_text(json.dumps({"resource_results":stats}))
        state = fb.mounted({"enabled":["two"], "installed":{"two":{}}},self.root)
        self.assertIn("active voice bank",state["two"][1])
        table.replaced[1][1] = (b"bad",3,0)
        vc.inspect(table,chosen,rows,lambda *a:self.fail("unknown format"),messages.append)
        self.assertEqual(messages[-1], "Announcer index check unavailable")

    def test_partial_failed_and_shadowed_mod_results_use_actual_counts(self):
        import mod_feedback as fb
        report = {"resource_results": {
            "one/000": {"resources": 4, "merge": 1},
            "two/000": {"resources": 1, "folder": 1},
            "three/000": {"resources": 1, "overridden": 1},
            "four/000": {"resources": 2}}}
        book = {"enabled": ["one", "two", "three", "four"], "installed": {k:{} for k in ("one","two","three","four")}}
        path = self.root / "applied.json"
        path.write_text(json.dumps(report))
        results = fb.mounted(book, self.root)
        self.assertEqual([results[k][0] for k in book["enabled"]], [fb.PARTIAL, fb.FAILED, fb.SKIPPED, fb.LOADED])
        self.assertIn("config.json", results["two"][1])
        self.assertIn("merge", results["one"][1])
        path.write_text(json.dumps({"skipped":{"one/000":["private-name"]}}))
        legacy = fb.mounted(book, self.root)
        self.assertEqual(legacy["one"][0], fb.PARTIAL)
        self.assertNotIn("private-name", str(legacy))
        path.write_text("broken")
        self.assertIn("No per-file report", fb.mounted(book, self.root)["one"][1])

    def test_conflict_review_cancels_before_apply_and_respects_custom_priority(self):
        import mod_feedback as fb
        s = self.s
        self.book["installed"]["two"] = {"title":"Rival", "file":"other.zip", "folders":["000"]}
        self.book["enabled"] = ["two"]
        self.book["folder_order"] = ["one/000", "two/000"]
        mods.save(self.book)
        for key in ("one", "two"):
            d = self.root / "files" / key / "000" / "fighter"
            d.mkdir(parents=True)
            (d / "test.nutexb").write_bytes(key.encode())
            (d / "merge.prcxml").write_bytes(b"a")
        before = mods.state()
        with patch.object(s, "_about", return_value=False) as prompt, patch.object(mods, "apply_changes") as apply:
            s.toggle("one")
            self.assertFalse(s._mod_edits)
            self.assertIn("Rival takes priority over Sample for 1 shared file.", prompt.call_args.args[1][0])
            self.assertEqual(prompt.call_args.kwargs["section"], "conflict")
            self.assertEqual(before, mods.state())
            apply.assert_not_called()
            prompt.return_value = True
            s.toggle("one")
            s._save_edits()
            apply.assert_called_once()
        fb.forget_paths()

    def test_settings_conflicts_use_pending_variants_and_ignore_mergeable_patches(self):
        import mod_feedback as fb
        book = self.book
        book["installed"]["two"] = {"title":"Other", "file":"two.zip", "folders":["000","001"]}
        for name in ("one/000", "two/000", "two/001"):
            d = self.root / "files" / name / "fighter"
            d.mkdir(parents=True)
            (d / "layout.prcx").write_bytes(b"merged")
            if not name.endswith("001"):
                (d / "slot.nutexb").write_bytes(name.encode())
        for sub, count in (("000",1), ("001",0)):
            trial, keys = mods.preview_changes(book, {"one":["000"], "two":[sub]})
            self.assertEqual(len(fb.overlaps(dict(trial, enabled=keys), {"two"}, self.root)), count)
        self.assertEqual(book["enabled"], [])
        fb.forget_paths()

    def test_same_voice_data_is_not_a_conflict_and_different_data_uses_last(self):
        import mod_feedback as fb
        fb.forget_paths()
        self.addCleanup(fb.forget_paths)
        self.book["installed"]["two"] = dict(title="Second",file="two.zip",folders=["000"])
        self.book["enabled"] = ["one","two"]
        for k in self.book["enabled"]:
            base = self.root/"files"/k/"000"/"sound"/"bank"/"narration"
            base.mkdir(parents=True)
            voice = base/"vc_narration_characall_example.idsp"
            voice.write_bytes(b"x"*98528)
        same = []
        self.assertEqual(fb.overlaps(self.book, {"two"}, self.root, identical=same), [])
        self.assertEqual(same, ["sound/bank/narration/vc_narration_characall_example.idsp"])
        voice.write_bytes(b"x"*98527+b"y")
        lines = fb.overlaps(self.book, {"two"}, self.root)
        self.assertIn("Second takes priority over Sample",lines[0])
        self.assertIn(".idsp",lines[0])
        self.assertIsNone(fb._same_resource([voice, voice], [64]))

    def test_shared_files_do_not_hide_two_incompatible_fighter_registrations(self):
        import csk, mod_feedback as fb
        self.book["installed"]["two"] = dict(title="Second", file="second.zip", folders=["000"])
        self.book["enabled"] = ["one", "two"]
        labels = []
        for name, key in zip(("a", "b"), self.book["enabled"]):
            module = "gb_" + name * 64
            self.book["installed"][key].update(skyline=module, plugin_folder="000")
            labels.append(dict(plugin=module, kind="ui_chara_db", ui_chara_id="0x1",
                           set={"fighter_kind":["hash40","0x2"], hex(csk.COLOR_START):["byte",66]}))
        with patch("skyline_callbacks.ordered_registrations", return_value=labels):
            self.assertEqual(fb.overlaps(self.book, {"two"}, self.root), [])
            labels[1]["set"]["fighter_kind"][1] = "0x3"
            labels[1]["set"][hex(csk.COLOR_START)][1] = 120
            items = fb.overlaps(self.book, {"two"}, self.root)
            self.assertEqual(len(items), 1)
            self.assertIn("c66 vs c120", items[0])
            self.assertIn("Second is last", items[0])
            del labels[1]["set"]["fighter_kind"]
            self.assertEqual(fb.overlaps(self.book, {"two"}, self.root), [])
            self.assertEqual(self.book["enabled"], ["one", "two"])

    def test_sharing_uses_the_final_active_file_and_propagates_no_false_success(self):
        import mod_feedback as fb
        self.addCleanup(fb.forget_paths)
        path = "fighter/sample/c01/skin.bin"
        book = {"enabled": ["a","b","c"], "installed": {}}
        sources = []
        for k,data in (("a",b"first"),("b",b"other"),("c",b"first")):
            book["installed"][k] = dict(title="Pack "+k,file=k+".zip",folders=["000"])
            file = self.root/"files"/k/"000"/path
            file.parent.mkdir(parents=True)
            file.write_bytes(data)
            sources.append((path,file,k+"/000"))
        (sources[0][1].parent/"only_a.bin").write_bytes(b"unique")
        def run(n,failed=False):
            selected = sources[:n]
            winner = selected[-1]
            reports = {name:dict(resources=2 if name=="a/000" else 1) for _,_,name in selected}
            def add(name, reason):
                reports[name][reason] = reports[name].get(reason,0)+1
            fb.record_shared({(path,""):selected[:-1]}, {path:winner}, {},
                             {winner[2]:[path]} if failed else {}, add)
            (self.root/"applied.json").write_text(json.dumps({"resource_results":reports}))
            return fb.mounted(book,self.root)
        same = []
        conflicts = fb.overlaps(book,set(book["enabled"]),self.root,identical=same,full=True)
        self.assertEqual(same,[path])
        self.assertEqual(len(conflicts),1)
        self.assertIn("Pack c takes priority over Pack b",conflicts[0])
        self.assertNotIn("Pack a",conflicts[0])
        results = run(3)
        self.assertEqual(results["a"][0],fb.LOADED)
        self.assertIn("shared",results["a"][1])
        self.assertEqual(results["b"][0],fb.SKIPPED)
        self.assertEqual(run(3,True)["a"][0],fb.PARTIAL)
        book["enabled"].pop()
        results = run(2)
        self.assertEqual(results["a"][0],fb.PARTIAL)
        self.assertEqual(results["b"][0],fb.LOADED)
        self.assertEqual((sources[0][1].parent/"only_a.bin").read_bytes(),b"unique")

    def test_shared_regional_replacements_do_not_mix_languages(self):
        import mod_feedback as fb
        one,two = self.root/"one",self.root/"two"
        one.write_bytes(b"a")
        two.write_bytes(b"b")
        events = []
        fb.record_shared({("label.msbt","us_en"):[("label+us_en.msbt",one,"a")]},
                         {"label.msbt":("label.msbt",two,"b")},
                         {"label.msbt":{"us_en":("label+us_en.msbt",one,"c")}},
                         {},lambda *event:events.append(event))
        self.assertEqual(events,[("a","shared")])

    def test_tools_save_only_after_explicit_preview_and_recheck_real_winner(self):
        import mod_library, mod_feedback
        s = self.s
        a,b = "9-20-"+"a"*32,"8-11-"+"b"*32
        book = dict(installed={a:dict(title="Costume",file="a.zip",folders=["000"]),
                               b:dict(title="Fighter",file="b.zip",folders=["000"])},
                    enabled=[a,b],folder_order=[a+"/000",b+"/000"],generation="")
        for k in book["enabled"]:
            path=self.root/"files"/k/"000"/"fighter"/"same.bin"
            path.parent.mkdir(parents=True)
            path.write_bytes(k.encode())
        mods.save(book)
        rules={9:[(0,"Fighter",8)],8:[]}
        with patch.object(s,"_progress"),patch.object(s,"_tool_report",return_value=False),patch.object(mod_library,"save_order") as save:
            self.assertIsNone(s._order_results(book,rules,auto=True))
            save.assert_not_called()
        self.assertEqual(mods.state(),book)
        def apply(bk, enabled, progress):
            mods.save(dict(bk,enabled=enabled))
        with patch.object(s,"_progress"),patch.object(s,"_tool_report",return_value=True),patch.object(mods,"apply_enabled",apply):
            issues, _, summary, saved = s._order_results(book,rules,auto=True)
        self.assertTrue(saved)
        self.assertEqual(mods.state()["enabled"],[b,a])
        self.assertIn("Costume takes priority over Fighter",issues[0])
        self.assertIn("Order saved",summary[0])
        mod_feedback.forget_paths()

    def test_mod_tools_paging_and_no_automatic_download(self):
        s = self.s
        with patch.object(s, "browser", side_effect=[(s.NEXT,0,""),(s.X,1,"")]):
            self.assertEqual(s._tool_pick("Tools",list("abcdefgh"),"Select"),7)
        with patch.object(s,"_tool_pick",return_value=None),patch.object(s,"_install_file") as install:
            s._review_updates({},[("key",{"_sName":"Update"},{"_sFile":"package.zip","_nFilesize":1})],[])
            install.assert_not_called()

    def test_guide_access_from_installed_is_offline_and_side_effect_free(self):
        import mod_feedback as fb
        s = self.s
        guide = fb.saved_guide({"_idRow":573626, "_sText":"<b>Pick one variant</b>",
                                 "_aRequirements":[["Skyline", ""], ["Helper", "/mods/81"]]},
                                {"_sDescription":"Version A"})
        key = "573626-100-" + "a"*32
        self.book["installed"][key] = dict(self.book["installed"]["one"], guide=guide, warnings=[])
        mods.save(self.book)
        calls = []
        def choose(kind, *args):
            calls.append(kind)
            if kind == s.MANAGE and len(calls) == 1:
                return s.INSTALLED, 0, ""
            if kind == s.ABOUT and args[1] < args[2]:
                return s.NEXT, 0, ""
            return s.BACK, 0, ""
        self.native.mod_view.side_effect = choose
        with patch.object(s, "public_json", side_effect=AssertionError("Unexpected network request")):
            s.toggle(key, s._local_card(key, self.book))
        shown = " ".join(line for view in self.native.mod_view.call_args_list if view.args[0]==s.ABOUT for line in view.args[6])
        for phrase in ("Layout only", "Squad Strike", "Version A", "Already built in SSU", "Missing", "Pick one variant"):
            self.assertIn(phrase, shown)
        self.assertEqual(calls[-1], s.MANAGE)
        self.assertEqual(mods.state()["enabled"], [])

    def test_feedback_installed_shortcut_opens_existing_load_order(self):
        s = self.s
        self.native.mod_view.side_effect = [(s.DONE, 0, ""), (s.BACK, 0, "")]
        with patch.object(s, "_load_order") as editor:
            s.catalog(True)
            editor.assert_called_once()

    def test_conflict_screen_requires_explicit_continue_and_shows_all_names(self):
        s = self.s
        card = s._local_card("one", self.book)
        lines = ["Rival %d" % i for i in range(9)]
        self.native.mod_view.side_effect = [(s.NEXT,0,""), (s.BACK,0,"")]
        self.assertFalse(s._about(card, lines, section="conflict"))
        self.native.mod_view.reset_mock()
        self.native.mod_view.side_effect = [(s.X,0,"")]*3
        self.assertTrue(s._about(card, lines, section="conflict"))
        shown = [row for call in self.native.mod_view.call_args_list for row in call.args[6]]
        self.assertEqual(lines, shown)

    def test_css_alternatives_and_no_false_positives_for_unrelated_edits(self):
        import mod_feedback as fb
        ids = ["642813-1-"+"a"*32, "573626-2-"+"b"*32]
        book = self.book
        for key, name in zip(ids, ("Base +60", "Ultimate 91+")):
            book["installed"][key] = dict(self.book["installed"]["one"], title=name)
        book["enabled"] = ids + ["one"]
        self.assertFalse(fb.overlaps(book, {"one"}, self.root))
        lines = fb.overlaps(book, {ids[1]}, self.root)
        self.assertIn("Base +60 and Ultimate 91+", lines[0])

    def test_load_order_and_variant_edits_require_a_restart_even_if_both_keys_are_loaded(self):
        import mod_feedback as fb
        book = self.book
        book["installed"]["two"] = {"title":"Other", "file":"alt.zip", "folders":["000","001"],
                                      "selected_folders":["000"]}
        book.update(enabled=["one","two"], generation="set-234", folder_order=["two/000","one/000","two/001"])
        old = ("set-123", [("one","000"),("two","000")])
        self.assertEqual(fb.status("one", book, book["enabled"], {}, old)[0], fb.CHANGED)
        book["installed"]["two"]["selected_folders"] = ["001"]
        self.assertEqual(fb.status("two", book, book["enabled"], {}, old)[0], fb.CHANGED)

    def test_conflicting_import_is_cancelled_before_publication(self):
        import mod_library
        ids = ["81-3-"+"a"*32, "82-4-"+"b"*32]
        book = dict(self.book, installed={k:dict(self.book["installed"]["one"],title=k[:2]) for k in ids},
                    enabled=[ids[0]])
        rows = mod_library.folder_rows(book)
        with patch.object(mods,"apply_enabled") as apply, self.assertRaises(InterruptedError):
            mod_library.save_selection(book, list(rows), {ids[1]+"/000":True},
                                       review=lambda proposed, changed: False)
        apply.assert_not_called()
        self.assertEqual(book["enabled"],[ids[0]])

    def test_skipped_resources_match_enabled_order_and_keep_filenames_private(self):
        generation = self.root / "set-10"
        generation.mkdir(parents=True, exist_ok=True)
        book = {"enabled": ["complete", "partial"], "generation": generation.name}
        (generation / "applied.json").write_text(json.dumps({"skipped": {
            "partial/000": ["stream:/sound/bgm/private.nus3audio", "sound/config/ignored.bin"],
            "partial/001": ["stage/private.bin", None],
            "inactive/000": ["stream:/sound/bgm/inactive.nus3bank"],
        }}))
        self.s._log_skipped_resources(book, self.root)
        self.native.log.assert_called_once_with("Mod #2 skipped resources=3 audio=2")

    def test_resource_diagnostics_do_not_block_launch_or_follow_invalid_paths(self):
        book = {"enabled": ["one"], "generation": "../set-10"}
        self.s._log_skipped_resources(book, self.root)
        self.native.log.assert_not_called()
        book["generation"] = "set-20"
        self.s._log_skipped_resources(book, self.root)
        self.native.log.assert_called_once_with("Mod resource summary unavailable (FileNotFoundError)")
        generation = self.root / "set-20"
        generation.mkdir(parents=True, exist_ok=True)
        (generation / "applied.json").write_bytes(b"{")
        self.s._log_skipped_resources(book, self.root)
        self.native.log.assert_called_with("Mod resource summary unavailable (JSONDecodeError)")

    def test_unpacked_zip_and_progress_match_the_originals(self):
        archive = self.root / "fixture.zip"
        base = "sample/fighter/test/"
        data = {base + "a.bin": bytes(range(256)) * 32769, base + "b.bin": b"",
                base + "c.bin": b"tail" * 502}
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as f:
            for name, content in data.items():
                f.writestr(name, content)
        output = self.root / "unpacked"
        with patch.object(mods.os, "makedirs", wraps=os.makedirs) as mkdir:
            mods.unpack(archive, output, progress=self.s._progress)
        self.assertEqual(sum(Path(call.args[0]) == output / base for call in mkdir.call_args_list), 1)
        self.assertEqual({k: (output / k).read_bytes() for k in data}, data)
        log = [call.args[0] for call in self.native.log.call_args_list]
        for key in ("Mod manifest ZIP", "Mod selection", "Mod extraction ZIP", "pipelined"):
            self.assertTrue(any(key in line for line in log), key)
        events = [c.args for c in self.native.mod_view.call_args_list if c.args[1] == "unpack_kib"]
        self.assertGreater(len(events), 0)
        self.assertEqual(events[0][3], (sum(map(len, data.values())) + 1023) // 1024)

    def test_parallel_unpack_keeps_member_order_and_isolates_siblings(self):
        import threading
        import launch_io
        archive = self.root / "many.zip"
        output = self.root / "staged"
        block = mods._UNPACK_BLOCK
        files = {}
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as f:
            for i in range(20):
                n = 0 if i == 0 else (6 if i % 5 == 0 else 1)
                payload = b"".join(bytes([i + j]) * block for j in range(n)) + bytes(range(i))
                name = "pack/fighter/c00/%d.bin" % i
                files[name] = hashlib.sha256(payload).digest()
                f.writestr(name, payload)
        # Require actual concurrent opens without relying on wall-clock speed.
        ready = threading.Barrier(4, timeout=5)
        opener = mods._ModOutput._open
        def opening(path, size):
            if int(Path(path).stem) < 4:
                ready.wait()
            return opener(path, size)
        with patch.object(mods._ModOutput, "_open", staticmethod(opening)):
            mods.unpack(archive, output, progress=self.s._progress)
        self.assertEqual({f.relative_to(output).as_posix(): hashlib.sha256(f.read_bytes()).digest()
                          for f in output.rglob("*.bin")}, files)
        line = self.native.log.call_args.args[0]
        self.assertIn("pipelined x4", line)
        self.assertEqual(launch_io.diagnostic(line), line)
        self.assertIsNone(launch_io.diagnostic(line + " private path"))

    def test_parallel_unpack_drains_on_short_write_close_error_or_truncation(self):
        block = bytes(mods._UNPACK_BLOCK)
        for mode, error in (("short", OSError), ("full", OSError), ("truncated", ValueError)):
            with self.subTest(mode=mode):
                opened = []
                def opening(path, size):
                    out = Mock(write=Mock(side_effect=len))
                    out.close.return_value = None
                    out.__enter__ = Mock(return_value=out)
                    out.__exit__ = Mock(side_effect=lambda *args: out.close())
                    if Path(path).name == "3":
                        if mode == "short":
                            out.write.side_effect = lambda data: len(data) - 1
                        if mode == "full":
                            out.close.side_effect = OSError(errno.ENOSPC, "No space left on device")
                    opened.append(out)
                    return out
                with patch.object(mods._ModOutput, "_open", staticmethod(opening)):
                    with self.assertRaises(error) as raised:
                        with mods._ModOutput(self.root, None, 16, 16 * 9 * len(block), True) as output:
                            output._start_writers(4)
                            for i in range(16):
                                output.begin([str(i)], 9 * len(block))
                                for _ in range(8 if mode == "truncated" and i == 3 else 9):
                                    output.write(block)
                if mode == "full":
                    self.assertEqual(raised.exception.errno, errno.ENOSPC)
                self.assertEqual(len(output.workers), 4)
                self.assertFalse(any(t.is_alive() for t in output.workers))
                for out in opened:
                    out.close.assert_called_once()

    def test_parallel_unpack_uses_available_workers_and_bounds_small_files(self):
        import threading
        start = threading.Thread.start
        opener = mods._ModOutput._open
        ready = threading.Barrier(2, timeout=5)
        def opening(path, size):
            if Path(path).name in ("0", "1"):
                ready.wait()
            return opener(path, size)
        def two_only(thread):
            if thread.name == "SSU mod writer 2":
                raise RuntimeError("Unavailable")
            start(thread)
        with patch.object(threading.Thread, "start", two_only), \
                patch.object(mods._ModOutput, "_open", staticmethod(opening)):
            with mods._ModOutput(self.root, None, 140, 140, True) as output:
                self.assertEqual(len(output.workers), 1)
                for i in range(140):
                    output.begin(["many", str(i)], 1)
                    output.write(bytes([i]))
        self.assertEqual(len(output.workers), 2)
        self.assertFalse(any(t.is_alive() for t in output.workers))
        for i in range(140):
            self.assertEqual((self.root / "many" / str(i)).read_bytes(), bytes([i]))

    def test_install_write_failure_never_publishes_damaged_files(self):
        post = {"_idRow": 2, "_sName": "Many files"}
        file = self.archive(["pack/fighter/test/%d.bin" % i for i in range(180)])
        opener = mods._ModOutput._open
        def opening(path, size):
            if Path(path).name == "179.bin":
                raise OSError(errno.ENOSPC, "No space left on device")
            return opener(path, size)
        with patch.object(mods._ModOutput, "_open", staticmethod(opening)):
            with self.assertRaises(OSError) as raised:
                mods.install(post, file)
        self.assertEqual(raised.exception.errno, errno.ENOSPC)
        self.assert_no_new_install()

    def test_buffered_import_rejects_growing_and_shrinking_files(self):
        for source in (b"xy", b"xyzw"):
            with self.assertRaisesRegex(ValueError, "Unexpected mod member size"):
                with mods._ModOutput(self.root, None, 128, 384, True) as out:
                    out.copy(io.BytesIO(source), ["changed"], 3)
            self.assertFalse((self.root / "changed").exists())
            self.assertFalse(any(t.is_alive() for t in out.workers))

    def test_mod_writer_failure_is_reported_before_staging_is_deleted(self):
        import threading
        target = self.root / "conflict"
        target.write_bytes(b"old")
        size = 20 * mods._UNPACK_BLOCK
        with self.assertRaises(FileExistsError):
            with mods._ModOutput(self.root, None, 1, size, True) as writer:
                writer.begin(["conflict"], size)
                for _ in range(20):
                    writer.write(b"x" * mods._UNPACK_BLOCK)
        self.assertFalse(writer.worker.is_alive())
        self.assertEqual(target.read_bytes(), b"old")
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("unavailable")):
            with mods._ModOutput(self.root, None, 1, size, True) as out:
                self.assertIsNone(out.worker)
                out.begin(["fallback"], size)
                for _ in range(20):
                    out.write(b"y" * mods._UNPACK_BLOCK)
        self.assertEqual((self.root / "fallback").stat().st_size, size)

    def test_rar_truncation_never_publishes_partial_install(self):
        archive = self.root / "test.rar"
        archive.write_bytes(b"Rar!\x1a\x07\x01\x00" + bytes(64))
        def incomplete(path, visit):
            sink = visit("pack/fighter/m.bin", 9 * mods.MIB)
            if sink is not None:
                sink.write(b"small")
        self.native.rar_visit.side_effect = incomplete
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            mods.unpack(archive, self.root / "stage")

    def test_solid_7z_members_stay_in_archive_order_with_selected_plugin(self):
        archive = self.root / "fixture.7z"
        archive.write_bytes(b"7z\xbc\xaf\x27\x1c" + bytes(64))
        self.native.mod_members.return_value = [
            (1, "a/fighter/model", 1), (2, "a/plugin.nro", 1), (5, "a/fighter/body", 1)]
        order = []
        def extract(handle, index, path):
            order.append(index)
            Path(path).write_bytes(bytes([index]))
        self.native.unpack_member.side_effect = extract
        with patch("mod_compat.plugin_build", return_value=True):
            info = mods.unpack(archive, self.root / "out", confirm_plugins=lambda *_: "full")
        self.assertTrue(info["check_plugins"])
        self.assertEqual(order, [1, 2, 5])

    def test_rar_uses_validated_paths_and_detects_a_changed_manifest(self):
        for signature in (b"Rar!\x1a\x07\0", b"Rar!\x1a\x07\x01\0"):
            archive = self.root / "download"
            archive.write_bytes(signature + bytes(32))
            folder = self.root / ("version%d" % len(signature))
            def entries(path, visit):
                out = visit("pack\\fighter\\model.bin", 3)
                if out is not None:
                    out.write(b"abc")
            self.native.rar_visit.side_effect = entries
            self.assertEqual(mods.unpack(archive, folder), {})
            self.assertEqual((folder / "pack/fighter/model.bin").read_bytes(), b"abc")
            self.native.rar_visit.side_effect = lambda path, visit: visit("../unsafe", 1)
            with self.assertRaisesRegex(ValueError, "Invalid mod archive path"):
                mods.unpack(archive, folder)
            self.assertFalse((self.root / "unsafe").exists())
            choices = iter(["normal", "new"])
            self.native.rar_visit.side_effect = lambda path, visit: visit(next(choices), 3)
            with self.assertRaisesRegex(ValueError, "changed"):
                mods.unpack(archive, folder)
            self.assertFalse((folder / "new").exists())

    def test_gamebanana_reads_do_not_change_neighboring_bytes(self):
        source = bytes(range(32))
        img = SimpleNamespace(size=32, read=lambda pos, length: source[pos:pos+length])
        wrapped = mods.MenuTextImage(img, [(23, b"abc"), (3, b"DEF")])
        expected = source[:3] + b"DEF" + source[6:23] + b"abc" + source[26:]
        for pos in range(32):
            for length in (0, 1, 3, 8, 32):
                self.assertEqual(wrapped.read(pos, length), expected[pos:pos+length])

    def test_gamebanana_frame_consumes_exactly_one_stream(self):
        try:
            import zstandard as zstd
        except ImportError:
            self.skipTest("zstandard unavailable")
        text = b"Menu text" * 5000
        for write_size in (False, True):
            compressed = zstd.ZstdCompressor(write_content_size=write_size).compress(text)
            for gap in [0, 1, 2, 3, 4, 5, 6, 7, 8, 55, 1000]:
                frame = mods._menu_frame(compressed, len(compressed) + gap)
                if gap in (1, 2, 5):
                    self.assertIsNone(frame)
                    continue
                self.assertEqual(len(frame), len(compressed) + gap)
                dec = zstd.ZstdDecompressor().decompressobj()
                self.assertEqual(dec.decompress(frame), text)
                self.assertTrue(dec.eof)
                self.assertFalse(dec.unused_data)

    def test_patches_change_without_spawning_or_enabling_a_mod(self):
        with patch("subprocess.Popen", side_effect=AssertionError("desktop helper")):
            self.assertEqual(mods.snapshot(), (-1, [("Sample", False, False)]))
            for expected in (1, 0, -1):
                self.assertTrue(self.s.in_game("patch", 1))
                self.assertEqual(mods.snapshot(), (expected, [("Sample", False, False)]))
            self.assertTrue(self.s.in_game("patch", -1))
            self.assertEqual(mods.patches(mods.state()), 0)
        self.native.choose.assert_not_called()

    def test_disabled_installation_does_not_block_signed_in_play(self):
        self.s.read_private.return_value = "saved"
        self.assertEqual(self.s.home(4), "online")
        self.assertTrue(self.s.in_game("online"))
        self.s.get_ticket.assert_called_once_with("saved")
        self.thread.assert_called_once()
        self.native.choose.assert_not_called()
        self.s.signin.assert_not_called()

    def test_online_diagnostics_exclude_identity_credentials_and_network_errors(self):
        import launch_io
        self.assertEqual(self.s.home(4), "ready")
        self.native.log.reset_mock()
        self.s.read_private.return_value = "synthetic-refresh-token"
        details = ("account 86420123 test@example.invalid password=synthetic-pass "
                   "Bearer synthetic-access-token https://192.0.2.4/?session=synthetic "
                   "[2001:db8::1] /private/test-user/session")
        self.s.get_ticket.side_effect = [OSError(details), ("private display name", 2000000000)]
        self.assertFalse(self.s.in_game("online"))
        self.assertTrue(self.s.in_game("online"))
        # Check the call site as well as the final diagnostic filter.
        events = [call.args[0] for call in self.native.log.call_args_list]
        self.assertEqual(events, ["Service online failed (OSError)", "OpenSmash account connected"])
        self.assertEqual(list(filter(None, map(launch_io.diagnostic, events))),
                         ["Service online failed (OSError)"])
        for text in (details, "Service online failed (OSError) " + details,
                     "Lobby check completed\n" + details, "Download failed for " + details):
            self.assertIsNone(launch_io.diagnostic(text))
        self.assertIn("synthetic-refresh-token", self.s.get_ticket.call_args.args)

    def test_unsigned_boot_no_prompt_cancel_and_retry(self):
        self.assertEqual(self.s.home(4), "ready")
        self.native.choose.assert_not_called()
        self.s.signin.assert_not_called()
        self.s.signin.side_effect = ["", "new"]
        self.assertFalse(self.s.in_game("online"))
        self.assertEqual(os.environ["OPENSMASH_SESSION_MODE"], "ready")
        self.assertTrue(self.s.in_game("online"))
        self.s.get_ticket.assert_called_once_with("new")
        self.assertEqual(os.environ["OPENSMASH_SESSION_MODE"], "online")

    def test_expired_session_prompts_only_on_selection(self):
        self.s.read_private.return_value = "old"
        self.s.get_ticket.side_effect = [self.s.SessionExpired(), self.s.SessionExpired(), ("Test player", 2000000000)]
        self.assertEqual(self.s.home(4), "ready")
        self.s.signin.assert_not_called()
        self.assertTrue(self.s.in_game("online"))
        self.s.signin.assert_called_once()

    def test_forced_patches_without_mods_are_reported_to_the_lobby(self):
        self.s.read_private.return_value = "saved"
        mods.change_patches(1)
        self.assertEqual(self.s.home(4), "online")
        self.native.online_mods.assert_called_once_with([], 1, mods._net_files)

    def test_unverified_set_remains_local(self):
        self.s.read_private.return_value = "saved"
        self.book.update(enabled=["one"], generation="set-123")
        mods.save(self.book)
        self.assertEqual(self.s.home(4), "local")
        self.assertFalse(self.s.in_game("online"))
        self.s.get_ticket.assert_not_called()
        self.s.signin.assert_not_called()

    def online_pack(self, paths=("pack/fighter/test.bin",)):
        key = mods.install({"_idRow": 4, "_sName": "Sky: blue"}, self.archive(paths))
        book = mods.state()
        book.update(enabled=[key], generation="set-123")
        mods.save(book)
        folder = self.root / "set-123"
        folder.mkdir()
        (folder / "applied.json").write_text(json.dumps({"mods": [
            key + "/" + part for part in book["installed"][key]["folders"]]}))
        return book, key

    def test_same_overlay_for_late_login_and_next_start_changes(self):
        book, key = self.online_pack(("pack/Body/fighter/body.bin", "pack/HUD/ui/icon.bin"))
        self.assertEqual(self.s.home(4), "ready")
        self.assertNotIn("SSBU_NET_RELAY", os.environ)
        self.native.online_mods.assert_called_once_with([
            (str(self.root / "files" / key / "000"), "Sky_ blue - Body"),
            (str(self.root / "files" / key / "001"), "Sky_ blue - HUD")], -1, mods._net_files)
        image = Mock()
        with patch.object(mods, "ModImage", return_value=image), mods.mount(None) as mounted:
            self.assertIs(mounted, image)
            self.assertTrue(self.s.in_game("online"))
            self.assertEqual(os.environ["SSU_ONLINE_MOD_SET"], "set-123")
            self.assertNotIn("SSU_LOCAL_MOD_SET", os.environ)
            self.assertNotIn("SSU_MOD_RULES", os.environ)
            book.update(enabled=[], generation="")
            mods.save(book)
            self.assertFalse(mods._try_live(book, self.native))
            self.assertEqual(mods.snapshot()[1][-1], ("Sky: blue", False, True))
            self.native.online_mods.assert_called_once()
        self.assertNotIn("SSU_ONLINE_MOD_SET", os.environ)
        image.close.assert_called_once()

    def test_existing_reskin_and_boot_selection_check(self):
        book, key = self.online_pack()
        book["installed"][key].pop("leaves")
        book["code_patches"] = False
        mods.save(book)
        self.s.read_private.return_value = "saved"
        self.assertEqual(self.s.home(4), "online")
        self.native.online_mods.assert_called_once_with([(str(self.root / "files" / key / "000"), "Sky_ blue")], 0, mods._net_files)
        with patch.object(mods, "ModImage", return_value=Mock()), mods.mount(None):
            self.assertEqual(mods.snapshot()[1][-1], ("Sky: blue", True, True))
        mods.change_patches(1)
        with self.assertRaisesRegex(ValueError, "selection changed"), mods.mount(None):
            self.fail("mounted a different patch selection")

    def test_pending_portrait_does_not_exclude_a_named_plugin_from_the_lobby(self):
        import skyline_player as sp
        book, key = self.online_pack()
        (self.root / "files" / key / "000" / "plugin.nro").write_bytes(sample_plugin())
        book["installed"][key].update(skyline="ultimate_shadow", plugin_folder="000")
        os.environ["SSU_SKYLINE_GENERATION"] = book["generation"]
        os.environ["SSU_SKYLINE_NAMES"] = "ultimate_shadow"
        with patch.object(sp, "selected", return_value=[("ultimate_shadow", "fixture")]), \
                patch.object(sp, "_entries", return_value=[]):
            self.assertTrue(mods.prepare_online(book, self.native))
            roots, _, walk = self.native.online_mods.call_args.args
            self.assertEqual(len(roots), 1)
            self.assertIn("plugin.nro", dict(walk(roots[0][0])))
            self.native.log.assert_called_with("Shadow roster entry pending. Reopen SSU before using this fighter.")
            # A different linked player must still be rejected.
            os.environ["SSU_SKYLINE_NAMES"] = "different"
            self.assertFalse(mods.prepare_online(book, self.native))
            self.native.online_mods.assert_called_once()

    def test_failed_scan_and_local_rules_never_join_vanilla(self):
        book, key = self.online_pack()
        self.s.read_private.return_value = "saved"
        self.native.online_mods.return_value = False
        self.assertEqual(self.s.home(4), "local")
        self.native.online_mods.return_value = True
        book["installed"][key]["profile"] = "ice_ball_c01"
        mods.save(book)
        self.assertEqual(self.s.home(4), "local")
        with patch.object(mods, "ModImage", return_value=Mock()), mods.mount(None):
            self.assertEqual(os.environ["SSU_MOD_RULES"], "ice_ball_c01")
            self.assertNotIn("SSU_ONLINE_MOD_SET", os.environ)
        book["installed"][key].pop("profile")
        mods.save(book)
        (self.root / "set-123/applied.json").write_text('{"mods":[]}')
        self.assertEqual(self.s.home(4), "local")
        self.s.get_ticket.assert_not_called()
        self.native.online_mods.assert_called_once()

    def install_guest(self, files, answer="full", av="clean"):
        import mod_compat
        import skyline_deps
        post = {"_idRow": 41, "_sName": "Test gameplay pack"}
        file = dict(self.archive(files), _sAvResult=av)
        with patch.object(mod_compat, "plugin_build", return_value=True), \
                patch.object(skyline_deps, "ensure") as deps:
            key = mods.install(post, file, confirm_plugins=lambda count, slots: answer)
            if key and answer == "full":
                deps.assert_called_once_with(str(self.root), None)
            return key

    def start_plugins(self, key):
        import skyline_player as sp
        import skyline_callbacks
        import standalone
        import mod_compat
        book = mods.state()
        book.update(enabled=[key], generation="set-321")
        mods.save(book)
        folder = self.root / book["generation"]
        folder.mkdir(exist_ok=True)
        (folder/"applied.json").write_text(json.dumps({
            "stages": [], "mods": [key+"/"+s for s in mod_compat.active_folders(book["installed"][key])]}))
        os.environ["OPENSMASH_SESSION_MODE"] = "local"
        self.enterContext(patch.object(standalone, "ROOT", str(self.root)))
        self.enterContext(patch.object(sp, "file_digest", lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()))
        player = self.root / "player/skyline/dump/modules"
        (player.parent/"skyline").mkdir(parents=True, exist_ok=True)
        with patch.object(sp, "plugin_build", return_value=True), \
                patch.object(sp, "reader", lambda p: open(p, "rb")), \
                patch.object(skyline_callbacks, "reader", lambda p: open(p, "rb")), \
                patch.object(sp, "write_atomic", lambda p, data: Path(p).write_bytes(data)), \
                patch.object(sp, "_build", return_value=str(player)) as build:
            sp.prepare(None, "", [], None, self.native, str(self.root))
        self.assertEqual(build.call_args.args[-1], sp.selected(book, str(self.root)))
        self.assertEqual(len(build.call_args.args[-1]), len(mod_compat.plugin_owners(book, [key])))
        self.assertEqual([n for n, _ in build.call_args.args[-1]], list(build.call_args.kwargs["owners"]))
        return book

    def test_same_build_different_copies_preserve_first_owner_and_both_online_folders(self):
        import skyline_player as sp
        data = sample_plugin()
        other = data[:-1] + b"\x01"
        key = self.install_guest({"One/plugin.nro": data, "Two/plugin.nro": other,
                                  "One/fighter/one.bin": b"a", "Two/ui/two.bin": b"b"})
        book = self.start_plugins(key)
        entry = book["installed"][key]
        self.assertEqual(len(entry["plugin_builds"]), 2)
        self.assertEqual(len(set(entry["plugin_builds"].values())), 1)
        self.assertEqual(self.s.home(4), "ready")
        roots, _, walk = self.native.online_mods.call_args.args
        self.assertEqual(len(roots), 2)
        for path, _ in roots:
            self.assertIn(("plugin.nro", len(data)), list(walk(path)))
        for order in [entry["folders"], list(reversed(entry["folders"]))]:
            book["folder_order"] = [key + "/" + sub for sub in order]
            owners = {}
            selected = sp.selected(book, str(self.root), owners)
            self.assertEqual(len(selected), 1)
            name, path = selected[0]
            self.assertEqual(Path(path).parent.name, order[-1])
            self.assertEqual(owners[name], (key, order[0]))
            self.assertEqual(name, "gb_" + hashlib.sha256(Path(path).read_bytes()).hexdigest())
        entry.pop("plugin_builds")
        self.assertEqual(sp.selected(book, str(self.root)), selected)
        (Path(roots[0][0])/"plugin.nro").write_bytes(sample_plugin(2))
        with self.assertRaisesRegex(ValueError, "Reinstall"):
            sp.selected(book, str(self.root))

    def test_shared_plugin_runs_once_but_both_packs_match_and_verify(self):
        import skyline_player as sp
        data = sample_plugin()
        key = self.install_guest({"One/plugin.nro": data, "Two/plugin.nro": data,
                                  "One/fighter/first.bin": b"a", "Two/ui/second.bin": b"b"})
        book = self.start_plugins(key)
        self.assertEqual(len(sp.selected(book, str(self.root))), 1)
        self.assertEqual(self.s.home(4), "ready")
        roots, _, walk = self.native.online_mods.call_args.args
        self.assertEqual(len(roots), 2)
        for path, _ in roots:
            self.assertIn(("plugin.nro", len(data)), list(walk(path)))
        (Path(roots[1][0])/"plugin.nro").write_bytes(sample_plugin(2))
        with self.assertRaisesRegex(ValueError, "Reinstall"):
            sp.selected(book, str(self.root))

    def test_template_guest_names_match_opensmash_build_copies(self):
        import skyline_build as sb
        import skyline
        from nso import Module
        taken = set()
        on_pc = SimpleNamespace(nro=self.root)
        results = []
        for tag, title in enumerate(["First - Cyclone", "Second - Cyclone", "Third 88", "VeryLongCharacterName"], 1):
            data = bytearray(sample_plugin(tag))
            struct.pack_into("<I14s", data, 0x1004, 14, b"smashline_test")
            original = bytes(data)
            guest = Module("sample", raw=original)
            desired = skyline.identity(guest, skyline.mod_slug(title), on_pc)
            expected = skyline.with_module_name(original, guest, desired)
            actual = sb._moveset_copy("example", original, title, taken)
            self.assertEqual(actual, expected)
            self.assertEqual(guest.module_name(), "smashline_test")
            results.append(Module("copy", raw=actual).module_name())
            with (self.root/"bases.txt").open("a") as out:
                out.write(f"{desired} 0 0 {guest.build_id}\n")
        self.assertEqual(len(set(results)), len(results))
        self.assertEqual(results[:3], ["cyclone", "cyclone_", "n_88"])
        self.assertEqual(sb._moveset_copy("example", sample_plugin(), "Example", taken), sample_plugin())

    def test_download_multiple_guest_plugins_and_late_login(self):
        import skyline_player as sp
        import skyline_build as sb
        key = self.install_guest({"A/plugin.nro": sample_plugin(1), "B/plugin.nro": sample_plugin(2),
                                  "A/fighter/effect.bin": b"fx", "B/ui/test.bin": b"ui"})
        self.assertNotIn(key, mods.state()["enabled"])
        book = self.start_plugins(key)
        chosen = sp.selected(book, str(self.root))
        self.assertEqual(len(chosen), 2)
        with patch.object(sb, "RELEASES", {}), patch.object(sb, "reader", lambda p: open(p, "rb")):
            self.assertEqual(set(sb.verified_sources("", self.native, chosen)), {n for n, p in chosen})
        self.assertEqual(self.s.home(4), "ready")
        roots, patches, walk = self.native.online_mods.call_args.args
        self.assertEqual(len(roots), 2)
        self.assertEqual(patches, -1)
        self.assertEqual(sum(rel == "plugin.nro" for root, _ in roots for rel, _ in walk(root)), 2)
        with patch.object(mods, "ModImage", return_value=Mock()), mods.mount(None):
            self.assertEqual(os.environ["SSU_MATCHED_GAMEPLAY_SET"], "set-321")
            self.assertTrue(self.s.in_game("online"))
            self.assertFalse(mods._try_live(book, self.native))
        self.assertNotIn("SSU_MATCHED_GAMEPLAY_SET", os.environ)
        Path(chosen[0][1]).write_bytes(sample_plugin(3))
        with self.assertRaisesRegex(ValueError, "Reinstall"), mods.mount(None):
            self.fail("Changed plugin mounted")
        self.assertEqual(self.s.home(4), "local")
        self.native.online_mods.assert_called_once()

    def test_legacy_pack_can_mount_beside_unrelated_plugins_in_both_modes(self):
        import mod_compat
        key = self.install_guest({"example/plugin.nro": sample_plugin(1)})
        book = self.start_plugins(key)
        original = "thevisitorluigiiceball"
        old = next(k for k, v in mod_compat.PACKAGES.items() if v == original)
        folder = self.root / "files" / old / "000"
        folder.mkdir(parents=True)
        (folder / "effect.bin").write_bytes(b"fx")
        book["installed"][old] = dict(title="Old pack", folders=["000"], profile="ice_ball_c01")
        book["enabled"].append(old)
        mods.save(book)
        names = [k + "/" + s for k, s in mod_compat.ordered_folders(book, book["enabled"])]
        (self.root / book["generation"] / "applied.json").write_text(json.dumps({"mods": names}))
        with patch.object(mods, "ModImage", return_value=Mock()):
            with mods.mount(None):
                self.assertEqual(os.environ["SSU_MOD_RULES"], "ice_ball_c01")
            self.assertEqual(self.s.home(4), "ready")
            roots, mode, walk = self.native.online_mods.call_args.args
            self.assertEqual([Path(p) for p, _ in roots], [self.root / "files" / n for n in names])
            self.assertEqual(mode, -1)
            self.assertEqual(list(walk(str(folder))), [("effect.bin", 2)])
            with mods.mount(None):
                self.assertEqual(os.environ["SSU_MOD_RULES"], "ice_ball_c01")
                self.assertEqual(os.environ["SSU_MATCHED_GAMEPLAY_SET"], book["generation"])
                self.assertTrue(self.s.in_game("online"))
        self.assertNotIn("SSU_MOD_RULES", os.environ)
        for name in (original, "gb_" + mod_compat.PLUGINS[original]):
            self.assertEqual(mods._legacy_rule(book, [name], verify=True), "")

    def test_plugin_identity_is_local_and_relay_uses_desktop_paths_and_sizes(self):
        signatures = []
        for tag in (1, 2, 1):
            key = self.install_guest({"pack/plugin.nro": sample_plugin(tag)})
            self.start_plugins(key)
            self.assertEqual(self.s.home(4), "ready")
            roots, mode, walk = self.native.online_mods.call_args.args
            self.assertEqual(len(roots), 1)
            self.assertEqual(list(walk(roots[0][0])), [("pack/plugin.nro", len(sample_plugin()))])
            signatures.append(mods.state()["installed"][key]["skyline"])
        self.assertNotEqual(signatures[0], signatures[1])
        self.assertEqual(signatures[0], signatures[2])

    def test_desktop_variant_defaults_folder_choice_and_named_plugins(self):
        spec = importlib.util.spec_from_file_location("desktop_mods", PS5.parent/"mods.py")
        desktop = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"_opensmash_io": None}), patch.object(sys, "path", sys.path[:]):
            spec.loader.exec_module(desktop)
        import mod_compat
        import skyline_player as sp
        files = {
            "Battle/fighter/test.bin": b"b", "Modern/fighter/test.bin": b"m",
            "Battle/logic/style.nro": sample_plugin(2), "Modern/logic/style.nro": sample_plugin(1),
            "Battle/logic/libsmashline_plugin.nro": b"provided by the runtime",
            "Add-on/ui/test.bin": b"ui",
        }
        zip_path = self.root/"styles.zip"
        with zipfile.ZipFile(zip_path, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        tree = desktop.Tree(str(self.root/"pc"))
        desktop.install(tree, str(zip_path), "Test gameplay pack")
        expected = desktop.seen(tree, tree.load())
        self.assertEqual(len(expected), 2)
        key = self.install_guest(files)
        book = self.start_plugins(key)
        roots = mods._net_roots(book)
        self.assertEqual([label for _, label in roots], expected)
        for path, label in roots:
            self.assertEqual(sorted(mods._net_files(path)), sorted(mods._net_files(os.path.join(tree.mods, label))))
        chosen = sp.selected(book, str(self.root))
        self.assertEqual(len(chosen), 1)
        self.assertTrue(chosen[0][1].endswith("/logic/style.nro"))
        entry = book["installed"][key]
        switches = [(self.s.X, i+1) for i, sub in enumerate(entry["folders"]) if entry["leaves"][sub] != "Add-on"]
        with patch.object(self.s, "menu", side_effect=switches+[(self.s.X, 0)]):
            choice = self.s._choose_folders(entry)
        self.assertNotEqual(choice, mod_compat.active_folders(entry))
        with patch.object(mods, "apply_enabled") as apply:
            mods.enable(key, True, folders=choice)
            modified = apply.call_args.args[0]
        other = sp.selected(modified, str(self.root))
        self.assertEqual(len(other), 1)
        self.assertNotEqual(chosen[0][0], other[0][0])
        with self.assertRaisesRegex(ValueError, "last apply"):
            mods._net_roots(modified)
        self.assertEqual(mods.state(), book)
        with self.assertRaises(ValueError):
            mods.enable(key, True, folders=["999"])
        broken = entry["plugin_files"]
        for record in broken:
            record[2] = "../style.nro"
        with self.assertRaisesRegex(ValueError, "path"):
            sp.selected(book, str(self.root))

    def test_multi_page_choices_and_cancel(self):
        folders = ["%03d" % i for i in range(8)]
        entry = {"folders": folders, "selected_folders": ["000"]}
        with patch.object(self.s, "menu", side_effect=[(self.s.X, 6), (self.s.X, 3),
                                                       (self.s.X, 4), (self.s.X, 0)]):
            self.assertEqual(self.s._choose_folders(entry), ["000", "007"])
        with patch.object(self.s, "menu", side_effect=[(self.s.X, 1), (self.s.BACK, 0)]):
            self.assertIsNone(self.s._choose_folders(entry))
        self.assertEqual(entry["selected_folders"], ["000"])

    def test_moveset_alongside_resources_survives_install_and_restart(self):
        import skyline_player as sp
        folder = "atmosphere/contents/01006A800016E000/romfs/skyline/plugins/"
        key = self.install_guest({"ultimate/mods/Ike Moveset/fighter/test.bin": b"model",
                                  folder + "custom.nro": sample_plugin(2),
                                  folder + "LibArcropolis.NRO": b"runtime",
                                  folder + "libsmashline_hook.nro": b"runtime"})
        book = self.start_plugins(key)
        entry = book["installed"][key]
        self.assertEqual(entry["selected_folders"], ["000", "001"])
        self.assertNotIn("plugin_paths", entry)
        self.assertEqual(self.installed_names(key), ["000/fighter/test.bin", "001/" + folder + "custom.nro"])
        self.assertEqual(len(sp.selected(book, str(self.root))), 1)
        entry["selected_folders"] = ["000"]
        self.assertEqual(sp.selected(book, str(self.root)), [])

    def test_sibling_code_requires_full_consent_and_validates_on_upgrade(self):
        full = {"pack/fighter/luigi/model/body/c01/model.numdlb": b"shirt",
                "plugins/libmoveset.nro": sample_plugin()}
        self.assertIsNone(self.install_guest(full, answer=None))
        self.assert_no_new_install()
        key = self.install_guest(full, answer="costume")
        self.assertFalse(any(p.endswith(".nro") for p in self.installed_names(key)))
        before = mods.state()
        with patch.object(mods, "save", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.install_guest(full)
        self.assertEqual(mods.state(), before)
        self.assertFalse(any(p.endswith(".nro") for p in self.installed_names(key)))
        self.assertEqual(self.install_guest(full), key)
        self.assertEqual(len(mods.state()["installed"][key]["plugin_files"]), 1)
        self.assertTrue(mods.delete_mod(key))
        self.assertFalse((self.root / "files" / key).exists())

    def test_invalid_sibling_does_not_publish_partial_mod(self):
        with self.assertRaises(ValueError):
            self.install_guest({"pack/fighter/x.bin": b"x", "plugins/libbad.nro": b"bad"})
        self.assert_no_new_install()

    def test_sibling_alternatives_stay_selectable_without_double_loading(self):
        import skyline_player as sp
        key = self.install_guest({"pack/fighter/x.bin": b"x", "pack/plugin.nro": sample_plugin(1),
                                  "other/plugin.nro": sample_plugin(2), "Optional/alt.nro": sample_plugin(3),
                                  "plugins/helper.nro": sample_plugin(4), "Wi-Fi/net.nro": sample_plugin(5)})
        book = self.start_plugins(key)
        entry = book["installed"][key]
        self.assertEqual(len(entry["plugin_files"]), 5)
        self.assertEqual(len(sp.selected(book, str(self.root))), 2)
        self.assertEqual({entry["leaves"][s] for s in entry["selected_folders"]}, {"pack", "Shared plugins"})
        entry["selected_folders"] = [sub for _, sub, rel in entry["plugin_files"] if rel == "other/plugin.nro"]
        self.assertTrue(sp.selected(book, str(self.root))[0][1].endswith("/other/plugin.nro"))

    def test_loose_spirit_pack_gets_a_single_ui_root(self):
        full = {"Board/message/msg_spirits.msbt": b"text", "Board/param/database/ui_spirit_db.prc": b"db",
                "Board/replace/spirits/spirits_0/a.bntx": b"one",
                "Board/replace_patch/spirits/spirits_0/b.bntx": b"two"}
        post = {"_idRow": 42, "_sName": "Board"}
        for prefix in ("", "ui/"):
            key = mods.install(post, self.archive({p.replace("Board/", "Board/" + prefix): b
                                                   for p, b in full.items()}))
            self.assertEqual(self.installed_names(key), sorted("000/ui/" + p.split("/", 1)[1] for p in full))

    def test_forward_aliases_resolve_independently_of_order_and_keep_real_files(self):
        import mods as resources
        links = {1: ("one", 2), 2: ("two", 3), 3: ("three", 4), 4: ("four", 8),
                 5: ("loop", 5), 6: ("left", 7), 7: ("right", 6), 9: ("missing", 10)}
        for order in (links, dict(reversed(list(links.items())))):
            self.assertEqual(resources.resolve_file_shares(order, {4: 0, 8: 42}.get),
                             {1: 0, 2: 0, 3: 0, 5: None, 6: None, 7: None, 9: None})
        many = {n: (str(n), n + 1) for n in range(3000)}
        self.assertEqual(set(resources.resolve_file_shares(many, {3000: 7}.get).values()), {7})

    def test_unresolved_share_counts_are_per_pack_and_separate_from_skipped_files(self):
        import mods as resources
        import mod_feedback as feedback
        book = {"enabled": ["a", "b", "c"], "installed": {"a": {}, "b": {}, "c": {}}}
        owners = {}
        reports = {}
        for folder, target in (("a/000", "alpha"), ("b/000", "beta"), ("a/001", "gamma")):
            sub = self.root / folder
            sub.mkdir(parents=True)
            config = {"share-to-added": {"missing": [target]}}
            (sub / "config.json").write_text(json.dumps(config))
            reports[folder] = {"resources": 1}
        resources.mod_config(SimpleNamespace(mods=self.root), list(reports), share_owners=owners)
        self.assertEqual(len(owners), 3)
        for target in ("alpha", "gamma"):
            pair = (resources.config_hash(target)[0], resources.config_hash("missing")[0])
            reports[owners[pair]]["unresolved_share"] = 1
        reports["b/000"].update(folder=1, unresolved_share=1)
        (self.root / "applied.json").write_text(json.dumps({"resource_results": reports}))
        status = feedback.mounted(book, self.root)
        self.assertEqual(status["a"][0], feedback.PARTIAL)
        self.assertIn("2 shared file references", status["a"][1])
        self.assertNotIn("skipped", status["a"][1])
        self.assertEqual(status["b"][0], feedback.FAILED)
        self.assertIn("1 skipped", status["b"][1])
        self.assertEqual(status["c"][0], feedback.LOADED)

    def test_ai_archive_uses_full_fighter_path_once(self):
        post = {"_idRow": 42, "_sName": "AI"}
        target = "brave/ai/param/attack_list_param.prc"
        for prefix in ("", "fighter/"):
            key = mods.install(post, self.archive({"Choice/" + prefix + target: b"data"}))
            self.assertEqual(self.installed_names(key), ["000/fighter/" + target])
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "unknown/ai/param/attack_list_param.prc"
            file.parent.mkdir(parents=True)
            file.write_bytes(b"example")
            mods._restore_fighter_ai(tmp)
            self.assertTrue(file.is_file())

    def test_source_only_archive_guidance_before_download_and_after_import(self):
        import mod_warnings
        for f in ("plugin-source.zip", "arena_enabler_source_code.rar"):
            self.assertIn("source code", " ".join(mod_warnings.download({"_sFile": f})))
        self.assertFalse(mod_warnings.download({"_sFile": "resource.zip"}))
        with self.assertRaisesRegex(ValueError, "plugin source code"):
            mods.install({"_idRow": 42, "_sName": "Example"},
                         self.archive({"Code/Cargo.toml": b"", "Code/src/lib.rs": b"source"}))
        self.assert_no_new_install()

    def test_legacy_unmapped_parameter_explains_why(self):
        with self.assertRaisesRegex(ValueError, "lacks the game folder and file path"):
            mods.install({"_idRow": 3, "_sName": "Legacy"}, self.archive({"Mod/0xDD459CC8.prc": b"data"}))
        self.assert_no_new_install()

    def test_plugin_templates_and_console_extras_are_kept_out_of_resource_results(self):
        import mods as resources
        import mod_feedback
        folder = self.root / "examples"
        base = "atmosphere/contents/01006A800016E000/"
        settings = ["configs/example.toml", base + "manual_html/index.html", base + "exefs/main.npdm",
                    base + "romfs_metadata.bin", base + "romfs/arcropolis.toml",
                    "fighter/test/motion/body/c00_old/backup.nuanmb"]
        active = ["fighter/test/motion/body/c00/active.nuanmb", "stage/name_old/a.nutexb",
                  "configs/other.bin", "fighter/test/params/config.toml"]
        for path in settings + active:
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"ok")
        self.assertEqual(sorted(p for p, _ in resources.mod_files(folder)), sorted(active))
        self.assertTrue(all((folder / path).is_file() for path in settings))
        def guide(mid, name):
            return " ".join(mod_feedback.guide_rows(mid, {}, {"installed": {}}, str(self.root), file=name))
        self.assertIn("templates", guide(686693, "pack.zip"))
        self.assertIn("Effects only", guide(447919, "effect.zip"))
        self.assertNotIn("Effects only", guide(447919, "alpha_origin.zip"))

    def test_code_only_plugin_alternatives_default_to_one(self):
        import skyline_player as sp
        import mod_feedback
        key = self.install_guest({"on 100%/skill.nro": sample_plugin(1), "on Death/skill.nro": sample_plugin(2)})
        book = self.start_plugins(key)
        entry = book["installed"][key]
        self.assertEqual(set(entry["leaves"].values()), {"on 100%", "on Death"})
        first = sp.selected(book, str(self.root))
        self.assertEqual(len(first), 1)
        entry["selected_folders"] = ["001"]
        second = sp.selected(book, str(self.root))
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first[0][0], second[0][0])
        self.assertEqual(mod_feedback.overlaps(book, {key}, self.root), [])
        entry["selected_folders"] = ["000", "001"]
        warnings = mod_feedback.overlaps(book, {key}, self.root)
        self.assertTrue(any("on 100%" in line and "on Death" in line for line in warnings))
        book["enabled"] = []
        self.assertEqual(sp.selected(book, str(self.root)), [])

    def test_slot_effects_request_standard_modules_without_guest(self):
        import mod_compat
        import skyline_player as sp
        import launch_setup
        import nca
        import mods as resources
        files = {"Theme/effect/fighter/test/ef_test_c05.eff": b"fx"}
        key = mods.install({"_idRow": 42, "_sName": "Theme"}, self.archive(files))
        def build(*args, **kwargs):
            self.assertTrue(resources.ONE_SLOT_PLUGIN)
            return {"files": 1}
        book = mods.state()
        with patch.object(mod_compat, "plugin_build", return_value=True), patch.object(mods, "_support_files") as deps, \
                patch.object(launch_setup, "player_filesystem", return_value=nullcontext(SimpleNamespace(size=4096))), \
                patch.object(nca, "write_layers"), patch.object(resources, "_apply", side_effect=build):
            mods.apply_enabled(book, [key], at_start=True)
            deps.assert_called_once()
        self.assertTrue(mods.effects_only(book))
        with self.assertRaises(ValueError):
            mods._check_player(book)
        os.environ["OPENSMASH_SESSION_MODE"] = "local"
        base = self.root / "player/skyline/dump"
        (base / "skyline").mkdir(parents=True)
        gen = self.root / book["generation"]
        (gen / "applied.json").write_text(json.dumps({"stages": [], "mods": [key + "/000"]}))
        with patch.object(sp, "plugin_build", return_value=True), patch.object(sp, "reader", lambda p: open(p, "rb")), \
                patch.object(sp, "write_atomic", lambda p, data: Path(p).write_bytes(data)), \
                patch.object(sp, "_build", return_value=str(base / "modules")) as link:
            sp.prepare(None, "", [], None, self.native, str(self.root))
        self.assertTrue(link.call_args.kwargs["standard"])
        self.assertEqual(link.call_args.args[-1], [])
        self.assertEqual(mods._check_player(book), (True, False))
        self.assertEqual(mods._online_selection(book)[4], ())
        mods.apply_enabled(book, [], at_start=True)
        self.assertFalse(mods.effects_only(mods.state()))

    def test_effect_support_is_scoped_and_unavailable_dependency_is_atomic(self):
        import mod_compat
        fx = self.root / "files/one/000/effect/fighter/sample"
        fx.mkdir(parents=True)
        (fx / "ef_sample.eff").write_bytes(b"normal")
        self.assertFalse(mods._slot_effects([self.root / "files/one/000"]))
        (fx / "ef_sample_c01.eff").write_bytes(b"costume")
        self.assertTrue(mods._slot_effects([self.root / "files/one/000"]))
        with patch.object(mod_compat, "plugin_build", return_value=True), \
                patch.object(mods, "_support_files", side_effect=ValueError("Missing support file")), \
                self.assertRaisesRegex(ValueError, "Missing support file"):
            mods.apply_enabled(self.book, ["one"])
        self.assertEqual(mods.state(), self.book)
        self.assertFalse(list(self.root.glob("set-*")))
        stale = dict(self.book, enabled=["one"], generation="set-1", effects_generation="set-2")
        self.assertFalse(mods.effects_only(stale))
        os.environ["SSU_EFFECTS_GENERATION"] = "set-2"
        with self.assertRaisesRegex(ValueError, "Effect selection changed"):
            mods._check_player(stale)

    def test_plugin_download_cancel_costume_and_bad_guest(self):
        full = {"pack/plugin.nro": sample_plugin(),
                "pack/fighter/luigi/model/body/c01/model.numdlb": b"shirt"}
        self.assertIsNone(self.install_guest(full, answer=None))
        self.assert_no_new_install()
        key = self.install_guest(full, answer="costume")
        self.assertTrue(mods.state()["installed"][key]["costume_only"])
        self.assertFalse(any(p.endswith(".nro") for p in self.installed_names(key)))
        self.assertEqual(self.install_guest(full), key)
        self.assertTrue(mods.state()["installed"][key]["skyline"].startswith("gb_"))
        for data in (b"unknown", sample_plugin()[:260], sample_plugin().replace(b"main\0", b'bad"\0')):
            with self.assertRaises(ValueError):
                self.install_guest({"bad/plugin.nro": data})
        with self.assertRaises(ValueError):
            self.install_guest({"bad/plugin.nro": sample_plugin()}, av="flagged")
        self.assertTrue(self.install_guest({"pack/plugin.nro": sample_plugin()}, av=None))
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_added_stage_online_after_link_and_mismatch(self):
        from test_ps5_stages import stages, parse, example
        book, key = self.online_pack()
        folder = self.root / book["generation"]
        applied = json.loads((folder / "applied.json").read_text())
        applied["stages"] = ["ui_stage_example"]
        (folder / "applied.json").write_text(json.dumps(applied))
        route = folder / "stages.bin"
        route.write_bytes(stages.stages_bin(parse(example())))
        self.assertEqual(self.s.home(4), "local")
        self.native.online_mods.assert_not_called()
        os.environ.update(SSU_SKYLINE_GENERATION="set-123", SSU_STAGE_ONLY="1",
                          SSU_STAGE_GENERATION="set-123")
        self.s.read_private.return_value = "saved"
        self.assertEqual(self.s.home(4), "online")
        self.assertEqual(len(self.native.online_mods.call_args.args), 3)
        old = self.native.online_mods.call_args
        with patch.object(mods, "ModImage", return_value=Mock()), mods.mount(None):
            self.assertEqual(os.environ["SSU_MATCHED_GAMEPLAY_SET"], "set-123")
        changed = bytearray(route.read_bytes())
        changed[24] ^= 1
        route.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, "selection changed"), mods.mount(None):
            self.fail("Stage route changed during sign-in")
        self.assertEqual(self.s.home(4), "online")
        self.assertEqual(old, self.native.online_mods.call_args)
        route.unlink()
        for k in ("SSU_SKYLINE_GENERATION", "SSU_STAGE_ONLY", "SSU_STAGE_GENERATION"):
            del os.environ[k]
        self.assertEqual(self.s.home(4), "local")

    def test_plugin_recovery_cannot_join_unmodded(self):
        os.environ["SSU_PLUGIN_RECOVERY"] = "1"
        self.s.read_private.return_value = "saved"
        self.assertEqual(self.s.home(4), "local")
        self.native.online_mods.assert_not_called()
        self.s.get_ticket.assert_not_called()
        self.assertFalse(self.s.in_game("online"))
        with mods.mount("base") as mounted:
            self.assertEqual(mounted, "base")

    def test_changes_keep_mounted_overlay_alive_until_relaunch(self):
        self.book.update(enabled=["one"], generation="set-123")
        mods.save(self.book)
        folder = self.root / "set-123"
        folder.mkdir()
        (folder / "overlay.bin").write_bytes(b"test")
        image = Mock()
        with patch.object(mods, "ModImage", return_value=image), mods.mount(object()) as mounted, \
                patch.dict(sys.modules, {"mods": Mock(), "launch_setup": Mock(), "nca": Mock()}):
            self.assertIs(mounted, image)
            self.assertEqual(mods.snapshot()[1], [("Sample", True, True)])
            self.native.choose.side_effect = AssertionError("Unexpected second mod list")
            self.assertTrue(self.s.in_game("toggle", 0))
            self.assertEqual(self.s.settings_snapshot()[1], [("Sample", False, True, True)])
            self.assertEqual(mods.snapshot()[1], [("Sample", True, True)])
            self.assertTrue(self.s.in_game("apply_mods"))
            self.assertEqual(mods.snapshot()[1], [("Sample", False, True)])
            self.assertEqual((folder/"overlay.bin").read_bytes(), b"test")
        image.close.assert_called_once()
        with mods.mount(None):
            self.assertEqual(mods.snapshot()[1], [("Sample", False, False)])
            self.assertFalse(folder.exists())

    def test_live_textures_rebase_and_clear_without_switching_the_mounted_image(self):
        setup, overlay = Mock(), Mock()
        setup.player_filesystem.return_value = nullcontext(object())
        overlay.mod_files.return_value = [("fighter/luigi/model/body/c01/a.nutexb", "a")]
        self.native.local_skins.return_value = True
        self.book.update(enabled=["one"], generation="set-234")
        os.environ["OPENSMASH_SESSION_MODE"] = "local"
        with patch.dict(sys.modules, {"mods": overlay, "launch_setup": setup}), \
                patch.object(mods, "_mounted", "set-123"), patch.object(mods, "_at_boot", ()), \
                patch.object(mods, "_running", ()), patch.object(mods, "_textures", side_effect=[[b"a"], [b"b"]]):
            self.assertTrue(mods._try_live(self.book, self.native))
            self.native.local_skins.assert_called_once_with([(b"a", b"b")])
            self.assertEqual(mods._mounted, "set-123")
            self.book["enabled"] = []
            self.assertTrue(mods._try_live(self.book, self.native))
            self.native.local_skins.assert_called_with([])
            self.book["enabled"] = ["one"]
            overlay.mod_files.return_value.append(("fighter/luigi/model/body/c01/a.numdlb", "b"))
            self.assertFalse(mods._try_live(self.book, self.native))
            overlay.mod_files.return_value.pop()
            self.book["installed"]["one"]["profile"] = "ice_ball_c01"
            self.assertFalse(mods._try_live(self.book, self.native))
            self.book["installed"]["one"].pop("profile")
            os.environ["OPENSMASH_SESSION_MODE"] = "online"
            self.assertFalse(mods._try_live(self.book, self.native))
            self.assertEqual(self.native.local_skins.call_count, 2)

    def test_failed_commit_preserves_original_book_and_removes_new_overlay(self):
        overlay = Mock()
        def stage(tree, *args, **kwargs):
            writer = tree.packs
            writer.place(writer.encode(b"new", "raw", None))
            writer.finish(self.native.log)
            self.assertTrue(Path(writer.created[0]).exists())
            return {"files": 1}
        overlay._apply.side_effect = stage
        setup = Mock()
        setup.player_filesystem.return_value = nullcontext(SimpleNamespace(size=1))
        with patch.dict(sys.modules, {"mods": overlay, "launch_setup": setup, "nca": Mock()}), \
                patch.object(mods, "save", side_effect=OSError("full")), self.assertRaises(OSError):
            mods.enable("one", True)
        setup.player_filesystem.assert_called_once_with(with_mods=False)
        self.assertEqual(mods.state(), self.book)
        self.assertFalse(list(self.root.glob("set-*")))
        self.assertFalse(list((self.root/"resource-packs").glob("*.bin")))

    def test_failed_final_progress_discards_overlay_before_retry(self):
        overlay = Mock()
        overlay._apply.return_value = {"files": 1}
        setup = Mock()
        setup.player_filesystem.return_value = nullcontext(SimpleNamespace(size=1))
        def stop(stage):
            if stage == "Saving mod selection":
                raise InterruptedError("menu closed")
        with patch.dict(sys.modules, {"mods": overlay, "launch_setup": setup, "nca": Mock()}), \
                self.assertRaises(InterruptedError):
            mods.apply_enabled(self.book, ["one"], stop)
        self.assertEqual(mods.state(), self.book)
        self.assertFalse(list(self.root.glob("set-*")))

    def test_failed_selection_commit_preserves_input_and_cleans_scratch(self):
        overlay = Mock()
        overlay._apply.return_value = {"files": 1}
        setup = Mock()
        setup.player_filesystem.return_value = nullcontext(SimpleNamespace(size=1))
        with patch.dict(sys.modules, {"mods": overlay, "launch_setup": setup, "nca": Mock()}), \
                patch.object(os, "replace", side_effect=OSError(errno.ENOSPC, "full")), \
                self.assertRaises(OSError):
            mods.apply_enabled(self.book, ["one"])
        self.assertEqual(mods.state(), self.book)
        self.assertFalse((self.root / "library.json.tmp").exists())
        self.assertFalse(list(self.root.glob("set-*")))

    def test_settings_batch_keeps_priority_and_builds_once(self):
        s = self.s
        book = mods.state()
        book["installed"]["two"] = {"title": "Two", "folders": ["000", "001"], "file": "two.zip"}
        book["installed"]["three"] = {"title": "Three", "folders": ["000"], "file": "three.zip"}
        book["enabled"] = ["three"]
        book["folder_order"] = ["two/001", "one/000", "two/000", "three/000"]
        mods.save(book)
        with patch.object(s, "menu", side_effect=AssertionError("Unexpected second mod list")), \
             patch.object(s, "_choose_folders", return_value=["001"]), \
             patch.object(mods, "apply_enabled", return_value=False) as apply:
            for index in range(3):
                self.assertTrue(s.in_game("toggle", index))
            apply.assert_not_called()
            self.assertEqual(len(s._mod_edits), 3)
            self.assertTrue(s.in_game("apply_mods"))
        apply.assert_called_once()
        updated, enabled = apply.call_args.args[:2]
        self.assertEqual(enabled, ["two", "one"])
        self.assertEqual(updated["installed"]["two"]["selected_folders"], ["001"])
        self.assertFalse(s._mod_edits)
        self.assertEqual(updated["folder_order"], book["folder_order"])
        self.assertEqual(mods.state(), book)

    def test_compact_and_sparse_mod_maps_read_identical_game_bytes(self):
        import mods as desktop
        from nca import write_layers
        import random
        rng = random.Random(10910)
        original = rng.randbytes(768)
        base = SimpleNamespace(read=lambda at, n: original[at:at+n])
        start, arc_at, head = 768, 64, 256
        layers = [(0, 0, 0), (380, 0, 380)]
        for count in (0, 1, 3, 100):
            changes = [rng.randbytes(rng.randrange(0, 38)) for _ in range(count + 1)]
            aliases = []
            expected = original + changes[0]
            sparse = packed = bytes(head) + changes[0]
            for i in range(count):
                at, n = rng.randrange(280, 346), rng.randrange(40, 141)
                aliases.append((len(expected) - arc_at, at, n))
                expected += original[arc_at+at:arc_at+at+n] + changes[i+1]
                sparse += bytes(n) + changes[i+1]
                packed += changes[i+1]
            for compact, payload in ((False, sparse), (True, packed)):
                spans, meta = desktop._overlay_extents(layers, start, arc_at, start, len(expected),
                                                        1, head, aliases, compact)
                self.assertEqual(meta, len(payload))
                tail = b"test metadata"
                spans.append((len(expected), len(expected)+len(tail), 1, meta))
                entries = desktop.split_layers(layers, start, spans)
                write_layers(str(self.root / desktop.MODDED_MAP), len(expected)+len(tail), entries)
                (self.root / "overlay.bin").write_bytes(payload + tail)
                image = mods.ModImage(base, str(self.root))
                try:
                    self.assertEqual(image.read(0, image.size), expected + tail)
                    for _ in range(20):
                        offset = rng.randrange(image.size)
                        length = rng.randrange(1, image.size - offset + 1)
                        self.assertEqual(image.read(offset, length), (expected+tail)[offset:offset+length])
                finally:
                    image.close()
        with self.assertRaisesRegex(desktop.Error, "span"):
            desktop._overlay_extents(layers, start, arc_at, start, start+20, 1, head,
                                     [(start-arc_at, 31, 21)], True)

    def test_batch_back_discard_undo_and_folder_cancel_do_not_write(self):
        s = self.s
        book = mods.state()
        book["installed"]["many"] = {"title": "Two", "folders": ["000", "001"], "file": "two.zip"}
        mods.save(book)
        with patch.object(s, "menu", side_effect=AssertionError("Unexpected second mod list")), \
             patch.object(s, "_choose_folders", return_value=None), patch.object(mods, "apply_enabled") as apply:
            self.assertTrue(s.in_game("toggle", 0))
            self.assertTrue(s.in_game("discard_mods"))
            self.assertFalse(s._mod_edits)
            for index in (0, 0, 1):
                self.assertTrue(s.in_game("toggle", index))
            self.assertFalse(s._mod_edits)
            self.assertTrue(s.in_game("apply_mods"))
            apply.assert_not_called()
            self.assertEqual(mods.state(), book)

    def test_settings_batch_survives_error_and_can_be_corrected(self):
        s = self.s
        book = mods.state()
        for n in range(2, 10):
            book["installed"][str(n)] = {"title": str(n), "folders": ["000"], "file": "file.zip"}
        mods.save(book)
        with patch.object(s, "menu", side_effect=AssertionError("Unexpected second mod list")), \
             patch.object(s, "notice") as notice, \
             patch.object(mods, "apply_enabled", side_effect=[ValueError("conflict"), True]) as apply:
            self.assertTrue(s.in_game("toggle", 0))
            self.assertTrue(s.in_game("toggle", 8))
            self.assertFalse(s.in_game("apply_mods"))
            self.assertEqual(len(s._mod_edits), 2)
            self.assertTrue(s.in_game("toggle", 8))
            self.assertTrue(s.in_game("apply_mods"))
            self.assertFalse(s._mod_edits)
        self.assertEqual([c.args[1] for c in apply.call_args_list], [["one", "9"], ["one"]])
        notice.assert_called_once_with("SmashStation Ultimate", "conflict")

    def test_no_space_keeps_pending_switches_and_safe_error_code(self):
        import launch_io
        s = self.s
        error = OSError(errno.ENOSPC, "sensitive path", "private output")
        with patch.object(s, "notice") as notice, patch.object(mods, "apply_enabled", side_effect=[error, False]):
            self.assertTrue(s.in_game("toggle", 0))
            self.assertFalse(s.in_game("apply_mods"))
            self.assertEqual(list(s._mod_edits), ["one"])
            self.assertEqual(mods.state()["enabled"], [])
            self.assertIn("storage is full", notice.call_args.args[1])
            self.assertTrue(s.in_game("apply_mods"))
            self.assertFalse(s._mod_edits)
        event = "Mod apply OS error: %d" % errno.ENOSPC
        self.native.log.assert_any_call(event)
        for line in (event, "Additional visible roster entries: 60", "Mod overlay written: 732168192 bytes",
                     "Mod overlay staged before failure: 2000 bytes"):
            self.assertEqual(launch_io.diagnostic(line), line)
            self.assertIsNone(launch_io.diagnostic(line + " private output"))

    def test_css_and_classic_route_descriptions_explain_missing_fighters(self):
        import mod_requirements as req
        self.assertIn("freeze Random", self.s._description({"_idRow":642813, "_sText":"Author note"}))
        self.assertIn("Squad Strike", self.s._description({"_idRow":573626}))
        self.assertEqual(req.requirements({}, 764329), [(0, "Conker (Moveset)", 719884)])
        self.assertEqual(req.requirements({"_idRow":764329}, 123, inherited=2), [(2, "Conker (Moveset)", 719884)])
        self.assertEqual(req.requirements({"_idRow":719884}, 764329), [])

    def test_card_does_not_reopen_installed_list(self):
        s = self.s
        with patch.object(s, "menu", side_effect=AssertionError("Unexpected second mod list")), \
             patch.object(s, "browser", return_value=(s.X, 0, "")) as browser, \
             patch.object(mods, "apply_enabled", return_value=True) as apply:
            s.toggle("one", s._local_card("one", mods.state()))
        apply.assert_called_once()
        self.assertEqual(apply.call_args.args[1], ["one"])
        self.assertEqual(browser.call_args_list[0].args[0], s.MANAGE)
        self.assertFalse(s._mod_edits)

    def test_shop_and_settings_share_the_same_library(self):
        self.s.public_json = Mock(return_value={"_aRecords": [], "_aMetadata": {"_nRecordCount": 0}})
        self.native.mod_view.side_effect = [(0, 0, ""), (self.s.INSTALLED, 0, ""), (self.s.BACK, 0, "")]
        self.assertTrue(self.s.in_game("mods"))
        pages = self.native.mod_view.call_args_list
        self.assertEqual(pages[1].args[0], self.s.CATALOG)
        self.assertEqual(pages[2].args[0], self.s.LIBRARY)
        self.assertEqual(pages[2].args[5], [(0,"Sample","","",1)])

    def test_preview_hosts_and_formats(self):
        root = "https://images.gamebanana.com/img/ss/mods"
        pic = {"_sBaseUrl":root, "_sFile530":"530-90_img.jpg","_sFile":"orig.png"}
        item = {"_aPreviewMedia":{"_aImages":[pic]}}
        self.assertEqual(list(self.s._preview_urls(item)), [root+"/530-90_img.jpg",root+"/orig.png"])
        for name in ("../test.jpg", "file.exe", "//host/x.jpg", "bad.png?x=3"):
            pic["_sFile530"] = name
            self.assertEqual(list(self.s._preview_urls(item)), [root+"/orig.png"])
        pic["_sBaseUrl"] = "https://images.gamebanana.com.example.org/img/ss/mods"
        self.assertEqual(list(self.s._preview_urls(item)), [])

    def test_paging_search_and_return(self):
        s = self.s
        s._previews = Mock()
        page = [{"_sName":str(i), "_idRow":i+100} for i in range(8)]
        s.public_json = Mock(side_effect=[{"_aRecords":p, "_aMetadata":{"_nRecordCount":9}}
                                         for p in [page, page[:1], []]])
        self.native.mod_view.side_effect = [(0,0,""),(s.NEXT,3,""),(0,0,""),(s.PREV,0,""),
                                            (s.SEARCH,5,""),(s.DONE,0,"ABC 1"),(0,0,""),
                                            (s.BACK,0,""),(s.BACK,0,"")]
        s.catalog()
        calls = self.native.mod_view.call_args_list
        self.assertEqual(len(calls[1].args[5]),8)
        self.assertEqual(calls[3].args[2:4],(2,2))
        self.assertEqual(calls[5].args[0],s.KEYBOARD)
        self.assertEqual(s.public_json.call_count,3)
        self.assertIn("contains,ABC%201",s.public_json.call_args.args[0])
        self.assertEqual(calls[-1].args[1],"")

    def test_categories_filter_the_remote_index_and_keep_name_search(self):
        from urllib.parse import parse_qs, urlsplit
        s = self.s
        s.public_json = Mock(return_value={"_aRecords": [], "_aMetadata": {"_nRecordCount": 18}})
        self.assertEqual(s.MOD_TYPES[0], ("All","",0))
        self.assertEqual(len({category for _,_,category in s.MOD_TYPES}), 15)
        for label, root, category in s.MOD_TYPES:
            with self.subTest(label=label):
                self.assertEqual(s._catalog_page(2, "A&B / 1", category), ([],18))
                args = parse_qs(urlsplit(s.public_json.call_args.args[0]).query)
                self.assertEqual(args["_aFilters[Generic_Game]"], ["6498"])
                self.assertEqual(args["_nPage"], ["2"])
                self.assertEqual(args["_aFilters[Generic_Name]"], ["contains,A&B / 1"])
                self.assertEqual(args.get("_aFilters[Generic_Category]"), [str(category)] if category else None)
                if root:
                    self.assertEqual(s._installed_type("test", {"category":root}),root)

    def test_plugin_installers_need_no_parent_lookup_and_keep_consent(self):
        import mod_requirements as req
        import skyline_deps
        s = self.s
        s._previews = Mock()
        index = s.MOD_TYPES.index(("Plugins", "Skyline", 3322))
        actions = iter([(s.FILTER,0,""), (s.X,index,""), (s.X,0,""), (s.BACK,1,""),
                        (s.X,4,""), (s.BACK,1,""), (s.BACK,0,"")])
        self.native.mod_view.side_effect = lambda kind,*_: (0,0,"") if kind == s.WAIT else next(actions)
        with patch.object(s,"_catalog_page",return_value=([],0)) as fetch, \
             patch.object(skyline_deps,"available",return_value={"smashline"}), \
             patch.object(skyline_deps,"ensure") as support, patch.object(mods,"install") as install:
            s.catalog()
        fetch.assert_called_once_with(1,"",0)
        support.assert_not_called()
        install.assert_not_called()
        self.assertFalse(any(c.args[0] for c in s._previews.call_args_list))
        grids = [c.args for c in self.native.mod_view.call_args_list if c.args[0]==s.CATALOG]
        self.assertEqual(grids[1][6][:3], ["Plugins","Installers","plugin_installers"])
        self.assertEqual([c[1] for c in grids[1][5]][:4], [p.name for p in req.OPTIONAL.values()])
        self.assertEqual(grids[1][6][3:11], ["Download"]*6+["Installed","Download"])
        self.assertEqual([g[4] for g in grids],[0,0,0,4])
        confirmations = [c.args for c in self.native.mod_view.call_args_list if c.args[0]==s.CONFIRM]
        self.assertEqual([c[1] for c in confirmations], ["plugin","support"])
        self.assertEqual(confirmations[0][4],1)
        self.assertIn("Stage Config",confirmations[0][6][0])

    def test_plugin_category_pages_into_skyline_and_back_without_skipping_results(self):
        s = self.s
        s._previews = Mock()
        fetches = []
        def fetch(page,term,category):
            fetches.append((page,term,category))
            return [{"_idRow":500+page,"_sName":"Example"}],9
        actions = iter([(s.FILTER,0,""), (s.X,9,""), (s.NEXT,0,""), (s.NEXT,0,""),
                        (s.X,0,""), (s.PREV,0,""), (s.PREV,0,""), (s.BACK,0,"")])
        self.native.mod_view.side_effect = lambda kind,*_: (0,0,"") if kind==s.WAIT else next(actions)
        with patch.object(s,"_catalog_page",side_effect=fetch),patch.object(s,"mod_files") as details:
            s.catalog()
        self.assertEqual(fetches,[(1,"",0),(1,"",3322),(2,"",3322)])
        self.assertEqual(details.call_args.args[0]["_idRow"],502)
        grids = [c.args for c in self.native.mod_view.call_args_list if c.args[0]==s.CATALOG]
        self.assertEqual([c[2] for c in grids],[1,1,2,3,3,2,1])
        self.assertEqual(grids[1][5],grids[-1][5])
        self.assertTrue(all(row for c in s._previews.call_args_list for row,_ in c.args[0]))

    def test_plugin_filter_search_and_live_install_status(self):
        import mod_requirements as req
        s = self.s
        self.assertEqual(s._plugin_targets("stage_config"),["stage_config"])
        self.assertEqual(s._plugin_targets("ImGui Smash"),["imgui_smash"])
        self.assertEqual(s._plugin_targets("not a listed plugin"),[])
        p = req.OPTIONAL["stage_config"]
        def status():
            cards,rows,ready = s._plugin_cards(["stage_config"],self.book)
            self.assertEqual(len(cards),1)
            self.assertEqual(len(rows),5)
            return rows[3]
        self.assertEqual(status(),"Download")
        self.book["installed"][p.key] = {"skyline":"gb_"+p.digest,"standalone":True}
        self.assertEqual(status(),"Installed")
        self.book["enabled"] = [p.key]
        self.assertEqual(status(),"Enabled")
        self.book.update(enabled=[],pending_delete=[p.key])
        self.assertEqual(status(),"Restart to remove")

    def test_installed_plugins_also_find_modules_bundled_with_gameplay(self):
        s = self.s
        s._previews = Mock()
        installed = self.book["installed"]
        installed["one"].update(title="Fighter",category="Gameplay",skyline="plugin")
        installed["two"] = dict(installed["one"],title="Other",category="Skyline",skyline="")
        installed["three"] = dict(installed["one"],title="Skin",category="Skins",skyline="")
        mods.save(self.book)
        self.native.mod_view.side_effect = [(s.FILTER,0,""),(s.X,9,""),(s.FILTER,0,""),(s.X,2,""),(s.BACK,0,"")]
        with patch.object(s,"public_json",side_effect=AssertionError("unexpected network lookup")):
            s.catalog(True)
        grids = [c.args for c in self.native.mod_view.call_args_list if c.args[0]==s.LIBRARY]
        self.assertEqual([c[1] for c in grids[1][5]],["[Skyline] Fighter","Other"])
        self.assertEqual([c[1] for c in grids[2][5]],["[Skyline] Fighter"])

    def test_type_picker_preserves_search_and_uses_separate_page_caches(self):
        s = self.s
        s._previews = Mock()
        calls = []
        def fetch(page, term, category):
            calls.append((page,term,category))
            item = {"_idRow":100+category,"_sName":str(category),"_bIsObsolete":True}
            return [item],9
        actions = iter([(s.SEARCH,0,""),(s.DONE,0,"ICE"),(s.NEXT,0,""),(s.FILTER,0,""),
                        (s.X,3,""),(s.X,0,""),(s.FILTER,0,""),(s.BACK,1,""),(s.INSTALLED,0,""),
                        (s.FILTER,0,""),(s.X,4,""),(s.INSTALLED,0,""),(s.FILTER,0,""),(s.X,0,""),
                        (s.BACK,0,""),(s.BACK,0,"")])
        def press(kind,*args):
            return (0,0,"") if kind==s.WAIT else next(actions)
        self.native.mod_view.side_effect = press
        with patch.object(s,"_catalog_page",side_effect=fetch),patch.object(s,"mod_files") as details:
            s.catalog()
        self.assertEqual(calls,[(1,"",0),(1,"ICE",0),(2,"ICE",0),(1,"ICE",6089)])
        self.assertEqual(details.call_args.args[0]["_idRow"],6189)
        grids = [c.args for c in self.native.mod_view.call_args_list if c.args[0]==s.CATALOG]
        self.assertEqual([g[6][0] for g in grids],["All"]*3+["Stages"]*4+["All"]*2)
        self.assertEqual(grids[3][1:5],("ICE",1,2,0))
        self.assertTrue(grids[3][8][0])
        self.assertEqual([c.args[4] for c in self.native.mod_view.call_args_list if c.args[0]==s.TYPES],[0,3,0,3])

    def test_installed_type_filters_before_paging_and_keeps_the_selected_key(self):
        s = self.s
        s._previews = Mock()
        for n in range(9):
            self.book["installed"]["mod%d"%n] = dict(self.book["installed"]["one"],title="Map %d"%n,category="Stages")
        mods.save(self.book)
        self.native.mod_view.side_effect = [(s.FILTER,0,""),(s.X,3,""),(s.NEXT,0,""),(s.X,0,""),
                                            (s.FILTER,0,""),(s.X,4,""),(s.FILTER,0,""),(s.X,0,""),(s.BACK,0,"")]
        with patch.object(s,"public_json",side_effect=AssertionError("unexpected network lookup")), \
             patch.object(s,"toggle") as manage:
            s.catalog(True)
        self.assertEqual(manage.call_args.args[0],"mod8")
        grids=[c.args for c in self.native.mod_view.call_args_list if c.args[0]==s.LIBRARY]
        self.assertEqual(grids[1][6],["Stages","9 mods"])
        self.assertEqual(grids[2][2:4],(2,2))
        self.assertEqual(grids[-2][5],[])
        self.assertEqual(grids[-1][6],["All","10 mods"])
        self.assertEqual(mods.state(),self.book)

    def test_ftp_types_use_folder_structure_and_unknowns_stay_in_other(self):
        key = "0-1-" + "a"*32
        for i,(directory, expected) in enumerate([("stage","Stages"),("fighter","Skins"),("effect","Effects"),
                                                   ("stream;/sound/bgm","Music Packs"),("ui","UI"),("misc","Other/Misc")]):
            sub="%03d"%i
            (self.root/"files"/key/sub/directory).mkdir(parents=True)
            entry={"category":"FTP import","folders":[sub]}
            self.assertEqual(self.s._installed_type(key,entry),expected)
        self.assertEqual(self.s._installed_type(key,{"folders":["001"],"skyline":"plugin"}),"Gameplay")
        self.assertEqual(self.s._installed_type(key,{"folders":["005"],"skyline":"plugin"}),"Skyline")

    def archive(self, paths):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in paths:
                archive.writestr(name, paths[name] if isinstance(paths, dict) else b"test resource")
        payload = buffer.getvalue()
        digest = hashlib.md5(payload, usedforsecurity=False).digest()
        def receive(url, path, limit):
            self.assertEqual(limit, len(payload))
            Path(path).write_bytes(payload)
            return 200, "", len(payload), digest
        self.native.download.side_effect = receive
        return {"_idRow": 3, "_sFile": "skin.zip", "_sDownloadUrl": "https://gamebanana.com/test",
                "_sMd5Checksum": digest.hex(), "_nFilesize": len(payload), "_sAvResult": "clean"}

    def test_support_retry_keeps_verified_archive(self):
        import mod_compat, skyline_deps
        file = self.archive({"pack/plugin.nro": sample_plugin()})
        post = {"_idRow": 2, "_sName": "Plugin example"}
        failure = ValueError("Could not download support file test.")
        failure.__cause__ = OSError("send failed")
        s = self.s
        replies = iter([(s.X, 0, ""), (s.X, 0, "")])
        self.native.mod_view.side_effect = lambda kind, *_: next(replies) if kind == s.CONFIRM else (0, 0, "")
        with patch.object(mod_compat, "plugin_build", return_value=True), \
                patch.object(skyline_deps, "ensure", side_effect=[failure, None]) as deps, \
                patch.object(mods, "unpack", wraps=mods.unpack) as unpack:
            key = s._install_file(post, file, (2, "Plugin example"))
        self.native.download.assert_called_once()
        unpack.assert_called_once()
        self.assertEqual(deps.call_count, 2)
        self.assertTrue(mods.state()["installed"][key]["skyline"])
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_support_retry_cancel_cleans_up_and_checksum_failures_are_final(self):
        import mod_compat, skyline_deps
        file = self.archive({"pack/plugin.nro": sample_plugin()})
        post = {"_idRow": 2, "_sName": "Plugin example"}
        retry = Mock(return_value=False)
        failure = ValueError("Could not download support file test.")
        failure.__cause__ = OSError("send failed")
        with patch.object(mod_compat, "plugin_build", return_value=True), \
                patch.object(skyline_deps, "ensure", side_effect=[failure, ValueError("bad checksum")]):
            for error in (InterruptedError, ValueError):
                with self.assertRaises(error):
                    mods.install(post, file, confirm_plugins=lambda *_: "full", retry_support=retry)
                self.assert_no_new_install()
        retry.assert_called_once()

    def test_ftp_batch_uses_installed_without_downloading_or_enabling(self):
        import mod_library
        s = self.s
        mods.save(dict(self.book, installed={}))
        source = Path(mods.ftp_folder())
        self.assertEqual(source, self.root.parent / "ultimate/mods")
        asset = "fighter/sample/model/body/c01/test.nutexb"
        folder = source / "First Mod" / asset
        folder.parent.mkdir(parents=True)
        folder.write_bytes(b"first")
        with zipfile.ZipFile(source / "Second.zip", "w") as z:
            z.writestr("pack/" + asset, b"second")
        (source / ".DS_Store").touch()
        with patch.object(s, "_pick_row", return_value=0), patch.object(s, "notice") as note:
            s._import_ftp()
            self.assertIn("2 installed", note.call_args.args[-1])
            s._import_ftp()
            self.assertEqual(note.call_args.args[0], "No new FTP mods")
        self.native.download.assert_not_called()
        book = mods.state()
        self.assertEqual(book["enabled"], [])
        self.assertEqual(len(book["installed"]), 2)
        for name, value in (("First Mod", b"first"), ("Second.zip", b"second")):
            key = mods.ftp_key(name)
            self.assertEqual((self.root / "files" / key / "000" / asset).read_bytes(), value)
            self.assertEqual(book["installed"][key]["category"], "FTP import")
            self.assertEqual(mod_library.source(key), (None, None, None))
        self.assertEqual(mod_library.updates(book, self.fail), ([], []))
        self.assertTrue(mods.delete_mod(mods.ftp_key("First Mod")))
        self.assertEqual(folder.read_bytes(), b"first")
        self.assertFalse((self.root / "files" / mods.ftp_key("First Mod")).exists())
        self.assertEqual(len(mods.state()["installed"]), 1)

    def test_loose_ftp_plugin_uses_full_approval_and_preserves_original(self):
        import mod_requirements as req, skyline_deps
        raw = sample_plugin()
        src = Path(mods.ftp_folder()) / "My plugin.NRO"
        src.write_bytes(raw)
        self.assertIn(src.name, mods.ftp_sources())
        title = {"_sName": "My plugin"}
        file = {"_sFile": src.name}
        with patch("mod_compat.plugin_build", return_value=True), patch.object(skyline_deps, "ensure") as deps:
            ask = Mock(return_value=None)
            self.assertIsNone(mods.install(title, file, ftp_name=src.name, confirm_plugins=ask))
            ask.assert_called_once_with(1, [])
            deps.assert_not_called()
            self.assertEqual(mods.state(), self.book)
            key = mods.install(title, file, ftp_name=src.name, confirm_plugins=lambda *_: "full")
            deps.assert_called_once()
        self.assertEqual(mods.state()["enabled"], [])
        self.assertEqual(mods.state()["installed"][key]["plugin_files"],
                         [["gb_" + hashlib.sha256(raw).hexdigest(), "000", src.name]])
        with patch.object(req.OPTIONAL["param_hook"], "digest", hashlib.sha256(raw).hexdigest()):
            self.assertEqual(req.action("param_hook", mods.state(), set()), "Installed")
            with patch.object(self.s, "toggle") as toggle:
                self.s._plugin_choice((1, "Mod"), mods.state(), "param_hook")
                self.assertEqual(toggle.call_args.args[0], key)
            self.assertEqual(req.action("param_hook", self.start_plugins(key), set()), "Enabled")
        self.native.download.assert_not_called()
        self.assertEqual(src.read_bytes(), raw)

    def test_loose_plugin_rejects_bad_input_and_duplicate_support(self):
        import mod_compat, skyline_build, skyline_deps
        src = Path(mods.ftp_folder())
        raw = sample_plugin()
        with patch.object(mod_compat, "plugin_build", return_value=True), \
                patch.object(skyline_deps, "ensure") as deps, \
                patch.dict(skyline_build.RELEASES, {"support": ("libsupport.nro", hashlib.sha256(raw).hexdigest())}):
            for name, payload in (("empty.nro", b""), ("bad.nro", bytes(200)), ("partial.nro", raw[:260]),
                                  ("LIBNRO_HOOK.NRO", sample_plugin(2)), ("renamed.nro", raw)):
                (src/name).write_bytes(payload)
                with self.subTest(name=name), self.assertRaises(ValueError):
                    mods.install({}, {}, ftp_name=name, confirm_plugins=lambda *_: "full")
            with patch.object(mod_compat, "MAX_GUEST_IMAGE", 128), self.assertRaisesRegex(ValueError, "oversized"):
                mods.install({}, {}, ftp_name="renamed.nro", confirm_plugins=lambda *_: "full")
            for name in ("folder/nested.nro", r"folder\nested.nro", ".hidden.nro"):
                with self.assertRaises(ValueError):
                    mods.unpack(src/"renamed.nro", self.root/"out", standalone=name)
            if sys.platform.startswith("linux"):
                (src/"link.nro").symlink_to(src/"renamed.nro")
                self.assertNotIn("link.nro", mods.ftp_sources())
                with self.assertRaises(ValueError):
                    mods.install({}, {}, ftp_name="link.nro", confirm_plugins=lambda *_: "full")
            deps.assert_not_called()
        self.assertEqual(mods.state(), self.book)
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_loose_gamebanana_plugin_requires_clean_verified_file(self):
        import mod_library, skyline_deps
        raw = sample_plugin()
        digest = hashlib.md5(raw, usedforsecurity=False).digest()
        file = {"_idRow": 15, "_sFile": "fighter.nro", "_sDownloadUrl": "https://gamebanana.com/test",
                "_nFilesize": len(raw), "_sMd5Checksum": digest.hex(), "_sAvResult": "clean"}
        item = {"_idRow": 14, "_sName": "Test plugin", "_aFiles": [
            file, dict(file, _bIsArchived=True), dict(file, _sFile="fighter.dll")]}
        [chosen] = mod_library.archives(item)
        self.assertEqual(chosen["_sFile"], "fighter.nro")
        def receive(url, path, limit):
            Path(path).write_bytes(raw)
            return 200, "", len(raw), digest
        self.native.download.side_effect = receive
        with patch("mod_compat.plugin_build", return_value=True), patch.object(skyline_deps, "ensure") as deps:
            with self.assertRaisesRegex(ValueError, "flagged"):
                mods.install(item, dict(chosen, _sAvResult="flagged"), confirm_plugins=lambda *_: "full")
            self.native.download.assert_not_called()
            with self.assertRaisesRegex(ValueError, "checksum"):
                mods.install(item, dict(chosen, _sMd5Checksum="0"*32), confirm_plugins=lambda *_: "full")
            deps.assert_not_called()
            key = mods.install(item, chosen, confirm_plugins=lambda *_: "full")
            deps.assert_called_once()
        self.assertEqual(key, "14-15-" + digest.hex())
        self.assertTrue(mods.state()["installed"][key]["standalone"])
        self.start_plugins(key)

    def test_stage_config_only_pack_preserves_folder_for_plugin(self):
        key = mods.install({"_idRow": 32, "_sName": "Stage settings"},
                           self.archive({"Stage/config_stage.toml": b"test = true"}))
        entry = mods.state()["installed"][key]
        self.assertEqual((self.root/"files"/key/"000"/"config_stage.toml").read_bytes(), b"test = true")
        self.assertEqual(self.s._installed_type(key, entry), "Stages")
        self.assertNotIn("skyline", entry)

    def test_stage_config_sibling_settings_visible_without_moving_resource_root(self):
        key = mods.install({"_idRow": 32, "_sName": "Settings and stage"}, self.archive({
            "B/Settings/config_stage.toml": b"test = true",
            "A/stage/battlefield/data.bin": b"data"}))
        entry = mods.state()["installed"][key]
        self.assertEqual(entry["leaves"], {"000": "A", "001": "Settings"})
        self.assertEqual((self.root/"files"/key/"001"/"config_stage.toml").read_bytes(), b"test = true")
        self.assertEqual((self.root/"files"/key/"000"/"stage"/"battlefield"/"data.bin").read_bytes(), b"data")

    def test_stage_alts_different_builds_warn_even_with_distinct_plugin_ids(self):
        import mod_feedback
        key = self.install_guest({"A/libstage_alts.nro": sample_plugin(1),
                                  "B/libstage_alts.nro": sample_plugin(2)})
        book = mods.state()
        book["enabled"] = [key]
        entry = book["installed"][key]
        self.assertFalse(mod_feedback.overlaps(book, {key}, self.root))
        entry["selected_folders"] = ["000", "001"]
        self.assertTrue(any("libstage_alts.nro" in line for line in mod_feedback.overlaps(book, {key}, self.root)))
        self.assertFalse(mod_feedback.overlaps(book, {"other"}, self.root))

    def test_old_patch_guide_refreshes_and_preserves_offline_notes(self):
        import mod_warnings
        key = "626194-1-" + "a"*32
        s = self.s
        guide = {"description": "Old stage notes", "requirements": [[0, "stage_config", None]]}
        entry = dict(self.book["installed"]["one"], guide=guide, warnings=["Original"])
        self.book["installed"][key] = entry
        mods.save(self.book)
        card = s._local_card(key, self.book)
        notes = s._installed_warnings(key, entry)
        self.assertIn("original stages", notes[0])
        self.assertIn("Original", notes)
        page = {"_idRow": 626194, "_aRequirements": [["stage_config", ""]], "_sText": "New stage notes"}
        self.assertIn(notes[0], mod_warnings.profile(page))
        with patch.object(s, "_gamebanana_page", side_effect=[OSError(), page]), \
                patch.object(s, "_about") as view, patch.object(s, "browser"):
            s._guide(card, None, None, key=key)
            self.assertIn("Old stage notes", " ".join(view.call_args.args[1]))
            s._guide(card, None, None, key=key)
            rows = " ".join(view.call_args.args[1])
            self.assertIn("New stage notes", rows)
            self.assertIn("Missing.", rows)

    def test_ftp_paths_and_plugin_confirmation(self):
        source = Path(mods.ftp_folder())
        files = source / "Sample"
        files.mkdir()
        (files / "plugin.nro").write_bytes(sample_plugin())
        ask = Mock(return_value=None)
        with patch("mod_compat.plugin_build", return_value=True):
            self.assertIsNone(mods.install({}, {}, ftp_name="Sample", confirm_plugins=ask))
        ask.assert_called_once()
        for name in ("../Sample", "/somewhere", ".", "a/b", "..\\x"):
            with self.assertRaises(ValueError):
                mods.install({}, {}, ftp_name=name)
        if sys.platform.startswith("linux"):
            (files / "source").symlink_to(self.root)
            with self.assertRaisesRegex(ValueError, "links"):
                mods.install({}, {}, ftp_name="Sample")
        self.assertEqual(mods.state(), self.book)
        self.native.download.assert_not_called()

    def test_delete_gamebanana_card_cancel_and_confirm(self):
        s = self.s
        key = mods.install({"_idRow": 5, "_sName": "Skin"}, self.archive(["fighter/sample/a.nutexb"]))
        card = s._local_card(key, mods.state())
        path = self.root / "files" / key
        with patch.object(s, "browser", side_effect=[(s.X, 1, ""), (s.X, 1, "")]) as view:
            s.toggle(key, card)
            self.assertEqual(view.call_args.kwargs["cursor"], 1)
        self.assertTrue(path.exists())
        self.assertIn(key, mods.state()["installed"])
        with patch.object(s, "browser", side_effect=[(s.X, 1, ""), (s.X, 0, ""), None, None]):
            s.toggle(key, card)
        self.assertFalse(path.exists())
        self.assertNotIn(key, mods.state()["installed"])

    def test_delete_is_atomic_and_never_removes_running_files(self):
        key = mods.install({"_idRow": 6, "_sName": "Skin"}, self.archive(["fighter/sample/a.nutexb"]))
        path = self.root / "files" / key
        book = dict(mods.state(), enabled=[key], folder_order=[key + "/000", "one/000"])
        mods.save(book)
        with patch.object(mods, "apply_enabled", side_effect=ValueError("overlay failed")):
            with self.assertRaisesRegex(ValueError, "overlay failed"):
                mods.delete_mod(key)
        self.assertEqual(mods.state(), book)
        with patch.object(mods, "_at_boot", (key,)):
            self.assertFalse(mods.delete_mod(key))
            self.assertTrue(path.exists())
            self.assertEqual(mods.state()["enabled"], [])
            self.assertEqual(mods.state()["folder_order"], ["one/000"])
            self.assertEqual(mods.state()["pending_delete"], [key])
        self.assertEqual(mods.collect_deletes(mods.state()), [])
        self.assertFalse(path.exists())
        self.assertEqual(mods.state()["installed"], self.book["installed"])
        for key in ("one", "../files", "0-0-" + "a" * 32):
            with self.assertRaises(ValueError):
                mods.delete_mod(key)

    def test_delete_retries_only_managed_copy_without_lstat(self):
        key = mods.install({"_idRow": 7, "_sName": "Skin"}, self.archive(["fighter/sample/a.nutexb"]))
        path = self.root / "files" / key
        with patch.object(os, "unlink", side_effect=PermissionError("file in use")):
            self.assertFalse(mods.delete_mod(key))
        self.assertTrue(path.exists())
        self.assertEqual(mods.state()["pending_delete"], [key])
        with patch.object(os, "lstat", side_effect=PermissionError(errno.EPERM, "no lstat")):
            self.assertEqual(mods.collect_deletes(mods.state()), [])
        self.assertFalse(path.exists())
        self.assertTrue((self.root / "library.json").is_file())

    def test_ftp_import_publishes_nothing_if_library_cannot_be_saved(self):
        folder = Path(mods.ftp_folder()) / "sample" / "fighter" / "test"
        folder.mkdir(parents=True)
        (folder / "a.nutexb").write_bytes(b"local")
        with patch.object(mods, "save", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                mods.install({"_sName": "sample"}, {"_sFile": "sample"}, ftp_name="sample")
        self.assertFalse((self.root / "files" / mods.ftp_key("sample")).exists())
        self.assertEqual(mods.state(), self.book)
        self.assertTrue((folder / "a.nutexb").is_file())

    def test_browser_install_appears_once_in_settings_and_starts_disabled(self):
        post = {"_idRow": 2, "_sName": "Second costume"}
        file = self.archive(["pack/fighter/sample/model/body/c01/test.nutexb", "pack/ui/replace/test.bntx"])
        self.s.public_json = Mock(side_effect=[
            {"_aRecords": [post], "_aMetadata": {"_nRecordCount": 1}},
            {"_aGame": {"_idRow": 6498}, "_aFiles": [file]},
            {"_aRecords": [post], "_aMetadata": {"_nRecordCount": 1}},
        ])
        self.s._previews = Mock()
        selections = iter([(self.s.X, 0, ""), (self.s.X, 0, ""), (self.s.X, 0, ""),
                           (self.s.BACK, 0, ""), (self.s.BACK, 0, "")])
        self.native.mod_view.side_effect = lambda kind, *_: next(selections) if kind!=self.s.WAIT else (0,0,"")
        self.assertTrue(self.s.in_game("browse"))
        self.assertEqual(mods.snapshot(), (-1, [("Sample", False, False), ("Second costume", False, False)]))
        key = mods.install(post, file)
        self.native.download.assert_called_once()
        self.assertEqual(len(mods.state()["installed"]), 2)
        path = self.root / "files" / key / "000/fighter/sample/model/body/c01/test.nutexb"
        self.assertEqual(path.read_bytes(), b"test resource")

    def test_loader_release_links_are_included_not_downloaded(self):
        import mod_requirements as req
        post = {"_idRow":714100, "_sName":"Controls", "_aGame":{"_idRow":6498},
                "_aRequirements":[["skyline","https://github.com/skyline-dev/skyline/releases/tag/beta"],
                                  ["arcropolis","https://github.com/Raytwo/ARCropolis/releases/tag/v4.0.9"]]}
        self.assertEqual([r[2] for r in req.requirements(post,714100)], ["runtime","resources"])
        s = self.s
        s.public_json = Mock(return_value=post)
        choices = iter([(s.X, 1), (s.X, 2), (s.BACK, 2)])
        self.native.mod_view.side_effect = lambda kind, *_: (*next(choices), "") if kind == s.FILES else (s.X,0,"")
        s.mod_files(post, s._card(post))
        screens = [c.args for c in self.native.mod_view.call_args_list if c.args[0] == s.FILES]
        self.assertEqual([r[2] for r in screens[0][6][1:]], ["Built in","Built in"])
        notices = [c.args for c in self.native.mod_view.call_args_list if c.args[0] == s.NOTICE]
        self.assertEqual(len(notices), 2)
        self.assertTrue(all("Already built in SSU" in str(args) for args in notices))
        self.native.download.assert_not_called()
        self.assertEqual(s.public_json.call_count, 1)

    def test_loader_aliases_do_not_classify_external_plugins_as_loaders(self):
        import mod_requirements as req
        for name in ("Acropolis", "Latest ARCropolis", "ARCropolis 3.7.2 or later (due to patch3audio use)",
                     "ARCropolis (v1.1.3 or higher)", "ARCropolis 3.0+", "1. ARCopolis"):
            self.assertEqual(req._requirement([name,""])[2],"resources", name)
        self.assertEqual(req._requirement(["Skyline & Acropolis",""])[2],"loaders")
        for name in ("Ozone (NOT SKYLINE)", "Skyline Weather", "ARCropolis/Quasar", "My Skyline plugin"):
            self.assertIsNone(req._requirement([name,""])[2],name)
        self.assertIsNone(req._target("https://github.com.example.net/skyline-dev/skyline/releases/tag/beta"))
        self.assertEqual(req.requirements({"_aRequirements": None},642813),[(2,"Ultimate CSS 91+ (no Squad Strike)",573626)])

    def test_file_status_uses_selected_variant_and_digest(self):
        key = "2-51-" + "e"*32
        rec = dict(_idRow=51,_sMd5Checksum="e"*32)
        book = {"installed":{key:{}}, "enabled":[]}
        self.assertEqual(self.s._installed_file(2, rec, book),"Installed")
        book["enabled"] = [key]
        self.assertEqual(self.s._installed_file(2, rec, book),"Enabled")
        self.assertEqual(self.s._installed_file(2, dict(rec,_idRow=53), book),"")
        self.assertEqual(self.s._installed_file(2, dict(rec,_sMd5Checksum="d"*32), book),"")
        book["pending_delete"] = [key]
        self.assertEqual(self.s._installed_file(2, rec, book),"")

    def test_requirements_are_explicit_ordered_and_safe(self):
        import mod_requirements as req
        rows = [["Extra", "https://gamebanana.com/mods/12", "On", "blue", "Recommended", "red"],
                ["One", "/mods/11#files", 1, 2], ["Self", "/mods/1"], ["Duplicate", "/mods/11"],
                ["Optional textures", "https://gamebanana.com/mods/15"],
                ["Other", "https://gamebanana.com.evil.test/mods/16"],
                ["Mirror", "https://gamebanana.com@evil.test/mods/18"], ["Malformed"], [], None,
                ["Smashline", "https://github.com/HDR-Development/smashline/releases/"],
                ["CSK", "https://gamebanana.com/mods/499008"],
                ["One Slot", "https://gamebanana.com/mods/549058"],
                ["NRO", "https://github.com/ultimate-research/nro-hook-plugin/releases"]]
        found = req.requirements({"_aRequirements": rows, "_sText": "Inspired by /mods/9"}, 1)
        self.assertEqual([r[2] for r in found], [11, None, None, None, "smashline", "the_csk_collection",
                                                "one_slot_eff", "nro_hook", 12, 15])
        self.assertEqual([r[0] for r in found[-2:]], [1, 2])
        self.assertEqual(req.requirements({"_aRequirements": rows}, 1, found), found)
        self.assertEqual(req.requirements({"_sText": "https://gamebanana.com/mods/20"}, 1), [])

    def test_shadow_support_links_and_variant_requirements(self):
        import mod_requirements as req
        legacy = ["One Slot Effects", "https://gamebanana.com/mods/394173"]
        rows = [legacy, ["One Slot Effects", "/mods/549058"], ["NRO Hook", ""],
                ["Param Config", "https://github.com/CSharpM7/lib_paramconfig/releases/tag/4.3"],
                ["ARCropolis", ""], ["CSK", "/mods/499008"],
                ["Smashline 2", "https://github.com/HDR-Development/smashline/releases/latest"]]
        found = req.requirements({"_aRequirements": rows}, 425829)
        self.assertEqual([r[2] for r in found], ["one_slot_eff","nro_hook","parameters","resources",
                                               "the_csk_collection","smashline"])
        self.assertIn("13.0.5", found[0][1])
        self.assertEqual(req.requirements({"_aRequirements": [legacy]}, 549058), [])
        version = ["NRO Hook", "https://github.com/ultimate-research/nro-hook-plugin/releases/tag/v0.2.0"]
        self.assertEqual(req.requirements({"_aRequirements": [version]}, 1), [(0, "NRO Hook", None)])
        nested = req.requirements({"_aRequirements": [["Extra", "/mods/42"], legacy]}, 1, found, inherited=2)
        self.assertEqual(nested, found + [(2,"Extra",42)])

    def test_optional_plugins_only_install_pinned_releases(self):
        import mod_requirements as req, skyline_build, skyline_deps
        for target, plugin in req.OPTIONAL.items():
            with self.subTest(target=target):
                self.assertNotIn(target, skyline_build.RELEASES)
                self.assertNotIn(target, skyline_deps.DOWNLOADS)
                prefix = "https://github.com/" + plugin.repo
                for url in (prefix, prefix+"/releases", prefix+"/releases/latest/",
                            prefix+"/releases/tag/"+plugin.tag, plugin.url):
                    self.assertEqual(req._requirement([plugin.name, url])[2], target)
                for url in (prefix+"/releases/tag/older", plugin.url+".extra", prefix+"-fork",
                            "https://example.org/"+plugin.filename):
                    self.assertIsNone(req._requirement([plugin.name, url])[2])
                self.assertEqual(req._requirement([plugin.filename, ""])[2], target)
                self.assertTrue(req.switchable(target))
                self.assertEqual(req.action(target, self.book, set()), "Download")
                self.assertRegex(plugin.digest, r"^[0-9a-f]{64}$")

    def test_optional_raw_plugin_confirmation_hash_and_restart_selection(self):
        import mod_requirements as req, skyline_deps
        s = self.s
        target = "param_hook"
        selected = req.OPTIONAL[target]
        raw = sample_plugin()
        def receive(url, path, size):
            self.assertEqual(url, selected.url)
            self.assertEqual(size, len(raw))
            Path(path).write_bytes(raw)
            return 200, "", len(raw), b""
        self.native.download.side_effect = receive
        self.native.mod_view.return_value = (s.X, 0, "")
        digest = hashlib.sha256(raw).hexdigest()
        with patch("mod_compat.plugin_build", return_value=True), patch.object(skyline_deps, "ensure") as deps, \
                patch.object(selected, "size", len(raw)), patch.object(selected, "digest", digest):
            s._plugin_choice((1, "Mod"), self.book, target)
            deps.assert_not_called()
            self.assertEqual(mods.state(), self.book)
            with patch.object(selected, "checksum", digest):
                s._plugin_choice((1, "Mod"), self.book, target)
            deps.assert_called_once()
            self.assertEqual(req.action(target, mods.state(), set()), "Installed")
            book = self.start_plugins(selected.key)
            self.assertEqual(req.action(target, book, set()), "Enabled")
            self.assertEqual(book["installed"][selected.key]["author"], "ultimate-research")
            self.assertEqual(book["installed"][selected.key]["file"], "libparam_hook.nro")

    def test_stage_config_only_maps_author_and_current_release(self):
        import mod_requirements as req
        prefix = "https://github.com/ThatNintendoNerd/stage_config"
        for suffix in ("", "/releases", "/releases/latest/", "/releases/tag/v1.1.1",
                       "/releases/download/v1.1.1/release.zip"):
            self.assertEqual(req._requirement(["[stage_config]", prefix+suffix])[2], "stage_config")
        for url in (prefix+"/releases/tag/v1.1.0", prefix+"-fork", "https://example.org/stage_config",
                    prefix+"/releases/download/v1.1.1/other.zip"):
            self.assertIsNone(req._requirement(["stage_config", url])[2])
        self.assertEqual(req.requirements({"_aRequirements": [["Stage Config", ""], ["libstage_config", prefix]]}, 1),
                         [(0, "Stage Config", "stage_config")])

    def test_stage_config_from_requirement_to_installed_plugin(self):
        import mod_compat, mod_library, mod_requirements as req, skyline_deps, skyline_build
        s = self.s
        data = sample_plugin()
        def package(target, path):
            self.assertEqual(target, "stage_config")
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(skyline_deps.DIR+"libstage_config.nro", data)
        stage = {"_idRow": 21, "_sName": "Stage", "_aGame": {"_idRow": 6498},
                 "_aRequirements": [["stage_config", "https://github.com/ThatNintendoNerd/stage_config/releases"]]}
        s.public_json = Mock(return_value=stage)
        choices = iter([(s.X, 1), (s.X, 1), (s.BACK, 1)])
        self.native.mod_view.side_effect = lambda kind, *_: (*next(choices), "") if kind == s.FILES else (s.X, 0, "")
        with patch.object(mod_compat, "plugin_build", return_value=True), \
                patch.object(req.OPTIONAL["stage_config"], "digest", hashlib.sha256(data).hexdigest()), \
                patch.object(skyline_deps, "optional_plugin", side_effect=package) as fetch, \
                patch.object(skyline_deps, "ensure") as deps, patch.object(s, "toggle") as toggle:
            s.mod_files(stage, s._card(stage))
            views = [c.args for c in self.native.mod_view.call_args_list if c.args[0] == s.FILES]
            self.assertEqual([v[6][1][2] for v in views], ["Download","Enable","Enable"])
            self.assertEqual(views[1][6][1][:2], (req.OPTIONAL["stage_config"].title,"Required / Off"))
            self.assertTrue(all(v[5][0][0] == 21 for v in views))
            fetch.assert_called_once()
            deps.assert_called_once()
            toggle.assert_called_once_with(req.OPTIONAL["stage_config"].key,s._local_card(req.OPTIONAL["stage_config"].key,mods.state()),linked=True)
            self.assertNotIn("stage_config", skyline_build.RELEASES)
            self.assertEqual(mods.state()["enabled"], [])
            self.assertEqual(mod_library.source(req.OPTIONAL["stage_config"].key), (None,None,None))
            book = self.start_plugins(req.OPTIONAL["stage_config"].key)
            self.assertEqual(req.action("stage_config", book, set()), "Enabled")
            entry = book["installed"].pop(req.OPTIONAL["stage_config"].key)
            book["installed"]["other"] = entry
            book["enabled"] = ["other"]
            self.assertEqual(req.provider(book, "stage_config"), "other")
            s._plugin_choice(s._card(stage), book, "stage_config")
            fetch.assert_called_once()
            toggle.assert_called_once()
            book["enabled"] = []
            self.assertIsNone(req.provider(book, "stage_config"))
            book = mods.state()
            book["enabled"] = []
            mods.save(book)
            self.assertTrue(mods.delete_mod(req.OPTIONAL["stage_config"].key))
            self.assertFalse((self.root/"files"/req.OPTIONAL["stage_config"].key).exists())

    def test_stage_config_cancel_wrong_archive_and_wrong_plugin_leave_library_unchanged(self):
        import mod_compat, mod_requirements as req, skyline_deps
        s = self.s
        self.native.mod_view.return_value = (s.BACK,1,"")
        s._plugin_choice((1, "Stage"), self.book, "stage_config")
        self.native.download.assert_not_called()
        self.native.mod_view.return_value = (s.X,0,"")
        def receive(url,path,size):
            Path(path).write_bytes(b"x"*size)
            return 200,"",size,b""
        self.native.download.side_effect = receive
        with patch.object(mod_compat,"plugin_build",return_value=True), patch.object(skyline_deps,"ensure") as deps:
            s._plugin_choice((1, "Stage"), self.book, "stage_config")
            self.assertEqual(self.native.download.call_args.args[0],
                "https://github.com/ThatNintendoNerd/stage_config/releases/download/v1.1.1/release.zip")
            self.assertEqual(mods.state(), self.book)
            def different(target, path):
                with zipfile.ZipFile(path,"w") as archive:
                    archive.writestr(skyline_deps.DIR+"libstage_config.nro",sample_plugin(7))
            with patch.object(skyline_deps,"optional_plugin",side_effect=different):
                s._plugin_choice((1, "Stage"), self.book, "stage_config")
            deps.assert_not_called()
            self.assertEqual(mods.state(), self.book)
            self.assertFalse(list(self.root.glob(".install-*")))
            self.assertFalse((self.root/"files"/req.OPTIONAL["stage_config"].key).exists())

    def test_download_requirement_and_parent_without_leaving_details(self):
        s = self.s
        post = {"_idRow": 2, "_sName": "Original"}
        file = self.archive(["pack/fighter/skin.bin"])
        parent = {**post, "_aGame": {"_idRow": 6498}, "_aFiles": [file],
                  "_aRequirements": [["Helper", "/mods/8"]]}
        child = {**parent, "_idRow": 8, "_sName": "Helper", "_aFiles": [dict(file, _idRow=10), file],
                 "_aRequirements": [["Loop", "/mods/2"], ["More", "/mods/9"]]}
        s.public_json = Mock(side_effect=[parent, child])
        choices = iter([(s.X, 1), (s.X, 1), (s.X, 0), (s.BACK, 0), (s.X, 0), (s.X, 0), (s.BACK, 0), (s.BACK, 0)])
        def pick(kind, *_):
            return (0, 0, "") if kind == s.WAIT else (*next(choices), "")
        self.native.mod_view.side_effect = pick
        s.mod_files(post, s._card(post))
        views = [c.args for c in self.native.mod_view.call_args_list if c.args[1] == "requirements"]
        self.assertEqual([v[4] for v in views], [0, 1, 0])
        self.assertEqual(views[1][6][1:], [("Helper", "Required / Off", "Enable"), ("More", "Required", "Download")])
        self.assertEqual(views[2][6][0][2], "Installed")
        self.assertEqual([v[5][0][0] for v in views], [2, 2, 2])
        self.assertEqual(self.native.download.call_count, 2)
        self.assertEqual(s.public_json.call_count, 2)
        self.assertTrue(any(k.startswith("8-3-") for k in mods.state()["installed"]))
        self.assertEqual(mods.state()["enabled"], [])

    def test_dependency_errors_and_cancellation_keep_page(self):
        s = self.s
        file = self.archive(["pack/fighter/skin.bin"])
        parent = {"_idRow": 1, "_sName": "Stage", "_aGame": {"_idRow": 6498}, "_aFiles": [file],
                  "_aRequirements": [["Part %d" % i, "/mods/%d" % i] for i in range(2, 7)]}
        child = {"_idRow": 6, "_sName": "Required", "_aFiles": [file], "_aGame": {"_idRow": 6498}}
        s.public_json = Mock(side_effect=[parent, dict(child, _aGame={"_idRow": 7}), dict(child, _idRow=9),
                                         OSError("unavailable"), child])
        choices = iter([(s.NEXT, 0), (s.X, 1), (s.X, 1), (s.X, 1), (s.X, 1), (s.BACK, 1)])
        def pick(kind, *_):
            return (*next(choices), "") if kind == s.FILES else (s.BACK, 0, "")
        self.native.mod_view.side_effect = pick
        s.mod_files(parent, s._card(parent))
        views = [c.args for c in self.native.mod_view.call_args_list if c.args[0] == s.FILES]
        self.assertEqual([v[2] for v in views], [1, 2, 2, 2, 2, 2])
        self.assertEqual(views[-1][4], 1)
        self.assertEqual(views[-1][6][1][0], "Part 6")
        self.native.download.assert_not_called()

    def test_support_button_uses_one_pinned_module_only(self):
        import skyline_deps
        s = self.s
        post = {"_idRow": 2, "_sName": "New Fighter", "_aGame": {"_idRow": 6498},
                "_aRequirements": [["Smashline", "https://github.com/HDR-Development/smashline/releases"],
                                    ["External", "https://example.org/fake.zip"]]}
        s.public_json = Mock(return_value=post)
        choices = iter([(s.X, 2), (s.X, 1), (s.BACK, 1)])
        self.native.mod_view.side_effect = lambda kind, *_: (*next(choices), "") if kind == s.FILES else (s.X, 0, "")
        with patch.object(skyline_deps, "ensure") as ensure, \
                patch.object(skyline_deps, "available", side_effect=[set(), set(), {"smashline"}]):
            s.mod_files(post, s._card(post))
            ensure.assert_called_once_with(mods.ROOT, s._progress, only="smashline")
        self.assertEqual(self.native.mod_view.call_args_list[-1].args[6][1][2], "Installed")
        self.native.download.assert_not_called()
        s.public_json.assert_called_once()

    def test_direct_old_one_slot_page_uses_the_current_shared_file(self):
        import skyline_deps
        s = self.s
        post = {"_idRow":394173, "_sName":"One Slot Effects (outdated)", "_aGame":{"_idRow":6498},
                "_aFiles":[{"_sFile":"one_slot_13_0_2.rar"}]}
        s.public_json = Mock(return_value=post)
        choices = iter([(s.X,0),(s.BACK,0)])
        self.native.mod_view.side_effect = lambda kind, *_: (*next(choices),"") if kind == s.FILES else (s.X,0,"")
        with patch.object(skyline_deps,"ensure") as ensure, \
                patch.object(skyline_deps,"available",side_effect=[set(), {"one_slot_eff"}]):
            s.mod_files(post,s._card(post))
            ensure.assert_called_once_with(mods.ROOT,s._progress,only="one_slot_eff")
        screens = [c.args for c in self.native.mod_view.call_args_list if c.args[0] == s.FILES]
        self.assertEqual(screens[0][2:4],(1,1))
        self.assertIn("13.0.5",screens[0][6][0][0])
        self.assertEqual(screens[1][6][0][2],"Installed")
        self.native.download.assert_not_called()

    def test_single_support_download_verifies_installed_file_and_reuses_it(self):
        import skyline_deps
        payload = b"fixture module"
        manifest = {"smashline": ("shared.nro", hashlib.sha256(payload).hexdigest()),
                    "nro_hook": ("other.nro", hashlib.sha256(b"other").hexdigest())}
        with tempfile.TemporaryDirectory() as library, patch.dict(sys.modules, {
                "skyline_build": SimpleNamespace(RELEASES=manifest),
                "startup_build": SimpleNamespace(write_atomic=lambda path, data: Path(path).write_bytes(data))
        }), patch.object(skyline_deps, "_fetch", return_value=payload) as fetch:
            skyline_deps.ensure(library, only="smashline")
            path = Path(library, "skyline/plugins/shared.nro")
            self.assertFalse(path.with_name("other.nro").exists())
            self.assertEqual(skyline_deps.available(library, manifest), {"smashline"})
            skyline_deps.ensure(library, only="smashline")
            self.assertEqual(fetch.call_count, 1)
            path.write_bytes(b"damaged")
            self.assertEqual(skyline_deps.available(library, manifest), set())
            skyline_deps.ensure(library, only="smashline")
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(path.read_bytes(), payload)

    def test_obsolete_page_explains_the_authors_notice_and_skips_automatic_download(self):
        s = self.s
        page = dict(_idRow=1, _sName="Old", _bIsObsolete=True, _sText="Original instructions",
                    _sObsolescenceNotice="<b>Replaced</b> by a new pack",
                    _aFiles=[dict(_idRow=2, _sFile="old.zip", _tsDateAdded=20, _sAvResult="clean")])
        self.assertEqual(s._description(page), "The author marked this mod obsolete. Replaced by a new pack Original instructions")
        with patch.object(s, "_gamebanana_page", return_value=page), patch.object(s, "_install_file") as install:
            with self.assertRaises(ValueError):
                s._fetch_list_item(1,0,"")
            install.assert_not_called()
            s._fetch_list_item(1,2,"")
            install.assert_called_once()

    def test_unpinned_list_uses_newest_but_exact_online_list_never_substitutes(self):
        s = self.s
        old = dict(_idRow=2, _sFile="old.rar", _tsDateAdded=20, _sMd5Checksum="e"*32)
        fresh = dict(_idRow=3, _sFile="fresh.zip", _tsDateAdded=100, _sMd5Checksum="b"*32)
        page = dict(_idRow=1,_sName="Test",_aFiles=[old, dict(old,_idRow=5,_tsDateAdded=200,_bIsArchived=True),fresh])
        with patch.object(s, "_gamebanana_page", return_value=page), patch.object(s, "_install_file") as install:
            s._fetch_list_item(1,0,"")
            self.assertEqual(install.call_args.args[1]["_idRow"], 3)
            s._fetch_list_item(1,2,"e"*32)
            self.assertEqual(install.call_args.args[1]["_idRow"], 2)
            with self.assertRaisesRegex(ValueError, "unavailable"):
                s._fetch_list_item(1,2,"f"*32)
            self.assertEqual(install.call_count, 2)

    def test_warnings_in_profiles_and_files(self):
        import mod_warnings as mw
        page = dict(_aContentRatings={"fl":"Flashing lights"}, _aWarnings=[{"_sText":"Specific notice"}],
                    _sText="<script>Warning: secret</script><h3>Warning!</h3><p>Keep a spare slot.</p>"
                           "<div class='alert'>Use version 2 &amp; above.</div><p>Fixed a crash in v1.</p>")
        common = mw.profile(page)
        self.assertIn("Flashing lights",common)
        self.assertIn("Specific notice",common)
        self.assertTrue(any("Keep a spare slot." in n for n in common))
        self.assertTrue(any("Use version 2 & above." in n for n in common))
        self.assertNotIn("secret",str(common))
        self.assertNotIn("Fixed",str(common))
        self.assertFalse(mw.profile(dict(_sText="Crash Bandicoot. Fixed a crash. No longer freezes.")))
        self.assertEqual(mw.download({"_sDescription":"Not Compatible with Squad Strike"},common)[0],
                         "Not Compatible with Squad Strike")
        self.assertIn("Random", mw.preview(mw.profile({"_sText":"If you use random and get an unslotted character it will freeze."})))
        self.assertTrue(mw.profile({"_sText":"NOT WIFI SAFE"}))
        self.assertTrue(mw.profile({"_bIsObsolete":True,"_sObsolescenceNotice":"Pick another version."}))
        self.assertLessEqual(len(mw.preview(("雪"*100,)).encode()),191)
        self.assertFalse(mw.profile({"_aWarnings":[None, {}, ""]}))
        self.assertEqual(mw.profile({"_sText":"<h3>Known issues</h3><ul><li>First</li><li>Second</li></ul>"
                                              "<h3>Credits</h3><p>Other text</p>"}),
                         ("Known issues — First","Second"))
        self.assertEqual(mw.profile({"_sText":"Warning! Pick one. Leave the others off."}),
                         ("Warning! Pick one. Leave the others off.",))

    def test_critical_details_display_below_downloads_before_any_button_press(self):
        s = self.s
        other = "642813-1-" + "b"*32
        self.book["installed"][other] = dict(title="Base plus 60", folders=["000"], file="other.zip")
        self.book["enabled"] = [other]
        mods.save(self.book)
        post = {"_idRow":573626, "_sName":"Roster", "_aGame":{"_idRow":6498},
                "_aFiles":[dict(self.archive(["pack/ui/test.bntx"]), _sDescription="Not compatible with Squad Strike")],
                "_aRequirements":[["Helper","/mods/111"]]}
        s.public_json = Mock(return_value=post)
        self.native.mod_view.side_effect = [(0,0,""), (s.BACK,0,"")]
        s.mod_files(post, s._card(post))
        view = self.native.mod_view.call_args_list[-1].args
        self.assertEqual(view[0],s.FILES)
        self.assertEqual(view[6][1],("Helper","Required","Download"))
        self.assertEqual(view[8][1],"")
        self.assertIn("!Warning - Not compatible with Squad Strike",view[9][0])
        self.assertEqual(" ".join(view[9][0]).lower().count("squad strike"), 1)
        self.assertIn("!Conflict - Base plus 60", " ".join(view[9][0]))
        self.assertIn("Required - Helper", " ".join(view[9][0]))
        self.assertEqual(mods.state(),self.book)
        self.native.download.assert_not_called()

    def test_download_details_detect_exact_installed_file_conflict_without_enabling(self):
        s = self.s
        file = self.archive(["pack/ui/example.bntx"])
        key = "2-%s-%s" % (file["_idRow"], file["_sMd5Checksum"].lower())
        self.book["installed"][key] = dict(title="New costume",folders=["000"],file=file["_sFile"])
        self.book["enabled"] = ["one"]
        for k in ("one",key):
            folder = self.root/"files"/k/"000"/"ui"
            folder.mkdir(parents=True)
            (folder/"example.bntx").write_bytes(k.encode())
        mods.save(self.book)
        post = {"_idRow":2, "_sName":"New costume", "_aGame":{"_idRow":6498}, "_aFiles":[file]}
        s.public_json = Mock(return_value=post)
        self.native.mod_view.side_effect = [(0,0,""), (s.BACK,0,"")]
        s.mod_files(post,s._card(post))
        lines = self.native.mod_view.call_args_list[-1].args[9][0]
        self.assertIn("!Conflict - New costume takes priority over Sample"," ".join(lines))
        self.assertEqual(mods.state(),self.book)

    def test_warning_scope_and_navigation(self):
        s = self.s
        clean = dict(self.archive(["pack/fighter/test.nutexb"]),_idRow=5)
        affected = dict(clean, _idRow=4, _sDescription="Not Compatible with Squad Strike")
        post = {"_idRow": 2, "_sName": "Layout"}
        s.public_json = Mock(return_value={**post, "_aGame":{"_idRow":6498}, "_aFiles":[affected, clean]})
        sequence = iter([(s.SEARCH,1),(s.X,1),(s.SEARCH,1),(s.BACK,0),(s.BACK,1),(s.BACK,1)])
        self.native.mod_view.side_effect = lambda kind,*_: (0,0,"") if kind==s.WAIT else (*next(sequence),"")
        s.mod_files(post,s._card(post))
        views=[c.args for c in self.native.mod_view.call_args_list if c.args[0]!=s.WAIT]
        self.assertEqual([v[0] for v in views],[s.FILES,s.FILES,s.CONFIRM,s.ABOUT,s.CONFIRM,s.FILES])
        self.assertEqual(views[0][8],["",affected["_sDescription"]])
        self.assertFalse(any(line.startswith("!") for line in views[0][9][0]))
        self.assertIn("!Warning - "+affected["_sDescription"], views[0][9][1])
        self.assertEqual(views[1][4],1)
        self.assertEqual(views[2][8],[affected["_sDescription"]]*2)
        self.assertEqual(views[3][6],[affected["_sDescription"]])
        self.assertEqual(views[4][4],1)
        self.native.download.assert_not_called()

    def test_archive_notices_survive_install_and_older_selection(self):
        s = self.s
        f = dict(self.archive(["pack/fighter/sample/model/body/c01/test.nutexb"]), _sDescription="Warning: no online play")
        post = {"_idRow":2, "_sName":"Skin", "_aGame":{"_idRow":6498}, "_aFiles":[f],
                "_sText":"<b>Warning:</b> use the correct slot."}
        chosen = s._archives(post)[0]
        key = mods.install(post,chosen)
        entry = mods.state()["installed"][key]
        s.public_json = Mock(return_value=post)
        self.assertEqual(tuple(s._installed_warnings(key,entry)),chosen["_ssuWarnings"])
        s.public_json.assert_not_called()
        self.assertEqual(s._installed_warnings(key,{}),chosen["_ssuWarnings"])
        self.assertEqual(s._installed_warnings(key,{}),chosen["_ssuWarnings"])
        self.assertEqual(s.public_json.call_count,1)
        self.assertNotIn(f["_sDescription"],s._installed_warnings("2-3-"+"a"*32,{}))
        self.assertFalse(s._installed_warnings("0-1-"+"a"*32,{}))
        self.assertNotIn("Warning:",str(self.native.log.call_args_list))

    def test_warning_pages_are_bounded_utf8_and_return_without_confirming(self):
        s = self.s
        self.native.mod_view.side_effect=[(s.NEXT,0,""),(s.BACK,0,"")]
        s._about((1,"Test"), ["Warning " + "雪"*300, "Final notice"],warnings=True)
        pages=[call.args for call in self.native.mod_view.call_args_list]
        self.assertEqual([v[2] for v in pages],[1,2])
        self.assertTrue(all(v[1]=="warnings" and len(v[6])<=4 for v in pages))
        self.assertTrue(all(len(row.encode())<192 for v in pages for row in v[6]))
        self.native.download.assert_not_called()

    def test_description_and_return_to_chosen_file(self):
        s = self.s
        post = {"_idRow": 2, "_sName": "Sky"}
        files = [{"_sFile": "test.zip"}, {"_sFile": "alternate.rar"}]
        profile = {"_aGame": {"_idRow": 6498}, "_aFiles": files,
                   "_sText": "<h1>Sky &amp; stars</h1><script>ignore</script><p>" + "Sky ☀ " * 230 + "</p>"}
        s.public_json = Mock(return_value=profile)
        self.native.mod_view.side_effect = [(0, 0, ""), (s.RIGHT, 1, ""),
                                            (s.LEFT, 1, ""), (s.BACK, 1, "")]
        s.mod_files(post, (2, "Sky"))
        views = [c.args for c in self.native.mod_view.call_args_list]
        self.assertEqual([v[0] for v in views], [s.WAIT, s.FILES, s.FILES, s.FILES])
        self.assertTrue(views[1][7].startswith("Sky & stars Sky"))
        self.assertNotIn("ignore", str(views[1][9]))
        self.assertEqual(views[1][6], views[2][6])
        self.assertEqual(views[1][9][0], views[2][9][0])
        self.assertTrue(views[2][9][1][0].startswith("2 / "))
        self.assertEqual(views[1][9], views[3][9])
        self.assertTrue(all(len(row.encode()) < 192 for v in views[1:] for block in v[9] for row in block))
        self.assertEqual(views[-1][4], 1)
        self.assertEqual(s._description({"_sText": None, "_sDescription": "Simple"}), "Simple")
        self.assertEqual(s._description({}), "")
        self.native.download.assert_not_called()

    def test_cancel_discards_partial_file_and_returns_to_files(self):
        s = self.s
        file = self.archive(["fighter/skin.bin"])
        s.public_json = Mock(return_value={"_aGame": {"_idRow": 6498}, "_aFiles": [file]})
        def download(url, path, limit):
            Path(path).write_bytes(b"partial")
            raise InterruptedError("Cancelled")
        def choose(kind, *_):
            return (s.BACK if kind == s.FILES and self.native.download.called else s.X), 0, ""
        self.native.download.side_effect = download
        self.native.mod_view.side_effect = choose
        s.mod_files({"_idRow": 2, "_sName": "Test"}, (2, "Test"))
        self.assertEqual([c.args[0] for c in self.native.mod_view.call_args_list if c.args[0] != s.WAIT],
                         [s.FILES, s.CONFIRM, s.FILES])
        self.assertEqual(mods.state(), self.book)
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_download_timeout_allows_retry_from_file_list(self):
        post = {"_idRow": 2, "_sName": "Retry costume"}
        file = self.archive(["pack/ui/image.bntx"])
        receive = self.native.download.side_effect

        def download(url, path, size):
            if self.native.download.call_count == 1:
                Path(path).write_bytes(b"partial")
                raise TimeoutError("Download timed out at 50%. Select the file to retry.")
            return receive(url, path, size)

        def choose(kind, *_):
            if kind == s.NOTICE and self.native.download.call_count == 1:
                self.assert_no_new_install()
            return s.X, 0, ""

        self.native.download.side_effect = download
        s = self.s
        s.public_json = Mock(return_value={"_aGame": {"_idRow": 6498}, "_aFiles": [file]})
        self.native.mod_view.side_effect = choose
        s.mod_files(post, (2, "Retry costume"))
        views = [call.args for call in self.native.mod_view.call_args_list if call.args[0] != s.WAIT]
        self.assertEqual([v[0] for v in views], [s.FILES, s.CONFIRM, s.NOTICE] * 2)
        self.assertIn("50%", views[2][-1])
        self.assertEqual(self.native.download.call_count, 2)
        self.assertEqual(len(mods.state()["installed"]), 2)
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_wrong_size_or_checksum_blocks_unpack(self):
        post = {"_idRow": 2, "_sName": "Incomplete"}
        file = self.archive(["pack/ui/image.bntx"])
        for bad in ({"_sMd5Checksum": "0" * 32}, {"_nFilesize": file["_nFilesize"] + 1}):
            with self.subTest(bad=bad), patch.object(mods, "unpack") as unpack:
                self.native.download.side_effect = None
                self.native.download.return_value = (200, "", file["_nFilesize"], bytes.fromhex(file["_sMd5Checksum"]))
                with self.assertRaisesRegex(ValueError, "checksum"):
                    mods.install(post, {**file, **bad})
                unpack.assert_not_called()
                self.assert_no_new_install()

    def test_invalid_archive_leaves_no_partial_install_and_keeps_first_mod(self):
        post = {"_idRow": 2, "_sName": "Bad archive"}
        for bad in ("../escape", "pack/plugin.nro", "pack/../../escape", "PACK/UI/IMAGE.BNTX"):
            with self.subTest(bad=bad):
                file = self.archive(["pack/ui/image.bntx", bad])
                with self.assertRaises(ValueError):
                    mods.install(post, file)
                self.assertEqual(mods.state(), self.book)
                self.assertFalse(list(self.root.glob(".install-*")))
                self.assertFalse(list((self.root / "files").iterdir()))


    def costume_zip(self, paths):
        return self.archive(paths)

    def assert_no_new_install(self):
        self.assertEqual(mods.state(), self.book)
        self.assertFalse(list(self.root.glob(".install-*")))
        files = self.root / "files"
        self.assertFalse(files.exists() and any(files.iterdir()))

    def installed_names(self, key):
        base = self.root / "files" / key
        return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())

    def test_upgrade_failure_leaves_old_pack_reusable_and_retry_succeeds(self):
        import mod_compat
        post = {"_idRow": 2, "_sName": "Two folders"}
        file = self.archive(["a/fighter/one/model.bin", "b/fighter/two/model.bin"])
        key = mods.install(post, file)
        book = mods.state()
        book["installed"][key]["costume_only"] = True
        mods.save(book)
        root = self.root / "files" / key
        self.assertEqual(len(book["installed"][key]["folders"]), 2)
        # A previous interrupted attempt can already occupy the first upgrade slot.
        (root / "1000").mkdir()
        (root / "1000/keep").write_bytes(b"keep")
        before = self.installed_names(key)
        def upgrade():
            return mods.install(post, file, confirm_plugins=lambda *_: "full")
        rename = os.rename
        moves = []
        def interrupted(src, dst):
            if Path(dst).parent == root:
                moves.append(dst)
                if len(moves) == 2:
                    raise OSError(errno.ENOSPC, "full")
            rename(src, dst)
        with patch.object(mod_compat, "plugin_build", return_value=True):
            with patch.object(os, "rename", side_effect=interrupted), self.assertRaises(OSError):
                upgrade()
            self.assertEqual(len(moves), 2)
            self.assertEqual(self.installed_names(key), before)
            self.assertEqual(mods.state(), book)
            with patch.object(mods, "save", side_effect=OSError(errno.ENOSPC, "full")), self.assertRaises(OSError):
                upgrade()
            self.assertEqual(self.installed_names(key), before)
            self.assertEqual(mods.state(), book)
            self.assertEqual(upgrade(), key)
        self.assertEqual((root / "1000/keep").read_bytes(), b"keep")
        self.assertEqual(len(mods.state()["installed"][key]["folders"]), 2)
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_costume_only_accepts_existing_slot_and_skips_plugin_code(self):
        post = {"_idRow": 2, "_sName": "Blue Metal Luigi"}
        body = "pack/fighter/luigi/model/body/c01/model.numdlb"
        file = self.costume_zip([
            "pack/plugin.nro",
            body,
            "pack/fighter/luigi/script/body/c01/script.bin",
            "pack/config_param.toml",
            "pack/param/fighter/luigi/c01/param.bin",
            "pack/ui/replace/chara/chara_2/chara_2_mario_00.bntx",
            "pack/ui/replace/chara/chara_2/chara_2_luigi_01.bntx",
        ])
        seen = []

        def confirm(labels):
            seen.append(labels)
            return True

        key = mods.install(post, file, confirm_costume=confirm)
        self.assertEqual(len(seen), 1)
        self.assertIsInstance(seen[0], list)
        self.assertTrue(any("c01" in str(label).lower() for label in seen[0]))
        entry = mods.state()["installed"][key]
        self.assertIs(entry["costume_only"], True)
        self.assertNotIn(key, mods.state()["enabled"])
        kept = self.root / "files" / key / "000/fighter/luigi/model/body/c01/model.numdlb"
        self.assertEqual(kept.read_bytes(), b"test resource")
        names = self.installed_names(key)
        self.assertFalse(any(name.lower().endswith(".nro") for name in names))
        self.assertFalse(any("/script/" in name.lower() for name in names))
        self.assertFalse(any(name.lower().endswith("config_param.toml") or "/param/" in name.lower() for name in names))
        self.assertFalse(any("chara_2_mario_00.bntx" in name.lower() for name in names))
        self.assertIn("000/fighter/luigi/model/body/c01/model.numdlb", names)

    def test_costume_only_decline_returns_none_and_leaves_no_install(self):
        post = {"_idRow": 2, "_sName": "Blue Metal Luigi"}
        file = self.costume_zip([
            "pack/plugin.nro",
            "pack/fighter/luigi/model/body/c01/model.numdlb",
        ])
        seen = []

        def confirm(labels):
            seen.append(labels)
            return False

        self.assertIsNone(mods.install(post, file, confirm_costume=confirm))
        self.assertEqual(len(seen), 1)
        self.assertIsInstance(seen[0], list)
        self.assert_no_new_install()

    def test_mixed_pack_keeps_console_resources_and_never_extracts_host_libraries(self):
        post = {"_idRow": 2, "_sName": "Multi-platform"}
        body = "pack/fighter/example/sample.bin"
        libraries = ["pack/helper.DLL", "pack/test.so", "pack/native.dylib"]
        key = mods.install(post, self.archive([body, *libraries]))
        folder = self.root / "files" / key / "000"
        self.assertEqual(list(mods._net_files(folder)), [("fighter/example/sample.bin", len(b"test resource"))])
        self.assertEqual(mods.state()["installed"][key]["desktop_libraries"], 3)
        with self.assertRaisesRegex(ValueError, "desktop libraries"):
            mods.install(post, self.archive(libraries))
        with self.assertRaisesRegex(ValueError, "Invalid mod archive path"):
            mods.install(post, self.archive([body, "../helper.dll"]))

    def test_prebuilt_nro_is_resource_and_flags_are_mod_data(self):
        post = {"_idRow": 2, "_sName": "Resources"}
        for path in ("prebuilt;/nro/test.nro", "flags/feature.flag"):
            key = mods.install(post, self.archive(["pack/" + path]))
            self.assertTrue((self.root / "files" / key / "000" / path).is_file())
            self.assertNotIn("skyline", mods.state()["installed"][key])

    def test_mixed_pack_preserves_folder_labels_for_desktop_matching(self):
        post = {"_idRow": 2, "_sName": "Pack"}
        key = mods.install(post, self.archive(["One/fighter/sample.bin", "Two/ui/extra.dll"]))
        book = mods.state()
        names = mods.folder_labels(book)
        self.assertEqual({name for (k, sub), name in names.items() if k == key}, {"Pack - One", "Pack - Two"})
        for (k, sub), name in names.items():
            if k == key and name == "Pack - Two":
                self.assertEqual(list(mods._net_files(self.root / "files" / k / sub)), [])

    def test_costume_only_rejects_plugin_only_extra_slot_traversal_exe_and_absent_callback(self):
        post = {"_idRow": 2, "_sName": "Rejected costume"}
        body = "pack/fighter/luigi/model/body/c01/model.numdlb"
        cases = [
            (["pack/plugin.nro"], True),
            (["pack/plugin.nro", "pack/fighter/luigi/model/body/c08/model.numdlb"], True),
            (["pack/plugin.nro", body, "pack/../../escape"], True),
            (["pack/plugin.nro", body, "pack/helper.exe"], True),
            (["pack/plugin.nro", body], False),
        ]
        for paths, with_callback in cases:
            with self.subTest(paths=paths, callback=with_callback):
                file = self.costume_zip(paths)
                kwargs = {"confirm_costume": (lambda labels: True)} if with_callback else {}
                with self.assertRaises(ValueError):
                    mods.install(post, file, **kwargs)
                self.assert_no_new_install()


if __name__ == "__main__":
    unittest.main()
