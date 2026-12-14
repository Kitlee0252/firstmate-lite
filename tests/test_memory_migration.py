"""Acceptance T7: three-tier memory, 10KB own-payload budget, UTF-8 safety, lossless migration & rollback."""
import hashlib
import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import FML, ROOT, clean_env, run, tree
from test_guard import GuardBase

sys.path.insert(0, str(ROOT / "tests"))
import bench_context  # noqa: E402


class MemoryTieringAndMigrationT7(GuardBase):
    def setUp(self):
        super().setUp()
        self.env.pop("ORCA_TERMINAL_HANDLE", None)
        (self.home / "AGENTS.md").write_bytes((ROOT / "home" / "AGENTS.md").read_bytes())

    def own_total(self, ctx_bytes):
        static = bench_context.own_static_bytes(ROOT)
        return static["core_dedup_bytes"] + static["skill_index_bytes"] + len(ctx_bytes)

    def run_context_bytes(self, env=None):
        p = subprocess.run([str(FML), "context"], env=env or self.env, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", errors="replace"))
        # Must always be valid UTF-8 (never sliced mid-character)
        text = p.stdout.decode("utf-8")
        return p.stdout, text

    def test_tier0_order_budget_and_utf8_safety_across_extreme_fixtures(self):
        # 1) Empty home: valid UTF-8, <= 10KB, no extra Orca calls
        (self.home / "data" / "captain.md").unlink()
        (self.home / "data" / "backlog.md").unlink()
        raw_empty, txt_empty = self.run_context_bytes()
        self.assertLessEqual(self.own_total(raw_empty), 10000)
        self.assertIn("recovery_required=no", txt_empty)

        # 2) Extreme long multi-byte Chinese memory + 30 projects + 2500 backlog lines + 5KB learnings + afk + quiet
        projs = []
        for i in range(30):
            p = self.t / f"org-{i // 5}" / f"project-中文-{i:02d}"
            p.mkdir(parents=True, exist_ok=True)
            projs.append(p)
        prefs = ["# Captain preferences\n"] + [
            f"- 中文偏好第{i:02d}条：用于验证多字节字符安全截断与预算硬上限。\n" for i in range(120)
        ]
        proj_rows = [f"{p} | local-only | off | note {i}" for i, p in enumerate(projs)]
        (self.home / "data" / "captain.md").write_text(
            "".join(prefs)
            + "\n## Projects\n" + "\n".join(proj_rows)
            + "\n\n## Brief include\n" + "Mandatory global rule line.\n" * 60,
            encoding="utf-8",
        )
        (self.home / "data" / "backlog.md").write_text(
            "# Backlog\n\n## Held for captain\n"
            "- [due-1] until=2000-01-01 overdue decision\n"
            "- [later-1] until=2099-01-01 future deferral\n"
            "- [hold-2] open decision owner: run_a / task_1 / ctx_1.\n\n"
            "## Open work\n" + "".join(f"- [w{i}] huge open work body {i}\n" for i in range(2500))
            + "\n## Done\n- [d0] finished item\n",
            encoding="utf-8",
        )
        (self.home / "data" / "learnings.md").write_text(
            "# Learnings\n\n" + "- 运维经验条目：不应该出现在 Tier0 启动注入中。\n" * 150,
            encoding="utf-8",
        )
        (self.home / "state" / "quiet").write_text("2026-12-13 quiet\n", encoding="utf-8")
        (self.home / "state" / "afk.md").write_text("Away words: only green PRs in scope.\n", encoding="utf-8")
        run([FML, "inbox", "note", "PRIVATE_NOTE_BODY"], env=self.env, check=True)

        raw_long, txt_long = self.run_context_bytes()
        self.assertLessEqual(self.own_total(raw_long), 10000, f"own total={self.own_total(raw_long)} B")
        # Dynamic meta (SESSION:, supervision=, recovery_required, MODE) MUST appear AFTER stable prefs & project index
        self.assertLess(txt_long.index("--- Tier0 core prefs"), txt_long.index("--- Tier0 project index"))
        self.assertLess(txt_long.index("--- Tier0 project index"), txt_long.index("--- SESSION:"))
        # Tier1 learnings and full backlog body NOT injected into Tier0
        self.assertNotIn("不应该出现在 Tier0", txt_long)
        self.assertNotIn("huge open work body", txt_long)
        self.assertNotIn("PRIVATE_NOTE_BODY", txt_long)
        self.assertNotIn("finished item", txt_long)
        # Due/held/open counts, overflow project notice, quiet/afk read-full directive ARE present
        self.assertIn("more projects", txt_long)
        self.assertIn("recovery_required=yes", txt_long)
        self.assertIn("due-1", txt_long)
        self.assertNotIn("later-1", txt_long)
        self.assertIn("MODE quiet", txt_long)
        self.assertIn("MODE afk", txt_long)
        self.assertIn("state/afk.md", txt_long)

    def test_unreadable_backlog_never_reports_no_work(self):
        book = self.home / "data" / "backlog.md"
        book.write_bytes(b"\xff\xfeinvalid-utf8")
        _, txt = self.run_context_bytes()
        self.assertIn("recovery_required=unknown", txt)
        self.assertNotIn("recovery_required=no", txt)

    def test_lossless_migration_dry_run_apply_idempotent_conflict_interrupt_and_rollback(self):
        p1 = self.t / "repo-alpha"
        p2 = self.t / "repo-beta"
        p1.mkdir()
        p2.mkdir()
        long_global_rule = "Global mandatory rule: " + ("KEEP-ME-INTACT " * 200) + "\n"
        long_proj_rule = "Project alpha mandatory rule: " + ("ALPHA-RULE-完整 " * 150) + "\n"
        captain_content = (
            "# Captain preferences\n\n"
            "- Language: Simplified Chinese\n"
            "- Style: concise\n\n"
            "## Projects\n"
            f"{p1} | local-only | off | alpha project\n"
            f"{p2} | direct-PR | on | beta project\n\n"
            "## Read access\n"
            f"- {self.t}\n\n"
            "## Dispatch\n"
            "ship | codex | model-ship | high\n\n"
            "## Brief include\n"
            + long_global_rule + "\n"
            f"## Project rules: {p1}\n"
            + long_proj_rule
        )
        (self.home / "data" / "captain.md").write_text(captain_content, encoding="utf-8")
        (self.home / "data" / "backlog.md").write_text(
            "# Backlog\n\n## Held for captain\n- [h1] until=2026-12-01 keep hold\n\n"
            "## Open work\n- [o1] keep open owner: run_1 / task_1 / ctx_1. report: data/reports/task_1/report.md\n",
            encoding="utf-8",
        )
        (self.home / "data" / "learnings.md").write_text("# Learnings\n\n- operational fact\n", encoding="utf-8")
        (self.home / "data" / "reports" / "task_1").mkdir(parents=True)
        (self.home / "data" / "reports" / "task_1" / "report.md").write_text("# Report\n", encoding="utf-8")
        (self.home / "state" / "afk.md").write_text("away: green PR only\n", encoding="utf-8")
        note_id = run([FML, "inbox", "note", "remember this"], env=self.env, check=True).stdout.strip()

        pre_data_snap = {
            rel: hashlib.sha256((self.home / rel).read_bytes()).hexdigest()
            for rel in ("data/captain.md", "data/backlog.md", "data/learnings.md",
                        "data/reports/task_1/report.md", "state/afk.md", f"state/inbox/{note_id}.note")
        }

        # 1) --dry-run writes NOTHING
        before_tree = tree(self.home)
        dry = run([FML, "migrate", "--dry-run"], env=self.env)
        self.assertEqual(dry.returncode, 0, dry.stderr + dry.stdout)
        self.assertEqual(tree(self.home), before_tree)
        self.assertIn("dry-run", dry.stdout.lower())
        self.assertIn("captain-core.md", dry.stdout)
        self.assertIn("projects.md", dry.stdout)
        self.assertIn("rules.md", dry.stdout)

        # 2) Active lock held by another live session refuses migration
        self.lock(self.sleeper.pid)
        blocked = run([FML, "migrate", "--apply"], env=self.env)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("lock", blocked.stderr.lower())
        (self.home / "state" / "session.lock").unlink()

        # 3) Interrupted migration during staging AND switch leaves data/ untouched
        for stage in ("staging", "switch"):
            fail = run([FML, "migrate", "--apply"], env=self.env | {"FML_MIGRATE_FAIL_STAGE": stage})
            self.assertNotEqual(fail.returncode, 0)
            self.assertFalse((self.home / "data" / "projects.md").exists())
            self.assertFalse((self.home / "data" / "captain-core.md").exists())
            self.assertFalse((self.home / "data" / ".fml-migration.json").exists())
            self.assertEqual(hashlib.sha256((self.home / "data" / "captain.md").read_bytes()).hexdigest(),
                             pre_data_snap["data/captain.md"])

        # 4) Successful --apply: private backup perms (0700/0600), lossless rules (never truncated), original files intact
        applied = run([FML, "migrate", "--apply"], env=self.env)
        self.assertEqual(applied.returncode, 0, applied.stderr + applied.stdout)
        manifest = json.loads((self.home / "data" / ".fml-migration.json").read_text(encoding="utf-8"))
        backup_dir = Path(manifest["backup_dir"])
        self.assertTrue(backup_dir.is_dir())
        self.assertEqual(stat.S_IMODE(backup_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((backup_dir / "captain.md").stat().st_mode), 0o600)

        # Original files untouched
        for rel, digest in pre_data_snap.items():
            self.assertEqual(hashlib.sha256((self.home / rel).read_bytes()).hexdigest(), digest, rel)

        # Mandatory rules preserved 100% verbatim without truncation
        self.assertIn(long_global_rule.strip(), (self.home / "data" / "rules.md").read_text(encoding="utf-8"))
        projects_md = (self.home / "data" / "projects.md").read_text(encoding="utf-8")
        self.assertIn(str(p1), projects_md)
        self.assertIn(str(p2), projects_md)
        self.assertIn("rules=file", projects_md)
        self.assertIn("rules=none", projects_md)
        self.assertIn("ship | codex | model-ship | high", projects_md)
        p1_slug = manifest["project_slugs"][str(p1)]
        p1_rules = (self.home / "data" / "projects" / p1_slug / "rules.md").read_text(encoding="utf-8")
        self.assertEqual(p1_rules, long_proj_rule)

        # Tier0 context is within 10KB after migration
        raw_post, txt_post = self.run_context_bytes()
        self.assertLessEqual(self.own_total(raw_post), 10000)
        self.assertIn("Simplified Chinese", txt_post)
        self.assertIn(p1_slug, txt_post)

        # 5) Idempotent repeat run -> 0 changes
        again = run([FML, "migrate", "--apply"], env=self.env)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("already migrated", again.stdout.lower())

        # 6) Hand-edited target file -> conflict (exit 3), never overwritten
        core_path = self.home / "data" / "captain-core.md"
        core_path.write_text("# Hand edited core\n- Custom pref\n", encoding="utf-8")
        conflict = run([FML, "migrate", "--apply"], env=self.env)
        self.assertEqual(conflict.returncode, 3, conflict.stderr + conflict.stdout)
        self.assertEqual(core_path.read_text(encoding="utf-8"), "# Hand edited core\n- Custom pref\n")

        # 7) Rollback refuses while a managed file is hand-edited and changes nothing
        manifest = self.home / "data" / ".fml-migration.json"
        layout = {p: p.read_bytes() for p in (core_path, self.home / "data" / "projects.md", manifest)}
        rb = run([FML, "migrate", "--rollback"], env=self.env)
        self.assertEqual(rb.returncode, 3, rb.stderr + rb.stdout)
        self.assertIn("captain-core.md", rb.stderr)
        self.assertEqual({p: p.read_bytes() for p in layout}, layout)

        # --force rollback discards the edit and restores working legacy admission
        rb = run([FML, "migrate", "--rollback", "--force"], env=self.env)
        self.assertEqual(rb.returncode, 0, rb.stderr + rb.stdout)
        for name in ("projects.md", "rules.md", "captain-core.md", ".fml-migration.json"):
            self.assertFalse((self.home / "data" / name).exists(), name)
        for proj in (p1, p2):
            ok = run([FML, "brief", "build", "--project", str(proj), "--kind", "ship", "--base", "main",
                      "--agent", "codex", "--model", "model-ship", "--effort", "high"], env=self.env)
            self.assertEqual(ok.returncode, 0, ok.stderr)
        # Original captain.md still intact byte-for-byte
        self.assertEqual(hashlib.sha256((self.home / "data" / "captain.md").read_bytes()).hexdigest(),
                         pre_data_snap["data/captain.md"])

    def test_bench_context_offline_gate_and_paid_guard(self):
        report = bench_context.run_offline_benchmark(ROOT)
        self.assertTrue(report["all_within_10kb_budget"], json.dumps(report["fixtures"], indent=2))
        for item in report["fixtures"]:
            self.assertTrue(item["valid_utf8"], item["fixture"])
            self.assertLessEqual(item["own_startup_total_bytes"], 10000, item["fixture"])
        self.assertEqual(report["real_model_benchmark"]["status"], "UNTESTED")
        self.assertFalse(report["real_model_benchmark"]["real_performance_gates_signed_off"])
        self.assertEqual(bench_context.compute_cache_hit_rate(100, None), "N/A")
        self.assertEqual(bench_context.compute_cache_hit_rate(100, 0), "N/A")
        self.assertEqual(bench_context.compute_cache_hit_rate(50, 200), 0.25)
        # Paid --live refuses without explicit confirmation + env
        p = run([sys.executable, "-B", str(ROOT / "tests/bench_context.py"), "--live"], env=self.env)
        self.assertEqual(p.returncode, 2)

    def test_worst_case_long_path_and_downgrade_still_under_10kb(self):
        deep_home = self.t / ("nested-dir-" * 8) / "home"
        (deep_home / "data").mkdir(parents=True)
        (deep_home / "state").mkdir(parents=True)
        (deep_home / "AGENTS.md").write_bytes((ROOT / "home" / "AGENTS.md").read_bytes())
        projs = [self.t / f"p{i:02d}" for i in range(25)]
        for p in projs:
            p.mkdir(exist_ok=True)
        (deep_home / "data" / "captain.md").write_text(
            "# Captain\n" + "- 长偏好条目内容测试边界。\n" * 120
            + "\n## Projects\n" + "\n".join(f"{p} | local-only | off | n" for p in projs) + "\n",
            encoding="utf-8",
        )
        (deep_home / "data" / "backlog.md").write_text(
            "## Held for captain\n" + "".join(f"- [h{i}] item {i}\n" for i in range(20))
            + "## Open work\n" + "".join(f"- [o{i}] item {i}\n" for i in range(40)),
            encoding="utf-8",
        )
        (deep_home / "state" / "quiet").write_text("quiet mode active long note " * 5 + "\n", encoding="utf-8")
        (deep_home / "state" / "afk.md").write_text("away: green PR only\n", encoding="utf-8")
        env = clean_env(FML_HOME=deep_home, HOME=self.t, ORCA_CLI_COMMAND="/nonexistent/custom/orca")
        raw, txt = self.run_context_bytes(env=env)
        self.assertIn("capability downgrade", txt)
        self.assertLessEqual(self.own_total(raw), 10000, f"worst-case own_total={self.own_total(raw)}")

    def test_ordinary_chat_no_work_triggers_zero_orca_queries(self):
        trace = self.t / "orca_trace.log"
        stub_bin = self.t / "orca_bin"
        stub_bin.mkdir()
        cli = stub_bin / "orca"
        cli.write_text('#!/bin/sh\necho "$*" >> "$TRACE"\nexit 0\n', encoding="utf-8")
        cli.chmod(0o700)
        (self.home / "data" / "backlog.md").unlink()
        env = self.env | {"PATH": f"{stub_bin}:{self.env['PATH']}", "ORCA_CLI_COMMAND": str(cli), "TRACE": str(trace)}
        _, txt = self.run_context_bytes(env=env)
        self.assertIn("recovery_required=no", txt)
        self.assertFalse(trace.exists(), "ordinary no-work context must not query Orca")

    def test_pretool_blocks_agent_migration_and_post_migration_single_authority(self):
        self.lock(os.getpid())
        self.denied(self.bash("fml migrate --apply"), "captain's controls")
        self.denied(self.bash("fml migrate --rollback"), "captain's controls")
        self.allowed(self.bash("fml migrate --dry-run"))
        (self.home / "state" / "session.lock").unlink()

        p1 = self.t / "proj_one"
        p2 = self.t / "proj_two"
        p1.mkdir()
        p2.mkdir()
        (self.home / "data" / "captain.md").write_text(
            f"# Captain\n- pref\n\n## Projects\n{p1} | local-only | off | one\n",
            encoding="utf-8",
        )
        run([FML, "migrate", "--apply"], env=self.env, check=True)
        # Modify old captain.md ## Projects after migration -> must NOT take effect (projects.md is sole authority)
        (self.home / "data" / "captain.md").write_text(
            f"# Captain\n- pref\n\n## Projects\n{p2} | local-only | off | rogue\n",
            encoding="utf-8",
        )
        _, txt = self.run_context_bytes()
        self.assertIn(str(p1), txt)
        self.assertNotIn(str(p2), txt)
        # Claude sync_read_access reads authoritative data/projects.md, not stale captain.md
        stub = self.t / "claude_stub"
        stub.write_text("#!/bin/sh\ntrue\n", encoding="utf-8")
        stub.chmod(0o700)
        run([FML, "claude"], env=self.env | {"FML_CLIENT_CMD": str(stub)}, check=True)
        cfg = json.loads((self.home / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
        dirs = cfg["permissions"]["additionalDirectories"]
        self.assertIn(str(p1), dirs)
        self.assertNotIn(str(p2), dirs)

    def test_coding_principles_route_to_rules_and_preexisting_targets_survive_rollback(self):
        proj = self.t / "repo-gamma"
        proj.mkdir()
        principles = "```\n- Write the failing test first.\n- 不得削弱断言。\n```\n"
        (self.home / "data" / "captain.md").write_text(
            "# Captain preferences\n\n- Style: terse\n\n"
            "## Coding principles\n" + principles + "\n"
            f"## Projects\n{proj} | local-only | off | gamma | gamma\n\n"
            "## Project rules: gamma\nGamma rule.\n",
            encoding="utf-8",
        )
        pre_rules = self.home / "data" / "projects" / "gamma" / "rules.md"
        pre_rules.parent.mkdir(parents=True)
        pre_rules.write_text("Gamma rule.\n", encoding="utf-8")
        self.lock(os.getpid())
        legacy = self.home / "state" / "briefs" / "legacy.md"
        run([FML, "brief", "build", "--project", "gamma", "--kind", "scout", "--out", str(legacy)],
            env=self.env, check=True)
        self.assertIn("## Coding principles\n" + principles, legacy.read_text(encoding="utf-8"))

        dry = run([FML, "migrate", "--dry-run"], env=self.env)
        self.assertEqual(dry.returncode, 0, dry.stderr + dry.stdout)
        self.assertIn("## Coding principles -> data/rules.md", dry.stdout)
        run([FML, "migrate", "--apply"], env=self.env, check=True)
        self.assertIn(principles, (self.home / "data" / "rules.md").read_text(encoding="utf-8"))
        self.assertNotIn("Write the failing test first", (self.home / "data" / "captain-core.md").read_text(encoding="utf-8"))
        migrated = self.home / "state" / "briefs" / "migrated.md"
        run([FML, "brief", "build", "--project", "gamma", "--kind", "scout", "--out", str(migrated)],
            env=self.env, check=True)
        self.assertIn("## Coding principles\n" + principles, migrated.read_text(encoding="utf-8"))

        cap = self.home / "data" / "captain.md"
        cap.write_text(cap.read_text(encoding="utf-8").replace("- Style: terse\n", "- Style: terse\n- Tone: calm\n"),
                       encoding="utf-8")
        again = run([FML, "migrate", "--apply"], env=self.env)
        self.assertEqual(again.returncode, 0, again.stderr + again.stdout)
        self.assertIn("Tone: calm", (self.home / "data" / "captain-core.md").read_text(encoding="utf-8"))
        cap.write_text(cap.read_text(encoding="utf-8").replace("## Coding principles\n" + principles, ""),
                       encoding="utf-8")
        dropped = run([FML, "migrate", "--apply"], env=self.env)
        self.assertEqual(dropped.returncode, 0, dropped.stderr + dropped.stdout)
        self.assertTrue((self.home / "data" / "rules.md").exists())

        rb = run([FML, "migrate", "--rollback"], env=self.env)
        self.assertEqual(rb.returncode, 0, rb.stderr + rb.stdout)
        for rel in ("rules.md", "projects.md", "captain-core.md", ".fml-migration.json"):
            self.assertFalse((self.home / "data" / rel).exists(), rel)
        self.assertEqual(pre_rules.read_text(encoding="utf-8"), "Gamma rule.\n")

    def test_live_benchmark_exports_the_selected_baseline_ref(self):
        repo = self.t / "baseline-repo"
        repo.mkdir()
        git = ["git", "-C", str(repo), "-c", "user.name=bench", "-c", "user.email=bench@example.com"]
        run(git + ["init", "-q"], env=self.env, check=True)
        (repo / "AGENTS.md").write_text("BASELINE-ONE\n", encoding="utf-8")
        (repo / ".claude").mkdir()
        (repo / ".claude" / "settings.json").write_text("{}\n", encoding="utf-8")
        (repo / "bin").mkdir()
        (repo / "bin" / "fml").write_text("#!/bin/sh\necho BIN-ONE\n", encoding="utf-8")
        (repo / "bin" / "fml").chmod(0o755)
        run(git + ["add", "."], env=self.env, check=True)
        run(git + ["commit", "-qm", "one"], env=self.env, check=True)
        first = run(git + ["rev-parse", "HEAD"], env=self.env, check=True).stdout.strip()
        (repo / "AGENTS.md").write_text("BASELINE-TWO\n", encoding="utf-8")
        run(git + ["commit", "-qam", "two"], env=self.env, check=True)

        seen = self.t / "seen"
        fake = self.t / "fake-provider"
        fake.write_text(
            "#!/bin/sh\ncat >/dev/null\n"
            'hooks=no; [ -f "$FML_HOME/.claude/settings.json" ] && hooks=yes\n'
            'f=$(command -v fml)\n'
            'echo "$(head -n 1 "$FML_HOME/AGENTS.md")|$f|$(tail -n 1 "$f")|$hooks" >> "$SEEN"\n'
            "echo '{\"usage\":{\"input_tokens\":1,\"output_tokens\":1}}'\n",
            encoding="utf-8",
        )
        fake.chmod(0o700)
        env = self.env | {"FML_BENCH_LIVE_AUTHORIZED": "1", "SEEN": str(seen)}
        base = [sys.executable, "-B", str(ROOT / "tests/bench_context.py"), "--live", "--confirm-paid-run",
                "--provider-cmd", str(fake), "--cold-rounds", "1", "--warm-rounds", "1"]
        script = base + ["--baseline-repo", str(repo)]
        out = self.t / "baseline.json"
        p = run(script + ["--baseline-ref", first, "--out", str(out)], env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = seen.read_text().splitlines()
        self.assertEqual(len(lines), 10)
        for line in lines:
            agents, _, fml_tail, hooks = line.split("|")
            self.assertEqual((agents, fml_tail, hooks), ("BASELINE-ONE", "echo BIN-ONE", "yes"))
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual({r["baseline"]["commit"] for r in report["rounds"]}, {first})
        self.assertEqual(report["metadata"]["baseline"]["ref"], first)
        self.assertEqual((repo / "AGENTS.md").read_text(encoding="utf-8"), "BASELINE-TWO\n")
        bad = run(script + ["--baseline-ref", "no-such-ref"], env=env)
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(run(script, env=env).returncode, 2)

        seen.unlink()
        current = run(base + ["--out", str(self.t / "current.json")], env=env)
        self.assertEqual(current.returncode, 0, current.stderr)
        expected_agents = (ROOT / "home" / "AGENTS.md").read_text(encoding="utf-8").splitlines()[0]
        for line in seen.read_text().splitlines():
            agents, fml, _, hooks = line.split("|")
            self.assertEqual((agents, hooks), (expected_agents, "yes"))
            self.assertEqual(os.path.realpath(fml), os.path.realpath(ROOT / "bin" / "fml"))

    def test_live_benchmark_runs_provider_and_records_only_exposed_usage(self):
        fake = self.t / "fake-provider"
        calls = self.t / "fake-calls"
        fake.write_text(
            "#!/bin/sh\n"
            '[ -f "$FML_HOME/AGENTS.md" ] || exit 9\n'
            "cat >/dev/null\n"
            'echo x >> "$FAKE_CALLS"\n'
            'n=$(wc -l < "$FAKE_CALLS")\n'
            'if [ $((n % 2)) -eq 0 ]; then echo \'{"usage":{"input_tokens":120,"output_tokens":7}}\'; '
            "else echo '{\"usage\":{\"input_tokens\":100,\"output_tokens\":5,\"cache_read_input_tokens\":40}}'; fi\n",
            encoding="utf-8",
        )
        fake.chmod(0o700)
        out = self.t / "live.json"
        env = self.env | {"FML_BENCH_LIVE_AUTHORIZED": "1", "FAKE_CALLS": str(calls)}
        script = [sys.executable, "-B", str(ROOT / "tests/bench_context.py"), "--live", "--confirm-paid-run"]
        missing = run(script, env=env)
        self.assertEqual(missing.returncode, 2)
        p = run(script + ["--provider-cmd", str(fake), "--cold-rounds", "1", "--warm-rounds", "2",
                          "--out", str(out)], env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        report_text = out.read_text(encoding="utf-8")
        report = json.loads(report_text)
        self.assertEqual(len(report["rounds"]), 5 * 3)
        self.assertEqual(len(calls.read_text().splitlines()), 15)
        self.assertEqual({(r["scenario"], r["phase"]) for r in report["rounds"]},
                         {(s, ph) for s in bench_context.SCENARIOS for ph in ("cold", "warm")})
        for i, r in enumerate(report["rounds"], start=1):
            if i % 2:
                self.assertEqual(r["usage"], {"input_tokens": 100, "output_tokens": 5, "cache_read_tokens": 40})
            else:
                self.assertEqual(r["usage"], {"input_tokens": 120, "output_tokens": 7})
        self.assertEqual(report["completion_rate"], 1.0)
        self.assertNotIn("Captain here", report_text)

    def test_migration_preserves_legacy_rules_declaration_and_rejects_rules_none_conflict(self):
        p_missing = self.t / "repo-missing-rules"
        p_dir = self.t / "repo-dir-only"
        p_conflict = self.t / "repo-none-conflict"
        for p in (p_missing, p_dir, p_conflict):
            p.mkdir()
        (self.home / "data" / "projects" / "dir-only").mkdir(parents=True)
        (self.home / "data" / "captain.md").write_text(
            "# Captain preferences\n\n## Projects\n"
            f"{p_missing} | local-only | off | missing | svc | rules=file\n"
            f"{p_dir} | local-only | off | dir | dir-only\n",
            encoding="utf-8",
        )
        # Before migration, both fail closed
        for slug in ("svc", "dir-only"):
            pre = run([FML, "brief", "build", "--project", slug, "--kind", "scout"], env=self.env)
            self.assertNotEqual(pre.returncode, 0)
            self.assertIn("missing project rules file", pre.stderr)

        # After migration, both keep rules=file and still fail closed
        run([FML, "migrate", "--apply"], env=self.env, check=True)
        proj_md = (self.home / "data" / "projects.md").read_text(encoding="utf-8")
        self.assertIn("| svc | rules=file", proj_md)
        self.assertIn("| dir-only | rules=file", proj_md)
        for slug in ("svc", "dir-only"):
            post = run([FML, "brief", "build", "--project", slug, "--kind", "scout"], env=self.env)
            self.assertNotEqual(post.returncode, 0)
            self.assertIn("missing project rules file", post.stderr)

        # Roll back, then verify explicit rules=none next to existing rules.md is a conflict
        run([FML, "migrate", "--rollback"], env=self.env, check=True)
        conf_rules = self.home / "data" / "projects" / "conf" / "rules.md"
        conf_rules.parent.mkdir(parents=True)
        conf_rules.write_text("Mandatory conflict rule.\n", encoding="utf-8")
        (self.home / "data" / "captain.md").write_text(
            "# Captain preferences\n\n## Projects\n"
            f"{p_conflict} | local-only | off | c | conf | rules=none\n",
            encoding="utf-8",
        )
        dry = run([FML, "migrate", "--dry-run"], env=self.env)
        self.assertEqual(dry.returncode, 3, dry.stdout + dry.stderr)
        self.assertIn("declares rules=none", dry.stdout)
        ap = run([FML, "migrate", "--apply"], env=self.env)
        self.assertEqual(ap.returncode, 3, ap.stdout + ap.stderr)
        self.assertIn("conflict: conf declares rules=none", ap.stderr)
        self.assertNotIn("conflict: conflict:", ap.stderr)
        self.assertFalse((self.home / "data" / "projects.md").exists())

    def test_migration_keeps_rules_none_when_project_dir_holds_only_memory(self):
        repo = self.t / "repo-none-memory"
        repo.mkdir()
        proj_dir = self.home / "data" / "projects" / "svc"
        proj_dir.mkdir(parents=True)
        (proj_dir / "memory.md").write_text("Stowed project knowledge.\n", encoding="utf-8")
        (self.home / "data" / "captain.md").write_text(
            "# Captain preferences\n\n## Projects\n"
            f"{repo} | local-only | off | svc | svc | rules=none\n",
            encoding="utf-8",
        )
        pre = run([FML, "brief", "build", "--project", "svc", "--kind", "scout"], env=self.env)
        self.assertEqual(pre.returncode, 0, pre.stderr)
        run([FML, "migrate", "--apply"], env=self.env, check=True)
        self.assertIn("| svc | rules=none", (self.home / "data" / "projects.md").read_text(encoding="utf-8"))
        post = run([FML, "brief", "build", "--project", "svc", "--kind", "scout"], env=self.env)
        self.assertEqual(post.returncode, 0, post.stderr)
        self.assertIn("project-rules-mode: empty-v1", post.stdout)

if __name__ == "__main__":
    unittest.main()
