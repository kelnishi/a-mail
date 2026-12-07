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
import http.client
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PYPI_JSON = "https://pypi.org/pypi/a-mail-agents/json"
PYPI_RELEASE_JSON = "https://pypi.org/pypi/a-mail-agents/{version}/json"


# A release's version as a URL path segment: digits first, then PEP 440's characters, so a value
# such as `../other` or `1.0?x` cannot reach another path or a query string.
VERSION_RE = re.compile(r"[0-9][0-9A-Za-z.+!-]*")

# Failures that a later try can get past: the connection, the read, or a cut-off body.
TRANSIENT = (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, json.JSONDecodeError,
             UnicodeDecodeError)


def fetch(url: str, timeout: float = 30) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def retryable(code: int) -> bool:
    """404 until the release reaches the CDN, 429 and 5xx while PyPI is busy; any other 4xx is final."""
    return code in (404, 429) or 500 <= code < 600


def fetch_release(version: str, wait: float, interval: float) -> dict:
    """One release's JSON, retried until it carries an sdist or `wait` seconds pass."""
    url = PYPI_RELEASE_JSON.format(version=urllib.parse.quote(version, safe=""))
    start = time.monotonic()
    deadline = start + wait
    first = True
    while True:
        # The first try always gets the full 30 s, so `--wait 0` makes one ordinary request; a retry
        # gets no more than the time left.
        remaining = deadline - time.monotonic()
        timeout = 30.0 if first else min(30.0, max(1.0, remaining))
        first = False
        try:
            data = fetch(url, timeout=timeout)
            if any(e.get("packagetype") == "sdist" for e in data.get("urls") or []):
                return data
            reason = "has no sdist yet"
        except urllib.error.HTTPError as exc:
            if not retryable(exc.code):
                raise
            reason = "is not on PyPI yet" if exc.code == 404 else f"got HTTP {exc.code}"
        except TRANSIENT as exc:
            reason = f"could not be read ({getattr(exc, 'reason', None) or exc!r})"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SystemExit(f"a-mail {version} {reason}; gave up after {time.monotonic() - start:.0f}s")
        pause = min(interval, remaining)
        print(f"a-mail {version} {reason}; retrying in {pause:.0f}s", flush=True)
        time.sleep(pause)


def release_version(raw: str) -> str:
    """`--version` without its whitespace and one leading v; ValueError if nothing valid is left."""
    version = re.sub(r"^[vV]", "", raw.strip(), count=1)
    if not version:
        raise ValueError("--version is empty")
    if not VERSION_RE.fullmatch(version) or ".." in version:
        raise ValueError(f"--version {raw!r} is not a release version")
    return version


def newest_sdist(data: dict) -> tuple:
    """(version, url, sha256) of the newest release's sdist."""
    version = data["info"]["version"]
    for entry in data.get("urls") or []:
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
    if not (math.isfinite(args.interval) and args.interval > 0):
        parser.error("--interval must be a finite number of seconds more than 0")
    if not (math.isfinite(args.wait) and args.wait >= 0):
        parser.error("--wait must be a finite number of seconds, not negative")
    wanted = None
    if args.version is not None:
        try:
            wanted = release_version(args.version)
        except ValueError as exc:
            parser.error(str(exc))

    output = os.environ.get("GITHUB_OUTPUT")
    if args.json:
        data = json.loads(args.json.read_text(encoding="utf-8"))
    elif wanted is not None:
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
    if wanted is not None and version != wanted:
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
