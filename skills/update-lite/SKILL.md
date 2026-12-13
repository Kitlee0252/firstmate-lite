---
name: update-lite
description: Update this firstmate-lite install and review Firstmate upstream changes for porting. Use ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor, when the captain invokes /update-lite ($update-lite in Codex) or asks to update firstmate-lite or check what changed upstream. Never in ordinary coding sessions or dispatched workers.
---

# update-lite

Resolve this skill's real directory and go up two levels to the lite checkout containing `source.json`.
Keep the supervisor lock and respect read-only sessions.

1. Report the checkout status and latest commit.
   For in-place updates confirm `fml home` resolves to the checkout, the tree is clean, main tracks origin/main and origin points to the approved public firstmate-lite repository on GitHub.
   Stop on mismatch or divergence and preserve local work.
   Only on explicit approval run `git -C "<repo>" pull --ff-only` then, on success, `"<repo>/install.sh" --home "<repo>"`.
   For an explicitly separate installation preserve its configured home as the install target.
   Report conflicts and restart requirements, as loaded instructions persist until the next session.
2. From the checkout run `python3 skills/update-lite/scripts/upstream.py --remote --strict` to compare public Firstmate main in a temporary bare repository.
   Without `--remote` the script checks a local Firstmate checkout against its own baseline.
   Neither check merges Firstmate into lite.
3. Report kept and unmapped changes for review.
   On approval dispatch a ship worker with the report and the porting checklist in `docs/MAINTENANCE.md`.
   Preserve every safety rule and follow `CONTRIBUTING.md`.
   Never auto-apply upstream changes or advance a baseline before tests pass.
