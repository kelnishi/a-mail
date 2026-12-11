#!/usr/bin/env python3
"""The a-mail monitor: the bus administrator's live view and its actions (docs/MONITOR.md).

Standard library only (Python 3.9+). `snapshot` reads what is waiting, running and moving: the bus's
folders through `bin/amail`'s own readers, `state/` for subagent runs, waits, pokes and endorsements,
and the journal's newest records. `render_text` draws a snapshot for a terminal, and `serve` draws
the same snapshot as a page on 127.0.0.1.

The actions act as `admin`, the one address only this module writes mail from. Each is journaled
before the change it makes, and a change the journal cannot record is not made. A message changes
only while it is held: renamed to a hidden name in its own folder, where no session can pick it up.

`core` is the loaded `bin/amail` module, as in `bin/amail_report.py`.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hmac
import html
import json
import os
import secrets
import shutil
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

ADMIN = "admin"
HOLD_PREFIX = ".amail-monitor-hold."
# A hold older than this belongs to a monitor that stopped mid-change; the next action puts it back.
HOLD_STALE_SECONDS = 60
NOTE_MAX_CHARS = 2000
REASON_MAX_CHARS = 500
EVENTS_DEFAULT = 15
INTERVAL_DEFAULT = 2.0
INTERVAL_MIN = 0.5
ADMIN_STATUSES = ("completed", "rejected")
POST_MAX_BYTES = 256 * 1024
MINT_HINT = "To issue a ticket, ask the agent that will do the work, in its own app."
ACTIONS = ("send", "edit", "delete", "archive", "poke", "extend", "revoke")


# --- Reading -----------------------------------------------------------------------------------


def _ms(dt: Optional[datetime.datetime]) -> Optional[int]:
    return int(dt.timestamp() * 1000) if dt is not None else None


def _s(value: Any) -> Optional[str]:
    return None if value is None else str(value)


def _read_message(core: Any, path: Path) -> Optional[Tuple[str, Dict[str, Any], str]]:
    try:
        text = path.read_bytes().decode("utf-8")
        meta, body = core.parse_message_text(text)
    except (OSError, UnicodeDecodeError, ValueError, core.AmailError):
        return None
    return text, meta, body


def _message_row(core: Any, label: str, path: Path) -> Optional[Dict[str, Any]]:
    got = _read_message(core, path)
    try:
        size = path.stat().st_size
    except OSError:
        return None  # moved on since the folder was listed
    if got is None:
        return {"id": path.stem, "folder": label, "file": path.name, "unreadable": True, "bytes": size,
                "subject": "(not a readable message)", "created_ms": None}
    _, meta, _ = got
    try:
        created = core.parse_created_at(meta, path)
    except OSError:
        created = None
    picked = core.parse_iso_or_none(meta.get("picked_up_at"))
    return {
        "id": str(meta.get("id") or path.stem),
        "folder": label,
        "file": path.name,
        "from": _s(meta.get("from")),
        "to": _s(meta.get("to")),
        "subject": _s(meta.get("subject")),
        "thread_id": _s(meta.get("thread_id")),
        "thread_name": _s(meta.get("thread_name")),
        "in_reply_to": _s(meta.get("in_reply_to")),
        "priority": _s(meta.get("priority")) or "normal",
        "rsvp": core.safe_normalize_rsvp(meta.get("rsvp")),
        "ticket": _s(meta.get("ticket")),
        "requested_model": _s(meta.get("requested_model")),
        "status": _s(meta.get("status")),
        "created_at": _s(meta.get("created_at")),
        "created_ms": _ms(created),
        "picked_up_at": _s(meta.get("picked_up_at")),
        "picked_up_ms": _ms(picked),
        "picked_up_by": _s(meta.get("picked_up_by")),
        "edited_at": _s(meta.get("edited_at")),
        "edited_by": _s(meta.get("edited_by")),
        "bytes": size,
    }


def _folder_rows(core: Any, home: Path, state: str) -> List[Dict[str, Any]]:
    rows = [r for r in (_message_row(core, label, path) for label, path in core.iter_state_files(home, state=state)) if r]
    rows.sort(key=lambda r: (r.get("created_ms") or 0, r["id"]))
    return rows


def _jobs(core: Any, home: Path) -> Dict[str, Dict[str, Any]]:
    """Subagent run records as written; the view never settles a run (that would change the bus)."""
    out: Dict[str, Dict[str, Any]] = {}
    folder = home / "state" / "invocations"
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            if not path.name.startswith("."):
                out[path.stem] = core._load_state_json(path)
    return out


def _run_row(core: Any, msg_id: str, job: Dict[str, Any]) -> Dict[str, Any]:
    started = core.parse_iso_or_none(job.get("started_at") or job.get("created_at"))
    pid = job.get("worker_pid")
    return {
        "id": msg_id,
        "status": _s(job.get("status")),
        "harness": _s(job.get("harness")),
        "mode": _s(job.get("mode")),
        "started_at": _s(job.get("started_at")),
        "started_ms": _ms(started),
        "worker_alive": core._pid_alive(pid) if pid else None,
    }


def _wait_label(row: Dict[str, Any]) -> str:
    """The message a wait is on, or, for `amail wait --from`, the sender whose next mail it waits for."""
    return str(row.get("target_id") or f"from {row.get('from')}")


def _pokes(core: Any, home: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    folder = home / "state" / "pokes"
    if folder.is_dir():
        for path in folder.glob("*.json"):
            if path.name.startswith("."):
                continue
            rec = core._load_state_json(path)
            if rec.get("poke"):
                out.append({
                    "poke": rec.get("poke"), "target_id": rec.get("target_id"), "note": rec.get("note"),
                    "poked_at": rec.get("poked_at"), "poked_ms": int(float(rec.get("poked_ts") or 0) * 1000) or None,
                })
    out.sort(key=lambda r: r.get("poked_ms") or 0)
    return out


def _tickets(core: Any, home: Path, include_ended: bool = False) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for view in core.list_endorsements_core(home, include_ended=include_ended):
        expires = core.parse_iso_or_none(view.get("expires_at"))
        out.append({
            "id": view.get("id"),
            "status": view.get("status"),
            "minter": view.get("minter"),
            "spender": view.get("spender"),
            "words": view.get("words"),
            "standing": view.get("standing"),
            "tickets": view.get("tickets"),
            "tickets_left": view.get("tickets_left"),
            "requests_claimed": view.get("requests_claimed"),
            "max_requests": view.get("max_requests"),
            "expires_at": view.get("expires_at"),
            "expires_ms": _ms(expires),
            "requires_spend_code": view.get("requires_spend_code"),
        })
    return out


def _tail_lines(path: Path, want: int) -> List[str]:
    """The last `want` non-empty lines of a file, read back from its end in growing chunks."""
    if want <= 0:
        return []
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            chunk = 64 * 1024
            while True:
                start = max(0, size - chunk)
                fh.seek(start)
                lines = fh.read(size - start).split(b"\n")
                if start > 0:
                    lines = lines[1:]  # the first piece may start mid-line
                lines = [ln for ln in lines if ln.strip()]
                if len(lines) >= want or start == 0:
                    return [ln.decode("utf-8", "replace") for ln in lines[-want:]]
                chunk *= 4
    except OSError:
        return []


def _recent_events(jmod: Any, jdir: Path, limit: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for path in reversed(jmod.month_files(jdir)):
        for line in reversed(_tail_lines(path, limit - len(out))):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                out.append({k: rec.get(k) for k in (
                    "seq", "ts", "ts_ms", "event", "message_id", "from", "to", "subject", "actor",
                    "state_from", "state_to", "status", "via",
                )})
        if len(out) >= limit:
            break
    out.reverse()
    return out


def _journal_view(core: Any, home: Path, cfg: Dict[str, Any], events: int) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    try:
        enabled, jdir = core.journal_settings(home, cfg)
    except core.AmailError as exc:
        return {"enabled": None, "error": str(exc)}, []
    jmod = core._journal_module()
    head = jmod.read_head(jdir) if jdir.is_dir() else None
    try:
        gaps = len(jmod.read_gaps(core.journal_errors_path(home)))
    except OSError:
        gaps = None
    view = {
        "enabled": enabled,
        "path": str(jdir),
        "head_seq": (head or {}).get("seq"),
        "head_hash": (head or {}).get("hash"),
        "gaps": gaps,
    }
    return view, (_recent_events(jmod, jdir, events) if jdir.is_dir() else [])


def snapshot(core: Any, home: Path, *, events: int = EVENTS_DEFAULT) -> Dict[str, Any]:
    """What is waiting, running and moving on the bus now. Reads only."""
    cfg = core.load_config(home)
    now = core.now_local()
    jobs = _jobs(core, home)
    inbox_all = _folder_rows(core, home, "inbox")
    admin_folder = f"inbox/{ADMIN}"
    inbox = [r for r in inbox_all if r["folder"] != admin_folder]
    admin_inbox = [r for r in inbox_all if r["folder"] == admin_folder]
    processing = _folder_rows(core, home, "processing")
    for row in inbox + processing:
        job = jobs.get(row["id"])
        if job:
            row["run"] = job.get("status")
    outbox = _folder_rows(core, home, "outbox")
    runs = [_run_row(core, mid, job) for mid, job in jobs.items() if job.get("status") in ("pending", "running")]
    waits = []
    for rec in core.list_waits(home):
        waits.append({
            "target_id": rec.get("target_id"), "from": rec.get("from"),
            "thread_name": rec.get("thread_name"), "subject": rec.get("subject"),
            "waiter": rec.get("waiter"), "front": rec.get("front"), "until": rec.get("until"), "pid": rec.get("pid"),
            "started_at": rec.get("started_at"), "started_ms": int(float(rec.get("started_ts") or 0) * 1000) or None,
        })
    pokes = _pokes(core, home)
    tickets = _tickets(core, home)
    holder = core.current_transport_holder(home)
    journal, recent = _journal_view(core, home, cfg, max(0, int(events)))
    read_only = core._read_only_session()
    return {
        "format": "a-mail-monitor",
        "version": core.VERSION,
        "generated_at": core.format_iso_ms(now),
        "generated_ms": _ms(now),
        "node": core.get_local_node(cfg),
        "home": str(home),
        "admin": ADMIN,
        "read_only": read_only,
        "counts": {
            "inbox": len(inbox), "admin_inbox": len(admin_inbox), "processing": len(processing), "outbox": len(outbox),
            "runs": len(runs), "waits": len(waits), "pokes": len(pokes), "tickets": len(tickets),
        },
        "inbox": inbox,
        "admin_inbox": admin_inbox,
        "processing": processing,
        "outbox": outbox,
        "runs": runs,
        "waits": waits,
        "pokes": pokes,
        "tickets": tickets,
        "mint_pin_required": core.mint_pin_required(home),
        "mint_hint": MINT_HINT,
        "transport": core._holder_view(holder, time.time()) if holder else None,
        "journal": journal,
        "events": recent,
    }


# --- The terminal frame ------------------------------------------------------------------------


def clean(text: Any) -> str:
    """A bus string made safe for a terminal: control and format characters show as '?', so a subject
    cannot move the cursor, recolor the screen or reorder the line."""
    s = "" if text is None else str(text)
    return "".join(ch if ch.isprintable() else "?" for ch in s)


def _age(core: Any, ms: Optional[int], now_ms: int) -> str:
    if ms is None:
        return "-"
    tz = datetime.timezone.utc
    return core.format_age(
        datetime.datetime.fromtimestamp(ms / 1000, tz), datetime.datetime.fromtimestamp(now_ms / 1000, tz)
    )


def _until(ms: Optional[int], now_ms: int) -> str:
    if ms is None:
        return "-"
    secs = int((ms - now_ms) / 1000)
    if secs <= 0:
        return "ended"
    if secs < 3600:
        return f"{max(1, secs // 60)}m"
    if secs < 86400:
        return f"{secs // 3600}h{(secs % 3600) // 60:02d}m"
    return f"{secs // 86400}d{(secs % 86400) // 3600}h"


def _tags(row: Dict[str, Any]) -> str:
    tags = []
    if row.get("priority") not in (None, "normal"):
        tags.append(str(row["priority"]))
    if row.get("rsvp"):
        tags.append(f"rsvp:{row['rsvp']}")
    if row.get("ticket"):
        tags.append("ticket")
    if row.get("edited_by"):
        tags.append(f"edited by {row['edited_by']}")
    if row.get("run"):
        tags.append(f"run:{row['run']}")
    if row.get("unreadable"):
        tags.append("unreadable")
    return (" [" + ", ".join(tags) + "]") if tags else ""


def render_text(snap: Dict[str, Any], core: Any, width: int = 100) -> str:
    now_ms = int(snap["generated_ms"])
    width = max(40, int(width))
    out: List[str] = []

    def line(text: str = "") -> None:
        out.append(clean(text)[:width])

    def section(title: str, rows: List[Any], fmt: Any) -> None:
        line()
        line(f"{title} ({len(rows)})")
        if not rows:
            line("  (none)")
        for row in rows:
            line(fmt(row))

    def msg(age_key: str) -> Any:
        def fmt(r: Dict[str, Any]) -> str:
            return (
                f"  {_age(core, r.get(age_key), now_ms):>6}  {r['id']}  {r.get('from') or '?'} -> {r.get('to') or '?'}"
                f"  {r.get('subject') or ''}{_tags(r)}"
            )
        return fmt

    j = snap["journal"]
    clock = (snap.get("generated_at") or "")[11:19]
    line(f"a-mail monitor {snap['version']} | node {snap['node']} | {clock} | {snap['home']}")
    if j.get("enabled") is None:
        jtext = f"journal error: {j.get('error')}"
    elif j.get("enabled"):
        jtext = f"journal on, head {j.get('head_seq') or 0}, gaps {j.get('gaps') or 0}"
    else:
        jtext = "journal off"
    holder = snap.get("transport")
    ttext = f"transport {holder.get('name')}" if holder else "no transport"
    who = "read-only: view only" if snap["read_only"] else f"acting as {snap['admin']}"
    line(f"{jtext} | {ttext} | {who}")
    c = snap["counts"]
    line(
        f"inbox {c['inbox']} | admin {c['admin_inbox']} | processing {c['processing']} | outbox {c['outbox']} | "
        f"runs {c['runs']} | waits {c['waits']} | pokes {c['pokes']} | tickets {c['tickets']}"
    )
    section("INBOX: waiting to be picked up", snap["inbox"], msg("created_ms"))
    section("ADMIN INBOX", snap["admin_inbox"], msg("created_ms"))
    section("PROCESSING: picked up", snap["processing"], msg("picked_up_ms"))
    section("OUTBOX: waiting for a transport", snap["outbox"], msg("created_ms"))
    section("SUBAGENT RUNS", snap["runs"], lambda r: (
        f"  {_age(core, r.get('started_ms'), now_ms):>6}  {r['id']}  {r.get('harness') or '?'} {r.get('mode') or ''} "
        f"{r.get('status')}{'' if r.get('worker_alive') is not False else ' (worker gone)'}"
    ))
    section("WAITS", snap["waits"], lambda r: (
        f"  {_age(core, r.get('started_ms'), now_ms):>6}  {_wait_label(r)}  {r.get('waiter') or '(unknown)'} "
        f"via {r.get('front') or '?'}, until {r.get('until')}  {r.get('subject') or ''}"
    ))
    section("POKES: not yet delivered", snap["pokes"], lambda r: (
        f"  {_age(core, r.get('poked_ms'), now_ms):>6}  {r['target_id']}  {r.get('note') or ''}"
    ))
    section("TICKETS: open endorsements", snap["tickets"], lambda r: (
        f"  {_until(r.get('expires_ms'), now_ms):>6}  {r['id']}  {r.get('minter')} <- {r.get('spender')}  "
        f"{'standing' if r.get('standing') else str(r.get('tickets_left')) + '/' + str(r.get('tickets'))} {r.get('status')}"
        f"  {r.get('words') or ''}"
    ))
    line(f"  {snap['mint_hint']}")
    section("RECENT EVENTS", snap["events"], lambda r: (
        f"  {(str(r.get('ts') or ''))[11:19]:>8}  {r.get('event') or '?':<16} {r.get('message_id') or ''}"
        + (f"  {r.get('from') or '?'} -> {r.get('to') or '?'}  {r.get('subject') or ''}" if r.get("message_id") else "")
        + (f"  by {r['actor']}" if r.get("actor") else "")
    ))
    return "\n".join(out) + "\n"


def _terminal_width() -> int:
    return shutil.get_terminal_size((100, 40)).columns


def _screen_clearer() -> Any:
    """A function that clears the terminal. Windows consoles take ANSI sequences once virtual terminal
    processing is on; where it cannot be turned on, `cls` clears instead."""
    ansi = "\x1b[H\x1b[2J"
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            mode = ctypes.c_ulong()
            if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                raise OSError("no console mode")
            if not kernel32.SetConsoleMode(handle, mode.value | 0x0004):  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
                raise OSError("no virtual terminal processing")
        except (AttributeError, OSError):
            return lambda: os.system("cls")
    return lambda: (sys.stdout.write(ansi), sys.stdout.flush())


def run_cli(core: Any, home: Path, *, once: bool, as_json: bool, interval: float, events: int) -> int:
    """`amail monitor`: one frame with --once, otherwise a frame every `interval` seconds until Ctrl-C.
    With --json, each frame is one line of JSON."""
    interval = max(INTERVAL_MIN, float(interval))
    if once:
        snap = snapshot(core, home, events=events)
        if as_json:
            sys.stdout.write(json.dumps(snap, indent=2, ensure_ascii=False) + "\n")
        else:
            sys.stdout.write(render_text(snap, core, _terminal_width()))
        return 0
    clear = _screen_clearer() if (sys.stdout.isatty() and not as_json) else None
    try:
        while True:
            snap = snapshot(core, home, events=events)
            if as_json:
                sys.stdout.write(json.dumps(snap, ensure_ascii=False) + "\n")
            else:
                if clear is not None:
                    clear()
                sys.stdout.write(render_text(snap, core, _terminal_width()) + ("" if clear else "\n"))
            sys.stdout.flush()
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


# --- Actions -----------------------------------------------------------------------------------


def _require_actor(core: Any) -> None:
    core._check_read_only_session("act as the bus administrator")


def _journal_first(core: Any, home: Path, cfg: Dict[str, Any], event: str, **fields: Any) -> None:
    """Record a change before it is made; refuse it when the journal is on and the record failed."""
    enabled, _ = core.journal_settings(home, cfg)
    rec = core.journal_event(home, event, actor=ADMIN, cfg=cfg, **fields)
    if rec is None and enabled:
        raise core.AmailTemporaryError(
            f"The journal did not record this change ({event}), so it was not made; "
            f"see {core.journal_errors_path(home)}."
        )


def _one_line(core: Any, raw: Any, field: str, limit: int) -> str:
    text = str(raw or "").strip()
    if not text:
        raise core.AmailError(f"{field} cannot be empty.")
    if len(text) > limit:
        raise core.AmailError(f"{field} is {len(text)} characters; the limit is {limit}.")
    if any(not ch.isprintable() for ch in text):
        raise core.AmailError(f"{field} is one line of printable text.")
    return text


def _note(core: Any, raw: Any, field: str, limit: int = NOTE_MAX_CHARS) -> str:
    text = str(raw or "").replace("\r\n", "\n").strip()
    if not text:
        raise core.AmailError(f"{field} cannot be empty.")
    if len(text) > limit:
        raise core.AmailError(f"{field} is {len(text)} characters; the limit is {limit}.")
    return text


def _holdable_dirs(home: Path) -> List[Path]:
    dirs: List[Path] = []
    for root in ("inbox", "outbox", "archive"):
        base = home / root
        if base.is_dir():
            dirs.append(base)
            dirs.extend(p for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))
    return dirs


def restore_stale_holds(home: Path) -> List[str]:
    """Put back a message a stopped monitor left held, so it is on the bus again."""
    restored: List[str] = []
    now = time.time()
    for folder in _holdable_dirs(home):
        for hold in folder.glob(HOLD_PREFIX + "*"):
            target = hold.with_name(hold.name[len(HOLD_PREFIX):])
            try:
                if now - hold.stat().st_mtime > HOLD_STALE_SECONDS and not target.exists():
                    os.replace(hold, target)
                    restored.append(str(target))
            except OSError:
                continue
    return restored


class _Hold:
    def __init__(self, path: Path, hold: Path) -> None:
        self.path = path
        self.hold = hold
        self.done = False


@contextlib.contextmanager
def _held(core: Any, path: Path) -> Iterator[_Hold]:
    """Take a message out of every session's reach for the length of a change: a rename within its own
    folder, so a session that picks it up meanwhile finds it gone instead of racing the change. Unless
    the change marks itself done, the file goes back under its own name."""
    hold = path.with_name(HOLD_PREFIX + path.name)
    for attempt in range(20):
        try:
            os.replace(path, hold)
            break
        except FileNotFoundError as exc:
            raise core.AmailError(f"{path.name} was picked up or moved while the monitor acted; nothing changed.") from exc
        except PermissionError as exc:
            # Windows refuses to rename a file another process has open; a session reading it lets go soon.
            if os.name != "nt" or attempt == 19:
                raise core.AmailTemporaryError(f"{path.name} could not be held ({exc}); nothing changed. Try again.") from exc
            time.sleep(0.05)
    held = _Hold(path, hold)
    try:
        yield held
    finally:
        if not held.done and hold.exists():
            try:
                os.replace(hold, path)
            except OSError:
                pass


def _remove(core: Any, path: Path) -> None:
    for attempt in range(20):
        try:
            path.unlink()
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if os.name != "nt" or attempt == 19:
                raise
            time.sleep(0.05)


def _locate(core: Any, home: Path, ident: str, allowed: Tuple[str, ...], action: str) -> Tuple[str, Path, Dict[str, Any]]:
    """The message an action names, by id, file name or thread name, refused outside `allowed`."""
    try:
        state, path, meta, _ = core.find_message(home, ident)
    except core.AmailError:
        # A file that does not read as a message can still be named by its file name.
        hits = [(label, p) for label, p in core.iter_state_files(home, state="all") if ident in (p.name, p.stem)]
        if len(hits) != 1:
            raise
        state, path = hits[0]
        meta = {}
    top = state.split("/", 1)[0]
    if top not in allowed:
        if top == "processing":
            raise core.AmailError(
                f"{meta.get('id') or path.stem} is in processing/: a session picked it up, so the monitor does not {action} it."
            )
        raise core.AmailError(f"{meta.get('id') or path.stem} is in {state}/; the monitor can {action} mail in {', '.join(allowed)} only.")
    return state, path, meta


def describe(core: Any, home: Path, ident: str) -> Dict[str, Any]:
    """One message's headers and body, for a preview or the page's message view."""
    try:
        state, path, meta, body = core.find_message(home, ident)
    except core.AmailError:
        state, path, _ = _locate(core, home, ident, ("inbox", "outbox", "archive", "processing"), "show")
        return {"id": path.stem, "folder": state, "file": path.name, "unreadable": True, "headers": {}, "body": None}
    return {"id": str(meta.get("id") or path.stem), "folder": state, "file": path.name, "headers": meta, "body": body}


def admin_send(
    core: Any,
    home: Path,
    *,
    to: Optional[str],
    subject: str,
    body: str,
    rsvp: Optional[str] = None,
    priority: str = "normal",
    thread_name: Optional[str] = None,
    in_reply_to: Optional[str] = None,
) -> Dict[str, Any]:
    """Send as `admin` to a session on this node: the `sent` record is written first, and the mail
    passes the recipient's approval like any other (it never spends a ticket)."""
    _require_actor(core)
    ns = argparse.Namespace(
        sender=ADMIN, to=(to or None), reply_to=None, requested_model=None, broadcast=False, any_ui=False,
        subject=str(subject or ""), body_file=None, body=str(body or "").replace("\r\n", "\n"),
        in_reply_to=in_reply_to or None, thread_id=None, thread_name=thread_name or None,
        priority=str(priority or "normal"), rsvp=rsvp or None, model=None, tokens_in=None, tokens_out=None,
        tokens_cached=None, tokens_reasoning=None, tokens_total=None, cost=None, context_usage=None, quota=None,
        coda_note=None, coda=False, no_coda=True, strict_recipient=True, invoke=False, request_id=None,
        ticket=None, spend_code=None, sender_explicit=True,
    )
    return core._send_core(home, ns, as_admin=True)


