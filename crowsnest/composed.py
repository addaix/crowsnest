"""What a session's edits of one file come to: a line one edit wrote and a later one took out
again is no change of the session's (#840).

An ``Edit`` says which text it replaced with which, and that the text it replaced stood once
in the file. So a later edit of the same place can be put into the first: ``a -> a T`` and
then ``a T b -> a b`` are ``a b -> a b``, which is nothing. :func:`composed` does that for the
edits of one file, in the order they were made. The place is known by the text alone, so
nothing has to be known of the rest of the file, which other sessions may have changed.

Two edits belong together when what the later one replaced lies in what the earlier one
wrote, holds it, or overlaps one end of it. Where that can be read in more than one way the
answer is ``None``: not known.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping

__all__ = ["composed", "is_plain", "replacements"]

#: More text than this, in characters, is not put together.
MOST_TEXT = 200_000
MOST_EDITS = 500

#: ``(the text replaced, the text put there)``
Edit = tuple[str, str]


def replacements(tool: str, given: Mapping) -> list[Edit] | None:
    """The replacements one call of an edit tool made, in order; ``None`` when its input does
    not say where: another tool, ``replace_all``, a file it made.

    >>> replacements("Edit", {"old_string": "a", "new_string": "b"})
    [('a', 'b')]
    >>> replacements("Write", {"content": "a"}) is None
    True
    """
    if tool not in ("Edit", "MultiEdit"):
        return None
    pairs = given.get("edits") if tool == "MultiEdit" else [given]
    out = []
    for pair in pairs if isinstance(pairs, list) and pairs else (None,):
        if not isinstance(pair, Mapping) or pair.get("replace_all"):
            return None
        old, new = pair.get("old_string"), pair.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            return None
        out.append((old, new))
    return out


def _overlaps(left: str, right: str) -> list[int]:
    """How long a text that ends ``left`` and begins ``right`` can be, blanks alone aside.

    >>> _overlaps("a\\nT", "T\\nb"), _overlaps("a", "b"), _overlaps("xx", "xx y")
    ([1], [], [2, 1])
    """
    out, at = [], left.find(right[0])
    while at >= 0:
        if right.startswith(end := left[at:]) and end.strip():
            out.append(len(end))
        at = left.find(right[0], at + 1)
    return out


def _put_into(first: Edit, then: Edit) -> Edit | None | bool:
    """``first`` and the later ``then`` as one replacement; ``False`` when they are of two
    places, ``None`` when that cannot be told.

    >>> _put_into(("a", "a\\nT"), ("a\\nT\\nb", "a\\nb"))
    ('a\\nb', 'a\\nb')
    >>> _put_into(("a", "a\\nT"), ("T", "U")), _put_into(("a", "a\\nT"), ("T\\nb", "b"))
    (('a', 'a\\nU'), ('a\\nb', 'a\\nb'))
    >>> _put_into(("a", "b"), ("c", "d")), _put_into(("a", "x y x"), ("x", "z"))
    (False, None)
    """
    (was, put), (old, new) = first, then
    if old in put:
        return (was, put.replace(old, new)) if put.count(old) == 1 else None
    if put.strip() and put in old:
        return (old.replace(put, was), new) if old.count(put) == 1 else None
    if not put:
        return False
    after, before = _overlaps(put, old), _overlaps(old, put)
    if not after and not before:
        return False
    if len(after) + len(before) > 1:
        return None
    if after:
        shared = after[0]
        return was + old[shared:], put[: len(put) - shared] + new
    shared = before[0]
    return old[: len(old) - shared] + was, new + put[shared:]


def _trimmed(edit: Edit) -> Edit:
    """``edit`` without the whole lines both its texts begin or end with.

    >>> _trimmed(("a\\nT\\nb", "a\\nb")), _trimmed(("T\\nb = 2", "b = 2"))
    (('T\\n', ''), ('T\\n', ''))
    """
    old, new = (text.splitlines(keepends=True) for text in edit)
    while old and new and old[0] == new[0]:
        old, new = old[1:], new[1:]
    while old and new and old[-1] == new[-1]:
        old, new = old[:-1], new[:-1]
    return "".join(old), "".join(new)


def is_plain(edit: Edit) -> bool:
    """Do the lines ``edit`` adds and removes say all of it? Not where it moves a line, or
    where a blank one comes or goes: a diff may show that by the lines beside it.

    >>> is_plain(("a\\nb", "a\\nc\\nb")), is_plain(("a\\nb", "b\\na")), is_plain(("a", "\\nb"))
    (True, False, False)
    """
    old, new = (text.split("\n") for text in edit)
    changed = (Counter(old) - Counter(new)) | (Counter(new) - Counter(old))
    if any(not line.strip() for line in changed):
        return False
    stayed = ([line for line in side if line not in changed] for side in (old, new))
    return next(stayed) == next(stayed)


def composed(edits: Iterable[Edit]) -> list[Edit] | None:
    """The replacements ``edits`` of one file come to, without those that came to nothing;
    ``None`` when that cannot be told.

    >>> composed([("a", "a\\nT"), ("x = 1", "x = 2"), ("a\\nT\\n", "a\\n")])
    [('x = 1', 'x = 2')]
    """
    out: list[Edit] = []
    size = 0
    for n, edit in enumerate(edits):
        size += len(edit[0]) + len(edit[1])
        if size > MOST_TEXT or n >= MOST_EDITS:
            return None
        puts = [_put_into(first, edit) for first in out]
        if None in puts:
            return None
        held = [k for k, put in enumerate(puts) if put is not False]
        if len(held) > 1:  # it quotes a line of another place beside the one it changes
            old, new = _trimmed(edit)
            held = [k for k in held if old.strip() and out[k][1].count(old) == 1]
            puts = [(was, put.replace(old, new)) for was, put in out] if held else []
        if len(held) > 1 or (not held and not puts and out):
            return None
        if held:
            out[held[0]] = puts[held[0]]
        else:
            out.append(edit)
    return [(old, new) for old, new in out if old != new]
