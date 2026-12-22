"""Find one item by what one remembers of it: a word, a name, an id's start, a day (#332).

The page's search box and this module rank alike: a scan of every record, in tiers and not
by one blended score. An exact id first, then the start of an id, a title or name at its
start, at a word's start, inside a word, then the words themselves; within a tier what
waits on the person first, then the newest. ``crowsnest find`` runs it over
:func:`crowsnest.records.records`, in the terminal and for an assistant that has no page.

A time term is taken out of the words: ``2h``, ``3d``, ``1w``, ``today``, ``yesterday``.

>>> rows = [
...     {"id": "session:0a1b2c3d-1", "kind": "ask", "short_id": "0a1b2c3d", "title": "parser",
...      "session": "parser", "text": "parser\\nkeep the old grammar?",
...      "time": "2026-01-01T11:00:00Z"},
...     {"id": "session:9f8e7d6c-2", "kind": "session", "short_id": "9f8e7d6c",
...      "title": "docs-sweep", "session": "docs-sweep", "text": "docs-sweep\\nparser notes",
...      "time": "2026-01-01T12:00:00Z"}]
>>> [r["title"] for r in find("parser", rows)]
['parser', 'docs-sweep']
>>> [r["title"] for r in find("9f8e", rows)], [r["title"] for r in find("sweep", rows)]
(['docs-sweep'], ['docs-sweep'])
>>> find("parser nothing", rows)
[]
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone

__all__ = ["asks", "find", "parse_query"]

#: How short a word may be and still be read as the start of an id.
ID_START = 4

#: The kinds that wait on the person, ahead of the others of their tier.
WAITS = ("approval", "ask", "answer")

_HOURS = {"h": 1, "d": 24, "w": 24 * 7}
_NO_MATCH = 9


def parse_query(
    query: str, *, now: datetime | None = None
) -> tuple[list[str], datetime | None, datetime | None]:
    """``(words, since, until)``: the words to match, and the window a time term names.
    The last time term wins, and a day is the reader's own (local time).

    >>> at = datetime(2026, 1, 2, 15, 0, tzinfo=timezone.utc)
    >>> parse_query("Grammar 2h", now=at)[0], (at - parse_query("2h", now=at)[1]).seconds
    (['grammar'], 7200)
    >>> parse_query("0h", now=at)
    (['0h'], None, None)
    """
    now = (now or datetime.now(timezone.utc)).astimezone()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    words: list[str] = []
    since = until = None
    for word in query.lower().split():
        span = re.fullmatch(r"(\d{1,3})([hdw])", word)
        if span and int(span[1]) > 0:
            since, until = now - timedelta(hours=int(span[1]) * _HOURS[span[2]]), None
        elif word == "today":
            since, until = today, None
        elif word == "yesterday":
            since, until = today - timedelta(days=1), today
        else:
            words.append(word)
    return words, since, until


def asks(row: Mapping) -> str:
    """What an ask says, on one line, without its session's name and project around it;
    ``""`` for a record of another kind. The page titles an ask by these words, so they rank as one.

    >>> asks({"kind": "ask", "title": "parser", "text": "parser\\nkeep the old grammar?"})
    'keep the old grammar?'
    """
    if row.get("kind") != "ask":
        return ""
    lines = str(row.get("text") or "").split("\n")
    if lines[0] == row.get("title"):
        lines = lines[1:]
    if lines and lines[-1] == row.get("project"):
        lines = lines[:-1]
    return " ".join(" ".join(lines).split())


def _tier(row: Mapping, word: str) -> int:
    """How well ``word`` matches: 0 (an id) to 5 (in the text), :data:`_NO_MATCH` if not."""
    whole = str(row.get("id") or "").lower()
    ids = {whole, whole.split(":", 1)[-1], str(row.get("short_id") or "").lower()} - {""}
    if word in ids:
        return 0
    if len(word) >= ID_START and any(i.startswith(word) for i in ids):
        return 1
    best = _NO_MATCH
    named = [str(row.get(field) or "") for field in ("title", "session", "project")]
    for said in (*named, asks(row)):
        said = said.lower()
        at = said.find(word)
        if at >= 0:
            starts = at == 0 or not said[at - 1].isalnum()
            best = min(best, 2 if at == 0 else 3 if starts else 4)
    if best == _NO_MATCH and word in str(row.get("text") or "").lower():
        return 5
    return best


def _time(row: Mapping) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(row.get("time") or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def find(query: str, rows: Iterable[Mapping], *, now: datetime | None = None) -> list:
    """The records of ``rows`` that match every word of ``query``, best first.

    A time term keeps only the records of that window; one that says no time is then left
    out. An empty query matches nothing.
    """
    words, since, until = parse_query(query, now=now)
    if not words and since is None:
        return []
    found = []
    for row in rows:
        at = _time(row)
        if since is not None and (
            at is None or at < since or (until is not None and at >= until)
        ):
            continue
        tiers = [_tier(row, word) for word in words]
        if _NO_MATCH in tiers:
            continue
        waits = row.get("kind") in WAITS and row.get("state") in _OPEN
        key = (
            max(tiers, default=0),
            sum(tiers),
            not waits,
            -(at.timestamp() if at else 0),
        )
        found.append((key, str(row.get("title") or "").lower(), row))
    return [row for *_, row in sorted(found, key=lambda f: f[:2])]


#: The states of a record that still waits: an ask, an approval, an answer not read yet.
_OPEN = ("needs_you", "waiting", "pending", "unread")
