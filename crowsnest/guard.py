"""Keep a machine's sessions inside its memory: a spawn gate, a reaper, and OOM tiers (#171).

On 2026-10-25/26 about 25 Claude Code sessions on a 7.6 GB server filled its RAM and its
swap, and the kernel OOM-killed sessions six times in two hours -- the lookout among them.
Three mechanisms here, each answering one way that happened:

* **The gate** (:func:`gate`), which :func:`crowsnest.spawn.spawn` calls before it starts
  anything: a spawn is refused (:class:`SpawnRefused`) when the machine already runs
  :func:`session_cap` sessions, or when one more would leave ``MemAvailable`` below the
  configured floor. A name in ``[guard] protect`` -- the lookout -- is never refused, so a
  watchdog restarting it always gets through. Refused, not queued: the caller (a lookout)
  retries when it next wakes, and that is the queue.
* **The reaper** (:func:`plan`, :func:`reap`), which closes a session only when every
  check in :data:`DFLT_CHECKS` passes: not protected, idle (never busy, waiting or running
  a shell), idle for ``idle_hours``, its ledger saying it is done (triage's
  ``safe_to_close``, which never guesses), and **no unlanded work** in any repository it
  touched (:func:`unlanded`). A check that raises keeps the session -- the opposite of
  triage's swallow-and-decline, because here the expensive error is closing live work.
  Dry run unless told otherwise; each close is re-verified first and is a SIGTERM, never a
  SIGKILL, and is logged with the ``claude --resume`` line that brings the session back.
  A person closes by name with :func:`close` (#193), where naming a session stands in for
  the idle-age and ledger checks and nothing else; :func:`finished` proposes the names,
  splitting what passes into finished (the ledger says done) and for review (it says
  nothing), and closes nothing. A session that says it is done can be archived
  (:func:`archive_state`, #303) when the closing checks agree: its claim stands in for
  the idle age, as naming does, and :func:`finished` lists those first.
* **OOM tiers** (:func:`oom_pass`): every registered session's process tree gets an
  ``oom_score_adj`` by what it is doing, so that when memory runs out anyway the kernel
  takes an idle worker first and the lookout last.

:func:`tick` runs the OOM pass and then the reaper in the mode ``[guard] reap`` names; a
systemd timer (:func:`units`) runs it every few minutes. Nothing here prints or exits.

Where there is no ``/proc`` (macOS), the OOM pass is a no-op, and the memory test and the
derived cap read :func:`memory_now`: ``ps.memory`` (the ``memory`` extra) gives the total and
the free percentage. Without the extra the cap applies only when ``max_sessions`` is set.

>>> meminfo('/nonexistent/meminfo')
{}
>>> session_cap(GuardSettings(), {})
>>> session_cap(GuardSettings(), {'MemTotal': 7_751 * 1024 * 1024})  # tw
12
"""

from __future__ import annotations

import base64
import contextlib
import contextvars
import functools
import hashlib
import json
import math
import os
import re
import shlex
import signal
import subprocess
import threading
import time
from collections.abc import (
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    MutableMapping,
    Sequence,
)
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

from crowsnest.config import (
    DFLT_HOME_NAME,
    GuardSettings,
    configured_homes,
    guard_settings,
)
from crowsnest.paths import data_dir
from crowsnest.registry import LiveSession, claude_home, live_sessions, pid_alive
from crowsnest.spellings import every_braced

__all__ = [
    "ARCHIVE_CHECKS",
    "DFLT_CHECKS",
    "NAMED_CHECKS",
    "SELECT_CHECKS",
    "ReapContext",
    "SpawnRefused",
    "archivable",
    "archive_context",
    "archive_state",
    "claude_alive",
    "close",
    "finished",
    "gate",
    "last_session",
    "last_words",
    "meminfo",
    "memory_now",
    "notify",
    "oom_pass",
    "plan",
    "reap",
    "resume_line",
    "scoped_home",
    "session_cap",
    "tick",
    "tier_of",
    "units",
    "unlanded",
]

PROC = Path("/proc")
MEMINFO = PROC / "meminfo"
_MB = 1024 * 1024

#: How long one git command may take before the session it is checking is kept.
GIT_TIMEOUT = 20.0
#: The same in :func:`close` (#791): a person waits for the few sessions they named, and
#: a slow checkout on a small machine would otherwise keep one every time.
NAMED_GIT_TIMEOUT = 120.0
#: The limit the checks running now give git: a plan's worker sets it for its session.
_GIT_LIMIT: contextvars.ContextVar[float] = contextvars.ContextVar(
    "crowsnest_git_limit", default=GIT_TIMEOUT
)
#: How much longer than git's limit a session waits for a scan another one asked for.
_SCAN_MARGIN_S = 10.0
#: How long a closed session is given to exit after SIGTERM before it is reported.
EXIT_WAIT = 10.0

#: The statuses a reaper may close. Anything else -- ``busy``, ``shell`` (running a
#: command), ``waiting`` (on its human), or a status this module has never seen -- is kept.
RESTING = frozenset({"idle"})
#: What a person may close by name with ``include_shell`` (#532): a session running a
#: command of its own (``shell``), only when its ledger says it is done. Its command ends
#: with it.
RESTING_OR_SHELL = RESTING | {"shell"}


class SpawnRefused(ValueError):
    """The machine is at its session cap or memory floor, or serves apps and the session
    gave no reason to run there; the spawn was not started."""


# --------------------------------------------------------------------------------------
# Memory and the gate


def meminfo(path: str | Path | None = None) -> dict[str, int]:
    """``/proc/meminfo`` in bytes, ``{}`` where there is none (macOS, a test's path)."""
    try:
        text = Path(MEMINFO if path is None else path).read_text()
    except OSError:
        return {}
    found = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            factor = 1024 if parts[1:2] == ["kB"] else 1
            found[key.strip()] = int(parts[0]) * factor
    return found


#: A total below this is a unit slip in a reading, not a machine: no figure.
MIN_TOTAL_BYTES = 256 * 1024**2


def memory_now(
    *, path: str | Path | None = None, read: Callable[..., Any] | None = None
) -> dict[str, int]:
    """This machine's memory in the :func:`meminfo` shape: ``MemTotal`` and ``MemAvailable``.

    ``/proc/meminfo`` where there is one; else :func:`crowsnest.pressure.reading`
    (``ps.memory``, the ``memory`` extra), which on a Mac knows the free percentage and
    the total, so the gate and the cap work there too. ``{}`` when neither gives a figure.
    The Mac's percentage is ``kern.memorystatus_level``: memory that is neither wired nor
    held by the compressor, so it counts app memory macOS can compress as available and the
    floor trips later than on Linux's stricter ``MemAvailable``.

    >>> memory_now(path='/nonexistent', read=lambda: {'total': 4_000_000_000, 'available_percent': 25.0})
    {'MemTotal': 4000000000, 'MemAvailable': 1000000000}
    >>> memory_now(path='/nonexistent', read=lambda: {'error': 'x'})
    {}
    """
    got = meminfo(path)
    if got.get("MemTotal"):
        return got
    from crowsnest import pressure

    seen = pressure.reading(read=read)
    total = pressure.number(seen.get("total"))
    percent = pressure.number(seen.get("available_percent"))
    if (
        total is None
        or total < MIN_TOTAL_BYTES
        or percent is None
        or not 0 <= percent <= 100
    ):
        return {}
    return {"MemTotal": int(total), "MemAvailable": int(total * percent / 100)}


def session_cap(settings: GuardSettings, mem: Mapping[str, int]) -> int | None:
    """How many sessions this machine may run: ``max_sessions``, else derived from memory.

    Derived: ``(MemTotal - reserve - min_available) / session_mb``, floored -- what is
    left for sessions after everything else and the headroom a tool call's spike needs.
    ``None`` (no cap) when neither is known.
    """
    if settings.max_sessions is not None:
        return settings.max_sessions
    total = mem.get("MemTotal")
    if not total:
        return None
    spare = total // _MB - settings.reserve_mb - settings.min_available_mb
    return max(1, spare // settings.session_mb)


def _is_claude(argv: Sequence[bytes]) -> bool:
    """Is this command line Claude Code: a ``claude`` binary (or one under a ``claude``
    folder, as its versioned installs are), or node/bun running Claude Code's script (its
    package's, or a file named ``claude``)? A hook script under ``~/.claude/`` run by a
    shell is not, nor another program's whose path only mentions claude (#590)."""
    if not argv or not argv[0]:
        return False
    first = Path(argv[0].decode(errors="replace"))
    if first.name.startswith("claude") or "claude" in first.parts:
        return True
    if first.name not in ("node", "bun"):
        return False
    script = Path(_script_run(argv[1:]).decode(errors="replace"))
    folders = script.parts
    return (
        script.stem == "claude"
        or any(_CLAUDE_FOLDER.fullmatch(p) for p in folders)
        or any(
            scope == "@anthropic-ai" and package.startswith("claude")
            for scope, package in pairwise(folders)
        )
    )


#: The folders Claude Code's own script is installed under: with a version after the name,
#: or a store's hash before it. Not any name that begins so (``claude-web-terminal``).
_CLAUDE_FOLDER = re.compile(
    r"([0-9a-z]{32}-)?claude(-code)?([-@](\d.*|latest|next|stable))?"
)

#: The flags of node and bun that take the next word as their value.
_VALUE_FLAGS = frozenset(
    b"-r --require --import --loader --experimental-loader -C --conditions "
    b"--env-file --env-file-if-exists --title --input-type --preload --cwd --config -c "
    b"--disable-warning --redirect-warnings --diagnostic-dir --report-directory "
    b"--icu-data-dir --trace-event-categories".split()
)

#: The flags that run the text given to them: there is no script then.
_EVAL_FLAGS = frozenset(b"-e --eval -p --print -pe".split())


def _script_run(words: Sequence[bytes]) -> bytes:
    """The script a node or bun command line runs (``words``: what follows the runtime),
    past its flags and their values; ``b""`` when it runs none."""
    rest = iter(words)
    for word in rest:
        if word in _EVAL_FLAGS:
            return b""
        if word in _VALUE_FLAGS:
            next(rest, None)
        elif word and not word.startswith(b"-") and word not in (b"run", b"x"):
            return word
    return b""


def claude_alive(pid: int, *, proc: Path | None = None) -> bool:
    """Is ``pid`` a running ``claude``? With ``/proc``, its command line must say so.

    A registry file outlives a session that was OOM-killed, and its pid is reused; signal
    0 alone would count that stranger as the session. Without ``/proc`` this is
    :func:`crowsnest.registry.pid_alive`.
    """
    proc = PROC if proc is None else proc
    if not proc.is_dir():
        return pid_alive(pid)
    try:
        argv = (proc / str(pid) / "cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return _is_claude(argv)


def same_process(pid: int, record: Mapping, *, proc: Path | None = None) -> bool:
    """Is ``pid`` still the process that wrote ``record``? On Linux Claude Code records
    its kernel start time (``procStart``, clock ticks since boot), which a reused pid
    cannot share. Without ``/proc``, or for a record without one, this cannot tell:
    ``True``. With ``/proc``, a ``procStart`` that is not a tick count is a format this
    does not know, and the answer is ``False``: a check that cannot tell keeps."""
    proc = PROC if proc is None else proc
    started = str(record.get("procStart") or "")
    if not started or not proc.is_dir():
        return True
    if not started.isdigit():
        return False
    try:
        stat = _proc_text(proc / str(pid) / "stat")
    except OSError:
        return False
    fields_ = stat.rsplit(")", 1)[-1].split()
    # After the command name: state, ppid, ... starttime is field 22, the 20th here.
    return len(fields_) > 19 and fields_[19] == started


def scoped_home(
    home: str | Path | None, *, config: str | Path | None = None
) -> Path | None:
    """The one home ``home`` names, or ``None`` for "this machine's homes".

    ``home`` is a path, or the name of a ``[[homes]]`` entry (``iq``, ``main``), which is
    what a person types on the command line. A bare word no ``[[homes]]`` entry carries
    is an error, never a relative directory that holds no sessions: ``--home iq`` once
    read ``./iq`` and fell back to every home, so each home's plan came out the same.

    >>> scoped_home(None) is None
    True
    >>> scoped_home('/x/y').as_posix()
    '/x/y'
    """
    if home is None or home == "":
        return None
    text = str(home)
    if is_home_path(text):
        return claude_home(text)
    from crowsnest.account import profile_home

    return Path(profile_home(text, config=config)).expanduser()


#: Environment variables Claude Code gives the commands a session runs: one set means
#: the caller is a session, whose sweep covers its own home (#181).
IN_SESSION_VARS = ("CLAUDE_CODE_SESSION_ID", "CLAUDECODE")  # lineage.SESSION_ID_VAR first


def is_home_path(text: str) -> bool:
    """Whether a ``--home`` value is a path rather than a ``[[homes]]`` name.

    >>> [is_home_path(t) for t in ("iq", "/h", "~/x", ".claude")]
    [False, True, True, True]
    """
    return "/" in text or "\\" in text or text.startswith(("~", "."))


def close_scope(home: str | Path | None) -> str:
    """The ``crowsnest close`` option that covers ``home``, as a proposed line carries it
    (#181): run by a session, a bare ``close`` looks only in that session's own home, so a
    line must name the homes its list was read from to close the same sessions anywhere.

    A path is written absolute, so the line means the same home from any folder; a
    ``[[homes]]`` name is written as it is.

    >>> close_scope(None), close_scope("iq")
    ('--all-homes', '--home iq')
    >>> close_scope("/h/my home") == "--home " + shlex.quote(str(Path("/h/my home").resolve()))
    True
    >>> close_scope(".claude") == "--home " + shlex.quote(str(Path(".claude").resolve()))
    True
    """
    if home in (None, ""):
        return "--all-homes"
    text = str(home)
    if is_home_path(text):  # the test `scoped_home` reads it back with
        text = str(Path(text).expanduser().resolve())
    return ("--home=" if text.startswith("-") else "--home ") + shlex.quote(text)


def sweep_home(
    home: str | Path | None,
    *,
    all_homes: bool = False,
    environ: Mapping[str, str] | None = None,
) -> tuple[str | Path | None, str]:
    """The home a closing verb covers, and the words saying which (#181).

    ``home`` given: that home. ``all_homes``: every local home (``None``). Neither, run by
    a session (:data:`IN_SESSION_VARS`): the caller's own home, since "close what can be
    closed", said to one account's lookout, once closed 53 sessions of another account.
    Neither, from a shell or a timer (the nightly reap): every local home, as before.

    >>> sweep_home(None, environ={})
    (None, 'every local home')
    >>> sweep_home("/h", environ={"CLAUDECODE": "1"})
    ('/h', 'the home you named')
    """
    environ = os.environ if environ is None else environ
    if home not in (None, "") and all_homes:
        raise ValueError("name a home or pass --all-homes, not both")
    if home not in (None, ""):
        return home, "the home you named"
    if all_homes or not any(environ.get(v) for v in IN_SESSION_VARS):
        return None, "every local home"
    own = claude_home(environ.get("CLAUDE_CONFIG_DIR") or None)
    return str(own), "your own home (--all-homes covers every home)"


def _local_sessions(
    *,
    home: str | Path | None,
    config: str | Path | None,
    is_alive: Callable[[int], bool],
    only_home: bool = False,
) -> list[LiveSession]:
    """Every live session in this machine's homes: ``home`` and the configured local ones.

    ``only_home`` narrows it to the one home ``home`` names (:func:`scoped_home`), for a
    verb that reports on, or closes, the sessions of that home alone. The memory gate and
    the OOM pass leave it off: a machine's memory is shared by every account on it.
    """
    found = _by_home(home=home, config=config, is_alive=is_alive, only_home=only_home)
    return [s for _, s in found]


def _by_home(
    *,
    home: str | Path | None,
    config: str | Path | None,
    is_alive: Callable[[int], bool],
    only_home: bool = False,
) -> list[tuple[Path, LiveSession]]:
    """:func:`_local_sessions`, each with the home it was read from; that one's first."""
    from crowsnest.vanished import pid_reused

    seen: dict[int, tuple[Path, LiveSession]] = {}
    names = _home_names(config)
    for root in _local_roots(home=home, config=config, only_home=only_home):
        # each session names its home, so a list read across homes can say whose it is
        # (#613): the `[[homes]]` name, else the roster's name for an unnamed home
        name = names.get(root) or DFLT_HOME_NAME
        for s in live_sessions(home=root, is_alive=is_alive, home_name=name):
            held = seen.setdefault(s.pid, (root, s))[1]
            # one pid, two homes: a dead session's record must not hide the live one
            # that has its pid now (#687)
            if held is not s and _stale(held, pid_reused) and not _stale(s, pid_reused):
                seen[s.pid] = (root, s)
    return list(seen.values())


def running_as(
    name: str, *, home: str | Path | None = None, config: str | Path | None = None
) -> tuple[LiveSession | None, LiveSession | None]:
    """``(here, elsewhere)``: the running session called ``name`` in ``home``, and the one
    in another of this machine's accounts. A machine runs one session of a name (spawn
    refuses a second, #788), so whoever keeps ``home``'s must not take the other for it.
    Without ``home`` every account is here."""
    named = [
        (root, s)
        for root, s in _by_home(home=home, config=config, is_alive=claude_alive)
        if s.name == name
    ]
    if home is None or home == "":
        return (named[0][1] if named else None), None
    own = _local_roots(home=home, config=config, only_home=True)[0]
    here = next((s for root, s in named if root == own), None)
    return here, None if here or not named else named[0][1]


def _stale(session: LiveSession, reused: Callable[[int, str], bool]) -> bool:
    """Whether the session's pid is proven to be another process's now."""
    return reused(session.pid, session.proc_start or "")


def _home_names(config: str | Path | None) -> dict[Path, str]:
    """``{resolved path: [[homes]] name}`` for the configured local homes; ``{}`` when
    the config file cannot be read."""
    try:
        homes = configured_homes(path=config)
    except ValueError:
        return {}
    return {Path(h.path).expanduser().resolve(): h.name for h in homes if not h.remote}


def _local_roots(
    *, home: str | Path | None, config: str | Path | None, only_home: bool = False
) -> list[Path]:
    """The homes :func:`_local_sessions` reads, resolved, each once: a config file it
    cannot read leaves only ``home``'s."""
    one = scoped_home(home, config=config) if only_home else None
    roots = [one if one is not None else claude_home(home)]
    if one is None:
        try:
            roots += [h.path for h in configured_homes(path=config) if not h.remote]
        except ValueError:
            pass
    return list(dict.fromkeys(Path(r).expanduser().resolve() for r in roots))


def gate(
    name: str,
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    settings: GuardSettings | None = None,
    mem: Mapping[str, int] | None = None,
    is_alive: Callable[[int], bool] | None = None,
) -> dict:
    """Refuse a spawn of ``name`` when the machine is full; else say what was measured.

    Raises :class:`SpawnRefused` when the live sessions already reach :func:`session_cap`,
    or when ``MemAvailable`` minus one session's ``session_mb`` would fall below
    ``min_available``. The message names the measure and the idle sessions that have been
    resting longest, which are what a person (or ``crowsnest reap``) would close first.
    A name in ``protect`` passes always: the watchdog restarting the lookout must never be
    the spawn that is turned away.
    """
    settings = guard_settings(path=config) if settings is None else settings
    mem = memory_now() if mem is None else mem
    sessions = _local_sessions(
        home=home, config=config, is_alive=is_alive or claude_alive
    )
    cap = session_cap(settings, mem)
    available = mem.get("MemAvailable")
    measured = {
        "sessions": len(sessions),
        "cap": cap,
        "available_mb": available // _MB if available is not None else None,
    }
    if name in settings.protect:
        return {**measured, "gated": False}
    why = ""
    if cap is not None and len(sessions) >= cap:
        why = f"{len(sessions)} sessions are running and the cap is {cap}"
    elif (
        available is not None
        and available // _MB - settings.session_mb < settings.min_available_mb
    ):
        why = (
            f"{available // _MB} MB is available; one more session (~{settings.session_mb} MB) "
            f"would leave less than the {settings.min_available_mb} MB floor"
        )
    if why:
        idle = sorted(
            (
                s
                for s in sessions
                if s.status in RESTING and s.name not in settings.protect
            ),
            key=lambda s: s.status_since,
        )[:3]
        hint = "; idle longest: " + ", ".join(s.label for s in idle) if idle else ""
        raise SpawnRefused(
            f"not spawning {name!r}: {why}{hint}. Close a finished session "
            "(`crowsnest close --finished --all-homes` lists what is safe to close) and try "
            "again; the limits are "
            "[guard] in the crowsnest config file."
        )
    return {**measured, "gated": True}


def app_server_gate(
    name: str,
    *,
    for_app: str = "",
    owner_asked: str = "",
    config: str | Path | None = None,
    settings: GuardSettings | None = None,
) -> None:
    """Refuse a new session on a machine that serves apps (``[guard] serves_apps``),
    unless it says why it runs there: ``for_app`` (what app it services) or
    ``owner_asked`` (the owner's words asking for it there).

    Such a machine's first job is to serve the apps, web services and connectors; work
    that could run anywhere runs elsewhere. A name in ``protect`` (the lookout, which a
    watchdog may have to start fresh) passes. ``owner_asked`` is the caller's claim, not
    a proof: it is recorded on the ``spawn`` line, where it can be audited.
    """
    settings = guard_settings(path=config) if settings is None else settings
    if not settings.serves_apps or name in settings.protect:
        return
    if for_app.strip() or owner_asked.strip():
        return
    raise SpawnRefused(
        f"not spawning {name!r}: this machine serves apps ([guard] serves_apps), so a "
        "session runs here only to service an app or when the owner asks for it. Run "
        "the work on another machine, or say why it belongs here: `--for-app <what it "
        'services>` or `--owner-asked "<the owner\'s words>"`.'
    )


# --------------------------------------------------------------------------------------
# What a session touched, and whether any of it is unlanded


_PATH_KEYS = re.compile(
    rb'"(cwd|file_path|notebook_path|command)"\s*:\s*"((?:[^"\\]|\\.)*)"'
)

#: An absolute (or ``~``) path standing as a word of its own in a shell command.
_COMMAND_PATH = re.compile(r"""(?:(?<=[\s=:'"`(])|^)(~?/[^\s'"`;|&()<>$*?]+)""")

#: Paths a command names that are never a checkout's work: the system and scratch space.
_NOT_WORK = (
    "/tmp",
    "/proc",
    "/dev",
    "/sys",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/etc",
    "/run",
    "/var",
    "/private/tmp",
)


#: How many dated records :func:`_first_stamp` reads.
_FIRST_FEW = 50


def _first_stamp(path: Path) -> float | None:
    """When a transcript began, as epoch seconds: the earliest time of its first dated
    records, which a resumed session may have after many that have none."""
    stamps: list[float] = []
    try:
        with path.open("rb") as f:
            for line in f:
                found = re.search(rb'"timestamp"\s*:\s*"([^"]+)"', line)
                if found and (at := _epoch(found.group(1).decode())):
                    stamps.append(at)
                    if len(stamps) == _FIRST_FEW:
                        break
    except OSError:
        return None
    return min(stamps, default=None)


def _transcripts(transcript: Path) -> list[Path]:
    """A session's transcript and its agents': its subagents' (``<id>/subagents/*.jsonl``)
    and its workflows' (``<id>/subagents/workflows/wf_*/*.jsonl``, #814). Their edits are
    the session's work too."""
    return [
        transcript,
        *sorted((transcript.parent / transcript.stem / "subagents").rglob("*.jsonl")),
    ]


#: The longest name most file systems give a file.
_LONGEST_NAME = 255

#: What may stand beside a path that is a whole word of its command, and not inside it.
_WORD_ENDS = frozenset(" \t\r\n;|&<>)")


def _listed_paths(command: str) -> Iterator[str]:
    """The paths a command names (:data:`_COMMAND_PATH`), each list in braces that makes one
    longer than a file's name may be written out (#894). Raises where it cannot be: the
    path goes on in quotes, a variable or a glob, stands in a quoted text (what runs that
    text is not known), or holds a range (``{1..9}``). Which folders were meant cannot be
    told then, and a short list's few would be looked at.

    >>> names = ",".join(f"folder-{i}" for i in range(40))
    >>> list(_listed_paths("cat /w/x ~/{a,b}/c")), len(list(_listed_paths("ls /w/{" + names + "}")))
    (['/w/x', '~/{a,b}/c'], 40)
    >>> list(_listed_paths("ls /w/{" + names + "}/$f"))
    Traceback (most recent call last):
        ...
    RuntimeError: one command names files by a long list in braces that cannot be written out; whoever has read the session can close it with --verified
    """
    for found in _COMMAND_PATH.finditer(command):
        path = found[1]
        if "{" not in path or path.startswith(_NOT_WORK) or not _too_long(path):
            yield path
            continue
        beside = (
            command[found.start(1) - 1 : found.start(1)] + command[found.end(1) :][:1]
        )
        unread = (
            set(beside) - _WORD_ENDS
            or _may_be_quoted(command, found.start(1), found.end(1))
            or "\\" in path
            or ".." in path
            or (path.startswith("~") and "HOME" in command)
        )
        if unread or any(map(_too_long, written := every_braced(path))):
            raise RuntimeError(
                "one command names files by a long list in braces that cannot be written "
                "out; whoever has read the session can close it with --verified"
            )
        yield from written


def _may_be_quoted(command: str, begins: int, ends: int) -> bool:
    """May what stands between ``begins`` and ``ends`` be a part of a quoted text? Where the
    same quote stands on both sides: which one closes which is not asked, for a comment or a
    here-document may hold one that opens nothing.

    >>> [_may_be_quoted(said, 9, 10) for said in ("bash -c 'x'", "ls 'a'   x", "echo ab  x")]
    [True, False, False]
    """
    return any(q in command[:begins] and q in command[ends:] for q in "'\"`")


def _too_long(path: str) -> bool:
    """Is a step of ``path`` longer than a file's name may be?"""
    return any(len(os.fsencode(step)) > _LONGEST_NAME for step in path.split("/"))


def _paths_in(kind: bytes, value: str) -> Iterable[str]:
    if kind != b"command":
        # `isabs` alone misses `/x` on Windows from Python 3.13; `dirname` keeps the
        # separators the transcript wrote.
        if value.startswith("/") or os.path.isabs(value):
            yield value if kind == b"cwd" else os.path.dirname(value)
        return
    home = str(Path.home())
    for token in _listed_paths(value):
        path = home + token[1:] if token.startswith("~") else token
        if not path.startswith(_NOT_WORK):
            yield path


#: Bump when what :func:`_touched_dirs` finds changes, so a kept answer is read again.
_TOUCHED_VERSION = 5


def _reached_dirs(work) -> set[str]:
    """The folders a session's commands ran in or named by a path only their own folder
    explains (``cd ../other && sed -i ...``, ``$HOME/x``, a ``cd`` on an earlier line).
    ``work`` is the session's :class:`crowsnest.ownwork.OwnWork`."""
    known: dict[str, bool] = {}
    # in scratch space only what a session running there reaches (:data:`_NOT_WORK`)
    scratch = any(c.startswith(_NOT_WORK) for c in work.cwds)

    def is_dir(path: str) -> bool:
        if path not in known:
            # every other app's folder is under `Library`: read in full only then
            apart = (path.startswith(_NOT_WORK) and not scratch) or (
                "library" in path.lower() and is_app_data(path)
            )
            known[path] = not apart and os.path.isdir(path)
        return known[path]

    return work.reached_dirs(is_dir)


def _touched_dirs(transcript: Path, *, cache_dir: Path | None = None) -> list[str]:
    """Paths a session's transcripts name: each record's ``cwd`` (it follows ``cd``), the
    folder of every ``file_path`` an edit named, every absolute path a shell command
    names (``git -C``, ``sed -i``, a heredoc), and the folders its commands reach by any
    other path (:func:`_reached_dirs`) -- its subagents' transcripts included.

    Path *metadata* only -- no turn, prompt or reply is read, which is openloops' business.
    Taking too many paths only keeps more sessions. Cached under ``data_dir()/guard/
    touched/`` by each file's size and mtime, since an idle session's transcripts do not
    change between runs. Raises ``OSError`` when the main transcript cannot be read: a
    caller keeps the session then.
    """
    files = _transcripts(transcript)
    key = [
        _TOUCHED_VERSION,
        *([f.name, f.stat().st_size, f.stat().st_mtime_ns] for f in files),
    ]
    cache_dir = data_dir() / "guard" / "touched" if cache_dir is None else cache_dir
    # the folder too: transcripts of one name in two places would undo each other's
    place = hashlib.sha1(str(transcript.parent).encode()).hexdigest()[:8]
    cache = cache_dir / f"{transcript.stem}-{place}.json"
    try:
        cached = json.loads(cache.read_text())
        if cached.get("key") == key:
            return cached["dirs"]
    except (OSError, ValueError, AttributeError, KeyError):
        pass
    from crowsnest import ownwork

    found: set[str] = set()
    for file in files:
        with file.open("rb") as f:
            for line in f:
                for kind, raw in _PATH_KEYS.findall(line):
                    try:
                        value = json.loads(b'"' + raw + b'"')
                    except ValueError:
                        continue
                    found.update(_paths_in(kind, value))
    found |= _reached_dirs(ownwork.own_work(files))
    dirs = sorted(found)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"key": key, "dirs": dirs}))
    except OSError:
        pass
    return dirs