def admin_edit(core: Any, home: Path, ident: str, *, subject: Optional[str] = None, body: Optional[str] = None) -> Dict[str, Any]:
    """Change a waiting inbox message's subject or body. The header gains `edited_at` and
    `edited_by: admin`; the `edited` record keeps the text before (`before_object`) and after."""
    _require_actor(core)
    if subject is None and body is None:
        raise core.AmailError("Nothing to change: give a subject, a body, or both.")
    new_subject = _one_line(core, subject, "The subject", 300) if subject is not None else None
    cfg = core.load_config(home)
    enabled, jdir = core.journal_settings(home, cfg)
    restore_stale_holds(home)
    state, path, _ = _locate(core, home, ident, ("inbox",), "edit")
    with _held(core, path) as h:
        before = h.hold.read_bytes().decode("utf-8")
        meta, old_body = core.parse_message_text(before)
        meta = dict(meta)
        changed = []
        if new_subject is not None and new_subject != meta.get("subject"):
            meta["subject"] = new_subject
            changed.append("subject")
        new_body = old_body
        if body is not None and body.replace("\r\n", "\n") != old_body:
            new_body = body.replace("\r\n", "\n")
            changed.append("body")
        if not changed:
            raise core.AmailError(f"{meta.get('id')} already reads that way; nothing changed.")
        meta["edited_at"] = core.format_iso_ms(core.now_local())
        meta["edited_by"] = ADMIN
        after = core.render_message(meta, new_body)
        if len(after.encode("utf-8")) > core.MAX_MESSAGE_BYTES:
            raise core.AmailTooLargeError(
                f"The edited message is {len(after.encode('utf-8'))} bytes; the limit is {core.MAX_MESSAGE_BYTES}."
            )
        before_sha = None
        if enabled:
            try:
                jmod = core._journal_module()
                before_sha = jmod.store_object(jdir, jmod.strip_secret_headers(before))
            except Exception as exc:
                raise core.AmailTemporaryError(f"The journal could not keep the text before the edit ({exc}); nothing changed.") from exc
        _journal_first(
            core, home, cfg, "edited", meta=meta, text=after, state_from=state, state_to=state,
            extra={"folder": state, "fields": changed, "before_object": before_sha},
        )
        core.atomic_write_text(h.hold, after)
        os.replace(h.hold, path)
        h.done = True
    return {"id": str(meta.get("id") or path.stem), "folder": state, "path": str(path), "fields": changed,
            "edited_at": meta["edited_at"], "edited_by": ADMIN}


