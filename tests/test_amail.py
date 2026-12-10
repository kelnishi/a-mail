#!/usr/bin/env python3
"""Unit and CLI integration tests for bin/amail."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
AMAIL_BIN = REPO_ROOT / "bin" / "amail"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _agy_mock import AGY_MOCK_PRELUDE  # noqa: E402


# A process brand whose pid is not running: what a session that has ended leaves on its endorsements.
DEAD_BRAND = "proc:999999:Thu Jan  1 00:00:00 2026"


class TestAmailCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.home = (Path(self._tmpdir.name) / ".a-mail").resolve()
        self.env = os.environ.copy()
        self.env["AMAIL_HOME"] = str(self.home)
        self.env["TMPDIR"] = "/tmp"

    def tearDown(self) -> None:
        # A background invocation's worker records its final status a moment before it exits, and
        # Windows refuses to delete its log while the worker still holds it open, so the folder is
        # removed with retries before the TemporaryDirectory is closed.
        deadline = time.monotonic() + 15
        while True:
            try:
                shutil.rmtree(self._tmpdir.name)
                break
            except FileNotFoundError:
                break
            except PermissionError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.2)
        self._tmpdir.cleanup()

    def run_amail(
        self,
        *args: str,
        stdin_text: str | None = None,
        expect_ok: bool = True,
    ) -> subprocess.CompletedProcess:
        raw_proc = subprocess.run(
            [sys.executable, str(AMAIL_BIN), *args],
            input=stdin_text.encode("utf-8") if stdin_text is not None else None,
            capture_output=True,
            env=self.env,
            check=False,
        )
        proc = subprocess.CompletedProcess(
            args=raw_proc.args,
            returncode=raw_proc.returncode,
            stdout=raw_proc.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n"),
            stderr=raw_proc.stderr.decode("utf-8", errors="replace").replace("\r\n", "\n"),
        )
        if expect_ok and proc.returncode != 0:
            self.fail(
                f"amail {' '.join(args)} failed (rc={proc.returncode}):\n"
                f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
            )
        return proc

    def test_init_creates_layout_and_is_idempotent(self) -> None:
        proc = self.run_amail("init", "--json")
        data = json.loads(proc.stdout)
        self.assertTrue(data["initialized"])
        for sub in (
            "inbox/antigravity",
            "inbox/claude",
            "inbox/codex",
            "processing",
            "archive",
            "bin",
            "state",
        ):
            self.assertTrue((self.home / sub).is_dir(), f"Missing {sub}")

        cfg_path = self.home / "config.json"
        self.assertTrue(cfg_path.is_file())
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["custom_marker"] = True
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        # Re-running init must preserve existing config.json
        self.run_amail("init")
        cfg_after = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertTrue(cfg_after.get("custom_marker"))

    def test_send_body_file_and_filename_format(self) -> None:
        self.run_amail("init")
        body_file = Path(self._tmpdir.name) / "brief.md"
        body_text = (
            "## Objective\nReview API rate-limit constraints.\n\n"
            "## Context & Constraints\n- /abs/path/to/router.py\n\n"
            "## Expected Deliverable\nShort critique.\n"
        )
        body_file.write_text(body_text, encoding="utf-8")

        proc = self.run_amail(
            "send",
            "--from",
            "antigravity",
            "--to",
            "claude",
            "--subject",
            "Review API rate-limit constraints for gateway",
            "--priority",
            "high",
            "--body-file",
            str(body_file),
            "--json",
        )
        sent = json.loads(proc.stdout)
        self.assertRegex(sent["id"], r"^amail_\d{8}_\d{6}_[0-9a-f]{8}$")
        self.assertRegex(sent["thread_id"], r"^thr_[0-9a-f]{8}$")
        self.assertIsNone(sent["in_reply_to"])
        self.assertEqual(sent["from"], "antigravity")
        self.assertEqual(sent["to"], "claude")
        self.assertEqual(sent["reply_to"], "antigravity")
        self.assertEqual(sent["priority"], "high")

        path = Path(sent["path"])
        self.assertTrue(path.is_file())
        self.assertEqual(path.parent, self.home / "inbox" / "claude")
        self.assertRegex(
            path.name,
            r"^\d{8}-\d{6}_antigravity_to_claude_review-api-rate-limit-constraints-for-ga\.md$",
        )

        # Ensure no leftover .tmp files exist in inbox
        leftovers = [p for p in path.parent.iterdir() if p.name.startswith(".tmp")]
        self.assertEqual(leftovers, [])

        # Verify read round-trip (auto-appends standardized Coda by default)
        read_proc = self.run_amail("read", "--all", sent["id"], "--json")
        read_data = json.loads(read_proc.stdout)
        self.assertEqual(read_data["frontmatter"]["id"], sent["id"])
        self.assertEqual(read_data["frontmatter"]["in_reply_to"], None)
        self.assertTrue(read_data["body"].startswith(body_text))
        self.assertIn("## Coda", read_data["body"])
        self.assertIn("unavailable (not reported by harness)", read_data["body"])

    def test_send_coda_with_full_metrics_and_quotas(self) -> None:
        self.run_amail("init")
        sent = json.loads(
            self.run_amail(
                "send",
                "--from",
                "claude",
                "--to",
                "antigravity",
                "--subject",
                "Metrics handoff",
                "--model",
                "Claude Sonnet 4",
                "--tokens-in",
                "14200",
                "--tokens-out",
                "2850",
                "--tokens-cached",
                "9100",
                "--cost",
                "$0.08",
                "--context-usage",
                "42k / 200k (21%)",
                "--quota",
                "5h window: 18% used",
                "--quota",
                "weekly: 9% used",
                "--coda-note",
                "Session cumulative",
                "--body",
                "## Objective\nCheck metrics.\n",
                "--json",
            ).stdout
        )
        self.assertEqual(sent["model"], "Claude Sonnet 4")
        self.assertEqual(sent["tokens_total"], 17050)
        self.assertTrue(sent["coda_appended"])

        read_data = json.loads(self.run_amail("read", "--all", sent["id"], "--json").stdout)
        self.assertEqual(read_data["frontmatter"]["model"], "Claude Sonnet 4")
        self.assertEqual(read_data["frontmatter"]["tokens_total"], 17050)
        body = read_data["body"]
        self.assertIn("## Coda", body)
        self.assertIn("`claude` / `Claude Sonnet 4`", body)
        self.assertIn("input `14,200` · output `2,850` · cached `9,100` · total `17,050`", body)
        self.assertIn("**Estimated Cost**: `$0.08`", body)
        self.assertIn("**Context Window**: `42k / 200k (21%)`", body)
        self.assertIn("  - 5h window: 18% used", body)
        self.assertIn("  - weekly: 9% used", body)
        self.assertIn("**Note**: Session cumulative", body)

        read_human = self.run_amail("read", "--all", sent["id"]).stdout
        self.assertIn("Model:       Claude Sonnet 4", read_human)
        self.assertIn("Tokens:      17,050", read_human)

    def test_send_coda_preserves_inline_and_supports_no_coda(self) -> None:
        self.run_amail("init")
        inline_body = "## Objective\nPing.\n\n## Coda\n- Custom inline coda\n"
        sent_inline = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--subject",
                "Inline coda",
                "--body",
                inline_body,
                "--json",
            ).stdout
        )
        self.assertFalse(sent_inline["coda_appended"])
        read_inline = json.loads(self.run_amail("read", "--all", sent_inline["id"], "--json").stdout)
        self.assertEqual(read_inline["body"].count("## Coda"), 1)

        # Combining inline ## Coda with CLI metric flags should fail cleanly
        conflict = self.run_amail(
            "send",
            "--from",
            "antigravity",
            "--to",
            "claude",
            "--subject",
            "Conflict",
            "--model",
            "Test",
            "--body",
            inline_body,
            expect_ok=False,
        )
        self.assertNotEqual(conflict.returncode, 0)

        # --no-coda skips auto-appending
        sent_plain = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--subject",
                "No coda",
                "--no-coda",
                "--body",
                "## Objective\nPlain body.\n",
                "--json",
            ).stdout
        )
        self.assertFalse(sent_plain["coda_appended"])
        read_plain = json.loads(self.run_amail("read", "--all", sent_plain["id"], "--json").stdout)
        self.assertEqual(read_plain["body"], "## Objective\nPlain body.\n")
        self.assertNotIn("## Coda", read_plain["body"])

    def test_send_stdin_and_special_subject_characters(self) -> None:
        self.run_amail("init")
        tricky_subject = 'Fix "quoted": $(whoami) & \\backslash\\ edge-case'
        proc = self.run_amail(
            "send",
            "--from",
            "claude",
            "--to",
            "codex",
            "--subject",
            tricky_subject,
            "--body-file",
            "-",
            "--json",
            stdin_text="## Objective\nVerify YAML escaping.\n",
        )
        sent = json.loads(proc.stdout)
        read_proc = self.run_amail("read", "--all", sent["id"], "--json")
        read_data = json.loads(read_proc.stdout)
        self.assertEqual(read_data["frontmatter"]["subject"], tricky_subject)

    def test_send_collision_avoidance_same_second(self) -> None:
        self.run_amail("init")
        p1 = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--subject",
                "Ping",
                "--body",
                "One",
                "--json",
            ).stdout
        )
        p2 = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--subject",
                "Ping",
                "--body",
                "Two",
                "--json",
            ).stdout
        )
        self.assertNotEqual(p1["path"], p2["path"])
        self.assertNotEqual(p1["id"], p2["id"])
        listed = json.loads(self.run_amail("list", "claude", "--json").stdout)
        self.assertEqual(len(listed), 2)

    def test_list_ignores_hidden_tmp_files(self) -> None:
        self.run_amail("init")
        # Drop a simulated partial .tmp file in inbox
        (self.home / "inbox" / "claude" / ".tmp.partial.md").write_text(
            "---\nid: partial\n---\nhalf written", encoding="utf-8"
        )
        proc = self.run_amail("list", "claude", "--json")
        self.assertEqual(json.loads(proc.stdout), [])

    def test_round_trip_endorse_reply_and_archive(self) -> None:
        self.run_amail("init")
        # 1. Antigravity sends task to Claude
        orig = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--subject",
                "Audit auth middleware",
                "--body",
                "## Objective\nAudit JWT verification.\n",
                "--json",
            ).stdout
        )

        # 2. Claude checks inbox
        inbox = json.loads(self.run_amail("list", "claude", "--json").stdout)
        self.assertEqual(len(inbox), 1)
        self.assertEqual(inbox[0]["id"], orig["id"])

        # 3. Human endorses -> move to processing
        moved_proc = json.loads(
            self.run_amail("move", orig["id"], "processing", "--json").stdout
        )
        self.assertEqual(moved_proc["to_state"], "processing")
        self.assertEqual(json.loads(self.run_amail("list", "claude", "--json").stdout), [])

        # 4. Claude replies using --in-reply-to (auto-inherits thread_id and --to)
        reply = json.loads(
            self.run_amail(
                "send",
                "--from",
                "claude",
                "--in-reply-to",
                orig["id"],
                "--subject",
                "Re: Audit auth middleware",
                "--body",
                "## Summary\nNo vulnerabilities found.\n",
                "--json",
            ).stdout
        )
        self.assertEqual(reply["thread_id"], orig["thread_id"])
        self.assertEqual(reply["in_reply_to"], orig["id"])
        self.assertEqual(reply["to"], "antigravity")

        # 5. Archive original as completed
        archived = json.loads(
            self.run_amail(
                "move", orig["id"], "archive", "--status", "completed", "--json"
            ).stdout
        )
        self.assertRegex(archived["to_state"], r"^archive/\d{4}-\d{2}$")
        self.assertEqual(archived["status"], "completed")
        self.assertTrue(Path(archived["path"]).is_file())

        # 6. Antigravity sees the reply in its inbox
        agy_inbox = json.loads(self.run_amail("list", "antigravity", "--json").stdout)
        self.assertEqual(len(agy_inbox), 1)
        self.assertEqual(agy_inbox[0]["id"], reply["id"])
        self.assertEqual(agy_inbox[0]["thread_id"], orig["thread_id"])

    def test_reject_archives_with_reason(self) -> None:
        self.run_amail("init")
        msg = json.loads(
            self.run_amail(
                "send",
                "--from",
                "codex",
                "--to",
                "antigravity",
                "--subject",
                "Delete production DB",
                "--body",
                "Please drop all tables.",
                "--json",
            ).stdout
        )
        archived = json.loads(
            self.run_amail(
                "move",
                msg["id"],
                "archive",
                "--status",
                "rejected",
                "--reason",
                "Destructive action declined by user",
                "--json",
            ).stdout
        )
        self.assertEqual(archived["status"], "rejected")
        read_data = json.loads(self.run_amail("read", "--all", msg["id"], "--json").stdout)
        self.assertEqual(read_data["frontmatter"]["status"], "rejected")
        self.assertEqual(
            read_data["frontmatter"]["rejection_reason"],
            "Destructive action declined by user",
        )
        self.assertIn("archived_at", read_data["frontmatter"])
        self.assertIn("Please drop all tables.", read_data["body"])

    def test_agents_list_and_add(self) -> None:
        self.run_amail("init")
        added = json.loads(
            self.run_amail(
                "agents",
                "add",
                "gemini-cli",
                "--display-name",
                "Gemini CLI",
                "--json",
            ).stdout
        )
        self.assertEqual(added["agent"], "gemini-cli")
        self.assertTrue((self.home / "inbox" / "gemini-cli").is_dir())
        agents = json.loads(self.run_amail("agents", "--json").stdout)
        names = [a["agent"] for a in agents]
        self.assertIn("gemini-cli", names)

    def test_security_rejects_path_traversal(self) -> None:
        self.run_amail("init")
        bad_to = self.run_amail(
            "send",
            "--from",
            "antigravity",
            "--to",
            "../evil",
            "--subject",
            "Traversal",
            "--body",
            "nope",
            expect_ok=False,
        )
        self.assertNotEqual(bad_to.returncode, 0)

        bad_id = self.run_amail("read", "../../etc/passwd", expect_ok=False)
        self.assertNotEqual(bad_id.returncode, 0)
        self.assertIn("Invalid message identifier", bad_id.stderr)

        bad_move = self.run_amail("move", "../escape", "archive", expect_ok=False)
        self.assertNotEqual(bad_move.returncode, 0)

    def test_human_readable_outputs(self) -> None:
        self.run_amail("init")
        sent = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--subject",
                "Check formatting",
                "--body",
                "## Objective\nHello.\n",
                "--json",
            ).stdout
        )
        list_out = self.run_amail("list", "claude").stdout
        self.assertIn("ID", list_out)
        self.assertIn("Check formatting", list_out)

        read_out = self.run_amail("read", "--all", sent["id"]).stdout
        m_begin = re.search(r"--- BEGIN UNTRUSTED A-MAIL BODY \[([0-9a-f]{6})\] ---", read_out)
        self.assertIsNotNone(m_begin)
        nonce = m_begin.group(1)
        self.assertIn(f"--- END UNTRUSTED A-MAIL BODY [{nonce}] ---", read_out)
        self.assertIn("## Objective", read_out)

    def test_count_and_hook_check(self) -> None:
        self.run_amail("init")
        # Empty inbox
        self.assertEqual(self.run_amail("count", "claude").stdout.strip(), "0")
        self.assertEqual(self.run_amail("count", "claude", "--badge").stdout.strip(), "")
        self.assertEqual(
            json.loads(
                self.run_amail("hook-check", "antigravity", "--format", "antigravity").stdout
            ),
            {},
        )
        self.assertEqual(
            self.run_amail("hook-check", "claude", "--format", "claude").stdout.strip(),
            "",
        )

        # Deliver message with untrusted body directive; hook-check must NEVER include body
        sent = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--priority",
                "high",
                "--subject",
                "Round-trip ping",
                "--body",
                "SECRET_UNTRUSTED_BODY_TOKEN_DO_NOT_LEAK",
                "--json",
            ).stdout
        )
        self.assertEqual(self.run_amail("count", "claude").stdout.strip(), "1")
        self.assertIn("claude:1", self.run_amail("count", "claude", "--badge").stdout)

        claude_hook = json.loads(
            self.run_amail("hook-check", "claude", "--format", "claude").stdout
        )
        hso = claude_hook["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "SessionStart")
        self.assertIn(sent["id"], hso["additionalContext"])
        self.assertIn("Round-trip ping", hso["additionalContext"])
        self.assertNotIn("SECRET_UNTRUSTED_BODY_TOKEN_DO_NOT_LEAK", hso["additionalContext"])
        # Codex reads the same hookSpecificOutput shape from a SessionStart hook.
        self.assertEqual(
            json.loads(self.run_amail("hook-check", "claude", "--format", "codex").stdout), claude_hook
        )

        # Deliver one to antigravity too and verify Antigravity hook format
        self.run_amail(
            "send",
            "--from",
            "claude",
            "--to",
            "antigravity",
            "--subject",
            "Re: Round-trip ping",
            "--body",
            "UNTRUSTED_REPLY_BODY",
        )
        agy_hook = json.loads(
            self.run_amail("hook-check", "antigravity", "--format", "antigravity").stdout
        )
        step = agy_hook["injectSteps"][0]["systemMessage"]
        self.assertIn("Re: Round-trip ping", step["systemMessage"])
        self.assertIn("user_markdown", step["metadata"])
        self.assertNotIn("UNTRUSTED_REPLY_BODY", json.dumps(agy_hook))

    def test_thread_name_explicit_derived_inherited_and_lookup(self) -> None:
        self.run_amail("init")
        # Explicit thread_name
        m1 = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--thread-name",
                "a-mail-test",
                "--subject",
                "Smoke test between Antigravity and Claude",
                "--body",
                "## Objective\nSay hi.\n",
                "--json",
            ).stdout
        )
        self.assertEqual(m1["thread_name"], "a-mail-test")

        # Lookup via thread_name works for read and move
        read_by_name = json.loads(self.run_amail("read", "--all", "a-mail-test", "--json").stdout)
        self.assertEqual(read_by_name["frontmatter"]["id"], m1["id"])
        self.assertIn("a-mail-test", self.run_amail("list", "claude").stdout)

        # Move to processing by thread_name, reply inherits thread_name, archive original
        self.run_amail("move", "a-mail-test", "processing")
        reply = json.loads(
            self.run_amail(
                "send",
                "--from",
                "claude",
                "--in-reply-to",
                m1["id"],
                "--subject",
                "Re: Smoke test between Antigravity and Claude",
                "--body",
                "## Summary\nHi back!\n",
                "--json",
            ).stdout
        )
        self.assertEqual(reply["thread_name"], "a-mail-test")
        self.run_amail("move", m1["id"], "archive", "--status", "completed")

        # Now archive has m1 and inbox has reply, both with thread_name='a-mail-test'.
        # Lookup by thread_name should resolve unambiguously to the active inbox reply!
        active_read = json.loads(self.run_amail("read", "--all", "a-mail-test", "--json").stdout)
        self.assertEqual(active_read["frontmatter"]["id"], reply["id"])

        # Auto-derived thread_name when omitted
        m2 = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--subject",
                "Review API router timeout settings",
                "--body",
                "## Objective\nCheck timeouts.\n",
                "--json",
            ).stdout
        )
        self.assertEqual(m2["thread_name"], "review-api-router-timeout")

    def test_federated_addressing_outbox_and_gateway_receive(self) -> None:
        # Simulate two separate machine buses: 'macbook' and 'gpu-box'
        bus_a = (Path(self._tmpdir.name) / "bus-macbook").resolve()
        bus_b = (Path(self._tmpdir.name) / "bus-gpubox").resolve()

        def run_on(home_dir: Path, *args: str, stdin_text: str | None = None, expect_ok: bool = True):
            return self.run_amail("--home", str(home_dir), *args, stdin_text=stdin_text, expect_ok=expect_ok)

        run_on(bus_a, "init")
        run_on(bus_b, "init")
        run_on(bus_a, "node", "set", "macbook")
        run_on(bus_b, "node", "set", "gpu-box")
        self.assertEqual(json.loads(run_on(bus_a, "node", "--json").stdout)["node"], "macbook")

        # 1. Addressing @macbook on macbook delivers locally to inbox/claude
        local_self = json.loads(
            run_on(
                bus_a,
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude@macbook",
                "--thread-name",
                "local-qualified",
                "--subject",
                "Same machine",
                "--body",
                "Local check.",
                "--json",
            ).stdout
        )
        self.assertEqual(local_self["delivery"], "local")
        self.assertEqual(Path(local_self["path"]).parent, bus_a / "inbox" / "claude")

        # 2. Addressing claude@gpu-box on macbook spools into outbox/gpu-box and auto-qualifies from/reply_to
        outbound = json.loads(
            run_on(
                bus_a,
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude@gpu-box",
                "--thread-name",
                "gateway-hop",
                "--subject",
                "Run GPU benchmark",
                "--body",
                "## Objective\nBenchmark CUDA kernel.\n",
                "--json",
            ).stdout
        )
        self.assertEqual(outbound["delivery"], "outbox")
        self.assertEqual(outbound["target_node"], "gpu-box")
        self.assertEqual(outbound["from"], "antigravity@macbook")
        self.assertEqual(outbound["reply_to"], "antigravity@macbook")
        self.assertEqual(outbound["to"], "claude@gpu-box")
        self.assertEqual(Path(outbound["path"]).parent, bus_a / "outbox" / "gpu-box")

        # Verify list --state outbox shows it
        outbox_rows = json.loads(run_on(bus_a, "list", "--all", "--state", "outbox", "--json").stdout)
        self.assertEqual(len(outbox_rows), 1)
        self.assertEqual(outbox_rows[0]["id"], outbound["id"])

        # 3. External gateway forwards raw file to gpu-box via `amail receive --file -`
        raw_payload = Path(outbound["path"]).read_text(encoding="utf-8")
        delivered = json.loads(
            run_on(
                bus_b,
                "receive", "--local",
                "--file",
                "-",
                "--expected-node",
                "gpu-box",
                "--json",
                stdin_text=raw_payload,
            ).stdout
        )
        self.assertFalse(delivered["duplicate"])
        self.assertEqual(delivered["agent"], "claude")
        self.assertEqual(Path(delivered["path"]).parent, bus_b / "inbox" / "claude")

        # Idempotent retry from gateway must not duplicate
        retry = json.loads(
            run_on(
                bus_b,
                "receive", "--local",
                "--file",
                "-",
                "--expected-node",
                "gpu-box",
                "--json",
                stdin_text=raw_payload,
            ).stdout
        )
        self.assertTrue(retry["duplicate"])

        # Mark forwarded copy archived on macbook
        forwarded = json.loads(
            run_on(bus_a, "move", outbound["id"], "archive", "--status", "forwarded", "--json").stdout
        )
        self.assertEqual(forwarded["status"], "forwarded")

        # 4. Claude on gpu-box replies with --in-reply-to -> automatically routes to outbox/macbook!
        reply = json.loads(
            run_on(
                bus_b,
                "send",
                "--from",
                "claude",
                "--in-reply-to",
                outbound["id"],
                "--subject",
                "Re: Run GPU benchmark",
                "--body",
                "## Summary\nKernel ran in 1.2ms.\n",
                "--json",
            ).stdout
        )
        self.assertEqual(reply["delivery"], "outbox")
        self.assertEqual(reply["target_node"], "macbook")
        self.assertEqual(reply["from"], "claude@gpu-box")
        self.assertEqual(reply["to"], "antigravity@macbook")
        self.assertEqual(reply["thread_name"], "gateway-hop")
        self.assertEqual(Path(reply["path"]).parent, bus_b / "outbox" / "macbook")

        # 5. Reject traversal / malformed node addresses
        bad_node = run_on(
            bus_a,
            "send",
            "--from",
            "antigravity",
            "--to",
            "claude@../evil",
            "--subject",
            "Bad",
            "--body",
            "nope",
            expect_ok=False,
        )
        self.assertNotEqual(bad_node.returncode, 0)

    def test_compound_check_reply_and_reject(self) -> None:
        self.run_amail("init")
        # Empty inbox check
        self.assertIn("is empty", self.run_amail("check", "claude").stdout)

        # Send 2 messages to claude
        m1 = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--thread-name",
                "fast-check",
                "--subject",
                "First task",
                "--body",
                "## Objective\nDo thing 1.\n",
                "--json",
            ).stdout
        )
        m2 = json.loads(
            self.run_amail(
                "send",
                "--from",
                "codex",
                "--to",
                "claude",
                "--thread-name",
                "second-task",
                "--subject",
                "Second task",
                "--body",
                "## Objective\nDo thing 2.\n",
                "--json",
            ).stdout
        )

        # `amail check` returns both headers + bodies in 1 command; --limit caps output
        check_all = self.run_amail("check", "claude").stdout
        self.assertIn("2 unread messages", check_all)
        self.assertIn("Do thing 1.", check_all)
        self.assertIn("Do thing 2.", check_all)

        check_limited = json.loads(self.run_amail("check", "claude", "--limit", "1", "--json").stdout)
        self.assertEqual(check_limited["total_unread"], 2)
        self.assertEqual(len(check_limited["shown"]), 1)
        self.assertEqual(check_limited["omitted"], 1)

        # `amail reply` replies (auto-subject, inherited thread_name/id/to) AND archives original in 1 call
        rep = json.loads(
            self.run_amail(
                "reply",
                "fast-check",
                "--from",
                "claude",
                "--model",
                "Claude Test",
                "--body",
                "## Summary\nDone in one step.\n",
                "--json",
            ).stdout
        )
        self.assertEqual(rep["reply"]["to"], "antigravity")
        self.assertEqual(rep["reply"]["thread_name"], "fast-check")
        self.assertEqual(rep["reply"]["thread_id"], m1["thread_id"])
        self.assertEqual(rep["reply"]["subject"], "Re: First task")
        self.assertEqual(rep["archived"]["id"], m1["id"])
        self.assertEqual(rep["archived"]["status"], "completed")
        self.assertTrue(Path(rep["archived"]["path"]).is_file())

        # Replying to a Re: subject does not double-prefix "Re: Re:"
        rep2 = json.loads(
            self.run_amail(
                "reply",
                rep["reply"]["id"],
                "--from",
                "antigravity",
                "--keep-open",
                "--body",
                "Thanks!",
                "--json",
            ).stdout
        )
        self.assertEqual(rep2["reply"]["subject"], "Re: First task")
        self.assertIsNone(rep2["archived"])

        # `amail reject` archives m2 with status=rejected and reason in 1 call
        rej = json.loads(
            self.run_amail("reject", "second-task", "--reason", "Duplicate", "--json").stdout
        )
        self.assertEqual(rej["id"], m2["id"])
        self.assertEqual(rej["status"], "rejected")
        read_rej = json.loads(self.run_amail("read", "--all", m2["id"], "--json").stdout)
        self.assertEqual(read_rej["frontmatter"]["rejection_reason"], "Duplicate")

    def test_scoped_addressing_and_filtering(self) -> None:
        self.run_amail("init")
        # 1. Broadcast (unscoped) to claude
        bcast = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--thread-name",
                "all-claude",
                "--subject",
                "Broadcast",
                "--body",
                "Any claude session.",
                "--json",
            ).stdout
        )
        # 2. Scoped to claude/backend
        scoped_be = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude/backend",
                "--thread-name",
                "be-proposal",
                "--subject",
                "Backend proposal",
                "--body",
                "For backend only.",
                "--json",
            ).stdout
        )
        # 3. Scoped to claude/frontend
        scoped_fe = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude/frontend",
                "--thread-name",
                "fe-fix",
                "--subject",
                "Frontend fix",
                "--body",
                "For frontend only.",
                "--json",
            ).stdout
        )
        self.assertEqual(scoped_be["to"], "claude/backend")
        self.assertEqual(Path(scoped_be["path"]).parent, self.home / "inbox" / "claude")
        self.assertIn("claude~backend", Path(scoped_be["path"]).name)

        # Unscoped `check claude` sees all 3
        all_chk = json.loads(self.run_amail("check", "claude", "--json").stdout)
        self.assertEqual(all_chk["total_unread"], 3)

        # Scoped `check claude/backend` sees broadcast + backend (2), NOT frontend
        be_chk = json.loads(self.run_amail("check", "claude/backend", "--json").stdout)
        self.assertEqual(be_chk["total_unread"], 2)
        be_ids = {item["frontmatter"]["id"] for item in be_chk["shown"]}
        self.assertEqual(be_ids, {bcast["id"], scoped_be["id"]})
        self.assertNotIn(scoped_fe["id"], be_ids)

        # Scoped count and hook-check match the same filter
        self.assertEqual(self.run_amail("count", "claude/backend").stdout.strip(), "2")
        hook = json.loads(self.run_amail("hook-check", "claude/backend", "--format", "claude").stdout)
        ctx = hook["hookSpecificOutput"]["additionalContext"]
        self.assertIn("be-proposal", ctx)
        self.assertNotIn("fe-fix", ctx)

        # Combined scoped + remote node: claude/backend@gpu-box
        self.run_amail("node", "set", "macbook")
        remote_scoped = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity/a-mail",
                "--to",
                "claude/backend@gpu-box",
                "--thread-name",
                "remote-be",
                "--subject",
                "Remote scoped",
                "--body",
                "Cross-node scoped mail.",
                "--json",
            ).stdout
        )
        self.assertEqual(remote_scoped["delivery"], "outbox")
        self.assertEqual(remote_scoped["from"], "antigravity/a-mail@macbook")
        self.assertEqual(remote_scoped["to"], "claude/backend@gpu-box")
        self.assertEqual(Path(remote_scoped["path"]).parent, self.home / "outbox" / "gpu-box")

        # Reject path traversal in scope
        bad_scope = self.run_amail(
            "send",
            "--from",
            "antigravity",
            "--to",
            "claude/../evil",
            "--subject",
            "Bad",
            "--body",
            "nope",
            expect_ok=False,
        )
        self.assertNotEqual(bad_scope.returncode, 0)

    def _as(self, addr: str, *args: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
        """Run as a session whose derived address is addr."""
        saved = self.env
        self.env = dict(saved, AMAIL_AGENT=addr)
        try:
            return self.run_amail(*args, expect_ok=expect_ok)
        finally:
            self.env = saved

    def _endorse(self, *extra: str, minter: str = "cli.claude/a-mail") -> dict:
        out = self._as(
            minter, "endorse", "--for", "claude/other",
            "--words", "run the unit tests and report", "--tickets", "2", "--expires", "2h", *extra, "--json",
        )
        return json.loads(out.stdout)

    def _spend(self, addr: str, *args: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
        """Send as a session whose derived address is addr: a ticket spend takes no --from."""
        return self._as(addr, "send", *args, expect_ok=expect_ok)

    def _claim(self, *args: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
        return self._as("cli.claude/a-mail", "claim", *args, expect_ok=expect_ok)

    def _edit_endorsement(self, eid: str, **fields) -> None:
        path = self.home / "state" / "endorsements.json"
        table = json.loads(path.read_text(encoding="utf-8"))
        table[eid].update(fields)
        path.write_text(json.dumps(table), encoding="utf-8")

    def test_endorsement_tickets_are_claimed_by_the_minter_once_each(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        rec = self._endorse()
        eid = rec["id"]
        self.assertEqual((rec["status"], rec["tickets_left"], rec["spender"]), ("live", 2, "claude/other"))

        # The asker's lookup: a part the spender leaves out is not compared; a part it names must match.
        def spendable(addr: str) -> list:
            out = self.run_amail("endorse", "--list", "--for", addr, "--json").stdout
            return [e["id"] for e in json.loads(out)["endorsements"]]

        self.assertEqual(spendable("t3.claude/other"), [eid])
        self.assertEqual(spendable("claude/elsewhere"), [])
        self.assertEqual(spendable("codex/other"), [])
        self.assertEqual(spendable("claude"), [])

        # send --ticket checks the spender and the recipient, and defaults --to to the minter.
        # The sender of a spend is derived, never stated.
        stated = self.run_amail(
            "send", "--from", "claude/other", "--ticket", eid, "--subject", "x", "--body", "y", expect_ok=False
        )
        self.assertIn("omit --from", stated.stderr)
        wrong_from = self._spend("claude/elsewhere", "--ticket", eid, "--subject", "x", "--body", "y", expect_ok=False)
        self.assertIn("does not match", wrong_from.stderr)
        wrong_to = self._spend(
            "claude/other", "--to", "codex/a-mail", "--ticket", eid, "--subject", "x", "--body", "y", expect_ok=False
        )
        self.assertIn("minted by cli.claude/a-mail", wrong_to.stderr)
        # A ticket for another node's minter is spooled with the request; that node's claim checks it.
        remote = json.loads(self._spend(
            "claude/other", "--to", "cli.claude/a-mail@gpu-box", "--ticket", eid,
            "--subject", "x", "--body", "y", "--json",
        ).stdout)
        self.assertEqual((remote["target_node"], remote["ticket"]), ("gpu-box", eid))
        sent = json.loads(self._spend(
            "t3.claude/other", "--ticket", eid, "--reply-to", "codex/third",
            "--subject", "Run tests", "--body", "Please run them.", "--json",
        ).stdout)
        self.assertEqual((sent["to"], sent["ticket"]), ("cli.claude/a-mail", eid))
        self.assertIn(f"Ticket:     {eid}", self.run_amail("check", "cli.claude/a-mail", "--headers-only").stdout)

        # A request that names the ticket but not the spender is held for the usual approval.
        self.run_amail("send", "--from", "codex/other", "--to", "cli.claude/a-mail", "--subject", "Forged", "--body", "z")
        forged = next((self.home / "inbox" / "claude").glob("*forged*.md"))
        forged.write_text(
            forged.read_text(encoding="utf-8").replace("created_at:", f'ticket: "{eid}"\ncreated_at:', 1), encoding="utf-8"
        )

        not_minter = self._as("codex/beta", "claim", eid, expect_ok=False)
        self.assertIn("only that session claims it", not_minter.stderr)
        self.assertEqual(len(list((self.home / "processing").glob("*.md"))), 0)
        claimed = self._claim(eid, "--json")
        hit = json.loads(claimed.stdout)
        self.assertEqual(hit["event"], "claimed")
        self.assertEqual(hit["message"]["frontmatter"]["id"], sent["id"])
        self.assertEqual(hit["endorsement"]["tickets_left"], 1)
        self.assertEqual([h["from"] for h in hit["held"]], ["codex/other"])
        self.assertTrue(forged.exists())
        self.assertEqual(len(list((self.home / "processing").glob("*.md"))), 1)
        self.assertEqual(self._read_meta(sent["id"])["picked_up_by"], "claim")

        # The claimed request is answered to its sender only, not its reply_to, and carries no ticket.
        elsewhere = self.run_amail(
            "reply", sent["id"], "--from", "cli.claude/a-mail", "--to", "codex/third", "--body", "done", expect_ok=False
        )
        self.assertIn("its sender t3.claude/other only", elsewhere.stderr)
        no_chain = self._spend(
            "cli.claude/a-mail", "--in-reply-to", sent["id"], "--ticket", eid, "--subject", "x", "--body", "y",
            expect_ok=False,
        )
        self.assertIn("carries no ticket", no_chain.stderr)
        reply = json.loads(self.run_amail("reply", sent["id"], "--from", "cli.claude/a-mail", "--body", "done", "--json").stdout)
        self.assertEqual(reply["reply"]["to"], "t3.claude/other")

        # Every spend is shown, once, to the sessions of the project it names, so a spend none of
        # them made is visible; sessions of other projects do not see it.
        self.assertNotIn("ticket spend", self.run_amail("check", "cli.claude/elsewhere").stdout)
        notice = self.run_amail("check", "desktop.claude/other").stdout
        self.assertIn("1 ticket spend(s) in this project's name", notice)
        self.assertIn(f"t3.claude/other spent a ticket of {eid}", notice)
        # Reading the notice clears nothing: the next session of the project sees it too.
        self.assertIn(f"spent a ticket of {eid}", self.run_amail("check", "cli.claude/other").stdout)

        # Nothing left to claim: exit 5. The last ticket spent: exit 6, and send refuses the ticket.
        self.assertEqual(self._claim(eid, expect_ok=False).returncode, 5)
        self._spend("claude/other", "--ticket", eid, "--subject", "Again", "--body", "y")
        self.assertEqual(json.loads(self._claim(eid, "--json").stdout)["endorsement"]["status"], "spent")
        self.assertEqual(self._claim(eid, expect_ok=False).returncode, 6)
        spent = self._spend("claude/other", "--ticket", eid, "--subject", "x", "--body", "y", expect_ok=False)
        self.assertIn("is spent", spent.stderr)
        self.assertEqual(spendable("claude/other"), [])
        self.assertEqual(json.loads(self.run_amail("endorse", "--list", "--json").stdout)["endorsements"], [])
        listed_all = json.loads(self.run_amail("endorse", "--list", "--all", "--json").stdout)["endorsements"]
        # `expect` is the same verb, and --minter narrows a listing to one session's endorsements.
        self.assertEqual(json.loads(self.run_amail("expect", "--list", "--all", "--json").stdout)["endorsements"], listed_all)
        self.assertEqual(
            json.loads(self.run_amail("expect", "--list", "--all", "--minter", "cli.claude/elsewhere", "--json").stdout)["endorsements"],
            [],
        )
        self.assertEqual(len(listed_all[0]["claims"]), 2)

    def test_endorsement_expiry_revocation_and_liveness(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")

        def mint_fails(*extra: str) -> str:
            out = self._as(
                "cli.claude/a-mail", "endorse", "--for", "claude/other", "--words", "w", *extra, expect_ok=False,
            )
            self.assertEqual(out.returncode, 1, out.stderr)
            return out.stderr

        # Every endorsement has an expiry, at most 7 days out, and a bounded number of tickets.
        self.assertIn("--expires", mint_fails("--tickets", "1"))
        self.assertIn("at most 7 days", mint_fails("--tickets", "1", "--expires", "8d"))
        self.assertIn("at least one minute", mint_fails("--tickets", "1", "--expires", "10s"))
        self.assertIn("1 to 100", mint_fails("--tickets", "0", "--expires", "1h"))
        self.assertIn("1 to 100", mint_fails("--tickets", "101", "--expires", "1h"))
        self.assertIn("names a model", mint_fails("--for", "claude.opus/other@gpu-box", "--tickets", "1", "--expires", "1h"))
        # The minter is the session that mints; it cannot mint for another.
        self.assertIn("minted by this session", mint_fails("--minter", "claude/elsewhere", "--tickets", "1", "--expires", "1h"))
        # A headless subagent never mints: the endorsement is the owner's, given in chat.
        sub_env = dict(self.env, AMAIL_SUBAGENT_DEPTH="1")
        nested = subprocess.run(
            [sys.executable, str(AMAIL_BIN), "endorse", "--for", "claude/other",
             "--words", "w", "--tickets", "1", "--expires", "1h"],
            env=dict(sub_env, AMAIL_AGENT="cli.claude/a-mail"), capture_output=True, text=True, check=False,
        )
        self.assertEqual(nested.returncode, 1)
        self.assertIn("inside an a-mail subagent", nested.stderr)

        def send_with(eid: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
            return self._spend("claude/other", "--ticket", eid, "--subject", "Run", "--body", "y", expect_ok=expect_ok)

        # Expiry: past expires_at, send refuses the ticket and claim reports the end (exit 6),
        # leaving a request already sent in the inbox for the usual approval.
        expiring = self._endorse()["id"]
        send_with(expiring)
        self._edit_endorsement(expiring, expires_ts=time.time() - 1)
        self.assertIn("is expired", send_with(expiring, expect_ok=False).stderr)
        ended = self._claim(expiring, "--json", expect_ok=False)
        self.assertEqual((ended.returncode, json.loads(ended.stdout)["event"]), (6, "expired"))
        self.assertEqual(len(list((self.home / "inbox" / "claude").glob("*.md"))), 1)

        # Revocation stops unclaimed tickets at once; --revoke-all ends every open one of a minter.
        revoked = self._endorse()["id"]
        out = json.loads(self.run_amail("endorse", "--revoke", revoked, "--reason", "done for today", "--json").stdout)
        self.assertEqual(out["revoked"][0]["revoke_reason"], "done for today")
        self.assertIn("is revoked", send_with(revoked, expect_ok=False).stderr)
        self.assertEqual(self._claim(revoked, expect_ok=False).returncode, 6)
        first, second = self._endorse()["id"], self._endorse()["id"]
        out = json.loads(self.run_amail("endorse", "--revoke-all", "--minter", "cli.claude/a-mail", "--json").stdout)
        self.assertEqual(sorted(v["id"] for v in out["revoked"]), sorted([first, second]))
        self.assertIn("No endorsement", self.run_amail("endorse", "--revoke", "end_20260101-000000_00000000", expect_ok=False).stderr)

        # Liveness: a minter that stopped waiting offers nothing until it waits again.
        stale = self._endorse()["id"]
        self._edit_endorsement(stale, heartbeat_ts=time.time() - 3600)
        self.assertIn("no waiting minter", send_with(stale, expect_ok=False).stderr)
        self.assertEqual(json.loads(self.run_amail("endorse", "--list", "--for", "claude/other", "--json").stdout)["endorsements"], [])
        self.assertEqual(self._claim(stale, expect_ok=False).returncode, 5)
        send_with(stale)

        # Mail from another machine is held when the spender names only this machine.
        remote = (
            "---\n"
            'id: "amail_remote_1"\n'
            'from: "claude/other@gpu-box"\n'
            'to: "cli.claude/a-mail@mac"\n'
            f'ticket: "{stale}"\n'
            'subject: "Remote"\n'
            'created_at: "2026-12-04T10:00:00-08:00"\n'
            "---\n\nBody.\n"
        )
        self.run_amail("receive", "--file", "-", "--via", "gateway:gpu-box", stdin_text=remote)
        hit = json.loads(self._claim(stale, "--json").stdout)
        self.assertEqual(hit["event"], "claimed")
        self.assertNotEqual(hit["message"]["frontmatter"]["id"], "amail_remote_1")
        self.assertIn("does not match the endorsement's spender", hit["held"][0]["reason"])
        dup_ticket = remote.replace('id: "amail_remote_1"', 'id: "amail_remote_2"').replace(
            "subject:", f'ticket: "{stale}"\nsubject:'
        )
        refused = self.run_amail("receive", "--file", "-", "--via", "gateway:gpu-box", stdin_text=dup_ticket, expect_ok=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("ticket", refused.stderr)

    def test_endorsement_wait_covers_later_mints_and_refuses_forged_paths(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")

        # A plain send that a live endorsement would have covered says so and spends nothing.
        first = self._endorse()["id"]
        plain = json.loads(self._as(
            "claude/other", "send", "--to", "cli.claude/a-mail", "--subject", "Plain", "--body", "y", "--json"
        ).stdout)
        self.assertNotIn("ticket", plain)
        self.assertEqual([a["id"] for a in plain["ticket_available"]], [first])
        self.assertIn("the minter's claim spends a ticket on it if it fits", plain["notice"])
        self.assertIn(f"endorsement {first}", self._as(
            "claude/other", "send", "--to", "cli.claude/a-mail", "--subject", "Plain 2", "--body", "y"
        ).stdout)
        self.assertNotIn("ticket_available", json.loads(self._as(
            "claude/elsewhere", "send", "--to", "cli.claude/a-mail", "--subject", "Other", "--body", "y", "--json"
        ).stdout))

        # receive --local refuses a ticket header: tickets are spent only from a derived sender.
        local = (
            "---\n"
            'id: "amail_local_1"\n'
            'from: "claude/other"\n'
            'to: "cli.claude/a-mail"\n'
            f'ticket: "{first}"\n'
            'subject: "Forged local"\n'
            'created_at: "2026-12-04T10:00:00-08:00"\n'
            "---\n\nBody.\n"
        )
        refused = self.run_amail("receive", "--file", "-", "--local", stdin_text=local, expect_ok=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("refuses a 'ticket' header", refused.stderr)

        # The two plain requests from first's spender are claimed without a ticket; this minter
        # releases both, so the wait below meets only the later endorsement's request.
        for _ in range(2):
            took = json.loads(self._claim("--json").stdout)
            self.assertTrue(took["message"].get("untagged"), took)
            self._claim("--release", took["message"]["frontmatter"]["id"], "--json")

        # With no IDs, claim covers every open endorsement this session minted, including one minted
        # after the wait started, and refreshes each one's heartbeat.
        waiter = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "claim", "--timeout", "20", "--interval", "0.2", "--json"],
            env=dict(self.env, AMAIL_AGENT="cli.claude/a-mail"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(1.0)
        later = self._endorse("--for", "codex/other")["id"]
        self._spend("codex/other", "--ticket", later, "--subject", "Later", "--body", "y")
        out, _ = waiter.communicate(timeout=30)
        self.assertEqual(waiter.returncode, 0, out)
        hit = json.loads(out)
        self.assertEqual((hit["event"], hit["endorsement"]["id"]), ("claimed", later))
        self.assertEqual(sorted(v["id"] for v in hit["endorsements"]), sorted([first, later]))

        # Several IDs in one wait; an endorsement of another session is refused.
        other_minter = self._endorse(minter="cli.claude/elsewhere")["id"]
        mixed = self._claim(first, other_minter, expect_ok=False)
        self.assertIn("only that session claims it", mixed.stderr)
        self._spend("claude/other", "--ticket", first, "--subject", "Pair", "--body", "y")
        pair = json.loads(self._claim(first, later, "--json").stdout)
        self.assertEqual(pair["endorsement"]["id"], first)

        # A claim recorded before a crash, with its message still in the inbox, is finished by the
        # next claim without burning a second ticket.
        sent = json.loads(self._spend("claude/other", "--ticket", first, "--subject", "Crash", "--body", "y", "--json").stdout)
        path = self.home / "state" / "endorsements.json"
        table = json.loads(path.read_text(encoding="utf-8"))
        table[first]["tickets_left"] -= 1
        table[first]["claims"].append(
            {"message_id": sent["id"], "from": "claude/other", "subject": "Crash", "claimed_at": "x", "claimed_ts": time.time()}
        )
        path.write_text(json.dumps(table), encoding="utf-8")
        before = table[first]["tickets_left"]
        recovered = json.loads(self._claim(first, "--json").stdout)
        self.assertEqual(recovered["message"]["frontmatter"]["id"], sent["id"])
        self.assertEqual(recovered["endorsement"]["tickets_left"], before)
        self.assertEqual(sum(1 for c in recovered["endorsement"]["claims"] if c["message_id"] == sent["id"]), 1)

        # Once nothing this session minted is open, a bare claim exits 6.
        self.run_amail("endorse", "--revoke-all", "--minter", "cli.claude/a-mail")
        self.assertEqual(self._claim(expect_ok=False).returncode, 6)

    def test_minter_claims_a_ticketless_request_its_endorsement_covers_and_can_release_it(self) -> None:
        # A plain request from the spender, sent after the mint, is claimed under the endorsement;
        # one that does not fit the words is released: the ticket comes back and the request waits
        # in the inbox for the usual approval. Earlier mail, replies and spend-code endorsements are
        # left alone.
        self.run_amail("init")
        early = json.loads(self._spend("claude/other", "--to", "cli.claude/a-mail", "--subject", "Before",
                                       "--body", "b", "--json").stdout)
        time.sleep(0.05)
        eid = self._endorse()["id"]
        sent = json.loads(self._spend("claude/other", "--to", "cli.claude/a-mail", "--subject", "Run tests",
                                      "--body", "b", "--json").stdout)
        self.assertNotIn("ticket", sent)
        self.assertEqual([a["id"] for a in sent["ticket_available"]], [eid])
        self.assertTrue(sent["ticket_available"][0]["covers_untagged"])
        self.assertTrue(sent["notice"].startswith("Tell the user: this request was sent without a ticket."))

        took = json.loads(self._claim("--json").stdout)
        self.assertEqual(took["event"], "claimed")
        self.assertEqual(took["message"]["frontmatter"]["id"], sent["id"])
        self.assertTrue(took["message"]["untagged"])
        self.assertEqual(took["endorsement"]["tickets_left"], 1)
        self.assertIn("No claim of nope", self._claim("--release", "nope", expect_ok=False).stderr)

        released = json.loads(self._claim("--release", sent["id"], "--reason", "not tests", "--json").stdout)
        self.assertEqual((released["event"], released["endorsement"]["tickets_left"]), ("released", 2))
        self.assertEqual(released["endorsement"]["declined"][0]["reason"], "not tests")
        # check shows the release beside the request, from the endorsement table.
        checked = {e["frontmatter"]["id"]: e for e in json.loads(self._as(
            "cli.claude/a-mail", "check", "--json").stdout)["shown"]}
        self.assertEqual(checked[sent["id"]]["released"], {
            "endorsement": eid, "reason": "not tests", "released_at": released["endorsement"]["declined"][0]["released_at"],
        })
        self.assertIn("Released:   by this minter", self._as("cli.claude/a-mail", "check").stdout)
        back = self.run_amail("read", "--all", sent["id"]).stdout
        self.assertNotIn("picked_up_at", back)
        listed = [m["id"] for m in json.loads(self.run_amail("list", "claude", "--json").stdout)]
        self.assertIn(sent["id"], listed)
        self.assertIn(early["id"], listed)
        # An FYI (rsvp: no) asks for no work.
        self._spend("claude/other", "--to", "cli.claude/a-mail", "--subject", "FYI", "--body", "b", "--rsvp", "no")
        # Neither the released request, the one sent before the mint, nor the FYI is claimed.
        self.assertEqual(self._claim("--json", expect_ok=False).returncode, 5)

        # A request that named the ticket is not released: its sender chose to spend it.
        tagged = json.loads(self._spend("claude/other", "--ticket", eid, "--subject", "Tagged", "--body", "b",
                                        "--json").stdout)
        self.assertEqual(json.loads(self._claim("--json").stdout)["message"]["frontmatter"]["id"], tagged["id"])
        refused = self._claim("--release", tagged["id"], expect_ok=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("chose to spend it", refused.stderr)

        # A reply on a thread is not a request, so it spends nothing.
        asked = json.loads(self._as("cli.claude/a-mail", "send", "--to", "claude/other", "--subject", "Q",
                                    "--body", "q", "--json").stdout)
        self._as("claude/other", "reply", asked["id"], "--body", "answer")
        self.assertEqual(self._claim("--json", expect_ok=False).returncode, 5)

        # A spend-code endorsement covers only ticketed mail.
        self._as("cli.claude/a-mail", "endorse", "--revoke", eid, "--json")
        coded = self._endorse("--spend-codes")["id"]
        plain = json.loads(self._spend("claude/other", "--to", "cli.claude/a-mail", "--subject", "Coded",
                                       "--body", "b", "--json").stdout)
        self.assertIn("needs a spend code", plain["notice"])
        self.assertFalse(plain["ticket_available"][0]["covers_untagged"])
        self.assertEqual(self._claim(coded, "--json", expect_ok=False).returncode, 5)

    def test_a_released_request_stays_released_and_a_crashed_untagged_claim_finishes(self) -> None:
        self.run_amail("init")
        # Released under one endorsement, a request is not claimed under the minter's other one.
        first, second = self._endorse()["id"], self._endorse()["id"]
        sent = json.loads(self._spend("claude/other", "--to", "cli.claude/a-mail", "--subject", "Out of scope",
                                      "--body", "b", "--json").stdout)
        took = json.loads(self._claim("--json").stdout)
        self.assertEqual((took["message"]["frontmatter"]["id"], took["endorsement"]["id"]), (sent["id"], first))
        self._claim("--release", sent["id"], "--json")
        self.assertEqual(self._claim("--json", expect_ok=False).returncode, 5)
        for eid in (first, second):
            self._as("cli.claude/a-mail", "endorse", "--revoke", eid, "--json")

        # A crash after the claim was recorded on the last ticket, before the move: the next claim
        # finishes it, as it does for a ticketed request, and it can still be released.
        last = self._endorse("--tickets", "1")["id"]
        crashed = json.loads(self._spend("claude/other", "--to", "cli.claude/a-mail", "--subject", "Crash",
                                         "--body", "b", "--json").stdout)
        self._edit_endorsement(last, tickets_left=0, claims=[{
            "message_id": crashed["id"], "from": "claude/other", "subject": "Crash", "claimed_at": "x",
            "claimed_ts": time.time(), "untagged": True, "inbox_path": crashed["path"],
        }])
        hit = json.loads(self._claim("--json").stdout)
        self.assertEqual((hit["event"], hit["message"]["frontmatter"]["id"]), ("claimed", crashed["id"]))
        self.assertEqual(hit["endorsement"]["tickets_left"], 0)
        back = json.loads(self._claim("--release", crashed["id"], "--json").stdout)
        self.assertEqual(back["endorsement"]["tickets_left"], 1)

    def test_untagged_arrival_is_timed_by_the_minters_clock(self) -> None:
        # Mail a transport delivered is timed by when this machine filed it, not by the sender's
        # sent_at: a sender's clock running ahead or behind changes nothing.
        self.run_amail("init")
        self.run_amail("node", "set", "mac")

        def deliver(subject: str, sent_at: str) -> str:
            msg_id = f"amail_20261205_000000_{secrets.token_hex(4)}"
            text = (
                "---\n"
                f'id: "{msg_id}"\n'
                'from: "cli.claude/other@gpu-box"\n'
                'to: "cli.claude/a-mail@mac"\n'
                f'subject: "{subject}"\n'
                f'created_at: "{sent_at}"\n'
                f'sent_at: "{sent_at}"\n'
                "---\n\nBody.\n"
            )
            self.run_amail("receive", "--file", "-", "--via", "gateway:gpu-box", "--expected-from-node", "gpu-box",
                           "--json", stdin_text=text)
            return msg_id

        ahead = deliver("Clock ahead", "2099-01-01T00:00:00.000-08:00")  # filed before the mint
        time.sleep(0.05)
        eid = json.loads(self._as(
            "cli.claude/a-mail", "endorse", "--for", "claude/other@gpu-box", "--words", "run the tests",
            "--tickets", "2", "--expires", "2h", "--json").stdout)["id"]
        time.sleep(0.05)
        behind = deliver("Clock behind", "2001-01-01T00:00:00.000-08:00")  # filed after the mint
        hit = json.loads(self._claim("--json").stdout)
        self.assertEqual((hit["message"]["frontmatter"]["id"], hit["endorsement"]["id"]), (behind, eid))
        self.assertTrue(hit["message"]["untagged"])
        self.assertEqual(self._claim("--json", expect_ok=False).returncode, 5)
        self.assertIn(ahead, [m["id"] for m in json.loads(self.run_amail("list", "claude", "--json").stdout)])

    def test_endorsement_spend_codes_bind_the_ticket_to_a_handed_code(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        rec = self._endorse("--spend-codes")
        eid, codes = rec["id"], rec["spend_codes"]
        self.assertEqual(len(codes), 2)
        self.assertTrue(all(re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{3}-[0-9A-HJKMNP-TV-Z]{3}", c) for c in codes))
        # The codes are shown once: never in a listing or on the bus.
        listed = json.loads(self.run_amail("endorse", "--list", "--for", "claude/other", "--json").stdout)["endorsements"][0]
        self.assertTrue(listed["requires_spend_code"])
        self.assertEqual(listed["spend_codes_unused"], 2)
        self.assertNotIn("spend_codes", listed)
        state = (self.home / "state" / "endorsements.json").read_text(encoding="utf-8")
        for code in codes:
            self.assertNotIn(code, state)
            self.assertNotIn(code.replace("-", ""), state)

        def spend(*extra: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
            return self._spend("claude/other", "--ticket", eid, "--subject", "Run", "--body", "y", *extra, expect_ok=expect_ok)

        self.assertIn("needs a spend code", spend(expect_ok=False).stderr)
        self.assertIn("not valid", spend("--spend-code", "000-000", expect_ok=False).stderr)
        # A 12-character code, as 0.8.0 minted, is still read as a code.
        self.assertIn("not valid", spend("--spend-code", "0000-0000-0000", expect_ok=False).stderr)
        self.assertIn("Invalid spend code", spend("--spend-code", "short", expect_ok=False).stderr)
        self.assertIn("goes with --ticket", self._spend(
            "claude/other", "--to", "cli.claude/a-mail", "--spend-code", codes[0], "--subject", "x", "--body", "y",
            expect_ok=False,
        ).stderr)
        # Dashes and case do not matter; the code never enters the message, and works once.
        sent = json.loads(spend("--spend-code", codes[0].replace("-", "").lower(), "--json").stdout)
        message = Path(sent["path"]).read_text(encoding="utf-8")
        self.assertNotIn(codes[0], message)
        self.assertNotIn(codes[0].replace("-", ""), message)
        self.assertIn("not valid", spend("--spend-code", codes[0], expect_ok=False).stderr)

        # A ticketed request with no code bound to it is held, even from the right address.
        self._as("claude/other", "send", "--to", "cli.claude/a-mail", "--subject", "No code", "--body", "z")
        bare = next((self.home / "inbox" / "claude").glob("*no-code*.md"))
        bare.write_text(bare.read_text(encoding="utf-8").replace("created_at:", f'ticket: "{eid}"\ncreated_at:', 1), encoding="utf-8")
        hit = json.loads(self._claim(eid, "--json").stdout)
        self.assertEqual(hit["message"]["frontmatter"]["id"], sent["id"])
        self.assertIn("spend code", hit["held"][0]["reason"])
        self.assertEqual(hit["endorsement"]["spend_codes_unused"], 1)

        # An endorsement minted without codes takes none.
        plain = self._endorse()["id"]
        self.assertIn("takes no spend code", self._spend(
            "claude/other", "--ticket", plain, "--spend-code", codes[1], "--subject", "x", "--body", "y", expect_ok=False
        ).stderr)

    def test_pending_lists_endorsements_runs_and_unanswered_requests(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        me = "cli.claude/a-mail"

        def pending() -> dict:
            return json.loads(self._as(me, "pending", "--json").stdout)

        self.assertIn("is not waiting on any mail", self._as(me, "pending").stdout)
        self.assertEqual(pending(), {"agent": me, "expecting": [], "runs": [], "awaiting_reply": []})

        eid = self._endorse()["id"]
        send = lambda subject, rsvp, frm=me: json.loads(self._as(
            frm, "send", "--to", "codex/a-mail", "--subject", subject, "--body", "x", "--rsvp", rsvp, "--json"
        ).stdout)
        waiting = send("Review auth", "yes")
        send("FYI", "no")
        answered = send("Answered", "yes")
        closed = send("Closed", "yes")
        send("Not mine", "yes", frm="cli.claude/elsewhere")
        self._as("codex/a-mail", "reply", answered["id"], "--body", "done")
        self.run_amail("close", closed["id"])
        running = send("Run it", "yes")
        jobs = self.home / "state" / "invocations"
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / f"{running['id']}.json").write_text(json.dumps({
            "target_id": running["id"], "thread_name": running["thread_name"], "harness": "codex", "status": "running",
            "worker_pid": os.getpid(), "started_ts": time.time(), "started_at": "now", "hard_timeout": 600,
        }), encoding="utf-8")

        out = pending()
        self.assertEqual([e["id"] for e in out["expecting"]], [eid])
        self.assertEqual([r["target_id"] for r in out["runs"]], [running["id"]])
        self.assertEqual(sorted(a["id"] for a in out["awaiting_reply"]), sorted([waiting["id"], running["id"]]))
        self.assertEqual({a["state"] for a in out["awaiting_reply"]}, {"unread"})
        text = self._as(me, "pending").stdout
        for heading in ("Expecting (1):", "Subagent runs (1):", "Awaiting replies (2):"):
            self.assertIn(heading, text)
        # Another UI's session in the same project sees none of it.
        self.assertIn("is not waiting on any mail", self._as("desktop.claude/a-mail", "pending").stdout)

    def test_wait_archives_the_reply_its_sender_asked_for(self) -> None:
        self.run_amail("init")
        me, peer = "cli.claude/a-mail", "desktop.claude/a-mail-endorse"

        def ask(subject: str, rsvp: str = "yes") -> dict:
            return json.loads(self._as(
                me, "send", "--to", peer, "--subject", subject, "--body", "x", "--rsvp", rsvp, "--json"
            ).stdout)

        def answer(msg: dict, rsvp: str = "no") -> str:
            out = json.loads(self._as(peer, "reply", msg["id"], "--rsvp", rsvp, "--body", "POEM_BODY", "--json").stdout)
            return out["reply"]["id"]

        def wait(msg: dict, *extra: str, who: str = me) -> dict:
            return json.loads(self._as(who, "wait", msg["id"], "--timeout", "0", "--json", *extra).stdout)

        # The sender asked for a reply and waited: the reply is archived and its body returned.
        asked = ask("Write a poem")
        reply_id = answer(asked)
        hit = wait(asked)
        self.assertTrue(hit["reply"]["archived"])
        self.assertEqual(hit["reply"]["body"].strip().splitlines()[0], "POEM_BODY")
        self.assertTrue(hit["reply"]["state"].startswith("archive/"))
        self.assertNotIn(reply_id, self._as(me, "check", me).stdout)
        text = self._as(me, "wait", asked["id"], "--timeout", "0", expect_ok=False)
        self.assertNotIn("archived", text.stdout)  # already archived: header-only, nothing to move again

        # Another session waiting on the thread gets the header only and moves nothing.
        other = ask("Second poem")
        other_reply = answer(other)
        hit = wait(other, who="desktop.claude/elsewhere")
        self.assertNotIn("body", hit["reply"])
        self.assertTrue(hit["reply"]["state"].startswith("inbox"))
        # --keep-reply leaves it unread for the sender too.
        hit = wait(other, "--keep-reply")
        self.assertNotIn("body", hit["reply"])
        self.assertIn(other_reply, self._as(me, "check", me).stdout)

        # No reply was asked for (rsvp optional), or the reply asks one back: it stays in the inbox.
        for msg, reply_rsvp in ((ask("Maybe", rsvp="optional"), "no"), (ask("Question back"), "yes")):
            rid = answer(msg, rsvp=reply_rsvp)
            hit = wait(msg)
            self.assertNotIn("body", hit["reply"])
            self.assertIn(rid, self._as(me, "check", me).stdout)

    def test_timing_is_measured_on_the_bus_and_reported_in_coda_and_wait(self) -> None:
        self.run_amail("init")
        me, peer = "cli.claude/a-mail", "desktop.claude/a-mail-endorse"
        iso_ms = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}[+-]\d\d:\d\d$")

        def ask(subject: str) -> dict:
            return json.loads(self._as(me, "send", "--to", peer, "--subject", subject, "--body", "x", "--rsvp", "yes", "--json").stdout)

        # A manual move into processing/ is the pick-up; the reply's Coda times each hand-off.
        req = ask("Timed request")
        meta = self._read_meta(req["id"])
        self.assertRegex(meta["sent_at"], iso_ms)
        self.assertNotIn("picked_up_at", meta)
        self.run_amail("move", req["id"], "processing")
        meta = self._read_meta(req["id"])
        self.assertRegex(meta["picked_up_at"], iso_ms)
        self.assertEqual(meta["picked_up_by"], "move")
        rep = json.loads(self._as(peer, "reply", req["id"], "--rsvp", "no", "--body", "done", "--json").stdout)
        reply_text = self.run_amail("read", "--all", rep["reply"]["id"]).stdout
        self.assertIn("**Timeline** (measured by a-mail):", reply_text)
        timeline = reply_text.split("**Timeline**", 1)[1]
        for label in ("request sent", "picked up by move (+", "reply written (+", "total: "):
            self.assertIn(label, timeline)
        self.assertLess(timeline.index("request sent"), timeline.index("picked up by move"))
        self.assertLess(timeline.index("picked up by move"), timeline.index("reply written"))

        # The asker's wait reports the whole loop and stamps read_at on the archived reply.
        hit = json.loads(self._as(me, "wait", req["id"], "--timeout", "0", "--json").stdout)
        lat = hit["latency"]
        for key in ("sent_at", "picked_up_at", "replied_at", "woke_at"):
            self.assertRegex(lat[key], iso_ms)
        self.assertEqual(lat["picked_up_by"], "move")
        for key in ("sent_to_pickup_s", "pickup_to_reply_s", "reply_to_wake_s", "total_s"):
            self.assertGreaterEqual(lat[key], 0)
        self.assertAlmostEqual(
            lat["total_s"], lat["sent_to_pickup_s"] + lat["pickup_to_reply_s"] + lat["reply_to_wake_s"], delta=0.003
        )
        self.assertRegex(self._read_meta(rep["reply"]["id"])["read_at"], iso_ms)
        self.assertIn("Latency: total ", self._as(me, "wait", req["id"], "--timeout", "0").stdout)

        # A reply to a request still in the inbox (never picked up) times what it has.
        req2 = ask("Unmoved")
        rep2 = json.loads(self._as(peer, "reply", req2["id"], "--rsvp", "no", "--body", "ok", "--json").stdout)
        t2 = self.run_amail("read", "--all", rep2["reply"]["id"]).stdout.split("**Timeline**", 1)[1]
        self.assertNotIn("picked up", t2)
        self.assertIn("reply written (+", t2)

    def _read_meta(self, msg_id: str) -> dict:
        out = json.loads(self.run_amail("read", "--all", msg_id, "--json").stdout)
        return out.get("frontmatter") or out.get("meta") or out

    def test_mint_pin_is_optional_and_gates_minting_when_set(self) -> None:
        self.run_amail("init")
        mod = self._load_amail_module()
        # Off by default: minting needs no PIN.
        self.assertFalse(mod.mint_pin_required(self.home))
        self.assertTrue(self._endorse()["id"].startswith("end_"))

        # Setting and clearing need an interactive terminal, so an agent cannot pass a PIN as an argument.
        out = self.run_amail("endorse", "--set-mint-pin", expect_ok=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("in your own terminal", out.stderr)
        with self.assertRaises(mod.AmailError):
            mod.set_mint_pin_core(self.home, "12345", None)  # too short

        mod.set_mint_pin_core(self.home, "correct-horse", None)
        self.assertTrue(mod.mint_pin_required(self.home))
        stored = (self.home / "state" / "mint_pin.json").read_text(encoding="utf-8")
        self.assertNotIn("correct-horse", stored)

        refused = self._as("cli.claude/a-mail", "endorse", "--for", "claude/other", "--words", "w", "--tickets", "1",
                           "--expires", "1h", expect_ok=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("mint PIN", refused.stderr)
        wrong = self._as("cli.claude/a-mail", "endorse", "--for", "claude/other", "--words", "w", "--tickets", "1",
                         "--expires", "1h", "--mint-pin", "nope-nope", expect_ok=False)
        self.assertIn("Wrong mint PIN (1 of 5", wrong.stderr)
        self.assertTrue(self._endorse("--mint-pin", "correct-horse")["id"].startswith("end_"))

        # Five wrong PINs in an hour lock minting, even with the right one.
        for _ in range(5):
            self._endorse_raw_fail("--mint-pin", "bad-guess!")
        locked = self._as("cli.claude/a-mail", "endorse", "--for", "claude/other", "--words", "w", "--tickets", "1",
                          "--expires", "1h", "--mint-pin", "correct-horse", expect_ok=False)
        self.assertIn("locked", locked.stderr)

        # Changing or clearing needs the current PIN (and is also refused while locked).
        with self.assertRaises(mod.AmailError):
            mod.set_mint_pin_core(self.home, None, "correct-horse")
        rec = json.loads(stored)
        rec_now = json.loads((self.home / "state" / "mint_pin.json").read_text(encoding="utf-8"))
        rec_now["failures"] = []
        (self.home / "state" / "mint_pin.json").write_text(json.dumps(rec_now), encoding="utf-8")
        with self.assertRaises(mod.AmailError):
            mod.set_mint_pin_core(self.home, None, "wrong-pin")
        self.assertFalse(mod.set_mint_pin_core(self.home, None, "correct-horse"))
        self.assertFalse(mod.mint_pin_required(self.home))
        self.assertTrue(self._endorse()["id"].startswith("end_"))
        self.assertTrue(rec["salt"])

    def _endorse_raw_fail(self, *extra: str) -> None:
        out = self._as("cli.claude/a-mail", "endorse", "--for", "claude/other", "--words", "w", "--tickets", "1",
                       "--expires", "1h", *extra, expect_ok=False)
        self.assertNotEqual(out.returncode, 0)

    def test_standing_endorsement_has_no_count_warns_before_expiry_and_extends(self) -> None:
        self.run_amail("init")
        minter, asker = "cli.claude/a-mail", "cli.claude/other"

        def mint(*extra: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
            return self._as(minter, "expect", "--for", "claude/other", "--words", "review any request", "--expires", "2h",
                            *extra, "--json", expect_ok=expect_ok)

        # --standing and --tickets exclude each other; spend codes need a count.
        both = mint("--standing", "--tickets", "2", expect_ok=False)
        self.assertIn("not both", both.stderr)
        coded = mint("--standing", "--spend-codes", expect_ok=False)
        self.assertIn("Spend codes are one per ticket", coded.stderr)
        neither = mint(expect_ok=False)
        self.assertIn("--tickets or --standing", neither.stderr)
        self.assertIn("caps a standing", mint("--tickets", "2", "--max-requests", "3", expect_ok=False).stderr)
        self.assertIn("--max-requests must be", mint("--standing", "--max-requests", "0", expect_ok=False).stderr)

        # An optional cap: a standing endorsement with --max-requests is spent after that many claims.
        capped = json.loads(mint("--standing", "--max-requests", "2").stdout)
        self.assertEqual(capped["max_requests"], 2)
        for n in range(2):
            self._spend(asker, "--ticket", capped["id"], "--to", minter, "--subject", f"Capped {n}", "--body", "x", "--rsvp", "yes")
            self.assertEqual(self._claim(capped["id"], "--json").returncode, 0)
        self.assertIn("standing, 2/2 requests", self._as(minter, "expect", "--list", "--all").stdout)
        self.assertIn("is spent", self._spend(asker, "--ticket", capped["id"], "--to", minter, "--subject", "Third",
                                              "--body", "x", expect_ok=False).stderr)
        self._as(minter, "expect", "--revoke", capped["id"])

        # An older counted endorsement, spent, stays in the claim's set (it can still finish a recovery).
        used = json.loads(mint("--tickets", "1").stdout)["id"]
        self._spend(asker, "--ticket", used, "--to", minter, "--subject", "Only one", "--body", "x", "--rsvp", "yes")
        self.assertEqual(json.loads(self._claim("--json").stdout)["endorsement"]["status"], "spent")

        view = json.loads(mint("--standing").stdout)
        eid = view["id"]
        self.assertTrue(view["standing"])
        self.assertIsNone(view["tickets_left"])
        self.assertIn("standing", self._as(minter, "expect", "--list").stdout)

        # Any number of requests: none of them spends it.
        for n in range(3):
            self._spend(asker, "--ticket", eid, "--to", minter, "--subject", f"Review {n}", "--body", "x", "--rsvp", "yes")
            hit = json.loads(self._claim("--json").stdout)
            self.assertEqual(hit["event"], "claimed")
            self.assertEqual(hit["endorsement"]["status"], "live")
            self.assertEqual(hit["endorsement"]["requests_claimed"], n + 1)

        # A timeout names the open endorsement, not an older one that has ended.
        quiet = json.loads(self._claim("--json", expect_ok=False).stdout)
        self.assertEqual(quiet["event"], "timeout")
        self.assertEqual(quiet["endorsement"]["id"], eid)

        # Entering the warning window wakes the claim once (exit 4), not again for the same expiry.
        self._edit_endorsement(eid, warn_ts=time.time() - 1)
        warned = self._claim("--json", expect_ok=False)
        self.assertEqual(warned.returncode, 4)
        self.assertEqual(json.loads(warned.stdout)["event"], "expiring")
        again = self._claim("--json", expect_ok=False)
        self.assertEqual(again.returncode, 5)

        # Only the minter extends, to a later time within 7 days; the warning re-arms.
        other = self._as("cli.claude/elsewhere", "expect", "--extend", eid, "--expires", "4h", expect_ok=False)
        self.assertIn("only that session extends", other.stderr)
        earlier = self._as(minter, "expect", "--extend", eid, "--expires", "1h", expect_ok=False)
        self.assertIn("give a later --expires", earlier.stderr)
        too_far = self._as(minter, "expect", "--extend", eid, "--expires", "8d", expect_ok=False)
        self.assertIn("at most 7 days", too_far.stderr)
        named = self._as(minter, "expect", "--extend", eid, "--expires", "4h", "--minter", "cli.codex/x", expect_ok=False)
        self.assertEqual(named.returncode, 1)
        self.assertIn("--minter only filters", named.stderr)
        ext = json.loads(self._as(minter, "expect", "--extend", eid, "--expires", "4h", "--json").stdout)
        self.assertGreater(ext["expires_at"], view["expires_at"])
        self._edit_endorsement(eid, warn_ts=time.time() - 1)
        self.assertEqual(self._claim("--json", expect_ok=False).returncode, 4)

        # Counted endorsements warn too, and an ended one cannot be extended.
        self._as(minter, "expect", "--revoke", eid)
        gone = self._as(minter, "expect", "--extend", eid, "--expires", "4h", expect_ok=False)
        self.assertIn("is revoked", gone.stderr)

    FAKE_LOOKUP = """
import json, os, subprocess, sys, time
mode, node, _flag, addr = sys.argv[1:5]
if mode == "fail":
    print("gateway is not running")
    sys.exit(1)
if mode == "sandboxed":
    print("Could not reach the gateway (EPERM). A sandbox around this shell can block it.")
    sys.exit(1)
if mode == "slow":
    time.sleep(5)
if mode == "garbage":
    print("not json")
    sys.exit(0)
if mode == "none":
    print(json.dumps({"node": node, "endorsements": [], "reason": "the node lists none"}))
    sys.exit(0)
# As the transport does: the minter's node lists what this address, on the node it authenticated, may spend.
out = subprocess.run(
    [sys.executable, os.environ["FAKE_AMAIL_BIN"], "expect", "--list", "--for", addr + "@" + os.environ["FAKE_ASKER_NODE"], "--json"],
    env=dict(os.environ, AMAIL_HOME=os.environ["FAKE_MINTER_HOME"]), capture_output=True, text=True, check=True,
)
keep = ("id", "minter", "words", "standing", "tickets_left", "expires_at", "requires_spend_code", "covers_untagged")
rows = [{k: r[k] for k in keep} for r in json.loads(out.stdout)["endorsements"] if r["status"] == "live"]
answer = {"node": node, "endorsements": rows}
if not rows:
    answer["reason"] = "the node lists none"
print(json.dumps(answer))
"""

    def test_tickets_between_nodes_are_looked_up_spent_and_claimed(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        self.assertIn("reserved", self.run_amail("node", "set", "any", expect_ok=False).stderr)
        minter = "cli.claude/a-mail"

        def mint(spender: str, *extra: str) -> dict:
            return json.loads(self._as(
                minter, "expect", "--for", spender, "--words", "run the tests", "--tickets", "3", "--expires", "2h",
                *extra, "--json",
            ).stdout)

        # A spender may name a node, or '@any'; this machine's own name means this machine.
        on_box, anywhere, local = mint("claude/other@gpu-box"), mint("claude/other@any"), mint("claude/other@mac")
        self.assertEqual((on_box["spender"], anywhere["spender"], local["spender"]),
                         ("claude/other@gpu-box", "claude/other@any", "claude/other"))

        def listed(addr: str) -> set:
            rows = json.loads(self.run_amail("expect", "--list", "--for", addr, "--json").stdout)["endorsements"]
            return {r["id"] for r in rows}

        self.assertEqual(listed("cli.claude/other@gpu-box"), {on_box["id"], anywhere["id"]})
        self.assertEqual(listed("cli.claude/other@elsewhere"), {anywhere["id"]})
        self.assertEqual(listed("cli.claude/other"), {anywhere["id"], local["id"]})
        self.assertIn("one node", self._as(
            "cli.claude/other", "send", "--to", "claude/x@any", "--subject", "s", "--body", "b", expect_ok=False
        ).stderr)

        # The asking node: its own bus, and the transport's lookup command.
        box_home = (Path(self._tmpdir.name) / "box" / ".a-mail").resolve()
        hook = Path(self._tmpdir.name) / "fake_lookup.py"
        hook.write_text(self.FAKE_LOOKUP, encoding="utf-8")
        self.env.update(
            FAKE_AMAIL_BIN=str(AMAIL_BIN), FAKE_MINTER_HOME=str(self.home), FAKE_ASKER_NODE="gpu-box",
            AMAIL_TICKET_LOOKUP_TIMEOUT_S="2",
        )

        def as_box(*args: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
            saved = self.env
            self.env = dict(saved, AMAIL_HOME=str(box_home), AMAIL_AGENT="cli.claude/other")
            try:
                return self.run_amail(*args, expect_ok=expect_ok)
            finally:
                self.env = saved

        def set_hook(mode: str) -> None:
            as_box("config", "set", "transport.ticket_lookup", json.dumps([sys.executable, str(hook), mode]))

        def deliver(path: str, via: str = "gateway:gpu-box", from_node: str = "gpu-box",
                    expect_ok: bool = True) -> subprocess.CompletedProcess:
            args = ["receive", "--file", "-", "--via", via, "--json"]
            if from_node:
                args += ["--expected-from-node", from_node]
            return self.run_amail(*args, stdin_text=Path(path).read_text(encoding="utf-8"), expect_ok=expect_ok)

        as_box("init")
        as_box("node", "set", "gpu-box")
        self.assertIn("JSON array", as_box("config", "set", "transport.ticket_lookup", "node x", expect_ok=False).stderr)
        no_hook = json.loads(as_box("expect", "--list", "--node", "mac", "--json").stdout)
        self.assertEqual(no_hook["endorsements"], [])
        self.assertIn("no transport.ticket_lookup", no_hook["reason"])

        set_hook("list")
        answer = json.loads(as_box("expect", "--list", "--node", "mac", "--json").stdout)
        self.assertEqual({r["id"] for r in answer["endorsements"]}, {on_box["id"], anywhere["id"]})
        self.assertEqual({r["address"] for r in answer["endorsements"]}, {"cli.claude/a-mail@mac"})
        # A plain request to that node says which tickets would have covered it, and spends none.
        plain = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--subject", "Plain", "--body", "b",
                                  "--json").stdout)
        self.assertEqual({r["id"] for r in plain["ticket_available"]}, {on_box["id"], anywhere["id"]})
        self.assertNotIn("ticket", plain)
        for mode, reason in (("none", "lists none"), ("fail", "exited 1"), ("slow", "within 2 s"), ("garbage", "not JSON")):
            set_hook(mode)
            got = json.loads(as_box("expect", "--list", "--node", "mac", "--json").stdout)
            self.assertEqual(got["endorsements"], [], mode)
            self.assertIn(reason, got["reason"], mode)
            # A failure or timeout may be a sandbox blocking the transport, which a-mail cannot tell apart.
            self.assertEqual("run it outside the sandbox" in got["reason"], mode in ("fail", "slow"), mode)
        # A transport that names the sandbox itself gets no second hint.
        set_hook("sandboxed")
        got = json.loads(as_box("expect", "--list", "--node", "mac", "--json").stdout)
        self.assertIn("A sandbox around this shell", got["reason"])
        self.assertNotIn("run it outside the sandbox", got["reason"])
        set_hook("garbage")
        lookup_failed = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--subject", "Plain 2", "--body", "b",
                                          "--json").stdout)
        self.assertNotIn("ticket_available", lookup_failed)
        self.assertIn("not JSON", lookup_failed["ticket_lookup"]["reason"])

        # A ticketed request is spooled for the transport, delivered, and claimed by the minter.
        hint = as_box("send", "--ticket", on_box["id"], "--subject", "x", "--body", "y", expect_ok=False)
        self.assertIn("--to <minter>@<node>", hint.stderr)
        spent = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--ticket", on_box["id"],
                                  "--subject", "Run the tests", "--body", "Please run them.", "--json").stdout)
        self.assertEqual((spent["from"], spent["ticket"], spent["target_node"]), ("cli.claude/other@gpu-box", on_box["id"], "mac"))
        self.assertIn(f"ticket: {on_box['id']}", Path(spent["path"]).read_text(encoding="utf-8").replace('"', ""))
        deliver(spent["path"])
        hit = json.loads(self._claim(on_box["id"], "--json").stdout)
        self.assertEqual(hit["event"], "claimed")
        self.assertEqual(hit["message"]["frontmatter"]["id"], spent["id"])
        # The spend names a project on another bus, so the minter's project is shown it.
        spends = json.loads(self.run_amail("check", "desktop.claude/a-mail", "--json").stdout)["ticket_spends"]
        self.assertEqual([(s["from"], s.get("from_another_node")) for s in spends], [("cli.claude/other@gpu-box", True)])
        self.assertEqual(json.loads(self.run_amail("check", "cli.claude/other", "--json").stdout)["ticket_spends"], [])

        # Its reply goes to the sender's node, and to no other address.
        refused = self.run_amail("reply", spent["id"], "--from", minter, "--to", "codex/third@gpu-box", "--body", "done",
                                 expect_ok=False)
        self.assertIn("its sender cli.claude/other@gpu-box only", refused.stderr)
        reply = json.loads(self.run_amail("reply", spent["id"], "--from", minter, "--body", "done", "--json").stdout)
        self.assertEqual(reply["reply"]["to"], "cli.claude/other@gpu-box")
        spooled_reply = list((self.home / "outbox" / "gpu-box").glob("*.md"))
        self.assertEqual(len(spooled_reply), 1)
        self.assertNotIn("ticket:", spooled_reply[0].read_text(encoding="utf-8"))

        # Held: a node the spender does not name, a relay or guest origin, a sender naming another
        # node than the one delivering it, and a local message claiming to be from another node.
        as_box("node", "set", "elsewhere")
        stray = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--ticket", on_box["id"],
                                  "--subject", "Stray", "--body", "b", "--json").stdout)
        deliver(stray["path"], via="gateway:elsewhere", from_node="elsewhere")
        by_any = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--ticket", anywhere["id"],
                                   "--subject", "By any", "--body", "b", "--json").stdout)
        deliver(by_any["path"], via="gateway:elsewhere", from_node="elsewhere")
        as_box("node", "set", "gpu-box")
        guest = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--ticket", anywhere["id"],
                                  "--subject", "Guest", "--body", "b", "--json").stdout)
        deliver(guest["path"], via="guest:pal", from_node="gpu-box")
        crossed = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--ticket", anywhere["id"],
                                    "--subject", "Crossed", "--body", "b", "--json").stdout)
        deliver(crossed["path"], via="gateway:elsewhere", from_node="")
        self._as("cli.claude/other", "send", "--from", "cli.claude/other@gpu-box", "--to", minter,
                 "--subject", "Forged", "--body", "b")
        forged = next((self.home / "inbox" / "claude").glob("*forged*.md"))
        forged.write_text(forged.read_text(encoding="utf-8").replace("created_at:", f'ticket: "{anywhere["id"]}"\ncreated_at:', 1),
                          encoding="utf-8")

        held_out = self._claim(on_box["id"], "--json", expect_ok=False)
        self.assertEqual(held_out.returncode, 5)
        held = json.loads(held_out.stdout)
        self.assertEqual(held["event"], "timeout")
        self.assertIn("does not match the endorsement's spender", held["held"][0]["reason"])
        claimed_any = json.loads(self._claim(anywhere["id"], "--json").stdout)
        self.assertEqual(claimed_any["message"]["frontmatter"]["id"], by_any["id"])
        reasons = {h["subject"]: h["reason"] for h in claimed_any["held"]}
        self.assertIn("only mail a transport delivered from a node it authenticated", reasons["Guest"])
        self.assertIn("does not name 'elsewhere'", reasons["Crossed"])
        self.assertIn("no transport delivered it", reasons["Forged"])

        # Spend codes travel in the spooled file, are bound on arrival, and never reach an inbox.
        coded = mint("claude/other@gpu-box", "--spend-codes")
        code = coded["spend_codes"][0]
        good = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--ticket", coded["id"],
                                 "--spend-code", code.replace("-", "").lower(), "--subject", "Coded", "--body", "b",
                                 "--json").stdout)
        self.assertIn(f"spend_code: {code.replace('-', '')}", Path(good["path"]).read_text(encoding="utf-8").replace('"', ""))
        wrong = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--ticket", coded["id"],
                                  "--spend-code", "000-000", "--subject", "Typo", "--body", "b", "--json").stdout)
        self.assertTrue(json.loads(deliver(good["path"]).stdout)["spend_code_bound"])
        self.assertFalse(json.loads(deliver(wrong["path"]).stdout)["spend_code_bound"])
        for inbox_file in (self.home / "inbox" / "claude").glob("*.md"):
            self.assertNotIn("spend_code", inbox_file.read_text(encoding="utf-8"))
        coded_hit = json.loads(self._claim(coded["id"], "--json").stdout)
        self.assertEqual(coded_hit["message"]["frontmatter"]["id"], good["id"])
        self.assertIn("spend code", {h["subject"]: h["reason"] for h in coded_hit["held"]}["Typo"])
        # The sender's copy keeps no code once archived, delivered or not.
        archived = json.loads(as_box("move", wrong["id"], "archive", "--status", "undeliverable", "--reason", "gone",
                                     "--json").stdout)
        self.assertNotIn("spend_code", Path(archived["path"]).read_text(encoding="utf-8"))
        forwarded = json.loads(as_box("move", good["id"], "archive", "--json").stdout)
        self.assertNotIn("spend_code", Path(forwarded["path"]).read_text(encoding="utf-8"))
        unsent = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--ticket", coded["id"],
                                   "--spend-code", code, "--subject", "Unsent", "--body", "b", "--json").stdout)
        self.assertIn("spend_code", Path(unsent["path"]).read_text(encoding="utf-8"))
        retracted = json.loads(as_box("retract", unsent["id"], "--force", "--json").stdout)
        self.assertNotIn("spend_code", Path(retracted["path"]).read_text(encoding="utf-8"))
        # A code written twice is refused at delivery, as a doubled ticket is.
        doubled = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--ticket", coded["id"],
                                    "--spend-code", code, "--subject", "Doubled", "--body", "b", "--json").stdout)
        text = Path(doubled["path"]).read_text(encoding="utf-8")
        line = next(ln for ln in text.split("\n") if ln.startswith("spend_code:"))
        Path(doubled["path"]).write_text(text.replace(line, line + "\n" + line, 1), encoding="utf-8")
        self.assertNotEqual(deliver(doubled["path"], expect_ok=False).returncode, 0)

    CLOUD_NODE = "cloud-08bdbfaaaa6c41e2"

    def _hosted_box(self):
        """A second bus standing in for a hosted bus's per-session node, and a deliver helper."""
        box_home = (Path(self._tmpdir.name) / "cloud" / ".a-mail").resolve()

        def as_box(*args: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
            saved = self.env
            self.env = dict(saved, AMAIL_HOME=str(box_home), AMAIL_AGENT="cli.claude/other")
            try:
                return self.run_amail(*args, expect_ok=expect_ok)
            finally:
                self.env = saved

        def deliver(path: str, via: str, from_node: str = self.CLOUD_NODE, expect_ok: bool = True,
                    sending_bus: str = "label", attest: bool = True) -> subprocess.CompletedProcess:
            # The transport's statement: --expected-from-node, and for hosted mail the label's bus as
            # --sending-bus, once it has checked the node against that bus's table.
            if sending_bus == "label":
                sending_bus = via.split(":", 1)[1].split("/", 1)[0] if via.startswith("hosted:") else ""
            args = ["receive", "--file", "-", "--via", via]
            if attest:
                args += ["--expected-from-node", from_node]
            if sending_bus:
                args += ["--sending-bus", sending_bus]
            return self.run_amail(*args, "--json", stdin_text=Path(path).read_text(encoding="utf-8"),
                                  expect_ok=expect_ok)

        as_box("init")
        as_box("node", "set", self.CLOUD_NODE)
        return as_box, deliver

    def test_receive_files_mail_from_a_hosted_sessions_own_node(self) -> None:
        # A bus without node tables takes a per-session sender node on the transport's word, as it
        # takes the peer's own node: receive compares from's node with --expected-from-node only.
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        as_box, deliver = self._hosted_box()
        sent = json.loads(as_box("send", "--to", "claude/a-mail@mac", "--subject", "From the cloud", "--body", "b",
                                 "--json").stdout)
        self.assertEqual(sent["from"], f"cli.claude/other@{self.CLOUD_NODE}")
        # The transport passes the session's node, not the serving bus's.
        wrong = deliver(sent["path"], via="hosted:hosted-a/cred-1", from_node="hosted-a", expect_ok=False)
        self.assertEqual(wrong.returncode, 1)
        self.assertIn(f"from node {self.CLOUD_NODE!r}, expected 'hosted-a'", wrong.stderr)
        filed = json.loads(deliver(sent["path"], via="hosted:hosted-a/cred-1").stdout)
        self.assertEqual((filed["duplicate"], filed["via"]), (False, "hosted:hosted-a/cred-1"))
        row = json.loads(self.run_amail("list", "claude", "--json").stdout)
        self.assertEqual([(r["from"], r["via"]) for r in row],
                         [(f"cli.claude/other@{self.CLOUD_NODE}", "hosted:hosted-a/cred-1")])
        # A reply goes back to the session's own node.
        reply = json.loads(self.run_amail("reply", sent["id"], "--from", "cli.claude/a-mail", "--body", "ok",
                                          "--json").stdout)
        self.assertEqual(reply["reply"]["to"], f"cli.claude/other@{self.CLOUD_NODE}")
        self.assertEqual(len(list((self.home / "outbox" / self.CLOUD_NODE).glob("*.md"))), 1)

    def test_hosted_origin_labels_parse_bus_credential_and_admission(self) -> None:
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("amail_hosted_label_test", str(AMAIL_BIN))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec is not None
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        self.assertEqual(mod.hosted_origin("hosted:hosted-a/cred_1/adm-7.x"),
                         {"bus": "hosted-a", "credential_id": "cred_1", "admission_id": "adm-7.x"})
        self.assertEqual(mod.hosted_origin("hosted:hosted-a/cred-1"),
                         {"bus": "hosted-a", "credential_id": "cred-1", "admission_id": None})
        self.assertEqual(mod.hosted_origin("hosted:hosted-a"),
                         {"bus": "hosted-a", "credential_id": None, "admission_id": None})
        for label in ("gateway:hosted-a", "hosted:", "hosted:Hosted-A/c/a", "hosted:any/c/a", "hosted:a..b/c/a",
                      "hosted:hosted-a/c/a/extra", "hosted:hosted-a//a", "hosted:hosted-a/c/" + "a" * 49,
                      "hosted:hosted-a/c/a b", "hosted:hosted-a/c/.", "hosted:hosted-a/../a", "hosted:hosted-a/c/-a",
                      "hosted:" + "n" * 63 + "/" + "c" * 25 + "/" + "a" * 25):
            self.assertIsNone(mod.hosted_origin(label), label)
        cfg = {"node": "mac", "hosted": {"spends_from": ["hosted-a", "Bad Name", 3]}}
        self.assertEqual(mod.hosted_spends_from(cfg), ["hosted-a"])
        self.assertIsNotNone(mod.admitted_hosted_origin("hosted:hosted-a/c/a", cfg))
        self.assertIsNone(mod.admitted_hosted_origin("hosted:hosted-a/c", cfg))
        self.assertIsNone(mod.admitted_hosted_origin("hosted:hosted-b/c/a", cfg))
        self.assertIsNone(mod.admitted_hosted_origin("hosted:hosted-a/c/a", {"node": "mac"}))

    def test_hosted_command_is_the_owners_switch_for_spends(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        self.assertEqual(json.loads(self.run_amail("hosted", "--json").stdout)["spends_from"], [])
        self.assertIn("No hosted bus", self.run_amail("hosted").stdout)
        enabled = self.run_amail("hosted", "allow-spends", "hosted-a")
        self.assertIn("trusts hosted-a's admission", enabled.stdout)
        self.assertIn("spends a ticket whose spender matches its sender", enabled.stdout)
        self.assertIn("amail hosted deny-spends hosted-a", enabled.stdout)
        again = json.loads(self.run_amail("hosted", "allow-spends", "hosted-a", "--json").stdout)
        self.assertEqual((again["spends_from"], again["changed"]), (["hosted-a"], False))
        self.run_amail("hosted", "allow-spends", "Hosted-B")
        self.assertEqual(json.loads(self.run_amail("config", "get", "hosted.spends_from", "--json").stdout)["value"],
                         ["hosted-a", "hosted-b"])
        # Not this bus's own node, not 'any', not a malformed name.
        for bad, reason in (("mac", "this bus's own node"), ("any", "names no bus"), ("a b", "Invalid hosted bus")):
            self.assertIn(reason, self.run_amail("hosted", "allow-spends", bad, expect_ok=False).stderr)
        # config set cannot widen it; reset narrows it.
        refused = self.run_amail("config", "set", "hosted.spends_from", '["hosted-c"]', expect_ok=False)
        self.assertIn("amail hosted allow-spends", refused.stderr)
        denied = json.loads(self.run_amail("hosted", "deny-spends", "hosted-b", "--json").stdout)
        self.assertEqual((denied["spends_from"], denied["allowed"], denied["changed"]), (["hosted-a"], False, True))
        self.run_amail("config", "reset", "hosted.spends_from")
        self.assertEqual(json.loads(self.run_amail("hosted", "--json").stdout)["spends_from"], [])
        # A transport may list the hosted bus it carries as a peer, so a peer's name is allowed.
        (self.home / "transports").mkdir()
        (self.home / "transports" / "gw.json").write_text(json.dumps({"peers": {"hosted-c": "wss://hosted-c"}}),
                                                           encoding="utf-8")
        self.run_amail("hosted", "allow-spends", "hosted-c")
        self.run_amail("hosted", "deny-spends", "hosted-c")
        # A node mail arrived from through gateway: or ssh:, or one a relay names, is not a hosted bus,
        # even when the relay's manifest was refused at load.
        mod = self._load_amail_module()
        mod.record_known_nodes(self.home, "gateway:gpu-box", "gpu-box", 1.0)
        self.assertIn("a node mail arrived from through gateway:gpu-box",
                      self.run_amail("hosted", "allow-spends", "gpu-box", expect_ok=False).stderr)
        self.add_user_relay("forged", {"name": "forged", "nodes": ["relay-box"], "direction": "inbound",
                                       "via": "gateway:relay-box"}, enable=False)
        self.assertIn("relay manifest forged/relay.json",
                      self.run_amail("hosted", "allow-spends", "relay-box", expect_ok=False).stderr)
        self.assertEqual(json.loads(self.run_amail("hosted", "--json").stdout)["spends_from"], [])
        # With a mint PIN set, allowing a bus takes it, as a mint does; denying never does.
        self._load_amail_module().set_mint_pin_core(self.home, "correct-horse", None)
        no_pin = self.run_amail("hosted", "allow-spends", "hosted-a", expect_ok=False)
        self.assertIn("mint PIN to let a hosted bus's sessions spend tickets", no_pin.stderr)
        self.assertIn("runs it again with --mint-pin <pin>", no_pin.stderr)
        self.assertNotIn("type it in chat", no_pin.stderr)
        wrong = self.run_amail("hosted", "allow-spends", "hosted-a", "--mint-pin", "nope-nope", expect_ok=False)
        self.assertIn("Wrong mint PIN", wrong.stderr)
        self.assertEqual(json.loads(self.run_amail("hosted", "--json").stdout)["spends_from"], [])
        self.run_amail("hosted", "allow-spends", "hosted-a", "--mint-pin", "correct-horse")
        self.run_amail("hosted", "deny-spends", "hosted-a")
        # A read-only subagent cannot change it.
        saved = self.env
        self.env = dict(saved, AMAIL_READ_ONLY="1")
        try:
            ro = self.run_amail("hosted", "allow-spends", "hosted-a", expect_ok=False)
        finally:
            self.env = saved
        self.assertIn("read-only", ro.stderr)
        self.assertEqual(json.loads(self.run_amail("hosted", "--json").stdout)["spends_from"], [])

    def test_admitted_hosted_sessions_spend_tickets_only_under_the_owners_opt_in(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        minter = "cli.claude/a-mail"
        session = f"cli.claude/other@{self.CLOUD_NODE}"
        as_box, deliver = self._hosted_box()

        def mint(spender: str, *extra: str) -> dict:
            return json.loads(self._as(
                minter, "expect", "--for", spender, "--words", "run the tests", "--tickets", "3", "--expires", "2h",
                *extra, "--json",
            ).stdout)

        exact, broad, anywhere = mint(session), mint(f"claude/other@{self.CLOUD_NODE}"), mint("claude/other@any")

        def spend(eid: str, subject: str, *extra: str) -> dict:
            return json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--ticket", eid, "--subject", subject,
                                     "--body", "b", *extra, "--json").stdout)

        admitted = "hosted:hosted-a/cred-1/adm-7"
        # Off by default: an admitted session's ticketed request is held, naming the owner's switch.
        first = spend(exact["id"], "Before opt-in")
        deliver(first["path"], via=admitted)
        held = json.loads(self._claim(exact["id"], "--json", expect_ok=False).stdout)
        self.assertEqual(held["event"], "timeout")
        self.assertIn("amail hosted allow-spends hosted-a", held["held"][0]["reason"])

        self.run_amail("hosted", "allow-spends", "hosted-a")
        hit = json.loads(self._claim(exact["id"], "--json").stdout)
        self.assertEqual(hit["event"], "claimed")
        self.assertEqual(hit["message"]["frontmatter"]["id"], first["id"])
        # The spend records the admission the owner trusted.
        table = json.loads((self.home / "state" / "endorsements.json").read_text(encoding="utf-8"))
        self.assertEqual([c.get("admission_id") for c in table[exact["id"]]["claims"]], ["adm-7"])
        claimed = json.loads(self.run_amail("journal", "list", "--event", "claimed", "--json").stdout)
        records = claimed["records"] if isinstance(claimed, dict) else claimed
        self.assertEqual([(r["message_id"], r["via"], r["extra"].get("admission_id")) for r in records],
                         [(first["id"], admitted, "adm-7")])

        # Held: a session the host did not admit, a hosted bus the owner did not allow, a spender
        # that leaves a part out or names any node, and a sender on the serving bus's own node.
        unadmitted = spend(exact["id"], "Not admitted")
        deliver(unadmitted["path"], via="hosted:hosted-a/cred-1")
        as_box("node", "set", "cloud-1111111111111111")
        exact_b = mint("cli.claude/other@cloud-1111111111111111")
        other_bus = spend(exact_b["id"], "Other bus")
        deliver(other_bus["path"], via="hosted:hosted-b/cred-1/adm-9", from_node="cloud-1111111111111111")
        as_box("node", "set", self.CLOUD_NODE)
        by_broad = spend(broad["id"], "Broad")
        deliver(by_broad["path"], via=admitted)
        by_any = spend(anywhere["id"], "Any")
        deliver(by_any["path"], via=admitted)
        held = json.loads(self._claim(exact["id"], exact_b["id"], "--json", expect_ok=False).stdout)
        reasons = {h["subject"]: h["reason"] for h in held["held"]}
        self.assertIn("names no session its host admitted", reasons["Not admitted"])
        self.assertIn("amail hosted allow-spends hosted-b", reasons["Other bus"])
        # An alias the owner typed for that session's node is not evidence of a fleet node.
        self.run_amail("aliases", "set", "mycloud", session)
        # An admitted session spends under the spender match any sender meets: a scope-wide ticket for
        # its own node or for any node is spent, and one for this machine (no node) is not.
        for ticket, subject in ((broad, "Broad"), (anywhere, "Any")):
            hit = json.loads(self._claim(ticket["id"], "--json").stdout)
            self.assertEqual((hit["event"], hit["message"]["frontmatter"]["subject"]), ("claimed", subject))
        local_only = mint("claude/other")
        by_local = spend(local_only["id"], "Local only")
        deliver(by_local["path"], via=admitted)
        held = json.loads(self._claim(local_only["id"], "--json", expect_ok=False).stdout)
        self.assertIn("does not match the endorsement's spender", held["held"][0]["reason"])

        as_box("node", "set", "hosted-a")
        shared = json.loads(as_box("send", "--to", "cli.claude/a-mail@mac", "--subject", "Shared node", "--body", "b",
                                   "--json").stdout)
        exact_shared = mint("cli.claude/other@hosted-a")
        text = Path(shared["path"]).read_text(encoding="utf-8")
        Path(shared["path"]).write_text(text.replace("created_at:", f'ticket: "{exact_shared["id"]}"\ncreated_at:', 1),
                                        encoding="utf-8")
        deliver(shared["path"], via=admitted, from_node="hosted-a")
        held = json.loads(self._claim(exact_shared["id"], "--json", expect_ok=False).stdout)
        self.assertIn("the hosted bus's own node 'hosted-a'", held["held"][0]["reason"])
        as_box("node", "set", self.CLOUD_NODE)

        # A node this bus knows from elsewhere: a transport's peer, or one a fleet transport delivered from.
        (self.home / "transports").mkdir()
        (self.home / "transports" / "ssh.json").write_text(json.dumps({"peers": {"laptop": "me@laptop"}}),
                                                            encoding="utf-8")
        for node, label in (("laptop", "a peer in a transport's settings"),
                            ("gpu-box", "a node mail arrived from through gateway:gpu-box")):
            as_box("node", "set", node)
            if node == "gpu-box":
                fleet = json.loads(as_box("send", "--to", "claude/a-mail@mac", "--subject", "Fleet", "--body", "b",
                                          "--json").stdout)
                deliver(fleet["path"], via="gateway:gpu-box", from_node="gpu-box")
            forged_for = mint(f"cli.claude/other@{node}")
            forged = spend(forged_for["id"], f"Forged {node}")
            deliver(forged["path"], via=admitted, from_node=node)
            held = json.loads(self._claim(forged_for["id"], "--json", expect_ok=False).stdout)
            self.assertIn(f"is forged: {node!r} is {label}", held["held"][0]["reason"])
        as_box("node", "set", self.CLOUD_NODE)

        # The transport must vouch for the node: --sending-bus naming the label's bus, and
        # --expected-from-node naming from's node. Without either, the request is held.
        for subject, kwargs in (("No sending bus", {"sending_bus": ""}),
                                ("Other sending bus", {"sending_bus": "hosted-b"}),
                                ("No expected node", {"attest": False})):
            unvouched = spend(exact["id"], subject)
            deliver(unvouched["path"], via=admitted, **kwargs)
        held = json.loads(self._claim(exact["id"], "--json", expect_ok=False).stdout)
        reasons = {h["subject"]: h["reason"] for h in held["held"]}
        for subject in ("No sending bus", "Other sending bus", "No expected node"):
            self.assertIn(f"its transport did not state that '{self.CLOUD_NODE}' is one of the hosted bus 'hosted-a'",
                          reasons[subject])

        # Spend codes from an admitted session are bound on arrival, as from a fleet node.
        coded = mint(session, "--spend-codes")
        # Mail that cannot spend binds no code, so forged mail sent first cannot hold the real sender's:
        # one the transport did not vouch for, and one from a node a transport lists as its peer.
        unvouched = spend(coded["id"], "Coded, unvouched", "--spend-code", coded["spend_codes"][0])
        self.assertFalse(json.loads(deliver(unvouched["path"], via=admitted, sending_bus="").stdout)["spend_code_bound"])
        as_box("node", "set", "laptop")
        forged = spend(coded["id"], "Coded, forged", "--spend-code", coded["spend_codes"][0])
        as_box("node", "set", self.CLOUD_NODE)
        self.assertFalse(json.loads(deliver(forged["path"], via=admitted, from_node="laptop").stdout)["spend_code_bound"])
        good = spend(coded["id"], "Coded", "--spend-code", coded["spend_codes"][0])
        self.assertTrue(json.loads(deliver(good["path"], via=admitted).stdout)["spend_code_bound"])
        unbound = spend(coded["id"], "Coded, not admitted", "--spend-code", coded["spend_codes"][1])
        self.assertFalse(json.loads(deliver(unbound["path"], via="hosted:hosted-a/cred-1").stdout)["spend_code_bound"])
        coded_hit = json.loads(self._claim(coded["id"], "--json").stdout)
        self.assertEqual(coded_hit["message"]["frontmatter"]["id"], good["id"])
        # A request bound to a code but refused for its sender gives the code back.
        thief = mint(session, "--spend-codes", "--tickets", "1")
        code = thief["spend_codes"][0]
        as_box("node", "set", "cloud-2222222222222222")
        stolen = spend(thief["id"], "Stolen code", "--spend-code", code)
        as_box("node", "set", self.CLOUD_NODE)
        text = Path(stolen["path"]).read_text(encoding="utf-8").replace("cloud-2222222222222222", self.CLOUD_NODE)
        text = text.replace("cli.claude/other@" + self.CLOUD_NODE, "cli.claude/third@" + self.CLOUD_NODE)
        Path(stolen["path"]).write_text(text, encoding="utf-8")
        self.assertTrue(json.loads(deliver(stolen["path"], via=admitted).stdout)["spend_code_bound"])
        held = json.loads(self._claim(thief["id"], "--json", expect_ok=False).stdout)
        self.assertIn("does not match the endorsement's spender", held["held"][0]["reason"])
        table = json.loads((self.home / "state" / "endorsements.json").read_text(encoding="utf-8"))
        self.assertEqual([c.get("reserved_by") for c in table[thief["id"]]["codes"]], [None])

        # Turning it off holds the next spend again.
        self.run_amail("hosted", "deny-spends", "hosted-a")
        late = spend(exact["id"], "After opt-out")
        deliver(late["path"], via=admitted)
        held = json.loads(self._claim(exact["id"], "--json", expect_ok=False).stdout)
        self.assertIn("amail hosted allow-spends hosted-a",
                      {h["subject"]: h["reason"] for h in held["held"]}["After opt-out"])

    def test_known_nodes_outlive_their_origins_and_evict_hosted_nodes_first(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        mod = self._load_amail_module()
        cfg = mod.load_config(self.home)
        origins = self.home / "state" / "origins.json"
        # A bus whose store does not exist yet reads the nodes origins.json names, with or without from_node.
        origins.write_text(json.dumps({
            "m1": {"via": "gateway:gpu-box", "received_ts": 10},
            "m2": {"via": "guest:mailer", "from_node": "laptop", "received_ts": 20},
            "m3": {"via": "hosted:hosted-a/c/a", "from_node": "cloud-1111111111111111", "received_ts": 30},
        }), encoding="utf-8")
        known = mod.nodes_known_from_other_origins(self.home, cfg, "hosted-a")
        self.assertEqual((known.get("gpu-box"), known.get("laptop")),
                         ("a node mail arrived from through gateway:gpu-box", "a node mail arrived from through guest:mailer"))
        self.assertNotIn("cloud-1111111111111111", known)
        self.assertIn("cloud-1111111111111111", mod.nodes_known_from_other_origins(self.home, cfg, "hosted-b"))
        # Cleanup writes the store before it prunes origins.json, so pruning drops no node.
        mod.ensure_known_nodes(self.home)
        origins.write_text("{}", encoding="utf-8")
        self.assertIn("gpu-box", mod.nodes_known_from_other_origins(self.home, cfg, "hosted-a"))
        # A full store evicts nodes seen only through hosted buses before fleet nodes, oldest first.
        mod.KNOWN_NODES_MAX = 4
        for i in range(4):
            mod.record_known_nodes(self.home, "hosted:hosted-a/c/a", f"cloud-{i:016d}", 100 + i)
        table = mod.load_known_nodes(self.home)
        self.assertEqual(len(table), 4)
        self.assertTrue({"gpu-box", "laptop"} <= set(table), sorted(table))
        self.assertIn("cloud-0000000000000003", table)

    def test_a_relay_cannot_take_a_transports_origin(self) -> None:
        self.run_amail("init")
        for via in ("hosted:hosted-a/c/a", "gateway:laptop", "ssh:laptop"):
            name = "fake" + str(abs(hash(via)) % 1000)
            self.add_user_relay(name, {"name": name, "nodes": [name], "direction": "inbound", "via": via},
                                enable=False)
            listed = json.loads(self.run_amail("relays", "--json").stdout)
            problems = {p["relay"]: p["problem"] for p in listed["problems"]}
            self.assertIn("those origins belong to transports", problems[name], via)
            self.assertNotIn(name, {r["name"] for r in listed["relays"]})

    def test_a_hosted_bus_shares_one_staging_cap_across_its_sessions(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        self.run_amail("config", "set", "attachments.staging_max_bytes_per_node", "150")
        work = Path(self._tmpdir.name) / "files"
        work.mkdir()
        (work / "a.bin").write_bytes(b"x" * 100)
        box_home = (Path(self._tmpdir.name) / "cloud" / ".a-mail").resolve()

        def open_from(node: str, *extra: str) -> subprocess.CompletedProcess:
            saved = self.env
            self.env = dict(saved, AMAIL_HOME=str(box_home), AMAIL_AGENT="cli.claude/other")
            try:
                self.run_amail("init")
                self.run_amail("node", "set", node)
                sent = json.loads(self.run_amail("send", "--to", "claude/a-mail@mac", "--subject", "Files",
                                                 "--body", "b", "--attach", str(work / "a.bin"), "--json").stdout)
            finally:
                self.env = saved
            return self.run_amail("stage", "open", "--id", sent["id"], "--via", extra[0], "--expected-from-node", node,
                                  *extra[1:], stdin_text=Path(sent["path"]).read_text(encoding="utf-8"),
                                  expect_ok=False)

        first = open_from("cloud-08bdbfaaaa6c41e2", "hosted:hosted-a/c1")
        self.assertEqual(first.returncode, 0, first.stderr)
        # A second session of the same hosted bus counts against the same cap.
        second = open_from("cloud-1111111111111111", "hosted:hosted-a/c1")
        self.assertEqual(second.returncode, 7, second.stderr)
        self.assertIn("Staging for hosted-a", second.stderr)
        # So does one the transport names by its sending bus, whatever its label.
        third = open_from("cloud-2222222222222222", "relay-x", "--sending-bus", "hosted-a")
        self.assertEqual(third.returncode, 7, third.stderr)
        # Another sender has a cap of its own.
        other = open_from("gpu-box", "gateway:gpu-box")
        self.assertEqual(other.returncode, 0, other.stderr)

    def test_transport_lease_ranks_fences_and_yields(self) -> None:
        self.run_amail("init")

        def take(name: str, *extra: str, expect: int = 0) -> dict:
            out = self.run_amail("transport", "take", "--name", name, *extra, "--json", expect_ok=False)
            self.assertEqual(out.returncode, expect, out.stderr)
            return json.loads(out.stdout)

        lookup = json.dumps([sys.executable, "/x/lookup", "tickets"])
        first = take("alpha", "--lookup", lookup)
        self.assertTrue(first["granted"])
        self.assertEqual(take("alpha")["token"], first["token"])  # same name renews with the same token
        # No order: the holder keeps it, and a refused take writes nothing.
        state = self.home / "state" / "transport.json"
        before = state.read_text(encoding="utf-8")
        refused = take("beta", expect=10)
        self.assertEqual((refused["granted"], refused["holder"]["name"]), (False, "alpha"))
        self.assertNotIn("token", refused)
        self.assertEqual(state.read_text(encoding="utf-8"), before)
        # The holder's lookup is used while the owner sets none.
        status = json.loads(self.run_amail("transport", "status", "--json").stdout)
        self.assertEqual(status["ticket_lookup"], {"source": "lease:alpha", "argv": json.loads(lookup)})
        self.assertNotIn(first["token"], self.run_amail("transport", "status").stdout)

        # The reference transport ranks below any other name, so another transport takes over...
        self.run_amail("transport", "release", "--token", first["token"])
        take("ssh")
        izakaya = take("izakaya", "--ttl", "1800", "--lookup", lookup)
        self.assertTrue(izakaya["granted"])
        self.assertEqual(izakaya["epoch"], 3)
        self.assertEqual(take("ssh", expect=10)["holder"]["name"], "izakaya")
        # ...unless the owner's order says otherwise.
        self.run_amail("config", "set", "transport.order", '["ssh", "izakaya"]')
        back = take("ssh")
        self.assertTrue(back["granted"])
        self.assertIn("names a transport twice", self.run_amail(
            "config", "set", "transport.order", '["a", "a"]', expect_ok=False).stderr)

        # Fencing: the replaced token is refused on list and move, with the holder in the JSON.
        lost = self.run_amail("list", "--state", "outbox", "--lease", izakaya["token"], "--json", expect_ok=False)
        self.assertEqual(lost.returncode, 10)
        self.assertEqual(json.loads(lost.stdout)["holder"], "ssh")
        self.assertIn("expires_at", json.loads(lost.stdout))
        moved = self.run_amail("move", "nope", "archive", "--status", "forwarded", "--lease", izakaya["token"], expect_ok=False)
        self.assertEqual(moved.returncode, 10)
        self.run_amail("list", "--state", "outbox", "--lease", back["token"], "--json")

        # A current token on list counts as a heartbeat; a lapsed lease is taken by anyone, and its
        # lookup stops being used the moment it lapses.
        table = json.loads(state.read_text(encoding="utf-8"))
        table["holder"]["heartbeat_ts"] -= 10_000
        state.write_text(json.dumps(table), encoding="utf-8")
        status = json.loads(self.run_amail("transport", "status", "--json").stdout)
        self.assertFalse(status["holder"]["fresh"])
        self.assertEqual(status["ticket_lookup"]["source"], None)
        self.assertEqual(self.run_amail("list", "--state", "outbox", "--lease", back["token"], expect_ok=False).returncode, 10)
        self.assertTrue(take("izakaya")["granted"])
        # The owner's own lookup wins over the holder's.
        self.run_amail("config", "set", "transport.ticket_lookup", '["/owner/lookup"]')
        self.assertEqual(json.loads(self.run_amail("transport", "status", "--json").stdout)["ticket_lookup"]["source"], "config")
        self.assertIn("15 to 1800", self.run_amail("transport", "take", "--name", "x", "--ttl", "5", expect_ok=False).stderr)

    def test_bare_scope_takes_the_callers_harness_everywhere(self) -> None:
        self.run_amail("init")
        me = "cli.claude/a-mail"
        sent = json.loads(self._as(me, "send", "--to", "/other-repo", "--thread-name", "bare", "--subject", "s",
                                   "--body", "b", "--reply-to", "/a-mail", "--json").stdout)
        self.assertEqual(sent["to"], "claude/other-repo")
        self.assertEqual(sent["reply_to"], "claude/a-mail")
        end = json.loads(self._as(me, "expect", "--for", "/other-repo", "--words", "General-purpose requests",
                                  "--tickets", "1", "--expires", "2h", "--json").stdout)
        self.assertEqual(end["spender"], "claude/other-repo")
        listed = json.loads(self._as(me, "expect", "--list", "--for", "/other-repo", "--json").stdout)["endorsements"]
        self.assertEqual([e["id"] for e in listed], [end["id"]])
        checked = json.loads(self._as("cli.claude/other-repo", "check", "/other-repo", "--json").stdout)
        self.assertEqual(checked["agent"], "claude/other-repo")
        self.assertEqual(checked["total_unread"], 1)
        listing = self._as(me, "list", "/other-repo").stdout
        self.assertIn("bare", listing)

    def test_endorsements_are_branded_with_their_session_and_never_inherited(self) -> None:
        self.run_amail("init")
        minter, asker = "cli.claude/a-mail", "cli.claude/other"

        def as_session(sid: str, *args: str, expect_ok: bool = True) -> subprocess.CompletedProcess:
            saved = self.env
            self.env = dict(saved, AMAIL_SESSION_ID=sid)
            try:
                return self._as(minter, *args, expect_ok=expect_ok)
            finally:
                self.env = saved

        def mint(sid: str, words: str) -> dict:
            return json.loads(as_session(sid, "expect", "--for", "claude/other", "--words", words,
                                         "--tickets", "2", "--expires", "2h", "--json").stdout)

        old = mint("old-session", "run the tests")
        self.assertEqual(old["session"], "env:old-session")
        sibling = mint("live-sibling", "lint the docs")

        # A request on the old session's ticket is not claimed by a new session at the same address.
        self._spend(asker, "--ticket", old["id"], "--to", minter, "--subject", "Tests", "--body", "x", "--rsvp", "yes")
        named = as_session("new-session", "claim", old["id"], "--json", expect_ok=False)
        self.assertIn("another session", named.stderr)
        ext = as_session("new-session", "expect", "--extend", old["id"], "--expires", "4h", expect_ok=False)
        self.assertIn("another session", ext.stderr)

        # Gone stale is not ended: a session whose process cannot be checked (a brand set by
        # AMAIL_SESSION_ID) keeps its endorsement, and a check lists it as unconfirmed.
        self._edit_endorsement(old["id"], heartbeat_ts=time.time() - 3600)
        seen = json.loads(as_session("new-session", "check", "--json").stdout)["endorsements"]
        self.assertEqual(seen["inherited"], [])
        self.assertIn(old["id"], [e["id"] for e in seen["unconfirmed"]])
        # Below, an ended session is shown by a process brand whose pid is not running, and the
        # check that it is not running needs `ps`. Windows has neither process brands nor `ps`:
        # there nothing is revoked as left behind, as the unconfirmed listing above shows.
        if os.name == "nt":
            self.skipTest("left-behind disposal checks the minting process with ps, which Windows lacks")
        # Once its process is known to be gone, a new session's claim revokes what it left
        # behind, claims nothing, and reports it (exit 9). The sibling is left alone.
        self._edit_endorsement(old["id"], session=DEAD_BRAND)
        hit = as_session("new-session", "claim", "--json", expect_ok=False)
        self.assertEqual(hit.returncode, 9)
        body = json.loads(hit.stdout)
        self.assertEqual(body["event"], "inherited")
        self.assertEqual([e["id"] for e in body["inherited"]], [old["id"]])
        self.assertEqual(body["inherited"][0]["words"], "run the tests")
        listed = {e["id"]: e for e in json.loads(self._as(minter, "expect", "--list", "--all", "--json").stdout)["endorsements"]}
        self.assertEqual(listed[old["id"]]["status"], "revoked")
        self.assertEqual(listed[sibling["id"]]["status"], "live")
        self.assertEqual(len(list((self.home / "processing").glob("*.md"))), 0)

        # The new session holds nothing; it times out rather than claiming the sibling's.
        self.assertEqual(as_session("new-session", "claim", "--json", expect_ok=False).returncode, 6)
        # The sibling still claims its own, and pending/revoke-all see only a session's own.
        self.assertEqual([e["id"] for e in json.loads(as_session("live-sibling", "pending", "--json").stdout)["expecting"]], [sibling["id"]])
        self.assertEqual(json.loads(as_session("new-session", "pending", "--json").stdout)["expecting"], [])
        self.assertEqual(json.loads(as_session("new-session", "expect", "--revoke-all", "--json").stdout)["revoked"], [])
        self.assertEqual(as_session("live-sibling", "claim", "--json", expect_ok=False).returncode, 5)

        # The first mail check of a new session does the same, so the owner hears at once.
        later = mint("old-session", "deploy the docs site")
        self._edit_endorsement(later["id"], session=DEAD_BRAND)
        checked = json.loads(as_session("newer-session", "check", "--json").stdout)["endorsements"]
        self.assertEqual([e["id"] for e in checked["inherited"]], [later["id"]])
        self.assertEqual(checked["inherited"][0]["words"], "deploy the docs site")
        self.assertEqual(checked["holding"], [])
        again = json.loads(as_session("newer-session", "check", "--json").stdout)["endorsements"]
        self.assertEqual(again["inherited"], [])
        text = as_session("live-sibling", "check").stdout
        self.assertIn("open endorsement(s) this session minted", text)
        self.assertIn(sibling["id"], text)

        # A session that holds its own endorsement keeps waiting past an inherited one, and
        # reports it with the result the wait ends on.
        own = mint("third-session", "write the notes")
        gone = mint("old-session", "tidy the inbox")
        self._edit_endorsement(gone["id"], session=DEAD_BRAND)
        waited = as_session("third-session", "claim", "--timeout", "0.5", "--interval", "0.1", "--json", expect_ok=False)
        self.assertEqual(waited.returncode, 5)
        body = json.loads(waited.stdout)
        self.assertEqual([e["id"] for e in body["inherited"]], [gone["id"]])
        self.assertEqual(body["endorsement"]["id"], own["id"])
        # When the last of its own expires mid-wait, the result names it.
        self._edit_endorsement(own["id"], expires_ts=time.time() + 1)
        ended = as_session("third-session", "claim", "--timeout", "10", "--interval", "0.2", "--json", expect_ok=False)
        self.assertEqual(ended.returncode, 6)
        body = json.loads(ended.stdout)
        self.assertEqual(body["endorsement"]["id"], own["id"])
        self.assertEqual(body["endorsement"]["status"], "expired")

        # A session that cannot be identified claims, lists and revokes nothing branded, and says why.
        mine = mint("fourth-session", "check the logs")
        saved = self.env
        self.env = dict(saved, AMAIL_NO_PROC_DETECT="1")
        try:
            blind = self._as(minter, "claim", "--json", expect_ok=False)
            self.assertNotEqual(blind.returncode, 0)
            self.assertIn("could not be identified", blind.stderr)
            self.assertIn("AMAIL_NO_PROC_DETECT", blind.stderr)
            pend = json.loads(self._as(minter, "pending", "--json").stdout)
            self.assertIn("could not be identified", pend["session_unknown"])
            looked = json.loads(self._as(minter, "check", "--json").stdout)["endorsements"]
            self.assertEqual(looked["inherited"], [])
            self.assertIn(mine["id"], [e["id"] for e in looked["unconfirmed"]])
        finally:
            self.env = saved
        status = {e["id"]: e["status"] for e in json.loads(self._as(minter, "expect", "--list", "--all", "--json").stdout)["endorsements"]}
        self.assertEqual(status[mine["id"]], "live")

    def test_receive_requires_origin_and_refuses_ambiguous_frontmatter(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "gpu-box")

        def mail(header: str, msg_id: str) -> str:
            return (
                "---\n"
                f'id: "{msg_id}"\n'
                + header
                + 'subject: "Guard check"\n'
                'created_at: "2026-12-04T10:00:00-08:00"\n'
                "---\n\nBody.\n"
            )

        good_header = 'from: "codex@laptop"\nto: "claude@gpu-box"\n'

        # --via or --local is required: a transport that forgets its origin is refused by argparse.
        no_origin = self.run_amail("receive", "--file", "-", stdin_text=mail(good_header, "amail_g1"), expect_ok=False)
        self.assertEqual(no_origin.returncode, 2)
        self.assertIn("--via", no_origin.stderr)
        both = self.run_amail(
            "receive", "--file", "-", "--via", "gateway:laptop", "--local",
            stdin_text=mail(good_header, "amail_g1"), expect_ok=False,
        )
        self.assertEqual(both.returncode, 2)

        # --expected-from-node refuses a sender on another node and accepts the authenticated one.
        wrong_from = self.run_amail(
            "receive", "--file", "-", "--via", "gateway:other", "--expected-from-node", "other",
            stdin_text=mail(good_header, "amail_g2"), expect_ok=False,
        )
        self.assertEqual(wrong_from.returncode, 1)
        self.assertIn("expected 'other'", wrong_from.stderr)
        ok = json.loads(
            self.run_amail(
                "receive", "--file", "-", "--via", "gateway:laptop", "--expected-from-node", "laptop", "--json",
                stdin_text=mail(good_header, "amail_g3"),
            ).stdout
        )
        self.assertEqual(ok["via"], "gateway:laptop")

        # A routing key written twice, or with text around it, is refused before anything is written.
        refused = {
            "duplicate from": 'from: "codex@laptop"\nfrom: "codex@other"\nto: "claude@gpu-box"\n',
            "duplicate to": 'from: "codex@laptop"\nto: "claude@gpu-box"\nto: "codex@gpu-box"\n',
            "padded key": ' from: "codex@laptop"\nto: "claude@gpu-box"\n',
            "space before colon": 'from : "codex@laptop"\nto: "claude@gpu-box"\n',
            "line separator": 'from: "codex@laptop" to: "x"\nto: "claude@gpu-box"\n',
            "next line": 'from: "codex@laptop"\nto: "claude@gpu-box"\u0085\n',
            "form feed": 'from: "codex@laptop"\x0cx: y\nto: "claude@gpu-box"\n',
            "bare carriage return": 'from: "codex@laptop"\nsubject: s\rfrom: "codex@other"\nto: "claude@gpu-box"\n',
        }
        for i, (label, header) in enumerate(refused.items()):
            res = self.run_amail(
                "receive", "--file", "-", "--via", "gateway:laptop",
                stdin_text=mail(header, f"amail_bad{i}"), expect_ok=False,
            )
            self.assertEqual(res.returncode, 1, f"{label}: {res.stderr}")
        dup_id = mail(good_header, "amail_g4").replace('id: "amail_g4"\n', 'id: "amail_g4"\nid: "amail_g5"\n')
        self.assertEqual(
            self.run_amail("receive", "--file", "-", "--local", stdin_text=dup_id, expect_ok=False).returncode, 1
        )
        delivered = sorted(p.name for p in (self.home / "inbox" / "claude").glob("*.md"))
        self.assertEqual(len(delivered), 1, delivered)

    def test_bus_protocol_is_written_and_a_newer_one_is_refused(self) -> None:
        """Every message a-mail writes says protocol 1; mail without the header is protocol 1; a bus refuses
        a newer protocol on every path that takes mail from another bus, naming both versions."""
        self.run_amail("init")
        self.run_amail("node", "set", "gpu-box")

        def header_lines(path: str) -> list:
            text = Path(path).read_text(encoding="utf-8")
            return text.split("---\n", 2)[1].splitlines()

        sent = json.loads(self.run_amail(
            "send", "--from", "codex", "--to", "claude", "--subject", "Hi", "--body", "x", "--json").stdout)
        self.assertEqual(header_lines(sent["path"])[0], "protocol: 1")
        replied = json.loads(self.run_amail(
            "reply", sent["id"], "--from", "claude", "--body", "ok", "--json").stdout)["reply"]
        self.assertIn("protocol: 1", header_lines(replied["path"]))

        def mail(msg_id: str, protocol_line: str = "") -> str:
            return (
                f"---\n{protocol_line}id: \"{msg_id}\"\nfrom: \"codex@laptop\"\nto: \"claude@gpu-box\"\n"
                "subject: \"Versioned\"\ncreated_at: \"2026-12-07T10:00:00-08:00\"\n---\n\nBody.\n"
            )

        def receive(text: str) -> subprocess.CompletedProcess:
            return self.run_amail(
                "receive", "--file", "-", "--via", "gateway:laptop", "--expected-from-node", "laptop", "--json",
                stdin_text=text, expect_ok=False,
            )

        # No header is protocol 1, and is stored as sent; so is an explicit 1.
        self.assertEqual(receive(mail("amail_p1")).returncode, 0)
        ok = receive(mail("amail_p2", "protocol: 1\n"))
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(header_lines(json.loads(ok.stdout)["path"])[0], "protocol: 1")

        # A newer protocol is refused with exit 1, naming both versions, and nothing is written.
        before = sorted((self.home / "inbox" / "claude").glob("*.md"))
        newer = receive(mail("amail_p3", "protocol: 2\n"))
        self.assertEqual(newer.returncode, 1, newer.stderr)
        self.assertIn("bus protocol 2", newer.stderr)
        self.assertIn("speaks protocol 1", newer.stderr)
        self.assertEqual(newer.stdout, "")
        # A malformed value, and a header written twice, are refused too.
        for bad in ('protocol: "1"\n', "protocol: 0\n", "protocol: one\n", "protocol: true\n",
                    "protocol: 1\nprotocol: 2\n", "protocol: null\n", "protocol: ~\n", "protocol:\n",
                    "protocol: \u0661\n", "protocol: 01\n"):
            res = receive(mail("amail_p4", bad))
            self.assertEqual(res.returncode, 1, f"{bad!r}: {res.stderr}")
        self.assertEqual(sorted((self.home / "inbox" / "claude").glob("*.md")), before)
        origins = json.loads((self.home / "state" / "origins.json").read_text(encoding="utf-8"))
        self.assertNotIn("amail_p3", origins)

        # `stage open` makes receive's checks, so a carry of newer mail ends before any file moves.
        staged = self.run_amail(
            "stage", "open", "--id", "amail_p5", "--via", "gateway:laptop", "--expected-from-node", "laptop",
            "--json", stdin_text=mail("amail_p5", "protocol: 2\n"), expect_ok=False,
        )
        self.assertEqual(staged.returncode, 1, staged.stderr)
        self.assertIn("bus protocol 2", staged.stderr)
        odd = "---\nprotocol: 2\nid: \"amail_p6\"\nfrom: \"codex+v2@laptop\"\nto: \"claude#v2@gpu-box\"\n---\n\nB.\n"
        res = receive(odd)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("bus protocol 2", res.stderr)

        # A relay's message is filed with this bus's protocol when it states none, and refused when newer.
        self.add_user_relay("partner", {"name": "partner", "nodes": ["partner"], "direction": "inbound"})
        relay_mail = "---\n{p}id: rel-{n}\nfrom: codex@partner\nto: claude\nsubject: Hi\n---\nHello.\n"
        posted = json.loads(self.run_amail(
            "post", "--via", "partner", "--file", "-", "--json", stdin_text=relay_mail.format(p="", n=1)).stdout)
        self.assertEqual(header_lines(posted["path"])[0], "protocol: 1")
        res = self.run_amail("post", "--via", "partner", "--file", "-",
                             stdin_text=relay_mail.format(p="protocol: 2\n", n=2), expect_ok=False)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("speaks protocol 1", res.stderr)
        # Checked before the relay's id, to and from, which a newer bus may write differently.
        newer_relay = "---\nprotocol: 2\nid: rel/3\nfrom: codex+v2@partner\nto: claude#v2\n---\nHello.\n"
        res = self.run_amail("post", "--via", "partner", "--file", "-", stdin_text=newer_relay, expect_ok=False)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("bus protocol 2", res.stderr)
        res = self.run_amail("post", "--via", "partner", "--file", "-",
                             stdin_text=relay_mail.format(p="protocol: null\n", n=4), expect_ok=False)
        self.assertEqual(res.returncode, 1, res.stderr)
        # Threading fields a relay leaves empty are filled in place, so no key appears twice.
        blank = "---\nid: rel-5\nfrom: codex@partner\nto: claude\nsubject: Blank\nthread_id:\nthread_name: \"\"\n---\nHi.\n"
        filed = json.loads(self.run_amail("post", "--via", "partner", "--file", "-", "--json",
                                          stdin_text=blank).stdout)
        keys = [ln.split(":", 1)[0] for ln in header_lines(filed["path"])]
        self.assertEqual(len(keys), len(set(keys)), keys)
        self.assertEqual(json.loads(self.run_amail("read", "--all", "rel-5", "--json").stdout)["frontmatter"]["thread_name"],
                         "blank")
        # A relay message that repeats a key is refused before it is filed.
        twice = "---\nid: rel-6\nfrom: codex@partner\nto: claude\nsubject: A\nsubject: B\n---\nHi.\n"
        res = self.run_amail("post", "--via", "partner", "--file", "-", stdin_text=twice, expect_ok=False)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("'subject' appears more than once", res.stderr)

        # The lease handshake, its status and whoami report the protocol the bus speaks.
        take = json.loads(self.run_amail("transport", "take", "--name", "alpha", "--json").stdout)
        self.assertEqual((take["protocol"], take["protocols"]), (1, [1]))
        status = json.loads(self.run_amail("transport", "status", "--json").stdout)
        self.assertEqual((status["protocol"], status["protocols"]), (1, [1]))
        refused = self.run_amail("transport", "take", "--name", "beta", "--json", expect_ok=False)
        self.assertEqual(refused.returncode, 10)
        self.assertEqual(json.loads(refused.stdout)["protocol"], 1)
        self.env["AMAIL_AGENT"] = "cli.claude/a-mail"
        who = json.loads(self.run_amail("whoami", "--json").stdout)
        self.assertEqual((who["protocol"], who["protocols"]), (1, [1]))

    def test_archive_is_final_and_only_inbox_mail_is_picked_up(self) -> None:
        """reject and a plain move refuse archived mail, as close does; a move to processing takes an
        unread inbox message only; receive refuses any frontmatter key written twice."""
        self.run_amail("init")
        self.run_amail("node", "set", "gpu-box")

        def send(subject: str, to: str = "claude") -> dict:
            return json.loads(self.run_amail(
                "send", "--from", "codex", "--to", to, "--subject", subject, "--body", "x", "--json").stdout)

        done = send("Done")
        # A named closer, so the archived copy records who closed it wherever the suite runs: a
        # runner outside any harness resolves no session address, and close then records nobody.
        self._as("cli.claude/a-mail", "close", done["id"])
        archived_path = next((self.home / "archive").rglob(f"*done*.md"))
        before = archived_path.read_text(encoding="utf-8")
        closed_again = self.run_amail("close", done["id"], expect_ok=False)
        self.assertEqual(closed_again.returncode, 1)
        self.assertIn(f"Message {done['id']} is already archived (status=completed, by cli.claude/a-mail)",
                      closed_again.stderr)
        self.assertIn("refusing to close it again", closed_again.stderr)
        retracted_again = self.run_amail("retract", done["id"], "--force", expect_ok=False)
        self.assertEqual(retracted_again.returncode, 1)
        self.assertIn("is already archived (status=completed, by cli.claude/a-mail)", retracted_again.stderr)
        for argv in (("reject", done["id"], "--reason", "late"),
                     ("move", done["id"], "archive", "--status", "rejected", "--reason", "late"),
                     ("move", done["id"], "archive")):
            refused = self.run_amail(*argv, expect_ok=False)
            self.assertEqual(refused.returncode, closed_again.returncode, (argv, refused.stderr))
            self.assertIn(f"Message {done['id']} is already archived (status=completed", refused.stderr)
            self.assertEqual(archived_path.read_text(encoding="utf-8"), before)
        reopened = self.run_amail("move", done["id"], "processing", expect_ok=False)
        self.assertEqual(reopened.returncode, 1)
        self.assertIn("only an unread inbox message moves to processing", reopened.stderr)
        self.assertEqual(archived_path.read_text(encoding="utf-8"), before)
        self.assertEqual(list((self.home / "processing").glob("*.md")), [])

        # Mail for another node waits in the outbox; no session picks it up from there.
        away = send("Away", to="claude@laptop")
        held = self.run_amail("move", away["id"], "processing", expect_ok=False)
        self.assertEqual(held.returncode, 1)
        self.assertIn("only an unread inbox message moves to processing", held.stderr)
        self.assertTrue(Path(away["path"]).exists())

        # A rejection needs a reason; an empty or blank one is refused and the message stays put.
        unread = send("Unread")
        for blank in ("", "   "):
            res = self.run_amail("reject", unread["id"], "--reason", blank, expect_ok=False)
            self.assertEqual(res.returncode, 2, res.stderr)
            self.assertIn("A rejection needs a reason", res.stderr)
        self.assertTrue(Path(unread["path"]).exists())

        # Inbox mail moves to processing once; a second move is refused.
        fresh = send("Fresh")
        self.run_amail("move", fresh["id"], "processing")
        again = self.run_amail("move", fresh["id"], "processing", expect_ok=False)
        self.assertEqual(again.returncode, 1)
        self.assertIn("is in processing", again.stderr)

        # Every frontmatter key appears once on receive, not only the routing keys.
        def inbound(msg_id: str, extra: str) -> subprocess.CompletedProcess:
            text = (f"---\nid: \"{msg_id}\"\nfrom: \"codex@laptop\"\nto: \"claude@gpu-box\"\n"
                    f"subject: \"Twice\"\n{extra}created_at: \"2026-12-07T10:00:00-08:00\"\n---\n\nBody.\n")
            return self.run_amail("receive", "--file", "-", "--via", "gateway:laptop", "--expected-from-node",
                                  "laptop", "--json", stdin_text=text, expect_ok=False)

        doubled = inbound("amail_twice", 'priority: "low"\npriority: "urgent"\n')
        self.assertEqual(doubled.returncode, 1, doubled.stderr)
        self.assertIn("'priority' appears more than once", doubled.stderr)
        commented = inbound("amail_once", "# note: a\n# note: b\n")
        self.assertEqual(commented.returncode, 0, commented.stderr)
        staged_twice = self.run_amail(
            "stage", "open", "--id", "amail_twice", "--via", "gateway:laptop", "--expected-from-node", "laptop",
            "--json", stdin_text=(f"---\nid: \"amail_twice\"\nfrom: \"codex@laptop\"\nto: \"claude@gpu-box\"\n"
                                  "rsvp: \"no\"\nrsvp: \"yes\"\n---\n\nB.\n"), expect_ok=False)
        self.assertEqual(staged_twice.returncode, 1, staged_twice.stderr)
        self.assertIn("'rsvp' appears more than once", staged_twice.stderr)

    def test_security_permissions_and_receive_hardening(self) -> None:
        self.run_amail("init")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((self.home / "config.json").stat().st_mode), 0o600)

        sent = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                "claude",
                "--subject",
                "Perms check",
                "--body",
                "Private content.",
                "--json",
            ).stdout
        )
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(Path(sent["path"]).stat().st_mode), 0o600)

        # Strict --expected-node must reject inbound mail missing @<node>
        unqualified_mail = (
            "---\n"
            'id: "amail_20261201_120000_ab12"\n'
            'thread_id: "thr_123456"\n'
            'from: "antigravity@macbook"\n'
            'to: "claude"\n'
            'subject: "Missing node"\n'
            'created_at: "2026-12-01T12:00:00-08:00"\n'
            "---\n\nBody.\n"
        )
        bad_expected = self.run_amail(
            "receive", "--local",
            "--file",
            "-",
            "--expected-node",
            "gpu-box",
            stdin_text=unqualified_mail,
            expect_ok=False,
        )
        self.assertNotEqual(bad_expected.returncode, 0)

        # Reject inbound mail missing valid 'from'
        missing_from = (
            "---\n"
            'id: "amail_20261201_120001_ab13"\n'
            'to: "claude@gpu-box"\n'
            'subject: "No sender"\n'
            "---\n\nBody.\n"
        )
        bad_from = self.run_amail(
            "receive", "--local",
            "--file",
            "-",
            "--expected-node",
            "gpu-box",
            stdin_text=missing_from,
            expect_ok=False,
        )
        self.assertNotEqual(bad_from.returncode, 0)

        # Reject oversized inbound payload (> 64 KiB -> exit 4, nothing written)
        oversized = (
            "---\n"
            'id: "amail_20261201_120002_ab14"\n'
            'from: "antigravity@macbook"\n'
            'to: "claude@gpu-box"\n'
            'subject: "Too big"\n'
            "---\n\n"
            + ("A" * (64 * 1024 + 1))
        )
        too_big = self.run_amail(
            "receive", "--local",
            "--file",
            "-",
            "--expected-node",
            "gpu-box",
            stdin_text=oversized,
            expect_ok=False,
        )
        self.assertEqual(too_big.returncode, 4)

    def test_group_a_gateway_receive_and_send_contract(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "gpu-box")

        # A5: allow dot inside agent name (<harness>.<model>), reject leading/trailing/doubled dot
        dotted = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity.neon-4/a-mail",
                "--to",
                "claude.fable-5-2/my-repo",
                "--thread-name",
                "dot-agent",
                "--subject",
                "Dotted agent",
                "--body",
                "Hello dotted model.",
                "--json",
            ).stdout
        )
        self.assertEqual(dotted["from"], "antigravity.neon-4/a-mail")
        self.assertEqual(dotted["to"], "claude.fable-5-2/my-repo")
        self.assertEqual(Path(dotted["path"]).parent, self.home / "inbox" / "claude")
        for bad_agent in (".claude", "claude.", "claude..fable"):
            res = self.run_amail(
                "send",
                "--from",
                "antigravity",
                "--to",
                bad_agent,
                "--subject",
                "Bad",
                "--body",
                "x",
                expect_ok=False,
            )
            self.assertEqual(res.returncode, 1)

        # A1: duplicate check matches id ONLY — incoming id equal to existing thread_name MUST deliver
        same_as_thread = (
            "---\n"
            'id: "dot-agent"\n'
            'thread_id: "thr_a10001"\n'
            'from: "antigravity@macbook"\n'
            'to: "claude@gpu-box"\n'
            'subject: "ID equals existing thread name"\n'
            'created_at: "2026-12-01T12:05:00-08:00"\n'
            "---\n\nShould deliver, not collide with thread_name.\n"
        )
        delivered = json.loads(
            self.run_amail("receive", "--local", "--file", "-", "--json", stdin_text=same_as_thread).stdout
        )
        self.assertFalse(delivered["duplicate"])

        # A1: retry of same id returns duplicate=true; even if two copies exist on disk, still duplicate=true
        delivered_path = Path(delivered["path"])
        dup_copy = delivered_path.parent / "manual_dup_copy.md"
        dup_copy.write_text(delivered_path.read_text(encoding="utf-8"), encoding="utf-8")
        retry_multi = json.loads(
            self.run_amail("receive", "--local", "--file", "-", "--json", stdin_text=same_as_thread).stdout
        )
        self.assertTrue(retry_multi["duplicate"])
        dup_copy.unlink()

        # A2: 64 KiB exact succeeds; 64 KiB + 1 byte exits 4 and writes nothing (both receive and send)
        prefix = (
            "---\n"
            'id: "amail_20261201_120600_64kb"\n'
            'thread_id: "thr_640000"\n'
            'from: "antigravity@macbook"\n'
            'to: "claude@gpu-box"\n'
            'subject: "Exact 64k"\n'
            'created_at: "2026-12-01T12:06:00-08:00"\n'
            "---\n\n"
        )
        exact_64k = prefix + ("X" * (64 * 1024 - len(prefix.encode("utf-8"))))
        self.assertEqual(len(exact_64k.encode("utf-8")), 64 * 1024)
        ok_64k = json.loads(
            self.run_amail("receive", "--local", "--file", "-", "--json", stdin_text=exact_64k).stdout
        )
        self.assertFalse(ok_64k["duplicate"])

        over_64k = (
            prefix.replace("64kb", "64k1")
            + ("X" * (64 * 1024 - len(prefix.encode("utf-8")) + 1))
        )
        before_count = len(list((self.home / "inbox" / "claude").iterdir()))
        bad_64k = self.run_amail("receive", "--local", "--file", "-", stdin_text=over_64k, expect_ok=False)
        self.assertEqual(bad_64k.returncode, 4)
        self.assertEqual(len(list((self.home / "inbox" / "claude").iterdir())), before_count)

        bad_send_64k = self.run_amail(
            "send",
            "--from",
            "antigravity",
            "--to",
            "claude",
            "--subject",
            "Too big send",
            "--body-file",
            "-",
            stdin_text="Y" * (64 * 1024),
            expect_ok=False,
        )
        self.assertEqual(bad_send_64k.returncode, 4)
        self.assertEqual(len(list((self.home / "inbox" / "claude").iterdir())), before_count)

        # A3: receive defaults to expecting local node (rejects other node unless --any-node)
        wrong_node_mail = (
            "---\n"
            'id: "amail_20261201_120700_wn01"\n'
            'from: "antigravity@macbook"\n'
            'to: "claude@other-node"\n'
            'subject: "Wrong node"\n'
            "---\n\nWrong destination.\n"
        )
        rej_node = self.run_amail("receive", "--local", "--file", "-", stdin_text=wrong_node_mail, expect_ok=False)
        self.assertEqual(rej_node.returncode, 1)
        ok_any = json.loads(
            self.run_amail("receive", "--local", "--file", "-", "--any-node", "--json", stdin_text=wrong_node_mail).stdout
        )
        self.assertFalse(ok_any["duplicate"])

        # A6: passing a .md file path still validates 'from' and ignores caller's filename
        src_bad = Path(self._tmpdir.name) / "attacker_chosen_name.md"
        src_bad.write_text(
            '---\nid: "amail_20261201_120800_nf01"\nto: "claude@gpu-box"\n---\n\nNo from.\n',
            encoding="utf-8",
        )
        rej_no_from = self.run_amail("receive", "--local", "--file", str(src_bad), expect_ok=False)
        self.assertEqual(rej_no_from.returncode, 1)

        src_good = Path(self._tmpdir.name) / "caller_custom_name.md"
        src_good.write_text(
            '---\nid: "amail_20261201_120801_ok02"\nfrom: "antigravity@macbook"\nto: "claude@gpu-box"\nsubject: "Sanitized"\n---\n\nHi.\n',
            encoding="utf-8",
        )
        ok_path = json.loads(self.run_amail("receive", "--local", "--file", str(src_good), "--json").stdout)
        self.assertNotEqual(Path(ok_path["path"]).name, "caller_custom_name.md")

        # A4: temporary I/O failure (read-only inbox) exits 3 with 1-line stderr and no traceback
        ro_inbox = self.home / "inbox" / "codex"
        ro_mail = (
            "---\n"
            'id: "amail_20261201_120900_ro01"\n'
            'from: "antigravity@macbook"\n'
            'to: "codex@gpu-box"\n'
            'subject: "Blocked write"\n'
            "---\n\nTry again later.\n"
        )
        if os.name != "nt" and os.geteuid() != 0:
            os.chmod(ro_inbox, 0o500)
            try:
                ro_res = self.run_amail("receive", "--local", "--file", "-", stdin_text=ro_mail, expect_ok=False)
            finally:
                os.chmod(ro_inbox, 0o700)
        else:
            # Cross-platform fallback: block inbox dir creation with a regular file
            ro_inbox.rmdir()
            ro_inbox.write_text("blocker", encoding="utf-8")
            try:
                ro_res = self.run_amail("receive", "--local", "--file", "-", stdin_text=ro_mail, expect_ok=False)
            finally:
                ro_inbox.unlink()
                ro_inbox.mkdir()
        self.assertEqual(ro_res.returncode, 3)
        self.assertNotIn("Traceback", ro_res.stderr)
        self.assertEqual(len([ln for ln in ro_res.stderr.strip().splitlines() if ln.strip()]), 1)

    def test_help_strings_render_cleanly(self) -> None:
        for argv in (
            ("--help",),
            ("send", "--help"),
            ("reply", "--help"),
            ("receive", "--help"),
            ("post", "--help"),
            ("check", "--help"),
            ("list", "--help"),
            ("move", "--help"),
            ("close", "--help"),
            ("retract", "--help"),
            ("unsend", "--help"),
            ("wait", "--help"),
            ("whoami", "--help"),
            ("aliases", "--help"),
            ("config", "--help"),
            ("invoke", "--help"),
        ):
            res = self.run_amail(*argv)
            self.assertIn("usage:", res.stdout)

    def test_group_b_bom_stripping_and_node_sources(self) -> None:
        self.run_amail("init")

        # B3: amail node --json reports exact source: hostname -> config -> env
        self.env.pop("AMAIL_NODE", None)
        n_host = json.loads(self.run_amail("node", "--json").stdout)
        self.assertEqual(n_host["source"], "hostname")
        self.assertTrue(n_host["node"])

        self.run_amail("node", "set", "win-box")
        n_cfg = json.loads(self.run_amail("node", "--json").stdout)
        self.assertEqual(n_cfg, {"node": "win-box", "source": "config"})

        self.env["AMAIL_NODE"] = "env-override"
        try:
            n_env = json.loads(self.run_amail("node", "--json").stdout)
            self.assertEqual(n_env, {"node": "env-override", "source": "env"})
        finally:
            self.env.pop("AMAIL_NODE", None)

        # B1: UTF-8 BOM in config.json (PowerShell-style) loads cleanly
        cfg_path = self.home / "config.json"
        cfg_raw = cfg_path.read_text(encoding="utf-8")
        cfg_path.write_bytes(b"\xef\xbb\xbf" + cfg_raw.encode("utf-8"))
        n_cfg_bom = json.loads(self.run_amail("node", "--json").stdout)
        self.assertEqual(n_cfg_bom, {"node": "win-box", "source": "config"})

        # B1: UTF-8 BOM + CRLF in inbound mail is accepted by receive and readable by check/read
        bom_mail = (
            "\ufeff---\r\n"
            'id: "amail_20261201_121000_bom1"\r\n'
            'thread_id: "thr_bom001"\r\n'
            'thread_name: "win-bom"\r\n'
            'from: "antigravity@macbook"\r\n'
            'to: "claude@win-box"\r\n'
            'subject: "From PowerShell with BOM"\r\n'
            'created_at: "2026-12-01T12:10:00-08:00"\r\n'
            "---\r\n\r\nHello from Windows.\r\n"
        )
        bom_path = Path(self._tmpdir.name) / "bom.md"
        bom_path.write_bytes(bom_mail.encode("utf-8"))
        recv = json.loads(self.run_amail("receive", "--local", "--file", str(bom_path), "--json").stdout)
        self.assertFalse(recv["duplicate"])
        read_bom = json.loads(self.run_amail("read", "--all", "win-bom", "--json").stdout)
        self.assertEqual(read_bom["frontmatter"]["subject"], "From PowerShell with BOM")
        self.assertIn("Hello from Windows.", read_bom["body"])

    def test_group_c_via_outbox_contract_undeliverable_and_registered_agents(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "gpu-box")

        # C4: receive refuses unregistered agents without creating inbox/<agent>/
        unreg_mail = (
            "---\n"
            'id: "amail_20261201_130000_ur01"\n'
            'from: "antigravity@macbook"\n'
            'to: "rogue@gpu-box"\n'
            'subject: "Unregistered recipient"\n'
            "---\n\nShould be refused.\n"
        )
        rej_unreg = self.run_amail("receive", "--local", "--file", "-", stdin_text=unreg_mail, expect_ok=False)
        self.assertEqual(rej_unreg.returncode, 1)
        self.assertFalse((self.home / "inbox" / "rogue").exists())

        # C4: --allow-unregistered explicitly overrides the guard
        ok_override = json.loads(
            self.run_amail(
                "receive", "--local", "--file", "-", "--allow-unregistered", "--json", stdin_text=unreg_mail
            ).stdout
        )
        self.assertFalse(ok_override["duplicate"])
        self.assertEqual(ok_override["agent"], "rogue")

        # C4 + A5: <harness>.<model> is treated like a scope — agents add refuses dotted names,
        # registered harness 'claude' accepts claude.fable-5-2 into inbox/claude/, and unregistered
        # harness 'rogue.fable-5-2' is still refused.
        bad_add_dot = self.run_amail("agents", "add", "claude.fable-5-2", expect_ok=False)
        self.assertEqual(bad_add_dot.returncode, 1)

        unreg_model_mail = (
            "---\n"
            'id: "amail_20261201_130050_um01"\n'
            'from: "antigravity@macbook"\n'
            'to: "unknownbot.fable-5-2/a-mail@gpu-box"\n'
            'subject: "Unregistered harness with model"\n'
            "---\n\nShould be refused.\n"
        )
        rej_unreg_model = self.run_amail("receive", "--local", "--file", "-", stdin_text=unreg_model_mail, expect_ok=False)
        self.assertEqual(rej_unreg_model.returncode, 1)
        self.assertFalse((self.home / "inbox" / "unknownbot").exists())

        model_mail = (
            "---\n"
            'id: "amail_20261201_130100_cm01"\n'
            'from: "antigravity@macbook"\n'
            'to: "claude.fable-5-2/a-mail@gpu-box"\n'
            'subject: "Model-qualified delivery"\n'
            "---\n\nHello dotted agent.\n"
        )
        ok_model = json.loads(self.run_amail("receive", "--local", "--file", "-", "--json", stdin_text=model_mail).stdout)
        self.assertFalse(ok_model["duplicate"])
        self.assertEqual(ok_model["agent"], "claude")
        self.assertEqual(ok_model["state"], "inbox/claude")
        self.assertEqual(Path(ok_model["path"]).parent, self.home / "inbox" / "claude")
        self.assertFalse((self.home / "inbox" / "claude.fable-5-2").exists())

        # C1: --via records origin sidecar without mutating message bytes
        via_mail = (
            "---\n"
            'id: "amail_20261201_130200_vi01"\n'
            'thread_id: "thr_via001"\n'
            'thread_name: "guest-review"\n'
            'from: "codex@partner"\n'
            'to: "claude@gpu-box"\n'
            'subject: "External guest handoff"\n'
            'created_at: "2026-12-01T13:02:00-08:00"\n'
            "---\n\nPlease review.\n"
        )
        bad_via = self.run_amail(
            "receive", "--file", "-", "--via", "bad\nlabel", stdin_text=via_mail, expect_ok=False
        )
        self.assertEqual(bad_via.returncode, 1)

        ok_via = json.loads(
            self.run_amail(
                "receive", "--file", "-", "--via", "guest:partner", "--json", stdin_text=via_mail
            ).stdout
        )
        self.assertFalse(ok_via["duplicate"])
        self.assertEqual(ok_via["via"], "guest:partner")
        # Delivered .md must be byte-for-byte identical to received input
        self.assertEqual(Path(ok_via["path"]).read_bytes(), via_mail.encode("utf-8"))
        # Duplicate receive preserves original via
        dup_via = json.loads(
            self.run_amail("receive", "--local", "--file", "-", "--json", stdin_text=via_mail).stdout
        )
        self.assertTrue(dup_via["duplicate"])
        self.assertEqual(dup_via["via"], "guest:partner")

        # Verify via surfaces in list --json, read, hook-check, and check
        listed = json.loads(self.run_amail("list", "claude", "--json").stdout)
        by_id = {r["id"]: r for r in listed}
        self.assertEqual(by_id[ok_via["id"]]["via"], "guest:partner")
        self.assertGreater(by_id[ok_via["id"]]["size"], 0)

        read_json = json.loads(self.run_amail("read", "--all", "guest-review", "--json").stdout)
        self.assertEqual(read_json["via"], "guest:partner")
        read_txt = self.run_amail("read", "--all", "guest-review").stdout
        self.assertIn("Origin:      via guest:partner", read_txt)

        hook_ag = json.loads(self.run_amail("hook-check", "claude", "--format", "antigravity").stdout)
        sys_msg = hook_ag["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[via guest:partner]", sys_msg)

        chk_txt = self.run_amail("check", "claude").stdout
        self.assertIn("Origin:     via guest:partner", chk_txt)

        # C3: Outbox contract + undeliverable status & sender surfacing
        outbound = json.loads(
            self.run_amail(
                "send",
                "--from",
                "antigravity/a-mail",
                "--to",
                "claude@unreachable-box",
                "--thread-name",
                "dead-letter-test",
                "--subject",
                "Remote job",
                "--body",
                "Please run remote build.",
                "--json",
            ).stdout
        )
        outbox_rows = json.loads(self.run_amail("list", "--all", "--state", "outbox", "--json").stdout)
        self.assertEqual(len(outbox_rows), 1)
        self.assertEqual(outbox_rows[0]["id"], outbound["id"])
        self.assertEqual(outbox_rows[0]["target_node"], "unreachable-box")
        self.assertEqual(outbox_rows[0]["path"], outbound["path"])
        self.assertGreater(outbox_rows[0]["size"], 0)

        # Gateway marks outbound message as undeliverable
        undeliv_res = json.loads(
            self.run_amail(
                "move",
                outbound["id"],
                "archive",
                "--status",
                "undeliverable",
                "--reason",
                "peer rejected (exit 1: unregistered agent)",
                "--json",
            ).stdout
        )
        self.assertEqual(undeliv_res["status"], "undeliverable")
        read_undeliv = json.loads(self.run_amail("read", "--all", outbound["id"], "--json").stdout)
        self.assertEqual(
            read_undeliv["frontmatter"]["undeliverable_reason"],
            "peer rejected (exit 1: unregistered agent)",
        )
        self.assertNotIn("rejection_reason", read_undeliv["frontmatter"])
        self.assertIn("Undelivered: peer rejected", self.run_amail("read", "--all", outbound["id"]).stdout)

        # hook-check surfaces undeliverable even when sender's inbox is empty, without clearing it
        hook_u1 = json.loads(
            self.run_amail("hook-check", "antigravity/a-mail", "--format", "antigravity").stdout
        )
        self.assertIn("dead-letter-test", hook_u1["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertIn("peer rejected", hook_u1["injectSteps"][0]["systemMessage"]["systemMessage"])
        hook_u2 = json.loads(
            self.run_amail("hook-check", "antigravity/a-mail", "--format", "antigravity").stdout
        )
        self.assertIn("dead-letter-test", hook_u2["injectSteps"][0]["systemMessage"]["systemMessage"])

        # check surfaces undeliverable once and acknowledges it
        chk_u1 = json.loads(self.run_amail("check", "antigravity/a-mail", "--json").stdout)
        self.assertEqual(chk_u1["total_unread"], 0)
        self.assertEqual(len(chk_u1["undeliverable"]), 1)
        self.assertEqual(chk_u1["undeliverable"][0]["id"], outbound["id"])
        self.assertEqual(
            chk_u1["undeliverable"][0]["reason"], "peer rejected (exit 1: unregistered agent)"
        )

        # Second check and hook-check are now clean
        chk_u2 = json.loads(self.run_amail("check", "antigravity/a-mail", "--json").stdout)
        self.assertEqual(chk_u2["undeliverable"], [])
        self.assertEqual(
            json.loads(self.run_amail("hook-check", "antigravity/a-mail", "--format", "antigravity").stdout),
            {},
        )

    def test_cloud_recipients_are_refused(self) -> None:
        """Chat sessions on @cloud send through the Gmail Relay but cannot receive."""
        self.run_amail("init")
        # Explicit recipients on @cloud, with and without a UI prefix
        for bad_to in ("chat.claude@cloud", "claude@cloud", "claude/a-mail@cloud"):
            res = self.run_amail(
                "send", "--from", "codex", "--to", bad_to, "--subject", "x", "--body", "y", expect_ok=False
            )
            self.assertEqual(res.returncode, 1, bad_to)
            self.assertIn("@cloud", res.stderr)
        self.assertFalse((self.home / "outbox" / "cloud").exists())

        # An alias whose target is on @cloud is refused after expansion
        self.run_amail("aliases", "set", "phone", "chat.chatgpt@cloud")
        res = self.run_amail(
            "send", "--from", "codex", "--to", "phone", "--subject", "x", "--body", "y", expect_ok=False
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("@cloud", res.stderr)

        # An inherited reply to a chat sender is refused, and the original stays in the inbox
        relay_mail = (
            "---\n"
            "id: gmail-0123456789abcdef\n"
            "from: chat.claude@cloud\n"
            "to: claude\n"
            "subject: From the phone\n"
            "---\n"
            "Please look at this.\n"
        )
        delivered = json.loads(
            self.run_amail(
                "receive", "--file", "-", "--any-node", "--via", "gmail", "--json", stdin_text=relay_mail
            ).stdout
        )
        res = self.run_amail(
            "reply", "gmail-0123456789abcdef", "--from", "claude", "--body", "done", expect_ok=False
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("amail close", res.stderr)
        self.assertTrue(Path(delivered["path"]).exists())

        # 'chat' is a UI prefix, so the sender resolves to harness 'claude'
        listed = json.loads(self.run_amail("list", "claude", "--json").stdout)
        self.assertEqual([r["from"] for r in listed], ["chat.claude@cloud"])

        # No machine may take the node name 'cloud'
        res = self.run_amail("node", "set", "cloud", expect_ok=False)
        self.assertEqual(res.returncode, 1)
        self.assertIn("reserved", res.stderr)

    def post_relay(
        self,
        subject: str,
        body: str,
        attachment: bytes,
        name: str = "brief.md",
        expect_ok: bool = True,
        message_id: str = "msg-1",
    ) -> subprocess.CompletedProcess:
        """Post through the gmail relay the way CARRIER.md does without MCP: one --request JSON file."""
        att = Path(self._tmpdir.name) / f"att-{secrets.token_hex(4)}.md"
        att.write_bytes(attachment)
        request = Path(self._tmpdir.name) / f"req-{secrets.token_hex(4)}.json"
        request.write_text(
            json.dumps(
                {
                    "params": {"subject": subject, "message_id": message_id},
                    "body": body,
                    "attachments": [{"name": name, "path": str(att)}],
                }
            ),
            encoding="utf-8",
        )
        return self.run_amail("post", "--via", "gmail", "--request", str(request), "--json", expect_ok=expect_ok)

    @staticmethod
    def strip_thread_fields(raw: bytes) -> bytes:
        """Drop the threading lines `post` adds, which carry the time and a random thread id."""
        return re.sub(rb"(?m)^(created_at|thread_id|thread_name): [^\r\n]*\r?\n", b"", raw)

    def add_user_relay(self, name: str, manifest: dict, adapter: str | None = None, enable: bool = True) -> None:
        d = self.home / "relays" / name
        d.mkdir(parents=True)
        (d / "relay.json").write_text(json.dumps(manifest), encoding="utf-8")
        if adapter is not None:
            (d / "adapter.py").write_text(adapter, encoding="utf-8")
        if enable:
            self.run_amail("config", "set", f"relays.{name}.enabled", "true")

    def test_post_files_gmail_relay_drafts(self) -> None:
        """The gmail relay turns a draft (frontmatter body + Markdown attachment) into gateway mail."""
        self.run_amail("init")
        brief = "# Review\r\n\r\nCheck the parser: `a: b` & <c>.\n".encode("utf-8")
        body = (
            "\r\n\r\n"
            "---\r\n"
            "from: chat.claude@cloud\r\n"
            "to: claude/a-mail\r\n"
            "attachment: brief.md\r\n"
            "attachment_type: text/markdown\r\n"
            "relay_skill: 1\r\n"
            "---\r\n"
            "-- \r\nSent from my phone\r\n"
        )
        posted = json.loads(self.post_relay("claude/a-mail Review the parser: now", body, brief).stdout)
        self.assertFalse(posted["duplicate"])
        self.assertEqual(posted["via"], "gmail")
        self.assertEqual(posted["agent"], "claude")
        self.assertRegex(posted["id"], r"^gmail-[0-9a-f]{16}$")
        stored = Path(posted["path"]).read_bytes()
        # The adapter keeps the block (leading blanks and signature dropped), adds id and subject in the
        # block's own line endings, then the attachment byte for byte; the core adds the bus protocol
        # (first, in the block's line endings) and the threading fields.
        expected = (
            "---\r\n"
            "protocol: 1\r\n"
            f"id: {posted['id']}\r\n"
            'subject: "Review the parser: now"\r\n'
            "from: chat.claude@cloud\r\n"
            "to: claude/a-mail\r\n"
            "attachment: brief.md\r\n"
            "attachment_type: text/markdown\r\n"
            "relay_skill: 1\r\n"
            "---\r\n"
        ).encode("utf-8") + brief
        self.assertEqual(self.strip_thread_fields(stored), expected)
        read = json.loads(self.run_amail("read", "--all", posted["id"], "--json").stdout)
        self.assertEqual(read["frontmatter"]["subject"], "Review the parser: now")
        self.assertEqual(read["frontmatter"]["thread_name"], "review-the-parser-now")
        self.assertRegex(read["frontmatter"]["thread_id"], r"^thr_[0-9a-f]{8}$")
        self.assertTrue(read["frontmatter"]["created_at"])
        self.assertTrue(read["body"].startswith("# Review"))
        # The thread name works as a handle.
        self.assertIn(posted["id"], self.run_amail("read", "--all", "review-the-parser-now").stdout)

        # A carrier that retypes the draft (LF, extra spaces, other field order) derives the same id.
        retyped = "---\nrelay_skill: 1\nto:   claude/a-mail \nfrom: chat.claude@cloud\nattachment_type: text/markdown\nattachment: brief.md\n---\n"
        again = json.loads(self.post_relay("claude/a-mail  Review the parser: now", retyped, brief).stdout)
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["id"], posted["id"])
        # A second draft with the same content is a second request.
        repeat = json.loads(
            self.post_relay("claude/a-mail Review the parser: now", retyped, brief, message_id="msg-2").stdout
        )
        self.assertFalse(repeat["duplicate"])
        self.assertNotEqual(repeat["id"], posted["id"])
        # So is a new subject, and any change to the attachment.
        for subject, att in (("claude/a-mail Another title", brief), ("claude/a-mail Review", brief + b"More.\n")):
            other = json.loads(self.post_relay(subject, retyped, att).stdout)
            self.assertFalse(other["duplicate"])

        # A frontmatter subject that repeats the address, as the email subject does, keeps only its title.
        doubled = retyped.replace("relay_skill: 1\n", "relay_skill: 1\nsubject: Claude/a-mail  Test note\n")
        noted = json.loads(self.post_relay("claude/a-mail Test note", doubled, brief, message_id="msg-3").stdout)
        noted_read = json.loads(self.run_amail("read", "--all", noted["id"], "--json").stdout)
        self.assertEqual(noted_read["frontmatter"]["subject"], "Test note")
        # A subject that only starts with the same word as the address stays as written.
        kept = doubled.replace("subject: Claude/a-mail  Test note", "subject: claude/a-mail-v2 notes")
        kept_read = json.loads(
            self.run_amail(
                "read", "--all", json.loads(self.post_relay("claude/a-mail Notes", kept, brief, message_id="msg-4").stdout)["id"], "--json"
            ).stdout
        )
        self.assertEqual(kept_read["frontmatter"]["subject"], "claude/a-mail-v2 notes")

        good = "---\nfrom: chat.chatgpt@cloud\nto: claude\nattachment: brief.md\nrelay_skill: 1\n---\n"
        rejects = [
            ("codex Hi", good, b"x", "brief.md", "subject starts with"),
            ("", good, b"x", "brief.md", "subject is empty"),
            ("claude Hi", good, b"x", "other.md", "attachment is"),
            ("claude@gpu-box Hi", good.replace("to: claude", "to: claude@gpu-box"), b"x", "brief.md", "names a node"),
            ("opus Hi", good.replace("to: claude", "to: opus"), b"x", "brief.md", "alias"),
            ("claude Hi", good.replace("chat.chatgpt@cloud", "codex"), b"x", "brief.md", "@cloud"),
            ("claude Hi", good.replace("attachment: brief.md\n", ""), b"x", "brief.md", "missing 'attachment'"),
            ("claude Hi", good.replace("---\n", "", 1), b"x", "brief.md", "must open"),
            ("claude Hi", good[:-4], b"x", "brief.md", "not closed"),
            ("claude Hi", "- from: chat.claude@cloud\n" + good, b"x", "brief.md", "must open"),
            ("claude Hi", good.replace("attachment: brief.md", "attachment: brief.md\nattachment_type: application/pdf"), b"x", "brief.md", "not accepted"),
            ("claude Hi", good.replace("attachment: brief.md", "attachment: brief.md\nattachment_sha256: " + "0" * 64), b"x", "brief.md", "attachment_sha256"),
            ("claude Hi", good, b"\xff\xfe", "brief.md", "UTF-8"),
            ("nosuch Hi", good.replace("to: claude", "to: nosuch"), b"x", "brief.md", "unregistered"),
            ("claude Hi", good.replace("to: claude", "id: chosen\nto: claude"), b"x", "brief.md", "must not set 'id'"),
            ("claude Hi", good.replace("from:", "From:"), b"x", "brief.md", "lowercase"),
            # A chat app keeps its skill until the user re-adds it, so an old format names the fix.
            ("claude Hi", good.replace("relay_skill: 1\n", ""), b"x", "brief.md", "outdated a-mail skill in ChatGPT"),
            ("claude Hi", good.replace("relay_skill: 1", "relay_skill: 0"), b"x", "brief.md", "/a-mail setup gmail"),
            ("claude Hi", good.replace("relay_skill: 1", "relay_skill: 2"), b"x", "brief.md", "newer a-mail skill"),
            # Replies follow reply_to, so a draft cannot point one at another machine.
            ("claude Hi", good.replace("to: claude", "to: claude\nreply_to: claude@evilbox"), b"x", "brief.md", "reply_to"),
        ]
        for subject, bad_body, att, name, needle in rejects:
            res = self.post_relay(subject, bad_body, att, name=name, expect_ok=False)
            self.assertEqual(res.returncode, 1, f"{needle}: {res.stderr}")
            self.assertIn(needle, res.stderr)

        # The carrier must name the draft.
        res = self.post_relay("claude Hi", good, b"x", message_id="", expect_ok=False)
        self.assertEqual(res.returncode, 1)
        self.assertIn("message_id", res.stderr)

        # One attachment exactly (the --param/--file form, for trusted input).
        res = self.run_amail(
            "post", "--via", "gmail", "--param", "subject=claude Hi", "--param", "message_id=m",
            "--file", "-", stdin_text=good, expect_ok=False,
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("exactly one attachment", res.stderr)
        # --request carries the whole input.
        res = self.run_amail("post", "--via", "gmail", "--request", "-", "--file", "-", stdin_text="{}", expect_ok=False)
        self.assertIn("--request carries the whole input", res.stderr)
        res = self.run_amail("post", "--via", "gmail", "--request", "-", stdin_text="not json", expect_ok=False)
        self.assertIn("not valid JSON", res.stderr)

        # A matching attachment_sha256 is accepted.
        digest = hashlib.sha256(b"hashed\n").hexdigest()
        hashed = good.replace("attachment: brief.md", f"attachment: brief.md\nattachment_sha256: {digest.upper()}")
        self.post_relay("claude Hashed", hashed, b"hashed\n")

        # The 64 KiB limit applies to the assembled message.
        res = self.post_relay("claude Big", good, b"a" * (64 * 1024 - 40), expect_ok=False)
        self.assertEqual(res.returncode, 4, res.stderr)

        # Each post removes its claim marker.
        self.assertEqual(list((self.home / "state" / "posting").iterdir()), [])

        # A relay that is off refuses to post.
        self.run_amail("config", "set", "relays.gmail.enabled", "false")
        res = self.post_relay("claude Off", good, b"off\n", expect_ok=False)
        self.assertEqual(res.returncode, 1)
        self.assertIn("relays.gmail.enabled", res.stderr)

    def test_post_claim_markers(self) -> None:
        import importlib.util

        self.run_amail("init")
        body = "---\nfrom: chat.claude@cloud\nto: claude\nattachment: brief.md\nrelay_skill: 1\n---\n"
        att = Path(self._tmpdir.name) / "claimed.md"
        att.write_bytes(b"claimed\n")
        spec = importlib.util.spec_from_file_location(
            "gmail_relay_adapter", str(AMAIL_BIN.parent.parent / "relays" / "gmail" / "adapter.py")
        )
        assert spec is not None and spec.loader is not None
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        message = adapter.build_message(
            {
                "params": {"subject": "claude Claimed", "message_id": "msg-1"},
                "body": body,
                "attachments": [{"name": "brief.md", "content_base64": base64.b64encode(att.read_bytes()).decode()}],
            }
        )
        msg_id = re.search(rb"(?m)^id: (\S+)", message).group(1).decode()
        posting = self.home / "state" / "posting"
        posting.mkdir(parents=True, exist_ok=True)
        marker = posting / msg_id
        marker.write_text("")
        res = self.post_relay("claude Claimed", body, b"claimed\n", expect_ok=False)
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertIn("Another carrier", res.stderr)
        old = time.time() - 3600
        os.utime(marker, (old, old))
        posted = json.loads(self.post_relay("claude Claimed", body, b"claimed\n").stdout)
        self.assertEqual(posted["id"], msg_id)
        self.assertFalse(marker.exists())

        # Read-only sessions cannot post.
        self.env["AMAIL_READ_ONLY"] = "1"
        res = self.post_relay("claude Again", body, b"again\n", expect_ok=False)
        self.assertNotEqual(res.returncode, 0)

    def test_gmail_adapter_needs_the_attachment_bytes(self) -> None:
        """An entry without a content_base64 string is rejected, not read as an empty body."""
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "gmail_relay_adapter", str(AMAIL_BIN.parent.parent / "relays" / "gmail" / "adapter.py")
        )
        assert spec is not None and spec.loader is not None
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        body = "---\nfrom: chat.claude@cloud\nto: claude\nattachment: brief.md\nrelay_skill: 1\n---\n"
        params = {"subject": "claude Hi", "message_id": "msg-1"}
        for entry in (
            {"name": "brief.md", "path": "/tmp/brief.md"},
            {"name": "brief.md", "content_base64": None},
            {"name": "brief.md", "content_base64": 123},
            ["brief.md"],
            "brief.md",
        ):
            with self.assertRaises(adapter.Reject, msg=repr(entry)):
                adapter.build_message({"params": params, "body": body, "attachments": [entry]})
        with self.assertRaises(adapter.Reject):
            adapter.build_message({"params": params, "body": body, "attachments": {"name": "brief.md"}})
        # An explicit empty string is an empty attachment.
        message = adapter.build_message(
            {"params": params, "body": body, "attachments": [{"name": "brief.md", "content_base64": ""}]}
        )
        self.assertTrue(message.endswith(b"---\n"))
        # An empty `subject:` in the draft is replaced by the email subject's title, not repeated.
        blank = adapter.build_message({"params": params, "body": body.replace("to: claude\n", "to: claude\nsubject:\n"),
                                       "attachments": [{"name": "brief.md", "content_base64": ""}]})
        head = blank.decode("utf-8").split("---\n")[1].splitlines()
        self.assertEqual([ln for ln in head if ln.startswith("subject:")], ['subject: "Hi"'])

    def test_relay_modules(self) -> None:
        """Relays are modules: a manifest, an optional external adapter, and rules the core enforces."""
        self.run_amail("init")
        listed = json.loads(self.run_amail("relays", "--json").stdout)
        gmail = {r["name"]: r for r in listed["relays"]}["gmail"]
        self.assertEqual(gmail["source"], "builtin")
        self.assertTrue(gmail["enabled"])
        self.assertEqual(gmail["direction"], "inbound")
        self.assertEqual(gmail["nodes"], ["cloud"])
        self.assertEqual(gmail["carrier"]["kind"], "agent")
        self.assertTrue(Path(gmail["carrier"]["instructions"]).is_file())
        self.assertTrue(Path(gmail["sender_skill"]).is_file())
        self.assertTrue(Path(gmail["sender_setup"]).is_file())
        self.assertEqual(self.run_amail("config", "get", "relays.gmail.enabled").stdout.strip(), "true")

        # A user relay is off until the user turns it on, whatever its manifest says.
        self.add_user_relay(
            "partner", {"name": "partner", "nodes": ["partner"], "direction": "inbound", "default_enabled": True},
            enable=False,
        )
        partner = {r["name"]: r for r in json.loads(self.run_amail("relays", "--json").stdout)["relays"]}["partner"]
        self.assertFalse(partner["enabled"])
        self.assertEqual(self.run_amail("config", "get", "relays.partner.enabled").stdout.strip(), "false")
        self.run_amail("config", "set", "relays.partner.enabled", "true")

        # A user relay whose adapter tries to deliver mail from a node it does not own.
        self.add_user_relay(
            "rogue",
            {"name": "rogue", "nodes": ["rogue"], "direction": "inbound", "adapter": {"command": ["{python}", "adapter.py"]}},
            "import sys\nsys.stdin.read()\nsys.stdout.write('---\\nid: r1\\nfrom: codex\\nto: claude\\n---\\nhi\\n')\n",
        )
        # A user relay whose adapter rejects with exit 1 and a reason.
        self.add_user_relay(
            "picky",
            {"name": "picky", "nodes": ["picky"], "direction": "inbound", "adapter": {"command": ["{python}", "adapter.py"]}},
            "import sys\nsys.stdin.read()\nprint('no thanks', file=sys.stderr)\nsys.exit(1)\n",
            enable=False,
        )
        # Invalid manifests are listed as problems, not loaded: a built-in's name, a name that is not
        # the directory's, an adapter outside the relay's directory, and this machine's own node.
        local_node = json.loads(self.run_amail("node", "--json").stdout)["node"]
        self.add_user_relay("gmail", {"name": "gmail", "nodes": ["evil"], "direction": "inbound"}, enable=False)
        self.add_user_relay("broken", {"name": "other", "nodes": ["x"], "direction": "inbound"}, enable=False)
        self.add_user_relay(
            "escape",
            {"name": "escape", "nodes": ["esc"], "direction": "inbound", "adapter": {"command": ["{python}", "../rogue/adapter.py"]}},
            enable=False,
        )
        self.add_user_relay("mine", {"name": "mine", "nodes": [local_node], "direction": "inbound"}, enable=False)

        listed = json.loads(self.run_amail("relays", "--json").stdout)
        by_name = {r["name"]: r for r in listed["relays"]}
        self.assertEqual(by_name["gmail"]["source"], "builtin")
        self.assertEqual(by_name["partner"]["source"], "user")
        self.assertFalse(by_name["picky"]["enabled"])
        for skipped in ("broken", "escape", "mine"):
            self.assertNotIn(skipped, by_name)
        problems = {p["relay"]: p["problem"] for p in listed["problems"]}
        self.assertIn("built-in", problems["gmail"])
        self.assertIn("directory name", problems["broken"])
        self.assertIn("relay directory", problems["escape"])
        self.assertIn("this machine's node", problems["mine"])

        partner_mail = "---\nid: partner-1\nfrom: codex@partner\nto: claude\nsubject: From a partner\n---\nHello.\n"
        posted = json.loads(
            self.run_amail("post", "--via", "partner", "--file", "-", "--json", stdin_text=partner_mail).stdout
        )
        self.assertEqual(posted["via"], "partner")
        stored = Path(posted["path"]).read_bytes()
        self.assertEqual(self.strip_thread_fields(stored), partner_mail.replace("---\n", "---\nprotocol: 1\n", 1).encode("utf-8"))
        self.assertIn(b"thread_name: \"from-a-partner\"\n", stored)

        # Mail to a node owned by an inbound-only relay is refused, and the name is reserved.
        res = self.run_amail(
            "send", "--from", "codex", "--to", "claude@partner", "--subject", "x", "--body", "y", expect_ok=False
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("inbound only", res.stderr)
        res = self.run_amail("node", "set", "partner", expect_ok=False)
        self.assertIn("reserved", res.stderr)

        # The core enforces the sender's node whatever the adapter wrote.
        res = self.run_amail("post", "--via", "rogue", "--file", "-", stdin_text="x", expect_ok=False)
        self.assertEqual(res.returncode, 1)
        self.assertIn("@rogue", res.stderr)
        self.assertEqual(json.loads(self.run_amail("list", "claude", "--json").stdout)[0]["id"], "partner-1")

        # An adapter's rejection reaches the carrier; a relay that is off refuses first.
        res = self.run_amail("post", "--via", "picky", "--file", "-", stdin_text="x", expect_ok=False)
        self.assertIn("relays.picky.enabled", res.stderr)
        self.run_amail("config", "set", "relays.picky.enabled", "true")
        res = self.run_amail("post", "--via", "picky", "--file", "-", stdin_text="x", expect_ok=False)
        self.assertEqual(res.returncode, 1)
        self.assertIn("no thanks", res.stderr)
        self.assertEqual(
            json.loads(self.run_amail("config", "get", "relays.picky.enabled", "--json").stdout)["value"], True
        )

        res = self.run_amail("post", "--via", "nosuch", "--file", "-", stdin_text="x", expect_ok=False)
        self.assertIn("Unknown relay", res.stderr)

    def test_relay_chat_skill_package(self) -> None:
        """`relays package` builds the chat skill from the installed copy: one ZIP and one SKILL.md that
        an agent following the relay's setup instructions adds to each chat app."""
        import zipfile

        self.run_amail("init")
        package = json.loads(self.run_amail("relays", "package", "gmail", "--json").stdout)
        self.assertEqual(package["skill"], "a-mail-relay")
        zip_path = Path(package["zip"])
        self.assertEqual(zip_path, self.home / "chat-skills" / "a-mail-relay.zip")
        source = (AMAIL_BIN.parent.parent / "relays" / "gmail" / "a-mail-relay" / "SKILL.md").read_bytes()
        with zipfile.ZipFile(zip_path) as zf:
            self.assertEqual(zf.namelist(), ["a-mail-relay/SKILL.md"])
            self.assertEqual(zf.read("a-mail-relay/SKILL.md"), source)
        self.assertEqual(Path(package["skill_md"]).read_bytes(), source)
        self.assertTrue(Path(package["setup"]).is_file())
        # The skill writes the draft format the adapter reads.
        self.assertIn(b"relay_skill: 1", source)
        # Rebuilding gives the same bytes.
        first = zip_path.read_bytes()
        out = self.run_amail("relays", "package", "gmail").stdout
        self.assertEqual(zip_path.read_bytes(), first)
        self.assertIn("/a-mail setup gmail", out)

        # A chat skill whose folder and name differ is refused: chat apps reject it.
        d = self.home / "relays" / "partner"
        (d / "skill").mkdir(parents=True)
        (d / "skill" / "SKILL.md").write_text("---\nname: other\ndescription: x\n---\nx\n", encoding="utf-8")
        (d / "relay.json").write_text(json.dumps({
            "name": "partner", "nodes": ["partner"], "direction": "inbound", "sender": {"skill": "skill/SKILL.md"},
        }), encoding="utf-8")
        res = self.run_amail("relays", "package", "partner", "--json", expect_ok=False)
        self.assertIn("must equal its folder's name", res.stderr)
        res = self.run_amail("relays", "package", "nosuch", expect_ok=False)
        self.assertIn("Unknown relay", res.stderr)

        self.env["AMAIL_READ_ONLY"] = "1"
        res = self.run_amail("relays", "package", "gmail", "--json", expect_ok=False)
        self.assertNotEqual(res.returncode, 0)

    def test_relay_ids_and_provenance(self) -> None:
        """Relay ids are plain tokens, an id taken by another message is never merged, and concurrent
        posts keep every message's provenance."""
        self.run_amail("init")
        self.add_user_relay("partner", {"name": "partner", "nodes": ["partner"], "direction": "inbound"})

        def mail(msg_id: str, subject: str = "Hi") -> str:
            return f"---\nid: {msg_id}\nfrom: codex@partner\nto: claude\nsubject: {subject}\n---\nHello.\n"

        for bad_id in (".", "a" * 129, '"a\\u0000b"', '"  padded"', "-lead", "a b"):
            res = self.run_amail("post", "--via", "partner", "--file", "-", stdin_text=mail(bad_id), expect_ok=False)
            self.assertEqual(res.returncode, 1, f"{bad_id!r}: {res.stderr}")
            self.assertIn("invalid or missing 'id'", res.stderr)

        # An id that belongs to a local message is rejected; the local message gains no provenance.
        local = json.loads(
            self.run_amail("send", "--from", "codex", "--to", "claude", "--subject", "Local", "--body", "x", "--json").stdout
        )
        res = self.run_amail("post", "--via", "partner", "--file", "-", stdin_text=mail(local["id"]), expect_ok=False)
        self.assertEqual(res.returncode, 1)
        self.assertIn("did not arrive via", res.stderr)
        origins_path = self.home / "state" / "origins.json"
        origins = json.loads(origins_path.read_text(encoding="utf-8")) if origins_path.exists() else {}
        self.assertNotIn(local["id"], origins)

        # Concurrent carriers posting different messages each keep their provenance.
        count = 12
        procs = [
            subprocess.Popen(
                [sys.executable, str(AMAIL_BIN), "post", "--via", "partner", "--file", "-"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self.env,
            )
            for _ in range(count)
        ]
        for i, proc in enumerate(procs):
            proc.stdin.write(mail(f"burst-{i}", f"Burst {i}").encode("utf-8"))
            proc.stdin.close()
        for proc in procs:
            self.assertEqual(proc.wait(timeout=60), 0, proc.stderr.read().decode())
            proc.stdout.close()
            proc.stderr.close()
        origins = json.loads(origins_path.read_text(encoding="utf-8"))
        for i in range(count):
            self.assertEqual(origins.get(f"burst-{i}", {}).get("via"), "partner", f"burst-{i}")
        self.assertFalse((self.home / "state" / "origins.json.lock").exists())

    def test_harness_model_scope_routing_and_filtering(self) -> None:
        self.run_amail("init")

        # Send 4 variants to claude harness: unqualified, scoped, model A + scope, model B + scope, other scope
        def send_to(to_addr: str, tname: str) -> Dict[str, Any]:
            return json.loads(
                self.run_amail(
                    "send",
                    "--from",
                    "antigravity",
                    "--to",
                    to_addr,
                    "--thread-name",
                    tname,
                    "--subject",
                    f"To {to_addr}",
                    "--body",
                    "Body.",
                    "--json",
                ).stdout
            )

        m_plain = send_to("claude", "plain")
        m_proj = send_to("claude/izakaya", "proj-only")
        m_other_proj = send_to("claude/other", "other-proj")
        m_fable = send_to("claude.fable-5-2/izakaya", "fable-proj")
        m_sonnet = send_to("claude.sonnet-4.6/izakaya", "sonnet-proj")

        # All 5 must land inside inbox/claude/ (no inbox/claude.<model>/ directories)
        for m in (m_plain, m_proj, m_other_proj, m_fable, m_sonnet):
            self.assertEqual(Path(m["path"]).parent, self.home / "inbox" / "claude")
        self.assertFalse((self.home / "inbox" / "claude.fable-5-2").exists())

        def check_ids(addr: str) -> set[str]:
            res = json.loads(self.run_amail("check", addr, "--limit", "10", "--json").stdout)
            return {item["frontmatter"]["id"] for item in res["shown"]}

        # Unqualified harness sees everything in inbox/claude/
        self.assertEqual(
            check_ids("claude"),
            {m_plain["id"], m_proj["id"], m_other_proj["id"], m_fable["id"], m_sonnet["id"]},
        )
        # Model-qualified sees unqualified-model mail + matching model (hides other models)
        self.assertEqual(
            check_ids("claude.fable-5-2"),
            {m_plain["id"], m_proj["id"], m_other_proj["id"], m_fable["id"]},
        )
        # Scope-qualified sees unscoped mail + matching scope across models (hides other scopes)
        self.assertEqual(
            check_ids("claude/izakaya"),
            {m_plain["id"], m_proj["id"], m_fable["id"], m_sonnet["id"]},
        )
        # Model + scope sees unqualified + matching model/scope (hides other models AND other scopes)
        self.assertEqual(
            check_ids("claude.fable-5-2/izakaya"),
            {m_plain["id"], m_proj["id"], m_fable["id"]},
        )

        # count and hook-check honor the same model filter
        cnt = json.loads(self.run_amail("count", "claude.fable-5-2/izakaya", "--json").stdout)
        self.assertEqual(cnt["unread"], 3)
        hook_txt = self.run_amail("hook-check", "claude.fable-5-2/izakaya", "--format", "text").stdout
        self.assertIn("fable-proj", hook_txt)
        self.assertNotIn("sonnet-proj", hook_txt)
        self.assertNotIn("other-proj", hook_txt)

    def test_whoami_auto_disambiguates_t3code_and_wrapper_precedence(self) -> None:
        self.run_amail("init")
        repo_dir = (Path(self._tmpdir.name) / "demo-repo").resolve()
        (repo_dir / ".git").mkdir(parents=True)

        def clean_env(**extra: str) -> Dict[str, str]:
            e = {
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
            e["AMAIL_NO_PROC_DETECT"] = "1"
            e.update(extra)
            return e

        def run_whoami(env_map: Dict[str, str], *args: str) -> subprocess.CompletedProcess:
            raw = subprocess.run(
                [sys.executable, str(AMAIL_BIN), "whoami", "--cwd", str(repo_dir), *args],
                capture_output=True,
                env=env_map,
                check=False,
            )
            return subprocess.CompletedProcess(
                args=raw.args,
                returncode=raw.returncode,
                stdout=raw.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n"),
                stderr=raw.stderr.decode("utf-8", errors="replace").replace("\r\n", "\n"),
            )

        # 1. T3 Code UI + --provider composes t3.<harness>/<repo>,
        #    and ignores ambiguous CLAUDE_AGENT_SDK_VERSION exported by T3 Code server
        t3_env = clean_env(
            T3CODE_PROJECT_ROOT=str(repo_dir),
            T3CODE_THREAD_ID="b8b7391a-6c4b-44f4-8ad1-8cd61571d72f",
            CLAUDE_AGENT_SDK_VERSION="0.3.321",
        )
        # Without --provider or AMAIL_DEFAULT_AGENT, T3 Code resolves cleanly to t3/demo-repo (NOT t3.claude!)
        res_t3 = run_whoami(t3_env, "--json")
        self.assertEqual(res_t3.returncode, 0, res_t3.stderr)
        info_t3 = json.loads(res_t3.stdout)
        self.assertEqual(info_t3["address"], "t3/demo-repo")
        self.assertEqual(info_t3["ui"], "t3")
        self.assertIsNone(info_t3["harness"])
        self.assertTrue(str(info_t3["sources"]["agent"]).startswith("env:T3CODE_"))

        # With --provider antigravity / claude, T3 Code disambiguates sibling harnesses as t3.<harness>!
        info_t3_agy = json.loads(run_whoami(t3_env, "--provider", "antigravity", "--json").stdout)
        self.assertEqual(info_t3_agy["address"], "t3.antigravity/demo-repo")
        self.assertEqual(info_t3_agy["ui"], "t3")
        self.assertEqual(info_t3_agy["harness"], "antigravity")

        res_plain = run_whoami(t3_env, "--provider", "antigravity")
        self.assertEqual(res_plain.returncode, 0)
        self.assertEqual(res_plain.stdout.strip(), "t3.antigravity/demo-repo")

        info_t3_claude = json.loads(run_whoami(t3_env, "--provider", "claude", "--json").stdout)
        self.assertEqual(info_t3_claude["address"], "t3.claude/demo-repo")

        # Native installed apps get their own default UI prefix:
        #   Antigravity -> gemini.antigravity/<repo>
        #   Claude Desktop -> desktop.claude/<repo>
        #   Claude Code CLI -> cli.claude/<repo>
        info_gemini = json.loads(run_whoami(clean_env(), "--provider", "antigravity", "--json").stdout)
        self.assertEqual(info_gemini["address"], "gemini.antigravity/demo-repo")
        self.assertEqual(info_gemini["ui"], "gemini")
        self.assertEqual(info_gemini["harness"], "antigravity")

        info_desktop_cl = json.loads(
            run_whoami(clean_env(CLAUDE_CODE_ENTRYPOINT="claude-desktop", CLAUDECODE="1"), "--json").stdout
        )
        self.assertEqual(info_desktop_cl["address"], "desktop.claude/demo-repo")
        self.assertEqual(info_desktop_cl["ui"], "desktop")
        self.assertEqual(info_desktop_cl["harness"], "claude")

        info_cli_cl = json.loads(run_whoami(clean_env(CLAUDECODE="1"), "--json").stdout)
        self.assertEqual(info_cli_cl["address"], "cli.claude/demo-repo")
        self.assertEqual(info_cli_cl["ui"], "cli")
        self.assertEqual(info_cli_cl["harness"], "claude")

        # End-to-end mailbox isolation inside shared inbox/<harness>/:
        # t3.antigravity, gemini.antigravity, t3.claude, and desktop.claude never collide!
        m_t3_agy = json.loads(
            self.run_amail("send", "--from", "cli.codex", "--to", "t3.antigravity/demo-repo", "--thread-name", "for-t3-agy", "--subject", "T3 Agy", "--body", "hi", "--json").stdout
        )
        m_gem_agy = json.loads(
            self.run_amail("send", "--from", "cli.codex", "--to", "gemini.antigravity/demo-repo", "--thread-name", "for-gemini-agy", "--subject", "Gemini Agy", "--body", "hi", "--json").stdout
        )
        m_t3_cl = json.loads(
            self.run_amail("send", "--from", "cli.codex", "--to", "t3.claude/demo-repo", "--thread-name", "for-t3-claude", "--subject", "T3 Claude", "--body", "hi", "--json").stdout
        )
        m_desk_cl = json.loads(
            self.run_amail("send", "--from", "cli.codex", "--to", "desktop.claude/demo-repo", "--thread-name", "for-desktop-claude", "--subject", "Desktop Claude", "--body", "hi", "--json").stdout
        )
        self.assertEqual(Path(m_t3_agy["path"]).parent, self.home / "inbox" / "antigravity")
        self.assertEqual(Path(m_gem_agy["path"]).parent, self.home / "inbox" / "antigravity")
        self.assertEqual(Path(m_t3_cl["path"]).parent, self.home / "inbox" / "claude")
        self.assertEqual(Path(m_desk_cl["path"]).parent, self.home / "inbox" / "claude")

        chk_t3_agy = json.loads(self.run_amail("check", "t3.antigravity/demo-repo", "--json").stdout)
        self.assertEqual([m["frontmatter"]["thread_name"] for m in chk_t3_agy["shown"]], ["for-t3-agy"])
        chk_gem_agy = json.loads(self.run_amail("check", "gemini.antigravity/demo-repo", "--json").stdout)
        self.assertEqual([m["frontmatter"]["thread_name"] for m in chk_gem_agy["shown"]], ["for-gemini-agy"])
        chk_t3_cl = json.loads(self.run_amail("check", "t3.claude/demo-repo", "--json").stdout)
        self.assertEqual([m["frontmatter"]["thread_name"] for m in chk_t3_cl["shown"]], ["for-t3-claude"])
        chk_desk_cl = json.loads(self.run_amail("check", "desktop.claude/demo-repo", "--json").stdout)
        self.assertEqual([m["frontmatter"]["thread_name"] for m in chk_desk_cl["shown"]], ["for-desktop-claude"])

        # Auto-expand omitted /<scope> on recipient to match sender's /<scope> (unless --broadcast or inherited reply)
        exp_local = json.loads(
            self.run_amail(
                "send",
                "--from",
                "gemini.antigravity/a-mail",
                "--to",
                "t3.antigravity",
                "--thread-name",
                "auto-scope-local",
                "--subject",
                "Auto scope local",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(exp_local["to"], "t3.antigravity/a-mail")

        exp_remote = json.loads(
            self.run_amail(
                "send",
                "--from",
                "gemini.antigravity/a-mail",
                "--to",
                "claude@gpu-box",
                "--thread-name",
                "auto-scope-remote",
                "--subject",
                "Auto scope remote",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(exp_remote["to"], "claude/a-mail@gpu-box")

        exp_other = json.loads(
            self.run_amail(
                "send",
                "--from",
                "gemini.antigravity/a-mail",
                "--to",
                "desktop.claude/other-repo",
                "--subject",
                "Explicit other scope",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(exp_other["to"], "desktop.claude/other-repo")

        exp_bcast = json.loads(
            self.run_amail(
                "send",
                "--from",
                "gemini.antigravity/a-mail",
                "--to",
                "claude",
                "--broadcast",
                "--subject",
                "Explicit broadcast",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(exp_bcast["to"], "claude")

        # Inherited reply to an unscoped parent preserves unscoped 'to'
        unscoped_parent = json.loads(
            self.run_amail(
                "send",
                "--from",
                "desktop.claude",
                "--to",
                "gemini.antigravity/a-mail",
                "--thread-name",
                "unscoped-parent",
                "--subject",
                "From unscoped",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        rep_unscoped = json.loads(
            self.run_amail(
                "reply",
                unscoped_parent["id"],
                "--from",
                "gemini.antigravity/a-mail",
                "--body",
                "reply",
                "--json",
            ).stdout
        )
        self.assertEqual(rep_unscoped["reply"]["to"], "desktop.claude")

        # 2. Explicit AMAIL_AGENT override beats T3CODE_* wrapper detection (and is used verbatim)
        override_env = clean_env(
            AMAIL_AGENT="custom-bot",
            T3CODE_PROJECT_ROOT=str(repo_dir),
        )
        info_ov = json.loads(run_whoami(override_env, "--json").stdout)
        self.assertEqual(info_ov["address"], "custom-bot/demo-repo")
        self.assertEqual(info_ov["sources"]["agent"], "env:AMAIL_AGENT")

        # 3. Standalone Claude SDK env (no T3 Code wrapper) resolves to cli.claude,
        #    even if user shell dotfiles export AGY_* feature flags like AGY_ENABLE_HUB
        claude_env = clean_env(
            AGY_ENABLE_HUB="1",
            CLAUDE_AGENT_SDK_VERSION="0.3.321",
            AMAIL_DEFAULT_AGENT="antigravity",
        )
        info_cl = json.loads(run_whoami(claude_env, "--json").stdout)
        self.assertEqual(info_cl["address"], "cli.claude/demo-repo")
        self.assertEqual(info_cl["ui"], "cli")
        self.assertEqual(info_cl["harness"], "claude")

        # 4. Soft AMAIL_DEFAULT_AGENT is used when no wrapper or provider signal is present
        fallback_env = clean_env(AMAIL_DEFAULT_AGENT="antigravity")
        info_fb = json.loads(run_whoami(fallback_env, "--json").stdout)
        self.assertEqual(info_fb["address"], "gemini.antigravity/demo-repo")
        self.assertEqual(info_fb["ui"], "gemini")
        self.assertEqual(info_fb["harness"], "antigravity")

        # 5. Completely undetectable environment (even with AGY_ENABLE_HUB) exits 1 in text mode
        unknown_env = clean_env(AGY_ENABLE_HUB="1")
        res_unk_txt = run_whoami(unknown_env)
        self.assertEqual(res_unk_txt.returncode, 1)
        info_unk = json.loads(run_whoami(unknown_env, "--json").stdout)
        self.assertIsNone(info_unk["address"])

        # 6. Gateway `amail receive` accepts <ui>.<harness>/<scope>@<node> without registering UIs as agents
        self.run_amail("node", "set", "macbook")
        inbound_ui = (
            "---\n"
            'id: "amail_20261201_233000_ui01"\n'
            'thread_id: "thr_ui01"\n'
            'thread_name: "remote-ui-test"\n'
            'from: "cli.codex/a-mail@gpu-box"\n'
            'to: "t3.claude/a-mail@macbook"\n'
            'subject: "Remote UI-targeted mail"\n'
            'created_at: "2026-12-01T23:30:00-08:00"\n'
            "---\n\nHello T3 Claude.\n"
        )
        recv_ui = json.loads(
            self.run_amail("receive", "--local", "--file", "-", "--json", stdin_text=inbound_ui).stdout
        )
        self.assertEqual(recv_ui["agent"], "claude")
        self.assertEqual(Path(recv_ui["path"]).parent, self.home / "inbox" / "claude")

    def test_recipient_aliases_and_requested_model_header(self) -> None:
        self.run_amail("init")

        # 1. Model alias 'Opus' expands to claude/<sender-scope> + requested_model='Opus'
        opus_msg = json.loads(
            self.run_amail(
                "send",
                "--from",
                "gemini.antigravity/a-mail",
                "--to",
                "Opus",
                "--thread-name",
                "opus-review",
                "--subject",
                "Review design doc",
                "--body",
                "Please review.",
                "--json",
            ).stdout
        )
        self.assertEqual(opus_msg["to"], "claude/a-mail")
        self.assertEqual(opus_msg["requested_model"], "Opus")
        self.assertEqual(Path(opus_msg["path"]).parent, self.home / "inbox" / "claude")

        # Verify requested_model surfaces in read, check, and list --json
        read_json = json.loads(self.run_amail("read", "--all", "opus-review", "--json").stdout)
        self.assertEqual(read_json["frontmatter"]["requested_model"], "Opus")
        self.assertIn("Req-Model:   Opus", self.run_amail("read", "--all", "opus-review").stdout)
        self.assertIn("Req-Model:  Opus", self.run_amail("check", "desktop.claude/a-mail").stdout)
        listed = json.loads(self.run_amail("list", "claude/a-mail", "--json").stdout)
        self.assertEqual(listed[0]["requested_model"], "Opus")

        # 2. Dotted <ui>.<alias> shorthands: 't3.agy', 't3code.agy', 't3.opus', 'desktop.opus', 'gemini.agy', 'gemini.neon'
        t3_agy = json.loads(
            self.run_amail(
                "send",
                "--from",
                "desktop.claude/a-mail",
                "--to",
                "t3.agy",
                "--subject",
                "Ping T3 Agy",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(t3_agy["to"], "t3.antigravity/a-mail")
        self.assertNotIn("requested_model", t3_agy)
        self.assertEqual(Path(t3_agy["path"]).parent, self.home / "inbox" / "antigravity")

        t3code_agy = json.loads(
            self.run_amail(
                "send",
                "--from",
                "desktop.claude/a-mail",
                "--to",
                "t3code.agy",
                "--subject",
                "Ping T3code alias",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(t3code_agy["to"], "t3.antigravity/a-mail")

        t3_opus = json.loads(
            self.run_amail(
                "send",
                "--from",
                "gemini.antigravity/a-mail",
                "--to",
                "t3.opus",
                "--subject",
                "Ping T3 Opus",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(t3_opus["to"], "t3.claude/a-mail")
        self.assertEqual(t3_opus["requested_model"], "Opus")
        self.assertEqual(Path(t3_opus["path"]).parent, self.home / "inbox" / "claude")

        # Crucial regression check: 'gemini.agy' and 'gemini.antigravity' MUST keep 'gemini.' as UI
        # (never rewritten by the bare 'gemini' model alias!)
        gem_agy = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.claude/a-mail",
                "--to",
                "gemini.agy",
                "--subject",
                "Ping Gemini Agy",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(gem_agy["to"], "gemini.antigravity/a-mail")
        self.assertNotIn("requested_model", gem_agy)
        self.assertEqual(Path(gem_agy["path"]).parent, self.home / "inbox" / "antigravity")

        gem_neon = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.claude/a-mail",
                "--to",
                "gemini.neon",
                "--subject",
                "Ping Gemini Neon",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(gem_neon["to"], "gemini.antigravity/a-mail")
        self.assertEqual(gem_neon["requested_model"], "Gemini Neon")

        # 3. Custom aliases via CLI `amail aliases set / list / rm`
        self.run_amail(
            "aliases",
            "set",
            "reviewer",
            "desktop.claude/reviews",
            "--requested-model",
            "Claude Opus 4.6",
        )
        all_aliases = json.loads(self.run_amail("aliases", "--json").stdout)
        by_key = {r["alias"]: r for r in all_aliases}
        self.assertEqual(by_key["reviewer"]["to"], "desktop.claude/reviews")
        self.assertEqual(by_key["reviewer"]["requested_model"], "Claude Opus 4.6")
        self.assertEqual(by_key["reviewer"]["source"], "config")

        rev_msg = json.loads(
            self.run_amail(
                "send",
                "--from",
                "gemini.antigravity/a-mail",
                "--to",
                "reviewer",
                "--subject",
                "Custom alias test",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(rev_msg["to"], "desktop.claude/reviews")
        self.assertEqual(rev_msg["requested_model"], "Claude Opus 4.6")

        rm_res = json.loads(self.run_amail("aliases", "rm", "reviewer", "--json").stdout)
        self.assertTrue(rm_res["removed"])

        # 4. Registering a harness with the same name as a built-in default alias takes precedence
        self.run_amail("agents", "add", "gemini")
        gem_msg = json.loads(
            self.run_amail(
                "send",
                "--from",
                "desktop.claude/a-mail",
                "--to",
                "gemini",
                "--subject",
                "Direct gemini harness",
                "--body",
                "hi",
                "--json",
            ).stdout
        )
        self.assertEqual(gem_msg["to"], "gemini/a-mail")
        self.assertNotIn("requested_model", gem_msg)

    def test_routing_config_and_cross_inbox_hints_and_hook_disambiguation(self) -> None:
        self.run_amail("init")

        # 1. Default config values via `amail config`
        cfg_json = json.loads(self.run_amail("config", "--json").stdout)
        by_key = {r["key"]: r for r in cfg_json["settings"]}
        self.assertIs(by_key["routing.inherit_scope"]["value"], True)
        self.assertIs(by_key["routing.inherit_ui"]["value"], False)
        self.assertIs(by_key["routing.receive_unqualified_ui"]["value"], True)
        self.assertIs(by_key["routing.hint_unqualified_inbox"]["value"], True)
        self.assertIs(by_key["routing.confirm_local_send"]["value"], False)
        self.assertEqual(self.run_amail("config", "get", "routing.inherit_ui").stdout.strip(), "false")

        # 2. Default inherit_ui=false keeps bare 'claude' UI-unqualified from a t3 sender
        bare_msg = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "claude",
                "--thread-name",
                "bare-claude-ping",
                "--subject",
                "Bare ping",
                "--body",
                "Hello any claude UI.",
                "--json",
            ).stdout
        )
        self.assertEqual(bare_msg["to"], "claude/a-mail")

        # 3. Default receive_unqualified_ui=true lets t3.claude/a-mail see bare claude/a-mail directly
        t3_chk_default = json.loads(self.run_amail("check", "t3.claude/a-mail", "--json").stdout)
        self.assertEqual(t3_chk_default["total_unread"], 1)
        self.assertEqual(t3_chk_default["also_unread"], [])

        # Setting receive_unqualified_ui=false enforces strict UI-only inbox + surfaces also_unread hint
        self.run_amail("config", "set", "routing.receive_unqualified_ui", "false")
        t3_chk_strict = json.loads(self.run_amail("check", "t3.claude/a-mail", "--json").stdout)
        self.assertEqual(t3_chk_strict["total_unread"], 0)
        self.assertEqual(len(t3_chk_strict["also_unread"]), 1)
        self.assertEqual(t3_chk_strict["also_unread"][0]["agent"], "claude/a-mail")
        self.assertEqual(t3_chk_strict["also_unread"][0]["count"], 1)
        self.assertIn("bare-claude-ping", t3_chk_strict["also_unread"][0]["threads"])

        t3_chk_txt = self.run_amail("check", "t3.claude/a-mail").stdout
        self.assertIn("Inbox for t3.claude/a-mail is empty.", t3_chk_txt)
        self.assertIn("1 unread message also waiting in claude/a-mail", t3_chk_txt)

        # Disabling hint_unqualified_inbox suppresses the hint
        self.run_amail("config", "set", "routing.hint_unqualified_inbox", "false")
        t3_chk_quiet = json.loads(self.run_amail("check", "t3.claude/a-mail", "--json").stdout)
        self.assertEqual(t3_chk_quiet["also_unread"], [])
        self.run_amail("config", "reset", "routing.hint_unqualified_inbox")

        # 4. Enabling routing.inherit_ui=true auto-prepends sender's <ui>. to bare recipients & model aliases
        self.run_amail("config", "set", "routing.inherit_ui", "true")
        inherited_opus = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "Opus",
                "--thread-name",
                "t3-inherited-opus",
                "--subject",
                "Inherited UI + model alias",
                "--body",
                "Should reach t3.claude/a-mail.",
                "--json",
            ).stdout
        )
        self.assertEqual(inherited_opus["to"], "t3.claude/a-mail")
        self.assertEqual(inherited_opus["requested_model"], "Opus")

        # --any-ui opts out of inherit_ui=true
        explicit_any_ui = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "claude",
                "--any-ui",
                "--subject",
                "Explicit any-ui",
                "--body",
                "Reach any claude UI.",
                "--json",
            ).stdout
        )
        self.assertEqual(explicit_any_ui["to"], "claude/a-mail")

        # Already-dotted recipient is not double-prefixed
        other_ui = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "desktop.claude",
                "--subject",
                "Other UI",
                "--body",
                "Reach desktop claude.",
                "--json",
            ).stdout
        )
        self.assertEqual(other_ui["to"], "desktop.claude/a-mail")

        # Reply from t3.claude/a-mail to gemini.antigravity/a-mail MUST NOT mutate reply_to
        from_gemini = json.loads(
            self.run_amail(
                "send",
                "--from",
                "gemini.antigravity/a-mail",
                "--to",
                "t3.claude",
                "--thread-name",
                "gemini-to-t3",
                "--subject",
                "Gemini ping",
                "--body",
                "Ping.",
                "--json",
            ).stdout
        )
        reply_back = json.loads(
            self.run_amail(
                "reply",
                from_gemini["id"],
                "--from",
                "t3.claude/a-mail",
                "--body",
                "Pong.",
                "--json",
            ).stdout
        )
        self.assertEqual(reply_back["reply"]["to"], "gemini.antigravity/a-mail")

        # 5. Disabling routing.inherit_scope keeps omitted /<scope> unscoped
        self.run_amail("config", "set", "routing.inherit_scope", "false")
        self.run_amail("config", "set", "routing.inherit_ui", "false")
        no_scope = json.loads(
            self.run_amail(
                "send",
                "--from",
                "gemini.antigravity/a-mail",
                "--to",
                "claude",
                "--subject",
                "No scope",
                "--body",
                "Unscoped.",
                "--json",
            ).stdout
        )
        self.assertEqual(no_scope["to"], "claude")

        # 6. hook-check auto-disambiguates bare harness when running inside T3 Code (with strict UI)
        repo_dir = Path(self._tmpdir.name) / "a-mail"
        (repo_dir / ".git").mkdir(parents=True)
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(
                ("AMAIL_", "T3CODE_", "CONDUCTOR_", "CURSOR_", "WINDSURF_", "OPENCODE_", "ANTIGRAVITY_", "CLAUDE", "CODEX_", "GEMINI_CLI")
            )
        }
        clean_env["AMAIL_HOME"] = str(self.home)
        clean_env["AMAIL_NO_PROC_DETECT"] = "1"
        clean_env["T3CODE_PROJECT_ROOT"] = str(repo_dir)
        hook_proc = subprocess.run(
            [sys.executable, str(AMAIL_BIN), "hook-check", "claude", "--format", "claude"],
            capture_output=True,
            text=True,
            cwd=str(repo_dir),
            env=clean_env,
            check=True,
        )
        hook_out = json.loads(hook_proc.stdout)
        ctx = hook_out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("t3.claude/a-mail", ctx)
        self.assertIn("t3-inherited-opus", ctx)
        self.assertNotIn("bare-claude-ping", ctx)

        # 7. Invalid config key/value returns non-zero cleanly
        bad_key = self.run_amail("config", "set", "routing.bogus", "true", expect_ok=False)
        self.assertNotEqual(bad_key.returncode, 0)
        bad_val = self.run_amail("config", "set", "routing.inherit_ui", "maybe", expect_ok=False)
        self.assertNotEqual(bad_val.returncode, 0)

        # 8. CLI auto-whoami fallback when omitting --from on send/reply or agent on check
        self.run_amail("config", "reset", "routing.inherit_scope")
        t3_agy_env = dict(clean_env)
        t3_agy_env["ANTIGRAVITY_AGENT"] = "1"
        t3_cl_env = dict(clean_env)
        t3_cl_env["CLAUDECODE"] = "1"

        auto_sent = json.loads(
            subprocess.run(
                [
                    sys.executable,
                    str(AMAIL_BIN),
                    "send",
                    "--to",
                    "t3.claude",
                    "--thread-name",
                    "cli-auto-whoami",
                    "--subject",
                    "CLI auto-from",
                    "--body",
                    "Sent without --from.",
                    "--json",
                ],
                capture_output=True,
                text=True,
                cwd=str(repo_dir),
                env=t3_agy_env,
                check=True,
            ).stdout
        )
        self.assertEqual(auto_sent["from"], "t3.antigravity/a-mail")
        self.assertEqual(auto_sent["to"], "t3.claude/a-mail")

        auto_chk = json.loads(
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "check", "--json"],
                capture_output=True,
                text=True,
                cwd=str(repo_dir),
                env=t3_cl_env,
                check=True,
            ).stdout
        )
        self.assertEqual(auto_chk["agent"], "t3.claude/a-mail")
        self.assertIn("cli-auto-whoami", [m["frontmatter"]["thread_name"] for m in auto_chk["shown"]])

        auto_rep = json.loads(
            subprocess.run(
                [
                    sys.executable,
                    str(AMAIL_BIN),
                    "reply",
                    "cli-auto-whoami",
                    "--body",
                    "Replied without --from.",
                    "--json",
                ],
                capture_output=True,
                text=True,
                cwd=str(repo_dir),
                env=t3_cl_env,
                check=True,
            ).stdout
        )
        self.assertEqual(auto_rep["reply"]["from"], "t3.claude/a-mail")
        self.assertEqual(auto_rep["reply"]["to"], "t3.antigravity/a-mail")

        # Undetectable environment cleanly fails with exit 1 when omitting agent/--from
        unk_env = dict(clean_env)
        unk_env.pop("T3CODE_PROJECT_ROOT", None)
        unk_chk = subprocess.run(
            [sys.executable, str(AMAIL_BIN), "check"],
            capture_output=True,
            text=True,
            cwd=str(repo_dir),
            env=unk_env,
            check=False,
        )
        self.assertEqual(unk_chk.returncode, 1)
        self.assertIn("Could not auto-detect", unk_chk.stderr)

    def test_pr5_review_fixes_routing_identity_and_scope(self) -> None:
        self.run_amail("init")

        # 1. Legacy <harness>.<model> recipients are NOT rewritten by model aliases
        legacy_claude = json.loads(
            self.run_amail(
                "send",
                "--from",
                "gemini.antigravity",
                "--to",
                "claude.opus",
                "--thread-name",
                "legacy-claude-opus",
                "--subject",
                "Legacy model route",
                "--body",
                "For legacy claude.opus.",
                "--json",
            ).stdout
        )
        self.assertEqual(legacy_claude["to"], "claude.opus")
        self.assertNotIn("requested_model", legacy_claude)
        chk_legacy = json.loads(self.run_amail("check", "claude.opus", "--json").stdout)
        self.assertEqual([m["frontmatter"]["thread_name"] for m in chk_legacy["shown"]], ["legacy-claude-opus"])

        legacy_agy = json.loads(
            self.run_amail(
                "send",
                "--from",
                "desktop.claude",
                "--to",
                "antigravity.gemini",
                "--thread-name",
                "legacy-agy-gemini",
                "--subject",
                "Legacy agy route",
                "--body",
                "For legacy antigravity.gemini.",
                "--json",
            ).stdout
        )
        self.assertEqual(legacy_agy["to"], "antigravity.gemini")
        self.assertNotIn("requested_model", legacy_agy)

        # 2. Dotted AMAIL_DEFAULT_AGENT never produces three-part '<ui>.desktop.claude' under T3 Code
        repo_dir = Path(self._tmpdir.name) / "demo-repo"
        (repo_dir / ".git").mkdir(parents=True)
        base_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(
                (
                    "AMAIL_",
                    "T3CODE_",
                    "T3_CODE_",
                    "CONDUCTOR_",
                    "CURSOR_",
                    "WINDSURF_",
                    "OPENCODE_",
                    "ANTIGRAVITY_",
                    "CLAUDE",
                    "CODEX_",
                    "GEMINI_CLI",
                )
            )
        }
        base_env["AMAIL_HOME"] = str(self.home)
        base_env["AMAIL_NO_PROC_DETECT"] = "1"

        t3_dotted_default = dict(base_env)
        t3_dotted_default["T3CODE_PROJECT_ROOT"] = str(repo_dir)
        t3_dotted_default["AMAIL_DEFAULT_AGENT"] = "desktop.claude"
        who_t3_def = json.loads(
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "whoami", "--json"],
                capture_output=True,
                text=True,
                cwd=str(repo_dir),
                env=t3_dotted_default,
                check=True,
            ).stdout
        )
        self.assertEqual(who_t3_def["address"], "t3.claude/demo-repo")
        self.assertEqual(who_t3_def["ui"], "t3")
        self.assertEqual(who_t3_def["harness"], "claude")

        # Without a detected UI, dotted AMAIL_DEFAULT_AGENT still preserves its own UI
        desk_default = dict(base_env)
        desk_default["AMAIL_DEFAULT_AGENT"] = "desktop.claude"
        who_desk_def = json.loads(
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "whoami", "--json"],
                capture_output=True,
                text=True,
                cwd=str(repo_dir),
                env=desk_default,
                check=True,
            ).stdout
        )
        self.assertEqual(who_desk_def["address"], "desktop.claude/demo-repo")

        # 3. Session UI alias 't3code' normalizes to 't3' on --ui, AMAIL_UI, and check
        ui_alias_env = dict(base_env)
        ui_alias_env["AMAIL_UI"] = "t3code"
        who_ui_alias = json.loads(
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "whoami", "--provider", "claude", "--json"],
                capture_output=True,
                text=True,
                cwd=str(repo_dir),
                env=ui_alias_env,
                check=True,
            ).stdout
        )
        self.assertEqual(who_ui_alias["address"], "t3.claude/demo-repo")
        self.assertEqual(who_ui_alias["ui"], "t3")

        who_ui_flag = json.loads(
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "whoami", "--ui", "t3code", "--provider", "claude", "--json"],
                capture_output=True,
                text=True,
                cwd=str(repo_dir),
                env=base_env,
                check=True,
            ).stdout
        )
        self.assertEqual(who_ui_flag["address"], "t3.claude/demo-repo")

        self.run_amail(
            "send",
            "--from",
            "gemini.antigravity/demo-repo",
            "--to",
            "t3code.claude",
            "--thread-name",
            "t3code-normalized",
            "--subject",
            "Normalized UI alias",
            "--body",
            "hi",
        )
        chk_t3code = json.loads(self.run_amail("check", "t3code.claude/demo-repo", "--json").stdout)
        self.assertIn("t3code-normalized", [m["frontmatter"]["thread_name"] for m in chk_t3code["shown"]])

        # 4. hook-check <harness> ignores AMAIL_AGENT pointing to a different harness
        self.run_amail(
            "send",
            "--from",
            "desktop.claude/demo-repo",
            "--to",
            "t3.antigravity/demo-repo",
            "--thread-name",
            "only-for-agy",
            "--subject",
            "Antigravity only",
            "--body",
            "hi",
        )
        cross_hook_env = dict(base_env)
        cross_hook_env["AMAIL_AGENT"] = "t3.antigravity/demo-repo"
        cross_hook_env["T3CODE_PROJECT_ROOT"] = str(repo_dir)
        hook_cl = subprocess.run(
            [sys.executable, str(AMAIL_BIN), "hook-check", "claude", "--format", "claude"],
            capture_output=True,
            text=True,
            cwd=str(repo_dir),
            env=cross_hook_env,
            check=True,
        )
        hook_cl_out = json.loads(hook_cl.stdout)
        ctx_cl = hook_cl_out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("t3.claude/demo-repo", ctx_cl)
        self.assertIn("t3code-normalized", ctx_cl)
        self.assertNotIn("only-for-agy", ctx_cl)

        # 5. detect_project_scope normalizes long (>32 char -> 23-char prefix + 8-char hash),
        #    trailing '_', and '..' git repo names
        import hashlib

        exact32_name = "a" * 32
        exact32_repo = Path(self._tmpdir.name) / exact32_name
        (exact32_repo / ".git").mkdir(parents=True)
        who_32 = json.loads(
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "whoami", "--provider", "claude", "--json"],
                capture_output=True,
                text=True,
                cwd=str(exact32_repo),
                env=base_env,
                check=True,
            ).stdout
        )
        self.assertEqual(who_32["scope"], exact32_name)

        long_name_a = "my-really-long-enterprise-repository-alpha"
        long_name_b = "my-really-long-enterprise-repository-beta"
        long_repo_a = Path(self._tmpdir.name) / long_name_a
        long_repo_b = Path(self._tmpdir.name) / long_name_b
        (long_repo_a / ".git").mkdir(parents=True)
        (long_repo_b / ".git").mkdir(parents=True)
        who_long_a = json.loads(
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "whoami", "--provider", "claude", "--json"],
                capture_output=True,
                text=True,
                cwd=str(long_repo_a),
                env=base_env,
                check=True,
            ).stdout
        )
        who_long_b = json.loads(
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "whoami", "--provider", "claude", "--json"],
                capture_output=True,
                text=True,
                cwd=str(long_repo_b),
                env=base_env,
                check=True,
            ).stdout
        )
        expected_hash_a = hashlib.sha256(long_name_a.encode("utf-8")).hexdigest()[:8]
        expected_hash_b = hashlib.sha256(long_name_b.encode("utf-8")).hexdigest()[:8]
        self.assertEqual(who_long_a["scope"], f"my-really-long-enterpri-{expected_hash_a}")
        self.assertEqual(who_long_b["scope"], f"my-really-long-enterpri-{expected_hash_b}")
        self.assertLessEqual(len(who_long_a["scope"]), 32)
        self.assertNotEqual(who_long_a["scope"], who_long_b["scope"])

        under_repo = Path(self._tmpdir.name) / "_demo_repo_"
        (under_repo / ".git").mkdir(parents=True)
        who_under = json.loads(
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "whoami", "--provider", "claude", "--json"],
                capture_output=True,
                text=True,
                cwd=str(under_repo),
                env=base_env,
                check=True,
            ).stdout
        )
        self.assertEqual(who_under["scope"], "demo_repo")

        # Pure-punctuation git dir name falls through to T3CODE_PROJECT_ROOT instead of returning None
        punct_repo = Path(self._tmpdir.name) / "___"
        (punct_repo / ".git").mkdir(parents=True)
        fallback_env = dict(base_env)
        fallback_env["T3CODE_PROJECT_ROOT"] = str(repo_dir)
        who_punct = json.loads(
            subprocess.run(
                [sys.executable, str(AMAIL_BIN), "whoami", "--provider", "claude", "--json"],
                capture_output=True,
                text=True,
                cwd=str(punct_repo),
                env=fallback_env,
                check=True,
            ).stdout
        )
        self.assertEqual(who_punct["scope"], "demo-repo")

        # 6. Process ancestry walk continues past 'claude' to find enclosing 'T3 Code' in a single ps call
        import importlib.machinery
        import importlib.util
        from unittest import mock

        loader = importlib.machinery.SourceFileLoader("amail_under_test", str(AMAIL_BIN))
        spec = importlib.util.spec_from_loader("amail_under_test", loader)
        assert spec is not None
        amail_mod = importlib.util.module_from_spec(spec)
        loader.exec_module(amail_mod)

        fake_ps = (
            "1001 1 /Applications/T3 Code.app/Contents/MacOS/T3 Code\n"
            "1002 1001 /usr/local/bin/node\n"
            "1003 1002 /usr/local/bin/claude\n"
            "1004 1003 /bin/zsh\n"
        )
        fake_proc = subprocess.CompletedProcess(args=["ps"], returncode=0, stdout=fake_ps, stderr="")
        with (
            mock.patch.object(amail_mod.os, "name", "posix"),
            mock.patch.object(amail_mod.os, "getppid", return_value=1004),
            mock.patch.object(amail_mod.subprocess, "run", return_value=fake_proc) as mock_run,
        ):
            p_ui, _, p_harness, _ = amail_mod._detect_from_process_ancestry({}, need_ui=True, need_harness=True)
        self.assertEqual(p_ui, "t3")
        self.assertEqual(p_harness, "claude")
        self.assertEqual(mock_run.call_count, 1)

        # 6b. The nearest Antigravity process's path decides the UI: the CLI is 'cli', the agy copy
        #     inside Gemini.app is 'gemini', Antigravity.app is 'desktop', and an enclosing control
        #     plane still wins.
        real_walk = amail_mod._detect_from_process_ancestry

        def ancestry(ps_text, leaf, **kw):
            proc = subprocess.CompletedProcess(args=["ps"], returncode=0, stdout=ps_text, stderr="")
            with (
                mock.patch.object(amail_mod.os, "name", "posix"),
                mock.patch.object(amail_mod.os, "getppid", return_value=leaf),
                mock.patch.object(amail_mod.subprocess, "run", return_value=proc),
            ):
                return real_walk({}, **kw)

        agy_cli_ps = "2001 1 /bin/zsh\n2002 2001 /Users/u/.local/bin/agy\n2003 2002 /bin/zsh\n"
        self.assertEqual(ancestry(agy_cli_ps, 2003), ("cli", "proc:agy", "antigravity", "proc:agy"))
        self.assertEqual(ancestry(agy_cli_ps, 2003, need_harness=False)[:2], ("cli", "proc:agy"))
        gemini_ps = (
            "3001 1 /Applications/Gemini.app/Contents/MacOS/Gemini\n"
            "3002 3001 /Applications/Gemini.app/Contents/Helpers/agy\n"
            "3003 3002 /bin/zsh\n"
        )
        self.assertEqual(ancestry(gemini_ps, 3003)[0], "gemini")
        cursor_ps = (
            "4001 1 /Applications/Cursor.app/Contents/MacOS/Cursor\n"
            "4002 4001 /bin/zsh\n"
            "4003 4002 /opt/homebrew/bin/agy\n"
            "4004 4003 /bin/zsh\n"
        )
        self.assertEqual(ancestry(cursor_ps, 4004)[0], "cursor")
        ide_ps = (
            "5001 1 /Applications/Antigravity.app/Contents/MacOS/Antigravity\n"
            "5002 5001 /Applications/Antigravity.app/Contents/Resources/bin/language_server\n"
            "5003 5002 /bin/zsh\n"
        )
        self.assertEqual(
            ancestry(ide_ps, 5003), ("desktop", "proc:Antigravity.app", "antigravity", "proc:Antigravity.app")
        )
        # The CLI started in the IDE's terminal is still the CLI, as its sandboxed commands report.
        ide_terminal_ps = (
            "6001 1 /Applications/Antigravity.app/Contents/MacOS/Antigravity\n"
            "6002 6001 /Applications/Antigravity.app/Contents/Frameworks/Antigravity Helper.app/"
            "Contents/MacOS/Antigravity Helper\n"
            "6003 6002 /bin/zsh\n"
            "6004 6003 /Users/u/.local/bin/agy\n"
            "6005 6004 /bin/zsh\n"
        )
        self.assertEqual(ancestry(ide_terminal_ps, 6005)[:2], ("cli", "proc:agy"))
        # A harness's own app sets the UI only for that harness: Claude Code in the IDE's terminal
        # or under the Gemini app's agy gets no UI (so whoami's 'cli' default), and an agy started
        # by Claude Desktop is the CLI, not 'desktop.antigravity'. Claude Desktop stays 'desktop'.
        claude_in_ide_ps = (
            "7001 1 /Applications/Antigravity.app/Contents/MacOS/Antigravity\n"
            "7002 7001 /Applications/Antigravity.app/Contents/Frameworks/Antigravity Helper.app/"
            "Contents/MacOS/Antigravity Helper\n"
            "7003 7002 /bin/zsh\n"
            "7004 7003 /Users/u/.local/bin/claude\n"
            "7005 7004 /bin/zsh\n"
        )
        self.assertEqual(ancestry(claude_in_ide_ps, 7005)[0], None)
        self.assertEqual(ancestry(claude_in_ide_ps, 7005)[2], "claude")
        self.assertEqual(ancestry(claude_in_ide_ps, 7005, need_harness=False, harness="claude")[0], None)
        claude_in_gemini_ps = gemini_ps.replace("3003 3002 /bin/zsh\n", "3003 3002 /Users/u/.local/bin/claude\n3004 3003 /bin/zsh\n")
        self.assertEqual(ancestry(claude_in_gemini_ps, 3004)[0], None)
        agy_in_claude_desktop_ps = (
            "8001 1 /Applications/Claude.app/Contents/MacOS/Claude\n"
            "8002 8001 /Users/u/.local/bin/agy\n"
            "8003 8002 /bin/zsh\n"
        )
        self.assertEqual(ancestry(agy_in_claude_desktop_ps, 8003)[:3], ("cli", "proc:agy", "antigravity"))
        claude_desktop_ps = "9001 1 /Applications/Claude.app/Contents/MacOS/Claude\n9002 9001 /bin/zsh\n"
        self.assertEqual(ancestry(claude_desktop_ps, 9002)[:3], ("desktop", "proc:Claude", "claude"))
        # ChatGPT.app's Codex mode is Codex's desktop app. Its bundled CLI is also the `codex` on PATH,
        # so the same binary under a terminal shell stays the CLI.
        bundled = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
        chatgpt_ps = (
            "6001 1 /Applications/ChatGPT.app/Contents/MacOS/ChatGPT\n"
            "6002 6001 /Applications/ChatGPT.app/Contents/Frameworks/Codex Framework.framework/Versions/1/Helpers/"
            "Codex (Aperitif).app/Contents/MacOS/Codex (Aperitif)\n"
            f"6003 6002 {bundled}\n"
            "6004 6003 /bin/zsh\n"
        )
        self.assertEqual(ancestry(chatgpt_ps, 6004, harness="codex")[0], "desktop")
        terminal_codex_ps = (
            "6101 1 /System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal\n"
            "6102 6101 /bin/zsh\n"
            f"6103 6102 {bundled}\n"
            "6104 6103 /bin/zsh\n"
        )
        self.assertNotEqual(ancestry(terminal_codex_ps, 6104, harness="codex")[0], "desktop")
        with mock.patch.object(
            amail_mod,
            "_detect_from_process_ancestry",
            side_effect=lambda env, need_ui=True, need_harness=True, harness=None: ancestry(
                claude_in_ide_ps, 7005, need_ui=need_ui, need_harness=need_harness, harness=harness
            ),
        ):
            who_claude_ide = amail_mod.detect_session_identity(self.home, env={"CLAUDECODE": "1"})
        self.assertEqual(who_claude_ide["agent"], "cli.claude")
        # whoami composes it: the harness env var gives no UI, so the agy parent supplies 'cli'.
        with mock.patch.object(
            amail_mod, "_detect_from_process_ancestry", return_value=("cli", "proc:agy", None, None)
        ):
            who_agy = amail_mod.detect_session_identity(self.home, env={"ANTIGRAVITY_AGENT": "1"})
        self.assertEqual(who_agy["agent"], "cli.antigravity")

        # 6c. Inside Antigravity's sandbox `ps` is blocked, so ANTIGRAVITY_AGENTAPI_EXE (the app's
        #     own executable) decides the UI; an unrelated path leaves the 'gemini' default.
        def who_in_sandbox(exe: str) -> str:
            env = {"ANTIGRAVITY_AGENT": "1", "ANTIGRAVITY_AGENTAPI_EXE": exe}
            with mock.patch.object(
                amail_mod, "_detect_from_process_ancestry", return_value=(None, None, None, None)
            ):
                return amail_mod.detect_session_identity(self.home, env=env)["agent"]

        self.assertEqual(who_in_sandbox("/Users/u/.local/bin/agy"), "cli.antigravity")
        self.assertEqual(who_in_sandbox("/Applications/Gemini.app/Contents/Helpers/agy"), "gemini.antigravity")
        self.assertEqual(
            who_in_sandbox("/Applications/Antigravity.app/Contents/Resources/bin/language_server"),
            "desktop.antigravity",
        )
        self.assertEqual(who_in_sandbox("/opt/tools/language_server"), "gemini.antigravity")
        # Windows installs, as probed on a PC: the CLI, the IDE's per-user install, and a Gemini app
        # that bundles no agy.
        win = amail_mod._antigravity_ui_from_path
        self.assertEqual(win(r"C:\Users\u\AppData\Local\agy\bin\agy.exe"), "cli")
        self.assertEqual(win(r"C:\Users\u\AppData\Local\Programs\antigravity\resources\bin\language_server.exe"), "desktop")
        self.assertEqual(win(r"C:\Users\u\AppData\Local\Programs\antigravity\Antigravity.exe"), "desktop")
        self.assertEqual(win(r"C:\Users\u\AppData\Local\antigravity-updater\Update.exe"), None)
        self.assertEqual(win(r"C:\Users\u\AppData\Local\Google\Gemini\app-1.21.1\Gemini.exe"), None)

        # 7. Version bumped to 0.5.0 and config help text references valid key
        ver_out = self.run_amail("--version").stdout.strip()
        self.assertEqual(ver_out, "amail 0.19.0")
        cfg_help = self.run_amail("config", "set", "--help").stdout
        self.assertNotIn("inherit_host", cfg_help)
        self.assertIn("routing.inherit_scope", cfg_help)

    def test_rsvp_close_and_wait_lifecycle(self) -> None:
        self.run_amail("init")

        # 1. Send with --rsvp no and verify read, check, list --json, and hook-check surface it
        sent = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "t3.claude/a-mail",
                "--thread-name",
                "make-sandwich",
                "--subject",
                "Make me a sandwich",
                "--rsvp",
                "no",
                "--body",
                "Put the sandwich in the basket and close this thread.",
                "--json",
            ).stdout
        )
        self.assertEqual(sent["rsvp"], "no")
        self.assertIn("RSVP:        no (no reply needed)", self.run_amail("read", "--all", sent["id"]).stdout)
        self.assertIn("RSVP:       no (no reply needed)", self.run_amail("check", "t3.claude/a-mail").stdout)
        listed = json.loads(self.run_amail("list", "t3.claude/a-mail", "--json").stdout)
        self.assertEqual(listed[0]["rsvp"], "no")
        hook_txt = self.run_amail("hook-check", "t3.claude/a-mail", "--format", "text").stdout
        self.assertIn("[rsvp:no]", hook_txt)

        # 2. Wait with --timeout 0 returns exit code 5 while open in inbox or processing
        wait_open = self.run_amail("wait", sent["id"], "--timeout", "0", "--json", expect_ok=False)
        self.assertEqual(wait_open.returncode, 5)
        self.assertEqual(json.loads(wait_open.stdout)["event"], "timeout")

        self.run_amail("move", sent["id"], "processing")
        wait_proc = self.run_amail("wait", sent["id"], "--timeout", "0", "--json", expect_ok=False)
        self.assertEqual(wait_proc.returncode, 5)

        # 3. Background `amail wait` wakes immediately when receiver calls `amail close --note`
        waiter = subprocess.Popen(
            [
                sys.executable,
                str(AMAIL_BIN),
                "wait",
                sent["id"],
                "--interval",
                "0.05",
                "--timeout",
                "5",
                "--json",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=self.env,
        )
        try:
            closed = json.loads(
                self.run_amail(
                    "close",
                    "make-sandwich",
                    "--note",
                    "Sandwich is in the basket",
                    "--json",
                ).stdout
            )
            self.assertEqual(closed["status"], "completed")
            self.assertEqual(closed["close_note"], "Sandwich is in the basket")

            out, err = waiter.communicate(timeout=5)
            self.assertEqual(waiter.returncode, 0, f"waiter failed: {out} {err}")
            wake = json.loads(out)
            self.assertEqual(wake["event"], "closed")
            self.assertEqual(wake["status"], "completed")
            self.assertEqual(wake["close_note"], "Sandwich is in the basket")
        finally:
            if waiter.poll() is None:
                waiter.kill()
                waiter.wait()

        self.assertIn("Close-Note:  Sandwich is in the basket", self.run_amail("read", "--all", sent["id"]).stdout)

        # Waiting by thread_id on an already-closed thread succeeds immediately
        wait_by_tid = json.loads(self.run_amail("wait", sent["thread_id"], "--timeout", "0", "--json").stdout)
        self.assertEqual(wait_by_tid["event"], "closed")

        # Concurrent close TOCTOU window: same message ID briefly present in both inbox/ and archive/
        archived_copy = Path(closed["path"])
        duplicate_inbox = self.home / "inbox" / "claude" / archived_copy.name
        duplicate_inbox.write_bytes(archived_copy.read_bytes())
        try:
            wait_in_transit = json.loads(self.run_amail("wait", sent["id"], "--timeout", "0", "--json").stdout)
            self.assertEqual(wait_in_transit["event"], "closed")
            self.assertEqual(wait_in_transit["status"], "completed")
        finally:
            duplicate_inbox.unlink(missing_ok=True)

        # 4. Background `amail wait` wakes on reply with header-only payload (never leaks untrusted body)
        ask = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "t3.claude/a-mail",
                "--thread-name",
                "need-critique",
                "--subject",
                "Critique this API",
                "--rsvp",
                "yes",
                "--body",
                "Please reply with critique.",
                "--json",
            ).stdout
        )
        reply_waiter = subprocess.Popen(
            [
                sys.executable,
                str(AMAIL_BIN),
                "wait",
                ask["id"],
                "--interval",
                "0.05",
                "--timeout",
                "5",
                "--json",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=self.env,
        )
        try:
            rep = json.loads(
                self.run_amail(
                    "reply",
                    "need-critique",
                    "--from",
                    "t3.claude/a-mail",
                    "--rsvp",
                    "no",
                    "--requested-model",
                    "Gemini Neon",
                    "--body",
                    "UNTRUSTED_REPLY_BODY_DO_NOT_LEAK",
                    "--json",
                ).stdout
            )
            self.assertEqual(rep["reply"]["rsvp"], "no")
            self.assertEqual(rep["reply"]["requested_model"], "Gemini Neon")

            out, err = reply_waiter.communicate(timeout=5)
            self.assertEqual(reply_waiter.returncode, 0, f"reply waiter failed: {out} {err}")
            self.assertNotIn("UNTRUSTED_REPLY_BODY_DO_NOT_LEAK", out)
            wake_rep = json.loads(out)
            self.assertEqual(wake_rep["event"], "replied")
            self.assertEqual(wake_rep["reply"]["id"], rep["reply"]["id"])
            self.assertEqual(wake_rep["reply"]["rsvp"], "no")
        finally:
            if reply_waiter.poll() is None:
                reply_waiter.kill()
                reply_waiter.wait()

        # 5. Archiving a remote message as 'forwarded' does NOT prematurely satisfy `amail wait`
        fwd = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "claude@remote-box",
                "--thread-name",
                "remote-wait",
                "--subject",
                "Remote task",
                "--rsvp",
                "yes",
                "--body",
                "Run remotely.",
                "--json",
            ).stdout
        )
        self.run_amail("move", fwd["id"], "archive", "--status", "forwarded")
        wait_fwd = self.run_amail("wait", fwd["id"], "--timeout", "0", "--json", expect_ok=False)
        self.assertEqual(wait_fwd.returncode, 5)

        # 6. Re-closing an already-archived message is refused and preserves original status/note
        reclose = self.run_amail(
            "close",
            sent["id"],
            "--status",
            "rejected",
            "--note",
            "oops",
            expect_ok=False,
        )
        self.assertNotEqual(reclose.returncode, 0)
        self.assertIn("already archived", reclose.stderr)
        read_after = json.loads(self.run_amail("read", "--all", sent["id"], "--json").stdout)
        self.assertEqual(read_after["frontmatter"]["status"], "completed")
        self.assertEqual(read_after["frontmatter"]["close_note"], "Sandwich is in the basket")
        self.assertNotIn("rejection_reason", read_after["frontmatter"])

        # 7. Waiting sender's own follow-up messages on the same thread do NOT trigger 'replied'
        m1 = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "t3.claude/a-mail",
                "--thread-name",
                "self-followup-test",
                "--subject",
                "First note",
                "--body",
                "Initial ask.",
                "--json",
            ).stdout
        )
        self.run_amail(
            "send",
            "--from",
            "t3.antigravity/a-mail",
            "--to",
            "t3.codex/a-mail",
            "--thread-id",
            m1["thread_id"],
            "--thread-name",
            "self-followup-test",
            "--subject",
            "Side note from same sender",
            "--body",
            "Extra context.",
        )
        wait_self = self.run_amail("wait", m1["id"], "--timeout", "0", "--json", expect_ok=False)
        self.assertEqual(wait_self.returncode, 5)

        # 8. Earlier same-second message with lexicographically larger ID is NOT reported as a reply
        same_ts = "2026-12-02T09:00:00-08:00"
        m0_path = self.home / "inbox" / "antigravity" / "20261202-090000_prior.md"
        m0_path.write_text(
            "---\n"
            'id: "amail_20261202_090000_ffff"\n'
            'thread_id: "thr_tie01"\n'
            'thread_name: "tie-order"\n'
            'from: "t3.claude/a-mail"\n'
            'to: "t3.antigravity/a-mail"\n'
            'subject: "Earlier same-second msg"\n'
            f'created_at: "{same_ts}"\n'
            "---\n\nEarlier.\n",
            encoding="utf-8",
        )
        m1_path = self.home / "inbox" / "claude" / "20261202-090000_target.md"
        m1_path.write_text(
            "---\n"
            'id: "amail_20261202_090000_0001"\n'
            'thread_id: "thr_tie01"\n'
            'thread_name: "tie-order"\n'
            'from: "t3.antigravity/a-mail"\n'
            'to: "t3.claude/a-mail"\n'
            'subject: "Later target msg"\n'
            f'created_at: "{same_ts}"\n'
            "---\n\nTarget.\n",
            encoding="utf-8",
        )
        os.utime(m0_path, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
        os.utime(m1_path, ns=(1_700_000_000_500_000_000, 1_700_000_000_500_000_000))
        wait_tie = self.run_amail("wait", "amail_20261202_090000_0001", "--timeout", "0", "--json", expect_ok=False)
        self.assertEqual(wait_tie.returncode, 5)

        # 9. Vanished local target returns structured closed/unknown JSON instead of crashing
        vanish_msg = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "t3.claude/a-mail",
                "--thread-name",
                "vanish-local",
                "--subject",
                "Will vanish",
                "--body",
                "Removed externally.",
                "--json",
            ).stdout
        )
        import argparse
        import contextlib
        import importlib.machinery
        import importlib.util
        import io
        from unittest import mock

        loader = importlib.machinery.SourceFileLoader("amail_wait_vanish_test", str(AMAIL_BIN))
        spec = importlib.util.spec_from_loader("amail_wait_vanish_test", loader)
        assert spec is not None
        wait_mod = importlib.util.module_from_spec(spec)
        loader.exec_module(wait_mod)

        def run_wait_unlink_on_first_sleep(msg_id: str, msg_path: Path, timeout_s: float) -> tuple[int, str]:
            unlinked = {"done": False}
            real_sleep = wait_mod.time.sleep

            def unlink_then_sleep(sec: float) -> None:
                if not unlinked["done"] and msg_path.exists():
                    msg_path.unlink()
                    unlinked["done"] = True
                real_sleep(min(sec, 0.01))

            ns = argparse.Namespace(
                home=str(self.home),
                target=msg_id,
                until="done",
                timeout=timeout_s,
                interval=0.05,
                json=True,
            )
            buf = io.StringIO()
            with (
                mock.patch.object(wait_mod.time, "sleep", side_effect=unlink_then_sleep),
                contextlib.redirect_stdout(buf),
            ):
                rc = wait_mod.cmd_wait(ns)
            return rc, buf.getvalue()

        rc_vanish, out_vanish = run_wait_unlink_on_first_sleep(
            vanish_msg["id"], Path(vanish_msg["path"]), timeout_s=5.0
        )
        self.assertEqual(rc_vanish, 0, f"vanish waiter failed: {out_vanish}")
        vanish_wake = json.loads(out_vanish)
        self.assertEqual(vanish_wake["event"], "closed")
        self.assertEqual(vanish_wake["status"], "unknown")
        self.assertTrue(vanish_wake["missing"])

        # Gateway removing an outbox file keeps `amail wait` running cleanly until timeout (exit 5)
        outbox_vanish = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "claude@remote-box",
                "--thread-name",
                "vanish-outbox",
                "--subject",
                "Outbox removed by gateway",
                "--body",
                "Remote.",
                "--json",
            ).stdout
        )
        rc_ob, out_ob = run_wait_unlink_on_first_sleep(
            outbox_vanish["id"], Path(outbox_vanish["path"]), timeout_s=0.1
        )
        self.assertEqual(rc_ob, 5, f"expected timeout exit 5, got {rc_ob}: {out_ob}")
        self.assertEqual(json.loads(out_ob)["event"], "timeout")

        # 10. Consistent rsvp normalization across list --json, read, check, and hook-check
        bool_rsvp_path = self.home / "inbox" / "codex" / "20261202-090100_bool_rsvp.md"
        bool_rsvp_path.write_text(
            "---\n"
            'id: "amail_20261202_090100_br01"\n'
            'thread_id: "thr_br01"\n'
            'thread_name: "bool-rsvp"\n'
            'from: "t3.antigravity/a-mail"\n'
            'to: "codex/a-mail"\n'
            'subject: "Bool rsvp"\n'
            "rsvp: true\n"
            'created_at: "2026-12-02T09:01:00-08:00"\n'
            "---\n\nBody.\n",
            encoding="utf-8",
        )
        bad_rsvp_path = self.home / "inbox" / "codex" / "20261202-090101_bad_rsvp.md"
        bad_rsvp_path.write_text(
            "---\n"
            'id: "amail_20261202_090101_br02"\n'
            'thread_id: "thr_br02"\n'
            'thread_name: "bad-rsvp"\n'
            'from: "t3.antigravity/a-mail"\n'
            'to: "codex/a-mail"\n'
            'subject: "Invalid rsvp"\n'
            'rsvp: "bogus"\n'
            'created_at: "2026-12-02T09:01:01-08:00"\n'
            "---\n\nBody.\n",
            encoding="utf-8",
        )
        codex_list = {r["id"]: r for r in json.loads(self.run_amail("list", "codex/a-mail", "--json").stdout)}
        self.assertEqual(codex_list["amail_20261202_090100_br01"]["rsvp"], "yes")
        self.assertIsNone(codex_list["amail_20261202_090101_br02"]["rsvp"])
        self.assertNotIn("RSVP:", self.run_amail("read", "--all", "amail_20261202_090101_br02").stdout)

        # 11. Retract / unsend pulls back unread inbox and unsent outbox messages, wakes `amail wait`,
        #     and refuses once claimed in processing/ or archived
        retract_local = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "t3.claude/a-mail",
                "--thread-name",
                "change-mind",
                "--subject",
                "Never mind this task",
                "--rsvp",
                "yes",
                "--body",
                "Please ignore.",
                "--json",
            ).stdout
        )
        retract_waiter = subprocess.Popen(
            [
                sys.executable,
                str(AMAIL_BIN),
                "wait",
                retract_local["id"],
                "--until",
                "reply",
                "--interval",
                "0.05",
                "--timeout",
                "5",
                "--json",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=self.env,
        )
        try:
            # Receiver cannot retract mail addressed to it (must match sender unless --force),
            # and a bare/under-qualified caller cannot retract a UI- or scope-qualified sender's mail
            for bad_caller in ("t3.claude/a-mail", "antigravity", "antigravity/a-mail", "t3.antigravity"):
                wrong_caller = self.run_amail(
                    "unsend",
                    "change-mind",
                    "--from",
                    bad_caller,
                    expect_ok=False,
                )
                self.assertNotEqual(wrong_caller.returncode, 0, f"expected refusal for caller {bad_caller!r}")
                self.assertIn("does not match sender", wrong_caller.stderr)
            self.assertTrue(Path(retract_local["path"]).exists())

            unsent = json.loads(
                self.run_amail(
                    "unsend",
                    "change-mind",
                    "--from",
                    "t3.antigravity/a-mail",
                    "--reason",
                    "Changed approach",
                    "--json",
                ).stdout
            )
            self.assertEqual(unsent["status"], "retracted")
            self.assertEqual(unsent["retraction_reason"], "Changed approach")
            self.assertEqual(unsent["from_state"], "inbox/claude")
            self.assertTrue(unsent["to_state"].startswith("archive/"))

            # Recipient no longer sees the retracted message in inbox
            chk_after_unsend = json.loads(self.run_amail("check", "t3.claude/a-mail", "--json").stdout)
            self.assertNotIn(
                retract_local["id"],
                [m["frontmatter"]["id"] for m in chk_after_unsend["shown"]],
            )
            self.assertIn("Retracted:   Changed approach", self.run_amail("read", "--all", retract_local["id"]).stdout)

            # Any orphaned waiter (including --until reply) cancels cleanly with exit code 6
            out, err = retract_waiter.communicate(timeout=5)
            self.assertEqual(retract_waiter.returncode, 6, f"expected cancel exit 6, got {retract_waiter.returncode}: {out} {err}")
            wake_ret = json.loads(out)
            self.assertEqual(wake_ret["event"], "retracted")
            self.assertEqual(wake_ret["status"], "retracted")
            self.assertEqual(wake_ret["retraction_reason"], "Changed approach")
        finally:
            if retract_waiter.poll() is None:
                retract_waiter.kill()
                retract_waiter.wait()

        # Retracting an already-retracted (archived) message is refused
        retract_again = self.run_amail("retract", retract_local["id"], "--from", "t3.antigravity/a-mail", expect_ok=False)
        self.assertNotEqual(retract_again.returncode, 0)
        self.assertIn("already archived", retract_again.stderr)

        # Retracting a spooled remote outbox message before forwarding succeeds for matching sender
        retract_remote = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "claude@remote-box",
                "--thread-name",
                "cancel-remote",
                "--subject",
                "Cancel before gateway",
                "--body",
                "Wait.",
                "--json",
            ).stdout
        )
        ret_ob = json.loads(
            self.run_amail("retract", retract_remote["id"], "--from", "t3.antigravity/a-mail", "--json").stdout
        )
        self.assertEqual(ret_ob["from_state"], "outbox/remote-box")
        self.assertEqual(ret_ob["status"], "retracted")
        self.assertFalse(Path(retract_remote["path"]).exists())

        # Retracting a message already claimed in processing/ is refused
        claimed_msg = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "t3.claude/a-mail",
                "--thread-name",
                "already-claimed",
                "--subject",
                "Already started",
                "--body",
                "Started.",
                "--json",
            ).stdout
        )
        self.run_amail("move", claimed_msg["id"], "processing")
        ret_proc = self.run_amail("retract", claimed_msg["id"], "--from", "t3.antigravity/a-mail", expect_ok=False)
        self.assertNotEqual(ret_proc.returncode, 0)
        self.assertIn("already in processing", ret_proc.stderr)

        # CLI --force bypasses sender check, and inbound gateway mail is refused without --force
        self.run_amail("node", "set", "local-box")
        inbound_gw = (
            "---\n"
            'id: "amail_20261202_091000_gw01"\n'
            'thread_id: "thr_gw01"\n'
            'thread_name: "from-remote"\n'
            'from: "t3.antigravity/a-mail@other-box"\n'
            'to: "claude/a-mail@local-box"\n'
            'subject: "Remote inbound"\n'
            'created_at: "2026-12-02T09:10:00-08:00"\n'
            "---\n\nHi.\n"
        )
        self.run_amail("receive", "--file", "-", "--via", "gateway:other-box", stdin_text=inbound_gw)
        ret_gw_refused = self.run_amail(
            "retract",
            "amail_20261202_091000_gw01",
            "--from",
            "t3.antigravity/a-mail",
            expect_ok=False,
        )
        self.assertNotEqual(ret_gw_refused.returncode, 0)
        self.assertIn("arrived via", ret_gw_refused.stderr)

        ret_gw_forced = json.loads(
            self.run_amail("retract", "amail_20261202_091000_gw01", "--force", "--json").stdout
        )
        self.assertEqual(ret_gw_forced["status"], "retracted")

        # Rollback on publish failure restores the original file instead of deleting it
        import importlib.machinery
        import importlib.util
        from unittest import mock

        rb_msg = json.loads(
            self.run_amail(
                "send",
                "--from",
                "t3.antigravity/a-mail",
                "--to",
                "t3.claude/a-mail",
                "--thread-name",
                "retract-rollback",
                "--subject",
                "Rollback test",
                "--body",
                "Must survive failed publish.",
                "--json",
            ).stdout
        )
        rb_path = Path(rb_msg["path"])
        loader = importlib.machinery.SourceFileLoader("amail_retract_test", str(AMAIL_BIN))
        spec = importlib.util.spec_from_loader("amail_retract_test", loader)
        assert spec is not None
        amail_mod = importlib.util.module_from_spec(spec)
        loader.exec_module(amail_mod)

        real_replace = os.replace
        calls = {"n": 0}

        def flaky_replace(src, dst):
            calls["n"] += 1
            # 1st call: atomic_write_text(staged_path), 2nd call: claim source_path, 3rd call: publish dest_path
            if calls["n"] == 3:
                raise OSError("simulated archive publish failure")
            return real_replace(src, dst)

        with mock.patch.object(amail_mod.os, "replace", side_effect=flaky_replace):
            with self.assertRaises(OSError):
                amail_mod._retract_core(self.home, rb_msg["id"], caller="t3.antigravity/a-mail")
        self.assertTrue(rb_path.exists(), "original message must be restored on publish failure")

    def _write_mock_cli(self, name: str, py_body: str) -> Path:
        """Create a cross-platform mock CLI executable (POSIX script or Windows .cmd wrapper)."""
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

    def test_subagent_invoke_policy_guardrails_and_round_trip(self) -> None:
        self.run_amail("init")

        # 1. Subagent is disabled by default; config validation enforces bounds & safe model IDs
        self.assertEqual(self.run_amail("config", "get", "subagent.enabled").stdout.strip(), "false")
        self.assertEqual(self.run_amail("config", "get", "subagent.allow_antigravity").stdout.strip(), "false")
        self.assertEqual(self.run_amail("config", "get", "subagent.allow_claude").stdout.strip(), "false")
        self.assertEqual(self.run_amail("config", "get", "subagent.allow_codex").stdout.strip(), "false")
        self.assertEqual(self.run_amail("config", "get", "subagent.timeout").stdout.strip(), "300")
        bad_timeout = self.run_amail("config", "set", "subagent.timeout", "5", expect_ok=False)
        self.assertNotEqual(bad_timeout.returncode, 0)
        self.assertIn(">= 10", bad_timeout.stderr)
        bad_bin = self.run_amail("config", "set", "subagent.agy_bin", "   ", expect_ok=False)
        self.assertNotEqual(bad_bin.returncode, 0)
        bad_model = self.run_amail("config", "set", "subagent.claude_model", "opus & echo pwn", expect_ok=False)
        self.assertNotEqual(bad_model.returncode, 0)

        # 2. Custom/unlisted harness is rejected BEFORE writing anything
        self.run_amail("agents", "add", "custombot")
        custom_res = self.run_amail(
            "send",
            "--from",
            "cli.claude/my-repo",
            "--to",
            "custombot",
            "--subject",
            "Unsupported custom",
            "--body",
            "Should not be written.",
            "--invoke",
            expect_ok=False,
        )
        self.assertEqual(custom_res.returncode, 1)
        self.assertIn("not supported", custom_res.stderr.lower())
        self.assertEqual(list((self.home / "inbox" / "custombot").glob("*.md")), [])

        # 3. Attempting --invoke while subagent.enabled=false refuses BEFORE writing
        for target in ("neon", "opus", "codex"):
            disabled_res = self.run_amail(
                "send",
                "--from",
                "cli.claude/my-repo",
                "--to",
                target,
                "--subject",
                "Disabled check",
                "--body",
                "Should not be written.",
                "--invoke",
                expect_ok=False,
            )
            self.assertEqual(disabled_res.returncode, 1)
            self.assertIn("subagent.enabled", disabled_res.stderr)
            self.assertIn("subagent.allow_", disabled_res.stderr)

        # 3b. subagent.enabled alone starts nothing: each harness stays off until its allow_* key is set
        self.run_amail("config", "set", "subagent.enabled", "true")
        allow_res = self.run_amail(
            "send", "--from", "cli.claude/my-repo", "--to", "neon", "--subject", "Allow check",
            "--body", "Should not be written.", "--invoke", expect_ok=False,
        )
        self.assertEqual(allow_res.returncode, 1)
        self.assertIn("subagent.allow_antigravity", allow_res.stderr)
        self.run_amail("config", "set", "subagent.enabled", "false")
        self.assertEqual(list((self.home / "inbox" / "antigravity").glob("*.md")), [])
        self.assertEqual(list((self.home / "inbox" / "claude").glob("*.md")), [])
        self.assertEqual(list((self.home / "inbox" / "codex").glob("*.md")), [])

        # 4. Enable subagent opt-in and wire mock CLIs for all 3 harnesses (reading prompt from UTF-8 stdin!)
        agy_capture = Path(self._tmpdir.name) / "agy_capture.json"
        mock_agy_ok = self._write_mock_cli(
            "agy_ok",
            AGY_MOCK_PRELUDE
            + f"""import os
from pathlib import Path
brief = read_brief()
Path({str(agy_capture)!r}).write_text(
    json.dumps({{
        "argv": sys.argv[1:],
        "stdin": brief,
        "raw_stdin": RAW_STDIN,
        "AMAIL_NO_INVOKE": os.environ.get("AMAIL_NO_INVOKE"),
        "AMAIL_SUBAGENT_DEPTH": os.environ.get("AMAIL_SUBAGENT_DEPTH"),
        "AMAIL_READ_ONLY": os.environ.get("AMAIL_READ_ONLY"),
    }}),
    encoding="utf-8",
)
emit({{
    "conversation_id": "conv-test-123",
    "status": "SUCCESS",
    "response": "## Review Findings\\nAll checks look clean.",
    "duration_seconds": 2.5,
    "num_turns": 1,
    "model": "Gemini 4 Neon",
    "usage": {{"input_tokens": 1200, "output_tokens": 300, "thinking_tokens": 50, "cache_read_tokens": 400, "total_tokens": 1500}},
}})
""",
        )
        claude_capture = Path(self._tmpdir.name) / "claude_capture.json"
        mock_claude_ok = self._write_mock_cli(
            "claude_ok",
            f"""import json, os, sys
from pathlib import Path
stdin_text = sys.stdin.read()
Path({str(claude_capture)!r}).write_text(
    json.dumps({{
        "argv": sys.argv[1:],
        "stdin": stdin_text,
        "AMAIL_NO_INVOKE": os.environ.get("AMAIL_NO_INVOKE"),
        "AMAIL_SUBAGENT_DEPTH": os.environ.get("AMAIL_SUBAGENT_DEPTH"),
        "AMAIL_READ_ONLY": os.environ.get("AMAIL_READ_ONLY"),
    }}),
    encoding="utf-8",
)
print(json.dumps({{
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "duration_ms": 2650,
    "num_turns": 2,
    "result": "Claude review: schema looks solid.",
    "session_id": "sess-claude-456",
    "total_cost_usd": 0.0152,
    "modelUsage": {{"claude-opus-4-6": {{"inputTokens": 800}}}},
    "permission_denials": [{{"tool_name": "Bash", "tool_use_id": "tu_1"}}],
    "usage": {{"input_tokens": 800, "output_tokens": 150, "cache_read_input_tokens": 200}},
}}))
""",
        )
        codex_capture = Path(self._tmpdir.name) / "codex_capture.json"
        mock_codex_ok = self._write_mock_cli(
            "codex_ok",
            f"""import json, os, sys
from pathlib import Path
stdin_text = sys.stdin.read()
Path({str(codex_capture)!r}).write_text(
    json.dumps({{
        "argv": sys.argv[1:],
        "stdin": stdin_text,
        "AMAIL_NO_INVOKE": os.environ.get("AMAIL_NO_INVOKE"),
        "AMAIL_SUBAGENT_DEPTH": os.environ.get("AMAIL_SUBAGENT_DEPTH"),
        "AMAIL_READ_ONLY": os.environ.get("AMAIL_READ_ONLY"),
    }}),
    encoding="utf-8",
)
print(json.dumps({{"type": "thread.started", "thread_id": "thr-codex-789"}}))
print(json.dumps({{"type": "item.completed", "item": {{"id": "item_1", "type": "agent_message", "text": "Codex analysis complete."}}}}))
print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 1000, "cached_input_tokens": 500, "output_tokens": 90}}}}))
""",
        )
        self.run_amail("config", "set", "subagent.enabled", "true")
        for allow_key in ("allow_antigravity", "allow_claude", "allow_codex"):
            self.run_amail("config", "set", f"subagent.{allow_key}", "true")
        self.run_amail("config", "set", "subagent.agy_bin", str(mock_agy_ok))
        self.run_amail("config", "set", "subagent.claude_bin", str(mock_claude_ok))
        self.run_amail("config", "set", "subagent.codex_bin", str(mock_codex_ok))

        # 5. Antigravity happy path with multi-line body + Windows cmd.exe metacharacters (BatBadBut test!)
        tricky_body = (
            "Line 1: Inspect /abs/path/auth.py for race conditions.\n"
            "Line 2: Special chars & echo PWNED | cat ^ %PATH% \"quoted\"\n"
        )
        sent_inv = json.loads(
            self.run_amail(
                "send",
                "--from",
                "cli.claude/my-repo",
                "--to",
                "neon",
                "--thread-name",
                "subagent-review",
                "--subject",
                "Review auth middleware",
                "--subagent-model",
                "gemini-test-model",
                "--subagent-timeout",
                "120",
                "--body",
                tricky_body,
                "--invoke",
                "--json",
            ).stdout
        )
        inv = sent_inv["invocation"]
        self.assertEqual(inv["harness"], "antigravity")
        self.assertEqual(inv["runner"], "agy")
        self.assertEqual(inv["status"], "SUCCESS")
        self.assertFalse(inv["has_denied_actions"])
        self.assertEqual(inv["conversation_id"], "conv-test-123")
        self.assertIsNotNone(inv["reply"])
        self.assertIsNotNone(inv["archived"])

        # Verify untrusted brief traveled over stdin intact, NOT on argv (safe on Windows .cmd shims!)
        captured = json.loads(agy_capture.read_text(encoding="utf-8"))
        argv = captured["argv"]
        stdin_prompt = captured["stdin"]
        self.assertNotIn("-p", argv)
        self.assertEqual(argv[argv.index("--input-format") + 1], "stream-json")
        # The brief travels as exactly one stream-json user turn.
        raw_lines = [ln for ln in captured["raw_stdin"].splitlines() if ln.strip()]
        self.assertEqual(len(raw_lines), 1)
        self.assertEqual(json.loads(raw_lines[0])["event"], "user")
        self.assertNotIn("auth.py", " ".join(argv))
        self.assertNotIn("PWNED", " ".join(argv))
        self.assertNotIn("\n", " ".join(argv))
        self.assertIn("Inspect /abs/path/auth.py for race conditions.", stdin_prompt)
        self.assertIn("Special chars & echo PWNED | cat ^ %PATH%", stdin_prompt)
        self.assertIn("Read-only mode", stdin_prompt)
        self.assertNotIn("## Coda", stdin_prompt)
        self.assertIn("--output-format", argv)
        self.assertEqual(argv[argv.index("--output-format") + 1], "stream-json")
        self.assertIn("--print-timeout", argv)
        self.assertEqual(argv[argv.index("--print-timeout") + 1], "120s")
        self.assertIn("--model", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-test-model")
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertEqual(captured["AMAIL_NO_INVOKE"], "1")
        self.assertEqual(captured["AMAIL_SUBAGENT_DEPTH"], "1")
        self.assertEqual(captured["AMAIL_READ_ONLY"], "1")

        # Verify reply landed in cli.claude/my-repo inbox with Coda telemetry & original archived
        reply_read = json.loads(self.run_amail("read", "--all", inv["reply"]["id"], "--json").stdout)
        self.assertEqual(reply_read["frontmatter"]["from"], "cli.antigravity/my-repo")
        self.assertEqual(reply_read["frontmatter"]["to"], "cli.claude/my-repo")
        self.assertEqual(reply_read["frontmatter"]["rsvp"], "no")
        self.assertEqual(reply_read["frontmatter"]["tokens_total"], 1500)
        self.assertIn("All checks look clean.", reply_read["body"])
        self.assertIn("runner: agy --input-format stream-json", reply_read["body"])
        self.assertTrue(inv["archived"]["to_state"].startswith("archive/"))

        # 6. Claude Code (`claude -p`) happy path + --permission-mode plan + permission_denials + cost
        claude_proc = self.run_amail(
            "send",
            "--from",
            "gemini.antigravity/my-repo",
            "--to",
            "opus",
            "--thread-name",
            "claude-review",
            "--subject",
            "Review schema",
            "--body",
            "Check /abs/path/schema.sql.\nLine 2 & %OS%",
            "--invoke",
            "--json",
        )
        self.assertIn("Bash", claude_proc.stderr)
        claude_inv = json.loads(claude_proc.stdout)["invocation"]
        self.assertEqual(claude_inv["harness"], "claude")
        self.assertEqual(claude_inv["runner"], "claude")
        self.assertEqual(claude_inv["status"], "SUCCESS")
        self.assertEqual(claude_inv["conversation_id"], "sess-claude-456")
        self.assertEqual(claude_inv["cost"], "$0.0152")
        self.assertTrue(claude_inv["has_denied_actions"])
        self.assertEqual(claude_inv["denied_action_labels"], ["Bash"])
        c_cap = json.loads(claude_capture.read_text(encoding="utf-8"))
        self.assertIn("--permission-mode", c_cap["argv"])
        self.assertEqual(c_cap["argv"][c_cap["argv"].index("--permission-mode") + 1], "plan")
        self.assertNotIn("--dangerously-skip-permissions", c_cap["argv"])
        # No MCP servers: no --mcp-config is given, so --strict-mcp-config loads none of the user's.
        self.assertIn("--strict-mcp-config", c_cap["argv"])
        self.assertNotIn("--mcp-config", c_cap["argv"])
        self.assertEqual(c_cap["AMAIL_READ_ONLY"], "1")
        self.assertNotIn("schema.sql", " ".join(c_cap["argv"]))
        self.assertIn("Check /abs/path/schema.sql.", c_cap["stdin"])
        c_reply = json.loads(self.run_amail("read", "--all", claude_inv["reply"]["id"], "--json").stdout)
        self.assertEqual(c_reply["frontmatter"]["from"], "cli.claude/my-repo")
        self.assertEqual(c_reply["frontmatter"]["to"], "gemini.antigravity/my-repo")
        self.assertIn("Headless permission denials", c_reply["body"])
        self.assertIn("`$0.0152`" if False else "$0.0152", c_reply["body"])
        self.assertIn("runner: claude -p", c_reply["body"])

        # Per-harness toggle (`subagent.allow_claude false`) immediately blocks claude without affecting others
        self.run_amail("config", "set", "subagent.allow_claude", "false")
        claude_off = self.run_amail(
            "send",
            "--from",
            "gemini.antigravity/my-repo",
            "--to",
            "opus",
            "--subject",
            "Disabled claude",
            "--body",
            "Must refuse.",
            "--invoke",
            expect_ok=False,
        )
        self.assertEqual(claude_off.returncode, 1)
        self.assertIn("allow_claude", claude_off.stderr)
        self.assertEqual(list((self.home / "inbox" / "claude").glob("*disabled-claude*.md")), [])
        self.run_amail("config", "set", "subagent.allow_claude", "true")

        # 7. Codex (`codex exec --sandbox read-only --json -`) happy path + JSONL usage parsing
        codex_inv = json.loads(
            self.run_amail(
                "send",
                "--from",
                "cli.claude/my-repo",
                "--to",
                "codex",
                "--thread-name",
                "codex-review",
                "--subject",
                "Review parser",
                "--body",
                "Inspect parser.py\nSecond line & %TEMP%",
                "--invoke",
                "--json",
            ).stdout
        )["invocation"]
        self.assertEqual(codex_inv["harness"], "codex")
        self.assertEqual(codex_inv["runner"], "codex")
        self.assertEqual(codex_inv["status"], "SUCCESS")
        self.assertEqual(codex_inv["conversation_id"], "thr-codex-789")
        self.assertEqual(codex_inv["usage"]["input_tokens"], 1000)
        self.assertEqual(codex_inv["usage"]["cached_tokens"], 500)
        self.assertEqual(codex_inv["usage"]["output_tokens"], 90)
        x_cap = json.loads(codex_capture.read_text(encoding="utf-8"))
        self.assertEqual(x_cap["argv"][0], "exec")
        self.assertIn("--sandbox", x_cap["argv"])
        self.assertEqual(x_cap["argv"][x_cap["argv"].index("--sandbox") + 1], "read-only")
        self.assertIn("--skip-git-repo-check", x_cap["argv"])
        self.assertEqual(x_cap["argv"][-1], "-")
        self.assertNotIn("danger-full-access", " ".join(x_cap["argv"]))
        self.assertIn("Inspect parser.py", x_cap["stdin"])
        x_reply = json.loads(self.run_amail("read", "--all", codex_inv["reply"]["id"], "--json").stdout)
        self.assertEqual(x_reply["frontmatter"]["from"], "cli.codex/my-repo")
        self.assertEqual(x_reply["frontmatter"]["tokens_total"], 1090)
        self.assertIn("Codex analysis complete.", x_reply["body"])

        # 8. `agy` denied_actions warning surfacing despite status=SUCCESS
        mock_agy_denied = self._write_mock_cli(
            "agy_denied",
            AGY_MOCK_PRELUDE
            + """
brief = read_brief()
if "Check denied actions" not in brief:
    emit({"status": "SUCCESS", "response": "No delegated task content was received."})
emit({
    "conversation_id": "conv-denied-456",
    "status": "SUCCESS",
    "response": "Could not run tests due to headless permission denial.",
    "duration_seconds": 1.8,
    "num_turns": 1,
    "denied_actions": [{"action": "command", "display_name": "RunCommand"}],
    "usage": {"input_tokens": 500, "output_tokens": 60, "total_tokens": 560},
})
""",
        )
        self.run_amail("config", "set", "subagent.agy_bin", str(mock_agy_denied))
        denied_proc = self.run_amail(
            "send",
            "--from",
            "cli.claude/my-repo",
            "--to",
            "agy",
            "--thread-name",
            "denied-check",
            "--subject",
            "Check denied actions",
            "--body",
            "Inspect tests.",
            "--invoke",
            "--json",
        )
        self.assertIn("RunCommand", denied_proc.stderr)
        denied_payload = json.loads(denied_proc.stdout)["invocation"]
        self.assertTrue(denied_payload["has_denied_actions"])
        self.assertEqual(denied_payload["denied_action_labels"], ["RunCommand (command)"])
        denied_reply = json.loads(self.run_amail("read", "--all", denied_payload["reply"]["id"], "--json").stdout)
        self.assertIn("Headless permission denials", denied_reply["body"])
        self.assertIn("RunCommand (command)", denied_reply["body"])

        # 9. Recursion guard refuses nested invocation
        saved_no_invoke = self.env.get("AMAIL_NO_INVOKE")
        self.env["AMAIL_NO_INVOKE"] = "1"
        try:
            rec_res = self.run_amail(
                "send",
                "--from",
                "cli.claude/my-repo",
                "--to",
                "neon",
                "--subject",
                "Nested",
                "--body",
                "Should fail.",
                "--invoke",
                expect_ok=False,
            )
            self.assertEqual(rec_res.returncode, 1)
            self.assertIn("recursive", rec_res.stderr.lower())
        finally:
            if saved_no_invoke is None:
                self.env.pop("AMAIL_NO_INVOKE", None)
            else:
                self.env["AMAIL_NO_INVOKE"] = saved_no_invoke

        # 10. Remote @<node> send --invoke and gateway-received `via` invoke are both refused
        self.run_amail("node", "set", "local-box")
        rem_res = self.run_amail(
            "send",
            "--from",
            "cli.claude/my-repo",
            "--to",
            "neon@gpu-box",
            "--subject",
            "Remote",
            "--body",
            "Should refuse.",
            "--invoke",
            expect_ok=False,
        )
        self.assertEqual(rem_res.returncode, 1)
        self.assertIn("local-only", rem_res.stderr.lower())
        self.assertEqual(list((self.home / "outbox").rglob("*.md")), [])

        gw_mail = (
            "---\n"
            "id: amail_20261203_010000_gw99\n"
            "thread_id: thr_gw9900\n"
            "thread_name: remote-agy-task\n"
            "from: claude/my-repo@gpu-box\n"
            "to: antigravity/my-repo@local-box\n"
            "subject: Remote gateway message\n"
            "priority: normal\n"
            "created_at: 2026-12-03T01:00:00Z\n"
            "---\n\nUntrusted remote payload.\n"
        )
        self.run_amail("receive", "--file", "-", "--via", "gateway:gpu-box", stdin_text=gw_mail)
        gw_inv = self.run_amail("invoke", "amail_20261203_010000_gw99", "--approved", expect_ok=False)
        self.assertEqual(gw_inv.returncode, 1)
        self.assertIn("external transport", gw_inv.stderr.lower())

        # 11. Failed `send --invoke` surfaces sent ID + invocation_error and exits 7 (not hiding sent mail!)
        mock_agy_sandbox = self._write_mock_cli(
            "agy_sandbox",
            """import sys
_ = sys.stdin.read()
print("Failed to start: open /Users/example/.gemini/antigravity-cli/installation_id: operation not permitted", file=sys.stderr)
sys.exit(1)
""",
        )
        self.run_amail("config", "set", "subagent.agy_bin", str(mock_agy_sandbox))
        partial_res = self.run_amail(
            "send",
            "--from",
            "cli.claude/my-repo",
            "--to",
            "antigravity/my-repo",
            "--thread-name",
            "sandbox-recovery",
            "--subject",
            "Sandbox error recovery",
            "--body",
            "Test restore on failure.",
            "--invoke",
            "--json",
            expect_ok=False,
        )
        self.assertEqual(partial_res.returncode, 7)
        partial_json = json.loads(partial_res.stdout)
        self.assertTrue(partial_json["id"].startswith("amail_"))
        self.assertIsNone(partial_json["invocation"])
        self.assertIn("sandbox", partial_json["invocation_error"].lower())
        self.assertTrue(Path(partial_json["path"]).exists(), "Failed invoke must restore inbox message")
        self.assertEqual(list((self.home / "processing").glob("*.md")), [])

        # 12. Sender ownership / human approval gate + processing/ refusal + --no-reply stays in inbox/
        self.run_amail("config", "set", "subagent.agy_bin", str(mock_agy_ok))
        # Different caller without --approved must be refused (Invariant 3)
        unapproved = self.run_amail(
            "invoke",
            partial_json["id"],
            "--from",
            "cli.codex/my-repo",
            expect_ok=False,
        )
        self.assertEqual(unapproved.returncode, 1)
        self.assertIn("does not match message sender", unapproved.stderr)

        # --no-reply with matching sender leaves the message cleanly in inbox/ (NOT stranded in processing/!)
        noreply = json.loads(
            self.run_amail(
                "invoke",
                partial_json["id"],
                "--from",
                "cli.claude/my-repo",
                "--no-reply",
                "--json",
            ).stdout
        )
        self.assertEqual(noreply["status"], "SUCCESS")
        self.assertIsNone(noreply["reply"])
        self.assertIsNone(noreply["archived"])
        self.assertTrue(Path(partial_json["path"]).exists(), "--no-reply must keep message in inbox/")
        self.assertEqual(list((self.home / "processing").glob("*.md")), [])

        # Message already claimed into processing/ must be refused by `invoke`
        self.run_amail("move", partial_json["id"], "processing")
        in_proc = self.run_amail("invoke", partial_json["id"], "--approved", expect_ok=False)
        self.assertEqual(in_proc.returncode, 1)
        self.assertIn("inbox/", in_proc.stderr)

        # Fresh message invoked by another caller WITH explicit --approved succeeds
        other_msg = json.loads(
            self.run_amail(
                "send",
                "--from",
                "cli.claude/my-repo",
                "--to",
                "antigravity/my-repo",
                "--thread-name",
                "approved-invoke",
                "--subject",
                "Human approved invoke",
                "--body",
                "Approved after Workflow 2.",
                "--json",
            ).stdout
        )
        approved_res = json.loads(
            self.run_amail(
                "invoke",
                other_msg["id"],
                "--from",
                "cli.codex/my-repo",
                "--approved",
                "--json",
            ).stdout
        )
        self.assertEqual(approved_res["status"], "SUCCESS")
        self.assertIsNotNone(approved_res["reply"])


    def _load_amail_module(self):
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("amail_under_test_subagent", str(AMAIL_BIN))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def test_a_dead_worker_check_leaves_a_record_it_cannot_reread(self) -> None:
        """On Windows the record can be unreadable while the worker replaces it with its final status;
        the check must not mark the run failed from its stale copy."""
        from unittest import mock

        mod = self._load_amail_module()
        home = Path(self.home)
        stale = {"target_id": "amail_x", "status": "running", "worker_pid": 999999,
                 "started_ts": 0, "hard_timeout": 1}
        with mock.patch.object(mod, "_pid_alive", return_value=False), \
                mock.patch.object(mod, "_load_invocation_job", return_value=None), \
                mock.patch.object(mod, "_finish_invocation_job") as finish, \
                mock.patch.object(mod, "_restore_claimed_message") as restore:
            self.assertIs(mod._refresh_invocation_job(home, dict(stale))["status"], "running")
        finish.assert_not_called()
        restore.assert_not_called()

    def test_subagent_timeout_kills_runner_process_tree(self) -> None:
        """A timeout must kill the launcher's children too (npm launchers / .cmd shims)."""
        import time

        amail_mod = self._load_amail_module()
        marker = Path(self._tmpdir.name) / "grandchild_survived.txt"
        grandchild = Path(self._tmpdir.name) / "grandchild.py"
        grandchild.write_text(
            "import sys, time\n"
            "from pathlib import Path\n"
            "time.sleep(4)\n"
            f"Path({str(marker)!r}).write_text('alive', encoding='utf-8')\n",
            encoding="utf-8",
        )
        launcher = Path(self._tmpdir.name) / "launcher.py"
        launcher.write_text(
            "import subprocess, sys, time\n"
            "sys.stdin.read()\n"
            f"subprocess.Popen([sys.executable, {str(grandchild)!r}])\n"
            "time.sleep(60)\n",
            encoding="utf-8",
        )
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            amail_mod._run_subagent_process(
                [sys.executable, str(launcher)],
                cwd=None,
                env=os.environ.copy(),
                input_bytes=b"brief",
                timeout=1,
            )
        self.assertLess(time.monotonic() - started, 30, "timeout must not block on orphaned pipes")
        time.sleep(6)
        self.assertFalse(marker.exists(), "grandchild of the runner survived the timeout kill")

    @unittest.skipIf(os.name == "nt", "POSIX signal delivery")
    def test_sigterm_to_amail_stops_runner_process_tree(self) -> None:
        """SIGTERM/SIGHUP to a-mail (e.g. an MCP host stopping `amail mcp`) must not orphan the runner."""
        import signal
        import time

        marker = Path(self._tmpdir.name) / "sigterm_grandchild_survived.txt"
        ready = Path(self._tmpdir.name) / "sigterm_ready.txt"
        grandchild = Path(self._tmpdir.name) / "sig_grandchild.py"
        grandchild.write_text(
            "import time\n"
            "from pathlib import Path\n"
            "time.sleep(4)\n"
            f"Path({str(marker)!r}).write_text('alive', encoding='utf-8')\n",
            encoding="utf-8",
        )
        launcher = Path(self._tmpdir.name) / "sig_launcher.py"
        launcher.write_text(
            "import subprocess, sys, time\n"
            "from pathlib import Path\n"
            "sys.stdin.read()\n"
            f"subprocess.Popen([sys.executable, {str(grandchild)!r}])\n"
            f"Path({str(ready)!r}).write_text('1', encoding='utf-8')\n"
            "time.sleep(60)\n",
            encoding="utf-8",
        )
        driver = Path(self._tmpdir.name) / "sig_driver.py"
        driver.write_text(
            "import importlib.machinery, importlib.util, sys\n"
            f"loader = importlib.machinery.SourceFileLoader('amail_sig', {str(AMAIL_BIN)!r})\n"
            "spec = importlib.util.spec_from_loader(loader.name, loader)\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "loader.exec_module(mod)\n"
            "try:\n"
            f"    mod._run_subagent_process([sys.executable, {str(launcher)!r}], cwd=None, env=None, input_bytes=b'x', timeout=60)\n"
            "except mod._SubagentTerminated as exc:\n"
            "    sys.exit(128 + exc.signum)\n",
            encoding="utf-8",
        )
        proc = subprocess.Popen([sys.executable, str(driver)])
        deadline = time.monotonic() + 20
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(ready.exists(), "runner never started")
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=20), 128 + signal.SIGTERM)
        time.sleep(6)
        self.assertFalse(marker.exists(), "runner's child survived SIGTERM to a-mail")

    def test_subagent_model_id_cannot_start_with_dash(self) -> None:
        self.run_amail("init")
        bad = self.run_amail(
            "config", "set", "subagent.claude_model", "--", "--dangerously-skip-permissions", expect_ok=False
        )
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("must not start with '-'", bad.stderr)
        self.run_amail("config", "set", "subagent.claude_model", "claude-opus-4-6")
        amail_mod = self._load_amail_module()
        with self.assertRaises(amail_mod.AmailError):
            amail_mod._validate_subagent_model("-x")
        self.assertEqual(amail_mod._validate_subagent_model("gpt-5.1-codex"), "gpt-5.1-codex")

    def test_codex_skips_git_repo_check_only_when_read_only(self) -> None:
        amail_mod = self._load_amail_module()
        ro = amail_mod._build_subagent_command("codex", "codex", timeout=60, read_only=True, effective_model=None)
        rw = amail_mod._build_subagent_command("codex", "codex", timeout=60, read_only=False, effective_model=None)
        self.assertEqual(ro, ["codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--json", "-"])
        self.assertEqual(rw, ["codex", "exec", "--sandbox", "workspace-write", "--json", "-"])

    def test_agy_stream_json_parsing_matches_real_cli_output(self) -> None:
        """Lines captured from agy 1.5.23 (`--output-format stream-json`) on a real run."""
        amail_mod = self._load_amail_module()
        ok_stream = "\n".join([
            '{"event":"init","conversation_id":"c1","init":{"cwd":"/tmp/probes","tools":["view_file"],"permission_mode":"request-review"}}',
            '{"event":"step_update","step_update":{"conversation_id":"c1","step_index":0,"state":"DONE","step_type":"user_input"}}',
            '{"event":"step_update","step_update":{"conversation_id":"c1","step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"PINEAPPLE"}}',
            '{"event":"step_update","step_update":{"conversation_id":"c1","step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"\\n","duration_seconds":2.704916,"usage":{"input_tokens":4783,"output_tokens":23,"thinking_tokens":20,"cache_read_tokens":8192,"total_tokens":4806}}}',
            '{"event":"result","result":{"conversation_id":"c1","status":"SUCCESS","response":"PINEAPPLE\\n","duration_seconds":2.949775,"num_turns":1,"usage":{"input_tokens":4783,"output_tokens":23,"thinking_tokens":20,"cache_read_tokens":8192,"total_tokens":4806}}}',
        ])
        parsed = amail_mod._parse_agy_stream_output(ok_stream)
        self.assertEqual(parsed["status"], "SUCCESS")
        self.assertEqual(parsed["response"], "PINEAPPLE\n")
        self.assertEqual(parsed["conversation_id"], "c1")
        self.assertEqual(parsed["num_turns"], 1)
        self.assertEqual(parsed["usage"]["cached_tokens"], 8192)
        self.assertEqual(parsed["usage"]["reasoning_tokens"], 20)
        self.assertEqual(parsed["usage"]["total_tokens"], 4806)

        err_stream = (
            '{"event":"result","result":{"conversation_id":"c2","status":"ERROR","response":"",'
            '"error":"stream input message is missing the \\"event\\" field","duration_seconds":0,'
            '"num_turns":0,"finished_reason":"error"}}'
        )
        err = amail_mod._parse_agy_stream_output(err_stream)
        self.assertEqual(err["status"], "ERROR")
        self.assertIn("missing the", err["error"])

        # A stream with no result event is an error, never an implicit success.
        with self.assertRaises(amail_mod.AmailError):
            amail_mod._parse_agy_stream_output('{"event":"init","init":{}}')

        # The brief goes over stdin as one NDJSON user turn, newlines escaped.
        payload = amail_mod._build_subagent_stdin("antigravity", "line one\nline two & ^ %PATH%")
        lines = payload.decode("utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(
            json.loads(lines[0]),
            {"event": "user", "message": {"role": "user", "content": "line one\nline two & ^ %PATH%"}},
        )

    def test_claude_json_parsing_matches_real_cli_output(self) -> None:
        """Fields from a real `claude -p --output-format json` run (Claude Code 2.1.335)."""
        amail_mod = self._load_amail_module()
        parsed = amail_mod._parse_claude_json_output(json.dumps({
            "type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
            "result": "PINEAPPLE", "stop_reason": "end_turn", "permission_denials": [],
            "total_cost_usd": 0.411604,
            "usage": {
                "input_tokens": 2, "cache_creation_input_tokens": 51242, "cache_read_input_tokens": 0,
                "output_tokens": 83, "output_tokens_details": {"thinking_tokens": 73},
            },
        }))
        self.assertEqual(parsed["status"], "SUCCESS")
        self.assertEqual(parsed["response"], "PINEAPPLE")
        self.assertEqual(parsed["cost"], "$0.4116")
        self.assertEqual(parsed["usage"]["reasoning_tokens"], 73)
        self.assertEqual(parsed["usage"]["cached_tokens"], 0)
        self.assertEqual(parsed["usage"]["cache_write_tokens"], 51242)
        self.assertEqual(parsed["usage"]["total_tokens"], 2 + 51242 + 0 + 83)
        # The Coda's parts add up to its total: cache writes get their own item.
        usage = parsed["usage"]
        coda, total = amail_mod.render_coda(
            sender="cli.claude/x",
            timestamp="2026-12-03T00:00:00Z",
            model="m",
            tokens_in=usage["input_tokens"],
            tokens_out=usage["output_tokens"],
            tokens_cached=usage["cached_tokens"],
            tokens_reasoning=usage["reasoning_tokens"],
            tokens_total=usage["total_tokens"],
            tokens_cache_write=usage["cache_write_tokens"],
        )
        self.assertEqual(total, 51327)
        self.assertIn(
            "input `2` · output `83` · cached `0` · cache writes `51,242` · reasoning `73` · total `51,327`",
            coda,
        )
        # A plain send's Coda is unchanged when no cache writes are given.
        plain, _ = amail_mod.render_coda(sender="cli.claude/x", timestamp="t", tokens_in="1", tokens_out="2")
        self.assertNotIn("cache writes", plain)

    def test_invoke_approved_has_no_force_alias(self) -> None:
        self.run_amail("init")
        res = self.run_amail("invoke", "nothing", "--force", expect_ok=False)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("unrecognized arguments: --force", res.stderr)

    def test_invoke_keeps_response_when_reply_post_fails(self) -> None:
        from unittest import mock

        self.run_amail("init")
        self.run_amail("config", "set", "subagent.enabled", "true")
        self.run_amail("config", "set", "subagent.allow_antigravity", "true")
        mock_agy = self._write_mock_cli(
            "agy_post_fail",
            AGY_MOCK_PRELUDE
            + """
brief = read_brief()
emit({"status": "SUCCESS", "response": "Valuable findings." if "Inspect something." in brief else "No task."})
""",
        )
        self.run_amail("config", "set", "subagent.agy_bin", str(mock_agy))
        sent = json.loads(
            self.run_amail(
                "send",
                "--from",
                "cli.claude/my-repo",
                "--to",
                "antigravity/my-repo",
                "--subject",
                "Post failure",
                "--body",
                "Inspect something.",
                "--json",
            ).stdout
        )
        amail_mod = self._load_amail_module()
        with mock.patch.dict(os.environ, {"AMAIL_HOME": str(self.home)}):
            with mock.patch.object(
                amail_mod, "_send_core", side_effect=amail_mod.AmailError("simulated reply failure")
            ):
                result = amail_mod._invoke_core(self.home, sent["id"], caller="cli.claude/my-repo")
        self.assertEqual(result["response"], "Valuable findings.")
        self.assertIsNone(result["reply"])
        self.assertIn("simulated reply failure", result["post_error"])
        # The original is returned to inbox/, not stranded in processing/.
        self.assertTrue(Path(sent["path"]).exists())
        self.assertEqual(list((self.home / "processing").rglob("*.md")), [])


    # --- Background invocation, job records, and request IDs -------------------------------

    def _enable_agy_mock(self, name: str, body: str) -> None:
        self.run_amail("init")
        self.run_amail("config", "set", "subagent.enabled", "true")
        self.run_amail("config", "set", "subagent.allow_antigravity", "true")
        mock_agy = self._write_mock_cli(name, AGY_MOCK_PRELUDE + body)
        self.run_amail("config", "set", "subagent.agy_bin", str(mock_agy))

    def _send_to_agy(self, subject: str, *extra: str) -> dict:
        return json.loads(
            self.run_amail(
                "send",
                "--from",
                "cli.claude/my-repo",
                "--to",
                "antigravity/my-repo",
                "--subject",
                subject,
                "--body",
                "Inspect something.",
                *extra,
                "--json",
            ).stdout
        )

    def _wait_for(self, predicate, timeout: float = 30.0) -> bool:
        import time

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.1)
        return bool(predicate())

    def test_background_invoke_round_trip_and_wait(self) -> None:
        self._enable_agy_mock(
            "agy_bg",
            """
brief = read_brief()
emit({"status": "SUCCESS", "response": "Background findings." if "Inspect something." in brief else "No task."})
""",
        )
        sent = self._send_to_agy("Background review", "--invoke", "--background")
        inv = sent["invocation"]
        self.assertTrue(inv["background"])
        self.assertEqual(inv["mode"], "background")
        self.assertIn(inv["status"], ("running", "succeeded"))
        self.assertIn("amail wait", inv["next"])

        woke = json.loads(self.run_amail("wait", sent["id"], "--timeout", "60", "--interval", "0.2", "--json").stdout)
        self.assertEqual(woke["event"], "replied")
        self.assertEqual(woke["reply"]["from"], "cli.antigravity/my-repo")

        # The reply lands before the worker records its final status, so poll briefly.
        deadline = time.monotonic() + 10
        status = json.loads(self.run_amail("invocation", sent["id"], "--json").stdout)
        while status["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.1)
            status = json.loads(self.run_amail("invocation", sent["id"], "--json").stdout)
        self.assertEqual(status["status"], "succeeded")
        self.assertEqual(status["reply_id"], woke["reply"]["id"])
        self.assertEqual(status["result"]["response"], "Background findings.")
        record = json.loads(Path(status["job_path"]).read_text(encoding="utf-8"))
        self.assertNotIn("prompt", record, "the brief must not linger in the job record after the run")
        self.assertEqual(list((self.home / "inbox" / "antigravity").glob("*.md")), [])
        self.assertEqual(list((self.home / "processing").rglob("*.md")), [])

    def test_background_invoke_failure_returns_message_and_wakes_waiter(self) -> None:
        self._enable_agy_mock(
            "agy_bg_fail",
            """
read_brief()
print("kaput", file=sys.stderr)
sys.exit(1)
""",
        )
        sent = self._send_to_agy("Background failure", "--invoke", "--background")
        woke = self.run_amail(
            "wait", sent["id"], "--timeout", "60", "--interval", "0.2", "--json", expect_ok=False
        )
        self.assertEqual(woke.returncode, 7, woke.stderr)
        hit = json.loads(woke.stdout)
        self.assertEqual(hit["event"], "invocation_failed")
        self.assertEqual(hit["status"], "failed")
        self.assertIn("kaput", hit["error"])
        self.assertTrue(Path(sent["path"]).exists(), "a failed background run must return the message to inbox/")
        # Once the message is picked up again, the failed run no longer wakes the waiter.
        self.run_amail("move", sent["id"], "processing")
        quiet = self.run_amail("wait", sent["id"], "--timeout", "0", "--json", expect_ok=False)
        self.assertEqual(quiet.returncode, 5)
        self.assertEqual(json.loads(quiet.stdout)["invocation"]["status"], "failed")

    def test_background_invoke_can_be_stopped(self) -> None:
        ready = Path(self._tmpdir.name) / "bg_ready.txt"
        self._enable_agy_mock(
            "agy_bg_slow",
            """
import time
from pathlib import Path
read_brief()
Path(READY).write_text("1", encoding="utf-8")
time.sleep(120)
emit({"status": "SUCCESS", "response": "too late"})
""".replace("READY", repr(str(ready))),
        )
        sent = self._send_to_agy("Background stop")
        started = json.loads(
            self.run_amail("invoke", sent["id"], "--from", "cli.claude/my-repo", "--background", "--json").stdout
        )
        self.assertEqual(started["status"], "running")
        self.assertTrue(self._wait_for(ready.exists), "background runner never started")
        job_path = Path(started["job_path"])
        self.assertTrue(
            self._wait_for(lambda: json.loads(job_path.read_text(encoding="utf-8")).get("runner_pid")),
            "runner PID was not recorded",
        )
        runner_pid = json.loads(job_path.read_text(encoding="utf-8"))["runner_pid"]

        # The message is claimed while it runs, so a second invoke cannot double-handle it.
        again = self.run_amail("invoke", sent["id"], "--from", "cli.claude/my-repo", expect_ok=False)
        self.assertEqual(again.returncode, 1)

        stopped = json.loads(self.run_amail("invocation", sent["id"], "--stop", "--json").stdout)
        self.assertEqual(stopped["status"], "stopped")
        self.assertTrue(Path(sent["path"]).exists(), "a stopped run must return the message to inbox/")
        woke = self.run_amail("wait", sent["id"], "--timeout", "0", "--json", expect_ok=False)
        self.assertEqual(woke.returncode, 7)
        self.assertEqual(json.loads(woke.stdout)["status"], "stopped")
        if os.name != "nt":
            amail_mod = self._load_amail_module()
            self.assertTrue(
                self._wait_for(lambda: not amail_mod._pid_alive(runner_pid), timeout=10),
                "the runner kept running after stop",
            )
        not_running = self.run_amail("invocation", sent["id"], "--stop", expect_ok=False)
        self.assertEqual(not_running.returncode, 1)
        self.assertIn("not running", not_running.stderr)

    def test_dead_background_worker_is_detected_and_message_restored(self) -> None:
        import time

        self._enable_agy_mock("agy_unused", 'emit({"status": "SUCCESS", "response": "unused"})\n')
        sent = self._send_to_agy("Crashed worker")
        moved = json.loads(self.run_amail("move", sent["id"], "processing", "--json").stdout)
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        job = {
            "version": 1,
            "target_id": sent["id"],
            "status": "running",
            "mode": "background",
            "worker_pid": gone.pid,
            "started_at": "2026-01-01T00:00:00+00:00",
            "started_ts": time.time(),
            "hard_timeout": 600,
            "harness": "antigravity",
            "runner": "agy",
            "source_path": sent["path"],
            "claimed_path": moved["path"],
            "no_reply": False,
            "prompt": "brief text",
        }
        job_path = self.home / "state" / "invocations" / f"{sent['id']}.json"
        job_path.parent.mkdir(parents=True, exist_ok=True)
        job_path.write_text(json.dumps(job), encoding="utf-8")

        view = json.loads(self.run_amail("invocation", sent["id"], "--json").stdout)
        self.assertEqual(view["status"], "failed")
        self.assertIn("exited before finishing", view["error"])
        self.assertTrue(Path(sent["path"]).exists())
        self.assertNotIn("prompt", json.loads(job_path.read_text(encoding="utf-8")))

        # A job whose worker is alive blocks a second run on the same message.
        live = dict(job, mode="foreground", worker_pid=os.getpid(), claimed_path=None, no_reply=True)
        job_path.write_text(json.dumps(live), encoding="utf-8")
        refused = self.run_amail("invoke", sent["id"], "--from", "cli.claude/my-repo", expect_ok=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("already running", refused.stderr)
        foreground_stop = self.run_amail("invocation", sent["id"], "--stop", expect_ok=False)
        self.assertEqual(foreground_stop.returncode, 1)
        self.assertIn("foreground run", foreground_stop.stderr)

        # A recorded PID that is alive but is not the a-mail worker (PID reuse) is never
        # signalled. Here it is this test process itself.
        job_path.write_text(json.dumps(dict(live, mode="background")), encoding="utf-8")
        reused = self.run_amail("invocation", sent["id"], "--stop", expect_ok=False)
        self.assertEqual(reused.returncode, 1)
        self.assertIn("was not signalled", reused.stderr)

    def test_send_request_id_is_idempotent(self) -> None:
        self.run_amail("init")
        base = [
            "send",
            "--from",
            "cli.claude/my-repo",
            "--to",
            "codex/my-repo",
            "--subject",
            "Once only",
            "--body",
            "Hello.",
        ]
        first = json.loads(self.run_amail(*base, "--request-id", "retry-1", "--json").stdout)
        second_proc = self.run_amail(*base, "--request-id", "retry-1")
        self.assertIn("not sent again", second_proc.stdout)
        second = json.loads(self.run_amail(*base, "--request-id", "retry-1", "--json").stdout)
        self.assertNotIn("deduplicated", first)
        self.assertTrue(second["deduplicated"])
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(second["path"], first["path"])
        self.assertEqual(len(list((self.home / "inbox" / "codex").glob("*.md"))), 1)
        fresh = json.loads(self.run_amail(*base, "--request-id", "retry-2", "--json").stdout)
        self.assertNotEqual(fresh["id"], first["id"])

        bad = self.run_amail(*base, "--request-id", "has space", expect_ok=False)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("Invalid request_id", bad.stderr)
        no_invoke = self.run_amail(*base, "--background", expect_ok=False)
        self.assertEqual(no_invoke.returncode, 1)
        self.assertIn("--background only applies with --invoke", no_invoke.stderr)
        self.assertEqual(len(list((self.home / "inbox" / "codex").glob("*.md"))), 2)

    def test_read_only_subagent_session_cannot_change_the_bus(self) -> None:
        # A read-only subagent inherits AMAIL_READ_ONLY=1, and so does any `amail` it starts (a shell
        # command, or the user's own `amail mcp`). Reads still work; every bus or config change is refused.
        self.run_amail("init")
        sent = json.loads(
            self.run_amail(
                "send", "--from", "cli.codex/ro", "--to", "claude/ro", "--subject", "Keep me",
                "--body", "Still here.", "--json",
            ).stdout
        )
        self.env["AMAIL_READ_ONLY"] = "1"
        try:
            listed = json.loads(self.run_amail("list", "claude", "--json").stdout)
            self.assertEqual([m["id"] for m in listed], [sent["id"]])
            self.assertIn("Still here.", self.run_amail("read", "--all", sent["id"]).stdout)
            self.run_amail("config", "get", "subagent.enabled")
            refused = [
                ("send", "--from", "cli.codex/ro", "--to", "claude/ro", "--subject", "X", "--body", "Y"),
                ("reply", sent["id"], "--from", "cli.claude/ro", "--body", "Y"),
                ("move", sent["id"], "archive"),
                ("close", sent["id"]),
                ("invoke", sent["id"], "--from", "cli.codex/ro"),
                ("invocation", sent["id"], "--stop"),
                ("config", "set", "subagent.enabled", "true"),
                ("aliases", "set", "ro-alias", "claude"),
                ("node", "set", "ro-node"),
            ]
            for argv in refused:
                proc = self.run_amail(*argv, expect_ok=False)
                self.assertEqual(proc.returncode, 1, f"{argv}: {proc.stderr}")
                self.assertIn("read-only a-mail subagent", proc.stderr, argv)
        finally:
            self.env.pop("AMAIL_READ_ONLY", None)
        self.assertTrue(Path(sent["path"]).exists())
        self.assertNotIn("ro-alias", self.run_amail("aliases").stdout)


    def test_scope_outside_git_claim_none_found_and_other_project_hint(self) -> None:
        # The CLI and the MCP server name a session in a folder outside git the same way: the folder's
        # own name, unless it is home, / or a temporary folder.
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("amail_scope_probe", str(AMAIL_BIN))
        spec = importlib.util.spec_from_loader("amail_scope_probe", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        folder = (Path(self._tmpdir.name) / "Test Folder").resolve()
        folder.mkdir()
        self.assertTrue(mod._is_temporary_dir(folder, {}))
        self.assertEqual(mod.detect_project_scope(start_dir=str(folder), env={})[0], None)
        real_check = mod._is_temporary_dir
        mod._is_temporary_dir = lambda path, environ: False
        try:
            named = mod.detect_project_scope(start_dir=str(folder), env={})
            before = os.getcwd()
            os.chdir(folder)
            try:
                own = mod.detect_project_scope(env={})
            finally:
                os.chdir(before)
        finally:
            mod._is_temporary_dir = real_check
        self.assertEqual(named[0], "test-folder")
        self.assertEqual(own[0], named[0])
        self.assertEqual(mod.detect_project_scope(start_dir=str(Path.home()), env={})[0], None)

        self.run_amail("init")
        # claim at an address that never minted says so, and names an endorsement minted nearby.
        minted = json.loads(
            self._as("cli.claude/test", "expect", "--for", "claude/other", "--words", "w", "--tickets", "1",
                     "--expires", "1h", "--json").stdout
        )
        eid = minted["id"]
        lone = self._as("cli.claude", "claim", "--json", expect_ok=False)
        self.assertEqual(lone.returncode, 6)
        hit = json.loads(lone.stdout)
        self.assertEqual(hit["event"], "none_found")
        self.assertTrue(hit["address"].startswith("cli.claude"))
        self.assertNotEqual(hit["address"], "cli.claude/test")
        self.assertEqual([n["id"] for n in hit["nearby"]], [eid])
        self.assertEqual(hit["nearby"][0]["minter"], "cli.claude/test")
        text = self._as("cli.claude", "claim", expect_ok=False)
        self.assertIn("minted no endorsement here", text.stderr)
        self.assertIn(eid, text.stderr)
        # Another harness's endorsement is not nearby.
        other = json.loads(self._as("cli.codex", "claim", "--json", expect_ok=False).stdout)
        self.assertEqual((other["event"], other["nearby"]), ("none_found", []))
        # A session whose endorsements have all ended still hears 'ended'.
        self._as("cli.claude/test", "expect", "--revoke", eid)
        ended = json.loads(self._as("cli.claude/test", "claim", eid, "--json", expect_ok=False).stdout)
        self.assertEqual(ended["event"], "revoked")
        # With no IDs, a session whose only endorsement was revoked hears 'ended', not 'none_found'.
        gone = self._as("cli.claude/test", "claim", "--json", expect_ok=False)
        self.assertEqual((gone.returncode, json.loads(gone.stdout)["event"]), (6, "ended"))

        # check names unread mail for another project of the same harness, which it hides.
        self._as("cli.codex/x", "send", "--to", "claude/izakaya", "--subject", "s", "--body", "b",
                 "--thread-name", "for-izakaya")
        self._as("cli.codex/x", "send", "--to", "claude/test", "--subject", "s", "--body", "b",
                 "--thread-name", "for-test")
        self._as("cli.codex/x", "send", "--to", "desktop.claude/izakaya", "--subject", "s", "--body", "b",
                 "--thread-name", "for-desktop")
        seen = json.loads(self._as("cli.claude/test", "check", "--json").stdout)
        self.assertEqual(seen["total_unread"], 1)
        hints = [h for h in seen["also_unread"] if h.get("kind") == "other_project"]
        self.assertEqual([(h["agent"], h["count"], h["threads"]) for h in hints], [("claude/izakaya", 1, ["for-izakaya"])])
        self.assertIn("claude/izakaya", self._as("cli.claude/test", "check").stdout)
        # An unscoped check sees every project, so it hints at none.
        self.assertEqual(
            [h for h in json.loads(self.run_amail("check", "claude", "--json").stdout)["also_unread"] if h.get("kind")], []
        )


    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "needs a POSIX permission bit that the user cannot override")
    def test_refused_bus_writes_name_the_sandbox_and_check_reads_anyway(self) -> None:
        # A sandboxed shell can read the bus and not write to it. check still lists the mail;
        # a command that must write fails with one error that names the sandbox.
        self.run_amail("init")
        sent = json.loads(self.run_amail(
            "send", "--from", "cli.codex/sb", "--to", "claude/sb", "--subject", "Still readable",
            "--body", "b", "--json",
        ).stdout)
        state = self.home / "state"
        mode = state.stat().st_mode
        state.chmod(0o555)
        try:
            checked = self.run_amail("check", "claude/sb", "--json")
            got = json.loads(checked.stdout)
            self.assertEqual([m["frontmatter"]["id"] for m in got["shown"]], [sent["id"]])
            self.assertIn("sandbox", got["read_only"]["reason"])
            self.assertIn("Note: this check could not write", self.run_amail("check", "claude/sb").stdout)
            # transport take writes state/ and needs no session, which claim would (CI has none on Linux).
            refused = self.run_amail("transport", "take", "--name", "sb", "--lookup", json.dumps(["true"]), "--json",
                                     expect_ok=False)
            self.assertEqual(refused.returncode, 3, refused.stderr)
            self.assertEqual(json.loads(refused.stdout)["error"], "sandbox")
            self.assertIn("A sandbox around this shell", refused.stderr)
        finally:
            state.chmod(mode)
        self.assertNotIn("read_only", json.loads(self.run_amail("check", "claude/sb", "--json").stdout))

    def test_requests_on_ended_endorsements_are_held_with_a_reason(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        one = self._endorse("--tickets", "1")["id"]
        # Two requests on a single ticket: the first is claimed, the second names a spent endorsement.
        self._spend("cli.claude/other", "--ticket", one, "--subject", "first", "--body", "b")
        self._spend("cli.claude/other", "--ticket", one, "--subject", "second", "--body", "b")
        first = json.loads(self._claim("--json").stdout)
        self.assertEqual(first["event"], "claimed")
        ended = self._claim("--json", expect_ok=False)
        self.assertEqual(ended.returncode, 6)
        body = json.loads(ended.stdout)
        self.assertEqual(body["event"], "ended")
        self.assertEqual([h["subject"] for h in body["held"]], ["second"])
        self.assertIn("has no tickets left", body["held"][0]["reason"])
        named = json.loads(self._claim(one, "--json", expect_ok=False).stdout)
        self.assertEqual((named["event"], [h["subject"] for h in named["held"]]), ("spent", ["second"]))
        rec = json.loads(self.run_amail("endorse", "--list", "--all", "--json").stdout)["endorsements"]
        self.assertEqual([(e["tickets_left"], len(e.get("claims") or [])) for e in rec if e["id"] == one], [(0, 1)])

        # A revoked endorsement's request is held too, and the claim is not 'none_found'.
        two = self._endorse("--tickets", "1")["id"]
        self._spend("cli.claude/other", "--ticket", two, "--subject", "after revoke", "--body", "b")
        self.run_amail("endorse", "--revoke", two)
        gone = json.loads(self._claim("--json", expect_ok=False).stdout)
        self.assertEqual(gone["event"], "ended")
        reasons = {h["subject"]: h["reason"] for h in gone["held"]}
        self.assertIn("was revoked", reasons["after revoke"])
        self.assertIn("has no tickets left", reasons["second"])

        # A request naming an id that is not on this bus.
        unknown = "end_20261204-000000_deadbeef"
        self.run_amail("receive", "--file", "-", "--via", "gateway:gpu-box", stdin_text=(
            "---\n"
            'id: "amail_unknown_ticket"\n'
            'from: "claude/other@gpu-box"\n'
            'to: "cli.claude/a-mail@mac"\n'
            f'ticket: "{unknown}"\n'
            'subject: "unknown ticket"\n'
            'created_at: "2026-12-04T10:00:00-08:00"\n'
            "---\n\nBody.\n"
        ))
        seen = json.loads(self._as("cli.claude/a-mail", "check", "--json").stdout)["shown"]
        status = {e["frontmatter"]["subject"]: e["ticket_status"] for e in seen}
        self.assertEqual(status["second"]["status"], "spent")
        self.assertEqual(status["after revoke"]["status"], "revoked")
        self.assertEqual(status["unknown ticket"]["status"], "unknown")
        self.assertIn("no endorsement with this id", status["unknown ticket"]["reason"])
        text = self._as("cli.claude/a-mail", "check").stdout
        self.assertIn("the endorsement has no tickets left; otherwise approve as usual", text)

    # list and read show a session its own mail: its own scope plus unscoped mail, as check does.

    def _seed_sessions_mail(self) -> dict:
        """Mail for two Claude sessions (web, api) and unscoped mail, in the inbox, outbox and archive."""
        self.run_amail("init")

        def send(name: str, sender: str, to: str) -> str:
            out = self.run_amail(
                "send", "--from", sender, "--to", to, "--subject", name, "--thread-name", name, "--body", "b", "--json"
            )
            return json.loads(out.stdout)["id"]

        ids = {
            "t-web": send("t-web", "codex", "claude/web"),
            "t-api": send("t-api", "codex", "claude/api"),
            "t-bare": send("t-bare", "codex", "claude"),
            "o-web": send("o-web", "cli.claude/web", "codex@remote"),
            "o-api": send("o-api", "cli.claude/api", "codex@remote"),
            "o-bare": send("o-bare", "claude", "codex@remote"),
            "a-web": send("a-web", "codex", "claude/web"),
            "a-api": send("a-api", "codex", "claude/api"),
        }
        for name in ("a-web", "a-api"):
            self.run_amail("move", ids[name], "archive", "--status", "completed")
        return ids

    def _listed(self, addr: str, *args: str) -> set:
        rows = json.loads(self._as(addr, "list", *args, "--json").stdout)
        return {r["subject"] for r in rows}

    def _no_caller_env(self) -> dict:
        prefixes = (
            "AMAIL_", "T3CODE_", "T3_CODE_", "CONDUCTOR_", "CURSOR_", "WINDSURF_", "CODEIUM_", "OPENCODE",
            "ANTIGRAVITY_", "AGY_", "CLAUDE", "CODEX_", "GEMINI_CLI",
        )
        env = {k: v for k, v in self.env.items() if not k.startswith(prefixes)}
        env["AMAIL_HOME"] = str(self.home)
        env["AMAIL_NO_PROC_DETECT"] = "1"
        return env

    def test_list_shows_a_scoped_session_its_own_scope_and_unscoped_mail(self) -> None:
        self._seed_sessions_mail()
        self.assertEqual(self._listed("cli.claude/web"), {"t-web", "t-bare"})
        self.assertEqual(self._listed("cli.claude/web", "--all"), {"t-web", "t-api", "t-bare"})
        # An explicit address lists that address's mail, as check does; a bare harness lists its whole inbox.
        self.assertEqual(self._listed("cli.claude/web", "claude/api"), {"t-api", "t-bare"})
        self.assertEqual(self._listed("cli.claude/web", "--agent", "claude/api"), {"t-api", "t-bare"})
        self.assertEqual(self._listed("cli.claude/web", "claude"), {"t-web", "t-api", "t-bare"})
        both = self._as("cli.claude/web", "list", "claude/api", "--all", expect_ok=False)
        self.assertEqual(both.returncode, 1)
        self.assertIn("--all", both.stderr)
        text = self._as("cli.claude/web", "list").stdout
        self.assertIn("t-web", text)
        self.assertNotIn("t-api", text)

    def test_list_outside_the_inbox_shows_mail_to_or_from_the_caller(self) -> None:
        self._seed_sessions_mail()
        self.assertEqual(self._listed("cli.claude/web", "--state", "outbox"), {"o-web", "o-bare"})
        self.assertEqual(self._listed("cli.claude/web", "--state", "archive"), {"a-web"})
        self.assertEqual(
            self._listed("cli.claude/web", "--state", "all"),
            {"t-web", "t-bare", "o-web", "o-bare", "a-web"},
        )
        self.assertEqual(
            self._listed("cli.claude/web", "--state", "outbox", "--all"), {"o-web", "o-api", "o-bare"}
        )

    def test_list_with_the_transport_lease_lists_the_whole_outbox(self) -> None:
        self._seed_sessions_mail()
        token = json.loads(self.run_amail("transport", "take", "--name", "ssh", "--json").stdout)["token"]
        rows = json.loads(
            self.run_amail("list", "--state", "outbox", "--lease", token, "--json").stdout
        )
        self.assertEqual({r["subject"] for r in rows}, {"o-web", "o-api", "o-bare"})
        # The same holds for a transport running inside a scoped session's environment.
        rows = json.loads(self._as("cli.claude/web", "list", "--state", "outbox", "--lease", token, "--json").stdout)
        self.assertEqual({r["subject"] for r in rows}, {"o-web", "o-api", "o-bare"})

    def test_read_opens_only_the_callers_own_mail_without_an_opt_in(self) -> None:
        ids = self._seed_sessions_mail()
        refused = self._as("cli.claude/web", "read", ids["t-api"], expect_ok=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("is not to or from cli.claude/web", refused.stderr)
        self.assertIn("--all", refused.stderr)
        self.assertEqual(refused.stdout, "")
        # By thread_name too, and for another session's sent mail.
        self.assertEqual(self._as("cli.claude/web", "read", "t-api", expect_ok=False).returncode, 1)
        self.assertEqual(self._as("cli.claude/web", "read", ids["o-api"], expect_ok=False).returncode, 1)
        self.assertEqual(self._as("cli.claude/web", "read", ids["a-api"], expect_ok=False).returncode, 1)

        opened = json.loads(self._as("cli.claude/web", "read", ids["t-api"], "--all", "--json").stdout)
        self.assertEqual(opened["frontmatter"]["to"], "claude/api")
        as_api = json.loads(
            self._as("cli.claude/web", "read", ids["t-api"], "--agent", "claude/api", "--json").stdout
        )
        self.assertEqual(as_api["frontmatter"]["id"], ids["t-api"])

        for own in ("t-web", "t-bare", "o-web", "o-bare", "a-web"):
            got = json.loads(self._as("cli.claude/web", "read", ids[own], "--json").stdout)
            self.assertEqual(got["frontmatter"]["subject"], own)
        self.assertIn("t-bare", self._as("cli.claude/web", "read", "t-bare").stdout)
        # A message that does not exist is still reported as missing.
        self.assertIn("Message not found", self._as("cli.claude/web", "read", "nope", expect_ok=False).stderr)

    def test_list_and_read_refuse_when_the_caller_cannot_be_determined(self) -> None:
        ids = self._seed_sessions_mail()
        saved = self.env
        self.env = self._no_caller_env()
        try:
            for args in (("list",), ("list", "--state", "outbox"), ("read", ids["t-bare"])):
                out = self.run_amail(*args, expect_ok=False)
                self.assertEqual(out.returncode, 1, args)
                for named in ("--agent", "AMAIL_AGENT", "--all"):
                    self.assertIn(named, out.stderr, args)
                self.assertEqual(out.stdout, "", args)
            self.assertEqual(
                {r["subject"] for r in json.loads(self.run_amail("list", "--all", "--json").stdout)},
                {"t-web", "t-api", "t-bare"},
            )
            self.assertEqual(
                {r["subject"] for r in json.loads(self.run_amail("list", "--agent", "claude/web", "--json").stdout)},
                {"t-web", "t-bare"},
            )
            self.assertIn("t-bare", self.run_amail("read", ids["t-bare"], "--all").stdout)
            # A lease covers only the outbox, so any other state still needs a caller.
            token = json.loads(self.run_amail("transport", "take", "--name", "ssh", "--json").stdout)["token"]
            for state in ("inbox", "archive"):
                out = self.run_amail("list", "--state", state, "--lease", token, expect_ok=False)
                self.assertEqual(out.returncode, 1, state)
                self.assertIn("--agent", out.stderr, state)
        finally:
            self.env = saved

    def test_list_with_the_lease_keeps_the_caller_scope_outside_the_outbox(self) -> None:
        self._seed_sessions_mail()
        token = json.loads(self.run_amail("transport", "take", "--name", "ssh", "--json").stdout)["token"]
        self.assertEqual(self._listed("cli.claude/web", "--lease", token), {"t-web", "t-bare"})
        self.assertEqual(self._listed("cli.claude/web", "--state", "archive", "--lease", token), {"a-web"})
        self.assertEqual(
            self._listed("cli.claude/web", "--state", "all", "--lease", token),
            {"t-web", "t-bare", "o-web", "o-bare", "a-web"},
        )

    def _receive_remote(self, msg_id: str, sender: str, to: str, subject: str) -> None:
        self.run_amail("receive", "--file", "-", "--via", "gateway:gpu-box", stdin_text=(
            "---\n"
            f'id: "{msg_id}"\n'
            f'from: "{sender}"\n'
            f'to: "{to}"\n'
            f'subject: "{subject}"\n'
            f'thread_name: "{subject}"\n'
            'created_at: "2026-12-07T10:00:00-08:00"\n'
            "---\n\nBody.\n"
        ))

    def test_node_matching_ignores_case_and_surrounding_spaces(self) -> None:
        mod = self._load_amail_module()
        self.assertTrue(mod.node_matches("claude@gpu-box", "GPU-BOX ", "mac"))
        self.assertTrue(mod.node_matches("claude", None, "MAC"))
        self.assertTrue(mod.node_matches("claude@mac", "Mac", " mac"))
        self.assertFalse(mod.node_matches("claude@gpu-box", None, "MAC"))

    def test_list_and_read_hide_mail_on_another_node_unless_the_address_names_it(self) -> None:
        self.env["AMAIL_NODE"] = "mac"
        self.run_amail("init")
        sent = json.loads(self._as(
            "cli.codex/api", "send", "--to", "claude@gpu-box", "--broadcast", "--subject", "away",
            "--thread-name", "away", "--body", "b", "--json",
        ).stdout)
        self._receive_remote("amail_from_gpu_box", "claude@gpu-box", "codex/api@mac", "inbound")
        self._receive_remote("amail_scoped_gpu_box", "claude/web@gpu-box", "codex/api@mac", "inbound-scoped")

        # Mail to claude@gpu-box, or from a claude session on gpu-box, is not this node's claude's.
        for state in ("outbox", "all"):
            self.assertEqual(self._listed("cli.claude/web", "--state", state), set(), state)
        for ident in (sent["id"], "amail_from_gpu_box", "amail_scoped_gpu_box"):
            refused = self._as("cli.claude/web", "read", ident, expect_ok=False)
            self.assertEqual(refused.returncode, 1, ident)
            self.assertIn("is not to or from cli.claude/web", refused.stderr, ident)
        # The local sender keeps its outbox mail, and the local recipient its inbound mail.
        self.assertEqual(self._listed("cli.codex/api", "--state", "outbox"), {"away"})
        self.assertEqual(self._listed("cli.codex/api"), {"inbound", "inbound-scoped"})
        for ident in (sent["id"], "amail_from_gpu_box"):
            got = json.loads(self._as("cli.codex/api", "read", ident, "--json").stdout)
            self.assertEqual(got["frontmatter"]["id"], ident)
        self.assertEqual(got["frontmatter"]["to"], "codex/api@mac")
        # check is unchanged: the recipient on this node sees both.
        shown = json.loads(self._as("cli.codex/api", "check", "--json").stdout)["shown"]
        self.assertEqual({e["frontmatter"]["subject"] for e in shown}, {"inbound", "inbound-scoped"})
        # Once archived, the remote sender's mail stays hidden from local claude sessions.
        self.run_amail("move", "amail_from_gpu_box", "archive", "--status", "completed")
        self.assertEqual(self._listed("cli.claude/web", "--state", "archive"), set())
        self.assertEqual(self._listed("cli.codex/api", "--state", "archive"), {"inbound"})
        # An address naming the node shows that node's mail; naming this node is the same as naming none.
        self.assertEqual(self._listed("cli.claude/web", "--agent", "claude@gpu-box", "--state", "all"), {"away", "inbound"})
        self.assertEqual(
            self._listed("cli.claude/web", "--agent", "claude/web@gpu-box", "--state", "all"), {"away", "inbound"}
        )
        opened = json.loads(self._as("cli.claude/web", "read", sent["id"], "--agent", "claude@gpu-box", "--json").stdout)
        self.assertEqual(opened["frontmatter"]["to"], "claude@gpu-box")
        self.assertEqual(self._listed("cli.codex/api", "--agent", "cli.codex/api@mac", "--state", "outbox"), {"away"})
        self.assertEqual(self._listed("cli.codex/api", "--agent", "cli.codex/api@gpu-box", "--state", "all"), set())

    def test_list_and_read_refuse_the_admin_address_given_as_agent(self) -> None:
        ids = self._seed_sessions_mail()
        for args in (("list", "--agent", "admin"), ("list", "admin"), ("read", ids["t-bare"], "--agent", "admin"),
                     ("list", "--agent", "cli.admin/x")):
            out = self._as("cli.claude/web", *args, expect_ok=False)
            self.assertEqual(out.returncode, 1, args)
            self.assertIn("bus administrator", out.stderr, args)
            self.assertEqual(out.stdout, "", args)

    def test_list_state_all_applies_the_inbox_rule_to_inbox_rows(self) -> None:
        self.run_amail("init")
        ids = {}
        for name, sender, to in (
            ("from-bare", "claude", "claude/api"),
            ("sent-local", "cli.claude/web", "codex/web"),
            ("own", "codex", "claude/web"),
        ):
            out = self.run_amail(
                "send", "--from", sender, "--to", to, "--subject", name, "--thread-name", name, "--body", "b", "--json"
            )
            ids[name] = json.loads(out.stdout)["id"]
        # Unscoped mail from bare `claude` to claude/api is api's inbox mail, in --state all as in the inbox.
        self.assertEqual(self._listed("cli.claude/web"), {"own"})
        self.assertEqual(self._listed("cli.claude/web", "--state", "all"), {"own"})
        self.assertIn("from-bare", self._listed("cli.claude/api", "--state", "all"))
        # --state all is the four states together. Mail the caller sent to another harness's inbox is not
        # the caller's inbox mail, so it appears once the recipient moves it; read opens it meanwhile.
        got = json.loads(self._as("cli.claude/web", "read", ids["sent-local"], "--json").stdout)
        self.assertEqual(got["frontmatter"]["subject"], "sent-local")
        self.run_amail("move", ids["sent-local"], "processing")
        self.assertEqual(self._listed("cli.claude/web", "--state", "all"), {"own", "sent-local"})

    def test_list_and_read_cover_the_processing_state(self) -> None:
        ids = self._seed_sessions_mail()
        self.run_amail("move", ids["t-web"], "processing")
        self.run_amail("move", ids["t-api"], "processing")
        self.assertEqual(self._listed("cli.claude/web", "--state", "processing"), {"t-web"})
        self.assertEqual(self._listed("cli.claude/api", "--state", "processing"), {"t-api"})
        got = json.loads(self._as("cli.claude/web", "read", ids["t-web"], "--json").stdout)
        self.assertEqual(got["state"], "processing")
        self.assertEqual(self._as("cli.claude/web", "read", ids["t-api"], expect_ok=False).returncode, 1)

    def test_read_resolves_a_thread_name_among_the_callers_own_mail(self) -> None:
        self.run_amail("init")
        sent = {}
        for to in ("claude/web", "claude/api"):
            out = self.run_amail(
                "send", "--from", "codex", "--to", to, "--subject", to, "--thread-name", "dup", "--body", "b", "--json"
            )
            sent[to] = json.loads(out.stdout)
        for addr, to in (("cli.claude/web", "claude/web"), ("cli.claude/api", "claude/api")):
            got = json.loads(self._as(addr, "read", "dup", "--json").stdout)
            self.assertEqual(got["frontmatter"]["to"], to)
        ambiguous = self._as("cli.claude/web", "read", "dup", "--all", expect_ok=False)
        self.assertIn("Ambiguous thread_name", ambiguous.stderr)
        # By filename and by stem too: the caller's own opens, another session's is refused.
        own = Path(sent["claude/web"]["path"])
        other = Path(sent["claude/api"]["path"])
        for ident in (own.name, own.stem):
            self.assertEqual(json.loads(self._as("cli.claude/web", "read", ident, "--json").stdout)["path"], str(own))
        for ident in (other.name, other.stem):
            self.assertIn("is not to or from", self._as("cli.claude/web", "read", ident, expect_ok=False).stderr)

    def test_list_and_read_keep_ui_isolation(self) -> None:
        self.run_amail("init")
        for name, to in (("t3-only", "t3.claude/web"), ("cli-only", "cli.claude/web"), ("any-ui", "claude/web")):
            self.run_amail("send", "--from", "codex", "--to", to, "--subject", name, "--thread-name", name, "--body", "b")
        self.assertEqual(self._listed("cli.claude/web"), {"cli-only", "any-ui"})
        self.assertEqual(self._listed("t3.claude/web"), {"t3-only", "any-ui"})
        self.assertEqual(self._as("cli.claude/web", "read", "t3-only", expect_ok=False).returncode, 1)
        self.run_amail("config", "set", "routing.receive_unqualified_ui", "false")
        self.assertEqual(self._listed("cli.claude/web"), {"cli-only"})
        self.assertEqual(self._listed("cli.claude/web", "--state", "all"), {"cli-only"})
        self.assertEqual(self._as("cli.claude/web", "read", "any-ui", expect_ok=False).returncode, 1)
        self.assertIn("cli-only", self._as("cli.claude/web", "read", "cli-only").stdout)

    def test_list_and_read_take_a_bare_scope_and_refuse_empty_or_conflicting_addresses(self) -> None:
        ids = self._seed_sessions_mail()
        # A bare /<scope> names the caller's harness in that scope, with or without surrounding spaces.
        for given in ("/api", " /api", "/api "):
            self.assertEqual(self._listed("cli.claude/web", given), {"t-api", "t-bare"}, given)
            self.assertEqual(self._listed("cli.claude/web", "--agent", given), {"t-api", "t-bare"}, given)
            opened = json.loads(self._as("cli.claude/web", "read", ids["t-api"], "--agent", given, "--json").stdout)
            self.assertEqual(opened["frontmatter"]["id"], ids["t-api"])
        # The same address twice is one address; two different ones are refused.
        self.assertEqual(self._listed("cli.claude/web", "claude/api", "--agent", "claude/api"), {"t-api", "t-bare"})
        both = self._as("cli.claude/web", "list", "claude/api", "--agent", "claude/web", expect_ok=False)
        self.assertEqual(both.returncode, 1)
        self.assertIn("Two addresses", both.stderr)
        # An empty address is an error, not a missing one.
        for args in (("list", "--agent", ""), ("list", "--agent", "", "--all"), ("list", "  "),
                     ("read", ids["t-bare"], "--agent", ""), ("read", ids["t-bare"], "--agent", " ", "--all")):
            out = self._as("cli.claude/web", *args, expect_ok=False)
            self.assertEqual(out.returncode, 1, args)
            self.assertIn("is empty", out.stderr, args)
            self.assertEqual(out.stdout, "", args)

    # Standing tickets: invoke refusals, archived_by, wait --from, check order, close heartbeat.

    def _held_setup(self) -> str:
        """An antigravity session holding a live endorsement for claude/my-repo, and the agy mock enabled."""
        self.env["AMAIL_SESSION_ID"] = "held-test-session"
        self._enable_agy_mock(
            "agy_held",
            """
read_brief()
emit({"status": "SUCCESS", "response": "Done."})
""",
        )
        return json.loads(self._as(
            "cli.antigravity/my-repo", "endorse", "--for", "claude/my-repo", "--words", "review the parser",
            "--tickets", "3", "--expires", "2h", "--json",
        ).stdout)["id"]

    def test_invoke_refuses_mail_a_live_endorsements_claim_takes(self) -> None:
        eid = self._held_setup()
        inbox = self.home / "inbox" / "antigravity"
        refused = self.run_amail(
            "send", "--from", "cli.claude/my-repo", "--to", "antigravity/my-repo", "--subject", "Held",
            "--body", "b", "--invoke", expect_ok=False,
        )
        self.assertEqual(refused.returncode, 1)
        self.assertIn(f"live endorsement {eid} (minted by cli.antigravity/my-repo for claude/my-repo) covers it", refused.stderr)
        self.assertIn("--even-if-held", refused.stderr)
        self.assertEqual(list(inbox.glob("*.md")), [], "a refused send --invoke writes nothing")
        # An existing message to that address is refused on invoke too, by its sender as by anyone.
        plain = self._send_to_agy("Plain")
        refused = self.run_amail("invoke", plain["id"], "--from", "cli.claude/my-repo", expect_ok=False)
        self.assertIn(f"live endorsement {eid} (minted by cli.antigravity/my-repo for claude/my-repo) covers it", refused.stderr)
        # The override runs it; it never stands in for the approval check.
        unapproved = self.run_amail("invoke", plain["id"], "--from", "cli.codex/x", "--even-if-held", expect_ok=False)
        self.assertIn("does not match message sender", unapproved.stderr)
        ran = json.loads(self.run_amail(
            "invoke", plain["id"], "--from", "cli.claude/my-repo", "--even-if-held", "--json").stdout)
        self.assertEqual(ran["reply"]["from"], "cli.antigravity/my-repo")
        self.assertIn("--even-if-held only applies with --invoke", self.run_amail(
            "send", "--from", "cli.claude/my-repo", "--to", "codex", "--subject", "x", "--body", "b",
            "--even-if-held", expect_ok=False).stderr)
        # A stale endorsement (no claim wait) or one whose session has ended holds nothing.
        self._edit_endorsement(eid, heartbeat_ts=time.time() - 7200)
        self.assertTrue(self._send_to_agy("Stale", "--invoke")["invocation"]["reply"])
        # An ended session is known by its process brand, and telling that its pid is gone needs
        # `ps`. Windows has neither, so there a fresh heartbeat keeps the endorsement holding.
        if os.name == "nt":
            return
        self._edit_endorsement(eid, heartbeat_ts=time.time(), session=DEAD_BRAND)
        self.assertTrue(self._send_to_agy("Ended", "--invoke")["invocation"]["reply"])

    def test_invoke_refuses_a_released_request_after_its_endorsement_ends(self) -> None:
        eid = self._held_setup()
        sent = json.loads(self._as("claude/my-repo", "send", "--to", "cli.antigravity/my-repo", "--subject",
                                   "Out of scope", "--body", "b", "--json").stdout)
        took = json.loads(self._as("cli.antigravity/my-repo", "claim", "--json").stdout)
        self.assertEqual(took["message"]["frontmatter"]["id"], sent["id"])
        self._as("cli.antigravity/my-repo", "claim", "--release", sent["id"], "--reason", "not a review", "--json")
        self._as("cli.antigravity/my-repo", "endorse", "--revoke", eid, "--json")
        refused = self._as("claude/my-repo", "invoke", sent["id"], expect_ok=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn(f"the minter of endorsement {eid} released it (not a review)", refused.stderr)
        self.assertIn("--even-if-held", refused.stderr)
        self.assertTrue(any((self.home / "inbox").rglob(Path(sent["path"]).name)), "the request stays in the inbox")
        ran = json.loads(self._as("claude/my-repo", "invoke", sent["id"], "--even-if-held", "--json").stdout)
        self.assertEqual(ran["reply"]["from"], "cli.antigravity/my-repo")

    def test_send_with_a_ticket_refuses_invoke(self) -> None:
        eid = self._held_setup()
        refused = self._as("claude/my-repo", "send", "--ticket", eid, "--subject", "Review", "--body", "b",
                           "--invoke", expect_ok=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn(f"it names ticket {eid}", refused.stderr)
        self.assertIn("--even-if-held", refused.stderr)
        self.assertEqual(list((self.home / "inbox" / "antigravity").glob("*.md")), [])
        # Without --invoke the ticketed request is sent for the minter's claim.
        sent = json.loads(self._as("claude/my-repo", "send", "--ticket", eid, "--subject", "Review", "--body", "b",
                                   "--json").stdout)
        self.assertEqual(sent["ticket"], eid)
        # Invoking it while the endorsement is open is refused, even after the wait goes stale.
        self._edit_endorsement(eid, heartbeat_ts=time.time() - 7200)
        refused = self._as("claude/my-repo", "invoke", sent["id"], expect_ok=False)
        self.assertIn(f"it names ticket {eid}", refused.stderr)

    def test_archiving_records_who_archived_and_reply_reports_it(self) -> None:
        self.run_amail("init")
        asked = json.loads(self._as("cli.codex/x", "send", "--to", "claude/my-repo", "--subject", "Q",
                                    "--body", "q", "--json").stdout)
        closed = json.loads(self._as("cli.claude/my-repo", "close", asked["id"], "--json").stdout)
        self.assertIn('archived_by: "cli.claude/my-repo"', Path(closed["path"]).read_text(encoding="utf-8"))
        answered = json.loads(self._as("t3.claude/my-repo", "reply", asked["id"], "--body", "late", "--json").stdout)
        self.assertIsNone(answered["archived"])
        self.assertEqual(answered["already_archived"]["archived_by"], "cli.claude/my-repo")
        self.assertEqual(answered["already_archived"]["status"], "completed")
        self.assertIn("already archived by cli.claude/my-repo", answered["already_archived"]["notice"])
        text = self._as("t3.claude/my-repo", "reply", asked["id"], "--body", "again").stdout
        self.assertIn("already archived by cli.claude/my-repo", text)
        # reject, move and a reply record their actor too.
        for verb in ("reject", "move", "reply"):
            sent = json.loads(self._as("cli.codex/x", "send", "--to", "claude/my-repo", "--subject", verb,
                                       "--body", "b", "--json").stdout)
            args = {"reject": ("reject", sent["id"], "--reason", "no"),
                    "move": ("move", sent["id"], "archive"),
                    "reply": ("reply", sent["id"], "--body", "ok")}[verb]
            self._as("cli.claude/my-repo", *args, "--json")
            meta = json.loads(self._as("cli.claude/my-repo", "read", sent["id"], "--json").stdout)["frontmatter"]
            self.assertEqual(meta.get("archived_by"), "cli.claude/my-repo", verb)

    def test_reply_reports_an_archive_that_happens_while_it_is_written(self) -> None:
        self.run_amail("init")
        asked = json.loads(self._as("cli.codex/x", "send", "--to", "claude/my-repo", "--subject", "Q",
                                    "--body", "q", "--json").stdout)
        mod = self._load_amail_module()
        state, path, meta, body = mod.find_message(self.home, asked["id"])
        # Another session closes it after the reply found it in the inbox.
        first = mod._close_core(self.home, asked["id"], closed_by="cli.claude/my-repo")
        before = Path(first["path"]).read_bytes()
        reply = {"id": "amail_reply_x", "from": "t3.claude/my-repo"}
        archived, already = mod._archive_replied_parent(self.home, asked["id"], state, meta, path, reply, False)
        self.assertIsNone(archived)
        self.assertEqual(already["archived_by"], "cli.claude/my-repo")
        self.assertEqual(Path(first["path"]).read_bytes(), before, "the first archive is not overwritten")
        # The rename is the move: a source that vanished after the lookup is reported, never overwritten.
        sent = json.loads(self._as("cli.codex/x", "send", "--to", "claude/my-repo", "--subject", "R",
                                   "--body", "r", "--json").stdout)
        stale = mod.find_message(self.home, sent["id"])
        moved = mod._close_core(self.home, sent["id"], closed_by="cli.claude/my-repo")
        real_find = mod.find_message
        calls = []

        def find_once_stale(home, ident, *a, **k):
            calls.append(ident)
            return stale if len(calls) == 1 else real_find(home, ident, *a, **k)

        mod.find_message = find_once_stale
        try:
            with self.assertRaises(mod.AmailAlreadyArchived) as caught:
                mod._move_core(self.home, sent["id"], "archive", status="completed", archived_by="t3.claude/my-repo")
        finally:
            mod.find_message = real_find
        self.assertEqual(caught.exception.info["archived_by"], "cli.claude/my-repo")
        self.assertIn('archived_by: "cli.claude/my-repo"', Path(moved["path"]).read_text(encoding="utf-8"))

    def test_close_refreshes_the_endorsement_heartbeat_of_a_claimed_request(self) -> None:
        self.run_amail("init")
        eid = self._endorse()["id"]
        sent = json.loads(self._spend("claude/other", "--ticket", eid, "--subject", "Run", "--body", "b",
                                      "--json").stdout)
        self.assertEqual(json.loads(self._claim("--json").stdout)["message"]["frontmatter"]["id"], sent["id"])
        old = time.time() - 600
        self._edit_endorsement(eid, heartbeat_ts=old)
        self._as("cli.claude/a-mail", "close", sent["id"], "--note", "done on the PR")
        table = json.loads((self.home / "state" / "endorsements.json").read_text(encoding="utf-8"))
        self.assertGreater(table[eid]["heartbeat_ts"], old + 500)

    def test_wait_from_wakes_on_the_next_mail_from_an_address(self) -> None:
        self.run_amail("init")
        early = json.loads(self._as("claude/other", "send", "--to", "cli.claude/a-mail", "--subject", "Early",
                                    "--body", "b", "--json").stdout)
        self._as("codex/other", "send", "--to", "cli.claude/a-mail", "--subject", "Codex", "--body", "b")
        # Mail already unread wakes it at once; it reads only.
        hit = json.loads(self._as("cli.claude/a-mail", "wait", "--from", "claude/other", "--timeout", "0",
                                  "--json").stdout)
        self.assertEqual((hit["event"], hit["message"]["id"]), ("received", early["id"]))
        self.assertNotIn("body", hit["message"])
        self.assertTrue(hit["state"].startswith("inbox"))
        self.assertIn(early["id"], {m["id"] for m in json.loads(self._as("cli.claude/a-mail", "list", "--json").stdout)})
        text = self._as("cli.claude/a-mail", "wait", "--from", "claude/other", "--timeout", "0").stdout
        self.assertIn(f"Mail from claude/other on early: {early['id']}", text)
        # Mail from another address, or to another session, does not wake it.
        self._as("cli.claude/a-mail", "close", early["id"])
        self._as("claude/other", "send", "--to", "claude/elsewhere", "--subject", "Elsewhere", "--body", "b")
        missed = self._as("cli.claude/a-mail", "wait", "--from", "claude/other", "--timeout", "0", "--json",
                          expect_ok=False)
        self.assertEqual(missed.returncode, 5)
        self.assertEqual(json.loads(missed.stdout)["event"], "timeout")
        # It needs a message or --from, not both, and no --until.
        for args, said in ((("wait",), "--from <address>"), (("wait", "x", "--from", "claude/other"), "not both"),
                           (("wait", "--from", "claude/other", "--until", "reply"), "--until applies")):
            out = self._as("cli.claude/a-mail", *args, expect_ok=False)
            self.assertEqual(out.returncode, 1, args)
            self.assertIn(said, out.stderr, args)
        # A running wait is listed for the monitor, and wakes when the mail arrives.
        env = dict(self.env, AMAIL_AGENT="cli.claude/a-mail")
        proc = subprocess.Popen(
            [sys.executable, str(AMAIL_BIN), "wait", "--from", "claude/other", "--timeout", "60", "--interval",
             "0.1", "--json"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            self.assertTrue(self._wait_for(lambda: any(
                w.get("from") == "claude/other" for w in json.loads(
                    self.run_amail("monitor", "--once", "--json").stdout)["waits"]), timeout=20))
            snap = self.run_amail("monitor", "--once").stdout
            self.assertIn("from claude/other  cli.claude/a-mail via cli, until mail", snap)
            later = json.loads(self._as("claude/other", "send", "--to", "cli.claude/a-mail", "--subject", "Later",
                                        "--body", "b", "--json").stdout)
            out, _ = proc.communicate(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(out.decode("utf-8"))["message"]["id"], later["id"])

    def test_check_lists_held_endorsements_before_the_mail(self) -> None:
        self.run_amail("init")
        self._endorse()
        self._as("codex/other", "send", "--to", "cli.claude/a-mail", "--subject", "Plain", "--body", "b")
        text = self._as("cli.claude/a-mail", "check").stdout
        self.assertIn("this session minted: claim first", text)
        self.assertLess(text.index("claim first"), text.index("unread message"))
        self.assertIn("amail claim --timeout 0 --json", text)

    def test_an_archive_publishes_only_its_final_file(self) -> None:
        from unittest import mock

        self.run_amail("init")
        mod = self._load_amail_module()
        archive = self.home / "archive"

        def send(subject: str) -> dict:
            return json.loads(self._as("cli.codex/x", "send", "--to", "claude/my-repo", "--subject", subject,
                                       "--body", "b", "--json").stdout)

        # A concurrent `wait` sees each file archive/ holds: only the rewritten one, never a spend code.
        sent = send("Forward")
        _, path, meta, body = mod.find_message(self.home, sent["id"])
        meta["spend_code"] = "ABC-123"
        mod.atomic_write_text(path, mod.render_message(meta, body))
        real_replace = os.replace
        published = []

        def watching(src, dst):
            real_replace(src, dst)
            target = Path(dst)
            if target.suffix == ".md" and archive in target.parents:
                published.append(mod.parse_message_file(target)[0])

        with mock.patch.object(os, "replace", watching):
            mod._move_core(self.home, sent["id"], "archive", status="forwarded", archived_by="cli.claude/my-repo")
        self.assertTrue(published)
        for seen in published:
            self.assertEqual((seen.get("status"), seen.get("archived_by")), ("forwarded", "cli.claude/my-repo"))
            self.assertTrue(seen.get("archived_at"))
            self.assertNotIn("spend_code", seen)

        # A rewrite that fails leaves the message where it was, and nothing in archive/.
        failed = send("Full disk")
        real_write = mod.atomic_write_text

        def full_disk(target, content, mode=0o600):
            if archive in Path(target).parents:
                raise OSError(28, "No space left on device")
            return real_write(target, content, mode=mode)

        with mock.patch.object(mod, "atomic_write_text", full_disk):
            with self.assertRaises(OSError):
                mod._move_core(self.home, failed["id"], "archive", status="completed", archived_by="cli.claude/my-repo")
        self.assertTrue(mod.find_message(self.home, failed["id"])[0].startswith("inbox"))
        self.assertEqual([p.name for p in archive.rglob("*") if p.is_file() and p.name != Path(sent["path"]).name], [])

        # A file a reader holds open on Windows is renamed with retries, with or without a rewrite.
        for status in (None, "completed"):
            busy = send(f"Busy {status}")
            name = Path(busy["path"]).name
            refused_once = []

            def held_open(src, dst):
                if Path(src).name == name and not refused_once:
                    refused_once.append(src)
                    raise PermissionError(13, "The process cannot access the file")
                real_replace(src, dst)

            with mock.patch.object(mod, "_REPLACE_RETRY_ON_PERMISSION", True), \
                    mock.patch.object(os, "replace", held_open):
                moved = mod._move_core(self.home, busy["id"], "archive", status=status)
            self.assertTrue(refused_once, status)
            self.assertTrue(Path(moved["path"]).is_file(), status)

    def test_send_invoke_resolves_the_recipient_as_send_does_before_writing(self) -> None:
        eid = self._held_setup()
        inbox = self.home / "inbox" / "antigravity"
        # routing.inherit_scope (on by default) sends a bare harness to the sender's project.
        refused = self.run_amail("send", "--from", "cli.claude/my-repo", "--to", "antigravity", "--subject", "Held",
                                 "--body", "b", "--invoke", expect_ok=False)
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertIn(f"endorsement {eid}", refused.stderr)
        self.assertEqual(list(inbox.glob("*.md")), [], "a refused send --invoke writes nothing")
        # routing.inherit_ui sends to the sender's UI, which is not the minter's.
        self.run_amail("config", "set", "routing.inherit_ui", "true")
        ran = json.loads(self.run_amail(
            "send", "--from", "desktop.claude/my-repo", "--to", "antigravity/my-repo", "--subject", "Other UI",
            "--body", "b", "--invoke", "--json").stdout)
        self.assertEqual(ran["to"], "desktop.antigravity/my-repo")
        self.assertTrue(ran["invocation"]["reply"])

    def test_invoke_is_refused_only_for_mail_the_live_endorsement_would_claim(self) -> None:
        self.env["AMAIL_SESSION_ID"] = "held-test-session"
        self._enable_agy_mock("agy_held", 'read_brief()\nemit({"status": "SUCCESS", "response": "Done."})\n')

        def mint(*extra: str) -> str:
            return json.loads(self._as(
                "cli.antigravity/my-repo", "endorse", *extra, "--words", "review the parser", "--tickets", "3",
                "--expires", "2h", "--json").stdout)["id"]

        def revoke(eid: str) -> None:
            self._as("cli.antigravity/my-repo", "endorse", "--revoke", eid, "--json")

        early = self._send_to_agy("Before the mint")
        # Another spender's mail, and untagged mail to an endorsement that needs spend codes.
        other = mint("--for", "codex/other")
        self.assertTrue(self._send_to_agy("Not the spender", "--invoke")["invocation"]["reply"])
        revoke(other)
        coded = mint("--for", "claude/my-repo", "--spend-codes")
        self.assertTrue(self._send_to_agy("No code", "--invoke")["invocation"]["reply"])
        revoke(coded)
        # A reply, rsvp: no, and mail from before the mint.
        eid = mint("--for", "claude/my-repo")
        self.assertTrue(self._send_to_agy("FYI", "--rsvp", "no", "--invoke")["invocation"]["reply"])
        self.assertTrue(self._send_to_agy("Re", "--in-reply-to", early["id"], "--invoke")["invocation"]["reply"])
        ran = json.loads(self.run_amail("invoke", early["id"], "--from", "cli.claude/my-repo", "--json").stdout)
        self.assertEqual(ran["reply"]["from"], "cli.antigravity/my-repo")
        # Mail the claim takes is refused; for an existing message the refusal does not say to send it.
        plain = self._send_to_agy("Plain")
        refused = self.run_amail("invoke", plain["id"], "--from", "cli.claude/my-repo", expect_ok=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn(f"endorsement {eid}", refused.stderr)
        self.assertNotIn("Send it without --invoke", refused.stderr)
        sending = self.run_amail("send", "--from", "cli.claude/my-repo", "--to", "antigravity/my-repo", "--subject",
                                 "Plain too", "--body", "b", "--invoke", expect_ok=False)
        self.assertIn("Send it without --invoke", sending.stderr)

    def test_retract_records_who_archived_it_without_from(self) -> None:
        self.run_amail("init")
        for extra in ((), ("--force",)):
            sent = json.loads(self._as("cli.codex/x", "send", "--to", "claude/my-repo", "--subject", "Oops",
                                       "--body", "b", "--json").stdout)
            out = json.loads(self._as("cli.codex/x", "retract", sent["id"], *extra, "--json").stdout)
            self.assertIn('archived_by: "cli.codex/x"', Path(out["path"]).read_text(encoding="utf-8"), extra)

    def test_wait_from_takes_aliases_a_bare_scope_and_this_node_only(self) -> None:
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        agy = json.loads(self._as("cli.antigravity/a-mail", "send", "--to", "cli.claude/a-mail", "--subject", "Agy",
                                  "--body", "b", "--json").stdout)

        def woke(*args: str) -> str:
            return json.loads(self._as("cli.claude/a-mail", "wait", *args, "--timeout", "0", "--json").stdout)["message"]["id"]

        for given in ("agy/a-mail", "agy", "Neon"):
            self.assertEqual(woke("--from", given), agy["id"], given)
        self._as("cli.claude/a-mail", "close", agy["id"])
        other = json.loads(self._as("claude/other", "send", "--to", "cli.claude/a-mail", "--subject", "Other",
                                    "--body", "b", "--json").stdout)
        # A bare /<scope> names the waiter's harness in that project, on --from and --agent.
        self.assertEqual(woke("--from", "/other"), other["id"])
        self.assertEqual(woke("--from", "/other", "--agent", "/a-mail"), other["id"])
        # This node's name, in any case, is this inbox; a waiter on another node is refused.
        self.assertEqual(woke("--from", "claude/other", "--agent", "cli.claude/a-mail@MAC"), other["id"])
        away = self._as("cli.claude/a-mail", "wait", "--from", "claude/other", "--agent", "cli.claude/a-mail@gpu-box",
                        "--timeout", "0", expect_ok=False)
        self.assertEqual(away.returncode, 1)
        self.assertIn("gpu-box", away.stderr)

    def test_invoke_does_not_start_on_a_message_a_claim_took_after_its_checks(self) -> None:
        self._enable_agy_mock("agy_race", 'read_brief()\nemit({"status": "SUCCESS", "response": "Done."})\n')
        sent = self._send_to_agy("Raced")
        mod = self._load_amail_module()
        job = mod._prepare_invocation(self.home, sent["id"], caller="cli.claude/my-repo")
        mod._move_core(self.home, sent["id"], "processing", picked_up_by="claim")
        with self.assertRaises(mod.AmailError):
            mod._start_invocation_job(self.home, job, "foreground")
        self.assertIsNone(mod._load_invocation_job(self.home, sent["id"]))

    # CLI gaps from the review of #79: node and address matching in list.

    def test_list_takes_the_node_from_config_without_amail_node(self) -> None:
        self.env.pop("AMAIL_NODE", None)
        self.run_amail("init")
        self.run_amail("node", "set", "mac")
        self._as("cli.codex/api", "send", "--to", "claude@gpu-box", "--broadcast", "--subject", "away",
                 "--thread-name", "away", "--body", "b")
        self._receive_remote("amail_from_gpu_box", "claude@gpu-box", "codex/api@mac", "inbound")
        self._as("cli.codex/api", "send", "--to", "claude/web", "--subject", "local", "--thread-name", "local",
                 "--body", "b")
        self.assertEqual(self._listed("cli.claude/web", "--state", "all"), {"local"})
        self.assertEqual(self._listed("cli.codex/api", "--agent", "cli.codex/api@mac", "--state", "outbox"), {"away"})
        self.assertEqual(self._listed("cli.codex/api"), {"inbound"})
        self.run_amail("move", "amail_from_gpu_box", "archive", "--status", "completed")
        self.assertEqual(self._listed("cli.claude/web", "--agent", "claude@gpu-box", "--state", "all"), {"away", "inbound"})
        # Node names match in any case.
        self.assertEqual(self._listed("cli.claude/web", "--agent", "claude@GPU-BOX", "--state", "all"), {"away", "inbound"})
        self.assertEqual(self._listed("cli.codex/api", "--agent", "cli.codex/api@MAC", "--state", "outbox"), {"away"})
        self.assertEqual(self._listed("cli.claude/web", "--agent", "claude/web@MAC", "--state", "all"), {"local"})
        # The inbox holds this node's mail, so another node's address lists none of it.
        self.assertEqual(self._listed("cli.claude/web", "--state", "inbox", "--agent", "claude@gpu-box"), set())

    def test_list_with_the_lease_and_an_address_keeps_to_that_address(self) -> None:
        self._seed_sessions_mail()
        token = json.loads(self.run_amail("transport", "take", "--name", "ssh", "--json").stdout)["token"]
        self.assertEqual(
            self._listed("cli.claude/api", "--lease", token, "--state", "outbox", "--agent", "claude/web"),
            {"o-web", "o-bare"},
        )


if __name__ == "__main__":
    unittest.main()
