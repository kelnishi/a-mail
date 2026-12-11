# Changelog

All notable changes to **a-mail** are documented in this file.

## [0.19.1] - 2026-12-10

### Added

- **`amail sessions [--since <days>] [--json]` lists the session addresses a bus has seen**, most recent first, and MCP `amail_sessions` returns the same list (read-only, `since` in days). `amail agents` lists harness inboxes (`claude`, `codex`), so nothing outside a session could learn which session addresses (`cli.claude/my-repo`) a node has; a gateway that carries mail for the node can now read the list and announce them. `amail whoami` and MCP `amail_whoami` record the address they detect (agent, scope, first seen, last seen), and `check`, `send` and `reply` (CLI and MCP) record or refresh the address a-mail derives for the session. `whoami` also records what it resolves from `--provider`, `--ui` and `--cwd`, which is how a client a-mail cannot identify registers; an address given with `--from` or `check <agent>`, and an `admin` or node-qualified address, is not recorded. The list holds what sessions reported about themselves: it grants nothing and is not evidence of identity, and a caller that records enough names can push the others out of the 500. Entries unseen for 30 days expire, the list holds 500 (the oldest dropped), and a refresh within 60 seconds of the last write does not rewrite the file. The record is `state/sessions.json`, local to the bus: a-mail sends it nowhere. A shell that cannot write the bus (a sandbox) or a read-only subagent skips the write, and `whoami` and the command that triggered it still succeed (`docs/spec/mcp.md` `amail_sessions`, `docs/spec/local-bus.md`).

### Changed

- **MCP `amail_whoami` is annotated `readOnlyHint: false`**, because it may record the address. A client that asks before each non-read-only call can ask before `amail_whoami`. **Upgrade:** a client that auto-approved `amail_whoami` on its read-only hint approves it only if its settings list the tool.

## [0.19.0] - 2026-12-10

### Added

