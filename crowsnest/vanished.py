"""Sessions that vanished without crowsnest closing them (#646).

The guard's OOM tiers make the kernel kill every unprotected Claude session before an
ordinary process. That is the intent when the sessions themselves fill memory; when an
outside process does, the kernel's OOM killer can take every session in minutes, and the
next tick would just count fewer of them.

So each guard tick remembers every session it saw in the last :data:`WINDOW_S`
(``data_dir()/guard/seen.json``). A session that is gone, in a home this tick read, and
that crowsnest did not close (``reaped.jsonl``) is *unexplained*. When the unexplained
ones are more than :data:`COLLAPSE_SHARE` of the sessions seen in the window (at least
:data:`COLLAPSE_MIN` of those), the tick names the ones not yet told, with their
``claude --resume`` lines, and pushes once. A collapse spread over several ticks still
counts, since the window holds them all. The state is written, with the told ones
marked, *before* the push: a state that cannot be written pushes nothing, so a full disk
never repeats the push every tick.

Everything is a seam of :func:`check`: ``state_path``, ``homes`` (the homes this tick
read), ``closed`` (the ids crowsnest closed since a time), ``resume_of`` (a lost
session's resume line), ``notify`` and ``now``.

>>> COLLAPSE_SHARE, COLLAPSE_MIN, WINDOW_S
(0.5, 4, 1800.0)
"""

from __future__ import annotations

import dataclasses
import json
import os
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any

#: More than this share of the window's sessions gone unexplained is a collapse.
COLLAPSE_SHARE = 0.5
#: Fewer sessions than this in the window is never a collapse: two of three closing is a
#: person tidying up.
COLLAPSE_MIN = 4
#: How long a session seen is remembered, in seconds; a state older than this, from a
#: guard that did not tick, is a fresh start rather than a comparison.
WINDOW_S = 1800.0
#: How many lost sessions a push names; the tick's result names them all.
PUSH_NAMES = 12
#: ntfy shows about 4 KB.
PUSH_CHARS = 3800


def home_of(row: Mapping) -> str:
    """The account home a session's record belongs to, from its transcript's path
    (``<home>/projects/<project>/<id>.jsonl``); ``''`` when it has none.

    >>> home_of({'transcript': '/h/.claude-iq/projects/p/abc.jsonl'})
    '/h/.claude-iq'
    >>> home_of({'transcript': ''})
    ''
    """
    text = str(row.get("transcript") or "")
    parents = PurePath(text).parents
    return str(parents[2]) if text and len(parents) > 2 else ""


def _same_process(row: Mapping, live: Iterable[Any]) -> bool:
    """Whether a live session is the row's process under another id (same pid and the
    same recorded start): a session that changed id did not vanish."""
    start = str(row.get("proc_start") or "")
    return bool(start) and any(
        s.pid == row.get("pid") and str(s.proc_start or "") == start for s in live
    )


def collapse(
    window: Mapping[str, Mapping],
    *,
    share: float = COLLAPSE_SHARE,
    least: int = COLLAPSE_MIN,
) -> list[str]:
    """The ids to tell about: the window's unexplained (``gone``) sessions not yet
    ``told``, when the gone ones are more than ``share`` of the window and the window
    holds at least ``least``; else ``[]``.

    >>> w = {str(i): {'gone': i > 1} for i in range(6)}
    >>> collapse(w)
    ['2', '3', '4', '5']
    >>> collapse({**w, '2': {'gone': True, 'told': True}})  # told already: the rest
    ['3', '4', '5']
    >>> collapse({str(i): {'gone': i > 2} for i in range(6)})  # half is not more
    []
    >>> collapse({str(i): {'gone': True} for i in range(3)})  # too few
    []
    """
    gone = [sid for sid, row in window.items() if row.get("gone")]
    if len(window) < least or len(gone) <= share * len(window):
        return []
    return [sid for sid in gone if not window[sid].get("told")]


