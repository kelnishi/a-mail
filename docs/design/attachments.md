# Design note: attachments between nodes

**Status:** proposal for review. Nothing here is built. It answers issue #67 and the review on it.

On one machine a message names a file by its path, and the reader opens it. Addressed to another node, the same path names nothing there, so an agent that hands work across machines has to move the files some other way and then say where they went. A transport already carries the message. It can carry the files the message names, if a-mail says which files those are, checks them on arrival, and puts them where the reader will look.

## Recommendation

Attachments are recorded at `send`, carried by the transport before the message, written on the receiving node by a-mail itself through a new `amail stage` command, and checked by `receive` before the message is filed. A message never arrives ahead of its files.

| Piece | Shape |
| :--- | :--- |
| `send --attach <path>` | Records each file or folder in the frontmatter with its size and SHA-256. A folder gets a manifest, a file beside the spooled message |
| `amail stage` | The receiving node's one way in for attachment bytes. A transport pipes each file to it in chunks; a-mail writes them under `state/staging/` |
| `receive` | Verifies everything staged for the message against the frontmatter, moves it to `attachments/<message id>/`, rewrites each path, then files the message. A failure files nothing |
| `amail cleanup` | Removes attachments of messages that have left the bus, and stale staging |

The main change from #67 is the staging direction. In #67 the transport fills a folder of its own and `receive` reads it. Here a-mail writes every staged byte itself. A folder the transport fills can hold links, `..` paths and names Windows refuses, so `receive` would have to defend against everything a peer can put in a directory. With `amail stage`, a-mail creates each file, so none of that can exist. Streaming over stdin also fits a transport whose remote end is restricted to a fixed set of commands, such as the SSH reference transport's forced command, which cannot safely allow rsync or scp.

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
```

- **Folders.** `send` walks the folder without following links, skips `.git/` and records a manifest: one JSON line per file, `{"path": "<relative, / separated>", "bytes": n, "sha256": "…"}`, sorted by path. The manifest is written as `outbox/<node>/<id>.manifest.<name>.jsonl`. Its digest in the frontmatter binds it, so a changed manifest fails verification instead of redefining the folder.
- **Links.** A link given to `--attach` and a link inside a folder are both refused. Following them would send whatever they point at, which the sender may never have looked at.
- **The message limit** stays 64 KiB and covers the frontmatter only. Attachment size is bounded separately (see [Limits](#6-limits)).
- **Local delivery** moves nothing. The recipient reads the sender's path, as today. The frontmatter also carries sizes and digests, so a reader can tell whether a file changed after it was sent.

### Names

An attachment's `name`, and every path in a manifest, must be portable to every node the user runs:

- one or more segments of letters, digits, `.`, `_`, `-` and space, joined by `/`, with no empty segment, no `.` or `..` segment, and no leading `/`;
- no segment ending in a dot or a space, and none that is a Windows device name (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`, with or without an extension);
- no two entries that differ only in case;
- at most 200 characters in all, so `~/.a-mail/attachments/<id>/<name>` stays inside Windows' 260-character path limit for an ordinary home folder.

`send` refuses a name that fails, naming the file, and `stage` and `receive` apply the same rules again, since a peer need not run a-mail's own `send`.

### Secret names

`send` has no secret check for bodies: the skill tells agents to keep secrets out of mail. A file is different because an agent attaching a folder may never read each file in it. So `send` refuses an attachment, or a folder containing a file, whose name matches a short list:

| Refused | Examples |
| :--- | :--- |
| Environment files | `.env`, `.env.*` (except `.env.example`, `.env.sample`) |
| Private keys and certificates | `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa`, `id_ed25519`, `id_ecdsa`, `id_dsa` (their `.pub` files pass) |
| Credential files | `.netrc`, `.npmrc`, `.pypirc`, `credentials`, `credentials.json`, `.git-credentials` |

The refusal names the file, so the agent can leave it out or rename it. The owner can allow a name with `attachments.allow_names` in `config.json`. A read-only subagent cannot add one, since `amail config set` is refused there. This is a name check, not a content scan. It catches the common mistake, and the docs say no more than that.

