#!/usr/bin/env python3
"""The reference SSH transport (transports/ssh/) between two buses, with a fake `ssh` that runs the
receiving side's forced command the way sshd would."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AMAIL_BIN = ROOT / "bin" / "amail"
TRANSPORT = ROOT / "transports" / "ssh" / "amail-ssh-transport"

FAKE_SSH = """
import json, os, subprocess, sys
dest, remote = sys.argv[1], sys.argv[2:]
home, peer = json.loads(os.environ["FAKE_SSH_HOMES"])[dest]
env = dict(os.environ, AMAIL_HOME=home, SSH_ORIGINAL_COMMAND=" ".join(remote))
sys.exit(subprocess.run([sys.executable, os.environ["FAKE_SSH_TRANSPORT"], "serve", "--peer", peer], env=env).returncode)
"""


class TestSshTransport(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.mac, self.box = (tmp / "mac" / ".a-mail").resolve(), (tmp / "box" / ".a-mail").resolve()
        fake = tmp / "fake_ssh.py"
        fake.write_text(FAKE_SSH, encoding="utf-8")
        self.env = dict(
            os.environ,
            AMAIL_BIN=str(AMAIL_BIN),
            FAKE_SSH_TRANSPORT=str(TRANSPORT),
            FAKE_SSH_HOMES=json.dumps({"me@box": [str(self.box), "mac"], "me@mac": [str(self.mac), "box"]}),
            TMPDIR="/tmp",
        )
        for home, node, peer, dest in ((self.mac, "mac", "box", "me@box"), (self.box, "box", "mac", "me@mac")):
            self.amail(home, "init")
            self.amail(home, "node", "set", node)
            (home / "transports").mkdir(parents=True, exist_ok=True)
            (home / "transports" / "ssh.json").write_text(
                json.dumps({"peers": {peer: dest}, "ssh_command": [sys.executable, str(fake)]}), encoding="utf-8"
            )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_in(self, home: Path, argv: list, agent: str = "cli.claude/a-mail", stdin: str | None = None,
               expect: int | None = 0) -> subprocess.CompletedProcess:
        out = subprocess.run(
            argv, input=stdin, capture_output=True, text=True, check=False,
            env=dict(self.env, AMAIL_HOME=str(home), AMAIL_AGENT=agent),
        )
        if expect is not None:
            self.assertEqual(out.returncode, expect, f"{argv}\nSTDOUT {out.stdout}\nSTDERR {out.stderr}")
        return out

    def amail(self, home: Path, *args: str, **kw) -> subprocess.CompletedProcess:
        return self.run_in(home, [sys.executable, str(AMAIL_BIN), *args], **kw)

    def transport(self, home: Path, *args: str, **kw) -> subprocess.CompletedProcess:
        return self.run_in(home, [sys.executable, str(TRANSPORT), *args], **kw)

    def test_mail_and_tickets_cross_through_the_reference_transport(self) -> None:
        # A plain message is delivered with an ssh:<node> origin pinned by the receiver, and the
        # sender's copy is archived as forwarded.
        sent = json.loads(self.amail(self.mac, "send", "--to", "claude/a-mail@box", "--subject", "Hello",
                                     "--body", "b", "--json").stdout)
        counts = json.loads(self.transport(self.mac, "forward").stdout)
        self.assertEqual(counts, {"forwarded": 1, "undeliverable": 0, "waiting": 0})
        self.assertEqual(json.loads(self.amail(self.mac, "list", "--state", "outbox", "--json").stdout), [])
        arrived = json.loads(self.amail(self.box, "list", "claude", "--json").stdout)
        self.assertEqual([r["id"] for r in arrived], [sent["id"]])
        self.assertEqual(arrived[0]["via"], "ssh:mac")
        # While it holds the lease, its own command answers ticket lookups.
        status = json.loads(self.amail(self.mac, "transport", "status", "--json").stdout)
        self.assertEqual((status["holder"]["name"], status["ticket_lookup"]["source"]), ("ssh", "lease:ssh"))

        # A ticket minted on box for mac's session is found, spent, carried and claimed.
        minted = json.loads(self.amail(self.box, "expect", "--for", "claude/a-mail@mac", "--words", "run the tests",
                                       "--tickets", "1", "--expires", "1h", "--json").stdout)
        found = json.loads(self.amail(self.mac, "expect", "--list", "--node", "box", "--json").stdout)
        self.assertEqual([r["id"] for r in found["endorsements"]], [minted["id"]])
        spent = json.loads(self.amail(self.mac, "send", "--to", found["endorsements"][0]["address"], "--ticket",
                                      minted["id"], "--subject", "Run", "--body", "Please.", "--json").stdout)
        self.transport(self.mac, "forward")
        hit = json.loads(self.amail(self.box, "claim", minted["id"], "--json").stdout)
        self.assertEqual(hit["message"]["frontmatter"]["id"], spent["id"])
        # The answer goes back the same way.
        self.amail(self.box, "reply", spent["id"], "--body", "done")
        self.assertEqual(json.loads(self.transport(self.box, "forward").stdout)["forwarded"], 1)
        replies = json.loads(self.amail(self.mac, "list", "claude", "--json").stdout)
        self.assertEqual([r["from"] for r in replies], ["cli.claude/a-mail@box"])

        # A plain request sent after a mint crosses the transport and is claimed without its ticket.
        # The lookup told the sender so; "Hello", sent before any mint, stays for the usual approval.
        again = json.loads(self.amail(self.box, "expect", "--for", "claude/a-mail@mac", "--words", "run the tests",
                                      "--tickets", "1", "--expires", "1h", "--json").stdout)
        plain = json.loads(self.amail(self.mac, "send", "--to", "claude/a-mail@box", "--subject", "Run again",
                                      "--body", "b", "--json").stdout)
        self.assertEqual([r["id"] for r in plain["ticket_available"]], [again["id"]])
        self.assertTrue(plain["ticket_available"][0]["covers_untagged"])
        self.transport(self.mac, "forward")
        hit = json.loads(self.amail(self.box, "claim", again["id"], "--json").stdout)
        self.assertEqual(hit["message"]["frontmatter"]["id"], plain["id"])
        self.assertTrue(hit["message"]["untagged"])
        self.assertIn(sent["id"], [r["id"] for r in json.loads(self.amail(self.box, "list", "claude", "--json").stdout)])

    def test_it_yields_refuses_and_gives_up(self) -> None:
        # Another transport holding the lease: the reference transport drains nothing.
        self.amail(self.mac, "transport", "take", "--name", "izakaya")
        self.amail(self.mac, "send", "--to", "claude/a-mail@box", "--subject", "Wait", "--body", "b")
        self.assertIn("yielded; izakaya holds the lease", self.transport(self.mac, "forward").stdout)
        self.assertEqual(len(json.loads(self.amail(self.mac, "list", "--state", "outbox", "--json").stdout)), 1)

        # A node with no peer is undeliverable at once.
        state = self.mac / "state" / "transport.json"
        table = json.loads(state.read_text(encoding="utf-8"))
        table["holder"]["heartbeat_ts"] -= 10_000
        state.write_text(json.dumps(table), encoding="utf-8")
        self.amail(self.mac, "send", "--to", "claude/a-mail@nowhere", "--subject", "Lost", "--body", "b")
        counts = json.loads(self.transport(self.mac, "forward").stdout)
        self.assertEqual((counts["forwarded"], counts["undeliverable"]), (1, 1))

        # The forced command allows a delivery and a lookup, and nothing else.
        env_cmd = {"SSH_ORIGINAL_COMMAND": "amail expect --for x"}
        out = subprocess.run([sys.executable, str(TRANSPORT), "serve", "--peer", "mac"], capture_output=True, text=True,
                             env=dict(self.env, AMAIL_HOME=str(self.box), **env_cmd), check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("refused", out.stderr)
        bad = subprocess.run([sys.executable, str(TRANSPORT), "serve", "--peer", "mac"], capture_output=True, text=True,
                             env=dict(self.env, AMAIL_HOME=str(self.box), SSH_ORIGINAL_COMMAND="tickets --for x@other"),
                             check=False)
        self.assertEqual(bad.returncode, 2)
        # A message whose from names another node than the key's is refused at the receiver.
        forged = (
            "---\nid: \"amail_forged_1\"\nfrom: \"claude/a-mail@elsewhere\"\nto: \"claude/a-mail@box\"\n"
            "subject: \"x\"\n---\n\nbody\n"
        )
        refused = subprocess.run([sys.executable, str(TRANSPORT), "serve", "--peer", "mac"], input=forged,
                                 capture_output=True, text=True, check=False,
                                 env=dict(self.env, AMAIL_HOME=str(self.box), SSH_ORIGINAL_COMMAND="deliver"))
        self.assertEqual(refused.returncode, 1)


if __name__ == "__main__":
    unittest.main()
