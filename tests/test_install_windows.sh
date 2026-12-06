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
# Include a space in HOME so quoting of launchers, hooks, and MCP paths is exercised end-to-end.
FAKE_HOME="$TMP_ROOT/my home"
export AMAIL_HOME="$FAKE_HOME/.a-mail"
fail() { echo "FAIL: $*" >&2; exit 1; }
# A file's path as Windows reads it, by Git Bash's own pwd -W (a cygpath earlier on PATH may map /tmp elsewhere).
winpath() { printf '%s/%s\n' "$(cd "$(dirname "$1")" && pwd -W)" "$(basename "$1")"; }

resolve_python_bin() {
  local launcher
  for launcher in "python3" "py -3" "python"; do
    # shellcheck disable=SC2086
    if command -v ${launcher%% *} >/dev/null 2>&1 && $launcher -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
      # shellcheck disable=SC2086
      $launcher -c 'import sys; print(sys.executable)' | tr -d '\r'
      return 0
    fi
  done
  return 1
}

PYTHON_BIN="$(resolve_python_bin)" || fail "Python 3.9+ not found (tried python3, py -3, python)"

mkdir -p "$FAKE_HOME/.claude"
printf '%s\n' '{"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo existing"}]}]}}' > "$FAKE_HOME/.claude/settings.json"
printf '%s\n' '{"mcpServers": {"other": {"type": "stdio", "command": "true"}}}' > "$FAKE_HOME/.claude.json"

echo "[1/6] install.sh finds Python without python3 and installs both launchers"
HOME="$FAKE_HOME" bash "$REPO_ROOT/install.sh" --no-notifier >/dev/null
[[ -f "$AMAIL_HOME/bin/amail" && -f "$AMAIL_HOME/bin/amail.cmd" ]] || fail "expected amail and amail.cmd in $AMAIL_HOME/bin"
"$AMAIL_HOME/bin/amail" count >/dev/null || fail "the sh launcher did not run under Git Bash"
cmd //c "$(winpath "$AMAIL_HOME/bin/amail.cmd")" count >/dev/null || fail "amail.cmd did not run under cmd.exe"

echo "[2/6] the skill is in place, as a link or as a current copy"
SKILL="$FAKE_HOME/.claude/skills/a-mail/SKILL.md"
[[ -L "$SKILL" ]] || cmp -s "$REPO_ROOT/skills/a-mail/SKILL.md" "$SKILL" || fail "expected $SKILL to be a link to, or a copy of, SKILL.md"

echo "[3/6] the hook and the MCP entry name what Windows can run"
CLAUDE_JSON="$(winpath "$FAKE_HOME/.claude.json")"
SETTINGS="$(winpath "$FAKE_HOME/.claude/settings.json")"
INSPECT_FILE="$TMP_ROOT/inspect.txt"
"$PYTHON_BIN" - "$CLAUDE_JSON" "$SETTINGS" > "$INSPECT_FILE" <<'PYEOF'
import json, re, sys
servers = json.load(open(sys.argv[1], encoding="utf-8"))["mcpServers"]
assert "other" in servers, "existing MCP server clobbered"
entry = servers["a-mail"]
assert entry["args"][-1] == "mcp" and len(entry["args"]) == 2, entry
hooks = [h["command"] for e in json.load(open(sys.argv[2], encoding="utf-8"))["hooks"]["SessionStart"] for h in e["hooks"]]
assert "echo existing" in hooks, "existing hook clobbered"
mine = [h for h in hooks if re.search(r'amail(?:\.cmd)?["\x27]?\s+hook-check\s+claude\b', h)]
assert len(mine) == 1, hooks
print(entry["command"])
print(entry["args"][0])
print(mine[0])
PYEOF
{
  IFS= read -r MCP_CMD
  IFS= read -r MCP_SCRIPT
  IFS= read -r HOOK_FULL
} < "$INSPECT_FILE"
MCP_CMD="${MCP_CMD%$'\r'}"
MCP_SCRIPT="${MCP_SCRIPT%$'\r'}"
HOOK_FULL="${HOOK_FULL%$'\r'}"
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"t","version":"0"}}}' \
  | "$MCP_CMD" "$MCP_SCRIPT" mcp | grep -q '"serverInfo"' || fail "the MCP entry did not start a server"
bash -c "$HOOK_FULL" >/dev/null || fail "the hook command did not run under Git Bash"
"$PYTHON_BIN" -c 'import subprocess, sys; subprocess.run(sys.argv[1], shell=True, check=True)' "$HOOK_FULL" >/dev/null \
  || fail "the hook command did not run under cmd.exe"

echo "[4/6] a second install changes nothing"
cp "$FAKE_HOME/.claude.json" "$TMP_ROOT/before.json"
HOME="$FAKE_HOME" bash "$REPO_ROOT/install.sh" --no-notifier >/dev/null
cmp -s "$FAKE_HOME/.claude.json" "$TMP_ROOT/before.json" || fail "a second install rewrote ~/.claude.json"
ls "$FAKE_HOME/.claude/skills/a-mail" | grep -q '\.bak\.' && fail "a second install backed up the skill"

echo "[5/6] updating a managed skill copy refreshes in place without .bak clutter"
if [[ ! -L "$SKILL" ]]; then
  printf '%s\n' '---' 'name: a-mail' '---' 'old version' > "$SKILL"
  HOME="$FAKE_HOME" bash "$REPO_ROOT/install.sh" --no-notifier >/dev/null
  cmp -s "$REPO_ROOT/skills/a-mail/SKILL.md" "$SKILL" || fail "managed skill copy was not refreshed"
  ls "$FAKE_HOME/.claude/skills/a-mail" | grep -q '\.bak\.' && fail "refreshing a managed copy left a .bak file"
  # Also verify uninstall removes a stale managed copy (e.g. after git pull).
  printf '%s\n' '---' 'name: a-mail' '---' 'stale after pull' > "$SKILL"
fi

echo "[6/6] uninstall.sh removes the skill, the hook and the MCP entry, and keeps the rest"
HOME="$FAKE_HOME" bash "$REPO_ROOT/uninstall.sh" >/dev/null
[[ ! -e "$SKILL" ]] || fail "uninstall left $SKILL"
[[ ! -d "$FAKE_HOME/.claude/skills/a-mail" ]] || fail "uninstall left empty or cluttered skill directory"
"$PYTHON_BIN" - "$CLAUDE_JSON" "$SETTINGS" <<'PYEOF'
import json, sys
servers = json.load(open(sys.argv[1], encoding="utf-8"))["mcpServers"]
assert "a-mail" not in servers and "other" in servers, servers
hooks = [h["command"] for e in json.load(open(sys.argv[2], encoding="utf-8"))["hooks"]["SessionStart"] for h in e["hooks"]]
assert hooks == ["echo existing"], hooks
PYEOF

echo "ALL WINDOWS INSTALL TESTS PASSED"
