#!/usr/bin/env bash
# install.sh — Idempotent installer for the a-mail multi-agent messaging system.
#
# Creates ~/.a-mail/ layout, symlinks bin/amail & bin/amail-notify.sh, symlinks
# SKILL.md into installed AI harness skill directories, and optionally installs
# the passive macOS LaunchAgent notifier.

set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AMAIL_HOME="${AMAIL_HOME:-$HOME/.a-mail}"
NOTIFIER_MODE="auto"    # auto | watchpaths | fswatch
INSTALL_NOTIFIER=1
LOAD_NOTIFIER=1
INSTALL_HOOKS=1
INSTALL_MCP=1
ALL_HARNESSES=0
DRY_RUN=0
EXTRA_HARNESS_DIRS=()

PLIST_LABEL="com.user.amail.notifier"
LAUNCH_AGENTS_DIR="$HOME/Library/LaunchAgents"
PLIST_DEST="$LAUNCH_AGENTS_DIR/${PLIST_LABEL}.plist"

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

Options:
  --home <dir>                Override a-mail home directory (default: ~/.a-mail)
  --all-harnesses             Create & link skill dirs for Antigravity, Claude, and Codex
                              even if a harness's config dir does not exist yet
  --harness-dir <dir>         Additional skill directory to symlink SKILL.md into (repeatable)
  --notifier-mode <mode>      LaunchAgent watcher mode: auto | watchpaths | fswatch (default: auto)
  --no-notifier               Skip installing/loading the macOS LaunchAgent
  --no-load                   Write the LaunchAgent plist without loading it via launchctl
  --no-hooks                  Skip installing Tier 2 SessionStart hooks for Antigravity/Claude Code
  --no-mcp                    Skip registering the a-mail stdio MCP server in Antigravity/Claude Code
  --dry-run                   Show what would be done without modifying anything
  -h, --help                  Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --home)
      AMAIL_HOME="${2:-}"
      shift 2
      ;;
    --all-harnesses)
      ALL_HARNESSES=1
      shift
      ;;
    --harness-dir)
      EXTRA_HARNESS_DIRS+=("${2:-}")
      shift 2
      ;;
    --notifier-mode)
      NOTIFIER_MODE="${2:-auto}"
      shift 2
      ;;
    --no-notifier)
      INSTALL_NOTIFIER=0
      shift
      ;;
    --no-load)
      LOAD_NOTIFIER=0
      shift
      ;;
    --no-hooks)
      INSTALL_HOOKS=0
      shift
      ;;
    --no-mcp)
      INSTALL_MCP=0
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "install.sh: unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "$NOTIFIER_MODE" in
  auto|watchpaths|fswatch) ;;
  *)
    echo "install.sh: invalid --notifier-mode '$NOTIFIER_MODE' (expected auto, watchpaths, or fswatch)" >&2
    exit 2
    ;;
esac

run_cmd() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] %s\n' "$*"
  else
    "$@"
  fi
}

