# Changelog

All notable changes to **a-mail** are documented in this file.

## [Unreleased]

### Added / Changed
- **Automatic harness/wrapper disambiguation (`amail whoami` & MCP `amail_whoami`)**:
  - Added CLI `amail whoami [--provider <harness>] [--cwd <dir>] [--json]` sharing the same identity resolver as MCP `amail_whoami`.
  - Composes `<host>.<provider>/<repo>` automatically inside multi-agent control planes such as **T3 Code** (e.g., `t3code.antigravity/a-mail` vs `t3code.claude/a-mail`), isolating wrapped sessions both from standalone harnesses (`inbox/t3code/` vs `inbox/antigravity/`) and from sibling providers inside T3 Code—while ignoring ambiguous server-wide env vars like `CLAUDE_AGENT_SDK_VERSION` under a wrapper.
  - Changed `install.sh` / `bin/amail_json_cfg.py` MCP config entries from `AMAIL_AGENT` to soft fallback `AMAIL_DEFAULT_AGENT` so importing another harness's MCP config never masks the active client; explicit `AMAIL_AGENT` still takes top priority.
  - Updated `SKILL.md` to use `amail whoami --provider <harness>` / `amail_whoami` first instead of guessing from a static harness table.
- **Auto-expand omitted recipient `/<scope>` on `send`**: when sending from a scoped `<self>` (e.g., `antigravity/a-mail`) to a recipient without `/<scope>` (e.g., `t3code.antigravity` or `claude@gpu-box`), `amail send` and MCP `amail_send` now automatically assume the sender's project scope (`t3code.antigravity/a-mail`, `claude/a-mail@gpu-box`); pass `--broadcast` / `broadcast: true` to send an explicit unscoped broadcast (and inherited `reply` targets keep the parent's exact address).
- **Model & harness recipient aliases + `requested_model` header (`amail aliases`)**: built-in aliases (`Opus`, `Sonnet`, `Haiku`, `Fable`, `Neon`, `Gemini`, `GPT`, `o3`, `agy`, `cc`, `t3`) and custom `config.json["aliases"]` expand automatically on `send` (including dotted forms like `t3.agy` and `t3.opus`) and populate `requested_model` in message frontmatter, `read`, `check`, and `list --json`.
- **Configurable routing preferences (`amail config`) & cross-inbox hints**:
  - Added `amail config [get|set|reset <key> [value]]` managing `config.json` preferences with reasonable defaults: `routing.inherit_scope` (`true`), `routing.inherit_host` (`false` = explicit `t3.` prefix; set `true` to inherit `<host>.` automatically with `--standalone` / `standalone: true` opt-out), and `routing.hint_unqualified_inbox` (`true` = keep `<host>.<provider>` isolation strict while surfacing `also_unread` hints if unread mail is sitting in standalone `<provider>/<scope>`).
  - Updated `amail hook-check` to auto-disambiguate bare providers inside control-plane wrappers (e.g., `t3code.claude/<repo>`).
  - Added **Workflow 4: Configure Preferences & Aliases** (`/a-mail config`) to `SKILL.md` so agents can inspect and guide users through setting up routing and alias preferences.
- **Interactive multiple-choice approval dialogs in `SKILL.md`, `amail_check`, and `hook-check`**: instruct agents to present native multiple-choice confirmation dialogs (`ask_question` / `AskUserQuestion` — e.g. Endorse & execute / Archive / Reject / Leave unread; Send / Edit draft / Cancel) instead of asking users to type `Yes <thread_name>`, with plain-text confirmation only as a fallback when no dialog tool exists.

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
