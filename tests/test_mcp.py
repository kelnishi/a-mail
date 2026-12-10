#!/usr/bin/env python3
"""End-to-end stdio JSON-RPC tests for the zero-dependency a-mail MCP server (`amail mcp`)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parent.parent
AMAIL_BIN = REPO_ROOT / "bin" / "amail"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _agy_mock import AGY_MOCK_PRELUDE  # noqa: E402


class TestAmailMCP(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.home = (Path(self._tmpdir.name) / ".a-mail").resolve()
        self.env = os.environ.copy()
        self.env["AMAIL_HOME"] = str(self.home)
        self.env["TMPDIR"] = "/tmp"

        # Initialize bus via CLI
        subprocess.run(
            [sys.executable, str(AMAIL_BIN), "init"],
            env=self.env,
            check=True,
            capture_output=True,
        )

        # Spawn persistent `amail mcp` stdio server
        self.proc = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=self.env,
            bufsize=1,
        )
        self._next_id = 1

    def tearDown(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        if self.proc.stdout and not self.proc.stdout.closed:
            self.proc.stdout.close()
        if self.proc.stderr and not self.proc.stderr.closed:
            self.proc.stderr.close()
        # An invocation's background worker can still hold its log open for a moment after it records
        # its result, and Windows refuses to delete an open file. Retry briefly before failing.
        # TemporaryDirectory.cleanup works only once, so the retries remove the folder themselves.
        try:
            self._tmpdir.cleanup()
        except OSError:
            for attempt in range(40):
                time.sleep(0.25)
                try:
                    shutil.rmtree(self._tmpdir.name)
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    if attempt == 39:
                        raise

    def rpc(self, method: str, params: Dict[str, Any] | None = None) -> Dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        req: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            req["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        raw_line = self.proc.stdout.readline()
        self.assertTrue(raw_line, "MCP server closed stdout unexpectedly")
        resp = json.loads(raw_line)
        self.assertEqual(resp.get("id"), req_id)
        return resp

    def notify(self, method: str, params: Dict[str, Any] | None = None) -> None:
        msg: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        resp = self.rpc("tools/call", {"name": name, "arguments": arguments})
        self.assertIn("result", resp, f"Expected result, got: {resp}")
        result = resp["result"]
        self.assertFalse(result.get("isError"), f"Tool {name} errored: {result}")
        return json.loads(result["content"][0]["text"])

    def test_server_reports_when_its_code_changes_on_disk(self) -> None:
        copy_bin = Path(self._tmpdir.name) / "bin"
        copy_bin.mkdir()
        for name in ("amail", "amail_mcp.py", "amail_journal.py"):
            shutil.copy2(AMAIL_BIN.parent / name, copy_bin / name)
        env = dict(self.env, AMAIL_AGENT="cli.claude/a-mail")
        proc = subprocess.Popen(
            [sys.executable, str(copy_bin / "amail"), "mcp"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", env=env, bufsize=1,
        )
        try:
            def whoami(req_id: int) -> Dict[str, Any]:
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": "tools/call",
                                             "params": {"name": "amail_whoami", "arguments": {}}}) + "\n")
                proc.stdin.flush()
                return json.loads(json.loads(proc.stdout.readline())["result"]["content"][0]["text"])

            self.assertNotIn("server_stale", whoami(1))
            later = time.time() + 60
            os.utime(copy_bin / "amail", (later, later))
            self.assertIn("restart the a-mail MCP server", whoami(2)["server_stale"])
        finally:
            assert proc.stdin is not None
            proc.stdin.close()
            proc.wait(timeout=5)
            for stream in (proc.stdout, proc.stderr):
                if stream:
                    stream.close()

    def test_mcp_whoami_reports_the_bus_protocol_and_send_writes_it(self) -> None:
        who = self.call_tool("amail_whoami", {"provider": "claude", "ui": "cli"})
        self.assertEqual(who["protocol"], 1)
        sent = self.call_tool(
            "amail_send", {"from": "cli.claude/a-mail", "to": "codex", "subject": "Hi", "body": "x"}
        )
        head = Path(sent["path"]).read_text(encoding="utf-8").split("---\n", 2)[1].splitlines()
        self.assertEqual(head[0], "protocol: 1")

    def test_mcp_sessions_lists_what_whoami_recorded_and_a_stated_agent_or_sender_is_not(self) -> None:
        self.assertEqual(self.call_tool("amail_sessions", {})["sessions"], [])
        who = self.call_tool("amail_whoami", {"provider": "claude", "ui": "cli", "cwd": self.home.parent.as_posix()})
        rows = self.call_tool("amail_sessions", {})["sessions"]
        self.assertEqual([r["address"] for r in rows], [who["address"]])
        self.assertEqual(rows[0]["first_seen"], rows[0]["last_seen"])
        self.assertEqual(self.call_tool("amail_sessions", {"since": 1})["sessions"], rows)

        table = self.home / "state" / "sessions.json"
        entries = json.loads(table.read_text(encoding="utf-8"))["sessions"]
        recent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))
        old = {"version": 1, "sessions": {k: dict(v, last_seen=recent, first_seen=recent) for k, v in entries.items()}}
        table.write_text(json.dumps(old), encoding="utf-8")
        self.call_tool("amail_check", {"agent": who["address"]})
        self.assertEqual(json.loads(table.read_text(encoding="utf-8"))["sessions"][who["address"]]["last_seen"], recent)
        # A stated sender is not refreshed: only the address the server derives is.
        self.call_tool("amail_send", {"from": who["address"], "to": "codex", "subject": "Hi", "body": "x"})
        self.assertEqual(json.loads(table.read_text(encoding="utf-8"))["sessions"][who["address"]]["last_seen"], recent)
        self.call_tool("amail_whoami", {"provider": "claude", "ui": "cli", "cwd": self.home.parent.as_posix()})
        self.assertGreater(
            json.loads(table.read_text(encoding="utf-8"))["sessions"][who["address"]]["last_seen"], recent
        )

        for since in (-1, float("nan"), float("inf")):
            bad = self.rpc("tools/call", {"name": "amail_sessions", "arguments": {"since": since}})
            self.assertTrue(bad["result"].get("isError"), since)
        self.assertEqual(
            [r["address"] for r in self.call_tool("amail_sessions", {"since": 1000000})["sessions"]], [who["address"]]
        )
        listed = {t["name"]: t for t in self.rpc("tools/list")["result"]["tools"]}
        self.assertTrue(listed["amail_sessions"]["annotations"]["readOnlyHint"])
        self.assertFalse(listed["amail_whoami"]["annotations"]["readOnlyHint"])

    def test_mcp_check_and_reply_refresh_the_sessions_own_address(self) -> None:
        env = dict(self.env, AMAIL_AGENT="cli.claude/demo")
        table = self.home / "state" / "sessions.json"
        recent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))

        def call(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
            done = subprocess.run(
                [sys.executable, str(AMAIL_BIN), "mcp"],
                input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}}) + "\n",
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=30,
            )
            return json.loads(json.loads(done.stdout.splitlines()[0])["result"]["content"][0]["text"])

        def seed() -> None:
            table.write_text(json.dumps({"version": 1, "sessions": {"cli.claude/demo": {
                "agent": "cli.claude", "scope": "demo", "first_seen": recent, "last_seen": recent}}}), encoding="utf-8")

        def last_seen() -> str:
            return json.loads(table.read_text(encoding="utf-8"))["sessions"]["cli.claude/demo"]["last_seen"]

        seed()
        call("amail_check", {})
        self.assertGreater(last_seen(), recent)
        asked = call("amail_send", {"from": "cli.codex/demo", "to": "claude/demo", "subject": "Q", "body": "Q?"})
        seed()
        call("amail_reply", {"target": asked["id"], "body": "A."})
        self.assertGreater(last_seen(), recent)
        seed()
        call("amail_send", {"to": "codex/demo", "subject": "Hi", "body": "x"})
        self.assertGreater(last_seen(), recent)

    def test_mcp_review_round_of_the_protocol_spec(self) -> None:
        """whoami reports the accepted protocols; "" reads as an omitted argument; extend refuses a stated
        minter; post refuses a newer protocol with rejected:; close, reject and move refuse archived mail;
        the tools that act as the session take cwd."""
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "claude-code"}})
        who = self.call_tool("amail_whoami", {"provider": "claude", "ui": "cli"})
        self.assertEqual((who["protocol"], who["protocols"]), (1, [1]))

        sent = self.call_tool("amail_send", {"from": "cli.claude/a-mail", "to": "codex", "subject": "Hi", "body": "x",
                                             "request_id": "", "thread_name": "", "rsvp": ""})
        self.assertNotIn("request_id", sent)

        repo = (Path(self._tmpdir.name) / "alpha").resolve()
        (repo / ".git").mkdir(parents=True)
        minted = self.call_tool("amail_endorse", {"action": "mint", "cwd": str(repo), "for": "codex", "words": "w",
                                                  "tickets": 1, "expires": "1h"})
        named = self.rpc("tools/call", {"name": "amail_endorse", "arguments": {
            "action": "extend", "cwd": str(repo), "endorsement": minted["id"], "expires": "2h",
            "minter": "cli.codex/a-mail"}})
        self.assertTrue(named["result"].get("isError"), named)
        self.assertIn("'minter' only filters", named["result"]["content"][0]["text"])

        att = Path(self._tmpdir.name) / "brief.md"
        att.write_bytes(b"# Brief\n")
        newer = self.rpc("tools/call", {"name": "amail_post", "arguments": {
            "via": "gmail", "params": {"subject": "claude Newer", "message_id": "m-9"},
            "body": "---\nprotocol: 2\nfrom: chat.claude@cloud\nto: claude\nattachment: brief.md\nrelay_skill: 1\n---\nB\n",
            "attachments": [{"name": "brief.md", "path": str(att)}]}})
        text = newer["result"]["content"][0]["text"]
        self.assertTrue(text.startswith("rejected: "), text)
        self.assertIn("bus protocol 2", text)

        # An empty body is a message without one; an empty or blank rejection reason is refused.
        bare = self.call_tool("amail_send", {"from": "cli.claude/a-mail", "to": "codex", "subject": "Bare", "body": ""})
        for blank in ("", "   "):
            res = self.rpc("tools/call", {"name": "amail_reject", "arguments": {"target": bare["id"], "reason": blank}})
            self.assertTrue(res["result"].get("isError"), res)
            self.assertIn("A rejection needs a reason", res["result"]["content"][0]["text"])
        self.assertTrue(Path(bare["path"]).exists())

        self.call_tool("amail_close", {"target": sent["id"], "cwd": str(repo)})
        for tool, args in (("amail_close", {"target": sent["id"]}),
                           ("amail_reject", {"target": sent["id"], "reason": "late"}),
                           ("amail_move", {"id": sent["id"], "destination": "archive"})):
            res = self.rpc("tools/call", {"name": tool, "arguments": args})
            self.assertTrue(res["result"].get("isError"), (tool, res))
            self.assertIn(f"Message {sent['id']} is already archived (status=completed, by ", res["result"]["content"][0]["text"])

        listed = {tool["name"]: tool for tool in self.rpc("tools/list", {})["result"]["tools"]}
        for tool in ("amail_move", "amail_close", "amail_reject"):
            self.assertIn("cwd", listed[tool]["inputSchema"]["properties"], tool)

    def test_mcp_full_lifecycle_and_round_trip(self) -> None:
        # 1. Initialize + initialized notification + ping
        init = self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            },
        )
        self.assertEqual(init["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init["result"]["serverInfo"]["name"], "a-mail")
        self.notify("notifications/initialized")
        self.assertEqual(self.rpc("ping")["result"], {})

        # 2. Discover tools
        tools_resp = self.rpc("tools/list")
        tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
        self.assertTrue(
            {
                "amail_check",
                "amail_list",
                "amail_read",
                "amail_send",
                "amail_invoke",
                "amail_reply",
                "amail_close",
                "amail_retract",
                "amail_move",
                "amail_reject",
                "amail_agents",
                "amail_sessions",
            }.issubset(tool_names)
        )

        # 3. List agents
        agents = self.call_tool("amail_agents", {})
        agent_ids = {a["agent"] for a in agents["agents"]}
        self.assertTrue({"antigravity", "claude", "codex"}.issubset(agent_ids))

        # 4. Send scoped message with Coda via MCP
        sent = self.call_tool(
            "amail_send",
            {
                "from": "antigravity",
                "to": "claude/my-repo",
                "thread_name": "mcp-smoke",
                "subject": "MCP substrate test",
                "body": "## Objective\nVerify MCP stdio tools.\n",
                "model": "Gemini 4 Neon (High)",
                "tokens_in": 1000,
                "tokens_out": 250,
                "quotas": ["5h window: 5% used"],
            },
        )
        self.assertEqual(sent["to"], "claude/my-repo")
        self.assertEqual(sent["thread_name"], "mcp-smoke")
        self.assertEqual(sent["tokens_total"], 1250)
        self.assertTrue(sent["coda_appended"])

        # 5. Check scoped inbox via MCP: claude/other-repo sees 0, claude/my-repo sees 1
        other_check = self.call_tool("amail_check", {"agent": "claude/other-repo"})
        self.assertEqual(other_check["total_unread"], 0)

        repo_check = self.call_tool("amail_check", {"agent": "claude/my-repo"})
        self.assertEqual(repo_check["total_unread"], 1)
        msg_item = repo_check["shown"][0]
        self.assertEqual(msg_item["frontmatter"]["id"], sent["id"])
        self.assertRegex(msg_item["untrusted_body"], r"--- BEGIN UNTRUSTED A-MAIL BODY \[[0-9a-f]{6}\] ---")
        self.assertRegex(msg_item["untrusted_body"], r"--- END UNTRUSTED A-MAIL BODY \[[0-9a-f]{6}\] ---")
        self.assertIn("input `1,000` · output `250` · total `1,250`", msg_item["untrusted_body"])

        # 6. Reply + auto-archive in 1 MCP call
        rep = self.call_tool(
            "amail_reply",
            {
                "target": "mcp-smoke",
                "from": "claude/my-repo",
                "body": "## Summary\nMCP works cleanly!\n",
                "model": "Claude Test",
            },
        )
        self.assertEqual(rep["reply"]["to"], "antigravity")
        self.assertEqual(rep["reply"]["thread_name"], "mcp-smoke")
        self.assertEqual(rep["reply"]["subject"], "Re: MCP substrate test")
        self.assertEqual(rep["archived"]["id"], sent["id"])
        self.assertEqual(rep["archived"]["status"], "completed")

        # 7. Reject test on antigravity's reply
        rej = self.call_tool(
            "amail_reject",
            {"target": rep["reply"]["id"], "reason": "Test cleanup"},
        )
        self.assertEqual(rej["status"], "rejected")

        # 8. Domain error returns isError=True without crashing the persistent server
        err_resp = self.rpc(
            "tools/call",
            {"name": "amail_read", "arguments": {"id": "nonexistent_id", "all": True}},
        )
        self.assertTrue(err_resp["result"]["isError"])
        self.assertIn("Message not found", err_resp["result"]["content"][0]["text"])
        # Server is still alive and responds to ping
        self.assertEqual(self.rpc("ping")["result"], {})

    def test_mcp_auto_self_identification_from_client_and_git_repo(self) -> None:
        # Create a fake git repo 'sample-app' and launch a fresh MCP server with cwd inside it
        repo_dir = (Path(self._tmpdir.name) / "sample-app").resolve()
        (repo_dir / ".git").mkdir(parents=True)
        sub_dir = repo_dir / "src" / "gateway"
        sub_dir.mkdir(parents=True)

        env = {
            k: v
            for k, v in self.env.items()
            if not any(
                k.startswith(pfx)
                for pfx in (
                    "AMAIL_AGENT",
                    "AMAIL_DEFAULT_AGENT",
                    "AMAIL_SCOPE",
                    "T3CODE_",
                    "T3_CODE_",
                    "CONDUCTOR_",
                    "CURSOR_",
                    "WINDSURF_",
                    "CODEIUM_",
                    "OPENCODE",
                    "ANTIGRAVITY_",
                    "AGY_",
                    "CLAUDE",
                    "CODEX_",
                    "GEMINI_CLI",
                )
            )
        }
        # Soft AMAIL_DEFAULT_AGENT from an imported config must NOT override MCP clientInfo!
        env["AMAIL_DEFAULT_AGENT"] = "antigravity"
        env["AMAIL_NO_PROC_DETECT"] = "1"
        proc = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=str(sub_dir),
            env=env,
            bufsize=1,
        )
        try:
            def rpc_local(req_id: int, method: str, params: Dict[str, Any] | None = None) -> Dict[str, Any]:
                req: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
                if params is not None:
                    req["params"] = params
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(json.dumps(req) + "\n")
                proc.stdin.flush()
                return json.loads(proc.stdout.readline())

            def call_local(req_id: int, tool: str, args: Dict[str, Any]) -> Dict[str, Any]:
                r = rpc_local(req_id, "tools/call", {"name": tool, "arguments": args})
                self.assertFalse(r["result"].get("isError"), f"{tool} failed: {r}")
                return json.loads(r["result"]["content"][0]["text"])

            # Initialize as Claude Code without AMAIL_AGENT env var
            rpc_local(
                1,
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "claude-code", "version": "2.0"},
                },
            )

            # amail_whoami should auto-identify as 'cli.claude/sample-app' from clientInfo + .git root!
            who = call_local(2, "amail_whoami", {})
            self.assertEqual(who["address"], "cli.claude/sample-app")
            self.assertEqual(who["agent"], "cli.claude")
            self.assertEqual(who["ui"], "cli")
            self.assertEqual(who["harness"], "claude")
            self.assertEqual(who["scope"], "sample-app")
            self.assertIn("clientInfo:claude-code", who["sources"]["agent"])
            self.assertTrue(str(who["sources"]["scope"]).startswith("git_root:"))

            # amail_send omitting 'from' auto-fills 'cli.claude/sample-app'
            sent = call_local(
                3,
                "amail_send",
                {
                    "to": "cli.claude/sample-app",
                    "thread_name": "self-id-check",
                    "subject": "Self-identified send",
                    "body": "Sent without passing from.",
                },
            )
            self.assertEqual(sent["from"], "cli.claude/sample-app")

            # amail_check omitting 'agent' auto-checks 'cli.claude/sample-app'
            chk = call_local(4, "amail_check", {})
            self.assertEqual(chk["agent"], "cli.claude/sample-app")
            self.assertEqual(chk["total_unread"], 1)

            # amail_reply omitting 'from' auto-fills 'cli.claude/sample-app'
            rep = call_local(
                5,
                "amail_reply",
                {
                    "target": "self-id-check",
                    "body": "Replied without passing from.",
                },
            )
            self.assertEqual(rep["reply"]["from"], "cli.claude/sample-app")
            self.assertEqual(rep["reply"]["to"], "cli.claude/sample-app")
        finally:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            proc.wait(timeout=5)
            if proc.stdout and not proc.stdout.closed:
                proc.stdout.close()
            if proc.stderr and not proc.stderr.closed:
                proc.stderr.close()

        # Spawn as Claude Desktop (clientInfo 'claude-ai') -> 'desktop.claude/sample-app'
        desk_proc = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=str(sub_dir),
            env=env,
            bufsize=1,
        )
        try:
            def rpc_desk(req_id: int, method: str, params: Dict[str, Any] | None = None) -> Dict[str, Any]:
                req: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
                if params is not None:
                    req["params"] = params
                assert desk_proc.stdin is not None and desk_proc.stdout is not None
                desk_proc.stdin.write(json.dumps(req) + "\n")
                desk_proc.stdin.flush()
                return json.loads(desk_proc.stdout.readline())

            rpc_desk(
                1,
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "claude-ai", "version": "1.0"},
                },
            )
            d_who = json.loads(
                rpc_desk(2, "tools/call", {"name": "amail_whoami", "arguments": {}})["result"]["content"][0]["text"]
            )
            self.assertEqual(d_who["address"], "desktop.claude/sample-app")
            self.assertEqual(d_who["ui"], "desktop")
            self.assertEqual(d_who["harness"], "claude")
        finally:
            if desk_proc.stdin and not desk_proc.stdin.closed:
                desk_proc.stdin.close()
            desk_proc.wait(timeout=5)
            if desk_proc.stdout and not desk_proc.stdout.closed:
                desk_proc.stdout.close()
            if desk_proc.stderr and not desk_proc.stderr.closed:
                desk_proc.stderr.close()

        # Now spawn inside simulated T3 Code env + MCP clientInfo 'claude-code' -> 't3.claude/sample-app'
        t3_env = dict(env)
        t3_env["T3CODE_PROJECT_ROOT"] = str(repo_dir)
        t3_env["T3CODE_THREAD_ID"] = "b8b7391a-6c4b-44f4-8ad1-8cd61571d72f"
        t3_proc = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=str(sub_dir),
            env=t3_env,
            bufsize=1,
        )
        try:
            def rpc_t3(req_id: int, method: str, params: Dict[str, Any] | None = None) -> Dict[str, Any]:
                req: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
                if params is not None:
                    req["params"] = params
                assert t3_proc.stdin is not None and t3_proc.stdout is not None
                t3_proc.stdin.write(json.dumps(req) + "\n")
                t3_proc.stdin.flush()
                return json.loads(t3_proc.stdout.readline())

            rpc_t3(
                1,
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "claude-code", "version": "2.0"},
                },
            )
            r_who = rpc_t3(2, "tools/call", {"name": "amail_whoami", "arguments": {}})
            t3_who = json.loads(r_who["result"]["content"][0]["text"])
            self.assertEqual(t3_who["address"], "t3.claude/sample-app")
            self.assertEqual(t3_who["ui"], "t3")
            self.assertEqual(t3_who["harness"], "claude")

            # MCP amail_send auto-expands omitted /<scope> on 'to' using sender's /sample-app
            r_send = rpc_t3(
                3,
                "tools/call",
                {
                    "name": "amail_send",
                    "arguments": {
                        "to": "t3.antigravity",
                        "thread_name": "mcp-auto-scope",
                        "subject": "Auto scope",
                        "body": "Hello sibling harness.",
                    },
                },
            )
            t3_sent = json.loads(r_send["result"]["content"][0]["text"])
            self.assertEqual(t3_sent["from"], "t3.claude/sample-app")
            self.assertEqual(t3_sent["to"], "t3.antigravity/sample-app")

            # MCP amail_send also expands model aliases like 'Opus' -> 'claude/sample-app' + requested_model='Opus'
            r_opus = rpc_t3(
                4,
                "tools/call",
                {
                    "name": "amail_send",
                    "arguments": {
                        "to": "Opus",
                        "thread_name": "mcp-opus-alias",
                        "subject": "Review via alias",
                        "body": "Please review.",
                    },
                },
            )
            opus_sent = json.loads(r_opus["result"]["content"][0]["text"])
            self.assertEqual(opus_sent["to"], "claude/sample-app")
            self.assertEqual(opus_sent["requested_model"], "Opus")

            # With default receive_unqualified_ui=true, t3.claude sees 'claude/sample-app' directly
            # (while hiding 'cli.claude/sample-app'!)
            r_chk_def = rpc_t3(5, "tools/call", {"name": "amail_check", "arguments": {}})
            t3_chk_def = json.loads(r_chk_def["result"]["content"][0]["text"])
            self.assertEqual(t3_chk_def["agent"], "t3.claude/sample-app")
            self.assertEqual([m["frontmatter"]["thread_name"] for m in t3_chk_def["shown"]], ["mcp-opus-alias"])
            self.assertEqual(t3_chk_def["also_unread"], [])

            # With receive_unqualified_ui=false, t3.claude stays strict (0 unread) and surfaces also_unread hint
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "config", "set", "routing.receive_unqualified_ui", "false"],
                env=t3_env,
                check=True,
                capture_output=True,
                text=True,
            )
            r_chk = rpc_t3(6, "tools/call", {"name": "amail_check", "arguments": {}})
            t3_chk = json.loads(r_chk["result"]["content"][0]["text"])
            self.assertEqual(t3_chk["total_unread"], 0)
            self.assertEqual(len(t3_chk["also_unread"]), 1)
            self.assertEqual(t3_chk["also_unread"][0]["agent"], "claude/sample-app")
            self.assertEqual(t3_chk["also_unread"][0]["count"], 1)
            self.assertIn("mcp-opus-alias", t3_chk["also_unread"][0]["threads"])

            # Enabling routing.inherit_ui=true makes MCP amail_send inherit 't3.' on bare recipients,
            # while any_ui=true keeps it UI-unqualified
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "config", "set", "routing.inherit_ui", "true"],
                env=t3_env,
                check=True,
                capture_output=True,
                text=True,
            )
            r_inh = rpc_t3(
                7,
                "tools/call",
                {
                    "name": "amail_send",
                    "arguments": {
                        "to": "Neon",
                        "subject": "Inherited UI via MCP",
                        "body": "Hello T3 Neon.",
                    },
                },
            )
            inh_sent = json.loads(r_inh["result"]["content"][0]["text"])
            self.assertEqual(inh_sent["to"], "t3.antigravity/sample-app")
            self.assertEqual(inh_sent["requested_model"], "Gemini Neon")

            r_any = rpc_t3(
                8,
                "tools/call",
                {
                    "name": "amail_send",
                    "arguments": {
                        "to": "antigravity",
                        "any_ui": True,
                        "subject": "Any-UI override via MCP",
                        "body": "Hello any antigravity.",
                    },
                },
            )
            any_sent = json.loads(r_any["result"]["content"][0]["text"])
            self.assertEqual(any_sent["to"], "antigravity/sample-app")
        finally:
            if t3_proc.stdin and not t3_proc.stdin.closed:
                t3_proc.stdin.close()
            t3_proc.wait(timeout=5)
            if t3_proc.stdout and not t3_proc.stdout.closed:
                t3_proc.stdout.close()
            if t3_proc.stderr and not t3_proc.stderr.closed:
                t3_proc.stderr.close()

    def test_mcp_group_c_via_outbox_and_undeliverable(self) -> None:
        self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            },
        )
        # Configure local node and deliver an inbound message with --via via CLI
        subprocess.run(
            [sys.executable, str(AMAIL_BIN), "node", "set", "gpu-box"],
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        )
        raw_mail = (
            "---\n"
            'id: "amail_20261201_131000_mc01"\n'
            'thread_id: "thr_mcpc01"\n'
            'thread_name: "mcp-via"\n'
            'from: "codex@macbook"\n'
            'to: "claude@gpu-box"\n'
            'subject: "MCP origin check"\n'
            "---\n\nCheck origin.\n"
        )
        subprocess.run(
            [sys.executable, str(AMAIL_BIN), "receive", "--file", "-", "--via", "gateway:macbook"],
            input=raw_mail,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        )
        # MCP read and check surface via
        read_res = self.call_tool("amail_read", {"id": "mcp-via", "all": True})
        self.assertEqual(read_res["via"], "gateway:macbook")
        chk_res = self.call_tool("amail_check", {"agent": "claude"})
        self.assertEqual(chk_res["shown"][0]["via"], "gateway:macbook")

        # Outbox send -> list outbox -> move undeliverable -> sender check surfaces once
        out_res = self.call_tool(
            "amail_send",
            {
                "from": "antigravity",
                "to": "claude@remote-box",
                "thread_name": "mcp-dead-letter",
                "subject": "Remote MCP send",
                "body": "Hello remote.",
            },
        )
        outbox = self.call_tool("amail_list", {"state": "outbox", "all": True})
        self.assertEqual(outbox["count"], 1)
        self.assertEqual(outbox["messages"][0]["target_node"], "remote-box")
        self.assertGreater(outbox["messages"][0]["size"], 0)

        mv = self.call_tool(
            "amail_move",
            {
                "id": out_res["id"],
                "destination": "archive",
                "status": "undeliverable",
                "reason": "no route to host",
            },
        )
        self.assertEqual(mv["status"], "undeliverable")

        u_chk1 = self.call_tool("amail_check", {"agent": "antigravity"})
        self.assertEqual(len(u_chk1["undeliverable"]), 1)
        self.assertEqual(u_chk1["undeliverable"][0]["reason"], "no route to host")
        u_chk2 = self.call_tool("amail_check", {"agent": "antigravity"})
        self.assertEqual(u_chk2["undeliverable"], [])

        # The requested model travels in the header: amail_send throws for unresolvable recipients
        # (a <harness>.<model> address, an unexpanded harness alias, a bare UI, an unknown harness)
        # instead of delivering into an inbox no session reads.
        for bad_to, needle in (
            ("claude.fable-5-2/a-mail", "requested_model"),
            ("claude.opus", "requested_model='opus'"),
            ("agy.opus", "known harness"),
            ("t3", "known harness"),
            ("nosuchharness", "known harness"),
        ):
            resp = self.rpc(
                "tools/call",
                {
                    "name": "amail_send",
                    "arguments": {
                        "from": "antigravity",
                        "to": bad_to,
                        "thread_name": "mcp-bad-to",
                        "subject": "Unresolvable",
                        "body": "Should not deliver.",
                    },
                },
            )
            self.assertTrue(resp["result"].get("isError"), f"{bad_to!r} should throw: {resp}")
            self.assertIn(needle, resp["result"]["content"][0]["text"])
        inbox_dirs = {d.name for d in (self.home / "inbox").iterdir() if d.is_dir()}
        self.assertFalse(inbox_dirs & {"agy", "t3", "nosuchharness"}, inbox_dirs)

        # Chat sessions on @cloud cannot receive mail.
        resp = self.rpc(
            "tools/call",
            {
                "name": "amail_send",
                "arguments": {
                    "from": "antigravity",
                    "to": "chat.claude@cloud",
                    "thread_name": "mcp-cloud",
                    "subject": "To a chat",
                    "body": "Should not deliver.",
                },
            },
        )
        self.assertTrue(resp["result"].get("isError"), f"@cloud should throw: {resp}")
        self.assertIn("@cloud", resp["result"]["content"][0]["text"])
        self.assertFalse((self.home / "outbox" / "cloud").exists())

        # The header form is accepted: harness address plus requested_model
        ok = self.call_tool(
            "amail_send",
            {
                "from": "antigravity",
                "to": "claude/a-mail",
                "requested_model": "fable-5-2",
                "thread_name": "mcp-fable",
                "subject": "For Fable",
                "body": "Model in header.",
            },
        )
        self.assertEqual(ok["to"], "claude/a-mail")
        read_fable = self.call_tool("amail_read", {"id": "mcp-fable", "all": True})
        self.assertEqual(read_fable["frontmatter"]["requested_model"], "fable-5-2")

        # Replying via MCP amail_reply without explicit 'to' to a legacy '<harness>.<model>' local sender
        # normalizes to the harness and carries the model in requested_model instead of throwing.
        subprocess.run(
            [
                sys.executable,
                str(AMAIL_BIN),
                "send",
                "--from",
                "claude.fable-5-2/a-mail",
                "--to",
                "antigravity/a-mail",
                "--thread-name",
                "legacy-sender-parent",
                "--subject",
                "From legacy local sender",
                "--body",
                "Please reply.",
            ],
            env=self.env,
            check=True,
            capture_output=True,
        )
        rep_legacy = self.call_tool(
            "amail_reply",
            {
                "target": "legacy-sender-parent",
                "from": "antigravity/a-mail",
                "body": "Replying cleanly.",
            },
        )
        self.assertEqual(rep_legacy["reply"]["to"], "claude/a-mail")
        self.assertEqual(rep_legacy["reply"]["requested_model"], "fable-5-2")

        # Explicit invalid 'to' on amail_reply still throws, and explicit requested_model is supported
        bad_rep = self.rpc(
            "tools/call",
            {
                "name": "amail_reply",
                "arguments": {
                    "target": "mcp-fable",
                    "from": "claude/a-mail",
                    "to": "claude.opus/a-mail",
                    "body": "Should reject.",
                },
            },
        )
        self.assertTrue(bad_rep["result"].get("isError"), f"expected error on bad reply to: {bad_rep}")
        self.assertIn("requested_model", bad_rep["result"]["content"][0]["text"])

        # rsvp header + amail_close without replying
        fyi_msg = self.call_tool(
            "amail_send",
            {
                "from": "antigravity/a-mail",
                "to": "claude/a-mail",
                "thread_name": "mcp-close-test",
                "subject": "Put sandwich in basket",
                "rsvp": "no",
                "body": "Close thread once done.",
            },
        )
        self.assertEqual(fyi_msg["rsvp"], "no")
        closed = self.call_tool(
            "amail_close",
            {
                "target": "mcp-close-test",
                "note": "In the basket",
            },
        )
        self.assertEqual(closed["status"], "completed")
        self.assertEqual(closed["close_note"], "In the basket")
        closed_read = self.call_tool("amail_read", {"id": fyi_msg["id"], "all": True})
        self.assertEqual(closed_read["frontmatter"]["rsvp"], "no")
        self.assertEqual(closed_read["frontmatter"]["close_note"], "In the basket")

        # Re-closing an already-archived message throws via MCP
        reclose_resp = self.rpc(
            "tools/call",
            {
                "name": "amail_close",
                "arguments": {"target": fyi_msg["id"], "status": "rejected", "note": "oops"},
            },
        )
        self.assertTrue(reclose_resp["result"].get("isError"))
        self.assertIn("already archived", reclose_resp["result"]["content"][0]["text"])

        # JSON boolean rsvp is accepted on amail_send/amail_reply, whitespace note is stripped on amail_close,
        # and amail_list returns normalized rsvp
        bool_msg = self.call_tool(
            "amail_send",
            {
                "from": "antigravity/a-mail",
                "to": "claude/a-mail",
                "thread_name": "mcp-bool-rsvp",
                "subject": "Boolean RSVP test",
                "rsvp": True,
                "body": "Body.",
            },
        )
        self.assertEqual(bool_msg["rsvp"], "yes")
        listed_mcp = self.call_tool("amail_list", {"agent": "claude/a-mail"})
        listed_by_id = {m["id"]: m for m in listed_mcp["messages"]}
        self.assertEqual(listed_by_id[bool_msg["id"]]["rsvp"], "yes")

        ws_close = self.call_tool(
            "amail_close",
            {"target": bool_msg["id"], "note": "   "},
        )
        self.assertNotIn("close_note", ws_close)

        # MCP amail_retract refuses when called by receiver, succeeds for sender, and refuses once archived
        ret_msg = self.call_tool(
            "amail_send",
            {
                "from": "antigravity/a-mail",
                "to": "claude/a-mail",
                "thread_name": "mcp-retract-test",
                "subject": "Oops, retract me",
                "body": "Cancel this.",
            },
        )
        ret_wrong = self.rpc(
            "tools/call",
            {
                "name": "amail_retract",
                "arguments": {"target": "mcp-retract-test", "from": "claude/a-mail"},
            },
        )
        self.assertTrue(ret_wrong["result"].get("isError"))
        self.assertIn("does not match sender", ret_wrong["result"]["content"][0]["text"])

        retracted = self.call_tool(
            "amail_retract",
            {"target": "mcp-retract-test", "from": "antigravity/a-mail", "reason": "  Changed mind  "},
        )
        self.assertEqual(retracted["status"], "retracted")
        self.assertEqual(retracted["retraction_reason"], "Changed mind")
        ret_again = self.rpc(
            "tools/call",
            {
                "name": "amail_retract",
                "arguments": {"target": ret_msg["id"], "from": "antigravity/a-mail"},
            },
        )
        self.assertTrue(ret_again["result"].get("isError"))
        self.assertIn("already archived", ret_again["result"]["content"][0]["text"])

    def _write_mock_cli(self, name: str, py_body: str) -> Path:
        bin_dir = Path(self._tmpdir.name) / "mock_bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        py_path = bin_dir / f"{name}.py"
        py_path.write_text(py_body, encoding="utf-8")
        if os.name == "nt":
            cmd_path = bin_dir / f"{name}.cmd"
            cmd_path.write_text(
                f'@echo off\r\n"{sys.executable}" "{py_path}" %*\r\n',
                encoding="utf-8",
            )
            return cmd_path
        sh_path = bin_dir / name
        sh_path.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{py_path}" "$@"\n',
            encoding="utf-8",
        )
        os.chmod(sh_path, 0o755)
        return sh_path

    def test_mcp_subagent_invoke_policy_and_round_trip(self) -> None:
        self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "claude-code", "version": "2.0"},
            },
        )
        self.notify("notifications/initialized")

        # 1. MCP amail_send(to="Neon", invoke=True) refuses while subagent.enabled=false
        disabled_err = self.rpc(
            "tools/call",
            {
                "name": "amail_send",
                "arguments": {
                    "from": "cli.claude/my-repo",
                    "to": "Neon",
                    "subject": "Opt-in required",
                    "body": "Must fail until enabled.",
                    "invoke": True,
                },
            },
        )
        self.assertTrue(disabled_err["result"].get("isError"))
        self.assertIn("subagent.enabled", disabled_err["result"]["content"][0]["text"])
        self.assertEqual(list((self.home / "inbox" / "antigravity").glob("*.md")), [])

        # 2. Enable opt-in with mock CLIs for agy, claude, codex
        mock_agy = self._write_mock_cli(
            "agy_mcp",
            AGY_MOCK_PRELUDE
            + """
