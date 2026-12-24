"""An ask said again, with nothing said to the session in between, is not news (#810).

A session that waits on its person often ends every later turn with the same request, and
each of those turns ends because a background task reported, not because anyone answered.
The watch tells such an ask once, and says with its next line, or by itself after
:data:`REPEAT_WINDOW_S`, how many repeats it held back and of which sessions.

Only one sentence can be a repeat, or be what another repeats, whatever report stands
around it: the one that says what the *only* thing is, and names it by a link or an
issue's address::

    The only thing waiting on you is the yes for acme/app#12.

**What decides**, all of it needed: the sentence is word for word the last one told of
that session (:func:`ask_key`: "still" and the opening's own variants aside, so a link, a
number, a command or a file it did not name makes it new); the session was told nothing
in between (:func:`last_told`); every turn since ended with it; and the text around it
asks nothing (:data:`_MAY_ASK`) and says nothing of the thing the sentence names.
Whatever is not known (no key, a line written by an older hook) counts as new.

**What an error costs** is :data:`COSTS`, and it sets how alike two sentences must be:
word for word.

>>> told = "The only thing waiting on you is the yes for acme/app#12."
>>> again = "The only thing waiting on you is still the yes for acme/app#12."
>>> ask_key(told) == ask_key("Merged two.\\n\\n" + again) != ask_key(again.replace("#12", "#13"))
True
>>> ask_key("Which port?\\n\\n" + told)
''
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from crowsnest.activity import tail_records

__all__ = [
    "COSTS",
    "REPEAT_WINDOW_S",
    "SHOWN_LIMIT",
    "ToldAsks",
    "ask_key",
    "last_told",
]

#: What each error costs, in lines a watcher reads for nothing. An ask held back waits for
#: the next line the watch prints, or for the window's end, while its person hears
#: nothing of it. So two sentences that are only alike are a repeat once as many judged pairs of
#: that likeness hold no new ask. Over the 203 asks of three days, sentences that name
#: nothing new and are less than word for word alike were 3 pairs: far too few to say.
COSTS = {"a repeat told again": 1, "a new ask held back": 50}

#: How long an ask that was told stays told. Past it, one said again is told again, and
#: repeats held back that nothing else brought up get a line of their own.
REPEAT_WINDOW_S = 6 * 3600

#: How much of an ask the watch's line shows. A longer one is never a repeat: what was cut
#: off was not told.
SHOWN_LIMIT = 200

#: The sentence that says what the one thing is, up to the thing itself. "Waiting on
#: you: ..." does not claim to be the only one, and what stood around it did ask twice in
#: the 46 pairs a second reader judged.
_THE_ONLY_THING = re.compile(
    r"(?:\W*recap\W+)?the (?:only|one) thing (?:still )?"
    r"(?:waiting on you|that (?:still )?needs you)(?: now)? is (?:still )?",
    re.IGNORECASE,
)
#: What names the thing: a link, or an issue's address. A bare ``#12`` may be another
#: repository's by the next turn.
_NAMED = re.compile(r"https?://\S|[\w.-]+/[\w.-]+#\d")
#: The address a link has without what may differ between two links to one page: the
#: scheme, a query, a fragment.
_LINK = re.compile(r"https?://([^\s)\]>?#\"'“”’]+)")
#: What a sentence may put after a link, and a link's own last slash. A host has no case,
#: and two paths that differ by case alone are taken for one page (:data:`COSTS`).
_AFTER_A_LINK = ".,;:!\u2026|*_`/"
#: The number of an issue the sentence names, in its address or its link.
_ISSUE = re.compile(r"(?:#|/(?:issues|pull|discussions)/)(\d+)")
#: Words around the sentence that may ask, offer a choice, set a time or hand something
#: over. Wide on purpose (:data:`COSTS`), and no proof: the sentence's own "only" is.
_MAY_ASK = re.compile(
    r"(?i)\?|\b(?:tell me|let me know|decid\w*|decisions?|choose|choice|options?"
    r"|pick|urgent\w*|unless|please|asap|deadline|expir\w+|by hand|manual\w*|approv\w+"
    r"|the user|(?:the )?owner|thor|yours?\s+(?:yes|no|word|call|ok|okay|answer|say|turn|go)"
    r"|(?:needs?|needed|wants?|asks?|asked|requires?|awaits?|waits?|waiting)\s+"
    r"(?:(?:for|on|from|by|of)\s+)?you\w*"
    r"|you(?:'ll)?\s+(?:can|could|should|must|need|have|may|might|want|will|would|to|run"
    r"|open|press|set|say|give|choose|decide|check|look|sign|send|pay)"
    r"|(?:for|to|on|from) you"
    # what a request says without "you", a time it has, and a state that changes it
    r"|repl(?:y|ies)|answer|sign|rotate|need|missing|blocked|blocks|recommend\w*|two ways"
    r"|also open|i would like|i'd like|tonight|today|tomorrow|lapses?"
    r"|(?:by|before|until) (?:mon|tues|wednes|thurs|fri|satur|sun)day"
    r"|warning|leaked|is (?:down|gone)|heads.up|without (?:it|review)|force.push\w*"
    r"|pr \d+|diff|it now|now (?:also|includes)|its ci|drops?|cannot be undone|valid for"
    # the same in French
    r"|veuillez|merci de|s['\u2019]il (?:te|vous) pla[i\u00ee]t|[sv]vp|stp|faut|besoin|attend\w*"
    r"|(?:peux|pourrais|dois|veux)[- ]tu|(?:pouvez|pourriez|devez|voulez)[- ]vous"
    r"|(?:dis|dites|envoie|envoyez|donne|donnez)[- ]moi|choisi\w*|choix|d[\u00e9e]cid\w*"
    r"|approuve[rz]?|signe[rz]?|supprime[rz]?|tu (?:peux|dois|devrais)|vous (?:pouvez|devez)"
    r"|[\u00e0a] (?:toi|vous) de|valide[rz]?|confirme[rz]?|r[\u00e9e]pond\w*|quel(?:le)?s?|lequel|laquelle"
    r"|(?:ton|votre) (?:oui|avis|accord|choix|feu vert)|avant (?:ce|demain|lundi|vendredi)"
    r"|(?:second|other|another) thing|your side|feel free|human|must|nobody but)\b"
    r"|(?m:^[ \t>*_-]*(?:run|confirm|say|open|check|look|set|send|pay|press)\b)"
)
#: How often the window on a transcript may double (from 256 KB) while looking for what
#: the session was last told: a hook that reads a whole long transcript may be killed.
_MAX_LOOKS = 8


def ask_key(said: str, asks: Sequence[str] | None = None) -> str:
    """What the final message ``said`` asks, as a hash of all that follows "The only thing
    waiting on you is" in its one ask; ``""`` when that ask does not open so, names
    nothing or is longer than the line the watch shows, or when the text around it may ask
    too or speaks of the thing named. ``asks`` is :func:`crowsnest.triage.asks_in` of it.

    >>> bool(ask_key("CI is green.\\n\\n**The only thing that needs you is the yes in acme/app#4.**"))
    True
    >>> ask_key("The only thing waiting on you is the review of #4."), ask_key("CI is red.")
    ('', '')
    >>> ask_key("I rebased #4.\\n\\nThe only thing waiting on you is acme/app#4.")
    ''
    """
    from crowsnest.triage import asks_in

    asks = asks_in(said) if asks is None else asks
    ask = asks[0].strip() if len(asks) == 1 else ""
    found = _THE_ONLY_THING.match(ask.lstrip(" \t*_>"))
    if not found or ask not in said or len(ask.splitlines()) > 1:
        return ""
    if len(" ".join(ask.split())) > SHOWN_LIMIT:
        return ""
    meant = " ".join(found.string[found.end() :].split()).rstrip("*_ ")
    around = said.replace(ask, "\n\n")
    if not _NAMED.search(meant) or _MAY_ASK.search(around) or asks_in(around):
        return ""
    links = (link.rstrip(_AFTER_A_LINK).lower() for link in _LINK.findall(meant))
    numbers = (rf"(?:#|/){n}\b" for n in _ISSUE.findall(meant))
    if any(link in around.lower() for link in links) or any(
        re.search(number, around) for number in numbers
    ):
        return ""
    return hashlib.sha256(meant.removesuffix(".").encode()).hexdigest()[:16]


def _is_told(record: Mapping[str, Any]) -> bool:
    """Is this transcript record something told to the session: a prompt, a message from
    another session, an answer to its question, a yes to its plan, a refused tool call?
    Not a tool's result, a background task's notice, a hook's words or a compaction's
    summary.

    >>> _is_told({"type": "user", "message": {"content": "yes, merge it"}})
    True
    >>> _is_told({"type": "user", "origin": {"kind": "task-notification"}})
    False
    >>> _is_told({"type": "user", "isMeta": True, "origin": {"kind": "peer"}})
    True
    """
    if record.get("isSidechain") or record.get("isCompactSummary"):
        return False
    held = record.get("attachment")
    if record.get("type") == "attachment" and isinstance(held, Mapping):
        # what arrived while the session worked
        return held.get("type") == "queued_command" and not _is_notice(
            held, held.get("prompt")
        )
    if record.get("type") != "user":
        return False
    content = (record.get("message") or {}).get("content")
    blocks = (
        [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    )
    beside = " ".join(str(b.get("text") or "") for b in blocks).strip()
    if any(b.get("type") == "tool_result" for b in blocks):
        result = record.get("toolUseResult")
        # an answer to its question, a plan the person said yes to, words put beside a
        # result, or a tool call they refused
        return (
            (isinstance(result, Mapping) and bool({"answers", "plan"} & result.keys()))
            or bool(beside and not beside.startswith("<system-reminder"))
            or any(
                b.get("is_error") and _REFUSED in str(b.get("content")) for b in blocks
            )
        )
    said = beside or content
    if record.get("isMeta"):  # what somebody sent says where it comes from
        sent = _kind(record) not in ("", "task-notification")
        return sent or "<cross-session-message" in str(said)
    return not _is_notice(record, said)


def _kind(holder: Mapping[str, Any]) -> str:
    origin = holder.get("origin")
    return str(origin.get("kind") or "") if isinstance(origin, Mapping) else ""


def _is_notice(holder: Mapping[str, Any], said: Any) -> bool:
    return "task-notification" in (_kind(holder), holder.get("commandMode")) or str(
        said
    ).lstrip().startswith("<task-notification")


#: How Claude Code opens the result of a tool call its person refused.
_REFUSED = "The user doesn't want to"


def _text(record: Mapping[str, Any]) -> str:
    """The words of an assistant record of the main thread."""
    if record.get("type") != "assistant" or record.get("isSidechain"):
        return ""
    content = (record.get("message") or {}).get("content")
    blocks = content if isinstance(content, list) else []
    return "\n".join(
        str(b.get("text") or "")
        for b in blocks
        if isinstance(b, dict) and b.get("type") == "text"
    ).strip()


def last_told(transcript: str | Path, *, before: str) -> str:
    """The last thing the session of ``transcript`` was told, by its person or by another
    session, before it said ``before`` (its final message): that record's id, or its time.

    ``""`` when no such record is found near enough, when the message is not in the
    transcript, or when something was told after it: an answer that came while the hook ran
    must not read as known, and neither may the same words of an earlier turn stand for a
    message not written yet.

    >>> last_told("/nonexistent-file-for-doctest", before="Done.")
    ''
    """
    looks = 0

    def told(records: list[Any]) -> str | None:
        """``None``: a longer window may still say."""
        said = False
        for record in reversed(records):
            if _is_told(record):
                return str(record.get("uuid") or record.get("timestamp") or "") * said
            text = _text(record)
            said = said or bool(text and before.strip().endswith(text))
        return None

    def enough(records: list[Any]) -> bool:
        nonlocal looks
        looks += 1
        return looks >= _MAX_LOOKS or told(records) is not None

    records, _ = tail_records(transcript, enough=enough)
    return told(records) or ""


def _seconds(stamp: Any) -> float | None:
    try:
        then = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return then.timestamp() if then.tzinfo else None


_KEPT = ("last_told", "key", "at")
#: How many sessions the line about held repeats names, and how much of each name.
_SESSIONS_SHOWN, _NAME_SHOWN = 5, 24
#: How late a turn's lines may land in the event log: its hook runs beside the session.
_LATE_S = 15 * 60


class ToldAsks:
    """The last ask a watch told of each session, and the repeats it held back since its
    last line.

    ``state`` is what :meth:`as_dict` gave, kept in the ``--once`` cursor; whatever of it
    does not read as that is no memory at all.

    >>> told = ToldAsks()
    >>> ask = {"session_id": "s1", "name": "docs", "at": "2026-01-05T12:00:00+00:00",
    ...        "ask_key": "k", "last_told": "u1"}
    >>> told.is_repeat(ask), told.is_repeat({**ask, "at": "2026-01-05T12:30:00+00:00"})
    (False, True)
    >>> told.is_repeat({**ask, "last_told": "u2"})
    False
    >>> told.take_held(), told.take_held()
    ('docs 1', '')
    """

    def __init__(self, state: Any = None, *, window: float = REPEAT_WINDOW_S) -> None:
        self.window = window

        def part(name: str) -> Mapping:
            found = state.get(name) if isinstance(state, Mapping) else None
            return found if isinstance(found, Mapping) else {}

        self._told: dict[str, dict] = {
            sid: {name: kept[name] for name in _KEPT}
            | {"ended": str(kept.get("ended") or "")}
            for sid, kept in part("told").items()
            if isinstance(kept, Mapping)
            and all(isinstance(kept.get(name), str) for name in _KEPT)
            and _seconds(kept["at"]) is not None
        }
        # when each session's last turn ended
        self._ended: dict[str, str] = {
            sid: at for sid, at in part("ended").items() if _seconds(at) is not None
        }
        # session id -> [name, repeats held back since the last line, when the first of
        # them was told]
        self._held: dict[str, list] = {
            sid: [str(kept[0]), kept[1], kept[2]]
            for sid, kept in part("held").items()
            if isinstance(kept, list)
            and len(kept) == 3
            and type(kept[1]) is int
            and _seconds(kept[2]) is not None
        }

    def turn_ended(self, record: Mapping[str, Any]) -> None:
        """A turn ended (a ``stop`` line, which precedes the turn's own ``ask`` line). One
        that ends without repeating what was told closes it: the ask was answered or
        dropped, and the same words later are a new one."""
        sid, at = str(record.get("session_id") or ""), str(record.get("at") or "")
        self._ended[sid] = max(self._ended.get(sid, ""), at)
        kept = self._told.get(sid)
        if not kept or (at and at < kept["at"]):  # an earlier turn's line, landing late
            return
        if kept["ended"]:
            del self._told[sid]
        else:
            kept["ended"] = at or "?"

    def is_repeat(self, record: Mapping[str, Any], *, shown: bool = True) -> bool:
        """Is this ask (an ``ask`` line of the event log) nothing but the last one told of
        its session? Then it is counted as held back. One that is not is remembered as
        told now, unless the watcher's own filters keep it from being ``shown``."""
        sid, key = record.get("session_id"), record.get("ask_key")
        last_told, at = record.get("last_told"), record.get("at")
        if not (sid and isinstance(sid, str)):
            return False
        now = _seconds(at)
        known = all(isinstance(x, str) and x for x in (key, last_told, at))
        if not (known and shown) or now is None:
            self._told.pop(sid, None)  # another ask came between
            return False
        kept = self._told.get(sid)
        if (
            kept
            and (kept["key"], kept["last_told"]) == (key, last_told)
            and kept["ended"] in ("", at)
            and 0 <= now - _seconds(kept["at"]) <= self.window
        ):
            kept["ended"] = ""
            _, count, since = self._held.get(sid, ("", 0, kept["at"]))
            self._held[sid] = [str(record.get("name") or sid[:8]), count + 1, since]
            return True
        if self._ended.get(sid, "") > at:  # late: a turn after this one ended already
            self._told.pop(sid, None)
            return False
        self._told[sid] = {"last_told": last_told, "key": key, "at": at, "ended": ""}
        return False

    def take_held(self) -> str:
        """How many repeats of which session were held back since this was last asked
        ("docs 3, parser 1"), the most first and as many as a line shows; ``""`` when none
        was."""
        held, self._held = self._held, {}
        most_first = sorted(held.values(), key=lambda kept: (-kept[1], kept[0]))
        said = [
            f"{name[:_NAME_SHOWN]} {count}"
            for name, count, _ in most_first[:_SESSIONS_SHOWN]
        ]
        others = most_first[_SESSIONS_SHOWN:]
        if others:
            count = sum(count for _, count, _ in others)
            said.append(f"{len(others)} other{'s' * (len(others) > 1)} {count}")
        return ", ".join(said)

    def is_overdue(self, *, now: float) -> bool:
        """Were repeats held back of an ask told longer than the window before ``now``
        (epoch seconds), with no line to say so? Whatever became of the ask since."""
        return any(
            now - _seconds(since) > self.window for _, _, since in self._held.values()
        )

    def as_dict(self, *, now: float) -> dict[str, dict]:
        """What still counts at ``now`` (epoch seconds), as JSON-able values."""
        return {
            "told": {
                sid: kept
                for sid, kept in self._told.items()
                if now - _seconds(kept["at"]) <= self.window
            },
            "ended": {
                sid: at
                for sid, at in self._ended.items()
                if now - (_seconds(at) or 0) <= _LATE_S
            },
            "held": self._held,
        }