def admin_delete(core: Any, home: Path, ident: str) -> Dict[str, Any]:
    """Delete a message file from inbox/, outbox/ or archive/. The `deleted` record carries its text."""
    _require_actor(core)
    cfg = core.load_config(home)
    restore_stale_holds(home)
    state, path, _ = _locate(core, home, ident, ("inbox", "outbox", "archive"), "delete")
    with _held(core, path) as h:
        raw = h.hold.read_bytes()
        text = raw.decode("utf-8", "replace")
        try:
            meta, _ = core.parse_message_text(text)
        except core.AmailError:
            meta = {}
        msg_id = str(meta.get("id") or path.stem)
        _journal_first(
            core, home, cfg, "deleted", meta=meta, text=text, message_id=msg_id, state_from=state,
            status=meta.get("status"), extra={"folder": state, "file": path.name, "unreadable": True if not meta else None},
        )
        try:
            _remove(core, h.hold)
        except OSError as exc:
            raise core.AmailTemporaryError(
                f"{path.name} could not be deleted ({exc}); it stays, though its journal record says it was deleted."
            ) from exc
        h.done = True
    return {"id": msg_id, "folder": state, "path": str(path), "deleted": True}


def admin_archive(
    core: Any, home: Path, ident: str, *, status: str = "rejected", reason: Optional[str] = None
) -> Dict[str, Any]:
    """Archive waiting mail (inbox/ or outbox/) as `rejected` or `completed`, with `closed_by: admin`.
    A sender waiting on it wakes with the status and the reason."""
    _require_actor(core)
    status = str(status or "rejected").strip().lower()
    if status not in ADMIN_STATUSES:
        raise core.AmailError(f"The monitor archives as {' or '.join(ADMIN_STATUSES)}, not {status!r}.")
    note = _one_line(core, reason, "The reason", REASON_MAX_CHARS) if reason else None
    cfg = core.load_config(home)
    restore_stale_holds(home)
    state, path, _ = _locate(core, home, ident, ("inbox", "outbox"), "archive")
    with _held(core, path) as h:
        text = h.hold.read_bytes().decode("utf-8")
        meta, body = core.parse_message_text(text)
        meta = dict(meta)
        meta.pop("spend_code", None)
        meta["status"] = status
        meta["archived_at"] = core.format_iso_timestamp(core.now_local())
        meta["closed_by"] = ADMIN
        meta["archived_by"] = ADMIN
        if status == "rejected":
            meta["rejection_reason"] = note or "Archived by the bus administrator."
        elif note:
            meta["close_note"] = note
        after = core.render_message(meta, body)
        dest_dir = home / "archive" / core.parse_created_at(meta, h.hold).strftime("%Y-%m")
        dest = dest_dir / path.name
        if dest.exists():
            raise core.AmailError(f"{dest} exists already; nothing changed.")
        _journal_first(
            core, home, cfg, "archived", meta=meta, text=after, state_from=state, state_to="archive", status=status,
            extra={"folder": state, "note": meta.get("close_note"), "reason": meta.get("rejection_reason")},
        )
        core.atomic_write_text(dest, after)
        try:
            _remove(core, h.hold)
        except OSError as exc:
            try:
                dest.unlink()
            except OSError:
                pass
            raise core.AmailTemporaryError(f"{path.name} could not leave {state}/ ({exc}); it stays there.") from exc
        h.done = True
    return {"id": str(meta.get("id") or path.stem), "from_state": state, "to_state": f"archive/{dest_dir.name}",
            "status": status, "reason": meta.get("rejection_reason") or meta.get("close_note"), "path": str(dest)}


