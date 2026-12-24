"""An ask said again, with nothing said to the session in between, is not news (#810).

A session that waits on its person often ends every later turn with the same request, and
each of those turns ends because a background task reported, not because anyone answered.
The watch tells such an ask once. Two facts decide it, both written on the ask's own line
of the event log by the ``Stop`` hook, which holds the whole message and the transcript:

``ask_key``
    A hash of what the message asks (:func:`ask_key`). Case, punctuation and the words that only mark a repeat
    ("still", "again") do not count; everything else does, a link's address included. An ask that does not say by itself what it is about ("I need you to
    confirm it") is keyed with the whole message around it.
``told_at``
    When the session was last told something, by its person or by another session
    (:func:`last_told_at`).

:class:`ToldAsks` is the watch's side: an ask is a repeat when that session's ask with the
same key was told within :data:`REPEAT_WINDOW_S` and the session was told nothing since.
The two errors do not cost the same. A repeat let through costs the watcher one turn; an
ask held back is one the person may not hear of. So whatever is not known (no key, no
time, a line written by an older hook) counts as new.

>>> once = ask_key("Waiting on you: the review of PR 87.")
>>> once == ask_key("Merged two. Still waiting on you: the review of PR 87")
True
>>> once == ask_key("Waiting on you: the review of PR 88.")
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
from crowsnest.triage import DFLT_OWNER, requests_in

__all__ = ["REPEAT_WINDOW_S", "ToldAsks", "ask_key", "last_told_at"]

#: How long an ask that was told stays told. Past it, one still standing is told again:
#: a reminder a night later is worth a turn.
REPEAT_WINDOW_S = 12 * 3600

#: Words that say only that an ask was made before.
_AGAIN = frozenset({"still", "again", "also", "yet"})

#: Words that point outside the ask, at what the rest of the message says.
_POINTS_ELSEWHERE = frozenset(  # noqa: SIM905
    "it its this that these those them they one ones another other others new next more "
    "above below following here there same both either all first last latest "
    "former latter".split()
)

#: "that" which only opens a clause ("the thing that needs you"), and points nowhere.
_OPENS_A_CLAUSE = re.compile(r"\bthat(?= (?:needs?|waits?|only|still|you|we|i)\b)", re.I)

#: Capitalised words that do not say which thing is meant.
_GENERIC_NAMES = frozenset(  # noqa: SIM905
    "github claude code mac slack gmail google yes no user you".split()
) | {DFLT_OWNER.casefold()}

_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")
#: Something that names one thing: a number, a link, a code span.
_NAMES_A_THING = re.compile(r"\d|https?://|`[^`]+`")
#: A capitalised word inside a sentence.
_PROPER = re.compile(r"(?<=[a-z\d,;] )[A-Z][a-z]\w+")


def _words(text: str) -> list[str]:
    return _WORD.findall(text.casefold().replace("’", "'"))


def _stands_alone(ask: str) -> bool:
    """Does ``ask`` say by itself what it is about?

    >>> _stands_alone("I still need you to send the email to Patrick.")
    True
    >>> _stands_alone("I need you to confirm it on GitHub."), _stands_alone("For you:")
    (False, False)
    """
    text = _OPENS_A_CLAUSE.sub("", ask).strip()
    if text.rstrip("*_ ").endswith((":", "…")) or _POINTS_ELSEWHERE & set(_words(text)):
        return False
    if _NAMES_A_THING.search(text):
        return True
    return any(w.casefold() not in _GENERIC_NAMES for w in _PROPER.findall(text))


def ask_key(said: str) -> str:
    """What a turn's final message ``said`` asks of the person, as a hash; ``""`` when it
    asks nothing. Every request counts (:func:`crowsnest.triage.requests_in`), so a second
    one added to an old one is news.

    >>> one = ask_key("PR 12 is ready. I need you to confirm it.")
    >>> one == ask_key("PR 13 is ready. I need you to confirm it."), ask_key("Merged.")
    (False, '')
    """
    asks = requests_in(said)
    if not asks:
        return ""
    meant = "\n".join(
        " ".join(w for w in _words(part) if w not in _AGAIN)
        for part in (asks if all(map(_stands_alone, asks)) else [said])
    )
    return hashlib.sha256(meant.encode()).hexdigest()[:16]


def _is_told(record: Mapping[str, Any]) -> bool:
    """Is this transcript record something told to the session: a prompt, a message from
    another session, an answer to its question? Not a tool's result, a background task's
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
        return isinstance(result, Mapping) and "answers" in result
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


def last_told_at(transcript: str | Path) -> str:
    """When the session of ``transcript`` was last told something, by its person or by
    another session, as its record says; ``""`` when no such record is found.

    >>> last_told_at("/nonexistent-file-for-doctest")
    ''
    """
    records, _ = tail_records(transcript, enough=lambda rs: any(map(_is_told, rs)))
    return max(
        (str(r.get("timestamp") or "") for r in records if _is_told(r)), default=""
    )


def _seconds(stamp: Any) -> float | None:
    try:
        then = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return then.timestamp() if then.tzinfo else None


class ToldAsks:
    """The asks a watch has told, per session, since that session was last told something.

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
        self._told: dict[str, dict] = {}
        for sid, kept in state.items() if isinstance(state, Mapping) else ():
            if isinstance(kept, Mapping) and isinstance(kept.get("keys"), Mapping):
                keys = {
                    str(key): at
                    for key, at in kept["keys"].items()
                    if _seconds(at) is not None
                }
                self._told[str(sid)] = {"told_at": str(kept.get("told_at")), "keys": keys}

    def is_repeat(self, record: Mapping[str, Any]) -> bool:
        """Was this ask (an ``ask`` line of the event log) told already? One that was not
        is remembered as told now."""
        sid, key = record.get("session_id"), record.get("ask_key")
        told_at, now = record.get("told_at"), _seconds(record.get("at"))
        if not (sid and key and told_at) or now is None:
            return False
        kept = self._told.get(sid)
        if kept is None or kept["told_at"] != told_at:
            kept = self._told[sid] = {"told_at": told_at, "keys": {}}
        before = _seconds(kept["keys"].get(key))
        if before is not None and 0 <= now - before <= self.window:
            return True
        kept["keys"][key] = record["at"]
        return False

    def as_dict(self, *, now: float) -> dict[str, dict]:
        """What is still remembered at ``now`` (epoch seconds), as JSON-able values."""
        fresh = {}
        for sid, kept in self._told.items():
            keys = {
                key: at
                for key, at in kept["keys"].items()
                if now - _seconds(at) <= self.window
            }
            if keys:
                fresh[sid] = {"told_at": kept["told_at"], "keys": keys}
        return fresh
