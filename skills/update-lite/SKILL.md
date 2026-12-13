---
name: update-lite
description: Update this firstmate-lite install and review Firstmate upstream changes for porting. Use ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor, when the captain invokes /update-lite ($update-lite in Codex) or asks to update firstmate-lite or check what changed upstream. Never in ordinary coding sessions or dispatched workers.
---

# update-lite

`SKILL_DIR` is this skill's directory; the repo root is two levels above its real path (`source.json`, `docs/MAPPING.md`, `install.sh`). Nothing here touches a project, a running worker, or the Firstmate checkout (read-only).

1. **Report the install.** `git -C <repo> status --short` and `git -C <repo> log --oneline -3`. Update only on the captain's word: `git -C <repo> pull --ff-only` (never merge, rebase or stash), then `<repo>/install.sh` (idempotent). A running session keeps the AGENTS.md and skills it already loaded, so tell the captain to restart the supervisor (`fml`) for changes to apply.
2. **Check upstream.** `python3 SKILL_DIR/scripts/upstream.py` diffs the local Firstmate checkout from the baseline in `source.json` to HEAD, restricted to the watched paths, and classifies each changed file with `docs/MAPPING.md` as `kept` (port needed), `orca` (Orca owns it; informational) or `dropped` (ignore), flagging unmapped paths. `--remote` compares public upstream main instead, using a throwaway bare clone. `--ref <sha>` picks another target. It never fetches into or updates the Firstmate checkout.
3. **Port by worker.** Summarise for the captain only what touches `kept` rows or is unmapped. If porting is wanted, dispatch a ship worker on this repo with the report, the affected MAPPING rows and the rule "preserve every always-loaded safety rule; keep `home/AGENTS.md` under 3 KB; update MAPPING.md and `source.json` baseline SHAs only after the ported change passes `tests/run.sh`". Do not edit the repo yourself and do not auto-apply upstream text.
