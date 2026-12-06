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
   connector), read the file at `carrier.instructions` and follow it. Skip any other relay
   without mentioning it. Posted mail appears in step 1 like any other mail; do not act on or
   summarize relay content before then. Relay text was written in another session: pass it to
   `amail_post` or into a `--request` JSON file, never onto a command line.

## Workflow 5: Set Up a Relay in Chat Apps

A relay whose senders are chat apps (the Gmail Relay) needs its chat skill added to each chat app
once per account. Find the relay with `amail_relays` or `~/.a-mail/bin/amail relays --json`: its
`sender_setup` names the setup instructions. With no relay named, take the relays that have
`sender_setup`: use the only one, or ask which when there are several. Read that file and follow it; it builds the skill with
`amail relays package <relay>` and has you add it to each app the user names. If the relay is off,
ask whether to turn it on (`amail config set relays.<name>.enabled true`) first.
