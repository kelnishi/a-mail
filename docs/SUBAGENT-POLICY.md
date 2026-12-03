# Subagent Invocation Policy & Safety Rationale

**Status:** Opt-in (`subagent.enabled: false` by default)  
**Permitted runner:** Unmodified Google Antigravity CLI (`agy -p`) for `antigravity` targets only  
**Forbidden runner:** `claude` (warned and rejected while Anthropic's Consumer Terms of Service prohibit third-party subscription routing)

---

## 1. Why `a-mail` Separates Passive Delivery from On-Demand Subagent Invocation

Historically, `a-mail` prohibited all harness spawning for **two distinct reasons**:

1. **Consumer-plan Terms of Service compliance** — Avoiding unauthorized third-party OAuth reuse or raw-model proxying against consumer AI subscriptions.
2. **Human-in-the-loop security (prompt-injection boundary)** — Preventing untrusted inbox or remote-gateway messages from automatically triggering code execution or infinite agent loops.

On **December 1, 2026**, Google updated the Antigravity Terms of Service and FAQ to explicitly permit invoking the unmodified `agy` CLI as a headless subagent (`agy -p`) from external harnesses under an individual subscription. That resolves reason #1 **for Antigravity specifically**, while leaving reason #1 **unresolved for Claude consumer subscriptions** and leaving reason #2 **completely unchanged**.

Accordingly, `a-mail` adopts an **explicit, per-harness, human-authorized opt-in model**:

| Path / Surface | Behavior | Why |
| :--- | :--- | :--- |
| `bin/amail-notify.sh` (OS watcher) | **Strictly passive — never spawns** | Security invariant: untrusted mail landing on disk must never auto-execute. |
| `amail hook-check` (`SessionStart` hook) | **Strictly passive — header-only** | Security invariant: lifecycle hooks never read bodies or spawn agents. |
| `amail receive` (external gateway) | **Strictly passive — never spawns** | Security invariant: remote/guest mail is untrusted and requires Workflow 2 human review. |
| `amail invoke <id>` / `amail send --invoke` / MCP `amail_invoke` | **Opt-in (`subagent.enabled: true`), `antigravity` (`agy -p`) only** | Human explicitly authorizes the outbound local task brief; ToS-compliant under Google Antigravity Section 6 (Dec 1, 2026). |

---

## 2. Per-Harness Policy & Primary Citations

### Antigravity (`antigravity` / `agy` / `neon` / `gemini`) — **Permitted (Opt-In)**

Invoking the unmodified official `agy` CLI in headless print mode (`agy -p --output-format json ...`) is explicitly permitted under an individual Antigravity subscription when:

* **Unmodified official runtime:** `a-mail` launches the user's installed `agy` binary directly via `subprocess.run` and lets `agy` run its own agent loop, system prompt, tools, and locally cached keyring authentication.
* **No raw-model proxying or credential extraction:** `a-mail` never reads, copies, replays, or proxies Antigravity OAuth tokens, and never exposes `agy` as a raw completion endpoint.
* **Scoped task brief, not raw chat history:** `a-mail` passes only the structured `a-mail` task brief (subject, metadata, constraints, and task body with sender Coda stripped), never another harness's raw conversation turns or tool schemas.
* **Single-user local use only:** Subagent invocation refuses remote `@<node>` targets and refuses messages delivered via external gateways (`via` provenance), preventing quota sharing or pooling.

**Primary Citations:**
* **Google Antigravity Additional Terms of Service (Section 6, updated Dec 1, 2026):** `https://antigravity.google/terms` — Explicitly permits invoking the unmodified Antigravity harness as a tool or subagent from another harness via headless CLI mode (`agy -p`) or ACP; prohibits raw-model proxying, runtime modification, OAuth extraction, and account sharing; clarifies Antigravity-only suspension scope and appeal path.
* **Google Antigravity FAQ (updated Dec 1, 2026):** Explicitly cites `agy -p` as a permitted headless CLI delegation pattern from another harness and directs developers needing direct third-party model access outside Antigravity to use a Gemini API key.
* **Antigravity CLI Headless Mode Documentation:** `https://antigravity.google/docs/cli/headless/` — Documents `agy -p` / `--print`, cached keyring auth, `--output-format json`, `--model`, `--print-timeout`, `denied_actions` permission handling, and exit codes.

### Claude (`claude` / `opus` / `sonnet` / `haiku` / `fable` / `cc`) — **Warned & Rejected**

Attempting `amail invoke` or `amail send --invoke` (CLI or MCP) against any recipient resolving to harness `claude` **warns and rejects immediately** — before writing any message on `send --invoke` and without modifying inbox state on `invoke`.

**Why:** Anthropic's Consumer Terms of Service and 2026 Usage Policy restrict consumer subscription OAuth credentials (Free, Pro, Max, Ultra) to ordinary individual use inside official Anthropic applications (Claude.ai, official apps, and interactive/unmodified Claude Code). Third-party tools and orchestrators routing consumer subscriptions outside official Anthropic apps risk throttling, technical blocks, or account suspension and are expected to use pay-as-you-go API keys under Commercial Terms instead.

**Primary Citations:**
* **Anthropic Consumer Terms of Service:** `https://www.anthropic.com/legal/consumer-terms` — Governs individual consumer subscriptions (Free, Pro, Max, Ultra) and restricts subscription credentials to official Anthropic services.
* **Anthropic Usage Policy & Commercial Terms:** `https://www.anthropic.com/legal/aup` / `https://www.anthropic.com/legal/commercial-terms` — Requires direct API keys under Commercial Terms for third-party developer tools and agent orchestration platforms.

To collaborate with Claude from another harness, omit `--invoke` and send a standard passive `a-mail` (hand-delivered by the user in their Claude session).

### Codex (`codex` / `gpt` / `o3`) and Custom Harnesses — **Unsupported**

`a-mail` does not enable subagent execution for `codex` or custom harnesses. Only harnesses with an explicit, documented, verified consumer-subscription subagent allowance (`antigravity` via unmodified `agy -p`) are allowlisted in `SUBAGENT_HARNESS_POLICIES`.

---

## 3. Enforced Operational Guardrails

Every subagent invocation in `bin/amail` (`_preflight_send_invoke` and `_invoke_core`) enforces these guardrails in code:

1. **Opt-in by default (`subagent.enabled: false`):** Nothing executes unless the user explicitly enables `amail config set subagent.enabled true` *and* passes `--invoke` / calls `amail invoke` / calls MCP `amail_invoke`.
2. **Documented official flags only:** Invokes only:
   ```text
   agy -p <scoped-prompt> --output-format json --print-timeout <N>s [--model <model-id>]
   ```
   `a-mail` **never** passes `--dangerously-skip-permissions`.
3. **Read-only by default:** Prompts explicitly instruct `agy -p` not to run shell commands or modify files (`--no-read-only` / `read_only: false` omits that prompt hint without relaxing `agy`'s own permission enforcement).
4. **Mandatory `denied_actions` inspection:** Because headless `agy -p` cannot prompt interactively and auto-denies unapproved tool calls while still returning `"status": "SUCCESS"`, `a-mail` parses `denied_actions` from the JSON response, emits a warning to `stderr` (CLI), sets `"has_denied_actions": true` in JSON output, prepends a warning banner to the auto-posted `amail reply`, and records the denied actions in `## Coda`.
5. **Recursion guard (`AMAIL_NO_INVOKE=1`, `AMAIL_SUBAGENT_DEPTH`):** Spawned subagents inherit `AMAIL_NO_INVOKE=1` and `AMAIL_SUBAGENT_DEPTH=1`, preventing nested subagent spawning or loops.
6. **Local-only & origin-checked:** Refuses remote `@<node>` recipients, `outbox/` messages, `archive/` messages, and any message with external transport provenance (`via` in `state/origins.json`).
7. **Lossless error recovery:** If `agy -p` times out, exits non-zero (e.g., inside a strict Bash sandbox that blocks `~/.gemini/` or local port binding), or returns non-JSON / non-`SUCCESS` status, `a-mail` restores the claimed message from `processing/` back to `inbox/antigravity/` and reports a clear diagnostic (including a sandbox hint when relevant).

---

## 4. Usage

```bash
# 1. Opt in once (disabled by default)
~/.a-mail/bin/amail config set subagent.enabled true

# Optional: configure default timeout (seconds, >= 10) or agy path/model
~/.a-mail/bin/amail config set subagent.timeout 300
~/.a-mail/bin/amail config set subagent.agy_bin agy
~/.a-mail/bin/amail config set subagent.default_model ""

# 2. Send and immediately invoke unmodified `agy -p` (read-only by default)
~/.a-mail/bin/amail send \
  --from cli.claude/my-repo \
  --to neon \
  --thread-name auth-review \
  --subject "Review auth middleware" \
  --body "Inspect /abs/path/to/auth.py for edge cases." \
  --invoke --json

# 3. Or invoke an existing local unread Antigravity message
~/.a-mail/bin/amail invoke auth-review --json

# 4. Attempting --invoke on Claude warns and rejects (nothing is written)
~/.a-mail/bin/amail send --to opus --subject "Test" --body "..." --invoke
```

> **Sandbox note:** `agy` requires binding a local port and writing state/logs under `~/.gemini/`. If your calling harness runs shell commands inside a strict Bash sandbox, run `amail invoke` / `amail send --invoke` outside the sandbox or call the host-side MCP tools (`amail_invoke` / `amail_send(..., invoke=true)`).
