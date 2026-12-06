#!/usr/bin/env bash
# Integration tests for bin/amail-notify.sh, install.sh, and uninstall.sh
# (runs in an isolated temporary directory; passes on both macOS and Linux).

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AMAIL_BIN="$REPO_ROOT/bin/amail"
NOTIFY_BIN="$REPO_ROOT/bin/amail-notify.sh"
INSTALL_BIN="$REPO_ROOT/install.sh"
UNINSTALL_BIN="$REPO_ROOT/uninstall.sh"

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

echo "[1/8] Initialize bus and send test messages"
"$PYTHON_BIN" "$AMAIL_BIN" init >/dev/null

MSG1_JSON="$("$PYTHON_BIN" "$AMAIL_BIN" send \
  --from antigravity \
  --to claude \
  --thread-name api-layout \
  --priority urgent \
  --subject 'Review "API": $(touch /tmp/pwned) & layout' \
  --body '## Objective\nCheck layout.' \
  --json)"

MSG1_PATH="$("$PYTHON_BIN" -c 'import json,sys; print(json.loads(sys.argv[1])["path"])' "$MSG1_JSON")"
MSG1_ID="$("$PYTHON_BIN" -c 'import json,sys; print(json.loads(sys.argv[1])["id"])' "$MSG1_JSON")"

echo "[2/8] Verify frontmatter parsing & injection-safe dry-run notification"
OUT1="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --file "$MSG1_PATH" --dry-run)"
assert_contains "$OUT1" "title=a-mail for claude" "title mismatch"
assert_contains "$OUT1" "subtitle=From antigravity [api-layout · urgent]" "subtitle mismatch"
assert_contains "$OUT1" 'message=Review "API": $(touch /tmp/pwned) & layout' "subject mismatch"
[[ ! -e /tmp/pwned ]] || fail "command substitution was executed!"

echo "[3/8] Verify hidden .tmp files are ignored"
TMP_MAIL="$AMAIL_HOME/inbox/claude/.tmp.halfwritten.md"
printf '%s\n' "---" 'id: "tmp_1"' 'from: "codex"' 'to: "claude"' 'subject: "Half"' "---" > "$TMP_MAIL"
OUT_TMP="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --file "$TMP_MAIL" --dry-run)"
[[ -z "$OUT_TMP" ]] || fail "hidden .tmp file should have been ignored, got: $OUT_TMP"
rm -f "$TMP_MAIL"

echo "[4/8] Verify dedup tracking, coda.enabled isolation, max_subject_length, and notifications.enabled=false"
printf '%s\n' "$MSG1_ID" >> "$AMAIL_HOME/state/notified.txt"
OUT_SCAN_DUP="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --scan --dry-run)"
[[ -z "$OUT_SCAN_DUP" ]] || fail "expected dedup to suppress already-notified message, got: $OUT_SCAN_DUP"

OUT_FORCE="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --file "$MSG1_PATH" --force --dry-run)"
assert_contains "$OUT_FORCE" "title=a-mail for claude" "--force did not override dedup"

# Disabling coda.enabled must NOT disable desktop notifications
"$PYTHON_BIN" "$AMAIL_BIN" config set coda.enabled false >/dev/null
OUT_CODA_OFF="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --file "$MSG1_PATH" --force --dry-run)"
assert_contains "$OUT_CODA_OFF" "title=a-mail for claude" "coda.enabled=false must not disable notifications"

# Verify notifications.max_subject_length is honored by amail-notify.sh
"$PYTHON_BIN" "$AMAIL_BIN" config set notifications.max_subject_length 40 >/dev/null
LONG_SUBJ="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghijklmnopqrstuvwxyz"
MSG_LONG_JSON="$("$PYTHON_BIN" "$AMAIL_BIN" send \
  --from antigravity \
  --to claude \
  --thread-name long-subj-test \
  --subject "$LONG_SUBJ" \
  --body 'Long subject test.' \
  --json)"
MSG_LONG_PATH="$("$PYTHON_BIN" -c 'import json,sys; print(json.loads(sys.argv[1])["path"])' "$MSG_LONG_JSON")"
OUT_TRUNC="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --file "$MSG_LONG_PATH" --force --dry-run)"
assert_contains "$OUT_TRUNC" "message=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789a..." "expected subject truncated to 40 chars (37 + ...)"
"$PYTHON_BIN" "$AMAIL_BIN" config reset notifications.max_subject_length >/dev/null
"$PYTHON_BIN" "$AMAIL_BIN" config reset coda.enabled >/dev/null

"$PYTHON_BIN" "$AMAIL_BIN" config set notifications.enabled false >/dev/null
OUT_DISABLED="$(bash "$NOTIFY_BIN" --home "$AMAIL_HOME" --file "$MSG1_PATH" --force --dry-run)"
[[ -z "$OUT_DISABLED" ]] || fail "notifications should be suppressed when notifications.enabled=false"

