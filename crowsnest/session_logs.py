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

:func:`refresh` does it for every session, on a schedule: one that nothing changed for is
not worked out again, and a run that has used its time leaves the rest as it was for the
next one.

Seams, one keyword each: ``clean`` (the sanitiser), ``cache_dir`` and ``root`` (the two
folders), ``ref_state`` (what an issue has become).
"""

from __future__ import annotations

import hashlib
import inspect
import json
import time
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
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
    "refresh",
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
#: How many days of messages have documents, unless told.
DFLT_DAYS = 7
#: How long a run may read and judge before it leaves the rest for the next. The first one
#: judges every message there is, which takes minutes; the page is not kept waiting for it.
DFLT_SECONDS = 45.0
#: How long what was read of a transcript is kept once no session has it.
KEEP_READ_S = 7 * 24 * 3600.0
#: What :func:`refresh` remembers of the documents it made, beside what was read.
MADE = "made.json"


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
    made: Iterable[Mapping[str, Mapping]],
    *,
    keep: Container[str] = (),
    root: str | Path | None = None,
) -> dict:
    """Make ``root`` hold exactly the documents ``made`` (one mapping per session), and
    those it has of the sessions in ``keep`` (:func:`name_of`).

    A document that did not change is not rewritten, so sending the folder copies nothing
    for it. Returns ``{"documents": how many it holds, "removed": n}``.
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
        removed = held = 0
        for stale in [*folder.glob(PATTERN), *folder.glob("*.tmp")]:
            if stale.name in written or stale.name.split(".")[0] in keep:
                held += 1
                continue
            stale.unlink()
            removed += stale.suffix != ".tmp"
    return {"documents": held, "removed": removed}


@lru_cache(maxsize=1)
def _maker_version() -> str:
    """What makes the documents now: another version makes them all again."""
    from crowsnest import tellings

    here = [inspect.getsource(module) for module in (_told, tellings)]
    source = "".join([*here, Path(__file__).read_text(encoding="utf-8")])
    return _key(source)[:12]


def _known(states: Iterable[str], ref_state: Callable[[str], Mapping | None]) -> list:
    """What is known now of some issues, as far as an ask's state depends on it."""
    found = ((url, ref_state(url) or {}) for url in states)
    return [[url, s.get("state"), s.get("closed_at")] for url, s in found]


def refresh(
    rows: Iterable[Mapping],
    *,
    locate: Callable[[Mapping], Path | None],
    typed: Mapping[str, Sequence[_told.Typed]],
    briefed: Container[str] = (),
    ref_state: Callable[[str], Mapping | None] = lambda url: None,
    since: str = "",
    seconds: float = DFLT_SECONDS,
    root: str | Path | None = None,
    cache_dir: str | Path | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Make the documents of the sessions of ``rows``, and take away those of any other.

    ``locate`` says where a row's transcript is, ``typed`` what the person typed by session
    (:func:`crowsnest.tools.typed_by_session`), ``briefed`` which sessions another one
    started, ``since`` the first day to make (:data:`DFLT_DAYS` ago).

    A session is worked out again only when something it rests on changed: its transcript,
    what was typed in other sessions, what an issue it names has become, the day. After
    ``seconds`` no other session is begun: those are ``waiting``, and keep the documents they
    have. So does one that cannot be read, in ``failed``.
    """
    folder = _data() / "read" if cache_dir is None else Path(cache_dir)
    target = Path(dflt_root() if root is None else root).expanduser()
    if not since:
        since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - DFLT_DAYS * 86400))
    try:
        before = json.loads((folder / MADE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        before = {}
    before = before if isinstance(before, dict) else {}
    began = clock()
    made, stamps, transcripts = [], {}, set()
    kept, waiting, failed = set(), [], []
    all_typed = sorted(t.id for theirs in typed.values() for t in theirs)
    elsewhere = _key(json.dumps(all_typed))
    for row in rows:
        path = locate(row)
        if path is None:
            continue
        session = str(row["session_id"])
        name = name_of(str(row.get("home") or ""), session)
        transcripts.add(f"{_key(str(path))}.json")
        label = str(row.get("label") or session)
        old = before.get(name) or {}
        try:
            stat = Path(path).stat()
            stamp = [
                *(_maker_version(), _judge_version(), since, elsewhere),
                *(stat.st_size, stat.st_mtime_ns, session in briefed),
                *(str(row.get(key) or "") for key in ("label", "session_url")),
            ]
            if (
                old.get("stamp") == stamp
                and old.get("refs") == _known((u for u, *_ in old["refs"]), ref_state)
                and (target / f"{name}{SUFFIX}").is_file()
            ):
                kept.add(name)
                stamps[name] = old
                continue
            if clock() - began > seconds:
                waiting.append(label)
                kept.add(name)
                continue
            found = read(path, briefed=session in briefed, cache_dir=folder)
            others = [t for s, theirs in typed.items() if s != session for t in theirs]
            asks = _told.asks_of(
                found.messages,
                said=found.typed,
                said_elsewhere=others,
                ref_state=ref_state,
            )
            made.append(documents(row, found, asks, since=since))
            refs = sorted({url for ask in asks for url in ask.refs})
            stamps[name] = {"stamp": stamp, "refs": _known(refs, ref_state)}
        except Exception as exc:  # noqa: BLE001 -- one session's log costs no other
            failed.append(f"{label}: {type(exc).__name__}")
            kept.add(name)
    result = write(made, keep=kept, root=target)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    replace(folder / MADE, json.dumps(stamps))
    for file in folder.glob(f"*{SUFFIX}"):
        gone = file.name not in transcripts and file.name != MADE
        if gone and time.time() - file.stat().st_mtime > KEEP_READ_S:
            file.unlink(missing_ok=True)
    return {
        **result,
        "made": len(made),
        "unchanged": len(kept) - len(waiting) - len(failed),
        "waiting": len(waiting),
        "failed": failed,
    }
