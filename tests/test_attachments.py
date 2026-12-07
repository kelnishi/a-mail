#!/usr/bin/env python3
"""Attachments between nodes (docs/RECEIVE-CONTRACT.md, "Attachments"): `send --attach`, `amail
stage`, `receive`'s verification, reading, tickets and cleanup, across two throwaway homes."""

from __future__ import annotations

import hashlib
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
AGENT = "cli.claude/a-mail"


def _load_core() -> Any:
    import importlib.machinery
    import importlib.util

    loader = importlib.machinery.SourceFileLoader("amail_core_attach", str(AMAIL_BIN))
    spec = importlib.util.spec_from_loader("amail_core_attach", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


core = _load_core()


def record(name: str, data: bytes, offset: int = 0, path: Optional[str] = None, manifest: bool = False) -> bytes:
    header: Dict[str, Any] = {"name": name, "offset": offset, "bytes": len(data)}
    if path is not None:
        header["path"] = path
    if manifest:
        header["manifest"] = True
    return json.dumps(header).encode("utf-8") + b"\n" + data


END = b'{"end": true}\n'


class AttachmentTestBase(unittest.TestCase):
    """Two nodes, mac (sender) and box (receiver), each with its own a-mail home."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.mac = self.tmp / "mac" / ".a-mail"
        self.box = self.tmp / "box" / ".a-mail"
        self.src = self.tmp / "src"
        self.src.mkdir()
        for home, node in ((self.mac, "mac"), (self.box, "box")):
            self.amail(home, "init")
            self.amail(home, "node", "set", node)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def amail(self, home: Path, *args: str, stdin: Optional[bytes] = None, expect: Optional[int] = 0) -> subprocess.CompletedProcess:
        env = dict(os.environ, AMAIL_HOME=str(home), AMAIL_AGENT=AGENT, TMPDIR="/tmp")
        env.pop("PYTHONUTF8", None)
        out = subprocess.run(
            [sys.executable, str(AMAIL_BIN), *args],
            input=stdin, capture_output=True, env=env, check=False,
            stdin=None if stdin is not None else subprocess.DEVNULL,
        )
        if expect is not None:
            self.assertEqual(
                out.returncode, expect,
                f"amail {' '.join(args)}\nSTDOUT {out.stdout.decode(errors='replace')}\nSTDERR {out.stderr.decode(errors='replace')}",
            )
        return out

    def js(self, out: subprocess.CompletedProcess) -> Any:
        return json.loads(out.stdout.decode("utf-8"))

    def write(self, rel: str, data: bytes) -> Path:
        path = self.src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def send(self, *attach: Path, to: str = "claude/a-mail@box", expect: int = 0, home: Optional[Path] = None,
             extra: tuple = ()) -> subprocess.CompletedProcess:
        args = ["send", "--to", to, "--subject", "Files", "--body", "Here.", "--json", *extra]
        for path in attach:
            args += ["--attach", str(path)]
        return self.amail(home or self.mac, *args, expect=expect)

    def outbox_row(self, msg_id: str) -> Dict[str, Any]:
        rows = self.js(self.amail(self.mac, "list", "--all", "--state", "outbox", "--json"))
        return next(r for r in rows if r["id"] == msg_id)

    def stage(self, sub: str, msg_id: str, stdin: Optional[bytes] = None, expect: Optional[int] = 0,
              home: Optional[Path] = None, node: str = "mac") -> subprocess.CompletedProcess:
        return self.amail(home or self.box, "stage", sub, "--id", msg_id, "--via", f"ssh:{node}",
                          "--expected-from-node", node, stdin=stdin, expect=expect)

    def receive(self, row: Dict[str, Any], expect: Optional[int] = 0) -> subprocess.CompletedProcess:
        return self.amail(self.box, "receive", "--file", "-", "--via", "ssh:mac", "--expected-from-node", "mac",
                          "--json", stdin=Path(row["path"]).read_bytes(), expect=expect)

    def records_for(self, row: Dict[str, Any], have: Dict[str, Any]) -> List[bytes]:
        """One record per missing file, from the held offset, as a transport builds them."""
        by_name = {a["name"]: a for a in row["attachments"]}
        out = []
        for f in have["files"]:
            if f["held"] >= f["bytes"]:
                continue
            att = by_name[f["name"]]
            if f.get("manifest"):
                data = Path(att["manifest_path"]).read_bytes()
            elif f["path"]:
                data = (Path(att["path"]) / f["path"]).read_bytes()
            else:
                data = Path(att["path"]).read_bytes()
            out.append(record(f["name"], data[f["held"]:], offset=f["held"], path=f["path"], manifest=bool(f.get("manifest"))))
        return out

    def carry(self, row: Dict[str, Any]) -> Dict[str, Any]:
        """Open, then put until have is complete (manifests first, then folder files)."""
        have = self.js(self.stage("open", row["id"], Path(row["path"]).read_bytes()))
        for _ in range(4):
            if have["complete"]:
                return have
            self.stage("put", row["id"], b"".join(self.records_for(row, have)) + END)
            have = self.js(self.stage("have", row["id"]))
        self.assertTrue(have["complete"], have)
        return have

    def staging_files(self) -> List[str]:
        root = self.box / "state" / "staging"
        return sorted(str(p.relative_to(root)) for p in root.rglob("*")) if root.is_dir() else []


class TestAttachmentRoundTrip(AttachmentTestBase):
    def test_round_trip_with_a_file_and_a_folder_carried_in_batches(self) -> None:
        big = os.urandom(300_000)
        a_file = self.write("build.bin", big)
        self.write("fixtures/one.txt", b"one\n")
        self.write("fixtures/sub/two.txt", b"two\n")
        self.write("fixtures/empty.txt", b"")
        self.write("fixtures/.git/config", b"[remote]\n")  # skipped, never carried
        sent = self.js(self.send(a_file, self.src / "fixtures"))
        self.assertEqual([a["name"] for a in sent["attachments"]], ["build.bin", "fixtures"])
        folder = sent["attachments"][1]
        self.assertEqual((folder["kind"], folder["files"], folder["bytes"]), ("dir", 3, 8))
        row = self.outbox_row(sent["id"])
        manifest = Path(row["attachments"][1]["manifest_path"])
        self.assertEqual(manifest.name, f"{sent['id']}.manifest.fixtures.jsonl")
        self.assertEqual(hashlib.sha256(manifest.read_bytes()).hexdigest(), folder["sha256"])
        self.assertNotIn(".git", manifest.read_text(encoding="utf-8"))
        self.assertEqual(sent["attachments"][0]["sha256"], hashlib.sha256(big).hexdigest())

        opened = self.js(self.stage("open", sent["id"], Path(row["path"]).read_bytes()))
        self.assertFalse(opened["duplicate"])
        self.assertEqual(opened["reserved"], len(big) + 8 + folder["manifest_bytes"])
        # Before the manifest arrives, the folder shows only its manifest.
        self.assertEqual([(f["name"], f.get("manifest", False)) for f in opened["files"]],
                         [("build.bin", False), ("fixtures", True)])
        # Batch 1: the manifest and the first half of the big file.
        half = len(big) // 2
        put1 = self.js(self.stage("put", sent["id"], record("fixtures", manifest.read_bytes(), manifest=True)
                                  + record("build.bin", big[:half]) + END))
        self.assertFalse(put1["complete"])
        have = self.js(self.stage("have", sent["id"]))
        held = {(f["name"], f["path"]): f["held"] for f in have["files"]}
        self.assertEqual(held[("build.bin", None)], half)
        self.assertEqual(held[("fixtures", "one.txt")], 0)
        # Batch 2: the rest, from the held counts.
        self.stage("put", sent["id"], b"".join(self.records_for(row, have)) + END)
        self.assertTrue(self.js(self.stage("have", sent["id"]))["complete"])

        delivered = self.js(self.receive(row))
        final = self.box / "attachments" / sent["id"]
        self.assertEqual(delivered["attachments_dir"], str(final))
        self.assertEqual((final / "build.bin").read_bytes(), big)
        self.assertEqual((final / "fixtures" / "sub" / "two.txt").read_bytes(), b"two\n")
        self.assertEqual((final / "fixtures" / "empty.txt").read_bytes(), b"")
        self.assertFalse((final / "fixtures" / ".git").exists())
        if os.name != "nt":
            self.assertEqual((final / "build.bin").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.staging_files(), ["mac"])  # the message's staging is gone

        read = self.js(self.amail(self.box, "read", "--all", sent["id"], "--json"))
        atts = read["frontmatter"]["attachments"]
        self.assertEqual(atts[0]["path"], str(final / "build.bin"))
        self.assertEqual(atts[0]["origin_path"], str(a_file))
        text = self.amail(self.box, "read", "--all", sent["id"]).stdout.decode("utf-8")
        begin, end = text.index("BEGIN UNTRUSTED"), text.index("END UNTRUSTED")
        self.assertIn(str(final / "fixtures"), text[begin:end])
        checked = self.amail(self.box, "check", "claude/a-mail").stdout.decode("utf-8")
        self.assertLess(checked.index("BEGIN UNTRUSTED"), checked.index("Attachments ("))

        # The journal records each attachment's name, kind, size and digest, never its content.
        records = [json.loads(line) for p in sorted((self.box / "journal").rglob("*.jsonl"))
                   for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
        delivered_rec = next(r for r in records if r.get("event") == "delivered")
        self.assertEqual([a["name"] for a in delivered_rec["extra"]["attachments"]], ["build.bin", "fixtures"])
        self.assertNotIn(big[:32].hex(), json.dumps(records))
        sent_recs = [json.loads(line) for p in sorted((self.mac / "journal").rglob("*.jsonl"))
                     for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(next(r for r in sent_recs if r.get("event") == "sent")["extra"]["attachments"][1]["files"], 3)

        # Delivering again is a duplicate and leaves nothing staged.
        self.carry_again_is_duplicate(row)

    def carry_again_is_duplicate(self, row: Dict[str, Any]) -> None:
        again = self.js(self.stage("open", row["id"], Path(row["path"]).read_bytes()))
        self.assertTrue(again["duplicate"])
        self.assertTrue(self.js(self.receive(row))["duplicate"])

    def test_local_delivery_moves_nothing(self) -> None:
        a_file = self.write("notes.txt", b"local\n")
        sent = self.js(self.send(a_file, self.src, to="claude/a-mail"))
        self.assertEqual(sent["delivery"], "local")
        read = self.js(self.amail(self.mac, "read", "--all", sent["id"], "--json"))
        self.assertEqual(read["frontmatter"]["attachments"][0]["path"], str(a_file))
        self.assertFalse((self.mac / "attachments").exists())
        self.assertEqual(list((self.mac / "outbox").rglob("*.jsonl")), [])

    def test_mcp_send_takes_attachments(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "bin"))
        import amail_mcp  # noqa: E402

        a_file = self.write("m.txt", b"mcp\n")
        os.environ["AMAIL_AGENT"] = AGENT
        try:
            sess = amail_mcp.SessionIdentity()
            sent = amail_mcp.amail_send(core, self.mac, {"to": "claude/a-mail@box", "subject": "s", "body": "b",
                                                         "attachments": [str(a_file)]}, sess, None)
            self.assertEqual(sent["attachments"][0]["name"], "m.txt")
            listed = amail_mcp.amail_list(core, self.mac, {"state": "outbox", "all": True}, sess, None)
            self.assertEqual(listed["messages"][0]["attachments"][0]["sha256"], hashlib.sha256(b"mcp\n").hexdigest())
            with self.assertRaises(core.AmailError):
                amail_mcp.amail_send(core, self.mac, {"to": "claude/a-mail@box", "subject": "s", "body": "b",
                                                      "attachments": "not-a-list"}, sess, None)
        finally:
            os.environ.pop("AMAIL_AGENT", None)


class TestStageRefusals(AttachmentTestBase):
    def test_open_refuses_an_unregistered_recipient_or_a_wrong_sender_node(self) -> None:
        a_file = self.write("a.txt", b"x")
        sent = self.js(self.send(a_file, to="nobody/a-mail@box"))
        row = self.outbox_row(sent["id"])
        err = self.stage("open", sent["id"], Path(row["path"]).read_bytes(), expect=1)
        self.assertIn("unregistered", err.stderr.decode())
        self.assertEqual(self.staging_files(), [])
        # The transport authenticated another node than the message names.
        sent2 = self.js(self.send(a_file))
        row2 = self.outbox_row(sent2["id"])
        self.stage("open", sent2["id"], Path(row2["path"]).read_bytes(), expect=1, node="desk")
        self.assertEqual(self.staging_files(), [])
        # have, put before an open: exit 5. drop succeeds with nothing to drop.
        self.stage("have", sent2["id"], expect=5)
        self.stage("put", sent2["id"], END, expect=5)
        self.assertFalse(self.js(self.stage("drop", sent2["id"]))["dropped"])
        # Other bytes under an opened id are refused.
        data = Path(row2["path"]).read_bytes()
        self.stage("open", sent2["id"], data)
        self.stage("open", sent2["id"], data)  # the same bytes change nothing
        self.stage("open", sent2["id"], data.replace(b"Here.", b"Hare."), expect=1)
        # A bad id is bad arguments.
        self.stage("have", "../x", expect=2)

    def test_both_staging_caps_and_a_put_past_the_declared_size(self) -> None:
        a_file = self.write("a.bin", b"a" * 1000)
        b_file = self.write("b.bin", b"b" * 1000)
        one = self.js(self.send(a_file))
        two = self.js(self.send(b_file))
        rows = [self.outbox_row(one["id"]), self.outbox_row(two["id"])]
        # Per-message limit: exit 4.
        self.amail(self.box, "config", "set", "attachments.max_bytes", "999")
        self.stage("open", one["id"], Path(rows[0]["path"]).read_bytes(), expect=4)
        self.amail(self.box, "config", "reset", "attachments.max_bytes")
        # This sender's cap: the second open waits with exit 7.
        self.amail(self.box, "config", "set", "attachments.staging_max_bytes_per_node", "1500")
        self.stage("open", one["id"], Path(rows[0]["path"]).read_bytes())
        self.stage("open", two["id"], Path(rows[1]["path"]).read_bytes(), expect=7)
        # The node's total cap counts what open reserved, whichever sender.
        self.amail(self.box, "config", "set", "attachments.staging_max_bytes_per_node", "100000")
        self.amail(self.box, "config", "set", "attachments.staging_max_bytes", "1500")
        self.stage("open", two["id"], Path(rows[1]["path"]).read_bytes(), expect=7)
        self.stage("drop", one["id"])
        self.stage("open", two["id"], Path(rows[1]["path"]).read_bytes())
        # A record past the declared size is refused, and nothing is written.
        err = self.stage("put", two["id"], record("b.bin", b"b" * 1001) + END, expect=1)
        self.assertIn("past the 1000 bytes", err.stderr.decode())
        self.assertEqual(self.js(self.stage("have", two["id"]))["files"][0]["held"], 0)
        # A file that is not declared is refused.
        self.stage("put", two["id"], record("other.bin", b"x") + END, expect=1)

    def test_resume_after_a_broken_carry_a_resent_chunk_and_an_offset_past_the_held_count(self) -> None:
        data = os.urandom(50_000)
        sent = self.js(self.send(self.write("d.bin", data)))
        row = self.outbox_row(sent["id"])
        self.stage("open", sent["id"], Path(row["path"]).read_bytes())
        # A carry that breaks inside a record keeps what arrived (exit 3).
        header = json.dumps({"name": "d.bin", "offset": 0, "bytes": len(data)}).encode() + b"\n"
        self.stage("put", sent["id"], header + data[:20_000], expect=3)
        held = self.js(self.stage("have", sent["id"]))["files"][0]["held"]
        self.assertEqual(held, 20_000)
        # A resent chunk changes nothing: the bytes before the held count are skipped.
        self.stage("put", sent["id"], record("d.bin", data[10_000:20_000], offset=10_000) + END)
        self.assertEqual(self.js(self.stage("have", sent["id"]))["files"][0]["held"], 20_000)
        # An offset past the held count leaves a gap: exit 5 with the held counts on stdout.
        gap = self.stage("put", sent["id"], record("d.bin", data[30_000:], offset=30_000) + END, expect=5)
        self.assertEqual(json.loads(gap.stdout)["files"][0]["held"], 20_000)
        # Resume from have; overlapping the held bytes is fine.
        self.stage("put", sent["id"], record("d.bin", data[15_000:], offset=15_000) + END)
        self.assertTrue(self.js(self.stage("have", sent["id"]))["complete"])
        self.receive(row)
        self.assertEqual((self.box / "attachments" / sent["id"] / "d.bin").read_bytes(), data)

    def test_receive_exit_5_until_complete_and_6_on_a_changed_file(self) -> None:
        src = self.write("c.txt", b"original\n")
        sent = self.js(self.send(src))
        row = self.outbox_row(sent["id"])
        # No open: exit 5.
        self.receive(row, expect=5)
        self.stage("open", sent["id"], Path(row["path"]).read_bytes())
        self.stage("put", sent["id"], record("c.txt", b"orig") + END)
        self.receive(row, expect=5)  # short
        # The file changed after send: same size, other bytes. receive refuses it (exit 6), files
        # nothing, and removes the staging.
        src.write_bytes(b"ORIGINAL\n")
        self.stage("put", sent["id"], record("c.txt", src.read_bytes()[4:], offset=4) + END)
        self.receive(row, expect=6)
        self.assertEqual(self.staging_files(), ["mac"])
        self.assertEqual(self.js(self.amail(self.box, "list", "claude", "--json")), [])
        self.assertFalse((self.box / "attachments" / sent["id"]).exists())

    def test_a_changed_file_then_drop_leaves_nothing_staged(self) -> None:
        src = self.write("c.txt", b"original\n")
        sent = self.js(self.send(src))
        row = self.outbox_row(sent["id"])
        self.stage("open", sent["id"], Path(row["path"]).read_bytes())
        src.write_bytes(b"changed and longer\n")
        # The transport's own hash catches it; it drops the carry.
        self.assertNotEqual(hashlib.sha256(src.read_bytes()).hexdigest(), row["attachments"][0]["sha256"])
        self.assertTrue(self.js(self.stage("drop", sent["id"]))["dropped"])
        self.assertEqual(self.staging_files(), ["mac"])
        self.assertFalse(self.js(self.stage("drop", sent["id"]))["dropped"])

    def test_a_crash_between_the_move_and_the_filing_is_finished_by_the_retry(self) -> None:
        sent = self.js(self.send(self.write("r.txt", b"retry\n")))
        row = self.outbox_row(sent["id"])
        self.carry(row)
        stage = self.box / "state" / "staging" / "mac" / sent["id"]
        final = self.box / "attachments" / sent["id"]
        final.parent.mkdir(parents=True, exist_ok=True)
        os.replace(stage / "data", final)  # what the move did before the crash
        self.receive(row)
        self.assertEqual((final / "r.txt").read_bytes(), b"retry\n")
        self.assertFalse(stage.exists())

    def test_binary_stdin_carries_every_byte_value(self) -> None:
        # CR, LF, CRLF, NUL and 0x1A (Ctrl-Z) survive the pipe byte for byte, as on Windows in binary mode.
        data = bytes(range(256)) * 8 + b"\r\n\n\r\x1a\x00"
        sent = self.js(self.send(self.write("bin.dat", data)))
        row = self.outbox_row(sent["id"])
        self.carry(row)
        self.receive(row)
        self.assertEqual((self.box / "attachments" / sent["id"] / "bin.dat").read_bytes(), data)

    def test_stage_refuses_a_link_in_staging(self) -> None:
        sent = self.js(self.send(self.write("l.txt", b"link\n")))
        row = self.outbox_row(sent["id"])
        self.stage("open", sent["id"], Path(row["path"]).read_bytes())
        stage = self.box / "state" / "staging" / "mac" / sent["id"]
        outside = self.tmp / "outside"
        outside.mkdir()
        made = _make_dir_link(stage / "data", outside)
        if not made:
            self.skipTest("this OS cannot make a directory link here")
        err = self.stage("put", sent["id"], record("l.txt", b"link\n") + END, expect=1)
        self.assertIn("link", err.stderr.decode())
        self.assertEqual(list(outside.iterdir()), [])
        # A link where the file goes is refused too.
        os.rmdir(stage / "data") if os.name == "nt" else (stage / "data").unlink()
        (stage / "data").mkdir()
        target = outside / "victim.txt"
        target.write_bytes(b"")
        try:
            os.symlink(target, stage / "data" / "l.txt")
        except (OSError, NotImplementedError):
            return
        self.stage("put", sent["id"], record("l.txt", b"link\n") + END, expect=1)
        self.assertEqual(target.read_bytes(), b"")


def _make_dir_link(link: Path, target: Path) -> bool:
    """A symlink on macOS and Linux; a junction on Windows (no privilege needed). False when neither can be made."""
    if os.name == "nt":
        out = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False)
        return out.returncode == 0
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        return False


class TestSendRules(AttachmentTestBase):
    def test_every_name_rule(self) -> None:
        bad = [
            "", "/abs", "a//b", "a/./b", "a/../b", "tab\tname", "colon:name", "star*", "q?", "pipe|x",
            "back\\slash", "trail.", "trail ", "CON", "con.txt", "Nul", "COM1", "lpt9.log", "aux .txt",
            "x" * 201, "é-accent",
        ]
        for name in bad:
            self.assertIsNotNone(core.attachment_path_problem(name), name)
        for name in ("a", "a.txt", "dir/sub/file name.txt", ".hidden", "CONSOLE", "com10", "x" * 200, "-dash_under"):
            self.assertIsNone(core.attachment_path_problem(name), name)
        self.assertIn("differ only in case", core.attachment_conflict(["Readme", "README"]))
        self.assertIn("also a folder", core.attachment_conflict(["a", "a/b"]))
        self.assertIsNone(core.attachment_conflict(["a/b", "a/c", "b"]))
        # At send, a non-portable name inside a folder is refused, naming the file.
        if os.name != "nt":
            self.write("bad/what?.txt", b"x")
            err = self.send(self.src / "bad", expect=1)
            self.assertIn("bad/what?.txt", err.stderr.decode())
        self.write("dup1/same.txt", b"1")
        self.write("dup2/same.txt", b"2")
        err = self.send(self.src / "dup1" / "same.txt", self.src / "dup2" / "same.txt", expect=1)
        self.assertIn("unique", err.stderr.decode())

    def test_stage_applies_the_name_rules_to_a_peer_that_does_not_run_send(self) -> None:
        msg = (
            "---\nid: \"amail_20261206_000000_peer0001\"\nfrom: \"claude/a-mail@mac\"\nto: \"claude/a-mail@box\"\n"
            "subject: \"x\"\nattachments: [{\"name\": \"../escape\", \"kind\": \"file\", \"bytes\": 1, "
            "\"sha256\": \"" + "0" * 64 + "\"}]\n---\n\nbody\n"
        ).encode()
        self.stage("open", "amail_20261206_000000_peer0001", msg, expect=1)
        self.assertEqual(self.staging_files(), [])

    def test_link_refusal_at_send(self) -> None:
        real = self.write("real.txt", b"r")
        link = self.src / "link.txt"
        try:
            os.symlink(real, link)
        except (OSError, NotImplementedError):
            self.skipTest("this OS cannot make a symlink here")
        self.assertIn("is a link", self.send(link, expect=1).stderr.decode())
        self.write("folder/ok.txt", b"ok")
        os.symlink(real, self.src / "folder" / "inside.txt")
        self.assertIn("folder/inside.txt is a link", self.send(self.src / "folder", expect=1).stderr.decode())

    def test_secret_names_content_checks_and_allow_names(self) -> None:
        for name in (".env", ".env.local", "server.pem", "tls.KEY", "cert.p12", "a.pfx", "id_rsa", "id_ed25519",
                     ".netrc", ".git-credentials", "credentials", "credentials.json"):
            path = self.write(f"s/{name}", b"x")
            err = self.send(path, expect=1)
            self.assertIn("Refusing to attach", err.stderr.decode(), name)
        for name in (".env.example", ".env.sample", "id_rsa.pub", "id_ed25519.pub", "keys.txt"):
            self.send(self.write(f"ok/{name}", b"x"))
        # .npmrc and .pypirc are refused only when they hold a credential line.
        self.send(self.write("n1/.npmrc", b"registry=https://registry.npmjs.org/\n"))
        self.send(self.write("n2/.npmrc", b"//registry.npmjs.org/:_authToken=abc\n"), expect=1)
        self.send(self.write("n3/.npmrc", b"_auth=abc\n"), expect=1)
        self.send(self.write("n4/.npmrc", b"_password=abc\n"), expect=1)
        self.send(self.write("p1/.pypirc", b"[pypi]\nusername = me\n"))
        self.send(self.write("p2/.pypirc", b"[pypi]\npassword = hunter2\n"), expect=1)
        # A folder holding a secret name is refused, naming the file.
        self.write("proj/src/main.py", b"print()\n")
        self.write("proj/.env", b"TOKEN=1\n")
        self.assertIn("proj/.env", self.send(self.src / "proj", expect=1).stderr.decode())
        # The owner's allow_names lets it through.
        self.amail(self.mac, "config", "set", "attachments.allow_names", '[".env"]')
        self.send(self.src / "proj")

    def test_sending_limits(self) -> None:
        self.amail(self.mac, "config", "set", "attachments.max_bytes", "10")
        self.send(self.write("big.bin", b"x" * 11), expect=4)
        self.amail(self.mac, "config", "set", "attachments.max_bytes", "1000000")
        self.amail(self.mac, "config", "set", "attachments.max_files", "2")
        for i in range(3):
            self.write(f"many/f{i}.txt", b"x")
        self.send(self.src / "many", expect=4)


class TestAttachmentTickets(AttachmentTestBase):
    def mint(self, home: Path, *extra: str) -> Dict[str, Any]:
        return self.js(self.amail(home, "expect", "--for", "claude/a-mail", "--words", "run the tests",
                                  "--tickets", "2", "--expires", "1h", "--json", *extra))

    def test_a_local_spend_needs_accept_attachments(self) -> None:
        plain = self.mint(self.mac)
        self.assertFalse(plain["accepts_attachments"])
        a_file = self.write("patch.diff", b"diff\n")
        err = self.amail(self.mac, "send", "--to", "claude/a-mail", "--ticket", plain["id"], "--subject", "Run",
                         "--body", "b", "--attach", str(a_file), expect=1)
        self.assertIn("does not accept attachments", err.stderr.decode())
        accepting = self.mint(self.mac, "--accept-attachments")
        self.assertTrue(accepting["accepts_attachments"])
        sent = self.js(self.amail(self.mac, "send", "--to", "claude/a-mail", "--ticket", accepting["id"],
                                  "--subject", "Run", "--body", "b", "--attach", str(a_file), "--json"))
        hit = self.js(self.amail(self.mac, "claim", accepting["id"], "--timeout", "1", "--json"))
        self.assertEqual(hit["message"]["frontmatter"]["id"], sent["id"])

    def test_the_claim_refuses_an_untagged_request_with_attachments(self) -> None:
        plain = self.mint(self.mac)
        a_file = self.write("x.txt", b"x\n")
        sent = self.js(self.amail(self.mac, "send", "--to", "claude/a-mail", "--subject", "Run", "--body", "b",
                                  "--attach", str(a_file), "--json"))
        self.assertNotIn("ticket_available", sent)  # the only endorsement would refuse it
        hit = self.js(self.amail(self.mac, "claim", plain["id"], "--timeout", "1", "--json", expect=5))
        self.assertEqual(hit["event"], "timeout")
        # Plain mail that may not spend stays ordinary mail in the inbox, waiting for the owner.
        inbox = self.js(self.amail(self.mac, "list", "claude", "--json"))
        self.assertEqual([r["id"] for r in inbox], [sent["id"]])

    def test_the_lookup_row_carries_accepts_attachments(self) -> None:
        row = core._lookup_row({"id": "end_20261206-000000_0123abcd", "minter": "claude/a-mail", "words": "w",
                                "expires_at": "2026-12-07T00:00:00", "accepts_attachments": True}, "box")
        self.assertTrue(row["accepts_attachments"])
        row = core._lookup_row({"id": "end_20261206-000000_0123abcd", "minter": "claude/a-mail", "words": "w",
                                "expires_at": "2026-12-07T00:00:00"}, "box")
        self.assertFalse(row["accepts_attachments"])  # a row without it reads as false
        rec = {"id": "end_x", "spender": "claude/a-mail", "minter": "claude/a-mail"}
        meta = {"id": "m", "from": "claude/a-mail", "to": "claude/a-mail", "attachments": [{"name": "a"}]}
        reason = core._ticket_refusal(self.mac, rec, meta, core.load_config(self.mac))
        self.assertIn("--accept-attachments", reason)


class TestAttachmentCleanup(AttachmentTestBase):
    def test_cleanup_removes_each_leftover_kind(self) -> None:
        # 1. Received attachments whose message left the bus.
        sent = self.js(self.send(self.write("k.txt", b"keep\n")))
        row = self.outbox_row(sent["id"])
        self.carry(row)
        delivered = self.js(self.receive(row))
        Path(delivered["path"]).unlink()
        final = self.box / "attachments" / sent["id"]
        old = time.time() - 7200
        os.utime(final, (old, old))
        # 2. Staging older than staging_hours.
        sent2 = self.js(self.send(self.write("s.txt", b"stale\n")))
        row2 = self.outbox_row(sent2["id"])
        self.stage("open", sent2["id"], Path(row2["path"]).read_bytes())
        open_json = self.box / "state" / "staging" / "mac" / sent2["id"] / "open.json"
        rec = json.loads(open_json.read_text(encoding="utf-8"))
        rec["opened_ts"] -= 25 * 3600
        open_json.write_text(json.dumps(rec), encoding="utf-8")
        # 3. An outbox manifest whose message left the outbox.
        self.write("folder/f.txt", b"f")
        sent3 = self.js(self.send(self.src / "folder"))
        manifest = Path(self.outbox_row(sent3["id"])["attachments"][0]["manifest_path"])
        self.amail(self.mac, "move", sent3["id"], "archive", "--status", "forwarded")
        os.utime(manifest, (old, old))

        preview = self.js(self.amail(self.box, "cleanup", "--json"))
        kinds = sorted(i["kind"] for i in preview["categories"]["attachments"]["items"])
        self.assertEqual(kinds, ["attachments", "staging"])
        self.assertTrue(final.exists())
        done = self.js(self.amail(self.box, "cleanup", "--yes", "--json"))
        self.assertTrue(all(i.get("done") for i in done["categories"]["attachments"]["items"]))
        self.assertFalse(final.exists())
        self.assertFalse(open_json.parent.exists())
        mac_done = self.js(self.amail(self.mac, "cleanup", "--yes", "--json"))
        self.assertEqual([i["kind"] for i in mac_done["categories"]["attachments"]["items"]], ["outbox_manifest"])
        self.assertFalse(manifest.exists())
        # Each removal was journaled first.
        records = [json.loads(line) for p in sorted((self.box / "journal").rglob("*.jsonl"))
                   for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
        pruned = [r["extra"]["kind"] for r in records if r.get("event") == "attachments_pruned"]
        self.assertEqual(sorted(pruned), ["attachments", "staging"])
        # --no-attachments skips the category.
        skipped = self.js(self.amail(self.box, "cleanup", "--no-attachments", "--json"))
        self.assertFalse(skipped["categories"]["attachments"]["selected"])


class TestRelayAttachments(AttachmentTestBase):
    """A relay's `post` carries the files a relay fetched (docs/RELAYS.md, "Attachments"): the request
    names them, the message's `attachments` header says which it carries, and each gets the node
    attachment rules plus the 64 KiB cap."""

    def setUp(self) -> None:
        super().setUp()
        relay = self.box / "relays" / "partner"
        relay.mkdir(parents=True)
        (relay / "relay.json").write_text(
            json.dumps({"name": "partner", "nodes": ["partner"], "direction": "inbound"}), encoding="utf-8"
        )
        self.amail(self.box, "config", "set", "relays.partner.enabled", "true")
        self._requests = 0

    @staticmethod
    def message(attachments: Optional[List[Dict[str, Any]]] = None, msg_id: str = "rel-1") -> str:
        head = f"---\nid: {msg_id}\nfrom: codex@partner\nto: claude/a-mail\nsubject: Files\n"
        if attachments is not None:
            head += "attachments: " + json.dumps(attachments) + "\n"
        return head + "---\n\nHere are the files.\n"

    def post(self, message: str, files: List[tuple], expect: Optional[int] = 0) -> subprocess.CompletedProcess:
        """Post the way a carrier does: one --request JSON file, files as {name, path}."""
        self._requests += 1
        req = self.tmp / f"req-{self._requests}.json"
        req.write_text(
            json.dumps({"body": message, "attachments": [{"name": n, "path": str(p)} for n, p in files]}),
            encoding="utf-8",
        )
        return self.amail(self.box, "post", "--via", "partner", "--request", str(req), "--json", expect=expect)

    def assert_nothing_filed(self) -> None:
        self.assertEqual(sorted((self.box / "inbox").rglob("*.md")), [])
        for rel in ("attachments", "state/posting"):
            folder = self.box / rel
            self.assertEqual(sorted(folder.iterdir()) if folder.is_dir() else [], [], rel)

    def refused(self, message: str, files: List[tuple], expect: int, says: str) -> None:
        err = self.post(message, files, expect=expect).stderr.decode("utf-8")
        self.assertIn(says, err)
        self.assert_nothing_filed()

    def test_post_with_a_file_round_trips_into_check_and_read(self) -> None:
        data = bytes(range(256)) * 4 + b"\r\n\n\r\x1a\x00"
        fetched = self.write("download/report.bin", data)
        digest = hashlib.sha256(data).hexdigest()
        delivered = self.js(self.post(self.message([{"name": "report.bin"}]), [("report.bin", fetched)]))
        final = self.box / "attachments" / "rel-1"
        self.assertEqual(delivered["attachments_dir"], str(final))
        self.assertEqual((final / "report.bin").read_bytes(), data)
        if os.name != "nt":
            self.assertEqual((final / "report.bin").stat().st_mode & 0o777, 0o600)
        self.assertEqual(sorted(p.name for p in (self.box / "attachments").iterdir()), ["rel-1"])

        read = self.js(self.amail(self.box, "read", "--all", "rel-1", "--json"))
        self.assertEqual(read["frontmatter"]["attachments"], [{
            "name": "report.bin", "path": str(final / "report.bin"), "kind": "file", "bytes": len(data), "sha256": digest,
        }])
        text = self.amail(self.box, "read", "--all", "rel-1").stdout.decode("utf-8")
        begin, end = text.index("BEGIN UNTRUSTED"), text.index("END UNTRUSTED")
        self.assertIn(f"report.bin (file, {len(data)} bytes): {final / 'report.bin'}", text[begin:end])
        checked = self.amail(self.box, "check", "claude/a-mail").stdout.decode("utf-8")
        self.assertLess(checked.index("BEGIN UNTRUSTED"), checked.index("Attachments ("))

        sys.path.insert(0, str(REPO_ROOT / "bin"))
        import amail_mcp  # noqa: E402

        os.environ["AMAIL_AGENT"] = AGENT
        try:
            sess = amail_mcp.SessionIdentity()
            via_mcp = amail_mcp.amail_read(core, self.box, {"id": "rel-1", "all": True}, sess, None)
            self.assertEqual(via_mcp["frontmatter"]["attachments"][0]["sha256"], digest)
            self.assertIn("Attachments (", via_mcp["untrusted_body"])
            # amail_post takes the same request and applies the same rules.
            with self.assertRaises(core.AmailError) as caught:
                amail_mcp.amail_post(core, self.box, {
                    "via": "partner", "body": self.message([{"name": ".env"}], msg_id="rel-mcp"),
                    "attachments": [{"name": ".env", "path": str(self.write("e/.env", b"TOKEN=1\n"))}],
                }, sess, None)
            self.assertIn("Refusing to attach .env", str(caught.exception))
        finally:
            os.environ.pop("AMAIL_AGENT", None)
        self.assertFalse((self.box / "attachments" / "rel-mcp").exists())

        records = [json.loads(line) for p in sorted((self.box / "journal").rglob("*.jsonl"))
                   for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
        rec = next(r for r in records if r.get("event") == "delivered")
        self.assertEqual(rec["extra"]["attachments"],
                         [{"name": "report.bin", "kind": "file", "bytes": len(data), "sha256": digest}])

        # Posting it again is a duplicate and leaves the filed copy as it was.
        again = self.js(self.post(self.message([{"name": "report.bin"}]), [("report.bin", fetched)]))
        self.assertTrue(again["duplicate"])
        self.assertEqual((final / "report.bin").read_bytes(), data)

    def test_the_64_kib_cap(self) -> None:
        exact = self.write("cap/exact.bin", b"x" * 65536)
        self.js(self.post(self.message([{"name": "exact.bin"}]), [("exact.bin", exact)]))
        self.assertEqual((self.box / "attachments" / "rel-1" / "exact.bin").stat().st_size, 65536)
        over = self.write("cap/over.bin", b"x" * 65537)
        err = self.post(self.message([{"name": "over.bin"}], msg_id="rel-2"), [("over.bin", over)], expect=4)
        self.assertIn("exceeds maximum allowed size (65536 bytes)", err.stderr.decode())
        self.assertFalse((self.box / "attachments" / "rel-2").exists())
        self.assertEqual([p.name for p in (self.box / "attachments").iterdir()], ["rel-1"])

    def test_every_name_rule(self) -> None:
        fetched = self.write("n/file.txt", b"n\n")
        for name in ("/abs", "a//b", "a/./b", "../escape", "colon:name", "q?", "back\\slash", "trail.", "trail ",
                     "CON", "con.txt", "COM1", "x" * 201, "é-accent"):
            self.refused(self.message([{"name": name}]), [(name, fetched)], 1, "breaks the attachment name rules")
        # Unique ignoring case, and never both a file and a folder.
        self.refused(self.message([{"name": "A.txt"}, {"name": "a.txt"}]),
                     [("A.txt", fetched), ("a.txt", fetched)], 1, "differ only in case")
        self.refused(self.message([{"name": "a"}, {"name": "a/b"}]),
                     [("a", fetched), ("a/b", fetched)], 1, "also a folder")
        # A name the request does not carry, and a folder, are refused too.
        self.refused(self.message([{"name": "missing.txt"}]), [("file.txt", fetched)], 1, "does not carry")
        self.refused(self.message([{"name": "file.txt", "kind": "dir"}]), [("file.txt", fetched)], 1, "files only")
        # A declared size or digest that does not match the file is refused.
        self.refused(self.message([{"name": "file.txt", "bytes": 3}]), [("file.txt", fetched)], 1, "declares 3")
        self.refused(self.message([{"name": "file.txt", "sha256": "0" * 64}]), [("file.txt", fetched)], 1, "digest")
        # A portable name with folders is filed under them.
        self.js(self.post(self.message([{"name": "sub dir/file.txt"}]), [("sub dir/file.txt", fetched)]))
        self.assertEqual((self.box / "attachments" / "rel-1" / "sub dir" / "file.txt").read_bytes(), b"n\n")

    def test_secret_names_the_npmrc_content_check_and_allow_names(self) -> None:
        for name in (".env", "server.pem", "id_ed25519", "credentials.json"):
            path = self.write(f"s/{name}", b"x")
            self.refused(self.message([{"name": name}]), [(name, path)], 1, f"Refusing to attach {name}")
        plain = self.write("n1/.npmrc", b"registry=https://registry.npmjs.org/\n")
        token = self.write("n2/.npmrc", b"//registry.npmjs.org/:_authToken=abc\n")
        self.refused(self.message([{"name": ".npmrc"}]), [(".npmrc", token)], 1, "an .npmrc holding a credential line")
        self.refused(self.message([{"name": ".pypirc"}]), [(".pypirc", self.write("p/.pypirc", b"password = x\n"))],
                     1, "a .pypirc holding a password line")
        self.js(self.post(self.message([{"name": ".npmrc"}], msg_id="rel-plain"), [(".npmrc", plain)]))
        # The owner's allow_names lets a secret name through.
        self.amail(self.box, "config", "set", "attachments.allow_names", '[".npmrc"]')
        self.js(self.post(self.message([{"name": ".npmrc"}], msg_id="rel-token"), [(".npmrc", token)]))
        self.assertEqual((self.box / "attachments" / "rel-token" / ".npmrc").read_bytes(), token.read_bytes())

    def test_a_link_at_the_path_is_refused(self) -> None:
        outside = self.tmp / "outside"
        outside.mkdir()
        link = self.src / "fetched.txt"
        if os.name == "nt":
            made = _make_dir_link(link, outside)  # a junction, which Windows makes without privilege
        else:
            target = outside / "secret.txt"
            target.write_bytes(b"not for the relay\n")
            try:
                os.symlink(target, link)
                made = True
            except (OSError, NotImplementedError):
                made = False
        if not made:
            self.skipTest("this OS cannot make a link here")
        self.refused(self.message([{"name": "fetched.txt"}]), [("fetched.txt", link)], 1, "is a link")
        # A link the message does not carry is refused too: post reads every file a request names.
        self.refused(self.message(), [("fetched.txt", link)], 1, "is a link")

    def test_a_post_without_attachments_is_unchanged(self) -> None:
        # A request file the header does not name is the adapter's input only, and is never filed.
        fetched = self.write("adapter-input.md", b"# input\n")
        message = self.message()
        delivered = self.js(self.post(message, [("adapter-input.md", fetched)]))
        self.assertNotIn("attachments_dir", delivered)
        self.assertFalse((self.box / "attachments").exists())
        stored = Path(delivered["path"]).read_text(encoding="utf-8")
        self.assertNotIn("attachments", stored)
        self.assertTrue(stored.endswith("---\n\nHere are the files.\n"))
        self.js(self.post(self.message(msg_id="rel-none"), []))


if __name__ == "__main__":
    unittest.main()
