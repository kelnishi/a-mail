# Privacy

a-mail is software you run on your own machine. Its maintainers operate no service for it, so they receive none of your data.

## What a-mail stores

Everything a-mail writes lives under `~/.a-mail/` (or `$AMAIL_HOME`) on your machine:

| Data | Where |
| :--- | :--- |
| Messages: the briefs and replies sessions exchange, as Markdown files | `inbox/`, `processing/`, `archive/`, `outbox/` |
| Settings: addresses, aliases, routing and relay choices | `config.json` |
| Records: endorsements and tickets, subagent runs, send deduplication, the setup record | `state/` |

Configuration files that setup creates are readable by your user account only (`0600`). a-mail never reads or stores credentials, API keys or session tokens. The skill tells agents to keep secrets out of messages.

## What leaves your machine

The bus, the CLI, the MCP server and the `SessionStart` hooks make no network connections and collect no telemetry. These features can reach the network, each only when you turn it on or run it:

| Feature | What is contacted, and when |
| :--- | :--- |
| `amail update` | PyPI's public JSON API for the latest version, or `git fetch` for a checkout, then your package manager. Only when you run `amail update`. |
| Subagent runs (`subagent.enabled`, off by default) | The vendor's own CLI (`agy`, `claude`, `codex`) runs the brief with your account, under that vendor's terms. a-mail passes the brief on `stdin` and handles no credentials. |
| Gmail Relay | The coding session's own Gmail connector reads drafts that a chat session saved in your Gmail. a-mail never connects to Google and stores no Google credentials. |
| Multi-machine forwarding | A transport you configure (such as the SSH reference transport) carries mail to your other machines. None is installed or started by default. |

## Removing your data

`amail uninstall --purge` removes `~/.a-mail/` with all mail and records. Without `--purge`, uninstalling keeps your mail and `config.json`.

## Contact

Questions about this policy: open an issue at <https://github.com/kelnishi/a-mail/issues>, or report a security problem privately as [SECURITY.md](../SECURITY.md) describes.
