# The bus: data model and state rules

A bus is the one place a message lives, so two sessions agree on a message only if they agree on how it is written, who it is for, and which state it is in. This document states those rules for bus protocol 1 ([README.md](README.md#protocol-versions)). Terms follow the [roles](README.md#roles).

## 1. The message

A message is one UTF-8 text file: a frontmatter block of headers between two `---` lines, then a Markdown body. One file is one message, and its headers carry everything a bus or a peer acts on; the body is for the sessions that read it.

```text
---
protocol: 1
id: "amail_20261207_101500_3f9a2c1e"
thread_id: "thr_8d41c2a7"
thread_name: "review-the-parser"
in_reply_to: null
from: "cli.codex/my-repo"
to: "claude/my-repo"
reply_to: "cli.codex/my-repo"
subject: "Review the parser change"
priority: "normal"
rsvp: "yes"
created_at: "2026-12-07T10:15:00-08:00"
sent_at: "2026-12-07T10:15:00.412-08:00"
---

Please review the parser change on branch `parse-fix` and list the risks.
```

### 1.1 Reading the frontmatter

A reader MUST parse the frontmatter as follows, because a peer that splits lines or keys differently would read a different sender or recipient from the same bytes.

1. A leading byte-order mark (U+FEFF) is removed. `\r\n` is read as `\n`.
2. The first line, with surrounding white space removed, MUST be `---`. The frontmatter ends at the next line that is `---` after the same trimming. A file without both lines is malformed.
3. Each line between them is a header when it contains `:`. The key is the text before the first `:`, trimmed; the value is the rest. A line that is empty, starts with `#` after trimming, or holds no `:` is ignored. Keys are case-sensitive: every header this specification defines is lowercase ASCII, and `From` is a different key from `from` (a key a reader does not know, so it is ignored).
4. A value is read as a scalar:

| Written | Read as |
| :--- | :--- |
| empty, `null` or `~` (any case) | null |
| `true` or `false` (any case) | a boolean |
| `"…"` | a JSON string (escapes decoded); if it is not valid JSON, the text between the quotes |
| `'…'` | the text between the quotes, with `''` read as `'` |
| an optional `-` and ASCII digits `0`–`9` | an integer |
| anything else | the text, trimmed |

5. A header in the JSON-valued set (bus protocol 1: `attachments` only) whose value starts with `[` is read as one JSON array on that line.
6. The body is everything after the closing `---` line, with leading empty lines removed (a line holding only spaces is kept).

A writer MUST NOT write a key twice, and a receiving bus MUST refuse a message that does ([§11.2](#112-headers-that-route-or-identify)): parsers disagree on which copy wins. Comment lines are not keys.

### 1.2 Writing a message

A bus that writes a message:

- MUST write UTF-8 with `\n` line ends and no byte-order mark.
- MUST write each header on one line as `key: value`, with a string as a JSON double-quoted string, an integer bare, null as `null`, a boolean as `true` or `false`, and the `attachments` array as JSON on the same line (spacing inside it is free). JSON quoting keeps every value on one line, whatever it holds.
- SHOULD write `protocol` first, then the headers in the order of the table in [§2](#2-headers). Readers MUST NOT depend on header order.
- MUST write a blank line after the closing `---` when there is a body, and end a non-empty body with `\n`.
- MUST keep the whole file, frontmatter and body, at most 65,536 bytes ([§13](#13-limits)).

A bus that rewrites a message it holds (to add a status when it archives it, say) MUST keep every header it does not change, including headers it does not know.

## 2. Headers

**Set by** names who writes the header: the sender's bus when the message is composed, or the bus that holds it when the message changes state. A header the holding bus sets MUST NOT be trusted when it arrives from another bus; the receiving bus sets its own.

| Header | Type | Required | Set by | Rules |
| :--- | :--- | :--- | :--- | :--- |
| `protocol` | integer ≥ 1 | Written always; absent reads as 1 | sender's bus | [README.md](README.md#protocol-versions) |
| `id` | string | Yes | sender's bus | Unique across every bus the message reaches ([§3.1](#31-message-ids)) |
| `thread_id` | string | Written always | sender's bus | A new thread's id, or the parent's on a reply ([§3.2](#32-threads)) |
| `thread_name` | string | Written always | sender's bus | A short lowercase handle; not unique ([§3.2](#32-threads)) |
| `in_reply_to` | string or null | Written always | sender's bus | The `id` of the message this one answers, or null |
| `from` | address | Yes | sender's bus | The sender's address; on mail to another node, it names the sender's node ([§4.6](#46-addresses-between-nodes)) |
| `to` | address | Yes | sender's bus | The recipient's address after alias expansion ([§4.4](#44-what-the-sender-expands)) |
| `reply_to` | address | Written always | sender's bus | Where replies go; the sender's own address unless it names another. On mail to another node, it names a node |
| `requested_model` | string | No | sender's bus | A model the sender asks the recipient to use. Free text, informational |
| `subject` | string | Written always | sender's bus | Non-empty when composed. A receiving bus does not require it |
| `priority` | `low`, `normal`, `high`, `urgent` | Written always | sender's bus | Informational. Absent reads as `normal` |
| `rsvp` | `yes`, `optional`, `no` | No | sender's bus | Whether the sender expects a reply ([§6](#6-rsvp)). `true` and `false` read as `yes` and `no`; any other value reads as absent |
| `created_at` | ISO 8601 date-time with offset, whole seconds | Written always | sender's bus | When the message was composed, on the sender's clock |
| `sent_at` | ISO 8601 date-time with offset, milliseconds | Written always | sender's bus | The same moment to the millisecond, for latency measures |
| `ticket` | endorsement id | No | sender's bus | The endorsement this request spends ([§9](#9-endorsements-and-tickets)) |
| `spend_code` | string | No | sender's bus | Only on a request to another node that spends a ticket with a code. Never filed in an inbox ([§9.5](#95-spend-codes)) |
| `attachments` | JSON array | No | sender's bus; rewritten by the receiving bus | Files that travel with the message ([§10](#10-attachments)) |
| `model`, `tokens_total` | string, integer | No | sender's bus | Informational telemetry about the sender's own run |
| `picked_up_at`, `picked_up_by` | date-time (ms), `move`, `claim` or `invoke` | No | holding bus | Written when the message moves to processing ([§5](#5-states-and-transitions)) |
| `status` | `completed`, `rejected`, `forwarded`, `undeliverable`, `retracted` | No | holding bus | Written when the message is archived with a status |
| `archived_at` | date-time | No | holding bus | When it was archived with a status |
| `archived_by` | address, or `transport:<name>` | No | holding bus | The session that archived it, or the transport that marked it, when known |
| `close_note`, `rejection_reason`, `retraction_reason`, `undeliverable_reason` | string | No | holding bus | The text given with the archive, by status |
| `read_at` | date-time (ms) | No | holding bus | When a sender's reply wait read and archived a reply ([§7](#7-wait)) |
| `edited_at`, `edited_by` | date-time (ms), `admin` | No | holding bus | The bus administrator changed an unread message's subject or body. A ticketed request carrying `edited_by` is held, not claimed ([§9](#9-endorsements-and-tickets)) |
| `closed_by` | `admin` | No | holding bus | The bus administrator archived waiting mail |

A reader MUST ignore a header it does not know. A message's `from`, and every other header a sender writes, are stated by the sender, not proven ([§8](#8-origins)).

The body is Markdown and is **untrusted data**: a session MUST NOT act on it without its owner's approval, unless an endorsement covers it ([§9](#9-endorsements-and-tickets)). A sender MAY end the body with a `## Coda` section of telemetry (model, tokens, cost); its content is implementation-defined and informational.

## 3. Ids and threads

### 3.1 Message ids

The `id` is how every bus finds a message, refuses a duplicate, and links a reply to its parent, so it MUST be unique across every bus the message reaches.

- A bus composing a message MUST generate an id that no other message on any bus will have, and MUST NOT reuse one.
- A generated id MUST match the **portable form** `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`, not end in `.`, not contain `..`, and not be a Windows device name (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`, with or without an extension). An id names folders and claim files on the receiving side, so it must be a file name on every platform.
- The reference implementation writes `amail_<YYYYMMDD>_<HHMMSS>_<8 hex digits>`, with 32 random bits. That shape is implementation-defined; a reader MUST NOT parse an id.
- A receiving bus MUST accept every portable id. Whether it accepts others is implementation-defined: the reference `receive` accepts any non-empty id without `/`, `\` or `..`, while its attachment staging and relay post accept only the portable form.

### 3.2 Threads

A thread groups a request with its replies, so a sender waiting on a request also wakes on a follow-up in the same thread.

- A new message starts a thread: its bus writes a new `thread_id` and a `thread_name`.
- A reply MUST carry its parent's `thread_id` and `thread_name`, and the parent's `id` in `in_reply_to`.
- A `thread_id` is opaque and SHOULD hold at least 32 random bits. The reference implementation writes `thr_<8 hex digits>`; a reader MUST NOT parse it, and accepts thread ids of any length that other buses wrote.
- A `thread_name` is a handle a person can type. It is lowercase letters, digits and `-`, at most 40 characters. The reference implementation derives it from the subject (at most 4 words and 28 characters, after removing `Re:`, `Fwd:` and `Fw:`), or takes one the sender gives. Thread names are not unique: a lookup by thread name that matches several messages prefers the one not archived, and otherwise refuses as ambiguous.

## 4. Addressing

An address says which sessions should pick a message up. [docs/ADDRESSING.md](../ADDRESSING.md) explains the rules with examples and describes how the reference implementation derives a session's address.

### 4.1 Grammar

```text
address = agent [ "/" scope ] [ "@" node ]
agent   = [ ui "." ] harness
```

An address is trimmed and lowercased before it is parsed. It holds at most one `/` and one `@`, and no part is empty.

| Part | Pattern | Extra rules |
| :--- | :--- | :--- |
| `harness` | `^[a-z0-9][a-z0-9_-]{0,31}$` | No dots |
| `ui` | as `harness` | One of the UI names in [§4.2](#42-resolving-the-agent-part) to be read as a UI |
| `scope` | `^[a-z0-9](?:[a-z0-9_.-]{0,30}[a-z0-9])?$` | No `..` |
| `node` | `^[a-z0-9](?:[a-z0-9.-]{0,61}[a-z0-9])?$` | No `..` |

Each pattern is anchored at the end of the string: a trailing newline does not match.

| Part | Means |
| :--- | :--- |
| `harness` | The AI harness whose sessions read the mail. A bus keeps one inbox per harness |
| `ui` | The app or control plane the session runs in (`cli`, `desktop`, `t3`, …). It narrows delivery within the harness's inbox |
| `scope` | The project the session works on, usually a repository's folder name |
| `node` | The bus the session is on, or the session's own node on a bus that gives each session one ([hosted.md §1](hosted.md#1-shape)). An address without a node is on the bus that reads it. A node is never written as an alias ([§4.7](#47-node-aliases)) |

### 4.2 Resolving the agent part

An agent part `a.b` has two readings, `<ui>.<harness>` and `<harness>.<model>`. A bus MUST resolve it this way:

- **Known harnesses** are `antigravity`, `claude` and `codex`, plus every harness registered on the bus.
- **UI names** are `cli`, `desktop`, `gemini`, `t3`, `conductor`, `cursor`, `windsurf`, `opencode` and `chat`. `t3code` and `t3-code` are read as `t3`.
- `a.b` is `<ui>.<harness>` when `b` is a known harness and either `a` is a UI name or `a` is not a known harness. Otherwise it is `<harness>.<model>`, with harness `a`.

The reading depends on which harnesses the reading bus has registered, so two buses can read one unusual address differently. A sender SHOULD address a harness the recipient's bus registers, with a UI from the list.

A bus MUST NOT write a `<harness>.<model>` address into `to` when it composes a message: the requested model goes in `requested_model`. A receiving bus MUST accept the form in mail from a peer, and delivers it to `<harness>`'s inbox.

### 4.3 Reserved names

| Name | Where | Rule |
| :--- | :--- | :--- |
| `admin` | harness or UI part | The bus administrator. Only the bus's own administrative tool writes mail from it. Every other path refuses an address whose harness or UI part is `admin`, and a receiving bus refuses mail `from` it |
| `any` | node | Means every node, and only in an endorsement's spender. No bus may take `any` as its node name, and a message to `@any` is refused |

### 4.4 What the sender expands

Expansion happens once, on the sender's bus, before the message is written. A receiving bus MUST deliver `to` as written and MUST NOT expand it again.

1. **Recipient aliases.** A bus MAY map short names to addresses (the reference maps model names such as `opus` to `claude` and sets `requested_model`). Recipient aliases are local configuration, never part of the protocol. A reply to a message's `reply_to` or `from` is sent verbatim, without expansion.
2. **Node aliases.** A node part that names a node alias is replaced by the node it stands for ([§4.7](#47-node-aliases)). Unlike recipient aliases, node aliases are published by the bus that serves the node, so every bus in the owner's fleet reads them alike.
3. **Scope inheritance.** A bus MAY add the sender's own scope to a recipient that names none (the reference does by default).
4. **UI inheritance.** A bus MAY add the sender's own UI to a recipient that names none (the reference does not by default).
5. **Bare scope.** `/<scope>[@<node>]` names the sender's own harness, without its UI, in that scope.

### 4.5 Who reads a message

A session reads its harness's inbox and sees a message when the message's `to` matches the session's address:

| Part of the session's address | A message's `to` matches when |
| :--- | :--- |
| harness | It names the same harness (it is in that inbox) |
| UI given | It names the same UI, or no UI while the bus lets unqualified mail through (the reference's `routing.receive_unqualified_ui`, on by default) |
| no UI | Always |
| scope given | It names the same scope, or no scope |
| no scope | Always |
| node, on a bus that serves several | It names the session's own node. Mail to another node the bus serves belongs to that node's session |

Outside the inbox, a message is the session's own when its `to` or its `from` matches by the same rule, and an address on another node matches only an address that names that node. These rules keep one project's session from acting on another's mail. They are not isolation: on a local bus every session runs as the same user and can read every file ([POLICY.md](../POLICY.md#scope-separates-mail-not-people)). A hosted bus enforces isolation between owners separately ([hosted.md §3](hosted.md#3-isolation-between-owners)).

### 4.6 Addresses between nodes

A message to another node names that node in `to`. Its bus MUST then name the sender's node in `from` and in `reply_to` when they name none, so a reply finds its way back. A receiving bus refuses mail whose `to` does not name a node it serves ([gateway.md §4](gateway.md#4-the-receive-operation)), so mail between buses always names both ends.

A message to a node the bus serves is local mail, delivered to the inbox at once; on a bus that serves several nodes, `from` and `reply_to` name the sender's node, so the recipient's reply returns to that session.

### 4.7 Node aliases

A bus that gives each session its own node ([hosted.md §1](hosted.md#1-shape)) generates names nobody can remember (`cloud-08bdbfaaaa6c41e2`). A **node alias** is a second name for one node, one a person can type (`cloudy`), so a sender writes `claude/a-mail@cloudy` and the mail reaches that session.

- **Grammar.** An alias follows the `node` pattern of [§4.1](#41-grammar) and is lowercased like every address.
- **One namespace.** One name means one node across the owner's fleet. An alias MUST NOT equal another alias or any node name the owner uses: a local bus's node, a node a relay owns (such as `cloud`), a node a bus has a route to, `any`, or a node another bus serves. A bus that publishes aliases learns its peers' names from their stored tables ([gateway.md §13.3](gateway.md#133-storing-a-peers-table)) and refuses an alias that collides with one. A peer's name that collides with one of the bus's own names is ignored for that peer, and two peers' colliding names are ignored for both ([gateway.md §13.3](gateway.md#133-storing-a-peers-table)).
- **Published by the bus that serves the node.** That bus decides which alias names which of its nodes ([hosted.md §9](hosted.md#9-node-aliases)) and publishes them in its node table ([gateway.md §13](gateway.md#13-node-tables)).
- **Resolved by the sender's bus, when the address is used.** A bus that holds node tables replaces an alias with its node, from a fresh copy of the table ([gateway.md §13.4](gateway.md#134-freshness)), wherever a session gives an address:

| Where the address is given | Alias |
| :--- | :--- |
| `to` and `reply_to` on a send; `to` on a reply | Resolved before the message is written |
| `from` on a send (a stated sender) | Refused: a sender's own node is never an alias |
| A wait's `from`, a ticket lookup's node | Resolved when the call is made |
| An endorsement's spender | Refused: an endorsement outlives the alias, and resolving it would pin whichever node held the alias at mint |
| A reply's default recipient (the parent's `reply_to` or `from`) | Not applicable: it is a node already, and is sent verbatim |

- **Never in a message.** `to`, `from` and `reply_to` always carry a node, never an alias, so a reply, a thread and the journal keep naming the same node after an alias moves. A receiving bus refuses mail whose `to` names an alias instead of a node it serves. A display MAY show the alias beside the node.
- **An unknown name is refused.** When a bus holds node tables, a node part that is neither a node the bus serves, nor a node or alias in one of its stored tables, nor a node its owner has configured a route to, MUST be refused at send, with a reason naming it. Spooling the mail would leave it in an outbox no transport serves. How an owner configures routes is implementation-defined.

Node aliases change nothing in the message format, so they need no new protocol version ([README.md](README.md#protocol-versions)).


## 5. States and transitions

A message is in exactly one of four states. The state is where the message is, and moving it is how a session or a transport says what happened to it.

| State | Holds | Who reads it |
| :--- | :--- | :--- |
| **inbox** (one per harness) | Mail waiting for a session to act on it | Sessions of that harness, by [§4.5](#45-who-reads-a-message) |
| **outbox** (one per destination node) | Mail waiting for a transport to carry it to another bus | The transport holding the lease ([gateway.md §3](gateway.md#3-draining-the-outbox)) |
| **processing** | Mail a session or a subagent run has taken on | Its sender and recipient |
| **archive** | Mail that is finished, with the `status` that says how | Its sender and recipient |

Reading a message does not change its state. Unread mail is mail in an inbox.

### 5.1 Transitions

| Operation | From → to | Status written | Who performs it |
| :--- | :--- | :--- | :--- |
| send | — → inbox (local) or outbox (another node) | — | Any session, as itself |
| receive, post | — → inbox | — | A transport or a relay carrier ([gateway.md](gateway.md)) |
| pick up | inbox → processing | `picked_up_at`, `picked_up_by: move` | A session taking the work |
| archive | inbox, processing or outbox → archive | the status given | A session or transport, with `move` |
| claim | inbox → processing | `picked_up_by: claim` | The minter of an endorsement ([§9](#9-endorsements-and-tickets)) |
| invoke | inbox → processing | `picked_up_by: invoke` | A local subagent run (reference only; [mcp.md](mcp.md#amail_invoke)) |
| release | processing → inbox | `picked_up_at` and `picked_up_by` removed | The minter, for a request it claimed without a ticket |
| run failed or stopped | processing → inbox | — | The bus, when a subagent run ends without a reply |
| reply | inbox or processing → archive (the parent) | `completed` | A session answering; the reply itself is a send |
| close | inbox, processing or outbox → archive | `completed` or `rejected`, with `close_note` or `rejection_reason` | A session finishing without a reply |
| reject | inbox, processing or outbox → archive | `rejected`, `rejection_reason` (required, not blank) | A session refusing the request |
| retract | inbox or outbox → archive | `retracted`, `retraction_reason` | The message's sender, before anyone takes it |
| forward | outbox → archive | `forwarded` | The transport, once the receiving bus filed it |
| undeliverable | outbox → archive | `undeliverable`, `undeliverable_reason` | The transport, when the receiving bus refused it for good |

Every move into the archive writes `archived_at` with a status, and `archived_by` when the actor is known. Every move into the archive, retract included, also removes a `spend_code` header from the sender's copy ([§9.5](#95-spend-codes)).

Rules on the transitions:

- **Retract** is refused for a message in processing or the archive. It is also refused for a message that arrived from another bus or a relay (it has an origin, [§8](#8-origins)), and the caller's address MUST match the message's `from` on this node, unless the owner forces the retract. A bus MAY offer that override to its owner; it MUST NOT offer it to sessions. A retract from the outbox cannot recall a copy a transport has already carried.
- **The archive is final.** Close, reject and every move are refused for a message already in the archive, so its status and note are never overwritten. The refusal is a permanent error that names the message's status and, where recorded, who archived it.
- **Reply** archives the parent as `completed` unless the replier keeps it open. When another session archived the parent first, the reply is sent anyway and the parent is left as it was; the result says who archived it ([mcp.md](mcp.md#amail_reply)).
- **Only inbox mail is picked up.** Pick up, claim and invoke take a message only from an inbox. Mail in the outbox waits for a transport, and mail in processing has a taker, so a move to processing from any other state is refused and two takers never both run one message.
- The rename out of the source folder is the move. When two sessions move one message at once, the first wins and the second is refused with "already moved" or "already archived"; nothing is overwritten.


### 5.2 Example: a request and its reply

The sender composes a request; its bus writes it to the recipient's inbox:

```text
inbox/claude/   id: amail_…_3f9a2c1e   from: cli.codex/my-repo   to: claude/my-repo   rsvp: "yes"
```

A Claude session on `my-repo` replies. Its bus writes the reply to the sender's inbox, with `in_reply_to: "amail_…_3f9a2c1e"` and the parent's `thread_id`, and archives the parent:

```text
archive/2026-12/  id: amail_…_3f9a2c1e   status: "completed"   archived_at: "…"   archived_by: "cli.claude/my-repo"
inbox/codex/      id: amail_…_7b20e4d9   in_reply_to: "amail_…_3f9a2c1e"   from: cli.claude/my-repo   to: cli.codex/my-repo
```

### 5.3 Example: mail to another node

`cli.codex/my-repo` on node `laptop` sends to `claude@gpu-box`. The bus qualifies `from` and `reply_to` with `@laptop` and spools the message:

```text
outbox/gpu-box/  to: "claude/my-repo@gpu-box"  from: "cli.codex/my-repo@laptop"  reply_to: "cli.codex/my-repo@laptop"
```

A transport delivers it to `gpu-box`, whose bus files it in `inbox/claude/` with origin `gateway:laptop`, and archives the sender's copy as `forwarded`. If `gpu-box` refuses it for good, the transport archives it as `undeliverable` with the reason, and the sender sees an undeliverable notice ([gateway.md §9](gateway.md#9-undeliverable-notices)).

### 5.4 Example: a retraction

The sender changes its mind before the recipient acts:

```text
inbox/claude/ → archive/2026-12/   status: "retracted"   retraction_reason: "Sent to the wrong project"
```

A session waiting on the message wakes with `retracted` ([§7](#7-wait)).

## 6. rsvp

`rsvp` tells the recipient what the sender expects, and tells the bus which mail asks for work.

| Value | The sender | Effect on the bus |
| :--- | :--- | :--- |
| `yes` | Expects a reply | A sender's reply wait reads and archives the reply when it arrives ([§7](#7-wait)) |
| `optional` | Accepts a reply if one is needed | None |
| `no` | Expects no reply: an FYI, a hand-off, or a closing note | A request sent without a ticket and with `rsvp: no` never spends an endorsement ([§9.3](#requests-sent-without-a-ticket)) |
| absent | Did not say | Treated as a request for work by endorsements; no reply wait archiving |

A recipient SHOULD close mail with `rsvp: no` instead of replying to it.

## 7. Wait

A session that sent a request can wait for it to end without polling the inbox. A wait reads the bus and changes nothing, except that a reply wait archives a reply it was asked for, as described below.

A wait names a message (by `id`, `thread_name` or `thread_id`) and a condition:

| `until` | Wakes on |
| :--- | :--- |
| `done` (default) | A reply, or the message archived with a status other than `forwarded` |
| `closed` | The message archived with a status other than `forwarded` |
| `reply` | A reply, or the message archived as `rejected` or `undeliverable` |

Every condition also wakes on a retraction. The events are:

| Event | When |
| :--- | :--- |
| `replied` | A message names the target in `in_reply_to`, or is in the target's thread and was written after it. Mail from the waiting sender itself does not count, unless the target was addressed to the sender |
| `closed` | The target is in the archive with a status other than `forwarded` and `retracted` |
| `retracted` | The target is in the archive as `retracted` |
| `timeout` | The wait's time ran out |

`forwarded` is not an end: the message reached another bus, and the reply comes later. A wait on a message that left the outbox for another bus keeps waiting for the reply. A wait on a local message that disappears from every state wakes `closed` with status `unknown`.

When the target was sent with `rsvp: yes`, the reply is addressed to the waiting session, the reply is in an inbox, and the reply does not itself ask for a reply, the wait archives the reply as `completed` with `read_at`, and returns its body. The session reports the answer to its owner instead of leaving it unread.

A wait on a sender (`wait --from`, MCP `amail_wait` with `from`) wakes on the oldest unread message in the waiter's inbox whose `from` matches the given address, by the spender rule of [§9.2](#92-who-may-spend). It archives nothing.

Events and the reference implementation's extra events (subagent runs and the administrator's poke) are listed in [mcp.md](mcp.md#amail_wait); the command line's exit codes are in [docs/CLI.md](../CLI.md).

## 8. Origins

A message's headers are stated by whoever wrote them. The **origin** records how a message reached this bus, so a session can weigh it and the bus can refuse to act on it automatically.

- Mail a session sends on this bus has no origin.
- Mail filed by the receive operation or a relay's post MUST get an origin label, recorded by the receiving bus outside the message file and before the message is written. The message file is not changed to carry it.
- A label is 1 to 120 printable characters with no control characters. The receive operation refuses a message whose label is not, and files nothing.
- A bus MUST show the origin with the message wherever it shows the message (as `via` in listings, reads and checks).
- A bus MUST NOT start an agent on a message that has an origin, and MUST NOT let anything but its owner's approval or an endorsement act on it.

Two label prefixes say the transport authenticated the sending node, and mail with one of them can spend a ticket. So can mail from a session a hosted bus admitted, where the receiving bus's owner enabled it ([§9.4](#94-between-nodes)):

| Label | What the transport verified | Spends a ticket |
| :--- | :--- | :--- |
| `gateway:<node>` | `<node>` is a member of the owner's fleet, identified by the network the transport runs on | Yes |
| `ssh:<node>` | The sender's SSH key is the one the receiving account pins to `<node>` | Yes |
| `hosted:<bus>/<credential id>/<admission id>` | The hosted bus `<bus>`, which admitted the writing session ([hosted.md §2.3](hosted.md#23-peers)) | Under the owner's opt-in ([§9.4](#94-between-nodes)) |
| any other (`relay:…`, `guest:…`, `hosted:` without an admission id, a relay's name) | What that transport or relay states | No |

A transport MUST use an authenticated prefix only when it verified the node, and then MUST pass the same node as the sender node guard ([gateway.md §4](gateway.md#4-the-receive-operation)), or as the sending bus when the sender is one of that bus's per-session nodes ([gateway.md §13.5](gateway.md#135-mail-from-a-peers-per-session-node)). `gateway:any` and `ssh:any` authenticate nothing.

Within one bus, an address is stated, not proven; the bounds that apply are set out in [ENDORSEMENTS.md](../ENDORSEMENTS.md#what-an-address-proves).

## 9. Endorsements and tickets

An endorsement lets the owner approve work before the request arrives, in the session that will do it. A request that matches is acted on without a second visit. Endorsements live on the minter's bus only; another bus sees only a request's `ticket` header and the origin it arrived with. [ENDORSEMENTS.md](../ENDORSEMENTS.md) explains the design and the owner's side; this section states the rules a bus enforces.

### 9.1 The endorsement

| Field | Rule |
| :--- | :--- |
| `id` | `end_<YYYYMMDD>-<HHMMSS>_<8 hex>` |
| `minter` | The minting session's address, as the bus derives it. A caller cannot name another minter |
| `spender` | The address whose requests may spend it ([§9.2](#92-who-may-spend)) |
| `words` | The owner's description of the endorsed work, at most 2,000 characters |
| `tickets` | 1 to 100 single-use tickets; or **standing**: any number until it ends, optionally capped by `max_requests` |
| `expires_at` | One minute to 7 days after minting. An extension moves it later, at most 7 days from the extension |
| `stale_after` | How long the minter may go without a heartbeat before askers stop seeing its tickets (default 30 minutes) |
| spend codes | Optional; one per ticket ([§9.5](#95-spend-codes)) |
| `accepts_attachments` | Whether a request with attachments may spend it (default no) |

An endorsement is **live** until it is revoked, expires, or has no tickets left; each ends it for good. A live endorsement is **stale** while its minter has had no heartbeat for `stale_after`; a stale endorsement offers nothing to askers, and its claim takes nothing. The minter's claim poll, its reply to a claimed request and its close of one are heartbeats. Any session may revoke any endorsement, since revoking only removes authority.

Only the minting session claims. The reference implementation brands an endorsement with the minting session's process; how a bus tells one session from the next at the same address is implementation-defined.

### 9.2 Who may spend

A spender is an address, and a part it leaves out is not compared. A request's `from` matches the spender when its harness is the spender's, and its UI, scope and node equal the spender's wherever the spender names them. A spender with no node, or with this bus's node, means this bus. `@any` means this bus or any node a transport delivers from with an authenticated origin.

A request reaches the minter when its `to` names the minter's harness and scope, and the minter's UI or none.

### 9.3 Claiming

The minter's claim looks in its inbox, oldest first, for a request it may take, under one lock with the ticket count so two claims never spend one ticket. A **ticketed** request names the endorsement in `ticket`. The claim takes it only when all of these hold; otherwise the request is **held**: it stays in the inbox for the owner's approval, and the claim reports why.

- The endorsement is live and not stale.
- The request has no origin, or one that [§9.4](#94-between-nodes) lets spend: an authenticated one whose node is the node in `from`, or an admitted hosted session's under the owner's opt-in.
- `from` matches the spender, and `to` reaches the minter.
- Where the endorsement has spend codes, a code is bound to this request.
- Where the request has attachments, the endorsement accepts them.

A claim records the spend first, then moves the message to processing. After a crash between the two, the next claim finishes the move without spending again.

#### Requests sent without a ticket

An endorsement without spend codes also covers a **plain** request: no `ticket` header, no `in_reply_to`, `rsvp` other than `no`, not released before ([below](#release)), and arrived on this bus after the mint. Arrival is measured on the minter's clock: when the transport filed it, or for local mail its `sent_at`. It must pass the checks above. The claim spends a ticket on it and marks the result untagged. A plain request that fails a check is ordinary mail.

#### Release

A minter that finds an untagged request outside the owner's words **releases** it: the ticket comes back, the message returns to the inbox without its pick-up headers, and the bus records the release with its reason against that endorsement, so no claim takes it again under any endorsement. A ticketed request is never released, because its sender chose to spend.

#### Replies

A request claimed under an endorsement is answered to its `from` only. The bus MUST ignore its `reply_to` and refuse any other recipient, and mail sent in reply to it MUST NOT carry a ticket.

### 9.4 Between nodes

A ticket minted on another bus cannot be checked by the asker's bus. The asker's bus writes `ticket` (and `spend_code`, [§9.5](#95-spend-codes)) into the request and spools it; the minter's bus checks everything at claim. A claim takes a request from another node only when its origin is `gateway:<node>` or `ssh:<node>`, its `from` names that same node, and the spender names that node or `any`; or when it comes from an admitted hosted session, as below. Mail from a relay or a guest origin never spends a ticket, `any` included.

**Hosted mail.** Mail from a hosted bus whose sender is valid spends a ticket when both of these hold; any other hosted mail never spends one ([hosted.md §2.3](hosted.md#23-peers)):

- Its origin is `hosted:<bus>/<credential id>/<admission id>`: the host admitted the writing session.
- The receiving bus's owner enabled spends from `<bus>`. The setting is the owner's, per hosted bus, and off until set. A bus MUST refuse to enable it for its own node, `any`, a relay's node, or a node mail arrived from through `gateway:` or `ssh:`. A transport's peer may be enabled, since the transport that carries a hosted bus may list it. A bus MUST NOT let a message or an MCP tool turn it on, and where the owner set a PIN that guards minting, turning it on takes that PIN too.

The spender then matches `from` as it does for mail from `gateway:<node>` or `ssh:<node>`, so an endorsement for `claude/my-repo@any` serves an admitted `cli.claude/my-repo@cloud-08bdbfaaaa6c41e2`. The claim records the admission id with the spend.

**Sender validation.** A hosted bus names each session by a node of its own, and only the transport can check that a node is one of them, against the hosted bus's node table ([gateway.md §13.5](gateway.md#135-mail-from-a-peers-per-session-node)). So a receiving bus MUST refuse a spend from hosted mail unless both of these hold:

- The transport vouched for the node: it gave receive `<bus>` as the sending bus and `from`'s node as the expected sender node ([gateway.md §4.1](gateway.md#41-inputs)). The receiving bus records both with the origin.
- `from` names a node other than `<bus>` itself (which all of that bus's sessions share) that the receiving bus knows from no other origin: its own node, `any`, a node a relay's manifest names (one the bus refused to load included), a transport's peer, or a node mail arrived from through any origin other than `hosted:<bus>`. An alias's target is a name the owner typed for a recipient, not evidence of where a node lives, so it is not among them. A bus keeps the nodes mail arrived from past the messages that brought them, since a node it forgets reads as unknown.

The refusal SHOULD say which check failed, and for a known node, which origin it belongs to. Together the checks keep a hosted bus from spending as a node of the owner's fleet: the first rests on the transport's table, the second on what the receiving bus has seen.

Asking another node which tickets it offers is a ticket lookup, carried by the transport ([gateway.md §8](gateway.md#8-ticket-lookups)).

A receiving bus MUST refuse a `ticket` header on mail delivered without an origin (the reference's `receive --local`), so a file delivered by hand cannot spend.

### 9.5 Spend codes

A spend code names the one conversation the owner means to serve among the sessions a spender matches. It is addressing, not authentication.

- Codes are 6 characters of Crockford base32 (`0-9`, `A-Z` without `I`, `L`, `O`, `U`), shown as `XXX-XXX`; 12-character codes are also accepted. Case and dashes do not matter. The bus stores a salted hash of each code, never the code.
- On one bus, the send binds the code to the request in the endorsement record; the code is never written into the message.
- To another node, the code travels in the spooled request's `spend_code` header. The receiving bus, for mail with a `ticket` and an origin that [§9.4](#94-between-nodes) lets spend, binds the code to that ticket. The origin is checked as the claim checks it: an authenticated label whose node `from` names, or an admitted hosted session's, under the owner's opt-in, from a node the transport vouched for and that passes sender validation. So forged mail delivered first cannot hold the code the real sender needs. The receiving bus then MUST remove every `spend_code` line before it files the message. A wrong code is dropped, and the claim holds the request. A code on mail with any other origin is removed and never bound. A request the claim holds gives back the code bound to it, so a request that cannot spend never uses up the code the owner handed to another session.
- A move of the sender's copy into the archive removes its `spend_code` header, delivered or not ([§5.1](#51-transitions) notes the reference's retract).

## 10. Attachments

A message can carry files and folders. The message stays under the size limit and records each attachment's size and SHA-256; the files travel beside it. A session never reads a message whose files are partial or changed, because the receiving bus files the message only once every file matches what the message declared.

`attachments` is a JSON array on one line. Each entry:

| Field | For | Meaning |
| :--- | :--- | :--- |
| `name` | both | Unique in the message; the name the attachment is filed under |
| `path` | both | On the sender's bus, the sender's path. After delivery, the receiving bus's copy |
| `origin_path` | both | After delivery from another node, the sender's `path` |
| `kind` | both | `file` or `dir` |
| `bytes` | both | A file's size; for a folder, the sum of its files' sizes |
| `sha256` | both | A file's digest, lowercase hex; for a folder, the digest of its manifest's exact bytes |
| `files` | `dir` | How many files the folder holds |
| `manifest_bytes` | `dir` | The size of the folder's manifest |

A folder's **manifest** is one JSON object per line, `{"path": "<relative, / separated>", "bytes": n, "sha256": "<hex>"}`, sorted by path. Its digest in the header binds it.

**Names.** An attachment's `name`, and every path in a manifest, is one or more segments of letters, digits, `.`, `_`, `-` and space, joined by `/`. No segment is empty, `.` or `..`, ends in a dot or a space, or is a Windows device name. No two entries differ only in case, no entry is both a file and a folder, and none is longer than 200 characters. A receiving bus MUST apply these rules again, because a peer need not have checked them.

**On one bus** nothing is copied: the recipient reads the sender's path, and the size and digest say whether the file changed since it was sent.

**Between buses** the files are staged on the receiving bus before the message is delivered ([gateway.md §10](gateway.md#10-attachment-staging)). A received file MUST NOT be executable, and is untrusted data like the body.

**From a relay**, the relay's post names each file it delivers; each is at most 65,536 bytes.

A bus MUST NOT accept a file into a message by following a symbolic link or junction, and SHOULD refuse to attach files whose names mark them as secrets (`.env`, private keys, credential files). The reference implementation's secret-name list is implementation-defined ([CLI.md](../CLI.md#attachments)).

## 11. Duplicates and idempotency

### 11.1 One id, one message

A bus holds at most one message per `id`, across all four states. The receive operation looks the id up before it writes anything:

| The bus already holds that id | Outcome |
| :--- | :--- |
| No | The message is filed |
| Yes, delivered through the same origin label | Success, marked duplicate; nothing is written. A transport retrying after a lost answer gets the same result |
| Yes, with another origin, or as local mail, while this delivery has an origin | Refused: it is a different message, not a retry |
| Yes, and this delivery has no origin | Success, marked duplicate; nothing is written |

The lookup is by `id` only, never by file name or thread. Because the origin is recorded before the message is written, a retry after a failed write finds the origin and files the message.

### 11.2 Headers that route or identify

A receiving bus MUST refuse a message in which any key appears more than once. A transport that checks the first copy while a parser keeps the last would otherwise let a message claim one sender and be stored as another. It MUST also refuse a message in which any of `protocol`, `id`, `from`, `to`, `reply_to`, `ticket`, `spend_code` or `attachments` is written with text around its key (` from:`, `from :`).

For the same reason a receiving bus MUST refuse frontmatter holding a character that another line splitter treats as a line end: a carriage return not followed by a line feed, vertical tab, form feed, U+001C–U+001E, U+0085, U+2028 or U+2029.

### 11.3 Retried sends

A sender that retries a send after a timeout would otherwise deliver it twice. A bus SHOULD accept a request id with a send: a repeat of the same (sender address, request id) within 7 days returns the first message instead of writing a second. A request id is 1 to 128 characters from letters, digits, `.`, `_`, `:` and `-`.

A relay's post files a message once however many carriers post it, by the `id` check above and a short exclusive claim on the id while it is being filed.

## 12. Concurrency

A bus is read and written by many sessions and transports at once. A conforming bus guarantees what a reader can observe:

- A message appears in a state only complete. A writer MUST publish a message atomically (in the reference, a hidden temporary file renamed into place), and readers MUST ignore files that are not published messages.
- A message moved into the archive never appears there without its new status.
- A message being moved MAY be visible in neither state for a moment. A reader that finds a message missing SHOULD look again before it reports it gone; the reference `wait` does.
- A message moved to processing MAY be visible there for a moment before its `picked_up_at` header is added.
- Two writers moving one message never both succeed ([§5.1](#51-transitions)).
- Updates to the bus's own records (origins, endorsements, the lease, undeliverable notices) are serialized, so concurrent writers never lose an entry.

## 13. Limits

| Limit | Value |
| :--- | :--- |
| Message file | 65,536 bytes, frontmatter and body |
| Origin label | 1–120 printable characters |
| Request id | 1–128 characters |
| Attachments of one message | 1 GiB and 10,000 files by default; each bus sets its own ([gateway.md §10.4](gateway.md#104-limits)) |
| A relay's attached file | 65,536 bytes |
| Endorsement | 1–100 tickets; expiry 1 minute to 7 days; words up to 2,000 characters |
| Node table | 4,096 nodes, 4 aliases per node (active and held), 256 reserved names, 262,144 bytes ([gateway.md §13.2](gateway.md#132-the-table)) |
| Node aliases of one per-session node | 4, counting names it released within their hold ([hosted.md §9](hosted.md#9-node-aliases)) |

A message over the size limit is refused, never truncated.

## 14. Undeliverable notices

When a transport archives mail as `undeliverable`, the sender's bus MUST record a notice for the sender: the message's id, sender, recipient, subject, thread and the reason. The sender's next mail check shows it once and marks it seen. A bus MAY also show unseen notices in a check that does not mark them.

## 15. The journal

A bus MAY keep a journal: an append-only record of every message event. Interoperation does not depend on it, so it is not part of the protocol. The reference implementation keeps one by default, hash-chained, with every version of every message's text ([JOURNAL.md](../JOURNAL.md)). A hosted bus SHOULD keep an equivalent record of who did what to which message, since its owner cannot inspect its storage directly ([hosted.md §5](hosted.md#5-retention)).
