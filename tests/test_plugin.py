"""The plugin bundle in plugin/: its copies match the repository, its manifests agree, and the
commands its MCP entries and hooks run work from the plugin folder alone."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN = REPO_ROOT / "plugin"
MANIFESTS = [".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json", ".codex-plugin/plugin.json"]
MCP_FILES = {"claude-mcp.json": "${CLAUDE_PLUGIN_ROOT}", ".codex-mcp.json": "${PLUGIN_ROOT}", "mcp_config.json": "${PLUGIN_ROOT}"}


class PluginBundleTests(unittest.TestCase):
    def test_copies_and_versions_match_the_repository(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "packaging" / "build_plugin.py"), "--check"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_manifests_agree(self) -> None:
        version = re.search(r'^VERSION = "([^"]+)"', (REPO_ROOT / "bin" / "amail").read_text(encoding="utf-8"), re.M).group(1)
        for name in MANIFESTS:
            data = json.loads((PLUGIN / name).read_text(encoding="utf-8"))
            self.assertEqual(data["name"], "a-mail", name)
            self.assertEqual(data["version"], version, name)
            self.assertTrue(data["description"], name)
        codex = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
        for field in ("mcpServers", "hooks", "skills"):
            self.assertTrue((PLUGIN / codex[field]).exists(), field)
        logo = json.loads((PLUGIN / ".antigravity-plugin" / "plugin.json").read_text(encoding="utf-8"))["logo"]
        self.assertTrue((PLUGIN / logo).is_file(), logo)

    def test_every_skill_body_fits_antigravitys_limit(self) -> None:
        # Antigravity loads only the first 24,000 bytes of a skill's body (after the frontmatter), and
        # `agy plugin validate --strict` fails past it. Detail belongs in references/. Each file is read
        # as bytes, so a CRLF checkout is measured with its carriage returns, as Antigravity sees it.
        skills = sorted(p for p in REPO_ROOT.rglob("SKILL.md")
                        if not any(part.startswith(".") for part in p.relative_to(REPO_ROOT).parts))
        for required in ("skills/a-mail/SKILL.md", "relays/gmail/a-mail-relay/SKILL.md"):
            self.assertIn(REPO_ROOT / required, skills)
        for path in skills:
            with self.subTest(path=str(path.relative_to(REPO_ROOT))):
                body = re.split(rb"\r?\n---\r?\n", path.read_bytes(), maxsplit=1)[1]
                self.assertLessEqual(len(body), 24000)

    def test_every_command_runs_a_file_inside_the_plugin(self) -> None:
        for name, root_var in MCP_FILES.items():
            server = json.loads((PLUGIN / name).read_text(encoding="utf-8"))["mcpServers"]["a-mail"]
            self.assertEqual(server["command"], "python3", name)
            self.assertEqual(server["args"], [f"{root_var}/lib/amail", "mcp"], name)
        hook_files = {
            "hooks/claude.json": ("${CLAUDE_PLUGIN_ROOT}", lambda d: d["hooks"]["SessionStart"][0]["hooks"]),
            "hooks/codex.json": ("${PLUGIN_ROOT}", lambda d: d["hooks"]["SessionStart"][0]["hooks"]),
            "hooks.json": ("./", lambda d: d["a-mail-inbox"]["SessionStart"]),
        }
        for name, (root_var, entries) in hook_files.items():
            for hook in entries(json.loads((PLUGIN / name).read_text(encoding="utf-8"))):
                self.assertIn("./lib/amail" if root_var == "./" else f'"{root_var}/lib/amail"', hook["command"], name)
                self.assertIn(" hook-check ", hook["command"], name)

    def test_the_plugin_runs_on_an_empty_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, AMAIL_HOME=str(Path(tmp) / "home"), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
            amail = [sys.executable, str(PLUGIN / "lib" / "amail")]
            for harness in ("claude", "codex", "antigravity"):
                proc = subprocess.run(
                    amail + ["hook-check", harness, "--format", harness],
                    capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(PLUGIN), timeout=60,
                )
                self.assertEqual(proc.returncode, 0, harness + proc.stderr)
            requests = "\n".join(
                json.dumps(r)
                for r in (
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "claude-code"}}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                )
            ) + "\n"
            proc = subprocess.run(
                amail + ["mcp"], input=requests, capture_output=True, text=True, encoding="utf-8",
                env=dict(env, AMAIL_DEFAULT_AGENT="claude"), timeout=60,
            )
            replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "a-mail")
            self.assertGreater(len(replies[1]["result"]["tools"]), 10)


class PluginTransportTests(unittest.TestCase):
    """A plugin-only install has no `amail setup`, so the plugin records itself in state/install.json
    for a transport to start, and a send to another node says when no transport is running."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.env = dict(os.environ, AMAIL_HOME=str(self.home), HOME=self.tmp.name, PYTHONUTF8="1",
                        PYTHONDONTWRITEBYTECODE="1")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_amail(self, *args: str, program=None) -> subprocess.CompletedProcess:
        return subprocess.run(
            (program or [sys.executable, str(PLUGIN / "lib" / "amail")]) + list(args),
            capture_output=True, text=True, encoding="utf-8", env=self.env, timeout=60,
        )

    def send_remote(self) -> dict:
        proc = self.run_amail("send", "--from", "claude/p", "--to", "claude/p@beta", "--subject", "x",
                              "--body", "hi", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def record(self) -> dict:
        return json.loads((self.home / "state" / "install.json").read_text(encoding="utf-8"))

    def test_a_first_send_records_the_plugin_for_a_transport(self) -> None:
        self.send_remote()
        record = self.record()
        self.assertEqual(record["source"], "plugin")
        self.assertEqual(Path(record["cli"]), (PLUGIN / "lib" / "amail").resolve())
        self.assertTrue(Path(record["python"]).is_absolute())
        # A transport starts a-mail from the record alone and takes the outbox lease.
        proc = self.run_amail("transport", "take", "--name", "izakaya", "--json",
                              program=[record["python"], record["cli"]])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["granted"])

    def test_a_send_says_when_no_transport_holds_the_lease(self) -> None:
        result = self.send_remote()
        self.assertTrue(result["waiting_for_transport"])
        self.assertIn("outbox/beta/", result["notice"])
        self.run_amail("transport", "take", "--name", "izakaya")
        result = self.send_remote()
        self.assertNotIn("waiting_for_transport", result)
        self.assertNotIn("notice", result)

    def test_a_setup_record_is_left_alone(self) -> None:
        (self.home / "state").mkdir(parents=True)
        setup_record = {"source": "uv", "python": "/x/python", "cli": "/x/cli.py", "version": "0.13.5"}
        (self.home / "state" / "install.json").write_text(json.dumps(setup_record), encoding="utf-8")
        self.send_remote()
        self.assertEqual(self.record(), setup_record)

    def test_an_unchanged_record_is_not_rewritten(self) -> None:
        self.send_remote()
        first = (self.home / "state" / "install.json").read_text(encoding="utf-8")
        self.run_amail("list", "--all")
        self.assertEqual((self.home / "state" / "install.json").read_text(encoding="utf-8"), first)

    def test_a_stale_plugin_path_is_refreshed(self) -> None:
        (self.home / "state").mkdir(parents=True)
        old = {"source": "plugin", "python": "/gone/python", "cli": "/plugins/a-mail/0.13.0/lib/amail",
               "version": "0.13.0", "launcher": None}
        (self.home / "state" / "install.json").write_text(json.dumps(old), encoding="utf-8")
        self.run_amail("list", "--all")
        self.assertEqual(Path(self.record()["cli"]), (PLUGIN / "lib" / "amail").resolve())

    def test_update_sends_the_user_to_the_plugin_manager(self) -> None:
        self.send_remote()
        proc = self.run_amail("update", "--dry-run")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("plugin manager", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
