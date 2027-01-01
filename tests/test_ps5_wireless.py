"""Test Local Wireless room discovery and the PS5 Online prompt with local stubs."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class Wireless(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.exe = temp / "wireless"
        menu = (ROOT / "runtime/gpu_menu.c").read_text()
        start = menu.index("void ps5_online_request(void)\n{")
        (temp / "ps5_request.inc").write_text(menu[start:menu.index("\n}",start)+2]+"\n")
        subprocess.run(["clang", "-std=gnu11", "-DSSU_WIRELESS_TEST", "-ffunction-sections",
                        "-fdata-sections", "-Wl,--gc-sections", "-O1", "-pthread", "-I", str(temp),
                        "-Iruntime/macos/include", "-Iruntime/linux/include", "-Iruntime",
                        "tests/ps5_wireless.c","runtime/linux/win32.c","-o",str(cls.exe)],
                       cwd=ROOT,check=True,timeout=90)

    def check(self, scenario):
        subprocess.run([str(self.exe),str(scenario)],check=True,timeout=5)

    def test_boot_and_stale_press(self): self.check(1)
    def test_sign_in_then_browse(self): self.check(2)
    def test_active_account_and_room_refresh(self): self.check(3)
    def test_cancel_and_reenter(self): self.check(4)
    def test_nifm_before_wireless_cancel(self): self.check(5)
    def test_nifm_before_wireless_success(self): self.check(6)
    def test_offline_and_timeout(self): self.check(7)
    def test_busy_service_keyboard_settings(self): self.check(8)
    def test_old_settings_and_private_codes(self): self.check(9)
