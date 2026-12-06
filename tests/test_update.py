#!/usr/bin/env python3
"""Tests for `amail update`: the upgrade command for each install source, the refusals (a checkout
off main or with local changes, a missing tool, pip outside a virtual environment), the version
check, and the flow that upgrades and then reruns the new version's setup. No test runs a real
package manager or touches the real home."""

from __future__ import annotations

import argparse
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
AMAIL_BIN = REPO_ROOT / "bin" / "amail"

_loader = importlib.machinery.SourceFileLoader("amail_update_under_test", str(AMAIL_BIN))
_spec = importlib.util.spec_from_loader("amail_update_under_test", _loader)
amail = importlib.util.module_from_spec(_spec)
_loader.exec_module(amail)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


def make_repo(path: Path, version: str = "0.13.0") -> Path:
    """A checkout with bin/amail holding VERSION, on main, with one commit."""
    (path / "bin").mkdir(parents=True)
    (path / "bin" / "amail").write_text(f'VERSION = "{version}"\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    git(path, "-c", "user.name=t", "-c", "user.email=t@example.com", "add", "-A")
    git(path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "init")
    return path


class AtomicWriteTests(unittest.TestCase):
    """Windows refuses os.replace onto a file another process has open; atomic writes retry."""

    def _write_with_replace_failing(self, failures: int, retry: bool) -> Path:
        real_replace = amail.os.replace
        calls = {"n": 0}

        def flaky(src, dst):  # type: ignore[no-untyped-def]
            calls["n"] += 1
            if calls["n"] <= failures:
                raise PermissionError(13, "The process cannot access the file")
            return real_replace(src, dst)

        tmp = Path(tempfile.mkdtemp())
        target = tmp / "job.json"
        with mock.patch.object(amail, "_REPLACE_RETRY_ON_PERMISSION", retry), mock.patch.object(
            amail, "_REPLACE_RETRY_SECONDS", (0, 0, 0)
        ), mock.patch.object(amail.os, "replace", flaky):
            amail.atomic_write_text(target, "done\n")
        return target

    def test_a_replace_refused_while_a_reader_holds_the_file_is_retried(self) -> None:
        target = self._write_with_replace_failing(failures=2, retry=True)
        self.assertEqual(target.read_bytes(), b"done\n")
        self.assertEqual([p.name for p in target.parent.iterdir()], ["job.json"])

    def test_without_the_windows_retry_a_refusal_is_raised(self) -> None:
        with self.assertRaises(PermissionError):
            self._write_with_replace_failing(failures=1, retry=False)


class VersionTests(unittest.TestCase):
    def test_versions_compare_as_numbers(self) -> None:
        v = amail.version_tuple
        self.assertGreater(v("0.13.10"), v("0.13.9"))
        self.assertEqual(v("v1.2"), v("1.2.0"))
        self.assertLess(v("0.15.0rc1"), v("0.15.0"))
        self.assertGreater(v("0.15.0rc1"), v("0.14.9"))

    def test_ps_elapsed_time_parses(self) -> None:
        self.assertEqual(amail._parse_etime("05:07"), 307)
        self.assertEqual(amail._parse_etime("01:00:00"), 3600)
        self.assertEqual(amail._parse_etime("2-03:04:05"), 2 * 86400 + 3 * 3600 + 4 * 60 + 5)
        self.assertIsNone(amail._parse_etime("soon"))


class PlanTests(unittest.TestCase):
    def plan(self, source: str) -> dict:
        with mock.patch.object(amail.shutil, "which", return_value="/usr/bin/tool"):
            return amail.update_plan({"source": source, "python": "/venv/bin/python"}, in_venv=True)

    def test_each_package_source_upgrades_with_its_own_tool(self) -> None:
        self.assertEqual(self.plan("brew")["command"], ["brew", "upgrade", "a-mail"])
        self.assertEqual(self.plan("pipx")["command"], ["pipx", "upgrade", "a-mail-agents"])
        self.assertEqual(self.plan("uv")["command"], ["uv", "tool", "upgrade", "a-mail-agents"])
        self.assertEqual(self.plan("pip")["command"], ["/venv/bin/python", "-m", "pip", "install", "--upgrade", "a-mail-agents"])
        for source in ("brew", "pipx", "uv", "pip"):
            self.assertIsNone(self.plan(source)["refusal"], source)

    def test_pip_outside_a_virtual_environment_is_refused(self) -> None:
        with mock.patch.object(amail.shutil, "which", return_value="/usr/bin/tool"):
            plan = amail.update_plan({"source": "pip", "python": "/usr/bin/python3"}, in_venv=False)
        self.assertIn("own environment", plan["refusal"])

    def test_a_plugin_install_is_refused(self) -> None:
        plan = amail.update_plan({"source": "plugin", "asset_root": "/plugins/a-mail"})
        self.assertIn("plugin manager", plan["refusal"])

    def test_a_missing_tool_is_refused(self) -> None:
        with mock.patch.object(amail.shutil, "which", return_value=None):
            plan = amail.update_plan({"source": "pipx"})
        self.assertIn("'pipx' is not on PATH", plan["refusal"])

    def test_an_unpacked_release_is_refused(self) -> None:
        self.assertIn("unpacked release", amail.update_plan({"source": "archive", "asset_root": "/x"})["refusal"])

    def test_an_unknown_source_is_refused(self) -> None:
        self.assertIn("Unknown install source", amail.update_plan({"source": "conda"})["refusal"])

    def test_a_checkout_updates_only_on_a_clean_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "a-mail")
            record = {"source": "git", "asset_root": str(repo)}
            plan = amail.update_plan(record)
            self.assertIsNone(plan["refusal"])
            self.assertEqual(plan["command"], ["git", "-C", str(repo), "pull", "--ff-only", "origin", "main"])

            (repo / "notes.txt").write_text("untracked files don't block\n", encoding="utf-8")
            self.assertIsNone(amail.update_plan(record)["refusal"])

            (repo / "bin" / "amail").write_text('VERSION = "local"\n', encoding="utf-8")
            self.assertIn("uncommitted changes", amail.update_plan(record)["refusal"])
            git(repo, "checkout", "-q", "--", "bin/amail")

            git(repo, "checkout", "-q", "-b", "feature")
            self.assertIn("is on 'feature', not main", amail.update_plan(record)["refusal"])


