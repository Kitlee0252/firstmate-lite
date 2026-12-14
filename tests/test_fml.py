import hashlib
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from helpers import FML, ROOT, clean_env, run


class Fml(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.home = t / "home"
        (self.home / "data").mkdir(parents=True)
        (self.home / "AGENTS.md").write_text("x")
        self.stub = t / "stub"
        # Stand-in harness: records cwd, args, its own pid and the pid the lock names.
        self.stub.write_text(
            '#!/bin/sh\nprintf "cwd=%s\\nargs=%s\\npid=%s\\nlock=%s\\n" "$(pwd -P)" "$*" "$$" '
            '"$(cat "$FML_HOME/state/session.lock")"\n'
        )
        self.stub.chmod(0o755)
        self.env = clean_env(FML_HOME=self.home, FML_CLIENT_CMD=self.stub, HOME=t)

    def tearDown(self):
        self.tmp.cleanup()

    def fml(self, *a, env=None):
        return run([FML, *a], env=env or self.env)

    def test_launch_runs_in_home_with_args_and_lock_names_the_live_pid(self):
        p = self.fml("claude", "--", "--model", "x")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = dict(l.split("=", 1) for l in p.stdout.splitlines())
        self.assertEqual(out["cwd"], str(self.home.resolve()))
        self.assertEqual(out["args"], "--model x")
        self.assertEqual(out["lock"].split()[0], out["pid"])  # exec keeps the PID
        self.assertEqual(out["lock"].split()[1], "claude")

    def test_codex_keeps_interactive_hooks_under_the_lock_holder(self):
        for opts in ([], ["--no-daemon"], ["--model", "x", "--no-daemon"]):
            p = self.fml("codex", "--", *opts)
            self.assertEqual(p.returncode, 0, p.stderr)
            args = p.stdout.splitlines()[1].split("=", 1)[1].split()
            self.assertEqual(args.count("--no-daemon"), 1)
        self.assertIn(" --no-daemon --model x", self.fml("codex", "--dry-run", "--", "--model", "x").stdout)

    def test_codex_launch_sets_200k_auto_compaction_without_touching_codex_home(self):
        p = self.fml("codex", "--dry-run", "--", "--model", "x")
        self.assertIn("-c model_auto_compact_token_limit=200000 --no-daemon --model x", p.stdout)
        p = self.fml("codex", "--dry-run", "--", "-c", "model_auto_compact_token_limit=150000")
        self.assertEqual(p.stdout.count("model_auto_compact_token_limit"), 1)  # explicit arg wins
        self.assertIn("model_auto_compact_token_limit=300000", self.fml(
            "codex", "--dry-run", env={**self.env, "FML_COMPACT_TOKENS": "300000"}).stdout)
        p = self.fml("codex")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.splitlines()[1].count("model_auto_compact_token_limit=200000"), 1)
        self.assertFalse((Path(self.env["HOME"]) / ".codex").exists())

    def test_claude_launch_exports_200k_compact_window_unless_already_set(self):
        self.stub.write_text('#!/bin/sh\necho "w=${CLAUDE_CODE_AUTO_COMPACT_WINDOW:-}"\necho "args=$*"\n')
        p = self.fml("claude")
        self.assertEqual(p.stdout.splitlines()[0], "w=200000", p.stderr)
        self.assertNotIn("compact", p.stdout.splitlines()[1])
        p = self.fml("claude", env={**self.env, "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "150000"})
        self.assertEqual(p.stdout.splitlines()[0], "w=150000")
        p = self.fml("codex")
        self.assertEqual(p.stdout.splitlines()[0], "w=")  # not leaked to codex

    def test_codex_context_tracks_only_the_launch_lock(self):
        self.stub.write_text(
            '#!/bin/sh\nexport CODEX_SANDBOX=seatbelt\n'
            'fml context | grep -F -- "--- SESSION:"\n'
            'echo "1 codex 1" > state/session.lock\n'
            'fml context | grep -F -- "--- SESSION:"\n'
        )
        p = self.fml("codex", env={**self.env, "PATH": f"{FML.parent}:{os.environ['PATH']}"})
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = p.stdout.splitlines()
        self.assertIn("SESSION: holds the supervisor lock", lines[0])
        self.assertIn("SESSION: READ-ONLY", lines[1])

    def test_every_supported_harness_resolves_and_defaults_to_claude(self):
        env = clean_env(FML_HOME=self.home)  # no FML_CLIENT_CMD override
        for h in ["claude", "codex", "agy", "gemini"]:
            p = self.fml(h, "--dry-run", env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn(f"exec {h}", p.stdout)
        self.assertIn("exec claude", self.fml("--dry-run", env=env).stdout)
        self.assertNotEqual(self.fml("bogus", env=env).returncode, 0)

    def test_missing_harness_binary_is_reported(self):
        env = clean_env(FML_HOME=self.home, FML_CLIENT_CMD="definitely-not-installed-xyz")
        p = self.fml("codex", env=env)
        self.assertEqual(p.returncode, 127)
        self.assertFalse((self.home / "state" / "session.lock").exists())

    def test_launcher_without_python3_fails_closed_with_a_reason(self):
        bindir = Path(self.tmp.name) / "nopython"
        bindir.mkdir()
        for d in ("/bin", "/usr/bin"):
            for tool in Path(d).iterdir():
                if not tool.name.startswith("python") and not os.path.lexists(bindir / tool.name):
                    (bindir / tool.name).symlink_to(tool)
        p = self.fml("claude", env=self.env | {"PATH": str(bindir)})
        self.assertEqual(p.returncode, 127)
        self.assertIn("python3 is required", p.stderr)
        self.assertNotIn("cwd=", p.stdout)
        self.assertFalse((self.home / "state" / "session.lock").exists())

    def test_second_live_session_is_refused_then_force_takes_over(self):
        sleeper = subprocess.Popen(["sleep", "30"])
        try:
            (self.home / "state").mkdir()
            (self.home / "state" / "session.lock").write_text(f"{sleeper.pid} claude 1\n")
            p = self.fml("claude")
            self.assertEqual(p.returncode, 75)
            self.assertIn("already active", p.stderr)
            self.assertIn("use --force", p.stderr)
            self.assertIn("locked", self.fml("lock", "status").stdout)
            self.assertEqual(self.fml("claude", "--force").returncode, 0)
        finally:
            sleeper.kill()
            sleeper.wait()

    def test_stale_lock_is_replaced(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        (self.home / "state").mkdir()
        (self.home / "state" / "session.lock").write_text(f"{dead.pid} codex 1\n")
        st = self.fml("lock", "status").stdout
        self.assertIn("unlocked", st)  # a dead PID is a released lock, not "stale"
        self.assertNotIn("stale", st)
        self.assertEqual(self.fml("claude").returncode, 0)

    def test_lock_release_and_missing_agents_md(self):
        (self.home / "state").mkdir()
        (self.home / "state" / "session.lock").write_text("1 claude 1\n")
        self.assertIn("released", self.fml("lock", "release").stdout)
        self.assertIn("unlocked", self.fml("lock", "status").stdout)
        (self.home / "AGENTS.md").unlink()
        p = self.fml("claude")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("install.sh", p.stderr)

    def test_context_absent_files(self):
        out = self.fml("context").stdout
        self.assertIn("data/captain.md ABSENT", out)
        self.assertIn("data/backlog.md ABSENT", out)
        self.assertTrue(out.startswith("=== FML CONTEXT"))

    def test_context_prints_prefs_open_work_and_modes_but_not_done(self):
        d = self.home / "data"
        (d / "captain.md").write_text("- Language: Simplified Chinese\n")
        (d / "backlog.md").write_text(
            "# Backlog\n\n## Held for captain\n- [d1] choose A or B\n\n"
            "## Open work\n- [w1] fix export\n\n## Done (keep the last ~10)\n- [x9] old thing\n"
        )
        (d / "learnings.md").write_text("- a fact\n")
        (self.home / "state").mkdir()
        (self.home / "state" / "quiet").write_text("quiet since today\n")
        (self.home / "state" / "afk.md").write_text("afk: keep scout going\n")
        out = self.fml("context", "--hook").stdout
        for want in ["Simplified Chinese", "held_due=1", "held_due: d1", "open=1", "open: w1",
                     "recovery_required=yes", "MODE quiet", "quiet since today",
                     "MODE afk", "read full state/afk.md"]:
            self.assertIn(want, out)
        # Tier1 learnings, full backlog body, and Done items are not injected into Tier0
        for omit in ["old thing", "choose A or B", "fix export", "a fact"]:
            self.assertNotIn(omit, out)

    def test_context_marks_a_session_without_the_lock_read_only(self):
        out = self.fml("context", "--hook").stdout
        self.assertIn("SESSION: READ-ONLY", out)
        self.assertIn("no verified supervisor", out)
        sleeper = subprocess.Popen(["sleep", "30"])
        try:
            (self.home / "state").mkdir()
            (self.home / "state" / "session.lock").write_text(f"{sleeper.pid} claude 1\n")
            out = self.fml("context", "--hook").stdout
            self.assertIn("SESSION: READ-ONLY", out)
            self.assertIn(f"another supervisor (pid {sleeper.pid})", out)
        finally:
            sleeper.kill()
            sleeper.wait()

    def test_context_from_the_lock_holders_process_tree_is_not_read_only(self):
        self.stub.write_text(f'#!/bin/sh\nsh -c "{FML} context --hook"\n')  # hook/Bash-tool style child
        p = self.fml("claude")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("SESSION: holds the supervisor lock", p.stdout)
        self.assertNotIn("READ-ONLY", p.stdout)

    def test_home_default_and_override(self):
        _, link = self.fake_repo()
        p = run([link, "home"], env=clean_env(HOME="/h"))
        self.assertEqual(p.stdout.strip(), "/h/home/projects/firstmate-lite")
        self.assertEqual(self.fml("home").stdout.strip(), str(self.home))

    def fake_repo(self, text="contract v1\n"):
        repo = Path(self.tmp.name) / "repo"
        (repo / "bin").mkdir(parents=True)
        (repo / "home").mkdir()
        shutil.copy(FML, repo / "bin/fml")
        for mod in ("fml-guard.py", "fml_rules.py", "fml_memory.py", "fml_state.py", "fml_dispatch.py"):
            shutil.copy(ROOT / "bin" / mod, repo / "bin" / mod)
        (repo / "home/AGENTS.md").write_text(text)
        link = Path(self.tmp.name) / "linkbin/fml"  # launched via a symlink, like ~/.local/bin/fml
        link.parent.mkdir(exist_ok=True)
        if not link.exists():
            os.symlink(repo / "bin/fml", link)
        return repo, link

    def test_launch_refreshes_an_unmodified_contract_copy(self):
        repo, link = self.fake_repo()
        h = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
        (self.home / "AGENTS.md").write_text("contract v0\n")
        v0 = hashlib.sha256(b"contract v0\n").hexdigest()
        (self.home / ".fml-managed").write_text(f"AGENTS.md {v0}\n")
        p = run([link], env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("refreshed", p.stderr)
        self.assertEqual((self.home / "AGENTS.md").read_text(), "contract v1\n")
        self.assertIn(h(self.home / "AGENTS.md"), (self.home / ".fml-managed").read_text())
        (repo / "home/AGENTS.md").write_text("contract v2\n")  # repo moves on; next launch follows
        p = run([link, "--force"], env=self.env)
        self.assertEqual((self.home / "AGENTS.md").read_text(), "contract v2\n")

    def test_launch_warns_and_keeps_a_hand_edited_contract(self):
        _, link = self.fake_repo()
        (self.home / "AGENTS.md").write_text("hand edited\n")
        (self.home / ".fml-managed").write_text("AGENTS.md " + "0" * 64 + "\n")
        p = run([link], env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("edited by hand", p.stderr)
        self.assertEqual((self.home / "AGENTS.md").read_text(), "hand edited\n")

    def test_dry_run_does_not_touch_the_contract(self):
        _, link = self.fake_repo()
        (self.home / "AGENTS.md").write_text("old\n")
        self.assertEqual(run([link, "--dry-run"], env=self.env).returncode, 0)
        self.assertEqual((self.home / "AGENTS.md").read_text(), "old\n")

    def test_launcher_is_small(self):
        self.assertLess(len(FML.read_text().splitlines()), 225)  # the guard logic lives in bin/fml-guard.py


class ReadAccess(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.home = t / "home"
        (self.home / "data").mkdir(parents=True)
        (self.home / "AGENTS.md").write_text("x")
        self.proj = t / "projects" / "app"; self.proj.mkdir(parents=True)
        self.extra = t / "extra"; self.extra.mkdir()
        self.stub = t / "stub"; self.stub.write_text("#!/bin/sh\ntrue\n"); self.stub.chmod(0o755)
        self.env = clean_env(FML_HOME=self.home, FML_CLIENT_CMD=self.stub, HOME=t)
        (self.home / "data/captain.md").write_text(
            f"# C\n\n## Projects\n<!-- x -->\n{self.proj} | local-only | off | n\n/no/such/dir | x\n\n"
            f"## Read access\n- {self.extra}\n- /also/missing\n")

    def tearDown(self):
        self.tmp.cleanup()

    def cfg(self):
        import json
        return json.loads((self.home / ".claude/settings.local.json").read_text())

    def test_projects_and_read_access_dirs_become_additional_directories(self):
        p = run([FML, "claude"], env=self.env); self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(sorted(self.cfg()["permissions"]["additionalDirectories"]),
                         sorted([str(self.proj), str(self.extra), str(ROOT / "skills")]))  # + the repo skills the home links to
        self.assertNotIn("allow", self.cfg()["permissions"])  # read access only, nothing auto-allowed

    def test_handmade_settings_local_is_never_overwritten(self):
        (self.home / ".claude").mkdir()
        mine = self.home / ".claude/settings.local.json"; mine.write_text('{"mine": 1}\n')
        p = run([FML, "claude"], env=self.env)
        self.assertEqual(mine.read_text(), '{"mine": 1}\n'); self.assertIn("not written by fml", p.stderr)

    def test_only_claude_writes_it_and_stale_project_dirs_are_dropped(self):
        run([FML, "codex"], env=self.env)
        self.assertFalse((self.home / ".claude/settings.local.json").exists())
        run([FML, "claude"], env=self.env); self.assertTrue((self.home / ".claude/settings.local.json").exists())
        (self.home / "data/captain.md").write_text("# C\n")
        run([FML, "claude", "--force"], env=self.env)
        self.assertEqual(self.cfg()["permissions"]["additionalDirectories"], [str(ROOT / "skills")])  # only the repo skills remain

    def test_context_keeps_projects_table_when_captain_md_is_truncated(self):
        (self.home / "data/captain.md").write_text(
            "# C\n" + "- pref line\n" * 2000 + f"\n## Projects\n{self.proj} | local-only | off | n\n")
        out = run([FML, "context"], env=self.env).stdout
        self.assertIn("truncated", out); self.assertIn(f"{self.proj} | local-only", out)


if __name__ == "__main__":
    unittest.main()

