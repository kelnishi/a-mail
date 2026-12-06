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
    proc = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
    if proc.returncode != 0:
        fail(f"{' '.join(map(str, cmd))} exited {proc.returncode}: {proc.stderr.strip()[-400:]}")
    return proc


def shipped_tree(checkout: Path) -> list:
    """Every file under skills/, relays/, templates/ and transports/ that the wheel maps into the package:
    the tracked ones when git can list them, else every file but bytecode."""
    dirs = ["skills", "relays", "templates", "transports"]
    listed = subprocess.run(["git", "-C", str(checkout), "ls-files", "-z", *dirs], capture_output=True, text=True, encoding="utf-8")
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

    for rel in ["amail_mcp.py", "amail_journal.py", "amail_report.py", "amail_monitor.py", "amail_json_cfg.py", "amail-notify.sh"] + shipped_tree(checkout):
        if not (package_dir / rel).is_file():
            fail(f"the package has no {rel}")
    if cli.ASSET_ROOT != package_dir:
        fail(f"ASSET_ROOT is {cli.ASSET_ROOT}, expected the package folder {package_dir}")

    amail = shutil.which("amail")
    if not amail:
        fail("the `amail` command is not on PATH in this environment")
    # `uvx a-mail-agents mcp`, the MCP Registry's launch command, runs this one.
    named = shutil.which("a-mail-agents")
    if not named:
        fail("the `a-mail-agents` command is not on PATH in this environment")

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / ".a-mail"
        env = dict(os.environ, AMAIL_HOME=str(home), PYTHONUTF8="1")
        env.pop("PYTHONPATH", None)

        version = run([amail, "--version"], env).stdout.strip()
        if version != f"amail {cli.VERSION}":
            fail(f"`amail --version` printed {version!r}")
        if run([named, "--version"], env).stdout.strip() != version:
            fail("`a-mail-agents --version` disagrees with `amail --version`")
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

    written = check_setup(amail, package_dir, cli.VERSION)
    print(
        f"package check passed: {version}, {len(tools)} MCP tools, setup wrote {written} files outside the package, "
        f"installed at {package_dir}"
    )


def snapshot(root: Path) -> dict:
    """Files and links under `root`, except Python's own caches (macOS's system Python keeps its
    bytecode under ~/Library/Caches/com.apple.python)."""
    found = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if Path(dirpath, d) != root / "Library" / "Caches"]
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            if p.is_symlink():
                found[p] = ("link", os.readlink(p))
            elif p.is_file():
                found[p] = ("file", p.read_bytes(), p.stat().st_mtime_ns)
    return found


def check_setup(amail: str, package_dir: Path, version: str) -> int:
    """`amail setup` from the package, into a temporary HOME: a dry run writes nothing, and a real run
    points nothing into the package's versioned site-packages folder except through the launcher."""
    site_packages = package_dir.parent
    needles = {str(site_packages), site_packages.as_posix(), json.dumps(str(site_packages))[1:-1]}
    with tempfile.TemporaryDirectory() as tmp:
        user_home = Path(tmp).resolve() / "home"
        home = user_home / ".a-mail"
        for d in (".claude", ".gemini/config", ".codex", ".t3/userdata"):
            (user_home / d).mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if k not in ("AMAIL_HOME", "CODEX_HOME", "T3CODE_HOME", "PYTHONPATH")}
        env.update(HOME=str(user_home), USERPROFILE=str(user_home), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")

        before = snapshot(user_home)
        run([amail, "setup", "--home", str(home), "--dry-run"], env)
        if snapshot(user_home) != before or home.exists():
            fail("`amail setup --dry-run` wrote to the home directory")

        run([amail, "setup", "--home", str(home), "--no-notifier"], env)
        record = json.loads((home / "state" / "install.json").read_text(encoding="utf-8"))
        if Path(record["asset_root"]).resolve() != package_dir or record["version"] != version:
            fail(f"install.json records {record['asset_root']} at {record['version']}, not the package")
        if record["source"] not in ("pip", "pipx", "uv", "brew"):
            fail(f"install.json names the source {record['source']!r} for a package")

        launchers = {home / "bin" / "amail", home / "bin" / "amail.cmd", home / "state" / "install.json"}
        files = snapshot(user_home)
        for path, entry in files.items():
            if path in launchers:
                continue
            if entry[0] == "link" and site_packages in Path(os.path.realpath(path)).parents:
                fail(f"setup linked {path} into the package ({entry[1]})")
            if entry[0] == "file" and any(n.encode("utf-8") in entry[1] for n in needles):
                fail(f"setup wrote the package's site-packages path into {path}")
        if os.name != "nt":
            out = run([str(home / "bin" / "amail"), "--version"], env).stdout.strip()
            if out != f"amail {version}":
                fail(f"the launcher printed {out!r}")

        second = run([amail, "setup", "--home", str(home), "--no-notifier"], env).stdout
        changed = [l.strip() for l in second.splitlines() if l.startswith("  [") and not l.startswith(("  [ok]", "  [skip]"))]
        if changed or snapshot(user_home) != files:
            fail(f"a second `amail setup` changed something: {changed}")

        # `amail update` reads the record: a wheel in a plain virtual environment upgrades with that
        # environment's pip, then reruns setup from the record. --dry-run only prints both commands.
        planned = run([amail, "update", "--home", str(home), "--dry-run"], env).stdout
        if record["source"] == "pip" and "-m pip install --upgrade a-mail-agents" not in planned:
            fail(f"`amail update --dry-run` planned no pip upgrade: {planned!r}")
        if "setup --home" not in planned or "--from-record" not in planned:
            fail(f"`amail update --dry-run` planned no setup --from-record: {planned!r}")
        if snapshot(user_home) != files:
            fail("`amail update --dry-run` changed something")
        return sum(1 for p, e in files.items() if e[0] == "file" and p not in launchers)


if __name__ == "__main__":
    main()
