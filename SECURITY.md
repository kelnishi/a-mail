# Security Policy

## Security Model & Guarantees

**a-mail** is designed as a local-first, human-in-the-loop messaging bus between AI coding harnesses:

- **Prompt-injection boundary**: Every incoming a-mail body is framed with `--- BEGIN/END UNTRUSTED A-MAIL BODY ---` delimiters and treated as untrusted data until a human reviews the summary and explicitly approves execution.
- **Passive-only notifications, hooks, and gateways**: OS watchers (`bin/amail-notify.sh`), Tier 2 `SessionStart` hooks (`amail hook-check`), and inbound gateways (`amail receive`) read YAML frontmatter headers only, never pass untrusted bodies to a model, and never spawn an AI harness.
- **Human-authorized, opt-in subagent guardrails**: On-demand headless subagent invocation (`amail invoke` / `amail send --invoke` / MCP `amail_invoke`) is disabled by default (`subagent.enabled: false`), restricted to the permitted local subset of official CLIs (`agy -p`, `claude -p`, `codex exec`, each off until its own `subagent.allow_*` key is set), pipes untrusted briefs strictly over UTF-8 `stdin` (never on `argv`, preventing Windows `cmd.exe` / BatBadBut `CVE-2024-24576` injection and newline truncation), restricts `invoke` to unread `inbox/` messages, asks the calling agent to confirm human approval (`--approved` / `human_approved: true`) for mail it did not send, refuses remote `@<node>` or gateway-delivered (`via`) mail, defaults to read-only modes (`codex --sandbox read-only`, `claude --permission-mode plan`, `agy` read-only prompt; never passing `--dangerously-skip-permissions` or `--sandbox danger-full-access`), sets recursion guards (`AMAIL_NO_INVOKE=1`, `AMAIL_SUBAGENT_DEPTH`), kills the whole runner process tree on timeout or `amail invocation --stop` (signalling only a PID it confirms is that run's worker), and inspects `denied_actions` / `permission_denials`. See [docs/SUBAGENT-POLICY.md](docs/SUBAGENT-POLICY.md).
- **What the approval check is not**: the `from` header is written by the sender and is not authenticated, and `--approved` is supplied by the calling agent. Both depend on a cooperating agent following `SKILL.md` Workflow 2; neither stops a prompt-injected agent with shell access. The enforced boundaries are the opt-in setting, the harness allowlist, the `stdin`-only brief, the read-only defaults, and the refusals listed above.
- **Approval ahead of time**: an endorsement (`amail endorse`, `SKILL.md` Workflow 6) is the owner's approval, given in chat before a request arrives, for work described in their own words. It covers a fixed number of single-use tickets, expires within 7 days, ends at once on `amail endorse --revoke`, cannot be minted inside an a-mail subagent, and starts no harness. A ticket spend takes the sender's derived address, a claimed request is answered to its sender only, and every spend is shown to the project it names. Within one machine an address is stated, not proven; [docs/ENDORSEMENTS.md](docs/ENDORSEMENTS.md#what-an-address-proves) describes what bounds a session that states another. With `--spend-codes`, each ticket also needs a single-use code the owner hands to one session in chat; the bus keeps only salted hashes, and the code never enters a message. An optional mint PIN, set in the owner's terminal, makes every mint need a PIN the owner types in chat.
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
- Bypasses of endorsement guards: claiming without a live ticket, spending one ticket twice, using a revoked or expired endorsement, spending from a stated `--from`, or routing a claimed request's reply anywhere but its sender
- Bypasses of the subagent harness allowlist, opt-in gate (`subagent.enabled` / `subagent.allow_*`), `stdin`-only prompt boundary, read-only defaults, timeout process-tree kill, recursion guard (`AMAIL_NO_INVOKE`), or remote-origin (`via`) block in `bin/amail` or `bin/amail_mcp.py`
