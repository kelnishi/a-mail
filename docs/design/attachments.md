# Design note: attachments between nodes

**Status:** accepted design, built: §1–§9 in 0.16.0, and §10 (relays) in 0.16.2. It answers issue #67, the review on it, and the transport review on PR #69. [`docs/RECEIVE-CONTRACT.md`](../RECEIVE-CONTRACT.md) is the reference for transports.

On one machine a message names a file by its path, and the reader opens it. Addressed to another node, the same path names nothing there, so an agent that hands work across machines has to move the files some other way and then say where they went. A transport already carries the message. It can carry the files the message names, if a-mail says which files those are, checks them on arrival, and puts them where the reader will look.

## Recommendation

Attachments are recorded at `send`. The transport opens the carry by handing the receiving node the message, which checks it before accepting a byte. It then streams the files into a-mail's own staging through `amail stage`, and delivers the message last. `receive` verifies what was staged before it files the message, so a message never arrives ahead of its files.

| Piece | Shape |
| :--- | :--- |
| `send --attach <path>` | Records each file or folder in the frontmatter with its size and SHA-256. A folder gets a manifest, a file beside the spooled message |
| `amail stage open` | The receiving node checks the message as `receive` would, without filing it, and reserves staging for the sizes it declares |
| `amail stage put` / `have` / `drop` | Many files per call into `state/staging/`; what is held, for the whole message in one answer; and discarding a carry |
| `receive` | Verifies everything staged against the frontmatter, moves it to `attachments/<message id>/`, rewrites each path, then files the message. A failure files nothing |
| `amail cleanup` | Removes attachments of messages that have left the bus, and stale staging |

a-mail writes every staged byte itself. A folder that a transport filled could hold links, `..` paths and names Windows refuses, and `receive` would have to defend against anything a peer can put in a directory. When only `stage` writes into staging, none of that can be there. Streaming over stdin also suits a transport whose remote end runs a fixed set of commands, such as the SSH reference transport's forced command, which cannot safely allow rsync or scp.

## 1. Sending

`amail send --attach <path>` (repeatable) and `attachments: [<path>, ...]` on `amail_send` record each item:

```yaml
attachments:
  - name: build.tar            # unique in the message; see "Names" below
    path: /Users/me/out/build.tar
    kind: file
    bytes: 104857600
    sha256: 3f1c…
  - name: fixtures
    path: /Users/me/repo/tests/fixtures
    kind: dir
    files: 42
    bytes: 5242880
    sha256: 9ab0…              # digest of the manifest's exact bytes
    manifest_bytes: 3412       # size of the manifest
```

