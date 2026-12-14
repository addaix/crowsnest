"""Moving work off an overloaded box (#635).

When one machine of a fleet stays overloaded while another sits idle, the cure is to
move work, and the guard can say where. This module holds the parts that do not depend
on the guard's tick:

- :class:`Box` and :func:`read_boxes`: the other boxes the config's ``[[boxes]]`` names,
  and each one's load, read over ssh next to this box's own.
- :func:`with_room`: the boxes whose load per core leaves room, emptiest first.
- :func:`handover_text`: the message the guard hands its handler session when the load
  stays over its threshold, with every box's reading, the top consumers and the movable
  work (this box's standing landers) with how to move each and how to move it back.
- :func:`box_path` and :func:`spawn_there`: a new session started on a box with room
  (``crowsnest spawn --anywhere``), its folder translated through the box's ``paths``.

Running sessions are never moved: they finish where they are, and the reaper closes the
finished ones. Every reader is a keyword seam (``run=``), so no rule needs a second
machine to test.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

#: What a box runs to report its load: the 1-, 5- and 15-minute averages, then its cores.
#: Python, so it reads the same on Linux and macOS (``/proc/loadavg`` is Linux only).
LOAD_PROBE = "python3 -c 'import os; print(*os.getloadavg(), os.cpu_count())'"

#: Seconds an ssh connection may take to open, one load reading to finish, and a far
#: spawn (which waits for its session to register) to answer.
CONNECT_TIMEOUT_S = 5
CALL_TIMEOUT_S = 15.0
SPAWN_TIMEOUT_S = 180.0

#: A box has room when its load per core is under this share of the alert threshold, so
#: work moved there does not put it over at once and move back (a ping-pong).
ROOM_SHARE = 0.5


@dataclass(frozen=True)
class Box:
    """One ``[[boxes]]`` entry: another machine work may move to.

    ``ssh`` is the destination (``[user@]host`` or an ssh alias); ``command`` the
    ``crowsnest`` command there (a full path when a non-interactive shell does not find
    it); ``probe`` what prints its load (:data:`LOAD_PROBE`); ``paths`` pairs a folder
    prefix here with the same folder there, so a session's folder can be found on it.

    >>> Box('twb', ssh='twb').where('/srv/x')
    ''
    >>> Box('twb', ssh='twb', paths=(('/Users/me/proj', '/root/proj'),)).where('/Users/me/proj/a')
    '/root/proj/a'
    """

    name: str
    ssh: str
    command: str = "crowsnest"
    probe: str = LOAD_PROBE
    paths: tuple[tuple[str, str], ...] = field(default=())

    def where(self, path: str) -> str:
        """``path``'s folder on this box, or ``''`` when no ``paths`` prefix holds it."""
        return box_path(path, self.paths)


def box_path(path: str, paths: Sequence[tuple[str, str]]) -> str:
    """``path`` with the longest matching local prefix of ``paths`` swapped for the box's.

    A prefix matches a whole folder only, never part of a name:

    >>> box_path('/a/bc/d', [('/a/b', '/x')])
    ''
    >>> box_path('/a/b', [('/a/b', '/x')])
    '/x'
    >>> box_path('/a/b/c/d', [('/a', '/y'), ('/a/b', '/x')])
    '/x/c/d'
    >>> box_path('/a/b', [('/', '/srv')])
    '/srv/a/b'
    """

    def posix(p: str) -> str:  # a folder as a string of `/`-joined parts, ~ expanded
        return os.path.expanduser(p).replace("\\", "/")

    here = posix(path)
    best, found = None, ""
    for local, there in paths:
        local = posix(local).rstrip("/") or "/"
        inside = here == local or here.startswith(local.rstrip("/") + "/")
        if inside and (best is None or len(local) > len(best)):
            rest = here[len(local) :].lstrip("/")
            best, found = local, there.rstrip("/") + ("/" + rest if rest else "")
    return found or ("/" if best is not None else "")


def _ssh_argv(dest: str, command: str) -> list[str]:
    """A bounded, non-prompting ssh line that runs ``command`` on ``dest``."""
    return [
        "ssh",
        "-T",
        "-a",
        "-x",
        "-o",
        "BatchMode=yes",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        f"ConnectTimeout={CONNECT_TIMEOUT_S}",
        "--",
        dest,
        command,
    ]


class FarTimeout(RuntimeError):
    """The far command did not answer in time: it may still have done its work."""


