"""The log of each session as documents a page loads: what it told the person, by day.

A page that held every message of every session would weigh megabytes, so it loads them as
they are looked at. For each session there is one *head* (``log-<id>.json``: its asks, and
which days it has) and one document per day (``log-<id>.2026-01-31.json``: that day's
messages, newest first). The days are UTC days: the names of the documents, not what a page
says to the person.

**A message is private, and is judged before it is split** (:func:`clean`): the page's
sanitiser reads the whole text, then :mod:`crowsnest.told` takes it apart. The judged text of
a message is remembered, since a message never changes and judging one costs more than
everything else here; :func:`read` keeps what a transcript told in one file, and reads the
transcript again only when it has changed.

:func:`write` keeps the documents in a folder of this machine, private to its owner, and
takes away those of sessions that are gone. Sending the folder is
:func:`crowsnest.publish.sync_dir`'s work, to a place that only the person can read, which
the config names and nothing here assumes.

Seams, one keyword each: ``clean`` (the sanitiser), ``cache_dir`` and ``root`` (the two
folders), ``ref_state`` (what an issue has become).
"""

from __future__ import annotations

import hashlib
import inspect
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from crowsnest import told as _told
from crowsnest.staging import one_at_a_time, replace
from crowsnest.tellings import READER_VERSION, Part

__all__ = [
    "PATTERN",
    "Told",
    "clean",
    "dflt_root",
    "documents",
    "name_of",
    "read",
    "write",
]

#: Every document is ``log-*.json``, and nothing else is ever deleted at a destination.
PREFIX, SUFFIX = "log-", ".json"
PATTERN = f"{PREFIX}*{SUFFIX}"

#: The version of the documents: what a page must know how to read.
VERSION = 1
#: The version of what :func:`read` keeps.
CACHE_VERSION = 1

#: The most of one message a page is given. Longer is a pasted file, and is said to be cut.
MAX_MESSAGE = 60_000
#: The most of the person's own words that is shown over the message that answers them.
MAX_ASKED = 200


@dataclass(frozen=True)
class Told:
    """What one transcript holds for a log: what was told, and what the person typed."""

    messages: tuple[_told.Message, ...] = ()
    typed: tuple[_told.Typed, ...] = ()


def _data() -> Path:
    from crowsnest.paths import data_dir

    return data_dir() / "logs"


def dflt_root() -> Path:
    """``<data dir>/logs/documents``: where the documents are made before they are sent."""
    return _data() / "documents"


def clean(text: str) -> str:
    """A message as a page may show it, judged whole, its lines kept.

    >>> clean("Merged.\\n\\nThe notes are in /Users/ana/notes.md")
    'Merged.\\n\\nThe notes are in ~other/notes.md'
    """
    from crowsnest.live import publishable_lines

    return publishable_lines(text, MAX_MESSAGE)


@lru_cache(maxsize=1)
def _judge_version() -> str:
    """What the sanitiser is now: a text judged by another one is judged again."""
    from crowsnest import egress, live

    source = "".join(map(inspect.getsource, (egress, live)))
    return hashlib.sha1(source.encode("utf-8")).hexdigest()[:12]


def _key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "surrogatepass")).hexdigest()


