"""crowsnest's items as records for a retrieval index, so a search across tools finds them.

The page has its own search box, over what the page holds (the relations page's script).
Searching across tools ("the session that was fixing the parser", "the message I was
asked to approve yesterday") is an index's job, and an index takes any package's records
through a named callable. This is that callable::

    ir register crowsnest --records crowsnest.records:records \\
        --metadata-keys kind,short_id,title,session,project,time,state,link

One record per session (what it is called, what it last asked or said, where it works)
and one per message that waits, or waited, for its owner's approval. Each is
``{id, text, kind, short_id, title, session, project, time, state, link}``:

- ``id`` is the item's own (a session's node id, an intent's id), minted where the item
  was made, so a rebuild finds the same record;
- ``text`` is what an index reads: the title, then the words;
- ``kind`` is ``session``, ``ask`` (a session that waits on its owner) or ``approval``,
  and ``answer`` (a question the owner asked, with the reply) only when ``kinds`` names it:
  its words are the owner's own;
- ``short_id`` is what a person can say or type of the id;
- ``state`` is where it stands (``needs_you``, ``working``, ``exited``…; ``pending``,
  ``approved``, ``declined``, ``expired``… for an approval);
- ``link`` opens the item on the page people open (``[courier] approve_url``), built here
  and nowhere else: whoever shows a result shows this link and composes none. Without
  that page in the config it is ``""``.

``state`` takes these values: for a session its triage group (``needs_you``, ``working``,
``safe_to_close``, ``unclassified``…), or ``exited`` once it has ended; for an approval
what became of it (``pending``, ``approved``, ``declined``, ``expired``, ``withdrawn``…);
for an answer ``unread``, ``read``, ``unanswered`` or ``pending``.

Nothing is asked of a model, and nothing is written. Every text passes the check the
page's own text passes (:func:`crowsnest.live.publishable`: credential-shaped text is
withheld): a session's words where the relations document was made, a message's words
here. A settled message is exported with its words, as the page's log shows them, so
that a search finds what became of it.

>>> doc = {"nodes": [
...     {"id": "session:0a1b2c3d-1111", "type": "session", "data": {
...         "label": "parser", "group": "needs_you", "ask": "keep the old grammar?",
...         "project": "toolkit", "said_at": "2026-01-01T11:00:00Z"}},
...     {"id": "session:9f8e7d6c-2222", "type": "session", "data": {
...         "label": "docs-sweep", "status": "exited", "project": "docs"}},
...     {"id": "repo:acme/toolkit", "type": "repo", "data": {"label": "toolkit"}}]}
>>> held = [{"id": "20260101T111400Z-3f9a1c2e", "short": "3f9a", "kind": "tell",
...          "session": "parser", "text": "Rebase the branch.", "source": "voice",
...          "asked_at": "2026-01-01T11:14:00Z", "state": "pending"}]
>>> rows = list(records(page="https://x/crowsnest/", doc=doc, approvals=held))
>>> [(r["kind"], r["short_id"], r["title"], r["state"]) for r in rows]
[('ask', '0a1b2c3d', 'parser', 'needs_you'), ('session', '9f8e7d6c', 'docs-sweep', 'exited'), ('approval', '3f9a', 'Message to parser', 'pending')]
>>> rows[0]["link"], rows[2]["link"]
('https://x/crowsnest/#sel=session%3A0a1b2c3d-1111', 'https://x/crowsnest/#approvals/20260101T111400Z-3f9a1c2e')
>>> "keep the old grammar?" in rows[0]["text"] and rows[0]["text"].startswith("parser")
True
>>> set(rows[0]) == {"id", "text", *METADATA_KEYS}
True
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from urllib.parse import quote

__all__ = ["METADATA_KEYS", "item_link", "records"]

#: The record fields that are filters in an index (``ir``'s ``metadata_keys``).
METADATA_KEYS = (
    "kind",
    "short_id",
    "title",
    "session",
    "project",
    "time",
    "state",
    "link",
)

#: How many characters of a session's id a person is shown and told.
SHORT = 8

#: How much of a question titles its record.
TITLE = 160


def item_link(page: str, kind: str, item: str) -> str:
    """The address of one item on ``page`` (the page people open), or ``""`` without one.

    An approval is ``<page>/#approvals/<id>`` (:func:`crowsnest.intents.approval_link`);
    a session, or what it asks, is ``<page>/#sel=<node id>``, which opens its details; an
    answer is ``<page>/?answer=<id>``. The page takes ``?<kind>=<id>`` for every kind (an
    approval by its whole id, the others also by its start), and where it holds no such item
    it opens its search on the id.

    >>> item_link("https://x/crowsnest", "session", "session:ab-12")
    'https://x/crowsnest/#sel=session%3Aab-12'
    >>> item_link("https://x/crowsnest/", "approval", "key-1"), item_link("", "ask", "s")
    ('https://x/crowsnest/#approvals/key-1', '')
    >>> item_link("https://x/crowsnest/#approvals", "session", "session:ab-12")
    'https://x/crowsnest/#sel=session%3Aab-12'
    >>> item_link("https://x/crowsnest", "answer", "0f-1")
    'https://x/crowsnest/?answer=0f-1'
    """
    from crowsnest.intents import approval_link, page_base

    base = page_base(page)
    if not base:
        return ""
    if kind == "approval":
        return approval_link(base, item)
    if kind == "answer":
        join = "&" if "?" in base else "?"
        return f"{base}{join}answer={quote(str(item), safe='')}"
    return f"{base}#sel={quote(str(item), safe='')}"


def _page(config) -> str:
    """The page people open, as this machine's config names it, or ``""``."""
    from crowsnest.config import courier_settings

    try:
        return courier_settings(path=config).approve_url
    except (OSError, ValueError):
        return ""


