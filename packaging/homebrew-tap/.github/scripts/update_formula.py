#!/usr/bin/env python3
"""Point Formula/a-mail.rb at the newest sdist of a-mail-agents (a-mail's PyPI package).

Rewrites the formula's url and sha256 lines from PyPI's JSON API and prints the version. With
GITHUB_OUTPUT set (in Actions), it writes `changed=true|false` and `version=<v>` there, so the
workflow installs, tests and commits only when a release is new. Standard library only.

PyPI's CDN can serve the project's JSON from before a release for some minutes after it, so a run
started right after a release would see the old version and leave the formula alone. `--version`
reads that release's own JSON instead, and waits for it to appear (up to `--wait` seconds)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PYPI_JSON = "https://pypi.org/pypi/a-mail-agents/json"
PYPI_RELEASE_JSON = "https://pypi.org/pypi/a-mail-agents/{version}/json"


def fetch(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_release(version: str, wait: float, interval: float) -> dict:
    """One release's JSON, retried until it carries an sdist or `wait` seconds pass."""
    url = PYPI_RELEASE_JSON.format(version=version)
    deadline = time.monotonic() + wait
    while True:
        try:
            data = fetch(url)
            if any(e.get("packagetype") == "sdist" for e in data.get("urls", [])):
                return data
            reason = "has no sdist yet"
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            reason = "is not on PyPI yet"
        except urllib.error.URLError as exc:
            reason = f"could not be read ({exc.reason})"
        if time.monotonic() + interval > deadline:
            raise SystemExit(f"a-mail {version} {reason}; gave up after {wait:.0f}s")
        print(f"a-mail {version} {reason}; retrying in {interval:.0f}s", flush=True)
        time.sleep(interval)


def newest_sdist(data: dict) -> tuple:
    """(version, url, sha256) of the newest release's sdist."""
    version = data["info"]["version"]
    for entry in data.get("urls", []):
        if entry.get("packagetype") == "sdist":
            return version, entry["url"], entry["digests"]["sha256"]
    raise SystemExit(f"a-mail {version} has no sdist on PyPI")


def rewrite(formula: str, url: str, sha256: str) -> str:
    """The formula with its first url and sha256 lines replaced."""
    out, n_url = re.subn(r'^(\s*url\s+)"[^"]*"', lambda m: f'{m.group(1)}"{url}"', formula, count=1, flags=re.M)
    out, n_sha = re.subn(r'^(\s*sha256\s+)"[^"]*"', lambda m: f'{m.group(1)}"{sha256}"', out, count=1, flags=re.M)
    if n_url != 1 or n_sha != 1:
        raise SystemExit("the formula has no url or no sha256 line")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("formula", type=Path)
    parser.add_argument("--json", type=Path, help="Read PyPI's JSON from this file instead of the network.")
    parser.add_argument("--version", help="Point the formula at this release, waiting for it to reach PyPI.")
    parser.add_argument("--wait", type=float, default=600, help="Seconds to wait for --version (default 600).")
    parser.add_argument("--interval", type=float, default=30, help="Seconds between tries (default 30).")
    args = parser.parse_args(argv)

    output = os.environ.get("GITHUB_OUTPUT")
    wanted = (args.version or "").strip().lstrip("v")
    if args.json:
        data = json.loads(args.json.read_text(encoding="utf-8"))
    elif wanted:
        data = fetch_release(wanted, args.wait, args.interval)
    else:
        try:
            data = fetch(PYPI_JSON)
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            # Nothing is published yet: leave the formula alone rather than fail every day.
            print("a-mail-agents is not on PyPI yet; formula unchanged")
            if output:
                with open(output, "a", encoding="utf-8") as fh:
                    fh.write("changed=false\nversion=\n")
            return 0
    version, url, sha256 = newest_sdist(data)
    if wanted and version != wanted:
        raise SystemExit(f"asked for a-mail {wanted}, PyPI answered with {version}")
    old = args.formula.read_text(encoding="utf-8")
    new = rewrite(old, url, sha256)
    changed = new != old
    if changed:
        args.formula.write_text(new, encoding="utf-8")
    print(f"a-mail {version}: {'formula updated' if changed else 'formula current'}")
    if output:
        with open(output, "a", encoding="utf-8") as fh:
            fh.write(f"changed={'true' if changed else 'false'}\nversion={version}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
