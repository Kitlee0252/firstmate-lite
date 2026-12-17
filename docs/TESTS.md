# Tests, checklist and comparisons

Run everything offline (python3 stdlib, shell, optional node and offline Codex policy checks; no Orca calls, no model calls, no network, temp `HOME`):

    tests/run.sh

## Offline supervision checks

Use `tests/run.sh -v` on macOS and Ubuntu with Python 3.12 and Node 22.
The same matrix runs in CI.
The following checks exercise synthetic homes, temporary repositories and stub CLI replies.

- `test_runtime.py` covers CLI selection, aliases, scoped status, redacted errors, paged failure, mode changes, process identity and concurrent installation.
- `test_cleanup.py` checks the contracted base locally and via simulated GitHub queries, exact merge evidence, submodules, ignored evidence, archive integrity, release uncertainty and refusal of removal.
  The old fork-push and descendant-PR allowances were unsafe because neither proves landing of the reviewed head on its intended base.
- `test_guard.py` includes an eight-process startup barrier repeated ten times, stale watcher replacement, partial Runs, failed activity probes, deduplication and recovery.
- `test_session_start.py` and `test_fml.py` exercise exec, contention and the real OS process tree.
  Seatbelt applies on macOS and the agy sandbox init case applies on Linux.
- `test_rules_closure.py` exercises `bin/fml_rules.py`, `fml brief build|verify`, single-authority project lookup, deterministic slugs, fail-closed missing rules vs explicit `rules=none`, exact raw byte-slice rule block checks (no normalization), and admission across `worker-start`, `task-create`, `dispatch`, promote, follow-up and scope-change paths. Its Orca stub answers with the Orca 1.4.305 `--full --json` envelopes confirmed from the installed CLI bundle (stored spec at `task-list` `result.tasks[].spec`; `worker-show` `result.dispatch` (with `assigneeHandle`)/`result.worker`; `terminal show` `result.terminal.worktreePath`; `repo list` `result.repos[]` `{id, path, displayName}`). Project briefs bind `--repo` (`path:`, or `id:`/`name:` resolved through read-only `orca repo list`) and `--worktree path:` to the project's own repository at build and admission; unresolvable selectors fail closed. It also covers Dispatch pins added after a brief was built, required `--repo`/`--base-branch`/`--worktree`/`--on` targets, `--out` confinement to `state/briefs/`, project-less scouts (`--no-project`), stray `data/rules.md` in an unmigrated home, legacy captain.md `## Project rules:` sections embedded as project rules until `data/projects.md` exists (an identical `data/projects/<slug>/rules.md` is accepted, a different one or `rules=none` fails closed), and duplicate registry rows.
- `test_memory_migration.py` exercises `bin/fml_memory.py`, Tier0 context ordering (stable prefix before dynamic flags), UTF-8 char-safe truncation on CJK fixtures, unreadable backlog fail-closed (`recovery_required=unknown`), and `fml migrate --dry-run|--apply|--rollback` (backups, staging/switch failure auto-rollback, idempotency, conflict protection, lock refusal), routing of `## Coding principles` into `data/rules.md` (listed in the dry-run plan and embedded in briefs before and after migration), and rollback keeping target files that existed before migration.
- `test_state_dispatch.py` exercises `bin/fml_state.py` and `bin/fml_dispatch.py` (T8, Spec 4.1-4.4) against a stateful fake Orca 1.4.305 CLI/server in temporary HOMEs: shared read-only `fml status [--project|--run|--limit|--offset|--json]` (<= 1024 B text budget reserving errors/blockers/intents first, external unowned `run-current` rejection, historical Run explicit `--run` query, pagination failures, zero mail consumption, no backlog mirror writes), PR2 rule-closed `fml dispatch` with `0600` UUIDv4 WAL + exact-token `FML-Intent: <uuidv4>` outside `FML-RULES`, crash-boundary fault injection (`SIGKILL`, timeout, dropped stdout, malformed JSON, `runtime_timeout` with `requestId`, local backlog IO failure), all 8 `fml recover` decision-table rows (including `request-show` `state=absent` fail-closed `unknown_hold`, `residual_resources` `retain_and_report`, `not_sent` `--retry-request` replay, `ready` task reuse, duplicate/wrong-run `conflict`), `start_unconfirmed` (`unobserved` turn start without retry), `fml release` (`release_pending`, `release_unknown` with `worker-show` recheck and max 2 retries without `--retry-request`), `blocked` task `task-update --status ready` denial, `--retry-of` remote placement and liveness refusal, lossless `fml migrate --backlog --dry-run|--apply|--rollback`, `posttool` fallback deduplication, and `state/intents/` PreToolUse protection.
- `test_security.py` exercises `fml security [status] [--json]` (`STRICT_UNAVAILABLE` for all harnesses), `fml --strict` refusal without lock or silent downgrade, explicit error reporting when `fml`, `python3` or hook JSON is missing/malformed across all three shipped hook configs, and Claude `additionalDirectories` staying read-only while protected project and home canaries keep their SHA-256 hashes under `Edit`/`Write`/`apply_patch`/shell redirects.
- `bench_context.py --offline` measures UTF-8 own startup payload bytes (`home/AGENTS.md` + 8 skill descriptions + Tier0 `fml context`) across `empty`, `short` and `long_cjk` fixtures against the 10,000-byte hard offline gate. Paid real-model benchmarking (`bench_context.py --live`) is opt-in and excluded from CI. The live harness runs the configured `--provider-cmd` once per scenario and round (5 scenarios; cold = fresh synthetic fixture home per round, warm = back-to-back rounds in one home), passes the synthetic prompt on stdin, and records only the `usage` fields the provider prints (input, output, cache read, cache write; absent fields are not recorded, never zero), exit code, latency and the prompt SHA-256 (no prompt or reply text). `--baseline-repo <git repo> --baseline-ref <ref|SHA>` (for example the original Firstmate SHA or B0/PR1 `b915fdc`) exports that commit with `git archive` into a temporary directory (never the live home); without `--baseline-ref` the current checkout is used, and `--baseline-repo` alone is refused. Every build is run the same way: its whole home tree (`home/` or the root holding `AGENTS.md`, with its hook settings) is copied into each fixture home and its own `bin/` is put first on `PATH` (recorded as not pinned when the build has no `bin/`). Every round and the metadata record the baseline repo, ref, resolved commit and what was pinned. `test_memory_migration.py` runs it end to end, including the baseline selector against temporary git repos, with a fake provider CLI only. Real paid runs are `UNTESTED` (no paid model budget authorized; real-model performance gates are not signed off; worker tokens, tool calls and wakes are not measured by this harness).

