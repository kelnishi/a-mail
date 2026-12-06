#!/usr/bin/env python3
"""The a-mail report: one query layer over the bus's history for `amail report` (docs/REPORT.md).

Standard library only (Python 3.9+). `load` reads the journal, or the bus's folders when the journal
is off or empty, into one list of messages with their events, platforms and latencies. `search`,
`thread_trace`, `graph` and `stats` answer from that list; the CLI, the MCP tool and the HTML file all
call them, and the HTML file's script repeats the same filter and statistics rules in the browser.

Address parsing comes from `bin/amail` (passed in as `core`), so a report reads addresses the way the
bus routes them.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import json
import math
import os
import secrets
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

REPORT_FORMAT = "a-mail-report"
REPORT_FORMAT_VERSION = 1
SOURCES = ("auto", "journal", "bus")
GROUP_BY = ("address", "harness", "ui", "node")
NO_UI = "(none)"
LOCAL_VIA = "local"
UNKNOWN = "(unknown)"

# A browser holds the whole HTML file in memory; past these sizes the file keeps the most recent
# messages and cuts long bodies, and says so in its header.
HTML_MAX_MESSAGES = 50000
HTML_MAX_BODY_CHARS = 200000

# Event fields worth showing in a trace; the rest of a record's `extra` stays in the journal.
EVENT_EXTRA_KEYS = (
    "picked_up_by",
    "reason",
    "note",
    "reply_id",
    "in_reply_to",
    "delivery",
    "target_node",
    "folder",
    "result",
    "error",
    "harness",
    "model",
    "mode",
    "invocation",
    "returned_to_inbox",
)

LATENCY_KEYS = ("pickup_s", "reply_s", "pickup_to_reply_s")


class ReportError(Exception):
    pass


# --- Time --------------------------------------------------------------------------------------


def parse_ms(raw: Any) -> Optional[int]:
    """Epoch milliseconds for an ISO-8601 date or time, or None; a time without a zone is local."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return int(round(dt.timestamp() * 1000))


def _time_filter(raw: Any, field: str, end_of_day: bool = False) -> Optional[int]:
    if raw is None or str(raw).strip() == "":
        return None
    text = str(raw).strip()
    ms = parse_ms(text)
    if ms is None:
        raise ReportError(f"{field} is not an ISO-8601 time: {raw!r} (e.g. 2026-12-05 or 2026-12-05T14:30).")
    if end_of_day and len(text) == 10:
        # `--until 2026-12-05` means through the end of that day.
        day = datetime.date.fromisoformat(text) + datetime.timedelta(days=1)
        ms = int(datetime.datetime(day.year, day.month, day.day).astimezone().timestamp() * 1000) - 1
    return ms


def iso_ms(ms: Optional[int]) -> Optional[str]:
    if ms is None:
        return None
    return datetime.datetime.fromtimestamp(ms / 1000).astimezone().isoformat(timespec="milliseconds")


def day_of(ms: Optional[int]) -> Optional[str]:
    if ms is None:
        return None
    return datetime.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d")


def _seconds(start: Optional[int], end: Optional[int]) -> Optional[float]:
    if start is None or end is None:
        return None
    return round((end - start) / 1000.0, 3)


# --- Addresses ---------------------------------------------------------------------------------


class _Addresses:
    """Platform parts of an address, parsed with the CLI's own parser and cached."""

    def __init__(self, core: Any, local_node: str, registered: Iterable[str]) -> None:
        self.core = core
        self.local_node = local_node
        self.registered = set(registered)
        self.cache: Dict[str, Dict[str, Any]] = {}

    def parts(self, raw: Any) -> Dict[str, Any]:
        text = str(raw or "").strip()
        hit = self.cache.get(text)
        if hit is not None:
            return hit
        out: Dict[str, Any] = {"address": text, "agent": None, "ui": None, "harness": None, "scope": None, "node": None}
        if text:
            try:
                agent, scope, node = self.core.parse_address(text)
                harness, ui, _ = self.core.resolve_agent_routing(agent, registered_agents=self.registered)
                node = node or self.local_node
                out.update(
                    address=self.core.format_address(agent, scope, None if node == self.local_node else node),
                    agent=agent,
                    ui=ui,
                    harness=harness,
                    scope=scope,
                    node=node,
                )
            except Exception:
                # Not an a-mail address (a hand-edited header, `transport:<name>`): kept as written.
                pass
        self.cache[text] = out
        return out


# --- Loading -----------------------------------------------------------------------------------


def _blank(mid: str) -> Dict[str, Any]:
    return {
        "id": mid,
        "thread_id": None,
        "thread_name": None,
        "in_reply_to": None,
        "reply_ids": [],
        "from": None,
        "to": None,
        "subject": None,
        "body": None,
        "via": None,
        "priority": None,
        "state": None,
        "status": None,
        "reason": None,
        "imported": False,
        "sent_ms": None,
        "arrived_ms": None,
        "picked_up_ms": None,
        "picked_up_by": None,
        "archived_ms": None,
        "replied_ms": None,
        "events": [],
        "_hdr": {},
    }


def _slim_event(rec: Dict[str, Any]) -> Dict[str, Any]:
    extra = rec.get("extra") if isinstance(rec.get("extra"), dict) else {}
    return {
        "seq": rec.get("seq"),
        "ts_ms": rec.get("ts_ms") if isinstance(rec.get("ts_ms"), int) else None,
        "event": str(rec.get("event") or ""),
        "state_from": rec.get("state_from"),
        "state_to": rec.get("state_to"),
        "status": rec.get("status"),
        "actor": rec.get("actor"),
        "via": rec.get("via"),
        "witnessed": rec.get("witnessed", True) is not False,
        "extra": {k: extra[k] for k in EVENT_EXTRA_KEYS if isinstance(extra.get(k), (str, int, float, bool))},
    }


def _apply_meta(m: Dict[str, Any], meta: Dict[str, Any], body: Optional[str]) -> None:
    """Fill what the records do not carry from the message's own headers."""
    def text(key: str) -> Optional[str]:
        val = meta.get(key)
        return str(val) if val not in (None, "") else None

    for key in ("thread_id", "from", "to", "subject"):
        if not m.get(key) and text(key):
            m[key] = text(key)
    m["thread_name"] = m.get("thread_name") or text("thread_name")
    m["in_reply_to"] = m.get("in_reply_to") or text("in_reply_to")
    m["priority"] = m.get("priority") or text("priority")
    m["reason"] = (
        text("rejection_reason") or text("undeliverable_reason") or text("retraction_reason")
        or text("close_note") or m.get("reason")
    )
    if body is not None and m.get("body") is None:
        m["body"] = body
    hdr = m["_hdr"]
    hdr["created_ms"] = parse_ms(meta.get("created_at"))
    hdr["sent_ms"] = parse_ms(meta.get("sent_at"))
    hdr["picked_up_ms"] = parse_ms(meta.get("picked_up_at"))
    hdr["picked_up_by"] = text("picked_up_by")
    hdr["archived_ms"] = parse_ms(meta.get("archived_at"))
    hdr["status"] = text("status")


def _parse_text(core: Any, text: Optional[str]) -> Tuple[Dict[str, Any], Optional[str]]:
    if text is None:
        return {}, None
    try:
        meta, body = core.parse_message_text(text)
        return meta, body
    except Exception:
        return {}, None


def _read_object(jmod: Any, jdir: Path, sha: Optional[str]) -> Optional[str]:
    if not sha:
        return None
    try:
        return jmod.object_path(jdir, sha).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _load_journal(core: Any, jmod: Any, jdir: Path) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int], int, int]:
    """Stream the records once; keep one aggregate per message and the first and last text it had."""
    msgs: Dict[str, Dict[str, Any]] = {}
    events: Dict[str, int] = {}
    records = 0
    missing_objects = 0
    for rec in jmod.iter_records(jdir):
        records += 1
        kind = str(rec.get("event") or "")
        events[kind] = events.get(kind, 0) + 1
        mid = rec.get("message_id")
        if not mid:
            continue
        mid = str(mid)
        m = msgs.get(mid)
        if m is None:
            m = msgs[mid] = _blank(mid)
            m["_first_obj"] = None
            m["_last_obj"] = None
        ev = _slim_event(rec)
        m["events"].append(ev)
        for key in ("thread_id", "from", "to", "subject"):
            if not m.get(key) and rec.get(key):
                m[key] = str(rec[key])
        if rec.get("via"):
            m["via"] = str(rec["via"])
        if kind == "imported":
            m["imported"] = True
        if kind == "sent" and ev["extra"].get("in_reply_to"):
            m["in_reply_to"] = str(ev["extra"]["in_reply_to"])
        if rec.get("object"):
            m["_first_obj"] = m["_first_obj"] or rec["object"]
            m["_last_obj"] = rec["object"]
    for m in msgs.values():
        first_text = _read_object(jmod, jdir, m.pop("_first_obj"))
        last_sha = m.pop("_last_obj")
        meta, body = _parse_text(core, first_text)
        if first_text is None and last_sha:
            missing_objects += 1
        last_text = _read_object(jmod, jdir, last_sha)
        if last_text is not None and last_text != first_text:
            later, later_body = _parse_text(core, last_text)
            meta = dict(meta, **{k: v for k, v in later.items() if v not in (None, "")})
            body = body if body is not None else later_body
        _apply_meta(m, meta, body)
        _derive_from_events(m)
    return msgs, events, records, missing_objects


def _first(evs: List[Dict[str, Any]], kinds: Tuple[str, ...]) -> Optional[Dict[str, Any]]:
    for ev in evs:
        if ev["event"] in kinds and ev["witnessed"] and ev["ts_ms"] is not None:
            return ev
    return None


def _derive_from_events(m: Dict[str, Any]) -> None:
    evs = m["events"]
    hdr = m["_hdr"]
    sent = _first(evs, ("sent",))
    delivered = _first(evs, ("delivered",))
    picked = _first(evs, ("picked_up",))
    m["sent_ms"] = (
        (sent or {}).get("ts_ms") or hdr.get("sent_ms") or hdr.get("created_ms") or (delivered or {}).get("ts_ms")
        or next((e["ts_ms"] for e in evs if e["ts_ms"] is not None), None)
    )
    m["arrived_ms"] = delivered["ts_ms"] if delivered else m["sent_ms"]
    if picked:
        m["picked_up_ms"] = picked["ts_ms"]
        m["picked_up_by"] = picked["extra"].get("picked_up_by") or hdr.get("picked_up_by")
    else:
        m["picked_up_ms"] = hdr.get("picked_up_ms")
        m["picked_up_by"] = hdr.get("picked_up_by") if hdr.get("picked_up_ms") else None
    closing = [e for e in evs if e["event"] in ("archived", "retracted")]
    if closing:
        last = closing[-1]
        m["status"] = last.get("status") or hdr.get("status")
        witnessed = [e for e in closing if e["witnessed"] and e["ts_ms"] is not None]
        m["archived_ms"] = witnessed[0]["ts_ms"] if witnessed else hdr.get("archived_ms")
    else:
        m["status"] = hdr.get("status")
        m["archived_ms"] = hdr.get("archived_ms")
    state = None
    for ev in evs:
        if ev.get("state_to"):
            state = str(ev["state_to"]).split("/", 1)[0]
        elif ev["event"] == "deleted":  # `amail monitor delete`: the file is gone
            state = "deleted"
    m["state"] = state


