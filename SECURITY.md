# Security Policy

## Security Model & Guarantees

**a-mail** is designed as a local-first, human-in-the-loop messaging bus between AI coding harnesses:

- **Prompt-injection boundary**: Every incoming a-mail body is framed with `--- BEGIN/END UNTRUSTED A-MAIL BODY ---` delimiters and treated as untrusted data until a human reviews the summary and explicitly approves execution.
- **Passive-only notifications, hooks, and gateways**: OS watchers (`bin/amail-notify.sh`), Tier 2 `SessionStart` hooks (`amail hook-check`), and inbound gateways (`amail receive`) read YAML frontmatter headers only, never pass untrusted bodies to a model, and never spawn an AI harness.
- **Human-authorized, opt-in subagent guardrails**: On-demand headless subagent invocation (`amail invoke` / `amail send --invoke` / MCP `amail_invoke`) is disabled by default (`subagent.enabled: false`), restricted exclusively to unmodified local Google Antigravity (`agy -p`, permitted under Google Antigravity Terms Section 6, effective Dec 1, 2026), warns and rejects `claude` under Anthropic's Consumer Terms of Service, refuses remote `@<node>` or gateway-delivered (`via`) mail, enforces read-only prompts by default (never passing `--dangerously-skip-permissions`), sets recursion guards (`AMAIL_NO_INVOKE=1`, `AMAIL_SUBAGENT_DEPTH`), and checks `denied_actions` in `agy` JSON output. See [docs/SUBAGENT-POLICY.md](docs/SUBAGENT-POLICY.md).
- **No secrets in mail**: `SKILL.md` forbids placing API keys, passwords, bearer tokens, or `.env` values in a-mail subjects or bodies.
- **Input validation**: Agent IDs, scopes, node names, thread names, and message IDs are strictly validated against path traversal (`..`, `/`, `\`).
- **Injection-safe macOS notifications**: Untrusted frontmatter strings are passed via `argv` to `osascript`, never interpolated into AppleScript source.
- **Private config permissions**: `install.sh` and `uninstall.sh` preserve existing file permissions (such as `0600` on `~/.claude.json`), create new config files as `0600`, and write a one-time `0600` `.a-mail.bak` backup before editing.

---

## Reporting a Vulnerability

Please report security issues privately through **GitHub Security Advisories** on this repository (`https://github.com/kelnishi/a-mail/security/advisories/new`) rather than opening a public issue.

### In Scope
- Path traversal or arbitrary file read/write via `bin/amail`, `bin/amail_mcp.py`, `bin/amail_json_cfg.py`, or `install.sh`
- Shell or AppleScript injection in `bin/amail-notify.sh` or installer scripts
- Config permission downgrades or credential exposure in harness config rewrites
- Bypasses of the untrusted-body boundary or mandatory human approval gate in `SKILL.md` or `amail hook-check`
- Bypasses of the subagent harness ToS policy (`claude` rejection), opt-in gate (`subagent.enabled`), recursion guard (`AMAIL_NO_INVOKE`), or remote-origin (`via`) block in `bin/amail` or `bin/amail_mcp.py`