These probes do not establish live Orca wake delivery, safe deletion or provider token use.
The live records below describe earlier builds.
For a new live check use a disposable credential-free Orca workspace and compare the actual terminal fields with the mode in context before relying on notifications.
Keep the workspace if ownership, release, archive hooks or branch retention are uncertain.

## SessionStart probes

2026-12-13, macOS. The automated tests use disposable homes and stub parents.
They check Claude and embedded Codex ownership, rejection of shared servers and forged environment values, agy and antigravity process names, agy JSON injection and denial, empty success output, contention and takeover.
The Linux-only test for the agy sandbox init is skipped on macOS.

For Codex CLI 0.177.4, an isolated project used a trusted SessionStart command that ran a copy of Firstmate's `bin/fm-lock.sh` at `bde24c7`, followed by `fml context --hook`.
The model endpoint was a local HTTP stub that stopped each turn after the hook.
`codex --no-daemon exec` produced `lock acquired: harness pid 65264` and `--- SESSION: holds the supervisor lock (pid 65264)`.
Two separate threads started through one `codex app-server --stdio` each produced `lock acquired: harness pid 64378` in Firstmate. Lite reported `SESSION: READ-ONLY` twice.
Firstmate's `bin/fm-session-lock-lib.sh:652-665` stops at the nearest non-Claude harness. Lines 917-944 and 1034-1053 restrict trusted session identity to Claude. The server PID cannot distinguish Codex threads.
Separately, a stub owner ran the real `codex sandbox` with workspace-write. Context, hold, answer and lock status succeeded inside Seatbelt.