def _git(args: Sequence[str], *, cwd: str | Path) -> str:
    """``git`` output; raises on failure or timeout, which keeps the session. Either names
    the checkout it was asked about."""
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=_GIT_LIMIT.get(),
            check=False,
            # LC_ALL: what git says when it fails is read (:data:`_NO_CHECKOUT`)
            env={
                **os.environ,
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_OPTIONAL_LOCKS": "0",
                "LC_ALL": "C",
            },
        )
    except subprocess.TimeoutExpired as exc:
        # the exception's own words say the command and not where it ran
        said = f"git {args[0]} in {cwd}"
        raise subprocess.TimeoutExpired(said, exc.timeout) from None
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} in {cwd}: {result.stderr.strip()}")
    return result.stdout


#: Folders under the home directory that hold other apps' data, which macOS guards with a
#: privacy prompt ("python3.12 would like to access data from other apps"). No checkout
#: lives there, and a ``git`` run there -- or a mere ``stat`` -- asks the user for consent
#: from an unattended job, and blocks it until someone answers. A transcript names such paths
#: whenever a session diagnoses the Mac, so they must be dropped before any filesystem call.
APP_DATA_DIRS = (
    "Library/Containers",
    "Library/Group Containers",
    "Library/Daemon Containers",
    "Library/Application Support/AddressBook",
    "Library/Application Support/CallHistoryDB",
    "Library/Application Support/com.apple.TCC",
    "Library/Application Support/MobileSync",
    "Library/Calendars",
    "Library/Cookies",
    "Library/HomeKit",
    "Library/IdentityServices",
    "Library/Mail",
    "Library/Messages",
    "Library/Metadata/CoreSpotlight",
    "Library/Safari",
    "Library/Suggestions",
)


def is_app_data(path: str | Path, *, home: str | Path | None = None) -> bool:
    """Whether ``path`` lies in a folder that holds another app's data (:data:`APP_DATA_DIRS`).

    Decided on the path's text alone, never by touching the filesystem.

    >>> is_app_data('/Users/me/Library/Containers/com.apple.podcasts/Data', home='/Users/me')
    True
    >>> is_app_data('~/Library/Group Containers/x', home='/Users/me')
    True
    >>> is_app_data('/Users/me/Library/CloudStorage/Dropbox/repo', home='/Users/me')
    False
    >>> is_app_data('/Users/me/py/proj/Library/Containers', home='/Users/me')
    False
    """
    home = os.path.normpath(str(Path.home() if home is None else home))
    text = str(path)
    if text.startswith("~"):
        text = home + text[1:]
    text = os.path.normpath(text)
    for sub in APP_DATA_DIRS:
        guarded = os.path.normpath(os.path.join(home, sub))
        if text == guarded or text.startswith(guarded + os.sep):
            return True
    return False


#: What git says of a folder that is in no checkout: outside any repository, inside a git
#: dir or a bare repository, or beside a ``.git`` file that is none.
_NO_CHECKOUT = (
    "not a git repository",
    "must be run in a work tree",
    "invalid gitfile format",
)


#: What git says of a checkout another user owns, which it then reads nothing of.
_ANOTHERS = "dubious ownership"


class _Checkouts(dict):
    """:func:`_checkouts`' answer, and beside it the checkouts git refused to read because
    another user owns them: ``{root: what git said}``."""

    def __init__(self):
        super().__init__()
        self.refused: dict[str, RuntimeError] = {}


#: Any of these set, and which checkout a folder is in is not told by the folders above it.
_GIT_PLACES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
)


def _checkout_top(folder: Path) -> str | None:
    """The nearest folder at or above ``folder`` with a ``.git`` in it, whose checkout is
    ``folder``'s too; ``""`` when there is none, so it is in no checkout. ``None`` where
    only git can tell: inside a git dir, in what may be a bare repository, a folder that
    cannot be entered. Looks where git looks, on ``folder``'s own file system."""
    if any(os.environ.get(name) for name in _GIT_PLACES) or not os.access(
        folder, os.X_OK
    ):
        return None
    here = os.path.realpath(folder)
    disk = os.stat(here).st_dev
    while True:
        names = {name for name in (".git", "HEAD") if os.path.lexists(f"{here}/{name}")}
        if ".git" in names:
            return here
        if "HEAD" in names or os.path.basename(here) == ".git":
            return None
        above = os.path.dirname(here)
        if above == here or os.stat(above).st_dev != disk:
            return ""
        here = above


def _each_braced(paths: Iterable[str]) -> Iterator[str]:
    """``paths``, one that holds a list in braces as each path it stands for: ``w/{a,b}/$f``
    is no folder, and with a long list no name a folder could have (#894). ``path`` too,
    where one could be called that.

    >>> list(_each_braced(["/w/x", "/w/{a,b}/c"]))
    ['/w/x', '/w/{a,b}/c', '/w/a/c', '/w/b/c']
    """
    for path in paths:
        if "{" not in path:
            yield path
            continue
        if not _too_long(path):
            yield path
        written = every_braced(path)
        yield from written if written != [path] else ()


def _checkouts(
    dirs: Iterable[str], *, memo: MutableMapping | None = None
) -> dict[str, set[str]]:
    """``{git common dir: {worktree roots}}`` for every directory that is in a git checkout.

    A path that does not exist is walked up to the nearest folder that does. Git prints
    the common dir relative to the folder it ran in, so it is resolved against that one.
    A path in another app's data (:func:`is_app_data`) is skipped untouched, and so is a
    folder that is gone or cannot be entered. Any other failure (a timeout on a busy
    machine) raises, which keeps the session: a checkout left out is work nobody looked at.
    One git refuses because another user owns it is in ``refused`` instead, for the caller
    to say whether the session worked there.

    Git is asked once per checkout, not once per folder (#808: a session that worked all
    over the machine names hundreds), and with a ``memo`` once per run.
    """
    found = _Checkouts()
    memo = {} if memo is None else memo
    seen: set[Path] = set()

    def asked(at: str | Path) -> tuple[str, str]:
        """``(git common dir, worktree root)`` of the checkout ``at`` is in."""
        top, common = _git(
            ["rev-parse", "--show-toplevel", "--git-common-dir"], cwd=at
        ).splitlines()[:2]
        return str((Path(at) / common).resolve()), top

    def shared(top: str) -> tuple[str, str] | None:
        """What git says at ``top``, which holds for every folder this side of the next
        ``.git``; ``None`` when it gives no answer there (a ``core.worktree`` that is one
        of its folders, say)."""
        key = ("checkout", top)
        if key not in memo:
            try:
                memo[key] = asked(top)
            except (RuntimeError, OSError):
                memo[key] = None  # asked again where it is needed, which says why
        return memo[key]

    for d in _each_braced(dirs):
        if is_app_data(d):
            continue
        here = Path(d)
        while not here.is_dir() and here != here.parent:
            here = here.parent
        if here == here.parent or here in seen:
            continue
        seen.add(here)
        try:
            top = _checkout_top(here)
            if top == "":
                continue  # in no checkout
            common, root = (top and shared(top)) or asked(here)
        except RuntimeError as exc:
            if any(said in str(exc) for said in _NO_CHECKOUT):
                continue
            if _ANOTHERS in str(exc):
                root = next(
                    (p for p in (here, *here.parents) if (p / ".git").exists()), here
                )
                found.refused[str(root)] = exc
                continue
            raise
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            if here.is_dir() and os.access(here, os.X_OK):
                raise  # git itself could not be run
            continue
        found.setdefault(common, set()).add(root)
    return found


_IN_PROGRESS = (
    "MERGE_HEAD",
    "rebase-merge",
    "rebase-apply",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
)


#: The branch names that count as a remote's default. A remote's ``HEAD`` naming any other
#: branch -- a remote cloned from a working checkout, whose HEAD is a feature branch -- is
#: not trusted: work there would read as landed.
DEFAULT_BRANCHES = ("main", "master")


def _default_branches(repo: Path) -> list[str]:
    """Each remote's default branch: ``refs/remotes/<r>/main`` or ``master`` (what its
    ``HEAD`` points at, when that is one of them). ``[]`` for a repository with no remote."""
    lines = _git(
        ["for-each-ref", "--format=%(refname)%09%(symref)", "refs/remotes"], cwd=repo
    )
    refs = dict(line.split("\t", 1) for line in lines.splitlines() if "\t" in line)
    heads = [
        target
        for ref, target in refs.items()
        if ref.endswith("/HEAD") and target.rsplit("/", 1)[-1] in DEFAULT_BRANCHES
    ]
    if heads:
        return heads
    return [ref for ref in refs if ref.rsplit("/", 1)[-1] in DEFAULT_BRANCHES]


def on_default_branch(
    repo: Path, rev: str, *, targets: Sequence[str] | None = None
) -> bool:
    """Is ``rev`` merged into a remote's default branch? Pushed is not landed: a branch on
    the remote with an open (or closed) pull request is still unlanded work. ``targets``
    are the default branches, when a caller has already listed them."""
    targets = _default_branches(repo) if targets is None else targets
    if not targets:
        return False
    return not _git(["rev-list", "-n1", rev, "--not", *targets], cwd=repo).strip()


def _worktree_entries(repo: Path) -> list[tuple[str, str, bool]]:
    """``(path, HEAD, prunable)`` for each of the repository's worktrees.

    A *prunable* worktree's checkout is gone (a temp-dir cleaner can leave its folders and
    take its ``.git`` file): git cannot open it, so :func:`unlanded` checks only its
    ``HEAD``, which git still records, instead of raising on it.
    """
    out: list[tuple[str, str, bool]] = []
    for block in _git(["worktree", "list", "--porcelain"], cwd=repo).split("\n\n"):
        lines = block.splitlines()
        if not lines or not lines[0].startswith("worktree "):
            continue
        head = next(
            (ln.removeprefix("HEAD ") for ln in lines if ln.startswith("HEAD ")), ""
        )
        prunable = any(ln == "prunable" or ln.startswith("prunable ") for ln in lines)
        out.append((lines[0].removeprefix("worktree "), head, prunable))
    return out


def _worktrees(repo: Path) -> list[str]:
    """The worktrees git can open: every one but the prunable."""
    return [path for path, _, prunable in _worktree_entries(repo) if not prunable]


def _active_since(worktree: str, since: float) -> bool:
    """Did anything move in this worktree after ``since`` (its ``HEAD`` log or index)?"""
    try:
        git_dir = Path(_git(["rev-parse", "--absolute-git-dir"], cwd=worktree).strip())
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return True
    stamps = [
        p.stat().st_mtime
        for p in (git_dir / "logs" / "HEAD", git_dir / "index")
        if p.exists()
    ]
    return max(stamps, default=0.0) >= since


def unlanded(
    dirs: Iterable[str],
    *,
    since: float,
    is_landed: Callable[[Path, str], bool] | None = None,
) -> list[str]:
    """Why work in these directories is not landed; ``[]`` when all of it is.

    For every git checkout the directories are in, over the worktrees they name plus any
    other worktree of the repository that moved after ``since`` (a subagent's
    ``.claude/worktrees/agent-*``):

    * any change, untracked files included (ignored ones not);
    * a merge, rebase, cherry-pick, revert or bisect in progress;
    * a ``HEAD`` that is not landed (a detached session worktree included);
    * any branch of the repository that is not landed, when it moved or was committed to
      after ``since`` -- a branch older than the session is not its work;
    * a stash pushed after ``since``.

    *Landed* is ``is_landed(repo, rev)``, by default :func:`on_default_branch`: merged
    into a remote's default branch. Pushed is not landed, and a repository with no
    remote has nothing landed. Raises when git cannot answer; the caller keeps the
    session.
    """
    if is_landed is None:
        listed: dict[Path, list[str]] = {}

        def is_landed(repo: Path, rev: str) -> bool:
            if repo not in listed:
                listed[repo] = _default_branches(repo)
            return on_default_branch(repo, rev, targets=listed[repo])

    reasons: list[str] = []
    checkouts = _checkouts(dirs)
    for root, said in checkouts.refused.items():
        raise RuntimeError(f"{root} cannot be read") from said
    for common, touched in sorted(checkouts.items()):
        repo = Path(common)
        name = repo.parent.name if repo.name == ".git" else repo.name
        others = [w for w in _worktrees(repo) if w not in touched and Path(w).is_dir()]
        for wt in sorted(touched) + [w for w in others if _active_since(w, since)]:
            if _git(["status", "--porcelain"], cwd=wt).strip():
                reasons.append(f"uncommitted changes in {wt}")
            git_dir = Path(_git(["rev-parse", "--absolute-git-dir"], cwd=wt).strip())
            busy = [m for m in _IN_PROGRESS if (git_dir / m).exists()]
            if busy:
                reasons.append(f"{busy[0]} in progress in {wt}")
            head = _git(["rev-parse", "HEAD"], cwd=wt).strip()
            if head and not is_landed(repo, head):
                reasons.append(f"{wt}'s HEAD is not merged into the default branch")
        for path, head, prunable in _worktree_entries(repo):
            if prunable and head and not is_landed(repo, head):
                reasons.append(f"{path} is gone, and its HEAD is not merged")
        refs = _git(
            ["for-each-ref", "--format=%(refname)%09%(committerdate:unix)", "refs/heads"],
            cwd=repo,
        )
        for line in refs.splitlines():
            ref, _, committed = line.partition("\t")
            log = repo / "logs" / ref
            moved = log.stat().st_mtime if log.exists() else 0.0
            if max(float(committed or 0), moved) < since:
                continue
            if not is_landed(repo, ref):
                reasons.append(
                    f"branch {ref.removeprefix('refs/heads/')} of {name} is not merged"
                )
        stash_log = repo / "logs" / "refs" / "stash"
        if stash_log.exists() and stash_log.stat().st_mtime >= since:
            reasons.append(f"a stash in {name} newer than the session")
    return reasons


# --------------------------------------------------------------------------------------
# The reaper


@dataclass
class ReapContext:
    """What every check reads, gathered once per run.

    ``verdicts`` maps a session id to its triage verdict (``group``, ``said_at``);
    ``parents`` holds the names and ids of sessions that spawned a live one, in any of
    this machine's homes (:func:`_live_parents`; ``live`` is those sessions'
    ``(label, id)`` pairs, which ``close --with-children`` recomputes from as it closes;
    ``live_error`` says why the other homes could not be read, and then every parent
    an edge names is kept); ``settled`` the ``(label, id)`` of live sessions resting past
    ``idle_hours`` (:func:`_settled`), which keep no parent: a child idle for a day
    reports to nobody, and a parent of one stayed open as long as it did; ``callers`` the
    session ids of whoever runs this; ``is_landed`` is :func:`unlanded`'s (ancestry);
    ``prs(slug, branch)`` lists a branch's pull requests, by default
    :func:`crowsnest.ownwork.gh_prs` (squash merges and stated holds, #198); ``memo``
    keeps git and pull-request answers for the run, so a shared checkout is asked once.
    ``claims`` maps a session id to its "can be archived" claim (:mod:`crowsnest.claims`);
    ``None`` reads :func:`crowsnest.claims.dflt_store` when a check first needs it.
    ``peek(session)`` is its tmux pane with escapes, ``None`` when it has none
    (:func:`crowsnest.prompt.dflt_peek` in a reaper run; nothing to read by default).
    ``ledger_dir`` is where the ledgers triage read live (``None``: the default folder);
    a ``state`` written by hand is dated from the session's own write to it (#583).
    ``ledger_verdicts`` maps the id of a session running a command (``shell``) to the
    verdict its ledger alone gives (:func:`ledger_only_verdicts`): triage's own verdict
    for it is the registry's ``working``, which outranks the ledger, so ``close
    --include-shell`` reads this one instead (#532).
    ``derived`` (#638, ``None`` by default) keeps answers read from a session's
    transcripts while those are unchanged (:func:`derived_store`): the claim's own turn
    for :func:`check_claimed`, and :func:`check_nothing_unlanded`'s verdict while its
    checkouts are unchanged too, for at most :func:`_reuse_window`. Only what shows or
    proposes passes one, the roster's archive marks and :func:`crowsnest.tools.finished`,
    since ``close`` checks each session again: the reaper and ``close`` always read afresh.
    """

    settings: GuardSettings
    now: float = field(default_factory=time.time)
    verdicts: Mapping[str, Mapping] = field(default_factory=dict)
    ledger_verdicts: Mapping[str, Mapping] = field(default_factory=dict)
    parents: frozenset[str] = frozenset()
    live: frozenset[tuple[str, str]] = frozenset()
    settled: frozenset[tuple[str, str]] = frozenset()
    live_error: str = ""
    callers: frozenset[str] = frozenset()
    argv_of: Callable[[int], list[str] | None] = lambda pid: None
    touched_cache: Path | None = None
    is_landed: Callable[[Path, str], bool] | None = None
    prs: Callable[[str, str], list[dict]] | None = None
    memo: dict = field(default_factory=dict)
    claims: Mapping[str, Mapping] | None = None
    peek: Callable[[LiveSession], str | None] = lambda session: None
    ledger_dir: Path | None = None
    derived: MutableMapping[str, Any] | None = None


def _add_dirs(argv: Sequence[str] | None) -> list[str]:
    """The ``--add-dir`` values on a ``claude`` command line."""
    out, taking = [], False
    for token in argv or ():
        if token == "--add-dir":
            taking = True
            continue
        if taking and token.startswith("-"):
            taking = False
        if taking:
            out.append(token)
    return out


def _epoch(stamp: str) -> float:
    from datetime import datetime

    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _tail_cache():
    """The tail cache the reaper's checks read through
    (:func:`crowsnest.activity.dflt_cache`): a plan reads every idle session's tail."""
    from crowsnest.activity import dflt_cache

    return dflt_cache()


def _last_active(session: LiveSession) -> float:
    """When the session last did something: its last prompt or reply.

    Not the transcript's mtime or the registry's status time: Remote Control and Claude
    Code's own housekeeping append records (``bridge-session``, ``system``) and refresh
    the status while a session sits untouched for days, which measured on tw made every
    idle session look active within the hour. When the transcript's tail holds no turn
    at all, the later of those two is used, which can only make a session look *more*
    recent -- the side that keeps it.
    """
    from crowsnest.activity import read_activity

    try:
        act = read_activity(
            session.transcript, session_id=session.session_id, cache=_tail_cache()
        )
        turn = max(_epoch(act.last_prompt_at), _epoch(act.last_text_at))
    except (OSError, ValueError):
        turn = 0.0
    if turn:
        return turn
    try:
        mtime = Path(session.transcript).stat().st_mtime
    except OSError:
        mtime = 0.0
    return max(session.status_since, mtime)


def check_protected(session: LiveSession, ctx: ReapContext) -> str | None:
    if session.name and session.name in ctx.settings.protect:
        return "protected ([guard] protect)"
    if session.session_id in ctx.callers:
        return "it is the session running the reaper"
    if session.label in ctx.parents or session.session_id in ctx.parents:
        return "it spawned a session that is still alive"
    return None


def check_resting(session: LiveSession, ctx: ReapContext) -> str | None:
    if session.status not in RESTING:
        return f"it is {session.status}"
    return None


def check_resting_or_done_shell(session: LiveSession, ctx: ReapContext) -> str | None:
    """:func:`check_resting`, except that a session running a command (``shell``) passes
    when its ledger says it is done (#532): what ``close --include-shell`` uses."""
    if session.status in RESTING:
        return None
    if session.status != "shell":
        return f"it is {session.status}"
    # Triage's verdict for a session running a command is the registry's `working`,
    # whatever its ledger says, so the ledger's own verdict is read here (#532).
    verdict = ctx.ledger_verdicts.get(session.session_id)
    # The all-clear must also be newer than the command it is running: one started after
    # it is work the all-clear never covered (a deploy, a watch it will act on).
    why = _not_done(session, ctx, verdict=verdict, not_before=session.status_since)
    return f"it is running a command and {why}" if why else None


def check_idle_for(session: LiveSession, ctx: ReapContext) -> str | None:
    hours = (ctx.now - _last_active(session)) / 3600
    if hours < ctx.settings.idle_hours:
        return f"active {hours:.1f}h ago (closes after {ctx.settings.idle_hours:g}h)"
    return None


def check_ledger_done(session: LiveSession, ctx: ReapContext) -> str | None:
    if not ctx.settings.require_done:
        return None
    return _not_done(session, ctx)


def _not_done(
    session: LiveSession,
    ctx: ReapContext,
    *,
    verdict: Mapping | None = None,
    not_before: float = 0.0,
) -> str | None:
    """Why the ledger does not say this session is done now, or ``None`` when it does.

    A session that made a claim (#303) is done only while :func:`check_claimed` holds:
    its ``state`` was written by the claim, and triage dates a state by the ledger
    file's time, which the Stop hook moves every turn. ``verdict`` is the one to judge
    (default: triage's, ``ctx.verdicts``); ``not_before`` a time the all-clear must also
    be newer than (``close --include-shell``: when the running command began).
    """
    if session.session_id in _claims(ctx):
        return check_claimed(session, ctx)
    if verdict is None:
        verdict = ctx.verdicts.get(session.session_id) or {}
    group = verdict.get("group", "unclassified")
    if group != "safe_to_close":
        return f"its ledger does not say it is done ({group})"
    # The all-clear must be this session's, and newer than the last thing it was asked:
    # a ledger is keyed by name, so a reused name inherits one, and a session given new
    # work after writing it is no longer done.
    if why := _not_its_ledger(session, ctx):
        return why
    said = _epoch(str(verdict.get("said_at") or ""))
    if not said and verdict.get("source") == STATE_SOURCE:
        said = _state_written_at(session, ctx)
    if not said:
        return (
            "its ledger's all-clear has no time (no `state at` stamp, and no write of "
            "these words to its ledger in its transcript), so it may predate its last work"
        )
    from crowsnest.activity import read_activity

    asked = _epoch(
        read_activity(
            session.transcript, session_id=session.session_id, cache=_tail_cache()
        ).last_prompt_at
    )
    if not asked:
        return "its last prompt is out of view, so its all-clear may predate it"
    began = _first_stamp(Path(session.transcript)) or session.started_at
    if said < max(asked, began):
        return "its ledger's all-clear is older than its last prompt"
    if not_before and said < not_before:
        return "its ledger's all-clear is older than the command it is running"
    return _last_message_asks(session)


