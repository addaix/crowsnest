"""Recent sessions (#514): one record per closed session, to find it again and go back.

A session closed by the reaper or by name (:func:`crowsnest.guard._close_each`, the one
loop that ends sessions) is written here first, when ``[guard] recent_days`` is above 0:
who and where it was, what its ledger says it did and left open, and how to get back to
it (the resume line, the resume id, the claude.ai link). Records older than the window
are dropped at each write. A finder reads this small window (:func:`find`, ``crowsnest
recent QUERY``) before any deep search over transcripts.

The store is a ``MutableMapping[str, dict]`` keyed by session id (``store=`` on every
function), by default one JSON file per session under ``data_dir()/recent/``. A record
holds the ledger's words and metadata, never transcript text. Off by default
(``recent_days = 0``): nothing is written.
"""

from __future__ import annotations

import calendar
import contextlib
import json
import os
import re
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, MutableMapping
from pathlib import Path
from typing import TYPE_CHECKING

from crowsnest.paths import data_dir

if TYPE_CHECKING:
    from crowsnest.registry import LiveSession

__all__ = [
    "DFLT_DAYS",
    "MAX_DAYS",
    "dflt_store",
    "find",
    "prune",
    "recent_dir",
    "record_of",
    "remember",
    "stamp",
]

#: The window a reader uses when the config names none.
DFLT_DAYS = 30
#: The longest window ``[guard] recent_days`` takes.
MAX_DAYS = 365
#: A key that may become a file name: a session id.
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_STAMP = "%Y-%m-%dT%H:%M:%SZ"
#: The fields a query is matched against.
_SEARCHED = ("name", "home", "cwd", "repo", "did", "said", "open", "files")


def stamp(epoch: float) -> str:
    """``epoch`` as the UTC text a record keeps.

    >>> stamp(0)
    '1970-01-01T00:00:00Z'
    """
    return time.strftime(_STAMP, time.gmtime(epoch))


def _epoch(text: object) -> float | None:
    try:
        return float(calendar.timegm(time.strptime(str(text), _STAMP)))
    except (ValueError, OverflowError):
        return None


def recent_dir(root: str | Path | None = None) -> Path:
    """Where the default store keeps its files: ``data_dir()/recent``."""
    return Path(root) if root is not None else data_dir() / "recent"


class _Files(MutableMapping):
    """One JSON file per session id, written atomically; other files are not keys."""

    def __init__(self, folder: Path):
        self.folder = folder

    def _path(self, key: str) -> Path:
        if not isinstance(key, str) or not _KEY.match(key):
            raise KeyError(key)
        return self.folder / f"{key}.json"

    def __getitem__(self, key: str) -> dict:
        try:
            return json.loads(self._path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KeyError(key) from exc

    def __setitem__(self, key: str, value: Mapping) -> None:
        path = self._path(key)
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{key}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps(dict(value), ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise

    def __delitem__(self, key: str) -> None:
        try:
            self._path(key).unlink()
        except OSError as exc:
            raise KeyError(key) from exc

    def __iter__(self) -> Iterator[str]:
        try:
            names = sorted(os.listdir(self.folder))
        except OSError:
            return
        for name in names:
            if name.endswith(".json") and _KEY.match(name[:-5]):
                yield name[:-5]

    def __len__(self) -> int:
        return sum(1 for _ in self)


def dflt_store(root: str | Path | None = None) -> MutableMapping[str, dict]:
    """The records on this machine: one JSON file per session id under :func:`recent_dir`."""
    return _Files(recent_dir(root))


def _repo(cwd: str) -> str:
    from crowsnest.tools import repo_url

    return repo_url(cwd)


def _ledger(name: str) -> Mapping:
    from crowsnest.ledger import read_ledger

    return read_ledger(name)["fields"] if name else {}


def record_of(
    session: LiveSession,
    closed: Mapping,
    *,
    repo_of: Callable[[str], str] = _repo,
    ledger_of: Callable[[str], Mapping] = _ledger,
) -> dict:
    """The record for ``session``, closed as ``closed`` says (an entry of ``reaped.jsonl``)."""
    from crowsnest.questions import bridge_url

    fields = ledger_of(session.name) or {}
    record = {
        "v": 1,
        "session_id": session.session_id,
        "name": session.label,
        "home": session.home,
        "cwd": session.cwd,
        "repo": repo_of(session.cwd) if session.cwd else "",
        "closed_at": str(closed.get("at") or stamp(time.time())),
        "by": str(closed.get("by") or ""),
        "did": str(fields.get("state") or ""),
        "said": str(fields.get("last_said") or ""),
        "open": str(fields.get("open_questions") or ""),
        "files": str(fields.get("files_touched") or ""),
        "resume": str(closed.get("resume") or ""),
        "link": bridge_url(session.bridge_session_id or ""),
    }
    if closed.get("why"):
        record["why"] = str(closed["why"])
    return record


def prune(
    store: MutableMapping[str, dict], *, days: float, now: float | None = None
) -> list[str]:
    """Drop the records closed more than ``days`` ago; the keys dropped. A record whose
    time cannot be read is kept: it is never guessed old."""
    now = time.time() if now is None else now
    gone = []
    for key in list(store):
        try:
            when = _epoch(store[key].get("closed_at"))
        except (KeyError, AttributeError):
            continue
        if when is not None and now - when > days * 86400:
            with contextlib.suppress(KeyError):
                del store[key]
            gone.append(key)
    return gone


def remember(
    session: LiveSession,
    closed: Mapping,
    *,
    days: float,
    store: MutableMapping[str, dict] | None = None,
    now: float | None = None,
    **record_kwargs,
) -> dict:
    """Write ``session``'s record and drop what has left the window; the record."""
    store = dflt_store() if store is None else store
    record = record_of(session, closed, **record_kwargs)
    store[session.session_id] = record
    prune(store, days=days, now=now)
    return record


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 1]


def find(
    query: str = "",
    *,
    days: float = DFLT_DAYS,
    store: Mapping[str, dict] | None = None,
    now: float | None = None,
    limit: int | None = None,
) -> list[dict]:
    """The records closed within ``days``, newest first; with a ``query``, only those
    holding at least one of its words, most words first, each with its ``match`` count.

    A record that cannot be read or dated is skipped.
    """
    store = dflt_store() if store is None else store
    now = time.time() if now is None else now
    wanted = sorted(set(_words(query)))
    found = []
    for key in list(store):
        try:
            doc = dict(store[key])
        except (KeyError, TypeError, ValueError):
            continue
        when = _epoch(doc.get("closed_at"))
        if when is None or now - when > days * 86400:
            continue
        if wanted:
            held = set(_words(" ".join(str(doc.get(f) or "") for f in _SEARCHED)))
            doc["match"] = sum(1 for w in wanted if w in held)
            if not doc["match"]:
                continue
        found.append((doc.get("match", 0), when, doc))
    found.sort(key=lambda t: (-t[0], -t[1]))
    docs = [d for _, _, d in found]
    return docs[:limit] if limit else docs
