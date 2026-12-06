# The Report

When sessions hand work to each other, the questions afterwards are about the traffic as a whole: what was asked, who picked it up, how long each loop took, and who talks to whom. `amail report` answers them offline, from what this machine already holds. It has two front ends over one query layer (`bin/amail_report.py`), so the terminal and the browser give the same answers: a CLI with JSON output, and one self-contained HTML file to explore in a browser.

## What it reads

The report reads the [journal](JOURNAL.md) when it is on and holds records. The journal has every event (sent, delivered, picked up, archived, retracted) at the moment it happened and every version of every message's text, so traces and latencies are exact to the millisecond.

When the journal is off (`journal.enabled` false) or empty, the report reads the bus's own folders (`inbox/`, `processing/`, `outbox/`, `archive/`) instead. A message file holds only its latest state, so the report rebuilds its events from the header stamps (`sent_at`, `picked_up_at`, `archived_at`) and marks them as reconstructed. Mail removed from the archive is absent, and `archived_at` has whole seconds. To report on mail from before the journal began, run `amail journal import` first.

Every result names its `source` (`journal` or `bus`) and carries `notes` saying why. `--source journal|bus` picks one explicitly.

## Commands

| Command | What it shows |
| :--- | :--- |
| `amail report search [TEXT ...] [--limit N] [--bodies]` | Messages oldest first: time, sender, recipient, status, reply latency, subject, id and thread. `--limit` keeps the most recent N. `--bodies` adds each body |
| `amail report thread <id\|name\|message-id> [--bodies]` | One thread's messages and every event in time order, each with the gap since the one before, then each message's pick-up and reply latency |
| `amail report graph [--by address\|harness\|ui\|node] [--dot]` | Who sent to whom: one edge per sender and recipient with its message count and median reply latency. `--dot` prints Graphviz (`amail report graph --dot \| dot -Tsvg > bus.svg`) |
| `amail report stats` | Counts by sender, recipient, harness, UI, node, via, day, status, state and event; latency count, min, median, p90, max and mean; undeliverable, retracted and rejected counts |
| `amail report html [--out FILE.html] [--no-bodies]` | Writes the HTML report (below) and prints its path |

Each command takes `--json`. MCP clients have the read-only `amail_report` tool with `operation` = `search`, `thread` or `stats` and the same filters; `search` returns at most 50 messages unless `limit` says otherwise, and bodies only with `bodies: true`. The graph and the HTML file are CLI only.

### Latency

Each message carries three latencies, in seconds:

| Field | From | To |
| :--- | :--- | :--- |
| `pickup_s` | the message's arrival on this machine | its pick-up (a move to `processing/`, a claim or an invoke) |
| `reply_s` | its arrival | the arrival of its first reply |
| `pickup_to_reply_s` | its pick-up | the arrival of its first reply |

Arrival is the `sent` event for mail sent here and the `delivered` event for mail a transport or relay brought in, so every latency compares two times from this machine's clock. Median and p90 interpolate linearly between ranks.

## Filters

Every command, the MCP tool and the HTML page apply the same filters. Each one narrows the set; a message must pass all of them.

| Filter | Keeps messages |
| :--- | :--- |
| `--text WORDS` (or `search`'s words) | whose subject, body, sender, recipient, id or thread name holds every word, ignoring case |
| `--thread ID\|NAME` | in that thread, by id or by name |
| `--since ISO`, `--until ISO` | sent in that range. A time without a zone is local, and a bare date for `--until` covers that whole day |
| `--harness NAME` | from or to that harness (`claude`, `codex`, `antigravity`, ...) |
| `--ui NAME` | from or to that UI (`t3`, `cli`, `desktop`, ...); `(none)` keeps addresses without a UI |
| `--node NAME` | from or to that node; an address without `@<node>` is this machine's |
| `--address ADDR` | from or to that address. An address without a UI (`claude/my-repo`) matches every UI of its harness, as the bus routes it; `@<node>` and `/<scope>` narrow it further |
| `--via LABEL` | that arrived through that transport or relay (`ssh:laptop`); `local` keeps mail sent on this machine |

The report parses addresses with the CLI's own parser, so `<ui>.<harness>/<scope>@<node>` splits into its parts exactly as delivery does. A harness, UI or node counts a message once in `stats` when either end of it has that value.

## The HTML report

`amail report html` writes one file holding the data and the app. It opens from disk in any current browser, offline, with nothing to install. The default path is `./amail-report-<date>-<time>.html`; `--out` picks another. The filters above, given on the command line, narrow what the file holds.

| View | What it shows |
| :--- | :--- |
| Messages | The newest 1,000 matching messages; a row opens the message with its headers, body and events |
| Threads | Threads by latest activity; one opens as a sequence diagram (one lifeline per participant, one arrow per message) above its event table |
| Graph | Who sent to whom, grouped by address, harness, UI or node, with an edge table; a node click filters to it |
| Stats | Totals, reply and pick-up latency histograms, and bar charts by sender, recipient, harness, UI, node, via, status, state and event |
| Timeline | Messages per day, and each sender's messages over time |

The search box and filters along the top apply to every view, using the same rules as the CLI.

### Privacy

The file holds what the bus holds, so it is as private as the bus:

- **Mode `0600`.** Only you can read it, on macOS and Linux. Windows has no such mode; keep it in a private folder there.
- **No network.** A Content-Security-Policy in the file allows only its own inline script and stylesheet, each by its SHA-256 hash, and sets `default-src 'none'`, so the page cannot fetch, load or send anything.
- **Mail text stays text.** The data sits in an inert JSON block with `<`, `>` and `&` escaped, and the page inserts every subject, address and body as text, so markup in a message never runs.
- **`--no-bodies`** leaves every body out, for a copy to hand to someone else. Headers (addresses, subjects, times, thread names) stay; search in that file covers headers only.

A large bus makes a large file. The file holds at most the 50,000 most recent matching messages, and cuts a body past 200,000 characters; its header says when either limit applied.
