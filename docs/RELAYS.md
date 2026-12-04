# Relays

a-mail moves files on one machine. A **relay** carries mail between that bus and a transport a-mail does not run itself: Gmail drafts written by chat sessions, a fleet network between machines, a partner's gateway. Each relay is a module in its own directory, so a user can add one without changing a-mail, and every relay passes through the same core rules. The [Gmail Relay](../relays/gmail/README.md) is the reference module.

## Layout

| Path | Required | Purpose |
| :--- | :--- | :--- |
| `relay.json` | Yes | The manifest: what the relay is, which nodes it owns, how it is carried. |
| adapter (e.g. `adapter.py`) | No | An executable that turns the transport's input into one a-mail message. A relay whose transport already carries complete a-mail messages needs none. |
| carrier instructions (e.g. `CARRIER.md`) | For agent carriers | The steps an agent follows to move mail from the transport into `amail post`. |
| sender skill (e.g. `a-mail-relay/SKILL.md`) | No | A skill for whatever writes into the transport, such as a chat app. Its folder is named after the skill, as chat apps require. |
| setup instructions (e.g. `SETUP.md`) | With a sender skill | The steps an agent follows, on `/a-mail setup <relay>`, to add the sender skill to the user's apps. |
| `README.md` | No | The relay's own design note. |

Built-in relays live in the repository's `relays/`; a user's live in `~/.a-mail/relays/<name>/`. A user relay may not take a built-in relay's name, and no relay may claim this machine's own node. `amail relays` (MCP `amail_relays`) lists both, with any manifest it skipped and why.

## Manifest

```json
{
  "name": "gmail",
  "display_name": "Gmail Relay",
  "summary": "Chat sessions on the web or a phone send to code sessions through the user's Gmail drafts.",
  "via": "gmail",
  "nodes": ["cloud"],
  "direction": "inbound",
  "default_enabled": true,
  "install_prompt": ["Lines install.sh shows before asking whether to keep the relay on."],
  "adapter": {"command": ["{python}", "adapter.py"]},
  "carrier": {"kind": "agent", "instructions": "CARRIER.md", "requires_tools": ["list_drafts"]},
  "sender": {"skill": "a-mail-relay/SKILL.md", "setup": "SETUP.md"}
}
```

| Field | Meaning |
| :--- | :--- |
| `name` | Equals the directory name: `a-z`, `0-9`, `_` or `-`, up to 32 characters. `amail post --via <name>` selects it. |
| `display_name`, `summary` | Shown by `amail relays`, `amail config` and `install.sh`. |
| `via` | The provenance label recorded for every message the relay delivers (default: `name`). |
| `nodes` | The nodes the relay's senders live on. A message posted through the relay must come `from` one of them, and no machine may take these names (`amail node set`). |
| `direction` | `inbound` (mail arrives through the relay), `outbound`, or `both`. A node owned by an `inbound` relay cannot receive mail: `send` and `reply` to it are refused. |
| `default_enabled` | Whether a built-in relay is on before the user chooses. The user's choice is `relays.<name>.enabled`. A user relay is off until the user sets that key to `true`, because every agent that checks mail follows an enabled relay's carrier instructions. |
| `install_prompt` | The explanation `install.sh` shows before asking. |
| `adapter.command` | The adapter's argv. `{python}` becomes the Python running a-mail; a part naming a file in the relay's directory becomes its absolute path; any other part, such as a program on `PATH`, passes as written. No part may be an absolute path, start with `~` or contain `..`. Runs with the relay's directory as its working directory. |
| `carrier.kind` | `agent`: an agent session carries the relay by following `carrier.instructions` when it checks mail, if it has every tool in `requires_tools`. `process`: a program the relay provides carries it. |
| `sender.skill` | The sending side's skill. `amail relays package <name>` builds it into `~/.a-mail/chat-skills/<skill>.zip` and `~/.a-mail/chat-skills/<skill>/`, from the installed copy. |
| `sender.setup` | Agent instructions for adding that skill to the user's apps, run by `/a-mail setup <name>`. They state the goal and the limits; the agent supplies each app's current steps. |

Paths in the manifest must name files inside the relay's directory. Reading a manifest runs no code: `amail relays`, `amail config` and the MCP server only read JSON.

## Adapter contract

A carrier posts one message with the MCP tool `amail_post` (`via`, `params`, `body`, `attachments`), or with `amail post --via <name> --request <json-file>`, whose file holds the same `params`, `body` and `attachments`. Both keep the transport's text off the command line: text written in another session must never reach a shell. `amail post --via <name> [--param NAME=VALUE]... [--attachment NAME=PATH]... --file <path|->` serves trusted input, such as tests and process carriers.

`post` runs the relay's adapter with one JSON request on stdin:

```json
{
  "relay": "gmail",
  "params": {"subject": "claude/a-mail Review the parser change"},
  "body": "<the --file input, as text>",
  "attachments": [{"name": "brief.md", "path": "/absolute/path/to/brief.md"}],
  "max_bytes": 65536
}
```

| Exit | Meaning |
| :--- | :--- |
| `0` | stdout holds one a-mail message (frontmatter and body), at most `max_bytes`. |
| `1` | The input is rejected; the last line of stderr says why, and `amail post` reports it. |
| `3` | A temporary failure; the carrier keeps the source and retries. |
| `4` | Too large. |

The adapter has 30 seconds. Without an adapter, the `--file` input is the message itself.

## What the core enforces

A relay cannot weaken these, whatever its adapter writes:

- **Sender:** `from` is on one of the relay's `nodes`.
- **Recipient:** `to` is a canonical local address, `[<ui>.]<harness>[/<scope>]`, with no `@<node>` and no alias, and its harness is registered. A `reply_to`, which replies follow, is on one of the relay's nodes.
- **Message:** an `id` of 1-128 letters, digits, `.`, `_` or `-` starting with a letter or digit; UTF-8; at most 64 KiB after assembly.
- **Threading:** `created_at`, `thread_id` and `thread_name` (from the subject) are added when absent, so relay mail threads like any other mail.
- **Once only:** an exclusive `state/posting/<id>` claim and the bus-wide `id` check file a message once, however many carriers post it. An `id` that already belongs to a message with other provenance is rejected, not treated as a duplicate.
- **Provenance:** every message's `via` is recorded, under a lock and before the message is written, so `amail invoke` refuses it and the receiving session asks the user before acting on it.
- **Node:** no relay may own this machine's node, so a relay cannot deliver mail from a local sender.
- **Off means off:** a relay with `relays.<name>.enabled` false refuses to post.

## Outbound relays

`direction: outbound` and `both` reserve the shape for relays that carry mail out of the bus, such as a fleet relay draining `outbox/<node>/`. The outbound half of the contract is defined with the first relay that needs it.
