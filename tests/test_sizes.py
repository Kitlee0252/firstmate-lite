import subprocess
import sys
import unittest

from helpers import ROOT


class Sizes(unittest.TestCase):
    def test_size_table_is_current(self):
        p = subprocess.run([sys.executable, "-B", str(ROOT / "tests/measure.py"), "--check"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_core_is_far_smaller_than_firstmate_when_checkout_present(self):
        from pathlib import Path
        fm = Path.home() / "home/projects/firstmate/AGENTS.md"
        if not fm.exists():
            self.skipTest("no Firstmate checkout")
        core = (ROOT / "home/AGENTS.md").stat().st_size
        self.assertLess(core * 10, fm.stat().st_size)


if __name__ == "__main__":
    unittest.main()