def read(
    transcript: str | Path,
    *,
    briefed: bool = False,
    cache_dir: str | Path | None = None,
    clean: Callable[[str], str] = clean,
) -> Told:
    """What a transcript told the person, cleaned, and what they typed in it.

    Kept in ``cache_dir`` until the transcript changes; then it is read again, and only the
    messages that are new are judged.
    """
    path = Path(transcript)
    try:
        stat = path.stat()
    except OSError:
        return Told()
    folder = _data() / "read" if cache_dir is None else Path(cache_dir)
    target = folder / f"{_key(str(path))}.json"
    versions = [CACHE_VERSION, READER_VERSION, _judge_version(), bool(briefed)]
    stamp = [*versions, stat.st_size, stat.st_mtime_ns]
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
        if doc["stamp"] == stamp:
            return Told(
                tuple(
                    _told.Message(**{**m, "parts": tuple(Part(**p) for p in m["parts"])})
                    for m in doc["messages"]
                ),
                tuple(_told.Typed(**t) for t in doc["typed"]),
            )
        judged = doc["judged"] if doc["stamp"][2] == _judge_version() else {}
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        judged = {}

    from openloops.exchanges import exchanges, load_records

    #: A text's key to the text as judged, ``None`` when judging changed nothing.
    now: dict[str, str | None] = {}

    def remembered(text: str) -> str:
        key = _key(text)
        if key not in now:
            if key in judged:
                now[key] = judged[key]
            else:
                shown = clean(text)
                now[key] = None if shown == text else shown
        kept = now[key]
        return text if kept is None else kept

    found = exchanges(load_records(path))
    result = Told(
        _told.told(found, briefed=briefed, clean=remembered),
        _told.typed(found, briefed=briefed),
    )
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    kept = {
        "stamp": stamp,
        "judged": now,
        "messages": [asdict(m) for m in result.messages],
        "typed": [asdict(t) for t in result.typed],
    }
    replace(target, json.dumps(kept))
    return result


def name_of(home: str, session_id: str) -> str:
    """The name of a session's head, without its suffix: two homes never share one.

    >>> name_of("", "ab-1"), name_of("work", "ab-1")
    ('log-ab-1', 'log-work-ab-1')
    """
    from crowsnest.question_pages import page_name

    return PREFIX + page_name(home, session_id).removeprefix("session-")


def documents(
    row: Mapping,
    found: Told,
    asks: Sequence[_told.Ask],
    *,
    since: str,
) -> dict[str, dict]:
    """``{file name: document}`` for one session: its head, and a document for each day
    since ``since`` (an ISO time) that has a message.

    ``row`` is the session's roster row. The head holds the asks last made since then, and
    any still open however old; ``older`` counts the others that may still wait.
    """
    from crowsnest.live import shown_line

    name = name_of(str(row.get("home") or ""), str(row["session_id"]))
    recent = [m for m in found.messages if m.at >= since]
    kept = [a for a in asks if a.last >= since or a.state == _told.OPEN]
    log = _told.session_log(
        recent, kept, read_to=max((m.at for m in found.messages), default="")
    )
    typed = {t.id: t for t in found.typed}
    days: dict[str, list[dict]] = {}
    for message in log["messages"]:
        if message["answers"] and message["turn"] in typed:
            asked = typed[message["turn"]]
            message["asked"] = shown_line(asked.text, limit=MAX_ASKED)
            message["asked_at"] = asked.at
        days.setdefault(message["at"][:10], []).append(message)
    head = {
        "v": VERSION,
        "reader": log["reader"],
        "session": {
            key: str(row.get(key) or "")
            for key in ("session_id", "label", "home", "session_url")
        },
        "read_to": log["read_to"],
        "asks": log["asks"],
        "older": sum(a.state == _told.UNSURE and a.last < since for a in asks),
        "days": [
            {"day": day, "document": f"{name}.{day}{SUFFIX}", "messages": len(held)}
            for day, held in sorted(days.items(), reverse=True)
        ],
    }
    return {
        f"{name}{SUFFIX}": head,
        **{
            f"{name}.{day}{SUFFIX}": {"v": VERSION, "day": day, "messages": held}
            for day, held in days.items()
        },
    }


def write(
    made: Iterable[Mapping[str, Mapping]], *, root: str | Path | None = None
) -> dict:
    """Make ``root`` hold exactly the documents ``made`` (one mapping per session).

    A document that did not change is not rewritten, so sending the folder copies nothing
    for it. Returns ``{"documents": n, "removed": n}``.
    """
    folder = Path(dflt_root() if root is None else root).expanduser()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with one_at_a_time(folder):
        written = set()
        for each in made:
            for name, document in each.items():
                text = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
                replace(folder / name, text)
                written.add(name)
        removed = 0
        for stale in [*folder.glob(PATTERN), *folder.glob("*.tmp")]:
            if stale.name not in written:
                stale.unlink()
                removed += stale.suffix != ".tmp"
    return {"documents": len(written), "removed": removed}
