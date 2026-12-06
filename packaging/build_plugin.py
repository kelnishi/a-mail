#!/usr/bin/env python3
"""Refresh plugin/ from the repository's own files, or check that it matches them.

Every plugin directory reads one folder of the repository and runs only files inside it, so plugin/
holds copies of the CLI, the MCP server, the relays, the templates and the skill with its references. The manifests,
MCP entries and hook files in plugin/ are written by hand; this script copies the rest and writes
VERSION from bin/amail into each manifest.

    python3 packaging/build_plugin.py           # refresh plugin/
    python3 packaging/build_plugin.py --check   # exit 1, listing each difference, if plugin/ is stale
"""

from __future__ import annotations

import argparse
import filecmp
import json
import re
import shutil
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"

# (source in the repository, destination in plugin/). A folder is copied whole.
COPIES: List[Tuple[str, str]] = [
    ("bin/amail", "lib/amail"),
    ("bin/amail_mcp.py", "lib/amail_mcp.py"),
    ("bin/amail_journal.py", "lib/amail_journal.py"),
    ("bin/amail_report.py", "lib/amail_report.py"),
    ("bin/amail_monitor.py", "lib/amail_monitor.py"),
    ("bin/amail_json_cfg.py", "lib/amail_json_cfg.py"),
    ("relays", "relays"),
    ("templates", "templates"),
    ("skills/a-mail", "skills/a-mail"),
    ("LICENSE", "LICENSE"),
]
MANIFESTS = [".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json", ".codex-plugin/plugin.json"]
IGNORED = {"__pycache__", ".DS_Store"}


def version() -> str:
    match = re.search(r'^VERSION = "([^"]+)"', (ROOT / "bin/amail").read_text(encoding="utf-8"), re.M)
    if not match:
        raise SystemExit("VERSION not found in bin/amail")
    return match.group(1)


def files_under(base: Path) -> List[Path]:
    if base.is_file():
        return [Path()]
    return sorted(
        p.relative_to(base)
        for p in base.rglob("*")
        if p.is_file() and not (IGNORED & set(p.relative_to(base).parts)) and not p.name.endswith(".pyc")
    )


def differences() -> List[str]:
    found: List[str] = []
    for src_name, dst_name in COPIES:
        src, dst = ROOT / src_name, PLUGIN / dst_name
        want, have = files_under(src), (files_under(dst) if dst.exists() else [])
        for rel in sorted(set(want) | set(have)):
            s, d = src / rel, dst / rel
            label = f"plugin/{dst_name}" + (f"/{rel}" if str(rel) != "." else "")
            if not d.exists():
                found.append(f"missing: {label}")
            elif not s.exists():
                found.append(f"extra: {label}")
            elif not filecmp.cmp(s, d, shallow=False):
                found.append(f"stale: {label}")
    v = version()
    for name in MANIFESTS:
        data = json.loads((PLUGIN / name).read_text(encoding="utf-8"))
        if data.get("version") != v:
            found.append(f"version: plugin/{name} says {data.get('version')}, bin/amail says {v}")
    return found


def refresh() -> None:
    for src_name, dst_name in COPIES:
        src, dst = ROOT / src_name, PLUGIN / dst_name
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*IGNORED, "*.pyc"))
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    v = version()
    for name in MANIFESTS:
        path = PLUGIN / name
        data = json.loads(path.read_text(encoding="utf-8"))
        data["version"] = v
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="Report differences instead of refreshing.")
    args = parser.parse_args()
    if args.check:
        found = differences()
        for line in found:
            print(line)
        if found:
            print("plugin/ is stale: run python3 packaging/build_plugin.py", file=sys.stderr)
        return 1 if found else 0
    refresh()
    print(f"plugin/ refreshed at {version()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
