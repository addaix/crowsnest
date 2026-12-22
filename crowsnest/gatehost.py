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
import itertools
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from crowsnest.locks import held

GB = 1024**3

#: Where a gate's own temporary folder goes when the system's is held in memory: the
#: place for temporary files that is kept on disk.
ON_DISK = "/var/tmp"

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
        re.compile(
            r"\bENOSPC\b|\bEDQUOT\b"
            r"|(?i:no space left on device|disk quota exceeded|database or disk is full)"
        ),
    ),
    (
        "it is out of memory",
        re.compile(r"\bENOMEM\b|(?i:cannot allocate memory)"),
    ),
    (
        "its test runner lost a worker",
        re.compile(
            r"\[vitest-(?:worker|pool(?:-runner)?)\]: (?:Timeout|Failed to)"
            r"|Worker exited unexpectedly"
        ),
    ),
)

#: A line that states an error: ``Error: ENOSPC: ...``, ``E   OSError: [Errno 28] ...``,
#: pytest's ``FAILED t.py::x - AssertionError: ...`` and ``t.py:3: OSError: ...``, a
#: compiler's ``error TS2322: ...``, and how jest, go, cargo, eslint, mypy and playwright
#: say a check failed.
_STATES_ERROR = re.compile(
    r"^\s*(?:E\s+)?(?:Caused by: |Serialized Error: |Uncaught |Unhandled )?"
    r"(?:[\w.$]*(?:Error|Exception|Failure)\b(?: \[[^\]\n]*\])?:)"
    r"|^\S+:\d+: [\w.]*(?:Error|Exception): |\berror(?: TS\d+|\[\w+\])?: |^E\s+assert\b"
    r"|^\s*--- FAIL|\bpanicked at |^\s+● |✖ \d+ problem|\bexpect\(|^Found \d+ error"
    r"|^\s+\d+\) \[|JavaScript heap out of memory",
)

#: Of those, the ones that only name what failed, with the reason on the lines below:
#: go, cargo, jest and playwright.
_HEADS_A_FAILURE = re.compile(r"^\s*--- FAIL|\bpanicked at |^\s+● |^\s+\d+\) \[")
#: cargo's heading says its reason on the next lines, set no deeper than itself.
_PANICKED, _PANIC_LINES = "panicked at ", 1

#: An error that only says another one happened: it decides nothing.
_FOLLOWS = re.compile(
    r"error: could not compile |error: test failed, to rerun|ld returned \d+ exit status|\]: Worker \S+ emitted error"
)

#: pytest's summary line, whose error it cuts to the terminal's width (``FAILED
#: t.py::x - OSE...``) or leaves out.
_SUMMED_UP = re.compile(r"^(?:FAILED|ERROR) \S+(?: - (?P<said>.*))?$")
_IN_FULL = re.compile(r"^(?:E\s+|\S+:\d+: )(?=\S)")

#: What mergeset appends to the log of a run it stopped at its time limit: a verdict.
_TIMED_OUT = "[mergeset] timed out"

#: The exit codes of a process the kernel (or a person) killed outright.
_KILLED = (-9, 137)

#: The name mergeset gives a stage that failed without naming a test.
_WHOLE_STAGE = re.compile(r"<[^<>]* failed>$")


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
    lines = [line for line in log.splitlines() if not _FOLLOWS.search(line)]
    stated = [
        _with_reason(lines, i)
        for i, line in enumerate(lines)
        if _STATES_ERROR.search(line) or _mark(_summed(line))
    ]
    if not all(_mark(line) for line in stated):
        return ""
    in_full = [_IN_FULL.sub("", line) for line in stated if _IN_FULL.match(line)]
    if not all(_explained(line, in_full) for line in lines):
        return ""
    failing = [
        name
        for name in (
            *(getattr(outcome, "failing_tests", None) or ()),
            *(getattr(outcome, "failing_files", None) or ()),
        )
        if not _WHOLE_STAGE.search(str(name))
    ]
    # a test that failed must itself say so: a mark in passing explains nothing
    found = _mark("\n".join(stated) if failing else log)
    if found:
        return found
    stages = getattr(outcome, "stages", None) or ()
    code = stages[-1].returncode if stages else getattr(outcome, "returncode", None)
    if code in _KILLED and not failing and not stated:
        return "it is out of memory"
    return ""


def _with_reason(lines: list[str], at: int) -> str:
    """The line that states an error; one that only heads a failure, with its reason:
    the first line said below it, set deeper than it. go prints a test's own log there
    too, in any order, so of go's all of them."""
    line = lines[at]
    if not _HEADS_A_FAILURE.search(line):
        return line
    if _PANICKED in line:
        return "\n".join(lines[at : at + 1 + _PANIC_LINES])

    def depth(text: str) -> int:
        return len(text) - len(text.lstrip())

    below = itertools.takewhile(
        lambda x: not x.strip() or depth(x) > depth(line), lines[at + 1 :]
    )
    said = [x for x in below if x.strip()]
    return "\n".join([line, *(said if "--- FAIL" in line else said[:1])])


