# Firstmate -> firstmate-lite mapping

Local and public Firstmate baselines live in `source.json`. Status vocabulary:

- **kept**: the capability survives in firstmate-lite (usually thinner). The lite equivalent is named.
- **orca**: Orca provides it natively (dispatch, worktrees, receipts, wake-ups, ask/reply, agent launch). Lite relies on the `orchestration` and `orca-cli` skills instead of re-implementing it.
- **dropped**: deliberately not carried over, with the reason.

`skills/update-lite/scripts/upstream.py` parses the tables below (the first cell's backticked keys; `*` globs and directory prefixes allowed, longest key wins; `AGENTS.md#N` keys are sections). Keep the first column exact. A path that matches no row is reported UNMAPPED, so add a row when upstream grows something new. `tests/test_mapping.py` fails if any file in the Firstmate checkout at the baseline is unmapped.

See [PARITY.md](PARITY.md) for per-capability evidence, open decisions and scope limits.

## 1. AGENTS.md sections

| Upstream | Status | firstmate-lite equivalent and reason |
| --- | --- | --- |
| `AGENTS.md#0` | kept | `home/AGENTS.md` header: captain address (chat only), worker exception. |
| `AGENTS.md#1` | kept | `home/AGENTS.md` Hard rules 1-6. Dropped inside it: firstmate-self-repo publication role gate, co-author trailer and tool-preference prose (the captain's global config owns tool choices). |
| `AGENTS.md#2` | kept | Home layout shrinks to `data/` (three-tier private files: Tier0 `captain-core.md` + `projects.md`, Tier1 `rules.md` + `projects/<slug>/rules.md` + `learnings.md`, Tier2 `backlog.md`; legacy `captain.md` readable until `fml migrate`) + `state/` (lock, mode, briefs, migration backups). `config/`, `projects/` clones, `.no-mistakes/` are not needed: Orca holds repos and worktrees. |
| `AGENTS.md#3` | kept | `fml context` (Tier0 stable-prefix bounded startup <= 10,000 B own payload) + per-home session lock (`bin/fml`, `bin/fml_memory.py`). The multi-component digest, deferred network checks and bootstrap are dropped. |
| `AGENTS.md#4` | kept | `skills/firstmate-lite/references/dispatch.md` and `bin/fml-guard.py` apply optional concrete profile rules to native worker-start. See PARITY.md for quota and account boundaries. |
| `AGENTS.md#5` | kept | `skills/firstmate-lite/references/recovery.md`, `bin/fml_state.py` (`fml status`), `bin/fml_dispatch.py` (`fml recover`). Durable cross-system links and UUIDv4 WAL intents over chat memory; reconciliation uses Orca's run/task/worker/request queries. |
| `AGENTS.md#6` | kept | Memory section of `home/AGENTS.md` plus single-authority `data/projects.md` (or legacy `data/captain.md`). Project registration uses Orca with `references/dispatch.md`. Persistent deputies need a design decision. |
| `AGENTS.md#7` | kept | Intake, scout/ship, delivery modes in `home/AGENTS.md`; detail in `references/dispatch.md` and `references/landing.md`. Capacity gates, secondmate routing and spawn flag plumbing are dropped. |
| `AGENTS.md#8` | kept | Managed Orca terminals wake on results, questions and escalations. `bin/fml-guard.py` adds silence, backlog, note and review triggers. |
| `AGENTS.md#9` | kept | "Talking to the captain" block of `home/AGENTS.md`. The long jargon-translation table is condensed to the one rule. |
| `AGENTS.md#10` | kept | `data/backlog.md` (cross-system links and commitments only, plus `fml migrate --backlog`), structured `fml dispatch` WAL receipts (`bin/fml_dispatch.py`), keyed holds and dated rechecks via `bin/fml-guard.py` and `bin/fml_state.py`. Native gates block Orca tasks. |
| `AGENTS.md#11` | kept | `references/dispatch.md`, `bin/fml_rules.py` and `fml brief build\|verify`: exact UTF-8 byte-slice rule block enforced on every execution and re-entry path. Herdr lab variants and DoD libs are dropped; Orca's `--spec-file` carries the brief. |
| `AGENTS.md#12` | kept | `skills/update-lite`. No fleet/secondmate restart machinery. |
| `AGENTS.md#13` | dropped | Replaced by command skills' own descriptions (trigger index not needed with ~8 skills). |
| `AGENTS.md#14` | dropped | Relay (public X loop) is out of scope. |
| `AGENTS.md#precedence` | kept | Last sentence of `home/AGENTS.md` Commands section. |
| `AGENTS.md#maintaining` | dropped | Replaced by `docs/MAINTENANCE.md`. |
| `CLAUDE.md` | kept | `home/CLAUDE.md` (`@AGENTS.md`). |

## 2. Skills (`.agents/skills`, 30 directories)

| Upstream | Status | firstmate-lite equivalent and reason |
| --- | --- | --- |
| `.agents/skills/afk` | kept | `skills/afk`: contract in `state/afk.md`; away supervision requires managed mode. |
| `.agents/skills/agent-skill-trigger-index` | dropped | Index maintenance only; the lite skill set is small. |
| `.agents/skills/ahoy` | kept | `skills/ahoy`. |
| `.agents/skills/ask-user-authority` | kept | Folded into `references/landing.md` (worker never answers its own finding; supervisor decides unambiguous ones). |
| `.agents/skills/away-quiet-supervision` | kept | Folded into `skills/afk` and `skills/quiet` (no daemon, no injection protocol). |
| `.agents/skills/bearings` | kept | `skills/bearings` (four sections, read-only). Fleet-board build and contribution follow-up are dropped; `lavish` variant reuses `lavish-url`. |
| `.agents/skills/bootstrap-diagnostics` | dropped | No bootstrap machinery; `install.sh` and `fml` print their own diagnostics. |
| `.agents/skills/captain-hold-lifecycle` | kept | `bin/fml` hold and answer update the backlog independently of worker teardown. See references/landing.md. |
| `.agents/skills/diagnostic-reasoning` | kept | One paragraph in `references/dispatch.md` (bug-report briefing). |
| `.agents/skills/firstmate-calm` | dropped | Calm-mode feasibility experiment; not a supported surface. |
| `.agents/skills/firstmate-codexapp` | orca | Orca owns visible worker chats and terminals. |
| `.agents/skills/firstmate-coding-guidelines` | dropped | Governs edits to Firstmate's own tracked repo; lite's own rules are in `docs/MAINTENANCE.md`. |
| `.agents/skills/firstmate-orca` | orca | The `orchestration` and `orca-cli` skills, version-matched by Orca itself. |
| `.agents/skills/firstmate-self-repo` | dropped | Publication-role gate for contributing to Firstmate upstream; not applicable. |
| `.agents/skills/fmx-respond` | dropped | Relay public loop. |
| `.agents/skills/harness-adapters` | orca | Orca launches, interrupts and resumes agents. Supervisor harness choice is `fml <harness>`. |
| `.agents/skills/lavish-url` | kept | `skills/lavish-url` (local snapshot builder + `lavish-axi`). No procevent listener. |
| `.agents/skills/operational-home-layout` | dropped | The lite layout fits in `docs/README.md`. |
| `.agents/skills/process-event-sources` | orca | `orca automations create` for scheduled and connected events. Local supervisor reminders use the home watcher. |
| `.agents/skills/project-management` | kept | `skills/firstmate-lite/references/dispatch.md` plus `home/data.example/captain.md` and `bin/fml-guard.py` for remote defaults, conditional delivery and opt-in yolo. |
| `.agents/skills/quiet` | kept | `skills/quiet`. |
| `.agents/skills/quota-array-dispatch` | dropped | Quota-ranked agent routing; the captain names agents. |
| `.agents/skills/scout-completion` | kept | Scout/promotion paragraph in `references/dispatch.md`. |
| `.agents/skills/secondmate-provisioning` | dropped | Single supervisor by design. |
| `.agents/skills/session-start-recovery` | kept | `references/recovery.md` plus `fml context`. |
| `.agents/skills/ship-landing` | kept | `bin/fml` verify and `bin/fml-guard.py` guard landing orders. See references/landing.md. |
| `.agents/skills/stow` | kept | `skills/stow` (three-tier memory routing across `captain-core.md`, `projects.md`, `rules.md`, `projects/<slug>/rules.md`, `learnings.md`, `backlog.md`; Tier0 budget check without truncating mandatory rules). |
| `.agents/skills/stuck-crewmate-recovery` | kept | `references/recovery.md` (lost/exited workers via `worker-show`, `send`). |
| `.agents/skills/updatefirstmate` | kept | `skills/update-lite` for in-place fast-forward, explicit home install and separate public port review. |
| `.agents/skills/validation-supervision` | kept | Folded into `references/landing.md` (validation lives in the worker's no-mistakes run; no duplicate review). |
| `skills/stow` | kept | Public installer-facing stow = `skills/stow`. |

## 3. Scripts, docs, hooks, tests

| Upstream | Status | firstmate-lite equivalent and reason |
| --- | --- | --- |
| `bin/fm-session-start.sh`, `bin/fm-session-lock-lib.sh`, `bin/fm-lock*`, `bin/fm-lease*`, `bin/fm-primary-*` | kept | `bin/fml` (`context`, one session lock per home). Survives because Orca has no supervisor-session mutex. `fml context` prints a `SESSION:` line (holds the lock / READ-ONLY); the PreToolUse guard (`fml hook pretool`) refuses dispatch, steering, landing and cleanup commands in any session whose process tree does not hold the lock. |
| `bin/fm-inbox.sh` | kept | `bin/fml` inbox notes and receipts with option-safe literal and stdin replies. |
| `bin/fm-mail*` | dropped | No connected mail source. |
| `bin/fm-dispatch-resolve.sh`, `bin/fm-promote.sh` | kept | `skills/firstmate-lite/references/dispatch.md` and `bin/fml-guard.py` with native worker-start and send, excluding account ranking. |
| `bin/fm-spawn.sh`, `bin/fm-brief*`, `bin/fm-harness.sh`, `bin/fm-send.sh`, `bin/fm-control*`, `bin/fm-peek.sh`, `bin/fm-branch-*`, `bin/fm-task-inbox-lib.sh`, `bin/fm-pending-reply-lib.sh`, `bin/fm-park.sh` | orca | `orchestration worker-start/send/reply/worker-read`. |
| `bin/fm-backend*`, `bin/backends/*`, `bin/fm-tmux-lib.sh`, `bin/fm-herdr*`, `bin/fm-hc-*`, `bin/fm-t3*`, `bin/fm-cortex*`, `bin/fm-rex*`, `bin/fm-osc7501.sh` | dropped | Orca is the only execution backend. |
| `bin/fm-watch*`, `bin/fm-wake-*`, `bin/fm-supervis*`, `bin/fm-turnend-*`, `bin/fm-claude-stop-autoarm.sh`, `bin/fm-codex-stop-park.sh`, `bin/fm-busy-*`, `bin/fm-classify-lib.sh`, `bin/fm-check-*`, `bin/fm-extension*`, `bin/fm-procevent*`, `bin/fm-agy-rewake.sh`, `bin/fm-timing-lib.sh`, `bin/fm-timeout-lib.sh`, `bin/fm-lane-vitals-lib.sh`, `bin/fm-supervisor-target-lib.sh` | orca | Native result, question and escalation wakes. The lite home watcher covers additional triggers listed in PARITY.md. |
| `bin/fm-warm-compact-lib.sh` | kept | Idle-gated warm compaction never fired for an Orca primary (no target discovery, no busy state). Lite uses native auto-compaction at 200k via `bin/fml` and `home/.claude/settings.json`: Claude env `CLAUDE_CODE_AUTO_COMPACT_WINDOW` in the home `settings.json` and exported by `fml`; Codex `-c model_auto_compact_token_limit=200000` added by `fml codex`. Override with `FML_COMPACT_TOKENS`. |
| `bin/fm-wedge*` | kept | `bin/fml-guard.py` watch checks current and recorded open runs, follows worker-list cursors and alerts on elapsed silence. See PARITY.md for other triggers. |
| `bin/fm-pr-*`, `bin/fm-merge-*`, `bin/fm-teardown.sh`, `bin/fm-landed-lib.sh`, `bin/fm-push-transition-lib.sh`, `bin/fm-ff-lib.sh`, `bin/fm-review-*`, `bin/fm-forge-detect.sh`, `bin/fm-git-*`, `bin/fm-external-review-lib.sh`, `bin/fm-ci-budget-warn.sh`, `bin/fm-gate-refuse-lib.sh`, `bin/fm-tangle-lib.sh` | kept | `bin/fml` verify checks GitHub identity, head and checks or clean local fast-forward readiness. The worker executes the pinned action. See references/landing.md. |
| `bin/fm-tasks-axi*`, `bin/fm-captain-hold.sh`, `bin/fm-decision-hold.sh`, `bin/fm-backlog-transition-lib.sh`, `bin/fm-hold-reason-lib.sh`, `bin/fm-transition-lib.sh`, `bin/fm-record-*`, `bin/fm-marker-lib.sh`, `bin/fm-line-cap-lib.sh`, `bin/fm-ask-freshness.sh` | kept | `bin/fml_state.py`, `bin/fml_dispatch.py` and `bin/fml-guard.py` write cross-system backlog links, `0600` UUIDv4 WAL receipts, dated holds and explicit `fml migrate --backlog`. Semantic freshness and completion review remain supervisor judgments. |
| `bin/fm-progress-sweep.sh` | kept | `bin/fml-guard.py` alerts on unowned keyed items and ready Orca tasks. |
| `bin/fm-crew-state.sh`, `bin/fm-fleet-*`, `bin/fm-capacity.sh`, `bin/fm-project-*`, `bin/fm-inactive-reconcile.sh`, `bin/fm-home-summary-refresh.sh`, `bin/fm-bearings-snapshot.sh` | orca | `orca orchestration run-show --id R` and task-list, worker-list, gate-list. No cross-home ledger or machine-wide cap. |
| `bin/fm-afk-*`, `bin/fm-supervise-daemon.sh`, `bin/fm-operational-input.sh` | kept | `skills/afk` contract file; daemon, injection prefix and busy-guard dropped. |
| `bin/fm-bearings-board.sh`, `bin/fm-contributions*` | dropped | Fleet board and upstream-contribution follow-up; `/bearings lavish` can render a plain page. |
| `bin/fm-lavish-url*`, `bin/fm-procevent-lavish.sh` | kept | `skills/lavish-url/scripts/*` (HTML builder derived from `fm-lavish-url.py`, MIT). |
| `bin/fm-update.sh`, `bin/fm-tool-update-check.sh` | kept | `skills/update-lite` + `install.sh`. |
| `bin/fm-stow-*`, `bin/fm-startup-memory-budget*`, `bin/fm-startup-growth-check.sh` | kept | `bin/fml_memory.py` enforces Tier0 UTF-8 char-safe startup bounds and lossless `fml migrate`; `tests/measure.py`, `tests/test_core_size.py` and `tests/bench_context.py --offline` enforce the <= 10,000 B own startup payload gate without ever truncating mandatory rules. |
| `bin/fm-quota*`, `bin/fm-*-quota*`, `bin/fm-account-*`, `bin/fm-claude-account*`, `bin/fm-worker-account-lib.sh`, `bin/fm-pipeline-spend.sh`, `bin/fm-usage-warner.sh`, `bin/fm-credential-*`, `bin/fm-vendor-auth-probe.sh`, `bin/fm-approval-failover.sh` | dropped | Quota-ranked routing and account pins; the captain names agents, Orca authenticates them. |
| `bin/fm-secondmate-*`, `bin/fm-remote-*`, `bin/fm-backlog-handoff.sh`, `bin/fm-backlog-receive.sh`, `bin/fm-home-seed.sh`, `bin/fm-config-*`, `bin/fm-lab-home.sh`, `bin/fm-live-lab.sh`, `bin/fm-parent-channel-lib.sh`, `bin/fm-primary-scope-lib.sh`, `bin/fm-host-mirror.sh`, `bin/fm-on.sh`, `bin/fm-role*`, `bin/fm-ensure-agents-md.sh` | dropped | Secondmates, remote homes and Firstmate-repo role gates. |
| `bin/fm-x-*`, `bin/fm-public-followup*`, `bin/fm_voice*`, `bin/fm-voice-*` | dropped | Relay and voice relay. |
| `bin/fm-bootstrap.sh`, `bin/fm-install-*`, `bin/fm-startup-network.sh`, `bin/fm-sessionstart-*`, `bin/fm-env-lib.sh`, `bin/fm-lint*`, `bin/fm-test-*`, `bin/fm-hc-ci-cleanup.sh`, `bin/fm-herdr-*`, `bin/fm-jev-*`, `bin/fm-doc-audience-check.sh` | dropped | Environment bootstrap, CI and lab tooling for Firstmate itself. |
| `bin/fm-arm-*`, `bin/fm-cd-*`, `bin/fm-guard.sh`, `bin/fm-subagent-*`, `bin/fm-hook-host-lib.sh`, `bin/fm-claude-trust.sh`, `bin/fm-kimi-*`, `bin/fm-agy-trust.sh` | dropped | Original hook plumbing. The lite guard and installed hooks are mapped below. |
| `bin/fm-dod-lib.sh`, `bin/fm-brief-heading-lib.sh`, `bin/fm-doc-*` | dropped | Brief scaffold libraries (Orca `--spec-file` replaces them). |
| `bin/fm-*-lib.sh`, `bin/fm-*-process-lib.sh`, `bin/fm-agent-process-lib.sh`, `bin/fm-procinfo.py`, `bin/fm-*-harness*`, `bin/fm-*-exec.sh`, `bin/fm-*-config.sh`, `bin/fm-*-hook.sh`, `bin/fm-*-mod.sh`, `bin/fm-*-plugin.sh`, `bin/fm-cursor-*`, `bin/fm-gemini-*`, `bin/fm-polytoken-*`, `bin/fm-omp-*`, `bin/fm-hermes-*`, `bin/fm-abacusai-*`, `bin/fm-devin-*`, `bin/fm-composer-lib.sh`, `bin/fm-exclude-tools-lib.sh` | dropped | Per-harness adapter libraries; Orca launches agents. |
| `bin/fm-trace-context-lib.sh`, `bin/fm-*-lib.py`, `bin/fm-t3-*`, `bin/fm-t3code-*`, `bin/fm-path-lib.sh`, `bin/fm-project-origin-lib.sh`, `bin/fm-nm-run-lib.sh`, `bin/fm-merge-outcome-lib.sh`, `bin/fm-merge-authority-lib.sh`, `bin/fm-lint-workflows.sh`, `bin/fm-mail-check.sh` | dropped | Internal helpers of dropped components. |
| `bin/fm-commandcode-mod.ts` | dropped | Adapter for a different harness. |
| `.agents/hooks.json`, `bin/fm-sessionstart-agy.sh`, `bin/fm-agy-process-lib.sh` | kept | `home/.agents/hooks.json` calls `bin/fml` for SessionStart, PreToolUse and Stop. `bin/fml-guard.py` recognizes agy and antigravity, verifies Linux sandbox init argv[0], injects context via `injectSteps` and returns JSON denials on stdout with exit 0. Workspace trust stays with the operator. |
| `.claude/settings.json`, `.codex/hooks.json` | kept | `home/.claude/settings.json` and `home/.codex/hooks.json` (installed into the home): SessionStart, PreToolUse, PostToolUse and Stop hooks that all call `fml hook <event>` (`bin/fml-guard.py`). Same contract as Firstmate's: payload JSON on stdin, deny is exit 2 plus the reason on stderr and empty stdout, malformed payload fails open with an explicit stderr warning. Codex 0.177.3 fired these events after folder and hook trust. Its Bash and apply_patch payloads use `tool_input.command`, and Bash returns a string in `tool_response`. `UserPromptSubmit` / `state/captain-log.md` was retired to match Firstmate's no-text-parsing approval model. |
| `bin/fm-cd-pretool-check.sh`, `bin/fm-arm-pretool-check.sh`, `bin/fm-git-push-guard.sh`, `bin/fm-guard.sh`, `bin/fm-subagent-pretool-check.sh`, `bin/fm-stow-guard.sh` | kept | `bin/fml-guard.py` `hook pretool`: the supervisor's deny rules (project edits, state-changing git/gh, publish, lockless dispatch, unlanded teardown, `Land ...` order verification and away local-only refusal). The agy adapter denies native subagent creation and invocation. Firstmate watcher arming is dropped. |
| `docs/supervision-protocols/*` | orca | See the supervision modes in references/recovery.md. |
| `docs/configuration.md` | kept | Home layout and per-file schemas condensed into `docs/README.md` and `home/data.example/`, excluding multi-account quota configuration. |
| `tests/*` | dropped | Firstmate's own suite; lite has `tests/run.sh`. |

## 4. Not mapped on purpose

Lite adapts upstream contributor and CI practices in `CONTRIBUTING.md` and `.github/workflows/ci.yml` with `tests/run.sh`.
Firstmate `docs/*` other than the two entries above, `README.md`, `VISION.md`, `CONTRIBUTING.md`, `.github/`, `.no-mistakes.yaml` describe Firstmate itself; they are outside the watched paths in `source.json`.

## 5. Deterministic guarantees: enforced by / remaining judgment

The captain's rule: a step that must always happen is enforced by code, never by the model remembering. "Enforced by" names the mechanism; Firstmate's equivalent is in the last column. C means Claude, X means embedded Codex (use `--no-daemon`), and A means Antigravity CLI (agy). All three need trusted project hooks. A covers SessionStart, command and delegation PreToolUse checks and Stop. Gemini CLI has launcher guarantees only. See [probe limits](TESTS.md#sessionstart-probes).

| Guarantee | Enforced by (code) | Remaining judgment | Firstmate original |
| --- | --- | --- | --- |
| Stall wake for a live but silent worker; survives restart | Managed launch, SessionStart and Stop serialize watcher startup and verify both process identities (test_guard.py). | What to do on the wake (declared long wait vs steer). | `fm-watch*`, `fm-claude-stop-autoarm.sh` (arm watcher on Stop) |
| Context loaded at session start | SessionStart runs `fml context --hook` (C, X) or `fml hook sessionstart --agy` (A). `bin/fml_memory.py` puts stable Tier0 prefs and project index before dynamic session/supervision/recovery/mode flags, uses UTF-8 char-safe truncation, and keeps own startup payload <= 10,000 B. Unreadable backlog emits `recovery_required=unknown`. `home/.codex/rules/fml.rules` allows standalone read-only Orca queries. | Run `fml context` if injection is missing; read `data/backlog.md`, `state/afk.md` or Tier1 files on demand when flagged. | `fm-sessionstart-run.sh` |
| One supervisor per home. A second session stays read-only. | SessionStart claims before context for C, X and A. A follows a verified Linux sandbox init to its direct agy parent. Shared Codex app-server hooks cannot identify a session PID and stay read-only. Use `codex --no-daemon` or `fml codex`. Launchers exit 75 on contention. Context, protected record writes and PreToolUse verify the live owner in the caller's ancestry. If Seatbelt restricts `ps` or signal probes, the Codex fallback uses `proc_pidinfo` to check kernel parent links and process start time. Environment variables grant no authority. A dead or reused PID is reclaimable. Legacy live and unknown owners stay read-only. | Gemini requires the launcher. A shared Codex PID would authorize every thread, as reproduced with the original lock script. | `fm-session-lock-lib.sh`, `fm-lock*` |
| Supervisor never edits a project or its own contract | PreToolUse denies Edit/Write/MultiEdit/NotebookEdit/apply_patch (C, X) outside `data/`, `state/` and temp, and shell writes (C, X, A) such as `sed -i`, redirects, `rm`/`cp`/`mv` into project clones or the home contract. The only exception is the captain's own `fml allow-edit <path>` (`!` prefix); the supervisor cannot run it. `fml security [--json]` reports `STRICT_UNAVAILABLE` for all harnesses, `fml --strict` refuses with exit 2, and shipped hooks report missing `fml`/`python3` or malformed payloads explicitly instead of swallowing failure. Live C Edit and X apply_patch on AGENTS.md refused; macOS `codex sandbox -P` canary evidence recorded in `TESTS.md`. | Ordinary mode is a mistake guard, not a hostile-agent sandbox; whether to offer a worker; reads are unrestricted. | `fm-cd-pretool-check.sh`, `.claude/settings.json` deny rules |
| No state-changing git/gh or publish by the supervisor | PreToolUse denies `git commit/push/merge/rebase/reset/checkout/...`, `gh pr merge/create/...`, `npm publish`; read forms (`status`, `log`, `branch --list`, `worktree list`) pass; `git pull --ff-only` only on the lite checkout (`/update-lite`). X blocked branch creation live. | Whether the captain's request is a merge approval. | `fm-git-push-guard.sh`, `fm-guard.sh` |
| Landing requires authority and current evidence | `fml hook pretool` checks a single-line `Land PROJECT BASE BRANCH SHA [PR_URL]` order with live `fml verify ready` (green checks at exact head) and refuses local-only landing while `state/afk.md` exists; PreToolUse also refuses raw supervisor `git merge`/`gh pr merge` (where Firstmate states it in AGENTS.md). | No parser or text classifier reads prompts or briefs (`state/captain-log.md` is not written). Explicit approval, reading away words in `state/afk.md`, and `yolo` stay supervisor judgment (matching Firstmate). Workers must recheck immediately before acting. | fm-merge-local.sh, fm-pr-merge.sh, fm-merge-authority-lib.sh |
| Dispatches are recorded in the backlog | `fml dispatch` (`bin/fml_dispatch.py`) writes a `0600` UUIDv4 WAL (`state/intents/`) before calling Orca, parses structured `--full --json` receipts and atomically links `data/backlog.md` without mirroring runtime state; `fml recover` reconciles interrupted starts; `posttool` fallback stays active conservatively (deduplicating already-linked dispatches) until live isolated Orca recovery is verified. | Reconcile `fml recover` when an interrupted start leaves an unresolved intent; fill in completion and move to Done. | AGENTS.md "record the item" (manual) |
| Never discard unlanded work | Hook refuses worktree removal and bulk cleanup. `fml release` checks `worker-show --full` first and never replays `--retry-request` on `release_unknown`. [Read-only candidate evidence](../skills/firstmate-lite/references/landing.md#optional-delivery-check) is independent of release. | No proven atomic reservation. Retain all workspaces. | fm-teardown.sh |
| Never end blind | `fml context` and `fml status [--project\|--run] [--json]` (`bin/fml_state.py`, shared with watcher) report supervision mode, unresolved WAL intents and scoped coverage (`<= 1024 B` text with errors/intents reserved first). | Follow recovery.md for manual continuation. | fm-turnend-guard.sh |
| Worker brief | `bin/fml_rules.py` (`fml brief build\|verify`) and `fml hook pretool` verify exact raw UTF-8 byte-slice rule blocks (global + project rules, SHA-256 and byte length, fail-closed missing rules vs explicit `rules=none`) across `worker-start` (`--spec`/`--spec-file`/`--task`/`--retry-of`), `task-create` (including DAG `--deps`), `dispatch` (including `--inject`), promote, follow-up and scope-change paths; live steering stays unblocked. | Task intent, task-specific constraints and bespoke exceptions still need supervisor review. | fm-brief* |
| Worker answers never reach the captain raw; outcome-first reporting | Not enforceable. | Talking-to-the-captain block. | AGENTS.md rules |
