# Gmail Relay: mail from chat sessions to code sessions

A chat session on the web or a phone cannot reach the local bus, so a conversation that ends in "have Claude Code do this" ends in copy and paste. The Gmail Relay carries that message through a drop point the user already owns: a Gmail **draft**. Each major chat app can write drafts through its official Gmail connector, and a code session with the same connector can read them. The relay is vendor-neutral, needs only a skill added to each chat app, and works from a phone.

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
- **One direction.** Chat sessions send; they do not receive. `amail send`, `amail reply` and their MCP tools reject any `to` on the `@cloud` node, so a receiving agent answers a relay message by doing the work, or with `amail close`. Replies to cloud sessions are planned through Izakaya guest passes.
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
| `subject` | No | The title. Defaults to the rest of the email subject. |
| `attachment` | Yes | The attached file's name. |
| `attachment_type` | No | The attached file's media type. Must be `text/markdown` or `text/plain` when present. |
| `attachment_sha256` | No | The file's SHA-256 in hex. Checked when present. Chat models cannot compute it reliably, so it is never required. |
| `id` | No | A message ID. `amail post` derives one when absent (see below). |
| `thread_id`, `in_reply_to`, `priority`, `rsvp` | No | As in any a-mail message. |

The frontmatter follows `docs/RECEIVE-CONTRACT.md`: flat `key: value` lines between `---` lines. The block must open on the body's first non-blank line. Text after the closing `---`, such as a Gmail signature, is ignored.

### Attachment

Exactly one attached file, UTF-8, no larger than the 64 KiB message limit together with the frontmatter. Its name must match `attachment`. A draft with no attachment or with several is rejected.

## Sending from a chat session

