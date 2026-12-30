"""Plugin builds and ordinary resource-only installs must stay independent."""
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path[:0] = [str(TOOLS/"ps5"/"launcher"), str(TOOLS/"ps5"), str(TOOLS)]
import mod_compat
import skyline_player as sp
import skyline_build as sb
import standalone
import plugin_eh
from launch_io import diagnostic


class PluginMathTests(TestCase):
    def exercise(self, statements):
        import shutil
        import subprocess
        cc = shutil.which("cc") or shutil.which("clang")
        if not cc:
            self.skipTest("Host C compiler unavailable")
        code = """#include <stdint.h>
        #include <assert.h>
        typedef uint64_t u64;
        typedef union {uint8_t b[16]; uint16_t h[8]; uint32_t s[4]; uint64_t d[2];} V128;
        typedef struct {V128 v[32]; uint32_t fpsr;} Ctx;
        int main(void) { Ctx state = {0}, *c = &state;
        """ + "\n".join(statements) + "\nreturn 0; }"
        with TemporaryDirectory() as tmp:
            exe = str(Path(tmp) / ("lanes.exe" if os.name == "nt" else "lanes"))
            subprocess.run([cc, "-std=c11", "-x", "c", "-", "-o", exe], check=True,
                           input=code, text=True, timeout=30)
            subprocess.run([exe], check=True, timeout=10)

    def test_widening_multiply_reads_the_selected_half_before_writing(self):
        op = object.__new__(sb._PluginLifter)
        parts = []
        mask = (1 << 64) - 1
        for lane in (0, 1):
            for dst in (1, 2):
                code = op.simd(0x0EE2E020 | (lane << 30) | dst)
                for a, b in ((0, mask), (3, 3), (1, mask), (1 << 63, 1 << 63), (mask, mask),
                             (0xF0CE681337CAE770, 0xA5A50101F0F06B26)):
                    product = 0
                    for bit in range(63, -1, -1):
                        product = (product << 1) ^ (a if (b >> bit) & 1 else 0)
                    parts.append(f"""
                        c->v[1].d[{1-lane}] = 5; c->v[2].d[{1-lane}] = 10;
                        c->v[1].d[{lane}] = {a}ULL; c->v[2].d[{lane}] = {b}ULL;
                        c->fpsr = 0xA8000005u;
                        {code}
                        assert(c->v[{dst}].d[0] == {product & mask}ULL);
                        assert(c->v[{dst}].d[1] == {product >> 64}ULL);
                        assert(c->fpsr == 0xA8000005u);
                    """)
        self.exercise(parts)

    def test_unsigned_saturating_subtract_executes_with_aliases_and_sticky_qc(self):
        op = object.__new__(sb._PluginLifter)
        parts = []
        # Exercise both 64-bit and 128-bit vectors, all scalar widths and both aliases.
        for size, field in enumerate("bhsd"):
            for form in (0x2E202C00, 0x6E202C00, 0x7E202C00):
                if size == 3 and form == 0x2E202C00:
                    continue
                lanes = 1 if form == 0x7E202C00 else (16 if form == 0x6E202C00 else 8) >> size
                for dst in (0, 1):
                    emitted = op.simd(form | (size << 22) | (1 << 5) | dst)
                    parts.append(f"""
                        c->fpsr = 0xA0000005u;
                        c->v[1].d[0] = c->v[1].d[1] = UINT64_MAX;
                        c->v[0].d[0] = c->v[0].d[1] = 0;
                        c->v[1].{field}[0] = 2;
                        c->v[0].{field}[0] = 3;
                        {emitted}
                        assert(c->fpsr == 0xA8000005u);
                        assert(c->v[{dst}].{field}[0] == 0);
                        for (int i = 1; i < {lanes}; i++)
                            assert(c->v[{dst}].{field}[i] == UINT{8 << size}_MAX);
                        for (int i = {lanes}; i < {16 >> size}; i++) assert(c->v[{dst}].{field}[i] == 0);
                        c->v[1].{field}[0] = 12;
                        c->v[0].{field}[0] = 3;
                        {emitted}
                        assert(c->v[{dst}].{field}[0] == 9 && c->fpsr == 0xA8000005u);
                    """)
        self.exercise(parts)

    def test_signed_and_reserved_encodings_keep_normal_validation(self):
        op = object.__new__(sb._PluginLifter)
        with self.assertRaises(sb.lift.Unsupported):
            op.simd(0x2EE02C21)
        with self.assertRaises(sb.lift.Unsupported):
            op.simd(0x4EE02C21)
        with self.assertRaises(sb.lift.Unsupported):
            op.simd(0x2EE2E021)


