"""Run the PS5 camera regression on the development host."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "Linux C test host required")
class MatchCamera(unittest.TestCase):
    def test_results_camera_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "camera"
            subprocess.run(["cc", "-std=c11", "-O2", "-pthread", "-Wall", "-Wextra", "-Werror",
                            str(Path(__file__).with_suffix(".c")), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=20)
