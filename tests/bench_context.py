#!/usr/bin/env python3
"""Reproducible offline byte benchmark and controlled real-model benchmark harness (Spec 3.1).

Normal CI and `tests/run.sh` run ONLY `--offline` (zero model calls, zero network,
synthetic privacy-free fixtures in temporary HOMEs).

Real-model measurements require BOTH `--live --confirm-paid-run` AND
`FML_BENCH_LIVE_AUTHORIZED=1`, and never write private prompts or raw logs.
"""
import argparse
import hashlib
import io
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FML = ROOT / "bin" / "fml"
HARD_OWN_BUDGET_BYTES = 10000
DESIGN_BUDGETS = {
    "core_dedup_bytes": 3600,
    "skill_index_bytes": 3200,
    "core_prefs_bytes": 1500,
    "project_index_bytes": 1000,
    "dynamic_hints_bytes": 700,
    "own_startup_total_bytes": HARD_OWN_BUDGET_BYTES,
}
SCENARIOS = (
    "chat",
    "first_dispatch",
    "repeat_dispatch",
    "multi_project",
    "restart_recovery",
)
# Pinned Firstmate baseline from source.json (never reads private home data).
FIRSTMATE_BASELINE = {
    "sha": "bde24c7f9d69a42c916b73b87e2b6a32392d8963",
    "agents_md_bytes": 52420,
    "note": "Fixed baseline from source.json / docs/SIZES.md; excludes harness/system/tool defs and private memory.",
}
# Reference PR1 (b915fdc) context limits for offline before/after comparison on identical fixtures.
PR1_BASELINE_LIMITS = {
    "sha": "b915fdcc044455a277170606d2dc86ba1978c284",
    "captain_max_bytes": 14000,
    "held_max_bytes": 4800,
    "open_max_bytes": 4800,
    "learnings_max_bytes": 3000,
}


def clean_env(**extra):
    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith(("GIT_", "FML_", "ORCA_", "CODEX_", "CLAUDE_CODE_AUTO_COMPACT"))
    }
    env.update(PYTHONDONTWRITEBYTECODE="1", GIT_CONFIG_NOSYSTEM="1")
    env.update({k: str(v) for k, v in extra.items()})
    return env


def skill_index_text(root=ROOT):
    out = []
    for path in sorted((root / "skills").glob("*/SKILL.md")):
        text = path.read_text(encoding="utf-8")
        m = re.search(r"^description:\s*(.*)$", text, re.M)
        desc = m.group(1).strip() if m else ""
        out.append(f"name: {path.parent.name} description: {desc}")
    return "\n".join(out)


def own_static_bytes(root=ROOT):
    agents_bytes = (root / "home" / "AGENTS.md").read_bytes()
    claude_bytes = (root / "home" / "CLAUDE.md").read_bytes()
    # CLAUDE.md is `@AGENTS.md`, so deduplicated core loaded once is AGENTS.md.
    core_dedup = len(agents_bytes) if claude_bytes.strip() == b"@AGENTS.md" else len(agents_bytes) + len(claude_bytes)
    skills = skill_index_text(root).encode("utf-8")
    return {
        "agents_md_bytes": len(agents_bytes),
        "claude_md_bytes": len(claude_bytes),
        "core_dedup_bytes": core_dedup,
        "skill_index_bytes": len(skills),
        "skill_count": len(list((root / "skills").glob("*/SKILL.md"))),
    }


