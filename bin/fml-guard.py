#!/usr/bin/env python3
# Adapted from Firstmate (Kun Chen, MIT), bin/fm-{session-lock-lib,agy-process-lib,
# sessionstart-agy,arm-pretool-check,cd-pretool-check,subagent-pretool-check}.sh.
"""fml-guard: the deterministic half of firstmate-lite, enforced by code instead of by the model.

Run through `fml` (`fml hook <event>`, and the home watcher `fml` starts at launch). Stdlib only.

  hook pretool       PreToolUse   deny by exit 2 + stderr (Claude, Codex) or JSON on stdout (--agy):
                                  session lock, project edits,
                                  merge/publish, worktree teardown safety, landing without the captain's word
  hook posttool      PostToolUse  record every worker-start in data/backlog.md
  hook userprompt    UserPromptSubmit  append the captain's words to state/captain-log.md
  hook sessionstart  SessionStart / Stop  claim a free session lock (SessionStart only), then make sure
                                  the home watcher is alive (backstop)
  ensure             start the home watcher unless it is already running (called by fml at launch)
  watch              the home watcher: wake the supervisor's Orca terminal about stalled workers

Env: FML_HOME (home dir), FML_SUP_PID, ORCA_TERMINAL_HANDLE, FML_WATCH_TICK / FML_STALL_SECS (watcher timing).
"""
import argparse
import fcntl
from datetime import date, datetime, timezone
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = Path(os.environ.get("FML_HOME") or Path.home() / "home/projects/firstmate-lite").resolve()
STATE = HOME / "state"
LOCK = STATE / "session.lock"
DATA = HOME / "data"
LITE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
EXCEPTIONS = HOME / ".fml-exceptions"  # absolute paths the captain allowed the supervisor to edit; written only by the captain via `fml allow-edit`

ORCH_WRITE = {
    "worker-start", "send", "reply", "worker-stop", "worker-abandon", "worker-release", "worker-keep-open",
    "coordinator-start", "coordinator-stop", "dispatch", "task-create", "task-update", "gate-create", "gate-resolve", "deny", "reset", "run-create", "run-use",
}
GIT_MUTATING = {
    "fetch", "init", "clone", "commit", "push", "merge", "rebase", "reset", "checkout", "switch", "add", "rm", "mv", "tag", "stash",
    "cherry-pick", "revert", "apply", "am", "clean", "restore", "pull", "branch", "worktree", "commit-tree", "update-ref",
}
GH_MUTATING = re.compile(r"\bpr\s+(merge|create|close|edit|ready|review|reopen)\b|\brelease\s+create\b|\bapi\b.*(-X|--method)\s*(POST|PUT|PATCH|DELETE)", re.I)
FS_MUTATING = {"rm", "mv", "cp", "mkdir", "rmdir", "touch", "chmod", "chown", "ln", "install", "tee", "truncate", "dd", "patch", "rsync"}
LANDING = re.compile(r"git\s+merge|gh(?:-axi)?\s+pr\s+merge|--ff-only|\b(land|merge|fast-forward)\b(?![- ](?:base|authority|posture))|合并|并入", re.I)
NEGATED = re.compile(r"\b(no|not|never|don'?t|do not|without|nothing|禁止|不要|unless|until|must not|may not)\b", re.I)
APPROVAL_VERB = re.compile(r"合并|并入|(?<![A-Za-z0-9_])(?:merge|land)(?![A-Za-z0-9_])", re.I)
APPROVAL_NEG = re.compile(
    r"不|无需|没必要|甭|禁止|切勿|勿|别(?!的)"
    r"|(?<![A-Za-z0-9_-])(?:no|not|never|[A-Za-z]+n[’']t|dont|cant|do\s+not|cannot|must\s+not|may\s+not)(?![A-Za-z0-9_-])",
    re.I,
)
CLAUSE_BREAK = re.compile(r"[,，。;；!！?？\n]")
TMP_ROOTS = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")


def real(p, cwd=None):
    p = os.path.expanduser(str(p))
    if not os.path.isabs(p):
        p = os.path.join(cwd or os.getcwd(), p)
    return os.path.realpath(p)


def under(p, root):
    return p == root or p.startswith(root.rstrip("/") + "/")


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError, OverflowError):
        return False


def lock_pid():
    try:
        if LOCK.is_file() and not LOCK.is_symlink():
            field = (LOCK.read_text().split() or [""])[0]
            return int(field) if re.fullmatch(r"[1-9][0-9]*", field) else None
    except (OSError, ValueError):
        return None