brief = read_brief()
if not brief.strip():
    emit({"status": "SUCCESS", "response": "No delegated task content was received."})
emit({
    "conversation_id": "conv-mcp-789",
    "status": "SUCCESS",
    "response": "MCP headless agy reply.",
    "duration_seconds": 1.2,
    "num_turns": 1,
    "usage": {"input_tokens": 300, "output_tokens": 45, "total_tokens": 345},
})
""",
        )
        mock_claude = self._write_mock_cli(
            "claude_mcp",
            """import json, sys
_ = sys.stdin.read()
print(json.dumps({
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "duration_ms": 900,
    "num_turns": 1,
    "result": "MCP headless claude reply.",
    "session_id": "sess-mcp-101",
    "total_cost_usd": 0.0085,
    "usage": {"input_tokens": 200, "output_tokens": 40},
}))
""",
        )
        mock_codex = self._write_mock_cli(
            "codex_mcp",
            """import json, sys
_ = sys.stdin.read()
print(json.dumps({"type": "thread.started", "thread_id": "thr-mcp-202"}))
print(json.dumps({"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": "MCP headless codex reply."}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 150, "output_tokens": 30}}))
""",
        )
        for key, val in (
            ("subagent.enabled", "true"),
            ("subagent.allow_antigravity", "true"),
            ("subagent.allow_claude", "true"),
            ("subagent.allow_codex", "true"),
            ("subagent.agy_bin", str(mock_agy)),
            ("subagent.claude_bin", str(mock_claude)),
            ("subagent.codex_bin", str(mock_codex)),
        ):
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "config", "set", key, val],
                env=self.env,
                check=True,
                capture_output=True,
            )

        # 3. Round-trip via MCP amail_send(invoke=True) for all 3 harnesses
        sent_agy = self.call_tool(
            "amail_send",
            {
                "from": "cli.claude/my-repo",
                "to": "Neon",
                "thread_name": "mcp-subagent-agy",
                "subject": "Review via MCP agy",
                "body": "Inspect module.\nLine 2 & %OS%",
                "invoke": True,
                "mode": "wait",
                "timeout_ms": 45000,
            },
        )
        self.assertEqual(sent_agy["invocation"]["harness"], "antigravity")
        self.assertEqual(sent_agy["invocation"]["status"], "succeeded")
        self.assertEqual(sent_agy["invocation"]["mode"], "background")
        # `mode` is how the process runs; `call_mode` is what this call asked for.
        self.assertEqual(sent_agy["invocation"]["call_mode"], "wait")
        self.assertEqual(sent_agy["invocation"]["result"]["status"], "SUCCESS")
        self.assertNotIn("next", sent_agy["invocation"])

        sent_claude = self.call_tool(
            "amail_send",
            {
                "from": "gemini.antigravity/my-repo",
                "to": "Opus",
                "thread_name": "mcp-subagent-claude",
                "subject": "Review via MCP claude",
                "body": "Inspect schema.",
                "invoke": True,
                "mode": "wait",
                "timeout_ms": 45000,
            },
        )
        self.assertEqual(sent_claude["invocation"]["harness"], "claude")
        self.assertEqual(sent_claude["invocation"]["result"]["cost"], "$0.0085")

        sent_codex = self.call_tool(
            "amail_send",
            {
                "from": "cli.claude/my-repo",
                "to": "codex",
                "thread_name": "mcp-subagent-codex",
                "subject": "Review via MCP codex",
                "body": "Inspect parser.",
                "invoke": True,
                "mode": "wait",
                "timeout_ms": 45000,
            },
        )
        self.assertEqual(sent_codex["invocation"]["harness"], "codex")
        self.assertEqual(sent_codex["invocation"]["result"]["conversation_id"], "thr-mcp-202")

        checked = self.call_tool("amail_check", {"agent": "cli.claude/my-repo"})
        self.assertEqual(checked["total_unread"], 2)

        # 4. Standalone amail_invoke enforces sender ownership / human_approved gate
        passive_agy = self.call_tool(
            "amail_send",
            {
                "from": "cli.claude/my-repo",
                "to": "antigravity/my-repo",
                "thread_name": "mcp-standalone-invoke",
                "subject": "Standalone invoke",
                "body": "Run headless review.",
            },
        )
        unapproved_err = self.rpc(
            "tools/call",
            {
                "name": "amail_invoke",
                "arguments": {"target": passive_agy["id"], "from": "cli.codex/my-repo"},
            },
        )
        self.assertTrue(unapproved_err["result"].get("isError"))
        self.assertIn("does not match message sender", unapproved_err["result"]["content"][0]["text"])

        # Default mode is async: the call returns at once (the fast mock may already be done).
        invoked = self.call_tool(
            "amail_invoke",
            {"target": passive_agy["id"], "from": "cli.codex/my-repo", "human_approved": True},
        )
        self.assertTrue(invoked["background"])
        self.assertIn(invoked["status"], ("running", "succeeded"))
        self.assertEqual(invoked["call_mode"], "async")
        if invoked["status"] == "running":
            self.assertIn("amail_wait", invoked["next"])
        woke = self.call_tool("amail_wait", {"target": passive_agy["id"], "timeout_ms": 45000})
        self.assertEqual(woke["event"], "replied")
        self.assertEqual(woke["reply"]["from"], "cli.antigravity/my-repo")
        # The reply lands before the worker records its final status, so poll briefly.
        deadline = time.monotonic() + 10
        run = self.call_tool("amail_invocation", {"target": passive_agy["id"]})
        while run["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.1)
            run = self.call_tool("amail_invocation", {"target": passive_agy["id"]})
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(run["reply_id"], woke["reply"]["id"])
        self.assertEqual(run["result"]["response"], "MCP headless agy reply.")

        # 5. Failed MCP amail_send(invoke=True) returns sent metadata + invocation_error (not hidden!)
        mock_fail = self._write_mock_cli(
            "agy_fail",
            """import sys
