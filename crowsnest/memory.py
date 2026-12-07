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

import subprocess
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

__all__ = ["TOP_CHILDREN", "dflt_ps", "measure", "parse_ps", "tree_of"]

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
        procs[pid] = {
            "ppid": ppid,
            "rss_kb": rss,
            "name": parts[3].strip().rsplit("/", 1)[-1],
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
