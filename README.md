# firstmate-lite

A lightweight [Firstmate](https://github.com/kunchenguid/firstmate) supervisor for Orca.
It delegates coding tasks to Orca workers, tracks open work across sessions and asks before merging.

## Install in this checkout

Use a Unix shell with Git, Python 3.10+, Orca with its CLI, and Claude Code, Codex CLI or Antigravity CLI (agy).
From the checkout root, put the launcher on your PATH so client hooks can find it.

```sh
export PATH="$HOME/.local/bin:$PATH"
./install.sh --home "$PWD" --dry-run
./install.sh --home "$PWD"
fml home
```

Open this folder as a local Orca workspace and run `claude`, `codex --no-daemon` or `agy`.
Review the project instructions and hooks before granting trust.
SessionStart automatically takes the supervisor lock for a verifiable Claude, embedded Codex or agy process.
Plain `codex` works when embedded. Hooks under a shared Codex server stay read-only because the server outlives individual sessions.
Inside macOS Seatbelt, both an embedded Codex session and `fml codex` can run `fml context`, `fml hold`, `fml answer` and `fml inbox reply` without leaving the sandbox.
When process probes are restricted, the guard checks the caller's ancestry through macOS `proc_pidinfo`.
Copying a lock record or setting environment variables cannot put a different session or worker under the live owner PID. If the kernel cannot confirm ownership, the command stays read-only.
A second session stays read-only until restarted after the holder exits.
The launchers `fml claude`, `fml codex` and `fml agy` exit with code 75 on contention.
For agy, review `.agents/hooks.json` and trust the workspace in the CLI. The installer leaves user trust settings alone.
agy injects context at SessionStart, checks commands and native delegation at PreToolUse and checks the watcher at Stop.
Only Claude and Codex hooks automatically record prompts and worker starts.
Landing orders require a single-line `Land PROJECT BASE BRANCH SHA [PR_URL]`, refuse while away, run live `fml verify ready` on the exact head, and (unless project `yolo` is on) require a captain message within 24 hours containing an unnegated landing verb (`merge`, `land`, `合并`, `并入`) and naming the branch, PR number (`PR2`, `PR 2`, `PR #2`, `#2`) or PR URL, with surrounding text allowed.
Worktree teardown (`orca worktree rm --worktree path:DIR`) requires a clean tree and allows HEAD only when it is an ancestor of local `main`/`master`, reachable from a remote-tracking ref outside the `no-mistakes` mirror, or equal to / contained in a merged PR head on `origin` (failing closed on lookup errors; `--force` is always refused).
The optional status button uses the checkout containing `orca-plugin/fml-button` and runs `./bin/fml` there.

## Home layout

The installer copies templates from `home/` and links project skills to `skills/`.
Git ignores the installed copies, client settings, skill links, local grants, `.fml-managed` and private `data/`, `state/` and `config/`.
Keep personal preferences in `data/captain.md` and back up private files separately.
After moving the checkout, repeat the install to refresh the launcher link.

`fml` checks `FML_HOME` first, then its own checkout if both `.fml-managed` and `AGENTS.md` exist, then `~/home/projects/firstmate-lite`.
For a separate home, export `FML_HOME` as an absolute path and run `./install.sh` with that environment.
Use the same environment when launching and uninstalling.

Run `tests/run.sh` for offline checks including plugin tests when Node.js is available.
See the [中文使用说明](docs/README.md), [maintenance guide](docs/MAINTENANCE.md) and [MIT license](LICENSE).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for tests, no-mistakes submissions and upstream ports.
[GitHub Actions CI](.github/workflows/ci.yml) runs the full suite on pull requests and pushes to main.
