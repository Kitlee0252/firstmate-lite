#!/bin/sh
# firstmate-lite installer. Idempotent; links, never copies shared code.
#
#   install.sh [--dry-run] [--uninstall] [--home DIR] [--remove-legacy] [--no-home]
#
# Command skills are PROJECT-scoped to the supervisor home, so ordinary sessions and the
# original Firstmate home never see them (nothing is written to ~/.agents, ~/.claude,
# ~/.codex or ~/.gemini skills). Creates/updates:
#   <FML_HOME>/.claude/skills/<name> -> <repo>/skills/<name>   Claude Code (project skills)
#   <FML_HOME>/.agents/skills/<name> -> <repo>/skills/<name>   Codex repo scope, agy workspace,
#                                                              Gemini CLI workspace alias
#   ~/.local/bin/fml                 -> <repo>/bin/fml
#   <FML_HOME>/AGENTS.md             real in-home copy of <repo>/home/AGENTS.md (harnesses refuse
#                                    imports outside the working dir); `fml` refreshes it at launch
#   <FML_HOME>/.claude/settings.json managed copy (narrow allow-list for data/ state/ + read-only orca,
#                                    plus the guard hooks that enforce the deterministic rules in code, and
#                                    env CLAUDE_CODE_AUTO_COMPACT_WINDOW=200000: native auto-compaction at ~200k)
#   <FML_HOME>/.codex/hooks.json     managed copy of the same hooks for Codex
#   <FML_HOME>/.agents/hooks.json    managed agy SessionStart, PreToolUse and Stop hooks
#   <FML_HOME>/.codex/rules/fml.rules Codex rules for read-only Orca queries
#   <FML_HOME>/CLAUDE.md             copied if absent
#   <FML_HOME>/.fml-managed          sha256 of each managed copy; a hand-edited copy is never
#                                    overwritten (warning instead)
#   <FML_HOME>/data/*                copied from home/data.example only if absent; never overwritten
# FML_HOME defaults to ~/home/projects/firstmate-lite. --uninstall removes only links
# and unmodified copies this script made; data/ and state/ are never touched. --no-home
# installs only the launcher. agy does not read .gemini/skills at workspace scope, so none is made.
set -u

REPO=$(cd "$(dirname "$0")" && pwd -P) || exit 1
dry=0; uninstall=0; legacy=0; dohome=1
FML_HOME_DIR="${FML_HOME:-$HOME/home/projects/firstmate-lite}"

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry=1 ;;
    --uninstall) uninstall=1 ;;
    --remove-legacy) legacy=1 ;;
    --no-home) dohome=0 ;;
    --home) shift; [ $# -gt 0 ] || { echo "install: --home needs a directory" >&2; exit 2; }; FML_HOME_DIR=$1 ;;
    -h|--help) sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "install: unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

# Serialize managed copies and manifest updates with the launcher's refresh.
if [ "$dry" = 0 ] && [ "$dohome" = 1 ] && { [ "$uninstall" = 0 ] || [ -d "$FML_HOME_DIR" ]; }; then
  mkdir -p "$FML_HOME_DIR" || exit 1
  exec 9< "$FML_HOME_DIR"
  python3 -I -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX)' || exit 1
fi

changes=0; conflicts=0
say() { printf '%s\n' "$*"; }
act() { # announce a change; honours --dry-run via $dry
  changes=$((changes + 1))
  if [ "$dry" = 1 ]; then say "would $*"; else say "$*"; fi
}
conflict() { conflicts=$((conflicts + 1)); say "conflict: $* (left untouched)"; }

link_to() { # $1 target, $2 link path, $3 previous absolute skill target
  t=$1; l=$2
  if [ -L "$l" ]; then
    cur=$(readlink "$l")
    if [ "$cur" = "$t" ]; then say "ok: $l"; return; fi
    if [ ! -e "$l" ] || [ "$cur" = "${3:-}" ]; then
      act "relink $l -> $t (was $cur)"
      [ "$dry" = 1 ] || { rm -f "$l" && ln -s "$t" "$l"; }
      return
    fi
    conflict "$l points to $cur, expected $t"; return
  fi
  if [ -e "$l" ]; then conflict "$l exists and is not a symlink"; return; fi
  act "link $l -> $t"
  [ "$dry" = 1 ] || { mkdir -p "$(dirname "$l")" && ln -s "$t" "$l"; }
}

unlink_ours() { # $1 expected target, $2 link path
  l=$2
  if [ -L "$l" ] && [ "$(readlink "$l")" = "$1" ]; then
    act "remove $l"
    [ "$dry" = 1 ] || rm -f "$l"
  elif [ -e "$l" ] || [ -L "$l" ]; then
    say "keep: $l is not ours"
  fi
}

