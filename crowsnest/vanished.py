"""Sessions that vanished between two guard ticks (#646).

The guard's OOM tiers make the kernel kill every unprotected Claude session before an
ordinary process. That is the intent when the sessions themselves fill memory; when an
outside process does, the kernel's OOM killer can take every session in minutes, and the
next tick would just count fewer of them. So each tick keeps the sessions it saw
(``data_dir()/guard/seen.json``), and when more than :data:`COLLAPSE_SHARE` of them are
gone at the next tick, and crowsnest did not close them itself (``reaped.jsonl``), the
tick says so and pushes their ``claude --resume`` lines once.

Everything is a seam of :func:`check`: ``state_path``, ``closed_since`` (the ids
crowsnest closed since a time), ``resume_of`` (a lost session's resume line), ``notify``
and ``now``.

>>> COLLAPSE_SHARE, COLLAPSE_MIN
(0.5, 4)
"""

from __future__ import annotations

import dataclasses
import json
import os
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

#: More than this share of the last tick's sessions gone is a collapse.
COLLAPSE_SHARE = 0.5
#: Fewer sessions than this at the last tick is never a collapse: two of three closing
#: in five minutes is a person tidying up.
COLLAPSE_MIN = 4
#: How many lost sessions a push names; the tick's result names them all.
PUSH_NAMES = 12
#: ntfy shows about 4 KB.
PUSH_CHARS = 3800


def lost_sessions(
    before: Sequence[dict],
    now_ids: Iterable[str],
    *,
    closed: Iterable[str] = (),
    share: float = COLLAPSE_SHARE,
    least: int = COLLAPSE_MIN,
) -> list[dict]:
    """The sessions of ``before`` gone now and not ``closed`` by crowsnest, when they are
    more than ``share`` of ``before`` and ``before`` held at least ``least``; else ``[]``.

    >>> seen = [{'session_id': str(i)} for i in range(6)]
    >>> [s['session_id'] for s in lost_sessions(seen, ['0', '1'])]
    ['2', '3', '4', '5']
    >>> lost_sessions(seen, ['0', '1'], closed=['2', '3'])  # the reaper closed two
    []
    >>> lost_sessions(seen, ['0', '1', '2'])  # half is not more than half
    []
    >>> lost_sessions(seen[:3], [])  # too few to call it a collapse
    []
    """
    if len(before) < least:
        return []
    here, gone_by_us = set(now_ids), set(closed)
    lost = [
        s
        for s in before
        if s.get("session_id") not in here and s.get("session_id") not in gone_by_us
    ]
    return lost if len(lost) > share * len(before) else []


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


def _resume(row: dict) -> str:
    """The resume line of a session the last tick saw, from its saved record."""
    from crowsnest.guard import resume_line
    from crowsnest.registry import LiveSession

    names = {f.name for f in dataclasses.fields(LiveSession)}
    return resume_line(LiveSession(**{k: v for k, v in row.items() if k in names}))


def push_body(lost: Sequence[dict], *, seen: int, since: float) -> str:
    """The push: how many vanished, and each one's resume line (the first
    :data:`PUSH_NAMES`), under :data:`PUSH_CHARS`.

    >>> print(push_body([{'name': 'w1', 'session_id': 'a', 'resume': 'claude --resume a'}],
    ...                 seen=5, since=0))
    1 of 5 sessions vanished since 00:00 UTC, not closed by crowsnest (an OOM kill?). Resume:
    w1: claude --resume a
    """
    when = time.strftime("%H:%M UTC", time.gmtime(since))
    lines = [
        f"{len(lost)} of {seen} sessions vanished since {when}, not closed by crowsnest "
        "(an OOM kill?). Resume:"
    ]
    lines += [
        f"{row.get('name') or str(row.get('session_id'))[:8]}: {row.get('resume')}"
        for row in lost[:PUSH_NAMES]
    ]
    if len(lost) > PUSH_NAMES:
        lines.append(
            f"... and {len(lost) - PUSH_NAMES} more: crowsnest guard tick --json"
        )
    return "\n".join(lines)[:PUSH_CHARS]


def check(
    sessions: Sequence[Any],
    *,
    state_path: str | Path | None = None,
    closed: Callable[[float], Iterable[str]] = closed_since,
    resume_of: Callable[[dict], str] = _resume,
    notify: Callable[[str, str], bool] | None = None,
    now: float | None = None,
) -> dict:
    """Compare ``sessions`` (this tick's live ones) with the last tick's, keep these for
    the next, and say what vanished: ``{"seen", "now"}`` and, on a collapse, ``lost``
    (name, id and resume line of each) and ``pushed``. Never raises past a state it cannot
    write (``error``): the tick goes on."""
    from crowsnest.paths import data_dir

    path = Path(state_path) if state_path else data_dir() / "guard" / "seen.json"
    at = time.time() if now is None else now
    try:
        last = json.loads(path.read_text(encoding="utf-8"))
        before = [s for s in last.get("sessions") or () if isinstance(s, dict)]
        since = float(last.get("at") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        before, since = [], 0.0
    out: dict = {"seen": len(before), "now": len(sessions)}
    lost = (
        lost_sessions(
            before,
            [s.session_id for s in sessions],
            closed=closed(since) if before else (),
        )
        if before
        else []
    )
    if lost:
        out["lost"] = [
            {
                "name": row.get("name") or "",
                "session_id": row.get("session_id"),
                "resume": _safely(resume_of, row),
            }
            for row in lost
        ]
        if notify is not None:
            body = push_body(out["lost"], seen=len(before), since=since)
            out["pushed"] = notify(
                f"{len(lost)} of {len(before)} sessions vanished", body
            )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(
            json.dumps(
                {"at": at, "sessions": [dataclasses.asdict(s) for s in sessions]},
                default=str,
            ),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except (OSError, TypeError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def _safely(resume_of: Callable[[dict], str], row: dict) -> str:
    try:
        return resume_of(row)
    except Exception:  # noqa: BLE001
        return f"claude --resume {row.get('session_id')}"
