"""Background sessions that wait on the person but hold no process (#187).

``claude agents --json`` is the supported way to read session state from outside Claude
Code. A background session (``claude --bg``) whose process exited while it was ``blocked``
has no entry in the live-process registry, so the roster never showed it: a session that
waits on the person and is invisible is the case the roster exists to prevent. This module
reads that command and keeps those entries only. Interactive sessions stay with the
registry reader.

Agent view is a research preview, so nothing here trusts a shape: a command that is
missing, fails, times out or prints something else yields ``None`` (not "no sessions"), and
an entry missing a field it needs is skipped. The ``runner=`` seam (``argv, timeout -> str``)
stands for the command, so tests and another host's reader replace it.

>>> blocked([{"kind": "background", "state": "blocked", "name": "n", "sessionId": "s",
...           "cwd": "/w", "startedAt": 1_700_000_000_000}])[0]["attach"]
'claude attach n'
"""

from __future__ import annotations

import json
import shlex
import subprocess
from collections.abc import Callable, Iterable, Mapping

__all__ = ["WAITING_STATES", "blocked", "blocked_background", "read"]

#: The states of a background session that wait on the person.
WAITING_STATES = ("blocked", "failed")

#: How long the command may take; it runs on every roster, so it is bounded.
DFLT_TIMEOUT = 15.0


def _run(argv: list[str], timeout: float) -> str:
    done = subprocess.run(
        argv, capture_output=True, text=True, timeout=timeout, check=False
    )
    if done.returncode:
        raise OSError(f"{argv[0]} exited {done.returncode}")
    return done.stdout


def read(
    *,
    binary: str | None = None,
    runner: Callable[[list[str], float], str] = _run,
    timeout: float = DFLT_TIMEOUT,
) -> list[dict] | None:
    """The entries of ``claude agents --json``, or ``None`` when they cannot be read."""
    try:
        if binary is None:
            from crowsnest.account import claude_bin

            binary = claude_bin()  # a stated launcher that cannot run raises ValueError
        got = json.loads(runner([binary, "agents", "--json"], timeout))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(got, list):
        return None
    return [e for e in got if isinstance(e, dict)]


def blocked(entries: Iterable[Mapping]) -> list[dict]:
    """The background sessions waiting on the person, as ``{name, session_id, cwd, state,
    started_at, attach}`` (``started_at`` in epoch seconds), longest waiting first.

    An entry that is not a background one, is in another state, or lacks its name and id
    is left out.
    """
    out = []
    for entry in entries:
        if entry.get("kind") != "background" or entry.get("state") not in WAITING_STATES:
            continue
        name = str(entry.get("name") or "")
        sid = str(entry.get("sessionId") or entry.get("id") or "")
        if not (name or sid):
            continue
        started = entry.get("startedAt")
        out.append(
            {
                "name": name or sid[:8],
                "session_id": sid,
                "cwd": str(entry.get("cwd") or ""),
                "state": str(entry["state"]),
                "started_at": (
                    started / 1000 if isinstance(started, (int, float)) else None
                ),
                "attach": f"claude attach {shlex.quote(name or sid[:8])}",
            }
        )
    return sorted(out, key=lambda r: r["started_at"] or 0)


def blocked_background(**read_kw) -> list[dict] | None:
    """:func:`blocked` over :func:`read`; ``None`` when the command cannot be read."""
    entries = read(**read_kw)
    return None if entries is None else blocked(entries)
