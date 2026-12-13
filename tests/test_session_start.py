"""Run the installed hook commands under disposable, long-lived harness parents."""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import FML, INSTALL, clean_env, run


class SessionStart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.lock = self.home / "state/session.lock"
        self.env = clean_env(HOME=self.root, FML_HOME=self.home,
                             PATH=f"{self.root}/.local/bin:{os.environ['PATH']}")
        run([INSTALL, "--home", self.home], env=self.env, check=True)
        for client in ("claude", "agy"):
            (self.root / client).symlink_to("/bin/bash")
        # Like node running codex.js: the interpreter's argv carries only Codex's own args.
        (self.root / "codex").write_text('#!/bin/bash\neval "$STUB_SCRIPT"\n')
        (self.root / "codex").chmod(0o755)

    def start(self, client, *args, cwd=None, helper=False):
        config = ".codex/hooks.json" if client == "codex" else ".claude/settings.json"
        hooks = json.loads((self.home / config).read_text())["hooks"]
        commands = [h["command"] for h in hooks["SessionStart"][0]["hooks"]]
        pretool = hooks["PreToolUse"][0]["hooks"][0]["command"]
        payload = json.dumps({"tool_name": "Bash", "tool_input": {
            "command": "orca orchestration worker-start --spec scout --worktree current"}})
        # Only pass the dispatch to PreToolUse. The test never invokes Orca.
        script = """
            printf '%s' '{"hook_event_name":"SessionStart","source":"startup"}' | sh -c "$START"
            printf '%s' "$PAYLOAD" | sh -c "$PRETOOL"
            echo "guard=$?"
            read -r done
        """
        if helper:
            args = (script,)
            script = ('"$0" -c \'export CLAUDE_CODE_SESSION_ID=test CLAUDE_PID=$$; echo "model=$$"; eval "$1"\' '
                      '"$0" "$1"; exit')
        argv = [self.root / client, *args] if client == "codex" else [self.root / client, "-c", script, self.root / client, *args]
        proc = subprocess.Popen(argv, cwd=cwd or self.home, text=True, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=dict(self.env, START="\n".join(commands), PRETOOL=pretool, PAYLOAD=payload,
                                         STUB_SCRIPT=script))
        self.addCleanup(self.finish, proc)
        return proc

    def finish(self, proc):
        if proc.poll() is None:
            proc.communicate("\n", timeout=10)

    def result(self, proc):
        lines = []
        for line in proc.stdout:
            lines.append(line)
            if line.startswith("guard="):
                break
        return "".join(lines)

    def check_session(self, proc, owns):
        output = self.result(proc)
        if owns:
            self.assertIn(f"SESSION: holds the supervisor lock (pid {proc.pid})", output)
            self.assertIn("guard=0", output)
        else:
            self.assertIn("SESSION: READ-ONLY", output)
            self.assertIn("does not hold the supervisor lock", output)
            self.assertIn("guard=2", output)
        return output

    def test_plain_claude_owns_until_exit_then_codex_can_reclaim(self):
        first = self.start("claude")
        self.check_session(first, True)
        stamp = self.lock.read_bytes()
        self.assertEqual(stamp.split()[:2], [str(first.pid).encode(), b"claude"])
        self.check_session(self.start("codex"), False)
        self.assertEqual(self.lock.read_bytes(), stamp)
        self.assertEqual(run([FML, "claude"], env=self.env | {"FML_CLIENT_CMD": "true"}).returncode, 75)
        self.finish(first)
        self.assertIn("unlocked", run([FML, "lock", "status"], env=self.env).stdout)
        next_session = self.start("codex")
        self.check_session(next_session, True)
        self.assertEqual(self.lock.read_text().split()[:2], [str(next_session.pid), "codex"])

    def test_concurrent_starts_elect_one_owner(self):
        first, second = self.start("claude"), self.start("codex", "--no-daemon")
        outputs = self.result(first) + self.result(second)
        self.assertEqual(outputs.count("guard=0"), 1)
        self.assertEqual(outputs.count("guard=2"), 1)
        owner = int(self.lock.read_text().split()[0])
        self.assertIn(owner, (first.pid, second.pid))
        self.assertIn(f"SESSION: holds the supervisor lock (pid {owner})", outputs)
        self.assertIn("SESSION: READ-ONLY", outputs)

    def test_claude_helper_keeps_model_loop_as_owner(self):
        # Firstmate: a trusted CLAUDE_PID inside a contiguous Claude chain names the session,
        # not the outermost Claude wrapper.
        proc = self.start("claude", helper=True)
        output = self.result(proc)
        model = int(re.search(r"model=(\d+)", output).group(1))
        self.assertNotEqual(model, proc.pid)
        self.assertIn(f"SESSION: holds the supervisor lock (pid {model})", output)
        self.assertIn("guard=0", output)
        self.assertEqual(self.lock.read_text().split()[:2], [str(model), "claude"])

    def test_invalid_lock_record_refuses_consistently(self):
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text("")
        output = self.check_session(self.start("claude"), False)
        self.assertIn("invalid session lock record", output)
        status = run([FML, "lock", "status"], env=self.env)
        self.assertNotEqual(status.returncode, 0)
        self.assertIn("invalid session lock record", status.stdout)
        launch = run([FML, "claude"], env=self.env | {"FML_CLIENT_CMD": "true"})
        self.assertEqual(launch.returncode, 75)
        self.assertIn("invalid session lock record", launch.stderr)
        self.assertEqual(self.lock.read_text(), "")

    def test_non_regular_lock_refuses_the_session(self):
        self.lock.mkdir(parents=True)
        output = self.check_session(self.start("claude"), False)
        self.assertIn("not a regular file", output)
        self.assertTrue(self.lock.is_dir())

    def test_shared_codex_server_cannot_become_the_supervisor(self):
        for args in (("app-server",), ("--managed-daemon",), ("-c", "x=y", "app-server"), ("--yolo", "daemon")):
            with self.subTest(args=args):
                output = self.check_session(self.start("codex", *args), False)
                self.assertIn("--no-daemon", output)
                self.assertFalse(self.lock.exists())

    def test_server_words_in_a_codex_prompt_still_claim(self):
        for prompt in ("restart the app-server daemon --managed-daemon", "restart daemon now"):
            with self.subTest(prompt=prompt):
                self.lock.unlink(missing_ok=True)
                proc = self.start("codex", "--no-daemon", prompt)
                self.check_session(proc, True)
                self.assertEqual(self.lock.read_text().split()[:2], [str(proc.pid), "codex"])
                self.finish(proc)

    def test_outside_home_and_unsupported_client_never_claim(self):
        self.check_session(self.start("claude", cwd=self.root), False)
        self.check_session(self.start("agy"), False)
        self.assertFalse(self.lock.exists())
