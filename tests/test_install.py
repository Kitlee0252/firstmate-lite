import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import ALL_SKILLS, INSTALL, ROOT, clean_env, run, tree


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.h = Path(self.tmp.name).resolve()
        for c in (".claude", ".codex", ".gemini"):  # clients present, but must stay untouched
            (self.h / c).mkdir()
        self.env = clean_env(HOME=self.h)
        self.fmhome = self.h / "home/projects/firstmate-lite"

    def tearDown(self):
        self.tmp.cleanup()

    def inst(self, *a):
        return run(["sh", INSTALL, *a], env=self.env)

    def test_in_place_home_is_clean_idempotent_and_movable(self):
        repo = self.h / "lite checkout"

        def call(*args):
            return run(args, env=self.env, check=True).stdout

        def git(*args):
            return call("git", "-C", repo, *args)

        # Copy only shipped files, even when the source is itself an active home.
        for name in call("git", "-C", ROOT, "ls-files", "-z").split("\0")[:-1]:
            dest = repo / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, dest)
        git("init", "-q")
        git("add", ".")
        git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "snapshot")
        launcher = self.h / ".local/bin/fml"
        install = [repo / "install.sh", "--home", repo]
        call(*install)
        self.assertEqual(git("status", "--porcelain", "-uall"), "")
        self.assertEqual(call(launcher, "home").strip(), str(repo))
        self.assertIn("Tier2 recovery:", call(launcher, "context"))
        self.assertIn(f"cd {repo} && exec codex", call(launcher, "codex", "--dry-run"))
        self.assertEqual(run([launcher, "home"], env=clean_env(HOME=self.h, FML_HOME=self.fmhome),
                             check=True).stdout.strip(), str(self.fmhome))
        (repo / "config").mkdir()
        for name in ("data/captain.md", "state/note", "config/local", ".fml-exceptions",
                     ".claude/settings.local.json", ".fml-managed.new"):
            (repo / name).write_text("private")
        before = tree(repo)
        self.assertIn("summary: 0 change(s)", call(*install))
        self.assertEqual(tree(repo), before)
        self.assertEqual((repo / "data/captain.md").read_text(), "private")
        self.assertEqual(git("status", "--porcelain", "-uall"), "")

        # Simulate an updated public main in a local bare remote.
        git("branch", "-M", "main")
        git("switch", "-c", "fixture")
        (repo / "home/AGENTS.md").write_text("updated contract\n")
        git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qam", "update")
        origin = self.h / "origin.git"
        call("git", "init", "--bare", "-q", origin)
        call("git", "-C", origin, "fetch", repo, "refs/heads/fixture:refs/heads/main")
        git("switch", "main")
        git("remote", "add", "origin", origin)
        git("fetch", "origin")
        git("branch", "--set-upstream-to=origin/main")
        git("pull", "--ff-only")
        call(*install)
        self.assertEqual((repo / "AGENTS.md").read_text(), "updated contract\n")
        for name in ("data/captain.md", "state/note", "config/local"):
            self.assertEqual((repo / name).read_text(), "private")
        self.assertEqual(git("status", "--porcelain", "-uall"), "")

        repo = repo.rename(self.h / "moved")
        for scope in (".agents", ".claude"):
            for skill in ALL_SKILLS:
                link = repo / scope / "skills" / skill
                self.assertFalse(os.path.isabs(os.readlink(link)))
                self.assertEqual(link.resolve(strict=True), repo / "skills" / skill)
        call(repo / "install.sh", "--home", repo)
        self.assertEqual(call(launcher, "home").strip(), str(repo))
        call(repo / "install.sh", "--home", repo, "--uninstall")
        self.assertFalse((repo / ".agents/skills/stow").is_symlink())
        self.assertEqual((repo / "data/captain.md").read_text(), "private")
        self.assertEqual(git("status", "--porcelain", "-uall"), "")

    def test_dry_run_changes_nothing_and_lists_actions(self):
        before = tree(self.h)
        p = self.inst("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(tree(self.h), before)
        self.assertIn("would link", p.stdout)
        self.assertIn("dry run", p.stdout)

    def test_skills_are_project_scoped_to_the_home_and_never_user_level(self):
        p = self.inst()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for s in ALL_SKILLS:
            for scope in (".claude", ".agents"):  # Claude project skills; Codex/agy/Gemini workspace
                link = self.fmhome / scope / "skills" / s
                self.assertEqual(os.readlink(link), str(ROOT / "skills" / s))
                self.assertTrue((link / "SKILL.md").is_file())
        # agy has no .gemini workspace scope; nothing may land at user level.
        self.assertFalse((self.fmhome / ".gemini").exists())
        for user_dir in (".agents/skills", ".claude/skills", ".codex/skills", ".gemini/skills"):
            self.assertFalse((self.h / user_dir).exists(), user_dir)
        for d, dirs, files in os.walk(self.h):
            if Path(d).is_relative_to(self.fmhome):
                continue
            for n in dirs + files:
                if Path(d, n) == self.fmhome:  # the supervisor home is itself named firstmate-lite
                    continue
                self.assertNotIn(n, ALL_SKILLS, os.path.join(d, n))

    def test_install_links_launcher_home_and_data_templates(self):
        self.inst()
        self.assertEqual(os.readlink(self.h / ".local/bin/fml"), str(ROOT / "bin/fml"))
        agents = self.fmhome / "AGENTS.md"  # a real in-home file: harnesses refuse out-of-tree imports
        self.assertFalse(agents.is_symlink())
        self.assertEqual(agents.read_text(), (ROOT / "home/AGENTS.md").read_text())
        self.assertEqual((self.fmhome / "CLAUDE.md").read_text(), "@AGENTS.md\n")
        self.assertTrue((self.fmhome / ".claude/settings.json").is_file())
        for f in ("captain.md", "backlog.md", "learnings.md"):
            self.assertTrue((self.fmhome / "data" / f).is_file())

    def test_second_run_is_a_no_op_and_private_data_is_never_overwritten(self):
        self.inst()
        (self.fmhome / "data/captain.md").write_text("private captain notes\n")
        before = tree(self.h)
        p = self.inst()
        self.assertIn("summary: 0 change(s)", p.stdout)
        self.assertEqual(tree(self.h), before)
        self.assertEqual((self.fmhome / "data/captain.md").read_text(), "private captain notes\n")

    def test_conflicts_are_reported_and_left_alone(self):
        real = self.fmhome / ".agents/skills/stow"
        real.mkdir(parents=True)
        (real / "SKILL.md").write_text("someone else's stow")
        p = self.inst()
        self.assertEqual(p.returncode, 3)
        self.assertIn("conflict", p.stdout)
        self.assertEqual((real / "SKILL.md").read_text(), "someone else's stow")
        self.assertTrue((self.fmhome / ".agents/skills/bearings").is_symlink())

    def test_uninstall_removes_only_ours_and_keeps_data(self):
        self.inst()
        foreign = self.fmhome / ".claude/skills/other"
        foreign.mkdir()
        p = self.inst("--uninstall")
        self.assertEqual(p.returncode, 0, p.stderr)
        for s in ALL_SKILLS:
            for scope in (".claude", ".agents"):
                self.assertFalse((self.fmhome / scope / "skills" / s).is_symlink())
        self.assertFalse((self.h / ".local/bin/fml").exists())
        self.assertFalse((self.fmhome / "AGENTS.md").exists())
        self.assertTrue((self.fmhome / "data/captain.md").is_file())
        self.assertTrue(foreign.is_dir())

    def test_legacy_prototype_links_need_an_explicit_flag_and_only_symlinks_go(self):
        old = self.h / "old/project-manager"
        old.mkdir(parents=True)
        (self.h / ".agents/skills").mkdir(parents=True)
        os.symlink(old, self.h / ".agents/skills/project-manager")
        (self.h / ".local/bin").mkdir(parents=True)
        os.symlink(old / "scripts/pm.py", self.h / ".local/bin/pm")
        self.assertIn("--remove-legacy", self.inst().stdout)
        self.assertTrue((self.h / ".local/bin/pm").is_symlink())
        self.inst("--remove-legacy")
        self.assertFalse((self.h / ".local/bin/pm").is_symlink())
        self.assertFalse((self.h / ".agents/skills/project-manager").is_symlink())
        self.assertTrue(old.is_dir())

    def test_custom_home_and_no_home(self):
        self.inst("--home", str(self.h / "elsewhere"))
        self.assertTrue((self.h / "elsewhere/AGENTS.md").is_file())
        self.assertFalse((self.h / "elsewhere/AGENTS.md").is_symlink())
        self.assertTrue((self.h / "elsewhere/.agents/skills/stow").is_symlink())
        self.assertFalse(self.fmhome.exists())
        self.inst("--uninstall", "--home", str(self.h / "elsewhere"))
        self.assertFalse((self.h / "elsewhere/.agents/skills/stow").is_symlink())

    def test_no_home_installs_only_the_launcher(self):
        before = tree(self.h)
        self.assertEqual(self.inst("--no-home").returncode, 0)
        added = set(tree(self.h)) - set(before)
        self.assertTrue(all(".local" in a for a in added), added)

    def test_settings_allow_list_is_narrow_and_read_only(self):
        self.inst()
        cfg = json.loads((self.fmhome / ".claude/settings.json").read_text())
        allow = cfg["permissions"]["allow"]
        self.assertIn("Edit(/data/**)", allow)
        self.assertIn("Edit(/state/**)", allow)  # Edit rules cover Write; Write(path) rules are invalid
        self.assertIn("Bash(orca orchestration run-current *)", allow)
        write_verbs = ("worker-start", "dispatch", "send", "reply", "worker-stop", "task-create",
                       "task-update", "gate-resolve", "gate-create", "reset", "deny", "worker-abandon",
                       "worker-release", "run-create", "run-use", "check", "inbox", "ask")
        for rule in allow:
            self.assertTrue(rule.startswith(("Edit(/data", "Edit(/state",
                                             "Bash(fml ", "Bash(orca orchestration ", "Bash(orca repo list",
                                             "Bash(orca status", "Bash(orca skills get")), rule)
            for v in write_verbs:
                self.assertNotRegex(rule, rf"orchestration {v}[ )]", rule)
        self.assertIn("SessionStart", cfg["hooks"])

    def test_agy_hooks_are_managed_independently_of_codex_and_user_trust(self):
        before = tree(self.h / ".gemini")
        self.inst()
        hooks = self.fmhome / ".agents/hooks.json"
        self.assertEqual(hooks.read_bytes(), (ROOT / "home/.agents/hooks.json").read_bytes())
        self.assertEqual(tree(self.h / ".gemini"), before)
        self.inst("--uninstall")
        self.assertFalse(hooks.exists())
        self.inst()
        hooks.write_text("{}")
        self.assertIn("modified by hand", self.inst().stdout)
        self.inst("--uninstall")
        self.assertEqual(hooks.read_text(), "{}")
        self.assertFalse((self.fmhome / ".codex/hooks.json").exists())

    def test_codex_rules_are_managed_only_in_the_home(self):
        self.inst()
        rules = self.fmhome / ".codex/rules/fml.rules"
        self.assertTrue(rules.is_file())
        self.assertFalse((self.h / ".codex/rules").exists())
        self.inst("--uninstall")
        self.assertFalse(rules.exists())
        self.inst()
        rules.write_text("# custom")
        self.assertIn("modified by hand", self.inst().stdout)
        self.inst("--uninstall")
        self.assertEqual(rules.read_text(), "# custom")

    @unittest.skipUnless(shutil.which("codex"), "Codex CLI unavailable for offline policy checks")
    def test_codex_policy_allows_read_queries_only(self):
        self.inst()
        rules = self.fmhome / ".codex/rules/fml.rules"

        def decision(args):
            p = run(["codex", "execpolicy", "check", "--rules", rules, "--", "orca", *args.split()], env=self.env)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout).get("decision")

        for args in ("status", "skills get orchestration", "repo list", "orchestration run-current --json",
                     "orchestration worker-show --dispatch ctx_1", "orchestration task-list --run run_1"):
            self.assertEqual(decision(args), "allow", args)
        for args in ("terminal send", "orchestration check", "orchestration worker-start", "orchestration send",
                     "orchestration worker-stop", "worktree rm", "repo add"):
            self.assertNotEqual(decision(args), "allow", args)

    def test_agents_md_symlink_from_older_install_becomes_a_real_copy(self):
        self.fmhome.mkdir(parents=True)
        os.symlink(ROOT / "home/AGENTS.md", self.fmhome / "AGENTS.md")
        p = self.inst()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertFalse((self.fmhome / "AGENTS.md").is_symlink())
        self.assertEqual((self.fmhome / "AGENTS.md").read_text(), (ROOT / "home/AGENTS.md").read_text())

    def test_claude_settings_ship_200k_native_auto_compaction_idempotently(self):
        self.assertEqual(self.inst().returncode, 0)
        cfg = self.fmhome / ".claude/settings.json"
        self.assertEqual(json.loads(cfg.read_text())["env"]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"], "200000")
        again = self.inst()
        self.assertIn("0 change(s)", again.stdout)
        cfg.write_text('{"mine": true}\n')  # a hand-edited copy keeps its content (fml launch still exports the env)
        self.assertIn("warn:", self.inst().stdout)
        self.assertEqual(cfg.read_text(), '{"mine": true}\n')
        for d in (".codex", ".claude"):  # no codex config is written; the limit is launch-scoped
            self.assertFalse((self.h / d / "config.toml").exists())
        self.assertFalse((self.fmhome / ".codex/config.toml").exists())

    def test_untracked_previous_managed_files_keep_read_grants_only(self):
        old = (ROOT / "home/.claude/settings.json").read_text()
        settings = self.fmhome / ".claude/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(old)
        rules = self.fmhome / ".codex/rules/fml.rules"
        rules.parent.mkdir(parents=True)
        current = (ROOT / "home/.codex/rules/fml.rules").read_text()
        rules.write_text("# The macOS sandbox blocks Orca's local runtime socket. Only allow read queries.\n"
                         + current[current.index("prefix_rule"):])
        self.assertEqual(self.inst().returncode, 0)
        self.assertEqual(json.loads(settings.read_text())["permissions"], json.loads(old)["permissions"])
        self.assertEqual(rules.read_text(), current)

    def test_previous_settings_and_codex_hooks_copies_are_upgraded(self):
        old_hooks = {
            "SessionStart": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": "command -v fml >/dev/null 2>&1 && fml context --hook || true",
                            "timeout": 10,
                        },
                        {
                            "type": "command",
                            "command": "command -v fml >/dev/null 2>&1 && fml hook sessionstart || true",
                            "timeout": 10,
                        },
                    ]
                }
            ],
            "PreToolUse": [
                {
                    "matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "command -v fml >/dev/null 2>&1 && fml hook pretool",
                            "timeout": 10,
                        }
                    ],
                }
            ],
            "PostToolUse": [
                {
                    "matcher": "Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "command -v fml >/dev/null 2>&1 && fml hook posttool || true",
                            "timeout": 10,
                        }
                    ],
                }
            ],
            "Stop": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": "command -v fml >/dev/null 2>&1 && fml hook stop || true",
                            "timeout": 10,
                        }
                    ]
                }
            ],
        }
        userprompt_block = (
            '    "UserPromptSubmit": [\n'
            '      {\n'
            '        "hooks": [\n'
            '          {\n'
            '            "type": "command",\n'
            '            "command": "command -v fml >/dev/null 2>&1 && fml hook userprompt || true",\n'
            '            "timeout": 10\n'
            '          }\n'
            '        ]\n'
            '      }\n'
            '    ],\n'
        )
        cur_settings = (ROOT / "home/.claude/settings.json").read_text()
        cur_obj = json.loads(cur_settings)
        prev_1935 = json.dumps({
            "env": cur_obj["env"],
            "permissions": cur_obj["permissions"],
            "hooks": old_hooks,
        }, indent=2) + "\n"
        prev_settings = prev_1935.replace('    "Stop": [\n', userprompt_block + '    "Stop": [\n')
        pre_compact = prev_settings.replace('  "env": {\n    "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "200000"\n  },\n', "")
        cfg = self.fmhome / ".claude/settings.json"
        cfg.parent.mkdir(parents=True)
        for old in (pre_compact, prev_settings, prev_1935):
            cfg.write_text(old)
            self.inst()
            self.assertEqual(cfg.read_text(), cur_settings)

        cur_hooks = (ROOT / "home/.codex/hooks.json").read_text()
        codex_old = dict(old_hooks)
        codex_old["PreToolUse"] = [
            {
                "matcher": "Bash|apply_patch",
                "hooks": old_hooks["PreToolUse"][0]["hooks"],
            }
        ]
        prev_hooks_1935 = json.dumps({"hooks": codex_old}, indent=2) + "\n"
        prev_hooks = prev_hooks_1935.replace('    "Stop": [\n', userprompt_block + '    "Stop": [\n')
        hooks = self.fmhome / ".codex/hooks.json"
        hooks.parent.mkdir(parents=True, exist_ok=True)
        for old in (prev_hooks, prev_hooks_1935):
            hooks.write_text(old)
            self.inst()
            self.assertEqual(hooks.read_text(), cur_hooks)

        cur_agy = (ROOT / "home/.agents/hooks.json").read_text()
        prev_agy = (
            '{\n'
            '  "firstmate-lite": {\n'
            '    "SessionStart": [\n'
            '      { "type": "command", "command": "fml hook sessionstart --agy", "timeout": 30 }\n'
            '    ],\n'
            '    "PreToolUse": [\n'
            '      {\n'
            '        "matcher": ".*",\n'
            '        "hooks": [\n'
            '          { "type": "command", "command": "fml hook pretool --agy", "timeout": 10 }\n'
            '        ]\n'
            '      }\n'
            '    ],\n'
            '    "Stop": [\n'
            '      { "type": "command", "command": "fml hook stop --agy", "timeout": 10 }\n'
            '    ]\n'
            '  }\n'
            '}\n'
        )
        agy_hooks = self.fmhome / ".agents/hooks.json"
        agy_hooks.parent.mkdir(parents=True, exist_ok=True)
        agy_hooks.write_text(prev_agy)
        self.inst()
        self.assertEqual(agy_hooks.read_text(), cur_agy)

    def test_old_settings_copy_is_upgraded_but_a_hand_edited_one_is_kept(self):
        # Reconstruct the SessionStart-only release without requiring Git history.
        first = {
            "type": "command",
            "command": "command -v fml >/dev/null 2>&1 && fml context --hook || true",
            "timeout": 10,
        }
        old = {"hooks": {"SessionStart": [{"hooks": [first]}]}}
        cfg = self.fmhome / ".claude/settings.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps(old, indent=2) + "\n")
        self.inst()
        self.assertEqual(cfg.read_text(), (ROOT / "home/.claude/settings.json").read_text())
        cfg.write_text('{"mine": true}\n')
        p = self.inst()
        self.assertEqual(p.returncode, 0)
        self.assertIn("warn:", p.stdout)
        self.assertEqual(cfg.read_text(), '{"mine": true}\n')

    def test_hand_edited_agents_md_is_never_overwritten_and_uninstall_keeps_it(self):
        self.inst()
        agents = self.fmhome / "AGENTS.md"
        agents.write_text("my edits\n")
        p = self.inst()
        self.assertIn("warn:", p.stdout)
        self.assertEqual(agents.read_text(), "my edits\n")
        self.inst("--uninstall")
        self.assertEqual(agents.read_text(), "my edits\n")

    def test_uninstall_removes_unmodified_managed_copies_and_manifest(self):
        self.inst()
        self.inst("--uninstall")
        self.assertFalse((self.fmhome / "AGENTS.md").exists())
        self.assertFalse((self.fmhome / ".claude/settings.json").exists())
        self.assertFalse((self.fmhome / ".fml-managed").exists())

    def test_installed_launcher_works_end_to_end_against_the_installed_home(self):
        self.inst()
        env = clean_env(HOME=self.h, FML_HOME=self.fmhome)
        out = run([self.h / ".local/bin/fml", "context"], env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("FML CONTEXT", out.stdout)
        self.assertIn("Tier2 recovery:", out.stdout)
        self.assertIn("exec claude", run([self.h / ".local/bin/fml", "--dry-run"], env=env).stdout)


if __name__ == "__main__":
    unittest.main()
