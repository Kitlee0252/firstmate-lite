# Maintenance

## Principles

1. Orca owns execution. Before adding a script, check the `orchestration`/`orca-cli` skills (`orca skills get orchestration`). Every surviving script must say what Orca cannot do:
   - `bin/fml`: Orca has no supervisor-session mutex, no home selector and no private-context printer.
   - `bin/fml-guard.py`: trusted hook policy, home reminders, offline notes, decisions and landing evidence outside the Orca task model.
   - `install.sh`: links the skills project-scoped into the supervisor home (`.claude/skills`, `.agents/skills`) and prepares the home; no installer exists upstream for this layout.
   - `skills/update-lite/scripts/upstream.py`: diffs Firstmate against the baseline and maps changes to MAPPING.md.
   - `skills/lavish-url/scripts/*`: sanitising HTML snapshot builder (derived from Firstmate's `fm-lavish-url.py`, MIT; see `assets/lavish/LICENSE`).
2. `home/AGENTS.md` carries common policy. Trusted Claude, Codex and agy hooks enforce the harness-specific checks in [MAPPING.md](MAPPING.md).
3. `home/AGENTS.md` stays below 3,500 bytes (`tests/test_core_size.py`). Prefer pruning to appending. Safety rules in it are pinned by a test that greps for their key phrases.
4. Personal content (captain preferences, project names, delivery modes) never enters tracked files; `tests/test_core_size.py` greps for known private terms. Defaults are templates in `home/data.example/`.
5. Command skill descriptions must keep the guard ("ONLY in a session whose AGENTS.md declares the firstmate-lite supervisor", "Never in ordinary coding sessions") so they cannot hijack ordinary sessions.

## Porting Firstmate upstream

1. `python3 skills/update-lite/scripts/upstream.py` (local checkout since `source.json`'s `firstmate` SHA) or `--remote` (public upstream main since `upstreamMain`).
2. Read the output: `kept` rows need a human or worker decision; `orca`/`dropped` are informational; `UNMAPPED` means upstream grew something new, so add a MAPPING.md row (kept/orca/dropped plus a one-line reason).
3. Port deliberately: edit the lite equivalent, keep the core below 3,500 bytes, regenerate `docs/SIZES.md` (`python3 tests/measure.py --write`) and run `tests/run.sh`.
4. Update PARITY.md and MAPPING.md for the decisions.
   Only after tests pass advance the reviewed targets in `source.json` (`firstmate` for local HEAD, `upstreamMain` for public main) and `reviewed`.
   Never auto-apply upstream text.
5. `tests/test_mapping.py` fails if any file in the Firstmate checkout at the baseline has no row; extend the table when the baseline moves.

## Skill scope (why nothing is user-level)

The captain also uses the original Firstmate home, which has its own project-level `stow`, `bearings`, `ahoy`, `quiet`, `afk`, `lavish-url` and `updatefirstmate`. Claude Code resolves a name collision as personal over project, so a user-level lite `stow` would shadow Firstmate's. Therefore the lite skills exist only inside the supervisor home. Discovery was checked against each client's docs (2026-12-12):

| Client | Home-scoped location | Source |
| --- | --- | --- |
| Claude Code | `<home>/.claude/skills/<name>` (project skills, symlinks followed) | code.claude.com/docs/en/skills |
| Codex | `<home>/.agents/skills/<name>` (scanned in the launch directory; symlinks followed) | Codex "build skills" docs |
| agy (Antigravity CLI) | `<home>/.agents/skills/<name>` (workspace skills). `.gemini/skills` is **user-level only** for agy, so no `.gemini` link is made | antigravity.google/docs/customization-discovery |
| Gemini CLI | `<home>/.agents/skills/<name>` (documented alias of `.gemini/skills`) | geminicli.com/docs/cli/skills |

Re-verify when a client changes its skill search path. `tests/test_install.py` asserts no command skill ever lands in `~/.agents|.claude|.codex|.gemini/skills`.

## Install, update, rollback

- Update using [update-lite](../skills/update-lite/SKILL.md).
- Install: `./install.sh --home "$PWD"` from the checkout root for in-place use, or `./install.sh` with the separate `FML_HOME` exported (idempotent, `--dry-run` first). Restart `fml` sessions afterwards; a live agent keeps what it already loaded.
- Managed copies: `AGENTS.md`, `.claude/settings.json`, `.codex/hooks.json` and `.agents/hooks.json` in the home are real files whose sha256 is recorded in `<home>/.fml-managed`. `install.sh` and `fml` (AGENTS.md only, at launch) overwrite them only while they still match the recorded hash (or a previously shipped hash listed in `OLD_settings_json` / `OLD_hooks_json` / `OLD_agy_hooks`); a hand-edited copy gets a warning. When you change `home/.claude/settings.json`, `home/.codex/hooks.json` or `home/.agents/hooks.json`, add the previous shipped hash to `OLD_settings_json`, `OLD_hooks_json` or `OLD_agy_hooks` in `install.sh`. Never add an orca write verb (`worker-start`, `dispatch`, `send`, `reply`, `worker-stop`, `task-*`, `gate-resolve`...) to the allow-list.
- Repeat the installation command with `--uninstall` to remove owned links and unmodified copies while preserving `data/` and `state/`.
- Legacy cleanup: `./install.sh --remove-legacy` removes only symlinks whose target path contains `project-manager` (`~/.agents/skills/project-manager`, its client links, `~/.local/bin/pm`; the prototype was installed user-level).

## What the rebuild dropped from the prototype (and why)

| Prototype piece | Decision |
| --- | --- |
| `pm.py` (30 KB: leases, sqlite, hooks, modes, doctor, finish) | Dropped. One supervisor, one lock file in `bin/fml`; Orca owns runs/tasks. |
| `ledger.py` + sqlite notes (per-repo handoff DB) | Dropped. `data/backlog.md` + `/stow` replace it; plain markdown is inspectable and portable across clients. |
| 5 Claude hooks (SessionStart, PreToolUse, PreCompact, ...) | Replaced by SessionStart, PreToolUse, PostToolUse and Stop for Claude and Codex. agy has SessionStart, PreToolUse and Stop. |
| Global-PM vs project-PM modes | Dropped. Project focus is stated in conversation. |
| `references/policies.md` (verified per-project conventions) | Moved out of the repo: private, belongs in the captain's `data/captain.md` (a seed was handed to firstmate with the task report). |
| `workspace/tests/integration.py`, `context.py`, `scenario.jsonl`, `results.jsonl`, `worker-receipt.json`, toolbar PNG | Dropped from the tree (live model/Orca checks); their findings are summarised in `docs/TESTS.md`. |
| `pm-buttons` (two buttons) | Reduced to one-button `orca-plugin/fml-button`; not registered. |
| `agents/openai.yaml` | Dropped; Codex reads the SKILL.md frontmatter. |