def ssh_call(
    dest: str, command: str, *, timeout: float = CALL_TIMEOUT_S
) -> tuple[int, str, str]:
    """``(exit code, stdout, stderr)`` of ``command`` on ``dest``; :class:`FarTimeout`
    past ``timeout``, ``RuntimeError`` when ssh cannot run at all."""
    try:
        done = subprocess.run(
            _ssh_argv(dest, command),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise FarTimeout(f"no answer from {dest} in {timeout:.0f} s") from None
    except OSError as exc:
        raise RuntimeError(f"{type(exc).__name__}: {exc}") from None
    return done.returncode, done.stdout, done.stderr


def ssh_run(dest: str, command: str, *, timeout: float = CALL_TIMEOUT_S) -> str:
    """``command``'s output on ``dest``; ``RuntimeError`` naming why when it fails."""
    code, out, err = ssh_call(dest, command, timeout=timeout)
    if code != 0:
        why = (err or out).strip().splitlines()
        raise RuntimeError(why[-1] if why else f"exit {code}")
    return out


def parse_probe(text: str) -> dict:
    """:data:`LOAD_PROBE`'s line read as the guard's load figure.

    >>> parse_probe('0.3 0.5 0.4 16')['per_core']
    0.03
    """
    one, five, fifteen, cores = text.split()[:4]
    n = int(cores) or 1
    return {
        "1m": round(float(one), 2),
        "5m": round(float(five), 2),
        "15m": round(float(fifteen), 2),
        "cores": n,
        "per_core": round(float(five) / n, 2),
    }


def read_box(box: Box, *, run: Callable[..., str] = ssh_run) -> dict:
    """``{"box", "load"}`` for one box, or ``{"box", "error"}``: never raises."""
    try:
        return {"box": box.name, "load": parse_probe(run(box.ssh, box.probe))}
    except Exception as exc:  # noqa: BLE001 -- an unreachable box is a reading, not a crash
        return {"box": box.name, "error": str(exc) or type(exc).__name__}


def read_boxes(boxes: Sequence[Box], *, run: Callable[..., str] = ssh_run) -> list[dict]:
    """Every box's reading, read at once, in the order given."""
    if not boxes:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(boxes))) as pool:
        return list(pool.map(lambda b: read_box(b, run=run), boxes))


def with_room(
    readings: Sequence[Mapping], *, per_core_above: float, share: float = ROOM_SHARE
) -> list[dict]:
    """The readings of boxes with room, emptiest first: per-core load under ``share`` of
    the threshold. An unreadable box never has room.

    >>> got = [{'box': 'a', 'load': {'per_core': 3.0}}, {'box': 'b', 'load': {'per_core': 0.1}},
    ...        {'box': 'c', 'error': 'down'}, {'box': 'd', 'load': {'per_core': 1.0}}]
    >>> [r['box'] for r in with_room(got, per_core_above=4)]
    ['b', 'd']
    """
    if per_core_above <= 0:
        return []
    limit = per_core_above * share
    roomy = [
        dict(r)
        for r in readings
        if isinstance((r.get("load") or {}).get("per_core"), (int, float))
        and r["load"]["per_core"] < limit
    ]
    return sorted(roomy, key=lambda r: r["load"]["per_core"])


def _load_words(reading: Mapping) -> str:
    load = reading.get("load") or {}
    if "error" in reading:
        return f"{reading['box']}: unreadable ({reading['error']})"
    return (
        f"{reading['box']}: load {load.get('5m')} on {load.get('cores')} cores "
        f"({load.get('per_core')} per core)"
    )


