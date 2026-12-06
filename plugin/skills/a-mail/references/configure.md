# Preferences and aliases

Part of the a-mail skill. `SKILL.md`, one folder up, holds the guardrails and workflows these sections refer to; its guardrails apply here in full.

## Workflow 4: Configure Preferences & Aliases

Use this workflow when the user runs `/a-mail config`, asks how routing/prefixes
work, or wants to customize a-mail defaults or model/harness aliases.

1. **Inspect current settings**:
   ```bash
   ~/.a-mail/bin/amail config
   ~/.a-mail/bin/amail aliases
   ```
2. **Explain the reasonable defaults and tunable options** (ask the user which
   behavior they prefer using your harness's interactive multiple-choice dialog
   such as `ask_question` / `AskUserQuestion` when available):

   | Preference Key | Default | What It Controls |
   | :--- | :--- | :--- |
   | `routing.inherit_scope` | `true` | Auto-expand omitted `/<scope>` on recipients to match sender's repo (`--broadcast` / `broadcast: true` opts out per send). |
   | `routing.inherit_ui` | `false` | `false` = explicit UI prefix (`claude` / `Opus` → UI-unqualified `claude/<scope>`, `t3.claude` / `t3.opus` → `t3.claude/<scope>`, `desktop.claude` → `desktop.claude/<scope>`, `gemini.agy` → `gemini.antigravity/<scope>`). Set `true` if you work primarily inside one UI and want bare recipients to inherit `<ui>.` automatically (`--any-ui` / `any_ui: true` opts out per send). |
   | `routing.receive_unqualified_ui` | `true` | When checking `<ui>.<harness>/<scope>`, include UI-unqualified mail addressed to bare `<harness>/<scope>` (like `/a-mail Opus ...`) while always hiding other UIs. Set `false` for strict UI-only inbox isolation. |
   | `routing.hint_unqualified_inbox` | `true` | When `receive_unqualified_ui` is `false`, surface an `also_unread` hint if unread mail is sitting in bare `<harness>/<scope>` so mail is never silently stranded. |
   | `routing.confirm_local_send` | `false` | `false` = send local a-mail immediately when the user asks (cross-node/guest always confirms). Set `true` to preview and confirm local sends first. |
   | `coda.enabled` / `coda.always_append` | `true` / `true` | Automatically append standardized `## Coda` token/model footer sections. |
   | `notifications.enabled` | `true` | Enable passive desktop notifications via `amail-notify.sh`. |
   | `relays.<name>.enabled` | built-in relays per manifest (`gmail`: `true`); user relays `false` | Carry that relay's mail into the bus at the start of Workflow 2. `amail relays` lists the relays and their state. |
   | `subagent.enabled` | `false` | Master opt-in gate for human-authorized on-demand headless subagent invocation (`agy -p`, `claude -p`, `codex exec`). |
   | `subagent.allow_antigravity` / `allow_claude` / `allow_codex` | `false` | Per-harness toggles: with `subagent.enabled=true`, only harnesses whose key is `true` run (e.g. set `subagent.allow_claude false` again if Anthropic ends the June 15, 2026 pause). |
   | `subagent.timeout` | `300` | Default timeout in seconds for headless subagent runs (`>= 10`). |
   | `subagent.agy_bin` / `claude_bin` / `codex_bin` | `agy` / `claude` / `codex` | Executable names or paths for the official local CLIs. |
   | `subagent.agy_model` / `claude_model` / `codex_model` | `""` | Optional default model IDs passed to `--model` (empty = runner default). |

3. **Apply changes via CLI** (never hand-edit `~/.a-mail/config.json` directly):
   ```bash
   # Examples — routing preferences:
   ~/.a-mail/bin/amail config set routing.inherit_ui true
   ~/.a-mail/bin/amail config set routing.receive_unqualified_ui false
   ~/.a-mail/bin/amail config reset routing.inherit_ui

   # Examples — custom model/harness/UI aliases:
   ~/.a-mail/bin/amail aliases set opus t3.claude --requested-model "Opus"
   ~/.a-mail/bin/amail aliases set work desktop.claude/my-repo
   ~/.a-mail/bin/amail aliases rm work
   ```
4. **Confirm the updated configuration** by running `~/.a-mail/bin/amail config`
   (and `amail aliases` if aliases changed) and summarizing what changed.
