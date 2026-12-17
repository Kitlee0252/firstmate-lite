# Capability audit

Firstmate baselines in `source.json`, Orca macOS 1.4.305, 2026-12-13.
The unit is the outcome for one supervisor home.
A native operation can still need a local admission check.
`Lite` means local code or skill, `Orca` means native, `Both` means shared responsibility, `Gap` marks a missing option, and `N/A` marks an implementation or service outside this deployment.
The [mapping](MAPPING.md) indexes files for future ports.

## Evidence key

`A` means the numbered section of upstream AGENTS.md, `C` a heading in docs/configuration.md, and upstream script and skill names refer to bin/ and .agents/skills/.
`O` expands to `orca orchestration`.
Each CLI path below is also its evidence command with `--help` appended.
I checked `orca --help`, `orca agent-context` and `orca agent-context --json` (schema v1, 435 commands, 434 with the help flag, excluding the claude-teams passthrough).
`orca skills list` returned 11 guides.
`S` is `orca skills get orchestration` and `S/file` adds `--reference references/file.md`.
`CLI` is `orca skills get orca-cli`, including its `references/automations.md` guide.
The bundle at `/Applications/Orca.app/Contents/Resources` includes skill manifests, plugin READMEs and provider guides.
The installed CLI supplies the matching orchestration guides.
Negative findings below concern the advertised interface only.
Use [TESTS.md](TESTS.md) for observed delivery and harness behavior.

