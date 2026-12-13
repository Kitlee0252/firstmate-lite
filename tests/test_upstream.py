import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, clean_env, run

SCRIPT = ROOT / "skills/update-lite/scripts/upstream.py"

AGENTS_V1 = """# Firstmate

intro

## 1. Identity

rule one

## 7. Task lifecycle

delivery text

## 8. Supervision

wake text
"""

MAPPING = """| Upstream | Status | Lite |
| --- | --- | --- |
| `AGENTS.md#0` | kept | header |
| `AGENTS.md#1` | kept | rules |
| `AGENTS.md#7` | kept | intake |
| `AGENTS.md#8` | orca | wakes |
| `.agents/skills/stow` | kept | `skills/stow` |
| `bin/fm-spawn.sh` | orca | worker-start |
| `bin/*` | dropped | none |
"""


def git(cwd, *a):
    return subprocess.check_output(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.com", *a], text=True
    ).strip()


class Upstream(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.fm, self.root = t / "fm", t / "root"
        (self.fm / ".agents/skills/stow").mkdir(parents=True)
        (self.fm / "bin").mkdir()
        (self.fm / "AGENTS.md").write_text(AGENTS_V1)
        (self.fm / ".agents/skills/stow/SKILL.md").write_text("v1")
        (self.fm / "bin/fm-spawn.sh").write_text("v1")
        git(self.fm, "init", "-q")
        git(self.fm, "add", ".")
        git(self.fm, "commit", "-qm", "base")
        base = git(self.fm, "rev-parse", "HEAD")
        (self.root / "docs").mkdir(parents=True)
        (self.root / "docs/MAPPING.md").write_text(MAPPING)
        (self.root / "source.json").write_text(json.dumps(
            {"firstmate": base, "paths": ["AGENTS.md", ".agents/skills", "bin"], "mapping": "docs/MAPPING.md"}))

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, *a):
        return run(["python3", SCRIPT, "--root", self.root, "--firstmate", self.fm, *a], env=clean_env())

    def test_remote_review_uses_public_baseline_without_local_checkout(self):
        git(self.fm, "branch", "-M", "main")
        source = self.root / "source.json"
        config = json.loads(source.read_text())
        config.update(upstreamUrl=self.fm.as_uri(), upstreamMain=config["firstmate"], firstmate="0" * 40)
        source.write_text(json.dumps(config))
        (self.fm / "bin/fm-spawn.sh").write_text("new")
        git(self.fm, "commit", "-qam", "change")
        args = ["python3", SCRIPT, "--root", self.root, "--firstmate", self.root / "absent",
                "--remote", "--strict"]
        result = run(args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[orca] M bin/fm-spawn.sh", result.stdout)
        config["upstreamMain"] = git(self.fm, "rev-parse", "HEAD")
        source.write_text(json.dumps(config))
        self.assertIn("No changes", run(args, check=True).stdout)

    def test_no_changes(self):
        p = self.go()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("No changes", p.stdout)

    def test_changes_are_classified_by_mapping_and_section(self):
        (self.fm / "AGENTS.md").write_text(AGENTS_V1.replace("delivery text", "delivery text v2"))
        (self.fm / ".agents/skills/stow/SKILL.md").write_text("v2")
        (self.fm / "bin/fm-spawn.sh").write_text("v2")
        (self.fm / "bin/fm-new-thing.sh").write_text("new")
        git(self.fm, "add", ".")
        git(self.fm, "commit", "-qm", "change")
        p = self.go()
        self.assertEqual(p.returncode, 0, p.stderr)
        out = p.stdout
        self.assertIn("[kept] M AGENTS.md#7 -> intake", out)
        self.assertNotIn("AGENTS.md#8", out)  # untouched section is not reported
        self.assertNotIn("AGENTS.md#1 ", out)
        self.assertIn("[kept] M .agents/skills/stow/SKILL.md", out)
        self.assertIn("[orca] M bin/fm-spawn.sh", out)
        self.assertIn("[dropped] A bin/fm-new-thing.sh", out)
        self.assertIn("kept 2, orca 1, dropped 1, unmapped 0", out)

    def test_unmapped_is_flagged_and_strict_fails(self):
        (self.root / "docs/MAPPING.md").write_text(MAPPING.replace("| `bin/*` | dropped | none |\n", ""))
        (self.fm / "bin/fm-new-thing.sh").write_text("new")
        git(self.fm, "add", ".")
        git(self.fm, "commit", "-qm", "new")
        self.assertIn("[UNMAPPED] A bin/fm-new-thing.sh", self.go().stdout)
        self.assertEqual(self.go("--strict").returncode, 2)

    def test_never_modifies_the_firstmate_checkout(self):
        (self.fm / "bin/fm-spawn.sh").write_text("v2")
        git(self.fm, "add", ".")
        git(self.fm, "commit", "-qm", "c")
        head, status = git(self.fm, "rev-parse", "HEAD"), git(self.fm, "status", "--short")
        self.go()
        self.assertEqual((git(self.fm, "rev-parse", "HEAD"), git(self.fm, "status", "--short")), (head, status))

    def test_bad_checkout_is_a_clear_error(self):
        p = run(["python3", SCRIPT, "--root", self.root, "--firstmate", self.root], env=clean_env())
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("not a Firstmate checkout", p.stderr)

    def test_real_repo_baseline_runs_against_real_checkout_when_present(self):
        fm = Path.home() / "home/projects/firstmate"
        if not (fm / ".git").exists():
            self.skipTest("no Firstmate checkout")
        p = run(["python3", SCRIPT, "--firstmate", fm, "--ref", json.loads((ROOT / "source.json").read_text())["firstmate"]])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("No changes", p.stdout)


if __name__ == "__main__":
    unittest.main()
