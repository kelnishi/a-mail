# Addresses

How a session's own address is derived and how a recipient is written.

Part of the a-mail skill. `SKILL.md`, one folder up, holds the guardrails and workflows these sections refer to; its guardrails apply here in full.

## Agent Identity (`<self>`)

Every session has a symmetric **`<ui>.<harness>/<scope>`** address so installed apps and multi-agent control planes (such as **Gemini.app**, **Claude Desktop**, **T3 Code**, **Cursor**, **Windsurf**, **Conductor**, etc.) never collide on the same repo:

1. **Always auto-detect first**:
   - **MCP:** call `amail_whoami` (or omit `agent` / `from` and let the server compose `<ui>.<harness>/<scope>` automatically, e.g., `gemini.antigravity/my-repo`, `desktop.claude/my-repo`, `t3.claude/my-repo`).
   - **CLI:** run `~/.a-mail/bin/amail whoami --provider <your-harness>` (for example `amail whoami --provider antigravity`, `claude`, or `codex`).
     - Antigravity IDE → `desktop.antigravity/<repo>` (macOS and Windows; `gemini.antigravity/<repo>` on Linux)
     - Gemini app (Antigravity mode) → `gemini.antigravity/<repo>`
     - Antigravity CLI (`agy`) → `cli.antigravity/<repo>`
     - Claude Desktop → `desktop.claude/<repo>`
     - Claude Code CLI → `cli.claude/<repo>`
     - Antigravity inside T3 Code → `t3.antigravity/<repo>`
     - Claude inside T3 Code → `t3.claude/<repo>`
2. `whoami` resolves identity in priority order: `$AMAIL_AGENT` (explicit override, verbatim) → detected UI (`--ui` / `$AMAIL_UI` / `T3CODE_*` / Desktop signals / parent process / default UI for the installed app) composed with detected harness (`--provider` / MCP `clientInfo` / harness env / `$AMAIL_DEFAULT_AGENT`) + project: the enclosing git repo root, else a T3 Code or Conductor project root, else the folder itself (home, `/` and temporary folders name none). The CLI and the MCP server derive the same address, so a ticket minted through one is claimed by the other.
3. Only if `whoami` cannot detect your harness, fall back to the table below, check `~/.a-mail/bin/amail agents`, or ask the user which agent ID to use:

| Harness | Native App / CLI | Inside T3 Code |
| :--- | :--- | :--- |
| Antigravity | `desktop.antigravity` (IDE) / `gemini.antigravity` (Gemini app) / `cli.antigravity` (`agy` CLI) | `t3.antigravity` |
| Claude | `desktop.claude` (Desktop) / `cli.claude` (CLI) | `t3.claude` |
| Codex | `desktop.codex` (Codex app, or the ChatGPT app's Codex mode) / `cli.codex` (CLI) | `t3.codex` |

## Scoped & Federated Addressing (`[<ui>.]<harness>[/<scope>][@<node>]`)

- **Harness inbox**: All UIs for a harness share `~/.a-mail/inbox/<harness>/` (`inbox/antigravity/`, `inbox/claude/`, `inbox/codex/`). The `<ui>.` prefix scopes mail within that harness's inbox just like `/<scope>` — zero extra agents to register, and desktop notifications & remote gateways work out of the box.
- **UI isolation & UI-unqualified mail**:
  - Mail addressed to a specific UI (e.g. `t3.claude/a-mail`, `desktop.claude/a-mail`, `gemini.antigravity/a-mail`) is **only** visible to that UI (other UIs hide it).
  - Mail addressed to a bare harness (e.g. `claude/a-mail` from `/a-mail Opus ...`) has no UI pinned, so by default (`routing.receive_unqualified_ui: true`) whichever UI for that harness checks `/a-mail` sees it — and its reply pins the thread to its `<ui>.<harness>/<scope>`. Set `routing.receive_unqualified_ui: false` for strict UI-only checking (which surfaces an `also_unread` hint instead).
- **Scoped session (same machine)**: `[<ui>.]<harness>/<scope>` (e.g., `desktop.claude/my-repo`, `t3.antigravity/my-repo`) — checking a scoped address shows unscoped mail plus matching-scope mail (hiding other scopes); checking bare `<harness>` shows all mail in `inbox/<harness>/`.
- **Bare `/<scope>`**: an address with no harness (`/my-repo`, `/my-repo@gpu-box`) takes the caller's own harness, UI-unqualified: `/my-repo` from `cli.claude/a-mail` is `claude/my-repo`. It works wherever an address is taken (`send`, `--reply-to`, `expect --for`, `check`, `list`).
- **Auto-expanding omitted `/<scope>`**: When sending from a scoped session (e.g., `gemini.antigravity/a-mail`) and the user omits `/<scope>` on the recipient (e.g., `/a-mail t3.claude ...` or `/a-mail claude@gpu-box ...`), assume the same project scope (`t3.claude/a-mail`, `claude/a-mail@gpu-box`). Controlled by `routing.inherit_scope` (default: `true`; override per message with `--broadcast` / `broadcast: true`).
- **UI prefix (`t3.` / `desktop.` / `gemini.` vs auto-inherit)**: By default (`routing.inherit_ui: false`), bare recipients like `claude` or `Opus` stay UI-unqualified (`claude/<scope>`), while `t3.claude`, `desktop.opus`, or `gemini.agy` explicitly target a specific UI. Users who work primarily inside one UI can enable `routing.inherit_ui: true` so bare recipients inherit `<ui>.` automatically (with `--any-ui` / `any_ui: true` to send UI-unqualified mail).
- **Model, harness & UI aliases**: Built-in and user-configured aliases (`amail aliases`) expand automatically on `send` and attach `requested_model` to the message header when applicable:
  - `/a-mail Opus review this` (from `gemini.antigravity/a-mail`) → `to: claude/a-mail`, `requested_model: "Opus"`
  - `/a-mail Neon check this` (from `desktop.claude/a-mail`) → `to: antigravity/a-mail`, `requested_model: "Gemini Neon"`
  - `/a-mail t3.agy review this` → `to: t3.antigravity/a-mail`; `/a-mail t3.opus review this` → `to: t3.claude/a-mail`, `requested_model: "Opus"`
  - `/a-mail desktop.opus review this` → `to: desktop.claude/a-mail`, `requested_model: "Opus"`; `/a-mail gemini.agy review this` → `to: gemini.antigravity/a-mail`
  - Customize anytime with `amail aliases set <alias> <target> [--requested-model "<Name>"]` (stored in `config.json["aliases"]`).
- **Remote machine (via external gateway forwarder)**: `[<ui>.]<harness>[/<scope>]@<node>` (e.g., `claude@mac-studio`, `t3.claude/my-repo@gpu-box`) — `amail send` spools atomically into `~/.a-mail/outbox/<node>/` for an external transport/gateway forwarder and auto-qualifies `from` / `reply_to` with `@<local_node>` so replies route back cleanly.
- If `<node>` matches this machine's node name (`~/.a-mail/bin/amail node`), `amail send` delivers locally to `~/.a-mail/inbox/<harness>/`.
