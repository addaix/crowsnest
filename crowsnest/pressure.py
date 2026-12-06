"""Memory pressure: when the machine runs short, propose closing the finished sessions (#216).

Each idle Claude Code session holds a few hundred megabytes. When the machine runs
short, the sessions that are finished (:func:`crowsnest.guard.finished`: resting, idle,
nothing unlanded, a ledger that says done) are the memory that costs nothing to free.
This module notices the shortage and *proposes* the one ``crowsnest close -- <ids>``
line, oldest idle first. It closes nothing: closing is the person's, or the reaper's in
``apply`` mode.

The reading
    :func:`reading` asks ``ps.memory.system_memory()`` (the ``memory`` extra): on macOS
    ``kern.memorystatus_level`` and the pressure level (1 normal, 2 warn, 4 critical), on
    Linux ``MemAvailable / MemTotal``. Without ``ps`` it falls back to ``/proc/meminfo``
    (:func:`crowsnest.guard.meminfo`), so Linux needs no extra. Swap in use is **not** a
    signal: on macOS it stays high for hours after the pressure that filled it.
Strained
    :func:`strained`: available memory below ``[guard] pressure_below_percent``, or a
    pressure level of warn or worse. ``0`` (the default) turns the whole check off, and
    ``crowsnest guard tick`` is then what it was.
The proposal
    At most once per ``[guard] pressure_every_hours`` (state in
    ``data_dir()/guard/pressure.json``), :func:`check` runs ``finished`` and, when it
    finds sessions to close, pushes the line through ``notify=`` (default the ``[guard]
    notify`` URL). A strain with nothing to close is recorded and pushes nothing.

Seams: ``read=`` (``() -> mapping`` like ``SystemMemory``), ``finished=``
(``() -> finished()'s dict``), ``notify=`` (``(title, body) -> bool``), ``state_path=``.
"""

from __future__ import annotations

import json
import shlex
import time
from collections.abc import Callable, Mapping
from pathlib import Path

#: macOS pressure levels (``kern.memorystatus_vm_pressure_level``) that count as strain.
STRAINED_LEVELS = frozenset({2, 4})

#: The fields a reading carries.
FIELDS = ("available_percent", "pressure", "swap_used", "total")


def _from_meminfo(mem: Mapping[str, int]) -> dict:
    """A reading from ``/proc/meminfo`` bytes.

    >>> _from_meminfo({'MemTotal': 1000, 'MemAvailable': 250, 'SwapTotal': 10, 'SwapFree': 4})
    {'available_percent': 25.0, 'pressure': None, 'swap_used': 6, 'total': 1000, 'source': 'meminfo'}
    >>> _from_meminfo({})['available_percent'] is None
    True
    """
    total, avail = mem.get("MemTotal"), mem.get("MemAvailable")
    swap = (
        mem["SwapTotal"] - mem["SwapFree"]
        if "SwapTotal" in mem and "SwapFree" in mem
        else None
    )
    return {
        "available_percent": round(100 * avail / total, 1)
        if total and avail is not None
        else None,
        "pressure": None,
        "swap_used": swap,
        "total": total,
        "source": "meminfo",
    }


def dflt_read() -> dict:
    """This machine's reading: ``ps.memory`` when installed, else ``/proc/meminfo``."""
    try:
        from ps.memory import system_memory
    except ImportError:
        from crowsnest.guard import meminfo

        return _from_meminfo(meminfo())
    m = system_memory()
    return {**{f: getattr(m, f, None) for f in FIELDS}, "source": "ps.memory"}


def reading(*, read: Callable[[], Mapping] | None = None) -> dict:
    """One reading, never an exception: ``{"error": ...}`` when it cannot be read."""
    try:
        return dict((read or dflt_read)())
    except Exception as exc:  # noqa: BLE001 -- a reading never fails the tick
        return {f: None for f in FIELDS} | {"error": f"{type(exc).__name__}: {exc}"}


def strained(got: Mapping, *, below_percent: float) -> str | None:
    """Why the machine is short of memory, or ``None``. ``below_percent <= 0`` is off.

    >>> strained({'available_percent': 8.0, 'pressure': 1}, below_percent=10)
    'available memory 8.0% < 10%'
    >>> strained({'available_percent': 60.0, 'pressure': 4}, below_percent=10)
    'memory pressure level 4 (critical)'
    >>> strained({'available_percent': 60.0, 'pressure': 1, 'swap_used': 9e10}, below_percent=10) is None
    True
    >>> strained({'available_percent': 1.0}, below_percent=0) is None
    True
    """
    if below_percent <= 0:
        return None
    avail = got.get("available_percent")
    if avail is not None and avail < below_percent:
        return f"available memory {avail}% < {below_percent:g}%"
    level = got.get("pressure")
    if level in STRAINED_LEVELS:
        return f"memory pressure level {level} ({'critical' if level == 4 else 'warn'})"
    return None


def close_line(found: Mapping) -> tuple[str, list[str]]:
    """``finished()``'s finished, not archivable sessions as one close line, oldest idle first.

    >>> plan = [{'session': {'session_id': 'a', 'idle_hours': 2}},
    ...         {'session': {'session_id': 'b', 'idle_hours': 30}},
    ...         {'session': {'session_id': 'c', 'idle_hours': 9}}]
    >>> close_line({'finished': ['a', 'b', 'c'], 'archivable': ['c'], 'plan': plan})
    ('crowsnest close -- b a', ['b', 'a'])
    >>> close_line({'finished': [], 'plan': []})
    ('', [])
    """
    skip = set(found.get("archivable") or ())
    wanted = [i for i in found.get("finished") or () if i not in skip]
    idle = {
        r["session"]["session_id"]: r["session"].get("idle_hours") or 0
        for r in found.get("plan") or ()
    }
    ids = sorted(wanted, key=lambda i: -idle.get(i, 0))
    return ("crowsnest close -- " + " ".join(map(shlex.quote, ids)) if ids else "", ids)


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def check(
    *,
    below_percent: float,
    every_hours: float,
    read: Callable[[], Mapping] | None = None,
    finished: Callable[[], Mapping],
    notify: Callable[[str, str], bool] | None = None,
    state_path: str | Path,
    now: float | None = None,
) -> dict:
    """One pressure check, for ``guard tick``: the reading, the strain, and any proposal.

    ``proposed`` is the close line when one was made this time (``notified`` says whether
    the push went out); ``cooling`` when a proposal was made within ``every_hours``.
    """
    now = time.time() if now is None else now
    got = reading(read=read)
    why = strained(got, below_percent=below_percent)
    out: dict = {"reading": got, "strained": why}
    if not why:
        return out
    path = Path(state_path)
    state = _load(path)
    last = state.get("proposed_at")
    if isinstance(last, (int, float)) and now - last < every_hours * 3600:
        return {**out, "cooling": True, "last_proposed_at": last}
    try:
        found = finished()
    except Exception as exc:  # noqa: BLE001 -- the tick goes on without a proposal
        return {**out, "error": f"finished: {type(exc).__name__}: {exc}"}
    line, ids = close_line(found)
    if not ids:
        return {**out, "proposed": "", "sessions": []}
    title = f"Memory is short: {len(ids)} finished session(s) can close"
    sent = bool(notify and notify(title, f"{why}.\n{line}"))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"proposed_at": now, "line": line, "why": why}))
    except OSError:
        pass
    return {**out, "proposed": line, "sessions": ids, "notified": sent}