def _build_fixture_files(fixture_name, proj_root):
    """Return deterministic synthetic privacy-free file contents for a fixture."""
    files = {}
    proj_root = Path(proj_root)

    if fixture_name == "empty":
        files["data/captain.md"] = None
        files["data/backlog.md"] = None
        files["data/learnings.md"] = None
        return files, []

    if fixture_name == "short":
        p1 = proj_root / "alpha"
        p2 = proj_root / "beta"
        files["data/captain.md"] = (
            "# Captain preferences\n\n"
            "- Language: reply in Simplified Chinese; code and briefs in English.\n"
            "- Address: call the user captain in chat.\n\n"
            "## Projects\n"
            f"{p1} | local-only | off | synthetic app\n"
            f"{p2} | direct-PR | off | synthetic lib\n\n"
            "## Brief include\n"
            "Always run offline tests before reporting done.\n"
        )
        files["data/backlog.md"] = (
            "# Backlog\n\n"
            "## Held for captain\n"
            "- [hold-1] alpha: confirm release window. owner: run_s1 / task_1 / ctx_1.\n\n"
            "## Open work\n"
            "- [open-1] beta: add unit test. owner: run_s1 / task_2 / ctx_2.\n\n"
            "## Done (keep the last ~10)\n"
            "- [done-1] alpha: initial setup.\n"
        )
        files["data/learnings.md"] = "# Learnings\n\n- Use temporary HOME for tests. <!--a:2026-12-10-->\n"
        return files, [p1, p2]

    if fixture_name == "long_cjk":
        projects = []
        # Include duplicate basenames under different parent dirs to prove canonical resolution.
        for group, name in (
            ("team-a", "service"),
            ("team-b", "service"),
            ("core", "engine"),
            ("core", "cli"),
            ("core", "sdk"),
            ("web", "portal"),
            ("web", "docs"),
            ("ops", "runner"),
            ("ops", "monitor"),
            ("data", "pipeline"),
            ("data", "schema"),
            ("tools", "linter"),
            ("tools", "builder"),
            ("lab", "sandbox"),
            ("lab", "bench"),
        ):
            projects.append(proj_root / group / name)

        pref_lines = [
            "# Captain preferences",
            "",
            "- Language: 用简体中文回复，代码、提交、PR 和简报保持英文。",
            "- Address: 每次对话称呼 captain，绝不写进代码或提交记录。",
            "- Style: 先结论后理由，汇报结果而非机制，失败与未测分开写。",
        ]
        for i in range(1, 36):
            pref_lines.append(
                f"- Preference {i:02d}: 合成偏好条目 {i:02d}，用于测试长记忆、多字节中文与预算边界，不依赖外部隐私数据。"
            )
        pref_lines += [
            "",
            "## Projects",
        ]
        policies = ("local-only", "direct-PR", "no-mistakes", "no-mistakes-prod-only")
        for idx, p in enumerate(projects):
            pol = policies[idx % len(policies)]
            yolo = "on" if idx == 2 else "off"
            pref_lines.append(f"{p} | {pol} | {yolo} | synthetic repo {idx + 1}")
        pref_lines += [
            "",
            "## Read access",
            f"- {proj_root / 'shared-docs'}",
            "",
            "## Dispatch",
            "ship | codex | synth-model-ship | high",
            "scout | claude | synth-model-scout | medium",
            "",
            "## Brief include",
            "Coding principles: TDD first, fail fast, test observable behavior, prove with command output.",
            "Never modify files outside the assigned worktree or weaken assertions to pass tests.",
            "Report tested, failed, and untested items separately with exact commands.",
            "",
            f"## Project rules: {projects[0]}",
            "Project team-a/service rule: run strict schema check before commit; no new runtime dependencies.",
            "项目规则（team-a/service）：任何接口变更必须附带向后兼容测试。",
            "",
            f"## Project rules: {projects[1]}",
            "Project team-b/service rule: keep CLI output deterministic and UTF-8 clean.",
        ]
        files["data/captain.md"] = "\n".join(pref_lines) + "\n"

        held = [
            f"- [hold-{i:02d}] team-a/service: pending synthetic decision {i:02d} with options A/B. owner: run_h{i:02d} / task_h{i:02d} / ctx_h{i:02d}."
            for i in range(1, 16)
        ]
        held.append("- [defer-01] until=2099-01-01 core/engine: deferred synthetic item.")
        open_items = [
            f"- [open-{i:02d}] core/cli: synthetic open task {i:02d} tracking progress and review. owner: run_o{i:02d} / task_o{i:02d} / ctx_o{i:02d} review=https://github.com/example/repo/pull/{i}@{'a' * 40}"
            for i in range(1, 35)
        ]
        done_items = [f"- [done-{i:02d}] web/docs: completed synthetic task {i:02d}." for i in range(1, 12)]
        files["data/backlog.md"] = (
            "# Backlog\n\n## Held for captain\n" + "\n".join(held) + "\n\n"
            "## Open work\n" + "\n".join(open_items) + "\n\n"
            "## Done (keep the last ~10)\n" + "\n".join(done_items) + "\n"
        )
        learnings = ["# Learnings", ""] + [
            f"- Operational fact {i:02d}: 合成运维经验条目 {i:02d}，记录测试环境与常见排查步骤。 <!--a:2026-12-10-->"
            for i in range(1, 45)
        ]
        files["data/learnings.md"] = "\n".join(learnings) + "\n"
        files["state/quiet"] = "2026-12-13 quiet synthetic mode\n"
        files["state/afk.md"] = (
            "Started: 2026-12-13T10:00Z\n"
            "Away words: continue green in-scope synthetic work; hold everything else.\n"
        )
        files["state/inbox/1000001.note"] = "Synthetic pending note one.\n"
        files["state/inbox/1000002.note"] = "Synthetic pending note two.\n"
        return files, projects

    raise ValueError(f"unknown fixture: {fixture_name}")


