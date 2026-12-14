"""Acceptance T6: deterministic rule closure across all execution and re-entry paths."""
import json
import os
import subprocess
import unittest
from pathlib import Path

from helpers import FML, run
from test_guard import GuardBase


class RuleClosureT6(GuardBase):
    def setUp(self):
        super().setUp()
        self.proj_a = self.t / "team-a" / "app"
        self.proj_b = self.t / "team-b" / "app"
        self.proj_c = self.t / "team-c" / "remote-app"
        for p in (self.proj_a, self.proj_b, self.proj_c):
            p.mkdir(parents=True)
            run(["git", "-C", p, "init", "-q", "-b", "main"], env=self.env, check=True)
        run(["git", "-C", self.proj_c, "remote", "add", "origin", "https://github.com/example/remote-app.git"],
            env=self.env, check=True)

        # Tier1 single-authority project registry + global rules + per-project rules
        (self.home / "data" / "projects.md").write_text(
            "# Projects\n\n"
            "## Projects\n"
            f"{self.proj_a} | local-only | off | clone A | app-a | rules=file\n"
            f"{self.proj_b} | local-only | off | clone B | app-b | rules=none\n"
            f"{self.proj_c} | no-mistakes-prod-only | off | remote repo | remote-app | rules=file\n\n"
            "## Dispatch\n"
            "ship | codex | model-ship | high\n"
            "scout | claude | model-scout | medium\n",
            encoding="utf-8",
        )
        # Global mandatory rules (multi-byte UTF-8 without trailing newline to verify exact raw bytes)
        self.global_rules = self.home / "data" / "rules.md"
        self.global_rules.write_bytes(
            "Global rule 1: TDD first and prove with exact command output.\n"
            "全局规则 2：不得修改工作树外的文件，不得削弱断言。".encode("utf-8")
        )
        (self.home / "data" / "projects" / "app-a").mkdir(parents=True)
        self.proj_a_rules = self.home / "data" / "projects" / "app-a" / "rules.md"
        self.proj_a_rules.write_bytes(
            "Project app-a rule: run schema verification before commit.\n"
            "项目 app-a 规则：保持 UTF-8 确定性输出。\n".encode("utf-8")
        )
        (self.home / "data" / "projects" / "remote-app").mkdir(parents=True)
        self.proj_c_rules = self.home / "data" / "projects" / "remote-app" / "rules.md"
        self.proj_c_rules.write_text("Project remote-app rule: keep CI green on macOS and Linux.\n", encoding="utf-8")

        # Stub Orca CLI answering with the Orca 1.4.305 `--full --json` envelopes read from the installed bundle:
        # task-list -> result.tasks[] task rows {id, run_id, spec, status, ...};
        # worker-show -> result.dispatch {id, runId, taskId, status} + result.worker {state};
        # terminal show -> result.terminal {handle, worktreePath}.
        self.bin = self.t / "stub-bin"
        self.bin.mkdir()
        self.worker_show_file = self.t / "worker_show.json"
        self.task_list_file = self.t / "task_list.json"
        self.terminal_file = self.t / "terminal.json"
        self.orca_log = self.t / "orca_calls.log"
        orca = self.bin / "orca"
        orca.write_text(
            "#!/bin/sh\n"
            'echo "$*" >> "$ORCA_LOG"\n'
            'case "$1 $2" in\n'
            '  "orchestration task-list") cat "$TASK_LIST_FILE" ;;\n'
            '  "orchestration worker-show") cat "$WORKER_SHOW_FILE" ;;\n'
            '  "terminal show") cat "$TERMINAL_FILE" ;;\n'
            '  "repo list") cat "$REPO_LIST_FILE" ;;\n'
            '  *) echo \'{"ok":false,"error":{"message":"unexpected"}}\'; exit 1 ;;\n'
            "esac\n"
        )
        orca.chmod(0o700)
        self.env.update(
            PATH=f"{self.bin}:{self.env['PATH']}",
            ORCA_CLI_COMMAND=str(orca),
            TASK_LIST_FILE=str(self.task_list_file),
            WORKER_SHOW_FILE=str(self.worker_show_file),
            TERMINAL_FILE=str(self.terminal_file),
            REPO_LIST_FILE=str(self.t / "repo_list.json"),
            ORCA_LOG=str(self.orca_log),
        )
        self.lock(os.getpid())

    def store_task(self, task_id, spec, run_id="run_1"):
        self.task_list_file.write_text(json.dumps({
            "id": "req_1", "ok": True,
            "result": {"runId": run_id, "legacyReadOnly": False, "count": 1, "tasks": [
                {"id": task_id, "run_id": run_id, "parent_id": None, "spec": spec, "status": "ready",
                 "deps": "[]", "result": None, "created_at": "2026-12-14 00:00:00", "completed_at": None},
            ]},
            "_meta": {"runtimeId": "rt_1"},
        }), encoding="utf-8")

    def show_worker(self, dispatch_id, state, task_id="task_1", handle="term_1"):
        self.worker_show_file.write_text(json.dumps({
            "id": "req_2", "ok": True,
            "result": {"dispatch": {"id": dispatch_id, "runId": "run_1", "taskId": task_id, "task_id": task_id,
                                    "assigneeHandle": handle, "status": state},
                       "worker": {"state": state},
                       "projection": {"host": {"id": "local"}, "liveness": {"verdict": "exited"}}},
        }), encoding="utf-8")

    def show_terminal(self, handle, worktree):
        self.terminal_file.write_text(json.dumps({
            "ok": True, "result": {"terminal": {"handle": handle, "worktreePath": str(worktree)}},
        }), encoding="utf-8")

    def build_brief(self, out_path, project="app-a", kind="ship", body="Implement feature X.\n",
                    base="main", worktree="new-child", repo=None, host="local",
                    agent=None, model=None, effort=None, surface=None, ok=True):
        body_file = self.t / "body.md"
        body_file.write_text(body, encoding="utf-8")
        target = ["--no-project"] if project is None else ["--project", str(project)]
        cmd = [str(FML), "brief", "build", *target, "--kind", kind,
               "--body", str(body_file), "--out", str(out_path), "--worktree", worktree, "--host", host]
        if base:
            cmd += ["--base", base]
        if repo:
            cmd += ["--repo", repo]
        if agent:
            cmd += ["--agent", agent]
        if model:
            cmd += ["--model", model]
        if effort:
            cmd += ["--effort", effort]
        if surface:
            cmd += ["--surface", surface]
        p = run(cmd, env=self.env, cwd=self.home)
        self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
        return p

    def test_global_and_project_rules_appear_verbatim_and_free_text_may_change(self):
        brief = self.home / "state" / "briefs" / "t1.md"
        self.build_brief(brief, project="app-a", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high")
        text = brief.read_text(encoding="utf-8")
        self.assertIn(self.global_rules.read_text(encoding="utf-8"), text)
        self.assertIn(self.proj_a_rules.read_text(encoding="utf-8"), text)
        self.assertIn("Never address the captain.", text)
        cmd = (f"orca orchestration worker-start --environment local --spec-file {brief} "
               f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
               "--agent codex --model model-ship --effort high")
        self.allowed(self.bash(cmd))
        # Free-form body text outside the rule block can be updated without breaking closure
        brief.write_text(text.replace("Implement feature X.", "Implement feature X with extra notes."), encoding="utf-8")
        self.allowed(self.bash(cmd))

    def test_explicit_empty_project_rules_vs_missing_rules_file(self):
        # app-b declares rules=none explicitly -> builds and passes with empty-v1
        brief_b = self.home / "state" / "briefs" / "b.md"
        self.build_brief(brief_b, project="app-b", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high")
        text_b = brief_b.read_text(encoding="utf-8")
        self.assertIn("project-rules-mode: empty-v1", text_b)
        self.assertIn("project-rules-bytes: 0", text_b)
        self.allowed(self.bash(
            f"orca orchestration worker-start --environment local --spec-file {brief_b} "
            f"--worktree new-child --repo path:{self.proj_b} --base-branch main "
            "--agent codex --model model-ship --effort high"
        ))
        # Conflict: rules=none declared while rules.md also exists -> fail closed
        (self.home / "data" / "projects" / "app-b").mkdir(parents=True)
        (self.home / "data" / "projects" / "app-b" / "rules.md").write_text("unexpected\n", encoding="utf-8")
        self.build_brief(brief_b, project="app-b", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high", ok=False)
        (self.home / "data" / "projects" / "app-b" / "rules.md").unlink()

        # Missing file: app-a declares rules=file; deleting rules.md MUST fail closed, never treat as empty
        self.proj_a_rules.unlink()
        brief_a = self.home / "state" / "briefs" / "a.md"
        self.build_brief(brief_a, project="app-a", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high", ok=False)

    def test_basename_guessing_and_duplicate_projects_fail_closed(self):
        # Both app-a and app-b have basename "app"; passing "app" MUST fail
        brief = self.home / "state" / "briefs" / "ambig.md"
        p1 = self.build_brief(brief, project="app", kind="ship", base="main",
                              agent="codex", model="model-ship", effort="high", ok=False)
        self.assertIn("unregistered", p1.stderr)
        # Duplicate path under ## Projects in projects.md -> fail closed
        pf = self.home / "data" / "projects.md"
        pf.write_text(
            pf.read_text(encoding="utf-8").replace(
                "## Projects\n",
                f"## Projects\n{self.proj_a} | local-only | off | dup | app-dup | rules=none\n",
            ),
            encoding="utf-8",
        )
        p2 = self.build_brief(brief, project="app-a", kind="ship", base="main",
                              agent="codex", model="model-ship", effort="high", ok=False)
        self.assertIn("duplicate", p2.stderr)

    def test_brief_verify_cli_inline_spec_and_task_list_fallback(self):
        brief = self.home / "state" / "briefs" / "cli.md"
        self.build_brief(brief, project="app-a", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high")
        v_ok = run([FML, "brief", "verify", "--file", str(brief), "--base", "main",
                    "--worktree", "new-child", "--repo", f"path:{self.proj_a}",
                    "--agent", "codex", "--model", "model-ship", "--effort", "high"],
                   env=self.env, cwd=self.home)
        self.assertEqual(v_ok.returncode, 0, v_ok.stderr)
        self.assertIn("ok project=app-a", v_ok.stdout)
        v_bad = run([FML, "brief", "verify", "--file", str(brief), "--base", "develop"],
                    env=self.env, cwd=self.home)
        self.assertNotEqual(v_bad.returncode, 0)
        # Inline --spec with valid rule block passes; without rule block denies
        inline = brief.read_text(encoding="utf-8").replace("'", "")
        brief.write_text(inline, encoding="utf-8")
        self.allowed(self.bash(
            f"orca orchestration worker-start --environment local --spec '{inline}' "
            f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
            "--agent codex --model model-ship --effort high"
        ))
        self.denied(self.bash(
            f"orca orchestration worker-start --environment local --spec 'ship\n{self.proj_a}\nDelivery: local-only\nNever address the captain.' "
            "--worktree new-child --agent codex --model model-ship --effort high"
        ))
        # Stored spec of a Task in a named run is read from `task-list --run R --full`
        self.store_task("task_fb", inline, run_id="run_fb")
        self.allowed(self.bash(
            f"orca orchestration worker-start --environment local --run run_fb --task task_fb "
            f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
            "--agent codex --model model-ship --effort high"
        ))
        self.assertIn("orchestration task-list --run run_fb --full --json", self.orca_log.read_text())

    def test_tampering_stale_hash_symlink_escape_and_parameter_mismatches_denied(self):
        brief = self.home / "state" / "briefs" / "t_neg.md"
        self.build_brief(brief, project="app-a", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high")
        good_text = brief.read_text(encoding="utf-8")
        good_cmd = (f"orca orchestration worker-start --environment local --spec-file {brief} "
                    f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
                    "--agent codex --model model-ship --effort high")
        self.allowed(self.bash(good_cmd))

        # 1) Correct hash in header, missing body
        tampered = good_text.replace(self.proj_a_rules.read_text(encoding="utf-8"), "")
        brief.write_text(tampered, encoding="utf-8")
        self.denied(self.bash(good_cmd))

        # 2) Correct hash in header, 1-byte modified body
        brief.write_text(good_text.replace("schema verification", "schema verificatioX"), encoding="utf-8")
        self.denied(self.bash(good_cmd))

        # 3) Wrong repo / wrong base / wrong worktree / wrong host / wrong profile
        brief.write_text(good_text, encoding="utf-8")
        self.denied(self.bash(good_cmd.replace(f"--repo path:{self.proj_a}", f"--repo path:{self.proj_b}")))
        self.denied(self.bash(good_cmd.replace("--base-branch main", "--base-branch develop")))
        self.denied(self.bash(good_cmd.replace("--worktree new-child", "--worktree current")))
        self.denied(self.bash(good_cmd.replace("--environment local", "--on remote-box")))
        self.denied(self.bash(good_cmd.replace("--model model-ship", "--model other-model")))
        self.denied(self.bash(good_cmd.replace("--effort high", "--effort low")))
        self.denied(self.bash(good_cmd.replace("--agent codex", "--agent claude")))
        # Missing target flags never default to the caller's repo, ref or worktree
        self.denied(self.bash(good_cmd.replace(f"--repo path:{self.proj_a} ", "")))
        self.denied(self.bash(good_cmd.replace("--base-branch main ", "")))
        self.denied(self.bash(good_cmd.replace("--worktree new-child ", "")))

        # 4) Duplicate rule block in brief
        brief.write_text(good_text + "\n" + good_text, encoding="utf-8")
        self.denied(self.bash(good_cmd))

        # 5) Rules file modified on disk after brief was built -> stale hash rejected
        brief.write_text(good_text, encoding="utf-8")
        self.proj_a_rules.write_text("Updated rule v2\n", encoding="utf-8")
        self.denied(self.bash(good_cmd))

        # 6) Rules file replaced with symlink escaping data/ -> rejected
        outside = self.t / "outside.md"
        outside.write_text("Updated rule v2\n", encoding="utf-8")
        self.proj_a_rules.unlink()
        self.proj_a_rules.symlink_to(outside)
        self.denied(self.bash(good_cmd))
        self.build_brief(brief, project="app-a", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high", ok=False)

    def test_delivery_modes_scope_change_and_scout_flow(self):
        # no-mistakes-prod-only: internal-only -> direct-PR; product-facing -> no-mistakes
        brief_int = self.home / "state" / "briefs" / "int.md"
        self.build_brief(brief_int, project="remote-app", kind="ship", base="main",
                         surface="internal-only", agent="codex", model="model-ship", effort="high")
        self.assertIn("Delivery: direct-PR", brief_int.read_text(encoding="utf-8"))
        cmd_int = (f"orca orchestration worker-start --environment local --spec-file {brief_int} "
                   f"--worktree new-child --repo path:{self.proj_c} --base-branch main "
                   "--agent codex --model model-ship --effort high")
        self.allowed(self.bash(cmd_int))

        # Scope changes from internal-only to product-facing without rebuilding -> MUST deny
        brief_int.write_text(
            brief_int.read_text(encoding="utf-8").replace("Surface: internal-only", "Surface: product-facing"),
            encoding="utf-8",
        )
        self.denied(self.bash(cmd_int))

        # Rebuilt as product-facing -> no-mistakes allowed
        brief_prod = self.home / "state" / "briefs" / "prod.md"
        self.build_brief(brief_prod, project="remote-app", kind="ship", base="main",
                         surface="product-facing", agent="codex", model="model-ship", effort="high")
        self.assertIn("Delivery: no-mistakes", brief_prod.read_text(encoding="utf-8"))
        self.allowed(self.bash(
            f"orca orchestration worker-start --environment local --spec-file {brief_prod} "
            f"--worktree new-child --repo path:{self.proj_c} --base-branch main "
            "--agent codex --model model-ship --effort high"
        ))

        # Valid Scout flow with scout profile
        brief_scout = self.home / "state" / "briefs" / "scout.md"
        self.build_brief(brief_scout, project="app-a", kind="scout", worktree="current",
                         base=None, agent="claude", model="model-scout", effort="medium")
        self.allowed(self.bash(
            f"orca orchestration worker-start --environment local --spec-file {brief_scout} "
            "--worktree current --agent claude --model model-scout --effort medium"
        ))

    def test_reentry_paths_dag_task_retry_dispatch_inject_promote_and_followup(self):
        brief = self.home / "state" / "briefs" / "dag.md"
        self.build_brief(brief, project="app-a", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high")
        spec_text = brief.read_text(encoding="utf-8")

        # 1) task-create (DAG with --deps): valid passes, raw brief without rule block denied
        self.allowed(self.bash(
            f"orca orchestration task-create --environment local --spec-file {brief} --deps '[\"task_0\"]'"
        ))
        raw = self.home / "state" / "briefs" / "raw.md"
        raw.write_text(f"ship\n{self.proj_a}\nDelivery: local-only\nNever address the captain.\n", encoding="utf-8")
        self.denied(self.bash(
            f"orca orchestration task-create --environment local --spec-file {raw} --deps '[\"task_0\"]'"
        ))

        # 2) worker-start --task (ready task): reads stored spec from Orca and verifies current rules
        self.store_task("task_1", spec_text)
        start_task = (
            f"orca orchestration worker-start --environment local --task task_1 "
            f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
            "--agent codex --model model-ship --effort high"
        )
        self.allowed(self.bash(start_task))
        # Wrong model on --task start denied
        self.denied(self.bash(start_task.replace("--model model-ship", "--model wrong-model")))

        # 3) dispatch --task --inject: verified via stored spec and the target terminal's repository
        self.show_terminal("term_1", self.proj_a)
        self.allowed(self.bash("orca orchestration dispatch --task task_1 --to term_1 --inject"))
        self.show_terminal("term_1", self.proj_b)
        self.denied(self.bash("orca orchestration dispatch --task task_1 --to term_1 --inject"))
        self.show_terminal("term_1", self.proj_a)

        # 4) --retry-of names its Task (Orca 1.4.305 contract); the stored spec is verified against current rules
        self.denied(self.bash(
            "orca orchestration worker-start --environment local --retry-of ctx_1 "
            f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
            "--agent codex --model model-ship --effort high"
        ))
        self.show_worker("ctx_1", "failed")
        self.allowed(self.bash(
            f"orca orchestration worker-start --environment local --task task_1 --retry-of ctx_1 "
            f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
            "--agent codex --model model-ship --effort high"
        ))

        # 5) Scout promotion via send --subject promote: requires valid ship brief with current rules
        self.allowed(self.bash(
            f"orca orchestration send --to dispatch:ctx_1 --subject promote --body-file {brief}"
        ))
        self.denied(self.bash(
            f"orca orchestration send --to dispatch:ctx_1 --subject promote --body-file {raw}"
        ))

        # 6) send to FINISHED dispatch (may spawn follow-up): requires current rule block; plain text denied
        self.denied(self.bash("orca orchestration send --to dispatch:ctx_1 --body 'Also fix typo in README'"))
        self.allowed(self.bash(f"orca orchestration send --to dispatch:ctx_1 --body-file {brief}"))

        # 7) send to LIVE active dispatch: ordinary steer allowed without disrupting running task
        self.show_worker("ctx_live", "running")
        self.allowed(self.bash("orca orchestration send --to dispatch:ctx_live --body 'Focus on parser edge case.'"))
        # Scope change sent to live dispatch requires full rule verification
        self.denied(self.bash("orca orchestration send --to dispatch:ctx_live --body 'Surface: product-facing\nExpand scope.'"))

        # 8) Now rules change on disk -> stored task / retry / dispatch --inject / finished follow-up MUST ALL DENY
        self.proj_a_rules.write_text("Project app-a rule v2: stricter policy.\n", encoding="utf-8")
        self.denied(self.bash(start_task))
        self.denied(self.bash("orca orchestration dispatch --task task_1 --to term_1 --inject"))
        self.show_worker("ctx_1", "failed")
        self.denied(self.bash(
            f"orca orchestration worker-start --environment local --task task_1 --retry-of ctx_1 "
            f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
            "--agent codex --model model-ship --effort high"
        ))
        self.denied(self.bash(f"orca orchestration send --to dispatch:ctx_1 --body-file {brief}"))

        # 9) Orca query error when fetching stored spec or dispatch state -> fail closed
        self.task_list_file.write_text('{"ok":false,"error":{"message":"unavailable"}}', encoding="utf-8")
        self.denied(self.bash(start_task))
        self.worker_show_file.write_text('{"ok":false,"error":{"message":"unavailable"}}', encoding="utf-8")
        self.denied(self.bash("orca orchestration send --to dispatch:ctx_unknown --body 'hi'"))

    def test_dispatch_pins_added_after_build_are_enforced(self):
        pf = self.home / "data" / "projects.md"
        with_routes = pf.read_text(encoding="utf-8")
        pf.write_text(with_routes.split("## Dispatch")[0], encoding="utf-8")
        brief = self.home / "state" / "briefs" / "unpinned.md"
        self.build_brief(brief, project="app-a", kind="ship", base="main")
        self.assertIn("profile: -|-|-", brief.read_text(encoding="utf-8"))
        pf.write_text(with_routes.replace("model-ship", "model-x"), encoding="utf-8")
        cmd = (f"orca orchestration worker-start --environment local --spec-file {brief} "
               f"--worktree new-child --repo path:{self.proj_a} --base-branch main ")
        self.denied(self.bash(cmd + "--agent claude"))
        self.denied(self.bash(cmd + "--agent codex --effort high"))
        self.allowed(self.bash(cmd + "--agent codex --model model-x --effort high"))

    def test_remote_host_requires_on(self):
        brief = self.home / "state" / "briefs" / "remote.md"
        self.build_brief(brief, project="app-a", kind="ship", base="main", host="remote-box",
                         agent="codex", model="model-ship", effort="high")
        cmd = (f"orca orchestration worker-start --spec-file {brief} --worktree new-child "
               f"--repo path:{self.proj_a} --base-branch main --agent codex --model model-ship --effort high")
        self.denied(self.bash(cmd))
        self.allowed(self.bash(cmd + " --on remote-box"))

    def test_brief_out_is_confined_to_state_briefs_and_needs_the_lock(self):
        target = self.proj_a / "main.py"
        self.build_brief(target, project="app-a", kind="scout", base=None, worktree="current",
                         agent="claude", model="model-scout", effort="medium", ok=False)
        self.assertFalse(target.exists())
        home_contract = self.home / "AGENTS.md"
        before = home_contract.read_bytes() if home_contract.exists() else None
        self.build_brief(home_contract, project="app-a", kind="scout", base=None, worktree="current",
                         agent="claude", model="model-scout", effort="medium", ok=False)
        self.assertEqual(home_contract.read_bytes() if home_contract.exists() else None, before)
        (self.home / "state" / "session.lock").unlink()
        inside = self.home / "state" / "briefs" / "nolock.md"
        self.build_brief(inside, project="app-a", kind="scout", base=None, worktree="current",
                         agent="claude", model="model-scout", effort="medium", ok=False)
        self.assertFalse(inside.exists())
        printed = run([FML, "brief", "build", "--project", "app-a", "--kind", "scout"], env=self.env, cwd=self.home)
        self.assertEqual(printed.returncode, 0, printed.stderr)
        self.assertIn("<!-- FML-RULES-BEGIN v1", printed.stdout)

    def test_project_less_scout_gets_global_rules_only_and_cannot_target_registered_projects(self):
        brief = self.home / "state" / "briefs" / "research.md"
        self.build_brief(brief, project=None, kind="scout", base=None, worktree="current",
                         body="Survey public parser libraries.\n",
                         agent="claude", model="model-scout", effort="medium")
        text = brief.read_text(encoding="utf-8")
        self.assertIn(self.global_rules.read_text(encoding="utf-8"), text)
        self.assertIn("project-id: -", text)
        cmd = (f"orca orchestration worker-start --environment local --spec-file {brief} "
               "--worktree current --agent claude --model model-scout --effort medium")
        self.allowed(self.bash(cmd))
        self.denied(self.bash(cmd.replace("--worktree current", f"--worktree path:{self.proj_a}")))
        brief.write_text(text.replace("Survey public parser libraries.", f"Inspect {self.proj_a}"), encoding="utf-8")
        self.denied(self.bash(cmd))
        self.build_brief(self.home / "state" / "briefs" / "x.md", project=None, kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high", ok=False)
        self.build_brief(self.home / "state" / "briefs" / "y.md", project=None, kind="scout", base=None,
                         worktree="current", repo=f"path:{self.proj_a}",
                         agent="claude", model="model-scout", effort="medium", ok=False)

    def list_repos(self, *repos):
        (self.t / "repo_list.json").write_text(json.dumps({
            "id": "req_3", "ok": True,
            "result": {"repos": [
                {"id": rid, "path": str(path), "displayName": name, "badgeColor": "#888888", "addedAt": 1,
                 "kind": "git", "upstream": None, "externalWorktreeVisibility": "hidden"}
                for rid, path, name in repos], "repoIconIds": {}},
            "_meta": {"runtimeId": "rt_1"},
        }), encoding="utf-8")

    def test_project_brief_binds_repo_and_worktree_targets_to_its_own_repository(self):
        self.list_repos(("repo-a", self.proj_a, "App-A"), ("repo-b", self.proj_b, "App-B"))
        git = ["git", "-C", str(self.proj_a), "-c", "user.name=t", "-c", "user.email=t@example.com"]
        run(git + ["commit", "-q", "--allow-empty", "-m", "init"], env=self.env, check=True)
        linked = self.t / "orca-worktrees" / "app-a-feature"
        run(git + ["worktree", "add", "-q", "-b", "feature", str(linked)], env=self.env, check=True)
        unrelated = self.t / "unregistered"
        unrelated.mkdir()
        run(["git", "-C", str(unrelated), "init", "-q"], env=self.env, check=True)
        out = self.home / "state" / "briefs" / "bound.md"
        profile = dict(agent="codex", model="model-ship", effort="high")

        self.build_brief(out, repo="id:repo-b", ok=False, **profile)
        self.build_brief(out, repo="name:app-b", ok=False, **profile)
        self.build_brief(out, repo="id:repo-missing", ok=False, **profile)
        self.build_brief(out, repo=f"path:{unrelated}", ok=False, **profile)
        self.build_brief(out, worktree=f"path:{unrelated}", ok=False, **profile)
        self.build_brief(out, worktree=f"path:{linked}", **profile)
        self.build_brief(out, repo="name:app-a", **profile)
        self.build_brief(out, repo="id:repo-a", **profile)

        cmd = (f"orca orchestration worker-start --environment local --spec-file {out} "
               "--worktree new-child --repo id:repo-a --base-branch main "
               "--agent codex --model model-ship --effort high")
        self.allowed(self.bash(cmd))
        self.denied(self.bash(cmd.replace("--repo id:repo-a", "--repo id:repo-b")))
        self.denied(self.bash(cmd.replace("--repo id:repo-a", f"--repo path:{self.proj_b}")))
        self.allowed(self.bash(cmd.replace("--repo id:repo-a", f"--repo path:{self.proj_a}")))

        good = out.read_text(encoding="utf-8")
        out.write_text(good.replace("repo: id:repo-a", "repo: id:repo-b"), encoding="utf-8")
        self.denied(self.bash(f"orca orchestration task-create --environment local --spec-file {out}"))
        self.list_repos(("repo-a", self.proj_b, "App-A"))
        out.write_text(good, encoding="utf-8")
        self.denied(self.bash(f"orca orchestration task-create --environment local --spec-file {out}"))

    def test_project_scoped_scout_dispatch_must_land_in_its_own_project(self):
        brief = self.home / "state" / "briefs" / "scout-a.md"
        self.build_brief(brief, project="app-a", kind="scout", worktree="current",
                         base=None, agent="claude", model="model-scout", effort="medium")
        self.allowed(self.bash(f"orca orchestration task-create --environment local --spec-file {brief}"))
        self.store_task("task_1", brief.read_text(encoding="utf-8"))
        dispatch = "orca orchestration dispatch --task task_1 --to term_1 --inject"
        self.show_terminal("term_1", self.proj_b)
        self.denied(self.bash(dispatch), "not a worktree of the rule block's project")
        self.show_terminal("term_1", self.proj_a)
        self.allowed(self.bash(dispatch))

    def test_project_brief_rejects_unresolvable_worktree_selectors(self):
        out = self.home / "state" / "briefs" / "sel.md"
        for selector in ("branch:feat", "name:app-b-child", "identity:x", "active", "any"):
            self.build_brief(out, project="app-a", kind="ship", base="main", worktree=selector,
                             agent="codex", model="model-ship", effort="high", ok=False)
        self.build_brief(out, project="app-a", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high")
        forged = out.read_text(encoding="utf-8").replace("worktree: new-child", "worktree: branch:feat")
        out.write_text(forged, encoding="utf-8")
        self.denied(self.bash(
            f"orca orchestration worker-start --environment local --spec-file {out} "
            "--worktree branch:feat --agent codex --model model-ship --effort high"
        ))

    def test_worker_start_terminal_must_be_in_the_rule_block_project(self):
        brief = self.home / "state" / "briefs" / "scout-t.md"
        self.build_brief(brief, project="app-a", kind="scout", worktree="current",
                         base=None, agent="claude", model="model-scout", effort="medium")
        start = (f"orca orchestration worker-start --environment local --spec-file {brief} "
                 "--terminal term_1 --agent claude --model model-scout --effort medium")
        self.show_terminal("term_1", self.proj_b)
        self.denied(self.bash(start), "not a worktree of the rule block's project")
        self.terminal_file.write_text(json.dumps({"ok": True, "result": {"terminal": {"handle": "term_1"}}}),
                                      encoding="utf-8")
        self.denied(self.bash(start))
        self.show_terminal("term_1", self.proj_a)
        self.allowed(self.bash(start))

        unrelated = self.t / "unregistered-t"
        unrelated.mkdir()
        run(["git", "-C", str(unrelated), "init", "-q"], env=self.env, check=True)
        pl = self.home / "state" / "briefs" / "pl-t.md"
        self.build_brief(pl, project=None, kind="scout", worktree="current",
                         base=None, agent="claude", model="model-scout", effort="medium")
        start_pl = start.replace(str(brief), str(pl))
        self.denied(self.bash(start_pl), "project-less scout dispatch refused")
        self.show_terminal("term_1", unrelated)
        self.allowed(self.bash(start_pl))

    def test_promotion_and_followup_must_stay_in_the_dispatch_project(self):
        brief = self.home / "state" / "briefs" / "ship-a.md"
        self.build_brief(brief, project="app-a", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high")
        promote = f"orca orchestration send --to dispatch:ctx_1 --subject promote --body-file {brief}"
        followup = f"orca orchestration send --to dispatch:ctx_1 --body-file {brief}"
        self.show_worker("ctx_1", "succeeded")
        self.show_terminal("term_1", self.proj_b)
        self.denied(self.bash(promote), "not a worktree of the rule block's project")
        self.denied(self.bash(followup), "not a worktree of the rule block's project")
        self.show_terminal("term_1", self.proj_a)
        self.allowed(self.bash(promote))
        self.allowed(self.bash(followup))
        self.show_worker("ctx_1", "succeeded", handle=None)
        self.denied(self.bash(promote), "exactly one resolvable local terminal")
        self.denied(self.bash(followup), "exactly one resolvable local terminal")
        self.show_worker("ctx_1", "succeeded")
        self.terminal_file.write_text(json.dumps({"ok": False, "error": {"message": "terminal_not_found"}}),
                                      encoding="utf-8")
        self.denied(self.bash(promote))
        self.denied(self.bash(followup))
        self.denied(self.bash(f"orca orchestration send --to term_1 --subject promote --body-file {brief}"),
                    "cannot verify target dispatch")

    def test_project_less_scout_cannot_reach_a_registered_repo_by_selector_or_orca_worktree(self):
        git = ["git", "-C", str(self.proj_a), "-c", "user.name=t", "-c", "user.email=t@example.com"]
        run(git + ["commit", "-q", "--allow-empty", "-m", "init"], env=self.env, check=True)
        linked = self.t / "orca-worktrees" / "app-a-child"
        run(git + ["worktree", "add", "-q", "-b", "child", str(linked)], env=self.env, check=True)
        unrelated = self.t / "unregistered"
        unrelated.mkdir()
        run(["git", "-C", str(unrelated), "init", "-q"], env=self.env, check=True)
        out = self.home / "state" / "briefs" / "pl.md"
        common = dict(project=None, kind="scout", base=None, agent="claude", model="model-scout", effort="medium")
        self.build_brief(out, worktree=f"path:{linked}", ok=False, **common)
        self.build_brief(out, worktree="current", repo="id:app-a-repo", ok=False, **common)
        self.build_brief(out, worktree="name:app-a-child", ok=False, **common)
        self.build_brief(out, worktree="any", ok=False, **common)
        self.build_brief(out, worktree=f"path:{unrelated}", **common)
        self.allowed(self.bash(
            f"orca orchestration worker-start --environment local --spec-file {out} "
            f"--worktree path:{unrelated} --agent claude --model model-scout --effort medium"
        ))
        self.store_task("task_1", out.read_text(encoding="utf-8"))
        dispatch = "orca orchestration dispatch --task task_1 --to term_1 --inject"
        self.show_terminal("term_1", unrelated)
        self.allowed(self.bash(dispatch))
        self.show_terminal("term_1", linked)
        self.denied(self.bash(dispatch), "project-less scout dispatch refused")
        self.show_terminal("term_1", self.proj_a)
        self.denied(self.bash(dispatch))
        self.terminal_file.write_text(json.dumps({"ok": True, "result": {"terminal": {"handle": "term_1"}}}),
                                      encoding="utf-8")
        self.denied(self.bash(dispatch), "cannot resolve")
        forged = out.read_text(encoding="utf-8").replace(f"worktree: path:{unrelated}", "worktree: name:app-a-child")
        out.write_text(forged, encoding="utf-8")
        self.denied(self.bash(
            f"orca orchestration task-create --environment local --spec-file {out}"
        ))

    def test_unmigrated_home_requires_coding_principles_in_raw_specs(self):
        import shutil
        for name in ("projects.md", "rules.md"):
            (self.home / "data" / name).unlink()
        shutil.rmtree(self.home / "data" / "projects")
        principles = "```\n- Write the failing test first.\n- 不得削弱断言。\n```"
        (self.home / "data" / "captain.md").write_text(
            "# Captain preferences\n\n## Coding principles\n" + principles + "\n\n"
            f"## Projects\n{self.proj_a} | local-only | off | clone A\n",
            encoding="utf-8",
        )
        raw = self.home / "state" / "briefs" / "raw-scout.md"
        raw.parent.mkdir(parents=True, exist_ok=True)
        cmd = (f"orca orchestration worker-start --environment local --spec-file {raw} "
               "--worktree current --agent claude")
        raw.write_text("scout\nSurvey the parser.\n", encoding="utf-8")
        self.denied(self.bash(cmd), "Coding principles")
        self.denied(self.bash(f"orca orchestration task-create --environment local --spec-file {raw}"))
        raw.write_text("scout\nSurvey the parser.\n\n## Coding principles\n" + principles + "\n", encoding="utf-8")
        self.allowed(self.bash(cmd))

    def test_unmigrated_home_rejects_stray_rules_file_and_embeds_captain_rules(self):
        (self.home / "data" / "projects.md").unlink()
        (self.home / "data" / "captain.md").write_text(
            "# Captain preferences\n\n## Projects\n"
            f"{self.proj_a} | local-only | off | clone A | app-a\n\n"
            "## Brief include\nLegacy rule: never weaken assertions.\n",
            encoding="utf-8",
        )
        brief = self.home / "state" / "briefs" / "legacy.md"
        p = self.build_brief(brief, project="app-a", kind="ship", base="main", ok=False)
        self.assertIn("migrated home", p.stderr)
        self.global_rules.unlink()
        self.build_brief(brief, project="app-a", kind="ship", base="main")
        self.assertIn("Legacy rule: never weaken assertions.", brief.read_text(encoding="utf-8"))

    def test_unmigrated_home_embeds_inline_project_rules_section(self):
        # Oracle: `fml migrate` routes a `## Project rules: <path>` section to the project's mandatory
        # rules.md, so a legacy (or rolled-back) home must carry the same rule to the worker, never empty-v1.
        import shutil
        for name in ("projects.md", "rules.md"):
            (self.home / "data" / name).unlink()
        shutil.rmtree(self.home / "data" / "projects")
        cap = self.home / "data" / "captain.md"
        cap.write_text(
            "# Captain preferences\n\n## Projects\n"
            f"{self.proj_a} | local-only | off | clone A | app-a\n\n"
            f"## Project rules: {self.proj_a}\nInline rule: run the schema check before commit.\n",
            encoding="utf-8",
        )
        brief = self.home / "state" / "briefs" / "legacy-inline.md"
        self.build_brief(brief, project="app-a", kind="ship", base="main")
        text = brief.read_text(encoding="utf-8")
        self.assertNotIn("project-rules-mode: empty-v1", text)
        project_block = text.split("<!-- FML-PROJECT-RULES-BEGIN -->\n")[1].split("\n<!-- FML-PROJECT-RULES-END")[0]
        self.assertIn("Inline rule: run the schema check before commit.", project_block)
        cmd = (f"orca orchestration worker-start --environment local --spec-file {brief} "
               f"--worktree new-child --repo path:{self.proj_a} --base-branch main")
        self.allowed(self.bash(cmd))
        cap.write_text(cap.read_text(encoding="utf-8").replace("schema check", "lint"), encoding="utf-8")
        self.denied(self.bash(cmd))
        # An inline section contradicting an explicit rules=none declaration fails closed.
        cap.write_text(cap.read_text(encoding="utf-8").replace("clone A | app-a", "clone A | app-a | rules=none"),
                       encoding="utf-8")
        self.build_brief(brief, project="app-a", kind="ship", base="main", ok=False)

    def test_unmigrated_inline_project_rules_survive_a_project_data_dir(self):
        # Oracle: until projects.md exists captain.md is the project authority, and `fml migrate` reports an
        # inline section next to data/projects/<slug>/rules.md as a conflict. A /stow memory.md alone must not
        # hide the inline rule, and an extra rules.md must fail closed instead of silently replacing it.
        import shutil
        for name in ("projects.md", "rules.md"):
            (self.home / "data" / name).unlink()
        shutil.rmtree(self.home / "data" / "projects")
        (self.home / "data" / "projects" / "app-a").mkdir(parents=True)
        (self.home / "data" / "projects" / "app-a" / "memory.md").write_text("- knowledge\n", encoding="utf-8")
        (self.home / "data" / "captain.md").write_text(
            "# Captain preferences\n\n## Projects\n"
            f"{self.proj_a} | local-only | off | clone A | app-a\n\n"
            f"## Project rules: {self.proj_a}\nInline rule: run the schema check before commit.\n",
            encoding="utf-8",
        )
        brief = self.home / "state" / "briefs" / "legacy-inline-dir.md"
        self.build_brief(brief, project="app-a", kind="ship", base="main")
        project_block = brief.read_text(encoding="utf-8").split(
            "<!-- FML-PROJECT-RULES-BEGIN -->\n")[1].split("\n<!-- FML-PROJECT-RULES-END")[0]
        self.assertIn("Inline rule: run the schema check before commit.", project_block)
        (self.home / "data" / "projects" / "app-a" / "rules.md").write_text("- other rule\n", encoding="utf-8")
        self.build_brief(brief, project="app-a", kind="ship", base="main", ok=False)

    def test_duplicate_registry_row_blocks_dispatch_but_not_read_only_commands(self):
        pf = self.home / "data" / "projects.md"
        pf.write_text(pf.read_text(encoding="utf-8").replace(
            "## Projects\n", f"## Projects\n{self.proj_a}/ | local-only | off | dup\n"), encoding="utf-8")
        self.allowed(self.bash(f"git -C {self.proj_a} status"))
        self.denied(self.bash(f"touch {self.proj_a}/x"))
        self.denied(self.bash(f"touch {self.proj_b}/x"))
        self.build_brief(self.home / "state" / "briefs" / "d.md", project="app-a", kind="ship", base="main",
                         agent="codex", model="model-ship", effort="high", ok=False)


if __name__ == "__main__":
    unittest.main()