class LatestVersionTests(unittest.TestCase):
    def test_packages_ask_pypi(self) -> None:
        body = io.BytesIO(json.dumps({"info": {"version": "0.14.2"}}).encode())
        with mock.patch("urllib.request.urlopen", return_value=contextlib.nullcontext(body)):
            self.assertEqual(amail.latest_version({"source": "pipx"}), {"latest": "0.14.2", "reason": None})

    def test_an_unpublished_package_says_so(self) -> None:
        err = urllib.error.HTTPError(amail.PYPI_PROJECT_URL, 404, "Not Found", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            found = amail.latest_version({"source": "brew"})
        self.assertIsNone(found["latest"])
        self.assertIn("not published", found["reason"])

    def test_a_checkout_reads_origin_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            origin = make_repo(Path(tmp) / "origin", version="0.14.0")
            clone = Path(tmp) / "clone"
            subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
            (origin / "bin" / "amail").write_text('VERSION = "0.15.1"\n', encoding="utf-8")
            git(origin, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "bump")
            found = amail.latest_version({"source": "git", "asset_root": str(clone)})
        self.assertEqual(found, {"latest": "0.15.1", "reason": None})


class UpdateFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve() / ".a-mail"
        (self.home / "state").mkdir(parents=True)
        (self.home / "bin").mkdir()
        self.launcher = self.home / "bin" / "amail"
        self.launcher.write_text("#!/bin/sh\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_record(self, **fields) -> None:
        record = {"version": "0.13.0", "source": "pipx", "python": "/venv/bin/python", "cli": "/venv/amail/cli.py",
                  "launcher": str(self.launcher), "choices": {}, **fields}
        (self.home / "state" / "install.json").write_text(json.dumps(record), encoding="utf-8")

    def run_update(self, *flags: str, versions=("0.13.0", "0.14.0"), fingerprints=None) -> tuple:
        """Run cmd_update with every subprocess faked. `versions` are what --version reports before
        and after the upgrade; `fingerprints`, when given, what the code hashes to before and after."""
        calls = []
        reported = iter(versions)
        last = [versions[0]]

        def fake_run(cmd, **kwargs):
            calls.append(list(cmd))
            if cmd[-1] == "--version":
                last[0] = next(reported, last[0])
                return subprocess.CompletedProcess(cmd, 0, stdout=f"amail {last[0]}\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        args = argparse.Namespace(home=str(self.home), check="--check" in flags, dry_run="--dry-run" in flags,
                                  json="--json" in flags)
        patches = [
            mock.patch.object(amail.subprocess, "run", side_effect=fake_run),
            mock.patch.object(amail.shutil, "which", return_value="/usr/bin/tool"),
            mock.patch.object(amail, "stale_mcp_servers", return_value=[{"pid": 42, "age_s": 99, "command": "amail mcp"}]),
            mock.patch.object(amail, "_setup_runner", return_value=[str(self.launcher)]),
        ]
        if fingerprints is not None:
            patches.append(mock.patch.object(amail, "_code_fingerprint", side_effect=list(fingerprints)))
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            stack.enter_context(contextlib.redirect_stdout(out))
            code = amail.cmd_update(args)
        return code, calls, out.getvalue()

    def test_update_upgrades_then_reruns_the_new_setup_from_the_record(self) -> None:
        self.write_record()
        code, calls, out = self.run_update()
        self.assertEqual(code, 0)
        self.assertEqual(calls, [
            [str(self.launcher), "--version"],
            ["pipx", "upgrade", "a-mail-agents"],
            [str(self.launcher), "setup", "--home", str(self.home), "--from-record"],
            [str(self.launcher), "--version"],
        ])
        self.assertIn("Updated a-mail 0.13.0 -> 0.14.0", out)
        self.assertIn("pid 42", out)

    def test_an_install_already_current_says_so(self) -> None:
        self.write_record()
        _, _, out = self.run_update(versions=("0.14.0", "0.14.0"), fingerprints=("same", "same"))
        self.assertIn("was already the latest", out)
        self.assertNotIn("pid 42", out)

    def test_new_code_with_the_same_version_lists_the_old_servers(self) -> None:
        # A pull between releases, or a formula revision, changes the code but not VERSION.
        self.write_record(source="uv")
        _, _, out = self.run_update(versions=("0.14.0", "0.14.0"), fingerprints=("before", "after"))
        self.assertIn("newer code with the same version", out)
        self.assertIn("pid 42", out)

    def test_dry_run_runs_nothing_but_the_version_probe(self) -> None:
        self.write_record(source="uv")
        code, calls, out = self.run_update("--dry-run")
        self.assertEqual((code, calls), (0, [[str(self.launcher), "--version"]]))
        self.assertIn("[dry-run] uv tool upgrade a-mail-agents", out)
        self.assertIn(f"[dry-run] {self.launcher} setup --home {self.home} --from-record", out)

    def test_a_refused_update_runs_no_upgrade(self) -> None:
        self.write_record(source="pip")
        with mock.patch.object(amail, "_python_in_venv", return_value=False):
            with self.assertRaises(amail.AmailError) as caught:
                self.run_update()
        self.assertIn("own environment", str(caught.exception))

    def test_check_compares_the_installed_code_not_the_record(self) -> None:
        # The record says 0.13.0, but the code was pulled to 0.14.1 by hand.
        self.write_record()
        with mock.patch.object(amail, "latest_version", return_value={"latest": "0.14.1", "reason": None}):
            code, calls, out = self.run_update("--check", "--json", versions=("0.14.1",))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"installed": "0.14.1", "latest": "0.14.1", "source": "pipx",
                                           "update_available": False, "refusal": None, "reason": None})

    def test_check_says_when_the_update_would_be_refused(self) -> None:
        self.write_record(source="pip")
        with mock.patch.object(amail, "latest_version", return_value={"latest": "0.15.0", "reason": None}), \
                mock.patch.object(amail, "_python_in_venv", return_value=False):
            _, _, out = self.run_update("--check")
        self.assertIn("0.15.0 is available, but 'amail update' would refuse", out)