copy_if_absent() { # $1 source file, $2 dest file
  if [ -e "$2" ]; then say "ok: $2 exists"; return; fi
  act "copy $2 (from $1)"
  [ "$dry" = 1 ] || { mkdir -p "$(dirname "$2")" && cp "$1" "$2"; }
}

remove_copy() { # remove dest only if identical to source
  if [ -f "$2" ] && cmp -s "$1" "$2"; then
    act "remove $2"
    [ "$dry" = 1 ] || rm -f "$2"
  elif [ -e "$2" ]; then say "keep: $2 was modified"; fi
}

hash_of() { { shasum -a 256 "$1" 2>/dev/null || sha256sum "$1"; } | awk '{print $1}'; }
MAN="$FML_HOME_DIR/.fml-managed"
man_get() { [ -f "$MAN" ] && awk -v k="$1" '$1==k{print $2}' "$MAN"; }
man_set() { # $1 key, $2 hash (empty hash removes the key); drops the file when empty
  [ "$dry" = 1 ] && return
  { [ -f "$MAN" ] && awk -v k="$1" '$1!=k' "$MAN"; [ -z "$2" ] || echo "$1 $2"; } > "$MAN.new"
  if [ -s "$MAN.new" ]; then mv "$MAN.new" "$MAN"; else rm -f "$MAN.new" "$MAN"; fi
}
# Hashes of earlier installer copies that count as "unmodified" for a managed file.
OLD_agents="894bf9802f6c3d6abe108339e5a13b2f16e0e5e80d5b41d7af6fecd7821df5a4 4ecb1ba97ce39eb46a9f3aa8d4a57da154788b12e0be8c530af6307aa6ca6a29"
OLD_rules="748d97392543b4e527b6439b791bcfd0b8a7926e32f39537da79e69f50ad8a54"
OLD_settings_json="c3a284d952b7283cb9110cf4500158cc026802dc0b10d82b719778360e833965 c4b5fb21c60a116f6da9bcbdeb793409bc05659a88aab8e76ebee91e2f7a9406 31a6a2a60da607cbc3039f8b337011c459044487b9ccbda98eb5568978a514c4 e2ad8c0dd22974f1d7f8451b5519067afd9475c6d932f9d03eaa143671bab6ff d547bdb50c7fd3858c8f2a6ce5a5d9a0d7acae509040d5f8f816236f8a074033"
OLD_hooks_json="92712c0f34a1dff1b54d63f9b4ae164de4ceee4c97d8768d51c45faa4b970f2c e61f9d0d895064a1fcf53270fd129655ad6e8eb1366f77d5fd7a44a22bddf041"
OLD_agy_hooks="869f20e6f3318a34adb81659d4e1ff2a05ae2c2fd3a393a391b342ba07a9c130"

sync_managed() { # $1 source, $2 dest, $3 manifest key, $4 previously shipped hashes
  s=$1; d=$2; k=$3; sh=$(hash_of "$s")
  if [ -L "$d" ]; then
    if [ "$(readlink "$d")" = "$s" ]; then
      act "replace symlink $d with a managed copy of $s"
      [ "$dry" = 1 ] || { rm -f "$d" && cp "$s" "$d" && man_set "$k" "$sh"; }
    else conflict "$d is a symlink to $(readlink "$d"), expected a plain file"; fi
    return
  fi
  if [ ! -e "$d" ]; then
    act "copy $d (from $s)"
    [ "$dry" = 1 ] || { mkdir -p "$(dirname "$d")" && cp "$s" "$d" && man_set "$k" "$sh"; }
    return
  fi
  cur=$(hash_of "$d"); rec=$(man_get "$k")
  if [ "$cur" = "$sh" ]; then
    [ "$rec" = "$sh" ] || man_set "$k" "$sh"; say "ok: $d"
  elif [ "$cur" = "$rec" ] || case " $4 " in *" $cur "*) true ;; *) false ;; esac; then
    act "update $d (unmodified installer copy)"
    [ "$dry" = 1 ] || { cp "$s" "$d" && man_set "$k" "$sh"; }
  else
    say "warn: configuration conflict: $d was modified by hand and differs from $s (left untouched; delete it and re-run to refresh)"
  fi
}

remove_managed() { # $1 source, $2 dest, $3 manifest key, $4 previously shipped hashes
  s=$1; d=$2; k=$3
  if [ -L "$d" ] && [ "$(readlink "$d")" = "$s" ]; then act "remove $d"; [ "$dry" = 1 ] || rm -f "$d"; return; fi
  if [ -f "$d" ]; then
    cur=$(hash_of "$d")
    if [ "$cur" = "$(hash_of "$s")" ] || [ "$cur" = "$(man_get "$k")" ] || case " $4 " in *" $cur "*) true ;; *) false ;; esac; then
      act "remove $d"; [ "$dry" = 1 ] || { rm -f "$d"; man_set "$k" ""; }
    else say "keep: $d was modified"; fi
  elif [ -e "$d" ]; then say "keep: $d is not ours"; fi
}

