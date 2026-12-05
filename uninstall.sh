#!/usr/bin/env bash
# uninstall.sh — Cleanly uninstalls a-mail LaunchAgent, hooks, MCP entries, and symlinks.
# Preserves ~/.a-mail/ messages unless --purge is passed.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AMAIL_HOME="${AMAIL_HOME:-$HOME/.a-mail}"
JSON_CFG_HELPER="$REPO_DIR/bin/amail_json_cfg.py"
PURGE=0

for arg in "$@"; do
  case "$arg" in
    --purge) PURGE=1 ;;
    -h|--help)
      echo "Usage: ./uninstall.sh [--purge]"
      echo "  --purge   Also delete $AMAIL_HOME (including archived mail)"
      exit 0
      ;;
    *)
      echo "uninstall.sh: unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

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
  if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    if [[ "$IS_WINDOWS" -eq 1 ]]; then
      python3 -c 'import sys; print(sys.executable)' | tr -d '\r'
    else
      command -v python3
    fi
    return 0
  fi
  # Windows (Git Bash): the py launcher, then python, as install.sh finds them.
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

PYTHON_BIN="$(resolve_python_bin)" || PYTHON_BIN=""

if [[ "$(uname -s)" == "Darwin" ]]; then
  UID_NUM="$(id -u)"
  for plist_label in io.github.kelnishi.amail.notifier com.user.amail.notifier; do
    plist_dest="$HOME/Library/LaunchAgents/${plist_label}.plist"
    if [[ -f "$plist_dest" ]]; then
      launchctl bootout "gui/${UID_NUM}" "$plist_dest" >/dev/null 2>&1 || true
      rm -f "$plist_dest"
      echo "[removed] LaunchAgent $plist_dest"
    fi
  done
fi

for skill_link in \
  "$HOME/.gemini/config/skills/a-mail/SKILL.md" \
  "$HOME/.claude/skills/a-mail/SKILL.md" \
  "$HOME/.codex/skills/a-mail/SKILL.md"
do
  skill_dir="$(dirname "$skill_link")"
  copy_marker="$skill_dir/.SKILL.md.a-mail-copy"
  # On Windows install.sh may have placed a copy where it could not make a link; remove both current and stale managed copies.
  if [[ -L "$skill_link" ]] || {
    [[ -f "$skill_link" ]] && {
      [[ -f "$copy_marker" ]] \
        || cmp -s "$REPO_DIR/SKILL.md" "$skill_link" \
        || awk 'NR<=5 { sub(/\r$/, ""); if ($0 == "name: a-mail") found=1 } END { exit(found ? 0 : 1) }' "$skill_link"
    }
  }; then
    rm -f "$skill_link" "$copy_marker"
    rmdir "$skill_dir" 2>/dev/null || true
    echo "[removed] $skill_link"
  fi
done

if [[ -f "$JSON_CFG_HELPER" && -n "$PYTHON_BIN" ]]; then
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-agy-hook "$HOME/.gemini/config/hooks.json" || true
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-claude-hook "$HOME/.claude/settings.json" || true
  if [[ "$AMAIL_HOME" == "$HOME/.a-mail" ]]; then SANDBOX_DIR="~/.a-mail"; else SANDBOX_DIR="$AMAIL_HOME"; fi
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-claude-sandbox-write "$HOME/.claude/settings.json" "$SANDBOX_DIR" || true
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-mcp "$HOME/.gemini/config/mcp_config.json" || true
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-mcp "$HOME/.claude.json" || true
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-codex "${CODEX_HOME:-$HOME/.codex}/config.toml" || true
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-mcp "${T3CODE_HOME:-$HOME/.t3}/userdata/settings.json" || true
fi

if [[ "$PURGE" -eq 1 ]]; then
  rm -rf "$AMAIL_HOME"
  echo "[purged] $AMAIL_HOME"
else
  echo "[preserved] Mail history kept at $AMAIL_HOME (pass --purge to remove)"
fi
