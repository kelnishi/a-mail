#!/usr/bin/env python3
"""amail monitor: the live view, the web front end, and the administrator's actions (docs/MONITOR.md)."""

from __future__ import annotations

import base64
import hashlib
import http.client
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
AMAIL_BIN = REPO_ROOT / "bin" / "amail"
HOSTILE_SUBJECT = "<script>alert('subject')</script> & \"quotes\""
HOSTILE_BODY = "<img src=x onerror=alert('body')>\n</textarea><b>bold</b>\n"

_CORE: Any = None


def load_core() -> Any:
    """bin/amail loaded in this process, once, for the web server and the in-process checks."""
    global _CORE
    if _CORE is None:
        loader = importlib.machinery.SourceFileLoader("amail_monitor_under_test", str(AMAIL_BIN))
        spec = importlib.util.spec_from_loader("amail_monitor_under_test", loader)
        assert spec is not None
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        _CORE = mod
    return _CORE


class MonitorTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name).resolve()
        self.home = self.root / ".a-mail"
        self.env = os.environ.copy()
        self.env["AMAIL_HOME"] = str(self.home)
        self.env["HOME"] = str(self.root)
        self.env["USERPROFILE"] = str(self.root)
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        for key in ("AMAIL_AGENT", "AMAIL_NODE", "AMAIL_READ_ONLY", "AMAIL_SUBAGENT_DEPTH", "AMAIL_NO_INVOKE"):
            self.env.pop(key, None)
        self.run_amail("init")
        self.run_amail("node", "set", "mac")

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def run_amail(
        self, *args: str, expect_ok: bool = True, env: Optional[Dict[str, str]] = None, stdin_text: Optional[str] = None,
    ) -> subprocess.CompletedProcess:
        raw = subprocess.run(
            [sys.executable, str(AMAIL_BIN), *args],
            input=stdin_text.encode("utf-8") if stdin_text is not None else None,
            capture_output=True, env=env or self.env, check=False,
        )
        proc = subprocess.CompletedProcess(
            raw.args, raw.returncode,
            raw.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n"),
            raw.stderr.decode("utf-8", errors="replace").replace("\r\n", "\n"),
        )
        if expect_ok and proc.returncode != 0:
            self.fail(f"amail {' '.join(args)} failed (rc={proc.returncode}):\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
        return proc

    def refused(self, *args: str, env: Optional[Dict[str, str]] = None, stdin_text: Optional[str] = None) -> str:
        proc = self.run_amail(*args, expect_ok=False, env=env, stdin_text=stdin_text)
        self.assertNotEqual(proc.returncode, 0, f"amail {' '.join(args)} was not refused: {proc.stdout}")
        return proc.stderr + proc.stdout

    def send(self, subject: str = "Review the parser", body: str = "Please look.", sender: str = "codex/a", to: str = "claude/a", **extra: str) -> Dict[str, Any]:
        args = ["send", "--from", sender, "--to", to, "--subject", subject, "--body", body, "--json"]
        for key, value in extra.items():
            args += [f"--{key.replace('_', '-')}", value]
        return json.loads(self.run_amail(*args).stdout)

    def monitor(self, *args: str, expect_ok: bool = True, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        proc = self.run_amail("monitor", *args, "--json", expect_ok=expect_ok, env=env)
        return json.loads(proc.stdout)

    def frame(self) -> Dict[str, Any]:
        return json.loads(self.run_amail("monitor", "--once", "--json").stdout)

    def records(self, event: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        jdir = self.home / "journal"
        for path in sorted(jdir.glob("*.jsonl")):
            for line in path.read_bytes().decode("utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    if event is None or rec["event"] == event:
                        out.append(rec)
        return out

    def object_text(self, sha: str) -> str:
        return (self.home / "journal" / "objects" / sha[:2] / sha).read_bytes().decode("utf-8")

    def message_path(self, msg_id: str) -> Path:
        hits = [p for p in self.home.rglob("*.md") if f'id: "{msg_id}"' in p.read_bytes().decode("utf-8", "replace")]
        self.assertEqual(len(hits), 1, hits)
        return hits[0]


class TestFrame(MonitorTestBase):
    def test_once_text_shows_waiting_running_and_recent_events(self) -> None:
        waiting = self.send("Waiting request")
        running = self.send("Running request")
        self.run_amail("move", running["id"], "processing")
        out = self.run_amail("monitor", "--once").stdout
        self.assertIn("INBOX: waiting to be picked up (1)", out)
        self.assertIn("PROCESSING: picked up (1)", out)
        self.assertIn(waiting["id"], out)
        self.assertIn(running["id"], out)
        self.assertIn("RECENT EVENTS", out)
        self.assertIn("picked_up", out)
        self.assertIn("acting as admin", out)
        self.assertIn("ask the agent", out)

    def test_once_json_carries_every_section(self) -> None:
        sent = self.send("Waiting request", rsvp="yes")
        snap = self.frame()
        for key in ("inbox", "admin_inbox", "processing", "outbox", "runs", "waits", "pokes", "tickets", "journal", "events", "counts"):
            self.assertIn(key, snap)
        self.assertEqual(snap["format"], "a-mail-monitor")
        self.assertEqual(snap["counts"]["inbox"], 1)
        row = snap["inbox"][0]
        self.assertEqual(row["id"], sent["id"])
        self.assertEqual(row["rsvp"], "yes")
        self.assertTrue(snap["journal"]["enabled"])
        self.assertEqual(snap["events"][-1]["event"], "sent")
        self.assertFalse(snap["read_only"])

    def test_text_frame_neutralizes_terminal_control_characters(self) -> None:
        self.send("Hello \x1b[2J\x1b[31mred‮ flipped")
        out = self.run_amail("monitor", "--once").stdout
        self.assertNotIn("\x1b", out)
        self.assertNotIn("‮", out)
        self.assertIn("Hello ?[2J?[31mred? flipped", out)


class TestAdminIdentity(MonitorTestBase):
    """Only `amail monitor` writes mail from admin; every other way in refuses it."""

    def test_send_refuses_admin_sender(self) -> None:
        for sender in ("admin", "cli.admin", "admin/a-mail", "admin@mac"):
            err = self.refused("send", "--from", sender, "--to", "claude/a", "--subject", "x", "--body", "y")
            self.assertIn("bus administrator", err)
        err = self.refused("send", "--to", "claude/a", "--subject", "x", "--body", "y", env=dict(self.env, AMAIL_AGENT="admin"))
        self.assertIn("bus administrator", err)
        self.assertEqual(self.frame()["counts"]["inbox"], 0)

    def test_reply_refuses_admin_sender(self) -> None:
        sent = self.send()
        err = self.refused("reply", sent["id"], "--from", "admin", "--body", "Done.")
        self.assertIn("bus administrator", err)
        self.assertTrue(self.message_path(sent["id"]).parent.name == "claude")

    def test_receive_refuses_admin_sender(self) -> None:
        for sender in ("admin@peer", "admin"):
            raw = f'---\nid: "in-{sender.replace("@", "-")}"\nfrom: "{sender}"\nto: "claude/a@mac"\nsubject: "Hi"\n---\nHello.\n'
            err = self.refused("receive", "--file", "-", "--via", "gateway:peer", stdin_text=raw)
            self.assertIn("bus administrator", err)
            err = self.refused("receive", "--file", "-", "--local", stdin_text=raw)
            self.assertIn("bus administrator", err)
        self.assertEqual(self.frame()["counts"]["inbox"], 0)

    def add_partner_relay(self) -> None:
        relay = self.home / "relays" / "partner"
        relay.mkdir(parents=True)
        (relay / "relay.json").write_bytes(json.dumps(
            {"name": "partner", "nodes": ["partner"], "direction": "inbound"}
        ).encode("utf-8"))
        self.run_amail("config", "set", "relays.partner.enabled", "true")

    def test_post_refuses_admin_sender(self) -> None:
        self.add_partner_relay()
        raw ="---\nid: partner-1\nfrom: admin@partner\nto: claude\nsubject: From a partner\n---\nHello.\n"
        err = self.refused("post", "--via", "partner", "--file", "-", "--json", stdin_text=raw)
        self.assertIn("bus administrator", err)
        ok = raw.replace("admin@partner", "codex@partner")
        self.run_amail("post", "--via", "partner", "--file", "-", "--json", stdin_text=ok)

    def test_mcp_tools_refuse_admin(self) -> None:
        sent = self.send()
        self.add_partner_relay()

        def session(env: Dict[str, str], calls: List[Tuple[str, Dict[str, Any]]]) -> List[Tuple[bool, str]]:
            proc = subprocess.Popen(
                [sys.executable, str(AMAIL_BIN), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env, bufsize=1,
            )
            results: List[Tuple[bool, str]] = []
            try:
                assert proc.stdin is not None and proc.stdout is not None
                msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
                    "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}}]
                msgs += [{"jsonrpc": "2.0", "id": i + 1, "method": "tools/call", "params": {"name": n, "arguments": a}}
                         for i, (n, a) in enumerate(calls)]
                for msg in msgs:
                    proc.stdin.write(json.dumps(msg) + "\n")
                    proc.stdin.flush()
                    reply = json.loads(proc.stdout.readline())
                    if msg["method"] == "tools/call":
                        result = reply["result"]
                        results.append((bool(result.get("isError")), result["content"][0]["text"]))
            finally:
                proc.kill()
                proc.communicate()
            return results

        env = dict(self.env, AMAIL_AGENT="cli.claude/a")
        calls = [
            ("amail_send", {"from": "admin", "to": "claude/a", "subject": "x", "body": "y"}),
            ("amail_reply", {"target": sent["id"], "from": "admin", "body": "y"}),
            ("amail_wait", {"target": sent["id"], "agent": "admin", "timeout_ms": 0}),
            ("amail_check", {"agent": "admin"}),
            ("amail_endorse", {"minter": "admin", "spender": "codex", "words": "w", "tickets": 1, "expires": "1h"}),
            ("amail_post", {"via": "partner", "body": "---\nid: p-2\nfrom: admin@partner\nto: claude\nsubject: Hi\n---\nhi\n"}),
        ]
        for (name, _), (is_error, text) in zip(calls, session(env, calls)):
            self.assertTrue(is_error, f"{name}: {text}")
            self.assertIn("administrator", text, name)
        # A server whose own session is admin does not start.
        proc = self.run_amail("mcp", expect_ok=False, env=dict(self.env, AMAIL_AGENT="admin"), stdin_text="")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("bus administrator", proc.stderr)
        self.assertEqual(self.frame()["counts"]["inbox"], 1)


class TestActions(MonitorTestBase):
    def test_send_writes_admin_mail_journaled_first_and_replies_reach_the_admin_inbox(self) -> None:
        res = self.monitor("send", "--to", "claude/a", "--subject", "Status?", "--body", "Where are we?", "--rsvp", "yes")
        self.assertEqual(res["from"], "admin")
        text = Path(res["path"]).read_bytes().decode("utf-8")
        self.assertIn('from: "admin"', text)
        self.assertNotIn("## Coda", text)
        self.assertNotIn("ticket", text)
        sent = [r for r in self.records("sent") if r["message_id"] == res["id"]]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["actor"], "admin")
        self.assertEqual(self.object_text(sent[0]["object"]), text)
        # The recipient answers as it would anyone; the answer lands in the admin's inbox.
        self.run_amail("reply", res["id"], "--from", "claude/a", "--body", "Halfway.")
        snap = self.frame()
        self.assertEqual(snap["counts"]["admin_inbox"], 1)
        self.assertEqual(snap["admin_inbox"][0]["from"], "claude/a")
        # Admin mail stays on this node.
        err = self.refused("monitor", "send", "--to", "claude/a@other", "--subject", "x", "--body", "y")
        self.assertIn("stays on this node", err)

    def test_edit_marks_the_header_and_journals_before_and_after(self) -> None:
        sent = self.send("Old subject", "Old body.")
        path = self.message_path(sent["id"])
        before = path.read_bytes().decode("utf-8")
        proc =self.run_amail("monitor", "edit", sent["id"], "--subject", "New subject", "--body-file", "-", "--json",
                              stdin_text="New body,\nover two lines.\n")
        res = json.loads(proc.stdout)
        self.assertEqual(sorted(res["fields"]), ["body", "subject"])
        after = path.read_bytes().decode("utf-8")
        self.assertIn('subject: "New subject"', after)
        self.assertIn("New body,\nover two lines.", after)
        self.assertIn('edited_by: "admin"', after)
        self.assertIn("edited_at:", after)
        self.assertEqual(list(path.parent.glob(".amail-monitor-hold.*")), [])
        rec = self.records("edited")[-1]
        self.assertEqual(rec["actor"], "admin")
        self.assertEqual(rec["message_id"], sent["id"])
        self.assertEqual(self.object_text(rec["extra"]["before_object"]), before)
        self.assertEqual(self.object_text(rec["object"]), after)
        self.assertEqual(self.frame()["inbox"][0]["edited_by"], "admin")

    def test_a_message_in_processing_is_not_edited_deleted_or_archived(self) -> None:
        sent = self.send()
        self.run_amail("move", sent["id"], "processing")
        path = self.message_path(sent["id"])
        before = path.read_bytes()
        for args in (("edit", sent["id"], "--body", "changed"), ("delete", sent["id"], "--yes"), ("archive", sent["id"])):
            err = self.refused("monitor", *args)
            self.assertIn("processing", err)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.records("edited") + self.records("deleted"), [])

    def test_no_change_without_its_journal_record(self) -> None:
        sent = self.send()
        path = self.message_path(sent["id"])
        before = path.read_bytes()
        blocker = self.root / "not-a-directory"
        blocker.write_bytes(b"x")
        self.run_amail("config", "set", "journal.path", str(blocker))
        err = self.refused("monitor", "edit", sent["id"], "--body", "changed")
        self.assertIn("journal", err)
        self.assertEqual(path.read_bytes(), before)
        err = self.refused("monitor", "delete", sent["id"], "--yes")
        self.assertIn("journal", err)
        self.assertTrue(path.is_file())
        self.assertEqual(list(path.parent.glob(".amail-monitor-hold.*")), [])
        err = self.refused("monitor", "send", "--to", "claude/a", "--subject", "x", "--body", "y")
        self.assertIn("journal", err)
        self.assertEqual(len(list(path.parent.glob("*.md"))), 1)

    def test_delete_previews_then_removes_and_the_journal_keeps_the_text(self) -> None:
        sent = self.send("To delete", "Text kept by the journal.")
        path = self.message_path(sent["id"])
        text = path.read_bytes().decode("utf-8")
        preview = self.run_amail("monitor", "delete", sent["id"]).stdout
        self.assertIn("Would delete", preview)
        self.assertTrue(path.is_file())
        res = self.monitor("delete", sent["id"], "--yes")
        self.assertTrue(res["deleted"])
        self.assertFalse(path.exists())
        rec = self.records("deleted")[-1]
        self.assertEqual(rec["actor"], "admin")
        self.assertEqual(rec["state_from"], "inbox")
        self.assertEqual(self.object_text(rec["object"]), text)
        report = json.loads(self.run_amail("report", "search", "--json").stdout)
        self.assertEqual({m["id"]: m["state"] for m in report["messages"]}[sent["id"]], "deleted")

    def test_archive_rejects_with_a_reason_the_waiter_sees(self) -> None:
        sent = self.send(rsvp="yes")
        res = self.monitor("archive", sent["id"], "--reason", "Nobody is coming back to this.")
        self.assertEqual(res["status"], "rejected")
        text = Path(res["path"]).read_bytes().decode("utf-8")
        self.assertIn('closed_by: "admin"', text)
        self.assertIn("Nobody is coming back to this.", text)
        rec = self.records("archived")[-1]
        self.assertEqual((rec["actor"], rec["status"]), ("admin", "rejected"))
        woke = json.loads(self.run_amail("wait", sent["id"], "--timeout", "0", "--json", "--agent", "codex/a").stdout)
        self.assertEqual(woke["event"], "closed")
        self.assertEqual(woke["rejection_reason"], "Nobody is coming back to this.")

    def test_poke_wakes_a_running_wait_with_the_note(self) -> None:
        sent = self.send(rsvp="yes")
        waiter = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "wait", sent["id"], "--json", "--timeout", "60", "--interval", "0.1", "--agent", "codex/a"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env,
        )
        try:
            deadline = time.time() + 20
            while time.time() < deadline and not self.frame()["waits"]:
                time.sleep(0.1)
            waits = self.frame()["waits"]
            self.assertEqual([w["target_id"] for w in waits], [sent["id"]])
            self.assertEqual(waits[0]["waiter"], "codex/a")
            res = self.monitor("poke", sent["id"], "--note", "Neon is offline; go ahead without the review.")
            self.assertEqual(res["poked"][0]["waits"], 1)
            out, err = waiter.communicate(timeout=30)
        finally:
            if waiter.poll() is None:
                waiter.kill()
                waiter.communicate()
        self.assertEqual(waiter.returncode, 8, err)
        hit = json.loads(out.decode("utf-8"))
        self.assertEqual(hit["event"], "poked")
        self.assertEqual(hit["note"], "Neon is offline; go ahead without the review.")
        self.assertEqual(hit["poked_by"], "admin")
        self.assertEqual([r["actor"] for r in self.records("poked")], ["admin"])
        self.assertEqual(len(self.records("poke_delivered")), 1)
        snap = self.frame()
        self.assertEqual((snap["pokes"], snap["waits"], snap["counts"]["inbox"]), ([], [], 1))

    def test_a_poke_with_no_wait_running_reaches_the_next_wait_once(self) -> None:
        sent = self.send()
        self.run_amail("monitor", "poke", sent["id"], "--note", "Check your mail.")
        self.assertEqual(len(self.frame()["pokes"]), 1)
        first = self.run_amail("wait", sent["id"], "--timeout", "0", "--json", "--agent", "codex/a", expect_ok=False)
        self.assertEqual(first.returncode, 8)
        self.assertEqual(json.loads(first.stdout)["note"], "Check your mail.")
        second = self.run_amail("wait", sent["id"], "--timeout", "0", "--json", "--agent", "codex/a", expect_ok=False)
        self.assertEqual((second.returncode, json.loads(second.stdout)["event"]), (5, "timeout"))

    def test_read_only_session_views_but_does_not_act(self) -> None:
        sent = self.send()
        ro = dict(self.env, AMAIL_READ_ONLY="1")
        snap = json.loads(self.run_amail("monitor", "--once", "--json", env=ro).stdout)
        self.assertTrue(snap["read_only"])
        self.assertIn("read-only", self.run_amail("monitor", "--once", env=ro).stdout)
        for args in (
            ("send", "--to", "claude/a", "--subject", "x", "--body", "y"),
            ("edit", sent["id"], "--body", "changed"),
            ("delete", sent["id"], "--yes"),
            ("archive", sent["id"]),
            ("poke", sent["id"], "--note", "n"),
            ("revoke", "end_20261201-000000_0000abcd"),
        ):
            self.assertIn("read-only", self.refused("monitor", *args, env=ro))
        self.assertIn("Would delete", self.run_amail("monitor", "delete", sent["id"], env=ro).stdout)
        self.assertEqual(self.records("edited") + self.records("deleted") + self.records("poked"), [])

    def write_endorsement(self, eid: str, **fields: Any) -> None:
        now = time.time()
        rec: Dict[str, Any] = {
            "id": eid, "minter": "claude/a", "spender": "codex/a", "words": "review the docs", "standing": False,
            "tickets": 2, "tickets_left": 2, "created_at": "2026-12-01T00:00:00+00:00", "created_ts": now - 60,
            "expires_ts": now + 3600, "expires_at": "", "heartbeat_ts": now, "claims": [],
        }
        rec.update(fields)
        path = self.home / "state" / "endorsements.json"
        table = json.loads(path.read_bytes().decode("utf-8")) if path.is_file() else {}
        table[eid] = rec
        path.write_bytes(json.dumps(table).encode("utf-8"))

    def test_tickets_list_extend_and_revoke_as_admin(self) -> None:
        eid = "end_20261201-000000_0000abcd"
        self.write_endorsement(eid)
        listed = self.monitor("tickets")
        self.assertEqual([t["id"] for t in listed["tickets"]], [eid])
        self.assertIn("ask the agent", listed["mint_hint"])
        before = json.loads((self.home / "state" / "endorsements.json").read_bytes())[eid]["expires_ts"]
        res = self.monitor("extend", eid, "--expires", "1d")
        table = json.loads((self.home / "state" / "endorsements.json").read_bytes())
        self.assertGreater(table[eid]["expires_ts"], before + 3600)
        self.assertEqual(table[eid]["tickets_left"], 2)
        self.assertEqual(res["id"], eid)
        self.assertEqual(self.records("endorsement_extended")[-1]["actor"], "admin")
        self.assertIn("7 days", self.refused("monitor", "extend", eid, "--expires", "8d"))
        self.monitor("revoke", eid, "--reason", "No longer needed.")
        table = json.loads((self.home / "state" / "endorsements.json").read_bytes())
        self.assertTrue(table[eid]["revoked_at"])
        rec = self.records("endorsement_revoked")[-1]
        self.assertEqual((rec["actor"], rec["extra"]["reason"]), ("admin", "No longer needed."))
        self.assertIn("revoked", self.refused("monitor", "extend", eid, "--expires", "2h"))
        self.assertIn("invalid choice", self.refused("monitor", "mint"))

    def test_extend_needs_the_mint_pin_when_one_is_set(self) -> None:
        eid = "end_20261201-000000_0000abce"
        self.write_endorsement(eid)
        core = load_core()
        core.set_mint_pin_core(self.home, "246810", None)
        self.assertIn("PIN", self.refused("monitor", "extend", eid, "--expires", "2h"))
        self.monitor("extend", eid, "--expires", "2h", "--mint-pin", "246810")

    def test_admin_mail_and_edited_mail_never_spend_a_ticket(self) -> None:
        core = load_core()
        cfg = core.load_config(self.home)
        rec = {"id": "end_20261201-000000_0000abcd", "minter": "claude/a", "spender": "codex/a"}
        admin_meta = {"id": "m1", "from": "admin", "to": "claude/a"}
        self.assertIn("from admin", core._ticket_refusal(self.home, rec, admin_meta, cfg))
        edited_meta = {"id": "m2", "from": "codex/a", "to": "claude/a", "edited_by": "admin"}
        self.assertIn("edited", core._ticket_refusal(self.home, rec, edited_meta, cfg))


class TestWeb(MonitorTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.core = load_core()
        self.mon = self.core._monitor_module()
        self.hostile = self.send(HOSTILE_SUBJECT, HOSTILE_BODY)
        self.start()

    def start(self, read_only: bool = False) -> None:
        patch = {"AMAIL_READ_ONLY": "1"} if read_only else {}
        self._env = mock.patch.dict(os.environ, patch, clear=False)
        self._env.start()
        if not read_only:
            os.environ.pop("AMAIL_READ_ONLY", None)
        self.server = self.mon.make_server(self.core, self.home, interval=2.0, events=10)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self._env.stop()

    def tearDown(self) -> None:
        self.stop()
        super().tearDown()

    def get(self, path: str, token: Optional[str] = "") -> Tuple[int, Dict[str, str], bytes]:
        tok = self.server.token if token == "" else token
        sep = "&" if "?" in path else "?"
        url = f"{self.server.origin}{path}" + (f"{sep}t={urllib.parse.quote(tok)}" if tok is not None else "")
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def post(self, fields: Dict[str, str], token: Optional[str] = "", headers: Optional[Dict[str, str]] = None) -> Tuple[int, Dict[str, Any]]:
        data = dict(fields)
        if token is not None:
            data["t"] = self.server.token if token == "" else token
        req = urllib.request.Request(
            f"{self.server.origin}/act", data=urllib.parse.urlencode(data).encode("utf-8"), method="POST",
            headers=dict({"Content-Type": "application/x-www-form-urlencoded"}, **(headers or {})),
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8")
            try:
                return exc.code, json.loads(body)
            except ValueError:
                return exc.code, {"text": body}

    def test_binds_loopback_only_on_a_random_port(self) -> None:
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertNotEqual(self.server.port, 0)
        self.assertTrue(self.server.url.startswith(f"http://127.0.0.1:{self.server.port}/?t="))
        self.assertGreaterEqual(len(self.server.token), 40)

    def test_every_request_needs_the_token(self) -> None:
        for path in ("/", "/frame.json", "/sections.json", f"/message.json?id={self.hostile['id']}", "/favicon.ico"):
            for token in (None, "wrong", self.server.token[:-1]):
                status, headers, body = self.get(path, token)
                self.assertEqual(status, 403, (path, token))
                self.assertNotIn(self.hostile["id"].encode("utf-8"), body)
        status, _, _ = self.get("/")
        self.assertEqual(status, 200)
        status, body = self.post({"action": "delete", "id": self.hostile["id"]}, token=None)
        self.assertEqual(status, 403)
        status, body = self.post({"action": "delete", "id": self.hostile["id"]}, token="wrong")
        self.assertEqual(status, 403)
        self.assertTrue(self.message_path(self.hostile["id"]).is_file())

    def test_wrong_host_and_foreign_origin_are_refused(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        conn.request("GET", f"/frame.json?t={self.server.token}", headers={"Host": f"evil.example:{self.server.port}"})
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()
        status, _ = self.post({"action": "delete", "id": self.hostile["id"]}, headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertTrue(self.message_path(self.hostile["id"]).is_file())

    def test_page_has_a_strict_csp_and_escapes_bus_strings(self) -> None:
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        csp = headers["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertIn("connect-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        for tag in ("script", "style"):
            inline = re.search(f"<{tag}>(.*?)</{tag}>", page, re.S)
            assert inline is not None
            digest = base64.b64encode(hashlib.sha256(inline.group(1).encode("utf-8")).digest()).decode("ascii")
            self.assertIn(f"'sha256-{digest}'", csp)
        self.assertEqual(len(re.findall(r"<script", page)), 1)
        self.assertNotIn("http://", page.replace(self.server.origin, ""))
        self.assertNotIn("https://", page)
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("onerror=alert", page)
        self.assertIn("&lt;script&gt;alert(&#x27;subject&#x27;)&lt;/script&gt; &amp; &quot;quotes&quot;", page)
        sections = json.loads(self.get("/sections.json")[2].decode("utf-8"))["sections"]
        self.assertNotIn("<script>alert", sections["s-inbox"])
        self.assertIn("&lt;script&gt;", sections["s-inbox"])

    def test_json_endpoints_carry_the_same_frame(self) -> None:
        status, headers, body = self.get("/frame.json")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("application/json"))
        snap = json.loads(body.decode("utf-8"))
        cli = self.frame()
        self.assertEqual(snap["counts"], cli["counts"])
        self.assertEqual([r["id"] for r in snap["inbox"]], [r["id"] for r in cli["inbox"]])
        status, headers, body = self.get(f"/message.json?id={self.hostile['id']}")
        self.assertTrue(headers["Content-Type"].startswith("application/json"))
        message = json.loads(body.decode("utf-8"))["message"]
        self.assertEqual(message["headers"]["subject"], HOSTILE_SUBJECT)
        self.assertTrue(message["body"].startswith(HOSTILE_BODY.rstrip("\n")))

    def test_actions_over_http_act_as_admin(self) -> None:
        status, res = self.post({"action": "edit", "id": self.hostile["id"], "subject": "Calm subject", "body": "Calm body."})
        self.assertEqual(status, 200, res)
        text = self.message_path(self.hostile["id"]).read_bytes().decode("utf-8")
        self.assertIn('edited_by: "admin"', text)
        self.assertEqual(self.records("edited")[-1]["actor"], "admin")
        status, res = self.post({"action": "send", "to": "claude/a", "subject": "From the page", "body": "Hi."})
        self.assertEqual(status, 200, res)
        self.assertEqual(res["result"]["from"], "admin")
        status, res = self.post({"action": "mint", "id": "x"})
        self.assertEqual(status, 400)
        status, res = self.post({"action": "delete", "id": self.hostile["id"]})
        self.assertEqual(status, 200, res)
        self.assertEqual(self.records("deleted")[-1]["message_id"], self.hostile["id"])

    def test_read_only_server_shows_the_bus_and_refuses_actions(self) -> None:
        self.stop()
        self.start(read_only=True)
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertIn("read-only", page)
        self.assertNotIn("data-act=\"delete\"", page)
        self.assertNotIn("id=\"d-edit\"", page)
        status, res = self.post({"action": "delete", "id": self.hostile["id"]})
        self.assertEqual(status, 400)
        self.assertIn("read-only", res["error"])
        self.assertTrue(self.message_path(self.hostile["id"]).is_file())


if __name__ == "__main__":
    unittest.main()
