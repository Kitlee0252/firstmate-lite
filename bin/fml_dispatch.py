#!/usr/bin/env python3
"""Rule-closed dispatch, UUIDv4 WAL intent recovery, and Orca lifecycle release (Spec 4.2, 4.3).

Stdlib only. Every dispatch path goes through fml_rules.verify_brief (PR2 rule closure)
and never bypasses project/target/lock gates.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

UUID4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
INTENT_LINE_RE = re.compile(r"(?m)^FML-Intent:\s*([0-9a-f-]{36})\s*$")
KEY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
SETTLED_STATES = {"succeeded", "failed", "cancelled", "canceled", "abandoned"}
BAD_LIVENESS = {"live", "unverifiable", "unknown", "lost"}
MAX_RELEASE_ATTEMPTS = 3  # 1 initial + max 2 retries without --retry-request


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_str(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _rules_digest(header):
    return _sha256_str(f"{header['global-rules-sha256']}:{header['project-rules-sha256']}")


def _intents_dir(state_dir):
    idir = Path(state_dir) / "intents"
    if idir.is_symlink() or (idir.exists() and not idir.is_dir()):
        raise ValueError("state/intents must be a regular directory")
    idir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(idir, 0o700)
    return idir


def _intents_lock(state_dir):
    lpath = Path(state_dir) / ".intents.lock"
    lpath.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lpath), os.O_CREAT | os.O_RDWR, 0o600)
    os.chmod(str(lpath), 0o600)
    return os.fdopen(fd, "a+")


def _wal_path(state_dir, intent_id):
    if not UUID4_RE.fullmatch(str(intent_id)):
        raise ValueError(f"invalid UUIDv4 intent_id: {intent_id}")
    return _intents_dir(state_dir) / f"{intent_id}.json"


def _staged_brief_path(state_dir, intent_id):
    if not UUID4_RE.fullmatch(str(intent_id)):
        raise ValueError(f"invalid UUIDv4 intent_id: {intent_id}")
    return _intents_dir(state_dir) / f"{intent_id}.brief.md"


def _create_wal_exclusive(state_dir, record, fml_state):
    """Create state/intents/<uuidv4>.json with O_CREAT|O_EXCL, 0600, fsync file and dir."""
    path = _wal_path(state_dir, record["intent_id"])
    raw = (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.write(fd, raw)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(str(path), 0o600)
    fml_state.fsync_dir(path.parent)
    return path


def _save_wal(state_dir, record, fml_state):
    record["updated_at"] = _utc_now()
    path = _wal_path(state_dir, record["intent_id"])
    raw = (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fml_state.atomic_write_bytes(path, raw, mode=0o600)
    return path


def _load_wal(state_dir, intent_id):
    path = _wal_path(state_dir, intent_id)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"intent WAL not found: {intent_id}")
    obj = json.loads(path.read_bytes().decode("utf-8"))
    if not isinstance(obj, dict) or obj.get("intent_id") != intent_id:
        raise ValueError(f"malformed intent WAL: {intent_id}")
    return obj


def _embed_intent_token(brief_text, intent_id):
    """Embed `FML-Intent: <uuidv4>` outside the FML-RULES block without altering kind or rule bytes."""
    if INTENT_LINE_RE.search(brief_text):
        existing = INTENT_LINE_RE.findall(brief_text)
        if existing == [intent_id]:
            return brief_text
        raise ValueError("brief already contains a conflicting FML-Intent header")
    marker = "Never address the captain."
    if marker in brief_text:
        return brief_text.replace(marker, f"{marker}\nFML-Intent: {intent_id}", 1)
    idx = brief_text.find("<!-- FML-RULES-BEGIN")
    if idx != -1:
        return brief_text[:idx] + f"FML-Intent: {intent_id}\n\n" + brief_text[idx:]
    return f"FML-Intent: {intent_id}\n" + brief_text


def _run_orca_mutation(cli, args, timeout=None):
    """Execute a mutating Orca CLI command with `--json` and parse any JSON envelope even on rc != 0.

    Returns dict(rc, obj, error_kind, detail). Never invents a requestId or parses with regex.
    """
    if not cli or os.path.realpath(cli) != cli:
        return {"rc": None, "obj": None, "error_kind": "cli_unavailable", "detail": "Orca CLI unavailable"}
    t = timeout or float(os.environ.get("FML_QUERY_TIMEOUT", 30))
    try:
        proc = subprocess.run(
            [cli, *args, "--json"],
            capture_output=True,
            env=dict(os.environ, ORCA_CLI_COMMAND=cli),
            timeout=t,
        )
    except subprocess.TimeoutExpired:
        return {"rc": None, "obj": None, "error_kind": "timeout", "detail": "Orca command timed out"}
    except OSError as exc:
        return {"rc": None, "obj": None, "error_kind": "exec_error", "detail": str(exc)}

    if proc.returncode < 0:
        return {"rc": proc.returncode, "obj": None, "error_kind": "signal", "detail": f"killed by signal {-proc.returncode}"}

    raw = proc.stdout or b""
    if not raw.strip():
        return {"rc": proc.returncode, "obj": None, "error_kind": "empty_stdout", "detail": f"empty stdout (rc={proc.returncode})"}
    if len(raw) > 8 * 1024 * 1024:
        return {"rc": proc.returncode, "obj": None, "error_kind": "oversized_stdout", "detail": "oversized JSON output"}
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return {"rc": proc.returncode, "obj": None, "error_kind": "malformed_json", "detail": "malformed JSON stdout"}
    if not isinstance(obj, dict):
        return {"rc": proc.returncode, "obj": None, "error_kind": "invalid_envelope", "detail": "JSON root is not an object"}
    return {"rc": proc.returncode, "obj": obj, "error_kind": None, "detail": None}


def _extract_worker_state_and_liveness(data):
    worker = data.get("worker") if isinstance(data.get("worker"), dict) else {}
    dispatch = data.get("dispatch") if isinstance(data.get("dispatch"), dict) else {}
    proj = data.get("projection") if isinstance(data.get("projection"), dict) else {}
    verdict_obj = proj.get("liveness") if isinstance(proj.get("liveness"), dict) else {}
    state = worker.get("state") or dispatch.get("status") or data.get("state")
    liveness = data.get("liveness")
    verdict = verdict_obj.get("verdict")
    res_obj = proj.get("resource") if isinstance(proj.get("resource"), dict) else {}
    term_res = data.get("terminalResource") if isinstance(data.get("terminalResource"), dict) else {}
    server = data.get("server") if isinstance(data.get("server"), dict) else {}
    term_state = data.get("terminalState") or res_obj.get("terminalState") or term_res.get("releaseState")
    host = (proj.get("host") or {}).get("id") if isinstance(proj.get("host"), dict) else None
    host = host or server.get("name")
    return state, liveness, verdict, term_state, host


# ------------------------------------------------------------ shared guards (4.3)

def check_retry_placement(dispatch_id, on_vals, env_vals, orca_json_fn):
    """Verify `--retry-of` target is settled, not live/unverifiable, and host/placement matches."""
    reply = orca_json_fn("orchestration", "worker-show", "--dispatch", dispatch_id, "--full")
    data = reply["data"]
    if data is None:
        raise ValueError(f"cannot verify retried dispatch {dispatch_id} via worker-show; fail closed")
    state, liveness, verdict, _term_state, orig_host = _extract_worker_state_and_liveness(data)
    if liveness in BAD_LIVENESS or verdict in BAD_LIVENESS or state not in SETTLED_STATES:
        raise ValueError(
            f"refusing retry of dispatch {dispatch_id}: worker is not safely settled "
            f"(state={state}, liveness={liveness}, verdict={verdict})"
        )
    if not orig_host or not isinstance(orig_host, str):
        raise ValueError(
            f"refusing retry of dispatch {dispatch_id}: cannot determine original host from worker-show "
            "(no projection.host.id or server.name); start a new dispatch without --retry-of instead"
        )
    if orig_host != "local":
        if not on_vals or on_vals[0] != orig_host:
            raise ValueError(
                f"retry placement mismatch: dispatch {dispatch_id} ran on host {orig_host}; "
                f"pass explicit --on {orig_host} instead of defaulting to local"
            )
    else:
        req_host = on_vals[0] if on_vals else (env_vals[0] if env_vals else "local")
        if req_host != "local":
            raise ValueError(
                f"retry placement mismatch: dispatch {dispatch_id} ran on local, got host {req_host}"
            )
    return data


def check_task_unblock_allowed(task_id, run_id, orca_json_fn):
    """Conservative #50022 guard: refuse automatic `task-update --status ready` on blocked/unverifiable tasks."""
    args = ("orchestration", "task-list") + (("--run", run_id) if run_id else ()) + ("--full",)
    reply = orca_json_fn(*args)
    data = reply["data"]
    if data is None:
        raise ValueError("cannot verify task status before --status ready; fail closed")
    for item in data.get("tasks", []):
        if (item.get("id") or item.get("taskId")) == task_id:
            if item.get("status") == "blocked":
                raise ValueError(
                    f"task {task_id} is blocked; do not automatically transition a blocked task to ready "
                    "without confirming the blocking condition is cleared"
                )
            return
    raise ValueError(f"task {task_id} not found in task-list; refusing --status ready")