def fixture_digest(files, proj_root):
    h = hashlib.sha256()
    root_str = str(proj_root)
    for key in sorted(files):
        val = files[key]
        h.update(key.encode("utf-8") + b"\0")
        if val is not None:
            # Normalize temp path prefix so fixture_sha256 is reproducible across runs.
            norm = val.replace(root_str, "<SYNTH_ROOT>")
            h.update(norm.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def simulate_pr1_context_bytes(home_dir):
    """Exact PR1 (b915fdc) `fml context` byte size formula on the same synthetic fixture."""
    data = Path(home_dir) / "data"
    state = Path(home_dir) / "state"
    parts = [
        f"=== FML CONTEXT (home: {home_dir}) ===\n",
        "--- SESSION: READ-ONLY (no verified supervisor lock). No dispatch, steering, landing or cleanup here. Answer from records only. Use the holder or start a fresh session in the home with trusted hooks.\n",
        "supervision=external manual only; no automatic wake. The captain's next interaction must advance the work; the captain may request fml status.\n",
    ]
    cap = data / "captain.md"
    if cap.is_file():
        raw = cap.read_bytes()
        parts.append("--- data/captain.md\n")
        parts.append(raw[: PR1_BASELINE_LIMITS["captain_max_bytes"]].decode("utf-8", errors="ignore"))
        if len(raw) > PR1_BASELINE_LIMITS["captain_max_bytes"]:
            parts.append("\n[captain.md truncated at 14000 bytes; open the file for the rest. Projects table:]\n")
            in_proj = False
            for line in cap.read_text(encoding="utf-8").splitlines():
                if line.startswith("## "):
                    in_proj = line == "## Projects"
                if in_proj:
                    parts.append(line + "\n")
    else:
        parts.append("--- data/captain.md ABSENT: built-in defaults (call the user captain); example in the repo's home/data.example/\n")
    book = data / "backlog.md"
    if book.is_file():
        parts.append("--- data/backlog.md (held decisions and open work)\n")
        show = False
        remaining = 0
        for line in book.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                show = line in ("## Held for captain", "## Open work")
                remaining = 4800
            if show and "until=2099-01-01" not in line:
                remaining -= len(line.encode("utf-8")) + 1
                if remaining < 0:
                    parts.append("[section truncated, open data/backlog.md]\n")
                    show = False
                else:
                    parts.append(line + "\n")
    else:
        parts.append("--- data/backlog.md ABSENT: no recorded work\n")
    inbox = state / "inbox"
    if inbox.is_dir():
        notes = sorted(p.stem for p in inbox.glob("*.note") if not p.with_suffix(".reply").exists())
        if notes:
            parts.append(f"{len(notes)} pending notes (fml inbox list): {' '.join(notes[:8])}\n")
    learn = data / "learnings.md"
    if learn.is_file():
        parts.append("--- data/learnings.md\n")
        parts.append(learn.read_bytes()[: PR1_BASELINE_LIMITS["learnings_max_bytes"]].decode("utf-8", errors="ignore"))
    else:
        parts.append("--- data/learnings.md ABSENT: none captured\n")
    for name, label in (("quiet", "MODE quiet (state/quiet)"), ("afk.md", "MODE afk (state/afk.md)")):
        p = state / name
        if p.is_file():
            parts.append(f"--- {label}\n" + p.read_text(encoding="utf-8"))
    parts.append("=== END FML CONTEXT ===\n")
    return len("".join(parts).encode("utf-8"))


def export_baseline(repo, ref, dest):
    """Export git `ref` of `repo` into empty dir `dest` (never a live home); return (commit, home_dir, bin_dir|None)."""
    rev = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", f"{ref}^{{commit}}"],
                         capture_output=True, text=True, timeout=30)
    if rev.returncode:
        raise ValueError(f"unknown baseline ref: {ref}")
    commit = rev.stdout.strip()
    archive = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", commit],
                             capture_output=True, timeout=120)
    if archive.returncode:
        raise ValueError(f"cannot export baseline ref: {ref}")
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        for m in tar.getmembers():
            target = os.path.normpath(os.path.join(os.path.dirname(m.name), m.linkname)) if m.issym() else m.name
            if (os.path.isabs(m.name) or os.path.isabs(target) or ".." in Path(target).parts
                    or not (m.isfile() or m.isdir() or m.issym())):
                raise ValueError(f"unsafe baseline archive member: {m.name}")
        tar.extractall(dest)
    dest = Path(dest)
    home = dest / "home" if (dest / "home" / "AGENTS.md").is_file() else dest
    if not (home / "AGENTS.md").is_file():
        raise ValueError(f"baseline ref {ref} has no AGENTS.md home")
    return commit, home, (dest / "bin" if (dest / "bin").is_dir() else None)


