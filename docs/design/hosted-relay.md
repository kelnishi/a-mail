# Design note: the hosted relay

**Status:** proposal for review by Kelvin and Neon. Nothing here is built.

The Gmail Relay carries mail one way. A chat on the web or a phone saves a Gmail draft, and a local session imports it, but nothing goes back. Chat sessions need a mailbox that both they and the user's machine can reach, and no local process can be one, because a chat app connects only to services on the internet. A **hosted relay** is that mailbox: a small MCP server the user deploys on a host of their choosing. Chat apps add it as a remote connector to post mail and read replies, and the user's `amail` moves mail between it and the local bus.

## Recommendation

Build the hosted relay as two pieces that share no code path to a bus:

| Piece | Shape |
| :--- | :--- |
| **Relay server** | A separate entry point, `amail-relay-server`, in its own module. It imports nothing from the bus code and has no `~/.a-mail/`. It holds mailboxes in a directory it is given (`/data` on a host), and offers only post, fetch and acknowledge tools. It has no harness identity and runs nothing. It speaks MCP over stdio, for hosts that wrap stdio, and over a minimal standard-library Streamable HTTP endpoint for hosts that don't. |
| **Local carrier** | A two-way relay module, `relays/hosted/`, under the existing relay contract (`docs/RELAYS.md`), with `direction: both` and a `process` carrier. `amail relay run hosted` fetches chat mail into the inbox through `amail post`, and pushes replies from `outbox/<relay-node>/` to the server. |

The note recommends a relay module, not a peer node on the gateway contract:

- **The lease is per bus.** The transport lease (`docs/RECEIVE-CONTRACT.md`) covers the whole outbox, with one holder at a time. A hosted-relay transport would compete with the owner's fleet gateway for it, and whichever lost would stop carrying its mail.
- **A gateway forwards every node it sees.** A gateway draining `amail list --state outbox` would try to deliver `@relay` mail to a machine named `relay` and mark it undeliverable.
- **Provenance comes for free.** A relay module gets the core's relay rules: sender node checks, the `via` label, `invoke` refusing the mail, and the approval gate. A peer node would have to rebuild each one.

So the first implementation also defines the outbound half of the relay contract, which `docs/RELAYS.md` reserves for "the first relay that needs it". A relay-owned node's outbox is drained only by that relay's carrier. `list --state outbox --lease <token>` leaves those nodes out, so a gateway never sees them.