def _verify_spec(spec_text, cmd, ctx, check_cli=True):
    """Apply the same landing gate and rule closure as a direct worker-start."""
    ctx["landing_gate"](spec_text)
    return ctx["fml_rules"].verify_brief(
        spec_text, cmd, ctx["data_dir"], ctx["delivery_policy"], ctx["ship_mode"],
        check_cli=check_cli, orca_repos=ctx["orca_repos"],
    )


# ------------------------------------------------------------ receipt handling

def _parse_start_outcome(outcome):
    """Classify structured worker-start JSON response without guessing or regex."""
    obj = outcome["obj"]
    if obj is None:
        return {
            "kind": "unknown",
            "reason": outcome["detail"] or outcome["error_kind"],
        }

    # Case 1: ok=False RPC/runtime error envelope
    if obj.get("ok") is not True:
        err = obj.get("error") if isinstance(obj.get("error"), dict) else {}
        code = err.get("code") or "error"
        msg = err.get("message") or code
        data = err.get("data") if isinstance(err.get("data"), dict) else {}
        rec = data.get("recovery") if isinstance(data.get("recovery"), dict) else {}
        req_id = data.get("orchestrationRequestId") or rec.get("orchestrationRequestId")
        disp_id = rec.get("dispatchId")
        disposition = rec.get("disposition")
        if disposition == "not_sent" and req_id:
            return {
                "kind": "not_sent",
                "orca_request_id": req_id,
                "reason": msg,
                "code": code,
            }
        # Only unambiguous pre-flight validation errors without requestId/dispatchId/recovery are definitively_failed
        if code in ("invalid_argument", "validation_error") and not req_id and not disp_id and not rec:
            return {
                "kind": "definitively_failed",
                "reason": f"{code}: {msg}",
                "code": code,
            }
        return {
            "kind": "unknown",
            "orca_request_id": req_id,
            "dispatch_id": disp_id,
            "reason": f"{code}: {msg}",
            "code": code,
        }

    # Case 2: ok=True structured result envelope
    res = obj.get("result")
    if not isinstance(res, dict):
        return {"kind": "unknown", "reason": "missing result object in worker-start receipt"}

    state = res.get("state")
    run_id = res.get("runId") or ((res.get("run") or {}).get("id") if isinstance(res.get("run"), dict) else None)
    task_id = res.get("taskId")
    disp_id = res.get("dispatchId")
    req_id = (res.get("mutation") or {}).get("requestId") if isinstance(res.get("mutation"), dict) else None
    residual = res.get("residualResources") if isinstance(res.get("residualResources"), list) else []
    turn_start = res.get("turnStart")
    stage = res.get("stage")
    last_err = res.get("lastError")

    if state == "failed":
        if residual:
            return {
                "kind": "residual_failed",
                "run_id": run_id,
                "task_id": task_id,
                "dispatch_id": disp_id,
                "orca_request_id": req_id,
                "residual_resources": residual,
                "reason": last_err or "worker-start failed with residual resources",
            }
        return {
            "kind": "unknown",
            "run_id": run_id,
            "task_id": task_id,
            "dispatch_id": disp_id,
            "orca_request_id": req_id,
            "reason": last_err or "worker-start failed",
        }

    is_unobserved = (
        turn_start == "unobserved"
        or stage == "turn_start_unobserved"
        or (state == "outcome_unknown" and turn_start == "unobserved")
    )
    if state in ("ready", "starting") or is_unobserved:
        if run_id and task_id and disp_id:
            return {
                "kind": "started",
                "state": state,
                "run_id": run_id,
                "task_id": task_id,
                "dispatch_id": disp_id,
                "orca_request_id": req_id,
                "diagnostic": "start_unconfirmed" if is_unobserved else None,
            }

    return {
        "kind": "unknown",
        "run_id": run_id,
        "task_id": task_id,
        "dispatch_id": disp_id,
        "orca_request_id": req_id,
        "residual_resources": residual,
        "reason": last_err or f"unexpected worker-start state={state}",
    }


