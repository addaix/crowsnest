"""Memory pressure: when the machine runs short, propose closing the finished sessions (#216).

Each idle Claude Code session holds a few hundred megabytes. When the machine runs
short, the sessions that are finished (:func:`crowsnest.guard.finished`: resting, idle,
nothing unlanded, a ledger that says done) are the memory that costs nothing to free.
This module notices the shortage and *proposes* the one
``crowsnest close --all-homes -- <ids>`` line, oldest idle first (it reads every local
home, and a bare ``close`` run by a session looks only in its own, #181). It closes nothing: closing is the person's, or the reaper's in
``apply`` mode.

The reading
    :func:`reading` asks ``ps.memory.system_memory()`` (the ``memory`` extra): on macOS
    ``kern.memorystatus_level`` and the pressure level (1 normal, 2 warn, 4 critical), on
    Linux ``MemAvailable / MemTotal``. Without ``ps`` it falls back to ``/proc/meminfo``
    (:func:`crowsnest.guard.meminfo`), so Linux needs no extra, and on a Mac to
    ``sysctl -n kern.memorystatus_level hw.memsize`` (``sysctl=`` seam), so neither needs one. Swap in use is **not** a
    signal: on macOS it stays high for hours after the pressure that filled it.
Strained
    :func:`strained`: available memory below ``[guard] pressure_below_percent``, or a
    pressure level of warn or worse. ``0`` (the default) turns the whole check off, and
    ``crowsnest guard tick`` is then what it was.
The proposal
    :func:`check` asks ``finished`` (in ``guard tick``: the reaper's own plan of the same
    tick, so no second pass over git) and, when it finds sessions to close, pushes the
    line through ``notify=`` (default the ``[guard] notify`` URL), at most once per
    ``[guard] pressure_every_hours``. A strain with nothing to close, or a ``finished``
    that fails, is recorded too and not asked again for :data:`RECHECK_HOURS`. State is
    ``data_dir()/guard/pressure.json``, written atomically; a time in it that lies in the
    future counts as expired.

Seams: ``read=`` (``() -> mapping`` or a dataclass like ``ps.memory.SystemMemory``),
``finished=`` (``() -> finished()'s dict``), ``notify=`` (``(title, body) -> bool``),
``state_path=``.
"""

from __future__ import annotations

import contextlib
import dataclasses
import glob
import hashlib
import json
import math
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

#: macOS pressure levels (``kern.memorystatus_vm_pressure_level``) that count as strain.
STRAINED_LEVELS = frozenset({2, 4})

#: The fields a reading carries.
FIELDS = ("available_percent", "pressure", "swap_used", "total")

#: Seconds before a ``sysctl`` read is given up on.
SYSCTL_TIMEOUT_S = 5.0

#: Hours before a strain that found nothing to close (or failed to look) looks again.
RECHECK_HOURS = 1.0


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


