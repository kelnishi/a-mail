# Changelog

All notable changes to **a-mail** are documented in this file.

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