def _finalize_link(wal, parsed, ctx, extra=None):
    """Verify expected scope consistency, link data/backlog.md, and transition WAL to linked."""
    exp_run = (wal.get("expected") or {}).get("run")
    run_id = parsed["run_id"]
    task_id = parsed["task_id"]
    disp_id = parsed["dispatch_id"]
    req_id = parsed.get("orca_request_id") or wal.get("orca_request_id")
    diagnostic = parsed.get("diagnostic")

    if exp_run and run_id != exp_run:
        wal["phase"] = "unknown"
        wal["run_id"] = run_id
        wal["task_id"] = task_id
        wal["dispatch_id"] = disp_id
        wal["orca_request_id"] = req_id
        wal["last_error"] = f"run mismatch: expected {exp_run}, got {run_id}"
        _save_wal(ctx["state_dir"], wal, ctx["fml_state"])
        return False, wal

    wal["run_id"] = run_id
    wal["task_id"] = task_id
    wal["dispatch_id"] = disp_id
    wal["orca_request_id"] = req_id
    wal["diagnostic"] = diagnostic

    try:
        ctx["fml_state"].update_goal_link(
            ctx["data_dir"],
            goal_id=wal["goal_id"],
            project_id=wal["project_id"],
            delivery=wal["delivery"],
            base=(wal.get("expected") or {}).get("base"),
            placement=(wal.get("expected") or {}).get("placement"),
            run_id=run_id,
            task_id=task_id,
            dispatch_id=disp_id,
            intent_id=wal["intent_id"],
        )
    except (OSError, ValueError) as exc:
        wal["phase"] = "unknown"
        wal["last_error"] = f"backlog link write failed: {exc}"
        _save_wal(ctx["state_dir"], wal, ctx["fml_state"])
        return False, wal

    wal["phase"] = "linked"
    wal["last_error"] = None
    if extra:
        wal.update(extra)
    _save_wal(ctx["state_dir"], wal, ctx["fml_state"])
    return True, wal


def _execute_wal_submission(wal, orca_cmd, ctx):
    """Transition WAL to submitting, invoke Orca worker-start, and persist structured receipt."""
    try:
        ctx["fml_state"].check_goal_linkable(ctx["data_dir"], wal["goal_id"])
    except (OSError, ValueError) as exc:
        wal["phase"] = "definitively_failed"
        wal["last_error"] = f"goal cannot be linked; not submitted: {exc}"
        _save_wal(ctx["state_dir"], wal, ctx["fml_state"])
        return False, wal

    wal["phase"] = "submitting"
    wal["orca_command"] = list(orca_cmd)
    _save_wal(ctx["state_dir"], wal, ctx["fml_state"])

    outcome = _run_orca_mutation(ctx["cli"], [*orca_cmd, "--full"])
    parsed = _parse_start_outcome(outcome)
    kind = parsed["kind"]

    if kind == "started":
        return _finalize_link(wal, parsed, ctx)

    if kind == "not_sent":
        wal["phase"] = "unknown"
        wal["orca_request_id"] = parsed["orca_request_id"]
        wal["recovery_note"] = "not_sent"
        wal["last_error"] = parsed["reason"]
        _save_wal(ctx["state_dir"], wal, ctx["fml_state"])
        return False, wal

    if kind == "definitively_failed":
        wal["phase"] = "definitively_failed"
        wal["last_error"] = parsed["reason"]
        _save_wal(ctx["state_dir"], wal, ctx["fml_state"])
        return False, wal

    if kind == "residual_failed":
        wal["phase"] = "unknown"
        wal["run_id"] = parsed.get("run_id") or wal.get("run_id")
        wal["task_id"] = parsed.get("task_id") or wal.get("task_id")
        wal["dispatch_id"] = parsed.get("dispatch_id") or wal.get("dispatch_id")
        wal["orca_request_id"] = parsed.get("orca_request_id") or wal.get("orca_request_id")
        wal["residual_resources"] = parsed.get("residual_resources") or []
        wal["last_error"] = parsed["reason"]
        _save_wal(ctx["state_dir"], wal, ctx["fml_state"])
        return False, wal

    # Unknown outcome: persist any observed IDs, never retry automatically
    wal["phase"] = "unknown"
    for k in ("run_id", "task_id", "dispatch_id", "orca_request_id"):
        if parsed.get(k):
            wal[k] = parsed[k]
    if parsed.get("residual_resources"):
        wal["residual_resources"] = parsed["residual_resources"]
    wal["last_error"] = parsed.get("reason") or "unknown dispatch outcome"
    _save_wal(ctx["state_dir"], wal, ctx["fml_state"])
    return False, wal


# ------------------------------------------------------------ fml dispatch

