"""An ask said again, with nothing said to the session in between, is not news (#810).

A session that waits on its person often ends every later turn with the same request, and
each of those turns ends because a background task reported, not because anyone answered.
The watch tells such an ask once.

Only one form of ask can be a repeat: a message that *ends* with the session saying what
the one thing is, and naming it by a link or an issue number::

    The only thing waiting on you is the yes for acme/app#12.

That sentence says for itself that nothing else is asked, so the report above it may
change from turn to turn. Any other ask is told every time: whether two free sentences ask
the same thing is a guess, and a wrong guess hides a question from the person.

Two facts decide, both written on the ask's own line of the event log by the ``Stop``
hook, which holds the whole message and the transcript: ``ask_key`` (:func:`ask_key`) and
``told_at``, when the session was last told something before it said this
(:func:`last_told_at`). :class:`ToldAsks` is the watch's side. The two errors do not cost
the same: a repeat let through costs the watcher one turn, an ask held back is one the
person may not hear of. So whatever is not known (no key, no time, a line written by an
older hook) counts as new.

>>> once = ask_key("Merged two. The only thing waiting on you is the yes for acme/app#12.")
>>> once == ask_key("CI is green. The only thing waiting on you is still the yes for acme/app#12.")
True
>>> once == ask_key("CI is green. The only thing waiting on you is the yes for acme/app#13.")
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

__all__ = ["REPEAT_WINDOW_S", "ToldAsks", "ask_key", "last_told_at"]

#: How long an ask that was told stays told. Past it, one still standing is told again:
#: a reminder a night later is worth a turn.
REPEAT_WINDOW_S = 12 * 3600

#: The sentence that says what the one thing is, up to the thing itself.
_THE_ONLY_THING = re.compile(
    r"\bthe only thing (?:still )?"
    r"(?:waiting (?:on|for) you|that (?:still )?(?:needs|waits (?:on|for)) you)"
    r"(?: now)? is (?:still )?",
    re.IGNORECASE,
)
#: What names the thing: a link, or an issue number.
_NAMED = re.compile(r"https?://\S|#\d")
#: Words of the report above that may put a second thing to the person.
_MAY_ASK = re.compile(
    r"\?|\bplease\b|\b(?:can|could|would|will|should|may|do|did|have) (?:you|i)\b"
    r"|\byou(?:'ll|\u2019ll)? (?:need|must|should|can|could|decide|choose|pick)\b"
    r"|\byour (?:yes|no|ok|okay|call|approval|decision|choice|answer|go|word)\b"
    r"|\b(?:needs|need|on|for|from) you\b",
    re.IGNORECASE,
)
_LINK = re.compile(r"https?://[^\s)>\]]+")


def ask_key(said: str) -> str:
    """What the final message ``said`` ends by asking, as a hash; ``""`` when it does not
    end by naming the one thing it waits for, or when the rest of it may ask something too.

    >>> closing = "The only thing that needs you is the yes/no in acme/app#4."
    >>> bool(ask_key(closing)), ask_key("Should I drop the old table? " + closing)
    (True, '')
    >>> ask_key("The only thing waiting on you is the review."), ask_key("I need you to run it.")
    ('', '')
    """
    found = _THE_ONLY_THING.search(said)
    if not found:
        return ""
    report, thing = said[: found.start()], said[found.end() :]
    if not _NAMED.search(thing):
        return ""
    if _MAY_ASK.search(_LINK.sub(" ", report)) or asks_in(report):
        return ""
    meant = " ".join(thing.split()).removesuffix(".")
    return hashlib.sha256(meant.encode()).hexdigest()[:16]


def _is_told(record: Mapping[str, Any]) -> bool:
    """Is this transcript record something told to the session: a prompt, a message from
    another session, an answer to its question, a refused tool call? Not a tool's result, a background task's
    notice, a hook's words or a compaction's summary.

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
    if any(b.get("type") == "tool_result" for b in blocks):
        result = record.get("toolUseResult")
        # an answer to its question, or a tool call the person refused, with their words
        return (isinstance(result, Mapping) and "answers" in result) or any(
            b.get("is_error") and _REFUSED in str(b.get("content")) for b in blocks
        )
    said = " ".join(str(b.get("text") or "") for b in blocks) or content
    if record.get("isMeta"):
        return _kind(record) == "peer" or "<cross-session-message" in str(said)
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


def last_told_at(transcript: str | Path, *, before: str) -> str:
    """When the session of ``transcript`` was last told something, by its person or by
    another session, before it said ``before`` (its final message).

    ``""`` when no such record is found, when the message is not in the transcript, or when
    something was told after it: an answer that came while the hook ran must not read as
    known, and neither may the same words of an earlier turn stand for a message not
    written yet.

    >>> last_told_at("/nonexistent-file-for-doctest", before="Done.")
    ''
    """

    def told(records: list[Any]) -> str:
        for at in range(len(records) - 1, -1, -1):
            text = _text(records[at])
            if _is_told(records[at]):
                return ""
            if text and before.strip().endswith(text):
                stamps = (r.get("timestamp") for r in records[:at] if _is_told(r))
                return max((str(t or "") for t in stamps), default="")
        return ""

    records, _ = tail_records(transcript, enough=lambda rs: bool(told(rs)))
    return told(records)


def _seconds(stamp: Any) -> float | None:
    try:
        then = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return then.timestamp() if then.tzinfo else None


_KEPT = ("told_at", "key", "at")


class ToldAsks:
    """The last ask a watch told of each session.

    ``state`` is what :meth:`as_dict` gave, kept in the ``--once`` cursor; anything else
    is no memory at all.

    >>> told = ToldAsks()
    >>> ask = {"session_id": "s1", "at": "2026-01-05T12:00:00+00:00", "ask_key": "k",
    ...        "told_at": "2026-01-05T11:00:00Z"}
    >>> told.is_repeat(ask), told.is_repeat({**ask, "at": "2026-01-05T12:30:00+00:00"})
    (False, True)
    >>> told.is_repeat({**ask, "told_at": "2026-01-05T12:40:00Z"})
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

    def is_repeat(self, record: Mapping[str, Any]) -> bool:
        """Was this ask (an ``ask`` line of the event log) the last one told of its
        session? One that was not is remembered as told now."""
        sid, key = record.get("session_id"), record.get("ask_key")
        told_at, at = record.get("told_at"), record.get("at")
        if not (sid and isinstance(sid, str)):
            return False
        now = _seconds(at)
        known = all(isinstance(x, str) and x for x in (key, told_at, at))
        if not known or now is None:
            self._told.pop(sid, None)  # another ask came between
            return False
        kept = self._told.get(sid)
        if (
            kept
            and (kept["key"], kept["told_at"]) == (key, told_at)
            and 0 <= now - _seconds(kept["at"]) <= self.window
        ):
            return True
        self._told[sid] = {"told_at": told_at, "key": key, "at": at}
        return False

    def as_dict(self, *, now: float) -> dict[str, dict]:
        """What is still remembered at ``now`` (epoch seconds), as JSON-able values."""
        return {
            sid: kept
            for sid, kept in self._told.items()
            if now - _seconds(kept["at"]) <= self.window
        }
