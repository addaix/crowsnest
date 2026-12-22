"""Scheduled sessions: a named session started on a calendar, by whenthen (#225).

Some recurring work needs an agent, not a command: a weekly review round, say. whenthen
(the fleet's durable scheduler) owns *when*: one launchd or cron clock, run records,
catch-up after sleep. crowsnest owns *what a run is*: a ``crowsnest spawn NAME --scheduled``
command, which

- names each run ``NAME-YYYYMMDD-HHMM`` (:func:`run_name`), so runs never collide and the
  roster shows which run is which;
- starts nothing (exit :data:`EX_SKIPPED`, so whenthen records the run as failed and it
  shows) while an earlier run of the same schedule is still at work or waiting on its
  person, or while :data:`MAX_LIVE` runs of it are open at all (:func:`blocked`). An
  earlier run that finished and sits idle does not block the next: a Claude Code
  session never exits on its own, and the schedule must not stop after its first run;
- carries what was decided when the schedule was made: the account (``--home``) and the
  permission mode, since a scheduled run has neither a ``CLAUDE_CONFIG_DIR`` nor a
  spawning session to inherit them from. The machine's own cap (``guard.gate``, exit 75)
  still applies on top.

A run is found afterwards as a roster row named ``NAME-...``, by its whenthen run record
(``whenthen runs schedule-NAME``, whose log holds the spawn's printed row), and by
:func:`schedules`, which lists each schedule with its last run and its open runs.

Seam: ``scheduler=``, the same whenthen-shaped object as :mod:`crowsnest.standing`.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime

from crowsnest.standing import (
    crowsnest_args,
    dflt_scheduler,
    job_notes,
    job_rows,
    last_ok,
    period_of,
    slug,
)

#: The prefix of the whenthen jobs :func:`add` names.
PREFIX = "schedule-"

#: How long a run's command may take: spawn waits for the session to register.
TIMEOUT = "15m"

#: How long a scheduled spawn waits for its session to register: a cold start from
#: launchd (a new tmux server, MCP servers) takes longer than an interactive one.
SCHEDULED_WAIT = 180.0

#: Open runs of one schedule past which no new run starts, idle ones included.
MAX_LIVE = 2

#: The exit of a run that started nothing: non-zero, so whenthen records it as failed.
EX_SKIPPED = 79

#: Session statuses that are not "finished and waiting for its next instruction".
_AT_WORK = frozenset({"busy", "shell", "waiting"})

_STAMP = "%Y%m%d-%H%M"
_RUN = re.compile(r"-\d{8}-\d{4}$")

_SCHEDULERS = "scheduled sessions"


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


def _field(session, key: str) -> str:
    if isinstance(session, Mapping):
        return str(session.get(key) or "")
    return str(getattr(session, key, "") or "")


def open_runs(name: str, sessions: Iterable) -> list[dict]:
    """The live sessions that are runs of ``name``: ``[{label, status}]``."""
    return [
        {"label": _field(s, "label"), "status": _field(s, "status")}
        for s in sessions
        if is_run_of(_field(s, "label"), name)
    ]


def blocked(name: str, sessions: Iterable, *, max_live: int = MAX_LIVE) -> str | None:
    """Why no new run of ``name`` should start now, or ``None``.

    >>> s = lambda label, status: {'label': label, 'status': status}
    >>> blocked('w', [s('w-20261130-0900', 'idle')]) is None
    True
    >>> blocked('w', [s('w-20261130-0900', 'waiting')])
    'w-20261130-0900, an earlier run of w, is still waiting'
    >>> blocked('w', [s('w-20261123-0900', 'idle'), s('w-20261130-0900', 'idle')])
    '2 runs of w are still open (w-20261123-0900, w-20261130-0900); close the finished ones'
    """
    runs = open_runs(name, sessions)
    for run in runs:
        if run["status"] in _AT_WORK:
            return f"{run['label']}, an earlier run of {name}, is still {run['status']}"
    if len(runs) >= max_live:
        labels = ", ".join(r["label"] for r in runs)
        return f"{len(runs)} runs of {name} are still open ({labels}); close the finished ones"
    return None


def job_name(name: str) -> str:
    """The whenthen job of schedule ``name``; an existing job name is kept as it is.

    >>> job_name('Weekly Review')
    'schedule-weekly-review'
    >>> job_name('schedule-weekly-review')
    'schedule-weekly-review'
    """
    if name.startswith(PREFIX):
        return name
    key = slug(name)
    if not key:
        raise ValueError(f"cannot make a job name from {name!r}")
    if len(PREFIX + key) > 80:
        raise ValueError(f"{name!r} is too long to name a schedule")
    return PREFIX + key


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
    permission_mode: str | None = None,
    model: str | None = None,
    effort: str = "",
    add_dirs: str = "",
    max_live: int = 0,
    for_app: str = "",
    owner_asked: str = "",
    binary: str = "crowsnest",
) -> list[str]:
    """The command one run executes. Values are joined to their flags. ``max_live`` (0:
    :data:`MAX_LIVE`) is how many runs may be open at once (#375).

    >>> spawn_argv('weekly-review', cwd='/w', prompt='-review', home='/h',
    ...            permission_mode='')  # doctest: +NORMALIZE_WHITESPACE
    ['crowsnest', 'spawn', 'weekly-review', '--scheduled', '--cwd=/w', '--home=/h',
     '--permission-mode=', '--prompt=-review']
    """
    argv = [binary, "spawn", name, "--scheduled", f"--cwd={cwd}"]
    if home:
        argv.append(f"--home={home}")
    if permission_mode is not None:
        argv.append(f"--permission-mode={permission_mode}")
    if model is not None:
        argv.append(f"--model={model}")
    if effort:
        argv.append(f"--effort={effort}")
    if add_dirs:
        argv.append(f"--add-dirs={add_dirs}")
    if max_live:
        argv.append(f"--max-live={max_live}")
    if for_app.strip():
        argv.append(f"--for-app={for_app.strip()}")
    if owner_asked.strip():
        argv.append(f"--owner-asked={owner_asked.strip()}")
    return [*argv, f"--prompt={prompt}"]


def _value(args: Sequence[str], flag: str) -> str | None:
    """The value of ``--flag=value`` (or ``--flag value``) in ``args``, else ``None``."""
    for i, arg in enumerate(args):
        if arg.startswith(flag + "="):
            return arg[len(flag) + 1 :]
        if arg == flag and i + 1 < len(args):
            return args[i + 1]
    return None


def target_of(argv: Sequence[str]) -> str | None:
    """The schedule a ``crowsnest spawn NAME --scheduled`` command line runs, else ``None``.

    >>> target_of(['/bin/crowsnest', 'spawn', 'w', '--scheduled', '--cwd=/x'])
    'w'
    >>> target_of(['/bin/crowsnest', 'spawn', 'w', '--cwd=/x']) is None
    True
    """
    args = crowsnest_args(argv)
    if not args or len(args) < 2 or args[0] != "spawn" or "--scheduled" not in args:
        return None
    return None if args[1].startswith("-") else args[1]


def add(
    name: str,
    *,
    cwd: str,
    prompt: str,
    every: str = "",
    cron: str = "",
    home: str = "",
    permission_mode: str | None = None,
    model: str | None = None,
    effort: str = "",
    add_dirs: str = "",
    confirmed_by: str = "",
    max_live: int = 0,
    for_app: str = "",
    owner_asked: str = "",
    replace: bool = False,
    dry_run: bool = False,
    scheduler=None,
    binary: str = "crowsnest",
) -> dict:
    """Start session ``name`` in ``cwd`` with ``prompt`` every ``every`` (or on ``cron``).
    ``max_live`` (0: :data:`MAX_LIVE`) caps the runs open at once.

    A schedule starts an agent unattended, so a real one (not ``dry_run``) needs
    ``confirmed_by``: who asked for it. Returns whenthen's answer (``echo``,
    ``warnings``, with :func:`crowsnest.standing.job_notes`) plus ``name`` and ``job``.
    """
    check_name(name)
    if bool(every) == bool(cron):
        raise ValueError("say when: exactly one of --every (1w, 1d) or --cron")
    if not prompt.strip():
        raise ValueError("a scheduled session needs its prompt")
    if max_live < 0:
        raise ValueError(f"--max-live is a count of open runs, not {max_live}")
    if not dry_run and not confirmed_by.strip():
        raise ValueError(
            "a schedule starts an agent unattended: say who asked for it with "
            "--confirmed-by <who> (try --dry-run first)"
        )
    argv = spawn_argv(
        name,
        cwd=cwd,
        prompt=prompt,
        home=home,
        permission_mode=permission_mode,
        model=model,
        effort=effort,
        add_dirs=add_dirs,
        max_live=max_live,
        for_app=for_app,
        owner_asked=owner_asked,
        binary=binary,
    )
    job = job_name(name)
    when = {"every": every} if every else {"cron": cron}
    sched = scheduler or dflt_scheduler(_SCHEDULERS)
    out = sched.add(
        job,
        command=shlex.join(argv),
        **when,
        overlap="skip",
        timeout=TIMEOUT,
        confirmed_by=confirmed_by.strip() or None,
        source="crowsnest schedule add",
        replace=replace,
        dry_run=dry_run,
    )
    warnings = [*(out.get("warnings") or []), *job_notes(binary, sched)]
    return {**out, "name": name, "job": job, "warnings": warnings}


def schedule_of(
    shown: Mapping,
    *,
    runs: Sequence[Mapping] | None = None,
    sessions_of: Callable[[str | None], Iterable] = lambda home: (),
) -> dict | None:
    """A schedule's row from whenthen's ``show`` of one job, or ``None`` if not one.

    ``sessions_of(home)`` gives the live sessions of the home the schedule runs in
    (``None``: the default one), for the row's ``open_runs``.
    """
    job = shown.get("job") or {}
    task = job.get("task") or {}
    argv = task.get("argv") or [] if task.get("kind") == "command" else []
    name = target_of(argv)
    if name is None:
        return None
    args = crowsnest_args(argv) or []
    home = _value(args, "--home")
    cap = _value(args, "--max-live")
    runs = list(shown.get("runs") or []) if runs is None else list(runs)
    newest = runs[0] if runs else {}
    ok_at = last_ok(runs)
    period = period_of(job.get("trigger") or {})
    return {
        "name": name,
        "job": job.get("name") or shown.get("name"),
        "home": home,
        "when": shown.get("when"),
        "period_s": int(period.total_seconds()) if period else None,
        "state": shown.get("state"),
        "next": shown.get("next"),
        "last_status": newest.get("status"),
        "last_at": newest.get("started_at") or newest.get("scheduled_for"),
        "last_ok_at": ok_at.isoformat(timespec="seconds") if ok_at else None,
        "open_runs": open_runs(name, sessions_of(home)),
        "max_live": int(cap) if cap and cap.isdigit() and int(cap) else MAX_LIVE,
    }


def schedules(
    *,
    scheduler=None,
    sessions_of: Callable[[str | None], Iterable] = lambda home: (),
) -> list[dict]:
    """Every scheduled session whenthen keeps on this machine, by name."""
    seen: dict = {}

    def cached(home):
        if home not in seen:
            seen[home] = list(sessions_of(home))
        return seen[home]

    rows = job_rows(
        scheduler or dflt_scheduler(_SCHEDULERS),
        lambda shown, runs: schedule_of(shown, runs=runs, sessions_of=cached),
    )
    return sorted(rows, key=lambda r: r["name"])


def remove(name: str, *, scheduler=None) -> dict:
    """Stop schedule ``name`` (or its job, ``schedule-NAME``); whenthen keeps it aside."""
    sched = scheduler or dflt_scheduler(_SCHEDULERS)
    job = job_name(name)
    if schedule_of(sched.show(job)) is None:
        raise ValueError(f"{job!r} is a whenthen job but not a scheduled session")
    return sched.rm(job)
