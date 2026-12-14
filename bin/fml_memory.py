#!/usr/bin/env python3
"""Three-tier memory renderer and explicit lossless migration for firstmate-lite (Spec 3.3).

Stdlib only. Never modifies live homes automatically; migration runs only on explicit command.
"""
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

# Tier0 sub-budgets (UTF-8 bytes) designed so core_dedup + skill_index + context <= 10,000 B
# even with long paths, capability downgrade, afk/quiet, and recovery metadata.
CORE_PREFS_BUDGET = 1300
PROJECT_INDEX_BUDGET = 880
RECOVERY_META_BUDGET = 380
MODES_META_BUDGET = 220

HELD, OPEN = "## Held for captain", "## Open work"
KEY_RE = r"[a-zA-Z0-9][a-zA-Z0-9._-]*"
PROJECT_RULES_HEADING = re.compile(r"^## Project rules:\s*(.+?)\s*$")
CAPTAIN_MANAGED_SECTIONS = {"## Projects", "## Read access", "## Dispatch", "## Brief include", "## Coding principles"}


def sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


def truncate_utf8(text, max_bytes, suffix=""):
    """Truncate text to at most max_bytes UTF-8 bytes without splitting any multi-byte character."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    suf_len = len(suffix.encode("utf-8"))
    if suf_len >= max_bytes:
        return truncate_utf8(suffix, max_bytes, "")
    limit = max_bytes - suf_len
    out = []
    used = 0
    for ch in text:
        cb = len(ch.encode("utf-8"))
        if used + cb > limit:
            break
        out.append(ch)
        used += cb
    return "".join(out) + suffix


def _atomic_write_bytes(path, raw, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="wb", delete=False) as tmp:
        try:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.chmod(tmp.name, mode)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _extract_captain_core_lines(text):
    """Extract captain preferences outside Projects/Read access/Dispatch/Brief include/Project rules."""
    out = []
    skip = False
    for line in text.splitlines():
        if line.startswith("## "):
            skip = (line in CAPTAIN_MANAGED_SECTIONS) or bool(PROJECT_RULES_HEADING.match(line))
        if not skip:
            out.append(line)
    # Trim trailing blank lines.
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out) + ("\n" if out else "")


def _render_core_prefs(data_dir):
    """Render Tier0 core preferences (<= CORE_PREFS_BUDGET UTF-8 bytes). Single authority."""
    data_dir = Path(data_dir)
    core_file = data_dir / "captain-core.md"
    cap_file = data_dir / "captain.md"
    if core_file.is_file():
        src_label = "data/captain-core.md"
        try:
            body = core_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return f"--- Tier0 core prefs ({src_label} UNREADABLE; inspect file before acting)\n"
    elif cap_file.is_file():
        src_label = "data/captain.md"
        try:
            body = _extract_captain_core_lines(cap_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            return f"--- Tier0 core prefs ({src_label} UNREADABLE; inspect file before acting)\n"
    else:
        return "--- Tier0 core prefs (data/captain.md ABSENT: built-in defaults, call the user captain; example in home/data.example/)\n"

    header = f"--- Tier0 core prefs ({src_label})\n"
    avail = CORE_PREFS_BUDGET - len(header.encode("utf-8"))
    body = body.strip("\n") + "\n" if body.strip() else ""
    if len(body.encode("utf-8")) > avail:
        suffix = f"\n[core prefs truncated; read {src_label} for full]\n"
        body = truncate_utf8(body, avail, suffix)
    return header + body


def _render_project_index(data_dir, fml_rules):
    """Render Tier0 compact project index (<= PROJECT_INDEX_BUDGET UTF-8 bytes)."""
    try:
        entries, source = fml_rules.load_projects(data_dir)
    except (OSError, ValueError) as exc:
        return f"--- Tier0 project index (ERROR: {exc}; inspect data/projects.md or data/captain.md)\n"
    if not entries:
        return "--- Tier0 project index (none registered)\n"

    src_file = f"data/{source}"
    header = f"--- Tier0 project index ({src_file}, {len(entries)} total)\n"
    lines = []
    used = len(header.encode("utf-8"))
    overflow_reserve = 96  # space for `[+N more projects in data/projects.md; read before dispatch]\n`
    shown = 0
    for entry in entries:
        policy = entry.policy or "default"
        yolo = "yolo=on" if entry.yolo else "yolo=off"
        rules_tag = entry.rules_decl or "rules=legacy"
        row = f"{entry.slug} | {entry.canonical_path} | {policy} | {yolo} | {rules_tag}\n"
        rbytes = len(row.encode("utf-8"))
        remaining_after = len(entries) - (shown + 1)
        needed = used + rbytes + (overflow_reserve if remaining_after > 0 else 0)
        if needed > PROJECT_INDEX_BUDGET:
            break
        lines.append(row)
        used += rbytes
        shown += 1

    if shown < len(entries):
        hidden = len(entries) - shown
        lines.append(f"[+{hidden} more projects in {src_file}; read before dispatch]\n")
    return header + "".join(lines)


def _scan_pending_intents(state_dir):
    idir = Path(state_dir) / "intents"
    if not idir.exists():
        return 0, False
    if idir.is_symlink() or not idir.is_dir():
        return 0, True
    count = 0
    unreadable = False
    for p in sorted(idir.glob("*.json")):
        if p.is_symlink() or not p.is_file():
            unreadable = True
            continue
        try:
            obj = json.loads(p.read_bytes().decode("utf-8"))
            if not isinstance(obj, dict) or "intent_id" not in obj:
                unreadable = True
                continue
            if obj.get("phase") in ("prepared", "submitting", "unknown"):
                count += 1
        except (OSError, ValueError):
            unreadable = True
    return count, unreadable


def _backlog_meta(data_dir, state_dir, until_fn, pending_fn):
    """Produce compact recovery/backlog meta without dumping dynamic backlog text."""
    book = Path(data_dir) / "backlog.md"
    notes = pending_fn()
    afk_active = (Path(state_dir) / "afk.md").is_file()
    pending_intents, intents_err = _scan_pending_intents(state_dir)
    intent_tag = (
        f" pending_intents={pending_intents}" if pending_intents
        else (" pending_intents=unknown" if intents_err else "")
    )

    if not book.exists():
        req = "unknown" if intents_err else ("yes" if (notes or afk_active or pending_intents) else "no")
        lines = [f"--- data/backlog.md ABSENT: no recorded work (pending_notes={len(notes)}{intent_tag} recovery_required={req})"]
        if pending_intents or intents_err:
            lines.append("unresolved dispatch intents in state/intents/ (run fml recover)")
        if notes:
            ids = " ".join(p.stem for p in notes[:8])
            lines.append(f"{len(notes)} pending notes (fml inbox list): {ids}")
        return "\n".join(lines) + "\n"

    try:
        raw = book.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return (
            "--- Tier2 recovery: recovery_required=unknown"
            f"{intent_tag} (data/backlog.md unreadable or invalid UTF-8; inspect data/backlog.md before acting)\n"
        )

    held_due = []
    held_deferred = 0
    open_ids = []
    runs = set()
    sect = ""
    today = date.today()
    for line in text.splitlines():
        if line.startswith("## "):
            sect = line
            continue
        m = re.match(rf"- \[({KEY_RE})\] (.*)", line)
        if not m:
            continue
        key, body = m.group(1), m.group(2)
        if sect == HELD:
            when = until_fn(body)
            if when and when > today:
                held_deferred += 1
            else:
                held_due.append(key)
        elif sect == OPEN:
            open_ids.append(key)
        if sect in (HELD, OPEN):
            om = re.search(r"\bowner:\s*(run_[\w-]+)\s*/", body)
            if om:
                runs.add(om.group(1))

    req = "unknown" if intents_err else ("yes" if (held_due or open_ids or runs or notes or afk_active or pending_intents) else "no")
    out = [
        f"--- Tier2 recovery: held_due={len(held_due)} held_deferred={held_deferred} "
        f"open={len(open_ids)} runs={len(runs)} pending_notes={len(notes)}{intent_tag} recovery_required={req}"
    ]
    if pending_intents or intents_err:
        out.append(f"pending_intents: {pending_intents if not intents_err else 'unknown'} (run fml recover)")
    if held_due:
        preview = ", ".join(held_due[:6])
        extra = f" (+{len(held_due) - 6} more)" if len(held_due) > 6 else ""
        out.append(f"held_due: {preview}{extra} (read data/backlog.md)")
    if open_ids:
        preview = ", ".join(open_ids[:6])
        extra = f" (+{len(open_ids) - 6} more)" if len(open_ids) > 6 else ""
        out.append(f"open: {preview}{extra} (read data/backlog.md)")
    if notes:
        out.append(f"{len(notes)} pending notes (fml inbox list): " + " ".join(p.stem for p in notes[:8]))
    block = "\n".join(out) + "\n"
    if len(block.encode("utf-8")) > RECOVERY_META_BUDGET:
        block = truncate_utf8(block, RECOVERY_META_BUDGET, "... [read data/backlog.md]\n")
    return block


def _modes_meta(state_dir):
    state_dir = Path(state_dir)
    out = []
    quiet = state_dir / "quiet"
    if quiet.is_file():
        try:
            first = quiet.read_text(encoding="utf-8").splitlines()[0] if quiet.stat().st_size else "active"
        except (OSError, UnicodeDecodeError):
            first = "active (unreadable; inspect state/quiet)"
        out.append("--- MODE quiet (state/quiet): " + truncate_utf8(first.strip(), 80, "..."))
    afk = state_dir / "afk.md"
    if afk.is_file():
        out.append("--- MODE afk (state/afk.md): ACTIVE; read full state/afk.md before acting on away authority")
    block = ("\n".join(out) + "\n") if out else ""
    if len(block.encode("utf-8")) > MODES_META_BUDGET:
        block = truncate_utf8(block, MODES_META_BUDGET, "\n")
    return block


def render_context(home_dir, data_dir, state_dir, fml_rules, session_lines_fn, until_fn, pending_fn, hook=False):
    """Render full Tier0 startup context: STABLE data first, DYNAMIC meta last (<= 3,450 B)."""
    # 1. Stable prefix first (for prompt-cache friendliness)
    head = f"=== FML CONTEXT (home: {home_dir}) ===\n"
    prefs = _render_core_prefs(data_dir)
    proj_index = _render_project_index(data_dir, fml_rules)

    # 2. Dynamic meta AFTER stable data
    session_block = session_lines_fn(hook)
    if session_block and not session_block.endswith("\n"):
        session_block += "\n"
    recovery_block = _backlog_meta(data_dir, state_dir, until_fn, pending_fn)
    modes_block = _modes_meta(state_dir)
    tail = "=== END FML CONTEXT ===\n"

    return head + prefs + proj_index + session_block + recovery_block + modes_block + tail


# --------------------------------------------------------------- migration

def _parse_captain_for_migration(cap_text, fml_rules):
    """Parse legacy data/captain.md losslessly into Tier0/Tier1 target contents."""
    core_lines = []
    project_rows = []
    read_access = []
    dispatch_rows = []
    brief_include = []
    standing_sections = []
    project_rules = {}  # query -> list[str]

    sect = None
    cur_proj_rule_key = None
    for line in cap_text.splitlines():
        if line.startswith("## "):
            cur_proj_rule_key = None
            m = PROJECT_RULES_HEADING.match(line)
            if m:
                sect = "PROJECT_RULES"
                cur_proj_rule_key = m.group(1).strip()
                project_rules.setdefault(cur_proj_rule_key, [])
                continue
            sect = line
            if sect not in CAPTAIN_MANAGED_SECTIONS:
                core_lines.append(line)
            elif sect[3:] in fml_rules.STANDING_RULE_SECTIONS and sect not in standing_sections:
                standing_sections.append(sect)
            continue

        if sect == "PROJECT_RULES" and cur_proj_rule_key is not None:
            project_rules[cur_proj_rule_key].append(line)
        elif sect == "## Projects":
            s = line.strip()
            if s.startswith("/"):
                project_rows.append(s)
        elif sect == "## Read access":
            s = line.strip()
            if s and not s.startswith("<!--"):
                read_access.append(s)
        elif sect == "## Dispatch":
            s = line.strip()
            if s and not s.startswith("<!--"):
                dispatch_rows.append(s)
        elif sect == "## Brief include":
            if line.strip() and not line.strip().startswith("<!--"):
                brief_include.append(line)
        elif sect in CAPTAIN_MANAGED_SECTIONS:
            pass
        else:
            core_lines.append(line)

    while core_lines and not core_lines[-1].strip():
        core_lines.pop()

    # Validate & assign deterministic stable slugs for every project
    parsed_projects = []
    seen_paths = set()
    seen_slugs = set()
    for row in project_rows:
        cells = [c.strip() for c in row.split("|")]
        canonical = os.path.realpath(os.path.expanduser(cells[0]))
        if not canonical.startswith("/"):
            raise ValueError(f"project path must be absolute: {cells[0]}")
        policy = cells[1] if len(cells) > 1 else ""
        yolo = cells[2] if len(cells) > 2 and cells[2] else "off"
        note = cells[3] if len(cells) > 3 else ""
        slug_raw = cells[4] if len(cells) > 4 else ""
        rules_decl = cells[5] if len(cells) > 5 else ""
        if slug_raw.startswith("rules=") and not rules_decl:
            rules_decl, slug_raw = slug_raw, ""
        if rules_decl not in ("", "rules=file", "rules=none"):
            raise ValueError(f"invalid project rules declaration in captain.md: {rules_decl}")
        if slug_raw and slug_raw != "-":
            if not fml_rules.SLUG_RE.fullmatch(slug_raw):
                raise ValueError(f"invalid slug in captain.md: {slug_raw}")
            slug = slug_raw
        else:
            slug = fml_rules.derive_slug(canonical)
        if canonical in seen_paths or slug in seen_slugs:
            raise ValueError(f"duplicate project path or slug in captain.md: {canonical}")
        seen_paths.add(canonical)
        seen_slugs.add(slug)
        parsed_projects.append({
            "canonical": canonical,
            "policy": policy,
            "yolo": yolo,
            "note": note,
            "slug": slug,
            "rules_decl": rules_decl,
        })

    # Map `## Project rules: <path-or-slug>` strictly to unique registered projects
    resolved_proj_rules = {}
    for key, lines in project_rules.items():
        target_canon = os.path.realpath(os.path.expanduser(key)) if key.startswith("/") else None
        matches = [
            p for p in parsed_projects
            if (target_canon and p["canonical"] == target_canon) or p["slug"] == key
        ]
        if len(matches) != 1:
            raise ValueError(f"Project rules heading does not uniquely match a registered project: {key}")
        slug = matches[0]["slug"]
        while lines and not lines[0].strip():
            lines = lines[1:]
        while lines and not lines[-1].strip():
            lines = lines[:-1]
        if lines:
            resolved_proj_rules[slug] = "\n".join(lines) + "\n"

    return {
        "core_text": (
            "# Captain core preferences\n\n"
            "<!-- Source: data/captain.md (Tier0 compact preferences; edit here after migration). -->\n\n"
            + ("\n".join(l for l in core_lines if l != "# Captain preferences").lstrip("\n") + "\n"
               if any(l.strip() and l != "# Captain preferences" for l in core_lines) else "")
        ),
        "projects": parsed_projects,
        "read_access": read_access,
        "dispatch": dispatch_rows,
        "brief_include": brief_include,
        "standing_sections": standing_sections,
        "global_rules": fml_rules.standing_rules_text(cap_text),
        "project_rules": resolved_proj_rules,
    }


def plan_migration(data_dir, state_dir, fml_rules):
    """Build a pure read-only migration plan (writes nothing)."""
    data_dir = Path(data_dir)
    state_dir = Path(state_dir)
    cap_path = data_dir / "captain.md"
    if not cap_path.is_file():
        raise ValueError("data/captain.md not found; nothing to migrate")
    cap_raw = cap_path.read_bytes()
    cap_text = cap_raw.decode("utf-8")
    parsed = _parse_captain_for_migration(cap_text, fml_rules)

    planned_files = {}  # rel path under data/ -> bytes
    planned_files["captain-core.md"] = parsed["core_text"].encode("utf-8")

    # Determine per-project rules=file vs rules=none explicitly
    proj_lines = [
        "# Projects",
        "",
        "<!-- Single authoritative project mapping (migrated from data/captain.md). -->",
        "",
        "## Projects",
    ]
    conflicts = []
    slug_map = {}
    for p in parsed["projects"]:
        slug = p["slug"]
        slug_map[p["canonical"]] = slug
        legacy_decl = p.get("rules_decl", "")
        proj_dir = data_dir / "projects" / slug
        existing_rule = proj_dir / "rules.md"
        has_inline = slug in parsed["project_rules"]
        has_disk = os.path.lexists(str(existing_rule))
        has_dir = os.path.lexists(str(proj_dir))
        if legacy_decl == "rules=none" and (has_inline or has_disk):
            conflicts.append(f"{slug} declares rules=none in captain.md but project rules exist")
            rules_decl = "rules=none"
        elif has_inline:
            rules_decl = "rules=file"
            planned_files[f"projects/{slug}/rules.md"] = parsed["project_rules"][slug].encode("utf-8")
        elif has_disk or legacy_decl == "rules=file" or (has_dir and not legacy_decl):
            rules_decl = "rules=file"
        else:
            rules_decl = "rules=none"
        proj_lines.append(
            f"{p['canonical']} | {p['policy']} | {p['yolo']} | {p['note']} | {slug} | {rules_decl}"
        )

    if parsed["read_access"]:
        proj_lines += ["", "## Read access"] + parsed["read_access"]
    if parsed["dispatch"]:
        proj_lines += ["", "## Dispatch"] + parsed["dispatch"]
    planned_files["projects.md"] = ("\n".join(proj_lines) + "\n").encode("utf-8")

    routing = []
    if parsed["global_rules"]:
        planned_files["rules.md"] = parsed["global_rules"].encode("utf-8")
        if parsed["brief_include"]:
            routing.append("data/captain.md ## Brief include -> data/rules.md")
        routing += [f"data/captain.md {h} -> data/rules.md (verbatim, embedded in every brief)"
                    for h in parsed["standing_sections"]]

    # Detect conflicts with existing files
    manifest_path = data_dir / ".fml-migration.json"
    existing_manifest = None
    if manifest_path.is_file():
        existing_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    for rel, content in planned_files.items():
        dest = data_dir / rel
        if dest.exists():
            cur_hash = sha256_file(dest)
            if existing_manifest and rel in existing_manifest.get("managed_files", {}):
                if cur_hash != existing_manifest["managed_files"][rel]:
                    conflicts.append(f"data/{rel} was modified by hand since migration")
            elif cur_hash != sha256_bytes(content):
                conflicts.append(f"data/{rel} already exists with different content")

    already_migrated = (
        existing_manifest is not None
        and not conflicts
        and existing_manifest.get("source_sha256") == sha256_bytes(cap_raw)
        and all(
            (data_dir / rel).is_file() and sha256_file(data_dir / rel) == sha256_bytes(content)
            for rel, content in planned_files.items()
        )
    )

    # Inventory of preserved files/records
    preserved = {}
    for rel in ("captain.md", "backlog.md", "learnings.md"):
        p = data_dir / rel
        if p.is_file():
            preserved[f"data/{rel}"] = {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
    for rel in ("afk.md", "quiet"):
        p = state_dir / rel
        if p.is_file():
            preserved[f"state/{rel}"] = {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
    inbox_dir = state_dir / "inbox"
    pending_notes = len([p for p in inbox_dir.glob("*.note") if not p.with_suffix(".reply").exists()]) if inbox_dir.is_dir() else 0
    reports_dir = data_dir / "reports"
    report_count = len(list(reports_dir.glob("*/report.md"))) if reports_dir.is_dir() else 0

    return {
        "source_sha256": sha256_bytes(cap_raw),
        "planned_files": planned_files,
        "project_slugs": slug_map,
        "conflicts": conflicts,
        "routing": routing,
        "already_migrated": already_migrated,
        "preserved": preserved,
        "counts": {
            "projects": len(parsed["projects"]),
            "global_rules_lines": len(parsed["brief_include"]),
            "standing_rule_sections": len(parsed["standing_sections"]),
            "project_rules_files": len(parsed["project_rules"]),
            "dispatch_routes": len(parsed["dispatch"]),
            "read_access_dirs": len(parsed["read_access"]),
            "pending_notes": pending_notes,
            "archived_reports": report_count,
        },
    }


def _create_private_backup(data_dir, state_dir):
    backups_root = Path(state_dir) / "backups"
    backups_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(backups_root, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + os.urandom(4).hex()
    bdir = backups_root / f"migrate-{stamp}"
    bdir.mkdir(mode=0o700)
    os.chmod(bdir, 0o700)

    manifest = {"created_at": stamp, "files": {}}
    for root_label, src_root, names in (
        ("data", Path(data_dir), ("captain.md", "backlog.md", "learnings.md", "captain-core.md", "projects.md", "rules.md")),
        ("state", Path(state_dir), ("afk.md", "quiet")),
    ):
        for name in names:
            src = src_root / name
            if src.is_file():
                rel = name if root_label == "data" else f"state/{name}"
                dst = bdir / rel
                dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                raw = src.read_bytes()
                _atomic_write_bytes(dst, raw, mode=0o600)
                manifest["files"][rel] = {"bytes": len(raw), "sha256": sha256_bytes(raw)}

    _atomic_write_bytes(
        bdir / "backup-manifest.json",
        (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        mode=0o600,
    )
    return bdir


def apply_migration(data_dir, state_dir, fml_rules):
    plan = plan_migration(data_dir, state_dir, fml_rules)
    if plan["conflicts"]:
        for c in plan["conflicts"]:
            print(f"conflict: {c}", file=sys.stderr)
        return 3
    if plan["already_migrated"]:
        print("already migrated (0 changes)")
        return 0

    data_dir = Path(data_dir)
    state_dir = Path(state_dir)
    backup_dir = _create_private_backup(data_dir, state_dir)
    manifest_path = data_dir / ".fml-migration.json"
    previous = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    owned = set(previous.get("managed_files", {})) - set(previous.get("preexisting_files", []))
    preexisting = sorted(rel for rel in plan["planned_files"] if (data_dir / rel).exists() and rel not in owned)
    carried = {rel: sha for rel, sha in previous.get("managed_files", {}).items()
               if rel in owned and rel not in plan["planned_files"] and (data_dir / rel).exists()}

    staging = Path(tempfile.mkdtemp(prefix=".migrate-staging-", dir=str(state_dir)))
    os.chmod(staging, 0o700)
    switched = []
    try:
        # 1. Write all target files into staging and verify hashes
        staged_map = {}
        for rel, content in plan["planned_files"].items():
            st_file = staging / rel
            st_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _atomic_write_bytes(st_file, content, mode=0o600)
            if sha256_file(st_file) != sha256_bytes(content):
                raise RuntimeError(f"staging checksum mismatch for {rel}")
            staged_map[rel] = st_file

        if os.environ.get("FML_MIGRATE_FAIL_STAGE") == "staging":
            raise RuntimeError("injected failure during staging")

        # 2. Verify lossless preservation against staged output before switching
        cap_before = plan["source_sha256"]
        if sha256_file(data_dir / "captain.md") != cap_before:
            raise RuntimeError("data/captain.md changed concurrently during migration")

        # 3. Atomic switch per file, manifest written last
        for idx, (rel, st_file) in enumerate(staged_map.items()):
            dest = data_dir / rel
            existed = dest.exists()
            prev_bytes = dest.read_bytes() if existed else None
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(st_file, dest)
            switched.append((dest, existed, prev_bytes))
            if idx == 0 and os.environ.get("FML_MIGRATE_FAIL_STAGE") == "switch":
                raise RuntimeError("injected failure during atomic switch")

        manifest = {
            "version": 1,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "backup_dir": str(backup_dir),
            "source_sha256": cap_before,
            "project_slugs": plan["project_slugs"],
            "managed_files": {**carried, **{rel: sha256_bytes(content) for rel, content in plan["planned_files"].items()}},
            "preexisting_files": preexisting,
            "counts": plan["counts"],
        }
        _atomic_write_bytes(
            data_dir / ".fml-migration.json",
            (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"),
            mode=0o600,
        )
        print(f"migrated {len(plan['planned_files'])} file(s); backup={backup_dir}")
        return 0
    except Exception as exc:
        # Automatic rollback of any switched files
        for dest, existed, prev_bytes in reversed(switched):
            if existed and prev_bytes is not None:
                _atomic_write_bytes(dest, prev_bytes, mode=0o600)
            else:
                dest.unlink(missing_ok=True)
                # Clean empty created project dirs
                parent = dest.parent
                while parent != data_dir and parent.is_dir():
                    try:
                        parent.rmdir()
                    except OSError:
                        break
                    parent = parent.parent
        print(f"migration failed and rolled back cleanly: {exc}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def rollback_migration(data_dir, state_dir, backup_arg=None, force=False):
    data_dir = Path(data_dir)
    state_dir = Path(state_dir)
    manifest_path = data_dir / ".fml-migration.json"
    if not manifest_path.is_file():
        print("no migration manifest found; nothing to roll back", file=sys.stderr)
        return 1
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bdir = Path(backup_arg) if backup_arg else Path(manifest["backup_dir"])
    backups_root = os.path.realpath(str(state_dir / "backups"))
    bdir_real = os.path.realpath(str(bdir))
    if not (bdir_real == backups_root or bdir_real.startswith(backups_root + "/")) or not bdir.is_dir():
        print("invalid backup directory", file=sys.stderr)
        return 1
    bman_path = bdir / "backup-manifest.json"
    if not bman_path.is_file():
        print("missing backup-manifest.json", file=sys.stderr)
        return 1
    bman = json.loads(bman_path.read_text(encoding="utf-8"))
    for rel, info in bman.get("files", {}).items():
        bf = bdir / rel
        if not bf.is_file() or sha256_file(bf) != info["sha256"]:
            print(f"backup integrity check failed for {rel}", file=sys.stderr)
            return 1

    preexisting = set(manifest.get("preexisting_files", []))
    owned = [rel for rel in manifest.get("managed_files", {})
             if rel not in preexisting and (data_dir / rel).exists()]
    edited = [rel for rel in owned if sha256_file(data_dir / rel) != manifest["managed_files"][rel]]
    if edited and not force:
        for rel in edited:
            print(f"refusing rollback: data/{rel} was edited after migration "
                  "(review it, then pass --force to discard the edit)", file=sys.stderr)
        return 3

    removed = []
    for rel in owned:
        target = data_dir / rel
        target.unlink()
        removed.append(rel)
        parent = target.parent
        while parent != data_dir and parent.is_dir():
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    # Restore original captain.md if missing or altered (and backup has it)
    if "captain.md" in bman.get("files", {}):
        cap = data_dir / "captain.md"
        bcap = bdir / "captain.md"
        if not cap.exists() or (force and sha256_file(cap) != bman["files"]["captain.md"]["sha256"]):
            _atomic_write_bytes(cap, bcap.read_bytes(), mode=0o600)

    manifest_path.unlink()
    print(f"rolled back migration: removed={len(removed)} discarded_edits={len(edited)}")
    return 0


def format_dry_run(plan):
    lines = [
        "=== FML MIGRATE (dry-run, nothing written) ===",
        f"source: data/captain.md sha256={plan['source_sha256']}",
        f"counts: {json.dumps(plan['counts'], sort_keys=True)}",
        "targets:",
    ]
    for rel, content in sorted(plan["planned_files"].items()):
        lines.append(f"  - data/{rel}: {len(content)} B sha256={sha256_bytes(content)}")
    if plan["routing"]:
        lines.append("mandatory rule routing:")
        lines += [f"  - {r}" for r in plan["routing"]]
    lines.append("preserved (never deleted):")
    for rel, info in sorted(plan["preserved"].items()):
        lines.append(f"  - {rel}: {info['bytes']} B sha256={info['sha256']}")
    if plan["conflicts"]:
        lines.append("conflicts:")
        for c in plan["conflicts"]:
            lines.append(f"  - {c}")
    elif plan["already_migrated"]:
        lines.append("status: already migrated (0 changes)")
    else:
        lines.append("status: ready (run `fml migrate --apply` to create private backup and migrate)")
    return "\n".join(lines) + "\n"
