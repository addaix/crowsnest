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

Seam: ``scheduler=``, an object with whenthen's ``add``/``ls``/``show``/``rm`` functions
(default: the ``whenthen`` module, imported only when used; the ``schedule`` extra).
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import PurePath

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


def dflt_scheduler():
    """The ``whenthen`` module, or an error saying how to get it."""
    try:
        import whenthen
    except ImportError as exc:
        raise ValueError(
            "standing watches are kept by whenthen, which is not installed here: "
            "pip install 'crowsnest[schedule]' (or whenthen)"
        ) from exc
    return whenthen


def job_name(session: str, label: str = "") -> str:
    """The whenthen job name of a session's standing watch.

    >>> job_name('cn-mac')
    'standing-cn-mac'
    >>> job_name('Burn TW/addaix', 'queue scan')
    'standing-burn-tw-addaix-queue-scan'
    """
    parts = [session, label] if label else [session]
    slug = "-".join(_UNSAFE.sub("-", p.strip().lower()).strip("-._") for p in parts)
    if not slug.strip("-"):
        raise ValueError(f"cannot make a job name from session {session!r}")
    return (PREFIX + slug)[:80].rstrip("-._")


def tell_argv(session: str, text: str, *, binary: str = "crowsnest") -> list[str]:
    """The command a watch runs at each tick.

    >>> tell_argv('cn-mac', 'scan the queue')  # doctest: +NORMALIZE_WHITESPACE
    ['crowsnest', 'tell', 'cn-mac', '--exact', '--busy-ok',
     '--sender', 'a standing watch (whenthen)', '--text', 'scan the queue']
    """
    return [
        binary,
        "tell",
        session,
        "--exact",
        "--busy-ok",
        "--sender",
        SENDER,
        "--text",
        text,
    ]


def target_of(argv: Sequence[str]) -> str | None:
    """The session a ``crowsnest tell`` command line addresses, else ``None``.

    >>> target_of(['/usr/local/bin/crowsnest', 'tell', 'cn-mac', '--text', 'hi'])
    'cn-mac'
    >>> target_of(['crowsnest', 'tell', '--busy-ok', 'cn-mac', '--text', 'hi'])
    'cn-mac'
    >>> target_of(['crowsnest', 'roster']) is None
    True
    """
    if len(argv) < 3 or PurePath(str(argv[0])).name != "crowsnest" or argv[1] != "tell":
        return None
    takes_value = {"--text", "--sender", "--home"}
    rest = iter(argv[2:])
    for arg in rest:
        if arg in takes_value:
            next(rest, None)
        elif not str(arg).startswith("-"):
            return str(arg)
    return None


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


def watch_of(shown: Mapping, *, now: datetime | None = None) -> dict | None:
    """A watch's row from whenthen's ``show`` of one job, or ``None`` if not a watch."""
    job = shown.get("job") or {}
    task = job.get("task") or {}
    target = target_of(task.get("argv") or []) if task.get("kind") == "command" else None
    if target is None:
        return None
    runs = shown.get("runs") or []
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

    ``session`` keeps only the watches addressed to that name.
    """
    sched = scheduler or dflt_scheduler()
    rows = []
    for summary in sched.ls():
        name = summary.get("name")
        if not name or "error" in summary:
            continue
        row = watch_of(sched.show(name), now=now)
        if row and (session is None or row["session"] == session):
            rows.append(row)
    return sorted(rows, key=lambda r: (not r["overdue"], -r["overdue_s"], r["name"]))


def add(
    session: str,
    text: str,
    *,
    every: str,
    label: str = "",
    replace: bool = False,
    dry_run: bool = False,
    scheduler=None,
    binary: str = "crowsnest",
) -> dict:
    """Keep a standing watch: tell ``session`` ``text`` every ``every`` (``30m``, ``2h``).

    Returns whenthen's answer (its ``echo`` line says when it next fires) plus ``name``
    and ``session``. ``replace`` overwrites a watch of the same name; ``dry_run`` checks
    and stores nothing.
    """
    if not text.strip():
        raise ValueError("a standing watch needs the text to send at each tick")
    name = job_name(session, label)
    sched = scheduler or dflt_scheduler()
    out = sched.add(
        name,
        command=shlex.join(tell_argv(session, text, binary=binary)),
        every=every,
        overlap="skip",
        replace=replace,
        dry_run=dry_run,
    )
    return {**out, "name": name, "session": session}


def remove(name: str, *, scheduler=None) -> dict:
    """Stop a standing watch (whenthen keeps its definition aside)."""
    sched = scheduler or dflt_scheduler()
    if watch_of(sched.show(name)) is None:
        raise ValueError(f"{name!r} is a whenthen job but not a standing watch")
    return sched.rm(name)