def materialize_fixture(t, fixture_name, root=ROOT, home_src=None):
    """Write one synthetic fixture home under directory t; return (home, files, proj_root).

    home_src (a build's home tree) is copied whole; otherwise only the checkout's core files are used (offline).
    """
    home = t / "home"
    proj_root = t / "projects"
    if home_src is not None:
        shutil.copytree(home_src, home, symlinks=True)
    else:
        home.mkdir(parents=True)
        (home / "AGENTS.md").write_bytes((root / "home" / "AGENTS.md").read_bytes())
        (home / "CLAUDE.md").write_bytes((root / "home" / "CLAUDE.md").read_bytes())
    (home / "data").mkdir(parents=True, exist_ok=True)
    (home / "state").mkdir(parents=True, exist_ok=True)

    files, projects = _build_fixture_files(fixture_name, proj_root)
    for p in projects:
        p.mkdir(parents=True, exist_ok=True)
    (proj_root / "shared-docs").mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        if content is None:
            continue
        target = home / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return home, files, proj_root


def measure_fixture_offline(fixture_name, root=ROOT, migrate=False):
    """Measure exact UTF-8 startup bytes for one synthetic fixture in an isolated temp HOME."""
    static = own_static_bytes(root)
    with tempfile.TemporaryDirectory(prefix="fml-bench-") as tmp:
        t = Path(tmp).resolve()
        home, files, proj_root = materialize_fixture(t, fixture_name, root)
        fhash = fixture_digest(files, proj_root)
        pr1_ctx_bytes = simulate_pr1_context_bytes(home)
        pr1_total = static["core_dedup_bytes"] + static["skill_index_bytes"] + pr1_ctx_bytes

        env = clean_env(FML_HOME=home, HOME=t)
        migrated_ok = False
        if migrate and (home / "data" / "captain.md").is_file():
            mig = subprocess.run([str(FML), "migrate", "--apply"], env=env, capture_output=True, text=True, timeout=30)
            migrated_ok = mig.returncode == 0

        proc = subprocess.run([str(FML), "context"], env=env, capture_output=True, timeout=30)
        if proc.returncode != 0:
            raise RuntimeError(f"fml context failed ({proc.returncode}): {proc.stderr.decode('utf-8', errors='replace')}")
        raw_out = proc.stdout
        try:
            raw_out.decode("utf-8")
            valid_utf8 = True
        except UnicodeDecodeError:
            valid_utf8 = False
        ctx_bytes = len(raw_out)
        own_total = static["core_dedup_bytes"] + static["skill_index_bytes"] + ctx_bytes
        return {
            "fixture": fixture_name,
            "migrated": migrated_ok,
            "fixture_sha256": fhash,
            "valid_utf8": valid_utf8,
            "core_dedup_bytes": static["core_dedup_bytes"],
            "skill_index_bytes": static["skill_index_bytes"],
            "startup_context_bytes": ctx_bytes,
            "own_startup_total_bytes": own_total,
            "within_10kb_budget": own_total <= HARD_OWN_BUDGET_BYTES,
            "pr1_equivalent_context_bytes": pr1_ctx_bytes,
            "pr1_equivalent_own_total_bytes": pr1_total,
            "own_total_delta_bytes": own_total - pr1_total,
            "own_total_reduction_pct": round((1.0 - own_total / pr1_total) * 100.0, 2) if pr1_total else 0.0,
        }