class RunnerTests(unittest.TestCase):
    @unittest.skipIf(amail.os.name == "nt", "Homebrew's opt link is a symlink")
    def test_brew_runs_the_new_formulas_console_script_through_opt(self) -> None:
        # After `brew upgrade` the old Cellar folder is gone, and the formula may use a newer Python.
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp).resolve()
            new_bin = prefix / "Cellar" / "a-mail" / "0.14.1" / "libexec" / "bin"
            new_bin.mkdir(parents=True)
            (new_bin / "amail").write_text("#!/bin/sh\n", encoding="utf-8")
            (prefix / "opt").mkdir()
            (prefix / "opt" / "a-mail").symlink_to(prefix / "Cellar" / "a-mail" / "0.14.1")
            record = {"source": "brew", "python": str(prefix / "Cellar/a-mail/0.14.0/libexec/bin/python")}
            self.assertEqual(amail._setup_runner(record, prefix / "home"),
                             [str(prefix / "opt" / "a-mail" / "libexec" / "bin" / "amail")])

    def test_a_package_runs_its_environments_console_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            venv_bin = Path(tmp).resolve() / "venv" / ("Scripts" if amail.os.name == "nt" else "bin")
            venv_bin.mkdir(parents=True)
            script = venv_bin / ("amail.exe" if amail.os.name == "nt" else "amail")
            script.write_text("", encoding="utf-8")
            record = {"source": "pipx", "python": str(venv_bin / "python")}
            self.assertEqual(amail._setup_runner(record, Path(tmp)), [str(script)])

    @unittest.skipIf(amail.os.name == "nt", "the launcher is a shell script outside Windows")
    def test_a_checkout_runs_the_launcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher = Path(tmp) / "amail"
            launcher.write_text("#!/bin/sh\n", encoding="utf-8")
            self.assertEqual(amail._setup_runner({"source": "git", "launcher": str(launcher)}, Path(tmp)), [str(launcher)])

    def test_the_venv_check_asks_the_recorded_interpreter(self) -> None:
        self.assertEqual(amail._python_in_venv(amail.sys.executable), amail.sys.prefix != amail.sys.base_prefix)
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([amail.sys.executable, "-m", "venv", "--without-pip", str(Path(tmp) / "v")], check=True)
            python = Path(tmp) / "v" / ("Scripts/python.exe" if amail.os.name == "nt" else "bin/python")
            self.assertTrue(amail._python_in_venv(str(python)))


