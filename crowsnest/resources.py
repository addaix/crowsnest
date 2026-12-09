"""The resource guard (#381): load, memory and disk, with the Claude sessions' share of each.

A machine running dozens of Claude Code sessions runs short of three things, often at
once: CPU (a load average of 60 to 145 on a ten-core Mac held up a merge queue), memory
(each idle session keeps a few hundred megabytes) and disk (a data volume at 99%, with an
agents' recycle bin larger than the free space). Nothing alerted on any of them. This
module reads all three every ``crowsnest guard tick`` when ``[guard] resources = true``,
pushes once when one crosses its threshold, and keeps one proposal for the person.

The reading (:func:`reading`), cheap enough for every tick (about a second)
    * **load**: the 1, 5 and 15-minute load averages and the 5-minute figure per core;
    * **memory**: :func:`crowsnest.pressure.reading` (available percent, pressure level);
    * **disk**: the data volume's ``free`` space (what ``df`` shows and what a program can
      count on) and, on macOS, ``free_with_purgeable`` (what Finder shows: free plus what
      the system can purge on demand, local snapshots and caches;
      ``NSURLVolumeAvailableCapacityForImportantUsageKey``, read through ``osascript``).
      The two differ by tens of gigabytes on a full Mac, and only ``free`` is certain;
    * **bin**: the agents' recycle bin (``agent-trash list --json``): items, size, oldest;
    * **processes**: one ``ps`` read, grouped into Claude process trees (each ``claude``
      process and everything under it). Each live session's tree is its share of memory
      (resident size) and CPU; the trees no live session owns are listed as
      ``unregistered`` (a headless ``claude -p``, a scheduled agent) and, when their parent
      is gone (``ppid`` 1), as orphans. The top processes overall come with them, so a
      load that is not Claude's (a sync client, an indexer) is named too.

Thresholds (``[guard]``, see :class:`crowsnest.config.GuardSettings`)
    ``load_per_core_above``, ``pressure_below_percent`` (memory, the key the older pressure
    check used), ``disk_free_below_percent`` / ``disk_free_below_gb`` (on ``free``) and
    ``bin_above_gb``; ``0`` turns one off. A figure is pushed when it crosses, once, and
    again only after it has cleared and crossed anew, at most every
    ``alert_every_hours``: never one push per tick. A disk alert names its causes: the
    bin, the local snapshots, what is purgeable, and the largest folders under
    ``scratch_roots`` (``du``, bounded, only when the disk crosses).

What it may do on its own
    Read, list, and, through the reaper, close what the reaper already calls safe
    (``[guard] reap = "apply"``, at most ``max_closes``). The close pass reads git for
    every idle session (measured: six minutes of CPU for eighty-five sessions), so it runs
    at most every ``propose_every_hours``, put off while the load is over its threshold
    (until twice that), and when memory, disk or the bin newly crosses. Everything else is one
    **proposal**, a single command line for the person: closing the sessions the reaper
    may not close alone (finished ones over ``max_closes``, ones that said they can be
    archived, and ones idle for ``propose_idle_days`` whose ledger says nothing: ``crowsnest
    close`` checks each again when it runs, and each can be resumed), and emptying what
    has been in the bin for ``bin_keep_days``. Emptying the bin is always the person's.

State is ``data_dir()/guard/resources.json``; ``crowsnest guard report`` renders it
(:func:`render`). Seams: ``ps=``, ``load=``, ``memory=``, ``disk=``, ``bin_list=``,
``du=``, ``snapshots=`` on the readers, ``finished=`` / ``reap=`` / ``notify=`` /
``state_path=`` / ``now=`` on :func:`check`.
"""

from __future__ import annotations

import html
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: Bytes in a gigabyte, as Finder and ``df -H`` count them.
GB = 1_000_000_000

#: Seconds a ``ps``, ``osascript``, ``agent-trash`` or ``tmutil`` read may take.
READ_TIMEOUT_S = 20.0

#: Seconds all the ``du`` reads of one disk alert may take together.
DU_BUDGET_S = 90.0

#: How many sessions, processes and folders a reading, a push and the page name.
TOP = 5

#: Folders whose largest children a disk alert names when ``[guard] scratch_roots`` is
#: empty: the caches every Mac and Linux user has.
DFLT_SCRATCH_ROOTS = ("~/Library/Caches", "~/.cache")

#: How long after a figure crossed the close pass may run again for it (a new crossing
#: right after a pass does not start another).
PROPOSE_RETRY_HOURS = 1.0

#: The figures, in the order a push and the page give them.
FIGURES = ("load", "memory", "disk", "bin")

#: How many closes the page lists.
CLOSED_KEPT = 20


# --------------------------------------------------------------------------------------
# Processes


@dataclass(frozen=True)
class Proc:
    """One line of ``ps``: sizes in kilobytes, ``cpu`` in percent of one core."""

    pid: int
    ppid: int
    rss_kb: int
    cpu: float
    age_s: int
    command: str

    @property
    def program(self) -> str:
        """The program's file name, without its arguments or folder; for an interpreter,
        the script or module it runs too (:func:`program_of`)."""
        return program_of(self.command)


#: Programs named by what they run: ``python`` alone says nothing about the load.
INTERPRETERS = (
    "python",
    "node",
    "ruby",
    "perl",
    "bash",
    "sh",
    "zsh",
    "uv",
    "deno",
    "bun",
)