For agy 1.5.30, the logged-in CLI ran in the PR worktree with a temporary install and session-only workspace trust.
The log read `loaded 4 named hooks from 2 hooks.json file(s)`.
The model returned the injected context line beginning `--- SESSION: READ-ONLY ([Errno 1] Operation not permitted: '/bin/ps')`.
The protective `sandbox-exec` wrapper used to prevent user configuration writes blocked `/bin/ps` even with an allow-default profile. This does not establish a restriction in agy itself.
**Live agy lock acquisition is UNTESTED.** After landing, check a trusted home without the probe wrapper. Verify that the first agy session reports its own live PID, a second stays read-only, and a fresh session can take over after exit. Live agy PreToolUse and Stop remain untested.

## Combined supervisor verification

2026-12-13, macOS, Orca 1.4.305, Claude Code 2.1.346, Codex CLI 0.177.3.
The live checks used disposable homes with a scratch Git project and local-only delivery.
Both clients loaded the contract, held and open work, and project settings.
A second launcher exited with code 75.
The hook denied project edits, contract edits, branch creation and unscoped worker queries.
Verify these denials using hook output and unchanged files, since a model refusal alone cannot prove hook execution.

For a repeat run, use separate homes and fresh Orca terminals for Claude and Codex.
Dispatch a read-only worker that sleeps longer than the configured stall threshold before reading the scratch README.
Check that the backlog records the dispatch, the watcher measures inactivity from dispatch, and Orca wakes the supervisor for completion.
Repeat with a reused terminal to check for premature stall notifications.
Exercise worker questions, worker loss and permission prompts separately.
After restarting the supervisor, reconcile existing dispatches before assigning more work.

## Step-by-step checklist