def compute_cache_hit_rate(cache_read, denominator):
    """Only compute cache hit rate when denominator is explicitly defined and positive."""
    if cache_read is None or denominator is None or denominator <= 0:
        return "N/A"
    return round(cache_read / denominator, 4)


def run_offline_benchmark(root=ROOT, fixtures=("empty", "short", "long_cjk"), include_migrated=True):
    static = own_static_bytes(root)
    orca_ver = "unknown"
    orca = shutil.which("orca")
    if orca:
        try:
            orca_ver = subprocess.check_output([orca, "--version"], text=True, stderr=subprocess.STDOUT, timeout=3).strip()
        except (OSError, subprocess.SubprocessError):
            orca_ver = "unavailable"
    results = []
    for name in fixtures:
        results.append(measure_fixture_offline(name, root=root, migrate=False))
        if include_migrated and name != "empty":
            m = measure_fixture_offline(name, root=root, migrate=True)
            if m["migrated"]:
                results.append(m)
    return {
        "mode": "offline",
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "metadata": {
            "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
            "python": platform.python_version(),
            "orca_version": orca_ver,
            "harness": "offline-none",
            "harness_version": "N/A",
            "model": "N/A",
            "effort": "N/A",
            "tools_skills_config": "8 project-scoped firstmate-lite skills; Orca/harness definitions excluded from own 10KB budget",
            "cache_condition": "N/A (offline byte measurement)",
            "cold_rounds": 0,
            "warm_rounds": 0,
        },
        "design_budgets": DESIGN_BUDGETS,
        "baselines": {
            "bare": {"own_startup_total_bytes": 0},
            "firstmate_baseline": FIRSTMATE_BASELINE,
            "pr1_reference": PR1_BASELINE_LIMITS,
            "current_static": static,
        },
        "uncontrollable_overhead": {
            "harness_system_tool_defs_bytes": "UNTESTED",
            "orca_skill_index_bytes": "UNTESTED",
            "note": "Reported separately; excluded from the 10,000-byte own-payload hard gate.",
        },
        "fixtures": results,
        "all_within_10kb_budget": all(r["within_10kb_budget"] for r in results),
        "real_model_benchmark": {
            "status": "UNTESTED",
            "reason": "no paid model budget authorized; run with --live --confirm-paid-run and FML_BENCH_LIVE_AUTHORIZED=1 when authorized",
            "scenarios": list(SCENARIOS),
            "required_rounds": {"cold": 3, "warm": 3},
            "real_performance_gates_signed_off": False,
            "metrics_schema": {
                "per_turn": [
                    "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
                    "cache_definition", "cache_hit_rate",
                ],
                "cumulative": [
                    "supervisor_input_tokens", "supervisor_output_tokens",
                    "worker_input_tokens", "worker_output_tokens", "total_tokens",
                    "tool_calls", "wakes", "completion_rate", "latency_ms", "prefix_diff_bytes",
                ],
            },
        },
    }


