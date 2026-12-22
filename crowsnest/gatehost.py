"""What a gate run needs of the machine, and whether the machine is what failed it (#717).

The standing lander (:mod:`crowsnest.lander`) reads a failing gate as a fact about the
code. A full disk, a refused allocation or a killed process is a fact about the machine:
read as the code's, it marks the default branch red and holds every ready change.

* :func:`machine_failure` tells the two apart from a gate run's outcome;
* :func:`room_problem` says when the disk is too full to start a run;
* :func:`gate_tmpdir` gives a run a temporary folder on disk where the system's is held in
  memory, emptied as each run starts.

Every sentence this module makes is fit for a public pull request: it names no folder.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

GB = 1024**3

#: What a gate's log says when the machine failed it, with the words for it, first match
#: wins. Only what no change to the code is likely to cause: a heap limit
#: (``JavaScript heap out of memory``) or a segfault may well be the code's.
MACHINE_MARKS: tuple[tuple[str, re.Pattern], ...] = (
    (
        "its file-watch limit was reached",
        re.compile(r"ENOSPC[^\n]*file watchers"),
    ),
    (
        "its disk or temporary folder is full",
        re.compile(r"\bENOSPC\b|No space left on device|\bEDQUOT\b|Disk quota exceeded"),
    ),
    (
        "it is out of memory",
        re.compile(r"\bENOMEM\b|Cannot allocate memory"),
    ),
    (
        "its test runner lost a worker",
        re.compile(
            r"\[vitest-(?:worker|pool)\]: (?:Timeout|Failed to)"
            r"|Worker exited unexpectedly"
        ),
    ),
)

#: A line that states an error: ``Error: ENOSPC: ...``, ``E   OSError: [Errno 28] ...``,
#: pytest's ``FAILED t.py::x - AssertionError: ...``, a compiler's ``error TS2322: ...``.
_STATES_ERROR = re.compile(
    r"^\s*(?:E\s+)?(?:Caused by: |Serialized Error: |Uncaught |Unhandled )?"
    r"(?:[\w.$]*(?:Error|Exception|Failure)\b(?: \[[^\]\n]*\])?:)"
    r"|^FAILED \S.* - |\berror(?: TS\d+|\[\w+\])?: |^E\s+assert\b",
)

#: What mergeset appends to the log of a run it stopped at its time limit: a verdict.
_TIMED_OUT = "[mergeset] timed out"

#: The exit codes of a process the kernel (or a person) killed outright.
_KILLED = (-9, 137)


def machine_failure(outcome) -> str:
    """Why a failing gate ``outcome`` is the machine's failure, or ``''`` when it says
    something about the code: every error its log states carries one of
    :data:`MACHINE_MARKS`, or it was killed outright (the kernel, out of memory) with no
    test reported failing. One error of another kind makes the failure the code's.

    Read from the end of the log, which is all mergeset keeps.

    >>> from types import SimpleNamespace as N
    >>> full = "Error: ENOSPC: no space left on device, open '/tmp/x/web/ab'"
    >>> machine_failure(N(ok=False, stdout_tail=full, returncode=1))
    'its disk or temporary folder is full'
    >>> machine_failure(N(ok=False, stdout_tail=full + "\\nAssertionError: 1 != 2", returncode=1))
    ''
    >>> machine_failure(N(ok=False, stdout_tail="Killed", returncode=137))
    'it is out of memory'
    >>> machine_failure(N(ok=True, stdout_tail=full, returncode=0))
    ''
    """
    if getattr(outcome, "ok", False):
        return ""
    log = str(getattr(outcome, "stdout_tail", "") or "")
    if _TIMED_OUT in log:
        return ""
    stated = [line for line in log.splitlines() if _STATES_ERROR.search(line)]
    if any(not _mark(line) for line in stated):
        return ""
    found = _mark(log)
    if found:
        return found
    failing = getattr(outcome, "failing_tests", None) or getattr(
        outcome, "failing_files", None
    )
    if getattr(outcome, "returncode", None) in _KILLED and not failing and not stated:
        return "it is out of memory"
    return ""


def _mark(text: str) -> str:
    return next((why for why, mark in MACHINE_MARKS if mark.search(text)), "")


def room_problem(
    folders: Iterable[str | Path],
    *,
    min_free_gb: float,
    usage: Callable[[str], object] = shutil.disk_usage,
) -> str:
    """Why the disk under one of ``folders`` has too little room for a gate run, or
    ``''``. ``min_free_gb`` of 0 asks nothing; a folder it cannot read says nothing.

    >>> from types import SimpleNamespace as N
    >>> room_problem(["/a"], min_free_gb=1, usage=lambda p: N(free=GB // 2))
    'the disk has 0.5 GB free (under 1)'
    >>> room_problem(["/a"], min_free_gb=1, usage=lambda p: N(free=2 * GB))
    ''
    """
    if min_free_gb <= 0:
        return ""
    for folder in folders:
        with contextlib.suppress(OSError):
            free = usage(str(_existing(folder))).free / GB
            if free < min_free_gb:
                return f"the disk has {free:.1f} GB free (under {min_free_gb:g})"
    return ""


def _existing(folder: str | Path) -> Path:
    """``folder``, or its nearest parent that is there."""
    path = Path(folder)
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def held_in_memory(folder: str | Path, *, mounts: str | Path = "/proc/mounts") -> bool:
    """Whether ``folder`` is on a file system kept in memory (a ``tmpfs``). False where
    there is no mount table to read (macOS, whose temporary folder is on disk)."""
    try:
        table = Path(mounts).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    path, best, kind = os.path.realpath(folder), "", ""
    for line in table.splitlines():
        words = line.split()
        if len(words) < 3:
            continue
        # a later mount on the same point hides the earlier one, hence >=
        at = words[1].replace("\\040", " ")
        inside = path == at or path.startswith(at.rstrip("/") + "/")
        if inside and len(at) >= len(best):
            best, kind = at, words[2]
    return kind in ("tmpfs", "ramfs")


def dflt_tmpdir(name: str, *, root: str | Path | None = None) -> Path | None:
    """The folder a gate run of ``name`` (a repository) gets as its ``TMPDIR``: one of its
    own on disk when the system's is held in memory, else ``None`` (the system's).

    Its path is short, since a Unix socket's may hold about 100 characters and browsers
    and test servers open theirs under ``TMPDIR``."""
    if not held_in_memory(tempfile.gettempdir()):
        return None
    if root is None:
        from crowsnest.paths import data_dir

        root = data_dir() / "gate-tmp"
    return Path(root) / hashlib.sha256(name.lower().encode()).hexdigest()[:8]


@contextlib.contextmanager
def gate_tmpdir(folder: str | Path | None, *, empty: bool) -> Iterator[None]:
    """Run a gate with ``TMPDIR`` set to ``folder`` (``None``: left as it is).

    ``empty`` clears it first, and is only for a folder that is the caller's own: what a
    run left there is what fills the disk for the next one. A folder that cannot be made
    leaves ``TMPDIR`` as it is: the gate still runs."""
    if folder is None:
        yield
        return
    path = Path(folder)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        yield
        return
    if empty:
        _empty(path)
    before = os.environ.get("TMPDIR")
    os.environ["TMPDIR"] = str(path)
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = before


def _empty(folder: Path) -> None:
    """Remove what is in ``folder``; what cannot be removed stays, and a link is removed,
    never followed."""
    if folder.is_symlink():
        return
    for entry in folder.iterdir():
        with contextlib.suppress(OSError):
            if entry.is_symlink() or not entry.is_dir():
                entry.unlink()
            else:
                shutil.rmtree(entry, ignore_errors=True)