def program_of(command: str) -> str:
    """A command line's program, and for an interpreter the script or module it runs.

    >>> program_of('/usr/bin/python3.12 /x/bin/crowsnest publish --all-homes')
    'python3.12 crowsnest publish'
    >>> program_of('python -m pytest -q'), program_of('/Applications/Dropbox.app/Contents/MacOS/Dropbox /x')
    ('python -m pytest', 'Dropbox')
    >>> program_of('node (vitest 2)')
    'node (vitest 2)'
    """
    words = command.split()
    if not words:
        return ""
    name = os.path.basename(words[0]) or words[0]
    if not name.rstrip("0123456789.").startswith(INTERPRETERS):
        return name
    rest = words[1:]
    if rest and rest[0].startswith("("):
        return " ".join([name, *rest[:2]])
    while rest and rest[0].startswith("-") and rest[0] != "-m":
        rest = rest[1:]
    if rest[:1] == ["-m"] and len(rest) > 1:
        return f"{name} -m {rest[1]}"
    if not rest:
        return name
    script = os.path.basename(rest[0])
    verb = rest[1] if len(rest) > 1 and not rest[1].startswith("-") else ""
    return " ".join(w for w in (name, script, verb) if w)


def _seconds(etime: str) -> int:
    """``ps``'s elapsed time, ``[[dd-]hh:]mm:ss``, in seconds.

    >>> _seconds('05:03'), _seconds('2:00:00'), _seconds('3-01:00:00'), _seconds('?')
    (303, 7200, 262800, 0)
    """
    days, _, rest = etime.rpartition("-")
    try:
        parts = [int(p) for p in rest.split(":")]
        total = int(days) * 86400 if days else 0
    except ValueError:
        return 0
    for part, unit in zip(reversed(parts), (1, 60, 3600)):
        total += part * unit
    return total


def parse_ps(text: str) -> list[Proc]:
    """The lines of ``ps -axww -o pid=,ppid=,rss=,pcpu=,etime=,command=``; a line it cannot
    read is skipped.

    >>> [p.program for p in parse_ps('  1 0 100 0.0 3-00:00:00 /sbin/launchd\\n'
    ...                              ' 42 1 2048 12.5 05:00 /usr/bin/claude --resume x\\n'
    ...                              'junk\\n')]
    ['launchd', 'claude']
    """
    out = []
    for line in text.splitlines():
        bits = line.split(None, 5)
        if len(bits) < 6:
            continue
        try:
            pid, ppid, rss = int(bits[0]), int(bits[1]), int(bits[2])
            cpu = float(bits[3])
        except ValueError:
            continue
        out.append(Proc(pid, ppid, rss, cpu, _seconds(bits[4]), bits[5]))
    return out


