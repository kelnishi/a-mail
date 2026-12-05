#!/usr/bin/env bash
# install.sh — Idempotent installer for the a-mail multi-agent messaging system.
#
# Creates ~/.a-mail/ layout, installs a fast direct-Python amail launcher,
# symlinks SKILL.md into installed AI harness skill directories, merges Tier 2
# SessionStart hooks and stdio MCP configs while preserving file permissions,
# and installs the passive macOS LaunchAgent notifier.

set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AMAIL_HOME="${AMAIL_HOME:-$HOME/.a-mail}"
NOTIFIER_MODE="auto"    # auto | watchpaths | fswatch
INSTALL_NOTIFIER=1
LOAD_NOTIFIER=1
INSTALL_HOOKS=1
INSTALL_MCP=1
SANDBOX_WRITE=0        # let Claude Code's sandbox write to the bus (--sandbox-write)
ALL_HARNESSES=0
DRY_RUN=0
ENABLE_RELAYS=()       # relays turned on without asking (--enable-relay)
DISABLE_RELAYS=()      # relays turned off without asking (--disable-relay)
EXTRA_HARNESS_DIRS=()

PLIST_LABEL="io.github.kelnishi.amail.notifier"
LEGACY_PLIST_LABEL="com.user.amail.notifier"
LAUNCH_AGENTS_DIR="$HOME/Library/LaunchAgents"
PLIST_DEST="$LAUNCH_AGENTS_DIR/${PLIST_LABEL}.plist"
LEGACY_PLIST_DEST="$LAUNCH_AGENTS_DIR/${LEGACY_PLIST_LABEL}.plist"
JSON_CFG_HELPER="$REPO_DIR/bin/amail_json_cfg.py"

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
  --sandbox-write             Let Claude Code's and Codex's sandboxes write to the a-mail home, so
                              sandboxed CLI calls (check, claim, send, a background wait) work. Any
                              sandboxed command can then write mail on the bus.
  --enable-relay <name>       Turn a relay on without asking (repeatable; e.g. gmail)
  --disable-relay <name>      Turn a relay off without asking (repeatable)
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
    --sandbox-write)
      SANDBOX_WRITE=1
      shift
      ;;
    --enable-relay|--disable-relay)
      if [[ $# -lt 2 || -z "$2" || "$2" == -* ]]; then
        echo "Error: $1 needs a relay name (e.g. $1 gmail)." >&2
        exit 2
      fi
      if [[ "$1" == "--enable-relay" ]]; then
        ENABLE_RELAYS+=("$2")
      else
        DISABLE_RELAYS+=("$2")
      fi
      shift 2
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

# Windows under Git Bash (or MSYS2/Cygwin): native programs, and the configs they read, need Windows paths.
IS_WINDOWS=0
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) IS_WINDOWS=1 ;;
esac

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
  # Any python3 on PATH, if it is 3.9 or newer.
  if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    if [[ "$IS_WINDOWS" -eq 1 ]]; then
      python3 -c 'import sys; print(sys.executable)' | tr -d '\r'
    else
      command -v python3
    fi
    return 0
  fi
  # Windows (Git Bash) has no python3: the py launcher, then python, each resolved to the interpreter itself.
  # (A fresh Windows has a python3 that only opens the Store; the version check above passes over it.)
  local launcher
  for launcher in "py -3" "python"; do
    # shellcheck disable=SC2086
    if command -v ${launcher%% *} >/dev/null 2>&1 && $launcher -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
      # shellcheck disable=SC2086
      $launcher -c 'import sys; print(sys.executable)' | tr -d '\r'
      return 0
    fi
  done
  return 1
}

if ! PYTHON_BIN="$(resolve_python_bin)" || [[ -z "$PYTHON_BIN" ]]; then
  echo "install.sh: Python 3.9 or newer was not found (tried python3, py -3 and python)." >&2
  exit 1
fi

# A path as a native program reads it: C:/Users/... on Windows, unchanged elsewhere. Git Bash's own `pwd -W`
# first: a cygpath that comes earlier on PATH (Anaconda ships one) can map /tmp and /usr somewhere else.
native_path() {
  if [[ "$IS_WINDOWS" -ne 1 ]]; then
    printf '%s\n' "$1"
    return 0
  fi
  local dir
  if dir="$(cd "$(dirname "$1")" 2>/dev/null && pwd -W 2>/dev/null)"; then
    printf '%s/%s\n' "${dir%/}" "$(basename "$1")"
  else
    cygpath -m "$1"
  fi
}

