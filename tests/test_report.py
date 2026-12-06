#!/usr/bin/env python3
"""`amail report`: one query layer over the journal (or the bus) for the CLI, MCP and HTML (docs/REPORT.md)."""

from __future__ import annotations

import base64
import contextlib
import datetime
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
AMAIL_BIN = REPO_ROOT / "bin" / "amail"
sys.path.insert(0, str(REPO_ROOT / "bin"))
import amail_journal  # noqa: E402

BODY_A = "Please build the <script>window.__pwned=1</script> parser <img src=x onerror=\"window.__pwned=2\">"


def local(*args: int) -> datetime.datetime:
    """A local time (with its own DST offset), as the journal writes it."""
    return datetime.datetime(*args).astimezone()


def message_text(mid: str, tid: str, tname: str, frm: str, to: str, subject: str, body: str, sent: datetime.datetime,
                 in_reply_to: Optional[str] = None, **extra: str) -> str:
    lines = [
        "---", f'id: "{mid}"', f'thread_id: "{tid}"', f'thread_name: "{tname}"',
        f'in_reply_to: "{in_reply_to}"' if in_reply_to else "in_reply_to: null",
        f'from: "{frm}"', f'to: "{to}"', f'subject: "{subject}"',
        f'created_at: "{sent.replace(microsecond=0).isoformat()}"',
        f'sent_at: "{sent.isoformat(timespec="milliseconds")}"',
    ]
    lines.extend(f'{k}: "{v}"' for k, v in extra.items())
    return "\n".join(lines + ["---", "", body, ""])


