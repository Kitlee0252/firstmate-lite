#!/usr/bin/env python3
"""Single-authority state index, shared scoped status/watcher query engine, and lossless
backlog link migration for firstmate-lite (Spec 4.1, 4.4).

Stdlib only. Read-only queries never consume Orca mail and never write worker mirrors to backlog.md.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

STATUS_TEXT_BUDGET = 1024
HELD = "## Held for captain"
OPEN = "## Open work"
DONE = "## Done"
KEY_RE = r"[a-zA-Z0-9][a-zA-Z0-9._-]*"
UUID4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
OWNER_RE = re.compile(r"\bowner:\s*(run_[\w-]+)\s*/\s*([\w-]+)\s*/\s*([\w-]+)")
RUN_TOKEN_RE = re.compile(r"\brun_[\w-]+\b")
PROJECT_TAG_RE = re.compile(r"\bproject=([a-z0-9][a-z0-9._-]{0,63})\b")
INTENT_TAG_RE = re.compile(r"\bintent=([0-9a-f-]{36})\b")
RUNS_TAG_RE = re.compile(r"\bruns=([a-zA-Z0-9_,.-]+)")
LEGACY_AUTO_RE = re.compile(r"\bauto-recorded\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\s*worker started\.?\s*")
LEGACY_NEXT_RE = re.compile(r"\s*next:\s*supervisor,\s*edit this line\s*\([^)]*\)\.?")


def sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


def fsync_dir(path):
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_bytes(path, raw, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="wb", delete=False) as tmp:
        try:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.chmod(tmp.name, mode)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    fsync_dir(path.parent)


def truncate_utf8(text, max_bytes, suffix=""):
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    suf_len = len(suffix.encode("utf-8"))
    if suf_len >= max_bytes:
        return truncate_utf8(suffix, max_bytes, "")
    limit = max_bytes - suf_len
    out = []
    used = 0
    for ch in text:
        cb = len(ch.encode("utf-8"))
        if used + cb > limit:
            break
        out.append(ch)
        used += cb
    return "".join(out) + suffix


# ------------------------------------------------------------ backlog links

def parse_backlog(book_path, until_fn):
    """Parse data/backlog.md into structured cross-system link rows.

    Returns (rows_list, active_runs_set, historical_runs_set, error_code_or_None).
    Never silently treats an unreadable or invalid-UTF8 file as empty.
    """
    book = Path(book_path)
    if not book.exists():
        return [], set(), set(), None
    try:
        text = book.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return [], set(), set(), "unreadable"

    rows_out = []
    active_runs = set()
    historical_runs = set()
    sect = ""
    for idx, line in enumerate(text.splitlines()):
        if line.startswith("## "):
            sect = line
            continue
        m = re.match(rf"- \[({KEY_RE})\] (.*)", line)
        if not m:
            continue
        key, body = m.group(1), m.group(2)
        if sect == HELD:
            bucket = "held"
        elif sect == OPEN:
            bucket = "open"
        elif sect.startswith(DONE):
            bucket = "done"
        else:
            bucket = "other"

        om = OWNER_RE.search(body)
        owner = (om.group(1), om.group(2), om.group(3)) if om else None
        runs = set()
        if owner:
            runs.add(owner[0])
        else:
            # Also catch legacy `owner: run_ID /` without all three fields
            om_short = re.search(r"\bowner:\s*(run_[\w-]+)\s*/", body)
            if om_short:
                runs.add(om_short.group(1))
        rm = RUNS_TAG_RE.search(body)
        if rm:
            for r in rm.group(1).split(","):
                if r.startswith("run_"):
                    runs.add(r)

        pm = PROJECT_TAG_RE.search(body)
        im = INTENT_TAG_RE.search(body)
        when = until_fn(body) if until_fn else None

        row = {
            "line": idx,
            "section": sect,
            "bucket": bucket,
            "goal_id": key,
            "body": body,
            "project_id": pm.group(1) if pm else None,
            "owner": owner,
            "runs": sorted(runs),
            "intent_id": im.group(1) if im else None,
            "until": when.isoformat() if when else None,
            "until_date": when,
        }
        rows_out.append(row)
        if bucket in ("held", "open"):
            active_runs.update(runs)
        elif bucket == "done":
            historical_runs.update(runs)

    historical_runs -= active_runs
    return rows_out, active_runs, historical_runs, None


def has_linked_dispatch(book_path, dispatch_id=None, task_id=None):
    """Return True if dispatch_id or task_id is already linked in active backlog rows."""
    book = Path(book_path)
    if not book.is_file():
        return False
    try:
        text = book.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    sect = ""
    for line in text.splitlines():
        if line.startswith("## "):
            sect = line
            continue
        if sect not in (HELD, OPEN):
            continue
        m = re.match(rf"- \[({KEY_RE})\] (.*)", line)
        if not m:
            continue
        key, body = m.group(1), m.group(2)
        if dispatch_id and (key == dispatch_id or re.search(rf"\b{re.escape(dispatch_id)}\b", body)):
            return True
        if task_id and re.search(rf"\bowner:\s*run_[\w-]+\s*/\s*{re.escape(task_id)}\s*/", body):
            return True
    return False


def update_goal_link(
    data_dir,
    goal_id,
    project_id,
    delivery,
    base,
    placement,
    run_id,
    task_id,
    dispatch_id,
    intent_id=None,
    objective=None,
):
    """Atomically insert or update a cross-system link row in data/backlog.md under flock.

    Never writes worker runtime states (running/succeeded/failed/liveness).
    """
    data_dir = Path(data_dir)
    book = data_dir / "backlog.md"
    data_dir.mkdir(parents=True, exist_ok=True)
    lock_path = data_dir / ".backlog.lock"

    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lines = book.read_text(encoding="utf-8").splitlines() if book.exists() else [
            "# Backlog", "", HELD, "", OPEN, "", DONE
        ]
        sect = ""
        found_idx = None
        found_sect = None
        found_old = None
        for i, line in enumerate(lines):
            if line.startswith("## "):
                sect = line
                continue
            m = re.match(rf"- \[({KEY_RE})\] (.*)", line)
            if m and m.group(1) == goal_id:
                if sect not in (OPEN, HELD):
                    raise ValueError(f"goal_id {goal_id} already exists in retired section {sect}")
                if found_idx is not None:
                    raise ValueError(f"duplicate goal_id {goal_id} in data/backlog.md")
                found_idx, found_sect, found_old = i, sect, m.group(2)

        parts = []
        preserved_runs = set()
        preserved_extras = []
        if found_old:
            # Keep until=..., review=..., cleanup=..., and previous run IDs
            um = re.match(r"^(until=\S+)\s+", found_old)
            if um:
                parts.append(um.group(1))
            for r in RUN_TOKEN_RE.findall(found_old):
                if r != run_id:
                    preserved_runs.add(r)
            for pat in (r"\breview=https://github\.com/[\w.-]+/[\w.-]+/pull/[1-9]\d*@[a-f0-9]{40}\b",
                        r"\bcleanup=\{.*\}"):
                for mm in re.finditer(pat, found_old):
                    preserved_extras.append(mm.group(0))

        if project_id and project_id != "-":
            parts.append(f"project={project_id}")
        if delivery:
            parts.append(f"delivery={delivery}")
        if base and base != "-":
            parts.append(f"base={base}")
        if placement:
            parts.append(f"placement={placement}")
        if objective:
            clean_obj = " ".join(objective.strip().split())[:120]
            if clean_obj:
                parts.append(clean_obj)
        parts.append(f"owner: {run_id} / {task_id} / {dispatch_id}.")
        if preserved_runs:
            parts.append("runs=" + ",".join(sorted(preserved_runs)))
        if intent_id:
            parts.append(f"intent={intent_id}")
        parts.extend(preserved_extras)
        row_text = f"- [{goal_id}] " + " ".join(parts)

        if found_idx is not None:
            lines[found_idx] = row_text
        else:
            if OPEN not in lines:
                lines.extend(["", OPEN])
            lines.insert(lines.index(OPEN) + 1, row_text)

        raw = ("\n".join(lines) + "\n").encode("utf-8")
        atomic_write_bytes(book, raw, mode=0o600)


# ------------------------------------------------------------ WAL intent scan

def scan_intents(state_dir):
    """Read state/intents/*.json read-only. Returns (all_intents, unresolved_intents, errors)."""
    idir = Path(state_dir) / "intents"
    if not idir.exists():
        return [], [], []
    if idir.is_symlink() or not idir.is_dir():
        return [], [], [{"source": "intents", "code": "invalid-dir", "reason": "state/intents is not a regular directory"}]

    all_intents = []
    unresolved = []
    errors = []
    for p in sorted(idir.glob("*.json")):
        if p.is_symlink() or not p.is_file():
            errors.append({"source": f"intents/{p.name}", "code": "invalid-file", "reason": "intent file is not a regular file"})
            continue
        try:
            obj = json.loads(p.read_bytes().decode("utf-8"))
            if not isinstance(obj, dict) or not UUID4_RE.fullmatch(str(obj.get("intent_id", ""))):
                raise ValueError("malformed intent record")
        except (OSError, ValueError):
            errors.append({"source": f"intents/{p.name}", "code": "malformed", "reason": "unreadable or malformed intent WAL"})
            continue
        all_intents.append(obj)
        if obj.get("phase") in ("prepared", "submitting", "unknown"):
            unresolved.append(obj)
    return all_intents, unresolved, errors


# ------------------------------------------------------------ shared scoped query engine

def query_run(run_id, orca_json_fn):
    """Scoped read-only query for a single Run. Never consumes mail."""
    tasks = orca_json_fn("orchestration", "task-list", "--run", run_id, "--ready")
    errors = []
    ready_ids = []
    if tasks["data"] is None:
        errors.append({"source": run_id, "code": "tasks-" + str(tasks["error_code"]), "reason": tasks["reason"]})
        ready_complete = False
    else:
        ready_complete = True
        ready_ids = [t.get("taskId") or t.get("id") for t in tasks["data"]["tasks"]]

    workers = []
    seen = set()
    cursor = []
    pages = 0
    workers_complete = True
    while True:
        reply = orca_json_fn("orchestration", "worker-list", "--run", run_id, *cursor)
        page = reply["data"]
        if page is None:
            errors.append({"source": run_id, "code": "workers-" + str(reply["error_code"]), "reason": reply["reason"]})
            workers_complete = False
            break
        scope = page.get("scope", {})
        if not isinstance(scope, dict) or scope.get("source") == "all" or scope.get("runId", run_id) != run_id:
            errors.append({"source": run_id, "code": "workers-scope", "reason": "worker-list scope mismatch"})
            workers_complete = False
            break
        pages += 1
        workers.extend(page["workers"])
        token = page.get("nextCursor")
        if not token:
            break
        if token in seen or len(seen) >= 1000:
            errors.append({"source": run_id, "code": "workers-pagination", "reason": "pagination loop or limit"})
            workers_complete = False
            break
        seen.add(token)
        cursor = ["--cursor", token]

    return {
        "run_id": run_id,
        "coverage": "partial" if errors else "complete",
        "ready": ready_ids if ready_complete else None,
        "ready_set": set(ready_ids),
        "workers": workers if workers_complete else None,
        "workers_list": workers,
        "pages": pages,
        "errors": errors,
        "error_codes": {e["code"] for e in errors},
    }


def collect_status(
    data_dir,
    state_dir,
    orca_json_fn,
    supervision_fn,
    fml_rules,
    pending_fn,
    until_fn,
    review_change_fn,
    identifier_fn,
    project_filter=None,
    run_filter=None,
    limit=None,
    offset=0,
    check_reviews=True,
):
    """Single shared read-only scoped query engine for `fml status`, watcher, and recovery.

    Never consumes Orca mail and never writes worker mirrors to data/backlog.md.
    """
    data_dir = Path(data_dir)
    state_dir = Path(state_dir)
    errors = []
    sources = {"backlog": "absent", "intents": "ok", "run_current": "unchecked", "runs": {}}

    # Optional --project resolution (fail closed on unknown/ambiguous/basename)
    proj_entry = None
    if project_filter:
        entries, _ = fml_rules.load_projects(data_dir)
        proj_entry = fml_rules.resolve_project(entries, project_filter)

    if run_filter and not identifier_fn(run_filter):
        raise ValueError(f"invalid --run id: {run_filter}")

    # 1. Backlog links
    book = data_dir / "backlog.md"
    b_rows, active_runs, historical_runs, b_err = parse_backlog(book, until_fn)
    if b_err:
        sources["backlog"] = "error"
        errors.append({"source": "backlog", "code": "backlog-" + b_err, "reason": "data/backlog.md unreadable or invalid UTF-8"})
    elif book.exists():
        sources["backlog"] = "ok"

    # 2. WAL intents
    all_intents, unresolved_intents, intent_errs = scan_intents(state_dir)
    if intent_errs:
        sources["intents"] = "partial"
        errors.extend(intent_errs)

    intent_active_runs = set()
    for it in all_intents:
        r_id = it.get("run_id") or (it.get("expected") or {}).get("run")
        if r_id and identifier_fn(r_id) and it.get("phase") in ("prepared", "submitting", "unknown"):
            intent_active_runs.add(r_id)

    # Filter backlog rows & intents by project if requested
    if proj_entry is not None:
        b_rows = [
            r for r in b_rows
            if r["project_id"] == proj_entry.slug or proj_entry.canonical_path in r["body"]
        ]
        active_runs = {r for row in b_rows if row["bucket"] in ("held", "open") for r in row["runs"]}
        historical_runs = {r for row in b_rows if row["bucket"] == "done" for r in row["runs"]} - active_runs
        unresolved_intents = [it for it in unresolved_intents if it.get("project_id") == proj_entry.slug]
        intent_active_runs = {
            (it.get("run_id") or (it.get("expected") or {}).get("run"))
            for it in unresolved_intents
            if (it.get("run_id") or (it.get("expected") or {}).get("run"))
        }

    known_home_runs = active_runs | historical_runs | intent_active_runs

    # 3. Supervision mode & verified run-current ownership
    sup_mode, sup_binding = supervision_fn()
    verified_current_run = None
    current = orca_json_fn("orchestration", "run-current")
    if current["data"] is None:
        sources["run_current"] = "error"
        errors.append({"source": "binding", "code": "binding-" + str(current["error_code"]), "reason": current["reason"]})
    elif current["kind"] == "ok_empty":
        sources["run_current"] = "empty"
    else:
        cand = current["data"]["runId"]
        if sup_mode == "managed":
            verified_current_run = cand
            sources["run_current"] = "verified"
        elif os.environ.get("ORCA_TERMINAL_HANDLE"):
            sources["run_current"] = "unverified"
            errors.append({"source": "binding", "code": "binding-unverified", "reason": "terminal binding unverified; not adopting run-current"})
        else:
            # External mode: never auto-adopt an external run not already recorded in this home
            if cand in known_home_runs:
                verified_current_run = cand
                sources["run_current"] = "recorded_external"
            else:
                sources["run_current"] = "external_unowned_ignored"

    # 4. Determine target runs to query
    target_runs = set(active_runs) | set(intent_active_runs)
    if verified_current_run and proj_entry is None:
        target_runs.add(verified_current_run)

    if run_filter:
        selected_runs = [run_filter]
    else:
        selected_runs = sorted(target_runs)

    # 5. Reminders (pending notes, due holds, review changes, unowned open items)
    notes = pending_fn()
    due = {f"note {p.stem}" for p in notes if p.stem.isdigit()}
    today = date.today()
    held_due = 0
    held_deferred = 0
    open_goals = 0
    for row in b_rows:
        if row["bucket"] not in ("held", "open"):
            continue
        if row["bucket"] == "held":
            when = row["until_date"]
            if when and when > today:
                held_deferred += 1
                continue
            held_due += 1
        else:
            open_goals += 1
        when = row["until_date"]
        if when and when > today:
            continue
        change = review_change_fn(row["body"]) if check_reviews and review_change_fn else None
        if change == "unverified":
            errors.append({"source": "review", "code": "review-" + row["goal_id"], "reason": "GitHub review check unverified"})
        elif change:
            due.add(f"review {row['goal_id']} {change}")
        elif when or (row["bucket"] == "open" and not row["runs"] and not re.search(r"\bowner:\s+\S", row["body"])):
            due.add(f"review {row['goal_id']}")

    # 6. Query each selected Run
    snapshots = {}
    run_summaries = []
    total_workers = 0
    total_ready = 0
    workers_exact = True
    ready_exact = True

    for run_id in selected_runs:
        snap = query_run(run_id, orca_json_fn)
        snapshots[run_id] = snap
        sources["runs"][run_id] = {"coverage": snap["coverage"], "pages": snap["pages"], "errors": sorted(snap["error_codes"])}
        for e in snap["errors"]:
            errors.append({"source": run_id, "code": f"{run_id}/{e['code']}", "reason": e["reason"]})
        for tid in snap["ready_set"]:
            due.add(f"ready {tid}")
        if snap["workers"] is None:
            workers_exact = False
        else:
            total_workers += len(snap["workers"])
        if snap["ready"] is None:
            ready_exact = False
        else:
            total_ready += len(snap["ready"])

        is_hist = (run_id in historical_runs) and (run_id not in active_runs) and (run_id != verified_current_run)
        is_owned = (run_id in known_home_runs) or (run_id == verified_current_run)
        run_summaries.append({
            "run_id": run_id,
            "coverage": snap["coverage"],
            "owned": is_owned,
            "historical": is_hist,
            "ready_tasks": len(snap["ready"]) if snap["ready"] is not None else None,
            "workers": len(snap["workers"]) if snap["workers"] is not None else None,
            "worker_refs": [
                {
                    "dispatch_id": w.get("dispatchId"),
                    "task_id": w.get("taskId"),
                    "state": w.get("state"),
                    "liveness": w.get("liveness"),
                    "terminal_state": w.get("terminalState"),
                }
                for w in snap["workers_list"]
            ],
            "errors": sorted(snap["error_codes"]),
        })

    # Pagination for output view
    total_runs = len(run_summaries)
    start = max(0, int(offset or 0))
    if limit is not None and limit >= 0:
        shown_runs = run_summaries[start: start + limit]
    else:
        shown_runs = run_summaries[start:]
    omitted_runs = max(0, total_runs - len(shown_runs))

    if errors:
        coverage = "partial"
    elif selected_runs:
        coverage = "complete"
    else:
        coverage = "unknown"

    intent_refs = [
        {
            "intent_id": it.get("intent_id"),
            "goal_id": it.get("goal_id"),
            "project_id": it.get("project_id"),
            "phase": it.get("phase"),
            "operation": it.get("operation"),
            "request_id": it.get("orca_request_id"),
            "run_id": it.get("run_id") or (it.get("expected") or {}).get("run"),
            "task_id": it.get("task_id"),
            "dispatch_id": it.get("dispatch_id"),
        }
        for it in unresolved_intents
    ]

    return {
        "schema_version": "fml-status-v1",
        "supervision": sup_mode,
        "coverage": coverage,
        "sources": sources,
        "errors": errors,
        "counts": {
            "scoped_runs": total_runs,
            "historical_runs": len(historical_runs),
            "workers": total_workers if (workers_exact and selected_runs) else (0 if (not selected_runs and not errors) else None),
            "ready_tasks": total_ready if (ready_exact and selected_runs) else (0 if (not selected_runs and not errors) else None),
            "pending_intents": len(intent_refs),
            "held_due": held_due,
            "held_deferred": held_deferred,
            "open_goals": open_goals,
            "pending_notes": len(notes),
            "reminders": len(due),
        },
        "runs": shown_runs,
        "intents": intent_refs,
        "reminders": sorted(due),
        "pagination": {
            "offset": start,
            "limit": limit,
            "total_runs": total_runs,
            "shown_runs": len(shown_runs),
            "omitted_runs": omitted_runs,
        },
        # Internal fields for watcher reuse (stripped before JSON serialization)
        "_due": due,
        "_snapshots": snapshots,
        "_error_codes": {e["code"] for e in errors},
    }


def format_status_text(result, mode_lines=""):
    """Format compact human-readable status strictly <= 1024 UTF-8 bytes.

    Errors, blockers, pending intents, and coverage are reserved FIRST and never truncated.
    """
    counts = result["counts"]
    mandatory = []
    if mode_lines:
        for line in mode_lines.splitlines():
            if line.strip():
                mandatory.append(line.strip())
    mandatory.append(
        f"coverage={result['coverage']} scoped_runs={counts['scoped_runs']} "
        f"pending_intents={counts['pending_intents']} reminders={counts['reminders']}"
    )
    if result["intents"]:
        ids = " ".join(f"{it['goal_id']}({it['phase']})" for it in result["intents"][:4])
        extra = f" +{len(result['intents']) - 4}" if len(result["intents"]) > 4 else ""
        mandatory.append(f"unresolved_intents: {ids}{extra} (run fml recover)")
    if result["errors"]:
        codes = sorted({e["code"] for e in result["errors"]})
        mandatory.append("incomplete: " + " ".join(codes[:8]) + (f" (+{len(codes) - 8})" if len(codes) > 8 else ""))

    mandatory_text = "\n".join(mandatory) + "\n"
    used = len(mandatory_text.encode("utf-8"))
    if used >= STATUS_TEXT_BUDGET:
        return truncate_utf8(mandatory_text, STATUS_TEXT_BUDGET, "\n")

    # Fill run detail lines inside remaining budget, keeping room for omitted_runs footer
    footer_reserve = 48
    run_lines = []
    shown = 0
    total = len(result["runs"])
    for r in result["runs"]:
        ready_s = f"ready={r['ready_tasks']}" if r["ready_tasks"] is not None else "ready=unknown"
        work_s = f"workers={r['workers']}" if r["workers"] is not None else "workers=unknown"
        hist_s = " historical" if r["historical"] else ""
        line = f"{r['run_id']} {r['coverage']}{hist_s} {ready_s} {work_s}"
        lbytes = len((line + "\n").encode("utf-8"))
        remaining_after = total - (shown + 1)
        need_footer = remaining_after > 0 or result["pagination"]["omitted_runs"] > 0
        if used + lbytes + (footer_reserve if need_footer else 0) > STATUS_TEXT_BUDGET:
            break
        run_lines.append(line)
        used += lbytes
        shown += 1

    omitted = (total - shown) + result["pagination"]["omitted_runs"]
    out_lines = []
    # Keep mode + summary at top, run lines in middle, unresolved/errors at bottom
    top_count = len([l for l in mode_lines.splitlines() if l.strip()]) + 1
    out_lines.extend(mandatory[:top_count])
    out_lines.extend(run_lines)
    if omitted > 0:
        out_lines.append(f"omitted_runs={omitted} coverage={result['coverage']}")
    out_lines.extend(mandatory[top_count:])
    final = "\n".join(out_lines) + "\n"
    if len(final.encode("utf-8")) > STATUS_TEXT_BUDGET:
        final = truncate_utf8(final, STATUS_TEXT_BUDGET, "\n")
    return final


def status_command(args, data_dir, state_dir, orca_json_fn, supervision_fn, fml_rules,
                   pending_fn, until_fn, review_change_fn, identifier_fn, mode_lines_fn):
    p = argparse.ArgumentParser(prog="fml status")
    grp = p.add_mutually_exclusive_group()
    grp.add_argument("--project")
    grp.add_argument("--run")
    p.add_argument("--json", dest="as_json", action="store_true")
    p.add_argument("--limit", type=int)
    p.add_argument("--offset", type=int, default=0)
    a = p.parse_args(args)

    res = collect_status(
        data_dir, state_dir, orca_json_fn, supervision_fn, fml_rules,
        pending_fn, until_fn, review_change_fn, identifier_fn,
        project_filter=a.project, run_filter=a.run, limit=a.limit, offset=a.offset,
    )
    if a.as_json:
        pub = {k: v for k, v in res.items() if not k.startswith("_")}
        sys.stdout.write(json.dumps(pub, indent=2, sort_keys=True) + "\n")
    else:
        sys.stdout.write(format_status_text(res, mode_lines=mode_lines_fn()))
    if res["errors"]:
        sys.exit(1)


# ------------------------------------------------------------ lossless backlog link migration (Spec 4.4)

def _clean_legacy_backlog_line(line):
    """Strip legacy PostToolUse execution-mirror boilerplate while keeping all links/commitments."""
    m = re.match(rf"^(- \[({KEY_RE})\] )(.*)$", line)
    if not m:
        return line, False
    prefix, _key, body = m.group(1), m.group(2), m.group(3)
    if not (LEGACY_AUTO_RE.search(body) or LEGACY_NEXT_RE.search(body)):
        return line, False
    cleaned = LEGACY_AUTO_RE.sub("", body)
    cleaned = LEGACY_NEXT_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        return line, False
    return f"{prefix}linked: {cleaned}", True


def plan_backlog_migration(data_dir, state_dir):
    data_dir = Path(data_dir)
    book = data_dir / "backlog.md"
    if not book.is_file():
        raise ValueError("data/backlog.md not found; nothing to migrate")
    raw = book.read_bytes()
    text = raw.decode("utf-8")

    out_lines = []
    migrated_rows = 0
    preserved_runs = set()
    preserved_reviews = 0
    for line in text.splitlines():
        new_line, changed = _clean_legacy_backlog_line(line)
        if changed:
            migrated_rows += 1
        out_lines.append(new_line)
        preserved_runs.update(RUN_TOKEN_RE.findall(new_line))
        if "review=https://github.com/" in new_line:
            preserved_reviews += 1

    target_bytes = ("\n".join(out_lines) + "\n").encode("utf-8")
    manifest_path = data_dir / ".fml-backlog-migration.json"
    existing = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
    conflicts = []
    cur_sha = sha256_bytes(raw)
    target_sha = sha256_bytes(target_bytes)
    already_migrated = False
    if existing:
        if cur_sha == existing.get("target_sha256") and target_sha == cur_sha:
            already_migrated = True
        elif cur_sha != existing.get("target_sha256") and migrated_rows == 0:
            already_migrated = True
        elif cur_sha != existing.get("source_sha256") and cur_sha != existing.get("target_sha256"):
            conflicts.append("data/backlog.md was edited since previous backlog migration")
    elif migrated_rows == 0:
        already_migrated = True

    return {
        "source_sha256": cur_sha,
        "target_sha256": target_sha,
        "target_bytes": target_bytes,
        "migrated_rows": migrated_rows,
        "preserved_runs": sorted(preserved_runs),
        "preserved_reviews": preserved_reviews,
        "conflicts": conflicts,
        "already_migrated": already_migrated,
    }


def format_backlog_dry_run(plan):
    lines = [
        "=== FML MIGRATE BACKLOG (dry-run, nothing written) ===",
        f"source: data/backlog.md sha256={plan['source_sha256']}",
        f"target: data/backlog.md sha256={plan['target_sha256']}",
        f"migrated_rows={plan['migrated_rows']} preserved_reviews={plan['preserved_reviews']}",
        "preserved_runs: " + (", ".join(plan["preserved_runs"]) if plan["preserved_runs"] else "(none)"),
    ]
    if plan["conflicts"]:
        lines.append("conflicts:")
        lines += [f"  - {c}" for c in plan["conflicts"]]
    elif plan["already_migrated"]:
        lines.append("status: already migrated (0 changes)")
    else:
        lines.append("status: ready (run `fml migrate --backlog --apply` to back up and migrate)")
    return "\n".join(lines) + "\n"


def apply_backlog_migration(data_dir, state_dir):
    plan = plan_backlog_migration(data_dir, state_dir)
    if plan["conflicts"]:
        for c in plan["conflicts"]:
            print(f"conflict: {c}", file=sys.stderr)
        return 3
    if plan["already_migrated"]:
        print("already migrated (0 changes)")
        return 0

    data_dir = Path(data_dir)
    state_dir = Path(state_dir)
    book = data_dir / "backlog.md"

    backups_root = state_dir / "backups"
    backups_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(backups_root, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + os.urandom(4).hex()
    bdir = backups_root / f"backlog-migrate-{stamp}"
    bdir.mkdir(mode=0o700)
    os.chmod(bdir, 0o700)

    orig_raw = book.read_bytes()
    if sha256_bytes(orig_raw) != plan["source_sha256"]:
        print("data/backlog.md changed concurrently during migration", file=sys.stderr)
        return 1

    atomic_write_bytes(bdir / "backlog.md", orig_raw, mode=0o600)
    bman = {
        "created_at": stamp,
        "files": {"backlog.md": {"bytes": len(orig_raw), "sha256": plan["source_sha256"]}},
    }
    atomic_write_bytes(bdir / "backup-manifest.json", (json.dumps(bman, indent=2, sort_keys=True) + "\n").encode("utf-8"), mode=0o600)

    with (data_dir / ".backlog.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if sha256_file(book) != plan["source_sha256"]:
            print("data/backlog.md changed concurrently during migration", file=sys.stderr)
            return 1
        atomic_write_bytes(book, plan["target_bytes"], mode=0o600)

    manifest = {
        "version": 1,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ"),
        "backup_dir": str(bdir),
        "source_sha256": plan["source_sha256"],
        "target_sha256": plan["target_sha256"],
        "migrated_rows": plan["migrated_rows"],
    }
    atomic_write_bytes(
        data_dir / ".fml-backlog-migration.json",
        (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        mode=0o600,
    )
    print(f"migrated backlog ({plan['migrated_rows']} row(s)); backup={bdir}")
    return 0


def rollback_backlog_migration(data_dir, state_dir, backup_arg=None, force=False):
    data_dir = Path(data_dir)
    state_dir = Path(state_dir)
    manifest_path = data_dir / ".fml-backlog-migration.json"
    if not manifest_path.is_file():
        print("no backlog migration manifest found; nothing to roll back", file=sys.stderr)
        return 1
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bdir = Path(backup_arg) if backup_arg else Path(manifest["backup_dir"])
    backups_root = os.path.realpath(str(state_dir / "backups"))
    bdir_real = os.path.realpath(str(bdir))
    if not (bdir_real == backups_root or bdir_real.startswith(backups_root + "/")) or not bdir.is_dir():
        print("invalid backup directory", file=sys.stderr)
        return 1
    bman_path = bdir / "backup-manifest.json"
    if not bman_path.is_file():
        print("missing backup-manifest.json", file=sys.stderr)
        return 1
    bman = json.loads(bman_path.read_text(encoding="utf-8"))
    bfile = bdir / "backlog.md"
    info = bman.get("files", {}).get("backlog.md")
    if not info or not bfile.is_file() or sha256_file(bfile) != info["sha256"]:
        print("backup integrity check failed for backlog.md", file=sys.stderr)
        return 1

    book = data_dir / "backlog.md"
    if book.is_file() and sha256_file(book) != manifest.get("target_sha256") and not force:
        print("refusing rollback: data/backlog.md was edited after migration (pass --force to discard edits)", file=sys.stderr)
        return 3

    with (data_dir / ".backlog.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        atomic_write_bytes(book, bfile.read_bytes(), mode=0o600)

    manifest_path.unlink()
    print("rolled back backlog migration cleanly")
    return 0
