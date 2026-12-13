"""Run the installed hook commands under disposable, long-lived harness parents."""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import FML, INSTALL, clean_env, run

# Offline CI applies the two relevant Seatbelt denials to a real process tree.
SEATBELT = ["/usr/bin/sandbox-exec", "-p",
            '(version 1)(allow default)(deny signal)(deny process-exec (literal "/bin/ps"))']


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

    def start(self, client, *args, cwd=None, helper=False, tool=None):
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
            if [ "$done" = run ]; then sh -c "$TOOL"; fi
        """
        if helper:
            args = (script,)
            script = ('"$0" -c \'export CLAUDE_CODE_SESSION_ID=test CLAUDE_PID=$$; echo "model=$$"; eval "$1"\' '
                      '"$0" "$1"; exit')
        argv = [self.root / client, *args] if client == "codex" else [self.root / client, "-c", script, self.root / client, *args]
        proc = subprocess.Popen(argv, cwd=cwd or self.home, text=True, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=dict(self.env, START="\n".join(commands), PRETOOL=pretool, PAYLOAD=payload,
                                         STUB_SCRIPT=script, TOOL=shlex.join(tool or [])))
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

    @unittest.skipUnless(sys.platform == "darwin", "Seatbelt is macOS-specific")
    def test_autolocked_session_in_seatbelt_can_use_context_and_records(self):
        tool = ["env", "CODEX_SANDBOX=seatbelt", *SEATBELT, "sh", "-ec", """
            if /bin/ps -p "$PPID" 2>/dev/null || kill -0 "$PPID" 2>/dev/null; then exit 10; fi
            fml context
            fml lock status
            fml hold decision choose
            fml answer decision yes
            key=$(fml inbox note question)
            fml inbox reply "$key" confirmed
            printf '%s' '{"prompt":"owner message"}' | fml hook userprompt
        """]
        proc = self.start("codex", "--no-daemon", tool=tool)
        self.check_session(proc, True)
        output, _ = proc.communicate("run\n", timeout=15)
        self.assertEqual(proc.returncode, 0, output)
        self.assertIn(f"SESSION: holds the supervisor lock (pid {proc.pid})", output)
        self.assertIn(f"locked: {proc.pid} codex ", output)
        self.assertIn('answer: "yes"', (self.home / "data/backlog.md").read_text())
        self.assertIn("owner message", (self.home / "state/captain-log.md").read_text())
        self.assertIn("confirmed", run([FML, "inbox", "receipts"], env=self.env).stdout)

    @unittest.skipUnless(sys.platform == "darwin", "Seatbelt is macOS-specific")
    def test_codex_launcher_owns_records_in_seatbelt(self):
        tool = ["env", "CODEX_SANDBOX=seatbelt", *SEATBELT, "sh", "-ec",
                "fml context && fml hold launched choose"]
        env = dict(self.env, FML_CLIENT_CMD=str(self.root / "codex"), STUB_SCRIPT=shlex.join(tool))
        result = run([FML, "codex"], env=env, check=True)
        self.assertIn("SESSION: holds the supervisor lock", result.stdout)
        self.assertIn("[launched] choose", (self.home / "data/backlog.md").read_text())

    def test_foreign_process_cannot_replay_the_lock_or_invent_ownership(self):
        owner = self.start("codex", "--no-daemon")
        self.check_session(owner, True)
        key = run([FML, "inbox", "note", "question"], env=self.env, check=True).stdout.strip()
        book = self.home / "data/backlog.md"
        before = book.read_bytes()
        env = dict(self.env, CODEX_SANDBOX="seatbelt", FML_CODEX_LOCK=self.lock.read_text().strip(),
                   FML_HOLDS_LOCK="1", FML_SUP_PID=str(owner.pid))
        guard = [sys.executable, "-I", FML.parent / "fml-guard.py"]
        sandbox = SEATBELT if sys.platform == "darwin" else []
        for prefix in ([FML], guard):
            for args in (["hold", "fake", "choose"], ["inbox", "reply", key, "fake"]):
                with self.subTest(prefix=prefix, args=args):
                    result = run([*sandbox, *prefix, *args], env=env, cwd=self.home)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("supervisor lock", result.stderr)
        self.assertEqual(book.read_bytes(), before)
        self.assertIn(key, run([FML, "inbox", "list"], env=env).stdout)
        self.assertIn("SESSION: READ-ONLY", run([*sandbox, FML, "context"], env=env).stdout)
        self.finish(owner)
        self.assertIn("SESSION: READ-ONLY", run([*sandbox, FML, "context"], env=env).stdout)
        self.assertNotEqual(run([*sandbox, FML, "hold", "fake", "stale"], env=env).returncode, 0)
