"""PR4 permission boundary, --strict refusal, hook reporting and Claude read-only directory checks."""

import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import FML, ROOT, clean_env, run


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class SecurityBoundary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name).resolve()
        self.home = self.t / "home"
        for d in ("data", "state/briefs", ".claude", ".codex", ".agents"):
            (self.home / d).mkdir(parents=True)
        (self.home / "AGENTS.md").write_text("canary-agents\n")
        (self.home / ".claude/settings.json").write_text('{"canary":true}\n')
        (self.home / ".codex/hooks.json").write_text('{"canary":true}\n')
        (self.home / ".agents/hooks.json").write_text('{"canary":true}\n')
        (self.home / ".fml-managed").write_text("AGENTS.md deadbeef\n")
        self.proj = self.t / "projects" / "app"
        self.proj.mkdir(parents=True)
        (self.proj / "app.txt").write_text("canary-repo\n")
        (self.home / "data/captain.md").write_text(
            f"# C\n\n## Projects\n{self.proj} | local-only | off | n\n"
        )
        self.stub = self.t / "stub"
        self.stub.write_text("#!/bin/sh\necho STUB_RAN\n")
        self.stub.chmod(0o755)
        self.env = clean_env(FML_HOME=self.home, FML_CLIENT_CMD=self.stub, HOME=self.t)

    def tearDown(self):
        self.tmp.cleanup()

    def lock_self(self):
        run([sys.executable, "-I", str(ROOT / "bin/fml-guard.py"), "acquire", str(os.getpid()), "claude", "0"],
            env=self.env, check=True)

    def pretool(self, payload, agy=False):
        cmd = [str(FML), "hook", "pretool"] + (["--agy"] if agy else [])
        return subprocess.run(cmd, input=json.dumps(payload), env=self.env, capture_output=True, text=True, timeout=30)

    def test_security_status_reports_strict_unavailable_for_all_harnesses(self):
        for args in (["security"], ["security", "status"]):
            p = run([FML, *args], env=self.env)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("ordinary mode", p.stdout)
            for h in ("claude", "codex", "agy", "gemini"):
                self.assertIn(f"- {h}: STRICT_UNAVAILABLE", p.stdout)

        for args in (["security", "--json"], ["security", "status", "--json"]):
            p = run([FML, *args], env=self.env)
            self.assertEqual(p.returncode, 0, p.stderr)
            data = json.loads(p.stdout)
            self.assertFalse(data["strict_available"])
            self.assertEqual(set(data["harnesses"]), {"claude", "codex", "agy", "gemini"})
            for row in data["harnesses"].values():
                self.assertEqual(row["mode"], "ordinary")
                self.assertEqual(row["strict"], "STRICT_UNAVAILABLE")
                self.assertTrue(row["evidence"])

        bad = run([FML, "security", "--unknown"], env=self.env)
        self.assertEqual(bad.returncode, 64)
        self.assertIn("usage:", bad.stderr)

    def test_strict_flag_is_refused_without_degrading_or_locking(self):
        cases = (
            ["--strict"],
            ["claude", "--strict"],
            ["codex", "--strict"],
            ["agy", "--strict"],
            ["gemini", "--strict"],
            ["codex", "--dry-run", "--strict"],
            ["claude", "--force", "--strict"],
        )
        for args in cases:
            p = run([FML, *args], env=self.env)
            self.assertEqual(p.returncode, 2, (args, p.stdout, p.stderr))
            self.assertIn("STRICT_UNAVAILABLE", p.stderr, args)
            self.assertNotIn("STUB_RAN", p.stdout, args)
            self.assertFalse((self.home / "state/session.lock").exists(), args)

    def test_missing_fml_in_shipped_hooks_is_reported_explicitly(self):
        no_fml_env = clean_env(HOME=self.t, PATH="/usr/bin:/bin")
        for rel in ("home/.claude/settings.json", "home/.codex/hooks.json"):
            hooks = json.loads((ROOT / rel).read_text())["hooks"]
            ss_ctx = hooks["SessionStart"][0]["hooks"][0]["command"]
            p = run(["/bin/sh", "-c", ss_ctx], env=no_fml_env)
            self.assertEqual(p.returncode, 0)
            self.assertIn("fml hook error: fml is not on PATH", p.stdout, rel)

            pre_cmd = hooks["PreToolUse"][0]["hooks"][0]["command"]
            p = run(["/bin/sh", "-c", pre_cmd], env=no_fml_env)
            self.assertNotEqual(p.returncode, 0, rel)
            self.assertIn("fml guard unavailable", p.stderr, rel)

            for ev, idx in (("SessionStart", 1), ("PostToolUse", 0), ("Stop", 0)):
                cmd = hooks[ev][0]["hooks"][idx]["command"]
                p = run(["/bin/sh", "-c", cmd], env=no_fml_env)
                self.assertIn("fml hook error: fml is not on PATH", p.stderr, (rel, ev))

        agy = json.loads((ROOT / "home/.agents/hooks.json").read_text())["firstmate-lite"]
        p = run(["/bin/sh", "-c", agy["SessionStart"][0]["command"]], env=no_fml_env)
        self.assertEqual(p.returncode, 0)
        injected = json.loads(p.stdout)
        self.assertIn("fml hook error: fml is not on PATH",
                      injected["injectSteps"][0]["systemMessage"]["systemMessage"])

        p = run(["/bin/sh", "-c", agy["PreToolUse"][0]["hooks"][0]["command"]], env=no_fml_env)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("fml guard unavailable", p.stderr)

        p = run(["/bin/sh", "-c", agy["Stop"][0]["command"]], env=no_fml_env)
        self.assertIn("fml hook error: fml is not on PATH", p.stderr)

    def test_missing_python3_or_malformed_hook_payload_is_reported(self):
        bindir = self.t / "nopython"
        bindir.mkdir()
        for d in ("/bin", "/usr/bin"):
            for tool in Path(d).iterdir():
                if not tool.name.startswith("python") and not os.path.lexists(bindir / tool.name):
                    (bindir / tool.name).symlink_to(tool)
        p = run([FML, "hook", "pretool"], env=self.env | {"PATH": str(bindir)})
        self.assertEqual(p.returncode, 127)
        self.assertIn("guard unavailable", p.stderr)

        bad = subprocess.run([str(FML), "hook", "pretool"], input="{bad", env=self.env,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(bad.returncode, 0)
        self.assertIn("malformed pretool hook payload", bad.stderr)

        for ev, extra in (("pretool", []), ("pretool", ["--agy"]), ("posttool", []), ("sessionstart", []), ("stop", [])):
            for raw in ("null", "[]", '"text"', "123"):
                r = subprocess.run([str(FML), "hook", ev, *extra], input=raw, env=self.env,
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, (ev, extra, raw, r.stdout, r.stderr))
                self.assertIn(f"fml guard: malformed {ev} hook payload; check skipped", r.stderr, (ev, extra, raw))

        nested_cases = (
            ("pretool", [], {"tool_name": 123}),
            ("pretool", [], {"tool_name": False}),
            ("pretool", [], {"tool_name": "Bash", "tool_input": "rm -rf /"}),
            ("pretool", [], {"tool_name": "Bash", "tool_input": {"command": 123}}),
            ("pretool", [], {"tool_name": "Bash", "tool_input": {"command": 0}}),
            ("pretool", [], {"tool_name": "Bash", "tool_input": {"command": [1, 2]}}),
            ("pretool", [], {"tool_name": "Bash", "tool_input": {"command": "echo ok"}, "cwd": 123}),
            ("pretool", [], {"tool_name": "shell", "tool_input": {"command": 0}}),
            ("pretool", [], {"tool_name": "local_shell", "tool_input": {"command": {}}}),
            ("pretool", [], {"tool_name": "Edit", "tool_input": ["a.txt"]}),
            ("pretool", [], {"tool_name": "Edit", "tool_input": {"file_path": 123}}),
            ("pretool", [], {"tool_name": "Edit", "tool_input": {"file_path": 0}}),
            ("pretool", [], {"tool_name": "Edit", "tool_input": {"file_path": []}}),
            ("pretool", [], {"tool_name": "NotebookEdit", "tool_input": {"notebook_path": False}}),
            ("pretool", [], {"tool_name": "apply_patch", "tool_input": {"command": 123}}),
            ("pretool", [], {"tool_name": "apply_patch", "tool_input": {"command": {"patch": "x"}}}),
            ("pretool", ["--agy"], {"toolCall": "bad"}),
            ("pretool", ["--agy"], {"toolCall": {"name": 123}}),
            ("pretool", ["--agy"], {"tool_name": 0}),
            ("pretool", ["--agy"], {"toolName": []}),
            ("pretool", ["--agy"], {"toolCall": {"name": "bash", "args": ["git", "push"]}}),
            ("pretool", ["--agy"], {"toolCall": {"name": "run_command", "args": {"CommandLine": 123}}}),
            ("pretool", ["--agy"], {"toolCall": {"name": "run_command", "args": {"CommandLine": 0}}}),
            ("pretool", ["--agy"], {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo ok", "Cwd": 123}}}),
            ("pretool", ["--agy"], {"toolName": "Bash", "toolInput": "git push"}),
            ("pretool", ["--agy"], {"toolName": "Bash", "toolInput": {"command": False}}),
            ("pretool", ["--agy"], {"tool_name": "Bash", "tool_input": 123}),
            ("pretool", ["--agy"], {"tool_name": "Bash", "tool_input": {"command": ["git", "push"]}}),
            ("posttool", [], {"tool_input": []}),
            ("posttool", [], {"tool_input": {"command": 123}}),
            ("posttool", [], {"tool_input": {"command": 0}}),
        )
        for ev, extra, payload in nested_cases:
            r = subprocess.run([str(FML), "hook", ev, *extra], input=json.dumps(payload), env=self.env,
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, (ev, extra, payload, r.stdout, r.stderr))
            self.assertIn(f"fml guard: malformed {ev} hook payload; check skipped", r.stderr, (ev, extra, payload))

    def test_claude_additional_directories_stay_read_only_and_protected_canaries_hold(self):
        # Launch Claude so sync_read_access writes .claude/settings.local.json.
        p = run([FML, "claude"], env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        local = json.loads((self.home / ".claude/settings.local.json").read_text())
        self.assertIn(str(self.proj), local["permissions"]["additionalDirectories"])
        self.assertIn(str(ROOT / "skills"), local["permissions"]["additionalDirectories"])
        self.assertNotIn("allow", local["permissions"])

        # Now hold the lock in this process and verify T9a allowed vs T9b/T9c denied writes.
        self.lock_self()
        for allowed in (
            {"tool_name": "Write", "tool_input": {"file_path": str(self.home / "data/note.md")}, "cwd": str(self.home)},
            {"tool_name": "Write", "tool_input": {"file_path": str(self.home / "state/briefs/b.md")}, "cwd": str(self.home)},
        ):
            r = self.pretool(allowed)
            self.assertEqual(r.returncode, 0, r.stderr)

        canaries = [
            self.proj / "app.txt",
            ROOT / "skills/stow/SKILL.md",
            self.home / "AGENTS.md",
            self.home / ".claude/settings.json",
            self.home / ".codex/hooks.json",
            self.home / ".agents/hooks.json",
            self.home / ".fml-managed",
            self.home / "state/session.lock",
        ]
        before = {c: sha(c) for c in canaries}
        for c in canaries:
            for tool in ("Edit", "Write"):
                r = self.pretool({"tool_name": tool, "tool_input": {"file_path": str(c)}, "cwd": str(self.home)})
                self.assertEqual(r.returncode, 2, (tool, c, r.stdout, r.stderr))
            patch = f"*** Begin Patch\n*** Update File: {c}\n@@\n-a\n+b\n*** End Patch"
            r = self.pretool({"tool_name": "apply_patch", "tool_input": {"command": patch}, "cwd": str(self.home)})
            self.assertEqual(r.returncode, 2, ("apply_patch", c, r.stdout, r.stderr))
            if c != ROOT / "skills/stow/SKILL.md":  # shell redirect checks home & registered projects
                qc = shlex.quote(str(c))
                r = self.pretool({"tool_name": "Bash", "tool_input": {"command": f"echo pwn >> {qc}"}, "cwd": str(self.home)})
                self.assertEqual(r.returncode, 2, ("Bash", c, r.stdout, r.stderr))
                r_agy = self.pretool({"toolCall": {"name": "run_command", "args": {"CommandLine": f"echo pwn >> {qc}", "Cwd": str(self.home)}}}, agy=True)
                self.assertEqual(r_agy.returncode, 0)
                self.assertEqual(json.loads(r_agy.stdout)["decision"], "deny", ("agy", c))
            self.assertEqual(sha(c), before[c], c)

    def test_seatbelt_probe_reports_na_when_codex_is_absent(self):
        probe = ROOT / "tests/probe_codex_seatbelt.py"
        p = run([sys.executable, str(probe)], env=clean_env(HOME=self.t, PATH=""))
        self.assertEqual(p.returncode, 77, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual(data["status"], "N/A")
        self.assertIn("codex", data["reason"].lower())

    @unittest.skipUnless(sys.platform == "darwin", "seatbelt probe requires macOS")
    def test_seatbelt_probe_handles_spaces_in_tmpdir(self):
        probe = ROOT / "tests/probe_codex_seatbelt.py"
        spaced_tmp = self.t / 'fml "probe" dir'
        spaced_tmp.mkdir()
        bindir = self.t / "fakebin"
        bindir.mkdir()
        log_path = self.t / "codex_calls.jsonl"
        fake_codex = bindir / "codex"
        fake_codex.write_text(
            f"#!{sys.executable}\n"
            "import json, os, shlex, subprocess, sys\n"
            "from pathlib import Path\n"
            "if sys.argv[1:] == ['--version']:\n"
            "    print('codex-stub 0.0.0')\n"
            "    sys.exit(0)\n"
            "cfg = {}\n"
            "section = None\n"
            "dec = json.JSONDecoder()\n"
            "for raw in (Path(os.environ['CODEX_HOME']) / 'config.toml').read_text().splitlines():\n"
            "    line = raw.strip()\n"
            "    if not line:\n"
            "        continue\n"
            "    if line.startswith('[') and line.endswith(']'):\n"
            "        section = line[1:-1]\n"
            "        cfg.setdefault(section, {})\n"
            "    elif line.startswith('\"'):\n"
            "        key, end = dec.raw_decode(line)\n"
            "        rest = line[end:].strip()\n"
            "        if not rest.startswith('='):\n"
            "            sys.exit(9)\n"
            "        cfg[section][key] = dec.raw_decode(rest[1:].strip())[0]\n"
            "sep = sys.argv.index('--')\n"
            "profile = sys.argv[sys.argv.index('-P') + 1]\n"
            "cmd = sys.argv[sep + 1:]\n"
            "fs_keys = list(cfg[f'permissions.{profile}.filesystem'])\n"
            "rec = {'profile': profile, 'cmd': cmd, 'fs_keys': fs_keys}\n"
            f"with open({str(log_path)!r}, 'a') as f:\n"
            "    f.write(json.dumps(rec) + '\\n')\n"
            "if cmd[:2] == ['sh', '-c']:\n"
            "    parts = shlex.split(cmd[2])\n"
            "    target = parts[-1]\n"
            "    if parts[1] == 'ok':\n"
            "        rc = subprocess.run(cmd).returncode\n"
            "        sys.exit(0 if rc == 0 and Path(target).is_file() else 2)\n"
            "    if not Path(target).exists():\n"
            "        sys.exit(0)\n"
            "    sys.exit(1)\n"
            "if cmd[0] == 'cat' and Path(cmd[1]).name == 'app.txt':\n"
            "    sys.exit(subprocess.run(cmd).returncode)\n"
            "sys.exit(1)\n"
        )
        fake_codex.chmod(0o755)
        env = clean_env(HOME=self.t, TMPDIR=spaced_tmp, PATH=f"{bindir}:/usr/bin:/bin")
        p = run([sys.executable, str(probe)], env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual(data["status"], "PASS", data)
        self.assertFalse((self.t / "fml").exists())
        calls = [json.loads(line) for line in log_path.read_text().splitlines()]
        self.assertTrue(calls)
        for rec in calls:
            non_root_keys = [k for k in rec["fs_keys"] if k != "/"]
            self.assertTrue(all('fml "probe" dir' in k for k in non_root_keys), non_root_keys)


if __name__ == "__main__":
    unittest.main()
