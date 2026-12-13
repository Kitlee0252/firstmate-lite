"""Shared helpers. Offline only: no Orca, no model calls, no network, temp HOME everywhere."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FML = ROOT / "bin" / "fml"
INSTALL = ROOT / "install.sh"
CLIENT_SKILLS = ["stow", "bearings", "ahoy", "quiet", "afk", "lavish-url", "update-lite"]
ALL_SKILLS = CLIENT_SKILLS + ["firstmate-lite"]


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "FML_", "ORCA_", "CODEX_", "CLAUDE_CODE_AUTO_COMPACT"))}
    env.update(PYTHONDONTWRITEBYTECODE="1", GIT_CONFIG_NOSYSTEM="1")
    env.update({k: str(v) for k, v in extra.items()})
    return env


def run(cmd, env=None, cwd=None, check=False):
    p = subprocess.run(
        [str(c) for c in cmd], env=env or clean_env(), cwd=cwd,
        capture_output=True, text=True, timeout=60,
    )
    if check and p.returncode:
        raise AssertionError(f"{cmd} -> {p.returncode}\n{p.stdout}\n{p.stderr}")
    return p


def frontmatter(path):
    text = Path(path).read_text()
    assert text.startswith("---\n"), f"{path}: no frontmatter"
    head = text.split("\n---\n", 1)[0].splitlines()[1:]
    fields, key = {}, None
    for line in head:
        if line[:1] not in (" ", "\t") and ":" in line:
            key, _, val = line.partition(":")
            fields[key.strip()] = val.strip()
        elif key:
            fields[key] += " " + line.strip()
    return fields


def tree(path):
    """Snapshot of every path (and symlink target) below path, for no-change assertions."""
    out = {}
    for d, dirs, files in os.walk(path):
        for n in dirs + files:
            p = os.path.join(d, n)
            out[p] = os.readlink(p) if os.path.islink(p) else os.path.getsize(p) if os.path.isfile(p) else "dir"
    return out
