#!/usr/bin/env python3
"""Deterministic rule-closure builder and verifier for firstmate-lite (Spec 3.2).

Stdlib only. Reuses delivery_policy and ship_mode from fml-guard.py (no second policy engine).
"""
import hashlib
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
BRANCH_RE = re.compile(r"^[\w./-]+$")

BLOCK_BEGIN = "<!-- FML-RULES-BEGIN v1\n"
BLOCK_HEADER_END = "-->\n"
GLOBAL_BEGIN = "<!-- FML-GLOBAL-RULES-BEGIN -->\n"
GLOBAL_END = "\n<!-- FML-GLOBAL-RULES-END -->\n"
PROJECT_BEGIN = "<!-- FML-PROJECT-RULES-BEGIN -->\n"
PROJECT_END = "\n<!-- FML-PROJECT-RULES-END -->\n"
BLOCK_END = "<!-- FML-RULES-END v1 -->"
STANDING_RULE_SECTIONS = ("Coding principles",)
NO_PROJECT = "-"
UNSCOPED_WORKTREES = ("current", "new-child", "new-top-level")


@dataclass(frozen=True)
class ProjectEntry:
    canonical_path: str
    policy: str
    yolo: bool
    note: str
    slug: str
    rules_decl: str  # "", "rules=file", "rules=none"

    def as_row(self):
        return [self.canonical_path, self.policy, "on" if self.yolo else "off", self.note, self.slug, self.rules_decl]


@dataclass(frozen=True)
class RulesSnapshot:
    mode: str        # global: file|captain|empty ; project: file|captain|empty-v1
    raw_bytes: bytes
    sha256: str


def _under(path_str, root_str):
    r = root_str.rstrip("/")
    return path_str == r or path_str.startswith(r + "/")


def derive_slug(canonical_path):
    base = os.path.basename(canonical_path.rstrip("/")) or "project"
    clean = re.sub(r"[^a-z0-9._-]+", "-", base.lower()).strip("._-") or "project"
    clean = clean[:40].rstrip("._-") or "project"
    suffix = hashlib.sha256(canonical_path.encode("utf-8")).hexdigest()[:8]
    return f"{clean}-{suffix}"


def safe_read_bytes(path, root_dir):
    path = Path(path)
    root_real = os.path.realpath(str(root_dir))
    if not os.path.lexists(str(path)):
        raise ValueError(f"missing rules file: {path.name}")
    if os.path.islink(str(path)):
        raise ValueError(f"rules file must not be a symlink: {path.name}")
    file_real = os.path.realpath(str(path))
    if not _under(file_real, root_real) or file_real == root_real:
        raise ValueError(f"rules path escapes data directory: {path.name}")
    if not os.path.isfile(file_real):
        raise ValueError(f"rules path is not a regular file: {path.name}")
    raw = Path(file_real).read_bytes()
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"rules file is not valid UTF-8: {path.name}") from exc
    return raw, hashlib.sha256(raw).hexdigest()


def is_tiered_home(data_dir):
    data_dir = Path(data_dir)
    return any(
        os.path.lexists(str(data_dir / name))
        for name in ("projects.md", "rules.md", "projects", "captain-core.md")
    )


def _iter_section_lines(text, heading, allow_unheaded=False):
    lines = text.splitlines()
    has_heading = any(line.startswith("## ") for line in lines)
    active = allow_unheaded and not has_heading
    for line in lines:
        if line.startswith("## "):
            active = line == "## " + heading
        elif active and line.strip() and not line.strip().startswith("<!--"):
            yield line.strip()


def section_body(text, heading):
    lines, active = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            active = line == "## " + heading
        elif active:
            lines.append(line)
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines) + "\n" if lines else ""


