# Cleaning Up the Bus

The bus keeps files that running sessions need: mail in its folders, and records under `state/` that tie a message to how it arrived, a subagent run, a ticket or a relay post. None of them expire on their own, so a bus used for months grows without bound. The journal ([JOURNAL.md](JOURNAL.md)) is the permanent record of every message and event. `amail cleanup` removes what the bus does not need, and deletes archived mail only once the journal holds it.

## Preview first

Without `--yes`, cleanup changes nothing. It lists, by category, each file or record it would remove and the reason, and each candidate it keeps and why. Run it again with `--yes` and the same options to make those changes; the output has the same shape, with each item marked done, skipped (it changed since the preview) or failed.

```bash
amail cleanup                                   # preview the default categories
amail cleanup --yes                             # do it
amail cleanup --json                            # the plan as JSON: categories, items, kept, reasons
```

Cleanup deletes files, so it is a command for the bus's owner. It has no MCP tool, and a read-only subagent cannot run it with `--yes` (the preview reads only, so it runs there).

## Categories

| Category | Default | What goes | Flag |
| :--- | :--- | :--- | :--- |
| Orphaned state | on | `state/` records for messages the bus does not hold | `--no-state` skips it |
| Ended endorsements | on | Endorsements revoked, expired or spent more than 30 days ago | `--no-endorsements`; `--endorsement-days N` |
| Logs | on | The start of any log over 1 MB, keeping its last quarter | `--no-logs`; `--log-max-kb N` |
| Leftover attachments | on | Received attachments, staging and outbox manifests that no message needs | `--no-attachments` |
| Stale inbox mail | off | Unread inbox mail older than N days, archived | `--archive-inbox-older-than N` |
| Old archive months | off | `archive/<YYYY-MM>/` folders before a month, deleted | `--prune-archive-before YYYY-MM` |

A message is on the bus when its file is in `inbox/`, `processing/`, `archive/` or `outbox/`. Archived mail stays on the bus until its month is pruned, so most orphaned state appears after a prune, and one run handles both: state for messages in the months it deletes counts as orphaned.

### Orphaned state

| Record | Removed when | Kept when |
| :--- | :--- | :--- |
| `state/origins.json` entry | Its message is gone | It is under an hour old: a delivery writes the origin before the message |
| `state/undeliverable.json` entry | Its message is gone and its sender has seen the notice | The sender has not seen the notice |
| `state/invocations/<id>.json` and `.log` | Its message is gone and the run `succeeded`, `failed` or was `stopped` | The run is `pending` or `running` |
| `state/requests/*.json` (`request_id` markers) | Older than the 7-day `request_id` window, or its message is gone | — |
| `state/posting/<id>` | A relay post left it more than two minutes ago | — |

A run marked `running` whose worker died stays until `amail invocation <id>` settles it. Cleanup never touches `state/transport.json` (the transport lease), `state/mint_pin.json`, `state/install.json`, or `state/notified.txt` (the notifier trims it to its last 2,000 entries).

### Ended endorsements

An endorsement ends when it is revoked, expires, or has no tickets left. It stays in `state/endorsements.json` for 30 days after that (`--endorsement-days`), so `amail claim` can say which endorsement ended. It also stays while a message outside the archive depends on it: a claim in `processing/`, a request the minter released, or a request naming its ticket. Open endorsements are never candidates. Before removing one, cleanup appends an `endorsement_pruned` record with its terms and how it ended; with the journal off, ended endorsements stay.

### Logs

`state/notifier.log`, `state/notifier.err.log` and the worker logs under `state/invocations/` are trimmed in place to their last quarter once they pass the limit, so a process writing to one keeps writing. The log of a running subagent is not trimmed. `state/journal-errors.log` is never trimmed: each line is a gap that `amail journal status` and `verify` report.

### Leftover attachments

Attachments live outside the message files ([RECEIVE-CONTRACT.md](RECEIVE-CONTRACT.md#attachments)), so removing a message leaves its files behind.

| Leftover | Removed when | Kept when |
| :--- | :--- | :--- |
| `attachments/<id>/` | Its message is gone | It is under an hour old: `receive` and a relay's `post` put the files in place before they file the message |
| `state/staging/<node>/<id>/` | It was opened more than `attachments.staging_hours` ago (24 by default); its reservation goes with it | — |
| `outbox/<node>/<id>.manifest.<name>.jsonl` | Its message has left the outbox | It is under an hour old: `send` writes the manifest before the message |

Before removing them, cleanup appends one `attachments_pruned` record per kind, with the count and the message ids.

### Stale inbox mail

`--archive-inbox-older-than N` archives inbox mail whose `created_at` is more than N days old, as `rejected` with the reason `Unread for more than N days; archived by amail cleanup.` A sender waiting on the message learns that nobody will act on it. Mail a subagent run is working on stays.

### Old archive months

`--prune-archive-before YYYY-MM` deletes each `archive/<YYYY-MM>/` folder before that month, when all of these hold:

- The journal is on, and `amail journal verify` does not find the chain broken (exit 1 keeps every month).
- The journal has a record of every message in the folder. A message without one is named, and its month stays; `amail journal import` records it.
- No logged journal gap names a message in the folder. A gap that names no message, on an event that concerns one, keeps every month, because it could be any of them.
- Every file in the folder reads as a message.

A gap logged for an endorsement event cannot hide a message, so exit 2 from `verify` keeps only the months its gaps could cover. For each message, cleanup appends a `pruned` record carrying the file's final text, then deletes the file; the folder goes once it is empty. A file the run did not plan for, such as mail archived into that month during the run, keeps the folder.

## Safety

- The plan is made once, before any change, so `--yes` never does more than the preview it prints. Each change checks its item again first and skips one that changed since the plan.
- Every change is journaled before it is made, and a change whose record cannot be written is not made.
- Cleanup takes the same lock as every other writer of `origins.json`, `undeliverable.json` and `endorsements.json`, so it is safe while sessions run.
- It never changes a path outside the bus home, inside the journal directory, or through a symbolic link.