class UnwindTests(TestCase):
    @staticmethod
    def frame(words):
        from types import SimpleNamespace
        module = SimpleNamespace(u32=lambda pc: words[pc // 4], mem_end=0x1000)
        size = len(words) * 4
        return module, size, plugin_eh.describe(module, 0, size)

    def test_helper_using_callers_stack_retains_entry_sp(self):
        # add x29, sp, #512 ; ret. The helper never allocated a frame.
        module, size, frame = self.frame([0x910803FD, 0xD65F03C0])
        self.assertEqual(frame, (4, plugin_eh.SP, 0, {}))
        at, data, header = plugin_eh.tables(module, [(0, size)])
        self.assertEqual((at, header), (0x1000, 20))
        self.assertIn(b"\x41\x0c\x1f\x00", data)

    def test_above_frame_reference_preserves_local_sp_delta(self):
        # sub sp, sp, #32 then compute a pointer into the caller's frame.
        _, _, frame = self.frame([0xD10083FF, 0x910803FD, 0xD65F03C0])
        self.assertEqual(frame, (8, plugin_eh.SP, 32, {}))

    def test_normal_stack_frame_still_uses_fp(self):
        # stp x29, x30, [sp, #-16]! then mov x29, sp.
        _, _, frame = self.frame([0xA9BF7BFD, 0x910003FD, 0xD65F03C0])
        self.assertEqual(frame, (8, plugin_eh.FP, 16, {29: -16, 30: -8}))

    def test_unsigned_leb_rejects_negative_before_shifting(self):
        class Checked(int):
            def __rshift__(self, _):
                raise AssertionError("negative input reached the encoding loop")
        with self.assertRaisesRegex(ValueError, "negative"):
            plugin_eh.uleb(Checked(-512))
        self.assertEqual(plugin_eh.uleb(0), b"\x00")
        self.assertEqual(plugin_eh.uleb(512), b"\x80\x04")
        self.assertEqual(plugin_eh.sleb(-512), b"\x80\x7c")


class SkylineTests(TestCase):
    def test_plugin_build_messages_separate_titles_from_log_ids(self):
        gb, ftp = "123-456-" + "a"*32, "0-1-" + "b"*32
        book = {"installed": {gb: {"title": "Test\nPlugin"}, ftp: {"title": "Private package"}}}
        info = sp._plugin_info(book, {"p": (gb, "000"), "q": (ftp, "001")})
        self.assertEqual(info["p"], ("Test Plugin", "GameBanana 123-456"))
        self.assertEqual(info["q"], ("Private package", "FTP"))
        for label in ("GameBanana 123-456", "FTP", "HDR", "built-in", "local"):
            for stage in ("preparing", "reused", "ready"):
                text = f"Skyline plugin 1/8 {label} {stage}"
                self.assertEqual(diagnostic(text), text)
        for label in ("Private package", "Test Plugin", ftp, "GameBanana 123-456/extra", "FTP\nextra"):
            self.assertIsNone(diagnostic(f"Skyline plugin 1/8 {label} ready"))

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = self.root/"library"
        self.book = dict(enabled=[], installed={}, generation="set-123")

    def test_plugin_reuse_requires_unchanged_input_slot_compiler_and_both_products(self):
        from types import SimpleNamespace
        from cache_compat import SKYLINE_107_PREVIOUS, SKYLINE_107_PACKS, plugin_player_identity
        native = SimpleNamespace(sha256=lambda data: hashlib.sha256(data).digest())
        name, base, raw = "example", sb.NRO_BASE, b"input"
        path, obj = self.root/"example.reloc.bin", self.root/"example.o"
        sha = lambda data: native.sha256(data).hex()
        fingerprint = sha(raw)
        receipt = {"abi": SKYLINE_107_PREVIOUS, "source_sha256": fingerprint, "base": base,
                   "input": sha(f"{name} {base:x} {fingerprint} skyline-v1".encode()),
                   "factory_offsets": {}, "entry_offsets_sha256": sha(b""),
                   "object": sha(b"obj"), "skyline_image": sha(b"relocation")}
        record = self.root/"example.json"
        record.write_text(json.dumps(receipt))
        path.write_bytes(b"relocation")
        obj.write_bytes(b"obj")
        def reuse(data=raw, slot=base, abi=SKYLINE_107_PACKS):
            return sb._plugin_size(str(self.root), name, data, slot, native, abi, str(path))
        self.assertEqual(reuse(),10)
        self.assertIsNone(reuse(b"other"))
        self.assertIsNone(reuse(slot=base+sb.NRO_SLOT))
        self.assertIsNone(reuse(abi="unknown"))
        obj.write_bytes(b"bad")
        self.assertIsNone(reuse())
        obj.write_bytes(b"obj")
        path.write_bytes(b"Relocation")
        self.assertIsNone(reuse())
        path.write_bytes(b"relocation")
        record.write_bytes(b"incomplete")
        self.assertIsNone(reuse())
        before = dict(abi=SKYLINE_107_PREVIOUS, modules=["a","b"], hooks="seed")
        after = dict(before, abi=SKYLINE_107_PACKS)
        self.assertTrue(plugin_player_identity(before,after))
        self.assertFalse(plugin_player_identity(before,dict(after, modules=["b","a"])))
        self.assertFalse(plugin_player_identity(before,dict(after, hooks="changed")))

    def test_profile_order_and_tamper(self):
        for key, name in reversed(list(sp.PACKAGES.items())):
            self.book["enabled"].append(key)
            self.book["installed"][key] = dict(title=name, skyline=name, folders=["000"], plugin_folder="000")
            path = self.lib/"files"/key/"000"/"plugin.nro"
            path.parent.mkdir(parents=True)
            path.write_bytes(name.encode())
            self.enterContext(patch.dict(mod_compat.PLUGINS, {name: hashlib.sha256(path.read_bytes()).hexdigest()}))
        self.assertEqual([n for n, _ in sp.selected(self.book, self.lib)], list(reversed(sp.PLUGINS)))
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Reinstall"):
            sp.selected(self.book, self.lib)

    def test_old_and_new_smashline_use_distinct_receipts_and_exact_digests(self):
        import skyline_deps
        from types import SimpleNamespace
        self.assertIn("/v2.0.1/", skyline_deps.DOWNLOADS["smashline"][0])
        old = b"0"*16 + b"NRO0" + b"old"
        new = b"0"*16 + b"NRO0" + b"new"
        path = self.root/"libsmashline_plugin.nro"
        native = SimpleNamespace(sha256=lambda data: hashlib.sha256(data).digest())
        releases = {"smashline": (path.name, hashlib.sha256(new).hexdigest())}
        with patch.object(sb, "RELEASES", releases), patch.object(sb, "SMASHLINE_200", hashlib.sha256(old).hexdigest()):
            self.assertNotEqual(sb.dependency_hashes(True), sb.dependency_hashes(False))
            self.assertFalse(sb.legacy_smashline(self.root))
            path.write_bytes(old)
            self.assertTrue(sb.legacy_smashline(self.root))
            self.assertEqual(sb.verified_sources(self.root,native)["smashline"],old)
            path.write_bytes(new)
            self.assertFalse(sb.legacy_smashline(self.root))
            self.assertEqual(sb.verified_sources(self.root,native)["smashline"],new)
            with self.assertRaises(ValueError):
                list(sb._verified_modules(self.root,native,legacy=True))
            path.write_bytes(b"0"*16 + b"NRO0" + b"other")
            with self.assertRaises(ValueError):
                sb.verified_sources(self.root,native)

    def test_single_slot_never_creates_an_echo(self):
        self.book["enabled"] = ["skin"]
        self.book["installed"]["skin"] = {"folders": ["000"]}
        self.assertEqual(sp.selected(self.book, self.lib), [])
        self.assertNotIn("ultimate_shadow", sb.registry_source())
        self.assertIn("rt_module_ultimate_shadow", sb.registry_source([*sb.RELEASES, "ultimate_shadow"]))

    def test_no_stale_character_entries(self):
        p = self.root/"player"/"skyline"/"dump"/"skyline"
        p.mkdir(parents=True)
        row = {"plugin":"ultimate_shadow", "kind":"ui_chara_db"}
        (p/"csk.json").write_text(json.dumps([row, dict(row, plugin="unrelated")]))
        with patch.object(standalone, "ROOT", str(self.root)):
            self.assertEqual(sp._entries(["thevisitorluigiiceball"]), [])
            self.assertEqual(sp._entries(["ultimate_shadow"]), [row])

    def test_entries_follow_new_order_and_keep_valid_voice_registrations(self):
        p = self.root/"player"/"skyline"/"dump"/"skyline"
        p.mkdir(parents=True)
        row = {"plugin":"first", "kind":"ui_chara_db"}
        voice = {"plugin":"second", "kind":"narration", "label":"vc_narration_characall_test"}
        (p/"csk.json").write_text(json.dumps([row, voice, dict(voice, plugin="removed"),
             dict(voice, label="vc_narration_characall_../other"), dict(voice, plugin=[])]))
        with patch.object(standalone, "ROOT", str(self.root)):
            import skyline_callbacks as sc
            from types import SimpleNamespace
            self.assertEqual(sc.ordered_registrations(["second", "first"]), [voice, row])
            self.assertEqual(sc.ordered_registrations(["first"]), [row])
            tree = SimpleNamespace(root=self.root/"active")
            with patch.object(sc, "_current", {"names":["second","first"]}):
                self.assertTrue(sc.changed(None, tree.root))
                sc.stage_roster(tree, ["second","first"])
                self.assertEqual(tree.ps5_registrations, [voice, row])
                self.assertFalse(sc.changed(None, tree.root))
                (p/"csk.json").write_text(json.dumps([row]))
                self.assertTrue(sc.changed(None, tree.root))

    def test_reused_roster_id_takes_winning_donor_and_keeps_partial_patches(self):
        import csk, prc
        def donor(uid, kind, default):
            return prc.STRUCT, [(prc.hash40(k), (t, v)) for k, t, v in (
                ("ui_chara_id", prc.HASH, uid), ("fighter_kind", prc.HASH, kind),
                ("name_id", prc.STRING, "stock"), ("c00_index", prc.U8, 0),
                ("color_num", prc.U8, 1), ("stock_default", prc.U8, default))]
        raw = prc.write((prc.STRUCT, [(csk.DB_ROOT, (prc.LIST, [donor(1,10,33), donor(2,20,44)]))]))
        def entry(kind, slot):
            return {"kind":"ui_chara_db", "ui_chara_id":"0x123", "set":{
                "fighter_kind":["hash40", hex(kind)], "name_id":["string","extra"],
                hex(csk.COLOR_START):["byte",slot]}}
        def apply(entries):
            data, _ = csk.apply(raw, entries, "ui_chara_db")
            rows = dict(prc.read(data)[1])[csk.DB_ROOT][1]
            self.assertEqual(len(rows), 3)
            return {k:val for k, (_,val) in rows[-1][1]}
        a, b = entry(10,66), entry(20,120)
        self.assertEqual(apply([a,b]), apply([b]))
        self.assertEqual(apply([b,a]), apply([a]))
        patch_row = dict(b, set={"name_id":["string","new label"]})
        got = apply([a,b,patch_row])
        self.assertEqual(got[prc.hash40("name_id")], "new label")
        self.assertEqual(got[prc.hash40("stock_default")], 44)
        self.assertEqual(got[prc.hash40("c00_index")], 120)
        with patch.object(csk, "NEW_TILES", 2):
            all_rows = [a,b,dict(b, ui_chara_id="0x124")]
            self.assertEqual(csk.limit_new(all_rows), all_rows)

    def test_cached_plugin_links_require_every_image(self):
        names = ["game.so", "p.reloc.bin"]
        digests = {}
        for name in names:
            (self.root/name).write_bytes(name.encode())
            digests[name] = hashlib.sha256(name.encode()).hexdigest()
        (self.root/"plugins-build.json").write_text(json.dumps(dict(identity="A", files=digests)))
        self.assertTrue(sp._complete(self.root,"A",names))
        self.assertFalse(sp._complete(self.root,"B",names))
        (self.root/names[1]).unlink()
        self.assertFalse(sp._complete(self.root,"A",names))