def _last_message_asks(session: LiveSession) -> str | None:
    """What the session's last message asks its owner, or ``None``.

    A session says it is done and then ends its turn, so an ask there is newer than its
    all-clear. An ask that was answered, or that only names what ``--recorded`` gave,
    still counts: a session kept for nothing costs little. Only the last message is read:
    a later one that asks nothing hides the ask before it.
    """
    from crowsnest.activity import read_activity
    from crowsnest.triage import _one_line, asks_in

    asks = asks_in(
        read_activity(
            session.transcript, session_id=session.session_id, cache=_tail_cache()
        ).last_assistant_text
    )
    return f"its last message asks the owner: {_one_line(asks[0])}" if asks else None


#: The triage source of a verdict read off the ledger's ``state`` field: the only one
#: :func:`_state_written_at` may date (#583).
STATE_SOURCE = "ledger:state"


def _not_its_ledger(session: LiveSession, ctx: ReapContext) -> str | None:
    """Why the ledger named after this session may hold another's words, or ``None``.

    A ledger is one file per name, and two homes may each hold a session of that name:
    one's "done" then read as the other's. Kept when another live session of the name
    is about (:attr:`ReapContext.live`), or when the ledger's own ``sessions`` list ends
    with another session, unless that one is gone and this one was started (resumed)
    after it was first seen: the list names each session once, where it first came. A
    ledger that lists none is taken as this session's."""
    from crowsnest.ledger import ledger_path, read_ledger, session_entries

    path = ledger_path(session.label, ledger_dir=ctx.ledger_dir)
    try:
        page = read_ledger(session.label, ledger_dir=path.parent)
        entries = session_entries(page["fields"]["sessions"])
    except (OSError, ValueError, KeyError):
        return None  # triage read it a moment ago: the verdict stands on what it read
    last = entries[-1] if entries else None
    if last and not session.session_id.startswith(last["id"]):
        gone = not any(live.startswith(last["id"]) for _, live in ctx.live)
        first_seen = _epoch(last["first_seen"])
        if not (gone and first_seen and session.started_at > first_seen):
            return "its ledger's last session is another one of its name"
    if not any(page["fields"].values()):
        return None  # no ledger here: the verdict came from elsewhere
    for label, session_id in sorted(ctx.live):
        if session_id == session.session_id or not label:
            continue
        if ledger_path(label, ledger_dir=ctx.ledger_dir) == path:
            return f"another live session ({session_id[:8]}) shares its ledger"
    return None


def _state_written_at(session: LiveSession, ctx: ReapContext) -> float:
    """When the session last wrote its ledger's current ``state`` by hand, from its own
    tool calls (:func:`crowsnest.ownwork.wrote_words_at`, #583): a ``state`` edited in
    place has no ``state at`` stamp, so triage dates it nowhere. ``0.0`` when no call of
    this session definitely wrote those words, or on any doubt."""
    from crowsnest import ownwork
    from crowsnest.ledger import field_value, ledger_path, read_ledger

    try:
        path = ledger_path(session.label, ledger_dir=ctx.ledger_dir)
        state = read_ledger(session.label, ledger_dir=path.parent)["fields"]["state"]
        if not state.strip():
            return 0.0
        return ownwork.wrote_words_at(
            session.transcript, path, f"state: {state}", field_of=field_value
        )
    except Exception:  # noqa: BLE001 -- doubt keeps the session
        return 0.0


#: Bump when what a :attr:`ReapContext.derived` answer means changes (a rule of
#: :func:`_since_claim` or of :mod:`crowsnest.ownwork`): every kept answer is then read
#: again (#638).
DERIVED_VERSION = 13

#: How long the roster's archive marks reuse a verdict that *keeps* a session, while its
#: transcripts and its checkouts' git metadata are unchanged (#638), at least: each
#: session's window is spread up to twice this (:func:`_reuse_window`), so the marks do
#: not all expire on one roster. A stale keep only shows a session archivable late.
UNLANDED_REUSE_S = 1800.0

#: How long they reuse a verdict that *passes* (nothing unlanded): it is what shows a
#: session archivable, so it also needs every checkout's ``git status`` unchanged (an
#: edit by anyone in the working tree), and this short bound covers what no local file
#: shows (a pull request marked ready or closed on GitHub). ``close --archivable`` checks
#: afresh whatever the mark said.
PASS_REUSE_S = 300.0

#: How long a kept answer lives unread before :func:`prune_derived` removes it.
DERIVED_KEEP_S = 2 * 86400.0

#: The files and folders of a git dir whose change says HEAD, the index, a ref, a stash
#: or an operation in progress moved (a ref written loose moves its folder's time).
_GIT_FILES = (
    "HEAD",
    "index",
    "packed-refs",
    "FETCH_HEAD",
    "ORIG_HEAD",
    "logs/HEAD",
    "logs/refs/stash",
    "worktrees",
    "reftable",
    "reftable/tables.list",
    *_IN_PROGRESS,
)

_DERIVED_KEY = re.compile(r"[a-z]+-[0-9a-f]{40}")


def derived_store(folder: Path | None = None) -> MutableMapping[str, Any]:
    """Where :attr:`ReapContext.derived` keeps its answers: one JSON file per session and
    kind under ``data_dir()/guard/derived/`` (#638)."""
    from crowsnest.recent import JsonFiles

    return JsonFiles(_derived_folder(folder), key=_DERIVED_KEY)


def _derived_folder(folder: Path | None = None) -> Path:
    return data_dir() / "guard" / "derived" if folder is None else Path(folder)


def prune_derived(
    folder: Path | None = None,
    *,
    older_than: float = DERIVED_KEEP_S,
    now: float | None = None,
) -> int:
    """Remove the kept answers not written for ``older_than`` seconds; how many went.

    A session gone, or one whose answer was simply never needed again, leaves its file:
    this is what keeps the folder from growing for good. A failure removes nothing."""
    now = time.time() if now is None else now
    gone = 0
    try:
        entries = list(_derived_folder(folder).glob("*.json"))
    except OSError:
        return 0
    for path in entries:
        with contextlib.suppress(OSError):
            if now - path.stat().st_mtime > older_than:
                path.unlink()
                gone += 1
    return gone


def _derived_key(kind: str, session: LiveSession) -> str:
    import hashlib

    who = "\0".join((session.home or "", session.session_id, str(session.transcript)))
    return f"{kind}-{hashlib.sha1(who.encode('utf-8')).hexdigest()}"


def _digest(value: Any) -> str:
    import hashlib

    text = json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _reuse_window(key: str, why: str | None) -> float:
    """How long a kept verdict for ``key`` may be reused: :data:`PASS_REUSE_S` for a pass,
    else :data:`UNLANDED_REUSE_S` to twice that, fixed for ``key`` (its last hex digits).

    >>> _reuse_window("unlanded-" + "0" * 40, "kept") == UNLANDED_REUSE_S
    True
    >>> _reuse_window("unlanded-" + "f" * 40, None) == PASS_REUSE_S
    True
    """
    if why is None:
        return PASS_REUSE_S
    return UNLANDED_REUSE_S * (1 + int(key[-4:], 16) / 0x10000)


def _stat_of(path: Path) -> list[int] | None:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return [st.st_size, st.st_mtime_ns, st.st_ino]


def _files_stamp(files: Iterable[Path]) -> list | None:
    """``[[name, size, mtime_ns, inode], ...]`` of ``files`` with :data:`DERIVED_VERSION`;
    ``None`` when one cannot be read."""
    try:
        return [DERIVED_VERSION, *([str(f), _stat_of(f)] for f in files)]
    except OSError:
        return None


def _git_stamp(common: str) -> str | None:
    """A digest of the git metadata of the repository whose common dir this is: each git
    dir's :data:`_GIT_FILES` and every folder under its ``refs``, a linked worktree's own
    included. Stats only, no git; ``None`` when a folder cannot be read."""
    out: list = []
    try:
        base = Path(common)
        spread = base / "worktrees"
        for g in [base, *(sorted(spread.iterdir()) if spread.is_dir() else ())]:
            out.append([str(g), *(_stat_of(g / f) for f in _GIT_FILES)])
            out.extend(
                sorted([d, os.stat(d).st_mtime_ns] for d, _, _ in os.walk(g / "refs"))
            )
    except OSError:
        return None
    return _digest(out)


def _git_stamps(
    checkouts: Mapping[str, Iterable[str]], *, memo: MutableMapping
) -> dict[str, list | None]:
    """:func:`_git_stamp` of each repository and which of its worktree roots are there
    (``checkouts`` as :func:`_checkouts` gives). A repository is stamped once per run, by
    the first session to look at it: ``memo`` hands its git answers to the later ones, so
    their verdicts rest on the stamp from before those answers."""
    out: dict[str, list | None] = {}
    for common, roots in checkouts.items():
        key = ("git stamp", common)
        if key not in memo:
            memo.setdefault(key, _git_stamp(common))
        stamp = memo[key]
        out[common] = stamp and [stamp, *(os.path.isdir(r) for r in sorted(roots))]
    return out


def _tree_stamp(
    checkouts: Mapping[str, Iterable[str]], *, memo: MutableMapping
) -> str | None:
    """A digest of every root's ``git status`` (untracked files listed one by one): what
    the git metadata does not show, an edit in the working tree. Each root is asked once
    per run (``memo``), before the first reading of it, since that one is shared too: a
    root that could not be asked then has no stamp for the rest of the run. ``None`` when
    any has none."""
    out = []
    for root in sorted(r for roots in checkouts.values() for r in roots):
        key = ("tree stamp", root)
        if key not in memo:
            stamp = None
            with contextlib.suppress(Exception):  # no stamp, no reuse
                said = _git(["status", "--porcelain=v1", "-z", "-uall"], cwd=root)
                stamp = _digest(said)
            memo.setdefault(key, stamp)
        out.append([root, memo[key]])
    return None if any(stamp is None for _, stamp in out) else _digest(out)


def check_nothing_unlanded(session: LiveSession, ctx: ReapContext) -> str | None:
    """Keep the session while work *it made* is unlanded (#198): its own uncommitted
    changes, branches it named, the HEAD of a worktree it ran in, an operation in
    progress, a stash it pushed. Another session's leftovers in a shared checkout, a
    squash-merged branch, a held pull request, a gone worktree and an app's data checkout
    keep nothing. See :mod:`crowsnest.ownwork`.

    With :attr:`ReapContext.derived` (what only shows or proposes, #638) a verdict is
    reused while the session's transcripts and the folders they touched are unchanged: a
    keep for :func:`_reuse_window` while the git metadata of the checkouts its reasons name
    is unchanged (#808: a commit in any other of the hundreds a session may have touched
    does not land this one's work), a pass for :data:`PASS_REUSE_S` and only while the git
    metadata and the ``git status`` of every checkout are."""
    transcript = Path(session.transcript)
    at_stage("reading which folders its transcript touched")
    dirs = {session.cwd, *_add_dirs(ctx.argv_of(session.pid))}
    dirs.update(_touched_dirs(transcript, cache_dir=ctx.touched_cache))
    store = ctx.derived
    if store is None:
        checkouts = _checkouts(dirs, memo=ctx.memo)
        return _nothing_unlanded(session, ctx, transcript, checkouts)[0]
    # Stamped before anything is read, so a change while it runs is a miss next time.
    key = _derived_key("unlanded", session)
    files = _files_stamp(_transcripts(transcript))
    touched = _digest(sorted(dirs))

    def judged(
        checkouts: Mapping[str, Collection[str]], *, partial: bool = False
    ) -> str | None:
        """The verdict over ``checkouts``, kept in ``store``; over only some of them
        (``partial``), no verdict but a keep holds."""
        stamps = _git_stamps(checkouts, memo=ctx.memo)
        tree = _tree_stamp(checkouts, memo=ctx.memo)
        why, rests_on = _nothing_unlanded(session, ctx, transcript, checkouts)
        stamps = {common: stamps[common] for common in rests_on}
        kept = why or (tree is not None and not partial)
        if kept and None not in (files, *stamps.values()):
            with contextlib.suppress(Exception):  # a cache never fails its reader
                store[key] = {
                    "files": files,
                    "dirs": touched,
                    "checkouts": {c: sorted(checkouts[c]) for c in rests_on},
                    "git": stamps,
                    "tree": None if why else tree,
                    "at": ctx.now,
                    "why": why,
                }
        return why

    named: dict[str, set[str]] = {}
    with contextlib.suppress(KeyError, TypeError, ValueError, OSError):
        kept = store[key]
        why, rests_on = kept["why"], kept["checkouts"]
        if files is not None and kept["files"] == files and kept["dirs"] == touched:
            if (
                0 <= ctx.now - float(kept["at"]) < _reuse_window(key, why)
                and kept["git"] == _git_stamps(rests_on, memo=ctx.memo)
                and (why or kept["tree"] == _tree_stamp(rests_on, memo=ctx.memo))
            ):
                return why
            if why and rests_on:
                named = {c: set(r) for c, r in rests_on.items()}
    # What kept it most often keeps it still: look there first, and everywhere only when
    # there is nothing left (#808).
    if named:
        with contextlib.suppress(Exception):  # one of them is gone, say: look everywhere
            if why := judged(named, partial=True):
                return why
    at_stage("finding the checkouts it touched")
    return judged(_checkouts(dirs, memo=ctx.memo))


def _nothing_unlanded(
    session: LiveSession,
    ctx: ReapContext,
    transcript: Path,
    checkouts: dict[str, set[str]],
) -> tuple[str | None, Collection[str]]:
    """:func:`check_nothing_unlanded` once its checkouts are found: the verdict, and which
    of them it rests on: those its words name when it keeps, else every one."""
    from crowsnest import ownwork

    if not checkouts:
        said = "it touched no git checkout, so whether its work landed cannot be told"
        return said, ()
    at_stage(f"reading its transcript ({len(checkouts)} checkouts)")
    work = ownwork.own_work(_transcripts(transcript))
    for root, said in getattr(checkouts, "refused", {}).items():
        if work.worked_in(root):
            raise said  # nobody can say what is in it: kept
    since = min(filter(None, (_first_stamp(transcript), session.started_at)), default=0.0)
    asks_landed = ctx.is_landed

    def is_landed(repo: Path, rev: str) -> bool:
        at_stage(f"asking whether {rev[:12]} landed in {repo}")
        if asks_landed is not None:
            landed = asks_landed(repo, rev)
        else:
            key = ("targets", str(repo))
            if key not in ctx.memo:
                ctx.memo[key] = _default_branches(repo)
            landed = on_default_branch(repo, rev, targets=ctx.memo[key])
        at_stage(f"matching its commands against {repo}")
        return landed

    asks_prs = ownwork.gh_prs if ctx.prs is None else ctx.prs

    def git(args: Sequence[str], *, cwd: str | Path) -> str:
        at_stage(f"git {args[0] if args else ''} in {cwd}")
        out = _git(args, cwd=cwd)
        at_stage(f"matching its commands against {cwd}")  # #578's slow part was here
        return out

    def prs(slug: str, branch: str) -> list[dict]:
        at_stage(f"asking GitHub for {slug}'s pull requests from {branch}")
        found = asks_prs(slug, branch)
        at_stage(f"matching its work against {slug}'s pull requests")
        return found

    # An app's data folders, and the person's drop zones (#321): a deploy target is a
    # checkout every deploy rewrites, so its dirt is nobody's unlanded work.
    not_work = (
        *ownwork.data_roots(),
        *(os.path.realpath(Path(z).expanduser()) for z in ctx.settings.drop_zones),
    )
    tool_homes = ownwork.tool_roots()
    found: dict[str, str] = {}  # each reason, and the checkout it was found in
    for common in sorted(checkouts):
        for reason in ownwork.own_unlanded(
            work,
            {common: checkouts[common]},
            since=since,
            git=git,
            is_landed=is_landed,
            prs=prs,
            memo=ctx.memo,
            step=at_stage,
            # longer than git's own limit, so the one that asked answers first
            scan_wait=_GIT_LIMIT.get() + _SCAN_MARGIN_S,
            not_work=not_work,
            tool_homes=tool_homes,
        ):
            found.setdefault(reason, common)
    if not found:
        return None, checkouts
    shown = list(found)[:2]
    more = f" (+{len(found) - 2} more)" if len(found) > 2 else ""
    return "unlanded work: " + "; ".join(shown) + more, {found[r] for r in shown}


def check_prompt_empty(session: LiveSession, ctx: ReapContext) -> str | None:
    """Keep the session while its prompt box holds text it has not sent (#377): closing
    it would lose that text, which no transcript holds. A session with no pane to read
    keeps nothing; a pane whose box cannot be found keeps it (doubt keeps)."""
    return _unsent_reason(session, ctx.peek)


def _unsent_reason(
    session: LiveSession, peek: Callable[[LiveSession], str | None]
) -> str | None:
    """Why the session's prompt box keeps it, or ``None``: text typed and not sent, or a
    box that cannot be read on a pane that exists."""
    from crowsnest.prompt import unsent_text

    if session.status not in RESTING:
        return None  # check_resting keeps it already; no capture needed
    pane = peek(session)
    if pane is None:
        return None
    text = unsent_text(pane)
    if text is None:
        return "its prompt box could not be read on its pane"
    if text:
        return f"its prompt holds unsent text ({len(text)} characters)"
    return None


#: The reaper's checks, cheap first. Each returns why the session is kept, or ``None``.
#: ``nothing_unlanded`` runs git, so it runs only once every cheaper check has passed.
DFLT_CHECKS: tuple[Callable[[LiveSession, ReapContext], str | None], ...] = (
    check_protected,
    check_resting,
    check_idle_for,
    check_ledger_done,
    check_prompt_empty,
    check_nothing_unlanded,
)


#: The step a session's checks are on, as a one-item list the plan's worker owns for
#: that session (#558): a session kept for outlasting the timeout says where its checks
#: were. Unset outside a worker, where :func:`at_stage` does nothing.
_STAGE: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar(
    "crowsnest_check_stage", default=None
)


def at_stage(stage: str) -> None:
    """Note the step this session's checks are on (``"git status in /repo"``); a check
    that may be slow calls it as each step starts and ends, and a timeout reports the
    last one."""
    cell = _STAGE.get()
    if cell is not None:
        cell[0] = stage


def _check_name(check: Callable) -> str:
    """A check's name for a reason or a stage; a partial or a callable object has none
    of its own, so its type's (#558 review)."""
    try:
        name = str(getattr(check, "__name__", None) or type(check).__name__)
        return name.removeprefix("check_")
    except Exception:  # noqa: BLE001 -- a check object whose attributes raise
        return str(type(check).__name__)


def _reasons(
    session: LiveSession,
    ctx: ReapContext,
    checks: Sequence[Callable[[LiveSession, ReapContext], str | None]],
) -> list[str]:
    reasons: list[str] = []
    for i, check in enumerate(checks):
        if reasons and i == len(checks) - 1:
            break  # the expensive last check only decides between passes
        try:
            at_stage(_check_name(check))
            why = check(session, ctx)
        except Exception as exc:  # noqa: BLE001 -- a check that cannot answer keeps it
            why = f"{_check_name(check)} could not tell: {exc}"
        if why:
            reasons.append(why)
    return reasons


#: How many sessions :func:`plan` checks at once, and how long one session's checks may
#: take before it is kept as "could not tell" (#228). The checks are mostly ``git`` and
#: ``gh`` calls waiting on a disk or the network, which threads overlap.
PLAN_WORKERS = 8
PLAN_TIMEOUT_S = 120.0
#: The same in :func:`close`, for the few sessions a person named (#791).
NAMED_TIMEOUT_S = 600.0


def _limits(count: int, *, patient: bool = True) -> dict[str, float]:
    """How long :func:`close` gives the checks of ``count`` sessions. Nothing closes before
    every check is done, so the longer limits are for one round of the workers at most.

    >>> _limits(1)["timeout"] > _limits(1, patient=False)["timeout"] == PLAN_TIMEOUT_S
    True
    """
    if not patient or count > PLAN_WORKERS:
        return {"timeout": PLAN_TIMEOUT_S, "git_timeout": GIT_TIMEOUT}
    return {"timeout": NAMED_TIMEOUT_S, "git_timeout": NAMED_GIT_TIMEOUT}


#: What a session's keep reason starts with when its checks outlasted the timeout, so a
#: caller can count the sessions that were never decided (:func:`finished`).
TIMED_OUT = "checks timed out"


def _reasons_each(
    sessions: Sequence[LiveSession],
    ctx: ReapContext,
    checks: Sequence[Callable[[LiveSession, ReapContext], str | None]],
    *,
    workers: int = PLAN_WORKERS,
    timeout: float | None = PLAN_TIMEOUT_S,
    git_timeout: float = GIT_TIMEOUT,
    progress: Callable[[int, int], None] | None = None,
) -> list[list[str]]:
    """:func:`_reasons` for each session, ``workers`` at a time, in the order of ``sessions``.

    The ``timeout`` of a session runs from the moment a worker starts on it, so one queued
    behind slow ones is not charged for the wait. A session past it is kept
    (``"checks timed out ..."``), never closed (a check that cannot answer keeps), and a
    replacement worker takes its place so the queue goes on; the stuck one is a daemon
    thread, abandoned: it ends with its own ``git``/``gh`` timeouts and never holds the
    process's exit. ``progress(done, total)`` is called as each session's result is taken,
    in order. ``workers=1`` with no ``timeout`` is the sequential walk, in this thread; with a
    ``timeout`` it is one worker, so a single session (``close <one id>``) is bounded too
    (#400): a walk in this thread could not be cut short.
    """
    import queue
    import threading

    total = len(sessions)
    if timeout is None and (workers <= 1 or total <= 1):
        out = []
        limit = _GIT_LIMIT.set(git_timeout)
        try:
            for n, s in enumerate(sessions, 1):
                out.append(_reasons(s, ctx, checks))
                if progress:
                    progress(n, total)
        finally:
            _GIT_LIMIT.reset(limit)
        return out
    jobs: queue.Queue = queue.Queue()
    for i in range(total):
        jobs.put(i)
    results: list[list[str] | None] = [None] * total
    began: list[float | None] = [None] * total
    stages: list[list[str]] = [[""] for _ in range(total)]
    finished = [threading.Event() for _ in range(total)]
    settle = threading.Lock()  # one answer per session: the check's, or the timeout's

    def work() -> None:
        while True:
            try:
                i = jobs.get_nowait()
            except queue.Empty:
                return
            began[i] = time.monotonic()
            token, limit = _STAGE.set(stages[i]), _GIT_LIMIT.set(git_timeout)
            try:
                found = _reasons(sessions[i], ctx, checks)
            except BaseException as exc:  # noqa: BLE001 -- unable to tell keeps it
                found = [f"checks could not tell: {exc}"]
            finally:
                _STAGE.reset(token)
                _GIT_LIMIT.reset(limit)
            with settle:
                if not finished[i].is_set():  # a timed-out one's late answer is dropped
                    results[i] = found
                    finished[i].set()

    def start() -> None:
        threading.Thread(target=work, daemon=True, name="crowsnest-plan").start()

    for _ in range(min(workers, total)):
        start()
    out = []
    for i in range(total):
        while not finished[i].wait(0.02):
            since = began[i]
            if (
                timeout is not None
                and since is not None
                and time.monotonic() - since > timeout
            ):
                with settle:
                    if finished[i].is_set():
                        break
                    stage = stages[i][0]
                    where = f", at {stage}" if stage else ""
                    results[i] = [f"{TIMED_OUT} after {timeout:g}s{where}: kept"]
                    finished[i].set()
                start()  # the stuck worker is lost to the queue; replace it
        out.append(results[i] or [])
        if progress:
            progress(i + 1, total)
    return out


def _pairs(sessions: Iterable[LiveSession]) -> frozenset[tuple[str, str]]:
    return frozenset((s.label, s.session_id) for s in sessions)


def _live_pairs(
    sessions: Sequence[LiveSession], *, config: str | Path | None
) -> tuple[frozenset[tuple[str, str]], str]:
    """The ``(label, id)`` of ``sessions`` and of every live session in this machine's
    local homes, so a parent is kept for a child in another account's home too (#529);
    and why the other homes could not be read (``""`` when they were)."""
    try:
        found = _local_sessions(home=None, config=config, is_alive=claude_alive)
    except Exception as exc:  # noqa: BLE001 -- on doubt every parent is kept
        return _pairs(sessions), f"{type(exc).__name__}"
    return _pairs([*sessions, *found]), ""


def _live_parents(
    edges: Iterable[Any], live: Collection[tuple[str, str]]
) -> frozenset[str]:
    """The names and ids of the parents of a session in ``live`` (``(label, id)``
    pairs): by the child's id as well as its name, so a parent renamed since is still
    its parent, and a name only while some live session still has it."""
    names = {label for label, _ in live} - {""}
    ids = {sid for _, sid in live} - {""}
    out: set[str] = set()
    for e in edges:
        child_id = str(getattr(e, "child_session_id", "") or "")
        if e.child in names or child_id in ids:
            out.add(e.parent)
            out.add(str(getattr(e, "parent_session_id", "") or ""))
    return frozenset(out - {""})


def _settled(
    sessions: Iterable[LiveSession],
    *,
    idle_hours: float,
    now: float,
    verdicts: Mapping[str, Mapping] | None = None,
) -> frozenset[tuple[str, str]]:
    """The ``(label, id)`` of the sessions in ``sessions`` that are resting (``idle``),
    whose transcript shows a turn ``idle_hours`` or more before ``now``, and whose
    verdict is not ``needs_you`` (an owner's answer would send it back to work, and its
    report to its parent): children that keep no parent open. Anything less certain
    still keeps its parent: a child in a home the run did not read, one busy, waiting or
    running a command, active within the window, waiting on the owner, or whose
    transcript shows no turn or cannot be read (:func:`_last_active`'s fallbacks to
    registry and file times are not used here: a missing transcript would read as
    idle since then)."""
    from crowsnest.activity import read_activity

    verdicts = verdicts or {}
    out = set()
    for s in sessions:
        if s.status != "idle":
            continue
        if (verdicts.get(s.session_id) or {}).get("group") == "needs_you":
            continue
        try:
            act = read_activity(
                s.transcript, session_id=s.session_id, cache=_tail_cache()
            )
            turn = max(_epoch(act.last_prompt_at), _epoch(act.last_text_at))
        except Exception:  # noqa: BLE001 -- no turn to date: doubt keeps the parent
            turn = 0.0
        if turn and now - turn >= idle_hours * 3600:
            out.add((s.label, s.session_id))
    return frozenset(out)


