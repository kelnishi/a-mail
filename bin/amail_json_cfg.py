#!/usr/bin/env python3
"""Safe, permission-preserving config merger for `amail setup` and `amail uninstall`: JSON
files, and the a-mail block in Codex's TOML config. `bin/amail` imports the functions below;
the command line (`amail_json_cfg.py <action> ...`) runs the same functions.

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
from typing import Any, Callable, Dict, List, Optional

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

    _atomic_write(path, (json.dumps(data, indent=2) + "\n").encode("utf-8"), orig_mode, ".json")
    return True


def _atomic_write(path: Path, rendered: bytes, orig_mode: int, suffix: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".amail-tmp-", suffix=suffix, dir=str(path.parent))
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


# Codex keeps its config in TOML, which the standard library reads (3.11+) but cannot write.
# a-mail owns one block, between these markers at the end of the file, and rewrites or removes
# only that block; everything else in the file is left byte for byte.
CODEX_BLOCK_START = "# >>> a-mail (written by a-mail's install.sh; uninstall.sh removes this block)"
CODEX_BLOCK_END = "# <<< a-mail"


def _toml_str(value: str) -> str:
    # A JSON string with ASCII escapes is a valid TOML basic string.
    return json.dumps(value)


def _split_codex_block(text: str) -> tuple[str, str]:
    """Returns (the file without a-mail's block, the block's text or '')."""
    start = text.find(CODEX_BLOCK_START)
    if start < 0:
        return text, ""
    end = text.find(CODEX_BLOCK_END, start)
    if end < 0:
        raise SystemExit(f"a-mail's block in the Codex config has no end marker ({CODEX_BLOCK_END!r}); left unchanged")
    end += len(CODEX_BLOCK_END)
    nl = _newline(text)
    before, after = text[:start].rstrip("\r\n"), text[end:].lstrip("\r\n")
    rest = nl.join(part for part in (before, after) if part).rstrip("\r\n")
    return (rest + nl) if rest else "", text[start:end]


def _newline(text: str) -> str:
    """The file's own line ending, so a-mail's block matches it (CRLF on a Windows-edited file)."""
    return "\r\n" if "\r\n" in text else "\n"


_TOML_HEADER_RE = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(?:#.*)?$")
_TOML_TOP_KEY_RE = re.compile(r"^\s*([A-Za-z0-9_\-]+)\s*[.=]")


def _toml_outline(text: str) -> Dict[str, Any]:
    """Without tomllib (Python < 3.11): the tables a-mail's block would collide with, found
    from table headers and top-level dotted keys. Enough to skip what the user set; not a parser."""
    found: Dict[str, Any] = {}
    in_root = True
    for line in text.splitlines():
        m = _TOML_HEADER_RE.match(line)
        if m:
            in_root = False
            parts = [s.strip().strip("\"'") for s in m.group(1).split(".")]
            if parts[:2] == ["mcp_servers", "a-mail"]:
                found.setdefault("mcp_servers", {})["a-mail"] = {}
            if parts[0] == "sandbox_workspace_write":
                found["sandbox_workspace_write"] = {}
            continue
        k = _TOML_TOP_KEY_RE.match(line)
        if in_root and k:
            if k.group(1) == "sandbox_workspace_write":
                found["sandbox_workspace_write"] = {}
            if k.group(1) == "mcp_servers" and re.match(r"^\s*mcp_servers\s*\.\s*[\"']?a-mail\b", line):
                found.setdefault("mcp_servers", {})["a-mail"] = {}
    return found


def _parse_toml(text: str, path: Path) -> Dict[str, Any]:
    try:
        import tomllib  # type: ignore[import-not-found]
    except ImportError:  # Python < 3.11: checked by outline only; the backup keeps the original.
        return _toml_outline(text)
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise SystemExit(f"{path} would not parse as TOML after a-mail's edit ({exc}); left unchanged")


def codex_block(
    outside: Dict[str, Any],
    mcp_cmd: Optional[str],
    script: Optional[str],
    hook_cmd: Optional[str],
    sandbox_dir: Optional[str],
) -> tuple[str, List[str]]:
    """The block's text, and what was skipped because the user configured it outside the block."""
    skipped: List[str] = []
    lines: List[str] = []
    if mcp_cmd:
        if "a-mail" in (outside.get("mcp_servers") or {}):
            skipped.append("mcp_servers.a-mail is already set outside a-mail's block; left as it is")
        else:
            args = [script, "mcp"] if script else ["mcp"]
            lines += [
                "[mcp_servers.a-mail]",
                f"command = {_toml_str(mcp_cmd)}",
                "args = [" + ", ".join(_toml_str(a) for a in args) + "]",
                "",
                "[mcp_servers.a-mail.env]",
                'AMAIL_DEFAULT_AGENT = "codex"',
                "",
            ]
    if hook_cmd:
        lines += [
            "[[hooks.SessionStart]]",
            "matcher = \"startup|resume|clear\"",
            "",
            "[[hooks.SessionStart.hooks]]",
            'type = "command"',
            f"command = {_toml_str(_format_hook_cmd(hook_cmd, 'hook-check', 'codex', '--format', 'codex'))}",
            "timeout = 10",
            "",
        ]
    if sandbox_dir:
        if "sandbox_workspace_write" in outside:
            skipped.append(
                "[sandbox_workspace_write] is already set outside a-mail's block; add "
                f"{_toml_str(sandbox_dir)} to its writable_roots yourself"
            )
        else:
            lines += ["[sandbox_workspace_write]", f"writable_roots = [{_toml_str(sandbox_dir)}]", ""]
    if not lines:
        return "", skipped
    return "\n".join([CODEX_BLOCK_START, *lines, CODEX_BLOCK_END]), skipped