def _run_sysctl() -> str:
    """``kern.memorystatus_level`` then ``hw.memsize``, one per line; ``""`` off macOS or on any failure."""
    if sys.platform != "darwin":
        return ""
    try:
        done = subprocess.run(
            ["sysctl", "-n", "kern.memorystatus_level", "hw.memsize"],
            capture_output=True,
            text=True,
            timeout=SYSCTL_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def _from_sysctl(text: str) -> dict:
    """A reading from the two ``sysctl`` lines: the free percentage, then the total bytes.

    >>> _from_sysctl('42\\n17179869184\\n')['available_percent']
    42.0
    >>> _from_sysctl('')['available_percent'] is None
    True
    >>> _from_sysctl('142\\n17179869184')['available_percent'] is None
    True
    """
    lines = text.split()
    percent = total = None
    if len(lines) == 2:
        try:
            percent, total = float(lines[0]), int(lines[1])
        except ValueError:
            percent = total = None
    if percent is not None and not 0 <= percent <= 100:
        percent = total = None
    return {
        "available_percent": percent,
        "pressure": None,
        "swap_used": None,
        "total": total,
        "source": "sysctl",
    }


def dflt_read(*, sysctl: Callable[[], str] | None = None) -> dict:
    """This machine's reading: ``ps.memory`` when it imports and reads, else
    ``/proc/meminfo``, else on a Mac ``sysctl`` (``kern.memorystatus_level``, which needs
    no extra, so the spawn gate works out of the box there); ``unavailable`` says why when
    none gives a figure."""
    try:
        from ps.memory import system_memory

        m = system_memory()
        return {**{f: getattr(m, f, None) for f in FIELDS}, "source": "ps.memory"}
    except Exception:  # noqa: BLE001 -- any failure falls back to /proc/meminfo
        from crowsnest.guard import meminfo

        got = _from_meminfo(meminfo())
    if got["available_percent"] is None:
        got = _from_sysctl((sysctl or _run_sysctl)())
    if got["available_percent"] is None:
        got["unavailable"] = "no memory figure here: install crowsnest[memory]"
    return got


def _as_mapping(value) -> dict:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    return dict(value)


def reading(*, read: Callable[[], object] | None = None) -> dict:
    """One reading, never an exception: ``{"error": ...}`` when it cannot be read.

    >>> reading(read=lambda: {'available_percent': 5.0})['available_percent']
    5.0
    >>> 'error' in reading(read=lambda: 1 / 0)
    True
    """
    try:
        return _as_mapping((read or dflt_read)())
    except Exception as exc:  # noqa: BLE001 -- a reading never fails the tick
        return {f: None for f in FIELDS} | {"error": f"{type(exc).__name__}: {exc}"}


def number(value) -> float | None:
    """``value`` as a finite float, or ``None`` (a bool, a string, NaN, an integer too
    large for one are no figure)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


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
    >>> strained({'available_percent': 7.446808, 'pressure': [2]}, below_percent=10)
    'available memory 7.4% < 10%'
    >>> strained({'available_percent': '5', 'pressure': '4'}, below_percent=10) is None
    True
    """
    if below_percent <= 0:
        return None
    avail = number(got.get("available_percent"))
    if avail is not None and avail < below_percent:
        return f"available memory {avail:.1f}% < {below_percent:g}%"
    level = number(got.get("pressure"))
    if level in STRAINED_LEVELS:
        return f"memory pressure level {level:g} ({'critical' if level == 4 else 'warn'})"
    return None


def close_line(found: Mapping) -> tuple[str, list[str]]:
    """``finished()``'s finished, not archivable sessions as one close line, oldest idle first.

    >>> plan = [{'session': {'session_id': 'a', 'idle_hours': 2}},
    ...         {'session': {'session_id': 'b', 'idle_hours': 30}},
    ...         {'session': {'session_id': 'c', 'idle_hours': 9}}]
    >>> close_line({'finished': ['a', 'b', 'c'], 'archivable': ['c'], 'plan': plan})
    ('crowsnest close --all-homes -- b a', ['b', 'a'])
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
    line = "crowsnest close --all-homes -- " + " ".join(map(shlex.quote, ids))
    return (line if ids else "", ids)


def _load(path: Path) -> dict:
    """The state file, or ``{}`` when it is missing, unreadable or not an object."""
    try:
        got = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def write_state(path: Path, state: Mapping, **dumps: Any) -> str:
    """Write ``state`` atomically (a temporary file, then ``os.replace``); never raises:
    why it could not be written, else ``""``. ``dumps`` goes to :func:`json.dumps`."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            tmp.write_text(json.dumps(state, **dumps))
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    except OSError as exc:
        return str(exc)
    return ""


class Unsaved:
    """What was said while the state at ``path`` could not be written, so that it is not
    said again at every tick: one empty file per ``what``, whose date is when. It stands
    beside the state, else in the system's temporary folder: a full disk often still
    takes an empty file, and not always. Where neither does, nothing is remembered and
    the alarm comes again, since an alarm too many costs less than none."""

    def __init__(self, path: str | Path, *, elsewhere: str | Path | None = None):
        path = Path(path)
        self._stems = [path.with_name(f".{path.name}.unsaved")]
        # `gettempdir` writes to each folder it tries, and raises where all are full
        with contextlib.suppress(OSError):
            whose = hashlib.sha256(os.fsencode(path.absolute())).hexdigest()[:12]
            folder = Path(elsewhere or tempfile.gettempdir())
            self._stems.append(folder / f".crowsnest-{whose}.unsaved")

    def _marks(self, what: str) -> list[Path]:
        return [stem.with_name(f"{stem.name}-{what}") for stem in self._stems]

    def said_at(self, what: str, *, now: float = math.inf) -> float | None:
        """When :meth:`note` last kept ``what``; ``None`` when it did not. Another user's
        file, or a link, says nothing, and neither does a mark later than ``now``: after
        the clock was set back it would hide the one made since."""
        found = []
        for mark in self._marks(what):
            with contextlib.suppress(OSError):
                info = mark.lstat()
                ours = stat.S_ISREG(info.st_mode) and info.st_uid == _uid(info)
                if ours and info.st_mtime <= now:
                    found.append(info.st_mtime)
        return max(found, default=None)

    def recently(self, what: str, *, now: float, hours: float) -> bool:
        """Whether ``what`` was said within ``hours`` before ``now``."""
        at = self.said_at(what, now=now)
        return at is not None and now - at < hours * 3600

    def note(self, what: str, *, now: float) -> bool:
        """Remember that ``what`` was said at ``now``; whether that could be kept."""
        for mark in self._marks(what):
            if (
                mark.is_symlink()
            ):  # `said_at` would not read it; Windows has no O_NOFOLLOW
                continue
            with contextlib.suppress(OSError):
                flags = os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
                flags |= getattr(os, "O_NONBLOCK", 0)  # a pipe would hold it for good
                os.close(os.open(mark, flags, 0o600))
                os.utime(mark, (now, now))
                return True
        return False

    def forget(self) -> None:
        """Once the state could be written: it remembers from here on."""
        for stem in self._stems:
            with contextlib.suppress(OSError):
                for mark in stem.parent.glob(f"{glob.escape(stem.name)}-*"):
                    with contextlib.suppress(OSError):
                        mark.unlink()


def _uid(info: os.stat_result) -> int:
    """This user's id; on Windows, where a file has none to compare, the file's own."""
    return os.getuid() if hasattr(os, "getuid") else info.st_uid


def _waiting(state: Mapping, now: float, every_hours: float) -> float | None:
    """When the last look was, if it is recent enough to wait on; a future time is none."""
    for key, hours in (("proposed_at", every_hours), ("checked_at", RECHECK_HOURS)):
        last = number(state.get(key))
        if last is not None and last <= now and now - last < hours * 3600:
            return last
    return None


def _names(found: Mapping, ids: list[str]) -> list[str]:
    """The sessions as a push may name them (``LiveSession.public_label``)."""
    name = {
        r["session"].get("session_id"): r["session"].get("public_name")
        or r["session"].get("name")  # a plan of a caller's own, not `guard.plan`'s
        for r in found.get("plan") or ()
        if isinstance(r.get("session"), Mapping)
    }
    return [f"{name.get(i) or i}" for i in ids]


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
    ``archive`` is :func:`crowsnest.guard.finished`'s ``archive_command`` (#381): the
    sessions that said they can be archived, closed with ``close --archivable`` so their
    claim is checked again when the person runs it.
    """
    now = time.time() if now is None else now
    got = reading(read=read)
    try:
        why = strained(got, below_percent=below_percent)
    except Exception:  # noqa: BLE001 -- a reading it cannot judge is no strain
        why = None
    out: dict = {"reading": got, "strained": why}
    if not why:
        return out
    path = Path(state_path)
    last = _waiting(_load(path), now, every_hours)
    if last is not None:
        return {**out, "cooling": True, "last_looked_at": last}
    said = Unsaved(path)
    if said.recently("proposed", now=now, hours=every_hours) or said.recently(
        "checked", now=now, hours=RECHECK_HOURS
    ):
        return {**out, "cooling": True}
    unsaved = write_state(path, {"checked_at": now, "why": why})
    if unsaved:  # the look, which takes minutes, would come again at every tick
        out["state_error"] = unsaved
        said.note("checked", now=now)
    try:
        found = finished()
        line, ids = close_line(found)
    except Exception as exc:  # noqa: BLE001 -- the tick goes on without a proposal
        return {**out, "error": f"finished: {type(exc).__name__}: {exc}"}
    archived = [str(i) for i in found.get("archivable") or ()]
    archive = str(found.get("archive_command") or "") if archived else ""
    if not ids and not archive:
        return {**out, "proposed": "", "sessions": [], "archive": ""}
    title = f"Memory is short: {len(ids) + len(archived)} finished session(s) can close"
    parts = [f"{why}."]
    if archive:
        parts += [
            "Said they can be archived: " + ", ".join(_names(found, archived)),
            archive,
        ]
    if ids:
        parts += [", ".join(_names(found, ids)), line]
    body = "\n".join(parts)
    sent = bool(notify and notify(title, body))
    # A push that did not go out is looked at again soon, not in `every_hours`.
    key = "proposed_at" if sent or notify is None else "checked_at"
    if write_state(path, {key: now, "line": line, "archive": archive, "why": why}):
        said.note(key.removesuffix("_at"), now=now)
    else:
        said.forget()
    return {
        **out,
        "proposed": line,
        "sessions": ids,
        "archive": archive,
        "archivable": archived if archive else [],
        "notified": sent,
    }
