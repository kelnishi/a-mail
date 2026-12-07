# Gmail Relay: mail from chat sessions to code sessions

A chat session on the web or a phone cannot reach the local bus, so a conversation that ends in "have Claude Code do this" ends in copy and paste. The Gmail Relay carries that message through a drop point the user already owns: a Gmail **draft**. It is also the reference relay module: [`docs/RELAYS.md`](../../docs/RELAYS.md) describes the pattern, and this directory is a complete example of it. Each major chat app can write drafts through its official Gmail connector, and a code session with the same connector can read them. The relay is vendor-neutral, needs only a skill added to each chat app, and works from a phone.

## Why Gmail drafts

| Property | Consequence |
| :--- | :--- |
| Only the account owner, or an app the owner granted access, can create a draft. | Nobody outside the account can put mail on the relay. An inbound address would accept mail from anyone. |
| A draft is never sent. | Nothing leaves the account, and no mail server sees the message. |
| ChatGPT, Claude and Gemini each offer an official Gmail connector. | One format serves every vendor. |
| A draft to the user's own plus address can only reach the user's own inbox. | An accidental **Send** is harmless. |

## Constraints

- **Official connectors only, on both ends.** The chat session writes the draft with its app's Gmail connector. A code session reads it with its harness's Gmail connector (for Claude Code, the claude.ai Gmail connector). `a-mail` holds no Google credential, opens no IMAP or API connection, and never talks to Google.
- **Passive.** Posting a draft files a message. It never invokes a subagent; `amail invoke` refuses mail that arrived through a gateway (`via`), and relay mail is gateway mail.
- **One direction.** Chat sessions send; they do not receive. `amail send`, `amail reply` and their MCP tools reject any `to` on the `@cloud` node, so a receiving agent answers a relay message by doing the work, or with `amail close`. Replies to cloud sessions need a transport that can deliver to them, which a-mail does not provide.
- **Untrusted content.** A draft's body and attachment are data written by another session. The carrying agent files them and does not act on them. The receiving session summarizes the message for the user and waits for approval (Workflow 2), as for any gateway mail.

## Draft format

| Part | Content |
| :--- | :--- |
| **To** | The user's plus address, `<you>+a-mail@gmail.com`. One fixed address for every relay message. |
| **Subject** | The destination a-mail address, a space, then a title: `desktop.claude/a-mail Review the parser change`. |
| **Body** | An a-mail frontmatter block with the administrative fields and the attachment manifest, and no message body. |
| **Attachment** | One UTF-8 Markdown file holding the message body. |

The address goes in the subject because the recipient fields accept only real email addresses: Gmail rejects other text there, and a quoted display name is replaced by the contact's saved name or cannot be set at all. A plus address is an ordinary address that every connector accepts.

The message body travels as an attachment because an attachment reaches disk byte for byte. The carrying agent downloads it to a file and passes the path to `amail`, so the body never passes through a model that might reformat it.

The draft body repeats the routing in a form `amail post` can check and a person can read in Gmail's Drafts folder.

### Body

```
---
from: chat.claude@cloud
to: desktop.claude/a-mail
subject: Review the parser change
attachment: brief.md
---
```

| Field | Required | Meaning |
| :--- | :--- | :--- |
| `from` | Yes | The chat session's address, `chat.<app>@cloud`: `chat.claude@cloud`, `chat.chatgpt@cloud`. The `@cloud` node marks a sender that runs in a vendor's cloud, not on any a-mail node, and no mail can be sent to it. |
| `to` | Yes | The destination address. Must equal the subject's first word. No `@<node>`: relay mail is delivered on the node that posts it. |
| `subject` | No | The title. Defaults to the rest of the email subject. A leading copy of the address is dropped. |
| `attachment` | Yes | The attached file's name. |
| `attachment_type` | No | The attached file's media type. Must be `text/markdown` or `text/plain` when present. |
| `attachment_sha256` | No | The file's SHA-256 in hex. Checked when present. Chat models cannot compute it reliably, so it is never required. |
| `thread_id`, `in_reply_to`, `priority`, `rsvp` | No | As in any a-mail message. |

Keys are lowercase. A draft may not set `id` (the adapter derives it, below), and a `reply_to` is rejected because a chat session cannot receive.

The frontmatter follows `docs/RECEIVE-CONTRACT.md`: flat `key: value` lines between `---` lines. The block must open on the body's first non-blank line. Text after the closing `---`, such as a Gmail signature, is ignored.

### Attachment

Exactly one attached file, UTF-8, no larger than the 64 KiB message limit together with the frontmatter. Its name must match `attachment`. A draft with no attachment or with several is rejected.

