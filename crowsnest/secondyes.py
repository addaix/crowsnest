"""A second yes: a session asking its person to say again, typed in that session, what they
already said yes to elsewhere (their own conversation with their assistant, a marked
message). The person's rule is that one yes is enough; this finds where a session asks
for another, so a check can fail before the person meets it.

The asks come from :mod:`crowsnest.told` (what a session told the person, split into
asks), never from a parser here. :func:`is_second_yes` matches one ask's words against
:data:`PATTERNS`, which are data.

**Error costs** (:data:`COSTS`): a second yes missed is met by the person, who has said
many times that this is the friction they will not accept; a sentence wrongly counted is
one line in a check that someone reads and dismisses. So the patterns are wide: they catch
"one sentence from you, typed here" and "his own typed yes" and "confirm with him first",
and accept that an ask which merely mentions typing is counted too.

>>> is_second_yes("The to-try list still needs one sentence from you, typed here.")
True
>>> is_second_yes("Go ahead whenever you like.")
False
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

__all__ = ["COSTS", "PATTERNS", "is_second_yes", "second_yeses"]

#: What each error costs, after later steps had their chance (the person reads the check):
#: a missed second yes reaches the person; a false one is a line read and dismissed.
COSTS = {"missed": 20, "false": 1}

#: The words of an ask for a second yes, any one of which counts. Case is ignored.
PATTERNS = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\btyped?\b[^.\n]{0,80}\b(here|in this session|in (the|this|my) [\w-]+ session)\b",
        r"\b(own|a|one) typed\b",
        r"\btyped (yes|word|sentence|reply)\b",
        r"\b(one|a) (sentence|word) from (you|him|thor|them)\b",
        r"\b(his|your|their|the owner'?s) own (yes|word|words|sentence)\b",
        r"\bconfirm (it )?with (him|you|them|thor|the owner|your person|your human) first\b",
        r"\b(a|his|your|their) relayed yes\b",
        r"\bnot (his|your|their) (yes|approval)\b",
    )
)


def is_second_yes(text: str) -> bool:
    """Whether ``text`` (one ask, as :mod:`crowsnest.told` cut it) asks for a second yes.

    >>> is_second_yes("It waits for his own typed yes before the last step.")
    True
    >>> is_second_yes("Reply 'yes' if you want the report.")
    False
    """
    return any(p.search(str(text or "")) for p in PATTERNS)


def second_yeses(told: Mapping) -> list[dict]:
    """The asks of one :func:`crowsnest.tools.told` answer that ask for a second yes:
    ``[{"ask", "text", "since", "last", "state"}]``, an ask counted when its text or any
    wording joined to it (``also``) matches."""
    log = told.get("log") or {}
    out = []
    for ask in log.get("asks") or ():
        words: Iterable[str] = [ask.get("text") or "", *(ask.get("also") or ())]
        hit = next((w for w in words if is_second_yes(w)), None)
        if hit is None:
            continue
        out.append(
            {
                "ask": str(ask.get("id") or ""),
                "text": str(hit),
                "since": str(ask.get("since") or ""),
                "last": str(ask.get("last") or ""),
                "state": str(ask.get("state") or ""),
            }
        )
    return out
