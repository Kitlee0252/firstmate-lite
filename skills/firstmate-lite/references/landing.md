# Reports, decisions, landing

**A worker reports** (`worker_done`, ask, escalation): read it as evidence. A `succeeded` can simply mean the tests were run and failed. Check before telling the captain:
- the requested outcome matches the diff; list what was tested, failed and not tested;
- commit SHA, branch/PR target, current HEAD, required checks (use `gh-axi`); new commits invalidate older results; report "not run", "pending", "passed on an older SHA" separately;
- PR created, checks green, merged and deployed are four different facts.

## Decisions

Use `orca orchestration gate-create --task T --question TEXT` to block an Orca task.
For a captain call run `fml hold ID "question, options, recommendation and owner"`, reusing the work id or a separate id for a scout finding.
Use `--until YYYY-MM-DD` only for a real deferral.
On the exact answer use `fml answer ID "words"` for a concluded question or add `--release` when work remains.
Check that the original ask received its `reply` or the gate its `gate-resolve --id G --resolution TEXT` and confirm progress.
Record each outstanding call before marking a report complete.
Do not close a hold because the worker finished.

## Delivery

Register a review in the open row as `review=URL@SHA` to receive check, head and closure changes.
Check the actual diff against the delivery rules in [dispatch.md](dispatch.md).
Verify pipeline evidence for the reviewed head separately whenever no-mistakes applies, including when an internal-only brief grew in scope.
A green PR alone cannot prove that the pipeline ran.
Run `fml verify ready DIR BASE BRANCH SHA [URL]` with the absolute registered clone, reviewed full head and, for GitHub, the full PR URL.
Absent or red checks, drafts, stale heads and ambiguous evidence require an attended decision and never proceed while away.
Approval is supervisor judgment under Hard rule 2 (the captain's explicit word naming the PR or branch, or the project's standing `yolo` waiver for green in-scope work); no hook, parser, or keyword classifier reads the captain's words or briefs.
While `state/afk.md` exists, a PR green at its live head is not refused by the guard (whether the captain's away words cover it is the supervisor's reading), while local-only landing always waits for the captain's return (enforced by the guard).

Only after review send the original worker a single-line body `Land DIR BASE BRANCH SHA [URL]`, quoting paths with spaces.
Include the meaning of that order in the original ship brief.
The worker must recheck unchanged refs and clean base immediately, fast-forward only to the exact SHA locally or require `gh-axi pr merge N -R OWNER/REPO --match-head-commit SHA` with the agreed method and green checks.
On return run `fml verify landed DIR BASE BRANCH SHA [URL]` before recording completion.
A successful send proves delivery of instructions only.

**Cleanup** only when everything is recoverable (committed and pushed/landed), nothing is uncommitted, review no longer needs the workspace, and open issues have an owner. Scout scratch can go once its report exists. Never force: a hook refuses `--force` and any worktree removal whose tree is dirty or whose HEAD is not in local `main`/`master`, reachable from a non-`no-mistakes` remote-tracking ref, or equal to / contained in a merged `origin` PR head (failing closed on lookup errors). To discard unlanded work, have the captain remove the worktree in a normal terminal.

**Tell the captain** outcomes with full `https://` PR URLs copied from the forge output, then what you need from them.

**Validation findings (no-mistakes ask-user).** The implementation worker never answers its own finding: it stops and routes it to you. Decide it yourself when it is unambiguous toward the accepted contract (the captain's words plus the brief); escalate only a genuinely ambiguous, scope-expanding or destructive one. A reply never widens the contract. Validation or a review round happens in the worker that owns it; do not start a duplicate.
