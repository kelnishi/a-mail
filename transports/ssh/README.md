# SSH reference transport

A reference implementation of a-mail's transport protocol ([`docs/RECEIVE-CONTRACT.md`](../../docs/RECEIVE-CONTRACT.md)). It exists to show a transport author each step in working code: taking the transport lease, draining the outbox with the lease token, delivering through `amail receive`, archiving the sender's copy, labelling origins, and answering ticket lookups. `install.sh` does not install it and nothing starts it.

It carries mail between machines over SSH, with no daemon and no new port. The receiving machine decides who a sender is: each peer's key is pinned to a node name by a forced command in the receiving account's `authorized_keys`, so a key can deliver only as that node and can ask for nothing but a delivery or a ticket lookup.

## What it does

| Command | Runs on | Does |
| :--- | :--- | :--- |
| `amail-ssh-transport forward [--watch] [--interval 5] [--ttl 90]` | the sending machine | Takes the lease as `ssh`, sends each outbox message to its peer, and archives the sender's copy as forwarded or undeliverable. Yields when another transport holds the lease |
| `amail-ssh-transport serve --peer <node>` | the receiving machine, as a forced command | `deliver`: runs `amail receive --via ssh:<node> --expected-from-node <node>`. `tickets --for <address>`: answers from `amail endorse --list --for <address>@<node>` |
| `amail-ssh-transport tickets <node> --for <address>` | the sending machine | The ticket lookup command; `forward` offers it with the lease |

A peer that refuses a message (`receive` exit 1, 2 or 4) makes it undeliverable. A peer that cannot be reached is tried again on each `forward`, and the message is marked undeliverable an hour after it was written. A message for a node with no peer is undeliverable at once.

## Setting it up

On each machine, with a-mail installed and a node name set (`amail node set <node>`):

1. **Peers.** Write `~/.a-mail/transports/ssh.json`:

   ```json
   {"peers": {"desk": "me@desk.local"}}
   ```

   `ssh_command` (default `["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]`) replaces the SSH client.
2. **A key per peer.** Generate a key the transport uses only for a-mail, and give the sending side's SSH config that key for the peer's host.
3. **The forced command.** On the receiving machine, add the sender's public key to `~/.ssh/authorized_keys` with the node it belongs to:

   ```text
   command="/usr/bin/python3 /path/to/a-mail/transports/ssh/amail-ssh-transport serve --peer mac",restrict ssh-ed25519 AAAA… a-mail from mac
   ```

   On Windows, OpenSSH Server reads `C:\ProgramData\ssh\administrators_authorized_keys` for an administrator account; the command names `python.exe` and the script by full path.
4. **A schedule.** Run `amail-ssh-transport forward --watch` under launchd, systemd or Task Scheduler, or `forward` once from a timer.

Where another transport carries the bus, this one yields on its own: the reference transport's name ranks below every other unless `transport.order` lists it.
