#!/usr/bin/env bash
# Integration tests for bin/amail-notify.sh and install.sh (in an isolated temp dir).

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AMAIL_BIN="$REPO_ROOT/bin/amail"
NOTIFY_BIN="$REPO_ROOT/bin/amail-notify.sh"
INSTALL_BIN="$REPO_ROOT/install.sh"

TMP_ROOT="$(mktemp -d /tmp/amail-test.XXXXXX)"
trap 'rm -rf "$TMP_ROOT"' EXIT

export TMPDIR="/tmp"
export AMAIL_HOME="$TMP_ROOT/.a-mail"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

assert_contains() {
  local haystack="$1"
  local needle="$2"
  local msg="${3:-expected substring not found}"
  if [[ "$haystack" != *"$needle"* ]]; then
    fail "$msg (missing '$needle' in '$haystack')"
  fi
}

echo "[1/7] Initialize bus and send test messages"
python3 "$AMAIL_BIN" init >/dev/null

MSG1_JSON="$(python3 "$AMAIL_BIN" send \
  --from antigravity \
  --to claude \
  --thread-name z1-layout \
  --priority urgent \
  --subject 'Review "Z1": $(touch /tmp/pwned) & layout' \
  --body '## Objective\nCheck layout.' \
  --json)"

MSG1_PATH="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["path"])' "$MSG1_JSON")"
MSG1_ID="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["id"])' "$MSG1_JSON")"

echo "[2/7] Verify frontmatter parsing & injection-safe dry-run notification"
OUT1="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --file "$MSG1_PATH" --dry-run)"
assert_contains "$OUT1" "title=a-mail for claude" "title mismatch"
assert_contains "$OUT1" "subtitle=From antigravity [z1-layout · urgent]" "subtitle mismatch"
assert_contains "$OUT1" 'message=Review "Z1": $(touch /tmp/pwned) & layout' "subject mismatch"
[[ ! -e /tmp/pwned ]] || fail "command substitution was executed!"

echo "[3/7] Verify hidden .tmp files are ignored"
TMP_MAIL="$AMAIL_HOME/inbox/claude/.tmp.halfwritten.md"
printf '%s\n' "---" 'id: "tmp_1"' 'from: "codex"' 'to: "claude"' 'subject: "Half"' "---" > "$TMP_MAIL"
OUT_TMP="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --file "$TMP_MAIL" --dry-run)"
[[ -z "$OUT_TMP" ]] || fail "hidden .tmp file should have been ignored, got: $OUT_TMP"
rm -f "$TMP_MAIL"

echo "[4/7] Verify dedup tracking and config enabled=false"
# Simulate marking MSG1 as notified, then verify --scan skips it
printf '%s\n' "$MSG1_ID" >> "$AMAIL_HOME/state/notified.txt"
OUT_SCAN_DUP="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --scan --dry-run)"
[[ -z "$OUT_SCAN_DUP" ]] || fail "expected dedup to suppress already-notified message, got: $OUT_SCAN_DUP"

OUT_FORCE="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --file "$MSG1_PATH" --force --dry-run)"
assert_contains "$OUT_FORCE" "title=a-mail for claude" "--force did not override dedup"

# Disable notifications in config.json and verify silence
python3 - "$AMAIL_HOME/config.json" <<'PYEOF'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p))
cfg["notifications"]["enabled"] = False
json.dump(cfg, open(p, "w"), indent=2)
PYEOF
OUT_DISABLED="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --file "$MSG1_PATH" --force --dry-run)"
[[ -z "$OUT_DISABLED" ]] || fail "notifications should be suppressed when enabled=false"

echo "[5/7] Verify install.sh in isolated HOME (symlinks, Tier 2 hooks, MCP configs preserving existing, plist)"
FAKE_HOME="$TMP_ROOT/fakehome"
mkdir -p "$FAKE_HOME/.gemini/config" "$FAKE_HOME/.claude"
printf '%s\n' '{"existing-hook": {"Stop": []}}' > "$FAKE_HOME/.gemini/config/hooks.json"
printf '%s\n' '{"mcpServers": {"existing-srv": {"command": "echo"}}}' > "$FAKE_HOME/.gemini/config/mcp_config.json"
printf '%s\n' '{"theme": "dark", "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo existing"}]}]}}' > "$FAKE_HOME/.claude/settings.json"
printf '%s\n' '{"numStartups": 42, "mcpServers": {"other": {"type": "stdio", "command": "true"}}}' > "$FAKE_HOME/.claude.json"

