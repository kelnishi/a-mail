# Endorsements and tickets

A request sent with a-mail waits for its owner. Someone opens a session on the receiving side, runs `/a-mail`, reads the request and approves it. That approval is about timing as much as content: the owner often knows a request is coming, and from whom, before it is written. An **endorsement** lets them give the approval then, in their own words, in the session that will do the work. A request that matches it is acted on and answered without a second visit.

Nothing here starts a harness. The work is done by a session the owner already has open.

This document explains the design. An agent minting on the owner's behalf follows `SKILL.md` Workflow 6, which sets the card, the confirmation question and the refusals.

## Roles

- **Minter:** the session that will do the work. The owner endorses work there, in chat.
- **Asker:** the session that sends the request.

## An endorsement

`amail endorse` (alias `amail expect`; `/a-mail expect` in a session) records an endorsement under the minter's address in `state/endorsements.json` on the minter's bus. That bus is the only place it lives, and nothing copies it elsewhere.

| Field | Meaning |
| :--- | :--- |
| `minter` | The session that runs `endorse`, by the address a-mail derives for it. `--minter` is refused when minting, so no session mints for another. |
| `spender` (`--for`) | Who may spend its tickets, as an a-mail address. |
| `words` (`--words`) | The owner's own description of the endorsed work. |
| `tickets` (`--tickets`) | How many requests it covers, 1 to 100. Each ticket is single use. |
| `standing` (`--standing`) | Instead of a count: any number of matching requests until it expires ([Standing endorsements](#standing-endorsements)). |
| `warn_before` (`--warn-before`) | How long before expiry the minter's `claim` says so, so the owner can extend it. Default 30 minutes, and never earlier than halfway through the time left. |
| `expires` (`--expires`) | A duration (`30m`, `2h`, `1d`) or an ISO-8601 time, between one minute and 7 days ahead. Required. |
| `stale_after` (`--stale-after`) | How long the minter may go without waiting, claiming or replying before askers stop seeing its tickets. Default 30 minutes. |
| spend codes (`--spend-codes`) | Off by default. When on, each ticket also needs a single-use code the owner hands to the asking session ([Spend codes](#spend-codes)). |
| `accepts_attachments` (`--accept-attachments`) | Off by default. When on, a request that carries attachments may spend a ticket ([Attachments](#attachments)). |

An endorsement is **live** until it is revoked, expires or has no tickets left; each of those ends it for good. While live, it is **stale** whenever its minter has gone longer than `stale_after` without a heartbeat. The minter's `amail claim` refreshes the heartbeat on every poll, and so does the minter's reply to a claimed request or its `amail close` of one; no other session can refresh it. A stale endorsement offers nothing, so a minter session that ends without revoking leaves nothing for askers to spend, and a request sent to it waits as a plain request. A minter that starts its wait again before working, as the skill does, keeps the heartbeat fresh through the work. Work that runs longer than `stale_after` with no wait running makes the endorsement stale until the reply, so a minter that cannot wait while it works sets `--stale-after` above the work's expected length.

`endorse` refuses to run inside an a-mail subagent (`AMAIL_SUBAGENT_DEPTH` or `AMAIL_NO_INVOKE` set), because an endorsement is the owner's and a subagent works for mail.

## Mint PIN

A mint runs in the minter's own session, so the code cannot tell the owner's request from a request the agent was talked into. Requiring the owner's yes in chat covers most of that, but a yes clicked in a dialog takes no effort to give, and the dialog may have been opened by a request rather than by the owner. Owners who want a mint to take a deliberate step set a **mint PIN**. It is off until set.

- `amail expect --set-mint-pin` sets or changes it, and `--clear-mint-pin` removes it. Both prompt in the owner's own terminal and refuse to run without one, so no agent can set or clear the PIN by passing an argument. Changing or clearing it needs the current PIN.
- With a PIN set, `endorse` refuses to mint without `--mint-pin` (MCP `mint_pin`). The owner types the PIN in chat with the request; the agent takes it only from that message.
- The bus keeps a salted, slow hash of the PIN (PBKDF2, 200,000 rounds). Five wrong PINs within an hour lock minting until an hour after the first of them.

The PIN stops a mint from a click or from a card a request put in front of the owner. It does not stop an agent that has already seen the PIN in its transcript and has been talked into reusing it; the skill tells the agent never to, and every session on the machine can read the hash and try to guess it offline, so a PIN of more than six characters is worth the typing. Any session can also delete `state/mint_pin.json`, which turns the PIN off; the PIN guards a mint against a click, not against a session set on minting.

## Who may spend

The spender is a standard address, and a part it leaves out is not compared. The asker's address is the one a-mail derives for it.

| Ticket for | May be spent by |
| :--- | :--- |
| `claude` | any Claude session on this machine, in any project and any UI |
| `claude/my-repo` | any Claude session in that project |
| `t3.claude/my-repo` | a Claude session in that project under T3 Code |
| `claude/my-repo@gpu-box` | a Claude session in that project on the node `gpu-box`, through a transport ([Between nodes](#between-nodes)) |
| `claude/my-repo@any` | a Claude session in that project on this machine or any node a transport delivers from |
| `cli.claude/my-repo@cloud-08bdbfaaaa6c41e2` | that one session, on its own node on a hosted bus, when the owner let that hosted bus's admitted sessions spend ([Hosted sessions](#hosted-sessions)) |

A spender with no node means this machine, and so does this machine's own node name. `any` is reserved for spenders: `amail node set any` and a message to `@any` are refused.

## Spending a ticket

1. The asker looks for an endorsement it may spend: `amail endorse --list --for <self> --json`, or the MCP tool `amail_tickets`. Only live ones are listed.
2. The asker's agent shows the owner the endorsement's words, tickets left and expiry, and that this request would spend one. It sends only after the owner agrees.
3. `amail send --ticket <id>` (MCP `amail_send` with `ticket`) adds a `ticket:` header to the request. `--to` defaults to the minter. Any other recipient must reach the minter: the same harness and project, and the minter's UI or none. A minter on another node takes the steps in [Between nodes](#between-nodes).

Sending spends nothing. `send` refuses a ticket that is revoked, expired, spent or stale, and one whose spender the sender does not match.

A plain `send` (no `--ticket`) that a live endorsement covers says so: `ticket_available` in its JSON, with the endorsement's ID, minter, words, tickets left, expiry, `requires_spend_code` and `covers_untagged`, and a `notice` sentence for the asker's agent to pass on to the owner (the CLI prints it as a note). Sending spends nothing either way; whether the request later spends a ticket is the minter's to decide, under [Requests sent without a ticket](#requests-sent-without-a-ticket).

### Requests sent without a ticket

An asker's agent can skip the lookup, so the minter does not depend on it. An endorsement without spend codes (`covers_untagged`) also covers a plain request when:

- it carries no `ticket:` header, is not a reply (`in_reply_to` is empty), and asks for work (`rsvp` is not `no`, which marks an FYI or a closing note);
- it reached this bus after the mint, on the minter's clock: when the transport filed it (`received_ts` in `state/origins.json`), or for local mail its `sent_at`. The owner approved work to come, so mail already waiting keeps the usual approval, and a sender's clock running ahead or behind changes nothing;
- it passes the checks a ticketed request gets: sender, origin, node and recipient, as listed under [Claiming](#claiming);
- the endorsement has tickets left, and no minter has released this request under any endorsement.

The minter's `claim` then takes it as it takes a ticketed request, spends one ticket, and marks the result `untagged` (`message.untagged` in JSON). A plain request that fails a check is ordinary mail: it is not held, and it waits for the usual approval.

The minter compares an untagged request with the owner's words like any claimed request. One that does not fit is **released**: `amail claim --release <message id> --reason "..."` (MCP `amail_claim` with `release` and `reason`) returns its ticket and moves it back to the inbox without its pick-up stamp. The endorsement records the release with its reason (`declined`), so no `claim` takes it again, under that endorsement or another. It then waits for the owner's approval, and `amail check` shows the release beside it (`released`, with the endorsement and reason), read from the endorsement table rather than the message, so a sender cannot write it. A ticketed request is never released, because its sender chose to spend the ticket.

An untagged claim recovers from a crash like a ticketed one: a claim recorded before the message moved is finished by the next `claim`, even when it took the endorsement's last ticket.

An endorsement with spend codes covers only ticketed requests: a code is the asker's owner agreeing to spend, and it cannot come from a request sent without one.

`receive --local` refuses a `ticket` header, so a file delivered by hand cannot carry one. Mail from a transport (`--via`) may carry one; [Between nodes](#between-nodes) says when `claim` takes it.

**A spend takes the derived address.** `send --ticket` refuses `--from`, and the MCP tool refuses `from`. a-mail works out the sender from where the session runs (`amail whoami`).

## Between nodes

A session on another node cannot read the minter's bus, so a transport carries both the question and the request. a-mail ships no transport; it defines the hook a transport provides.

1. **Lookup.** The transport holding the lease offers its command when it takes the lease, and the owner can override it with `transport.ticket_lookup`, a JSON argument array ([RECEIVE-CONTRACT.md](RECEIVE-CONTRACT.md#configuration)). a-mail runs it as `<command...> <node> --for <the asker's derived address, without a node>`, never through a shell, and waits 8 seconds at most. The transport puts the question to that node, which answers from `amail endorse --list --for <address>@<asking node> --json`, naming the asking node itself from the peer it authenticated. The command prints `{"node", "endorsements", "reason"}`, each endorsement with `id`, `minter`, `words`, `standing`, `tickets_left`, `expires_at`, `requires_spend_code`, `covers_untagged` and `accepts_attachments`. A node whose answer lacks `covers_untagged` takes only ticketed requests, so the asker reports that a plain request spends nothing; one whose answer lacks `accepts_attachments` takes no request with attachments. A failure, a timeout, output that is not this JSON, or an empty list means no ticket, with a reason. A transport's command may need to reach a local service or key that a sandboxed shell cannot, so the MCP server is the reliable caller.
2. **Asking.** `amail expect --list --node <node>` (MCP `amail_tickets` with `node`) shows the answer, each endorsement with the `address` to send to, `<minter>@<node>`. A plain `send` to another node runs the same lookup when one is configured and reports `ticket_available`, or `ticket_lookup` with the reason.
3. **Spending.** `send --ticket <id> --to <minter>@<node>` spools the request to `outbox/<node>/` with its `ticket:` header. `--to` is required, since the endorsement is not on the asker's bus, and so is the asker's owner's yes, as on one machine. The asker's a-mail cannot check the ticket; the minter's `claim` does.
4. **Claiming.** The minter's `claim` takes a ticketed request a transport delivered when its origin says the transport authenticated the sending node (`gateway:<node>` or `ssh:<node>`; [RECEIVE-CONTRACT.md](RECEIVE-CONTRACT.md#origin-labels-and-what-they-prove)), its `from` names that node, and the spender names that node or `any`, along with the checks a local request gets. A relay or guest origin never qualifies, `any` included, and mail from a hosted bus qualifies only as [Hosted sessions](#hosted-sessions) says. The reply goes to the sender only, through the outbox, and carries no ticket.

Spend codes travel with the request. `send --spend-code` writes `spend_code:` into the spooled file; the minter's `receive` binds the code to the ticket and removes the line before filing; and the sender's copy loses it on any move to the archive, delivered or not. A wrong code is dropped, and the claim holds the request. An undelivered request leaves its code unspent.

## Hosted sessions

A hosted bus serves chat apps and cloud sessions that cannot reach a local bus ([spec/hosted.md](spec/hosted.md)). Any client the owner gave its credential can write its mail, so by default that mail spends no ticket. Some hosts admit each session by hand: the session shows a short code, and the owner approves that session on the host's page and sets its limits. Such a host can say which session wrote a message, and the owner approved that session, not just a shared credential. The transport labels its mail `hosted:<bus>/<credential id>/<admission id>`.

Whether that admission is enough is the owner's call, made once per hosted bus, from a terminal:

```bash
~/.a-mail/bin/amail hosted allow-spends hosted-a   # prints what it enables and how to turn it off; --mint-pin where one is set
~/.a-mail/bin/amail hosted                          # which hosted buses' sessions may spend
~/.a-mail/bin/amail hosted deny-spends hosted-a
```

The switch trusts the host's admission: the host says the owner approved each such session. No MCP tool changes it, `amail config set` refuses its key (`hosted.spends_from`), and a read-only subagent cannot run it. Where a mint PIN is set, `allow-spends` takes it (`--mint-pin`), as a mint does. Without a PIN, a session with a shell on this machine can run `allow-spends` itself, as it can change any of the owner's settings; set a mint PIN to close that. With the switch on, the minter's `claim` takes a request from a hosted session only when:

- its label carries an admission id, and names a hosted bus the owner allowed;
- its transport vouched for the sender's node: it checked the node against the hosted bus's node table and passed `receive --sending-bus <bus> --expected-from-node <node>`;
- its sender is valid. A hosted bus names each session by a node of its own, so mail whose `from` names this machine's node, the hosted bus's own node, a relay's node, a node a transport's settings name, or a node mail arrived from another way (`gateway:`, `ssh:`, another hosted bus) is forged, and the claim's reason says which origin the node belongs to;
- the endorsement's spender matches the sender, as for any request from another node: `claude/my-repo@any` or `claude/my-repo@cloud-08bdbfaaaa6c41e2` serves `cli.claude/my-repo@cloud-08bdbfaaaa6c41e2`. A spender with no node means this machine, so `claude/my-repo` does not;
- it passes every other check a request from another node gets.

A spender's breadth reaches hosted sessions too. A spender without a UI or a scope matches every admitted session of that harness, on any UI and in any project its host gives it, so `claude@any` serves a chat app's session as well as a cloud CLI's. An `@any` ticket's count, and a standing endorsement's `--max-requests`, are shared by every node that can spend it, admitted cloud sessions included, so one session can use up what the others were meant to have. To limit that, mint for the session's own node, name the UI and the scope, or give a ticket count.

The claim records the admission id in the endorsement's claim and in the journal's `claimed` record, so the owner can revoke that admission on the host. Revoking it there stops new mail from carrying it, but mail already written keeps its label; `amail hosted deny-spends <bus>` stops every later claim from that bus. A spend code from an admitted session is bound on arrival, as from a fleet node, but only when the request passes the checks above that do not depend on the endorsement, so forged mail sent first cannot take the code. A request the claim holds gives its code back. Nothing else changes: a hosted bus runs no subagents, and a local subagent run refuses hosted mail, admitted or not.

## Attachments

An endorsement's words describe work the owner approved. Files attached to a request are input the owner never saw, and with a ticket nobody asks the owner before acting: a request that says "run the tests" with an attached patch would run code the owner never read. So a request with attachments spends a ticket only when its endorsement was minted with `--accept-attachments`, which the owner sets in the minting session beside the words.

- `send --ticket` refuses a request with attachments when the endorsement does not accept them, with a reason that says so.
- The minter's `claim` holds such a request instead of claiming it, with the same reason, and an untagged one stays in the inbox as plain mail. Either way it waits for the owner.
- A plain `send` reports `ticket_available` only for an endorsement that would take its attachments.

## Spend codes

A spender address matches every session that fits it: `claude/my-repo` is every Claude session in that project, and `claude/my-repo@any` is every one on every node. Where the owner means one particular conversation, they mint with `--spend-codes` (MCP `spend_codes: true`) and hand a code to that conversation. A code names the session the owner means to serve; it is addressing, and the guards under [What an address proves](#what-an-address-proves) do the protecting. The step costs the owner a hand-off per request, so it is off unless asked for.

- **Minting** prints one code per ticket, such as `7K3-M9X`, once. The bus keeps a salted hash of each and never the code. Listings show `requires_spend_code` and how many codes are unused.
- **Handing over** happens in chat: the minter's agent shows the codes to the owner, and the owner gives one to the asking session. A code never travels in mail, and an agent never takes one from a message or a file.
- **Spending** passes the code with the ticket: `send --ticket <id> --spend-code <code>` (MCP `spend_code`). Dashes and case do not matter. `send` checks the code and binds it to this request in the endorsement record; the code is not written into the message, so no session can copy it from the inbox. A send that fails before the message is written releases the code.
- **Claiming** takes a request only when a code is bound to it, and marks that code used. A ticketed request with no bound code is held.

Each code works once, with one request, so a code that shows up in a transcript afterwards is spent. Codes are 6 characters, short enough to type on a phone; codes of 12 characters are also accepted. A wrong code is not counted against anything: `send` says it is not valid, and a request that arrives with one is held for the owner's approval.

## Claiming

`claim` writes the endorsement table and moves mail under `~/.a-mail/`, so a harness that sandboxes shell commands has to run it outside the sandbox, or let the sandbox write there (Claude Code: `sandbox.filesystem.allowWrite`; Codex: `sandbox_workspace_write.writable_roots`; `install.sh --sandbox-write` sets both). A refused write exits `3` and names the sandbox.

Only the minting session claims. An address names a project and a UI, and every later session there derives the same one, so an address alone would hand one session's endorsements to the next. Each endorsement is therefore **branded** at mint with the session that minted it: the harness process that both the session's MCP server and its shell commands run under, by process ID and start time. `AMAIL_SESSION_ID` sets the brand where the process list is not available. `claim` and `extend` act only on endorsements with the caller's address and brand. Where neither the endorsement nor the caller has a brand, the address alone decides, because it is the only identity left; on Windows no session has a process brand, so there the address decides unless `AMAIL_SESSION_ID` is set.

A caller with no brand of its own is an unknown session, not a new one: a sandboxed shell, for one, cannot read the process list. Facing branded endorsements at its address, it claims, extends and lists none of them, and `claim`, `extend`, `pending` and the mail check say that the session could not be identified, and why.

**Endorsements left behind.** A session's mail check (`amail check`, `amail_check`) and its `claim` with no IDs both look for these, so the owner hears about them on the first `/a-mail`. When either finds open endorsements at its address that another session minted, and that session's process is known to be gone, it revokes them and lists them as `inherited`. Stale does not show that a session has ended (work longer than `stale_after` with no wait running leaves a running session's endorsement stale), so where the minting process cannot be checked (a brand set by `AMAIL_SESSION_ID`, an unbranded endorsement, or a caller that cannot read the process list) the check lists the endorsement as `unconfirmed` and leaves it; the owner revokes it if it is unwanted. A `claim` that holds no open endorsement of its own then exits `9`; one that does keeps waiting and lists them with the result it ends on. The minter's agent tells the owner and asks whether to mint them again in this session. Endorsements of a session still running are left alone. `--revoke-all` and `pending` cover only the calling session's own.

The minter runs `amail claim --timeout 7200 --json` as a background task (MCP `amail_claim` waits at most 45 seconds). With no IDs it covers every open endorsement this session minted and reads that list again on each poll, so one wait started after the first mint also covers later ones. Naming IDs (`amail claim <id> [<id> ...]`) limits it to those. Each poll refreshes the heartbeat of each endorsement it covers and reads the minter's inbox for requests whose `ticket` names one, and for [requests sent without a ticket](#requests-sent-without-a-ticket) that one covers, oldest first. The first that passes every check is claimed: one ticket burns and the message moves to `processing/`, under one lock, so two claims never spend one ticket.

The claim is recorded before the message moves. After a crash between the two, the message is still in the inbox with its claim recorded, and the next `claim` finishes the move without burning another ticket, even when that claim used the last one.

A ticketed request is **held**, left in the inbox for the usual approval, when:

- it has a recorded origin other than `gateway:<node>` or `ssh:<node>`, such as a relay or a guest pass, unless it is hosted mail that [Hosted sessions](#hosted-sessions) lets spend;
- its `from` names a node other than the one the transport delivered it from, or names another node with no transport at all;
- its `from` does not match the spender;
- its `to` does not reach the minter;
- the endorsement needs a spend code and none is bound to it;
- the endorsement has ended (no tickets left, expired or revoked). The request is listed with that reason whenever its minter claims, whether or not the claim names the endorsement.

`amail check` gives each ticketed request a `ticket_status`: the endorsement's status (`live`, `stale`, `spent`, `expired`, `revoked`, or `unknown` when no endorsement with that id is on the bus) and the reason it was not claimed. The session reading the request learns why without running `claim`.

| Exit | Event |
| :--- | :--- |
| `0` | `claimed`: the request, with its frontmatter and untrusted body; `untagged` when it came without a ticket |
| `4` | `expiring`: an open endorsement entered its warning window; reported once per expiry |
| `9` | `inherited`: endorsements an ended session at this address left behind were revoked; the result lists them |
| `5` | `timeout`: nothing arrived |
| `6` | `revoked`, `expired` or `spent`: the endorsement has ended (`ended` when several are covered and all have ended). `none_found` when this session's address never minted an endorsement, with `nearby` listing open ones minted at another project of the same harness |

## Replying

A claimed request is answered to its sender only. `reply` and `send --in-reply-to` ignore its `reply_to`, and refuse any other `to`, so a request cannot point the output of endorsed work at a third address. Mail sent in reply to a claimed request cannot carry a ticket, so endorsed work never spends tickets of its own.

## Subagent runs on endorsed mail

A subagent run (`amail invoke`, `send --invoke`, MCP `amail_invoke`, `amail_send(invoke=true)`) on mail an endorsement covers would act beside the minter session, which claims that mail itself or has already put it to the owner. So every run, foreground or background, is refused when:

| The mail | Why |
| :--- | :--- |
| Was released by a minter (`declined`) | It waits for the owner's approval in that session. The refusal holds after the endorsement ends, because the owner was already asked |
| Names a ticket: `send --ticket` always, and an existing message while its endorsement is live or stale | Only the minter's `amail claim` spends a ticket |
| Is one a live endorsement's claim takes, while that endorsement's session is not known to have ended: sent without a ticket, from its spender to its minter, after the mint, not a reply or `rsvp: no`, under an endorsement minted without `--spend-codes` ([Requests sent without a ticket](#requests-sent-without-a-ticket)) | That session's claim wait takes it |

`--even-if-held` (MCP `even_if_held: true`) runs it anyway, and each refusal names it. The override skips only these checks: mail another session sent needs `--approved` (`human_approved`) after the owner's approval ([SUBAGENT-POLICY.md](SUBAGENT-POLICY.md)). Mail to a minter that its claim would not take, such as another sender's request, a reply or an FYI, is not refused: that session handles it as ordinary mail, through the owner's approval. A stale endorsement, or one whose session has ended, holds no new mail, so a run on mail to an abandoned minter is not refused for that reason.

## Standing endorsements

An owner who expects requests but cannot say how many (a session set up to review whatever another sends it, say) mints a **standing** endorsement: `amail expect --for <address> --words "..." --standing --expires 8h`. It covers any number of matching requests until it expires, is revoked, or goes stale; its claims are counted (`requests_claimed`) but never spend it. Spend codes are one per ticket, so they need `--tickets`.

The bound on the work is time and the owner's words rather than a count. An owner who wants a count as well adds `--max-requests <n>`: after `n` claims the endorsement is spent, as a counted one is when its last ticket goes. Without it, nothing limits how many requests a session stating the spender's address gets claimed before the endorsement expires, and `--extend` can move that expiry up to 7 days ahead each time. Each claimed request still gets the minter's comparison with the words, a reply only to its sender, and a spend notice to the project it names.

## Expiry warnings and extending

Every open endorsement, counted or standing, warns before it expires. When it enters its warning window, the minter's `claim` returns `expiring` (exit `4`) once for that expiry, and the minter's agent asks the owner whether to extend it.

`amail expect --extend <id> --expires <duration|ISO>` moves the expiry later: counted from now, at most 7 days ahead, and later than the current expiry. Only the minter extends, by its derived address, and a mint PIN, when set, applies here as to minting. Tickets and words stay as they are. The warning re-arms for the new expiry. A revoked, expired or spent endorsement cannot be extended; mint a new one.

## Revoking

`amail endorse --revoke <id>` ends one endorsement at once, and `--revoke-all` ends every open one the minter holds (`--minter` names another). `--reason` keeps a note on the record. Any session on the bus may revoke any endorsement, and so may the owner from a terminal: revoking only takes authority away, so it needs no proof of who asks. Unclaimed tickets stop immediately: `send` refuses them and `claim` exits `6`. A request already sent stays in the inbox as a plain request.

## What an address proves

Within one machine, an address is stated, not proven. Every session runs as the same user and reads the same bus, so anything a-mail could store for a session to prove itself (a key, a session ID, a token file) is readable by every other session. Only an operating-system boundary changes that. A spend code does not: its salted hash is on the bus, and a session set on it can recover a 6-character code by trying every one. A code picks the session the owner means, as the address does; neither authenticates the sender, and the bounds below are what protect.

Four things bound what a session that states another address can do:

- **Addresses are derived where they matter.** A spend, a mint and a claim each take the address a-mail derives for the session; `--from` and `--minter` are refused there, and `receive --local` refuses a `ticket` header. A session that fakes its working directory or `AMAIL_AGENT` still passes.
- **The reply goes to the matched address.** A session that spends another project's ticket gets the work done and never sees the answer; that project's sessions do.
- **Every spend is shown to the project it names.** For 24 hours, `amail check` lists each spend made in a project's name to every session there that checks (JSON `ticket_spends`); a spend from another node goes to the minter's project, since the project it names is on another bus. Reading the notice clears nothing, so the session that made a spend cannot hide it, and the owner can revoke.
- **The work is capped.** One single-use ticket buys work the owner already described to the minter in their own words. A standing endorsement has no tickets: time and the owner's words bound it, and a count only when it was minted with `--max-requests`. A spoofer can burn a ticket and trigger that work; it can neither read the result nor widen the work. The minter compares each brief with the owner's words and holds anything outside them.

Between machines, the transport proves the sending node (`receive --expected-from-node`), and the rest of the address is stated, as on one machine. The same-user limit reaches across too: a process on the minter's machine can pipe a file to `receive --via gateway:<node>` itself, naming any sender on that node, and no flag closes that. Such a request is claimed, and its reply leaves the machine for a session that never asked. A spend from another node names a project on another bus, so it is shown to the minter's own project instead: its sessions' `check` lists it with `from_another_node`.

## Where the rules live

| Rule | Enforced by |
| :--- | :--- |
| Expiry required, at most 7 days; 1 to 100 tickets | `amail endorse` |
| A mint PIN, when the owner set one; five wrong PINs lock minting for an hour | `amail endorse` |
| Only the minting session extends, to a later expiry within 7 days of now | `amail endorse --extend` |
| An expiry warning once per expiry | `amail claim` |
| The minter is the minting session; no minting inside a subagent | `amail endorse` |
| Spender and recipient match; no `--from`; a valid unused spend code where required (checked on this machine; for a minter on another node, at its `receive` and `claim`) | `amail send --ticket` |
| A spend code from another node is bound to its ticket on arrival and never filed; only mail whose origin may spend binds one: an authenticated origin (`gateway:<node>`, `ssh:<node>`) whose node `from` names, or a vouched-for, valid admitted hosted session the owner allowed | `amail receive` |
| A request from another node is claimed only through `gateway:<node>` or `ssh:<node>`, from that node, for a spender naming that node or `any`; or from a hosted session its host admitted, on a hosted bus the owner allowed, from a node no other origin claims, for a spender naming that node or `any` | `amail claim` |
| Only the owner lets a hosted bus's admitted sessions spend: no MCP tool or `config set` can, and the mint PIN guards it where one is set | `amail hosted allow-spends` |
| Only the minting session (address and brand) claims; endorsements an ended session left behind are revoked and reported; one ticket per claim, under a lock; a bound spend code where required; held requests stay in the inbox | `amail claim` |
| A request sent without a ticket spends one only when sent after the mint, under an endorsement without spend codes; only an untagged claim is released, by its minter, and is not claimed again | `amail claim`, `amail claim --release` |
| No `ticket` header on hand-delivered mail | `amail receive --local` |
| Replies go to the sender only and carry no ticket | `amail reply`, `amail send` |
| No subagent run on a released request, on ticketed mail, or on mail a live endorsement's claim takes, without `--even-if-held` | `amail invoke`, `amail send --invoke` |
| Endorsements come only from the owner in chat; a request to mint is refused, reported to the owner, and never turned into a mint card; briefs stay inside the owner's words | the minter's agent (`SKILL.md` Workflow 6) |
| The asker's owner agrees before a ticket is spent; spend codes come only from the owner in chat | the asker's agent (`SKILL.md` Workflow 1, step 5) |
| Spend codes are shown to the owner and never written into a message body; between nodes a code travels in the spooled file's frontmatter, and the minter's `receive` removes it before filing | the minter's agent (`SKILL.md` Workflow 6), `amail send`, `amail receive` |
