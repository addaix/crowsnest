"""What one session told the person: its messages in order, and the asks among them.

The page's Log shows a session's story: what it said, newest first, and what is still
open. This module makes that record out of one transcript.

**openloops reads the transcript** (:func:`openloops.exchanges.exchanges`);
:mod:`crowsnest.tellings` reads a message. What is added here:

- which texts were *told*: the last of a turn, and any earlier one that asks, or has a
  lookout's telling or a footer in it (a lookout reports in the middle of a long turn);
- **an ask is one entry however often it is said** (:func:`asks_of`), and two asks are never
  one: messages join when they give the same reply or command, when one says nothing the
  other does not, or when they name the same issue in like words (:func:`_same`). Sharing
  an issue is not enough, nor is a reply that would do for anything ("yes", "go on");
- what became of it, in four states, each on evidence (:data:`OPEN`, :data:`ANSWERED`,
  :data:`SETTLED`, :data:`UNSURE`). **Silence settles nothing**, and neither does a later
  "nothing needs you", which is often about one part. An answer is the reply as a clause of
  its own with no doubt around it (:func:`_says`); anything less leaves the ask unsure.

The text is a session's own words and the person's: it stays on this machine until a page
that is behind the person's login takes it, through the page's sanitiser
(:func:`crowsnest.live.publishable_lines`). Nothing here writes a file.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import cached_property
from types import MappingProxyType
from typing import Any

from crowsnest import links as _links
from crowsnest.tellings import (
    ASKS,
    READER_VERSION,
    RECAP,
    TELLING,
    WRITEBACK,
    Asked,
    Part,
    asked_in,
    content_words,
    parts,
    reading,
)

__all__ = [
    "ANSWERED",
    "FILTERS",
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
#: The person typed the reply after it was last asked, as an answer and not in passing.
ANSWERED = "answered"
#: It gives no reply or command, and every issue or pull request it names was closed or
#: merged after it was last asked. One asked again after that asks for something else too.
SETTLED = "settled"
#: Everything else: the page says it *may* still wait.
UNSURE = "unsure"

#: Of the content words of the longer of two asks, the share the other must hold for the two
#: to be one, when neither gives a reply or a command. PROPOSED. An ask shown twice costs a
#: row; one hidden in another's entry is not seen.
LIKENESS = 0.5
#: And at least this many of them.
LIKE_WORDS = 2

#: What makes an answer doubtful in the sentence it is in, and anywhere in what was typed.
_DOUBT = re.compile(
    r"\b(?:no|not|never|don'?t|doesn'?t|didn'?t|won'?t|can'?t|cannot|isn'?t|except|unless|"
    r"but|until|if|when|once|after|before|only|instead|rather|almost|maybe|perhaps)\b",
    re.IGNORECASE,
)
_TAKEN_BACK = re.compile(
    r"\b(?:wait|hold on|actually|scratch that|never ?mind|cancel|not yet|on second thought|"
    r"i mean|sorry|don'?t do)\b",
    re.IGNORECASE,
)
#: Words before or after a reply that change nothing in it.
_POLITE = r"(?:ok|okay|sure|please|and|so|well|great|perfect|thanks|thank you|now)"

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
    place among what that message asks: it stays the same as the session goes on, and may
    change with the version of the rules. ``said_in`` holds every message, oldest first;
    ``refs`` are the addresses it names."""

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
            if said and (k == last or reports or reading(said).asks == ASKS):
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


@dataclass
class _Thread:
    """One ask and every message that says it. ``text`` and what is read from it are those
    of the telling that names the thing best, the newest of these."""

    first: str
    said: tuple[Message, ...]
    asked: Asked
    refs: tuple[str, ...] = ()
    #: An issue is named that has no address here: what became of it is not known.
    unplaced: bool = False

    @cached_property
    def replies(self) -> frozenset[str]:
        """The replies that name the thing: "yes" would do for any."""
        return frozenset(_norm(r) for r in self.asked.replies if content_words(r))

    @cached_property
    def pasted(self) -> bool:
        return bool(self.replies or self.asked.commands)

    @cached_property
    def words(self) -> frozenset[str]:
        text = _LINK.sub(" ", self.asked.text) if self.refs else self.asked.text
        return content_words(" ".join((text, *self.asked.replies)))

    @cached_property
    def names(self) -> frozenset[str]:
        return frozenset(map(_links.identity, self.refs))


_LINK = re.compile(r"\[[^\]\n]*\]\([^)\s]*\)|https?://\S+|[\w.-]+/[\w.-]+#\d+")
_REF_READERS = (_links.from_markdown_links, _links.from_urls, _links.from_repo_refs)


