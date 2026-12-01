#!/usr/bin/env bash
# uninstall.sh — Cleanly uninstalls a-mail LaunchAgent and symlinks.
# Preserves ~/.a-mail/ messages unless --purge is passed.

set -euo pipefail

AMAIL_HOME="${AMAIL_HOME:-$HOME/.a-mail}"
PLIST_LABEL="com.user.amail.notifier"
PLIST_DEST="$HOME/Library/LaunchAgents/${PLIST_LABEL}.plist"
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

if [[ "$(uname -s)" == "Darwin" && -f "$PLIST_DEST" ]]; then
  UID_NUM="$(id -u)"
  launchctl bootout "gui/${UID_NUM}" "$PLIST_DEST" >/dev/null 2>&1 || true
  rm -f "$PLIST_DEST"
  echo "[removed] LaunchAgent $PLIST_DEST"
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

if [[ "$PURGE" -eq 1 ]]; then
  rm -rf "$AMAIL_HOME"
  echo "[purged] $AMAIL_HOME"
else
  echo "[preserved] Mail history kept at $AMAIL_HOME (pass --purge to remove)"
fi