def standing_rules_text(captain_text):
    """Canonical global mandatory rules held in legacy captain.md: Brief include lines, then standing sections verbatim."""
    lines = list(_iter_section_lines(captain_text, "Brief include"))
    out = "\n".join(lines) + "\n" if lines else ""
    for heading in STANDING_RULE_SECTIONS:
        body = section_body(captain_text, heading)
        if body:
            out += ("\n" if out else "") + f"## {heading}\n" + body
    return out


def load_projects(data_dir, strict=True):
    """Load registered projects from single authoritative source (projects.md > captain.md).

    strict=False keeps every distinct registered path (first row wins) for the hard-rule-1 protection list.
    """
    data_dir = Path(data_dir)
    proj_file = data_dir / "projects.md"
    cap_file = data_dir / "captain.md"
    if os.path.lexists(str(proj_file)):
        raw, _ = safe_read_bytes(proj_file, data_dir)
        text = raw.decode("utf-8")
        source = "projects.md"
        rows_iter = _iter_section_lines(text, "Projects", allow_unheaded=True)
    elif os.path.lexists(str(cap_file)):
        text = cap_file.read_text(encoding="utf-8")
        source = "captain.md"
        rows_iter = _iter_section_lines(text, "Projects", allow_unheaded=False)
    else:
        return [], "absent"

    entries = []
    seen_paths = set()
    seen_slugs = set()
    for line in rows_iter:
        if not line.startswith("/"):
            continue
        cells = [c.strip() for c in line.split("|")]
        canonical = os.path.realpath(os.path.expanduser(cells[0]))
        if not canonical.startswith("/"):
            raise ValueError(f"project path must be absolute: {cells[0]}")
        policy = cells[1] if len(cells) > 1 else ""
        yolo = len(cells) > 2 and cells[2].lower() == "on"
        note = cells[3] if len(cells) > 3 else ""
        slug_raw = cells[4] if len(cells) > 4 else ""
        rules_decl = cells[5] if len(cells) > 5 else ""
        if slug_raw.startswith("rules=") and not rules_decl:
            rules_decl, slug_raw = slug_raw, ""
        slug = slug_raw if slug_raw and slug_raw != "-" else derive_slug(canonical)
        problem = None
        if not SLUG_RE.fullmatch(slug):
            problem = f"invalid project slug: {slug_raw}"
        elif rules_decl not in ("", "rules=file", "rules=none"):
            problem = f"invalid project rules declaration: {rules_decl}"
        elif canonical in seen_paths:
            problem = f"duplicate registered project path: {canonical}"
        elif slug in seen_slugs:
            problem = f"duplicate project slug: {slug}"
        if problem:
            if strict:
                raise ValueError(problem)
            if canonical in seen_paths:
                continue
            slug, rules_decl = derive_slug(canonical), ""
        seen_paths.add(canonical)
        seen_slugs.add(slug)
        entries.append(ProjectEntry(canonical, policy, yolo, note, slug, rules_decl))
    return entries, source


def load_dispatch_routes(data_dir):
    """Single-authority ## Dispatch routes (projects.md when present, else captain.md)."""
    data_dir = Path(data_dir)
    proj_file = data_dir / "projects.md"
    cap_file = data_dir / "captain.md"
    if os.path.lexists(str(proj_file)):
        raw, _ = safe_read_bytes(proj_file, data_dir)
        return list(_iter_section_lines(raw.decode("utf-8"), "Dispatch"))
    if os.path.lexists(str(cap_file)):
        return list(_iter_section_lines(cap_file.read_text(encoding="utf-8"), "Dispatch"))
    return []


def resolve_project(entries, query):
    """Resolve uniquely by exact registered slug or exact canonical path. Never guess by basename."""
    q = (query or "").strip()
    if not q:
        raise ValueError("project selector is required")
    if q.startswith("/"):
        target = os.path.realpath(os.path.expanduser(q))
        matches = [e for e in entries if e.canonical_path == target]
    else:
        matches = [e for e in entries if e.slug == q]
    if len(matches) != 1:
        raise ValueError(f"unregistered or ambiguous project: {q}")
    return matches[0]


