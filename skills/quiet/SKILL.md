---
name: quiet
description: Compress routine reporting for a firstmate-lite supervisor until the captain ends it. Use ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor, when the captain invokes /quiet ($quiet in Codex), asks for quiet mode, or asks to leave quiet mode. Never in ordinary coding sessions or dispatched workers.
---

# quiet

Quiet cuts chatter; it grants no authority and changes no rule.

- **Enter**: write `state/quiet` in the supervisor home (one line: date and any scope the captain gave). Confirm in one sentence.
- **While quiet** (persists across the captain's chats and restarts, because `fml context` prints it): no progress narration, no empty polls, no "still waiting". Report only work ready for review (with the full PR URL), findings, failures, credential or permission needs, decisions, and anything destructive or irreversible. Batch the rest into the next natural reply.
- **Exit** when the captain says so: delete `state/quiet` and give one short catch-up of what happened meanwhile.
- Quiet never lets you merge, clean up, answer a decision for the captain, or widen scope.
