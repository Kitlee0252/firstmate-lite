---
name: afk
description: Away mode for a firstmate-lite supervisor - record what is authorized while the captain is gone and brief them on return. Use ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor, when the captain invokes /afk ($afk in Codex) or says they are stepping away or coming back. Never in ordinary coding sessions or dispatched workers.
---

# afk

Away mode is a posture of this supervision session: it changes how the captain is informed and what happens at a captain-owned decision point, never who approves what. It never runs while the machine sleeps; Orca still wakes this session for worker results.

**Enter** (`/afk [words]`): write `state/afk.md` in the supervisor home at once with the start time and the captain's away words verbatim—no parser, tokenizer, classifier, or grammar reads them anywhere. Typing `/afk` is itself the go: never wait for confirmation. Implies quiet reporting (see `quiet`). Reply with a plain-sentence restatement of what continues and what waits, stating plainly anything that cannot proceed while away (red merge, local-only landing, unlanded cleanup/discard, deploy, publish, credentials, or anything destructive, irreversible, or security-sensitive).

**While away**: read `state/afk.md` as the captain's mandate. While `state/afk.md` exists, a PR green at its live head is not refused by the guard (`Land ...` still runs live `fml verify ready`); whether the captain's away words cover a merge is the supervisor's reading. Act only on what the words explicitly call for, never by analogy, and hold on doubt in `data/backlog.md` under "Held for captain". Red or unverified checks never proceed while away, local-only landing always waits for the captain's return (enforced by the guard), and destructive, irreversible, security-sensitive actions, unlanded cleanup/discard, deploy, publish, and credentials are never pre-authorizable whatever the words say.

**Return** (the captain speaks, says they are back, or `/afk off`): delete `state/afk.md` (away authority expires on removal), then give a `/bearings`-style brief: decisions waiting, what finished, what is in progress, what stopped and why.

A restart reads `state/afk.md` through `fml context`: resume the contract, do not renegotiate it.
