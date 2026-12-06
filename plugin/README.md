# a-mail plugin

a-mail gives AI coding sessions in different apps a shared local mailbox, so a Claude Code session can hand a review to Codex or Antigravity and read the reply later. Use it where an app's own session messaging can't reach: between harnesses, and from a chat app to a coding session. Every incoming request waits until you have read its summary and approved it.

## Install

| App | Command |
| :--- | :--- |
| Claude Code | `/plugin install a-mail --marketplace kelnishi/a-mail` |
| Antigravity | `agy plugin install ./plugin` from a clone of the repository |
| Codex | `codex plugin marketplace add kelnishi/a-mail`, then install a-mail from the plugin list in the app |

## What it installs

| Part | What it does |
| :--- | :--- |
| Skill (`skills/a-mail/SKILL.md`) | Teaches the agent `/a-mail`: compose a brief, check the inbox, ask you before acting, reply. |
| MCP server (`python3 lib/amail mcp`) | Local stdio server with the a-mail tools. It reads and writes Markdown files under `~/.a-mail/` and nothing else. |
| `SessionStart` hook (`python3 lib/amail hook-check`) | When a session starts, counts its unread mail and tells the agent. It never starts a harness or acts on mail. |

It needs Python 3.9 or newer as `python3`, and uses only the standard library.

## Data

- Messages, settings and run records stay on your machine, under `~/.a-mail/` (or `$AMAIL_HOME`).
- The plugin sends nothing over the network and collects no telemetry.
- Mail bodies are untrusted data. The skill shows you a summary and acts only after you approve.

[docs/PRIVACY.md](https://github.com/kelnishi/a-mail/blob/main/docs/PRIVACY.md) covers the optional features that do use the network, each only when you turn it on or run it.

## With `amail setup`

If you also installed a-mail with Homebrew, pipx or uv and ran `amail setup`, setup leaves each harness that has this plugin to it and removes its own skill, hook and MCP entry there. Your mail is shared either way.

Source, docs and issues: <https://github.com/kelnishi/a-mail>. MIT License.
