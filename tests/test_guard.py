"""bin/fml-guard.py through `fml hook ...`: the deterministic rules enforced by code. Offline; a stub `orca`."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from helpers import FML, clean_env


class GuardBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name).resolve()
        self.t = t
        self.home = t / "home"
        (self.home / "data").mkdir(parents=True)
        (self.home / "state").mkdir()
        self.proj = t / "proj"
        self.proj.mkdir()
        (self.home / "data" / "captain.md").write_text(
            f"# Captain\n\n## Projects\n{self.proj} | local-only | off | scratch\n"
        )
        (self.home / "data" / "backlog.md").write_text("# Backlog\n\n## Held for captain\n\n## Open work\n\n## Done\n")
        self.env = clean_env(FML_HOME=self.home, HOME=t, TMPDIR=t / "scratch")
        self.sleeper = subprocess.Popen(["sleep", "120"])

    def tearDown(self):
        self.sleeper.kill()
        self.sleeper.wait()
        self.tmp.cleanup()

    def lock(self, pid):
        (self.home / "state" / "session.lock").write_text(f"{pid} claude 1\n")

    def hook(self, event, payload, env=None):
        return subprocess.run([str(FML), "hook", event], input=json.dumps(payload), env=env or self.env,
                              capture_output=True, text=True, timeout=30)

    def bash(self, cmd, cwd=None):
        return self.hook("pretool", {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd or self.home)})

    def tool(self, name, path):
        return self.hook("pretool", {"tool_name": name, "tool_input": {"file_path": str(path)}, "cwd": str(self.home)})

    def denied(self, p, word=""):
        self.assertEqual(p.returncode, 2, p.stderr + p.stdout)
        self.assertEqual(p.stdout, "")  # Claude requires an empty stdout on a deny
        self.assertIn(word, p.stderr)

    def allowed(self, p):
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stderr, "")


class Pretool(GuardBase):
    def test_project_edit_tools_are_refused_but_home_data_and_state_are_not(self):
        self.lock(os.getpid())
        for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            self.denied(self.tool(tool, self.proj / "a.py"), "hard rule 1")
        self.denied(self.tool("Edit", self.home / "AGENTS.md"), "hard rule 1")
        self.denied(self.tool("Write", "/opt/fml-nowhere/elsewhere.txt"), "hard rule 1")
        self.allowed(self.tool("Write", self.home / "data" / "backlog.md"))
        self.allowed(self.tool("Edit", self.home / "state" / "quiet"))
        self.allowed(self.tool("Write", "/tmp/fml-guard-scratch.md"))

    def test_the_captains_allow_edit_exception_unlocks_exactly_that_path(self):
        self.lock(os.getpid())
        target = self.proj / "a.py"
        self.denied(self.tool("Edit", target), "allow-edit")
        p = subprocess.run([str(FML), "allow-edit", str(target)], env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.allowed(self.tool("Edit", target))
        self.denied(self.tool("Edit", self.proj / "b.py"), "hard rule 1")
        self.assertNotEqual(subprocess.run([str(FML), "allow-edit", "rel/path"], env=self.env, capture_output=True).returncode, 0)

    def test_the_supervisor_cannot_grant_itself_an_exception(self):
        self.denied(self.bash(f"fml allow-edit {self.proj}"), "captain's controls")
        self.denied(self.bash(f"echo {self.proj} >> {self.home}/.fml-exceptions"), "captain")
        self.denied(self.bash("fml lock release"), "captain's controls")

    def test_shell_writes_into_a_project_are_refused(self):
        self.lock(os.getpid())
        for cmd in (f"sed -i '' s/a/b/ {self.proj}/a.py", f"echo x > {self.proj}/a.py", f"cp /etc/hosts {self.proj}/h",
                    f"rm -rf {self.proj}/src", f"cd {self.proj} && touch new.py", f"tee {self.proj}/x < /dev/null"):
            self.denied(self.bash(cmd), "hard rule 1")
        self.denied(self.bash(f"echo x > {self.home}/AGENTS.md"), "contract")
        self.allowed(self.bash(f"echo x >> {self.home}/data/learnings.md"))
        self.allowed(self.bash(f"cat {self.proj}/a.py | head -3; ls {self.proj}"))

    def test_registered_home_shell_writes_require_lock_and_respect_protected_records(self):
        with (self.home / "data/captain.md").open("a") as captain:
            captain.write(f"{self.home} | local-only | off | supervisor\n")
        writes = ("sed -i '' 's/old/new/' data/backlog.md", "echo entry >> data/backlog.md",
                  'echo on > "state/quiet"')
        for cmd in writes:
            self.denied(self.bash(cmd), "supervisor lock")
        self.lock(os.getpid())
        for cmd in writes:
            self.allowed(self.bash(cmd))
        for target in ("AGENTS.md", "bin/fml", self.proj / "README"):
            self.denied(self.bash(f"echo x >> {target}"))
        for target in ("session.lock", "captain-log.md", "watch.pid", "inbox/note"):
            self.denied(self.bash(f"echo x >> state/{target}"), "protected supervisor record")

    def test_quoted_redirect_text_is_not_a_shell_write(self):
        with (self.home / "data/captain.md").open("a") as captain:
            captain.write(f"{self.home} | local-only | off | supervisor\n")
        self.lock(os.getpid())
        for body in ("'example >> AGENTS.md inside a message'", '"literal > AGENTS.md text"',
                     r'"escaped \"quote\" >> AGENTS.md here"'):
            cmd = f"orca orchestration send --to dispatch:ctx_1 --body {body}"
            self.allowed(self.bash(cmd))
            self.denied(self.bash(cmd + f' >> "{self.proj}/a b.md"'), "project clone")
        self.denied(self.bash('echo ">> harmless" > "state"/session.lock'), "protected supervisor record")

    def test_quoted_heredoc_body_is_not_scanned_as_shell_redirect(self):
        self.lock(os.getpid())
        # Real reported case: comparison `>` inside a quoted heredoc while cwd is in a project clone
        for opener in ("<<'EOF'", '<<"EOF"', "<<-'EOF'"):
            body = "\twhile j > 0:\n\t\tj -= 1\n\tEOF" if "-" in opener else "while j > 0:\n    j -= 1\nEOF"
            cmd = f"cd {self.proj} && python3 - {opener}\n# don't trip quotes\n{body}"
            with self.subTest(opener=opener):
                self.allowed(self.bash(cmd))
        # Real redirect on the heredoc header line or after the closing delimiter is still refused
        self.denied(self.bash(f"cat <<'EOF' > {self.proj}/a.py\nhello\nEOF"), "project clone")
        self.denied(self.bash(f"python3 - <<'EOF'\nwhile j > 0:\n    pass\nEOF\necho x > {self.proj}/a.py"), "project clone")
        # Unquoted heredoc body is still checked
        self.denied(self.bash(f"cat <<EOF\n$(echo x > {self.proj}/a.py)\nEOF"), "project clone")
        # Fake heredoc marker inside quotes, comments, or unclosed heredoc cannot hide a real redirect
        self.denied(self.bash(f'echo "fake <<\'EOF\'"\necho x > {self.proj}/a.py\nEOF'), "project clone")
        self.denied(self.bash(f"echo hi # <<'EOF'\necho x > {self.proj}/a.py\nEOF"), "project clone")
        self.denied(self.bash(f"python3 - <<'EOF'\necho x > {self.proj}/a.py"), "project clone")
        self.denied(self.bash(f"echo ${{x#<<'EOF' }}\necho x > {self.proj}/a.py\nEOF"), "project clone")
        # A backslash-newline continues the heredoc header line, so the body starts only after it
        self.denied(self.bash(f"cat <<'EOF' \\\n> {self.proj}/a.py\nhello\nEOF"), "project clone")
        self.denied(self.bash(f"cat <<'EOF' |\\\ncat > {self.proj}/a.py\nhello\nEOF"), "project clone")

    def test_quoted_heredoc_body_run_by_a_shell_is_still_checked(self):
        self.lock(os.getpid())
        for runner in ("bash", "/bin/sh", "ssh host", "sudo zsh", "env dash -s", "cat <<'EOF' | bash -s",
                       "bash<<'EOF'", "x=$(bash<<'EOF'", "tcsh", "$SHELL", "sudo $SHELL"):
            opener = "" if "<<" in runner else " <<'EOF'"
            with self.subTest(runner=runner):
                self.denied(self.bash(f"{runner}{opener}\ngit push origin main\nEOF"), "hard rule")
                self.denied(self.bash(f"{runner}{opener}\necho x > {self.proj}/a.py\nEOF"), "project clone")
        self.denied(self.bash("python3 - <<'EOF'\ngit push origin main\nEOF"), "hard rule")

    def test_state_changing_git_and_gh_are_refused_reads_are_not(self):
        for cmd in ("git commit -am x", f"git -C {self.proj} push origin main", "git merge --ff-only fm/x", "git reset --hard",
                    "git worktree remove /x", "gh pr merge 12", "gh-axi pr create --title x", "git checkout -b y", "npm publish"):
            self.denied(self.bash(cmd), "hard rule")
        for cmd in (f"git -C {self.proj} status --short", f"git -C {self.proj} log --oneline -3", "git diff --stat", "gh pr view 12",
                    "git branch --list", "git worktree list", "ls"):
            self.allowed(self.bash(cmd))

    def test_update_lite_may_fast_forward_only_the_lite_checkout(self):
        lite = Path(FML).resolve().parents[1]
        self.denied(self.bash(f"git -C {lite} pull --ff-only"))
        self.lock(os.getpid())
        self.allowed(self.bash(f"git -C {lite} pull --ff-only"))
        self.denied(self.bash(f"git -C {lite}/docs pull --ff-only"))
        self.denied(self.bash(f"git -C {lite} pull --ff-only other main"))
        self.denied(self.bash(f"git -C {lite} pull --ff-only --rebase"))
        self.denied(self.bash(f"git -C {self.proj} pull --ff-only"), "hard rule")
        self.denied(self.bash(f"git -C {lite} pull"), "hard rule")

    def test_session_without_the_lock_cannot_dispatch_steer_or_clean_up(self):
        for cmd in ("orca orchestration worker-start --spec-file b.md --worktree current", "orca orchestration send --to dispatch:ctx_1 --body hi",
                    "orca orchestration worker-stop --dispatch ctx_1", "orca worktree rm --worktree path:/x", "orca terminal create --worktree current"):
            self.denied(self.bash(cmd), "supervisor lock")  # no lock file at all
        self.lock(self.sleeper.pid)  # another live session holds it
        self.denied(self.bash("orca orchestration worker-start --spec-file b.md"), "supervisor lock")
        self.allowed(self.bash("orca orchestration worker-list --run run_a --json"))
        self.denied(self.bash("orca orchestration worker-list --json"), "--run")
        self.denied(self.bash("orca orchestration inbox --full"), "--run")
        self.allowed(self.bash("orca orchestration inbox --terminal run:run_a --full"))
        self.allowed(self.bash("orca orchestration worker-show --dispatch ctx_1"))

    def test_the_lock_holder_may_dispatch(self):
        self.lock(os.getpid())  # this test process is an ancestor of the hook
        self.allowed(self.bash("orca orchestration worker-start --spec scout --worktree current"))
        self.allowed(self.bash("orca orchestration send --to dispatch:ctx_1 --body hi"))
        self.denied(self.bash("orca orchestration worker-stop --dispatch ctx_1 --force"), "never force")
        self.denied(self.bash("orca terminal send --terminal t --text hi"), "another terminal")

    def test_worktree_removal_needs_a_clean_landed_tree(self):
        self.lock(os.getpid())

        def git(*a, cwd):
            subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                           env=clean_env(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))
        repo = self.t / "repo"
        repo.mkdir()
        git("init", "-q", "-b", "main", cwd=repo)
        (repo / "a").write_text("1")
        git("add", "a", cwd=repo)
        git("commit", "-qm", "one", cwd=repo)
        wt = self.t / "wt"
        git("worktree", "add", "-q", "-b", "feat", str(wt), cwd=repo)
        rm = f"orca worktree rm --worktree path:{wt}"
        self.allowed(self.bash(rm))  # clean, head already in main
        (wt / "new").write_text("x")
        self.denied(self.bash(rm), "uncommitted")
        git("add", "new", cwd=wt)
        git("commit", "-qm", "two", cwd=wt)
        self.denied(self.bash(rm), "unlanded")
        self.denied(self.bash("orca worktree rm --worktree current"), "explicit")
        self.denied(self.bash(rm + " --force"), "never force")
        git("merge", "-q", "--ff-only", "feat", cwd=repo)
        self.allowed(self.bash(rm))

    def test_worktree_removal_accepts_non_mirror_remote_and_squash_merged_pr(self):
        self.lock(os.getpid())
        git_env = clean_env(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                            GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")

        def git(*a, cwd):
            return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True, env=git_env).stdout.strip()

        repo = self.t / "repo_sq"
        repo.mkdir()
        git("init", "-q", "-b", "main", cwd=repo)
        (repo / "a").write_text("1\n")
        git("add", "a", cwd=repo)
        git("commit", "-qm", "base", cwd=repo)

        # Fake remotes: a local no-mistakes mirror and a real fork remote
        mirror = self.t / "mirror.git"
        git("init", "-q", "--bare", str(mirror), cwd=self.t)
        fork = self.t / "fork.git"
        git("init", "-q", "--bare", str(fork), cwd=self.t)
        git("remote", "add", "no-mistakes", str(mirror), cwd=repo)
        git("remote", "add", "fork", str(fork), cwd=repo)
        git("remote", "add", "origin", "https://github.com/demo/repo.git", cwd=repo)

        wt = self.t / "wt_sq"
        git("worktree", "add", "-q", "-b", "feat/squash", str(wt), cwd=repo)
        (wt / "b").write_text("feature\n")
        git("add", "b", cwd=wt)
        git("commit", "-qm", "feature commit", cwd=wt)
        head_sha = git("rev-parse", "HEAD", cwd=wt)

        # Squash-merge the change onto local main so HEAD is NOT an ancestor of main
        (repo / "b").write_text("feature\n")
        git("add", "b", cwd=repo)
        git("commit", "-qm", "squash feature (#2)", cwd=repo)

        rm = f"orca worktree rm --worktree path:{wt}"

        # Pushed only to the local no-mistakes mirror does NOT count as landed
        git("push", "-q", "no-mistakes", "feat/squash", cwd=wt)
        stub_dir = self.t / "gh_bin"
        stub_dir.mkdir()
        gh_args = self.t / "gh.args"
        gh = stub_dir / "gh"
        gh.write_text('#!/bin/sh\n'
                      'printf "%s\\n" "$*" > "$GH_ARGS"\n'
                      'if [ "$GH_FAIL" = "1" ]; then echo "api error" >&2; exit 1; fi\n'
                      'if [ "$GH_BAD_JSON" = "1" ]; then echo "not-json"; exit 0; fi\n'
                      'printf "%s\\n" "$GH_OUT"\n')
        gh.chmod(0o755)
        self.env["PATH"] = f"{stub_dir}:{self.env['PATH']}"
        self.env["GH_ARGS"] = str(gh_args)

        # Unpushed with no merged PR -> refused, deny text names only real ways forward
        self.env.update(GH_FAIL="0", GH_BAD_JSON="0", GH_OUT="[]")
        p = self.bash(rm)
        self.denied(p, "unlanded")
        self.assertNotIn("captain's word", p.stderr)

        # gh lookup error and malformed JSON -> fail closed
        self.env.update(GH_FAIL="1", GH_BAD_JSON="0", GH_OUT="")
        self.denied(self.bash(rm), "unlanded")
        self.env.update(GH_FAIL="0", GH_BAD_JSON="1", GH_OUT="")
        self.denied(self.bash(rm), "unlanded")

        # Squash-merged PR on origin matching exact HEAD -> allowed when clean
        self.env.update(GH_FAIL="0", GH_BAD_JSON="0", GH_OUT=json.dumps([{"headRefOid": head_sha}]))
        self.allowed(self.bash(rm))
        called = gh_args.read_text()
        self.assertIn("pr list", called)
        self.assertIn("demo/repo", called)
        self.assertIn("--state merged", called)
        self.assertIn("--head feat/squash", called)

        # SSH origin URL is also accepted
        git("remote", "set-url", "origin", "git@github.com:demo/repo.git", cwd=repo)
        self.allowed(self.bash(rm))

        # Dirty worktree is still refused even when PR is merged
        (wt / "dirty").write_text("untracked\n")
        self.denied(self.bash(rm), "uncommitted")
        (wt / "dirty").unlink()

        # Merged PR whose headRefOid is a descendant of local HEAD -> allowed
        (wt / "c").write_text("followup\n")
        git("add", "c", cwd=wt)
        git("commit", "-qm", "followup", cwd=wt)
        later_sha = git("rev-parse", "HEAD", cwd=wt)
        # Local worktree has an extra unlanded commit after the merged PR head -> refused
        self.denied(self.bash(rm), "unlanded")
        # Reset worktree back to head_sha while later_sha stays in object DB and is merged PR head -> allowed
        git("reset", "-q", "--hard", head_sha, cwd=wt)
        self.env.update(GH_OUT=json.dumps([{"headRefOid": "0" * 40}, {"headRefOid": later_sha}]))
        self.allowed(self.bash(rm))

        # Detached HEAD cannot resolve a branch for PR lookup -> fail closed unless on a non-mirror remote
        git("checkout", "-q", "--detach", head_sha, cwd=wt)
        self.denied(self.bash(rm), "unlanded")
        git("checkout", "-q", "feat/squash", cwd=wt)

        # Pushed to a non-mirror remote (fork) -> allowed even if gh returns no merged PR
        self.env.update(GH_OUT="[]")
        self.denied(self.bash(rm), "unlanded")
        git("push", "-q", "fork", "feat/squash", cwd=wt)
        self.allowed(self.bash(rm))

    def test_malformed_payload_fails_open(self):
        p = subprocess.run([str(FML), "hook", "pretool"], input="not json", env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0)
        self.allowed(self.hook("pretool", {"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}}))

    def test_codex_patch_checks_the_physical_home_even_through_a_symlink(self):
        alias = self.t / "alias"
        alias.symlink_to(self.home, target_is_directory=True)
        patch = "*** Begin Patch\n*** Update File: AGENTS.md\n@@\n-a\n+b\n*** End Patch"
        payload = {"tool_name": "apply_patch", "tool_input": {"command": patch}, "cwd": str(self.home)}
        self.denied(self.hook("pretool", payload, {**self.env, "FML_HOME": str(alias)}), "hard rule 1")

    def test_seatbelt_context_hint_never_authorizes_a_hook(self):
        self.lock(self.sleeper.pid)
        self.env.update(CODEX_SANDBOX="seatbelt", FML_HOLDS_LOCK="1",
                        FML_CODEX_LOCK=(self.home / "state/session.lock").read_text().strip())
        self.denied(self.bash("orca orchestration worker-start --help"), "supervisor lock")

    def test_a_path_override_cannot_forge_the_parent_pid(self):
        self.lock(self.sleeper.pid)
        ps = self.t / "ps"
        ps.write_text(f"#!/bin/sh\necho {self.sleeper.pid}\n")
        ps.chmod(0o755)
        self.env["PATH"] = f"{self.t}:{self.env['PATH']}"
        self.denied(self.bash("orca orchestration worker-start --help"), "supervisor lock")

    def test_codex_quoted_redirects_and_patch_moves(self):
        self.lock(os.getpid())
        self.denied(self.bash(f"echo TEST >> '{self.proj}/README'"), "project clone")
        self.allowed(self.bash("echo TEST >> 'data/notes with spaces'"))
        patch = "*** Begin Patch\n*** Update File: data/note\n*** Move to: AGENTS.md\n@@\n-a\n+b\n*** End Patch"
        self.denied(self.hook("pretool", {"tool_name": "apply_patch", "tool_input": {"command": patch},
                                        "cwd": str(self.home)}), "hard rule 1")

    def test_codex_apply_patch_paths_are_checked(self):
        self.lock(os.getpid())
        patch = f"*** Begin Patch\n*** Update File: {self.proj}/a.py\n@@\n-a\n+b\n*** End Patch\n"
        self.denied(self.hook("pretool", {"tool_name": "apply_patch", "tool_input": {"command": patch}, "cwd": str(self.home)}), "hard rule 1")
        ok = patch.replace(str(self.proj), str(self.home / "data"))
        self.allowed(self.hook("pretool", {"tool_name": "apply_patch", "tool_input": {"command": ok}, "cwd": str(self.home)}))


class Landing(GuardBase):
    def start(self, brief):
        f = self.t / "brief.md"
        f.write_text(brief)
        return self.bash(f"orca orchestration worker-start --spec-file {f} --worktree current")

    def say(self, text, age=0):
        with open(self.home / "state" / "captain-log.md", "a") as f:
            f.write(f"- {int(time.time()) - age} 2026-01-01T00:00:00 {text}\n")

    def setUp(self):
        super().setUp()
        self.lock(os.getpid())

    def test_ordinary_briefs_that_forbid_merging_pass(self):
        self.allowed(self.start(f"Ship it. {self.proj} Delivery: local-only. Never address the captain.\nDo not merge or push.\nNever git merge into main.\n"))

    def test_landing_brief_needs_a_recent_captain_message_naming_the_branch(self):
        brief = "Land branch fm/calc-add into main.\ngit merge --ff-only fm/calc-add\n"
        self.denied(self.start(brief), "hard rule 2")
        self.say("looks good, please merge it")  # approves but names nothing
        self.denied(self.start(brief), "hard rule 2")
        self.say("ok merge fm/calc-add", age=90000)  # older than a day
        self.denied(self.start(brief), "hard rule 2")
        self.say("ok merge fm/calc-add")
        self.denied(self.start(brief), "hard rule 2")  # even approval needs a verified head

    def test_yolo_cannot_waive_head_verification(self):
        brief = f"Land branch fm/x in {self.proj} with git merge --ff-only fm/x\n"
        self.denied(self.start(brief), "hard rule 2")
        (self.home / "data" / "captain.md").write_text(f"## Projects\n{self.proj} | local-only | on | scratch\n")
        self.denied(self.start(brief), "hard rule 2")  # even approval needs a verified head

    def setup_pr_landing(self, branch="fm/autolock-k1", number=2, repo="demo/repo", yolo="off"):
        subprocess.run(["git", "-C", str(self.proj), "init", "-q"], env=self.env, check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.proj), "remote", "add", "origin", f"https://github.com/{repo}.git"],
                       env=self.env, check=True, capture_output=True)
        gh = self.t / "gh-axi"
        gh.write_text('#!/bin/sh\nif [ "$1" = api ]; then echo "$PR"; else exit "$CHECKS"; fi\n')
        gh.chmod(0o755)
        sha = "425cfdfc9fc91ec45d76895043d5f0c2ab9847fc"
        url = f"https://github.com/{repo}/pull/{number}"
        (self.home / "data" / "captain.md").write_text(f"## Projects\n{self.proj} | direct-PR | {yolo} | test\n")
        self.env.update(PATH=f"{self.t}:{self.env['PATH']}", PR=f"{sha} main {branch} open", CHECKS="0")
        return f"orca orchestration send --to dispatch:ctx_1 --body 'Land {self.proj} main {branch} {sha} {url}'"

    def clear_log(self):
        (self.home / "state" / "captain-log.md").unlink(missing_ok=True)

    def test_lenient_pr_approval_accepts_real_phrasings_and_target_variants(self):
        cmd = self.setup_pr_landing()
        phrasings = [
            "合并 PR2 ， 顺便对齐原版规则",
            "合并 https://github.com/demo/repo/pull/2 ---继续推进下一个任务",
            "please merge PR 2 once ready",
            "ok land PR #2 and report back",
            "并入 #2，不要删分支",
            "looks good, merge fm/autolock-k1.",
            "合并PR2吧",
            "PR2 没问题，合并吧",
            "no-mistakes 跑完了直接合并 PR2",
        ]
        for msg in phrasings:
            with self.subTest(msg=msg):
                self.clear_log()
                self.allowed(self.hook("userprompt", {"prompt": msg}))
                self.allowed(self.bash(cmd))

    def test_lenient_pr_approval_refuses_missing_wrong_pr_negated_stale_and_afk(self):
        cmd = self.setup_pr_landing()
        # No line at all
        self.denied(self.bash(cmd), "no matching approval")

        # Different PR number or substring number
        for msg in (
            "合并 PR3",
            "merge PR20",
            "land #12",
            "合并 https://github.com/demo/repo/pull/20",
            "merge fm/autolock-k1-extra",
        ):
            with self.subTest(wrong_target=msg):
                self.clear_log()
                self.allowed(self.hook("userprompt", {"prompt": msg}))
                self.denied(self.bash(cmd), "no matching approval")

        # Negated verbs (both alone and revoking an earlier approval)
        for msg in (
            "不要合并 PR2",
            "先别合并 PR2",
            "don't merge PR2",
            "don’t merge PR2",
            "won't merge PR2",
            "shouldn’t merge PR2 yet",
            "不用合并 PR2",
            "PR2 不用合并",
            "无需合并 PR2",
            "do not merge https://github.com/demo/repo/pull/2",
            "PR2 先别合并，等我看完",
            "不要合并 PR2，等 CI 绿了再合并",
        ):
            with self.subTest(negated=msg):
                self.clear_log()
                self.say("合并 PR2")
                self.allowed(self.bash(cmd))
                self.allowed(self.hook("userprompt", {"prompt": msg}))
                self.denied(self.bash(cmd), "hard rule 2")

        # Older than 24h
        self.clear_log()
        self.say("合并 PR2", age=90000)
        self.denied(self.bash(cmd), "hard rule 2")

        # Away mode still refuses even with fresh approval or yolo waiver
        self.clear_log()
        self.say("合并 PR2")
        (self.home / "state" / "afk.md").write_text("away\n")
        self.denied(self.bash(cmd), "no landing while away")
        (self.home / "data" / "captain.md").write_text(f"## Projects\n{self.proj} | direct-PR | on | test\n")
        self.denied(self.bash(cmd), "no landing while away")

        # Yolo waiver still works when not away and log is empty
        (self.home / "state" / "afk.md").unlink()
        self.clear_log()
        self.allowed(self.bash(cmd))


class Records(GuardBase):
    def test_captain_prompts_are_logged_but_wakes_are_not(self):
        self.lock(os.getpid())
        self.hook("userprompt", {"prompt": "merge fm/calc-add please"})
        self.hook("userprompt", {"prompt": "[fml watch] ctx_1 has no activity. Not a captain message."})
        self.hook("userprompt", {"prompt": "You have 1 orchestration message. Run orca orchestration check --run r"})
        log = (self.home / "state" / "captain-log.md").read_text().splitlines()
        self.assertEqual(len(log), 1)
        self.assertIn("merge fm/calc-add please", log[0])

    def test_codex_bash_result_is_a_string(self):
        self.lock(os.getpid())
        payload = {"tool_name": "Bash", "tool_input": {"command": "orca orchestration worker-start --json"},
                   "tool_response": '{"ok":true,"result":{"dispatchId":"ctx_a","taskId":"task_b","runId":"run_c"}}\n'}
        self.allowed(self.hook("posttool", payload))
        self.assertIn("run_c / task_b / ctx_a", (self.home / "data/backlog.md").read_text())

    def test_worker_start_is_recorded_in_the_backlog_once(self):
        self.lock(os.getpid())
        out = json.dumps({"ok": True, "result": {"runId": "run_1", "taskId": "task_2", "dispatchId": "ctx_3"}})
        payload = {"tool_name": "Bash", "tool_input": {"command": "orca orchestration worker-start --spec-file b.md --json"},
                   "tool_response": {"stdout": out, "stderr": ""}}
        self.hook("posttool", payload)
        self.hook("posttool", payload)
        text = (self.home / "data" / "backlog.md").read_text()
        self.assertEqual(len([l for l in text.splitlines() if "ctx_3" in l]), 1)
        self.assertIn("run_1 / task_2 / ctx_3", text)
        self.assertLess(text.index("ctx_3"), text.index("## Done"))
        self.assertGreater(text.index("ctx_3"), text.index("## Open work"))
        plain = {"tool_name": "Bash", "tool_input": {"command": "orca orchestration worker-start --spec-file b.md | head -4"},
                 "tool_response": {"stdout": "dispatchId=ctx_9 taskId=task_8 runId=run_7 runCreated=true state=ready\nNext: wait"}}
        self.hook("posttool", plain)
        self.assertIn("run_7 / task_8 / ctx_9", (self.home / "data" / "backlog.md").read_text())
        text = (self.home / "data" / "backlog.md").read_text()
        self.hook("posttool", {"tool_name": "Bash", "tool_input": {"command": "ls"}, "tool_response": {"stdout": out}})
        self.assertEqual((self.home / "data" / "backlog.md").read_text(), text)


class HomeWatcher(GuardBase):
    """`fml` starts one watcher per session; it finds dispatches itself and needs nothing armed."""

    def setUp(self):
        super().setUp()
        self.bin = self.t / "bin"
        self.bin.mkdir()
        self.calls = self.t / "calls.log"
        self.run_id = self.t / "run.json"
        self.workers = self.t / "workers.json"
        self.show = self.t / "show.json"
        self.run_id.write_text('{"ok":true,"result":{"runId":"run_1"}}')
        self.workers.write_text('{"ok":true,"result":{"workers":[{"dispatchId":"ctx_abc","state":"ready","liveness":"live"},'
                                '{"dispatchId":"ctx_old","state":"succeeded","liveness":"exited"}]}}')
        self.show.write_text('{"ok":true,"result":{"dispatchId":"ctx_abc","state":"ready","liveness":"live",'
                             '"activity":"waiting on `sleep 600`","lastActivity":"12m ago"}}')
        orca = self.bin / "orca"
        orca.write_text(
            '#!/bin/sh\n'
            'case "$1 $2" in\n'
            '  "orchestration run-current") cat "$RUN_FILE" ;;\n'
            '  "orchestration worker-list") cat "$WORKERS_FILE" ;;\n'
            '  "orchestration worker-show") cat "$SHOW_FILE" ;;\n'
            '  "terminal send") printf "%s\\n" "$*" >> "$CALLS_FILE" ;;\n'
            'esac\n'
        )
        orca.chmod(0o755)
        self.env.update(PATH=f"{self.bin}:{os.environ['PATH']}", RUN_FILE=str(self.run_id), WORKERS_FILE=str(self.workers),
                        SHOW_FILE=str(self.show), CALLS_FILE=str(self.calls), ORCA_TERMINAL_HANDLE="term_sup",
                        FML_WATCH_TICK="0.2", FML_STALL_SECS="60")
        self.lock(self.sleeper.pid)

    def tearDown(self):
        try:
            os.kill(int((self.home / "state" / "watch.pid").read_text().split()[0]), 15)
        except (OSError, ValueError, IndexError):
            pass
        super().tearDown()

    def ensure(self):
        return subprocess.run([str(FML), "ensure"], env={**self.env, "FML_SUP_PID": str(self.sleeper.pid)},
                              capture_output=True, text=True, timeout=20)

    def wait_for(self, cond, secs=10):
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.1)
        return False

    def wakes(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_wakes_on_unowned_due_items_without_exposing_content(self):
        self.run_id.write_text('{"result":{"runId":null}}')
        (self.home / "data/backlog.md").write_text("## Open work\n- [idle] private\n- [later] until=2999-01-01\n## Held for captain\n- [due] until=2000-01-01\n")
        self.ensure()
        self.assertTrue(self.wait_for(lambda: self.wakes(), 2))
        line = self.wakes()[0]
        self.assertIn("idle", line)
        self.assertIn("due", line)
        self.assertNotIn("later", line)
        self.assertNotIn("private", line)

    def test_changed_review_and_ready_task_wake_without_mail_drain(self):
        script = self.bin / "orca"
        script.write_text(script.read_text().replace('case "$1 $2" in', '''case "$1 $2" in
  "orchestration task-list") echo '{"result":{"tasks":[{"taskId":"task_ready"}]}}' ;;'''))
        gh = self.bin / "gh-axi"
        gh.write_text('#!/bin/sh\necho "merged"\n')
        gh.chmod(0o755)
        (self.home / "data/backlog.md").write_text("## Open work\n- [check1] owner: forge review=https://github.com/demo/repo/pull/1@" + "a"*40 + "\n")
        self.ensure()
        self.assertTrue(self.wait_for(lambda: self.wakes(), 3))
        self.assertIn("check1", self.wakes()[0])
        self.assertIn("task_ready", self.wakes()[0])

    def test_previously_recorded_run_survives_a_terminal_change(self):
        self.run_id.write_text('{"result":{"runId":null}}')
        (self.home / "data/backlog.md").write_text("## Open work\n- [ctx_abc] owner: run_old / task_a / ctx_abc.\n")
        self.ensure()
        self.assertTrue(self.wait_for(lambda: any("12m" in w for w in self.wakes()), 2))

    def test_wakes_the_supervisor_about_a_stalled_dispatch_nobody_armed(self):
        self.assertEqual(self.ensure().returncode, 0)
        self.assertTrue(self.wait_for(lambda: self.wakes()))
        line = self.wakes()[0]
        self.assertIn("--terminal term_sup", line)
        self.assertIn("--enter", line)
        self.assertIn("[fml watch]", line)
        self.assertIn("ctx_abc", line)
        self.assertIn("12m", line)
        self.assertNotIn("ctx_old", line)
        self.assertIn("Not a captain message", line)

    def test_reused_terminal_activity_before_dispatch_does_not_count(self):
        def observed(start, last):
            self.show.write_text(json.dumps({
                "result": {"lastActivity": "2m ago",
                           "dispatch": {"dispatchedAt": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time()-start))},
                           "projection": {"evidence": {"lastObservedAt": int((time.time()-last)*1000)}}}
            }))
        observed(1, 120)
        self.ensure()
        time.sleep(1)
        self.assertFalse(self.wakes())
        observed(120, 1)
        time.sleep(1)
        self.assertFalse(self.wakes())
        observed(120, 70)
        self.assertTrue(self.wait_for(lambda: self.wakes(), 3))

    def test_subminute_wake_gives_the_exact_orca_query(self):
        self.show.write_text('{"ok":true,"result":{"lastActivity":"42s ago"}}')
        self.env["FML_STALL_SECS"] = "36"
        self.ensure()
        self.assertTrue(self.wait_for(lambda: self.wakes()))
        self.assertIn("42s", self.wakes()[0])
        self.assertIn("orca orchestration worker-show --dispatch", self.wakes()[0])

    def test_recently_active_or_settled_workers_are_left_alone(self):
        self.show.write_text('{"ok":true,"result":{"state":"ready","liveness":"live","lastActivity":"20s ago"}}')
        self.ensure()
        time.sleep(1.5)
        self.assertEqual(self.wakes(), [])

    def test_no_run_bound_yet_means_no_wake_and_no_crash(self):
        self.run_id.write_text('{"ok":true,"result":{"runId":null}}')
        self.ensure()
        time.sleep(1.2)
        self.assertEqual(self.wakes(), [])
        self.assertTrue((self.home / "state" / "watch.pid").exists())
        self.run_id.write_text('{"ok":true,"result":{"runId":"run_1"}}')  # a worker was started: picked up with no re-arm
        self.assertTrue(self.wait_for(lambda: self.wakes()))

    def test_one_watcher_per_session_replaced_after_a_restart_and_gone_with_the_session(self):
        self.ensure()
        pf = self.home / "state" / "watch.pid"
        first = pf.read_text().split()
        self.ensure()
        self.assertEqual(pf.read_text().split(), first)  # idempotent: the backstop hook never doubles it
        os.kill(int(first[0]), 15)  # the watcher died: the Stop/SessionStart hook brings it back
        self.assertTrue(self.wait_for(lambda: not self._alive(first[0])))
        self.lock(os.getpid())  # the real ancestor of the Stop hook
        p = self.hook("stop", {})
        self.assertEqual(p.returncode, 0, p.stderr)
        again = pf.read_text().split()
        self.assertNotEqual(again[0], first[0])
        (self.home / "state/session.lock").unlink()  # ownership ends
        self.assertTrue(self.wait_for(lambda: not self._alive(again[0])))

    def test_the_backstop_does_nothing_for_a_session_without_the_lock(self):
        p = self.hook("sessionstart", {})
        self.assertEqual(p.returncode, 0)
        self.assertFalse((self.home / "state" / "watch.pid").exists())

    def test_launch_starts_the_watcher_with_the_session_pid(self):
        stub = self.t / "stub"
        stub.write_text('#!/bin/sh\nsleep 3\n')
        stub.chmod(0o755)
        (self.home / "AGENTS.md").write_text("x")
        (self.home / "state" / "session.lock").unlink()
        p = subprocess.run([str(FML), "claude"], env={**self.env, "FML_CLIENT_CMD": str(stub)}, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        wpid, spid = (self.home / "state" / "watch.pid").read_text().split()
        self.assertTrue(self.wait_for(lambda: self._alive(wpid) is False, 8))  # exits once the "session" ended
        self.assertNotEqual(spid, "")

    @staticmethod
    def _alive(pid):
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False


if __name__ == "__main__":
    unittest.main()