def load_global_rules(data_dir):
    """Single-authority global mandatory rules (data/rules.md > captain.md ## Brief include)."""
    data_dir = Path(data_dir)
    rules_file = data_dir / "rules.md"
    if os.path.lexists(str(rules_file)):
        if not os.path.lexists(str(data_dir / "projects.md")):
            raise ValueError("data/rules.md is only valid in a migrated home (data/projects.md); "
                             "keep global rules in captain.md or run fml migrate")
        raw, sha = safe_read_bytes(rules_file, data_dir)
        return RulesSnapshot("file", raw, sha)
    cap_file = data_dir / "captain.md"
    if os.path.lexists(str(cap_file)):
        raw = standing_rules_text(cap_file.read_text(encoding="utf-8")).encode("utf-8")
        if raw:
            return RulesSnapshot("captain", raw, hashlib.sha256(raw).hexdigest())
    return RulesSnapshot("empty", b"", EMPTY_SHA256)


def _captain_project_rules(data_dir, entry):
    """Legacy `## Project rules: <path-or-slug>` body for entry, matched exactly as fml migrate does."""
    cap_file = Path(data_dir) / "captain.md"
    if not os.path.lexists(str(cap_file)):
        return b""
    text = cap_file.read_text(encoding="utf-8")
    bodies = []
    for line in text.splitlines():
        if line.startswith("## Project rules:"):
            key = line[len("## Project rules:"):].strip()
            target = os.path.realpath(os.path.expanduser(key)) if key.startswith("/") else None
            if key == entry.slug or target == entry.canonical_path:
                bodies.append(section_body(text, line[3:]))
    if len(bodies) > 1:
        raise ValueError(f"duplicate captain.md Project rules sections for {entry.slug}")
    return bodies[0].encode("utf-8") if bodies else b""


def load_project_rules(data_dir, entry, tiered):
    """Load per-project mandatory rules. Never treat a missing expected file as empty."""
    data_dir = Path(data_dir)
    if not SLUG_RE.fullmatch(entry.slug):
        raise ValueError(f"invalid project slug: {entry.slug}")
    proj_root = data_dir / "projects"
    if os.path.islink(str(proj_root)):
        raise ValueError("data/projects must not be a symlink")
    proj_dir = proj_root / entry.slug
    if os.path.islink(str(proj_dir)):
        raise ValueError(f"project rules dir must not be a symlink: {entry.slug}")
    rules_file = proj_dir / "rules.md"

    # captain.md is the project authority until data/projects.md exists (a /stow memory.md alone must not
    # hide a legacy `## Project rules:` section), so check inline sections whenever projects.md is absent.
    registry_is_captain = not os.path.lexists(str(data_dir / "projects.md"))
    inline = _captain_project_rules(data_dir, entry) if registry_is_captain else None
    if inline:
        if entry.rules_decl == "rules=none":
            raise ValueError(f"conflict: {entry.slug} has a captain.md Project rules section and rules=none")
        if os.path.lexists(str(rules_file)):
            # Same rule as fml migrate: an identical rules.md is not a conflict, a different one is.
            raw, sha = safe_read_bytes(rules_file, proj_root)
            if raw != inline:
                raise ValueError(f"conflict: {entry.slug} has a captain.md Project rules section "
                                 "that differs from data/projects rules.md")
            return RulesSnapshot("file", raw, sha)
        return RulesSnapshot("captain", inline, hashlib.sha256(inline).hexdigest())

    if os.path.lexists(str(rules_file)):
        if entry.rules_decl == "rules=none":
            raise ValueError(f"conflict: {entry.slug} declares rules=none but rules.md exists")
        raw, sha = safe_read_bytes(rules_file, proj_root)
        return RulesSnapshot("file", raw, sha)

    if entry.rules_decl == "rules=none":
        return RulesSnapshot("empty-v1", b"", EMPTY_SHA256)
    if entry.rules_decl == "rules=file" or os.path.lexists(str(proj_dir)) or tiered:
        raise ValueError(f"missing project rules file: data/projects/{entry.slug}/rules.md")
    return RulesSnapshot("empty-v1", b"", EMPTY_SHA256)


