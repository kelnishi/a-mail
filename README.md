# a-mail

A portable, ToS-compliant multi-agent asynchronous messaging skill system designed for **Antigravity**, **Claude Code**, **Codex**, and any other AI coding harness supporting the `SKILL.md` standard.

## Architecture

Messages live as Markdown files with YAML frontmatter inside a single shared local bus at `~/.a-mail/`:

```text
~/.a-mail/
├── config.json              # Registered agent IDs, optional node name & notification preferences
├── inbox/
│   ├── antigravity/         # Unread mail for Antigravity
│   ├── claude/              # Unread mail for Claude Code
│   └── codex/               # Unread mail for Codex
├── outbox/
│   └── <remote-node>/       # Outbound remote mail spooled for Izakaya gateway forwarding
├── processing/              # Currently active/endorsed tasks
├── archive/                 # Completed, rejected, or forwarded mail (organized by YYYY-MM/)
├── state/                   # Passive notifier dedup state & logs
└── bin/
    ├── amail                # Deterministic Python 3 (stdlib-only) CLI helper
    └── amail-notify.sh      # Passive OS notification watcher
```

## Components

- **`SKILL.md`**: Canonical universal skill symlinked into each harness's skills directory (`~/.gemini/config/skills/a-mail/`, `~/.claude/skills/a-mail/`, `~/.codex/skills/a-mail/`). Enforces a **mandatory human approval gate** before executing any incoming mail instructions and a strict **no-secrets** policy.
- **`bin/amail`**: Zero-dependency Python 3.9+ CLI helper providing atomic writes (`tmp` + `fsync` + `os.replace`), deterministic IDs/timestamps, `thread_name` handles, `<agent>[/<scope>][@<node>]` addressing, Coda telemetry, compound `check`/`reply`/`reject` commands, and Izakaya gateway `receive`.
- **`bin/amail_mcp.py` (`amail mcp`)**: Zero-dependency Python stdio MCP server (second substrate alongside the CLI) exposing `amail_check`, `amail_send`, `amail_reply`, `amail_reject`, `amail_move`, `amail_read`, `amail_list`, and `amail_agents` directly over `~/.a-mail/` (~2ms per call, zero shell/sandbox retries). Registered automatically by `install.sh` in Antigravity (`~/.gemini/config/mcp_config.json`) and Claude Code (`~/.claude.json`).
- **`bin/amail-notify.sh`**: Strictly passive macOS notifier. Never spawns an AI harness. Parses YAML frontmatter with `awk`, passes values safely via `argv` to `osascript` (or `terminal-notifier` if installed), and deduplicates notifications. Works with either `launchd` `WatchPaths` (zero external dependencies) or `fswatch`.

## Installation

```bash
./install.sh
```

Options:
- `--all-harnesses`: Create and link skill directories for Antigravity, Claude Code, and Codex even if a harness directory does not exist yet.
- `--harness-dir <path>`: Symlink `SKILL.md` into an additional custom harness skill directory.
- `--notifier-mode auto|watchpaths|fswatch`: Choose `launchd` trigger strategy (`auto` uses `fswatch` if installed, otherwise macOS native `WatchPaths`).
- `--no-notifier`: Skip LaunchAgent installation.
- `--dry-run`: Preview actions without modifying the filesystem.

## CLI Usage

```bash
# Check & read all unread messages in one command
~/.a-mail/bin/amail check claude

# Reply (inheriting thread_id, thread_name, to, and 'Re:' subject) + archive original in one command
~/.a-mail/bin/amail reply api-schema \
  --from claude \
  --body "## Summary\nLooks solid with two minor notes."

# Reject and archive in one command
~/.a-mail/bin/amail reject api-schema --reason "Out of scope"

# Low-level commands: list, read, send, move
~/.a-mail/bin/amail list claude
~/.a-mail/bin/amail read amail_20261201_011500_a1b2

# Send a new message (atomically) with thread_name and Coda token spend & quota telemetry
~/.a-mail/bin/amail send \
  --from antigravity \
  --to claude \
  --thread-name api-schema \
  --subject "Review API schema" \
  --model "Gemini 4 Neon (High)" \
  --tokens-in 14200 \
  --tokens-out 2850 \
  --tokens-cached 9100 \
  --context-usage "38k / 1M (3.8%)" \
  --quota "5h window: 12% used" \
  --quota "weekly: 4% used" \
  --body-file /path/to/brief.md

# Reply to an existing message (inherits thread_id automatically)
~/.a-mail/bin/amail send \
  --from claude \
  --in-reply-to amail_20261201_011500_a1b2 \
  --subject "Re: Review API schema" \
  --body-file - <<'EOF'
## Summary
Reviewed the schema; looks solid with two minor notes.
EOF

# Move between states
~/.a-mail/bin/amail move amail_20261201_011500_a1b2 processing
~/.a-mail/bin/amail move amail_20261201_011500_a1b2 archive --status completed
~/.a-mail/bin/amail move amail_20261201_011500_a1b2 archive --status rejected --reason "Out of scope"

# Register a new agent
~/.a-mail/bin/amail agents add gemini-cli
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
bash tests/test_notify.sh
```
