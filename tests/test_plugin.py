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

    def test_the_skill_body_fits_antigravitys_limit(self) -> None:
        # Antigravity loads only the first 24,000 bytes of a skill's body (after the frontmatter), and
        # `agy plugin validate --strict` fails past it. Detail belongs in references/.
        text = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        body = text.split("\n---\n", 1)[1]
        self.assertLessEqual(len(body.encode("utf-8")), 24000)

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


if __name__ == "__main__":
    unittest.main()
