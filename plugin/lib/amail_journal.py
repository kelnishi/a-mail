#!/usr/bin/env python3
"""The a-mail journal: an append-only, hash-chained record of every bus event (docs/JOURNAL.md).

Standard library only (Python 3.9+). `bin/amail` writes records through `append`; `verify`,
`verify_archive`, `list_records` and `export` read them. The read side needs nothing from
`bin/amail`, so an exported archive can be checked on a machine without a-mail installed:

    python3 amail_journal.py verify-archive journal-export.zip
"""

from __future__ import annotations

import datetime
import hashlib
import io
import json
import os
import re
import secrets
import sys
import zipfile
from pathlib import Path
from typing import Any, Callable, ContextManager, Dict, Iterator, List, Optional, Tuple

EXPORT_FORMAT = "a-mail-journal-export"
EXPORT_FORMAT_VERSION = 1
MONTH_FILE_RE = re.compile(r"^(\d{4})-(\d{2})\.jsonl\Z")
SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
MAX_REPORTED_ERRORS = 50

# Every record carries every field (null when the event has no value for it), so readers never
# guess which keys an event kind writes.
RECORD_FIELDS = (
    "seq",
    "ts",
    "ts_ms",
    "event",
    "message_id",
    "thread_id",
    "from",
    "to",
    "subject",
    "via",
    "state_from",
    "state_to",
    "status",
    "object",
    "actor",
    "node",
    "witnessed",
    "extra",
    "prev",
    "hash",
)

# Frontmatter keys whose values never enter the journal. A request spooled for another node
# carries its spend code until the minter's `receive` binds it.
SECRET_HEADERS = ("spend_code",)


class JournalError(Exception):
    pass


# --- Encoding --------------------------------------------------------------------------------


def canonical(obj: Any) -> str:
    """The one serialisation a record is hashed and stored in."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def record_hash(rec: Dict[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "hash"}
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def strip_secret_headers(text: str) -> str:
    """Drop the frontmatter lines that set a secret header, leaving the rest byte for byte."""
    lines = text.split("\n")
    if not lines or lines[0].lstrip("﻿").strip() != "---":
        return text
    for end in range(1, len(lines)):
        if lines[end].strip() == "---":
            break
    else:
        return text
    head = [ln for ln in lines[1:end] if not any(ln.lstrip().startswith(k + ":") for k in SECRET_HEADERS)]
    return "\n".join([lines[0], *head, *lines[end:]])


def iso_ms(dt: datetime.datetime) -> str:
    return dt.isoformat(timespec="milliseconds")


def parse_iso_ms(raw: str) -> int:
    """Epoch milliseconds for an ISO-8601 date or time; a time without a zone is local."""
    text = str(raw or "").strip()
    if not text:
        raise JournalError("Empty time.")
    try:
        dt = datetime.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except ValueError as exc:
        raise JournalError(f"Not an ISO-8601 time: {raw!r} (e.g. 2026-12-05 or 2026-12-05T14:30).") from exc
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return int(dt.timestamp() * 1000)


# --- Files -----------------------------------------------------------------------------------


def ensure_dir(path: Path) -> None:
    """Create a private directory (0700), and its private parents inside the journal."""
    if path.is_dir():
        return
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def _atomic_write(target: Path, data: bytes) -> None:
    tmp = target.parent / f".tmp.{target.name}.{os.getpid()}.{secrets.token_hex(3)}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(str(tmp), flags, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def month_files(jdir: Path) -> List[Path]:
    if not jdir.is_dir():
        return []
    return sorted(p for p in jdir.iterdir() if p.is_file() and MONTH_FILE_RE.match(p.name))


def object_path(jdir: Path, sha: str) -> Path:
    return jdir / "objects" / sha[:2] / sha


def store_object(jdir: Path, text: str) -> str:
    """Store a message file's text once, named by its SHA-256, and return the name."""
    data = text.encode("utf-8")
    sha = sha256_hex(data)
    target = object_path(jdir, sha)
    if target.is_file():
        return sha
    ensure_dir(target.parent.parent)
    ensure_dir(target.parent)
    _atomic_write(target, data)
    return sha


def _last_line(path: Path) -> Tuple[Optional[bytes], bool]:
    """The file's last non-empty line, and whether the file ends with a newline."""
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        if size == 0:
            return None, True
        pos, data = size, b""
        while pos > 0:
            step = min(8192, pos)
            pos -= step
            fh.seek(pos)
            data = fh.read(step) + data
            body = data.rstrip(b"\n")
            idx = body.rfind(b"\n")
            if idx != -1:
                return body[idx + 1 :], data.endswith(b"\n")
        body = data.rstrip(b"\n")
        return (body or None), data.endswith(b"\n")