def admin_poke(core: Any, home: Path, target: str, note: str) -> Dict[str, Any]:
    """Wake the waits on a message with a note. A target that names a running wait (its message id,
    thread id or thread name) pokes each such wait; otherwise it names the message itself."""
    _require_actor(core)
    text = _note(core, note, "The note")
    cfg = core.load_config(home)
    key = str(target or "").strip()
    if not key:
        raise core.AmailError("Name the message or thread to poke.")
    targets: Dict[str, Dict[str, Any]] = {}
    for w in core.list_waits(home):
        if key in (w.get("target_id"), w.get("thread_id"), w.get("thread_name")):
            targets[str(w["target_id"])] = {"id": w.get("target_id"), "thread_id": w.get("thread_id"), "subject": w.get("subject")}
    if not targets:
        _, path, meta = core._find_wait_target(home, key)
        mid = str(meta.get("id") or path.stem)
        targets[mid] = meta
    poked = []
    for target_id, meta in targets.items():
        now = core.now_local()
        rec = {
            "poke": f"pok_{secrets.token_hex(4)}", "target_id": target_id, "note": text,
            "poked_at": core.format_iso_ms(now), "poked_ts": now.timestamp(), "by": ADMIN,
        }
        _journal_first(
            core, home, cfg, "poked", meta=dict(meta, id=target_id), message_id=target_id,
            extra={"poke": rec["poke"], "note": text},
        )
        core.atomic_write_text(core.poke_path(home, target_id), json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
        waiting = [w for w in core.list_waits(home) if w.get("target_id") == target_id]
        poked.append(dict(rec, waits=len(waiting)))
    return {"poked": poked}


def tickets(core: Any, home: Path, include_ended: bool = False) -> Dict[str, Any]:
    return {"tickets": _tickets(core, home, include_ended), "mint_hint": MINT_HINT}


def _open_endorsement(core: Any, table: Dict[str, Any], eid: str, now_ts: float) -> Dict[str, Any]:
    rec = table.get(eid)
    if rec is None:
        raise core.AmailError(f"No endorsement {eid} on this bus.")
    status = core.endorsement_status(rec, now_ts)
    if status in ("revoked", "expired", "spent"):
        raise core.AmailError(f"Endorsement {eid} is {status}. {MINT_HINT}")
    return rec


def admin_extend(core: Any, home: Path, eid_raw: str, expires: str, mint_pin: Optional[str] = None) -> Dict[str, Any]:
    """Move an open endorsement's expiry later, at most 7 days from now. Tickets and words stay; the
    mint PIN, when one is set, is required as for the minter's own extend."""
    _require_actor(core)
    core._refuse_endorsing_in_subagent()
    core.check_mint_pin(home, mint_pin)
    eid = core.validate_endorsement_id(eid_raw, field="endorsement")
    cfg = core.load_config(home)
    path = core._endorsements_path(home)
    with core._StateTableLock(path):
        table = core.load_endorsements(home)
        now_ts = time.time()
        rec = _open_endorsement(core, table, eid, now_ts)
        new_ts = core._parse_expiry(expires, now_ts)
        if new_ts - now_ts > core.ENDORSEMENT_MAX_SECONDS:
            raise core.AmailError("The expiry can be at most 7 days from now.")
        if new_ts <= float(rec.get("expires_ts") or 0):
            raise core.AmailError(f"Endorsement {eid} already runs until {rec.get('expires_at')}; give a later expiry.")
        new = dict(rec)
        new["expires_ts"] = new_ts
        new["expires_at"] = core._ts_iso(new_ts)
        new["warn_ts"] = core._warn_ts(new_ts, now_ts, rec.get("warn_before"))
        new.pop("warned_for", None)
        new.setdefault("extended", [])
        new["extended"] = list(new["extended"]) + [core.format_iso_timestamp(core.now_local())]
        view = core.endorsement_view(new, now_ts)
        record = core.journal_endorsement_event(home, "endorsement_extended", view, ADMIN)
        if record is None and core.journal_settings(home, cfg)[0]:
            raise core.AmailTemporaryError("The journal did not record the extension, so the endorsement is unchanged.")
        table[eid] = new
        core._save_endorsements(home, table)
    return view


def admin_revoke(core: Any, home: Path, eid_raw: str, reason: Optional[str] = None) -> Dict[str, Any]:
    """Revoke an open endorsement: its unclaimed tickets stop at once."""
    _require_actor(core)
    eid = core.validate_endorsement_id(eid_raw, field="endorsement")
    note = _one_line(core, reason, "The reason", 200) if reason else "Revoked by the bus administrator."
    cfg = core.load_config(home)
    path = core._endorsements_path(home)
    with core._StateTableLock(path):
        table = core.load_endorsements(home)
        now_ts = time.time()
        rec = _open_endorsement(core, table, eid, now_ts)
        new = dict(rec, revoked_at=core.format_iso_timestamp(core.now_local()), revoke_reason=note)
        view = core.endorsement_view(new, now_ts)
        record = core.journal_endorsement_event(home, "endorsement_revoked", view, ADMIN, reason=note)
        if record is None and core.journal_settings(home, cfg)[0]:
            raise core.AmailTemporaryError("The journal did not record the revocation, so the endorsement is unchanged.")
        table[eid] = new
        core._save_endorsements(home, table)
    return view


def perform(core: Any, home: Path, action: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    """One action by name, with its fields as the page's forms name them."""
    def get(key: str) -> Optional[str]:
        val = fields.get(key)
        return None if val is None or str(val) == "" else str(val)

    if action == "send":
        return admin_send(
            core, home, to=get("to"), subject=get("subject") or "", body=get("body") or "",
            rsvp=get("rsvp"), in_reply_to=get("in_reply_to"),
        )
    if action == "edit":
        return admin_edit(core, home, get("id") or "", subject=fields.get("subject"), body=fields.get("body"))
    if action == "delete":
        return admin_delete(core, home, get("id") or "")
    if action == "archive":
        return admin_archive(core, home, get("id") or "", status=get("status") or "rejected", reason=get("reason"))
    if action == "poke":
        return admin_poke(core, home, get("id") or "", get("note") or "")
    if action == "extend":
        return admin_extend(core, home, get("id") or "", get("expires") or "", mint_pin=get("mint_pin"))
    if action == "revoke":
        return admin_revoke(core, home, get("id") or "", get("reason"))
    raise core.AmailError(f"Unknown action {action!r}; the monitor does {', '.join(ACTIONS)}.")


# --- The page ----------------------------------------------------------------------------------


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _buttons(acts: List[Tuple[str, str]], can_act: bool) -> str:
    shown = [(a, label) for a, label in acts if can_act or a == "view"]
    if not shown:
        return "<td></td>"
    return "<td class=\"am-acts\">" + "".join(
        f"<button type=\"button\" class=\"am-b{' am-danger' if a in ('delete', 'revoke') else ''}\" data-act=\"{a}\">{label}</button>"
        for a, label in shown
    ) + "</td>"


def _age_cell(ms: Optional[int]) -> str:
    return f"<td class=\"am-age\" data-ms=\"{int(ms)}\"></td>" if ms else "<td class=\"am-age\">-</td>"


def _msg_table(rows: List[Dict[str, Any]], age_key: str, acts: List[Tuple[str, str]], can_act: bool) -> str:
    if not rows:
        return "<p class=\"am-empty\">none</p>"
    body = []
    for r in rows:
        tags = "".join(
            f"<span class=\"am-tag\">{_e(t)}</span>" for t in (
                (r.get("priority") if r.get("priority") not in (None, "normal") else None),
                (f"rsvp {r['rsvp']}" if r.get("rsvp") else None),
                ("ticket" if r.get("ticket") else None),
                (f"edited by {r['edited_by']}" if r.get("edited_by") else None),
                (f"run {r['run']}" if r.get("run") else None),
                ("unreadable" if r.get("unreadable") else None),
            ) if t
        )
        body.append(
            f"<tr data-id=\"{_e(r['id'])}\" data-subject=\"{_e(r.get('subject'))}\" data-from=\"{_e(r.get('from'))}\">"
            f"{_age_cell(r.get(age_key))}<td class=\"am-id\">{_e(r['id'])}</td>"
            f"<td class=\"am-addr\">{_e(r.get('from'))}</td><td class=\"am-addr\">{_e(r.get('to'))}</td>"
            f"<td class=\"am-subj\">{_e(r.get('subject'))}{tags}</td>{_buttons(acts, can_act)}</tr>"
        )
    head = "<tr><th>Age</th><th>ID</th><th>From</th><th>To</th><th>Subject</th><th></th></tr>"
    return f"<div class=\"am-scroll\"><table>{head}{''.join(body)}</table></div>"


def _table(head: List[str], rows: List[str]) -> str:
    if not rows:
        return "<p class=\"am-empty\">none</p>"
    cells = "".join(f"<th>{_e(h)}</th>" for h in head)
    return f"<div class=\"am-scroll\"><table><tr>{cells}</tr>{''.join(rows)}</table></div>"


def _h2(title: str, count: int, tip: str) -> str:
    return f"<h2 title=\"{_e(tip)}\">{_e(title)} <span class=\"am-n\">{count}</span></h2>"


def render_sections(snap: Dict[str, Any]) -> Dict[str, str]:
    """The page's sections as HTML, every bus string escaped. The page swaps a section in when its HTML
    changes, so a refresh leaves an unchanged section untouched."""
    can = not snap["read_only"]
    c = snap["counts"]
    j = snap["journal"]
    if j.get("enabled") is None:
        jchip = f"<span class=\"am-chip am-warn\" title=\"{_e(j.get('error'))}\">journal error</span>"
    elif j.get("enabled"):
        gaps = int(j.get("gaps") or 0)
        jchip = (
            f"<span class=\"am-chip{' am-warn' if gaps else ''}\" title=\"Journal head seq {_e(j.get('head_seq'))}"
            f"\n{_e(j.get('path'))}\">journal {_e(j.get('head_seq') or 0)}{f' · {gaps} gaps' if gaps else ''}</span>"
        )
    else:
        jchip = "<span class=\"am-chip am-warn\" title=\"journal.enabled is false: changes are not recorded\">journal off</span>"
    holder = snap.get("transport")
    tchip = (
        f"<span class=\"am-chip\" title=\"Holds the outbox lease\">transport {_e(holder.get('name'))}</span>" if holder
        else "<span class=\"am-chip\" title=\"No transport holds the outbox lease\">no transport</span>"
    )
    chips = "".join(
        f"<span class=\"am-chip\">{_e(label)} <b>{c[key]}</b></span>"
        for label, key in (("inbox", "inbox"), ("admin", "admin_inbox"), ("processing", "processing"), ("outbox", "outbox"),
                           ("runs", "runs"), ("waits", "waits"), ("pokes", "pokes"), ("tickets", "tickets"))
    )
    out: Dict[str, str] = {"s-summary": f"<div class=\"am-chips\">{chips}{jchip}{tchip}</div>"}
    view = [("view", "View")]
    out["s-inbox"] = _h2("Inbox", c["inbox"], "Unread mail waiting to be picked up, oldest first") + _msg_table(
        snap["inbox"], "created_ms", view + [("edit", "Edit"), ("poke", "Poke"), ("archive", "Archive"), ("delete", "Delete")], can)
    out["s-admin"] = _h2("Admin inbox", c["admin_inbox"], "Mail addressed to admin") + _msg_table(
        snap["admin_inbox"], "created_ms", view + [("reply", "Reply"), ("archive", "Archive"), ("delete", "Delete")], can)
    out["s-processing"] = _h2("Processing", c["processing"], "Picked up by a session; age counts from the pick-up") + _msg_table(
        snap["processing"], "picked_up_ms", view + [("poke", "Poke")], can)
    out["s-outbox"] = _h2("Outbox", c["outbox"], "Mail for another node, waiting for a transport") + _msg_table(
        snap["outbox"], "created_ms", view + [("poke", "Poke"), ("archive", "Archive"), ("delete", "Delete")], can)
    # Built outside the f-string: Python before 3.12 refuses a backslash inside an f-string expression.
    worker_gone = ' <span class="am-tag am-warnt">worker gone</span>'
    out["s-runs"] = _h2("Subagent runs", c["runs"], "Runs pending or running") + _table(
        ["Age", "Message", "Harness", "Mode", "Status"],
        [f"<tr data-id=\"{_e(r['id'])}\">{_age_cell(r.get('started_ms'))}<td class=\"am-id\">{_e(r['id'])}</td>"
         f"<td>{_e(r.get('harness'))}</td><td>{_e(r.get('mode'))}</td>"
         f"<td>{_e(r.get('status'))}{'' if r.get('worker_alive') is not False else worker_gone}</td></tr>"
         for r in snap["runs"]],
    )
    out["s-waits"] = _h2(
        "Waits", c["waits"], "Sessions blocked in amail wait, and the message or sender each waits on"
    ) + _table(
        ["Age", "Message", "Waiter", "Until", "Subject", ""],
        [f"<tr data-id=\"{_e(r.get('target_id') or '')}\" data-subject=\"{_e(r.get('subject'))}\">{_age_cell(r.get('started_ms'))}"
         f"<td class=\"am-id\">{_e(_wait_label(r))}</td><td class=\"am-addr\">{_e(r.get('waiter') or '(unknown)')}"
         f" <span class=\"am-tag\">{_e(r.get('front'))}</span></td><td>{_e(r.get('until'))}</td>"
         f"<td class=\"am-subj\">{_e(r.get('subject'))}</td>"
         f"{_buttons([('poke', 'Poke')], can) if r.get('target_id') else '<td></td>'}</tr>"
         for r in snap["waits"]],
    )
    out["s-pokes"] = _h2("Pokes", c["pokes"], "Written, not yet delivered to a wait") + _table(
        ["Age", "Message", "Note"],
        [f"<tr>{_age_cell(r.get('poked_ms'))}<td class=\"am-id\">{_e(r.get('target_id'))}</td>"
         f"<td class=\"am-subj\">{_e(r.get('note'))}</td></tr>" for r in snap["pokes"]],
    )
    out["s-tickets"] = (
        _h2("Tickets", c["tickets"], "Open endorsements")
        + f"<p class=\"am-hint\" title=\"{_e(snap['mint_hint'])}\">New ticket: ask the agent, in its own app</p>"
        + _table(
            ["Ends in", "Endorsement", "Minter", "Spender", "Left", "Status", "Words", ""],
            [f"<tr data-id=\"{_e(r['id'])}\" data-subject=\"{_e(r.get('words'))}\">"
             + (f"<td class=\"am-age\" data-until=\"{int(r['expires_ms'])}\"></td>" if r.get("expires_ms") else "<td>-</td>")
             + f"<td class=\"am-id\">{_e(r['id'])}</td><td class=\"am-addr\">{_e(r.get('minter'))}</td>"
             f"<td class=\"am-addr\">{_e(r.get('spender'))}</td>"
             f"<td class=\"am-num\">{_e('standing' if r.get('standing') else str(r.get('tickets_left')) + '/' + str(r.get('tickets')))}</td>"
             f"<td>{_e(r.get('status'))}</td><td class=\"am-subj\">{_e(r.get('words'))}</td>"
             f"{_buttons([('extend', 'Extend'), ('revoke', 'Revoke')], can)}</tr>"
             for r in snap["tickets"]],
        )
    )
    out["s-events"] = _h2("Recent events", len(snap["events"]), "The journal's newest records") + _table(
        ["Time", "Event", "Message", "From", "To", "Subject", "By"],
        [f"<tr><td class=\"am-age\">{_e((str(r.get('ts') or ''))[11:19])}</td><td>{_e(r.get('event'))}</td>"
         f"<td class=\"am-id\">{_e(r.get('message_id'))}</td><td class=\"am-addr\">{_e(r.get('from'))}</td>"
         f"<td class=\"am-addr\">{_e(r.get('to'))}</td><td class=\"am-subj\">{_e(r.get('subject'))}</td>"
         f"<td class=\"am-addr\">{_e(r.get('actor'))}</td></tr>" for r in reversed(snap["events"])],
    )
    return out


SECTION_IDS = ("s-summary", "s-inbox", "s-admin", "s-processing", "s-outbox", "s-runs", "s-waits", "s-pokes", "s-tickets", "s-events")


PAGE_CSS = r"""
:root{color-scheme:light dark;--bg:#fbfbfa;--fg:#1d1d1f;--mut:#6b6b70;--line:#e3e3e0;--chip:#efefec;--acc:#2f5fd0;--bad:#b3261e;--warn:#8a5a00}
@media (prefers-color-scheme:dark){:root{--bg:#161618;--fg:#e8e8ea;--mut:#9a9aa1;--line:#2c2c30;--chip:#242428;--acc:#8fb0ff;--bad:#ff8a80;--warn:#f0c060}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
.am-top{position:sticky;top:0;z-index:2;display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:10px 16px;background:var(--bg);border-bottom:1px solid var(--line)}
.am-top h1{font-size:16px;margin:0 8px 0 0}
main{padding:4px 16px 32px}
section{margin-top:14px}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--mut);margin:0 0 6px;cursor:default}
.am-n{display:inline-block;min-width:2ch;font-variant-numeric:tabular-nums;color:var(--fg)}
.am-chips{display:flex;flex-wrap:wrap;gap:6px}
.am-chip{display:inline-block;padding:2px 8px;border-radius:10px;background:var(--chip);white-space:nowrap;font-variant-numeric:tabular-nums}
.am-warn{color:var(--warn)}
.am-stale{color:var(--bad)}
#am-status{min-width:20ch;min-height:1.4em;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:1}
.am-scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:4px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--mut);font-size:12px;white-space:nowrap}
.am-age{width:7ch;white-space:nowrap;font-variant-numeric:tabular-nums;color:var(--mut)}
.am-id,.am-addr{white-space:nowrap;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px}
.am-num{white-space:nowrap;font-variant-numeric:tabular-nums}
.am-subj{min-width:16ch;overflow-wrap:anywhere}
.am-tag{display:inline-block;margin-left:6px;padding:0 6px;border-radius:8px;background:var(--chip);font-size:11px;color:var(--mut)}
.am-warnt{color:var(--warn)}
.am-acts{white-space:nowrap;text-align:right}
.am-b{font:inherit;font-size:12px;padding:2px 8px;margin-left:4px;border:1px solid var(--line);border-radius:6px;background:var(--chip);color:var(--fg);cursor:pointer}
.am-b:hover{border-color:var(--acc)}
.am-danger{color:var(--bad)}
.am-primary{background:var(--acc);color:var(--bg);border-color:var(--acc)}
.am-empty,.am-hint{color:var(--mut);margin:2px 0 6px}
.am-hint{cursor:help}
dialog{border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--fg);padding:16px;width:min(640px,94vw)}
dialog::backdrop{background:rgba(0,0,0,.35)}
dialog h2{font-size:15px;text-transform:none;letter-spacing:0;color:var(--fg)}
dialog label{display:block;margin:8px 0 2px;color:var(--mut);font-size:12px}
dialog input,dialog textarea,dialog select{width:100%;font:inherit;padding:6px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
dialog textarea{min-height:12em;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px}
dialog pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:50vh;overflow:auto;background:var(--chip);padding:8px;border-radius:6px;font-size:12px}
dialog dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 10px;font-size:12px;margin:0}
dialog dt{color:var(--mut)}
dialog dd{margin:0;overflow-wrap:anywhere}
.am-ref{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;color:var(--mut);margin:0}
.am-err{min-height:1.4em;color:var(--bad);margin:8px 0 0}
.am-row{display:flex;justify-content:flex-end;gap:8px;margin-top:12px}
[hidden]{display:none!important}
"""

PAGE_JS_TEMPLATE = r"""
(function(){
'use strict';
var body=document.body;
var token=new URLSearchParams(location.search).get('t')||'';
var interval=parseInt(body.getAttribute('data-interval'),10)||2000;
var canAct=body.getAttribute('data-ro')!=='1';
var generated=Number(body.getAttribute('data-generated'))||Date.now();
var lastOk=Date.now();
var last={};
function q(id){return document.getElementById(id);}
function api(path){return path+(path.indexOf('?')<0?'?':'&')+'t='+encodeURIComponent(token);}
function age(ms){var s=Math.max(0,Math.floor((Date.now()-ms)/1000));if(s<60)return s+'s';var m=Math.floor(s/60);if(m<60)return m+'m';var h=Math.floor(m/60);if(h<24)return h+'h'+(m%60?(m%60)+'m':'');return Math.floor(h/24)+'d';}
function left(ms){var s=Math.floor((ms-Date.now())/1000);if(s<=0)return 'ended';if(s<3600)return Math.max(1,Math.floor(s/60))+'m';if(s<86400)return Math.floor(s/3600)+'h'+('0'+Math.floor(s%3600/60)).slice(-2)+'m';return Math.floor(s/86400)+'d'+Math.floor(s%86400/3600)+'h';}
function tick(){
  document.querySelectorAll('[data-ms]').forEach(function(el){el.textContent=age(Number(el.getAttribute('data-ms')));});
  document.querySelectorAll('[data-until]').forEach(function(el){el.textContent=left(Number(el.getAttribute('data-until')));});
  q('am-asof-t').textContent=age(generated);
  q('am-asof').classList.toggle('am-stale',Date.now()-lastOk>3*interval+2000);
}
function status(text){q('am-status').textContent=text;}
function refresh(){
  fetch(api('/sections.json'),{cache:'no-store'}).then(function(r){if(!r.ok)throw new Error('HTTP '+r.status);return r.json();}).then(function(d){
    Object.keys(d.sections).forEach(function(k){if(last[k]!==d.sections[k]){var el=q(k);if(el)el.innerHTML=d.sections[k];last[k]=d.sections[k];}});
    generated=d.generated_ms;lastOk=Date.now();tick();
  }).catch(function(){tick();});
}
function post(fields){
  var p=new URLSearchParams();p.set('t',token);
  Object.keys(fields).forEach(function(k){p.set(k,fields[k]);});
  return fetch('/act',{method:'POST',body:p,cache:'no-store'}).then(function(r){return r.json();}).then(function(d){
    if(!d.ok)throw new Error(d.error||'refused');return d.result;
  });
}
function fill(form,values){Object.keys(values).forEach(function(k){var el=form.querySelector('[name="'+k+'"]');if(el)el.value=values[k];});}
function openDialog(id,ref,values){
  var d=q(id),form=d.querySelector('form');
  if(form){form.reset();fill(form,values||{});form.querySelector('.am-err').textContent='';}
  var r=d.querySelector('.am-ref');if(r)r.textContent=ref||'';
  d.showModal();return d;
}
function view(id){
  var d=openDialog('d-view',id);var dl=d.querySelector('dl'),pre=d.querySelector('pre');
  dl.textContent='';pre.textContent='';
  fetch(api('/message.json?id='+encodeURIComponent(id)),{cache:'no-store'}).then(function(r){return r.json();}).then(function(m){
    if(!m.ok){pre.textContent=m.error||'unavailable';return;}
    Object.keys(m.message.headers||{}).forEach(function(k){var dt=document.createElement('dt');dt.textContent=k;var dd=document.createElement('dd');dd.textContent=String(m.message.headers[k]);dl.appendChild(dt);dl.appendChild(dd);});
    pre.textContent=m.message.body==null?'(not readable)':m.message.body;
  });
}
function edit(id){
  var d=openDialog('d-edit',id,{id:id});var form=d.querySelector('form');
  form.querySelector('[type=submit]').disabled=true;
  fetch(api('/message.json?id='+encodeURIComponent(id)),{cache:'no-store'}).then(function(r){return r.json();}).then(function(m){
    if(!m.ok){form.querySelector('.am-err').textContent=m.error||'unavailable';return;}
    fill(form,{subject:(m.message.headers||{}).subject||'',body:m.message.body||''});
    form.querySelector('[type=submit]').disabled=false;
  });
}
document.addEventListener('click',function(e){
  var b=e.target.closest('button');if(!b)return;
  if(b.hasAttribute('data-close')){b.closest('dialog').close();return;}
  if(b.id==='am-new'){openDialog('d-send','',{});return;}
  var act=b.getAttribute('data-act');if(!act)return;
  var tr=b.closest('tr');var id=tr.getAttribute('data-id');var subj=tr.getAttribute('data-subject')||'';
  if(act==='view')return view(id);
  if(!canAct)return;
  if(act==='edit')return edit(id);
  if(act==='reply')return openDialog('d-send','Reply to '+id,{in_reply_to:id,subject:/^re:/i.test(subj)?subj:'Re: '+subj});
  if(act==='archive')return openDialog('d-archive',id,{id:id});
  if(act==='poke')return openDialog('d-poke',id,{id:id});
  if(act==='extend')return openDialog('d-extend',id,{id:id});
  if(act==='delete'||act==='revoke'){
    var msg=act==='delete'?'Delete '+id+'? The file goes; the journal keeps its text.':'Revoke '+id+'? Its unclaimed tickets stop at once.';
    if(!window.confirm(msg))return;
    post({action:act,id:id}).then(function(){status((act==='delete'?'Deleted ':'Revoked ')+id);refresh();}).catch(function(err){status(err.message);});
  }
});
document.querySelectorAll('form[data-action]').forEach(function(form){
  form.addEventListener('submit',function(e){
    e.preventDefault();
    var fields={action:form.getAttribute('data-action')};
    form.querySelectorAll('[name]').forEach(function(el){fields[el.name]=el.value;});
    var btn=form.querySelector('[type=submit]');btn.disabled=true;
    post(fields).then(function(res){
      form.closest('dialog').close();status(form.getAttribute('data-done')+' '+((res&&res.id)||fields.id||''));refresh();
    }).catch(function(err){form.querySelector('.am-err').textContent=err.message;}).then(function(){btn.disabled=false;});
  });
});
__SECTIONS__.forEach(function(k){var el=q(k);if(el)last[k]=el.innerHTML;});
tick();setInterval(tick,1000);setInterval(refresh,interval);
})();
"""
PAGE_JS = PAGE_JS_TEMPLATE.replace("__SECTIONS__", json.dumps(list(SECTION_IDS)))


def _dialogs(snap: Dict[str, Any]) -> str:
    view = (
        "<dialog id=\"d-view\"><h2>Message</h2><p class=\"am-ref\"></p><dl></dl><pre></pre>"
        "<div class=\"am-row\"><button type=\"button\" class=\"am-b\" data-close>Close</button></div></dialog>"
    )
    if snap["read_only"]:
        return view

    def form(did: str, action: str, title: str, done: str, inner: str, submit: str, danger: bool = False) -> str:
        return (
            f"<dialog id=\"{did}\"><form data-action=\"{action}\" data-done=\"{_e(done)}\"><h2>{_e(title)}</h2>"
            f"<p class=\"am-ref\"></p>{inner}<p class=\"am-err\" role=\"alert\"></p><div class=\"am-row\">"
            "<button type=\"button\" class=\"am-b\" data-close>Cancel</button>"
            f"<button type=\"submit\" class=\"am-b {'am-danger' if danger else 'am-primary'}\">{_e(submit)}</button></div></form></dialog>"
        )

    pin = (
        "<label title=\"The owner's mint PIN is set, so extending needs it\">Mint PIN"
        "<input name=\"mint_pin\" type=\"password\" autocomplete=\"off\" required></label>"
    ) if snap.get("mint_pin_required") else ""
    return view + "".join((
        form("d-send", "send", "New message from admin", "Sent",
             "<input type=\"hidden\" name=\"in_reply_to\">"
             "<label title=\"A session on this node, e.g. claude/my-repo\">To<input name=\"to\" autocomplete=\"off\" "
             "placeholder=\"claude/my-repo\"></label>"
             "<label>Subject<input name=\"subject\" required maxlength=\"300\"></label>"
             "<label>Body<textarea name=\"body\" required></textarea></label>"
             "<label title=\"Whether the recipient should answer\">Reply wanted<select name=\"rsvp\">"
             "<option value=\"\">unspecified</option><option value=\"yes\">yes</option>"
             "<option value=\"optional\">optional</option><option value=\"no\">no</option></select></label>",
             "Send"),
        form("d-edit", "edit", "Edit message", "Edited",
             "<input type=\"hidden\" name=\"id\"><label>Subject<input name=\"subject\" required maxlength=\"300\"></label>"
             "<label title=\"The header gains edited_by: admin; the journal keeps the text before\">Body"
             "<textarea name=\"body\"></textarea></label>",
             "Save edit"),
        form("d-archive", "archive", "Archive message", "Archived",
             "<input type=\"hidden\" name=\"id\"><label title=\"A sender waiting on it wakes with this status\">Status"
             "<select name=\"status\"><option value=\"rejected\">rejected</option><option value=\"completed\">completed</option>"
             "</select></label><label>Reason<input name=\"reason\" maxlength=\"500\"></label>",
             "Archive"),
        form("d-poke", "poke", "Poke the wait", "Poked",
             "<input type=\"hidden\" name=\"id\"><label title=\"The next wait on this message returns event poked with this note; "
             "nothing goes into an inbox\">Note<textarea name=\"note\" required maxlength=\"2000\"></textarea></label>",
             "Poke"),
        form("d-extend", "extend", "Extend endorsement", "Extended",
             "<input type=\"hidden\" name=\"id\"><label title=\"A duration from now (2h, 1d) or an ISO time; at most 7 days\">"
             f"New expiry<input name=\"expires\" required placeholder=\"2h\"></label>{pin}",
             "Extend"),
    ))


def render_page(snap: Dict[str, Any], interval: float, csp_hash: Any) -> Tuple[str, str]:
    """The page and its Content-Security-Policy: default-src 'none', the inline script and style
    allowed by hash (`csp_hash` is the report's), requests to this server only."""
    sections = render_sections(snap)
    new = "" if snap["read_only"] else "<button type=\"button\" id=\"am-new\" class=\"am-b am-primary\">New message</button>"
    who = (
        "<span class=\"am-chip am-warn\" title=\"AMAIL_READ_ONLY is set: this page shows the bus and changes nothing\">read-only</span>"
        if snap["read_only"] else
        "<span class=\"am-chip\" title=\"Every change here is made as admin and journaled first\">admin</span>"
    )
    page = (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><meta name=\"referrer\" content=\"no-referrer\">"
        f"<title>a-mail monitor · {_e(snap['node'])}</title><style>{PAGE_CSS}</style></head>"
        f"<body data-interval=\"{int(interval * 1000)}\" data-ro=\"{'1' if snap['read_only'] else '0'}\" "
        f"data-generated=\"{int(snap['generated_ms'])}\">"
        f"<header class=\"am-top\"><h1>a-mail monitor</h1><span class=\"am-chip\" title=\"{_e(snap['home'])}\">{_e(snap['node'])}</span>"
        f"<span class=\"am-chip\" id=\"am-asof\" title=\"Time since the view last refreshed\">as of <span id=\"am-asof-t\"></span></span>"
        f"{who}{new}<span id=\"am-status\" role=\"status\" aria-live=\"polite\"></span></header><main>"
        + "".join(f"<section id=\"{sid}\">{sections[sid]}</section>" for sid in SECTION_IDS)
        + f"</main>{_dialogs(snap)}<script>{PAGE_JS}</script></body></html>"
    )
    csp = (
        f"default-src 'none'; script-src {csp_hash(PAGE_JS)}; style-src {csp_hash(PAGE_CSS)}; connect-src 'self'; "
        "img-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
    )
    return page, csp


# --- The server --------------------------------------------------------------------------------


class MonitorServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, core: Any, home: Path, interval: float, events: int) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.core = core
        self.home = home
        self.interval = interval
        self.events = events
        self.token = secrets.token_urlsafe(32)
        self.port = int(self.server_address[1])
        self.origin = f"http://127.0.0.1:{self.port}"
        self.url = f"{self.origin}/?t={self.token}"
        self.act_lock = threading.Lock()


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
BASE_CSP = "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


class _Handler(BaseHTTPRequestHandler):
    server: MonitorServer
    server_version = "amail-monitor"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the base class's name
        pass  # a request line carries the token

    def _send(self, code: int, body: bytes, ctype: str, csp: str = BASE_CSP) -> None:
        self.send_response(code)
        self.send_header("Content-Security-Policy", csp)
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: Any) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _refuse(self, code: int, text: str) -> None:
        self._send(code, (text + "\n").encode("utf-8"), "text/plain; charset=utf-8")

    def _authorized(self, params: Dict[str, List[str]]) -> bool:
        # The Host check turns away a page that rebinds its own name to 127.0.0.1; the token, compared
        # in constant time, turns away everything that was not given the printed URL.
        if self.headers.get("Host") != f"127.0.0.1:{self.server.port}":
            return False
        given = (params.get("t") or [""])[0]
        return hmac.compare_digest(given.encode("utf-8"), self.server.token.encode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802 - http.server's name
        core, home = self.server.core, self.server.home
        url = urllib.parse.urlsplit(self.path)
        params = urllib.parse.parse_qs(url.query)
        if not self._authorized(params):
            self._refuse(403, "Forbidden: open the URL `amail monitor --web` printed.")
            return
        try:
            if url.path == "/":
                snap = snapshot(core, home, events=self.server.events)
                page, csp = render_page(snap, self.server.interval, core._report_module()._csp_hash)
                self._send(200, page.encode("utf-8"), "text/html; charset=utf-8", csp)
            elif url.path == "/frame.json":
                self._json(200, snapshot(core, home, events=self.server.events))
            elif url.path == "/sections.json":
                snap = snapshot(core, home, events=self.server.events)
                self._json(200, {"generated_ms": snap["generated_ms"], "sections": render_sections(snap)})
            elif url.path == "/message.json":
                self._json(200, {"ok": True, "message": describe(core, home, (params.get("id") or [""])[0])})
            else:
                self._refuse(404, "Not found.")
        except core.AmailError as exc:
            self._json(400, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802 - http.server's name
        core, home = self.server.core, self.server.home
        if urllib.parse.urlsplit(self.path).path != "/act":
            self._refuse(404, "Not found.")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > POST_MAX_BYTES:
            self._refuse(413, "Too large.")
            return
        # Read the body before any refusal: Windows resets a connection closed with unread data, and the
        # client then sees the reset instead of the refusal.
        raw = self.rfile.read(length)
        if not str(self.headers.get("Content-Type") or "").startswith("application/x-www-form-urlencoded"):
            self._refuse(415, "Send a form.")
            return
        origin = self.headers.get("Origin")
        if origin is not None and origin != self.server.origin:
            self._refuse(403, "Forbidden.")
            return
        params = urllib.parse.parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True)
        if not self._authorized(params):
            self._refuse(403, "Forbidden: open the URL `amail monitor --web` printed.")
            return
        fields = {k: v[0] for k, v in params.items() if k != "t" and v}
        action = fields.pop("action", "")
        try:
            with self.server.act_lock:
                result = perform(core, home, action, fields)
        except core.AmailError as exc:
            self._json(400, {"ok": False, "error": str(exc)})
            return
        except OSError as exc:
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        self._json(200, {"ok": True, "result": result})


def make_server(core: Any, home: Path, *, interval: float = INTERVAL_DEFAULT, events: int = EVENTS_DEFAULT) -> MonitorServer:
    return MonitorServer(core, home, max(INTERVAL_MIN, float(interval)), max(0, int(events)))


def serve(core: Any, home: Path, *, interval: float = INTERVAL_DEFAULT, events: int = EVENTS_DEFAULT) -> int:
    """`amail monitor --web`: serve until Ctrl-C."""
    server = make_server(core, home, interval=interval, events=events)
    print(f"amail monitor: {server.url}", flush=True)
    print("Open it in a browser on this machine; it answers only with its token. Ctrl-C stops it.", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