write_amail_launcher() {
  local dst="$1"
  local py_bin="$2"
  local script_src="$3"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "  [dry-run] write direct-Python launcher $dst -> $py_bin $script_src"
    return 0
  fi
  mkdir -p "$(dirname "$dst")"
  TMPDIR=/tmp "$PYTHON_BIN" - "$dst" "$py_bin" "$script_src" <<'PYEOF'
import os, shlex, sys, tempfile
from pathlib import Path

dst = Path(sys.argv[1])
py_bin = sys.argv[2]
script_src = sys.argv[3]

def write(path, body, newline):
    fd, tmp_name = tempfile.mkstemp(prefix=".amail-launcher-", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        # os.fchmod is not on Windows before Python 3.13, where the mode means nothing anyway.
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o755)
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        # Atomic rename replaces any previous symlink without dereferencing it.
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

write(dst, f"#!/bin/sh\nexec {shlex.quote(py_bin)} {shlex.quote(script_src)} \"$@\"\n", "\n")
if os.name == "nt":
    # cmd.exe and PowerShell run amail.cmd; a command naming the launcher without an extension finds it too.
    write(dst.with_name(dst.name + ".cmd"), f'@"{Path(py_bin)}" "{Path(script_src)}" %*\r\n', "")
PYEOF
  echo "  [launcher] $dst -> $py_bin $script_src"
  if [[ "$IS_WINDOWS" -eq 1 ]]; then
    echo "  [launcher] $dst.cmd -> $py_bin $script_src"
  fi
}

link_file() {
  local src="$1"
  local dst="$2"
  local dst_dir dst_base copy_marker
  dst_dir="$(dirname "$dst")"
  dst_base="$(basename "$dst")"
  copy_marker="$dst_dir/.${dst_base}.a-mail-copy"
  run_cmd mkdir -p "$dst_dir"
  if [[ -L "$dst" ]]; then
    local current_target
    current_target="$(readlink "$dst")"
    if [[ "$current_target" == "$src" ]]; then
      echo "  [ok] symlink already points to $src -> $dst"
      return 0
    fi
  elif [[ -e "$dst" ]]; then
    # On Windows a copy may stand where a link could not be made; one that matches is current,
    # and a previous a-mail-managed copy is refreshed in place rather than accumulating .bak files.
    if [[ "$IS_WINDOWS" -eq 1 ]]; then
      if cmp -s "$src" "$dst"; then
        if [[ "$DRY_RUN" -eq 0 && ! -f "$copy_marker" ]]; then
          printf '%s\n' "$src" > "$copy_marker"
        fi
        echo "  [ok] copy is current: $dst"
        return 0
      fi
      if [[ -f "$copy_marker" ]] || { [[ "$dst_base" == "SKILL.md" ]] && awk 'NR<=5 { sub(/\r$/, ""); if ($0 == "name: a-mail") found=1 } END { exit(found ? 0 : 1) }' "$dst"; }; then
        echo "  [refresh] updating managed copy: $dst"
      else
        local backup="${dst}.bak.$(date +%Y%m%d%H%M%S)"
        echo "  [backup] existing file moved to $backup"
        run_cmd mv "$dst" "$backup"
      fi
    else
      local backup="${dst}.bak.$(date +%Y%m%d%H%M%S)"
      echo "  [backup] existing file moved to $backup"
      run_cmd mv "$dst" "$backup"
    fi
  fi
  if [[ "$IS_WINDOWS" -eq 1 ]]; then
    # Git Bash's ln -s copies unless asked for a native link, and Windows makes one only with Developer Mode
    # on or as an administrator. Without either, a copy is installed, and is brought up to date by re-running.
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "[dry-run] ln -sfn $src $dst (or a copy, if Windows refuses the link)"
    elif MSYS=winsymlinks:nativestrict CYGWIN=winsymlinks:nativestrict ln -sfn "$src" "$dst" 2>/dev/null; then
      rm -f "$copy_marker"
      echo "  [linked] $dst -> $src"
    else
      cp -f "$src" "$dst"
      printf '%s\n' "$src" > "$copy_marker"
      echo "  [copied] $dst <- $src (Windows refused a symbolic link: turn on Developer Mode for a link, or re-run install.sh after updating a-mail)"
    fi
    return 0
  fi
  run_cmd ln -sfn "$src" "$dst"
  echo "  [linked] $dst -> $src"
}

