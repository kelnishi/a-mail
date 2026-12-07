# `amail receive`: the gateway contract

What an external transport or gateway forwarder can rely on when it carries a-mail between machines: delivering into a bus, carrying a message's attachments, draining a bus's outbox, negotiating which transport does that, and answering ticket lookups. a-mail runs no transport of its own. Any program that carries files between machines and keeps this contract can carry mail; [`transports/ssh/`](../transports/ssh/README.md) is a reference implementation that nothing starts.

## Invocation

```text
amail [--home <dir>] receive --file <path|-> (--via <label> | --local) [--expected-node <node> | --any-node] [--expected-from-node <node>] [--allow-unregistered] [--json]
```

- `--file -` reads the message from stdin (recommended for gateways). Whether `--file -` or a file path is passed, `from` is always validated and the inbox filename is always derived from validated frontmatter (never taken from the caller's path).
- **Default node guard:** `receive` expects `to`'s `@<node>` to match this machine's local node (`$AMAIL_NODE`, then `config.json` `node`, then sanitized hostname). Pass `--expected-node <node>` to require a specific node, or `--any-node` to explicitly bypass the node check.
- **Registered agent guard:** `receive` refuses messages whose destination `<harness>` (the part before any `.<model>`, `/<project>`, or `@<node>`) is not registered in `config.json` (`agents`), exiting `1` without creating `inbox/<harness>/`. Register harnesses with `amail agents add <harness>` (dots are not allowed in registered harness names) or pass `--allow-unregistered` to override.
- **Origin (`--via` or `--local`, one required):** a transport passes `--via <label>` (1–120 printable chars, e.g. `gateway:mac-studio` or `guest:partner`), recorded in `state/origins.json` keyed by `id` before the message is written. `invoke` refuses any message with an origin, so mail from another machine never starts an agent. `--local` delivers with no origin, as local mail that `invoke` may run; it exists for a caller on this machine. The origin is required because a transport that forgot it would otherwise deliver mail `invoke` treats as local. The `.md` message file itself remains untouched byte-for-byte; `list --json`, `read`, `check`, `hook-check`, and MCP tools surface `via` automatically.
- **Sender node guard (`--expected-from-node <node>`):** refuses a message whose `from` does not name `@<node>`. A transport that authenticates its peer passes the peer's node here, so a message cannot claim a sender on another machine.

### Origin labels and what they prove

A label is recorded as the message's origin and shown to the session that reads it. Two prefixes also say that the transport authenticated the sending node, and only mail with one of them can spend a ticket (`docs/ENDORSEMENTS.md`, Between nodes):

| Label | What the transport verified | Spends a ticket |
| :--- | :--- | :--- |
| `gateway:<node>` | `<node>` is a member of the owner's fleet, identified by the network the transport runs on | Yes |
| `ssh:<node>` | The sender's SSH key is the one the receiving account's `authorized_keys` pins to `<node>` with a forced command | Yes |
| anything else (`relay:…`, `guest:…`) | Whatever that transport states | No |

A transport passes `--expected-from-node <node>` with either authenticated label, naming the same node. A transport that cannot say what it verified uses another prefix.
- `--home` (before the verb) or `$AMAIL_HOME` selects the bus (default `~/.a-mail`).
- `amail post` files relay messages through the same delivery path, with the relay rules in place of the node guard ([RELAYS.md](RELAYS.md)).

## Message format

UTF-8 text: a flat YAML frontmatter block between `---` lines, followed by a Markdown body.

- A leading UTF-8 byte-order mark (`U+FEFF`, commonly written by PowerShell and Windows editors) is stripped before parsing in `receive`, `read`/`list`/`check`, `config.json` loading, and `amail-notify.sh`.
- CRLF is accepted for parsing. The message is stored **byte-for-byte as received**, except that a `spend_code` line is removed (see [Fields](#fields)).
- Frontmatter is flat `key: value` lines (`null`/`~`, `true`/`false`, integers, `"double-quoted"`, `'single-quoted'`, or bare text). Lines without `:` and `#` comments are ignored.
- Header lines end only at `\n` (after CRLF). `receive` refuses frontmatter holding a character that another line splitter treats as a line end (a carriage return not followed by a line feed, vertical tab, form feed, U+001C–U+001E, U+0085, U+2028, U+2029): a transport reading the same text with `str.splitlines()` or similar would otherwise see a header line a-mail does not.
- `id`, `from`, `to`, `reply_to`, `ticket`, `spend_code` and `attachments` each appear at most once and start their line exactly (`from:`, never ` from:` or `from :`). A transport that checks the first copy while a parser keeps the last would let a message claim one sender and be stored as another, so `receive` refuses both forms.

## Fields

| Field | Required by `receive` | Checked | Notes |
| :--- | :--- | :--- | :--- |
| `id` | **Yes** | Non-empty; no `/`, `\` or `..` | Duplicate key (matched against `id` only) |
| `to` | **Yes** | `<agent>[/<project>][@<node>]` against the patterns below | Selects `inbox/<agent>/` |
| `from` | **Yes** | `<agent>[/<project>][@<node>]` against the patterns below | Always validated regardless of `--file` source |
| `subject` | No | No | Used for the sanitized filename slug |
| `created_at` | No | No | Its digits are used for the filename stamp when 14 digits are present |
| `ticket` | No | Refused with `--local` | The endorsement a request spends; the minter's `claim` checks it (`docs/ENDORSEMENTS.md`) |
| `spend_code` | No | At most once | Never filed: the line is removed before the message is written. With a `ticket` and an authenticated origin (`gateway:<node>` or `ssh:<node>`), the code is first bound to that ticket on this bus; a wrong code is dropped, and the request is then held at claim |
| `attachments` | No | Names, sizes and digests against the staged files ([Attachments](#attachments)) | A one-line JSON array. From a relay's `post` it names the request files the message delivers ([From a relay](#from-a-relay)). With it, `receive` files the message only once the files are staged and verified, and rewrites each `path` to the received copy |
| `thread_id`, `thread_name`, `in_reply_to`, `reply_to`, `priority`, `rsvp`, `model`, `tokens_*`, `status`, … | No | No | Stored byte-for-byte as sent |

### Address Patterns (lowercased before matching)

Canonical format: `[<ui>.]<harness>[/<project>][@<node>]`. Requested models travel in the `requested_model` frontmatter header rather than in the address.

- **`<harness>`** owns `inbox/<harness>/` and is the key checked against `config.json["agents"]`.
- **`<ui>.`** (e.g. `gemini.antigravity`, `desktop.claude`, `cli.claude`, `t3.claude`) scopes delivery within `inbox/<harness>/`: mail to `t3.claude/my-repo@node` delivers into `inbox/claude/` with the full `to` preserved; `amail check claude` sees it, `amail check t3.claude/my-repo` sees it, and `desktop.claude/my-repo` hides it.
- `<harness>.<model>` addresses (the v0.2.0 format) are rejected by MCP `amail_send`/`amail_reply`; `receive` accepts messages from peers that use them.

| Part | Pattern | Extra Rules |
| :--- | :--- | :--- |
| `<harness>` | `^[a-z0-9][a-z0-9_-]{0,31}$` | No dots (`agents add` enforces this) |
| `<model>` *(after first `.`)* | `^[a-z0-9](?:[a-z0-9_.-]{0,30}[a-z0-9])?$` | No `..`, no leading/trailing `.` (e.g. `fable-5-2`, `sonnet-4.6`) |
| `<project>` (scope) | `^[a-z0-9](?:[a-z0-9_.-]{0,30}[a-z0-9])?$` | No `..`, no leading/trailing `.` |
| `<node>` | `^[a-z0-9](?:[a-z0-9.-]{0,61}[a-z0-9])?$` | No `..`, no leading/trailing `.` |

## Duplicates

Before writing, `receive` searches the bus (`inbox/`, `outbox/`, `processing/`, `archive/`) by **exact frontmatter `id` only** (never matching `thread_name` or filename). If one or more copies with that `id` exist, `receive` writes nothing and exits `0` with `"duplicate": true`. With `--via`, the existing copy must carry the same provenance: an `id` already taken by a local message or by another transport's message exits `1`, because it is a different message rather than a retry. `receive` records provenance before it writes the message, so a retry after a failed write finds it.

## Finding the program to start

A transport starts a-mail from what the bus records, never from a path of its own choosing, so it follows `amail update` and plugin updates without being reconfigured:

| Install | What to start |
| :--- | :--- |
| Set up with `amail setup` (package or checkout), macOS and Linux | `~/.a-mail/bin/amail`, the launcher |
| Any install, any platform | the `python` and `cli` pair in `~/.a-mail/state/install.json`: `<python> <cli> <args>` |
| A coding app's plugin only (`"source": "plugin"`, `"launcher": null`) | the same pair; the plugin's copy writes the record on each run and refreshes it when the plugin's folder changes |

A send to another node reports `"waiting_for_transport": true`, with a `notice` saying so, when no transport holds the outbox lease.

## Calling `receive` and `stage` from a program on Windows

`amail` is installed as a `sh` script with an `amail.cmd` shim, and a program cannot start either with an argument list (Node refuses to spawn a `.cmd` without a shell, and a shell would parse the arguments). Start the recorded Python with the recorded CLI instead (both from `state/install.json`, above):

```text
<python> <cli> receive --file - --via gateway:<peer> --json
```

`receive` and `stage` read stdin as bytes, so the stored message and the staged files match what was sent under any code page. Write to the child's stdin in binary mode: a text-mode pipe turns `\n` into `\r\n` and corrupts a `put` stream. A `.cmd` shim also cuts its argument list at a newline, which is a second reason to start Python directly. Set `PYTHONUTF8=1` for the child anyway, so its own output and errors are UTF-8.

## Size Limit

Both `amail receive` and `amail send` enforce a strict **64 KiB (`65536` bytes)** UTF-8 ceiling. Oversized messages exit with code **`4`** and write nothing. The ceiling covers the message file only; attachments have their own [limits](#limits).

## Output and Exit Codes

| Exit | Meaning | Gateway Action | stdout (`--json`) | stderr |
| :--- | :--- | :--- | :--- | :--- |
| `0` | Delivered | Mark sent (`archive --status forwarded`) | `{"id", "duplicate": false, "state": "inbox/<agent>", "agent", "node", "via", "path"}`, plus `spend_code_bound` when the message carried a code and `attachments_dir` when it carried attachments | — |
| `0` | Already on bus | Mark sent (idempotent retry) | `{"id", "duplicate": true, "state", "agent", "node", "via", "path"}` | — |
| `1` | Rejected (malformed, bad `id`/`to`/`from`/`--via`, a routing key written twice or padded, a forbidden line-end character, wrong node, wrong sender node, unregistered agent, missing file) | **Do not retry** | nothing | `amail error: <reason>` |
| `2` | Bad CLI arguments (`argparse`), including neither or both of `--via` and `--local` | **Do not retry** | nothing | usage |
| `3` | Temporary I/O / OS failure (read-only inbox, full disk, permissions) | **Retry** | nothing | single-line `amail error: <reason>` (no traceback) |
| `4` | Too large (> 64 KiB) | **Do not retry** | nothing | `amail error: <reason>` |
| `5` | The message declares attachments, and no `stage open` holds it or a file is missing or short | **Retry**: `stage have`, carry what is missing, then deliver again | nothing | `amail error: <reason>` |
| `6` | An attachment fails its size or digest, a manifest fails, or a name breaks the rules | **Do not retry.** `receive` has removed the staging | nothing | `amail error: <reason>` |

## Writes

Delivery is atomic: a hidden `.tmp.*` file created with `0600` permissions in the target inbox, `fsync`, then `os.replace`. The inbox filename is always derived from validated frontmatter: `<YYYYMMDD-HHMMSS>_<from>_to_<to>_<slug>.md` (with `/` encoded as `~`). If that name already exists, `_<last part of id>` is appended.

With `--via <label>`, a new delivery writes a sidecar entry under `state/origins.json` (`0600`, atomic write) before the message, without modifying the `.md` file.

`receive` never executes anything from the message, never starts an agent, and takes no shell argument from the message content.

## Outbox Contract (Sender Side)

A transport drains `~/.a-mail/outbox/<node>/` only while it holds the transport lease ([Gateway negotiation](#gateway-negotiation-the-transport-lease)), and passes its token as `--lease <token>` on each call below. Without `--lease` the calls behave the same, for a transport that predates the lease.

1. **Enumerating pending outbox messages:**
   ```text
   amail list --state outbox --lease <token> --json
   ```
   Each JSON row includes `id`, `target_node` (destination `@<node>`), `path` (exact `.md` path), `size` (bytes), `from`, `to`, `subject`, `created_at`, `state`, and `via`. A row for a message with attachments also has `attachments`: the frontmatter entries, plus `manifest_path` for a folder. Such a message is carried first ([Attachments](#attachments)).
2. **Marking successful delivery:**
   ```text
   amail move <id> archive --status forwarded --lease <token>
   ```
3. **Marking permanent failure (undeliverable):**
   ```text
   amail move <id> archive --status undeliverable --reason "<clear reason>" --lease <token>
   ```
   - Moves the message to `archive/YYYY-MM/` with `status: undeliverable` and `undeliverable_reason: "<reason>"` in frontmatter.
   - Records an unacknowledged notice in `state/undeliverable.json` so the original sender sees it on their next `amail hook-check <sender>` (non-destructive peek) and `amail check <sender>` / `amail_check` (surfaces once and marks acknowledged).

   A move to the archive removes a `spend_code` line from the sender's copy, whatever its status.
4. **Answering a ticket lookup (optional).** A transport that lets a session ask another node for tickets offers a command when it takes the lease (`transport take --lookup '["<program>", "<arg>", ...]'`), so the command in force always belongs to the transport carrying the mail. a-mail runs it as `<command...> <node> --for <address>` with no shell, waits 8 seconds at most, and reads `{"node", "endorsements", "reason"}` from stdout. On the answering node the transport runs `amail endorse --list --for <address>@<authenticated node> --json` and passes on, for each row with `status: live`, its `id`, `minter`, `words`, `standing`, `tickets_left`, `expires_at`, `requires_spend_code`, `covers_untagged` and `accepts_attachments`. A row without `covers_untagged` or `accepts_attachments` reads as false, so the asking session reports that a plain request, or one with attachments, spends nothing. `docs/ENDORSEMENTS.md` (Between nodes) has the whole flow.

## Attachments

A message can name files and folders (`send --attach`). The message stays under 64 KiB and records each attachment's size and SHA-256; the files travel separately, into the receiving node's staging, before the message is delivered. `receive` files the message only when every staged file matches what the message declared, so a session never reads a message whose files are partial or changed.

### What the message declares

`attachments` is one frontmatter line holding a JSON array:

| Field | Kind | Meaning |
| :--- | :--- | :--- |
| `name` | both | Unique in the message; the name the attachment is filed under |
| `path` | both | The sender's path. After `receive`, the received copy, with the sender's path kept as `origin_path` |
| `kind` | both | `file` or `dir` |
| `bytes` | both | The file's size; for a folder, the sum of its files |
| `sha256` | both | The file's digest; for a folder, the digest of its manifest's exact bytes |
| `files` | `dir` | Files the folder holds |
| `manifest_bytes` | `dir` | Size of the folder's manifest, so a receiver can reserve and bound it before it arrives |

A folder's **manifest** is one JSON line per file, `{"path": "<relative, / separated>", "bytes": n, "sha256": "…"}`, sorted by path. `send` writes it beside the message as `outbox/<node>/<id>.manifest.<name>.jsonl`. Its digest in the frontmatter binds it, so a changed manifest fails verification instead of redefining the folder.

**Names.** An attachment's `name`, and every path in a manifest, is one or more segments of letters, digits, `.`, `_`, `-` and space, joined by `/`. No segment is empty, `.` or `..`, ends in a dot or a space, or is a Windows device name (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`, with or without an extension). No two entries, and no two folders, differ only in case, no entry is both a file and a folder, and none is longer than 200 characters, which keeps `~/.a-mail/attachments/<id>/<name>` inside Windows' 260-character path limit. `stage` and `receive` apply these rules again, since a peer need not run a-mail's own `send`.

### Carrying

Each step is one call on the receiving node.

1. **List.** `amail list --state outbox --lease <token> --json` gives the `attachments` rows above.
2. **Open.** `amail stage open` with the message file on stdin. A refusal ends the carry before any file moves: archive the message `undeliverable` with the reason. `"duplicate": true` means the message is already on the receiving bus, so skip to delivery.
3. **Have.** `amail stage have` lists every file the message declares, with its size and the bytes held.
4. **Put.** Stream what is missing, many files per call, reading each file from the held offset. Hash every file from its first byte, re-reading the held prefix locally, so a file changed since `send` is caught. On a size or digest mismatch, call `amail stage drop` and archive the message `undeliverable` with a reason naming the file.
5. **Deliver.** `receive`: `0` archives the message `forwarded`; `5` means something is missing, so go back to step 3; `6` archives it `undeliverable`.

A folder's files appear in `have` once its manifest is held, so the first put carries the manifests. A carry can outlast the lease's 90-second default, so a transport carrying attachments takes a TTL of at least 300 seconds and renews on a timer, whatever the carry is doing. If it loses the lease, the next holder opens the same message (an open repeated with the same bytes changes nothing), asks `have` and resumes.

A transport gives up on a message after an hour with no progress: the peer unreachable, or `have` showing no more bytes than an hour before. Time since the message was written is the wrong clock for a large carry that keeps moving.

### `amail stage`

```text
amail stage <open|have|put|drop> --id <message id> --via <label> --expected-from-node <node> [--json]
```

Every subcommand takes the origin and sender node that `receive` will get, so a transport stages only for mail from the peer it authenticated. Staging lives under `state/staging/<from node>/<id>/`. Output is always JSON on stdout.

| Subcommand | stdin | Does |
| :--- | :--- | :--- |
| `open` | The message file, byte for byte what `receive` will get | Checks it as `receive` would (sender node, recipient, this node, frontmatter, names, limits) without filing it. Records its digest and declared attachments, and reserves their total against the staging caps. Prints `have`'s answer with `"duplicate": false` and `reserved` (the bytes reserved), or `{"id", "duplicate": true}` when the message is already on the bus. Repeating it with the same bytes changes nothing; other bytes under the same id are refused |
| `have` | — | Prints `{"id", "complete", "files": [{"name", "path", "bytes", "held"}]}`. A folder's manifest is a row with `"manifest": true` and `path` `null`; its files follow once the manifest is held |
| `put` | A stream of records | Writes each record's bytes. Prints `have`'s answer for the files it touched |
| `drop` | — | Removes the message's staging and releases its reservation. Prints `{"id", "dropped"}`, and succeeds with `"dropped": false` when there is nothing to drop, including a message never opened |

**The `put` stream** is a sequence of records. Each record is one JSON header line, `{"name", "path", "offset", "bytes"}`, at most 4 KiB, followed by exactly `bytes` raw bytes. `path` is present for a file inside a folder; `name` plus `"manifest": true` addresses a folder's manifest. The stream ends with `{"end": true}`. A transport sizes its batches; the reference transport sends up to 64 MiB or 1,000 files per call.

**Offsets.** A record's `offset` may be at most the bytes already held for its file. Bytes before the held count are skipped and the rest are appended, so resending a chunk already held changes nothing. An offset past the held count leaves a gap: `put` refuses it with exit `5` and prints the held counts, so the transport realigns in one call. A record may not write past the size the message declared. A stream that ends inside a record keeps what arrived and exits `3`.

| Exit | Meaning | Transport action |
| :--- | :--- | :--- |
| `0` | Done | Go on; stdout is the JSON above |
| `1` | Refused: the message fails `receive`'s checks, a name breaks the rules, a file is not declared, a write runs past its declared size, a link sits in staging, or the id was opened with other bytes | **Do not retry.** `drop`, then archive `undeliverable` with the reason |
| `2` | Bad arguments, including an id that is not 1–128 letters, digits, `.`, `_` or `-`, ends in a dot, or is a Windows device name (`CON`, `nul.1`) | **Do not retry** |
| `3` | Temporary I/O failure, or a stream that ended early | **Retry** |
| `4` | The message exceeds this node's per-message limits | **Do not retry.** Archive `undeliverable`; the reason names the limit |
| `5` | `put` offset past the bytes held (stdout holds the held counts); or `put` or `have` before an `open` | **Realign** from the held counts, or `open` first |
| `7` | Staging is full (this sender's cap or the node's total) | **Retry later**, when other carries finish or stale staging ages out |

**No links in staging.** Only `stage` creates entries under `state/staging/`, which a-mail creates `0700`, so a link there means another local process put it there. Before writing, `stage` checks every path component below the staging root and refuses a link with exit `1`. On macOS and Linux it creates files with `O_CREAT | O_EXCL | O_NOFOLLOW` and appends with `O_NOFOLLOW`. Windows has no `O_NOFOLLOW`: there `stage` refuses any component with `FILE_ATTRIBUTE_REPARSE_POINT` (symlinks and junctions), creates files in exclusive mode, and checks that the resolved path lies under the staging root.

### Receiving

`receive` takes no extra flag. For a message that declares attachments it needs an `open` for that id with the same message digest, and then:

1. Each file must be present, of the declared size and digest. A folder's manifest must match its digest, and every file it lists must match its line.
2. Everything moves to `~/.a-mail/attachments/<id>/<name>`. Staging and the attachments folder are both under `~/.a-mail/`, so each move is a rename on one filesystem.
3. Each `path` is rewritten to the received copy, and the sender's path is kept as `origin_path`. The message is filed, and the staging and its reservation are released.

A crash between the move and the filing leaves `attachments/<id>/` complete and the message unfiled; the transport's retry finds the files in place, checks them again and files the message. A delivery of a message already on the bus drops its staging. Received files have mode `0600` and no execute bit, so running one is always a separate step.

Local delivery moves nothing: the recipient reads the sender's path, and the declared sizes and digests tell it whether a file changed after it was sent.

### From a relay

A relay's `amail post` (MCP `amail_post`) delivers files that a carrier downloaded, with no staging: the request lists each file as `{name, path}`, and the message's `attachments` header names the ones it delivers. Relay mail is external, so each file is at most 64 KiB. `post` refuses a link or junction at a file's path, and applies the name rules, the secret names and these limits, all before it writes anything. A refused attachment refuses the whole post: exit `1`, or `4` for a file over 64 KiB or past a limit, with no message and no file left behind. A post that passes copies the files to `~/.a-mail/attachments/<id>/<name>` and writes the header fields above for each (`name`, `path`, `kind`, `bytes`, `sha256`), so a reader sees relay and node attachments the same way. [RELAYS.md](RELAYS.md#attachments) has the request and the refusals.

### Limits

Each node bounds what it accepts, in `config.json`:

| Setting | Default | Meaning |
| :--- | :--- | :--- |
| `attachments.max_bytes` | 1 GiB | Total size of one message's attachments |
| `attachments.max_files` | 10,000 | Files in one message, counting each manifest line |
| `attachments.staging_max_bytes_per_node` | 4 GiB | Staging reserved for messages from one sending node at once |
| `attachments.staging_max_bytes` | 16 GiB | Staging reserved on this node in all |
| `attachments.staging_hours` | 24 | Staging for a message that never arrived is removed after this long (`amail cleanup`) |

`send` checks the sending node's per-message limits. `stage open` checks the receiving node's: a message over a per-message limit is refused with exit `4`, and one that would pass a staging cap waits with exit `7`. The caps count what `open` reserved, not what has arrived, so a peer cannot hold more than its cap by opening many messages. A transport may impose lower limits of its own.

## Gateway negotiation: the transport lease

Two transports draining one outbox race to send and archive the same file, and two ticket lookups answer for different carriers. The bus therefore records which transport is in charge: one at a time holds the **transport lease** (`state/transport.json`) and keeps it with a heartbeat, and a-mail decides who yields. The lease covers draining the outbox and answering ticket lookups. It does not cover receiving: any transport may deliver with `receive`, and a message already on the bus is dropped by its `id`.

### Verbs

| Verb | Success (exit 0) | Refusal |
| :--- | :--- | :--- |
| `amail transport take --name <t> [--lookup '<argv JSON>'] [--ttl <s>] --json` | `{"granted": true, "name", "token", "epoch", "renew_every", "order", "holder"}` | exit `10`: `{"granted": false, "name", "order", "holder"}`, with no token |
| `amail transport release --token <tok> --json` | `{"released": true, "name", "epoch"}` | exit `0`: `{"released": false, "reason"}` when the token is not current |
| `amail transport status --json` | `{"holder", "order", "ticket_lookup": {"source", "argv"}, "history"}` | — |

`holder` is `{"name", "epoch", "since", "heartbeat_at", "expires_at", "ttl", "lookup", "fresh"}`, or `null` in `status` when no transport has held the lease.

- **Taking and renewing.** A take by the holder's own name renews the lease and keeps its token and epoch, so a restarted transport carries on; `--lookup` replaces the stored lookup when given. A refused take writes nothing, so a lower-ranked transport may repeat it at every interval.
- **TTL.** `--ttl` is 15 to 1800 seconds (default 90). Renew every `renew_every` seconds (a third of the TTL, at least 5). Fencing, not the TTL, keeps delivery correct; the TTL sets how long mail waits after a holder stops without releasing.
- **Heartbeat.** A `list` or `move` with the current token counts as a renewal, so a busy transport renews as it works.
- **Release** at the point the owner turns the transport off, not at every restart: a release hands the bus to the next transport at once, and a holder that stays down lapses after its TTL anyway.

### Who holds it

| Situation | Outcome |
| :--- | :--- |
| No holder, or the holder's heartbeat is older than its TTL | Any take is granted, with a new epoch and token |
| The owner's `transport.order` ranks the taker above the holder | The taker pre-empts; the old holder's token stops working |
| Otherwise | The holder keeps the lease; the take gets exit `10` |

Names absent from `transport.order` rank after every name in it, in no order among themselves. The reference transport's name, `ssh`, ranks after every other name unless the order lists it.

### Fencing

`list` and `move` with `--lease <token>` refuse a token that is not the current holder's with exit `10`, and only for that reason. With `--json` the refusal prints `{"error": "lease", "reason", "holder", "expires_at", "epoch"}` on stdout, so the transport can say which transport carries the mail and until when. A transport that loses the lease in the middle of a send therefore cannot archive what the new holder carries; at worst a message is sent twice and dropped by `id` at the receiver.

The token fences; it is not a secret, and the lease is not a permission. Every session on the machine can read `state/transport.json`. a-mail prints the token only in `take`'s JSON, and a transport keeps it in memory and out of its logs.

### A transport's life cycle

1. At start, and when the owner turns it on, `transport take --name <t> --lookup '<its lookup argv>' --ttl <s> --json`.
2. While it holds the lease: drain the outbox with `--lease <token>` on `list` and `move`, and renew on a timer.
3. On exit `10` from `take`, `list` or `move`: drop the token and stop draining. Keep receiving and keep answering other nodes' ticket lookups. Try `take` again at each renewal interval, so the transport resumes when the holder lapses or the order changes.
4. When the owner turns it off: `transport release --token <token>`.

## Configuration

The keys a transport and its owner set. `amail config get <key> --json` prints `{"key", "value", "default", "source", "type", "description"}`, with `value` `null` when unset; `amail config reset <key>` clears one.

| Setting | Set by | Meaning |
| :--- | :--- | :--- |
| `amail node set <node>` | the owner, or a transport that names machines (once) | This machine's name in addresses. `any` is refused: in a spender it means every node |
| `transport.order` | the owner | JSON array of transport names, highest first (`'["izakaya", "ssh"]'`) |
| `attachments.*` | the owner | The [attachment limits](#limits) this node accepts |
| `attachments.allow_names` | the owner | JSON array of file names `send` attaches despite the secret-name check (`docs/CLI.md`) |
| `transport.ticket_lookup` | the owner, rarely | JSON argument array; overrides the holder's lookup. Without it, the fresh holder's `--lookup` is used, and a lapsed holder's never is |
| `--lease`, `--lookup`, `--ttl` | the transport, per call | As above; a transport writes no config to negotiate |

A transport gates on `amail --version` (`amail X.Y.Z`): the lease, `--lease`, ticket lookups and `ssh:` origins need 0.9.0 or later; `stage` and attachments need 0.16.0 or later.

## Remaining Planned Work

| # | Item | Status |
| :--- | :--- | :--- |
| 8 | Persistent ID index under `state/` so `receive` avoids full-bus scans at high volume | Later |
| 9 | A lease scoped to destination nodes (`transport take --nodes …`), so one transport carries the fleet's members and another the nodes outside it | Later |