def _refs_in(text: str) -> tuple[tuple[str, ...], bool]:
    """``(addresses, unplaced)`` of the issues and pull requests a text names."""
    found: dict[str, str] = {}
    for link in (link for read in _REF_READERS for link in read(text, {})):
        kind, _, _, number = _links.github_ref(link.url)
        if kind in ("issue", "pr") and number:
            found.setdefault(_links.identity(link.url), link.url)
    return tuple(found.values()), bool(re.search(r"#\d", _LINK.sub(" ", text)))


def _said_asks(message: Message) -> list[_Thread]:
    """What one message asks, each thing once."""
    asked = [a for part in message.parts for a in asked_in(part.text)]
    found = []
    for n, a in enumerate(asked):
        refs, unplaced = _refs_in(a.text)
        new = _Thread(f"{message.id}:{n}", (message,), a, refs, unplaced)
        # "Two things wait on you." says nothing of its own next to the two things
        if new.words or new.refs or new.pasted or len(asked) == 1:
            found.append(new)
    return found or [_Thread(f"{message.id}:0", (message,), a) for a in asked[:1]]


def _adds_nothing(a: _Thread, b: _Thread) -> bool:
    """Whether everything ``a`` says is in ``b``, and it says something."""
    return a.words <= b.words and a.names <= b.names and bool(a.words or a.names)


def _same(a: _Thread, b: _Thread) -> bool:
    """Whether two tellings are of one ask. On doubt they are two: one that is hidden in
    another's entry is answered with it."""
    if a.replies & b.replies or set(a.asked.commands) & set(b.asked.commands):
        return True
    if a.pasted and b.pasted:
        return False
    if a.pasted or b.pasted or bool(a.refs) != bool(b.refs):
        weak, strong = (b, a) if a.pasted or (a.refs and not b.pasted) else (a, b)
        return _adds_nothing(weak, strong)
    if _adds_nothing(a, b) or _adds_nothing(b, a):
        return True
    if not (a.words or a.refs or b.words or b.refs):
        return True  # both only say that something waits
    shared, most = len(a.words & b.words), max(len(a.words), len(b.words))
    return a.names == b.names and shared >= LIKE_WORDS and shared >= LIKENESS * most


def _joined(old: _Thread, new: _Thread) -> _Thread:
    """Two tellings of one ask, told in the newer's words unless these say less."""
    less = new.pasted < old.pasted or (
        new.pasted == old.pasted and _adds_nothing(new, old) and new.words < old.words
    )
    best = old if less else new
    refs = {_links.identity(u): u for u in (*old.refs, *new.refs)}
    said = {m.id: m for m in (*old.said, *new.said)}
    first = min((old, new), key=lambda t: t.said[0].at)
    return _Thread(
        first=first.first,
        said=tuple(sorted(said.values(), key=lambda m: m.at)),
        asked=best.asked,
        refs=tuple(refs.values()),
        unplaced=old.unplaced or new.unplaced,
    )


def _marks(thread: _Thread) -> frozenset[tuple[str, str]]:
    """What :func:`_same` compares: two tellings with no mark in common are never one."""
    return frozenset(
        [("word", w) for w in thread.words]
        + [("name", n) for n in thread.names]
        + [("reply", r) for r in thread.replies]
        + [("command", c) for c in thread.asked.commands]
    ) or frozenset([("points", "")])


def _threads(messages: Iterable[Message]) -> list[_Thread]:
    """The asks of the messages, each said once or many times."""
    threads: dict[int, _Thread] = {}
    marked: defaultdict[tuple[str, str], set[int]] = defaultdict(set)

    def keep(n: int, thread: _Thread) -> None:
        for mark in _marks(thread):
            marked[mark].add(n)
        threads[n] = thread

    for message in sorted(messages, key=lambda m: m.at):
        for ask in _said_asks(message):
            near = sorted(set().union(*(marked[m] for m in _marks(ask) if m in marked)))
            same = [n for n in near if _same(threads[n], ask)]
            if not ask.pasted and sum(threads[n].pasted for n in same) > 1:
                # it could be any of these: the one this message also tells, or none
                same = [n for n in same if threads[n].said[-1] is message]
                same = same if len(same) == 1 else []
            if not same:
                keep(len(threads), ask)
                continue
            # only one: joining two that were apart would let one answer settle both
            likest = [(len(threads[n].replies & ask.replies), n) for n in same]
            most = max(shared for shared, _ in likest)
            old = max(
                (n for shared, n in likest if shared == most),
                key=lambda n: threads[n].said[-1].at,
            )
            keep(old, _joined(threads[old], ask))
    return list(threads.values())


# --------------------------------------------------------------------------------------
# The answers