def _every_parent(edges: Iterable[Any]) -> frozenset[str]:
    """Every parent an edge names, by name and by id: what is kept on doubt."""
    out: set[str] = set()
    for e in edges:
        out.add(e.parent)
        out.add(str(getattr(e, "parent_session_id", "") or ""))
    return frozenset(out - {""})


def _context(
    *,
    settings: GuardSettings,
    home: str | Path | None,
    config: str | Path | None,
    sessions: Sequence[LiveSession],
    peek: Callable[[LiveSession], str | None] | None = None,
) -> ReapContext:
    """The real context: triage's verdicts, the lineage's parents, this process's caller.

    ``peek`` is the pane reader for the unsent-prompt check (default: this machine's tmux)."""
    from crowsnest import tools
    from crowsnest.lineage import current_session, from_records
    from crowsnest.spawn import _process_argv

    verdicts: dict[str, dict] = {}
    # The verdicts must cover every session `sessions` holds. Triage reads one home unless
    # told to read them all, so a session of the machine's other account had no verdict
    # and every ledger of it read "unclassified" (the reaper kept 106 sessions, #230).
    one = scoped_home(home, config=config)
    found = tools.triage(home=one, all_homes=one is None, config=config, activity=False)
    for group, rows in found["groups"].items():
        for row in rows:
            if row.get("session_id"):
                verdicts[str(row["session_id"])] = {
                    "group": group,
                    "said_at": str(row.get("said_at") or ""),
                    "source": str((row.get("verdict") or {}).get("source") or ""),
                }
    live, live_error = _live_pairs(sessions, config=config)
    edges = list(from_records())
    me = current_session()  # the caller is in its own home, whatever home is scoped
    ledgers = tools._configured_ledgers(None, config=config)
    shell_rows = [
        row
        for rows in found["groups"].values()
        for row in rows
        if row.get("session_id") and row.get("status") == "shell"
    ]
    settled = _settled(
        sessions, idle_hours=settings.idle_hours, now=time.time(), verdicts=verdicts
    )
    return ReapContext(
        settings=settings,
        verdicts=verdicts,
        ledger_verdicts=ledger_only_verdicts(shell_rows, ledger_dir=ledgers),
        ledger_dir=Path(ledgers) if ledgers else None,
        parents=_every_parent(edges)
        if live_error
        else _live_parents(edges, live - settled),
        live=live,
        settled=settled,
        live_error=live_error,
        callers=frozenset({me["session_id"]} - {""}),
        argv_of=_process_argv,
        peek=peek or peek_tmux(),
    )


def ledger_only_verdicts(
    rows: Iterable[Mapping], *, ledger_dir: str | Path | None = None
) -> dict[str, dict]:
    """Each row's verdict from its ledger alone, by session id, in the shape of
    :attr:`ReapContext.verdicts` (#532).

    Triage reads the registry before the ledger, and calls a session running a command
    (``shell``) ``working`` whatever its ledger says: right for a report, and the reason
    ``close --include-shell`` never found such a session done. Here the registry is left
    out and every other reader triage uses runs in its order, so a ledger that says
    nothing is still ``unclassified``, never guessed done.
    """
    from crowsnest import tools, triage

    rows = list(rows)
    if not rows:
        return {}
    readers = tuple(r for r in triage.dflt_verdicts() if r is not triage.from_registry)
    pages = tools._ledgers_for({str(r.get("label") or "") for r in rows}, ledger_dir)
    found = {}
    for row in rows:
        page = pages.get(str(row.get("label") or "")) or {}
        verdict = triage.classify_row(row, ledger=page, verdicts=readers)
        found[str(row["session_id"])] = {
            "group": verdict["group"],
            "said_at": str(verdict.get("said_at") or ""),
            "source": str(verdict.get("source") or ""),
        }
    return found


def _with_peek(ctx: ReapContext, peek: Callable | None) -> ReapContext:
    """``ctx`` reading panes through ``peek`` when one is given (#381), else as it was."""
    from dataclasses import replace

    return ctx if peek is None else replace(ctx, peek=peek)


def peek_tmux() -> Callable[[LiveSession], str | None]:
    """:func:`crowsnest.prompt.dflt_peek`, sharing one listing of the panes per run."""
    from crowsnest.prompt import dflt_peek

    memo: dict = {}
    return lambda session: dflt_peek(session, memo=memo)


def plan(
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    settings: GuardSettings | None = None,
    sessions: Sequence[LiveSession] | None = None,
    ctx: ReapContext | None = None,
    checks: Sequence[Callable[[LiveSession, ReapContext], str | None]] = DFLT_CHECKS,
    is_alive: Callable[[int], bool] | None = None,
    workers: int = PLAN_WORKERS,
    timeout: float | None = PLAN_TIMEOUT_S,
    git_timeout: float = GIT_TIMEOUT,
    again_timeout: float | None = None,
    progress: Callable[[int, int], None] | None = None,
    peek: Callable[[LiveSession], str | None] | None = None,
) -> list[dict]:
    """Every live session, each ``{"session": row, "close": bool, "keep_because": [...]}``.

    ``peek`` (#381) reads a session's pane for the unsent-prompt check: ``(session) -> pane
    text | None``, default this machine's tmux; another host's pane reader goes here. It
    replaces the context's own when both are given.

    ``close`` only when no check found a reason to keep it. ``checks`` is the seam; each is
    ``(session, ctx) -> reason | None``. The sessions are checked ``workers`` at a time,
    and one whose checks outlast ``timeout`` seconds is kept (#228: with ~150 live
    sessions the sequential walk took over twenty minutes); ``git_timeout`` bounds each
    git command they run. ``progress(done, total)`` reports each one finished.

    ``again_timeout`` (off by default) checks the ones that outlasted it once more, with
    that many seconds each: on a loaded machine the long sessions run out of time beside
    each other at every run, and were kept for good. One round of the workers, so it adds
    at most that long; the ones past :data:`PLAN_WORKERS` stay kept.
    """
    settings = guard_settings(path=config) if settings is None else settings
    if sessions is None:
        sessions = _local_sessions(
            home=home, config=config, is_alive=is_alive or claude_alive, only_home=True
        )
    if ctx is None:
        ctx = _context(
            settings=settings, home=home, config=config, sessions=sessions, peek=peek
        )
    ctx = _with_peek(ctx, peek)
    found = _reasons_each(
        sessions,
        ctx,
        checks,
        workers=workers,
        timeout=timeout,
        git_timeout=git_timeout,
        progress=progress,
    )
    late = [i for i, why in enumerate(found) if why and why[0].startswith(TIMED_OUT)]
    late = late[:PLAN_WORKERS] if again_timeout else []
    if late:
        from crowsnest import ownwork

        # What the first try asked of git and GitHub is in ``ctx.memo``; a scan that ran
        # out of time is asked again.
        ownwork.forget_timeouts(ctx.memo)
        second = _reasons_each(
            [sessions[i] for i in late],
            ctx,
            checks,
            workers=len(late),
            timeout=again_timeout,
            git_timeout=NAMED_GIT_TIMEOUT,
        )
        for i, why in zip(late, second):
            found[i] = why
    out = []
    for s, reasons in zip(sessions, found):
        out.append(
            {
                "session": {
                    "name": s.label,
                    "public_name": s.public_label,
                    "pid": s.pid,
                    "session_id": s.session_id,
                    "status": s.status,
                    "cwd": s.cwd,
                    "home": s.home,
                    "idle_hours": round((ctx.now - _last_active(s)) / 3600, 1),
                },
                "close": not reasons,
                "keep_because": reasons,
            }
        )
    return out


def _record(session: LiveSession) -> dict | None:
    """The registry record behind a session, re-read now; ``None`` when it is gone."""
    path = Path(session.transcript).parents[2] / "sessions" / f"{session.pid}.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def sigterm_closer(
    session: LiveSession,
    *,
    is_alive: Callable[[int], bool] = claude_alive,
    reread: Callable[[LiveSession], dict | None] = _record,
    kill: Callable[[int, int], None] = os.kill,
    wait: float = EXIT_WAIT,
    peek: Callable[[LiveSession], str | None] | None = None,
    resting: Collection[str] = RESTING,
) -> str:
    """Close a session the plan chose, after checking it is still that session, at rest.

    ``resting`` is the statuses the re-read accepts: :data:`RESTING`, or
    :data:`RESTING_OR_SHELL` for a person's ``close --include-shell`` (#532).

    Re-reads its registry record: the same session id, still ``idle``, its status
    unchanged since the plan, its pid still a ``claude``, and its prompt box (``peek``, as
    the plan's check reads it) still without unsent text: the plan can take minutes, and
    typing changes no registry status (#408). Then SIGTERM -- a clean exit,
    which removes the registry record and ends a tmux session whose command it is. Never
    SIGKILL: a session that does not exit is reported, not forced.
    """
    rec = reread(session)
    if not rec or rec.get("sessionId") != session.session_id:
        return "kept: its registry record changed"
    if rec.get("status") not in resting:
        return f"kept: it became {rec.get('status')}"
    since = (rec.get("statusUpdatedAt") or rec.get("updatedAt") or 0) / 1000
    if abs(since - session.status_since) > 1:
        return "kept: its status changed since the plan"
    if not is_alive(session.pid) or not same_process(session.pid, rec):
        return "kept: its pid is no longer that claude"
    if peek is not None and (why := _unsent_reason(session, peek)):
        return f"kept: {why}"
    kill(session.pid, signal.SIGTERM)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if not is_alive(session.pid):
            return "closed"
        time.sleep(0.5)
    return f"signalled, but it had not exited after {wait:.0f}s"


#: The ntfy relay a bare topic (what a Keychain entry holds) is sent to.
NTFY_RELAY = "https://ntfy.sh"


def notify_url(value: str, *, secret: Callable[[str], str] | None = None) -> str:
    """The URL a ``notify`` setting names: itself, or, for ``keychain:SERVICE``, the ntfy
    topic held in the macOS Keychain under SERVICE (so no topic sits in a config file),
    as ``https://ntfy.sh/<topic>``; ``""`` when the entry is missing or this is not a Mac.

    ``secret`` is the reader, ``(service) -> str`` (``security find-generic-password``).

    >>> notify_url('https://ntfy.example.com/t'), notify_url('')
    ('https://ntfy.example.com/t', '')
    >>> notify_url('keychain:svc', secret=lambda s: 'abc123' if s == 'svc' else '')
    'https://ntfy.sh/abc123'
    >>> notify_url('keychain:none', secret=lambda s: '')
    ''
    """
    value = (value or "").strip()
    if not value.startswith("keychain:"):
        return value
    read = _keychain_secret if secret is None else secret
    topic = read(value.removeprefix("keychain:").strip()).strip()
    if not topic:
        return ""
    return topic if "://" in topic else f"{NTFY_RELAY}/{topic}"


def _keychain_secret(service: str) -> str:
    """A generic password from the macOS Keychain, or ``""`` (absent, or not a Mac)."""
    import shutil
    import subprocess

    if not service or not shutil.which("security"):
        return ""
    try:
        done = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-w"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


#: Set to ``1`` to let :func:`notify` send while a test runs: a test that fakes the
#: transport (``urllib.request.urlopen``) says so, and nothing else may send (#327).
NOTIFY_ALLOW_UNDER_TEST = "CROWSNEST_NOTIFY_ALLOW_UNDER_TEST"


def under_test() -> bool:
    """Whether a test is running (``PYTEST_CURRENT_TEST``), so no real push may go out.

    >>> under_test() in (True, False)
    True
    """
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) and (
        os.environ.get(NOTIFY_ALLOW_UNDER_TEST) != "1"
    )


#: ntfy's priority names, as ``notify`` takes them, to a ``notices`` urgency.
URGENCY_OF = {
    "": "normal",
    "default": "normal",
    "3": "normal",
    "min": "min",
    "1": "min",
    "low": "low",
    "2": "low",
    "high": "high",
    "4": "high",
    "max": "urgent",
    "urgent": "urgent",
    "5": "urgent",
}


def ntfy_channel(url: str, *, opener=None):
    """The ``notices`` ntfy channel for an ntfy topic URL (``<server>/<topic>``).

    The topic is passed as it is (a literal, never a secret reference), and the channel
    is private: crowsnest's own rule, that a push only says something waits, is the
    privacy gate (#335). ``opener`` is the HTTP seam :class:`notices.testing.FakeHttp`
    stands in for.

    >>> c = ntfy_channel('https://ntfy.example.com/t0pic')
    >>> c.settings['server'], c.settings['topic']
    ('https://ntfy.example.com', 't0pic')
    """
    from notices.channels.ntfy import NtfyChannel

    if not plain_ntfy_url(url):
        raise ValueError(f"not a plain ntfy topic URL: {url!r}")
    server, _, topic = url.rstrip("/").rpartition("/")
    return NtfyChannel(
        "crowsnest", server=server, topic=topic, exposure="private", opener=opener
    )


#: An ntfy topic name, as the server accepts it.
NTFY_TOPIC = re.compile(r"[-_A-Za-z0-9]{1,64}")


def plain_ntfy_url(url: str) -> bool:
    """Whether ``url`` is ``<scheme>://<host>/<topic>`` and nothing else, the one form the
    ``notices`` channel represents (#335). A query (``?auth=``), a server under a sub-path
    or a topic ntfy would refuse is not: those go out as before (:func:`_post_ntfy`).

    >>> plain_ntfy_url('https://ntfy.sh/t0pic'), plain_ntfy_url('https://ntfy.sh/t?auth=x')
    (True, False)
    >>> plain_ntfy_url('https://host/ntfy/t'), plain_ntfy_url('https://ntfy.sh/env:HOME')
    (False, False)
    """
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(url.rstrip("/"))
    except ValueError:
        return False
    topic = parts.path.removeprefix("/")
    return (
        parts.scheme in ("https", "http")
        and bool(parts.netloc)
        and not parts.query
        and not parts.fragment
        and bool(NTFY_TOPIC.fullmatch(topic))
    )


def _has_notices() -> bool:
    """Whether ``notices`` imports here: an install from before #335 lacks it, and then
    every push goes out the old way rather than not at all."""
    try:
        import notices  # noqa: F401
    except ImportError:
        return False
    return True


def _post_ntfy(url, title, body, *, timeout, click, priority, actions) -> None:
    """The push as crowsnest sent it before #335: ``body`` POSTed to the URL as it is,
    with ntfy's headers. Kept for the URLs :func:`plain_ntfy_url` turns away."""
    import urllib.request

    if not title.isascii():  # a header carries ASCII; ntfy reads RFC 2047's encoding
        title = f"=?UTF-8?B?{base64.b64encode(title.encode()).decode()}?="
    headers = {
        "Title": title,
        **({"Click": click} if click else {}),
        **({"Priority": priority} if priority else {}),
        **({"Actions": actions} if actions else {}),
    }
    req = urllib.request.Request(  # the person's own configured URL
        url, data=body.encode(), headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout):
        pass


def push_actions(header: str) -> tuple:
    """``notices`` actions for ntfy's ``Actions`` header (``view, Label, https://...``,
    several split by ``;``); a part that is not a ``view`` with an http(s) URL is dropped.

    >>> [(a.kind, a.label, a.url) for a in push_actions('view, Open, https://x/y, clear=true')]
    [('view', 'Open', 'https://x/y')]
    >>> push_actions('http, Do, https://x') + push_actions('')
    ()
    """
    from notices import Action

    actions = []
    for part in filter(None, (p.strip() for p in (header or "").split(";"))):
        fields = [f.strip() for f in part.split(",")]
        if (
            len(fields) >= 3
            and fields[0] == "view"
            and fields[2].startswith(("https://", "http://"))
        ):
            actions.append(Action("view", label=fields[1], url=fields[2]))
    return tuple(actions)


def notify(
    url: str,
    title: str,
    body: str,
    *,
    timeout: float = 10.0,
    click: str = "",
    priority: str = "",
    actions: str = "",
    channel_of: Callable[[str], object] | None = None,
) -> bool:
    """Push ``body`` to the person's ntfy topic URL through a ``notices`` channel (#335);
    ``False`` (never an exception) when it fails.

    ``click`` is the link a tap on the notification opens; ``priority`` an ntfy priority
    name (``high`` breaks through a quiet topic and, on iOS, is time-sensitive; unset is
    the server's default); ``actions`` ntfy's ``Actions`` header (buttons, e.g. ``view,
    Open approval, https://..., clear=true``), read by :func:`push_actions`. Each push is
    a notice of its own (a fresh id: ntfy replaces a message sent again under one id).
    ``channel_of(url)`` makes the channel (default :func:`ntfy_channel`); a test passes a
    :class:`notices.channels.recording.RecordingChannel`. A URL the channel cannot
    represent (a query, a sub-path: :func:`plain_ntfy_url`) is POSTed as before, with
    ``timeout``; the channel applies its own bound.

    Under pytest, the default channel never sends, unless the test sets
    ``CROWSNEST_NOTIFY_ALLOW_UNDER_TEST=1`` along with a faked transport.
    """
    if not url or (channel_of is None and under_test()):  # never a real push (#327)
        return False
    import uuid

    try:
        if channel_of is None and not (plain_ntfy_url(url) and _has_notices()):
            _post_ntfy(
                url, title, body,
                timeout=timeout, click=click, priority=priority, actions=actions,
            )  # fmt: skip
            return True
        from notices import Notice

        notice = Notice(
            id=f"crowsnest-{uuid.uuid4().hex}",
            title=title,
            description=body,
            urgency=URGENCY_OF.get(str(priority).strip().lower(), "normal"),
            url=click or None,
            actions=push_actions(actions),
            reveal=True,
        )
        (channel_of or ntfy_channel)(url).send(notice)
        return True
    except Exception:  # noqa: BLE001 -- a notification never fails the run
        return False


def resume_line(session: LiveSession, *, settings: tuple[str, str] | None = None) -> str:
    """The shell line that brings a closed session back, in its own account and on its own model.

    ``claude --resume`` looks only in the account home it runs under, and a terminal may
    export any ``CLAUDE_CONFIG_DIR``, so the home is always stated (the session's
    transcript lives under it): left out, the line answers "no conversation found" in a
    terminal opened with another account. The model and effort it last ran on (read from
    its transcript, :func:`crowsnest.spawn.original_record`; ``settings`` gives them
    directly) are stated too, as ``--model`` and ``--effort``: left out, a pasted line
    would start on the account's default.

    >>> s = LiveSession(pid=1, session_id='abc', name='w', cwd='/r/my repo',
    ...     kind='interactive', status='idle', waiting_for='', status_since=0.0,
    ...     started_at=0.0, remote_control=True, version='2',
    ...     transcript='/h/.claude-iq/projects/p/abc.jsonl')
    >>> resume_line(s)
    "cd '/r/my repo' && CLAUDE_CONFIG_DIR=/h/.claude-iq claude --remote-control -n w --resume abc"
    """
    import shlex

    parents = Path(session.transcript).parents
    env = (
        f"CLAUDE_CONFIG_DIR={shlex.quote(parents[2].as_posix())} "
        if session.transcript and len(parents) > 2
        else ""
    )
    if settings is None:
        from crowsnest.spawn import original_record

        was = original_record(
            session.session_id,
            cwd=session.cwd,
            home=parents[2] if session.transcript and len(parents) > 2 else None,
        )
        settings = (was["model"], was["effort"])
    model, effort = settings
    flags = "".join(
        f" {flag} {shlex.quote(value)}"
        for flag, value in (("--model", model), ("--effort", effort))
        if value
    )
    return (
        f"cd {shlex.quote(session.cwd)} && {env}claude --remote-control "
        f"-n {shlex.quote(session.label)}{flags} --resume {session.session_id}"
    )


def public_line(session: LiveSession, line: str) -> str:
    """``session``'s resume ``line`` for a push: without its ``-n`` when the name may be a
    title made from the conversation (#768). The pasted line then leaves the name to Claude
    Code: any other ``-n`` would rename the session for good, ledger and all.

    >>> s = LiveSession(1, 'abcdef0123', 'Rotate the bank key', '/w/demo', '', '', '',
    ...                 0, 0, False, '', '')
    >>> public_line(s, "claude --remote-control -n 'Rotate the bank key' --resume abcdef0123")
    'claude --remote-control --resume abcdef0123'
    """
    import shlex

    if not session.name or session.name == session.public_label:
        return line
    # after the flag it follows: a folder of the line may hold the same words
    flag = "--remote-control"
    return line.replace(f"{flag} -n {shlex.quote(session.label)}", flag, 1)


def parent_since(
    ctx: ReapContext,
    sessions: Sequence[LiveSession],
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    edges: Callable[[], Iterable[Any]] | None = None,
) -> Callable[[LiveSession], str]:
    """``(session) -> reason to keep it``: it has become the parent of a live session since
    the plan that ``ctx`` and ``sessions`` were read for (#796), when a child is started
    or revived while a slow checkout is being read. ``""``: it has not, or the plan knew.

    Read again for each session: the spawn records (``edges``, default
    :func:`crowsnest.lineage.from_records`) and, only when one names it as a parent, this
    machine's live sessions, those of ``home`` too. A child the plan found settled (:attr:`ReapContext.settled`)
    and that has not moved since keeps no parent here either. Homes that cannot be read
    keep the session."""
    from crowsnest.lineage import from_records

    read = edges or from_records
    before = {s.session_id: (s.status, s.status_since) for s in sessions}

    def why(session: LiveSession) -> str:
        me = {session.label, session.session_id} - {""}
        if me & ctx.parents:
            return ""  # the plan knew, and its checks had their say
        mine = [
            e
            for e in read()
            if me & {e.parent, str(getattr(e, "parent_session_id", "") or "")}
        ]
        if not mine:
            return ""
        try:
            now = _local_sessions(home=home, config=config, is_alive=claude_alive)
        except Exception as exc:  # noqa: BLE001 -- doubt keeps, as in the plan
            return f"whether it has a live child could not be read ({type(exc).__name__})"
        live = {
            (s.label, s.session_id)
            for s in now
            if (s.label, s.session_id) not in ctx.settled
            or before.get(s.session_id) != (s.status, s.status_since)
        }
        if me & _live_parents(mine, live):
            return "it became the parent of a live session since the plan"
        return ""

    return why


def _close_each(
    sessions: Sequence[LiveSession],
    *,
    settings: GuardSettings,
    closer: Callable[[LiveSession], str] | None,
    log_path: str | Path | None,
    by: str,
    why: str = "",
    extra: Mapping[str, str] | None = None,
    recent_store: MutableMapping[str, dict] | None = None,
    peek: Callable[[LiveSession], str | None] | None = None,
    still: Callable[[LiveSession], str] | None = None,
) -> list[dict]:
    """Close each session, log its resume line, and push the closes to ``[guard] notify``.

    The one loop that ends sessions, for :func:`reap` and :func:`close` alike: every close
    goes through ``closer`` (:func:`sigterm_closer`, which re-reads the record first) and
    appends ``{at, name, session_id, cwd, home, resume, result, by}`` to
    ``data_dir()/guard/reaped.jsonl``, plus ``by_session`` when a session ran it
    (``{name, session_id, pid}``, read by :func:`managers`) and ``why`` when given (what started the run:
    ``nightly``, ``memory``; or ``verified: <reason>``, the person's word for a
    :func:`close` that skipped a check) and the ``extra`` fields (``verified_by``).

    ``still`` (:func:`parent_since`) is asked just before each close, whatever the
    ``closer``: a reason keeps the session, since a plan can take minutes (#796).

    A log that cannot be written (a full disk) closes nothing: the resume line would be
    lost. One that fails after a close is ``log_error`` on that entry, which is still
    pushed and returned, and no more are closed.

    With ``[guard] recent_days`` above 0, once every close is logged and pushed, each
    session closed is recorded in the recent-sessions store (:mod:`crowsnest.recent`,
    ``recent_store``, default its files) and the store is pruned once: a record that
    cannot be written is noted on the returned entry (``recent``), never on the log, and
    never stops a close (#514).
    """
    if closer is None:
        closer = functools.partial(sigterm_closer, peek=peek or peek_tmux())
    log = Path(log_path) if log_path else data_dir() / "guard" / "reaped.jsonl"
    closed: list[dict] = []
    who = _acting_session()
    unlogged = _unwritable(log) if sessions else ""
    for s in sessions:
        try:
            if unlogged:
                result = f"not closed: the log of closes cannot be written ({unlogged})"
            else:
                why_not = still(s) if still else ""
                result = f"kept: {why_not}" if why_not else closer(s)
        except Exception as exc:  # noqa: BLE001 -- one failure never stops the others
            result = f"not closed: {type(exc).__name__}: {exc}"
        entry = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "name": s.label,
            "session_id": s.session_id,
            "cwd": s.cwd,
            "home": _root_of(s),
            "resume": resume_line(s),
            "result": result,
            "by": by,
            **({"by_session": who} if who else {}),
            **({"why": why} if why else {}),
            **dict(extra or {}),
        }
        closed.append(entry)
        if unlogged:
            continue
        try:
            with log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError as exc:
            unlogged = str(exc)
            entry["log_error"] = unlogged  # its resume line is in the push and here
    done = [c for c in closed if c["result"] == "closed"]
    if done:
        notify(
            notify_url(settings.notify),
            f"crowsnest {by} closed {len(done)} session(s)",
            "\n".join(
                f"{s.public_label}: {public_line(s, c['resume'])}"
                for s, c in zip(sessions, closed)
                if c["result"] == "closed"
            ),
        )
    if done and settings.recent_days:
        _record_recent(sessions, closed, days=settings.recent_days, store=recent_store)
    return closed


