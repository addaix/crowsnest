"""Scheduled sessions: a named session started on a calendar, by whenthen (#225).

Some recurring work needs an agent, not a command: a weekly review round, say. whenthen
(the fleet's durable scheduler) owns *when*: one launchd or cron clock, run records,
catch-up after sleep. crowsnest owns *what a run is*: a ``crowsnest spawn NAME --scheduled``
command, which

- names each run ``NAME-YYYYMMDD-HHMM`` (:func:`run_name`), so runs never collide and the
  roster shows which run is which;
- starts nothing while an earlier run of the same schedule is still live
  (:func:`live_run`), and says so in the run's log: one live run per schedule is the
  cap, and the machine's own cap (``guard.gate``, exit 75) still applies on top;
- pins the account (``--home``): a scheduled run has no ``CLAUDE_CONFIG_DIR``.

A run is found afterwards as a roster row named ``NAME-...``, by its whenthen run record
(``whenthen runs schedule-NAME``, whose log holds the spawn's printed row), and by
:func:`schedules`, which lists each schedule with its last run and its live run.

Seam: ``scheduler=``, the same whenthen-shaped object as :mod:`crowsnest.standing`.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import PurePath

from crowsnest.standing import RUNS_READ, dflt_scheduler, last_ok, period_of

#: The prefix of the whenthen jobs :func:`add` names.
PREFIX = "schedule-"

#: How long a run's command may take: spawn waits for the session to register.
TIMEOUT = "15m"

_STAMP = "%Y%m%d-%H%M"
_RUN = re.compile(r"-\d{8}-\d{4}$")
_UNSAFE = re.compile(r"[^a-z0-9._-]+")


def run_name(name: str, *, now: datetime | None = None) -> str:
    """The name of one run of schedule ``name``, stamped with the local time.

    >>> run_name('weekly-review', now=datetime(2026, 12, 7, 9, 0))
    'weekly-review-20261207-0900'
    """
    return f"{name}-{(now or datetime.now().astimezone()).strftime(_STAMP)}"


def is_run_of(label: str, name: str) -> bool:
    """Whether a session label is a run of schedule ``name`` (or the bare name itself).

    >>> is_run_of('weekly-review-20261207-0900', 'weekly-review')
    True
    >>> is_run_of('weekly-review', 'weekly-review')
    True
    >>> is_run_of('weekly-review-notes', 'weekly-review')
    False
    >>> is_run_of('weekly-20261207-0900', 'weekly-review')
    False
    """
    if label == name:
        return True
    return label.startswith(name) and bool(_RUN.fullmatch(label[len(name) :]))


def live_run(name: str, sessions: Iterable) -> str | None:
    """The label of a live session that is a run of ``name``, else ``None``."""
    for session in sessions:
        label = getattr(session, "label", None) or session.get("label", "")
        if is_run_of(label, name):
            return label
    return None


def job_name(name: str) -> str:
    """The whenthen job of schedule ``name``.

    >>> job_name('Weekly Review')
    'schedule-weekly-review'
    """
    slug = _UNSAFE.sub("-", name.strip().lower()).strip("-._")
    if not slug:
        raise ValueError(f"cannot make a job name from {name!r}")
    return (PREFIX + slug)[:80].rstrip("-._")


def check_name(name: str) -> str:
    """``name`` if a run name built from it can be a session name and read back.

    >>> check_name('weekly-review')
    'weekly-review'
    """
    if not name.strip() or name != name.strip() or name.startswith("-"):
        raise ValueError(f"{name!r} cannot name a schedule")
    if _RUN.search(name):
        raise ValueError(f"{name!r} already ends like a run's stamp; pick another name")
    return name


def spawn_argv(
    name: str,
    *,
    cwd: str,
    prompt: str,
    home: str = "",
    model: str | None = None,
    effort: str = "",
    add_dirs: str = "",
    binary: str = "crowsnest",
) -> list[str]:
    """The command one run executes. Values are joined to their flags.

    >>> spawn_argv('weekly-review', cwd='/w', prompt='-review', home='/h')
    ... # doctest: +NORMALIZE_WHITESPACE
    ['crowsnest', 'spawn', 'weekly-review', '--scheduled', '--cwd=/w', '--home=/h',
     '--prompt=-review']
    """
    argv = [binary, "spawn", name, "--scheduled", f"--cwd={cwd}"]
    if home:
        argv.append(f"--home={home}")
    if model is not None:
        argv.append(f"--model={model}")
    if effort:
        argv.append(f"--effort={effort}")
    if add_dirs:
        argv.append(f"--add-dirs={add_dirs}")
    return [*argv, f"--prompt={prompt}"]


def target_of(argv: Sequence[str]) -> str | None:
    """The schedule a ``crowsnest spawn NAME --scheduled`` command line runs, else ``None``.

    >>> target_of(['/bin/crowsnest', 'spawn', 'w', '--scheduled', '--cwd=/x'])
    'w'
    >>> target_of(['/bin/crowsnest', 'spawn', 'w', '--cwd=/x']) is None
    True
    """
    argv = [str(a) for a in argv]
    if len(argv) > 2 and argv[1:3] == ["-m", "crowsnest"]:
        argv = ["crowsnest", *argv[3:]]
    if len(argv) < 3 or PurePath(argv[0]).stem.lower() != "crowsnest":
        return None
    if argv[1] != "spawn" or "--scheduled" not in argv or argv[2].startswith("-"):
        return None
    return argv[2]


def add(
    name: str,
    *,
    cwd: str,
    prompt: str,
    every: str = "",
    cron: str = "",
    home: str = "",
    model: str | None = None,
    effort: str = "",
    add_dirs: str = "",
    replace: bool = False,
    dry_run: bool = False,
    scheduler=None,
    binary: str = "crowsnest",
) -> dict:
    """Start session ``name`` in ``cwd`` with ``prompt`` every ``every`` (or on ``cron``).

    Returns whenthen's answer (``echo``, ``warnings``) plus ``name`` and ``job``.
    """
    check_name(name)
    if bool(every) == bool(cron):
        raise ValueError("say when: exactly one of --every (1w, 1d) or --cron")
    if not prompt.strip():
        raise ValueError("a scheduled session needs its prompt")
    argv = spawn_argv(
        name,
        cwd=cwd,
        prompt=prompt,
        home=home,
        model=model,
        effort=effort,
        add_dirs=add_dirs,
        binary=binary,
    )
    job = job_name(name)
    when = {"every": every} if every else {"cron": cron}
    sched = scheduler or dflt_scheduler()
    out = sched.add(
        job,
        command=shlex.join(argv),
        **when,
        overlap="skip",
        timeout=TIMEOUT,
        replace=replace,
        dry_run=dry_run,
    )
    return {**out, "name": name, "job": job}


def schedule_of(
    shown: Mapping, *, runs: Sequence[Mapping] | None = None, sessions: Iterable = ()
) -> dict | None:
    """A schedule's row from whenthen's ``show`` of one job, or ``None`` if not one."""
    job = shown.get("job") or {}
    task = job.get("task") or {}
    name = target_of(task.get("argv") or []) if task.get("kind") == "command" else None
    if name is None:
        return None
    runs = list(shown.get("runs") or []) if runs is None else list(runs)
    newest = runs[0] if runs else {}
    ok_at = last_ok(runs)
    period = period_of(job.get("trigger") or {})
    return {
        "name": name,
        "job": job.get("name") or shown.get("name"),
        "when": shown.get("when"),
        "period_s": int(period.total_seconds()) if period else None,
        "state": shown.get("state"),
        "next": shown.get("next"),
        "last_status": newest.get("status"),
        "last_at": newest.get("started_at") or newest.get("scheduled_for"),
        "last_ok_at": ok_at.isoformat(timespec="seconds") if ok_at else None,
        "live_run": live_run(name, sessions),
    }


def schedules(*, scheduler=None, sessions: Iterable = ()) -> list[dict]:
    """Every scheduled session whenthen keeps on this machine, by name.

    ``sessions`` (the live ones) fills each row's ``live_run``. A job that cannot be read
    is skipped.
    """
    sched = scheduler or dflt_scheduler()
    sessions = list(sessions)
    rows = []
    for summary in sched.ls():
        job = summary.get("name")
        if not job or "error" in summary:
            continue
        try:
            shown = sched.show(job)
            runs = sched.runs(job, limit=RUNS_READ) if hasattr(sched, "runs") else None
        except (ValueError, KeyError, OSError):
            continue
        row = schedule_of(shown, runs=runs, sessions=sessions)
        if row:
            rows.append(row)
    return sorted(rows, key=lambda r: r["name"])


def remove(job: str, *, scheduler=None) -> dict:
    """Stop a schedule (``job`` as :func:`schedules` lists it); whenthen keeps it aside."""
    sched = scheduler or dflt_scheduler()
    if schedule_of(sched.show(job)) is None:
        raise ValueError(f"{job!r} is a whenthen job but not a scheduled session")
    return sched.rm(job)
