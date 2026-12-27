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
import html as _html
import inspect
import json
import time
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from dataclasses import replace as replace_fields
from datetime import datetime, timedelta, timezone
from functools import cache, lru_cache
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
#: Hours before a session's last message in which an unanswered ask is surely open.
FRESH_H = 24
#: The most of a session's name.
MAX_LABEL = 80
#: What a head counts for each day: a page offers these as filters before it has the day.
KINDS = ("answers", "recap", "writeback")
#: How many days of messages have documents, unless told.
DFLT_DAYS = 7
#: How long a run may read and judge before it leaves the rest for the next. The first one
#: judges every message there is, which takes minutes; the page is not kept waiting for it.
DFLT_SECONDS = 45.0
#: How long what was read of a transcript is kept once no session has it.
KEEP_READ_S = 7 * 24 * 3600.0
#: What :func:`refresh` remembers of the documents it made, beside what was read.
MADE = "made.json"
#: The document that says when the logs were last looked at, and which are behind.
CHECKED = f"log-checked{SUFFIX}"
#: How many newly judged messages of one transcript are kept at a time.
SAVE_EVERY = 100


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
    import openloops.dashboard
    import openloops.egress

    from crowsnest import egress, live

    judges = (egress, live, openloops.egress, openloops.dashboard)
    source = "".join(map(inspect.getsource, judges))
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
                if len(now) % SAVE_EVERY == 0:  # a run that is stopped loses no more
                    part = {"stamp": [*versions, 0, 0], "judged": {**judged, **now}}
                    replace(target, json.dumps(part))
        kept = now[key]
        return text if kept is None else kept

    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    found = exchanges(load_records(path))
    result = Told(
        _told.told(found, briefed=briefed, clean=remembered),
        _told.typed(found, briefed=briefed),
    )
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


def _fresh_since(messages: Sequence[_told.Message]) -> str:
    """The time from which an ask that nothing answered is surely open: :data:`FRESH_H`
    before the session's last message. One made earlier, and not again since, was dropped
    by the session itself: it may have been done where no transcript shows it."""
    last = max((m.at for m in messages), default="")
    if not last:
        return ""
    ended = datetime.fromisoformat(last.replace("Z", "+00:00"))
    return (ended - timedelta(hours=FRESH_H)).isoformat().replace("+00:00", "Z")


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
    any that nothing answered however old; ``older`` counts the others that may still wait.
    """
    from openloops.dashboard import Sanitizer

    from crowsnest.live import shown_line

    name = name_of(str(row.get("home") or ""), str(row["session_id"]))
    recent = [m for m in found.messages if m.at >= since]
    fresh = _fresh_since(found.messages)
    # What was typed before `since` in the other sessions was not read: an ask older than
    # that may have been answered there.
    kept = [
        a
        if a.state != _told.OPEN or a.last >= max(since, fresh)
        else replace_fields(a, state=_told.UNSURE)
        for a in asks
        if a.last >= since or a.state == _told.OPEN
    ]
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
    dated = {
        day: _with_rev({"v": VERSION, "day": day, "messages": held})
        for day, held in days.items()
    }
    head = {
        "v": VERSION,
        "reader": log["reader"],
        "session": {
            "session_id": str(row["session_id"]),
            # a session's name can be a title made from what was said in it
            "label": shown_line(row.get("label") or "", limit=MAX_LABEL),
            "home": shown_line(row.get("home") or "", limit=MAX_LABEL),
            "session_url": _html.unescape(Sanitizer().url(row.get("session_url"))),
        },
        "read_to": log["read_to"],
        "since": since[:10],
        "asks": log["asks"],
        "older": sum(a.state == _told.UNSURE and a.last < since for a in asks),
        "days": [
            {
                "day": day,
                "document": f"{name}.{day}{SUFFIX}",
                "rev": dated[day]["rev"],
                "messages": len(held),
                "kinds": {k: sum(bool(m[k]) for m in held) for k in KINDS},
            }
            for day, held in sorted(days.items(), reverse=True)
        ],
    }
    return {
        f"{name}{SUFFIX}": _with_rev(head),
        **{f"{name}.{day}{SUFFIX}": document for day, document in dated.items()},
    }


def _with_rev(document: dict) -> dict:
    """``document`` with ``rev``, a mark of what it holds. The files of a log are sent one
    after the other: a day's ``rev`` stands in the head too, and the head's in
    :data:`CHECKED`, so a page can tell two that were not made in the same run."""
    return {**document, "rev": _key(_text(document))[:12]}


def _text(document: Mapping) -> str:
    """A document as it is written. One that no file could hold is an error here."""
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
    text.encode("utf-8")
    return text


def write(
    made: Iterable[Mapping[str, Mapping | str]],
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
                text = document if isinstance(document, str) else _text(document)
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


def _known(urls: Iterable[str], ref_state: Callable[[str], Mapping | None]) -> list:
    """What is known now of some issues, as far as an ask's state depends on it."""
    found = ((url, ref_state(url) or {}) for url in urls)
    return [[url, s.get("state"), s.get("closed_at")] for url, s in found]


