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
import os
import shlex
import subprocess
from pathlib import Path
from collections.abc import Callable, Iterable, Mapping

__all__ = ["WAITING_STATES", "blocked", "blocked_background", "blocked_in_homes", "read"]

#: The states of a background session that wait on the person.
WAITING_STATES = ("blocked", "failed")

#: How long the command may take; it runs on every roster, so it is bounded.
DFLT_TIMEOUT = 15.0


def _run(argv: list[str], timeout: float, *, home: str | None = None) -> str:
    """Run the command; ``home`` is the ``CLAUDE_CONFIG_DIR`` it reads (``claude agents``
    lists the account the directory names, never another)."""
    env = {**os.environ, "CLAUDE_CONFIG_DIR": home} if home else None
    done = subprocess.run(
        argv, capture_output=True, text=True, timeout=timeout, check=False, env=env
    )
    if done.returncode:
        raise OSError(f"{argv[0]} exited {done.returncode}")
    return done.stdout


def read(
    *,
    binary: str | None = None,
    runner: Callable[[list[str], float], str] = _run,
    timeout: float = DFLT_TIMEOUT,
    home: str | None = None,
) -> list[dict] | None:
    """The entries of ``claude agents --json``, or ``None`` when they cannot be read.

    ``home`` is another account's config directory: the command reads the account it runs
    under, so a background session of another home is seen only through that home
    (the ``runner`` then gets ``home=`` too)."""
    try:
        if binary is None:
            from crowsnest.account import claude_bin

            binary = claude_bin()  # a stated launcher that cannot run raises ValueError
        argv = [binary, "agents", "--json"]
        got = json.loads(
            runner(argv, timeout, home=home) if home else runner(argv, timeout)
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(got, list):
        return None
    return [e for e in got if isinstance(e, dict)]


def blocked(entries: Iterable[Mapping], *, home=None) -> list[dict]:
    """The background sessions waiting on the person, as ``{name, session_id, cwd, state,
    started_at, attach}`` (``started_at`` in epoch seconds), longest waiting first.

    An entry that is not a background one, is in another state, or lacks its name and id
    is left out. ``home`` (a :class:`crowsnest.config.Home`) marks the entries of another
    account: each gets ``home`` (its name) and an ``attach`` that names that account's
    config directory, since ``claude attach`` would otherwise look in the pasting
    terminal's own.
    """
    prefix = f"CLAUDE_CONFIG_DIR={shlex.quote(str(home.path))} " if home else ""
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
                "attach": f"{prefix}claude attach {shlex.quote(name or sid[:8])}",
                **({"home": home.name} if home else {}),
            }
        )
    return sorted(out, key=lambda r: r["started_at"] or 0)


def blocked_background(**read_kw) -> list[dict] | None:
    """:func:`blocked` over :func:`read`; ``None`` when the command cannot be read."""
    entries = read(**read_kw)
    return None if entries is None else blocked(entries)


def blocked_in_homes(homes: Iterable | None = None, **read_kw) -> list[dict] | None:
    """:func:`blocked` over every local home (``claude agents`` reads one account at a
    time); ``None`` when none could be read. A home that cannot be read is left out, a
    remote one (a synced copy: its processes are not here) is never asked, and a session
    listed by two homes is listed once. ``homes`` defaults to the config file's.

    >>> blocked_in_homes([]) is None
    True
    """
    if homes is None:
        from crowsnest.config import configured_homes

        homes = configured_homes()
    out: dict[str, dict] = {}
    read_any = False
    for home in homes:
        if getattr(home, "remote", False):
            continue
        entries = read(home=str(Path(home.path).expanduser()), **read_kw)
        if entries is None:
            continue
        read_any = True
        for row in blocked(entries, home=home):
            out.setdefault(row["session_id"] or f"{home.name}:{row['name']}", row)
    if not read_any:
        return None
    return sorted(out.values(), key=lambda r: r["started_at"] or 0)
