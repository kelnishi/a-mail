# Subagent Invocation Policy & Safety Rationale

**Status:** Opt-in (`subagent.enabled: false` by default)  
**Supported opt-in runners:** Unmodified official CLIs for **Antigravity (`agy -p`)**, **Claude Code (`claude -p`)**, and **Codex (`codex exec`)** — each off until its own key is set (`subagent.allow_antigravity`, `subagent.allow_claude`, `subagent.allow_codex`)  
**Unsupported custom harnesses:** Rejected by project policy until explicitly documented and allowlisted

---

## 1. Why `a-mail` Separates Passive Delivery from On-Demand Subagent Invocation

Two concerns decide when `a-mail` may start another agent:

1. **Vendor terms** — a consumer subscription may not be used to extract credentials, proxy the model, or pool accounts.
2. **Human-in-the-loop security (prompt-injection boundary)** — untrusted inbox or remote-gateway messages must never trigger code execution or agent loops on their own.

Each vendor documents a headless mode for its official CLI (`agy -p`, `claude -p`, `codex exec`), and the published terms cited below draw a line between running that CLI locally for your own individual tasks and extracting credentials, proxying the model, or pooling/reselling subscription access. `a-mail` only does the former: it runs the official CLI on your machine, on your explicit request, and lets the CLI manage its own authentication, system prompt, and tools. How explicitly each vendor addresses this differs; the per-harness sections below say what each source does and does not say.


### What the terms ask, and why we agree with them