def _approvals(page: str) -> list[dict]:
    """Every message the courier's copy of the store holds an approval record for; none
    on a machine that keeps no such copy."""
    from crowsnest import intents
    from crowsnest.courier import all_mirrors

    return [
        row
        for mirror in all_mirrors()  # one per store the courier here carries
        if (mirror / "intents").is_dir()
        for row in intents.approvals(store=mirror, page=page)
    ]


def _session(node: Mapping, page: str) -> dict:
    data = node.get("data") or {}
    waits = data.get("group") == "needs_you" or data.get("status") == "waiting"
    # what it asks, else what it last said, else what it waits for: the page's own order
    said = str(
        data.get("ask") or data.get("state") or data.get("waiting_for") or ""
    ).strip()
    label = str(data.get("label") or "")
    project = str(data.get("project") or "")
    plain = str(node["id"]).split(":", 1)[-1]
    return {
        "id": str(node["id"]),
        "text": "\n".join(part for part in (label, said, project) if part),
        "kind": "ask" if waits else "session",
        "short_id": plain.lstrip("~")[:SHORT],  # an ended session's id starts with a mark
        "title": label,
        "session": label,
        "project": project,
        "time": str(data.get("said_at") or data.get("since") or ""),
        "state": str(
            data.get("group")
            if data.get("status") != "exited" and data.get("group")
            else data.get("status") or ""
        ),
        "link": item_link(page, "session", str(node["id"])),
    }


def _approval(row: Mapping, page: str) -> dict:
    from crowsnest.live import publishable_line

    def said(key: str, other: str = "") -> str:
        return publishable_line(str(row.get(key) or "")) or other

    kind = row.get("kind")
    if kind == "limit":
        title = f"Limit raise for {said('source', 'a source')}"
    elif kind == "action":
        title = f"Held action: {said('action', 'an action')}"
    else:
        title = f"Message to {said('session', 'a session')}"
    words = said("text")
    return {
        "id": str(row["id"]),
        "text": "\n".join(part for part in (title, words) if part),
        "kind": "approval",
        "short_id": str(row.get("short") or ""),
        "title": title,
        "session": said("session"),
        "project": "",
        "time": str(row.get("asked_at") or row.get("at") or ""),
        "state": str(row.get("state") or ""),
        "link": row.get("link") or item_link(page, "approval", str(row["id"])),
    }


def _answer(row: Mapping, page: str) -> dict:
    from crowsnest.live import publishable, publishable_line

    asked, said = (
        publishable_line(str(row.get(k) or "")) for k in ("question", "answer")
    )
    state = str(row.get("state") or "")
    if state == "answered":
        state = "unread" if row.get("probably_unread") else "read"
    item = str(row.get("item") or "")
    return {
        "id": item,
        "text": "\n".join(part for part in (asked, said) if part),
        "kind": "answer",
        "short_id": item[:SHORT],
        "title": " ".join(asked.split())[:TITLE],
        "session": publishable(str(row.get("label") or "")),
        "project": "",
        "time": str(row.get("answered_at") or row.get("asked_at") or ""),
        "state": state,
        "link": item_link(page, "answer", item),
    }


def _answers(*, all_homes: bool, config) -> list[dict]:
    """The owner's questions of the last two weeks, each with the id its row copies."""
    from crowsnest import tools
    from crowsnest.report import question_marks

    rows = tools.questions(all_homes=all_homes, config=config)["questions"]
    marks = question_marks(rows, row_context=tools.dflt_row_context(config=config))
    return [{**row, "item": mark.get("item") or ""} for row, mark in zip(rows, marks)]


def records(
    *,
    page: str | None = None,
    config: str | Path | None = None,
    doc: Mapping | None = None,
    approvals: Iterable[Mapping] | None = None,
    answers: Iterable[Mapping] | None = None,
    all_homes: bool = True,
    kinds: Iterable[str] | None = None,
) -> Iterator[dict]:
    """One record per session and per approval, for a retrieval index (see the module).

    ``page`` is the address of the page people open, which the links are made from
    (default: the config's ``[courier] approve_url``). ``doc`` is a relations document
    (default: :func:`crowsnest.tools.relations` of every home, read now); ``approvals``
    are the messages with an approval record (default: the courier's own copy of the
    store on this machine, :func:`crowsnest.intents.approvals`). ``kinds`` keeps only
    records of those kinds (``session``, ``ask``, ``approval``, ``answer``); asked for
    approvals alone, the sessions are not read at all, which is the slow part. Answers come
    only when ``kinds`` names them (``answers``: rows of :func:`crowsnest.tools.questions`
    with their ``item`` id, default read now).
    """
    want = None if kinds is None else set(kinds)
    if page is None:
        page = _page(config)
    if want is None or want & {"session", "ask"}:
        if doc is None:
            from crowsnest import tools

            doc = tools.relations(all_homes=all_homes, config=config)
        for node in doc.get("nodes") or ():
            if node.get("type") != "session":
                continue
            made = _session(node, page)
            if want is None or made["kind"] in want:
                yield made
    if want is None or "approval" in want:
        for row in _approvals(page) if approvals is None else approvals:
            yield _approval(row, page)
    if want is not None and "answer" in want:
        asked = (
            _answers(all_homes=all_homes, config=config) if answers is None else answers
        )
        for row in asked:
            if row.get("item"):
                yield _answer(row, page)
