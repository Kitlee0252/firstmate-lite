---
name: afk
description: Away mode for a firstmate-lite supervisor - record what is authorized while the captain is gone and brief them on return. Use ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor, when the captain invokes /afk ($afk in Codex) or says they are stepping away or coming back. Never in ordinary coding sessions or dispatched workers.
---

# afk

Away mode records limits; it never creates authority and never runs while the machine sleeps. Orca still wakes this session for worker results.

**Enter** (`/afk [words]`): write `state/afk.md` in the supervisor home with: start time; the work the captain's *existing* authorization already covers and may continue; actions that stay off-limits (merge, cleanup of unlanded work, deploy, publish, anything destructive, credentials); stop conditions; what to check on return. Ask one short question only if the captain's words leave the limits unclear. Implies quiet reporting (see `quiet`). Reply with a two-line confirmation of what continues and what waits.

**While away**: continue independent, already-authorized work; handle worker results and asks that the captain's existing instructions answer; leave anything needing a decision held in `data/backlog.md` under "Held for captain", stopping dependent tasks where they are. Do not guess permission from silence, from worker reports or from external comments.

**Return** (the captain speaks, says they are back, or `/afk off`): delete `state/afk.md`, then give a `/bearings`-style brief: decisions waiting, what finished, what is in progress, what stopped and why.

A restart reads `state/afk.md` through `fml context`: resume the contract, do not renegotiate it.
