"""Sessions that vanished without crowsnest closing them (#646).

The guard's OOM tiers make the kernel kill every unprotected Claude session before an
ordinary process. That is the intent when the sessions themselves fill memory; when an
outside process does, the kernel's OOM killer can take every session in minutes, and the
next tick would just count fewer of them.

So each guard tick remembers every session it saw in the last :data:`WINDOW_S`
(``data_dir()/guard/seen.json``). A remembered session is *gone* when it is no longer
live, in a home this tick read, crowsnest did not close it (``reaped.jsonl``) and its
registry file is still there under the same id (:func:`registry_left`): a clean exit,
a ``/exit`` or crowsnest's SIGTERM removes that file, a kill leaves it. So does closing
its terminal: measured on 2026-12-21 with Claude Code 2.1.353 on Linux, a ``tmux
kill-session`` (SIGHUP) removed the file, so closing panes is never a collapse. A kill
leaves it only until the next session starts: measured the same day, starting a new
session removed a SIGKILLed session's file within seconds. So where the file is gone, the
kernel's log is asked for its own record of killing that pid since the session was last
seen (:func:`kernel_kills`, Linux, #687); a kill it does not hold (a person's ``kill
-9``) before any start still reads as a clean exit, never a false alarm. When the gone
are more than :data:`COLLAPSE_SHARE` of the sessions seen in the window (at least
:data:`COLLAPSE_MIN` of those), the tick names the ones not yet told, with their
``claude --resume`` lines, and pushes once. A collapse spread over several ticks still
counts, since the window holds them all; after a push, another needs a collapse of its
own among the sessions gone since (:func:`collapse`). The state is written, with the
told ones marked, *before* the push: a state that cannot be written pushes nothing, so a
full disk never repeats the push every tick. A push that fails is tried again at the
next tick, within the window.

A guard that did not tick for a while (a long memory thrash) still compares: a state up
to :data:`SILENT_LIMIT_S` old keeps the sessions of its own last window, so a collapse
during the silence is seen at the first tick after it (#668). A live session whose pid
another process has taken, proven by a different kernel start time (Linux only:
:func:`pid_reused`), is not counted live: a dead session's registry file whose pid
another ``claude`` took is not that session alive. Anything short of that proof counts
it live, as before. When the machine started after the lost sessions were last seen
(:func:`machine_started`), the push says so: a restart ended them, not the OOM killer.

Everything is a seam of :func:`check`: ``state_path``, ``homes`` (the homes this tick
read), ``left`` (whether a session's registry file was left behind), ``killed`` (the pids
the kernel killed since a time), ``booted`` (when the machine started), ``closed`` (the ids
crowsnest closed since a time), ``resume_of`` (a lost session's resume line), ``notify``
and ``now``.

>>> COLLAPSE_SHARE, COLLAPSE_MIN, WINDOW_S
(0.5, 4, 1800.0)
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any

#: More than this share of the window's sessions gone unexplained is a collapse.
COLLAPSE_SHARE = 0.5
#: Fewer sessions than this in the window is never a collapse: two of three closing is a
#: person tidying up.
COLLAPSE_MIN = 4
#: How long a session seen is remembered, in seconds; a state older than this, from a
#: guard that did not tick, is a fresh start rather than a comparison.
WINDOW_S = 1800.0
#: How old a saved state may be and still be compared (#668): a guard silent this long
#: (ticks skipped in a memory thrash) still sees the sessions it last saw; an older one
#: is a fresh start. Bounded because *gone* needs a registry file left behind, and a
#: crash days ago is not today's collapse.
SILENT_LIMIT_S = 6 * 3600.0
#: How far ahead of this tick's clock a saved time may be (a clock set back) and still
#: be kept.
CLOCK_SLACK_S = 60.0
#: How many lost sessions a push names; the tick's result names them all.
PUSH_NAMES = 12
#: ntfy shows about 4 KB.
PUSH_CHARS = 3800


def home_of(row: Mapping) -> str:
    """The account home a session's record belongs to, from its transcript's path
    (``<home>/projects/<project>/<id>.jsonl``); ``''`` when it has none.

    >>> home_of({'transcript': '/h/.claude-iq/projects/p/abc.jsonl'})
    '/h/.claude-iq'
    >>> home_of({'transcript': ''})
    ''
    """
    text = str(row.get("transcript") or "")
    parents = PurePath(text).parents
    return parents[2].as_posix() if text and len(parents) > 2 else ""


def registry_left(row: Mapping) -> bool:
    """Whether the session's registry file (``<home>/sessions/<pid>.json``) is still
    there under its id: Claude Code removes it on a clean exit and on SIGTERM, so a file
    left behind by a dead process is a kill (the OOM killer's, or a crash).

    >>> registry_left({'transcript': '/nonexistent/projects/p/a.jsonl', 'pid': 1,
    ...                'session_id': 'a'})
    False
    """
    home = home_of(row)
    if not home:
        return False
    try:
        rec = json.loads(
            (Path(home) / "sessions" / f"{int(row.get('pid') or 0)}.json").read_text(
                encoding="utf-8"
            )
        )
    except (OSError, ValueError, TypeError):
        return False
    return isinstance(rec, dict) and rec.get("sessionId") == row.get("session_id")


#: The kernel's line for a process its OOM killer ended, as ``journalctl -o short-unix``
#: prints it; a memory limit of a cgroup writes the same words.
_KERNEL_KILL = re.compile(r"^(\d+(?:\.\d+)?) .*\bKilled process (\d+) ")
#: How long the kernel's log may take to read.
JOURNAL_TIMEOUT_S = 10.0


def kernel_kills(
    since: float,
    *,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    platform: str | None = None,
) -> dict[int, float]:
    """``{pid: when}`` for each process the kernel's OOM killer ended since ``since``
    (epoch seconds), its latest kill of that pid; ``{}`` where there is no such log to
    read (no systemd journal, no right to it, another system)."""
    if (platform or sys.platform) != "linux":
        return {}
    argv = ["journalctl", "-k", "--no-pager", "-q", "-o", "short-unix"]
    try:
        done = run(
            [*argv, "--since", f"@{int(since)}"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=JOURNAL_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    found = (_KERNEL_KILL.match(line) for line in (done.stdout or "").splitlines())
    return {int(m[2]): float(m[1]) for m in found if m}


def machine_started(*, stat: str | Path = "/proc/stat") -> float:
    """When this machine started, in epoch seconds; ``0.0`` where it cannot be told."""
    try:
        if sys.platform == "darwin":
            said = subprocess.run(
                ["sysctl", "-n", "kern.boottime"],
                capture_output=True,
                text=True,
                timeout=JOURNAL_TIMEOUT_S,
                check=False,
            ).stdout
            found = re.search(r"\bsec = (\d+)", said)
        else:
            text = Path(stat).read_text(encoding="utf-8")
            found = re.search(r"^btime (\d+)", text, re.MULTILINE)
    except (OSError, subprocess.SubprocessError):
        return 0.0
    return float(found[1]) if found else 0.0


def _same_process(row: Mapping, live: Iterable[Any]) -> bool:
    """Whether a live session is the row's process under another id (same pid and the
    same recorded start): a session that changed id did not vanish."""
    start = str(row.get("proc_start") or "")
    return bool(start) and any(
        s.pid == row.get("pid") and str(s.proc_start or "") == start for s in live
    )


def collapse(
    window: Mapping[str, Mapping],
    *,
    share: float = COLLAPSE_SHARE,
    least: int = COLLAPSE_MIN,
) -> list[str]:
    """The ids to tell about: the window's ``gone`` sessions not yet ``told``, when the
    gone are more than ``share`` of the window and the window holds at least ``least``;
    else ``[]``. Once some were told, the untold must make a collapse of their own: at
    least ``least`` of them, more than ``share`` of themselves and the sessions not gone.

    >>> w = {str(i): {'gone': i > 1} for i in range(6)}
    >>> collapse(w)
    ['2', '3', '4', '5']
    >>> collapse({str(i): {'gone': i > 2} for i in range(6)})  # half is not more
    []
    >>> collapse({str(i): {'gone': True} for i in range(3)})  # too few
    []
    >>> told = {str(i): {'gone': True, 'told': True} for i in range(6)}
    >>> collapse({**told, 'a': {}, 'b': {'gone': True}})  # one more after a push: wait
    []
    >>> sorted(collapse({**told, **{c: {'gone': True} for c in 'abcd'}, 'e': {}}))
    ['a', 'b', 'c', 'd']
    """
    gone = [sid for sid, row in window.items() if row.get("gone") is True]
    if len(window) < least or len(gone) <= share * len(window):
        return []
    untold = [sid for sid in gone if window[sid].get("told") is not True]
    if len(untold) < len(gone):  # a push went out in this window
        live = len(window) - len(gone)
        if len(untold) < least or len(untold) <= share * (len(untold) + live):
            return []
    return untold


def closed_since(since: float, *, log_path: str | Path | None = None) -> set[str]:
    """The ids of the sessions crowsnest closed (``reaped.jsonl``, ``result: closed``)
    at or after ``since`` (epoch seconds); an unreadable log is none."""
    return set(closed_at(since, log_path=log_path))


def closed_at(since: float, *, log_path: str | Path | None = None) -> dict[str, float]:
    """:func:`closed_since` with when: ``{session id: its last close}`` (epoch seconds)."""
    from datetime import datetime

    from crowsnest.paths import data_dir

    path = Path(log_path) if log_path else data_dir() / "guard" / "reaped.jsonl"
    out: dict[str, float] = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines[-2000:]:
        try:
            row = json.loads(line)
            at = datetime.fromisoformat(str(row.get("at")).replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            continue
        if row.get("result") == "closed" and at.timestamp() >= since - 1:
            sid = str(row.get("session_id"))
            out[sid] = max(at.timestamp(), out.get(sid, 0.0))
    return out


def _we_closed(row: Mapping, closed: Collection[str]) -> bool:
    """Whether crowsnest's close of the row's session ended *this* process of it: a
    session resumed after a close is a new process, and what ends that one is news.
    ``closed`` is ids, or ids to when (:func:`closed_at`)."""
    sid = str(row.get("session_id"))
    if sid not in closed or not isinstance(closed, Mapping):
        return sid in closed
    try:
        return not float(row.get("started_at") or 0) > closed[sid]
    except (TypeError, ValueError):
        return True


def _counted(window: Mapping[str, Mapping]) -> dict[str, Mapping]:
    """The rows a collapse is a share of. A session crowsnest closed counts while a gone
    one was last seen before it: it was there when that one went, so closing it later does
    not turn a few kills into a collapse. One closed first was not.

    Each kill is asked in turn, the earliest first, whether the sessions that were there
    then went: one killed before a clean-up does not hide that all the others were killed
    after it. The sessions gone earlier are part of what is told."""

    def seen(row: Mapping) -> float:
        return float(row.get("last_seen") or 0)

    def there(at: float) -> dict[str, Mapping]:
        return {
            sid: row
            for sid, row in window.items()
            if (row.get("closed") is not True or seen(row) > at)
            and (row.get("gone") is not True or seen(row) >= at)
        }

    gone = {sid: row for sid, row in window.items() if row.get("gone") is True}
    if not gone:
        return {sid: row for sid, row in window.items() if row.get("closed") is not True}
    kills = sorted({seen(row) for row in gone.values()})
    for at in kills:
        rows = there(at)
        if len(rows.keys() & gone.keys()) > COLLAPSE_SHARE * len(rows):
            told = {sid: window[sid] for sid in window if sid in rows or sid in gone}
            if collapse(told):
                return told
    return there(kills[0])


def _session(row: Mapping) -> Any:
    """The session a remembered row was saved from (:class:`LiveSession`)."""
    from crowsnest.registry import LiveSession

    names = {f.name for f in dataclasses.fields(LiveSession)}
    return LiveSession(**{k: v for k, v in row.items() if k in names})


def _resume(row: Mapping) -> str:
    """The resume line of a session the guard saw, from its saved record."""
    from crowsnest.guard import resume_line

    return resume_line(_session(row))


def _for_push(lost: Mapping, row: Mapping) -> dict:
    """An entry of ``lost`` as a push may say it (#768): a name that may be a title made
    from the conversation is left out, of the resume line too. A row with no
    ``name_source`` (saved before it was kept, or an older Claude Code's) says its name."""
    if not row.get("name_source"):
        return dict(lost)
    from crowsnest.guard import public_line

    try:
        session = _session(row)
        resume = public_line(session, lost["resume"])
        return {**lost, "name": session.public_label, "resume": resume}
    except Exception:  # noqa: BLE001 -- a damaged row costs its name, never the alarm
        short = f"claude --resume {lost['session_id']}"
        return {**lost, "name": "", "resume": short}


def utc(at: float) -> str:
    """``at`` (epoch seconds) as a person reads it.

    >>> utc(0)
    '1970-01-01 00:00 UTC'
    """
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(at))


def push_body(
    lost: Sequence[Mapping],
    *,
    gone: int,
    seen: int,
    since: float,
    restarted: float = 0.0,
) -> str:
    """The push: how many vanished in the window, and the resume line of each one not
    told before (the first :data:`PUSH_NAMES`), under :data:`PUSH_CHARS`. ``restarted``:
    when the machine started again, if that is what ended them.

    >>> print(push_body([{'name': 'w1', 'session_id': 'a', 'resume': 'claude --resume a'}],
    ...                 gone=3, seen=5, since=0))
    3 of 5 sessions seen since 1970-01-01 00:00 UTC vanished, not closed by crowsnest (an OOM kill?). Resume:
    w1: claude --resume a
    """
    why = f"the machine restarted at {utc(restarted)}" if restarted else "an OOM kill?"
    head = (
        f"{gone} of {seen} sessions seen since {utc(since)} vanished, not closed by "
        f"crowsnest ({why}). Resume:"
    )
    lines = [head]
    lines += [
        f"{row.get('name') or str(row.get('session_id'))[:8]}: {row.get('resume')}"
        for row in lost[:PUSH_NAMES]
    ]
    if len(lost) > PUSH_NAMES:
        lines.append(
            f"... and {len(lost) - PUSH_NAMES} more: crowsnest guard tick --json"
        )
    return "\n".join(lines)[:PUSH_CHARS]


def _load(path: Path, now: float) -> dict[str, dict]:
    """The window as saved, rows older than :data:`WINDOW_S` dropped; ``{}`` when the
    file is missing, unreadable, or older than :data:`SILENT_LIMIT_S`. A state older than
    the window, from a guard that did not tick, keeps the window it had when saved, so
    its sessions are still compared (#668). A row's age runs from when it was last seen
    or, for one found gone, from when it was found (``gone_at``)."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        at = float(state.get("at") or 0)
        rows = state.get("window") or {}
    except (OSError, ValueError, TypeError, AttributeError, OverflowError):
        return {}
    if not isinstance(rows, dict) or not math.isfinite(at) or now - at > SILENT_LIMIT_S:
        return {}
    since = now - WINDOW_S if now - at <= WINDOW_S else at - WINDOW_S
    out: dict[str, dict] = {}
    for sid, row in rows.items():
        try:
            seen = max(float(row.get("last_seen") or 0), float(row.get("gone_at") or 0))
        except (AttributeError, TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(seen) and since <= seen <= now + CLOCK_SLACK_S:
            out[str(sid)] = row
    return out


#: ``ps -o lstart`` in UTC, which is how Claude Code records a start on macOS.
_LSTART = re.compile(r"[A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2} \d\d:\d\d:\d\d \d{4}")


def _started_differently(pid: int, proc_start: str) -> bool:
    """macOS's :func:`pid_reused`: both starts are ``ps``'s and are not the same."""
    from crowsnest.switchboard import _started_darwin

    recorded = " ".join(str(proc_start).split())
    if not _LSTART.fullmatch(recorded):
        return False
    try:
        now = _started_darwin(int(pid))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return bool(_LSTART.fullmatch(now)) and now != recorded


def pid_reused(pid: int, proc_start: str, *, proc: Path = Path("/proc")) -> bool:
    """Is ``pid`` *proven* to be another process than the one whose record says it
    started at ``proc_start`` (clock ticks since boot on Linux, ``ps``'s start time on
    macOS)? Only when both starts were read in the same form and differ; anything it
    cannot tell (no ``/proc``, another format, an unreadable stat) is ``False``. The
    opposite default to :func:`crowsnest.guard.same_process`, which keeps on doubt: here
    a wrong ``True`` would raise a collapse alarm (#668's review).

    >>> pid_reused(1, '', proc=Path('/nonexistent'))
    False
    """
    if sys.platform == "darwin" and not str(proc_start).isdigit():
        return _started_differently(pid, proc_start)
    if not str(proc_start).isdigit():
        return False
    try:
        stat = (proc / str(int(pid)) / "stat").read_text(errors="replace")
    except (OSError, ValueError):
        return False
    fields = stat.rsplit(")", 1)[-1].split()
    return len(fields) > 19 and fields[19].isdigit() and fields[19] != str(proc_start)


def _own_record(session: Any, reused: Callable[[int, str], bool]) -> bool:
    """Is the live session not proven to have lost its pid to another process (#668)?"""
    try:
        return not reused(int(session.pid), str(session.proc_start or ""))
    except Exception:  # noqa: BLE001 -- cannot tell: count it live, as before
        return True


def _save(path: Path, window: Mapping, now: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps({"at": now, "window": window}, default=str), encoding="utf-8"
    )
    os.replace(tmp, path)


def check(
    sessions: Sequence[Any],
    *,
    homes: Collection[str] | None = None,
    state_path: str | Path | None = None,
    left: Callable[[Mapping], bool] | None = None,
    closed: Callable[[float], Iterable[str]] = closed_at,
    resume_of: Callable[[Mapping], str] = _resume,
    notify: Callable[[str, str], bool] | None = None,
    now: float | None = None,
    reused: Callable[[int, str], bool] = pid_reused,
    killed: Callable[[float], Mapping[int, float]] | None = None,
    booted: Callable[[], float] | None = None,
) -> dict:
    """Fold this tick's live ``sessions`` into the window, and say what vanished:
    ``{"seen", "now", "gone"}`` and, on a collapse, ``lost`` (name, id and resume line of
    each not told before), ``since`` (when the first of the window was last seen),
    ``restarted`` (when the machine started again, if that is what ended them) and
    ``pushed``. ``homes`` are the homes this tick read: a
    remembered session of another home is carried, never counted as gone (``None``:
    every home was read). A state it cannot write is ``error``, and then nothing is
    pushed; it never raises past that. ``reused(pid, proc_start)`` says whether a live
    session's pid is proven to be another process now (default :func:`pid_reused`);
    one that is, is not counted live. ``closed(since)`` are the ids crowsnest closed;
    given with when (a mapping, the default), a session resumed since is not one."""
    from crowsnest.paths import data_dir

    path = Path(state_path) if state_path else data_dir() / "guard" / "seen.json"
    at = time.time() if now is None else now
    left = registry_left if left is None else left
    read = None if homes is None else {PurePath(str(h)).as_posix() for h in homes}
    window = _load(path, at)
    own = [s for s in sessions if _own_record(s, reused)]
    if len(sessions) > 1 and not own:
        own = sessions  # every one "reused" is a start time read in another form
    live = {s.session_id: s for s in own}
    for sid, s in live.items():
        window[sid] = {**dataclasses.asdict(s), "last_seen": at}
    missing = [
        sid
        for sid, row in window.items()
        if sid not in live
        and row.get("gone") is not True
        and row.get("closed") is not True
        and (read is None or home_of(row) in read)
    ]
    for sid in missing:
        if _same_process(window[sid], live.values()):
            del window[sid]  # the same process under a new id: not gone
    missing = [sid for sid in missing if sid in window]
    started = 0.0
    if missing:
        # a close takes a while to end; after a silence, look back over all of it
        oldest = min(
            (float(window[sid].get("last_seen", at)) for sid in missing), default=at
        )
        said = closed(min(oldest, at - WINDOW_S))
        ours = said if isinstance(said, Mapping) else {str(i) for i in said}
        kills: Mapping[int, float] | None = None
        started = _safely_booted(booted or machine_started)
        for sid in missing:
            if _we_closed(window[sid], ours):
                window[sid]["closed"] = True
                continue
            evidence = _safely_left(left, window[sid])
            if not evidence:
                # a session started since sweeps the file. A restart ends every one, and
                # the log of the boot before it is not read
                evidence = float(window[sid].get("last_seen") or at) < started <= at
            if not evidence:  # ask the kernel's own record
                if kills is None:
                    kills = _safely_killed(killed or kernel_kills, oldest - CLOCK_SLACK_S)
                evidence = _was_killed(window[sid], kills, now=at)
            if not evidence:
                del window[sid]  # it exited cleanly
            else:
                window[sid]["gone"] = True
                window[sid]["gone_at"] = at
    counted = _counted(window)
    out: dict = {
        "seen": len(counted),
        "now": len(live),
        "gone": sum(1 for row in window.values() if row.get("gone") is True),
    }
    tell = collapse(counted)
    if tell:
        out["lost"] = [
            {
                "name": window[sid].get("name") or "",
                "session_id": sid,
                "resume": _safely(resume_of, window[sid]),
            }
            for sid in tell
        ]
        out["since"] = min(float(r.get("last_seen") or at) for r in counted.values())
        seen_last = max(float(window[sid].get("last_seen") or 0) for sid in tell)
        if seen_last < started <= at:
            out["restarted"] = started
        for sid in tell:
            window[sid]["told"] = True
    try:
        _save(path, window, at)
    except (OSError, TypeError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out  # never push what the next tick would push again
    if tell and notify is not None:
        restarted = out.get("restarted", 0.0)
        body = push_body(
            [_for_push(r, window[r["session_id"]]) for r in out["lost"]],
            gone=out["gone"],
            seen=out["seen"],
            since=out["since"],
            restarted=restarted,
        )
        title = f"{out['gone']} of {out['seen']} sessions vanished"
        out["pushed"] = notify(
            f"the machine restarted: {title}" if restarted else title, body
        )
        if not out["pushed"]:  # tried again at the next tick, while the window holds them
            for sid in tell:
                window[sid].pop("told", None)
            try:
                _save(path, window, at)
            except (OSError, TypeError):
                pass  # the next tick finds them told: no push, never a repeat
    return out


def _safely_left(left: Callable[[Mapping], bool], row: Mapping) -> bool:
    try:
        return bool(left(row))
    except Exception:  # noqa: BLE001 -- unknown is not a kill: no alarm on doubt
        return False


def _safely_killed(
    killed: Callable[[float], Mapping[int, float]], since: float
) -> Mapping[int, float]:
    try:
        return killed(since) or {}
    except Exception:  # noqa: BLE001 -- no log to read is no evidence
        return {}


def _was_killed(row: Mapping, kills: Mapping[int, float], *, now: float) -> bool:
    """Whether the kernel killed the row's pid after the row was last seen alive. The
    pid was the session's then, so a kill since is the session's; one before is of an
    earlier process of that number."""
    try:
        when = float(kills[int(row.get("pid") or 0)])
        seen = float(row.get("last_seen") or 0)
    except (KeyError, TypeError, ValueError):
        return False
    # the sessions were listed a moment before the time they are stamped with
    return seen - CLOCK_SLACK_S <= when <= now + CLOCK_SLACK_S


def _safely_booted(booted: Callable[[], float]) -> float:
    try:
        return float(booted() or 0)
    except Exception:  # noqa: BLE001 -- unknown: the push asks about an OOM kill
        return 0.0


def _safely(resume_of: Callable[[Mapping], str], row: Mapping) -> str:
    try:
        return resume_of(row)
    except Exception:  # noqa: BLE001 -- a line we cannot build still names the session
        return f"claude --resume {row.get('session_id')}"