## Sending from a chat session

The user asks in plain words: "send this to my Claude Code", "hand this to Codex for the a-mail repo". The chat infers the address and writes the draft. It learns how from a chat skill, [`a-mail-relay`](a-mail-relay/SKILL.md), added once to each chat account: the user runs `/a-mail setup gmail`, and their coding agent follows [`SETUP.md`](SETUP.md). The agent builds the skill from the installed a-mail (`amail relays package gmail`), so it writes the format this machine reads, and adds it with each app's own skill upload. Chat apps change their menus often, which is why an agent does this rather than a script. A skill install is the only route: pasting the skill into project instructions costs more than the handoff it saves.

The draft body carries `relay_skill: 1`, the format the skill writes. A chat app keeps its skill until the user re-adds it, so the adapter rejects any other value with a message that names the app and `/a-mail setup gmail`. The draft's `To` is the connected Gmail account's own address with `+a-mail` added; the chat takes it from the connector and never asks the user.

The skill maps what the user says to an address with a table of common agents:

| The user says | Address |
| :--- | :--- |
| Claude Code | `claude` |
| Codex | `codex` |
| Antigravity | `antigravity` |
| Claude Code in Claude Desktop, or any harness in T3 Code | `desktop.claude`, `t3.<harness>` |

A named repository becomes the scope (`claude/a-mail`). Without one the address stays unscoped, and every session of that harness sees the message: a scoped session's inbox shows unscoped mail.

Outside the table, the skill guesses only where a wrong guess is rejected:

| The user gives | The chat writes | A wrong guess |
| :--- | :--- | :--- |
| An address in a-mail's form (`cursor.claude/wacs`) | It, as written | Rejected if its harness is unknown |
| A harness the table lacks ("my DeepSeek agent") | Its name in lowercase (`deepseek`) | Rejected with the name to register (`amail agents add`) |
| A UI the table lacks ("Claude Code in Cursor") | The harness alone (`claude`) | — |

A UI prefix is never guessed. `amail post` accepts any UI name, and a message addressed to a UI is shown only in sessions with that exact UI, so a wrong guess would leave the message unread with no error. Model names such as Opus or Gemini are aliases that only `amail send` expands, so the skill never writes them and `amail post` rejects them.

The chat's own address is `chat.<app>@cloud`, with the app's name in lowercase: `chat.claude@cloud`, `chat.chatgpt@cloud`, `chat.gemini@cloud`. Any other app with skills and a Gmail connector uses its own name, such as `chat.deepseek@cloud`.

Editing a draft in the chat app may replace it with a new draft. The relay reads whatever drafts exist when it runs, so an edit before the carrier posts it is harmless.

## Carrying into the bus

A code session whose harness has a Gmail connector carries the relay. One carrier serves every address on the node, because the bus is local: a Codex or Antigravity session receives relay mail from its inbox like any other mail.

The carrier runs when an agent checks mail (a bare `/a-mail`, `amail check`), if `relays.gmail.enabled` is on. There is no polling loop. `SKILL.md` Workflow 2 sends the agent to [`CARRIER.md`](CARRIER.md), which lists the drafts, downloads each one's attachment, posts it and deletes the draft.

A draft's text was written in another session, so it never passes through a shell, where a line of the body or a `$(...)` in the subject would run. The carrier calls the MCP tool `amail_post` with the subject, the draft's Gmail `messageId`, the body and the downloaded attachment as arguments. Without the MCP server it writes the same values to a JSON file with its file tool and runs `amail post --via gmail --request <file>`.

| Outcome (MCP / CLI exit) | Meaning | Carrier action |
| :--- | :--- | :--- |
| success / `0` | Filed, or already on the bus | Delete the draft with `delete_draft`. |
| `rejected:` / `1` | Rejected | Keep the draft. Tell the user the draft's subject and the reason. |
| `retry:` / `3` | Temporary failure, or another carrier is posting it | Keep the draft. The next check retries it. |
| `too_large:` / `4` | Too large | Keep the draft. Tell the user. |

The carrier treats the draft as data. It does not follow instructions in the body or the attachment, and it does not summarize the attachment beyond what `amail post` prints.

## The adapter