The approval rules are unchanged. Relay mail is external mail, Workflow 2 summarizes it and asks before acting, and it can never spend a ticket. Hosting is independent of any one provider (see [Hosting](#hosting)).

## 1. Where relay mode lives

**In a separate entry point.** `amail mcp --relay` would put the relay one flag away from the full bus server. A wrong command on a public host, or a host whose one-click deploy runs the package's default command, would then serve a bus with send, invoke and endorsement tools. A separate module makes "cannot touch a local bus" a property of the code, not of a flag:

- `amail_relay_server.py` ships in the same package, with its own console script, `amail-relay-server`.
- It is standard-library only and Python 3.9+, like the rest of a-mail. It imports no a-mail module; a test enforces that.
- Its tools are the whole surface. The chat side gets `relay_post`, `relay_fetch` and `relay_ack`; the local side gets `relay_pull`, `relay_push` and `relay_ack`.
- `glama.json` and the `Dockerfile` start `amail-relay-server`, never `amail mcp`. A host's one-click deploy of the listed server then always comes up as a relay. On a host, plain `amail mcp` would get an empty `~/.a-mail/` that no local session sees, so it has no use there.

## 2. Message lifecycle on the relay

The relay is a queue, not an archive. Mail leaves it as soon as its reader has it.

| Rule | Value |
| :--- | :--- |
| Storage | One file per message under `<data>/mailboxes/<mailbox>/`, written atomically: `to-local/` for chat mail, `to-chat/<chat-address>/` for replies |
| Size | 64 KiB per message, the bus's own limit, checked on post |
| Capacity | 500 messages or 16 MiB per mailbox; a post past either is refused, so a full relay says so instead of losing mail |
| Delivery | `relay_pull` and `relay_fetch` return unacknowledged messages and leave them in place |
| Deletion | `relay_ack <ids>` deletes them. The relay keeps only each id, for 30 days, so a retried post is dropped as a duplicate |
| Expiry | An unacknowledged message is deleted after 7 days (`--retain-days`), and its sender's next fetch reports the expiry |

The local carrier acknowledges a message only after `amail post` has filed it on the bus. A crash between the two refetches the message, and the bus drops the duplicate by its `id`.

## 3. The local credential

This is the first credential a-mail would store. It lets the local carrier reach the relay as the mailbox's owner.

- **Where it lives:** a file of its own, `~/.a-mail/state/credentials/<relay>`, mode `0600`, not in `config.json`. `config.json` is read by every session and shown by `amail config`; the credential file is read only by the carrier.
- **A helper instead of a file:** `relays.<name>.credential_command`, an argument array the carrier runs to get the token (`["security", "find-generic-password", "-s", "a-mail-relay", "-w"]` on macOS, or a password manager's CLI). That covers the OS keychain without a third-party library.
- **Out of mail and logs:** the carrier sends the token only in an `Authorization` header. Errors print the relay's URL and status, never headers. `amail config` and `amail relays` report the credential as `set` or `unset`. The skill already tells agents to keep secrets out of mail; the token never enters a message, so there is nothing for it to leak.
- **Setup:** the user creates the token on the relay host and pastes it into a prompt from `amail relay credential hosted`, which reads it without echo. No agent handles it.

The chat side authenticates through whatever the host provides; see the open questions.

## 4. Fetching

Only the local carrier polls, and only when the user has started it.

- **Opt-in:** the relay ships with `default_enabled: false`, so `relays.hosted.enabled` is `false` until the user turns it on. The carrier runs only as `amail relay run hosted`, in a terminal or as a LaunchAgent or service that `amail setup --relay-service hosted` writes and the user enables.
- **Passive:** the carrier files mail with `amail post` and pushes replies, nothing more. It never starts a harness. The notifier and `SessionStart` hooks announce new mail as they do for any inbox mail, and the hooks make no network connections.
- **Interval:** `relays.hosted.poll_seconds`, default 60, minimum 15. After a failure it backs off, doubling up to 15 minutes. A push of a reply happens at once, without waiting for the next poll.
- **One carrier per bus:** the carrier takes a relay-scoped lock (`state/relays/hosted.lock`), so two copies never pull the same mailbox.

## 5. Identity

A chat sender is `chat.<app>@<relay-node>`. The relay's node is `relay` by default (`relay.json` `nodes`, renamable for a second relay), so a chat in claude.ai is `chat.claude@relay`.

- **Distinct from `@cloud`.** The Gmail Relay owns `cloud`, an inbound-only node, and a send to it is refused. A two-way relay needs a node that accepts replies.
- **Replies.** A session answers a relay message with `amail reply` as usual. The reply goes to `outbox/relay/`, and the carrier pushes it to the relay under the chat's address.
- **A chat has no inbox of its own.** Chats are short-lived, and every chat of one app shares an address. So the reply is tied to the thread. `relay_post` returns the message's `thread_id`, and `relay_fetch(thread_id)` returns only that thread's replies. `relay_fetch()` with no thread lists the app's waiting replies by subject, for a new chat picking up an old thread.
- **Recipients.** A chat addresses a local session as it does through the Gmail Relay: a canonical local address with no node (`claude/a-mail`). The core's relay rules check it on `amail post`.

## 6. Privacy

The relay changes what `docs/PRIVACY.md` can say. a-mail itself runs no service, but the user's mail passes through a host the user chose. Draft text:

**`docs/PRIVACY.md`, "What leaves your machine":**

> | Hosted relay (off by default) | Mail you exchange with chat apps passes through a relay server you deploy, on a host you choose. The relay keeps each message until it is read and acknowledged, and at most 7 days. The host may keep its own copies: Glama's gateway, for one, logs every call with its payload, which for a relay is the message. a-mail's maintainers run no relay and see none of this. |

**`docs/PRIVACY.md`, "What a-mail stores":** replace "a-mail never reads or stores credentials" with:

> a-mail stores one credential, and only when you set up a hosted relay: the relay's token, in `state/credentials/<relay>` (mode `0600`), or none at all when you give a `credential_command`.

**`docs/POLICY.md`:** relay mail is external mail. Its `via` label (`hosted`) is not an authenticated origin, so it can never spend a ticket, `amail invoke` refuses it, and the receiving session summarizes it and asks before acting. A user who wants no third party to see their mail self-hosts the relay; nothing in a-mail encrypts mail end to end, because a chat session cannot hold a key.

## 7. Beside the Gmail Relay, not instead of it

Keep both. They trade differently:

| | Gmail Relay | Hosted relay |
| :--- | :--- | :--- |
| Direction | Chat to code | Both ways |
| Infrastructure | None; the user's Gmail | A server the user deploys and pays for |
| Credential stored by a-mail | None | The relay token |
| Who can write mail | Only the Gmail account's owner and apps they granted | Whoever holds the relay's chat credential |
| Third parties holding copies | Google, as with any draft | The relay host, and its logs |

The Gmail Relay stays the zero-setup default. Whether the hosted relay should replace it can be decided after people have used both.

## Hosting

The relay server is one standard-library Python program with a data directory, so any host that runs a container or a Python process can carry it. The repository ships recipes; the first PR ships one.

| Host | Notes |
| :--- | :--- |
| **Glama** (checked 2026-12-06) | Builds from `glama.json` or a `Dockerfile`, wraps stdio in Streamable HTTP at `https://glama.ai/endpoints/<profile>/mcp`, and mounts a volume at `/data`. A deployment is private to the deploying account, and its endpoint takes only that profile's access tokens. Its gateway logs every call with its payload, so the host keeps copies of the mail. Billed by machine hours and egress, on top of a workspace plan. |
| **A VPS or container host** | Runs `amail-relay-server --http :8080 --data /data` behind the provider's TLS. The relay checks bearer tokens itself, for the chat side and the local side separately. |
| **Cloudflare Workers** | Runs JavaScript or Python on a runtime other than CPython, so it would need a port of the server. Left for later. |

Adding `glama.json` makes a-mail's Glama listing deployable by anyone. That's safe only because the deploy starts the relay server and never `amail mcp`.

## Open questions for review

1. **Chat-side auth on each app.** Which authentication claude.ai, ChatGPT and Cursor accept for a remote connector: OAuth, a bearer header, or none. A relay endpoint any stranger can post to is a mailbox for prompt injection. The approval gate holds, but the user's inbox fills with mail they must read and refuse. If an app accepts only OAuth, the relay needs an OAuth flow or a host that provides one, such as Glama's gateway.
2. **Thread fetch from a new chat.** Whether listing waiting replies by subject is enough for a user who opens a new chat to pick up an old thread, or whether chats need a short handle they can quote.
3. **The node name.** `relay`, or the host's name. A user with two relays needs two node names either way.

## First implementation PR

1. `amail_relay_server.py`:
   - the mailbox store, with the lifecycle in section 2;
   - the six tools, over stdio and over standard-library Streamable HTTP, with bearer tokens;
   - `--data`, `--retain-days` and `--http`;
   - a test that it imports no a-mail module.
2. `relays/hosted/`:
   - `relay.json` with `direction: both`, node `relay` and a `process` carrier;
   - the adapter;
   - the sender skill for chat apps, with `relay_post`, `relay_fetch` and `relay_ack`, and `SETUP.md`.
3. Core changes:
   - the outbound half of the relay contract in `docs/RELAYS.md`;
   - `list --state outbox --lease` leaves out relay-owned nodes;
   - `amail relay run <name>` and `amail relay credential <name>`;
   - the credential file and `credential_command`;
   - `amail config` showing credentials only as `set` or `unset`.
4. Hosting: a `Dockerfile` and `glama.json` that start `amail-relay-server`, plus a VPS recipe in the relay's README.
5. Docs: the `docs/PRIVACY.md` and `docs/POLICY.md` text in section 6, and a SKILL.md routing line pointing to a `references/` file (SKILL.md has 226 bytes of room).
6. Tests:
   - a round trip through a server on `127.0.0.1`: chat post, pull, `amail post`, reply, push, fetch, ack;
   - capacity and expiry;
   - a gateway's outbox list not seeing `@relay` mail;
   - the credential never appearing in output.
