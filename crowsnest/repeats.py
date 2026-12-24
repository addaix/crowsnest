"""An ask said again, with nothing said to the session in between, is not news (#810).

A session that waits on its person often ends every later turn with the same request, and
each of those turns ends because a background task reported, not because anyone answered.
The watch tells such an ask once.

Only one message can be a repeat: one that is nothing but the sentence saying what the one
thing is, and naming it by a link or an issue number::

    The only thing waiting on you is the yes for acme/app#12.

It is held back when the last ask told of that session ended with the same sentence. A
message with a report above the sentence is told every time, since the report may ask or
change something too, and so is any other wording: whether two free texts ask the same
thing is a guess, and a wrong guess hides a question from the person.

Three facts decide, written on the ask's own line of the event log by the ``Stop`` hook,
which holds the whole message and the transcript: ``ask_key`` (:func:`ask_key`),
``ask_alone`` (:func:`is_alone`) and ``last_told``, the last thing the session was told
before it said this (:func:`last_told`). :class:`ToldAsks` is the watch's side. The two
errors do not cost the same: a repeat let through costs the watcher one turn, an ask held
back is one the person may not hear of. So whatever is not known (no key, a line written
by an older hook) counts as new.

>>> told = "Merged two. The only thing waiting on you is the yes for acme/app#12."
>>> again = "The only thing waiting on you is still the yes for acme/app#12."
>>> ask_key(told) == ask_key(again), is_alone(told), is_alone(again)
(True, False, True)
>>> ask_key(again) == ask_key(again.replace("#12", "#13"))
False
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from crowsnest.activity import tail_records
from crowsnest.triage import asks_in

__all__ = ["REPEAT_WINDOW_S", "ToldAsks", "ask_key", "is_alone", "last_told"]

#: How long an ask that was told stays told. Past it, one still standing is told again:
#: a reminder a night later is worth a turn.
REPEAT_WINDOW_S = 12 * 3600

#: The sentence that says what the one thing is, up to the thing itself.
_THE_ONLY_THING = re.compile(
    r"\bthe only thing (?:still )?(?:waiting on you|that (?:still )?needs you)"
    r"(?: now)? is (?:still )?",
    re.IGNORECASE,
)
#: What names the thing: a link, or an issue number.
_NAMED = re.compile(r"https?://\S|#\d")
#: How often the window on a transcript may double (from 256 KB) while looking for what
#: the session was last told: a hook that reads a whole long transcript may be killed.
_MAX_LOOKS = 8


def ask_key(said: str) -> str:
    """What the final message ``said`` ends by asking, as a hash of all that follows "The
    only thing waiting on you is"; ``""`` when it does not end so, names no link or number,
    or asks something before it (the event line would show that ask, not this one).

    >>> closing = "The only thing that needs you is the yes/no in acme/app#4."
    >>> bool(ask_key(closing)), ask_key("I need you to pick a port. " + closing)
    (True, '')
    >>> ask_key("The only thing waiting on you is the review."), ask_key("I need you to run it.")
    ('', '')
    """
    found = _THE_ONLY_THING.search(said)
    if (
        not found
        or not _NAMED.search(said, found.end())
        or asks_in(said[: found.start()])
    ):
        return ""
    meant = " ".join(said[found.end() :].split()).removesuffix(".")
    return hashlib.sha256(meant.encode()).hexdigest()[:16]


def is_alone(said: str) -> bool:
    """Is ``said`` nothing but that sentence, and what follows it, which the key covers?

    >>> is_alone("**The only thing waiting on you is acme/app#4.**"), is_alone("CI is red.")
    (True, False)
    """
    return bool(_THE_ONLY_THING.match(said.lstrip(" \t\r\n*_>")))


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


class ToldAsks:
    """The last ask a watch told of each session.

    ``state`` is what :meth:`as_dict` gave, kept in the ``--once`` cursor; anything else
    is no memory at all.

    >>> told = ToldAsks()
    >>> ask = {"session_id": "s1", "at": "2026-01-05T12:00:00+00:00", "ask_key": "k",
    ...        "ask_alone": True, "last_told": "u1"}
    >>> told.is_repeat(ask), told.is_repeat({**ask, "at": "2026-01-05T12:30:00+00:00"})
    (False, True)
    >>> told.is_repeat({**ask, "last_told": "u2"})
    False
    """

    def __init__(self, state: Any = None, *, window: float = REPEAT_WINDOW_S) -> None:
        self.window = window
        self._told: dict[str, dict] = {
            sid: {name: kept[name] for name in _KEPT}
            for sid, kept in (state.items() if isinstance(state, Mapping) else ())
            if isinstance(kept, Mapping)
            and all(isinstance(kept.get(name), str) for name in _KEPT)
            and _seconds(kept["at"]) is not None
        }

    def is_repeat(self, record: Mapping[str, Any], *, shown: bool = True) -> bool:
        """Is this ask (an ``ask`` line of the event log) nothing but the last one told of
        its session? One that is not is remembered as told now, unless the watcher's own
        filters keep it from being ``shown``."""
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
            and record.get("ask_alone") is True
            and (kept["key"], kept["last_told"]) == (key, last_told)
            and 0 <= now - _seconds(kept["at"]) <= self.window
        ):
            return True
        self._told[sid] = {"last_told": last_told, "key": key, "at": at}
        return False

    def as_dict(self, *, now: float) -> dict[str, dict]:
        """What is still remembered at ``now`` (epoch seconds), as JSON-able values."""
        return {
            sid: kept
            for sid, kept in self._told.items()
            if now - _seconds(kept["at"]) <= self.window
        }