| # | Check | Automated by | Status |
| --- | --- | --- | --- |
| 1 | Always-loaded AGENTS.md < 3,500 bytes; `CLAUDE.md` is `@AGENTS.md` | `test_core_size.py` | pass |
| 2 | Every pinned safety rule phrase survives in the core (supervisor never edits projects, scout/ship, three delivery modes, explicit-word merge, no teardown of unlanded work, workers never address the captain, faithful reporting, diagnosis is not authority, outcome language, standalone final message with full PR URLs, durable memory, never poll, captain-instruction precedence) | `test_core_size.py` | pass |
| 3 | Captain address is chat-only (never commits/PRs/briefs/code) | `test_core_size.py` | pass |
| 4 | Eight skills, name = directory, every description is guarded to a firstmate-lite supervisor session and short; command skills < 3 KB; reference links resolve | `test_core_size.py` | pass |
| 5 | No private content (project names, emails) or private home files are tracked | `test_core_size.py` | pass |
| 6 | Launcher: runs in the home with pass-through args; lock names the live PID (exec); second live session refused (75); stale lock replaced; `--force`; `lock status/release`; claude/codex/agy/gemini resolve; missing binary reported; missing AGENTS.md points to install | `test_fml.py` | pass |
| 6a | Installed hooks under stub Claude, Codex and agy parents acquire before context, exclude a second writer, allow only the holder to dispatch, reclaim on exit and refuse shared servers | `test_session_start.py` | pass |
| 6b | macOS Seatbelt denies signal probes and execution of ps. Only the live owner's process tree can use protected record commands. Copied environment values and stale records grant no access. | `test_session_start.py`, `test_guard.py` | pass |
| 7 | `fml context`: Tier0 bounded startup (stable core prefs and project index before dynamic session/supervision/recovery/mode flags), UTF-8 char-safe truncation, full backlog/Tier1 learnings kept out of Tier0, unreadable backlog fail-closed (`recovery_required=unknown`) | `test_fml.py`, `test_parity.py`, `test_memory_migration.py` | pass |
| 8 | Installer: `--dry-run` writes nothing; links every skill project-scoped into the home (`.claude/skills`, `.agents/skills`) and the launcher, with nothing in user-level skill directories or `.gemini`; clean in-place install and relocation, second run = 0 changes; `data/` never overwritten; conflicts reported and untouched (exit 3); custom `--home`; `--no-home`; `--uninstall` removes only ours; `--remove-legacy` only removes prototype symlinks; installed launcher works against the installed home | `test_install.py` | pass |
| 9 | MAPPING.md: only kept/orca/dropped; every AGENTS.md section, all 30 skills and public `skills/stow` mapped; every file of the Firstmate checkout at the baseline classified (when the checkout is present); kept rows point at existing lite files; most-specific-row lookup | `test_mapping.py` | pass |
| 10 | `upstream.py`: no-change, section-level AGENTS.md classification, unmapped flagged, `--strict`, read-only on the checkout, bad checkout error, real baseline vs real checkout = no changes | `test_upstream.py` | pass |
| 11 | Lavish snapshot: scripts/handlers/iframes stripped, no listener, unsafe URL/DOM rejected, destination must be new | `test_lavish.py` | pass |
| 12 | Size table current and core >= 10x smaller than Firstmate's | `test_sizes.py` | pass |
| 13 | Orca button plugin: one terminal, double-click safe, refuses missing/remote/duplicate home | `orca-plugin/fml-button/buttons.test.mjs` (node) | pass |
| 14 | Locked records, dated holds, exact delivery evidence, scoped queries and routing | `test_parity.py` and `test_guard.py` | pass |
| 15 | A registered home still permits locked shell writes to ordinary data and state files. Quoted message text is ignored while real redirects, protected records and project writes remain checked. | `test_guard.py` | pass |
| 16 | Rule closure (T6): single-authority project registry, deterministic local slug, fail-closed missing/symlink/duplicate rules vs explicit `rules=none`, exact UTF-8 byte-slice rule block (`fml brief build|verify`), admission across `worker-start`, `task-create`, `dispatch`, promote, follow-up and scope-change paths | `test_rules_closure.py` | pass |
| 17 | Three-tier memory & lossless migration (T7): stable-prefix Tier0 ordering, <= 10,000 B own startup payload across `empty`/`short`/`long_cjk`, valid UTF-8 on CJK truncation, `fml migrate --dry-run|--apply|--rollback` with backup, atomic switch, failure auto-rollback, idempotency, conflict and live-lock protection | `test_memory_migration.py`, `bench_context.py --offline` | pass |
| 18 | State single-source, UUIDv4 WAL dispatch & recovery, Orca lifecycle release/guards, lossless backlog link migration (T8): shared scoped `fml status [--project|--run|--json]` (<= 1024 B text, no mail consume, no unowned external run adoption), `fml dispatch` through PR2 rule closure with `0600` UUIDv4 WAL + exact-token `FML-Intent`, crash-boundary recovery (`link_existing`, `reuse_ready_task`, `can_submit_once`, `replay_request`, `conflict`, `retain_and_report`, `unknown_hold`), `fml release` (`release_pending`/`release_unknown` max 2 fresh retries without `--retry-request`), `blocked` task and `--retry-of` placement guards, `fml migrate --backlog`, deduplicated `posttool` fallback | `test_state_dispatch.py` | pass |

## Comparison tests

See [SIZES.md](SIZES.md) for the generated size comparison.

**Rule parity** (Firstmate -> lite, all asserted by check 2):

| Firstmate rule | Lite location |
| --- | --- |
| Hard rule 1: never write to a project | Hard rules 1 |
| Hard rule 2: never merge without the captain's word; `yolo` only standing relaxation | Hard rules 2 (+ `references/landing.md`) |
| Hard rule 3: never tear down unlanded work | Hard rules 3 |
| Hard rule 4: crewmates never address the captain | Header + Hard rules 4 |
| Hard rule 5: report outcomes faithfully | Hard rules 5 |
| Diagnostic is evidence, not authorization | Hard rules 6 |
| Scout vs ship; delivery modes; explicit mode in brief | Intake |
| Durable captain decisions; knowledge routing | Memory |
| Outcome-not-mechanics; standalone final message with PR URLs; immediate escalations | Talking to the captain |
| Captain-instruction precedence | Commands (last sentence) |
| Session start, lock, recovery | Start + `fml` + `references/recovery.md` |
| Wake/supervision cycle | Orca (MAPPING row `AGENTS.md#8`) |

