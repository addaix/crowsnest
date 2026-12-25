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
    check used), ``disk_free_below_percent`` / ``disk_free_below_gb`` (on ``free``),
    ``bin_stale_hours`` (the job that clears the agents' bin has not finished well for that
    long) and ``bin_above_gb`` (the bin's size, off by default: the job sees to it);
    ``0`` turns one off. A figure is pushed when it crosses, once, and
    again only after it has cleared and crossed anew, at most every
    ``alert_every_hours``: never one push per tick. A disk alert names its causes: the
    bin, the local snapshots, what is purgeable, and the largest folders under
    ``scratch_roots`` (``du``, bounded, only when the disk crosses).

What it may do on its own
    Read, list, and, through the reaper, close what the reaper already calls safe
    (``[guard] reap = "apply"``, at most ``max_closes``). The close pass reads git for
    every idle session (measured: six minutes of CPU for eighty-five sessions), so it runs
    at most every ``propose_every_hours``, put off while the load is over its threshold
    (until twice that), and when memory, swap or disk newly crosses. Everything else is one
    **proposal**, a single command line for the person, closing the sessions the reaper
    may not close alone (finished ones over ``max_closes``, ones that said they can be
    archived, and ones idle for ``propose_idle_days`` whose ledger says nothing: ``crowsnest
    close`` checks each again when it runs, and each can be resumed). It never proposes
    emptying the agents' bin: ``agent-trash trim``, on a schedule, deletes what has expired.

State is ``data_dir()/guard/resources.json``; ``crowsnest guard report`` renders it
(:func:`render`). Seams: ``ps=``, ``load=``, ``memory=``, ``disk=``, ``bin_list=``,
``du=``, ``snapshots=`` on the readers, ``finished=`` / ``reap=`` / ``notify=`` /
``state_path=`` / ``now=`` on :func:`check`.
"""

from __future__ import annotations

import contextlib
import html
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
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

#: How long a bias stays while the figure memory was short by cannot be read.
BIAS_UNKNOWN_HOURS = 1.0

#: The figures, in the order a push and the page give them.
FIGURES = ("load", "memory", "swap", "disk", "bin", "bin_errors", "queues")

#: The crossed figures under which an outside memory hog is biased (#646).
BIAS_ON = ("memory", "swap")

#: How many closes the page lists.
CLOSED_KEPT = 20

#: Minutes between two tries of a load handover that did not reach its handler (#635):
#: each try reads every box over ssh, on a box that is already overloaded.
HANDOVER_RETRY_MINUTES = 15.0

#: The figures whose pushed crossing runs the close pass early: closing sessions frees
#: memory (and, slowly, swap) and the disk's space.
EARLY_PASS = ("memory", "swap", "disk")
#: How long the bin's job must be seen overdue before it is said: a machine that wakes from
#: a long sleep reads as overdue until the job's next hourly run.
BIN_GRACE_HOURS = 2.0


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

    Its name goes into a push, so an argument is named only where it reads as a script's
    or a subcommand's name, and code given on the command line (``-c``) never is:

    >>> program_of('node https://ana:pw@example.org'), program_of('sh -c "deploy x"')
    ('node', 'sh')
    """
    words = command.split()
    if not words:
        return ""
    name = os.path.basename(words[0]) or words[0]
    name = name.partition("=")[0]  # a program may write its settings over its own name
    if _reads_as_a_token(name):
        return "a program"
    if not name.rstrip("0123456789.").startswith(INTERPRETERS):
        return name
    rest = words[1:]
    if rest and rest[0].startswith("("):
        return " ".join([name, *rest[:2]])
    while rest and rest[0].startswith("-") and rest[0] != "-m":
        if re.fullmatch(_CODE_GIVEN, rest[0]) or (
            rest[0] == "-e" and name.startswith(_CODE_AFTER_E)
        ):
            return name
        rest = rest[1:]
    if rest[:1] == ["-m"] and len(rest) > 1:
        return f"{name} -m {rest[1]}" if _is_a_script(rest[1]) else name
    if not rest or "://" in rest[0]:
        return name
    script = os.path.basename(rest[0])
    if not _is_a_script(script):
        return name
    verb = rest[1] if len(rest) > 1 and _SUBCOMMAND.fullmatch(rest[1]) else ""
    return " ".join(w for w in (name, script, verb) if w)


#: The flags after which an interpreter's code stands on the command line...
_CODE_GIVEN = r"-\w*c|-\w+e|--(?:eval|print|command)(?:=.*)?|-p"
#: ... and those of :data:`INTERPRETERS` that take it after ``-e``: to a shell, that is
#: "stop at the first error".
_CODE_AFTER_E = ("node", "ruby", "perl", "bun", "deno", "osascript")

#: A word that can be a subcommand: ``publish``, ``run-all``.
_SUBCOMMAND = re.compile(r"[a-z]{1,16}(?:[-_:][a-z]{1,16}){0,3}")


def _is_a_script(word: str) -> bool:
    """Whether ``word`` reads as a script's or a module's file name, never as a token.

    >>> [_is_a_script(w) for w in ("crowsnest", "test_a1.py", "a.b2", "a1b2c3d4e5f6a7b8", "k=v")]
    [True, True, True, False, False]
    """
    return bool(re.fullmatch(r"[\w.+-]{1,60}", word)) and not _reads_as_a_token(word)


def _reads_as_a_token(word: str) -> bool:
    from crowsnest.live import squeezed_note

    longest = max(re.split(r"[._+-]", word), key=len)
    return bool(squeezed_note(word) or len(longest) >= 12 and re.search(r"\d", longest))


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
    procs: Sequence[Proc],
    *,
    claude: Callable[[str], bool] = is_claude,
    roots: Collection[int] = (),
) -> dict[int, list[Proc]]:
    """Each process tree a Claude process heads, with everything under it.

    A tree's head is a registered session's pid (``roots``), whatever its command line
    says, or a Claude process no other head is above. A tree stops where another head's
    begins, so a session started from inside another one is its own tree.

    >>> procs = parse_ps(' 1 0 1 0 1:00 launchd\\n 10 1 100 1 1:00 claude\\n'
    ...                  ' 11 10 50 2 1:00 node mcp\\n 12 11 5 0 1:00 claude -p\\n'
    ...                  ' 13 10 7 0 1:00 claude --resume y\\n 20 1 70 0 1:00 zsh\\n')
    >>> is_c = lambda c: c.startswith('claude')
    >>> {r: [p.pid for p in t] for r, t in claude_trees(procs, claude=is_c).items()}
    {10: [10, 11, 13, 12]}
    >>> {r: [p.pid for p in t] for r, t in claude_trees(procs, claude=is_c, roots={10, 13}).items()}
    {10: [10, 11, 12], 13: [13]}
    """
    by_pid = {p.pid: p for p in procs}
    children: dict[int, list[Proc]] = {}
    for p in procs:
        if p.ppid != p.pid:
            children.setdefault(p.ppid, []).append(p)
    registered = set(roots)

    def heads_above(p: Proc) -> bool:
        seen = {p.pid}
        parent = by_pid.get(p.ppid)
        while parent is not None and parent.pid not in seen:
            if parent.pid in registered or claude(parent.command):
                return True
            seen.add(parent.pid)
            parent = by_pid.get(parent.ppid)
        return False

    heads = [
        p
        for p in procs
        if p.pid in registered or (claude(p.command) and not heads_above(p))
    ]
    head_pids = {h.pid for h in heads}
    trees = {}
    for head in heads:
        tree, todo, seen = [], [head], set()
        while todo:
            node = todo.pop(0)
            if node.pid in seen or (node is not head and node.pid in head_pids):
                continue
            seen.add(node.pid)
            tree.append(node)
            todo.extend(children.get(node.pid, ()))
        trees[head.pid] = tree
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
    owner = {s.pid: s for s in sessions}
    trees = claude_trees(procs, claude=claude, roots=owner)
    rows, stray = [], []
    for root, tree in trees.items():
        rss = sum(p.rss_kb for p in tree)
        cpu = round(sum(p.cpu for p in tree), 1)
        s = owner.get(root)
        if s is not None:
            rows.append(
                {
                    "name": getattr(s, "label", "") or getattr(s, "name", ""),
                    "public_name": getattr(s, "public_label", ""),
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


def login_unit(pid: int) -> str:
    """The systemd unit a process runs in, the last part of its cgroup path
    (``session-12.scope`` for an ssh login, ``crowsnest-guard.service``), so an outside
    process says where it came from; ``''`` where there is none (macOS, a gone pid)."""
    try:
        text = Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return unit_of_cgroup(text)


def cgroup_path(pid: int, *, proc: Path = Path("/proc")) -> str:
    """The whole cgroup path a process runs in (the unified line's, else the first
    v1 line's), so a caller can tell a user's process (``/user.slice/...``) from a
    system service (``/system.slice/...``); ``''`` where there is none."""
    try:
        text = (proc / str(int(pid)) / "cgroup").read_text(
            encoding="utf-8", errors="replace"
        )
    except (OSError, ValueError):
        return ""
    lines = [line.split(":", 2) for line in text.splitlines() if line.count(":") >= 2]
    lines.sort(key=lambda parts: parts[0] != "0")
    for _, _, path in lines:
        if path.strip():
            return path.strip()
    return ""


def unit_of_cgroup(text: str) -> str:
    """The unit in a ``/proc/<pid>/cgroup`` text: the unified (v2) line's path, else the
    first v1 line's, last part (each line is ``id:controllers:path``; a path may hold a
    colon).

    >>> unit_of_cgroup('0::/user.slice/user-0.slice/session-12.scope\\n')
    'session-12.scope'
    >>> unit_of_cgroup('12:pids:/system.slice/a:b.service\\n1:name=systemd:/x.scope\\n')
    'a:b.service'
    >>> unit_of_cgroup('0::/\\n'), unit_of_cgroup('')
    ('', '')
    """
    lines = [line.split(":", 2) for line in text.splitlines() if line.count(":") >= 2]
    lines.sort(key=lambda parts: parts[0] != "0")  # the unified hierarchy first
    for _, _, path in lines:
        path = path.strip().rstrip("/")
        if path:
            return path.rsplit("/", 1)[-1]
    return ""


def outside_claude(
    procs: Sequence[Proc],
    sessions: Sequence[Any] = (),
    *,
    claude: Callable[[str], bool] = is_claude,
    unit_of: Callable[[int], str] = login_unit,
    top: int = TOP,
) -> list[dict]:
    """The largest processes in no Claude tree, by memory (#646): the ones that can fill
    memory while every session, biased by the OOM tiers, is killed first. ``unit_of``
    says where each came from (:func:`login_unit`).

    >>> procs = parse_ps(' 10 1 100 1 1:00 claude\\n 11 10 50 2 1:00 node mcp\\n'
    ...                  ' 20 1 9000 3 1:00 python big.py\\n 21 1 70 0 1:00 zsh\\n')
    >>> [(r['pid'], r['program'], r['rss_mb']) for r in outside_claude(
    ...     procs, claude=lambda c: c.startswith('claude'), unit_of=lambda pid: '', top=2)]
    [(20, 'python big.py', 9), (21, 'zsh', 0)]
    """
    roots = {s.pid for s in sessions}
    inside = {
        p.pid
        for tree in claude_trees(procs, claude=claude, roots=roots).values()
        for p in tree
    }
    largest = sorted((p for p in procs if p.pid not in inside), key=lambda p: -p.rss_kb)
    return [
        {
            "pid": p.pid,
            "program": p.program,
            "rss_mb": _mb(p.rss_kb),
            "unit": unit_of(p.pid),
        }
        for p in largest[:top]
    ]


# --------------------------------------------------------------------------------------
# Load, disk, bin


def _getloadavg() -> tuple[float, float, float]:
    """``os.getloadavg``; Windows has none, and says so as an ``OSError``."""
    read = getattr(os, "getloadavg", None)
    if read is None:
        raise OSError("no load average on this system")
    return read()


def load_figure(
    *,
    getloadavg: Callable[[], tuple[float, float, float]] = _getloadavg,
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


def dflt_bin_cleared() -> dict | None:
    """What the bin's own job (``agent-trash trim``) says of its runs (:func:`bin_cleared`);
    ``None`` where it has never run, or there is no bin tool."""
    exe = shutil.which("agent-trash")
    if not exe:
        return None
    try:
        done = subprocess.run(
            [exe, "where"],
            capture_output=True,
            text=True,
            timeout=READ_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    root = done.stdout.strip()
    return bin_cleared(root) if done.returncode == 0 and root else None


def bin_cleared(root: str | Path) -> dict | None:
    """When the job of the bin at ``root`` last ran to its end (``finished``) and last did so
    with no error (``good``), in epoch seconds: its ``trim-last.json``, else the time of its
    first run (``trim-since``).

    >>> import tempfile
    >>> root = Path(tempfile.mkdtemp())
    >>> bin_cleared(root) is None
    True
    >>> _ = (root / 'trim-since').write_text('100.0')
    >>> bin_cleared(root)
    {'finished': 100.0, 'good': 100.0}
    >>> _ = (root / 'trim-last.json').write_text('{"finished": 200.0, "good": 150.0}')
    >>> bin_cleared(root)
    {'finished': 200.0, 'good': 150.0}
    """
    try:
        last = json.loads((Path(root) / "trim-last.json").read_text())
        return {name: float(last[name]) for name in ("finished", "good")}
    except (OSError, ValueError, TypeError, KeyError):
        pass
    try:
        began = float((Path(root) / "trim-since").read_text())
    except (OSError, ValueError):
        return None
    return {"finished": began, "good": began}


def _epoch(stamp: str) -> float | None:
    from datetime import datetime

    try:
        return datetime.fromisoformat(str(stamp)).timestamp()
    except ValueError:
        return None


def bin_figure(
    *,
    bin_list: Callable[[], list[dict] | None] = dflt_bin_list,
    cleared: Callable[[], Mapping | None] = lambda: None,
    keep_days: int = 7,
    now: float | None = None,
) -> dict | None:
    """The bin's items, size and oldest item, how much has been there ``keep_days``, and how
    many hours ago its job last finished, and last did with no error (``cleared()``, as
    :func:`bin_cleared`; ``None``: it never ran here).
    When the items cannot be listed the job's figure is still given: it may be what is wrong.

    >>> day = 86400
    >>> got = bin_figure(bin_list=lambda: [{'size': 3 * GB, 'deleted': '2026-01-01T00:00:00'},
    ...                                    {'size': GB, 'deleted': '2026-01-09T00:00:00'}],
    ...                  keep_days=7, now=_epoch('2026-01-10T00:00:00'))
    >>> got['items'], got['gb'], got['oldest_days'], got['older_gb']
    (2, 4.0, 9.0, 3.0)
    >>> bin_figure(bin_list=lambda: None) is None
    True
    """
    items, at = bin_list(), cleared()
    now = time.time() if now is None else now
    ago = {
        name: None if at is None else round((now - at[key]) / 3600, 1)
        for name, key in (("cleared_hours", "finished"), ("good_hours", "good"))
    }
    if items is None:
        return None if at is None else ago
    size = older = 0
    oldest = None
    for item in items:
        n = item.get("size") if isinstance(item, Mapping) else None
        n = n if isinstance(n, int) and n > 0 else 0
        size += n
        put = _epoch(item.get("deleted", "")) if isinstance(item, Mapping) else None
        if put is None:
            continue
        oldest = put if oldest is None else min(oldest, put)
        if now - put >= keep_days * 86400:
            older += n
    return {
        "items": len(items),
        "gb": round(size / GB, 1),
        "oldest_days": round((now - oldest) / 86400, 1) if oldest else None,
        "keep_days": keep_days,
        "older_gb": round(older / GB, 1),
        **ago,
    }


def _bin_overdue(state: dict, got: dict, settings: Any, *, now: float) -> None:
    """Note in ``got``'s bin figure why and for how long the bin's job has been seen overdue:
    :func:`crossed` says it once that has lasted ``overdue_wait`` hours.

    Overdue: it last finished over ``bin_stale_hours`` ago (or, after a clock change, in the
    future), it has never run and the bin holds something, or a bin seen before can no longer
    be read. ``state`` keeps since when, so a reading that fails in between neither begins the
    count again nor clears the alert.
    """
    from crowsnest import pressure

    limit = getattr(settings, "bin_stale_hours", 0)
    if limit <= 0:
        state.pop("bin_overdue", None)
        return
    bin_, was = got.get("bin"), state.get("bin_overdue") or {}
    if not isinstance(bin_, dict) or bin_.get("error"):
        if not state.get("bin_seen"):
            return
        bin_ = got["bin"] = {**(state.get("bin_ran") or {}), **(bin_ or {})}
        why, wait = was.get("why") or "cannot be read", was.get("wait") or limit
    else:
        state["bin_seen"] = True
        state["bin_ran"] = {k: bin_.get(k) for k in ("cleared_hours", "good_hours")}
        hours, wait = pressure.number(bin_.get("cleared_hours")), BIN_GRACE_HOURS
        if hours is None:
            why = "has never finished here" if bin_.get("items") else ""
            wait = limit  # a new bin's job has a day to run first
        elif hours > limit:
            why = f"last finished {hours:g} h ago (> {limit:g} h)"
        else:
            why = "last finished at a time still to come" if hours < -1 else ""
    if not why:
        state.pop("bin_overdue", None)
        return
    since = pressure.number(was.get("since"))
    since = now if since is None or since > now else since
    state["bin_overdue"] = {"since": since, "why": why, "wait": wait}
    bin_.update(
        overdue=why, overdue_hours=round((now - since) / 3600, 2), overdue_wait=wait
    )


# --------------------------------------------------------------------------------------
# The reading and its crossings


def dflt_queues(
    *,
    read: Callable[[], list[dict]] | None = None,
    local_repos: Callable[[], Iterable[str]] | None = None,
    config: str | Path | None = None,
) -> list[dict]:
    """This machine's landers and cadences (``read``, default
    :func:`crowsnest.queues.read_all`), each with ``stopped`` set, less the landers this
    box no longer carries (:func:`carried_queues` over ``local_repos``, default every key
    of ``[lander]`` in the ``config`` file, :func:`crowsnest.config.lander_repos`: a local
    read, no forge call on a tick)."""
    if read is None:
        from crowsnest.queues import read_all as read
    docs = read()
    if local_repos is None:
        from functools import partial

        from crowsnest.config import config_path, lander_repos

        if not config_path(config).is_file():
            # no config here (or the guard reads another one than the lander): nothing
            # says which landers this box carries, so keep every queue
            return docs
        local_repos = partial(lander_repos, path=config, tables_only=False)
    try:
        landers = list(local_repos())
    except Exception:  # noqa: BLE001 -- a config it cannot read keeps every queue
        return docs
    return carried_queues(docs, landers)


def carried_queues(docs: Any, landers: Iterable[str]) -> list[dict]:
    """``docs`` less a lander status whose repository has no ``[lander]`` table here (#659).

    A lander that moved to another box leaves its last status file on this one; read
    as stopped, it would alert about a lander ticking fine elsewhere, again after every
    ``alert_every_hours``. Cadences, and anything that is not a lander, are kept.

    >>> docs = [{'kind': 'lander', 'repo': 'Me/App'}, {'kind': 'lander', 'repo': 'me/gone'},
    ...         {'kind': 'cadence', 'name': 'deploy'}, {'kind': 'lander'}]
    >>> carried_queues(docs, ['me/app'])  # doctest: +NORMALIZE_WHITESPACE
    [{'kind': 'lander', 'repo': 'Me/App'}, {'kind': 'cadence', 'name': 'deploy'},
     {'kind': 'lander'}]
    """
    if not isinstance(docs, list):
        return []
    here = {str(repo).lower() for repo in landers}
    return [
        d
        for d in docs
        if not (
            isinstance(d, Mapping)
            and d.get("kind") == "lander"
            and d.get("repo")
            and str(d["repo"]).lower() not in here
        )
    ]


def stalled_queues(docs: Any) -> list[dict]:
    """The queues that stopped ticking on their own: ``stopped``, and not switched off.

    >>> stalled_queues([{'name': 'a', 'stopped': True, 'state': 'validating'},
    ...                 {'name': 'b', 'stopped': True, 'state': 'off'},
    ...                 {'name': 'c', 'stopped': False}, 'junk'])
    [{'name': 'a', 'stopped': True, 'state': 'validating'}]
    """
    if not isinstance(docs, list):
        return []
    return [
        d
        for d in docs
        if isinstance(d, Mapping) and d.get("stopped") and d.get("state") != "off"
    ]


def reading(
    *,
    sessions: Sequence[Any] = (),
    settings: Any = None,
    ps: Callable[[], str] = dflt_ps,
    load: Callable[[], dict] = load_figure,
    memory: Callable[[], Mapping] | None = None,
    disk: Callable[[], dict] = disk_figure,
    bin_list: Callable[[], list[dict] | None] = dflt_bin_list,
    bin_cleared: Callable[[], Mapping | None] = dflt_bin_cleared,
    queue_list: Callable[[], list[dict]] | None = None,
    writes: Callable[[Sequence[int]], Mapping] | None = None,
    swap: Callable[[], int | None] | None = None,
    config: str | Path | None = None,
    now: float | None = None,
) -> dict:
    """One reading of the machine: ``load``, ``memory``, ``disk``, ``bin``, ``queues``
    (its landers and cadences, ``queue_list()``, default :func:`dflt_queues` over the
    ``config`` file), ``claude`` (the sessions' share), ``top`` (all
    processes), ``outside`` (the largest processes in no Claude tree, #646), and ``writes``: each process's bytes written so far (``writes(pids)``,
    default :func:`crowsnest.diskio.written`), which :func:`check` turns into the biggest
    writers since the last tick. The disk figure adds ``swap_gb``, the disk swap takes
    (``swap()``, default :func:`crowsnest.diskio.swap_bytes`). A figure that cannot be read
    carries an ``error`` (or is ``None`` for a missing bin tool); a reading never raises."""
    from crowsnest import diskio, pressure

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
    disk_now = safely("disk", disk)
    swapped = safely("swap", swap or diskio.swap_bytes)
    if isinstance(disk_now, dict) and isinstance(swapped, int):
        disk_now = {**disk_now, "swap_gb": round(swapped / GB, 1)}

    def counters() -> dict:
        names = {p.pid: p.program for p in procs}
        got = (writes or diskio.written)(list(names))
        return {
            "counters": {
                str(pid): [start, count, names.get(pid, "?")]
                for pid, (start, count) in got.items()
            }
        }

    return {
        "at": time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now)
        ),
        "load": safely("load", load),
        "memory": mem,
        "disk": disk_now,
        "writes": safely("writes", counters),
        "bin": safely(
            "bin",
            lambda: bin_figure(
                bin_list=bin_list, cleared=bin_cleared, keep_days=keep_days, now=now
            ),
        ),
        "queues": safely("queues", queue_list or (lambda: dflt_queues(config=config))),
        "claude": usage,
        "top": safely("top", lambda: top_processes(procs)),
        "outside": safely("outside", lambda: outside_claude(procs, sessions)),
    }


def crossed(got: Mapping, settings: Any) -> dict[str, str]:
    """Each figure past its threshold, with why; a threshold of ``0`` is off.

    >>> from crowsnest.config import GuardSettings
    >>> s = GuardSettings(resources=True, pressure_below_percent=10)
    >>> got = crossed({'load': {'per_core': 6.1, '5m': 61, 'cores': 10},
    ...                'memory': {'available_percent': 72.0},
    ...                'disk': {'free_gb': 67.0, 'free_percent': 1.7,
    ...                         'free_with_purgeable_gb': 204.0},
    ...                'bin': {'gb': 79.0, 'overdue': 'last finished 27 h ago (> 24 h)',
    ...                        'overdue_hours': 3.0, 'overdue_wait': 2.0}}, s)
    >>> for why in got.values():
    ...     print(why)
    load 61 on 10 cores (6.1 per core > 4)
    disk 67 GB free (1.7% < 5%); 204 GB with purgeable space
    the job that clears the agents' bin last finished 27 h ago (> 24 h)
    """
    from crowsnest import pressure

    out: dict[str, str] = {}
    load = got.get("load") or {}
    per_core = pressure.number(load.get("per_core"))
    if 0 < settings.load_per_core_above < (per_core or 0):
        out["load"] = (
            f"load {load.get('5m')} on {load.get('cores')} cores "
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
    used = pressure.number((got.get("memory") or {}).get("swap_used"))
    if 0 < settings.swap_above_gb < (used or 0) / GB:
        out["swap"] = f"swap {used / GB:.1f} GB used (> {settings.swap_above_gb:g} GB)"
    disk = got.get("disk") or {}
    free, percent = (
        pressure.number(disk.get("free_gb")),
        pressure.number(disk.get("free_percent")),
    )
    low = []
    if percent is not None and percent < settings.disk_free_below_percent:
        low.append(f"{percent:g}% < {settings.disk_free_below_percent:g}%")
    if free is not None and free < settings.disk_free_below_gb:
        low.append(f"< {settings.disk_free_below_gb:g} GB")
    if low and free is not None:
        more = pressure.number(disk.get("free_with_purgeable_gb"))
        tail = f"; {more:g} GB with purgeable space" if more is not None else ""
        out["disk"] = f"disk {free:g} GB free ({', '.join(low)}){tail}"
    bin_ = got.get("bin") or {}
    gb = pressure.number(bin_.get("gb"))
    lasted = pressure.number(bin_.get("overdue_hours"))
    said = []
    if lasted is not None and lasted >= (pressure.number(bin_.get("overdue_wait")) or 0):
        said.append(f"the job that clears the agents' bin {bin_.get('overdue')}")
    if settings.bin_above_gb > 0 and gb is not None and gb > settings.bin_above_gb:
        said.append(f"the agents' bin holds {gb:g} GB (> {settings.bin_above_gb:g} GB)")
    if said:
        out["bin"] = "; ".join(said)
    good, limit = pressure.number(bin_.get("good_hours")), settings.bin_stale_hours
    ran = pressure.number(bin_.get("cleared_hours"))
    if ran is not None and 0 < limit < (good or 0) and ran <= limit:
        out["bin_errors"] = (
            "the job that clears the agents' bin runs, but has met errors for "
            f"{good:g} h: `agent-trash trim --yes` names them"
        )
    stalled = stalled_queues(got.get("queues"))
    if getattr(settings, "watch_queues", True) and stalled:
        names = ", ".join(
            f"{d.get('name')} (last tick {d.get('last_tick') or 'never'})"
            for d in stalled
        )
        out["queues"] = f"stopped ticking: {names}"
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
    return count_snapshots(done.stdout)


def count_snapshots(text: str) -> int:
    """The snapshots ``tmutil listlocalsnapshots`` lists, under its header line.

    >>> count_snapshots('Snapshots for volume group containing disk /:\\n'
    ...                 'com.apple.TimeMachine.2026-12-08-162408.local\\n'
    ...                 'com.apple.TimeMachine.2026-12-08-172408.local\\n')
    2
    """
    return sum(
        1
        for line in text.splitlines()
        if line.strip() and not line.rstrip().endswith(":")
    )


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


def command_of(prop: Mapping) -> str:
    """The proposal as the one line the person runs (its parts joined with ``; ``).

    >>> command_of({'sessions': [{'session_id': 'a b'}], 'archivable': [{'session_id': 'c'}]})
    "crowsnest close --all-homes -- 'a b'; crowsnest close --all-homes --archivable -- c"
    >>> command_of({})
    ''
    """
    parts = []
    picked = [e["session_id"] for e in prop.get("sessions") or ()]
    if picked:
        # the tick reads every local home: the line must too, even run by a session (#181)
        parts.append(
            "crowsnest close --all-homes -- " + " ".join(map(shlex.quote, picked))
        )
    archivable = [e["session_id"] for e in prop.get("archivable") or ()]
    if archivable:
        parts.append(
            "crowsnest close --all-homes --archivable -- "
            + " ".join(map(shlex.quote, archivable))
        )
    return "; ".join(parts)


def _why_kept(row: Mapping, fallback: str) -> str:
    kept = row.get("keep_because") if isinstance(row, Mapping) else None
    return str(kept[0]) if isinstance(kept, list) and kept else fallback


def proposal(
    found: Mapping | None,
    got: Mapping,
    settings: Any,
    *,
    sessions: Sequence[Any] = (),
    closed: Sequence[str] = (),
) -> dict:
    """The proposal for the person: close the sessions the reaper did not
    (:func:`command_of` makes it one line).

    ``found`` is :func:`crowsnest.guard.finished`'s answer (``None``: not looked at this
    time). Proposed for closing: its finished sessions the reaper did not close, the ones
    idle ``propose_idle_days`` or more that it lists for review (their ledger does not say
    they are done), oldest first, and, as a part of its own, the ones that said they can
    be archived. ``closed`` (ids the reaper just closed) are left out. Each entry keeps
    the session's registry status time from ``sessions``: :func:`still_proposed` drops one
    that has done anything since, and a session not live now is not proposed.

    >>> from types import SimpleNamespace as S
    >>> from crowsnest.config import GuardSettings
    >>> s = GuardSettings(resources=True)
    >>> plan = [{'session': {'session_id': i, 'name': n, 'idle_hours': h}}
    ...         for i, n, h in (('a', 'x', 100), ('b', 'y', 10), ('c', 'z', 200))]
    >>> live = [S(session_id=i, status_since=1.0) for i in 'abc']
    >>> got = proposal({'finished': [], 'review': ['a', 'b', 'c'], 'archivable': [],
    ...                 'plan': plan}, {}, s, sessions=live)
    >>> command_of(got)
    'crowsnest close --all-homes -- c a'
    >>> [(e['name'], e['idle_days']) for e in got['sessions']]
    [('z', 8.3), ('x', 4.2)]
    """
    live = {s.session_id: getattr(s, "status_since", None) for s in sessions}
    rows = {}
    for row in (found or {}).get("plan") or ():
        r = row.get("session") if isinstance(row, Mapping) else None
        if isinstance(r, Mapping) and r.get("session_id"):
            rows[r["session_id"]] = row
    idle_min = settings.propose_idle_days * 24
    gone = set(closed)

    def entry(sid: str, why: str) -> dict:
        r = (rows.get(sid) or {}).get("session") or {}
        return {
            "session_id": sid,
            "name": r.get("name") or "",
            "idle_days": round((r.get("idle_hours") or 0) / 24, 1),
            "why": why,
            "status_since": live.get(sid),
        }

    def wanted(sid: str) -> bool:
        return sid not in gone and live.get(sid) is not None

    archivable = [str(i) for i in (found or {}).get("archivable") or () if wanted(str(i))]
    picked = [
        entry(i, "its ledger says it is done")
        for i in (found or {}).get("finished") or ()
        if i not in archivable and wanted(i)
    ]
    picked += [
        entry(i, _why_kept(rows.get(i) or {}, "its ledger does not say it is done"))
        for i in (found or {}).get("review") or ()
        if wanted(i)
        and (((rows.get(i) or {}).get("session") or {}).get("idle_hours") or 0)
        >= idle_min
    ]
    picked.sort(key=lambda e: -e["idle_days"])
    prop = {
        "sessions": picked,
        "archivable": [entry(i, "it said it can be archived") for i in archivable],
    }
    return {**prop, "command": command_of(prop)}


def still_proposed(prop: Mapping, got: Mapping, settings: Any, *, sessions) -> dict:
    """A stored proposal brought up to date without a pass: a session is kept only while
    it is live with the registry status time it had at the pass (one that has done
    anything since, or is gone, drops out).

    >>> from types import SimpleNamespace as S
    >>> from crowsnest.config import GuardSettings
    >>> prop = {'sessions': [{'session_id': 'a', 'status_since': 1.0},
    ...                      {'session_id': 'b', 'status_since': 1.0},
    ...                      {'session_id': 'c', 'status_since': 1.0}], 'archivable': []}
    >>> live = [S(session_id='a', status_since=1.0), S(session_id='b', status_since=9.0)]
    >>> still_proposed(prop, {}, GuardSettings(), sessions=live)['command']
    'crowsnest close --all-homes -- a'
    """
    live = {s.session_id: getattr(s, "status_since", None) for s in sessions}

    def same(e: Mapping) -> bool:
        at = e.get("status_since") if isinstance(e, Mapping) else None
        return at is not None and live.get(e.get("session_id")) == at

    out = {
        **prop,
        "sessions": [e for e in prop.get("sessions") or () if same(e)],
        "archivable": [e for e in prop.get("archivable") or () if same(e)],
    }
    out.pop("bin", None)  # a state written before the bin cleared itself
    return {**out, "command": command_of(out)}


# --------------------------------------------------------------------------------------
# One check, for `guard tick`


#: The shape each part of the state must have; a part that does not is read as empty, so
#: a state file from another version, or a damaged one, never stops the guard.
_STATE_SHAPES = {
    "alerts": dict,
    "closed": list,
    "proposal": dict,
    "causes": dict,
    "write_counters": dict,
    "writes_window": list,
    "free_history": list,
    "beacon": dict,
    "handover": dict,
}


def _load_state(path: Path) -> dict:
    """The state file, each part checked (:data:`_STATE_SHAPES`); ``{}`` when unreadable.

    >>> import tempfile
    >>> bad = Path(tempfile.mkdtemp()) / 's.json'
    >>> _ = bad.write_text('{"alerts": {"disk": "x"}, "closed": 3, "at": 1}')
    >>> _load_state(bad)
    {'alerts': {}, 'at': 1}
    """
    try:
        got = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(got, dict):
        return {}
    for key, kind in _STATE_SHAPES.items():
        if key in got and not isinstance(got[key], kind):
            del got[key]
    alerts = got.get("alerts")
    if alerts is not None:
        got["alerts"] = {
            k: v for k, v in alerts.items() if k in FIGURES and isinstance(v, dict)
        }
    if "closed" in got:
        got["closed"] = [c for c in got["closed"] if isinstance(c, dict)]
    return got


def _save_state(path: Path, state: Mapping) -> str:
    """Write the state whole; why it could not be written, else ``""``."""
    from crowsnest.pressure import write_state

    return write_state(path, state, indent=1, default=str)


def _damage(
    state: Mapping, got: Mapping, settings: Any, *, sessions: Sequence[Any], now: float
) -> str:
    """Why this tick cannot be worked out from ``state`` (a value :func:`_load_state`
    does not look into), else ``""``. Tried on a copy; what fails without a state too is
    not the state's fault."""

    def attempt(doc: dict) -> str:
        every = dict.fromkeys(FIGURES, "")
        try:
            writers(
                doc, got, now=now, hours=getattr(settings, "writers_window_hours", 3.0)
            )
            _alerts(every, doc.get("alerts") or {}, now=now, every_hours=1.0)
            still_proposed(doc.get("proposal") or {}, got, settings, sessions=sessions)
            _push_body(got, every, doc, fresh=FIGURES)
        except Exception as exc:  # noqa: BLE001 -- the question asked
            return f"{type(exc).__name__}: {exc}"
        return ""

    why = attempt(json.loads(json.dumps(state)))
    return why if why and not attempt({}) else ""


def _bias_unknown(got: Mapping, state: Mapping, settings: Any, *, now: float) -> bool:
    """Whether a figure memory was short by at the last look cannot be read now: then
    nobody knows that memory is back, and the bias stays as it is, for at most
    :data:`BIAS_UNKNOWN_HOURS` after memory was last read as short."""
    from crowsnest.pressure import number

    was_short = state.get("bias_short")
    if not isinstance(was_short, list) or not settings.bias_outside_gb:
        return False
    if not _recent(state.get("bias_short_at"), now, BIAS_UNKNOWN_HOURS):
        return False
    memory = got.get("memory") or {}
    unread = {
        "memory": number(memory.get("available_percent")) is None
        and number(memory.get("pressure")) is None,
        "swap": number(memory.get("swap_used")) is None,
    }
    return any(unread.get(figure) for figure in was_short if isinstance(figure, str))


def _recent(value: Any, now: float, hours: float) -> bool:
    """Whether ``value`` is a time within ``hours`` before ``now`` (a future one is not)."""
    from crowsnest.pressure import number

    at = number(value)
    return at is not None and at <= now and now - at < hours * 3600


def _g(value: Any) -> str:
    """A figure for a line: ``?`` when it is missing."""
    from crowsnest.pressure import number

    n = number(value)
    return "?" if n is None else f"{n:g}"


def _line(got: Mapping) -> list[str]:
    """The figures as short lines, for a push, the tick's output and the page."""
    from crowsnest.pressure import number

    lines = []
    load = got.get("load") or {}
    if "per_core" in load:
        lines.append(
            f"Load {_g(load.get('1m'))} / {_g(load.get('5m'))} / {_g(load.get('15m'))} "
            f"on {load.get('cores')} cores ({_g(load.get('per_core'))} per core)"
        )
    mem = got.get("memory") or {}
    if mem.get("available_percent") is not None:
        share = (
            f"; Claude {_g(round(mem['claude_mb'] / 1024, 1))} GB "
            f"({_g(mem.get('claude_percent'))}%)"
            if isinstance(mem.get("claude_mb"), (int, float))
            else ""
        )
        swap = number(mem.get("swap_used"))
        swapped = f"; swap {swap / GB:.1f} GB used" if swap is not None else ""
        lines.append(f"Memory {_g(mem['available_percent'])}% available{swapped}{share}")
    disk = got.get("disk") or {}
    if disk.get("free_gb") is not None:
        more = (
            f", {_g(disk['free_with_purgeable_gb'])} GB with purgeable space"
            if disk.get("free_with_purgeable_gb") is not None
            else ""
        )
        lines.append(
            f"Disk {_g(disk['free_gb'])} GB free ({_g(disk.get('free_percent'))}%){more}"
        )
    bin_ = got.get("bin") or {}
    if bin_.get("gb") is not None:
        oldest = (
            f", oldest {_g(bin_['oldest_days'])} days" if bin_.get("oldest_days") else ""
        )
        ran = bin_.get("cleared_hours")
        ran = f", cleared {_g(ran)} h ago" if ran is not None else ""
        lines.append(f"Bin {_g(bin_['gb'])} GB in {bin_.get('items')} items{oldest}{ran}")
    if _writers_line(got.get("writes")):
        lines.append(_writers_line(got.get("writes")))
    docs = got.get("queues")
    if isinstance(docs, list) and docs:
        stalled = stalled_queues(docs)
        lines.append(
            f"Queues: {len(docs)}, "
            + (f"{len(stalled)} stopped ticking" if stalled else "all ticking")
        )
    claude = got.get("claude") or {}
    if claude.get("sessions") is not None and "cpu_share" in claude:
        lines.append(
            f"Claude: {claude['sessions']} sessions, {_g(claude['cpu_share'])}% of CPU, "
            f"{len(claude.get('unregistered') or ())} other claude processes "
            f"({len(claude.get('orphans') or ())} orphaned)"
        )
    return lines


def _top_gb(by_program: Mapping[str, int], *, top: int = TOP) -> list[dict]:
    rows = sorted(by_program.items(), key=lambda kv: -kv[1])[:top]
    return [{"program": name, "gb": round(n / GB, 2)} for name, n in rows if n > 0]


def writers(state: dict, got: dict, *, now: float, hours: float) -> dict:
    """The biggest writers since the last tick and over the last ``hours``, and how free
    space and swap changed over those hours; it moves the reading's raw counters into
    ``state`` (``write_counters``) and keeps a short history there (``writes_window``,
    ``free_history``). The first tick has nothing to compare with.

    >>> state = {}
    >>> got = {'writes': {'counters': {'7': [1, 5 * GB, 'sync']}},
    ...        'disk': {'free_gb': 60.0, 'swap_gb': 10.0}}
    >>> writers(state, got, now=0, hours=3)['since_last']
    []
    >>> got = {'writes': {'counters': {'7': [1, 9 * GB, 'sync'], '8': [2, GB, 'db']}},
    ...        'disk': {'free_gb': 50.0, 'swap_gb': 13.0}}
    >>> w = writers(state, got, now=600, hours=3)
    >>> w['since_last'], w['free_change_gb'], w['swap_change_gb']
    ([{'program': 'sync', 'gb': 4.0}, {'program': 'db', 'gb': 1.0}], -10.0, 3.0)
    """
    from crowsnest import diskio, pressure

    raw = got.get("writes") if isinstance(got.get("writes"), dict) else {}
    if "error" in raw:
        return {"error": raw["error"]}
    current = raw.get("counters") or {}

    def as_pids(doc: Mapping) -> tuple[dict, dict]:
        counts, names = {}, {}
        for key, value in doc.items():
            if isinstance(value, list) and len(value) == 3 and str(key).isdigit():
                counts[int(key)] = (value[0], value[1])
                names[int(key)] = value[2]
        return counts, names

    before, _ = as_pids(state.get("write_counters") or {})
    after, names = as_pids(current)
    first = "write_counters" not in state
    by_program: dict[str, int] = {}
    if not first:
        for pid, n in diskio.grew(before, after).items():
            by_program[names[pid]] = by_program.get(names[pid], 0) + n
    state["write_counters"] = current
    window = [
        w
        for w in state.get("writes_window") or ()
        if isinstance(w, list) and len(w) == 2 and _recent(w[0], now, hours)
    ]
    if by_program:
        window.append([now, {k: v for k, v in by_program.items() if v >= GB // 1000}])
    state["writes_window"] = window
    summed: dict[str, int] = {}
    for _, row in window:
        for name, n in (row or {}).items():
            summed[name] = summed.get(name, 0) + int(n)
    disk = got.get("disk") or {}
    free, swap = (
        pressure.number(disk.get("free_gb")),
        pressure.number(disk.get("swap_gb")),
    )
    history = [
        h
        for h in state.get("free_history") or ()
        if isinstance(h, list) and len(h) == 3 and _recent(h[0], now, hours)
    ]
    if free is not None:
        history.append([now, free, swap])
    state["free_history"] = history
    oldest = history[0] if history else None

    def change(i: int, value: float | None) -> float | None:
        if oldest is None or value is None or oldest[i] is None or oldest is history[-1]:
            return None
        return round(value - oldest[i], 1)

    return {
        "since_last": _top_gb(by_program),
        "window": _top_gb(summed),
        "window_hours": hours,
        "since": oldest[0] if oldest else None,
        "free_change_gb": change(1, free),
        "swap_change_gb": change(2, swap),
        "processes": len(after),
    }


def _alerts(
    over: Mapping, alerts: Mapping, *, now: float, every_hours: float
) -> tuple[dict, list[str], list[str]]:
    """Each figure's alert state this tick, the figures whose crossing began now, and the
    figures to push now.

    A figure's state is ``since`` (when its crossing began), ``pending`` (the crossing has
    not been pushed yet) and ``pushed_at``. A crossing is pending from its start until a
    push for it goes out; it is pushed once ``pushed_at`` is ``every_hours`` old, so one
    that recrosses inside the window is pushed when the window ends, and a push that
    failed stays pending for the next tick without starting a new crossing.
    """
    states, new, due = {}, [], []
    for name in FIGURES:
        held = dict(alerts.get(name) or {})
        if name not in over:
            if held.get("pushed_at") is not None:
                states[name] = {"pushed_at": held["pushed_at"]}
            continue
        if held.get("since") is None:
            held.update(since=now, pending=True)
            new.append(name)
        if held.get("pending") and not _recent(held.get("pushed_at"), now, every_hours):
            due.append(name)
        states[name] = held
    return states, new, due


def check(
    settings: Any,
    *,
    sessions: Sequence[Any] = (),
    read: Callable[..., dict] | None = None,
    finished: Callable[[], Mapping] | None = None,
    reap: Callable[[Sequence[str]], Mapping] | None = None,
    notify: Callable[[str, str], bool] | None = None,
    causes_of: Callable[[Mapping], Mapping] | None = None,
    beacon: Callable[..., Mapping] | None = None,
    history: Callable[[Mapping], Any] | None = None,
    handover: Callable[[Mapping, Mapping, float], Mapping] | None = None,
    bias: Callable[..., Mapping] | None = None,
    state_path: str | Path,
    host: str = "",
    now: float | None = None,
) -> dict:
    """One resource check: read, decide which figures crossed, run the close pass when it
    is due, push once per crossing, and keep the state the page renders.

    ``finished`` (``() -> crowsnest.guard.finished()``) is the close pass; ``None`` runs
    none (``reap = "off"``), and nothing is then proposed. ``reap`` (``(session ids)
    -> crowsnest.guard.reap()``), given only in ``reap = "apply"`` mode, closes what the
    reaper itself calls safe among the finished ones. ``notify(title, body) -> bool`` is
    the push. ``causes_of(reading)`` names a full disk's causes, once per crossing.
    ``beacon(reading, crossed, last=<its previous result>) -> result`` hands the tick to
    another monitor (:func:`crowsnest.beacon.publish`, ``[guard] beacon``); ``None``
    (the default) hands it nowhere, and the state then carries no ``beacon`` key.
    ``history(row)`` keeps one line per tick (:func:`crowsnest.history.sample` of the
    reading, the live sessions' statuses and the crossed figures; default store
    :func:`crowsnest.history.appender`); ``None`` keeps none. It runs after the state is
    saved, and a failure is ``history_error`` in the result, never the tick's.
    ``handover(reading, crossed, minutes) -> {"delivered": bool, ...}`` hands a load
    crossing that has lasted ``handover_after_minutes`` to an agent (#635,
    ``[guard] handler``): once per crossing, tried again each tick until it is delivered.
    Its result is ``handover`` in the result and the state; ``None`` hands nothing on.
    ``bias(reading, short=) -> {"set", "restored", "skipped", "errors"}`` runs each tick,
    ``short`` while memory or swap is crossed (:data:`BIAS_ON`): it moves an outside
    memory hog ahead of the sessions in the OOM order then, and puts it back after (#646,
    ``[guard] bias_outside_gb``, :func:`crowsnest.guard.bias_outside`, which keeps its
    own journal). Its result is ``biased`` when it did or found anything; a failure is
    ``biased: {"error": ...}``, never the tick's; ``None`` biases nothing. It runs before
    everything slow, and not at all when the figure memory was short by cannot be read.

    A state that cannot be written (a full disk) is ``state_error``: no close pass and no
    handover run, and the pushes say so. What was pushed is then remembered by
    :class:`crowsnest.pressure.Unsaved`, or, where that cannot be, pushed again. One whose values stop
    the check is kept beside it as ``.damaged`` and begun again (``state_reset`` says why).

    The pass runs every ``propose_every_hours`` (``0``: never), waits while the load is
    over its threshold until it is twice overdue, and runs early when a memory, swap or disk
    crossing is pushed (:data:`EARLY_PASS`), at most every quarter of that interval (and never within
    :data:`PROPOSE_RETRY_HOURS`), and not while the load waits it. Its time is saved
    before it starts, so a tick killed during it does not run it again at once.
    """
    from crowsnest import pressure

    now = time.time() if now is None else now
    path = Path(state_path)
    state = _load_state(path)
    got = (read or reading)(sessions=sessions, settings=settings, now=now)
    damage = _damage(state, got, settings, sessions=sessions, now=now) if state else ""
    if damage:  # it would stop every later tick too: kept aside, and begun again
        state = {}
        with contextlib.suppress(OSError):
            os.replace(path, path.with_name(f"{path.name}.damaged"))
    got["writes"] = writers(
        state, got, now=now, hours=getattr(settings, "writers_window_hours", 3.0)
    )
    _bin_overdue(state, got, settings, now=now)
    over = crossed(got, settings)
    unsaved = pressure.Unsaved(path)
    held = dict(state.get("alerts") or {})
    for name in FIGURES:  # the state as written says crossed, but it cleared since then
        gone = unsaved.said_at(f"cleared-{name}") if held.get(name) else None
        if gone is None:
            continue
        said = unsaved.said_at(name, now=now)
        if said is not None and said >= gone:  # and crossed again, and that was said
            held[name] = {"since": said, "pushed_at": said, "pending": False}
        else:
            held[name] = {"pushed_at": held[name].get("pushed_at")}
    alerts, new, fresh = _alerts(
        over, held, now=now, every_hours=settings.alert_every_hours
    )
    cleared = [n for n in FIGURES if (held.get(n) or {}).get("since") and n not in over]
    out: dict = {"reading": got, "crossed": over, "fresh": fresh}
    for name in fresh:  # said while the state could not be written, which forgot it
        # still pending: it may have cleared and crossed again since, which nothing knows
        if unsaved.recently(name, now=now, hours=settings.alert_every_hours):
            said_at = unsaved.said_at(name, now=now)
            alerts[name] = {**alerts[name], "pushed_at": said_at}
    tell = [
        name
        for name in fresh
        if not _recent(alerts[name].get("pushed_at"), now, settings.alert_every_hours)
    ]
    told: list[str] = []
    if damage:
        out["state_reset"] = damage

    def kept() -> bool:
        """Write the state now; whether it could be. What must happen once only is done
        after this says yes: the next tick reads what was done from the state."""
        why = _save_state(path, state)
        out.pop("state_error", None)
        if why:
            out["state_error"] = why
        return not why

    if bias is not None:  # first: what follows may take minutes, or be stopped
        short = [figure for figure in BIAS_ON if figure in over]
        if short or not _bias_unknown(got, state, settings, now=now):
            state["bias_short"] = short
            state["bias_short_at"] = now if short else None
            try:
                done = dict(bias(got, short=bool(short)))
            except Exception as exc:  # noqa: BLE001 -- the tick goes on; tried next tick
                done = {"error": f"{type(exc).__name__}: {exc}"}
            if any(done.values()):
                out["biased"] = done

    last_pass = state.get("passed_at")
    every = settings.propose_every_hours
    if every > 0 and finished is not None:
        by_clock = not _recent(last_pass, now, every)
        overdue = not _recent(last_pass, now, 2 * every)
        early = any(n in fresh for n in EARLY_PASS) and not _recent(
            last_pass, now, max(PROPOSE_RETRY_HOURS, every / 4)
        )
        due = (by_clock or early) and ("load" not in over or overdue)
        if (by_clock or early) and not due:
            out["pass_deferred"] = "the load is high: the close pass waits"
    else:
        due = False
    closed: list[dict] = list(state.get("closed") or [])
    if due:
        state["passed_at"] = now
        if not kept():  # the pass would run again at every tick
            due = False
            state["passed_at"] = last_pass
            out["pass_deferred"] = "the guard's state cannot be written: no close pass"
    if due:
        found, gone = None, []
        try:
            found = finished()
        except Exception as exc:  # noqa: BLE001 -- the tick goes on without a pass
            out["pass_error"] = f"finished: {type(exc).__name__}: {exc}"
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
                gone = [c.get("session_id") for c in done]
            except Exception as exc:  # noqa: BLE001 -- a failed close is a result
                out["reap_error"] = f"reap: {type(exc).__name__}: {exc}"
        if found is not None:
            state["proposal"] = proposal(
                found, got, settings, sessions=sessions, closed=gone
            )
            state["proposed_at"] = now
    if not due or "proposal" not in state:
        state["proposal"] = still_proposed(
            state.get("proposal") or {}, got, settings, sessions=sessions
        )
    out["proposal"] = state["proposal"]

    if new or fresh:
        state["alerts"] = alerts
        kept()
    # without a state the crossing is new at every tick: only for the push it goes with
    if "disk" in new and causes_of and ("disk" in tell or not out.get("state_error")):
        try:
            state["causes"] = causes_of(got)
        except Exception as exc:  # noqa: BLE001
            state["causes"] = {"error": f"{type(exc).__name__}: {exc}"}
    elif "disk" not in over:
        state.pop("causes", None)
    out["causes"] = state.get("causes")

    if tell:
        title = ((host + ": ") if host else "") + "; ".join(over[n] for n in tell)
        body = _push_body(got, over, state, fresh=tell)
        if out.get("state_error"):
            body = (
                f"The guard cannot write its state ({out['state_error']}): no close pass "
                f"until it can.\n{body}"
            )
        sent = bool(notify and notify(title[:200], body))
        out["notified"] = sent
        if sent or notify is None:
            told = tell
            for name in told:
                alerts[name] = {**alerts[name], "pushed_at": now, "pending": False}
                if out.get("state_error"):  # now: what follows may take long
                    unsaved.note(name, now=now)
    if handover is not None and "load" in over:
        from crowsnest.pressure import number

        held = alerts.get("load") or {}
        since = number(held.get("since"))
        lasted = (now - (now if since is None else since)) / 60
        after = float(getattr(settings, "handover_after_minutes", 30.0))
        last = state.get("handover") if isinstance(state.get("handover"), dict) else {}
        # one handover per `alert_every_hours`, however often the load crosses and
        # clears; a failed one is tried again every HANDOVER_RETRY_MINUTES, not each tick
        quiet = (
            settings.alert_every_hours
            if last.get("delivered")
            else HANDOVER_RETRY_MINUTES / 60
        )
        if (
            held.get("handed_at") is None
            and lasted >= after
            and not _recent(number(last.get("at")), now, quiet)
            and kept()
        ):
            try:
                handed = dict(handover(got, over, lasted))
            except Exception as exc:  # noqa: BLE001 -- the tick goes on; tried next tick
                handed = {"delivered": False, "error": f"{type(exc).__name__}: {exc}"}
            handed["at"] = now
            state["handover"] = handed
            out["handover"] = handed
            if handed.get("delivered"):
                alerts["load"] = {**held, "handed_at": now}
    state["alerts"] = alerts
    state["reading"] = got
    state["crossed"] = over
    state["closed"] = closed[:CLOSED_KEPT]
    state["at"] = now
    if kept():
        unsaved.forget()
    else:
        for name in told:
            unsaved.note(name, now=now)
        for name in cleared:  # its next crossing is a new one, which the state cannot say
            unsaved.note(f"cleared-{name}", now=now)
    if history is not None:
        from crowsnest import history as _history

        try:
            history(
                _history.sample(
                    got,
                    host=host,
                    now=now,
                    statuses=[getattr(s, "status", None) for s in sessions],
                    crossed=over,
                )
            )
        except Exception as exc:  # noqa: BLE001 -- the history must never stop the tick
            out["history_error"] = f"history: {type(exc).__name__}: {exc}"
    if beacon is not None:
        # After the save: the beacon may wait on a network copy, and a tick killed
        # during it must not lose what was pushed.
        before = state.get("beacon")
        try:
            state["beacon"] = dict(beacon(got, over, last=before))
        except Exception as exc:  # noqa: BLE001 -- a beacon must never stop the tick
            state["beacon"] = {
                **(before if isinstance(before, Mapping) else {}),
                "error": f"{type(exc).__name__}: {exc}",
            }
        out["beacon"] = state["beacon"]
        _save_state(path, state)
    return out


def beacon_line(state: Mapping) -> str:
    """One line on the beacon (``[guard] beacon``) when it has something to say: a
    failure, a copy still owed, or a notice recorded this tick; else ``""``.

    >>> beacon_line({'beacon': {'source': 'mac', 'notice': '', 'unsent': True,
    ...                         'error': 'copy to h:/b: ValueError: refused'}})
    'Beacon mac: copy to h:/b: ValueError: refused (a copy is owed)'
    >>> beacon_line({}), beacon_line({'beacon': {'source': 'mac', 'notice': ''}})
    ('', '')
    """
    b = state.get("beacon")
    if not isinstance(b, Mapping):
        return ""
    bits = []
    if b.get("error"):
        bits.append(str(b["error"]))
    elif b.get("notice"):
        bits.append(f"recorded {b['notice']}" + (", copied" if b.get("copied") else ""))
    if b.get("unsent"):
        bits.append("(a copy is owed)")
    return f"Beacon {b.get('source') or '?'}: " + " ".join(bits) if bits else ""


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
    if "disk" in over and _writers_line(got.get("writes")):
        lines.append(_writers_line(got.get("writes")))
    claude = got.get("claude") or {}
    heavy = claude.get("by_memory") or ()
    if heavy:
        lines.append(
            "Largest sessions: "
            + ", ".join(
                f"{r.get('public_name') or r['session_id'][:8]} {r['rss_mb']} MB"
                for r in heavy[:3]
            )
        )
    outside = got.get("outside")
    if ("memory" in over or "swap" in over) and isinstance(outside, list) and outside:
        lines.append(_outside_line(outside))
    busy = (got.get("top") or {}).get("by_cpu") or ()
    if "load" in over and busy:
        lines.append(
            "Busiest: " + ", ".join(f"{p['program']} {p['cpu']:g}%" for p in busy[:3])
        )
    command = (state.get("proposal") or {}).get("command")
    if command:
        made = state.get("proposed_at")
        since = (
            f" (sessions from the close pass at "
            f"{time.strftime('%H:%M', time.localtime(float(made)))})"
            if made
            else ""
        )
        lines += [f"Proposed, yours to run{since}:", command]
    return "\n".join(lines)[:3800]


def _outside_line(rows: Sequence[Mapping]) -> str:
    """The largest processes outside Claude, for a memory push (#646): the OOM tiers make
    the kernel kill every session before one of these.

    >>> _outside_line([{'pid': 20, 'program': 'python big.py', 'rss_mb': 28700,
    ...                 'unit': 'session-5.scope'}, {'pid': 3, 'program': 'zsh', 'rss_mb': 9}])
    'Largest outside Claude: python big.py 28.0 GB (pid 20, session-5.scope), zsh 0.0 GB (pid 3)'
    """

    def one(r: Mapping) -> str:
        where = f", {r['unit']}" if r.get("unit") else ""
        return f"{r.get('program')} {(r.get('rss_mb') or 0) / 1024:.1f} GB (pid {r.get('pid')}{where})"

    return "Largest outside Claude: " + ", ".join(one(r) for r in rows[:3])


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


def _writers_line(w: Any) -> str:
    """Free space, swap and the biggest writers over the window, as one line; ``""``
    before there is a window to speak of.

    >>> _writers_line({'window': [{'program': 'sync', 'gb': 12.0}], 'window_hours': 3,
    ...                'free_change_gb': -20.5, 'swap_change_gb': 7.0})
    'Last 3 h: free space -20.5 GB, swap +7 GB; written most: sync 12 GB'
    """
    if not isinstance(w, Mapping) or not (w.get("window") or w.get("free_change_gb")):
        return ""
    bits = []
    if w.get("free_change_gb") is not None:
        bits.append(f"free space {w['free_change_gb']:+g} GB")
    if w.get("swap_change_gb"):
        bits.append(f"swap {w['swap_change_gb']:+g} GB")
    head = f"Last {_g(w.get('window_hours'))} h: " + ", ".join(bits)
    top = w.get("window") or ()
    if top:
        head += (
            ("; " if bits else "")
            + "written most: "
            + ", ".join(f"{r['program']} {_g(r['gb'])} GB" for r in top[:3])
        )
    return head


def _writers_section(w: Any, disk: Mapping) -> list[str]:
    """The page's *Biggest writers*: since the last tick and over the window."""
    if not isinstance(w, Mapping):
        return []
    if w.get("error"):
        return ["<h2>Biggest writers</h2>", f"<p class=meta>{_e(w['error'])}</p>"]
    cols = [("program", "Program", False), ("gb", "GB written", True)]
    line = _writers_line(w)
    return [
        "<h2>Biggest writers</h2>",
        f"<p>{_e(line)}</p>" if line else "",
        (
            "<p class=meta>Bytes each process wrote, rewrites included: a process "
            "rewriting one database is named without growing anything, and the free-space "
            "change says what grew. A process that started and ended between two ticks is "
            f"not seen. {_e(w.get('processes', '?'))} processes read"
            + (
                f"; swap takes {_e(disk.get('swap_gb'))} GB"
                if disk.get("swap_gb")
                else ""
            )
            + ".</p>"
        ),
        f"<h3>Over the last {_e(_g(w.get('window_hours')))} hours</h3>",
        _table(w.get("window") or (), cols),
        "<h3>Since the last tick</h3>",
        _table(w.get("since_last") or (), cols),
    ]


def _queue_line(doc: Mapping) -> str:
    from crowsnest import queues

    try:
        return queues.line(doc)
    except Exception:  # noqa: BLE001 -- one odd document never stops the page
        return str(doc.get("name") or "?")


def render(state: Mapping, *, host: str = "") -> str:
    """The guard's page: the figures, the sessions and processes by memory and CPU, what
    was closed and what is proposed. Self-contained: no script, no request anywhere.

    >>> page = render({'reading': {'load': {'1m': 1, '5m': 2, '15m': 3, 'cores': 4,
    ...                'per_core': 0.5}}, 'crossed': {}, 'at': 0})
    >>> '<script' in page, 'Load' in page
    (False, True)
    """
    from crowsnest.pressure import number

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
            "swap",
            "Swap used",
            (
                f"{swap / GB:.1f} GB"
                if (swap := number(mem.get("swap_used"))) is not None
                else "?"
            ),
            "memory written out to disk; it shrinks only as processes exit",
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
    queue_docs = got.get("queues") if isinstance(got.get("queues"), list) else []
    if queue_docs:
        stalled = stalled_queues(queue_docs)
        figs.append(
            fig(
                "queues",
                "Landers and cadences",
                f"{len(stalled)} stopped" if stalled else "ticking",
                "; ".join(_queue_line(d) for d in queue_docs),
            )
        )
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
        (
            "<!doctype html><html><head><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Guard{(' · ' + _e(host)) if host else ''}</title>"
            f"<style>{_CSS}</style></head><body>"
        ),
        f"<h1>Resource guard{(' · ' + _e(host)) if host else ''}</h1>",
        f"<p class=meta>Read {_e(when)}. Close pass {_e(passed_text)}.</p>",
        *([f"<p class=meta>{_e(said)}</p>"] if (said := beacon_line(state)) else []),
        "<div class=figs>" + "".join(figs) + "</div>",
        "<h2>Proposed (yours to run)</h2>",
        f"<pre>{_e(command)}</pre>"
        if command
        else "<p class=meta>Nothing to propose.</p>",
    ]
    handed = state.get("handover") or {}
    if handed:
        at = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(handed.get("at") or 0)))
        said = (
            f"handed to {handed.get('to')}"
            if handed.get("delivered")
            else f"not delivered to {handed.get('to') or 'the handler'}: "
            f"{handed.get('error') or handed.get('why') or 'unknown'}"
        )
        room = handed.get("room") or ""
        parts += [
            "<h2>Load handed on</h2>",
            f"<p class=meta>{_e(at)}: {_e(said)}"
            + (f"; box with room: {_e(room)}" if room else "; no box had room")
            + "</p>",
            *([f"<pre>{_e(handed['text'])}</pre>"] if handed.get("text") else []),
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
    parts += _writers_section(got.get("writes"), disk)
    cols = [
        ("name", "Session", False),
        ("status", "Status", False),
        ("rss_mb", "MB", True),
        ("cpu", "CPU %", True),
        ("processes", "Processes", True),
    ]
    parts += [
        (
            f"<h2>Claude sessions by memory ({_e(claude.get('sessions', '?'))} live, "
            f"{_e(claude.get('cpu_share', '?'))}% of CPU, "
            f"{_e(claude.get('rss_share', '?'))}% of resident memory)</h2>"
        ),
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
        "<h2>Largest outside Claude (killed after every session under the OOM tiers)</h2>",
        _table(
            got.get("outside") if isinstance(got.get("outside"), list) else (),
            [
                ("program", "Program", False),
                ("pid", "Pid", True),
                ("rss_mb", "MB", True),
                ("unit", "Unit", False),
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
