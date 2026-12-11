# CLI reference

Every message is a Markdown file under `~/.a-mail/`, so the `amail` command can do from a terminal anything a session does through the skill or MCP.

## CLI Usage

```bash
# Check & read unread messages in one command
~/.a-mail/bin/amail check claude
~/.a-mail/bin/amail check claude/my-repo   # unscoped claude + my-repo scope only

# Send a new message (atomically) with thread_name and Coda telemetry
~/.a-mail/bin/amail send \
  --from antigravity \
  --to claude/my-repo \
  --thread-name api-schema \
  --subject "Review API schema" \
  --model "Gemini 4 Neon (High)" \
  --tokens-in 14200 \
  --tokens-out 2850 \
  --tokens-cached 9100 \
  --context-usage "38k / 1M (3.8%)" \
  --quota "5h window: 12% used" \
  --body-file /path/to/brief.md

# Reply (inheriting thread_id, thread_name, to, and 'Re:' subject) + archive original in one command
~/.a-mail/bin/amail reply api-schema \
  --from claude/my-repo \
  --body "## Summary\nLooks solid with two minor notes."

# Reject and archive in one command
~/.a-mail/bin/amail reject api-schema --reason "Out of scope"

# Low-level commands
~/.a-mail/bin/amail list                     # this session's own scope + unscoped mail
~/.a-mail/bin/amail list claude              # the whole claude inbox, every scope
~/.a-mail/bin/amail list --all --state all   # every session's mail
~/.a-mail/bin/amail read api-schema          # refuses another session's mail; --all opens it
~/.a-mail/bin/amail move api-schema processing
~/.a-mail/bin/amail move api-schema archive --status completed
~/.a-mail/bin/amail agents
~/.a-mail/bin/amail agents add gemini-cli
~/.a-mail/bin/amail sessions --since 7 --json   # the session addresses this bus has seen
```

## Sessions

`amail agents` lists harness inboxes (`claude`, `codex`), which does not tell anything outside a session which session addresses (`cli.claude/my-repo`) exist on this machine. `amail sessions` lists them, so a gateway that carries mail for the node can announce them and a session elsewhere can address a coding session without its owner typing the address.

- `whoami`, `check`, `send` and `reply` record or refresh the session's own address, with when it was first and last seen (MCP `amail_whoami`, `amail_check`, `amail_send` and `amail_reply` do the same). `whoami` records what it resolves from its `--provider`, `--ui` and `--cwd` hints too, because that is how a client a-mail cannot identify registers. An address given with `--from` or `check <agent>` is not recorded, and neither is an `admin` or node-qualified address.
- The list holds what sessions reported about themselves. It grants nothing and is not evidence of identity: a process that can write the bus can add any name.
- `amail sessions [--since <days>] [--json]` lists them, most recent first; MCP `amail_sessions` returns the same list and writes nothing.
- An entry unseen for 30 days expires, and the list keeps 500 entries, the oldest dropped, so a caller that records enough names can push the others out. Both limits apply when the list is written and when it is read.
- `--since` takes a finite number of days, zero or more; `0` lists the sessions seen this second.
- The record lives in `~/.a-mail/state/sessions.json` and stays on this machine: a-mail sends it nowhere, and only a gateway the owner set up to read it can pass it on.
- A shell that cannot write the bus (a sandbox) or a read-only subagent skips the write, and the command that triggered it succeeds. A home without `state/` (one `amail init` never set up) gets no record either.

## Attachments

