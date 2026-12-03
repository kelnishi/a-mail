<p align="center">
  <img src="assets/logo.svg" alt="a-mail logo" width="120" height="120" />
</p>

<h1 align="center">a-mail</h1>

<p align="center">
  Local-first async messaging (<code>SKILL.md</code>, CLI, and MCP) for AI coding agents — human-gated, zero-dependency, and ToS-safe.
</p>

Designed for **Antigravity**, **Claude Code**, **Codex**, and any other AI coding harness supporting the `SKILL.md` standard or Model Context Protocol (MCP).

### Why a-mail?

Stop copy-pasting prompts and juggling handoff files between AI coding apps. Send a structured brief from one harness with `/a-mail`, then check and approve it in another:

<p align="center">
  <img src="assets/how-it-works.svg" alt="Example of Claude Desktop (Claude Opus) sending a design-doc review request via a-mail to Antigravity (Gemini Neon)" width="100%" />
</p>

---

## Requirements

- **Python 3.9+** (standard library only — zero third-party runtime dependencies)
- **macOS, Linux, or Windows**:
  - **CLI (`bin/amail`)**, **stdio MCP server (`amail mcp`)**, **`amail receive`**, and **`SKILL.md`** work across **macOS, Linux, and Windows** (default bus at `~/.a-mail/`, i.e. `%USERPROFILE%\.a-mail\` on Windows; leading UTF-8 BOMs written by PowerShell/Windows editors are stripped automatically).
  - **`install.sh`**, its Tier 2 `SessionStart` hooks and MCP registration work on **macOS and Linux**, and on **Windows from Git Bash** (see [Installing on Windows](#installing-on-windows)).
  - Passive desktop notifications (`launchd` `WatchPaths` / `osascript`) are **macOS-only** and harmlessly skipped/absent on Linux and Windows.

---

## Architecture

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
└── bin/
    ├── amail                # Direct-Python launcher for bin/amail
    └── amail-notify.sh      # Passive OS notification watcher (macOS)
```

### Core Components

- **`SKILL.md`**: Canonical universal skill symlinked into each harness's skills directory (`~/.gemini/config/skills/a-mail/`, `~/.claude/skills/a-mail/`, `~/.codex/skills/a-mail/`). Enforces an untrusted-body boundary, a **mandatory human approval gate**, honest Coda reporting, and a strict **no-secrets** policy.
- **`bin/amail`**: Zero-dependency Python 3.9+ CLI helper with atomic writes (`.tmp` + `fsync` + `os.replace`), deterministic IDs/timestamps, human-friendly `thread_name` handles, `<agent>[/<scope>][@<node>]` addressing, Coda telemetry, compound `check`/`reply`/`reject` commands, Tier 2 `hook-check`, and `receive` for external gateways.
- **`bin/amail_mcp.py` (`amail mcp`)**: Zero-dependency Python stdio MCP server (second substrate alongside the CLI) exposing `amail_whoami`, `amail_check`, `amail_send`, `amail_reply`, `amail_reject`, `amail_move`, `amail_read`, `amail_list`, and `amail_agents` with automatic `<agent>[/<project>]` session self-identification.
- **`bin/amail-notify.sh`**: Strictly passive macOS notifier. Never spawns an AI harness. Parses YAML frontmatter with `awk`, passes values safely via `argv` to `osascript` (or `terminal-notifier`), and deduplicates notifications.

---

## Installation

Preview everything `install.sh` will do without modifying any files:

```bash
./install.sh --dry-run
```

Run the installer:

```bash
./install.sh
```

### Installing on Windows

Run the same installer from **Git Bash** (it comes with Git for Windows); PowerShell and `cmd.exe` cannot run it. On Windows it:

- finds Python through the `py` launcher or `python` when there is no `python3`, and needs 3.9 or newer;
- writes two launchers in `~/.a-mail/bin/`: `amail` for Git Bash and `amail.cmd` for `cmd.exe` and PowerShell, so the `SessionStart` hook runs whichever shell the harness uses;
- registers the MCP server as Python with the CLI script (`python …/bin/amail mcp`), since a Windows harness starts a program and not a shell script;
- links `SKILL.md` with a native symbolic link where Windows allows one (Developer Mode on, or an administrator shell), and otherwise copies it: re-run `./install.sh` after updating a-mail to refresh a copy. `uninstall.sh` removes a copy as it does a link.

The notifier is macOS-only and is skipped. If Git converted line endings on checkout (`core.autocrlf`), `.gitattributes` keeps the scripts in LF so bash can run them; on a checkout made before that, run `git rm --cached -r . && git reset --hard` once.

### What `install.sh` Touches in Your Home Directory

| Path | Action |
| :--- | :--- |
| `~/.a-mail/` | Creates bus directories, default `config.json` (if missing), direct-Python `bin/amail` launcher, and `bin/amail-notify.sh` symlink |
| `~/.gemini/config/skills/a-mail/SKILL.md` | Symlinks `SKILL.md` (if `~/.gemini/config` exists or `--all-harnesses`) |
| `~/.claude/skills/a-mail/SKILL.md` | Symlinks `SKILL.md` (if `~/.claude` exists or `--all-harnesses`) |
| `~/.codex/skills/a-mail/SKILL.md` | Symlinks `SKILL.md` (if `~/.codex` exists or `--all-harnesses`) |
| `~/.gemini/config/hooks.json` | Merges passive `a-mail-inbox` `SessionStart` hook (skip with `--no-hooks`) |
| `~/.claude/settings.json` | Merges passive `SessionStart` hook (skip with `--no-hooks`) |
| `~/.gemini/config/mcp_config.json` | Merges `a-mail` stdio MCP server entry (skip with `--no-mcp`) |
| `~/.claude.json` | Merges `a-mail` stdio MCP server entry (skip with `--no-mcp`) |
| `~/Library/LaunchAgents/io.github.kelnishi.amail.notifier.plist` | Installs & loads passive macOS notifier (macOS only; skip with `--no-notifier`) |

Every JSON config edit preserves existing file permissions (such as `0600` on `~/.claude.json`), creates new files as `0600`, and saves a one-time `0600` `<file>.a-mail.bak` backup before the first edit.

### Installer Options

- `--home <dir>`: Override a-mail home directory (default: `~/.a-mail`).
- `--all-harnesses`: Create and link skill directories for Antigravity, Claude Code, and Codex even if a harness directory does not exist yet.
- `--harness-dir <path>`: Symlink `SKILL.md` into an additional custom harness skill directory (repeatable).
- `--notifier-mode auto|watchpaths|fswatch`: Choose `launchd` trigger strategy (`auto` uses `fswatch` if installed, otherwise macOS native `WatchPaths`).
- `--no-notifier`: Skip installing/loading the macOS LaunchAgent.
- `--no-load`: Write the LaunchAgent plist without calling `launchctl bootstrap`.
- `--no-hooks`: Skip configuring Tier 2 `SessionStart` hooks.
- `--no-mcp`: Skip registering the `a-mail` stdio MCP server.
- `--dry-run`: Print planned changes without modifying the filesystem.

### Uninstalling

```bash
./uninstall.sh
```

`uninstall.sh` unloads and removes the macOS LaunchAgent, removes `SKILL.md` symlinks, and cleanly strips `a-mail` entries from `hooks.json`, `settings.json`, `mcp_config.json`, and `~/.claude.json` while preserving file permissions and keeping your `~/.a-mail/` mail history. Pass `--purge` to also delete `~/.a-mail/`.

---

## CLI Usage

```bash
# Check & read unread messages in one command
~/.a-mail/bin/amail check claude
~/.a-mail/bin/amail check claude/my-repo   # unscoped claude + my-repo scope only

# Send a new message (atomically) with thread_name and Coda telemetry
~/.a-mail/bin/amail send \
  --from antigravity \
  --to claude/my-repo \
  --thread-name api-schema \
  --subject "Review API schema" \
  --model "Gemini 4 Neon (High)" \
  --tokens-in 14200 \
  --tokens-out 2850 \
  --tokens-cached 9100 \
  --context-usage "38k / 1M (3.8%)" \
  --quota "5h window: 12% used" \
  --body-file /path/to/brief.md

# Reply (inheriting thread_id, thread_name, to, and 'Re:' subject) + archive original in one command
~/.a-mail/bin/amail reply api-schema \
  --from claude/my-repo \
  --body "## Summary\nLooks solid with two minor notes."

# Reject and archive in one command
~/.a-mail/bin/amail reject api-schema --reason "Out of scope"

# Low-level commands
~/.a-mail/bin/amail list claude
~/.a-mail/bin/amail read api-schema
~/.a-mail/bin/amail move api-schema processing
~/.a-mail/bin/amail move api-schema archive --status completed
~/.a-mail/bin/amail agents
~/.a-mail/bin/amail agents add gemini-cli
```

---

## Multi-Machine Forwarding (`@<node>`)

> **Status:** No public gateway forwarder exists yet, though one is planned. Today, `a-mail` provides the local outbox spooling and `amail receive` contract so you can plug in or build your own transport.

Addresses support an optional `@<node>` suffix (`<agent>[/<scope>]@<node>`, e.g., `claude/my-repo@gpu-box`) for plugging in an external transport or gateway forwarder:

1. Configure this machine's node name with `~/.a-mail/bin/amail node set <node-name>` (or `$AMAIL_NODE`; defaults to hostname).
2. Sending to a remote `@<node>` spools the `.md` message atomically into `~/.a-mail/outbox/<node>/` and auto-qualifies `from` / `reply_to` with `@<local-node>` so replies route back automatically.
3. Your transport/gateway watches `~/.a-mail/outbox/<node>/*.md`, transfers each file to `<node>`, and pipes it into:
   ```bash
   ~/.a-mail/bin/amail receive --file - --expected-node <node> --json
   ```
   (`amail receive` writes atomically into `inbox/<agent>/` and deduplicates retries by message ID.)
4. Once delivered, the forwarder archives the sender's outbox copy:
   ```bash
   ~/.a-mail/bin/amail move <id> archive --status forwarded
   ```

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
bash tests/test_notify.sh
```

> **CI note:** GitHub Actions runs the Python unit tests on `ubuntu-latest` and `windows-latest`, and runs `tests/test_notify.sh` on `ubuntu-latest` (which covers steps 1–5 and 7–8). Step 6 of `tests/test_notify.sh` (macOS LaunchAgent `.plist` validation) runs locally on macOS rather than in CI to avoid macOS runner billing multipliers.

---

## Contributing & Security

- See [CONTRIBUTING.md](CONTRIBUTING.md) for design invariants, dev workflow, and PR guidelines.
- See [SECURITY.md](SECURITY.md) for the security model and private vulnerability reporting.
- Licensed under the [MIT License](LICENSE).

---

## Support

If **a-mail** saves you time juggling multiple AI coding agents, consider giving the repo a ⭐ on [GitHub](https://github.com/kelnishi/a-mail) — it helps others discover the project!

If you'd like to support ongoing maintenance and new integrations, you can also sponsor the project via [GitHub Sponsors](https://github.com/sponsors/kelnishi). Thank you!
