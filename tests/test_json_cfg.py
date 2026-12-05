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

    def test_t3_code_pins_the_ui_and_leaves_the_harness_to_detection(self):
        # T3 Code runs Claude, Codex, and Antigravity sessions, so no default harness is set.
        amail_json_cfg.main(["set-mcp", str(self.path), "/home/u/.a-mail/bin/amail", "-", "--ui", "t3"])
        self.assertEqual(
            self.servers()["a-mail"],
            {"command": "/home/u/.a-mail/bin/amail", "args": ["mcp"], "env": {"AMAIL_UI": "t3"}},
        )

    def test_a_second_install_changes_nothing(self):
        argv = ["set-mcp", str(self.path), "C:/Python312/python.exe", "claude", "--script", "C:/src/a-mail/bin/amail"]
        amail_json_cfg.main(argv)
        before = self.path.read_bytes()
        amail_json_cfg.main(argv)
        self.assertEqual(self.path.read_bytes(), before)


class HookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.claude_settings = Path(self.tmp.name) / "settings.json"
        self.agy_hooks = Path(self.tmp.name) / "hooks.json"
        self.claude_settings.write_text(
            json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo existing"}]}]}}),
            encoding="utf-8",
        )
        self.agy_hooks.write_text(json.dumps({"existing": {"Stop": []}}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def claude_cmds(self):
        data = json.loads(self.claude_settings.read_text(encoding="utf-8"))
        return [h["command"] for e in data.get("hooks", {}).get("SessionStart", []) for h in e.get("hooks", [])]

    def test_unix_hook_stays_unquoted_when_no_spaces(self):
        amail_json_cfg.main(["set-claude-hook", str(self.claude_settings), "/home/u/.a-mail/bin/amail"])
        self.assertIn("/home/u/.a-mail/bin/amail hook-check claude --format claude", self.claude_cmds())
        amail_json_cfg.main(["unset-claude-hook", str(self.claude_settings)])
        self.assertEqual(self.claude_cmds(), ["echo existing"])

    def test_sandbox_write_merges_once_and_unsets_only_its_own_entry(self):
        data = json.loads(self.claude_settings.read_text(encoding="utf-8"))
        data["sandbox"] = {"filesystem": {"allowWrite": ["~/.kube"]}, "network": {"allowLocalBinding": True}}
        self.claude_settings.write_text(json.dumps(data), encoding="utf-8")
        for _ in range(2):
            amail_json_cfg.main(["set-claude-sandbox-write", str(self.claude_settings), "~/.a-mail"])
        sandbox = json.loads(self.claude_settings.read_text(encoding="utf-8"))["sandbox"]
        self.assertEqual(sandbox["filesystem"]["allowWrite"], ["~/.kube", "~/.a-mail"])
        self.assertEqual(sandbox["network"], {"allowLocalBinding": True})
        self.assertEqual(self.claude_cmds(), ["echo existing"])
        amail_json_cfg.main(["unset-claude-sandbox-write", str(self.claude_settings), "~/.a-mail"])
        sandbox = json.loads(self.claude_settings.read_text(encoding="utf-8"))["sandbox"]
        self.assertEqual(sandbox["filesystem"]["allowWrite"], ["~/.kube"])

    def test_windows_and_space_paths_are_quoted_and_unset_cleanly(self):
        for cmd_path in (
            "C:/Users/alice/.a-mail/bin/amail",
            "C:/Users/Jane Doe/.a-mail/bin/amail",
            "/Users/Jane Doe/.a-mail/bin/amail",
        ):
            with self.subTest(cmd_path=cmd_path):
                amail_json_cfg.main(["set-claude-hook", str(self.claude_settings), cmd_path])
                expected_claude = f'"{cmd_path}" hook-check claude --format claude'
                self.assertEqual(self.claude_cmds(), ["echo existing", expected_claude])

                # Idempotent on re-run
                before = self.claude_settings.read_bytes()
                amail_json_cfg.main(["set-claude-hook", str(self.claude_settings), cmd_path])
                self.assertEqual(self.claude_settings.read_bytes(), before)

                amail_json_cfg.main(["set-agy-hook", str(self.agy_hooks), cmd_path])
                agy = json.loads(self.agy_hooks.read_text(encoding="utf-8"))
                self.assertEqual(
                    agy["a-mail-inbox"]["SessionStart"][0]["command"],
                    f'"{cmd_path}" hook-check antigravity --format antigravity',
                )

                amail_json_cfg.main(["unset-claude-hook", str(self.claude_settings)])
                self.assertEqual(self.claude_cmds(), ["echo existing"])
                amail_json_cfg.main(["unset-agy-hook", str(self.agy_hooks)])
                agy = json.loads(self.agy_hooks.read_text(encoding="utf-8"))
                self.assertNotIn("a-mail-inbox", agy)
                self.assertIn("existing", agy)

    def test_set_claude_hook_upgrades_legacy_unquoted_windows_entry(self):
        self.claude_settings.write_text(
            json.dumps(
                {
                    "hooks": {
                        "SessionStart": [
                            {"hooks": [{"type": "command", "command": "C:/Users/alice/.a-mail/bin/amail hook-check claude --format claude"}]}
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )
        amail_json_cfg.main(["set-claude-hook", str(self.claude_settings), "C:/Users/alice/.a-mail/bin/amail"])
        self.assertEqual(
            self.claude_cmds(),
            ['"C:/Users/alice/.a-mail/bin/amail" hook-check claude --format claude'],
        )


if __name__ == "__main__":
    unittest.main()