def _load_bus(core: Any, home: Path) -> Tuple[Dict[str, Dict[str, Any]], int]:
    """The bus's folders hold each message's latest state; its header stamps give the times."""
    origins = core.load_origins(home)
    msgs: Dict[str, Dict[str, Any]] = {}
    mtimes: Dict[str, float] = {}
    duplicates = 0
    for label, path in core.iter_state_files(home, state="all"):
        try:
            text = path.read_text(encoding="utf-8")
            mtime = path.stat().st_mtime
        except (OSError, UnicodeDecodeError):
            continue
        meta, body = _parse_text(core, text)
        if not meta:
            continue
        mid = str(meta.get("id") or path.stem)
        if mid in msgs:
            duplicates += 1
            if mtimes[mid] >= mtime:
                continue
        m = _blank(mid)
        _apply_meta(m, meta, body)
        m["state"] = label.split("/", 1)[0]
        origin = origins.get(mid) if isinstance(origins, dict) else None
        received_ms = None
        if isinstance(origin, dict):
            m["via"] = str(origin.get("via")) if origin.get("via") else None
            ts = origin.get("received_ts")
            if isinstance(ts, (int, float)) and not isinstance(ts, bool) and ts > 0:
                received_ms = int(round(ts * 1000))
        hdr = m["_hdr"]
        m["sent_ms"] = hdr.get("sent_ms") or hdr.get("created_ms") or received_ms or int(mtime * 1000)
        m["arrived_ms"] = received_ms or m["sent_ms"]
        m["picked_up_ms"] = hdr.get("picked_up_ms")
        m["picked_up_by"] = hdr.get("picked_up_by") if m["picked_up_ms"] else None
        m["archived_ms"] = hdr.get("archived_ms")
        m["status"] = hdr.get("status")
        m["events"] = _bus_events(m, received_ms)
        msgs[mid] = m
        mtimes[mid] = mtime
    return msgs, duplicates


def _bus_events(m: Dict[str, Any], received_ms: Optional[int]) -> List[Dict[str, Any]]:
    """Events reconstructed from header stamps, marked unwitnessed."""
    def ev(kind: str, ts: Optional[int], state_from: Optional[str], state_to: Optional[str], **extra: Any) -> Dict[str, Any]:
        return {
            "seq": None, "ts_ms": ts, "event": kind, "state_from": state_from, "state_to": state_to,
            "status": extra.pop("status", None), "actor": None, "via": extra.pop("via", None), "witnessed": False,
            "extra": {k: v for k, v in extra.items() if v is not None},
        }

    out: List[Dict[str, Any]] = []
    if received_ms is not None:
        out.append(ev("delivered", received_ms, None, "inbox", via=m.get("via")))
    else:
        out.append(ev("sent", m["sent_ms"], None, "outbox" if m["state"] == "outbox" else "inbox"))
    if m.get("picked_up_ms") is not None:
        out.append(ev("picked_up", m["picked_up_ms"], "inbox", "processing", picked_up_by=m.get("picked_up_by")))
    if m.get("archived_ms") is not None or m["state"] == "archive":
        kind = "retracted" if m.get("status") == "retracted" else "archived"
        out.append(ev(kind, m.get("archived_ms"), None, "archive", status=m.get("status"), reason=m.get("reason")))
    return out


def _finish(msgs: Dict[str, Dict[str, Any]], addrs: _Addresses) -> List[Dict[str, Any]]:
    for m in msgs.values():
        m["from_p"] = addrs.parts(m.get("from"))
        m["to_p"] = addrs.parts(m.get("to"))
        m.pop("_hdr", None)
    for m in msgs.values():
        parent = msgs.get(str(m.get("in_reply_to") or ""))
        if parent is not None and parent is not m:
            parent["reply_ids"].append(m["id"])
    for m in msgs.values():
        replies = [msgs[r]["arrived_ms"] for r in m["reply_ids"] if msgs[r].get("arrived_ms") is not None]
        m["replied_ms"] = min(replies) if replies else None
        _clamp_reconstructed_archive(m)
        m["latency"] = {
            "pickup_s": _seconds(m["arrived_ms"], m["picked_up_ms"]),
            "reply_s": _seconds(m["arrived_ms"], m["replied_ms"]),
            "pickup_to_reply_s": _seconds(m["picked_up_ms"], m["replied_ms"]),
        }
        m["day"] = day_of(m["sent_ms"])
        m["events"].sort(key=event_order)
    return sorted(msgs.values(), key=lambda m: (m["sent_ms"] or 0, m["id"]))


# Within one millisecond, a message is sent before it is picked up, and picked up before it is archived.
_EVENT_RANK = {"sent": 0, "delivered": 0, "imported": 0, "picked_up": 1, "claimed": 1, "invoke_started": 2,
               "invoke_finished": 2, "released": 2, "archived": 3, "retracted": 3}


def event_order(e: Dict[str, Any]) -> Tuple[int, int, int]:
    return (e["ts_ms"] if e["ts_ms"] is not None else 0, e.get("seq") or 0, _EVENT_RANK.get(e["event"], 2))


def _clamp_reconstructed_archive(m: Dict[str, Any]) -> None:
    """`archived_at` has whole seconds, so a reconstructed archive can land up to a second before the
    pick-up or reply it followed; it moves to the latest of those."""
    later = [t for t in (m.get("sent_ms"), m.get("picked_up_ms"), m.get("replied_ms")) if t is not None]
    if not later:
        return
    floor = max(later)
    for e in m["events"]:
        if not e["witnessed"] and e["event"] in ("archived", "retracted") and e["ts_ms"] is not None:
            if 0 < floor - e["ts_ms"] < 1000:
                e["ts_ms"] = floor
                m["archived_ms"] = floor


def _journal_has_records(jmod: Any, jdir: Path) -> bool:
    for path in jmod.month_files(jdir):
        try:
            if path.stat().st_size > 0:
                return True
        except OSError:
            continue
    return False


def load(core: Any, home: Path, source: str = "auto") -> Dict[str, Any]:
    """Every message the source knows, oldest first, with its events, platforms and latencies."""
    source = (source or "auto").strip().lower()
    if source not in SOURCES:
        raise ReportError(f"source is one of {', '.join(SOURCES)}, not {source!r}.")
    cfg = core.load_config(home)
    local_node = core.get_local_node(cfg)
    addrs = _Addresses(core, local_node, (cfg.get("agents") or {}).keys())
    enabled, jdir = core.journal_settings(home, cfg)
    jmod = core._journal_module()
    has_records = jdir.is_dir() and _journal_has_records(jmod, jdir)
    notes: List[str] = []
    if source == "auto":
        use_journal = enabled and has_records
        if not enabled:
            notes.append("The journal is off (journal.enabled is false), so this report reads the bus's folders.")
        elif not has_records:
            notes.append("The journal has no records yet, so this report reads the bus's folders.")
    else:
        use_journal = source == "journal"
        if use_journal and not enabled:
            notes.append("The journal is off (journal.enabled is false); this report reads the records it already holds.")
    event_counts: Dict[str, int] = {}
    records = 0
    if use_journal:
        msgs, event_counts, records, missing = _load_journal(core, jmod, jdir)
        if missing:
            notes.append(f"{missing} message object(s) are missing from the journal; those messages have no headers or body beyond the records.")
        where = str(jdir)
        name = "journal"
    else:
        msgs, duplicates = _load_bus(core, home)
        notes.append(
            "The bus's folders keep each message's latest state only: pick-up and archive times come from header "
            "stamps, and mail removed from the archive is absent."
        )
        if duplicates:
            notes.append(f"{duplicates} message id(s) appear in more than one folder; the newest file is used.")
        where = str(home)
        name = "bus"
    return {
        "source": name,
        "path": where,
        "notes": notes,
        "node": local_node,
        "records": records,
        "event_counts": event_counts,
        "messages": _finish(msgs, addrs),
    }


# --- Filters -----------------------------------------------------------------------------------


FILTER_FIELDS = ("text", "thread", "since", "until", "harness", "ui", "node", "address", "via")


def make_filters(core: Any, **raw: Any) -> Dict[str, Any]:
    """Normalise the shared filters; unknown or empty values are ignored."""
    given = {k: str(raw[k]).strip() for k in FILTER_FIELDS if raw.get(k) is not None and str(raw[k]).strip() != ""}
    f: Dict[str, Any] = {"applied": dict(given)}
    if "text" in given:
        f["terms"] = given["text"].lower().split()
    if "thread" in given:
        f["thread"] = given["thread"].lower()
    f["since_ms"] = _time_filter(given.get("since"), "since")
    f["until_ms"] = _time_filter(given.get("until"), "until", end_of_day=True)
    for key in ("harness", "ui", "node", "via"):
        if key in given:
            f[key] = given[key].lower()
    if "address" in given:
        agent, scope, node = core.parse_address(given["address"], field="address filter")
        f["address"] = {"agent": agent, "scope": scope, "node": node}
    return f


def _addr_match(end: Dict[str, Any], want: Dict[str, Any]) -> bool:
    if not end.get("agent"):
        return False
    # An address without a UI matches every UI of its harness, as the bus routes it.
    if "." in want["agent"]:
        if end["agent"] != want["agent"]:
            return False
    elif end.get("harness") != want["agent"]:
        return False
    if want.get("scope") and end.get("scope") != want["scope"]:
        return False
    if want.get("node") and end.get("node") != want["node"]:
        return False
    return True


def matches(m: Dict[str, Any], f: Dict[str, Any]) -> bool:
    terms = f.get("terms")
    if terms:
        hay = "\n".join(
            str(m.get(k) or "") for k in ("subject", "body", "from", "to", "id", "thread_name")
        ).lower()
        if any(t not in hay for t in terms):
            return False
    if f.get("thread") and f["thread"] not in (str(m.get("thread_id") or "").lower(), str(m.get("thread_name") or "").lower()):
        return False
    sent = m.get("sent_ms")
    if f.get("since_ms") is not None and (sent is None or sent < f["since_ms"]):
        return False
    if f.get("until_ms") is not None and (sent is None or sent > f["until_ms"]):
        return False
    ends = (m["from_p"], m["to_p"])
    if f.get("harness") and f["harness"] not in {e.get("harness") for e in ends}:
        return False
    if f.get("ui") and f["ui"] not in {e.get("ui") or NO_UI for e in ends}:
        return False
    if f.get("node") and f["node"] not in {e.get("node") for e in ends}:
        return False
    if f.get("address") and not any(_addr_match(e, f["address"]) for e in ends):
        return False
    if f.get("via") and str(m.get("via") or LOCAL_VIA).lower() != f["via"]:
        return False
    return True