def handover_text(
    *,
    host: str,
    figures: Sequence[str],
    crossed: str,
    minutes: float,
    boxes: Sequence[Mapping],
    room: Sequence[Mapping],
    landers: Sequence[str],
    top: Sequence[Mapping] = (),
) -> str:
    """The guard's message to its handler: what is wrong, every box's load, and the work
    that may move, by rule, with how to move it back.

    >>> print(handover_text(host='mac', figures=['Load 60 / 60 / 50 on 10 cores'],
    ...     crossed='load 6 per core', minutes=40, boxes=[{'box': 'iqb', 'load':
    ...     {'5m': 0.3, 'cores': 16, 'per_core': 0.02}}], room=[{'box': 'iqb'}],
    ...     landers=['me/app']).splitlines()[0])
    The guard on mac: load 6 per core for 40 minutes. Move movable work to a box with room.
    """
    lines = [
        (
            f"The guard on {host}: {crossed} for {minutes:.0f} minutes. "
            "Move movable work to a box with room."
        ),
        "",
        f"This box ({host}):",
        *(f"  {f}" for f in figures),
    ]
    if top:
        lines.append(
            "  Busiest programs: "
            + ", ".join(f"{p.get('program')} {p.get('cpu')}%" for p in top[:5])
        )
    lines += ["", "Other boxes:"]
    lines += [f"  {_load_words(r)}" for r in boxes] or ["  none configured ([[boxes]])"]
    target = room[0]["box"] if room else ""
    lines += [
        "",
        f"Box with room: {target}"
        if target
        else "No box has room: nothing can move now.",
    ]
    if target:
        lines += ["", "Movable work, by rule:"]
        for repo in landers:
            lines.append(
                f"  Standing lander {repo}: run `crowsnest lander tick {repo} --dry-run` "
                f'on {target} with its [lander."{repo}"] table there; when it passes, '
                "take the table out of this box's config. One box carries a table at a "
                "time: a tick refuses while another box ticked the repository recently. "
                "Back: the same steps the other way."
            )
        lines += [
            (
                f"  New sessions: `crowsnest spawn ... --anywhere` starts them on {target} "
                "while this box is over its threshold."
            ),
            "  Running sessions stay: they finish here, and the reaper closes the finished.",
        ]
    lines += [
        "",
        "Report what you moved, where, and how to move it back, in one line to the person.",
    ]
    return "\n".join(lines)


#: The longest prompt a far spawn carries: it travels as one argument through the far
#: shell, and Linux refuses one argument over 128 KiB.
MAX_FAR_PROMPT = 100_000


def spawn_there(
    box: Box,
    name: str,
    *,
    cwd: str,
    prompt: str = "",
    options: Sequence[str] = (),
    wait: float = 0,
    run: Callable[..., tuple[int, str, str]] = ssh_call,
) -> tuple[int, str, str]:
    """Start session ``name`` on ``box`` with its own ``crowsnest spawn``, in ``cwd``'s
    folder there: ``(exit code, stdout, stderr)`` of the far spawn, whose codes mean what
    they mean here. ``ValueError`` when ``cwd`` has no place on the box or the prompt is
    too long to carry; :class:`FarTimeout` when the box did not answer, so the session
    may have started. ``options`` are further ``crowsnest spawn`` arguments; the box's
    ``command`` is put first as configured (it is the person's, ``~`` included)."""
    folder = box.where(cwd)
    if not folder:
        raise ValueError(
            f"{cwd} has no folder on {box.name}: its [[boxes]] entry's paths name none"
        )
    if len(prompt.encode()) > MAX_FAR_PROMPT:
        raise ValueError(
            f"the prompt is over {MAX_FAR_PROMPT} bytes, too long to carry to {box.name}: "
            "put it in a file there and point the prompt at it"
        )
    argv = [
        "spawn",
        name,
        f"--cwd={folder}",
        *((f"--prompt={prompt}",) if prompt else ()),
        *options,
    ]
    timeout = max(SPAWN_TIMEOUT_S, wait + 60)  # the far spawn waits `wait` to register
    return run(box.ssh, f"{box.command} {shlex.join(argv)}", timeout=timeout)


def handover(
    reading: Mapping,
    crossed: Mapping,
    minutes: float,
    *,
    to: str,
    host: str,
    per_core_above: float,
    boxes: Sequence[Box],
    landers: Sequence[str] = (),
    read: Callable[[Sequence[Box]], list[dict]] = read_boxes,
    tell: Callable[[str, str], object],
) -> dict:
    """Hand a sustained load crossing to session ``to``: read every box, pick the one with
    room, compose :func:`handover_text` and ``tell`` it. Returns what was done, JSON-able:
    ``to``, ``delivered``, ``room`` (the box's name, or ``''``), ``boxes`` (each reading),
    ``text``, and ``why`` when the message did not go."""
    from crowsnest.resources import _line

    got = read(boxes)
    room = with_room(got, per_core_above=per_core_above)
    text = handover_text(
        host=host,
        figures=_line(reading),
        crossed=crossed.get("load", "load over its threshold"),
        minutes=minutes,
        boxes=got,
        room=room,
        landers=landers,
        top=(reading.get("top") or {}).get("by_cpu") or (),
    )
    out = {
        "to": to,
        "room": room[0]["box"] if room else "",
        "boxes": got,
        "text": text,
    }
    try:
        tell(to, text)  # raises when the message did not go (switchboard.Refused)
    except Exception as exc:  # noqa: BLE001 -- told again next tick
        return {**out, "delivered": False, "why": f"{type(exc).__name__}: {exc}"}
    return {**out, "delivered": True}
