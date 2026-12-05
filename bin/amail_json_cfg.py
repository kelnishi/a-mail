#!/usr/bin/env python3
"""Safe, permission-preserving JSON config merger for a-mail install/uninstall.

Guarantees:
- Preserves existing file permissions (e.g. 0600 on ~/.claude.json); newly
  created files default to 0600 (never world-readable).
- Uses unique tempfile.mkstemp in the target directory + fsync + os.replace.
- Writes a one-time 0600 backup (<path>.a-mail.bak) before the first edit of an
  existing file.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict

_CLAUDE_HOOK_RE = re.compile(r'amail(?:\.cmd)?["\']?\s+hook-check\s+claude\b')


def _format_hook_cmd(amail_cmd: str, *hook_args: str) -> str:
    """Format a SessionStart hook command, quoting amail_cmd when needed.

    Windows paths (e.g. C:/... or C:\\...) must be double-quoted so cmd.exe
    does not split on '/' switches and resolves amail.cmd via PATHEXT; any path
    containing whitespace must also be quoted for both cmd.exe and POSIX sh.
    """
    needs_quotes = (
        any(ch.isspace() for ch in amail_cmd)
        or "\\" in amail_cmd
        or (len(amail_cmd) >= 2 and amail_cmd[1] == ":" and amail_cmd[0].isalpha())
    )
    if needs_quotes and not (len(amail_cmd) >= 2 and amail_cmd[0] == '"' and amail_cmd[-1] == '"'):
        exe = f'"{amail_cmd}"'
    else:
        exe = amail_cmd
    return " ".join([exe, *hook_args])


def _create_one_time_backup(target: Path, raw_bytes: bytes) -> None:
    backup = Path(f"{target}.a-mail.bak")
    if backup.exists():
        return
    fd = os.open(str(backup), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw_bytes)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        try:
            backup.unlink()
        except OSError:
            pass
        raise


def update_json_file(
    path: Path,
    mutator: Callable[[Dict[str, Any]], bool],
    create_if_missing: bool = True,
) -> bool:
    """Load JSON object at `path`, run `mutator(data)`, and atomically save if changed.

    Returns True if the file was written, False if skipped/unchanged.
    """
    existed = path.exists()
    if not existed and not create_if_missing:
        return False

    orig_mode = 0o600
    raw_bytes = b""
    data: Dict[str, Any] = {}

    if existed:
        st = path.stat()
        orig_mode = stat.S_IMODE(st.st_mode)
        raw_bytes = path.read_bytes()
        text = raw_bytes.decode("utf-8")
        if text.startswith("\ufeff"):
            text = text[1:]
        text = text.strip()
        if text:
            loaded = json.loads(text)
            if not isinstance(loaded, dict):
                raise SystemExit(f"Expected JSON object in {path}")
            data = loaded
    else:
        path.parent.mkdir(parents=True, exist_ok=True)

    changed = mutator(data)
    if not changed and existed:
        return False

    if existed:
        _create_one_time_backup(path, raw_bytes)

    rendered = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".amail-tmp-", suffix=".json", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, orig_mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(rendered)
            fh.flush()
            os.fsync(fh.fileno())
        if not hasattr(os, "fchmod"):
            try:
                os.chmod(tmp_path, orig_mode)
            except OSError:
                pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise

    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="amail_json_cfg.py")
    sub = parser.add_subparsers(dest="action", required=True)

    p_sh_agy = sub.add_parser("set-agy-hook")
    p_sh_agy.add_argument("path")
    p_sh_agy.add_argument("amail_cmd")

    p_uh_agy = sub.add_parser("unset-agy-hook")
    p_uh_agy.add_argument("path")

    p_sh_claude = sub.add_parser("set-claude-hook")
    p_sh_claude.add_argument("path")
    p_sh_claude.add_argument("amail_cmd")

    p_uh_claude = sub.add_parser("unset-claude-hook")
    p_uh_claude.add_argument("path")

    p_set_mcp = sub.add_parser("set-mcp")
    p_set_mcp.add_argument("path")
    p_set_mcp.add_argument("amail_cmd")
    p_set_mcp.add_argument("agent", help="Soft default harness (AMAIL_DEFAULT_AGENT), or '-' for none.")
    p_set_mcp.add_argument("--stdio-type", action="store_true")
    p_set_mcp.add_argument(
        "--ui",
        default=None,
        help="Pin the session UI prefix (AMAIL_UI), for hosts that run several harnesses (T3 Code).",
    )
    p_set_mcp.add_argument(
        "--script",
        help="Run amail_cmd (an interpreter) with this CLI script before 'mcp'; for harnesses on Windows, which start a program and not a sh launcher.",
    )

    p_unset_mcp = sub.add_parser("unset-mcp")
    p_unset_mcp.add_argument("path")

    p_sw = sub.add_parser("set-claude-sandbox-write", help="Let Claude Code's sandbox write to a directory.")
    p_sw.add_argument("path")
    p_sw.add_argument("dir")

    p_usw = sub.add_parser("unset-claude-sandbox-write")
    p_usw.add_argument("path")
    p_usw.add_argument("dir")

    args = parser.parse_args(argv)
    target = Path(args.path).expanduser()

    if args.action == "set-agy-hook":
        target_cmd = _format_hook_cmd(args.amail_cmd, "hook-check", "antigravity", "--format", "antigravity")

        def mutate(data: Dict[str, Any]) -> bool:
            desired = {
                "SessionStart": [
                    {
                        "type": "command",
                        "command": target_cmd,
                        "timeout": 5,
                    }
                ]
            }
            if data.get("a-mail-inbox") == desired:
                return False
            data["a-mail-inbox"] = desired
            return True

        update_json_file(target, mutate, create_if_missing=True)
        return 0

    if args.action == "unset-agy-hook":
        def mutate(data: Dict[str, Any]) -> bool:
            if "a-mail-inbox" not in data:
                return False
            del data["a-mail-inbox"]
            return True

        if update_json_file(target, mutate, create_if_missing=False):
            print(f"[removed] a-mail-inbox hook from {target}")
        return 0

    if args.action == "set-claude-hook":
        target_cmd = _format_hook_cmd(args.amail_cmd, "hook-check", "claude", "--format", "claude")

        def mutate(data: Dict[str, Any]) -> bool:
            hooks = data.setdefault("hooks", {})
            session_start = hooks.setdefault("SessionStart", [])
            for entry in session_start:
                for h in entry.get("hooks", []):
                    cmd = str(h.get("command", ""))
                    if _CLAUDE_HOOK_RE.search(cmd):
                        if cmd == target_cmd:
                            return False
                        h["command"] = target_cmd
                        return True
            session_start.append(
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": target_cmd,
                        }
                    ]
                }
            )
            return True

        update_json_file(target, mutate, create_if_missing=True)
        return 0

    if args.action == "unset-claude-hook":
        def mutate(data: Dict[str, Any]) -> bool:
            hooks = data.get("hooks")
            if not isinstance(hooks, dict) or not isinstance(hooks.get("SessionStart"), list):
                return False
            new_list = []
            removed = False
            for entry in hooks["SessionStart"]:
                sub_hooks = [
                    h
                    for h in entry.get("hooks", [])
                    if not _CLAUDE_HOOK_RE.search(str(h.get("command", "")))
                ]
                if len(sub_hooks) != len(entry.get("hooks", [])):
                    removed = True
                if sub_hooks:
                    entry["hooks"] = sub_hooks
                    new_list.append(entry)
            if not removed:
                return False
            if new_list:
                hooks["SessionStart"] = new_list
            else:
                del hooks["SessionStart"]
            return True

        if update_json_file(target, mutate, create_if_missing=False):
            print(f"[removed] a-mail SessionStart hook from {target}")
        return 0

    if args.action == "set-mcp":
        env: Dict[str, str] = {}
        if args.agent and args.agent != "-":
            env["AMAIL_DEFAULT_AGENT"] = args.agent
        if args.ui:
            env["AMAIL_UI"] = args.ui
        entry: Dict[str, Any] = {
            "command": args.amail_cmd,
            "args": [args.script, "mcp"] if args.script else ["mcp"],
            "env": env,
        }
        if args.stdio_type:
            entry = {"type": "stdio", **entry}

        def mutate(data: Dict[str, Any]) -> bool:
            servers = data.setdefault("mcpServers", {})
            if servers.get("a-mail") == entry:
                return False
            servers["a-mail"] = entry
            return True

        update_json_file(target, mutate, create_if_missing=True)
        return 0

    if args.action == "set-claude-sandbox-write":
        def mutate(data: Dict[str, Any]) -> bool:
            fs = data.setdefault("sandbox", {}).setdefault("filesystem", {})
            allow = fs.setdefault("allowWrite", [])
            if not isinstance(allow, list):
                raise SystemExit(f"sandbox.filesystem.allowWrite in {target} is not a list; left unchanged")
            if args.dir in allow:
                return False
            allow.append(args.dir)
            return True

        update_json_file(target, mutate, create_if_missing=True)
        return 0

    if args.action == "unset-claude-sandbox-write":
        def mutate(data: Dict[str, Any]) -> bool:
            allow = ((data.get("sandbox") or {}).get("filesystem") or {}).get("allowWrite")
            if not isinstance(allow, list) or args.dir not in allow:
                return False
            allow.remove(args.dir)
            return True

        if update_json_file(target, mutate, create_if_missing=False):
            print(f"[removed] {args.dir} from sandbox.filesystem.allowWrite in {target}")
        return 0

    if args.action == "unset-mcp":
        def mutate(data: Dict[str, Any]) -> bool:
            servers = data.get("mcpServers")
            if not isinstance(servers, dict) or "a-mail" not in servers:
                return False
            del servers["a-mail"]
            return True

        if update_json_file(target, mutate, create_if_missing=False):
            print(f"[removed] a-mail MCP server from {target}")
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
