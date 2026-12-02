#!/usr/bin/env bash
# amail-notify.sh — Passive OS notification watcher for a-mail.
#
# Strictly passive & ToS-compliant: this script ONLY reads YAML frontmatter
# from unread .md files and triggers a local macOS notification. It NEVER
# invokes an LLM or spawns an AI harness.
#
# Modes:
#   --scan           Scan $AMAIL_HOME/inbox/*/*.md and notify for any unseen mail
#                    (ideal for macOS launchd WatchPaths).
#   --watch          Watch $AMAIL_HOME/inbox/ continuously using fswatch (or
#                    --poll <seconds> if fswatch is unavailable).
#   --file <path>    Notify for a single .md mail file.
#
# Options:
#   --home <dir>     Override AMAIL_HOME (default: $AMAIL_HOME or ~/.a-mail).
#   --force          Notify even if already recorded in state/notified.txt.
#   --dry-run        Print notification payload instead of invoking osascript.
#   --poll <secs>    Polling interval fallback for --watch when fswatch is missing.

set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

AMAIL_HOME="${AMAIL_HOME:-$HOME/.a-mail}"
MODE=""
TARGET_FILE=""
FORCE=0
DRY_RUN=0
POLL_SECONDS=""

usage() {
  cat <<'EOF'
Usage: amail-notify.sh (--scan | --watch | --file <path>) [options]

Modes:
  --scan            Scan inbox/*/*.md once and notify for unseen messages
  --watch           Continuously watch inbox/ (uses fswatch if installed)
  --file <path>     Notify for a single mail file

Options:
  --home <dir>      Override a-mail home directory (default: ~/.a-mail)
  --force           Ignore dedup state and notify anyway
  --dry-run         Print notification fields without sending OS notification
  --poll <secs>     Fallback polling interval for --watch if fswatch is missing
  -h, --help        Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --scan)
      MODE="scan"
      shift
      ;;
    --watch)
      MODE="watch"
      shift
      ;;
    --file)
      MODE="file"
      TARGET_FILE="${2:-}"
      shift 2
      ;;
    --home)
      AMAIL_HOME="${2:-}"
      shift 2
      ;;
    --force)
      FORCE=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --poll)
      POLL_SECONDS="${2:-5}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "amail-notify: unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$MODE" ]]; then
  MODE="scan"
fi

STATE_DIR="$AMAIL_HOME/state"
NOTIFIED_FILE="$STATE_DIR/notified.txt"
INBOX_DIR="$AMAIL_HOME/inbox"
CONFIG_FILE="$AMAIL_HOME/config.json"

mkdir -p "$STATE_DIR"
touch "$NOTIFIED_FILE"

# Extract the body of the "notifications": { ... } JSON object from config.json (no Python startup needed).
extract_notifications_block() {
  if [[ ! -f "$CONFIG_FILE" ]]; then
    return 0
  fi
  awk '
    { buf = buf $0 "\n" }
    END {
      if (match(buf, /"notifications"[[:space:]]*:[[:space:]]*\{/)) {
        rest = substr(buf, RSTART + RLENGTH)
        depth = 1
        in_str = 0
        esc = 0
        n = length(rest)
        for (i = 1; i <= n; i++) {
          ch = substr(rest, i, 1)
          if (in_str) {
            if (esc) { esc = 0 }
            else if (ch == "\\") { esc = 1 }
            else if (ch == "\"") { in_str = 0 }
          } else {
            if (ch == "\"") { in_str = 1 }
            else if (ch == "{") { depth++ }
            else if (ch == "}") {
              depth--
              if (depth == 0) {
                print substr(rest, 1, i - 1)
                exit
              }
            }
          }
        }
      }
    }
  ' "$CONFIG_FILE"
}

# Check if notifications are disabled in config.json["notifications"]["enabled"].
notifications_enabled() {
  local block
  block="$(extract_notifications_block)"
  if [[ -z "$block" ]]; then
    return 0
  fi
  if printf '%s\n' "$block" | grep -Eq '"enabled"[[:space:]]*:[[:space:]]*false([^a-zA-Z0-9_]|$)'; then
    return 1
  fi
  return 0
}

# Read config.json["notifications"]["max_subject_length"] (default 80, minimum 20).
notifications_max_subject_length() {
  local block val
  block="$(extract_notifications_block)"
  if [[ -n "$block" ]]; then
    val="$(printf '%s\n' "$block" | awk '
      { buf = buf $0 " " }
      END {
        if (match(buf, /"max_subject_length"[[:space:]]*:[[:space:]]*[0-9]+/)) {
          seg = substr(buf, RSTART, RLENGTH)
          sub(/^.*:[[:space:]]*/, "", seg)
          print seg
        }
      }
    ')"
    if [[ "$val" =~ ^[0-9]+$ && "$val" -ge 20 ]]; then
      printf '%s\n' "$val"
      return 0
    fi
  fi
  printf '80\n'
}

