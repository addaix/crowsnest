"""A folder of files made here before they are sent: one run at a time, whole files only.

What :mod:`crowsnest.question_pages` and :mod:`crowsnest.session_logs` share. The files are
private: they are made readable by their owner alone, and never seen half written.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path

__all__ = ["one_at_a_time", "replace"]


@contextlib.contextmanager
def one_at_a_time(folder: Path):
    """An exclusive lock on the folder for one run, where the platform has one: a
    scheduled publish and a manual one would otherwise sweep each other's pages."""
    try:
        import fcntl
    except ImportError:  # Windows: no lock; the staging names are per-run
        yield
        return
    with open(folder / ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def replace(target: Path, text: str) -> None:
    """Write ``text`` to ``target`` through a private temp file of this run's own (mode
    0600), unless it already says exactly that."""
    try:
        if target.read_text(encoding="utf-8") == text:
            return
    except (OSError, ValueError):
        pass
    fd, name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")  # 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        Path(name).replace(target)
    except BaseException:
        with contextlib.suppress(OSError):
            Path(name).unlink()
        raise