def select(ds: Dict[str, Any], f: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [m for m in ds["messages"] if matches(m, f)]


# --- Views -------------------------------------------------------------------------------------


def view(m: Dict[str, Any], *, bodies: bool = False, events: bool = False, body_cap: Optional[int] = None) -> Dict[str, Any]:
    out = {k: v for k, v in m.items() if k not in ("body", "events")}
    for key in ("sent", "arrived", "picked_up", "archived", "replied"):
        out[key + "_at"] = iso_ms(m.get(key + "_ms"))
    if bodies:
        body = m.get("body")
        if body is not None and body_cap is not None and len(body) > body_cap:
            out["body_truncated"] = len(body)
            body = body[:body_cap]
        out["body"] = body
    if events:
        out["events"] = [dict(e, ts=iso_ms(e.get("ts_ms"))) for e in m["events"]]
    else:
        out["event_count"] = len(m["events"])
    return out


def _header(ds: Dict[str, Any], f: Dict[str, Any]) -> Dict[str, Any]:
    return {"source": ds["source"], "path": ds["path"], "notes": ds["notes"], "filters": f.get("applied", {})}


def search(ds: Dict[str, Any], f: Dict[str, Any], *, limit: Optional[int] = None, bodies: bool = False) -> Dict[str, Any]:
    """Matching messages, oldest first; with limit, the most recent `limit` of them."""
    found = select(ds, f)
    total = len(found)
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ReportError("limit must be a whole number, 0 or more.")
        found = found[-limit:] if limit else []
    out = _header(ds, f)
    out.update(count=len(found), total=total, messages=[view(m, bodies=bodies) for m in found])
    return out


def thread_key(m: Dict[str, Any]) -> str:
    return str(m.get("thread_id") or m["id"])


def resolve_thread(ds: Dict[str, Any], ident: str) -> str:
    """A thread id, a thread name (any case) or the id of a message in the thread."""
    text = str(ident or "").strip()
    if not text:
        raise ReportError("Name a thread: its id, its name, or a message id in it.")
    low = text.lower()
    msgs = ds["messages"]
    if any(str(m.get("thread_id") or "") == text for m in msgs):
        return text
    for m in msgs:
        if m["id"] == text:
            return thread_key(m)
    named = sorted({thread_key(m) for m in msgs if str(m.get("thread_name") or "").lower() == low})
    if len(named) > 1:
        raise ReportError(f"{len(named)} threads are named {text!r}: {', '.join(named)}. Give a thread id.")
    if named:
        return named[0]
    raise ReportError(f"No thread {text!r} in the {ds['source']}.")


def thread_trace(ds: Dict[str, Any], ident: str, f: Dict[str, Any], *, bodies: bool = False) -> Dict[str, Any]:
    """A thread's messages in send order and every event in time order, each with the gap before it."""
    tid = resolve_thread(ds, ident)
    msgs = [m for m in ds["messages"] if thread_key(m) == tid and matches(m, f)]
    timeline: List[Dict[str, Any]] = []
    for m in msgs:
        for e in m["events"]:
            timeline.append(dict(e, ts=iso_ms(e.get("ts_ms")), message_id=m["id"], subject=m.get("subject")))
    timeline.sort(key=event_order)
    prev: Optional[int] = None
    for e in timeline:
        e["delta_s"] = _seconds(prev, e["ts_ms"]) if prev is not None else None
        if e["ts_ms"] is not None:
            prev = e["ts_ms"]
    stamps = [e["ts_ms"] for e in timeline if e["ts_ms"] is not None]
    participants: List[str] = []
    for m in msgs:
        for end in (m["from_p"], m["to_p"]):
            if end["address"] and end["address"] not in participants:
                participants.append(end["address"])
    out = _header(ds, f)
    out.update(
        thread_id=tid,
        thread_name=next((m.get("thread_name") for m in msgs if m.get("thread_name")), None),
        count=len(msgs),
        participants=participants,
        first_at=iso_ms(min(stamps)) if stamps else None,
        last_at=iso_ms(max(stamps)) if stamps else None,
        span_s=_seconds(min(stamps), max(stamps)) if stamps else None,
        messages=[view(m, bodies=bodies, events=True) for m in msgs],
        timeline=timeline,
    )
    return out


def _group_key(end: Dict[str, Any], by: str) -> str:
    if by == "harness":
        return end.get("harness") or end.get("address") or UNKNOWN
    if by == "ui":
        return end.get("ui") or NO_UI
    if by == "node":
        return end.get("node") or UNKNOWN
    return end.get("address") or UNKNOWN


def graph(ds: Dict[str, Any], f: Dict[str, Any], by: str = "address") -> Dict[str, Any]:
    """Who sent to whom: one edge per (sender, recipient) pair with its message count."""
    if by not in GROUP_BY:
        raise ReportError(f"by is one of {', '.join(GROUP_BY)}, not {by!r}.")
    edges: Dict[Tuple[str, str], Dict[str, Any]] = {}
    nodes: Dict[str, Dict[str, int]] = {}
    for m in select(ds, f):
        a, b = _group_key(m["from_p"], by), _group_key(m["to_p"], by)
        edge = edges.setdefault((a, b), {"from": a, "to": b, "count": 0, "_reply": []})
        edge["count"] += 1
        if m["latency"]["reply_s"] is not None:
            edge["_reply"].append(m["latency"]["reply_s"])
        nodes.setdefault(a, {"sent": 0, "received": 0})["sent"] += 1
        nodes.setdefault(b, {"sent": 0, "received": 0})["received"] += 1
    rows = []
    for edge in sorted(edges.values(), key=lambda e: (-e["count"], e["from"], e["to"])):
        replies = sorted(edge.pop("_reply"))
        edge["replied"] = len(replies)
        edge["median_reply_s"] = percentile(replies, 0.5)
        rows.append(edge)
    out = _header(ds, f)
    out.update(
        by=by,
        nodes=[{"id": k, **v} for k, v in sorted(nodes.items(), key=lambda kv: (-(kv[1]["sent"] + kv[1]["received"]), kv[0]))],
        edges=rows,
    )
    return out


def _dot_id(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def to_dot(g: Dict[str, Any]) -> str:
    lines = ["digraph amail {", "  rankdir=LR;", '  node [shape=box, fontname="Helvetica"];', '  edge [fontname="Helvetica"];']
    for node in g["nodes"]:
        lines.append(f"  {_dot_id(node['id'])};")
    top = max([e["count"] for e in g["edges"]] or [1])
    for e in g["edges"]:
        width = 1 + 3 * math.log(e["count"]) / math.log(top) if top > 1 else 1
        lines.append(f"  {_dot_id(e['from'])} -> {_dot_id(e['to'])} [label=\"{e['count']}\", penwidth={width:.2f}];")
    lines.append("}")
    return "\n".join(lines) + "\n"


# --- Statistics --------------------------------------------------------------------------------


def percentile(values: List[float], p: float) -> Optional[float]:
    """Linear interpolation between closest ranks (numpy's default) on sorted values."""
    if not values:
        return None
    k = (len(values) - 1) * p
    lo = math.floor(k)
    hi = min(lo + 1, len(values) - 1)
    return round(values[lo] + (values[hi] - values[lo]) * (k - lo), 3)


def distribution(values: List[float]) -> Dict[str, Any]:
    vals = sorted(values)
    return {
        "count": len(vals),
        "min": vals[0] if vals else None,
        "median": percentile(vals, 0.5),
        "p90": percentile(vals, 0.9),
        "max": vals[-1] if vals else None,
        "mean": round(sum(vals) / len(vals), 3) if vals else None,
    }


def _ranked(counts: Dict[str, int]) -> Dict[str, int]:
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def stats(ds: Dict[str, Any], f: Dict[str, Any]) -> Dict[str, Any]:
    """Counts by sender, recipient, platform, via, day, status and event; latency distributions.

    A harness, UI or node counts a message once when either end of it has that value."""
    msgs = select(ds, f)
    tallies: Dict[str, Dict[str, int]] = {k: {} for k in (
        "by_sender", "by_recipient", "by_harness", "by_ui", "by_node", "by_via", "by_day", "by_status", "by_state", "events",
    )}

    def bump(table: str, key: Any) -> None:
        key = str(key)
        tallies[table][key] = tallies[table].get(key, 0) + 1

    latencies: Dict[str, List[float]] = {k: [] for k in LATENCY_KEYS}
    threads = set()
    for m in msgs:
        threads.add(thread_key(m))
        ends = (m["from_p"], m["to_p"])
        bump("by_sender", m["from_p"]["address"] or UNKNOWN)
        bump("by_recipient", m["to_p"]["address"] or UNKNOWN)
        for value in {e.get("harness") or UNKNOWN for e in ends}:
            bump("by_harness", value)
        for value in {e.get("ui") or NO_UI for e in ends}:
            bump("by_ui", value)
        for value in {e.get("node") or UNKNOWN for e in ends}:
            bump("by_node", value)
        bump("by_via", m.get("via") or LOCAL_VIA)
        bump("by_day", m.get("day") or UNKNOWN)
        bump("by_status", m.get("status") or "open")
        bump("by_state", m.get("state") or UNKNOWN)
        for e in m["events"]:
            bump("events", e["event"])
        for key in LATENCY_KEYS:
            if m["latency"][key] is not None:
                latencies[key].append(m["latency"][key])
    stamps = [m["sent_ms"] for m in msgs if m.get("sent_ms") is not None]
    out = _header(ds, f)
    out.update(
        messages=len(msgs),
        threads=len(threads),
        first_at=iso_ms(min(stamps)) if stamps else None,
        last_at=iso_ms(max(stamps)) if stamps else None,
        replied=sum(1 for m in msgs if m["reply_ids"]),
        undeliverable=sum(1 for m in msgs if m.get("status") == "undeliverable"),
        retracted=sum(1 for m in msgs if m.get("status") == "retracted"),
        rejected=sum(1 for m in msgs if m.get("status") == "rejected"),
        latency={k: distribution(v) for k, v in latencies.items()},
    )
    for table, counts in tallies.items():
        out[table] = dict(sorted(counts.items())) if table == "by_day" else _ranked(counts)
    return out


# --- Text output -------------------------------------------------------------------------------


def fmt_seconds(s: Optional[float]) -> str:
    if s is None:
        return "-"
    a = abs(s)
    if a < 1:
        return f"{s * 1000:.0f} ms"
    if a < 60:
        return f"{s:.2f} s" if a < 10 else f"{s:.1f} s"
    if a < 3600:
        return f"{s / 60:.1f} min"
    if a < 86400:
        return f"{s / 3600:.1f} h"
    return f"{s / 86400:.1f} d"


def _short_time(ms: Optional[int]) -> str:
    if ms is None:
        return "-" * 19
    return datetime.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M:%S")


def _clock(ms: Optional[int]) -> str:
    if ms is None:
        return "-" * 12
    dt = datetime.datetime.fromtimestamp(ms / 1000)
    return dt.strftime("%H:%M:%S.") + f"{dt.microsecond // 1000:03d}"


def _notes(res: Dict[str, Any]) -> List[str]:
    lines = [f"source: {res['source']} ({res['path']})"]
    lines.extend(f"note: {n}" for n in res.get("notes") or [])
    return lines


def format_search(res: Dict[str, Any]) -> str:
    lines = _notes(res)
    if not res["messages"]:
        lines.append("No messages match.")
        return "\n".join(lines) + "\n"
    for m in res["messages"]:
        status = f" [{m['status']}]" if m.get("status") else f" [{m.get('state') or '?'}]"
        reply = f" reply {fmt_seconds(m['latency']['reply_s'])}" if m["latency"]["reply_s"] is not None else ""
        lines.append(
            f"{_short_time(m.get('sent_ms'))}  {m['from_p']['address'] or '?'} -> {m['to_p']['address'] or '?'}"
            f"{status}{reply}  \"{m.get('subject') or ''}\"  {m['id']} ({m.get('thread_name') or m.get('thread_id') or '-'})"
        )
        if "body" in m and m["body"] is not None:
            lines.extend("    " + ln for ln in m["body"].rstrip("\n").split("\n"))
    shown = f"{res['count']} of {res['total']}" if res["count"] != res["total"] else str(res["count"])
    lines.append(f"{shown} message(s).")
    return "\n".join(lines) + "\n"


def _event_line(e: Dict[str, Any]) -> str:
    move = ""
    if e.get("state_from") or e.get("state_to"):
        move = f" {e.get('state_from') or ''}->{e.get('state_to') or ''}"
    status = f" [{e['status']}]" if e.get("status") else ""
    by = e["extra"].get("picked_up_by")
    by = f" by {by}" if by else ""
    actor = f" ({e['actor']})" if e.get("actor") else ""
    via = f" via {e['via']}" if e.get("via") else ""
    seen = "" if e.get("witnessed", True) else " (reconstructed)"
    delta = f"+{fmt_seconds(e['delta_s'])}" if e.get("delta_s") is not None else ""
    return f"  {_clock(e.get('ts_ms'))} {delta:>10}  {e['event']}{seen}{move}{status}{by}{via}{actor}"


def format_thread(res: Dict[str, Any]) -> str:
    lines = _notes(res)
    name = res.get("thread_name") or res["thread_id"]
    lines.append(
        f"thread {name} ({res['thread_id']}): {res['count']} message(s), {len(res['participants'])} participant(s), "
        f"span {fmt_seconds(res.get('span_s'))}"
    )
    by_id = {m["id"]: m for m in res["messages"]}
    current = None
    for e in res["timeline"]:
        if e["message_id"] != current:
            current = e["message_id"]
            m = by_id[current]
            reply_to = f" re {m['in_reply_to']}" if m.get("in_reply_to") else ""
            lines.append(f"{m['id']}  {m['from_p']['address']} -> {m['to_p']['address']}  \"{m.get('subject') or ''}\"{reply_to}")
        lines.append(_event_line(e))
    lines.append("latency (arrival -> pick-up, arrival -> reply):")
    for m in res["messages"]:
        lat = m["latency"]
        lines.append(f"  {m['id']}  picked up {fmt_seconds(lat['pickup_s'])}, replied {fmt_seconds(lat['reply_s'])}")
    for m in res["messages"]:
        if m.get("body") is not None:
            lines.append(f"--- {m['id']} ---")
            lines.append(m["body"].rstrip("\n"))
    return "\n".join(lines) + "\n"


def format_graph(res: Dict[str, Any]) -> str:
    lines = _notes(res)
    if not res["edges"]:
        lines.append("No messages match.")
        return "\n".join(lines) + "\n"
    width = max(len(e["from"]) for e in res["edges"])
    for e in res["edges"]:
        med = f"  median reply {fmt_seconds(e['median_reply_s'])}" if e["median_reply_s"] is not None else ""
        lines.append(f"{e['from']:<{width}} -> {e['to']}  {e['count']}{med}")
    return "\n".join(lines) + "\n"


def format_stats(res: Dict[str, Any]) -> str:
    lines = _notes(res)
    lines.append(
        f"messages: {res['messages']} in {res['threads']} thread(s), {res.get('first_at') or '-'} to {res.get('last_at') or '-'}"
    )
    lines.append(
        f"replied: {res['replied']}, undeliverable: {res['undeliverable']}, retracted: {res['retracted']}, rejected: {res['rejected']}"
    )
    names = {"pickup_s": "arrival -> pick-up", "reply_s": "arrival -> reply", "pickup_to_reply_s": "pick-up -> reply"}
    for key, label in names.items():
        d = res["latency"][key]
        if d["count"]:
            lines.append(
                f"{label}: n={d['count']} median {fmt_seconds(d['median'])}, p90 {fmt_seconds(d['p90'])}, "
                f"min {fmt_seconds(d['min'])}, max {fmt_seconds(d['max'])}"
            )
    for table in ("by_sender", "by_recipient", "by_harness", "by_ui", "by_node", "by_via", "by_status", "by_state", "by_day", "events"):
        counts = res[table]
        if counts:
            lines.append(f"{table.replace('by_', 'by ')}:")
            width = max(len(k) for k in counts)
            lines.extend(f"  {k:<{width}}  {v}" for k, v in counts.items())
    return "\n".join(lines) + "\n"


# --- HTML --------------------------------------------------------------------------------------


def _csp_hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii") + "'"


def _json_for_script(obj: Any) -> str:
    """JSON that cannot close its <script> element or open a comment: <, > and & are escaped."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (
        text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
        .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    )


def render_html(
    ds: Dict[str, Any],
    f: Dict[str, Any],
    *,
    bodies: bool = True,
    version: str = "",
    max_messages: int = HTML_MAX_MESSAGES,
    max_body_chars: int = HTML_MAX_BODY_CHARS,
) -> Tuple[str, Dict[str, Any]]:
    """One self-contained page: the data as inert JSON and the app inline, with a CSP that allows
    only those two inline blocks and refuses every network request."""
    msgs = select(ds, f)
    notes = list(ds["notes"])
    total = len(msgs)
    if total > max_messages:
        msgs = msgs[-max_messages:]
        notes.append(f"This file holds the most recent {max_messages} of {total} matching messages.")
    views = [view(m, bodies=bodies, events=True, body_cap=max_body_chars) for m in msgs]
    cut = sum(1 for v in views if v.get("body_truncated"))
    if cut:
        notes.append(f"{cut} body(ies) longer than {max_body_chars} characters are cut short.")
    if not bodies:
        notes.append("Message bodies are left out of this file (--no-bodies); search covers headers only.")
    payload = {
        "format": REPORT_FORMAT,
        "format_version": REPORT_FORMAT_VERSION,
        "amail_version": version,
        "generated_at": iso_ms(int(datetime.datetime.now().timestamp() * 1000)),
        "source": ds["source"],
        "node": ds["node"],
        "notes": notes,
        "bodies": bool(bodies),
        "filters": f.get("applied", {}),
        "total": total,
        "messages": views,
    }
    csp = (
        "default-src 'none'; "
        f"script-src {_csp_hash(APP_JS)}; "
        f"style-src {_csp_hash(APP_CSS)}; "
        "base-uri 'none'; form-action 'none'"
    )
    page = (
        HTML_TEMPLATE.replace("@@CSP@@", csp)
        .replace("@@CSS@@", APP_CSS)
        .replace("@@DATA@@", _json_for_script(payload))
        .replace("@@JS@@", APP_JS)
    )
    summary = {"messages": len(views), "total": total, "bodies": bool(bodies), "notes": notes, "bytes": len(page.encode("utf-8"))}
    return page, summary


def default_html_path(now: Optional[datetime.datetime] = None) -> Path:
    stamp = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
    return Path.cwd() / f"amail-report-{stamp}.html"


def write_private(path: Path, text: str) -> Path:
    """Write `text` to `path` with mode 0600, through a private temporary file beside it."""
    path = Path(path).expanduser()
    if not path.parent.is_dir():
        raise ReportError(f"No such directory for the report: {path.parent}")
    tmp = path.parent / f".{path.name}.{secrets.token_hex(4)}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise
    os.chmod(path, 0o600)
    return path.resolve()


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="@@CSP@@">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>a-mail report</title>
<style>@@CSS@@</style>
</head>
<body>
<div id="am-app" class="am-root"><noscript>This report needs JavaScript to draw its views.</noscript></div>
<script type="application/json" id="am-data">@@DATA@@</script>
<script>@@JS@@</script>
</body>
</html>
"""

APP_CSS = r"""
:root{color-scheme:light dark}
body{margin:0}
.am-root{--bg:#fbfbfa;--surface:#fff;--panel:#f3f3f1;--line:#e2e2de;--text:#191919;--text2:#666;--accent:#257de0;
--s1:#257de0;--s2:#f47230;--s3:#00b894;--other:#9a9a9a;--warn:#a1302a;--hi:rgba(37,125,224,.12);
min-height:100vh;background:var(--bg);color:var(--text);
font:13px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
@media (prefers-color-scheme:dark){.am-root{--bg:#141414;--surface:#1b1b1b;--panel:#222;--line:#343434;--text:#efefef;
--text2:#9c9c9c;--accent:#338ced;--s1:#338ced;--s2:#e76624;--s3:#00a888;--other:#777;--warn:#f08a84;--hi:rgba(51,140,237,.18)}}
.am-root *{box-sizing:border-box}
.am-top{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 12px;padding:10px 16px;border-bottom:1px solid var(--line);background:var(--surface)}
.am-title{font-size:15px;font-weight:600}
.am-meta{color:var(--text2);font-variant-numeric:tabular-nums}
.am-chip{display:inline-block;padding:1px 8px;border:1px solid var(--line);border-radius:10px;color:var(--text2);font-size:12px;cursor:default;white-space:nowrap}
.am-chip.am-warnchip{border-color:var(--warn);color:var(--warn)}
.am-filters{display:flex;flex-wrap:wrap;gap:6px;align-items:center;padding:8px 16px;border-bottom:1px solid var(--line);background:var(--surface)}
.am-filters input,.am-filters select,.am-root button,.am-group select{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:5px;padding:3px 6px}
.am-filters input[type=search]{width:220px}
.am-filters input.am-mid{width:150px}
.am-count{margin-left:auto;color:var(--text2);font-variant-numeric:tabular-nums;min-width:140px;text-align:right;white-space:nowrap}
.am-tabs{display:flex;gap:2px;padding:6px 16px 0;border-bottom:1px solid var(--line)}
.am-tabs button{border:1px solid transparent;border-bottom:none;border-radius:6px 6px 0 0;background:none;padding:5px 12px;cursor:pointer;color:var(--text2)}
.am-tabs button[aria-selected=true]{border-color:var(--line);background:var(--surface);color:var(--text);margin-bottom:-1px}
.am-view{padding:12px 16px}
.am-root table{border-collapse:collapse;width:100%}
.am-root th,.am-root td{text-align:left;padding:4px 8px;border-bottom:1px solid var(--line);vertical-align:top}
.am-root th{color:var(--text2);font-weight:500;position:sticky;top:0;background:var(--bg)}
.am-num,.am-time{font-variant-numeric:tabular-nums;white-space:nowrap}
.am-root .am-num,.am-root th.am-num,.am-root td.am-num{text-align:right}
.am-root svg.am-fit{max-width:100%;height:auto}
.am-addr{white-space:nowrap;max-width:220px;overflow:hidden;text-overflow:ellipsis}
.am-rows tr{cursor:pointer}
.am-rows tr:hover{background:var(--hi)}
.am-muted{color:var(--text2)}
.am-status{white-space:nowrap}
.am-st-undeliverable,.am-st-rejected{color:var(--warn)}
.am-split{display:grid;grid-template-columns:minmax(220px,300px) minmax(0,1fr);gap:16px}
.am-tlist{max-height:calc(100vh - 190px);overflow:auto;border:1px solid var(--line);border-radius:6px;background:var(--surface)}
.am-tlist button{display:block;width:100%;text-align:left;border:none;border-bottom:1px solid var(--line);border-radius:0;background:none;padding:6px 10px;cursor:pointer}
.am-tlist button:hover{background:var(--hi)}
.am-tlist button[aria-current=true]{background:var(--hi);font-weight:600}
.am-tname{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.am-tsub{display:block;color:var(--text2);font-size:12px;font-weight:400;font-variant-numeric:tabular-nums}
.am-trace h3{margin:0 0 4px;font-size:14px;overflow-wrap:anywhere}
.am-svgwrap{overflow:auto;border:1px solid var(--line);border-radius:6px;background:var(--surface);margin:8px 0}
.am-svgwrap svg{display:block}
.am-root svg text{fill:var(--text);font-size:12px}
.am-root svg .am-t2{fill:var(--text2);font-size:11px}
.am-life{stroke:var(--line);stroke-dasharray:4 4}
.am-msgline{stroke:var(--s1);stroke-width:2;fill:none}
.am-msg{cursor:pointer}
.am-msg:hover .am-msgline{stroke-width:3}
.am-arrowhead{fill:var(--s1)}
.am-garrowhead{fill:var(--text2)}
.am-edge{fill:none;stroke:var(--text2);stroke-opacity:.55}
.am-edge.am-on{stroke:var(--accent);stroke-opacity:1}
.am-edge.am-off{stroke-opacity:.12}
.am-node{cursor:pointer;stroke:var(--surface);stroke-width:2}
.am-group{margin-bottom:6px}
.am-legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--text2);font-size:12px;margin:0 0 10px}
.am-sw{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:5px;vertical-align:-1px}
.am-sw1{background:var(--s1)}.am-sw2{background:var(--s2)}.am-sw3{background:var(--s3)}.am-sw0{background:var(--other)}
.am-c1{fill:var(--s1)}.am-c2{fill:var(--s2)}.am-c3{fill:var(--s3)}.am-c0{fill:var(--other)}
.am-tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:8px;margin-bottom:14px}
.am-tile{border:1px solid var(--line);border-radius:6px;padding:8px 10px;background:var(--surface)}
.am-tile b{display:block;font-size:20px;font-weight:600;font-variant-numeric:tabular-nums;white-space:nowrap}
.am-tile span{color:var(--text2);font-size:12px}
.am-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px}
.am-card{border:1px solid var(--line);border-radius:6px;padding:8px 10px;background:var(--surface)}
.am-card h3{margin:0 0 6px;font-size:13px;font-weight:600}
.am-bar{display:grid;grid-template-columns:minmax(80px,40%) 1fr 48px;gap:6px;align-items:center;margin:2px 0}
.am-bar.am-pick{cursor:pointer}
.am-bar.am-pick:hover .am-lab{color:var(--accent)}
.am-bar .am-lab{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.am-track{height:10px;background:var(--panel);border-radius:0 4px 4px 0}
.am-fill{height:10px;background:var(--s1);border-radius:0 4px 4px 0;min-width:2px}
.am-barcol{fill:var(--s1)}
.am-barcol.am-pick{cursor:pointer}
.am-barcol:hover{opacity:.75}
.am-axis{stroke:var(--line)}
.am-dot{fill:var(--s1);stroke:var(--surface);stroke-width:1.5;cursor:pointer}
.am-drawer{position:fixed;top:0;right:0;bottom:0;width:min(620px,100vw);background:var(--surface);border-left:1px solid var(--line);
box-shadow:-8px 0 24px rgba(0,0,0,.15);overflow:auto;padding:14px 18px}
.am-drawer h2{margin:0 0 10px;font-size:16px;padding-right:60px;overflow-wrap:anywhere}
.am-drawer h3{font-size:13px;margin:14px 0 6px}
.am-close{position:absolute;top:10px;right:12px;cursor:pointer}
.am-dl{display:grid;grid-template-columns:110px minmax(0,1fr);gap:3px 10px;margin:0 0 12px}
.am-dl dt{color:var(--text2)}
.am-dl dd{margin:0;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.am-link{border:none;background:none;padding:0;color:var(--accent);cursor:pointer;text-decoration:underline;font:inherit;text-align:left}
.am-root button.am-link{border:none;background:none;padding:0}
.am-body{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:10px;
font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;max-height:50vh;overflow:auto;margin:0}
.am-empty{color:var(--text2);padding:24px 0}
.am-cap{color:var(--text2);font-size:12px;margin:6px 0}
.am-tablewrap{overflow:auto}
@media (max-width:760px){.am-split{grid-template-columns:minmax(0,1fr)}.am-tlist{max-height:240px}.am-count{margin-left:0;text-align:left}
.am-filters input[type=search],.am-filters input.am-mid{width:100%}}
"""

APP_JS = r"""
(function () {
"use strict";
var D;
var app = document.getElementById("am-app");
try {
  D = JSON.parse(document.getElementById("am-data").textContent);
} catch (err) {
  app.textContent = "This report's data could not be read: " + err;
  return;
}
var ALL = D.messages || [];
var BY_ID = new Map(ALL.map(function (m) { return [m.id, m]; }));
var NO_UI = "(none)", LOCAL_VIA = "local", UNKNOWN = "(unknown)";
var SVGNS = "http://www.w3.org/2000/svg";
var TABS = [["messages", "Messages"], ["threads", "Threads"], ["graph", "Graph"], ["stats", "Stats"], ["timeline", "Timeline"]];
var PREF_KEY = "amail-report-prefs";
var MAX_ROWS = 1000, MAX_DOTS = 5000;

// DOM helpers: mail text enters the page only through textContent and setAttribute.
function el(tag, cls, text) {
  var n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
}
function sv(tag, attrs, text) {
  var n = document.createElementNS(SVGNS, tag);
  if (attrs) Object.keys(attrs).forEach(function (k) { n.setAttribute(k, String(attrs[k])); });
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
}
function tip(node, text) { node.appendChild(sv("title", null, text)); return node; }
function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
function add(parent) { for (var i = 1; i < arguments.length; i++) if (arguments[i]) parent.appendChild(arguments[i]); return parent; }
function cmp(a, b) { return a < b ? -1 : a > b ? 1 : 0; }

function pad(n, w) { n = String(n); while (n.length < (w || 2)) n = "0" + n; return n; }
function fmtTime(ms) {
  if (ms === null || ms === undefined || isNaN(ms)) return "-";
  var d = new Date(ms);
  return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) + " " + pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
}
function fmtClock(ms) {
  if (ms === null || ms === undefined) return "-";
  var d = new Date(ms);
  return pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds()) + "." + pad(d.getMilliseconds(), 3);
}
function fmtDur(s) {
  if (s === null || s === undefined) return "-";
  var a = Math.abs(s);
  if (a < 1) return (s * 1000).toFixed(0) + " ms";
  if (a < 60) return s.toFixed(a < 10 ? 2 : 1) + " s";
  if (a < 3600) return (s / 60).toFixed(1) + " min";
  if (a < 86400) return (s / 3600).toFixed(1) + " h";
  return (s / 86400).toFixed(1) + " d";
}
function trunc(s, n) { s = String(s || ""); return s.length > n ? s.slice(0, n - 1) + "…" : s; }

// The chosen tab and graph grouping persist between visits.
var prefs = { tab: "messages", by: "address" };
try {
  var saved = JSON.parse(localStorage.getItem(PREF_KEY) || "{}");
  if (saved && typeof saved === "object") { if (saved.tab) prefs.tab = saved.tab; if (saved.by) prefs.by = saved.by; }
} catch (e) {}
function savePrefs() { try { localStorage.setItem(PREF_KEY, JSON.stringify(prefs)); } catch (e) {} }

// Filters: the same rules as amail_report.matches.
var F = { text: "", thread: "", since: "", until: "", harness: "", ui: "", node: "", address: "", via: "" };
function parseAddr(raw) {
  var s = String(raw || "").trim().toLowerCase();
  if (!s) return null;
  var node = null, scope = null, left = s, at = s.indexOf("@");
  if (at >= 0) { node = s.slice(at + 1) || null; left = s.slice(0, at); }
  var sl = left.indexOf("/");
  if (sl >= 0) { scope = left.slice(sl + 1) || null; left = left.slice(0, sl); }
  return { agent: left, scope: scope, node: node };
}
function addrMatch(e, want) {
  if (!e.agent) return false;
  if (want.agent.indexOf(".") >= 0) { if (e.agent !== want.agent) return false; }
  else if (e.harness !== want.agent) return false;
  if (want.scope && e.scope !== want.scope) return false;
  if (want.node && e.node !== want.node) return false;
  return true;
}
function compile() {
  var f = {};
  var t = F.text.trim().toLowerCase();
  if (t) f.terms = t.split(/\s+/);
  if (F.thread.trim()) f.thread = F.thread.trim().toLowerCase();
  if (F.since) { var a = new Date(F.since).getTime(); if (!isNaN(a)) f.since = a; }
  if (F.until) { var b = new Date(F.until).getTime(); if (!isNaN(b)) f.until = b; }
  ["harness", "ui", "node", "via"].forEach(function (k) { if (F[k]) f[k] = F[k].toLowerCase(); });
  if (F.address.trim()) f.address = parseAddr(F.address);
  return f;
}
function matches(m, f) {
  if (f.terms) {
    var hay = [m.subject, m.body, m.from, m.to, m.id, m.thread_name].map(function (x) { return x === null || x === undefined ? "" : String(x); }).join("\n").toLowerCase();
    for (var i = 0; i < f.terms.length; i++) if (hay.indexOf(f.terms[i]) < 0) return false;
  }
  if (f.thread && f.thread !== String(m.thread_id || "").toLowerCase() && f.thread !== String(m.thread_name || "").toLowerCase()) return false;
  var s = m.sent_ms;
  if (f.since !== undefined && (s === null || s < f.since)) return false;
  if (f.until !== undefined && (s === null || s > f.until)) return false;
  var ends = [m.from_p, m.to_p];
  if (f.harness && !ends.some(function (e) { return e.harness === f.harness; })) return false;
  if (f.ui && !ends.some(function (e) { return (e.ui || NO_UI) === f.ui; })) return false;
  if (f.node && !ends.some(function (e) { return e.node === f.node; })) return false;
  if (f.address && !ends.some(function (e) { return addrMatch(e, f.address); })) return false;
  if (f.via && String(m.via || LOCAL_VIA).toLowerCase() !== f.via) return false;
  return true;
}
function threadKey(m) { return m.thread_id || m.id; }
var RANK = { sent: 0, delivered: 0, imported: 0, picked_up: 1, claimed: 1, invoke_started: 2, invoke_finished: 2, released: 2, archived: 3, retracted: 3 };
function rank(e) { return e.event in RANK ? RANK[e.event] : 2; }

// Statistics: the same rules as amail_report.stats.
function percentile(v, p) {
  if (!v.length) return null;
  var k = (v.length - 1) * p, lo = Math.floor(k), hi = Math.min(lo + 1, v.length - 1);
  return Math.round((v[lo] + (v[hi] - v[lo]) * (k - lo)) * 1000) / 1000;
}
function distribution(vals) {
  var v = vals.slice().sort(function (a, b) { return a - b; });
  var sum = v.reduce(function (a, b) { return a + b; }, 0);
  return { count: v.length, min: v.length ? v[0] : null, median: percentile(v, 0.5), p90: percentile(v, 0.9),
    max: v.length ? v[v.length - 1] : null, mean: v.length ? Math.round(sum / v.length * 1000) / 1000 : null, values: v };
}
function ranked(counts) {
  return Object.keys(counts).map(function (k) { return [k, counts[k]]; }).sort(function (a, b) { return b[1] - a[1] || cmp(a[0], b[0]); });
}
function computeStats(msgs) {
  var T = { by_sender: {}, by_recipient: {}, by_harness: {}, by_ui: {}, by_node: {}, by_via: {}, by_day: {}, by_status: {}, by_state: {}, events: {} };
  function bump(t, k) { k = String(k); T[t][k] = (T[t][k] || 0) + 1; }
  var lat = { pickup_s: [], reply_s: [], pickup_to_reply_s: [] }, threads = new Set();
  var out = { replied: 0, undeliverable: 0, retracted: 0, rejected: 0 };
  msgs.forEach(function (m) {
    threads.add(threadKey(m));
    var h = {}, u = {}, n = {};
    bump("by_sender", m.from_p.address || UNKNOWN);
    bump("by_recipient", m.to_p.address || UNKNOWN);
    [m.from_p, m.to_p].forEach(function (e) { h[e.harness || UNKNOWN] = 1; u[e.ui || NO_UI] = 1; n[e.node || UNKNOWN] = 1; });
    Object.keys(h).forEach(function (k) { bump("by_harness", k); });
    Object.keys(u).forEach(function (k) { bump("by_ui", k); });
    Object.keys(n).forEach(function (k) { bump("by_node", k); });
    bump("by_via", m.via || LOCAL_VIA);
    bump("by_day", m.day || UNKNOWN);
    bump("by_status", m.status || "open");
    bump("by_state", m.state || UNKNOWN);
    (m.events || []).forEach(function (e) { bump("events", e.event); });
    Object.keys(lat).forEach(function (k) { if (m.latency[k] !== null && m.latency[k] !== undefined) lat[k].push(m.latency[k]); });
    if (m.reply_ids && m.reply_ids.length) out.replied++;
    if (m.status === "undeliverable") out.undeliverable++;
    if (m.status === "retracted") out.retracted++;
    if (m.status === "rejected") out.rejected++;
  });
  out.messages = msgs.length;
  out.threads = threads.size;
  out.latency = {};
  Object.keys(lat).forEach(function (k) { out.latency[k] = distribution(lat[k]); });
  Object.keys(T).forEach(function (k) { out[k] = ranked(T[k]); });
  return out;
}
function groupKey(e, by) {
  if (by === "harness") return e.harness || e.address || UNKNOWN;
  if (by === "ui") return e.ui || NO_UI;
  if (by === "node") return e.node || UNKNOWN;
  return e.address || UNKNOWN;
}
function computeGraph(msgs, by) {
  var edges = new Map(), nodes = new Map();
  function node(id) { if (!nodes.has(id)) nodes.set(id, { id: id, sent: 0, received: 0, harness: {} }); return nodes.get(id); }
  msgs.forEach(function (m) {
    var a = groupKey(m.from_p, by), b = groupKey(m.to_p, by), key = a + "\u0000" + b;
    var e = edges.get(key);
    if (!e) { e = { from: a, to: b, count: 0, reply: [] }; edges.set(key, e); }
    e.count++;
    if (m.latency.reply_s !== null && m.latency.reply_s !== undefined) e.reply.push(m.latency.reply_s);
    var na = node(a), nb = node(b), ha = m.from_p.harness || UNKNOWN, hb = m.to_p.harness || UNKNOWN;
    na.sent++; nb.received++;
    na.harness[ha] = (na.harness[ha] || 0) + 1;
    nb.harness[hb] = (nb.harness[hb] || 0) + 1;
  });
  var list = Array.from(edges.values()).map(function (e) {
    var r = e.reply.sort(function (x, y) { return x - y; });
    return { from: e.from, to: e.to, count: e.count, replied: r.length, median_reply_s: percentile(r, 0.5) };
  }).sort(function (x, y) { return y.count - x.count || cmp(x.from, y.from) || cmp(x.to, y.to); });
  var nl = Array.from(nodes.values()).sort(function (x, y) { return (y.sent + y.received) - (x.sent + x.received) || cmp(x.id, y.id); });
  return { nodes: nl, edges: list };
}

// Page frame
var CUR = ALL, dirty = {}, selectedThread = null, inputs = {};
var root = el("div");
var top = add(el("div", "am-top"), el("span", "am-title", "a-mail report"),
  el("span", "am-meta", "node " + D.node + " · " + ALL.length + " message(s) · generated " + fmtTime(Date.parse(D.generated_at))));
var chipSrc = el("span", "am-chip", D.source === "journal" ? "journal" : "bus folders");
chipSrc.title = D.source === "journal"
  ? "Read from the journal: every event and every version of every message."
  : "Read from the bus's folders: each message's latest state.\nTimes come from its header stamps.";
top.appendChild(chipSrc);
if (!D.bodies) { var cb = el("span", "am-chip am-warnchip", "no bodies"); cb.title = "Message bodies are not in this file.\nSearch covers headers only."; top.appendChild(cb); }
if (D.total > ALL.length) { var cc = el("span", "am-chip am-warnchip", ALL.length + " of " + D.total); cc.title = "This file holds the most recent " + ALL.length + " of " + D.total + " matching messages."; top.appendChild(cc); }
if (D.notes && D.notes.length) { var cn = el("span", "am-chip", "ⓘ notes"); cn.title = D.notes.join("\n"); top.appendChild(cn); }
var fk = Object.keys(D.filters || {});
if (fk.length) { var cf = el("span", "am-chip", "pre-filtered"); cf.title = fk.map(function (k) { return k + ": " + D.filters[k]; }).join("\n"); top.appendChild(cf); }

function uniq(fn) {
  var c = new Map();
  ALL.forEach(function (m) { fn(m).forEach(function (v) { if (v) c.set(v, (c.get(v) || 0) + 1); }); });
  return Array.from(c.entries()).sort(function (a, b) { return b[1] - a[1] || cmp(a[0], b[0]); }).map(function (x) { return x[0]; });
}
function selectFor(key, label, values) {
  var s = el("select"); s.title = label; s.setAttribute("aria-label", label);
  var any = el("option", null, "any " + label); any.value = ""; s.appendChild(any);
  values.forEach(function (v) { var o = el("option", null, v); o.value = v; s.appendChild(o); });
  s.addEventListener("change", function () { F[key] = s.value; refresh(); });
  inputs[key] = s;
  return s;
}
function datalist(id, values) {
  var d = el("datalist"); d.id = id;
  values.slice(0, 1000).forEach(function (v) { var o = el("option"); o.value = v; d.appendChild(o); });
  return d;
}
function textInput(key, type, label, cls, list) {
  var i = el("input", cls); i.type = type; i.title = label; i.setAttribute("aria-label", label);
  if (type !== "datetime-local") i.placeholder = label;
  if (list) i.setAttribute("list", list);
  var timer = null;
  i.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(function () { F[key] = i.value; refresh(); }, 150); });
  inputs[key] = i;
  return i;
}
var filters = el("div", "am-filters");
add(filters,
  textInput("text", "search", "Search subject, body, address", null),
  textInput("thread", "text", "Thread id or name", "am-mid", "am-dl-threads"),
  textInput("address", "text", "Address", "am-mid", "am-dl-addr"),
  selectFor("harness", "harness", uniq(function (m) { return [m.from_p.harness, m.to_p.harness]; })),
  selectFor("ui", "UI", uniq(function (m) { return [m.from_p.ui || NO_UI, m.to_p.ui || NO_UI]; })),
  selectFor("node", "node", uniq(function (m) { return [m.from_p.node, m.to_p.node]; })),
  selectFor("via", "via", uniq(function (m) { return [m.via || LOCAL_VIA]; })),
  textInput("since", "datetime-local", "Since", null),
  textInput("until", "datetime-local", "Until", null),
  datalist("am-dl-threads", uniq(function (m) { return [m.thread_name, m.thread_id]; })),
  datalist("am-dl-addr", uniq(function (m) { return [m.from_p.address, m.to_p.address]; })));
var resetBtn = el("button", null, "Clear filters");
resetBtn.addEventListener("click", function () { Object.keys(F).forEach(function (k) { F[k] = ""; if (inputs[k]) inputs[k].value = ""; }); refresh(); });
var count = el("span", "am-count");
add(filters, resetBtn, count);
function setFilter(key, value) { F[key] = value; if (inputs[key]) inputs[key].value = value; refresh(); }

var tabs = el("div", "am-tabs"); tabs.setAttribute("role", "tablist");
var views = {}, tabBtns = {};
TABS.forEach(function (t) {
  var b = el("button", null, t[1]); b.setAttribute("role", "tab"); b.id = "am-tab-" + t[0];
  b.addEventListener("click", function () { show(t[0]); });
  tabs.appendChild(b); tabBtns[t[0]] = b;
  var v = el("section", "am-view"); v.id = "am-view-" + t[0]; v.hidden = true; views[t[0]] = v;
});
add(root, top, filters, tabs);
TABS.forEach(function (t) { root.appendChild(views[t[0]]); });
var drawer = el("aside", "am-drawer"); drawer.hidden = true; drawer.id = "am-drawer"; drawer.setAttribute("role", "dialog");
root.appendChild(drawer);
clear(app); app.appendChild(root);
document.addEventListener("keydown", function (ev) { if (ev.key === "Escape") drawer.hidden = true; });

function show(name) {
  if (!views[name]) name = "messages";
  prefs.tab = name; savePrefs();
  TABS.forEach(function (t) { views[t[0]].hidden = t[0] !== name; tabBtns[t[0]].setAttribute("aria-selected", String(t[0] === name)); });
  if (dirty[name] !== false) { RENDER[name](views[name]); dirty[name] = false; }
}
function refresh() {
  var f = compile();
  CUR = ALL.filter(function (m) { return matches(m, f); });
  count.textContent = CUR.length + " of " + ALL.length + " messages";
  TABS.forEach(function (t) { dirty[t[0]] = true; });
  show(prefs.tab);
}

// Message detail: an overlay over whichever view is open.
function openThread(tid) { selectedThread = tid; dirty.threads = true; drawer.hidden = true; show("threads"); }
function linkTo(text, fn) { var b = el("button", "am-link", text); b.addEventListener("click", fn); return b; }
function openDetail(id) {
  var m = BY_ID.get(id);
  if (!m) return;
  clear(drawer);
  var close = el("button", "am-close", "Close"); close.addEventListener("click", function () { drawer.hidden = true; });
  add(drawer, close, el("h2", null, m.subject || "(no subject)"));
  var dl = el("dl", "am-dl");
  function row(k, v) {
    if (v === null || v === undefined || v === "") return;
    dl.appendChild(el("dt", null, k));
    var dd = el("dd");
    if (typeof v === "object") dd.appendChild(v); else dd.textContent = String(v);
    dl.appendChild(dd);
  }
  row("ID", m.id);
  row("Thread", linkTo((m.thread_name || threadKey(m)) + " (" + threadKey(m) + ")", function () { openThread(threadKey(m)); }));
  row("From", m.from); row("To", m.to);
  row("Sent", fmtTime(m.sent_ms));
  if (m.arrived_ms !== m.sent_ms) row("Arrived", fmtTime(m.arrived_ms));
  if (m.picked_up_ms !== null) row("Picked up", fmtTime(m.picked_up_ms) + (m.picked_up_by ? " by " + m.picked_up_by : "") + " (+" + fmtDur(m.latency.pickup_s) + ")");
  if (m.replied_ms !== null) row("Replied", fmtTime(m.replied_ms) + " (+" + fmtDur(m.latency.reply_s) + ")");
  if (m.archived_ms !== null) row("Archived", fmtTime(m.archived_ms));
  row("State", m.state); row("Status", m.status); row("Reason", m.reason); row("Via", m.via); row("Priority", m.priority);
  if (m.in_reply_to) row("In reply to", BY_ID.has(m.in_reply_to) ? linkTo(m.in_reply_to, function () { openDetail(m.in_reply_to); }) : m.in_reply_to);
  if (m.reply_ids && m.reply_ids.length) {
    var span = el("span");
    m.reply_ids.forEach(function (r, i) {
      if (i) span.appendChild(document.createTextNode(", "));
      span.appendChild(BY_ID.has(r) ? linkTo(r, function () { openDetail(r); }) : el("span", null, r));
    });
    row("Replies", span);
  }
  drawer.appendChild(dl);
  if (!D.bodies) drawer.appendChild(el("p", "am-muted", "Body not in this file."));
  else if (m.body === null || m.body === undefined) drawer.appendChild(el("p", "am-muted", "No body recorded."));
  else {
    drawer.appendChild(el("pre", "am-body", m.body));
    if (m.body_truncated) drawer.appendChild(el("p", "am-cap", "First " + m.body.length + " of " + m.body_truncated + " characters."));
  }
  drawer.appendChild(el("h3", null, "Events"));
  drawer.appendChild(eventTable((m.events || []).map(function (e) { return Object.assign({ message_id: m.id }, e); }), false));
  drawer.hidden = false;
  drawer.scrollTop = 0;
}

function eventTable(events, withMessage) {
  var wrap = el("div", "am-tablewrap"), t = el("table"), head = el("tr");
  ["Time", "+", "Event"].concat(withMessage ? ["Message"] : []).concat(["Move", "Status", "Detail"]).forEach(function (h) { head.appendChild(el("th", null, h)); });
  add(t, add(el("thead"), head));
  var body = el("tbody"), prev = null;
  events.forEach(function (e) {
    var tr = el("tr");
    var delta = prev !== null && e.ts_ms !== null ? "+" + fmtDur((e.ts_ms - prev) / 1000) : "";
    if (e.ts_ms !== null) prev = e.ts_ms;
    add(tr, el("td", "am-time", fmtClock(e.ts_ms)), el("td", "am-num am-muted", delta), el("td", null, e.event + (e.witnessed ? "" : " *")));
    if (withMessage) {
      var td = el("td", "am-addr");
      td.appendChild(linkTo(trunc((BY_ID.get(e.message_id) || {}).subject || e.message_id, 40), function () { openDetail(e.message_id); }));
      tr.appendChild(td);
    }
    var move = (e.state_from || e.state_to) ? (e.state_from || "") + " → " + (e.state_to || "") : "";
    var bits = [], x = e.extra || {};
    if (x.picked_up_by) bits.push("by " + x.picked_up_by);
    if (e.actor) bits.push(e.actor);
    if (e.via) bits.push("via " + e.via);
    if (x.reason) bits.push(x.reason);
    if (x.result) bits.push(x.result);
    add(tr, el("td", "am-muted", move), el("td", "am-status am-st-" + (e.status || ""), e.status || ""), el("td", "am-muted", bits.join(" · ")));
    if (!e.witnessed) tr.title = "* Reconstructed from the message's header stamps.";
    body.appendChild(tr);
  });
  t.appendChild(body);
  wrap.appendChild(t);
  return wrap;
}

function emptyNote(v) { v.appendChild(el("p", "am-empty", "No messages match these filters.")); }

function renderMessages(v) {
  clear(v);
  if (!CUR.length) return emptyNote(v);
  var wrap = el("div", "am-tablewrap"), t = el("table"), head = el("tr");
  [["Sent", ""], ["From", ""], ["To", ""], ["Subject", ""], ["Status", ""], ["Pick-up", "am-num"], ["Reply", "am-num"]].forEach(function (h) { head.appendChild(el("th", h[1], h[0])); });
  head.children[5].title = "Arrival to pick-up";
  head.children[6].title = "Arrival to the first reply";
  add(t, add(el("thead"), head));
  var body = el("tbody", "am-rows");
  CUR.slice(-MAX_ROWS).reverse().forEach(function (m) {
    var tr = el("tr");
    var fa = el("td", "am-addr", m.from_p.address || m.from); fa.title = m.from || "";
    var ta = el("td", "am-addr", m.to_p.address || m.to); ta.title = m.to || "";
    add(tr, el("td", "am-time", fmtTime(m.sent_ms)), fa, ta, el("td", null, m.subject || "(no subject)"),
      el("td", "am-status am-st-" + (m.status || ""), m.status || m.state || ""),
      el("td", "am-num", fmtDur(m.latency.pickup_s)), el("td", "am-num", fmtDur(m.latency.reply_s)));
    tr.dataset.id = m.id;
    tr.addEventListener("click", function () { openDetail(m.id); });
    body.appendChild(tr);
  });
  t.appendChild(body);
  if (CUR.length > MAX_ROWS) v.appendChild(el("p", "am-cap", "Latest " + MAX_ROWS + " of " + CUR.length));
  wrap.appendChild(t);
  v.appendChild(wrap);
}

function threadsOf(msgs) {
  var map = new Map();
  function stretch(t, ms) { if (ms === null || ms === undefined) return; if (t.first === null || ms < t.first) t.first = ms; if (t.last === null || ms > t.last) t.last = ms; }
  msgs.forEach(function (m) {
    var k = threadKey(m), t = map.get(k);
    if (!t) { t = { id: k, name: null, msgs: [], first: null, last: null }; map.set(k, t); }
    t.msgs.push(m);
    if (!t.name && m.thread_name) t.name = m.thread_name;
    stretch(t, m.sent_ms);
    (m.events || []).forEach(function (e) { stretch(t, e.ts_ms); });
  });
  return Array.from(map.values()).sort(function (a, b) { return (b.last || 0) - (a.last || 0) || cmp(a.id, b.id); });
}

function renderThreads(v) {
  clear(v);
  if (!CUR.length) return emptyNote(v);
  var threads = threadsOf(CUR);
  if (!selectedThread || !threads.some(function (t) { return t.id === selectedThread; })) selectedThread = threads[0].id;
  var split = el("div", "am-split"), list = el("div", "am-tlist"), pane = el("div", "am-trace");
  pane.id = "am-trace";
  threads.slice(0, 2000).forEach(function (t) {
    var b = el("button");
    b.setAttribute("aria-current", String(t.id === selectedThread));
    add(b, el("span", "am-tname", t.name || t.id),
      el("span", "am-tsub", t.msgs.length + " msg · " + fmtTime(t.last) + " · " + fmtDur(t.first !== null ? (t.last - t.first) / 1000 : null)));
    b.title = t.id;
    b.addEventListener("click", function () { selectedThread = t.id; renderThreads(v); });
    list.appendChild(b);
  });
  add(split, list, pane);
  v.appendChild(split);
  renderTrace(pane, threads.filter(function (t) { return t.id === selectedThread; })[0]);
}

function renderTrace(pane, th) {
  var msgs = th.msgs.slice().sort(function (a, b) { return (a.sent_ms || 0) - (b.sent_ms || 0) || cmp(a.id, b.id); });
  var parts = [];
  msgs.forEach(function (m) { [m.from_p.address || m.from, m.to_p.address || m.to].forEach(function (a) { if (a && parts.indexOf(a) < 0) parts.push(a); }); });
  pane.appendChild(el("h3", null, (th.name || th.id) + "  (" + th.id + ")"));
  pane.appendChild(el("div", "am-meta", msgs.length + " message(s) · " + parts.length + " participant(s) · " + fmtTime(th.first) +
    " → " + fmtTime(th.last) + " · span " + fmtDur(th.first !== null ? (th.last - th.first) / 1000 : null)));
  // Sequence diagram: one lifeline per participant, one arrow per message in send order.
  var colW = 190, rowH = 46, x0 = 100, y0 = 52;
  var W = Math.max(560, x0 + (parts.length - 1) * colW + 160), H = y0 + msgs.length * rowH + 16;
  var svg = sv("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Sequence of messages in this thread" });
  var defs = sv("defs"), mk = sv("marker", { id: "am-arrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" });
  mk.appendChild(sv("path", { d: "M0,0L10,5L0,10z", "class": "am-arrowhead" }));
  defs.appendChild(mk); svg.appendChild(defs);
  function cx(a) { return x0 + parts.indexOf(a) * colW; }
  parts.forEach(function (a) {
    var x = cx(a);
    svg.appendChild(sv("line", { x1: x, y1: 30, x2: x, y2: H - 8, "class": "am-life" }));
    svg.appendChild(tip(sv("text", { x: x, y: 18, "text-anchor": "middle" }, trunc(a, 26)), a));
  });
  msgs.forEach(function (m, i) {
    var a = m.from_p.address || m.from, b = m.to_p.address || m.to, y = y0 + i * rowH + 18;
    var g = sv("g", { "class": "am-msg" }), xa = cx(a), xb = cx(b), self = xa === xb;
    if (self) g.appendChild(sv("path", { d: "M" + xa + "," + (y - 6) + " h40 v14 h-36", "class": "am-msgline", "marker-end": "url(#am-arrow)" }));
    else g.appendChild(sv("line", { x1: xa, y1: y, x2: xb + (xb > xa ? -4 : 4), y2: y, "class": "am-msgline", "marker-end": "url(#am-arrow)" }));
    var mid = self ? xa + 46 : (xa + xb) / 2, anchor = self ? "start" : "middle";
    g.appendChild(sv("text", { x: mid, y: y - 8, "text-anchor": anchor }, trunc(m.subject || "(no subject)", 34)));
    var lat = m.latency.reply_s !== null ? " · replied +" + fmtDur(m.latency.reply_s) : (m.status ? " · " + m.status : "");
    g.appendChild(sv("text", { x: mid, y: y + 16, "text-anchor": anchor, "class": "am-t2" }, fmtClock(m.sent_ms) + lat));
    g.appendChild(sv("rect", { x: Math.min(xa, xb) - 4, y: y - 22, width: Math.max(Math.abs(xb - xa), 60) + 8, height: 44, fill: "transparent" }));
    tip(g, (m.from || "") + " → " + (m.to || "") + "\n" + (m.subject || "") + "\n" + fmtTime(m.sent_ms));
    g.addEventListener("click", function () { openDetail(m.id); });
    svg.appendChild(g);
  });
  add(pane, add(el("div", "am-svgwrap"), svg));
  var events = [];
  msgs.forEach(function (m) { (m.events || []).forEach(function (e) { events.push(Object.assign({ message_id: m.id }, e)); }); });
  events.sort(function (a, b) { return (a.ts_ms || 0) - (b.ts_ms || 0) || (a.seq || 0) - (b.seq || 0) || rank(a) - rank(b); });
  pane.appendChild(eventTable(events, true));
}

function toward(from, to, by) {
  var vx = to.x - from.x, vy = to.y - from.y, l = Math.sqrt(vx * vx + vy * vy) || 1;
  return { x: from.x + vx / l * by, y: from.y + vy / l * by };
}
function renderGraph(v) {
  clear(v);
  var bar = el("div", "am-group"), sel = el("select");
  sel.setAttribute("aria-label", "Group by");
  [["address", "by address"], ["harness", "by harness"], ["ui", "by UI"], ["node", "by node"]].forEach(function (o) { var op = el("option", null, o[1]); op.value = o[0]; sel.appendChild(op); });
  sel.value = prefs.by;
  sel.addEventListener("change", function () { prefs.by = sel.value; savePrefs(); renderGraph(v); });
  bar.appendChild(sel);
  v.appendChild(bar);
  if (!CUR.length) return emptyNote(v);
  var by = prefs.by, G = computeGraph(CUR, by);
  var colorByHarness = by === "address" || by === "harness";
  var hcount = {};
  G.nodes.forEach(function (n) { Object.keys(n.harness).forEach(function (h) { hcount[h] = (hcount[h] || 0) + n.harness[h]; }); });
  // Three hues at most (the palette's all-pairs limit); the rest share a neutral.
  var topH = ranked(hcount).map(function (x) { return x[0]; }).filter(function (h) { return h !== UNKNOWN; }).slice(0, 3);
  function slot(n) {
    if (!colorByHarness) return 1;
    var i = topH.indexOf(ranked(n.harness)[0][0]);
    return i < 0 ? 0 : i + 1;
  }
  var W = 920, H = Math.max(420, Math.min(760, 240 + G.nodes.length * 18)), cxm = W / 2, cym = H / 2, R = Math.min(W, H) / 2 - 80;
  var maxT = Math.max.apply(null, G.nodes.map(function (n) { return n.sent + n.received; }));
  var maxE = Math.max.apply(null, G.edges.map(function (e) { return e.count; }));
  var pos = new Map(), single = G.nodes.length === 1;
  G.nodes.forEach(function (n, i) {
    var ang = single ? 0 : -Math.PI / 2 + 2 * Math.PI * i / G.nodes.length, r = single ? 0 : R;
    pos.set(n.id, { x: cxm + r * Math.cos(ang), y: cym + r * Math.sin(ang), a: ang, r: 6 + 14 * Math.sqrt((n.sent + n.received) / maxT) });
  });
  var svg = sv("svg", { width: "100%", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Who sent to whom" });
  svg.id = "am-graph";
  var defs = sv("defs"), mk = sv("marker", { id: "am-garrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 9, markerHeight: 9, orient: "auto-start-reverse", markerUnits: "userSpaceOnUse" });
  mk.appendChild(sv("path", { d: "M0,0L10,5L0,10z", "class": "am-garrowhead" }));
  defs.appendChild(mk); svg.appendChild(defs);
  var edgeEls = [];
  G.edges.forEach(function (e) {
    var p = pos.get(e.from), q = pos.get(e.to), w = maxE > 1 ? 1.2 + 4 * Math.log(e.count) / Math.log(maxE) : 1.6, path, lx, ly;
    if (e.from === e.to) {
      var ox = Math.cos(p.a) * (p.r + 22), oy = Math.sin(p.a) * (p.r + 22);
      if (single) { ox = 0; oy = -(p.r + 22); }
      lx = p.x + ox; ly = p.y + oy - 18;
      path = sv("circle", { cx: (p.x + ox * 0.7).toFixed(1), cy: (p.y + oy * 0.7).toFixed(1), r: 14, "class": "am-edge" });
    } else {
      var dx = q.x - p.x, dy = q.y - p.y;
      var c = { x: (p.x + q.x) / 2 - dy * 0.16, y: (p.y + q.y) / 2 + dx * 0.16 };
      var s = toward(p, c, p.r + 2), t = toward(q, c, q.r + 3);
      path = sv("path", { d: "M" + s.x.toFixed(1) + "," + s.y.toFixed(1) + " Q" + c.x.toFixed(1) + "," + c.y.toFixed(1) + " " + t.x.toFixed(1) + "," + t.y.toFixed(1), "class": "am-edge", "marker-end": "url(#am-garrow)" });
      lx = 0.25 * s.x + 0.5 * c.x + 0.25 * t.x; ly = 0.25 * s.y + 0.5 * c.y + 0.25 * t.y;
    }
    path.setAttribute("stroke-width", w.toFixed(2));
    tip(path, e.from + " → " + e.to + ": " + e.count + " message(s)" + (e.median_reply_s !== null ? "\nmedian reply " + fmtDur(e.median_reply_s) : ""));
    svg.appendChild(path);
    svg.appendChild(sv("text", { x: lx.toFixed(1), y: (ly + 4).toFixed(1), "text-anchor": "middle", "class": "am-t2" }, e.count));
    edgeEls.push({ e: e, el: path });
  });
  G.nodes.forEach(function (n) {
    var p = pos.get(n.id), g = sv("g");
    var c = sv("circle", { cx: p.x.toFixed(1), cy: p.y.toFixed(1), r: p.r.toFixed(1), "class": "am-node am-c" + slot(n) });
    tip(c, n.id + "\nsent " + n.sent + ", received " + n.received + "\nClick to filter to it.");
    var right = Math.cos(p.a) >= -0.01;
    var tx = single ? p.x + p.r + 8 : p.x + Math.cos(p.a) * (p.r + 8), ty = single ? p.y + 4 : p.y + Math.sin(p.a) * (p.r + 8) + 4;
    add(g, c, sv("text", { x: tx.toFixed(1), y: ty.toFixed(1), "text-anchor": single || right ? "start" : "end" }, trunc(n.id, 30)));
    g.addEventListener("mouseenter", function () { edgeEls.forEach(function (x) { var on = x.e.from === n.id || x.e.to === n.id; x.el.classList.toggle("am-on", on); x.el.classList.toggle("am-off", !on); }); });
    g.addEventListener("mouseleave", function () { edgeEls.forEach(function (x) { x.el.classList.remove("am-on"); x.el.classList.remove("am-off"); }); });
    g.addEventListener("click", function () {
      if (n.id === UNKNOWN) return;
      setFilter(by === "address" ? "address" : by, n.id);
    });
    svg.appendChild(g);
  });
  add(v, add(el("div", "am-svgwrap"), svg));
  if (colorByHarness) {
    var lg = el("div", "am-legend");
    topH.forEach(function (h, i) { lg.appendChild(add(el("span"), el("span", "am-sw am-sw" + (i + 1)), document.createTextNode(h))); });
    if (Object.keys(hcount).length > topH.length) lg.appendChild(add(el("span"), el("span", "am-sw am-sw0"), document.createTextNode("other")));
    v.appendChild(lg);
  }
  var wrap = el("div", "am-tablewrap"), t = el("table"), head = el("tr");
  [["From", ""], ["To", ""], ["Messages", "am-num"], ["Replied", "am-num"], ["Median reply", "am-num"]].forEach(function (h) { head.appendChild(el("th", h[1], h[0])); });
  add(t, add(el("thead"), head));
  var body = el("tbody");
  G.edges.forEach(function (e) {
    body.appendChild(add(el("tr"), el("td", "am-addr", e.from), el("td", "am-addr", e.to), el("td", "am-num", e.count), el("td", "am-num", e.replied), el("td", "am-num", fmtDur(e.median_reply_s))));
  });
  t.appendChild(body);
  wrap.appendChild(t);
  v.appendChild(wrap);
}

function barCard(title, rows, onPick) {
  var card = add(el("div", "am-card"), el("h3", null, title));
  if (!rows.length) { card.appendChild(el("p", "am-muted", "none")); return card; }
  var max = rows[0][1];
  rows.slice(0, 12).forEach(function (r) {
    var line = el("div", "am-bar"), lab = el("span", "am-lab", r[0]), track = el("div", "am-track"), fill = el("div", "am-fill");
    lab.title = r[0];
    fill.style.width = (100 * r[1] / max).toFixed(1) + "%";
    track.appendChild(fill);
    add(line, lab, track, el("span", "am-num", r[1]));
    if (onPick && r[0] !== UNKNOWN) {
      line.classList.add("am-pick");
      line.title = r[0] + "\nClick to filter to it.";
      line.addEventListener("click", function () { onPick(r[0]); });
    }
    card.appendChild(line);
  });
  if (rows.length > 12) card.appendChild(el("p", "am-cap", "+" + (rows.length - 12) + " more"));
  return card;
}

var BUCKETS = [[1, "<1 s"], [10, "1–10 s"], [60, "10 s–1 min"], [600, "1–10 min"], [3600, "10 min–1 h"], [86400, "1 h–1 d"], [Infinity, "≥1 d"]];
function histogram(values, title, hint) {
  var card = add(el("div", "am-card"), el("h3", null, title));
  card.title = hint;
  if (!values.length) { card.appendChild(el("p", "am-muted", "none")); return card; }
  var counts = BUCKETS.map(function () { return 0; });
  values.forEach(function (x) { for (var i = 0; i < BUCKETS.length; i++) if (x < BUCKETS[i][0]) { counts[i]++; break; } });
  var W = 330, H = 150, pb = 30, pt = 14, bw = (W - 20) / BUCKETS.length, max = Math.max.apply(null, counts);
  var svg = sv("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": title, "class": "am-fit" });
  svg.appendChild(sv("line", { x1: 10, y1: H - pb, x2: W - 10, y2: H - pb, "class": "am-axis" }));
  counts.forEach(function (c, i) {
    var h = max ? (H - pb - pt) * c / max : 0, x = 10 + i * bw + 3, cxb = (x + (bw - 6) / 2).toFixed(1);
    if (c) {
      svg.appendChild(tip(sv("rect", { x: x.toFixed(1), y: (H - pb - h).toFixed(1), width: (bw - 6).toFixed(1), height: h.toFixed(1), rx: 3, "class": "am-barcol" }), BUCKETS[i][1] + ": " + c));
      svg.appendChild(sv("text", { x: cxb, y: (H - pb - h - 3).toFixed(1), "text-anchor": "middle", "class": "am-t2" }, c));
    }
    svg.appendChild(sv("text", { x: cxb, y: H - pb + 14, "text-anchor": "middle", "class": "am-t2" }, BUCKETS[i][1]));
  });
  card.appendChild(svg);
  return card;
}

function renderStats(v) {
  clear(v);
  if (!CUR.length) return emptyNote(v);
  var S = computeStats(CUR);
  var tiles = el("div", "am-tiles");
  tiles.id = "am-tiles";
  function tile(value, label, hint) { var t = add(el("div", "am-tile"), el("b", null, value), el("span", null, label)); if (hint) t.title = hint; tiles.appendChild(t); }
  tile(S.messages, "messages"); tile(S.threads, "threads"); tile(S.replied, "replied", "Messages with at least one reply");
  tile(fmtDur(S.latency.reply_s.median), "median reply", "Arrival to the first reply, over " + S.latency.reply_s.count + " replied message(s)");
  tile(fmtDur(S.latency.reply_s.p90), "p90 reply", "90th percentile of arrival to first reply, interpolated between ranks");
  tile(fmtDur(S.latency.pickup_s.median), "median pick-up", "Arrival to pick-up, over " + S.latency.pickup_s.count + " message(s)");
  tile(S.undeliverable, "undeliverable"); tile(S.retracted, "retracted"); tile(S.rejected, "rejected");
  v.appendChild(tiles);
  var grid = el("div", "am-grid");
  add(grid,
    histogram(S.latency.reply_s.values, "Reply latency", "Arrival to the first reply"),
    histogram(S.latency.pickup_s.values, "Pick-up latency", "Arrival to pick-up"),
    barCard("By sender", S.by_sender, function (k) { setFilter("address", k); }),
    barCard("By recipient", S.by_recipient, function (k) { setFilter("address", k); }),
    barCard("By harness", S.by_harness, function (k) { setFilter("harness", k); }),
    barCard("By UI", S.by_ui, function (k) { setFilter("ui", k); }),
    barCard("By node", S.by_node, function (k) { setFilter("node", k); }),
    barCard("By via", S.by_via, function (k) { setFilter("via", k); }),
    barCard("By status", S.by_status),
    barCard("By state", S.by_state),
    barCard("Events", S.events));
  v.appendChild(grid);
}

function renderTimeline(v) {
  clear(v);
  if (!CUR.length) return emptyNote(v);
  var counts = {};
  CUR.forEach(function (m) { if (m.day) counts[m.day] = (counts[m.day] || 0) + 1; });
  var days = Object.keys(counts).sort(), all = [];
  if (days.length) {
    var d = new Date(days[0] + "T12:00:00"), end = new Date(days[days.length - 1] + "T12:00:00");
    while (d <= end && all.length < 1500) {
      var k = d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
      all.push([k, counts[k] || 0]);
      d.setDate(d.getDate() + 1);
    }
  }
  // Bars keep a fixed width (at most 36 px), so a few days draw a short chart rather than giant bars.
  var n = Math.max(all.length, 1), bw = Math.max(3, Math.min(36, 1500 / n));
  var W = Math.max(320, Math.round(n * bw + 60)), H = 200, pb = 30, pt = 16;
  var max = Math.max.apply(null, all.map(function (x) { return x[1]; }).concat([1]));
  var card = add(el("div", "am-card"), el("h3", null, "Messages per day"));
  var svg = sv("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Messages per day", "class": "am-fit" });
  svg.appendChild(sv("line", { x1: 40, y1: H - pb, x2: W - 10, y2: H - pb, "class": "am-axis" }));
  svg.appendChild(sv("text", { x: 34, y: pt + 4, "text-anchor": "end", "class": "am-t2" }, max));
  var every = Math.max(1, Math.ceil(34 / bw));
  all.forEach(function (x, i) {
    var h = (H - pb - pt) * x[1] / max, gap = Math.min(4, bw * 0.3), bx = 40 + i * bw + gap / 2;
    if (x[1]) {
      var r = tip(sv("rect", { x: bx.toFixed(1), y: (H - pb - h).toFixed(1), width: Math.max(1, bw - gap).toFixed(1), height: h.toFixed(1), rx: Math.min(3, bw / 4).toFixed(1), "class": "am-barcol am-pick" }),
        x[0] + ": " + x[1] + " message(s)\nClick to filter to this day.");
      r.addEventListener("click", function () {
        F.since = x[0] + "T00:00"; F.until = x[0] + "T23:59";
        inputs.since.value = F.since; inputs.until.value = F.until;
        refresh();
      });
      svg.appendChild(r);
    }
    if (i % every === 0) svg.appendChild(sv("text", { x: (40 + i * bw + bw / 2).toFixed(1), y: H - pb + 14, "text-anchor": "middle", "class": "am-t2" }, x[0].slice(5)));
  });
  card.appendChild(svg);
  v.appendChild(card);

  // One lane per sender; each dot is a message.
  var dots = CUR.filter(function (m) { return m.sent_ms !== null; }).slice(-MAX_DOTS);
  if (!dots.length) return;
  var senders = ranked(dots.reduce(function (acc, m) { var k = m.from_p.address || UNKNOWN; acc[k] = (acc[k] || 0) + 1; return acc; }, {})).map(function (x) { return x[0]; });
  var lanes = senders.slice(0, 12);
  if (senders.length > 12) lanes.push("other senders");
  var t0 = dots[0].sent_ms, t1 = dots[dots.length - 1].sent_ms, span = Math.max(t1 - t0, 1);
  var LW = 980, lh = 26, lx = 190, LH = 30 + lanes.length * lh;
  var card2 = add(el("div", "am-card"), el("h3", null, "Messages by sender over time"));
  card2.style.marginTop = "14px";
  var s2 = sv("svg", { width: "100%", viewBox: "0 0 " + LW + " " + LH, role: "img", "aria-label": "Messages by sender over time" });
  lanes.forEach(function (name, i) {
    var y = 20 + i * lh + lh / 2;
    s2.appendChild(sv("line", { x1: lx, y1: y, x2: LW - 10, y2: y, "class": "am-axis" }));
    s2.appendChild(tip(sv("text", { x: lx - 8, y: y + 4, "text-anchor": "end" }, trunc(name, 26)), name));
  });
  s2.appendChild(sv("text", { x: lx, y: 12, "class": "am-t2" }, fmtTime(t0)));
  s2.appendChild(sv("text", { x: LW - 10, y: 12, "text-anchor": "end", "class": "am-t2" }, fmtTime(t1)));
  dots.forEach(function (m) {
    var li = lanes.indexOf(m.from_p.address || UNKNOWN);
    if (li < 0) li = lanes.length - 1;
    var x = t1 === t0 ? (lx + LW - 10) / 2 : lx + (LW - 10 - lx) * (m.sent_ms - t0) / span, y = 20 + li * lh + lh / 2;
    var c = tip(sv("circle", { cx: x.toFixed(1), cy: y.toFixed(1), r: 4.5, "class": "am-dot" }), fmtTime(m.sent_ms) + "\n" + (m.from || "") + " → " + (m.to || "") + "\n" + (m.subject || ""));
    c.addEventListener("click", function () { openDetail(m.id); });
    s2.appendChild(c);
  });
  card2.appendChild(s2);
  if (CUR.length > dots.length) card2.appendChild(el("p", "am-cap", "Latest " + dots.length + " of " + CUR.length));
  v.appendChild(card2);
}

var RENDER = { messages: renderMessages, threads: renderThreads, graph: renderGraph, stats: renderStats, timeline: renderTimeline };
refresh();
})();
"""