def match_dispatch_route(routes, kind):
    """Return expected (agent, model, effort) tuple from ## Dispatch rules, or None if no routes."""
    if not routes:
        return None
    for route in routes:
        cells = [c.strip() for c in route.split("|")]
        if len(cells) != 4 or cells[0] not in ("ship", "scout", "default") or not all(cells):
            raise ValueError(f"invalid Dispatch rule: {route}")
        if cells[0] in (kind, "default"):
            return tuple(cells[1:])
    raise ValueError(f"no matching Dispatch rule for {kind}")


def _validate_profile(routes, kind, agent, model, effort):
    req = match_dispatch_route(routes, kind)
    actual = (agent or "-", model or "-", effort or "-")
    if req is None:
        return actual
    resolved = []
    for name, want, got in zip(("--agent", "--model", "--effort"), req, actual):
        if want != "-":
            if got != "-" and got != want:
                raise ValueError(f"Dispatch pin conflict: {name} requires {want}, got {got}")
            resolved.append(want)
        else:
            resolved.append(got)
    return tuple(resolved)


def render_rule_block(entry, kind, delivery, host, repo, worktree, base, profile, global_rules, project_rules):
    header_lines = [
        "schema: fml-rules-v1",
        f"project-id: {entry.slug if entry else NO_PROJECT}",
        f"project-path: {entry.canonical_path if entry else NO_PROJECT}",
        f"kind: {kind}",
        f"delivery: {delivery}",
        f"host: {host}",
        f"repo: {repo}",
        f"worktree: {worktree}",
        f"base: {base}",
        f"profile: {'|'.join(profile)}",
        f"global-rules-mode: {global_rules.mode}",
        f"global-rules-bytes: {len(global_rules.raw_bytes)}",
        f"global-rules-sha256: {global_rules.sha256}",
        f"project-rules-mode: {project_rules.mode}",
        f"project-rules-bytes: {len(project_rules.raw_bytes)}",
        f"project-rules-sha256: {project_rules.sha256}",
    ]
    return (
        BLOCK_BEGIN
        + "\n".join(header_lines) + "\n"
        + BLOCK_HEADER_END
        + GLOBAL_BEGIN
        + global_rules.raw_bytes.decode("utf-8")
        + GLOBAL_END
        + PROJECT_BEGIN
        + project_rules.raw_bytes.decode("utf-8")
        + PROJECT_END
        + BLOCK_END
    )


def _project_snapshot(data_dir, entry, tiered):
    if entry is None:
        return RulesSnapshot("none", b"", EMPTY_SHA256)
    return load_project_rules(data_dir, entry, tiered)


