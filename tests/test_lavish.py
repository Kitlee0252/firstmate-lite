import json
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, clean_env, run

SNAP = ROOT / "skills/lavish-url/scripts/snapshot.py"
DOM = ('<html><head><title>t</title><script>alert(1)</script></head><body>'
       '<h1 onclick="steal()">Hi</h1><iframe src="http://e.example"></iframe></body></html>')


class Lavish(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        (self.t / "d.html").write_text(DOM)

    def tearDown(self):
        self.tmp.cleanup()

    def snap(self, url="https://example.com/p", dom="d.html", out="out"):
        return run(["python3", SNAP, "--url", url, "--dom", self.t / dom, "--size", "390x844",
                    "--mobile", "--out-dir", self.t / out], env=clean_env())

    def test_runs_in_isolated_mode(self):
        p = run(["python3", "-I", SNAP, "--url", "https://example.com/p", "--dom", self.t / "d.html",
                 "--size", "390x844", "--out-dir", self.t / "iso"], env=clean_env())
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_builds_sanitised_snapshot_without_a_listener(self):
        p = self.snap()
        self.assertEqual(p.returncode, 0, p.stderr)
        info = json.loads(p.stdout)
        self.assertFalse(info["listener"])
        html = Path(info["snapshot"]).read_text()
        for bad in ("alert(1)", "steal()", "<iframe"):
            self.assertNotIn(bad, html)
        self.assertIn("Hi", html)
        meta = json.loads(Path(info["metadata"]).read_text())
        self.assertEqual((meta["host"], meta["viewport"]), ("example.com", "mobile"))

    def test_rejects_unsafe_input(self):
        self.assertNotEqual(self.snap(url="https://example.com/p?token=1").returncode, 0)
        self.assertNotEqual(self.snap(url="https://user:pw@example.com/").returncode, 0)
        (self.t / "frag.html").write_text("<p>partial</p>")
        self.assertNotEqual(self.snap(dom="frag.html", out="o2").returncode, 0)
        self.assertEqual(self.snap(out="o3").returncode, 0)
        self.assertNotEqual(self.snap(out="o3").returncode, 0)  # destination must be new


if __name__ == "__main__":
    unittest.main()
