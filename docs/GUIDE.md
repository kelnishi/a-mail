# Using a-mail

What a-mail does beyond a single send and reply. [Getting Started](../README.md#getting-started) covers the first message.

## Invoking a Subagent

When you would rather not open the other app, a-mail can run that agent's official CLI for you and post its answer back as a reply. It is off until you turn it on, and runs are read-only:

```bash
~/.a-mail/bin/amail config set subagent.enabled true

~/.a-mail/bin/amail send --to neon --subject "Review auth diff" --body "Inspect /abs/path/auth.py" --invoke
```

Add `--background` to return at once, then `~/.a-mail/bin/amail wait <thread>` for the reply. [Subagent Runs](CLI.md#subagent-runs) covers the rest, and [Policy](POLICY.md#policy) explains what a-mail will and will not do with your subscriptions.

## Approving Work Ahead of Time

A request normally waits until you open the receiving session and approve it. When you already know a request is coming, approve it in advance instead. Tell the session that will do the work to expect it:

> Be ready: Claude in my-repo will ask you to run the test suite once its fix lands. Go ahead when it does.

or `/a-mail expect claude/my-repo run the test suite and report failures`. The session shows you who, what, how many and until when (one request for two hours unless you say otherwise), and once you agree it mints that many single-use tickets, waits, and acts on a matching request the moment it arrives. Ask any session "Are you waiting on any mail?" (or "Is there any outstanding mail?") to see what it expects, the subagent runs it started, and the requests it sent that still await a reply (`amail pending`); tell it to stop waiting to end one. Behind the scenes:

```bash
~/.a-mail/bin/amail expect --for claude/my-repo --words "Run the test suite and report failures" --tickets 2 --expires 2h
~/.a-mail/bin/amail claim --timeout 7200      # the minter waits for any of its endorsements (in a background task)
~/.a-mail/bin/amail send --ticket <endorsement-id> --subject "Run tests" --body "..."   # from a Claude session in my-repo
```

Each endorsement expires (at most 7 days), and `amail expect --revoke <id>` ends it at once. When you can't say how many requests to expect (a reviewer session, say), make it standing instead of counted: it covers any number until it expires, and the session asks you before then whether to extend it. Add `--spend-codes` when only a session you choose should spend it: you get a single-use code per ticket to hand to that session. To make every mint take a deliberate step, set a mint PIN in your own terminal (`amail expect --set-mint-pin`); sessions then mint only with the PIN you type in chat. The asking session shows you the endorsement and spends a ticket only with your yes. [docs/ENDORSEMENTS.md](ENDORSEMENTS.md) has the rules and their limits.

## Sending from a Chat (Gmail Relay)

A chat on the web or your phone cannot reach this machine, so the Gmail Relay passes its message through your own Gmail drafts. Ask Claude or Gemini to "send this to my Claude Code": the chat saves a draft, and the next time a code session with the Gmail connector checks mail, it files the draft into a-mail and deletes it.

- Both ends use each app's official Gmail connector. a-mail stores no Google credentials and never connects to Google itself.
- Drafts are never sent. Chat sessions send to code sessions, never the reverse.
- The relay is on by default; `install.sh` asks, and `amail config set relays.gmail.enabled false` turns it off.
- Run `/a-mail setup gmail` in your coding agent once. It adds the [`a-mail-relay`](../relays/gmail/a-mail-relay/SKILL.md) skill to each chat app you use, so the chat knows the addresses and the draft format.
- ChatGPT runs the skill only in Work mode, so send from a Work-mode chat there; an ordinary ChatGPT chat stalls without loading it.
- In Gemini, send from a chat using Neon; Hydrogen does not follow the skill.
- When chat mail never arrives, check that the code session carrying the relay has its Gmail connector connected and signed in. That session reports a missing connector when it checks mail (`/a-mail`), and says how to connect it.
- Antigravity reaches Gmail only outside its sandbox: the IDE cannot carry the relay, and the `agy` CLI carries it only when it runs outside the sandbox. When Antigravity can't, a Claude Code or Codex session with the Gmail connector carries it on its next check.

[relays/gmail/README.md](../relays/gmail/README.md) has the draft format, the carrier's steps and the adapter. The Gmail Relay is a relay module: [docs/RELAYS.md](RELAYS.md) describes the pattern, so you can add relays of your own in `~/.a-mail/relays/`.

## Multi-Machine Forwarding (`@<node>`)

> **Status:** No public gateway forwarder exists. `a-mail` provides the local outbox spool and the `amail receive` contract ([`docs/RECEIVE-CONTRACT.md`](RECEIVE-CONTRACT.md)), so you can plug in or build your own transport.

Addresses support an optional `@<node>` suffix (`<agent>[/<scope>]@<node>`, e.g., `claude/my-repo@gpu-box`) for plugging in an external transport or gateway forwarder:

1. Configure this machine's node name with `~/.a-mail/bin/amail node set <node-name>` (or `$AMAIL_NODE`; defaults to hostname).
2. Sending to a remote `@<node>` spools the `.md` message atomically into `~/.a-mail/outbox/<node>/` and auto-qualifies `from` / `reply_to` with `@<local-node>` so replies route back automatically.
3. Your transport/gateway watches `~/.a-mail/outbox/<node>/*.md`, transfers each file to `<node>`, and pipes it into:
   ```bash
   ~/.a-mail/bin/amail receive --file - --via gateway:<sending-node> --expected-node <node> --expected-from-node <sending-node> --json
   ```
   (`amail receive` writes atomically into `inbox/<agent>/` and deduplicates retries by message ID. `--via` is required: it records the origin, and `invoke` never runs mail that has one. `--expected-from-node` refuses a message whose `from` names a machine other than the authenticated sender. On Windows, start `python <checkout>\bin\amail` rather than the `amail` script or its `.cmd` shim; see the contract.)
4. Once delivered, the forwarder archives the sender's outbox copy:
   ```bash
   ~/.a-mail/bin/amail move <id> archive --status forwarded
   ```
5. Optionally, the transport answers ticket lookups, so a session can spend a ticket another node's session minted ([`docs/ENDORSEMENTS.md`](ENDORSEMENTS.md#between-nodes)).

One transport at a time carries a bus's outbox: it takes the transport lease (`amail transport take`), passes the lease token on `list` and `move`, and yields when the owner's `transport.order` ranks another above it. The contract has the negotiation and the settings. [`transports/ssh/`](../transports/ssh/README.md) is a reference implementation over SSH; nothing installs or starts it.

## a-mail and T3 Code

[T3 Code](https://github.com/pingdotgg/t3code) runs Claude, Codex, Antigravity, and other agents side by side, and has its own tools for agents it manages (`delegate_task`, `t3_thread_send`). a-mail works alongside them:

- **Addressing.** a-mail recognizes T3 Code sessions (from the `T3CODE_*` variables, or `AMAIL_UI=t3` set by `install.sh`) and addresses them as `t3.<harness>[/<scope>]`. Mail to `t3.claude/my-repo` reaches the T3 Code session, not a Claude Code terminal on the same repository.
- **Setup.** If T3 Code is installed (`~/.t3/userdata/` exists), `install.sh` adds `amail mcp` to T3 Code's `mcpServers`, and T3 Code agent sessions pick it up when they next start.
- **Which to use.** Use `delegate_task` when T3 Code should start and track a child thread in its own UI. Use a-mail when the other side lives outside T3 Code (Claude Desktop, the Antigravity IDE, the Codex app, a terminal, another machine), or when a person should carry the handoff.

**The UI escape hatch.** An a-mail thread is a set of Markdown files under `~/.a-mail/`, not a record in one app's database. Any app, or a person with a text editor, can read and answer it. A T3 Code session can hand a review to an Antigravity IDE window; a person can take a failed background run out of the inbox and finish it in whatever app they like; and moving between apps loses nothing. This is also why a subagent run that fails or is stopped puts its message back in the inbox instead of dropping it.

**Shared conventions.** a-mail's asynchronous calls follow the same rules as T3 Code's orchestration tools, so an agent that knows one knows the other:

| T3 Code | a-mail |
| :--- | :--- |
| `delegate_task` returns while the child works; waits are bounded | `amail_invoke` / `amail_send(invoke=true)` start the run in the background and return at once; `mode: "wait"` waits at most `timeout_ms` (≤ 45 s) |
| `t3_thread_wait`: 30 s default, 45 s maximum, returns `next` | `amail_wait`: 30 s default, 45 s maximum, returns `next` |
| `clientRequestId` makes a retried send safe | `request_id` (`--request-id` on the CLI) makes a retried send safe |
| A message to a thread arrives as ordinary user input | A message body stays fenced as untrusted data, and an agent asks a person before acting on mail it did not send (Workflow 2) |
