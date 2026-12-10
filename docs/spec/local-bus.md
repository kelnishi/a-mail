# The reference binding: the local bus on disk

*Informative.* This document says how the reference implementation stores the model of [bus.md](bus.md) on one machine. Nothing here is a requirement on another bus: a hosted bus may keep mail in a database, and a peer never sees these files. It is here for an implementer who wants to read a local bus, test against one, or understand why the reference behaves as it does.

## Where the bus lives

The bus is one folder, `~/.a-mail/`, or `$AMAIL_HOME`, or the `--home` given before a command. It is created `0700`, and every file a-mail writes in it is `0600`, so on a shared machine another account cannot read the mail.

```text
~/.a-mail/
├── config.json                  # registered harnesses, node, routing, limits, relay and transport settings
├── inbox/<harness>/             # unread mail, one folder per registered harness
├── outbox/<node>/               # mail for another node, until a transport carries it
│   └── <id>.manifest.<name>.jsonl   # a folder attachment's manifest, written before its message
├── processing/                  # mail a session or subagent run has taken
├── archive/<YYYY-MM>/           # finished mail, by the month of its created_at
├── attachments/<id>/<name>      # files received with a message from another node or a relay
├── journal/                     # the hash-chained journal (docs/JOURNAL.md)
├── relays/<name>/               # the owner's relay modules
├── bin/                         # the launcher a transport starts
└── state/                       # the bus's records (below)
```

A message's state is the folder it is in. A message is a file whose name ends in `.md` and does not start with `.`; anything else in a state folder is ignored, which is how a half-written temporary file stays invisible. The archive is also read flat (`archive/*.md`).

### Records under `state/`

