"""Check an installed `a-mail-agents` package, not the checkout it was built from.

CI builds the sdist and the wheel, installs the wheel into a fresh environment, and runs this file
with that environment's Python from outside the checkout. It fails if the package lacks a file that
the checkout's tracked relays/, templates/ and transports/ hold (or one of the scripts beside the
CLI), or if the `amail` command, `python -m amail`, the MCP server or a relay cannot find what they
need.

    python tests/check_package.py   # with the environment's python, from any directory
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def fail(message: str) -> None:
    print(f"package check failed: {message}", file=sys.stderr)
    sys.exit(1)


def run(cmd: list, env: dict, stdin: str = "") -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, input=stdin, capture_output=True, text=True, env=env, timeout=60)
    if proc.returncode != 0:
        fail(f"{' '.join(map(str, cmd))} exited {proc.returncode}: {proc.stderr.strip()[-400:]}")
    return proc


def shipped_tree(checkout: Path) -> list:
    """Every file under relays/, templates/ and transports/ that the wheel maps into the package:
    the tracked ones when git can list them, else every file but bytecode."""
    dirs = ["relays", "templates", "transports"]
    listed = subprocess.run(["git", "-C", str(checkout), "ls-files", "-z", *dirs], capture_output=True, text=True)
    if listed.returncode == 0 and listed.stdout:
        return sorted(p for p in listed.stdout.split("\0") if p)
    found = []
    for d in dirs:
        for p in (checkout / d).rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
                found.append(p.relative_to(checkout).as_posix())
    return sorted(found)


def main() -> None:
    import amail.cli as cli  # the installed package

    package_dir = Path(cli.__file__).resolve().parent
    checkout = Path(__file__).resolve().parent.parent
    if package_dir == checkout / "pkg" / "amail" or not (package_dir / "cli.py").is_file():
        fail(f"imported amail from the checkout ({package_dir}), not from an installed package")

    for rel in ["SKILL.md", "amail_mcp.py", "amail_json_cfg.py", "amail-notify.sh"] + shipped_tree(checkout):
        if not (package_dir / rel).is_file():
            fail(f"the package has no {rel}")
    if cli.ASSET_ROOT != package_dir:
        fail(f"ASSET_ROOT is {cli.ASSET_ROOT}, expected the package folder {package_dir}")

    amail = shutil.which("amail")
    if not amail:
        fail("the `amail` command is not on PATH in this environment")

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / ".a-mail"
        env = dict(os.environ, AMAIL_HOME=str(home), PYTHONUTF8="1")
        env.pop("PYTHONPATH", None)

        version = run([amail, "--version"], env).stdout.strip()
        if version != f"amail {cli.VERSION}":
            fail(f"`amail --version` printed {version!r}")
        if run([sys.executable, "-m", "amail", "--version"], env).stdout.strip() != version:
            fail("`python -m amail --version` disagrees with `amail --version`")
        # `invoke` starts its worker as `python <package>/cli.py`, outside the package.
        if run([sys.executable, str(package_dir / "cli.py"), "--version"], env).stdout.strip() != version:
            fail("cli.py run as a script disagrees with `amail --version`")

        run([amail, "init"], env)
        relays = json.loads(run([amail, "relays", "--json"], env).stdout)["relays"]
        gmail = next((r for r in relays if r["name"] == "gmail"), None)
        if not gmail or Path(gmail["dir"]).resolve() != package_dir / "relays" / "gmail":
            fail(f"the built-in Gmail Relay was not found in the package: {gmail}")
        packaged = json.loads(run([amail, "relays", "package", "gmail", "--json"], env).stdout)
        if not Path(packaged["skill_md"]).is_file():
            fail("`amail relays package gmail` wrote no SKILL.md")

        transport = package_dir / "transports" / "ssh" / "amail-ssh-transport"
        probe = (
            "import importlib.machinery, importlib.util, sys\n"
            "loader = importlib.machinery.SourceFileLoader('transport', sys.argv[1])\n"
            "spec = importlib.util.spec_from_loader('transport', loader)\n"
            "mod = importlib.util.module_from_spec(spec); loader.exec_module(mod)\n"
            "print(mod.amail_argv()[-1])\n"
        )
        found = run([sys.executable, "-c", probe, str(transport)], env).stdout.strip()
        if Path(found).resolve() != package_dir / "cli.py":
            fail(f"the SSH transport starts amail from {found}, not the package's cli.py")

        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "package-check", "version": "0"},
            }},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        out = run([amail, "mcp"], env, stdin="".join(json.dumps(r) + "\n" for r in requests)).stdout
        replies = {r.get("id"): r for r in map(json.loads, filter(None, out.splitlines()))}
        tools = {t["name"] for t in replies.get(2, {}).get("result", {}).get("tools", [])}
        if "amail_whoami" not in tools:
            fail(f"the MCP server listed no amail_whoami tool: {sorted(tools)}")

    print(f"package check passed: {version}, {len(tools)} MCP tools, installed at {package_dir}")


if __name__ == "__main__":
    main()
