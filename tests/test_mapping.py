import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import ROOT

sys.path.insert(0, str(ROOT / "skills/update-lite/scripts"))
import upstream  # noqa: E402

SRC = json.loads((ROOT / "source.json").read_text())
FM = Path(os.environ.get("FIRSTMATE_DIR", Path.home() / "home/projects/firstmate"))
ROWS = upstream.parse_mapping((ROOT / "docs/MAPPING.md").read_text())


def baseline_files():
    if not (FM / ".git").exists():
        return None
    p = subprocess.run(
        ["git", "-C", str(FM), "ls-tree", "-r", "--name-only", SRC["firstmate"], "--", *SRC["paths"]],
        capture_output=True, text=True,
    )
    return p.stdout.split() if p.returncode == 0 else None


class Mapping(unittest.TestCase):
    def test_new_script_requires_a_port_decision(self):
        self.assertIsNone(upstream.lookup("bin/fm-future-tool.sh", ROWS))

    def test_rows_use_only_the_three_statuses(self):
        self.assertTrue(ROWS)
        self.assertLessEqual({s for _, s, _ in ROWS}, {"kept", "orca", "dropped"})

    def test_every_agents_md_section_has_a_row(self):
        keys = {k for k, _, _ in ROWS}
        want = {f"AGENTS.md#{n}" for n in range(0, 15)} | {"AGENTS.md#precedence", "AGENTS.md#maintaining"}
        self.assertEqual(want - keys, set())

    def test_all_30_firstmate_skills_and_public_stow_are_mapped(self):
        keys = {k for k, _, _ in ROWS}
        names = [k for k in keys if k.startswith(".agents/skills/")]
        self.assertEqual(len(names), 30)
        self.assertIn("skills/stow", keys)
        files = baseline_files()
        if files is not None:
            real = {f.split("/")[2] for f in files if f.startswith(".agents/skills/")}
            self.assertEqual({n.split("/")[2] for n in names}, real)

    def test_every_baseline_file_is_classified(self):
        files = baseline_files()
        if files is None:
            self.skipTest("Firstmate checkout at the baseline is not available")
        un = [f for f in files if f != "AGENTS.md" and not upstream.lookup(f, ROWS)]
        self.assertEqual(un, [])

    def test_kept_rows_point_at_things_that_exist(self):
        for key, status, lite in ROWS:
            if status != "kept":
                continue
            refs = re.findall(r"`((?:skills|home|bin|docs|tests)/[^`]*|data/[^`]*)`", lite)
            for ref in refs:
                if ref.startswith("data/"):
                    continue  # private runtime data
                ref = ref.split(" ")[0].rstrip("/*").rstrip("/")
                if ref.endswith("/*") or "*" in ref:
                    ref = ref.split("*")[0].rstrip("/")
                self.assertTrue((ROOT / ref).exists(), f"{key} -> {ref}")
            if not refs:
                self.assertTrue(
                    "references/" in lite or "AGENTS.md" in lite or "backlog" in lite or "captain.md" in lite,
                    f"{key}: kept row names no lite equivalent",
                )

    def test_lookup_prefers_the_most_specific_row(self):
        self.assertEqual(upstream.lookup("bin/fm-pr-lib.sh", ROWS)[1], "kept")
        self.assertEqual(upstream.lookup("bin/fm-spawn.sh", ROWS)[1], "orca")
        self.assertEqual(upstream.lookup(".agents/skills/stow/SKILL.md", ROWS)[1], "kept")
        self.assertEqual(upstream.lookup("bin/fm-quota-axi-lib.sh", ROWS)[1], "dropped")


if __name__ == "__main__":
    unittest.main()