class CliWiringTests(unittest.TestCase):
    def test_the_global_home_reaches_update(self) -> None:
        args = amail.build_parser().parse_args(["--home", "/somewhere/.a-mail", "update", "--dry-run"])
        self.assertEqual(amail._setup_amail_home(args, Path("/elsewhere")), Path("/somewhere/.a-mail").resolve())
        args = amail.build_parser().parse_args(["update", "--home", "/other/.a-mail"])
        self.assertEqual(amail._setup_amail_home(args, Path("/elsewhere")), Path("/other/.a-mail").resolve())

    def test_a_read_only_subagent_cannot_update(self) -> None:
        args = amail.build_parser().parse_args(["update"])
        self.assertEqual(amail._read_only_refused_action(args), "update a-mail")

    def test_only_a_mail_mcp_servers_are_matched(self) -> None:
        cases = {
            "/Users/u/.a-mail/bin/amail mcp": True,
            "/opt/homebrew/opt/a-mail/libexec/bin/python /x/site-packages/amail/cli.py mcp": True,
            "amail --home /h mcp": True,
            "C:\\v\\Scripts\\amail.exe mcp": True,
            "python /x/other-project/cli.py mcp": False,
            "amail send codex --subject mcp": False,
            "uv run cli.py serve mcp": False,
        }
        for command, expected in cases.items():
            self.assertEqual(bool(amail._AMAIL_MCP_RE.search(command)), expected, command)


class CheckoutEndToEndTests(unittest.TestCase):
    """A real checkout, set up into a temporary home, updated from its origin: nothing mocked."""

    def test_a_checkout_pulls_main_and_reruns_setup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            origin, checkout, user_home = root / "origin", root / "checkout", root / "home"
            user_home.mkdir()
            # core.autocrlf=false in both clones: a machine whose global autocrlf is true would
            # otherwise see the bytes written below as changes, and update refuses a dirty checkout.
            nocrlf = ["--config", "core.autocrlf=false"]
            subprocess.run(["git", "clone", "-q", "--no-hardlinks", *nocrlf, str(REPO_ROOT), str(origin)], check=True)
            # The working tree may hold uncommitted edits; the origin gets this tree as one commit on main.
            subprocess.run(["git", "-C", str(origin), "checkout", "-q", "-B", "main"], check=True)
            for rel in ("bin/amail", "bin/amail_json_cfg.py", "bin/amail_mcp.py", "tests/test_update.py"):
                (origin / rel).write_bytes((REPO_ROOT / rel).read_bytes())
            ident = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
            git(origin, *ident, "commit", "-qam", "tree under test", "--allow-empty")
            subprocess.run(["git", "clone", "-q", "-b", "main", *nocrlf, str(origin), str(checkout)], check=True)

            env = dict(amail.os.environ, HOME=str(user_home), USERPROFILE=str(user_home), PYTHONUTF8="1")
            env.pop("AMAIL_HOME", None)
            env.pop("CODEX_HOME", None)
            env.pop("T3CODE_HOME", None)
            home = user_home / ".a-mail"
            cli = [amail.sys.executable, str(checkout / "bin" / "amail")]

            def run(*args: str) -> str:
                proc = subprocess.run(cli + list(args), capture_output=True, text=True, env=env, timeout=120)
                self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
                return proc.stdout

            run("setup", "--home", str(home), "--no-notifier")
            self.assertEqual(json.loads((home / "state" / "install.json").read_text())["source"], "git")

            # origin moves ahead by one version
            text = (origin / "bin" / "amail").read_text(encoding="utf-8")
            bumped = amail.re.sub(r'^VERSION = "[^"]+"', 'VERSION = "99.0.0"', text, count=1, flags=amail.re.M)
            (origin / "bin" / "amail").write_text(bumped, encoding="utf-8")
            git(origin, *ident, "commit", "-qam", "bump")

            check = json.loads(run("update", "--home", str(home), "--check", "--json"))
            self.assertEqual((check["latest"], check["update_available"]), ("99.0.0", True))
            out = run("update", "--home", str(home))
            self.assertIn("-> 99.0.0", out)
            self.assertEqual(json.loads((home / "state" / "install.json").read_text())["version"], "99.0.0")
            self.assertIn('VERSION = "99.0.0"', (checkout / "bin" / "amail").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
