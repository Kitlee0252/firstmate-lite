#!/usr/bin/env python3
# Adapted from Firstmate (Kun Chen, MIT), bin/fm-{session-lock-lib,agy-process-lib,
# sessionstart-agy,arm-pretool-check,cd-pretool-check,subagent-pretool-check}.sh.
"""fml-guard: the deterministic half of firstmate-lite, enforced by code instead of by the model.

Run through `fml` (`fml hook <event>`, and the home watcher `fml` starts at launch). Stdlib only.

  hook pretool       PreToolUse   deny by exit 2 + stderr (Claude, Codex) or JSON on stdout (--agy):
                                  session lock, project edits,
                                  merge/publish, worktree teardown safety, Land order verification and away local-only refusal
  hook posttool      PostToolUse  record every worker-start in data/backlog.md
  hook sessionstart  SessionStart / Stop  claim a free session lock (SessionStart only), then make sure
                                  the home watcher is alive (backstop)
  ensure             start the home watcher unless it is already running (called by fml at launch)
  watch              the home watcher: wake the supervisor's Orca terminal about stalled workers

Env: FML_HOME (home dir), ORCA_PANE_KEY, ORCA_TERMINAL_HANDLE, FML_WATCH_TICK / FML_STALL_SECS (watcher timing).
"""
import argparse
import errno
import hashlib
import importlib.util
import io
from urllib.parse import quote
import shutil
from contextlib import contextmanager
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


def _load_sibling(name):
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


fml_rules = _load_sibling("fml_rules")
fml_memory = _load_sibling("fml_memory")
fml_state = _load_sibling("fml_state")
fml_dispatch = _load_sibling("fml_dispatch")

ORCH_WRITE = {
    "worker-start", "send", "reply", "worker-stop", "worker-abandon", "worker-release", "worker-keep-open",
    "coordinator-start", "coordinator-stop", "dispatch", "task-create", "task-update", "gate-create", "gate-resolve", "deny", "reset", "run-create", "run-use",
}
GIT_MUTATING = {
    "fetch", "init", "clone", "commit", "push", "merge", "rebase", "reset", "checkout", "switch", "add", "rm", "mv", "tag", "stash",
    "cherry-pick", "revert", "apply", "am", "clean", "restore", "pull", "branch", "worktree", "commit-tree", "update-ref",
}
GH_MUTATING = re.compile(r"\bpr\s+(merge|create|close|edit|ready|review|reopen)\b|\brelease\s+create\b|\bapi\b.*(-X|--method)\s*(POST|PUT|PATCH|DELETE)", re.I)
ORCA_COMMANDS = {"orchestration", "worktree", "workspace", "terminal", "agent", "account", "automations",
                 "repo", "reference", "project"}
FS_MUTATING = {"rm", "mv", "cp", "mkdir", "rmdir", "touch", "chmod", "chown", "ln", "install", "tee", "truncate", "dd", "patch", "rsync"}
TMP_ROOTS = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")


def real(p, cwd=None):
    p = os.path.expanduser(str(p))
    if not os.path.isabs(p):
        p = os.path.join(cwd or os.getcwd(), p)
    return os.path.realpath(p)


def under(p, root):
    return p == root or p.startswith(root.rstrip("/") + "/")


