"""Standing watches: a session's recurring prompt, kept by whenthen instead of the session.

A session told "keep the watch running until I say otherwise" used to keep it with a
session-only ``CronCreate`` job. That job lives in the session's memory: it was lost after
about 31 hours (a context compaction), and recurring ones expire after 7 days anyway,
with nothing to say it had stopped (#245).

A standing watch is a whenthen job (the fleet's durable scheduler: one launchd or cron
clock, run records, catch-up after sleep) whose command is ``crowsnest tell <session>
--exact --busy-ok --text <prompt>``. whenthen owns *when*; crowsnest owns the delivery
(:func:`crowsnest.switchboard.tell`, so the session's ``crossSessionInbound`` setting
still decides) and the reading (:func:`watches`): each watch, its target, its last good
run and whether it is overdue.

The watch follows the session's *name*, on purpose: a lookout revived by its watchdog
keeps its name, and its watch keeps reaching it. ``--exact`` makes a tick refuse a name
that only begins another session's, rather than reach the wrong one.

Any whenthen job whose command is a ``crowsnest tell`` is read as a watch, so one added
by hand (``whenthen add ... --command "crowsnest tell ..."``, as whenthen's agent-tasks
reference teaches) shows up too; :func:`add` only names it ``standing-<session>[-label]``.

Seam: ``scheduler=``, an object with whenthen's ``add``/``ls``/``show``/``rm`` (and,
optionally, ``runs``) functions
(default: the ``whenthen`` module, imported only when used; the ``schedule`` extra).
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePath

#: The prefix of the jobs :func:`add` names.
PREFIX = "standing-"

#: Who a tick says it is from, as the session reads it.
SENDER = "a standing watch (whenthen)"

#: The least slack before a watch counts as overdue: a clock that fires each minute,
#: a Mac that slept through a tick and caught up.
MIN_GRACE = timedelta(minutes=10)

#: Slack as a share of the period: a 2h watch is overdue after 3h without a good run.
GRACE_SHARE = 0.5

_UNSAFE = re.compile(r"[^a-z0-9._-]+")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(at) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(at))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def dflt_scheduler(what: str = "standing watches"):
    """The ``whenthen`` module, or an error saying how to get it."""
    try:
        import whenthen
    except ImportError as exc:
        raise ValueError(
            f"{what} are kept by whenthen, which is not installed here: "
            "pip install 'crowsnest[schedule]' (or whenthen)"
        ) from exc
    return whenthen


def slug(text: str) -> str:
    """``text`` as whenthen key characters.

    >>> slug(' Burn TW/addaix ')
    'burn-tw-addaix'
    """
    return _UNSAFE.sub("-", text.strip().lower()).strip("-._")


def crowsnest_args(argv: Sequence[str]) -> list[str] | None:
    """The arguments after ``crowsnest`` in a command line that runs it, else ``None``.

    >>> crowsnest_args(['/v/bin/python', '-m', 'crowsnest', 'tell', 'x'])
    ['tell', 'x']
    >>> crowsnest_args(['C:/py/Scripts/crowsnest.exe', 'spawn'])
    ['spawn']
    >>> crowsnest_args(['/bin/rsync', '-a']) is None
    True
    """
    argv = [str(a) for a in argv]
    if len(argv) > 2 and argv[1:3] == ["-m", "crowsnest"]:
        return argv[3:]
    if argv and PurePath(argv[0]).stem.lower() == "crowsnest":
        return argv[1:]
    return None


def _temporary_folders() -> set[str]:
    """The folders a machine empties by itself, as written and as they resolve."""
    named = {tempfile.gettempdir()}
    if os.name != "nt":  # with TMPDIR set, a job made elsewhere may still sit in these
        named |= {"/tmp", "/var/tmp"}
    return named | {os.path.realpath(folder) for folder in named}


def why_it_may_move(program: str) -> str:
    """Why the file ``program`` may be gone one day (``""``: no reason seen): it is in the
    temporary folder, a git worktree or a virtual environment, each removed as a whole
    once its work is done.

    >>> why_it_may_move("/w/worktrees/a/bin/crowsnest")
    'a git worktree'
    >>> why_it_may_move("/usr/local/bin/crowsnest")
    ''
    """
    if not os.path.dirname(program):
        return ""  # a bare name: where it is, is whenthen's to find
    path = Path(os.path.abspath(program))  # a relative PATH entry hides where it is
    ends = (path, Path(os.path.realpath(path)))  # a link lasts as long as what it names
    if any(end.is_relative_to(t) for end in ends for t in _temporary_folders()):
        return "the temporary folder"
    if any({"worktrees", ".worktrees"} & set(end.parts) for end in ends):
        return "a git worktree"
    # not of what a link names: uv and pipx keep a tool's own environment behind one
    if (path.parent.parent / "pyvenv.cfg").is_file():
        return "a virtual environment"
    return ""


def lasting_program(name: str = "crowsnest", *, path: str | None = None) -> str:
    """The ``name`` a job made now should run for months: the first on ``path`` (default:
    ``PATH``, then ``~/.local/bin``, where ``uv tool`` and pipx put commands) that
    :func:`why_it_may_move` has nothing against, else the first at all, else ``name``.

    whenthen keeps the absolute path of the program a job runs, so a job added from a
    worktree's own environment stopped at every tick once that was removed (#373).
    """
    if path is None:
        home = os.path.expanduser(os.path.join("~", ".local", "bin"))
        path = os.pathsep.join([os.environ.get("PATH", os.defpath), home])
    found = [
        program
        for folder in path.split(os.pathsep)
        if folder and (program := shutil.which(name, path=folder))
    ]
    steady = (program for program in found if not why_it_may_move(program))
    return next(steady, found[0] if found else name)


def running_program() -> str:
    """The ``crowsnest`` command this process runs, or ``""`` (a library, ``python -m``)."""
    argv0 = sys.argv[0] if sys.argv else ""
    named = PurePath(argv0).name.lower().removesuffix(".exe") == "crowsnest"
    return os.path.abspath(argv0) if named and os.path.isfile(argv0) else ""


def _reports_failures(scheduler) -> bool | None:
    """Whether ``scheduler`` tells anyone of a job that keeps failing; ``None`` when it
    cannot say. whenthen keeps ``on_failure`` in its ``tools``, not at its top."""
    for holder in (scheduler, getattr(scheduler, "tools", None)):
        if callable(ask := getattr(holder, "on_failure", None)):
            try:
                return bool(ask().get("set"))
            except Exception:  # noqa: BLE001 -- a note is never worth a failed add
                return None
    return None


def job_notes(program: str, scheduler, *, running: str | None = None) -> list[str]:
    """What the person adding a job should know of its runs: that ``program`` may move,
    that it is not the crowsnest they are running (``running``, default
    :func:`running_program`), and that nothing would report its failures. whenthen
    reports a job that fails several runs in a row (a refused tick and its retries are
    one run), to the one command set with ``whenthen on-failure``; with none set, only a
    look finds out."""
    running = running_program() if running is None else running
    notes = []
    if why := why_it_may_move(program):
        notes.append(
            f"each run starts {program}, which is in {why}: once that is removed, "
            "every run fails"
        )
    if (
        running
        and os.path.isabs(program)
        and os.path.realpath(program) != os.path.realpath(running)
    ):
        notes.append(
            f"each run starts {program}, not the crowsnest you are running ({running}): "
            "check that it works and is as new"
        )
    if _reports_failures(scheduler) is False:
        notes.append(
            "nothing reports it if its runs keep failing: `whenthen on-failure "
            "--command ...` sets who is told, once for every job"
        )
    return notes


def job_rows(
    scheduler, row_of: Callable[[Mapping, list | None], dict | None]
) -> list[dict]:
    """``row_of(shown, runs)`` for every whenthen job it does not return ``None`` for.

    A job that cannot be read (removed meanwhile, a damaged record) is skipped, never
    the whole listing; ``runs`` is up to :data:`RUNS_READ` runs when the scheduler can
    say them, else ``None`` (``show``'s few).
    """
    rows = []
    for summary in scheduler.ls():
        name = summary.get("name")
        if not name or "error" in summary:
            continue
        try:
            shown = scheduler.show(name)
            runs = (
                scheduler.runs(name, limit=RUNS_READ)
                if hasattr(scheduler, "runs")
                else None
            )
        except (ValueError, KeyError, OSError):
            continue
        row = row_of(shown, runs)
        if row:
            rows.append(row)
    return rows


def job_name(session: str, label: str = "") -> str:
    """The whenthen job name of a session's standing watch.

    >>> job_name('cn-mac')
    'standing-cn-mac'
    >>> job_name('Burn TW/addaix', 'queue scan')
    'standing-burn-tw-addaix-queue-scan'
    """
    parts = [session, label] if label else [session]
    key = "-".join(slug(p) for p in parts)
    if not key.strip("-"):
        raise ValueError(f"cannot make a job name from session {session!r}")
    return (PREFIX + key)[:80].rstrip("-._")


def tell_argv(
    session: str, text: str, *, home: str = "", binary: str = "crowsnest"
) -> list[str]:
    """The command a watch runs at each tick.

    Values are joined to their flags (``--text=-x`` stays a value), and ``home`` pins the
    account the session lives in: a scheduled run gets no ``CLAUDE_CONFIG_DIR``.

    >>> tell_argv('cn-mac', '-x', home='/h/.claude')  # doctest: +NORMALIZE_WHITESPACE
    ['crowsnest', 'tell', 'cn-mac', '--exact', '--busy-ok', '--home=/h/.claude',
     '--sender=a standing watch (whenthen)', '--text=-x']
    """
    pinned = [f"--home={home}"] if home else []
    return [
        binary,
        "tell",
        session,
        "--exact",
        "--busy-ok",
        *pinned,
        f"--sender={SENDER}",
        f"--text={text}",
    ]


def target_of(argv: Sequence[str]) -> str | None:
    """The session a ``crowsnest tell`` command line addresses, else ``None``.

    >>> target_of(['/usr/local/bin/crowsnest', 'tell', 'cn-mac', '--text', 'hi'])
    'cn-mac'
    >>> target_of(['crowsnest', 'tell', '--busy-ok', 'cn-mac', '--text', 'hi'])
    'cn-mac'
    >>> target_of(['crowsnest', 'tell', '-s', 'bot', '-t', 'hi', 'cn-mac'])
    'cn-mac'
    >>> target_of(['/v/bin/python', '-m', 'crowsnest', 'tell', '--text=hi', 'cn-mac'])
    'cn-mac'
    >>> target_of(['C:/py/Scripts/crowsnest.exe', 'tell', '--text=hi', 'cn-mac'])
    'cn-mac'
    >>> target_of(['crowsnest', 'roster']) is None
    True
    """
    args = crowsnest_args(argv)
    if not args or len(args) < 2 or args[0] != "tell":
        return None
    takes_value = {"--text", "-t", "--sender", "-s", "--home"}
    rest = iter(args[1:])
    for arg in rest:
        if arg in takes_value:
            next(rest, None)
        elif not arg.startswith("-"):
            return arg
    return None


def home_of(argv: Sequence[str]) -> str:
    """The Claude Code home a watch's tick pins (``--home``), ``""`` when none.

    >>> home_of(tell_argv('cn', 'x', home='/h/.claude')), home_of(tell_argv('cn', 'x'))
    ('/h/.claude', '')
    >>> home_of(['crowsnest', 'tell', 'cn', '--home', '/h2', '--text', 'x'])
    '/h2'
    """
    args = list(crowsnest_args(argv) or ())
    for i, arg in enumerate(args):
        if arg.startswith("--home="):
            return arg.removeprefix("--home=")
        if arg == "--home" and i + 1 < len(args):
            return args[i + 1]
    return ""


def period_of(trigger: Mapping) -> timedelta | None:
    """A whenthen trigger's period when it has a fixed one (``every``), else ``None``.

    >>> period_of({'kind': 'every', 'seconds': 7200})
    datetime.timedelta(seconds=7200)
    >>> period_of({'kind': 'cron', 'expr': '0 * * * *'}) is None
    True
    """
    if trigger.get("kind") == "every" and trigger.get("seconds"):
        return timedelta(seconds=int(trigger["seconds"]))
    return None


def grace_of(period: timedelta) -> timedelta:
    """How late a good run may be before the watch counts as overdue.

    >>> grace_of(timedelta(hours=2))
    datetime.timedelta(seconds=3600)
    >>> grace_of(timedelta(minutes=5))
    datetime.timedelta(seconds=600)
    """
    return max(MIN_GRACE, period * GRACE_SHARE)


def last_ok(runs: Sequence[Mapping]) -> datetime | None:
    """When the newest successful run started (whenthen's runs come newest first)."""
    for run in runs:
        if run.get("status") == "ok":
            return _parse(run.get("started_at") or run.get("scheduled_for"))
    return None


def overdue(
    job: Mapping, runs: Sequence[Mapping], *, now: datetime | None = None
) -> timedelta | None:
    """By how much a watch has gone without a good run past its period and grace.

    ``None`` when it is on time, paused, or has no fixed period. A watch that never ran
    is measured from when it was made.

    >>> t0 = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
    >>> job = {'trigger': {'kind': 'every', 'seconds': 7200}, 'created_at': t0.isoformat()}
    >>> overdue(job, [], now=t0 + timedelta(hours=2)) is None
    True
    >>> overdue(job, [], now=t0 + timedelta(hours=4))
    datetime.timedelta(seconds=3600)
    >>> ran = [{'status': 'failed', 'started_at': (t0 + timedelta(hours=4)).isoformat()},
    ...        {'status': 'ok', 'started_at': (t0 + timedelta(hours=2)).isoformat()}]
    >>> overdue(job, ran, now=t0 + timedelta(hours=4, minutes=30)) is None
    True
    """
    if job.get("paused"):
        return None
    period = period_of(job.get("trigger") or {})
    since = last_ok(runs) or _parse(job.get("created_at"))
    if period is None or since is None:
        return None
    late = (now or _now()) - since - period - grace_of(period)
    return late if late > timedelta(0) else None


#: How many of a watch's newest runs are read for its last good one: ``show`` gives three,
#: and three refused ticks (a session waiting on its person) would hide an older success.
RUNS_READ = 50


def watch_of(
    shown: Mapping,
    *,
    runs: Sequence[Mapping] | None = None,
    now: datetime | None = None,
) -> dict | None:
    """A watch's row from whenthen's ``show`` of one job, or ``None`` if not a watch.

    ``runs`` (newest first) replaces the few ``show`` carries.
    """
    job = shown.get("job") or {}
    task = job.get("task") or {}
    target = target_of(task.get("argv") or []) if task.get("kind") == "command" else None
    if target is None:
        return None
    runs = list(shown.get("runs") or []) if runs is None else list(runs)
    period = period_of(job.get("trigger") or {})
    late = overdue(job, runs, now=now)
    ok_at = last_ok(runs)
    newest = runs[0] if runs else {}
    return {
        "name": job.get("name") or shown.get("name"),
        "session": target,
        "when": shown.get("when"),
        "period_s": int(period.total_seconds()) if period else None,
        "state": shown.get("state"),
        "paused": bool(job.get("paused")),
        "next": shown.get("next"),
        "last_status": newest.get("status"),
        "last_at": newest.get("started_at") or newest.get("scheduled_for"),
        "last_ok_at": ok_at.isoformat(timespec="seconds") if ok_at else None,
        "overdue": late is not None,
        "overdue_s": int(late.total_seconds()) if late else 0,
        "machine": job.get("machine"),
    }


def watches(
    *, session: str | None = None, scheduler=None, now: datetime | None = None
) -> list[dict]:
    """Every standing watch whenthen keeps on this machine, overdue first.

    ``session`` keeps only the watches addressed to that name. A job that cannot be read
    (removed meanwhile, a damaged record) is skipped, never the whole listing.
    """
    rows = job_rows(
        scheduler or dflt_scheduler(),
        lambda shown, runs: watch_of(shown, runs=runs, now=now),
    )
    rows = [r for r in rows if session is None or r["session"] == session]
    return sorted(rows, key=lambda r: (not r["overdue"], -r["overdue_s"], r["name"]))


def listed_watches(
    *, session: str | None = None, scheduler=None, now: datetime | None = None
) -> list[dict]:
    """:func:`watches`, read the cheap way: one ``ls`` (it carries each job's command),
    then ``show`` and ``runs`` only for the jobs that tell ``session`` (any session when
    ``None``). A job that cannot be read is skipped. Raises what the scheduler raises."""
    sched = scheduler or dflt_scheduler()
    rows = []
    for summary in sched.ls():
        name, command = summary.get("name"), summary.get("command")
        if not name or "error" in summary or not command:
            continue
        try:
            target = target_of(shlex.split(str(command)))
            if target is None or (session is not None and target != session):
                continue
            shown = sched.show(name)
            runs = sched.runs(name, limit=RUNS_READ) if hasattr(sched, "runs") else None
        except (ValueError, KeyError, OSError):
            continue
        row = watch_of(shown, runs=runs, now=now)
        if row:
            rows.append(row)
    return sorted(rows, key=lambda r: (not r["overdue"], -r["overdue_s"], r["name"]))


def overdue_by_session(
    *, scheduler=None, now: datetime | None = None
) -> dict[str, list[str]]:
    """``{session: [overdue watch names]}`` for the roster's mark (#373); ``{}`` when
    whenthen is not installed or cannot be read, since a mark must never cost the roster.
    """
    try:
        out: dict[str, list[str]] = {}
        for row in listed_watches(scheduler=scheduler, now=now):
            if row.get("overdue"):
                out.setdefault(row["session"], []).append(row["name"])
        return out
    except Exception:  # noqa: BLE001 -- a decoration never fails the roster
        return {}


#: What a compacted session is told about the timers a compaction may have lost (#373).
COMPACT_REMINDER = (
    "A compaction can lose timers this session armed itself (CronCreate, /loop, a "
    "Monitor): re-arm any you still need, and keep recurring work as `crowsnest "
    "standing add` instead."
)


def compact_note(session: str, *, scheduler=None, now: datetime | None = None) -> str:
    """What a ``SessionStart`` hook on ``compact`` tells ``session``: its standing watches
    (which survive a compaction) and :data:`COMPACT_REMINDER`; ``""`` when it has none
    or whenthen cannot be read, so a session without watches is told nothing.
    """
    try:
        rows = listed_watches(session=session, scheduler=scheduler, now=now)
    except Exception:  # noqa: BLE001 -- a hook may not fail the session
        return ""
    if not rows:
        return ""
    lines = ["Your standing watches (whenthen; they survived this compaction):"]
    for r in rows:
        late = " OVERDUE" if r.get("overdue") else ""
        lines.append(f"- {r['name']}: {r.get('when') or ''}{late}".rstrip())
    return "\n".join([*lines, COMPACT_REMINDER])


#: A tick refused (exit 2: the session waits on its person) is tried again this many
#: times within its period, so a watch is not lost for a whole period (#373).
TICK_RETRIES = 2

#: The exit code a tick is retried on: ``crowsnest tell`` exits 2 when it was refused and
#: sent nothing (the session waiting on its person, not found). Any other failure may
#: come after the message went out, so it is not retried: a retry would send it twice
#: (#547). whenthen's ``retry_on`` (addaix/whenthen#102) also leaves a timeout alone.
TICK_RETRY_ON = "2"

#: The longest wait before such a retry; a short period waits a third of itself instead.
TICK_RETRY_AFTER_S = 600

_PERIOD = re.compile(r"^\s*(\d+)\s*([smhdw])\s*$")
_UNIT_S = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def retry_after(every: str) -> str | None:
    """How long a refused tick waits before its retry: a third of the period, at most
    :data:`TICK_RETRY_AFTER_S` and at least a minute; ``None`` when ``every`` is not a
    plain period (then no retry is asked for).

    >>> retry_after('30m'), retry_after('5m'), retry_after('2h'), retry_after('1m'), retry_after('x')
    ('600s', '100s', '600s', None, None)
    """
    m = _PERIOD.match(every or "")
    if not m:
        return None
    period = int(m.group(1)) * _UNIT_S[m.group(2)]
    wait = min(TICK_RETRY_AFTER_S, period // 3)
    return f"{wait}s" if wait >= 60 else None


def _check_not_anothers(sched, name: str, session: str, *, home: str = "") -> None:
    """Refuse when job ``name`` exists and is not ``session``'s watch: two session names
    can slug to one job name (``Burn TW/addaix``, ``burn-tw-addaix``), and ``--replace``
    would then overwrite the other session's watch (#373). The same name in two Claude
    Code homes (two accounts) is two sessions: when both watches pin a home and the
    homes differ, it is refused too (#547)."""
    try:
        shown = sched.show(name)
    except (ValueError, KeyError, OSError):
        return  # no such job: nothing to overwrite
    watch = watch_of(shown)
    if watch is None:
        raise ValueError(
            f"{name!r} is a whenthen job but not a standing watch: not touching it"
        )
    if watch.get("session") != session:
        raise ValueError(
            f"{name!r} is {watch.get('session')!r}'s standing watch, and {session!r} "
            "slugs to the same name: give this one a --label"
        )
    task = (shown.get("job") or {}).get("task") or {}
    theirs = home_of(task.get("argv") or [])
    if home and theirs and Path(theirs).expanduser() != Path(home).expanduser():
        raise ValueError(
            f"{name!r} is the standing watch of {session!r} in another home ({theirs}): "
            "give this one a --label"
        )


def add(
    session: str,
    text: str,
    *,
    every: str,
    label: str = "",
    home: str = "",
    replace: bool = False,
    dry_run: bool = False,
    scheduler=None,
    binary: str = "crowsnest",
) -> dict:
    """Keep a standing watch: tell ``session`` ``text`` every ``every`` (``30m``, ``2h``).

    Returns whenthen's answer (its ``echo`` line says when it next fires; its
    ``warnings`` say when nothing will run it) plus ``name`` and ``session``. ``home``
    is the session's Claude Code home, pinned into each tick. ``replace`` overwrites a
    watch of the same name, never another session's (:func:`_check_not_anothers`);
    ``dry_run`` checks and stores nothing. A refused tick (exit 2, nothing sent) is
    retried within its period (:data:`TICK_RETRIES`, :func:`retry_after` apart); any other
    failure is not, since the message may have gone (:data:`TICK_RETRY_ON`). ``binary`` is
    the program each tick runs (:func:`lasting_program` finds one that stays); the answer's
    ``warnings`` also carry :func:`job_notes`.
    """
    from crowsnest.switchboard import MAX_TEXT

    if not text.strip():
        raise ValueError("a standing watch needs the text to send at each tick")
    if len(text) > MAX_TEXT:
        raise ValueError(f"the text is {len(text)} characters; a tick carries {MAX_TEXT}")
    if session.startswith("-"):
        # a bare positional that starts with '-' is read as an option on every tick, and
        # `target_of` could not read it back: the watch would fail, and be unlistable (#403)
        raise ValueError(f"a session name cannot start with '-': {session!r}")
    name = job_name(session, label)
    sched = scheduler or dflt_scheduler()
    _check_not_anothers(sched, name, session, home=str(home or ""))
    wait = retry_after(every)
    out = sched.add(
        name,
        command=shlex.join(tell_argv(session, text, home=home, binary=binary)),
        every=every,
        overlap="skip",
        **(
            {"retry": TICK_RETRIES, "retry_after": wait, "retry_on": TICK_RETRY_ON}
            if wait
            else {}
        ),
        replace=replace,
        dry_run=dry_run,
    )
    warnings = [*(out.get("warnings") or []), *job_notes(binary, sched)]
    return {**out, "name": name, "session": session, "warnings": warnings}


def remove(name: str, *, scheduler=None) -> dict:
    """Stop a standing watch (whenthen keeps its definition aside)."""
    sched = scheduler or dflt_scheduler()
    if watch_of(sched.show(name)) is None:
        raise ValueError(f"{name!r} is a whenthen job but not a standing watch")
    return sched.rm(name)