echo "[5/8] Verify install.sh in isolated HOME (symlinks, 0600 permissions, hooks, MCP, legacy migration)"
FAKE_HOME="$TMP_ROOT/fakehome"
mkdir -p "$FAKE_HOME/.gemini/config" "$FAKE_HOME/.claude" "$FAKE_HOME/Library/LaunchAgents"
printf '%s\n' '{"existing-hook": {"Stop": []}}' > "$FAKE_HOME/.gemini/config/hooks.json"
printf '%s\n' '{"mcpServers": {"existing-srv": {"command": "echo"}}}' > "$FAKE_HOME/.gemini/config/mcp_config.json"
printf '%s\n' '{"theme": "dark", "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo existing"}]}]}}' > "$FAKE_HOME/.claude/settings.json"
printf '%s\n' '{"numStartups": 42, "mcpServers": {"other": {"type": "stdio", "command": "true"}}}' > "$FAKE_HOME/.claude.json"
mkdir -p "$FAKE_HOME/.t3/userdata"
printf '%s\n' '{"theme": "system", "mcpServers": {"playwright": {"command": "npx", "args": ["@playwright/mcp@latest"]}}}' > "$FAKE_HOME/.t3/userdata/settings.json"
chmod 600 "$FAKE_HOME/.claude.json" "$FAKE_HOME/.gemini/config/mcp_config.json" "$FAKE_HOME/.t3/userdata/settings.json"

# Simulate legacy LaunchAgent plist on macOS to test migration cleanup
printf '%s\n' '<plist/>' > "$FAKE_HOME/Library/LaunchAgents/com.user.amail.notifier.plist"

HOME="$FAKE_HOME" AMAIL_HOME="$FAKE_HOME/.a-mail" bash "$INSTALL_BIN" --all-harnesses --notifier-mode watchpaths --no-load >/dev/null

[[ -x "$FAKE_HOME/.a-mail/bin/amail" ]] || fail "Expected executable launcher at $FAKE_HOME/.a-mail/bin/amail"
AMAIL_HOME="$FAKE_HOME/.a-mail" "$FAKE_HOME/.a-mail/bin/amail" count >/dev/null

# Nothing outside the a-mail home points into the checkout: the notifier and the skill are copies in the
# home, and each harness links to the home's skill copy.
[[ -x "$FAKE_HOME/.a-mail/bin/amail-notify.sh" && "$(readlink "$FAKE_HOME/.a-mail/bin/amail-notify.sh")" == "$NOTIFY_BIN" ]] \
  || fail "Expected the notifier at $FAKE_HOME/.a-mail/bin/amail-notify.sh to link to the checkout's $NOTIFY_BIN"
cmp -s "$REPO_ROOT/skills/a-mail/SKILL.md" "$FAKE_HOME/.a-mail/share/SKILL.md" || fail "Expected the skill copied to .a-mail/share/SKILL.md"
for link in \
  "$FAKE_HOME/.gemini/config/skills/a-mail/SKILL.md" \
  "$FAKE_HOME/.claude/skills/a-mail/SKILL.md" \
  "$FAKE_HOME/.codex/skills/a-mail/SKILL.md"
do
  [[ -L "$link" ]] || fail "Expected symlink at $link"
  [[ "$(readlink "$link")" == */.a-mail/share/SKILL.md ]] || fail "Expected $link to point at the home's skill copy"
done
[[ -f "$FAKE_HOME/.a-mail/state/install.json" ]] || fail "Expected the setup record at .a-mail/state/install.json"

echo "[6/8] Validate rendered LaunchAgent plist on macOS (skipped on non-macOS) and check idempotency"
if [[ "$(uname -s)" == "Darwin" ]]; then
  PLIST_FILE="$FAKE_HOME/Library/LaunchAgents/io.github.kelnishi.amail.notifier.plist"
  LEGACY_PLIST="$FAKE_HOME/Library/LaunchAgents/com.user.amail.notifier.plist"
  [[ -f "$PLIST_FILE" ]] || fail "Expected LaunchAgent plist at $PLIST_FILE"
  [[ ! -e "$LEGACY_PLIST" ]] || fail "Expected legacy LaunchAgent plist to be removed"
  if command -v plutil >/dev/null 2>&1; then
    plutil -lint "$PLIST_FILE" >/dev/null
  fi
  grep -Fq "io.github.kelnishi.amail.notifier" "$PLIST_FILE" || fail "Expected reverse-DNS label in plist"
  grep -Fq "WatchPaths" "$PLIST_FILE" || fail "Expected WatchPaths in rendered plist"
  grep -Fq ".a-mail/inbox/claude" "$PLIST_FILE" || fail "Expected claude inbox in WatchPaths"
