#!/usr/bin/env python3
"""Tests for `amail setup` and `amail uninstall`: install-source detection, the launcher, the setup
record and `--from-record`, idempotence, dry runs, and a clean uninstall. Every run uses a temporary
HOME and a-mail home; none touches the real ones."""

from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / "skills" / "a-mail"
AMAIL_BIN = REPO_ROOT / "bin" / "amail"

_loader = importlib.machinery.SourceFileLoader("amail_setup_under_test", str(AMAIL_BIN))
_spec = importlib.util.spec_from_loader("amail_setup_under_test", _loader)
amail = importlib.util.module_from_spec(_spec)
_loader.exec_module(amail)


class InstallSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.assets = self.root / "assets"  # a folder with no .git
        self.assets.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def detect(self, cli: Path, prefix: Path) -> str:
        return amail.detect_install_source(cli, prefix, self.assets)

    def test_brew_cellar_path_becomes_its_opt_link(self) -> None:
        site = "libexec/lib/python3.12/site-packages/amail/cli.py"
        cli = self.root / "Cellar" / "a-mail" / "0.13.0" / site
        prefix = self.root / "Cellar" / "a-mail" / "0.13.0" / "libexec"
        self.assertEqual(self.detect(cli, prefix), "brew")
        # Without the opt link the path is kept, since rewriting it would name nothing.
        self.assertEqual(amail.stable_install_path(cli.as_posix()), cli.as_posix())
        (self.root / "opt" / "a-mail").mkdir(parents=True)  # Homebrew's link; a folder stands in for it
        self.assertEqual(amail.stable_install_path(cli.as_posix()), (self.root / "opt" / "a-mail" / site).as_posix())
        # Python from another formula's Cellar folder moves to that formula's opt link too.
        python = self.root / "Cellar" / "python@3.12" / "3.12.8" / "bin" / "python3.12"
        (self.root / "opt" / "python@3.12").mkdir()
        self.assertEqual(
            amail.stable_install_path(python.as_posix()), (self.root / "opt" / "python@3.12" / "bin" / "python3.12").as_posix()
        )

    def test_brew_opt_path_needs_a_cellar_beside_it(self) -> None:
        cli = self.root / "opt" / "a-mail" / "libexec" / "lib" / "python3.12" / "site-packages" / "amail" / "cli.py"
        self.assertEqual(self.detect(cli, self.root / "venv"), "pip")
        (self.root / "Cellar").mkdir()
        self.assertEqual(self.detect(cli, self.root / "venv"), "brew")

    def test_other_paths_are_unchanged(self) -> None:
        for path in ("/usr/lib/python3/site-packages/amail/cli.py", "/home/u/src/a-mail/bin/amail"):
            self.assertEqual(amail.stable_install_path(path), path)

    def test_pipx(self) -> None:
        prefix = self.root / "venvs" / "a-mail-agents"
        prefix.mkdir(parents=True)
        cli = prefix / "lib" / "python3.12" / "site-packages" / "amail" / "cli.py"
        self.assertEqual(self.detect(cli, prefix), "pip")
        (prefix / "pipx_metadata.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.detect(cli, prefix), "pipx")
        default = Path("/home/u/.local/share/pipx/venvs/a-mail-agents")
        self.assertEqual(self.detect(default / "lib" / "amail" / "cli.py", default), "pipx")

    def test_uv_tool(self) -> None:
        prefix = self.root / "tools" / "a-mail-agents"
        prefix.mkdir(parents=True)
        (prefix / "uv-receipt.toml").write_text("", encoding="utf-8")
        self.assertEqual(self.detect(prefix / "lib" / "amail" / "cli.py", prefix), "uv")
        default = Path("/home/u/.local/share/uv/tools/a-mail-agents")
        self.assertEqual(self.detect(default / "lib" / "amail" / "cli.py", default), "uv")

    def test_git_checkout_archive_and_plain_pip(self) -> None:
        cli = self.assets / "bin" / "amail"
        self.assertEqual(self.detect(cli, self.root / "python"), "archive")  # an unpacked release
        site = self.root / "python" / "lib" / "python3.12" / "site-packages" / "amail" / "cli.py"
        self.assertEqual(self.detect(site, self.root / "python"), "pip")
        (self.assets / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")  # a worktree's .git is a file
        self.assertEqual(self.detect(cli, self.root / "python"), "git")


class LauncherTextTests(unittest.TestCase):
    def test_sh_launcher_quotes_paths(self) -> None:
        text = amail.launcher_sh_text("/opt/homebrew/opt/a-mail/libexec/bin/python", "/Users/me/my apps/amail/cli.py")
        self.assertEqual(
            text,
            "#!/bin/sh\nexec /opt/homebrew/opt/a-mail/libexec/bin/python '/Users/me/my apps/amail/cli.py' \"$@\"\n",
        )

    def test_cmd_launcher(self) -> None:
        text = amail.launcher_cmd_text("C:/Python312/python.exe", "C:/src/a-mail/bin/amail")
        self.assertEqual(text, '@"C:\\Python312\\python.exe" "C:\\src\\a-mail\\bin\\amail" %*\r\n')


class LinkTargetTests(unittest.TestCase):
    # Windows reports a symlink's target with the extended-length prefix; setup compares the target
    # with the path it links to, so a second run would relink every skill without stripping it.
    def test_windows_prefixes_are_stripped(self) -> None:
        cases = {
            "\\\\?\\C:\\Users\\u\\.a-mail\\share\\SKILL.md": "C:\\Users\\u\\.a-mail\\share\\SKILL.md",
            "\\??\\C:\\x\\SKILL.md": "C:\\x\\SKILL.md",
            "\\\\?\\UNC\\server\\share\\SKILL.md": "\\\\server\\share\\SKILL.md",
            "/Users/u/.a-mail/share/SKILL.md": "/Users/u/.a-mail/share/SKILL.md",
        }
        for raw, expected in cases.items():
            with mock.patch.object(amail.os, "readlink", return_value=raw):
                self.assertEqual(amail.link_target(Path("ignored")), expected, raw)


class SetupRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.user_home = self.root / "home"
        self.home = self.user_home / ".a-mail"
        for d in (".claude", ".gemini/config", ".t3/userdata"):
            (self.user_home / d).mkdir(parents=True)
        (self.user_home / ".claude" / "settings.json").write_text(
            json.dumps({"theme": "dark", "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo existing"}]}]}}),
            encoding="utf-8",
        )
        (self.user_home / ".claude.json").write_text(json.dumps({"mcpServers": {"other": {"command": "true"}}}), encoding="utf-8")
        (self.user_home / ".codex").mkdir()
        self.codex_user_text = 'model = "gpt-5"\n\n[profiles.fast]\nmodel = "gpt-5-mini"\n'
        (self.user_home / ".codex" / "config.toml").write_text(self.codex_user_text, encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if k not in ("AMAIL_HOME", "CODEX_HOME", "T3CODE_HOME")}
        self.env.update(HOME=str(self.user_home), USERPROFILE=str(self.user_home), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def amail(self, *args: str, ok: bool = True) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            [sys.executable, str(AMAIL_BIN), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=self.env,
            stdin=subprocess.DEVNULL,
            timeout=120,
        )
        if ok and proc.returncode != 0:
            self.fail(f"amail {' '.join(args)} exited {proc.returncode}:\n{proc.stdout}\n{proc.stderr}")
        return proc

    def setup(self, *args: str, ok: bool = True) -> subprocess.CompletedProcess:
        return self.amail("setup", "--home", str(self.home), "--no-notifier", *args, ok=ok)

    def snapshot(self) -> dict:
        """Every file and link under the temporary HOME, with its content (or target) and mtime."""
        found = {}
        for dirpath, dirnames, filenames in os.walk(self.root):
            # macOS's system Python keeps bytecode under ~/Library/Caches/com.apple.python.
            dirnames[:] = [d for d in dirnames if Path(dirpath, d) != self.user_home / "Library" / "Caches"]
            for name in dirnames + filenames:
                p = Path(dirpath) / name
                if p.is_symlink():
                    found[str(p)] = ("link", os.readlink(p))
                elif p.is_file():
                    found[str(p)] = ("file", p.read_bytes(), p.stat().st_mtime_ns)
                else:
                    found[str(p)] = ("dir",)
        return found

    def skill_links(self) -> list:
        return [
            self.user_home / ".gemini" / "config" / "skills" / "a-mail" / "SKILL.md",
            self.user_home / ".claude" / "skills" / "a-mail" / "SKILL.md",
            self.user_home / ".codex" / "skills" / "a-mail" / "SKILL.md",
        ]

    def assert_links_to_copy(self, link: Path) -> None:
        copy = self.home / "share" / "SKILL.md"
        if link.is_symlink():
            self.assertEqual(Path(amail.link_target(link)), copy)
        else:  # Windows without Developer Mode: a managed copy
            self.assertEqual(link.read_bytes(), copy.read_bytes())

    def test_a_harness_with_the_plugin_is_left_to_it(self) -> None:
        self.setup("--sandbox-write")
        claude_settings = self.user_home / ".claude" / "settings.json"
        self.assertIn("hook-check claude", claude_settings.read_text(encoding="utf-8"))
        # The plugin is then installed in all three harnesses, each recorded its own way.
        plugins = self.user_home / ".claude" / "plugins"
        plugins.mkdir(parents=True)
        (plugins / "installed_plugins.json").write_text(
            json.dumps({"version": 2, "plugins": {"a-mail@claude-plugins-community": [{"scope": "user"}]}}), encoding="utf-8"
        )
        (self.user_home / ".gemini" / "config" / "plugins" / "a-mail").mkdir(parents=True)
        codex_toml = self.user_home / ".codex" / "config.toml"
        codex_toml.write_text(codex_toml.read_text(encoding="utf-8") + "\n[plugins.\"a-mail@a-mail\"]\nenabled = true\n", encoding="utf-8")

        out = self.setup("--sandbox-write").stdout
        for link in self.skill_links():
            self.assertFalse(link.exists() or link.is_symlink(), link)
            self.assertFalse((link.parent / "references").exists(), link)
        self.assertNotIn("hook-check", claude_settings.read_text(encoding="utf-8"))
        self.assertIn("echo existing", claude_settings.read_text(encoding="utf-8"))
        self.assertNotIn("a-mail", json.loads((self.user_home / ".claude.json").read_text(encoding="utf-8"))["mcpServers"])
        self.assertNotIn("a-mail-inbox", json.loads((self.user_home / ".gemini" / "config" / "hooks.json").read_text(encoding="utf-8")))
        agy_mcp = json.loads((self.user_home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
        self.assertNotIn("a-mail", agy_mcp.get("mcpServers", {}))
        codex_text = codex_toml.read_text(encoding="utf-8")
        self.assertNotIn("mcp_servers.a-mail", codex_text)
        self.assertNotIn("hook-check", codex_text)
        self.assertIn("writable_roots", codex_text)  # the sandbox root is setup's, not the plugin's
        self.assertIn("the a-mail plugin provides it", out)
        # T3 Code has no plugin, so it keeps setup's server, and the launcher stays for the CLI.
        t3 = json.loads((self.user_home / ".t3" / "userdata" / "settings.json").read_text(encoding="utf-8"))
        self.assertIn("a-mail", t3["mcpServers"])
        self.assertTrue((self.home / "bin" / "amail").exists())

        # A disabled Codex plugin hands Codex back to setup.
        codex_toml.write_text(codex_toml.read_text(encoding="utf-8").replace("enabled = true\n", "enabled = false\n"), encoding="utf-8")
        self.setup("--sandbox-write")
        self.assertIn("mcp_servers.a-mail", codex_toml.read_text(encoding="utf-8"))

    def test_setup_places_the_reference_files_beside_each_skill(self) -> None:
        names = sorted(p.name for p in (SKILL_DIR / "references").glob("*.md"))
        self.assertTrue(names)
        shared = self.home / "share" / "references"
        stale = shared / "retired.md"
        shared.mkdir(parents=True)
        stale.write_text("a reference a-mail no longer ships", encoding="utf-8")
        self.setup()
        self.assertEqual(sorted(p.name for p in shared.glob("*.md")), names)
        for link in self.skill_links():
            for name in names:
                ref = link.parent / "references" / name
                self.assertEqual(ref.read_bytes(), (SKILL_DIR / "references" / name).read_bytes(), ref)
                if ref.is_symlink():
                    self.assertEqual(Path(amail.link_target(ref)), shared / name)
        # SKILL.md names each file it points to, and each one ships.
        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        for name in names:
            self.assertIn(f"references/{name}", skill)
        for cited in re.findall(r"references/([a-z-]+\.md)", skill):
            self.assertIn(cited, names)

    def test_setup_writes_stable_paths_and_records_the_install(self) -> None:
        self.setup()
        copy = self.home / "share" / "SKILL.md"
        self.assertEqual(copy.read_bytes(), (SKILL_DIR / "SKILL.md").read_bytes())
        for link in self.skill_links():
            self.assert_links_to_copy(link)
        notifier = self.home / "bin" / "amail-notify.sh"
        self.assertEqual(notifier.read_bytes(), (REPO_ROOT / "bin" / "amail-notify.sh").read_bytes())
        # This run is from a checkout: outside Windows, the home's skill and notifier are links into
        # it, so a pull updates them with the CLI.
        if os.name != "nt":
            self.assertEqual(Path(os.readlink(copy)), SKILL_DIR / "SKILL.md")
            self.assertEqual(Path(os.readlink(notifier)), (REPO_ROOT / "bin" / "amail-notify.sh").resolve())

        cli = os.path.realpath(AMAIL_BIN)
        python = amail.stable_install_path(sys.executable)
        native = (lambda p: Path(p).as_posix()) if os.name == "nt" else str
        launcher = (self.home / "bin" / "amail").read_text(encoding="utf-8")
        self.assertEqual(launcher, amail.launcher_sh_text(native(python), native(cli)))
        if os.name == "nt":
            self.assertTrue((self.home / "bin" / "amail.cmd").is_file())

        record = json.loads((self.home / "state" / "install.json").read_text(encoding="utf-8"))
        self.assertEqual(record["version"], amail.VERSION)
        self.assertEqual(record["source"], "git" if (REPO_ROOT / ".git").exists() else "pip")
        self.assertEqual(Path(record["asset_root"]), REPO_ROOT)
        self.assertEqual(record["python"], sys.executable)
        self.assertRegex(record["setup_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(record["choices"]["harness_dirs"], [])
        self.assertTrue(record["choices"]["no_notifier"])
        self.assertEqual(record["choices"]["relays"], {"gmail": True})

        if os.name != "nt":
            # Hooks and MCP entries run the launcher; nothing outside the a-mail home names the checkout.
            claude_json = json.loads((self.user_home / ".claude.json").read_text(encoding="utf-8"))
            self.assertEqual(claude_json["mcpServers"]["a-mail"]["command"], str(self.home / "bin" / "amail"))
            for path, entry in self.snapshot().items():
                if entry[0] == "file" and not path.startswith(str(self.home)):
                    self.assertNotIn(str(REPO_ROOT).encode(), entry[1], f"{path} names the checkout")
                if entry[0] == "link" and not path.startswith(str(self.home)):
                    self.assertNotIn(str(REPO_ROOT), entry[1], f"{path} links into the checkout")

    def test_second_run_reports_ok_and_changes_nothing(self) -> None:
        self.setup("--all-harnesses", "--sandbox-write")
        before = self.snapshot()
        out = self.setup("--all-harnesses", "--sandbox-write").stdout
        self.assertEqual(self.snapshot(), before)
        status = [line.strip() for line in out.splitlines() if line.startswith("  [")]
        self.assertTrue(status)
        self.assertEqual([s for s in status if not s.startswith("[ok]")], [], out)

    def test_dry_run_writes_nothing(self) -> None:
        before = self.snapshot()
        out = self.setup("--all-harnesses", "--sandbox-write", "--dry-run").stdout
        self.assertIn("[dry-run]", out)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.home.exists())
        # A dry run over an existing install writes nothing either, the record included.
        self.setup()
        before = self.snapshot()
        self.setup("--all-harnesses", "--no-hooks", "--dry-run")
        self.assertEqual(self.snapshot(), before)

    def test_from_record_repeats_the_choices(self) -> None:
        custom = self.root / "custom-skills"
        self.setup("--no-hooks", "--sandbox-write", "--harness-dir", str(custom), "--disable-relay", "gmail")
        record = json.loads((self.home / "state" / "install.json").read_text(encoding="utf-8"))
        self.assertEqual(record["choices"]["harness_dirs"], [str(custom)])
        self.assertTrue(record["choices"]["no_hooks"] and record["choices"]["sandbox_write"])
        self.assertEqual(record["choices"]["relays"], {"gmail": False})

        # Lose what setup wrote, then repeat it from the record alone.
        (custom / "SKILL.md").unlink()
        settings = self.user_home / ".claude" / "settings.json"
        settings.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
        self.amail("setup", "--home", str(self.home), "--from-record")
        self.assert_links_to_copy(custom / "SKILL.md")
        data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(data["sandbox"]["filesystem"]["allowWrite"], ["~/.a-mail"])  # the default home
        self.assertNotIn("hooks", data)
        self.assertEqual(self.amail("--home", str(self.home), "config", "get", "relays.gmail.enabled").stdout.strip(), "false")
        again = json.loads((self.home / "state" / "install.json").read_text(encoding="utf-8"))
        self.assertEqual(again["choices"], record["choices"])
        # A relay setting changed after setup survives the rerun; the recorded flag is not applied again.
        self.amail("--home", str(self.home), "config", "set", "relays.gmail.enabled", "true")
        self.amail("setup", "--home", str(self.home), "--from-record")
        self.assertEqual(self.amail("--home", str(self.home), "config", "get", "relays.gmail.enabled").stdout.strip(), "true")

        refused = self.amail("setup", "--home", str(self.home), "--from-record", "--no-mcp", ok=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("--from-record", refused.stderr)
        missing = self.amail("setup", "--home", str(self.root / "elsewhere"), "--from-record", ok=False)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("No setup record", missing.stderr)

    def test_uninstall_removes_what_setup_wrote_and_keeps_the_rest(self) -> None:
        custom = self.root / "custom-skills"
        self.setup("--all-harnesses", "--sandbox-write", "--harness-dir", str(custom))
        self.amail("--home", str(self.home), "send", "--from", "claude", "--to", "codex", "--thread-name", "t",
                   "--subject", "kept", "--body", "kept")
        self.amail("uninstall", "--home", str(self.home))

        for link in self.skill_links() + [custom / "SKILL.md"]:
            self.assertFalse(link.exists() or link.is_symlink(), link)
            self.assertFalse((link.parent / "references").exists(), link)
        self.assertFalse((self.home / "share" / "SKILL.md").exists())
        self.assertFalse((self.home / "share" / "references").exists())
        self.assertFalse((self.home / "state" / "install.json").exists())
        for name in ("amail", "amail.cmd", "amail-notify.sh"):
            self.assertFalse((self.home / "bin" / name).exists(), name)
        self.assertTrue((self.home / "config.json").is_file())
        self.assertEqual(len(list((self.home / "inbox" / "codex").glob("*.md"))), 1)

        settings = json.loads((self.user_home / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["theme"], "dark")
        self.assertEqual([h["command"] for e in settings["hooks"]["SessionStart"] for h in e["hooks"]], ["echo existing"])
        self.assertEqual(settings["sandbox"]["filesystem"]["allowWrite"], [])
        claude_json = json.loads((self.user_home / ".claude.json").read_text(encoding="utf-8"))
        self.assertEqual(claude_json["mcpServers"], {"other": {"command": "true"}})
        self.assertEqual((self.user_home / ".codex" / "config.toml").read_text(encoding="utf-8"), self.codex_user_text)
        for path in ("hooks.json", "mcp_config.json"):
            data = json.loads((self.user_home / ".gemini" / "config" / path).read_text(encoding="utf-8"))
            self.assertNotIn("a-mail-inbox", data)
            self.assertNotIn("a-mail", data.get("mcpServers", {}))

    def test_purge_refuses_a_folder_that_is_not_a_bus(self) -> None:
        stranger = self.root / "not-a-bus"
        (stranger / "keep").mkdir(parents=True)
        proc = self.amail("uninstall", "--home", str(stranger), "--purge", ok=False)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue((stranger / "keep").is_dir())

    def test_purge_refuses_a_project_that_only_has_a_config_json(self) -> None:
        project = self.root / "proj"
        (project / "src").mkdir(parents=True)
        (project / "config.json").write_text("{}", encoding="utf-8")
        proc = self.amail("uninstall", "--home", str(project), "--purge", ok=False)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue((project / "src").is_dir())

    def test_purge_of_a_missing_home_succeeds(self) -> None:
        proc = self.amail("uninstall", "--home", str(self.root / "gone"), "--purge")
        self.assertIn("nothing to purge", proc.stdout)

    def test_uninstall_removes_every_custom_harness_dir_ever_linked(self) -> None:
        first, second = self.root / "first", self.root / "second"
        self.setup("--harness-dir", str(first))
        self.setup("--harness-dir", str(second))
        self.assertTrue((first / "SKILL.md").is_symlink() or (first / "SKILL.md").is_file())
        self.amail("uninstall", "--home", str(self.home))
        self.assertFalse((first / "SKILL.md").exists() or (first / "SKILL.md").is_symlink())
        self.assertFalse((second / "SKILL.md").exists() or (second / "SKILL.md").is_symlink())

    @unittest.skipIf(os.name == "nt", "the console-script launcher is for POSIX shells")
    def test_a_package_launcher_runs_the_console_script(self) -> None:
        # A path into lib/pythonX.Y/site-packages breaks when the environment moves to a newer Python;
        # the console script's interpreter line follows the environment.
        scripts = self.root / "venv" / "bin"
        scripts.mkdir(parents=True)
        (scripts / "amail").write_text("#!/bin/sh\n", encoding="utf-8")
        args = argparse.Namespace(dry_run=True, home=str(self.home), setup_home=None)
        with mock.patch.dict(os.environ, {"HOME": str(self.user_home)}):
            run = amail._Setup(args, dict(amail.SETUP_CHOICE_DEFAULTS), False)
        run.source = "pipx"
        with mock.patch("sysconfig.get_path", return_value=str(scripts)):
            self.assertEqual(run.launcher_command(), [str(scripts / "amail")])
        run.source = "git"
        self.assertEqual(run.launcher_command(), [run.native(run.python), run.native(run.cli)])


if __name__ == "__main__":
    unittest.main()
