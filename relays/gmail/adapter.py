#!/usr/bin/env python3
"""Gmail Relay adapter: one Gmail draft in, one a-mail message out.

The relay contract (docs/RELAYS.md): `amail post --via gmail` writes a JSON request to stdin and
reads the message from stdout. Exit 0 delivers; exit 1 rejects, with the reason on stderr.

Request fields used here:
  params.subject     the draft's email subject: the destination address, a space, then a title
  params.message_id  the draft's Gmail message id, so each draft files once and two drafts never merge
  body             the draft's plain-text body: a frontmatter block (from, to, attachment, ...)
  attachments      exactly one {"name", "content_base64"}: the downloaded attachment holding the
                   message body, as the bytes `amail post` read and checked

The message is the body's frontmatter block, with `id:` added and `subject:` added when absent,
followed by the attachment's bytes. A frontmatter subject that repeats the destination address, as
the email subject does, keeps only its title. Standard library only.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import sys
from typing import Any, Dict, List, Tuple

ATTACHMENT_TYPES = frozenset({"text/markdown", "text/plain"})
# The draft format the chat skill (a-mail-relay/SKILL.md) writes, as its `relay_skill:` line.
# Bump both together when the format changes; a chat app keeps its skill until the user re-adds it.
RELAY_SKILL_FORMAT = 1
APP_NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}


class Reject(Exception):
    """The draft does not follow the Gmail Relay format."""


def lines_with_endings(text: str) -> List[str]:
    """Split on '\\n' only, keeping each line's terminator."""
    lines: List[str] = []
    start = 0
    while start < len(text):
        end = text.find("\n", start)
        if end == -1:
            lines.append(text[start:])
            break
        lines.append(text[start : end + 1])
        start = end + 1
    return lines


def parse_scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            return str(json.loads(value))
        except ValueError:
            return value[1:-1]
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def frontmatter(body: str) -> Tuple[List[str], Dict[str, str]]:
    """The body's frontmatter block (opening through closing '---') and its fields. Leading blank
    lines are skipped; text after the block, such as a signature, is ignored."""
    if body.startswith("﻿"):
        body = body[1:]
    lines = lines_with_endings(body)
    first = 0
    while first < len(lines) and not lines[first].strip():
        first += 1
    if first == len(lines) or lines[first].strip() != "---":
        raise Reject("The relay draft's body must open with a '---' frontmatter line.")
    last = first + 1
    while last < len(lines) and lines[last].strip() != "---":
        last += 1
    if last == len(lines):
        raise Reject("The relay draft's frontmatter block is not closed with a '---' line.")
    block = lines[first : last + 1]
    fields: Dict[str, str] = {}
    for line in block[1:-1]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        key = key.strip()
        if key != key.lower():
            raise Reject(f"The relay draft's frontmatter keys are lowercase; found {key!r}.")
        fields[key] = parse_scalar(value)
    return block, fields


def without_address(line: str, to: str) -> str:
    """A frontmatter `subject:` line without a leading copy of the destination address. A chat model
    writing `<address> <title>` as the email subject tends to repeat it in the frontmatter."""
    stripped = line.strip()
    if not stripped.startswith("subject:"):
        return line
    parts = parse_scalar(stripped.split(":", 1)[1]).split(None, 1)
    if len(parts) < 2 or parts[0].lower() != to.lower():
        return line
    ending = line[len(line.rstrip("\r\n")) :]
    return f"subject: {json.dumps(parts[1].strip(), ensure_ascii=False)}{ending}"


def message_id(draft_message_id: str, subject: str, fields: Dict[str, str], attachment: bytes) -> str:
    """A stable id from the draft's Gmail message id, its subject, its fields and its attachment.
    The carrier retypes the body, so line endings and spacing can differ between two posts of one
    draft; they must not change the id. Two drafts with the same content are two requests, and the
    Gmail message id keeps them apart."""
    canonical = sorted(f"{key}: {value.strip()}" for key, value in fields.items())
    head = [f"message_id: {draft_message_id}", f"subject: {subject}", *canonical]
    digest = hashlib.sha256("\n".join(head).encode("utf-8") + b"\0" + attachment).hexdigest()
    return f"gmail-{digest[:16]}"


