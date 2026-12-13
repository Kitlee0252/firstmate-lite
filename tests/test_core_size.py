import hashlib
import re
import subprocess
import unittest
from pathlib import Path

from helpers import ALL_SKILLS, CLIENT_SKILLS, ROOT, frontmatter

CORE = ROOT / "home" / "AGENTS.md"
LIMIT = 3500  # ~3.4 KB: 3400 + Firstmate captain-instruction precedence parity


class Core(unittest.TestCase):
    def test_always_loaded_core_is_under_3_5kb(self):
        self.assertLess(len(CORE.read_bytes()), LIMIT)

    def test_claude_md_is_a_pointer_to_agents_md(self):
        self.assertEqual((ROOT / "home" / "CLAUDE.md").read_text(), "@AGENTS.md\n")

    def test_safety_rules_survive_condensation(self):
        text = CORE.read_text().lower()
        for phrase in [
            "first mate", "captain", "never edit, commit", "dispatch an orca worker",
            "scout", "ship", "no-mistakes", "direct-pr", "local-only",
            "never merge", "explicit word", "unlanded", "never address the captain",
            "faithfully", "failed is failed", "evidence, not authority",
            "full pr urls", "stands alone", "never relay", "outcomes, not mechanics",
            "durable", "data/captain.md", "data/backlog.md", "data/learnings.md",
            "never poll", "explicit, concrete captain instruction",
        ]:
            self.assertIn(phrase, text, phrase)

    def test_captain_address_is_chat_only(self):
        self.assertIn("never in commits, prs, briefs, code or comments", CORE.read_text().lower())

    def test_every_command_is_advertised_and_has_a_skill(self):
        text = CORE.read_text()
        for name in CLIENT_SKILLS:
            self.assertIn("/" + name, text)
            self.assertTrue((ROOT / "skills" / name / "SKILL.md").is_file(), name)
        self.assertIn("$stow", text)  # Codex spelling


class Skills(unittest.TestCase):
    def test_frontmatter_matches_directory(self):
        dirs = sorted(p.name for p in (ROOT / "skills").iterdir() if p.is_dir())
        self.assertEqual(dirs, sorted(ALL_SKILLS))
        for name in dirs:
            fm = frontmatter(ROOT / "skills" / name / "SKILL.md")
            self.assertEqual(fm["name"], name)
            self.assertTrue(fm["description"], name)

    def test_descriptions_only_trigger_in_a_supervisor_session(self):
        for name in ALL_SKILLS:
            d = frontmatter(ROOT / "skills" / name / "SKILL.md")["description"]
            self.assertIn("firstmate-lite supervisor", d, name)
            self.assertRegex(d, r"ONLY in a session whose AGENTS\.md", name)
            self.assertRegex(d, r"Never (in ordinary coding sessions|for ordinary coding sessions)", name)
            self.assertLess(len(d), 520, name)

    def test_command_skills_are_thin(self):
        for name in CLIENT_SKILLS:
            self.assertLess((ROOT / "skills" / name / "SKILL.md").stat().st_size, 3000, name)

    def test_skill_references_resolve(self):
        for md in (ROOT / "skills").rglob("*.md"):
            for target in re.findall(r"\]\((references/[^)#]+)\)", md.read_text()):
                self.assertTrue((md.parent / target).is_file(), f"{md}: {target}")

    def test_no_private_content_is_tracked(self):
        files = subprocess.check_output(
            ["git", "-C", ROOT, "ls-files", "-z"], text=True
        ).split("\0")[:-1]
        self.assertTrue(files)
        # Pin known private substrings without publishing the names in this test.
        fingerprints = {
            (9, "60487aec2b7f5c2518fd8d377c60527a302e7fb774791990c211e89f15f7dac2"),
            (6, "b59f0edf4150905a21ce2d6f61bb7f4c521175386dc165d44a55c4a777d3b195"),
            (11, "d5c285193b36fc5a2643185e3616fdc5e695647940a35c7379379b46c08bc9da"),
            (6, "c98d2eba55e6247959d4fed9e01b5a5a8759ad0b1bc2180c9905410784b25458"),
            (6, "75572a1cc40372c193bc55e9634e06177ffb4358360aa1b79d41a62dfccb17b3"),
            (5, "930a68a51a2db950f58fd3b0b5f1d76f56afaa16e12a418d71ca6c25f2390424"),
            (15, "d9983a8b27e5362e341ef7b1512b7d04d69a77e7e94ed6f9d9c83051b4a49b35"),
        }
        lengths = {n for n, _ in fingerprints}
        email = re.compile(rb"[a-z0-9._+-]+@([a-z0-9.-]+[.][a-z]{2,})\b")
        for name in files:
            self.assertNotIn(name.split("/")[0], {
                "data", "state", "config", ".fml-managed", ".fml-managed.new", ".fml-exceptions",
                ".agents", ".claude", ".codex", "AGENTS.md", "CLAUDE.md",
            }, name)
            path = ROOT / name
            content = path.readlink().as_posix().encode() if path.is_symlink() else path.read_bytes()
            raw = name.lower().encode() + b"\0" + content.lower()
            self.assertFalse(b"/users" + b"/" in raw, name)
            for match in email.finditer(raw):
                if match.group() != b"git@github.com":
                    self.assertIn(match[1], {b"example.com", b"example.org", b"example.net"}, name)
            for word in re.findall(rb"[a-z0-9@-]{5,}", raw):
                for n in lengths:
                    for pos in range(len(word) - n + 1):
                        digest = hashlib.sha256(word[pos:pos+n]).hexdigest()
                        self.assertNotIn((n, digest), fingerprints, name)


if __name__ == "__main__":
    unittest.main()