@contextmanager
def mutex(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def publish(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        try:
            tmp.write(text + "\n")
            tmp.flush()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def process_identity(pid):
    """Return (start identity, parent). Empty means gone, None means unknown."""
    if not 0 < pid <= 2147483647:
        return None, None
    try:
        if sys.platform == "linux":
            boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            try:
                row = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
            except FileNotFoundError:
                # hidepid can mask a live process.
                os.kill(pid, 0)
                return None, None
            if row[0] in (b"Z", b"X"):
                return "", None
            if boot:
                return f"{boot}:{int(row[19])}", int(row[1])
        if sys.platform == "darwin":
            # PROC_PIDTBSDINFO is available even when Seatbelt denies ps and signals.
            import ctypes
            import struct
            info = struct.Struct("=12I48s6I2Q")
            buf = ctypes.create_string_buffer(info.size)
            query = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pidinfo
            query.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
            ctypes.set_errno(0)
            if query(pid, 3, 0, buf, info.size) != info.size:
                if ctypes.get_errno() == errno.ESRCH:
                    return "", None
                os.kill(pid, 0)
                return None, None
            flags, status, _, actual, parent, *_, started, usec = info.unpack(buf)
            if actual == pid and status == 5:
                return "", None
            if actual == pid and started and not flags & 4:
                return f"{started}:{usec:06d}", parent
    except ProcessLookupError:
        return "", None
    except (OSError, ValueError, IndexError, AttributeError, OverflowError):
        pass
    return None, None


def identity_state(pid, expected):
    actual, _ = process_identity(pid)
    if actual is None:
        return "unknown"
    if not actual or (expected and actual != expected):
        return "stale"
    return "live" if expected else "unknown"


def read_owner():
    if LOCK.is_symlink() or (LOCK.exists() and not LOCK.is_file()):
        raise ValueError("session lock is not a regular file")
    try:
        raw = LOCK.read_text().rstrip("\n")
    except FileNotFoundError:
        return None
    fields = raw.split(" ", 5)
    if len(fields) in (3, 6) and re.fullmatch("[1-9][0-9]{0,9}", fields[0]) and fields[1] in (
            "claude", "codex", "agy", "gemini"):
        if len(fields) == 3 and fields[2].isdigit():
            return int(fields[0]), fields[1], None, raw, None
        if (len(fields) == 6 and fields[2] == "v2" and
                re.fullmatch(r"(?:\d+|[a-f0-9-]{36}):\d+", fields[3]) and
                re.fullmatch("[a-f0-9]{32}", fields[4]) and "\n" not in raw and
                (fields[5] == "-" or fields[5].startswith("/"))):
            return int(fields[0]), fields[1], fields[3], raw, fields[5]
    raise ValueError("invalid session lock record; confirm no supervisor is running before release")


def current_owner():
    try:
        return read_owner()
    except (OSError, ValueError):
        return None


def ancestor(pid):
    current = os.getppid()
    for _ in range(12):
        if not current or current <= 1:
            break
        if current == pid:
            return True
        _, current = process_identity(current)
    return False


def holds_lock():
    owner = current_owner()
    return bool(owner and ancestor(owner[0]) and identity_state(owner[0], owner[2]) == "live"
                and owner == current_owner())


def acquire(pid, harness, force=False):
    STATE.mkdir(parents=True, exist_ok=True)
    with mutex(STATE):
        if not ancestor(pid) or harness not in ("claude", "codex", "agy", "gemini"):
            raise ValueError("unverified supervisor ancestry")
        if LOCK.is_symlink() or (LOCK.exists() and not LOCK.is_file()):
            raise ValueError("session lock is not a regular file")
        if not force:
            owner = read_owner()
            if owner:
                state = identity_state(owner[0], owner[2])
                if state == "live" and owner[:2] == (pid, harness):
                    return owner[3]
                if state != "stale":
                    raise ValueError(f"supervisor session already active or unknown (pid {owner[0]}). "
                                     "Stay read-only or use --force only after checking for another writer.")
        started, _ = process_identity(pid)
        if not started:
            raise ValueError("cannot verify supervisor start identity")
        stamp = f"{pid} {harness} v2 {started} {os.urandom(16).hex()} {resolve_cli() or '-'}"
        publish(LOCK, stamp)
        return stamp


def lock_command(action):
    if action == "release":
        STATE.mkdir(parents=True, exist_ok=True)
        with mutex(STATE):
            print("warning: releasing a live lock risks two writers", file=sys.stderr)
            LOCK.unlink(missing_ok=True)
            print("released")
        return
    if action != "status":
        deny("usage: fml lock status|release")
    try:
        owner = read_owner()
    except (OSError, ValueError) as exc:
        print(exc)
        sys.exit(1)
    state = identity_state(owner[0], owner[2]) if owner else "stale"
    if state == "stale":
        print("unlocked")
    elif state == "unknown":
        print("locked: unknown identity; read-only")
        sys.exit(1)
    else:
        print(f"locked: {owner[0]} {owner[1]} v2")


def session_lines_text(hook):
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        session_line(hook)
    finally:
        sys.stdout = old
    return buf.getvalue()


def context_command(hook):
    out = fml_memory.render_context(
        HOME, DATA, STATE, fml_rules, session_lines_text, until, pending, fml_state.scan_intents, hook=hook
    )
    sys.stdout.write(out)


def migrate_command(args):
    parser = argparse.ArgumentParser(prog="fml migrate")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", "--plan", dest="dry_run", action="store_true")
    group.add_argument("--apply", action="store_true")
    group.add_argument("--rollback", action="store_true")
    parser.add_argument("--backlog", action="store_true")
    parser.add_argument("--backup")
    parser.add_argument("--force", action="store_true")
    a = parser.parse_args(args)
    if not (a.dry_run or a.apply or a.rollback):
        a.dry_run = True
    if a.apply or a.rollback:
        try:
            owner = read_owner()
        except (OSError, ValueError) as exc:
            print(f"fml migrate: {exc}", file=sys.stderr)
            sys.exit(75)
        if owner and identity_state(owner[0], owner[2]) != "stale" and not holds_lock():
            print(
                f"fml migrate: active or unknown supervisor lock (pid {owner[0]}); "
                "stop the active supervisor session before migrating.",
                file=sys.stderr,
            )
            sys.exit(75)
    try:
        if a.backlog:
            if a.dry_run:
                plan = fml_state.plan_backlog_migration(DATA, STATE)
                sys.stdout.write(fml_state.format_backlog_dry_run(plan))
                sys.exit(0)
            if a.apply:
                sys.exit(fml_state.apply_backlog_migration(DATA, STATE))
            sys.exit(fml_state.rollback_backlog_migration(DATA, STATE, backup_arg=a.backup, force=a.force))
        if a.dry_run:
            plan = fml_memory.plan_migration(DATA, STATE, fml_rules)
            sys.stdout.write(fml_memory.format_dry_run(plan))
            sys.exit(3 if plan["conflicts"] else 0)
        if a.apply:
            sys.exit(fml_memory.apply_migration(DATA, STATE, fml_rules))
        sys.exit(fml_memory.rollback_migration(DATA, STATE, backup_arg=a.backup, force=a.force))
    except (OSError, ValueError) as exc:
        print(f"fml migrate: {exc}", file=sys.stderr)
        sys.exit(1)


def session_line(hook):
    reason = "no verified supervisor lock"
    if hook and not holds_lock():
        reason = session_start() or reason
    owner = current_owner()
    if owner and holds_lock():
        print(f"--- SESSION: holds the supervisor lock (pid {owner[0]})")
    else:
        if owner and identity_state(owner[0], owner[2]) != "stale":
            reason = f"another supervisor (pid {owner[0]}) or unknown identity"
        print(f"--- SESSION: READ-ONLY ({reason}). No dispatch, steering, landing or cleanup here. "
              "Answer from records only. Use the holder or start a fresh session in the home with trusted hooks.")
    print_mode()


def harness_name(command, args):
    # Like Firstmate, match executable paths (including native Claude versions)
    # and interpreter script names, never a harness mentioned in a prompt.
    path, rest = Path(command.lower()), args[1:]
    # Linux comm names a shebang script, while argv[0] names its interpreter.
    interpreters = ("node", "python", "python3", "sh", "bash")
    if (path.name in interpreters or Path(args[0].lower()).name in interpreters) and len(args) > 1:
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


def projects():
    """[(realpath, yolo_on)] from the single authoritative registry (data/projects.md > data/captain.md)."""
    try:
        entries, _ = fml_rules.load_projects(DATA, strict=False)
        return [(e.canonical_path, e.yolo) for e in entries]
    except OSError:
        return []
    except ValueError as exc:
        deny(str(exc))


def deny(why):
    if sys.argv[1:] == ["hook", "pretool", "--agy"]:
        print(json.dumps({"decision": "deny", "reason": why}))
        sys.exit(0)
    sys.stderr.write(f"fml guard: {why}\n")
    sys.exit(2)


# ---------------------------------------------------------------- PreToolUse

def protected_record(p):
    return (p in {str(STATE / name) for name in ("session.lock", "watch.pid", ".watch", ".intents.lock")}
            or under(p, str(INBOX)) or under(p, str(STATE / "intents")))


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
    if path and not isinstance(path, str):
        raise _MalformedHookPayload("file_path")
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
    captain = read(DATA / "captain.md")
    for heading in fml_rules.STANDING_RULE_SECTIONS:
        body = fml_rules.section_body(captain, heading).rstrip("\n")
        if body and body not in text:
            deny(f"missing standing brief rule section: ## {heading} (build the brief with fml brief build)")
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
    try:
        entries, _ = fml_rules.load_projects(DATA)
        entry = fml_rules.resolve_project(entries, project) if project.startswith("/") else None
    except (OSError, ValueError):
        entry = None
    if not entry or not re.fullmatch("[a-f0-9]{40}", sha):
        deny("need one registered project and a full SHA")
    mode = delivery_policy(entry.as_row())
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


def landing_gate(text):
    stripped = text.strip()
    lines = [toks(line) for line in stripped.splitlines()]
    if not any(line[:1] == ["Land"] and (len(lines) == 1 or (len(line) > 1 and line[1].startswith("/"))) for line in lines):
        return
    parts = toks(stripped)
    if len(parts) not in (5, 6) or parts[0] != "Land" or "\n" in stripped:
        deny("hard rule 2: send only Land PROJECT BASE BRANCH SHA [PR_URL] after review")
    if len(parts) == 5 and (STATE / "afk.md").exists():
        deny("hard rule 2: local-only landing waits for the captain's return")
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


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_git(path, *args):
    return subprocess.check_output(["git", "--no-optional-locks", "--no-replace-objects",
                                    "-C", path, *args], stderr=subprocess.PIPE, text=True, timeout=8).strip()


def clean_checkout(path):
    require(check_git(path, "rev-parse", "--show-toplevel") == str(path), "not a checkout root")
    require(not check_git(path, "-c", "core.fsmonitor=false", "status", "--porcelain",
                          "-uall", "--ignored", "--ignore-submodules=none"), "dirty or ignored files")
    for entry in check_git(path, "ls-files", "-s", "-z").split("\0"):
        if entry.startswith("160000 "):
            child = path / entry.split("\t", 1)[1]
            require(child.resolve() == child and child.is_dir(), "unknown submodule")
            clean_checkout(child)


def check_archive(task, record):
    owners, files = record["pendingOwners"], record["files"]
    require(record["archived"] is True and isinstance(owners, list) and all(map(identifier, owners)),
            "unconfirmed archive or unowned decision")
    root = DATA / "reports" / task
    require(isinstance(files, dict) and "report.md" in files and root.resolve() == root, "missing report")
    report = (root / "report.md")
    for name, expected in files.items():
        path = root / name
        require(identifier(name) and path.resolve() == path and path.is_file(), "unsafe attachment")
        require(path.stat().st_size > 0 and expected == [path.stat().st_size, file_digest(path)],
                "archive mismatch")
    text = report.read_text()
    for target in re.findall(r"\]\(([^)]+)\)", text):
        require(target.startswith(("https://", "#")) or target in files, "missing linked evidence")
    require(all(name in text for name in files if name != "report.md"), "unreferenced attachment")
    require(set(p.name for p in root.iterdir()) == set(files), "archive inventory mismatch")


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def forge_query(repo, endpoint, fields):
    return subprocess.check_output(["gh-axi", "api", f"/repos/{repo}/{endpoint}", "--jq", fields],
                                   stderr=subprocess.PIPE, text=True, timeout=8).strip()


def check_delivery(project, base, mode, forge, record):
    head = record["head"]
    if mode == "local-only":
        require("pr" not in record, "unexpected PR")
        check_git(project, "merge-base", "--is-ancestor", head, "refs/heads/" + base)
        return
    require(mode in ("direct-PR", "no-mistakes") and re.fullmatch(r"[\w-]+/[\w.-]+", forge)
            and forge.split("/")[1] not in (".", ".."), "missing original forge")
    url = check_git(project, "remote", "get-url", "origin").removesuffix(".git")
    require(url in ("https://github.com/" + forge, "git@github.com:" + forge), "origin mismatch")
    ref, kind, tip = forge_query(forge, "git/ref/heads/" + quote(base, safe="/"),
                                 '[.ref,.object.type,.object.sha] | join(" ")').split()
    require(ref == "refs/heads/" + base and kind == "commit" and re.fullmatch("[a-f0-9]{40}", tip),
            "unknown base head")
    landed = head
    if "pr" in record:
        number = record["pr"]
        require(type(number) is int and number > 0, "invalid PR")
        fields = forge_query(forge, f"pulls/{number}",
                             '[.base.repo.full_name,.number,.base.ref,.head.ref,.head.sha,.merged,'
                             '.merge_commit_sha] | map(tostring) | join(" ")').split()
        require(len(fields) == 7 and fields[:6] == [forge, str(number), base, record["branch"], head, "true"]
                and re.fullmatch("[a-f0-9]{40}", fields[6]), "unverified merge")
        landed = fields[6]
    check_git(project, "merge-base", "--is-ancestor", landed, tip)


def cleanup_candidate(task):
    """Delivery and archive evidence only. Even a candidate never authorizes removal."""
    require(holds_lock() and identifier(task), "need supervisor lock and task")
    brief = STATE / "briefs" / (task + ".md")
    require(brief.resolve() == brief, "unsafe brief")
    lines = brief.read_text().splitlines()
    kind = lines[0]
    require(kind in ("ship", "scout"), "unknown task kind")
    entries, _ = fml_rules.load_projects(DATA)
    matches = [e.as_row() for e in entries if e.canonical_path in lines]
    require(len(matches) == 1, "ambiguous original clone")
    project = Path(matches[0][0])
    require(project.resolve() == project, "noncanonical project")
    base, = [line[6:] for line in lines if line.startswith("Base: ")]
    mode, = [line[10:] for line in lines if line.startswith("Delivery: ")]
    require(re.fullmatch(r"[\w./-]+", base) and not base.startswith("-"), "invalid base")
    check_git(project, "check-ref-format", "refs/heads/" + base)
    require(ship_mode(matches[0], "\n".join(lines)) == mode, "delivery policy changed")
    links = []
    for _, group, key, body in rows(read(BOOK).splitlines()):
        match = re.search(rf"\bowner: (run_[\w-]+) / {re.escape(task)} / ([\w-]+)\b", body)
        if match:
            links.append((match[1], match[2], key, body))
    run, dispatch, key, body = links[0]
    require(len(links) == 1 and dispatch == key, "ambiguous dispatch")
    record = json.loads(body.split(" cleanup=", 1)[1])
    require(record["dedicated"] is True and record["host"] == "local"
            and identifier(record["repoId"]) and identifier(record["instance"]), "unbound or shared")
    path = Path(record["path"])
    require(path.is_absolute() and path.resolve() == path and path != project, "not a dedicated checkout")
    require(check_git(project, "worktree", "list", "--porcelain", "-z").split("\0")[0] == "worktree " + str(project)
            and check_git(project, "rev-parse", "--path-format=absolute", "--git-common-dir")
            == check_git(path, "rev-parse", "--path-format=absolute", "--git-common-dir"), "wrong checkout")
    workspace = record["repoId"] + "::" + str(path)
    tree = orca_json("worktree", "show", "--worktree", "id:" + workspace, "--environment", "local")["data"]
    require(tree and all(tree["worktree"].get(k) == v for k, v in
                         dict(id=workspace, repoId=record["repoId"], instanceId=record["instance"],
                              path=str(path), isMain=False).items()), "workspace identity unknown")
    clean_checkout(path)
    require(record["branch"] != base and check_git(path, "symbolic-ref", "HEAD") == "refs/heads/" + record["branch"]
            and check_git(path, "rev-parse", "HEAD") == record["head"], "head or branch changed")
    if kind == "scout":
        check_archive(task, record)
        check_git(project, "merge-base", "--is-ancestor", record["head"], "refs/heads/" + base)
    else:
        forge = [line[7:] for line in lines if line.startswith("Forge: ")]
        check_delivery(project, base, mode, forge[0] if len(forge) == 1 else "", record)
    worker = orca_json("orchestration", "worker-show", "--dispatch", dispatch, "--environment", "local")["data"]
    require(worker and worker.get("runId") == run and worker.get("taskId") == task
            and worker.get("workspace") == workspace and not worker.get("handedOnTo")
            and worker.get("state") in ("succeeded", "failed") and worker.get("terminalState") == "released"
            and worker.get("liveness") not in ("live", "unverifiable", "unknown"),
            "release or dispatch identity unverified")
    require(holds_lock(), "supervisor changed")
    print("delivery candidate only; cleanup_deferred: ownership_race_unresolved")


INVENTORY_BUDGET = 3.0


def checkouts():
    out, deadline = [], time.monotonic() + INVENTORY_BUDGET
    for project, _ in projects():
        out.append(project)
        if not os.path.lexists(os.path.join(project, ".git")):
            continue
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        try:
            proc = subprocess.run(["git", "-C", project, "worktree", "list", "--porcelain"],
                                  capture_output=True, text=True, timeout=left)
        except (OSError, subprocess.TimeoutExpired):
            return None
        found = [real(line[9:]) for line in proc.stdout.splitlines() if line.startswith("worktree ")]
        if proc.returncode or not found:
            return None
        out += found
    return out


def touches_checkout(word, cwd, inv):
    if "found" not in inv:
        inv["found"] = checkouts()
    found = inv["found"]
    if found is None:
        return None
    glob = re.search(r"[*?[{]", word)
    literal = word[:glob.start()] if glob else word
    if glob and ".." in word[glob.start():]:
        return True
    p = real(literal or ".", cwd)
    partial = bool(glob) and literal and not literal.endswith("/")
    base = os.path.dirname(p) if partial else p
    return any(under(base, c) or under(c, base) and (not partial or c.startswith(p)) for c in found)


def _flag_values(tokens, flag):
    vals = []
    for i, tok in enumerate(tokens):
        if tok == flag and i + 1 < len(tokens):
            vals.append(tokens[i + 1])
        elif tok.startswith(flag + "="):
            vals.append(tok.split("=", 1)[1])
    return vals


def fetch_stored_spec(task_id, run_id=None):
    """Read the stored Task spec from Orca 1.4.305 `task-list --full` (`result.tasks[].spec`). Fail closed."""
    if not identifier(task_id) or (run_id is not None and not identifier(run_id)):
        deny("cannot resolve the stored task for rule verification; fail closed")
    listing = orca_json("orchestration", "task-list", *(("--run", run_id) if run_id else ()), "--full")["data"]
    for item in (listing or {}).get("tasks", []):
        if item.get("id") == task_id and isinstance(item.get("spec"), str) and item["spec"]:
            return item["spec"]
    deny("cannot fetch stored task spec from Orca; fail closed")


def orca_repos():
    """Registered Orca repos from the read-only Orca 1.4.305 `repo list --json` (`result.repos[]`)."""
    return (orca_json("repo", "list")["data"] or {}).get("repos")


def dispatch_target_gate(header, terminals):
    """A rule-checked worker terminal must be in its project's local worktree; a project-less scout outside every project."""
    if header["host"] != "local" or len(terminals) != 1:
        deny("rule-checked target needs exactly one resolvable local terminal; use worker-start --on for other hosts")
    reply = orca_json("terminal", "show", "--terminal", terminals[0])["data"]
    path = ((reply or {}).get("terminal") or {}).get("worktreePath")
    if header["project-id"] == fml_rules.NO_PROJECT:
        if not (isinstance(path, str) and path.startswith("/")):
            deny("cannot resolve the worker target worktree; fail closed")
        try:
            entries, _ = fml_rules.load_projects(DATA, strict=False)
            fml_rules._reject_registered_target(entries, None, "path:" + path)
        except (OSError, ValueError) as exc:
            deny(f"project-less scout dispatch refused: {exc}")
        return
    try:
        same = isinstance(path, str) and bool(path) and (
            check_git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
            == check_git(header["project-path"], "rev-parse", "--path-format=absolute", "--git-common-dir"))
    except (OSError, subprocess.SubprocessError):
        same = False
    if not same:
        deny("worker target is not a worktree of the rule block's project; fail closed")


def worker_record(dispatch_id):
    """Orca 1.4.305 `worker-show --full` (`result.dispatch` with `assigneeHandle`, `result.worker`). Fail closed."""
    data = orca_json("orchestration", "worker-show", "--dispatch", dispatch_id, "--full")["data"] if dispatch_id else None
    if data is None:
        deny("cannot verify target dispatch state before send; fail closed")
    return data


def dispatch_terminals(data):
    handle = (data.get("dispatch") or {}).get("assigneeHandle")
    return [handle] if isinstance(handle, str) and handle else []


def is_land_message(text):
    stripped = text.strip()
    lines = [toks(line) for line in stripped.splitlines()]
    return any(line[:1] == ["Land"] and (len(lines) == 1 or (len(line) > 1 and line[1].startswith("/"))) for line in lines)


def enforce_rule_admission(orch, t, eff):
    text = brief_text(t, eff)
    landing_gate(text)
    if is_land_message(text):
        return
    tiered_or_block = fml_rules.is_tiered_home(DATA) or ("<!-- FML-RULES-BEGIN" in text)

    def check_spec(spec_text, check_cli):
        if tiered_or_block or ("<!-- FML-RULES-BEGIN" in spec_text):
            try:
                return fml_rules.verify_brief(spec_text, t, DATA, delivery_policy, ship_mode, check_cli=check_cli,
                                              orca_repos=orca_repos)
            except (OSError, ValueError) as exc:
                deny(f"rule closure refused: {exc}")
        brief_gate(spec_text, t)
        return None

    if orch == "task-create":
        check_spec(text, check_cli=False)
        return
    if orch == "worker-start":
        tasks = _flag_values(t, "--task")
        retries = _flag_values(t, "--retry-of")
        runs = _flag_values(t, "--run")
        if retries:
            if len(retries) > 1 or not identifier(retries[0]):
                deny("worker-start --retry-of requires one valid dispatch id")
            try:
                fml_dispatch.check_retry_placement(
                    retries[0], _flag_values(t, "--on"), _flag_values(t, "--environment"), orca_json
                )
            except (OSError, ValueError) as exc:
                deny(str(exc))
        if tasks or retries:
            if len(tasks) != 1 or len(retries) > 1:
                deny("worker-start --task/--retry-of needs exactly one --task naming the stored Task")
            stored = fetch_stored_spec(tasks[0], run_id=runs[0] if len(runs) == 1 else None)
            header = check_spec(stored, check_cli=True)
        else:
            header = check_spec(text, check_cli=True)
        terminals = _flag_values(t, "--terminal")
        if header and terminals:
            dispatch_target_gate(header, terminals)
        return
    if orch == "dispatch":
        tasks = _flag_values(t, "--task")
        runs = _flag_values(t, "--run")
        if len(tasks) != 1:
            deny("orchestration dispatch requires one --task to verify stored rules")
        stored = fetch_stored_spec(tasks[0], run_id=runs[0] if len(runs) == 1 else None)
        header = check_spec(stored, check_cli=False)
        if header:
            dispatch_target_gate(header, _flag_values(t, "--to"))
        return
    if orch == "send":
        tos = _flag_values(t, "--to")
        target_dispatch = next((v.split(":", 1)[1] for v in tos if v.startswith("dispatch:") and v.split(":", 1)[1]), None)
        promote = "--subject=promote" in t or ("--subject", "promote") in zip(t, t[1:])
        if promote:
            if not re.search(r"^[ \t]*ship\b", text, re.M | re.I):
                deny("promotion needs a ship brief")
            header = check_spec(text, check_cli=False)
            if header:
                dispatch_target_gate(header, dispatch_terminals(worker_record(target_dispatch)))
            return
        scope_change = bool(re.search(r"(?im)^[ \t]*(surface|delivery|base)[ \t]*:", text))
        if target_dispatch and (tiered_or_block or scope_change):
            data = worker_record(target_dispatch)
            settled = {"succeeded", "failed", "cancelled", "canceled", "abandoned"}
            state = data.get("worker", data).get("state") or data.get("state")
            finished = (state in settled or data.get("terminalState") == "released"
                        or data.get("liveness") == "exited")
            if finished or scope_change or ("<!-- FML-RULES-BEGIN" in text):
                header = check_spec(text, check_cli=False)
                if header:
                    dispatch_target_gate(header, dispatch_terminals(data))


def brief_command(args):
    if not args or args[0] not in ("build", "verify"):
        deny("usage: fml brief build|verify ...")
    sub = args[0]
    if sub == "build":
        p = argparse.ArgumentParser(prog="fml brief build")
        target = p.add_mutually_exclusive_group(required=True)
        target.add_argument("--project")
        target.add_argument("--no-project", action="store_true")
        p.add_argument("--kind", required=True, choices=("ship", "scout"))
        p.add_argument("--body")
        p.add_argument("--out")
        p.add_argument("--base")
        p.add_argument("--worktree")
        p.add_argument("--repo")
        p.add_argument("--host", default="local")
        p.add_argument("--agent")
        p.add_argument("--model")
        p.add_argument("--effort")
        p.add_argument("--surface")
        a = p.parse_args(args[1:])
        if a.out:
            out = os.path.abspath(os.path.expanduser(a.out))
            if (not holds_lock() or os.path.islink(out) or os.path.isdir(out)
                    or not under(real(os.path.dirname(out)), real(STATE / "briefs"))):
                deny("fml brief build --out needs the supervisor lock and a regular file under state/briefs/")
        body_text = Path(a.body).read_text(encoding="utf-8") if a.body else ""
        rendered = fml_rules.build_brief(
            DATA, a.project, a.kind, body_text, delivery_policy, ship_mode,
            base=a.base, worktree=a.worktree, repo=a.repo, host=a.host,
            agent=a.agent, model=a.model, effort=a.effort, surface=a.surface, out_path=a.out,
            no_project=a.no_project, orca_repos=orca_repos,
        )
        if not a.out:
            sys.stdout.write(rendered)
        else:
            print(a.out)
        return
    p = argparse.ArgumentParser(prog="fml brief verify")
    p.add_argument("--file", required=True)
    p.add_argument("--base")
    p.add_argument("--worktree")
    p.add_argument("--repo")
    p.add_argument("--host")
    p.add_argument("--agent")
    p.add_argument("--model")
    p.add_argument("--effort")
    a = p.parse_args(args[1:])
    text = Path(a.file).read_text(encoding="utf-8")
    fake_tokens = ["worker-start"]
    for flag, val in (("--base-branch", a.base), ("--worktree", a.worktree), ("--repo", a.repo),
                      ("--environment", a.host), ("--agent", a.agent), ("--model", a.model), ("--effort", a.effort)):
        if val:
            fake_tokens += [flag, val]
    header = fml_rules.verify_brief(text, fake_tokens, DATA, delivery_policy, ship_mode, check_cli=len(fake_tokens) > 1,
                                    orca_repos=orca_repos)
    print(f"ok project={header['project-id']} kind={header['kind']} delivery={header['delivery']}")


def check_bash(cmd, cwd, inv=None):
    inv = {} if inv is None else inv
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
        if os.path.basename(t[0]) == "env" and t[1:2] in (["-i"], ["--ignore-environment"]):
            t = t[2:]
        while t and (re.match(r"[A-Za-z_]\w*=", t[0]) or os.path.basename(t[0]) in
                     ("command", "env", "exec", "nohup", "sudo", "--")):
            t = t[1:]
        if not t:
            continue
        if t[0].startswith(("$(", "`")):
            close = ")" if t[0].startswith("$(") else "`"
            end = next((i for i, w in enumerate(t) if w.endswith(close) and (i or len(w) > 2)), 0)
            t = [" ".join(t[:end + 1])] + t[end + 1:]
        head = os.path.basename(t[0])
        if head in SHELL_RUNNERS and len(t) >= 3 and re.fullmatch("-[a-z]*c", t[1]):
            check_bash(t[2], eff, inv)
        if head == "cd" and len(t) > 1:
            eff = real(t[1], eff)
            continue
        rest = " ".join(t)
        if head == "fml" and not locked and (
                t[1:2] in (["hold"], ["answer"], ["inbox"], ["dispatch"], ["release"])
                or (t[1:2] == ["recover"] and "--execute" in t)):
            if t[1:] not in (["inbox", "list"], ["inbox", "receipts"]):
                deny("home writes require the supervisor lock")
        # the captain-only controls
        if head == "fml" and len(t) > 1 and (
                t[1] in ("allow-edit",)
                or (t[1] == "lock" and "release" in t)
                or (t[1] == "migrate" and ("--apply" in t or "--rollback" in t))
                or "--force" in t):
            deny("`fml allow-edit`, `fml lock release`, `fml migrate --apply/--rollback` and `fml --force` are the captain's controls; run them in a normal terminal, not through the supervisor.")
        if ".fml-exceptions" in rest or ".fml-managed" in rest:
            deny("the supervisor's edit exceptions and managed-file records are the captain's to change.")
        orch = None
        is_cli = (head.lower() in {"orca", "orca-dev", "orca-ide", "orca.exe", "orca.cmd"}
                  or t[0] in ("$(fml cli)", "`fml cli`", "$ORCA_CLI_COMMAND", "${ORCA_CLI_COMMAND}")
                  or t[0].startswith(("$", "`")) and bool(ORCA_COMMANDS.intersection(t[1:]))
                  or CLI and real(shutil.which(t[0]) or t[0], eff) == CLI)
        if is_cli:
            if (len(t) > 1 and t[1].startswith("-") and t[1] not in ("--help", "--version")
                    or len(t) > 2 and t[1] in ("orchestration", "worktree", "workspace", "terminal")
                    and t[2].startswith("-") and t[2] != "--help"):
                deny("put Orca options after the guarded command")
            if t[0] == "orca" and linux_external():
                deny("Linux external terminal: never use bare orca; use fml cli")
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
            if pair in {("worktree", "rm"), ("worktree", "remove"), ("worktree", "delete")} or "--delete-branch" in t:
                deny("hard rule 3: cleanup_deferred: ownership_race_unresolved; no automatic worktree removal")
            if len(t) > 2 and t[1] == "terminal" and t[2] == "send":
                deny("never type into another terminal; steer workers with `orchestration send`.")
            if orch in ("worker-start", "send", "reply", "dispatch", "task-create", "gate-resolve"):
                enforce_rule_admission(orch, t, eff)
            if orch == "task-update" and "ready" in _flag_values(t, "--status"):
                tids = _flag_values(t, "--id") or _flag_values(t, "--task")
                runs = _flag_values(t, "--run")
                if len(tids) != 1 or not identifier(tids[0]):
                    deny("task-update --status ready requires one valid --id")
                try:
                    fml_dispatch.check_task_unblock_allowed(
                        tids[0], runs[0] if len(runs) == 1 else None, orca_json
                    )
                except (OSError, ValueError) as exc:
                    deny(str(exc))
            if head.lower() in ("orca", "orca-dev", "orca-ide", "orca.exe", "orca.cmd"):
                target = shutil.which(t[0]) if "/" not in t[0] else t[0]
                if (target and CLI and real(target, eff) != CLI) or (not CLI and os.environ.get("ORCA_CLI_COMMAND")):
                    deny("not the session's selected Orca CLI; check fml cli")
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
            if head in ("rm", "rmdir", "mv") and re.search(r"[$`]", w):
                deny("hard rule 3: rm/rmdir/mv target uses an unexpanded variable or command; name the literal path")
            if head in ("rm", "rmdir", "mv") and (Path(p) / ".git").exists():
                deny("hard rule 3: do not remove a checkout or bypass Orca registration")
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
            if head in ("rm", "rmdir", "mv"):
                hit = touches_checkout(w, eff, inv)
                if hit is None:
                    deny("hard rule 3: worktree inventory unavailable; retain the files")
                if hit:
                    deny("hard rule 3: do not remove a checkout or bypass Orca registration")
        if not writes and head in ("sed", "perl") and any(under(real(a, eff), pr) for a in t[1:] if not a.startswith("-") for pr in protected) and any(re.match(r"-[a-zA-Z]*i", a) for a in t[1:]):
            deny("hard rule 1: in-place edit of a project file.")


class _MalformedHookPayload(ValueError):
    pass


def _hook_dict(obj, key):
    val = obj.get(key)
    if val is None:
        return {}
    if not isinstance(val, dict):
        raise _MalformedHookPayload(key)
    return val


def agy_pretool(payload):
    call = _hook_dict(payload, "toolCall")
    tool = call.get("name") or payload.get("tool_name") or payload.get("toolName")
    args = _hook_dict(call, "args")
    if tool in ("invoke_subagent", "define_subagent"):
        deny("Dispatch an Orca worker instead of a native subagent.")
    if not tool or tool in ("run_command", "bash", "Bash"):
        command = (args.get("CommandLine") or args.get("command")
                   or _hook_dict(payload, "toolInput").get("command")
                   or _hook_dict(payload, "tool_input").get("command"))
        if isinstance(command, str) and command:
            cwd = args.get("Cwd") or payload.get("cwd")
            check_bash(command, cwd if isinstance(cwd, str) and cwd else os.getcwd())


def pretool(payload):
    tool, inp = payload.get("tool_name", ""), _hook_dict(payload, "tool_input")
    cwd = payload.get("cwd")
    cwd = cwd if isinstance(cwd, str) and cwd else os.getcwd()
    if tool in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
        check_edit_tool(tool, inp, cwd)
    elif tool == "apply_patch":  # Codex's edit tool carries the patch text
        for f in re.findall(r"^\*\*\* (?:(?:Update|Add|Delete) File|Move to): (.+)$", str(inp.get("command", "")), re.M):
            check_edit_tool(tool, {"file_path": f.strip()}, cwd)
    elif tool == "Bash" or (tool in ("shell", "local_shell") and inp.get("command")):
        c = inp.get("command", "")
        if c is None:
            return
        if isinstance(c, list):
            if not all(isinstance(x, str) for x in c):
                raise _MalformedHookPayload("command")
            c = " ".join(c)
        elif not isinstance(c, str):
            raise _MalformedHookPayload("command")
        check_bash(c, cwd)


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
    """Fallback protection (retained until live Orca recovery is proven): record unlinked worker-starts."""
    inp = _hook_dict(payload, "tool_input")
    cmd = inp.get("command", "") if isinstance(inp.get("command", ""), str) else ""
    if "orchestration" not in cmd or "worker-start" not in cmd or not holds_lock():
        return
    resp = json.dumps(payload.get("tool_response", ""))  # real output is `dispatchId=ctx_.. taskId=..`; --json output is JSON
    ids = {k: (re.search(k + r"\W{0,6}([A-Za-z][A-Za-z0-9_]+)", resp) or [None, ""])[1] for k in ("dispatchId", "taskId", "runId")}
    if not ids["dispatchId"]:
        return
    if fml_state.has_linked_dispatch(BOOK, dispatch_id=ids["dispatchId"]):
        return
    line = (f"auto-recorded {time.strftime('%Y-%m-%d %H:%M')}: worker started. "
            f"owner: {ids['runId']} / {ids['taskId']} / {ids['dispatchId']}. next: supervisor, edit this line (project, mode, outcome).")
    update_book("record", ids["dispatchId"], line)


# ------------------------------------------------------------------ watcher

def resolve_cli():
    selected = os.environ.get("ORCA_CLI_COMMAND")
    if not selected:
        if os.environ.get("ORCA_DEV_REPO_ROOT"):
            selected = "orca-dev"
        elif sys.platform.startswith("linux") and not os.environ.get("ORCA_TERMINAL_HANDLE"):
            selected = "orca-ide"
        else:
            selected = "orca"
    if selected == "orca" and linux_external():
        return None
    path = shutil.which(selected)
    if path and "\n" not in path and "\r" not in path:
        path = os.path.realpath(path)
        if not linux_external() or path != "/usr/bin/orca":
            return path


def linux_external():
    return sys.platform.startswith("linux") and not os.environ.get("ORCA_TERMINAL_HANDLE")


def session_cli():
    owner = current_owner()
    if owner and holds_lock():
        return None if owner[4] == "-" else owner[4]
    return resolve_cli()


def identifier(value):
    return isinstance(value, str) and bool(re.fullmatch(KEY, value)) and len(value) <= 160


def valid_result(args, data):
    if not isinstance(data, dict):
        return False
    op = args[1] if args[0] == "orchestration" else args[0]
    if op == "run-current":
        return "runId" in data and (data["runId"] is None or identifier(data["runId"]))
    if op == "worker-show":
        obj = data.get("dispatch", data)
        return (isinstance(obj, dict) and (obj.get("id") or obj.get("dispatchId")) == args[3]
                and all(isinstance(data.get(k, {}), dict) for k in ("projection", "worker")))
    if op == "worker-list":
        return (isinstance(data.get("workers"), list)
                and all(isinstance(w, dict) and identifier(w.get("dispatchId"))
                        and identifier(w.get("state")) for w in data["workers"])
                and (data.get("nextCursor") is None or isinstance(data["nextCursor"], str)
                     and bool(data["nextCursor"])))
    if op == "repo":
        return isinstance(data.get("repos"), list) and all(isinstance(r, dict) for r in data["repos"])
    if op == "task-list":
        return isinstance(data.get("tasks"), list) and all(
            isinstance(t, dict) and identifier(t.get("taskId") or t.get("id")) for t in data["tasks"])
    if op == "request-show":
        return isinstance(data.get("requestId"), str) and data.get("state") in ("completed", "pending", "absent")
    if op == "gate-list":
        return isinstance(data.get("gates"), list)
    field = {"status": "runtime", "terminal": "terminal", "worktree": "worktree"}.get(op)
    return isinstance(data.get(field), dict)


def orca_json(*args, timeout=None):
    def error(code, rc=None):
        return dict(kind="error", error_code=code, reason="Orca query " + code,
                    returncode=rc, data=None)

    if not CLI or real(CLI) != CLI:
        return error("unavailable")
    try:
        proc = subprocess.run([CLI, *args, "--json"], capture_output=True,
                              env=dict(os.environ, ORCA_CLI_COMMAND=CLI),
                              timeout=timeout or float(os.environ.get("FML_QUERY_TIMEOUT", 30)))
        if proc.returncode:
            return error("exit", proc.returncode)
        if len(proc.stdout) > 8 * 1024 * 1024:
            return error("truncated", 0)
        obj = json.loads(proc.stdout)
    except subprocess.TimeoutExpired:
        return error("timeout")
    except OSError:
        return error("unavailable")
    except (ValueError, RecursionError):
        return error("malformed", 0)
    if not isinstance(obj, dict) or obj.get("ok") is not True or obj.get("error") is not None:
        return error("envelope", 0)
    data = obj.get("result")
    if not valid_result(args, data):
        return error("schema", 0)
    if (obj.get("truncated") or data.get("truncated") or data.get("partialHostErrors")
            or data.get("warnings") or (data.get("hasMore") and not data.get("nextCursor"))):
        return error("truncated", 0)
    empty = (args[:2] == ("orchestration", "run-current") and data["runId"] is None
             or args[:2] == ("orchestration", "task-list") and data["tasks"] == []
             or args[:2] == ("orchestration", "worker-list") and data["workers"] == [])
    return dict(kind="ok_empty" if empty else "ok_data", data=data, error_code=None,
                reason=None, returncode=0)


def supervision():
    handle = os.environ.get("ORCA_TERMINAL_HANDLE")
    if not handle:
        return "external", None
    pane = os.environ.get("ORCA_PANE_KEY")
    owner = current_owner()
    if (not identifier(handle) or not pane or not owner or not owner_live(owner) or os.environ.get("ORCA_PAIRING_CODE")
            or os.environ.get("ORCA_ENVIRONMENT") not in ("local", "", None)):
        return "degraded", None
    status = orca_json("status", timeout=2)["data"]
    if not status or status["runtime"].get("reachable") is not True or status["runtime"].get("degradations"):
        return "degraded", None
    reply = orca_json("terminal", "show", "--terminal", handle, timeout=2)["data"]
    term = reply["terminal"] if reply else {}
    if (term.get("handle") == handle and term.get("connected") is True and term.get("writable") is True
            and not term.get("orphaned") and term.get("worktreePath") == str(HOME)
            and term.get("agentIdentity") == owner[1] and isinstance(term.get("ptyId"), str) and term["ptyId"]
            and term.get("tabId") and term.get("leafId")
            and f"{term['tabId']}:{term['leafId']}" == pane):
        return "managed", (handle, term["ptyId"])
    return "degraded", None


def print_mode():
    mode, _ = supervision()
    print(f"supervision={mode}" + ("" if mode == "managed" else
          " manual only; no automatic wake. The captain's next interaction must advance the work; the captain may request fml status."))
    if not CLI or linux_external() or real(shutil.which("orca") or "/") != CLI:
        print("capability downgrade: bare orca is not the selected CLI; use the quoted fml cli path and keep approvals.")


def age_seconds(text):
    m = re.match(r"\s*(\d+)\s*(s|m|h|d)", text or "")
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)] if m else None


