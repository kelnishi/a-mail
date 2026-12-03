# Subagent Invocation Policy & Safety Rationale

**Status:** Opt-in (`subagent.enabled: false` by default)  
**Supported opt-in runners:** Unmodified official CLIs for **Antigravity (`agy -p`)**, **Claude Code (`claude -p`)**, and **Codex (`codex exec`)** — each individually toggleable (`subagent.allow_antigravity`, `subagent.allow_claude`, `subagent.allow_codex`)  
**Unsupported custom harnesses:** Rejected by project policy until explicitly documented and allowlisted

---

## 1. Why `a-mail` Separates Passive Delivery from On-Demand Subagent Invocation

Historically, `a-mail` prohibited all harness spawning for **two distinct reasons**:

1. **Consumer-plan Terms of Service compliance** — Avoiding unauthorized credential extraction, raw-model proxying, or account pooling against consumer AI subscriptions.
2. **Human-in-the-loop security (prompt-injection boundary)** — Preventing untrusted inbox or remote-gateway messages from automatically triggering code execution or infinite agent loops.

All three major coding-agent vendors explicitly document and permit **a strict subset** of headless local CLI delegation under individual consumer subscriptions: invoking the **official, unmodified CLI binary** (`agy -p`, `claude -p`, `codex exec`) locally on your own machine for discrete individual tasks, while letting that CLI manage its own authentication, system prompt, and tools. What remains prohibited across every vendor is credential/OAuth extraction, raw-model proxying, account sharing/pooling, reselling, and unattended multi-user automation.

Reason #2 (the **human approval gate**) remains unchanged. Accordingly, `a-mail` enforces a strict split:

| Path / Surface | Behavior | Why |
| :--- | :--- | :--- |
| `bin/amail-notify.sh` (OS watcher) | **Strictly passive — never spawns** | Security invariant: untrusted mail landing on disk must never auto-execute. |
| `amail hook-check` (`SessionStart` hook) | **Strictly passive — header-only** | Security invariant: lifecycle hooks never read bodies or spawn agents. |
| `amail receive` (external gateway) | **Strictly passive — never spawns** | Security invariant: remote/guest mail is untrusted and requires Workflow 2 human review. |
| `amail send --invoke` / MCP `amail_send(invoke=true)` | **Opt-in (`subagent.enabled: true`), `antigravity`, `claude`, `codex`** | The user's active session authored the outbound brief; local-only, stdin-piped, read-only by default. |
| `amail invoke <id>` / MCP `amail_invoke` | **Opt-in (`subagent.enabled: true`), `inbox/` only, sender-verified** | Invokes an unread local `inbox/` message. If written by another local session, requires explicit human approval (`--approved` / `human_approved: true`) after summarizing via Workflow 2. |

---

## 2. Per-Harness Policy, Permitted Subset & Primary Citations

### Google Antigravity (`antigravity` / `agy` / `neon` / `gemini`) — **Permitted (Opt-In)**

* **Permitted subset:** Invoking the unmodified official `agy` binary in headless print mode (`agy -p ... --output-format json --print-timeout <N>s`) on the user's machine using locally cached keyring auth, passing a scoped task prompt (not raw chat history or tool schemas) so Antigravity runs its own agent loop, system prompt, and tools.
* **Prohibited (blocked by design):** Raw-model proxying, modifying the Antigravity runtime, extracting/replaying OAuth tokens, and sharing/pooling individual subscription quota.
* **Primary Citations:**
  * **Google Antigravity Additional Terms of Service (Section 6, updated Dec 1, 2026):** `https://antigravity.google/terms` — Explicitly permits using the unmodified Antigravity harness as a tool or subagent from another harness via headless CLI mode or ACP; prohibits raw-model proxying, runtime modification, OAuth extraction, and account sharing; clarifies Antigravity-only suspension scope and appeal path.
  * **Google Antigravity FAQ (updated Dec 1, 2026):** Explicitly cites `agy -p` as a permitted headless CLI example (including from another harness) and directs developers to a Gemini API key for direct third-party model access outside Antigravity.
  * **Antigravity CLI Headless Mode Documentation:** `https://antigravity.google/docs/cli/headless/` — Documents `agy -p` / `--print`, cached keyring auth, `--output-format json`, `--model`, `--print-timeout`, `denied_actions` permission handling, and exit codes.

### Anthropic Claude Code (`claude` / `opus` / `sonnet` / `haiku` / `fable` / `cc`) — **Permitted (Opt-In, Subject to Pause Notice)**

