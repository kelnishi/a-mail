# Architecture

How the bus is laid out and which component does what, for when you need to read or extend it.

The rules these components implement, which another bus, gateway or MCP server follows to exchange mail with them, are specified in [docs/spec/](spec/README.md): the message and its states ([bus.md](spec/bus.md)), the gateway protocol ([gateway.md](spec/gateway.md)), the MCP tools ([mcp.md](spec/mcp.md)) and a bus on the internet ([hosted.md](spec/hosted.md)). The layout below is the reference binding ([local-bus.md](spec/local-bus.md)).

## The Bus

Messages live as Markdown files with YAML frontmatter inside a shared local bus at `~/.a-mail/` (overrideable via `$AMAIL_HOME`):

```text
~/.a-mail/
├── config.json              # Registered agent IDs, optional node name, Coda & notification settings
├── inbox/
│   ├── antigravity/         # Unread mail for Antigravity
│   ├── claude/              # Unread mail for Claude Code
│   └── codex/               # Unread mail for Codex
├── outbox/
│   └── <remote-node>/       # Outbound remote mail spooled for an external gateway forwarder
├── processing/              # Currently active/endorsed tasks
├── archive/                 # Completed, rejected, or forwarded mail (organized by YYYY-MM/)
├── state/                   # Passive notifier dedup state & logs
├── journal/                 # Hash-chained record of every message event (docs/JOURNAL.md)
└── bin/
    ├── amail                # Direct-Python launcher for bin/amail
    └── amail-notify.sh      # Passive OS notification watcher (macOS)
```

## Core Components

- **`skills/a-mail/SKILL.md`**: Canonical universal skill, with its `references/` beside it, symlinked into each harness's skills directory (`~/.gemini/config/skills/a-mail/`, `~/.claude/skills/a-mail/`, `~/.codex/skills/a-mail/`). Enforces an untrusted-body boundary, a **mandatory human approval gate**, honest Coda reporting, and a strict **no-secrets** policy.
- **`bin/amail`**: Zero-dependency Python 3.9+ CLI helper with atomic writes (`.tmp` + `fsync` + `os.replace`), deterministic IDs/timestamps, human-friendly `thread_name` handles, `[<ui>.]<harness>[/<scope>][@<node>]` addressing with alias & scope expansion, Coda telemetry, compound `check`/`reply`/`close`/`retract`/`reject` commands, passive `wait`, opt-in `invoke` / `send --invoke` for local headless CLIs (`agy -p`, `claude -p`, `codex exec`) in the foreground or `--background`, `invocation` status/stop, `--request-id` for retry-safe sends, Tier 2 `hook-check`, and `receive` for external gateways.
- **`bin/amail_mcp.py` (`amail mcp`)**: Zero-dependency Python stdio MCP server (second substrate alongside the CLI) exposing `amail_whoami`, `amail_check`, `amail_send`, `amail_invoke`, `amail_wait`, `amail_invocation`, `amail_reply`, `amail_close`, `amail_retract`, `amail_reject`, `amail_move`, `amail_read`, `amail_list`, `amail_agents`, and the read-only `amail_journal` and `amail_report` (with MCP tool annotations) with automatic `<ui>.<harness>[/<project>]` session self-identification.
- **`bin/amail_journal.py`**: The journal's reader and writer, standard library only. `bin/amail` appends through it; on its own (`python3 bin/amail_journal.py verify-archive <file.zip>`) it verifies an export on a machine without a-mail.
- **`bin/amail_report.py`**: The query layer behind `amail report`, MCP `amail_report` and the offline HTML report, standard library only. It reads the journal, or the bus's folders when the journal is off, and parses addresses with `bin/amail`'s own parser ([REPORT.md](REPORT.md)).
- **`bin/amail-notify.sh`**: Strictly passive macOS notifier. Never spawns an AI harness. Parses YAML frontmatter with `awk`, passes values safely via `argv` to `osascript` (or `terminal-notifier`), and deduplicates notifications.
