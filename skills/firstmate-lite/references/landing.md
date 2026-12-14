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

## Retention and release

Keep all worktrees, including clean candidates.
Do not request removal by a worker, bulk cleanup, a shell command or a Git fallback.
Without a tested atomic reservation, even two fresh inspections cannot prevent a concurrent takeover.
Never force or waive a hook failure.
Any operator cleanup requires separate explicit authorization, isolation from concurrent changes, full host inventory, verified branch preservation and verified archive hooks.
On timeout or unknown result preserve evidence and reconcile directory, registration, branch and ownership before any further action.

Before releasing a settled worker, verify its exact dispatch, outstanding decisions and durable evidence.
For a scout inspect the task-only handoff without granting access to the home.
Reject escapes, symlinks, missing references and sensitive material without consent.
Check readability, sizes and SHA-256 against the complete manifest, copy approved regular files into a new `data/reports/TASK/` directory and verify the copies.
Cite the durable report, preserving older report locations and all originals on uncertainty.
Record an owner for every pending decision and confirm no scratch evidence is still needed.
Use `fml release --dispatch D [--json]` (or the version-matched worker teardown guide) only after verifying settled state and no remaining need for the terminal.
`fml release` checks `worker-show --dispatch D --full` first (refusing active, `live`, `unverifiable` or unknown workers; returning immediately with 0 release calls if already `released`), handles `release_pending` without looping blindly, and on `release_unknown` re-inspects `worker-show` and retries at most 2 times with a fresh request (**never** `--retry-request`, which replays the old receipt).
A settled worker may still be running.
A pending, retained, unknown or failed release never establishes destruction.
Do not repeat a confirmed release or blindly retry.

### Optional delivery check

Run `fml cleanup --check TASK` only for a dedicated local checkout with these existing records.
Missing evidence means retain, never reconstruct the authorized base from the current PR.

- Keep the original `state/briefs/TASK.md` with first line `ship` or `scout`, registered absolute project path, `Base: BRANCH`, `Delivery: MODE` and for GitHub `Forge: OWNER/REPO` on distinct lines.
- Keep one backlog row keyed by dispatch with `owner: RUN / TASK / DISPATCH.` and end it with ` cleanup=` followed by a one-line JSON object.
  Record `host` (local), `dedicated` (true), original Orca `repoId`, `instance`, canonical `path`, `branch`, reviewed `head` and numeric `pr` when applicable.
  For a scout add `archived` (true after verification), `pendingOwners` (list) and `files` (flat filename to [bytes, SHA-256], including report.md naming each attachment).
- The check requires a clean checkout, original identity, confirmed release and landing on the contracted base.
  Local-only uses the actual local branch.
  GitHub uses the live target SHA and, for PRs, the exact merged head and merge commit ancestry.
  Missing local objects require an authorized worker to refresh them.
  The result covers delivery only and always defers removal.

**Tell the captain** outcomes with full `https://` PR URLs copied from the forge output, then what you need from them.

**Validation findings (no-mistakes ask-user).** The implementation worker never answers its own finding: it stops and routes it to you. Decide it yourself when it is unambiguous toward the accepted contract (the captain's words plus the brief); escalate only a genuinely ambiguous, scope-expanding or destructive one. A reply never widens the contract. Validation or a review round happens in the worker that owns it; do not start a duplicate.