def _unwritable(log: Path) -> str:
    """Why nothing can be added to ``log`` (a full disk, a folder that is not ours);
    ``""`` when it can. A file beside it is tried, never the log itself."""
    probe = log.with_name(f".{log.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileNotFoundError), log.open("r+b"):
            pass  # there, and ours to write
        try:
            probe.write_bytes(b" " * 4096)
        finally:
            probe.unlink(missing_ok=True)
    except OSError as exc:
        return str(exc)
    return ""


def _acting_session() -> dict[str, Any]:
    """The session running this, ``{name, session_id, pid}``; ``{}`` from a shell or a
    timer."""
    from crowsnest.lineage import current_session

    try:
        me = current_session()
    except Exception:  # noqa: BLE001 -- who closed is a note: it never stops a close
        return {}
    sid = str(me.get("session_id") or "")
    if not sid:
        return {}
    return {"name": str(me.get("name") or ""), "session_id": sid, "pid": me.get("pid")}


#: What makes a live session another home's manager (:func:`managers`): how recent its
#: starts and closes are, and how many there are. One start is any session's work.
MANAGER_HOURS = 2.0
MANAGER_ACTS = 3


def managers(
    homes: Mapping[str, Sequence[LiveSession]],
    *,
    me: str = "",
    covers: Collection[str] | None = None,
    starts: Iterable[Any] | None = None,
    closes: Iterable[Mapping[str, Any]] | None = None,
    now: float | None = None,
    hours: float = MANAGER_HOURS,
    acts: int = MANAGER_ACTS,
) -> list[dict]:
    """The live sessions that have just been acting on a home's sessions (#613): each
    started, revived or closed at least ``acts`` different sessions of that home in the
    last ``hours``. One account's sweep once closed the sessions another account's
    session had restored minutes before (#181), and nothing said it was there.

    ``homes`` is each home's folder and its live sessions, ``covers`` the folders the
    caller is about to act on (default: all of them), and ``me`` the calling session's
    id: what a session of its own home does there is no news to it. ``starts`` are lineage
    edges (default: the recorded ones), told by the home the started session is in;
    ``closes`` the reaper's log entries (default: :func:`reaped`), told by their
    ``home``. A session that ran ``/clear`` since has another id and the same process,
    so an id no longer live is looked up by its pid. Each row is ``{name, session_id, home, of, started, closed, since}``: the
    session, the home it lives in, the home ``of`` whose sessions it acts on, how many;
    the busiest first. It reports; it stops nothing.
    """
    from crowsnest.lineage import from_records

    now = time.time() if now is None else now
    since = now - hours * 3600
    starts = from_records() if starts is None else starts
    closes = reaped(hours=hours, now=now)["closed"] if closes is None else closes
    at_home = {
        s.session_id: (root, s)
        for root, found in homes.items()
        for s in found
        if s.session_id
    }
    names = {root: found[0].home for root, found in homes.items() if found}
    mine = at_home[me][0] if me in at_home else None
    by_pid = {s.pid: s.session_id for _, s in at_home.values()}
    did: dict[tuple[str, str], dict[str, dict[str, float]]] = {}

    def note(who, pid, what: str, target: str, root: str | None, at: Any) -> None:
        when = _epoch(str(at or ""))
        who = str(who or "")
        if who and who not in at_home:
            who = by_pid.get(pid, who)
        if (
            who in at_home
            and who != me
            and root is not None
            and not (at_home[who][0] == root == mine)
            and (covers is None or root in covers)
            and since <= when <= now
        ):
            of = did.setdefault((who, root), {"started": {}, "closed": {}})
            of[what][target] = min(when, of[what].get(target, when))

    for edge in starts:
        child = str(edge.child_session_id or "")
        root = at_home[child][0] if child in at_home else None
        who, pid = edge.parent_session_id, edge.parent_pid
        note(who, pid, "started", child, root, edge.at)
    for entry in closes:
        who = entry.get("by_session")
        if isinstance(who, Mapping) and entry.get("session_id") and entry.get("home"):
            sid, root = str(entry["session_id"]), str(entry["home"])
            by, pid = who.get("session_id"), who.get("pid")
            note(by, pid, "closed", sid, root, entry.get("at"))
    rows = [
        {
            "name": at_home[who][1].label,
            "session_id": who,
            "home": at_home[who][1].home,
            "of": names.get(root) or root,
            "started": len(done["started"]),
            "closed": len(done["closed"]),
            "since": time.strftime(
                "%Y-%m-%dT%H:%M:%SZ",
                time.gmtime(min([*done["started"].values(), *done["closed"].values()])),
            ),
        }
        for (who, root), done in did.items()
        if len({*done["started"], *done["closed"]}) >= acts
    ]
    return sorted(rows, key=lambda r: -(r["started"] + r["closed"]))


def managers_elsewhere(
    home: str | Path | None, *, config: str | Path | None = None
) -> list[dict]:
    """:func:`managers` for a verb covering ``home`` (``None``: every local home), as
    :func:`sweep_home` gave it; ``[]`` when it cannot be read (a note never stops the
    verb)."""
    try:
        names = _home_names(config)
        covers = _local_roots(home=home, config=config, only_home=True)
        roots = [*covers, *_local_roots(home=None, config=config)]
        homes = {
            str(root): live_sessions(
                home=root,
                is_alive=claude_alive,
                home_name=names.get(root) or str(root),
            )
            for root in dict.fromkeys(roots)
        }
        return managers(
            homes,
            me=_acting_session().get("session_id", ""),
            covers={str(root) for root in covers},
        )
    except Exception:  # noqa: BLE001
        return []


def _root_of(session: LiveSession) -> str:
    """The folder of the home a session lives in, from its transcript's path; ``""``
    when that cannot be told (a note never costs a close its log line)."""
    from crowsnest.vanished import home_of

    try:
        root = home_of({"transcript": session.transcript})
        return str(Path(root).resolve()) if root else ""
    except (OSError, ValueError, TypeError, RuntimeError):
        return ""


def _record_recent(
    sessions: Sequence[LiveSession],
    closed: list[dict],
    *,
    days: int,
    store: MutableMapping[str, dict] | None,
) -> None:
    """Record each session ``closed`` says was closed, then prune once (#514). Runs after
    the log and the push, so a slow or failing store costs no resume line; a failure is
    noted on the entry and never raised."""
    try:
        from crowsnest import recent

        store = recent.dflt_store() if store is None else store
    except Exception as exc:  # noqa: BLE001 -- a record never stops a close
        for entry in closed:
            if entry["result"] == "closed":
                entry["recent"] = f"not recorded: {type(exc).__name__}: {exc}"
        return
    for s, entry in zip(sessions, closed):
        if entry["result"] != "closed":
            continue
        try:
            recent.remember(s, entry, store=store)
        except Exception as exc:  # noqa: BLE001
            entry["recent"] = f"not recorded: {type(exc).__name__}: {exc}"
    try:
        recent.prune(store, days=days)
    except Exception:  # noqa: BLE001, S110 -- the next run prunes again
        pass


def reaped(
    *,
    hours: float = 24.0,
    now: float | None = None,
    log_path: str | Path | None = None,
) -> dict:
    """What the reaper and named closes did in the last ``hours``: the entries of
    ``reaped.jsonl``, split into ``closed`` and ``not_closed`` (a closer that refused or
    failed), newest last. A line that does not parse is skipped; no log is no closes."""
    now = time.time() if now is None else now
    log = Path(log_path) if log_path else data_dir() / "guard" / "reaped.jsonl"
    since = now - hours * 3600
    closed: list[dict] = []
    not_closed: list[dict] = []
    try:
        lines = log.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or _epoch(str(entry.get("at") or "")) < since:
            continue
        (closed if entry.get("result") == "closed" else not_closed).append(entry)
    return {
        "since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since)),
        "closed": closed,
        "not_closed": not_closed,
    }


def reap(
    *,
    apply: bool = False,
    home: str | Path | None = None,
    config: str | Path | None = None,
    settings: GuardSettings | None = None,
    sessions: Sequence[LiveSession] | None = None,
    ctx: ReapContext | None = None,
    checks: Sequence[Callable[[LiveSession, ReapContext], str | None]] = DFLT_CHECKS,
    closer: Callable[[LiveSession], str] | None = None,
    log_path: str | Path | None = None,
    why: str = "",
    recent_store: MutableMapping[str, dict] | None = None,
    peek: Callable[[LiveSession], str | None] | None = None,
    again_timeout: float | None = None,
) -> dict:
    """The plan, and -- only with ``apply=True`` -- the closes, at most ``max_closes``.

    ``peek`` is the pane reader of :func:`plan`, and the default closer's re-read uses it
    too (#381).

    ``why`` names what started the run (a timer's ``nightly``, mem-guard's ``memory``);
    it is recorded with each close.

    ``again_timeout`` is :func:`plan`'s: ``crowsnest reap`` passes
    :data:`NAMED_TIMEOUT_S`, but not in a run that memory running short started
    (nothing closes before the second try is done), and the guard's tick, which has
    alerts to send, does not.

    ``closer`` is the seam that ends a session (:func:`sigterm_closer` by default). Every
    close appends ``{name, session_id, cwd, resume, result}`` to
    ``data_dir()/guard/reaped.jsonl`` and is pushed to ``[guard] notify``.
    """
    settings = guard_settings(path=config) if settings is None else settings
    if sessions is None:
        sessions = _local_sessions(
            home=home, config=config, is_alive=claude_alive, only_home=True
        )
    if ctx is None:  # made here, not in `plan`: the closes are held against it too
        ctx = _context(
            settings=settings, home=home, config=config, sessions=sessions, peek=peek
        )
    rows = plan(
        sessions=sessions,
        settings=settings,
        ctx=ctx,
        checks=checks,
        home=home,
        config=config,
        peek=peek,
        again_timeout=again_timeout,
    )
    by_pid = {s.pid: s for s in sessions}
    closes = [r for r in rows if r["close"]]
    closed: list[dict] = []
    if apply:
        closed = _close_each(
            [by_pid[r["session"]["pid"]] for r in closes[: settings.max_closes]],
            settings=settings,
            closer=closer,
            log_path=log_path,
            by="reap",
            why=why,
            recent_store=recent_store,
            peek=peek,
            still=parent_since(ctx, sessions, home=home, config=config),
        )
    return {
        "applied": apply,
        "would_close": [r["session"]["name"] for r in closes],
        "closed": closed,
        "plan": rows,
    }


# --------------------------------------------------------------------------------------
# Closing by name, and the selector that proposes the names (#193)

#: The checks on a session a person closes by name. Naming it stands in for two of the
#: reaper's checks -- how long it has been idle, and whether its ledger says it is done
#: (most ledgers say nothing) -- and for nothing else: a protected session, one at work,
#: the parent of a live session, or one with unlanded work is still kept.
NAMED_CHECKS: tuple[Callable[[LiveSession, ReapContext], str | None], ...] = tuple(
    c for c in DFLT_CHECKS if c not in (check_idle_for, check_ledger_done)
)

#: The checks a close its operator verified still runs (#644): the named checks less the
#: unlanded one, so a protected session, the caller, a parent of a live session, one at
#: work and one with text in its prompt box are still kept. The person has read the
#: ledger and the PRs; what the checks doubt, they vouch for, on the record.
VERIFIED_CHECKS: tuple[Callable[[LiveSession, ReapContext], str | None], ...] = tuple(
    c for c in NAMED_CHECKS if c is not check_nothing_unlanded
)

#: The longest reason ``close --verified`` takes: one line in ``reaped.jsonl``.
VERIFIED_MAX = 300


def _verifier() -> str:
    """Who gave the word for a verified close: the session running it (its id), or
    ``shell`` for a person at a prompt; logged beside the reason (#644)."""
    from crowsnest.lineage import current_session

    try:
        return current_session().get("session_id") or "shell"
    except Exception:  # noqa: BLE001 -- the log still says it was verified
        return "unknown"


def verified_reason(text: str) -> str:
    """The reason for a verified close, on one line, or ``ValueError``.

    >>> verified_reason('  read the ledger;\\n  PR 12 merged ')
    'read the ledger; PR 12 merged'
    >>> verified_reason(' ')
    Traceback (most recent call last):
    ...
    ValueError: --verified needs the reason you checked, e.g. --verified 'PR 12 merged, ledger says done'
    """
    said = " ".join(str(text).split())
    if not said:
        raise ValueError(
            "--verified needs the reason you checked, "
            "e.g. --verified 'PR 12 merged, ledger says done'"
        )
    if len(said) > VERIFIED_MAX:
        raise ValueError(f"--verified takes at most {VERIFIED_MAX} characters")
    return said


#: The selector's checks: the reaper's, less the ledger gate. :func:`finished` reads the
#: ledger itself, to sort what passes into *finished* and *for review*. Both tuples are
#: the reaper's by exclusion, so a check added there reaches them too.
SELECT_CHECKS: tuple[Callable[[LiveSession, ReapContext], str | None], ...] = tuple(
    c for c in DFLT_CHECKS if c is not check_ledger_done
)


def _claims(ctx: ReapContext) -> Mapping[str, Mapping]:
    if ctx.claims is None:
        from crowsnest.claims import dflt_store

        ctx.claims = dflt_store()
    return ctx.claims


#: How far a claim's recorded time may sit from the shell call that made it.
CLAIM_SLACK_S = 120.0

#: What a main-thread record that is not a person's typed prompt carries when it brings
#: the session new input: another session's message, a subagent's or a teammate's
#: report, a background job's notice. Matched on the record's text.
_INPUT_MARKS = (
    "<cross-session-message",
    "<agent-message",
    "<teammate-message",
    "<task-notification",
)

#: The command a claim is made with, as it shows in the session's own shell call.
_CLAIM_CALL = "crowsnest archivable"


def _record_text(record: Mapping) -> str:
    return json.dumps(
        [record.get("message"), record.get("attachment"), record.get("content")],
        default=str,
    )


def _tool_uses(record: Mapping) -> list[dict]:
    content = (record.get("message") or {}).get("content")
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]


def _only_tool_results(record: Mapping) -> bool:
    content = (record.get("message") or {}).get("content")
    return (
        isinstance(content, list)
        and bool(content)
        and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
    )


def _brings_input(record: Mapping) -> bool:
    """Whether a main-thread record hands the session something to act on."""
    kind = record.get("type")
    if kind == "attachment":
        return (record.get("attachment") or {}).get("type") == "queued_command"
    if kind != "user" or _only_tool_results(record):
        return False
    if record.get("isMeta"):
        text = _record_text(record)
        return any(mark in text for mark in _INPUT_MARKS)
    return True


def _launches_background(block: Mapping) -> bool:
    inputs = block.get("input") or {}
    return bool(inputs.get("run_in_background")) or block.get("name") == "Monitor"


def _since_claim(
    transcript: str | Path, *, said: float, asked: float, began: float | None = None
) -> str | None:
    """Why the session's own transcript takes its claim back, or ``None``.

    Three readings of record *metadata* (types, timestamps, a shell call's command):
    the claim must have been made by this session's main thread, a ``crowsnest
    archivable`` shell call near its time (a subagent or a child process shares the
    session id, not its transcript); nothing may have brought the session input since
    (a prompt, a queued one, another session's message, a background job's notice);
    and every background job it started since its last prompt must have reported, and
    none it started at any time since ``began`` (its process's start) may still be armed
    (:func:`crowsnest.activity.armed_tasks`: a watch's events are no report of another
    job, and a subagent is sent to the background without a flag).

    Another session's message withdraws the claim even when the session only acknowledged
    it (#710). That is on purpose: from these records, a message that asked for nothing
    looks like one that did, like the person's own words queued in the same turn, or like
    one the session answered with a question of its own; and each of those closed by
    mistake is lost work, while a claim withdrawn for nothing costs one more ``crowsnest
    archivable``.
    """
    from crowsnest.activity import armed_tasks, tail_records

    def reaches(records: list[dict]) -> bool:
        return any(0 < _epoch(str(r.get("timestamp") or "")) < asked for r in records)

    records, _ = tail_records(transcript, enough=reaches)
    made = launched = reported = 0
    for record in records:
        if record.get("isSidechain") or record.get("isCompactSummary"):
            # The summary the harness writes when it compacts restates what the session
            # knew (#721): no input, and a job's notice it quotes is no report.
            continue
        at = _epoch(str(record.get("timestamp") or ""))
        for block in _tool_uses(record):
            command = str((block.get("input") or {}).get("command") or "")
            if _CLAIM_CALL in command and abs(at - said) <= CLAIM_SLACK_S:
                made += 1
            if at >= asked and _launches_background(block):
                launched += 1
        if at > said + 1 and _brings_input(record):
            return "it was given input after it said it can be archived"
        if (
            at >= asked
            and _brings_input(record)
            and "<task-notification" in _record_text(record)
        ):
            # The record that hands the notice over: its copy in the queue is the same
            # one, and a tool's output or a reply may only quote the tag.
            reported += 1
    if not made:
        return "its claim was not made by its own turn (`crowsnest archivable`)"
    if launched > reported:
        return "a background job it started may still be running"
    if armed_tasks(transcript, since=began):
        return "a background job or watch it started is still on (stop it, or let it end)"
    return None


def check_claimed(session: LiveSession, ctx: ReapContext) -> str | None:
    """Keep unless this session itself said it can be archived, and still says so (#303).

    The claim (:mod:`crowsnest.claims`) is keyed by session id, so a new session that
    takes a finished one's name inherits nothing. It is withdrawn when the session is
    given input after it (:func:`_since_claim`), when its ledger -- the one named after
    its current label -- no longer reads what it claimed, or when a background job it
    started has not reported. A last prompt out of view keeps it. So does an ask: a
    session that said it is done and still asks its owner something, in its ledger or in
    its last message, waits for the answer.
    """
    from crowsnest.activity import read_activity
    from crowsnest.ledger import ledger_path, read_ledger
    from crowsnest.triage import ledger_asks

    claim = _claims(ctx).get(session.session_id)
    if not claim:
        return "it has not said it can be archived (`crowsnest archivable`)"
    ledger = Path(str(claim.get("ledger") or ""))
    if not ledger.is_absolute() or ledger != ledger_path(
        session.label, ledger_dir=ledger.parent
    ):
        return "its claim names a ledger that is not its current one"
    page = read_ledger(session.label, ledger_dir=ledger.parent)
    state = page["fields"]["state"]
    if state.strip() != str(claim.get("state") or "").strip():
        return "its ledger's state has changed since it said it can be archived"
    said = _epoch(str(claim.get("at") or ""))
    asked = _epoch(
        read_activity(
            session.transcript, session_id=session.session_id, cache=_tail_cache()
        ).last_prompt_at
    )
    if not asked:
        return "its last prompt is out of view, so its claim may predate it"
    if not said or said < asked:
        return "it was prompted after it said it can be archived"
    if asked_for := ledger_asks(page):
        return f"its ledger asks the owner: {asked_for}"
    if asks := _last_message_asks(session):
        return asks
    store = ctx.derived
    if store is None:
        return _since_claim(
            session.transcript, said=said, asked=asked, began=session.started_at
        )
    # A reading of the transcript alone: kept while the file and the two times are the same.
    key = _derived_key("claim", session)
    began = session.started_at
    stamp = [_files_stamp([Path(session.transcript)]), said, asked, began]
    with contextlib.suppress(KeyError, TypeError, ValueError, OSError):
        kept = store[key]
        if stamp[0] is not None and kept["stamp"] == stamp:
            return kept["why"]
    why = _since_claim(session.transcript, said=said, asked=asked, began=began)
    if stamp[0] is not None:
        with contextlib.suppress(Exception):  # a cache never fails its reader
            store[key] = {"stamp": stamp, "why": why}
    return why


def check_quiet(session: LiveSession, ctx: ReapContext) -> str | None:
    """Keep a claimer that spoke within ``[guard] archive_quiet_minutes``: a session that
    said it is done and then waits on a background job is idle, and still at work."""
    minutes = (ctx.now - _last_active(session)) / 60
    wanted = ctx.settings.archive_quiet_minutes
    if minutes < wanted:
        return f"active {minutes:.0f}m ago (archivable after {wanted:g}m)"
    return None


#: The checks that verify a session's "can be archived" claim (#303): the named-close
#: checks (naming stands in for the idle age and the ledger, and so does the claim), with
#: the claim itself and a short quiet period added before the expensive unlanded check,
#: which stays last. A check added to the reaper reaches this tuple too.
ARCHIVE_CHECKS: tuple[Callable[[LiveSession, ReapContext], str | None], ...] = (
    *NAMED_CHECKS[:-1],
    check_claimed,
    check_quiet,
    NAMED_CHECKS[-1],
)


def archive_state(
    session: LiveSession,
    ctx: ReapContext,
    *,
    checks: Sequence[Callable[[LiveSession, ReapContext], str | None]] = ARCHIVE_CHECKS,
) -> dict | None:
    """Whether a session that said it can be archived can be; ``None`` when it never said.

    The signal is ``crowsnest archivable "<evidence>"`` run inside the session
    (:mod:`crowsnest.claims`). Saying it is not enough: ``checks``
    (:data:`ARCHIVE_CHECKS`) must find nothing to keep, so a session with unlanded work
    of its own is never archivable, whatever it said. Returns
    ``{"archivable": bool, "why": str}``; ``why`` is what keeps it.
    """
    if session.session_id not in _claims(ctx):
        return None
    return _archive_verdict(_reasons(session, ctx, checks))


def _archive_verdict(reasons: Sequence[str]) -> dict:
    return {"archivable": not reasons, "why": "; ".join(reasons)}


def archive_context(
    *,
    sessions: Sequence[LiveSession],
    settings: GuardSettings | None = None,
    config: str | Path | None = None,
    derived: MutableMapping[str, Any] | None = None,
) -> ReapContext:
    """A context for :func:`archive_state` alone: no triage, which it does not read.

    ``sessions`` should be every session the caller can see, other machines' included,
    so that a parent of a live session anywhere is known as one. ``derived`` is
    :attr:`ReapContext.derived` (#638): the roster passes :func:`derived_store`.
    """
    from crowsnest.lineage import current_session, from_records
    from crowsnest.spawn import _process_argv

    settings = guard_settings(path=config) if settings is None else settings
    live, live_error = _live_pairs(sessions, config=config)
    edges = list(from_records())
    me = current_session()
    settled = _settled(sessions, idle_hours=settings.idle_hours, now=time.time())
    return ReapContext(
        settings=settings,
        parents=_every_parent(edges)
        if live_error
        else _live_parents(edges, live - settled),
        live=live,
        settled=settled,
        live_error=live_error,
        callers=frozenset({me["session_id"]} - {""}),
        argv_of=_process_argv,
        peek=peek_tmux(),
        derived=derived,
    )


#: How many sessions the roster's marks check at a time: fewer than a plan's, since several
#: agents run a roster at once.
MARK_WORKERS = 3


def archivable(
    sessions: Sequence[LiveSession],
    *,
    ctx: ReapContext,
    checks: Sequence[Callable[[LiveSession, ReapContext], str | None]] = ARCHIVE_CHECKS,
) -> dict[str, dict]:
    """:func:`archive_state` of every session in ``sessions`` that made a claim, by id.

    Only claims are verified, so git runs for those few sessions alone, several at a time
    and each for a bounded time, as :func:`plan` checks them (:func:`_reasons_each`): the
    longer one of a named session, since a check cut short leaves nothing for the next run.
    """
    claims = _claims(ctx)
    claimed = [s for s in sessions if s.session_id in claims]
    return {
        s.session_id: _archive_verdict(reasons)
        for s, reasons in zip(
            claimed,
            _reasons_each(
                claimed, ctx, checks, workers=MARK_WORKERS, timeout=NAMED_TIMEOUT_S
            ),
        )
    }


#: How much of a session's last reply :func:`finished` shows for review: its opening
#: (what it did) and its end (where an ask to the person sits).
LAST_WORDS_HEAD = 160
LAST_WORDS_TAIL = 320


def _pick(
    names: Iterable[str], sessions: Sequence[LiveSession]
) -> tuple[list[LiveSession], dict[str, str]]:
    """The sessions ``names`` name exactly (whole name or whole id), and why any was not.

    Exact only, never a prefix or a pid (nor an unnamed session's label, which is its id's
    head): a close is not undone by a second look, and a prefix that matched one session
    at plan time can match another after it exits. A name can also pass to a new session
    once the old one exits, which is why :func:`finished` proposes ids.
    """
    picked: dict[int, LiveSession] = {}
    unknown: dict[str, str] = {}
    for name in names:
        hits = [s for s in sessions if name and name in (s.name, s.session_id)]
        if len(hits) == 1:
            picked.setdefault(hits[0].pid, hits[0])
        elif not hits:
            unknown[name] = "no live session on this machine has this name or id"
        else:
            unknown[name] = f"{len(hits)} live sessions answer to it; name one by its id"
    return list(picked.values()), unknown


def _ledger_group(session_id: str, ctx: ReapContext) -> str:
    return str((ctx.verdicts.get(session_id) or {}).get("group") or "unclassified")