# Extract a single scalar field from YAML frontmatter (lines between opening/closing ---).
extract_frontmatter_field() {
  local file="$1"
  local key="$2"
  awk -v k="$key" '
    NR == 1 {
      sub(/^\xef\xbb\xbf/, "", $0)
      sub(/\r$/, "", $0)
      if ($0 != "---") exit
      in_fm = 1
      next
    }
    in_fm {
      sub(/\r$/, "", $0)
      if ($0 == "---") exit
      if ($0 ~ "^" k "[[:space:]]*:") {
        val = $0
        sub("^" k "[[:space:]]*:[[:space:]]*", "", val)
        # Trim trailing spaces
        sub(/[[:space:]]+$/, "", val)
        # Strip surrounding double or single quotes
        if (val ~ /^".*"$/) {
          val = substr(val, 2, length(val) - 2)
          gsub(/\\"/, "\"", val)
          gsub(/\\\\/, "\\", val)
        } else if (val ~ /^'\''.*'\''$/) {
          val = substr(val, 2, length(val) - 2)
          gsub(/'\'''\''/, "'\''", val)
        }
        print val
        exit
      }
    }
  ' "$file"
}

is_already_notified() {
  local key="$1"
  [[ -n "$key" ]] && grep -Fqx -- "$key" "$NOTIFIED_FILE"
}

mark_notified() {
  local key="$1"
  [[ -n "$key" ]] && printf '%s\n' "$key" >> "$NOTIFIED_FILE"
  # Keep the dedup log bounded to the last 2000 entries
  local line_count
  line_count=$(wc -l < "$NOTIFIED_FILE" | tr -d ' ')
  if [[ "$line_count" -gt 2500 ]]; then
    local tmp_state
    tmp_state="$(mktemp "$STATE_DIR/.notified.tmp.XXXXXX")"
    tail -n 2000 "$NOTIFIED_FILE" > "$tmp_state" && mv -f "$tmp_state" "$NOTIFIED_FILE"
  fi
}

truncate_str() {
  local s="$1"
  local max="${2:-80}"
  if [[ "${#s}" -gt "$max" ]]; then
    printf '%s...' "${s:0:$((max - 3))}"
  else
    printf '%s' "$s"
  fi
}

send_os_notification() {
  local title="$1"
  local subtitle="$2"
  local message="$3"

  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf 'DRY_RUN_NOTIFY title=%s | subtitle=%s | message=%s\n' "$title" "$subtitle" "$message"
    return 0
  fi

  if command -v terminal-notifier >/dev/null 2>&1; then
    # Guard leading '-' so terminal-notifier never parses untrusted subjects as CLI flags.
    local tn_title="$title" tn_subtitle="$subtitle" tn_message="$message"
    [[ "$tn_title" == -* ]] && tn_title=" $tn_title"
    [[ "$tn_subtitle" == -* ]] && tn_subtitle=" $tn_subtitle"
    [[ "$tn_message" == -* ]] && tn_message=" $tn_message"
    terminal-notifier \
      -title "$tn_title" \
      -subtitle "$tn_subtitle" \
      -message "$tn_message" \
      -group "a-mail" \
      >/dev/null 2>&1 || true
    return 0
  fi

  if command -v osascript >/dev/null 2>&1; then
    # Pass all untrusted strings via argv (never string interpolation) to prevent AppleScript injection.
    osascript - "$title" "$subtitle" "$message" <<'APPLESCRIPT' >/dev/null 2>&1 || true
on run argv
  set notifTitle to item 1 of argv
  set notifSubtitle to item 2 of argv
  set notifMessage to item 3 of argv
  display notification notifMessage with title notifTitle subtitle notifSubtitle
end run
APPLESCRIPT
    return 0
  fi

  # Fallback for non-macOS environments
  printf '[a-mail] %s | %s | %s\n' "$title" "$subtitle" "$message"
}