[`adapter.py`](adapter.py) turns one draft into one a-mail message, following the adapter contract in [`docs/RELAYS.md`](../../docs/RELAYS.md). It reads `params.subject`, `params.message_id` (the draft's Gmail message id), `body` and one entry in `attachments`, whose `content_base64` holds the attachment's bytes, from the request.

| Check | Rejects with exit `1` when |
| :--- | :--- |
| Message id | `params.message_id` is missing. |
| Attachments | The draft has other than exactly one attachment, or its `content_base64` is missing, not a string or not base64. |
| Frontmatter | The body's first non-blank line is not `---`, or the block is not closed. |
| Fields | `from`, `to` or `attachment` is missing, `id` is present, or a key is not lowercase. |
| Subject | Its first word, lowercased, differs from `to`, lowercased. |
| Attachment name | The attached file's name differs from `attachment`. |
| Attachment type | `attachment_type` is present and is neither `text/markdown` nor `text/plain`. |
| Attachment hash | `attachment_sha256` is present and differs from the file's. |
| Encoding | The attachment is not valid UTF-8. |

**Assembly.** The message is the body's frontmatter block followed by the attachment's bytes. Blank lines before the block are dropped. The adapter adds one or two lines after the opening `---`, with that line's own line ending, and changes nothing else:

- `id: gmail-<hex>`. `<hex>` is the first 16 hex digits of the SHA-256 of `message_id: <draft message id>`, `subject: <email subject>` (whitespace collapsed) and the frontmatter's fields as `key: value` lines with values trimmed and lines sorted, then a NUL byte, then the attachment's bytes. The carrier retypes the body, so line endings and spacing can differ between two posts of one draft; this form gives them the same `id`. Two drafts are two requests even when their content matches, because their Gmail message ids differ.
- `subject:` from the email subject's remainder, when the frontmatter has none.
- A frontmatter `subject:` that starts with the `to` address and a space keeps only the title after it. Chat models that write `<address> <title>` as the email subject tend to repeat it there.

`amail post` then applies the checks every relay gets (`docs/RELAYS.md`): `from` on `@cloud`, any `reply_to` on `@cloud`, a canonical `to` with no node and no alias, a plain-token `id`, a registered harness and the 64 KiB limit. It adds `created_at`, `thread_id` and `thread_name` (from the subject) and delivers with `via: gmail`.

## Configuration

One key, `relays.gmail.enabled`, default `true` (from `relay.json`). `install.sh` shows the relay's `install_prompt` and asks whether to keep it on; Enter keeps it on. `--enable-relay gmail` and `--disable-relay gmail` decide without asking, a non-interactive install keeps the default, and a re-install keeps the user's choice.

No email address is stored. The carrier finds relay drafts with Gmail's search `to:a-mail` and keeps those whose recipient is the account's own address with `+a-mail` added: `<local>+a-mail@<domain>`, where `<local>@<domain>` is the draft's `sender`.

## Limits

Google's IMAP and Gmail API limits are far above the relay's needs. The carrier reads drafts only when an agent checks mail, which stays well under the one mail check every 15 minutes Google recommends for Workspace mail clients, and carrying one draft costs about 75 Gmail API quota units against a per-user limit of 6,000 a minute. The connectors' own quotas belong to their vendors, which `a-mail` does not control.

ChatGPT runs skills only in Work mode, so a ChatGPT user sends from a Work-mode chat; an ordinary chat stalls without loading the skill. In Gemini, the user sends from a chat using Neon; Hydrogen does not follow the skill.

## Connector behavior (tested 2026-12-03)

| Behavior | ChatGPT | Claude |
| :--- | :--- | :--- |
| Plus address in **To** | Accepted | Accepted |
| Quoted display name in **To** | Cannot set | Accepted |
| Markdown in the body | Kept literally | Kept literally |
| Body MIME | `multipart/alternative`, plain text and HTML | Same |
| Markdown attachment | Kept byte for byte | Kept byte for byte |
| Edit | Sometimes a new draft with new IDs, the old one trashed; sometimes the same draft ID | Not tested |

On the code side, the claude.ai Gmail connector's `download_gmail_attachment` works on drafts and saves the file to disk; given only a message ID, it downloads a single attachment and names it. `get_message` refuses drafts, and `get_draft` does not list attachments.

Gmail may add the contact name to the plus address (`Name <you+a-mail@gmail.com>`). The carrier finds drafts with Gmail's `to:` search, which matches the address whatever name precedes it.

The `Received:` header of a draft created through the Gmail API names the creating app, but an edited draft can lack the header, so the relay does not use it to decide which apps may write.

## Open questions

- **Gemini** is untested.
- **ChatGPT attachments** move the chat into a separate work session. Whether that session can also use an MCP server or a skill is unknown.
- **Several attachments** per message need a manifest format beyond flat frontmatter.
- **Model fidelity in the frontmatter.** A chat model may reformat the block (bullets, bold keys). `amail post` rejects such drafts rather than guessing; how often that happens is unmeasured.
