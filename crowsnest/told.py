"""What one session told the person: its messages in order, and the asks among them.

The page's Log shows a session's story: what it said, newest first, and what is still
open. This module makes that record out of one transcript.

**openloops reads the transcript** (:func:`openloops.exchanges.exchanges`);
:mod:`crowsnest.tellings` reads a message. What is added here:

- which texts were *told*: the last of a turn, and any earlier one with a lookout's telling
  or a footer in it (a lookout reports in the middle of a long turn);
- **an ask is one entry however often it is said** (:func:`asks_of`): the messages that
  give the same reply or command, or name the same issue in the sentence that asks, are
  one thread, with when it was first asked, when last, and how many times. An ask with none
  of these ("the phone test is still yours") joins the one whose words it repeats
  (:data:`LIKENESS`), and never joins two threads that differ in what they name;
- what became of it, in four states, each on evidence (:data:`OPEN`, :data:`ANSWERED`,
  :data:`SETTLED`, :data:`UNSURE`). **Silence settles nothing**, and neither does a later
  "nothing needs you", which is often about one part.

The text is a session's own words and the person's: it stays on this machine until a page
that is behind the person's login takes it, through the page's sanitiser
(:func:`crowsnest.live.publishable_lines`). Nothing here writes a file.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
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
#: Every issue or pull request it names was closed or merged after it was last asked. One
#: asked again after that is asking for something else too.
SETTLED = "settled"
#: Everything else: the page says it *may* still wait.
UNSURE = "unsure"

#: Of the content words of the shorter of two asks, the share the other must hold for the two
#: to be one ask. PROPOSED. Two asks shown as one still show the newer's words and every
#: message, while one ask shown four times buries the others.
LIKENESS = 0.5

#: Words that ask, or that any ask may hold: they tell no two asks apart.
_COMMON_WORDS = frozenset(
    [
        "a",
        "about",
        "above",
        "after",
        "again",
        "agree",
        "all",
        "also",
        "am",
        "an",
        "and",
        "any",
        "anything",
        "are",
        "as",
        "at",
        "ask",
        "asks",
        "be",
        "been",
        "before",
        "being",
        "both",
        "but",
        "by",
        "call",
        "can",
        "choice",
        "come",
        "command",
        "could",
        "do",
        "does",
        "done",
        "each",
        "else",
        "first",
        "for",
        "from",
        "get",
        "give",
        "go",
        "going",
        "has",
        "have",
        "here",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "last",
        "let",
        "like",
        "ll",
        "me",
        "minute",
        "minutes",
        "more",
        "my",
        "need",
        "needs",
        "new",
        "next",
        "no",
        "not",
        "nothing",
        "now",
        "of",
        "on",
        "once",
        "one",
        "only",
        "open",
        "or",
        "other",
        "out",
        "per",
        "please",
        "question",
        "questions",
        "re",
        "ready",
        "reply",
        "run",
        "s",
        "say",
        "see",
        "should",
        "so",
        "some",
        "still",
        "step",
        "steps",
        "t",
        "take",
        "tell",
        "than",
        "that",
        "the",
        "them",
        "then",
        "there",
        "these",
        "they",
        "thing",
        "things",
        "this",
        "three",
        "time",
        "to",
        "too",
        "try",
        "two",
        "type",
        "until",
        "up",
        "use",
        "ve",
        "wait",
        "waiting",
        "waits",
        "want",
        "was",
        "way",
        "we",
        "were",
        "what",
        "when",
        "whenever",
        "where",
        "whether",
        "which",
        "while",
        "who",
        "will",
        "with",
        "without",
        "word",
        "would",
        "yes",
        "yet",
        "you",
        "your",
        "yours",
    ]
)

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
    replies: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    refs: tuple[str, ...] = ()
    settled_at: str = ""
    settled_by: str = ""
    #: When the person next typed in the session after it was last asked. An unsure ask with
    #: this may well be settled, in words that cannot be matched.
    typed_after: str = ""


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
    keys: frozenset
    said: tuple[Message, ...]
    text: str
    words: frozenset[str]
    replies: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    refs: tuple[str, ...] = ()


def _content_words(text: str) -> frozenset[str]:
    """The words that tell one ask from another, a plural read as its singular.

    >>> sorted(_content_words("Your two phone tests are still yours: `yes to the menu`."))
    ['menu', 'phone', 'test']
    """
    words = re.findall(r"[^\W_]+", re.sub(r"\]\([^)\n]*\)", "]", text).casefold())
    return frozenset(
        w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        for w in words
        if w not in _COMMON_WORDS
    )


def _telling_sentence(asked: Sequence[str], keys: Iterable[str]) -> str:
    """Of the sentences of a part that ask, the one that says most: it holds a reply, a
    command or, failing that, the most content words."""
    keys = tuple(keys)
    best = max(
        asked,
        key=lambda s: (any(k in s for k in keys), len(_content_words(s)), len(s)),
    )
    return re.sub(r"^(?:[-*+]|\d+[.)]|\|)\s+", "", best).rstrip(" ;|")


def _said_asks(message: Message) -> list[_Thread]:
    """The asks of one message: one per part that asks."""
    found = []
    for part in message.parts:
        read = reading((part,))
        if read.asks != ASKS:
            continue
        refs = _refs_asked(part)
        keys = {("reply", _norm(r)) for r in read.replies}
        keys |= {("command", c) for c in read.commands}
        keys |= {("ref", r) for r in refs}
        text = _telling_sentence(
            read.ask or (part.text.splitlines()[0],), (*read.replies, *read.commands)
        )
        found.append(
            _Thread(
                keys=frozenset(keys),
                said=(message,),
                text=text,
                words=_content_words(text),
                replies=read.replies,
                commands=read.commands,
                refs=refs,
            )
        )
    return found


def _joined(old: _Thread, new: _Thread) -> _Thread:
    """Two tellings of one ask. The newer words count where they name the thing asked, or
    where the older ones did not either; so do its replies and commands
    (an old one may do the wrong thing by now)."""
    newer = new if new.keys or not old.keys else old
    return _Thread(
        keys=old.keys | new.keys,
        said=(*old.said, *(m for m in new.said if m not in old.said)),
        text=newer.text,
        words=old.words | new.words,
        replies=new.replies or old.replies,
        commands=new.commands or old.commands,
        refs=tuple(dict.fromkeys((*old.refs, *new.refs))),
    )


def _likeness(a: _Thread, b: _Thread) -> float:
    fewer = min(len(a.words), len(b.words))
    return len(a.words & b.words) / fewer if fewer else 0.0


def _the_same(threads: Sequence[_Thread], ask: _Thread) -> list[_Thread]:
    """The threads ``ask`` belongs to: every one it shares a key with, else the one whose
    words it repeats, where one of the two names nothing."""
    keyed = [t for t in threads if t.keys & ask.keys]
    if keyed:
        return keyed
    # the latest wins a tie: what was asked last is what is being repeated
    like = [t for t in reversed(threads) if not (t.keys and ask.keys)]
    best = max(like, key=lambda t: _likeness(t, ask), default=None)
    return [best] if best and _likeness(best, ask) >= LIKENESS else []


def _threads(messages: Iterable[Message]) -> list[_Thread]:
    """The asks of the messages, each said once or many times."""
    threads: list[_Thread] = []
    for message in messages:
        for ask in _said_asks(message):
            same = _the_same(threads, ask)
            for t in (*same, ask) if same else ():
                if t in threads:
                    threads.remove(t)
            whole = functools.reduce(_joined, (*same, ask))
            threads.append(whole)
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


def _closed_after(states: Sequence[Mapping], asked: str) -> bool:
    """Whether everything an ask names is done, and was done after it was last asked."""
    when = _epoch(asked)
    if not states or when is None:
        return False
    closed = [_epoch(s.get("closed_at")) for s in states if s.get("state") in _DONE]
    return len(closed) == len(states) and all(c is not None and c >= when for c in closed)


def _epoch(stamp: Any) -> float | None:
    try:
        at = datetime.fromisoformat(str(stamp or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return at.timestamp() if at.tzinfo else None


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
        typed_after = min((t.at for t in said if t.at > last.at), default="")
        states = [ref_state(url) or {} for url in thread.refs]
        if answer and answer.at > last.at:
            state, settled_at, settled_by = ANSWERED, answer.at, answer.id
        elif _closed_after(states, last.at):
            state = SETTLED
            settled_at = max(str(s["closed_at"]) for s in states)
            settled_by = thread.refs[-1]
        elif thread.keys and not typed_after:
            state = OPEN
        found.append(
            Ask(
                id=f"{first.id}:{n}",
                text=thread.text,
                since=first.at,
                last=last.at,
                said_in=tuple(m.id for m in thread.said),
                state=state,
                replies=thread.replies,
                commands=thread.commands,
                refs=thread.refs,
                settled_at=settled_at,
                settled_by=settled_by,
                typed_after=typed_after,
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
