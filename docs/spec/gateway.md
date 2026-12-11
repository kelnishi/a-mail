# The gateway protocol

A bus never talks to another bus directly. Mail for another node waits in the sender's outbox, and a **transport** (gateway) the owner runs carries it into the receiving bus. The transport can be any program that moves bytes between machines, so the protocol fixes the two ends instead of the wire: what a bus offers a transport on the sending side, and what the receiving bus checks before it files mail it did not write. A bus that keeps both ends interoperates with every transport, and a transport that keeps them works with every bus.

[docs/RECEIVE-CONTRACT.md](../RECEIVE-CONTRACT.md) binds this protocol to the reference command line (`amail receive`, `amail stage`, `amail transport`, `amail list --lease`, `amail move --lease`) and gives the exit code of each error class. Terms follow [README.md](README.md#roles); message rules follow [bus.md](bus.md).

## 1. The parts

| Part | Side | Operations |
| :--- | :--- | :--- |
| Outbox drain | Sending bus | List pending mail; mark it forwarded or undeliverable ([§3](#3-draining-the-outbox)) |
| Receive | Receiving bus | Check and file one message ([§4](#4-the-receive-operation)) |
| Attachment staging | Receiving bus | Open, query, write and drop the files a message declares ([§10](#10-attachment-staging)) |
| Transport lease | Sending bus | Decide which one transport drains the outbox and answers ticket lookups ([§7](#7-the-transport-lease)) |
| Ticket lookup | Both | Ask another node which endorsements a session may spend ([§8](#8-ticket-lookups)) |
| Node table | Both | Publish the nodes a bus serves and their aliases; store a copy of each peer's ([§13](#13-node-tables)) |

A transport authenticates the peer it talks to by whatever means its network provides. The protocol does not define that step; it defines what the transport then tells the receiving bus about it ([§5](#5-origin-labels)).

## 2. The message as carried

A transport MUST carry the message file's bytes unchanged: the bytes it read from the sending bus's outbox are the bytes it hands to the receiving bus. The receiving bus stores them as received, compares them across retries, and hashes them for attachment staging, so a transport that re-encodes text, converts line ends or reorders headers breaks those checks.

The message as carried:

- names the destination node in `to`, and the sending node in `from` and `reply_to` ([bus.md §4.6](bus.md#46-addresses-between-nodes));
- carries `protocol` ([README.md](README.md#protocol-versions));
- MAY carry `ticket` and `spend_code` ([bus.md §9.4](bus.md#94-between-nodes));
- MAY carry `attachments`, whose files travel through staging before the message is delivered ([§10](#10-attachment-staging)).

## 3. Draining the outbox

The sending bus holds mail for node `<node>` in that node's outbox until a transport reports what happened to it. Only the transport that holds the lease drains ([§7](#7-the-transport-lease)), so two transports never carry one message twice.

1. **List.** The bus returns every message in the outbox, with: `id`, `target_node` (the destination node), the path or handle to read its bytes, `size` in bytes, `from`, `to`, `subject`, `created_at`, `state`, and, for a message with attachments, its `attachments` entries (for a folder, where its manifest is). A hosted bus adds `credential_id`, and `admission_id` for a message an admitted session sent, both recorded when the message was sent and never changed ([hosted.md §2.3](hosted.md#23-peers)). A list with a token that is not the current holder's is refused with the lease error ([§6](#6-error-classes)).
2. **Carry** each message to the bus that serves its `target_node`: a node the transport is configured to reach, or a node in a peer's node table, which names the bus that serves it ([§13](#13-node-tables)). Stage its attachments first ([§10](#10-attachment-staging)), then call receive.
3. **Mark** the outcome on the sending bus:

| Receive answered | The transport | The sending bus |
| :--- | :--- | :--- |
| Filed, or already filed (duplicate) | Archives the message `forwarded` | Removes any `spend_code` header from its copy |
| A permanent refusal | Archives it `undeliverable`, with the refusal's reason | Records an undeliverable notice for the sender ([§9](#9-undeliverable-notices)) |
| A temporary failure, or no answer | Leaves it in the outbox and tries again later | Nothing |

Each mark carries the lease token and is refused, with nothing moved, when the token is not current. A transport SHOULD give up on a message it cannot deliver, and archive it `undeliverable` with the reason, rather than retry it forever; when to give up is implementation-defined. For a message with attachments, the clock is progress, not age: a transport gives up after an hour in which the peer stayed unreachable or staging held no more bytes than before.

Mail in the outbox is not ordered. A transport MAY carry messages in any order and in parallel.

## 4. The receive operation

Receive files one message from another bus into the receiving bus's inbox. It never runs anything the message contains, starts no agent, and takes no shell argument from the message.

### 4.1 Inputs

| Input | Required | Meaning |
| :--- | :--- | :--- |
| The message | Yes | The bytes as carried, at most 65,536 |
| Origin | Exactly one of the two | A label ([§5](#5-origin-labels)) recorded as the message's origin |
| Local delivery | | No origin: the message is delivered as if sent on this bus. Only for a caller on this machine; a transport MUST pass an origin |
| Expected node | No | The node `to` must name, on a bus that serves one node. Default: the receiving bus's own node. A caller MAY waive the check explicitly |
| Expected sender node | No | The node `from` must name. A transport that authenticated its peer MUST pass the peer's node, or, for mail from one of the peer's per-session nodes, that node after checking it against the peer's table ([§13.5](#135-mail-from-a-peers-per-session-node)) |
| Sending bus | With a per-session sender node, on a bus that advertises `node_tables: true`; for hosted mail that is to spend a ticket | The peer's `bus`. A bus that holds node tables MUST be given it for a per-session sender node, refuses the message without it (check 10), and checks the node against that bus's stored table ([§13](#13-node-tables)). A bus that holds none keys staging by it ([§10.4](#104-limits)) and records it with the origin: mail labelled `hosted:<bus>` spends a ticket only when the sending bus is `<bus>` ([bus.md §9.4](bus.md#94-between-nodes)). A transport passes it wherever the binding takes one |
| Allow unregistered | No | Waives the registered-harness check |

The origin is required because a transport that forgot it would deliver mail the bus treats as local, which a session may act on without its owner.

### 4.2 Checks

The receiving bus makes these checks in this order, and files nothing when one fails. Each failure is a permanent refusal unless the table says otherwise.

| # | Check | Refused when |
| :--- | :--- | :--- |
| 1 | Size | Over 65,536 bytes (too large) |
| 2 | Encoding | Not valid UTF-8 |
| 3 | Frontmatter shape | A key repeated, a routing key padded, or a forbidden line-end character ([bus.md §11.2](bus.md#112-headers-that-route-or-identify)); no `---` block |
| 4 | Protocol | `protocol` malformed, or a version this bus does not accept ([README.md](README.md#protocol-versions)); the reason names both versions |
| 5 | Ticket on local delivery | A `ticket` header with no origin |
| 6 | `id` | Missing, empty, or holding `/`, `\` or `..` |
| 7 | `to` | Missing or not an address |
| 8 | `from` | Missing or not an address; or its harness or UI part is `admin` |
| 9 | Node guard | On a bus that serves one node: `to` does not name the expected node, unless the caller waived it. On a bus that serves several: `to` does not name a live node it serves. On either, `to` names no node or names an alias |
| 10 | Sender node guard | `from` does not name the expected sender node. On a bus that holds node tables, with no sending bus given: a stored table lists the node as one of its bus's per-session nodes. With a sending bus given, on a bus that holds node tables: its record for that bus has no table, so that bus serves only its own node; or that bus's stored table ignores the node for a collision ([§13.3](#133-storing-a-peers-table)). Two cases are `table_behind` instead, which the transport may retry ([§13.5](#135-mail-from-a-peers-per-session-node)): this bus holds no record for that bus, or its stored table does not list the node |
| 11 | Registered harness | `to`'s harness ([bus.md §4.2](bus.md#42-resolving-the-agent-part)) is not registered on this bus, unless waived |

The protocol check comes before every field check, so mail from a newer bus is refused for its version rather than for a field the older bus reads differently.

### 4.3 Filing

When every check passes:

1. **Duplicates.** The bus looks the `id` up across all its states and answers as [bus.md §11.1](bus.md#111-one-id-one-message) says. A duplicate writes nothing and also drops any staging for that id.
2. **Attachments.** For a message from another node that declares attachments, the bus verifies and moves the staged files ([§10.5](#105-receiving)); a failure here files nothing. A message whose `from` names this bus's own node, or no node, keeps its entries as written: they point at the sender's paths on this machine.
3. **Spend code.** A `spend_code` header is bound to the message's ticket when the origin is authenticated ([bus.md §9.5](bus.md#95-spend-codes)), and every `spend_code` line is removed from the text.
4. **Origin, then message.** The bus records the origin, keyed by `id`, then writes the message to the inbox of `to`'s harness. Recording the origin first means a retry after a failed write finds it and files the message as the same delivery.

The stored message is the bytes as carried, except that `spend_code` lines are removed and attachment paths are rewritten to the received copies.

### 4.4 The result

| Field | Meaning |
| :--- | :--- |
| `id` | The message's id |
| `duplicate` | `true` when the bus already held it |
| `state` | Where it is (`inbox/<harness>` for a new delivery) |
| `agent` | The harness whose inbox holds it |
| `node` | The node `to` names, which this bus serves |
| `via` | The origin recorded |
| `path` | Where it is stored (informative) |
| `spend_code_bound` | Present when the message carried a code: whether it was bound |
| `attachments_dir` | Present when it carried attachments: where the files are |

## 5. Origin labels

The transport names the origin, and the receiving bus records it and shows it with the message ([bus.md §8](bus.md#8-origins)). Two prefixes claim that the transport authenticated the sending node, and they let a request spend a ticket. A hosted bus's label for a session its host admitted lets one spend too, where the receiving bus's owner enabled it:

| Label | The transport verified | Spends a ticket |
| :--- | :--- | :--- |
| `gateway:<node>` | `<node>` is a member of the owner's fleet, identified by the network the transport runs on | Yes |
| `ssh:<node>` | The sender's SSH key is the one the receiving account pins to `<node>` | Yes |
| `hosted:<bus>/<credential id>/<admission id>` | The hosted bus `<bus>`; it names the credential the writer used and the admission of the writing session ([hosted.md §2.3](hosted.md#23-peers)) | Only where the receiving bus's owner enabled spends from `<bus>`, from a node the transport vouched for and no other origin claims ([bus.md §9.4](bus.md#94-between-nodes)) |
| anything else | Whatever that transport states | No |

A transport that uses either prefix MUST pass the same node as the expected sender node, or as the sending bus when the sender is one of that peer's per-session nodes ([§13.5](#135-mail-from-a-peers-per-session-node)), so a message cannot claim a sender on another machine. A transport that cannot say what it verified MUST use another prefix. A hosted bus's mail is labelled as [hosted.md §2.3](hosted.md#23-peers) says.

## 6. Error classes

Every refusal falls into one class, and the class tells the transport what to do. The reference command line reports each as an exit code ([RECEIVE-CONTRACT.md](../RECEIVE-CONTRACT.md#output-and-exit-codes)); another binding MUST keep the classes distinct.

| Class | Raised by | Means | Transport action | Reference exit |
| :--- | :--- | :--- | :--- | :--- |
| `rejected` | receive, stage, mark | The message fails a check: malformed, a guard, an unsupported protocol, an id taken by another message | Do not retry. Archive `undeliverable` with the reason | `1` |
| `usage` | any | The call itself is wrong (arguments, a stage id that is not portable) | Do not retry; the transport is at fault | `2` |
| `temporary` | any | I/O failure, a lock held too long, a stream that ended early | Retry | `3` |
| `too_large` | receive, stage | Over the message limit, or over the receiving bus's per-message attachment limits | Do not retry. Archive `undeliverable` | `4` |
| `attachments_missing` | receive, stage | Staging not opened, opened with other message bytes, a file missing or short, or a write offset past the bytes held | Carry what is missing ([§10](#10-attachment-staging)), then try again | `5` |
| `attachments_invalid` | receive | A staged file fails its size or digest, or a manifest fails | Do not retry; the bus has dropped the staging. Archive `undeliverable` | `6` |
| `staging_full` | stage | This sender's staging cap, or the bus's total, is reached | Retry later | `7` |
| `lease` | list, mark, take, node_table, node_table_drop | The token is not the current holder's, or another transport holds the lease | Stop draining; keep receiving; try to take the lease again later | `10` |
| `rejected` from `node_table` | node_table | A malformed `peer`, a flag that disagrees with the table, a table whose `bus` is not the peer, a malformed or repeated name, a table over its limits, or a different table under the stored `serial` ([§13.3](#133-storing-a-peers-table)) | Do not store; tell the owner | `1` |
| `table_behind` | receive, stage | This bus holds no record for the sending bus, or its stored table does not list `from`'s node. The answer carries `serial`, the stored table's serial or null | Retry while `serial` is null or below the one in which the transport found the node, within the bound of [§13.5](#135-mail-from-a-peers-per-session-node); otherwise archive `undeliverable` | — (the reference holds no node tables) |

A refusal's reason is one line of text a person can act on. A bus MUST NOT put the message body in it.

## 7. The transport lease

Two transports draining one outbox race to send and archive the same message, and two answering ticket lookups answer for different carriers. So the sending bus records which transport is in charge: one at a time holds the **lease**, keeps it with a heartbeat, and the bus decides who yields. The lease covers draining the outbox and answering ticket lookups. Receiving needs no lease: any transport may deliver, and a message already filed is dropped by its `id`.

### 7.1 Operations

| Operation | Input | Answer |
| :--- | :--- | :--- |
| **take** | Transport name (`^[a-z0-9][a-z0-9_-]{0,31}$`), TTL (15–1,800 seconds, default 90), optional ticket lookup command | Granted: `granted: true`, `name`, `token`, `epoch`, `renew_every`, `order`, `holder`, `protocol`, `protocols`, and `node_tables` with `node_table` where the bus implements [§13](#13-node-tables). Refused: the `lease` class, with `granted: false`, `name`, `order`, `holder`, `protocol`, `protocols`, `node_tables` and `node_table` as above, and no token |
| **release** | Token | `released: true`, `name`, `epoch`; or `released: false` and a reason when the token is not current (not an error) |
| **status** | — | `holder`, `order`, `ticket_lookup` (`source`, `argv`), recent `history`, `protocol`, `protocols`, and `node_tables` with `node_table` where the bus implements [§13](#13-node-tables) |

`holder` is `name`, `epoch`, `since`, `heartbeat_at`, `expires_at`, `ttl`, `lookup` and `fresh`, or null when no transport has held the lease. `protocol` is the bus protocol the bus writes and `protocols` the versions it accepts, so a transport learns both before it carries anything.

### 7.2 Who holds it

| Situation | Outcome |
| :--- | :--- |
| No holder, or the holder's heartbeat is older than its TTL | Any take is granted, with a new epoch and token |
| The take names the holder's own name | Renewed: same token and epoch, new heartbeat and TTL; a lookup given replaces the stored one |
| The owner's order ranks the taker above the holder | The taker pre-empts; the old token stops working |
| Otherwise | Refused; nothing is written, so a lower-ranked transport may repeat the take at every interval |

The owner's **order** is a list of transport names, highest first. Names absent from it rank after every name in it, equal among themselves. The reference transport's name, `ssh`, ranks after every other name unless the order lists it.

### 7.3 Heartbeat and fencing

A transport renews every `renew_every` seconds (a third of the TTL, at least 5). A list, mark, node_table or node_table_drop with the current token also counts as a renewal. The TTL sets how long mail waits after a holder stops without releasing; correctness comes from fencing, not from the TTL.

A list or mark with a token that is not current is refused with the `lease` class and moves nothing, and its answer names the holder, its expiry and epoch. A transport that loses the lease in the middle of a carry therefore cannot archive what the new holder carries; at worst a message is carried twice and dropped by `id` at the receiver.

The token fences; it is not a secret, and the lease grants no permission. A bus MUST NOT treat a token as authentication.

### 7.4 A transport's life cycle

1. At start, take the lease with its name, TTL and lookup command.
2. While it holds the lease, drain with the token and renew on a timer.
3. On a `lease` refusal from take, list, mark, node_table or node_table_drop: drop the token and stop draining. Keep receiving and answering other nodes' lookups. Try to take again at each renewal interval.
4. When the owner turns it off, release. A restart need not release: the same name renews.

## 8. Ticket lookups

A session on one node cannot read another bus's endorsements, so it asks through the transport that carries mail there ([bus.md §9.4](bus.md#94-between-nodes)).

- The transport holding the lease offers a lookup command when it takes the lease, so the command in force belongs to the transport carrying the mail. The owner MAY override it. A lapsed holder's command is not used.
- The asking bus runs it as `<command…> <node> --for <the asker's address, without a node>`, with no shell, and waits at most 8 seconds. `<node>` is a node, never an alias: a bus that holds node tables resolves an alias first ([bus.md §4.7](bus.md#47-node-aliases)), and the transport routes a per-session node to the bus that serves it.
- The transport puts the question to that node. The answering bus lists the live endorsements whose spender the asker matches, naming the asking node itself from the peer the transport authenticated (`<address>@<authenticated node>`).
- The command prints one JSON object: `{"node", "endorsements", "reason"}`, where `node` is the node asked about and each endorsement's `address` is the minter's address with its node part set to the node asked about (added when the minter names none, replaced when it names one). Each endorsement carries `id`, `minter`, `words`, `standing`, `tickets_left`, `expires_at`, `requires_spend_code`, `covers_untagged` and `accepts_attachments`. A missing `covers_untagged` or `accepts_attachments` reads as `false`.
- A failure, a timeout, output that is not this object, or an empty list means no ticket, with a reason.

## 9. Undeliverable notices

When a transport archives mail `undeliverable`, the sending bus records a notice for the sender with the reason ([bus.md §14](bus.md#14-undeliverable-notices)). The reason is the receiving bus's refusal, so a protocol refusal tells the sender's owner which node to upgrade.

Closing or rejecting delivered mail on the receiving bus sends nothing back. A sender on another node learns the outcome only from a reply.

## 10. Attachment staging

A message's files travel before the message, into the receiving bus's staging area, so that receive can file the message only when every file matches what it declares. Staging is keyed by the sending node and the message id, and only the staging operations write there.

### 10.1 Carrying a message with attachments

1. **Open** staging with the message's bytes. A permanent refusal ends the carry before any file moves: archive the message `undeliverable` with the reason. A refusal whose class allows a retry (`temporary`, `staging_full`, `table_behind`) keeps the message for a later carry, as [§6](#6-error-classes) says. A duplicate answer means the receiving bus has the message; go to step 5.
2. **Have**: ask which files the message declares and how many bytes of each are held.
3. **Put** what is missing, reading each file from the held offset. Hash every file from its first byte, re-reading the held prefix locally, so a file changed since the send is caught. On a size or digest mismatch, drop the staging and archive the message `undeliverable` with a reason naming the file.
4. Repeat 2–3 until `have` reports complete. A folder's files appear once its manifest is held, so the first put carries the manifests.
5. **Receive**. `attachments_missing` sends the transport back to step 2; `attachments_invalid` archives the message `undeliverable`.

A carry can outlast the lease's default TTL, so a transport carrying attachments takes a TTL of at least 300 seconds and renews on a timer. A transport that loses the lease part-way leaves the staging for the next holder, which opens the same message (an open repeated with the same bytes changes nothing), asks `have` and resumes.

### 10.2 Operations

Every operation names the message id (portable form, [bus.md §3.1](bus.md#31-message-ids)), the origin label, the sender node that receive will be given and, for a per-session sender node, the sending bus wherever the binding takes one ([§4.1](#41-inputs)), so a transport stages only for mail from the peer it authenticated.

| Operation | Input | Does | Answer |
| :--- | :--- | :--- | :--- |
| **open** | The message bytes | Makes receive's checks without filing, records the message's digest and declared files, and reserves their total against the staging caps. Repeating it with the same bytes changes nothing; other bytes under the same id are refused | `have`'s answer with `duplicate: false` and `reserved`; or `{"id", "duplicate": true}` |
| **have** | — | Lists the declared files with sizes and bytes held | `{"id", "complete", "files": [{"name", "path", "bytes", "held"}]}`; a folder's manifest is a row with `manifest: true` and `path` null |
| **put** | A stream of records ([§10.3](#103-the-put-stream)) | Writes each record's bytes | `have`'s answer for the files it touched |
| **drop** | — | Removes the staging and releases its reservation | `{"id", "dropped"}`; dropping nothing succeeds with `dropped: false` |

`have` and `put` before `open` are `attachments_missing`.

### 10.3 The put stream

A stream is a sequence of records. Each record is one JSON header line of at most 4 KiB, `{"name", "path", "offset", "bytes"}`, followed by exactly `bytes` raw bytes. `path` addresses a file inside a folder; `name` with `"manifest": true` addresses a folder's manifest. The stream ends with `{"end": true}`.

- A record's `offset` may be at most the bytes held for its file. Bytes before the held count are skipped and the rest appended, so resending a chunk changes nothing.
- An offset past the held count is refused as `attachments_missing`, with the held counts in the answer, so the transport realigns in one call.
- A record may not write past the size the message declared (`rejected`).
- A stream that ends inside a record keeps what arrived and is `temporary`.

### 10.4 Limits

Each receiving bus sets its own limits. The reference implementation's defaults:

| Limit | Default | Refused as |
| :--- | :--- | :--- |
| One message's attachments | 1 GiB | `too_large` at open |
| Files in one message, counting manifest lines | 10,000 | `too_large` at open |
| Staging reserved for one sender: the sending bus where it is given, the hosted bus a `hosted:<bus>` label names, otherwise the sending node. So a peer that serves per-session nodes shares one cap across its sessions | 4 GiB | `staging_full` |
| Staging reserved on the bus in all | 16 GiB | `staging_full` |
| Staging for a message that never arrived | removed after 24 hours | — |

Caps count what `open` reserved, not what has arrived, so a peer cannot exceed its cap by opening many messages.

### 10.5 Receiving

For a message that declares attachments, receive needs an `open` for its id with the same message digest. Without one, or when the open recorded other message bytes, receive refuses with `attachments_missing`: the transport drops the staging, opens it with this message, carries the files and delivers again. Then:

1. Each file is present, of the declared size and digest; a folder's manifest matches its digest, and every file it lists matches its line. Any mismatch is `attachments_invalid`, and the staging is dropped.
2. The files move into the bus's attachment store for that message id.
3. Each entry's `path` is rewritten to the received copy, with the sender's path kept as `origin_path`. The message is filed, and the staging and its reservation are released.

A crash between the move and the filing leaves the files in place and the message unfiled; the retry checks them again and files the message. Received files are not executable.

A bus MUST NOT follow a symbolic link, junction or other reparse point inside its staging area, and refuses an entry there that is one (`rejected`).

## 11. Duplicates and retries

Every step is safe to repeat. Receive of a message already filed through the same origin answers `duplicate: true` and writes nothing ([bus.md §11.1](bus.md#111-one-id-one-message)); open with the same bytes changes nothing; put skips bytes already held; drop of nothing succeeds. A transport that is unsure whether a step happened repeats it.

An `id` already held with another origin is `rejected`, because it is a different message, not a retry.

## 12. Protocol versions across a gateway

The sending bus writes its protocol into every message, and the receiving bus refuses a version it does not accept ([README.md](README.md#protocol-versions)). A transport learns the receiving bus's versions from that bus's `protocols`, in its lease handshake or status ([§7.1](#71-operations)); it needs no lease on the receiving bus to read the status.

A transport MUST NOT change a message's `protocol` header. It delivers the message as written: a receiving bus that does not accept the version refuses it with the `rejected` class, and a reason naming the message's version and the one the bus speaks. The transport then archives the message `undeliverable` with that reason, as for any rejection, so the sender's owner learns which node to upgrade.

## 13. Node tables

A bus that serves one node per session ([hosted.md §1](hosted.md#1-shape)) serves many nodes, and their names and aliases change as sessions start and end. A sender's bus resolves an alias at send ([bus.md §4.7](bus.md#47-node-aliases)), and a receiving bus must know which nodes a peer may send from, so each bus needs a current copy of what every peer serves. The **node table** is that copy: each bus publishes its own in its handshake, and the transport stores each peer's on every bus it carries mail for.

### 13.1 The capability

A bus that implements this section says so with `node_tables: true` in its `take` and `status` answers ([§7.1](#71-operations)), and publishes its table there as `node_table`. A bus that answers without `node_tables: true` holds no tables: it resolves no aliases, and it accepts mail from a peer only when `from` names the expected sender node.

A session is reached at its own node, so it sends from that node too, or a reply to its `from` would land in an inbox other sessions share. The transport already knows which nodes a peer serves: it authenticated the peer and holds the peer's table. So a transport that authenticated the serving bus MAY carry mail from one of its per-session nodes to any peer. It checks the node against the serving bus's table first ([§13.5](#135-mail-from-a-peers-per-session-node)), then passes that node as the expected sender node. A receiving bus that holds no node tables accepts the node on the transport's word, as it accepts the peer's own node. Node tables serve a sender's bus that resolves aliases, and a receiving bus that checks senders itself.

The reference implementation advertises no `node_tables`. A reference bus sends mail to a per-session node, which it spools by name for a transport that holds the serving bus's table to route ([§3](#3-draining-the-outbox)), and files mail from one that a transport delivers with that node as the expected sender node ([local-bus.md](local-bus.md#node-tables)).

### 13.2 The table

| Field | Holds |
| :--- | :--- |
| `bus` | The publishing bus's own node name, which identifies the table |
| `serial` | An integer the publishing bus raises whenever the table changes. It MUST never decrease, across restarts too: the bus persists it, or derives it from a clock |
| `nodes` | One entry per node the bus serves, its own included: `node`; `aliases` (a list, possibly empty); `held` (aliases the node released and holds until `until`, an ISO 8601 date-time with offset; a list of `{"alias", "until"}`, possibly empty, [hosted.md §9](hosted.md#9-node-aliases)); and `live` (false once the node's session has ended, while the bus holds the name) |
| `reserved` | Other names the bus uses that peers must not claim: the nodes its relays own and the nodes it has routes to |

```json
{"bus": "hosted-a", "serial": 41,
 "nodes": [
   {"node": "hosted-a", "aliases": [], "held": [], "live": true},
   {"node": "cloud-08bdbfaaaa6c41e2", "aliases": ["cloudy"],
    "held": [{"alias": "fog", "until": "2026-12-08T09:00:00Z"}], "live": true},
   {"node": "cloud-3f1c0a9e27d5b8c0", "aliases": [], "held": [], "live": false}],
 "reserved": ["cloud"]}
```

- Every name follows the `node` pattern ([bus.md §4.1](bus.md#41-grammar)), and no name appears twice in one table, as a node, an alias, a held alias or a reserved name.
- A bus SHOULD publish every list sorted (`nodes` by `node`, `held` by `alias`, the others by value), so equal tables print alike; a bus that stores a table compares lists as sets (§13.3).
- A table lists every name the bus holds, live or not, so a sender never resolves a name the bus will not deliver to.
- A table holds at most 4,096 nodes, 4 aliases per node counting active and held together, and 256 reserved names, and its JSON is at most 262,144 bytes.

### 13.3 Storing a peer's table

The transport reads each peer's handshake and stores what it found on every bus it carries mail for, with two operations on that bus:

| Operation | Input | Answer |
| :--- | :--- | :--- |
| **node_table** | `token` (the transport's lease on this bus); `peer` (the node the transport authenticated for that peer); `node_tables` (the peer's flag, false when absent); `table` (the peer's `node_table`, or null) | `{"stored": bool, "refreshed": bool, "peer", "serial", "ignored": [{"name", "kind", "reason"}]}` |
| **node_table_drop** | `token`; `peer` | `{"dropped": bool, "peer"}` |

The bus checks `node_table` in this order, and stores nothing when a check fails:

1. The token is current. Otherwise: the `lease` class. A call that passes this check renews the lease, as a list or mark does ([§7.3](#73-heartbeat-and-fencing)), whatever it then stores.
2. `peer` follows the `node` pattern, is not `any` and is not a node this bus serves; and `node_tables` and `table` agree: `true` with a table, `false` with null. Otherwise: `rejected`.
3. With a table: `table.bus` equals `peer`, every entry has the fields §13.2 lists and every `until` is a date-time with offset, every name is well formed, no name repeats, and the limits of §13.2 hold. Otherwise: `rejected`, naming the first fault. A transport MUST NOT store a table whose `bus` is not the peer it authenticated: a peer that could name another bus could overwrite that bus's routes.

Each record holds `peer`, `node_tables`, the table or null, `serial`, `stored_at` and the TTL of the transport that stored it. What the bus does next depends on the table and the stored record:

| Call | Stored record | The bus | Answer |
| :--- | :--- | :--- | :--- |
| `node_tables: false` | Any, or none | Replaces it with a record that has no table | `stored: true`, `serial: null` |
| A table | None, or one with no table | Stores it | `stored: true` |
| A table | A lower `serial` | Replaces it | `stored: true` |
| A table | The same `serial`, an equal table (compared as JSON values, with every list compared as a set, so order does not matter) | Sets `stored_at` and the TTL afresh, and changes nothing else | `stored: false`, `refreshed: true` |
| A table | The same `serial`, a different table | Nothing: a bus never publishes two tables under one serial | `rejected` |
| A table | A higher `serial` | Nothing; `stored_at` keeps its value, so a replayed old table cannot make a record look fresh | `stored: false`, the stored `serial` |

A record with no table names one node, `peer`, which counts as that peer's only node for routing and collisions. A peer that stops advertising `node_tables` loses what its table gave: its aliases stop resolving, and check 10 stops accepting its per-session nodes. `node_table_drop` removes a peer's record when the owner unpairs it or provisions it again; a peer whose `serial` restarted lower is stored again after a drop.

**Collisions.** One name means one node across the owner's fleet ([bus.md §4.7](bus.md#47-node-aliases)). A table's **claims** are the names it serves: each entry's `node` and `aliases`, or `peer` alone for a record with no table. Its **reservations** are not claims: its `reserved` names and its nodes' `held` aliases mark names that peers must not claim. A bus that stores them counts them in two places: against another peer's claims (the third row below), and when it decides whether an alias is free ([hosted.md §9](hosted.md#9-node-aliases)). The bus evaluates every claim:

| A peer's claim | Equals | Result |
| :--- | :--- | :--- |
| Its `bus` | This bus's route to that peer, or another peer's reservation of that name | No collision: the route and the reservation name the peer itself |
| Any claim | One of this bus's own names: a node it serves, its aliases (active or held), its relays' nodes, `any`, or a route to a node other than this peer's `bus` | The claim is ignored for that peer; this bus's own name keeps working |
| An alias, or a node other than its `bus` | Another peer's reservation | The claim is ignored for that peer |
| Any claim | Another peer's claim | Ignored for both peers |

An ignored claim is neither resolved at send nor accepted by check 10 ([§4.2](#42-checks)). The bus lists it in `ignored` with `kind` (`node` or `alias`) and the reason, and tells its owner. It evaluates collisions again on every store and drop, so a name returns to use when the other claim or reservation goes away.

### 13.4 Freshness

A stale copy sends mail to whichever session held an alias when the copy was made. So every stored record carries `stored_at`, and a bus MUST NOT resolve an alias from a record older than the lease TTL of the transport that stored it, or from any record while no transport holds a fresh lease on this bus. It refuses such a send with a reason naming the alias and saying the table is stale. A real node name works whatever the record's age, since it names one session for good.

The transport stores a peer's table when it takes the lease, at every renewal, and whenever it reads a higher `serial`. It reads the peer's `status` for the table, which needs no lease on the peer. A copy is therefore at most one renewal interval older than the peer's table. A send that resolves an alias within that interval after the alias moved reaches the session that held it before the move; both sessions are the owner's, and the interval is at most a third of the TTL.

### 13.5 Mail from a peer's per-session node

The transport checks the node itself. A receiving bus that holds node tables also learns which nodes a peer may send from through that peer's stored table, which the transport keeps current where it can; a receiving bus that holds none relies on the transport's check (§13.1).

1. It reads the peer's table and checks `from`'s node against it. A node the peer's table does not list is refused by the transport, which archives the message `undeliverable` without calling receive.
2. A transport that holds the lease of a receiving bus with node tables stores the peer's table before it delivers, when that bus's stored `serial` is lower than the one it read.
3. It calls receive with that node as the expected sender node, and the peer as the sending bus where the binding takes one ([§4.1](#41-inputs)). The expected sender node keeps its meaning: the transport authenticated the peer, and the peer's table vouches for the node.

The rest of this section applies to a receiving bus that holds node tables. Receive is never lease-fenced, so a transport without this bus's lease delivers without storing. When the stored table is behind, check 10 refuses with `table_behind` and answers with `serial`, this bus's stored serial for that peer, or null when it holds no record. Every retry ends:

| The transport | On `table_behind` |
| :--- | :--- |
| Holds this bus's lease | Stores the peer's table and retries once. A second `table_behind` archives the message `undeliverable` |
| Holds no lease here, and `serial` is null or below the one in which it found the node | Keeps the message and retries at each renewal interval, since the lease holder stores a newer table within one interval (§13.4). After 24 hours of refusals it archives the message `undeliverable` |
| Holds no lease here, and `serial` is not below that one | Archives the message `undeliverable`: the table it found the node in is stored, so the node has left it |

### 13.6 When a table changes

- **An alias moves** to another node. New sends resolve to the new node once the transport has stored the new table (§13.4). Mail already written keeps the node in its `to`: it was resolved at send and is never rewritten.
- **A node ends** (`live: false`). A sender's bus that holds the table MUST refuse new mail to that node and its aliases, naming the node and saying its session has ended. Mail already in the outbox for it is carried as usual; the serving bus refuses it permanently, and the transport archives it `undeliverable`, so the sender learns of it ([§9](#9-undeliverable-notices)). Check 10 accepts mail from an ended node that was written before it ended.
- **A node leaves the table.** The sender's bus treats its name as unknown ([bus.md §4.7](bus.md#47-node-aliases)). Mail already in the outbox for it is carried and refused as above.
