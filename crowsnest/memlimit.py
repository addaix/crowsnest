"""A hard memory limit for a whole session, held by the kernel (#723).

The guard acts between ticks and on the whole machine: a process that takes gigabytes in
seconds falls between two ticks, and the kernel then picks a victim among every session.
A limit on the session's own cgroup acts at once and only inside it. :func:`scope_argv` is
the ``systemd-run --scope`` line a spawner puts before ``claude``: the session and
everything it starts, subagents' shells included, share the limit. At the limit the kernel
stops the largest process inside: the runaway one, and the session carries on. Where many
small processes fill it together, that could be ``claude`` itself, which ends the session,
so the guard's tick (:func:`crowsnest.guard.oom_pass`) puts what a limited session started
before ``claude`` in the kernel's order (#731).

* :func:`parse_size` reads a size (``8G``, ``1500M``);
* :func:`checked_scope` is the line, after proving on this machine that it holds;
* :func:`own_limit` is the limit this process runs under, which a spawn hands on;
* :func:`usage` is a session's limit and how much of it is used.

A process that systemd or a tmux server starts for the session is that server's child,
not the session's, and is outside the limit.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

__all__ = ["SLICE", "checked_scope", "own_limit", "parse_size", "scope_argv", "usage"]

#: The slice every limited session runs in, so that one limit can be set on all of them
#: together (``systemctl set-property crowsnest.slice MemoryMax=...``).
SLICE = "crowsnest.slice"

#: Where systemd makes each person's runtime folder.
RUNTIME_DIRS = "/run/user"

#: The swap a limited session may use on top. Without a limit of its own a runaway
#: process moves to swap and slows the machine instead of being stopped.
DFLT_SWAP_MAX = 128 * 1024**2

#: The least a limit may be: Claude Code alone takes about this much, so a smaller one
#: would stop the session itself.
MIN_LIMIT = 512 * 1024**2

#: How long the proof that a limit holds may take.
PROBE_TIMEOUT_S = 15.0

_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*([KMGT]?)(?:i?B)?", re.IGNORECASE)

#: Prints the limit of the cgroup it runs in, then its argument.
_PROBE = 'cat "/sys/fs/cgroup$(sed -n s/^0:://p /proc/self/cgroup)/memory.max"; echo "$1"'
#: What the probe is given: ``systemd-run`` must hand it on as it is, or it would fill
#: the variables a session's prompt names with this machine's values.
_LITERAL = "$HOME ${HOME} $$"


def parse_size(text: str | int) -> int:
    """``text`` in bytes, units of 1024 as systemd reads them; ``0`` for none.

    >>> parse_size('1500M'), parse_size('8G') == 8 * 1024**3, parse_size('')
    (1572864000, True, 0)
    >>> parse_size('10M')
    Traceback (most recent call last):
        ...
    ValueError: a memory limit of '10M' would stop Claude Code itself: give at least 512M
    """
    said = str(text).strip()
    if not said:
        return 0
    found = _SIZE.fullmatch(said)
    if not found:
        raise ValueError(f"{said!r} is not a memory size: write it as 8G or 1500M")
    amount = float(found[1])
    size = int(amount * _UNITS[found[2].upper()])
    if amount and size < MIN_LIMIT:
        raise ValueError(
            f"a memory limit of {said!r} would stop Claude Code itself: give at least "
            f"{MIN_LIMIT // 1024**2}M"
        )
    return size


def scope_argv(limit: int, *, swap: int = DFLT_SWAP_MAX, user: bool = False) -> list[str]:
    """What to put before a command to run it, and all it starts, within ``limit`` bytes.

    ``OOMPolicy=continue``: the process that goes over is stopped, not the whole scope.
    ``--expand-environment=no`` (systemd 254): the command's own ``$`` stays as written.
    ``user`` asks the person's own service manager, for one who is not root.

    >>> scope_argv(2**30)[:3], scope_argv(2**30, user=True)[-7]
    (['systemd-run', '--scope', '--quiet'], '-p')
    """
    return [
        "systemd-run",
        *(["--user"] if user else []),
        "--scope",
        "--quiet",
        "--collect",
        "--expand-environment=no",
        f"--slice={SLICE}",
        *("-p", f"MemoryMax={limit}"),
        *("-p", f"MemorySwapMax={swap}"),
        *("-p", "OOMPolicy=continue"),
        "--",
    ]


def checked_scope(
    limit: int,
    *,
    platform: str | None = None,
    user: bool | None = None,
    environ: Mapping[str, str] | None = None,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> list[str]:
    """:func:`scope_argv` for this machine, proven: a scope is started with it, reads
    its own limit back and returns an argument unchanged. ``ValueError`` with the reason where the limit would not hold (no
    systemd, no cgroup v2, a service manager that may not limit memory), since a session
    started without the limit it was asked for is what the limit is there to prevent.

    ``environ`` (default: this process's) is where the person's service manager is looked
    up; one that says nothing of it, a scheduler's, gets the place systemd puts it."""
    platform = platform or sys.platform
    if platform != "linux":
        raise ValueError(
            "a memory limit needs Linux's systemd, and this machine has none: leave "
            "--memory-max (spawn_memory_max in the config file) out here"
        )
    if shutil.which("systemd-run") is None:
        raise ValueError(
            "a memory limit needs systemd-run, which is not on PATH: leave --memory-max "
            "(spawn_memory_max in the config file) out here"
        )
    user = os.geteuid() != 0 if user is None else user
    environ = os.environ if environ is None else environ
    argv = scope_argv(limit, user=user)
    # where the person's manager listens; a tmux server may not have it
    for name in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"):
        if user and (value := environ.get(name)):
            argv = ["env", f"{name}={value}", *argv]
            break
    else:
        if user and os.path.isdir(place := f"{RUNTIME_DIRS}/{os.geteuid()}"):
            argv = ["env", f"XDG_RUNTIME_DIR={place}", *argv]
    try:
        done = run(
            [*argv, "sh", "-c", _PROBE, "sh", _LITERAL],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_S,
            check=False,
        )
        held, _, literal = done.stdout.strip().partition("\n")
        said = done.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        held, literal, said = "", "", str(exc)
    # the kernel keeps a limit in whole pages
    if not held.isdigit() or not limit - 65536 <= int(held) <= limit:
        raise ValueError(
            "a memory limit does not hold on this machine, so nothing was started: "
            + (said[:300] or f"asked for {limit} bytes, the kernel says {held or 'none'}")
        )
    if literal != _LITERAL:
        raise ValueError(
            "systemd-run on this machine rewrites a command's $ signs, a prompt's "
            "included, so nothing was started: leave --memory-max out here"
        )
    return argv


def own_limit(
    *, proc: str | Path = "/proc/self/cgroup", root: str | Path = "/sys/fs/cgroup"
) -> int:
    """The limit in bytes of the :data:`SLICE` scope this process runs in, ``0`` when it
    is in none. ``proc`` is the cgroup file of the process to ask about."""
    return usage(proc=proc, root=root).get("limit", 0)


def usage(
    *, proc: str | Path = "/proc/self/cgroup", root: str | Path = "/sys/fs/cgroup"
) -> dict[str, int]:
    """``{"limit", "used"}`` in bytes of the :data:`SLICE` scope a process runs in, all
    it started included (``used`` left out where the kernel does not say); ``{}`` when it
    is in none. ``used`` counts file cache, which the kernel gives back before the limit
    stops anything."""
    try:
        lines = Path(proc).read_text(encoding="utf-8").splitlines()
        path = next(x[3:] for x in lines if x.startswith("0::"))
        parts = path.strip("/").split("/")
        if SLICE not in parts:
            return {}
        # what is right under the slice: the scope
        scope = Path(root, *parts[: parts.index(SLICE) + 2])
        found = {"limit": int((scope / "memory.max").read_text(encoding="utf-8"))}
    except (OSError, ValueError, StopIteration):
        return {}
    try:
        found["used"] = int((scope / "memory.current").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return found