def _elsewhere(typed: Mapping[str, Sequence[_told.Typed]]) -> Callable:
    """``replies -> a mark``: which texts typed in any session hold one of these replies. A
    session's log changes with those alone, and not with every word typed anywhere."""
    said = [(t.id, _told._norm(t.text)) for theirs in typed.values() for t in theirs]

    @cache
    def holding(reply: str) -> tuple[str, ...]:
        return tuple(sorted(id_ for id_, text in said if reply in text))

    return lambda replies: _key(json.dumps([holding(r) for r in sorted(replies)]))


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
    a reply it asked for typed in another session, what an issue it names has become, the
    day. After ``seconds`` no other session is begun: those are ``waiting``, keep the
    documents they have, and are the first of the next run. One session with a long history
    may take longer than that alone. One that cannot be read is in ``failed``, and keeps
    what it had.
    """
    folder = _data() / "read" if cache_dir is None else Path(cache_dir)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with one_at_a_time(folder):  # what was made and what is remembered of it are one
        return _refresh(
            list(rows),
            locate=locate,
            typed=typed,
            briefed=briefed,
            ref_state=lru_cache(maxsize=None)(ref_state),
            since=since
            or time.strftime("%Y-%m-%d", time.gmtime(time.time() - DFLT_DAYS * 86400)),
            until=clock() + seconds,
            target=Path(dflt_root() if root is None else root).expanduser(),
            folder=folder,
            clock=clock,
        )


def _refresh(
    rows, *, locate, typed, briefed, ref_state, since, until, target, folder, clock
) -> dict:
    try:
        before = json.loads((folder / MADE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        before = {}
    before = before if isinstance(before, dict) else {}
    elsewhere = _elsewhere(typed)
    made, stamps, transcripts, due = [], {}, set(), []
    kept, failed, unchanged = set(), [], 0

    def fail(label: str, name: str, exc: Exception) -> None:
        failed.append(f"{label}: {type(exc).__name__}")
        kept.add(name)

    for row in rows:
        path = locate(row)
        if path is None:
            continue
        name = name_of(str(row.get("home") or ""), str(row["session_id"]))
        transcripts.add(f"{_key(str(path))}.json")
        label = str(row.get("label") or row["session_id"])
        old = before.get(name) or {}
        try:
            stat = Path(path).stat()
            stamp = [
                *(_maker_version(), _judge_version(), since),
                *(stat.st_size, stat.st_mtime_ns, str(row["session_id"]) in briefed),
                *(_key(str(row.get(key) or "")) for key in ("label", "session_url")),
            ]
            if (
                old.get("stamp") == stamp
                and old.get("typed") == elsewhere(old["replies"])
                and old.get("refs") == _known((u for u, *_ in old["refs"]), ref_state)
                and (target / f"{name}{SUFFIX}").is_file()
            ):
                kept.add(name)
                stamps[name] = old
                unchanged += 1
            else:
                due.append((float(old.get("at") or 0), name, label, stamp, row, path))
        except Exception as exc:  # noqa: BLE001 -- one session's log costs no other
            fail(label, name, exc)
    waiting = 0
    # The one made longest ago first: a run that is cut short never leaves the same ones.
    for at, name, label, stamp, row, path in sorted(due, key=lambda d: d[:2]):
        if clock() > until:
            waiting += 1
            kept.add(name)
            stamps[name] = {"at": at, "rev": (before.get(name) or {}).get("rev", "")}
            continue
        session = str(row["session_id"])
        try:
            found = read(path, briefed=session in briefed, cache_dir=folder)
            others = [t for s, theirs in typed.items() if s != session for t in theirs]
            asks = _told.asks_of(
                found.messages,
                said=found.typed,
                said_elsewhere=others,
                ref_state=ref_state,
            )
            document = documents(row, found, asks, since=since)
            made.append({n: _text(d) for n, d in document.items()})
            replies = sorted({_told._norm(r) for ask in asks for r in ask.replies})
            stamps[name] = {
                "at": time.time(),
                "stamp": stamp,
                "rev": document[f"{name}{SUFFIX}"]["rev"],
                "replies": replies,
                "typed": elsewhere(replies),
                "refs": _known(sorted({u for a in asks for u in a.refs}), ref_state),
            }
        except Exception as exc:  # noqa: BLE001 -- as above
            fail(label, name, exc)
    # A log that did not change keeps its documents, so when it was looked at is said here:
    # a page can tell a quiet session from a log that nothing keeps up any more.
    behind = sorted(kept - {name for name, stamp in stamps.items() if "stamp" in stamp})
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    revs = {n: s["rev"] for n, s in sorted(stamps.items()) if s.get("rev")}
    checked = {"v": VERSION, "at": now, "behind": behind, "revs": revs}
    made.append({CHECKED: _text(checked)})
    result = write(made, keep=kept, root=target)
    replace(folder / MADE, json.dumps(stamps))
    for file in folder.glob(f"*{SUFFIX}"):
        gone = file.name not in transcripts and file.name != MADE
        if gone and time.time() - file.stat().st_mtime > KEEP_READ_S:
            file.unlink(missing_ok=True)
    return {
        **result,
        "made": len(made) - 1,
        "unchanged": unchanged,
        "waiting": waiting,
        "failed": failed,
    }
