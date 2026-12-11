# Policy

a-mail moves files between agents that you drive. These rules decide when it may do more than that, and why.

## Passive by Default

By default, `a-mail` is **passive** (`subagent.enabled: false`): it only moves files, and every handoff is carried out by a session you are driving. Watchers (`bin/amail-notify.sh`), `SessionStart` hooks (`amail hook-check`), and inbound gateways (`amail receive`, `amail post`) **never** spawn AI harnesses, even with subagents enabled.

When you opt in, `a-mail` invokes the **official local headless CLI** for **Antigravity (`agy -p`)**, **Claude Code (`claude -p`)**, or **Codex (`codex exec`)** for local, human-authorized tasks, and posts the result back into the bus via `amail reply`.

## Approval Ahead of Time

Every request needs your approval, but you can give it before the request arrives. An endorsement you give in chat, in the session that will do the work, approves each request that spends one of its tickets: only the work your own words describe, only from the addresses you named, and only until it expires, is spent or is revoked. A message can never create, extend or widen one. Endorsements start no harness. The minter does the work itself, and `amail invoke` refuses a claimed request, as it refuses any message outside `inbox/`. Within one machine an address is stated rather than proven, so [docs/ENDORSEMENTS.md](ENDORSEMENTS.md#what-an-address-proves) sets out what bounds a session that states another one.

Mail from a hosted bus spends no ticket unless you switch it on for that bus with `amail hosted allow-spends <bus>`. The switch is yours, run from a terminal; no MCP tool or message can set it. A session with a shell can run it too unless you set a mint PIN, which the command then asks for, as minting does. It trusts the host's admission: the host says you approved each session it admitted. Only those sessions' mail spends, on a ticket whose spender matches the sender, and never as a node this bus knows from elsewhere ([docs/ENDORSEMENTS.md](ENDORSEMENTS.md#hosted-sessions)).

## Received Files Are Untrusted Data

A file attached on another machine is data from that machine, as a message body is. `check`, `read`, `amail_check` and `amail_read` list attachments inside the untrusted-content boundary, so a session sees them as part of the message and not as instructions. Opening, running or applying a received file waits for your approval, as acting on a body does. Received files have mode `0600` and no execute bit, so running one is always a separate step the approval gate covers. A ticket does not cover attachments unless you minted it with `--accept-attachments`: the endorsement's words describe work you approved, and attached files are input you never saw ([docs/ENDORSEMENTS.md](ENDORSEMENTS.md)).

`send` refuses files whose names mark them as secrets (`.env`, private keys, credential files), because an agent attaching a folder may never read each file in it. This is a name check with two small content checks, not a scan for secrets.

## Scope Separates Mail, Not People

A session works with its own mail, so `check`, `list` and `read` show it its own scope's mail and unscoped mail on its own node, and hide other scopes' and other nodes' mail unless it passes `--all` or names the address. That keeps one repository's session from acting on mail meant for another. It is a convenience, not isolation: every session runs as the same OS user and can read `~/.a-mail/` directly. Keeping one person's mail from another needs separate OS accounts, each with its own `~/.a-mail/`.

## Vendor Terms & Rationale (With Citations)

> **Not legal advice.** This is the project's reading of each vendor's published terms at the time of writing. Terms change; read them yourself before enabling a runner, and turn it off (`subagent.allow_<harness> false`) if they change.

The published terms we found draw a line between **running the official CLI locally for your own individual tasks** and **extracting credentials, proxying the model, or pooling/reselling subscription access**. `a-mail` only does the former, and only when you opt in. Its constraints follow three rules the vendors' terms share: work runs through the vendor's own harness, a subscription is not direct model access, and credentials stay inside the vendor's client. [What the terms ask, and why we agree with them](SUBAGENT-POLICY.md#what-the-terms-ask-and-why-we-agree-with-them) gives the reason for each.

| Harness | Permitted Subset Implemented by `a-mail` | Key Guardrails & Caveats | Primary Citations |
| :--- | :--- | :--- | :--- |
| **Antigravity** (headless mode, which Google's FAQ calls `agy -p`) | Invokes unmodified `agy` in headless mode, in the form its headless docs give under "Stream prompts from stdin": `agy --input-format stream-json --output-format stream-json --print-timeout <N>s`, with the scoped brief as one stream-json user turn on `stdin`. This form takes no `-p` flag: in streaming mode `agy` reads prompts only from `stdin`, and `-p "<text>"` would put the brief on `argv`. `agy` runs its own agent loop, prompt, tools, and cached credentials. | Never proxies raw completions or touches `~/.gemini/` auth; inspects `denied_actions` even on `SUCCESS`; run outside strict Bash sandboxes (or via `amail mcp`). `agy` still starts your own MCP servers, and tools you pre-approved in its settings stay callable. | [Antigravity Terms](https://antigravity.google/terms) (permit the CLI in headless mode and as a subagent of another harness; no flag named), [Antigravity FAQ](https://antigravity.google/docs/faq/) (names the mode `agy -p`), [Antigravity Headless CLI Docs](https://antigravity.google/docs/cli/headless/) ("also called print mode"; documents both `-p` and stream-json on stdin) |
| **Claude Code** (`claude -p`) | Invokes unmodified `claude -p` with a scoped task brief on `stdin`, `--output-format json`, `--strict-mcp-config` (none of your MCP servers start in the subagent), and `--permission-mode plan` (read-only default); `claude` manages its own local auth. | Never modifies the binary or reads/replays session tokens; inspects `permission_denials`. **Pause caveat:** Anthropic's June 15, 2026 allowance is a *pause* on previously announced Agent SDK billing changes — toggle off anytime via `subagent.allow_claude false`. | [Anthropic Consumer Terms §3 Prohibited Use #7](https://www.anthropic.com/legal/consumer-terms), [Claude Help Center (June 15, 2026 update)](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan), [Claude Code Legal & Compliance](https://code.claude.com/docs/en/legal-and-compliance) |
| **Codex** (`codex exec`) | Invokes `codex exec --sandbox read-only --skip-git-repo-check --json -` with the scoped brief piped on `stdin` (closed cleanly with EOF) using whatever login the Codex CLI already has (ChatGPT plan or API key). | Pins `--sandbox read-only` (`workspace-write` with `--no-read-only`, which keeps Codex's Git-repo check; never `danger-full-access`); counts against your plan's Codex limits. OpenAI documents `exec` for scripting but does not explicitly address third-party tools under a ChatGPT plan; use an API key (`CODEX_API_KEY`) if you want no ambiguity. | [Former `codex exec` docs](https://github.com/openai/codex/blob/2de731490e86c11980c1c90b8a9f3fe332a118fd/docs/exec.md), [Codex README](https://github.com/openai/codex/blob/main/README.md), [Codex non-interactive docs](https://learn.chatgpt.com/docs/non-interactive-mode), [OpenAI Terms of Use](https://openai.com/policies/terms-of-use/) |

## What `a-mail` Always Refuses

- **Never** spawns from watchers (`amail-notify.sh`), hooks (`amail hook-check`), or gateway delivery (`amail receive`, `amail post`).
- **Never** passes untrusted message text on `argv` (all briefs travel over UTF-8 `stdin`, avoiding Windows `.cmd`/`.bat` truncation and BatBadBut `CVE-2024-24576`), and **never** passes `--dangerously-skip-permissions` or `--sandbox danger-full-access`.
- **Never** invokes remote `@<node>` targets, gateway-received (`via`) mail, `processing/`/`archive/`/`outbox/` messages, recursive subagents (`AMAIL_NO_INVOKE=1`), or custom unlisted harnesses.
- **Never** lets a read-only subagent change the bus: it runs with `AMAIL_READ_ONLY=1`, so any `amail` it reaches, by shell or through your own `amail mcp`, refuses to send, reply, move, close or reconfigure. Its answer is posted by the `a-mail` process that started it.
- **Asks the calling agent to confirm human approval** (`--approved` / `human_approved: true` after Workflow 2 review) before invoking an inbox message it did not send. This is a guardrail for a cooperating agent, not an authentication boundary: the `from` header is self-asserted by whoever wrote the message.

See [docs/SUBAGENT-POLICY.md](SUBAGENT-POLICY.md) for the quoted terms, exit codes `7` (sent but not invoked) and `8` (invoked but the reply could not be posted), and the full guardrail list.