def read_head(jdir: Path) -> Optional[Dict[str, Any]]:
    try:
        loaded = json.loads((jdir / "HEAD").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _chain_tail(jdir: Path, files: List[Path]) -> Tuple[int, str, Optional[Path], bool]:
    """(seq, hash) of the last record, the file it is in, and whether that file needs a newline
    before the next record (its last write was cut short)."""
    for path in reversed(files):
        line, terminated = _last_line(path)
        if line is None:
            continue
        try:
            rec = json.loads(line.decode("utf-8"))
            return int(rec["seq"]), str(rec["hash"]), path, not terminated
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            head = read_head(jdir)
            if head and isinstance(head.get("seq"), int) and isinstance(head.get("hash"), str):
                return head["seq"], head["hash"], path, not terminated
            raise JournalError(f"The last line of {path} is not a journal record and HEAD is unreadable.")
    return 0, "", None, False


# --- Writing ---------------------------------------------------------------------------------


def append(
    jdir: Path,
    fields: Dict[str, Any],
    *,
    text: Optional[str] = None,
    lock: Callable[[Path], ContextManager[Any]],
    now: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    """Append one record. `fields` holds the event's values; seq, ts, object, prev and hash are
    set here. `lock(path)` serialises appends across processes on a lock beside HEAD."""
    ensure_dir(jdir)
    sha: Optional[str] = None
    if text is not None:
        # Written before the record, so a record never names an object that is not there.
        sha = store_object(jdir, strip_secret_headers(text))
    with lock(jdir / "HEAD"):
        files = month_files(jdir)
        seq, prev, tail_file, needs_newline = _chain_tail(jdir, files)
        stamp = (now or datetime.datetime.now()).astimezone()
        target = jdir / f"{stamp.strftime('%Y-%m')}.jsonl"
        # The chain runs through the month files in name order, so a clock set back never writes
        # into a month before the newest file.
        if files and files[-1].name > target.name:
            target = files[-1]
        rec: Dict[str, Any] = {k: None for k in RECORD_FIELDS}
        rec.update({k: v for k, v in fields.items() if k in RECORD_FIELDS})
        rec["extra"] = {k: v for k, v in (fields.get("extra") or {}).items() if v is not None}
        rec["seq"] = seq + 1
        rec["ts"] = iso_ms(stamp)
        rec["ts_ms"] = int(stamp.timestamp() * 1000)
        rec["object"] = sha
        rec["witnessed"] = bool(fields.get("witnessed", True))
        rec["prev"] = prev
        rec.pop("hash", None)
        rec["hash"] = record_hash(rec)
        data = canonical(rec).encode("utf-8") + b"\n"
        if needs_newline and tail_file == target:
            data = b"\n" + data
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
        fd = os.open(str(target), flags, 0o600)
        try:
            size = os.fstat(fd).st_size
            try:
                written = os.write(fd, data)
                if written != len(data):
                    raise OSError(f"short write to {target} ({written} of {len(data)} bytes)")
                os.fsync(fd)
            except BaseException:
                # A record is all or nothing: cut a partial line back off.
                try:
                    os.ftruncate(fd, size)
                except OSError:
                    pass
                raise
        finally:
            os.close(fd)
        head = {"seq": rec["seq"], "hash": rec["hash"], "file": target.name}
        try:
            _atomic_write(jdir / "HEAD", (json.dumps(head) + "\n").encode("utf-8"))
        except OSError:
            pass  # HEAD is a cache; the next append reads the chain's tail from the file.
    return rec


def log_gap(log_path: Path, event: str, message_id: Optional[str], error: str) -> None:
    """Record a journal write that failed, so status and verify can report the gap."""
    entry = {
        "ts": iso_ms(datetime.datetime.now().astimezone()),
        "event": event,
        "message_id": message_id,
        "error": error,
    }
    log_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
    fd = os.open(str(log_path), flags, 0o600)
    try:
        os.write(fd, (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def read_gaps(log_path: Path) -> List[Dict[str, Any]]:
    try:
        raw = log_path.read_text(encoding="utf-8")
    except OSError:
        return []
    out: List[Dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            entry = {"error": line}
        out.append(entry if isinstance(entry, dict) else {"error": line})
    return out


# --- Reading ---------------------------------------------------------------------------------


def iter_records(jdir: Path) -> Iterator[Dict[str, Any]]:
    """Records in chain order; a line that is not a record is skipped."""
    for path in month_files(jdir):
        with open(path, "rb") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    rec = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    continue
                if isinstance(rec, dict):
                    yield rec


def matches(rec: Dict[str, Any], filters: Dict[str, Any]) -> bool:
    if filters.get("message") and rec.get("message_id") != filters["message"]:
        return False
    if filters.get("thread") and rec.get("thread_id") != filters["thread"]:
        return False
    if filters.get("event") and rec.get("event") != filters["event"]:
        return False
    ts = rec.get("ts_ms")
    if filters.get("since_ms") is not None and (not isinstance(ts, int) or ts < filters["since_ms"]):
        return False
    if filters.get("until_ms") is not None and (not isinstance(ts, int) or ts > filters["until_ms"]):
        return False
    return True


def list_records(jdir: Path, filters: Dict[str, Any], limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """Matching records, oldest first; with limit, the most recent `limit` of them."""
    found = [rec for rec in iter_records(jdir) if matches(rec, filters)]
    if limit is not None and limit >= 0:
        found = found[-limit:] if limit else []
    return found


def dir_size(path: Path) -> int:
    total = 0
    if not path.is_dir():
        return 0
    for root, _, names in os.walk(path):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def status(jdir: Path) -> Dict[str, Any]:
    count = 0
    last: Optional[Dict[str, Any]] = None
    for rec in iter_records(jdir):
        count += 1
        last = rec
    objects_dir = jdir / "objects"
    objects = 0
    if objects_dir.is_dir():
        for _, _, names in os.walk(objects_dir):
            objects += sum(1 for n in names if SHA256_RE.match(n))
    return {
        "records": count,
        "head_seq": last.get("seq") if last else None,
        "head_hash": last.get("hash") if last else None,
        "files": [p.name for p in month_files(jdir)],
        "objects": objects,
        "bytes": dir_size(jdir),
    }


# --- Verifying -------------------------------------------------------------------------------


class _Checker:
    """Walks records in chain order and notes the first thing wrong with each."""

    def __init__(self, get_object: Callable[[str], Optional[bytes]], start_seq: int = 1, start_prev: str = "") -> None:
        self.get_object = get_object
        self.expect_seq = start_seq
        self.expect_prev = start_prev
        self.records = 0
        self.first: Optional[Dict[str, Any]] = None
        self.last: Optional[Dict[str, Any]] = None
        self.errors: List[Dict[str, Any]] = []
        self.objects_ok: Dict[str, bool] = {}
        self.anchors: Dict[str, Optional[Dict[str, Any]]] = {}

    def want_anchors(self, anchors: Optional[List[str]]) -> None:
        for raw in anchors or []:
            self.anchors.setdefault(str(raw).strip().lower(), None)

    def finish_anchors(self) -> List[Dict[str, Any]]:
        """One row per anchor; an anchor the chain does not hold is an error."""
        rows: List[Dict[str, Any]] = []
        for anchor, found in self.anchors.items():
            if found is None:
                self.fail("anchor", 0, None, f"anchor {anchor} is not the hash of any record in the chain")
                rows.append({"hash": anchor, "found": False})
            else:
                rows.append({"hash": anchor, "found": True, **found})
        return rows

    def fail(self, file: str, line: int, seq: Any, problem: str) -> None:
        if len(self.errors) < MAX_REPORTED_ERRORS:
            self.errors.append({"file": file, "line": line, "seq": seq, "problem": problem})

    def feed_file(self, name: str, data: bytes) -> None:
        lines = data.split(b"\n")
        if lines and lines[-1] == b"":
            lines.pop()
        elif lines:
            self.fail(name, len(lines), None, "the file does not end with a newline (a write was cut short)")
        for idx, raw in enumerate(lines, start=1):
            self.feed_line(name, idx, raw)

    def feed_line(self, name: str, line_no: int, raw: bytes) -> None:
        if not raw.strip():
            self.fail(name, line_no, None, "blank line inside the chain")
            return
        try:
            rec = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self.fail(name, line_no, self.expect_seq, "line is not valid JSON")
            self.expect_seq += 1
            return
        if not isinstance(rec, dict):
            self.fail(name, line_no, self.expect_seq, "line is not a JSON object")
            self.expect_seq += 1
            return
        seq = rec.get("seq")
        problems: List[str] = []
        if raw != canonical(rec).encode("utf-8"):
            problems.append("line is not in canonical form (it was edited)")
        stored = rec.get("hash")
        if not isinstance(stored, str) or record_hash(rec) != stored:
            problems.append("hash does not match the record's contents")
        if seq != self.expect_seq:
            problems.append(f"seq {seq!r} where {self.expect_seq} was expected (a record is missing or out of order)")
        if rec.get("prev") != self.expect_prev:
            problems.append("prev does not name the previous record's hash")
        sha = rec.get("object")
        if sha is not None:
            ok = self.objects_ok.get(str(sha))
            if ok is None:
                data = self.get_object(str(sha)) if isinstance(sha, str) and SHA256_RE.match(sha) else None
                if data is None:
                    ok = False
                    problems.append(f"object {sha} is missing")
                else:
                    ok = sha256_hex(data) == sha
                    if not ok:
                        problems.append(f"object {sha} does not hash to its name (it was altered)")
                self.objects_ok[str(sha)] = ok
            elif not ok:
                problems.append(f"object {sha} is missing or altered")
        if problems:
            self.fail(name, line_no, seq, "; ".join(problems))
        self.records += 1
        if self.first is None:
            self.first = rec
        self.last = rec
        self.expect_seq = (seq if isinstance(seq, int) else self.expect_seq) + 1
        self.expect_prev = stored if isinstance(stored, str) else ""
        if isinstance(stored, str) and stored in self.anchors and self.anchors[stored] is None:
            self.anchors[stored] = {"seq": seq, "ts": rec.get("ts"), "file": name, "line": line_no}


def verify(jdir: Path, anchors: Optional[List[str]] = None) -> Dict[str, Any]:
    """Check every record's hash, the prev chain across month files, every object, and HEAD; and
    that each anchor (a hash kept elsewhere) is the hash of a record in the chain."""
    checker = _Checker(lambda sha: _read_bytes(object_path(jdir, sha)))
    checker.want_anchors(anchors)
    files = month_files(jdir)
    for path in files:
        try:
            checker.feed_file(path.name, path.read_bytes())
        except OSError as exc:
            checker.fail(path.name, 0, None, f"unreadable: {exc}")
    warnings: List[str] = []
    head = read_head(jdir)
    last_seq = checker.last.get("seq") if checker.last else 0
    last_hash = checker.last.get("hash") if checker.last else ""
    if head is not None and isinstance(head.get("seq"), int):
        if head["seq"] > (last_seq or 0):
            checker.fail(
                str(head.get("file") or "HEAD"), 0, head["seq"],
                f"HEAD names seq {head['seq']} but the last record is seq {last_seq}: records were removed from the end",
            )
        elif head["seq"] == last_seq and head.get("hash") != last_hash:
            checker.fail("HEAD", 0, head["seq"], "HEAD's hash differs from the last record's hash")
        elif head["seq"] < (last_seq or 0):
            warnings.append(f"HEAD names seq {head['seq']}; the chain runs to {last_seq} (HEAD was not updated after a write)")
    elif files and checker.records:
        warnings.append("HEAD is missing or unreadable")
    anchor_rows = checker.finish_anchors()
    return _report(checker, files=[p.name for p in files], warnings=warnings, anchors=anchor_rows)


def _read_bytes(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _report(checker: _Checker, **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "ok": not checker.errors,
        "records": checker.records,
        "first_seq": checker.first.get("seq") if checker.first else None,
        "last_seq": checker.last.get("seq") if checker.last else None,
        "head_hash": checker.last.get("hash") if checker.last else None,
        "objects_checked": len(checker.objects_ok),
        "first_error": checker.errors[0] if checker.errors else None,
        "errors": checker.errors,
    }
    out.update(extra)
    return out


def verify_archive(zip_path: Path, anchors: Optional[List[str]] = None) -> Dict[str, Any]:
    """Check an export offline: its manifest, every record and the chain within it, and every object."""
    try:
        zf = zipfile.ZipFile(str(zip_path))
    except (OSError, zipfile.BadZipFile) as exc:
        raise JournalError(f"Cannot open {zip_path}: {exc}") from exc
    with zf:
        names = set(zf.namelist())
        if "manifest.json" not in names:
            raise JournalError(f"{zip_path} has no manifest.json; it is not a journal export.")
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise JournalError(f"{zip_path}: manifest.json is not valid JSON.") from exc
        if not isinstance(manifest, dict) or manifest.get("format") != EXPORT_FORMAT:
            raise JournalError(f"{zip_path}: manifest.json is not an a-mail journal manifest.")

        def get_object(sha: str) -> Optional[bytes]:
            name = f"objects/{sha[:2]}/{sha}"
            return zf.read(name) if name in names else None

        first_seq = manifest.get("first_seq") or 1
        checker = _Checker(get_object, start_seq=int(first_seq), start_prev=str(manifest.get("first_prev") or ""))
        checker.want_anchors(anchors)
        listed = manifest.get("files") or []
        journal_names = sorted(n for n in names if n.startswith("journal/") and MONTH_FILE_RE.match(n[len("journal/"):]))
        if [f"journal/{f.get('name')}" for f in listed] != journal_names:
            checker.fail("manifest.json", 0, None, "the month files in the archive differ from the manifest's list")
        for entry in listed:
            arc = f"journal/{entry.get('name')}"
            if arc not in names:
                checker.fail(arc, 0, None, "listed in the manifest but missing from the archive")
                continue
            data = zf.read(arc)
            if sha256_hex(data) != entry.get("sha256"):
                checker.fail(arc, 0, None, "the file's SHA-256 differs from the manifest's")
            checker.feed_file(arc, data)
        if checker.records != manifest.get("record_count"):
            checker.fail("manifest.json", 0, None, f"the archive holds {checker.records} records; the manifest says {manifest.get('record_count')}")
        if checker.records:
            if checker.last.get("seq") != manifest.get("last_seq") or checker.last.get("hash") != manifest.get("last_hash"):
                checker.fail("manifest.json", 0, checker.last.get("seq"), "the last record differs from the manifest's last_seq/last_hash")
        anchor_rows = checker.finish_anchors()
        return _report(checker, archive=str(zip_path), manifest=manifest, anchors=anchor_rows)


# --- Export ----------------------------------------------------------------------------------


def _month_bounds_ms(name: str) -> Tuple[int, int]:
    m = MONTH_FILE_RE.match(name)
    assert m is not None
    year, month = int(m.group(1)), int(m.group(2))
    start = datetime.datetime(year, month, 1).astimezone()
    nxt = datetime.datetime(year + (month == 12), month % 12 + 1, 1).astimezone()
    return int(start.timestamp() * 1000), int(nxt.timestamp() * 1000) - 1


def export(
    jdir: Path,
    out_path: Path,
    *,
    since_ms: Optional[int],
    until_ms: Optional[int],
    manifest_extra: Dict[str, Any],
) -> Dict[str, Any]:
    """Write a zip of the month files that hold records in [since, until] (whole files, so the
    chain inside each stays checkable), the objects they name, and manifest.json."""
    chosen: List[Tuple[Path, bytes, List[Dict[str, Any]]]] = []
    for path in month_files(jdir):
        lo, hi = _month_bounds_ms(path.name)
        if since_ms is not None and hi < since_ms:
            continue
        if until_ms is not None and lo > until_ms:
            continue
        data = path.read_bytes()
        recs = []
        for raw in data.splitlines():
            if raw.strip():
                try:
                    rec = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    continue
                if isinstance(rec, dict):
                    recs.append(rec)
        chosen.append((path, data, recs))
    all_recs = [r for _, _, recs in chosen for r in recs]
    head = status(jdir)
    manifest: Dict[str, Any] = {
        "format": EXPORT_FORMAT,
        "format_version": EXPORT_FORMAT_VERSION,
        "range": {"since_ms": since_ms, "until_ms": until_ms},
        "files": [{"name": p.name, "sha256": sha256_hex(d), "records": len(r)} for p, d, r in chosen],
        "record_count": len(all_recs),
        "first_seq": all_recs[0].get("seq") if all_recs else None,
        "first_prev": all_recs[0].get("prev") if all_recs else "",
        "last_seq": all_recs[-1].get("seq") if all_recs else None,
        "last_hash": all_recs[-1].get("hash") if all_recs else None,
        "head_seq": head["head_seq"],
        "head_hash": head["head_hash"],
        "exported_at": iso_ms(datetime.datetime.now().astimezone()),
    }
    manifest.update(manifest_extra)
    shas = sorted({str(r["object"]) for r in all_recs if isinstance(r.get("object"), str) and SHA256_RE.match(r["object"])})
    manifest["objects"] = len(shas)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, data, _ in chosen:
            zf.writestr(f"journal/{path.name}", data)
        for sha in shas:
            data = _read_bytes(object_path(jdir, sha))
            if data is not None:
                zf.writestr(f"objects/{sha[:2]}/{sha}", data)
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(out_path, buf.getvalue())
    return manifest


def _main(argv: List[str]) -> int:
    usage = "usage: amail_journal.py verify-archive FILE.zip [--anchor HASH ...]"
    if len(argv) < 2 or argv[0] != "verify-archive":
        print(usage, file=sys.stderr)
        return 2
    anchors: List[str] = []
    rest = argv[2:]
    while rest:
        if rest[0] != "--anchor" or len(rest) < 2:
            print(usage, file=sys.stderr)
            return 2
        anchors.append(rest[1])
        rest = rest[2:]
    try:
        report = verify_archive(Path(argv[1]), anchors)
    except JournalError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
