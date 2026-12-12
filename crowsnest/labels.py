"""Labels on inbox items: put an ask or an answer out of view, or keep it close, without deleting it.

The owner's record of an item (:mod:`crowsnest.attention`) carries, in its ``ext`` object, one
more thing a page may write: ``labels``, an entry ``{"ids": [...], "rev": ..., "at": ...}``.

- ``ids`` are label ids. A label is a path: ``archive/done`` belongs to the family ``archive``
  by its first segment, so a specific label carries its family without anything else stored.
  A family of :data:`SCHEME` may *hide* its items (they leave the inbox's lists and are kept)
  and may share a *slot* with others (an item is archived or saved, not both). Ids outside
  every family are free labels; ``copied`` is one the page sets itself.
- ``rev`` is the item's revision when it was labelled. A hiding label holds only while the item
  stays as it was: when a session asks something new, or an answer changes, the item comes back
  (:func:`effective`), the same rule as ``done`` in the attention record.
- ``at`` is when the entry was written, an ISO instant. :func:`crowsnest.attention.import_docs`
  keeps the newer entry whichever document wins, so a label is not lost to a mark made
  elsewhere in the same minute.

The scheme here is crowsnest's own and travels one way: the page's label component is built
with it; Python reads it only to know which families hide. The page's
side is ``crowsnest/data/relations/page.js``; the component is ``@zodal/ui-vanilla``'s
labelled rows, vendored beside it.

>>> effective({"ids": ["archive/done", "copied"], "rev": "r1", "at": "2026-12-12T10:00:00Z"}, rev="r1")
['archive/done', 'copied']
>>> effective({"ids": ["archive/done", "copied"], "rev": "r1", "at": "2026-12-12T10:00:00Z"}, rev="r2")
['copied']
>>> hidden(["archive"]), hidden(["saved/pinned"])
(True, False)
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping, MutableMapping
from typing import Any

#: The key of the labels entry in an attention document's ``ext`` object.
LABELS_KEY = "labels"

#: The separator between a family and its specific label.
SEPARATOR = "/"

#: The label of an item the owner deleted from the archive: it is on no list of the page
#: any more, and still in its session, which nothing here ever deletes. Like a hiding label
#: it holds only while the item stays as it was.
DELETED = "deleted"

#: The most labels one item may hold: what a page wrote is input.
MAX_LABELS = 12

#: The longest segment of a label id (the label component's own limit), and so the longest
#: id: a family, the separator, a specific label.
MAX_SEGMENT_LENGTH = 40
MAX_ID_LENGTH = 2 * MAX_SEGMENT_LENGTH + len(SEPARATOR)

#: The ``updated_at`` a page gives a document it makes to hold an item's labels where its
#: store has no record of the item: older than any record, so the first real record of the
#: item wins the import, and takes the labels with it (:func:`crowsnest.attention.import_docs`).
NO_RECORD_AT = "1970-01-01T00:00:00.000Z"

#: Ids a label typed by the owner may not take: the names of the inbox's own lists. The
#: page's label component refuses them (its scheme's ``reserved``), and so does
#: :func:`read_entry`, since a page wrote what it reads.
RESERVED = ("asks", "answers", "all", "main")


def is_label_id(label: Any) -> bool:
    """Whether ``label`` is a label id: one or two lowercase segments, each starting with a
    letter or a digit and made of letters (with their combining marks), digits and ``-_+#``.

    >>> [is_label_id(x) for x in ("archive/done", "wait-for-bob", "c++", "Archive", "a/b/c", "", 3)]
    [True, True, True, False, False, False, False]
    """
    if not isinstance(label, str) or not 0 < len(label) <= MAX_ID_LENGTH:
        return False
    parts = label.split(SEPARATOR)
    return len(parts) <= 2 and all(_is_segment(part) for part in parts)


def _is_segment(part: str) -> bool:
    return (
        0 < len(part) <= MAX_SEGMENT_LENGTH
        and part == part.lower()
        and part[0].isalnum()
        and all(
            ch.isalnum() or ch in "-_+#" or unicodedata.category(ch).startswith("M")
            for ch in part
        )
    )


#: The families and names the inbox offers: Archive puts an item out of view and keeps it,
#: Saved keeps it close, Copied marks that its text or its reference was taken elsewhere.
#: The same shape as ``TRIAGE_LABEL_SCHEME`` of ``@zodal/ui`` (``LabelScheme``).
SCHEME: dict[str, Any] = {
    "families": [
        {
            "id": "archive",
            "name": "Archive",
            "verb": "Archive",
            "undoVerb": "Unarchive",
            "appliedText": "Archived",
            "removedText": "Back in the inbox",
            "icon": "archive",
            "undoIcon": "archive-restore",
            "description": "Out of the inbox, kept",
            "side": "trailing",
            "hides": True,
            "slot": "disposition",
            "labels": [
                {
                    "id": "archive/done",
                    "name": "Done",
                    "icon": "circle-check",
                    "description": "Handled",
                },
                {
                    "id": "archive/stale",
                    "name": "Stale",
                    "icon": "circle-x",
                    "description": "No longer relevant",
                },
                {
                    "id": "archive/filed",
                    "name": "Filed",
                    "icon": "library",
                    "description": "Kept for reference",
                },
                {
                    "id": "archive/noise",
                    "name": "Noise",
                    "icon": "bell-off",
                    "description": "Never needed it",
                },
            ],
        },
        {
            "id": "saved",
            "name": "Saved",
            "verb": "Save",
            "undoVerb": "Unsave",
            "appliedText": "Saved",
            "removedText": "Unsaved",
            "icon": "bookmark",
            "undoIcon": "bookmark-minus",
            "description": "Worth coming back to",
            "side": "leading",
            "slot": "disposition",
            "labels": [
                {
                    "id": "saved/pinned",
                    "name": "Pinned",
                    "icon": "pin",
                    "description": "Stays at the top",
                },
                {
                    "id": "saved/follow-up",
                    "name": "Follow up",
                    "icon": "flag",
                    "description": "I have to act on it",
                },
            ],
        },
    ],
    "marks": [
        {
            "id": "copied",
            "name": "Copied",
            "icon": "copy-check",
            "description": "Taken elsewhere",
        },
        # Set by the page's Delete, never typed: being a mark keeps the name from being
        # taken by a label of the owner's own, which would take the item off every list.
        {"id": DELETED, "name": "Deleted", "icon": "trash"},
    ],
    "reserved": list(RESERVED),
}


def head(label: str) -> str:
    """A label's first segment: its family's id when it has a family.

    >>> head("archive/done"), head("urgent")
    ('archive', 'urgent')
    """
    return label.split(SEPARATOR, 1)[0]


def hiding() -> frozenset[str]:
    """The ids of the families whose items leave the inbox's lists.

    >>> sorted(hiding())
    ['archive']
    """
    return frozenset(str(f.get("id")) for f in SCHEME["families"] if f.get("hides"))


def _takes_away(label: str) -> bool:
    """Whether ``label`` takes its item out of the inbox's lists (a hiding family's, or deleted)."""
    return head(label) in hiding() or label == DELETED


def hidden(ids: Iterable[str]) -> bool:
    """Whether an item holding ``ids`` is out of the inbox's lists."""
    return any(_takes_away(label) for label in ids)