echo "==> Installing a-mail from $REPO_DIR"
echo "    AMAIL_HOME: $AMAIL_HOME"

# 1. Ensure scripts are executable
run_cmd chmod +x "$REPO_DIR/bin/amail" "$REPO_DIR/bin/amail-notify.sh" "$JSON_CFG_HELPER"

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
run_cmd chmod 700 "$AMAIL_HOME"

if [[ ! -f "$AMAIL_HOME/config.json" ]]; then
  run_cmd cp "$REPO_DIR/templates/config.default.json" "$AMAIL_HOME/config.json"
  run_cmd chmod 600 "$AMAIL_HOME/config.json"
  echo "  [created] $AMAIL_HOME/config.json"
else
  echo "  [ok] preserving existing $AMAIL_HOME/config.json"
fi

# 2b. Relays (relays/<name>/relay.json): ask about each built-in relay once, unless a flag decides
# or config.json already holds the user's choice. A relay nobody asked about keeps its manifest default.
relay_in() {
  local needle="$1"
  shift
  local item
  for item in "$@"; do
    [[ "$item" == "$needle" ]] && return 0
  done
  return 1
}
RELAY_LIST="$("$PYTHON_BIN" - "$(native_path "$REPO_DIR/relays")" "$(native_path "$AMAIL_HOME/config.json")" <<'PY'
import json, os, sys
relays_dir, config_path = sys.argv[1], sys.argv[2]
try:
    cfg = json.load(open(config_path, encoding="utf-8-sig"))
except (OSError, ValueError):
    cfg = {}
chosen = cfg.get("relays") if isinstance(cfg.get("relays"), dict) else {}
for name in sorted(os.listdir(relays_dir)) if os.path.isdir(relays_dir) else []:
    try:
        manifest = json.load(open(os.path.join(relays_dir, name, "relay.json"), encoding="utf-8-sig"))
    except (OSError, ValueError):
        continue
    entry = chosen.get(name)
    has_choice = isinstance(entry, dict) and isinstance(entry.get("enabled"), bool)
    default = "true" if manifest.get("default_enabled") else "false"
    print("\t".join([name, "1" if has_choice else "0", default, manifest.get("display_name") or name]))
PY
)"
for relay_flag_name in ${ENABLE_RELAYS[@]+"${ENABLE_RELAYS[@]}"} ${DISABLE_RELAYS[@]+"${DISABLE_RELAYS[@]}"}; do
  if ! printf '%s\n' "$RELAY_LIST" | cut -f1 | grep -Fxq -- "$relay_flag_name"; then
    echo "  [warn] no built-in relay is named '$relay_flag_name'; a user relay is turned on with 'amail config set relays.<name>.enabled true'" >&2
  fi
done
RELAY_INTERACTIVE=0
if [[ "$DRY_RUN" -eq 0 && -t 0 ]]; then
  RELAY_INTERACTIVE=1
