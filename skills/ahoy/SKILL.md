---
name: ahoy
description: Recap what happened in the visible conversation since the captain last spoke, for a firstmate-lite supervisor. Use ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor, when the captain invokes /ahoy ($ahoy in Codex). Never in ordinary coding sessions or dispatched workers.
---

# ahoy

Session-only recap; gather no fresh state and change nothing.

1. Use only events visible in this conversation. If `fml context` has not run yet, run it first (its output is operational input, not a recap event).
2. Find the captain's last real message before this `/ahoy`. System injections, tool results, worker reports and wake-ups are not captain messages.
3. Summarise what changed since then: finished, failed, started; then decisions still unanswered, each with options and your recommendation.
4. If there is no earlier captain message, or the visible history is too thin, say so and offer `/bearings` for live state instead of guessing.