def dflt_ps() -> str:
    """This machine's process table, one ``ps`` call; ``""`` on any failure."""
    try:
        done = subprocess.run(
            ["ps", "-axww", "-o", "pid=,ppid=,rss=,pcpu=,etime=,command="],
            capture_output=True,
            text=True,
            timeout=READ_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def is_claude(command: str) -> bool:
    """Whether a command line runs Claude Code (:func:`crowsnest.guard._is_claude`).

    >>> is_claude('/Users/a/.local/bin/claude --resume x'), is_claude('/bin/zsh -c claude')
    (True, False)
    """
    from crowsnest.guard import _is_claude

    return _is_claude([part.encode() for part in command.split()])


def claude_trees(
    procs: Sequence[Proc], *, claude: Callable[[str], bool] = is_claude
) -> dict[int, list[Proc]]:
    """Each Claude process no other Claude process is above, with everything under it.

    >>> procs = parse_ps(' 1 0 1 0 1:00 launchd\\n 10 1 100 1 1:00 claude\\n'
    ...                  ' 11 10 50 2 1:00 node mcp\\n 12 11 5 0 1:00 claude -p\\n'
    ...                  ' 20 1 70 0 1:00 zsh\\n')
    >>> {root: [p.pid for p in tree]
    ...  for root, tree in claude_trees(procs, claude=lambda c: c.startswith('claude')).items()}
    {10: [10, 11, 12]}
    """
    by_pid = {p.pid: p for p in procs}
    children: dict[int, list[Proc]] = {}
    for p in procs:
        children.setdefault(p.ppid, []).append(p)

    def under_claude(p: Proc) -> bool:
        seen = set()
        parent = by_pid.get(p.ppid)
        while parent is not None and parent.pid not in seen:
            if claude(parent.command):
                return True
            seen.add(parent.pid)
            parent = by_pid.get(parent.ppid)
        return False

    trees = {}
    for p in procs:
        if not claude(p.command) or under_claude(p):
            continue
        tree, todo, seen = [], [p], set()
        while todo:
            node = todo.pop(0)
            if node.pid in seen:
                continue
            seen.add(node.pid)
            tree.append(node)
            todo.extend(children.get(node.pid, ()))
        trees[p.pid] = tree
    return trees


def _mb(kb: float) -> int:
    return round(kb / 1024)


def claude_usage(
    procs: Sequence[Proc],
    sessions: Sequence[Any],
    *,
    claude: Callable[[str], bool] = is_claude,
    top: int = TOP,
) -> dict:
    """The Claude trees' share of memory and CPU, by live session, with the trees no live
    session owns. ``sessions`` are :class:`crowsnest.registry.LiveSession`-like (``pid``,
    ``label``, ``session_id``, ``status``)."""
    trees = claude_trees(procs, claude=claude)
    owner = {s.pid: s for s in sessions}
    rows, stray = [], []
    for root, tree in trees.items():
        rss = sum(p.rss_kb for p in tree)
        cpu = round(sum(p.cpu for p in tree), 1)
        s = owner.get(root)
        if s is not None:
            rows.append(
                {
                    "name": getattr(s, "label", "") or getattr(s, "name", ""),
                    "session_id": s.session_id,
                    "status": s.status,
                    "pid": root,
                    "rss_mb": _mb(rss),
                    "cpu": cpu,
                    "processes": len(tree),
                }
            )
            continue
        head = tree[0]
        stray.append(
            {
                "pid": root,
                "ppid": head.ppid,
                "orphan": head.ppid == 1,
                "rss_mb": _mb(rss),
                "cpu": cpu,
                "age_hours": round(head.age_s / 3600, 1),
                "command": " ".join(head.command.split()[:3])[:120],
            }
        )
    all_rss = sum(p.rss_kb for p in procs) or 1
    all_cpu = sum(p.cpu for p in procs) or 1.0
    claude_rss = sum(r["rss_mb"] for r in rows) + sum(r["rss_mb"] for r in stray)
    claude_cpu = sum(r["cpu"] for r in rows) + sum(r["cpu"] for r in stray)
    return {
        "sessions": len(rows),
        "rss_mb": claude_rss,
        "cpu": round(claude_cpu, 1),
        "rss_share": round(100 * claude_rss * 1024 / all_rss, 1),
        "cpu_share": round(100 * claude_cpu / all_cpu, 1),
        "by_memory": sorted(rows, key=lambda r: -r["rss_mb"])[:top],
        "by_cpu": sorted(rows, key=lambda r: -r["cpu"])[:top],
        "unregistered": sorted(stray, key=lambda r: -r["rss_mb"]),
        "orphans": [r for r in stray if r["orphan"]],
    }


def top_processes(procs: Sequence[Proc], *, top: int = TOP) -> dict:
    """The busiest and largest processes of all, by program name only.

    >>> got = top_processes(parse_ps(' 1 0 10 90 1:00 /a/sync\\n 2 0 900 1 1:00 /b/db\\n'), top=1)
    >>> got['by_cpu'][0]['program'], got['by_memory'][0]['program']
    ('sync', 'db')
    """

    def row(p: Proc) -> dict:
        return {"pid": p.pid, "program": p.program, "cpu": p.cpu, "rss_mb": _mb(p.rss_kb)}

    return {
        "by_cpu": [row(p) for p in sorted(procs, key=lambda p: -p.cpu)[:top]],
        "by_memory": [row(p) for p in sorted(procs, key=lambda p: -p.rss_kb)[:top]],
    }


# --------------------------------------------------------------------------------------
# Load, disk, bin


def load_figure(
    *,
    getloadavg: Callable[[], tuple[float, float, float]] = os.getloadavg,
    cores: Callable[[], int | None] = os.cpu_count,
) -> dict:
    """The load averages and the 5-minute one per core.

    >>> load_figure(getloadavg=lambda: (60.0, 40.0, 20.0), cores=lambda: 10)['per_core']
    4.0
    """
    try:
        one, five, fifteen = getloadavg()
    except OSError as exc:
        return {"error": str(exc)}
    n = cores() or 1
    return {
        "1m": round(one, 2),
        "5m": round(five, 2),
        "15m": round(fifteen, 2),
        "cores": n,
        "per_core": round(five / n, 2),
    }


#: What ``osascript`` asks Foundation for: Finder's free space (free plus purgeable).
_IMPORTANT = (
    'ObjC.import("Foundation");'
    "var u=$.NSURL.fileURLWithPath({path});"
    'var d=u.resourceValuesForKeysError(["NSURLVolumeAvailableCapacityForImportantUsageKey"],null);'
    'String(ObjC.unwrap(d.objectForKey("NSURLVolumeAvailableCapacityForImportantUsageKey")))'
)


def dflt_important(path: str) -> int | None:
    """Finder's free space for ``path``'s volume, in bytes (free plus purgeable); ``None``
    off macOS or on any failure."""
    if sys.platform != "darwin":
        return None
    try:
        done = subprocess.run(
            [
                "osascript",
                "-l",
                "JavaScript",
                "-e",
                _IMPORTANT.format(path=json.dumps(path)),
            ],
            capture_output=True,
            text=True,
            timeout=READ_TIMEOUT_S,
            check=False,
        )
        return int(done.stdout.strip()) if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def data_volume() -> str:
    """The folder whose volume holds the person's data: ``/System/Volumes/Data`` on a Mac
    (``/`` there is the sealed system volume), else the home folder."""
    mac = "/System/Volumes/Data"
    return mac if sys.platform == "darwin" and os.path.isdir(mac) else str(Path.home())


def disk_figure(
    path: str | None = None,
    *,
    usage: Callable[[str], Any] = shutil.disk_usage,
    important: Callable[[str], int | None] = dflt_important,
) -> dict:
    """The volume's free space two ways: ``free_gb`` (certain) and ``free_with_purgeable_gb``
    (what Finder shows), with ``purgeable_gb`` between them.

    >>> from collections import namedtuple
    >>> U = namedtuple('U', 'total used free')
    >>> got = disk_figure('/d', usage=lambda p: U(4000 * GB, 3933 * GB, 67 * GB),
    ...                   important=lambda p: 204 * GB)
    >>> got['free_gb'], got['free_percent'], got['free_with_purgeable_gb'], got['purgeable_gb']
    (67.0, 1.7, 204.0, 137.0)
    """
    path = path or data_volume()
    try:
        got = usage(path)
    except OSError as exc:
        return {"path": path, "error": str(exc)}
    out = {
        "path": path,
        "total_gb": round(got.total / GB, 1),
        "free_gb": round(got.free / GB, 1),
        "free_percent": round(100 * got.free / got.total, 1) if got.total else None,
        "free_with_purgeable_gb": None,
        "purgeable_gb": None,
    }
    more = important(path)
    if isinstance(more, int) and more >= got.free:
        out["free_with_purgeable_gb"] = round(more / GB, 1)
        out["purgeable_gb"] = round((more - got.free) / GB, 1)
    return out


def dflt_bin_list() -> list[dict] | None:
    """``agent-trash list --json``; ``None`` when there is no bin tool or it fails."""
    exe = shutil.which("agent-trash")
    if not exe:
        return None
    try:
        done = subprocess.run(
            [exe, "list", "--json"],
            capture_output=True,
            text=True,
            timeout=READ_TIMEOUT_S,
            check=False,
        )
        got = json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return got if isinstance(got, list) else None


def _epoch(stamp: str) -> float | None:
    from datetime import datetime

    try:
        return datetime.fromisoformat(str(stamp)).timestamp()
    except ValueError:
        return None


def bin_figure(
    *,
    bin_list: Callable[[], list[dict] | None] = dflt_bin_list,
    keep_days: int = 7,
    now: float | None = None,
) -> dict | None:
    """The bin's items, size and oldest item, and how much has been there ``keep_days``.

    >>> day = 86400
    >>> got = bin_figure(bin_list=lambda: [{'size': 3 * GB, 'deleted': '2026-01-01T00:00:00'},
    ...                                    {'size': GB, 'deleted': '2026-01-09T00:00:00'}],
    ...                  keep_days=7, now=_epoch('2026-01-10T00:00:00'))
    >>> got['items'], got['gb'], got['oldest_days'], got['older_gb']
    (2, 4.0, 9.0, 3.0)
    >>> bin_figure(bin_list=lambda: None) is None
    True
    """
    items = bin_list()
    if items is None:
        return None
    now = time.time() if now is None else now
    size = older = 0
    oldest = None
    for item in items:
        n = item.get("size") if isinstance(item, Mapping) else None
        n = n if isinstance(n, int) and n > 0 else 0
        size += n
        at = _epoch(item.get("deleted", "")) if isinstance(item, Mapping) else None
        if at is None:
            continue
        oldest = at if oldest is None else min(oldest, at)
        if now - at >= keep_days * 86400:
            older += n
    return {
        "items": len(items),
        "gb": round(size / GB, 1),
        "oldest_days": round((now - oldest) / 86400, 1) if oldest else None,
        "keep_days": keep_days,
        "older_gb": round(older / GB, 1),
    }


# --------------------------------------------------------------------------------------
# The reading and its crossings


def reading(
    *,
    sessions: Sequence[Any] = (),
    settings: Any = None,
    ps: Callable[[], str] = dflt_ps,
    load: Callable[[], dict] = load_figure,
    memory: Callable[[], Mapping] | None = None,
    disk: Callable[[], dict] = disk_figure,
    bin_list: Callable[[], list[dict] | None] = dflt_bin_list,
    now: float | None = None,
) -> dict:
    """One reading of the machine: ``load``, ``memory``, ``disk``, ``bin``, ``claude`` (the
    sessions' share) and ``top`` (all processes). A figure that cannot be read carries an
    ``error`` (or is ``None`` for a missing bin tool); a reading never raises."""
    from crowsnest import pressure

    keep_days = getattr(settings, "bin_keep_days", 7)

    def safely(name: str, read: Callable[[], Any]) -> Any:
        try:
            return read()
        except Exception as exc:  # noqa: BLE001 -- a figure that fails is an error, not a crash
            return {"error": f"{name}: {type(exc).__name__}: {exc}"}

    procs = safely("ps", lambda: parse_ps(ps()))
    if isinstance(procs, dict):
        procs = []
    mem = dict(safely("memory", lambda: pressure.reading(read=memory)))
    usage = safely("claude", lambda: claude_usage(procs, sessions))
    total_mb = (pressure.number(mem.get("total")) or 0) / (1024 * 1024)
    if total_mb and isinstance(usage, dict) and "rss_mb" in usage:
        mem["claude_mb"] = usage["rss_mb"]
        mem["claude_percent"] = round(100 * usage["rss_mb"] / total_mb, 1)
    return {
        "at": time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now)
        ),
        "load": safely("load", load),
        "memory": mem,
        "disk": safely("disk", disk),
        "bin": safely(
            "bin", lambda: bin_figure(bin_list=bin_list, keep_days=keep_days, now=now)
        ),
        "claude": usage,
        "top": safely("top", lambda: top_processes(procs)),
    }


