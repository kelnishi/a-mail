#!/usr/bin/env python3
"""amail cleanup: a preview that changes nothing, and --yes that does what it showed (docs/CLEANUP.md)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
AMAIL_BIN = REPO_ROOT / "bin" / "amail"
DAY = 86400


def message_text(msg_id: str, created_at: str, subject: str = "Old note", **headers: str) -> str:
    extra = "".join(f'{k}: "{v}"\n' for k, v in headers.items())
    return (
        f'---\nid: "{msg_id}"\nthread_id: "thr_{msg_id[-8:]}"\nfrom: "codex/a@mac"\nto: "claude/a@mac"\n'
        f'subject: "{subject}"\ncreated_at: "{created_at}"\n{extra}---\n\nBody of {msg_id}.\n'
    )


def endorsement(eid: str, *, expires_ts: float, tickets_left: int = 1, **fields: Any) -> Dict[str, Any]:
    rec: Dict[str, Any] = {
        "id": eid,
        "minter": "claude/a",
        "spender": "codex/a",
        "words": "review the docs",
        "standing": False,
        "tickets": 1,
        "tickets_left": tickets_left,
        "created_at": "2026-10-01T00:00:00+00:00",
        "expires_ts": expires_ts,
        "expires_at": "",
        "heartbeat_ts": time.time(),
        "claims": [],
    }
    rec.update(fields)
    return rec


class CleanupTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name).resolve()
        self.home = self.root / ".a-mail"
        self.state = self.home / "state"
        self.env = os.environ.copy()
        self.env["AMAIL_HOME"] = str(self.home)
        self.env["TMPDIR"] = "/tmp"
        for key in ("AMAIL_AGENT", "AMAIL_NODE", "AMAIL_READ_ONLY"):
            self.env.pop(key, None)
        self.run_amail("init")
        self.run_amail("node", "set", "mac")

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def run_amail(self, *args: str, expect_ok: bool = True, env: Optional[Dict[str, str]] = None, stdin_text: Optional[str] = None) -> subprocess.CompletedProcess:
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

    def cleanup(self, *args: str) -> Dict[str, Any]:
        return json.loads(self.run_amail("cleanup", *args, "--json").stdout)

    def send(self, subject: str) -> Dict[str, Any]:
        return json.loads(self.run_amail(
            "send", "--from", "codex/a", "--to", "claude/a", "--subject", subject, "--body", "b", "--json",
        ).stdout)

    def records(self, event: Optional[str] = None) -> List[Dict[str, Any]]:
        args = ["journal", "list", "--json"] + (["--event", event] if event else [])
        return json.loads(self.run_amail(*args).stdout)

    def verify_exit(self) -> int:
        return self.run_amail("journal", "verify", "--json", expect_ok=False).returncode

    def write(self, path: Path, text: str, age_seconds: float = 0) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Bytes, so a file compared byte for byte or hashed has the same \n endings on Windows.
        path.write_bytes(text.encode("utf-8"))
        if age_seconds:
            then = time.time() - age_seconds
            os.utime(path, (then, then))
        return path

    def snapshot(self) -> Dict[str, bytes]:
        return {str(p.relative_to(self.home)): p.read_bytes() for p in sorted(self.home.rglob("*")) if p.is_file()}

    @staticmethod
    def rows(result: Dict[str, Any], category: str, key: str = "items") -> List[Dict[str, Any]]:
        return result["categories"][category][key]


class TestCleanupBus(CleanupTestBase):
    """One bus holding something for every category, previewed and then cleaned."""

    def build_bus(self) -> Dict[str, Any]:
        now = time.time()
        built: Dict[str, Any] = {}
        # A month the journal holds in full: a sent message, archived.
        kept_msg = self.send("Archived and journaled")
        self.run_amail("move", kept_msg["id"], "archive")
        built["journaled_id"] = kept_msg["id"]
        built["journaled_month"] = next(p.name for p in (self.home / "archive").iterdir() if p.is_dir())
        # A month holding a message written by hand, which the journal never saw.
        built["unjournaled_id"] = "amail_20250115_100000_0badc0de"
        self.write(
            self.home / "archive" / "2025-01" / "unjournaled.md",
            message_text(built["unjournaled_id"], "2025-01-15T10:00:00+00:00"),
        )
        # Unread inbox mail, 40 days old.
        stale_id = "amail_20261001_100000_5ca1ab1e"
        self.run_amail("receive", "--file", "-", "--local", stdin_text=message_text(stale_id, "2025-06-01T10:00:00+00:00", "Stale"))
        built["stale_id"] = stale_id
        # A request naming a ticket, current, so it stays in the inbox.
        ticketed = "amail_20261101_100000_7e7e7e7e"
        built["ticketed_id"] = ticketed
        self.write(
            self.home / "inbox" / "claude" / "ticketed.md",
            message_text(ticketed, time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), "Ticketed",
                         ticket="end_20261001-000000_000000cc"),
        )

        # Orphaned state, and the live state beside it that must survive.
        self.write(self.state / "origins.json", json.dumps({
            "amail_gone_origin_old": {"via": "ssh:laptop", "received_ts": now - 2 * DAY},
            "amail_gone_origin_new": {"via": "ssh:laptop", "received_ts": now - 60},
        }))
        self.write(self.state / "undeliverable.json", json.dumps({
            "amail_gone_undeliv_acked": {"id": "amail_gone_undeliv_acked", "acknowledged": True},
            "amail_gone_undeliv_unseen": {"id": "amail_gone_undeliv_unseen", "acknowledged": False},
        }))
        jobs = self.state / "invocations"
        self.write(jobs / "amail_gone_finished.json", json.dumps({"target_id": "amail_gone_finished", "status": "succeeded"}))
        self.write(jobs / "amail_gone_finished.log", "worker output\n")
        self.write(jobs / "amail_gone_running.json", json.dumps({"target_id": "amail_gone_running", "status": "running"}))
        self.write(self.state / "requests" / ("a" * 40 + ".json"), json.dumps({"message_id": "amail_x"}), age_seconds=8 * DAY)
        self.write(self.state / "requests" / ("b" * 40 + ".json"), json.dumps({"message_id": ticketed}), age_seconds=DAY)
        self.write(self.state / "posting" / "amail_stuck_post", "", age_seconds=DAY)
        lease = json.dumps({"holder": {"name": "ssh", "epoch": 1, "heartbeat_ts": now, "ttl": 600, "token_hash": "x"}})
        self.write(self.state / "transport.json", lease)
        built["lease"] = lease

        # Endorsements: open, ended long ago, ended recently, ended but a request still names it.
        self.write(self.state / "endorsements.json", json.dumps({
            "end_20261201-000000_000000aa": endorsement("end_20261201-000000_000000aa", expires_ts=now + DAY),
            "end_20261001-000000_000000bb": endorsement("end_20261001-000000_000000bb", expires_ts=now - 40 * DAY),
            "end_20261101-000000_000000dd": endorsement(
                "end_20261101-000000_000000dd", expires_ts=now + DAY,
                revoked_at=time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now - 5 * DAY)),
            ),
            "end_20261001-000000_000000cc": endorsement("end_20261001-000000_000000cc", expires_ts=now - 40 * DAY),
        }))

        # Logs: a notifier log over the limit, and a gap-free journal error log is absent.
        self.write(self.state / "notifier.log", "".join(f"line {i:07d} of the notifier log\n" for i in range(40000)))
        return built

    def test_preview_changes_nothing_and_yes_does_what_it_showed(self) -> None:
        built = self.build_bus()
        options = ("--archive-inbox-older-than", "30", "--prune-archive-before", "2099-01")
        before = self.snapshot()
        preview = self.cleanup(*options)
        self.assertFalse(preview["applied"])
        self.assertEqual(self.snapshot(), before, "a preview changed the bus")
        text = self.run_amail("cleanup", *options).stdout
        self.assertIn("nothing changed", text)
        self.assertEqual(self.snapshot(), before)

        # The month with a message the journal never saw is kept and the message named.
        kept_months = {r["month"]: r for r in self.rows(preview, "archive", "kept")}
        self.assertEqual(set(kept_months), {"2025-01"})
        self.assertEqual(kept_months["2025-01"]["missing"], [built["unjournaled_id"]])
        self.assertIn("amail journal import", kept_months["2025-01"]["reason"])
        self.assertIn(built["unjournaled_id"], text)
        self.assertEqual([r["month"] for r in self.rows(preview, "archive")], [built["journaled_month"]])

        self.assertEqual([r["id"] for r in self.rows(preview, "inbox")], [built["stale_id"]])
        state = {(r["kind"], r["id"]) for r in self.rows(preview, "state")}
        self.assertEqual(state, {
            ("origin", "amail_gone_origin_old"),
            ("undeliverable", "amail_gone_undeliv_acked"),
            ("invocation", "amail_gone_finished"),
            ("request", "amail_x"),
            ("posting", "amail_stuck_post"),
        })
        kept_state = {(r["kind"], r["id"]) for r in self.rows(preview, "state", "kept")}
        self.assertIn(("invocation", "amail_gone_running"), kept_state)
        self.assertIn(("origin", "amail_gone_origin_new"), kept_state)
        self.assertIn(("undeliverable", "amail_gone_undeliv_unseen"), kept_state)
        self.assertEqual([r["id"] for r in self.rows(preview, "endorsements")], ["end_20261001-000000_000000bb"])
        kept_end = {r["id"]: r["reason"] for r in self.rows(preview, "endorsements", "kept")}
        self.assertEqual(set(kept_end), {"end_20261001-000000_000000cc", "end_20261101-000000_000000dd"})
        self.assertIn(built["ticketed_id"], kept_end["end_20261001-000000_000000cc"])
        self.assertIn("ended endorsements stay 30 days", kept_end["end_20261101-000000_000000dd"])
        self.assertEqual([Path(r["path"]).name for r in self.rows(preview, "logs")], ["notifier.log"])

        applied = self.cleanup("--yes", *options)
        self.assertTrue(applied["applied"])
        self.assertEqual(applied["errors"], 0)
        for name, cat in preview["categories"].items():
            planned = [(r["kind"], r["path"]) for r in cat["items"]]
            done = [(r["kind"], r["path"]) for r in applied["categories"][name]["items"] if r.get("done")]
            self.assertEqual(done, planned, f"--yes did not do what the preview showed for {name}")

        # What it changed.
        self.assertFalse((self.home / "archive" / built["journaled_month"]).exists())
        self.assertTrue((self.home / "archive" / "2025-01" / "unjournaled.md").is_file())
        self.assertEqual(list((self.home / "inbox" / "claude").glob("*5ca1ab1e*")), [])
        origins = json.loads((self.state / "origins.json").read_text(encoding="utf-8"))
        self.assertEqual(set(origins), {"amail_gone_origin_new"})
        undeliv = json.loads((self.state / "undeliverable.json").read_text(encoding="utf-8"))
        self.assertEqual(set(undeliv), {"amail_gone_undeliv_unseen"})
        self.assertFalse((self.state / "invocations" / "amail_gone_finished.json").exists())
        self.assertFalse((self.state / "invocations" / "amail_gone_finished.log").exists())
        self.assertFalse((self.state / "posting" / "amail_stuck_post").exists())
        self.assertFalse((self.state / "requests" / ("a" * 40 + ".json")).exists())
        self.assertTrue((self.state / "requests" / ("b" * 40 + ".json")).exists())
        log = (self.state / "notifier.log").read_bytes()
        self.assertLessEqual(len(log), 256 * 1024)
        self.assertTrue(log.startswith(b"line ") and log.endswith(b"line 0039999 of the notifier log\n"))

        # Live state survives: the lease, the running invocation, the open endorsement.
        self.assertEqual((self.state / "transport.json").read_text(encoding="utf-8"), built["lease"])
        self.assertTrue((self.state / "invocations" / "amail_gone_running.json").is_file())
        table = json.loads((self.state / "endorsements.json").read_text(encoding="utf-8"))
        self.assertEqual(set(table), {
            "end_20261201-000000_000000aa", "end_20261101-000000_000000dd", "end_20261001-000000_000000cc",
        })

        # Every change is in the journal, and the chain stays intact.
        pruned = self.records("pruned")
        self.assertEqual([r["message_id"] for r in pruned], [built["journaled_id"]])
        self.assertIsNotNone(pruned[0]["object"])
        self.assertEqual(pruned[0]["state_from"], "archive")
        archived = [r for r in self.records("archived") if r["message_id"] == built["stale_id"]]
        self.assertEqual(len(archived), 1)
        self.assertEqual((archived[0]["status"], archived[0]["extra"].get("cleanup")), ("rejected", True))
        state_recs = {r["extra"]["table"]: r["extra"]["ids"] for r in self.records("state_pruned")}
        self.assertEqual(state_recs["origins.json"], ["amail_gone_origin_old"])
        self.assertEqual(state_recs["undeliverable.json"], ["amail_gone_undeliv_acked"])
        self.assertEqual(state_recs["invocations"], ["amail_gone_finished"])
        self.assertEqual(state_recs["requests"], ["amail_x"])
        self.assertEqual(state_recs["posting"], ["amail_stuck_post"])
        ended = self.records("endorsement_pruned")
        self.assertEqual([r["extra"]["endorsement"] for r in ended], ["end_20261001-000000_000000bb"])
        self.assertEqual(ended[0]["extra"]["ended"], "expired")
        trimmed = self.records("log_trimmed")
        self.assertEqual([r["extra"]["file"] for r in trimmed], ["state/notifier.log"])
        self.assertEqual(self.verify_exit(), 0)

        # A second run of the default categories finds nothing more to do.
        again = self.cleanup("--yes")
        self.assertEqual(sum(len(c["items"]) for c in again["categories"].values()), 0)

    def test_import_unblocks_a_month_the_journal_missed(self) -> None:
        built = self.build_bus()
        self.run_amail("journal", "import")
        result = self.cleanup("--prune-archive-before", "2099-01", "--no-state", "--no-endorsements", "--no-logs")
        self.assertEqual(sorted(r["month"] for r in self.rows(result, "archive")), sorted(["2025-01", built["journaled_month"]]))
        self.assertEqual(self.rows(result, "archive", "kept"), [])
        self.cleanup("--yes", "--prune-archive-before", "2099-01", "--no-state", "--no-endorsements", "--no-logs")
        self.assertFalse((self.home / "archive" / "2025-01").exists())
        self.assertEqual(self.verify_exit(), 0)


class TestCleanupGuards(CleanupTestBase):
    def test_read_only_subagent_refuses_yes(self) -> None:
        self.write(self.state / "posting" / "amail_stuck_post", "", age_seconds=DAY)
        env = dict(self.env, AMAIL_READ_ONLY="1")
        before = self.snapshot()
        proc = self.run_amail("cleanup", "--yes", expect_ok=False, env=env)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("read-only", proc.stderr)
        self.assertEqual(self.snapshot(), before)
        # The preview reads only, so a read-only session may run it.
        self.assertEqual(self.run_amail("cleanup", env=env).returncode, 0)

    def test_gap_naming_a_message_keeps_its_month(self) -> None:
        msg = self.send("Gapped")
        self.run_amail("move", msg["id"], "archive")
        gap = {"ts": "2026-12-06T00:00:00.000+00:00", "event": "picked_up", "message_id": msg["id"], "error": "OSError: disk full"}
        self.write(self.state / "journal-errors.log", json.dumps(gap) + "\n")
        result = self.cleanup("--prune-archive-before", "2099-01")
        kept = self.rows(result, "archive", "kept")
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["gapped"], [msg["id"]])
        logs_kept = self.rows(result, "logs", "kept")
        self.assertIn("journal-errors.log", logs_kept[0]["path"])
        self.cleanup("--yes", "--prune-archive-before", "2099-01")
        self.assertEqual(len(list((self.home / "archive").rglob("*.md"))), 1)
        self.assertEqual((self.state / "journal-errors.log").read_text(encoding="utf-8"), json.dumps(gap) + "\n")

    def test_journal_off_keeps_months_and_endorsements(self) -> None:
        msg = self.send("Unrecorded")
        self.run_amail("move", msg["id"], "archive")
        self.run_amail("config", "set", "journal.enabled", "false")
        self.write(self.state / "endorsements.json", json.dumps({
            "end_20261001-000000_000000bb": endorsement("end_20261001-000000_000000bb", expires_ts=time.time() - 40 * DAY),
        }))
        result = self.cleanup("--yes", "--prune-archive-before", "2099-01")
        self.assertIn("journal is off", self.rows(result, "archive", "kept")[0]["reason"])
        self.assertIn("journal is off", self.rows(result, "endorsements", "kept")[0]["reason"])
        self.assertEqual(len(list((self.home / "archive").rglob("*.md"))), 1)

    def test_bad_month_is_refused(self) -> None:
        proc = self.run_amail("cleanup", "--prune-archive-before", "2026-13", expect_ok=False)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("YYYY-MM", proc.stderr)

    def test_paths_outside_the_home_or_in_the_journal_are_refused(self) -> None:
        loader = importlib.machinery.SourceFileLoader("amail_cleanup_under_test", str(AMAIL_BIN))
        spec = importlib.util.spec_from_loader("amail_cleanup_under_test", loader)
        assert spec is not None
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        jdir = self.home / "journal"
        outside = self.write(self.root / "outside.txt", "keep me")
        with self.assertRaises(mod.AmailError):
            mod._cleanup_target(self.home, jdir, outside)
        with self.assertRaises(mod.AmailError):
            mod._cleanup_target(self.home, jdir, self.home / "state" / ".." / ".." / "outside.txt")
        with self.assertRaises(mod.AmailError):
            mod._cleanup_target(self.home, jdir, jdir / "HEAD")
        link = self.home / "state" / "link.log"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            return
        with self.assertRaises(mod.AmailError):
            mod._cleanup_target(self.home, jdir, link)
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep me")


if __name__ == "__main__":
    unittest.main()