resolve_python_bin() {
  local candidate
  for candidate in \
    /opt/homebrew/bin/python3 \
    /usr/local/bin/python3 \
    /Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/Current/bin/python3 \
    /Applications/Xcode.app/Contents/Developer/Library/Frameworks/Python3.framework/Versions/Current/bin/python3
  do
    if [[ -x "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  command -v python3
}

PYTHON_BIN="$(resolve_python_bin)"

write_amail_launcher() {
  local dst="$1"
  local py_bin="$2"
  local script_src="$3"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "  [dry-run] write direct-Python launcher $dst -> $py_bin $script_src"
    return 0
  fi
  mkdir -p "$(dirname "$dst")"
  local tmp="${dst}.tmp.$$"
  cat > "$tmp" <<EOF
#!/bin/sh
exec "${py_bin}" "${script_src}" "\$@"
EOF
  chmod +x "$tmp"
  # Atomic rename replaces any previous symlink without dereferencing it.
  mv -f "$tmp" "$dst"
  echo "  [launcher] $dst -> $py_bin $script_src"
}

link_file() {
  local src="$1"
  local dst="$2"
  local dst_dir
  dst_dir="$(dirname "$dst")"
  run_cmd mkdir -p "$dst_dir"
  if [[ -L "$dst" ]]; then
    local current_target
    current_target="$(readlink "$dst")"
    if [[ "$current_target" == "$src" ]]; then
      echo "  [ok] symlink already points to $src -> $dst"
      return 0
    fi
  elif [[ -e "$dst" ]]; then
    local backup="${dst}.bak.$(date +%Y%m%d%H%M%S)"
    echo "  [backup] existing file moved to $backup"
    run_cmd mv "$dst" "$backup"
  fi
  run_cmd ln -sfn "$src" "$dst"
  echo "  [linked] $dst -> $src"
}

echo "==> Installing a-mail from $REPO_DIR"
echo "    AMAIL_HOME: $AMAIL_HOME"

# 1. Ensure scripts are executable
run_cmd chmod +x "$REPO_DIR/bin/amail" "$REPO_DIR/bin/amail-notify.sh"

# 2. Create ~/.a-mail directory structure
echo "==> Setting up $AMAIL_HOME directory structure"
run_cmd mkdir -p \
  "$AMAIL_HOME/inbox/antigravity" \
  "$AMAIL_HOME/inbox/claude" \
  "$AMAIL_HOME/inbox/codex" \
  "$AMAIL_HOME/outbox" \
  "$AMAIL_HOME/processing" \
  "$AMAIL_HOME/archive" \
  "$AMAIL_HOME/bin" \
  "$AMAIL_HOME/state"

if [[ ! -f "$AMAIL_HOME/config.json" ]]; then
  run_cmd cp "$REPO_DIR/templates/config.default.json" "$AMAIL_HOME/config.json"
  echo "  [created] $AMAIL_HOME/config.json"
else
  echo "  [ok] preserving existing $AMAIL_HOME/config.json"
fi

# 3. Install fast direct-Python CLI launcher and link notifier into ~/.a-mail/bin/
echo "==> Installing helper scripts into $AMAIL_HOME/bin/"
write_amail_launcher "$AMAIL_HOME/bin/amail" "$PYTHON_BIN" "$REPO_DIR/bin/amail"
link_file "$REPO_DIR/bin/amail-notify.sh" "$AMAIL_HOME/bin/amail-notify.sh"

# 4. Symlink SKILL.md into installed harness skill directories
echo "==> Linking SKILL.md into AI harnesses"

# Each entry: "name|detect_parent_dir|skill_dir"
HARNESS_SPECS=(
  "Antigravity|$HOME/.gemini/config|$HOME/.gemini/config/skills/a-mail"
  "Claude Code|$HOME/.claude|$HOME/.claude/skills/a-mail"
  "Codex|$HOME/.codex|$HOME/.codex/skills/a-mail"
)

LINKED_COUNT=0
for spec in "${HARNESS_SPECS[@]}"; do
  IFS='|' read -r h_name h_detect h_skill_dir <<< "$spec"
  if [[ "$ALL_HARNESSES" -eq 1 || -d "$h_detect" ]]; then
    echo "  Harness: $h_name"
    link_file "$REPO_DIR/SKILL.md" "$h_skill_dir/SKILL.md"
    LINKED_COUNT=$((LINKED_COUNT + 1))
  else
    echo "  [skip] $h_name ($h_detect not found; pass --all-harnesses to pre-create)"
  fi
done

if [[ "${#EXTRA_HARNESS_DIRS[@]}" -gt 0 ]]; then
  for custom_dir in "${EXTRA_HARNESS_DIRS[@]}"; do
    echo "  Harness (custom): $custom_dir"
    link_file "$REPO_DIR/SKILL.md" "$custom_dir/SKILL.md"
    LINKED_COUNT=$((LINKED_COUNT + 1))
  done
fi

if [[ "$LINKED_COUNT" -eq 0 ]]; then
  echo "  [warn] No harness directories were found. Re-run with --all-harnesses or --harness-dir <path>."
fi

# 4b. Configure Tier 2 SessionStart lifecycle hooks (passive, header-only unread pokes)
if [[ "$INSTALL_HOOKS" -eq 1 ]]; then
  echo "==> Configuring Tier 2 SessionStart hooks (passive unread-mail poke)"
  AMAIL_CMD="$AMAIL_HOME/bin/amail"

  if [[ "$ALL_HARNESSES" -eq 1 || -d "$HOME/.gemini/config" ]]; then
    AGY_HOOKS="$HOME/.gemini/config/hooks.json"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] merge a-mail-inbox SessionStart hook into $AGY_HOOKS"
    else
      mkdir -p "$(dirname "$AGY_HOOKS")"
      TMPDIR=/tmp "$PYTHON_BIN" - "$AGY_HOOKS" "$AMAIL_CMD" <<'PYEOF'
import json, os, sys
from pathlib import Path

hooks_path = Path(sys.argv[1])
amail_cmd = sys.argv[2]

data = {}
if hooks_path.exists():
    raw = hooks_path.read_text(encoding="utf-8").strip()
    if raw:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise SystemExit(f"Expected JSON object in {hooks_path}")

data["a-mail-inbox"] = {
    "SessionStart": [
        {
            "type": "command",
            "command": f"{amail_cmd} hook-check antigravity --format antigravity",
            "timeout": 5,
        }
    ]
}

tmp = hooks_path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
os.replace(tmp, hooks_path)
PYEOF
      echo "  [configured] Antigravity SessionStart hook in $AGY_HOOKS"
    fi
  fi

  if [[ "$ALL_HARNESSES" -eq 1 || -d "$HOME/.claude" ]]; then
    CLAUDE_SETTINGS="$HOME/.claude/settings.json"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] merge SessionStart hook into $CLAUDE_SETTINGS"
    else
      mkdir -p "$(dirname "$CLAUDE_SETTINGS")"
      TMPDIR=/tmp "$PYTHON_BIN" - "$CLAUDE_SETTINGS" "$AMAIL_CMD" <<'PYEOF'
