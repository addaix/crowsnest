"""Messages one session sent another with Claude Code's own ``SendMessage`` (#218).

The event log knows the messages sent through ``crowsnest tell``. A native message is in
the two transcripts only: the sender's holds the tool's result, the receiver's the record
of what arrived, and both hold the same ``msg_id``. :func:`native_messages` joins them on
it, so a message is counted once, both ends are known by session id, and no name is
guessed at. One sent to a subagent has no ``msg_id``, one from ``crowsnest tell`` has no
sender's result, and one not yet read has no receiver's record: none of them is here. Nor
is one that two sessions hold the same end of: a forked session starts with copies of
another's records, and nothing says which of the two it was.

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
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from crowsnest.jsonl import loads

#: The shape of a cache file. A file of another version is read again from the start.
CACHE_VERSION = 1

#: What a line must hold to be decoded: few do, so a scan costs little more than the read.
_MARK = b'"msg_id"'

#: How much of a transcript's start, and of what comes just before where it was left,
#: tells that it is still the file that was read.
_CHECK_BYTES = 4096

#: What Claude Code's message ids are. Nothing else is kept, so no text can be.
_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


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

    >>> mid = "0f8fad5b-d9cb-469f-a165-70867728950e"
    >>> ids_in({"toolUseResult": {"success": True, "msg_id": mid}}) == ("sent", mid)
    True
    >>> came = {"kind": "peer", "msg_id": mid}
    >>> ids_in({"origin": came}) == ("received", mid)
    True
    >>> ids_in({"attachment": {"type": "queued_command", "origin": came}})[0]
    'received'
    >>> ids_in({"toolUseResult": {"success": True, "msg_id": "some words"}})
    """
    result = record.get("toolUseResult")
    if isinstance(result, Mapping) and result.get("success") and _is_id(result):
        return "sent", result["msg_id"]
    for holder in (record, record.get("attachment")):
        origin = holder.get("origin") if isinstance(holder, Mapping) else None
        if (
            isinstance(origin, Mapping)
            and origin.get("kind") == "peer"
            and _is_id(origin)
        ):
            return "received", origin["msg_id"]
    return None


def _is_id(holder: Mapping) -> bool:
    mid = holder.get("msg_id")
    return isinstance(mid, str) and bool(_ID.fullmatch(mid))


def _fresh() -> dict:
    ends = {"sent": {}, "received": {}}
    return {"v": CACHE_VERSION, "read_to": 0, "head": "", "tail": "", **ends}


def _kept(target: Path) -> dict:
    """The cache file's document, or a fresh one when it is missing, damaged or old."""
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return _fresh()
    good = (
        isinstance(doc, dict)
        and doc.get("v") == CACHE_VERSION
        and type(doc.get("read_to")) is int
        and doc["read_to"] >= 0
        and all(isinstance(doc.get(k), str) for k in ("head", "tail"))
        and all(
            isinstance(doc.get(k), dict)
            and all(isinstance(at, str) for at in doc[k].values())
            for k in ("sent", "received")
        )
    )
    return doc if good else _fresh()


def _checks(lines, read_to: int) -> dict[str, str]:
    """The hashes that tell the first ``read_to`` bytes are still the ones read."""

    def of(start: int) -> str:
        lines.seek(start)
        return hashlib.sha1(lines.read(min(_CHECK_BYTES, read_to - start))).hexdigest()

    return {"head": of(0), "tail": of(max(0, read_to - _CHECK_BYTES))}


def _scan(path: Path, doc: dict, *, size: int) -> dict:
    """``doc`` brought up to date with the whole lines of ``path``."""
    with path.open("rb") as lines:
        at = doc["read_to"]
        if at and not (at <= size and _checks(lines, at).items() <= doc.items()):
            doc, at = _fresh(), 0  # rewritten or replaced: another file at the same path
        lines.seek(at)
        for line in lines:
            if not line.endswith(b"\n"):
                break  # still being written: read whole next time
            at += len(line)
            if _MARK not in line:
                continue
            try:
                record = loads(line)
            except (ValueError, RecursionError):
                continue
            found = ids_in(record) if isinstance(record, dict) else None
            if found:
                doc[found[0]].setdefault(found[1], _instant(record.get("timestamp")))
        return {**doc, "read_to": at, **_checks(lines, at)}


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
    ``{event, from_id, session_id, at}``, oldest first. ``at`` is when it was sent: a
    message written before a question does not answer it, however late it was read.

    ``locate(row)`` is where a session's transcript is (``None``: nowhere here).
    ``since`` (ISO) leaves out the ones sent earlier. A transcript that cannot be
    read is skipped, and its messages with it.
    """
    since = _instant(since)
    ends: dict[str, dict[str, dict[str, str]]] = {"sent": {}, "received": {}}
    for row in rows:
        sid = str(row.get("session_id") or "")
        path = locate(row) if sid else None
        if path is None:
            continue
        try:
            found = ends_of(Path(path), cache_dir=cache_dir)
        except OSError:
            continue
        for end, times in found.items():
            for mid, at in times.items():  # a session read in two homes counts once
                ends[end].setdefault(mid, {}).setdefault(sid, at)
    out = []
    for mid in ends["sent"].keys() & ends["received"].keys():
        if len(ends["sent"][mid]) > 1 or len(ends["received"][mid]) > 1:
            continue  # a fork's copy: whose message it was cannot be told
        (sender, sent_at), (to, got_at) = (
            *ends["sent"][mid].items(),
            *ends["received"][mid].items(),
        )
        at = min(filter(None, (sent_at, got_at)), default="")
        if sender != to and at and at >= since:
            out.append((at, mid, sender, to))
    return [
        {"event": "message", "from_id": sender, "session_id": to, "at": at}
        for at, _, sender, to in sorted(out)
    ]