def _build_orca_worker_start_cmd(header, a, staged_path, resolved_run):
    host = a.host or header["host"]
    repo = a.repo or header["repo"]
    worktree = a.worktree or header["worktree"]
    base = a.base or header["base"]
    prof_agent, prof_model, prof_effort = header["profile"].split("|")
    agent = a.agent or (None if prof_agent == "-" else prof_agent)
    model = a.model or (None if prof_model == "-" else prof_model)
    effort = a.effort or (None if prof_effort == "-" else prof_effort)

    cmd = ["orchestration", "worker-start"]
    if host != "local":
        cmd += ["--on", host]
    else:
        cmd += ["--environment", "local"]

    if a.task:
        cmd += ["--task", a.task]
    else:
        cmd += ["--spec-file", str(staged_path)]
    if a.retry_of:
        cmd += ["--retry-of", a.retry_of]
    if worktree and worktree != "-":
        cmd += ["--worktree", worktree]
    if repo and repo != "-":
        cmd += ["--repo", repo]
    if base and base != "-":
        cmd += ["--base-branch", base]
    if agent:
        cmd += ["--agent", agent]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    if resolved_run:
        cmd += ["--run", resolved_run]
    if a.terminal:
        cmd += ["--terminal", a.terminal]
    if a.deps:
        cmd += ["--deps", a.deps]
    if a.parent:
        cmd += ["--parent", a.parent]
    if a.task_title:
        cmd += ["--task-title", a.task_title]
    if a.keep_open:
        cmd += ["--keep-open"]
    return cmd, {
        "run": resolved_run,
        "host": host,
        "repo": repo,
        "worktree": worktree,
        "base": base,
        "placement": f"{host}/{worktree}",
    }


def _emit_result(obj, as_json):
    if as_json:
        sys.stdout.write(json.dumps(obj, indent=2, sort_keys=True) + "\n")
    else:
        parts = [f"intent={obj.get('intent_id')}", f"phase={obj.get('phase')}"]
        if obj.get("action"):
            parts.append(f"action={obj['action']}")
        if obj.get("run_id"):
            parts.append(f"run={obj['run_id']}")
        if obj.get("task_id"):
            parts.append(f"task={obj['task_id']}")
        if obj.get("dispatch_id"):
            parts.append(f"dispatch={obj['dispatch_id']}")
        if obj.get("diagnostic"):
            parts.append(f"diagnostic={obj['diagnostic']}")
        if obj.get("last_error"):
            parts.append(f"error={obj['last_error']}")
        sys.stdout.write(" ".join(parts) + "\n")


