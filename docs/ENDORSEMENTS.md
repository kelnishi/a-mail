# Endorsements and tickets

A request sent with a-mail waits for its owner. Someone opens a session on the receiving side, runs `/a-mail`, reads the request and approves it. That approval is about timing as much as content: the owner often knows a request is coming, and from whom, before it is written. An **endorsement** lets them give the approval then, in their own words, in the session that will do the work. A request that matches it is acted on and answered without a second visit.

Nothing here starts a harness. The work is done by a session the owner already has open.

## Roles

- **Minter:** the session that will do the work. The owner endorses work there, in chat.
- **Asker:** the session that sends the request.

## An endorsement

`amail endorse` records an endorsement under the minter's address in `state/endorsements.json` on the minter's bus. That bus is the only place it lives, and nothing copies it elsewhere.

| Field | Meaning |
| :--- | :--- |
| `minter` | The session that does the work, by default the one running `endorse`. |
| `spender` (`--for`) | Who may spend its tickets, as an a-mail address. |
| `words` (`--words`) | The owner's own description of the endorsed work. |
| `tickets` (`--tickets`) | How many requests it covers, 1 to 100. Each ticket is single use. |
| `expires` (`--expires`) | A duration (`30m`, `2h`, `1d`) or an ISO-8601 time, between one minute and 7 days ahead. Required. |
| `stale_after` (`--stale-after`) | How long the minter may go without waiting, claiming or replying before askers stop seeing its tickets. Default 30 minutes. |

An endorsement is **live** until it is revoked, expires or has no tickets left; each of those ends it for good. While live, it is **stale** whenever its minter has gone longer than `stale_after` without a heartbeat: `amail claim` refreshes the heartbeat on every poll, and so does a reply to a claimed request. A stale endorsement offers nothing, so a minter session that ends without revoking leaves nothing for askers to spend. A request sent to it waits as a plain request.

`endorse` refuses to run inside an a-mail subagent (`AMAIL_SUBAGENT_DEPTH` or `AMAIL_NO_INVOKE` set), because an endorsement is the owner's and a subagent works for mail.

## Who may spend

The spender is a standard address, and a part it leaves out is not compared. The asker's address is the one a-mail derives for it.

| Ticket for | May be spent by |
| :--- | :--- |
| `claude` | any Claude session on this machine, in any project and any UI |
| `claude/my-repo` | any Claude session in that project |
| `t3.claude/my-repo` | a Claude session in that project under T3 Code |

A spender on another node is refused when the endorsement is minted.

## Spending a ticket

1. The asker looks for an endorsement it may spend: `amail endorse --list --for <self> --json`, or the MCP tool `amail_tickets`. Only live ones are listed.
2. The asker's agent shows the owner the endorsement's words, tickets left and expiry, and that this request would spend one. It sends only after the owner agrees.
3. `amail send --ticket <id>` (MCP `amail_send` with `ticket`) adds a `ticket:` header to the request. `--to` defaults to the minter. Any other recipient must reach the minter: the same harness and project, and the minter's UI or none. A recipient on another node is refused.

Sending spends nothing. `send` refuses a ticket that is revoked, expired, spent or stale, and one whose spender the sender does not match.

**A spend takes the derived address.** `send --ticket` refuses `--from`, and the MCP tool refuses `from`. a-mail works out the sender from where the session runs (`amail whoami`).

## Claiming

The minter runs `amail claim <id> --timeout 7200 --json` as a background task (MCP `amail_claim` waits at most 45 seconds). Each poll refreshes the heartbeat and reads the minter's inbox for requests whose `ticket` names the endorsement, oldest first. The first one that passes every check is claimed: the message moves to `processing/` and one ticket burns, under one lock, so two claims never spend one ticket.

A ticketed request is **held**, left in the inbox for the usual approval, when:

- it arrived through a transport or a relay (it has a recorded `via` origin);
- its `from` does not match the spender;
- its `to` does not reach the minter.

| Exit | Event |
| :--- | :--- |
| `0` | `claimed`: the request, with its frontmatter and untrusted body |
| `5` | `timeout`: nothing arrived |
| `6` | `revoked`, `expired` or `spent`: the endorsement has ended |

## Replying

A claimed request is answered to its sender only. `reply` and `send --in-reply-to` ignore its `reply_to`, and refuse any other `to`, so a request cannot point the output of endorsed work at a third address. Mail sent in reply to a claimed request cannot carry a ticket, so endorsed work never spends tickets of its own.

## Revoking

`amail endorse --revoke <id>` ends one endorsement at once, and `--revoke-all` ends every open one the minter holds (`--minter` names another). `--reason` keeps a note on the record. Unclaimed tickets stop immediately: `send` refuses them and `claim` exits `6`. A request already sent stays in the inbox as a plain request.

## What an address proves

Within one machine, an address is stated, not proven. Every session runs as the same user and reads the same bus, so anything a-mail could hand a session to prove itself (a key, a session ID, a token file) is readable by every other session. Only an operating-system boundary changes that. A ticket's address therefore routes the request; it does not authenticate the sender.

Four things bound what a session that states another address can do:

- **The sender is derived on a spend.** A session cannot name another address with `--from`. One that fakes its working directory or `AMAIL_AGENT` still passes.
- **The reply goes to the matched address.** A session that spends another project's ticket gets the work done and never sees the answer; that project's sessions do.
- **Every spend is shown to the project it names.** `amail check` lists each spend made in a project's name to the next session there that checks (JSON `ticket_spends`), so a spend none of them made is visible, and the owner can revoke.
- **The work is capped.** One single-use ticket buys work the owner already described to the minter in their own words. A spoofer can burn a ticket and trigger that work; it can neither read the result nor widen the work. The minter compares each brief with the owner's words and holds anything outside them.

Between machines, the sending node is proven by the transport (`receive --expected-from-node`). Until a transport offers ticket lookup, `claim` holds any request with a recorded origin.

## Where the rules live

| Rule | Enforced by |
| :--- | :--- |
| Expiry required, at most 7 days; 1 to 100 tickets | `amail endorse` |
| No minting inside a subagent | `amail endorse` |
| Spender and recipient match; no `--from`; no tickets on other nodes | `amail send --ticket` |
| One ticket per claim, under a lock; held requests stay in the inbox | `amail claim` |
| Replies go to the sender only and carry no ticket | `amail reply`, `amail send` |
| Endorsements come only from the owner in chat; briefs stay inside the owner's words | the minter's agent (`SKILL.md` Workflow 6) |
| The asker's owner agrees before a ticket is spent | the asker's agent (`SKILL.md` Workflow 1, step 5) |