import json, os, sys
from pathlib import Path

settings_path = Path(sys.argv[1])
amail_cmd = sys.argv[2]
target_cmd = f"{amail_cmd} hook-check claude --format claude"

data = {}
if settings_path.exists():
    raw = settings_path.read_text(encoding="utf-8").strip()
    if raw:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise SystemExit(f"Expected JSON object in {settings_path}")

hooks = data.setdefault("hooks", {})
session_start = hooks.setdefault("SessionStart", [])

already = False
for entry in session_start:
    for h in entry.get("hooks", []):
        cmd = str(h.get("command", ""))
        if "amail hook-check claude" in cmd:
            h["command"] = target_cmd
            already = True

if not already:
    session_start.append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": target_cmd,
                }
            ]
        }
    )

tmp = settings_path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
os.replace(tmp, settings_path)
PYEOF
      echo "  [configured] Claude Code SessionStart hook in $CLAUDE_SETTINGS"
    fi
  fi
fi

# 4c. Register zero-dependency a-mail MCP server (second substrate alongside CLI)
if [[ "$INSTALL_MCP" -eq 1 ]]; then
  echo "==> Configuring a-mail stdio MCP server"
  AMAIL_CMD="$AMAIL_HOME/bin/amail"

  if [[ "$ALL_HARNESSES" -eq 1 || -d "$HOME/.gemini/config" ]]; then
    AGY_MCP="$HOME/.gemini/config/mcp_config.json"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] merge a-mail MCP server into $AGY_MCP"
    else
      mkdir -p "$(dirname "$AGY_MCP")"
      TMPDIR=/tmp "$PYTHON_BIN" - "$AGY_MCP" "$AMAIL_CMD" <<'PYEOF'
import json, os, sys
from pathlib import Path

mcp_path = Path(sys.argv[1])
amail_cmd = sys.argv[2]

data = {}
if mcp_path.exists():
    raw = mcp_path.read_text(encoding="utf-8").strip()
    if raw:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise SystemExit(f"Expected JSON object in {mcp_path}")

servers = data.setdefault("mcpServers", {})
servers["a-mail"] = {
    "command": amail_cmd,
    "args": ["mcp"],
    "env": {
        "AMAIL_AGENT": "antigravity",
    },
}

tmp = mcp_path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
os.replace(tmp, mcp_path)
PYEOF
      echo "  [configured] Antigravity MCP server in $AGY_MCP"
    fi
  fi

  if [[ "$ALL_HARNESSES" -eq 1 || -d "$HOME/.claude" ]]; then
    CLAUDE_JSON="$HOME/.claude.json"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] merge a-mail MCP server into $CLAUDE_JSON"
    else
      TMPDIR=/tmp "$PYTHON_BIN" - "$CLAUDE_JSON" "$AMAIL_CMD" <<'PYEOF'
import json, os, sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
amail_cmd = sys.argv[2]

data = {}
if cfg_path.exists():
    raw = cfg_path.read_text(encoding="utf-8").strip()
    if raw:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise SystemExit(f"Expected JSON object in {cfg_path}")

servers = data.setdefault("mcpServers", {})
servers["a-mail"] = {
    "type": "stdio",
    "command": amail_cmd,
    "args": ["mcp"],
    "env": {
        "AMAIL_AGENT": "claude",
    },
}

