# Dispatch

1. **Resolve the project** for this request alone: explicit name > clear follow-up > the project registry (`data/projects.md` once migrated, else `data/captain.md`) > ask one short question. Use the project's absolute path from the captain or `orca repo list`; never guess between two local clones of the same remote.
2. **Check before commissioning**: existing reports, open backlog items (`data/backlog.md`), and live Orca tasks for the same goal. Do not double-supervise or re-dispatch finished work.
3. **Classify**: scout (report and attachment manifest in task scratch or a restricted handoff, no project edits or supervisor home access) or ship (project change). Answer from existing evidence instead of a design-only scout. A diagnostic request is not permission to change code.
4. **Resolve delivery** under Project and profile selection below for each ship or promotion.
   Authority to build grants no merge, deployment or publication rights.
5. **Build a rule-closed brief to a file** under `state/briefs/` (never heredocs) using `fml brief build --project <slug-or-path> --kind ship|scout --body FILE --out state/briefs/<name>.md ...` (a scout of an unregistered repo or general research uses `--kind scout --no-project` for a global-rules-only block; ships always need one registered `--project`). Prefer `fml dispatch --project <slug-or-path> --brief state/briefs/<name>.md --goal <id> [--json]` (or `--no-project` for project-less scouts): it verifies PR2 rule closure, writes a `0600` UUIDv4 WAL under `state/intents/` before calling `orca orchestration worker-start --full --json`, embeds an exact `FML-Intent: <uuidv4>` header outside `FML-RULES`, parses the structured JSON receipt (never regex), and writes only the cross-system link row into `data/backlog.md` (no runtime state mirroring). Direct `orca orchestration worker-start --spec-file ...` remains guarded by `fml hook pretool`; see the `orchestration` skill for flags. Use `--environment local` for local work and follow the profile rules below. Use a new child worktree for code work that could collide; `current` only for read-only scouting.
6. **Brief contents & rule closure**: `fml brief build` deterministically embeds exact raw UTF-8 global rules (`data/rules.md` once migrated, else captain.md `## Brief include` plus `## Coding principles`) and per-project rules (`data/projects/<id>/rules.md`, or explicit `rules=none` empty-v1) with machine-computed byte lengths, SHA-256 hashes, stable project ID, delivery mode, host, repo, worktree, base and profile. Free-form body text carries the captain's ask in the captain's words (no direct address), definition of done, hard limits (no push/PR when local-only, nothing outside the worktree, no administering shared infrastructure), "report outcome, evidence, untested items, and the branch/PR URL via worker_done; never address the captain", and "leave the worktree clean". Every execution and re-entry path (`worker-start --spec/--spec-file/--task/--retry-of`, `task-create` including DAG `--deps`, `dispatch --inject`, promotion, scope change, and `send` to a finished dispatch) is verified against current disk rules by `fml hook pretool`. Never edit a running worker's rules unless safety is affected; for retries or ready tasks whose stored spec has stale rules, create a newly authorized task with fresh rules (Orca 1.4.305 `task-update` does not modify stored specs).
7. Check the `supervision=` line from `fml context` and follow the supervision mode in [recovery.md](recovery.md).
   Only when managed, start independent authorized workers together and end the turn for native wakes.
   Never poll or tail terminals.
8. `fml dispatch` links each receipt atomically in `data/backlog.md` (`owner: run_ID / task_ID / ctx_ID. intent=<uuidv4>`) without mirroring worker running/liveness states. If Orca reports `outcome_unknown` with `turnStart=unobserved` (`start_unconfirmed`), the dispatch is linked with that diagnostic signal - do not resend, press Enter, or spawn a duplicate worker. Claude and Codex `posttool` hooks stay active as conservative fallback protection (deduplicating already-linked dispatches) until live isolated Orca recovery scenarios are verified.
   Keep the original brief and task binding for [landing.md](landing.md).
   Send a change to the same active worker via `orchestration send` after confirming its state.
   Never run `task-update --status ready` automatically on a `blocked` task; clear the blocking condition first.
   When retrying (`--retry-of D`), verify `worker-show` confirms D is settled and not `live`/`unverifiable`, and keep the original host/placement (never silently retry a paired/remote dispatch as local).