## 2. Carrying

A transport carries a message's attachments before it delivers the message.

1. `amail list --state outbox --lease <token> --json` gives each row an `attachments` array: the frontmatter fields plus `manifest_path` for a folder.
2. For each file (each manifest line, for a folder), the transport reads the sender's file and streams it to the receiving node's `amail stage`. It computes SHA-256 as it reads. A file whose size or digest no longer matches the frontmatter means the sender changed or deleted it after `send`; the transport archives the message as `undeliverable` with a reason naming the file, and sends nothing more.
3. It sends the folder's manifest the same way, as `stage --manifest`.
4. Then it delivers the message with `receive`, as today.

**Chunks and resume.** `stage` takes a byte range (`--offset`), and answers `--have` with how many bytes of a file it already holds. A transport sends what is missing in chunks (8 MiB in the reference transport). Between chunks it renews the transport lease, which defaults to a 90 s TTL, so a long carry keeps the lease. If the transport loses the lease anyway, the next holder asks `--have` and carries on from there; fencing keeps the archive step correct, as it does for messages.

### `amail stage`

```text
amail stage --id <message id> --name <name> [--path <relative>] [--offset N] [--have] [--manifest] --via <label> --expected-from-node <node>
```

- Writes stdin into `state/staging/<from node>/<message id>/`, creating every directory and file itself with mode `0600`. A file is opened with `O_NOFOLLOW`. Nothing in the staging folder is ever a link, because only `stage` writes there.
- Applies the [name rules](#names) and the [limits](#6-limits) on every call, and refuses a write past either.
- `--offset` must equal the bytes already staged for that file. Anything else is refused, so a confused retry cannot leave a hole.
- Is idempotent per byte range: resending a chunk already held changes nothing.
- Takes the same `--via` and `--expected-from-node` as `receive`, so a transport can stage only for messages from the peer it authenticated.

## 3. Receiving

`receive` gains no flag. When a message's frontmatter has `attachments`, `receive` looks in `state/staging/<from node>/<id>/`:

1. Each file must be present, of the recorded size and digest; a folder's manifest must match its digest, and every file the manifest lists must match its line. Extra staged files are ignored and removed.
2. Everything moves to `~/.a-mail/attachments/<id>/<name>`. Staging and the attachments folder are on the same filesystem (both under `~/.a-mail/`), so each move is a rename.
3. Each attachment's `path` is rewritten to its new place, and the sender's path is kept as `origin_path`. The message is filed as today.

| Exit | Meaning | Transport action |
| :--- | :--- | :--- |
| `5` | An attachment is missing or short in staging | **Retry**: carry what `stage --have` says is missing, then deliver again |
| `6` | An attachment fails its digest, a manifest fails, or a name breaks the rules | **Do not retry**: archive `undeliverable` with the reason |

A crash between the moves and the filing leaves `attachments/<id>/` complete and the message unfiled. The transport's retry finds the attachments already in place, checks them again and files the message. A delivery of a message already on the bus drops its staging, as today.

Received files keep mode `0600` and never carry an execute bit. Running a received file is always a separate step that the approval gate covers.

## 4. Reading

`check`, `read`, `amail_check` and `amail_read` list a message's attachments with their local path, size, kind and `origin_path`, inside the untrusted-content boundary. A received file is data from another machine; opening, running or applying it waits for the owner's approval, as acting on a body does.

A `reply` that refers to a received file names its `origin_path`, which is the sender's own path, so nothing travels back.

## 5. Tickets

An endorsement's words describe work the owner approved. Attached files are input the owner never saw, and with a ticket nobody asks the owner before acting. A request that says "run the tests" with an attached patch would run code the owner never read. `edit` from the monitor has the same problem, and edited mail cannot spend a ticket.

So a message with attachments cannot spend a ticket, unless the endorsement allows them: `amail endorse … --allow-attachments`, set by the owner in the minting session, recorded with the endorsement's words and shown in ticket lookups. A spend that carries attachments without that permission is refused, with a reason that says so, and the message waits for the owner like any other.

## 6. Limits

Each node bounds what it accepts, in `config.json`:

| Setting | Default | Meaning |
| :--- | :--- | :--- |
| `attachments.max_bytes` | 1 GiB | Total size of one message's attachments |
| `attachments.max_files` | 10,000 | Files in one message, counting each manifest line |
| `attachments.staging_hours` | 24 | Staging for a message that never arrived is removed after this long |

`send` checks the sending node's limits; `stage` checks the receiving node's, and refuses with the limit in the reason. The transport archives the message as `undeliverable` with that reason. A transport may impose a lower limit of its own.

## 7. Keeping

`amail cleanup` (`docs/CLEANUP.md`) gains one category, on by default:

- `attachments/<id>/` whose message is no longer on the bus;
- `state/staging/<node>/<id>/` older than `attachments.staging_hours`;
- `outbox/<node>/<id>.manifest.*.jsonl` whose message has left the outbox.

Each removal is journaled first, as cleanup's other categories are. The journal records each attachment's name, kind, size and digest in the `sent` and `delivered` records, never its content. The journal keeps full message bodies, and copying every carried file into it would grow it without bound.

## 8. The SSH reference transport

The forced command gains one verb, `stage`, beside `deliver` and `tickets`:

```text
stage <id> <name> <offset> [<relative path>]       stdin: the chunk
stage-have <id> <name> [<relative path>]           prints the bytes held
```

It validates every argument with the same rules as `amail stage`, and calls `amail stage --via ssh:<peer> --expected-from-node <peer>`. `forward` carries each attachment in 8 MiB chunks over the pinned key, renews the lease between chunks, then delivers. The `restrict` option and the forced command stay as they are, so a peer's key can do nothing but deliver, stage and look up tickets.

## 9. Relays

A relay's `post` takes `attachments: [{name, path}]` for files a relay fetched, such as a Gmail attachment, each at most 64 KiB. Relay mail is external, so it keeps that cap. It adopts the [name rules](#names) and the [secret names](#secret-names), and the frontmatter gains `bytes` and `sha256`, so relay attachments and node attachments are one field with one set of rules.

## First implementation PR

1. Core:
   - `send --attach` and the `amail_send` field, with folder manifests, link refusal, the name rules, the secret names and the sending limits;
   - `amail stage`, with `--offset`, `--have` and `--manifest`;
   - `receive`'s verification, the move to `attachments/<id>/`, the path rewrite and exit codes `5` and `6`;
   - `list --state outbox --json` rows carrying `attachments`;
   - `check`/`read` and the MCP tools listing attachments;
   - endorsements' `--allow-attachments` and the spend refusal;
   - journal fields, and the cleanup category.
2. The SSH reference transport's `stage` verbs and chunked carry.
3. Docs: `docs/RECEIVE-CONTRACT.md` (carrying, `stage`, exit codes `5` and `6`), `docs/ENDORSEMENTS.md`, `docs/CLEANUP.md`, `docs/JOURNAL.md`, `docs/CLI.md`, `docs/POLICY.md` (received files are untrusted data), and a `references/` row. `SKILL.md` gains at most one routing line.
4. Tests:
   - a round trip through two throwaway homes: send with a file and a folder, carry with `stage`, receive, read;
   - resume from `--have` after a broken carry;
   - a file changed after `send`, a short stage (exit `5`), a bad digest (exit `6`);
   - every name rule, on every OS;
   - link refusal at `send`, and `O_NOFOLLOW` at `stage`;
   - the secret names and `allow_names`;
   - the limits on both sides;
   - a ticket spend with and without `--allow-attachments`;
   - cleanup of each leftover kind.

This adds a CLI verb and a public field, so it is a minor version.

## Open questions for review

1. **The default limit.** 1 GiB per message suits build outputs and fixtures. A user who mostly carries logs may want it lower by default.
2. **Skipping `.git/`.** It is skipped silently in an attached folder. The alternative is refusing the folder until the agent excludes it, which is louder but makes the agent decide.
3. **`--allow-attachments` as a separate permission**, or attachments always refused on a spend. The permission is useful for "run the benchmark on this build" and costs one more term in an endorsement.