Read together, the three vendors' terms come down to three rules. The terms state the rules but mostly not their reasons; the reasons below are the project's reading (OpenAI's terms come closest to stating one). We agree with them, which is why `a-mail` keeps all three constraints even where a vendor's wording leaves room.

| Rule | Why it exists | How `a-mail` keeps it |
| :--- | :--- | :--- |
| **1. Work runs through the vendor's own harness.** | The vendor's system prompt, tools and permission model carry its safety guardrails. A model driven by someone else's agent loop runs without them. | Runs the unmodified official CLI, which keeps its own agent loop, system prompt, tools and permission rules. `a-mail` sends a scoped task brief, never raw chat history or tool schemas. |
| **2. A subscription buys the product, not direct model inference.** | Raw model access from a consumer plan would allow distillation and bulk extraction of model output and context. API keys exist for direct access, under API terms. | Never calls a model API with subscription credentials. Each run is one brief in and one reply out, for the user's own task. |
| **3. Subscription credentials stay inside the vendor's client, used by their owner.** | A token copied into another tool can leak, and once it is shared, the owner can no longer see or answer for what is done with it. | Never reads, copies or stores tokens; each CLI manages its own login. Runs only on the user's machine at their request, and refuses to invoke remote or gateway mail, so other people cannot spend the user's plan through it. |

How explicitly each vendor states the rules differs:

* **Antigravity** states all three: no raw model proxy or runtime modification, a Gemini API key for direct model access, and no OAuth tokens or other credentials outside the official runtime.
* **Anthropic** states rules 2 and 3. Automated access needs an API key or explicit permission, which the Help Center gives for `claude -p`, and Claude.ai credentials and session tokens may not be collected or intermediated. Its pages do not require Claude Code's own system prompt; `a-mail` keeps rule 1 anyway.
* **OpenAI** forbids sharing account credentials, programmatically extracting output, bypassing safety mitigations, and using output to build competing models. Its Codex docs do not address harness or plan scope directly.

Section 2 quotes each source.

> **Not legal advice.** This is the project's reading of the cited pages at the time of writing. Terms change; check them before enabling a runner, and disable it with `subagent.allow_<harness> false` if they change.

The **human approval gate** (concern 2) decides which paths may start a subagent:

| Path / Surface | Behavior | Why |
| :--- | :--- | :--- |
| `bin/amail-notify.sh` (OS watcher) | **Strictly passive — never spawns** | Security invariant: untrusted mail landing on disk must never auto-execute. |
| `amail hook-check` (`SessionStart` hook) | **Strictly passive — header-only** | Security invariant: lifecycle hooks never read bodies or spawn agents. |
| `amail receive` (external gateway) | **Strictly passive — never spawns** | Security invariant: remote/guest mail is untrusted and requires Workflow 2 human review. |
| `amail send --invoke` / MCP `amail_send(invoke=true)` | **Opt-in (`subagent.enabled: true`), `antigravity`, `claude`, `codex`** | The user's active session authored the outbound brief; local-only, stdin-piped, read-only by default. |
| `amail invoke <id>` / MCP `amail_invoke` | **Opt-in (`subagent.enabled: true`), `inbox/` only** | Invokes an unread local `inbox/` message. For mail the caller did not send, the calling agent must confirm human approval (`--approved` / `human_approved: true`) after the Workflow 2 summary. This relies on the agent following `SKILL.md`; see guardrail 5. |

---

## 2. Per-Harness Policy, Permitted Subset & Primary Citations

### Google Antigravity (`antigravity` / `agy` / `neon` / `gemini`) — **Permitted (Opt-In)**

* **Permitted subset:** Invoking the unmodified official `agy` binary in headless mode, in the stream-json form the headless docs give under "Stream prompts from stdin" (`agy --input-format stream-json --output-format stream-json --print-timeout <N>s`, brief on stdin, no `-p` flag) on the user's machine using the CLI's own cached credentials, passing a scoped task prompt (not raw chat history or tool schemas) so Antigravity runs its own agent loop, system prompt, and tools.
* **Prohibited (blocked by design):** Raw-model proxying, modifying the Antigravity runtime, extracting/replaying OAuth tokens, and sharing/pooling individual subscription quota.
* **Primary Citations** (quotes checked against the live pages on 2026-12-03):
  * **Google Antigravity Terms of Service:** `https://antigravity.google/terms` — Prohibits *"using entitlements or credentials (such as OAuth tokens) provided by the Antigravity service directly within third-party software, tools, or services outside the official Antigravity runtime"*, *"modifying or bypassing the Antigravity runtime, or repurposing the Antigravity harness to act as a raw model proxy for an external agent loop or inference backend"*, and *"sharing, pooling, or reselling individual entitlements across multiple users"*. Then: *"However, running the unmodified Antigravity harness through its supported interfaces—such as wrapping it with a third-party user interface (e.g., via agent client protocol), calling it as a tool or subagent from another harness, using the Antigravity CLI in headless mode, or configuring it through supported customization and extension mechanisms (such as custom agents, MCP servers, skills, rules, hooks, plugins, or supported prompt extensions)—is permitted."* Violations *"may result in suspension of your Antigravity access with an appeal path for re-enablement. This will have no impact on your broader Google account."*
  * **Google Antigravity FAQ:** `https://antigravity.google/docs/faq/` — *"Yes, running the unmodified Antigravity CLI in headless mode (agy -p)—including calling it as a tool or subagent from another harness—is permitted under our Terms of Service."* For direct model access: *"To connect a third-party coding agent directly to Gemini models outside Antigravity, use a Gemini API key from Google AI Studio or Gemini Enterprise Agent Platform."*
  * **Antigravity CLI Headless Mode Documentation:** `https://antigravity.google/docs/cli/headless/` — Documents `-p` (*"or its aliases --print and --prompt"*), stream-json input, `--output-format json`, `--model`, `--print-timeout`, and exit codes; *"Headless mode uses your cached credentials."* On permissions: *"Any tool action that requires approval it can't obtain in headless mode is soft-denied: the run continues, exits 0, and prints a notice to stderr naming the tool and how to allow it."* (The page does not name the `denied_actions` result field; `a-mail` reads it from real `agy` output.)
  * **Which headless form, and why not `-p`:** The terms permit *"using the Antigravity CLI in headless mode"* without naming a flag, and the FAQ calls that mode `agy -p`. The headless docs describe *"Headless mode (also called print mode)"* with two ways in: `-p "<prompt>"` on the command line, and `--input-format stream-json` under "Stream prompts from stdin", whose example has no `-p`. In that form *"Streaming mode exclusively listens for prompts on stdin. Any prompt passed through a command-line flag is dropped."* `a-mail` uses the stream-json form because `-p "<brief>"` would put untrusted mail text on `argv`, against guardrail 2.

### Anthropic Claude Code (`claude` / `opus` / `sonnet` / `haiku` / `fable` / `cc`) — **Permitted (Opt-In, Subject to Pause Notice)**

* **What `a-mail` does:** Runs the official `claude` binary in headless print mode (`claude -p ... --output-format json [--permission-mode plan]`) for your own individual local tasks, and lets `claude` manage its own local authentication.
* **What `a-mail` never does:** Patch the binary, read or replay Claude.ai credentials or session tokens, proxy the model, or route other people's requests through your plan.
* **Policy-change guardrail:** Anthropic's June 15, 2026 allowance is explicitly framed as a *pause* on previously announced Agent SDK billing changes. If Anthropic updates subscription limits, disable Claude subagent invocation immediately with `amail config set subagent.allow_claude false` (and use an `ANTHROPIC_API_KEY` or passive hand-delivered `a-mail`).
* **Primary Citations:**
  * **Anthropic Consumer Terms of Service (Effective Oct 8, 2025 — Section 3, Prohibited Use #7):** `https://www.anthropic.com/legal/consumer-terms` — Prohibits automated or non-human access *"Except when you are accessing our Services via an Anthropic API Key or where we otherwise explicitly permit it."*
  * **Claude Help Center — "Use the Claude Agent SDK with your Claude plan"** (the "Update June 15, 2026" note; the article itself was last updated Oct 30, 2026): `https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan` — *"We've paused the previously-announced changes to Claude Agent SDK usage. For now, nothing has changed: Claude Agent SDK, `claude -p`, and third-party app usage still draw from your subscription limits."* This is the explicit permission the Consumer Terms exception refers to, and it is framed as a pause.
  * **Claude Code Documentation — Legal and Compliance:** `https://code.claude.com/docs/en/legal-and-compliance` — *"Advertised usage limits for Pro, Max, and Ultra plans assume ordinary, individual usage of Claude Code and the Agent SDK."* Developers *"may not collect, store, or intermediate Claude.ai credentials or session tokens"*, and Anthropic does not permit third-party developers to route requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users. The page's rules that the binary *"must not be modified"* and that customers may not resell or intermediate usage are scoped to companies that build Claude Code into their own products; `a-mail` follows them anyway.

### OpenAI Codex CLI (`codex` / `gpt` / `o3`) — **Permitted (Opt-In); plan coverage not explicitly addressed**

* **What `a-mail` does:** Runs OpenAI's official Codex CLI on your machine, only when you ask, as `codex exec --sandbox read-only --skip-git-repo-check --json -` (or `--sandbox workspace-write --json -` with `--no-read-only`), one task at a time, with the brief on stdin. `codex exec` reuses whatever login the CLI already has: your ChatGPT plan or an API key. `a-mail` never reads, copies, or stores Codex credentials.
* **What OpenAI documents:** `codex exec` is the documented non-interactive mode for automating workflows and piping output into other tools; it reads the prompt from stdin when given `-`, and `--json` streams JSONL events (`thread.started`, `item.completed` with `agent_message` items, `turn.completed` with token usage). OpenAI recommends signing in with ChatGPT to use Codex as part of Plus, Pro, Business, Edu, or Enterprise plans, and OpenAI's own TypeScript SDK drives the CLI the same way (spawning it and exchanging JSONL over stdin/stdout).
* **What OpenAI recommends for automation:** OpenAI's CI/CD guidance recommends API keys (`CODEX_API_KEY` / `OPENAI_API_KEY`, billed at API rates), and its GitHub Action requires one. That guidance targets CI runners, not a person delegating a task on their own machine, but if you want no ambiguity, use an API key.
* **What is not addressed:** No OpenAI source we found says in so many words whether a third-party tool invoking `codex exec` locally under a ChatGPT plan is in scope for plan use. The reading above is the project's, based on the documented `exec` behaviour. The OpenAI Terms of Use forbid sharing account credentials and circumventing rate limits; plan usage through `a-mail` counts against your plan's Codex limits, and `a-mail` does nothing to raise or avoid them. Do not run it on behalf of other people or on shared machines.
* **Testing status:** The `codex` runner is covered by unit tests against a mock whose argv, stdin and JSONL events follow the Codex source and former docs, and was checked end to end with codex-cli 0.173.0 on a ChatGPT free plan on macOS: a read-only `send --invoke` outside a Git repository returned the answer, token usage and no denials, and the reply was posted. Codex's JSONL output names no model, so the Coda reports none unless `subagent.codex_model` is set. (`agy` 1.5.23 and Claude Code 2.1.335 were also checked end to end on macOS.)
* **Why `--skip-git-repo-check` in read-only mode only:** Codex refuses to run outside a Git repository "to avoid destructive changes". With `--sandbox read-only` nothing can be changed, so `a-mail` skips the check; with `workspace-write` it keeps it.
* **Primary Citations** (quotes checked against the `openai/codex` repository and the live pages on 2026-12-03):
  * **Former `docs/exec.md`** (last version before it moved to developers.openai.com, Jan 2, 2026): `https://github.com/openai/codex/blob/2de731490e86c11980c1c90b8a9f3fe332a118fd/docs/exec.md` — *"Use Codex in non-interactive mode to automate common workflows."*; *"only writes the final message from the agent to stdout. This makes it easier to pipe `codex exec` into another tool"*; *"By default, `codex exec` will use the same authentication method as Codex CLI and VSCode extension."*; *"Codex requires a Git repository to avoid destructive changes. To disable this check, use `codex exec --skip-git-repo-check`."*
  * **`codex exec` CLI source:** `https://github.com/openai/codex/blob/main/codex-rs/exec/src/cli.rs` — *"If not provided as an argument (or if `-` is used), instructions are read from stdin."*
  * **Codex README:** `https://github.com/openai/codex/blob/main/README.md` — *"We recommend signing into your ChatGPT account to use Codex as part of your Plus, Pro, Business, Edu, or Enterprise plan."*
  * **TypeScript SDK README:** `https://github.com/openai/codex/blob/main/sdk/typescript/README.md` — *"It spawns the CLI and exchanges JSONL events over stdin/stdout."*
  * **Codex non-interactive mode docs:** `https://learn.chatgpt.com/docs/non-interactive-mode` (`developers.openai.com/codex/noninteractive` redirects here) — *"Use `codex exec` to run Codex in scripts and CI"*; *"While codex exec runs, Codex streams progress to stderr and prints only the final agent message to stdout."*
  * **CI/CD auth guide:** `https://learn.chatgpt.com/docs/auth/ci-cd-auth` (`developers.openai.com/codex/auth/ci-cd-auth` redirects here) — *"The right way to authenticate automation is with an API key."*
  * **OpenAI Terms of Use:** `https://openai.com/policies/terms-of-use/` — *"You may not share your account credentials or make your account available to anyone else and are responsible for all activities that occur under your account."* Prohibited uses include: *"Interfere with or disrupt our Services, including circumvent any rate limits or restrictions"*.

### Custom / Unlisted Harnesses — **Unsupported (Project Policy)**

As an `a-mail` project policy, harnesses outside the three explicitly documented, allowlisted runners (`antigravity`, `claude`, `codex`) are rejected for `--invoke` / `amail invoke`. Send standard passive `a-mail` instead.

---

## 3. Enforced Operational & Security Guardrails

Every invocation in `bin/amail` (`_preflight_send_invoke` and `_prepare_invocation`, which both foreground and background runs go through) enforces these guardrails in code:

1. **Master opt-in + per-harness toggles (`subagent.enabled: false`):** Nothing executes unless the user enables `subagent.enabled=true` and passes `--invoke` / calls `amail invoke` / MCP `amail_invoke`. Each runner is also off until its own key is set (`subagent.allow_antigravity`, `subagent.allow_claude`, `subagent.allow_codex`, all `false` by default), so turning on `subagent.enabled` alone starts nothing and every runnable harness is one the user named.
2. **Untrusted brief piped over UTF-8 `stdin` (never on `argv`):** All three runners receive the scoped a-mail task brief via UTF-8 `stdin`, closed with EOF after it, in the form each CLI reads: `codex exec ... -` reads plain text, `claude -p` gets plain text alongside a constant instruction, and `agy` gets one stream-json line, `{"event":"user","message":{"role":"user","content":"<brief>"}}` (`agy` print mode ignores plain stdin and takes its prompt only from `-p`; checked on agy 1.5.23). `argv` carries only constant ASCII and validated flags (`--model`: 1–128 of `A-Z a-z 0-9 . _ : / @ -`, not starting with `-`). This eliminates Windows `.cmd`/`.bat` newline truncation, BatBadBut (`CVE-2024-24576`) `cmd.exe` injection, and the Windows 32,767-character command-line ceiling.
3. **Read-only by default & no dangerous bypass flags:**
   * `codex exec` pins `--sandbox read-only` by default (`--sandbox workspace-write` with `--no-read-only`; **never** `--sandbox danger-full-access`).
   * `claude -p` passes `--permission-mode plan` by default (**never** `--dangerously-skip-permissions`).
   * `agy` includes explicit read-only prompt constraints and inspects `denied_actions` (**never** `--dangerously-skip-permissions`); actual tool enforcement rests on `agy`'s own headless permission policy. In headless mode `agy` auto-denies any tool call the user has not pre-approved and reports it in the final `result` event's `denied_actions`; `--mode plan` did not change that policy (checked on agy 1.5.23).
   * **No user MCP servers in `claude`:** `claude -p` always gets `--strict-mcp-config` with no `--mcp-config`, so it starts none of the user's MCP servers (an `amail mcp`, tool servers whose write tools the user pre-approved). Skills, hooks, `CLAUDE.md` and the user's permission settings still load.
   * **`agy` keeps the user's MCP servers:** `agy` has no flag that turns them off, and `--settings` accepts neither `mcpServers` nor permission grants (checked on agy 1.5.23). A tool the user pre-approved in `agy`'s own settings stays callable in a read-only run.
   * **The bus is read-only inside a read-only run:** the runner inherits `AMAIL_READ_ONLY=1`, and so does everything it starts, including an `amail mcp` launched as one of the user's MCP servers. With it set, `amail` (CLI and MCP) refuses every bus or config change (`send`, `reply`, `move`, `close`, `reject`, `retract`, `invoke`, `invocation --stop`, `endorse` (mint and revoke), `claim`, `receive`, `init`, `config set`/`reset`, `aliases set`/`rm`, `node set`) and still serves reads. The subagent's answer is posted by the `a-mail` process that started it, outside the runner.
4. **Mandatory `denied_actions` / `permission_denials` inspection:** Headless CLIs cannot prompt interactively and may auto-deny unapproved tool calls while returning success. `a-mail` parses `denied_actions` (`agy`) and `permission_denials` (`claude`), warns on `stderr` (CLI), sets `"has_denied_actions": true`, prepends a warning callout in the auto-posted `amail reply`, and records denials in `## Coda`.
5. **`inbox/` only, plus an approval check for cooperating agents:** `amail invoke` / MCP `amail_invoke` accepts **unread `inbox/` messages only** (never `processing/`, `archive/`, or `outbox/`). If the caller does not match the message's `from` header, invocation is refused unless the calling agent confirms human approval (`--approved` on CLI / `human_approved: true` on MCP, only after presenting the Workflow 2 summary). **Limits:** `from` is self-asserted by whoever wrote the message, and both `--from` and `--approved` are supplied by the caller, so this check keeps a cooperating agent honest but does not stop a prompt-injected agent with shell access. The enforced boundaries are guardrails 1–4 and 6–7.
6. **Local-only & origin-checked:** Refuses remote `@<node>` recipients and any inbound gateway message with external transport provenance (`via` in `state/origins.json`).
6a. **Endorsements start nothing:** an endorsement (`docs/ENDORSEMENTS.md`) lets the session the owner endorsed act on a matching request itself; it never invokes a runner, and `amail invoke` treats a claimed request like any other message outside `inbox/`. A run is also refused on mail an endorsement holds, so it cannot act beside the minter session: a request a minter released (also after the endorsement ends), mail that names a ticket (`send --ticket --invoke` always), and mail a live endorsement's claim takes (its spender's untagged request to its minter) while its session has not ended. `--even-if-held` / `even_if_held: true` overrides these checks only, never guardrail 5's approval check ([ENDORSEMENTS.md](ENDORSEMENTS.md#subagent-runs-on-endorsed-mail)). `amail endorse` refuses to mint inside a subagent (`AMAIL_SUBAGENT_DEPTH`, `AMAIL_NO_INVOKE`), and a read-only subagent cannot claim.
7. **Recursion guard:** Spawned subagents inherit `AMAIL_NO_INVOKE=1` and `AMAIL_SUBAGENT_DEPTH=1`, blocking nested subagent spawning or loops, including through an `amail mcp` the runner starts. This holds with `--no-read-only` too, where `AMAIL_READ_ONLY` is not set.
7a. **Timeouts:** `agy` gets `--print-timeout <N>s` and normally stops itself at the deadline (exit 3, `DEADLINE_EXCEEDED`), which `a-mail` reports as a failed run and restores the message to `inbox/`; `a-mail`'s own timeout is `N`+30 s for `agy` and `N` for the others. **The kill is the backstop:** the runner starts in its own process group (`start_new_session` on POSIX, `CREATE_NEW_PROCESS_GROUP` on Windows). On timeout, Ctrl-C, or SIGTERM/SIGHUP to `a-mail` itself (for example an MCP host stopping `amail mcp`), `a-mail` sends the group SIGTERM, then SIGKILL after 2 s (`taskkill /T /F` on Windows), restores the message to `inbox/`, and exits `128 + signal` for a signal. The agent process that an npm launcher or `.cmd` shim started therefore cannot keep running, spending quota, or editing files. Known limit: a descendant that moves itself into a new session (`setsid`) escapes the group.
8. **Lossless error reporting & recovery:**
   * If a runner fails or times out, `a-mail` restores any claimed message from `processing/` back to `inbox/<harness>/` (and includes a sandbox hint for `agy` when stderr indicates `~/.gemini/` / local-port blocking).
   * With `--no-reply` / `no_reply: true`, `a-mail` never moves the message out of `inbox/`.
   * If `amail send --invoke` succeeds in writing the message but the subsequent invocation fails, `amail` outputs the sent message metadata plus `invocation_error` and exits with code **`7`** (and MCP `amail_send` returns the sent payload with `invocation_error`), so callers can tell *"sent, not invoked"* apart from *"not sent"* without retrying a duplicate.
   * If the subagent run succeeds but posting its reply fails, the response is still returned with `post_error`, the original goes back to `inbox/`, and the CLI exits **`8`**. If the reply posts but archiving the original fails, the original stays in `processing/` and `post_error` says so. Do not re-run on exit `8`: the run already happened.
9. **Background runs and job records:** `--background` (CLI) and MCP `amail_invoke` / `amail_send(invoke=true)` (always) run the same checks, claim the message, then hand the run to a detached `amail _invoke-worker` process and return at once. Each run, foreground or background, is recorded in `state/invocations/<id>.json` (`0600`): status, worker and runner PIDs, timestamps, error, reply ID, and the result (response capped at 56 KiB). The brief is kept there only until the run ends.
   * Only one run per message: a second invoke is refused while a recorded run's worker is alive.
   * A run whose worker died (killed, crashed, machine restarted) is marked `failed` the next time anything reads the record, and its message goes back to `inbox/`. A worker that never recorded its PID is treated as dead after 30 s, and any run still `running` 300 s past its hard timeout is treated as dead even if its PID is alive (the PID may have been reused).
   * `amail invocation <id> --stop` / `amail_invocation(stop=true)` stops a background run: SIGTERM to the worker, which stops the runner's process group, returns the message to `inbox/`, and records `stopped` (SIGKILL to the runner group and worker after 10 s; `taskkill /T /F` on Windows). It first checks the PID's command line is that run's `_invoke-worker`, and refuses to signal a process it cannot confirm.
   * On POSIX the worker forks once and its first process exits, so the real worker belongs to init and never lingers as a zombie of a long-lived caller such as `amail mcp`.
   * MCP calls never block longer than `timeout_ms` (default 30 s, max 45 s, the bound T3 Code's orchestration tools use because MCP clients time out long calls), and `amail_wait` follows the same bound.

---

## 4. Usage

```bash
# 1. Opt in once: the master switch, then each harness you want runnable (all off by default)
~/.a-mail/bin/amail config set subagent.enabled true
~/.a-mail/bin/amail config set subagent.allow_antigravity true
~/.a-mail/bin/amail config set subagent.allow_claude true     # set false again if Anthropic changes pause policy
~/.a-mail/bin/amail config set subagent.allow_codex true

# Optional: tune binary/model/timeout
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

# 4. Or run it in the background, wait for the reply, and check or stop the run
~/.a-mail/bin/amail invoke auth-review --background --json
~/.a-mail/bin/amail wait auth-review --json          # 0 replied, 5 timeout, 7 run failed/stopped
~/.a-mail/bin/amail invocation auth-review --json    # add --stop to stop it
```

> **Sandbox note (`agy`):** `agy` requires binding a local port and writing state/logs under `~/.gemini/`. If your calling harness runs shell commands inside a strict Bash sandbox, run `amail invoke` / `amail send --invoke` outside the sandbox or call the host-side MCP server (`amail_invoke` / `amail_send(..., invoke=true)`).
