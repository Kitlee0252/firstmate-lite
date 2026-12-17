# firstmate-lite

A lightweight [Firstmate](https://github.com/kunchenguid/firstmate) supervisor for Orca.
It delegates coding tasks to Orca workers, tracks open work across sessions and asks before merging.

## Install in this checkout

Use a Unix shell with Git, Python 3.10+, Orca with its CLI, and Claude Code, Codex CLI or Antigravity CLI (agy).
From the checkout root, put the launcher on your PATH so client hooks can find it.

```sh
export PATH="$HOME/.local/bin:$PATH"
./install.sh --home "$PWD" --dry-run
./install.sh --home "$PWD"
fml home
```

Open this folder as a local Orca workspace and run `claude`, `codex --no-daemon` or `agy`.
Review the project instructions and hooks before granting trust.
SessionStart automatically takes the supervisor lock for a verifiable Claude, embedded Codex or agy process.
Plain `codex` works when embedded. Hooks under a shared Codex server stay read-only because the server outlives individual sessions.
Inside macOS Seatbelt, both an embedded Codex session and `fml codex` can run `fml context`, `fml hold`, `fml answer` and `fml inbox reply` without leaving the sandbox.
When process probes are restricted, the guard checks the caller's ancestry through macOS `proc_pidinfo`.
Copying a lock record or setting environment variables cannot put a different session or worker under the live owner PID. If the kernel cannot confirm ownership, the command stays read-only.
A second session stays read-only until restarted after the holder exits.
The launchers `fml claude`, `fml codex` and `fml agy` exit with code 75 on contention.
For agy, review `.agents/hooks.json` and trust the workspace in the CLI. The installer leaves user trust settings alone.
agy injects context at SessionStart, checks commands and native delegation at PreToolUse and checks the watcher at Stop.
Only Claude and Codex hooks automatically record worker starts.
Landing orders use the single-line `Land PROJECT BASE BRANCH SHA [PR_URL]` path, which runs live `fml verify ready` on the exact head and refuses local-only landing while `state/afk.md` exists; whether a captain message (or away words in `state/afk.md`) approves a green PR is supervisor judgment, matching Firstmate (no text classifier reads prompts or briefs).
Supervisor hooks refuse automatic worktree removal, bulk cleanup and force overrides.
Use [the retention checklist](skills/firstmate-lite/references/landing.md#retention-and-release) and `fml cleanup --check TASK` to verify delivery without deleting anything.
A settled or released worker can still leave a workspace that must be retained.
The optional status button uses the checkout containing `orca-plugin/fml-button` and runs `./bin/fml` there.

## Supervision and compatibility

`fml cli` prints the single selected executable.
The selection order is a nonempty `ORCA_CLI_COMMAND`, development `orca-dev`, external Linux `orca-ide`, then `orca`.
Call bare `orca` when it resolves to that path, so the static read grants still apply.
Otherwise `fml context` reports a capability downgrade; use the exact quoted path with spaces intact and expect approvals.
Failure does not select a different build.
Static read permissions remain limited to existing commands and do not automatically extend to custom executables.
Windows is outside the supported launcher platforms.

Check the mode in `fml context` or run `fml status [--project ID|--run ID] [--json]` for a read-only summary of scoped Runs (shared with the home watcher; never consumes mail or adopts unowned external runs; text output stays `<= 1024` UTF-8 bytes with errors and unresolved intents never truncated).
Use `fml dispatch --project ID --brief FILE --goal ID [--json]` for rule-closed dispatch with a `0600` UUIDv4 WAL under `state/intents/`, structured receipt parsing and cross-system `data/backlog.md` links (no runtime state mirroring). Reconcile interrupted dispatches with `fml recover [ID|--all] [--execute]` and release settled workers safely with `fml release --dispatch ID`.
Claude and Codex `posttool` hooks stay active conservatively (deduplicating already-linked dispatches) until real isolated Orca recovery scenarios are verified.
A managed terminal must match the live runtime, writable pane, harness and home.
In external or degraded mode there is no promise of automatic wake-up.
Only dispatch with explicit manual supervision and continue on the next interaction.
Partial coverage or an unknown owner calls for reconciliation.
The watcher checks every 60 seconds and alerts on verified inactivity of at least 600 seconds by default.

New locks bind the kernel process start identity across launcher exec.
A live legacy lock is read-only until restart.
Stop hooks never release it.
Use operator-only `fml lock release` or `--force` only after independently ruling out another writer.
For rollback, stop the session, back up private files, verify the owner has exited, reinstall the previous revision and check the managed-file warnings before restarting. No separate layout migration or privileged helper is installed.
If you ran `fml migrate --apply`, roll back the data layout with `fml migrate --rollback` (pass `--backup DIR` for a specific snapshot; refuses to overwrite post-migration edits unless `--force` is given). The same `--dry-run`, `--apply` and `--rollback` workflow supports `--backlog` (`fml migrate --backlog --dry-run|--apply|--rollback`) to strip legacy `auto-recorded` mirror boilerplate from `data/backlog.md` while keeping all Run/Task/Dispatch/review/held links intact.
Preserve worktrees, reports and all Orca execution state.

## Threat model and permission boundary

Ordinary mode is a trusted-user mistake guard (model instructions + project hooks + `bin/fml-guard.py`), not a security sandbox against a hostile agent.
Run `fml security [--json]` to inspect the current per-harness boundary.
All four harnesses (`claude`, `codex`, `agy`, `gemini`) currently report `STRICT_UNAVAILABLE`; `fml --strict` exits with code 2 and never silently degrades to ordinary mode.
Same-owner `chmod` is never counted as isolation, and shell-write checks stay enabled in `bin/fml-guard.py` until an OS/harness boundary passes every negative test in [TESTS.md](docs/TESTS.md#permission-boundary-pr4-t9a-t9h).
Shipped hooks report a missing `fml`, missing `python3` or malformed hook payload explicitly instead of swallowing the failure silently.

## Home layout, three-tier memory and rule closure

The installer copies templates from `home/` and links project skills to `skills/`.
Git ignores the installed copies, client settings, skill links, local grants, `.fml-managed` and private `data/`, `state/` and `config/`.
Keep personal preferences and project registrations in `data/` and back up private files separately.
Startup (`fml context`) loads Tier0 only — stable core preferences and the project index first, followed by dynamic session, supervision, recovery and mode flags — keeping the own startup payload within 10,000 UTF-8 bytes without splitting multi-byte characters or dumping full backlog/learnings into startup.

- **Tier0 (startup)**: `data/captain-core.md` (core preferences) and `data/projects.md` (project index, dispatch defaults, read access). Legacy single-file `data/captain.md` remains readable as fallback until migrated; once a Tier0/Tier1 target file exists it is the single authority (no dual writes).
- **Tier1 (on-demand & injected into briefs)**: `data/rules.md` (global mandatory rules), `data/projects/<slug>/rules.md` (per-project mandatory rules; opt out only with an explicit `rules=none` column), and `data/learnings.md` (loaded on demand, never injected at startup).
- **Tier2 (recovery & active work)**: `data/backlog.md` (summarized as flags at startup; opened when `recovery_required` is set) and `state/afk.md` (read in full before acting when active).
- **Rule closure**: `fml brief build --project <slug-or-path> --kind ship|scout --body FILE --out state/briefs/NAME.md` embeds exact raw UTF-8 byte slices of global and project rules; `fml brief verify --file FILE` and `fml hook pretool` enforce that block across `worker-start`, `task-create`, `dispatch`, promote, follow-up and scope-change paths.
- **Explicit migration**: run `fml migrate --dry-run` to inspect planned splits, hashes and conflicts, `fml migrate --apply` to migrate via private backup + staging + atomic switch (keeping the original `data/captain.md` intact), and `fml migrate --rollback` to restore. `fml migrate --apply` and `--rollback` are operator-only and refused inside supervisor PreToolUse hooks.
- **Orca guides**: load `orca skills get orchestration` / `orca-cli` compact guides once per session, fetch `--reference` sections on demand, and reload after an Orca upgrade, executable change, compaction or restart.

After moving the checkout, repeat the install to refresh the launcher link.

`fml` checks `FML_HOME` first, then its own checkout if both `.fml-managed` and `AGENTS.md` exist, then `~/home/projects/firstmate-lite`.
For a separate home, export `FML_HOME` as an absolute path and run `./install.sh` with that environment.
Use the same environment when launching and uninstalling.

Run `tests/run.sh` for offline checks including plugin tests when Node.js is available.
See the [中文使用说明](docs/README.md), [maintenance guide](docs/MAINTENANCE.md) and [MIT license](LICENSE).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for tests, no-mistakes submissions and upstream ports.
[GitHub Actions CI](.github/workflows/ci.yml) runs the full suite on pull requests and pushes to main.
