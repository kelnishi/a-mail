#!/usr/bin/env python3
"""The session list: `whoami` records an address, `check`, `send` and `reply` refresh it, `sessions` lists it."""

from __future__ import annotations

import datetime
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
AMAIL_BIN = REPO_ROOT / "bin" / "amail"
ADDRESS = "cli.claude/demo"


def _load_core() -> Any:
    loader = importlib.machinery.SourceFileLoader("amail_core_sessions", str(AMAIL_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


def _stamp(delta: datetime.timedelta) -> str:
    return (datetime.datetime.now(datetime.timezone.utc) - delta).strftime("%Y-%m-%dT%H:%M:%SZ")


class TestSessions(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = (Path(self._tmp.name) / ".a-mail").resolve()
        self.env = os.environ.copy()
        self.env["AMAIL_HOME"] = str(self.home)
        self.env["AMAIL_AGENT"] = ADDRESS
        self.env.pop("AMAIL_READ_ONLY", None)
        self.table = self.home / "state" / "sessions.json"
        self.run_amail("init")

    def tearDown(self) -> None:
        state = self.home / "state"
        if state.is_dir():
            state.chmod(0o700)
        self._tmp.cleanup()

    def run_amail(self, *args: str, env: Optional[Dict[str, str]] = None, ok: bool = True) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            [sys.executable, str(AMAIL_BIN), *args],
            capture_output=True,
            env=env or self.env,
            check=False,
            encoding="utf-8",
        )
        if ok and proc.returncode != 0:
            self.fail(f"amail {' '.join(args)} failed ({proc.returncode}): {proc.stdout}{proc.stderr}")
        return proc

    def seed(self, entries: Dict[str, Any]) -> None:
        self.table.parent.mkdir(parents=True, exist_ok=True)
        self.table.write_bytes(json.dumps({"version": 1, "sessions": entries}).encode("utf-8"))

    @staticmethod
    def entry(address: str, last: datetime.timedelta, first: Optional[datetime.timedelta] = None) -> Dict[str, Any]:
        agent, _, scope = address.partition("/")
        return {
            "agent": agent,
            "scope": scope or None,
            "first_seen": _stamp(first if first is not None else last),
            "last_seen": _stamp(last),
        }

    def stored(self) -> Dict[str, Any]:
        return json.loads(self.table.read_text(encoding="utf-8"))["sessions"]

    def listed(self, *args: str) -> List[Dict[str, Any]]:
        return json.loads(self.run_amail("sessions", "--json", *args).stdout)["sessions"]

    def test_whoami_records_the_detected_address(self) -> None:
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.run_amail("sessions").stdout.strip(), "No sessions recorded.")
        self.run_amail("whoami")
        rows = self.listed()
        self.assertEqual([r["address"] for r in rows], [ADDRESS])
        self.assertEqual((rows[0]["agent"], rows[0]["scope"]), ("cli.claude", "demo"))
        self.assertEqual(rows[0]["first_seen"], rows[0]["last_seen"])
        self.assertIn(ADDRESS, self.run_amail("sessions").stdout)

    def test_whoami_keeps_first_seen_and_moves_last_seen(self) -> None:
        self.seed({ADDRESS: self.entry(ADDRESS, datetime.timedelta(hours=2), first=datetime.timedelta(days=5))})
        before = self.stored()[ADDRESS]
        self.run_amail("whoami", "--json")
        after = self.stored()[ADDRESS]
        self.assertEqual(after["first_seen"], before["first_seen"])
        self.assertGreater(after["last_seen"], before["last_seen"])

    def test_check_send_and_reply_refresh_last_seen(self) -> None:
        old = datetime.timedelta(hours=3)
        self.seed({ADDRESS: self.entry(ADDRESS, old)})
        stale = self.stored()[ADDRESS]["last_seen"]

        self.run_amail("check")
        checked = self.stored()[ADDRESS]["last_seen"]
        self.assertGreater(checked, stale)

        self.seed({ADDRESS: self.entry(ADDRESS, old)})
        self.run_amail("send", "--to", "codex/demo", "--subject", "Hi", "--body", "x")
        self.assertGreater(self.stored()[ADDRESS]["last_seen"], stale)

        sent = json.loads(
            self.run_amail(
                "send", "--from", "cli.codex/demo", "--to", "claude/demo", "--subject", "Q", "--body", "x", "--json"
            ).stdout
        )
        self.seed({ADDRESS: self.entry(ADDRESS, old)})
        self.run_amail("reply", sent["id"], "--body", "A")
        self.assertGreater(self.stored()[ADDRESS]["last_seen"], stale)

    def test_an_explicit_sender_or_agent_is_not_recorded(self) -> None:
        self.run_amail("send", "--from", "cli.codex/other", "--to", "claude/demo", "--subject", "Hi", "--body", "x")
        self.run_amail("check", "claude")
        self.assertFalse(self.table.exists())

    def test_since_filters_and_the_list_is_most_recent_first(self) -> None:
        self.seed(
            {
                "cli.claude/old": self.entry("cli.claude/old", datetime.timedelta(days=10)),
                "cli.codex/mid": self.entry("cli.codex/mid", datetime.timedelta(days=1)),
                "cli.claude/new": self.entry("cli.claude/new", datetime.timedelta(minutes=5)),
            }
        )
        self.assertEqual(
            [r["address"] for r in self.listed()], ["cli.claude/new", "cli.codex/mid", "cli.claude/old"]
        )
        self.assertEqual([r["address"] for r in self.listed("--since", "2")], ["cli.claude/new", "cli.codex/mid"])
        self.assertEqual([r["address"] for r in self.listed("--since", "0.01")], ["cli.claude/new"])
        self.assertEqual(self.run_amail("sessions", "--since", "-1", ok=False).returncode, 2)

    def test_entries_unseen_for_thirty_days_expire_on_read_and_on_write(self) -> None:
        self.seed(
            {
                "cli.claude/stale": self.entry("cli.claude/stale", datetime.timedelta(days=31)),
                "cli.claude/fresh": self.entry("cli.claude/fresh", datetime.timedelta(days=29)),
            }
        )
        self.assertEqual([r["address"] for r in self.listed()], ["cli.claude/fresh"])
        self.assertIn("cli.claude/stale", self.stored())
        self.run_amail("whoami")
        self.assertEqual(set(self.stored()), {"cli.claude/fresh", ADDRESS})

    def test_a_malformed_table_lists_nothing_and_is_rewritten(self) -> None:
        self.table.write_text("not json", encoding="utf-8")
        self.assertEqual(self.listed(), [])
        self.run_amail("whoami")
        self.assertEqual(list(self.stored()), [ADDRESS])

    def test_the_list_is_capped_with_the_oldest_dropped(self) -> None:
        core = _load_core()
        total = core.SESSIONS_CAP + 5
        entries = {
            f"cli.claude/s{i:04d}": self.entry(f"cli.claude/s{i:04d}", datetime.timedelta(minutes=i + 1))
            for i in range(total)
        }
        self.seed(entries)
        rows = core.list_sessions(self.home)
        self.assertEqual(len(rows), core.SESSIONS_CAP)
        self.assertEqual(rows[0]["address"], "cli.claude/s0000")
        self.assertNotIn(f"cli.claude/s{total - 1:04d}", [r["address"] for r in rows])
        self.assertTrue(core.record_session_seen(self.home, ADDRESS))
        stored = self.stored()
        self.assertEqual(len(stored), core.SESSIONS_CAP)
        self.assertIn(ADDRESS, stored)
        self.assertNotIn("cli.claude/s0499", stored)

    def test_a_refresh_inside_a_minute_does_not_rewrite_the_file(self) -> None:
        core = _load_core()
        self.assertTrue(core.record_session_seen(self.home, ADDRESS))
        self.assertFalse(core.record_session_seen(self.home, ADDRESS))

    def test_a_read_only_subagent_skips_the_write_without_failing(self) -> None:
        env = dict(self.env, AMAIL_READ_ONLY="1")
        proc = self.run_amail("whoami", env=env)
        self.assertEqual(proc.stdout.strip(), ADDRESS)
        self.run_amail("check", env=env)
        self.assertFalse(self.table.exists())

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs a POSIX non-root user")
    def test_a_bus_the_shell_cannot_write_skips_the_write_without_failing(self) -> None:
        (self.home / "state").chmod(0o500)
        proc = self.run_amail("whoami")
        self.assertEqual(proc.stdout.strip(), ADDRESS)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.run_amail("check", "--json").returncode, 0)

    def test_admin_and_node_qualified_addresses_are_never_recorded(self) -> None:
        core = _load_core()
        self.assertFalse(core.record_session_seen(self.home, "admin"))
        self.assertFalse(core.record_session_seen(self.home, "cli.claude/demo@other"))
        self.assertFalse(core.record_session_seen(self.home, None))
        self.assertFalse(self.table.exists())


if __name__ == "__main__":
    unittest.main()