else
  echo "  [skip] LaunchAgent checks (non-macOS)"
fi

# Codex: one a-mail block with the MCP server and the hook, and no writable root without --sandbox-write
CODEX_TOML="$FAKE_HOME/.codex/config.toml"
[[ "$(grep -c '^# >>> a-mail' "$CODEX_TOML")" == "1" ]] || fail "Expected one a-mail block in $CODEX_TOML"
grep -Fq '[mcp_servers.a-mail]' "$CODEX_TOML" || fail "Expected the a-mail MCP server in $CODEX_TOML"
grep -Fq 'hook-check codex --format codex' "$CODEX_TOML" || fail "Expected the a-mail SessionStart hook in $CODEX_TOML"
! grep -Fq 'writable_roots' "$CODEX_TOML" || fail "Expected no writable root without --sandbox-write"

# Verify install.sh is idempotent on second run
HOME="$FAKE_HOME" AMAIL_HOME="$FAKE_HOME/.a-mail" bash "$INSTALL_BIN" --all-harnesses --notifier-mode watchpaths --no-load >/dev/null

# Gmail Relay: a non-interactive install keeps the default (on); a flag changes it; a plain re-install keeps the user's choice.
relay_enabled() {
  AMAIL_HOME="$FAKE_HOME/.a-mail" "$FAKE_HOME/.a-mail/bin/amail" config get relays.gmail.enabled
}
[[ "$(relay_enabled)" == "true" ]] || fail "Expected the Gmail Relay on after a non-interactive install"
HOME="$FAKE_HOME" AMAIL_HOME="$FAKE_HOME/.a-mail" bash "$INSTALL_BIN" --all-harnesses --notifier-mode watchpaths --no-load --disable-relay gmail >/dev/null
[[ "$(relay_enabled)" == "false" ]] || fail "Expected --disable-relay gmail to turn the Gmail Relay off"
HOME="$FAKE_HOME" AMAIL_HOME="$FAKE_HOME/.a-mail" bash "$INSTALL_BIN" --all-harnesses --notifier-mode watchpaths --no-load >/dev/null
[[ "$(relay_enabled)" == "false" ]] || fail "Expected a plain re-install to keep the Gmail Relay off"
HOME="$FAKE_HOME" AMAIL_HOME="$FAKE_HOME/.a-mail" bash "$INSTALL_BIN" --all-harnesses --notifier-mode watchpaths --no-load --enable-relay gmail >"$TMP_ROOT/relay-on.log"
[[ "$(relay_enabled)" == "true" ]] || fail "Expected --enable-relay gmail to turn the Gmail Relay on"
[[ -f "$FAKE_HOME/.a-mail/chat-skills/a-mail-relay.zip" ]] || fail "Expected the install to build the Gmail Relay chat skill"
grep -Fq "/a-mail setup gmail" "$TMP_ROOT/relay-on.log" || fail "Expected the install to hand chat setup to the coding agent"
"$PYTHON_BIN" -c 'import os, stat, sys; sys.exit(0 if stat.S_IMODE(os.stat(sys.argv[1]).st_mode) == 0o600 else 1)' "$FAKE_HOME/.a-mail/config.json" \
  || fail "Expected config.json to stay 0600 after the relay setting"

# An interactive install explains the relay and asks; answering 'n' turns it off.
PTY_HOME="$TMP_ROOT/ptyhome"
mkdir -p "$PTY_HOME"
"$PYTHON_BIN" - "$INSTALL_BIN" "$PTY_HOME" "$TMP_ROOT/pty-install.log" <<'PY'
import os, pty, select, sys, time
install, home, log = sys.argv[1:4]
pid, fd = pty.fork()
if pid == 0:
    os.environ["HOME"] = home
    os.environ["AMAIL_HOME"] = os.path.join(home, ".a-mail")
    os.execvp("bash", ["bash", install, "--no-notifier", "--no-hooks", "--no-mcp"])
out = b""
deadline = time.time() + 60
answered = False
while time.time() < deadline:
    ready, _, _ = select.select([fd], [], [], 1)
    if not ready:
        continue
    try:
        chunk = os.read(fd, 4096)
    except OSError:
        break
    if not chunk:
        break
    out += chunk
    if not answered and b"[Y/n]" in out:
        os.write(fd, b"n\n")
        answered = True
os.waitpid(pid, 0)
open(log, "wb").write(out)
sys.exit(0 if answered else 1)
PY
grep -Fq "official Gmail connector" "$TMP_ROOT/pty-install.log" || fail "Expected the install question to explain the Gmail Relay"
[[ "$(AMAIL_HOME="$PTY_HOME/.a-mail" "$PTY_HOME/.a-mail/bin/amail" config get relays.gmail.enabled)" == "false" ]] \
  || fail "Expected answering 'n' to turn the Gmail Relay off"