def close(
    names: Iterable[str],
    *,
    apply: bool = True,
    home: str | Path | None = None,
    config: str | Path | None = None,
    settings: GuardSettings | None = None,
    sessions: Sequence[LiveSession] | None = None,
    ctx: ReapContext | None = None,
    checks: Sequence[Callable[[LiveSession, ReapContext], str | None]] | None = None,
    archivable: bool = False,
    closer: Callable[[LiveSession], str] | None = None,
    log_path: str | Path | None = None,
    recent_store: MutableMapping[str, dict] | None = None,
    with_children: bool = False,
    edges: Callable[[], Iterable[Any]] | None = None,
    peek: Callable[[LiveSession], str | None] | None = None,
    include_shell: bool = False,
    verified: str = "",
) -> dict:
    """Close the sessions a person names, through the reaper's own checks and closer.

    ``verified`` (#644, off when empty) is the operator's word that one named session is
    finished, with why: it closes through :data:`VERIFIED_CHECKS`, which skip the
    unlanded check as naming already skips the idle and ledger ones, and logs
    ``why: "verified: <reason>"`` with the resume line. Exactly one name, never with
    ``archivable``, ``with_children`` or ``checks``: an override covers what a person
    read, one session at a time.

    ``include_shell=True`` (#532, off by default) also closes a named session that is
    running a command of its own (``shell``), only when its ledger says it is done
    (:func:`check_resting_or_done_shell`): a finished session left with a long command
    (a watch, a server) otherwise stays open for days. Its command ends with it. Every
    other check still keeps, and the closer's re-read accepts ``shell`` too.

    ``peek`` (#381) is the pane reader for the unsent-prompt check and for the default
    closer's re-read: ``(session) -> pane text | None``, default this machine's tmux.

    ``with_children=True`` (#381, off by default) first closes the named sessions' live
    children, deepest first, each through the same checks and closer, and plans again
    after each layer (a parent is kept while a child lives, so the parent can only close
    once its children did). A child is found by the lineage's ``spawn`` edges (``edges``,
    default :func:`crowsnest.lineage.from_records`) and only by session id (an edge
    that does not name its child's id is skipped, never matched by name, since a new
    session can take a gone child's name), and its parent then stays kept. A child kept by a check stays, with its
    reason in ``plan``; nothing closes past a check. Each child closed is listed in
    ``children`` and in ``closed``.

    ``archivable=True`` closes only those whose "can be archived" claim still holds now
    (:data:`ARCHIVE_CHECKS`, #303): the line :func:`finished` proposes for them, which a
    person may answer after the session was given new work. ``checks`` overrides both.

    The person's naming replaces the idle-age and ledger checks (:data:`NAMED_CHECKS`);
    every other check still keeps, but when few are named, with no other option, it may take
    longer than in a reap (:data:`NAMED_TIMEOUT_S`, :data:`NAMED_GIT_TIMEOUT`, #791), each close is
    :func:`sigterm_closer`'s (re-read, then SIGTERM), and each is logged with its resume
    line like a reap's. Not capped by ``max_closes``: the person chose how many.
    ``apply=False`` only plans.

    Returns ``{applied, would_close, closed, plan, unknown}``; ``unknown`` maps each name
    that matched no single live session to why. Each plan row also carries ``ledger``,
    the triage group, for the person to see what they are overriding.
    """
    names = list(names)
    if verified:
        verified = verified_reason(verified)
        if len(names) != 1:
            raise ValueError("--verified closes one session: name exactly one")
        if archivable or with_children or include_shell or checks is not None:
            raise ValueError(
                "--verified is for one named session alone: not with --archivable, "
                "--with-children, --include-shell or other checks"
            )
        checks = VERIFIED_CHECKS
    if checks is None:
        checks = ARCHIVE_CHECKS if archivable else NAMED_CHECKS
    # Children were not named by the person: they answer to the reaper's own checks, idle
    # age and ledger included (unless the caller chose the checks), and the shell
    # exception below is for named sessions only: a child running a command keeps it
    # (#547).
    kid_checks = DFLT_CHECKS if checks is NAMED_CHECKS else checks
    kid_closer = closer
    if include_shell:
        checks = tuple(
            check_resting_or_done_shell if c is check_resting else c for c in checks
        )
        if closer is None:
            closer = functools.partial(
                sigterm_closer, peek=peek or peek_tmux(), resting=RESTING_OR_SHELL
            )
    settings = guard_settings(path=config) if settings is None else settings
    if sessions is None:
        sessions = _local_sessions(
            home=home, config=config, is_alive=claude_alive, only_home=True
        )
    picked, unknown = _pick(names, sessions)
    if ctx is None:
        # Built over every live session, not only the named ones: a named session's live
        # child is what makes it a parent.
        ctx = _context(
            settings=settings, home=home, config=config, sessions=sessions, peek=peek
        )
    ctx = _with_peek(ctx, peek)
    if with_children and picked:
        return _close_with_children(
            picked,
            unknown,
            sessions=sessions,
            ctx=ctx,
            checks=checks,
            settings=settings,
            apply=apply,
            closer=closer,
            log_path=log_path,
            recent_store=recent_store,
            edges=edges,
            peek=peek,
            kid_checks=kid_checks,
            kid_closer=kid_closer,
            home=home,
            config=config,
        )
    # Not for archivable ones, which passed the ordinary limits to be listed, nor beside a
    # session running a command, which can make new work after its own check.
    limits = _limits(len(picked), patient=not (archivable or include_shell))
    rows = plan(sessions=picked, settings=settings, ctx=ctx, checks=checks, **limits)
    for row in rows:
        row["ledger"] = _ledger_group(row["session"]["session_id"], ctx)
    by_pid = {s.pid: s for s in picked}
    closes = [r for r in rows if r["close"]]
    if verified and not apply:
        # A dry run shows what the person's word overrides; a real close does not wait
        # for the check it was given to step around (it may be the one that times out).
        limit = _GIT_LIMIT.set(limits["git_timeout"])
        try:
            for row in closes:
                named = by_pid[row["session"]["pid"]]
                row["overrides"] = check_nothing_unlanded(named, ctx) or ""
        except Exception as exc:  # noqa: BLE001 -- a dry run only reports
            why = f"{type(exc).__name__}: {exc}"
            row["overrides"] = f"the unlanded check failed: {why}"
        finally:
            _GIT_LIMIT.reset(limit)
    closed = (
        _close_each(
            [by_pid[r["session"]["pid"]] for r in closes],
            settings=settings,
            closer=closer,
            log_path=log_path,
            by="close",
            why=f"verified: {verified}" if verified else "",
            extra={"verified_by": _verifier()} if verified else None,
            recent_store=recent_store,
            peek=peek,
            still=parent_since(ctx, sessions, home=home, config=config, edges=edges),
        )
        if apply
        else []
    )
    return {
        "applied": apply,
        "would_close": [r["session"]["name"] for r in closes],
        "closed": closed,
        "plan": rows,
        "unknown": unknown,
        **({"verified": verified} if verified else {}),
    }


def _layers(
    picked: Sequence[LiveSession],
    sessions: Sequence[LiveSession],
    edges: Iterable[Any],
) -> list[list[LiveSession]]:
    """The live descendants of ``picked`` by spawn edge, one list per depth, deepest first.

    A name is not an identity: an edge is historic, and a new session can take the name
    of a child long gone. So an edge counts only when it names its child by **session id**
    (``child_session_id``, which the spawn line records) and that session is live here, and
    when it names its parent by id too, only for the session that id belongs to. An edge
    without both ids is skipped, never matched by name. A session is listed once, at its
    deepest depth (a named session that is also a descendant of another is among them).
    """
    live = {s.session_id: s for s in sessions}
    kids: dict[str, list[str]] = {}
    for e in edges:
        child_id = str(getattr(e, "child_session_id", "") or "")
        if child_id in live:
            kids.setdefault(e.parent, []).append(child_id)
    depth: dict[int, int] = {}
    frontier = list(picked)
    level = 0
    while frontier and level < MAX_CHILD_DEPTH:
        level += 1
        nxt: list[LiveSession] = []
        for parent in frontier:
            for child_id in dict.fromkeys(kids.get(parent.label, ())):
                child = live[child_id]
                if child.pid == parent.pid:
                    continue
                if not _edge_parent_ok(edges, parent, child_id):
                    continue
                depth[child.pid] = level  # a later, deeper find replaces an earlier one
                nxt.append(child)
        frontier = nxt
    by_pid = {s.pid: s for s in sessions}
    deepest = max(depth.values(), default=0)
    return [
        [by_pid[pid] for pid, d in depth.items() if d == lvl]
        for lvl in range(deepest, 0, -1)
    ]


def _edge_parent_ok(edges: Iterable[Any], parent: LiveSession, child_id: str) -> bool:
    """Whether some edge to ``child_id`` is from ``parent``, by the parent's id."""
    for e in edges:
        if str(getattr(e, "child_session_id", "") or "") != child_id:
            continue
        if e.parent != parent.label:
            continue
        pid = str(getattr(e, "parent_session_id", "") or "")
        if pid and pid == parent.session_id:
            return True
    return False


#: How many generations of children ``close --with-children`` follows.
MAX_CHILD_DEPTH = 5


def _close_with_children(
    picked: list[LiveSession],
    unknown: dict[str, str],
    *,
    sessions: Sequence[LiveSession],
    ctx: ReapContext,
    checks: Sequence[Callable[[LiveSession, ReapContext], str | None]],
    settings: GuardSettings,
    apply: bool,
    closer: Callable[[LiveSession], str] | None,
    log_path: str | Path | None,
    recent_store: MutableMapping[str, dict] | None,
    edges: Callable[[], Iterable[Any]] | None,
    peek: Callable[[LiveSession], str | None] | None = None,
    kid_checks: Sequence[Callable[[LiveSession, ReapContext], str | None]] | None = None,
    kid_closer: Callable[[LiveSession], str] | None = None,
    home: str | Path | None = None,
    config: str | Path | None = None,
) -> dict:
    """:func:`close` with the named sessions' children first (#381), layer by layer.
    Children are planned with ``kid_checks`` and closed with ``kid_closer``: only a named
    session gets the person's overrides (#547)."""
    from dataclasses import replace

    if edges is None:
        from crowsnest.lineage import from_records as edges
    found = list(edges())
    remaining = list(sessions)
    plans: list[dict] = []
    closed: list[dict] = []
    would: list[str] = []
    children: list[str] = []

    shut: set[str] = set()  # ids of the sessions this run closed
    started = ctx.live or _pairs(remaining)

    def run(layer: list[LiveSession], *, child: bool, checks: Sequence, closer) -> None:
        # Recomputed from every session live when the run began (other homes' too),
        # less the ones this run closed, by id: a name another live session still
        # has stays live. Unread homes (``live_error``): every parent stays.
        now = ctx
        if not ctx.live_error:
            live = {
                (label, sid)
                for label, sid in started
                if sid not in shut and (label, sid) not in ctx.settled
            }
            now = replace(
                ctx,
                parents=(ctx.parents - _every_parent(found)) | _live_parents(found, live),
            )
        rows = plan(sessions=layer, settings=settings, ctx=now, checks=checks)
        for row in rows:
            row["ledger"] = _ledger_group(row["session"]["session_id"], now)
            row["child"] = child
        by_pid = {s.pid: s for s in layer}
        go = [by_pid[r["session"]["pid"]] for r in rows if r["close"]]
        plans.extend(rows)
        would.extend(s.label for s in go)
        if child:
            children.extend(s.label for s in go)
        gone = {s.pid for s in go}
        if apply and go:
            done = _close_each(
                go,
                settings=settings,
                closer=closer,
                log_path=log_path,
                by="close",
                recent_store=recent_store,
                peek=peek,
                still=parent_since(now, sessions, home=home, config=config, edges=edges),
            )
            closed.extend(done)
            gone = {s.pid for s, c in zip(go, done) if c["result"] == "closed"}
        shut.update(s.session_id for s in remaining if s.pid in gone)
        remaining[:] = [s for s in remaining if s.pid not in gone]

    layers = _layers(picked, sessions, found)
    below = {s.pid for layer in layers for s in layer}
    if kid_checks is None:
        kid_checks = DFLT_CHECKS if checks is NAMED_CHECKS else checks
    named = {s.pid for s in picked}
    for layer in layers:
        # a session the person named keeps its overrides even below another named one
        kids = [s for s in layer if s.pid not in named]
        if kids:
            run(kids, child=True, checks=kid_checks, closer=kid_closer)
        mine = [s for s in layer if s.pid in named]
        if mine:
            run(mine, child=False, checks=checks, closer=closer)
    run(
        [s for s in picked if s.pid not in below],
        child=False,
        checks=checks,
        closer=closer,
    )
    return {
        "applied": apply,
        "would_close": would,
        "closed": closed,
        "plan": plans,
        "unknown": unknown,
        "children": children,
    }


def last_words(session: LiveSession) -> str:
    """The opening and the end of the session's last reply, on one line; ``""`` if none."""
    from crowsnest.activity import read_activity

    try:
        text = read_activity(
            session.transcript, session_id=session.session_id
        ).last_assistant_text
    except (OSError, ValueError):
        return ""
    text = " ".join(text.split())
    if len(text) <= LAST_WORDS_HEAD + LAST_WORDS_TAIL:
        return text
    return f"{text[:LAST_WORDS_HEAD]} … {text[-LAST_WORDS_TAIL:]}"


def finished(
    *,
    idle_hours: float | None = None,
    home: str | Path | None = None,
    config: str | Path | None = None,
    settings: GuardSettings | None = None,
    sessions: Sequence[LiveSession] | None = None,
    ctx: ReapContext | None = None,
    checks: Sequence[Callable[[LiveSession, ReapContext], str | None]] = SELECT_CHECKS,
    claimed_checks: Sequence[
        Callable[[LiveSession, ReapContext], str | None]
    ] = ARCHIVE_CHECKS,
    words: Callable[[LiveSession], str] = last_words,
    workers: int = PLAN_WORKERS,
    timeout: float | None = PLAN_TIMEOUT_S,
    progress: Callable[[int, int], None] | None = None,
    peek: Callable[[LiveSession], str | None] | None = None,
    derived: MutableMapping[str, Any] | None = None,
    closeout: Callable[[LiveSession], Mapping] | None = None,
) -> dict:
    """Propose what to close: the sessions that pass every check but the ledger's, sorted.

    ``peek`` (#381) is the pane reader for the unsent-prompt check (default this machine's
    tmux); another host's pane reader goes here.

    The sessions are checked ``workers`` at a time, one whose checks outlast ``timeout``
    seconds is kept, and ``progress(done, total)`` reports each finished (#228).

    ``derived`` (:func:`derived_store`, #808) reuses what unchanged transcripts and
    checkouts gave a moment ago, as the roster's marks do: this proposes, and ``close``
    checks each session again, afresh. ``None`` reads afresh here too, which a caller
    that closes on this answer needs.

    ``closeout`` (:func:`crowsnest.closeout.looker`; default none) says what a listed
    session may still have to do. It is asked once the sessions are sorted and its answer
    is only shown, as ``closeout`` in the session's ``plan`` row: no list and no command
    here depends on it.

    Closes nothing. A session that is resting, idle for ``idle_hours`` (default
    ``[guard] idle_hours``), not protected and with nothing unlanded is

    * **finished** when its ledger says done, with an all-clear newer than its last
      prompt (checked even when ``[guard] require_done`` is off);
    * **for review** when its ledger says nothing (``unclassified``) or its all-clear is
      stale. Its last words come with it, for a person to read and decide: triage never
      guesses, so a quiet ledger is never taken for a finished one;
    * **kept** when its ledger says anything else (it needs the person, or is working),
      or its last message asks the person something (listed under ``asking``, to be
      answered, and never proposed for closing).

    **Archivable** (#303) are the sessions that said they can be archived
    (``crowsnest archivable``, :mod:`crowsnest.claims`) and that ``claimed_checks``
    (:data:`ARCHIVE_CHECKS`) let through, however recently they stopped: the claim
    stands in for the idle age. They are listed longest idle first, and no archivable
    session is also listed for review.

    ``archivable``, ``finished``, ``review`` and ``asking`` are session ids. ``command`` is the
    ``crowsnest close`` line for the finished ones that are not archivable; ``archive_command`` is the ``crowsnest
    close --archivable`` line for the archivable ones, which re-verifies each claim when
    it runs, since the answer can come after the session was given new work. Both name
    sessions by id, what a lookout proposes and the person answers yes to: by then a name
    may belong to a new session that :func:`close` would close without the idle and
    ledger checks. Every ``plan`` row carries ``archivable`` and ``name``.
    """
    import math
    import shlex
    from dataclasses import replace

    settings = guard_settings(path=config) if settings is None else settings
    if idle_hours is not None:
        hours = float(idle_hours)
        if not math.isfinite(hours) or hours < 0:
            raise ValueError(f"idle hours must be a number of hours, not {idle_hours!r}")
        settings = replace(settings, idle_hours=hours)
    if sessions is None:
        sessions = _local_sessions(
            home=home, config=config, is_alive=claude_alive, only_home=True
        )
    if ctx is None:
        ctx = _context(
            settings=settings, home=home, config=config, sessions=sessions, peek=peek
        )
    ctx = _with_peek(ctx, peek)
    if derived is not None:
        ctx = replace(ctx, derived=derived)
    if idle_hours is not None:  # a context handed in must agree with the hours asked for
        ctx = replace(ctx, settings=replace(ctx.settings, idle_hours=settings.idle_hours))
    by_pid = {s.pid: s for s in sessions}
    rows = plan(
        sessions=sessions,
        settings=settings,
        ctx=ctx,
        checks=checks,
        workers=workers,
        timeout=timeout,
        progress=progress,
    )
    done, review, asking, archived = [], [], [], []
    for row in rows:
        s = by_pid[row["session"]["pid"]]
        group = row["ledger"] = _ledger_group(s.session_id, ctx)
        row["archivable"] = _archivable_row(
            s, row["keep_because"], ctx, checks, claimed_checks
        )
        if row["archivable"]:
            archived.append(row)
        if not row["close"]:
            continue
        row["close"] = False
        if group not in ("safe_to_close", "unclassified"):
            row["keep_because"] = [f"its ledger says {group}"]
            continue
        try:
            asks = _last_message_asks(s)
        except Exception as exc:  # noqa: BLE001 -- doubt keeps it
            asks = f"its last message could not be read: {exc}"
        if asks:  # not for review either: an old review session is proposed for closing
            row["keep_because"] = [asks]
            asking.append(row)
            continue
        try:
            stale = _not_done(s, ctx) if group == "safe_to_close" else None
        except Exception as exc:  # noqa: BLE001 -- doubt sends it to review, never to close
            stale = f"ledger_done could not tell: {exc}"
        if group == "safe_to_close" and stale is None:
            row["close"] = True
            done.append(row)
            continue
        row["keep_because"] = [stale or "its ledger says nothing (unclassified)"]
        if row["archivable"]:
            continue
        row["last_words"] = words(s)
        review.append(row)
    archived.sort(key=lambda r: -r["session"]["idle_hours"])
    ids = [r["session"]["session_id"] for r in done if not r["archivable"]]
    archive_ids = [r["session"]["session_id"] for r in archived]
    scope = close_scope(home)
    if closeout is not None:
        for row in {r["session"]["pid"]: r for r in (*archived, *done, *review)}.values():
            try:
                row["closeout"] = dict(closeout(by_pid[row["session"]["pid"]]))
            except Exception as exc:  # noqa: BLE001 -- shown only: it never fails the list
                said = f"{type(exc).__name__}: {exc}"
                row["closeout"] = {"steps": [], "unknown": [], "error": said}
    return {
        "idle_hours": ctx.settings.idle_hours,
        "archivable": archive_ids,
        "finished": [r["session"]["session_id"] for r in done],
        "review": [r["session"]["session_id"] for r in review],
        "asking": [r["session"]["session_id"] for r in asking],
        "command": (
            f"crowsnest close {scope} -- " + " ".join(map(shlex.quote, ids))
            if ids
            else ""
        ),
        "archive_command": (
            f"crowsnest close {scope} --archivable -- "
            + " ".join(map(shlex.quote, archive_ids))
            if archive_ids
            else ""
        ),
        "plan": rows,
        # Sessions whose checks timed out, kept and never decided: a caller must not read
        # "nothing to close" as "all checked" (#228).
        "not_checked": [
            r["session"]["session_id"]
            for r in rows
            if any(why.startswith(TIMED_OUT) for why in r["keep_because"])
        ],
    }


def _archivable_row(
    session: LiveSession,
    kept: Sequence[str],
    ctx: ReapContext,
    checks: Sequence[Callable[[LiveSession, ReapContext], str | None]],
    claimed: Sequence[Callable[[LiveSession, ReapContext], str | None]],
) -> bool:
    """Whether :func:`finished` lists a session as archivable, asking no check twice.

    Only a claimer whose plan row kept it for nothing, or for its idle age alone, is
    asked: a row the unlanded check kept is never re-asked, since a second answer would
    let doubt keep it once and close it the next time. A row that passed every check of
    ``checks`` is asked only the claimed checks that are not among them.
    """
    if session.session_id not in _claims(ctx):
        return False
    if not kept:
        rest = tuple(c for c in claimed if c not in checks)
    elif list(kept) == [check_idle_for(session, ctx)]:
        rest = tuple(claimed)
    else:
        return False
    state = archive_state(session, ctx, checks=rest)
    return bool(state and state["archivable"])


# --------------------------------------------------------------------------------------
# OOM tiers


def tier_of(session: LiveSession, settings: GuardSettings) -> int:
    """The ``oom_score_adj`` a session's processes get, by what it is doing."""
    if session.name and session.name in settings.protect:
        return settings.oom["protected"]
    if session.status in RESTING:
        return settings.oom["idle"]
    if session.status == "waiting":
        return settings.oom["waiting"]
    return settings.oom["busy"]


#: How far before ``claude`` in the kernel's order what a memory-limited session started
#: goes (#731). At the limit the kernel adds this to a process's share of the limit in
#: thousandths, so ``claude`` at a third of it still outlasts a small child.
LIMITED_CHILD_STEP = 350


def _child_tier(tier: int, settings: GuardSettings) -> int:
    """The ``oom_score_adj`` of what a memory-limited session started: above the
    session's own, below an outside memory hog's, and never a reserved value.

    >>> [_child_tier(t, GuardSettings()) for t in (300, 350, 800, 950)]
    [650, 701, 899, 1000]
    """
    from crowsnest.config import RESERVED_OOM_VALUES

    outside = settings.oom.get("outside", 0)
    top = outside - 1 if outside > tier else 1000
    value = min(tier + LIMITED_CHILD_STEP, top)
    step = 1 if value < top else -1
    while value in RESERVED_OOM_VALUES:
        value += step
    return max(tier, value)


def _proc_text(path: Path) -> str:
    """A ``/proc`` file as text. A process may be named anything, and the kernel cuts the
    name at 15 bytes, inside a letter when it falls so: a byte that is not UTF-8 is
    replaced, never an error (one such process would stop the whole tick)."""
    return path.read_text(encoding="utf-8", errors="replace")


def _children(proc: Path) -> dict[int, list[int]]:
    kids: dict[int, list[int]] = {}
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = _proc_text(entry / "stat")
        except OSError:
            continue
        # The command name is in parentheses and may hold spaces; ppid follows it.
        fields_ = stat.rsplit(")", 1)[-1].split()
        if len(fields_) > 1 and fields_[1].isdigit():
            kids.setdefault(int(fields_[1]), []).append(int(entry.name))
    return kids


def oom_pass(
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    settings: GuardSettings | None = None,
    sessions: Sequence[LiveSession] | None = None,
    proc: Path | None = None,
    cgroups: str | Path = "/sys/fs/cgroup",
) -> dict:
    """Write each registered session's tier into its process and every descendant.

    A descendant that is itself a registered session keeps its own tier. What a session
    under a memory limit started goes before the session itself (:func:`_child_tier`,
    #731), since the limit's own victim is chosen among them; one started between two
    ticks holds its parent's value until the next. Only registered
    sessions are touched: an unregistered ``claude -p`` is left to whatever else manages
    it. The one exception is a session's ``tmux`` server holding a *negative* value --
    inherited when the lookout's tree started it, and passed to every pane opened after
    -- which is reset to ``0``. A process that exits mid-pass is skipped. A no-op without
    ``/proc``. Returns ``{"set": {pid: value}, "errors": [...]}``.
    """
    from crowsnest.memlimit import usage

    proc = PROC if proc is None else proc
    if not proc.is_dir():
        return {"set": {}, "errors": [], "skipped": "no /proc"}
    settings = guard_settings(path=config) if settings is None else settings
    if sessions is None:
        sessions = _local_sessions(
            home=home, config=config, is_alive=lambda p: claude_alive(p, proc=proc)
        )
    kids = _children(proc)
    registered = {s.pid for s in sessions}
    written: dict[int, int] = {}
    errors: list[str] = []
    parent = {kid: pid for pid, many in kids.items() for kid in many}

    def put(pid: int, value: int, *, only_if_below: int | None = None) -> None:
        target = proc / str(pid) / "oom_score_adj"
        try:
            now = int(target.read_text().strip() or 0)
            if only_if_below is not None and now >= only_if_below:
                return
            if now != value:
                target.write_text(str(value))
            written[pid] = value
        except FileNotFoundError:
            pass  # exited since the listing
        except (OSError, ValueError) as exc:
            errors.append(f"{pid}: {exc}")

    for s in sessions:
        value = tier_of(s, settings)
        limited = usage(proc=proc / str(s.pid) / "cgroup", root=cgroups)
        below = _child_tier(value, settings) if limited else value
        todo = [s.pid]
        while todo:
            pid = todo.pop()
            put(pid, value if pid == s.pid else below)
            todo += [k for k in kids.get(pid, ()) if k not in registered]
        server = parent.get(s.pid)
        try:
            is_tmux = server and _proc_text(proc / str(server) / "comm").startswith(
                "tmux"
            )
        except OSError:
            is_tmux = False
        if is_tmux:
            put(server, 0, only_if_below=0)
    return {"set": written, "errors": errors}


