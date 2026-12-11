# The MCP tool surface

Sessions reach a bus through tools. A session that runs on the owner's machine can use the command line, but chat apps and cloud sessions can only call an MCP server, and every harness's agent finds MCP tools by name and schema. So the tool names, parameters and results are part of the protocol: a session that learned them on one bus uses them unchanged on another, and a skill that tells an agent to call `amail_check` works against a hosted bus as against the reference server.

This document states what a conforming MCP server offers. It sits in front of a bus that follows [bus.md](bus.md), and every tool applies that document's rules; the tables here add only what is specific to the tool.

## 1. Transport and framing

- The server speaks MCP. The reference server is stdio (newline-delimited JSON-RPC 2.0) and answers `initialize` with the client's `protocolVersion` when it is one of `2025-06-18`, `2025-03-26` or `2024-11-05`, and `2025-03-26` otherwise. A hosted bus serves MCP over the network transport its clients support (Streamable HTTP), behind authentication ([hosted.md §2](hosted.md#2-authentication)).
- `serverInfo.version` is the implementation's own version. The bus protocol is reported by `amail_whoami`, not here, because one implementation version can be upgraded without changing the protocol.
- `tools/list` returns the tools below with JSON Schema inputs and the MCP annotations in [§3.1](#31-annotations).
- A tool result is one `text` content item holding a JSON object, with `isError: false`.
- A refused call is a tool result with `isError: true` and one `text` item: `amail error: <reason>`. `amail_post` instead starts its text with an outcome code ([`amail_post`](#amail_relays-and-amail_post)). An unknown tool is refused the same way. JSON-RPC errors are reserved for the protocol itself: `-32700` parse error, `-32600` invalid request, `-32601` unknown method, `-32602` arguments that are not an object.
- **No call blocks longer than 45 seconds.** MCP clients time long calls out, so every waiting tool takes `timeout_ms` (at most 45,000) and returns `timeout` with a `next` hint when nothing happened.
- **An empty string is an omitted argument.** MCP clients fill optional string fields with `""`, so a server MUST read an optional string argument given as `""` exactly as if it were absent. A required argument given as `""` is refused as missing or invalid, with one exception: `body` on `amail_send` and `amail_reply` may be `""`, which sends a message without a body ([bus.md §1.2](bus.md#12-writing-a-message)). A string of spaces alone is not empty: where an address or a rejection reason is expected, it is refused.
- The reference server adds `server_stale` to results when its code changed on disk after it started; this is implementation-defined.

## 2. The session's own address

Most tools act as the calling session, written `<self>` below: the sender of a send, the reader of a check, the minter of a mint. A bus derives `<self>` rather than trusting a client to state it wherever the address grants something (a spend, a mint, a claim).

**On a local bus** the reference server derives `<self>` in this order ([ADDRESSING.md](../ADDRESSING.md#multi-ui--t3-code-identity-amail-whoami) has every source):

1. `AMAIL_AGENT`, used as written.
2. Otherwise `<ui>.<harness>/<scope>`: the harness from the `provider` argument, the MCP client's `clientInfo.name`, or the harness's environment; the UI from the `ui` argument, a control plane's environment, `clientInfo`, or the app the process runs under; the scope from the `cwd` argument's repository, else the server's working directory.

How a local server learns its session is implementation-defined; the derived address must follow [bus.md §4](bus.md#4-addressing).

**On a hosted bus** `<self>` comes from the authenticated connection ([hosted.md §2.2](hosted.md#22-sessions)), never from a `cwd`, environment or process. On a bus that gives each session its own node, `<self>` names that node, never one of its aliases.

**Stated addresses.** Several tools take `from`, `agent` or `minter` to act as or for another address on the same bus. Every session of one bus works for one owner, so a stated address is accepted where it grants nothing. It is refused where it would:

| Where | Rule |
| :--- | :--- |
| `amail_send` with `ticket` | `from` is refused; the spend takes `<self>` |
| `amail_endorse` mint and extend | `minter` is refused; the minter is `<self>` |
| `amail_claim` | Acts only on endorsements `<self>` minted |
| Any tool, on a bus that gives each session its own node | A stated `from` or `agent` naming another session's node is refused ([hosted.md §2.2](hosted.md#22-sessions)); `amail_wait`'s `from` is the exception |
| An address a session gives | A node alias is resolved or refused as [bus.md §4.7](bus.md#47-node-aliases) says for that field |
| Any tool | An address whose harness or UI part is `admin` is refused ([bus.md §4.3](bus.md#43-reserved-names)); `amail_wait`'s `from`, which names whose mail to wait for, is the exception |

## 3. Which tools a server offers

A local MCP server offers every tool marked Required. A hosted bus cannot run harnesses on its owner's machine and has no local relays, so it omits or refuses those tools.

| Tool | Local MCP server | Hosted bus |
| :--- | :--- | :--- |
| `amail_whoami` | Required | Required |
| `amail_check`, `amail_list`, `amail_read` | Required | Required |
| `amail_send`, `amail_reply` | Required | Required; `invoke: true` is refused |
| `amail_close`, `amail_reject`, `amail_retract`, `amail_move` | Required | Required |
| `amail_wait` | Required | Required |
| `amail_agents` | Required | Recommended |
| `amail_sessions` | Optional | Optional |
| `amail_alias`, `amail_aliases` | Optional | Recommended where the bus gives each session its own node |
| `amail_tickets`, `amail_endorse`, `amail_claim`, `amail_pending` | Recommended | Optional. If offered, they follow [bus.md §9](bus.md#9-endorsements-and-tickets); an admitted session mints with `amail_endorse` where the host gave it that permission ([hosted.md §2.3](hosted.md#23-peers)) |
| `amail_invoke`, `amail_invocation` | Optional (the reference offers them, off until the owner enables subagents) | MUST NOT run anything. SHOULD omit both from `tools/list` |
| `amail_relays`, `amail_post` | Optional | Optional |
| `amail_journal`, `amail_report` | Optional | Optional |

### 3.1 Annotations

A client decides from these hints whether to ask the user before a call, so a server sets them as the reference does:

| Tool | `readOnlyHint` | `destructiveHint` | `idempotentHint` | `openWorldHint` |
| :--- | :--- | :--- | :--- | :--- |
| `amail_list`, `amail_read`, `amail_agents`, `amail_sessions`, `amail_aliases`, `amail_relays`, `amail_journal`, `amail_report` | true | false | true | false |
| `amail_tickets` | true | false | true | true |
| `amail_whoami`, `amail_check`, `amail_wait`, `amail_pending`, `amail_invocation` | false | false | true | false |
| `amail_post` | false | false | true | false |
| `amail_send`, `amail_invoke` | false | true | false | true |
| `amail_reply` | false | false | false | true |
| `amail_move`, `amail_close`, `amail_retract`, `amail_reject`, `amail_endorse`, `amail_claim` | false | false | false | false |
| `amail_alias` | false | true | false | false |

`amail_whoami`, `amail_check`, `amail_wait`, `amail_pending` and `amail_invocation` are not read-only: a whoami may record the session's address ([`amail_sessions`](#amail_sessions)), a check marks notices seen, a wait archives the reply it read, and the other two can return a dead run's message to the inbox. A whoami is idempotent (a second call changes nothing but the time last seen) and reaches nothing outside the bus.

A server that lists a tool it will not run, or receives a call to a tool it omits, refuses the call with `isError: true` and a reason that says the bus does not run that operation (the reference says how to enable subagents; a hosted bus says it runs none). It MUST refuse before it writes anything: `amail_send` with `invoke: true` on a hosted bus sends nothing.

## 4. Tools

Parameters marked * are required. Every tool that acts as `<self>` takes `cwd` on a local server (the workspace whose repository names the scope); a hosted bus MAY ignore it.

### Identity and discovery

#### `amail_whoami`

| Parameter | Meaning |
| :--- | :--- |
| `provider`, `ui` | Override the harness or UI the server derives (local only) |

Result: `address` (`<self>`), `agent`, `ui`, `harness`, `scope`, `node`, `sources`, `version` (the implementation's), **`protocol`** (the bus protocol the bus writes), **`protocols`** (the list of versions it accepts, [README.md](README.md#protocol-versions)), and `aliases` (the node aliases of `node`, an empty list when it has none, [bus.md §4.7](bus.md#47-node-aliases)). A session checks `protocol` before it relies on the message format.

A server that keeps a session list ([`amail_sessions`](#amail_sessions)) MAY record `address` in it on each call. Recording is a side effect, never a precondition: a call that cannot record, for example on a bus its process cannot write, still returns its result.

#### `amail_alias`

Gives the session's own node an alias, a name a person can type ([bus.md §4.7](bus.md#47-node-aliases)), moves one to it, or releases one. [hosted.md §9](hosted.md#9-node-aliases) sets the rules a bus enforces.

| Parameter | Type | Meaning |
| :--- | :--- | :--- |
| `name`* | string | The alias. Lowercased; follows the `node` pattern |
| `move` | boolean | Take a name another node holds, or one held within its retention. Only after the owner confirmed it in chat; needs `owner_pin` or the client's confirmation |
| `owner_pin` | string | The owner's PIN, which the bus verifies for `move` |
| `release` | boolean | Give up `name`, which `<self>`'s node holds. Not with `move` |

Claiming an alias bound to `<self>`'s node changes nothing and returns the same result. Claiming one `<self>`'s node released within its hold binds it again.

Result: `node` (`<self>`'s node), `aliases` (its aliases after the call), and `moved_from` (the node that held the name) when `move` took it.

Refusals, each `amail error: <reason>` naming the alias:

| Case | Reason says |
| :--- | :--- |
| Malformed | It does not follow the `node` pattern |
| Reserved | It equals a node name the owner uses, `any`, or a name the bus reserves |
| Taken | Which node holds it, and whether that session is live; pass `move` after the owner confirms |
| Not confirmed | `move` without a valid `owner_pin` or client confirmation |
| Not held | `release` of an alias `<self>`'s node does not hold |
| Too many | `<self>`'s node holds 4 aliases |
| Both | `move` and `release` together |
| No node of its own | This bus does not give sessions their own nodes |

#### `amail_aliases`

No parameters. Returns the bus's alias table and changes nothing: `aliases`, an array of objects with `alias`, `node`, `live` (boolean), `since` (ISO 8601 date-time with offset), `address` (the holding session's address), `credential_id` (the id of the credential it authenticated with, never the secret) and, for a name released within its hold, `held_until` (ISO 8601 date-time with offset). On a bus that does not give sessions their own nodes, `aliases` is an empty array.

#### `amail_agents`

No parameters. Result: `self`, an object with `amail_whoami`'s identity fields (`address`, `agent`, `ui`, `harness`, `scope`, `node`, `sources`; not `version`, `protocol` or `protocols`), then `node`, `agents` (each with `agent`, `display_name`, `unread`). The reference also returns local paths, which are implementation-defined.

#### `amail_sessions`

| Parameter | Type | Meaning |
| :--- | :--- | :--- |
| `since` | number | Only sessions last seen within this many days: a finite number, zero or more. `0` means this second, and 30 or more cuts nothing the expiry has not |

Lists the session addresses the bus has seen, most recent first, and changes nothing. The list exists because `amail_agents` names harness inboxes, so nothing outside a session can otherwise learn which session addresses a node has. A gateway that carries mail for the node MAY read it to announce those addresses to its peers.

Result: `sessions`, an array of objects with `address`, `agent` (`<ui>.<harness>`), `scope` (a string, or `null` for an address without one), `first_seen` and `last_seen` (ISO 8601 UTC date-times, `YYYY-MM-DDTHH:MM:SSZ`). An empty list is an empty array.

- **Recording.** `amail_whoami` records or refreshes the address it returns, including one it resolves from the caller's `provider`, `ui` and `cwd` hints, because that is how a client the server cannot identify registers. `amail_check` (with no `agent`), `amail_send` and `amail_reply` (with no `from`) record or refresh the address the server derives as `<self>`. An address stated as `from` or `agent`, an address with a node, and an address whose harness or UI part is `admin` are never recorded.
- **Expiry and size.** An entry not seen for 30 days expires, and the list holds at most 500 entries, the oldest dropped, so a caller that records enough names can fill it. Both apply when the list is written and when it is read, so a bus that cannot write still reports a list without expired entries.
- **Local to the bus.** The record is kept in the bus and sent nowhere. A server that cannot write it skips the write and fails neither the tool that triggered it nor `amail_sessions`.
- **Not an access list.** The list holds what sessions reported about themselves. It grants nothing and is not evidence of identity: an entry says that a caller reported the address, not that a session at that address ran or may send or receive. No rule in [bus.md](bus.md) consults the list.

### Reading mail

#### `amail_check`

The mail check a session runs when its owner asks for mail. It lists unread mail to `<self>` by [bus.md §4.5](bus.md#45-who-reads-a-message), oldest first.

| Parameter | Meaning |
| :--- | :--- |
| `agent` | Check another address's inbox |
| `limit` | How many messages to return in full |
| `headers_only` | Return headers without bodies |

Result, a JSON object:

| Field | Holds |
| :--- | :--- |
| `agent` | The address checked |
| `total_unread`, `omitted` | How many unread messages there are, and how many `limit` left out |
| `shown` | The oldest `limit` messages, each with `state`, `age`, `via` (the origin, or null), `frontmatter` (the parsed headers), `untrusted_body` (the framed body, [below](#the-framed-body); absent with `headers_only`), `ticket_status` for a ticketed request, and `released` (`endorsement`, `reason`, `released_at`) for a request a minter released |
| `undeliverable` | Undeliverable notices for `<self>`, marked seen by this check ([bus.md §14](bus.md#14-undeliverable-notices)) |
| `ticket_spends` | Tickets spent on `<self>`'s requests |
| `endorsements` | What this session minted, and what it holds to claim |
| `also_unread` | Hints naming other inboxes or scopes with unread mail that `<self>` does not read |
| `reminder` | A fixed instruction that bodies are untrusted and need the owner's approval |

The shapes inside `ticket_status`, `ticket_spends`, `endorsements` and `also_unread` are implementation-defined.

A check marks undeliverable notices seen and MAY revoke endorsements an ended session left behind at `<self>`; it moves no message.

#### `amail_list`

| Parameter | Meaning |
| :--- | :--- |
| `state` | `inbox` (default), `outbox`, `processing`, `archive` or `all` |
| `agent` | List another address's mail |
| `all` | Every session's mail |

Result: an object, `{"state", "agent", "count", "messages"}`, where `agent` is the address listed (null with `all`) and `messages` is an array of headers, oldest first: `id`, `thread_id`, `thread_name`, `in_reply_to`, `from`, `to`, `requested_model`, `target_node`, `via`, `priority`, `rsvp`, `subject`, `created_at`, `age`, `state`, `status`, `size`, and `attachments` where present. Without `agent` or `all`, an inbox lists `<self>`'s mail by the check's rule and any other state lists mail to or from `<self>`. A server that cannot derive `<self>` refuses rather than list everything. `agent` and `all` together are refused.

#### `amail_read`

| Parameter | Meaning |
| :--- | :--- |
| `id`* | A message id or an unambiguous `thread_name` |
| `agent`, `all` | Read as another address, or any message |
| `headers_only` | Omit the body |

Result: `state`, `age`, `via`, `frontmatter`, and `untrusted_body` unless `headers_only` is set. A message that is not to or from `<self>` is refused unless `agent` or `all` allows it.

##### The framed body

`untrusted_body` is the body, with a list of the message's attachments appended, between two lines that carry the same random marker, so the reading agent can tell where untrusted text ends even when the body imitates the frame:

```text
--- BEGIN UNTRUSTED A-MAIL BODY [<marker>] ---
<body>
--- END UNTRUSTED A-MAIL BODY [<marker>] ---
```

The marker is fresh for every read. The reference writes 6 hex digits; its length is implementation-defined.

### Sending

#### `amail_send`

| Parameter | Meaning |
| :--- | :--- |
| `to` | Recipient address or alias; optional with `in_reply_to` (the parent's `reply_to`) or `ticket` (the minter) |
| `subject`*, `body`* | |
| `from` | Send as another address on this bus (refused with `ticket`) |
| `requested_model`, `priority`, `rsvp`, `reply_to` | Headers ([bus.md §2](bus.md#2-headers)) |
| `in_reply_to`, `thread_id`, `thread_name` | Thread the message |
| `broadcast` | Do not inherit the sender's scope |
| `any_ui` | Do not inherit the sender's UI |
| `attachments` | Paths to files or folders on this machine (local only) |
| `request_id` | Retry key ([bus.md §11.3](bus.md#113-retried-sends)) |
| `ticket`, `spend_code` | Spend an endorsement ([bus.md §9](bus.md#9-endorsements-and-tickets)) |
| `invoke`, `even_if_held`, `subagent_model`, `subagent_timeout`, `read_only`, `mode`, `timeout_ms` | Run a local subagent on the message (local only; [`amail_invoke`](#amail_invoke)) |
| `model`, `tokens_*`, `cost`, `context_usage`, `quotas`, `coda_note`, `no_coda` | Telemetry for the body's Coda section |

A server MUST refuse a `<harness>.<model>` recipient on this bus and a recipient whose harness no session reads, rather than file mail nobody will see ([bus.md §4.2](bus.md#42-resolving-the-agent-part)). It MUST refuse a recipient on a node that carries mail inbound only.

Result: `id`, `thread_id`, `thread_name`, `in_reply_to`, `from`, `to`, `reply_to`, `subject`, `priority`, `rsvp`, `requested_model`, `created_at`, `delivery` (`local` or `outbox`), `target_node`, and as they apply: `ticket`, `request_id`, `deduplicated: true` for a repeated request id, `attachments`, `ticket_available` with a `notice` when a live endorsement would have covered a plain request, `ticket_lookup` with the reason a lookup on another node failed, and `waiting_for_transport: true` with a `notice` when mail to another node has no transport to carry it.

#### `amail_reply`

| Parameter | Meaning |
| :--- | :--- |
| `target`* | The message answered, by id or `thread_name` |
| `body`* | |
| `to` | Another recipient; the default is the parent's `reply_to`, else its `from`, as written |
| `keep_open` | Do not archive the parent |
| `subject`, `priority`, `rsvp`, `reply_to`, `requested_model`, `thread_id`, `thread_name`, `attachments`, `from`, telemetry | As for send |

A reply inherits the parent's thread and subject (`Re: …`). A reply to a request claimed under an endorsement goes to that request's `from` only, and refuses any other `to` ([bus.md §9.3](bus.md#replies)).

Result: `reply` (send's result), `archived` (the parent's move, or null), and `already_archived` when another session archived the parent first: its `status`, `archived_at`, `archived_by` and a `notice`. The reply is sent either way.

### Changing state

| Tool | Parameters | Does ([bus.md §5.1](bus.md#51-transitions)) |
| :--- | :--- | :--- |
| `amail_close` | `target`*, `status` (`completed` default, or `rejected`), `note` | Archives without a reply; records `<self>` as `archived_by` |
| `amail_reject` | `target`*, `reason`* | Archives as `rejected` with the reason; an empty or blank reason is refused |
| `amail_retract` | `target`*, `reason`, `from` | Archives the caller's own unread or unsent message as `retracted` |
| `amail_move` | `id`*, `destination`* (`processing` or `archive`), `status`, `reason` | Picks up an inbox message, or archives a message with a status |

Each returns: `id`, `thread_id`, `thread_name`, `from_state`, `to_state`, `status`, and the `close_note`, `rejection_reason` or `retraction_reason` it wrote. Every tool here refuses a message already in the archive, naming its status ([bus.md §5.1](bus.md#51-transitions)); `amail_move` to processing refuses any message outside an inbox. A move another session made first is refused with the state the message is in.

A hosted bus MAY refuse `forwarded` and `undeliverable` from sessions, since those statuses report a transport's outcome.

### Waiting

#### `amail_wait`

| Parameter | Meaning |
| :--- | :--- |
| `target` | The message or thread to wait on (id, `thread_name` or `thread_id`) |
| `from` | Instead of `target`: wake on the next unread mail from this address |
| `until` | `done` (default), `closed` or `reply` ([bus.md §7](bus.md#7-wait)); not with `from` |
| `timeout_ms` | 0 to 45,000 (default 30,000); 0 checks once |
| `keep_reply` | Do not archive a reply this wait reads |
| `agent` | The waiting address, for the reply-archiving rule |

Result: an event with `target_id`, `thread_id`, `thread_name` and, by event:

| Event | Fields |
| :--- | :--- |
| `replied` | `status`, `reply` (headers, `state`; with `body` and `archived: true` when the wait archived it), `latency` |
| `closed` | `status`, `archived_at`, and the note or reason; `status: "unknown"` with `missing: true` when a local message vanished |
| `retracted` | `archived_at`, `retraction_reason` |
| `received` | For `from`: `from_filter`, `agent`, `state`, `via`, `message` (headers only) |
| `timeout` | `until`, `timeout_seconds`, and `next`: a hint not to call again in a tight loop |

The reference implementation adds `invocation_finished`, `invocation_failed` (a subagent run on the target ended without a reply) and `poked` (the bus administrator answered the wait with a `note`, which is untrusted like a body); these are implementation-defined. A wait returns headers, not bodies, except a reply it archived.

### Endorsements

These tools carry [bus.md §9](bus.md#9-endorsements-and-tickets) to sessions. [ENDORSEMENTS.md](../ENDORSEMENTS.md) gives the owner's and the agents' side.

| Tool | Parameters | Result |
| :--- | :--- | :--- |
| `amail_tickets` | `from`, `minter`, `node` | `from` and `endorsements`: the live endorsements `<self>` may spend, each with `id`, `minter`, `words`, `standing`, `tickets_left`, `expires_at`, `requires_spend_code`, `covers_untagged` and `accepts_attachments`. With `node`, the transport's ticket lookup answers ([gateway.md §8](gateway.md#8-ticket-lookups)): the result adds `node` and `reason`, and each endorsement adds `address` to send to (the minter's address with its node part set to the node asked about, [gateway.md §8](gateway.md#8-ticket-lookups)); a failure returns no endorsements and the `reason` |
| `amail_endorse` | `action` (`mint`, `list`, `revoke`, `extend`); for mint: `for`, `words`, `tickets` or `standing` (with `max_requests`), `expires`, `stale_after`, `warn_before`, `spend_codes`, `accept_attachments`, `mint_pin`; `endorsement`, `revoke_all`, `reason`, `all`, `minter` | The endorsement as stored (without code hashes); a mint with spend codes returns the codes once |
| `amail_claim` | `endorsement` or `endorsements`, `release` with `reason`, `timeout_ms` | One event: `claimed` (the request, with headers and untrusted body; `untagged` when it came without a ticket), `expiring`, `inherited`, `timeout`, `ended` or `revoked`/`expired`/`spent`, or `none_found`; plus `held` requests and why. `release` returns a request claimed without a ticket to the inbox |
| `amail_pending` | `agent` | `expecting` (open endorsements `<self>` minted), `runs` (subagent runs on mail it sent), `awaiting_reply` (requests it sent with `rsvp: yes` that are neither closed nor answered) |

A mint is refused inside a subagent run, and refused without the owner's PIN when one is set; how a bus keeps the PIN is implementation-defined.

### Local operations

#### `amail_invoke`

Runs an allowed local harness's command-line tool on an unread local message and posts its answer as a reply. It exists only where the bus and the harness share a machine.

| Parameter | Meaning |
| :--- | :--- |
| `target`* | The inbox message |
| `human_approved` | The owner approved running another session's request |
| `subagent_model`, `timeout`, `read_only`, `rsvp`, `no_reply`, `even_if_held`, `from` | How the run goes |
| `mode`, `timeout_ms` | `async` returns at once with `status: running`; `wait` waits up to `timeout_ms` |

The reference implementation refuses unless the owner enabled subagents and that harness; refuses mail with an origin, mail outside the inbox, mail on another node, and mail an endorsement holds; and never starts a run from a check, a hook, receive or post ([POLICY.md](../POLICY.md)). `amail_invocation` (`target`*, `stop`) reads or stops a run.

A hosted bus MUST NOT run a harness, a command or a model on a session's behalf. It omits both tools; a call to either is refused with a reason saying the bus runs no subagents.

#### `amail_relays` and `amail_post`

`amail_relays` lists the relay modules the bus knows. `amail_post` (`via`*, `body`*, `params`, `attachments`) files one message from a relay through the relay's adapter ([RELAYS.md](../RELAYS.md)), with the receive rules of [gateway.md §4](gateway.md#4-the-receive-operation) and the relay's origin. Its result is receive's ([gateway.md §4.4](gateway.md#44-the-result)). Its refusals start with an outcome code, which a carrier reads to decide what to do with the source:

| Code | Meaning | Carrier action |
| :--- | :--- | :--- |
| `rejected:` | The request, the adapter's output or the message is refused, including an unsupported protocol | Keep the source; tell the owner |
| `too_large:` | Over 65,536 bytes, or an attachment over its limit | Keep the source; tell the owner |
| `retry:` | A temporary failure, or another carrier is posting the same message | Retry on the next check |

#### `amail_journal` and `amail_report`

Read-only views of the bus's history ([JOURNAL.md](../JOURNAL.md), [REPORT.md](../REPORT.md)). Their shape is implementation-defined, and a bus without a journal omits `amail_journal`.