def dispatch_command(args, ctx):
    if not ctx["holds_lock"]():
        raise ValueError("this session does not hold the supervisor lock; fml dispatch refused")

    p = argparse.ArgumentParser(prog="fml dispatch")
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--project")
    target.add_argument("--no-project", action="store_true")
    p.add_argument("--brief", required=True)
    p.add_argument("--goal")
    p.add_argument("--task")
    p.add_argument("--retry-of", dest="retry_of")
    p.add_argument("--run")
    p.add_argument("--worktree")
    p.add_argument("--repo")
    p.add_argument("--base")
    p.add_argument("--host")
    p.add_argument("--agent")
    p.add_argument("--model")
    p.add_argument("--effort")
    p.add_argument("--terminal")
    p.add_argument("--deps")
    p.add_argument("--parent")
    p.add_argument("--task-title", dest="task_title")
    p.add_argument("--keep-open", dest="keep_open", action="store_true")
    p.add_argument("--intent")
    p.add_argument("--json", dest="as_json", action="store_true")
    a = p.parse_args(args)

    fml_rules = ctx["fml_rules"]
    fml_state = ctx["fml_state"]
    data_dir = ctx["data_dir"]
    state_dir = ctx["state_dir"]

    if a.retry_of and not a.task:
        raise ValueError("--retry-of requires --task naming the stored Task")
    if a.run and not ctx["identifier"](a.run):
        raise ValueError(f"invalid --run id: {a.run}")
    if a.task and not ctx["identifier"](a.task):
        raise ValueError(f"invalid --task id: {a.task}")
    if a.retry_of and not ctx["identifier"](a.retry_of):
        raise ValueError(f"invalid --retry-of id: {a.retry_of}")

    intent_id = a.intent or str(uuid.uuid4())
    if not UUID4_RE.fullmatch(intent_id):
        raise ValueError("--intent must be a valid UUIDv4")
    goal_id = a.goal or intent_id
    if not KEY_RE.fullmatch(goal_id):
        raise ValueError(f"invalid --goal id: {goal_id}")

    # Load and validate brief against PR2 rule closure FIRST
    brief_path = Path(os.path.realpath(os.path.expanduser(a.brief)))
    if not brief_path.is_file():
        raise ValueError(f"brief file not found: {a.brief}")
    brief_text = brief_path.read_text(encoding="utf-8")

    # Preliminary rule verification (check_cli=False) to extract canonical header and verify project match
    pre_header = _verify_spec(brief_text, [], ctx, check_cli=False)
    if a.no_project:
        if pre_header["project-id"] != fml_rules.NO_PROJECT:
            raise ValueError("brief is bound to a project; omit --no-project and pass --project")
    else:
        entries, _ = fml_rules.load_projects(data_dir)
        entry = fml_rules.resolve_project(entries, a.project)
        if pre_header["project-id"] != entry.slug:
            raise ValueError(f"brief project-id {pre_header['project-id']} does not match --project {entry.slug}")

    # Resolve expected run safely
    resolved_run = a.run
    if not resolved_run:
        cur = ctx["orca_json"]("orchestration", "run-current")
        if cur["data"] is not None and cur["kind"] == "ok_data":
            sup_mode, _ = ctx["supervision"]()
            if sup_mode == "managed":
                resolved_run = cur["data"]["runId"]
            else:
                # External/degraded: only adopt if already recorded in this home
                _, active_runs, hist_runs, _ = fml_state.parse_backlog(data_dir / "backlog.md", ctx["until"])
                if cur["data"]["runId"] in (active_runs | hist_runs):
                    resolved_run = cur["data"]["runId"]

    # Retry placement & liveness guard (Spec 4.3)
    if a.retry_of:
        host_val = a.host or pre_header["host"]
        on_vals = [host_val] if host_val != "local" else []
        env_vals = ["local"] if host_val == "local" else []
        check_retry_placement(a.retry_of, on_vals, env_vals, ctx["orca_json"])

    staged_path = _staged_brief_path(state_dir, intent_id)
    orca_cmd, expected = _build_orca_worker_start_cmd(pre_header, a, staged_path, resolved_run)

    # Embed exact-token FML-Intent outside FML-RULES block and re-verify full rule closure with check_cli=True
    staged_text = _embed_intent_token(brief_text, intent_id)
    if a.task:
        stored_spec = ctx["fetch_stored_spec"](a.task, run_id=resolved_run)
        header = _verify_spec(stored_spec, orca_cmd, ctx)
    else:
        header = _verify_spec(staged_text, orca_cmd, ctx)
    if a.terminal:
        ctx["dispatch_target_gate"](header, [a.terminal])

    operation = "retry" if a.retry_of else ("reuse_task" if a.task else "new")
    brief_sha = _sha256_str(brief_text)
    rules_sha = _rules_digest(header)

    with _intents_lock(state_dir) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        all_intents, unresolved, intent_errs = fml_state.scan_intents(state_dir)
        if intent_errs:
            raise ValueError("corrupted or unreadable WAL in state/intents; inspect before dispatching")

        # Idempotent replay for the exact same --intent
        existing_same = next((it for it in all_intents if it.get("intent_id") == intent_id), None)
        if existing_same is not None:
            if existing_same.get("phase") == "linked":
                _emit_result(existing_same, a.as_json)
                return 0
            if existing_same.get("phase") in ("submitting", "unknown"):
                raise ValueError(
                    f"intent {intent_id} is unresolved (phase={existing_same.get('phase')}); "
                    f"run `fml recover {intent_id}` first"
                )
            if existing_same.get("phase") == "prepared":
                if (existing_same.get("brief_sha256") != brief_sha
                        or existing_same.get("rules_sha256") != rules_sha
                        or existing_same.get("expected") != expected):
                    raise ValueError(f"prepared intent {intent_id} scope or rules mismatch; refuse reuse")
                wal = existing_same
            else:
                raise ValueError(f"intent {intent_id} already exists in phase={existing_same.get('phase')}")
        else:
            # Pause any new dispatch for the same goal_id or task_id while an unresolved intent exists
            for u in unresolved:
                if u.get("goal_id") == goal_id:
                    raise ValueError(
                        f"unresolved intent {u['intent_id']} (phase={u['phase']}) already open for goal {goal_id}; "
                        f"run `fml recover {u['intent_id']}` before dispatching again"
                    )
                if a.task and u.get("task_id") == a.task:
                    raise ValueError(
                        f"unresolved intent {u['intent_id']} (phase={u['phase']}) already open for task {a.task}; "
                        f"run `fml recover {u['intent_id']}` first"
                    )

            # Write staged brief (only for new tasks; stored task already lives in Orca)
            if not a.task:
                fml_state.atomic_write_bytes(staged_path, staged_text.encode("utf-8"), mode=0o600)

            now = _utc_now()
            wal = {
                "schema_version": 1,
                "intent_id": intent_id,
                "goal_id": goal_id,
                "project_id": header["project-id"],
                "project_path": header["project-path"],
                "kind": header["kind"],
                "delivery": header["delivery"],
                "operation": operation,
                "expected": expected,
                "brief_path": str(brief_path),
                "staged_brief_path": str(staged_path) if not a.task else None,
                "brief_sha256": brief_sha,
                "rules_sha256": rules_sha,
                "global_rules_sha256": header["global-rules-sha256"],
                "project_rules_sha256": header["project-rules-sha256"],
                "created_at": now,
                "updated_at": now,
                "phase": "prepared",
                "orca_request_id": None,
                "orca_command": list(orca_cmd),
                "task_id": a.task,
                "dispatch_id": None,
                "run_id": None,
                "diagnostic": None,
                "residual_resources": [],
                "last_error": None,
                "recovery_note": None,
            }
            _create_wal_exclusive(state_dir, wal, fml_state)

        ok, final_wal = _execute_wal_submission(wal, orca_cmd, ctx)
        _emit_result(final_wal, a.as_json)
        return 0 if ok else 1


# ------------------------------------------------------------ fml recover (Spec 4.2)

def _scoped_recovery_runs(wal, ctx):
    """Collect candidate runs scoped to this home + intent's expected run."""
    runs = set()
    exp_run = (wal.get("expected") or {}).get("run")
    if exp_run and ctx["identifier"](exp_run):
        runs.add(exp_run)
    if wal.get("run_id") and ctx["identifier"](wal["run_id"]):
        runs.add(wal["run_id"])
    _, active_runs, _, _ = ctx["fml_state"].parse_backlog(ctx["data_dir"] / "backlog.md", ctx["until"])
    runs.update(active_runs)
    cur = ctx["orca_json"]("orchestration", "run-current")
    complete_binding = True
    if cur["data"] is None:
        complete_binding = False
    elif cur["kind"] == "ok_data":
        sup_mode, _ = ctx["supervision"]()
        if sup_mode == "managed":
            runs.add(cur["data"]["runId"])
        elif cur["data"]["runId"] in active_runs:
            runs.add(cur["data"]["runId"])
    return sorted(runs), complete_binding