`--attach` (repeatable, on `send` and `reply`) names a file or folder for the recipient. To a session on this machine it sends the path, sizes and digests; to another node a transport carries the files, and the recipient reads them under `~/.a-mail/attachments/<id>/`. [RECEIVE-CONTRACT.md](RECEIVE-CONTRACT.md#attachments) has the carry, the name rules and the limits.

```bash
~/.a-mail/bin/amail send --to claude/my-repo@desk --subject "Build output" \
  --body "The failing build and its fixtures." \
  --attach out/build.tar --attach tests/fixtures
```

- **Folders** are walked without following links, and `.git/` is skipped: a repository's history and its `config`, which can hold credentials, are not the work being handed over.
- **Links** are refused, given to `--attach` or found inside a folder, because following one would send whatever it points at.
- **Secret names** are refused, naming the file: `.env` and `.env.*` (except `.env.example` and `.env.sample`), `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa`, `id_ed25519`, `id_ecdsa`, `id_dsa` (their `.pub` files pass), `.netrc`, `.git-credentials`, `credentials`, `credentials.json`, an `.npmrc` with an `_authToken`, `_auth` or `_password` line, and a `.pypirc` with a `password` line in any case. Leave the file out, or have the owner allow its name: `amail config set attachments.allow_names '[".env"]'`. This is a name check with two small content checks, not a scan.
- **Limits** are `attachments.max_bytes` (1 GiB) and `attachments.max_files` (10,000) per message; a send or reply over either exits `4`.
- **Tickets.** A request with attachments spends a ticket only from an endorsement minted with `--accept-attachments` ([ENDORSEMENTS.md](ENDORSEMENTS.md#attachments)).

`check` and `read` list a message's attachments inside its untrusted-content boundary. A received file is data from another machine: opening, running or applying it waits for the owner's approval, as acting on a body does. A reply that refers to one names its `origin_path`, the sender's own path, so nothing travels back.

## Tickets From Hosted Sessions

Mail from a hosted bus spends no ticket until the owner allows it for that bus. A host that admits each session by hand can say which session wrote a message, and the switch trusts that admission ([ENDORSEMENTS.md](ENDORSEMENTS.md#hosted-sessions)).

```bash
~/.a-mail/bin/amail hosted allow-spends hosted-a   # says what it enables; --mint-pin <pin> where one is set
~/.a-mail/bin/amail hosted                          # which hosted buses' admitted sessions may spend
~/.a-mail/bin/amail hosted deny-spends hosted-a
```

An allowed bus's admitted session spends a ticket whose spender matches it, as mail from another node does: `claude/my-repo@any` serves `cli.claude/my-repo@cloud-08bdbfaaaa6c41e2`. Mail whose sender names a node this bus knows from another origin is forged and spends nothing. `amail config set hosted.spends_from` is refused, and no MCP tool changes the setting. Without a mint PIN, a session with a shell can run `allow-spends` too.

## Subagent Runs

```bash
# Opt in once: the master switch, then each harness you want runnable (all off by default)
~/.a-mail/bin/amail config set subagent.enabled true
~/.a-mail/bin/amail config set subagent.allow_antigravity true
~/.a-mail/bin/amail config set subagent.allow_claude true
~/.a-mail/bin/amail config set subagent.allow_codex true

# Send and immediately invoke (read-only by default; works for neon/agy, opus/claude, codex/gpt)
~/.a-mail/bin/amail send --to neon  --subject "Review auth diff" --body "Inspect /abs/path/auth.py" --invoke --json
~/.a-mail/bin/amail send --to opus  --subject "Schema check"     --body "Inspect /abs/path/schema.sql" --invoke --json
~/.a-mail/bin/amail send --to codex --subject "Parser edge cases" --body "Inspect /abs/path/parser.py" --invoke --json

# Or invoke an existing unread local inbox message you sent (pass --approved after Workflow 2 review for other sessions' mail)
~/.a-mail/bin/amail invoke auth-review --json

# Run it in the background instead, then wait for the reply (or let it arrive while you work)
~/.a-mail/bin/amail send --to neon --subject "Long review" --body "..." --invoke --background --json
~/.a-mail/bin/amail wait long-review --json        # exit 0 replied, 7 if the run failed or was stopped, 8 if the owner poked it
~/.a-mail/bin/amail invocation long-review --stop  # stop it; the message goes back to the inbox

# Independently disable any harness at any time if vendor policy changes
~/.a-mail/bin/amail config set subagent.allow_claude false
```

**Background runs.** `--background` (CLI) and the MCP default start the run in a detached worker and return at once. The run is recorded in `~/.a-mail/state/invocations/<id>.json` (status `running`, `succeeded`, `failed`, or `stopped`); `amail invocation <id>` / `amail_invocation` reads it, and `--stop` / `stop: true` stops it. A run that fails, is stopped, or whose worker dies puts the message back in `inbox/`, and a waiting `amail wait` / `amail_wait` wakes with `invocation_failed` (CLI exit `7`). Over MCP, `amail_invoke` and `amail_send(invoke=true)` never hold the call open for longer than `timeout_ms` (at most 45 s, with `mode: "wait"`), because MCP clients time out long tool calls. Their result's `mode` says how the run's process runs (always `background` over MCP), and `call_mode` echoes the `async` or `wait` the call asked for.

## The Journal

```bash
~/.a-mail/bin/amail journal status                      # on or off, records, gaps, and "head: <seq> <hash>" to keep elsewhere
~/.a-mail/bin/amail journal verify --anchor <hash>      # exit 1 naming the first record edited, removed or reordered, or a missing anchor
~/.a-mail/bin/amail journal list --thread thr_1a2b3c    # what happened to a thread, oldest first
~/.a-mail/bin/amail journal export --out ~/journal-2026-12.zip --since 2026-12-01
~/.a-mail/bin/amail journal import                      # backfill from mail already on the bus
```

[docs/JOURNAL.md](JOURNAL.md) has the record format, the hash chain, and what the chain does not prove.

## Cleaning Up the Bus

```bash
~/.a-mail/bin/amail cleanup                                   # preview: what would go, what stays and why; changes nothing
~/.a-mail/bin/amail cleanup --yes                             # orphaned state, ended endorsements, oversized logs, leftover attachments
~/.a-mail/bin/amail cleanup --archive-inbox-older-than 60     # also archive unread inbox mail older than 60 days
~/.a-mail/bin/amail cleanup --prune-archive-before 2026-06    # also delete archive months the journal holds in full
~/.a-mail/bin/amail cleanup --no-logs --endorsement-days 7    # skip a category, or change a default
```

[docs/CLEANUP.md](CLEANUP.md) lists what each category removes and what it always keeps.

## The Report

What went through the bus, offline: the journal when it is on, the bus's folders otherwise. Every command takes `--text`, `--thread`, `--since`, `--until`, `--harness`, `--ui`, `--node`, `--address`, `--via` and `--json`.

```bash
~/.a-mail/bin/amail report search parser --harness codex --since 2026-12-01   # messages holding every word, oldest first
~/.a-mail/bin/amail report thread review-this                                # every event in order, with pick-up and reply latencies
~/.a-mail/bin/amail report graph --by harness --dot | dot -Tsvg > bus.svg     # who sent to whom
~/.a-mail/bin/amail report stats --until 2026-12-05                          # counts, latency median and p90, undeliverable, retracted
~/.a-mail/bin/amail report html --no-bodies --out ~/bus.html                 # one offline page with every view, mode 0600
```

[docs/REPORT.md](REPORT.md) has the filters, how latency is measured, and the HTML file's privacy properties.

## The Monitor

The bus's present state, redrawn live, and the owner's actions on it as the bus administrator, `admin`. Each action is journaled before it is made.

```bash
~/.a-mail/bin/amail monitor                                        # redraw every 2 s until Ctrl-C; --once for one frame, --json for JSON
~/.a-mail/bin/amail monitor --web                                  # the same view at http://127.0.0.1:PORT/?t=TOKEN
~/.a-mail/bin/amail monitor send --to claude/my-repo --subject "Status?" --body "Where are we?"
~/.a-mail/bin/amail monitor edit review-this --body-file fixed.md  # marked edited_by: admin; the journal keeps the text before
~/.a-mail/bin/amail monitor delete review-this                     # preview; --yes deletes, and the journal keeps the text
~/.a-mail/bin/amail monitor archive review-this --reason "Out of date"
~/.a-mail/bin/amail monitor poke review-this --note "Go ahead without the review."   # the wait returns event poked, exit 8
~/.a-mail/bin/amail monitor tickets                                # open endorsements; extend ID --expires 1d, revoke ID
```

[docs/MONITOR.md](MONITOR.md) has what a frame shows, the admin identity rules, each action's journal record, how a poke reaches a wait, and the web page's protections.