def acquire(pid, harness, force=False):
    """Serialize stale-owner checks and publication across both entry points."""
    STATE.mkdir(parents=True, exist_ok=True)
    directory = os.open(STATE, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        if LOCK.is_symlink() or (LOCK.exists() and not LOCK.is_file()):
            raise ValueError("session lock is not a regular file")
        if LOCK.exists() and not force:
            record = LOCK.read_text().strip()
            owner = lock_pid()
            if owner is None:
                raise ValueError(f"invalid session lock record in {LOCK}; run fml lock release after confirming no supervisor is running")
            if owner == pid:
                return record
            try:
                os.kill(owner, 0)
            except ProcessLookupError:
                pass  # Only a confirmed dead PID is stale.
            else:
                raise ValueError(f"supervisor session already active in {HOME} (pid {owner}). Stay read-only there or use --force.")
        stamp = f"{pid} {harness} {int(time.time())}"
        with tempfile.NamedTemporaryFile(dir=STATE, mode="w", delete=False) as tmp:
            try:
                tmp.write(stamp + "\n")
                tmp.flush()
                os.replace(tmp.name, LOCK)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        return stamp
    finally:
        os.close(directory)


def harness_name(command, args):
    # Like Firstmate, match executable paths (including native Claude versions)
    # and interpreter script names, never a harness mentioned in a prompt.
    path, rest = Path(command.lower()), args[1:]
    if path.name in ("node", "python", "python3", "sh", "bash") and len(args) > 1:
        path, rest = Path(args[1].lower()), args[2:]
    elif args[0].startswith("/"):
        # Linux comm may contain only the version number of the Claude binary.
        if "/claude/versions/" in args[0]:
            path = Path(args[0])
    if path.name == "claude" or "/claude/versions/" in str(path) or "/@anthropic-ai/claude-code/" in str(path):
        return "claude"
    if path.name in ("codex", "codex.js"):
        if codex_server(rest):
            raise ValueError("shared Codex server has no session PID here. Use codex --no-daemon or fml codex")
        return "codex"
    if Path(command).name not in ("fml", "sh", "bash", "zsh", "dash", "env", "timeout"):
        raise ValueError("cannot identify a Claude, Codex or agy session")


CODEX_SWITCHES = ("--no-daemon", "--yolo", "--search", "--full-auto", "--oss",
                  "--dangerously-bypass-approvals-and-sandbox")


def codex_server(args):
    # Scan options and the subcommand slot, never the prompt after it.
    value = False
    for arg in args:
        if arg in ("--managed-daemon", "app-server", "daemon"):
            return True
        if arg.startswith("-"):
            value = "=" not in arg and arg not in CODEX_SWITCHES
        elif value:
            value = False
        else:
            return False
    return False


def process_field(pid, field):
    result = subprocess.run(["/bin/ps", "-ww", "-o", field, "-p", str(pid)],
                            capture_output=True, text=True, errors="replace")
    if result.returncode or not result.stdout.strip():
        raise ValueError("cannot verify session ancestry")
    return result.stdout.strip()


def agy_process(pid, command):
    name = Path(command).name
    if name in ("agy", "antigravity"):
        return True
    if name != "exe" or sys.platform != "linux":
        return False
    # Only the Linux sandbox init uses this generic name. Inspect argv[0] alone.
    argv0 = Path(os.fsdecode(Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0", 1)[0]))
    return argv0.name == "agy" or "antigravity-cli" in argv0.parts


def session_owner():
    # Adapted from Firstmate's fm-session-lock-lib.sh (Kun Chen, MIT).
    # Use the nearest Codex, or the outermost contiguous Claude process
    # unless the model loop identifies itself within that chain.
    pid = os.getppid()
    claude = None
    for _ in range(10):  # stay within the guard's 12-process ancestry check
        if pid <= 1:
            break
        # BSD ps truncates comm unless it is the last column.
        parent, command = process_field(pid, "ppid=,comm=").split(None, 1)
        if claude and "claude" not in command.lower():
            break
        if agy_process(pid, command):
            # Skip a command sandbox init only while its direct parent is also verified agy.
            while Path(command).name == "exe" and int(parent) > 1:
                candidate = int(parent)
                try:
                    parent, command = process_field(candidate, "ppid=,comm=").split(None, 1)
                    if not agy_process(candidate, command):
                        break
                except (OSError, ValueError):
                    break
                pid = candidate
            return pid, "agy"
        name = harness_name(command, process_field(pid, "args=").split())
        if name == "claude":
            claude = pid
            if os.environ.get("CLAUDE_CODE_SESSION_ID") and os.environ.get("CLAUDE_PID") == str(pid):
                return pid, name
        elif claude:
            break
        elif name == "codex":
            return pid, name
        pid = int(parent)
    if claude:
        return claude, "claude"
    raise ValueError("cannot identify a Claude, Codex or agy session")


def session_start():
    if Path.cwd() != HOME or not (HOME / "AGENTS.md").is_file():
        return "no verified supervisor lock outside the initialized home"
    try:
        acquire(*session_owner())
    except (OSError, ValueError, OverflowError) as exc:
        return str(exc)
    return ""


def seatbelt_owner(*, require_ancestor=True):
    """Seatbelt can deny ps and signal probes but permit kernel PID/PPID reads."""
    if sys.platform != "darwin" or os.environ.get("CODEX_SANDBOX") != "seatbelt":
        return False
    import ctypes
    import struct

    try:
        owner = lock_pid()
        if not owner or owner <= 1:
            return False
        record = LOCK.read_bytes()
        field, harness, claimed = record.split()
        if int(field) != owner or (require_ancestor and harness != b"codex"):
            return False
        # Darwin <sys/proc_info.h>: PROC_PIDTBSDINFO = 3, struct proc_bsdinfo.
        # Use only the kernel's live process tree, never a caller-supplied PID or token.
        info = struct.Struct("=12I48s6I2Q")
        buf = ctypes.create_string_buffer(info.size)
        query = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
        query.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
        pid = os.getppid() if require_ancestor else owner
        for _ in range(12):
            if pid <= 1 or query(pid, 3, 0, buf, info.size) != info.size:
                return False
            flags, status, _exit, actual, parent, *_, started, _usec = info.unpack(buf)
            if actual != pid or flags & 4 or status == 5:  # PROC_FLAG_INEXIT or SZOMB
                return False
            if pid == owner:
                return started <= int(claimed) and LOCK.read_bytes() == record
            pid = parent
    except (OSError, AttributeError, ValueError, OverflowError):
        return False
    return False


def holds_lock():
    owner = lock_pid()
    if not owner or owner <= 1:
        return False
    try:
        os.kill(owner, 0)
        pid = os.getppid()
        for _ in range(12):
            if pid <= 1:
                return False
            if pid == owner:
                return lock_pid() == owner
            pid = int(process_field(pid, "ppid="))
    except (PermissionError, ValueError):
        return seatbelt_owner()
    except (OSError, OverflowError):
        return False
    return False


def projects():
    """[(realpath, yolo_on)] from the `## Projects` table of data/captain.md."""
    out, sect = [], ""
    try:
        lines = (DATA / "captain.md").read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        if line.startswith("## "):
            sect = line
        elif sect == "## Projects" and line.startswith("/"):
            cells = [c.strip() for c in line.split("|")]
            out.append((real(cells[0]), len(cells) > 2 and cells[2].lower() == "on"))
    return out


def deny(why):
    if sys.argv[1:] == ["hook", "pretool", "--agy"]:
        print(json.dumps({"decision": "deny", "reason": why}))
        sys.exit(0)
    sys.stderr.write(f"fml guard: {why}\n")
    sys.exit(2)


# ---------------------------------------------------------------- PreToolUse

def protected_record(p):
    return p in {str(STATE / name) for name in ("session.lock", "captain-log.md", "watch.pid")} or under(p, str(INBOX))


def edit_allowed(path, cwd):
    p = real(path, cwd)
    if protected_record(p) or (under(p, str(HOME)) and not holds_lock()):
        return False
    try:
        if any(l.strip() and under(p, real(l.strip())) for l in EXCEPTIONS.read_text().splitlines()):
            return True
    except OSError:
        pass
    if under(p, str(DATA)) or under(p, str(STATE)):
        return True
    if under(p, str(HOME)) or any(under(p, pr) for pr, _ in projects()):
        return False
    tmpdir = os.environ.get("TMPDIR")
    return any(under(p, t) for t in TMP_ROOTS) or bool(tmpdir and under(p, real(tmpdir)))


def check_edit_tool(tool, inp, cwd):
    path = inp.get("file_path") or inp.get("notebook_path") or ""
    if path and not edit_allowed(path, cwd):
        deny(f"hard rule 1: the supervisor edits only its own data/ and state/ ({tool} on {path} refused). "
             "Dispatch an Orca worker for project or contract changes; the captain can authorise one exact path with `fml allow-edit`.")


SHELL_QUOTED = r'''"(?:\\.|[^"\\])*"|'[^']*'|\\.'''
# Skip quoted text and escapes before matching an operator. A real target can
# itself include quotes, e.g. >> "some directory"/notes.
REDIRECT = re.compile(rf"""{SHELL_QUOTED}|>>?\s*((?:{SHELL_QUOTED}|[^\s;&|<>"'\\])+)""")
HEREDOC_TOKEN = re.compile(
    rf"""\$\{{[^}}\n]*\}}|{SHELL_QUOTED}|(?:^|(?<=[\s;&|(]))#[^\n]*|\\\r?\n|\n|(?<!<)<<(-?)(?!<)[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|([^\s;&|<>'"\\#]+))(?=[\s;&|<>)]|$)""",
    re.M,
)


SHELL_RUNNERS = {"bash", "sh", "zsh", "dash", "ksh", "csh", "tcsh", "fish", "ssh", "eval", "source", "."}


def runs_shell(seg):
    t = toks(re.sub(r"[<>()`]", " ", seg))
    for i, w in enumerate(t):
        if os.path.basename(w) in SHELL_RUNNERS:
            return True
        if w.startswith("$") and all(re.match(r"[A-Za-z_]\w*=|-", p) or os.path.basename(p) in ("sudo", "env", "exec", "command", "nohup", "xargs")
                                     for p in t[:i]):
            return True
    return False


def mask_quoted_heredocs(cmd):
    """Blank `>` in bodies of closed quoted heredocs (<<'X' / <<"X") so data text is not read as a redirect."""
    out, pos, search_pos, pending = [], 0, 0, []
    while True:
        m = HEREDOC_TOKEN.search(cmd, search_pos)
        if not m:
            break
        search_pos = m.end()
        if m.group(2) is not None or m.group(3) is not None or m.group(4) is not None:
            delim = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else m.group(4))
            pending.append((delim, m.group(1) == "-", m.group(4) is None))
            continue
        if m.group(0) != "\n" or not pending:
            continue
        out.append(cmd[pos:m.end()])
        scan = m.end()
        kept, closed = [], True
        for delim, strip_tabs, is_quoted in pending:
            found = False
            while scan < len(cmd):
                nl = cmd.find("\n", scan)
                end = len(cmd) if nl == -1 else nl + 1
                line = cmd[scan:end]
                body = (line[:-1] if line.endswith("\n") else line).removesuffix("\r")
                if strip_tabs:
                    body = body.lstrip("\t")
                scan = end
                if body == delim:
                    found = True
                    kept.append(line)
                    break
                kept.append(line.replace(">", "_") if is_quoted else line)
            if not found:
                closed = False
                break
        pending.clear()
        if closed:
            out.extend(kept)
            pos = scan
            search_pos = scan
        else:
            pos = m.end()
    out.append(cmd[pos:])
    return "".join(out)


def segments(cmd):
    # Keep quoted multi-line briefs intact while splitting shell operators.
    parts = re.split(rf"({SHELL_QUOTED}|&&?|\|\|?|;|\n)", cmd)
    segment = ""
    for part in parts:
        if part in ("&&", "&", "||", "|", ";", "\n"):
            if segment.strip():
                yield segment.strip()
            segment = ""
        else:
            segment += part
    if segment.strip():
        yield segment.strip()


def toks(seg):
    try:
        return shlex.split(seg)
    except ValueError:
        return seg.split()


def section(name):
    active = False
    for line in read(DATA / "captain.md").splitlines():
        if line.startswith("## "):
            active = line == "## " + name
        elif active and line.strip() and not line.startswith("<!--"):
            yield line.strip()


def delivery_policy(row):
    project = row[0]
    mode = row[1] if len(row) > 1 else ""
    if mode:
        if mode not in ("local-only", "no-mistakes", "direct-PR", "no-mistakes-prod-only"):
            deny("unknown delivery policy")
        return mode
    try:
        remotes = subprocess.check_output(["git", "-C", project, "remote"],
                                          text=True, stderr=subprocess.PIPE, timeout=3)
    except (OSError, subprocess.SubprocessError):
        deny("cannot determine project remotes")
    return "no-mistakes-prod-only" if remotes.strip() else "local-only"


def ship_mode(row, text):
    policy = delivery_policy(row)
    if policy != "no-mistakes-prod-only":
        return policy
    surfaces = re.findall(r"(?im)^[ \t]*surface[ \t]*:[ \t]*(.*)$", text)
    return "direct-PR" if surfaces == ["internal-only"] else "no-mistakes"


def brief_gate(text, tokens):
    for rule in section("Brief include"):
        if rule not in text:
            deny(f"missing standing brief rule: {rule}")
    if re.search(r"^[ \t]*ship\b", text, re.M | re.I):
        registered = [[c.strip() for c in row.split("|")] for row in section("Projects")
                      if row.startswith("/") and re.search(r"(?<!\S)" + re.escape(row.split("|")[0].strip()) +
                                                           r"(?=$|\s)", text)]
        if len(registered) != 1:
            deny("ship brief needs one registered project path")
        mode = ship_mode(registered[0], text)
        modes = re.findall(r"(?m)^(no-mistakes(?:-prod-only)?|direct-PR|local-only)$", text)
        modes += re.findall(r"(?i)\bdelivery:[ \t]*([\w-]+)", text)
        if modes != [mode] or "never address the captain" not in text.lower():
            deny(f"ship brief needs {mode} and never address the captain")
    routes = list(section("Dispatch"))
    if not routes or "worker-start" not in tokens:
        return
    kind = re.search(r"^[ \t]*(ship|scout)\b", text, re.M | re.I)
    if not kind:
        deny("Dispatch rules need a ship or scout line")
    for route in routes:
        cells = [c.strip() for c in route.split("|")]
        if len(cells) != 4 or cells[0] not in ("ship", "scout", "default") or not all(cells):
            deny(f"invalid Dispatch rule: {route}")
        if cells[0] in (kind[1].lower(), "default"):
            for flag, value in zip(("--agent", "--model", "--effort"), cells[1:]):
                if value != "-" and (tokens.count(flag) != 1 or tokens[tokens.index(flag)+1:][:1] != [value]):
                    deny(f"Dispatch rule requires {flag} {value}")
            return
    deny("no matching Dispatch rule")


def verify(args):
    """Check one immutable delivery using read-only Git or GitHub queries."""
    if len(args) not in (5, 6) or args[0] not in ("ready", "landed"):
        deny("expected ready|landed PROJECT BASE BRANCH SHA [PR_URL]")
    stage, project, base, branch, sha, *url = args
    matches = [[c.strip() for c in line.split("|")] for line in section("Projects")
               if line.split("|")[0].strip() == project and project.startswith("/")]
    if len(matches) != 1 or not re.fullmatch("[a-f0-9]{40}", sha):
        deny("need one registered project and a full SHA")
    mode = delivery_policy(matches[0])
    if base == branch or any(not re.fullmatch(r"[\w./-]+", name) or name.startswith("-") for name in (base, branch)):
        deny("invalid branch pair")

    def query(*cmd):
        return subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE, timeout=3).strip()

    def git(*cmd):
        return query("git", "--no-optional-locks", "-C", project, *cmd)

    if mode == "local-only" and not url:
        target = "refs/heads/" + base
        if stage == "landed":
            git("merge-base", "--is-ancestor", sha, target)
            return
        if git("rev-parse", "refs/heads/" + branch) != sha:
            deny("branch moved since review")
        if git("symbolic-ref", "HEAD") != target or git("status", "--porcelain", "-uall"):
            deny("wrong base or dirty checkout")
        git("merge-base", "--is-ancestor", target, sha)
        return
    pr = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/([1-9]\d*)", url[0]) if url else None
    if mode == "local-only" or not pr:
        deny("delivery mode needs a matching GitHub PR URL")
    repo, number = pr.groups()
    if git("remote", "get-url", "origin").removesuffix(".git") not in ("https://github.com/" + repo, "git@github.com:" + repo):
        deny("origin mismatch")
    if stage == "ready":
        query("gh-axi", "pr", "checks", number, "-R", repo)
    fields = query("gh-axi", "api", f"/repos/{repo}/pulls/{number}", "--jq",
                   '[.head.sha,.base.ref,.head.ref,(if .merged then "merged" elif .draft then "draft" else .state end)] | join(" ")')
    if fields.split() != [sha, base, branch, "open" if stage == "ready" else "merged"]:
        deny("PR head, base, branch or state mismatch")


def names_landing_target(msg, branch, pr_url):
    if pr_url:
        if re.search(rf"(?<![A-Za-z0-9_./-]){re.escape(pr_url)}(?![0-9A-Za-z_])", msg):
            return True
        pr = re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/pull/([1-9]\d*)", pr_url)
        if pr and re.search(rf"(?<![A-Za-z0-9_#])(?:pr\s*#?|#){pr[1]}(?![0-9A-Za-z_])", msg, re.I):
            return True
    if re.search(rf"(?<![A-Za-z0-9_./-]){re.escape(branch)}(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_/-])", msg):
        return True
    return False


def has_unnegated_approval_verb(msg):
    verbs = list(APPROVAL_VERB.finditer(msg))
    if not verbs:
        return False
    for match in verbs:
        clause = CLAUSE_BREAK.split(msg[:match.start()])[-1]
        if APPROVAL_NEG.search(clause):
            return False
    return True


def landing_gate(text):
    if not any(LANDING.search(line) and not NEGATED.search(line) for line in text.splitlines()):
        return
    parts = toks(text.strip())
    if len(parts) not in (5, 6) or parts[0] != "Land" or "\n" in text.strip():
        deny("hard rule 2: send only Land PROJECT BASE BRANCH SHA [PR_URL] after review")
    _, project, _, branch, _, *url = parts
    if (STATE / "afk.md").exists():
        deny("hard rule 2: no landing while away")
    if not any(y and p == real(project) for p, y in projects()):
        pr_url = url[0] if url else ""
        for line in reversed(read(STATE / "captain-log.md").splitlines()):
            m = re.fullmatch(r"- (\d+) \S+ (.*)", line)
            if not m or not names_landing_target(m[2], branch, pr_url):
                continue
            if 0 <= time.time() - int(m[1]) < 86400 and has_unnegated_approval_verb(m[2]):
                break
            deny("hard rule 2: ask for fresh explicit approval naming the branch, PR number or URL")
        else:
            deny("hard rule 2: no matching approval")
    try:
        verify(["ready", *parts[1:]])
    except (OSError, subprocess.SubprocessError) as exc:
        deny(f"cannot verify landing: {exc}")


def brief_text(segs_tokens, cwd):
    """Text of the spec/body a write verb carries: inline value or the file it points at."""
    out, t = [], segs_tokens
    for i, a in enumerate(t):
        if a.startswith(("--spec=", "--body=", "--spec-file=", "--body-file=", "--resolution=")):
            deny("separate brief flags from their values")
        if a in ("--spec", "--body", "--prompt", "--resolution") and i + 1 < len(t):
            out.append(t[i + 1])
        elif a in ("--spec-file", "--body-file") and i + 1 < len(t):
            path = Path(real(t[i + 1], cwd))
            if t[i+1] == "-" or not path.is_file():
                deny("require a readable brief file")
            try:
                out.append(path.read_text())
            except OSError as exc:
                deny(f"cannot inspect brief: {exc}")
    return "\n".join(out)


def run_cmd(cmd, timeout=5):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def origin_repo(url):
    url = url.strip().rstrip("/").removesuffix(".git")
    m = (re.fullmatch(r"(?:https?|ssh)://(?:[^@/\s]+@)?([^:/\s]+)(?::\d+)?/([\w.-]+/[\w.-]+)", url)
         or re.fullmatch(r"[^@/\s]+@([^:/\s]+):([\w.-]+/[\w.-]+)", url))
    if not m:
        return None
    host, slug = m.group(1), m.group(2)
    owner, repo = slug.split("/", 1)
    if host.startswith("-") or owner.startswith("-") or owner in (".", "..") or repo in (".", ".."):
        return None
    return slug if host.lower() == "github.com" else f"{host}/{slug}"


def remote_has_head(git, head):
    refs = git("branch", "-r", "--contains", head, "--format=%(refname) %(symref)")
    if not refs or refs.returncode != 0:
        return False
    for line in refs.stdout.splitlines():
        ref, _, symref = line.partition(" ")
        if ref.startswith("refs/remotes/") and not ref.startswith("refs/remotes/no-mistakes/") and not symref:
            return True
    return False


def merged_pr_contains_head(git, head):
    branch = git("symbolic-ref", "--short", "-q", "HEAD")
    origin = git("remote", "get-url", "origin")
    if not branch or branch.returncode != 0 or not origin or origin.returncode != 0:
        return False
    name = branch.stdout.strip()
    repo = origin_repo(origin.stdout)
    if not name or name.startswith("-") or not repo:
        return False
    res = run_cmd(["gh", "pr", "list", "-R", repo, "--state", "merged", "--head", name, "--json", "headRefOid"], timeout=5)
    if not res or res.returncode != 0:
        return False
    try:
        prs = json.loads(res.stdout)
    except ValueError:
        return False
    if not isinstance(prs, list):
        return False
    for pr in prs:
        if not isinstance(pr, dict):
            continue
        oid = pr.get("headRefOid")
        if not isinstance(oid, str) or not re.fullmatch(r"[0-9a-f]{40}", oid.lower()):
            continue
        oid = oid.lower()
        if oid == head:
            return True
        anc = git("merge-base", "--is-ancestor", head, oid)
        if anc and anc.returncode == 0:
            return True
    return False


def worktree_gate(t):
    """orca worktree rm is allowed only for a clean worktree whose HEAD is landed."""
    sel = next((t[i + 1] for i, a in enumerate(t) if a == "--worktree" and i + 1 < len(t)), "")
    m = re.match(r"(?:path:|id:[^:]+::)(/.*)", sel)
    if not m:
        deny("worktree teardown needs an explicit `--worktree path:<abs>` selector so the landed-and-clean check can run.")
    wt = m.group(1)
    g = lambda *a: run_cmd(["git", "--no-optional-locks", "-C", wt, *a], timeout=5)
    check = g("rev-parse", "--git-dir") if os.path.isdir(wt) else None
    if not check or check.returncode:
        deny(f"hard rule 3: {wt} is not a readable git worktree; cannot prove it holds no unlanded work.")
    status = g("status", "--porcelain", "-uall")
    if not status or status.returncode or status.stdout.strip():
        deny(f"hard rule 3: {wt} has uncommitted or untracked files; never discard them.")
    head_res = g("rev-parse", "--verify", "-q", "HEAD")
    head = head_res.stdout.strip().lower() if head_res and head_res.returncode == 0 else ""
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        deny(f"hard rule 3: {wt} has no readable HEAD commit; cannot prove it holds no unlanded work.")
    base = next((b for b in ("main", "master") if (r := g("rev-parse", "--verify", "-q", f"refs/heads/{b}")) and r.returncode == 0), None)
    if base and (anc := g("merge-base", "--is-ancestor", head, f"refs/heads/{base}")) and anc.returncode == 0:
        return
    if remote_has_head(g, head):
        return
    if merged_pr_contains_head(g, head):
        return
    deny(f"hard rule 3: the head of {wt} is not in {base or 'the default branch'}, on a non-mirror remote, or in a merged PR; it holds unlanded commits. Push or land it first, or have the captain remove the worktree in a normal terminal.")


def check_bash(cmd, cwd):
    locked = holds_lock()
    eff = cwd
    protected = [p for p, _ in projects()]
    segs = list(segments(cmd))
    data = segs
    if not any(runs_shell(seg) for seg in segs):
        data = list(segments(mask_quoted_heredocs(cmd)))
    for seg, data_seg in zip(segs, data):
        t = toks(seg)
        if not t:
            continue
        while t and re.match(r"[A-Za-z_]\w*=", t[0]):
            t = t[1:]
        if not t:
            continue
        head = os.path.basename(t[0])
        if head == "cd" and len(t) > 1:
            eff = real(t[1], eff)
            continue
        rest = " ".join(t)
        if head == "fml" and not locked and t[1:2] in (["hold"], ["answer"], ["inbox"]):
            if t[1:] not in (["inbox", "list"], ["inbox", "receipts"]):
                deny("home writes require the supervisor lock")
        # the captain-only controls
        if head == "fml" and len(t) > 1 and (t[1] in ("allow-edit",) or (t[1] == "lock" and "release" in t) or "--force" in t):
            deny("`fml allow-edit`, `fml lock release` and `fml --force` are the captain's controls; run them in a normal terminal, not through the supervisor.")
        if ".fml-exceptions" in rest or ".fml-managed" in rest:
            deny("the supervisor's edit exceptions and managed-file records are the captain's to change.")
        orch = None
        if head == "orca":
            pair = tuple(t[1:3])
            if pair == ("workspace", "cleanup") and "run" in t:
                deny("bulk cleanup bypasses the supervisor lock and landed check")
            if not locked and (pair in {("agent", "launch"), ("agent", "send")} or
                    t[1:2] in (["account"], ["automations"], ["repo"], ["reference"], ["project"]) and
                    t[2:3] not in (["list"], ["show"], ["find"], ["runs"], ["setups"]) or
                    pair == ("orchestration", "check") and not {"--peek", "--all"}.intersection(t)):
                deny("this session does not hold the supervisor lock")
            if len(t) > 2 and t[1] == "orchestration":
                orch = t[2]
                if orch in ("worker-list", "inbox") and "--help" not in t:
                    scoped = any(flag == "--run" and re.fullmatch(KEY, value) or
                                 orch == "inbox" and flag == "--terminal" and re.fullmatch("run:" + KEY, value)
                                 for flag, value in zip(t, t[1:]))
                    if not scoped:
                        deny("specify --run ID or inbox --terminal run:ID from this home to avoid a host-wide read")
            if orch in ORCH_WRITE or (len(t) > 2 and t[1] in ("worktree", "terminal") and t[2] in ("create", "rm", "set", "send", "close", "split")):
                if not locked:
                    deny("this session does not hold the supervisor lock (`fml context` says READ-ONLY): no dispatch, steering, landing or cleanup here.")
            if "--force" in t:
                deny("hard rule 3: never force a teardown; a refusal is a captain hold, not a `--force`.")
            if len(t) > 2 and t[1] == "worktree" and t[2] == "rm":
                worktree_gate(t)
            if len(t) > 2 and t[1] == "terminal" and t[2] == "send":
                deny("never type into another terminal; steer workers with `orchestration send`.")
            if orch in ("worker-start", "send", "reply", "dispatch", "task-create", "gate-resolve"):
                text = brief_text(t, eff)
                ship = re.search(r"^[ \t]*ship\b", text, re.M | re.I)
                promote = orch == "send" and ("--subject=promote" in t or ("--subject", "promote") in zip(t, t[1:]))
                if promote and not ship:
                    deny("promotion needs a ship brief")
                if (orch in ("worker-start", "task-create") and "--task" not in t or
                        orch in ("dispatch", "worker-start") and ship or promote):
                    brief_gate(text, t)
                landing_gate(text)
        if head == "git" or (head in ("gh", "gh-axi") and GH_MUTATING.search(rest)):
            args, repo = t[1:], eff
            while args and args[0].startswith("-"):
                flag = args.pop(0)
                if flag in ("-C", "-c", "--git-dir", "--work-tree", "--config-env") and args:
                    value = args.pop(0)
                    if flag == "-C":
                        repo = real(value, repo)
            verb = args[0] if args else ""
            if head == "git" and repo == LITE and args == ["pull", "--ff-only"] and locked and (
                    t[1:] == args or t[1:2] == ["-C"] and t[3:] == args):
                continue  # /update-lite on the captain's word: fast-forward the firstmate-lite checkout only
            after = t[t.index(verb) + 1:] if verb in t else []
            reads = {"branch": ("--list", "-l", "--show-current", "-a", "-r", "-v", "-vv", "--contains", "--merged"),
                     "tag": ("-l", "--list"), "worktree": ("list",), "stash": ("list", "show")}
            if verb in reads and after and after[0] in reads[verb] and not set(after).intersection({"-D", "-d", "-m", "-M", "--delete", "--move", "-f", "--force"}):
                continue  # read-only form of a verb that can also change state
            if head != "git" or verb in GIT_MUTATING:
                deny("hard rules 1 and 2: the supervisor runs no state-changing git or gh command. Workers commit, push and land; the captain names what may merge.")
        if head in ("npm", "pnpm", "yarn") and "publish" in t:
            deny("hard rule 2: never publish; the captain's explicit word and a worker do that.")
        # shell writes: filesystem verbs, sed -i / perl -i, and redirections
        writes = []
        if head in FS_MUTATING or (head in ("sed", "perl") and any(re.match(r"-[a-zA-Z]*i", a) for a in t[1:])):
            writes += [a for a in t[1:] if a and not a.startswith("-") and (head not in ("sed", "perl") or os.path.isabs(a) or os.path.exists(real(a, eff)))]
        for match in REDIRECT.finditer(data_seg):
            if match[1]:
                writes.extend(toks(match[1]))
        for w in writes:
            p = real(w, eff)
            if under(p, str(DATA)) or under(p, str(STATE)):
                if not locked:
                    deny("home writes require the supervisor lock")
                if protected_record(p):
                    deny("protected supervisor record")
                continue
            if any(under(p, pr) for pr in protected):
                deny(f"hard rule 1: {w} is inside a project clone; the supervisor never edits projects. Dispatch an Orca worker.")
            if under(p, str(HOME)):
                deny(f"{w} is part of the supervisor's own contract, not its data/ or state/; change it through the repo, not the session.")
        if not writes and head in ("sed", "perl") and any(under(real(a, eff), pr) for a in t[1:] if not a.startswith("-") for pr in protected) and any(re.match(r"-[a-zA-Z]*i", a) for a in t[1:]):
            deny("hard rule 1: in-place edit of a project file.")


def agy_pretool(payload):
    call = payload.get("toolCall") or {}
    tool = call.get("name") or payload.get("tool_name") or payload.get("toolName")
    args = call.get("args") or {}
    if tool in ("invoke_subagent", "define_subagent"):
        deny("Dispatch an Orca worker instead of a native subagent.")
    if not tool or tool in ("run_command", "bash", "Bash"):
        command = (args.get("CommandLine") or args.get("command")
                   or (payload.get("toolInput") or {}).get("command")
                   or (payload.get("tool_input") or {}).get("command"))
        if isinstance(command, str) and command:
            check_bash(command, args.get("Cwd") or payload.get("cwd") or os.getcwd())


def pretool(payload):
    tool, inp = payload.get("tool_name", ""), payload.get("tool_input") or {}
    cwd = payload.get("cwd") or os.getcwd()
    if tool in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
        check_edit_tool(tool, inp, cwd)
    elif tool == "apply_patch":  # Codex's edit tool carries the patch text
        for f in re.findall(r"^\*\*\* (?:(?:Update|Add|Delete) File|Move to): (.+)$", str(inp.get("command", "")), re.M):
            check_edit_tool(tool, {"file_path": f.strip()}, cwd)
    elif tool == "Bash" or (tool in ("shell", "local_shell") and inp.get("command")):
        c = inp.get("command", "")
        check_bash(" ".join(c) if isinstance(c, list) else c, cwd)


# ------------------------------------------------------------ record keeping

BOOK = DATA / "backlog.md"
INBOX = STATE / "inbox"
HELD, OPEN = "## Held for captain", "## Open work"
KEY = r"[a-zA-Z0-9][a-zA-Z0-9._-]*"


def read(path):
    try:
        return path.read_text()
    except FileNotFoundError:
        return ""


def rows(lines):
    section = ""
    for i, line in enumerate(lines):
        if line.startswith("## "):
            section = line
        m = re.match(rf"- \[({KEY})\] (.*)", line)
        if m:
            yield i, section, m[1], m[2]


def until(body):
    m = re.search(r"(?:^| )until=(\S+)", body)
    if m:
        try:
            return date.fromisoformat(m[1])
        except ValueError:
            return date.min  # invalid deferrals demand attention


def update_book(action, key, text, target=OPEN, defer=None):
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / ".backlog.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lines = read(BOOK).splitlines()
        matches = [r for r in rows(lines) if r[2] == key]
        if action == "record" and matches:
            return
        if len(matches) > 1 or (matches and matches[0][1] not in (OPEN, HELD)):
            deny("duplicate or retired id")
        if action == "answer" and (not matches or matches[0][1] != HELD or text.strip() == "reconcile"):
            deny("need a held id and an actual answer")
        if matches:
            i, _, _, old = matches[0]
            lines.pop(i)
            old = re.sub(r"^until=\S+ ", "", old)
            if action == "answer":
                text = old + " answer: " + json.dumps(text, ensure_ascii=False)
            elif old != text:
                text = text + " | " + old
        if defer:
            text = f"until={date.fromisoformat(defer)} {text}"
        if target == "## Done":
            target = next((s for s in lines if s.startswith("## Done")), target)
        if target not in lines:
            lines.extend(["", target])
        lines.insert(lines.index(target) + 1, f"- [{key}] {text}")
        temp = BOOK.with_suffix(".new")
        temp.write_text("\n".join(lines) + "\n")
        temp.replace(BOOK)


def pending():
    return [p for p in sorted(INBOX.glob("*.note")) if not p.with_suffix(".reply").exists()]


def records(args):
    verb, *rest = args
    if (verb != "inbox" or rest[:1] == ["reply"]) and not holds_lock():
        deny("this session does not hold the supervisor lock")
    if verb == "inbox":
        if rest in (["list"], ["receipts"]):
            files = pending() if rest == ["list"] else sorted(INBOX.glob("*.reply"))
            for path in files:
                print(path.stem, path.read_text())
            return
        if len(rest) == 2 and rest[0] == "note" and rest[1].strip():
            INBOX.mkdir(parents=True, exist_ok=True)
            key = str(time.time_ns())
            tmp = INBOX / (key + ".tmp")
            tmp.write_text(rest[1])
            tmp.rename(tmp.with_suffix(".note"))
            print(key)
            return
        if rest and rest[0] == "reply":
            args = rest[1:]
            literal = args[:1] == ["--"]
            if literal:
                args = args[1:]
            if not args or not args[0].isdigit():
                deny("reply needs a numeric note id")
            key, *words = args
            if not literal and words[:1] == ["--"]:
                literal, words = True, words[1:]
            if not words or (not literal and (words[0] == "-h" or words[0].startswith("--"))):
                deny("use reply ID -- TEXT for literal options")
            path = INBOX / (key + ".note")
            if path not in pending():
                deny("unknown or handled note")
            if not literal and words[0] == "-":
                if len(words) != 1:
                    deny("stdin marker must stand alone")
                body = sys.stdin.read()
            else:
                body = " ".join(words)
            if not body.strip():
                deny("empty reply")
            with path.with_suffix(".reply").open("x") as reply:
                reply.write(body)
            print("handled", path.stem)
            return
        deny("usage: fml inbox note TEXT | list | reply [--] ID [--] TEXT... | reply ID - | receipts")
    parser = argparse.ArgumentParser(prog="fml " + verb)
    parser.add_argument("id")
    parser.add_argument("text")
    if verb == "hold":
        parser.add_argument("--until")
    else:
        parser.add_argument("--release", action="store_true")
    a = parser.parse_args(rest)
    if not re.fullmatch(KEY, a.id) or not a.text.strip() or len(a.text.splitlines()) != 1:
        deny("need an id and one line of text")
    if verb == "hold":
        update_book(verb, a.id, a.text.strip(), HELD, a.until)
    else:
        update_book(verb, a.id, a.text, OPEN if a.release else "## Done")
    print(verb, a.id)


def backlog_context():
    lines = read(BOOK).splitlines()
    hidden = {i for i, _, _, body in rows(lines) if (until(body) or date.min) > date.today()}
    if hidden:
        print(f"{len(hidden)} deferred, see data/backlog.md")
    show = False
    for i, line in enumerate(lines):
        if line.startswith("## "):
            show = line in (HELD, OPEN)
            remaining = 4800
        if show and i not in hidden:
            remaining -= len(line.encode()) + 1
            if remaining < 0:
                print("[section truncated, open data/backlog.md]")
                show = False
            else:
                print(line)
    notes = pending()
    if notes:
        print(len(notes), "pending notes (fml inbox list):", *(p.stem for p in notes[:8]))


def posttool(payload):
    """Every worker-start leaves a backlog line, written by code, before the model can forget."""
    inp = payload.get("tool_input") or {}
    cmd = inp.get("command", "") if isinstance(inp.get("command", ""), str) else ""
    if "orchestration" not in cmd or "worker-start" not in cmd or not holds_lock():
        return
    resp = json.dumps(payload.get("tool_response", ""))  # real output is `dispatchId=ctx_.. taskId=..`; --json output is JSON
    ids = {k: (re.search(k + r"\W{0,6}([A-Za-z][A-Za-z0-9_]+)", resp) or [None, ""])[1] for k in ("dispatchId", "taskId", "runId")}
    if not ids["dispatchId"]:
        return
    line = (f"auto-recorded {time.strftime('%Y-%m-%d %H:%M')}: worker started. "
            f"owner: {ids['runId']} / {ids['taskId']} / {ids['dispatchId']}. next: supervisor, edit this line (project, mode, outcome).")
    update_book("record", ids["dispatchId"], line)


def userprompt(payload):
    if not holds_lock():
        return
    p = (payload.get("prompt") or "").strip()
    if not p or p.startswith("[fml watch]") or re.match(r"You have \d+ orchestration message", p):
        return  # Orca and watcher wake-ups are not the captain
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "captain-log.md", "a") as f:
        f.write(f"- {int(time.time())} {time.strftime('%Y-%m-%dT%H:%M:%S')} {' '.join(p.split())[:600]}\n")