def _scan_orca_for_intent(wal, ctx):
    """Search scoped Runs for exact `FML-Intent: <intent_id>` token in task specs + matching worker dispatches."""
    intent_id = wal["intent_id"]
    runs, binding_ok = _scoped_recovery_runs(wal, ctx)
    complete = binding_ok and bool(runs)
    errors = []
    matched_tasks = []
    workers_by_task = {}

    for run_id in runs:
        t_reply = ctx["orca_json"]("orchestration", "task-list", "--run", run_id, "--full")
        if t_reply["data"] is None:
            complete = False
            errors.append(f"{run_id}/tasks-{t_reply['error_code']}")
            continue
        for t in t_reply["data"]["tasks"]:
            spec = t.get("spec") or ""
            tid = t.get("id") or t.get("taskId")
            t_run = t.get("run_id") or t.get("runId") or run_id
            matched_token = intent_id in INTENT_LINE_RE.findall(spec)
            matched_id = bool(wal.get("task_id") and tid == wal["task_id"])
            if matched_token or matched_id:
                matched_tasks.append({
                    "task_id": tid,
                    "run_id": t_run,
                    "status": t.get("status"),
                    "spec": spec,
                    "matched_by": "intent_token" if matched_token else "task_id",
                })

        snap = ctx["fml_state"].query_run(run_id, ctx["orca_json"])
        if snap["errors"]:
            complete = False
            errors.extend(f"{run_id}/{c}" for c in sorted(snap["error_codes"]))
        for w in snap["workers_list"]:
            wt = w.get("taskId")
            if wt:
                workers_by_task.setdefault((run_id, wt), []).append(w)

    return matched_tasks, workers_by_task, complete, errors


def _plan_recovery(wal, ctx):
    """Evaluate the 8-row Spec 4.2 recovery decision table for one WAL intent."""
    intent_id = wal["intent_id"]
    phase = wal.get("phase")

    if phase == "linked":
        return {"intent_id": intent_id, "phase": "linked", "action": "already_linked", "wal": wal}

    if phase == "definitively_failed":
        return {"intent_id": intent_id, "phase": phase, "action": "definitively_failed", "wal": wal}

    # Row 1: prepared (provably before submitting)
    if phase == "prepared":
        return {"intent_id": intent_id, "phase": phase, "action": "can_submit_once", "wal": wal}

    # Row 6: residual resources -> retain and report, never auto-clean
    if wal.get("residual_resources"):
        return {
            "intent_id": intent_id,
            "phase": phase,
            "action": "retain_and_report",
            "residual_resources": wal["residual_resources"],
            "reason": "residual resources present from failed start; retain and inspect manually",
            "wal": wal,
        }

    # Row 7: provably not_sent with requestId -> replay_request with --retry-request
    if wal.get("recovery_note") == "not_sent" and wal.get("orca_request_id") and not wal.get("dispatch_id"):
        return {
            "intent_id": intent_id,
            "phase": phase,
            "action": "replay_request",
            "orca_request_id": wal["orca_request_id"],
            "wal": wal,
        }

    # Check request-show when we have an orca_request_id (Orca 1.4.305)
    req_state = None
    if wal.get("orca_request_id"):
        rq = ctx["orca_json"]("orchestration", "request-show", "--request", wal["orca_request_id"])
        if rq["data"] is not None:
            req_state = rq["data"].get("state")

    # Fast path: WAL already captured dispatch_id + task_id + run_id (e.g. backlog write IO failure)
    if wal.get("dispatch_id") and wal.get("task_id") and wal.get("run_id"):
        exp_run = (wal.get("expected") or {}).get("run")
        if exp_run and wal["run_id"] != exp_run:
            return {
                "intent_id": intent_id,
                "phase": phase,
                "action": "conflict",
                "reason": f"recorded run {wal['run_id']} does not match expected run {exp_run}",
                "wal": wal,
            }
        ws = ctx["orca_json"]("orchestration", "worker-show", "--dispatch", wal["dispatch_id"], "--full")
        if ws["data"] is not None:
            return {
                "intent_id": intent_id,
                "phase": phase,
                "action": "link_existing",
                "run_id": wal["run_id"],
                "task_id": wal["task_id"],
                "dispatch_id": wal["dispatch_id"],
                "request_state": req_state,
                "wal": wal,
            }

    # Scan scoped Orca runs for exact FML-Intent token
    matched_tasks, workers_by_task, complete, scan_errors = _scan_orca_for_intent(wal, ctx)

    # Row 4: multiple matches -> conflict
    if len(matched_tasks) > 1:
        return {
            "intent_id": intent_id,
            "phase": phase,
            "action": "conflict",
            "reason": f"multiple matching tasks found ({len(matched_tasks)}); preserve all resources and inspect",
            "matches": [{"run_id": m["run_id"], "task_id": m["task_id"]} for m in matched_tasks],
            "wal": wal,
        }

    if len(matched_tasks) == 1:
        m = matched_tasks[0]
        exp_run = (wal.get("expected") or {}).get("run")
        # Row 4: wrong run / scope / rule hash mismatch -> conflict
        if exp_run and m["run_id"] != exp_run:
            return {
                "intent_id": intent_id,
                "phase": phase,
                "action": "conflict",
                "reason": f"matched task {m['task_id']} in run {m['run_id']} != expected run {exp_run}",
                "wal": wal,
            }
        try:
            hdr, _, _ = ctx["fml_rules"].parse_rule_block(m["spec"])
        except ValueError as exc:
            return {
                "intent_id": intent_id,
                "phase": phase,
                "action": "conflict",
                "reason": f"matched task {m['task_id']} has invalid FML-RULES block: {exc}",
                "wal": wal,
            }
        if (hdr.get("project-id") != wal.get("project_id")
                or _rules_digest(hdr) != wal.get("rules_sha256")):
            return {
                "intent_id": intent_id,
                "phase": phase,
                "action": "conflict",
                "reason": f"matched task {m['task_id']} scope or rule hash mismatch",
                "wal": wal,
            }

        dispatches = workers_by_task.get((m["run_id"], m["task_id"]), [])
        if len(dispatches) > 1:
            return {
                "intent_id": intent_id,
                "phase": phase,
                "action": "conflict",
                "reason": f"multiple worker dispatches found for task {m['task_id']}",
                "wal": wal,
            }

        # Row 2: exact single match with worker dispatch -> link_existing
        if len(dispatches) == 1:
            d = dispatches[0]
            if d.get("liveness") in ("unverifiable", "lost"):
                return {
                    "intent_id": intent_id,
                    "phase": phase,
                    "action": "retain_and_report",
                    "reason": f"dispatch {d['dispatchId']} liveness={d.get('liveness')}; retain and inspect",
                    "wal": wal,
                }
            return {
                "intent_id": intent_id,
                "phase": phase,
                "action": "link_existing",
                "run_id": m["run_id"],
                "task_id": m["task_id"],
                "dispatch_id": d["dispatchId"],
                "request_state": req_state,
                "wal": wal,
            }

        # Row 3: exact single match to ready task with NO worker dispatch -> reuse_ready_task
        if m.get("status") == "ready" and complete:
            return {
                "intent_id": intent_id,
                "phase": phase,
                "action": "reuse_ready_task",
                "run_id": m["run_id"],
                "task_id": m["task_id"],
                "task_spec": m["spec"],
                "request_state": req_state,
                "wal": wal,
            }

        return {
            "intent_id": intent_id,
            "phase": phase,
            "action": "unknown_hold",
            "reason": f"matched task {m['task_id']} (status={m.get('status')}) without verifiable worker dispatch",
            "errors": scan_errors,
            "wal": wal,
        }

    # Row 5: no match + incomplete query OR no server-side non-existence proof -> unknown_hold
    # Note: Orca 1.4.305 `request-show` state=="absent" is explicitly NOT proof that nothing happened.
    reason = (
        f"incomplete query ({', '.join(scan_errors)})"
        if not complete
        else "no matching task found and no server-side non-existence proof; refusing duplicate dispatch"
    )
    return {
        "intent_id": intent_id,
        "phase": phase,
        "action": "unknown_hold",
        "reason": reason,
        "request_state": req_state,
        "errors": scan_errors,
        "wal": wal,
    }