def bias_outside(
    outside: Iterable[Mapping],
    *,
    gb: float,
    value: int,
    short: bool = True,
    journal: Path | None = None,
    proc: Path | None = None,
    uid: int | None = None,
) -> dict:
    """Move an outside memory hog ahead of the sessions in the OOM order while memory is
    short, and put it back after (#646). Linux only (``/proc``).

    While ``short`` and ``gb`` > 0, each pid of ``outside`` (the reading's largest
    processes in no Claude tree, :func:`crowsnest.resources.outside_claude`: candidates
    only, since the reading may be minutes old) is checked again in ``/proc`` and gets
    ``oom_score_adj`` ``value`` (``[guard.oom] outside``, above every session's tier) only
    when it is still at least ``gb`` gigabytes resident, runs as ``uid`` (default: the
    guard's own), sits in a login's cgroup (under ``/user.slice/``, never a system
    service nor a ``systemd --user`` service; a scope under ``user@``, where tmux puts
    its panes, is a login's), is not pid 1, holds no
    negative bias (someone protected it on purpose), and has no Claude process below it
    (an IDE, a terminal or a tmux server hosting sessions would take them down with it).
    A bias is only ever raised.

    Before a write, the value it found is kept in ``journal`` (one file per process,
    ``<pid>-<start time>``, put in place whole and never over another: a second tick
    never records ``value`` as the old one), and each short tick journals the
    descendants that inherited the bias too, so they are put back after the hog is
    killed. One call at a time holds the journal (``flock``). A journalled process that
    now hosts a Claude session gets its old value back at once. Whenever memory is not
    short (and on every call with ``gb`` 0), each journalled process still the same one
    (start time) and still at the value journalled gets its old value back, and so do
    its descendants at that value; one gone, or whose bias someone changed, is
    forgotten; one that cannot be written stays journalled for the next tick. Returns
    ``{"set": {pid: value}, "restored": {pid: value}, "skipped": {pid: why}, "errors":
    [...]}``.
    """
    out: dict = {"set": {}, "restored": {}, "skipped": {}, "errors": []}
    try:
        import fcntl
    except ImportError:  # no /proc and no flock here (Windows): nothing to bias
        return out

    proc = PROC if proc is None else proc
    journal = data_dir() / "guard" / "biased" if journal is None else journal
    uid = os.getuid() if uid is None else uid
    if not proc.is_dir():
        return out
    try:
        journal.mkdir(parents=True, exist_ok=True)
        lock = open(journal / ".lock", "a")  # noqa: SIM115 -- held for the whole call
    except OSError as exc:
        out["errors"].append(f"journal: {exc}")
        return out
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            out["errors"].append("journal: another tick holds it")
            return out
        if not short or gb <= 0:
            _sweep_journal(journal, proc=proc)
            _restore_biases(journal, value=value, proc=proc, out=out)
            return out
        _sweep_journal(journal, proc=proc)
        hosts = _hosts_of_claude(proc)
        _restore_biases(journal, value=value, proc=proc, out=out, only=hosts)
        _journal_inherited(journal, value=value, proc=proc, out=out)
        _drop_covered(journal, value=value, proc=proc)
        for row in outside:
            pid = row.get("pid")
            if not _is_pid(pid) or pid <= 1:
                continue
            try:
                start = _start_of(proc, pid)
                why = _not_a_hog(proc, pid, gb=gb, uid=uid, hosts=hosts)
                if why is None:
                    now = _adj(proc, pid)
                    why = (
                        f"protected ({now})"
                        if now < 0
                        else f"already {now}"
                        if now >= value
                        else None
                    )
                if why:
                    if why != "small":
                        out["skipped"][pid] = why
                    continue
                name = f"{pid}-{start}"
                entry = {"was": now, "value": value, "sid": _session_of(proc, pid)}
                entry["uid"] = uid
                entry["boot"] = _boot_of(proc)
                known = (journal / name).exists()
                entry["others"] = _others_for(
                    journal, proc, sid=entry["sid"], uid=uid, value=value
                )
                if not known:  # journalled before the write: a crash loses nothing
                    _keep(journal, name, entry)
                if _start_of(proc, pid) != start:
                    continue  # the pid went to another process meanwhile
                (proc / str(pid) / "oom_score_adj").write_text(str(value))
                if known:  # a tier raised since: its new value, once it is written
                    try:
                        _keep(journal, name, entry)
                    except OSError:  # not journalled: undo, so the old entry holds
                        (proc / str(pid) / "oom_score_adj").write_text(str(now))
                        raise
                out["set"][pid] = value
            except FileNotFoundError:
                pass  # exited since the reading
            except (OSError, ValueError, IndexError) as exc:
                out["errors"].append(f"{pid}: {exc}")
    return out


def _adj(proc: Path, pid: int) -> int:
    return int((proc / str(pid) / "oom_score_adj").read_text().strip() or 0)


def _boot_of(proc: Path) -> str:
    """This boot's id, ``""`` where it cannot be read."""
    try:
        return (proc / "sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


#: How old a temporary journal file is before it is a crash's leftover, not a write.
JOURNAL_TMP_S = 24 * 3600


def _sweep_journal(journal: Path, *, proc: Path) -> None:
    """Drop what no process of this boot can own (#691): entries of an earlier boot (the
    process they name ended with it, and its pid and start time may be another's now),
    and temporary files a crash left more than :data:`JOURNAL_TMP_S` ago. An entry that
    does not say its boot, or cannot be read, stays."""
    boot = _boot_of(proc)
    for file in list(journal.iterdir()) if journal.is_dir() else ():
        with contextlib.suppress(OSError, ValueError, AttributeError):
            if file.name.startswith(".") and file.name.endswith(".tmp"):
                if time.time() - file.stat().st_mtime > JOURNAL_TMP_S:
                    file.unlink()
            elif file.name[:1].isdigit():
                was = json.loads(file.read_text(encoding="utf-8")).get("boot")
                if boot and was and was != boot:
                    file.unlink()


def _unwritten(file: Path) -> bool:
    """Is a journal entry missing, or damaged so that a restore cannot use it? One that
    cannot be read just now raises: it may be sound, and is never written over."""
    try:
        entry = json.loads(file.read_text(encoding="utf-8"))
        int(entry["was"]), int(entry["value"])
    except FileNotFoundError:
        return True
    except (ValueError, KeyError, TypeError):
        return True
    return False


def _others_of(file: Path) -> frozenset[str]:
    """The ``<pid>-<start>`` of an entry's ``others``; none when it does not say."""
    try:
        return frozenset(json.loads(file.read_text(encoding="utf-8")).get("others") or ())
    except (OSError, ValueError, TypeError, AttributeError):
        return frozenset()


def _keep(journal: Path, name: str, entry: Mapping, *, damaged_was: int = 0) -> None:
    """:func:`_keep_entry`, whose "no such file" is the journal's, never the process's:
    callers read ``FileNotFoundError`` as "it exited" and would say nothing (#691)."""
    try:
        _keep_entry(journal, name, entry, damaged_was=damaged_was)
    except FileNotFoundError as exc:
        raise OSError(f"journal: {exc.strerror}: {exc.filename}") from exc


def _keep_entry(
    journal: Path, name: str, entry: Mapping, *, damaged_was: int = 0
) -> None:
    """Put ``entry`` in the journal as ``name``, whole. One there already keeps the old
    value it found first (``was``) and takes the rest of ``entry``: a tier raised since
    is the value to look for when putting it back."""
    tmp = journal / f".{name}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        tmp.write_text(json.dumps(entry), encoding="utf-8")
        try:
            os.link(tmp, journal / name)
            return
        except FileExistsError:
            pass
        try:
            kept = json.loads((journal / name).read_text(encoding="utf-8"))
            was = int(kept["was"])
        except (OSError, ValueError, KeyError, TypeError):
            # unreadable: what the caller knows, else an unbiased 0, as a restore would
            kept, was = None, damaged_was
        merged = {**(kept or {}), **entry, "was": was}  # fields it had stay
        if kept == merged:
            return
        tmp.write_text(json.dumps(merged), encoding="utf-8")
        os.replace(tmp, journal / name)
    finally:
        tmp.unlink(missing_ok=True)


def _entries(journal: Path, value: int) -> Iterable[tuple[Path, int, str, int, int]]:
    """Each journal entry as ``(file, pid, start, was, value)``; one that cannot be
    read is ``was`` 0 at ``value`` (the process is put back to an unbiased 0)."""
    try:
        files = sorted(journal.iterdir())
    except OSError:
        return
    for file in files:
        pid, _, start = file.name.partition("-")
        if not (pid.isdigit() and start.isdigit()):
            continue  # the lock, a temporary file, anything not ours
        try:
            entry = json.loads(file.read_text(encoding="utf-8"))
            was, at = int(entry["was"]), int(entry["value"])
        except (OSError, ValueError, KeyError, TypeError):
            was, at = 0, value
        yield file, int(pid), start, was, at


def _session_of(proc: Path, pid: int) -> int:
    """A process's session id (``/proc/<pid>/stat`` field 6)."""
    stat = _proc_text(proc / str(pid) / "stat")
    return int(stat.rsplit(")", 1)[-1].split()[3])


def _processes(proc: Path) -> dict[int, list[tuple[int, str]]]:
    """Every process by its session id, each as ``(pid, start time)``: ``/proc`` read
    once, for a call that asks about many journal entries."""
    found: dict[int, list[tuple[int, str]]] = {}
    for item in proc.iterdir():
        if item.name.isdigit():
            with contextlib.suppress(OSError, ValueError, IndexError):
                fields_ = _proc_text(item / "stat").rsplit(")", 1)[-1].split()
                found.setdefault(int(fields_[3]), []).append(
                    (int(item.name), fields_[19])
                )
    return found


def _at_value(proc: Path, *, sid: int, value: int) -> list[str]:
    """The processes of session ``sid`` that hold ``value`` now, as ``<pid>-<start>``:
    read before a hog is biased, so none of them got it from the hog (#691)."""
    found = []
    for item in proc.iterdir():
        if not item.name.isdigit():
            continue
        pid = int(item.name)
        with contextlib.suppress(OSError, ValueError, IndexError):
            if _adj(proc, pid) == value and _session_of(proc, pid) == sid:
                found.append(f"{pid}-{_start_of(proc, pid)}")
    return sorted(found)


def _others_for(
    journal: Path, proc: Path, *, sid: int, uid: int, value: int
) -> list[str]:
    """Who held ``value`` in session ``sid`` before this guard gave it to anyone there
    (#691): looked up for the first hog of a session, and copied from its entry for the
    next, since by then a process at the value may have it from that hog."""
    for file, *_, at in _entries(journal, value):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            entry = json.loads(file.read_text(encoding="utf-8"))
            if (int(entry["sid"]), int(entry["uid"]), at) == (sid, uid, value):
                return sorted(entry.get("others") or ())
    return _at_value(proc, sid=sid, value=value)


def _orphans_of(
    file: Path,
    *,
    start: str,
    at: int,
    proc: Path,
    processes: Mapping[int, Sequence[tuple[int, str]]],
    own: Collection[tuple[int, str]] = (),
) -> list[int]:
    """The processes a gone hog may have left at its bias (#646's third review): forked
    after the last tick, they were never journalled, and init took them when the kernel
    killed the hog. Those of its session and uid, started after it, still at ``at``,
    not journalled themselves (``own``: another hog keeps its own old value), and not at
    that value before the hog was biased (its entry's ``others``, #691). ``processes`` is
    :func:`_processes`; one that has gone since is told by its start time."""
    try:
        entry = json.loads(file.read_text(encoding="utf-8"))
        sid, uid = int(entry["sid"]), int(entry["uid"])
        others = set(entry.get("others") or ())
    except (OSError, ValueError, KeyError, TypeError):
        return []
    found = []
    for pid, began in processes.get(sid, ()):
        try:
            if (pid, began) in own or f"{pid}-{began}" in others:
                continue
            if int(began) <= int(start) or _adj(proc, pid) != at:
                continue
            status = _proc_text(proc / str(pid) / "status")
            owner = next(
                (ln.split()[1] for ln in status.splitlines() if ln.startswith("Uid:")),
                "",
            )
            if owner == str(uid) and _start_of(proc, pid) == began:
                found.append(pid)
        except (OSError, ValueError, IndexError):
            continue
    return found


def _journal_inherited(journal: Path, *, value: int, proc: Path, out: dict) -> None:
    """Journal each descendant of a journalled process that holds its value: forked
    after the write, it inherited it, and outlives the hog when the kernel kills it."""
    kids = None
    for file, pid, start, was, at in list(_entries(journal, value)):
        try:
            if _start_of(proc, pid) != start:
                continue
            try:  # the hog's session and uid, so its children's leftovers are found too
                parent = json.loads(file.read_text(encoding="utf-8"))
                family_of = {k: int(parent[k]) for k in ("sid", "uid") if k in parent}
                family_of |= {k: parent[k] for k in ("boot", "others") if parent.get(k)}
            except (OSError, ValueError, TypeError, AttributeError):
                family_of = {}
            kids = _children(proc) if kids is None else kids
            todo = list(kids.get(pid, ()))
            others = _others_of(file)
            while todo:
                step = todo.pop()
                with contextlib.suppress(FileNotFoundError, IndexError):
                    name = f"{step}-{_start_of(proc, step)}"
                    if name in others:
                        continue  # someone else put it there, and what it forked since
                    todo += kids.get(step, ())
                    # its own entry knows it best, unless that is damaged: then nobody
                    # would know the value it holds once the tier changes
                    if _adj(proc, step) == at and _unwritten(journal / name):
                        entry = {**family_of, "was": was, "value": at}
                        _keep(journal, name, entry, damaged_was=was)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, IndexError) as exc:
            out["errors"].append(f"{pid}: {exc}")
    # a damaged entry no hog above it could repair (a hog's own): the tier may change
    # before memory comes back, and then only the entry says what the process holds
    for file, pid, start, *_ in list(_entries(journal, value)):
        try:
            if (
                _unwritten(file)
                and _start_of(proc, pid) == start
                and _adj(proc, pid) == value
            ):
                entry = {"was": 0, "value": value, "sid": _session_of(proc, pid)}
                uid = (proc / str(pid)).stat().st_uid
                _keep(journal, file.name, {**entry, "uid": uid, "boot": _boot_of(proc)})
        except FileNotFoundError:
            pass
        except (OSError, ValueError, IndexError) as exc:
            out["errors"].append(f"{pid}: {exc}")


def _drop_covered(journal: Path, *, value: int, proc: Path) -> None:
    """Drop the entry of a process that is gone when another entry answers for what it
    left (:func:`_orphans_of`): one of the same session, user, old value and bias, which
    started before it and whose process still runs. A hog that forks a worker a second
    would else fill the journal for as long as memory stays short. What it left
    that still runs gets an entry of its own first: the other entry may not know it any
    more once the tier changes."""
    rows = []
    for file, pid, start, was, at in _entries(journal, value):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            entry = json.loads(file.read_text(encoding="utf-8"))
            kin = (int(entry["sid"]), int(entry["uid"]), was, at)
            kin = (*kin, tuple(sorted(entry.get("others") or ())))
            try:
                runs = _start_of(proc, pid) == start
            except FileNotFoundError:
                runs = False
            rows.append((file, int(start), kin, runs))
    oldest: dict[tuple, int] = {}
    for _, start, kin, runs in rows:
        if runs:
            oldest[kin] = min(start, oldest.get(kin, start))
    gone = [r for r in rows if not r[3] and r[2] in oldest and oldest[r[2]] < r[1]]
    if not gone:
        return
    processes = _processes(proc)
    own = {(pid, start) for _, pid, start, *_ in _entries(journal, value)}
    for file, start, kin, _ in gone:
        with contextlib.suppress(OSError, ValueError, IndexError):  # tried next tick
            entry = {**json.loads(file.read_text(encoding="utf-8")), "value": kin[3]}
            for pid in _orphans_of(
                file, start=str(start), at=kin[3], proc=proc, processes=processes, own=own
            ):
                began = _start_of(proc, pid)
                _keep(journal, f"{pid}-{began}", entry)
                own.add((pid, began))
            file.unlink()


def _not_a_hog(
    proc: Path, pid: int, *, gb: float, uid: int, hosts: Collection[int]
) -> str | None:
    """Why ``pid`` must not be biased, read from ``/proc`` now; ``None`` when it may."""
    from crowsnest.resources import cgroup_path

    status = (proc / str(pid) / "status").read_text(encoding="utf-8", errors="replace")
    fields_ = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    rss_kb = int((fields_.get("VmRSS") or "0 kB").split()[0])
    if rss_kb < gb * 1024 * 1024:
        return "small"
    if int((fields_.get("Uid") or "-1").split()[0]) != uid:
        return "another user's process"
    path = cgroup_path(pid, proc=proc)
    unit = path.rsplit("/", 1)[-1]
    if "/user.slice/" not in path + "/" or (
        "/user@" in path and (not unit.endswith(".scope") or unit == "init.scope")
    ):
        return "not a login's process"  # a system service, or a systemd --user one
    if pid in hosts:
        return "hosts a Claude session"
    return None


def _hosts_of_claude(proc: Path) -> set[int]:
    """Every process above a Claude process: killing one takes the sessions with it."""
    parent: dict[int, int] = {}
    claude: list[int] = []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = _proc_text(entry / "stat")
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        fields_ = stat.rsplit(")", 1)[-1].split()
        if len(fields_) > 1 and fields_[1].isdigit():
            parent[int(entry.name)] = int(fields_[1])
        if _is_claude([a for a in argv if a]):
            claude.append(int(entry.name))
    hosts: set[int] = set()
    for pid in claude:
        step = parent.get(pid)
        while step and step not in hosts:
            hosts.add(step)
            step = parent.get(step)
    return hosts


def _journalled_families(
    journal: Path, *, value: int, proc: Path, kids: Mapping[int, Sequence[int]]
) -> set[tuple[int, str]]:
    """``(pid, start)`` of each journalled process and of every process below a live
    one: each is put back with its own entry's old value, not as another's leftover."""
    own, todo = set(), []
    for _, pid, start, *_ in _entries(journal, value):
        own.add((pid, start))
        with contextlib.suppress(OSError, IndexError):
            if _start_of(proc, pid) == start:
                todo += kids.get(pid, ())
    while todo:
        step = todo.pop()
        with contextlib.suppress(OSError, IndexError):
            entry = (step, _start_of(proc, step))
            if entry not in own:
                own.add(entry)
                todo += kids.get(step, ())
    return own


def _restore_biases(
    journal: Path,
    *,
    value: int,
    proc: Path,
    out: dict,
    only: Collection[int] | None = None,
) -> None:
    """Give each journalled process (of ``only``, when given) its old bias back, with
    its descendants at the value journalled (:func:`bias_outside`) and what it left at
    that value (:func:`_orphans_of`), whether it is alive or gone: once its entry is
    dropped, nobody knows that such a process is ours to put back (#691)."""
    entries = [e for e in _entries(journal, value) if only is None or e[1] in only]
    if not entries:
        return
    # read once for the whole call: a long shortage leaves many entries
    kids, processes = _children(proc), _processes(proc)
    own = _journalled_families(journal, value=value, proc=proc, kids=kids)
    for file, pid, start, was, at in entries:
        try:
            try:
                here = _start_of(proc, pid) == start
            except FileNotFoundError:
                here = False
            if here:
                family, todo, others = [], [pid], _others_of(file)
                while todo:
                    step = todo.pop()
                    with contextlib.suppress(OSError, IndexError):
                        if step != pid and f"{step}-{_start_of(proc, step)}" in others:
                            continue  # not the hog's to put back (#691)
                    family.append(step)
                    todo += kids.get(step, ())
            elif only is not None:
                continue  # a gone hog's leftovers wait for memory to come back
            else:  # gone (killed, as meant)
                family = []
            family += _orphans_of(
                file, start=start, at=at, proc=proc, processes=processes, own=own
            )
            for step in family:
                with contextlib.suppress(FileNotFoundError):
                    if _adj(proc, step) == at:
                        (proc / str(step) / "oom_score_adj").write_text(str(was))
                        out["restored"][step] = was
        except (OSError, ValueError, IndexError) as exc:
            out["errors"].append(f"{pid}: {exc}")
            continue  # kept for the next tick
        file.unlink(missing_ok=True)


def _start_of(proc: Path, pid: int) -> str:
    """A process's start time in clock ticks (``/proc/<pid>/stat`` field 22), which tells
    it from a later process given the same pid."""
    stat = _proc_text(proc / str(pid) / "stat")
    return stat.rsplit(")", 1)[-1].split()[19]


