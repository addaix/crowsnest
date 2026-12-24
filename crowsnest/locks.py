"""One process at a time: a file lock for a tick (the lander, a cadence), and one that
waits its turn, for a file two processes rewrite.

``held(path)`` yields ``True`` when this process holds the lock at ``path``, ``False``
when another does. Without ``fcntl`` (not POSIX) there is no lock to take and it yields
``True``, as the courier's lock does: a timer on such a machine runs one tick at a time
anyway. ``waited(path)`` is the same lock for a short read and write that must not be
skipped: it waits for the other process, up to ``timeout`` seconds.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def held(path: str | Path):
    """Yield whether this process holds the exclusive lock on ``path`` (made if absent).

    >>> import tempfile, os
    >>> where = os.path.join(tempfile.mkdtemp(), 'tick.lock')
    >>> with held(where) as mine:
    ...     mine
    True
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:
        yield True
        return
    with path.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


#: How long :func:`waited` waits, and how often it looks. What it guards takes
#: milliseconds, so a longer wait means that the other process hangs.
WAIT_S = 5.0
_LOOK_EVERY_S = 0.01


@contextmanager
def waited(path: str | Path, *, timeout: float = WAIT_S):
    """Hold the exclusive lock on ``path`` (made if absent) while the block runs, waiting
    for whoever has it; yield whether it is held.

    After ``timeout``, or where the lock cannot be made or taken, the block runs without
    it: a hook must neither hang nor drop what it was going to write. Not re-entrant: a
    block that takes the same lock again waits the whole ``timeout``.

    >>> import tempfile, os
    >>> where = os.path.join(tempfile.mkdtemp(), 'page.lock')
    >>> with waited(where) as mine, waited(where, timeout=0) as again:
    ...     mine, again
    (True, False)
    """
    path = Path(path)
    try:
        import fcntl
    except ImportError:
        yield True
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a")
    except OSError:
        yield False
        return
    with handle:
        until = time.monotonic() + timeout
        mine = False
        while not mine:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                mine = True
            except BlockingIOError:
                if time.monotonic() >= until:
                    break
                time.sleep(_LOOK_EVERY_S)
            except OSError:  # a filesystem with no locks
                break
        try:
            yield mine
        finally:
            if mine:
                fcntl.flock(handle, fcntl.LOCK_UN)
