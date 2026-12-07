#!/usr/bin/env python3
"""Tests for the release tooling that runs outside this repository's test job: the Homebrew tap's
formula updater (packaging/homebrew-tap/), the release workflow's CHANGELOG extraction, and the
README that PyPI shows as the project page. None touches the network."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TAP = REPO_ROOT / "packaging" / "homebrew-tap"

_spec = importlib.util.spec_from_file_location("update_formula", TAP / ".github" / "scripts" / "update_formula.py")
update_formula = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(update_formula)

SHA = "ab" * 32
PYPI = {
    "info": {"version": "0.14.7"},
    "urls": [
        {"packagetype": "bdist_wheel", "url": "https://files.example/a_mail-0.14.7-py3-none-any.whl",
         "digests": {"sha256": "cd" * 32}},
        {"packagetype": "sdist", "url": "https://files.example/a_mail-0.14.7.tar.gz", "digests": {"sha256": SHA}},
    ],
}


class FormulaUpdaterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.formula = self.tmp / "a-mail.rb"
        shutil.copy(TAP / "Formula" / "a-mail.rb", self.formula)
        self.pypi = self.tmp / "pypi.json"
        self.pypi.write_text(json.dumps(PYPI), encoding="utf-8")
        self.output = self.tmp / "github_output"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_updater(self) -> dict:
        self.output.write_text("", encoding="utf-8")
        old = os.environ.get("GITHUB_OUTPUT")
        os.environ["GITHUB_OUTPUT"] = str(self.output)
        try:
            self.assertEqual(update_formula.main([str(self.formula), "--json", str(self.pypi)]), 0)
        finally:
            if old is None:
                os.environ.pop("GITHUB_OUTPUT")
            else:
                os.environ["GITHUB_OUTPUT"] = old
        return dict(line.split("=", 1) for line in self.output.read_text(encoding="utf-8").split())

    def test_the_sdist_replaces_url_and_sha256_and_nothing_else(self) -> None:
        before = self.formula.read_text(encoding="utf-8")
        self.assertEqual(self.run_updater(), {"changed": "true", "version": "0.14.7"})
        after = self.formula.read_text(encoding="utf-8")
        self.assertIn('url "https://files.example/a_mail-0.14.7.tar.gz"', after)
        self.assertIn(f'sha256 "{SHA}"', after)
        changed = [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]
        self.assertEqual(len(changed), 2, changed)

    def test_a_current_formula_is_left_alone(self) -> None:
        self.run_updater()
        self.assertEqual(self.run_updater(), {"changed": "false", "version": "0.14.7"})

    def test_a_release_without_an_sdist_stops(self) -> None:
        self.pypi.write_text(json.dumps({"info": {"version": "1.0.0"}, "urls": PYPI["urls"][:1]}), encoding="utf-8")
        with self.assertRaises(SystemExit):
            update_formula.main([str(self.formula), "--json", str(self.pypi)])

    def test_an_unpublished_package_leaves_the_formula_alone(self) -> None:
        import urllib.error
        from unittest import mock

        before = self.formula.read_text(encoding="utf-8")
        err = urllib.error.HTTPError(update_formula.PYPI_JSON, 404, "Not Found", {}, None)
        self.output.write_text("", encoding="utf-8")
        with mock.patch("urllib.request.urlopen", side_effect=err), \
                mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(self.output)}):
            self.assertEqual(update_formula.main([str(self.formula)]), 0)
        self.assertEqual(self.formula.read_text(encoding="utf-8"), before)
        self.assertIn("changed=false", self.output.read_text(encoding="utf-8"))

    def test_the_formula_reads_the_a_mail_agents_package(self) -> None:
        self.assertIn("/pypi/a-mail-agents/json", update_formula.PYPI_JSON)
        self.assertIn("a_mail_agents-", self.formula.read_text(encoding="utf-8"))
        # Homebrew's ENV takes strings only; a Pathname there raised TypeError in `brew test`.
        self.assertNotIn("ENV[", self.formula.read_text(encoding="utf-8"))

    def _response(self, data: dict):
        import io
        from unittest import mock

        resp = mock.MagicMock()
        resp.__enter__.return_value = io.BytesIO(json.dumps(data).encode("utf-8"))
        return resp

    def test_a_named_version_waits_for_its_release_on_pypi(self) -> None:
        import urllib.error
        from unittest import mock

        url = update_formula.PYPI_RELEASE_JSON.format(version="0.14.7")
        missing = urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        no_sdist = {"info": {"version": "0.14.7"}, "urls": PYPI["urls"][:1]}
        calls = []

        def urlopen(u, timeout=None):
            calls.append(u)
            if len(calls) == 1:
                raise missing
            return self._response(no_sdist if len(calls) == 2 else PYPI)

        self.output.write_text("", encoding="utf-8")
        with mock.patch("urllib.request.urlopen", side_effect=urlopen), \
                mock.patch("time.sleep") as sleep, \
                mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(self.output)}):
            self.assertEqual(update_formula.main([str(self.formula), "--version", "v0.14.7"]), 0)
        self.assertEqual(calls, [url] * 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertIn('url "https://files.example/a_mail-0.14.7.tar.gz"', self.formula.read_text(encoding="utf-8"))
        self.assertIn("changed=true", self.output.read_text(encoding="utf-8"))

    def _fake_clock(self, request_seconds: float = 0.0):
        """Patches for time.monotonic and time.sleep, where a sleep and a request move the clock."""
        from unittest import mock

        clock = {"now": 1000.0}
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            clock["now"] += seconds

        def spend():
            clock["now"] += request_seconds

        patches = (mock.patch.object(update_formula.time, "monotonic", side_effect=lambda: clock["now"]),
                   mock.patch.object(update_formula.time, "sleep", side_effect=sleep))
        return patches, sleeps, spend

    def _run_named(self, version_args: list, urlopen):
        """main() with a named version against a fake urlopen, quietly, with GITHUB_OUTPUT set."""
        import contextlib
        import io
        from unittest import mock

        self.output.write_text("", encoding="utf-8")
        with mock.patch("urllib.request.urlopen", side_effect=urlopen), \
                mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(self.output)}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return update_formula.main([str(self.formula)] + version_args)

    def test_a_named_version_that_never_appears_stops_with_the_formula_unchanged(self) -> None:
        import urllib.error

        before = self.formula.read_text(encoding="utf-8")
        (monotonic, sleep), sleeps, spend = self._fake_clock(request_seconds=1)
        timeouts = []

        def urlopen(u, timeout=None):
            timeouts.append(timeout)
            spend()
            raise urllib.error.HTTPError(u, 404, "Not Found", {}, None)

        with monotonic, sleep, self.assertRaises(SystemExit) as ctx:
            self._run_named(["--version", "9.9.9", "--wait", "70", "--interval", "30"], urlopen)
        # Tries at 0, 31 and 62 s; the last sleep is cut to the 7 s left, and the try at 70 s gets
        # the 1 s floor on its timeout and ends past the deadline.
        self.assertEqual(sleeps, [30, 30, 7])
        self.assertEqual(timeouts, [30, 30, 8, 1])
        self.assertIn("9.9.9", str(ctx.exception))
        self.assertIn("gave up after 71s", str(ctx.exception))
        self.assertEqual(self.formula.read_text(encoding="utf-8"), before)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "")

    def test_an_interval_longer_than_the_wait_still_tries_at_the_deadline(self) -> None:
        import urllib.error

        (monotonic, sleep), sleeps, spend = self._fake_clock(request_seconds=1)
        calls = []

        def urlopen(u, timeout=None):
            calls.append(u)
            spend()
            if len(calls) == 1:
                raise urllib.error.HTTPError(u, 404, "Not Found", {}, None)
            return self._response(PYPI)

        with monotonic, sleep:
            self.assertEqual(self._run_named(["--version", "0.14.7", "--wait", "20", "--interval", "30"], urlopen), 0)
        self.assertEqual(sleeps, [19])
        self.assertEqual(len(calls), 2)

    def test_a_busy_pypi_is_retried(self) -> None:
        import urllib.error

        (monotonic, sleep), sleeps, _ = self._fake_clock()
        calls = []

        def urlopen(u, timeout=None):
            calls.append(u)
            if len(calls) == 1:
                raise urllib.error.HTTPError(u, 503, "Service Unavailable", {}, None)
            if len(calls) == 2:
                raise urllib.error.HTTPError(u, 429, "Too Many Requests", {}, None)
            return self._response(PYPI)

        with monotonic, sleep:
            self.assertEqual(self._run_named(["--version", "0.14.7"], urlopen), 0)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(sleeps), 2)
        self.assertIn("changed=true", self.output.read_text(encoding="utf-8"))

    def test_a_refused_request_fails_at_once(self) -> None:
        import urllib.error

        before = self.formula.read_text(encoding="utf-8")
        (monotonic, sleep), sleeps, _ = self._fake_clock()
        calls = []

        def urlopen(u, timeout=None):
            calls.append(u)
            raise urllib.error.HTTPError(u, 403, "Forbidden", {}, None)

        with monotonic, sleep, self.assertRaises(urllib.error.HTTPError):
            self._run_named(["--version", "0.14.7"], urlopen)
        self.assertEqual((len(calls), sleeps), (1, []))
        self.assertEqual(self.formula.read_text(encoding="utf-8"), before)

    def test_a_lost_connection_and_a_read_timeout_are_retried(self) -> None:
        import urllib.error
        from unittest import mock

        (monotonic, sleep), sleeps, _ = self._fake_clock()
        stalled = mock.MagicMock()
        stalled.__enter__.return_value.read.side_effect = TimeoutError("The read operation timed out")
        calls = []

        def urlopen(u, timeout=None):
            calls.append(u)
            if len(calls) == 1:
                raise urllib.error.URLError(ConnectionResetError("reset"))
            if len(calls) == 2:
                return stalled
            return self._response(PYPI)

        with monotonic, sleep:
            self.assertEqual(self._run_named(["--version", "0.14.7"], urlopen), 0)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(sleeps), 2)

    def test_a_zero_wait_makes_one_ordinary_request(self) -> None:
        (monotonic, sleep), sleeps, _ = self._fake_clock()
        timeouts = []

        def urlopen(u, timeout=None):
            timeouts.append(timeout)
            return self._response({"info": {"version": "0.14.7"}, "urls": None})

        with monotonic, sleep, self.assertRaises(SystemExit):
            self._run_named(["--version", "0.14.7", "--wait", "0"], urlopen)
        self.assertEqual(timeouts, [30.0])
        self.assertEqual(sleeps, [])

    def test_a_version_with_a_trailing_newline_does_not_match(self) -> None:
        self.assertIsNone(update_formula.VERSION_RE.fullmatch("1.0\n"))
        self.assertIsNotNone(update_formula.VERSION_RE.fullmatch("1!0.17.0rc1+local"))

    def test_a_version_is_quoted_into_the_url(self) -> None:
        calls = []

        def urlopen(u, timeout=None):
            calls.append(u)
            return self._response({"info": {"version": "1.0+x"}, "urls": PYPI["urls"]})

        self.assertEqual(self._run_named(["--version", "V1.0+x"], urlopen), 0)
        self.assertEqual(calls, ["https://pypi.org/pypi/a-mail-agents/1.0%2Bx/json"])

    def test_an_empty_or_unsafe_version_and_a_bad_interval_are_refused(self) -> None:
        def urlopen(u, timeout=None):
            raise AssertionError(f"fetched {u}")

        for args in (["--version", ""], ["--version", " "], ["--version", "v"], ["--version", "vv1.0"],
                     ["--version", "../x"], ["--version", "1.0?x"], ["--version", "1..0"], ["--version=-h"],
                     ["--interval", "0"], ["--interval", "-1"], ["--wait", "-1"], ["--interval", "inf"],
                     ["--wait", "inf"], ["--wait", "nan"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as ctx:
                self._run_named(args, urlopen)
            self.assertEqual(ctx.exception.code, 2, args)

    def test_a_named_version_refuses_a_different_release(self) -> None:
        before = self.formula.read_text(encoding="utf-8")
        with self.assertRaises(SystemExit) as ctx:
            self._run_named(["--version", "0.15.0"], lambda u, timeout=None: self._response(PYPI))
        self.assertIn("0.15.0", str(ctx.exception))
        self.assertEqual(self.formula.read_text(encoding="utf-8"), before)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "")

    def test_both_jobs_pass_the_version_as_one_argument(self) -> None:
        workflow = (TAP / ".github" / "workflows" / "update-a-mail.yml").read_text(encoding="utf-8")
        check, update = workflow.split("\n  update:\n", 1)
        check = check.split("\n  check:\n", 1)[1]
        self.assertIn("VERSION: ${{ inputs.version }}", check)
        self.assertIn('${VERSION:+--version="$VERSION"}', check)
        self.assertIn("timeout-minutes: 15", check)
        self.assertIn("VERSION: ${{ needs.check.outputs.version }}", update)
        self.assertIn('Formula/a-mail.rb --version="$VERSION"', update)
        self.assertIn("timeout-minutes: 30", update)

    def test_the_formula_tests_the_version_it_installs(self) -> None:
        text = self.formula.read_text(encoding="utf-8")
        self.assertIn('assert_match "amail #{version}"', text)
        self.assertRegex(text, r'depends_on "python@3\.\d+"')


@unittest.skipIf(shutil.which("awk") is None, "awk is not on PATH")
class ReleaseNotesTests(unittest.TestCase):
    def test_the_workflow_extracts_exactly_the_tagged_section(self) -> None:
        workflow = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        program = re.search(r"awk -v head=\"## \[\$version\]\" '([^']+)'", workflow).group(1)
        changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        versions = re.findall(r"^## \[([^\]]+)\]", changelog, re.M)
        notes = subprocess.run(["awk", "-v", f"head=## [{versions[1]}]", program, str(REPO_ROOT / "CHANGELOG.md")],
                               capture_output=True, text=True, encoding="utf-8", check=True).stdout
        body = changelog.split(f"## [{versions[1]}]", 1)[1].split("\n", 1)[1].split(f"## [{versions[2]}]", 1)[0]
        self.assertEqual(notes.strip(), body.strip())
        self.assertNotIn("## [", notes)



class PyPIReadmeTests(unittest.TestCase):
    """PyPI renders README.md with no repository behind it, so a relative image or link there is a
    broken image or a 404. Images load from raw.githubusercontent.com through PyPI's and GitHub's
    image proxies, and documents open on github.com."""

    RAW = "https://raw.githubusercontent.com/kelnishi/a-mail/main/"
    BLOB = "https://github.com/kelnishi/a-mail/blob/main/"

    def targets(self) -> list:
        text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        found = re.findall(r'\b(?:src|href)="([^"]+)"', text)
        found += re.findall(r"\]\(([^)\s]+)\)", text)
        return found

    def test_every_image_and_link_is_absolute(self) -> None:
        relative = [u for u in self.targets() if not re.match(r"https?://|#|mailto:", u)]
        self.assertEqual(relative, [], "README.md links that PyPI cannot resolve")

    def test_every_link_into_this_repository_names_a_file_that_exists(self) -> None:
        for url in self.targets():
            for base in (self.RAW, self.BLOB):
                if url.startswith(base):
                    path = url[len(base):].split("#", 1)[0].split("?", 1)[0]
                    self.assertTrue((REPO_ROOT / path).exists(), url)


class McpRegistryTests(unittest.TestCase):
    """The release job publishes server.json to the MCP Registry, which refuses it unless the version
    it names is on PyPI and that release's description carries the server's `mcp-name`."""

    def setUp(self) -> None:
        self.server = json.loads((REPO_ROOT / "server.json").read_text(encoding="utf-8"))
        self.package = self.server["packages"][0]
        self.pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")

    def test_server_json_names_this_version(self) -> None:
        version = re.search(r'^VERSION = "([^"]+)"', (REPO_ROOT / "bin" / "amail").read_text(encoding="utf-8"), re.M).group(1)
        self.assertEqual(self.server["version"], version)
        self.assertEqual(self.package["version"], version)

    def test_the_readme_carries_the_ownership_marker(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"<!-- mcp-name: {self.server['name']} -->", readme)

    def test_the_package_and_its_launch_command_exist(self) -> None:
        self.assertEqual(self.package["registryType"], "pypi")
        self.assertIn(f'name = "{self.package["identifier"]}"', self.pyproject)
        # `uvx <identifier> mcp` runs the command named after the package.
        self.assertRegex(self.pyproject, rf'(?m)^{re.escape(self.package["identifier"])} = "amail\.cli:main"$')
        self.assertEqual([a["value"] for a in self.package["packageArguments"]], ["mcp"])

if __name__ == "__main__":
    unittest.main()
