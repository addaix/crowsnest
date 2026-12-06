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
from pathlib import Path

__all__ = ["WAITING_STATES", "blocked", "blocked_background", "blocked_in_homes", "read"]

#: The states of a background session that wait on the person.
WAITING_STATES = ("blocked", "failed")

#: How long the command may take; it runs on every roster, so it is bounded.
DFLT_TIMEOUT = 15.0


def _run(argv: list[str], timeout: float, *, home: str | None = None) -> str:
    """Run the command; ``home`` is the ``CLAUDE_CONFIG_DIR`` it reads (``claude agents``
    lists the account the directory names, never another)."""
    env = None
    if home:
        from crowsnest.spawn import child_env

        # the account's own markers and keys stay out, and the default home is reached
        # by the variable's absence, never by naming it (named, claude is logged out)
        env = child_env(home=home)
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
    under, so a background session of another home is seen only through that home. The
    ``runner`` then gets ``home=`` too (one that takes none yields ``None``). It *runs*
    ``claude`` under that home, which may create files there.
    """
    try:
        if binary is None:
            from crowsnest.account import claude_bin

            binary = claude_bin()  # a stated launcher that cannot run raises ValueError
        argv = [binary, "agents", "--json"]
        got = json.loads(
            runner(argv, timeout, home=home) if home else runner(argv, timeout)
        )
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None  # TypeError: a runner that takes no ``home=``
    if not isinstance(got, list):
        return None
    return [e for e in got if isinstance(e, dict)]


def _config_prefix(home) -> str:
    """``CLAUDE_CONFIG_DIR=... `` for a paste into another terminal, empty for the default
    home (reached by the variable's absence: named, claude reads another, logged-out
    folder). A directory under the user's home is written ``$HOME/...``, so the line
    names no user and still expands."""
    from crowsnest.spawn import child_env

    path = Path(home.path).expanduser().resolve()
    if "CLAUDE_CONFIG_DIR" not in child_env(home=path):
        return ""
    try:
        rel = path.relative_to(Path.home().resolve())
    except ValueError:
        return f"CLAUDE_CONFIG_DIR={shlex.quote(str(path))} "
    return f'CLAUDE_CONFIG_DIR="$HOME"/{shlex.quote(rel.as_posix())} '


def _quoted_name(name: str) -> str:
    """A session name as one shell word: control characters dropped, and a leading ``-``
    kept from being read as a flag."""
    clean = "".join(ch for ch in name if ch.isprintable()) or "?"
    return f"-- {shlex.quote(clean)}" if clean.startswith("-") else shlex.quote(clean)


def blocked(entries: Iterable[Mapping], *, home=None) -> list[dict]:
    """The background sessions waiting on the person, as ``{name, session_id, cwd, state,
    started_at, attach}`` (``started_at`` in epoch seconds), longest waiting first.

    An entry that is not a background one, is in another state, or lacks its name and id
    is left out. ``home`` (a :class:`crowsnest.config.Home`) marks the entries of another
    account: each gets ``home`` (its name) and an ``attach`` that names that account's
    config directory, since ``claude attach`` would otherwise look in the pasting
    terminal's own.
    """
    prefix = _config_prefix(home) if home else ""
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
                "attach": f"{prefix}claude attach {_quoted_name(name or sid[:8])}",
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
    remote one (a synced copy: its processes are not here) and a folder that does not
    exist are never asked (the command would create it), and a session listed by two
    homes is listed once. ``homes`` defaults to the config file's, else the default home.

    >>> blocked_in_homes([]) is None
    True
    """
    if homes is None:
        from crowsnest.config import homes as configured

        homes = configured()
    asked = [
        h
        for h in homes
        if not getattr(h, "remote", False) and Path(h.path).expanduser().is_dir()
    ]
    out: dict[str, dict] = {}
    read_any = False
    for home in asked:
        entries = read(home=str(Path(home.path).expanduser().resolve()), **read_kw)
        if entries is None:
            continue
        read_any = True
        for row in blocked(entries, home=home):
            out.setdefault(row["session_id"] or f"{home.name}:{row['name']}", row)
    if not read_any:
        return None
    return sorted(out.values(), key=lambda r: r["started_at"] or 0)