HOME="$FAKE_HOME" AMAIL_HOME="$FAKE_HOME/.a-mail" bash "$INSTALL_BIN" --all-harnesses --notifier-mode watchpaths --no-load >/dev/null

[[ -x "$FAKE_HOME/.a-mail/bin/amail" ]] || fail "Expected executable launcher at $FAKE_HOME/.a-mail/bin/amail"
AMAIL_HOME="$FAKE_HOME/.a-mail" "$FAKE_HOME/.a-mail/bin/amail" count >/dev/null

for link in \
  "$FAKE_HOME/.a-mail/bin/amail-notify.sh" \
  "$FAKE_HOME/.gemini/config/skills/a-mail/SKILL.md" \
  "$FAKE_HOME/.claude/skills/a-mail/SKILL.md" \
  "$FAKE_HOME/.codex/skills/a-mail/SKILL.md"
do
  [[ -L "$link" ]] || fail "Expected symlink at $link"
done

echo "[6/7] Validate rendered LaunchAgent plist with plutil -lint and check idempotency"
PLIST_FILE="$FAKE_HOME/Library/LaunchAgents/com.user.amail.notifier.plist"
[[ -f "$PLIST_FILE" ]] || fail "Expected LaunchAgent plist at $PLIST_FILE"
if command -v plutil >/dev/null 2>&1; then
  plutil -lint "$PLIST_FILE" >/dev/null
fi
grep -Fq "WatchPaths" "$PLIST_FILE" || fail "Expected WatchPaths in rendered plist"
grep -Fq ".a-mail/inbox/claude" "$PLIST_FILE" || fail "Expected claude inbox in WatchPaths"

# Verify install.sh is idempotent on second run
HOME="$FAKE_HOME" AMAIL_HOME="$FAKE_HOME/.a-mail" bash "$INSTALL_BIN" --all-harnesses --notifier-mode watchpaths --no-load >/dev/null

echo "[7/7] Verify Tier 2 hooks & MCP configs merged cleanly without duplicating or clobbering existing config"
python3 - \
  "$FAKE_HOME/.gemini/config/hooks.json" \
  "$FAKE_HOME/.claude/settings.json" \
  "$FAKE_HOME/.gemini/config/mcp_config.json" \
  "$FAKE_HOME/.claude.json" <<'PYEOF'
import json, sys
agy = json.load(open(sys.argv[1]))
assert "existing-hook" in agy, "existing Antigravity hook clobbered!"
assert "a-mail-inbox" in agy, "a-mail-inbox hook missing!"
claude = json.load(open(sys.argv[2]))
assert claude.get("theme") == "dark", "existing Claude setting clobbered!"
ss = claude["hooks"]["SessionStart"]
cmds = [h["command"] for e in ss for h in e.get("hooks", [])]
assert "echo existing" in cmds, "existing Claude SessionStart hook clobbered!"
amail_cmds = [c for c in cmds if "amail hook-check claude" in c]
assert len(amail_cmds) == 1, f"expected 1 a-mail Claude hook, got {len(amail_cmds)}"
agy_mcp = json.load(open(sys.argv[3]))
assert "existing-srv" in agy_mcp["mcpServers"], "existing Antigravity MCP server clobbered!"
assert agy_mcp["mcpServers"]["a-mail"]["args"] == ["mcp"], "a-mail MCP missing from Antigravity!"
claude_json = json.load(open(sys.argv[4]))
assert claude_json.get("numStartups") == 42, "existing ~/.claude.json key clobbered!"
assert "other" in claude_json["mcpServers"], "existing Claude MCP server clobbered!"
assert claude_json["mcpServers"]["a-mail"]["args"] == ["mcp"], "a-mail MCP missing from ~/.claude.json!"
PYEOF

echo "ALL NOTIFY & INSTALL TESTS PASSED"
