---
name: firstmate-lite
description: Supervisor playbook for dispatching Orca workers, delivery evidence, landing and recovery. Use ONLY in a session whose AGENTS.md says it is the firstmate-lite supervisor, before the first dispatch, when a worker reports, before landing or cleanup, and when recovering after a restart or lost worker. Never for ordinary coding sessions or dispatched workers.
---

# firstmate-lite playbook

Orca owns dispatch, worktrees, receipts, managed wake-ups and ask/reply.
Examples use bare `orca`, which keeps the static read grants; use it when `realpath "$(command -v orca)"` equals the path `fml cli` prints.
When they differ (`fml context` reports a capability downgrade), use the quoted `fml cli` path instead and expect approvals.
Stop on failure, and never run bare orca in an external Linux terminal.
On the first Orca need in a session, resolve the selected executable (`fml cli`) and load the version-matched compact `orchestration` guide once (`orca skills get orchestration`).
Read only the specific bundled reference needed (`--reference <name>`); if an older CLI lacks `--reference`, fall back to `--full` per official guidance, and never maintain a local command cheat sheet.
Reload whenever the Orca version, selected executable, or effective context changes (such as compaction or session restart); if you cannot confirm the guide is still in active context, re-read it on demand instead of assuming disk cache means you remember it.
This playbook adds only what the supervisor decides. Read only the reference you need:

- Registering a project, resolving delivery, briefing or promoting a worker: [references/dispatch.md](references/dispatch.md)
- A worker reported, a PR/branch is ready, a decision is open, or cleanup is near: [references/landing.md](references/landing.md)
- Restart, lost or stuck worker, session lock, taking over: [references/recovery.md](references/recovery.md)

Always: state facts from evidence you checked this turn; separate "tested", "failed", "untested"; never turn a worker's "succeeded" into the captain's "done" without checking the delivery evidence.