def update_codex_config(path: Path, make_block: Callable[[Dict[str, Any]], tuple[str, List[str]]]) -> tuple[bool, List[str]]:
    """Replace a-mail's block in Codex's config.toml (an empty block removes it). Returns
    (written, skipped)."""
    existed = path.exists()
    raw = path.read_bytes() if existed else b""
    text = raw.decode("utf-8")
    if text.startswith("\ufeff"):
        text = text[1:]
    rest, old_block = _split_codex_block(text)
    outside = _parse_toml(rest, path)
    block, skipped = make_block(outside)
    nl = _newline(text)
    block = block.replace("\n", nl)
    if block == old_block:
        return False, skipped
    new_text = (rest + (nl if rest else "") + block + nl) if block else rest
    _parse_toml(new_text, path)
    if existed:
        _create_one_time_backup(path, raw)
        mode = stat.S_IMODE(path.stat().st_mode)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = 0o600
    _atomic_write(path, new_text.encode("utf-8"), mode, ".toml")
    return True, skipped


# --- The edits `amail setup` and `amail uninstall` make. Each returns True when it wrote the file.


def set_agy_hook(path: Path, amail_cmd: str) -> bool:
    """Antigravity's SessionStart hook, under the `a-mail-inbox` key of hooks.json."""
    desired = {
        "SessionStart": [
            {
                "type": "command",
                "command": _format_hook_cmd(amail_cmd, "hook-check", "antigravity", "--format", "antigravity"),
                "timeout": 5,
            }
        ]
    }

    def mutate(data: Dict[str, Any]) -> bool:
        if data.get("a-mail-inbox") == desired:
            return False
        data["a-mail-inbox"] = desired
        return True

    return update_json_file(path, mutate, create_if_missing=True)


def unset_agy_hook(path: Path) -> bool:
    def mutate(data: Dict[str, Any]) -> bool:
        if "a-mail-inbox" not in data:
            return False
        del data["a-mail-inbox"]
        return True

    return update_json_file(path, mutate, create_if_missing=False)


def set_claude_hook(path: Path, amail_cmd: str) -> bool:
    """Claude Code's SessionStart hook in settings.json, beside the user's own hooks."""
    target_cmd = _format_hook_cmd(amail_cmd, "hook-check", "claude", "--format", "claude")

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
        session_start.append({"hooks": [{"type": "command", "command": target_cmd}]})
        return True

    return update_json_file(path, mutate, create_if_missing=True)


def unset_claude_hook(path: Path) -> bool:
    def mutate(data: Dict[str, Any]) -> bool:
        hooks = data.get("hooks")
        if not isinstance(hooks, dict) or not isinstance(hooks.get("SessionStart"), list):
            return False
        new_list = []
        removed = False
        for entry in hooks["SessionStart"]:
            sub_hooks = [h for h in entry.get("hooks", []) if not _CLAUDE_HOOK_RE.search(str(h.get("command", "")))]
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

    return update_json_file(path, mutate, create_if_missing=False)


def mcp_entry(
    amail_cmd: str,
    agent: Optional[str],
    stdio_type: bool = False,
    ui: Optional[str] = None,
    script: Optional[str] = None,
) -> Dict[str, Any]:
    """The `a-mail` entry under mcpServers. `agent` is the soft default harness, or None/'-'."""
    env: Dict[str, str] = {}
    if agent and agent != "-":
        env["AMAIL_DEFAULT_AGENT"] = agent
    if ui:
        env["AMAIL_UI"] = ui
    entry: Dict[str, Any] = {"command": amail_cmd, "args": [script, "mcp"] if script else ["mcp"], "env": env}
    if stdio_type:
        entry = {"type": "stdio", **entry}
    return entry


