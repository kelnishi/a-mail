#!/usr/bin/env python3
"""The journal: every bus event recorded in a hash chain that verify checks (docs/JOURNAL.md)."""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
AMAIL_BIN = REPO_ROOT / "bin" / "amail"
sys.path.insert(0, str(REPO_ROOT / "bin"))
import amail_journal  # noqa: E402


class JournalTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name).resolve()
        self.home = self.root / ".a-mail"
        self.jdir = self.home / "journal"
        self.env = os.environ.copy()
        self.env["AMAIL_HOME"] = str(self.home)
        self.env["TMPDIR"] = "/tmp"
        self.env.pop("AMAIL_AGENT", None)
        self.env.pop("AMAIL_NODE", None)

    def tearDown(self) -> None:
        for path in self.root.rglob("*"):
            try:
                if path.is_dir():
                    os.chmod(path, 0o700)
            except OSError:
                pass
        self._tmpdir.cleanup()

    def run_amail(self, *args: str, stdin_text: str | None = None, expect_ok: bool = True, env: Dict[str, str] | None = None) -> subprocess.CompletedProcess:
        raw = subprocess.run(
            [sys.executable, str(AMAIL_BIN), *args],
            input=stdin_text.encode("utf-8") if stdin_text is not None else None,
            capture_output=True,
            env=env or self.env,
            check=False,
        )
        proc = subprocess.CompletedProcess(
            raw.args, raw.returncode,
            raw.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n"),
            raw.stderr.decode("utf-8", errors="replace").replace("\r\n", "\n"),
        )
        if expect_ok and proc.returncode != 0:
            self.fail(f"amail {' '.join(args)} failed (rc={proc.returncode}):\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
        return proc

    def as_(self, addr: str, *args: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
        return self.run_amail(*args, expect_ok=expect_ok, env=dict(self.env, AMAIL_AGENT=addr))

    def send(self, frm: str, to: str, subject: str, body: str = "body", *extra: str) -> Dict[str, Any]:
        return json.loads(self.run_amail(
            "send", "--from", frm, "--to", to, "--subject", subject, "--body", body, *extra, "--json",
        ).stdout)

    def records(self, *filters: str) -> List[Dict[str, Any]]:
        return json.loads(self.run_amail("journal", "list", *filters, "--json").stdout)

    def one(self, event: str, message_id: str) -> Dict[str, Any]:
        found = [r for r in self.records("--message", message_id) if r["event"] == event]
        self.assertEqual(len(found), 1, f"expected one {event} for {message_id}: {found}")
        return found[0]

    def verify(self, *extra: str) -> tuple:
        proc = self.run_amail("journal", "verify", *extra, "--json", expect_ok=False)
        return proc.returncode, json.loads(proc.stdout)

    def object_text(self, sha: str) -> str:
        return (self.jdir / "objects" / sha[:2] / sha).read_text(encoding="utf-8")


class TestJournalEvents(JournalTestBase):
    def test_message_lifecycle_events_carry_their_fields(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")

        local = self.send("codex/a", "claude/a", "Local request", "Please look.", "--rsvp", "yes")
        sent = self.one("sent", local["id"])
        self.assertEqual((sent["from"], sent["to"], sent["subject"]), ("codex/a", "claude/a", "Local request"))
        self.assertEqual((sent["state_from"], sent["state_to"], sent["actor"], sent["node"]), (None, "inbox", "codex/a", "mac"))
        self.assertEqual((sent["extra"]["delivery"], sent["extra"]["rsvp"], sent["witnessed"]), ("local", "yes", True))
        self.assertEqual(sent["thread_id"], local["thread_id"])
        self.assertEqual(self.object_text(sent["object"]), Path(local["path"]).read_text(encoding="utf-8"))
        for key in amail_journal.RECORD_FIELDS:
            self.assertIn(key, sent)

        # Spooled for another node: the object never keeps a spend code the spooled file carries.
        remote = json.loads(self.as_(
            "codex/a", "send", "--to", "claude/a@gpu-box", "--subject", "Remote request", "--body", "Run it.",
            "--ticket", "end_20261205-120000_abcdef12", "--spend-code", "ABC-123", "--json",
        ).stdout)
        self.assertIn("spend_code", Path(remote["path"]).read_text(encoding="utf-8"))
        rsent = self.one("sent", remote["id"])
        self.assertEqual((rsent["state_to"], rsent["extra"]["delivery"], rsent["extra"]["target_node"]), ("outbox", "outbox", "gpu-box"))
        self.assertNotIn("spend_code", self.object_text(rsent["object"]))
        self.assertNotIn("ABC123", self.object_text(rsent["object"]))

        # Arrived through a transport.
        inbound = (
            "---\nid: \"amail_20261205_100000_feedbeef\"\nthread_id: \"thr_abc123\"\nfrom: \"codex@laptop\"\n"
            "to: \"claude@mac\"\nsubject: \"From the laptop\"\ncreated_at: \"2026-12-05T10:00:00-08:00\"\n---\n\nHello.\n"
        )
        self.run_amail("receive", "--file", "-", "--via", "ssh:laptop", stdin_text=inbound)
        delivered = self.one("delivered", "amail_20261205_100000_feedbeef")
        self.assertEqual((delivered["via"], delivered["state_to"], delivered["from"]), ("ssh:laptop", "inbox", "codex@laptop"))
        self.assertEqual(self.object_text(delivered["object"]), inbound)
        # A duplicate delivery records nothing.
        self.run_amail("receive", "--file", "-", "--via", "ssh:laptop", stdin_text=inbound)
        self.one("delivered", "amail_20261205_100000_feedbeef")

        # Picked up, then answered: the reply is sent and the original archived with the reply's id.
        self.run_amail("move", local["id"], "processing")
        picked = self.one("picked_up", local["id"])
        self.assertEqual((picked["state_from"], picked["state_to"], picked["extra"]["picked_up_by"]), ("inbox", "processing", "move"))
        reply = json.loads(self.as_("claude/a", "reply", local["id"], "--body", "Looked.", "--json").stdout)
        rsent = self.one("sent", reply["reply"]["id"])
        self.assertEqual(rsent["extra"]["in_reply_to"], local["id"])
        archived = self.one("archived", local["id"])
        self.assertEqual((archived["state_from"], archived["state_to"], archived["status"]), ("processing", "archive", "completed"))
        self.assertEqual((archived["extra"]["reply_id"], archived["actor"]), (reply["reply"]["id"], "claude/a"))
        self.assertEqual(self.object_text(archived["object"]), Path(reply["archived"]["path"]).read_text(encoding="utf-8"))
        self.assertNotEqual(archived["object"], sent["object"])

        # Closed with a note; rejected with a reason; retracted by its sender.
        closed = self.send("codex/a", "claude/a", "Close me")
        self.run_amail("close", closed["id"], "--note", "Handled elsewhere.")
        rec = self.one("archived", closed["id"])
        self.assertEqual((rec["status"], rec["extra"]["note"]), ("completed", "Handled elsewhere."))
        rejected = self.send("codex/a", "claude/a", "Reject me")
        self.run_amail("reject", rejected["id"], "--reason", "Out of scope.")
        rec = self.one("archived", rejected["id"])
        self.assertEqual((rec["status"], rec["extra"]["reason"]), ("rejected", "Out of scope."))
        oops = self.send("codex/a", "claude/a", "Oops")
        self.run_amail("retract", oops["id"], "--from", "codex/a", "--reason", "Wrong recipient.")
        rec = self.one("retracted", oops["id"])
        self.assertEqual((rec["state_from"], rec["state_to"], rec["status"]), ("inbox", "archive", "retracted"))
        self.assertEqual((rec["actor"], rec["extra"]["reason"]), ("codex/a", "Wrong recipient."))
        self.assertIn("status: \"retracted\"", self.object_text(rec["object"]))

        # A transport forwards the spooled request under its lease.
        lease = json.loads(self.run_amail("transport", "take", "--name", "ssh", "--json").stdout)
        self.run_amail("move", remote["id"], "archive", "--status", "forwarded", "--lease", lease["token"])
        fwd = self.one("archived", remote["id"])
        self.assertEqual((fwd["state_from"], fwd["status"], fwd["actor"]), ("outbox", "forwarded", "transport:ssh"))
        self.assertNotIn(lease["token"], (self.jdir / f"{fwd['ts'][:7]}.jsonl").read_text(encoding="utf-8"))

        code, report = self.verify()
        self.assertEqual(code, 0, report)
        self.assertTrue(report["ok"])
        self.assertEqual(report["records"], len(self.records()))
        seqs = [r["seq"] for r in self.records()]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))

        filtered = self.records("--event", "archived")
        self.assertTrue(filtered and all(r["event"] == "archived" for r in filtered))
        self.assertEqual({r["thread_id"] for r in self.records("--thread", local["thread_id"])}, {local["thread_id"]})
        self.assertEqual(self.records("--since", "2999-01-01"), [])
        self.assertEqual(len(self.records("--limit", "2")), 2)

        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.jdir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((self.jdir / "objects").stat().st_mode), 0o700)
            for path in self.jdir.rglob("*"):
                if path.is_file() and not path.name.endswith(".lock"):
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path)

    def test_an_archive_records_who_archived_it_as_its_actor(self) -> None:
        self.run_amail("init")
        for verb, args in (("close", ("--note", "done")), ("reject", ("--reason", "no")), ("move", ("archive",))):
            sent = self.send("codex/a", "claude/a", verb)
            self.as_("claude/a", verb, sent["id"], *args)
            rec = self.one("archived", sent["id"])
            self.assertEqual(rec["actor"], "claude/a", verb)
            self.assertIn('archived_by: "claude/a"', self.object_text(rec["object"]), verb)

    def test_endorsement_claim_and_release_events(self) -> None:
        self.run_amail("init")
        minter, spender = "cli.claude/a-mail", "claude/other"
        coded = json.loads(self.as_(
            minter, "endorse", "--for", spender, "--words", "run the unit tests", "--tickets", "1",
            "--expires", "2h", "--spend-codes", "--json",
        ).stdout)
        code = coded["spend_codes"][0]
        minted = [r for r in self.records("--event", "endorsement_minted") if r["extra"]["endorsement"] == coded["id"]]
        self.assertEqual(len(minted), 1)
        extra = minted[0]["extra"]
        self.assertEqual((extra["minter"], extra["spender"], extra["words"], extra["tickets"]), (minter, spender, "run the unit tests", 1))
        self.assertTrue(extra["requires_spend_code"])
        self.assertEqual((minted[0]["actor"], minted[0]["message_id"], minted[0]["object"]), (minter, None, None))

        spent = json.loads(self.as_(
            spender, "send", "--ticket", coded["id"], "--spend-code", code, "--subject", "Run tests", "--body", "b", "--json",
        ).stdout)
        took = json.loads(self.as_(minter, "claim", "--json").stdout)
        self.assertEqual(took["event"], "claimed")
        claimed = self.one("claimed", spent["id"])
        self.assertEqual((claimed["state_from"], claimed["state_to"], claimed["actor"]), ("inbox", "processing", minter))
        self.assertEqual((claimed["extra"]["endorsement"], claimed["extra"]["ticket"]), (coded["id"], coded["id"]))
        picked = self.one("picked_up", spent["id"])
        self.assertEqual((picked["extra"]["picked_up_by"], picked["extra"]["endorsement"]), ("claim", coded["id"]))

        # A plain request the endorsement covers is claimed untagged, then released back to the inbox.
        plain = json.loads(self.as_(
            minter, "endorse", "--for", spender, "--words", "lint the repo", "--tickets", "2", "--expires", "2h", "--json",
        ).stdout)
        req = json.loads(self.as_(spender, "send", "--to", minter, "--subject", "Lint", "--body", "b", "--json").stdout)
        self.assertEqual(json.loads(self.as_(minter, "claim", "--json").stdout)["event"], "claimed")
        self.assertTrue(self.one("claimed", req["id"])["extra"]["untagged"])
        self.as_(minter, "claim", "--release", req["id"], "--reason", "not lint", "--json")
        released = self.one("released", req["id"])
        self.assertEqual((released["state_from"], released["state_to"]), ("processing", "inbox"))
        self.assertEqual((released["extra"]["endorsement"], released["extra"]["reason"]), (plain["id"], "not lint"))

        self.as_(minter, "endorse", "--extend", plain["id"], "--expires", "3h", "--json")
        ext = [r for r in self.records("--event", "endorsement_extended") if r["extra"]["endorsement"] == plain["id"]]
        self.assertEqual(len(ext), 1)
        self.as_(minter, "endorse", "--revoke", plain["id"], "--reason", "done for today", "--json")
        rev = [r for r in self.records("--event", "endorsement_revoked") if r["extra"]["endorsement"] == plain["id"]]
        self.assertEqual((len(rev), rev[0]["extra"]["reason"]), (1, "done for today"))

        # No spend code value anywhere in the journal, in any spelling.
        blob = "".join(p.read_text(encoding="utf-8") for p in self.jdir.rglob("*") if p.is_file() and p.name != "HEAD.lock")
        bare = code.replace("-", "")
        self.assertNotIn(bare, blob.replace("-", ""))
        self.assertNotIn("code_salt", blob)
        self.assertEqual(self.verify()[0], 0)


    def _mock_codex(self, name: str, body: str) -> Path:
        bin_dir = self.root / "mock_bin"
        bin_dir.mkdir(exist_ok=True)
        py_path = bin_dir / f"{name}.py"
        py_path.write_text(body, encoding="utf-8")
        if os.name == "nt":
            cmd = bin_dir / f"{name}.cmd"
            cmd.write_text(f'@echo off\r\n"{sys.executable}" "{py_path}" %*\r\n', encoding="utf-8")
            return cmd
        sh = bin_dir / name
        sh.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py_path}" "$@"\n', encoding="utf-8")
        os.chmod(sh, 0o755)
        return sh

    def test_invoke_started_and_finished(self) -> None:
        self.run_amail("init")
        ok = self._mock_codex("codex_ok", (
            "import json, sys\nsys.stdin.read()\n"
            "print(json.dumps({'type': 'thread.started', 'thread_id': 't1'}))\n"
            "print(json.dumps({'type': 'item.completed', 'item': {'id': 'i1', 'type': 'agent_message', 'text': 'Done.'}}))\n"
            "print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 5}}))\n"
        ))
        bad = self._mock_codex("codex_bad", "import sys\nsys.stdin.read()\nprint('boom', file=sys.stderr)\nsys.exit(1)\n")
        self.run_amail("config", "set", "subagent.enabled", "true")
        self.run_amail("config", "set", "subagent.allow_codex", "true")
        self.run_amail("config", "set", "subagent.codex_bin", str(ok))
        good = json.loads(self.run_amail(
            "send", "--from", "cli.claude/repo", "--to", "codex/repo", "--subject", "Review", "--body", "b", "--invoke", "--json",
        ).stdout)
        started, finished = self.one("invoke_started", good["id"]), self.one("invoke_finished", good["id"])
        self.assertEqual((started["extra"]["harness"], started["extra"]["invocation"]), ("codex", good["id"]))
        self.assertEqual(self.one("picked_up", good["id"])["extra"]["picked_up_by"], "invoke")
        self.assertEqual(finished["extra"]["result"], "succeeded")
        self.assertEqual(finished["extra"]["reply_id"], good["invocation"]["reply"]["id"])
        self.assertIsNone(finished["state_to"])
        self.assertEqual(self.one("archived", good["id"])["extra"]["invocation"], good["id"])

        self.run_amail("config", "set", "subagent.codex_bin", str(bad))
        failed = self.run_amail(
            "send", "--from", "cli.claude/repo", "--to", "codex/repo", "--subject", "Again", "--body", "b", "--invoke", "--json",
            expect_ok=False,
        )
        msg_id = next(r["message_id"] for r in self.records("--event", "sent") if r["subject"] == "Again")
        self.assertNotEqual(failed.returncode, 0)
        rec = self.one("invoke_finished", msg_id)
        self.assertEqual((rec["extra"]["result"], rec["state_from"], rec["state_to"]), ("failed", "processing", "inbox"))
        self.assertTrue(rec["extra"]["returned_to_inbox"])
        self.assertEqual(self.verify()[0], 0)