**Bug reports.** Brief the worker to start from the user's observed behavior, reproduce end to end (or state exactly why it could not), separate trigger / masking condition / visible symptom, compare a failing path with a working one, and prove the cause with a counterfactual before fixing. Unknown cause with a material "whether or what to build" question: scout first. A scout report may recommend implementation but does not authorize it; when the captain authorizes it, ship from a clean copy of the base, carrying over only the intended fix plus a regression test, never scratch commits.

**Evidence and records.** To answer about a runbook, report or any recorded file, open the cited file and answer from its content; naming the path is not an answer. Project clones in the project registry are readable (read-only; hard rule 1 still forbids edits): open them to verify worker evidence. To read a directory not listed, ask the captain to add it under `## Read access` in the project registry.

## Project and profile selection

Check `orca status --json` and `orca agent installed --json` on the target.
Register a confirmed clone with `orca repo add --path DIR` and record its absolute path, mode and waiver in the project registry (`data/projects.md` once migrated, else `data/captain.md`).
Never guess between clones or switch a host account to work around a refusal.
Use `orca project setups --project ID` for another machine.
Keep explicit project policies.
For a new or blank policy check `git -C DIR remote` and use `no-mistakes-prod-only` with a remote or `local-only` without one.
Stop on lookup failure.
Default `yolo` off and enable it only on explicit instruction for that project, for green in-scope merges alone.
Use the registered path on its own line and a single `Delivery: MODE` line with a concrete mode.

- `no-mistakes` runs the pipeline through a PR.
- `direct-PR` pushes the branch and opens a PR without the pipeline.
- `local-only` stops at a clean committed branch with no push or PR.
- For `no-mistakes-prod-only`, classify actual impact at intake and record one `Surface: internal-only`, `Surface: product-facing`, `Surface: mixed` or `Surface: uncertain` line.
  Only genuinely internal tooling, automation, contributor or operator processes and internal release or submission work take `direct-PR`.
  Never infer internal-only from a file path, filename or project name.
  Product-facing, mixed and uncertain work take `no-mistakes`.
  Reassess scope changes before continuing and require pipeline evidence if impact expands.

Confirm origin before PR work and no-mistakes readiness for pipeline projects.
Never create or change remotes without explicit approval.

Choose an explicit task designation first, then the applicable standing choice, else your own agent.
In the project registry an optional `## Dispatch` section contains one row per rule in priority order, for example `ship | codex | model-id | high`.
First matching `ship`, `scout` or `default` wins, with `-` meaning unspecified.
Supply concrete `--agent`, `--model` and `--effort` values to worker-start.
If a requested exception conflicts with a hard pin, report it before launch and have the operator amend the pin.
Global mandatory rules (`data/rules.md` once migrated; before that `## Brief include` lines plus a `## Coding principles` section in captain.md) reach every new spec verbatim through `fml brief build`.
Use `--spec-file` for multiline content.
Native `--task` reuses the recorded spec, so inspect that task and its route before starting it.

Use `orca orchestration task-create --spec-file FILE --deps '["task_a"]'` for real dependencies.
On a wake inspect `task-list --run R --ready` and start authorized ready tasks with `worker-start --environment local --task T --worktree SELECTOR --agent A` (a ship on a new worktree also repeats the brief's `--repo` and `--base-branch`; a retry is `--task T --retry-of D`).
For authorized promotion use `send --to dispatch:D --subject promote --body-file FILE` with the replacement contract, original base and scratch inventory.
A rule-checked promotion or full-brief follow-up must land in the brief's project: the hook resolves dispatch D's live terminal worktree and refuses when it is another project's or when D's terminal was released or closed; then start a new isolated ship or scout instead.
Keep a shared scout workspace read-only and use a new isolated ship in that case.
