"""Acceptance T8 & Spec 4.1-4.4: state single-source, UUIDv4 WAL dispatch, crash recovery,
Orca lifecycle release, shared status/watcher query, and lossless backlog link migration.

All offline: temporary HOME, temporary git repos, fake stateful Orca CLI/server with injected
kill, IO error, timeout, pagination failure, malformed JSON, and duplicate matches.
No paid model calls; never touches live homes or real business runs.
"""
import json
import os
import re
import stat
import subprocess
import sys
import uuid
from pathlib import Path

from helpers import FML, clean_env, run
from test_guard import GuardBase

UUID4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")

FAKE_ORCA_SERVER = r'''#!/usr/bin/env python3
"""Stateful fake Orca 1.4.305 CLI backed by a JSON state file on disk.

Supports fault injection at exact boundaries via state["faults"] or env:
  - kill_after_create: creates task/dispatch in server state, then SIGKILLs itself
  - timeout_after_create: creates task/dispatch, then sleeps until caller timeout
  - drop_stdout_after_create: creates task/dispatch, exits 1 with empty stdout
  - malformed_after_create: creates task/dispatch, writes truncated JSON
  - runtime_timeout_with_request_id: creates task/dispatch, records requestId, returns
    Orca 1.4.305 runtime_timeout JSON error envelope with orchestrationRequestId + recovery
  - not_sent_error: creates NOTHING, returns recovery.disposition="not_sent"
  - residual_failed_start: returns state="failed" with residualResources
  - unobserved_turn_start: creates task/dispatch, returns state="outcome_unknown" + turnStart="unobserved"
  - transcript_missing: worker-show reports transcript_missing / start_unconfirmed
  - release_sequence: list of release outcomes e.g. ["release_unknown", "released"]
"""
import json
import os
import signal
import sys
import time
from pathlib import Path

STATE_PATH = Path(os.environ["FAKE_ORCA_STATE"])
LOG_PATH = Path(os.environ["FAKE_ORCA_LOG"])


def load_state():
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def save_state(st):
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(STATE_PATH)


def emit(obj, rc=0):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()
    sys.exit(rc)


def get_flag(args, name, default=None):
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default


def main():
    argv = sys.argv[1:]
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(argv) + "\n")
    st = load_state()

    if argv[:1] == ["status"]:
        emit({"ok": True, "result": {"runtime": st.get("runtime", {"reachable": True})}})

    if argv[:2] == ["repo", "list"]:
        emit({"ok": True, "result": {"repos": st.get("repos", [])}})

    if argv[:2] == ["terminal", "show"]:
        handle = get_flag(argv, "--terminal")
        term = st.get("terminals", {}).get(handle)
        if not term:
            emit({"ok": False, "error": {"code": "not_found", "message": "terminal not found"}}, 1)
        emit({"ok": True, "result": {"terminal": term}})

    if argv[:1] != ["orchestration"]:
        emit({"ok": False, "error": {"code": "unsupported", "message": "unsupported"}}, 1)

    sub = argv[1] if len(argv) > 1 else ""

    if sub == "check":
        st.setdefault("mail_consumed", 0)
        st["mail_consumed"] += 1
        save_state(st)
        emit({"ok": True, "result": {"messages": []}})

    if sub == "run-current":
        if st.get("faults", {}).get("run_current_fail"):
            emit({"ok": False, "error": {"code": "runtime_unavailable", "message": "down"}}, 1)
        emit({"ok": True, "result": {"runId": st.get("current_run")}})

    if sub == "task-list":
        run_id = get_flag(argv, "--run") or st.get("current_run")
        fault = st.get("faults", {}).get("task_list_fail_runs", {})
        if run_id in fault:
            mode = fault[run_id]
            if mode == "timeout":
                time.sleep(5)
            elif mode == "truncated":
                emit({"ok": True, "result": {"runId": run_id, "tasks": [], "truncated": True}})
            elif mode == "malformed":
                sys.stdout.write("{broken\n")
                sys.exit(0)
            else:
                emit({"ok": False, "error": {"code": mode, "message": "task-list error"}}, 1)
        tasks = [t for t in st.get("tasks", []) if not run_id or t.get("run_id") == run_id]
        if "--ready" in argv:
            tasks = [t for t in tasks if t.get("status") == "ready"]
        emit({"ok": True, "result": {"runId": run_id, "count": len(tasks), "tasks": tasks}})

    if sub == "worker-list":
        run_id = get_flag(argv, "--run") or st.get("current_run")
        cursor = get_flag(argv, "--cursor")
        w_faults = st.get("faults", {}).get("worker_list_fail_runs", {})
        if run_id in w_faults:
            mode = w_faults[run_id]
            if mode == "second_page_fail" and cursor:
                emit({"ok": False, "error": {"code": "runtime_timeout", "message": "page 2 failed"}}, 1)
            elif mode == "fail":
                emit({"ok": False, "error": {"code": "runtime_unavailable", "message": "down"}}, 1)
            elif mode == "scope_all":
                emit({"ok": True, "result": {"workers": [], "scope": {"source": "all"}}})
        all_w = [w for w in st.get("workers", []) if not run_id or w.get("runId") == run_id]
        page_size = st.get("worker_page_size", 100)
        start = int(cursor) if cursor and cursor.isdigit() else 0
        chunk = all_w[start: start + page_size]
        next_cur = str(start + page_size) if start + page_size < len(all_w) else None
        res = {"workers": chunk, "scope": {"source": "flag", "runId": run_id}}
        if next_cur:
            res["nextCursor"] = next_cur
        emit({"ok": True, "result": res})

    if sub == "worker-show":
        disp_id = get_flag(argv, "--dispatch")
        if disp_id in st.get("faults", {}).get("worker_show_fail", []):
            emit({"ok": False, "error": {"code": "runtime_timeout", "message": "show failed"}}, 1)
        rec = st.get("worker_details", {}).get(disp_id)
        if not rec:
            emit({"ok": False, "error": {"code": "not_found", "message": "dispatch not found"}}, 1)
        emit({"ok": True, "result": rec})

    if sub == "request-show":
        req_id = get_flag(argv, "--request")
        if st.get("faults", {}).get("request_show_fail"):
            emit({"ok": False, "error": {"code": "runtime_unavailable", "message": "down"}}, 1)
        rec = st.get("requests", {}).get(req_id)
        if not rec:
            emit({"ok": True, "result": {"requestId": req_id, "state": "absent", "interpretation": "no receipt"}})
        emit({"ok": True, "result": rec})

    if sub == "gate-list":
        run_id = get_flag(argv, "--run") or st.get("current_run")
        gates = [g for g in st.get("gates", []) if not run_id or g.get("runId") == run_id]
        emit({"ok": True, "result": {"gates": gates}})

    if sub == "worker-release":
        disp_id = get_flag(argv, "--dispatch")
        retry_req = get_flag(argv, "--retry-request")
        st.setdefault("release_calls", []).append({"dispatch": disp_id, "retry_request": retry_req})
        seq = st.get("faults", {}).get("release_sequence", [])
        outcome = seq.pop(0) if seq else "released"
        if outcome in ("released", "already_released"):
            if disp_id in st.get("worker_details", {}):
                st["worker_details"][disp_id]["terminalState"] = "released"
            for w in st.get("workers", []):
                if w.get("dispatchId") == disp_id:
                    w["terminalState"] = "released"
        save_state(st)
        rc = 1 if outcome == "release_unknown" else 0
        emit({"ok": True, "result": {"dispatchId": disp_id, "state": outcome,
                                     "reason": outcome, "processAction": "closed_agent_terminal" if outcome == "released" else "none"}}, rc)

    if sub == "worker-start":
        retry_req = get_flag(argv, "--retry-request")
        if retry_req and retry_req in st.get("replayed_receipts", {}):
            emit({"ok": True, "result": st["replayed_receipts"][retry_req]})

        faults = st.get("faults", {})
        mode = faults.pop("next_start_fault", None)
        if mode == "not_sent_error":
            req_id = f"req_{st.get('seq', 0) + 1}"
            st["seq"] = st.get("seq", 0) + 1
            save_state(st)
            emit({
                "ok": False,
                "error": {
                    "code": "runtime_unavailable",
                    "message": "Nothing was sent",
                    "data": {
                        "orchestrationRequestId": req_id,
                        "recovery": {
                            "orchestrationRequestId": req_id,
                            "disposition": "not_sent",
                            "recoveryBlocked": False,
                            "workerDeathInferred": False,
                        },
                    },
                },
            }, 1)

        if mode == "invalid_argument":
            save_state(st)
            emit({"ok": False, "error": {"code": "invalid_argument", "message": "bad flag"}}, 1)

        if mode == "residual_failed_start":
            st["seq"] = st.get("seq", 0) + 1
            n = st["seq"]
            run_id = get_flag(argv, "--run") or st.get("current_run") or f"run_{n}"
            task_id = get_flag(argv, "--task") or f"task_{n}"
            disp_id = f"ctx_{n}"
            req_id = f"req_{n}"
            save_state(st)
            emit({
                "ok": True,
                "result": {
                    "runId": run_id,
                    "taskId": task_id,
                    "dispatchId": disp_id,
                    "state": "failed",
                    "failedStage": "agent_readiness",
                    "lastError": "agent failed to boot",
                    "residualResources": [{"kind": "terminal", "id": f"term_res_{n}"}, {"kind": "worktree", "id": f"wt_res_{n}"}],
                    "mutation": {"requestId": req_id},
                },
            }, 1)

        # Create real server-side task & dispatch
        spec_file = get_flag(argv, "--spec-file")
        spec = Path(spec_file).read_text(encoding="utf-8") if spec_file else (get_flag(argv, "--spec") or "")
        st["seq"] = st.get("seq", 0) + 1
        n = st["seq"]
        run_id = get_flag(argv, "--run") or st.get("current_run") or f"run_{n}"
        st["current_run"] = run_id
        task_id = get_flag(argv, "--task")
        if not task_id:
            task_id = f"task_{n}"
            st.setdefault("tasks", []).append({
                "id": task_id,
                "run_id": run_id,
                "spec": spec,
                "task_title": get_flag(argv, "--task-title") or f"Task {n}",
                "status": "dispatched",
                "deps": get_flag(argv, "--deps") or "[]",
            })
        else:
            for t in st.get("tasks", []):
                if t.get("id") == task_id:
                    t["status"] = "dispatched"
        disp_id = f"ctx_{n}"
        req_id = retry_req or f"req_{n}"
        host = get_flag(argv, "--on") or get_flag(argv, "--environment") or "local"
        wt = get_flag(argv, "--worktree") or "new-child"
        w_row = {
            "dispatchId": disp_id,
            "taskId": task_id,
            "runId": run_id,
            "state": "ready",
            "liveness": "live",
            "terminalState": "active",
        }
        st.setdefault("workers", []).append(w_row)
        st.setdefault("worker_details", {})[disp_id] = {
            "dispatch": {"id": disp_id, "runId": run_id, "taskId": task_id, "assigneeHandle": f"term_w_{n}",
                         "status": "running", "host": host, "worktree": wt},
            "worker": {"state": "running", "stage": "running"},
            "projection": {"liveness": {"verdict": "live"}, "host": {"id": host}},
            "terminalState": "active",
            "liveness": "live",
        }
        receipt = {
            "runId": run_id,
            "taskId": task_id,
            "dispatchId": disp_id,
            "state": "ready",
            "mutation": {"requestId": req_id},
            "effects": [{"kind": "terminal", "role": "agent", "id": f"term_w_{n}"}],
        }
        if mode == "unobserved_turn_start":
            receipt["state"] = "outcome_unknown"
            receipt["turnStart"] = "unobserved"
            receipt["stage"] = "turn_start_unobserved"
        st.setdefault("requests", {})[req_id] = {
            "requestId": req_id,
            "state": "completed",
            "method": "orchestration.workerStart",
            "interpretation": "completed",
        }
        st.setdefault("replayed_receipts", {})[req_id] = receipt
        save_state(st)

        if mode == "kill_after_create":
            os.kill(os.getpid(), signal.SIGKILL)
        if mode == "timeout_after_create":
            time.sleep(5)
            sys.exit(1)
        if mode == "drop_stdout_after_create":
            sys.exit(1)
        if mode == "malformed_after_create":
            sys.stdout.write('{"ok":true,"result":{"dispatchId":"ctx_')
            sys.stdout.flush()
            sys.exit(0)
        if mode == "runtime_timeout_with_request_id":
            emit({
                "ok": False,
                "error": {
                    "code": "runtime_timeout",
                    "message": "The orchestration mutation may already have taken effect",
                    "data": {
                        "orchestrationRequestId": req_id,
                        "recovery": {
                            "orchestrationRequestId": req_id,
                            "disposition": "outcome_unknown",
                            "recoveryBlocked": False,
                            "workerDeathInferred": False,
                        },
                    },
                },
            }, 1)
        if mode == "unobserved_turn_start":
            emit({"ok": True, "result": receipt}, 1)

        emit({"ok": True, "result": receipt}, 0)

    emit({"ok": False, "error": {"code": "unknown_subcommand", "message": sub}}, 1)

    def test_dispatch_onto_existing_held_goal_keeps_free_text_commitments_and_prior_owner(self):
        review = "review=https://github.com/demo/repo/pull/9@" + "a" * 40
        held = ("- [hold-1] until=2027-01-01 choose deployment window; commit: notify ops before cutover. "
                "owner: run_h / task_h / ctx_h. answer: \"use Sunday 02:00 UTC\" " + review
                + ' cleanup={"worktree": "old-child"}')
        book = self.home / "data" / "backlog.md"
        book.write_text(f"# Backlog\n\n## Held for captain\n{held}\n\n## Open work\n\n## Done\n", encoding="utf-8")
        brief = self.build_brief("held.md", project="alpha", kind="ship", base="main")
        res = json.loads(run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "hold-1",
                              "--json"], env=self.env, cwd=self.home, check=True).stdout)
        rows = [l for l in book.read_text(encoding="utf-8").splitlines() if l.startswith("- [hold-1] ")]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        for kept in ("until=2027-01-01", "choose deployment window; commit: notify ops before cutover.",
                     'answer: "use Sunday 02:00 UTC"', review, 'cleanup={"worktree": "old-child"}',
                     "prev=run_h/task_h/ctx_h", "runs=run_h"):
            self.assertIn(kept, row)
        self.assertTrue(row.startswith("- [hold-1] until=2027-01-01 "))
        self.assertIn(f"owner: {res['run_id']} / {res['task_id']} / {res['dispatch_id']}.", row)
        self.assertEqual(row.count("owner:"), 1)
        rows_status = json.loads(run([FML, "status", "--json"], env=self.env, cwd=self.home, check=True).stdout)
        self.assertNotIn("unreadable", json.dumps(rows_status.get("errors", [])))

    def test_dispatch_applies_landing_gate_like_direct_worker_start(self):
        sha = "b" * 40
        brief = self.build_brief("land.md", project="alpha", kind="ship", base="main",
                                 body=f"Implement feature A.\nLand {self.proj_a} main feat {sha}\n")
        p = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-land"],
                env=self.env, cwd=self.home)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("hard rule 2", p.stderr)
        self.assertEqual(self.read_orca_state()["tasks"], [])
        self.assertEqual(self.intents(), [])

        (self.home / "state" / "afk.md").write_text("away\n", encoding="utf-8")
        order = self.t / "land-order.md"
        order.write_text(f"Land {self.proj_a} main feat {sha}\n", encoding="utf-8")
        p_afk = run([FML, "dispatch", "--project", "alpha", "--brief", str(order), "--goal", "goal-afk"],
                    env=self.env, cwd=self.home)
        self.assertNotEqual(p_afk.returncode, 0)
        self.assertIn("local-only landing waits for the captain's return", p_afk.stderr)
        self.assertEqual(self.read_orca_state()["tasks"], [])

    def test_retry_placement_uses_verified_host_and_fails_closed_without_one(self):
        brief = self.build_brief("retry-host.md", project="alpha", kind="ship", base="main")
        st = self.read_orca_state()
        st["tasks"].append({"id": "task_r2", "run_id": "run_main", "status": "failed",
                            "spec": brief.read_text(encoding="utf-8")})

        def detail(disp, projection, server=None):
            rec = {"dispatch": {"id": disp, "runId": "run_main", "taskId": "task_r2", "status": "failed",
                                "host": "local", "assigneeHandle": "term_x"},
                   "worker": {"state": "failed"}, "projection": projection,
                   "terminalState": "released", "liveness": "exited"}
            if server:
                rec["server"] = server
            return rec

        st["worker_details"]["ctx_loc"] = detail("ctx_loc", {"host": {"id": "local"}, "liveness": {"verdict": "exited"}})
        st["worker_details"]["ctx_srv"] = detail("ctx_srv", {"liveness": {"verdict": "exited"}}, {"name": "paired-box"})
        st["worker_details"]["ctx_nohost"] = detail("ctx_nohost", {"liveness": {"verdict": "exited"}})
        self.write_orca_state(st)
        tail = (f"--task task_r2 --run run_main --worktree new-child --repo path:{self.proj_a} --base-branch main "
                "--agent codex --model model-ship --effort high")

        self.allowed(self.bash(f"orca orchestration worker-start --environment local --retry-of ctx_loc {tail}"))
        self.denied(self.bash(f"orca orchestration worker-start --on paired-box --retry-of ctx_loc {tail}"),
                    "ran on local")
        self.denied(self.bash(f"orca orchestration worker-start --environment local --retry-of ctx_srv {tail}"),
                    "pass explicit --on paired-box")
        # dispatch.host is not a verified worker-show host field: no silent fallback to this machine
        self.denied(self.bash(f"orca orchestration worker-start --environment local --retry-of ctx_nohost {tail}"),
                    "cannot determine original host")
        p = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--task", "task_r2",
                 "--retry-of", "ctx_nohost", "--goal", "goal-nohost"], env=self.env, cwd=self.home)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("cannot determine original host", p.stderr)

    def test_context_reports_malformed_intent_wal_as_unknown(self):
        idir = self.home / "state" / "intents"
        idir.mkdir(mode=0o700, parents=True, exist_ok=True)
        (idir / "bad.json").write_text(json.dumps({"intent_id": "not-a-uuid", "phase": "prepared"}),
                                       encoding="utf-8")
        ctx = run([FML, "context"], env=self.env, cwd=self.home, check=True).stdout
        self.assertIn("pending_intents=unknown", ctx)
        self.assertIn("recovery_required=unknown", ctx)
        self.assertNotIn("pending_intents=1", ctx)


if __name__ == "__main__":
    main()
'''


