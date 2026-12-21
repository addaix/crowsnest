"""The guard's metrics history: one JSON line per resource tick, kept for capacity planning.

The resource check (:mod:`crowsnest.resources`) overwrites its state every tick and keeps
only a few hours of free-space points, so a question such as "how often did swap pass
8 GB last month, and how many sessions were live then?" had no answer. With
``[guard] resources = true`` and ``history`` left on (the default), every tick appends
one :func:`sample` of its reading to::

    data_dir()/guard/history/<host>/<YYYY-MM>.jsonl

A line holds figures only (load, memory, swap, disk, the bin, session counts by status,
the largest sessions by memory, each by session id, name, memory and status, and the
guard's line also triage's group counts, #599), never
transcript text. It is about half
a kilobyte; at one tick every five minutes that is under 60 MB a year per machine, so
nothing is pruned. A month is one file, which makes copying the history to another
machine (``rsync``) and dropping an old month both one-file operations.

The line is stored data: add a field only as optional, and bump :data:`VERSION` with a
reader for the old shape.

>>> import tempfile
>>> root = tempfile.mkdtemp()
>>> got = {'load': {'1m': 2.0, '5m': 3.0, '15m': 1.0, 'cores': 4, 'per_core': 0.75},
...        'memory': {'available_percent': 40.0, 'pressure': 1, 'swap_used': 2 * 1024**3,
...                   'total': 8 * 1024**3, 'claude_mb': 900},
...        'disk': {'free_gb': 9.5, 'free_percent': 25.0, 'total_gb': 38.0},
...        'bin': {'gb': 0.4, 'items': 3},
...        'claude': {'sessions': 2, 'rss_mb': 900, 'by_memory': [
...            {'name': 'a', 'session_id': 'x', 'status': 'busy', 'rss_mb': 600}]}}
>>> row = sample(got, host='box', now=1797060000.0, statuses=['busy', 'idle'])
>>> row['mem']['swap_gb'], row['sessions'], row['top'][0]['name']
(2.0, {'busy': 1, 'idle': 1}, 'a')
>>> path = appender(root)(row)
>>> path.name, [r['host'] for r in rows(root)]
('2026-12.jsonl', ['box'])
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

# extraction candidate: beaconry (a figures series beside its notices). The sampler and
# the monthly appender need nothing from crowsnest but the data folder.

#: The shape of a line; a reader for an older one is kept when this changes.
VERSION = 1

#: The folder under ``data_dir()/guard/`` that holds one folder per host.
HISTORY_DIR = "history"

#: How many of the largest sessions (by memory) a line names.
TOP_SESSIONS = 5

_GB = 1024**3
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def history_root(root: str | Path | None = None) -> Path:
    """Where the history lives: ``root``, else ``data_dir()/guard/history``."""
    if root:
        return Path(root).expanduser()
    from crowsnest.paths import data_dir

    return data_dir() / "guard" / HISTORY_DIR


def _number(value: Any) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _pick(figure: Any, keys: Iterable[str]) -> dict:
    """The numeric ``keys`` of one figure, or ``{"error": True}`` for one that failed."""
    if not isinstance(figure, Mapping):
        return {}
    if figure.get("error"):
        return {"error": True}
    return {k: v for k in keys if (v := _number(figure.get(k))) is not None}


def sample(
    reading: Mapping,
    *,
    host: str,
    now: float | None = None,
    statuses: Iterable[str | None] = (),
    crossed: Iterable[str] = (),
    top: int = TOP_SESSIONS,
) -> dict:
    """One history line from a resource reading (:func:`crowsnest.resources.reading`).

    ``statuses`` are the live sessions' statuses (counted, ``None`` as ``unknown``);
    ``crossed`` the figures over their thresholds this tick. A figure the reading could
    not read is ``{"error": true}``, a figure it does not have is absent.
    """
    now = time.time() if now is None else now
    mem_in = reading.get("memory") if isinstance(reading.get("memory"), Mapping) else {}
    mem = _pick(mem_in, ("available_percent", "pressure", "claude_mb"))
    for key, out in (("swap_used", "swap_gb"), ("total", "total_gb")):
        value = _number(mem_in.get(key))
        if value is not None:
            mem[out] = round(value / _GB, 2)
    claude = reading.get("claude") if isinstance(reading.get("claude"), Mapping) else {}
    largest = [
        {k: r.get(k) for k in ("session_id", "name", "rss_mb", "status")}
        for r in (claude.get("by_memory") or ())[:top]
        if isinstance(r, Mapping)
    ]
    return {
        "v": VERSION,
        "t": round(now, 1),
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "host": host,
        "load": _pick(reading.get("load"), ("1m", "5m", "15m", "cores", "per_core")),
        "mem": mem,
        "disk": _pick(
            reading.get("disk"),
            ("free_gb", "free_percent", "total_gb", "purgeable_gb", "swap_gb"),
        ),
        "bin": _pick(reading.get("bin"), ("gb", "items")),
        "claude": _pick(claude, ("sessions", "rss_mb", "cpu")),
        "sessions": dict(Counter(s or "unknown" for s in statuses)),
        "top": largest,
        "crossed": sorted(crossed),
    }


#: The groups a line's optional ``triage`` field counts (#599), as
#: :data:`crowsnest.triage.GROUPS` names them.
TRIAGE_GROUPS = ("needs_you", "safe_to_close", "working", "assistant", "unclassified")


def triage_counts(found: Mapping) -> dict:
    """``{group: how many sessions}`` from a :func:`crowsnest.tools.triage` answer, the
    optional ``triage`` field of a line (#599): whether sessions still say where they
    stand, kept over time.

    >>> triage_counts({"groups": {"working": [1, 2], "unclassified": [3]}})["unclassified"]
    1
    """
    groups = found.get("groups") if isinstance(found.get("groups"), Mapping) else {}
    return {g: len(groups.get(g) or ()) for g in TRIAGE_GROUPS}


def _count(value: Any) -> float:
    """A group's count from a line: a finite number not below 0, else 0."""
    number = _number(value)
    ok = number is not None and math.isfinite(number) and number >= 0
    return number if ok else 0


def triage_share(rows: Iterable[Mapping], *, bucket_s: float = 86400) -> list[dict]:
    """The unclassified share over time (#599): per ``bucket_s`` (a day) and host, the
    lines that carry ``triage`` counts, the share of live sessions that had not said
    where they stand (the mean of each line's share, so every tick weighs the same
    however many sessions were live), and the counts summed. Lines without the field, or whose
    count failed, are left out; a bucket with no session counts no share.

    >>> rows = [{"t": 0, "host": "a", "triage": {"unclassified": 1, "working": 1}},
    ...         {"t": 60, "host": "a", "triage": {"unclassified": 3, "working": 1}},
    ...         {"t": 120, "host": "a", "mem": {}}]
    >>> [(b["samples"], b["unclassified_share"]) for b in triage_share(rows)]
    [(2, 0.625)]
    """
    buckets: dict[tuple[str, int], dict] = {}
    for row in rows:
        counts = row.get("triage")
        at = _number(row.get("t"))
        if not isinstance(counts, Mapping) or counts.get("error"):
            continue
        if at is None or not math.isfinite(at):
            continue
        number = {g: _count(counts.get(g)) for g in TRIAGE_GROUPS}
        total = sum(number.values())
        key = (str(row.get("host") or ""), int(at // bucket_s))
        b = buckets.setdefault(
            key, {"samples": 0, "shares": [], "counts": dict.fromkeys(TRIAGE_GROUPS, 0)}
        )
        b["samples"] += 1
        if total:
            b["shares"].append(number["unclassified"] / total)
        for g in TRIAGE_GROUPS:
            b["counts"][g] += number[g]
    out = []
    for (host, n), b in sorted(buckets.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        shares = b.pop("shares")
        out.append(
            {
                "host": host,
                "from": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(n * bucket_s)),
                **b,
                "unclassified_share": round(sum(shares) / len(shares), 3)
                if shares
                else None,
            }
        )
    return out


def host_folder(host: str) -> str:
    """A host name made safe as one folder name.

    >>> host_folder('mac.local'), host_folder('../x'), host_folder('')
    ('mac.local', '_.._x', 'unknown')
    """
    safe = _UNSAFE.sub("_", host or "")
    if safe.startswith("."):
        safe = "_" + safe
    return safe or "unknown"


def appender(root: str | Path | None = None) -> Callable[[Mapping], Path]:
    """The default history store: ``(row) -> path`` appends ``row`` as one line to its
    host's file for its month, under :func:`history_root`. The line goes in one
    ``write()`` on an ``O_APPEND`` descriptor (a short write is finished by more), which
    on a local filesystem keeps two writers' lines whole; a synced or network data
    folder does not promise that, and :func:`rows` skips a torn line."""
    base = history_root(root)

    def append(row: Mapping) -> Path:
        path = (
            base / host_folder(str(row.get("host") or "")) / f"{str(row['at'])[:7]}.jsonl"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n"
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            data = memoryview(line.encode("utf-8"))
            while data:
                data = data[os.write(fd, data) :]
        finally:
            os.close(fd)
        return path

    return append


def rows(
    root: str | Path | None = None,
    *,
    since: float | None = None,
    host: str | None = None,
) -> Iterator[dict]:
    """The history's lines, host by host, oldest first, from ``since`` (epoch seconds) on.

    ``host`` keeps one host's folder. A line that does not parse, or is not a mapping, is
    skipped: a torn last line after a crash must not hide the month. This is the one
    place a line's ``v`` is read: a line from a newer writer (``v`` above
    :data:`VERSION`) is skipped, and a reader for an older shape goes here.
    """
    base = history_root(root)
    if not base.is_dir():
        return
    first = time.strftime("%Y-%m", time.gmtime(since)) if since is not None else ""
    folders = [base / host_folder(host)] if host else sorted(base.iterdir())
    for folder in folders:
        if not folder.is_dir():
            continue
        for month in sorted(folder.glob("*.jsonl")):
            if month.stem < first:
                continue
            with month.open(encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row, dict) or not _readable(row):
                        continue
                    if since is not None and (_number(row.get("t")) or 0) < since:
                        continue
                    yield row


def _readable(row: Mapping) -> bool:
    """Whether this reader knows the line's shape (``v`` 1 up to :data:`VERSION`)."""
    v = row.get("v")
    return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= VERSION


#: The flat columns of :func:`flat`, in order: what a spreadsheet or a plot reads.
COLUMNS = (
    "at",
    "host",
    "load.5m",
    "load.per_core",
    "mem.available_percent",
    "mem.pressure",
    "mem.swap_gb",
    "mem.claude_mb",
    "disk.free_gb",
    "disk.free_percent",
    "bin.gb",
    "claude.sessions",
    "sessions.busy",
    "sessions.idle",
    "sessions.waiting",
    "crossed",
)


def flat(row: Mapping) -> dict:
    """One line as :data:`COLUMNS`, for CSV: nested figures as ``figure.key``, the crossed
    figures joined with ``+``, a missing figure empty.

    >>> flat({'at': 'T', 'host': 'h', 'mem': {'swap_gb': 1.5}, 'crossed': ['swap']})['mem.swap_gb']
    1.5
    """
    out: dict = {}
    for column in COLUMNS:
        head, _, key = column.partition(".")
        value = row.get(head)
        if key:
            value = value.get(key) if isinstance(value, Mapping) else None
        elif isinstance(value, list):
            value = "+".join(map(str, value))
        out[column] = "" if value is None else value
    return out
