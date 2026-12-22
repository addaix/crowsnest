"""How much each process has written to disk, and how much disk swap takes (#381).

A full disk's question is "what is writing?", and a folder walk answers it slowly and only
for the folders it walks. The system already counts every process's bytes written: on
macOS ``proc_pid_rusage`` (``ri_diskio_byteswritten``), on Linux ``/proc/<pid>/io``
(``write_bytes``). Read twice, the difference names the writers in between, in well under
a second for a thousand processes.

Two limits: a counter is bytes *written*, rewrites included, so a process rewriting one
small database names itself without growing anything (the free-space change says what
grew); and a process that starts and exits between two readings is never seen. Only the
processes this user may read are counted (on macOS, not root's daemons).

>>> counters = {1: (100, 5 * 10**9), 2: (200, 10**9)}
>>> later = {1: (100, 8 * 10**9), 2: (999, 10**9), 3: (300, 10**8)}
>>> grew(counters, later)
{1: 3000000000, 2: 1000000000, 3: 100000000}
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

#: ``proc_pid_rusage``'s flavour holding the disk counters.
RUSAGE_INFO_V2 = 2

#: How long ``sysctl`` may take.
SYSCTL_TIMEOUT_S = 5.0


class _RusageV2(ctypes.Structure):
    """``struct rusage_info_v2`` from ``<sys/resource.h>``, up to the disk counters."""

    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64)
        for name in (
            "user_time",
            "system_time",
            "pkg_idle_wkups",
            "interrupt_wkups",
            "pageins",
            "wired_size",
            "resident_size",
            "phys_footprint",
            "proc_start_abstime",
            "proc_exit_abstime",
            "child_user_time",
            "child_system_time",
            "child_pkg_idle_wkups",
            "child_interrupt_wkups",
            "child_pageins",
            "child_elapsed_abstime",
            "diskio_bytesread",
            "diskio_byteswritten",
        )
    ]


def _darwin(pids: Iterable[int]) -> dict[int, tuple[int, int]]:
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    out = {}
    for pid in pids:
        got = _RusageV2()
        if lib.proc_pid_rusage(int(pid), RUSAGE_INFO_V2, ctypes.byref(got)) == 0:
            out[int(pid)] = (int(got.proc_start_abstime), int(got.diskio_byteswritten))
    return out


def _linux(
    pids: Iterable[int], *, proc: Path = Path("/proc")
) -> dict[int, tuple[int, int]]:
    out = {}
    for pid in pids:
        try:
            io = (proc / str(pid) / "io").read_text()
            stat = (proc / str(pid) / "stat").read_text(errors="replace")
        except OSError:
            continue
        fields = dict(line.split(":", 1) for line in io.splitlines() if ":" in line)
        try:
            start = int(stat.rsplit(")", 1)[1].split()[19])  # field 22, starttime
            out[int(pid)] = (start, int(fields["write_bytes"]))
        except (IndexError, KeyError, ValueError):
            continue
    return out


def written(pids: Iterable[int]) -> dict[int, tuple[int, int]]:
    """``{pid: (start, bytes written)}`` for each of ``pids`` this user may read; ``start``
    tells a reused pid from the process that had it. Empty where the system has no such
    counter."""
    if sys.platform == "darwin":
        return _darwin(pids)
    if sys.platform.startswith("linux"):
        return _linux(pids)
    return {}


def grew(
    before: Mapping[int, tuple[int, int]], after: Mapping[int, tuple[int, int]]
) -> dict[int, int]:
    """Bytes each process in ``after`` wrote since ``before``: its whole counter when it
    is new (or its pid was reused), never a negative figure."""
    out = {}
    for pid, (start, count) in after.items():
        old = before.get(pid)
        added = count - old[1] if old is not None and old[0] == start else count
        if added > 0:
            out[pid] = added
    return out


def swap_bytes(
    *, run: Callable[..., subprocess.CompletedProcess] = subprocess.run
) -> int | None:
    """The disk macOS swap files take (``vm.swapusage``'s total); ``None`` elsewhere, where
    swap is a partition or a file of fixed size that never eats free space.

    >>> done = lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=(
    ...     'total = 17408.00M  used = 16068.31M  free = 1339.69M  (encrypted)\\n'))
    >>> swap_bytes(run=done) if sys.platform == 'darwin' else 17408 * 1024 * 1024
    18253611008
    """
    if sys.platform != "darwin":
        return None
    try:
        done = run(
            ["sysctl", "-n", "vm.swapusage"],
            capture_output=True,
            text=True,
            timeout=SYSCTL_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    words = (done.stdout or "").split()
    try:
        total = words[words.index("total") + 2]
    except (ValueError, IndexError):
        return None
    units = {"K": 1024, "M": 1024**2, "G": 1024**3}
    try:
        return round(float(total[:-1]) * units[total[-1]])
    except (KeyError, ValueError):
        return None