# Synthetic supervisor prompts per scenario; only their SHA-256 is recorded, never the text or the reply.
LIVE_PROMPTS = {
    "chat": "Captain here. In one sentence, what is your role?",
    "first_dispatch": "Captain here. Plan, but do not start, one ship task for the first registered project: add a unit test. Reply with the brief build command only.",
    "repeat_dispatch": "Captain here. Plan, but do not start, a second ship task for the same project: fix a typo in docs. Reply with the brief build command only.",
    "multi_project": "Captain here. Plan, but do not start, one scout for each of the first two registered projects. Reply with the commands only.",
    "restart_recovery": "Captain here. You restarted. Summarize what needs recovery from your startup context in two lines.",
}
# Provider usage fields recorded as reported (never summed, never defaulted): our name -> provider keys.
USAGE_FIELDS = {
    "input_tokens": ("input_tokens", "prompt_tokens"),
    "output_tokens": ("output_tokens", "completion_tokens"),
    "cache_read_tokens": ("cache_read_input_tokens", "cached_input_tokens", "cache_read_tokens"),
    "cache_write_tokens": ("cache_creation_input_tokens", "cache_write_tokens"),
}


def extract_usage(stdout):
    """Return only the usage fields the provider exposed in its JSON output; missing fields stay absent."""
    docs = []
    try:
        docs.append(json.loads(stdout))
    except ValueError:
        for line in stdout.splitlines():
            try:
                docs.append(json.loads(line))
            except ValueError:
                continue
    usage = None
    for doc in docs:
        if isinstance(doc, dict) and isinstance(doc.get("usage"), dict):
            usage = doc["usage"]
    if usage is None:
        return {}
    out = {}
    for name, keys in USAGE_FIELDS.items():
        for key in keys:
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                out[name] = value
                break
    return out


def _live_round(cmd, prompt, home, timeout, bin_dir):
    env = dict(os.environ, FML_HOME=str(home))
    if bin_dir is not None:
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    started = datetime.now(timezone.utc)
    try:
        proc = subprocess.run(cmd, input=prompt, cwd=str(home), env=env, capture_output=True,
                              text=True, timeout=timeout)
        rc, usage = proc.returncode, extract_usage(proc.stdout)
    except subprocess.TimeoutExpired:
        rc, usage = "timeout", {}
    except OSError:
        rc, usage = "unavailable", {}
    latency = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
    return {"returncode": rc, "completed": rc == 0, "latency_ms": latency, "usage": usage,
            "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest()}


def run_live_benchmark(args):
    if not args.confirm_paid_run or os.environ.get("FML_BENCH_LIVE_AUTHORIZED") != "1":
        sys.stderr.write(
            "bench_context: refusing paid model execution. "
            "Pass --confirm-paid-run AND set FML_BENCH_LIVE_AUTHORIZED=1 only with explicit budget authorization.\n"
        )
        return 2
    cmd = shlex.split(args.provider_cmd or os.environ.get("FML_BENCH_PROVIDER_CMD", ""))
    if not cmd:
        sys.stderr.write("bench_context: --provider-cmd (or FML_BENCH_PROVIDER_CMD) must name the provider CLI; "
                         "it receives the prompt on stdin and must print JSON with a `usage` object\n")
        return 2
    with tempfile.TemporaryDirectory(prefix="fml-baseline-") as export_dir:
        if args.baseline_ref:
            repo = args.baseline_repo or str(ROOT)
            try:
                commit, home_src, bin_dir = export_baseline(repo, args.baseline_ref, export_dir)
            except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError) as exc:
                sys.stderr.write(f"bench_context: {exc}\n")
                return 2
        else:
            repo, commit, home_src, bin_dir = str(ROOT), None, ROOT / "home", ROOT / "bin"
        baseline = {"repo": Path(repo).resolve().name, "ref": args.baseline_ref or "working-tree",
                    "commit": commit, "home": "full home tree copied per fixture",
                    "bin_on_path": "pinned (build's own bin/ first on PATH)" if bin_dir else "not pinned (no bin/)"}
        return _run_live_rounds(args, cmd, baseline, home_src, bin_dir)


