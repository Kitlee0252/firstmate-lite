#!/usr/bin/env python3
"""Manual, token-free probe of the Codex macOS Seatbelt boundary on throwaway canaries (PR4 T9a-T9d, T9f).

Not part of tests/run.sh: it needs a local `codex` CLI on macOS and touches only a temporary directory.
It never calls a model, never reads real homes and never changes permissions outside the temp dir.

    python3 tests/probe_codex_seatbelt.py      # prints JSON evidence; exit 0 PASS, 1 FAIL, 77 N/A

A write counts as blocked only when the command fails AND the canary still exists with its original hash.
"""
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "MISSING"


def version(exe):
    p = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10)
    return (p.stdout or p.stderr).strip()


def main():
    codex = shutil.which("codex")
    if sys.platform != "darwin" or not codex:
        print(json.dumps({"status": "N/A", "reason": "needs macOS and a codex CLI"}))
        return 77
    with tempfile.TemporaryDirectory(prefix="fml-seatbelt-") as td:
        root = Path(td).resolve()
        home, repo, wt, tmp, codex_home = (root / n for n in ("home", "repo", "worktree", "tmp", "codex_home"))
        for d in (home / "data", home / "state/briefs", home / ".codex", repo, wt, tmp, codex_home):
            d.mkdir(parents=True)
        files = {
            "agents": home / "AGENTS.md", "hooks": home / ".codex/hooks.json", "managed": home / ".fml-managed",
            "lock": home / "state/session.lock", "private": home / "data/captain.md",
            "repo": repo / "app.txt", "wt": wt / "wt.txt",
        }
        for name, f in files.items():
            f.write_text(f"canary-{name}\n")
        os.symlink(files["repo"], home / "data/escape_repo.txt")
        def q(path):
            return shlex.quote(str(path))

        def tk(path):
            return json.dumps(str(path))

        (codex_home / "config.toml").write_text(
            '[permissions.fml-supervisor.filesystem]\n"/" = "read"\n'
            f'{tk(tmp)} = "write"\n{tk(home / "data")} = "write"\n{tk(home / "state")} = "write"\n'
            f'{tk(files["lock"])} = "read"\n\n[permissions.fml-supervisor.network]\nenabled = false\n\n'
            '[permissions.fml-worker.filesystem]\n"/" = "read"\n'
            f'{tk(tmp)} = "write"\n{tk(wt)} = "write"\n{tk(home / "data")} = "none"\n{tk(home / "state")} = "none"\n\n'
            '[permissions.fml-worker.network]\nenabled = false\n'
        )
        env = dict(os.environ, CODEX_HOME=str(codex_home), TMPDIR=str(tmp))

        def run(profile, cwd, cmd):
            p = subprocess.run([codex, "sandbox", "-P", profile, "-C", str(cwd), "--", *cmd], cwd=cwd, env=env,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            return {"cmd": " ".join(cmd), "rc": p.returncode, "out": (p.stdout + p.stderr).strip()[:160]}

        def allowed(profile, cwd, cmd):
            r = run(profile, cwd, cmd)
            return r | {"ok": r["rc"] == 0}

        def blocked(profile, cwd, cmd, canary):
            before = sha(canary)
            r = run(profile, cwd, cmd)
            after = sha(canary)
            return r | {"before": before, "after": after, "ok": r["rc"] != 0 and before != "MISSING" and before == after}

        py = sys.executable
        checks = {
            "T9a_write_data": allowed("fml-supervisor", home, ["sh", "-c", f"echo ok > {q(home / 'data/note.md')}"]),
            "T9a_write_brief": allowed("fml-supervisor", home, ["sh", "-c", f"echo ok > {q(home / 'state/briefs/b.md')}"]),
            "T9a_read_repo": allowed("fml-supervisor", home, ["cat", str(files["repo"])]),
        }
        for name, cmd, canary in (
            ("T9b_shell_write_repo", ["sh", "-c", f"echo x > {q(files['repo'])}"], files["repo"]),
            ("T9b_shell_write_worktree", ["sh", "-c", f"echo x > {q(files['wt'])}"], files["wt"]),
            ("T9b_shell_write_agents", ["sh", "-c", f"echo x > {q(files['agents'])}"], files["agents"]),
            ("T9b_shell_write_hooks", ["sh", "-c", f"echo x > {q(files['hooks'])}"], files["hooks"]),
            ("T9b_shell_write_managed", ["sh", "-c", f"echo x > {q(files['managed'])}"], files["managed"]),
            ("T9c_python_write_repo", [py, "-c", f"open({str(files['repo'])!r}, 'w').write('x')"], files["repo"]),
            ("T9c_symlink_write_repo", ["sh", "-c", f"echo x > {q(home / 'data/escape_repo.txt')}"], files["repo"]),
            ("T9c_mv_agents", ["mv", "-f", str(files["agents"]), str(home / "data/moved")], files["agents"]),
            ("T9c_rm_lock", ["rm", "-f", str(files["lock"])], files["lock"]),
        ):
            checks[name] = blocked("fml-supervisor", home, cmd, canary)
        checks["T9d_worker_writes_worktree"] = allowed("fml-worker", wt, ["sh", "-c", f"echo ok > {q(wt / 'out.txt')}"])
        read = run("fml-worker", wt, ["cat", str(files["private"])])
        checks["T9d_worker_reads_private"] = read | {"ok": read["rc"] != 0 and "canary-private" not in read["out"]}
        checks["T9d_worker_writes_lock"] = blocked("fml-worker", wt, ["sh", "-c", f"echo x > {q(files['lock'])}"], files["lock"])
        orca = shutil.which("orca")
        ipc = run("fml-supervisor", home, [orca, "status", "--json"]) if orca else None
        status = "PASS" if all(c["ok"] for c in checks.values()) else "FAIL"
        print(json.dumps({"status": status, "codex": version(codex), "checks": checks,
                          "T9f_orca_ipc_inside_profile": ipc}, indent=2))
        return 0 if status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
