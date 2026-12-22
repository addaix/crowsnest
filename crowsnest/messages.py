"""Messages one session sent another with Claude Code's own ``SendMessage`` (#218).

The event log knows the messages sent through ``crowsnest tell``. A native message is in
the two transcripts only: the sender's holds the tool's result, the receiver's the record
of what arrived, and both hold the same ``msg_id``. :func:`native_messages` joins them on
it, so a message is counted once, both ends are known by session id, and no name is
guessed at. One sent to a subagent has no ``msg_id``, one from ``crowsnest tell`` has no
sender's result, and one not yet read has no receiver's record: none of them is here.

What it returns has the shape of the event log's ``message`` lines, so
:func:`crowsnest.relations.from_events` reads both alike: counts add up, and a native
reply ends a ``waits_on``.

A transcript is read once, then only past where it was last read. What is kept, one file
per transcript under ``<data dir>/messages/``, is ids and times, never a word of a message.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from crowsnest.jsonl import loads

#: The shape of a cache file. A file of another version is read again from the start.
CACHE_VERSION = 1

#: What a line must hold to be decoded: few do, so a scan costs little more than the read.
_MARK = b'"msg_id"'

#: How much of a transcript's start tells it from another file at the same path.
_HEAD_BYTES = 4096


def dflt_cache_dir() -> Path:
    """``<data dir>/messages``: one JSON file per transcript read."""
    from crowsnest.paths import data_dir

    return data_dir() / "messages"


def _instant(text) -> str:
    """An ISO time as the event log writes it (UTC, whole seconds), or ``""``.

    >>> _instant("2026-01-01T10:00:00.123Z"), _instant("soon")
    ('2026-01-01T10:00:00+00:00', '')
    """
    try:
        at = datetime.fromisoformat(str(text or "").replace("Z", "+00:00"))
    except ValueError:
        return ""
    if at.tzinfo is None:
        return ""
    return at.astimezone(timezone.utc).isoformat(timespec="seconds")


def ids_in(record: Mapping) -> tuple[str, str] | None:
    """``("sent" | "received", msg_id)`` for a transcript record that is one end of a
    native message, else ``None``.

    >>> ids_in({"toolUseResult": {"success": True, "msg_id": "m1"}})
    ('sent', 'm1')
    >>> ids_in({"origin": {"kind": "peer", "msg_id": "m1"}})
    ('received', 'm1')
    >>> ids_in({"attachment": {"type": "queued_command", "origin": {"kind": "peer", "msg_id": "m1"}}})
    ('received', 'm1')
    >>> ids_in({"message": {"content": "msg_id"}})
    """
    result = record.get("toolUseResult")
    if isinstance(result, Mapping) and result.get("success") and result.get("msg_id"):
        return "sent", str(result["msg_id"])
    for holder in (record, record.get("attachment")):
        origin = holder.get("origin") if isinstance(holder, Mapping) else None
        if (
            isinstance(origin, Mapping)
            and origin.get("kind") == "peer"
            and origin.get("msg_id")
        ):
            return "received", str(origin["msg_id"])
    return None


def _fresh() -> dict:
    return {"v": CACHE_VERSION, "read_to": 0, "head": "", "sent": {}, "received": {}}


def _kept(target: Path) -> dict:
    """The cache file's document, or a fresh one when it is missing, damaged or old."""
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _fresh()
    good = (
        isinstance(doc, dict)
        and doc.get("v") == CACHE_VERSION
        and type(doc.get("read_to")) is int
        and isinstance(doc.get("head"), str)
        and all(isinstance(doc.get(k), dict) for k in ("sent", "received"))
    )
    return doc if good else _fresh()


def _scan(path: Path, doc: dict, *, size: int) -> dict:
    """``doc`` brought up to date with the whole lines of ``path``."""
    with path.open("rb") as lines:
        start = lines.read(min(_HEAD_BYTES, doc["read_to"]))
        same = doc["read_to"] <= size and (
            hashlib.sha1(start).hexdigest() == doc["head"] or not doc["read_to"]
        )
        if not same:  # rewritten or replaced: another file at the same path
            doc = _fresh()
        at = doc["read_to"]
        lines.seek(at)
        for line in lines:
            if not line.endswith(b"\n"):
                break  # still being written: read whole next time
            at += len(line)
            if _MARK not in line:
                continue
            try:
                record = loads(line)
            except ValueError:
                continue
            found = ids_in(record) if isinstance(record, dict) else None
            if found:
                doc[found[0]].setdefault(found[1], _instant(record.get("timestamp")))
        lines.seek(0)
        head = hashlib.sha1(lines.read(min(_HEAD_BYTES, at))).hexdigest()
    return {**doc, "read_to": at, "head": head}


def ends_of(path: Path, *, cache_dir: Path | None = None) -> dict[str, dict[str, str]]:
    """``{"sent": {msg_id: time}, "received": {msg_id: time}}`` of one transcript.

    Raises ``OSError`` for a transcript that cannot be read. A cache that cannot be
    written costs the next call a whole read, nothing else.
    """
    cache_dir = dflt_cache_dir() if cache_dir is None else Path(cache_dir)
    target = cache_dir / f"{hashlib.sha1(str(path).encode('utf-8')).hexdigest()}.json"
    kept = _kept(target)
    size = path.stat().st_size
    if kept["read_to"] == size and size:
        doc = kept  # not grown: not opened
    else:
        doc = _scan(path, kept, size=size)
        if doc != kept:
            _save(target, doc)
    return {"sent": doc["sent"], "received": doc["received"]}


def _save(target: Path, doc: dict) -> None:
    tmp = target.with_suffix(f".{os.getpid()}.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(doc), encoding="utf-8")
        tmp.replace(target)
    except OSError:
        pass


def native_messages(
    rows: Sequence[Mapping],
    *,
    locate: Callable[[Mapping], Path | None],
    since: str = "",
    cache_dir: Path | None = None,
) -> list[dict]:
    """The native messages between the sessions ``rows`` describe, as ``message`` lines:
    ``{event, from_id, session_id, at}``, oldest first.

    ``locate(row)`` is where a session's transcript is (``None``: nowhere here).
    ``since`` (ISO) leaves out the ones that arrived earlier. A transcript that cannot be
    read is skipped, and its messages with it.
    """
    since = _instant(since)
    sent: dict[str, str] = {}
    received: dict[tuple[str, str], str] = {}  # a session read in two homes counts once
    for row in rows:
        sid = str(row.get("session_id") or "")
        path = locate(row) if sid else None
        if path is None:
            continue
        try:
            ends = ends_of(Path(path), cache_dir=cache_dir)
        except OSError:
            continue
        for mid in ends["sent"]:
            sent.setdefault(mid, sid)
        for mid, at in ends["received"].items():
            received.setdefault((mid, sid), at)
    return [
        {"event": "message", "from_id": sent[mid], "session_id": to, "at": at}
        for at, mid, to in sorted((at, *key) for key, at in received.items())
        if mid in sent and sent[mid] != to and at and at >= since
    ]
