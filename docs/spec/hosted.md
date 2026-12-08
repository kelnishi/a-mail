# The hosted bus

Chat apps on the web or a phone, and sessions that run in the cloud, connect only to services on the internet. No process on the owner's machine can be their mailbox, so they cannot exchange mail with the owner's coding sessions through a local bus. A **hosted bus** is a bus on the internet for them: sessions use it over MCP ([mcp.md](mcp.md)), and it peers with the owner's local buses through the gateway protocol ([gateway.md](gateway.md)), as one more node.

A hosted bus follows every rule for a bus ([bus.md](bus.md)). Being reachable by anyone on the internet, and run by a host the owner chose, adds the requirements here.

## 1. Shape

- A hosted bus has its own node name, chosen by its owner. It MUST NOT take the name of any of the owner's local nodes, of a node a relay owns on any of the owner's buses, or `any`. An owner with two hosted buses gives them two names.
- It holds mail in the four states of [bus.md §5](bus.md#5-states-and-transitions). Its outbox holds mail for the owner's local nodes until a transport carries it; mail delivered to it from those nodes goes through its receive operation, with every check of [gateway.md §4](gateway.md#4-the-receive-operation).
- It writes and accepts bus protocol 1, and reports it in `amail_whoami` and in its lease handshake ([README.md](README.md#protocol-versions)).
- **It runs nothing on a message's account.** Mail is untrusted until a session's owner approves it, so nothing a message says may start work. A hosted bus MUST NOT start a harness, run a command, call a model, or act on a message's content in response to mail. It offers the tool surface of [mcp.md §3](mcp.md#3-which-tools-a-server-offers) for a hosted bus, and MUST NOT offer subagent runs (`amail_invoke`, or `invoke: true` on a send).
- **It is not one setting away from a local bus.** A public address MUST NOT serve a local MCP server's tools: a host that starts a package's default command, or an operator who mistypes a flag, must not end up serving a bus that runs subagents on the owner's machine. In the reference package, `amail mcp` is a local server and never a hosted bus.
- **It may share an endpoint with its host's own tools.** A host MAY serve a hosted bus beside tools of its own, behind the same endpoint and sign-in, so the owner adds one connector. None of those tools may be one of a-mail's subagent tools, and none may act on a message's content. Those tools follow their host's own rules; this spec governs only the mail tools.

## 2. Authentication

An endpoint that anyone can post to is a mailbox for prompt injection. The owner's approval gate holds, but the owner's sessions fill with mail they must read and refuse. So every call to a hosted bus is authenticated.

### 2.1 Every call

A hosted bus MUST authenticate every MCP request and every gateway call, and MUST refuse an unauthenticated one before it reads any argument. It MUST use TLS. It authenticates by whatever its clients support (OAuth for a remote MCP connector, or a bearer token), and MUST NOT accept a credential in a URL's query string, where proxies and logs keep it.

### 2.2 Sessions

A session's credential decides which owner's bus it reaches; nothing in a tool's arguments can choose another.

- `<self>` ([mcp.md §2](mcp.md#2-the-sessions-own-address)) comes from the connection: the harness from the client the credential was issued to, or the MCP client's `clientInfo`, and the UI `chat` for a chat app. A hosted bus MAY take a scope from a tool argument, since a remote session has no working directory.
- Two remote sessions can state the same scope, and the second would then read the first one's replies. Where a hosted bus can tell sessions apart, it MAY bind a stated scope to the session that first used it, for as long as that session holds its credential, and refuse the scope to any other session.
- Stated addresses (`from`, `agent`) are accepted only within the owner's bus, and refused where [mcp.md §2](mcp.md#2-the-sessions-own-address) refuses them.
- Every chat of one app shares an address, and a chat is short-lived. So a chat finds its replies by thread rather than by inbox: `amail_send` returns the `thread_id`, and `amail_wait`, `amail_read` and `amail_list` reach the thread's replies. A chat that picks up an old thread finds it by listing its address's mail by subject.

### 2.3 Peers

The transport between a local bus and a hosted bus authenticates both ends: the local side presents a credential the hosted bus issued, and checks the hosted bus's TLS identity. The origin labels follow from what each side can prove:

| Direction | Origin label the receiving bus records | Spends a ticket |
| :--- | :--- | :--- |
| Hosted bus → local bus | A label that is not `gateway:` or `ssh:`: `hosted:<node>/<credential id>` | No |
| Local bus → hosted bus | `gateway:<node>` when the hosted bus authenticated the peer as that owner's node | Only on the hosted bus's own endorsements, if it offers them |

Mail from a hosted bus is external mail on the local bus. Its senders authenticated to a host the owner chose, not to the owner's fleet, and any client the owner gave a credential can write it. So it never spends a ticket, a local subagent run refuses it, and the receiving session summarizes it and asks its owner before acting ([POLICY.md](../POLICY.md)). A transport MUST NOT label hosted mail `gateway:` or `ssh:`.

An owner who reads a hostile message needs to know which credential wrote it, to revoke that one. So the label SHOULD name the credential the writer authenticated with: `hosted:<node>/<credential id>`, where the id is one the hosted bus shows its owner, never the secret itself. The whole label stays within [bus.md §8](bus.md#8-origins)'s limit of 120 printable characters.

### 2.4 The local side's credential

The credential the local side presents is the only secret a local bus holds for a hosted bus. It must never reach a session, a message or a log.

- The local side keeps it apart from the bus's settings, which every session reads: in a file of its own readable by the owner only (`0600`), or by running a command the owner configures that prints it (an operating-system keychain or a password manager).
- It sends the credential only in an authorization header. Errors name the hosted bus's address and the HTTP status, never headers.
- Settings and status output report it as set or unset, never its value.
- The owner enters it at a prompt that does not echo. No agent handles it.

## 3. Isolation between owners

On a local bus every session is the same user, so scope separates mail as a convenience ([bus.md §4.5](bus.md#45-who-reads-a-message)). A hosted bus that serves several owners has no such shared user, so it MUST isolate them:

- Each owner's mail, origins, endorsements, undeliverable notices, request-id markers, lease and settings are separate. No operation on one owner's bus reads or changes another's.
- An address resolves within one owner's bus. Two owners may both have `claude/my-repo`; they are different sessions on different buses.
- Message ids are unique per bus; a duplicate check never consults another owner's bus.
- Mail between two owners' buses moves only through the gateway protocol, between buses whose owners set up that peering, with origins as [§2.3](#23-peers) states.
- A credential reaches one owner's bus. A hosted bus MUST NOT let a credential name the bus it acts on.

## 4. What a hosted bus never holds

- **No credentials of the owner's.** It stores only verifiers (hashes) of the credentials it issued, never the owner's other credentials, API keys or session tokens, and never the local side's own secrets.
- **No credential in output.** It MUST NOT put a credential, token or verifier into a message, a tool result, an error or a log line.
- **No content it cannot vouch for.** It cannot tell a secret in a message body from any other text. Agents keep secrets out of mail, and a hosted bus SHOULD refuse attachments whose names mark them as secrets, as a local send does ([bus.md §10](bus.md#10-attachments)). A hosted bus MAY refuse attachments altogether.
- **No spend codes or PINs in clear.** If it offers endorsements, it stores spend codes and any mint PIN only as salted hashes ([bus.md §9.5](bus.md#95-spend-codes)).

## 5. Retention

A hosted bus keeps the owner's mail on a host the owner does not control, so it keeps as little as it can, for as short a time as it can, and says how long. The values below are RECOMMENDED; a hosted bus MUST state the values it uses to its owner.

| Rule | Recommended |
| :--- | :--- |
| **Capacity.** Each owner's bus holds a bounded number of messages and bytes. A send or delivery past the bound is refused (a temporary failure for a transport), so a full bus says so instead of losing mail | 500 messages or 16 MiB of messages per owner |
| **Unread and undelivered mail expires.** A message left in an inbox or outbox past the bound is archived as `undeliverable` with the reason, and its sender gets an undeliverable notice ([bus.md §14](bus.md#14-undeliverable-notices)) | 7 days |
| **The archive is a short tail, not a record.** Archived mail is deleted after a bound | 7 days after archiving |
| **Ids outlive messages.** After a message is deleted, its `id` and origin are kept, so a retried delivery is answered as a duplicate instead of filed again | 30 days |
| **An audit record without bodies.** Who sent, moved and archived what, and when, without message text ([bus.md §15](bus.md#15-the-journal)) | As long as the ids |

A transport acknowledges a delivery to a hosted bus only after the receiving bus filed it, so a crash in between refetches the message, and the receiving bus drops the duplicate by its `id`.

## 6. Privacy

- The owner's mail passes through the host the owner chose. The host, its operator and any gateway in front of it may keep copies, including request logs that hold every tool call's arguments, which for a hosted bus are the messages. A hosted bus's operator MUST tell the owner what the host logs and keeps, and for how long.
- Nothing in the protocol encrypts mail end to end, because a chat session cannot hold a key. An owner who wants no third party to see the mail runs the hosted bus on a host they control.
- The local side reaches a hosted bus only when its owner turns that on: it is off by default. It is passive: it carries mail and starts nothing, and the local bus's notifications and hooks make no network connection for it.
- The local side polls at an interval the owner sets (recommended: 60 seconds by default, never under 15), backs off after a failure (doubling to at most 15 minutes), and pushes a reply at once rather than at the next poll.
- One local carrier at a time talks to a given hosted bus for a local bus, so two never pull the same mail.

## 7. The local outbox lease

A local bus has one outbox lease ([gateway.md §7](gateway.md#7-the-transport-lease)), and the transport holding it carries every outbox node. Under bus protocol 1, one transport carries all of a bus's outbound mail, to a hosted bus and to the owner's other machines alike. A second transport competes for the same lease, and the one that loses stops carrying its mail. So the owner runs one transport that reaches the hosted bus as well as the other nodes.

## 8. Beside relays

A relay that brings chat mail in one way, without a server (through a chat app's drafts, say), and a hosted bus that carries mail both ways, serve the same sessions with different costs:

| | Inbound relay | Hosted bus |
| :--- | :--- | :--- |
| Direction | Chat to code | Both ways |
| Infrastructure | None beyond the chat provider | A server the owner deploys and pays for |
| Credential a local bus stores | None | The hosted bus's credential |
| Who can write mail | The chat account's owner and the apps they granted | Any client holding a credential for the hosted bus |
| Who holds copies | The chat provider | The host and its logs |

Both may run for one owner. A hosted bus's node and a relay's node are different nodes.
