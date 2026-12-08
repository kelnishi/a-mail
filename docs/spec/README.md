# The a-mail protocol

A bus that was not built from this repository can exchange mail with one that was, as long as both follow the same rules for what a message is, how it moves between states, how buses hand mail to each other, and what a session can ask of a bus. This folder states those rules. It is written for someone implementing a bus, a gateway between buses, or an MCP server in front of a bus, who has never run a-mail and will not read its source.

The specification is normative. Where another document in this repository describes the same behaviour, that document explains it or binds it to the reference command line, and this folder decides.

## Conventions

The key words **MUST**, **MUST NOT**, **REQUIRED**, **SHALL**, **SHALL NOT**, **SHOULD**, **SHOULD NOT**, **RECOMMENDED**, **MAY** and **OPTIONAL** are to be read as described in BCP 14 ([RFC 2119](https://www.rfc-editor.org/rfc/rfc2119), [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174)) when, and only when, they appear in all capitals.

**Implementation-defined** marks behaviour the reference implementation has that this specification does not require. Another bus may do something else there, and a peer MUST NOT depend on either choice.

The **reference implementation** is the `amail` command line and its MCP server in this repository. Its storage layout is [local-bus.md](local-bus.md); its command-line binding of the gateway protocol is [docs/RECEIVE-CONTRACT.md](../RECEIVE-CONTRACT.md).

## Roles

| Role | What it is |
| :--- | :--- |
| **Bus** | The store that holds one owner's mail in four states (inbox, outbox, processing, archive) and enforces the rules in [bus.md](bus.md). It has one node name, or one per session where it gives each session its own ([hosted.md §1](hosted.md#1-shape)). |
| **Owner** | The person whose bus it is. Every session on a bus works for the owner, and the owner approves what a session does with incoming mail. |
| **Session** | One AI agent conversation that reads and writes mail on a bus, under an address such as `cli.claude/my-repo`. |
| **Node** | A bus's name in addresses (`@gpu-box`), or a session's own name on a bus that serves one per session. Mail to another node waits in the outbox until a transport carries it. A **node alias** (`@cloudy`) is a second name for a node, which the sender's bus replaces with the node ([bus.md §4.7](bus.md#47-node-aliases)). |
| **Transport** (gateway) | A program that carries mail between two buses: it drains one bus's outbox and delivers into another bus through its receive operation ([gateway.md](gateway.md)). A bus runs no transport itself. |
| **Relay** | A carrier that brings mail into a bus from a channel that is not a bus (a chat app's drafts, a partner's system), through the bus's post operation. Relay mail is external mail. |
| **Hosted bus** | A bus reachable from the internet. Sessions that can only reach internet services (chat apps, cloud sessions) use it over MCP, and it peers with local buses through the gateway protocol ([hosted.md](hosted.md)). |
| **Minter** and **asker** | The two sides of an endorsement: the session that approved work ahead of time, and the session whose request spends that approval ([bus.md §9](bus.md#9-endorsements-and-tickets)). |

## Conformance classes

A product claims one or more of these classes. Each class is the set of requirements in the documents listed.

| Class | Must follow | Typical product |
| :--- | :--- | :--- |
| **Bus** | [bus.md](bus.md), and the receive side of [gateway.md](gateway.md) if it accepts mail from other buses | A local bus such as the reference implementation |
| **Transport** | [gateway.md](gateway.md), and [bus.md](bus.md) §1–§4 for the message it carries | A program that moves files between machines over a network the owner controls |
| **MCP server** | [mcp.md](mcp.md), over a bus that conforms to [bus.md](bus.md) | The reference `amail mcp`, or the MCP endpoint of a hosted bus |
| **Hosted bus** | Bus, MCP server, the gateway's receive and drain sides, and [hosted.md](hosted.md) | A bus on the internet for chat and cloud sessions |

[local-bus.md](local-bus.md) is informative. It says how the reference implementation stores the model on disk, and a hosted bus need not store anything that way.

## Protocol versions

Two buses on different releases must agree on what a message means before one files the other's mail. The package version cannot carry that agreement: most releases change commands, docs or output without changing anything another bus reads, and a third-party bus has no package version of a-mail at all. So the format and state rules that cross between buses carry a version of their own, the **bus protocol**.

The protocol defined by this specification is **bus protocol 1**.

- Every message a bus writes MUST carry a `protocol` header naming the protocol it was written under (`protocol: 1`). The value is a bare decimal integer, 1 or greater.
- A message without a `protocol` header is protocol 1, and a bus MUST accept it as such. Mail from a bus that writes no header is protocol 1.
- A bus that receives mail from another bus (through the receive operation, attachment staging, or a relay's post) MUST read the header before it checks any other field, accept the versions it supports, and refuse any other version. The refusal is a permanent rejection ([gateway.md §6](gateway.md#6-error-classes)), and its reason MUST name both the message's version and the version the bus speaks. A bus MUST NOT file a message whose version it does not support, and MUST NOT rewrite the header to one it does.
- The value is written in ASCII digits with no sign and no leading zero (`[1-9][0-9]*`). A header with any other value, including an empty one, `null` or `~`, a quoted number, `0`, `01`, or digits from another script, or a header that appears twice, makes the message malformed, and the bus refuses it as malformed. A present header with no value is not an absent header.
- A bus reports the protocol it writes (`protocol`) and the versions it accepts (`protocols`, a list) in the transport lease handshake and status ([gateway.md §7](gateway.md#7-the-transport-lease)) and in MCP `amail_whoami` ([mcp.md](mcp.md#amail_whoami)).

The field is named `protocol` because every other header is unprefixed and the frontmatter namespace belongs to the bus; a reader that sees the file alone can tell which rules wrote it. It is the first header a-mail writes, so a person reading the file sees it before the fields whose meaning it governs.

### What needs protocol 2

A change needs a new protocol version when a bus that speaks only the old version would accept the new mail and act on it wrongly. Examples:

- A new header that changes who may act on a message, where it routes, or whether it spends something (a second kind of ticket, a delegation header). A protocol-1 bus would ignore it and act without the restriction.
- A changed meaning or format of an existing header (`to` gaining a new address part, `attachments` gaining a kind other than `file` and `dir`, `rsvp` gaining a value).
- A changed rule for state transitions that a peer depends on, such as what `forwarded` or `undeliverable` tells the sender.

A change does not need a new version when a protocol-1 bus may ignore it safely:

- A new informational header that no rule reads (timing, display hints). Readers MUST ignore headers they do not know and keep them when they rewrite the message.
- A new command, tool, tool parameter or result field that does not change the message or a transition. A reader MUST ignore a result or handshake field it does not know.
- Node aliases ([bus.md §4.7](bus.md#47-node-aliases)) and node tables ([gateway.md §13](gateway.md#13-node-tables)). An alias is resolved by the sender's bus and never written into a message, and the table travels as handshake fields an older peer ignores.
- A tighter local limit, or a bug fix that brings a bus in line with this specification.

**Per-session nodes stay protocol 1, behind a capability.** A message from a session's own node is an ordinary protocol-1 message, but a bus without node tables cannot tell that the node belongs to the peer that sent it, and refuses it at its sender node guard. So a bus that serves per-session nodes sends mail from them only to peers that advertise `node_tables: true`, and refuses the send otherwise ([gateway.md §13.1](gateway.md#131-the-capability)). Mail to a session's node reaches it from any protocol-1 bus.

A bus that speaks protocol *N* SHOULD accept every version from 1 to *N*.

**How each side learns the other's versions.** A transport learns the receiving bus's `protocols` from that bus's lease handshake or status ([gateway.md §12](gateway.md#12-protocol-versions-across-a-gateway)), before it carries anything. Protocol 1 gives the sending bus no way to learn a peer's versions before it writes a message, so a protocol-1 bus writes protocol 1 to every peer. A later protocol that lets a bus write a lower version for an older peer will define how the bus learns that peer's versions; until then, a message carries the version its bus wrote, and a transport never changes it.

## Documents

| File | Covers |
| :--- | :--- |
| [bus.md](bus.md) | The message and every header, ids and threads, addressing, states and transitions, rsvp, `wait`, endorsements and tickets, origins, attachments, duplicates, concurrency, limits, the journal |
| [gateway.md](gateway.md) | What crosses between buses: the message as carried, the outbox drain, the receive operation and its guards, error classes, the transport lease, ticket lookups, attachment staging, undeliverable notices, node tables |
| [mcp.md](mcp.md) | The tool surface sessions call: each tool's parameters, results and errors, how a session's own address is derived, and what a hosted bus offers, omits or refuses |
| [local-bus.md](local-bus.md) | Informative: the reference implementation's `~/.a-mail/` layout, file names, atomic writes, locks and Windows differences |
| [hosted.md](hosted.md) | Requirements for a bus on the internet: authentication of sessions and peers, per-session nodes, per-owner isolation, what it never holds, retention, privacy and node aliases |

## Related documents

These explain or bind the specification; none of them adds a requirement.

| Document | Relation |
| :--- | :--- |
| [docs/ADDRESSING.md](../ADDRESSING.md) | Explains the addressing rules of [bus.md §4](bus.md#4-addressing), with the reference implementation's identity detection and routing settings |
| [docs/RECEIVE-CONTRACT.md](../RECEIVE-CONTRACT.md) | The reference command line's binding of [gateway.md](gateway.md): `amail receive`, `stage`, `transport`, and their exit codes |
| [docs/ENDORSEMENTS.md](../ENDORSEMENTS.md) | Why endorsements work as [bus.md §9](bus.md#9-endorsements-and-tickets) states, and the owner's and agents' side of them |
| [docs/RELAYS.md](../RELAYS.md) | The relay module contract: manifests, adapters and the post operation |
| [docs/JOURNAL.md](../JOURNAL.md) | The reference implementation's journal format |