def _strip_spec_flags(cmd):
    out = []
    skip = False
    for tok in cmd:
        if skip:
            skip = False
            continue
        if tok in ("--spec-file", "--spec"):
            skip = True
            continue
        if tok.startswith(("--spec-file=", "--spec=")):
            continue
        out.append(tok)
    return out


def _reverify_wal_spec(wal, cmd, ctx):
    """Re-run rule closure on the intent's staged brief or stored Task spec; False if neither is available."""
    staged = wal.get("staged_brief_path")
    if staged:
        if not Path(staged).is_file():
            return False
        _verify_spec(Path(staged).read_text(encoding="utf-8"), cmd, ctx)
        return True
    if not wal.get("task_id"):
        return False
    spec = ctx["fetch_stored_spec"](wal["task_id"], run_id=(wal.get("expected") or {}).get("run"))
    _verify_spec(spec, cmd, ctx)
    return True


def _execute_recovery_plan(plan, ctx):
    action = plan["action"]
    wal = plan["wal"]

    if action == "already_linked":
        return 0, {"intent_id": wal["intent_id"], "action": action, "phase": "linked",
                   "run_id": wal.get("run_id"), "task_id": wal.get("task_id"), "dispatch_id": wal.get("dispatch_id")}

    if action == "link_existing":
        ok, updated = _finalize_link(wal, {
            "run_id": plan["run_id"],
            "task_id": plan["task_id"],
            "dispatch_id": plan["dispatch_id"],
            "orca_request_id": wal.get("orca_request_id"),
            "diagnostic": wal.get("diagnostic"),
        }, ctx)
        return (0 if ok else 1), {
            "intent_id": updated["intent_id"], "action": action, "phase": updated["phase"],
            "run_id": updated.get("run_id"), "task_id": updated.get("task_id"),
            "dispatch_id": updated.get("dispatch_id"), "last_error": updated.get("last_error"),
        }

    if action == "can_submit_once":
        cmd = list(wal.get("orca_command") or [])
        if not cmd or not _reverify_wal_spec(wal, cmd, ctx):
            return 1, {"intent_id": wal["intent_id"], "action": "unknown_hold", "phase": wal["phase"],
                       "reason": "missing orca_command or brief/stored task spec for prepared intent"}
        ok, updated = _execute_wal_submission(wal, cmd, ctx)
        return (0 if ok else 1), {
            "intent_id": updated["intent_id"], "action": action, "phase": updated["phase"],
            "run_id": updated.get("run_id"), "task_id": updated.get("task_id"),
            "dispatch_id": updated.get("dispatch_id"), "last_error": updated.get("last_error"),
        }

    if action == "reuse_ready_task":
        base_cmd = _strip_spec_flags(list(wal.get("orca_command") or []))
        if not base_cmd:
            return 1, {"intent_id": wal["intent_id"], "action": "unknown_hold", "phase": wal["phase"],
                       "reason": "missing original orca_command to reuse ready task"}
        if "--task" not in base_cmd:
            base_cmd += ["--task", plan["task_id"]]
        if "--run" not in base_cmd and plan.get("run_id"):
            base_cmd += ["--run", plan["run_id"]]
        # Re-verify stored spec against current disk rules before reusing task
        _verify_spec(plan["task_spec"], base_cmd, ctx)
        wal["task_id"] = plan["task_id"]
        ok, updated = _execute_wal_submission(wal, base_cmd, ctx)
        return (0 if ok else 1), {
            "intent_id": updated["intent_id"], "action": action, "phase": updated["phase"],
            "run_id": updated.get("run_id"), "task_id": updated.get("task_id"),
            "dispatch_id": updated.get("dispatch_id"), "last_error": updated.get("last_error"),
        }

    if action == "replay_request":
        cmd = list(wal.get("orca_command") or [])
        if not cmd or not wal.get("orca_request_id") or not _reverify_wal_spec(wal, cmd, ctx):
            return 1, {"intent_id": wal["intent_id"], "action": "unknown_hold", "phase": wal["phase"],
                       "reason": "missing orca_command, orca_request_id or brief/stored task spec for replay_request"}
        replay_cmd = [t for t in cmd]
        if "--retry-request" not in replay_cmd:
            replay_cmd += ["--retry-request", wal["orca_request_id"]]
        wal["recovery_note"] = None
        ok, updated = _execute_wal_submission(wal, replay_cmd, ctx)
        return (0 if ok else 1), {
            "intent_id": updated["intent_id"], "action": action, "phase": updated["phase"],
            "run_id": updated.get("run_id"), "task_id": updated.get("task_id"),
            "dispatch_id": updated.get("dispatch_id"), "orca_request_id": updated.get("orca_request_id"),
            "last_error": updated.get("last_error"),
        }

    # Non-executable fail-closed actions: conflict, retain_and_report, unknown_hold, definitively_failed
    return 1, {
        "intent_id": wal["intent_id"],
        "action": action,
        "phase": wal["phase"],
        "reason": plan.get("reason"),
        "residual_resources": plan.get("residual_resources"),
    }


