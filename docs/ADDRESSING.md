# Addressing

An address decides which sessions pick a message up, so it is the first thing to check when mail goes missing.

This document explains the addressing rules that [spec/bus.md §4](spec/bus.md#4-addressing) states for every bus, and describes how `amail` derives a session's address and which routing settings it offers. Where the two cover the same rule, the specification is normative.

## Quick Reference

An address names the harness whose sessions should pick a message up. You usually type just the harness, and a-mail adds the repository you are working in:

| You type | It reaches |
| :--- | :--- |
| `claude` (or `cc`) | Claude Code sessions on this repository, in any app |
| `antigravity` (or `agy`) | Antigravity sessions on this repository |
| `codex` | Codex sessions on this repository |
| `t3.claude`, `desktop.claude` | Claude Code in that app only (T3 Code, Claude Desktop) |
| `claude/other-repo` | Claude Code sessions on another repository |
| `/other-repo` | Sessions of your own harness on another repository (`claude/other-repo` from Claude Code) |
| `codex@gpu-box` | Codex on another machine, through a forwarder you provide |

Model names are aliases for the harness that runs them: `opus`, `sonnet`, `haiku` and `fable` deliver to `claude`; `neon` and `gemini` to `antigravity`; `gpt` and `o3` to `codex`. The model travels in the message's `requested_model` header, never in the address.

The full form is `[<ui>.]<harness>[/<scope>][@<node>]`; `amail whoami` prints your own. [Addressing & Routing](#addressing--routing) has the rules.

## Addressing & Routing

Every `a-mail` address follows a single canonical grammar:

```text
[<ui>.]<harness>[/<scope>][@<node>]
```

| Part | Required | Meaning & Examples |
| :--- | :--- | :--- |
| `<ui>.` | No | Frontend or multi-agent control plane (`gemini`, `desktop`, `cli`, `t3`, `conductor`, `cursor`, `windsurf`, `opencode`). Shorthands `t3code` and `t3-code` normalize to `t3`. |
| `<harness>` | Yes | Underlying AI harness that owns the inbox directory `~/.a-mail/inbox/<harness>/` (`antigravity`, `claude`, `codex`, or custom agents added with `amail agents add`). |
| `/<scope>` | No | Project or repository slug: the enclosing `.git` root, else a workspace env var like `T3CODE_PROJECT_ROOT` / `CONDUCTOR_WORKSPACE_PATH`, else the folder's own name. Home, `/` and temporary folders name no project. |
| `@<node>` | No | Target machine name for multi-machine forwarding (see [Multi-Machine Forwarding](GUIDE.md#multi-machine-forwarding-node)). In an endorsement's spender only, `@any` means every node. |

Model preferences (such as `Opus` or `Gemini Neon`) travel in the `requested_model` frontmatter header rather than in the address, and are set automatically by model aliases or `--requested-model`.

### Multi-UI & T3 Code Identity (`amail whoami`)

All frontends for a harness share one inbox directory (`~/.a-mail/inbox/antigravity/`, `inbox/claude/`, `inbox/codex/`). The `<ui>.` prefix scopes sessions within that inbox so running the same harness in multiple apps on the same repo — for example **Claude Desktop**, **Claude Code CLI**, and **T3 Code** — never collides and requires no extra agent registration:

| Harness | Native app | CLI | Inside T3 Code |
| :--- | :--- | :--- | :--- |
| Antigravity | `desktop.antigravity/<repo>` (Antigravity IDE), `gemini.antigravity/<repo>` (Gemini app) | `cli.antigravity/<repo>` (`agy`) | `t3.antigravity/<repo>` |
| Claude | `desktop.claude/<repo>` | `cli.claude/<repo>` | `t3.claude/<repo>` |
| Codex | `desktop.codex/<repo>` | `cli.codex/<repo>` | `t3.codex/<repo>` |

Antigravity's three apps share one harness, so a handoff from the IDE to the CLI or the Gemini app on the same repo needs the UI to tell them apart. `whoami` takes it from the path of the nearest Antigravity executable:

| Executable | UI |
| :--- | :--- |
| anything inside the IDE's install: `Antigravity.app` on macOS, `%LOCALAPPDATA%\Programs\antigravity\` on Windows (the IDE's `language_server`) | `desktop` |
| the `agy` inside `Gemini.app` (macOS) | `gemini` |
| any other `agy` or `agy.exe` | `cli` |

It finds that path among the parent processes, or in `$ANTIGRAVITY_AGENTAPI_EXE` when Antigravity's sandbox blocks `ps` (a shell command the agent runs). The CLI started in the IDE's terminal is the nearer process, so it stays `cli`. Subagent runs started by `amail invoke` reply as `cli.antigravity` too.

| Platform | Limit |
| :--- | :--- |
| Windows | `whoami` does not walk parent processes, so the UI comes only from `$ANTIGRAVITY_AGENTAPI_EXE`. MCP `amail_whoami` gets the `gemini` default unless the MCP server inherits that variable. |
| Linux | No IDE install path is known, so the IDE reports the `gemini.antigravity` default. |

A harness's own app sets the UI only for that harness, while a control plane (T3 Code, Cursor, …) hosts any harness. Claude Code in the Antigravity IDE's terminal is `cli.claude`, not `desktop.claude`, and an `agy` started by Claude Desktop is `cli.antigravity`, not the IDE's `desktop.antigravity`.

`amail whoami` (and MCP `amail_whoami`) resolves your session identity automatically in priority order:

1. **`$AMAIL_AGENT`** — explicit override, used verbatim.
2. **Composed `<ui>.<harness>/<scope>`**:
   - **UI**: `--ui` / `$AMAIL_UI` → control-plane env vars (`T3CODE_*`, `T3_CODE_*`, `CONDUCTOR_*`, `CURSOR_*`, `WINDSURF_SESSION`, `OPENCODE_SESSION`) → MCP `clientInfo` → Desktop signals / parent process ancestry (an enclosing control plane, else the harness's own app: Claude.app, Codex.app or ChatGPT.app's Codex mode (the ChatGPT main executable, since its bundled `codex` CLI is also the one on `PATH`), or the nearest Antigravity executable) → `$ANTIGRAVITY_AGENTAPI_EXE` → harness default (`gemini` for `antigravity`, `cli` for `claude`/`codex`).
   - **Harness**: `--provider` → MCP `clientInfo` → harness env vars (`ANTIGRAVITY_*`, `CLAUDECODE` / `CLAUDE_CODE_*`, `CODEX_*`) → `$AMAIL_DEFAULT_AGENT`. Control-plane-global env vars such as `CLAUDE_AGENT_SDK_*` are ignored under wrappers so T3 Code threads don't misidentify their provider.
   - **Scope**: nearest enclosing `.git` root → explicit non-git `cwd` → `T3CODE_PROJECT_ROOT` / `CONDUCTOR_WORKSPACE_PATH`.

### Expansion Rules (on `send`)

When you run `amail send --to <recipient>` (or MCP `amail_send` / `/a-mail <recipient> ...`), the recipient is expanded in three stages (skipped for inherited `reply` targets so replies return verbatim to the sender). A bare `/<scope>[@<node>]` first takes the sender's own harness, UI-unqualified (`/other-repo` from `cli.claude/my-repo` is `claude/other-repo`); the same holds wherever a-mail takes an address, such as `--reply-to`, `expect --for`, `check`, `list` and `count`.

1. **Alias expansion** (built-in defaults + `config.json["aliases"]`):
   - **Model aliases** expand to the owning harness and set `requested_model`:
     `opus` → `claude` (`Opus`), `sonnet` → `claude` (`Sonnet`), `haiku` → `claude` (`Haiku`), `fable` → `claude` (`Fable`), `neon` → `antigravity` (`Gemini Neon`), `gemini` → `antigravity` (`Gemini`), `gpt` → `codex` (`GPT`), `o3` → `codex` (`o3`).
   - **Harness & UI shorthands**: `agy` → `antigravity`, `cc` → `claude`, `t3code` / `t3-code` → `t3`.
   - **Composable with `<ui>.`, `/<scope>`, and `@<node>`**: dotted forms like `t3.opus`, `t3code.agy`, or `desktop.claude/my-repo@gpu-box` preserve the UI prefix, scope, and node while expanding any aliases.
   - Built-in aliases yield automatically if you register a harness with the same name (`amail agents add`). Customize aliases anytime with `amail aliases set <alias> <target> [--requested-model "<Name>"]`.
2. **Optional UI inheritance (`routing.inherit_ui`, default `false`)**:
   - By default, bare recipients (`claude`, `opus`) stay **UI-unqualified** (`claude/<scope>`), while prefixed recipients (`t3.claude`, `desktop.claude`, `gemini.agy`) target that specific UI.
   - If you work primarily inside one control plane (such as T3 Code), enable `routing.inherit_ui` so bare recipients automatically inherit your `<ui>.` prefix (override per message with `--any-ui`).
3. **Scope inheritance (`routing.inherit_scope`, default `true`)**:
   - Sending from a scoped session (e.g., `t3.antigravity/my-repo`) to a recipient that omits `/<scope>` automatically appends your `/<scope>` (`claude/my-repo`, `t3.claude/my-repo`, `codex/my-repo@gpu-box`).
   - Override per message with `--broadcast` to send unscoped, or disable globally with `routing.inherit_scope=false`.

**Examples** (sending from `t3.antigravity/my-repo` with default routing settings):

| Input (`--to`) | Expanded `to` | `requested_model` | Delivery |
| :--- | :--- | :--- | :--- |
| `opus` | `claude/my-repo` | `Opus` | `inbox/claude/` (any UI on `my-repo`) |
| `t3.opus` | `t3.claude/my-repo` | `Opus` | `inbox/claude/` (T3 Code only) |
| `t3code.agy` | `t3.antigravity/my-repo` | *(none)* | `inbox/antigravity/` (T3 Code only) |
| `desktop.claude` | `desktop.claude/my-repo` | *(none)* | `inbox/claude/` (Claude Desktop only) |
| `neon/other-repo` | `antigravity/other-repo` | `Gemini Neon` | `inbox/antigravity/` (`other-repo` scope) |
| `codex` with `--broadcast` | `codex` | *(none)* | `inbox/codex/` (all scopes, any UI) |
| `claude@gpu-box` | `claude/my-repo@gpu-box` | *(none)* | `outbox/gpu-box/` (remote forwarder) |

### Inbox Filtering & UI Isolation (on `check` / `list` / `read`)

- **UI-targeted mail** (e.g., `to: t3.claude/my-repo`) is only shown to that UI (`t3.claude`); other UIs for the same harness (`desktop.claude`, `cli.claude`) hide it.
- **UI-unqualified mail** (e.g., `to: claude/my-repo` from `/a-mail Opus ...`) is visible to whichever UI checks that harness when `routing.receive_unqualified_ui` is `true` (the default); replying pins the thread to that UI's `<ui>.<harness>/<scope>`. Set `routing.receive_unqualified_ui` to `false` for strict UI-only inboxes — with `routing.hint_unqualified_inbox` enabled (default `true`), `check` still surfaces a hint when bare-harness mail is waiting.
- **Scope filtering**: checking `<ui>.<harness>/<scope>` shows unscoped mail plus matching-scope mail (hiding other repos); checking bare `<harness>` shows all mail in `inbox/<harness>/`.

`check`, `list` and `read` apply these rules to the caller's own address unless given another:

| Command | Default | Another address | Every session's mail |
| :--- | :--- | :--- | :--- |
| `check` / `amail_check` | The caller's inbox | `check <address>` | — |
| `list` / `amail_list` | The caller's inbox; outside the inbox, mail to or from the caller. `--state all` applies each rule by the row's own state | `list <address>` or `--agent <address>` / `agent` | `--all` / `all: true` |
| `read` / `amail_read` | A message to or from the caller; another session's is refused | `--agent <address>` / `agent` | `--all` / `all: true` |

An address without `@<node>` is on this machine's node. `list` and `read` count mail to or from another node as that node's: a message spooled in the outbox `to: claude@gpu-box`, or delivered here `from: claude@gpu-box`, is not mail of this machine's `claude` sessions, and a session sees it only when its address names the node (`list --agent claude@gpu-box`). A local sender's outbox mail is `from: <address>@<this node>`, so it stays the sender's own. `check` reads an inbox, which holds only this node's mail.

`--state all` lists the four states together. Mail the caller sent to another session is that session's inbox mail, so it appears in the caller's `--state all` once the recipient moves it to `processing` or `archive`; `read <id>` opens it before then.

A bare `/<scope>` (`list /my-repo`, `--agent /my-repo`) names the caller's own harness in that scope. An empty address is an error; MCP reads an `agent` of `""` as omitted, since MCP clients fill optional strings with `""`, and refuses one of spaces alone. A transport holding the lease (`list --state outbox --lease <token>`) lists the whole outbox; in any other state the lease does not widen the list. When the CLI cannot work out the caller's address, `list` and `read` refuse rather than show every session's mail; pass `--agent`, set `AMAIL_AGENT`, or pass `--all`. [POLICY.md](POLICY.md#scope-separates-mail-not-people) explains why this is a convenience and not isolation.

### Example Use Cases

- **Cross-app second opinion (Antigravity IDE → Claude Desktop)**:
  From Antigravity (`desktop.antigravity/my-repo`), run `/a-mail Opus review the auth refactor`. `Opus` expands to `claude/my-repo` with `requested_model: "Opus"`. When you run `/a-mail` in Claude Desktop (`desktop.claude/my-repo`), it sees the unread mail, and its reply pins the thread back to `desktop.antigravity/my-repo`.
- **Handoff between apps on one harness (Antigravity IDE → Antigravity CLI)**:
  From the IDE (`desktop.antigravity/my-repo`), run `/a-mail cli.agy finish the migration in the terminal`. `cli.agy` expands to `cli.antigravity/my-repo`, so only an `agy` session on `my-repo` sees it; the IDE and the Gemini app hide it.
- **Keeping T3 Code threads isolated from Desktop / CLI**:
  If you run Claude inside **T3 Code** (`t3.claude/my-repo`) alongside a separate Claude Desktop window (`desktop.claude/my-repo`), send `/a-mail t3.opus review the migration` (or `/a-mail t3.agy check the failing test` for T3 Antigravity). Claude Desktop ignores `t3.claude` mail. If you live mostly in T3 Code, enable `amail config set routing.inherit_ui true` so bare `/a-mail opus ...` stays inside `t3.` by default (use `--any-ui` whenever you want any UI to pick it up).
- **Multiple repositories open at the same time**:
  With separate sessions on `backend` and `frontend`, sending `/a-mail claude ...` from `backend` auto-inherits `/backend` so your `frontend` session isn't distracted. To message across repos intentionally, pass the target scope explicitly: `/a-mail claude/frontend update the client for the new schema`.
- **Broadcasting across all repos for a harness**:
  When a message isn't tied to a single repo (such as a shared config change or workstation note), pass `--broadcast` (`amail send --to claude --broadcast ...`) to omit `/<scope>` so every scoped session for that harness sees it.
- **Handing off work to another machine (`@<node>`)**:
  From your laptop on `ml-app`, run `/a-mail codex@gpu-box run the full benchmark suite`. Scope inheritance expands it to `codex/ml-app@gpu-box`, spools it into `~/.a-mail/outbox/gpu-box/`, and qualifies `from` with `@<local-node>` so replies route back to your laptop once forwarded.

### Routing Preferences & Custom Aliases

```bash
# Inspect or tune routing behavior
~/.a-mail/bin/amail config
~/.a-mail/bin/amail config set routing.inherit_ui true
~/.a-mail/bin/amail config set routing.receive_unqualified_ui false

# Inspect or add recipient aliases
~/.a-mail/bin/amail aliases
~/.a-mail/bin/amail aliases set review t3.claude --requested-model "Opus"
```