tmp = cfg_path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
os.replace(tmp, cfg_path)
PYEOF
      echo "  [configured] Claude Code MCP server in $CLAUDE_JSON"
    fi
  fi
fi

# 5. Install passive macOS LaunchAgent notifier
if [[ "$INSTALL_NOTIFIER" -eq 1 ]]; then
  if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "==> Skipping LaunchAgent (non-macOS platform detected)"
  else
    echo "==> Configuring macOS LaunchAgent ($PLIST_LABEL)"
    RESOLVED_MODE="$NOTIFIER_MODE"
    if [[ "$RESOLVED_MODE" == "auto" ]]; then
      if command -v fswatch >/dev/null 2>&1; then
        RESOLVED_MODE="fswatch"
      else
        RESOLVED_MODE="watchpaths"
      fi
    fi

    if [[ "$RESOLVED_MODE" == "fswatch" ]] && ! command -v fswatch >/dev/null 2>&1; then
      echo "  [error] --notifier-mode fswatch requested, but fswatch is not installed." >&2
      echo "          Install it with 'brew install fswatch' or use '--notifier-mode watchpaths'." >&2
      exit 1
    fi

    echo "  Notifier mode: $RESOLVED_MODE"
    run_cmd mkdir -p "$LAUNCH_AGENTS_DIR"

    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] render $REPO_DIR/templates/com.user.amail.notifier.plist.tmpl -> $PLIST_DEST"
      echo "  [dry-run] launchctl bootout gui/$(id -u) $PLIST_DEST || true"
      echo "  [dry-run] launchctl bootstrap gui/$(id -u) $PLIST_DEST"
    else
      TMPDIR=/tmp "$PYTHON_BIN" - "$REPO_DIR/templates/com.user.amail.notifier.plist.tmpl" "$PLIST_DEST" "$AMAIL_HOME" "$RESOLVED_MODE" <<'PYEOF'
import os
import sys
from pathlib import Path
from xml.sax.saxutils import escape

tmpl_path, dest_path, amail_home, mode = sys.argv[1:5]
amail_home_path = Path(amail_home).expanduser().resolve()
notify_script = str(amail_home_path / "bin" / "amail-notify.sh")

if mode == "fswatch":
    mode_arg = "--watch"
    trigger_block = """  <key>RunAtLoad</key>
  <true/>

  <key>KeepAlive</key>
  <true/>"""
else:
    mode_arg = "--scan"
    inbox_root = amail_home_path / "inbox"
    watch_dirs = sorted(
        str(p) for p in inbox_root.iterdir()
        if p.is_dir() and not p.name.startswith(".")
    )
    if not watch_dirs:
        watch_dirs = [str(inbox_root)]
    entries = "\n".join(f"    <string>{escape(d)}</string>" for d in watch_dirs)
    trigger_block = f"""  <key>WatchPaths</key>
  <array>
{entries}
  </array>

  <key>ThrottleInterval</key>
  <integer>2</integer>

  <key>RunAtLoad</key>
  <true/>"""

content = Path(tmpl_path).read_text(encoding="utf-8")
content = (
    content
    .replace("__NOTIFY_SCRIPT__", escape(notify_script))
    .replace("__NOTIFY_MODE_ARG__", escape(mode_arg))
    .replace("__AMAIL_HOME__", escape(str(amail_home_path)))
    .replace("__TRIGGER_BLOCK__", trigger_block)
)
Path(dest_path).write_text(content, encoding="utf-8")
PYEOF
      echo "  [wrote] $PLIST_DEST"

      if [[ "$LOAD_NOTIFIER" -eq 1 ]]; then
        UID_NUM="$(id -u)"
        launchctl bootout "gui/${UID_NUM}" "$PLIST_DEST" >/dev/null 2>&1 || true
        if launchctl bootstrap "gui/${UID_NUM}" "$PLIST_DEST"; then
          echo "  [loaded] LaunchAgent $PLIST_LABEL active"
        else
          echo "  [warn] launchctl bootstrap failed; load manually with:" >&2
          echo "         launchctl bootstrap gui/${UID_NUM} $PLIST_DEST" >&2
        fi
      else
        echo "  [skip] --no-load specified; plist written without launchctl bootstrap"
      fi
    fi
  fi
fi

echo ""
echo "==> Done! Quick check:"
echo "    $AMAIL_HOME/bin/amail agents"
echo "    $AMAIL_HOME/bin/amail list antigravity"
