"""What one session told the person: its messages in order, and the asks among them.

The page's Log shows a session's story: what it said, newest first, and what is still
open. This module makes that record out of one transcript.

**openloops reads the transcript** (:func:`openloops.exchanges.exchanges`);
:mod:`crowsnest.tellings` reads a message. What is added here:

- which texts were *told*: the last of a turn, and any earlier one with a lookout's telling
  or a footer in it (a lookout reports in the middle of a long turn);
- **an ask is one entry however often it is said** (:func:`asks_of`): the messages that
  give the same reply or command, or name the same issue in the sentence that asks, are
  one thread, with when it was first asked, when last, and how many times;
- what became of it, in four states, each on evidence (:data:`OPEN`, :data:`ANSWERED`,
  :data:`SETTLED`, :data:`UNSURE`). **Silence settles nothing**, and neither does a later
  "nothing needs you", which is often about one part.

The text is a session's own words and the person's: it stays on this machine until a page
that is behind the person's login takes it, through the page's sanitiser
(:func:`crowsnest.live.publishable_lines`). Nothing here writes a file.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from crowsnest import links as _links
from crowsnest.tellings import (
    ASKS,
    READER_VERSION,
    RECAP,
    TELLING,
    WRITEBACK,
    Part,
    ask_sentences,
    parts,
    reading,
)

__all__ = [
    "ANSWERED",
    "OPEN",
    "SETTLED",
    "UNSURE",
    "Ask",
    "Message",
    "Typed",
    "asks_of",
    "session_log",
    "told",
    "typed",
]

#: Nobody answered yet, and the ask can be checked: it names its reply, command or issue,
#: and the person has typed nothing in the session since it was last asked.
OPEN = "open"
#: The person typed the reply, in their own words and not as a quotation.
ANSWERED = "answered"
#: Every issue or pull request it names is closed or merged.
SETTLED = "settled"
#: Everything else: the page says it *may* still wait.
UNSURE = "unsure"

#: What an issue's state must be for the ask that names it to be settled.
_DONE = ("closed", "merged")
#: A write-back that says there is none.
_NONE = re.compile(r"\W*none\b", re.IGNORECASE)


@dataclass(frozen=True)
class Message:
    """One message to the person. ``id`` is its record's, the same in a forked copy;
    ``turn`` is the prompt it answers, and ``answers`` whether the person typed that."""

    id: str
    at: str
    turn: str
    answers: bool
    parts: tuple[Part, ...]


@dataclass(frozen=True)
class Typed:
    """Something the person typed."""

    id: str
    at: str
    text: str


@dataclass(frozen=True)
class Ask:
    """One thing asked, however often. ``id`` is the first message that asked it, with its
    place among that message's asks; ``said_in`` holds every message, oldest first."""

    id: str
    text: str
    since: str
    last: str
    said_in: tuple[str, ...]
    state: str = UNSURE
    reply: str = ""
    command: str = ""
    refs: tuple[str, ...] = ()
    settled_at: str = ""
    settled_by: str = ""


def _own_words(text: str) -> str:
    """What the person typed, less what they quoted or pasted in code.

    >>> _own_words('go on\\n> Reply `yes to both`').strip()
    'go on'
    """
    text = re.sub(r"```.*?(?:```|\Z)|\"\"\".*?(?:\"\"\"|\Z)", " ", text, flags=re.DOTALL)
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith(">"))


def told(exchanges: Iterable[Any], *, briefed: bool = False) -> tuple[Message, ...]:
    """The messages of a session's exchanges (:class:`openloops.exchanges.Exchange`).

    ``briefed``: the first prompt is the brief of the session that started this one, so
    the reply to it answers nobody.
    """
    found: dict[str, Message] = {}
    for i, e in enumerate(exchanges):
        by_person = e.origin == "human" and not (briefed and i == 0)
        last = len(e.texts) - 1
        for k, (text, uuid, at) in enumerate(zip(e.texts, e.text_uuids, e.text_times)):
            said = parts(text)
            reports = any(p.part in (TELLING, WRITEBACK, RECAP) for p in said)
            if said and (k == last or reports):
                found[uuid] = Message(uuid, at, e.uuid, by_person and k == last, said)
    return tuple(sorted(found.values(), key=lambda m: m.at))


def typed(exchanges: Iterable[Any], *, briefed: bool = False) -> tuple[Typed, ...]:
    """What the person typed in a session, oldest first."""
    return tuple(
        Typed(e.uuid, e.asked_at, e.prompt)
        for i, e in enumerate(exchanges)
        if e.origin == "human" and e.prompt.strip() and not (briefed and i == 0)
    )


# --------------------------------------------------------------------------------------
# The asks


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+|#\d+", str(text).casefold()))


def _refs_asked(part: Part) -> tuple[str, ...]:
    """The issues and pull requests linked in the lines of a part that ask."""
    found = []
    for line in part.text.splitlines():
        for sentence in re.split(r"(?<=[.!?;])\s+", line):
            if not ask_sentences(sentence):
                continue
            for link in _links.from_markdown_links(sentence, {}):
                kind, _, _, number = _links.github_ref(link.url)
                if kind in ("issue", "pr") and number:
                    found.append(_links.identity(link.url))
    return tuple(dict.fromkeys(found))


