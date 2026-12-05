# `amail receive`: the gateway contract

What an external transport or gateway forwarder can rely on when delivering a message from another node into a-mail. a-mail runs no transport of its own; any program that carries files between machines and keeps this contract can deliver mail.

## Invocation

```text
amail [--home <dir>] receive --file <path|-> (--via <label> | --local) [--expected-node <node> | --any-node] [--expected-from-node <node>] [--allow-unregistered] [--json]
```

- `--file -` reads the message from stdin (recommended for gateways). Whether `--file -` or a file path is passed, `from` is always validated and the inbox filename is always derived from validated frontmatter (never taken from the caller's path).
- **Default node guard:** `receive` expects `to`'s `@<node>` to match this machine's local node (`$AMAIL_NODE`, then `config.json` `node`, then sanitized hostname). Pass `--expected-node <node>` to require a specific node, or `--any-node` to explicitly bypass the node check.
- **Registered agent guard:** `receive` refuses messages whose destination `<harness>` (the part before any `.<model>`, `/<project>`, or `@<node>`) is not registered in `config.json` (`agents`), exiting `1` without creating `inbox/<harness>/`. Register harnesses with `amail agents add <harness>` (dots are not allowed in registered harness names) or pass `--allow-unregistered` to override.
- **Origin (`--via` or `--local`, one required):** a transport passes `--via <label>` (1–120 printable chars, e.g. `gateway:mac-studio` or `guest:partner`), recorded in `state/origins.json` keyed by `id` before the message is written. `invoke` refuses any message with an origin, so mail from another machine never starts an agent. `--local` delivers with no origin, as local mail that `invoke` may run; it exists for a caller on this machine. The origin is required because a transport that forgot it would otherwise deliver mail `invoke` treats as local. The `.md` message file itself remains untouched byte-for-byte; `list --json`, `read`, `check`, `hook-check`, and MCP tools surface `via` automatically.
- **Sender node guard (`--expected-from-node <node>`):** refuses a message whose `from` does not name `@<node>`. A transport that authenticates its peer passes the peer's node here, so a message cannot claim a sender on another machine.
- `--home` (before the verb) or `$AMAIL_HOME` selects the bus (default `~/.a-mail`).
- `amail post` files relay messages through the same delivery path, with the relay rules in place of the node guard ([RELAYS.md](RELAYS.md)).

## Message format

UTF-8 text: a flat YAML frontmatter block between `---` lines, followed by a Markdown body.

- A leading UTF-8 byte-order mark (`U+FEFF`, commonly written by PowerShell and Windows editors) is stripped before parsing in `receive`, `read`/`list`/`check`, `config.json` loading, and `amail-notify.sh`.
- CRLF is accepted for parsing. The message is stored **byte-for-byte as received**, except that a `spend_code` line is removed (see [Fields](#fields)).
- Frontmatter is flat `key: value` lines (`null`/`~`, `true`/`false`, integers, `"double-quoted"`, `'single-quoted'`, or bare text). Lines without `:` and `#` comments are ignored.
- Header lines end only at `\n` (after CRLF). `receive` refuses frontmatter holding a character that another line splitter treats as a line end (a carriage return not followed by a line feed, vertical tab, form feed, U+001C–U+001E, U+0085, U+2028, U+2029): a transport reading the same text with `str.splitlines()` or similar would otherwise see a header line a-mail does not.
- `id`, `from`, `to`, `reply_to`, `ticket` and `spend_code` each appear at most once and start their line exactly (`from:`, never ` from:` or `from :`). A transport that checks the first copy while a parser keeps the last would let a message claim one sender and be stored as another, so `receive` refuses both forms.

## Fields

| Field | Required by `receive` | Checked | Notes |
| :--- | :--- | :--- | :--- |
| `id` | **Yes** | Non-empty; no `/`, `\` or `..` | Duplicate key (matched against `id` only) |
| `to` | **Yes** | `<agent>[/<project>][@<node>]` against the patterns below | Selects `inbox/<agent>/` |
| `from` | **Yes** | `<agent>[/<project>][@<node>]` against the patterns below | Always validated regardless of `--file` source |
| `subject` | No | No | Used for the sanitized filename slug |
| `created_at` | No | No | Its digits are used for the filename stamp when 14 digits are present |
| `ticket` | No | Refused with `--local` | The endorsement a request spends; the minter's `claim` checks it (`docs/ENDORSEMENTS.md`) |
| `spend_code` | No | At most once | Never filed: the line is removed before the message is written. With a `ticket` and an origin `gateway:<node>`, the code is first bound to that ticket on this bus; a wrong code is dropped, and the request is then held at claim |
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

## Calling `receive` from a program on Windows

`amail` is installed as a `sh` script with an `amail.cmd` shim, and a program cannot start either with an argument list (Node refuses to spawn a `.cmd` without a shell, and a shell would parse the arguments). Start Python with the script instead:

```text
python <path-to-checkout>\bin\amail receive --file - --via gateway:<peer> --json
```

`receive` reads stdin as bytes, so the stored message matches what was sent under any code page. Set `PYTHONUTF8=1` for the child anyway, so its own output and errors are UTF-8.

## Size Limit

Both `amail receive` and `amail send` enforce a strict **64 KiB (`65536` bytes)** UTF-8 ceiling. Oversized messages exit with code **`4`** and write nothing.

## Output and Exit Codes

| Exit | Meaning | Gateway Action | stdout (`--json`) | stderr |
| :--- | :--- | :--- | :--- | :--- |
| `0` | Delivered | Mark sent (`archive --status forwarded`) | `{"id", "duplicate": false, "state": "inbox/<agent>", "agent", "node", "via", "path"}`, plus `spend_code_bound` when the message carried a code | — |
| `0` | Already on bus | Mark sent (idempotent retry) | `{"id", "duplicate": true, "state", "agent", "node", "via", "path"}` | — |
| `1` | Rejected (malformed, bad `id`/`to`/`from`/`--via`, a routing key written twice or padded, a forbidden line-end character, wrong node, wrong sender node, unregistered agent, missing file) | **Do not retry** | nothing | `amail error: <reason>` |
| `2` | Bad CLI arguments (`argparse`), including neither or both of `--via` and `--local` | **Do not retry** | nothing | usage |
| `3` | Temporary I/O / OS failure (read-only inbox, full disk, permissions) | **Retry** | nothing | single-line `amail error: <reason>` (no traceback) |
| `4` | Too large (> 64 KiB) | **Do not retry** | nothing | `amail error: <reason>` |

## Writes

Delivery is atomic: a hidden `.tmp.*` file created with `0600` permissions in the target inbox, `fsync`, then `os.replace`. The inbox filename is always derived from validated frontmatter: `<YYYYMMDD-HHMMSS>_<from>_to_<to>_<slug>.md` (with `/` encoded as `~`). If that name already exists, `_<last part of id>` is appended.

With `--via <label>`, a new delivery writes a sidecar entry under `state/origins.json` (`0600`, atomic write) before the message, without modifying the `.md` file.

`receive` never executes anything from the message, never starts an agent, and takes no shell argument from the message content.

## Outbox Contract (Sender Side)

External gateway forwarders reading outbound mail from `~/.a-mail/outbox/<node>/` can rely on:

1. **Enumerating pending outbox messages:**
   ```text
   amail list --state outbox --json
   ```
   Each JSON row includes `id`, `target_node` (destination `@<node>`), `path` (exact `.md` path), `size` (bytes), `from`, `to`, `subject`, `created_at`, `state`, and `via`.
2. **Marking successful delivery:**
   ```text
   amail move <id> archive --status forwarded
   ```
3. **Marking permanent failure (undeliverable):**
   ```text
   amail move <id> archive --status undeliverable --reason "<clear reason>"
   ```
   - Moves the message to `archive/YYYY-MM/` with `status: undeliverable` and `undeliverable_reason: "<reason>"` in frontmatter.
   - Records an unacknowledged notice in `state/undeliverable.json` so the original sender sees it on their next `amail hook-check <sender>` (non-destructive peek) and `amail check <sender>` / `amail_check` (surfaces once and marks acknowledged).

   A move to the archive removes a `spend_code` line from the sender's copy, whatever its status.
4. **Answering a ticket lookup (optional).** A transport that lets a session ask another node for tickets provides a command and sets it on each node:
   ```text
   amail config set transport.ticket_lookup '["<program>", "<arg>", ...]'
   ```
   a-mail runs it as `<command...> <node> --for <address>` with no shell, waits 8 seconds at most, and reads `{"node", "endorsements", "reason"}` from stdout. On the answering node the transport runs `amail endorse --list --for <address>@<authenticated node> --json` and passes on, for each row with `status: live`, its `id`, `minter`, `words`, `standing`, `tickets_left`, `expires_at` and `requires_spend_code`. `docs/ENDORSEMENTS.md` (Between nodes) has the whole flow.

## Remaining Planned Work

| # | Item | Status |
| :--- | :--- | :--- |
| 8 | Persistent ID index under `state/` so `receive` avoids full-bus scans at high volume | Later |