def crossed(got: Mapping, settings: Any) -> dict[str, str]:
    """Each figure past its threshold, with why; a threshold of ``0`` is off.

    >>> from crowsnest.config import GuardSettings
    >>> s = GuardSettings(resources=True, pressure_below_percent=10)
    >>> got = crossed({'load': {'per_core': 6.1, '5m': 61, 'cores': 10},
    ...                'memory': {'available_percent': 72.0},
    ...                'disk': {'free_gb': 67.0, 'free_percent': 1.7,
    ...                         'free_with_purgeable_gb': 204.0},
    ...                'bin': {'gb': 79.0}}, s)
    >>> for why in got.values():
    ...     print(why)
    load 61 on 10 cores (6.1 per core > 4)
    disk 67 GB free (1.7% < 5%); 204 GB with purgeable space
    the agents' bin holds 79 GB (> 20 GB)
    """
    from crowsnest import pressure

    out: dict[str, str] = {}
    load = got.get("load") or {}
    per_core = pressure.number(load.get("per_core"))
    if settings.load_per_core_above > 0 and per_core is not None:
        if per_core > settings.load_per_core_above:
            out["load"] = (
                f"load {load.get('5m'):g} on {load.get('cores')} cores "
                f"({per_core:g} per core > {settings.load_per_core_above:g})"
            )
    try:
        why = pressure.strained(
            got.get("memory") or {}, below_percent=settings.pressure_below_percent
        )
    except Exception:  # noqa: BLE001 -- a reading it cannot judge is no strain
        why = None
    if why:
        out["memory"] = why
    disk = got.get("disk") or {}
    free, percent = (
        pressure.number(disk.get("free_gb")),
        pressure.number(disk.get("free_percent")),
    )
    low = []
    if settings.disk_free_below_percent > 0 and percent is not None:
        if percent < settings.disk_free_below_percent:
            low.append(f"{percent:g}% < {settings.disk_free_below_percent:g}%")
    if settings.disk_free_below_gb > 0 and free is not None:
        if free < settings.disk_free_below_gb:
            low.append(f"< {settings.disk_free_below_gb:g} GB")
    if low and free is not None:
        more = pressure.number(disk.get("free_with_purgeable_gb"))
        tail = f"; {more:g} GB with purgeable space" if more is not None else ""
        out["disk"] = f"disk {free:g} GB free ({', '.join(low)}){tail}"
    gb = pressure.number((got.get("bin") or {}).get("gb"))
    if settings.bin_above_gb > 0 and gb is not None and gb > settings.bin_above_gb:
        out["bin"] = f"the agents' bin holds {gb:g} GB (> {settings.bin_above_gb:g} GB)"
    return out