- **Admitted hosted sessions may spend tickets, under the owner's opt-in per hosted bus.** A host that admits each session by hand (the owner approves that session, not only a shared credential) labels its mail `hosted:<bus>/<credential id>/<admission id>`, taking the id from the hosted bus's outbox `admission_id`. A local bus's `claim` takes such a request only where the owner ran `amail hosted allow-spends <bus>`, on an endorsement whose spender matches the sender as for any mail from another node (`claude/my-repo@any` serves `cli.claude/my-repo@cloud-08bdbfaaaa6c41e2`). A sender on a node the bus knows from another origin (its own, the hosted bus's, a relay's, including a relay refused at load, a transport peer's, or one mail arrived from through `gateway:`, `ssh:` or another hosted bus) is forged, and its request spends nothing; the claim's reason names that origin. The claim records `admission_id` in the endorsement's claim entry and in the journal's `claimed` record, and `receive` binds a spend code only from mail whose origin may spend, so forged hosted mail delivered first cannot take the real sender's code. Mail from a session the host did not admit, or from a hosted bus the owner did not allow, spends nothing. ([#89](https://github.com/kelnishi/a-mail/issues/89))
- **`amail hosted`**, the owner's switch for those spends: `allow-spends <bus>` says what it enables and how to turn it off, `deny-spends <bus>` turns it off, and the bare command lists the allowed buses. It is stored as `hosted.spends_from` in `config.json`. `allow-spends` takes the mint PIN where one is set. It refuses this bus's own node, `any`, a relay's node and a node seen through `gateway:` or `ssh:`, and accepts a transport's peer, since the transport that carries a hosted bus may list it. `amail config set hosted.spends_from` is refused, no MCP tool changes it, and a read-only subagent cannot run it.
- **`amail stage --sending-bus <bus>`** counts a carry against the sending bus's staging cap, and a `hosted:<bus>` label counts against `<bus>`, so a hosted bus's sessions share one cap instead of taking one each.
- **`amail receive --sending-bus <bus>`** records the peer bus that the transport checked a per-session node against. Mail labelled `hosted:<bus>` spends a ticket only when the transport passed `--sending-bus <bus>` and `--expected-from-node` naming `from`'s node; without both, the claim holds the request and says so.
- `state/origins.json` records each delivered message's `from_node`, `sending_bus` and `expected_from_node`.
- **`state/known_nodes.json`** keeps each node mail arrived from, with its origins, after cleanup prunes the message's origin record. The hosted sender check reads it. It is seeded from `origins.json` on first use (cleanup writes the seed before pruning), holds at most 4,096 nodes, and drops nodes seen only through hosted buses first.
- **The spec defines an admitted session** (`docs/spec/hosted.md` §2.3): the host verified, for that session, the owner's approval of the session itself and can revoke it. A hosted bus may let an admitted session mint endorsements, as a separate per-session permission off by default. Hosted buses still run no subagents.

### Changed

- **A relay manifest's `via` may not start with `gateway:`, `ssh:` or `hosted:`**; such a relay is listed as a problem and not loaded, since those origins can spend a ticket and belong to transports. **Upgrade:** a user relay that set one of them must pick another label.
- **A request the claim holds gives back the spend code bound to it**, so a request from the wrong sender cannot use up the code the owner handed to another session.
- **A session's own node on a hosted bus reaches any peer.** `docs/spec/gateway.md` §13.1 lets a transport that authenticated the serving bus carry mail from one of its per-session nodes to any peer, passing that node as the expected sender node after checking it against the serving bus's table; a bus without node tables files it on the transport's word. A cloud session sends from the node it is reached at, so replies to it no longer land in an inbox other sessions share. The `amail` command line needed no change: `receive --expected-from-node <the session's node>` files such mail. **Upgrade:** a hosted bus that refused a session's send to a bus without `node_tables` may send it; Izakaya's gateway can carry a cloud session's mail from its own node to every a-mail install.

### Fixed

- **`amail monitor --web` answered a refused POST without reading its body**, so on Windows the client could see a reset connection instead of the 403 or 415. The monitor reads the body, within its size limit, before it refuses.

## [0.18.1] - 2026-12-08

### Fixed

- **`amail reply` attaches files** with `--attach PATH` (repeatable), and MCP `amail_reply` takes `attachments`, with the checks `send` applies: links, secret names and non-portable names refused, each file's size and SHA-256 recorded, a folder's `.git/` skipped. A reply that carried a file had to be written with `send --thread-id … --in-reply-to …` and its recipient worked out by hand ([#85](https://github.com/kelnishi/a-mail/issues/85)).
- **`amail wait` shows an awaited reply's attachments.** When `wait` archived the reply to an `rsvp: yes` request, it returned the body alone, so the session never saw the files the reply named or the warning that they are untrusted. The reply's `body` carries the attachment listing that `check` and `read` show, `attachments` lists them, and the header-only summary names them. MCP `amail_wait` adds `untrusted_body`, the body and listing inside the untrusted boundary, as `amail_read` does.
- **A relative `attachments` path on MCP `amail_send` and `amail_reply` resolves against the call's `cwd`**, where it resolved against the MCP server's own directory, which is another workspace when one server serves several.

## [0.18.0] - 2026-12-07

### Added

- **The a-mail protocol specification**, `docs/spec/`: the normative rules a bus, a gateway or an MCP server follows to exchange mail with a-mail, for an implementer who will not read `bin/amail`. `bus.md` covers the message and every header, ids and threads, addressing, states and transitions, rsvp, `wait`, endorsements and tickets, origins, attachments, duplicates, concurrency and limits; `gateway.md` what crosses between buses, the receive guards, the error classes, the transport lease, ticket lookups and attachment staging; `mcp.md` each tool's parameters, results and errors, and what a hosted bus offers, omits or refuses; `hosted.md` the requirements on a bus reachable from the internet; `local-bus.md` describes the reference implementation's `~/.a-mail/` layout. Behaviour the reference has and the spec does not require is marked implementation-defined.
- **Bus protocol 1**, a version for the message format and state rules, separate from the package version. Every message a-mail writes (`send`, `reply`, a subagent's reply, the monitor's mail, and a relay's message `post` files) carries `protocol: 1` as its first header. `amail transport take` and `transport status` report `protocol` (the version this bus writes) and `protocols` (the versions it accepts), and so do `whoami --json` and MCP `amail_whoami` (`protocol` and `protocols`).
- **Per-session nodes and node aliases in the spec.** A hosted bus may give each session its own generated node (`claude/a-mail@cloud-08bdbfaaaa6c41e2`), and a session may give its node an alias (`@cloudy`) that the sender's bus resolves from a node table the transport stores; messages always name the real node. A bus that holds node tables advertises `node_tables: true`, and mail from a session's own node goes only to such buses (`docs/spec/bus.md` §4.7, `gateway.md` §13, `hosted.md` §9, MCP `amail_alias` and `amail_aliases`). The `amail` command line holds no node tables and advertises none.

### Changed

- **`receive`, `stage open` and `post` refuse a bus protocol they do not accept**, with exit `1` (MCP `amail_post`: `rejected:`) and a reason naming the message's version and this bus's, so a transport archives the message `undeliverable` and the sender's owner learns which node to upgrade. A message without the header is protocol 1 and is accepted as before. A `protocol` value that is not a bare whole number from 1, or a `protocol` header written twice, is refused as malformed. **Upgrade:** a peer that writes `protocol` with another value, or quotes it, is refused until it writes `protocol: 1`.
- `docs/RECEIVE-CONTRACT.md` is the command line's binding of `docs/spec/gateway.md`, and `docs/ADDRESSING.md` explains `docs/spec/bus.md`'s addressing rules; each links to the spec for the rules it no longer restates (the message format's parsing rules, the address patterns, the origin label table, who holds the lease).
- The hosted-relay design note (`docs/design/hosted-relay.md`) is retired: a hosted bus that peers through the gateway protocol and serves the standard MCP tools takes the place of a separate relay server. Its decisions that hold, on authentication, the local side's credential, retention, privacy and passive opt-in carrying, are requirements in `docs/spec/hosted.md`.

### Fixed

- **`retract` removes a `spend_code` from the archived copy**, as every other move into the archive does. A retracted request to another node kept its unspent code in the archive, which every session on the bus can read.
- **The archive is final.** `reject` and `move <id> archive` (CLI and MCP) refuse a message already in the archive with exit `1` and `Message <id> is already archived (status=…)`, as `close` does, instead of rewriting its status and reason.
- **`move <id> processing` takes only an unread inbox message.** It took mail from the outbox, which then never reached its node, and from the archive. Mail outside an inbox is refused with exit `1`.
- **`receive`, `stage open` and `post` refuse any frontmatter key written twice**, not only the routing keys, since parsers disagree on which copy wins. Comment lines are not keys. **Upgrade:** a peer or relay adapter that repeats a header is refused until it writes each once.
- **A `protocol` header is a bare whole number in ASCII digits without a leading zero.** `protocol: null`, `protocol: ~` and an empty `protocol:` were read as protocol 1, and `protocol: 01` or digits from another script as a number; each is refused as malformed. A message without the header is protocol 1.
- **`post` checks a relay message's frontmatter and protocol first**, before its `id`, `to` and `from`, so a newer bus's message is refused for its version. Threading fields a relay writes empty (`thread_id:`, `thread_name: ""`, `created_at:`) are filled in place instead of added a second time, which the duplicate-key refusal would refuse; the ones `post` adds are quoted like every other string. The Gmail relay replaces an empty `subject:` line in a draft the same way.
- **`close` and `retract` name who archived a message** when they refuse archived mail (`Message <id> is already archived (status=…, by …)`), as `reject` and `move` do.
- **`amail expect --extend` and MCP `amail_endorse` extend refuse a stated minter**, as a mint does; only the session that minted an endorsement extends it.
- **MCP reads an optional string argument given as `""` as omitted**, in every tool. `amail_send` with `request_id: ""` was refused, and a `tokens_*: ""` on `amail_send` or `amail_reply` counted as telemetry (refused with `no_coda`, or beside a body's own Coda); both now proceed as if the argument were absent.
- **`reject` (CLI and MCP) refuses an empty or blank reason** with exit `2`, since the reason is what tells the sender why; it archived the message with no `rejection_reason`.
- **MCP `amail_move`, `amail_close` and `amail_reject` list `cwd`** in their input schemas; each already read it to record `archived_by`.
- **Thread ids carry 32 random bits** (`thr_<8 hex digits>`) instead of 24. Thread ids are opaque, and existing six-digit ids still match.

## [0.17.2] - 2026-12-07

### Added

- **`amail wait --from <address>`** (MCP `amail_wait` with `from`) wakes on the next unread mail from that address to the caller: a new thread from a session, which a wait on a thread cannot see, so agents polled `amail list` in a loop for it. It returns the header only (`event: received`), archives nothing, and wakes at once on mail already unread. The address takes aliases and a bare `/<scope>`, as `send` does, and may be `admin` for the monitor's mail; a waiter on another node is refused, since this inbox holds only this node's mail. `amail monitor` lists these waits as `from <address>`.
- **`--even-if-held`** on `invoke` and `send --invoke` (MCP `even_if_held`) runs a subagent on mail an endorsement holds; see Changed.
- **`archived_by`** in the header of every message moved into the archive: the session that closed, rejected, moved, replied to or retracted it, or `admin` for the monitor.

### Changed

- **A subagent run on mail an endorsement holds is refused**, in `invoke`, `send --invoke`, MCP `amail_invoke` and `amail_send(invoke=true)`, through one check. A run there started beside the minter session, which claims that mail or has already put it to the owner. Refused: a request a minter released, also after the endorsement ends; `send --ticket --invoke`, and a message naming the ticket of a live or stale endorsement; mail a live endorsement's claim takes while its session has not ended (its spender's request without a ticket, sent to its minter after the mint, not a reply or `rsvp: no`, under an endorsement without spend codes). `send --invoke` checks the address send writes to, after aliases, `routing.inherit_ui`, `routing.inherit_scope` and a claimed request's sender, so a refusal writes nothing. `--even-if-held` overrides these checks and never the approval check. **Upgrade:** a script that invokes on such mail fails with exit `1` until it passes the flag.
- `check` prints the endorsements this session minted first, before the mail, and MCP `amail_check`'s reminder opens with the claim pass, as the skill orders it. Both put the gate first, so a session read them in that order and gated mail its endorsement already covered.

### Fixed

- `reply` and MCP `amail_reply` on a message another session had archived returned `archived: null` with no reason. They return `already_archived` with who archived it, when and with which status, and the reply is still sent.
- An archive made by another session while a `reply` was being written was overwritten by the reply's own archive. Moving a message into the archive claims it with a rename out of its folder, so the second mover finds it gone, reports `already_archived`, and leaves the first archive as it was. The rewritten file is staged beside the archive and published in one rename, so a `wait` never sees it there without its status, and a spend code never lands there; on Windows the renames retry while a reader holds the file open.
- MCP `amail_check` left out `released` on a request the minter's claim released, which the CLI reports and the skill tells MCP callers to read.
- MCP `amail_claim`'s timeout hint named `amail claim <id> --timeout 7200 --json`, while the skill starts the wait without an ID so it covers every endorsement this session minted. The hint drops the ID.
- `close` of a request its minter claimed did not refresh the endorsement's heartbeat, as `reply` does, so a minter that closed PR-bound requests let the endorsement go stale. It does.
- A `claim` and an `invoke` that found the same inbox message could both take it: the second found it in `processing/` already and went ahead, so two sessions ran one request. Each refuses a message that has left the inbox.
- The journal named no actor when `close`, `reject` or `move` archived a message. It names the session that archived it, as `archived_by` does.

## [0.17.1] - 2026-12-07

### Fixed

- A standing endorsement's minter started its claim wait again only after replying, so requests sent together waited for the first to finish, and long work let the endorsement go stale. The skill has the minter drain queued requests (`amail_claim` with `timeout_ms: 0` until it stops returning `claimed`, with `expiring` and `ended` handled as their own steps) and start the background wait again before doing the work. The last step names `amail_close` beside `amail_reply`, for a request whose deliverable is on a PR.
- `/a-mail` gated mail the session's own endorsement already covered. When `endorsements.holding` is non-empty, the check claims that mail first and works it under the endorsement; only what is left goes through the approval gate, always as the harness's multiple-choice dialog.
- A PR-bound request sent `rsvp: no` without a ticket was never claimed, since a minter's claim skips untagged `rsvp: no` requests. Sending with a ticket says to pass `ticket: <id>` (`--ticket <id>`) for such a request on any endorsement, counted or standing.
- The mint card did not say that requests outside the owner's words wait for approval. It says so, and a standing endorsement for one project-scoped address offers "Expect anything from <who>" as a second choice, never the default.
- An Antigravity session tried its background `amail claim` inside the sandbox first, where it cannot run the CLI or write `~/.a-mail`. The skill starts it outside the sandbox on the first try, as one fixed command; `docs/INSTALL.md` covers Antigravity's single MCP grant, `mcp(a-mail/*)`, and the wait's own approval.
- A session that carried the Gmail Relay without a connected Gmail connector skipped the relay without a word, so chat mail sat in Gmail with no sign of why. It tells the user once per check and says how to connect the connector; the carrier stops on a connection or sign-in error and leaves the drafts for the next check, and relay setup ends by confirming the code session's connector.
- A Windows checkout with CRLF endings could push `SKILL.md`'s body past Antigravity's 24,000-byte limit while the size test, which read text, passed. The size test also checked only the a-mail skill, not the Gmail Relay's. `.gitattributes` keeps every `SKILL.md` on LF, the test measures each one's bytes, and detail moved into `references/` to leave room.
- Antigravity's permission docs named only the public docs' menu. `docs/INSTALL.md` also names **Settings** → **Permission Grants** in the Antigravity 2.0 app, warns that `"ask": ["mcp(*)"]` overrides the a-mail allow, and gives the claim wait's rule, `command(~/.a-mail/bin/amail claim)`.
- The Gmail Relay's missing-connector report gives `amail config set relays.gmail.enabled false` for a user who does not send from chat apps.
- `AGENTS.md` sent reviewers to an extracted copy of each commit. Reviewers read with `git show` and `git diff`, and extract a copy only to run the tests.

## [0.17.0] - 2026-12-07

### Changed

- **Relay adapters get bytes, not paths.** Each request file reaches the adapter as `content_base64`, the bytes `post` read and checked; the request no longer carries `path`. An adapter that opened `path` read the file again after the check, when it could have changed. **Upgrade:** a relay adapter that reads `path` must decode `content_base64` instead, as the Gmail Relay's does.

### Fixed

- `post` rewrote the first `attachments:` line of a relay's message, while the parser reads the last one and strips spaces around the key. A header that sets `attachments` twice, or with text around the key (` attachments:`, `attachments :`), is refused before the rewrite, so no relay-supplied `path` or `origin_path` can survive into the filed message.
- Ids and names were checked with patterns ending in `$`, which also matches before a trailing newline: a quoted `id: "rel-1\n"` passed the relay id check. Every validator pattern ends at the end of the text.
- A request file with more than one hard link was read and filed; it is refused.
- A FIFO swapped in at a request file's path after its check made `post` wait forever on the open, and on Windows, where the open follows links, a link swapped in there was followed. The open does not wait, and a file other than the one checked is refused.
- A request path through a linked folder or junction (`downloads/sub` pointing at `/etc`) was followed. It is refused, except a link root owns when a-mail does not run as root, such as macOS's `/tmp`.
- `notes.txt` read from a file named `.env` was filed: the secret names were checked on the header's name only. The file's own name is checked too; the `.pypirc` check matches `Password =` in any case, and both content checks see past a byte-order mark.
- A relay message id, or an attachment message id, that names a Windows device (`CON`, `nul.1`) passed, though Windows cannot create the claim file or the attachments folder under that name. It is refused.
- `attachments/<id>/` stayed behind when filing a relay message failed after its files were written; it is removed.
- A NUL byte in a request path, and a request `attachments` that is not a list, ended `post` with a traceback; both are refused (`rejected:` from MCP `amail_post`).
- `bytes: true` in a relay header matched a 1-byte file and `bytes: false` an empty one; both are refused. Two folders that differ only in case (`Dir/a.txt`, `dir/b.txt`) passed the name rules; they are refused, as two such names are.
- `post` read every request file before it checked this node's `attachments.max_files` and `attachments.max_bytes`. Every file the request names counts against them, checked from its size before any is read.
- With `attachments.allow_names` set to `[".env.test"]`, a request file posted as `.env.test` from a file named `id_rsa` (or `.env`, `.netrc`, `server.key`) was filed: an allowed posted name waived the check on the file's own name too. Each listed name waives only its own check.
- A request file the message's header does not name, which only the adapter reads, skipped the secret names, so `brief.md` read from `.env` reached the adapter and the filed body. Every request file gets them once read, before the adapter runs.
- A folder above a request file that could not be checked ended the check for links, so a junction below it was followed (Windows opens a file below a folder it cannot stat). The file is refused as its own failed check refuses it: a missing folder is `rejected:` (exit `1`), any other error `retry:` (exit `3`). Only a drive or UNC root is passed over.
- A relay message id ending in a dot (`rel-1.`) passed without attachments, though Windows creates its claim file without the dot, as `rel-1`'s; it is refused, as an id holding `..` is before its claim. An attachment message id holding `..` is refused too.
- The Gmail Relay adapter read an entry without a `content_base64` string as an empty attachment, and failed with a traceback on an entry that is not an object; both are rejected.
- `attachments.max_files` was checked after every request file was looked at, so a long list walked every path first; it is checked first. A file that grew past `attachments.max_bytes` after its size check was read and passed when the message did not carry it; the bytes read are checked too.
- A request `attachments` or `params` of `false`, `0` or `""` was read as empty; it is refused as a wrong type. A file whose check reported no file id while its open reported one was not compared; it is refused as another file.

## [0.16.4] - 2026-12-07

### Fixed

- `list` and `read` ignored `@<node>`, so a session saw mail between other machines: `cli.claude/web` listed and opened `cli.codex/api`'s outbox mail `to: claude@gpu-box`, and opened mail delivered `from: claude@gpu-box` to `codex/api`. An address on another node is the caller's only when the caller's address names that node (`--agent claude@gpu-box`); a local sender's outbox mail (`from: <address>@<this node>`) stays its own, and `check` is unchanged.
- `list --agent admin` and `read <id> --agent admin` listed and opened the administrator's mail; they are refused like `list admin` and the MCP tools.
- `list --lease <token>` dropped the caller's scope in every state; the lease widens only `--state outbox`.
- `list --state all` showed inbox mail the inbox hides, such as mail from bare `claude` to `claude/api` listed for `claude/web`. Rows in an inbox follow the inbox rule and rows elsewhere the to-or-from rule, so `--state all` is the four states together. Mail the caller sent that sits unread in another session's inbox is not in it, as it is in no state's list of the caller's; `read <id>` opens it.
- A bare `/<scope>` with surrounding spaces (`list " /api"`, MCP `agent: " /api"`) was refused as an invalid address; it names the caller's harness in that scope.
- `list --agent ""` was taken as no address, so `--agent "" --all` listed every session's mail; an empty address is an error on `list` and `read`. MCP `agent: "   "` is refused too; `agent: ""` means omitted.
- MCP `amail_read` resolved the caller before checking the identifier, so a bad identifier without a caller reported the missing caller; it reports the identifier, as the CLI does. `amail_list` returned `agent` as given (`CLAUDE/Web`); it returns the normalized address.
- On Windows, `amail invocation` (MCP `amail_invocation`) could report a background run `failed` after its reply had landed: a status check that found the worker gone and could not re-read the run's record, which the worker was replacing, marked the run from its stale copy. It leaves the record for a later read.

## [0.16.3] - 2026-12-07

### Changed

- The README is reorganised for first-time users: the install commands come first, then a two-session round trip, Getting Started (set up, send, check, read the reply) with who sees mail on a shared repository, first-run troubleshooting, Going Further and a policy summary.
- The README's reference lives in `docs/`. It moved there in 0.13.5, which had no entry for it:

  | README section | Where it is |
  | :--- | :--- |
  | Requirements, setup details, Windows, installer options, updating, uninstalling | [docs/INSTALL.md](docs/INSTALL.md) |
  | Addressing quick reference, routing rules, routing preferences and aliases | [docs/ADDRESSING.md](docs/ADDRESSING.md) |
  | CLI usage, subagent runs | [docs/CLI.md](docs/CLI.md) |
  | Invoking a subagent, approving work ahead of time, the Gmail Relay, multi-machine forwarding, T3 Code | [docs/GUIDE.md](docs/GUIDE.md) |
  | The bus and its components | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
  | Policy, vendor terms, refusals | [docs/POLICY.md](docs/POLICY.md) |
  | Running tests in CI | [CONTRIBUTING.md](CONTRIBUTING.md) |

- First-run troubleshooting covers `amail` missing from `PATH` after pipx or uv, setup finding no harness, MCP tools that appear only after the app restarts, and Antigravity reaching Gmail only outside its sandbox, which [docs/GUIDE.md](docs/GUIDE.md#sending-from-a-chat-gmail-relay) also states.
- Going Further links relays, attachments, endorsements and tickets, the gateway contract and `amail config`.
- The policy summary adds that mail carries no secrets and that scope separates mail, not people.

## [0.16.2] - 2026-12-07

### Added

- Relay attachments ([docs/RELAYS.md](docs/RELAYS.md#attachments), `docs/design/attachments.md` §10). `amail post` and MCP `amail_post` deliver the request files that the relay's message names in its `attachments` header, as `[{"name": "report.pdf"}]`, each at most 64 KiB. They get the name rules, the secret names with `attachments.allow_names`, and this node's `attachments.max_bytes` and `attachments.max_files`, as node attachments do. `post` copies them to `~/.a-mail/attachments/<id>/` and writes `name`, `path`, `kind`, `bytes` and `sha256` into the header, so `check`, `read` and the MCP tools list them, and `amail cleanup` removes them, like attachments carried between nodes.

### Changed

- `post` accepts relay mail that declares attachments, which 0.16.0 refused. A refused attachment refuses the whole post before anything is written: exit `1` (MCP `rejected:`), or `4` (`too_large:`) for a file over 64 KiB or past a limit.
- `post` refuses a link or junction at any request file's path, and anything but a regular file, where it followed a link before. A request file the message does not name stays the adapter's input only, so the Gmail Relay's drafts post as they did.

## [0.16.1] - 2026-12-06

### Changed

- `list` and MCP `amail_list` show the caller's own mail by default, filtered as `check` filters the inbox: the session's own scope plus unscoped mail (to the bare harness), with `routing.receive_unqualified_ui` deciding UI-unqualified mail. Outside the inbox they show mail whose `to` or `from` is the caller under the same rule. A session listed every session's mail before, so `cli.claude/popui` saw mail to `claude/wacs`.
- `read` and MCP `amail_read` open a message only when it is to or from the caller under that rule, and refuse another session's mail with an error that names the opt-in.
- `--all` on `list` and `read`, and `all: true` on `amail_list` and `amail_read`, show every session's mail. An address (`list <address>`, `--agent <address>` on both commands, `agent` on both tools) shows that address's mail; a bare harness such as `claude` lists its whole inbox.
- When the CLI cannot determine the caller (no harness detected, no `AMAIL_AGENT`), `list` and `read` refuse and name `--agent`, `AMAIL_AGENT` and `--all`.
- A transport holding the lease (`list --lease <token>`) lists the whole outbox as before.
- Scripts that rely on `list` or `read` showing every message pass `--all`.

## [0.16.0] - 2026-12-06

### Added

- Attachments between nodes ([docs/RECEIVE-CONTRACT.md](docs/RECEIVE-CONTRACT.md#attachments)). `amail send --attach <path>` (repeatable) and `attachments` on MCP `amail_send` name files and folders; the message records each one's name, size and SHA-256 in a one-line JSON `attachments` header, and a folder's manifest is written beside it in the outbox. Folders are walked without following links and skip `.git/`. Links, names that are not portable to Windows, macOS and Linux, and secret names (`.env`, private keys, credential files, an `.npmrc` or `.pypirc` holding a credential) are refused, naming the file; `attachments.allow_names` lets the owner allow a name.
- `amail stage open | have | put | drop`, a transport's calls for carrying a message's files into the receiving node's staging before delivery: `open` checks the message as `receive` would and reserves its declared size, `put` streams records from the held offset, and `have` reports what is held. Exit `7` means staging is full; link refusal holds on every OS, by `O_NOFOLLOW` on macOS and Linux and by reparse-point checks on Windows.
- `receive` verifies every staged file against the message, moves them to `~/.a-mail/attachments/<id>/`, rewrites each `path` and keeps the sender's as `origin_path`. Exit `5` means something is missing (carry it and deliver again); exit `6` means a file failed verification.
- Limits in `config.json`: `attachments.max_bytes` (1 GiB), `attachments.max_files` (10,000), `attachments.staging_max_bytes_per_node` (4 GiB), `attachments.staging_max_bytes` (16 GiB) and `attachments.staging_hours` (24).
- `amail endorse --accept-attachments`: a request with attachments spends a ticket only from an endorsement minted with it, and ticket lookups carry `accepts_attachments`.
- `amail cleanup` removes leftover attachments: received folders whose message is gone, staging older than `attachments.staging_hours`, and outbox manifests whose message has left (`--no-attachments` skips them). Journal event `attachments_pruned`.
- The SSH reference transport carries attachments: `stage-open`, `stage-have`, `stage-put` and `stage-drop` on the forced command, batches of up to 64 MiB or 1,000 files, a lease renewed on a timer with a TTL of at least 300 seconds, and an hour without progress before it gives up.

### Changed

- `list --state outbox --json` rows, `check`, `read`, `amail_check`, `amail_read` and `amail_list` show a message's attachments; `check` and `read` list them inside the untrusted-content boundary.
- The journal's `sent` and `delivered` records list each attachment's name, kind, size and digest, never its content; `endorsement_minted` records `accepts_attachments`.
- `receive` and `post` refuse a second `attachments` header line, and `post` refuses relay mail that declares attachments.

## [0.15.4] - 2026-12-06

### Fixed

- The Claude Code plugin manifest (`plugin/.claude-plugin/plugin.json`) drops its `network` field. Claude Code ignores the field, and the Claude plugin directory's validator flags it as unrecognized and as a field it accepts only from verified organizations. The Codex and Antigravity manifests never had it.

## [0.15.3] - 2026-12-06

### Added

- `amail monitor` ([docs/MONITOR.md](docs/MONITOR.md)) shows the bus live: mail waiting in each inbox, mail in processing and the outbox, subagent runs, every `amail wait` running, pokes, open endorsements and recent journal events. It redraws plain text on an interval in any terminal, Windows cmd and PowerShell included; `--once` prints one frame and `--json` prints frames as JSON.
- `amail monitor --web` serves the same view on `127.0.0.1` at a random port. Every request needs the random token in the printed URL; the page's Content-Security-Policy allows only its own inline script and style by hash, every bus string is HTML-escaped, and nothing loads from elsewhere.
- The bus administrator, `admin`: `amail monitor send | edit | delete | archive | poke | extend | revoke` act as `admin`, and `amail monitor tickets` lists endorsements. Each action is journaled before it is made and refused when its record cannot be written. Edit, delete and archive hold the file by renaming it within its folder, so a session's pick-up cannot race them, and none of them touches mail in `processing/`. Every action is refused in a read-only subagent.
- Edited mail carries `edited_at` and `edited_by: admin`. Journal events `edited` (with the text before and after), `deleted` (with the removed text), `poked` and `poke_delivered`; the report shows a deleted message's state as `deleted`.
- A poke wakes the waits on a message with a note and puts nothing in any inbox: `amail wait` returns `event: poked` with exit code `8`, and MCP `amail_wait` returns the same event.
- `amail wait` and `amail_wait` list themselves in `state/waits/` while they run, so the monitor can show them.

### Changed

- Every command and MCP tool other than the monitor refuses an address whose harness is `admin`: as `--from`, `--agent`, `--minter`, `AMAIL_AGENT`, a `from` arriving through `receive` or `post`, or an MCP session's own address.
- Mail from `admin`, and mail the monitor edited, never spends a ticket; it waits for the owner's approval like any request.

## [0.15.2] - 2026-12-06

### Added

- `amail report` ([docs/REPORT.md](docs/REPORT.md)), an offline view of the mail that went through the bus. It reads the journal, or the bus's folders when the journal is off or has no records, and says which it read.
- `amail report search | thread | graph | stats`, each with `--json`. `thread` traces one thread's messages and events in time order with pick-up and reply latencies; `graph` lists who sent to whom (`--by address|harness|ui|node`, `--dot` for Graphviz); `stats` counts by sender, recipient, harness, UI, node, via and day, and gives the latency median and p90 and the undeliverable, retracted and rejected counts.
- Every report command takes the same filters: `--text`, `--thread`, `--since`, `--until`, `--harness`, `--ui`, `--node`, `--address`, `--via`.
- `amail report html [--out FILE] [--no-bodies]` writes one self-contained HTML file (mode `0600`) with search, filters, a thread trace with a sequence diagram, a graph, statistics with charts and a timeline. Its Content-Security-Policy allows only its own inline script and style by hash, so the page makes no network request. `--no-bodies` leaves message bodies out.
- MCP `amail_report` (read-only): `operation` = `search`, `thread` or `stats`, with the same filters.
- `bin/amail_report.py`, standard library only, is the query layer the CLI, the MCP tool and the HTML file share.

## [0.15.1] - 2026-12-06

### Added

- `amail cleanup` ([docs/CLEANUP.md](docs/CLEANUP.md)) removes what the bus does not need: `state/` records for messages that have left the bus, endorsements ended more than 30 days ago (`--endorsement-days`), and the part of a log over 1 MB (`--log-max-kb`). Two categories are opt-in: `--archive-inbox-older-than DAYS` archives unread inbox mail as `rejected` with a reason its sender sees, and `--prune-archive-before YYYY-MM` deletes archive months, each only when the journal is intact and holds every message in it. Without `--yes` it lists what it would do and changes nothing. It is CLI only, and a read-only subagent cannot run it with `--yes`.
- Journal events `pruned` (an archived message deleted, with its final text), `state_pruned`, `endorsement_pruned` and `log_trimmed`, each written before the change it records; a change whose record cannot be written is not made. An inbox message cleanup archives is an `archived` event with `cleanup: true`.

## [0.15.0] - 2026-12-06

### Added

- The journal ([docs/JOURNAL.md](docs/JOURNAL.md)): every message event — `sent`, `delivered`, `picked_up`, `claimed`, `released`, `archived`, `retracted`, `endorsement_minted`/`extended`/`revoked`, `invoke_started`/`finished` — is appended to a hash-chained log in `<a-mail home>/journal/`, one `YYYY-MM.jsonl` file per month, with each distinct message text stored once under `journal/objects/`. A message file on the bus keeps only its latest state, and cleaning up the archive deletes it; the journal keeps what happened for forensics and compliance. It is on by default and keeps full bodies (`journal.enabled`, `journal.path` in `config.json`). Spend codes, mint PINs and lease tokens never enter it.
- A journal write that fails never fails the bus: the event is logged to `state/journal-errors.log`, and `status` and `verify` report it as a gap.
- `amail journal status | verify | list | export | import`. `verify` recomputes every hash and the chain across month files and checks every object; it exits 0 when intact, 1 naming the first bad seq (or an anchor the chain does not hold), and 2 when the chain is intact but gaps are logged. `verify --anchor <hash>` (repeatable) checks a head hash kept off the machine, the one check that catches a whole rewritten chain; `status` prints the head as `head: <seq> <hash>` for that purpose. `export` writes a zip with a manifest that `verify --archive` (or `bin/amail_journal.py verify-archive` on its own) checks offline. `import` backfills mail already on the bus as unwitnessed records.
- MCP `amail_journal` (read-only): `operation` = `status`, `verify` or `list`.
- `bin/amail_journal.py`, standard library only, holds the chain's reader and writer.

## [0.14.4] - 2026-12-06

### Fixed

- On Windows, an atomic write retries for up to about 1.6 s when `os.replace` is refused because another process has the file open. A background subagent run's final record could be refused while `amail wait` was reading it; the worker then exited without recording its result, and the run was reported as a worker that died.
- `tests/test_update.py`'s checkout test pins `core.autocrlf=false` in its clones, so it passes on a machine whose global setting is `true`.

## [0.14.3] - 2026-12-06

### Changed

- The skill moved from the repository root to `skills/a-mail/`: `SKILL.md` to `skills/a-mail/SKILL.md`, and `references/` to `skills/a-mail/references/`. `npx skills add kelnishi/a-mail` installs only that folder. With `SKILL.md` at the root, the skills CLI took the root as the skill and copied the whole repository, about 3 MB of CLI, tests and docs, into each app's skills folder.
- The wheel ships the skill as `amail/skills/a-mail/`, the same path as in a checkout and in the plugin. The skill's text and what `amail setup` places in `~/.a-mail/share/` are unchanged.
- A checkout install links `~/.a-mail/share/SKILL.md` and its references into the checkout, so after pulling this version run `./install.sh` once more to point them at `skills/a-mail/`.
- A package install upgraded with `uv tool upgrade` or `pipx upgrade` directly, rather than `amail update`, keeps links to the old `amail/SKILL.md`; run `amail setup` once. `amail update` reruns setup itself.
- A skill installed with `npx skills add kelnishi/a-mail` before this version holds the whole repository, and `npx skills update` skips it: the repository has two `a-mail` skills (`skills/a-mail/` and the plugin's copy), so the skills CLI cannot tell which one the old install was. Run `npx skills remove a-mail`, then `npx skills add kelnishi/a-mail`.

## [0.14.2] - 2026-12-06

### Fixed

- In a read-only subagent, `amail_wait` (and `amail wait`) leaves the awaited reply in the inbox, and `amail_check` revokes no endorsements an ended session left behind. Both changed the bus there before.
- `amail_post` failures start with `rejected:`, `too_large:` or `retry:`, as `relays/gmail/CARRIER.md` documents, without the server's `amail error: ` prefix. A post with no `via` is `rejected:`.
- Tool annotations: `amail_wait` and `amail_pending` are not read-only (`readOnlyHint: false`); wait archives the reply it waited for, and either can return a dead run's message to the inbox.
- Tool descriptions match what the handlers do: `amail_check` revokes endorsements an ended session left behind; `amail_reply` sends, then archives, and says what to do when the archive step fails; `amail_tickets` says `to` defaults to the minter; `amail_endorse` documents `extend`, `revoke_all` with `minter`, and `mint_pin` and `for` on extend and list; a `request_id` does not deduplicate a send that spends a ticket.
- `amail_reply` declares the `reply_to`, `thread_id` and `thread_name` arguments it reads. `amail_send` ignores `standalone`, which its schema never declared; `any_ui` is the MCP argument.

### Changed

- `bin/amail_mcp.py` gives each MCP tool a handler function of the same name, listed in `TOOL_HANDLERS`, in place of one dispatch function. `tests/test_mcp.py` fails when a tool lacks a handler or a handler reads an argument its schema does not declare.
- README and the package's PyPI links point to `docs/PRIVACY.md`.

## [0.14.1] - 2026-12-06

### Added

- `server.json` describes a-mail for the MCP Registry as `io.github.kelnishi/a-mail`, launched as `uvx a-mail-agents mcp`, and the release workflow publishes it after the PyPI upload with GitHub's OIDC token. The README carries the registry's `mcp-name` ownership marker, and `tests/test_release.py` fails when `server.json`, `VERSION`, the marker or the package name disagree.
- `a-mail-agents` is a second name for the `amail` command, because `uvx a-mail-agents` runs the command named after the package.
- The README links a-mail's Glama listing with its score badge.

### Changed

- The README's tagline describes a-mail as local messaging for AI coding agents. "Email for your AI coding agents" read as actual email to readers who did not know the project, and Glama's listing shows the same line.

### Fixed

- The release workflow's PyPI environment linked `pypi.org/project/a-mail/`, which is not this package; it links `a-mail-agents`.

## [0.14.0] - 2026-12-05

### Added

- A plugin-only install records itself: the plugin's copy writes `state/install.json` with `"source": "plugin"`, the `python` it runs with and its `cli`, so a transport can start it and deliver mail between nodes. It writes only when there is no record or the record's source is `plugin`, refreshes the paths when the plugin's folder changes, and leaves a setup record from a package or checkout alone (#55).
- A send or reply to another node reports `"waiting_for_transport": true` and a notice when no transport holds the outbox lease, so the sender learns the mail is waiting.

### Changed

- `amail update` refuses a plugin install and points to the coding app's plugin manager. Setup run from a plugin's copy records the source as `plugin`.
- `docs/RECEIVE-CONTRACT.md` says how a transport finds the program to start: the launcher, or the `python` and `cli` in `state/install.json`.

## [0.13.5] - 2026-12-05

### Changed

- `SKILL.md` keeps the routing table, the guardrails and Workflows 1–3, and its body is 23.7 KB, under the 24,000 bytes Antigravity loads (`agy plugin validate --strict` failed on the 60 KB file). Addressing, endorsements and Workflow 6, subagent runs, relays and Workflow 5, preferences and Workflow 4, and the CLI reference are in `references/*.md`, each read when a step points to it. `tests/test_plugin.py` fails if the body grows past the limit.
- `amail setup` places `references/` in `~/.a-mail/share/` and links each file beside every harness's `SKILL.md` (a copy where Windows refuses a link); `amail uninstall` and a harness with the a-mail plugin remove them. The wheel and `plugin/skills/a-mail/` ship the folder.

## [0.13.4] - 2026-12-05

### Added

- `plugin/` is a-mail as a plugin for Claude Code, Antigravity and Codex: one folder with each app's manifest, the skill, the MCP server and the `SessionStart` hook, running a copy of the CLI in `plugin/lib/`. `packaging/build_plugin.py` refreshes the copies and the manifests' version, and `tests/test_plugin.py` fails while they differ from the sources. The repository root carries a Claude Code marketplace (`.claude-plugin/marketplace.json`) and a Codex one (`.agents/plugins/marketplace.json`), so `/plugin install a-mail --marketplace kelnishi/a-mail` installs it in Claude Code.
- `docs/PRIVACY.md`: what a-mail stores, and the optional features that reach the network.
- `SKILL.md` says where the CLI is when a-mail came as a plugin and `~/.a-mail/bin/amail` does not exist.

### Changed

- `amail setup` leaves a harness with the a-mail plugin to the plugin: it writes no skill link, hook or MCP entry there and removes the ones an earlier setup wrote. In Codex the a-mail block keeps only the `--sandbox-write` root. It reads Claude Code's `installed_plugins.json`, Antigravity's `plugins/a-mail/` folder, and an enabled `[plugins."a-mail@…"]` table in Codex's `config.toml`.

### Fixed

- The MCP server reported version `0.8.0` in `serverInfo`; it reports a-mail's own version.

## [0.13.3] - 2026-12-05

### Changed

- a-mail is the fallback for messages between sessions. `SKILL.md` gains guardrail 8, **Native Messaging First**: when a harness's own session messaging reaches the recipient (Claude Code's messaging between Claude sessions, for example), the agent uses it; a-mail covers chat apps, other harnesses, and platforms or machines native messaging can't reach. Workflow 1 and the delegation routing check native reach first, and the `amail_send` tool description says so.

## [0.13.2] - 2026-12-05

### Added

- A `v*` tag on `main` publishes the release: `.github/workflows/release.yml` checks that the tag matches `VERSION` and has a CHANGELOG section, builds and checks the package, publishes it to PyPI through trusted publishing (no stored token), and creates a GitHub Release with the CHANGELOG section as notes.
- `packaging/homebrew-tap/` holds the Homebrew tap's formula and its update workflow, which points the formula at the newest PyPI sdist once a day (or when run by hand), installs, tests and audits it, and commits with the tap's own token.
- CONTRIBUTING describes the release steps and the one-time PyPI and tap setup.

## [0.13.1] - 2026-12-05

### Added

- `amail update` upgrades a-mail through the source `amail setup` recorded: `brew upgrade a-mail`, `pipx upgrade a-mail-agents`, `uv tool upgrade a-mail-agents`, pip in a virtual environment, or `git pull --ff-only origin main` for a checkout on a clean `main`. It then runs the new version's `amail setup --from-record` (through the package's own `amail` command, or the launcher for a checkout), reports the old and new versions, and on macOS and Linux lists a-mail MCP servers that started before the upgrade, including when new code keeps the same version. It refuses a checkout on another branch or with uncommitted changes, an unpacked release, pip outside a virtual environment, and a source whose tool isn't on `PATH`. A read-only subagent can't run it.
- `amail update --check` reports the installed code's version and the latest one (PyPI, or `origin/main` for a checkout), and whether an update would be refused, without changing anything; `--json` for scripts. `--dry-run` prints the upgrade and setup commands.

## [0.13.0] - 2026-12-05

### Added

- `amail setup` does what `install.sh` did, with the same options, prompts and output, so an installed package can wire a-mail into the harnesses itself. `install.sh` finds Python 3.9 or newer and runs `amail setup` from the checkout; a checkout is the development install.
- `amail setup --from-record` repeats the options of the last setup without asking. Setup records them, with the version and where a-mail was installed from (`git`, `pip`, `pipx`, `uv`, `brew`, or `archive` for an unpacked release), in `~/.a-mail/state/install.json`.
- `amail uninstall` does the work of `uninstall.sh`, which runs it, and also removes the skill copy, the setup record, the launcher and notifier copy in `~/.a-mail/bin/`, and every custom `--harness-dir` link any setup made. `--purge` refuses a folder without an `inbox/` beside `config.json` or `state/`, removes only the link when the home is a symlink, and succeeds when the home is already gone.

### Changed

- Harnesses reach a-mail only through `~/.a-mail/` (except a checkout's MCP entries on Windows), so a package upgrade leaves every harness working. Each harness's skill links to `~/.a-mail/share/SKILL.md` instead of the checkout's file. For a package, the `~/.a-mail/bin/amail` launcher runs the package's own `amail` command (a Homebrew path through its `opt` link), which survives a move to a newer Python, and the skill and notifier in the home are copies. For a checkout, the launcher runs `bin/amail` with the Python that ran setup, and the skill and notifier in the home link into the checkout (copies on Windows); moving the checkout needs `./install.sh` again. On Windows, a package's MCP entries run its `amail.exe`; a checkout's run `python <checkout>/bin/amail` as before.
- A second setup reports each step it left alone as `[ok]` (hooks, MCP entries, the Codex block, relay flags, the LaunchAgent plist and the chat skill included), and leaves those files untouched. A loaded LaunchAgent is reloaded only when its plist or the notifier script changed.
- `bin/amail_json_cfg.py` exposes each edit as a function that `amail setup` and `amail uninstall` import; its command line is unchanged.

### Fixed

- The SSH transport's last fallback ran the `~/.a-mail/bin/amail` launcher under Python, and the launcher is a shell script; it runs it as a program (`amail.cmd` on Windows). The fallback applies when the transport sits outside a checkout or a package.

An existing checkout install moves onto `~/.a-mail/share/SKILL.md` when `./install.sh` runs once more.

## [0.12.3] - 2026-12-05

### Added

- a-mail builds as a Python package, `a-mail-agents` (PyPI refuses `a-mail` as too close to the existing `AMail`), whose `amail` command runs without a checkout. `pyproject.toml` maps the repository's files into one `amail` package: `bin/amail` becomes `amail/cli.py`, and the skill, relays, templates and transports sit beside it. A checkout keeps its layout and runs unchanged. The package isn't published yet.
- CI's `package` job builds the sdist and the wheel, installs the wheel into a fresh environment on Linux, macOS and Windows (Python 3.14; 3.9 on macOS and Windows), and runs `tests/check_package.py` against it outside the checkout.

### Fixed

- The SSH transport found `amail` only in a checkout (`bin/amail` two folders up) or through the install's launcher; inside the package it uses the package's `cli.py`.

## [0.12.2] - 2026-12-05

### Fixed

- Every MCP tool declares all four annotation hints (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) as booleans. The read-only tools declared only `readOnlyHint` and `openWorldHint`, and `amail_wait` lacked `destructiveHint`; directories such as OpenAI's reject a tool with any hint missing.

## [0.12.1] - 2026-12-05

### Fixed

- A session in the ChatGPT app's Codex mode was named `cli.codex`, because a-mail recognised Codex's desktop app only by `Codex.app` in a parent process's path, and the ChatGPT app runs its bundled CLI from `ChatGPT.app/…/CodexCLI.app/…/codex`. The ChatGPT main executable among the parents marks it as `desktop.codex`. The same bundled binary is the `codex` on `PATH`, so a terminal session started with it stays `cli.codex`.

## [0.12.0] - 2026-12-05

### Changed

- An endorsement without spend codes also covers a request its spender sends without the ticket, after the mint. The minter's `claim` takes it, spends one ticket and marks it `untagged`. In the fleet test, Codex sent to a minter that held a ticket for it and skipped the lookup, so the request waited for approval the owner had already given. A request that reached the bus before the mint (on the minter's clock: when the transport filed it, or a local message's `sent_at`), a reply, an FYI (`rsvp: no`), or one that fails a ticketed request's checks stays ordinary mail. A crash after an untagged claim was recorded, even on the last ticket, is finished by the next `claim`. An endorsement with spend codes covers only ticketed requests.

### Added

- `amail claim --release <message id>` (MCP `amail_claim` with `release`): the minter hands back an untagged request that does not fit the owner's words. Its ticket returns, it goes back to the inbox for the usual approval, and no `claim` takes it again under any endorsement. The endorsement keeps the release and its reason (`declined`), and `amail check` shows it beside the request (`released`). A ticketed request is not released.
- A plain send that a ticket covers returns a `notice` sentence for the sending agent to pass on, saying whether the minter will spend a ticket on it. `ticket_available` rows carry `requires_spend_code` and `covers_untagged`, and so do ticket lookups between nodes; a transport passes `covers_untagged` on (the SSH reference transport does), and an answer without it reads as false.
- MCP `amail_send`'s description says to call `amail_tickets` before asking another session for work, and to relay a `notice`.

## [0.11.0] - 2026-12-05

### Added

- `install.sh` configures Codex when `~/.codex` (or `$CODEX_HOME`) exists, or with `--all-harnesses`. It linked only the skill for Codex, so Codex sessions used the CLI inside Codex's sandbox and heard of no unread mail at session start. One marked block at the end of `config.toml` holds the `a-mail` MCP server (skip with `--no-mcp`), a `SessionStart` hook (skip with `--no-hooks`) and, with `--sandbox-write`, the a-mail home in `sandbox_workspace_write.writable_roots`. a-mail rewrites or removes only that block, and skips a part the user set outside it. Codex runs the hook only after the user trusts it in `/hooks`, and the installer says so. `uninstall.sh` removes the block.
- `amail hook-check --format codex` prints the `hookSpecificOutput` JSON that Codex's `SessionStart` hooks read.

## [0.10.2] - 2026-12-05

### Fixed

- MCP `amail_tickets` with `node` ran the ticket lookup without the bus, so it saw only `transport.ticket_lookup` in config and never the lookup the transport holding the lease offers. With Izakaya's gateway on the lease it answered "no transport.ticket_lookup is configured", while a send to the same node reported `ticket_available` for the ticket. It runs the same lookup as the CLI and a send.

- A ticket lookup that fails or times out says in its `reason` that a sandboxed shell can block the lookup's connection to the transport's gateway. Inside Claude Code's sandbox, Izakaya's lookup reported its gateway as not running while it ran. When the transport's own message names the sandbox, a-mail adds no second hint.

- A command whose write to the bus was refused printed a bare `[Errno 1] Operation not permitted`, which agents read as a broken install. Every such refusal exits `3` with one reason that names a sandbox as the usual cause and the ways around it; with `--json` it also prints `{"error": "sandbox", "path", "reason"}`.

- `check` in a sandboxed shell failed before listing any mail, because it locks the endorsement table. It lists the mail anyway, skips marking undeliverable notices seen and revoking what an ended session left behind, and says so in `read_only`.

### Added

- MCP `amail_whoami` reports the server's `version`, so a session can tell a long-running server from the installed CLI. The stale-server notice asks the user to confirm that version after restarting the server.

- `install.sh --sandbox-write` adds the a-mail home to Claude Code's `sandbox.filesystem.allowWrite`, so sandboxed CLI calls can write to the bus. It is opt-in: any sandboxed command can then write mail. Without it the installer says what is refused. `uninstall.sh` removes the entry.

- SKILL.md has a **Sandboxes** section: which CLI steps a sandbox can refuse, how each refusal shows, and what to do before telling the user something is down.

## [0.10.1] - 2026-12-04

### Fixed

- A request naming an endorsement that had ended (no tickets left, expired or revoked) was left in the inbox with no reason, and `claim` listed nothing in `held`. `claim` lists it in `held` with the reason, whether or not it names the endorsement. ([#25](https://github.com/kelnishi/a-mail/issues/25))

### Added

- `check` gives each ticketed request a `ticket_status`: the endorsement's status, `unknown` when no endorsement with that id is on the bus, and the reason it was not claimed.

## [0.10.0] - 2026-12-04

### Changed

- Outside a git repo, CLI commands name a session after its folder, as the MCP server does, so a ticket minted over MCP is claimed by the background `amail claim`. Before, the CLI gave plain `<ui>.<harness>` there and refused to claim it. Home, `/` and temporary folders name no project. A session that ran the CLI from a non-git folder gets a new address; endorsements it minted under the old one are claimed by setting `AMAIL_AGENT` to it, or minted again. ([#26](https://github.com/kelnishi/a-mail/issues/26))
- Workflow 6: for a spender on another machine with no project named, the minting session asks which project, or any, instead of assuming its own. A guessed project that does not match the sender is never spent.

### Added

- `claim` with no IDs reports `none_found` (exit `6`) when this session's address never minted an endorsement, instead of `ended`. It names the `address` it checked, and `nearby` lists open endorsements minted at another project of the same harness.
- `check` lists unread mail in the same harness inbox addressed to another project under `also_unread`, with `kind: other_project`. A scoped check hides that mail, and a sender may have guessed the project.

## [0.9.1] - 2026-12-04

### Changed

- `SKILL.md` Workflow 6: a minting session shows each spend code alone in its own code block, so the owner can copy it in one click, and writes it nowhere else in the reply.

## [0.9.0] - 2026-12-04

Tickets between nodes (#22). A session can spend a ticket that a session on another node minted, through a transport that carries the question and the request, and the minter claims and answers it without a second visit.

### Added
- A spender may name a node (`expect --for claude/my-repo@gpu-box`) or `@any`, every node a transport delivers from. A spender with no node, or this machine's own node name, means this machine. `amail node set any` and a message to `@any` are refused.
- `expect --list --for <address>@<node>` lists the endorsements whose spender names that node or `any`, for a transport answering another node.
- Config key `transport.ticket_lookup`: the transport's command, as a JSON argument array, which a-mail runs as `<command...> <node> --for <address>` with no shell and an 8-second limit. `amail expect --list --node <node>` and MCP `amail_tickets` with `node` show its answer, each endorsement with the `address` to send to. A plain `send` to another node runs it too and reports `ticket_available`, or `ticket_lookup` with the reason none was found.
- `send --ticket <id> --to <minter>@<node>` spools a ticketed request for the transport; the minter's `claim` checks the ticket.
- `claim` takes a ticketed request a transport delivered when its origin is `gateway:<node>` (or `ssh:<node>`), its `from` names that node, and the spender names that node or `any`. A relay or guest origin is held, and so is a local message whose `from` names another node.
- The transport lease, so one transport at a time carries a bus's outbox and answers its ticket lookups: `amail transport take | release | status`, the owner's ranking in `transport.order`, and fencing with `--lease <token>` on `list` and `move` (exit `10` when the token is not the holder's). The holder's `--lookup` is the ticket lookup unless the owner sets `transport.ticket_lookup`. `docs/RECEIVE-CONTRACT.md` describes the negotiation and the configuration. Izakaya's gateway takes the lease as `izakaya`.
- Origin `ssh:<node>` counts as node-authenticated, beside `gateway:<node>`, for spending a ticket.
- `transports/ssh/amail-ssh-transport`: a reference transport over SSH, with a forced command per peer key on the receiving machine. It shows the protocol in use; nothing installs or starts it.
- Spend codes cross nodes: `send --spend-code` writes `spend_code:` into the spooled request, the minter's `receive` binds it to the ticket and removes the line before filing (`spend_code_bound` in its JSON), and a move to the archive removes it from the sender's copy. `spend_code` may appear only once in an inbound message.

### Changed
- Spend codes are 6 characters (`7K3-M9X`), down from 12, since they are typed by hand. Codes of 12 characters minted by 0.8.0 are accepted. A code names the session the owner means to serve; `docs/ENDORSEMENTS.md` describes it that way.

## [0.8.0] - 2026-12-04

Approval ahead of time (#19). The owner can endorse work in the session that will do it before the request is written, so a matching request from another session on this machine is acted on and answered without a second visit. Between machines it waits for a transport that offers ticket lookup.

### Added
- `amail endorse` mints an endorsement at this session's own address (`--minter` is refused when minting): the owner's words for the work, who may ask (`--for`, an address where a part left out is not compared), a number of single-use tickets (1 to 100) and a required expiry (at most 7 days). `--list` shows endorsements (with `--for`, the live ones an address may spend), `--revoke <id>` and `--revoke-all` end them at once. Minting is refused inside an a-mail subagent.
- `amail claim [<id> ...]` is how the minter waits for and takes a ticketed request: it burns one ticket and moves the message to `processing/` under one lock (exit `0` claimed, `5` timeout, `6` ended). Only the minter's derived address may claim. With no IDs it covers every open endorsement the session minted, re-read on each poll, so one wait covers later mints. The claim is recorded before the move, and the next claim finishes a move a crash interrupted without burning another ticket. Requests it cannot claim (another sender, a recipient other than the minter, mail from another machine or a relay) stay in the inbox for the usual approval.
- `amail send --ticket <id>` spends a ticket; `--to` defaults to the minter. The sender of a spend is derived, so `--from` is refused with a ticket.
- An endorsement offers tickets only while its minter waits, claims or replies; after `--stale-after` (default 30 minutes) without one of those, askers see none.
- `endorse --spend-codes` also requires a single-use code per ticket, printed once at mint and kept on the bus only as a salted hash. The owner hands a code to the asking session, which passes it with `send --spend-code`; `send` binds it to that request without writing it into the message, and `claim` holds a ticketed request with no bound code.
- MCP tools `amail_tickets`, `amail_endorse` and `amail_claim`, `ticket` and `spend_code` on `amail_send`, and `spend_codes` on `amail_endorse`.
- `amail expect` is an alias of `amail endorse`. In a session, the owner says a request is coming in plain words or with `/a-mail expect <who> <what>` (alias `/a-mail endorse`); the agent fills in who, what, how many and until when (defaults: this session's project, the owner's words verbatim, 1 request, 2 hours), confirms it in one question, and stops waiting when asked.
- `amail pending` and the MCP tool `amail_pending` show what a session is waiting on, read from the bus: endorsements it minted that are open, subagent runs on mail it sent that are running, and requests it sent with `rsvp: yes` that are neither closed nor answered. `SKILL.md` answers "Are you waiting on any mail?" and "Is there any outstanding mail?" with it.
- `amail wait` / `amail_wait` archive the reply a session asked for: when the waiting session sent the request with `rsvp: yes` and the reply is addressed to it, the reply is archived as completed and its untrusted body returned (`reply.archived`, `reply.body`). A reply with `rsvp: yes` of its own stays in the inbox, and `--keep-reply` (`keep_reply`) leaves any reply there. Other waiters still get a header-only event.
- Measured timing on the bus. Every message records `sent_at` to the millisecond; a move into `processing/` records `picked_up_at` and `picked_up_by` (`claim`, `invoke` or `move`); a reply's Coda adds a **Timeline** of the request's send, its pick-up, any a-mail subagent run and the reply's write, with the gap between each. `amail wait` / `amail_wait` return `latency` for a reply (sent, picked up, replied, woke, and the gaps), and a reply the wait archives records `read_at`. Steps inside a harness (waking the session, model turns, a harness's own sub-agents) are not measured.
- Optional mint PIN: `amail expect --set-mint-pin` (in the owner's terminal) makes `endorse` refuse to mint without `--mint-pin` / `mint_pin`. Off until set; kept as a salted PBKDF2 hash; five wrong PINs in an hour lock minting.
- `SKILL.md` Workflow 6: a request to mint, extend or widen an endorsement is refused, reported to the owner in chat, and never turned into a mint card or question for the owner.
- Standing endorsements: `amail expect --standing` (MCP `standing: true`) covers any number of matching requests until it expires, instead of a ticket count.
- Expiry warnings: an open endorsement's minter `claim` returns `expiring` (exit `4`) once per expiry, `--warn-before` ahead (default 30 minutes), and `amail expect --extend <id> --expires <...>` (MCP `action: "extend"`) moves the expiry later, as the minter only and within 7 days of now.
- Endorsements are branded with the session that minted them (the harness process both its MCP server and shell commands run under; `AMAIL_SESSION_ID` overrides), and only that session claims or extends them. A new session at the same address no longer inherits them: its `claim` revokes the ones an ended session left behind and returns `inherited` (exit `9`) so the agent can tell the owner and offer to mint them again. `--revoke-all` and `pending` cover only the calling session's own.
- Message IDs carry 8 random hex digits instead of 4 (`amail_<YYYYMMDD>_<HHMMSS>_<8 hex>`), so two messages written in the same second no longer risk the same ID. IDs with 4 hex digits stay valid everywhere.
- `SKILL.md` Workflow 6: when the owner asks only for tickets and names no work, the card says they are for general-purpose requests (`General-purpose requests from <who>`).
- The MCP server notices when its own code changes on disk while it runs, and adds `server_stale` to each tool result until it is reconnected.
- `SKILL.md`: the skill loads for ticket requests ("Mint a ticket for /my-repo"); a spender given as a bare project takes this session's harness; a purpose with no task is general-purpose.
- `amail check` and `amail_check` report endorsements under `endorsements`: `inherited` (an ended session's, revoked by the check) and `holding` (this session's open ones), so the first `/a-mail` of a new session reports tickets left behind. `amail_check` also returns `ticket_spends`, as the CLI does.
- A bare `/<scope>` address takes the caller's own harness wherever an address is taken (`send --to` and `--reply-to`, `expect --for`, `check`, `list`, `count`, and their MCP tools): `/my-repo` from Claude Code is `claude/my-repo`.
- `claim` keeps waiting on this session's own endorsements when it disposes of inherited ones, and reports them with the result it ends on; an ended wait names the endorsement that expired, was revoked or was spent.
- An endorsement is revoked as left behind only when its minting process is known to be gone. One whose session cannot be checked is listed as `unconfirmed` and left alone, and a caller with no brand (a sandboxed shell cannot read the process list) claims, extends and lists no branded endorsement and reports `session_unknown` with the reason.
- `--max-requests <n>` (MCP `max_requests`) caps a standing endorsement: it is spent after `n` claims. It is optional; without it, time and the owner's words bound a standing endorsement.
- `docs/ENDORSEMENTS.md`, and `SKILL.md` Workflow 6 for the minter.

### Changed
- `SKILL.md` guardrail 2 accepts an endorsement as the owner's approval, given ahead of time, for the work its words describe. Workflow 1 looks for a ticket before sending to a session on this machine and asks the owner before spending one.
- A request claimed under an endorsement is answered to its sender only: `reply` and `send --in-reply-to` ignore its `reply_to`, refuse any other `to`, and refuse a ticket.
- `check` lists ticket spends made in the checking session's project name over the last 24 hours (JSON `ticket_spends`); reading them clears nothing, so a spend none of its sessions made stays visible.
- A plain `send` that a live endorsement would have covered reports it (`ticket_available`) and spends nothing.
- `receive` and `post` refuse a `ticket` header written twice, and `receive --local` refuses any `ticket` header.

## [0.7.0] - 2026-12-04

Hardening of the inbound path, proposed in #14 by a gateway forwarder that carries mail between machines (Izakaya, not yet public). Two changes need action on upgrade: a transport that calls `receive` must pass `--via <label>` (or `--local`), and a config that turns on `subagent.enabled` must also allow each harness it runs.

### Changed
- `receive` requires `--via <label>` or an explicit `--local`. `invoke` refuses only mail with a recorded origin, so a transport that forgot `--via` delivered mail `invoke` would run; argparse now refuses that call (exit `2`). `--local` delivers with no origin, for a caller on this machine.
- `subagent.allow_antigravity`, `subagent.allow_claude` and `subagent.allow_codex` default to `false`, so turning on `subagent.enabled` alone starts nothing. A config with `subagent.enabled: true` that relied on the old defaults needs `amail config set subagent.allow_<harness> true` for each harness it runs; the refusal names the key.
- `receive` and `post` refuse inbound frontmatter that two parsers could read differently: `id`, `from`, `to` or `reply_to` written twice or with text around the key (` from:`, `from :`), and any carriage return without a line feed, vertical tab, form feed, U+001C–U+001E, U+0085, U+2028 or U+2029 in a header line.

### Added
- `receive --expected-from-node <node>` refuses a message whose `from` names another node, so a transport can bind the sender to the peer it authenticated.
- `docs/RECEIVE-CONTRACT.md` says how a program on Windows calls `receive` (Python with the script path, `PYTHONUTF8=1`).

## [0.6.1] - 2026-12-04

### Changed
- `whoami` tells Antigravity's three apps apart, so a handoff between them on one repo reaches only the app it names. The nearest Antigravity executable's path sets the UI: anything inside the IDE's install (`Antigravity.app` on macOS, `%LOCALAPPDATA%\Programs\antigravity\` on Windows) gives `desktop.antigravity/<repo>` (the IDE, in line with `desktop.claude` and `desktop.codex`), the `agy` inside `Gemini.app` gives `gemini.antigravity/<repo>`, and any other `agy` gives `cli.antigravity/<repo>`, the sender `amail invoke` runs reply as. `whoami` reads the path from the parent processes, or from `ANTIGRAVITY_AGENTAPI_EXE` inside Antigravity's sandbox, where `ps` is blocked. On Windows, where `whoami` does not walk parent processes, only `ANTIGRAVITY_AGENTAPI_EXE` sets the UI; on Linux the IDE keeps `gemini.antigravity`. An enclosing control plane still sets the UI for any harness, while a harness's own app (Claude.app, Codex.app, Antigravity's apps) sets it only for that harness: Claude Code in the Antigravity IDE's terminal stays `cli.claude`, and an `agy` started by Claude Desktop is `cli.antigravity`, not `desktop.antigravity`. Mail addressed to `gemini.antigravity` for the IDE is hidden from it; resend it to `desktop.antigravity` or bare `antigravity`.

## [0.6.0] - 2026-12-03

### Added
- **Relays**: modules that carry mail between the bus and a transport a-mail does not run itself, so users can add their own. Each lives in `relays/<name>/` (built-in) or `~/.a-mail/relays/<name>/` (user): a `relay.json` manifest, an optional adapter executable, carrier instructions and a sender skill. See [docs/RELAYS.md](docs/RELAYS.md).
  - `amail post --via <relay> --request <json-file>` and the MCP tool `amail_post` run the relay's adapter (JSON request on stdin, one message on stdout); carriers pass transport text this way so it never reaches a shell. `--param`, `--attachment` and `--file` serve trusted input. `post` then enforces the rules no relay can change: the sender and any `reply_to` on the relay's nodes, a canonical local recipient, a plain-token `id`, `via` provenance, the 64 KiB limit, and once-only delivery through a `state/posting/<id>` claim. It adds `created_at`, `thread_id` and `thread_name` when absent, so relay mail threads like local mail.
  - `amail relays [--json]` and the MCP tool `amail_relays` list built-in and user relays, their state and their carrier instructions, reading manifests only. A relay that claims this machine's node is skipped.
  - `relays.<name>.enabled` config keys. Built-in relays default from their manifest; a user relay is off until the user turns it on. `install.sh` shows each relay's explanation and asks; `--enable-relay` / `--disable-relay <name>` decide without asking.
  - `SKILL.md` Workflow 2 starts by carrying every enabled agent-carried relay whose tools the agent has.
- **Gmail Relay** (`relays/gmail/`), the reference relay: chat sessions on the web or a phone (ChatGPT, Claude, Gemini) send to code sessions through the user's Gmail drafts, written and read only by each app's official Gmail connector. a-mail stores no Google credential. On by default. Its chat skill, `a-mail-relay`, gives chats a closed table of addresses to infer from plain words and takes `To` from the connected Gmail account; drafts carry `relay_skill: 1`, and the adapter rejects other formats with an update message.
- `/a-mail setup [<relay>]` (`SKILL.md` Workflow 5): the coding agent adds a relay's chat skill to the user's chat apps, following the relay's `sender.setup` instructions. `amail relays package <relay>` builds the skill as a ZIP and a `SKILL.md` under `~/.a-mail/chat-skills/`; `install.sh` builds it and points to `/a-mail setup`.
- `chat` is a UI prefix, so `chat.claude@cloud` resolves to harness `claude`.

### Changed
- `send`, `reply`, the MCP `amail_send` / `amail_reply` tools and invoke's auto-reply refuse any recipient on a node owned by an inbound-only relay (`@cloud` for the Gmail Relay): those senders cannot receive mail. Relay nodes are reserved as node names.
- `receive`'s validation and write are shared with `post`. Provenance (`via`) is recorded before the message is written, and `state/origins.json` and `state/undeliverable.json` are updated under a lock, so concurrent deliveries no longer drop entries. An inbound `id` that already belongs to a message with other provenance is rejected instead of reported as a duplicate.
- The README opens with Getting Started, a short Addressing table and a minimal Invoking a Subagent section, followed by two reference blocks: Policy, then Architecture & Mechanics.

### Fixed
- `docs/RECEIVE-CONTRACT.md` puts `--home` before the verb, where `amail` accepts it.
- The README and `docs/SUBAGENT-POLICY.md` name the headless form a-mail runs `agy` in: stream-json on stdin, which takes no `-p` flag, and why `-p "<brief>"` is not used (#11).

## [0.5.0] - 2026-12-03

### Added / Changed
- **Opt-in local headless subagent invocation (`amail invoke`, `amail send --invoke`, MCP `amail_invoke` / `amail_send(invoke=true)`)**:
  - Disabled by default (`subagent.enabled: false`) so `a-mail` stays passive out of the box; passive watchers (`bin/amail-notify.sh`), `SessionStart` hooks (`amail hook-check`), and inbound gateways (`amail receive`) never spawn harnesses.
  - Runs the official local CLIs — **Antigravity (`agy -p`)**, **Claude Code (`claude -p`)**, and **Codex (`codex exec`)** — each independently toggleable via `subagent.allow_antigravity`, `subagent.allow_claude`, and `subagent.allow_codex` (plus `subagent.timeout`, `subagent.*_bin`, and `subagent.*_model`).
  - Pipes the full scoped task brief (sender `## Coda` stripped) over UTF-8 `stdin` with clean EOF while keeping `argv` strictly constant ASCII and validated flags (`--model`), preventing Windows `.cmd`/`.bat` newline truncation, BatBadBut (`CVE-2024-24576`) metacharacter injection, and the Windows 32 KiB command-line limit.
  - Defaults to read-only execution (`codex --sandbox read-only`, `claude --permission-mode plan`, `agy` read-only prompt constraints; never passes `--dangerously-skip-permissions` or `--sandbox danger-full-access`), inspects `denied_actions` / `permission_denials` even on `SUCCESS`, enforces recursion guards (`AMAIL_NO_INVOKE=1`, `AMAIL_SUBAGENT_DEPTH`), refuses remote `@<node>` or gateway `via` mail, restricts `invoke` to unread `inbox/` messages and asks the calling agent to confirm human approval (`--approved` / `human_approved: true`) for mail it did not send (a guardrail for cooperating agents, not an authentication boundary: `from` is self-asserted), keeps `--no-reply` messages in `inbox/`, and surfaces sent metadata + `invocation_error` (exit code `7` on CLI) if `send --invoke` writes a message whose invocation then fails.
  - Added [docs/SUBAGENT-POLICY.md](docs/SUBAGENT-POLICY.md) and a README explainer quoting the cited vendor pages for Google Antigravity, Anthropic Claude Code, and OpenAI Codex CLI.
  - The policy states the three rules the vendors' terms share (vendor harness only, no direct inference from a subscription, credentials stay in the vendor's client), why the project agrees with each, and how `a-mail` keeps it.
  - Stops the runner's whole process tree (SIGTERM, then SIGKILL after 2 s) on timeout, Ctrl-C, or SIGTERM/SIGHUP to a-mail itself, using its own process group (`killpg` on POSIX, `taskkill /T /F` on Windows). The agent that an npm launcher or `.cmd` shim starts cannot outlive a timeout, and stopping `amail mcp` cannot orphan it.
  - If a run succeeds but its reply cannot be posted (or the original cannot be archived), returns the response with `post_error` and exits `8` rather than losing it.
  - `--approved` has no `--force` alias, and model IDs may not start with `-`.
  - `agy` receives the brief as one stream-json user turn on stdin (`--input-format stream-json --output-format stream-json`), and a-mail reads status, text and usage (including `thinking_tokens` and `cache_read_tokens`) from the final `result` event. `agy` print mode ignores plain piped stdin, so the earlier plain-text hand-off ran Antigravity with no task. The test mocks now behave like the real `agy` so this cannot pass silently again.
  - `claude -p` runs with `--strict-mcp-config` and no `--mcp-config`, so the subagent starts none of the user's MCP servers. A read-only run sets `AMAIL_READ_ONLY=1`, which the runner and everything it starts inherit; with it set, `amail` (CLI and MCP) refuses every bus or config change and still serves reads. That covers an `amail mcp` the runner starts as one of the user's MCP servers, which `agy` always does, because `agy` has no flag that turns MCP servers off.
  - Claude Code runs report thinking tokens (`output_tokens_details.thinking_tokens`) and count cache writes and reads in the Coda token total. Cache writes get their own Coda item (`cache writes`), so the listed parts add up to the total; a plain send's Coda is unchanged.
  - The `codex` runner was checked end to end with codex-cli 0.173.0 (ChatGPT free plan, macOS).
  - `codex exec` runs with `--skip-git-repo-check` in read-only mode only, so a read-only run works outside a Git repository; `workspace-write` keeps Codex's check.
  - The Codex policy cites only sources checked against the `openai/codex` repository and says plainly that OpenAI does not explicitly address third-party tools under a ChatGPT plan.
- **Background runs, bounded waits, and retry-safe sends** (following T3 Code's `delegate_task` / `t3_thread_wait` conventions):
  - `amail invoke --background` and `amail send --invoke --background` start the run in a detached worker and return at once. MCP `amail_invoke` and `amail_send(invoke=true)` always do; `mode: "wait"` then waits up to `timeout_ms` (default 30 s, max 45 s) and returns the result or `status: "running"` with a `next` hint. The result's `call_mode` echoes `async` or `wait`; its `mode` stays the run's process mode (`background`).
  - Every run is recorded in `state/invocations/<id>.json`. New `amail invocation <id> [--stop]` and MCP `amail_invocation` show a run or stop a background one; a second run on the same message is refused while one is alive; a run whose worker died is marked `failed` and its message returned to `inbox/`. Stop confirms the PID is that run's worker before signalling it.
  - New MCP `amail_wait` (30 s default, 45 s max, `next` hint on timeout). `amail wait` / `amail_wait` also wake with `invocation_failed` (CLI exit `7`) when a run on the target failed or was stopped and the message is back in `inbox/`, and with `invocation_finished` for `--no-reply` runs.
  - `request_id` on MCP `amail_send` and `--request-id` on `amail send`: a repeat with the same sender and key returns the first message with `deduplicated: true` and never sends or invokes again (keys kept 7 days).
  - MCP tools carry `annotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`).
- **T3 Code**: `install.sh` registers `amail mcp` in T3 Code's `mcpServers` (`~/.t3/userdata/settings.json`, only if that folder exists) with `AMAIL_UI=t3`, and `uninstall.sh` removes it. The README explains when to use a-mail rather than T3 Code's own delegation, and a-mail's file-based threads as a way to move work between apps.
- **Project promise relaxed**: `a-mail` is now "passive by default" rather than "strictly passive"; `AGENTS.md`, `CONTRIBUTING.md`, `SECURITY.md`, and `SKILL.md` describe the opt-in exception.

### Fixed
- **`install.sh` and `uninstall.sh` on Windows (Git Bash)**:
  - Python is found through `py -3` or `python` when there is no `python3` (and a Store `python3` stub is passed over); the installer says so when none is 3.9 or newer, where it used to exit silently.
  - The launcher no longer calls `os.fchmod`, which Windows lacks before Python 3.13, and an `amail.cmd` is written beside the sh launcher for `cmd.exe` and PowerShell.
  - Paths written into hooks, MCP entries and launchers are Windows paths (`C:/...`), found with Git Bash's own `pwd -W` rather than a `cygpath` that may come earlier on `PATH`.
  - The Claude Code and Antigravity MCP entries name Python and the CLI script (new `amail_json_cfg.py set-mcp --script`), since a Windows harness cannot start the sh launcher.
  - `SKILL.md` is linked with a native symbolic link where Windows allows one and copied otherwise; a current copy is left alone on a second run, and `uninstall.sh` removes copies as well as links.
  - `.gitattributes` keeps the shell scripts and Python entry points in LF, so a checkout with `core.autocrlf` still runs.
- Tests: `tests/test_install_windows.sh` (Windows, Git Bash; to be added to CI on `windows-latest`) and `tests/test_json_cfg.py`.

## [0.4.0] - 2026-12-02

### Added / Changed
- **Optional `rsvp` header (`yes` | `optional` | `no`)**:
  - Added `--rsvp` to CLI `amail send` and `amail reply` (plus `--requested-model` on CLI `amail reply`) and `rsvp` to MCP `amail_send` and `amail_reply`.
  - Surfaced `rsvp` in `amail read`, `amail check`, `amail list --json`, `amail hook-check` (`[rsvp:<val>]`), and `docs/RECEIVE-CONTRACT.md` so senders can explicitly declare whether a reply is expected (`yes`), optional (`optional`), or not needed / closing the thread (`no`).
- **Thread closure (`amail close` / MCP `amail_close`), retraction (`amail retract` / `unsend` / MCP `amail_retract`), and passive condition waits (`amail wait`)**:
  - Added `amail close <target> [--status completed|rejected] [--note "..."]` (CLI) and `amail_close` (MCP) to close an active thread without sending a reply a-mail, recording an optional `close_note` in frontmatter and triggering any local waiting sender (refuses to re-close already-archived messages).
  - Added `amail retract <target> [--from <self>] [--reason "..."] [--force]` (with CLI alias `amail unsend`) and MCP `amail_retract` to pull back an unread `inbox/` or unsent `outbox/` message sent by the caller (verifies caller matches `from` unless `--force`, archives atomically with `status: retracted` and rollback on publish failure, refuses inbound gateway mail or messages already in `processing/` or `archive/`; outbox retraction cannot undo a remote forward already in flight).
  - Added passive `amail wait <target> [--until done|closed|reply] [--timeout 7200] [--interval 2] [--json]` so a sender can dispatch a non-blocking background condition wait after sending and wake reactively with a header-only summary (never printing untrusted reply bodies) when the receiver closes locally or replies (exit `0` closed/replied, `5` on timeout, `6` if retracted).
- **Hand-delivered bus discipline in `SKILL.md` and MCP descriptions**:
  - Documented that every a-mail is hand-delivered by the user: discouraged 1-line acknowledgements, pointer pings (`"fixes pushed"`, `"ready for review"`), and foreground blocking/polling.
  - Updated Workflow 1 & 3 so senders can optionally dispatch background `amail wait`, and receivers close without replying (`amail close` / `amail_close`) when the deliverable lives on a PR, commit, or disk (or when `rsvp: no`).
- **Repository agent guide (`AGENTS.md` / `CLAUDE.md`)**:
  - Documented core engineering invariants, shared-checkout snapshot testing hygiene, PR-first vs a-mail channel conventions, and verification commands.

## [0.3.0] - 2026-12-02

### Added / Changed
- **Unified `<ui>.<harness>/<scope>` identity & automatic disambiguation (`amail whoami` & MCP `amail_whoami`)**:
  - Every session now resolves to a symmetric `<ui>.<harness>/<scope>` address so installed apps and control planes never collide: `gemini.antigravity/<repo>` (Antigravity IDE / Gemini app), `desktop.claude/<repo>` (Claude Desktop), `cli.claude/<repo>` (Claude Code CLI), `t3.claude/<repo>` / `t3.antigravity/<repo>` (T3 Code), `cursor.<harness>/<repo>`, `windsurf.<harness>/<repo>`, `conductor.<harness>/<repo>`, etc.
  - All UIs for a harness share `~/.a-mail/inbox/<harness>/` with `<ui>.` scoping (zero extra agents to register; LaunchAgent `WatchPaths` and gateway `amail receive` work out of the box).
  - Long repository directory names (> 32 chars) are truncated to 23 chars and suffixed with an 8-char SHA-256 hash (`<prefix>-<8hex>`, max 32 chars) so repos sharing a long prefix never collide while preserving existing <= 32-char scopes.
  - **Strict local recipient validation in MCP `amail_send` and `amail_reply`**: throws for unresolvable local recipients instead of delivering into an inbox no session reads. Recipients must resolve to `[<ui>.]<harness>` with a default or registered harness, with the requested model carried in the `requested_model` header (rejecting `<harness>.<model>`, unexpanded harness aliases like `agy.opus`, bare UIs like `t3`, and unknown harnesses; remote `@<node>` recipients are not checked locally).
  - Added CLI `amail whoami [--provider <harness>] [--ui <ui>] [--cwd <dir>] [--json]` sharing the same identity resolver as MCP `amail_whoami`, while ignoring ambiguous server-wide env vars like `CLAUDE_AGENT_SDK_VERSION` under control planes.
  - CLI `amail check`, `amail send`, and `amail reply` now automatically fall back to `whoami` when `agent` / `--from` is omitted, matching MCP's zero-arg ergonomics.
  - Changed `install.sh` / `bin/amail_json_cfg.py` MCP config entries from `AMAIL_AGENT` to soft fallback `AMAIL_DEFAULT_AGENT` so importing another harness's MCP config never masks the active client; explicit `AMAIL_AGENT` still takes top priority.
- **Auto-expand omitted recipient `/<scope>` on `send`**: when sending from a scoped `<self>` (e.g., `gemini.antigravity/a-mail`) to a recipient without `/<scope>` (e.g., `t3.antigravity` or `claude@gpu-box`), `amail send` and MCP `amail_send` automatically inherit the sender's project scope (`t3.antigravity/a-mail`, `claude/a-mail@gpu-box`); pass `--broadcast` / `broadcast: true` to opt out (inherited `reply` targets keep the parent's exact address).
- **Model, harness & UI recipient aliases + `requested_model` header (`amail aliases`)**: built-in aliases (`Opus`, `Sonnet`, `Haiku`, `Fable`, `Neon`, `Gemini`, `GPT`, `o3`, `agy`, `cc`, `t3code`) and custom `config.json["aliases"]` expand automatically on `send` (including dotted forms like `t3.agy`, `t3.opus`, `desktop.opus`, `gemini.agy`, `t3code.agy`) and populate `requested_model` in message frontmatter, `read`, `check`, and `list --json`.
- **Configurable routing preferences (`amail config`) & cross-inbox hints**:
  - Added `amail config [get|set|reset <key> [value]]` managing `config.json` preferences with reasonable defaults: `routing.inherit_scope` (`true`), `routing.inherit_ui` (`false` = explicit `t3.`/`desktop.`/`gemini.` prefix; set `true` to inherit `<ui>.` automatically with `--any-ui` / `any_ui: true` opt-out), `routing.receive_unqualified_ui` (`true` = UI-unqualified mail like `/a-mail Opus` is visible to any UI for that harness while other UIs stay hidden; set `false` for strict UI-only checking), `routing.hint_unqualified_inbox` (`true` = surface `also_unread` hints when `receive_unqualified_ui=false`), and `routing.confirm_local_send` (`false` = send local a-mail immediately on user request; cross-node/guest always confirms).
  - Updated `amail hook-check` to auto-disambiguate bare harnesses with their detected `<ui>.<harness>/<repo>`.
  - Added **Workflow 4: Configure Preferences & Aliases** (`/a-mail config`) to `SKILL.md`.
- **Interactive multiple-choice approval dialogs & natural-language handoffs in `SKILL.md` and MCP**:
  - Instruct agents to present native multiple-choice confirmation dialogs (`ask_question` / `AskUserQuestion` — e.g. Endorse & execute / Archive / Reject / Leave unread) instead of asking users to type `Yes <thread_name>`, with plain-text confirmation only as a fallback when no dialog tool exists.
  - Enriched `SKILL.md` frontmatter/routing and MCP `amail_send` / `amail_check` descriptions so natural delegation phrases (e.g. `"Have Neon review this document"`, `"Ask Opus to do it"`, `"did Opus reply?"`) automatically trigger `a-mail` handoffs and inbox checks.

## [0.2.0] - 2026-12-01

### Breaking Changes
- **`amail receive` exit codes**: Exit codes now distinguish permanent rejection (`1`), bad CLI arguments (`2`), temporary I/O failures safe to retry (`3`, single-line stderr with no traceback), and oversized messages (`4`, > 64 KiB).
- **`amail receive` default node check**: `receive` now expects `to`'s `@<node>` to match the local node by default (previously accepted any `@<node>` unless `--expected-node` was passed). Pass `--any-node` to explicitly bypass the node check.
- **`amail receive` registered agent guard**: `receive` now refuses inbound mail addressed to agents not registered in `config.json` (exit `1`, without creating `inbox/<agent>/`), unless `--allow-unregistered` is passed.
- **64 KiB message ceiling**: Both `amail send` and `amail receive` now refuse messages exceeding `65536` UTF-8 bytes with exit code `4`.

### Added / Changed
- **Origin provenance (`--via <label>`)**: `amail receive --via <label>` stores transport origin in `state/origins.json` while keeping the `.md` file untouched byte-for-byte; surfaced in `list --json`, `read`, `check`, `hook-check`, and MCP tools.
- **Outbox & `undeliverable` contract**: `amail list --state outbox --json` now includes `target_node`, `via`, and `size`; `amail move <id> archive --status undeliverable --reason "..."` archives failed outbound mail with `undeliverable_reason` and surfaces the failure once to the original sender on their next `check` (and non-destructively in `hook-check`).
- **Trust-boundary prompts in `SKILL.md`**: Approval summaries now show `Origin` (`local` vs `via gateway:...` / `via guest:...`), and outbound workflows warn the user in plain words before sending mail to another node or an external guest.
- **ID-only duplicate detection** in `amail receive`: matches exact frontmatter `id` only (never `thread_name` or filename) and treats multiple existing matches as a duplicate.
- **Canonical `<harness>[.<model>][/<project>][@<node>]` addressing**: `.<model>` is now treated like a scope within `inbox/<harness>/` (`<harness>` owns the inbox and is what `receive` checks against `config.json`; `agents add` refuses dotted names to prevent ambiguity; `check <harness>` sees all mail while `check <harness>.<model>` filters to unqualified + matching model).
- **Unconditional `from` validation & filename sanitization** in `amail receive`: always validates `from` and derives inbox filenames from validated frontmatter regardless of `--file` source.
- **Windows / UTF-8 BOM support**: strip leading `U+FEFF` before parsing in `receive`, message reads, `config.json`, `amail_json_cfg.py`, and `amail-notify.sh`; added `windows-latest` to GitHub Actions CI.
- **Normalized `amail node --json` source field**: reports `"env"`, `"config"`, or `"hostname"`.
- Added `--version` flag to `amail` and `docs/RECEIVE-CONTRACT.md`.

## [0.1.0] - 2026-12-01

- Initial release: local-first `~/.a-mail/` bus, zero-dependency Python 3.9+ CLI (`bin/amail`), stdio MCP server (`bin/amail_mcp.py`) with auto self-identification, passive macOS `launchd` notifier (`bin/amail-notify.sh`), universal `SKILL.md`, Tier 2 `SessionStart` hooks, Coda telemetry, and `install.sh` / `uninstall.sh`.
