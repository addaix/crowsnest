"""Queue status: one small JSON file per lander, and the reader behind ``crowsnest queue`` (#201).

A lander (a merge train, a deploy cadence) runs as a loop or a timer on one machine.
Whether it is running, what its current batch waits on, and what it holds is otherwise
visible only by reading its own logs there. So each lander writes one document per tick
under the data directory, ``queues/<name>.json``, and anything that can run ``crowsnest``
(a phone surface, a voice connector, another session) reads them all with
:func:`read_all`, which marks a queue whose last tick is older than
:data:`STOPPED_AFTER` intervals as stopped.

The document (every field optional except ``name``)::

    {"name": "lander-o-app", "kind": "lander", "running": true,
     "last_tick": "2026-12-03T18:00:00+00:00", "interval_s": 900,
     "state": "validating", "waiting_on": "the gate on 3 changes",
     "batch": [{"id": "#12", "title": "..."}],
     "counts": {"ready": 3, "landed_today": 7, "held": 1},
     "held": [{"id": "#9", "why": "waits for o/lib#4 to be released"}],
     "note": "..."}

``queues_dir=`` is the seam: a test's ``tmp_path``, or a shared folder later.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

#: A queue whose last tick is older than this many intervals reads as stopped.
STOPPED_AFTER = 3

#: Characters a queue name may hold; anything else becomes ``-`` in its file name.
_SAFE = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-_.")


def status_dir(path: str | Path | None = None) -> Path:
    """Where the status files live: ``path``, else ``<data dir>/queues``."""
    from crowsnest.paths import data_dir

    return Path(path) if path else data_dir() / "queues"


def file_name(name: str) -> str:
    """The file a queue's status is kept in.

    >>> file_name('lander:Me/App')
    'lander-me-app.json'
    """
    stem = "".join(c if c in _SAFE else "-" for c in name.lower()).strip("-.")
    if not stem:
        raise ValueError(f"not a queue name: {name!r}")
    return f"{stem}.json"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def write_status(
    name: str,
    status: Mapping,
    *,
    queues_dir: str | Path | None = None,
    now: datetime | None = None,
) -> Path:
    """Write ``status`` as queue ``name``'s document, atomically; the file written.

    ``last_tick`` defaults to now, and ``name`` is always the one given.
    """
    folder = status_dir(queues_dir)
    folder.mkdir(parents=True, exist_ok=True)
    doc = {"last_tick": (now or _now()).isoformat(timespec="seconds"), **status}
    doc["name"] = name
    path = folder / file_name(name)
    tmp = path.with_suffix(f".json.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    return path


def _parse_time(text) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def stopped(doc: Mapping, *, now: datetime | None = None) -> bool:
    """True when the queue says it is not running, its last tick is too old, or a tick
    still running is past its ``deadline`` (#645: a lander's tick validating for hours
    past what its settings allow is hung, not busy).

    >>> stopped({'running': True, 'last_tick': '2026-12-03T10:00:00+00:00', 'interval_s': 600},
    ...         now=datetime(2026, 12, 3, 10, 29, tzinfo=timezone.utc))
    False
    >>> stopped({'running': True, 'last_tick': '2026-12-03T10:00:00+00:00', 'interval_s': 600},
    ...         now=datetime(2026, 12, 3, 10, 31, tzinfo=timezone.utc))
    True
    >>> stopped({'running': True, 'last_tick': '2026-12-03T10:00:00+00:00', 'interval_s': 60000,
    ...          'deadline': '2026-12-03T16:15:00+00:00'},
    ...         now=datetime(2026, 12, 3, 16, 16, tzinfo=timezone.utc))
    True
    """
    if not doc.get("running", True):
        return True
    deadline = _parse_time(doc.get("deadline"))
    if deadline is not None and (now or _now()) > deadline:
        return True
    last = _parse_time(doc.get("last_tick"))
    interval = doc.get("interval_s")
    if last is None or not isinstance(interval, (int, float)) or interval <= 0:
        return last is None
    age = ((now or _now()) - last).total_seconds()
    return age > STOPPED_AFTER * interval


def read_all(
    name: str = "",
    *,
    queues_dir: str | Path | None = None,
    now: datetime | None = None,
) -> list[dict]:
    """Every queue's document (or only ``name``'s), each with ``stopped`` set, by name.

    A file that is not a JSON object is skipped: one broken writer must not hide the
    others.
    """
    folder = status_dir(queues_dir)
    wanted = file_name(name) if name else ""
    docs = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        if wanted and path.name != wanted:
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict):
            doc["stopped"] = stopped(doc, now=now)
            docs.append(doc)
    return docs


def _busy(doc: Mapping, now: datetime | None) -> str:
    """What a tick still running is at, from its ``gate_run`` and ``began`` (#645).

    >>> at = datetime(2026, 12, 3, 12, 30, tzinfo=timezone.utc)
    >>> _busy({'began': '2026-12-03T10:00:00+00:00',
    ...        'gate_run': {'n': 3, 'since': '2026-12-03T11:43:00+00:00'}}, at)
    ', gate run 3 for 47 min, the tick for 2 h 30 min'
    >>> _busy({}, at)
    ''
    """

    def since(text) -> str:
        moment = _parse_time(text)
        if moment is None:
            return ""
        hours, minutes = divmod(
            max(0, int(((now or _now()) - moment).total_seconds() // 60)), 60
        )
        return f" for {hours} h {minutes} min" if hours else f" for {minutes} min"

    run = doc.get("gate_run")
    out = ""
    if isinstance(run, Mapping) and since(run.get("since")):
        out += f", gate run {run.get('n')}{since(run['since'])}"
    if since(doc.get("began")):
        out += f", the tick{since(doc['began'])}"
    return out


def line(doc: Mapping, *, now: datetime | None = None) -> str:
    """One line for a person: name, state, what it waits on, how long a tick still
    running has run, counts.

    >>> line({'name': 'lander-o-app', 'state': 'validating', 'stopped': False,
    ...       'waiting_on': 'the gate', 'counts': {'ready': 2, 'held': 1},
    ...       'last_tick': '2026-12-03T10:00:00+00:00'})
    'lander-o-app: validating (waiting on the gate); ready 2, held 1; last tick 2026-12-03T10:00:00+00:00'
    >>> line({'name': 'cadence-deploy', 'state': 'off', 'running': False, 'stopped': True})
    'cadence-deploy: off'

    A lander the repository places elsewhere (``located``, #654) says where, and this
    box's old counts are left out:

    >>> line({'name': 'lander-o-app', 'stopped': True, 'counts': {'ready': 2},
    ...       'last_tick': '2026-12-01T10:00:00+00:00',
    ...       'located': {'where': 'elsewhere', 'host': 'twb',
    ...                   'last_tick': '2026-12-03T10:00:00+00:00'}})
    'lander-o-app: runs on twb; last tick 2026-12-03T10:00:00+00:00 (the status here is from 2026-12-01T10:00:00+00:00)'
    """
    moved = _moved(doc)
    if moved:
        return f"{doc.get('name')}: {moved}"
    if doc.get("state") == "off":
        state = "off"  # switched off on purpose: not a queue that stopped by itself
    elif doc.get("state") == "no status":
        state = "STOPPED (no status written here yet)"
    elif doc.get("state") == "not here":
        state = "never ran on this box"
    else:
        state = "STOPPED" if doc.get("stopped") else str(doc.get("state") or "running")
    out = f"{doc.get('name')}: {state}"
    if doc.get("waiting_on") and not doc.get("stopped"):
        out += f" (waiting on {doc['waiting_on']}{_busy(doc, now)})"
    if doc.get("stopped") and doc.get("deadline") and doc.get("running", True):
        out += (
            f" ({doc.get('stage') or 'running'} when last written, past its deadline "
            f"{doc['deadline']}: hung, or ended without a word)"
        )
    counts = doc.get("counts") or {}
    if counts:
        out += "; " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in counts.items())
    if doc.get("last_tick"):
        out += f"; last tick {doc['last_tick']}"
    found = doc.get("located") or {}
    if found.get("where") == "absent":
        out += f"; no tick on any box since {found.get('last_tick') or 'ever'}"
    elif found.get("where") == "here" and doc.get("state") == "not here":
        out = (
            f"{doc.get('name')}: runs on this box by its repository, but no status "
            "file is here (another data folder or config?)"
        )
        if found.get("last_tick"):
            out += f"; its heartbeat says {found['last_tick']}"
    elif found.get("where") == "here" and found.get("last_tick"):
        out += f"; its heartbeat says {found['last_tick']}"
    elif found.get("where") == "unknown":
        out += "; its repository was never switched to a lander"
    elif doc.get("located_error"):
        out += f"; where it runs is unknown ({doc['located_error']})"
    return out


def _moved(doc: Mapping) -> str:
    """What a lander's line says instead when its repository places it off this box or
    switched off, or ``''`` (#654): the status file here is not the lander's any more.

    >>> _moved({'located': {'where': 'off'}})
    'off (switched off on the repository)'
    >>> _moved({'located': {'where': 'here'}})
    ''
    """
    found = doc.get("located") or {}
    if found.get("where") == "off":
        return "off (switched off on the repository)"
    if found.get("where") != "elsewhere":
        return ""
    out = f"runs on {found.get('host') or 'another box'}"
    if found.get("last_tick"):
        out += f"; last tick {found['last_tick']}"
    if doc.get("last_tick"):
        out += f" (the status here is from {doc['last_tick']})"
    return out
