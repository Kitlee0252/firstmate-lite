"""Offline CLI contracts, owner and external-mode regressions."""
import json
import os
import subprocess
import sys
import concurrent.futures
from unittest.mock import patch
import runpy

from helpers import FML, INSTALL, run
from test_guard import GuardBase


class Runtime(GuardBase):
    def setUp(self):
        super().setUp()
        self.env.pop("ORCA_TERMINAL_HANDLE")
        self.bin = self.t / "cli bin"
        self.bin.mkdir()
        self.trace = self.t / "log"
        self.cli = self.bin / "pinned path"
        self.cli.write_text("""#!/bin/sh
echo "$0 $*" >> "$LOG"
case "$1 $2" in
  "status --json") echo '{"ok":true,"result":{"runtime":{"reachable":true}}}' ;;
  "terminal show") echo "$TERMINAL" ;;
  "orchestration run-current") echo '{"ok":true,"result":{"runId":"run_a"}}' ;;
  "orchestration task-list") echo '{"ok":true,"result":{"tasks":[]}}' ;;
  "orchestration worker-list")
    case "$*" in *--cursor*) exit 3;; esac
    if [ "$SLOW" = 1 ]; then exec sleep 5; fi
    echo "$PAGE"; exit "$RC";;
  *) exit 99 ;;
esac
""")
        self.cli.chmod(0o700)
        for prog in ("orca", "orca-ide", "orca-dev"):
            path = self.bin / prog
            path.write_bytes(self.cli.read_bytes())
            path.chmod(0o700)
        self.env.update(PATH=f"{self.bin}:{self.env['PATH']}", LOG=str(self.trace),
                        PAGE='{"ok":true,"result":{"workers":[]}}', RC="0", FML_QUERY_TIMEOUT="2")
        (self.home / "AGENTS.md").write_text("test")
        (self.home / "data/backlog.md").write_text("## Open work\n- [item] owner: run_a / task_a / ctx_a.\n")
        self.lockfile = self.home / "state/session.lock"

    def status(self, **env):
        p = run([FML, "status"], env=self.env | env)
        self.assertNotIn("PRIVATE", p.stdout + p.stderr)
        return p.stdout

    def test_selection_and_session_pin(self):
        for env, name in (({}, "orca-ide" if sys.platform == "linux" else "orca"),
                          ({"ORCA_TERMINAL_HANDLE": "term_x"}, "orca"),
                          ({"ORCA_DEV_REPO_ROOT": "/dev/root"}, "orca-dev"),
                          ({"ORCA_DEV_REPO_ROOT": "x", "ORCA_CLI_COMMAND": str(self.cli)}, self.cli.name)):
            self.trace.write_text("")
            self.status(**env)
            calls = self.trace.read_text().splitlines()
            self.assertTrue(calls)
            self.assertTrue(all(line.startswith(str(self.bin / name) + " ") for line in calls), calls)
        stub = self.t / "client"
        stub.write_text('#!/bin/sh\necho "$ORCA_CLI_COMMAND"\n')
        stub.chmod(0o700)
        alias = self.t / "link"
        alias.symlink_to(self.cli)
        p = run([FML, "claude"], env=self.env | dict(ORCA_CLI_COMMAND=str(alias), FML_CLIENT_CMD=str(stub)))
        self.assertEqual(p.stdout.strip(), str(self.cli))
        self.trace.write_text("")
        self.cli.chmod(0o600)
        for selected in (str(self.cli), "missing-private-cli", "orca --json"):
            self.assertIn("unavailable", self.status(ORCA_CLI_COMMAND=selected))
        self.assertEqual(self.trace.read_text(), "")

    def test_tristate_pagination_and_redaction(self):
        self.assertIn("workers=0", self.status())
        row = '{"dispatchId":"ctx_1","state":"ready","liveness":"live"}'
        page = '{"ok":true,"result":{"workers":[' + row + ']}}'
        self.assertIn("workers=1", self.status(PAGE=page))
        for env, reason in [
                (dict(RC="9"), "exit"), (dict(SLOW="1"), "timeout"),
                (dict(PAGE='{"ok":false,"error":{"message":"PRIVATE"}}'), "envelope"),
                (dict(PAGE="PRIVATE"), "malformed"),
                (dict(PAGE='{"ok":true,"result":{}}'), "schema"),
                (dict(PAGE='{"ok":true,"result":{"workers":[{}]}}'), "schema"),
                (dict(PAGE=page[:-2] + ',"truncated":true}}'), "truncated"),
                (dict(PAGE=page[:-2] + ',"nextCursor":"more"}}'), "exit")]:
            with self.subTest(reason=reason):
                out = self.status(**env)
                self.assertIn("partial", out)
                self.assertIn(reason, out)
                self.assertNotIn("workers=0", out)
        self.assertIn("--cursor more", self.trace.read_text())
        self.assertNotIn("orchestration check", self.trace.read_text())

    def test_complete_pagination_and_empty_scope(self):
        self.env["ORCA_CLI_COMMAND"] = str(self.cli)
        self.cli.write_text(self.cli.read_text().replace("exit 3;;",
            """echo '{"ok":true,"result":{"workers":[{"dispatchId":"ctx_b","state":"succeeded"}]}}'; exit 0;;"""))
        out = self.status(PAGE='{"ok":true,"result":{"workers":[],"nextCursor":"opaque key"}}')
        self.assertIn("coverage=complete", out)
        self.assertIn("workers=1", out)
        self.assertIn("--cursor opaque key", self.trace.read_text())
        (self.home / "data/backlog.md").write_text("")
        self.assertIn("coverage=unknown", self.status())

    def test_alias_and_path_guards(self):
        self.env.update(ORCA_CLI_COMMAND=str(self.cli), ORCA_TERMINAL_HANDLE="term_x")
        alias = self.t / "other"
        alias.symlink_to(self.cli)
        for prog in ("orca", "Orca", "orca-dev", "orca-ide", f'"{self.cli}"', str(alias),
                     '"$ORCA_CLI_COMMAND"', '"$(fml cli)"', "$(fml cli)", "`fml cli`", 'O="$(fml cli)"; "$O"',
                     "O=$(fml cli); $O", "command orca", "env X=1 orca", "/unknown/orca"):
            self.denied(self.bash(prog + " orchestration worker-start --task t"), "supervisor lock")
        self.lock(os.getpid())
        for prog in ("orca", "Orca", "orca-dev", "orca-ide", f'"{self.cli}"', str(alias),
                     '"$ORCA_CLI_COMMAND"', '"$(fml cli)"', "$(fml cli)", "`fml cli`", 'O="$(fml cli)"; "$O"',
                     "O=$(fml cli); $O", "command orca", "env X=1 orca", "/unknown/orca"):
            for op in ("worktree rm --worktree current", "workspace cleanup run", "worktree rm --delete-branch"):
                self.denied(self.bash(prog + " " + op))
            self.denied(self.bash(prog + " orchestration worker-start --spec 'ship'"))
        self.denied(self.bash("orca status --json"))
        self.denied(self.bash("/unknown/orca status --json"))
        self.allowed(self.bash(f'"{self.cli}" status --json'))
        self.denied(self.bash("orca --environment local worktree rm --worktree current"))

    def test_read_grant_downgrade_only_when_bare_orca_differs(self):
        # Inside an Orca terminal, so Linux bare orca is a CLI rather than the external launcher.
        self.env.update(ORCA_TERMINAL_HANDLE="term_x", ORCA_CLI_COMMAND=str(self.bin / "orca"))
        self.assertNotIn("capability downgrade", run([FML, "context"], env=self.env).stdout)
        self.env["ORCA_CLI_COMMAND"] = str(self.cli)
        self.assertIn("capability downgrade", run([FML, "context"], env=self.env).stdout)

    def test_reject_wrapper_cleanup_and_shared_launcher(self):
        self.lock(os.getpid())
        for cmd in ("env -i orca worktree rm --worktree current",
                    "sh -c 'orca workspace cleanup run'", "orca worktree --json rm --worktree current"):
            self.denied(self.bash(cmd))
        self.lockfile.unlink()
        proc = run([FML, "codex", "--", "app-server", "--stdio"], env=self.env | dict(FML_CLIENT_CMD="true"))
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(self.lockfile.exists())

    def test_modes_and_no_false_wake(self):
        context = run([FML, "context"], env=self.env).stdout
        self.assertIn("supervision=external manual only; no automatic wake.", context)
        self.assertIn("next interaction must advance the work", context)
        self.assertNotRegex(context, r"(?i)\b(use|run|check) `?fml status")
        self.env.update(ORCA_TERMINAL_HANDLE="term_x", ORCA_PANE_KEY="a:b")
        terminal = dict(handle="term_x", connected=True, writable=True, ptyId="p", agentIdentity="claude",
                        worktreePath=str(self.home), tabId="a", leafId="b")
        self.lock(os.getpid())
        for change in (dict(handle="fake"), dict(connected=False), dict(writable=False),
                       dict(tabId="other"), dict(worktreePath="/"), dict(agentIdentity="codex")):
            output = self.status(TERMINAL=json.dumps(dict(ok=True, result=dict(terminal=terminal | change))))
            self.assertIn("supervision=degraded", output)
        self.assertIn("supervision=degraded", self.status(TERMINAL="not JSON"))
        self.lockfile.unlink()
        self.assertIn("supervision=degraded", self.status(ORCA_CLI_COMMAND="missing-cli"))
        self.lock(os.getpid())
        self.assertIn("supervision=managed", self.status(
            TERMINAL=json.dumps(dict(ok=True, result=dict(terminal=terminal)))))
        self.assertNotIn("terminal send", self.trace.read_text())

    def test_lock_identity_stop_reuse_and_legacy(self):
        self.lock(os.getpid())
        stamp = self.lockfile.read_text()
        self.assertIn(" v2 ", stamp)
        for _ in range(3):
            self.allowed(self.hook("stop", {}))
            self.assertEqual(self.lockfile.read_text(), stamp)
        parts = stamp.split()
        parts[3] = parts[3][:-1] + ("0" if parts[3][-1] != "0" else "1")
        self.lockfile.write_text(" ".join(parts))
        self.assertIn("unlocked", run([FML, "lock", "status"], env=self.env).stdout)
        self.denied(self.bash("fml hold x question"))
        self.lockfile.write_text(f"{os.getpid()} claude 1\n")
        self.denied(self.bash("fml hold x question"))
        self.lockfile.unlink()
        self.lockfile.symlink_to(self.home / "AGENTS.md")
        self.assertNotEqual(run([FML, "lock", "status"], env=self.env).returncode, 0)
        self.assertEqual(run([FML, "claude"], env=self.env | dict(FML_CLIENT_CMD="true")).returncode, 75)
        self.assertEqual(self.lockfile.read_text(), "test")

    def test_bad_path_linux_decoy_and_recorded_cli(self):
        with patch.dict(os.environ, self.env, clear=True), patch.object(sys, "platform", "linux"):
            guard = runpy.run_path(str(FML.parent / "fml-guard.py"))
            self.assertEqual(guard["resolve_cli"](), str(self.bin / "orca-ide"))
            os.environ["ORCA_CLI_COMMAND"] = "orca"
            self.assertIsNone(guard["resolve_cli"]())
            os.environ.pop("ORCA_CLI_COMMAND")
            os.environ["PATH"] = str(self.t / "empty")
            self.assertIsNone(guard["resolve_cli"]())
        self.env["ORCA_CLI_COMMAND"] = str(self.cli)
        self.lock(os.getpid())
        self.env["ORCA_CLI_COMMAND"] = "orca-dev"
        self.assertEqual(run([FML, "cli"], env=self.env).stdout.strip(), str(self.cli))
        self.cli.write_text(self.cli.read_text().replace('case "$1 $2" in',
                                                       'test "$ORCA_CLI_COMMAND" = "$0" || exit 14\ncase "$1 $2" in'))
        self.assertIn("workers=0", self.status())
        self.trace.unlink()
        self.cli.unlink()
        self.assertIn("unavailable", self.status())
        self.assertNotEqual(run([FML, "cli"], env=self.env).returncode, 0)
        self.assertFalse(self.trace.exists())

    def test_concurrent_install_and_refresh_preserves_hand_edit(self):
        self.env.update(FML_CLIENT_CMD="true")
        self.lockfile.unlink(missing_ok=True)
        run([INSTALL], env=self.env, check=True)
        edited = self.home / ".codex/rules/fml.rules"
        edited.write_text("# keep\n")
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda argv: run(argv, env=self.env), [[INSTALL]]*3 + [[FML, "claude"]]))
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("cannot stat", result.stderr)
        self.assertEqual(edited.read_text(), "# keep\n")
        self.assertIn("conflict", results[0].stdout)
        manifest = (self.home / ".fml-managed").read_text().splitlines()
        self.assertEqual(len(manifest), len(set(line.split()[0] for line in manifest)))
        self.assertIn("settings.local.json", " ".join(manifest))

    def test_unknown_kernel_probe_keeps_lock(self):
        self.lock(os.getpid())
        original = self.lockfile.read_bytes()
        with patch.dict(os.environ, self.env, clear=True):
            guard = runpy.run_path(str(FML.parent / "fml-guard.py"))
            with patch.dict(guard["acquire"].__globals__, process_identity=lambda pid: (None, None)):
                self.assertFalse(guard["holds_lock"]())
                with self.assertRaises(ValueError):
                    guard["acquire"](os.getpid(), "claude")
        self.assertEqual(self.lockfile.read_bytes(), original)

    def test_losing_launcher_cannot_refresh_or_rewrite_settings(self):
        env = self.env | dict(FML_CLIENT_CMD="true")
        self.lock(self.sleeper.pid)
        self.assertEqual(run([FML, "claude"], env=env).returncode, 75)
        self.assertFalse((self.home / ".fml-managed").exists())
        self.assertFalse((self.home / ".claude/settings.local.json").exists())
