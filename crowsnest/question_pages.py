"""Read-only pages of the sessions that hold an answer you have not read (#235).

A card of *Your questions* links to the session, never to the answer, and not at all once
the session has exited. This module makes the page it can link to: for each session with an
answer probably unread (or a question put off to Later), the transcript rendered by
:func:`openloops.session_page.session_page` as one script-free page, with an anchor on the
turn the question was asked in (``<address>/session-<id>.html#t-<prompt id>``).

**A rendered session is the most private thing this package publishes** (ADR-016 in
openloops, and the rules of the design note):

- off unless ``[questions] pages = true`` *and* the config names where they go and the
  address they are served at; the destination is the person's, never a default, never an
  artifact or a share;
- only sessions that need one: a session whose questions have left the register has its
  page removed on the next run, and the folder is replaced whole, never appended to;
- every file is named ``session-<id>.html``, and that name is the only thing a sync ever
  deletes at the destination: the report, the questions page and anything else that lives
  beside them cannot match it;
- prompts and replies only (what ``session_page`` leaves in), credential-shaped text
  withheld and counted by it; nothing from a page goes to any model;
- the page's store keeps ids, never text, as it does for every question.

Three seams, one keyword each: ``render`` (``transcript path, focus -> html``; default
``session_page``), ``locate`` (``row -> Path | None``, where its transcript is) and ``root``
(where the pages are kept before they are sent).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path

__all__ = ["PATTERN", "dflt_root", "link", "page_name", "wanted", "write"]

#: A session id is part of a file name here, so only what a file name may hold.
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")

#: Every page is ``session-<id>.html``, and nothing else is ever deleted at a destination.
PREFIX, SUFFIX = "session-", ".html"
PATTERN = f"{PREFIX}*{SUFFIX}"

#: What the staging folder remembers of each page, to skip a transcript that did not change.
_STATE = ".pages.json"


def dflt_root() -> Path:
    """``<data dir>/questions/pages``: where the pages are made before they are sent."""
    from crowsnest.paths import data_dir

    return data_dir() / "questions" / "pages"


def page_name(home: str, session_id: str) -> str:
    """The page's file name (without the suffix): ``session-<home>-<id>`` for a named
    home, so two homes holding the same session id never share a page.

    >>> page_name("", "ab-1"), page_name("work", "ab-1"), page_name("a b/c", "x")
    ('session-ab-1', 'session-work-ab-1', 'session-a_b_c-x')
    """
    slug = re.sub(r"[^A-Za-z0-9_-]", "_", str(home or ""))[:40]
    return f"{PREFIX}{slug + '-' if slug else ''}{session_id}"


def wanted(
    rows: Sequence[Mapping],
    marks: Sequence[Mapping],
    *,
    locate: Callable[[Mapping], Path | None],
) -> dict[str, dict]:
    """The sessions that get a page, ``{page name: {"focus", "transcript"}}``.

    ``marks`` are what the person's record says of each row (:func:`crowsnest.report.
    question_marks`, in the same order). A session is wanted when a question of it is an
    answer probably unread, or put off to Later, and its transcript is where ``locate``
    says. ``focus`` is the prompt id of its newest such question.
    """
    from crowsnest import attention

    found: dict[str, dict] = {}
    for row, mark in zip(rows, marks, strict=True):
        sid = str(row.get("session_id") or "")
        if not _SAFE_ID.fullmatch(sid):
            continue
        name = page_name(str(row.get("home") or ""), sid)
        if name in found:
            continue
        if not (mark.get("probably_unread") or mark.get("shown") == attention.LATER):
            continue
        path = locate(row)
        if path is None or not Path(path).is_file():
            continue
        found[name] = {
            "focus": str(row.get("prompt_uuid") or ""),
            "transcript": str(path),
        }
    return found


def link(rows: Iterable[Mapping], pages: Iterable[str], *, href: str) -> list[dict]:
    """``rows`` with ``read_url`` on each whose session has a page (``pages`` are the page
    names that exist): ``<href><name>.html#`` the turn's anchor. A row of any other session
    is returned as it was."""
    from openloops.session_page import turn_anchor

    have = set(pages)
    base = href if href.endswith("/") else href + "/"
    out = []
    for row in rows:
        name = page_name(str(row.get("home") or ""), str(row.get("session_id") or ""))
        if name in have and row.get("prompt_uuid"):
            row = {
                **row,
                "read_url": f"{base}{name}{SUFFIX}#{turn_anchor(str(row['prompt_uuid']))}",
            }
        out.append(dict(row))
    return out


@contextlib.contextmanager
def _one_at_a_time(folder: Path):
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


def _fingerprint(path: str, focus: str) -> list:
    stat = Path(path).stat()
    return [stat.st_size, stat.st_mtime_ns, focus]


def write(
    pages: Mapping[str, Mapping],
    *,
    root: str | Path | None = None,
    render: Callable[..., str] | None = None,
) -> dict:
    """Render each wanted session into ``root`` and remove every other page there.

    The folder is replaced whole: a page whose questions have left the register does not
    stay. A page whose transcript has not changed (size, time, focus) is not rendered
    again, and a page whose text did not change is not rewritten, so the destination's sync
    has nothing to copy. Files are kept readable by their owner only. A transcript that
    cannot be rendered is left out, and counted, never fatal. Returns ``{"written":
    [names], "removed": n, "failed": n}``; ``written`` is every page that exists.
    """
    if render is None:
        from openloops.exchanges import load_records
        from openloops.session_page import session_page

        def render(path: str, focus: str) -> str:
            return session_page(load_records(Path(path)), focus=focus or None)

    folder = Path(dflt_root() if root is None else root).expanduser()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _one_at_a_time(folder):
        try:
            state = json.loads((folder / _STATE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        kept, written, failed = {}, [], 0
        for name, info in pages.items():
            target = folder / f"{name}{SUFFIX}"
            try:
                finger = _fingerprint(
                    str(info["transcript"]), str(info.get("focus") or "")
                )
                if state.get(name) == finger and target.is_file():
                    written.append(name)
                    kept[name] = finger
                    continue
                html = render(str(info["transcript"]), str(info.get("focus") or ""))
                _replace(target, html)
            except Exception:  # noqa: BLE001 -- one bad transcript never stops the others
                failed += 1
                continue
            written.append(name)
            kept[name] = finger
        removed = 0
        for stale in [*folder.glob(PATTERN), *folder.glob("*.tmp")]:
            if stale.suffix == ".tmp" or stale.stem not in written:
                stale.unlink()
                removed += stale.suffix != ".tmp"
        _replace(folder / _STATE, json.dumps(kept))
    return {"written": written, "removed": removed, "failed": failed}


def _replace(target: Path, text: str) -> None:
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