def gone(ids: Iterable[str]) -> bool:
    """Whether an item holding ``ids`` is on no list at all: the owner deleted it.

    >>> gone(["archive/done", "deleted"]), gone(["archive/done"])
    (True, False)
    """
    return DELETED in ids


def read_entry(doc: Mapping | None) -> dict | None:
    """The labels entry of an attention document, or ``None`` when it has none worth reading.

    A page wrote it, so it is input: ids that are not label ids or that name one of the
    inbox's own lists (:data:`RESERVED`) are dropped, and so is anything past
    :data:`MAX_LABELS`, the labels that take the item out of view being kept first.

    >>> read_entry({"ext": {"labels": {"ids": ["saved", "No Good", 3, "asks"], "rev": "ab", "at": "t"}}})
    {'ids': ['saved'], 'rev': 'ab', 'at': 't'}
    >>> read_entry({"ext": {"session_id": "x"}}) is None
    True
    """
    ext = (doc or {}).get("ext")
    entry = ext.get(LABELS_KEY) if isinstance(ext, Mapping) else None
    if not isinstance(entry, Mapping) or not isinstance(entry.get("ids"), list):
        return None
    ids: list[str] = []
    for label in entry["ids"]:
        if is_label_id(label) and label not in ids and label not in RESERVED:
            ids.append(label)
    if len(ids) > MAX_LABELS:  # never lose what hides the item to twelve labels before it
        ids.sort(key=lambda label: not _takes_away(label))
    rev, at = entry.get("rev"), entry.get("at")
    return {
        "ids": ids[:MAX_LABELS],
        "rev": rev if isinstance(rev, str) else "",
        "at": at if isinstance(at, str) else "",
    }


def _said_since(said_at: str, at: str) -> bool:
    """Whether the instant ``said_at`` is later than the instant ``at``. A bare date, an
    unknown time or anything unreadable is not: only a known instant brings an item back.

    >>> _said_since("2026-12-12T10:00:00Z", "2026-12-12T09:00:00Z"), _said_since("2026-12-13", "2026-12-12T09:00:00Z")
    (True, False)
    """
    from crowsnest import attention

    if "T" not in str(said_at) or "T" not in str(at):
        return False
    try:
        return attention.instant(str(said_at)) > attention.instant(str(at))
    except ValueError:
        return False


def effective(entry: Mapping | None, *, rev: str = "", said_at: str = "") -> list[str]:
    """The labels an item holds now: a hiding label lapses once the item says something new.

    ``rev`` is the item's revision today and ``said_at`` when it last spoke (an ask's own
    time, an answer's). The item said something new when its revision differs from the
    entry's, or when it spoke after the entry was written: a session that asks the same
    words again has the same revision, and still asks again. An entry written before that
    keeps its other labels (a saved item stays saved); only what took it out of view goes.

    >>> held = {"ids": ["archive/done", "saved"], "rev": "r1", "at": "2026-12-12T09:00:00Z"}
    >>> effective(held, rev="r1"), effective(held, rev="r2")
    (['archive/done', 'saved'], ['saved'])
    >>> effective(held, rev="r1", said_at="2026-12-12T10:00:00Z")
    ['saved']
    """
    if not entry:
        return []
    ids = [str(label) for label in entry.get("ids") or ()]
    same = not rev or not entry.get("rev") or entry.get("rev") == rev
    if same and not _said_since(said_at, str(entry.get("at") or "")):
        return ids
    return [label for label in ids if not _takes_away(label)]


def of_items(
    items: Iterable[str], *, store: MutableMapping | None = None
) -> dict[str, dict]:
    """The labels entry of each of ``items`` that has one, read from the attention store.

    An item with no record, no entry or an unreadable document is left out. An entry whose
    labels were all taken off is kept: its ``at`` says the item was cleared, and when.
    """
    from crowsnest import attention

    found: dict[str, dict] = {}
    for item in items:
        if not item or item in found or not attention.is_item_id(item):
            continue
        try:
            entry = read_entry(attention.read_doc(item, store=store))
        except ValueError:
            continue
        if entry:
            found[item] = entry
    return found
