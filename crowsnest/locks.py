"""One process at a time: a non-blocking file lock for a tick (the lander, a cadence).

``held(path)`` yields ``True`` when this process holds the lock at ``path``, ``False``
when another does. Without ``fcntl`` (not POSIX) there is no lock to take and it yields
``True``, as the courier's lock does: a timer on such a machine runs one tick at a time
anyway.
"""

from __future__ import annotations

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