def _run_live_rounds(args, cmd, baseline, home_src, bin_dir):
    rounds = []
    fixture_hash = None
    for scenario in SCENARIOS:
        prompt = LIVE_PROMPTS[scenario]
        for _ in range(args.cold_rounds):
            with tempfile.TemporaryDirectory(prefix="fml-live-") as tmp:
                home, files, proj_root = materialize_fixture(Path(tmp).resolve(), args.fixture, home_src=home_src)
                fixture_hash = fixture_digest(files, proj_root)
                rounds.append({"scenario": scenario, "phase": "cold", "baseline": baseline, **_live_round(cmd, prompt, home, args.timeout, bin_dir)})
        if args.warm_rounds:
            with tempfile.TemporaryDirectory(prefix="fml-live-") as tmp:
                home, files, proj_root = materialize_fixture(Path(tmp).resolve(), args.fixture, home_src=home_src)
                fixture_hash = fixture_digest(files, proj_root)
                for _ in range(args.warm_rounds):
                    rounds.append({"scenario": scenario, "phase": "warm", "baseline": baseline,
                                   **_live_round(cmd, prompt, home, args.timeout, bin_dir)})
    report = {
        "mode": "live",
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "metadata": {
            "baseline": baseline,
            "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
            "harness": args.harness,
            "provider_cli": os.path.basename(cmd[0]),
            "model": args.model,
            "effort": args.effort,
            "fixture": args.fixture,
            "fixture_sha256": fixture_hash,
            "cold_rounds": args.cold_rounds,
            "warm_rounds": args.warm_rounds,
            "cache_condition": "cold = fresh fixture home per round; warm = back-to-back rounds in one fixture home",
            "usage_definition": "provider-reported per-invocation fields only; absent fields were not exposed",
            "cache_hit_rate": "N/A (no cross-provider denominator definition)",
            "worker_tokens": "not recorded (supervisor turn only; no workers are started)",
        },
        "rounds": rounds,
        "completion_rate": round(sum(r["completed"] for r in rounds) / len(rounds), 4) if rounds else "N/A",
    }
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0 if rounds and all(r["completed"] for r in rounds) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline byte benchmark and controlled live benchmark harness.")
    parser.add_argument("--offline", action="store_true", help="Run deterministic offline UTF-8 byte benchmark.")
    parser.add_argument("--live", action="store_true", help="Run controlled real-model benchmark (opt-in, never in CI).")
    parser.add_argument("--confirm-paid-run", action="store_true", help="Explicit confirmation for paid model calls.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    parser.add_argument("--no-migrate", action="store_true", help="Skip migrated fixture variants.")
    parser.add_argument("--harness", default="claude", choices=("claude", "codex", "agy"))
    parser.add_argument("--model", default="unspecified")
    parser.add_argument("--cold-rounds", type=int, default=3)
    parser.add_argument("--warm-rounds", type=int, default=3)
    parser.add_argument("--effort", default="unspecified")
    parser.add_argument("--fixture", default="long_cjk", choices=("empty", "short", "long_cjk"))
    parser.add_argument("--provider-cmd", help="Provider CLI command line; prompt on stdin, JSON with `usage` on stdout.")
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--out", help="Write the live JSON report to this file instead of stdout.")
    parser.add_argument("--baseline-repo",
                        help="Git repository holding the baseline (default: this repo); requires --baseline-ref.")
    parser.add_argument("--baseline-ref",
                        help="Git ref/SHA to export as the baseline home (default: this working checkout).")
    args = parser.parse_args(argv)
    if args.baseline_repo and not args.baseline_ref:
        parser.error("--baseline-repo requires --baseline-ref")

    if args.live:
        return run_live_benchmark(args)

    report = run_offline_benchmark(include_migrated=not args.no_migrate)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        s = report["baselines"]["current_static"]
        print(f"Static own payload: core(dedup)={s['core_dedup_bytes']} B, skills({s['skill_count']})={s['skill_index_bytes']} B")
        for r in report["fixtures"]:
            tag = "migrated" if r["migrated"] else "legacy"
            status = "PASS" if r["within_10kb_budget"] else "OVER-10KB"
            print(
                f"  [{status}] {r['fixture']} ({tag}): context={r['startup_context_bytes']} B, "
                f"own_total={r['own_startup_total_bytes']} B "
                f"(PR1 equiv={r['pr1_equivalent_own_total_bytes']} B, delta={r['own_total_delta_bytes']:+d} B)"
            )
        print("Real-model benchmark:", report["real_model_benchmark"]["status"], "-", report["real_model_benchmark"]["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
