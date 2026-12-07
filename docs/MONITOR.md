# The Monitor

The bus runs without anyone watching it: requests wait in inboxes, subagents run, and sessions block in `amail wait` until an answer comes. When something sticks (a request nobody will pick up, a wait on an answer that will never come, an endorsement about to lapse), the owner needs to see it as it happens and fix it. `amail monitor` shows the bus live and acts on it as the bus administrator, `admin`. It reads what the journal ([JOURNAL.md](JOURNAL.md)) and the report ([REPORT.md](REPORT.md)) read, and it journals every change before making it.

## Two front ends

The terminal frame runs anywhere a-mail runs; the web page carries the same data with buttons and dialogs for the actions.

| Command | What it does |
| :--- | :--- |
| `amail monitor` | Redraws a plain-text frame every 2 seconds until Ctrl-C. It needs no curses, so it runs in any terminal, Windows cmd and PowerShell included |
| `amail monitor --once` | Prints one frame and exits |
| `amail monitor --json [--once]` | The frame as JSON; without `--once`, one line per frame |
| `amail monitor --web` | Serves the view on `127.0.0.1` (see [The web page](#the-web-page)) |

`--interval SECONDS` sets the redraw interval (at least 0.5) and `--events N` the number of recent journal events in a frame (default 15).

## What a frame shows

| Section | Contents |
| :--- | :--- |
| Header | Version, node, time and home; whether the journal is on, its head and its gaps; the transport holder; `acting as admin`, or `read-only` in a read-only subagent |
| Inbox | Mail waiting to be picked up, oldest first: age, ID, sender, recipient, subject, and tags for `rsvp`, priority, `edited` and `unreadable` |
| Admin inbox | Mail to `admin`, which is where answers to the monitor's own mail land |
| Processing | Mail a session has picked up, with the status of the subagent run that holds it |
| Outbox | Mail for another node, waiting for a transport |
| Subagent runs | Runs pending or running |
| Waits | Every `amail wait` and `amail_wait` in progress: target (`from <address>` for a wait on the next mail from a session, which a poke cannot reach), waiting address, `cli` or `mcp`, how long it has waited, and until when |
| Pokes | Pokes no wait has taken yet |
| Tickets | Open endorsements: minter, spender, tickets left and expiry |
| Recent events | The journal's last records |

A message file that does not parse appears by its file name, tagged `unreadable`. The text frame replaces control characters with `?`, so a subject cannot move the cursor or clear the terminal.

## Acting as admin

The owner acts on the bus under an address no session can use. That way the journal and the mail itself show which changes came from the owner, and no agent can pass itself off as the owner.

- **Only the monitor writes as `admin`.** Every other way in refuses an address whose harness is `admin` (`admin`, `cli.admin`, `admin/my-repo`, `admin@node`): `--from`, `--agent` and `--minter` on every other command; `AMAIL_AGENT`; mail arriving through `receive` or `post`; and the MCP tools' `from`, `agent` and `minter` arguments. An MCP server whose own session address is `admin` does not start.
- **The monitor writes only as `admin`.** It sends no mail as any other address.
- **Mail from `admin` passes the same approval gate** as any other request. It never spends a ticket: `claim` and `send --ticket` treat it as a plain request that waits for the owner. A message the monitor edited never spends a ticket either.
- **Mail from `admin` stays on this node.** A recipient on another node is refused.

## Actions

Each action names a message by ID, file name or thread name, as `amail read` does. Every action takes `--json`.

| Command | What it changes | Journal record |
| :--- | :--- | :--- |
| `amail monitor send --to ADDR --subject S (--body T \| --body-file F) [--rsvp yes\|no] [--priority P] [--thread-name N] [--in-reply-to ID]` | New mail from `admin` to a session on this node, with no Coda. Answers land in `inbox/admin/` | `sent`, actor `admin` |
| `amail monitor edit ID [--subject S] [--body T \| --body-file F]` | A message waiting in an inbox. Its header gains `edited_at` and `edited_by: admin` | `edited`: `object` is the text after, `extra.before_object` the text before, `extra.fields` what changed |
| `amail monitor delete ID [--yes]` | Removes a message from an inbox, an outbox or the archive. Without `--yes`, it shows what would go and changes nothing | `deleted`: `object` is the removed text, with `extra.folder` and `extra.file` |
| `amail monitor archive ID [--status rejected\|completed] [--reason R]` | Archives mail waiting in an inbox or outbox (default `rejected`) with `closed_by: admin`. A sender waiting on it wakes with the status and the reason | `archived`, actor `admin` |
| `amail monitor poke TARGET (--note N \| --note-file F)` | Wakes the waits on a message with a note (see [Poke](#poke)). No mail is written | `poked`, then `poke_delivered` when a wait takes it |
| `amail monitor tickets [--all]` | Nothing. Lists open endorsements, or every one with `--all` | — |
| `amail monitor extend ID --expires 2h\|ISO [--mint-pin PIN]` | Moves an open endorsement's expiry later, at most 7 days from now. When the owner has set a mint PIN, the PIN is required | `endorsement_extended`, actor `admin` |
| `amail monitor revoke ID [--reason R]` | Ends an open endorsement; its unclaimed tickets stop at once | `endorsement_revoked`, actor `admin` |

The monitor never mints an endorsement. An endorsement is the working session's own statement that it is ready for a request, so only that session can make one: to issue a ticket, ask the agent that will do the work, in its own app ([ENDORSEMENTS.md](ENDORSEMENTS.md)).

### Changes are journaled first and never race a pick-up

- **Journal first.** Each action writes its record before it makes the change. When the journal is on and the record cannot be written, the action makes no change and says so, as cleanup does. With the journal off, actions go unrecorded.
- **Held while changing.** A session picks mail up by renaming it into `processing/`. Edit, delete and archive first rename the file to a hidden name in its own folder (`.amail-monitor-hold.*`), which no listing and no pick-up sees. Whichever rename comes first wins: either the session finds nothing to pick up, or the action finds nothing to hold and refuses. When an action fails, the file goes back to its name. A hold left behind by a crash is restored by the next action, 60 seconds after it was taken.
- **Mail in `processing/` is not touched.** A session is working on it; edit, delete and archive refuse it.
- **Atomic writes.** Every file is written in full to a temporary name, flushed to disk and renamed into place.
- **Windows.** A file another process has open cannot be renamed; the action retries for about a second, then refuses and changes nothing.

## Poke

A session blocked in `amail wait` waits for a reply, a close or its timeout. When the answer will not come (the other session has gone, or the owner has decided), the owner needs to tell the waiting session without putting mail in its inbox for it to triage.

`amail monitor poke TARGET --note N` matches TARGET against the waits in progress (message ID, `thread_id` or `thread_name`), and otherwise resolves it as `wait` does. It journals `poked` and writes `state/pokes/<message-id>.json` holding the note. A wait on that message takes the file on its next poll (it renames the file away, so one wait takes each poke once), journals `poke_delivered`, and returns:

```json
{"event": "poked", "target_id": "amail_...", "thread_id": "thr_...", "thread_name": "review-this",
 "note": "The reviewer is offline; go ahead without it.", "poked_at": "2026-12-06T10:15:02.114-08:00",
 "poked_by": "admin", "poke": "pok_6d81ee6b"}
```

MCP `amail_wait` returns the same object. When no wait is running, the next wait on that message takes the poke. A wait that cannot write the bus (a read-only subagent, a sandbox) wakes on a poke written after it started and leaves the file in place. A message that has already been answered or closed returns that event first.

Any process that can write `state/` can write a poke file, so the note is untrusted data, like a message body: the waiting agent shows it to the owner and does not take instructions from it.

### `amail wait` exit codes

| Code | Event |
| :--- | :--- |
| `0` | `replied` or `closed` |
| `5` | `timeout` |
| `6` | `retracted` |
| `7` | `invocation_failed`: a subagent run on the message failed or was stopped |
| `8` | `poked`: the bus administrator woke the wait with a note |

## The web page

The page shows mail bodies and can act as `admin`, so it answers only the person who started it, and only on this machine.

- **Loopback only.** The server binds `127.0.0.1` on a random port and prints `http://127.0.0.1:PORT/?t=TOKEN`. Ctrl-C stops it, and the token ends with it.
- **A token on every request.** The token is 32 random bytes, compared in constant time; a request without it, with a wrong one, or with a `Host` other than `127.0.0.1:PORT` gets `403`. Actions are `POST /act`: form-encoded, at most 256 KiB, the token in the body, and an `Origin`, when sent, equal to the server's own.
- **A strict Content-Security-Policy.** `default-src 'none'`; the one inline script and the one inline style allowed by SHA-256 hash; `connect-src 'self'`; `img-src 'none'`; `form-action 'none'`; `base-uri 'none'`; `frame-ancestors 'none'`. The responses also carry `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` and `X-Frame-Options: DENY`.
- **Every bus string escaped.** The server HTML-escapes every subject, address, note and ID it renders; the script sets message bodies as text. The page loads nothing from anywhere else.
- **No request log.** The server prints nothing per request, so the token does not end up in a terminal's scrollback.

| Route | Returns |
| :--- | :--- |
| `GET /` | The page |
| `GET /frame.json` | The frame, as `amail monitor --json --once` prints it |
| `GET /sections.json` | Each section's HTML, which the page swaps in when it changes |
| `GET /message.json?id=ID` | One message's headers and body |
| `POST /act` | One action, with the same fields as the CLI; answers `{"ok": true, "result": ...}` or `{"ok": false, "error": ...}` |

The token sits in the URL, so anyone who can read the browser's history or the terminal while the server runs can use it.

## Read-only sessions

A read-only subagent (`AMAIL_READ_ONLY`) sees the frame and can serve the page. Every action refuses, except `delete` without `--yes`, which only previews; the page shows no action buttons.