notify_file() {
  local file="$1"
  local base
  base="$(basename "$file")"

  # Only process regular, non-hidden .md files
  [[ -f "$file" ]] || return 0
  [[ "$base" == *.md ]] || return 0
  [[ "$base" != .* ]] || return 0

  if ! notifications_enabled; then
    return 0
  fi

  local msg_id thread_name from_agent to_agent subject priority
  msg_id="$(extract_frontmatter_field "$file" "id")"
  thread_name="$(extract_frontmatter_field "$file" "thread_name")"
  from_agent="$(extract_frontmatter_field "$file" "from")"
  to_agent="$(extract_frontmatter_field "$file" "to")"
  subject="$(extract_frontmatter_field "$file" "subject")"
  priority="$(extract_frontmatter_field "$file" "priority")"

  # Fallback recipient to parent inbox directory name if frontmatter omits it
  if [[ -z "$to_agent" ]]; then
    to_agent="$(basename "$(dirname "$file")")"
  fi
  [[ -n "$from_agent" ]] || from_agent="unknown"
  [[ -n "$subject" ]] || subject="(no subject)"

  local dedup_key="${msg_id:-$base}"
  if [[ "$FORCE" -eq 0 ]] && is_already_notified "$dedup_key"; then
    return 0
  fi

  local title="a-mail for ${to_agent}"
  local subtitle="From ${from_agent}"
  if [[ -n "$thread_name" && ( "$priority" == "high" || "$priority" == "urgent" ) ]]; then
    subtitle="From ${from_agent} [${thread_name} · ${priority}]"
  elif [[ -n "$thread_name" ]]; then
    subtitle="From ${from_agent} [${thread_name}]"
  elif [[ "$priority" == "high" || "$priority" == "urgent" ]]; then
    subtitle="From ${from_agent} [${priority}]"
  fi
  local max_subject_len body_line
  max_subject_len="$(notifications_max_subject_length)"
  body_line="$(truncate_str "$subject" "$max_subject_len")"

  send_os_notification "$title" "$subtitle" "$body_line"
  if [[ "$DRY_RUN" -eq 0 ]]; then
    mark_notified "$dedup_key"
  fi
}

scan_inboxes() {
  [[ -d "$INBOX_DIR" ]] || return 0
  local agent_dir mail_file
  for agent_dir in "$INBOX_DIR"/*; do
    [[ -d "$agent_dir" ]] || continue
    for mail_file in "$agent_dir"/*.md; do
      [[ -f "$mail_file" ]] || continue
      notify_file "$mail_file"
    done
  done
}

case "$MODE" in
  file)
    if [[ -z "$TARGET_FILE" ]]; then
      echo "amail-notify: --file requires a path" >&2
      exit 2
    fi
    notify_file "$TARGET_FILE"
    ;;
  scan)
    scan_inboxes
    ;;
  watch)
    mkdir -p "$INBOX_DIR"
    # Catch any messages that arrived before the watcher started
    scan_inboxes
    if command -v fswatch >/dev/null 2>&1; then
      # Use -0 for NUL-delimited filenames so spaces/special chars are handled safely
      fswatch -0 --event Created --event MovedTo --event Renamed "$INBOX_DIR" | \
        while IFS= read -r -d '' changed_path; do
          notify_file "$changed_path"
        done
    elif [[ -n "$POLL_SECONDS" ]]; then
      while true; do
        sleep "$POLL_SECONDS"
        scan_inboxes
      done
    else
      echo "amail-notify: fswatch not found on PATH. Install with 'brew install fswatch', use launchd WatchPaths (--scan), or pass --poll <seconds>." >&2
      exit 1
    fi
    ;;
esac
