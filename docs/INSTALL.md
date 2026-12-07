# Installing, updating and uninstalling

What `amail setup` changes on your machine, and how to update or remove a-mail. [Install](../README.md#install) has the install commands.

## Requirements

- **Python 3.9+** (standard library only — zero third-party runtime dependencies)
- **macOS, Linux, or Windows**:
  - **CLI (`bin/amail`)**, **stdio MCP server (`amail mcp`)**, **`amail receive`**, and **`SKILL.md`** work across **macOS, Linux, and Windows** (default bus at `~/.a-mail/`, i.e. `%USERPROFILE%\.a-mail\` on Windows; leading UTF-8 BOMs written by PowerShell/Windows editors are stripped automatically).
  - **`install.sh`**, its Tier 2 `SessionStart` hooks and MCP registration work on **macOS and Linux**, and on **Windows from Git Bash** (see [Installing on Windows](#installing-on-windows)).
  - Passive desktop notifications (`launchd` `WatchPaths` / `osascript`) are **macOS-only** and harmlessly skipped/absent on Linux and Windows.

## Installation Details

`amail setup` does the installing; `./install.sh` finds Python 3.9 or newer and runs it from the checkout with the same options. Harnesses reach a-mail only through `~/.a-mail/` (apart from the MCP entries on Windows, [below](#installing-on-windows)), so an upgrade leaves every harness working:

- `~/.a-mail/bin/amail` is a launcher. For a package it runs the package's own `amail` command (a Homebrew path through its `opt` link), which keeps working when the package's environment moves to a newer Python; for a checkout it runs `bin/amail` with the Python that ran setup.
- Hooks and MCP entries run that launcher.
- Each harness's skill links to `~/.a-mail/share/SKILL.md`, and the notifier runs from `~/.a-mail/bin/amail-notify.sh`. For a package both are copies, which setup refreshes. For a checkout both are links into it (copies on Windows), so `git pull` updates the skill and notifier with the CLI.
- A checkout install runs from the checkout: after moving or deleting it, run `./install.sh` from its new place (or install a package).
- `~/.a-mail/state/install.json` records the version, where a-mail was installed from (`git`, `pip`, `pipx`, `uv`, `brew`, `archive` for an unpacked release, or `plugin` for a coding app's plugin, whose copy writes the record itself since no setup runs) and the options given. `amail setup --from-record` repeats those options without asking; `amail update` runs it after each upgrade.

A second run of `amail setup` changes nothing and reports each step as `[ok]`.

### Installing on Windows

Run the same installer from **Git Bash** (it comes with Git for Windows); PowerShell and `cmd.exe` cannot run it. On Windows it:

- finds Python through the `py` launcher or `python` when there is no `python3`, and needs 3.9 or newer;
- writes two launchers in `~/.a-mail/bin/`: `amail` for Git Bash and `amail.cmd` for `cmd.exe` and PowerShell, so the `SessionStart` hook runs whichever shell the harness uses;
- registers the MCP server as a program, since a Windows harness starts a program and not a shell script: Python with the CLI script (`python …/bin/amail mcp`) for a checkout, and the package's `amail.exe` for an installed package;
- links each harness's `SKILL.md` to `~/.a-mail/share/SKILL.md` with a native symbolic link where Windows allows one (Developer Mode on, or an administrator shell), and otherwise copies it; `amail update` refreshes a copy when it reruns setup. `uninstall.sh` removes a copy as it does a link.

The notifier is macOS-only and is skipped. If Git converted line endings on checkout (`core.autocrlf`), `.gitattributes` keeps the scripts in LF so bash can run them; on a checkout made before that, run `git rm --cached -r . && git reset --hard` once.

### What Setup Touches in Your Home Directory

| Path | Action |
| :--- | :--- |
| `~/.a-mail/` | Creates bus directories, default `config.json` (if missing), the direct-Python `bin/amail` launcher, a copy of the notifier (`bin/amail-notify.sh`), a copy of the skill (`share/SKILL.md`) and the setup record (`state/install.json`) |
| `~/.gemini/config/skills/a-mail/SKILL.md` | Links to `~/.a-mail/share/SKILL.md` (if `~/.gemini/config` exists or `--all-harnesses`) |
| `~/.claude/skills/a-mail/SKILL.md` | Links to `~/.a-mail/share/SKILL.md` (if `~/.claude` exists or `--all-harnesses`) |
| `~/.codex/skills/a-mail/SKILL.md` | Links to `~/.a-mail/share/SKILL.md` (if `~/.codex` exists or `--all-harnesses`) |
| `~/.gemini/config/hooks.json` | Merges passive `a-mail-inbox` `SessionStart` hook (skip with `--no-hooks`) |
| `~/.claude/settings.json` | Merges passive `SessionStart` hook (skip with `--no-hooks`) |
| `~/.gemini/config/mcp_config.json` | Merges `a-mail` stdio MCP server entry (skip with `--no-mcp`) |
| `~/.claude.json` | Merges `a-mail` stdio MCP server entry (skip with `--no-mcp`) |
| `~/.claude/settings.json` | Only with `--sandbox-write`: adds `~/.a-mail` to `sandbox.filesystem.allowWrite`, so Claude Code's Bash sandbox lets CLI calls write to the bus |
| `~/.codex/config.toml` (or `$CODEX_HOME/`) | If `~/.codex` exists or `--all-harnesses`: one marked `a-mail` block at the end of the file with the `a-mail` MCP server (skip with `--no-mcp`), a `SessionStart` hook (skip with `--no-hooks`) and, with `--sandbox-write`, the a-mail home in `sandbox_workspace_write.writable_roots`. Codex runs the hook only after you trust it in `/hooks`. A part you configured yourself outside the block is skipped |
| `~/.t3/userdata/settings.json` (or `$T3CODE_HOME/userdata/`) | Only if that folder exists: merges an `a-mail` MCP server entry with `AMAIL_UI=t3` for T3 Code agent sessions (skip with `--no-mcp`) |
| `~/Library/LaunchAgents/io.github.kelnishi.amail.notifier.plist` | Installs & loads passive macOS notifier (macOS only; skip with `--no-notifier`) |

Every config edit preserves existing file permissions (such as `0600` on `~/.claude.json`), creates new files as `0600`, and saves a one-time `0600` `<file>.a-mail.bak` backup before the first edit. In Codex's TOML config, a-mail rewrites or removes only its own block, between `# >>> a-mail` and `# <<< a-mail`, and leaves the rest of the file byte for byte; with Python 3.11 or later it checks that the result parses before writing.

### Installer Options

`./install.sh` and `amail setup` take the same options.

- `--home <dir>`: Override a-mail home directory (default: `~/.a-mail`).
- `--all-harnesses`: Create and link skill directories for Antigravity, Claude Code, and Codex even if a harness directory does not exist yet.
- `--harness-dir <path>`: Link `SKILL.md` into an additional custom harness skill directory (repeatable).
- `--notifier-mode auto|watchpaths|fswatch`: Choose `launchd` trigger strategy (`auto` uses `fswatch` if installed, otherwise macOS native `WatchPaths`).
- `--no-notifier`: Skip installing/loading the macOS LaunchAgent.
- `--no-load`: Write the LaunchAgent plist without calling `launchctl bootstrap`.
- `--no-hooks`: Skip configuring Tier 2 `SessionStart` hooks.
- `--no-mcp`: Skip registering the `a-mail` stdio MCP server.
- `--sandbox-write`: Let Claude Code's and Codex's sandboxes write to the a-mail home. Without it, sandboxed CLI calls that write to the bus (`check`'s housekeeping, `claim`, `send`, a background `wait`) are refused; the MCP tools are unaffected. With it, any sandboxed command can write mail on the bus.
- `--enable-relay <name>` / `--disable-relay <name>`: Turn a built-in relay on or off without being asked (repeatable). Without either, an interactive setup asks once per relay and a non-interactive one keeps the relay's default; a choice already in `config.json` is kept.
- `--dry-run`: Print planned changes without modifying the filesystem.
- `--from-record` (`amail setup` only): Repeat the options recorded in `~/.a-mail/state/install.json`, without asking. Relay settings stay as `config.json` has them.

### Antigravity Permissions and Sandbox

Antigravity asks before each MCP tool call and runs terminal commands in a sandbox, so a session there needs two approvals the other harnesses do not: one rule for the a-mail MCP tools, and an approval for the background `amail claim` wait.

**MCP tools.** One rule, `mcp(a-mail/*)`, allows every a-mail tool; `a-mail` is the server name setup registers.

| Antigravity | Where the rule goes |
| :--- | :--- |
| App | **Settings** → **General** → **Global Permissions** in Antigravity's public docs; **Settings** → **Permission Grants** (global or per project) in the Antigravity 2.0 app, whose command rules sit under **Command Allowlist** / **Denylist** |
| `agy` CLI | `permissions` in `~/.gemini/antigravity-cli/settings.json` |

```json
{
  "permissions": {
    "allow": ["mcp(a-mail/*)"],
    "ask": ["mcp(a-mail/amail_invoke)", "mcp(a-mail/amail_endorse)"]
  }
}
```

The `ask` line is optional. Antigravity applies deny over ask, and ask over allow, so an `ask` rule keeps one tool behind a prompt while the allow rule covers the rest. `amail_invoke` runs another harness and `amail_endorse` approves work ahead of time, which makes them the two worth a prompt.

The same order means a broad ask rule wins over the a-mail allow: with `"ask": ["mcp(*)"]` in either settings file, every a-mail tool call keeps prompting. Narrow that rule, or remove it, for the allow to take effect.

**The claim wait.** A session that expects work (`/a-mail expect`) waits for it with a background `amail claim`. Antigravity's sandbox lets commands write only to project folders, temporary directories and build caches, so it blocks every write to `~/.a-mail`. It also refuses a launcher whose Python interpreter lives outside the system and workspace paths, which covers a-mail installed as a uv tool or with pipx. The skill therefore has the session start that wait outside the sandbox on the first try, always as `~/.a-mail/bin/amail claim --timeout 7200 --json` (a background `amail wait` starts the same way).

A command outside the sandbox pauses for your approval unless a `command` allow rule covers it; the `mcp(a-mail/*)` rule does not. The rule for the claim wait is `command(~/.a-mail/bin/amail claim)`. You do not have to write it by hand: the approval prompt in both the app and `agy` offers to always allow commands that start the same way, and saves that rule.

### Updating

`amail update` upgrades a-mail through whatever installed it, then runs the new version's `amail setup --from-record`, so a release that needs a new hook or config block gets it without another install step:

| Installed with | `amail update` runs |
| :--- | :--- |
| Homebrew | `brew upgrade a-mail` |
| pipx | `pipx upgrade a-mail-agents` |
| uv | `uv tool upgrade a-mail-agents` |
| pip, in a virtual environment | `<that environment's python> -m pip install --upgrade a-mail-agents` |
| A git checkout | `git pull --ff-only origin main`, only when the checkout is on `main` with no uncommitted changes |

It refuses, and says why, for a checkout on another branch or with local changes, for an unpacked release, for pip outside a virtual environment, and when the tool isn't on `PATH`. Afterwards it reports the old and new versions and, on macOS and Linux, lists any a-mail MCP servers that started before the upgrade: they run the old code until their harness restarts them.

```bash
amail update --check     # the installed and latest versions; changes nothing (--json for scripts)
amail update --dry-run   # the upgrade and setup commands, without running them
amail update             # upgrade, then rerun setup
```

`--check` compares the installed code's version with the latest release on PyPI (which the Homebrew tap follows within a day), or with `VERSION` on `origin/main` after a fetch for a checkout, and says when `amail update` would refuse.

### Uninstalling

```bash
./uninstall.sh          # from a checkout
amail uninstall         # the same, from the CLI
```

Uninstalling unloads and removes the macOS LaunchAgent, removes the harness skill links (and the custom `--harness-dir` links the setup record names), and strips `a-mail` entries from `hooks.json`, `settings.json`, `mcp_config.json`, `~/.claude.json`, Codex's `config.toml` and T3 Code's `settings.json`, preserving file permissions. In `~/.a-mail/` it removes the launcher (`bin/amail`, and `bin/amail.cmd` on Windows), the notifier, `share/SKILL.md` and the setup record, after which `~/.a-mail/bin/amail` is gone; your mail and `config.json` stay. Pass `--purge` to also delete `~/.a-mail/`; it refuses a folder without an `inbox/` beside `config.json` or `state/`, and when `~/.a-mail` is a link it removes only the link.
