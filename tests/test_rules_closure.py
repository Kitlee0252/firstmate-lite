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

        # Stub Orca CLI for dispatch-show / task-list / worker-show / brief queries
        self.bin = self.t / "stub-bin"
        self.bin.mkdir()
        self.stored_task_file = self.t / "stored_task.json"
        self.worker_show_file = self.t / "worker_show.json"
        self.brief_show_file = self.t / "brief_show.json"
        self.task_list_file = self.t / "task_list.json"
        orca = self.bin / "orca"
        orca.write_text(
            "#!/bin/sh\n"
            'case "$1 $2" in\n'
            '  "orchestration dispatch-show") cat "$STORED_TASK_FILE" ;;\n'
            '  "orchestration task-list") cat "$TASK_LIST_FILE" ;;\n'
            '  "orchestration worker-show") cat "$WORKER_SHOW_FILE" ;;\n'
            '  "orchestration brief") cat "$BRIEF_SHOW_FILE" ;;\n'
            '  *) echo \'{"ok":false,"error":{"message":"unexpected"}}\'; exit 1 ;;\n'
            "esac\n"
        )
        orca.chmod(0o700)
        self.env.update(
            PATH=f"{self.bin}:{self.env['PATH']}",
            ORCA_CLI_COMMAND=str(orca),
            STORED_TASK_FILE=str(self.stored_task_file),
            TASK_LIST_FILE=str(self.task_list_file),
            WORKER_SHOW_FILE=str(self.worker_show_file),
            BRIEF_SHOW_FILE=str(self.brief_show_file),
        )
        self.lock(os.getpid())

    def build_brief(self, out_path, project="app-a", kind="ship", body="Implement feature X.\n",
                    base="main", worktree="new-child", repo=None, host="local",
                    agent=None, model=None, effort=None, surface=None, ok=True):
        body_file = self.t / "body.md"
        body_file.write_text(body, encoding="utf-8")
        cmd = [str(FML), "brief", "build", "--project", str(project), "--kind", kind,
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
        # task-list --full fallback when dispatch-show omits spec
        self.stored_task_file.write_text('{"ok":false,"error":{"message":"unsupported"}}', encoding="utf-8")
        self.task_list_file.write_text(json.dumps({
            "ok": True,
            "result": {"tasks": [{"taskId": "task_fb", "spec": inline}]},
        }), encoding="utf-8")
        self.allowed(self.bash(
            f"orca orchestration worker-start --environment local --run run_fb --task task_fb "
            f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
            "--agent codex --model model-ship --effort high"
        ))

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
        self.stored_task_file.write_text(json.dumps({
            "ok": True,
            "result": {"task": {"taskId": "task_1", "spec": spec_text}},
        }), encoding="utf-8")
        start_task = (
            f"orca orchestration worker-start --environment local --task task_1 "
            f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
            "--agent codex --model model-ship --effort high"
        )
        self.allowed(self.bash(start_task))
        # Wrong model on --task start denied
        self.denied(self.bash(start_task.replace("--model model-ship", "--model wrong-model")))

        # 3) dispatch --task --inject: verified via stored spec
        self.allowed(self.bash("orca orchestration dispatch --task task_1 --to term_1 --inject"))

        # 4) --retry-of: reads worker-show -> dispatch-show and verifies current rules
        self.worker_show_file.write_text(json.dumps({
            "ok": True,
            "result": {"dispatchId": "ctx_1", "taskId": "task_1", "state": "failed", "liveness": "exited"},
        }), encoding="utf-8")
        self.allowed(self.bash(
            f"orca orchestration worker-start --environment local --retry-of ctx_1 "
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
        self.worker_show_file.write_text(json.dumps({
            "ok": True,
            "result": {"dispatchId": "ctx_live", "taskId": "task_1", "state": "running", "liveness": "live"},
        }), encoding="utf-8")
        self.allowed(self.bash("orca orchestration send --to dispatch:ctx_live --body 'Focus on parser edge case.'"))
        # Scope change sent to live dispatch requires full rule verification
        self.denied(self.bash("orca orchestration send --to dispatch:ctx_live --body 'Surface: product-facing\nExpand scope.'"))

        # 8) Now rules change on disk -> stored task / retry / dispatch --inject / finished follow-up MUST ALL DENY
        self.proj_a_rules.write_text("Project app-a rule v2: stricter policy.\n", encoding="utf-8")
        self.denied(self.bash(start_task))
        self.denied(self.bash("orca orchestration dispatch --task task_1 --to term_1 --inject"))
        self.worker_show_file.write_text(json.dumps({
            "ok": True,
            "result": {"dispatchId": "ctx_1", "taskId": "task_1", "state": "failed", "liveness": "exited"},
        }), encoding="utf-8")
        self.denied(self.bash(
            f"orca orchestration worker-start --environment local --retry-of ctx_1 "
            f"--worktree new-child --repo path:{self.proj_a} --base-branch main "
            "--agent codex --model model-ship --effort high"
        ))
        self.denied(self.bash(f"orca orchestration send --to dispatch:ctx_1 --body-file {brief}"))

        # 9) Orca query error when fetching stored spec or dispatch state -> fail closed
        self.stored_task_file.write_text('{"ok":false,"error":{"message":"unavailable"}}', encoding="utf-8")
        self.denied(self.bash(start_task))
        self.worker_show_file.write_text('{"ok":false,"error":{"message":"unavailable"}}', encoding="utf-8")
        self.denied(self.bash("orca orchestration send --to dispatch:ctx_unknown --body 'hi'"))


if __name__ == "__main__":
    unittest.main()