def idle_seconds(info, now):
    dispatch = info.get("dispatch", {})
    if not isinstance(dispatch, dict):
        return None
    evidence = info.get("projection", {}).get("evidence")
    if "dispatch" not in info:
        age = info.get("lastActivity")
        return age_seconds(age) if isinstance(age, str) else None
    if not isinstance(evidence, dict):
        return None
    try:
        stamp = datetime.strptime(dispatch["dispatchedAt"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        observed = evidence["lastObservedAt"]
        if type(observed) in (int, float) and 0 < observed <= now * 1000:
            return now - max(stamp.timestamp(), observed / 1000)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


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
        if state in ("merged", "closed"):
            return state
        if not re.fullmatch("[0-9a-f]{40}", state):
            return "unverified"
        if state != sha:
            return "head changed"
        checks = subprocess.run(["gh-axi", "pr", "checks", number, "-R", repo], capture_output=True, timeout=5)
        return {0: "green", 1: "checks failed or unavailable", 8: "pending"}.get(checks.returncode, "unverified")
    except (OSError, subprocess.SubprocessError):
        return "unverified"


def mode_lines_text():
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        print_mode()
    finally:
        sys.stdout = old
    return buf.getvalue()


def work_snapshot():
    """Read only bound or recorded Runs via the shared fml_state query engine. Never consume mail."""
    res = fml_state.collect_status(
        DATA, STATE, orca_json, supervision, fml_rules,
        pending, until, review_change, identifier,
    )
    snapshots = {
        run: {
            "coverage": snap["coverage"],
            "ready": snap["ready_set"],
            "workers": snap["workers_list"],
            "errors": snap["error_codes"],
        }
        for run, snap in res["_snapshots"].items()
    }
    return res["_due"], snapshots, res["_error_codes"]


def _dispatch_ctx():
    return {
        "data_dir": DATA,
        "state_dir": STATE,
        "cli": CLI,
        "holds_lock": holds_lock,
        "orca_json": orca_json,
        "orca_repos": orca_repos,
        "delivery_policy": delivery_policy,
        "ship_mode": ship_mode,
        "supervision": supervision,
        "pending": pending,
        "until": until,
        "review_change": review_change,
        "identifier": identifier,
        "dispatch_target_gate": dispatch_target_gate,
        "landing_gate": landing_gate,
        "fetch_stored_spec": fetch_stored_spec,
        "fml_rules": fml_rules,
        "fml_state": fml_state,
    }


def stalls(snapshots, errors, threshold):
    stale, active = {}, set()
    settled = {"succeeded", "failed", "cancelled", "canceled", "abandoned"}
    for run, snap in snapshots.items():
        if snap["errors"]:
            continue
        for w in snap["workers"]:
            d = w["dispatchId"]
            if w["state"] in settled or w.get("liveness") == "exited" or w.get("terminalState") == "released":
                continue
            if w.get("liveness") != "live":
                errors.add(f"{run}/{d}/liveness-unknown")
                continue
            active.add(d)
            info = orca_json("orchestration", "worker-show", "--dispatch", d, "--full")
            data = info["data"]
            if data is None:
                errors.add(f"{run}/{d}/show-{info['error_code']}")
                continue
            projection = data.get("projection", {})
            verdict = projection.get("liveness") or {}
            if (data.get("handedOnTo") or data.get("worker", data).get("state") in settled
                    or not isinstance(verdict, dict) or verdict.get("verdict", "live") != "live"
                    or data.get("liveness", "live") != "live"):
                continue
            age = idle_seconds(data, time.time())
            if age is None:
                errors.add(f"{run}/{d}/activity-unknown")
            elif age >= threshold:
                stale[d] = f"{int(age)}s" if age < 60 else f"{int(age // 60)}m"
    return stale, active


WATCH = STATE / "watch.pid"
WATCH_MUTEX = STATE / ".watch"


def watch_record():
    if WATCH.is_symlink() or (WATCH.exists() and not WATCH.is_file()):
        raise ValueError("invalid watcher record")
    return read(WATCH).strip()


def owner_live(owner):
    return owner == current_owner() and identity_state(owner[0], owner[2]) == "live"


def ensure():
    owner = current_owner()
    if not owner or not holds_lock():
        return
    mode, binding = supervision()
    if mode != "managed":
        return
    WATCH_MUTEX.mkdir(mode=0o700, exist_ok=True)
    with mutex(WATCH_MUTEX):
        if not owner_live(owner):
            raise ValueError("supervisor changed")
        fields = watch_record().split()
        suffix = f"{owner[0]} {owner[3].split()[4]}"
        if len(fields) == 4 and " ".join(fields[1:3]) == suffix and fields[0].isdigit():
            state = identity_state(int(fields[0]), fields[3])
            if state == "live":
                return
            if state == "unknown":
                raise ValueError("cannot verify existing watcher")
        env = dict(os.environ, ORCA_CLI_COMMAND=CLI)
        child = subprocess.Popen([sys.executable, "-I", real(__file__), "watch", json.dumps(binding)],
                                 start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, env=env)
        stamp = None
        try:
            started, _ = process_identity(child.pid)
            if not started or not owner_live(owner):
                raise ValueError("cannot verify watcher owner")
            stamp = f"{child.pid} {suffix} {started}"
            publish(WATCH, stamp)
            if not owner_live(owner) or child.poll() is not None:
                raise ValueError("watcher startup failed")
        except BaseException:
            child.kill()
            child.wait()
            if stamp and watch_record() == stamp:
                WATCH.unlink()
            raise


def watch(binding):
    tick = float(os.environ.get("FML_WATCH_TICK") or 60)
    threshold = float(os.environ.get("FML_STALL_SECS") or 600)
    with mutex(WATCH_MUTEX):
        owner = current_owner()
        if not owner or not owner[2]:
            return
        stamp = f"{os.getpid()} {owner[0]} {owner[3].split()[4]} {process_identity(os.getpid())[0]}"
    notified, woke, previous, reported = set(), set(), set(), set()

    def owns():
        return owner_live(owner) and watch_record() == stamp

    try:
        while owns():
            due, snapshots, errors = work_snapshot()
            stale, active = stalls(snapshots, errors, threshold)
            if not errors:
                notified.intersection_update(due)
                woke.intersection_update(active & stale.keys())
            reported.intersection_update(errors)
            degraded = (previous & errors) - reported
            previous = set(sorted(errors)[:1024])
            alerts = sorted(due - notified)
            silent = sorted(stale.keys() - woke)
            if alerts or silent or degraded:
                message = "[fml watch] Not a captain message. "
                if alerts:
                    message += "Check fml context and fml inbox list: " + ", ".join(alerts[:20]) + ". "
                if silent:
                    message += "No activity from: " + ", ".join(f"{d} (idle {stale[d]})" for d in silent[:20])
                    message += ". Run orca orchestration worker-show --dispatch <id> with the selected CLI. Stay silent for a declared wait. "
                if degraded:
                    message += "Monitoring degraded. Re-check with fml context or the granted orca orchestration reads; do not infer worker exit or retry."
                with mutex(WATCH_MUTEX):
                    if supervision()[1] != binding or not owns() or real(CLI) != CLI:
                        return
                    sent = subprocess.run([CLI, "terminal", "send", "--terminal", binding[0], "--enter", "--text", message],
                                          capture_output=True, timeout=5, env=dict(os.environ, ORCA_CLI_COMMAND=CLI))
                    if sent.returncode:
                        return
                notified.update(alerts[:20])
                woke.update(silent[:20])
                reported.update(degraded)
                if max(len(notified), len(woke), len(reported)) > 4096:
                    return
            time.sleep(tick)
    finally:
        with mutex(WATCH_MUTEX):
            if watch_record() == stamp:
                WATCH.unlink()


# ------------------------------------------------------------ permission boundary
# Ordinary mode is a mistake guard (hooks + this file), not a sandbox against a hostile agent.
# Strict mode is claimed only for a harness/OS pair that passed every PR4 negative test; none has.
# Evidence: docs/TESTS.md "Permission boundary". Same-owner chmod is never counted as isolation.
SECURITY = {
    "claude": "PreToolUse guard and read-only additionalDirectories; native sandbox and Edit/Write/MultiEdit/Bash "
              "negative tests need live model turns (UNTESTED)",
    "codex": "macOS `codex sandbox -P` blocks shell, subprocess and symlink writes on canaries "
             "(tests/probe_codex_seatbelt.py), but apply_patch and approval routing are UNTESTED and Orca IPC is "
             "denied inside the profile; Linux sandbox UNTESTED",
    "agy": "PreToolUse guard; live SessionStart lock, PreToolUse and Stop not verified, no native file boundary",
    "gemini": "launcher lock only; no project hooks",
}


def security_command(args):
    if args and args[0] == "status":
        args = args[1:]
    if args not in ([], ["--json"]):
        sys.stderr.write("usage: fml security [status] [--json]\n")
        sys.exit(64)
    rows = {h: {"mode": "ordinary", "strict": "STRICT_UNAVAILABLE", "evidence": why} for h, why in SECURITY.items()}
    if args:
        print(json.dumps({"strict_available": False, "harnesses": rows}, indent=2))
        return
    print("ordinary mode: hooks and the guard prevent mistakes; not a sandbox against a hostile agent")
    for h, row in rows.items():
        print(f"- {h}: {row['strict']} ({row['evidence']})")


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "security":
        return security_command(argv[2:])
    if cmd == "holds-lock":
        sys.exit(0 if holds_lock() else 1)
    if cmd == "owner-alive":
        owner = current_owner()
        sys.exit(0 if owner and identity_state(owner[0], owner[2]) == "live" else 1)
    if cmd == "lock":
        return lock_command(argv[2] if len(argv) > 2 else "status")
    if cmd == "session-line":
        return session_line("--hook" in argv)
    if cmd == "context":
        return context_command("--hook" in argv)
    if cmd == "migrate":
        return migrate_command(argv[2:])
    if cmd == "cli":
        if not CLI or not os.path.isfile(CLI) or not os.access(CLI, os.X_OK) or real(CLI) != CLI:
            deny("Orca CLI unavailable; check selected executable")
        print(CLI)
        return
    if cmd == "cleanup":
        try:
            require(len(argv) == 4 and argv[2] == "--check", "usage: fml cleanup --check TASK")
            return cleanup_candidate(argv[3])
        except (OSError, KeyError, IndexError, TypeError, ValueError, subprocess.SubprocessError):
            deny("cleanup_deferred: unverified task, delivery, archive or release; retain workspace")
    if cmd == "status":
        try:
            return fml_state.status_command(
                argv[2:], DATA, STATE, orca_json, supervision, fml_rules,
                pending, until, review_change, identifier, mode_lines_text,
            )
        except (OSError, ValueError) as exc:
            deny(str(exc))
    if cmd in ("dispatch", "recover", "release"):
        try:
            fn = {
                "dispatch": fml_dispatch.dispatch_command,
                "recover": fml_dispatch.recover_command,
                "release": fml_dispatch.release_command,
            }[cmd]
            sys.exit(fn(argv[2:], _dispatch_ctx()))
        except (OSError, ValueError) as exc:
            deny(str(exc))
    if cmd == "acquire":
        try:
            if argv[3] == "codex" and codex_server(argv[5:]):
                raise ValueError("shared Codex server cannot own a supervisor session")
            if argv[4] == "1":
                print("warning: force takeover risks two writers", file=sys.stderr)
            print(acquire(int(argv[2]), argv[3], argv[4] == "1"))
        except (OSError, ValueError, OverflowError) as exc:
            print(f"fml: {exc}", file=sys.stderr)
            sys.exit(75)
        return
    if cmd == "backlog":
        return backlog_context()
    if cmd == "brief":
        try:
            return brief_command(argv[2:])
        except (OSError, ValueError, SystemExit) as exc:
            if isinstance(exc, SystemExit):
                raise
            deny(str(exc))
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
        if len(argv) != 3:
            deny("watch is internal; use fml ensure")
        return watch(tuple(json.loads(argv[2])))
    if cmd == "ensure":
        return ensure()
    if cmd == "hook" and len(argv) > 2:
        ev = argv[2]
        agy = argv[3:] == ["--agy"]
        if agy and ev == "sessionstart":
            # bin/fml already claimed before producing this context.
            context = sys.stdin.read()
            if holds_lock():
                ensure()
            print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": context}}]} if context else {}))
            return
        try:
            payload = json.loads(sys.stdin.read() or "{}")
            if not isinstance(payload, dict):
                raise ValueError("hook payload must be a JSON object")
        except ValueError:
            sys.stderr.write(f"fml guard: malformed {ev} hook payload; check skipped\n")
            return  # malformed transport fails open, like Firstmate's hooks, but never silently
        try:
            if ev == "pretool":
                if agy:
                    agy_pretool(payload)
                else:
                    pretool(payload)
            elif ev == "posttool":
                posttool(payload)
            elif ev == "userprompt":
                return  # retired: captain-log.md is no longer written; keep no-op for older hook configs
            elif ev in ("sessionstart", "stop"):
                # The two SessionStart commands may run in either order.
                if ev == "sessionstart" and not holds_lock():
                    session_start()
                if holds_lock():
                    ensure()
        except _MalformedHookPayload:
            sys.stderr.write(f"fml guard: malformed {ev} hook payload; check skipped\n")
            return
        return
    sys.stderr.write(__doc__ or "")
    sys.exit(64)


if __name__ == "__main__":
    CLI = session_cli()
    main(sys.argv)