class ReportTestBase(unittest.TestCase):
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
        self.run_amail("init")
        self.run_amail("node", "set", "mac")

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def run_amail(self, *args: str, expect_ok: bool = True, env: Optional[Dict[str, str]] = None, cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
        raw = subprocess.run(
            [sys.executable, str(AMAIL_BIN), *args], capture_output=True, env=env or self.env, check=False,
            cwd=str(cwd) if cwd else None,
        )
        proc = subprocess.CompletedProcess(
            raw.args, raw.returncode,
            raw.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n"),
            raw.stderr.decode("utf-8", errors="replace").replace("\r\n", "\n"),
        )
        if expect_ok and proc.returncode != 0:
            self.fail(f"amail {' '.join(args)} failed (rc={proc.returncode}):\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
        return proc

    def report(self, *args: str) -> Dict[str, Any]:
        return json.loads(self.run_amail("report", *args, "--json").stdout)

    def ids(self, *args: str) -> List[str]:
        return [m["id"] for m in self.report("search", *args)["messages"]]


class FixtureJournal(ReportTestBase):
    """Eight messages over two days, written as journal records with known times:

    | id | from -> to | thread | sent | picked up | replied by |
    | mA | cli.codex/a -> t3.claude/b | alpha (tA) | 12-01 10:00:00 | +2 s | mB at +10 s |
    | mC | cli.codex/a -> gemini.antigravity/x | beta (tC) | 12-01 11:00:00 | +30 s | mD at +100 s |
    | mE | codex@laptop -> claude/b, via ssh:laptop | gamma (tE) | 12-02 09:00:00 | +5 s | mF at +40 s |
    | mG | cli.codex/a -> claude/z@gpu, undeliverable | tG | 12-02 12:00 | | |
    | mH | t3.claude/b -> cli.codex/a, retracted | tH | 12-02 13:00 | | |
    """

    def setUp(self) -> None:
        super().setUp()
        events: List[Tuple[datetime.datetime, Dict[str, Any], Optional[str]]] = []

        def sent(mid: str, tid: str, tname: str, frm: str, to: str, subject: str, body: str, when: datetime.datetime,
                 reply_to: Optional[str] = None, state_to: str = "inbox") -> None:
            text = message_text(mid, tid, tname, frm, to, subject, body, when, reply_to)
            events.append((when, {
                "event": "sent", "message_id": mid, "thread_id": tid, "from": frm, "to": to, "subject": subject,
                "state_to": state_to, "actor": frm, "node": "mac", "extra": {"in_reply_to": reply_to},
            }, text))

        def ev(kind: str, mid: str, when: datetime.datetime, **fields: Any) -> None:
            events.append((when, dict({"event": kind, "message_id": mid, "node": "mac"}, **fields), None))

        t = local(2026, 12, 1, 10, 0, 0)
        sent("mA", "tA", "alpha", "cli.codex/a", "t3.claude/b", "Build the parser", BODY_A, t)
        ev("picked_up", "mA", t + datetime.timedelta(seconds=2), state_from="inbox", state_to="processing", extra={"picked_up_by": "move"})
        sent("mB", "tA", "alpha", "t3.claude/b", "cli.codex/a", "Re: Build the parser", "Done.", t + datetime.timedelta(seconds=10), "mA")
        ev("archived", "mA", t + datetime.timedelta(seconds=11), state_from="processing", state_to="archive",
           status="completed", extra={"reply_id": "mB"})

        t = local(2026, 12, 1, 11, 0, 0)
        sent("mC", "tC", "beta", "cli.codex/a", "gemini.antigravity/x", "Review the lexer", "Look at lexer.py", t)
        ev("picked_up", "mC", t + datetime.timedelta(seconds=30), state_from="inbox", state_to="processing", extra={"picked_up_by": "claim"})
        sent("mD", "tC", "beta", "gemini.antigravity/x", "cli.codex/a", "Re: Review the lexer", "LGTM", t + datetime.timedelta(seconds=100), "mC")

        t = local(2026, 12, 2, 9, 0, 0)
        text_e = message_text("mE", "tE", "gamma", "codex@laptop", "claude/b@mac", "From the laptop", "Hello from afar", t)
        events.append((t, {"event": "delivered", "message_id": "mE", "thread_id": "tE", "from": "codex@laptop",
                           "to": "claude/b@mac", "subject": "From the laptop", "via": "ssh:laptop", "state_to": "inbox", "node": "mac"}, text_e))
        ev("picked_up", "mE", t + datetime.timedelta(seconds=5), state_from="inbox", state_to="processing", extra={"picked_up_by": "move"})
        sent("mF", "tE", "gamma", "claude/b", "codex@laptop", "Re: From the laptop", "Hi back", t + datetime.timedelta(seconds=40), "mE", "outbox")

        t = local(2026, 12, 2, 12, 0, 0)
        sent("mG", "tG", "lost", "cli.codex/a", "claude/z@gpu", "Lost one", "Nobody home", t, None, "outbox")
        ev("archived", "mG", t + datetime.timedelta(minutes=5), state_from="outbox", state_to="archive", status="undeliverable",
           extra={"reason": "no route"})

        t = local(2026, 12, 2, 13, 0, 0)
        sent("mH", "tH", "oops", "t3.claude/b", "cli.codex/a", "Wrong one", "Ignore", t)
        ev("retracted", "mH", t + datetime.timedelta(minutes=1), state_from="inbox", state_to="archive", status="retracted")

        events.sort(key=lambda item: item[0])
        for when, fields, text in events:
            amail_journal.append(self.jdir, fields, text=text, lock=lambda _p: contextlib.nullcontext(), now=when)


class TestSearchAndFilters(FixtureJournal):
    def test_search_reads_the_journal_and_every_filter_narrows_it(self) -> None:
        res = self.report("search")
        self.assertEqual(res["source"], "journal")
        self.assertEqual([m["id"] for m in res["messages"]], ["mA", "mB", "mC", "mD", "mE", "mF", "mG", "mH"])
        self.assertNotIn("body", res["messages"][0])

        # Text: subject, body and addresses, every word, any case.
        self.assertEqual(self.ids("PARSER"), ["mA", "mB"])
        self.assertEqual(self.ids("lexer.py"), ["mC"])
        self.assertEqual(self.ids("parser", "done"), ["mB"])
        self.assertEqual(self.ids("--text", "laptop"), ["mE", "mF"])
        self.assertEqual(self.ids("nothing-matches-this"), [])
        with_body = self.report("search", "pwned", "--bodies")["messages"]
        self.assertEqual([m["id"] for m in with_body], ["mA"])
        self.assertEqual(with_body[0]["body"].strip(), BODY_A)

        # Thread, by id or by name.
        self.assertEqual(self.ids("--thread", "alpha"), ["mA", "mB"])
        self.assertEqual(self.ids("--thread", "tC"), ["mC", "mD"])

        # Time: a bare --until date covers that whole day.
        self.assertEqual(self.ids("--since", "2026-12-02"), ["mE", "mF", "mG", "mH"])
        self.assertEqual(self.ids("--until", "2026-12-01"), ["mA", "mB", "mC", "mD"])
        self.assertEqual(self.ids("--since", "2026-12-01T10:30", "--until", "2026-12-02T09:00:30"), ["mC", "mD", "mE"])

        # Platform: either end of a message counts.
        self.assertEqual(self.ids("--harness", "antigravity"), ["mC", "mD"])
        self.assertEqual(self.ids("--ui", "t3"), ["mA", "mB", "mH"])
        self.assertEqual(self.ids("--ui", "(none)"), ["mE", "mF", "mG"])
        self.assertEqual(self.ids("--node", "laptop"), ["mE", "mF"])
        self.assertEqual(self.ids("--node", "gpu"), ["mG"])
        self.assertEqual(self.ids("--node", "mac"), ["mA", "mB", "mC", "mD", "mE", "mF", "mG", "mH"])
        # An address without a UI matches every UI of its harness; with one, only that UI.
        self.assertEqual(self.ids("--address", "claude/b"), ["mA", "mB", "mE", "mF", "mH"])
        self.assertEqual(self.ids("--address", "t3.claude/b"), ["mA", "mB", "mH"])
        self.assertEqual(self.ids("--address", "claude/b@mac"), ["mA", "mB", "mE", "mF", "mH"])
        self.assertEqual(self.ids("--address", "claude@gpu"), ["mG"])
        self.assertEqual(self.ids("--via", "ssh:laptop"), ["mE"])
        self.assertEqual(len(self.ids("--via", "local")), 7)
        self.assertEqual(self.ids("--harness", "codex", "--ui", "t3", "--since", "2026-12-02"), ["mH"])

        limited = self.report("search", "--limit", "2")
        self.assertEqual(([m["id"] for m in limited["messages"]], limited["count"], limited["total"]), (["mG", "mH"], 2, 8))

        # The local node drops out of a displayed address; other nodes stay.
        e = next(m for m in res["messages"] if m["id"] == "mE")
        self.assertEqual((e["from_p"]["address"], e["to_p"]["address"], e["to_p"]["node"]), ("codex@laptop", "claude/b", "mac"))

        bad = self.run_amail("report", "search", "--since", "yesterday", expect_ok=False)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("not an ISO-8601 time", bad.stderr)


class TestThread(FixtureJournal):
    def test_thread_orders_messages_and_events_with_latencies(self) -> None:
        res = self.report("thread", "alpha")
        self.assertEqual((res["thread_id"], res["thread_name"], res["count"]), ("tA", "alpha", 2))
        self.assertEqual([m["id"] for m in res["messages"]], ["mA", "mB"])
        self.assertEqual(
            [(e["message_id"], e["event"]) for e in res["timeline"]],
            [("mA", "sent"), ("mA", "picked_up"), ("mB", "sent"), ("mA", "archived")],
        )
        self.assertEqual([e["delta_s"] for e in res["timeline"]], [None, 2.0, 8.0, 1.0])
        self.assertEqual(res["span_s"], 11.0)
        self.assertEqual(res["participants"], ["cli.codex/a", "t3.claude/b"])
        a = res["messages"][0]
        self.assertEqual(a["latency"], {"pickup_s": 2.0, "reply_s": 10.0, "pickup_to_reply_s": 8.0})
        self.assertEqual((a["reply_ids"], a["status"], a["picked_up_by"]), (["mB"], "completed", "move"))
        self.assertEqual(res["messages"][1]["in_reply_to"], "mA")

        # A thread id, or a message id in the thread, finds the same thread.
        self.assertEqual(self.report("thread", "tA")["count"], 2)
        self.assertEqual(self.report("thread", "mB")["thread_id"], "tA")

        # Across nodes: the reply's latency runs from the request's arrival on this machine.
        gamma = self.report("thread", "GAMMA")["messages"][0]
        self.assertEqual((gamma["via"], gamma["latency"]["pickup_s"], gamma["latency"]["reply_s"]), ("ssh:laptop", 5.0, 40.0))

        text = self.run_amail("report", "thread", "alpha").stdout
        self.assertIn("thread alpha (tA): 2 message(s)", text)
        self.assertIn("picked up 2.00 s, replied 10.0 s", text)

        missing = self.run_amail("report", "thread", "no-such-thread", expect_ok=False)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("No thread", missing.stderr)

    def test_a_thread_name_shared_by_two_threads_is_refused(self) -> None:
        when = local(2026, 12, 3, 8, 0, 0)
        text = message_text("mZ", "tZ", "alpha", "codex", "claude", "Another alpha", "x", when)
        amail_journal.append(self.jdir, {"event": "sent", "message_id": "mZ", "thread_id": "tZ", "from": "codex", "to": "claude"},
                             text=text, lock=lambda _p: contextlib.nullcontext(), now=when)
        proc = self.run_amail("report", "thread", "alpha", expect_ok=False)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("2 threads are named 'alpha': tA, tZ", proc.stderr)


class TestGraphAndStats(FixtureJournal):
    def test_graph_edges_and_dot(self) -> None:
        g = self.report("graph")
        edges = {(e["from"], e["to"]): e for e in g["edges"]}
        self.assertEqual(len(edges), 7)
        self.assertEqual(edges[("t3.claude/b", "cli.codex/a")]["count"], 2)
        self.assertEqual(edges[("cli.codex/a", "t3.claude/b")]["count"], 1)
        self.assertEqual(edges[("cli.codex/a", "t3.claude/b")]["median_reply_s"], 10.0)
        self.assertEqual(edges[("codex@laptop", "claude/b")]["count"], 1)

        by_h = self.report("graph", "--by", "harness")
        self.assertEqual(
            [(e["from"], e["to"], e["count"]) for e in by_h["edges"]],
            [("claude", "codex", 3), ("codex", "claude", 3), ("antigravity", "codex", 1), ("codex", "antigravity", 1)],
        )
        nodes = {n["id"]: n for n in by_h["nodes"]}
        self.assertEqual((nodes["codex"]["sent"], nodes["codex"]["received"]), (4, 4))
        self.assertEqual(self.report("graph", "--by", "node", "--node", "gpu")["edges"], [{"from": "mac", "to": "gpu", "count": 1, "replied": 0, "median_reply_s": None}])

        dot = self.run_amail("report", "graph", "--by", "harness", "--dot").stdout
        self.assertTrue(dot.startswith("digraph amail {"))
        self.assertIn('"codex" -> "claude" [label="3"', dot)
        self.assertIn('"antigravity" -> "codex" [label="1"', dot)
        self.assertTrue(dot.rstrip().endswith("}"))

    def test_stats_on_the_known_fixture(self) -> None:
        s = self.report("stats")
        self.assertEqual((s["messages"], s["threads"], s["replied"]), (8, 5, 3))
        self.assertEqual((s["undeliverable"], s["retracted"], s["rejected"]), (1, 1, 0))
        # Replies at 10, 100 and 40 s; pick-ups at 2, 30 and 5 s (linear interpolation between ranks).
        self.assertEqual(s["latency"]["reply_s"], {"count": 3, "min": 10.0, "median": 40.0, "p90": 88.0, "max": 100.0, "mean": 50.0})
        self.assertEqual(s["latency"]["pickup_s"]["median"], 5.0)
        self.assertEqual(s["latency"]["pickup_s"]["p90"], 25.0)
        self.assertEqual(s["by_sender"], {"cli.codex/a": 3, "t3.claude/b": 2, "claude/b": 1, "codex@laptop": 1, "gemini.antigravity/x": 1})
        self.assertEqual(s["by_harness"], {"codex": 8, "claude": 6, "antigravity": 2})
        self.assertEqual(s["by_ui"], {"cli": 6, "t3": 3, "(none)": 3, "gemini": 2})
        self.assertEqual(s["by_node"], {"mac": 8, "laptop": 2, "gpu": 1})
        self.assertEqual(s["by_via"], {"local": 7, "ssh:laptop": 1})
        self.assertEqual(s["by_day"], {"2026-12-01": 4, "2026-12-02": 4})
        self.assertEqual(s["by_status"], {"open": 5, "completed": 1, "retracted": 1, "undeliverable": 1})
        self.assertEqual(s["events"]["sent"], 7)
        self.assertEqual(s["events"]["delivered"], 1)

        narrowed = self.report("stats", "--since", "2026-12-02")
        self.assertEqual((narrowed["messages"], narrowed["latency"]["reply_s"]["median"]), (4, 40.0))
        text = self.run_amail("report", "stats").stdout
        self.assertIn("replied: 3, undeliverable: 1, retracted: 1, rejected: 0", text)
        self.assertIn("arrival -> reply: n=3 median 40.0 s, p90 1.5 min", text)


class TestBusFallback(ReportTestBase):
    def test_journal_off_reads_the_bus_folders_and_says_so(self) -> None:
        self.run_amail("config", "set", "journal.enabled", "false")
        sent = json.loads(self.run_amail("send", "--from", "cli.codex/a", "--to", "t3.claude/b", "--subject", "Fallback check",
                                         "--body", "via the folders", "--json").stdout)
        self.run_amail("move", sent["id"], "processing", env=dict(self.env, AMAIL_AGENT="t3.claude/b"))
        self.run_amail("reply", sent["id"], "--body", "ok", env=dict(self.env, AMAIL_AGENT="t3.claude/b"))
        self.assertFalse(any(self.jdir.glob("*.jsonl")))

        res = self.report("search")
        self.assertEqual(res["source"], "bus")
        self.assertTrue(any("journal is off" in n for n in res["notes"]))
        self.assertEqual(len(res["messages"]), 2)
        req = next(m for m in res["messages"] if m["id"] == sent["id"])
        self.assertEqual((req["status"], req["state"], req["picked_up_by"]), ("completed", "archive", "move"))
        self.assertIsNotNone(req["latency"]["pickup_s"])
        self.assertIsNotNone(req["latency"]["reply_s"])
        trace = self.report("thread", sent["id"])
        self.assertEqual([e["event"] for e in trace["timeline"]], ["sent", "picked_up", "sent", "archived"])
        self.assertTrue(all(e["witnessed"] is False for e in trace["timeline"]))
        self.assertEqual(self.report("stats")["replied"], 1)
        self.assertIn("note: The journal is off", self.run_amail("report", "search").stdout)

    def test_an_empty_journal_falls_back_and_source_journal_forces_it(self) -> None:
        self.run_amail("send", "--from", "codex", "--to", "claude", "--subject", "Before the journal", "--body", "x")
        for path in self.jdir.glob("*.jsonl"):
            path.write_bytes(b"")
        self.assertEqual(self.report("search")["source"], "bus")
        forced = self.report("search", "--source", "journal")
        self.assertEqual((forced["source"], forced["messages"]), ("journal", []))


class TestHtml(FixtureJournal):
    def write(self, *args: str) -> Tuple[Path, str, Dict[str, Any]]:
        out = self.root / "report.html"
        res = json.loads(self.run_amail("report", "html", "--out", str(out), *args, "--json").stdout)
        return out, out.read_bytes().decode("utf-8"), res

    def test_html_is_self_contained_escaped_private_and_locked_down(self) -> None:
        out, page, res = self.write()
        self.assertEqual((res["messages"], res["bodies"], res["source"]), (8, True, "journal"))
        self.assertEqual(Path(res["out"]), out.resolve())
        self.assertIn('<meta charset="utf-8">', page)
        if os.name != "nt":  # Windows has no POSIX modes; os.chmod sets only the read-only bit there.
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)

        csp = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', page)
        self.assertIsNotNone(csp)
        policy = csp.group(1)
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn("unsafe-inline", policy)
        self.assertNotIn("http", policy)
        # Each inline block is allowed by its own hash and nothing else.
        script = re.findall(r"<script>(.*?)</script>", page, re.S)
        style = re.findall(r"<style>(.*?)</style>", page, re.S)
        self.assertEqual((len(script), len(style)), (1, 1))
        for block, directive in ((script[0], "script-src"), (style[0], "style-src")):
            digest = base64.b64encode(hashlib.sha256(block.encode("utf-8")).digest()).decode("ascii")
            self.assertIn(f"{directive} 'sha256-{digest}'", policy)
        self.assertNotRegex(page, r"(?i)\b(src|href)\s*=\s*\"?https?:")

        # The body's markup is inert JSON inside the data block: no tag of it survives.
        self.assertNotIn("<script>window.__pwned", page)
        self.assertNotIn("<img src=x", page)
        self.assertIn("\\u003cscript\\u003ewindow.__pwned=1\\u003c/script\\u003e", page)
        data = re.search(r'<script type="application/json" id="am-data">(.*?)</script>', page, re.S).group(1)
        payload = json.loads(data)
        self.assertEqual(payload["source"], "journal")
        body_a = next(m for m in payload["messages"] if m["id"] == "mA")["body"]
        self.assertEqual(body_a.strip(), BODY_A)
        # The app inserts mail text through textContent only.
        self.assertNotIn("innerHTML", script[0])
        self.assertNotIn("insertAdjacentHTML", script[0])
        self.assertNotIn("document.write", script[0])

    def test_no_bodies_leaves_every_body_out(self) -> None:
        _, page, res = self.write("--no-bodies")
        self.assertFalse(res["bodies"])
        for text in ("pwned", "Please build", "lexer.py", "Hello from afar", "LGTM"):
            self.assertNotIn(text, page)
        self.assertIn("Build the parser", page)  # headers stay

    def test_filters_narrow_what_the_file_holds_and_the_default_path_is_in_the_working_directory(self) -> None:
        work = self.root / "work"
        work.mkdir()
        proc = self.run_amail("report", "html", "--thread", "alpha", cwd=work)
        written = list(work.glob("amail-report-*.html"))
        self.assertEqual(len(written), 1)
        self.assertIn(str(written[0].name), proc.stdout)
        payload = json.loads(re.search(r'id="am-data">(.*?)</script>', written[0].read_text(encoding="utf-8"), re.S).group(1))
        self.assertEqual([m["id"] for m in payload["messages"]], ["mA", "mB"])
        self.assertEqual(payload["filters"], {"thread": "alpha"})
        bad = self.run_amail("report", "html", "--out", str(self.root / "report.txt"), expect_ok=False)
        self.assertIn("--out names an .html file", bad.stderr)

    @unittest.skipUnless(
        os.environ.get("AMAIL_BROWSER_TESTS") == "1" or __import__("importlib.util").util.find_spec("playwright") is not None,
        "Playwright is not installed",
    )
    def test_the_page_renders_offline_without_errors_or_requests(self) -> None:
        from playwright.sync_api import expect, sync_playwright  # type: ignore

        out, _, _ = self.write()
        url = out.as_uri()
        errors: List[str] = []
        requests: List[str] = []
        dialogs: List[str] = []
        with sync_playwright() as pw:
            # AMAIL_CHROMIUM names a Chromium binary when Playwright's own build is not installed.
            browser = pw.chromium.launch(executable_path=os.environ.get("AMAIL_CHROMIUM") or None)
            try:
                page = browser.new_page()
                page.on("console", lambda msg: errors.append(msg.text) if msg.type in ("error", "warning") else None)
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.on("request", lambda req: requests.append(req.url))
                page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
                page.goto(url)
                page.wait_for_selector(".am-rows tr")
                self.assertEqual(page.locator(".am-rows tr").count(), 8)
                self.assertEqual(page.locator(".am-count").inner_text(), "8 of 8 messages")

                # The page's CSP refuses string eval, so waits go through locators, not wait_for_function.
                page.fill("input[type=search]", "lexer.py")
                expect(page.locator(".am-count")).to_have_text("1 of 8 messages")
                self.assertEqual(page.locator(".am-rows tr").count(), 1)

                page.click("text=Clear filters")
                page.click("#am-tab-threads")
                page.click(".am-tlist button:has-text('alpha')")
                self.assertEqual(page.locator("#am-trace .am-msg").count(), 2)
                self.assertIn("alpha", page.locator("#am-trace h3").inner_text())
                page.locator("#am-trace .am-msg").first.click()
                self.assertIn("window.__pwned=1", page.locator(".am-drawer pre").inner_text())
                self.assertEqual(page.locator(".am-drawer pre img").count(), 0)
                page.keyboard.press("Escape")

                page.click("#am-tab-graph")
                self.assertGreater(page.locator("#am-graph .am-node").count(), 0)
                page.click("#am-tab-stats")
                self.assertIn("8", page.locator("#am-tiles .am-tile b").first.inner_text())
                page.click("#am-tab-timeline")
                self.assertEqual(page.locator(".am-dot").count(), 8)
                self.assertIsNone(page.evaluate("window.__pwned"))
                shots = os.environ.get("AMAIL_REPORT_SHOTS")
                if shots:
                    for tab in ("messages", "threads", "graph", "stats", "timeline"):
                        page.click(f"#am-tab-{tab}")
                        page.screenshot(path=str(Path(shots) / f"report-{tab}.png"), full_page=True)
                    phone = browser.new_page(color_scheme="dark", viewport={"width": 390, "height": 844})
                    phone.goto(url)
                    for tab in ("threads", "stats"):
                        phone.click(f"#am-tab-{tab}")
                        phone.screenshot(path=str(Path(shots) / f"report-{tab}-phone-dark.png"), full_page=True)
                    phone.close()
            finally:
                browser.close()
        self.assertEqual(errors, [])
        self.assertEqual(dialogs, [])
        self.assertEqual(requests, [url])


class TestMcp(FixtureJournal):
    def test_amail_report_tool_round_trip(self) -> None:
        proc = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", env=dict(self.env, AMAIL_AGENT="cli.claude/a-mail"), bufsize=1,
        )
        next_id = [0]

        def rpc(method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
            assert proc.stdin is not None and proc.stdout is not None
            next_id[0] += 1
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": next_id[0], "method": method, "params": params or {}}) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())

        def call(args: Dict[str, Any]) -> Tuple[bool, Any]:
            result = rpc("tools/call", {"name": "amail_report", "arguments": args})["result"]
            text = result["content"][0]["text"]
            return bool(result.get("isError")), (text if result.get("isError") else json.loads(text))

        try:
            rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
            tools = {t["name"]: t for t in rpc("tools/list")["result"]["tools"]}
            self.assertIn("amail_report", tools)
            self.assertTrue(tools["amail_report"]["annotations"]["readOnlyHint"])
            self.assertEqual(tools["amail_report"]["inputSchema"]["properties"]["operation"]["enum"], ["search", "thread", "stats"])

            err, found = call({"operation": "search", "harness": "antigravity"})
            self.assertFalse(err)
            self.assertEqual([m["id"] for m in found["messages"]], ["mC", "mD"])
            self.assertNotIn("body", found["messages"][0])
            err, found = call({"operation": "search", "text": "pwned", "bodies": True, "limit": 5})
            self.assertEqual(found["messages"][0]["body"].strip(), BODY_A)
            err, trace = call({"operation": "thread", "thread": "alpha"})
            self.assertEqual([e["event"] for e in trace["timeline"]], ["sent", "picked_up", "sent", "archived"])
            err, s = call({"operation": "stats", "since": "2026-12-02"})
            self.assertEqual((s["messages"], s["undeliverable"], s["retracted"]), (4, 1, 1))
            err, msg = call({"operation": "graph"})
            self.assertTrue(err)
            self.assertIn("operation must be one of: search, thread, stats", msg)
        finally:
            assert proc.stdin is not None
            proc.stdin.close()
            proc.wait(timeout=10)
            for stream in (proc.stdout, proc.stderr):
                if stream:
                    stream.close()


if __name__ == "__main__":
    unittest.main()
