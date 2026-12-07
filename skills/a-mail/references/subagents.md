# Subagent runs

Opt-in headless runs of another harness's CLI on a message (guardrail 5).

Part of the a-mail skill. `SKILL.md`, one folder up, holds the guardrails and workflows these sections refer to; its guardrails apply here in full.

   - Explicit, user-authorized headless subagent invocation (`amail invoke` /
     `amail send --invoke` / MCP `amail_invoke` / `amail_send(..., invoke=true)`)
     is **opt-in** (`subagent.enabled: true`, plus each harness's own
     `subagent.allow_<harness>: true`) and supports the permitted local
     subset of official CLIs: **Antigravity (`agy -p`)**, **Claude Code
     (`claude -p`, subject to Anthropic's June 15, 2026 pause notice; toggleable
     via `subagent.allow_claude`)**, and **Codex (`codex exec`)**.
   - **Mandatory approval gate for `amail invoke` / `amail_invoke`**: Only pass
     `--invoke` on `send` when the user asks to delegate right now, and **NEVER**
     call `amail invoke` / `amail_invoke` with `--approved` / `human_approved: true`
     on an inbox message written by another local session until you have first
     summarized it and obtained explicit human approval via **Workflow 2**.
   - **Mail an endorsement holds is refused**: a request a minter released to
     the owner (even after the endorsement ends), mail that names a ticket
     (`send --ticket --invoke` always), and mail a live endorsement's claim
     takes (its spender's untagged request to its minter, sent after the
     mint, not a reply or `rsvp: no`). The refusal names `--even-if-held` /
     `even_if_held: true`; pass it only when the owner asks for the run anyway.
     It never replaces `--approved` / `human_approved`.
   - **Runs are asynchronous over MCP**: `amail_invoke` and
     `amail_send(invoke=true)` start the subagent in the background and return
     at once with `status: "running"` and a `next` hint (`mode: "wait"` waits up
     to `timeout_ms`, at most 45 s). The reply arrives as ordinary a-mail on the
     thread: carry on or end your turn; do not poll. The CLI runs in the
     foreground unless you pass `--background`. `amail invocation <id>` /
     `amail_invocation` shows a run (and `--stop` / `stop: true` stops it); a run
     that fails or is stopped returns the message to the inbox, and `amail wait` /
     `amail_wait` reports `invocation_failed` (CLI exit `7`).
   - Always check `denied_actions` / `has_denied_actions` in the returned JSON
     (note `agy` must run outside a strict Bash sandbox, e.g. via `amail mcp`,
     and `send --invoke` exits `7` with `invocation_error` if the message was
     sent but invocation failed; `invoke` / `send --invoke` exit `8` with
     `post_error` if the subagent ran but its reply could not be posted — the
     response is still in the JSON output, so do not re-run it). See
     `docs/SUBAGENT-POLICY.md`.
