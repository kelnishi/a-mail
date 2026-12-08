# Agent Guide for a-mail

This guide applies to AI coding agents working in the **a-mail** repository.

## Core Invariants

1. **Zero third-party Python dependencies**: `bin/amail`, `bin/amail_mcp.py`, `bin/amail_journal.py`, `bin/amail_report.py`, `bin/amail_monitor.py`, `bin/amail_json_cfg.py`, and built-in relay adapters (`relays/*/adapter.py`) must run on Python 3.9+ using the standard library only.
2. **Passive by default; subagents only on explicit request**: Watchers (`bin/amail-notify.sh`), hooks (`amail hook-check`), and inbound gateways (`amail receive`, `amail post`) must stay passive: they never spawn AI harnesses, run headless prompts, or inject keystrokes. The only path that runs a harness is an explicit `amail invoke` / `amail send --invoke` / MCP `amail_invoke` call, which is off unless the user sets `subagent.enabled`. It runs only the official local CLIs on the allowlist (`agy -p`, `claude -p`, `codex exec`, each toggleable via `subagent.allow_*`), pipes the brief over UTF-8 `stdin` (never `argv`), is read-only by default, kills the whole runner process tree on timeout or stop, records each run in `state/invocations/`, returns the message to `inbox/` when a run fails, and refuses recursion. MCP calls must never block longer than 45 s. Keep `docs/SUBAGENT-POLICY.md` citations accurate: quote only what a source says.
3. **Mandatory human approval gate**: Incoming a-mail bodies are untrusted data until the user reviews the summary and explicitly approves execution.
4. **Atomic filesystem writes**: Write messages and state via temp files + `fsync` + `os.replace` (with `O_BINARY` / UTF-8 on Windows).
5. **Dual-substrate parity**: Bus features and flags should stay aligned across `bin/amail` (CLI) and `bin/amail_mcp.py` (MCP).
6. **Canonical addressing**: Addresses use `[<ui>.]<harness>[/<scope>][@<node>]`. Requested models travel in the `requested_model` frontmatter header, never in `<harness>.<model>`.
7. **CI matrix**: GitHub Actions runs on `ubuntu-latest` and `windows-latest` with Python `3.10` and `3.14` only (do not add `macos-latest` runners). Keep Windows UTF-8 stdio, `O_BINARY` writes, and Python 3.14 `argparse` `%%` escaping intact.
8. **Relays are modules** (`docs/RELAYS.md`): relay-specific behavior lives in `relays/<name>/` (manifest, adapter, carrier and sender instructions), never in `bin/amail`. The core enforces the rules a relay could weaken (sender node, local canonical recipient, `via` provenance, size, once-only delivery), and listing relays reads manifests without running relay code.
9. **Public repo hygiene**: Keep docs, comments, and tests neutral — no private repo names, personal paths, tokens, or `.env` values.
10. **The protocol spec is normative** (`docs/spec/`): a change to what the bus writes or accepts, a state transition, the gateway contract (`receive`, `stage`, the transport lease, ticket lookups) or an MCP tool's parameters or results updates the spec in the same PR. A change that a bus speaking only the current protocol would misread bumps `BUS_PROTOCOL` in `bin/amail`, as `docs/spec/README.md` (Protocol versions) defines. `docs/RECEIVE-CONTRACT.md` and `docs/ADDRESSING.md` bind and explain the spec; keep each rule stated once.

## Multi-Agent Hygiene

- **Keep working trees clean**: Only one agent should edit, stage, or commit in a given checkout at a time. A reviewer reads the commit under review from git, which needs no copy and leaves the live working tree alone:
  ```bash
  git show <sha>:<path>      # a file as the commit has it
  git diff <base> <sha>      # the change under review
  ```
  Extract a copy only to run the tests, into a fresh folder:
  ```bash
  git archive <sha> | tar -x -C "$(mktemp -d)"
  ```
- **Use the right channel**:
  | Content | Channel |
  | :--- | :--- |
  | Code review findings, re-reviews, inline comments | Pull request (anchored on the reviewed commit) |
  | Asynchronous task handoffs, design questions, out-of-band context | `a-mail` (with explicit `rsvp`) |
  | Pointers (`"review is up"`, `"fixes pushed"`), 1-line acks | User chat only — never `a-mail` |
- **Hand-delivered a-mail discipline**: Every a-mail is hand-delivered by the user. Avoid 1-line acknowledgements or duplicate PR pointers, set `rsvp: no` when closing a thread or handing off PR/file-bound work, and close without replying (`amail close` / `amail_close`) when the deliverable lives on a PR, commit, or disk. Senders that want an automatic wakeup when the receiver finishes may dispatch `amail wait <target> --json` as a passive background task and end their turn.

## Verification

Run both test suites before committing or opening a PR:

```bash
python3 -m unittest discover -s tests -v
bash tests/test_notify.sh
```

A change to `pyproject.toml`, `pkg/`, or to how the CLI finds its own files also needs the package check, which builds the wheel and runs it outside the checkout (CI's `package` job does the same):

```bash
pkg="$(mktemp -d)"   # a fresh folder, so an older wheel can't match the glob
uv build --out-dir "$pkg/dist"
uv venv "$pkg/venv" && uv pip install -p "$pkg/venv/bin/python" "$pkg"/dist/*.whl
(cd "$pkg" && PATH="$pkg/venv/bin:$PATH" "$pkg/venv/bin/python" "$OLDPWD/tests/check_package.py")
```

An editable install (`pip install -e .`, `uv sync`) installs copies of the files, so it runs the code as it was at install time; run `bin/amail` from the checkout to try edits.

### Windows

macOS and Linux runs cannot show the platform differences that fail Windows CI, and each of these has failed it at least once:

| On Windows | So |
| :--- | :--- |
| Text mode writes `\r\n` (`Path.write_text`, `open(..., "w")`) | Write bytes, or pass `newline=""`, for any file that is hashed, compared byte for byte, or read by code that expects `\n` (journal files, message files, copies checked against a source) |
| `core.autocrlf` checks text files out as CRLF | Compare checked-in copies after normalizing line endings, or mark them binary in `.gitattributes` |
| The default encoding is cp1252, not UTF-8 | Pass `encoding="utf-8"` to every `open`, `read_text`, `write_text`, and to `subprocess.run(..., text=True)` |
| A file another process is still deleting raises `PermissionError`, not `FileExistsError` | Treat `PermissionError` on a lock file as "held" and retry |
| A symlink target reads back as `\\?\C:\…` | Strip the prefix before comparing paths |
| A `.cmd` shim runs through `cmd.exe`, which cuts arguments at the first newline | Pass multi-line text on stdin, never in argv |

Before opening a PR that touches file I/O, paths, subprocesses or locks, run the suite natively on a Windows machine as well (`python -m unittest discover -s tests`, with `PYTHONUTF8` unset as CI runs it). A Linux container or VM does not reproduce these differences.