| File | Holds |
| :--- | :--- |
| `origins.json` | Each delivered message's origin, keyed by `id`: `via`, `received_at`, `received_ts`, and what the transport stated: `from_node`, `sending_bus`, `expected_from_node` |
| `known_nodes.json` | Each node mail arrived from, with the origins it arrived through and when each was last seen. Cleanup never prunes it |
| `undeliverable.json` | Undeliverable notices, keyed by `id`, with `acknowledged` |
| `transport.json` | The lease: `holder` (`name`, `epoch`, `token`, `since`, `heartbeat_ts`, `ttl`, `lookup`), `epoch`, `history` |
| `endorsements.json` | Endorsements by id, with salted spend-code hashes, claims and releases |
| `mint_pin.json` | The owner's mint PIN as a salted PBKDF2 hash |
| `requests/<hash>.json` | Request-id markers for retried sends, kept 7 days |
| `posting/<id>` | A relay post's exclusive claim on an id, stale after 120 seconds |
| `staging/<from node>/<id>/` | Attachment staging; `open.json` there holds the message's digest, its declared files and its reservation. `staging.json.lock` serializes reservations |
| `invocations/` | Subagent runs |
| `waits/`, `pokes/` | Running waits and the administrator's answers to them |
| `sessions.json` | The session addresses the bus has seen ([mcp.md](mcp.md#amail_sessions)): `{"version": 1, "sessions": {<address>: {agent, scope, first_seen, last_seen}}}`, with UTC timestamps. `whoami`, `check`, `send` and `reply` record or refresh the caller's own address, but not within 60 seconds of the last write. The entries are what sessions reported about themselves and grant nothing. An entry unseen for 30 days expires, at most 500 are kept (the oldest dropped, so a caller can fill the list), and the lock file is `sessions.json.lock`. A process that cannot write `state/` skips the write, and none is made where `state/` does not exist |
| `install.json` | The `python` and `cli` a transport starts ([RECEIVE-CONTRACT.md](../RECEIVE-CONTRACT.md#finding-the-program-to-start)) |
| `journal-errors.log` | Journal writes that failed |

## File names

A message's file name is derived from its validated headers, never from a caller's path:

```text
<YYYYMMDD-HHMMSS>_<from>_to_<to>_<slug>.md
```

- The stamp is the send time; for received mail, the first 14 digits of `created_at`, or the time of receipt when there are fewer.
- `<from>` and `<to>` are the addresses with `/` written as `~`.
- `<slug>` is the subject in lowercase, with every run of characters other than `a-z` and `0-9` replaced by `-`, at most 40 characters (`message` when empty).
- When the name is taken, `_<the id's last segment>` is added before `.md`.

The name carries no meaning a reader may rely on; the `id` header identifies a message.

## Atomic writes

A reader must never see a partial message or one without its status ([bus.md §12](bus.md#12-concurrency)). The reference gets this from renames within one folder:

- **New file.** The bytes go to `.tmp.<name>.<pid>.<random>` in the target folder, opened with `O_CREAT | O_EXCL` (and `O_BINARY` on Windows) at mode `0600`, then `fsync`, then `os.replace` onto the final name.
- **Pick up.** A move to processing is a rename into `processing/`. The `picked_up_at` header is written afterwards; a failure there leaves the message taken and untimed.
- **Archive with a rewrite.** The new text is written to `.archive-dest.<token>.tmp` in the archive folder. The source is renamed to `.archive-claim.<token>.tmp` in the same folder: that rename is the move, and it fails if another session moved the message first. The staged file is then renamed onto the final name, and the claim file is removed. If the last rename fails, the source is put back.
- **Retract** works the same way with `.retract-*` names.
- **Records** (`state/*.json`) are written atomically under a lock file, `<table>.lock`, created with `O_CREAT | O_EXCL`. A lock older than 30 seconds belongs to a process that died and is removed; a writer waits up to 10 seconds, then fails with a temporary error.

## The node name

| Source, in order | Rule |
| :--- | :--- |
| `$AMAIL_NODE` | Used when set |
| `config.json` `node` | Set by `amail node set`; `any` and a relay's node are refused |
| The host name | Its first label, lowercased, with every run of characters other than `a-z`, `0-9` and `-` replaced by `-`, at most 63 characters; `localhost` when nothing is left |

## Node tables

The reference holds no node tables and advertises no `node_tables` ([gateway.md §13.1](gateway.md#131-the-capability)). It resolves no node aliases; it spools mail for any well-formed node it does not serve, reporting `waiting_for_transport` until a transport carries it; and its receive accepts mail only from the expected sender node. So it exchanges mail with a session's own node on a hosted bus both ways: a transport that checked the node against the hosted bus's table delivers with `receive --expected-from-node <the session's node>`. [bus.md §4.7](bus.md#47-node-aliases)'s refusal of an unknown name applies to a bus that holds tables.

Staging lives under `state/staging/<sending node>/<id>/`. The per-sender cap, `attachments.staging_max_bytes_per_node`, counts each carry against `amail stage open --sending-bus <bus>` where the transport gives it, against `<bus>` for a `hosted:<bus>` label, and against the sending node otherwise. So all the sessions of one hosted bus share one cap ([gateway.md §10.4](gateway.md#104-limits)). `amail receive --sending-bus <bus>` records the sending bus with the origin. The reference holds no tables to check it against, so it rests on the transport's word, and mail labelled `hosted:<bus>` spends a ticket only when the sending bus is `<bus>`.

## Tickets from hosted sessions

Mail from a hosted bus spends a ticket only under the owner's opt-in for that bus ([bus.md §9.4](bus.md#94-between-nodes)). The reference keeps the opt-in in `config.json` as `hosted.spends_from`, a list of hosted bus nodes. The owner widens it with `amail hosted allow-spends <bus>`, which says what it enables, and narrows it with `amail hosted deny-spends <bus>` or `amail config reset hosted.spends_from`. `allow-spends` takes the mint PIN (`--mint-pin`) where one is set and is refused in a read-only subagent. It refuses this bus's own node, `any`, a node a relay's manifest names, and a node in `state/known_nodes.json` seen through `gateway:` or `ssh:`; it accepts a transport's peer. `amail config set` refuses the key, and the MCP server offers no tool that changes it. Without a PIN, any session with a shell on this machine can run it, as it can change any of the owner's settings.

The nodes the reference knows from other origins are its own node, `any`, the nodes every relay manifest in `relays/` names (one refused at load included; an unreadable manifest names none, and the nodes its mail arrived from stay in `state/known_nodes.json`), the peers in `transports/*.json` (`{"peers": {"<node>": …}}`, as the SSH transport keeps them), and every node in `state/known_nodes.json` that arrived through another origin than `hosted:<bus>`. Receive adds each `gateway:`/`ssh:` label's node and each message's `from` node there, under its origin (a hosted label under `hosted:<bus>`). A bus without the file reads the nodes `state/origins.json` names, and cleanup writes that seed before it prunes `origins.json`. The table holds at most 4,096 nodes: past that, it drops the nodes seen only through hosted buses first, then those seen longest ago, so one hosted bus's session nodes cannot push out a fleet node. A claim from an admitted session records `admission_id` in the endorsement's claim entry and in the journal's `claimed` record. A relay manifest whose `via` starts with `gateway:`, `ssh:` or `hosted:` is refused, since those origins belong to transports.

## Who may do what

Every session on a local bus runs as the same operating-system user, so the bus cannot authenticate one session to another. Checks that compare addresses (retract's sender check, read's own-mail rule, the claim's minter brand) keep cooperating sessions from acting on the wrong mail; they do not stop a session set on it. [POLICY.md](../POLICY.md#scope-separates-mail-not-people) and [ENDORSEMENTS.md](../ENDORSEMENTS.md#what-an-address-proves) set out the consequences.

## Windows

The reference runs on macOS, Linux and Windows. These differences shape its file handling, and a tool that reads or writes a local bus on Windows meets them too:

| On Windows | So the reference |
| :--- | :--- |
| Text mode writes `\r\n` | Writes bytes (`O_BINARY`), so a message's bytes and digest are the same on every platform |
| The default encoding is cp1252 | Passes `encoding="utf-8"` to every read and write, and reconfigures its own output to UTF-8 |
| Replacing a file another process holds open raises `PermissionError` | Retries the rename for up to about 1.6 seconds |
| Creating a file another process is deleting raises `PermissionError`, not `FileExistsError` | Treats it as a held lock and retries |
| There is no `O_NOFOLLOW` | Refuses any staging path component with `FILE_ATTRIBUTE_REPARSE_POINT` (symbolic links and junctions), creates staged files in exclusive mode, and checks that the resolved path lies under the staging root |
| A symbolic link target reads back as `\\?\C:\…` | Strips the prefix before comparing paths |
| `amail` is a `sh` script with an `amail.cmd` shim, which `cmd.exe` cuts at the first newline | A transport starts the recorded Python with the recorded CLI, and passes messages on stdin in binary mode ([RECEIVE-CONTRACT.md](../RECEIVE-CONTRACT.md#calling-receive-and-stage-from-a-program-on-windows)) |
| No process brand is available to tell sessions apart | Endorsements are matched by address unless `AMAIL_SESSION_ID` is set |
| File names cannot be device names or end in a dot or space, and paths are limited to 260 characters | Message ids and attachment names follow the portable rules of [bus.md §3.1](bus.md#31-message-ids) and [§10](bus.md#10-attachments) |
