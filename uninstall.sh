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

if [[ -f "$HOME/.gemini/config/hooks.json" ]]; then
  TMPDIR=/tmp python3 - "$HOME/.gemini/config/hooks.json" <<'PYEOF'
import json, os, sys
from pathlib import Path
p = Path(sys.argv[1])
try:
    data = json.loads(p.read_text(encoding="utf-8"))
except Exception:
    sys.exit(0)
if isinstance(data, dict) and "a-mail-inbox" in data:
    del data["a-mail-inbox"]
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    print(f"[removed] a-mail-inbox hook from {p}")
PYEOF
fi

if [[ -f "$HOME/.claude/settings.json" ]]; then
  TMPDIR=/tmp python3 - "$HOME/.claude/settings.json" <<'PYEOF'
import json, os, sys
from pathlib import Path
p = Path(sys.argv[1])
try:
    data = json.loads(p.read_text(encoding="utf-8"))
except Exception:
    sys.exit(0)
hooks = data.get("hooks") if isinstance(data, dict) else None
if isinstance(hooks, dict) and isinstance(hooks.get("SessionStart"), list):
    new_list = []
    removed = False
    for entry in hooks["SessionStart"]:
        sub = [h for h in entry.get("hooks", []) if "amail hook-check claude" not in str(h.get("command", ""))]
        if len(sub) != len(entry.get("hooks", [])):
            removed = True
        if sub:
            entry["hooks"] = sub
            new_list.append(entry)
    if removed:
        if new_list:
            hooks["SessionStart"] = new_list
        else:
            del hooks["SessionStart"]
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, p)
        print(f"[removed] a-mail SessionStart hook from {p}")
PYEOF
fi

for mcp_cfg in "$HOME/.gemini/config/mcp_config.json" "$HOME/.claude.json"; do
  if [[ -f "$mcp_cfg" ]]; then
    TMPDIR=/tmp python3 - "$mcp_cfg" <<'PYEOF'
import json, os, sys
from pathlib import Path
p = Path(sys.argv[1])
try:
    data = json.loads(p.read_text(encoding="utf-8"))
except Exception:
    sys.exit(0)
servers = data.get("mcpServers") if isinstance(data, dict) else None
if isinstance(servers, dict) and "a-mail" in servers:
    del servers["a-mail"]
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    print(f"[removed] a-mail MCP server from {p}")
PYEOF
  fi
done

if [[ "$PURGE" -eq 1 ]]; then
  rm -rf "$AMAIL_HOME"
  echo "[purged] $AMAIL_HOME"
else
  echo "[preserved] Mail history kept at $AMAIL_HOME (pass --purge to remove)"
fi