# ------------------------------------------------------------------ watcher

def orca_json(*args, timeout=30):
    try:
        out = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=timeout).stdout
        return json.loads(out).get("result") or {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def age_seconds(text):
    m = re.match(r"\s*(\d+)\s*(s|m|h|d)", text or "")
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)] if m else None


def idle_seconds(info, now, first_seen):
    # Orca's concise lastActivity can predate the assignment on a reused terminal.
    started = (info.get("dispatch") or {}).get("dispatchedAt")
    evidence = (info.get("projection") or {}).get("evidence") or {}
    observed = evidence.get("lastObservedAt")
    if started:
        try:
            stamp = datetime.strptime(started, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
            if isinstance(observed, (int, float)):
                return now - max(stamp, observed / 1000)
            return now - max(stamp, first_seen)
        except (ValueError, TypeError):
            return now - first_seen
    age = age_seconds(info.get("lastActivity"))
    return now - first_seen if age is None else age


def review_change(body):
    """A reference links a review, but watch-pr only targets a bot chat."""
    review = re.search(r"\breview=https://github\.com/([\w.-]+/[\w.-]+)/pull/([1-9]\d*)@([a-f0-9]{40})\b", body)
    if not review:
        return
    repo, number, sha = review.groups()
    try:
        state = subprocess.check_output(
            ["gh-axi", "api", f"/repos/{repo}/pulls/{number}", "--jq",
             'if .merged then "merged" elif .state == "closed" then "closed" else .head.sha end'],
            stderr=subprocess.PIPE, text=True, timeout=5).strip()
        if state != sha:
            return state if state in ("merged", "closed") else "head changed"
        checks = subprocess.run(["gh-axi", "pr", "checks", number, "-R", repo], capture_output=True, timeout=5)
        return {0: "green", 8: "pending"}.get(checks.returncode, "checks failed or unavailable")
    except (OSError, subprocess.SubprocessError):
        return "unverified"


def work_snapshot():
    """Never list unscoped workers or consume the supervisor's messages."""
    current = orca_json("orchestration", "run-current").get("runId")
    runs = {current} if current else set()
    due = {f"note {p.stem}" for p in pending() if p.stem.isdigit()}
    for _, section_name, key, body in rows(read(BOOK).splitlines()):
        if section_name not in (HELD, OPEN):
            continue
        when = until(body)
        if when and when > date.today():
            continue
        owner = re.search(r"owner: (run_[\w-]+) /", body)
        if owner:
            runs.add(owner[1])
        change = review_change(body)
        if change:
            due.add(f"review {key} {change}")
        elif when or (section_name == OPEN and not owner and not re.search(r"\bowner:\s+\S", body)):
            due.add(f"review {key}")
    workers = []
    for run in runs:
        tasks = orca_json("orchestration", "task-list", "--run", run, "--ready")
        for task in tasks.get("tasks", []):
            key = task.get("taskId") or task.get("id")
            if key and re.fullmatch(KEY, key):
                due.add(f"ready {key}")
        args = ["orchestration", "worker-list", "--run", run]
        seen = set()
        while True:
            page = orca_json(*args)
            workers.extend(page.get("workers", []))
            cursor = page.get("nextCursor")
            if not cursor or cursor in seen:
                break
            seen.add(cursor)
            args = args[:4] + ["--cursor", cursor]
    return due, workers


def watch():
    sup = int(os.environ.get("FML_SUP_PID") or 0)
    handle = os.environ.get("ORCA_TERMINAL_HANDLE", "")
    tick = float(os.environ.get("FML_WATCH_TICK") or 60)
    stall = float(os.environ.get("FML_STALL_SECS") or 600)
    first, woke = {}, {}
    pf = STATE / "watch.pid"
    notified = set()
    while alive(sup) and handle and lock_pid() == sup:
        due, workers = work_snapshot()
        notified.intersection_update(due)
        alerts = sorted(due - notified)
        stale = []
        for w in workers:
            d = w.get("dispatchId")
            if not d or w.get("state") in ("succeeded", "failed", "cancelled", "canceled", "abandoned") or w.get("liveness") == "exited":
                continue
            info = orca_json("orchestration", "worker-show", "--dispatch", d, "--full")
            now = time.time()
            first.setdefault(d, now)
            age = idle_seconds(info, now, first[d])
            if age >= stall and now - woke.get(d, 0) >= stall:
                elapsed = f"{int(age)}s" if age < 60 else f"{int(age // 60)}m"
                stale.append((d, f"{d} (idle {elapsed})"))
        if (alerts or stale) and alive(sup) and lock_pid() == sup:
            message = "[fml watch] Not a captain message. "
            if alerts:
                message += "Check fml context and fml inbox list: " + ", ".join(alerts) + ". "
            if stale:
                message += "No activity from: " + "; ".join(note for _, note in stale)
                message += ". Run orca orchestration worker-show --dispatch <id> for each. Stay silent for a declared wait."
            sent = subprocess.run(["orca", "terminal", "send", "--terminal", handle, "--enter", "--text", message],
                                  capture_output=True)
            if sent.returncode == 0:
                notified = due
                woke.update({d: time.time() for d, _ in stale})
        time.sleep(tick)
    try:
        if pf.read_text().split()[0] == str(os.getpid()):
            pf.unlink()
    except (OSError, IndexError):
        pass


def ensure(sup=None):
    sup = sup or int(os.environ.get("FML_SUP_PID") or 0) or lock_pid()
    if not (sup and alive(sup) and os.environ.get("ORCA_TERMINAL_HANDLE")):
        return
    pf = STATE / "watch.pid"
    try:
        wpid, spid = pf.read_text().split()[:2]
        if alive(wpid) and spid == str(sup):
            return
    except (OSError, ValueError):
        pass
    STATE.mkdir(parents=True, exist_ok=True)
    p = subprocess.Popen([sys.executable, "-I", os.path.realpath(__file__), "watch"], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         env={**os.environ, "FML_SUP_PID": str(sup)})
    pf.write_text(f"{p.pid} {sup}\n")


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "holds-lock":
        sys.exit(0 if holds_lock() else 1)
    if cmd == "owner-alive":
        sys.exit(0 if seatbelt_owner(require_ancestor=False) else 1)
    if cmd == "acquire":
        try:
            print(acquire(int(argv[2]), argv[3], argv[4] == "1"))
        except (OSError, ValueError, OverflowError) as exc:
            print(f"fml: {exc}", file=sys.stderr)
            sys.exit(75)
        return
    if cmd == "session-start":
        print(session_start())
        return
    if cmd == "backlog":
        return backlog_context()
    if cmd in ("hold", "answer", "inbox", "verify"):
        try:
            if cmd == "verify":
                verify(argv[2:])
                print(*argv[2:])
                return
            return records(argv[1:])
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            deny(str(exc))
    if cmd == "watch":
        return watch()
    if cmd == "ensure":
        return ensure()
    if cmd == "hook" and len(argv) > 2:
        ev = argv[2]
        agy = argv[3:] == ["--agy"]
        if agy and ev == "sessionstart":
            # bin/fml already claimed before producing this context.
            context = sys.stdin.read()
            if holds_lock():
                ensure(lock_pid())
            print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": context}}]} if context else {}))
            return
        try:
            payload = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            return  # malformed transport fails open, like Firstmate's hooks
        if ev == "pretool":
            if agy:
                agy_pretool(payload)
            else:
                pretool(payload)
        elif ev == "posttool":
            posttool(payload)
        elif ev == "userprompt":
            userprompt(payload)
        elif ev in ("sessionstart", "stop"):
            # The two SessionStart commands may run in either order.
            if ev == "sessionstart" and not holds_lock():
                session_start()
            if holds_lock():
                ensure(lock_pid())
        return
    sys.stderr.write(__doc__ or "")
    sys.exit(64)


if __name__ == "__main__":
    main(sys.argv)