fi
while IFS=$'\t' read -r relay_name relay_has_choice relay_default relay_display; do
  [[ -n "$relay_name" ]] || continue
  relay_value=""
  if relay_in "$relay_name" ${ENABLE_RELAYS[@]+"${ENABLE_RELAYS[@]}"}; then
    relay_value="true"
  elif relay_in "$relay_name" ${DISABLE_RELAYS[@]+"${DISABLE_RELAYS[@]}"}; then
    relay_value="false"
  elif [[ "$relay_has_choice" -eq 1 ]]; then
    echo "  [ok] preserving the $relay_display setting in $AMAIL_HOME/config.json"
    continue
  elif [[ "$RELAY_INTERACTIVE" -eq 1 ]]; then
    echo "==> $relay_display"
    "$PYTHON_BIN" -c 'import json, sys; m = json.load(open(sys.argv[1], encoding="utf-8-sig")); p = m.get("install_prompt") or []; print("\n".join("  " + line for line in ([p] if isinstance(p, str) else p)))' \
      "$(native_path "$REPO_DIR/relays/$relay_name/relay.json")"
    if [[ "$relay_default" == "true" ]]; then
      read -r -p "Keep the $relay_display on? [Y/n] " relay_answer </dev/tty || relay_answer=""
      case "$relay_answer" in
        [nN]|[nN][oO]) relay_value="false" ;;
        *) relay_value="true" ;;
      esac
    else
      read -r -p "Turn the $relay_display on? [y/N] " relay_answer </dev/tty || relay_answer=""
      case "$relay_answer" in
        [yY]|[yY][eE][sS]) relay_value="true" ;;
        *) relay_value="false" ;;
      esac
    fi
  else
    relay_state="off"
    [[ "$relay_default" == "true" ]] && relay_state="on"
    echo "  [ok] $relay_display $relay_state (the default; change it with 'amail config set relays.$relay_name.enabled')"
    continue
  fi
  run_cmd "$PYTHON_BIN" "$(native_path "$REPO_DIR/bin/amail")" --home "$(native_path "$AMAIL_HOME")" \
    config set "relays.$relay_name.enabled" "$relay_value" >/dev/null
  relay_state="off"
  [[ "$relay_value" == "true" ]] && relay_state="on"
  echo "  [configured] $relay_display $relay_state"
done <<< "$RELAY_LIST"

# 3. Install fast direct-Python CLI launcher and link notifier into ~/.a-mail/bin/
echo "==> Installing helper scripts into $AMAIL_HOME/bin/"
write_amail_launcher "$AMAIL_HOME/bin/amail" "$(native_path "$PYTHON_BIN")" "$(native_path "$REPO_DIR/bin/amail")"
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
  # On Windows, C:/... runs under Git Bash (the sh launcher) and under cmd.exe (amail.cmd, found by PATHEXT).
  AMAIL_CMD="$(native_path "$AMAIL_HOME/bin/amail")"

  if [[ "$ALL_HARNESSES" -eq 1 || -d "$HOME/.gemini/config" ]]; then
    AGY_HOOKS="$HOME/.gemini/config/hooks.json"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] merge a-mail-inbox SessionStart hook into $AGY_HOOKS"
    else
      TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" set-agy-hook "$AGY_HOOKS" "$AMAIL_CMD"
      echo "  [configured] Antigravity SessionStart hook in $AGY_HOOKS"
    fi
  fi

  if [[ "$ALL_HARNESSES" -eq 1 || -d "$HOME/.claude" ]]; then
    CLAUDE_SETTINGS="$HOME/.claude/settings.json"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] merge SessionStart hook into $CLAUDE_SETTINGS"
    else
      TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" set-claude-hook "$CLAUDE_SETTINGS" "$AMAIL_CMD"
      echo "  [configured] Claude Code SessionStart hook in $CLAUDE_SETTINGS"
    fi
  fi
fi

# 4b2. Claude Code's Bash sandbox refuses writes outside the project, so a sandboxed CLI call
# cannot write to the bus. Allowing it is the user's choice: any sandboxed command could then
# write mail, which the sandbox otherwise prevents.
if [[ "$ALL_HARNESSES" -eq 1 || -d "$HOME/.claude" ]]; then
  CLAUDE_SETTINGS="$HOME/.claude/settings.json"
  if [[ "$AMAIL_HOME" == "$HOME/.a-mail" ]]; then
    SANDBOX_DIR="~/.a-mail"
  else
    SANDBOX_DIR="$AMAIL_HOME"
  fi
  if [[ "$SANDBOX_WRITE" -eq 1 ]]; then
    echo "==> Letting Claude Code's sandbox write to $SANDBOX_DIR"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] add $SANDBOX_DIR to sandbox.filesystem.allowWrite in $CLAUDE_SETTINGS"
    else
      TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" set-claude-sandbox-write "$CLAUDE_SETTINGS" "$SANDBOX_DIR"
      echo "  [configured] sandbox.filesystem.allowWrite in $CLAUDE_SETTINGS"
    fi
  else
    echo "==> Claude Code's sandbox cannot write to $SANDBOX_DIR; sandboxed CLI calls that write to the bus"
    echo "    fail; the MCP tools are unaffected. Rerun with --sandbox-write to allow it."
  fi
