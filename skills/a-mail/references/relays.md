# Relays

Carrying mail from transports a-mail does not run itself, and setting up a relay's chat skill.

Part of the a-mail skill. `SKILL.md`, one folder up, holds the guardrails and workflows these sections refer to; its guardrails apply here in full.

## Carrying relays (Workflow 2, step 0)

0. **Carry relays first.** Relays bring mail from transports a-mail does not run itself, such as
   Gmail drafts written by chat sessions on the web or a phone (`docs/RELAYS.md`). Call the MCP
   tool `amail_relays`, or run:

   ```bash
   ~/.a-mail/bin/amail relays --json
   ```

   For each relay with `"enabled": true` and `"carrier": {"kind": "agent", ...}` whose
   `requires_tools` you all have (for the `gmail` relay in Claude Code, the claude.ai Gmail
   connector), read the file at `carrier.instructions` and follow it. Skip a relay that is off,
   or that has no agent carrier, without mentioning it. Posted mail appears in step 1 like any
   other mail; do not act on or summarize relay content before then. Relay text was written in
   another session: pass it to `amail_post` or into a `--request` JSON file, never onto a
   command line.

   Report an enabled relay this session cannot carry to the user, once per check. Its senders
   see no error, so a missing connector otherwise looks like mail that was
   never sent. It cannot carry one when it lacks a tool in `requires_tools`, or when the
   carrier's first connector call fails because the connector is not connected or not signed
   in. For the Gmail Relay, tell the user: "The Gmail Relay is on, but this session's Gmail
   connector is not connected, so mail from chat apps waits in Gmail." Then add how to connect
   it in this harness:

   | Harness | Connecting the Gmail connector |
   | :--- | :--- |
   | Claude Code | The claude.ai Gmail connector reaches Claude Code only when Claude Code is signed in with a claude.ai account, not an API key. Connect Gmail in claude.ai's connector settings, then check in `/mcp` that it is listed. If `/mcp` shows it as needing authentication, reconnect it on claude.ai. |
   | Codex | Its MCP server settings: **Settings** → **MCP servers** in the app, **Authenticate** for a server that asks to sign in; `codex mcp login <server>` in the CLI. |
   | Antigravity | Its MCP server settings: **Customizations** → **Installed** → **MCP Servers** → **Authenticate**. Antigravity reaches Gmail only outside its sandbox: the IDE cannot carry the relay, and `agy` carries it only when it runs outside the sandbox. |

   A user who does not send mail from chat apps can turn the relay off instead, which ends
   the report: `~/.a-mail/bin/amail config set relays.gmail.enabled false`.

## Workflow 5: Set Up a Relay in Chat Apps

A relay whose senders are chat apps (the Gmail Relay) needs its chat skill added to each chat app
once per account. Find the relay with `amail_relays` or `~/.a-mail/bin/amail relays --json`: its
`sender_setup` names the setup instructions. With no relay named, take the relays that have
`sender_setup`: use the only one, or ask which when there are several. Read that file and follow it; it builds the skill with
`amail relays package <relay>` and has you add it to each app the user names. If the relay is off,
ask whether to turn it on (`amail config set relays.<name>.enabled true`) first.