def _is_pid(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _bias(
    settings: GuardSettings, *, journal: Path | None = None
) -> Callable[..., Mapping] | None:
    """The resource check's ``bias`` (#646): :func:`bias_outside` over the reading's
    ``outside`` processes; ``None`` (nothing run, the tick as it was) when
    ``[guard] bias_outside_gb`` is 0 and nothing is journalled to put back."""
    journal = data_dir() / "guard" / "biased" if journal is None else journal
    if not settings.bias_outside_gb and not any(_entries(journal, 0)):
        return None

    def bias(reading: Mapping, *, short: bool) -> Mapping:
        outside = reading.get("outside")
        done = bias_outside(
            outside if isinstance(outside, list) else (),
            gb=settings.bias_outside_gb,
            value=settings.oom["outside"],
            short=short,
            journal=journal,
        )
        if settings.bias_outside_gb and not PROC.is_dir():
            # set where it can do nothing: said, not silent (#691)
            done["unsupported"] = (
                "[guard] bias_outside_gb needs /proc: it does nothing here"
            )
        return done

    return bias


def _pressure(
    settings: GuardSettings,
    *,
    home: str | Path | None,
    config: str | Path | None,
    reaped: Mapping | None = None,
) -> dict:
    """The tick's memory-pressure check (:mod:`crowsnest.pressure`). Its sessions are the
    ones this tick's reaper planned to close and did not (``reaped``), else, with the
    reaper off, :func:`finished`'s; the push goes to ``[guard] notify``, if set."""
    from crowsnest import pressure

    url = notify_url(settings.notify)

    def push(title: str, body: str) -> bool:
        return notify(url, title, body)

    def found() -> dict:
        if reaped is None:  # the reaper is off: ask the selector itself
            return finished(home=home, config=config, settings=settings)
        return from_reap(reaped)

    return pressure.check(
        below_percent=settings.pressure_below_percent,
        every_hours=settings.pressure_every_hours,
        finished=found,
        notify=push if url else None,
        state_path=data_dir() / "guard" / "pressure.json",
    )


#: Where the resource check keeps its state, and where its page is written.
RESOURCES_STATE = "resources.json"
RESOURCES_PAGE = "report.html"


def host_label() -> str:
    """This machine's short name, for a push title and the page."""
    import socket

    return socket.gethostname().split(".")[0]


def _resources(
    settings: GuardSettings,
    *,
    sessions: Sequence[LiveSession],
    home: str | Path | None,
    config: str | Path | None,
    nice: int = 0,
) -> dict:
    """The tick's resource check (:mod:`crowsnest.resources`): its close pass is
    :func:`finished`, run ``nice`` steps lower (``os.nice`` lowers the process for good,
    so only the one-shot CLI asks), none with ``reap = "off"``, and in ``reap = "apply"``
    mode the reaper closes what it calls safe among the finished sessions, read again
    after the pass, at most ``max_closes``. The push goes to ``[guard] notify``; the page
    is written to ``data_dir()/guard/``."""
    from crowsnest import resources

    url = notify_url(settings.notify)

    def push(title: str, body: str) -> bool:
        return notify(url, title, body)

    def found() -> dict:
        if nice:  # the pass is git over every idle session: yield to real work
            with contextlib.suppress(OSError):
                os.nice(nice)
        return finished(home=home, config=config, settings=settings)

    reaper = None
    if settings.reap == "apply":

        def reaper(ids: Sequence[str]) -> dict:
            # Read again: the pass took minutes, and the reaper plans on what it is handed.
            wanted = set(ids)
            now_live = _local_sessions(home=home, config=config, is_alive=claude_alive)
            mine = [s for s in now_live if s.session_id in wanted]
            return reap(
                apply=True,
                settings=settings,
                sessions=mine,
                home=home,
                config=config,
                why="resources",
            )

    folder = data_dir() / "guard"
    got = resources.check(
        settings,
        sessions=sessions,
        finished=None if settings.reap == "off" else found,
        reap=reaper,
        notify=push if url else None,
        causes_of=lambda reading: resources.causes(reading, roots=settings.scratch_roots),
        beacon=_beacon(settings),
        history=_history_store(settings, sessions=sessions, config=config),
        # the config file this tick was given, for the queues too (#683)
        read=functools.partial(resources.reading, config=config),
        handover=_handover(settings, config=config),
        bias=_bias(settings),
        state_path=folder / RESOURCES_STATE,
        host=host_label(),
    )
    try:
        state = json.loads((folder / RESOURCES_STATE).read_text())
        (folder / RESOURCES_PAGE).write_text(
            resources.render(state, host=host_label()), encoding="utf-8"
        )
    except Exception as exc:  # noqa: BLE001 -- a page is never the check's failure
        if not got.get("state_error"):  # said already: neither can be written
            got["page_error"] = f"{type(exc).__name__}: {exc}"
    return got


def _vanished(
    settings: GuardSettings,
    sessions: Sequence[LiveSession],
    *,
    homes: Iterable[Path] | None = None,
) -> dict:
    """The tick's count of sessions that vanished since the last tick (#646,
    :mod:`crowsnest.vanished`): on a collapse it names them, with their resume lines, and
    pushes once to ``[guard] notify`` at high priority. A failure is the result's
    ``error``, never the tick's."""
    from crowsnest import vanished

    url = notify_url(settings.notify)

    def push(title: str, body: str) -> bool:
        return notify(url, title, body, priority="high")

    try:
        return vanished.check(
            sessions,
            homes=None if homes is None else [str(h) for h in homes],
            notify=push if url else None,
        )
    except Exception as exc:  # noqa: BLE001 -- the tick goes on
        return {"error": f"{type(exc).__name__}: {exc}"}


def _handover(settings: GuardSettings, *, config: str | Path | None):
    """The tick's load handover (#635): ``None`` unless ``[guard] handler`` names a
    session; else :func:`crowsnest.offload.handover` over the config's ``[[boxes]]`` and
    its standing landers, told through :func:`crowsnest.tools.tell` (busy or not)."""
    if not settings.handler:
        return None
    from crowsnest import offload, tools
    from crowsnest.config import boxes, lander_repos

    def hand(reading: Mapping, crossed: Mapping, minutes: float) -> dict:
        try:
            landers = lander_repos(path=config)
        except ValueError:
            landers = []
        try:
            others = boxes(path=config)
        except ValueError:  # a bad [[boxes]] entry: hand the case on without them
            others = []
        return offload.handover(
            reading,
            crossed,
            minutes,
            to=settings.handler,
            host=host_label(),
            per_core_above=settings.load_per_core_above,
            boxes=others,
            landers=landers,
            tell=lambda to, text: tools.tell(
                to, text, busy_ok=True, sender="crowsnest guard", config=config
            ),
        )

    return hand


def _history_store(
    settings: GuardSettings,
    *,
    sessions: Sequence[LiveSession],
    config: str | Path | None = None,
) -> Callable[[Mapping], Any] | None:
    """The tick's metrics history (:func:`crowsnest.history.appender`) unless
    ``[guard] history = false``. Its folder is named by ``[guard] beacon`` when set (a
    name the person chose, stable across a renamed host), else :func:`host_label`. Each
    line also carries triage's group counts over the tick's own ``sessions`` (#599)."""
    if not settings.history:
        return None
    from crowsnest import history

    append = history.appender()

    def keep(row: Mapping) -> Any:
        row = {**row, "triage": _triage_counts(sessions, config=config)}
        return append({**row, "host": settings.beacon} if settings.beacon else row)

    return keep


def _triage_counts(
    sessions: Sequence[LiveSession], *, config: str | Path | None = None
) -> dict:
    """``{group: count}`` of :func:`crowsnest.triage.classify` over the tick's own live
    sessions (#599), the same ones its ``sessions`` counts by status: so a history
    merged across machines counts each session once. Rows are the registry record and
    the ledger only (no transcript, no git, no model lookup: a few milliseconds), for
    the history line: a fleet whose sessions stop saying where they stand loses its
    verdicts slowly, and this is how that shows. ``{"error": true}`` when it cannot be
    read, never a raise. The one file read in a session's folder is its assistant
    marker, as every roster row reads it: a folder on a hung mount would hold the tick
    as it already holds the roster."""
    from crowsnest import history, tools
    from crowsnest.assistant import assistant_marker
    from crowsnest.triage import classify

    try:
        rows = []
        for s in sessions:
            row = s.as_dict()
            marker = assistant_marker(s.cwd)
            if marker is not None:
                row["assistant"] = marker
            rows.append(row)
        ledgers = tools._ledgers_for(
            {str(r.get("label") or "") for r in rows},
            tools._configured_ledgers(None, config=config),
        )
        return history.triage_counts(classify(rows, ledgers=ledgers))
    except Exception:  # noqa: BLE001 -- a history line must never stop the tick
        return {"error": True}


def _beacon(settings: GuardSettings) -> Callable[..., dict] | None:
    """The tick's beacon (:func:`crowsnest.beacon.publish`) when ``[guard] beacon`` names
    a source, else ``None``."""
    if not settings.beacon:
        return None
    from crowsnest import beacon

    return functools.partial(
        beacon.publish,
        source=settings.beacon,
        settings=settings,
        to=settings.beacon_to,
    )


def from_reap(reaped: Mapping) -> dict:
    """:func:`finished`'s shape from a :func:`reap` result: the sessions its plan would
    close (the reaper's own checks, the ledger's included) that it did not close.

    >>> from_reap({'plan': [{'session': {'session_id': 'a'}, 'close': True},
    ...                     {'session': {'session_id': 'b'}, 'close': False},
    ...                     {'session': {'session_id': 'c'}, 'close': True}],
    ...            'closed': [{'session_id': 'c', 'result': 'closed'}]})['finished']
    ['a']
    """
    gone = {
        c.get("session_id")
        for c in reaped.get("closed") or ()
        if c.get("result") == "closed"
    }
    plan = list(reaped.get("plan") or ())
    ids = [
        r["session"]["session_id"]
        for r in plan
        if r.get("close") and r["session"]["session_id"] not in gone
    ]
    return {"finished": ids, "archivable": [], "plan": plan}


def _oom_part(settings: GuardSettings, sessions: Sequence[LiveSession]) -> dict:
    """The tick's :func:`oom_pass`; what it raises is its ``error``, never the tick's."""
    try:
        return oom_pass(settings=settings, sessions=sessions)
    except Exception as exc:  # noqa: BLE001
        why = f"{type(exc).__name__}: {exc}"
        return {"set": {}, "errors": [why], "error": why}


def failed(tick: Mapping) -> list[str]:
    """The parts of a :func:`tick` that raised, each with why: the caller's exit status,
    so a timer still sees a guard that does not work. A state that cannot be written is
    one when the push that says so did not go out: then nobody else heard of it.

    >>> failed({'oom': {'set': {}, 'errors': []}, 'resources': {'error': 'OSError: x'}})
    ['resources: OSError: x']
    """
    parts = {part: tick.get(part) or {} for part in ("oom", "resources", "pressure")}
    out = [
        f"{p}: {parts[p]['error']}" for p in ("oom", "resources") if parts[p].get("error")
    ]
    return out + [
        f"{p}: its state cannot be written: {parts[p]['state_error']}"
        for p in ("resources", "pressure")
        if parts[p].get("state_error") and parts[p].get("notified") is False
    ]


def tick(
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    settings: GuardSettings | None = None,
    nice: int = 0,
    double_runner_of: Callable[[], tuple[str, str | None] | str | None] | None = None,
) -> dict:
    """What the timer runs: the OOM pass, the count of sessions that vanished since the
    last tick (:mod:`crowsnest.vanished`, #646), the reaper in ``[guard] reap``'s mode, then
    the memory-pressure proposal when ``[guard] pressure_below_percent`` is set
    (:mod:`crowsnest.pressure`), from the reaper's own plan.

    With ``[guard] resources = true`` the reaper and the pressure proposal give way to the
    resource check (:mod:`crowsnest.resources`, #381): load, memory, disk and the bin every
    tick, one push per crossing, and the reaper only in its rare close pass.

    ``"report"`` (the default) plans and closes nothing; ``"apply"`` closes; ``"off"``
    skips the reaper. The last result is kept at ``data_dir()/guard/last.json``.

    A second runner (systemd's timer *and* whenthen's job, #552) is noted as
    ``double_runner`` and pushed once per spell (:func:`double_runner`, the seam
    ``double_runner_of``, which answers ``(runner, why)``; a bare string names no runner,
    so it is noted but never recorded or pushed, #594).

    A part that raises does not stop the others: the OOM pass's and the resource check's
    failure is that part's ``error``, and :func:`failed` names it.
    """
    settings = guard_settings(path=config) if settings is None else settings
    sessions = _local_sessions(home=home, config=config, is_alive=claude_alive)
    memory = memory_now()
    out: dict = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mode": settings.reap,
        "memory": {
            k: v // _MB
            for k, v in memory.items()
            if k in ("MemTotal", "MemAvailable", "SwapFree")
        },
        "sessions": len(sessions),
        "cap": session_cap(settings, memory),
        "oom": _oom_part(settings, sessions),
        "vanished": _vanished(
            settings, sessions, homes=_local_roots(home=home, config=config)
        ),
    }
    if not settings.resources and (bias := _bias(settings)):
        try:  # put back what an earlier tick raised
            out["biased"] = dict(bias({}, short=False))
        except Exception as exc:  # noqa: BLE001 -- the tick goes on; tried next tick
            out["biased"] = {"error": f"{type(exc).__name__}: {exc}"}
    if settings.resources:
        # The resource check (#381) holds the reaper and the memory proposal: they read
        # git for every idle session, so they run in its close pass, at most every
        # `propose_every_hours`, never every tick.
        try:
            out["resources"] = _resources(
                settings, sessions=sessions, home=home, config=config, nice=nice
            )
        except Exception as exc:  # noqa: BLE001 -- said by `failed`, tried next tick
            out["resources"] = {"error": f"{type(exc).__name__}: {exc}"}
    else:
        if settings.reap != "off":
            out["reap"] = reap(
                apply=settings.reap == "apply",
                settings=settings,
                sessions=sessions,
                home=home,
                config=config,
            )
        if settings.pressure_below_percent > 0:
            out["pressure"] = _pressure(
                settings, home=home, config=config, reaped=out.get("reap")
            )
    try:  # a second runner is news for the tick, never its failure
        said = (runner_verdict if double_runner_of is None else double_runner_of)()
        by, twice = said if isinstance(said, tuple) else ("", said)
        if twice:
            out["double_runner"] = twice
        pushed, told = _say_double_runner_once(twice, by=by, settings=settings)
        if pushed is not None:
            out["double_runner"] = told  # a runner that sees one may retry the other's
            out["double_runner_pushed"] = pushed
    except Exception as exc:  # noqa: BLE001
        out["double_runner_error"] = str(exc)
    last = data_dir() / "guard" / "last.json"
    try:
        last.parent.mkdir(parents=True, exist_ok=True)
        last.write_text(json.dumps(out, indent=1, default=str))
    except OSError:
        pass
    return out


#: The whenthen job that runs :func:`tick` where no systemd timer does (macOS) (#381).
GUARD_JOB = "crowsnest-guard"

#: How often that job runs: the systemd timer's period.
GUARD_EVERY = "5m"


def tick_argv(*, binary: str = "crowsnest") -> list[str]:
    """The command the guard job runs. It pins no home: a tick reads every configured
    local home, since a machine's memory is shared by all its accounts.

    >>> tick_argv()
    ['crowsnest', 'guard', 'tick']
    """
    return [binary, "guard", "tick"]


def systemd_timer_active(*, unit: str = "crowsnest-guard.timer") -> bool:
    """Whether systemd runs the guard timer here, or will at the next boot (active or
    enabled, :func:`units`); ``False`` without ``systemctl`` or on any failure."""
    import shutil

    if not shutil.which("systemctl"):
        return False
    for verb in ("is-active", "is-enabled"):  # enabled but stopped runs at next boot
        try:
            done = subprocess.run(
                ["systemctl", verb, "--quiet", unit],
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0:
            return True
    return False


def whenthen_guard_job(*, jobs=None, belongs=None) -> str:
    """How whenthen holds the guard job (:data:`GUARD_JOB`, :func:`schedule_tick`) on this
    machine (#552): ``"running"`` (present and this machine's, or a job file that cannot
    be read, since it may still run), ``"paused"`` (a resume would make it run again), or
    ``""`` (absent, another machine's, or no whenthen). ``jobs`` (the job store,
    ``whenthen.core.jobs_store()``) and ``belongs`` (``job -> bool``,
    ``whenthen.core.belongs_here``) are the seams.
    """
    try:
        if jobs is None or belongs is None:
            from whenthen import core as _wt

            jobs = _wt.jobs_store() if jobs is None else jobs
            belongs = _wt.belongs_here if belongs is None else belongs
        if GUARD_JOB not in jobs:
            return ""
    except Exception:  # noqa: BLE001 - no whenthen, no store: nothing runs it
        return ""
    try:
        job = jobs[GUARD_JOB]
        if not belongs(job):
            return ""
        return "paused" if job.get("paused") else "running"
    except Exception:  # noqa: BLE001 - there but unreadable: it may still run
        return "running"


#: The unit the systemd timer starts (:data:`UNIT_NAMES`' first), read off the tick's
#: own cgroup to tell a timer's tick from a person's.
GUARD_SERVICE = "crowsnest-guard.service"


def _started_by(environ: Mapping[str, str], cgroup: Callable[[], str]) -> str:
    """Which runner started this tick: ``"systemd"`` (its cgroup is :data:`GUARD_SERVICE`'s),
    ``"whenthen"`` (whenthen names the job it runs in ``WHENTHEN_JOB``), or ``""`` (a
    person, or anything else). ``INVOCATION_ID`` alone would not do: every child of any
    unit inherits it, a terminal's shells included."""
    if environ.get("WHENTHEN_JOB") == GUARD_JOB:
        return "whenthen"
    lines: list[str] = []
    with contextlib.suppress(Exception):  # no cgroup to read: not systemd's
        lines = cgroup().splitlines()
    ours = any(line.strip().endswith("/" + GUARD_SERVICE) for line in lines)
    return "systemd" if ours else ""  # cgroup v1 has one line per hierarchy


def _own_cgroup() -> str:
    return Path("/proc/self/cgroup").read_text()


def double_runner(
    *,
    environ: Mapping[str, str] | None = None,
    cgroup: Callable[[], str] | None = None,
    job: Callable[[], str] | None = None,
    timer: Callable[[], bool] | None = None,
) -> str | None:
    """The reason two runners tick the guard, ``""`` or ``None``:
    :func:`runner_verdict` without the runner."""
    return runner_verdict(environ=environ, cgroup=cgroup, job=job, timer=timer)[1]


def runner_verdict(
    *,
    environ: Mapping[str, str] | None = None,
    cgroup: Callable[[], str] | None = None,
    job: Callable[[], str] | None = None,
    timer: Callable[[], bool] | None = None,
) -> tuple[str, str | None]:
    """``(runner, why)``: which runner started this tick (``"systemd"``, ``"whenthen"``,
    ``""``) and why two runners tick the guard (#552); ``""`` when it saw no other
    runner; ``None`` when this tick cannot tell (a person ran it). A tick systemd's timer
    started asks whenthen whether it holds a running :data:`GUARD_JOB` here; a tick
    whenthen started asks systemd whether its timer is active or enabled. ``guard
    schedule`` and ``guard units`` refuse to make the pair; this catches the ways round
    them (a job added by hand as ``crowsnest-guard``, a ``systemctl`` that could not be
    asked, a warning nobody read); a job under another name is not seen. The seams: ``environ``, ``cgroup`` (``/proc/self/cgroup``'s text), ``job``
    (:func:`whenthen_guard_job`), ``timer`` (:func:`systemd_timer_active`).

    >>> unit = lambda: "0::/system.slice/crowsnest-guard.service"
    >>> double_runner(environ={}, cgroup=lambda: "0::/user.slice", job=lambda: "running")
    >>> double_runner(environ={}, cgroup=unit, job=lambda: "paused")
    ''
    >>> double_runner(environ={}, cgroup=unit, job=lambda: "running")[:44]
    'the systemd timer and the whenthen job crows'
    >>> double_runner(environ={"WHENTHEN_JOB": "crowsnest-guard"}, timer=lambda: True)[:7]
    'the sys'
    """
    environ = os.environ if environ is None else environ
    by = _started_by(environ, _own_cgroup if cgroup is None else cgroup)
    if by == "systemd":
        twice = (whenthen_guard_job if job is None else job)() == "running"
    elif by == "whenthen":
        twice = (systemd_timer_active if timer is None else timer)()
    else:
        return "", None
    if not twice:
        return by, ""
    return by, (
        f"the systemd timer and the whenthen job {GUARD_JOB} both run the guard; "
        f"keep one: `whenthen rm {GUARD_JOB}`, or "
        "`systemctl disable --now crowsnest-guard.timer`"
    )


#: How long one runner's verdict counts (#552 review 2): a runner that cannot see the
#: other (whenthen not importable where the timer's tick runs, a user-scope timer) says
#: "alone" every tick, so the spell lasts while *any* runner said "two" this recently.
VERDICT_FRESH_S = 3600.0

#: What a push says when the runner that saw two left no reason in the state.
TWO_RUNNERS = (
    f"two runners tick the guard (the systemd timer and the whenthen job {GUARD_JOB}); "
    f"keep one: `whenthen rm {GUARD_JOB}`, or `systemctl disable --now crowsnest-guard.timer`"
)


def _when(value: object) -> float | None:
    """A state file's time as a finite float, else ``None`` (a string, ``Infinity``, an
    integer too large for a float)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        when = float(value)
    except OverflowError:
        return None
    return when if math.isfinite(when) else None


def _say_double_runner_once(
    why: str | None, *, by: str = "", settings: GuardSettings, now: float | None = None
) -> tuple[bool | None, str]:
    """Push once per spell of two runners, kept in ``guard/double_runner.json``. Each
    runner's tick records its verdict (``why``: a reason, or ``""`` for "alone"); the
    spell lasts while any runner said "two" within :data:`VERDICT_FRESH_S`, so a runner
    blind to the other cannot end it, and when it ends the next spell is pushed again.
    ``None`` (a person's tick) changes nothing, nor does a verdict with no runner
    (``by`` empty). Read, push and write hold ``guard/.double_runner.lock`` (#594). A push that failed is tried at the next
    tick, but only when the state could be written first: a full disk or an unwritable
    folder pushes nothing rather than every tick. Returns ``(pushed, what)``: ``pushed``
    is ``None`` when nothing was to be pushed."""
    if why is None or not by:
        # a person's tick, or a verdict that names no runner: a spell kept on by a
        # runner nobody can name would outlive both (#594)
        return None, ""
    state = data_dir() / "guard" / "double_runner.json"
    with _held(state.with_name(".double_runner.lock")):
        # read, push and write as one: two runners' ticks overlapping at the start of a
        # spell would otherwise both push (#594)
        return _say_double_runner(state, why, by=by, settings=settings, now=now)


@contextlib.contextmanager
def _held(lock: Path):
    """``lock`` held for this process (``fcntl.flock``) while the block runs. Where there
    is no ``fcntl`` (Windows), or the lock file cannot be made, the block runs unheld:
    the race it guards costs one extra push, never a torn state."""
    try:
        import fcntl
    except ImportError:
        yield
        return
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        held = open(lock, "a")  # noqa: SIM115
    except OSError:
        yield
        return
    with held:
        try:
            fcntl.flock(held, fcntl.LOCK_EX)
        except OSError:  # a filesystem with no locks (some NFS, synced folders)
            pass
        yield


def _say_double_runner(
    state: Path, why: str, *, by: str, settings: GuardSettings, now: float | None
) -> tuple[bool | None, str]:
    """:func:`_say_double_runner_once`'s work, under its lock."""
    now = time.time() if now is None else now
    known: dict = {}
    with contextlib.suppress(OSError, ValueError, RecursionError):  # a damaged file
        doc = json.loads(state.read_text())
        known = doc if isinstance(doc, dict) else {}
    verdicts = known.get("verdicts") if isinstance(known.get("verdicts"), dict) else {}
    verdicts = {
        k: v
        for k, v in verdicts.items()
        if isinstance(v, dict)
        and (at := _when(v.get("at"))) is not None
        and -VERDICT_FRESH_S <= now - at <= VERDICT_FRESH_S  # a clock set back
    }
    verdicts[by] = {"at": now, "two": bool(why)}
    kept = known.get("why") if isinstance(known.get("why"), str) else ""
    told = why or kept or TWO_RUNNERS
    on = any(v.get("two") is True for v in verdicts.values())

    def write(doc: dict) -> bool:
        part = state.with_name(f".{state.name}.{os.getpid()}")
        try:
            state.parent.mkdir(parents=True, exist_ok=True)
            part.write_text(json.dumps(doc))
            os.replace(part, state)  # two runners' ticks may overlap
            return True
        except OSError:
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)
            return False

    if not on:
        write({"verdicts": verdicts})
        return None, ""
    if known.get("pushed") is True:
        write({**known, "verdicts": verdicts})
        return None, ""
    since = _when(known.get("since")) or now
    doc = {"verdicts": verdicts, "since": since, "why": told, "pushed": False}
    if not write(doc):
        return None, ""  # a push no state remembers would go out every tick
    url = notify_url(settings.notify)
    pushed = bool(url) and notify(url, "crowsnest guard runs twice", told)
    if pushed:
        write({**doc, "pushed": True})
    return pushed, told


def schedule_tick(
    *,
    every: str = GUARD_EVERY,
    confirmed_by: str = "",
    replace: bool = False,
    dry_run: bool = False,
    scheduler=None,
    binary: str = "crowsnest",
    config: str | Path | None = None,
    timer_active: Callable[[], bool] | None = None,
) -> dict:
    """Have whenthen run ``crowsnest guard tick`` every ``every`` (#381): the guard on a
    machine with no systemd (:func:`units` is the server's form). Where the systemd
    guard timer already runs (``timer_active``, :func:`systemd_timer_active`), a real add
    is refused and a dry run warns: two guard runners would push every alert twice (#547).

    In ``[guard] reap = "apply"`` mode a tick ends sessions, so a real job (not
    ``dry_run``) needs ``confirmed_by``: who asked for it. Returns whenthen's answer
    (``echo``, ``warnings``) plus ``job``, ``command`` and the reap ``mode`` the job will
    run in today. ``scheduler`` is the whenthen-shaped seam :mod:`crowsnest.standing` uses.
    """
    from crowsnest.standing import dflt_scheduler

    if not dry_run and not confirmed_by.strip():
        raise ValueError(
            'the guard tick closes sessions when [guard] reap = "apply": say who asked '
            "for the job with --confirmed-by <who> (try --dry-run first)"
        )
    doubled = (timer_active or systemd_timer_active)()
    if doubled and not dry_run:
        raise ValueError(
            "the systemd guard timer (crowsnest-guard.timer) already runs the guard "
            "here: a whenthen job would be a second runner"
        )
    mode = guard_settings(path=config).reap
    command = shlex.join(tick_argv(binary=binary))
    sched = scheduler or dflt_scheduler("guard ticks")
    out = sched.add(
        GUARD_JOB,
        command=command,
        every=every,
        overlap="skip",
        confirmed_by=confirmed_by.strip() or None,
        source="crowsnest guard schedule",
        replace=replace,
        dry_run=dry_run,
    )
    if doubled:
        out = {
            **out,
            "warnings": [
                *(out.get("warnings") or []),
                (
                    "crowsnest-guard.timer already runs the guard here: adding this "
                    "job would be refused"
                ),
            ],
        }
    return {**out, "job": GUARD_JOB, "command": command, "mode": mode}


# --------------------------------------------------------------------------------------
# Bringing a session back: the one it was, not a new one


def last_session(
    name: str,
    *,
    home: str | Path | None = None,
    names: Mapping[str, str] | None = None,
) -> dict | None:
    """The most recent session that went by ``name``: ``{session_id, cwd, transcript,
    active_at, bridge_session_id}``, or ``None``.

    Candidates are every registry record under that name, live or left behind by a
    process that died (an OOM kill leaves its file), and every session id the event and
    lineage logs ever named so (:func:`crowsnest.lineage.names_by_session_id`). The one
    whose transcript changed last wins.
    """
    from crowsnest.lineage import names_by_session_id
    from crowsnest.registry import transcript_path

    root = claude_home(home)
    candidates: dict[str, dict] = {}
    for s in live_sessions(home=root, is_live=lambda s: True):
        if s.name == name:
            candidates[s.session_id] = {
                "cwd": s.cwd,
                "bridge_session_id": s.bridge_session_id,
            }
    names = names_by_session_id() if names is None else names
    for sid, n in names.items():
        if n == name:
            candidates.setdefault(sid, {"cwd": "", "bridge_session_id": ""})
    best = None
    for sid, info in candidates.items():
        path = transcript_path(info["cwd"] or "/", sid, home=root)
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if best is None or mtime > best["active_at"]:
            best = {
                "session_id": sid,
                "transcript": str(path),
                "active_at": mtime,
                **info,
            }
    if best is not None and not best["bridge_session_id"]:
        # A clean exit removes the registry record; the transcript keeps the link.
        best["bridge_session_id"] = _bridge_in(Path(best["transcript"]))
    return best


_BRIDGE = re.compile(
    rb'"type"\s*:\s*"bridge-session".*?"bridgeSessionId"\s*:\s*"([^"]+)"'
)


def _bridge_in(transcript: Path) -> str:
    """The last Remote Control id a transcript's ``bridge-session`` records name; ``''``."""
    found = ""
    try:
        with transcript.open("rb") as f:
            for line in f:
                if b"bridge-session" in line:
                    hit = _BRIDGE.search(line)
                    if hit:
                        found = hit.group(1).decode(errors="replace")
    except OSError:
        return ""
    return found


def same_link(a: str, b: str) -> bool:
    """Do two Remote Control ids (or links) name one session? The transcript writes
    ``cse_<id>`` where the registry and the link say ``session_<id>``.

    >>> same_link('https://claude.ai/code/session_01Vz', 'cse_01Vz')
    True
    >>> same_link('session_01Vz', '')
    False
    """

    def suffix(x: str) -> str:
        tail = x.rsplit("/", 1)[-1]
        return tail.split("_", 1)[1] if "_" in tail else tail

    return bool(a and b) and suffix(a) == suffix(b)


# --------------------------------------------------------------------------------------
# The timer


UNIT_NAMES = ("crowsnest-guard.service", "crowsnest-guard.timer")


def units(*, python: str = "", home: str = "", path: str = "") -> dict[str, str]:
    """The systemd units that run :func:`tick`, rendered for this machine.

    Rendered rather than shipped verbatim so a checkout's own interpreter and ``$HOME``
    go in and nothing machine-specific lives in the repository; a ``git pull`` is still
    the whole deploy, since the unit runs ``python -m crowsnest`` from the checkout.
    """
    import sys
    from importlib.resources import files

    values = {
        "python": python or sys.executable,
        "home": home or str(Path.home()),
        "path": path or os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
    }
    folder = files("crowsnest") / "data" / "systemd"
    return {n: (folder / n).read_text().format(**values) for n in UNIT_NAMES}