class StateAndDispatchT8(GuardBase):
    def setUp(self):
        super().setUp()
        self.proj_a = self.t / "repos" / "alpha"
        self.proj_b = self.t / "repos" / "beta"
        for p in (self.proj_a, self.proj_b):
            p.mkdir(parents=True)
            run(["git", "-C", p, "init", "-q", "-b", "main"], env=self.env, check=True)

        # Tier1 migrated project registry + rules (ensuring PR3 goes through PR2 rule gates)
        (self.home / "data" / "projects.md").write_text(
            "# Projects\n\n## Projects\n"
            f"{self.proj_a} | local-only | off | alpha repo | alpha | rules=file\n"
            f"{self.proj_b} | local-only | off | beta repo | beta | rules=none\n\n"
            "## Dispatch\n"
            "ship | codex | model-ship | high\n"
            "scout | claude | model-scout | medium\n",
            encoding="utf-8",
        )
        (self.home / "data" / "rules.md").write_text("Global mandatory rule: TDD first.\n", encoding="utf-8")
        (self.home / "data" / "projects" / "alpha").mkdir(parents=True)
        (self.home / "data" / "projects" / "alpha" / "rules.md").write_text(
            "Alpha mandatory rule: keep schema strict.\n", encoding="utf-8"
        )
        (self.home / "AGENTS.md").write_text("# supervisor\n", encoding="utf-8")

        # Install stateful fake Orca CLI
        self.bin = self.t / "fake-bin"
        self.bin.mkdir()
        self.state_file = self.t / "orca_state.json"
        self.orca_log = self.t / "orca_calls.jsonl"
        self.orca_log.write_text("", encoding="utf-8")
        self.orca_cli = self.bin / "orca"
        self.orca_cli.write_text(FAKE_ORCA_SERVER, encoding="utf-8")
        self.orca_cli.chmod(0o700)

        self.write_orca_state({
            "seq": 0,
            "current_run": "run_main",
            "runtime": {"reachable": True},
            "terminals": {
                "term_sup": {
                    "handle": "term_sup", "connected": True, "writable": True, "ptyId": "pty_1",
                    "worktreePath": str(self.home), "agentIdentity": "claude", "tabId": "tab1", "leafId": "leaf1",
                },
            },
            "repos": [
                {"id": "repo_a", "path": str(self.proj_a), "displayName": "alpha"},
                {"id": "repo_b", "path": str(self.proj_b), "displayName": "beta"},
            ],
            "tasks": [],
            "workers": [],
            "worker_details": {},
            "requests": {},
            "replayed_receipts": {},
            "gates": [],
            "faults": {},
        })
        self.env.update(
            PATH=f"{self.bin}:{self.env['PATH']}",
            ORCA_CLI_COMMAND=str(self.orca_cli),
            ORCA_TERMINAL_HANDLE="term_sup",
            ORCA_PANE_KEY="tab1:leaf1",
            FAKE_ORCA_STATE=str(self.state_file),
            FAKE_ORCA_LOG=str(self.orca_log),
            FML_QUERY_TIMEOUT="2",
        )
        self.lock(os.getpid())

    def read_orca_state(self):
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def write_orca_state(self, st):
        self.state_file.write_text(json.dumps(st, indent=2), encoding="utf-8")

    def orca_calls(self):
        return [json.loads(line) for line in self.orca_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def build_brief(self, name="b1.md", project="alpha", kind="ship", body="Implement feature A.\n",
                    base="main", worktree="new-child", agent="codex", model="model-ship", effort="high"):
        body_f = self.t / f"body-{name}"
        body_f.write_text(body, encoding="utf-8")
        out = self.home / "state" / "briefs" / name
        cmd = [str(FML), "brief", "build", "--project", project, "--kind", kind,
               "--body", str(body_f), "--out", str(out), "--worktree", worktree,
               "--agent", agent, "--model", model, "--effort", effort]
        if base:
            cmd += ["--base", base]
        run(cmd, env=self.env, cwd=self.home, check=True)
        return out

    def intents(self):
        idir = self.home / "state" / "intents"
        if not idir.is_dir():
            return []
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(idir.glob("*.json"))]

    # --------------------------------------------------------------- 4.1 status

    def test_status_json_text_budget_filters_history_and_no_mail_consume(self):
        # Record active run + historical run + held/due + review link
        (self.home / "data" / "backlog.md").write_text(
            "# Backlog\n\n"
            "## Held for captain\n"
            "- [hold-due] until=2000-01-01 project=alpha choose API\n\n"
            "## Open work\n"
            "- [goal-a] project=alpha delivery=local-only base=main placement=local/new-child owner: run_old / task_old / ctx_old.\n\n"
            "## Done\n"
            "- [goal-hist] project=beta delivery=local-only base=main owner: run_hist / task_h / ctx_h.\n",
            encoding="utf-8",
        )
        st = self.read_orca_state()
        st["worker_page_size"] = 1
        st["workers"] = [
            {"dispatchId": "ctx_old", "taskId": "task_old", "runId": "run_old", "state": "ready", "liveness": "live", "terminalState": "active"},
            {"dispatchId": "ctx_old2", "taskId": "task_old2", "runId": "run_old", "state": "succeeded", "liveness": "exited", "terminalState": "released"},
            {"dispatchId": "ctx_h", "taskId": "task_h", "runId": "run_hist", "state": "succeeded", "liveness": "exited", "terminalState": "released"},
        ]
        st["tasks"] = [
            {"id": "task_ready_1", "run_id": "run_main", "status": "ready", "spec": "ready task"},
        ]
        self.write_orca_state(st)

        before_backlog = (self.home / "data" / "backlog.md").read_bytes()

        # Full JSON status
        p_json = run([FML, "status", "--json"], env=self.env, cwd=self.home, check=True)
        payload = json.loads(p_json.stdout)
        self.assertEqual(payload["schema_version"], "fml-status-v1")
        self.assertEqual(payload["coverage"], "complete")
        self.assertEqual(payload["supervision"], "managed")
        self.assertIn("sources", payload)
        self.assertIn("counts", payload)
        self.assertEqual(payload["errors"], [])
        run_ids = {r["run_id"] for r in payload["runs"]}
        # Active runs include verified run_current (run_main) AND older still-open run_old
        self.assertEqual(run_ids, {"run_main", "run_old"})
        # Historical run_hist is NOT in active runs by default, but queryable explicitly via --run
        self.assertGreaterEqual(payload["counts"]["historical_runs"], 1)
        p_hist = run([FML, "status", "--run", "run_hist", "--json"], env=self.env, cwd=self.home, check=True)
        hist_data = json.loads(p_hist.stdout)
        self.assertEqual([r["run_id"] for r in hist_data["runs"]], ["run_hist"])
        self.assertTrue(hist_data["runs"][0]["historical"])

        # Project filter resolves slug cleanly; basename / unknown project fails closed
        p_proj = run([FML, "status", "--project", "alpha", "--json"], env=self.env, cwd=self.home, check=True)
        proj_data = json.loads(p_proj.stdout)
        self.assertEqual({r["run_id"] for r in proj_data["runs"]}, {"run_old"})
        p_page = run([FML, "status", "--limit", "1", "--offset", "1", "--json"], env=self.env, cwd=self.home, check=True)
        page_data = json.loads(p_page.stdout)
        self.assertEqual(len(page_data["runs"]), 1)
        self.assertEqual(page_data["pagination"]["omitted_runs"], 1)
        p_bad = run([FML, "status", "--project", "nonexistent"], env=self.env, cwd=self.home)
        self.assertNotEqual(p_bad.returncode, 0)

        # Text output stays <= 1024 UTF-8 bytes even with many runs & errors never truncated
        p_text = run([FML, "status"], env=self.env, cwd=self.home, check=True)
        self.assertLessEqual(len(p_text.stdout.encode("utf-8")), 1024)
        self.assertIn("coverage=complete", p_text.stdout)

        # Never wrote worker mirror back to backlog, and never consumed mail
        self.assertEqual((self.home / "data" / "backlog.md").read_bytes(), before_backlog)
        self.assertEqual(self.read_orca_state().get("mail_consumed", 0), 0)

    def test_status_unowned_run_current_not_adopted_in_external_and_partial_errors_never_truncated(self):
        # External mode (no ORCA_TERMINAL_HANDLE): run-current returns run_other which is NOT recorded in this home
        ext_env = dict(self.env)
        ext_env.pop("ORCA_TERMINAL_HANDLE", None)
        ext_env.pop("ORCA_PANE_KEY", None)
        st = self.read_orca_state()
        st["current_run"] = "run_external_other"
        # Add 25 owned runs (exceeding 1024-byte text budget), one failing on page 2
        lines = ["# Backlog", "", "## Open work"]
        for i in range(25):
            lines.append(f"- [g{i}] project=alpha owner: run_owned_{i:02d} / task_{i} / ctx_{i}.")
        (self.home / "data" / "backlog.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        st["worker_page_size"] = 1
        st["workers"] = [
            {"dispatchId": "ctx_p1", "taskId": "task_1", "runId": "run_owned_00", "state": "ready", "liveness": "live"},
            {"dispatchId": "ctx_p2", "taskId": "task_2", "runId": "run_owned_00", "state": "ready", "liveness": "live"},
        ]
        st["faults"]["worker_list_fail_runs"] = {"run_owned_00": "second_page_fail"}
        self.write_orca_state(st)

        p_json = run([FML, "status", "--json"], env=ext_env, cwd=self.home)
        self.assertNotEqual(p_json.returncode, 0)
        data = json.loads(p_json.stdout)
        self.assertEqual(data["supervision"], "external")
        self.assertEqual(data["coverage"], "partial")
        # Must NOT adopt run_external_other
        self.assertNotIn("run_external_other", {r["run_id"] for r in data["runs"]})
        self.assertTrue(any("run_owned_00" in e["source"] for e in data["errors"]))

        # Text output must stay <= 1024 bytes AND must NOT truncate the partial/error indicator
        p_txt = run([FML, "status"], env=ext_env, cwd=self.home)
        self.assertNotEqual(p_txt.returncode, 0)
        self.assertLessEqual(len(p_txt.stdout.encode("utf-8")), 1024)
        self.assertIn("coverage=partial", p_txt.stdout)
        self.assertIn("incomplete:", p_txt.stdout)
        self.assertIn("omitted_runs=", p_txt.stdout)

    # --------------------------------------------------------------- 4.2 dispatch + WAL + PR2 gate

    def test_dispatch_goes_through_pr2_rules_writes_uuid4_wal_and_links_backlog(self):
        brief = self.build_brief("ship1.md", project="alpha", kind="ship", base="main")
        p = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-1", "--json"],
                env=self.env, cwd=self.home, check=True)
        res = json.loads(p.stdout)
        self.assertEqual(res["phase"], "linked")
        self.assertRegex(res["intent_id"], UUID4_RE)
        self.assertEqual(res["project_id"], "alpha")
        self.assertEqual(res["run_id"], "run_main")
        self.assertTrue(res["task_id"].startswith("task_"))
        self.assertTrue(res["dispatch_id"].startswith("ctx_"))
        self.assertTrue(res["orca_request_id"].startswith("req_"))

        # Check WAL file permissions (0600) and dir permissions (0700) and no raw brief body/secrets
        idir = self.home / "state" / "intents"
        self.assertEqual(stat.S_IMODE(idir.stat().st_mode), 0o700)
        wal_path = idir / f"{res['intent_id']}.json"
        self.assertEqual(stat.S_IMODE(wal_path.stat().st_mode), 0o600)
        wal = json.loads(wal_path.read_text(encoding="utf-8"))
        self.assertEqual(wal["phase"], "linked")
        self.assertEqual(wal["schema_version"], 1)
        self.assertNotIn("Implement feature A.", json.dumps(wal))

        # Check exact-token FML-Intent header stored in Orca task.spec
        st = self.read_orca_state()
        self.assertEqual(len(st["tasks"]), 1)
        self.assertIn(f"FML-Intent: {res['intent_id']}", st["tasks"][0]["spec"])
        self.assertIn("Alpha mandatory rule: keep schema strict.", st["tasks"][0]["spec"])

        # Check backlog link (cross-system link only, no worker running/liveness mirror)
        book = (self.home / "data" / "backlog.md").read_text(encoding="utf-8")
        self.assertIn("[goal-1]", book)
        self.assertIn("project=alpha", book)
        self.assertIn("delivery=local-only", book)
        self.assertIn("base=main", book)
        self.assertIn(f"owner: {res['run_id']} / {res['task_id']} / {res['dispatch_id']}", book)
        self.assertIn(f"intent={res['intent_id']}", book)
        self.assertNotIn("liveness=", book)

        # Calling fml dispatch again with the SAME --intent MUST be idempotent (no second dispatch)
        p2 = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-1",
                  "--intent", res["intent_id"], "--json"], env=self.env, cwd=self.home, check=True)
        res2 = json.loads(p2.stdout)
        self.assertEqual(res2["dispatch_id"], res["dispatch_id"])
        self.assertEqual(len(self.read_orca_state()["tasks"]), 1)

        # Tampering with project rules on disk MUST cause fml dispatch to fail closed (PR2 gate)
        (self.home / "data" / "projects" / "alpha" / "rules.md").write_text("Changed rule v2\n", encoding="utf-8")
        p_stale = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-stale"],
                      env=self.env, cwd=self.home)
        self.assertNotEqual(p_stale.returncode, 0)
        self.assertEqual(len(self.read_orca_state()["tasks"]), 1)

        # Without supervisor lock, fml dispatch MUST fail closed
        (self.home / "state" / "session.lock").unlink()
        p_nolock = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-nolock"],
                       env=self.env, cwd=self.home)
        self.assertNotEqual(p_nolock.returncode, 0)

    # --------------------------------------------------------------- T8 crash boundaries & recovery table

    def test_t8_crash_boundaries_and_recovery_link_existing_no_duplicate_dispatch(self):
        """Inject kill, timeout, dropped stdout, malformed JSON, runtime_timeout with requestId
        after remote creation: each leaves WAL unknown, pauses new dispatch for same goal,
        and fml recover links the exact single match without creating a second dispatch."""
        for idx, fault in enumerate([
            "kill_after_create",
            "timeout_after_create",
            "drop_stdout_after_create",
            "malformed_after_create",
            "runtime_timeout_with_request_id",
        ]):
            with self.subTest(fault=fault):
                goal = f"goal-{fault}"
                brief = self.build_brief(f"b-{idx}.md", project="alpha", kind="ship", base="main")
                st = self.read_orca_state()
                before_tasks = len(st["tasks"])
                st["faults"]["next_start_fault"] = fault
                self.write_orca_state(st)

                p = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", goal, "--json"],
                        env=self.env, cwd=self.home)
                self.assertNotEqual(p.returncode, 0)

                # Orca actually created 1 task
                self.assertEqual(len(self.read_orca_state()["tasks"]), before_tasks + 1)
                # WAL exists and is unknown/submitting
                matching = [w for w in self.intents() if w["goal_id"] == goal]
                self.assertEqual(len(matching), 1)
                intent_id = matching[0]["intent_id"]
                self.assertIn(matching[0]["phase"], ("submitting", "unknown"))

                # Attempting a second dispatch for the SAME goal MUST be refused while WAL is unresolved
                p_dup = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", goal],
                            env=self.env, cwd=self.home)
                self.assertNotEqual(p_dup.returncode, 0)
                self.assertEqual(len(self.read_orca_state()["tasks"]), before_tasks + 1)

                # Recover --execute links existing without creating a second dispatch!
                p_rec = run([FML, "recover", intent_id, "--execute", "--json"], env=self.env, cwd=self.home, check=True)
                rec = json.loads(p_rec.stdout)
                self.assertEqual(rec["action"], "link_existing")
                self.assertEqual(rec["phase"], "linked")
                self.assertEqual(len(self.read_orca_state()["tasks"]), before_tasks + 1)
                self.assertIn(f"[{goal}]", (self.home / "data" / "backlog.md").read_text(encoding="utf-8"))

    def test_t8_local_backlog_write_failure_leaves_wal_unknown_and_recovers_cleanly(self):
        brief = self.build_brief("iofail.md", project="alpha", kind="ship", base="main")
        # Make data/backlog.md a read-only dir-protected failure by making data/ non-writable
        data_dir = self.home / "data"
        data_dir.chmod(0o500)
        try:
            p = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-iofail", "--json"],
                    env=self.env, cwd=self.home)
            self.assertNotEqual(p.returncode, 0)
        finally:
            data_dir.chmod(0o700)

        wals = [w for w in self.intents() if w["goal_id"] == "goal-iofail"]
        self.assertEqual(len(wals), 1)
        self.assertEqual(wals[0]["phase"], "unknown")
        self.assertTrue(wals[0]["dispatch_id"])
        self.assertEqual(len(self.read_orca_state()["tasks"]), 1)

        # Recover completes the backlog link without creating a second task
        p_rec = run([FML, "recover", wals[0]["intent_id"], "--execute", "--json"], env=self.env, cwd=self.home, check=True)
        rec = json.loads(p_rec.stdout)
        self.assertEqual(rec["action"], "link_existing")
        self.assertEqual(len(self.read_orca_state()["tasks"]), 1)
        self.assertIn("[goal-iofail]", (self.home / "data" / "backlog.md").read_text(encoding="utf-8"))

    def test_t8_recovery_table_prepared_ready_replay_conflict_unknown_and_residual(self):
        # 1) prepared intent (provably before submitting) -> can_submit_once -> executes once
        brief = self.build_brief("prep.md", project="alpha", kind="ship", base="main")
        prep_id = str(uuid.uuid4())
        idir = self.home / "state" / "intents"
        idir.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Create via fml dispatch --prepare-only? No, write a valid prepared WAL directly to simulate crash right after step 2
        staged = idir / f"{prep_id}.brief.md"
        orig_text = brief.read_text(encoding="utf-8")
        staged.write_text(orig_text.replace("Never address the captain.", f"Never address the captain.\nFML-Intent: {prep_id}"), encoding="utf-8")
        import hashlib
        g_sha = hashlib.sha256((self.home / "data" / "rules.md").read_bytes()).hexdigest()
        p_sha = hashlib.sha256((self.home / "data" / "projects" / "alpha" / "rules.md").read_bytes()).hexdigest()
        r_sha = hashlib.sha256(f"{g_sha}:{p_sha}".encode()).hexdigest()
        b_sha = hashlib.sha256(orig_text.encode("utf-8")).hexdigest()
        (idir / f"{prep_id}.json").write_text(json.dumps({
            "schema_version": 1, "intent_id": prep_id, "goal_id": "goal-prep",
            "project_id": "alpha", "project_path": str(self.proj_a), "kind": "ship", "delivery": "local-only",
            "operation": "new",
            "expected": {"run": "run_main", "host": "local", "repo": f"path:{self.proj_a}", "worktree": "new-child", "base": "main", "placement": "local/new-child"},
            "brief_path": str(brief), "staged_brief_path": str(staged),
            "brief_sha256": b_sha, "rules_sha256": r_sha,
            "global_rules_sha256": g_sha, "project_rules_sha256": p_sha,
            "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z",
            "phase": "prepared", "orca_request_id": None,
            "orca_command": ["orchestration", "worker-start", "--environment", "local", "--spec-file", str(staged),
                             "--worktree", "new-child", "--repo", f"path:{self.proj_a}", "--base-branch", "main",
                             "--agent", "codex", "--model", "model-ship", "--effort", "high", "--run", "run_main"],
            "task_id": None, "dispatch_id": None, "run_id": None, "residual_resources": [], "last_error": None, "recovery_note": None,
        }), encoding="utf-8")
        p_plan = run([FML, "recover", prep_id, "--json"], env=self.env, cwd=self.home, check=True)
        self.assertEqual(json.loads(p_plan.stdout)["action"], "can_submit_once")
        p_exec = run([FML, "recover", prep_id, "--execute", "--json"], env=self.env, cwd=self.home, check=True)
        self.assertEqual(json.loads(p_exec.stdout)["phase"], "linked")
        self.assertEqual(len(self.read_orca_state()["tasks"]), 1)

        # 2) Ready task with exact intent match & no dispatch -> reuse_ready_task (no second task created)
        ready_id = str(uuid.uuid4())
        staged_ready = idir / f"{ready_id}.brief.md"
        ready_spec = orig_text.replace("Never address the captain.", f"Never address the captain.\nFML-Intent: {ready_id}")
        staged_ready.write_text(ready_spec, encoding="utf-8")
        st = self.read_orca_state()
        st["tasks"].append({"id": "task_ready_reuse", "run_id": "run_main", "status": "ready", "spec": ready_spec})
        self.write_orca_state(st)
        (idir / f"{ready_id}.json").write_text(json.dumps({
            "schema_version": 1, "intent_id": ready_id, "goal_id": "goal-ready",
            "project_id": "alpha", "project_path": str(self.proj_a), "kind": "ship", "delivery": "local-only",
            "operation": "new",
            "expected": {"run": "run_main", "host": "local", "repo": f"path:{self.proj_a}", "worktree": "new-child", "base": "main", "placement": "local/new-child"},
            "brief_path": str(brief), "staged_brief_path": str(staged_ready),
            "brief_sha256": b_sha, "rules_sha256": r_sha,
            "global_rules_sha256": g_sha, "project_rules_sha256": p_sha,
            "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z",
            "phase": "submitting", "orca_request_id": None,
            "orca_command": ["orchestration", "worker-start", "--environment", "local", "--spec-file", str(staged_ready),
                             "--worktree", "new-child", "--repo", f"path:{self.proj_a}", "--base-branch", "main",
                             "--agent", "codex", "--model", "model-ship", "--effort", "high", "--run", "run_main"],
            "task_id": None, "dispatch_id": None, "run_id": None, "residual_resources": [], "last_error": None, "recovery_note": None,
        }), encoding="utf-8")
        p_reuse = run([FML, "recover", ready_id, "--execute", "--json"], env=self.env, cwd=self.home, check=True)
        reuse_res = json.loads(p_reuse.stdout)
        self.assertEqual(reuse_res["action"], "reuse_ready_task")
        self.assertEqual(reuse_res["task_id"], "task_ready_reuse")
        self.assertEqual(reuse_res["phase"], "linked")
        # Still only 2 tasks total (no duplicate task created!)
        self.assertEqual(len(self.read_orca_state()["tasks"]), 2)

        # 3) Multiple matches -> conflict, stop, preserve all resources
        dup_id = str(uuid.uuid4())
        dup_spec = orig_text.replace("Never address the captain.", f"Never address the captain.\nFML-Intent: {dup_id}")
        st = self.read_orca_state()
        st["tasks"].append({"id": "task_dup_1", "run_id": "run_main", "status": "dispatched", "spec": dup_spec})
        st["tasks"].append({"id": "task_dup_2", "run_id": "run_main", "status": "dispatched", "spec": dup_spec})
        self.write_orca_state(st)
        (idir / f"{dup_id}.json").write_text(json.dumps({
            "schema_version": 1, "intent_id": dup_id, "goal_id": "goal-dup",
            "project_id": "alpha", "project_path": str(self.proj_a), "kind": "ship", "delivery": "local-only",
            "operation": "new",
            "expected": {"run": "run_main", "host": "local", "repo": f"path:{self.proj_a}", "worktree": "new-child", "base": "main", "placement": "local/new-child"},
            "brief_path": str(brief), "staged_brief_path": str(staged_ready),
            "brief_sha256": b_sha, "rules_sha256": r_sha,
            "global_rules_sha256": g_sha, "project_rules_sha256": p_sha,
            "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z",
            "phase": "unknown", "orca_request_id": None, "orca_command": [],
            "task_id": None, "dispatch_id": None, "run_id": None, "residual_resources": [], "last_error": None, "recovery_note": None,
        }), encoding="utf-8")
        p_dup = run([FML, "recover", dup_id, "--execute", "--json"], env=self.env, cwd=self.home)
        self.assertNotEqual(p_dup.returncode, 0)
        self.assertEqual(json.loads(p_dup.stdout)["action"], "conflict")

        # 4) Wrong run/scope mismatch -> conflict
        wrong_id = str(uuid.uuid4())
        wrong_spec = orig_text.replace("Never address the captain.", f"Never address the captain.\nFML-Intent: {wrong_id}")
        st = self.read_orca_state()
        st["tasks"].append({"id": "task_wrong_run", "run_id": "run_other", "status": "dispatched", "spec": wrong_spec})
        self.write_orca_state(st)
        book_text = (self.home / "data" / "backlog.md").read_text(encoding="utf-8")
        book_text = book_text.replace(
            "## Open work\n",
            "## Open work\n- [other-run] project=alpha owner: run_other / task_x / ctx_x.\n",
            1,
        )
        (self.home / "data" / "backlog.md").write_text(book_text, encoding="utf-8")
        (idir / f"{wrong_id}.json").write_text(json.dumps({
            "schema_version": 1, "intent_id": wrong_id, "goal_id": "goal-wrong-run",
            "project_id": "alpha", "project_path": str(self.proj_a), "kind": "ship", "delivery": "local-only",
            "operation": "new",
            "expected": {"run": "run_main", "host": "local", "repo": f"path:{self.proj_a}", "worktree": "new-child", "base": "main", "placement": "local/new-child"},
            "brief_path": str(brief), "staged_brief_path": str(staged_ready),
            "brief_sha256": b_sha, "rules_sha256": r_sha,
            "global_rules_sha256": g_sha, "project_rules_sha256": p_sha,
            "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z",
            "phase": "unknown", "orca_request_id": None, "orca_command": [],
            "task_id": None, "dispatch_id": None, "run_id": None, "residual_resources": [], "last_error": None, "recovery_note": None,
        }), encoding="utf-8")
        p_wrong = run([FML, "recover", wrong_id, "--execute", "--json"], env=self.env, cwd=self.home)
        self.assertNotEqual(p_wrong.returncode, 0)
        self.assertEqual(json.loads(p_wrong.stdout)["action"], "conflict")

        # 5) No match + incomplete query / no non-existence proof -> unknown_hold (NO re-dispatch)
        unk_id = str(uuid.uuid4())
        st = self.read_orca_state()
        st["faults"]["task_list_fail_runs"] = {"run_main": "runtime_unavailable"}
        self.write_orca_state(st)
        (idir / f"{unk_id}.json").write_text(json.dumps({
            "schema_version": 1, "intent_id": unk_id, "goal_id": "goal-unk",
            "project_id": "alpha", "project_path": str(self.proj_a), "kind": "ship", "delivery": "local-only",
            "operation": "new",
            "expected": {"run": "run_main", "host": "local", "repo": f"path:{self.proj_a}", "worktree": "new-child", "base": "main", "placement": "local/new-child"},
            "brief_path": str(brief), "staged_brief_path": str(staged_ready),
            "brief_sha256": b_sha, "rules_sha256": r_sha,
            "global_rules_sha256": g_sha, "project_rules_sha256": p_sha,
            "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z",
            "phase": "unknown", "orca_request_id": None, "orca_command": [],
            "task_id": None, "dispatch_id": None, "run_id": None, "residual_resources": [], "last_error": None, "recovery_note": None,
        }), encoding="utf-8")
        p_unk = run([FML, "recover", unk_id, "--execute", "--json"], env=self.env, cwd=self.home)
        self.assertNotEqual(p_unk.returncode, 0)
        self.assertEqual(json.loads(p_unk.stdout)["action"], "unknown_hold")
        st = self.read_orca_state()
        st["faults"]["task_list_fail_runs"] = {}
        self.write_orca_state(st)

        # 5b) Complete query + request-show state=="absent" is STILL not non-existence proof -> unknown_hold
        abs_id = str(uuid.uuid4())
        tasks_before_abs = len(self.read_orca_state()["tasks"])
        (idir / f"{abs_id}.json").write_text(json.dumps({
            "schema_version": 1, "intent_id": abs_id, "goal_id": "goal-absent",
            "project_id": "alpha", "project_path": str(self.proj_a), "kind": "ship", "delivery": "local-only",
            "operation": "new",
            "expected": {"run": "run_main", "host": "local", "repo": f"path:{self.proj_a}", "worktree": "new-child", "base": "main", "placement": "local/new-child"},
            "brief_path": str(brief), "staged_brief_path": str(staged_ready),
            "brief_sha256": b_sha, "rules_sha256": r_sha,
            "global_rules_sha256": g_sha, "project_rules_sha256": p_sha,
            "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z",
            "phase": "unknown", "orca_request_id": "req_absent_999", "orca_command": [],
            "task_id": None, "dispatch_id": None, "run_id": None, "residual_resources": [], "last_error": None, "recovery_note": None,
        }), encoding="utf-8")
        p_abs = run([FML, "recover", abs_id, "--execute", "--json"], env=self.env, cwd=self.home)
        self.assertNotEqual(p_abs.returncode, 0)
        abs_out = json.loads(p_abs.stdout)
        self.assertEqual(abs_out["action"], "unknown_hold")
        self.assertEqual(len(self.read_orca_state()["tasks"]), tasks_before_abs)

        # 6) Residual resources from failed start -> retain_and_report, never auto-clean
        st = self.read_orca_state()
        st["faults"]["next_start_fault"] = "residual_failed_start"
        self.write_orca_state(st)
        p_res = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-resid", "--json"],
                    env=self.env, cwd=self.home)
        self.assertNotEqual(p_res.returncode, 0)
        res_wal = [w for w in self.intents() if w["goal_id"] == "goal-resid"][0]
        self.assertEqual(res_wal["phase"], "unknown")
        self.assertTrue(res_wal["residual_resources"])
        p_res_rec = run([FML, "recover", res_wal["intent_id"], "--execute", "--json"], env=self.env, cwd=self.home)
        self.assertNotEqual(p_res_rec.returncode, 0)
        self.assertEqual(json.loads(p_res_rec.stdout)["action"], "retain_and_report")

        # 7) Provably not_sent with requestId -> replay_request using --retry-request <original id>
        st = self.read_orca_state()
        st["faults"]["next_start_fault"] = "not_sent_error"
        self.write_orca_state(st)
        p_ns = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-notsent", "--json"],
                   env=self.env, cwd=self.home)
        self.assertNotEqual(p_ns.returncode, 0)
        ns_wal = [w for w in self.intents() if w["goal_id"] == "goal-notsent"][0]
        self.assertTrue(ns_wal["orca_request_id"])
        self.assertEqual(ns_wal["recovery_note"], "not_sent")
        p_ns_rec = run([FML, "recover", ns_wal["intent_id"], "--execute", "--json"], env=self.env, cwd=self.home, check=True)
        ns_rec = json.loads(p_ns_rec.stdout)
        self.assertEqual(ns_rec["action"], "replay_request")
        self.assertEqual(ns_rec["phase"], "linked")
        # Verify --retry-request <original id> was passed to Orca
        ws_calls = [c for c in self.orca_calls() if c[:2] == ["orchestration", "worker-start"]]
        self.assertIn("--retry-request", ws_calls[-1])
        self.assertIn(ns_wal["orca_request_id"], ws_calls[-1])

    # --------------------------------------------------------------- 4.3 Orca lifecycle, release, blocked, retry, unobserved

    def test_t8_unobserved_turn_start_recorded_without_retry_and_release_recovery(self):
        # 1) Unobserved turn start (start-unconfirmed) -> linked with diagnostic signal, NO retry/Enter
        brief = self.build_brief("unobs.md", project="alpha", kind="ship", base="main")
        st = self.read_orca_state()
        st["faults"]["next_start_fault"] = "unobserved_turn_start"
        self.write_orca_state(st)
        p = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-unobs", "--json"],
                env=self.env, cwd=self.home, check=True)
        res = json.loads(p.stdout)
        self.assertEqual(res["phase"], "linked")
        self.assertEqual(res["diagnostic"], "start_unconfirmed")
        self.assertEqual(len(self.read_orca_state()["tasks"]), 1)

        # 2) release_pending & release_unknown with max 2 retries and NO --retry-request
        disp_id = res["dispatch_id"]
        st = self.read_orca_state()
        # Still active/running -> refuse release!
        p_live = run([FML, "release", "--dispatch", disp_id, "--json"], env=self.env, cwd=self.home)
        self.assertNotEqual(p_live.returncode, 0)

        # Mark worker settled (succeeded) + exited
        st["worker_details"][disp_id]["worker"]["state"] = "succeeded"
        st["worker_details"][disp_id]["liveness"] = "exited"
        st["worker_details"][disp_id]["projection"]["liveness"]["verdict"] = "exited"
        # First test release_pending -> returns 0 with state=release_pending, does not loop blindly
        st["faults"]["release_sequence"] = ["release_pending"]
        self.write_orca_state(st)
        p_pend = run([FML, "release", "--dispatch", disp_id, "--json"], env=self.env, cwd=self.home, check=True)
        self.assertEqual(json.loads(p_pend.stdout)["state"], "release_pending")

        # Next test release_unknown -> worker-show recheck -> fresh retry WITHOUT --retry-request -> released
        st = self.read_orca_state()
        st["release_calls"] = []
        st["faults"]["release_sequence"] = ["release_unknown", "release_unknown", "released"]
        self.write_orca_state(st)
        p_rel = run([FML, "release", "--dispatch", disp_id, "--json"], env=self.env, cwd=self.home, check=True)
        rel_out = json.loads(p_rel.stdout)
        self.assertEqual(rel_out["state"], "released")
        self.assertEqual(rel_out["attempts"], 3)
        # Verify NO --retry-request was ever used on worker-release retries
        calls = self.read_orca_state()["release_calls"]
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(c["retry_request"] is None for c in calls))

        # Already released -> 0 additional worker-release calls!
        st = self.read_orca_state()
        st["release_calls"] = []
        self.write_orca_state(st)
        p_again = run([FML, "release", "--dispatch", disp_id, "--json"], env=self.env, cwd=self.home, check=True)
        self.assertEqual(json.loads(p_again.stdout)["state"], "already_released")
        self.assertEqual(self.read_orca_state()["release_calls"], [])

        # Exceeding max 2 retries (3 consecutive release_unknown) -> stops fail-closed (exit != 0)
        st = self.read_orca_state()
        st["worker_details"][disp_id]["terminalState"] = "reclaimable"
        st["release_calls"] = []
        st["faults"]["release_sequence"] = ["release_unknown", "release_unknown", "release_unknown", "released"]
        self.write_orca_state(st)
        p_exhaust = run([FML, "release", "--dispatch", disp_id, "--json"], env=self.env, cwd=self.home)
        self.assertNotEqual(p_exhaust.returncode, 0)
        self.assertEqual(len(self.read_orca_state()["release_calls"]), 3)

    def test_t8_blocked_task_update_and_retry_placement_guards(self):
        # Unknown/blocked task cannot be automatically task-update --status ready (#50022 conservative default)
        st = self.read_orca_state()
        st["tasks"].append({"id": "task_blk", "run_id": "run_main", "status": "blocked", "spec": "blocked task"})
        self.write_orca_state(st)
        self.denied(self.bash("orca orchestration task-update --id task_blk --status ready --run run_main"), "blocked")
        # Passive --note update is still allowed
        self.allowed(self.bash("orca orchestration task-update --id task_blk --note 'still waiting'"))

        # Retry placement: remote dispatch CANNOT silently retry on local without matching --on / placement
        brief = self.build_brief("retry.md", project="alpha", kind="ship", base="main")
        spec = brief.read_text(encoding="utf-8")
        st = self.read_orca_state()
        st["tasks"].append({"id": "task_r1", "run_id": "run_main", "status": "failed", "spec": spec})
        st["worker_details"]["ctx_remote"] = {
            "dispatch": {"id": "ctx_remote", "runId": "run_main", "taskId": "task_r1", "status": "failed",
                         "host": "paired-box", "assigneeHandle": "term_rem"},
            "worker": {"state": "failed", "stage": "failed"},
            "projection": {"liveness": {"verdict": "exited"}, "host": {"id": "paired-box"}},
            "terminalState": "released",
            "liveness": "exited",
        }
        st["worker_details"]["ctx_live"] = {
            "dispatch": {"id": "ctx_live", "runId": "run_main", "taskId": "task_r1", "status": "running",
                         "host": "local", "assigneeHandle": "term_loc"},
            "worker": {"state": "running", "stage": "running"},
            "projection": {"liveness": {"verdict": "unverifiable"}, "host": {"id": "local"}},
            "terminalState": "active",
            "liveness": "unverifiable",
        }
        self.write_orca_state(st)

        # Retrying remote dispatch as local MUST be refused
        p_rem = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--task", "task_r1",
                     "--retry-of", "ctx_remote", "--goal", "goal-retry-rem"], env=self.env, cwd=self.home)
        self.assertNotEqual(p_rem.returncode, 0)

        # Retrying unverifiable/live dispatch MUST be refused
        p_unv = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--task", "task_r1",
                     "--retry-of", "ctx_live", "--goal", "goal-retry-unv"], env=self.env, cwd=self.home)
        self.assertNotEqual(p_unv.returncode, 0)

        # PreToolUse raw worker-start --retry-of against remote without --on MUST also be refused
        self.denied(self.bash(
            f"orca orchestration worker-start --environment local --task task_r1 --retry-of ctx_remote "
            f"--run run_main --worktree new-child --repo path:{self.proj_a} --base-branch main "
            "--agent codex --model model-ship --effort high"
        ))

    # --------------------------------------------------------------- 4.4 backlog migration & rollback + posttool dedup

    def test_t8_backlog_link_migration_dry_run_apply_idempotent_rollback_and_lock_refusal(self):
        legacy_backlog = (
            "# Backlog\n\n"
            "## Held for captain\n"
            "- [hold-1] until=2027-01-01 choose deployment window. owner: run_h / task_h / ctx_h.\n\n"
            "## Open work\n"
            "- [ctx_legacy] auto-recorded 2026-12-13 10:00: worker started. "
            "owner: run_1 / task_1 / ctx_legacy. review=https://github.com/demo/repo/pull/9@" + "a" * 40
            + " next: supervisor, edit this line (project, mode, outcome).\n"
            "- [goal-keep] project=alpha delivery=local-only base=main owner: run_2 / task_2 / ctx_2.\n\n"
            "## Done\n"
            "- [old-done] shipped feature Z. owner: run_0 / task_0 / ctx_0.\n"
        )
        book = self.home / "data" / "backlog.md"
        book.write_text(legacy_backlog, encoding="utf-8")

        # Operator-only in PreToolUse
        self.denied(self.bash("fml migrate --backlog --apply"), "captain's controls")
        self.denied(self.bash("fml migrate --backlog --rollback"), "captain's controls")

        # Dry-run writes nothing
        before = book.read_bytes()
        p_dry = run([FML, "migrate", "--backlog", "--dry-run"], env=self.env, cwd=self.home, check=True)
        self.assertEqual(book.read_bytes(), before)
        self.assertIn("dry-run", p_dry.stdout.lower())
        self.assertIn("run_1", p_dry.stdout)

        # Live foreign lock refuses apply
        self.lock(self.sleeper.pid)
        p_locked = run([FML, "migrate", "--backlog", "--apply"], env=self.env, cwd=self.home)
        self.assertEqual(p_locked.returncode, 75)
        self.lock(os.getpid())

        # Apply migrates cleanly, preserves all links/review/held/done, strips mirror boilerplate, creates private backup
        p_app = run([FML, "migrate", "--backlog", "--apply"], env=self.env, cwd=self.home, check=True)
        self.assertIn("backup=", p_app.stdout)
        migrated = book.read_text(encoding="utf-8")
        self.assertIn("[hold-1]", migrated)
        self.assertIn("until=2027-01-01", migrated)
        self.assertIn("owner: run_1 / task_1 / ctx_legacy", migrated)
        self.assertIn("review=https://github.com/demo/repo/pull/9@" + "a" * 40, migrated)
        self.assertIn("[goal-keep]", migrated)
        self.assertIn("[old-done]", migrated)
        self.assertNotIn("auto-recorded", migrated)
        self.assertNotIn("next: supervisor, edit this line", migrated)

        # Idempotent second apply
        p_app2 = run([FML, "migrate", "--backlog", "--apply"], env=self.env, cwd=self.home, check=True)
        self.assertIn("already migrated", p_app2.stdout)

        # Rollback restores exact original bytes
        p_rb = run([FML, "migrate", "--backlog", "--rollback"], env=self.env, cwd=self.home, check=True)
        self.assertEqual(book.read_bytes(), before)

    def test_backlog_migration_reapplies_after_posttool_adds_legacy_row_and_rollback_is_chained(self):
        book = self.home / "data" / "backlog.md"
        book.write_text(
            "# Backlog\n\n## Held for captain\n\n## Open work\n"
            "- [ctx_a] auto-recorded 2026-12-13 10:00: worker started. owner: run_1 / task_1 / ctx_a. "
            "next: supervisor, edit this line (project, mode, outcome).\n\n## Done\n",
            encoding="utf-8",
        )
        original = book.read_bytes()
        run([FML, "migrate", "--backlog", "--apply"], env=self.env, cwd=self.home, check=True)

        # PostToolUse fallback later records another direct worker-start in legacy form
        with book.open("a", encoding="utf-8") as fh:
            fh.write("- [ctx_b] auto-recorded 2026-12-14 09:00: worker started. owner: run_2 / task_2 / ctx_b. "
                     "next: supervisor, edit this line (project, mode, outcome).\n")
        before_second = book.read_bytes()

        p_dry = run([FML, "migrate", "--backlog", "--dry-run"], env=self.env, cwd=self.home)
        self.assertEqual(p_dry.returncode, 0, p_dry.stdout + p_dry.stderr)
        self.assertIn("migrated_rows=1", p_dry.stdout)
        p_app = run([FML, "migrate", "--backlog", "--apply"], env=self.env, cwd=self.home)
        self.assertEqual(p_app.returncode, 0, p_app.stderr)
        migrated = book.read_text(encoding="utf-8")
        self.assertNotIn("auto-recorded", migrated)
        self.assertIn("owner: run_1 / task_1 / ctx_a", migrated)
        self.assertIn("owner: run_2 / task_2 / ctx_b", migrated)

        run([FML, "migrate", "--backlog", "--rollback"], env=self.env, cwd=self.home, check=True)
        self.assertEqual(book.read_bytes(), before_second)
        # The earlier migration stays recorded; rolling it back now would discard the new row, so it is refused
        p_rb1 = run([FML, "migrate", "--backlog", "--rollback"], env=self.env, cwd=self.home)
        self.assertEqual(p_rb1.returncode, 3)
        self.assertEqual(book.read_bytes(), before_second)
        run([FML, "migrate", "--backlog", "--rollback", "--force"], env=self.env, cwd=self.home, check=True)
        self.assertEqual(book.read_bytes(), original)

    def test_t8_posttool_fallback_deduplicates_linked_dispatch_and_context_surfaces_pending_intents(self):
        brief = self.build_brief("dedup.md", project="alpha", kind="ship", base="main")
        p = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-dedup", "--json"],
                env=self.env, cwd=self.home, check=True)
        res = json.loads(p.stdout)

        # PostToolUse firing for the same dispatchId MUST NOT create a second row in backlog.md
        payload = {
            "tool_name": "Bash",
            "tool_input": {"command": "orca orchestration worker-start --spec-file b.md --json"},
            "tool_response": json.dumps({"ok": True, "result": {
                "runId": res["run_id"], "taskId": res["task_id"], "dispatchId": res["dispatch_id"],
            }}),
        }
        self.allowed(self.hook("posttool", payload))
        book = (self.home / "data" / "backlog.md").read_text(encoding="utf-8")
        self.assertEqual(book.count(res["dispatch_id"]), 1)

        # Unresolved intent sets pending_intents=1 and recovery_required=yes in Tier0 fml context
        st = self.read_orca_state()
        st["faults"]["next_start_fault"] = "drop_stdout_after_create"
        self.write_orca_state(st)
        run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-pend"],
            env=self.env, cwd=self.home)
        ctx = run([FML, "context"], env=self.env, cwd=self.home, check=True).stdout
        self.assertIn("pending_intents=1", ctx)
        self.assertIn("recovery_required=yes", ctx)

        # Direct tampering with state/intents/ is denied by PreToolUse
        self.denied(self.tool("Write", self.home / "state" / "intents" / "fake.json"), "hard rule 1")
        self.denied(self.bash("echo '{}' > state/intents/fake.json"), "protected supervisor record")

    def test_dispatch_onto_existing_held_goal_keeps_free_text_commitments_and_prior_owner(self):
        review = "review=https://github.com/demo/repo/pull/9@" + "a" * 40
        held = ("- [hold-1] until=2027-01-01 choose deployment window; commit: notify ops before cutover. "
                "owner: run_h / task_h / ctx_h. answer: \"use Sunday 02:00 UTC\" " + review
                + ' cleanup={"worktree": "old-child"}')
        book = self.home / "data" / "backlog.md"
        book.write_text(f"# Backlog\n\n## Held for captain\n{held}\n\n## Open work\n\n## Done\n", encoding="utf-8")
        brief = self.build_brief("held.md", project="alpha", kind="ship", base="main")
        res = json.loads(run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "hold-1",
                              "--json"], env=self.env, cwd=self.home, check=True).stdout)
        rows = [l for l in book.read_text(encoding="utf-8").splitlines() if l.startswith("- [hold-1] ")]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        for kept in ("until=2027-01-01", "choose deployment window; commit: notify ops before cutover.",
                     'answer: "use Sunday 02:00 UTC"', review, 'cleanup={"worktree": "old-child"}',
                     "prev=run_h/task_h/ctx_h", "runs=run_h"):
            self.assertIn(kept, row)
        self.assertTrue(row.startswith("- [hold-1] until=2027-01-01 "))
        self.assertIn(f"owner: {res['run_id']} / {res['task_id']} / {res['dispatch_id']}.", row)
        self.assertEqual(row.count("owner:"), 1)
        rows_status = json.loads(run([FML, "status", "--json"], env=self.env, cwd=self.home, check=True).stdout)
        self.assertNotIn("unreadable", json.dumps(rows_status.get("errors", [])))

    def test_dispatch_applies_landing_gate_like_direct_worker_start(self):
        sha = "b" * 40
        brief = self.build_brief("land.md", project="alpha", kind="ship", base="main",
                                 body=f"Implement feature A.\nLand {self.proj_a} main feat {sha}\n")
        p = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--goal", "goal-land"],
                env=self.env, cwd=self.home)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("hard rule 2", p.stderr)
        self.assertEqual(self.read_orca_state()["tasks"], [])
        self.assertEqual(self.intents(), [])

        (self.home / "state" / "afk.md").write_text("away\n", encoding="utf-8")
        order = self.t / "land-order.md"
        order.write_text(f"Land {self.proj_a} main feat {sha}\n", encoding="utf-8")
        p_afk = run([FML, "dispatch", "--project", "alpha", "--brief", str(order), "--goal", "goal-afk"],
                    env=self.env, cwd=self.home)
        self.assertNotEqual(p_afk.returncode, 0)
        self.assertIn("local-only landing waits for the captain's return", p_afk.stderr)
        self.assertEqual(self.read_orca_state()["tasks"], [])

    def test_retry_placement_uses_verified_host_and_fails_closed_without_one(self):
        brief = self.build_brief("retry-host.md", project="alpha", kind="ship", base="main")
        st = self.read_orca_state()
        st["tasks"].append({"id": "task_r2", "run_id": "run_main", "status": "failed",
                            "spec": brief.read_text(encoding="utf-8")})

        def detail(disp, projection, server=None):
            rec = {"dispatch": {"id": disp, "runId": "run_main", "taskId": "task_r2", "status": "failed",
                                "host": "local", "assigneeHandle": "term_x"},
                   "worker": {"state": "failed"}, "projection": projection,
                   "terminalState": "released", "liveness": "exited"}
            if server:
                rec["server"] = server
            return rec

        st["worker_details"]["ctx_loc"] = detail("ctx_loc", {"host": {"id": "local"}, "liveness": {"verdict": "exited"}})
        st["worker_details"]["ctx_srv"] = detail("ctx_srv", {"liveness": {"verdict": "exited"}}, {"name": "paired-box"})
        st["worker_details"]["ctx_nohost"] = detail("ctx_nohost", {"liveness": {"verdict": "exited"}})
        self.write_orca_state(st)
        tail = (f"--task task_r2 --run run_main --worktree new-child --repo path:{self.proj_a} --base-branch main "
                "--agent codex --model model-ship --effort high")

        self.allowed(self.bash(f"orca orchestration worker-start --environment local --retry-of ctx_loc {tail}"))
        self.denied(self.bash(f"orca orchestration worker-start --on paired-box --retry-of ctx_loc {tail}"),
                    "ran on local")
        self.denied(self.bash(f"orca orchestration worker-start --environment local --retry-of ctx_srv {tail}"),
                    "pass explicit --on paired-box")
        # dispatch.host is not a verified worker-show host field: no silent fallback to this machine
        self.denied(self.bash(f"orca orchestration worker-start --environment local --retry-of ctx_nohost {tail}"),
                    "cannot determine original host")
        p = run([FML, "dispatch", "--project", "alpha", "--brief", str(brief), "--task", "task_r2",
                 "--retry-of", "ctx_nohost", "--goal", "goal-nohost"], env=self.env, cwd=self.home)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("cannot determine original host", p.stderr)

    def test_context_reports_malformed_intent_wal_as_unknown(self):
        idir = self.home / "state" / "intents"
        idir.mkdir(mode=0o700, parents=True, exist_ok=True)
        (idir / "bad.json").write_text(json.dumps({"intent_id": "not-a-uuid", "phase": "prepared"}),
                                       encoding="utf-8")
        ctx = run([FML, "context"], env=self.env, cwd=self.home, check=True).stdout
        self.assertIn("pending_intents=unknown", ctx)
        self.assertIn("recovery_required=unknown", ctx)
        self.assertNotIn("pending_intents=1", ctx)


if __name__ == "__main__":
    unittest.main()
