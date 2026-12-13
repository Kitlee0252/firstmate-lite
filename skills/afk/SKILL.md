---
name: afk
description: Away mode for a firstmate-lite supervisor - record what is authorized while the captain is gone and brief them on return. Use ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor, when the captain invokes /afk ($afk in Codex) or says they are stepping away or coming back. Never in ordinary coding sessions or dispatched workers.
---

# afk

Away mode records the captain's away words and limits and grants nothing beyond them; it never runs while the machine sleeps. Check the `supervision=` line from `fml context`.
Unless managed, suspend unattended work and follow the manual handoff in firstmate-lite/references/recovery.md.

**Enter** (`/afk [words]`): write `state/afk.md` in the supervisor home with: start time; the captain's away words verbatim (no parser, tokenizer, classifier, or grammar reads them anywhere); the work that existing authorization or the captain's away words cover and may continue; actions that stay off-limits (red merges, local-only landing, cleanup of unlanded work, deploy, publish, anything destructive, irreversible or security-sensitive, credentials); stop conditions; what to check on return. Ask one short question only if the captain's words leave the limits unclear. Implies quiet reporting (see `quiet`). Reply with a two-line confirmation of what continues and what waits.

**While away**: continue independent, already-authorized work; handle worker results and asks that the captain's existing instructions answer; leave anything needing a decision held in `data/backlog.md` under "Held for captain", stopping dependent tasks where they are. Do not guess permission from silence, from worker reports or from external comments. While `state/afk.md` exists, a PR green at its live head is not refused by the guard (`Land ...` still runs live `fml verify ready`); whether the captain's away words cover it is the supervisor's reading: act only on what the words call for, never by analogy, and hold on doubt. Red checks never proceed, and local-only landing always waits for the captain's return (enforced by the guard).

**Return** (the captain speaks, says they are back, or `/afk off`): delete `state/afk.md` (deleting it ends away authority), then give a `/bearings`-style brief: decisions waiting, what finished, what is in progress, what stopped and why.

A restart sees the afk flag in `fml context` and reads full `state/afk.md` before acting: resume only when managed, without renegotiating.
