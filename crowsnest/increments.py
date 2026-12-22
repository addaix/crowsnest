"""Facts read from a transcript once, then only from what was appended to it.

A transcript grows by whole lines and can be hundreds of megabytes, and the pages made on a
schedule want a few small facts out of each: which messages it sent
(:mod:`crowsnest.messages`), which folders it edited in (:mod:`crowsnest.edits`). A reader
says which lines are worth decoding (``marks``) and what one record says (``take``);
:func:`facts_of` keeps the facts and how far it read, one small file per transcript, and
next time reads on from there.

What is kept is only what ``take`` returns: a reader that must never keep a person's words
returns none.

>>> import tempfile
>>> folder = Path(tempfile.mkdtemp())
>>> _ = (folder / "t.jsonl").write_text('{"n": 1, "at": "2026-01-01"}\\n{"m": 2}\\n')
>>> facts_of(folder / "t.jsonl", cache_dir=folder, version=1, kinds=("n",), marks=(b'"n"',),
...          take=lambda record: [("n", str(record["n"]), record["at"])])
{'n': {'1': '2026-01-01'}}
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from crowsnest.jsonl import loads

#: One fact of a record: its kind, its key, and a value (a time, most often).
Fact = tuple[str, str, str]

#: How much of a transcript's start, and of what comes just before where it was left,
#: tells that it is still the file that was read.
_CHECK_BYTES = 4096


def instant(text) -> str:
    """An ISO time as the event log writes it (UTC, whole seconds), or ``""``.

    >>> instant("2026-01-01T10:00:00.123Z"), instant("soon")
    ('2026-01-01T10:00:00+00:00', '')
    """
    try:
        at = datetime.fromisoformat(str(text or "").replace("Z", "+00:00"))
        if at.tzinfo is None:
            return ""
        return at.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OverflowError):  # the first or the last day there is, elsewhere
        return ""


def first(old: str | None, new: str) -> str:
    """Of two values of one fact, the one read first."""
    return new if old is None else old


def facts_of(
    path: Path,
    *,
    cache_dir: Path,
    version: int,
    kinds: Sequence[str],
    marks: Sequence[bytes],
    take: Callable[[Mapping], Iterable[Fact]],
    merge: Callable[[str | None, str], str] = first,
) -> dict[str, dict[str, str]]:
    """``{kind: {key: value}}`` of one transcript.

    ``take(record)`` gives the facts of a record whose line holds one of ``marks``;
    ``merge(old, new)`` decides between two values of one fact. Another ``version`` than
    the one kept (bump it with ``take``) reads the transcript again from its start.

    Raises ``OSError`` for a transcript that cannot be read. A cache that cannot be
    written costs the next call a whole read, nothing else.
    """
    name = hashlib.sha1(os.fsencode(path)).hexdigest()
    target = Path(cache_dir) / f"{name}.json"
    kept = _kept(target, version=version, kinds=kinds)
    size = path.stat().st_size
    if kept["read_to"] == size and size:
        doc = kept  # not grown: not opened
    else:
        doc = _scan(path, kept, size=size, marks=marks, take=take, merge=merge)
        if doc != kept:
            _save(target, doc)
    return {kind: doc[kind] for kind in kinds}


def _fresh(version: int, kinds: Sequence[str]) -> dict:
    facts = {kind: {} for kind in kinds}
    return {"v": version, "read_to": 0, "head": "", "tail": "", **facts}


def _kept(target: Path, *, version: int, kinds: Sequence[str]) -> dict:
    """The cache file's document, or a fresh one when it is missing, damaged or old."""
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return _fresh(version, kinds)
    good = (
        isinstance(doc, dict)
        and doc.get("v") == version
        and type(doc.get("read_to")) is int
        and doc["read_to"] >= 0
        and all(isinstance(doc.get(k), str) for k in ("head", "tail"))
        and all(
            isinstance(doc.get(k), dict)
            and all(isinstance(value, str) for value in doc[k].values())
            for k in kinds
        )
    )
    return doc if good else _fresh(version, kinds)


def _checks(lines, read_to: int) -> dict[str, str]:
    """The hashes that tell the first ``read_to`` bytes are still the ones read."""

    def of(start: int) -> str:
        lines.seek(start)
        return hashlib.sha1(lines.read(min(_CHECK_BYTES, read_to - start))).hexdigest()

    return {"head": of(0), "tail": of(max(0, read_to - _CHECK_BYTES))}


def _scan(path: Path, doc: dict, *, size: int, marks, take, merge) -> dict:
    """``doc`` brought up to date with the whole lines of ``path``."""
    with path.open("rb") as lines:
        at = doc["read_to"]
        if at and not (at <= size and _checks(lines, at).items() <= doc.items()):
            # rewritten or replaced: another file at the same path
            kinds = [k for k, v in doc.items() if isinstance(v, dict)]
            doc, at = _fresh(doc["v"], kinds), 0
        lines.seek(at)
        for line in lines:
            if not line.endswith(b"\n"):
                break  # still being written: read whole next time
            at += len(line)
            if not any(mark in line for mark in marks):
                continue
            try:
                record = loads(line)
            except (ValueError, RecursionError):
                continue
            for kind, key, value in take(record) if isinstance(record, dict) else ():
                doc[kind][key] = merge(doc[kind].get(key), value)
        return {**doc, "read_to": at, **_checks(lines, at)}


def _save(target: Path, doc: dict) -> None:
    tmp = target.with_suffix(f".{os.getpid()}.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(doc), encoding="utf-8")
        tmp.replace(target)
    except OSError:
        pass
