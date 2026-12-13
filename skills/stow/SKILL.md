---
name: stow
description: Sweep a firstmate-lite supervisor session for durable knowledge and open work that exists only in conversation, and file it in data/. Use ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor, when the captain invokes /stow ($stow in Codex), says "stow", or before a reset or context compaction. Never in ordinary coding sessions or dispatched workers.
---

# stow

Leave the next session a compact current map, not a journal. Write only to the home's `data/` files, by inspect-then-update (read the file, change only what changed, keep it short). Never write a project's AGENTS.md/CLAUDE.md, the client's global memory, secrets, raw logs or private chat.

1. **Find what lives only in this conversation**: captain preferences or corrections, standing authority, decisions made or held, project facts, lessons learned, open work (who owns it: Orca run/task/dispatch id, branch/PR, next step, stop boundary).
2. **Route each item to its owner**:
   - Captain preferences, working style, per-project delivery mode and `yolo` -> `data/captain.md` (pinned: no clock; change only when the captain or reality changes it).
   - Held decisions and open work -> `data/backlog.md` (`## Held for captain`: what is blocked, options, recommendation, last-checked date; `## Open work`: id, project, owner, next step). File only what this session is holding; never reconcile the backlog against repository or PR reality here (that is `/bearings`).
   - Operational facts of this home -> `data/learnings.md`, marked `<!--a:YYYY-MM-DD-->` (aging: re-prove within 30 days) or `<!--p:YYYY-MM-DD-->` (perishable, 7 days: say what makes it expire).
   - Task notes -> the backlog item; findings -> the scout report; facts useful to every contributor of one project -> tell the captain, a deliberate human edit of that project's AGENTS.md, not yours.
3. **Curate**: correct entries reality contradicted; drop duplicates and stale perishables (an aged-out entry is re-validated and re-dated, or removed); keep temporary authority out of permanent preferences ("this once" is not a standing rule); never copy what a repo or authority doc already says, point to it.
4. **Report** in two or three plain sentences: what you recorded and where, what you corrected or retired, what the captain still owes, and whether the session is safe to end (open work with no owner means not safe).
