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



CODEX_CONFIG = """model = "gpt-5"

[hooks]
[[hooks.SessionStart]]
matcher = 'startup'

[[hooks.SessionStart.hooks]]
command = '/opt/tool hook'
type = 'command'

[mcp_servers.other]
command = "other"
"""


class CodexConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.toml"
        # Bytes, not write_text: Windows would turn each newline into CRLF.
        self.path.write_bytes(CODEX_CONFIG.encode("utf-8"))

    def tearDown(self):
        self.tmp.cleanup()

    def set_all(self, *extra):
        amail_json_cfg.main(["set-codex", str(self.path), "--mcp-cmd", "/u/.a-mail/bin/amail",
                             "--hook-cmd", "/u/.a-mail/bin/amail", "--sandbox-write", "/u/.a-mail", *extra])

    def outline(self):
        return amail_json_cfg._parse_toml(self.path.read_text(encoding="utf-8"), self.path)

    def test_block_is_appended_once_and_removed_byte_for_byte(self):
        self.set_all()
        once = self.path.read_bytes()
        self.set_all()
        self.assertEqual(self.path.read_bytes(), once)
        text = once.decode("utf-8")
        self.assertTrue(text.startswith(CODEX_CONFIG))
        self.assertIn('command = "/u/.a-mail/bin/amail hook-check codex --format codex"', text)
        self.assertIn('writable_roots = ["/u/.a-mail"]', text)
        self.assertIn('AMAIL_DEFAULT_AGENT = "codex"', text)
        try:
            import tomllib
        except ImportError:
            tomllib = None
        if tomllib:
            data = tomllib.loads(text)
            self.assertEqual(sorted(data["mcp_servers"]), ["a-mail", "other"])
            self.assertEqual(len(data["hooks"]["SessionStart"]), 2)
            self.assertEqual(data["mcp_servers"]["a-mail"]["args"], ["mcp"])
        self.assertTrue(Path(f"{self.path}.a-mail.bak").exists())
        amail_json_cfg.main(["unset-codex", str(self.path)])
        self.assertEqual(self.path.read_bytes(), CODEX_CONFIG.encode("utf-8"))

    def test_a_crlf_file_gets_a_crlf_block_and_is_restored_byte_for_byte(self):
        crlf = CODEX_CONFIG.replace("\n", "\r\n").encode("utf-8")
        self.path.write_bytes(crlf)
        self.set_all()
        written = self.path.read_bytes()
        self.assertTrue(written.startswith(crlf))
        self.assertNotIn(b"\n", written.replace(b"\r\n", b""))
        self.set_all()
        self.assertEqual(self.path.read_bytes(), written)
        amail_json_cfg.main(["unset-codex", str(self.path)])
        self.assertEqual(self.path.read_bytes(), crlf)

    def test_a_smaller_install_rewrites_the_block_with_only_its_parts(self):
        self.set_all()
        amail_json_cfg.main(["set-codex", str(self.path), "--hook-cmd", "/u/.a-mail/bin/amail"])
        text = self.path.read_text(encoding="utf-8")
        self.assertEqual(text.count(amail_json_cfg.CODEX_BLOCK_START), 1)
        self.assertNotIn("mcp_servers.a-mail", text)
        self.assertNotIn("writable_roots", text)
        self.assertIn("hook-check codex", text)

    def test_parts_the_user_set_outside_the_block_are_skipped(self):
        self.path.write_bytes((CODEX_CONFIG + '\n[mcp_servers.a-mail]\ncommand = "mine"\n\n'
                               "[sandbox_workspace_write]\nnetwork_access = true\n").encode("utf-8"))
        self.set_all()
        text = self.path.read_text(encoding="utf-8")
        self.assertEqual(text.count("[mcp_servers.a-mail]"), 1)
        self.assertEqual(text.count("[sandbox_workspace_write]"), 1)
        self.assertIn("hook-check codex", text)

    def test_outline_finds_the_tables_without_tomllib(self):
        found = amail_json_cfg._toml_outline(
            "sandbox_workspace_write.network_access = true\n[mcp_servers.\"a-mail\"]\ncommand = 'x'\n"
        )
        self.assertIn("sandbox_workspace_write", found)
        self.assertIn("a-mail", found["mcp_servers"])
        self.assertEqual(amail_json_cfg._toml_outline(CODEX_CONFIG), {})

    def test_windows_paths_are_quoted_and_the_script_follows_the_interpreter(self):
        amail_json_cfg.main(["set-codex", str(self.path), "--mcp-cmd", "C:/Python/python.exe",
                             "--script", "C:/Users/Jane Doe/a-mail/bin/amail",
                             "--hook-cmd", "C:/Users/Jane Doe/.a-mail/bin/amail"])
        text = self.path.read_text(encoding="utf-8")
        self.assertIn('args = ["C:/Users/Jane Doe/a-mail/bin/amail", "mcp"]', text)
        self.assertIn('command = "\\"C:/Users/Jane Doe/.a-mail/bin/amail\\" hook-check codex --format codex"', text)

    def test_unset_without_a_block_or_a_file_changes_nothing(self):
        before = self.path.read_bytes()
        amail_json_cfg.main(["unset-codex", str(self.path)])
        self.assertEqual(self.path.read_bytes(), before)
        amail_json_cfg.main(["unset-codex", str(Path(self.tmp.name) / "missing.toml")])
        self.assertFalse((Path(self.tmp.name) / "missing.toml").exists())


if __name__ == "__main__":
    unittest.main()