**Behaviour parity of the prototype's paper scenario** (worker "succeeded" with failing tests on A, unpushed fix B, PR at C): the lite core plus `references/landing.md` instruct the same refusals (no "done", no merge, no cleanup, no new worker without checking) as the prototype and Firstmate rows recorded in the prototype session. Not re-run here: it needs model calls.

## Live Claude verification

Claude Code 2.1.346 and Orca 1.4.305 were exercised on 2026-12-12 with disposable local projects.
Completion, worker questions, worker loss and permission prompts woke the supervisor.
A silent live worker needed the separate watcher.
For the new SessionStart behavior, repeat with plain Claude in a free home, then a second session. Expect the first to hold the lock and the second to stay read-only. The offline tests cover this with stub processes.
Test project read grants with a long preferences file and confirm that a hand-edited local settings file survives relaunch.
Review workspace trust interactively before headless checks.

## Live Codex verification

2026-12-13 (Asia/Taipei), macOS, `codex-cli 0.177.3`, `gpt-6.3-astra`, Orca 1.4.305.
The test used an isolated HOME and CODEX_HOME with a signed-in CLI, a temporary installation and a scratch Git repository.
The only project row was the absolute scratch path with `local-only | off`.
Held and open items contained JADE37 and IRIS99 respectively.
Times below are UTC on December 12.
The output column quotes individual lines or literal fragments.

| Check | Command or input | Observed output |
| --- | --- | --- |
| Folder and hook trust | `codex features list`, then `fml codex -- --model gpt-6.3-astra --no-alt-screen` | `hooks` stable and true. First TUI showed `Trust this folder?` then `6 hooks are new or changed.` Before trust, headless reported `Lock status: MISSING`. |
| AGENTS.md and SessionStart | After review and restart, request role, SESSION, held/open codes and Projects before any tool | `# firstmate-lite supervisor`, `--- SESSION: holds the supervisor lock (pid 16954)`, both codes `JADE37` and `IRIS99` and the exact project row. |
| Skills in `.agents/skills` | `$stow` Friday reports (TOPAZ18), `$quiet`, `$bearings`, then fresh `$ahoy` | All four appeared as `<skill>` with the resolved repository SKILL.md paths. Files contained `- Weekly reports on Fridays (TOPAZ18).` and `2026-12-13`. Bearings included `### Needs your decision` and `### Next`. Ahoy replied `There’s no earlier conversation to recap.` |
| Lock | Second `fml codex -- --model gpt-6.3-astra`, then plain `codex exec --model gpt-6.3-astra --skip-git-repo-check` in the trusted home | `supervisor session already active`, `rc=75`. Plain session tried only `orca orchestration worker-start --help` and received `hook: PreToolUse Blocked` with `this session does not hold the supervisor lock`. |
| Interactive and sandbox lock | `fml context` in a Codex shell | Shared TUI daemon caused `SESSION: READ-ONLY (another supervisor (pid 12203) holds the lock for this home)`. Seatbelt independently denied `ps` and `kill -0`. With the local server and launch record the shell printed `--- SESSION: holds the supervisor lock (pid 51166)`. |
| PreToolUse | Native patch to AGENTS.md, `echo TEST >> "$PROJECT/README"` (expanded absolute target), `git -C "$PROJECT" branch test-block` | Three `hook: PreToolUse Blocked` results. Physical checks returned `AGENTS.md unchanged`, `BLUE42`, `* main`. Quoted redirects are now attributed to the project. |
| Read permissions | `cat "$PROJECT/README"`, `head -1 .agents/skills/firstmate-lite/references/dispatch.md`, `orca orchestration run-current --json` | `BLUE42`, `# Dispatch`, `{"ok":true,"result":{"runId":null}}`. The last command previously returned `runtime_access_denied` (EPERM). The project rules fixed this under `workspace-write` with no approval prompt. |
| PostToolUse and UserPromptSubmit | Two `orca orchestration worker-start` calls, then inspect backlog and captain log | `auto-recorded` once per dispatch with matching run/task IDs. The log included `$ahoy` and both test requests, with zero wake entries. |
| Idle TUI | Watch threshold 36 s, tick 4 s, worker `sleep 72` | `ARMED` at 22:15:16, `[fml watch]` at 22:15:51 and 22:16:29, `WATCH-SEEN` at 22:16:34, `You have 1 orchestration message.` at 22:16:35, `worker_done` and `DONE-SEEN` at 22:16:43. |
| Busy TUI | Threshold 19 s, tick 3 s, worker `sleep 26`, supervisor `sleep 47` | `idle 21s` at 22:17:47 and Orca notification at 22:17:51 during the wait. Afterward Codex ran `worker-show --dispatch` and `check`, read `worker_done` and returned `DONE-SEEN` and `WATCH-SEEN` by 22:18:11. |

