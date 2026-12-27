"""A stream of what changed, so a monitor is told instead of made to poll.

A session that watches the others has two ways to learn something happened: read the
roster again and compare, or be handed the difference. This module is the second, and it
has two sources.

**The registry diff.** :func:`snapshot` takes the roster, :func:`diff` compares it with
the one before, and every change worth a line becomes one small dict: a session started
or exited, went from busy to idle (with its last words), or started waiting on its human
(with what for). Nothing here is notified by anyone; it is the same read-only files the
roster reads, at an interval a human would not notice. A busy session appending to its
transcript is *not* an event -- it is what busy means -- so a working session produces
silence until it stops.

**The hook log.** When the user has wired ``crowsnest hook`` onto Claude Code's ``Stop``
and ``Notification`` hooks (see :mod:`crowsnest.hook`), those two moments are *pushed*
into ``<data dir>/events.jsonl`` as they happen. :func:`tail_events` reads what has been
appended since the last tick and turns it into ``stopped`` and ``needs-you`` events. They
arrive a poll earlier than the registry can notice, and they carry the reason rather than
a guess at it -- so when a hook ``stopped`` and a polled ``idle`` describe the same turn
ending, the polled one is dropped and the hook's line is the one that is yielded. With no
hooks installed the file never appears and the stream is exactly the registry diff.

A session that waits on its person often ends each later turn with the same request. Such
an ``ask`` is told once: :mod:`crowsnest.repeats` says which, and when it is news again
(#810).

**The attention store.** A person can put an item off (:mod:`crowsnest.attention`'s
``later``) until a time, or until it changes. Nobody schedules that wake -- discussion
#51 is explicit that there is no cron for a snooze -- so :func:`attention_wakes` asks
the same pure :func:`crowsnest.attention.present` the static page and the console
already use, once a tick, for every item still in state ``later``. An item that
:func:`~crowsnest.attention.present` would no longer show as ``later`` (because its time
passed, or because it changed while ``on_change``) yields one ``woke`` event, exactly
once: the tick keeps what it has already announced in memory, so a restarted watcher
announcing a wake twice is acceptable, and announcing it never is not.

``crowsnest watch`` prints this stream one line per event, which is the shape Claude
Code's own ``Monitor`` tool consumes: each line becomes a notification in the watching
session's conversation.

>>> list(events(home='/nonexistent-dir-for-doctest', ticks=1, sleep=lambda s: None,
...             events_path='/nonexistent-dir-for-doctest/events.jsonl'))
[]
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from collections.abc import (
    Callable,
    Iterable,
    Iterator,
    Mapping,
    MutableMapping,
)
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from crowsnest.activity import Activity, read_activity
from crowsnest.cloudevent import unwrap
from crowsnest.hook import events_path as _events_path
from crowsnest.registry import LiveSession, live_sessions, pid_alive, shown_status
from crowsnest.repeats import SHOWN_LIMIT, ToldAsks

__all__ = [
    "DFLT_INTERVAL",
    "HOOK_KINDS",
    "KINDS",
    "LOUD_KINDS",
    "QUIET_NOTIFICATIONS",
    "WORKING",
    "attention_wakes",
    "diff",
    "events",
    "hook_event",
    "kinds_of",
    "line",
    "local_time",
    "selected",
    "snapshot",
    "tail_events",
    "tail_position",
]

#: Seconds between snapshots. A turn takes seconds to minutes; five seconds is invisible
#: to a human and two file listings per tick is nothing.
DFLT_INTERVAL = 5.0

#: How much of a session's last words an event carries. One line; the roster has the rest.
DETAIL_LIMIT = SHOWN_LIMIT

#: What a hook event is called in the stream. ``needs-you`` and ``stopped`` are named for
#: what the human should do about them, which is what the registry statuses are not.
HOOK_KINDS = {
    "notification": "needs-you",
    "stop": "stopped",
    "intent": "intent",
    "ask": "ask",
    # The published page is older than it should be (``page_stale``), or current again
    # (``page_fresh``): written by the courier's tick, which runs on its own schedule
    # and so can say that the publisher is late.
    "page_stale": "stale",
    "page_fresh": "fresh",
    # A PR opened or pushed collides with another open PR (``crowsnest.conflictwarn``,
    # #305). Not loud: the sessions concerned were told directly.
    "collision": "collision",
}

#: Notification types that are not a request. Claude Code sends ``idle_prompt`` when a
#: session has merely sat idle for a minute after finishing a turn -- which the ``stop``
#: event already said, with the last words. Streaming it as ``needs-you`` would wake the
#: watcher for nothing, several times an hour per session. Observed 2026-09-07.
QUIET_NOTIFICATIONS = frozenset({"idle_prompt"})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


#: The kinds that need the person. In a Markdown line the kind is bolded too, so a scan
#: catches "waiting" and "error" without reading the line.
LOUD_KINDS = frozenset(
    {"waiting", "error", "needs-you", "woke", "intent", "ask", "stale"}
)


#: Every kind :func:`events` yields: the registry diff's, the hook log's, and ``woke``.
KINDS = frozenset(
    {"started", "exited", "waiting", "busy", "shell", "idle", "error", "woke"}
    | set(HOOK_KINDS.values())
)

#: The kinds whose ``name`` is the session they are addressed *to*, not one that did
#: something: muting a lookout never drops these.
ADDRESSED_KINDS = frozenset({"intent", "ask"})

#: The kind of the line that says how many repeated asks were held back (#810). It comes
#: beside a line the watcher shows, or after hours without one, and no filter drops it: its count is given once.
HELD_KIND = "held"

#: The names a kind selection may use for a set of kinds. ``all`` selects nothing out.
KIND_GROUPS = {"loud": LOUD_KINDS, "all": KINDS}


def kinds_of(spec: str | Iterable[str] | None) -> frozenset[str] | None:
    """The kinds a selection names, or ``None`` for every kind.

    ``spec`` is a comma-separated string or a list of kinds (:data:`KINDS`) and group
    names (:data:`KIND_GROUPS`); empty, ``None`` or ``all`` select everything. A name
    that is neither raises ``ValueError``: a misspelt kind that silently matched nothing
    would mute the stream it was meant to tune (#141).

    >>> sorted(kinds_of('error, stopped'))
    ['error', 'stopped']
    >>> kinds_of('all') is None
    True
    """
    if spec is None:
        return None
    names = spec.split(",") if isinstance(spec, str) else list(spec)
    picked: set[str] = set()
    for name in (str(n).strip() for n in names):
        if not name:
            continue
        if name in KIND_GROUPS:
            picked |= KIND_GROUPS[name]
        elif name in KINDS:
            picked.add(name)
        else:
            raise ValueError(
                f"not a watch kind: {name!r}; use {', '.join(sorted(KIND_GROUPS))} or "
                f"any of {', '.join(sorted(KINDS))}"
            )
    return None if not picked or picked >= KINDS else frozenset(picked)


def selected(
    stream: Iterable[Mapping[str, Any]],
    *,
    kinds: frozenset[str] | None = None,
    mute: Iterable[str] = (),
    skip_ids: Iterable[str] = (),
    mute_lookouts: Iterable[str] = (),
) -> Iterator[Mapping[str, Any]]:
    """The events of ``stream`` whose kind is in ``kinds`` (``None``: all) and whose
    session is not muted.

    ``skip_ids`` are session ids whose events never pass: the watcher's own, since a line
    about the session that reads the stream wakes it, and answering ends a turn that emits
    the next line (#348).

    ``mute_lookouts`` are names muted the way ``mute`` mutes, except for the kinds that
    are addressed *to* a session (:data:`ADDRESSED_KINDS`): an intent or ask for a lookout
    names the lookout as its target, and dropping it would drop the very message the
    lookout reads the stream for (#397).

    A session is muted by its name, or by ``name@home`` for one home only. This is the
    watcher's filter kept as configuration rather than in a session's context, where a
    compaction loses it and a line-format change breaks a ``grep`` silently (#141).

    >>> stream = [{'kind': 'busy', 'name': 'a'}, {'kind': 'waiting', 'name': 'b'}]
    >>> [e['name'] for e in selected(stream, kinds=frozenset({'waiting'}))]
    ['b']
    """
    muted = frozenset(mute)
    lookouts = frozenset(mute_lookouts)
    skipped = frozenset(i for i in skip_ids if i)
    for event in stream:
        if isinstance(event, TickEnd):
            yield event  # not an event: where the stream stands
            continue
        if event.get("kind") == HELD_KIND:
            yield event
            continue
        if kinds is not None and event.get("kind") not in kinds:
            continue
        if event.get("session_id") in skipped:
            continue
        name, home = event.get("name", ""), event.get("home", "")
        if name in muted or (home and f"{name}@{home}" in muted):
            continue
        if event.get("kind") not in ADDRESSED_KINDS and (
            name in lookouts or (home and f"{name}@{home}" in lookouts)
        ):
            continue
        yield event


def local_time(stamp: str, *, now: datetime | None = None) -> str:
    """An ISO timestamp as local ``HH:MM``, with the date in front when it is not today's,
    or the raw value when it cannot be read.

    >>> local_time("not a time")
    'not a time'
    """
    try:
        then = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return stamp
    today = (datetime.now(timezone.utc) if now is None else now).astimezone().date()
    return then.strftime("%H:%M" if then.date() == today else "%Y-%m-%d %H:%M")


def line(event: Mapping[str, Any], *, plain: bool = False) -> str:
    """One event as the line a watcher relays.

    By default it is Markdown in the shape every message about a session takes: the
    event's own time in bold, the session's name in bold, a colon, then one line --
    ``**14:12** **sweep2-qh**: waiting (crowsnest) — Squash or rebase?``. The time is
    the event's ``at``, when it happened, never when it is printed; a name from another
    home reads ``name@home``; a kind in :data:`LOUD_KINDS` is bold as well. ``plain``
    gives the unformatted line the stream always printed
    (``14:12  waiting  sweep2-qh (crowsnest) — Squash or rebase?``). ``--json`` is
    neither: it prints the event itself.

    >>> event = {"at": "2026-09-28T14:12:00+00:00", "kind": "busy", "name": "x",
    ...          "project": "p", "home": "", "detail": ""}
    >>> line(event).endswith("** **x**: busy (p)")
    True
    """
    when = local_time(str(event.get("at") or ""))
    who = str(event.get("name") or "") + (
        f"@{event['home']}" if event.get("home") else ""
    )
    kind = shown_status(str(event.get("kind") or ""), short=plain)
    project = str(event.get("project") or "")
    detail = " ".join(str(event.get("detail") or "").split())  # one line, whatever came
    if plain:
        out = f"{when}  {kind:<8} {who} ({project})"
        return out + (f" — {detail}" if detail else "")
    said = f"**{kind}**" if kind in LOUD_KINDS else kind
    out = f"**{when}** **{who}**: {said} ({project})"
    return out + (f" — {detail}" if detail else "")


def _one_line(text: str, limit: int = DETAIL_LIMIT) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def session_key(session_id: str, home: str = "") -> str:
    """What a snapshot knows a session by: its id, and its home's name when it has one,
    since a synced home can hold a session that is live here too (#855). Two homes are
    told apart by their names alone, so each needs one of its own.

    >>> session_key("s1", "laptop"), session_key("s1")
    ('laptop/s1', 's1')
    """
    return f"{home}/{session_id}" if home else session_id


def by_key(found: Iterable[LiveSession]) -> dict[str, LiveSession]:
    """``found`` keyed by :func:`session_key`."""
    return {session_key(s.session_id, s.home): s for s in found}


def _new_keys(
    before: Mapping[str, LiveSession], after: Mapping[str, LiveSession]
) -> dict[str, str]:
    """``{key in before: key in after}`` of the sessions whose home got another name in
    between: one key of their id is gone, and one is new."""

    def only_in(some: Mapping[str, LiveSession], other: Mapping) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for key, s in some.items():
            if key not in other:
                found.setdefault(s.session_id, []).append(key)
        return found

    gone, new = only_in(before, after), only_in(after, before)
    return {
        keys[0]: new[sid][0]
        for sid, keys in gone.items()
        if len(keys) == len(new.get(sid, ())) == 1
    }


def rekeyed(
    before: Mapping[str, LiveSession], after: Mapping[str, LiveSession]
) -> dict[str, LiveSession]:
    """``before`` with the keys ``after`` knows the same sessions by: a home that got a
    name, or another one, is no reason to read all of its sessions as ended and begun."""
    moved = _new_keys(before, after)
    return {moved.get(key, key): s for key, s in before.items()}


def snapshot(
    *,
    home: str | Path | None = None,
    is_alive: Callable[[int], bool] = pid_alive,
    all_homes: bool = False,
    config: str | Path | None = None,
) -> dict[str, LiveSession]:
    """The live sessions right now, keyed by :func:`session_key`.

    With ``all_homes`` every configured home is read (see :mod:`crowsnest.config`), each
    with its own liveness rule, and every record carries its home's name.
    """
    if all_homes:
        from crowsnest.tools import sessions

        return by_key(sessions(all_homes=True, config=config))
    return by_key(live_sessions(home=home, is_alive=is_alive))


def _event(kind: str, session: LiveSession, detail: str) -> dict:
    return {
        "at": _now(),
        "kind": kind,
        "session_id": session.session_id,
        "name": session.label,
        "project": session.project,
        "home": session.home,
        "status": session.status,
        "waiting_for": session.waiting_for,
        "detail": _one_line(detail),
    }


def _status_detail(session: LiveSession, activity: Activity) -> str:
    """The one line that says what a status change means for the human."""
    if session.status == "waiting":
        cause = activity.pending_question or "; ".join(activity.in_flight)
        return " · ".join(p for p in (session.waiting_for, cause) if p)
    if session.status == "idle":
        if activity.errored:
            return "ended with an error: " + activity.last_assistant_text
        return activity.last_assistant_text or "(no final text in the tail)"
    if session.status == "busy":
        return "asked: " + activity.last_user_prompt if activity.last_user_prompt else ""
    return ""


#: Statuses that mean the same thing to a watcher: the session is working. ``shell`` is a
#: session busy with a background task (#561); one whose task wakes it flips between the
#: two often, and neither flip is news; a move in or out of the pair still is.
WORKING = ("busy", "shell")


def _same_state(before: str, after: str) -> bool:
    """Is this status change one a human would not want a line about?

    >>> _same_state('busy', 'shell'), _same_state('idle', 'shell')
    (True, False)
    """
    return before == after or (before in WORKING and after in WORKING)


def diff(
    before: dict[str, LiveSession],
    after: dict[str, LiveSession],
    *,
    activity: Callable[[LiveSession], Activity] = lambda s: read_activity(
        s.transcript, session_id=s.session_id
    ),
) -> list[dict]:
    """The events between two snapshots: started, exited, and every status change.

    A status change is reported under the *new* status as its kind (``idle``, ``busy``,
    ``waiting``), with the transcript tail read once to say what it means; an idle
    session whose last words were an error banner is reported as ``error`` instead.
    ``busy`` and ``shell`` count as one state -- see :data:`WORKING`.
    """
    found: list[dict] = []
    for key, cur in after.items():
        prev = before.get(key)
        if prev is None:
            found.append(_event("started", cur, f"{cur.kind or 'session'} in {cur.cwd}"))
            continue
        if _same_state(prev.status, cur.status):
            continue
        act = activity(cur)
        kind = "error" if cur.status == "idle" and act.errored else cur.status
        found.append(_event(kind, cur, _status_detail(cur, act)))
    for key, prev in before.items():
        if key not in after:
            found.append(_event("exited", prev, ""))
    return found


#: A file position: ``(inode, offset)``. The inode is carried because rotation replaces
#: the file rather than truncating it, and an offset alone cannot tell that apart.
Position = tuple[int, int]

_NOWHERE: Position = (-1, 0)


def tail_position(path: str | Path) -> Position:
    """Where a reader that wants only *new* lines should start: the end of the file now.

    >>> tail_position('/nonexistent-file-for-doctest')
    (-1, 0)
    """
    try:
        stat = Path(path).stat()
    except OSError:
        return _NOWHERE
    return (stat.st_ino, stat.st_size)


def _retired_with_inode(path: Path, inode: int) -> Path | None:
    """The retired log file that used to be ``path``: the one whose inode is ``inode``.

    ``hook.rotate`` renames the live file to ``<stem>-<stamp><suffix>`` beside it, so the
    inode a reader remembers now names a retired file (:func:`crowsnest.eventlog.files`).
    ``None`` when it was pruned by hand, or when the reader remembered nothing.
    """
    if inode < 0:
        return None
    from crowsnest import eventlog

    for candidate in eventlog.files(path):
        try:
            if candidate != path and candidate.stat().st_ino == inode:
                return candidate
        except OSError:
            continue
    return None


def tail_events(path: str | Path, position: Position) -> tuple[list[dict], Position]:
    """The JSON lines appended since ``position``, and where to resume.

    Three things can have happened to the file since the last read: it was rotated (a new
    inode), it was truncated (smaller than the offset), or it did not exist and now does.
    A truncated or new file is read from its beginning. A rotated one first finishes the
    file that was rotated away -- found among the retired files by its inode -- from the
    remembered offset to its end (#202: a line written between the last read and the
    rename must not be lost), then every retired file after it (#399), then reads the
    new file from its beginning, so no line is
    skipped and none is replayed. When the old file cannot be found (pruned), the new one
    is read from its beginning as before. A trailing fragment -- a line the writer has not
    finished -- is left for the next read, except in a retired file, which no one writes.
    """
    path = Path(path)
    inode, offset = position
    try:
        stream = path.open("rb")
    except FileNotFoundError:
        # between a rotation's rename and the next line there is no file: the place in
        # the one that was renamed is kept, or its last lines would never be read
        kept = _retired_with_inode(path, inode) is not None
        return [], (position if kept else _NOWHERE)
    except OSError:
        return [], position  # the log is there and could not be opened this once
    with stream:
        # the opened file's own inode, not the path's: a rotation may come in between
        stat = os.fstat(stream.fileno())
        carried: list[dict] = []
        if stat.st_ino != inode:
            carried = _retired_since(path, inode, offset, until=stat.st_ino)
            offset = 0
        elif stat.st_size < offset:
            offset = 0
        try:
            stream.seek(offset)
            data = stream.read()
        except OSError:
            return carried, (stat.st_ino, offset)
    consumed = data.rfind(b"\n") + 1
    return carried + _json_lines(data[:consumed]), (stat.st_ino, offset + consumed)


def _retired_since(path: Path, inode: int, offset: int, *, until: int) -> list[dict]:
    """The records of the file that was rotated away with ``inode``, from ``offset`` on,
    and of every file retired after it (two rotations between reads, #399), whole; up to
    the one whose inode is ``until``, which the caller reads itself: a rotation may have
    retired that one too since it was opened."""
    old = _retired_with_inode(path, inode)
    if old is None:
        return []
    from crowsnest import eventlog

    ordered = eventlog.files(path)
    after = ordered[ordered.index(old) :] if old in ordered else [old]
    records: list[dict] = []
    # never the live file, even one that was not the live one a moment ago: its place is
    # the caller's to keep
    for n, retired in enumerate(f for f in after if f != path):
        try:
            with retired.open("rb") as stream:
                if os.fstat(stream.fileno()).st_ino == until:
                    break
                if n == 0:
                    stream.seek(offset)
                records += _json_lines(stream.read())
        except OSError:
            continue
    return records


def _json_lines(data: bytes) -> list[dict]:
    records = []
    for line in data.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(unwrap(record))
    return records


def hook_event(record: dict) -> dict | None:
    """One line of the hook log as an event, or ``None`` for an event kind we do not stream.

    The keys are the registry events' keys, so a consumer needs one shape. ``status`` is
    empty because a hook says what *happened*, not what the session is now; a
    notification's kind (``permission_prompt``, ``idle_prompt``, ...) is what it waits
    for, so it goes in ``waiting_for``.

    A notification whose type is in :data:`QUIET_NOTIFICATIONS` is not streamed either:
    it is Claude Code noticing a session is idle, not the session asking for anything.

    >>> hook_event({'event': 'stop', 'name': 'lookout', 'detail': 'Merged.'})['kind']
    'stopped'
    >>> hook_event({'event': 'session-start'}) is None
    True
    >>> hook_event({'event': 'notification', 'notification_type': 'idle_prompt'}) is None
    True
    >>> hook_event({'event': 'notification', 'notification_type': 'permission_prompt'})['kind']
    'needs-you'
    """
    kind = HOOK_KINDS.get(str(record.get("event") or "").lower())
    if kind is None:
        return None
    if kind == "needs-you" and record.get("notification_type") in QUIET_NOTIFICATIONS:
        return None
    detail = _one_line(str(record.get("detail") or ""))
    if kind == "intent" and detail.endswith("…"):
        detail += _where_whole(str(record.get("intent") or ""))
    return {
        "at": str(record.get("at") or _now()),
        "kind": kind,
        "session_id": str(record.get("session_id") or ""),
        "name": str(record.get("name") or ""),
        "project": str(record.get("project") or ""),
        "status": "",
        "waiting_for": str(record.get("notification_type") or ""),
        "detail": detail,
    }


def _where_whole(intent: str) -> str:
    """What a clipped intent line ends with: the command that prints all of it (#830).

    >>> _where_whole('20260101120000-ab12cd34'), _where_whole('x; rm y')
    (' (whole: `crowsnest intent show 20260101120000-ab12cd34`)', '')
    """
    from crowsnest.courier import DOC_ID

    if intent.startswith("-") or not DOC_ID.fullmatch(intent):
        return ""  # an option, or no id at all
    return f" (whole: `crowsnest intent show {intent}`)"


def _held_event(held: str) -> dict:
    """The event that says which repeated asks were not told (``held``: "docs 3")."""
    return {
        "at": _now(),
        "kind": HELD_KIND,
        "session_id": "",
        "name": "crowsnest",
        "project": "repeated asks",
        "status": "",
        "waiting_for": "",
        "detail": _one_line(f"said again, told once already: {held}"),
    }


def _attention_row(
    doc: Mapping,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    row_context=None,
) -> dict | None:
    """The row :func:`crowsnest.tools.report` would show for ``doc``'s session, or
    ``None`` when it has no ``session_id`` on record (:func:`crowsnest.tools._attend`
    keeps one in ``ext`` for exactly this) or that session is no longer live.

    ``row_context`` builds it (:class:`crowsnest.rows.RowContext`), and must be the one the
    verbs were given (#74, #78).
    """
    from crowsnest.rows import dflt_row_context

    ext = doc.get("ext")
    session_id = str(ext.get("session_id") or "") if isinstance(ext, Mapping) else ""
    if not session_id:
        return None
    ctx = dflt_row_context(config=config) if row_context is None else row_context
    try:
        return ctx.row(session_id, home=home, all_homes=all_homes, config=config)
    except KeyError:
        return None


def _woke_event(row: Mapping, record) -> dict:
    verdict = row.get("verdict")
    verdict = verdict if isinstance(verdict, Mapping) else {}
    group = str(verdict.get("group") or "")
    plan = record.later.plan if record.later is not None else ""
    return {
        "at": _now(),
        "kind": "woke",
        "session_id": str(row.get("session_id") or ""),
        "name": str(row.get("label") or row.get("name") or ""),
        "project": str(row.get("project") or ""),
        "home": str(row.get("home") or ""),
        "status": str(row.get("status") or ""),
        "waiting_for": group,
        "detail": _one_line(plan or str(verdict.get("reason") or "")),
        "group": group,
    }


def attention_wakes(
    *,
    store: MutableMapping[str, dict] | None = None,
    row_of: Callable[[Mapping], Mapping | None] | None = None,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    announced: set[str] | None = None,
    now: datetime | None = None,
    row_context=None,
) -> list[dict]:
    """One ``woke`` event per attention item that just left ``later``.

    Every item still in state ``later`` is re-read through :func:`crowsnest.attention.present`,
    the same pure function the static page and the console use, with the item's *current*
    revision -- ``row_of`` is how that row is rebuilt from the document alone, called as
    ``row_of(doc, home=, all_homes=, config=, row_context=)`` so a replacement can build it
    the way the verbs did (default :func:`_attention_row`; a test hands a synthetic row
    instead of a live session). An
    item :func:`~crowsnest.attention.present` no longer shows as ``later`` -- its time
    passed, or it changed while ``on_change`` -- has woken; one that a prior call already
    announced is not repeated. ``announced`` is that bookkeeping, kept by the caller
    across ticks (:func:`events` keeps its own); a fresh one announces every already-woken
    item once, which is the same acceptable-not-silent choice :func:`events` makes for a
    restarted watcher.

    ``row_context`` builds the default row and takes every revision
    (:class:`crowsnest.rows.RowContext`; by default the config file's). Like the report's,
    it must be the one the verbs were given: a row built or hashed any other way reads as
    changed, and wakes on the first tick (#74, #78).
    """
    from crowsnest import attention as _attention
    from crowsnest.rows import dflt_row_context

    store = _attention.dflt_store() if store is None else store
    ctx = dflt_row_context(config=config) if row_context is None else row_context
    # A replacement is handed the context too, so it can build the row as the verbs did.
    fetch = _attention_row if row_of is None else row_of
    seen = set() if announced is None else announced
    found: list[dict] = []
    for item in list(store):
        try:
            doc = _attention.read_doc(item, store=store)
            record = None if doc is None else _attention.Record.from_dict(doc)
        except ValueError:
            continue
        if record is None or record.state != _attention.LATER:
            seen.discard(item)
            continue
        row = fetch(doc, home=home, all_homes=all_homes, config=config, row_context=ctx)
        if row is None:
            continue
        rev = ctx.rev(row)
        if _attention.present(rev, record, now=now) == _attention.LATER:
            continue
        if item not in seen:
            seen.add(item)
            found.append(_woke_event(row, record))
    return found


def read_patterns(path: str | Path) -> tuple[str, ...]:
    """The patterns of a pattern file: one ``re`` per line, blank lines and lines
    starting with ``#`` skipped. Raises ``ValueError`` naming a pattern that does not
    compile, and ``OSError`` for a file that cannot be read.

    >>> import tempfile, os
    >>> with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
    ...     _ = f.write("# quiet ones\\n\\n\\\\*\\\\*idle\\\\*\\\\*\\n")
    >>> read_patterns(f.name)
    ('\\\\*\\\\*idle\\\\*\\\\*',)
    >>> os.unlink(f.name)
    """
    found = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        pattern = raw.strip()
        if not pattern or pattern.startswith("#"):
            continue
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"{path}: pattern {pattern!r}: {exc}") from None
        found.append(pattern)
    return tuple(found)


def line_filter(
    *, drop: Iterable[str] = (), keep: Iterable[str] = ()
) -> Callable[[str], bool]:
    """Does a printed line pass: no ``drop`` pattern matches it, and one ``keep``
    pattern does when any is given (#627).

    >>> passes = line_filter(drop=[r"\\*\\*idle\\*\\*"], keep=[r"waiting|error"])
    >>> passes("**14:12** **x**: waiting"), passes("**14:12** **x**: **idle** waiting")
    (True, False)
    >>> passes("**14:12** **x**: busy")
    False
    """
    dropped = [re.compile(p) for p in drop]
    kept = [re.compile(p) for p in keep]

    def passes(line: str) -> bool:
        if any(p.search(line) for p in dropped):
            return False
        return not kept or any(p.search(line) for p in kept)

    return passes


#: A ``--once`` cursor older than this is not resumed (#627): a lookout away a day is not
#: handed a day of lines at once, and starts from a fresh baseline as ``watch`` always did.
CURSOR_MAX_AGE_S = 24 * 3600

#: The version a cursor document is written with, and those that are resumed. Version 1
#: knew a session by its id alone, so its watch of several homes held one of two sessions
#: that share an id (#855): the other reads as started.
CURSOR_VERSION = 2
_RESUMED_VERSIONS = (1, CURSOR_VERSION)


@dataclass(frozen=True)
class TickEnd:
    """Where :func:`events` stands after a tick, yielded only with ``tick_ends``: every
    event of the tick came before it, and ``state`` resumes the stream after them
    (``events(resume=state)``), in this process or another (#627)."""

    state: dict


def cursor_path(key: str) -> Path:
    """Where the ``--once`` cursor named ``key`` is kept: one JSON file under the data
    dir's ``watch/cursors/``, its name made safe.

    >>> cursor_path("a/b c").name
    'a_b_c.json'
    """
    from crowsnest.paths import data_dir

    safe = re.sub(r"[^\w.-]", "_", key)[:120].strip(".") or "default"
    return data_dir() / "watch" / "cursors" / f"{safe}.json"


def cursor_scope(home: str | Path | None, all_homes: bool) -> str:
    """What a cursor's snapshot covers: a cursor of one scope read by a watch of another
    would report every session of the difference as started or exited (#627's review).

    >>> cursor_scope(None, True), cursor_scope(None, False)
    ('all', 'home:')
    """
    return "all" if all_homes else f"home:{home or ''}"


def read_cursor(
    path: str | Path,
    *,
    scope: str | None = None,
    max_age: float = CURSOR_MAX_AGE_S,
    now: float | None = None,
) -> dict | None:
    """The cursor at ``path``, or ``None`` when there is none, it cannot be read, it is
    of another version or (given ``scope``) another scope, or it is older than
    ``max_age`` seconds."""
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
        # a cursor unchanged since it was written is only touched (#627's review)
        at = max(float(state["at"]), Path(path).stat().st_mtime)
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if not isinstance(state, dict) or state.get("v") not in _RESUMED_VERSIONS:
        return None
    if scope is not None and state.get("scope") != scope:
        return None
    if (time.time() if now is None else now) - at > max_age:
        return None
    return state


def held_over(path: str | Path, *, scope: str | None = None) -> dict | None:
    """What a cursor too old to go on from still has to say: the repeats it held back
    (``asked``), for :func:`events`, which then starts fresh and tells how many there were
    (#823). ``None`` where there is no such cursor, or it held none."""
    held = _only_held(read_cursor(path, scope=scope, max_age=float("inf")))
    return {"asked": held} if held else None


def _only_held(state) -> dict:
    """Of a cursor's ``asked`` only the repeats held back, not the asks told: those hold a
    repeat back only where every turn since was read."""
    asked = state.get("asked") if isinstance(state, Mapping) else None
    held = asked.get("held") if isinstance(asked, Mapping) else None
    return {"held": held} if held else {}


def hold_cursor(path: str | Path, *, session_pid: int = 0, scope: str = ""):
    """Hold the cursor at ``path`` for this process: an open file locked for writing,
    holding this process's pid, that of the session it watches for and what it watches
    (:func:`cursor_scope`), or ``None`` when
    another process holds it (:func:`cursor_holder` names it). Two ``--once`` runs on one
    cursor would each wake their session for every line, and each exit would start one
    more run. Where there is no ``fcntl`` (Windows), nothing is held and the file is
    returned."""
    import os

    held = _locked(path)
    if held is None or not _HOLDS:
        return held
    held.seek(0)
    held.truncate()
    held.write(f"{os.getpid()} {session_pid or 0} {scope}".rstrip())
    held.flush()
    return held


try:
    import fcntl as _fcntl
except ImportError:  # Windows
    _fcntl = None
#: Whether a cursor can be held here at all.
_HOLDS = _fcntl is not None


def _locked(path: str | Path, *, tries: int = 5):
    """The lock file of the cursor at ``path``, open and locked, or ``None`` when another
    process has it. A lock file removed between its opening and its locking
    (:func:`prune_cursors`) is opened again: a lock on a file no longer there holds
    nothing (#701's review)."""
    import os

    lock = _lock_path(path)
    lock.parent.mkdir(parents=True, exist_ok=True)
    for left in reversed(range(tries)):
        held = open(lock, "a+", encoding="utf-8")  # noqa: SIM115
        if not _HOLDS:
            return held
        try:
            _fcntl.flock(held, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
            if os.path.samestat(os.fstat(held.fileno()), os.stat(lock)):
                return held
        except FileNotFoundError:
            pass  # removed since it was opened: open the new one
        except OSError:
            # a long-unused lock may be in the hands of a prune, for a moment only
            if not left or not _unused(lock):
                held.close()
                return None
            time.sleep(0.05)
        held.close()
    return None


def is_held(path: str | Path) -> bool:
    """Does a run hold the cursor at ``path`` now? Never, where nothing can be held."""
    if not _HOLDS or not _lock_path(path).exists():
        return False
    held = _locked(path, tries=1)
    if held is None:
        return True
    held.close()
    return False


def cursor_holder(path: str | Path) -> int:
    """The pid of the run holding the cursor at ``path``, as it wrote it; 0 if unknown."""
    return _holder(path)[0]


def _holder(path: str | Path) -> tuple[int, int, str]:
    """``(run's pid, its session's pid, its scope)`` from the lock file; 0 and ``""``
    for what it does not say."""
    try:
        said = _lock_path(path).read_text(encoding="utf-8").split(maxsplit=2)
        return (
            int(said[0]),
            int(said[1]) if len(said) > 1 else 0,
            said[2].strip() if len(said) > 2 else "",
        )
    except (OSError, ValueError, IndexError):
        return 0, 0, ""


def live_here(home: str | Path | None) -> list[LiveSession]:
    """The sessions alive in ``home``; none when they cannot be read."""
    try:
        return live_sessions(home=home)
    except OSError:
        return []


@dataclass(frozen=True)
class PickedCursor:
    """What :func:`pick_cursor` chose: the cursor to keep (``path``), the state to start
    from (``resume``), and the cursor another run of this session holds (``busy``)."""

    path: Path
    resume: dict | None = None
    busy: Path | None = None


def pick_cursor(
    named: Path,
    own: Path,
    *,
    session_id: str,
    session_pid: int,
    scope: str,
    live: Iterable[LiveSession] = (),
) -> PickedCursor:
    """The cursor a session's ``--once`` run keeps, and the one it goes on from (#701).

    Every cursor says whose it is (:func:`owned`), and that decides, never who holds it
    at this instant: a ``--once`` run lets go of its cursor after every event, so two
    sessions of one name (#42) would otherwise take each other's and lose lines. ``live``
    are the home's sessions. A cursor is a live session's when it has that session's id,
    or its process (pid and start time) under an id no longer live (a ``/clear``).

    * A run already watches this ``scope`` for this session: ``busy`` is its cursor. One
      started with a cursor the person named (``--cursor``) is a watch of its own: it
      says no session, and neither blocks this one nor is gone on from.
    * It keeps ``named``, the cursor of its name, which its next life under that name
      finds again; but ``own``, one by its id, when ``named`` is another live session's,
      and it stays on that one while it is resumable.
    * It goes on from the newest of its own cursors of this scope, whatever its name was
      then, else from ``named`` when that is nobody else's (a session started again).
    """
    alive = [s for s in live if s.session_id]
    ids = {s.session_id for s in alive} | {session_id} - {""}
    by_process = {(s.pid, s.proc_start): s.session_id for s in alive if s.proc_start}
    by_pid = {s.pid: s.session_id for s in alive}
    if session_pid and session_id:
        by_pid[session_pid] = session_id

    says = {path: _said(path) for path in named.parent.glob("*.json")}

    def owner(path: Path) -> str:
        """The live session's id ``path`` is kept for, or ``""``."""
        said = says.get(path, {})
        sid = str(said.get("session") or "")
        process = said.get("session_pid"), said.get("session_start")
        return sid if sid in ids else by_process.get(process, "")

    mine = []
    for path in says if session_id else ():
        if owner(path) == session_id and says[path].get("scope") == scope:
            with contextlib.suppress(OSError):
                mine.append((path.stat().st_mtime, path))
    # told by the lock, since a run writes its cursor at the end of its first tick only
    for lock in named.parent.glob(".*.json.lock") if session_id else ():
        path = lock.with_name(lock.name[1 : -len(".lock")])
        _, watched_for, watched = _holder(path)
        if (
            by_pid.get(watched_for) == session_id
            and (watched == scope or path in (named, own))
            and is_held(path)
        ):
            return PickedCursor(path, busy=path)

    def anothers() -> bool:
        holder = by_pid.get(_holder(named)[1], "") if is_held(named) else ""
        return bool({owner(named), holder} - {"", session_id})

    resume, newest = None, None
    for _, path in sorted(mine, reverse=True):
        resume = read_cursor(path, scope=scope)
        if resume is not None:
            newest = path
            break
    if newest == own or (session_id and anothers()):
        return PickedCursor(own, resume=resume)
    return PickedCursor(named, resume=resume or read_cursor(named, scope=scope))


def leave_place(
    path: Path,
    *,
    session_id: str,
    session_pid: int,
    path_of: Callable[[str], Path],
    live: Iterable[LiveSession] = (),
) -> None:
    """Before this session goes on from the cursor at ``path``, keep the place of the
    session it was of, under that one's id (``path_of``), as old as it is: revived, that
    session goes on from its own place, not from where this one got to (#743)."""
    said = _said(path)
    before = said.get("session")
    if not (isinstance(before, str) and before) or before == session_id:
        return
    start = next((s.proc_start for s in live if s.pid == session_pid), "")
    if (said.get("session_pid"), said.get("session_start")) == (session_pid, start):
        return  # a /clear: the same session, under a new id
    target = path_of(before)
    if target == path:
        return
    try:
        # held, so that it never writes over what that session, just revived, keeps; its
        # lock file is also what an old cursor is found and removed by
        if (lock := _locked(target, tries=1)) is None:
            return
        with lock:
            at = path.stat().st_mtime
            if not target.exists() or target.stat().st_mtime < at:
                write_cursor(target, said)
                os.utime(target, (at, at))
    except OSError:
        return  # a place not kept is what it was before


def owned(
    state: Mapping,
    *,
    session_id: str,
    session_pid: int,
    live: Iterable[LiveSession] = (),
) -> dict:
    """``state`` marked as the cursor of that session: its id, and its process."""
    start = next((s.proc_start for s in live if s.pid == session_pid), "")
    mark = {"session_pid": session_pid, "session_start": start}
    return {**state, "session": session_id, **mark}


def last_ran(session: LiveSession, *, folder: str | Path | None = None) -> float:
    """When a ``watch --once`` of that session last ran, by the cursor it writes or touches at
    every tick; 0 when none did. A run can start and end between two looks at the process
    table. The process is matched too: a ``/clear`` gives the session another id."""
    process = (session.pid, session.proc_start)
    times = [0.0]
    for path in Path(folder or cursor_path("any").parent).glob("*.json"):
        said = _said(path)
        same = (said.get("session_pid"), said.get("session_start")) == process
        if said.get("session") == session.session_id or (same and session.proc_start):
            with contextlib.suppress(OSError):
                times.append(path.stat().st_mtime)
    return max(times)


def _said(path: Path) -> dict:
    """A cursor document as it is, whatever its age; ``{}`` when it cannot be read."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


#: How long an unused cursor and its lock file are kept: well past
#: :data:`CURSOR_MAX_AGE_S`, after which no run resumes one.
CURSOR_KEEP_S = 7 * 24 * 3600


def _unused(*paths: Path, now: float | None = None) -> bool:
    """Has nothing written any of ``paths`` for :data:`CURSOR_KEEP_S`?"""
    now = time.time() if now is None else now
    try:
        times = [p.stat().st_mtime for p in paths if p.exists()]
    except OSError:
        return False
    return bool(times) and now - max(times) > CURSOR_KEEP_S


def prune_cursors(folder: str | Path, *, now: float | None = None) -> int:
    """Remove the cursors nothing has written for :data:`CURSOR_KEEP_S`, with their lock
    files, unless a run holds them; how many files went (#701: a key that falls back to
    the session id left two files a session)."""
    gone = 0
    for lock in Path(folder).glob(".*.json.lock"):
        cursor = lock.with_name(lock.name[1 : -len(".lock")])
        if not _unused(lock, cursor, now=now):
            continue
        held = _locked(cursor, tries=1)  # says nothing in it: a prune watches nothing
        if held is None:
            continue
        if not _HOLDS:
            held.close()  # Windows does not remove an open file
        for path in (cursor, lock):
            with contextlib.suppress(OSError):
                path.unlink()
                gone += 1
        held.close()
    return gone


def _lock_path(path: str | Path) -> Path:
    target = Path(path)
    return target.with_name(f".{target.name}.lock")


def orphaned(
    *, parent: int, session_pid: int, is_alive: Callable[[int], bool] = pid_alive
) -> bool:
    """Has a ``--once`` run lost the session it watches for? Its parent changed (it was
    re-parented), or the session's process is gone. Such a run would hold the cursor
    against the session's next life and print to an output file nobody reads (#627's
    review), so it ends at its next tick, without writing the cursor.

    >>> import os
    >>> orphaned(parent=os.getppid(), session_pid=0)
    False
    """
    import os

    if os.getppid() != parent:
        return True
    return bool(session_pid) and not is_alive(session_pid)


def write_cursor(path: str | Path, state: Mapping) -> None:
    """Keep ``state`` at ``path`` whole or not at all (a temporary file replaced into
    place), readable by this user only."""
    import os

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(state, out)
        os.replace(temp, target)
    except BaseException:  # a full disk: each run would leave one more
        with contextlib.suppress(OSError):
            temp.unlink()
        raise


def _cursor_state(
    *,
    position: Position,
    before: Mapping[str, LiveSession],
    announced,
    woken,
    asked,
    scope,
) -> dict:
    return {
        "v": CURSOR_VERSION,
        "scope": scope,
        "at": time.time(),
        "position": list(position),
        "before": {key: asdict(s) for key, s in before.items()},
        "announced": sorted(announced),
        "woken": sorted(woken),
        "asked": asked,
    }


def _resumed(state: Mapping) -> tuple[Position, dict, set, set, ToldAsks] | None:
    """``(position, before, announced, woken, asked)`` from a cursor, ``None`` when it does not
    read as one."""
    try:
        ino, offset = state["position"]
        before = by_key(LiveSession(**row) for row in state["before"].values())
        return (
            (int(ino), int(offset)),
            before,
            {str(x) for x in state.get("announced", ())},
            {str(x) for x in state.get("woken", ())},
            ToldAsks(state.get("asked")),
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _waiting_again(
    before: Mapping[str, LiveSession], after: Mapping[str, LiveSession]
) -> set[str]:
    """The keys of the sessions that waited at both snapshots, but not for the same thing:
    the wait they are in began later than the one before (it was answered in between)."""
    return {
        key
        for key, cur in after.items()
        if (prev := before.get(key)) is not None
        and prev.status == cur.status == "waiting"
        and (cur.status_since or 0) > (prev.status_since or 0) > 0
    }


def _keys_of_hook(
    session_id: str,
    live: Mapping[str, LiveSession],
    *,
    config: str | Path | None = None,
    waits: bool = True,
) -> set[str]:
    """The keys in ``live`` of the session a hook's event is about. The event names no
    home: it is this machine's own, so a copy from another machine is not meant when the
    id is live here too, nor, for an event of one that ``waits``, one that does not when
    another does. A session not listed yet goes by its bare id."""
    found = {key: s for key, s in live.items() if s.session_id == session_id}
    if len(found) > 1:
        from crowsnest.switchboard import Refused
        from crowsnest.tools import _elsewhere

        def here(session: LiveSession) -> bool:
            try:
                return not _elsewhere(session, config=config)
            except Refused:  # two homes of one name: which is far cannot be told
                return True

        found = {key: s for key, s in found.items() if here(s)} or found
        if waits:
            found = {k: s for k, s in found.items() if s.status == "waiting"} or found
    return set(found) or {session_id}


def events(
    *,
    interval: float = DFLT_INTERVAL,
    home: str | Path | None = None,
    is_alive: Callable[[int], bool] = pid_alive,
    sleep: Callable[[float], None] = time.sleep,
    ticks: int | None = None,
    events_path: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    attention_store: MutableMapping[str, dict] | None = None,
    row_context=None,
    resume: Mapping | None = None,
    tick_ends: bool = False,
    shows: Callable[[dict], bool] = lambda event: True,
) -> Iterator[dict]:
    """Yield one dict per change, forever -- or for ``ticks`` snapshots when given.

    ``all_homes`` watches every configured home at once; registry events then carry the
    home's name. Hook events come from this machine's own hook log and carry none.
    ``row_context`` reaches :func:`attention_wakes` (:class:`crowsnest.rows.RowContext`),
    and must be the one the attention verbs were given. By default it is the config
    file's, read once when the stream starts.

    The first snapshot is the baseline and yields nothing, and the hook log is opened at
    its end: a monitor that starts up is not told about forty sessions that were already
    there, nor about yesterday's events. ``sleep`` and ``ticks`` exist so a test can drive
    the loop; nothing else should pass them.

    ``resume`` (a :class:`TickEnd`'s ``state``, kept by :func:`write_cursor`) starts where
    an earlier stream stopped instead (#627): its snapshot is the baseline and the hook
    log is read from its position, so what changed in between is told, and an item it
    already woke for is not woken again. One that does not read as a cursor is a fresh
    start, which still says how many repeats its ``asked`` held back (:func:`held_over`)
    and holds none back for them: what was said since is not read. ``tick_ends`` yields a
    :class:`TickEnd` after each tick's events.

    An ask a session only repeats, told nothing in between, is told once
    (:class:`crowsnest.repeats.ToldAsks`, #810). ``shows`` says whether the caller shows an
    event: an ask its filters drop was not told, so it holds none back. The next tick that
    has an event to show, whatever it is, ends with one of kind :data:`HELD_KIND` that
    says how many repeats were held back and of which sessions; without any, it comes by
    itself once such an ask stood for :data:`crowsnest.repeats.REPEAT_WINDOW_S`.
    """
    from crowsnest.rows import dflt_row_context

    log = _events_path(events_path)
    ctx = dflt_row_context(config=config) if row_context is None else row_context
    # Sessions whose current wait already has a line: the registry's `waiting` and the
    # hook's `needs-you` describe one episode, seconds apart, and one line is enough (#141).
    announced: set[str] = set()
    woken: set[str] = set()
    asked = ToldAsks(_only_held(resume))
    found = _resumed(resume) if resume else None
    if found is None:
        before = snapshot(
            home=home, is_alive=is_alive, all_homes=all_homes, config=config
        )
        position = tail_position(log)
    else:
        position, before, announced, woken, asked = found
    woke = False

    def told(event: dict) -> dict:
        nonlocal woke
        woke = woke or shows(event)
        return event

    taken = 0
    while ticks is None or taken < ticks:
        sleep(interval)
        woke = False
        records, position = tail_events(log, position)
        pushed = []
        for record in records:
            if record.get("event") == "stop":
                asked.turn_ended(record)
            event = hook_event(record)
            if not event:
                continue
            if event["kind"] == "ask" and asked.is_repeat(record, shown=shows(event)):
                continue
            pushed.append(event)
        this_tick: set[str] = set()
        after = snapshot(home=home, is_alive=is_alive, all_homes=all_homes, config=config)
        moved = _new_keys(before, after)
        before = {moved.get(key, key): s for key, s in before.items()}
        # told before its home had this name, or before it was listed: by its bare id
        announced = {
            key
            for told_as in announced
            for key in (
                {moved.get(told_as, told_as)}
                if told_as in after or told_as in moved or "/" in told_as
                else _keys_of_hook(told_as, after, config=config)
            )
        }
        again = _waiting_again(before, after)
        announced -= again
        stopped: set[str] = set()
        for event in pushed:
            if event["kind"] in ("needs-you", "stopped"):
                waits = event["kind"] == "needs-you"
                keys = _keys_of_hook(
                    event["session_id"], after, config=config, waits=waits
                )
            if event["kind"] == "stopped":
                stopped |= keys
            if event["kind"] == "needs-you":
                if keys & announced:
                    continue
                this_tick |= keys
                announced |= keys
            yield told(event)
        was = {**before, **{key: replace(before[key], status="") for key in again}}
        for event in diff(was, after):
            key = session_key(event["session_id"], event["home"])
            # A hook already said this turn ended, and said why. One line, not two.
            if event["kind"] == "idle" and key in stopped:
                continue
            if event["kind"] == "waiting":
                if {key, event["session_id"]} & announced:
                    continue
                announced.add(key)
            yield told(event)
        # A wait ends when the registry leaves `waiting`; a hook's line keeps its mark
        # for one tick, so the registry can catch up with it.
        announced = {
            key
            for key in announced
            if key in this_tick or (key in after and after[key].status == "waiting")
        }
        for event in attention_wakes(
            store=attention_store,
            home=home,
            all_homes=all_homes,
            config=config,
            announced=woken,
            row_context=ctx,
        ):
            yield told(event)
        due = woke or asked.is_overdue(now=time.time())
        held = asked.take_held() if due else ""
        if held:
            yield _held_event(held)
        before = after
        taken += 1
        if tick_ends:
            yield TickEnd(
                _cursor_state(
                    position=position,
                    before=before,
                    announced=announced,
                    woken=woken,
                    asked=asked.as_dict(now=time.time()),
                    scope=cursor_scope(home, all_homes),
                )
            )