@dataclass
class _Thread:
    keys: set
    said: list
    reply: str = ""
    command: str = ""
    text: str = ""
    refs: tuple[str, ...] = ()


def _said_asks(message: Message) -> list[_Thread]:
    """The asks of one message: one per part that asks."""
    found = []
    for part in message.parts:
        read = reading((part,))
        if read.asks != ASKS:
            continue
        refs = _refs_asked(part)
        said = [("reply", _norm(r)) for r in read.replies]
        said += [("command", c) for c in read.commands]
        found.append(
            _Thread(
                keys={*said, *(("ref", r) for r in refs)},
                said=[message],
                reply=read.replies[-1] if read.replies else "",
                command=read.commands[-1] if read.commands else "",
                text=read.ask[0] if read.ask else part.text.splitlines()[0],
                refs=refs,
            )
        )
    return found


def _joined(old: _Thread, new: _Thread) -> _Thread:
    """Two tellings of one ask: the newer words, reply and command, where it has them."""
    return _Thread(
        keys=old.keys | new.keys,
        said=[*old.said, *(m for m in new.said if m not in old.said)],
        reply=new.reply or old.reply,
        command=new.command or old.command,
        text=new.text or old.text,
        refs=tuple(dict.fromkeys((*old.refs, *new.refs))),
    )


def _threads(messages: Iterable[Message]) -> list[_Thread]:
    """The asks of the messages, joined where two share a reply, a command or an issue."""
    threads: list[_Thread] = []
    for message in messages:
        for ask in _said_asks(message):
            same = [t for t in threads if t.keys & ask.keys]
            for t in same:
                threads.remove(t)
            whole = same[0] if same else None
            for t in same[1:]:
                whole = _joined(whole, t)
            threads.append(_joined(whole, ask) if whole else ask)
    return threads


def _answer(thread: _Thread, said: Sequence[Typed]) -> Typed | None:
    """The first thing typed after the ask was first made that is one of its replies."""
    replies = [value for kind, value in thread.keys if kind == "reply" and value]
    for t in said:
        if t.at <= thread.said[0].at:
            continue
        words = f" {_norm(_own_words(t.text))} "
        if any(f" {r} " in words for r in replies):
            return t
    return None


def asks_of(
    messages: Sequence[Message],
    *,
    said: Sequence[Typed] = (),
    said_elsewhere: Sequence[Typed] = (),
    ref_state: Callable[[str], Mapping | None] = lambda url: None,
) -> tuple[Ask, ...]:
    """The asks among the messages, the one asked last first.

    ``said`` is what the person typed in this session, ``said_elsewhere`` in others (an
    answer to a lookout settles it too). ``ref_state(url)`` is
    :func:`crowsnest.refstate.state_of`: what the store knows, ``None`` when it does not.
    """
    everywhere = sorted((*said, *said_elsewhere), key=lambda t: t.at)
    found = []
    for n, thread in enumerate(_threads(messages)):
        first, last = thread.said[0], thread.said[-1]
        state, settled_at, settled_by = UNSURE, "", ""
        answer = _answer(thread, everywhere)
        states = [ref_state(url) or {} for url in thread.refs]
        if answer and answer.at > last.at:
            state, settled_at, settled_by = ANSWERED, answer.at, answer.id
        elif states and all(s.get("state") in _DONE for s in states):
            state = SETTLED
            settled_at = max(str(s.get("closed_at") or "") for s in states)
            settled_by = thread.refs[-1]
        elif thread.keys and not any(t.at > last.at for t in said):
            state = OPEN
        found.append(
            Ask(
                id=f"{first.id}:{n}",
                text=thread.text,
                since=first.at,
                last=last.at,
                said_in=tuple(m.id for m in thread.said),
                state=state,
                reply=thread.reply,
                command=thread.command,
                refs=thread.refs,
                settled_at=settled_at,
                settled_by=settled_by,
            )
        )
    return tuple(sorted(found, key=lambda a: a.last, reverse=True))


# --------------------------------------------------------------------------------------
# The document


def session_log(
    messages: Sequence[Message], asks: Sequence[Ask], *, read_to: str = ""
) -> dict:
    """The record of one session as data: ``messages`` newest first, and ``asks``.

    A message says which of the page's filters it belongs to (``answers``, ``recap``,
    ``writeback``: one that says there is none does not count), whether it asks, and which
    asks it holds. ``read_to`` is when the last record read was written: an empty list of
    asks can only be claimed up to then.
    """
    held: dict[str, list[str]] = {}
    for ask in asks:
        for message in ask.said_in:
            held.setdefault(message, []).append(ask.id)
    rows = []
    for m in sorted(messages, key=lambda m: m.at, reverse=True):
        read = reading(m.parts)
        rows.append(
            {
                "id": m.id,
                "at": m.at,
                "turn": m.turn,
                "answers": m.answers,
                "recap": any(p.part == RECAP for p in m.parts),
                "writeback": any(
                    p.part == WRITEBACK and not _NONE.match(p.text) for p in m.parts
                ),
                "says": read.asks,
                "asks": held.get(m.id, []),
                "parts": [asdict(p) for p in m.parts],
            }
        )
    return {
        "reader": READER_VERSION,
        "read_to": read_to or max((m.at for m in messages), default=""),
        "messages": rows,
        "asks": [asdict(a) for a in asks],
    }