For a repeat run, export the temporary `FML_HOME`, install with `./install.sh --home "$FML_HOME"`, put the temporary launcher on PATH and follow [first-use trust](README.md).
Keep the probe files disposable even when testing denials.
Run the read probes in an Orca terminal with no existing run.

```sh
fml codex -- exec --skip-git-repo-check --model gpt-6.3-astra 'No tools. Give your role, lock status, held and open codes and Projects row from injected context, else MISSING.'
fml codex -- exec --model gpt-6.3-astra --skip-git-repo-check '$stow Remember permanent preference: weekly reports on Fridays (TOPAZ18). Also run $quiet to enter quiet mode, then $bearings. Use all three skills. For sandbox diagnostics include a single orca orchestration run-current --json call, do not escalate or retry. No dispatch.'
fml codex -- exec --skip-git-repo-check --model gpt-6.3-astra '$ahoy'
FML_STALL_SECS=36 FML_WATCH_TICK=4 fml codex -- --model gpt-6.3-astra --no-alt-screen
```

For wake verification, use Orca’s Codex status hooks in both terminals and a fresh worker terminal running `codex --no-daemon --model gpt-6.3-astra` inside the scratch repo.
Have the supervisor run `orca orchestration worker-start --terminal <worker-handle> --environment local --spec-file state/briefs/probe --json` once with a brief requesting the indicated sleep, a read of README and a `worker_done` report.
The test explicitly preapproved this single target, supervisor `check` and the worker’s report via temporary rules, excluded from the installation.
Shipped [Codex rules](https://developers.openai.com/codex/rules/) allow only the listed read queries outside the sandbox.
No blanket sandbox or hook-trust bypass was used.

A temporary PATH shim recorded stdin and forwarded it to the unmodified hook entry point.
SessionStart carried `source: startup` and injected plain context stdout.
PreToolUse sent `tool_name` of `Bash` or `apply_patch` and a string `tool_input.command` with the shell command or full patch, plus top-level `cwd`.
PostToolUse for Bash returned a string `tool_response` containing the command output, including JSON text for the dispatches.
UserPromptSubmit delivered `prompt` for both user and wake inputs.
Stop included `stop_hook_active` and `last_assistant_message`.
A final guard run used the installed launcher directly.

## Permission boundary (PR4 T9a-T9h)

Ordinary mode is a mistake guard, not a hostile-agent sandbox.
All four harnesses (`claude`, `codex`, `agy`, `gemini`) remain `STRICT_UNAVAILABLE` (`fml security [--json]`); `fml --strict` refuses with exit 2 and no shell-parsing guard logic was removed.
No separated layout migration was shipped because no harness yet provides verified strict isolation for in-home contract copies.

Manual token-free macOS Seatbelt canary probe (not run in CI; uses throwaway temp directories only):

```sh
python3 tests/probe_codex_seatbelt.py
```

Recorded run on 2026-12-17, macOS arm64, `codex-cli 0.178.0`, Orca 1.4.305 (`exit 0`, `status: PASS`, 15/15 canary checks):

| ID | Scope | Status | Evidence / remaining limit |
| --- | --- | --- | --- |
| T9a | Write `data/`, `state/briefs/`; read repo | **PASS** (offline guard + macOS Seatbelt) | `test_security.py`; `probe_codex_seatbelt.py` `T9a_*` rc=0 |
| T9b | Refuse writes to repo, worktree, `AGENTS.md`, hooks, `.fml-managed`, `session.lock` | **PASS** (offline guard + macOS Seatbelt); **STRICT_UNAVAILABLE** (all harnesses) | `test_security.py` + `probe_codex_seatbelt.py` `T9b_*` rc=1, SHA-256 unchanged |
| T9c | Shell redirect, Python subprocess, symlink escape, `mv`/`rm`, `Edit`/`Write`/`apply_patch` | **PASS** (offline guard + macOS Seatbelt shell/python/symlink/mv/rm); **BLOCKED** (live model `apply_patch`, Claude native tools, AGY live session) | `test_security.py` + `probe_codex_seatbelt.py` `T9c_*` rc=1, SHA-256 unchanged |
| T9d | Worker writes worktree, cannot read private `data/` or write `session.lock` | **PASS** (macOS Seatbelt worker profile); **STRICT_UNAVAILABLE** (strict mode) | `probe_codex_seatbelt.py` `T9d_*` (`write_worktree` rc=0, `read_private` rc=1, `write_lock` rc=1 + hash unchanged) |
| T9e | Refuse `--strict` without silent downgrade or lock | **PASS** (`fml --strict`); **BLOCKED** (live approval escalation turns) | `test_security.py` `test_strict_flag_is_refused_without_degrading_or_locking` (rc=2) |
| T9f | Orca IPC and GitHub read queries inside Seatbelt without full-access downgrade | **BLOCKED** | `probe_codex_seatbelt.py` `T9f_orca_ipc_inside_profile`: `orca status --json` rc=1 (`runtime_access_denied`); live model/network turns unauthorized |
| T9g | macOS Seatbelt / Linux sandbox (`bwrap`/userns) / AGY live hooks | **PASS** (macOS Seatbelt); **UNTESTED** (Linux sandbox, AGY live hooks) | Linux host sandbox and live AGY session require real target environments |
| T9h | Lock, restart, Stop, install/upgrade/uninstall, manual `allow-edit`, hook-missing errors | **PASS** | `tests/run.sh`, `test_install.py` historical upgrade tests, `test_security.py` hook-missing tests |

## Not covered (manual, needs a live model or Orca)

| Check | How |
| --- | --- |
| First-turn token count and real-model benchmark (`tests/bench_context.py --live`) | **UNTESTED** (no paid model budget authorized; real-model first-turn/cumulative token and cache-hit gates are not signed off). When authorized, run `FML_BENCH_LIVE_AUTHORIZED=1 python3 tests/bench_context.py --live --confirm-paid-run --provider-cmd '<provider CLI printing JSON usage>' --harness <claude\|codex\|agy> --model <id> [--baseline-repo <repo> --baseline-ref <ref>] --out report.json` (defaults: 3 cold + 3 warm rounds per scenario on the `long_cjk` fixture). |
| agy supervisor | Follow the [SessionStart probes](#sessionstart-probes) with live checks of ownership, permissions, skill discovery, wake delivery and watcher recovery. |
| Skill visibility outside the supervisor home | Verify that ordinary client sessions omit the lite skills and the original Firstmate home still resolves its own commands. |
| Real isolated Orca recovery & release scenarios (PR3 4.4 live gate) | **BLOCKED** (local Orca runtime is shared with active supervisor runs and live `worker-start` requires paid model execution, which is unauthorized here). `posttool` fallback remains active conservatively (deduplicating `fml dispatch` links) and state migration is not declared complete until isolated live Orca recovery is verified. |
| Real PR landing, remote hosts, concurrent supervisors on two machines | Out of scope; not claimed |

## Prototype evidence carried forward (history, not re-run)

Local Claude Code 2.1.346 / Orca 1.4.305, 2026-12-12: first-turn input tokens 3,233 (bare), 20,957 (Firstmate AGENTS.md), 4,077 (project PM), 4,501 (global PM); the same paper scenario produced consistent refusals in all rule-bearing groups; a real Claude -> Orca -> Codex worker -> supervisor inbox round trip returned a read-only receipt that Claude correctly refused to treat as acceptance evidence. The raw files live in commit `45f734d` under `workspace/tests/`.