echo "[7/8] Verify Tier 2 hooks, MCP configs, 0600 permissions, and .a-mail.bak backups"
"$PYTHON_BIN" - \
  "$FAKE_HOME/.gemini/config/hooks.json" \
  "$FAKE_HOME/.claude/settings.json" \
  "$FAKE_HOME/.gemini/config/mcp_config.json" \
  "$FAKE_HOME/.claude.json" \
  "$FAKE_HOME/.t3/userdata/settings.json" <<'PYEOF'
import json, stat, sys
from pathlib import Path

t3_p = Path(sys.argv[5])
t3 = json.load(t3_p.open())
assert t3.get("theme") == "system", "existing T3 Code setting clobbered!"
assert "playwright" in t3["mcpServers"], "existing T3 Code MCP server clobbered!"
assert t3["mcpServers"]["a-mail"]["args"][-1] == "mcp", "a-mail MCP missing from T3 Code settings!"
assert t3["mcpServers"]["a-mail"]["env"] == {"AMAIL_UI": "t3"}, "T3 Code MCP should pin AMAIL_UI=t3 only"
assert stat.S_IMODE(t3_p.stat().st_mode) == 0o600, "T3 Code settings mode changed"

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

agy_mcp_p = Path(sys.argv[3])
agy_mcp = json.load(agy_mcp_p.open())
assert "existing-srv" in agy_mcp["mcpServers"], "existing Antigravity MCP server clobbered!"
assert agy_mcp["mcpServers"]["a-mail"]["args"] == ["mcp"], "a-mail MCP missing from Antigravity!"
assert agy_mcp["mcpServers"]["a-mail"]["env"] == {"AMAIL_DEFAULT_AGENT": "antigravity"}, "Antigravity MCP should use soft AMAIL_DEFAULT_AGENT"
assert stat.S_IMODE(agy_mcp_p.stat().st_mode) == 0o600, f"mcp_config.json mode changed to {oct(stat.S_IMODE(agy_mcp_p.stat().st_mode))}"

claude_p = Path(sys.argv[4])
claude_json = json.load(claude_p.open())
assert claude_json.get("numStartups") == 42, "existing ~/.claude.json key clobbered!"
assert "other" in claude_json["mcpServers"], "existing Claude MCP server clobbered!"
assert claude_json["mcpServers"]["a-mail"]["args"] == ["mcp"], "a-mail MCP missing from ~/.claude.json!"
assert claude_json["mcpServers"]["a-mail"]["env"] == {"AMAIL_DEFAULT_AGENT": "claude"}, "Claude MCP should use soft AMAIL_DEFAULT_AGENT"
assert stat.S_IMODE(claude_p.stat().st_mode) == 0o600, f"~/.claude.json mode changed to {oct(stat.S_IMODE(claude_p.stat().st_mode))}"

backup_p = Path(f"{claude_p}.a-mail.bak")
assert backup_p.is_file(), "expected one-time .a-mail.bak backup for ~/.claude.json"
assert stat.S_IMODE(backup_p.stat().st_mode) == 0o600, "backup file must be 0600"

amail_home = claude_p.parent / ".a-mail"
assert stat.S_IMODE(amail_home.stat().st_mode) == 0o700, "AMAIL_HOME must be 0700"
assert stat.S_IMODE((amail_home / "config.json").stat().st_mode) == 0o600, "config.json must be 0600"
PYEOF

echo "[8/8] Verify uninstall.sh cleans up cleanly while preserving 0600 permissions and existing entries"
HOME="$FAKE_HOME" AMAIL_HOME="$FAKE_HOME/.a-mail" bash "$UNINSTALL_BIN" >/dev/null
! grep -Fq 'a-mail' "$FAKE_HOME/.codex/config.toml" 2>/dev/null || fail "Expected uninstall to remove a-mail's Codex block"
"$PYTHON_BIN" - "$FAKE_HOME/.claude.json" "$FAKE_HOME/.gemini/config/mcp_config.json" "$FAKE_HOME/.t3/userdata/settings.json" <<'PYEOF'
import json, stat, sys
from pathlib import Path

for raw in sys.argv[1:]:
    p = Path(raw)
    data = json.load(p.open())
    assert "a-mail" not in data.get("mcpServers", {}), f"a-mail still present in {p}"
    assert stat.S_IMODE(p.stat().st_mode) == 0o600, f"{p} mode changed after uninstall"
PYEOF

echo "ALL NOTIFY & INSTALL TESTS PASSED"
