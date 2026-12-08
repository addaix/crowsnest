"""What each live session holds in memory: its process tree's resident size (#516).

The number of sessions left open is the steady cost of a machine running many of them,
and the short-lived processes they start are the spiky one. This module measures both from
one ``ps`` listing: for each live session on this machine, the ``claude`` process, its
descendants, their total and the largest descendants by command name. It is read-only: it
closes nothing and starts nothing, and it makes the cost of each open session visible
where the decision to close it is made (``crowsnest close --finished``).

Seams
    ``ps=`` ``() -> text`` (default one ``ps -axo pid=,ppid=,rss=,comm=`` call per run);
    ``sessions=`` ``() -> [LiveSession]`` (default the registry's live sessions of this
    machine); ``machine=`` ``() -> mapping`` (default :func:`crowsnest.pressure.reading`).

A session on another machine has no process here and is left out: a pid means something
only where it runs (:func:`crowsnest.registry.is_local`).

>>> text = '1 0 100 launchd\\n10 1 2048 claude\\n11 10 1024 node\\n12 10 512 node'
>>> procs = parse_ps(text)
>>> tree_of(10, procs)['rss_kb'], tree_of(10, procs)['children'][0]
(3584, {'name': 'node', 'count': 2, 'rss_kb': 1536})
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

__all__ = [
    "TOP_CHILDREN",
    "dflt_env",
    "dflt_ps",
    "measure",
    "orphan_lines",
    "orphans",
    "parse_ps",
    "tree_of",
]

#: How many of a session's largest descendants (by command name) are listed.
TOP_CHILDREN = 3

#: The command a listing is read from: one call per run, never per session.
PS_ARGV = ("ps", "-axo", "pid=,ppid=,rss=,comm=")

#: How long that call may take, in seconds.
PS_TIMEOUT_S = 15


def dflt_ps() -> str:
    """The process listing: pid, parent pid, resident kilobytes and command, per line.

    Empty text when ``ps`` is missing or fails: a measure never raises.
    """
    try:
        done = subprocess.run(
            PS_ARGV,
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def parse_ps(text: str) -> dict[int, dict]:
    """``{pid: {ppid, rss_kb, name}}`` from a listing; a line that is not one is skipped.

    The name is the command's last path part, so ``/usr/bin/node`` and ``node`` are one.

    >>> parse_ps('5 1 10 /usr/bin/node\\nbad line\\n6 5 x y')[5]['name']
    'node'
    """
    procs: dict[int, dict] = {}
    for line in (text or "").splitlines():
        parts = line.split(None, 3)
        if len(parts) < 4 or not all(p.isdigit() for p in parts[:3]):
            continue
        pid, ppid, rss = (int(p) for p in parts[:3])
        path = parts[3].strip()
        procs[pid] = {
            "ppid": ppid,
            "rss_kb": rss,
            "name": path.rsplit("/", 1)[-1],
            "path": path,
        }
    return procs


def tree_of(root: int, procs: Mapping[int, Mapping], *, top: int = TOP_CHILDREN) -> dict:
    """A process and its descendants: ``{rss_kb, self_kb, children_kb, children}``.

    ``children`` is the ``top`` largest descendant command names, each
    ``{name, count, rss_kb}``, biggest first. A root that is not in the listing counts 0.
    A cycle in a (corrupt) listing is walked once.
    """
    kids: dict[int, list[int]] = defaultdict(list)
    for pid, proc in procs.items():
        kids[proc["ppid"]].append(pid)
    seen = {root}
    stack = list(kids.get(root, ()))
    by_name: dict[str, dict] = {}
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        stack.extend(kids.get(pid, ()))
        slot = by_name.setdefault(procs[pid]["name"], {"count": 0, "rss_kb": 0})
        slot["count"] += 1
        slot["rss_kb"] += procs[pid]["rss_kb"]
    own = procs.get(root, {}).get("rss_kb", 0)
    below = sum(v["rss_kb"] for v in by_name.values())
    ranked = sorted(by_name.items(), key=lambda kv: (-kv[1]["rss_kb"], kv[0]))[:top]
    return {
        "rss_kb": own + below,
        "self_kb": own,
        "children_kb": below,
        "children": [{"name": n, **v} for n, v in ranked],
    }


def _mb(kb: int) -> float:
    return round(kb / 1024, 1)


def measure(
    *,
    ps: Callable[[], str] | None = None,
    sessions: Callable[[], Iterable[Any]] | None = None,
    machine: Callable[[], Mapping] | None = None,
    top: int = TOP_CHILDREN,
) -> dict:
    """The memory each live session of this machine holds, largest first.

    ``{"sessions": [{session_id, label, pid, rss_mb, self_mb, children_mb, children}],
    "total_mb", "machine"}``. ``machine`` is :func:`crowsnest.pressure.reading`'s mapping
    (never an exception: ``{"error": ...}`` when it cannot be read). A session whose
    process is not in the listing is listed with ``rss_mb`` 0 and ``gone: true``; a listing
    that could not be read at all says so in ``error`` and lists no sizes.
    """
    from crowsnest import pressure
    from crowsnest.registry import is_local, live_sessions, pid_domain

    listing = (ps or dflt_ps)()
    procs = parse_ps(listing)
    if sessions is None:
        here = pid_domain()
        found = [s for s in live_sessions() if is_local(s.pid_domain, here=here)]
    else:
        found = list(sessions())
    rows = []
    for s in found:
        tree = tree_of(s.pid, procs, top=top)
        row = {
            "session_id": s.session_id,
            "label": s.label,
            "pid": s.pid,
            "rss_mb": _mb(tree["rss_kb"]),
            "self_mb": _mb(tree["self_kb"]),
            "children_mb": _mb(tree["children_kb"]),
            "children": [
                {"name": c["name"], "count": c["count"], "rss_mb": _mb(c["rss_kb"])}
                for c in tree["children"]
            ],
        }
        if s.pid not in procs:
            row["gone"] = True
        rows.append(row)
    rows.sort(key=lambda r: (-r["rss_mb"], r["label"]))
    out: dict[str, Any] = {
        "sessions": rows,
        "total_mb": round(sum(r["rss_mb"] for r in rows), 1),
        "machine": pressure.reading(read=machine),
    }
    if not procs:
        out["error"] = "the process listing could not be read"
    return out


# --------------------------------------------------------------------------------------
# Orphans (#518): what a session left running after it exited. Proposed, never killed.

#: The environment a Claude Code session gives every process it starts: its own pid and
#: its session id. A process that still carries them after that pid is gone was left
#: behind by a session that exited.
_CLAUDE_PID_RE = re.compile(r"(?:^|[\s\0])CLAUDE_PID=(\d+)(?=[\s\0]|$)")
_SESSION_ID_RE = re.compile(
    r"(?:^|[\s\0])CLAUDE_CODE_SESSION_ID=([0-9A-Za-z-]{8,64})(?=[\s\0]|$)"
)

#: Parents that adopt a process whose parent exited: init (Linux) and launchd (macOS).
_ADOPTERS = frozenset({1})

#: Terminal multiplexers: a server started from inside a session keeps its
#: ``CLAUDE_PID`` and outlives it by design, holding other sessions in its panes. Never
#: an orphan, whatever its environment says (#547).
_MULTIPLEXERS = frozenset(
    {"tmux", "screen", "zellij", "dtach", "abduco", "mosh-server", "ttyd"}
)
#: Interpreters Claude Code may run under; their ``comm`` does not say what they run.
_RUNTIMES = frozenset({"node", "bun"})


def dflt_command(pid: int) -> str:
    """A process's full command line, ``""`` when it cannot be read."""
    try:
        done = subprocess.run(
            ("ps", "-wwo", "command=", "-p", str(pid)),
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _base36(n: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while True:
        n, r = divmod(n, 36)
        out = digits[r] + out
        if not n:
            return out


def dflt_started(pid: int) -> str:
    """When ``pid`` started, as a short stamp; ``""`` when it cannot be read (#552).

    Two processes that share a pid in turn never share a start, so the stamp names one
    process. Linux: the start in clock ticks since boot (``/proc/PID/stat``, field 22);
    elsewhere ``ps -o lstart=`` (to the second), as seconds since the epoch. Base 36.
    """
    if sys.platform.startswith("linux"):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            return _base36(int(stat.rsplit(")", 1)[1].split()[19]))
        except (OSError, IndexError, ValueError):
            return ""
    try:
        done = subprocess.run(
            ("ps", "-o", "lstart=", "-p", str(pid)),
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT_S,
            check=False,
            env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},  # one stamp anywhere
        )
        import calendar
        import time

        when = time.strptime(" ".join(done.stdout.split()), "%a %b %d %H:%M:%S %Y")
        return _base36(int(calendar.timegm(when)))
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def _is_claude(pid: int, proc: Mapping, command: Callable[[int], str]) -> bool:
    """Is this process Claude Code, as :func:`crowsnest.guard._is_claude` reads it (a
    ``claude`` binary, a versioned install under a ``claude`` folder, node/bun running its
    script)? The listing's name settles it when it is a path that says so (macOS);
    otherwise the full command line is read, since Linux shows a versioned install as a
    bare ``2.1.331`` and node/bun as ``node``. A command line that cannot be read counts
    as Claude Code: this answer guards a kill line, so doubt keeps a process off it (#547).

    >>> _is_claude(1, {'name': '2.1.9', 'path': '/h/.local/share/claude/versions/2.1.9'}, str)
    True
    >>> _is_claude(1, {'name': '2.1.331', 'path': '2.1.331'},
    ...            lambda p: '/root/.local/share/claude/versions/2.1.331 --resume x')
    True
    >>> _is_claude(1, {'name': 'node', 'path': 'node'}, lambda p: 'node server.js')
    False
    >>> _is_claude(1, {'name': 'node', 'path': 'node'}, lambda p: '')
    True
    >>> _is_claude(1, {'name': 'python', 'path': '/usr/bin/python'}, lambda p: '')
    False
    """
    from crowsnest.guard import _is_claude as _argv_is_claude

    path = str(proc.get("path") or proc.get("name") or "")
    if _argv_is_claude([path.encode()]):
        return True
    if "/" in path and proc.get("name") not in _RUNTIMES:
        return False  # a full path (macOS) that is not Claude Code's: settled
    line = command(pid)
    if not line:
        return True
    if proc.get("name") in _RUNTIMES:
        return "claude" in line  # a space in node's own path would split argv wrongly
    return _argv_is_claude([a.encode() for a in line.split()])


def _ancestors(pid: int, procs: Mapping[int, Mapping]) -> set[int]:
    """``pid`` and every process above it in the listing."""
    out: set[int] = set()
    while pid in procs and pid not in out:
        out.add(pid)
        pid = procs[pid]["ppid"]
    return out


def _descendants(root: int, procs: Mapping[int, Mapping]) -> list[int]:
    """``root``'s descendants, nearest first; a cycle is walked once."""
    kids: dict[int, list[int]] = defaultdict(list)
    for pid, proc in procs.items():
        kids[proc["ppid"]].append(pid)
    seen, out, queue = {root}, [], list(kids.get(root, ()))
    while queue:
        pid = queue.pop(0)
        if pid in seen:
            continue
        seen.add(pid)
        out.append(pid)
        queue.extend(kids.get(pid, ()))
    return out


def dflt_env(pid: int) -> str:
    """A process's environment as text, ``""`` when it cannot be read (another user's,
    gone, or no reader on this system). Linux reads ``/proc/PID/environ``; macOS asks
    ``ps -wwE`` (which appends the environment to the command, for your own processes)."""
    if sys.platform.startswith("linux"):
        try:
            return Path(f"/proc/{pid}/environ").read_bytes().decode(errors="replace")
        except OSError:
            return ""
    try:
        done = subprocess.run(
            ("ps", "-wwE", "-p", str(pid), "-o", "command="),
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def _claude_of(env: str) -> tuple[int, str] | None:
    """``(CLAUDE_PID, CLAUDE_CODE_SESSION_ID or "")`` from an environment, or ``None``."""
    m = _CLAUDE_PID_RE.search(env or "")
    if not m:
        return None
    sid = _SESSION_ID_RE.search(env)
    return int(m.group(1)), (sid.group(1) if sid else "")


def orphans(
    *,
    ps: Callable[[], str] | None = None,
    env: Callable[[int], str] | None = None,
    names: Callable[[str], str] | None = None,
    me: int | None = None,
    command: Callable[[int], str] | None = None,
    started: Callable[[int], str] | None = None,
) -> dict:
    """The processes a session left running after it exited, largest first (#518).

    A process counts when its parent is init/launchd (it was adopted: whoever started it
    is gone), its environment still names a Claude Code session (``CLAUDE_PID``), and
    that pid is no longer a live Claude Code here (a versioned install and node/bun
    running it count). Never listed (#547): Claude Code itself, a terminal multiplexer
    server (tmux, screen), and any process with a live Claude Code among its
    descendants, so the kill line can never end a running session. Its size is its whole
    process tree, and the ``kill`` line names every process in it (a SIGTERM to the top
    alone leaves its children re-adopted and running). Nothing is killed: a dev server that outlived its
    session may be wanted, so the line (SIGTERM) is for a person to run or not.

    ``{"orphans": [{pid, name, rss_mb, session_id, session}], "total_mb", "kill"}``;
    ``session`` is the closed session's name from the recent-sessions record, ``""`` when
    it holds none. Seams: ``ps`` (the listing), ``env`` (``pid -> environment text``),
    ``names`` (``session id -> name``), ``me`` (this process: neither it nor any process
    above it is listed), ``command`` (``pid -> full command line``, read when the
    listing's name does not settle whether a process is Claude Code).

    >>> listing = '1 0 1 launchd\\n50 1 9 claude\\n60 1 2048 node\\n61 60 1024 node\\n70 1 512 python'
    >>> envs = {60: 'PATH=/x CLAUDE_PID=40 CLAUDE_CODE_SESSION_ID=abcdef12-0000', 70: 'CLAUDE_PID=50'}
    >>> got = orphans(ps=lambda: listing, env=lambda p: envs.get(p, ''), names=lambda s: 'w1',
    ...               command=lambda p: 'node server.js', started=lambda p: '')
    >>> [(o['pid'], o['rss_mb'], o['session']) for o in got['orphans']], got['kill']
    ([(60, 3.0, 'w1')], 'crowsnest memory --orphans --kill 60:abcdef12,61:abcdef12')
    """
    procs = parse_ps((ps or dflt_ps)())
    read_env = env or dflt_env
    me = os.getpid() if me is None else me
    name_of = names or _recent_name
    rows = []
    read_command = command or dflt_command
    start_of = started or dflt_started
    mine = _ancestors(me, procs) | {me}
    for pid, proc in procs.items():
        if proc["ppid"] not in _ADOPTERS or pid in mine:
            continue  # not adopted, or the tree this very command runs in
        if proc["name"].split(":", 1)[0].lower() in _MULTIPLEXERS:
            continue
        found = _claude_of(read_env(pid))
        if found is None or _is_claude(pid, proc, read_command):
            continue
        claude_pid, session_id = found
        owner = procs.get(claude_pid)
        if owner is not None and _is_claude(claude_pid, owner, read_command):
            continue  # its session still runs: not left behind
        below = _descendants(pid, procs)
        if any(_is_claude(k, procs[k], read_command) for k in below):
            continue  # a live session runs under it: ending it would end that
        tree = tree_of(pid, procs, top=0)
        rows.append(
            {
                "pid": pid,
                "pids": [pid, *below],
                "name": proc["name"],
                "rss_mb": _mb(tree["rss_kb"]),
                "session_id": session_id,
                "claude_pid": claude_pid,
                "session": name_of(session_id) if session_id else "",
            }
        )
    rows.sort(key=lambda r: (-r["rss_mb"], r["pid"]))
    return {
        "orphans": rows,
        "total_mb": round(sum(r["rss_mb"] for r in rows), 1),
        "kill": (
            KILL_PREFIX
            + ",".join(
                f"{p}:{pid_token(p, r, started=start_of)}"
                for r in rows
                for p in r.get("pids", [r["pid"]])
            )
        )
        if rows
        else "",
    }


#: The line :func:`orphans` proposes: it lists again before it signals (#547).
KILL_PREFIX = "crowsnest memory --orphans --kill "


def token_of(row: Mapping) -> str:
    """Which left-behind process a pid on the kill line was: its session id's first 8
    characters, else ``p`` and the gone session's pid. A pid reused by another process,
    even another session's leftover, does not carry it (#547).

    >>> token_of({'session_id': '0e4a606e-4440', 'claude_pid': 30}), token_of({'claude_pid': 30})
    ('0e4a606e', 'p30')
    """
    sid = str(row.get("session_id") or "")
    return sid[:8] if sid else f"p{row.get('claude_pid', '')}"


def pid_token(pid: int, row: Mapping, *, started: Callable[[int], str]) -> str:
    """The kill line's token for one process: its session (:func:`token_of`) and, when
    it can be read, its start stamp (``0e4a606e.lx3k9q``), so a pid reused by another
    process, even one of the same session's, does not match (#552).

    >>> pid_token(60, {'session_id': '0e4a606e-44'}, started=lambda p: 'lx3k9q')
    '0e4a606e.lx3k9q'
    >>> pid_token(60, {'claude_pid': 30}, started=lambda p: '')
    'p30'
    """
    stamp = started(pid)
    return f"{token_of(row)}.{stamp}" if stamp else token_of(row)


def parse_kill(text: str) -> list[tuple[int, str]]:
    """``[(pid, token)]`` from ``--kill``'s value; a bare pid gets token ``""``.

    >>> parse_kill('60:0e4a606e,61:p30 70')
    [(60, '0e4a606e'), (61, 'p30'), (70, '')]
    """
    out = []
    for item in (text or "").replace(" ", ",").split(","):
        if not item.strip():
            continue
        pid, _, token = item.strip().partition(":")
        out.append((int(pid), token))
    return out


def kill_orphans(
    targets: Iterable[tuple[int, str]],
    *,
    signal_with: Callable[[int, int], None] | None = None,
    **seams: Any,
) -> dict:
    """SIGTERM each ``(pid, token)`` that is **still** the process :func:`orphans` listed
    (#547). The proposed line is read on a phone and pasted later, when a pid may belong
    to another process, even another session's leftover. So the orphans are listed again
    (adopted, naming a session that is gone, no live Claude Code at or below it, not this
    command's own tree), and a pid is signalled only when it is among them **and** its
    token (:func:`token_of`) matches; a bare pid has none and is kept. What remains is
    the moment between this listing and the signal. ``signal_with`` is ``os.kill``;
    ``seams`` go to :func:`orphans`.

    >>> listing = '1 0 1 launchd\\n60 1 2048 node\\n61 60 1 node\\n70 1 9 python'
    >>> sent = []
    >>> got = kill_orphans([(60, 'p30'), (61, 'p30'), (70, 'p30'), (60, 'p30')],
    ...     signal_with=lambda p, s: sent.append(p),
    ...     ps=lambda: listing, env=lambda p: 'CLAUDE_PID=30' if p == 60 else '',
    ...     names=lambda s: '', command=lambda p: 'node x.js', me=999, started=lambda p: '')
    >>> sent, sorted(got['kept'])
    ([60, 61], [70])
    """
    import signal

    start_of = seams.pop("started", None) or dflt_started
    seen: dict[int, str] = {}

    def listed(pid: int) -> str:  # one read per pid for the listing
        if pid not in seen:
            seen[pid] = start_of(pid)
        return seen[pid]

    now = orphans(started=listed, **seams)
    allowed = {
        p: pid_token(p, r, started=listed)
        for r in now["orphans"]
        for p in r.get("pids", [r["pid"]])
    }
    send = signal_with or os.kill
    killed: list[int] = []
    kept: dict[int, str] = {}
    for pid, token in targets:
        pid = int(pid)
        if pid in killed or pid in kept:
            continue  # named twice: answered once
        if pid not in allowed:
            kept[pid] = "not a process left behind by an exited session now"
            continue
        if not token or token != allowed[pid]:
            ours, theirs = "." in allowed[pid], "." in token
            kept[pid] = (
                "no token: list again"
                if not token
                else "a line from an older crowsnest (no start time): list again"
                if ours and not theirs and allowed[pid].startswith(token + ".")
                else "its start time could not be read now: list again"
                if theirs and not ours and token.startswith(allowed[pid] + ".")
                else f"now a different process (expected {token}, found "
                f"{allowed[pid]}): list again"
            )
            continue
        stamp = token.partition(".")[2]
        if stamp and start_of(pid) != stamp:  # re-read at the last moment (#552)
            kept[pid] = "it changed while this ran: list again"
            continue
        try:
            send(pid, signal.SIGTERM)
        except ProcessLookupError:
            kept[pid] = "already gone"
            continue
        except OSError as exc:
            kept[pid] = f"could not be signalled: {exc}"
            continue
        killed.append(pid)
    return {"killed": killed, "kept": kept}


def kill_lines(result: Mapping) -> Sequence[str]:
    """:func:`kill_orphans`'s answer as text.

    >>> kill_lines({'killed': [60], 'kept': {70: 'already gone'}})
    ['sent SIGTERM to 60', 'kept 70: already gone']
    """
    out = []
    if result.get("killed"):
        out.append("sent SIGTERM to " + " ".join(map(str, result["killed"])))
    out += [f"kept {pid}: {why}" for pid, why in (result.get("kept") or {}).items()]
    return out or ["nothing to do"]


def _recent_name(session_id: str) -> str:
    """The name the recent-sessions record holds for a closed session, ``""`` if none."""
    try:
        from crowsnest import recent

        return str((recent.dflt_store().get(session_id) or {}).get("name") or "")
    except Exception:  # noqa: BLE001 - a name is a decoration
        return ""


def orphan_lines(report: Mapping) -> Sequence[str]:
    """``report`` (:func:`orphans`) as text: one line per process, then the kill line.

    >>> orphan_lines({'orphans': [{'pid': 60, 'name': 'node', 'rss_mb': 3.0,
    ...     'session_id': 'abcdef12-0000', 'session': 'w1'}], 'total_mb': 3.0, 'kill': 'k'})[0]
    '60  node  3 MB  from w1 (abcdef12)'
    """
    rows = list(report.get("orphans") or ())
    if not rows:
        return ["no process left behind by an exited session"]
    out = []
    for r in rows:
        who = r.get("session") or "a session no record names"
        sid = (r.get("session_id") or "")[:8]
        out.append(
            f"{r['pid']}  {r['name']}  {r['rss_mb']:.0f} MB  from {who}"
            + (f" ({sid})" if sid else "")
        )
    out.append(
        f"total {report.get('total_mb', 0):.0f} MB over {len(rows)} processes; "
        "nothing was killed. To end them (SIGTERM), if none is wanted (it lists them "
        "again first, and leaves any pid that is no longer one of them):"
    )
    out.append(f"  {report['kill']}")
    return out


def rss_by_session(**seams: Any) -> dict[str, float]:
    """``{session id: rss_mb}`` for the roster's ``rss_mb`` field; ``{}`` on a failure.

    A decoration: it never costs the roster its rows.
    """
    try:
        return {r["session_id"]: r["rss_mb"] for r in measure(**seams)["sessions"]}
    except Exception:  # noqa: BLE001
        return {}


def lines(report: Mapping, *, limit: int = 0) -> Sequence[str]:
    """``report`` (:func:`measure`) as text lines: one per session, then the total.

    >>> out = lines({'sessions': [{'label': 'a', 'rss_mb': 600.0, 'children_mb': 100.0,
    ...     'children': [{'name': 'node', 'count': 2, 'rss_mb': 90.0}]}],
    ...     'total_mb': 600.0, 'machine': {}})
    >>> out[0], out[-1]
    ('a  600 MB  (children 100 MB: node x2 90 MB)', 'total 600 MB over 1 sessions')
    """
    rows = list(report.get("sessions") or ())
    shown = rows[:limit] if limit else rows
    out = []
    for r in shown:
        kids = ", ".join(
            f"{c['name']} x{c['count']} {c['rss_mb']:.0f} MB"
            for c in r.get("children") or ()
        )
        tail = f"  (children {r['children_mb']:.0f} MB: {kids})" if kids else ""
        out.append(f"{r['label']}  {r['rss_mb']:.0f} MB{tail}")
    out.append(f"total {report.get('total_mb', 0):.0f} MB over {len(rows)} sessions")
    machine = report.get("machine") or {}
    pct = machine.get("available_percent")
    if isinstance(pct, (int, float)):
        out.append(f"machine: {pct:.0f}% available")
    if report.get("error"):
        out.append(f"error: {report['error']}")
    return out