def _git_common_dir(path):
    try:
        proc = subprocess.run(["git", "-C", path, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                              capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return None
    out = proc.stdout.strip()
    return os.path.realpath(out) if proc.returncode == 0 and out else None


def _reject_registered_target(entries, entry, selector):
    """Refuse a path: selector inside, or sharing the git repository of, a registered project other than entry."""
    target = os.path.realpath(os.path.expanduser(selector[5:]))
    common = _git_common_dir(target)
    for e in entries:
        if e is not entry and (_under(target, e.canonical_path)
                               or (common and common == _git_common_dir(e.canonical_path))):
            if entry is None:
                raise ValueError(f"{selector} belongs to registered project {e.slug}; build with --project")
            raise ValueError(f"{selector} belongs to another registered project")


def _selector_path(selector, orca_repos):
    kind, _, value = selector.partition(":")
    if kind == "path" and value:
        return os.path.realpath(os.path.expanduser(value))
    if kind in ("id", "name") and value and orca_repos is not None:
        repos = orca_repos() or []
        hits = [r.get("path") for r in repos if isinstance(r, dict) and (
            r.get("id") == value if kind == "id"
            else isinstance(r.get("displayName"), str) and r["displayName"].casefold() == value.casefold())]
        if len(hits) == 1 and isinstance(hits[0], str) and hits[0].startswith("/"):
            return os.path.realpath(hits[0])
    return None


def _bind_to_project(entry, selector, orca_repos):
    """A project's repo or worktree target must resolve to that project's repository; fail closed otherwise."""
    target = _selector_path(selector, orca_repos)
    if target is None:
        raise ValueError(f"cannot resolve {selector} to a local repository; fail closed")
    if _under(target, entry.canonical_path):
        return
    common = _git_common_dir(target)
    if not common or common != _git_common_dir(entry.canonical_path):
        raise ValueError(f"{selector} is not a repository of project {entry.slug}")


def _check_project_less(entries, repo, worktree):
    """A project-less scout may only name targets that resolve to no registered project."""
    if repo not in (None, NO_PROJECT):
        if not repo.startswith("path:"):
            raise ValueError("a project-less scout takes only a path: --repo")
        _reject_registered_target(entries, None, repo)
    if worktree is not None and worktree not in UNSCOPED_WORKTREES:
        if not worktree.startswith("path:"):
            raise ValueError("a project-less scout takes only current, new-child, new-top-level or path: --worktree")
        _reject_registered_target(entries, None, worktree)


def _bind_project_targets(entries, entry, repo, worktree, orca_repos):
    _bind_to_project(entry, repo, orca_repos)
    if worktree in UNSCOPED_WORKTREES:
        return
    if not worktree.startswith("path:"):
        raise ValueError("a project brief takes only current, new-child, new-top-level or path: --worktree")
    _reject_registered_target(entries, entry, worktree)
    _bind_to_project(entry, worktree, orca_repos)


def build_brief(
    data_dir,
    project_query,
    kind,
    body_text,
    delivery_policy_fn,
    ship_mode_fn,
    base=None,
    worktree="new-child",
    repo=None,
    host="local",
    agent=None,
    model=None,
    effort=None,
    surface=None,
    out_path=None,
    no_project=False,
    orca_repos=None,
):
    if kind not in ("ship", "scout"):
        raise ValueError("kind must be ship or scout")
    entries, _ = load_projects(data_dir)
    if no_project:
        if kind != "scout" or project_query:
            raise ValueError("--no-project is only for scouts and excludes --project")
        entry = None
    else:
        entry = resolve_project(entries, project_query)
    tiered = is_tiered_home(data_dir)
    routes = load_dispatch_routes(data_dir)
    profile = _validate_profile(routes, kind, agent, model, effort)
    global_rules = load_global_rules(data_dir)
    project_rules = _project_snapshot(data_dir, entry, tiered)

    if kind == "ship":
        if not base or not BRANCH_RE.fullmatch(base) or base.startswith("-"):
            raise ValueError("ship brief requires a valid --base branch")
        probe_text = body_text or ""
        if surface:
            probe_text = f"Surface: {surface}\n{probe_text}"
        delivery = ship_mode_fn(entry.as_row(), probe_text)
    else:
        base = base or "-"
        if base != "-" and (not BRANCH_RE.fullmatch(base) or base.startswith("-")):
            raise ValueError("invalid --base branch")
        delivery = "scout"

    host = (host or "local").strip()
    if not host or any(ch.isspace() for ch in host):
        raise ValueError("invalid --host")
    worktree = (worktree or ("current" if kind == "scout" else "new-child")).strip()
    if not worktree or any(ch.isspace() for ch in worktree):
        raise ValueError("invalid --worktree")
    repo = (repo or (f"path:{entry.canonical_path}" if entry else NO_PROJECT)).strip()
    if not repo or any(ch.isspace() for ch in repo):
        raise ValueError("invalid --repo")
    if entry is None:
        _check_project_less(entries, repo, worktree)
    else:
        _bind_project_targets(entries, entry, repo, worktree, orca_repos)

    rule_block = render_rule_block(
        entry, kind, delivery, host, repo, worktree, base, profile, global_rules, project_rules
    )
    meta = [kind] + ([entry.canonical_path] if entry else [])
    if base != "-":
        meta.append(f"Base: {base}")
    if kind == "ship":
        meta.append(f"Delivery: {delivery}")
    if surface:
        meta.append(f"Surface: {surface}")
    meta.append("Never address the captain.")

    body = (body_text or "").strip()
    full_text = "\n".join(meta) + "\n\n" + rule_block + ("\n\n" + body if body else "") + "\n"

    # Re-read rules snapshot immediately before publishing to catch concurrent modification.
    g2 = load_global_rules(data_dir)
    p2 = _project_snapshot(data_dir, entry, tiered)
    if (g2.mode, g2.sha256, p2.mode, p2.sha256) != (
        global_rules.mode, global_rules.sha256, project_rules.mode, project_rules.sha256
    ):
        raise ValueError("rules changed concurrently during brief build; retry")

    if out_path:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, mode="wb", delete=False) as tmp:
            try:
                tmp.write(full_text.encode("utf-8"))
                tmp.flush()
                os.fsync(tmp.fileno())
                os.replace(tmp.name, dest)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    return full_text


def parse_rule_block(text):
    """Parse and byte-slice the mandatory rule block. Fail closed on absence, duplication or corruption."""
    if text.count("<!-- FML-RULES-BEGIN") != 1 or text.count(BLOCK_END) != 1:
        raise ValueError("brief must contain exactly one FML-RULES block")
    start = text.find(BLOCK_BEGIN)
    end = text.find(BLOCK_END)
    if start == -1 or end == -1 or end <= start:
        raise ValueError("malformed FML-RULES markers")

    block = text[start: end + len(BLOCK_END)].encode("utf-8")
    hdr_end = block.find(BLOCK_HEADER_END.encode("utf-8"))
    if hdr_end == -1:
        raise ValueError("malformed FML-RULES header")
    hdr_text = block[len(BLOCK_BEGIN.encode("utf-8")): hdr_end].decode("utf-8")
    header = {}
    for line in hdr_text.splitlines():
        if ": " not in line:
            raise ValueError(f"invalid FML-RULES header line: {line}")
        k, v = line.split(": ", 1)
        if k in header:
            raise ValueError(f"duplicate FML-RULES header key: {k}")
        header[k] = v

    required = (
        "schema", "project-id", "project-path", "kind", "delivery", "host", "repo",
        "worktree", "base", "profile",
        "global-rules-mode", "global-rules-bytes", "global-rules-sha256",
        "project-rules-mode", "project-rules-bytes", "project-rules-sha256",
    )
    for k in required:
        if k not in header:
            raise ValueError(f"missing FML-RULES header field: {k}")
    if header["schema"] != "fml-rules-v1":
        raise ValueError(f"unsupported FML-RULES schema: {header['schema']}")

    pos = hdr_end + len(BLOCK_HEADER_END.encode("utf-8"))

    def extract_slice(begin_marker, end_marker, length_str, sha_str, label):
        nonlocal pos
        b_mark = begin_marker.encode("utf-8")
        e_mark = end_marker.encode("utf-8")
        if not block[pos:].startswith(b_mark):
            raise ValueError(f"missing {label} start marker")
        pos += len(b_mark)
        if not re.fullmatch(r"\d+", length_str) or not SHA256_RE.fullmatch(sha_str):
            raise ValueError(f"invalid {label} length or hash")
        nbytes = int(length_str)
        if pos + nbytes > len(block):
            raise ValueError(f"truncated {label} body")
        payload = block[pos: pos + nbytes]
        pos += nbytes
        if not block[pos:].startswith(e_mark):
            raise ValueError(f"{label} body length/boundary mismatch")
        pos += len(e_mark)
        if hashlib.sha256(payload).hexdigest() != sha_str:
            raise ValueError(f"{label} body hash mismatch")
        return payload

    global_payload = extract_slice(
        GLOBAL_BEGIN, GLOBAL_END, header["global-rules-bytes"], header["global-rules-sha256"], "global-rules"
    )
    project_payload = extract_slice(
        PROJECT_BEGIN, PROJECT_END, header["project-rules-bytes"], header["project-rules-sha256"], "project-rules"
    )
    if block[pos:] != BLOCK_END.encode("utf-8"):
        raise ValueError("unexpected trailing data in FML-RULES block")
    return header, global_payload, project_payload


def _flag_values(tokens, flag):
    vals = []
    for i, tok in enumerate(tokens):
        if tok == flag and i + 1 < len(tokens):
            vals.append(tokens[i + 1])
        elif tok.startswith(flag + "="):
            vals.append(tok.split("=", 1)[1])
    return vals


def verify_brief(text, tokens, data_dir, delivery_policy_fn, ship_mode_fn, check_cli=True, orca_repos=None):
    """Verify full rule closure: exact raw bytes, hashes, project, delivery, base, repo, worktree, host, profile."""
    header, global_payload, project_payload = parse_rule_block(text)
    entries, _ = load_projects(data_dir)
    if header["project-id"] == NO_PROJECT:
        if (header["kind"] != "scout" or header["project-path"] != NO_PROJECT
                or header["project-rules-mode"] != "none" or project_payload):
            raise ValueError("a project-less rule block is only valid for a scout without project rules")
        _check_project_less(entries, header["repo"], header["worktree"])
        entry = None
    else:
        entry = resolve_project(entries, header["project-id"])
        if entry.canonical_path != header["project-path"]:
            raise ValueError("project-path does not match registered canonical path")
        _bind_project_targets(entries, entry, header["repo"], header["worktree"], orca_repos)

    # Reject if free text names a different registered project path.
    outside = text.replace(text[text.find(BLOCK_BEGIN): text.find(BLOCK_END) + len(BLOCK_END)], "")
    other_hits = [
        e.canonical_path for e in entries
        if e is not entry
        and re.search(r"(?<!\S)" + re.escape(e.canonical_path) + r"(?=$|\s)", outside)
    ]
    if other_hits:
        raise ValueError(f"brief references conflicting registered project: {other_hits[0]}")

    tiered = is_tiered_home(data_dir)
    current_global = load_global_rules(data_dir)
    current_project = _project_snapshot(data_dir, entry, tiered)

    if (header["global-rules-mode"] != current_global.mode
            or header["global-rules-sha256"] != current_global.sha256
            or global_payload != current_global.raw_bytes):
        raise ValueError("global rules block does not match current global rules on disk")
    if (header["project-rules-mode"] != current_project.mode
            or header["project-rules-sha256"] != current_project.sha256
            or project_payload != current_project.raw_bytes):
        raise ValueError("project rules block does not match current project rules on disk")

    kind = header["kind"]
    if kind not in ("ship", "scout"):
        raise ValueError(f"invalid kind: {kind}")
    kind_match = re.search(r"^[ \t]*(ship|scout)\b", outside, re.M | re.I)
    if not kind_match or kind_match.group(1).lower() != kind:
        raise ValueError(f"brief kind does not match rule block kind ({kind})")

    if kind == "ship":
        expected_mode = ship_mode_fn(entry.as_row(), outside)
        if header["delivery"] != expected_mode:
            raise ValueError(f"delivery mismatch: policy requires {expected_mode}, brief declares {header['delivery']}")
        modes = re.findall(r"(?m)^(no-mistakes(?:-prod-only)?|direct-PR|local-only)$", outside)
        modes += re.findall(r"(?i)\bdelivery:[ \t]*([\w-]+)", outside)
        if modes != [expected_mode] or "never address the captain" not in text.lower():
            raise ValueError(f"ship brief requires single Delivery: {expected_mode} and never address the captain")
        if header["base"] == "-" or not BRANCH_RE.fullmatch(header["base"]):
            raise ValueError("ship rule block requires a valid base branch")
    else:
        if header["delivery"] != "scout":
            raise ValueError("scout rule block must declare delivery: scout")

    base_lines = re.findall(r"(?m)^Base:[ \t]*(\S+)[ \t]*$", outside)
    if base_lines and base_lines != [header["base"]]:
        raise ValueError("brief Base: line does not match rule block base")

    profile_parts = header["profile"].split("|")
    if len(profile_parts) != 3:
        raise ValueError("malformed profile in rule block")
    routes = load_dispatch_routes(data_dir)
    profile_parts = _validate_profile(routes, kind, *profile_parts)

    if check_cli and tokens:
        # Host / environment / --on binding
        ons = _flag_values(tokens, "--on")
        envs = _flag_values(tokens, "--environment")
        if len(ons) > 1 or len(envs) > 1:
            raise ValueError("duplicate host/environment flags")
        if ons:
            if ons[0] != header["host"]:
                raise ValueError(f"--on {ons[0]} does not match rule block host {header['host']}")
        elif envs and envs[0] != header["host"]:
            raise ValueError(f"--environment {envs[0]} does not match rule block host {header['host']}")
        elif header["host"] != "local" and "worker-start" in tokens:
            raise ValueError(f"rule block host {header['host']} requires --on {header['host']}")

        # Repo binding
        repos = _flag_values(tokens, "--repo")
        if len(repos) > 1:
            raise ValueError("duplicate --repo flags")
        if repos:
            rval = repos[0]
            if entry is None:
                _check_project_less(entries, rval, None)
                if header["repo"] != NO_PROJECT and rval != header["repo"]:
                    raise ValueError(f"--repo {rval} does not match rule block repo {header['repo']}")
            elif rval != header["repo"]:
                if not rval.startswith("path:"):
                    raise ValueError(f"--repo {rval} does not match rule block repo {header['repo']}")
                _bind_to_project(entry, rval, orca_repos)

        # Worktree binding
        wts = _flag_values(tokens, "--worktree")
        if len(wts) > 1:
            raise ValueError("duplicate --worktree flags")
        if wts and wts[0] != header["worktree"]:
            raise ValueError(f"--worktree {wts[0]} does not match rule block worktree {header['worktree']}")

        # Base branch binding
        bases = _flag_values(tokens, "--base-branch")
        if len(bases) > 1:
            raise ValueError("duplicate --base-branch flags")
        if bases and bases[0] != header["base"]:
            raise ValueError(f"--base-branch {bases[0]} does not match rule block base {header['base']}")

        if "worker-start" in tokens and kind == "ship":
            if not wts and not _flag_values(tokens, "--retry-of"):
                raise ValueError("ship worker-start requires --worktree matching the rule block")
            if wts and wts[0] in ("new-child", "new-top-level") and not (repos and bases):
                raise ValueError("ship worker-start on a new worktree requires --repo and --base-branch "
                                 "matching the rule block")

        # Agent / model / effort profile binding (enforced on worker-start)
        if "worker-start" in tokens:
            for flag, pinned in zip(("--agent", "--model", "--effort"), profile_parts):
                vals = _flag_values(tokens, flag)
                if len(vals) > 1:
                    raise ValueError(f"duplicate {flag} flags")
                if pinned != "-" and vals != [pinned]:
                    raise ValueError(f"{flag} requires {pinned} per rule block/Dispatch pin")

    # Second read right before allowing to minimize TOCTOU window on rule changes.
    g2 = load_global_rules(data_dir)
    p2 = _project_snapshot(data_dir, entry, tiered)
    if (g2.sha256, p2.sha256) != (current_global.sha256, current_project.sha256):
        raise ValueError("rules changed concurrently during verification; rebuild brief")
    return header