# --------------------------------------------------------------------------------------
# Causes of a full disk


def dflt_snapshots() -> int | None:
    """How many local Time Machine snapshots the data volume holds (macOS); ``None`` elsewhere."""
    if sys.platform != "darwin" or not shutil.which("tmutil"):
        return None
    try:
        done = subprocess.run(
            ["tmutil", "listlocalsnapshots", "/"],
            capture_output=True,
            text=True,
            timeout=READ_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return sum(1 for line in done.stdout.splitlines() if "snapshot" in line.lower())


def dflt_du(root: str, *, timeout: float) -> list[tuple[str, int]]:
    """``root``'s children and their sizes in bytes (``du -sk`` one level down), largest
    first; ``[]`` when ``du`` fails or outlasts ``timeout``."""
    folder = Path(root).expanduser()
    if not folder.is_dir():
        return []
    try:
        done = subprocess.run(
            ["du", "-k", "-d", "1", str(folder)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for line in done.stdout.splitlines():
        size, _, path = line.partition("\t")
        if not path or Path(path) == folder:
            continue
        try:
            out.append((path, int(size) * 1024))
        except ValueError:
            continue
    return sorted(out, key=lambda pair: -pair[1])


def causes(
    got: Mapping,
    *,
    roots: Sequence[str] = (),
    du: Callable[..., list[tuple[str, int]]] = dflt_du,
    snapshots: Callable[[], int | None] = dflt_snapshots,
    budget_s: float = DU_BUDGET_S,
    top: int = TOP,
) -> dict:
    """What fills the disk: the bin, what is purgeable, the local snapshots, and the largest
    folders under ``roots`` (default :data:`DFLT_SCRATCH_ROOTS`), within ``budget_s``.

    >>> causes({'bin': {'gb': 79.0}, 'disk': {'purgeable_gb': 137.0}}, roots=['/r'],
    ...        du=lambda r, timeout: [('/r/big', 40 * GB), ('/r/small', GB)],
    ...        snapshots=lambda: 24, top=1)['largest']
    [{'path': '/r/big', 'gb': 40.0}]
    """
    found: list[tuple[str, int]] = []
    began = time.monotonic()
    for root in roots or DFLT_SCRATCH_ROOTS:
        left = budget_s - (time.monotonic() - began)
        if left <= 1:
            break
        found.extend(du(root, timeout=left))
    found.sort(key=lambda pair: -pair[1])
    return {
        "bin_gb": (got.get("bin") or {}).get("gb"),
        "purgeable_gb": (got.get("disk") or {}).get("purgeable_gb"),
        "snapshots": snapshots(),
        "largest": [{"path": p, "gb": round(n / GB, 1)} for p, n in found[:top]],
    }


# --------------------------------------------------------------------------------------
# The proposal


def proposal(found: Mapping | None, got: Mapping, settings: Any) -> dict:
    """The one command line for the person: close the sessions the reaper did not, and
    empty what has been in the bin ``bin_keep_days``.

    ``found`` is :func:`crowsnest.guard.finished`'s answer (``None``: not looked at this
    time). Proposed for closing: its finished sessions the reaper did not close, the ones
    idle ``propose_idle_days`` or more that it lists for review (their ledger says
    nothing), oldest first, and, on a line of its own kind, the ones that said they can
    be archived. The bin is proposed when it crossed ``bin_above_gb`` or the disk is
    short, and has something older than ``bin_keep_days``.

    >>> from crowsnest.config import GuardSettings
    >>> s = GuardSettings(resources=True)
    >>> plan = [{'session': {'session_id': 'a', 'name': 'x', 'idle_hours': 100}},
    ...         {'session': {'session_id': 'b', 'name': 'y', 'idle_hours': 10}},
    ...         {'session': {'session_id': 'c', 'name': 'z', 'idle_hours': 200}}]
    >>> got = proposal({'finished': [], 'review': ['a', 'b', 'c'], 'archivable': [],
    ...                 'plan': plan}, {'bin': {'gb': 79.0, 'older_gb': 60.0}}, s)
    >>> got['command']
    'crowsnest close -- c a; agent-trash empty --older-than 7 --yes'
    >>> got['sessions']
    [{'session_id': 'c', 'name': 'z', 'idle_days': 8.3, 'why': 'idle, its ledger says nothing'}, {'session_id': 'a', 'name': 'x', 'idle_days': 4.2, 'why': 'idle, its ledger says nothing'}]
    """
    from crowsnest import pressure

    rows = {}
    for row in (found or {}).get("plan") or ():
        s = row.get("session") if isinstance(row, Mapping) else None
        if isinstance(s, Mapping) and s.get("session_id"):
            rows[s["session_id"]] = s
    idle_min = settings.propose_idle_days * 24

    def entry(sid: str, why: str) -> dict:
        s = rows.get(sid, {})
        return {
            "session_id": sid,
            "name": s.get("name") or "",
            "idle_days": round((s.get("idle_hours") or 0) / 24, 1),
            "why": why,
        }

    archivable = [str(i) for i in (found or {}).get("archivable") or ()]
    picked = [
        entry(i, "its ledger says it is done")
        for i in (found or {}).get("finished") or ()
        if i not in archivable
    ]
    picked += [
        entry(i, "idle, its ledger says nothing")
        for i in (found or {}).get("review") or ()
        if (rows.get(i, {}).get("idle_hours") or 0) >= idle_min
    ]
    picked.sort(key=lambda e: -e["idle_days"])
    parts = []
    if picked:
        parts.append(
            "crowsnest close -- " + " ".join(shlex.quote(e["session_id"]) for e in picked)
        )
    if archivable:
        parts.append(
            "crowsnest close --archivable -- " + " ".join(map(shlex.quote, archivable))
        )
    bin_ = got.get("bin") or {}
    disk_short = "disk" in crossed(got, settings)
    gb, older = pressure.number(bin_.get("gb")), pressure.number(bin_.get("older_gb"))
    bin_crossed = (
        settings.bin_above_gb > 0 and gb is not None and gb > settings.bin_above_gb
    )
    empty = ""
    if (bin_crossed or disk_short) and older:
        keep = settings.bin_keep_days
        empty = (
            f"agent-trash empty --older-than {keep} --yes"
            if keep
            else "agent-trash empty --yes"
        )
        parts.append(empty)
    return {
        "command": "; ".join(parts),
        "sessions": picked,
        "archivable": [entry(i, "it said it can be archived") for i in archivable],
        "bin": {"command": empty, "frees_gb": older} if empty else None,
    }


# --------------------------------------------------------------------------------------
# One check, for `guard tick`


def _load_state(path: Path) -> dict:
    try:
        got = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _save_state(path: Path, state: Mapping) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, indent=1, default=str))
        os.replace(tmp, path)
    except OSError:
        pass


def _recent(value: Any, now: float, hours: float) -> bool:
    """Whether ``value`` is a time within ``hours`` before ``now`` (a future one is not)."""
    from crowsnest.pressure import number

    at = number(value)
    return at is not None and at <= now and now - at < hours * 3600


def _line(got: Mapping) -> list[str]:
    """The figures as short lines, for a push and the page."""
    lines = []
    load = got.get("load") or {}
    if "per_core" in load:
        lines.append(
            f"Load {load['1m']:g} / {load['5m']:g} / {load['15m']:g} on {load['cores']} "
            f"cores ({load['per_core']:g} per core)"
        )
    mem = got.get("memory") or {}
    if mem.get("available_percent") is not None:
        share = (
            f"; Claude {mem['claude_mb'] / 1024:.1f} GB ({mem['claude_percent']:g}%)"
            if mem.get("claude_mb") is not None and mem.get("claude_percent") is not None
            else ""
        )
        lines.append(f"Memory {mem['available_percent']:g}% available{share}")
    disk = got.get("disk") or {}
    if disk.get("free_gb") is not None:
        more = (
            f", {disk['free_with_purgeable_gb']:g} GB with purgeable space"
            if disk.get("free_with_purgeable_gb") is not None
            else ""
        )
        lines.append(
            f"Disk {disk['free_gb']:g} GB free ({disk['free_percent']:g}%){more}"
        )
    bin_ = got.get("bin") or {}
    if bin_.get("gb") is not None:
        oldest = (
            f", oldest {bin_['oldest_days']:g} days" if bin_.get("oldest_days") else ""
        )
        lines.append(f"Bin {bin_['gb']:g} GB in {bin_['items']} items{oldest}")
    claude = got.get("claude") or {}
    if claude.get("sessions") is not None and "cpu_share" in claude:
        lines.append(
            f"Claude: {claude['sessions']} sessions, {claude['cpu_share']:g}% of CPU, "
            f"{len(claude.get('unregistered') or ())} other claude processes "
            f"({len(claude.get('orphans') or ())} orphaned)"
        )
    return lines


def check(
    settings: Any,
    *,
    sessions: Sequence[Any] = (),
    read: Callable[..., dict] | None = None,
    finished: Callable[[], Mapping] | None = None,
    reap: Callable[[Sequence[str]], Mapping] | None = None,
    notify: Callable[[str, str], bool] | None = None,
    causes_of: Callable[[Mapping], Mapping] | None = None,
    state_path: str | Path,
    host: str = "",
    now: float | None = None,
) -> dict:
    """One resource check: read, decide which figures crossed, run the close pass when it
    is due, push once per crossing, and keep the state the page renders.

    ``finished`` (``() -> crowsnest.guard.finished()``) is the close pass; ``reap``
    (``(session ids) -> crowsnest.guard.reap()``), given only in ``reap = "apply"`` mode,
    closes what the reaper itself calls safe among the finished ones. ``notify(title,
    body) -> bool`` is the push. ``causes_of(reading)`` names a full disk's causes.
    """
    now = time.time() if now is None else now
    path = Path(state_path)
    state = _load_state(path)
    got = (read or reading)(sessions=sessions, settings=settings, now=now)
    over = crossed(got, settings)
    alerts = dict(state.get("alerts") or {})  # figure -> {"since", "pushed_at"}
    fresh, new = [], []
    for name in FIGURES:
        if name not in over:
            if name in alerts:
                alerts[name] = {"pushed_at": alerts[name].get("pushed_at")}
            continue
        held = alerts.get(name) or {}
        if held.get("since") is None:  # a new crossing
            held = {**held, "since": now}
            new.append(name)
            if not _recent(held.get("pushed_at"), now, settings.alert_every_hours):
                fresh.append(name)
        alerts[name] = held
    out: dict = {"reading": got, "crossed": over, "fresh": fresh}

    # The close pass: due by the clock, but put off while the load is over its threshold
    # (the pass is load, and closing idle sessions frees memory, not CPU) until it is
    # twice overdue; and run for a new memory, disk or bin crossing, unless one just ran.
    last_pass = state.get("passed_at")
    every = settings.propose_every_hours
    by_clock = not _recent(last_pass, now, every)
    overdue = not _recent(last_pass, now, 2 * every)
    relief = [n for n in new if n != "load"]
    due = (by_clock and ("load" not in over or overdue)) or bool(
        relief and not _recent(last_pass, now, PROPOSE_RETRY_HOURS)
    )
    if by_clock and not due:
        out["pass_deferred"] = "the load is high: the close pass waits"
    found = None
    closed: list[dict] = list(state.get("closed") or [])
    if due and finished is not None:
        try:
            found = finished()
        except Exception as exc:  # noqa: BLE001 -- the tick goes on without a pass
            out["pass_error"] = f"finished: {type(exc).__name__}: {exc}"
        state["passed_at"] = now
        if found is not None and reap is not None and found.get("finished"):
            try:
                reaped = reap(list(found["finished"]))
                out["reap"] = reaped
                done = [
                    c for c in reaped.get("closed") or () if c.get("result") == "closed"
                ]
                closed[:0] = [
                    {k: c.get(k) for k in ("at", "name", "session_id", "resume")}
                    for c in done
                ]
                gone = {c.get("session_id") for c in done}
                found = {
                    **found,
                    "finished": [i for i in found["finished"] if i not in gone],
                }
            except Exception as exc:  # noqa: BLE001 -- a failed close is a result
                out["reap_error"] = f"reap: {type(exc).__name__}: {exc}"
        state["proposal"] = proposal(found, got, settings)
        state["proposed_at"] = now
    elif state.get("proposal"):
        # The bin part follows the figures every tick; the sessions wait for the next pass.
        kept = state["proposal"]
        again = proposal(None, got, settings)
        parts = [
            p
            for p in kept.get("command", "").split("; ")
            if p and not p.startswith("agent-trash")
        ]
        if again["bin"]:
            parts.append(again["bin"]["command"])
        state["proposal"] = {**kept, "bin": again["bin"], "command": "; ".join(parts)}
    else:
        state["proposal"] = proposal(None, got, settings)
    out["proposal"] = state["proposal"]

    if "disk" in fresh and causes_of is not None:
        try:
            state["causes"] = causes_of(got)
        except Exception as exc:  # noqa: BLE001
            state["causes"] = {"error": f"{type(exc).__name__}: {exc}"}
    elif "disk" not in over:
        state.pop("causes", None)
    out["causes"] = state.get("causes")

    if fresh:
        title = ((host + ": ") if host else "") + "; ".join(over[n] for n in fresh)
        body = _push_body(got, over, state, fresh=fresh)
        sent = bool(notify and notify(title[:200], body))
        out["notified"] = sent
        if sent or notify is None:
            for name in fresh:
                alerts[name] = {**alerts[name], "pushed_at": now}
        else:  # not sent: the next tick tries again
            for name in fresh:
                alerts[name] = {k: v for k, v in alerts[name].items() if k != "since"}
    state["alerts"] = alerts
    state["reading"] = got
    state["crossed"] = over
    state["closed"] = closed[:CLOSED_KEPT]
    state["at"] = now
    _save_state(path, state)
    return out


def _push_body(
    got: Mapping, over: Mapping, state: Mapping, *, fresh: Sequence[str]
) -> str:
    """The push: every crossed figure, the figures, the causes, the top sessions and the
    proposal. ntfy shows about 4 KB; the page has the rest."""
    lines = [over[n] for n in FIGURES if n in over]
    lines += _line(got)
    cause = state.get("causes") or {}
    if cause.get("largest") or cause.get("snapshots"):
        bits = []
        if cause.get("snapshots"):
            bits.append(f"{cause['snapshots']} local snapshots")
        bits += [
            f"{Path(c['path']).name} {c['gb']:g} GB" for c in cause.get("largest") or ()
        ]
        lines.append("Disk: " + ", ".join(bits))
    claude = got.get("claude") or {}
    heavy = claude.get("by_memory") or ()
    if heavy:
        lines.append(
            "Largest sessions: "
            + ", ".join(
                f"{r['name'] or r['session_id'][:8]} {r['rss_mb']} MB" for r in heavy[:3]
            )
        )
    busy = (got.get("top") or {}).get("by_cpu") or ()
    if "load" in over and busy:
        lines.append(
            "Busiest: " + ", ".join(f"{p['program']} {p['cpu']:g}%" for p in busy[:3])
        )
    command = (state.get("proposal") or {}).get("command")
    if command:
        lines += ["Proposed (yours to run):", command]
    return "\n".join(lines)[:3800]


# --------------------------------------------------------------------------------------
# The page


_CSS = """
body{font:15px/1.45 -apple-system,system-ui,sans-serif;margin:0;padding:16px;
max-width:920px;color:#1d1d1f;background:#fbfbfd}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:22px 0 6px;
text-transform:uppercase;letter-spacing:.04em;color:#6e6e73}
.meta{color:#6e6e73;font-size:13px}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
.fig{border:1px solid #d2d2d7;border-radius:10px;padding:10px 12px;background:#fff}
.fig b{display:block;font-size:22px}.fig.over{border-color:#d70015;background:#fff5f5}
.fig .k{font-size:12px;color:#6e6e73;text-transform:uppercase;letter-spacing:.04em}
table{border-collapse:collapse;width:100%;font-size:14px}
td,th{text-align:left;padding:4px 8px;border-bottom:1px solid #e5e5ea;vertical-align:top}
th{font-weight:600;color:#6e6e73}td.n{text-align:right;font-variant-numeric:tabular-nums}
pre{white-space:pre-wrap;word-break:break-all;background:#f2f2f7;padding:10px;
border-radius:8px;font-size:13px}
@media (prefers-color-scheme:dark){body{background:#000;color:#f5f5f7}
.fig{background:#1c1c1e;border-color:#38383a}.fig.over{background:#3a0d0f;border-color:#ff453a}
pre{background:#1c1c1e}td,th{border-color:#38383a}}
"""


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _table(rows: Sequence[Mapping], cols: Sequence[tuple[str, str, bool]]) -> str:
    if not rows:
        return "<p class=meta>None.</p>"
    head = "".join(f"<th>{_e(label)}</th>" for _, label, _ in cols)
    body = "".join(
        "<tr>"
        + "".join(
            f"<td{' class=n' if num else ''}>{_e(r.get(key, ''))}</td>"
            for key, _, num in cols
        )
        + "</tr>"
        for r in rows
    )
    return f"<table><tr>{head}</tr>{body}</table>"


def render(state: Mapping, *, host: str = "") -> str:
    """The guard's page: the figures, the sessions and processes by memory and CPU, what
    was closed and what is proposed. Self-contained: no script, no request anywhere.

    >>> page = render({'reading': {'load': {'1m': 1, '5m': 2, '15m': 3, 'cores': 4,
    ...                'per_core': 0.5}}, 'crossed': {}, 'at': 0})
    >>> '<script' in page, 'Load' in page
    (False, True)
    """
    got = state.get("reading") or {}
    over = state.get("crossed") or {}
    load, mem = got.get("load") or {}, got.get("memory") or {}
    disk, bin_ = got.get("disk") or {}, got.get("bin") or {}
    claude, top = got.get("claude") or {}, got.get("top") or {}

    def fig(name: str, label: str, big: str, small: str) -> str:
        cls = "fig over" if name in over else "fig"
        note = f"<div class=meta>{_e(over[name])}</div>" if name in over else ""
        return (
            f"<div class='{cls}'><span class=k>{_e(label)}</span><b>{_e(big)}</b>"
            f"<span class=meta>{_e(small)}</span>{note}</div>"
        )

    figs = [
        fig(
            "load",
            "Load (5 min)",
            f"{load.get('5m', '?')}",
            f"{load.get('per_core', '?')} per core on {load.get('cores', '?')} cores; "
            f"1 min {load.get('1m', '?')}, 15 min {load.get('15m', '?')}",
        ),
        fig(
            "memory",
            "Memory available",
            f"{mem.get('available_percent', '?')}%",
            f"Claude sessions hold {round((mem.get('claude_mb') or 0) / 1024, 1)} GB "
            f"({mem.get('claude_percent', '?')}%)",
        ),
        fig(
            "disk",
            "Disk free",
            f"{disk.get('free_gb', '?')} GB ({disk.get('free_percent', '?')}%)",
            f"{disk.get('free_with_purgeable_gb', '?')} GB with purgeable space "
            f"(what Finder shows); {disk.get('purgeable_gb', '?')} GB purgeable",
        ),
        fig(
            "bin",
            "Agents' bin",
            f"{bin_.get('gb', '?')} GB",
            f"{bin_.get('items', '?')} items, oldest {bin_.get('oldest_days', '?')} days; "
            f"{bin_.get('older_gb', '?')} GB older than {bin_.get('keep_days', '?')} days",
        ),
    ]
    prop = state.get("proposal") or {}
    command = prop.get("command") or ""
    cause = state.get("causes") or {}
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(state.get("at") or 0)))
    passed = state.get("passed_at")
    passed_text = (
        time.strftime("%Y-%m-%d %H:%M", time.localtime(float(passed)))
        if passed
        else "not yet"
    )
    parts = [
        "<!doctype html><html><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>Guard{(' · ' + _e(host)) if host else ''}</title><style>{_CSS}</style>"
        "</head><body>",
        f"<h1>Resource guard{(' · ' + _e(host)) if host else ''}</h1>",
        f"<p class=meta>Read {_e(when)}. Close pass {_e(passed_text)}.</p>",
        "<div class=figs>" + "".join(figs) + "</div>",
        "<h2>Proposed (yours to run)</h2>",
        f"<pre>{_e(command)}</pre>"
        if command
        else "<p class=meta>Nothing to propose.</p>",
    ]
    if prop.get("sessions") or prop.get("archivable"):
        parts.append(
            _table(
                [*(prop.get("sessions") or ()), *(prop.get("archivable") or ())],
                [
                    ("name", "Session", False),
                    ("idle_days", "Idle days", True),
                    ("why", "Why", False),
                    ("session_id", "Id", False),
                ],
            )
        )
        parts.append(
            "<p class=meta><code>crowsnest close</code> checks each again before it closes "
            "it (resting, an empty prompt, nothing unlanded), and a closed session can be "
            "resumed: <code>crowsnest recent</code>.</p>"
        )
    if cause:
        parts.append("<h2>What fills the disk</h2>")
        bits = []
        if cause.get("bin_gb") is not None:
            bits.append(f"the bin: {cause['bin_gb']} GB")
        if cause.get("purgeable_gb") is not None:
            bits.append(f"purgeable: {cause['purgeable_gb']} GB")
        if cause.get("snapshots") is not None:
            bits.append(f"local snapshots: {cause['snapshots']}")
        parts.append(f"<p>{_e('; '.join(bits))}</p>")
        parts.append(
            _table(
                cause.get("largest") or (),
                [("path", "Folder", False), ("gb", "GB", True)],
            )
        )
    cols = [
        ("name", "Session", False),
        ("status", "Status", False),
        ("rss_mb", "MB", True),
        ("cpu", "CPU %", True),
        ("processes", "Processes", True),
    ]
    parts += [
        f"<h2>Claude sessions by memory ({_e(claude.get('sessions', '?'))} live, "
        f"{_e(claude.get('cpu_share', '?'))}% of CPU, {_e(claude.get('rss_share', '?'))}% of resident memory)</h2>",
        _table(claude.get("by_memory") or (), cols),
        "<h2>Claude sessions by CPU</h2>",
        _table(claude.get("by_cpu") or (), cols),
        "<h2>Other claude processes (no live session)</h2>",
        _table(
            claude.get("unregistered") or (),
            [
                ("pid", "Pid", True),
                ("orphan", "Orphan", False),
                ("age_hours", "Hours", True),
                ("rss_mb", "MB", True),
                ("cpu", "CPU %", True),
                ("command", "Command", False),
            ],
        ),
        "<h2>All processes by CPU</h2>",
        _table(
            top.get("by_cpu") or (),
            [
                ("program", "Program", False),
                ("pid", "Pid", True),
                ("cpu", "CPU %", True),
                ("rss_mb", "MB", True),
            ],
        ),
        "<h2>All processes by memory</h2>",
        _table(
            top.get("by_memory") or (),
            [
                ("program", "Program", False),
                ("pid", "Pid", True),
                ("rss_mb", "MB", True),
                ("cpu", "CPU %", True),
            ],
        ),
        "<h2>Closed by the guard</h2>",
        _table(
            list(state.get("closed") or ()),
            [
                ("at", "When (UTC)", False),
                ("name", "Session", False),
                ("resume", "Resume", False),
            ],
        ),
        "</body></html>",
    ]
    return "".join(parts)