def _explained(line: str, in_full: list[str]) -> bool:
    """Whether ``line`` is no test's summary, or one whose error is the machine's: said
    on the line, or cut there and in ``in_full``, the marked errors the log spells out."""
    summed = _SUMMED_UP.match(line)
    if summed is None or _mark(_summed(line)):
        return True
    said = summed["said"] or "..."
    return said.endswith("...") and any(e.startswith(said[:-3]) for e in in_full)


def _summed(line: str) -> str:
    """The error in a test's summary line, never the test's name, which may hold any word."""
    found = _SUMMED_UP.match(line)
    return (found and found["said"]) or ""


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
    own on disk (:data:`ON_DISK`) when the system's is held in memory, else ``None`` (the
    system's).

    Its path is short, since a Unix socket's may hold about 100 characters and browsers
    and test servers open theirs under ``TMPDIR``, and like any temporary folder's it goes
    through no hidden folder and no application's data, which some code treats apart."""
    if not held_in_memory(tempfile.gettempdir()):
        return None
    if root is None:
        if not os.path.isdir(ON_DISK) or held_in_memory(ON_DISK):
            return None
        root = Path(ON_DISK) / f"crowsnest-{os.getuid()}"
    return Path(root) / hashlib.sha256(name.lower().encode()).hexdigest()[:8]


def _made(folder: Path, *, private: bool) -> bool:
    """Make ``folder``; whether it can be used. ``private``: it and its parent are this
    user's alone, and one that someone else made (its place is open to all) is refused."""
    try:
        if not private:
            folder.mkdir(parents=True, exist_ok=True)
            return True
        for path in (folder.parent, folder):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            found = path.lstat()
            if not stat.S_ISDIR(found.st_mode) or (
                hasattr(os, "getuid")
                and (found.st_uid != os.getuid() or found.st_mode & 0o022)
            ):
                return False
        return True
    except OSError:
        return False


@contextlib.contextmanager
def gate_tmpdir(folder: str | Path | None, *, empty: bool) -> Iterator[None]:
    """Run a gate with ``TMPDIR`` set to ``folder`` (``None``: left as it is).

    ``empty`` clears it before and after (not while another lander's gate runs in it), and is only for a folder that is the caller's
    own (it is made private): what a run left there is what fills the disk for the next
    one. A process a run left behind loses its files too. A folder that cannot be made
    leaves ``TMPDIR`` as it is: the gate still runs."""
    if folder is None:
        yield
        return
    path = Path(os.path.abspath(folder))  # the gate runs in a folder of its own
    if not _made(path, private=empty):
        yield
        return
    with held(_lock_of(path)) if empty else contextlib.nullcontext(False) as mine:
        if mine:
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
            if mine:
                _empty(path)


def clear_leftovers(folder: str | Path | None) -> None:
    """Empty a gate's own ``folder`` (:func:`dflt_tmpdir`) if it is there: a run that was
    killed could not, and what it left may be what keeps the next one from starting."""
    if folder is not None and Path(folder).is_dir():
        path = Path(os.path.abspath(folder))
        if _made(path, private=True):
            with held(_lock_of(path)) as mine:
                if mine:
                    _empty(path)


def _lock_of(folder: Path) -> Path:
    """What a gate holds while it runs in ``folder``: another lander of this user (its
    own data folder, the same repository) then leaves the files alone."""
    return folder.with_name(f".{folder.name}.lock")


def _mounts_under(folder: Path, *, mounts: str | Path = "/proc/mounts") -> list[Path]:
    """What is mounted below ``folder``; ``[]`` where there is no mount table. Read as
    bytes: the kernel writes a space, tab, newline or backslash in a name as ``\\ooo``,
    and nothing else in it separates. A table that is there and cannot be read raises."""
    try:
        table = Path(mounts).read_bytes()
    except FileNotFoundError:
        return []

    def name(raw: bytes) -> str:
        octal = re.compile(rb"\\([0-7]{3})")
        return os.fsdecode(octal.sub(lambda m: bytes([int(m[1], 8) & 255]), raw))

    points = [line.split(b" ")[1:2] for line in table.split(b"\n")]
    found = [Path(name(at[0])) for at in points if at]
    real = Path(os.path.realpath(folder))
    return [at for at in found if real in at.parents]


def _empty(folder: Path) -> None:
    """Remove what is in ``folder``; what cannot be removed stays, a link is removed,
    never followed, and an entry with a file system mounted in it is left alone (all of
    it, when what is mounted cannot be told)."""
    entries: list[Path] = []
    mounted: set[str] = set()
    with contextlib.suppress(OSError):
        real = Path(os.path.realpath(folder))
        mounted = {at.relative_to(real).parts[0] for at in _mounts_under(folder)}
        entries = [] if folder.is_symlink() else list(folder.iterdir())
    for entry in entries:
        if entry.name in mounted:
            continue
        with contextlib.suppress(OSError):
            if entry.is_symlink() or not entry.is_dir():
                entry.unlink()
            else:
                shutil.rmtree(entry, ignore_errors=True)
                if entry.exists():  # a folder made read-only, as go's module cache is
                    for at, _folders, _files in os.walk(entry):
                        with contextlib.suppress(OSError):
                            os.chmod(at, 0o700)
                    shutil.rmtree(entry, ignore_errors=True)
