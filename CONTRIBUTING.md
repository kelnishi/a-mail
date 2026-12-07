# Contributing to a-mail

Thank you for your interest in contributing to **a-mail**! This project aims to stay lightweight, portable, and strictly respectful of both human-in-the-loop safety and consumer-plan Terms of Service.

---

## Core Design Principles

Please keep these invariants in mind when proposing changes:

1. **Zero third-party runtime dependencies**: `bin/amail` and `bin/amail_mcp.py` must run on Python 3.9+ using the standard library only.
2. **Passive by default; subagents only on explicit request**: Watchers, hooks, notifiers, and `amail receive` must **never** spawn AI harnesses or inject keystrokes into another agent's window. Explicit headless subagent invocation (`amail invoke` / `amail send --invoke`) is off by default (`subagent.enabled: false`), limited to the allowlisted official CLIs (`agy -p`, `claude -p`, `codex exec`), pipes briefs over UTF-8 `stdin` (never `argv`), and keeps per-harness toggles and read-only defaults. See [docs/SUBAGENT-POLICY.md](docs/SUBAGENT-POLICY.md) for the quoted vendor terms and citations.
3. **Mandatory human approval gate**: Incoming a-mail bodies are always treated as untrusted input until a human reviews the summary and explicitly approves action.
4. **Atomic filesystem operations**: Always write via temp files (`.tmp.*` + `fsync` + `os.replace`) so file watchers and gateways never observe half-written messages.
5. **Dual-substrate parity**: Features added to the core bus should stay consistent across both the CLI (`bin/amail`) and the stdio MCP server (`bin/amail_mcp.py`).

---

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `bin/amail` | Deterministic Python 3.9+ CLI helper (`check`, `reply`, `reject`, `send`, `list`, `read`, `move`, `receive`, `node`, `agents`, `count`, `hook-check`, `mcp`, `setup`, `uninstall`) |
| `bin/amail_mcp.py` | Zero-dependency JSON-RPC 2.0 stdio MCP server with session self-identification |
| `bin/amail_journal.py` | The journal's hash chain: append, verify, list and export ([docs/JOURNAL.md](docs/JOURNAL.md)) |
| `bin/amail-notify.sh` | Passive macOS frontmatter-parsing notifier (`launchd` `WatchPaths` / `fswatch`) |
| `skills/a-mail/` | The canonical skill, `SKILL.md` with its `references/`, which setup links into AI coding harnesses. It has a folder of its own so that `npx skills add kelnishi/a-mail` installs the skill and nothing else; `plugin/skills/a-mail/` is a copy that `packaging/build_plugin.py` writes |
| `install.sh` / `uninstall.sh` | Development install from a checkout: each finds Python 3.9+ and runs `amail setup` / `amail uninstall` from `bin/amail` |
| `templates/` | Default `config.json` and `launchd` `.plist` templates |
| `pyproject.toml`, `pkg/amail/` | The `a-mail-agents` Python package (command `amail`). A wheel maps `bin/amail` to `amail/cli.py` and puts `skills/`, `relays/`, `templates/` and `transports/` beside it, so the repository keeps one layout for checkouts and packages |
| `packaging/homebrew-tap/` | The Homebrew tap's formula, its daily update workflow and the script it runs; the source of `kelnishi/homebrew-tap` |
| `tests/` | Unit and integration test suites (`test_amail.py`, `test_mcp.py`, `test_journal.py`, `test_notify.sh`), and `check_package.py`, which checks an installed wheel |

---

## Local Development & Testing

All tests run in isolated temporary directories (`AMAIL_HOME` overridden) and never modify your live `~/.a-mail/` bus.

```bash
git clone https://github.com/kelnishi/a-mail.git
cd a-mail

# Run CLI and stdio MCP unit/integration tests
python3 -m unittest discover -s tests -v

# Run notifier, frontmatter parsing, and isolated installer tests
bash tests/test_notify.sh
```

GitHub Actions runs the Python unit tests on `ubuntu-latest` and `windows-latest`, and runs `tests/test_notify.sh` on `ubuntu-latest` (which covers steps 1–5 and 7–8). Step 6 of `tests/test_notify.sh` (macOS LaunchAgent `.plist` validation) runs locally on macOS rather than in CI to avoid macOS runner billing multipliers.

To test your changes against your local installation, run:

```bash
./install.sh
```

`install.sh` runs `amail setup` from your checkout. It is idempotent and preserves existing `~/.a-mail/config.json`, hooks, and MCP server entries. `tests/test_setup.py` covers setup and uninstall; `tests/test_notify.sh` runs `install.sh` and `uninstall.sh` end to end.

---

## Pull Request Checklist

- Keep PRs focused on a single feature, bug fix, or platform improvement.
- Add or update tests in `tests/test_amail.py`, `tests/test_mcp.py`, or `tests/test_notify.sh`.
- Update `skills/a-mail/SKILL.md` and `README.md` if you add or change CLI flags, MCP tools, or address formats.
- Verify no personal paths, tokens, or `.env` values appear in your diff.
- Ensure all test suites pass cleanly before opening a PR.

---

## Releasing

A version tag on a commit in `main` publishes that version through `.github/workflows/release.yml`. The first release needs three things set up once:

- **PyPI:** a pending trusted publisher for the project `a-mail-agents`: owner `kelnishi`, repository `a-mail`, workflow `release.yml`, environment `pypi`. The `pypi` environment exists in this repository's settings.
- **The tap:** `kelnishi/homebrew-tap`, holding the files in `packaging/homebrew-tap/`.
- **The tap's first run:** after the first release reaches PyPI, run the tap's **Update a-mail** workflow by hand; until then its formula names a placeholder and `brew install` fails.

Each release:

1. Merge the release's PR with `VERSION` in `bin/amail` and a `## [x.y.z]` section in `CHANGELOG.md`.
2. Tag the merge commit and push the tag: `git tag vX.Y.Z <sha>` then `git push origin vX.Y.Z`.
3. The workflow checks that the tag matches `VERSION`, is on `main` and has a CHANGELOG section, builds and checks the package, publishes it to PyPI through trusted publishing, and creates the GitHub Release.
4. Run the tap's **Update a-mail** workflow by hand with the release's version (`gh workflow run update-a-mail.yml -R kelnishi/homebrew-tap -f version=X.Y.Z`) to pick the release up at once. With the version named, the run waits for PyPI to serve that release; PyPI's CDN can answer with the previous version for some minutes after a release. The daily schedule reads the newest version, but GitHub turns a schedule off after 60 days without activity in the repository, so a release after a quiet stretch needs the manual run.

The tap's files live in `packaging/homebrew-tap/`; copy a change there into the tap repository. `tests/test_release.py` covers the formula updater and the release-notes extraction.

---

## Security Issues

If you discover a path-traversal bug, shell/AppleScript injection issue, or prompt-injection bypass in `amail`, `amail-notify.sh`, or `SKILL.md`, please report it privately via GitHub Security Advisories on this repository rather than opening a public issue.
