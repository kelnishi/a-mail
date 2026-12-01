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
  if [[ -L "$skill_link" ]]; then
    rm -f "$skill_link"
    rmdir "$(dirname "$skill_link")" 2>/dev/null || true
    echo "[removed] $skill_link"
  fi
done

if [[ -f "$JSON_CFG_HELPER" ]]; then
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-agy-hook "$HOME/.gemini/config/hooks.json" || true
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-claude-hook "$HOME/.claude/settings.json" || true
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-mcp "$HOME/.gemini/config/mcp_config.json" || true
  TMPDIR=/tmp "$PYTHON_BIN" "$JSON_CFG_HELPER" unset-mcp "$HOME/.claude.json" || true
fi

if [[ "$PURGE" -eq 1 ]]; then
  rm -rf "$AMAIL_HOME"
  echo "[purged] $AMAIL_HOME"
else
  echo "[preserved] Mail history kept at $AMAIL_HOME (pass --purge to remove)"
fi
