---
name: bearings
description: Fresh read-only status snapshot of the captain's work for a firstmate-lite supervisor. Use ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor, when the captain invokes /bearings ($bearings in Codex), asks where things stand, or returns after a break. Never in ordinary coding sessions or dispatched workers.
---

# bearings

Read-only: do not dispatch, steer, answer asks, merge, clean up or edit backlog. Resume in one read.

1. **Gather, bounded.** `fml context`; then Orca for this home's current and recorded open runs only (`orchestration`: `run-current`, then `task-list`, `worker-list`, `gate-list` for that run); `worker-read --dispatch <id> --limit 20` only where evidence is missing. For each reported PR or branch check current state with `gh-axi`/`git`. Count only work you can tie to this home; do not consume other sessions' mail. Say which sources you could not see.
2. **Reconcile** backlog entries against that evidence; inspect dated deferrals and recent Done rows in data/backlog.md, name every mismatch instead of silently fixing it.
3. **Reply with four sections, decisions first, plain outcomes (no task ids, no worker jargon, full PR URLs):**
   1. **Needs your decision**: only what the captain must decide, with a recommendation, the cost of waiting and the blocked work.
   2. **Recently finished**: delivered outcome, report/commit/PR; mark what awaits merge.
   3. **In progress**: working, waiting on an external check, unresponsive, or unverified.
   4. **Next**: queued work, dependencies, recheck dates, and what you could not see. Incomplete coverage is never "all clear".
4. Variants: `/bearings file` also writes `data/status-report-<YYYY-MM-DD>.md` (the only file it may write); `/bearings lavish` renders the same four sections as a page via the `lavish-url` skill.