- **Folders.** `send` walks the folder without following links and records a manifest: one JSON line per file, `{"path": "<relative, / separated>", "bytes": n, "sha256": "…"}`, sorted by path. It skips `.git/`: a repository's history and its `config`, which can hold credentials, are not the work being handed over. The manifest is written as `outbox/<node>/<id>.manifest.<name>.jsonl`. Its digest in the frontmatter binds it, so a changed manifest fails verification instead of redefining the folder. Its size is recorded as `manifest_bytes`, so a receiver can reserve staging for it and refuse a put past it before the manifest arrives.
- **Links.** A link given to `--attach` and a link inside a folder are both refused. Following them would send whatever they point at, which the sender may never have looked at.
- **The message limit** stays 64 KiB and covers the frontmatter only. Attachment size is bounded separately (see [Limits](#7-limits)).
- **Local delivery** moves nothing. The recipient reads the sender's path. The frontmatter carries sizes and digests, so a reader can tell whether a file changed after it was sent.

### Names

An attachment's `name`, and every path in a manifest, must be portable to every node the user runs:

- one or more segments of letters, digits, `.`, `_`, `-` and space, joined by `/`, with no empty segment, no `.` or `..` segment, and no leading `/`;
- no segment ending in a dot or a space, and none that is a Windows device name (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`, with or without an extension);
- no two entries, and no two folders, that differ only in case;
- at most 200 characters in all, so `~/.a-mail/attachments/<id>/<name>` stays inside Windows' 260-character path limit for an ordinary home folder.

`send` refuses a name that fails, naming the file. `stage` and `receive` apply the same rules again, since a peer need not run a-mail's own `send`.

### Secret names

`send` has no secret check for bodies: the skill tells agents to keep secrets out of mail. A file is different, because an agent attaching a folder may never read each file in it. So `send` refuses an attachment, or a folder containing a file, that matches this list:

| Refused | Examples |
| :--- | :--- |
| Environment files | `.env`, `.env.*` (except `.env.example`, `.env.sample`) |
| Private keys and certificates | `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa`, `id_ed25519`, `id_ecdsa`, `id_dsa` (their `.pub` files pass) |
| Credential files | `.netrc`, `.git-credentials`, `credentials`, `credentials.json` |
| Package-manager configs holding a credential | `.npmrc` with an `_authToken`, `_auth` or `_password` line; `.pypirc` with a `password` line, in any case |

Most repositories carry an `.npmrc` with only a registry URL, so those two are refused only when they hold a credential line. The refusal names the file and says how to proceed: leave it out, or have the owner add its name to `attachments.allow_names` in `config.json`. A read-only subagent cannot add one, since `amail config set` is refused there. This is a name check with two small content checks, not a scan, and the docs say no more than that.

## 2. Carrying

A transport carries a message's attachments before it delivers the message. Each step is one call on the receiving node.

1. **List.** `amail list --state outbox --lease <token> --json` gives each row an `attachments` array: the frontmatter fields plus `manifest_path` for a folder.
2. **Open.** `amail stage open` with the message file on stdin. The receiver checks it as `receive` would and reserves staging for the declared sizes. A refusal ends the carry before any file moves: the transport archives the message `undeliverable` with the reason. An answer of `duplicate: true` means the message is already on the receiving bus, so the transport skips to delivery.
3. **Have.** `amail stage have` answers for the whole message: each file, its size and how many bytes are held.
4. **Put.** The transport streams what is missing, many files per call, reading each sender file from the held offset. It hashes every file from its first byte, re-reading the held prefix locally, so a file changed since `send` is caught. On a size or digest mismatch it calls `amail stage drop`, archives the message `undeliverable` with a reason naming the file, and stops.
5. **Deliver.** `receive`, as today: `0` archives the message `forwarded`; `5` means something is missing, so the transport goes back to step 3; `6` archives it `undeliverable`.

**The lease.** A carry can run for minutes, and one chunk on a slow link can take longer than the lease's 90-second default. A transport carrying attachments renews the lease on a timer, every `renew_every` seconds whatever the carry is doing, and takes a TTL of at least 300 seconds. If it loses the lease anyway, the next holder opens the same message (an open repeated with the same bytes changes nothing), asks `have` and resumes. Fencing keeps the archive step correct, as it does for messages.

**Giving up.** A transport gives up on a message after an hour with no progress: the peer unreachable, or `have` showing no more bytes than the hour before. Time since the message was written is the wrong clock for a large carry that keeps making progress.

## 3. `amail stage`

Every subcommand takes `--id <message id> --via <label> --expected-from-node <node>`, as `receive` does, so a transport stages only for mail from the peer it authenticated. Staging lives under `state/staging/<from node>/<id>/`.

| Subcommand | stdin | Does |
| :--- | :--- | :--- |
| `open` | The message file, byte for byte what `receive` will get | Checks it as `receive` would (sender node, recipient, this node, frontmatter, names, limits) without filing it. Records its digest and declared attachments, and reserves their total against the [staging caps](#7-limits). Repeating it with the same bytes changes nothing; different bytes under the same id are refused |
| `have` | — | Prints `{"id", "complete", "files": [{"name", "path", "bytes", "held"}]}` for every declared file, manifests included |
| `put` | A stream of records | Writes each record's bytes. Prints `have`'s answer for the files it touched |
| `drop` | — | Removes the message's staging and releases its reservation. Succeeds with `dropped: false` when there is nothing to drop, including a message never opened, so a carry that gives up at any point can drop safely |

**The `put` stream** is a sequence of records. Each record is one JSON header line, `{"name", "path", "offset", "bytes"}`, at most 4 KiB, followed by exactly `bytes` raw bytes. `path` is present for a file inside a folder; `name` is the attachment, or `name` plus `"manifest": true` for a folder's manifest. The stream ends with `{"end": true}`. A transport sizes its batches; the reference transport sends up to 64 MiB or 1,000 files per call.

**Offsets.** A record's `offset` may be at most the bytes already held for that file. Bytes before the held count are skipped and the rest are appended, so resending a chunk already held changes nothing. An offset past the held count leaves a gap, and `put` refuses it with exit `5` and prints the held counts, so the transport realigns in one call. A record may not write past the size the message declared for its file.

**Exit codes:**

| Exit | Meaning | Transport action |
| :--- | :--- | :--- |
| `0` | Done | Go on; stdout is the JSON above |
| `1` | Refused: the message fails `receive`'s checks, a name breaks the rules, a file is not declared, a write runs past its declared size, or the id was opened with other bytes | **Do not retry.** `drop`, then archive `undeliverable` with the reason |
| `2` | Bad arguments | **Do not retry** |
| `3` | Temporary I/O failure | **Retry** |
| `4` | The message exceeds this node's per-message limits | **Do not retry.** Archive `undeliverable`; the reason names the limit |
| `5` | `put` offset past the bytes held; or `put` or `have` before an `open` | **Realign** from the held counts on stdout, or `open` first |
| `7` | Staging is full (this sender's cap or the node's total) | **Retry later**, when other carries finish or stale staging ages out |

**No links in staging.** Only `stage` creates entries under `state/staging/`, which a-mail creates `0700`. Before writing, `stage` checks every path component below the staging root and refuses a link with exit `1`, since a link there means another local process put it there.
- **macOS and Linux:** it creates files with `O_CREAT | O_EXCL | O_NOFOLLOW` and opens them to append with `O_NOFOLLOW`.
- **Windows** has no `O_NOFOLLOW`. There `stage` refuses any component whose `st_file_attributes` has `FILE_ATTRIBUTE_REPARSE_POINT`, which covers symlinks and junctions. It creates files in exclusive mode, and checks that the final path, resolved and stripped of `\\?\`, lies under the staging root.

**Binary stdin.** `stage` reads `sys.stdin.buffer`. A program calling it on Windows writes to the pipe in binary and calls the console-script executable or `python` with the CLI module directly, never a `.cmd` shim, as the receive contract's section on calling `receive` from a program says for `receive`.

## 4. Receiving

`receive` gains no flag. When a message's frontmatter has `attachments`, `receive` needs an `open` for that id with the same message digest, and then:

1. Each file must be present, of the recorded size and digest. A folder's manifest must match its digest, and every file the manifest lists must match its line.
2. Everything moves to `~/.a-mail/attachments/<id>/<name>`. Staging and the attachments folder are both under `~/.a-mail/`, so each move is a rename on one filesystem.
3. Each attachment's `path` is rewritten to its new place, and the sender's path is kept as `origin_path`. The message is filed as today, and the staging reservation is released.

| Exit | Meaning | Transport action |
| :--- | :--- | :--- |
| `5` | No `open` for the message, or an attachment is missing or short | **Retry**: `have`, carry what is missing, then deliver again |
| `6` | An attachment fails its digest, a manifest fails, or a name breaks the rules | **Do not retry**: archive `undeliverable` with the reason. `receive` removes the staging itself |

A crash between the moves and the filing leaves `attachments/<id>/` complete and the message unfiled. The transport's retry finds the attachments in place, checks them again and files the message. A delivery of a message already on the bus drops its staging, as today.

Received files keep mode `0600` and never carry an execute bit. Running a received file is always a separate step that the approval gate covers.

## 5. Reading

`check`, `read`, `amail_check` and `amail_read` list a message's attachments with their local path, size, kind and `origin_path`, inside the untrusted-content boundary. A received file is data from another machine. Opening, running or applying it waits for the owner's approval, as acting on a body does.

A `reply` that refers to a received file names its `origin_path`, which is the sender's own path, so nothing travels back.

## 6. Tickets

An endorsement's words describe work the owner approved. Attached files are input the owner never saw, and with a ticket nobody asks the owner before acting. A request that says "run the tests" with an attached patch would run code the owner never read. `edit` from the monitor has the same problem, and edited mail cannot spend a ticket.

So a message with attachments cannot spend a ticket, unless the endorsement accepts them: `amail endorse … --accept-attachments`, set by the owner in the minting session and recorded with the endorsement's words. A spend that carries attachments without it is refused, with a reason that says so, and the message waits for the owner like any other.

Ticket lookups between nodes carry the permission as `accepts_attachments`. It joins the lookup's row fields in `docs/RECEIVE-CONTRACT.md`; a row without it reads as false. A transport that passes lookup rows through an explicit field list, as the SSH reference transport does, adds the name.

## 7. Limits

Each node bounds what it accepts, in `config.json`:

| Setting | Default | Meaning |
| :--- | :--- | :--- |
| `attachments.max_bytes` | 1 GiB | Total size of one message's attachments |
| `attachments.max_files` | 10,000 | Files in one message, counting each manifest line |
| `attachments.staging_max_bytes_per_node` | 4 GiB | Staging reserved for messages from one sending node at once |
| `attachments.staging_max_bytes` | 16 GiB | Staging reserved on this node in all |
| `attachments.staging_hours` | 24 | Staging for a message that never arrived is removed after this long |

`send` checks the sending node's per-message limits. `stage open` checks the receiving node's: a message over a per-message limit is refused with exit `4`, and one that would pass a staging cap waits with exit `7`. The caps count what `open` reserved, not what has arrived, so a peer cannot hold more than its cap by opening many messages. A transport may impose lower limits of its own.

## 8. Keeping

`amail cleanup` (`docs/CLEANUP.md`) gains one category, on by default:

- `attachments/<id>/` whose message is no longer on the bus;
- `state/staging/<node>/<id>/` older than `attachments.staging_hours`, with its reservation;
- `outbox/<node>/<id>.manifest.*.jsonl` whose message has left the outbox.

Each removal is journaled first, as cleanup's other categories are. The journal records each attachment's name, kind, size and digest in the `sent` and `delivered` records, never its content. The journal keeps full message bodies, and copying every carried file into it would grow it without bound.

## 9. The SSH reference transport

The forced command gains four verbs beside `deliver` and `tickets`, each one SSH call mapped to one `amail stage` subcommand with `--via ssh:<peer> --expected-from-node <peer>`:

```text
stage-open <id>        stdin: the message
stage-have <id>
stage-put <id>         stdin: the record stream
stage-drop <id>
```

It validates the id with the same rule as `receive`, and passes everything else to `amail stage`, which checks it. `forward` follows [Carrying](#2-carrying): one `stage-put` per batch, a renewal thread that keeps the lease on its timer, and the progress clock for giving up. Its ticket lookup adds `accepts_attachments` to `LOOKUP_FIELDS`. The `restrict` option and the forced command stay as they are, so a peer's key can do nothing but deliver, stage and look up tickets.

## 10. Relays

A relay's `post` takes `attachments: [{name, path}]` for files a relay fetched, such as a Gmail attachment, each at most 64 KiB. Relay mail is external, so it keeps that cap. It adopts the [name rules](#names) and the [secret names](#secret-names), and the frontmatter gains `bytes` and `sha256`, so relay attachments and node attachments are one field with one set of rules.

A request file can be the relay's input rather than a file to deliver: the Gmail Relay's one attachment is the message body itself. So the message the relay produces says which files it carries. Its `attachments` header names them, as `[{"name": "report.pdf"}]`, and a request file it does not name stays the adapter's input.

For each named file, `post`:

1. refuses a link or junction at its path or at a folder above it, as `send` and `stage` refuse links, a folder above it that cannot be checked, a file with more than one hard link, and anything but a regular file;
2. reads it once, refusing it past 64 KiB (exit `4`), so the checks see exactly the bytes it files: the open waits on no FIFO, and a file other than the one checked is refused. The adapter gets these bytes, not the path;
3. applies the name rules to the header's `name`, and the secret names to that name and to the file's own name, giving the refusals `send` gives (exit `1`). `attachments.allow_names` waives the secret check only for a name it lists. The secret names also hold for a request file the header does not name, before the adapter sees it;
4. checks a `bytes` or `sha256` the relay declared, and this node's `attachments.max_bytes` and `attachments.max_files`, which also bound every file the request names: the count before any file is looked at, the bytes before any is read and again once read;
5. rewrites the header to the fields `receive` writes: `name`, `path` (the copy under `attachments/<id>/`), `kind: file`, `bytes` and `sha256`.

Every refusal comes before the claim and before any write, so a refused post leaves no message and no file. A post that passes writes the files into a fresh folder beside `attachments/<id>/`, renames it into place, and then files the message, as `receive` does. `check`, `read` and the MCP tools list relay attachments from the header with no relay-specific code, and `amail cleanup` removes them with the message. A relay attachment carries no `origin_path`: the carrier's download path names nothing the sender could open.

## Out of scope

**Reuse across messages.** `have` resumes one message's carry. A folder sent in two messages is carried twice in full. Reusing staged or received files by digest across messages would save that, and can be designed once carries of the same folder are common enough to measure.

## First implementation PR

1. Core:
   - `send --attach` and the `amail_send` field, with folder manifests, link refusal, `.git/` skipped, the name rules, the secret names and the sending limits;
   - `amail stage open | have | put | drop`, with reservations, both staging caps, the offset rule, the exit codes, and link refusal on each OS;
   - `receive`'s verification, the move to `attachments/<id>/`, the path rewrite and exit codes `5` and `6`;
   - `list --state outbox --json` rows carrying `attachments`;
   - `check`/`read` and the MCP tools listing attachments;
   - endorsements' `--accept-attachments`, the spend refusal and the `accepts_attachments` lookup field;
   - journal fields, and the cleanup category.
2. The SSH reference transport's four `stage` verbs, batched carry, timer renewal and the progress clock.
3. Docs:
   - `docs/RECEIVE-CONTRACT.md`: carrying, `stage`, exit codes, the lookup field, and calling `stage` from a program on Windows;
   - `docs/ENDORSEMENTS.md`, `docs/CLEANUP.md`, `docs/JOURNAL.md`, `docs/CLI.md`;
   - `docs/POLICY.md`: received files are untrusted data;
   - a `references/` row. `SKILL.md` gains at most one routing line.
4. Tests:
   - a round trip through two throwaway homes: send with a file and a folder, open, put in batches, receive, read;
   - `open` refusing a message for an unregistered recipient or a wrong sender node, before any byte;
   - both staging caps, and `put` past a declared size;
   - resume from `have` after a broken carry; a resent chunk; an offset past the held count (exit `5`);
   - a file changed after `send`, with `drop` leaving nothing staged;
   - `receive` exit `5` and `6`;
   - every name rule, on every OS;
   - link refusal at `send`; at `stage`, a symlink on macOS and Linux and a junction on Windows;
   - binary stdin to `stage` on Windows;
   - the secret names, the `.npmrc` and `.pypirc` content checks, and `allow_names`;
   - a ticket spend with and without `--accept-attachments`, locally and through a lookup;
   - cleanup of each leftover kind.

This adds a CLI verb and a public field, so it is a minor version.
