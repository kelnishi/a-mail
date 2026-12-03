"""Unit tests for bin/amail_json_cfg.py's MCP entry, as install.sh writes it on each platform."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "bin" / "amail_json_cfg.py"
spec = importlib.util.spec_from_file_location("amail_json_cfg", HELPER)
amail_json_cfg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(amail_json_cfg)


class SetMcpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "claude.json"
        self.path.write_text(json.dumps({"mcpServers": {"other": {"command": "true"}}}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def servers(self):
        return json.loads(self.path.read_text(encoding="utf-8"))["mcpServers"]

    def test_launcher_runs_the_server_on_macos_and_linux(self):
        amail_json_cfg.main(["set-mcp", str(self.path), "/home/u/.a-mail/bin/amail", "claude", "--stdio-type"])
        self.assertEqual(
            self.servers()["a-mail"],
            {"type": "stdio", "command": "/home/u/.a-mail/bin/amail", "args": ["mcp"], "env": {"AMAIL_DEFAULT_AGENT": "claude"}},
        )
        self.assertIn("other", self.servers())

    def test_interpreter_and_script_on_windows(self):
        # A Windows harness starts a program, not a sh launcher: Python is the command and the CLI its first argument.
        amail_json_cfg.main(["set-mcp", str(self.path), "C:/Python312/python.exe", "claude", "--stdio-type", "--script", "C:/src/a-mail/bin/amail"])
        entry = self.servers()["a-mail"]
        self.assertEqual(entry["command"], "C:/Python312/python.exe")
        self.assertEqual(entry["args"], ["C:/src/a-mail/bin/amail", "mcp"])
        self.assertEqual(entry["env"], {"AMAIL_DEFAULT_AGENT": "claude"})

    def test_a_second_install_changes_nothing(self):
        argv = ["set-mcp", str(self.path), "C:/Python312/python.exe", "claude", "--script", "C:/src/a-mail/bin/amail"]
        amail_json_cfg.main(argv)
        before = self.path.read_bytes()
        amail_json_cfg.main(argv)
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
