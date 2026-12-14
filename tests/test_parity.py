"""Public, offline probes for the boundaries Orca does not own."""
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

from helpers import FML, run
from test_guard import GuardBase


class Parity(GuardBase):
    def fml(self, *args, ok=True):
        p = run([FML, *args], env=self.env, cwd=self.home)
        self.assertEqual(p.returncode == 0, ok, p.stderr + p.stdout)
        return p.stdout

    def test_busy_capture_survives_restart_and_requires_a_locked_reply(self):
        key = self.fml("inbox", "note", "SECRET_NOTE\nsecond line").strip()
        self.assertIn(key, self.fml("context"))
        self.assertNotIn("SECRET_NOTE", self.fml("context"))
        self.assertIn("second line", self.fml("inbox", "list"))
        self.fml("inbox", "reply", key, "saved", ok=False)
        self.lock(os.getpid())
        self.fml("inbox", "reply", "../quiet", "bad", ok=False)
        self.fml("inbox", "reply", key, "saved")
        self.assertNotIn(key, self.fml("inbox", "list"))
        self.assertIn("saved", self.fml("inbox", "receipts"))
        self.fml("inbox", "reply", key, "overwrite", ok=False)

    def test_inbox_reply_options_preserve_pending_and_literal_text(self):
        self.lock(os.getpid())
        key = self.fml("inbox", "note", "question").strip()
        for args in (["--help"], ["-h"], ["--invalid"], ["--"], ["-", "extra"], [" "], []):
            self.fml("inbox", "reply", key, *args, ok=False)
            self.assertIn(key, self.fml("inbox", "list"))
        self.fml("inbox", "reply", key, "--", "--help", "literal")
        self.assertIn("--help literal", self.fml("inbox", "receipts"))
        key = self.fml("inbox", "note", "question").strip()
        self.fml("inbox", "reply", "--", key, "-")
        self.assertIn(key + " -\n", self.fml("inbox", "receipts"))
        key = self.fml("inbox", "note", "question").strip()
        p = subprocess.run([FML, "inbox", "reply", key, "-"], input="a\nb\n", text=True,
                           env=self.env, cwd=self.home, capture_output=True, timeout=5)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(key + " a\nb\n\n", self.fml("inbox", "receipts"))

    def test_ship_policy_defaults_and_explicit_overrides(self):
        self.lock(os.getpid())
        prefs = self.home / "data/captain.md"
        prefs.write_text(f"## Projects\n{self.proj}\n")

        def ship(mode, surface="", verb="worker-start --spec"):
            brief = f"ship\n{self.proj}\nDelivery: {mode}\n{surface}\nNever address the captain."
            return self.bash(f"orca orchestration {verb} '{brief}'")

        self.denied(self.bash("orca orchestration send --subject promote --body 'direct-PR'"))
        self.denied(ship("local-only"))
        run(["git", "-C", self.proj, "init", "-q"], env=self.env, check=True)
        self.allowed(ship("local-only"))
        self.denied(ship("direct-PR", "Surface: internal-only"))
        run(["git", "-C", self.proj, "remote", "add", "origin", "https://github.com/demo/repo"],
            env=self.env, check=True)
        self.denied(ship("local-only"))
        for policy in ("", "no-mistakes-prod-only"):
            prefs.write_text(f"## Projects\n{self.proj} | {policy} | off\n")
            self.allowed(ship("direct-PR", "Surface: internal-only"))
            self.denied(ship("no-mistakes", "Surface: internal-only"))
            self.denied(ship("no-mistakes-prod-only"))
            self.denied(ship("no-mistakes\nDelivery: direct-PR"))
            for surface in ("", "tools/internal-only.py", "Surface: mixed", "Surface: uncertain",
                            "Surface: product-facing", "Surface: internal-only\nSurface: mixed"):
                self.allowed(ship("no-mistakes", surface))
                self.denied(ship("direct-PR", surface))
            self.denied(ship("direct-PR", "Surface: mixed", "send --subject promote --body"))
        for mode in ("local-only", "no-mistakes", "direct-PR"):
            prefs.write_text(f"## Projects\n{self.proj} | {mode}\n")
            self.allowed(ship(mode, "Surface: internal-only"))
        prefs.write_text(f"## Projects\n{self.proj} | typo\n")
        self.denied(ship("no-mistakes"))

    def test_rehold_dated_release_and_close(self):
        self.fml("hold", "key", "choose", ok=False)
        self.lock(os.getpid())
        self.fml("hold", "key", "choose", "--until", "2030-02-31", ok=False)
        self.fml("hold", "key", "choose", "--until", "2999-01-01")
        ctx_deferred = self.fml("context")
        self.assertIn("held_deferred=1", ctx_deferred)
        self.assertNotIn("held_due: key", ctx_deferred)
        self.fml("hold", "key", "choose", "--until", "2001-01-01")
        self.assertIn("held_due: key", self.fml("context"))
        self.fml("answer", "other", "yes", ok=False)
        self.fml("answer", "key", "reconcile", ok=False)
        self.fml("answer", "key", "A only", "--release")
        self.assertIn("open: key", self.fml("context"))
        self.assertIn("A only", (self.home / "data/backlog.md").read_text().split("## Open work")[1])
        self.fml("answer", "key", "again", ok=False)
        self.fml("hold", "key", "finish?")
        self.fml("answer", "key", "yes")
        ctx_done = self.fml("context")
        self.assertNotIn("held_due: key", ctx_done)
        self.assertNotIn("open: key", ctx_done)
        self.assertIn("A only", (self.home / "data/backlog.md").read_text())

    def test_parallel_receipts_and_retry(self):
        self.lock(os.getpid())
        def record(n):
            return self.hook("posttool", {"tool_input": {"command": "orca orchestration worker-start --json"},
                "tool_response": json.dumps({"result": dict(runId="run_a", taskId="task_b", dispatchId=f"ctx_{n}")})})
        with ThreadPoolExecutor(6) as pool:
            for p in pool.map(record, [10, 1, 1, 2, 3, 4, 5, 6]):
                self.allowed(p)
        self.assertEqual((self.home / "data/backlog.md").read_text().count("auto-recorded"), 7)
        self.assertIn("open=7", self.fml("context"))

    def test_lockless_steering_and_protected_records(self):
        for cmd in ("orca agent send agent hi", "orca agent launch --agent claude",
                    "orca orchestration check", "orca automations run id",
                    "orca workspace cleanup run", "orca account select --agent codex --account system",
                    "orca orchestration coordinator-start --spec hi"):
            self.denied(self.bash(cmd), "supervisor lock")
        self.allowed(self.bash("orca orchestration check --peek"))
        self.lock(os.getpid())
        for cmd in ("git -C relative branch new", "git -c color.ui=no push", "git fetch", "git branch -D foo -v",
                    "orca workspace cleanup run", "echo fake >> state/watch.pid", "rm state/session.lock"):
            self.denied(self.bash(cmd))
        self.denied(self.tool("Edit", self.home / "state/session.lock"))

    def test_read_only_session_cannot_change_records_or_invent_approval(self):
        self.lock(self.sleeper.pid)
        self.denied(self.tool("Write", self.home / "data/captain.md"))
        self.denied(self.bash("echo on > state/quiet"))
        self.denied(self.bash("fml hold call pretend"))
        self.hook("userprompt", {"prompt": "merge fm/job"})
        self.assertFalse((self.home / "state/captain-log.md").exists())
        self.hook("posttool", {"tool_input": {"command": "orca orchestration worker-start --json"},
                               "tool_response": "dispatchId=ctx_fake"})
        self.assertNotIn("ctx_fake", (self.home / "data/backlog.md").read_text())

    def test_incomplete_ship_and_stdin_cannot_skip_the_gate(self):
        self.lock(os.getpid())
        for spec in ("--spec-file -", "--spec 'ship'", "--spec='Land fm/x'", "--spec-file missing"):
            self.denied(self.bash("orca orchestration worker-start --agent codex " + spec))
        self.denied(self.bash("orca orchestration send --to dispatch:ctx_a --body 'Land fm/x; now'"))
        self.denied(self.bash("orca orchestration worker-start --agent codex --spec 'Ship\nno edits'"))
        self.denied(self.bash("orca orchestration worker-start --agent codex --spec 'ship\n"
                              f"{self.proj}\ndirect-PR\nNever address the captain.'"))

    def test_context_limits_open_work_and_retains_decisions(self):
        (self.home / "data/backlog.md").write_text("## Open work\n" + "- [x] much work\n" * 2500 +
                                                   "## Held for captain\n- [d] critical\n")
        before = (self.home / "data/backlog.md").read_bytes()
        text = self.fml("context")
        self.assertLess(len(text.encode()), 3600)
        self.assertIn("held_due: d", text)
        self.assertIn("open=2500", text)
        self.assertIn("+2494 more", text)
        self.assertIn("recovery_required=yes", text)
        self.assertEqual((self.home / "data/backlog.md").read_bytes(), before)

    def test_route_and_brief_requirements(self):
        with (self.home / "data/captain.md").open("a") as f:
            f.write("\n## Dispatch\nship | codex | model-x | high\n## Brief include\nAlways test.\n")
        self.lock(os.getpid())
        brief = self.home / "state/brief"
        start = f"orca orchestration worker-start --agent codex --spec-file {brief}"
        brief.write_text(f"ship\n{self.proj}\nlocal-only\nNever address the captain.\n")
        self.denied(self.bash(start), "Always test")
        brief.write_text(brief.read_text() + "Always test.\n")
        self.denied(self.bash(start), "model-x")
        self.allowed(self.bash(start + " --model model-x --effort high"))
        brief.write_text(f"  ship\n{self.proj}\nlocal-only\nNever address the captain.\nAlways test.\n")
        self.denied(self.bash(start), "model-x")
        self.allowed(self.bash(start + " --model model-x --effort high"))

    def test_steering_send_that_starts_with_ship_is_not_a_brief(self):
        self.lock(os.getpid())
        steer = "orca orchestration send --to dispatch:ctx_a --body 'Ship only the parser fix; drop the CLI change.'"
        self.allowed(self.bash(steer))
        self.denied(self.bash(steer.replace("send", "send --subject promote")), "ship brief")

    def test_local_landing_requires_exact_head_present_captain_and_durable_proof(self):
        def git(*args):
            return run(["git", "-C", self.proj, "-c", "user.name=test", "-c", "user.email=t@example.org", *args],
                       env=self.env, check=True).stdout.strip()
        git("init", "-q", "-b", "main")
        git("commit", "--allow-empty", "-m", "base")
        git("switch", "-c", "fm/job")
        git("commit", "--allow-empty", "-m", "change")
        sha = git("rev-parse", "HEAD")
        git("switch", "main")
        self.lock(os.getpid())
        args = [self.proj, "main", "fm/job", sha]
        (self.home / "data/captain.md").write_text(f"## Projects\n{self.proj}\n")
        self.fml("verify", "ready", *args)
        self.fml("verify", "landed", *args, ok=False)
        cmd = f"orca orchestration send --to dispatch:ctx_a --body 'Land {self.proj} main fm/job {sha}'"
        self.allowed(self.bash(cmd))
        (self.home / "state/afk.md").write_text("away\n")
        self.denied(self.bash(cmd), "local-only")
        (self.home / "state/afk.md").unlink()
        (self.proj / "dirty").touch()
        self.denied(self.bash(cmd), "dirty")
        (self.proj / "dirty").unlink()
        self.denied(self.bash(cmd.replace(sha, "1" * 40)))
        git("merge", "--ff-only", sha)
        self.fml("verify", "landed", *args)

    def test_github_review_proof(self):
        run(["git", "-C", self.proj, "init", "-q"], env=self.env, check=True)
        run(["git", "-C", self.proj, "remote", "add", "origin", "git@github.com:demo/repo.git"], env=self.env, check=True)
        gh = self.t / "gh-axi"
        gh.write_text('#!/bin/sh\nif [ "$1" = api ]; then echo "$PR"; else exit "$CHECKS"; fi\n')
        gh.chmod(0o755)
        (self.home / "data/captain.md").write_text(f"## Projects\n{self.proj} | direct-PR | on\n")
        sha = "a" * 40
        args = [self.proj, "main", "topic", sha, "https://github.com/demo/repo/pull/1"]
        self.env.update(PATH=f"{self.t}:{self.env['PATH']}", PR=f"{sha} main topic open", CHECKS="8")
        self.fml("verify", "ready", *args, ok=False)
        self.env.update(CHECKS="0")
        self.fml("verify", "ready", *args)
        self.fml("verify", "ready", *args[:-1], args[-1].replace("demo","other"), ok=False)
        self.lock(os.getpid())
        for policy in ("no-mistakes-prod-only", ""):
            (self.home / "data/captain.md").write_text(f"## Projects\n{self.proj} | {policy}\n")
            self.fml("verify", "ready", *args)
            self.fml("verify", "ready", *args[:-1], ok=False)
            cmd = f"orca orchestration send --to dispatch:ctx_a --body 'Land {self.proj} main topic {sha} {args[-1]}'"
            self.allowed(self.bash(cmd))
        self.env.update(PR=f"{sha} main changed open")
        self.fml("verify", "ready", *args, ok=False)
        self.denied(self.bash(cmd), "mismatch")
        self.env.update(PR=f"{sha} main topic merged")
        self.fml("verify", "landed", *args)
