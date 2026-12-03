#!/usr/bin/env bash
# Installer and uninstaller on Windows, under Git Bash, in an isolated HOME: the launchers, the skill (a link,
# or a copy where Windows refuses one), the Claude Code hook and MCP entry, and a clean uninstall.
# The Unix installer checks are in tests/test_notify.sh.
set -euo pipefail

case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) ;;
  *) echo "[skip] test_install_windows.sh runs on Windows (Git Bash) only"; exit 0 ;;
esac

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT
FAKE_HOME="$TMP_ROOT/home"
export AMAIL_HOME="$FAKE_HOME/.a-mail"
fail() { echo "FAIL: $*" >&2; exit 1; }
# A file's path as Windows reads it, by Git Bash's own pwd -W (a cygpath earlier on PATH may map /tmp elsewhere).
winpath() { printf '%s/%s\n' "$(cd "$(dirname "$1")" && pwd -W)" "$(basename "$1")"; }

mkdir -p "$FAKE_HOME/.claude"
printf '%s\n' '{"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo existing"}]}]}}' > "$FAKE_HOME/.claude/settings.json"
printf '%s\n' '{"mcpServers": {"other": {"type": "stdio", "command": "true"}}}' > "$FAKE_HOME/.claude.json"

echo "[1/5] install.sh finds Python without python3 and installs both launchers"
HOME="$FAKE_HOME" bash "$REPO_ROOT/install.sh" --no-notifier >/dev/null
[[ -f "$AMAIL_HOME/bin/amail" && -f "$AMAIL_HOME/bin/amail.cmd" ]] || fail "expected amail and amail.cmd in $AMAIL_HOME/bin"
"$AMAIL_HOME/bin/amail" count >/dev/null || fail "the sh launcher did not run under Git Bash"
cmd //c "$(winpath "$AMAIL_HOME/bin/amail.cmd")" count >/dev/null || fail "amail.cmd did not run under cmd.exe"

echo "[2/5] the skill is in place, as a link or as a current copy"
SKILL="$FAKE_HOME/.claude/skills/a-mail/SKILL.md"
[[ -L "$SKILL" ]] || cmp -s "$REPO_ROOT/SKILL.md" "$SKILL" || fail "expected $SKILL to be a link to, or a copy of, SKILL.md"

echo "[3/5] the hook and the MCP entry name what Windows can run"
CLAUDE_JSON="$(winpath "$FAKE_HOME/.claude.json")"
SETTINGS="$(winpath "$FAKE_HOME/.claude/settings.json")"
read -r MCP_CMD MCP_SCRIPT HOOK_CMD < <(python - "$CLAUDE_JSON" "$SETTINGS" <<'PYEOF'
import json, sys
servers = json.load(open(sys.argv[1], encoding="utf-8"))["mcpServers"]
assert "other" in servers, "existing MCP server clobbered"
entry = servers["a-mail"]
assert entry["args"][-1] == "mcp" and len(entry["args"]) == 2, entry
hooks = [h["command"] for e in json.load(open(sys.argv[2], encoding="utf-8"))["hooks"]["SessionStart"] for h in e["hooks"]]
assert "echo existing" in hooks, "existing hook clobbered"
mine = [h for h in hooks if "amail hook-check claude" in h]
assert len(mine) == 1, hooks
print(entry["command"], entry["args"][0], mine[0].split(" hook-check")[0])
PYEOF
)
HOOK_CMD="${HOOK_CMD%$'\r'}"  # Python on Windows ends its line with CRLF
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"t","version":"0"}}}' \
  | "$MCP_CMD" "$MCP_SCRIPT" mcp | grep -q '"serverInfo"' || fail "the MCP entry did not start a server"
"$HOOK_CMD" hook-check claude --format claude >/dev/null || fail "the hook command did not run under Git Bash"

echo "[4/5] a second install changes nothing"
cp "$FAKE_HOME/.claude.json" "$TMP_ROOT/before.json"
HOME="$FAKE_HOME" bash "$REPO_ROOT/install.sh" --no-notifier >/dev/null
cmp -s "$FAKE_HOME/.claude.json" "$TMP_ROOT/before.json" || fail "a second install rewrote ~/.claude.json"
ls "$FAKE_HOME/.claude/skills/a-mail" | grep -q '\.bak\.' && fail "a second install backed up the skill"

echo "[5/5] uninstall.sh removes the skill, the hook and the MCP entry, and keeps the rest"
HOME="$FAKE_HOME" bash "$REPO_ROOT/uninstall.sh" >/dev/null
[[ ! -e "$SKILL" ]] || fail "uninstall left $SKILL"
python - "$CLAUDE_JSON" "$SETTINGS" <<'PYEOF'
import json, sys
servers = json.load(open(sys.argv[1], encoding="utf-8"))["mcpServers"]
assert "a-mail" not in servers and "other" in servers, servers
hooks = [h["command"] for e in json.load(open(sys.argv[2], encoding="utf-8"))["hooks"]["SessionStart"] for h in e["hooks"]]
assert hooks == ["echo existing"], hooks
PYEOF

echo "ALL WINDOWS INSTALL TESTS PASSED"