class TestJournalIntegrity(JournalTestBase):
    def _populate(self) -> List[Dict[str, Any]]:
        self.run_amail("init")
        for idx in range(3):
            self.send("codex/a", "claude/a", f"Message {idx}", f"Body {idx}")
        return self.records()

    def test_verify_names_an_edited_or_deleted_record_and_an_altered_object(self) -> None:
        recs = self._populate()
        self.assertEqual(self.verify()[0], 0)
        month = self.jdir / f"{recs[0]['ts'][:7]}.jsonl"
        original = month.read_bytes()

        # One byte changed in record 2.
        lines = original.split(b"\n")
        lines[1] = lines[1].replace(b"Message 1", b"Message X", 1)
        month.write_bytes(b"\n".join(lines))
        code, report = self.verify()
        self.assertEqual(code, 1)
        self.assertEqual((report["first_error"]["seq"], report["first_error"]["file"]), (2, month.name))
        self.assertIn("hash", report["first_error"]["problem"])
        text = self.run_amail("journal", "verify", expect_ok=False).stdout
        self.assertIn("first problem at seq 2", text)

        # Record 2 deleted.
        lines = original.split(b"\n")
        del lines[1]
        month.write_bytes(b"\n".join(lines))
        code, report = self.verify()
        self.assertEqual(code, 1)
        self.assertEqual(report["first_error"]["seq"], 3)
        self.assertIn("missing", report["first_error"]["problem"])

        # The last record deleted: HEAD names a seq the chain no longer reaches.
        month.write_bytes(b"\n".join(original.split(b"\n")[:2]) + b"\n")
        code, report = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("removed from the end", report["first_error"]["problem"])

        # An object altered.
        month.write_bytes(original)
        self.assertEqual(self.verify()[0], 0)
        obj = self.jdir / "objects" / recs[0]["object"][:2] / recs[0]["object"]
        obj.write_bytes(obj.read_bytes() + b"tampered\n")
        code, report = self.verify()
        self.assertEqual(code, 1)
        self.assertEqual(report["first_error"]["seq"], 1)
        self.assertIn("altered", report["first_error"]["problem"])

    def test_exit_codes_and_anchors(self) -> None:
        recs = self._populate()
        # 0: intact, no gaps.
        code, report = self.verify()
        self.assertEqual((code, report["exit_code"], report["gaps"]), (0, 0, 0))

        # status prints the head as one line to copy elsewhere.
        status = self.run_amail("journal", "status").stdout
        self.assertIn(f"head: {recs[-1]['seq']} {recs[-1]['hash']}", status)

        # Anchors kept elsewhere: each found one is reported with its seq and ts.
        code, report = self.verify("--anchor", recs[0]["hash"], "--anchor", recs[-1]["hash"].upper())
        self.assertEqual(code, 0, report)
        self.assertEqual(
            [(a["seq"], a["ts"], a["found"]) for a in report["anchors"]],
            [(1, recs[0]["ts"], True), (recs[-1]["seq"], recs[-1]["ts"], True)],
        )
        text = self.run_amail("journal", "verify", "--anchor", recs[1]["hash"]).stdout
        self.assertIn(f"anchor {recs[1]['hash']}: seq 2 at {recs[1]['ts']}", text)

        # An anchor the chain does not hold fails with exit 1 and is named.
        missing = "0" * 64
        code, report = self.verify("--anchor", recs[0]["hash"], "--anchor", missing)
        self.assertEqual((code, report["ok"]), (1, False))
        self.assertIn(missing, report["first_error"]["problem"])
        self.assertIn(f"anchor {missing}: NOT FOUND", self.run_amail("journal", "verify", "--anchor", missing, expect_ok=False).stdout)
        bad = self.run_amail("journal", "verify", "--anchor", "not-a-hash", expect_ok=False)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("64-hex-digit", bad.stderr)

        # A full rewrite: a new, internally consistent chain verifies, and only the anchor catches it.
        month = self.jdir / f"{recs[0]['ts'][:7]}.jsonl"
        rewritten, prev = [], ""
        for raw in month.read_bytes().decode("utf-8").splitlines():
            rec = json.loads(raw)
            rec["subject"] = "Rewritten"
            rec["prev"] = prev
            rec.pop("hash")
            rec["hash"] = amail_journal.record_hash(rec)
            prev = rec["hash"]
            rewritten.append(amail_journal.canonical(rec))
        # Bytes, not text: text mode writes \r\n on Windows, and the journal is LF-only.
        month.write_bytes(("\n".join(rewritten) + "\n").encode("utf-8"))
        (self.jdir / "HEAD").write_bytes(json.dumps({"seq": len(rewritten), "hash": prev, "file": month.name}).encode("utf-8"))
        self.assertEqual(self.verify()[0], 0)
        code, report = self.verify("--anchor", recs[-1]["hash"])
        self.assertEqual(code, 1)
        self.assertIn(recs[-1]["hash"], report["first_error"]["problem"])

    def test_identical_text_is_stored_once(self) -> None:
        self.run_amail("init")
        msg = self.send("codex/a", "claude/a", "Same text")
        # A plain move by a session with no address keeps the file byte for byte: no archived_by to add. The
        # harness this suite runs under would otherwise give it one.
        markers = ("ANTIGRAVITY_", "CLAUDECODE", "CLAUDE_CODE_", "CLAUDE_AGENT_SDK_", "CODEX_", "GEMINI_CLI")
        anonymous = {k: v for k, v in self.env.items() if not k.startswith(markers)}
        anonymous["AMAIL_NO_PROC_DETECT"] = "1"
        self.run_amail("move", msg["id"], "archive", env=anonymous)
        sent, archived = self.one("sent", msg["id"]), self.one("archived", msg["id"])
        self.assertEqual(sent["object"], archived["object"])
        objects = [p for p in (self.jdir / "objects").rglob("*") if p.is_file()]
        self.assertEqual(len(objects), 1)

    def test_disabled_journal_writes_nothing(self) -> None:
        self.run_amail("init")
        self.run_amail("config", "set", "journal.enabled", "false")
        self.send("codex/a", "claude/a", "Unrecorded")
        self.assertFalse(self.jdir.exists())
        status = json.loads(self.run_amail("journal", "status", "--json").stdout)
        self.assertEqual((status["enabled"], status["records"]), (False, 0))
        self.assertIn("journal: off", self.run_amail("journal", "status").stdout)
        self.assertFalse((self.home / "state" / "journal-errors.log").exists())

    def test_journal_failure_never_fails_the_bus_and_is_a_gap(self) -> None:
        self.run_amail("init")
        blocker = self.root / "not-a-dir"
        blocker.write_text("a file where the journal should be\n", encoding="utf-8")
        self.run_amail("config", "set", "journal.path", str(blocker))
        proc = self.run_amail("send", "--from", "codex/a", "--to", "claude/a", "--subject", "Still sent", "--body", "b", "--json")
        msg = json.loads(proc.stdout)
        self.assertTrue(Path(msg["path"]).exists())
        self.assertIn("logged as a gap", proc.stderr)
        log = (self.home / "state" / "journal-errors.log").read_text(encoding="utf-8").splitlines()
        entry = json.loads(log[-1])
        self.assertEqual((entry["event"], entry["message_id"]), ("sent", msg["id"]))
        self.assertTrue(entry["error"])
        status = json.loads(self.run_amail("journal", "status", "--json").stdout)
        self.assertEqual(status["gaps"], 1)
        # Intact chain with a logged gap: exit 2, and the gap is listed.
        code, report = self.verify()
        self.assertEqual((code, report["ok"], report["gaps"], report["exit_code"]), (2, True, 1, 2))
        self.assertEqual(report["gap_entries"][0]["message_id"], msg["id"])
        text = self.run_amail("journal", "verify", expect_ok=False)
        self.assertEqual(text.returncode, 2)
        self.assertIn("gaps: 1", text.stdout)
        self.assertIn(msg["id"], text.stdout)

        # A relative journal.path is refused by config set.
        bad = self.run_amail("config", "set", "journal.path", "relative/dir", expect_ok=False)
        self.assertIn("absolute", bad.stderr)

        if os.name != "nt" and os.geteuid() != 0:
            # A journal directory the bus cannot write to.
            self.run_amail("config", "reset", "journal.path")
            self.send("codex/a", "claude/a", "Recorded")
            os.chmod(self.jdir, 0o500)
            try:
                after = self.send("codex/a", "claude/a", "Also sent")
                self.assertTrue(Path(after["path"]).exists())
            finally:
                os.chmod(self.jdir, 0o700)
            self.assertEqual(json.loads(self.run_amail("journal", "status", "--json").stdout)["gaps"], 2)
            self.assertEqual(self.verify()[0], 2)

    def test_import_backfills_existing_mail_once(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        self.run_amail("config", "set", "journal.enabled", "false")
        a = self.send("codex/a", "claude/a", "Waiting")
        b = self.send("codex/a", "claude/a", "Done")
        self.run_amail("close", b["id"])
        c = self.send("codex/a", "claude/a@gpu-box", "Spooled")
        d = self.send("codex/a", "claude/a", "Working")
        self.run_amail("move", d["id"], "processing")
        self.run_amail("config", "set", "journal.enabled", "true")
        live = self.send("codex/a", "claude/a", "Live")

        out = json.loads(self.run_amail("journal", "import", "--json").stdout)
        self.assertEqual((out["imported"], out["skipped"], out["failed"]), (4, 1, []))
        imported = self.records("--event", "imported")
        by_id = {r["message_id"]: r for r in imported}
        self.assertEqual(set(by_id), {a["id"], b["id"], c["id"], d["id"]})
        self.assertTrue(all(r["witnessed"] is False for r in imported))
        self.assertEqual(
            (by_id[a["id"]]["state_to"], by_id[b["id"]]["state_to"], by_id[c["id"]]["state_to"], by_id[d["id"]]["state_to"]),
            ("inbox", "archive", "outbox", "processing"),
        )
        self.assertEqual(by_id[b["id"]]["status"], "completed")
        self.assertEqual([r["message_id"] for r in self.records("--message", live["id"])], [live["id"]])
        again = json.loads(self.run_amail("journal", "import", "--json").stdout)
        self.assertEqual((again["imported"], again["skipped"]), (0, 5))
        self.assertEqual(self.verify()[0], 0)


class TestJournalExport(JournalTestBase):
    def test_export_verifies_offline_and_fails_after_tampering(self) -> None:
        self.run_amail("init")
        for idx in range(3):
            self.send("codex/a", "claude/a", f"Export {idx}", f"Body {idx}")
        out = self.root / "export.zip"
        result = json.loads(self.run_amail("journal", "export", "--out", str(out), "--json").stdout)
        manifest = result["manifest"]
        self.assertEqual((manifest["record_count"], manifest["first_seq"], manifest["last_seq"]), (3, 1, 3))
        self.assertEqual(manifest["head_hash"], manifest["last_hash"])
        self.assertEqual(manifest["amail_version"], self.run_amail("--version").stdout.split()[-1])
        self.assertTrue(manifest["node"])
        code, report = self.verify("--archive", str(out))
        self.assertEqual(code, 0, report)
        head = json.loads(self.run_amail("journal", "status", "--json").stdout)["head_hash"]
        code, report = self.verify("--archive", str(out), "--anchor", head)
        self.assertEqual((code, report["anchors"][0]["seq"]), (0, 3))
        code, report = self.verify("--archive", str(out), "--anchor", "f" * 64)
        self.assertEqual(code, 1)

        # The module verifies an export without bin/amail.
        standalone = subprocess.run(
            [sys.executable, str(REPO_ROOT / "bin" / "amail_journal.py"), "verify-archive", str(out), "--anchor", head],
            capture_output=True, check=False,
        )
        self.assertEqual(standalone.returncode, 0, standalone.stderr)

        def tampered(name: str, change) -> Path:
            dest = self.root / f"tampered-{name.replace('/', '_')}.zip"
            with zipfile.ZipFile(out) as src, zipfile.ZipFile(dest, "w") as dst:
                for item in src.namelist():
                    data = src.read(item)
                    dst.writestr(item, change(data) if item == name else data)
            return dest

        with zipfile.ZipFile(out) as zf:
            month = next(n for n in zf.namelist() if n.startswith("journal/"))
            obj = next(n for n in zf.namelist() if n.startswith("objects/"))
        code, report = self.verify("--archive", str(tampered(month, lambda d: d.replace(b"Export 1", b"Export 9"))))
        self.assertEqual(code, 1)
        self.assertFalse(report["ok"])
        code, report = self.verify("--archive", str(tampered(obj, lambda d: d + b"x")))
        self.assertEqual(code, 1)
        self.assertTrue(any("altered" in e["problem"] for e in report["errors"]))

        # A range keeps whole month files; a range with no records exports none.
        empty = self.root / "empty.zip"
        none = json.loads(self.run_amail("journal", "export", "--out", str(empty), "--until", "2000-01-01", "--json").stdout)
        self.assertEqual(none["manifest"]["record_count"], 0)
        self.assertEqual(self.verify("--archive", str(empty))[0], 0)


class TestJournalModule(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.jdir = Path(self._tmpdir.name) / "journal"

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _append(self, event: str, when: datetime.datetime, text: str | None = None) -> Dict[str, Any]:
        return amail_journal.append(
            self.jdir, {"event": event, "message_id": f"m-{event}"}, text=text,
            lock=lambda _p: contextlib.nullcontext(), now=when,
        )

    def test_month_rollover_keeps_the_chain(self) -> None:
        # Month files follow this machine's local time, so the test's times are local too.
        tz = datetime.datetime.now().astimezone().tzinfo
        r1 = self._append("sent", datetime.datetime(2026, 12, 31, 23, 59, 59, tzinfo=tz), text="---\nid: a\n---\n")
        r2 = self._append("picked_up", datetime.datetime(2027, 1, 1, 0, 0, 1, tzinfo=tz))
        files = [p.name for p in amail_journal.month_files(self.jdir)]
        self.assertEqual(len(files), 2)
        self.assertEqual((r2["seq"], r2["prev"]), (2, r1["hash"]))
        self.assertEqual(amail_journal.verify(self.jdir)["ok"], True)
        # A clock set back never writes into a month before the newest file.
        r3 = self._append("archived", datetime.datetime(2026, 11, 1, tzinfo=tz))
        self.assertEqual(len(amail_journal.month_files(self.jdir)), 2)
        self.assertEqual(r3["prev"], r2["hash"])
        report = amail_journal.verify(self.jdir)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["records"], 3)

    def test_record_hash_is_canonical_sha256(self) -> None:
        rec = self._append("sent", datetime.datetime.now().astimezone())
        body = {k: v for k, v in rec.items() if k != "hash"}
        import hashlib

        expected = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        self.assertEqual(rec["hash"], expected)
        self.assertEqual(rec["prev"], "")
        self.assertEqual(set(rec), set(amail_journal.RECORD_FIELDS))

    def test_a_torn_last_line_is_reported_and_the_chain_continues(self) -> None:
        now = datetime.datetime.now().astimezone()
        self._append("sent", now)
        month = amail_journal.month_files(self.jdir)[0]
        with open(month, "ab") as fh:
            fh.write(b'{"seq":2,"trunc')
        rec = self._append("archived", now)
        self.assertEqual(rec["seq"], 2)
        report = amail_journal.verify(self.jdir)
        self.assertFalse(report["ok"])
        self.assertIn("not valid JSON", report["first_error"]["problem"])


class TestJournalMCP(JournalTestBase):
    def test_mcp_journal_tool_status_verify_list(self) -> None:
        self.run_amail("init")
        msg = self.send("codex/a", "claude/a", "Via MCP")
        proc = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "mcp"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", env=self.env, bufsize=1,
        )
        try:
            next_id = [0]

            def rpc(method: str, params: Dict[str, Any]) -> Dict[str, Any]:
                next_id[0] += 1
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": next_id[0], "method": method, "params": params}) + "\n")
                proc.stdin.flush()
                return json.loads(proc.stdout.readline())

            def tool(args: Dict[str, Any]) -> Dict[str, Any]:
                resp = rpc("tools/call", {"name": "amail_journal", "arguments": args})
                return resp["result"]

            rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test"}})
            tools = {t["name"]: t for t in rpc("tools/list", {})["result"]["tools"]}
            self.assertIn("amail_journal", tools)
            hints = tools["amail_journal"]["annotations"]
            self.assertEqual(
                (hints["readOnlyHint"], hints["destructiveHint"], hints["idempotentHint"], hints["openWorldHint"]),
                (True, False, True, False),
            )
            status = json.loads(tool({"operation": "status"})["content"][0]["text"])
            self.assertEqual((status["enabled"], status["records"]), (True, 1))
            verified = json.loads(tool({"operation": "verify"})["content"][0]["text"])
            self.assertTrue(verified["ok"])
            self.assertEqual(verified["exit_code"], 0)
            anchored = json.loads(tool({"operation": "verify", "anchors": [status["head_hash"], "e" * 64]})["content"][0]["text"])
            self.assertEqual((anchored["ok"], anchored["exit_code"]), (False, 1))
            self.assertEqual([a["found"] for a in anchored["anchors"]], [True, False])
            listed = json.loads(tool({"operation": "list", "message": msg["id"]})["content"][0]["text"])
            self.assertEqual([r["event"] for r in listed["records"]], ["sent"])
            self.assertTrue(tool({"operation": "export"}).get("isError"))

            # An MCP reply journals its archive with the reply's id, as the CLI does.
            replied = rpc("tools/call", {"name": "amail_reply", "arguments": {"target": msg["id"], "from": "claude/a", "body": "ok"}})
            reply_id = json.loads(replied["result"]["content"][0]["text"])["reply"]["id"]
            archived = self.one("archived", msg["id"])
            self.assertEqual((archived["extra"]["reply_id"], archived["actor"]), (reply_id, "claude/a"))
        finally:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=10)
            for stream in (proc.stdout, proc.stderr):
                if stream:
                    stream.close()


if __name__ == "__main__":
    unittest.main()