fi

# 4c. Register zero-dependency a-mail MCP server (second substrate alongside CLI)
if [[ "$INSTALL_MCP" -eq 1 ]]; then
  echo "==> Configuring a-mail stdio MCP server"
  AMAIL_CMD="$AMAIL_HOME/bin/amail"
  MCP_SCRIPT_ARGS=()
  if [[ "$IS_WINDOWS" -eq 1 ]]; then
    # A Windows harness starts an MCP server as a program, which the sh launcher is not:
    # the server is Python itself, given the CLI script.
    AMAIL_CMD="$(native_path "$PYTHON_BIN")"
    MCP_SCRIPT_ARGS=(--script "$(native_path "$REPO_DIR/bin/amail")")
  fi

  if [[ "$ALL_HARNESSES" -eq 1 || -d "$HOME/.gemini/config" ]]; then
    AGY_MCP="$HOME/.gemini/config/mcp_config.json"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] merge a-mail MCP server into $AGY_MCP"
    else
      TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" set-mcp "$AGY_MCP" "$AMAIL_CMD" antigravity ${MCP_SCRIPT_ARGS[@]+"${MCP_SCRIPT_ARGS[@]}"}
      echo "  [configured] Antigravity MCP server in $AGY_MCP"
    fi
  fi

  if [[ "$ALL_HARNESSES" -eq 1 || -d "$HOME/.claude" ]]; then
    CLAUDE_JSON="$HOME/.claude.json"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] merge a-mail MCP server into $CLAUDE_JSON"
    else
      TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" set-mcp "$CLAUDE_JSON" "$AMAIL_CMD" claude --stdio-type ${MCP_SCRIPT_ARGS[@]+"${MCP_SCRIPT_ARGS[@]}"}
      echo "  [configured] Claude Code MCP server in $CLAUDE_JSON"
    fi
  fi

  # T3 Code reads MCP servers for its agent sessions from <t3-home>/userdata/settings.json.
  # It runs several harnesses, so pin the UI (AMAIL_UI=t3) and let a-mail detect the harness.
  T3_HOME_DIR="${T3CODE_HOME:-$HOME/.t3}"
  if [[ -d "$T3_HOME_DIR/userdata" ]]; then
    T3_SETTINGS="$T3_HOME_DIR/userdata/settings.json"
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "  [dry-run] merge a-mail MCP server into $T3_SETTINGS"
    else
      TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" set-mcp "$T3_SETTINGS" "$AMAIL_CMD" - --ui t3 ${MCP_SCRIPT_ARGS[@]+"${MCP_SCRIPT_ARGS[@]}"}
      echo "  [configured] T3 Code MCP server in $T3_SETTINGS (agent sessions pick it up when they next start)"
    fi
  fi
fi


