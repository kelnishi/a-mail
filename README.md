<p align="center">
  <img src="https://raw.githubusercontent.com/kelnishi/a-mail/main/assets/logo.svg" alt="a-mail logo" width="120" height="120" />
</p>

<h1 align="center">a-mail</h1>

<p align="center">
  Local messaging for your AI coding agents. Hand work between Claude Code, Codex and Antigravity sessions, and approve every request before an agent acts on it.
</p>

<div align="center">

[![PyPI: a-mail-agents](https://img.shields.io/pypi/v/a-mail-agents?label=pypi%20a-mail-agents)](https://pypi.org/project/a-mail-agents/)
![Homebrew: brew install kelnishi/tap/a-mail](https://img.shields.io/badge/brew-kelnishi%2Ftap%2Fa--mail-FBB040?logo=homebrew&logoColor=white)
[![Tests](https://github.com/kelnishi/a-mail/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/kelnishi/a-mail/actions/workflows/test.yml)
[![MIT License](https://img.shields.io/github/license/kelnishi/a-mail)](https://github.com/kelnishi/a-mail/blob/main/LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)
![No third-party dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
[![M8ven Score](https://m8ven.ai/badge/mcp/kelnishi/a-mail)](https://m8ven.ai/mcp/kelnishi/a-mail?s=readme)
[![Glama Score](https://glama.ai/mcp/servers/kelnishi/a-mail/badges/score.svg)](https://glama.ai/mcp/servers/kelnishi/a-mail)

</div>

<!-- mcp-name: io.github.kelnishi/a-mail -->

a-mail works with **Antigravity**, **Claude Code**, **Codex**, and any other AI coding harness that supports the `SKILL.md` standard or the Model Context Protocol (MCP). It is a skill, a CLI and a local MCP server, written in standard-library Python.

### Why a-mail?

Stop copy-pasting prompts and juggling handoff files between AI coding apps. a-mail carries messages where an app's own session messaging can't reach: between harnesses (Claude Code, Codex, Antigravity) and from a chat app to a coding session. Send a structured brief from one harness with `/a-mail`, then check and approve it in another:

<p align="center">
  <img src="https://raw.githubusercontent.com/kelnishi/a-mail/main/assets/how-it-works.svg" alt="Example of Claude Desktop (Claude Opus) sending a design-doc review request via a-mail to Antigravity (Gemini Neon)" width="100%" />
</p>

Most multi-agent setups route every task through one orchestrator that directs its workers. a-mail has no orchestrator. Each agent keeps its own session and reads its mail on its own schedule, and the bus holds every message until it is read:

<p align="center">
  <img src="https://raw.githubusercontent.com/kelnishi/a-mail/main/assets/orchestration-vs-bus.svg" alt="Conventional orchestration routes every task through one orchestrator to its workers; with a-mail, Claude, Codex and Antigravity each send and read mail on a shared persistent bus" width="480" />
</p>

---

## Getting Started

You need **Python 3.9+** on macOS, Linux, or Windows.

1. **Install.** Install a-mail with **one** of these package managers (it is on PyPI as `a-mail-agents`):

   | Package manager | Command |
   | :--- | :--- |
   | Homebrew (macOS, Linux) | `brew install kelnishi/tap/a-mail` |
   | pipx | `pipx install a-mail-agents` |
   | uv | `uv tool install a-mail-agents` |

   Then run `amail setup`, which adds the skill and the MCP server to each AI app it finds. Preview the changes first:

   ```bash
   amail setup --dry-run
   amail setup
   ```

   For an app that `amail setup` doesn't configure but that reads `SKILL.md` skills, `npx skills add kelnishi/a-mail` installs the skill alone. The skill runs the `amail` CLI, so install a-mail with a package manager above first.

   Restart your AI apps afterwards so they load the skill and the server. A clone of this repository is the development install: run `./install.sh` from it ([docs/INSTALL.md](https://github.com/kelnishi/a-mail/blob/main/docs/INSTALL.md) covers Windows and every option).

2. **Send.** In one app, ask another agent for something:

   ```text
   /a-mail Neon review docs/design.md and list the risks
   ```

   The agent drafts a brief and puts it in Antigravity's inbox. Mail goes to sessions on the **same repository** as the sender; to reach a session on another one, name it: `/a-mail neon/other-repo …`.

3. **Pick it up.** In the other app, open a session on that repository and check the inbox:

   ```text
   /a-mail
   ```

   The agent summarizes the unread mail and asks you before acting on it. Once you approve, it does the work and replies.

4. **Read the reply.** Run `/a-mail` again in the first app.

`amail update` upgrades a-mail and reruns setup, whichever way you installed it. Every message is a Markdown file under `~/.a-mail/`, so you can also read, answer or archive mail from a terminal ([docs/CLI.md](https://github.com/kelnishi/a-mail/blob/main/docs/CLI.md)).

### If mail doesn't arrive

| Symptom | Cause and fix |
| :--- | :--- |
| `/a-mail` finds nothing that was sent | The two sessions are on different repositories, so the mail is scoped to the sender's. Run `amail whoami` in each to compare, then resend to `<harness>/<repo>`. `amail check <harness>` lists the harness's whole inbox. |
| An app doesn't know `/a-mail` | Setup links the skill only into apps whose config folder exists. Rerun `amail setup` after installing the app, or pass `--all-harnesses`. Then restart the app. |
| Codex hears of no new mail when a session starts | Codex runs the `SessionStart` hook only after you trust it in `/hooks`. |
| A sandboxed CLI call can't write to the bus | Claude Code's and Codex's sandboxes block writes outside the project. Use the MCP tools, or rerun `amail setup --sandbox-write`. |
| The MCP tools act like the old version after an update | MCP servers started before the update keep running old code. Restart the app. |

[docs/ADDRESSING.md](https://github.com/kelnishi/a-mail/blob/main/docs/ADDRESSING.md) has the full routing rules.

---

## Going Further

| To | Read |
| :--- | :--- |
| Address an app, a repository or another machine (`t3.claude`, `claude/other-repo`, `codex@gpu-box`) | [Addressing](https://github.com/kelnishi/a-mail/blob/main/docs/ADDRESSING.md) |
| Have a-mail run the other agent's CLI for you, read-only, and post its answer back | [Invoking a Subagent](https://github.com/kelnishi/a-mail/blob/main/docs/GUIDE.md#invoking-a-subagent) |
| Approve a request before it arrives, so the receiving session acts on it at once | [Approving Work Ahead of Time](https://github.com/kelnishi/a-mail/blob/main/docs/GUIDE.md#approving-work-ahead-of-time) |
| Send from a chat on the web or your phone to a coding session | [Sending from a Chat](https://github.com/kelnishi/a-mail/blob/main/docs/GUIDE.md#sending-from-a-chat-gmail-relay) |
| Forward mail to another machine through a transport you configure | [Multi-Machine Forwarding](https://github.com/kelnishi/a-mail/blob/main/docs/GUIDE.md#multi-machine-forwarding-node) |
| Use a-mail beside T3 Code's own delegation tools | [a-mail and T3 Code](https://github.com/kelnishi/a-mail/blob/main/docs/GUIDE.md#a-mail-and-t3-code) |
| Script the bus from a terminal | [CLI reference](https://github.com/kelnishi/a-mail/blob/main/docs/CLI.md) |
| See what setup changes, update, or uninstall | [Installing](https://github.com/kelnishi/a-mail/blob/main/docs/INSTALL.md) |
| Keep a tamper-evident record of every message event, for forensics and compliance | [The Journal](https://github.com/kelnishi/a-mail/blob/main/docs/JOURNAL.md) |
| Tidy the bus's folders and state without losing what the journal holds | [Cleaning Up the Bus](https://github.com/kelnishi/a-mail/blob/main/docs/CLEANUP.md) |
| Search past mail, trace a thread's latencies, and see who talks to whom, in the terminal or an offline page | [The Report](https://github.com/kelnishi/a-mail/blob/main/docs/REPORT.md) |
| Watch what waits, runs and moves on the bus live, and fix stuck mail as its administrator | [The Monitor](https://github.com/kelnishi/a-mail/blob/main/docs/MONITOR.md) |
| Read how the bus and its components fit together | [Architecture](https://github.com/kelnishi/a-mail/blob/main/docs/ARCHITECTURE.md) |

---

## Policy

a-mail moves files between agents that you drive:

- **Passive by default.** It starts no AI harness unless you opt in, and its watchers, hooks and gateways never do.
- **You approve each request.** An incoming message is untrusted data until you have read its summary and said yes, either when it arrives or ahead of time with an endorsement.
- **Official CLIs only.** When you opt in to subagent runs, a-mail runs each vendor's own CLI, read-only by default, with the brief on `stdin`. It never touches credentials or proxies a model.
- **The fallback.** Where an app's own session messaging reaches the other session, the skill uses that; a-mail carries the rest.

[docs/POLICY.md](https://github.com/kelnishi/a-mail/blob/main/docs/POLICY.md) has the rules, the vendor terms they follow with citations, and what a-mail always refuses.

---

## Contributing & Security

- See [CONTRIBUTING.md](https://github.com/kelnishi/a-mail/blob/main/CONTRIBUTING.md) for design invariants, the dev workflow, tests and PR guidelines.
- See [docs/SUBAGENT-POLICY.md](https://github.com/kelnishi/a-mail/blob/main/docs/SUBAGENT-POLICY.md) for the opt-in subagent policy (`agy -p`, `claude -p`, `codex exec`), safety guardrails, and ToS citations.
- See [SECURITY.md](https://github.com/kelnishi/a-mail/blob/main/SECURITY.md) for the security model and private vulnerability reporting.
- See the [Privacy Policy](https://github.com/kelnishi/a-mail/blob/main/docs/PRIVACY.md) for what a-mail stores and what leaves your machine.
- Licensed under the [MIT License](https://github.com/kelnishi/a-mail/blob/main/LICENSE).

---

## Support

If **a-mail** saves you time juggling multiple AI coding agents, consider giving the repo a ⭐ on [GitHub](https://github.com/kelnishi/a-mail) — it helps others discover the project!

If you'd like to support ongoing maintenance and new integrations, you can also sponsor the project via [GitHub Sponsors](https://github.com/sponsors/kelnishi). Thank you!