def _own_words(text: str) -> str:
    """What the person typed, less what they quoted. A reply in quote marks or code counts
    only when it is a line of its own.

    >>> _own_words('go on\\n> Reply `yes to both`').strip()
    'go on'
    >>> _own_words('what does "yes to both" do?')
    'what does \u2026 do?'
    """
    text = re.sub(r"```.*?(?:```|\Z)|\"\"\".*?(?:\"\"\"|\Z)", " ", text, flags=re.DOTALL)
    kept = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith(">"):
            continue
        if alone := re.fullmatch(r"([`\"“'])([^`\"”\n]+)[`\"”'][.!]?", line):
            kept.append(alone.group(2))
        else:
            kept.append(re.sub(r"`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”", "\u2026", line))
    return "\n".join(kept)


def _polite(clause: str) -> str:
    clause = re.sub(rf"^(?:{_POLITE} )+", "", clause)
    return re.sub(rf"(?: {_POLITE})+$", "", clause)


def _says(text: str, reply: str) -> bool:
    """Whether what the person typed gives a reply: as a sentence or a clause of its own,
    in no question, and with nothing near it that limits it or takes it back.

    >>> [_says(t, "yes to 7") for t in ("OK. Yes to 7, thanks", "yes to 7 and 8", "yes to 70",
    ...     "yes to 7? no", "not yes to 7", "yes to 7.5 as the limit", "Yes to 7, but not now")]
    [True, True, False, False, False, False, False]
    """
    wanted = _norm(reply)
    own = _own_words(text)
    if not wanted or _TAKEN_BACK.search(own):
        return False
    for line in own.splitlines():
        for sentence in re.split(r"(?<=[.!?;])\s+", line):
            if _polite(_norm(sentence)) == wanted and not sentence.rstrip().endswith("?"):
                return True
            clauses = re.split(r",\s+|\s+[-–—]\s+|\s+and\s+", sentence.rstrip())
            if wanted not in {_polite(_norm(c)) for c in clauses}:
                continue
            around = f" {_norm(sentence)} ".replace(f" {wanted} ", " … ")
            if "?" not in line and not _DOUBT.search(around):
                return True
    return False


def _answer(
    thread: _Thread, said: Sequence[Typed], elsewhere: Sequence[Typed], *, alone: bool
) -> Typed | None:
    """The first thing typed after the ask was last made that gives one of its replies.

    A reply that would do for anything ("yes") counts only as the whole of the next thing
    typed in the session, and only when its message asked nothing else (``alone``).
    """
    last = thread.said[-1].at
    given = [
        t
        for t in (*said, *elsewhere)
        if t.at > last
        and any(_says(t.text, r) for r in thread.asked.replies if content_words(r))
    ]
    after = min((t for t in said if t.at > last), key=lambda t: t.at, default=None)
    if after and alone:
        typed_ = _polite(_norm(_own_words(after.text)))
        if typed_ and typed_ in map(_norm, thread.asked.replies):
            given.append(after)
    return min(given, key=lambda t: t.at, default=None)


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
    threads = _threads(messages)
    asked_last = Counter(t.said[-1].id for t in threads)
    found = []
    for thread in threads:
        last = thread.said[-1]
        state, settled_at, settled_by = UNSURE, "", ""
        alone = asked_last[last.id] == 1
        answer = _answer(thread, said, said_elsewhere, alone=alone)
        typed_after = min((t.at for t in said if t.at > last.at), default="")
        checked = not (thread.pasted or thread.asked.replies or thread.unplaced)
        states = [ref_state(url) or {} for url in thread.refs] if checked else []
        if answer:
            state, settled_at, settled_by = ANSWERED, answer.at, answer.id
        elif _closed_after(states, last.at):
            state = SETTLED
            settled_at = max(str(s["closed_at"]) for s in states)
            settled_by = thread.refs[-1]
        elif (thread.asked.replies or thread.pasted or thread.refs) and not typed_after:
            state = OPEN
        found.append(
            Ask(
                id=thread.first,
                text=thread.asked.text,
                since=thread.said[0].at,
                last=last.at,
                said_in=tuple(m.id for m in thread.said),
                state=state,
                replies=thread.asked.replies,
                commands=thread.asked.commands,
                refs=thread.refs,
                settled_at=settled_at,
                settled_by=settled_by,
                typed_after=typed_after,
            )
        )
    return tuple(sorted(found, key=lambda a: a.last, reverse=True))


# --------------------------------------------------------------------------------------
# The document


#: The filters of a session's log, over the rows :func:`session_log` makes: what the page
#: and the command offer. A new kind of :data:`crowsnest.tellings.RULES` is a row here.
FILTERS: Mapping[str, Callable[[Mapping], bool]] = MappingProxyType(
    {
        "asks": lambda row: "need" in row["kinds"],
        "answers": lambda row: row["answers"],
        "recaps": lambda row: row["recap"],
        "write-backs": lambda row: row["writeback"],
    }
)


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
                "kinds": sorted(read.kinds),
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
