---
name: stow
description: Sweep a firstmate-lite supervisor session for durable knowledge and open work that exists only in conversation, and file it in data/. Use ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor, when the captain invokes /stow ($stow in Codex), says "stow", or before a reset or context compaction. Never in ordinary coding sessions or dispatched workers.
---

# stow

Leave the next session a compact current map, not a journal. Write only to the home's `data/` files, by inspect-then-update (read the file, change only what changed, keep it short). Never write a project's AGENTS.md/CLAUDE.md, the client's global memory, secrets, raw logs or private chat.

1. **Find what lives only in this conversation**: captain preferences or corrections, standing authority, decisions made or held, project facts, mandatory worker rules, lessons learned, open work (who owns it: Orca run/task/dispatch id, branch/PR, next step, stop boundary).
2. **Route each item to its single owner** (never dual-write between legacy `data/captain.md` and Tier1 files; never write private memory into a project repo):
   - Core preferences and working style -> `data/captain-core.md` (when migrated, keep compact <= 1,500 B for Tier0 budget; else `data/captain.md`).
   - Project mapping, delivery policy, `yolo`, `## Dispatch`, `## Read access` -> `data/projects.md` (sole authority when present; else `data/captain.md`).
   - Mandatory global worker rules -> `data/rules.md` (unmigrated: captain.md `## Brief include`/`## Coding principles`); per-project mandatory rules -> `data/projects/<id>/rules.md`; other per-project knowledge -> `data/projects/<id>/memory.md`.
   - Held decisions and open work -> `data/backlog.md` (`## Held for captain`: what is blocked, options, recommendation, last-checked date; `## Open work`: id, project, owner, next step). File only what this session is holding; never reconcile against repo or PR reality here (that is `/bearings`).
   - Operational facts of this home -> `data/learnings.md` (Tier1 on-demand), marked `<!--a:YYYY-MM-DD-->` (aging: re-prove within 30 days) or `<!--p:YYYY-MM-DD-->` (perishable, 7 days: name the expiry condition).
   - Task notes -> the backlog item; findings -> the scout report; facts useful to every contributor of one project -> tell the captain, a deliberate human edit of that project's AGENTS.md, not yours.
3. **Curate**: check Tier0 budget for `data/captain-core.md` without ever truncating mandatory rules; never auto-purge low-frequency high-value knowledge; remove or update duplicate/expired entries only on concrete evidence; keep temporary authority out of permanent preferences ("this once" is not a standing rule); point to authoritative docs instead of copying them.
4. **Report** in two or three plain sentences: what you recorded and where, what you corrected or retired, what the captain still owes, and whether the session is safe to end (open work with no owner means not safe).
