"""The owner's yes to words read back to them, carried inside a message their mark covers.

A message from an owner source (``[courier] owner_sources``) whose mark checks
(:mod:`crowsnest.ownermark`) proves where it came from: the connector that holds the
owner's key sent exactly these words. It does not say that the owner heard them. When the
assistant in that conversation reads an action back to the owner word for word and they
say yes, it puts that read-back in the message under :data:`HEADER`, one action a line.
The mark then covers the very words the owner agreed to, and :func:`agreed` finds them.

What that proves, and what it does not:

- **Proved:** the words, the read-back included, left the connector's own process signed
  with the key only it holds, and nobody changed a letter since. No local process and no
  other session can make or alter such a message.
- **Not proved:** that the owner heard the read-back or said yes. The assistant writes
  both the read-back and the message, so a conversation steered by a page it read could
  write them too. What covers that remainder is outside this module (the assistant's own
  rule that authority comes only from the owner's words in the conversation, the hourly
  limit, the record each delivery leaves, and, where the owner chooses it, a tap in their
  own app before the connector sends).

A session handed such a message, or a copy passed on by another session, checks it itself
with ``crowsnest intent verify ID`` (:func:`verify`): the check runs in its own process,
against the public key in its own machine's config, so a peer's word is never the proof.

>>> text = "Do it.\\n\\nRead back to them, and they said yes:\\n1. merge #3\\n2. deploy it"
>>> agreed(text)
('1. merge #3', '2. deploy it')
>>> agreed("no read-back here")
()
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone

__all__ = ["HEADER", "MAX_LINES", "agreed", "made_at", "verify"]

#: The line a message's read-back follows, exactly (letter case and spaces around it
#: aside). The assistant writes it; a message that spells it otherwise has no read-back,
#: and is taken as any message from the owner is: the dear error is a yes read where
#: none was given, never one missed.
HEADER = "Read back to them, and they said yes:"

#: The most actions one read-back may list: a batch, never a whole document.
MAX_LINES = 50


def _is_header(line: str) -> bool:
    return " ".join(line.split()).casefold() == HEADER.casefold()


def agreed(text: str) -> tuple[str, ...]:
    """The actions the owner said yes to, as the message lists them under :data:`HEADER`:
    every non-empty line after the first header line, up to the next empty line or the
    end; ``()`` when there is no header, nothing under it, a second header, or more than
    :data:`MAX_LINES` lines (a read-back that cannot be told apart is none).

    >>> agreed("Read back to them, and they said yes:\\n- one\\n- two\\n\\nmore text")
    ('- one', '- two')
    >>> agreed("Read back to them, and they said yes:\\n\\n- one")
    ()
    >>> agreed("Read back to them, and they said yes:\\n- one\\nRead back to them, and they said yes:\\n- two")
    ()
    """
    lines = str(text or "").splitlines()
    starts = [i for i, line in enumerate(lines) if _is_header(line)]
    if len(starts) != 1:
        return ()
    got = []
    for line in lines[starts[0] + 1 :]:
        if not line.strip():
            break
        got.append(line.strip())
    return tuple(got) if 0 < len(got) <= MAX_LINES else ()


def made_at(mark: object) -> datetime | None:
    """When ``mark`` says it was made (UTC), or ``None`` for something that is no mark.

    >>> made_at('1.20261231T183105Z.' + '0' * 32 + '.' + 'A' * 86).isoformat()
    '2026-12-31T18:31:05+00:00'
    >>> made_at('nope') is None
    True
    """
    from crowsnest.ownermark import _MARK, _STAMP

    got = _MARK.match(str(mark or ""))
    if got is None:
        return None
    try:
        return datetime.strptime(got.group(1), _STAMP).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parsed(stamp: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def verify(
    doc: Mapping,
    *,
    owner_sources: tuple[str, ...] | list[str],
    owner_keys: Mapping[str, str],
    dest: str = "",
    now: datetime | None = None,
    max_age: timedelta | None = None,
    taken_as: Callable[[str], tuple[str, str] | None] | None = None,
    intent: str = "",
) -> dict:
    """Whether ``doc`` (an intent as the store holds it) is the owner's, proven by its mark
    here, and what it covers: ``{"verified", "why", "source", "signed_at", "age_hours",
    "kind", "session", "home", "text", "agreed"}``.

    ``verified`` is true only when the document's source is an owner source with a key in
    ``owner_keys``, its mark is that key's signature over these exact fields, for
    ``dest``, with ``taken_as`` (a nonce to the intent id the courier first saw it on and
    when, ``None`` for one it never saw) the courier took this very mark for ``intent``,
    this document's id, and that was at most ``max_age`` before ``now`` (default
    :data:`crowsnest.ownermark.MAX_AGE`, from signing without ``taken_as``: a yes is acted
    on the day it was given): a copy of a
    signed message under another id, or one the courier never saw, is not verified.
    ``kind``, ``session`` and ``home`` are the signed ones, so the reader sees whom the
    yes was for. ``text`` is the text the mark covers (the screen's ``marked_text`` when it
    rewrote it), and ``agreed`` its read-back (:func:`agreed`), only when verified. Never
    raises.

    >>> verify({'source': 'claude-ai', 'text': 'hi'}, owner_sources=['claude-ai'],
    ...        owner_keys={})['why']
    'no owner key for claude-ai on this machine'
    """
    from crowsnest import ownermark
    from crowsnest.courier import screened_text
    from crowsnest.intents import source_of

    source = source_of(doc)
    out = {
        "verified": False,
        "why": "",
        "source": source,
        "signed_at": "",
        "age_hours": None,
        "kind": "",
        "session": "",
        "home": "",
        "text": "",
        "agreed": [],
    }
    if source not in owner_sources:
        out["why"] = (
            f"{source} is not an owner source on this machine"
            if source
            else "it names no source"
        )
        return out
    public = owner_keys.get(source)
    if not public:
        out["why"] = f"no owner key for {source} on this machine"
        return out
    signed = dict(doc)
    marked = doc.get("marked_text")
    if isinstance(marked, str) and screened_text(marked) == doc.get("text"):
        signed["text"] = marked
    made = made_at(doc.get("mark"))
    # The signature is checked at the moment it was made: its age is said, not judged.
    got = ownermark.check(signed, public, now=made, dest=dest)
    if not got:
        out["why"] = got.why
        return out
    moment = datetime.now(timezone.utc) if now is None else now
    limit = ownermark.MAX_AGE if max_age is None else max_age
    since = made
    if taken_as is not None:
        nonce = ownermark.nonce_of(doc.get("mark"))
        seen = taken_as(nonce) if nonce else None
        if seen is None:
            out["why"] = "the courier here never took this mark"
            return out
        if seen[0] != intent:
            out["why"] = "the courier took this mark for another message"
            return out
        # the day runs from when the courier first saw it, as the courier's own does
        since = _parsed(seen[1]) or made
    if since is None or moment - since > limit:
        hours = round(limit.total_seconds() / 3600)
        out["why"] = f"taken more than {hours} h ago: a yes is acted on when it is given"
        return out
    text = str(signed.get("text") or "")
    out.update(
        verified=True,
        kind=str(signed.get("kind") or ""),
        session=str(signed.get("session") or ""),
        home=str(signed.get("home") or ""),
        signed_at=made.strftime("%Y-%m-%dT%H:%M:%SZ") if made else "",
        age_hours=round((moment - made).total_seconds() / 3600, 1) if made else None,
        text=text,
        agreed=list(agreed(text)),
    )
    return out
