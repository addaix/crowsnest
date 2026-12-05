"""The words crowsnest prints for its places, each defined once.

A place a person must find (the page's list of messages that wait for a yes) is named in
several kinds of text: a label on the page, a push notification, a line the command line
prints, a sentence an assistant says. When each spells it its own way, the person told to
"open the card" looks for a card and finds a section called something else. So the word
lives here, and everything that prints it reads it from here.

``label`` is the name of the place, ``one`` and ``many`` the thing counted in it, ``slug``
what an address carries, and ``aliases`` the other words people (and older text) use for
the same thing: accepted wherever a word is read, never printed.

>>> APPROVALS["label"], waiting(0), waiting(1), waiting(3)
('Approvals', 'No approvals waiting', '1 approval waiting', '3 approvals waiting')
>>> names("held message") is APPROVALS, names("Approvals") is APPROVALS, names("inbox")
(True, True, None)
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

__all__ = ["APPROVALS", "PLACES", "names", "waiting"]

#: Where a message that goes out only on the owner's yes waits for it.
APPROVALS: Mapping = MappingProxyType(
    {
        "label": "Approvals",
        "one": "approval",
        "many": "approvals",
        "slug": "approvals",
        "says": "Messages that go out only when you approve them.",
        "empty": (
            "No approvals waiting. A message that needs your approval appears here, "
            "and your phone gets one notification."
        ),
        "aliases": (
            "held",
            "held message",
            "held messages",
            "held intent",
            "held intents",
            "waiting for your yes",
            "pending",
            "card",
            "approval card",
            "to approve",
        ),
    }
)

#: Every place that has a word, by slug.
PLACES: Mapping = MappingProxyType({APPROVALS["slug"]: APPROVALS})


def waiting(n: int, *, place: Mapping = APPROVALS) -> str:
    """How many wait in ``place``, as a notification title or a heading says it."""
    if n <= 0:
        return f"No {place['many']} waiting"
    return f"{n} {place['one'] if n == 1 else place['many']} waiting"


def names(word: str) -> Mapping | None:
    """The place ``word`` names, by its label, its counted noun or one of its aliases;
    ``None`` when it names none. Case and surrounding space do not matter."""
    want = " ".join(str(word).lower().split())
    for place in PLACES.values():
        known = {place["label"].lower(), place["one"], place["many"], place["slug"]}
        if want in known or want in place["aliases"]:
            return place
    return None