| Capability | Original mechanism | Current mechanism | Verdict | Evidence |
|---|---|---|---|---|
| Contributor practice | CONTRIBUTING.md, Actions | README links contribution rules and full CI for PRs and main pushes | Lite | tests/run.sh |
| Home setup, private overrides | A2, C FM_HOME, fm-bootstrap.sh | `install.sh --home DIR`, `FML_HOME=DIR fml home`, tracked hashes protect edits | Lite | test_install.py |
| Supervisor choice and core | A3-4, harness-adapters | `fml claude`, `fml codex`, `fml agy`, `--dry-run` | Lite | test_fml.py, test_core_size.py, test_session_start.py, [agy probe limits](TESTS.md#sessionstart-probes) |
| Single writer and read-only recovery | fm-session-lock-lib.sh | SessionStart binds kernel start identity and ancestry for Claude, agy and embedded Codex. Shared Codex servers stay read-only. Launchers exit 75 on contention. | Lite | test_session_start.py, test_guard.py Pretool, test_parity.py |
| Startup, persisted modes, bounded memory | session-start-recovery, C Startup memory budget | `fml context` (Tier0: stable core prefs + project index first, dynamic session/supervision/recovery/mode flags last; UTF-8 char-safe truncation; <= 10,000 B own startup payload; explicit `fml migrate --dry-run\|--apply\|--rollback`) | Lite | Fml, Parity, test_memory_migration.py, bench_context.py --offline |
| Keep supervisor out of code and publishing | A1, fm-guard.sh | `fml hook pretool` covers project edits, contract, Git, publishing and steering, `fml allow-edit PATH` is an operator exception; `fml security [--json]` reports `STRICT_UNAVAILABLE` for all harnesses, `fml --strict` exits 2, and shipped hooks report missing `fml`, `python3` or malformed payloads explicitly | Lite | Pretool, test_security.py, [PR4 T9 matrix](TESTS.md#permission-boundary-pr4-t9a-t9h) |
| Identify project and machine | project-management, docs/orca-backend.md Setup | `orca status --json`, `orca repo add --path DIR`, `orca project setups --project ID` and captain.md | Both | CLI, S/placement-and-remote |
| Create or retire project | project-management Add, Create, Remove | `orca project setup-clone --project ID --host local --url URL --destination DIR`, `orca repo hide --repo path:DIR` or `orca project setup-delete --setup ID` with explicit consent | Both | setup-delete removes registration, hide changes view only |
| Scope, delivery default, diagnosis | A7, diagnostic-reasoning | `firstmate-lite/references/dispatch.md` selects scout or ship, mode and evidence per request | Lite | test_parity.py covers remote defaults, conditional modes and yolo off |
| Concrete task profile | A4, fm-dispatch-resolve.sh | `O worker-start --environment local --agent A --model M --effort E --worktree current --spec-file FILE`, optional Dispatch rules | Both | S Recipe, Parity route test, account quota selection excluded |
| Installed harness and authentication | C Worker account pin | `orca agent installed --json`, `orca account list --agent codex`, operator `orca account select --agent codex --account ID` | Orca | account select changes subsequent launches on host |
| Isolated concurrent pins and quota ranking | quota-array-dispatch, fm-quota* | No worker-start account option or quota ranker in schema, explicit selection only | Gap | account list, worker-start options, decision below |
| Required instructions and constraints | A11, fm-brief.sh | `fml brief build\|verify` + `bin/fml_rules.py` exact raw UTF-8 byte-slice rule block enforced on `O worker-start`, `task-create`, `dispatch`, promote, follow-up and scope-change paths; explicit `rules=none` vs fail-closed missing/symlink/duplicate rules | Both | test_rules_closure.py, Parity route and incomplete-ship tests |
| Independent tasks, ordering | A7, fm-backlog-transition-lib.sh | `O run-create --objective GOAL`, `O task-create --spec-file FILE --deps '["task_a"]'`, `O task-list --ready --brief` | Orca | S/coordinator-loop |
| Concurrency control | C Lane capacity, fm-project-capacity-lib.sh | `O coordinator-start --spec TEXT --max-concurrent N` for managed coordinator only | Gap | no aggregate project cap across independent worker-start calls |
| Isolation, base and placement | fm-spawn.sh, docs/orca-backend.md Task shape | `O worker-start --environment local --worktree new-top-level --repo id:ID --name NAME --base-branch BASE --agent A --spec-file FILE` | Orca | S Recipe, CLI worktrees, --on for paired hosts |
| Inspect evidence without interrupting | fm-peek.sh, fm-crew-state.sh | `O worker-show --dispatch D`, `O worker-read --dispatch D --limit 20`, `O brief --dispatch D` | Orca | worker-show observation.agentWait, S Never |
| Mid-task change, interrupts, fan-out | fm-send.sh, fm-task-inbox-lib.sh | `O send --to dispatch:D --subject change --body-file FILE`, optional `--interrupt` or `--to @all` | Orca | S Recipe, S/messaging-and-gates |
| Questions and answers | A8, fm-pending-reply-lib.sh | `O ask --question Q`, `O reply --id MSG --body-file FILE` | Orca | S When Orca wakes you |
| Task blocks and release | A10, fm-captain-hold.sh | `O gate-create --task T --question Q`, `O gate-list --run R`, `O gate-resolve --id G --resolution TEXT` | Orca | gate-create blocks a task, gate-resolve resolves a pending gate |
| Captain holds outside a Run, dated reminders and release | docs/captain-hold-lifecycle.md, fm-captain-hold.sh | `fml hold ID TEXT --until YYYY-MM-DD`, `fml answer ID TEXT --release` and native gate or reply where needed | Both | Parity rehold test, native gate has no date or off-Run target |
| Busy or offline human notes and replies | fm-inbox.sh note, status, receipts | `fml inbox note TEXT`, `fml inbox list`, `fml inbox reply ID TEXT`, `fml inbox receipts`, `fml context` | Lite | O inbox previews recipient mail, Parity capture, literal options and stdin |
| Durable dispatch receipts | A10, fm-record-* | `fml dispatch` writes a `0600` UUIDv4 WAL (`state/intents/<uuidv4>.json`), parses structured Orca `--full --json` receipts and links `data/backlog.md` without mirroring runtime states; `fml recover` reconciles interrupted starts without duplicate dispatch; `fml hook posttool` stays active as deduplicated fallback until live isolated Orca recovery is verified | Lite | `bin/fml_dispatch.py`, `bin/fml_state.py`, test_state_dispatch.py, Parity parallel receipts |
| Context compaction at ~200k tokens | fm-warm-compact-lib.sh (idle-gated, never fired for an Orca primary) | Claude native `CLAUDE_CODE_AUTO_COMPACT_WINDOW=200000` in the home `settings.json` env (plus `fml` export); Codex native `model_auto_compact_token_limit=200000` via `fml codex` launch `-c`, never `~/.codex`; `FML_COMPACT_TOKENS` overrides | Lite | test_install.py, test_fml.py compact tests (Claude Code 2.1.346 and codex-cli 0.177.3 checked) |
| Restart, earlier runs and missed mail | A5, docs/architecture.md Restart-proof | `fml status [--project\|--run] [--json]` (shared scoped query engine with watcher; never consumes mail or adopts unowned external runs; `<= 1024 B` text with errors/intents reserved first), `fml recover`, `O run-current`, `O run-show --id R`, `O inbox --terminal run:R --full` | Both | `bin/fml_state.py`, S/coordinator-loop Several Runs, HomeWatcher, test_state_dispatch.py |
| Wake on completion, failed or waiting worker | A8, fm-watch* | `O check --run R` after a wake, `O worker-show --dispatch D` | Orca | S When Orca wakes you, TESTS live escalation |
| Unowned work and runnable queue | fm-progress-sweep.sh | Watcher checks keyed Open rows, due dates and `O task-list --run R --ready` | Both | HomeWatcher, no synthetic task DB |
| Live worker with verified inactivity (managed only) | fm-wedge*, docs/wedge-alarm.md | `O worker-list --run R` with cursor, `O worker-show --dispatch D --full`, `orca terminal send --terminal HANDLE --enter --text TEXT` to own terminal | Both | HomeWatcher, CLI automation triggers schedule agents or bots |
| Unknown delivery, lost or exited | stuck-crewmate-recovery | `fml recover` (8-row decision table using `FML-Intent` readback + `O request-show --request ID`, treating `absent` as fail-closed `unknown_hold`, `not_sent` via `--retry-request`, `residualResources` as `retain_and_report`), `O worker-stop --dispatch D`, `O worker-start --task T --retry-of D` (guarded for settled state and host/placement match), `blocked` task `--status ready` guard | Both | `bin/fml_dispatch.py`, S/recovery-and-cleanup, test_state_dispatch.py |
| Park or retain a finished agent | fm-park.sh | `O worker-keep-open --dispatch D` or `fml release --dispatch D` (checks `worker-show --full` first, handles `release_pending`, retries `release_unknown` at most 2 times with fresh requests and never `--retry-request`) | Both | `bin/fml_dispatch.py`, S/worker-teardown, test_state_dispatch.py |
| Scout report and authorized promotion | scout-completion, fm-promote.sh | `O send --to dispatch:D --subject promote --body-file FILE` after inventory and base check, new isolated task if scout shared a workspace | Both | S follow-up Task, dispatch.md |
| Validation and finding authority | validation-supervision, ask-user-authority | Same worker owns no-mistakes, `O reply --id MSG --body-file FILE` carries scoped ruling | Both | landing.md, pipeline outcome requires independent evidence |
| Local-only ready and delivered | fm-merge-local.sh | `fml verify ready DIR BASE BRANCH SHA`, then `fml verify landed DIR BASE BRANCH SHA` | Lite | Parity real temporary Git refs, ancestry, dirty and moved-head tests |
| Direct or pipeline GitHub review | ship-landing, fm-pr-merge.sh | `fml verify ready DIR BASE BRANCH SHA URL` uses `gh-axi pr checks N -R OWNER/REPO` and `gh-axi api /repos/OWNER/REPO/pulls/N` | Lite | Parity stubbed checks, gh-axi pr --help, no live merge |
| Approval and standing waiver | A1, A7, fm-merge-authority-lib.sh | `Land DIR BASE BRANCH SHA [URL]` is the single guarded path running live `fml verify ready` (and PreToolUse refuses raw supervisor `git merge`/`gh pr merge`, where upstream states the rule in AGENTS.md). No parser or text classifier reads the captain's words or briefs (`state/captain-log.md` is not written): attended vs away (`state/afk.md`) is the only mechanical distinction; green PRs while away are not refused by the guard, red checks never proceed, local-only landing refuses while away, and explicit approval or `yolo` stays supervisor judgment matching Firstmate | Both | Landing and Parity, away green-PR allow and local-only refusal |
| Review links and changes after handoff | fm-pr-check.sh, fm-pr-poll.sh | `orca reference add URL --worktree path:DIR`, `orca reference find URL`, watcher checks `review=URL@SHA`, `fml verify landed DIR BASE BRANCH SHA URL` | Both | automations watch-pr requires --bot, HomeWatcher review test |
| Preserve unfinished work | fm-teardown.sh | [Retention](../skills/firstmate-lite/references/landing.md#retention-and-release), read-only `fml cleanup --check TASK`, no supervisor removal | Both | test_cleanup.py, test_runtime.py |
| Remember preferences, lessons and work | A6, stow | `/stow`, three-tier `data/` (`captain-core.md`, `projects.md`, `rules.md`, `projects/<slug>/rules.md`, `learnings.md`, `backlog.md`), single-authority over legacy `captain.md`, `fml migrate` | Lite | skills/stow, test_memory_migration.py |
| Recap and fresh status | ahoy, bearings, fm-fleet-snapshot.sh | `/ahoy`, `/bearings`, `/bearings file`, `/bearings lavish` with scoped evidence | Both | skills/ahoy and bearings, CLI run-show |
| Away authority, return and quiet | away-quiet-supervision | `/afk`, `/quiet`, `fml context` plus managed wakes only; while `state/afk.md` exists green PRs pass `fml verify ready` for supervisor reading of verbatim away words, red checks and local-only landing refuse | Both | skills/afk and quiet, Landing away tests |
| Visual review and feedback | lavish-url, process-event-sources | `/lavish-url`, `lavish-axi` and one named receiver, `O ask --question Q` for a hosted round | Both | test_lavish.py, board input is evidence |
| Scheduled/event follow-ups | C Process-event publish once | `orca automations create --name NAME --trigger daily --prompt TEXT --provider claude --workspace path:DIR`, `orca automations runs --id ID` | Orca | CLI references/automations.md, distinct from waking a locked supervisor |
| Updating and upstream review | A12, updatefirstmate | `/update-lite` fast-forwards lite and reinstalls in place, `upstream.py --remote --strict` reviews Firstmate | Lite | test_install.py, test_upstream.py, test_mapping.py |
| Backend-specific adapters and presentation | C Runtime backend, Pi supervision branch, Calm | Orca workspace plus CLI supervisor only | N/A | docs/orca-backend.md, no alternate runtime administration |
| Self-publication and development labs | firstmate-self-repo, CONTRIBUTING | No upstream publishing by this install | N/A | original repository contributor-only controls |
| Persistent deputies and shared fleet | secondmate-provisioning, docs/remote-secondmates.md | `O worker-start --on SERVER --worktree SELECTOR --agent A --spec-file FILE` delegates individual work only | Gap | S/placement-and-remote, no inherited multi-home authority |
| Other forge adapters and attended exceptions | docs/gitlab-merge-watch.md, external-review-forge.md | `orca reference list --worktree path:DIR` for links, hold unverified delivery | Gap | reference list provides links, not proof |
| Public Relay, voice, mail and paid side questions | A14, fm-inbox.sh say/ask, fm-mail.sh | Separate opt-in integrations, no accounts enrolled | Gap | `orca bot connectors` describes bot access only |

## Needs a decision

- Keep explicit worker profiles and operator-selected accounts by default, or port quota ranking, concurrent identity isolation and per-project admission limits if multiple pools must run concurrently.
  Recommend the former until the accounts and capacity policy are specified.
- Retain a single local home with optional paired workers, or provision persistent deputies with cross-home identity, ledger and delegation policy.
  Recommend a single home.
- Keep guarded GitHub and local landing with conservative refusal of missing checks, or add forge-specific evidence and check-waiver policy.
  Recommend holding exceptional merges for attended review.
- Leave public posting, voice, mail ingestion and paid side conversations off, or bind specific channels with separate credentials, retention and spending rules.
  Recommend opt-in per channel.

These choices do not block the local two-supervisor verification.
The hooks cover ordinary tool calls in the trusted home as a mistake guard (`STRICT_UNAVAILABLE` across all harnesses; see `fml security` and [TESTS.md](TESTS.md#permission-boundary-pr4-t9a-t9h)).
They do not sandbox a worker, parse arbitrary programs, prove a natural-language authorization or certify the semantic completeness of a report.