def set_mcp(
    path: Path,
    amail_cmd: str,
    agent: Optional[str],
    stdio_type: bool = False,
    ui: Optional[str] = None,
    script: Optional[str] = None,
) -> bool:
    entry = mcp_entry(amail_cmd, agent, stdio_type=stdio_type, ui=ui, script=script)

    def mutate(data: Dict[str, Any]) -> bool:
        servers = data.setdefault("mcpServers", {})
        if servers.get("a-mail") == entry:
            return False
        servers["a-mail"] = entry
        return True

    return update_json_file(path, mutate, create_if_missing=True)


def unset_mcp(path: Path) -> bool:
    def mutate(data: Dict[str, Any]) -> bool:
        servers = data.get("mcpServers")
        if not isinstance(servers, dict) or "a-mail" not in servers:
            return False
        del servers["a-mail"]
        return True

    return update_json_file(path, mutate, create_if_missing=False)


def set_claude_sandbox_write(path: Path, directory: str) -> bool:
    def mutate(data: Dict[str, Any]) -> bool:
        fs = data.setdefault("sandbox", {}).setdefault("filesystem", {})
        allow = fs.setdefault("allowWrite", [])
        if not isinstance(allow, list):
            raise SystemExit(f"sandbox.filesystem.allowWrite in {path} is not a list; left unchanged")
        if directory in allow:
            return False
        allow.append(directory)
        return True

    return update_json_file(path, mutate, create_if_missing=True)


def unset_claude_sandbox_write(path: Path, directory: str) -> bool:
    def mutate(data: Dict[str, Any]) -> bool:
        allow = ((data.get("sandbox") or {}).get("filesystem") or {}).get("allowWrite")
        if not isinstance(allow, list) or directory not in allow:
            return False
        allow.remove(directory)
        return True

    return update_json_file(path, mutate, create_if_missing=False)


def set_codex(
    path: Path,
    mcp_cmd: Optional[str] = None,
    script: Optional[str] = None,
    hook_cmd: Optional[str] = None,
    sandbox_write: Optional[str] = None,
) -> tuple[bool, List[str]]:
    """a-mail's block in Codex's config.toml. Returns (written, what was skipped)."""
    return update_codex_config(path, lambda outside: codex_block(outside, mcp_cmd, script, hook_cmd, sandbox_write))


def unset_codex(path: Path) -> bool:
    return path.exists() and update_codex_config(path, lambda outside: ("", []))[0]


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

    p_codex = sub.add_parser("set-codex", help="Write a-mail's block in Codex's config.toml.")
    p_codex.add_argument("path")
    p_codex.add_argument("--mcp-cmd", help="Register the MCP server, started with this program.")
    p_codex.add_argument("--script", help="As for set-mcp: the CLI script the MCP program runs, for Windows.")
    p_codex.add_argument("--hook-cmd", help="Add the SessionStart hook, run with this amail launcher.")
    p_codex.add_argument("--sandbox-write", metavar="DIR", help="Add DIR to sandbox_workspace_write.writable_roots.")

    p_ucodex = sub.add_parser("unset-codex")
    p_ucodex.add_argument("path")

    args = parser.parse_args(argv)
    target = Path(args.path).expanduser()

    if args.action == "set-agy-hook":
        set_agy_hook(target, args.amail_cmd)
    elif args.action == "unset-agy-hook":
        if unset_agy_hook(target):
            print(f"[removed] a-mail-inbox hook from {target}")
    elif args.action == "set-claude-hook":
        set_claude_hook(target, args.amail_cmd)
    elif args.action == "unset-claude-hook":
        if unset_claude_hook(target):
            print(f"[removed] a-mail SessionStart hook from {target}")
    elif args.action == "set-mcp":
        set_mcp(target, args.amail_cmd, args.agent, stdio_type=args.stdio_type, ui=args.ui, script=args.script)
    elif args.action == "unset-mcp":
        if unset_mcp(target):
            print(f"[removed] a-mail MCP server from {target}")
    elif args.action == "set-claude-sandbox-write":
        set_claude_sandbox_write(target, args.dir)
    elif args.action == "unset-claude-sandbox-write":
        if unset_claude_sandbox_write(target, args.dir):
            print(f"[removed] {args.dir} from sandbox.filesystem.allowWrite in {target}")
    elif args.action == "set-codex":
        _, skipped = set_codex(target, args.mcp_cmd, args.script, args.hook_cmd, args.sandbox_write)
        for note in skipped:
            print(f"[skipped] {note}")
    elif args.action == "unset-codex":
        if unset_codex(target):
            print(f"[removed] a-mail block from {target}")
    else:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
