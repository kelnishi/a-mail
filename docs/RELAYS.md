# Relays

a-mail moves files on one machine. A **relay** carries mail between that bus and a transport a-mail does not run itself: Gmail drafts written by chat sessions, a fleet network between machines, a partner's gateway. Each relay is a module in its own directory, so a user can add one without changing a-mail, and every relay passes through the same core rules. The [Gmail Relay](../relays/gmail/README.md) is the reference module.

## Layout

| Path | Required | Purpose |
| :--- | :--- | :--- |
| `relay.json` | Yes | The manifest: what the relay is, which nodes it owns, how it is carried. |
| adapter (e.g. `adapter.py`) | No | An executable that turns the transport's input into one a-mail message. A relay whose transport already carries complete a-mail messages needs none. |
| carrier instructions (e.g. `CARRIER.md`) | For agent carriers | The steps an agent follows to move mail from the transport into `amail post`. |
| sender skill (e.g. `sender/SKILL.md`) | No | Instructions for whatever writes into the transport, such as a chat app. |
| `README.md` | No | The relay's own design note. |

Built-in relays live in the repository's `relays/`; a user's live in `~/.a-mail/relays/<name>/`. A user relay may not take a built-in relay's name. `amail relays` lists both, with any manifest it skipped and why.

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
  "sender": {"skill": "sender/SKILL.md"}
}
```

| Field | Meaning |
| :--- | :--- |
| `name` | Equals the directory name: `a-z`, `0-9`, `_` or `-`, up to 32 characters. `amail post --via <name>` selects it. |
| `display_name`, `summary` | Shown by `amail relays`, `amail config` and `install.sh`. |
| `via` | The provenance label recorded for every message the relay delivers (default: `name`). |
| `nodes` | The nodes the relay's senders live on. A message posted through the relay must come `from` one of them, and no machine may take these names (`amail node set`). |
| `direction` | `inbound` (mail arrives through the relay), `outbound`, or `both`. A node owned by an `inbound` relay cannot receive mail: `send` and `reply` to it are refused. |
| `default_enabled` | Whether the relay is on before the user chooses. The user's choice is `relays.<name>.enabled`. |
| `install_prompt` | The explanation `install.sh` shows before asking. |
| `adapter.command` | The adapter's argv. `{python}` becomes the Python running a-mail; a part naming a file in the relay's directory becomes its absolute path. Runs with the relay's directory as its working directory. |
| `carrier.kind` | `agent`: an agent session carries the relay by following `carrier.instructions` when it checks mail, if it has every tool in `requires_tools`. `process`: a program the relay provides carries it. |
| `sender.skill` | Instructions for the sending side. |

Paths in the manifest must name files inside the relay's directory. Reading a manifest runs no code: `amail relays`, `amail config` and the MCP server only read JSON.

## Adapter contract

`amail post --via <name> [--param NAME=VALUE]... [--attachment NAME=PATH]... --file <path|->` runs the relay's adapter with one JSON request on stdin:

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
- **Recipient:** `to` is a canonical local address, `[<ui>.]<harness>[/<scope>]`, with no `@<node>` and no alias, and its harness is registered.
- **Message:** a valid `id`, UTF-8, at most 64 KiB after assembly.
- **Threading:** `created_at`, `thread_id` and `thread_name` (from the subject) are added when absent, so relay mail threads like any other mail.
- **Once only:** an exclusive `state/posting/<id>` claim and the bus-wide `id` check file a message once, however many carriers post it.
- **Provenance:** every message is delivered with `via` set to the relay's label, so `amail invoke` refuses it and the receiving session asks the user before acting on it.
- **Off means off:** a relay with `relays.<name>.enabled` false refuses to post.

## Outbound relays

`direction: outbound` and `both` reserve the shape for relays that carry mail out of the bus, such as a fleet relay draining `outbox/<node>/`. The outbound half of the contract is defined with the first relay that needs it.