def recover_command(args, ctx):
    p = argparse.ArgumentParser(prog="fml recover")
    p.add_argument("intent_id", nargs="?")
    p.add_argument("--all", dest="all_intents", action="store_true")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--json", dest="as_json", action="store_true")
    a = p.parse_args(args)

    if a.execute and not ctx["holds_lock"]():
        raise ValueError("this session does not hold the supervisor lock; fml recover --execute refused")
    if not a.intent_id and not a.all_intents:
        a.all_intents = True

    with _intents_lock(ctx["state_dir"]) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if a.intent_id:
            targets = [_load_wal(ctx["state_dir"], a.intent_id)]
        else:
            _, unresolved, errs = ctx["fml_state"].scan_intents(ctx["state_dir"])
            if errs:
                raise ValueError("corrupted or unreadable WAL in state/intents; inspect manually")
            targets = unresolved

        results = []
        worst_rc = 0
        for wal in targets:
            plan = _plan_recovery(wal, ctx)
            if a.execute:
                rc, out = _execute_recovery_plan(plan, ctx)
            else:
                out = {k: v for k, v in plan.items() if k not in ("wal", "task_spec")}
                rc = 0 if plan["action"] in ("already_linked", "can_submit_once", "link_existing",
                                             "reuse_ready_task", "replay_request") else 1
            if rc != 0:
                worst_rc = 1
            results.append(out)

    if a.intent_id and len(results) == 1:
        _emit_result(results[0], a.as_json)
    elif a.as_json:
        sys.stdout.write(json.dumps({"intents": results}, indent=2, sort_keys=True) + "\n")
    else:
        if not results:
            sys.stdout.write("no unresolved intents\n")
        for r in results:
            _emit_result(r, False)
    return worst_rc


# ------------------------------------------------------------ fml release (Spec 4.3)

def release_command(args, ctx):
    """Safely release a settled worker dispatch, handling release_pending and release_unknown.

    On release_unknown: re-inspect via worker-show first; retry at most 2 times WITHOUT --retry-request.
    """
    if not ctx["holds_lock"]():
        raise ValueError("this session does not hold the supervisor lock; fml release refused")

    p = argparse.ArgumentParser(prog="fml release")
    p.add_argument("--dispatch", required=True)
    p.add_argument("--json", dest="as_json", action="store_true")
    a = p.parse_args(args)

    if not ctx["identifier"](a.dispatch):
        raise ValueError(f"invalid --dispatch id: {a.dispatch}")

    def inspect_settled():
        ws = ctx["orca_json"]("orchestration", "worker-show", "--dispatch", a.dispatch, "--full")
        if ws["data"] is None:
            raise ValueError(f"cannot inspect dispatch {a.dispatch} via worker-show: {ws['reason']}")
        state, liveness, verdict, term_state, _host = _extract_worker_state_and_liveness(ws["data"])
        if term_state == "released":
            return "already_released"
        if liveness in BAD_LIVENESS or verdict in BAD_LIVENESS or state not in SETTLED_STATES:
            raise ValueError(
                f"refusing release of dispatch {a.dispatch}: worker is not safely settled "
                f"(state={state}, liveness={liveness}, verdict={verdict})"
            )
        return "settled"

    pre = inspect_settled()
    if pre == "already_released":
        out = {"dispatch_id": a.dispatch, "state": "already_released", "attempts": 0}
        if a.as_json:
            sys.stdout.write(json.dumps(out, indent=2, sort_keys=True) + "\n")
        else:
            sys.stdout.write(f"dispatch={a.dispatch} state=already_released attempts=0\n")
        return 0

    last_state = "release_unknown"
    for attempt in range(1, MAX_RELEASE_ATTEMPTS + 1):
        # Never pass --retry-request on worker-release retries (Orca 1.4.305 replays old receipt!)
        outcome = _run_orca_mutation(
            ctx["cli"], ["orchestration", "worker-release", "--dispatch", a.dispatch, "--full"]
        )
        obj = outcome["obj"]
        res = (obj.get("result") if isinstance(obj, dict) and obj.get("ok") is True else None)
        if not isinstance(res, dict):
            last_state = "release_unknown"
        else:
            last_state = res.get("state") or "release_unknown"

        if last_state in ("released", "already_released", "retained", "release_pending"):
            out = {"dispatch_id": a.dispatch, "state": last_state, "attempts": attempt}
            if a.as_json:
                sys.stdout.write(json.dumps(out, indent=2, sort_keys=True) + "\n")
            else:
                sys.stdout.write(f"dispatch={a.dispatch} state={last_state} attempts={attempt}\n")
            return 0

        if last_state != "release_unknown" or attempt >= MAX_RELEASE_ATTEMPTS:
            break

        # Re-inspect via worker-show before retrying
        recheck = inspect_settled()
        if recheck == "already_released":
            out = {"dispatch_id": a.dispatch, "state": "released", "attempts": attempt}
            if a.as_json:
                sys.stdout.write(json.dumps(out, indent=2, sort_keys=True) + "\n")
            else:
                sys.stdout.write(f"dispatch={a.dispatch} state=released attempts={attempt}\n")
            return 0

    out = {
        "dispatch_id": a.dispatch,
        "state": last_state,
        "attempts": MAX_RELEASE_ATTEMPTS,
        "error": "release outcome remains unknown after max retries; inspect worker-show",
    }
    if a.as_json:
        sys.stdout.write(json.dumps(out, indent=2, sort_keys=True) + "\n")
    else:
        sys.stderr.write(f"fml release: {a.dispatch} state={last_state} after {MAX_RELEASE_ATTEMPTS} attempts\n")
    return 1
