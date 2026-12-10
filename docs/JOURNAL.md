# The Journal

A message file on the bus holds only its latest state. Archiving rewrites it with a status, a pick-up stamps it, a retraction replaces it, and cleaning up the archive deletes it. When you need to answer what an agent was asked, who picked it up, and what it sent back — for forensics after something went wrong, or for a compliance review — the bus alone cannot say. The journal is the record that can: every message event, appended to a hash-chained log that the bus's own operations never rewrite, with every version of every message's text kept.

The journal is on by default and keeps full message bodies. It lives on this machine with the bus and holds what the bus holds, so it is private to the same user (directories `0700`, files `0600`).

## What it records

A bus operation appends one record per event it causes: a claim appends `picked_up` and `claimed`, a reply appends `sent` and `archived`. An operation that changes nothing (a duplicate delivery, a refused move) appends none.

| Event | Written by | State | Extra fields |
| :--- | :--- | :--- | :--- |
| `sent` | `send`, `reply`, a subagent's reply | `→ inbox` for a local recipient, `→ outbox` for another node | `delivery`, `target_node`, `in_reply_to`, `reply_to`, `rsvp`, `priority`, `ticket`, `requested_model`, `attachments` |
| `delivered` | `receive`, `post` (a transport or relay) | `→ inbox` | `ticket`, `spend_code_bound`, `in_reply_to`, `rsvp`, `attachments` |
| `picked_up` | `move … processing`, `claim`, `invoke` | `inbox → processing` | `picked_up_by` (`move`, `claim`, `invoke`), `folder`, `endorsement` or `invocation` |
| `claimed` | `claim` | `inbox → processing` | `endorsement`, `ticket`, `untagged`, `admission_id` (a hosted session's admission, [ENDORSEMENTS.md](ENDORSEMENTS.md#hosted-sessions)), `tickets_left`, `standing`, `recovered` |
| `released` | `claim --release` | `processing → inbox` | `endorsement`, `reason`, `tickets_left` |
| `archived` | `reply`, `close`, `reject`, `move … archive`, a transport's forward, a reply wait | `→ archive` | `folder`, `note`, `reason`, `reply_id`, `invocation` |
| `retracted` | `retract` | `inbox → archive` or `outbox → archive` | `folder`, `reason`, `forced` |
| `endorsement_minted` | `expect` / `endorse` | — | `endorsement`, `minter`, `spender`, `words`, `standing`, `tickets`, `max_requests`, `expires_at`, `requires_spend_code`, `accepts_attachments`, `stale_after_seconds`, `warn_before_seconds` |
| `endorsement_extended` | `expect --extend` | — | the endorsement's terms with its new `expires_at` |
| `endorsement_revoked` | `expect --revoke`, `--revoke-all`, and a successor session revoking what an ended one left behind | — | the endorsement's terms and `reason` |
| `invoke_started` | `invoke`, `send --invoke` | — | `invocation`, `harness`, `runner`, `mode`, `model`, `read_only`, `no_reply` |
| `invoke_finished` | the end of a subagent run | `processing → inbox` when the message went back | `result` (`succeeded`, `failed`, `stopped`), `error`, `reply_id`, `post_error`, `returned_to_inbox` |
| `imported` | `journal import` | `→` the folder the message was found in | `folder`, `created_at`, `archived_at` |
| `pruned` | `cleanup --prune-archive-before` | `archive →` | `month` |
| `state_pruned` | `cleanup` | — | `table` (`origins.json`, `undeliverable.json`, `invocations`, `requests`, `posting`), `count`, `ids` |
| `endorsement_pruned` | `cleanup` | — | the endorsement's terms, `ended` (`revoked`, `expired`, `spent`), `ended_at` |
| `log_trimmed` | `cleanup` | — | `file`, `bytes_before`, `bytes_after` |
| `attachments_pruned` | `cleanup` | — | `kind` (`attachments`, `staging`, `outbox_manifest`), `count`, `ids` |
| `edited` | `monitor edit` | `inbox → inbox` | `fields` (`subject`, `body`), `folder`, `before_object` |
| `deleted` | `monitor delete` | `inbox →`, `outbox →` or `archive →` | `folder`, `file`, `unreadable` |
| `poked` | `monitor poke` | — | `poke`, `note` |
| `poke_delivered` | the wait that takes a poke | — | `poke` |

`attachments` lists each attached file or folder's `name`, `kind`, `bytes` and `sha256`, and a folder's `files`. The journal never holds an attachment's content: it keeps full message bodies, and copying every carried file into it would grow it without bound.

`archived` carries the archive `status` as the bus writes it: `completed` (a reply or a close), `rejected`, `forwarded`, `undeliverable`. A reply's archive is `completed` with the reply's id in `reply_id`. A plain `move … archive` has no status. A retraction is recorded once, as `retracted` with status `retracted`. Unread mail that `cleanup --archive-inbox-older-than` archives is `rejected`, with `cleanup: true` in `extra`.

Cleanup ([CLEANUP.md](CLEANUP.md)) writes each record before the change it describes and makes no change whose record fails. A `pruned` record carries the deleted file's final text as its `object` and its archive status.

The monitor ([MONITOR.md](MONITOR.md)) does the same for every action it takes: `sent`, `edited`, `deleted`, `archived`, `poked`, `endorsement_extended` and `endorsement_revoked`, each with actor `admin`. An `edited` record's `object` is the text after the edit and its `before_object` the text before; a `deleted` record's `object` is the removed file's text.

## Record format

Each month has one file, `YYYY-MM.jsonl`, with one record per line. Every record has every field, `null` where the event has no value:

| Field | Meaning |
| :--- | :--- |
| `seq` | Position in the chain, from 1, across all month files |
| `ts`, `ts_ms` | When the record was written: local ISO-8601 with milliseconds, and epoch milliseconds |
| `event` | One of the events above |
| `message_id`, `thread_id`, `from`, `to`, `subject` | The message's headers, when the event concerns a message |
| `via` | Where the message came from, for mail a transport or relay delivered (`ssh:laptop`, a relay's label) |
| `state_from`, `state_to` | `inbox`, `processing`, `archive` or `outbox` |
| `status` | The archive status, when there is one |
| `object` | SHA-256 of the message file's text at this event, when the event carries one (`sent`, `delivered`, `archived`, `retracted`, `imported`, `pruned`, `edited`, `deleted`) |
| `actor` | The address that acted, when a-mail knows it: the sender, the minter, the replying session, `transport:<name>` for a lease-holding transport, `admin` for the monitor |
| `node` | This machine's node name |
| `witnessed` | `true` for a live event, `false` for an `imported` one |
| `extra` | Event-specific fields (table above), without null values |
| `prev` | The previous record's `hash` (`""` for seq 1) |
| `hash` | SHA-256 of the record's canonical JSON without `hash` |

Canonical JSON is `json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)` encoded as UTF-8. The line in the file is the canonical JSON of the whole record, `hash` included, so a reader can recompute every hash from the file alone.

### The hash chain

Each record's `hash` covers its `prev`, and `prev` is the hash of the record before it. Changing one byte of a record changes its hash, so the stored `hash` fails to match; deleting or reordering a record breaks the `seq` count and the next record's `prev`. The chain runs through the month files in name order: a new month's first record names the last hash of the month before. A clock set back never writes into an earlier month's file, so name order stays chain order.

### Message objects

`objects/<first two hex digits>/<sha256>` holds a message file's full text, UTF-8, named by its SHA-256. Each distinct text is stored once and never rewritten: the `sent` record and a plain move to the archive share an object, while an archive that adds a status or a reply's stamp stores the new text. A `spend_code` header (present in a ticketed request spooled for another node) is removed before the text is stored.

### HEAD

`HEAD` holds the last record's `seq`, `hash` and month file, so `status` can answer without reading the chain. Appends take a lock beside it (`HEAD.lock`), so two processes never write the same `seq`. Each record is written in one `write`, flushed and `fsync`ed; a write that fails part way is cut back off.

## Where it lives

The journal is `<a-mail home>/journal/` (`~/.a-mail/journal/`). To keep it on another disk:

```bash
amail config set journal.path /Volumes/Records/a-mail-journal   # an absolute path
amail config reset journal.path                                  # back to <a-mail home>/journal
```

Moving the setting does not move existing records: copy the directory to the new path first, then set it, and `amail journal verify` there. To turn the journal off, `amail config set journal.enabled false`; nothing is written while it is off, and `amail journal status` says so.

## The journal never blocks the bus

A send, receive or move succeeds whether or not its journal record does. When an append fails (a full disk, a journal directory that is not writable, `journal.path` pointing at a file), a-mail writes a line to `state/journal-errors.log` — timestamp, event, message id and error — prints one warning, and carries on. Each such line is a **gap**: an event that happened and is missing from the chain. `amail journal status` reports the number of gaps. `amail journal verify` lists them and exits 2: the chain itself is intact, because a gap is a record that was never written, not one that was altered, but the journal is incomplete.

Cleanup and the monitor's actions are the two exceptions: they remove or rewrite what the bus holds, so when their record fails they make no change at all.

## Commands

| Command | What it does |
| :--- | :--- |
| `amail journal status [--json]` | On or off, path, record count, head seq and hash, size on disk, and logged gaps |
| `amail journal verify [--anchor HASH ...] [--json]` | Recomputes every record's hash and the `prev` chain across month files, checks every object exists and hashes to its name, and checks `HEAD`. Each `--anchor` must be the `hash` of some record in the chain; verify reports its seq and `ts` |
| `amail journal verify --archive FILE.zip [--anchor HASH ...] [--json]` | The same checks on an export, offline |
| `amail journal list [--message ID] [--thread ID] [--since ISO] [--until ISO] [--event KIND] [--limit N] [--json]` | Records, oldest first; `--limit` keeps the most recent N |
| `amail journal export --out FILE.zip [--since ISO] [--until ISO] [--json]` | A zip of every month file holding records in the range (whole files, so each stays checkable), the objects they name, and `manifest.json` |
| `amail journal import [--json]` | Backfills from the inbox, processing, archive and outbox folders, oldest first |

### Verify exit codes

| Exit | Meaning |
| :--- | :--- |
| 0 | The chain is intact, every anchor was found, and no gaps are logged |
| 1 | The chain is broken (verify names the first bad seq, file and line), or an anchor is not in the chain (verify names it) |
| 2 | The chain is intact and every anchor was found, but gaps are logged; verify lists them |

An export has no gap log, so `verify --archive` exits 0 or 1. `--json` carries the same verdict in `exit_code`, and MCP `amail_journal` returns it with `operation: verify` (anchors in `anchors`).

### Anchors

`amail journal status` prints the head as one line, `head: <seq> <hash>`, meant to be copied somewhere this machine cannot write: a note on another device, a ticket, a message to a colleague. Later, `amail journal verify --anchor <hash>` checks that the chain holds that record. Anchors taken at different times can be given together (`--anchor` repeats).

MCP clients have the read-only `amail_journal` tool with `operation` = `status`, `verify` or `list` (the same filters, `limit` defaulting to 100). Export and import write files, so they are CLI only.

### Export

`manifest.json` records the range, the files with their SHA-256 and record counts, `record_count`, `first_seq`, `first_prev`, `last_seq`, `last_hash`, the journal's `head_seq` and `head_hash` at export time, the a-mail version, the node and the export time. `verify --archive` checks the files against the manifest, recomputes every hash, follows the chain from `first_prev`, and checks every object. `bin/amail_journal.py` runs on its own, so a machine without a-mail can check an export:

```bash
python3 amail_journal.py verify-archive journal-2026-12.zip --anchor <hash>
```

### Import

A bus that held mail before the journal began has no record of that mail. `amail journal import` appends one `imported` record per message file it finds, oldest first by `created_at`, with `witnessed: false`, `state_to` set to the folder it was found in, the archive status if any, and the file's text as its object. Messages whose id the journal already holds are skipped, so running it again adds nothing.

## What the journal does not prove

- **Imported records are reconstructions.** An `imported` record says a file with that text was in that folder when the import ran; it says nothing about when or how it got there, and its `ts` is the time of the import.
- **The chain detects edits, not a rewrite.** Anyone who can write the journal directory can recompute every hash and write a new, internally consistent chain; verify then passes. Truncating the last records and editing `HEAD` to match passes too. What detects a full rewrite is an anchor kept off the machine: a head hash from `amail journal status`, written down where this machine cannot change it. `amail journal verify --anchor <hash>` exits 1 unless the chain holds that record, so a rewritten chain fails, and so does one truncated below the anchor's seq. An export kept on another disk or machine serves the same purpose, and `verify --archive … --anchor` checks it against an anchor too.
- **Gaps are events that went unrecorded.** `state/journal-errors.log` names them, and anyone who can write it can edit it.
- **Time is this machine's clock.** `ts` comes from the local clock when the record is written; it orders events on this machine, not across machines.
- **Edits made outside a-mail are invisible.** A message file changed by hand, without an a-mail command, appends no record; the next a-mail event on it stores the changed text as a new object.

## Privacy

The journal holds full message bodies, by design: a record without the text cannot answer what an agent was asked. It never holds a spend code, a mint PIN, a transport lease token, or a spend-code salt: endorsement records carry only the terms (`requires_spend_code` says whether codes exist), and a `spend_code` header is removed from a message's text before it is stored. Keep exports as private as the bus itself.