def build_message(request: Dict[str, Any]) -> bytes:
    params = request.get("params") or {}
    attachments = request.get("attachments")
    if attachments is None:
        attachments = []
    if not isinstance(attachments, list):
        raise Reject("The request's attachments must be a list.")

    if len(attachments) != 1:
        raise Reject(f"A relay draft carries exactly one attachment; this one has {len(attachments)}.")
    entry = attachments[0]
    # amail post hands an adapter each file's bytes, never its path; an entry without them is malformed.
    if not isinstance(entry, dict) or not isinstance(entry.get("content_base64"), str):
        raise Reject("The relay attachment must be an object with a content_base64 string.")
    attachment_name = str(entry.get("name") or "")
    try:
        attachment = base64.b64decode(entry["content_base64"], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise Reject(f"The relay attachment's content_base64 is not base64: {exc}") from exc

    draft_message_id = str(params.get("message_id") or "").strip()
    if not draft_message_id:
        raise Reject("The carrier must pass the draft's Gmail message id as the message_id parameter.")

    block, fields = frontmatter(str(request.get("body") or ""))
    if "id" in fields:
        raise Reject("The relay draft's frontmatter must not set 'id'; the relay derives it.")
    for required in ("from", "to", "attachment"):
        if not fields.get(required, "").strip():
            raise Reject(f"The relay draft's frontmatter is missing '{required}'.")
    skill_format = fields.get("relay_skill", "").strip()
    if skill_format != str(RELAY_SKILL_FORMAT):
        app = fields["from"].split("@", 1)[0].split(".", 1)[-1].lower()
        where = APP_NAMES.get(app, "the chat app")
        if skill_format.isdigit() and int(skill_format) > RELAY_SKILL_FORMAT:
            raise Reject(
                f"This draft comes from a newer a-mail skill (relay_skill {skill_format}) than this a-mail "
                f"reads ({RELAY_SKILL_FORMAT}); update a-mail on this machine."
            )
        raise Reject(
            f"This draft comes from an outdated a-mail skill in {where} (relay_skill "
            f"{skill_format or 'missing'}, expected {RELAY_SKILL_FORMAT}). Run /a-mail setup gmail in your "
            f"coding agent to add the current skill to {where}."
        )
    to = fields["to"].strip()

    subject = " ".join(str(params.get("subject") or "").split())
    subject_parts = subject.split(None, 1)
    if not subject_parts:
        raise Reject("The relay draft's subject is empty; it must start with the destination address.")
    if subject_parts[0].lower() != to.lower():
        raise Reject(f"The relay draft's subject starts with {subject_parts[0]!r}, but 'to' is {to!r}.")
    title = subject_parts[1].strip() if len(subject_parts) > 1 else ""

    if attachment_name != fields["attachment"].strip():
        raise Reject(
            f"The draft's attachment is {attachment_name!r}, but the frontmatter names {fields['attachment']!r}."
        )
    declared_type = fields.get("attachment_type", "").split(";", 1)[0].strip().lower()
    if declared_type and declared_type not in ATTACHMENT_TYPES:
        raise Reject(f"Relay attachment type {declared_type!r} is not accepted; use text/markdown or text/plain.")
    declared_hash = fields.get("attachment_sha256", "").strip().lower()
    if declared_hash and declared_hash != hashlib.sha256(attachment).hexdigest():
        raise Reject("The relay attachment does not match the frontmatter's attachment_sha256.")
    try:
        attachment.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Reject(f"The relay attachment is not valid UTF-8: {exc}") from exc

    newline = "\r\n" if block[0].endswith("\r\n") else "\n"
    added: List[str] = [f"id: {message_id(draft_message_id, subject, fields, attachment)}{newline}"]
    inner = [without_address(line, to) for line in block[1:-1]]
    if not fields.get("subject", "").strip() and title:
        added.append(f"subject: {json.dumps(title, ensure_ascii=False)}{newline}")
        # An empty `subject:` line is replaced, not repeated: a message writes each key once.
        inner = [line for line in inner if line.split(":", 1)[0].strip() != "subject" or ":" not in line]
    closing = block[-1] if block[-1].endswith("\n") else block[-1] + newline
    text = "".join([block[0], *added, *inner, closing])
    return text.encode("utf-8") + attachment


def main() -> int:
    try:
        request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        sys.stdout.buffer.write(build_message(request))
        sys.stdout.buffer.flush()
        return 0
    except Reject as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Gmail Relay adapter could not read its request: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
