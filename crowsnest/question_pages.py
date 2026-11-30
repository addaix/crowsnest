"""Read-only pages of the sessions that hold an answer you have not read (#235).

A card of *Your questions* links to the session, never to the answer, and not at all once
the session has exited. This module makes the page it can link to: for each session with an
answer probably unread (or a question put off to Later), the transcript rendered by
:func:`openloops.session_page.session_page` as one script-free page, with an anchor on the
turn the question was asked in (``<address>/<session id>.html#t-<prompt id>``).

**A rendered session is the most private thing this package publishes** (ADR-016 in
openloops, and the rules of the design note):

- off unless ``[questions] pages = true`` *and* the config names where they go and the
  address they are served at; the destination is the person's, never a default, never an
  artifact or a share;
- only sessions that need one: a session whose questions have left the register has its
  page removed on the next run, and the folder is replaced whole, never appended to;
- prompts and replies only (what ``session_page`` leaves in), credential-shaped text
  withheld and counted by it; nothing from a page goes to any model;
- the page's store keeps ids, never text, as it does for every question.

Three seams, one keyword each: ``render`` (``records, focus -> html``; default
``session_page``), ``locate`` (``row -> Path | None``, where its transcript is) and ``root``
(where the pages are kept before they are sent).
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path

__all__ = ["dflt_root", "link", "wanted", "write"]

#: A session id is a file name here, so only what a file name may hold.
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")

#: The file extension of a page: the only files the destination's sync ever touches.
SUFFIX = ".html"


def dflt_root() -> Path:
    """``<data dir>/questions/pages``: where the pages are made before they are sent."""
    from crowsnest.paths import data_dir

    return data_dir() / "questions" / "pages"


def wanted(
    rows: Sequence[Mapping],
    marks: Sequence[Mapping],
    *,
    locate: Callable[[Mapping], Path | None],
) -> dict[str, dict]:
    """The sessions that get a page, each ``{"focus", "transcript"}``.

    ``marks`` are what the person's record says of each row (:func:`crowsnest.report.
    question_marks`, in the same order). A session is wanted when a question of it is an
    answer probably unread, or put off to Later, and its transcript is where ``locate``
    says. ``focus`` is the prompt id of its newest such question.
    """
    from crowsnest import attention

    found: dict[str, dict] = {}
    for row, mark in zip(rows, marks, strict=True):
        sid = str(row.get("session_id") or "")
        if sid in found or not _SAFE_ID.fullmatch(sid):
            continue
        if not (mark.get("probably_unread") or mark.get("shown") == attention.LATER):
            continue
        path = locate(row)
        if path is None or not Path(path).is_file():
            continue
        found[sid] = {"focus": str(row.get("prompt_uuid") or ""), "transcript": str(path)}
    return found


def link(rows: Iterable[Mapping], pages: Mapping[str, Mapping], *, href: str) -> list[dict]:
    """``rows`` with ``read_url`` on each whose session has a page: ``<href><session>.html``
    ``#`` the turn's anchor. A row of any other session is returned as it was."""
    from openloops.session_page import turn_anchor

    base = href if href.endswith("/") else href + "/"
    out = []
    for row in rows:
        sid = str(row.get("session_id") or "")
        if sid in pages and row.get("prompt_uuid"):
            row = {
                **row,
                "read_url": f"{base}{sid}{SUFFIX}#{turn_anchor(str(row['prompt_uuid']))}",
            }
        out.append(dict(row))
    return out


def write(
    pages: Mapping[str, Mapping],
    *,
    root: str | Path | None = None,
    render: Callable[..., str] | None = None,
) -> dict:
    """Render each wanted session into ``root`` and remove every other page there.

    The folder is replaced whole: a page whose questions have left the register does not
    stay. Files are kept readable by their owner only. A transcript that cannot be read
    is left out, and counted, never fatal. Returns ``{"written": [ids], "removed": n,
    "failed": n}``.
    """
    if render is None:
        from openloops.exchanges import load_records
        from openloops.session_page import session_page

        def render(path: str, focus: str) -> str:
            return session_page(load_records(Path(path)), focus=focus or None)

    folder = Path(dflt_root() if root is None else root).expanduser()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    written, failed = [], 0
    for sid, info in pages.items():
        try:
            html = render(str(info["transcript"]), str(info.get("focus") or ""))
        except (OSError, ValueError):
            failed += 1
            continue
        target = folder / f"{sid}{SUFFIX}"
        tmp = target.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(html)
        tmp.replace(target)
        written.append(sid)
    removed = 0
    for stale in folder.glob(f"*{SUFFIX}"):
        if stale.stem not in written:
            stale.unlink()
            removed += 1
    return {"written": written, "removed": removed, "failed": failed}