skill_root="$REPO/skills"
if [ "$dohome" = 1 ] && [ -d "$FML_HOME_DIR" ] && [ "$(cd "$FML_HOME_DIR" && pwd -P)" = "$REPO" ]; then
  # Both client skill directories sit two levels below the checkout.
  skill_root=../../skills
fi

skills=""
for d in "$REPO"/skills/*/; do
  [ -f "${d}SKILL.md" ] && skills="$skills $(basename "$d")"
done
[ -n "$skills" ] || { echo "install: no skills found under $REPO/skills" >&2; exit 1; }

if [ "$uninstall" = 0 ]; then
  link_to "$REPO/bin/fml" "$HOME/.local/bin/fml"
  case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) say "note: $HOME/.local/bin is not on PATH" ;; esac
  if [ "$dohome" = 1 ]; then
    for s in $skills; do
      link_to "$skill_root/$s" "$FML_HOME_DIR/.claude/skills/$s" "$REPO/skills/$s"
      link_to "$skill_root/$s" "$FML_HOME_DIR/.agents/skills/$s" "$REPO/skills/$s"
    done
    sync_managed "$REPO/home/AGENTS.md" "$FML_HOME_DIR/AGENTS.md" AGENTS.md "$OLD_agents"
    copy_if_absent "$REPO/home/CLAUDE.md" "$FML_HOME_DIR/CLAUDE.md"
    sync_managed "$REPO/home/.claude/settings.json" "$FML_HOME_DIR/.claude/settings.json" settings.json "$OLD_settings_json"
    sync_managed "$REPO/home/.codex/hooks.json" "$FML_HOME_DIR/.codex/hooks.json" hooks.json "$OLD_hooks_json"
    sync_managed "$REPO/home/.agents/hooks.json" "$FML_HOME_DIR/.agents/hooks.json" agy-hooks.json "$OLD_agy_hooks"
    sync_managed "$REPO/home/.codex/rules/fml.rules" "$FML_HOME_DIR/.codex/rules/fml.rules" fml.rules "$OLD_rules"
    for f in "$REPO"/home/data.example/*; do
      copy_if_absent "$f" "$FML_HOME_DIR/data/$(basename "$f")"
    done
    if [ ! -d "$FML_HOME_DIR/state" ]; then
      act "mkdir $FML_HOME_DIR/state"
      [ "$dry" = 1 ] || mkdir -p "$FML_HOME_DIR/state"
    fi
  fi
else
  unlink_ours "$REPO/bin/fml" "$HOME/.local/bin/fml"
  if [ "$dohome" = 1 ]; then
    for s in $skills; do
      unlink_ours "$skill_root/$s" "$FML_HOME_DIR/.claude/skills/$s"
      unlink_ours "$skill_root/$s" "$FML_HOME_DIR/.agents/skills/$s"
    done
    remove_managed "$REPO/home/AGENTS.md" "$FML_HOME_DIR/AGENTS.md" AGENTS.md "$OLD_agents"
    remove_copy "$REPO/home/CLAUDE.md" "$FML_HOME_DIR/CLAUDE.md"
    remove_managed "$REPO/home/.claude/settings.json" "$FML_HOME_DIR/.claude/settings.json" settings.json "$OLD_settings_json"
    remove_managed "$REPO/home/.codex/hooks.json" "$FML_HOME_DIR/.codex/hooks.json" hooks.json "$OLD_hooks_json"
    remove_managed "$REPO/home/.agents/hooks.json" "$FML_HOME_DIR/.agents/hooks.json" agy-hooks.json "$OLD_agy_hooks"
    remove_managed "$REPO/home/.codex/rules/fml.rules" "$FML_HOME_DIR/.codex/rules/fml.rules" fml.rules "$OLD_rules"
    say "note: $FML_HOME_DIR/data and state are never removed"
  fi
fi

# Prototype leftovers (project-manager skill and pm launcher): only symlinks are ever removed.
old="$HOME/.agents/skills/project-manager"
legacy_links=""
for l in "$old" "$HOME/.claude/skills/project-manager" "$HOME/.codex/skills/project-manager" \
         "$HOME/.gemini/skills/project-manager" "$HOME/.local/bin/pm"; do
  if [ -L "$l" ]; then
    case $(readlink "$l") in *project-manager*) legacy_links="$legacy_links $l" ;; esac
  fi
done
if [ -n "$legacy_links" ]; then
  if [ "$legacy" = 1 ]; then
    for l in $legacy_links; do act "remove legacy $l"; [ "$dry" = 1 ] || rm -f "$l"; done
  else
    say "note: legacy project-manager links found; re-run with --remove-legacy to remove them"
  fi
fi

say "summary: $changes change(s)$( [ "$dry" = 1 ] && echo ' (dry run, nothing written)' ), $conflicts conflict(s)"
[ "$conflicts" -eq 0 ] || exit 3
exit 0