def closed_since(since: float, *, log_path: str | Path | None = None) -> set[str]:
    """The ids of the sessions crowsnest closed (``reaped.jsonl``, ``result: closed``)
    at or after ``since`` (epoch seconds); an unreadable log is none."""
    from datetime import datetime

    from crowsnest.paths import data_dir

    path = Path(log_path) if log_path else data_dir() / "guard" / "reaped.jsonl"
    out: set[str] = set()
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines[-2000:]:
        try:
            row = json.loads(line)
            at = datetime.fromisoformat(str(row.get("at")).replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            continue
        if row.get("result") == "closed" and at.timestamp() >= since - 1:
            out.add(str(row.get("session_id")))
    return out


def _resume(row: Mapping) -> str:
    """The resume line of a session the guard saw, from its saved record."""
    from crowsnest.guard import resume_line
    from crowsnest.registry import LiveSession

    names = {f.name for f in dataclasses.fields(LiveSession)}
    return resume_line(LiveSession(**{k: v for k, v in row.items() if k in names}))


def push_body(lost: Sequence[Mapping], *, gone: int, seen: int, since: float) -> str:
    """The push: how many vanished in the window, and the resume line of each one not
    told before (the first :data:`PUSH_NAMES`), under :data:`PUSH_CHARS`.

    >>> print(push_body([{'name': 'w1', 'session_id': 'a', 'resume': 'claude --resume a'}],
    ...                 gone=3, seen=5, since=0))
    3 of 5 sessions seen since 1970-01-01 00:00 UTC vanished, not closed by crowsnest (an OOM kill?). Resume:
    w1: claude --resume a
    """
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(since))
    head = (
        f"{gone} of {seen} sessions seen since {when} vanished, not closed by crowsnest "
        "(an OOM kill?). Resume:"
    )
    lines = [head]
    lines += [
        f"{row.get('name') or str(row.get('session_id'))[:8]}: {row.get('resume')}"
        for row in lost[:PUSH_NAMES]
    ]
    if len(lost) > PUSH_NAMES:
        lines.append(
            f"... and {len(lost) - PUSH_NAMES} more: crowsnest guard tick --json"
        )
    return "\n".join(lines)[:PUSH_CHARS]


def _load(path: Path, now: float) -> dict[str, dict]:
    """The window as saved, rows older than :data:`WINDOW_S` dropped; ``{}`` when the
    file is missing, unreadable, or older than the window (a guard that did not tick)."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        at = float(state.get("at") or 0)
        rows = state.get("window") or {}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}
    if not isinstance(rows, dict) or now - at > WINDOW_S:
        return {}
    out: dict[str, dict] = {}
    for sid, row in rows.items():
        try:
            fresh = now - float(row.get("last_seen") or 0) <= WINDOW_S
        except (AttributeError, TypeError, ValueError):
            continue
        if fresh:
            out[str(sid)] = row
    return out


def _save(path: Path, window: Mapping, now: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps({"at": now, "window": window}, default=str), encoding="utf-8"
    )
    os.replace(tmp, path)


def check(
    sessions: Sequence[Any],
    *,
    homes: Collection[str] | None = None,
    state_path: str | Path | None = None,
    closed: Callable[[float], Iterable[str]] = closed_since,
    resume_of: Callable[[Mapping], str] = _resume,
    notify: Callable[[str, str], bool] | None = None,
    now: float | None = None,
) -> dict:
    """Fold this tick's live ``sessions`` into the window, and say what vanished:
    ``{"seen", "now", "gone"}`` and, on a collapse, ``lost`` (name, id and resume line of
    each not told before) and ``pushed``. ``homes`` are the homes this tick read: a
    remembered session of another home is carried, never counted as gone (``None``:
    every home was read). A state it cannot write is ``error``, and then nothing is
    pushed; it never raises past that."""
    from crowsnest.paths import data_dir

    path = Path(state_path) if state_path else data_dir() / "guard" / "seen.json"
    at = time.time() if now is None else now
    read = None if homes is None else {str(h) for h in homes}
    window = _load(path, at)
    live = {s.session_id: s for s in sessions}
    for sid, s in live.items():
        window[sid] = {**dataclasses.asdict(s), "last_seen": at}
    missing = [
        sid
        for sid, row in window.items()
        if sid not in live
        and not row.get("gone")
        and (read is None or home_of(row) in read)
    ]
    for sid in missing:
        if _same_process(window[sid], live.values()):
            del window[sid]  # the same process under a new id: not gone
    missing = [sid for sid in missing if sid in window]
    if missing:
        since = min(float(window[sid].get("last_seen") or at) for sid in missing)
        ours = {str(i) for i in closed(since)}
        for sid in missing:
            if sid in ours:
                del window[sid]  # crowsnest closed it: explained
            else:
                window[sid]["gone"] = True
    out: dict = {
        "seen": len(window),
        "now": len(live),
        "gone": sum(1 for row in window.values() if row.get("gone")),
    }
    tell = collapse(window)
    if tell:
        out["lost"] = [
            {
                "name": window[sid].get("name") or "",
                "session_id": sid,
                "resume": _safely(resume_of, window[sid]),
            }
            for sid in tell
        ]
        for sid in tell:
            window[sid]["told"] = True
    try:
        _save(path, window, at)
    except (OSError, TypeError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out  # never push what the next tick would push again
    if tell and notify is not None:
        since = min(float(row.get("last_seen") or at) for row in window.values())
        body = push_body(out["lost"], gone=out["gone"], seen=out["seen"], since=since)
        out["pushed"] = notify(f"{out['gone']} of {out['seen']} sessions vanished", body)
    return out


def _safely(resume_of: Callable[[Mapping], str], row: Mapping) -> str:
    try:
        return resume_of(row)
    except Exception:  # noqa: BLE001 -- a line we cannot build still names the session
        return f"claude --resume {row.get('session_id')}"
