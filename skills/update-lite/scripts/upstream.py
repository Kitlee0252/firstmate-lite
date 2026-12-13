#!/usr/bin/env python3
"""Review Firstmate upstream changes against firstmate-lite's baseline and MAPPING.md.

Read-only: never fetches into, checks out or updates the Firstmate checkout.

  upstream.py [--firstmate DIR] [--ref REV] [--remote] [--root DIR] [--strict]

Diffs source.json's `firstmate` baseline SHA to --ref (default HEAD) over the watched
`paths`, then classifies every changed file (and each changed AGENTS.md section) with the
rows of docs/MAPPING.md: kept (port needed), orca (Orca owns it), dropped (ignore).
--remote compares public upstream main (source.json `upstreamMain` baseline) in a
throwaway bare repository instead.
"""

import argparse
import fnmatch
import json
import os
import re
import subprocess as sp
import sys
import tempfile
from pathlib import Path

ROW = re.compile(r"^\|\s*(.+?)\s*\|\s*(kept|orca|dropped)\s*\|\s*(.*?)\s*\|")


def git(cwd, *args):
    return sp.check_output(["git", "-C", str(cwd), *args], text=True, timeout=60).strip()


def parse_mapping(text):
    rows = []
    for line in text.splitlines():
        m = ROW.match(line)
        if m:
            for key in re.findall(r"`([^`]+)`", m.group(1)):
                rows.append((key, m.group(2), m.group(3)))
    return rows


def lookup(path, rows):
    """Most specific row for a path: exact, glob, or directory prefix.

    Specificity = literal characters before the first `*`, then total literal characters.
    """
    best, best_score = None, None
    for key, status, lite in rows:
        if "#" in key:
            continue
        hit = (
            path == key
            or fnmatch.fnmatch(path, key)
            or path.startswith(key.rstrip("/") + "/")
        )
        score = (len(key.split("*")[0]), len(key.replace("*", "")))
        if hit and (best_score is None or score > best_score):
            best, best_score = (key, status, lite), score
    return best


def section_ids(text):
    """Map line number (1-based) -> AGENTS.md section id."""
    out, cur = {}, "0"
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("## "):
            m = re.match(r"## (\d+)\.", line)
            if m:
                cur = m.group(1)
            elif "precedence" in line.lower():
                cur = "precedence"
            elif "maintaining" in line.lower():
                cur = "maintaining"
            else:
                cur = re.sub(r"\W+", "-", line[3:].strip().lower())
        out[n] = cur
    return out


def changed_sections(cwd, base, ref):
    diff = git(cwd, "diff", "-U0", "--no-ext-diff", base, ref, "--", "AGENTS.md")
    old = section_ids(git(cwd, "show", f"{base}:AGENTS.md"))
    new = section_ids(git(cwd, "show", f"{ref}:AGENTS.md"))
    found = set()
    for m in re.finditer(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", diff, re.M):
        oa, ob, na, nb = m.group(1), m.group(2), m.group(3), m.group(4)
        for start, count, table in ((oa, ob, old), (na, nb, new)):
            s, c = int(start), int(1 if count is None else count)
            for n in range(s, s + max(c, 1)):
                if n in table:
                    found.add(table[n])
    return sorted(found)


def compare(cwd, base, ref, paths, rows, sections=True):
    print(f"baseline {base[:12]} -> target {ref[:12]}")
    names = git(
        cwd, "diff", "--no-ext-diff", "--no-renames", "--name-status", base, ref, "--", *paths
    )
    changes = [ln.split("\t", 1) for ln in names.splitlines() if ln]
    if not changes:
        print("No changes in the watched paths.")
        return {}
    tally = {"kept": 0, "orca": 0, "dropped": 0, "unmapped": 0}
    by_key = {(k): (s, l) for k, s, l in rows}
    for status, path in changes:
        if path == "AGENTS.md":
            if sections:
                keys = [f"AGENTS.md#{s}" for s in changed_sections(cwd, base, ref)]
            else:
                keys = [k for k, _, _ in rows if k.startswith("AGENTS.md#")]
            for key in keys:
                row = by_key.get(key)
                if row:
                    tally[row[0]] += 1
                    print(f"[{row[0]}] {status} {key} -> {row[1]}")
                else:
                    tally["unmapped"] += 1
                    print(f"[UNMAPPED] {status} {key}: add a row to docs/MAPPING.md")
            continue
        row = lookup(path, rows)
        if row:
            tally[row[1]] += 1
            print(f"[{row[1]}] {status} {path} -> {row[2]}")
        else:
            tally["unmapped"] += 1
            print(f"[UNMAPPED] {status} {path}: add a row to docs/MAPPING.md")
    print(
        "summary: "
        + ", ".join(f"{k} {v}" for k, v in tally.items())
        + " (kept and unmapped need a human or worker decision)"
    )
    return tally


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[3])
    ap.add_argument(
        "--firstmate",
        type=Path,
        default=Path(os.environ.get("FIRSTMATE_DIR", Path.home() / "home/projects/firstmate")),
    )
    ap.add_argument("--ref", default="HEAD")
    ap.add_argument("--remote", action="store_true")
    ap.add_argument("--strict", action="store_true", help="exit 2 when a path is unmapped")
    a = ap.parse_args()
    src = json.loads((a.root / "source.json").read_text())
    rows = parse_mapping((a.root / src.get("mapping", "docs/MAPPING.md")).read_text())
    if not rows:
        sys.exit("no mapping rows found; docs/MAPPING.md is required")
    paths = src["paths"]
    if a.remote:
        url = src["upstreamUrl"]
        ref = git(a.firstmate if a.firstmate.exists() else ".", "ls-remote", url, "refs/heads/main").split()[0]
        if not re.fullmatch("[0-9a-f]{40}", ref):
            sys.exit("unexpected ls-remote output")
        base = src["upstreamMain"]
        print("public upstream main (local-only Firstmate commits excluded)")
        with tempfile.TemporaryDirectory() as tmp:
            git(tmp, "init", "--bare", "-q")
            git(tmp, "fetch", "--depth=1", "--filter=blob:none", "--no-tags", url, base, ref)
            tally = compare(tmp, base, ref, paths, rows, sections=False)
    else:
        if not (a.firstmate / ".git").exists():
            sys.exit(f"not a Firstmate checkout: {a.firstmate} (set --firstmate or FIRSTMATE_DIR)")
        ref = git(a.firstmate, "rev-parse", "--verify", a.ref + "^{commit}")
        tally = compare(a.firstmate, src["firstmate"], ref, paths, rows)
    if a.strict and tally.get("unmapped"):
        sys.exit(2)


if __name__ == "__main__":
    main()