* **Permitted subset:** Invoking the unmodified official `claude` binary in headless print mode (`claude -p ... --output-format json [--permission-mode plan]`) for ordinary individual local workflows, letting `claude` manage its own local authentication.
* **Prohibited (blocked by design):** Altering/patching the Claude Code binary, extracting/storing/replaying Claude.ai credentials or session tokens, raw-model proxying, or pooling/reselling subscription access for end users.
* **Policy-change guardrail:** Anthropic's June 15, 2026 allowance is explicitly framed as a *pause* on previously announced Agent SDK billing changes. If Anthropic updates subscription limits, disable Claude subagent invocation immediately with `amail config set subagent.allow_claude false` (and use an `ANTHROPIC_API_KEY` or passive hand-delivered `a-mail`).
* **Primary Citations:**
  * **Anthropic Consumer Terms of Service (Effective Oct 8, 2025 — Section 3, Prohibited Use #7):** `https://www.anthropic.com/legal` — Prohibits automated/non-human access *"Except when you are accessing our Services via an Anthropic API Key or where we otherwise explicitly permit it."*
  * **Claude Help Center — "Use the Claude Agent SDK with your Claude plan" (Updated June 15, 2026):** `https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan` — Explicitly confirms the carve-out: *"We've paused the previously-announced changes to Claude Agent SDK usage. For now, nothing has changed: Claude Agent SDK, `claude -p`, and third-party app usage still draw from your subscription limits."*
  * **Claude Code Documentation — Legal and Compliance:** `https://code.claude.com/docs/en/legal-and-compliance` — Requires running the unmodified official Claude Code binary as published by Anthropic, prohibits collecting/storing/intermediating Claude.ai credentials or session tokens, limits Pro/Max/Ultra plans to ordinary individual usage, and bans reselling or intermediating subscription usage for end users.

### OpenAI Codex CLI (`codex` / `gpt` / `o3`) — **Permitted (Opt-In)**

* **Permitted subset:** Invoking the local Codex CLI in non-interactive mode (`codex exec --sandbox read-only --json -`) for individual local subagent workflows using your own local ChatGPT login (metered against your shared 5-hour rolling window and weekly cap) or `CODEX_API_KEY` / `OPENAI_API_KEY`.
* **Prohibited (blocked by design):** Sharing/pooling ChatGPT accounts, proxying a single subscription for multiple users, circumventing rate limits, or scraping ChatGPT web interfaces. For unattended CI/CD automation, OpenAI recommends a metered API key (`CODEX_API_KEY` / `OPENAI_API_KEY`) rather than consumer browser auth.
* **Primary Citations:**
  * **OpenAI Terms of Use ("What you cannot do" & "Registration"):** `https://openai.com/policies/row-terms-of-use/` — Prohibits sharing account credentials, modifying/reselling Services, and *"Automatically or programmatically extract[ing] data or Output"*.
  * **OpenAI Codex Documentation — Non-interactive mode (`codex exec`):** `https://learn.chatgpt.com/docs/non-interactive-mode` — Explicitly documents `codex exec` for running Codex in scripts, pipelines, and piping output into other tools, along with `--sandbox` modes (`read-only`, `workspace-write`).
  * **OpenAI Codex CLI GitHub Discussion (#8338):** `https://github.com/openai/codex/discussions/8338` — OpenAI maintainer confirmation that Codex CLI is Apache-licensed and may be used/modified for personal use, subject to OpenAI's Terms of Use (no reselling, pooling accounts, proxying multiple users, or bypassing rate limits).

### Custom / Unlisted Harnesses — **Unsupported (Project Policy)**

As an `a-mail` project policy, harnesses outside the three explicitly documented, allowlisted runners (`antigravity`, `claude`, `codex`) are rejected for `--invoke` / `amail invoke`. Send standard passive `a-mail` instead.

---

## 3. Enforced Operational & Security Guardrails

Every invocation in `bin/amail` (`_preflight_send_invoke` and `_invoke_core`) enforces these guardrails in code:

1. **Master opt-in + per-harness toggles (`subagent.enabled: false`):** Nothing executes unless the user enables `subagent.enabled=true` and passes `--invoke` / calls `amail invoke` / MCP `amail_invoke`. Each runner can be independently disabled (`subagent.allow_antigravity`, `subagent.allow_claude`, `subagent.allow_codex`).
2. **Untrusted brief piped over UTF-8 `stdin` (never on `argv`):** All three runners receive the scoped a-mail task brief via UTF-8 `stdin` (closed immediately with EOF, preventing `codex exec` stdin hangs), while `argv` carries only a constant, safe single-line ASCII instruction and validated flags (`--model` validated against `^[A-Za-z0-9._:/@-]{1,128}$`). This eliminates Windows `.cmd`/`.bat` newline truncation, BatBadBut (`CVE-2024-24576`) `cmd.exe` injection, and the Windows 32,767-character command-line ceiling.
3. **Read-only by default & no dangerous bypass flags:**
   * `codex exec` pins `--sandbox read-only` by default (`--sandbox workspace-write` with `--no-read-only`; **never** `--sandbox danger-full-access`).
   * `claude -p` passes `--permission-mode plan` by default (**never** `--dangerously-skip-permissions`).
   * `agy -p` includes explicit read-only prompt constraints and inspects `denied_actions` (**never** `--dangerously-skip-permissions`); actual tool enforcement rests on `agy`'s own headless permission policy.
4. **Mandatory `denied_actions` / `permission_denials` inspection:** Headless CLIs cannot prompt interactively and may auto-deny unapproved tool calls while returning success. `a-mail` parses `denied_actions` (`agy`) and `permission_denials` (`claude`), warns on `stderr` (CLI), sets `"has_denied_actions": true`, prepends a warning callout in the auto-posted `amail reply`, and records denials in `## Coda`.
5. **Sender ownership & human approval gate (`inbox/` only):** `amail invoke` / MCP `amail_invoke` accepts **unread `inbox/` messages only** (never hijacking `processing/`, `archive/`, or `outbox/`). If the caller does not match the message's `from` sender, invocation is refused unless explicit human approval is confirmed (`--approved` on CLI / `human_approved: true` on MCP, only after presenting the Workflow 2 summary).
6. **Local-only & origin-checked:** Refuses remote `@<node>` recipients and any inbound gateway message with external transport provenance (`via` in `state/origins.json`).
7. **Recursion guard:** Spawned subagents inherit `AMAIL_NO_INVOKE=1` and `AMAIL_SUBAGENT_DEPTH=1`, blocking nested subagent spawning or loops.
8. **Lossless error reporting & recovery:**
   * If a runner fails or times out, `a-mail` restores any claimed message from `processing/` back to `inbox/<harness>/` (and includes a sandbox hint for `agy` when stderr indicates `~/.gemini/` / local-port blocking).
   * With `--no-reply` / `no_reply: true`, `a-mail` never moves the message out of `inbox/`.
   * If `amail send --invoke` succeeds in writing the message but the subsequent invocation fails, `amail` outputs the sent message metadata plus `invocation_error` and exits with code **`7`** (and MCP `amail_send` returns the sent payload with `invocation_error`), so callers can tell *"sent, not invoked"* apart from *"not sent"* without retrying a duplicate.

---

## 4. Usage

```bash
# 1. Opt in once (disabled by default)
~/.a-mail/bin/amail config set subagent.enabled true

# Optional: disable a specific harness or tune binary/model/timeout
~/.a-mail/bin/amail config set subagent.allow_claude false   # if Anthropic changes pause policy
~/.a-mail/bin/amail config set subagent.timeout 300
~/.a-mail/bin/amail config set subagent.agy_bin agy
~/.a-mail/bin/amail config set subagent.claude_bin claude
~/.a-mail/bin/amail config set subagent.codex_bin codex

# 2. Send and immediately invoke (read-only by default; works for neon/agy, opus/claude, codex/gpt)
~/.a-mail/bin/amail send --from cli.claude/my-repo --to neon \
  --thread-name auth-review --subject "Review auth middleware" \
  --body "Inspect /abs/path/to/auth.py for edge cases." --invoke --json

~/.a-mail/bin/amail send --from gemini.antigravity/my-repo --to opus \
  --thread-name schema-check --subject "Second opinion on schema" \
  --body "Review /abs/path/to/schema.sql." --invoke --json

~/.a-mail/bin/amail send --from cli.claude/my-repo --to codex \
  --thread-name diff-check --subject "Inspect parser edge cases" \
  --body "Check /abs/path/to/parser.py." --invoke --json

# 3. Invoke an existing unread local inbox message you sent (or pass --approved after Workflow 2 review)
~/.a-mail/bin/amail invoke auth-review --json
```

> **Sandbox note (`agy`):** `agy` requires binding a local port and writing state/logs under `~/.gemini/`. If your calling harness runs shell commands inside a strict Bash sandbox, run `amail invoke` / `amail send --invoke` outside the sandbox or call the host-side MCP server (`amail_invoke` / `amail_send(..., invoke=true)`).
