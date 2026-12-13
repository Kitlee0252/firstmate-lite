"""Read-only cleanup checks on disposable Git fixtures. No Orca or forge access."""
import hashlib
import json
import os
import shutil
import time

from helpers import FML, run
from test_guard import GuardBase


class Cleanup(GuardBase):
    def setUp(self):
        super().setUp()
        self.env.update(GIT_AUTHOR_NAME="test", GIT_AUTHOR_EMAIL="t@example.org",
                        GIT_COMMITTER_NAME="test", GIT_COMMITTER_EMAIL="t@example.org")
        self.wt = self.t / "scratch"
        self.git("init", "-q", "-b", "main")
        (self.proj / "base").write_text("base")
        (self.proj / ".gitignore").write_text("ignored\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("branch", "develop")
        self.git("worktree", "add", "-qb", "topic", str(self.wt))
        (self.wt / "new").write_text("feature")
        self.git("add", "new", wt=True)
        self.git("commit", "-qm", "feature", wt=True)
        self.head = self.git("rev-parse", "HEAD", wt=True)
        self.lock(os.getpid())
        self.brief = self.home / "state/briefs/task_a.md"
        self.brief.parent.mkdir()
        self.record = dict(path=str(self.wt), branch="topic", head=self.head, instance="instance1",
                           repoId="repo1", host="local", dedicated=True)
        self.orca = self.t / "orca"
        self.orca.write_text("""#!/bin/sh
echo "$*" >> "$LOG"
case "$1 $2" in
  "worktree show") echo "$TREE" ;;
  "orchestration worker-show") echo "$WORKER" ;;
  *) exit 9 ;;
esac
""")
        self.orca.chmod(0o755)
        forge = self.t / "gh-axi"
        forge.write_text("""#!/bin/sh
echo "$*" >> "$LOG"
case "$2" in
  /repos/demo/repo/git/ref/heads/develop) echo "refs/heads/develop commit $TIP";;
  /repos/demo/repo/pulls/7) echo "$PR";;
  *) exit 10;;
esac
""")
        forge.chmod(0o755)
        self.log = self.t / "calls"
        self.log.touch()
        self.env.update(PATH=f"{self.t}:{self.env['PATH']}", ORCA_CLI_COMMAND=str(self.orca),
                        LOG=str(self.log), TIP=self.base)
        self.lock(os.getpid())
        self.tree()
        self.worker()
        self.contract()

    def git(self, *args, wt=False):
        return run(["git", "-C", self.wt if wt else self.proj, *args], env=self.env, check=True).stdout.strip()

    def tree(self, **change):
        row = dict(id=f"repo1::{self.wt}", instanceId="instance1", path=str(self.wt),
                   repoId="repo1", isMain=False)
        self.env["TREE"] = json.dumps(dict(ok=True, result=dict(worktree=row | change)))

    def worker(self, **change):
        worker = dict(dispatchId="ctx_a", taskId="task_a", runId="run_a", state="succeeded",
                      workspace=f"repo1::{self.wt}", terminalState="released")
        self.env["WORKER"] = json.dumps(dict(ok=True, result=worker | change))

    def contract(self, kind="ship", mode="local-only", **change):
        (self.home / "data/captain.md").write_text(f"## Projects\n{self.proj} | {mode} | off\n")
        self.brief.write_text(f"{kind}\n{self.proj}\nBase: develop\nDelivery: {mode}\n"
                              + ("Forge: demo/repo\n" if mode == "direct-PR" else ""))
        record = json.dumps(self.record | change)
        (self.home / "data/backlog.md").write_text(
            f"## Open work\n- [ctx_a] owner: run_a / task_a / ctx_a. cleanup={record}\n")

    def check(self, candidate=False):
        p = run([FML, "cleanup", "--check", "task_a"], env=self.env)
        self.assertEqual(p.returncode, 0 if candidate else 2, p.stdout + p.stderr)
        self.assertIn("cleanup_deferred", p.stdout + p.stderr)
        if candidate:
            self.assertIn("candidate", p.stdout)
            self.assertIn("ownership_race_unresolved", p.stdout)
        self.denied(self.bash(f"orca worktree rm --worktree path:{self.wt}"))
        self.assertNotRegex(self.log.read_text(), r"worktree rm|--force|worker-release|cleanup run")
        self.assertTrue(self.wt.is_dir())
        self.assertEqual(self.git("rev-parse", "refs/heads/topic"), self.git("rev-parse", "HEAD", wt=True))

    def test_t2a_identity_primary_shared_and_missing(self):
        self.git("branch", "-f", "develop", self.head)
        for change in (dict(path=str(self.proj)), dict(path="current"), dict(dedicated=False),
                       dict(host="remote"), dict(instance="other"), dict(repoId="other")):
            self.contract(**change)
            self.check()
        self.contract()
        self.worker(taskId="another")
        self.check()
        self.worker()
        self.brief.unlink()
        self.check()

    def test_t2b_dirty_untracked_ignored_and_submodule(self):
        self.git("branch", "-f", "develop", self.head)
        for name in ("base", "untracked", "ignored"):
            path = self.wt / name
            path.write_text("keep")
            self.check()
            self.assertEqual(path.read_text(), "keep")
            if name == "base":
                path.write_text("base")
            else:
                path.unlink()
        sub = self.t / "sub"
        self.git("clone", "-q", str(self.proj), str(sub))
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "mod", wt=True)
        self.git("commit", "-qm", "module", wt=True)
        head = self.git("rev-parse", "HEAD", wt=True)
        self.git("branch", "-f", "develop", head)
        self.contract(head=head)
        self.check(True)
        (self.wt / "mod/base").write_text("dirty")
        self.check()

    def remote(self):
        self.git("remote", "add", "origin", "https://github.com/demo/repo.git")
        self.contract(mode="direct-PR")

    def test_t2c_unpushed_feature_self_mirror_and_fork(self):
        self.remote()
        self.check()
        for name in ("origin/topic", "fork/develop", "no-mistakes/develop"):
            self.git("update-ref", f"refs/remotes/{name}", self.head)
            self.check()
        self.env["TIP"] = self.head
        for url in (str(self.proj), "https://github.com/fork/repo.git"):
            self.git("remote", "set-url", "origin", url)
            self.check()

    def test_t2d_e_only_contracted_local_base(self):
        self.git("merge", "--ff-only", "topic")
        self.check()
        self.git("branch", "-f", "develop", self.head)
        self.check(True)
        self.denied(self.bash(f"rm -rf '{self.wt}'"))
        self.denied(self.bash(f"git worktree remove '{self.wt}'"))
        for target in (self.t, f"{self.t}/scr*", f"{self.wt}/new", f"{self.wt}/*"):
            for verb in ("rm -rf", "rmdir", "mv"):
                self.denied(self.bash(f"{verb} {target} /tmp/elsewhere" if verb == "mv" else f"{verb} {target}"))
        self.allowed(self.bash(f"rm -f {self.t}/calls*"))
        for target in (f"{self.t}/{{scratch,other}}", f"{self.t}/{{..,x}}/y", '"$WT"', '"$WT/new"',
                       "`echo scratch`", f"{self.home}/data/$X"):
            self.denied(self.bash(f"WT={self.wt}; rm -rf {target}"), "hard rule 3")
        self.allowed(self.bash(f"rm -f {self.t}/calls{{,.bak}}"))
        broken = self.env | dict(GIT_DIR=str(self.t / "missing"))
        payload = {"tool_name": "Bash", "tool_input": {"command": f"rm -rf {self.t}/other"}, "cwd": str(self.home)}
        self.denied(self.hook("pretool", payload, env=broken), "inventory unavailable")
        self.git("checkout", "--detach", "-q", wt=True)
        self.check()

    def test_rm_inventory_read_once_per_command_and_time_bounded(self):
        projects = [self.proj]
        for name in ("p2", "p3"):
            proj = self.t / name
            run(["git", "init", "-q", "-b", "main", str(proj)], env=self.env, check=True)
            run(["git", "-C", str(proj), "commit", "-q", "--allow-empty", "-m", "x"], env=self.env, check=True)
            run(["git", "-C", str(proj), "worktree", "add", "-qb", "topic", str(self.t / f"{name}-wt")],
                env=self.env, check=True)
            projects.append(proj)
        (self.home / "data/captain.md").write_text(
            "## Projects\n" + "".join(f"{p} | local-only | off\n" for p in projects))
        shim, calls = self.t / "shim", self.t / "gitcalls"
        shim.mkdir()
        (shim / "git").write_text(f"""#!/bin/sh
case "$*" in *"worktree list"*) echo x >> "{calls}"; [ -n "$SLOW" ] && exec sleep "$SLOW";; esac
exec "{shutil.which('git')}" "$@"
""")
        (shim / "git").chmod(0o755)
        self.env["PATH"] = f"{shim}:{self.env['PATH']}"
        safe = " ".join(str(self.t / n) for n in ("a", "b", "c"))
        self.allowed(self.bash(f"rm -rf {safe}; rmdir {self.t}/d; sh -c 'mv {self.t}/e {self.t}/f'"))
        self.assertEqual(calls.read_text().count("x"), 3)
        self.denied(self.bash(f"rm -rf {safe} {self.t}/p3-wt/src"), "hard rule 3")
        self.env["SLOW"] = "5"
        start = time.monotonic()
        self.denied(self.bash(f"rm -rf {safe}"), "inventory unavailable")
        self.assertLess(time.monotonic() - start, 7)

    def test_t2f_live_target_not_tracking_ref(self):
        self.remote()
        self.git("update-ref", "refs/remotes/origin/develop", self.head)
        self.check()
        self.env["TIP"] = "bad"
        self.check()
        self.env["TIP"] = self.head
        self.check(True)
        self.assertIn("/repos/demo/repo/git/ref/heads/develop", self.log.read_text())

    def test_t2g_h_exact_squash_and_rebase_only(self):
        self.remote()
        self.git("remote", "set-url", "origin", "git@github.com:demo/repo.git")
        self.git("switch", "develop")
        self.git("merge", "--squash", "topic")
        self.git("commit", "-qm", "squash")
        merge = self.git("rev-parse", "HEAD")
        self.env["TIP"] = merge
        self.contract(mode="direct-PR", pr=7)
        fields = ["demo/repo", "7", "develop", "topic", self.head, "true", merge]
        self.env["PR"] = " ".join(fields)
        self.check(True)
        for i, wrong in enumerate(["demo/fork", "8", "main", "topic2", self.base, "false", self.head]):
            self.env["PR"] = " ".join(fields[:i] + [wrong] + fields[i+1:])
            self.check()
        for bad in ("", "malformed", self.head):
            self.env["PR"] = bad
            self.check()
        self.env["PR"] = " ".join(fields)
        self.git("commit", "--allow-empty", "-qm", "followup", wt=True)
        self.contract(mode="direct-PR", pr=7, head=self.git("rev-parse", "HEAD", wt=True))
        self.check()

    def test_t2i_scout_archive_and_attachments(self):
        folder = self.home / "data/reports/task_a"
        folder.mkdir(parents=True)
        report = folder / "report.md"
        report.write_text("see evidence.txt")
        attachment = folder / "evidence.txt"
        def entry(data):
            return [len(data), hashlib.sha256(data).hexdigest()]
        files = {"report.md": entry(report.read_bytes()), "evidence.txt": entry(b"proof")}
        self.git("branch", "-f", "develop", self.head)
        self.contract("scout", files=files, pendingOwners=[], archived=True)
        self.check()
        attachment.symlink_to(self.t / "external")
        (self.t / "external").write_text("proof")
        self.check()
        attachment.unlink()
        attachment.write_text("proof")
        self.check(True)
        self.contract("scout", files=files, pendingOwners=[""], archived=True)
        self.check()
        self.contract("scout", files=files, pendingOwners=[], archived=True, dedicated=False)
        self.check()

    def test_t2j_k_l_m_release_uncertainty_reuse_hook_and_timeout(self):
        self.git("branch", "-f", "develop", self.head)
        for change in (dict(state="lost"), dict(state="unknown"), dict(state="ready"),
                       dict(terminalState="reclaimable"), dict(terminalState="release_unknown"),
                       dict(terminalState="release_pending"), dict(handedOnTo="ctx_b")):
            self.worker(**change)
            self.check()
        self.worker()
        self.tree(instanceId="new")
        self.check()
        self.tree()
        self.check(True)
        self.allowed(self.bash("orca orchestration worker-release --dispatch ctx_a"))
        for extra in ("--force", "--run-hooks", "--delete-branch", "--allow-failed-archive-hook"):
            self.denied(self.bash("orca worktree rm --worktree path:/x " + extra))
        self.env["TREE"] = '{"ok":false,"error":{"code":"listSessions_timeout"}}'
        self.log.write_text("")
        self.check()
        self.assertEqual(self.log.read_text().count("worktree show"), 1)
        self.tree()
        self.worker(liveness="live", terminalState="released")
        self.check()

    def test_unlisted_report_reference_blocks_archive(self):
        self.git("branch", "-f", "develop", self.head)
        folder = self.home / "data/reports/task_a"
        folder.mkdir(parents=True)
        text = b"[proof](missing.txt)"
        (folder / "report.md").write_bytes(text)
        self.contract("scout", files={"report.md": [len(text), hashlib.sha256(text).hexdigest()]},
                      pendingOwners=[], archived=True)
        self.check()