# 4d. Codex: one a-mail block in config.toml holds its MCP server, its SessionStart hook and,
# with --sandbox-write, the a-mail home as a writable root. The block holds what this install
# asked for; uninstall.sh removes it.
CODEX_DIR="${CODEX_HOME:-$HOME/.codex}"
if [[ "$ALL_HARNESSES" -eq 1 || -d "$CODEX_DIR" ]]; then
  echo "==> Configuring Codex ($CODEX_DIR/config.toml)"
  CODEX_ARGS=()
  if [[ "$INSTALL_MCP" -eq 1 ]]; then
    if [[ "$IS_WINDOWS" -eq 1 ]]; then
      CODEX_ARGS+=(--mcp-cmd "$(native_path "$PYTHON_BIN")" --script "$(native_path "$REPO_DIR/bin/amail")")
    else
      CODEX_ARGS+=(--mcp-cmd "$AMAIL_HOME/bin/amail")
    fi
  fi
  if [[ "$INSTALL_HOOKS" -eq 1 ]]; then
    CODEX_ARGS+=(--hook-cmd "$(native_path "$AMAIL_HOME/bin/amail")")
  fi
  if [[ "$SANDBOX_WRITE" -eq 1 ]]; then
    CODEX_ARGS+=(--sandbox-write "$(native_path "$AMAIL_HOME")")
  fi
  if [[ "${#CODEX_ARGS[@]}" -eq 0 ]]; then
    echo "  [skip] Codex (--no-mcp and --no-hooks, without --sandbox-write)"
  elif [[ "$DRY_RUN" -eq 1 ]]; then
    echo "  [dry-run] write a-mail's block in $CODEX_DIR/config.toml: ${CODEX_ARGS[*]}"
  else
    TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" set-codex "$CODEX_DIR/config.toml" "${CODEX_ARGS[@]}"
    echo "  [configured] Codex a-mail block in $CODEX_DIR/config.toml (sessions pick it up when they next start)"
    if [[ "$INSTALL_HOOKS" -eq 1 ]]; then
      echo "    Codex runs a new hook only after you trust it: open /hooks in Codex and trust a-mail's SessionStart hook."
    fi
    if [[ "$SANDBOX_WRITE" -ne 1 ]]; then
      echo "    Codex's sandbox cannot write to the a-mail home; rerun with --sandbox-write to allow it."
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
      if [[ -f "$LEGACY_PLIST_DEST" ]]; then
        echo "  [dry-run] remove legacy LaunchAgent $LEGACY_PLIST_DEST"
      fi
      echo "  [dry-run] render $REPO_DIR/templates/${PLIST_LABEL}.plist.tmpl -> $PLIST_DEST"
      echo "  [dry-run] launchctl bootout gui/$(id -u) $PLIST_DEST || true"
      echo "  [dry-run] launchctl bootstrap gui/$(id -u) $PLIST_DEST"
    else
      UID_NUM="$(id -u)"
      # Clean up legacy com.user.amail.notifier LaunchAgent if present
      if [[ -f "$LEGACY_PLIST_DEST" ]]; then
        if [[ "$LOAD_NOTIFIER" -eq 1 ]]; then
          launchctl bootout "gui/${UID_NUM}" "$LEGACY_PLIST_DEST" >/dev/null 2>&1 || true
        fi
        rm -f "$LEGACY_PLIST_DEST"
        echo "  [migrated] removed legacy LaunchAgent $LEGACY_PLIST_DEST"
      fi

      TMPDIR=/tmp "$PYTHON_BIN" - "$REPO_DIR/templates/${PLIST_LABEL}.plist.tmpl" "$PLIST_DEST" "$AMAIL_HOME" "$RESOLVED_MODE" <<'PYEOF'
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

# 6. Chat skills: an enabled relay with a chat skill (relay.json "sender") needs it added to each of
# the user's chat apps once. A coding agent does that by following the relay's sender.setup
# instructions, which can track the apps' current menus; the installer builds the files and says so.
if [[ "$DRY_RUN" -eq 0 ]]; then
  CHAT_RELAYS="$("$PYTHON_BIN" "$(native_path "$REPO_DIR/bin/amail")" --home "$(native_path "$AMAIL_HOME")" relays --json 2>/dev/null \
    | "$PYTHON_BIN" -c 'import json, sys; print("\n".join(r["name"] + "\t" + r["display_name"] for r in json.load(sys.stdin)["relays"] if r["enabled"] and r.get("sender_setup")))' 2>/dev/null || true)"
  while IFS=$'\t' read -r chat_relay chat_display; do
    [[ -n "$chat_relay" ]] || continue
    echo "==> $chat_display: chat skill"
    if "$PYTHON_BIN" "$(native_path "$REPO_DIR/bin/amail")" --home "$(native_path "$AMAIL_HOME")" relays package "$chat_relay" >/dev/null; then
      echo "  [built] $AMAIL_HOME/chat-skills/"
      echo "  Next: run /a-mail setup $chat_relay in your coding agent (Claude Code, Codex, Antigravity) to add it to your chat apps."
    else
      echo "  [warn] could not build the chat skill; run '$AMAIL_HOME/bin/amail relays package $chat_relay'" >&2
    fi
  done <<< "$CHAT_RELAYS"
fi

echo ""
echo "==> Done! Quick check:"
echo "    $AMAIL_HOME/bin/amail agents"
echo "    $AMAIL_HOME/bin/amail check antigravity"