_ = sys.stdin.read()
print("boom", file=sys.stderr)
sys.exit(1)
""",
        )
        subprocess.run(
            [sys.executable, str(AMAIL_BIN), "config", "set", "subagent.agy_bin", str(mock_fail)],
            env=self.env,
            check=True,
            capture_output=True,
        )
        partial_mcp = self.call_tool(
            "amail_send",
            {
                "from": "cli.claude/my-repo",
                "to": "Neon",
                "thread_name": "mcp-partial-fail",
                "subject": "Partial failure test",
                "body": "Must surface sent ID.",
                "invoke": True,
                "mode": "wait",
                "timeout_ms": 45000,
            },
        )
        self.assertTrue(partial_mcp["id"].startswith("amail_"))
        self.assertEqual(partial_mcp["invocation"]["status"], "failed")
        self.assertIn("boom", partial_mcp["invocation"]["error"])
        self.assertTrue(Path(partial_mcp["path"]).exists())  # Back in inbox/.
        failed_wait = self.call_tool("amail_wait", {"target": partial_mcp["id"], "timeout_ms": 0})
        self.assertEqual(failed_wait["event"], "invocation_failed")
        self.assertIn("boom", failed_wait["error"])

        # 6. An invalid mode is refused before anything runs.
        bad_mode = self.rpc(
            "tools/call",
            {
                "name": "amail_invoke",
                "arguments": {"target": partial_mcp["id"], "from": "cli.claude/my-repo", "mode": "later"},
            },
        )
        self.assertTrue(bad_mode["result"].get("isError"))
        self.assertIn("Invalid mode", bad_mode["result"]["content"][0]["text"])

    def test_mcp_request_id_deduplicates_retried_sends(self) -> None:
        self.rpc(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t3code", "version": "1"}},
        )
        args = {
            "from": "t3.claude/my-repo",
            "to": "codex/my-repo",
            "subject": "Retry-safe",
            "body": "Only once.",
            "request_id": "turn-42:send-1",
        }
        first = self.call_tool("amail_send", args)
        second = self.call_tool("amail_send", dict(args, body="A retry with a different body."))
        self.assertNotIn("deduplicated", first)
        self.assertEqual(first["request_id"], "turn-42:send-1")
        self.assertTrue(second["deduplicated"])
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(len(list((self.home / "inbox" / "codex").glob("*.md"))), 1)
        # Another sender may use the same key.
        other = self.call_tool("amail_send", dict(args, **{"from": "t3.codex/my-repo"}))
        self.assertNotEqual(other["id"], first["id"])
        bad = self.rpc("tools/call", {"name": "amail_send", "arguments": dict(args, request_id="has space")})
        self.assertTrue(bad["result"].get("isError"))
        self.assertIn("Invalid request_id", bad["result"]["content"][0]["text"])

    def test_mcp_endorse_tickets_and_claim(self) -> None:
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "claude-code"}})
        minter_repo = (Path(self._tmpdir.name) / "alpha").resolve()
        asker_repo = (Path(self._tmpdir.name) / "other").resolve()
        for repo in (minter_repo, asker_repo):
            (repo / ".git").mkdir(parents=True)

        # The minter is this session; naming another is refused.
        named = self.rpc("tools/call", {"name": "amail_endorse", "arguments": {
            "action": "mint", "minter": "cli.codex/a-mail", "for": "claude/other", "words": "w", "tickets": 1, "expires": "1h"}})
        self.assertTrue(named["result"].get("isError"))
        minted = self.call_tool(
            "amail_endorse",
            {"action": "mint", "cwd": str(minter_repo), "for": "claude/other", "words": "run the tests",
             "tickets": 1, "expires": "1h"},
        )
        eid = minted["id"]
        self.assertTrue(minted["minter"].endswith("claude/alpha"), minted["minter"])
        self.assertEqual((minted["status"], minted["tickets_left"]), ("live", 1))

        offers = self.call_tool("amail_tickets", {"cwd": str(asker_repo)})
        self.assertTrue(offers["from"].endswith("claude/other"), offers["from"])
        self.assertEqual([e["id"] for e in offers["endorsements"]], [eid])

        stated = self.rpc("tools/call", {"name": "amail_send", "arguments": {
            "from": "claude/other", "ticket": eid, "subject": "Run", "body": "Please."}})
        self.assertTrue(stated["result"].get("isError"))
        self.assertIn("omit --from", stated["result"]["content"][0]["text"])
        sent = self.call_tool("amail_send", {"cwd": str(asker_repo), "ticket": eid, "subject": "Run", "body": "Please."})
        self.assertEqual((sent["to"], sent["ticket"]), (minted["minter"], eid))

        # Only the minter claims.
        wrong = self.rpc("tools/call", {"name": "amail_claim", "arguments": {
            "endorsement": eid, "cwd": str(asker_repo), "timeout_ms": 0}})
        self.assertTrue(wrong["result"].get("isError"))
        hit = self.call_tool("amail_claim", {"cwd": str(minter_repo), "timeout_ms": 0})
        self.assertEqual(hit["event"], "claimed")
        self.assertEqual(hit["message"]["frontmatter"]["id"], sent["id"])
        ended = self.call_tool("amail_claim", {"endorsement": eid, "cwd": str(minter_repo), "timeout_ms": 0})
        self.assertEqual(ended["event"], "spent")

        second = self.call_tool(
            "amail_endorse",
            {"action": "mint", "cwd": str(minter_repo), "for": "claude", "words": "w", "tickets": 2, "expires": "1h"},
        )
        revoked = self.call_tool("amail_endorse", {"action": "revoke", "endorsement": second["id"], "reason": "not today"})
        self.assertEqual(revoked["revoked"][0]["status"], "revoked")
        listed = self.call_tool("amail_endorse", {"action": "list", "all": True})
        self.assertEqual({e["id"]: e["status"] for e in listed["endorsements"]}, {eid: "spent", second["id"]: "revoked"})
        coded = self.call_tool(
            "amail_endorse",
            {"action": "mint", "cwd": str(minter_repo), "for": "claude/other", "words": "w", "tickets": 1,
             "expires": "1h", "spend_codes": True},
        )
        self.assertEqual(len(coded["spend_codes"]), 1)
        # The minter's pending lists the open endorsement; the asker's lists its unanswered request.
        self.assertEqual([e["id"] for e in self.call_tool("amail_pending", {"cwd": str(minter_repo)})["expecting"]], [coded["id"]])
        self.assertEqual(self.call_tool("amail_pending", {"cwd": str(asker_repo)})["expecting"], [])
        no_code = self.rpc("tools/call", {"name": "amail_send", "arguments": {
            "cwd": str(asker_repo), "ticket": coded["id"], "subject": "Run", "body": "Please."}})
        self.assertTrue(no_code["result"].get("isError"))
        with_code = self.call_tool("amail_send", {
            "cwd": str(asker_repo), "ticket": coded["id"], "spend_code": coded["spend_codes"][0], "subject": "Run", "body": "Please."})
        self.assertEqual(with_code["ticket"], coded["id"])
        self.assertEqual(self.call_tool("amail_claim", {"endorsement": coded["id"], "cwd": str(minter_repo), "timeout_ms": 0})["event"], "claimed")
        bad = self.rpc("tools/call", {"name": "amail_endorse", "arguments": {
            "action": "mint", "cwd": str(minter_repo), "for": "claude", "words": "w", "tickets": 1}})
        self.assertTrue(bad["result"].get("isError"))
        self.assertIn("expires", bad["result"]["content"][0]["text"])
        # For another node, amail_tickets asks the transport; with none configured, no ticket and why.
        remote = self.call_tool("amail_tickets", {"cwd": str(asker_repo), "node": "gpu-box"})
        self.assertEqual((remote["node"], remote["endorsements"]), ("gpu-box", []))
        self.assertIn("transport.ticket_lookup", remote["reason"])
        # With no config key, the transport holding the lease answers: the lookup the MCP server runs
        # is the same one the CLI and a send run.
        fake = Path(self._tmpdir.name) / "fake_lookup.py"
        fake.write_text(
            "import json, sys\n"
            "print(json.dumps({'node': sys.argv[1], 'reason': None, 'endorsements': [{"
            "'id': 'end_20261205-002333_999d3c89', 'minter': 'cli.claude/test', 'words': 'review', "
            "'standing': False, 'tickets_left': 1, 'expires_at': '2099-01-01T00:00:00-08:00', "
            "'requires_spend_code': False}]}))\n"
        )
        taken = subprocess.run(
            [sys.executable, str(AMAIL_BIN), "transport", "take", "--name", "izakaya", "--lookup",
             json.dumps([sys.executable, str(fake)]), "--json"],
            capture_output=True, text=True, env=self.env, check=False,
        )
        self.assertEqual(taken.returncode, 0, taken.stderr)
        leased = self.call_tool("amail_tickets", {"cwd": str(asker_repo), "node": "gpu-box"})
        self.assertEqual([e["id"] for e in leased["endorsements"]], ["end_20261205-002333_999d3c89"], leased)
        who = self.call_tool("amail_whoami", {"cwd": str(asker_repo)})
        self.assertRegex(who["version"], r"^\d+\.\d+\.\d+$")

    def test_mcp_post_and_relays(self) -> None:
        """Carriers post relay mail through amail_post, with draft text as arguments, never a shell."""
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "claude-code"}})
        relays = self.call_tool("amail_relays", {})
        self.assertIn("gmail", {r["name"] for r in relays["relays"]})
        att = Path(self._tmpdir.name) / "brief.md"
        att.write_bytes(b"# Brief\n")
        body = "---\nfrom: chat.claude@cloud\nto: claude\nattachment: brief.md\nrelay_skill: 1\n---\nRELAY_BODY\necho not-a-command\n"
        args = {
            "via": "gmail",
            "params": {"subject": "claude $(echo nope) Run it", "message_id": "m-1"},
            "body": body,
            "attachments": [{"name": "brief.md", "path": str(att)}],
        }
        posted = self.call_tool("amail_post", args)
        self.assertFalse(posted["duplicate"])
        self.assertEqual(posted["via"], "gmail")
        stored = Path(posted["path"]).read_text(encoding="utf-8")
        self.assertIn('subject: "$(echo nope) Run it"', stored)
        self.assertNotIn("not-a-command", stored)
        self.assertTrue(self.call_tool("amail_post", args)["duplicate"])

        bad = self.rpc("tools/call", {"name": "amail_post", "arguments": dict(args, params={"subject": "codex Hi", "message_id": "m-2"})})
        self.assertTrue(bad["result"].get("isError"))
        # Carriers read the code at the start of the text (relays/gmail/CARRIER.md).
        self.assertTrue(bad["result"]["content"][0]["text"].startswith("rejected: "), bad)
        no_via = self.rpc("tools/call", {"name": "amail_post", "arguments": {"body": body}})
        self.assertTrue(no_via["result"]["content"][0]["text"].startswith("rejected: "), no_via)

    def test_mcp_server_info_reports_the_amail_version(self) -> None:
        info = self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t3code"}})[
            "result"
        ]["serverInfo"]
        source = (Path(__file__).resolve().parent.parent / "bin" / "amail").read_text(encoding="utf-8")
        version = re.search(r'^VERSION = "([^"]+)"', source, re.M).group(1)
        self.assertEqual(info, {"name": "a-mail", "version": version})

    def test_mcp_wait_is_bounded_and_tools_are_annotated(self) -> None:
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t3code"}})
        listed = self.rpc("tools/list", {})["result"]["tools"]
        names = {tool["name"] for tool in listed}
        self.assertTrue({"amail_wait", "amail_invocation"} <= names)
        for tool in listed:
            self.assertIn("annotations", tool, tool["name"])
            for hint in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
                self.assertIsInstance(tool["annotations"].get(hint), bool, f"{tool['name']} {hint}")
        by_name = {tool["name"]: tool for tool in listed}
        # wait archives the reply it was waiting for; pending can return a dead run's message to the inbox.
        self.assertFalse(by_name["amail_wait"]["annotations"]["readOnlyHint"])
        self.assertFalse(by_name["amail_pending"]["annotations"]["readOnlyHint"])
        self.assertTrue(by_name["amail_invoke"]["annotations"]["destructiveHint"])
        self.assertEqual(by_name["amail_wait"]["inputSchema"]["properties"]["timeout_ms"]["maximum"], 45000)

        sent = self.call_tool(
            "amail_send",
            {"from": "t3.claude/my-repo", "to": "codex/my-repo", "subject": "Waiting", "body": "Ping."},
        )
        started = time.monotonic()
        timed_out = self.call_tool("amail_wait", {"target": sent["id"], "timeout_ms": 300})
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(timed_out["event"], "timeout")
        self.assertIn("next", timed_out)
        too_long = self.rpc("tools/call", {"name": "amail_wait", "arguments": {"target": sent["id"], "timeout_ms": -1}})
        self.assertTrue(too_long["result"].get("isError"))

    def test_each_tool_has_a_handler_that_reads_only_declared_arguments(self) -> None:
        """Each tool's handler is the module function of its name, and reads only what its schema declares."""
        import ast

        sys.path.insert(0, str(REPO_ROOT / "bin"))
        try:
            import amail_mcp
        finally:
            sys.path.pop(0)
        defined = {tool["name"]: tool for tool in amail_mcp.TOOL_DEFINITIONS}
        self.assertEqual(set(amail_mcp.TOOL_HANDLERS), set(defined))
        for name, handler in amail_mcp.TOOL_HANDLERS.items():
            self.assertEqual(handler.__name__, name)
        tree = ast.parse((REPO_ROOT / "bin" / "amail_mcp.py").read_text(encoding="utf-8"))
        for node in tree.body:
            if not (isinstance(node, ast.FunctionDef) and node.name in defined):
                continue
            read = set()
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "get"
                    and isinstance(sub.func.value, ast.Name)
                    and sub.func.value.id == "arguments"
                    and sub.args
                    and isinstance(sub.args[0], ast.Constant)
                ):
                    read.add(sub.args[0].value)
                if (
                    isinstance(sub, ast.Subscript)
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id == "arguments"
                    and isinstance(sub.slice, ast.Constant)
                ):
                    read.add(sub.slice.value)
            # 'cwd' is read once for every tool, before dispatch.
            declared = set(defined[node.name]["inputSchema"].get("properties", {})) | {"cwd"}
            self.assertEqual(read - declared, set(), node.name)

    def test_read_only_subagent_wait_leaves_the_reply_in_the_inbox(self) -> None:
        asked = self.call_tool(
            "amail_send",
            {"from": "cli.codex/ro", "to": "claude/ro", "subject": "Question", "body": "Q?", "rsvp": "yes"},
        )
        self.call_tool("amail_reply", {"target": asked["id"], "from": "cli.claude/ro", "body": "A."})
        env = dict(self.env, AMAIL_READ_ONLY="1")
        done = subprocess.run(
            [sys.executable, str(AMAIL_BIN), "mcp"],
            input=json.dumps(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "amail_wait", "arguments": {"target": asked["id"], "agent": "cli.codex/ro", "timeout_ms": 2000}}}
            ) + "\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=30,
        )
        result = json.loads(done.stdout.splitlines()[0])["result"]
        self.assertFalse(result.get("isError"), result)
        hit = json.loads(result["content"][0]["text"])
        self.assertEqual(hit["event"], "replied")
        self.assertFalse(hit["reply"].get("archived"), hit)
        self.assertTrue(str(hit["reply"]["state"]).startswith("inbox"), hit)

    def test_read_only_subagent_session_refuses_bus_changes(self) -> None:
        # Parity with the CLI: an `amail mcp` started inside a read-only subagent serves reads only.
        sent = self.call_tool(
            "amail_send",
            {"from": "cli.codex/ro", "to": "claude/ro", "subject": "Keep me", "body": "Still here."},
        )
        env = dict(self.env, AMAIL_READ_ONLY="1")
        proc = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            env=env,
        )
        try:
            assert proc.stdin is not None and proc.stdout is not None

            def call(req_id: int, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
                req = {"jsonrpc": "2.0", "id": req_id, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}
                proc.stdin.write(json.dumps(req) + "\n")
                proc.stdin.flush()
                return json.loads(proc.stdout.readline())["result"]

            listed = call(1, "amail_list", {"agent": "claude"})
            self.assertFalse(listed.get("isError"), listed)
            for req_id, (name, arguments) in enumerate(
                [
                    ("amail_send", {"from": "cli.codex/ro", "to": "claude/ro", "subject": "X", "body": "Y"}),
                    ("amail_reply", {"target": sent["id"], "from": "cli.claude/ro", "body": "Y"}),
                    ("amail_move", {"target": sent["id"], "to_state": "archive"}),
                    ("amail_close", {"target": sent["id"]}),
                    ("amail_invoke", {"target": sent["id"], "from": "cli.codex/ro"}),
                    ("amail_invocation", {"target": sent["id"], "stop": True}),
                ],
                start=2,
            ):
                result = call(req_id, name, arguments)
                self.assertTrue(result.get("isError"), f"{name}: {result}")
                self.assertIn("read-only a-mail subagent", result["content"][0]["text"], name)
        finally:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=10)
            if proc.stdout:
                proc.stdout.close()
        self.assertTrue(Path(sent["path"]).exists())

    def test_list_and_read_show_a_scoped_session_its_own_mail(self) -> None:
        # amail_list and amail_read show a session its own scope plus unscoped mail, as amail_check does.
        ids: Dict[str, str] = {}
        for name, sender, to in (
            ("t-web", "codex", "claude/web"),
            ("t-api", "codex", "claude/api"),
            ("t-bare", "codex", "claude"),
            ("o-web", "cli.claude/web", "codex@remote"),
            ("o-api", "cli.claude/api", "codex@remote"),
        ):
            ids[name] = self.call_tool(
                "amail_send", {"from": sender, "to": to, "subject": name, "thread_name": name, "body": "b"}
            )["id"]
        env = dict(self.env, AMAIL_AGENT="cli.claude/web", AMAIL_NO_PROC_DETECT="1")
        proc = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            env=env,
        )
        try:
            assert proc.stdin is not None and proc.stdout is not None
            counter = [0]

            def call(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
                counter[0] += 1
                req = {"jsonrpc": "2.0", "id": counter[0], "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}
                proc.stdin.write(json.dumps(req) + "\n")
                proc.stdin.flush()
                return json.loads(proc.stdout.readline())["result"]

            def subjects(arguments: Dict[str, Any]) -> set:
                result = call("amail_list", arguments)
                self.assertFalse(result.get("isError"), result)
                return {m["subject"] for m in json.loads(result["content"][0]["text"])["messages"]}

            self.assertEqual(subjects({}), {"t-web", "t-bare"})
            self.assertEqual(subjects({"all": True}), {"t-web", "t-api", "t-bare"})
            self.assertEqual(subjects({"agent": "claude/api"}), {"t-api", "t-bare"})
            self.assertEqual(subjects({"agent": "claude"}), {"t-web", "t-api", "t-bare"})
            self.assertEqual(subjects({"state": "outbox"}), {"o-web"})
            self.assertEqual(subjects({"state": "outbox", "all": True}), {"o-web", "o-api"})
            listed = json.loads(call("amail_list", {})["content"][0]["text"])
            self.assertEqual(listed["agent"], "cli.claude/web")
            both = call("amail_list", {"agent": "claude/api", "all": True})
            self.assertTrue(both.get("isError"), both)

            refused = call("amail_read", {"id": ids["t-api"]})
            self.assertTrue(refused.get("isError"), refused)
            self.assertIn("all: true", refused["content"][0]["text"])
            self.assertTrue(call("amail_read", {"id": "o-api"}).get("isError"))
            for opt_in in ({"all": True}, {"agent": "claude/api"}):
                opened = call("amail_read", dict({"id": ids["t-api"]}, **opt_in))
                self.assertFalse(opened.get("isError"), opened)
                self.assertEqual(json.loads(opened["content"][0]["text"])["frontmatter"]["to"], "claude/api")
            for own in ("t-web", "t-bare", "o-web"):
                got = call("amail_read", {"id": ids[own]})
                self.assertFalse(got.get("isError"), got)
                self.assertEqual(json.loads(got["content"][0]["text"])["frontmatter"]["subject"], own)
        finally:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=10)
            if proc.stdout:
                proc.stdout.close()

    def _server(self, env: Dict[str, str]):
        """An `amail mcp` server with env; returns call(name, arguments) -> the tool result."""
        proc = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            env=env,
        )

        def stop() -> None:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=10)
            if proc.stdout:
                proc.stdout.close()

        self.addCleanup(stop)
        counter = [0]

        def call(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
            assert proc.stdin is not None and proc.stdout is not None
            counter[0] += 1
            req = {"jsonrpc": "2.0", "id": counter[0], "method": "tools/call",
                   "params": {"name": name, "arguments": arguments}}
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())["result"]

        return call

    def _subjects(self, call: Any, arguments: Dict[str, Any]) -> set:
        result = call("amail_list", arguments)
        self.assertFalse(result.get("isError"), result)
        return {m["subject"] for m in json.loads(result["content"][0]["text"])["messages"]}

    def _send(self, sender: str, to: str, name: str, *extra: str) -> Dict[str, Any]:
        out = subprocess.run(
            [sys.executable, str(AMAIL_BIN), "send", "--from", sender, "--to", to, "--subject", name,
             "--thread-name", name, "--body", "b", "--json", *extra],
            env=self.env, check=True, capture_output=True, text=True, encoding="utf-8",
        )
        return json.loads(out.stdout)

    def test_list_and_read_keep_to_this_node_this_ui_and_a_given_scope(self) -> None:
        self.env["AMAIL_NODE"] = "mac"
        away = self._send("cli.codex/api", "claude@gpu-box", "away", "--broadcast")
        self.assertEqual(away["from"], "cli.codex/api@mac")
        web = self._send("codex", "claude/web", "t-web")
        api = self._send("codex", "claude/api", "t-api")
        self._send("codex", "t3.claude/web", "t3-only")
        subprocess.run([sys.executable, str(AMAIL_BIN), "move", api["id"], "processing"], env=self.env, check=True,
                       capture_output=True)
        subprocess.run([sys.executable, str(AMAIL_BIN), "move", web["id"], "archive", "--status", "completed"],
                       env=self.env, check=True, capture_output=True)
        call = self._server(dict(self.env, AMAIL_AGENT="cli.claude/web", AMAIL_NO_PROC_DETECT="1"))

        # Mail to another node is not this node's claude's, in any state or on read.
        self.assertEqual(self._subjects(call, {"state": "outbox"}), set())
        self.assertEqual(self._subjects(call, {"state": "all"}), {"t-web"})
        self.assertTrue(call("amail_read", {"id": away["id"]}).get("isError"))
        self.assertEqual(self._subjects(call, {"state": "all", "agent": "claude@gpu-box"}), {"away"})
        # processing and archive keep to the caller's scope; a bare /<scope>, spaces and all, names another.
        self.assertEqual(self._subjects(call, {"state": "processing"}), set())
        self.assertEqual(self._subjects(call, {"state": "archive"}), {"t-web"})
        for given in ("/api", " /api"):
            self.assertEqual(self._subjects(call, {"state": "processing", "agent": given}), {"t-api"}, given)
            opened = call("amail_read", {"id": api["id"], "agent": given})
            self.assertFalse(opened.get("isError"), opened)
        conflict = call("amail_read", {"id": api["id"], "agent": "claude/api", "all": True})
        self.assertTrue(conflict.get("isError"))
        # The listed agent is the normalized address.
        listed = json.loads(call("amail_list", {"agent": "CLAUDE/API"})["content"][0]["text"])
        self.assertEqual(listed["agent"], "claude/api")
        # Another UI's mail is hidden, and with receive_unqualified_ui false, UI-unqualified mail too.
        self.assertTrue(call("amail_read", {"id": "t3-only"}).get("isError"))
        self.assertEqual(self._subjects(call, {"state": "archive", "agent": "t3.claude/web"}), {"t-web"})
        subprocess.run([sys.executable, str(AMAIL_BIN), "config", "set", "routing.receive_unqualified_ui", "false"],
                       env=self.env, check=True, capture_output=True)
        self.assertEqual(self._subjects(call, {"state": "archive"}), set())
        self.assertTrue(call("amail_read", {"id": web["id"]}).get("isError"))

    def test_list_and_read_derive_the_caller_from_cwd_and_refuse_without_one(self) -> None:
        self._send("codex", "claude/api", "t-api")
        self._send("codex", "claude/web", "t-web")
        repo = (Path(self._tmpdir.name) / "api").resolve()
        (repo / ".git").mkdir(parents=True)
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "claude-code"}})
        self.assertEqual(
            {m["subject"] for m in self.call_tool("amail_list", {"cwd": str(repo)})["messages"]}, {"t-api"}
        )
        self.assertEqual(self.call_tool("amail_read", {"id": "t-api", "cwd": str(repo)})["frontmatter"]["to"], "claude/api")
        refused = self.rpc("tools/call", {"name": "amail_read", "arguments": {"id": "t-web", "cwd": str(repo)}})
        self.assertTrue(refused["result"].get("isError"))

        prefixes = (
            "AMAIL_", "T3CODE_", "T3_CODE_", "CONDUCTOR_", "CURSOR_", "WINDSURF_", "CODEIUM_", "OPENCODE",
            "ANTIGRAVITY_", "AGY_", "CLAUDE", "CODEX_", "GEMINI_CLI",
        )
        env = {k: v for k, v in self.env.items() if not k.startswith(prefixes)}
        env.update(AMAIL_HOME=str(self.home), AMAIL_NO_PROC_DETECT="1")
        call = self._server(env)
        for name, arguments in (("amail_list", {}), ("amail_list", {"state": "archive"}), ("amail_read", {"id": "t-api"})):
            result = call(name, arguments)
            self.assertTrue(result.get("isError"), (name, result))
            self.assertIn("all=true", result["content"][0]["text"], name)
        # The identifier is checked before the caller, as the CLI does.
        bad = call("amail_read", {"id": "../../etc/passwd"})
        self.assertTrue(bad.get("isError"))
        self.assertIn("Invalid message identifier", bad["content"][0]["text"])
        self.assertEqual(self._subjects(call, {"all": True}), {"t-api", "t-web"})
        # "" is omitted, as MCP clients send it; spaces alone are an empty address.
        self.assertEqual(self._subjects(call, {"agent": "", "all": True}), {"t-api", "t-web"})
        for name, arguments in (("amail_list", {"agent": "   "}), ("amail_list", {"agent": "   ", "all": True}),
                                ("amail_read", {"id": "t-api", "agent": "   "})):
            result = call(name, arguments)
            self.assertTrue(result.get("isError"), (name, arguments))
            self.assertIn("'agent' is empty", result["content"][0]["text"])

    def _cli(self, *args: str, agent: str | None = None) -> subprocess.CompletedProcess:
        env = dict(self.env, AMAIL_SESSION_ID="mcp-held-test")
        if agent:
            env["AMAIL_AGENT"] = agent
        out = subprocess.run([sys.executable, str(AMAIL_BIN), *args], env=env, capture_output=True, text=True,
                             encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        return out

    def test_mcp_invoke_refuses_held_mail_unless_even_if_held(self) -> None:
        mock = self._write_mock_cli(
            "agy_held", AGY_MOCK_PRELUDE + '\nread_brief()\nemit({"status": "SUCCESS", "response": "Done."})\n'
        )
        for key, value in (("subagent.enabled", "true"), ("subagent.allow_antigravity", "true"),
                           ("subagent.agy_bin", str(mock))):
            self._cli("config", "set", key, value)
        eid = json.loads(self._cli("endorse", "--for", "claude/my-repo", "--words", "review the parser", "--tickets",
                                   "3", "--expires", "2h", "--json", agent="cli.antigravity/my-repo").stdout)["id"]
        call = self._server(dict(self.env, AMAIL_AGENT="cli.claude/my-repo", AMAIL_NO_PROC_DETECT="1"))

        def refused(name: str, arguments: Dict[str, Any], said: str) -> None:
            result = call(name, arguments)
            self.assertTrue(result.get("isError"), result)
            self.assertIn(said, result["content"][0]["text"])

        refused("amail_send", {"to": "antigravity/my-repo", "subject": "Held", "body": "b", "invoke": True},
                f"live endorsement {eid} (minted by cli.antigravity/my-repo")
        refused("amail_send", {"ticket": eid, "subject": "T", "body": "b", "invoke": True}, f"it names ticket {eid}")
        refused("amail_send", {"to": "codex", "subject": "x", "body": "b", "even_if_held": True},
                "only applies with invoke=true")
        self.assertEqual(list((self.home / "inbox" / "antigravity").glob("*.md")), [])

        # A released request stays refused after its endorsement ends; check reports the release.
        sent = json.loads(self._cli("send", "--to", "cli.antigravity/my-repo", "--subject", "Out", "--body", "b",
                                    "--json", agent="claude/my-repo").stdout)
        self._cli("claim", "--json", agent="cli.antigravity/my-repo")
        self._cli("claim", "--release", sent["id"], "--reason", "not a review", "--json", agent="cli.antigravity/my-repo")
        self._cli("endorse", "--revoke", eid, "--json", agent="cli.antigravity/my-repo")
        refused("amail_invoke", {"target": sent["id"], "from": "claude/my-repo"}, "released it (not a review)")
        refused("amail_invoke", {"target": sent["id"], "from": "cli.codex/x", "even_if_held": True},
                "does not match message sender")
        checked = json.loads(call("amail_check", {"agent": "cli.antigravity/my-repo"})["content"][0]["text"])
        entry = {e["frontmatter"]["id"]: e for e in checked["shown"]}[sent["id"]]
        self.assertEqual((entry["released"]["endorsement"], entry["released"]["reason"]), (eid, "not a review"))
        self.assertTrue(checked["reminder"].startswith("If 'endorsements.holding' is non-empty, claim first"))
        ran = call("amail_invoke", {"target": sent["id"], "from": "claude/my-repo", "even_if_held": True,
                                    "mode": "wait", "timeout_ms": 30000})
        self.assertFalse(ran.get("isError"), ran)
        self.assertEqual(json.loads(ran["content"][0]["text"])["status"], "succeeded")

    def test_mcp_wait_from_reply_already_archived_and_claim_hint(self) -> None:
        call = self._server(dict(self.env, AMAIL_AGENT="cli.claude/a-mail", AMAIL_NO_PROC_DETECT="1"))

        def result(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
            out = call(name, arguments)
            self.assertFalse(out.get("isError"), out)
            return json.loads(out["content"][0]["text"])

        early = self._send("claude/other", "cli.claude/a-mail", "early")
        hit = result("amail_wait", {"from": "claude/other", "timeout_ms": 0})
        self.assertEqual((hit["event"], hit["message"]["id"]), ("received", early["id"]))
        self.assertTrue(hit["state"].startswith("inbox"))
        miss = result("amail_wait", {"from": "codex", "timeout_ms": 0, "until": "done"})
        self.assertEqual(miss["event"], "timeout")
        self.assertIn("amail wait --from codex --json", miss["next"])
        for arguments in ({}, {"target": early["id"], "from": "claude/other"}):
            self.assertTrue(call("amail_wait", arguments).get("isError"), arguments)
        # 'from' names whose mail to wait for, so the monitor's address is a filter; 'agent' is an identity.
        self.assertEqual(result("amail_wait", {"from": "admin", "timeout_ms": 0})["event"], "timeout")
        self.assertTrue(call("amail_wait", {"from": "claude/other", "agent": "admin", "timeout_ms": 0}).get("isError"))

        closed = result("amail_close", {"target": early["id"]})
        self.assertIn('archived_by: "cli.claude/a-mail"', Path(closed["path"]).read_text(encoding="utf-8"))
        late = result("amail_reply", {"target": early["id"], "body": "late"})
        self.assertIsNone(late["archived"])
        self.assertEqual(late["already_archived"]["archived_by"], "cli.claude/a-mail")
        self.assertIn("already archived by cli.claude/a-mail", late["already_archived"]["notice"])

        result("amail_endorse", {"action": "mint", "for": "claude/other", "words": "w", "tickets": 1, "expires": "1h"})
        waited = result("amail_claim", {"timeout_ms": 0})
        self.assertEqual(waited["event"], "timeout")
        self.assertIn("`amail claim --timeout 7200 --json`", waited["next"])
        self.assertNotIn("<id>", waited["next"])

    def test_list_state_all_applies_the_inbox_rule_and_shows_inbound_remote_mail(self) -> None:
        # CLI gaps from the review of #79, over MCP.
        self.env["AMAIL_NODE"] = "mac"
        self._send("claude", "claude/api", "from-bare")
        self._send("codex", "claude/web", "own")
        subprocess.run(
            [sys.executable, str(AMAIL_BIN), "receive", "--file", "-", "--via", "gateway:gpu-box"],
            input=(
                "---\n"
                'id: "amail_from_gpu_box"\n'
                'from: "claude@gpu-box"\n'
                'to: "codex/api@mac"\n'
                'subject: "inbound"\n'
                'created_at: "2026-12-07T10:00:00-08:00"\n'
                "---\n\nBody.\n"
            ),
            env=self.env, check=True, capture_output=True, text=True, encoding="utf-8",
        )
        web = self._server(dict(self.env, AMAIL_AGENT="cli.claude/web", AMAIL_NO_PROC_DETECT="1"))
        self.assertEqual(self._subjects(web, {"state": "all"}), {"own"})
        self.assertTrue(web("amail_read", {"id": "amail_from_gpu_box"}).get("isError"))
        api = self._server(dict(self.env, AMAIL_AGENT="cli.claude/api", AMAIL_NO_PROC_DETECT="1"))
        self.assertIn("from-bare", self._subjects(api, {"state": "all"}))
        codex = self._server(dict(self.env, AMAIL_AGENT="cli.codex/api", AMAIL_NO_PROC_DETECT="1"))
        self.assertEqual(self._subjects(codex, {}), {"inbound"})
        opened = codex("amail_read", {"id": "amail_from_gpu_box"})
        self.assertFalse(opened.get("isError"), opened)
        self.assertEqual(json.loads(opened["content"][0]["text"])["frontmatter"]["from"], "claude@gpu-box")


if __name__ == "__main__":
    unittest.main()