The user asks in plain words: "send this to my Claude Code", "hand this to Codex for the a-mail repo". The chat infers the address and writes the draft. It learns how from a chat-side skill, `skills/gmail-relay/SKILL.md`, which the user adds to each chat app once (a Claude skill, or a ChatGPT or Gemini project's instructions).

The skill holds a closed table of addresses, so a chat never invents a form that `amail post` would reject:

| The user says | Address |
| :--- | :--- |
| Claude Code | `claude` |
| Codex | `codex` |
| Antigravity | `antigravity` |
| Claude Code in Claude Desktop, or any harness in T3 Code | `desktop.claude`, `t3.<harness>` |

A named repository becomes the scope (`claude/a-mail`). Without one the address stays unscoped, and every session of that harness sees the message: a scoped session's inbox shows unscoped mail. Model names such as Opus or Gemini are aliases that only `amail send` expands, so the skill never offers them and `amail post` rejects them.

The chat's own address is `chat.<app>@cloud`: `chat.claude@cloud`, `chat.chatgpt@cloud`, `chat.gemini@cloud`.

Editing a draft in the chat app may replace it with a new draft. The relay reads whatever drafts exist when it runs, so an edit before the carrier posts it is harmless.

## Carrying into the bus

A code session whose harness has a Gmail connector carries the relay. One carrier serves every address on the node, because the bus is local: a Codex or Antigravity session receives relay mail from its inbox like any other mail.

The carrier runs when an agent checks mail (a bare `/a-mail`, `amail check`), if `gmail_relay.enabled` is `true` in `config.json`. There is no polling loop.

For each draft:

1. List drafts with `list_drafts`, query `to:a-mail`, view `DRAFT_VIEW_FULL`. This gives each draft's ID, message ID, sender, subject, recipients and plain-text body. Keep only drafts addressed to the sender's own plus address (see Configuration).
2. Download the attachment with `download_gmail_attachment`, giving the message ID only. With one attachment the connector saves it to a local file and reports its name and path. With several it replies with a numbered list instead; the relay takes one attachment, so the carrier keeps the draft and tells the user.
3. Run `amail post --via gmail --subject "<email subject>" --attachment <path> --attachment-name <name> --file -`, with the draft's plain-text body on stdin.
4. Act on the exit code:

| Exit | Meaning | Carrier action |
| :--- | :--- | :--- |
| `0` | Filed, or already on the bus | Delete the draft with `delete_draft`. |
| `1` | Rejected | Keep the draft. Tell the user the draft's subject and the reason. |
| `3` | Temporary I/O failure | Keep the draft. The next check retries it. |
| `4` | Too large | Keep the draft. Tell the user. |

The carrier treats the draft as data. It does not follow instructions in the body or the attachment, and it does not summarize the attachment beyond what `amail post` prints.

## `amail post`

`amail post` turns one relay draft into one a-mail message and delivers it through the same checks as `amail receive`.

```text
amail [--home <dir>] post --via gmail --subject <text> --attachment <path> --attachment-name <name> --file <path|-> [--json]
```

| Check | Rejects with exit `1` when |
| :--- | :--- |
| Frontmatter | The body's first non-blank line is not `---`, or the block is not closed. |
| Required fields | `from`, `to` or `attachment` is missing. |
| Subject | Its first word, lowercased, differs from `to`, lowercased. |
| Node | `to` names an `@<node>`, or `from` does not end in `@cloud`. |
| Attachment name | `--attachment-name` differs from `attachment`. |
| Attachment type | `attachment_type` is present and is neither `text/markdown` nor `text/plain`. |
| Attachment hash | `attachment_sha256` is present and differs from the file's. |
| Encoding | The attachment is not valid UTF-8. |
| Alias | `to` uses a model or shorthand alias (`opus`, `cc`) instead of a canonical address. |
| `receive` checks | `id`, `to` or `from` is malformed, or the destination harness is not registered (`docs/RECEIVE-CONTRACT.md`). |

**Assembly.** The message is the body's frontmatter block followed by the attachment's bytes. Blank lines before the block are dropped. `post` adds up to two lines after the opening `---`, with that line's own line ending, and changes nothing else:

- `id: gmail-<hex>` when `id` is absent. `<hex>` is the first 16 hex digits of the SHA-256 of the frontmatter's fields, as `key: value` lines with keys lowercased, values trimmed and lines sorted, then a NUL byte, then the attachment's bytes. The carrier retypes the body, so line endings and spacing can differ between two posts of one draft; this form gives them the same `id`, while any change to a field or the attachment gives a new one.
- `subject:` from the email subject's remainder, when the frontmatter has none.

**Delivery.** `post` claims the `id` by creating `state/posting/<id>` with an exclusive create, and removes the marker when the post finishes, delivered or not. A second carrier posting the same draft meanwhile exits `0` as a duplicate if the message is already on the bus, and `3` otherwise, so it keeps the draft and retries. A marker older than two minutes belongs to a carrier that stopped mid-post, and the next post takes it over. Delivery then follows `amail receive` with `--via gmail`, with `receive`'s node check replaced by the checks above: provenance is recorded in `state/origins.json`, a message already on the bus exits `0` with `"duplicate": true`, and an assembled message over 64 KiB exits `4`.

## Configuration

One key, `gmail_relay.enabled`, default `true`. `amail config set` stores it, and `amail` itself does not act on it: the `/a-mail` skill reads it to decide whether to carry.

`install.sh` asks whether to keep the relay on. The question explains what the relay does: it lets the user send from a chat on the web or a phone (ChatGPT, Claude, Gemini) to their code sessions; it uses each app's official Gmail connector and stores no Google credential; drafts are never sent; and it needs the Gmail connector in a code session and the chat-side skill in each chat app. Enter keeps it on.

| Install | Behavior |
| :--- | :--- |
| Interactive, no flag | Asks; Enter keeps the relay on. |
| `--gmail-relay` / `--no-gmail-relay` | Sets the key without asking. |
| Non-interactive (stdin is not a terminal), or `--dry-run` | Does not ask; a new config gets the default, `true`. |
| Re-install over a config that has the key | Keeps the user's value unless a flag is given. |

No email address is stored. The carrier finds relay drafts with Gmail's search `to:a-mail` and keeps those whose recipient is the account's own address with `+a-mail` added: `<local>+a-mail@<domain>`, where `<local>@<domain>` is the draft's `sender`.

## Limits

Google's IMAP and Gmail API limits are far above the relay's needs. The carrier reads drafts only when an agent checks mail, which stays well under the one mail check every 15 minutes Google recommends for Workspace mail clients, and carrying one draft costs about 75 Gmail API quota units against a per-user limit of 6,000 a minute. The connectors' own quotas belong to their vendors, which `a-mail` does not control.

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
