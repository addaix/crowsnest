"""What one session told the person: its messages in order, and the asks among them.

The page's Log shows a session's story: what it said, newest first, and what is still
open. This module makes that record out of one transcript.

**openloops reads the transcript** (:func:`openloops.exchanges.exchanges`);
:mod:`crowsnest.tellings` reads a message. What is added here:

- which texts were *told*: the last of a turn, and any earlier one that asks, or has a
  lookout's telling or a footer in it (a lookout reports in the middle of a long turn);
- **an ask is one entry however often it is said** (:func:`asks_of`): messages join when
  they give the same reply or command, or when they say the same in like words
  (:func:`_same`), and the entry keeps every wording. Sharing an issue is not enough, nor
  is a reply that would do for anything ("yes", "go ahead");
- what became of it, in four states (:data:`OPEN`, :data:`ANSWERED`, :data:`SETTLED`,
  :data:`UNSURE`). **Only plain evidence closes an ask**: a thing typed that is its reply
  and nothing else, or the closing of the very issue it asked about. A doubt, a word more,
  and it stays *unsure*, which the page shows as "may still wait". Silence settles nothing,
  and neither does a later "nothing needs you".

The text is a session's own words and the person's: it stays on this machine until a page
that is behind the person's login takes it, through the page's sanitiser
(:func:`crowsnest.live.publishable_lines`). Nothing here writes a file.
"""

from __future__ import annotations

import dataclasses
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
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
#: row; one hidden in another's entry is not seen, so an entry keeps every wording.
LIKENESS = 0.5
#: And at least this many of them.
LIKE_WORDS = 2

#: Words before, after or between replies that change nothing in them.
_POLITE = frozenset(
    "ok okay sure please and so well great perfect thanks thank you now also".split()  # noqa: SIM905
)
#: Words of a reply that would do for anything: "go ahead", "merge it", "option a".
_ASSENT = frozenset(
    "accept ahead approved build close continue delete drop fine first good keep later look "  # noqa: SIM905
    "looks merge option proceed publish remove right run send ship skip start stop them".split()
)
#: What may be asked of an issue that its closing settles, and nothing else.
_OF_THE_ISSUE = frozenset(
    "approval approve close decide decision issue merge pr pull request review".split()  # noqa: SIM905
)
_DECIDES = re.compile(
    r"\b(?:yes|approv\w+|review|merge|close|decide|decision|go-ahead|ok)\b", re.IGNORECASE
)
#: What an ask waits for, or wants done, that the closing of an issue does not settle.
_NOT_BY_CLOSING = re.compile(
    r"\b(?:once|after|when|until|if|before|as soon as|tr(?:y|ies)|run|open|use|look|test|"
    r"check|then|also)\b",
    re.IGNORECASE,
)
#: What a plain answer has not: a question, a quotation (an ellipsis by then), a sign.
_UNPLAIN = re.compile(r"[^\w\s.,;:!'\u2019()#/&+*\"-]")
_REFUSALS = frozenset({"no", "not", "stop", "never", "none"})
#: What says that an answer did not do.
_DID_NOT_DO = re.compile(
    r"\b(?:not|again|still|failed|refused|rejected|once more|lost|missed|expired)\b|n'?t\b",
    re.IGNORECASE,
)
#: The longest ask whose links are read: a longer one is a paste.
_MAX_READ = 4000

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
    #: The other ways it was put, newest first: what was joined is never hidden.
    also: tuple[str, ...] = ()
    state: str = UNSURE
    replies: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    refs: tuple[str, ...] = ()
    settled_at: str = ""
    settled_by: str = ""
    #: When the person next typed in the session after it was last asked. An unsure ask with
    #: this may well be settled, in words that cannot be matched.
    typed_after: str = ""


def told(
    exchanges: Iterable[Any],
    *,
    briefed: bool = False,
    clean: Callable[[str], str] = str,
) -> tuple[Message, ...]:
    """The messages of a session's exchanges (:class:`openloops.exchanges.Exchange`).

    ``briefed``: the first prompt is the brief of the session that started this one, so
    the reply to it answers nobody. ``clean`` is given each message that is told, whole:
    a page's sanitiser must judge a text before it is split into parts.
    """
    found: dict[str, Message] = {}
    for i, e in enumerate(exchanges):
        by_person = e.origin == "human" and not (briefed and i == 0)
        last = len(e.texts) - 1
        for k, (text, uuid, at) in enumerate(zip(e.texts, e.text_uuids, e.text_times)):
            said = parts(text)
            reports = any(p.part in (TELLING, WRITEBACK, RECAP) for p in said)
            if said and (k == last or reports or reading(said).asks == ASKS):
                kept = parts(clean(text))
                found[uuid] = Message(uuid, at, e.uuid, by_person and k == last, kept)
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


@dataclass(frozen=True)
class _Telling:
    """One ask in one message; ``n`` is its place there."""

    message: Message
    n: int
    asked: Asked

    @cached_property
    def _refs(self) -> tuple[tuple[str, ...], bool]:
        return _refs_in(self.asked.text)

    @property
    def refs(self) -> tuple[str, ...]:
        return self._refs[0]

    @property
    def unplaced(self) -> bool:
        """Whether it names an issue without its address: what became of it is not known."""
        return self._refs[1]

    @cached_property
    def replies(self) -> frozenset[str]:
        """The replies that name the thing: "yes" or "go ahead" would do for any."""
        return frozenset(_norm(r) for r in self.asked.replies if _names_a_thing(r))

    @cached_property
    def pasted(self) -> bool:
        return bool(self.replies or self.asked.commands)

    @cached_property
    def words(self) -> frozenset[str]:
        return content_words(" ".join((_less_refs(self.asked.text), *self.asked.replies)))

    @cached_property
    def around(self) -> frozenset[str]:
        """The words of what asks, less what it gives to paste."""
        return content_words(_CODE.sub(" ", _less_refs(self.asked.text)))

    def is_grounded(self, reply: str) -> bool:
        """Whether the message itself speaks of what a reply names. "Yes to the plan" from
        a message that has no plan may be another's plan."""
        said = " ".join(_CODE.sub(" ", part.text) for part in self.message.parts)
        return bool((content_words(reply) - _ASSENT) & content_words(said))

    @cached_property
    def names(self) -> frozenset[str]:
        return frozenset(map(_links.identity, self.refs))

    @cached_property
    def of_the_issue(self) -> bool:
        """Whether it asks for the issue itself to be decided, reviewed or closed."""
        return (
            bool(self.refs)
            and not (self.asked.replies or self.asked.commands or self.unplaced)
            and self.words <= _OF_THE_ISSUE
            and bool(_DECIDES.search(_less_refs(self.asked.text)))
            and not _NOT_BY_CLOSING.search(_less_refs(self.asked.text))
        )


def _names_a_thing(reply: str) -> bool:
    """
    >>> [_names_a_thing(r) for r in ("yes to the menu", "yes to 57", "go ahead", "option a")]
    [True, True, False, False]
    """
    return any(len(w) > 1 for w in content_words(reply) - _ASSENT)


_LINK = re.compile(
    r"\[([^\[\]\n]*)\]\([^()\s]*\)|https?://\S+|(?<![\w.-])[\w.-]{1,99}/[\w.-]{1,99}#\d+"
)
_REFERENCE = re.compile(r"\W*(?:\w+ )?[\w./-]*#\d+\W*|https?://\S+")
_CODE = re.compile(r"`[^`\n]*`")


def _less_refs(text: str) -> str:
    """A text without its addresses, and without the labels that only repeat one.

    >>> _less_refs("[Try it](https://x.org/a/b/pull/7) and [a/b#7](https://x.org/7)")
    'Try it and  '
    """

    def label(link: re.Match) -> str:
        words = link.group(1)
        return " " if words is None or _REFERENCE.fullmatch(words) else words

    return _LINK.sub(label, text)


_REF_READERS = (_links.from_markdown_links, _links.from_urls, _links.from_repo_refs)


def _refs_in(text: str) -> tuple[tuple[str, ...], bool]:
    """``(addresses, unplaced)`` of the issues and pull requests a text names."""
    if len(text) > _MAX_READ:
        return (), True
    found: dict[str, str] = {}
    for link in (link for read in _REF_READERS for link in read(text, {})):
        kind, _, _, number = _links.github_ref(link.url)
        if kind in ("issue", "pr") and number:
            found.setdefault(_links.identity(link.url), link.url)
    return tuple(found.values()), bool(re.search(r"#\d", _LINK.sub(" ", text)))


def _tellings(message: Message) -> list[_Telling]:
    """What one message asks, each thing once."""
    asked = (a for part in message.parts for a in asked_in(part.text))
    return [_Telling(message, n, a) for n, a in enumerate(dict.fromkeys(asked))]


def _adds_nothing(a: _Telling, b: _Telling) -> bool:
    """Whether everything ``a`` says is in ``b``, and it says something."""
    return a.words <= b.words and a.names <= b.names and bool(a.words or a.names)


def _same(a: _Telling, b: _Telling) -> bool:
    """Whether two tellings are of one ask. On doubt they are two."""
    if shared := a.replies & b.replies:
        near = a.around & b.around or a.around <= b.around or b.around <= a.around
        return bool(near) or all(t.is_grounded(r) for t in (a, b) for r in shared)
    if set(a.asked.commands) & set(b.asked.commands):
        return not (a.replies and b.replies)
    if a.pasted and b.pasted:
        return False
    if a.pasted or b.pasted:
        weak, strong = (b, a) if a.pasted else (a, b)
        return _adds_nothing(weak, strong)
    if (a.words, a.names) == (b.words, b.names):
        return True
    shared, most = len(a.words & b.words), max(len(a.words), len(b.words))
    if shared < LIKE_WORDS or a.names != b.names:
        return False
    return shared >= LIKENESS * most or a.words <= b.words or b.words <= a.words


@dataclass
class _Thread:
    """One ask: every telling of it, oldest first."""

    tellings: list[_Telling]

    @property
    def last(self) -> str:
        return self.tellings[-1].message.at

    @property
    def best(self) -> _Telling:
        """The newest telling that gives a reply or a command, else the newest."""
        return next((t for t in reversed(self.tellings) if t.pasted), self.tellings[-1])


def _marks(telling: _Telling) -> frozenset[tuple[str, str]]:
    """What :func:`_same` compares: two tellings with no mark in common are never one."""
    return frozenset(
        [("word", w) for w in telling.words]
        + [("name", n) for n in telling.names]
        + [("reply", r) for r in telling.replies]
        + [("command", c) for c in telling.asked.commands]
    ) or frozenset([("points", "")])


def _threads(messages: Iterable[Message]) -> list[_Thread]:
    """The asks of the messages, each said once or many times."""
    threads: list[_Thread] = []
    marked: defaultdict[tuple[str, str], set[int]] = defaultdict(set)
    for message in sorted(messages, key=lambda m: m.at):
        for new in _tellings(message):
            near = sorted(set().union(*(marked[m] for m in _marks(new) if m in marked)))
            same = [n for n in near if _same(threads[n].best, new)]
            if not new.pasted and sum(threads[n].best.pasted for n in same) > 1:
                # it could be any of these: the one this message also tells, or none
                same = [n for n in same if threads[n].tellings[-1].message is message]
                same = same if len(same) == 1 else []
            if same:
                # only one: joining two that were apart would let one answer settle both
                n = max(
                    same,
                    key=lambda n, new=new: (
                        len(threads[n].best.replies & new.replies),
                        threads[n].last,
                    ),
                )
                threads[n].tellings.append(new)
            else:
                n = len(threads)
                threads.append(_Thread([new]))
            for mark in _marks(threads[n].best):
                marked[mark].add(n)
    return threads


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
    text = re.sub(
        r"```.*?(?:```|\Z)|\"\"\".*?(?:\"\"\"|\Z)", "\u2026", text, flags=re.DOTALL
    )
    kept = []
    for line in text.splitlines():
        line = " ".join(line.split())
        if line.startswith(">"):
            continue
        if alone := re.fullmatch(r"([`\"“'])([^`\"”]+)[`\"”'][.!]?", line):
            kept.append(alone.group(2))
        else:
            kept.append(re.sub(r"`[^`]*`|\"[^\"]*\"|“[^”]*”", "\u2026", line))
    return "\n".join(kept)


def _given(text: str, known: AbstractSet[str]) -> frozenset[str]:
    """The replies that something typed gives, when it is replies and nothing else: a word
    more ("yes to the menu, later", "what is yes to the menu") and it gives none.

    ``known`` are the replies that were asked for, as :func:`_norm` writes them.

    >>> known = {"yes to 57", "yes to the menu", "skip it except npm"}
    >>> [sorted(_given(t, known)) for t in ("OK. Yes to 57, and yes to the menu, thanks!",
    ...     "Skip it, except npm", "yes to 57 and 58", "yes to 57?", "yes to 57. No, wait.")]
    [['yes to 57', 'yes to the menu'], ['skip it except npm'], [], [], []]
    """
    found: set[str] = set()

    def is_reply(piece: str) -> bool:
        words = _norm(piece).split()
        for ahead in range(len(words) + 1):
            if ahead and words[ahead - 1] not in _POLITE:
                return False
            end = len(words)
            while end >= ahead:
                if (said := " ".join(words[ahead:end])) in known or not said:
                    found.update({said} - {""})
                    return True
                if words[end - 1] not in _POLITE:
                    break
                end -= 1
        return False

    own = _own_words(text)
    if _UNPLAIN.search(own):
        return frozenset()
    for sentence in re.split(r"(?<=[.!;]) |\n", own):
        if len(sentence) > _MAX_READ:
            return frozenset()
        if is_reply(sentence):
            continue
        if not all(map(is_reply, re.split(r", | and ", sentence))):
            return frozenset()
    if len(found) > 1 and any(r.split()[0] in _REFUSALS for r in found):
        return frozenset()
    return frozenset(found)


def _did_not_do(reply: str, messages: Iterable[Message]) -> bool:
    """Whether a later message speaks of a reply as one that did not work."""
    return any(
        reply in _norm(sentence) and _DID_NOT_DO.search(sentence)
        for message in messages
        for part in message.parts
        for line in part.text.splitlines()
        if reply in _norm(line)
        for sentence in re.split(r"(?<=[.!?;])\s+", line)
    )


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
    asked_in_message = Counter(
        t.message.id for thread in threads for t in thread.tellings
    )
    known = {_norm(r) for h in threads for t in h.tellings for r in t.asked.replies}
    gave = sorted(
        ((t.at, t, _given(t.text, known)) for t in (*said, *said_elsewhere)),
        key=lambda given: given[0],
    )
    gave = [(t, replies) for _, t, replies in gave if replies]
    typed_at = sorted(t.at for t in said)
    asked_at = sorted(t.message.at for thread in threads for t in thread.tellings)

    def next_typed(at: str) -> str:
        k = bisect_right(typed_at, at)
        return typed_at[k] if k < len(typed_at) else ""

    own = {t.id for t in said}
    offers: defaultdict[str, list[_Thread]] = defaultdict(list)
    for thread in threads:
        for reply in thread.best.replies:
            offers[reply].append(thread)

    def latest(reply: str, at: str) -> _Thread | None:
        """Of the asks that offer one reply, the one it answers: the last one made."""
        asked = [h for h in offers[reply] if h.last < at]
        return max(asked, key=lambda h: h.last, default=None)

    def answer(thread: _Thread) -> Typed | None:
        """What was typed after the ask was last made that gives one of its replies. One
        that would do for anything counts only as the next thing typed in the session, and
        only when nothing else was asked in its message or since."""
        best, after = thread.best, next_typed(thread.last)
        alone = asked_in_message[thread.tellings[-1].message.id] == 1 and not (
            bisect_left(asked_at, after) - bisect_right(asked_at, thread.last)
        )
        generic = {_norm(r) for r in best.asked.replies} - best.replies
        here = {t.id for t in said if t.at == after} if alone and generic else set()
        for t, replies in gave:
            if t.at <= thread.last:
                continue
            fits = {
                r
                for r in replies & best.replies
                if latest(r, t.at) is thread and (t.id in own or best.is_grounded(r))
            }
            if fits or (t.id in here and replies & generic):
                return t
        return None

    found = []
    for thread in threads:
        answered = answer(thread)
        if answered is None:
            found.append(_ask(thread.tellings, thread.best, next_typed, ref_state))
            continue
        # The answer is to the tellings that gave its reply. What else was joined to them
        # says the same in our reading only, so it is shown on its own.
        to = [t for t in thread.tellings if t.pasted or t.asked.replies]
        ask = _ask(to, thread.best, next_typed, ref_state)
        later = [m for m in messages if m.at > answered.at]
        failed = any(_did_not_do(_norm(r), later) for r in ask.replies)
        found.append(
            dataclasses.replace(
                ask,
                state=UNSURE if failed else ANSWERED,
                settled_at="" if failed else answered.at,
                settled_by="" if failed else answered.id,
            )
        )
        if rest := [t for t in thread.tellings if t not in to]:
            found.append(_ask(rest, rest[-1], next_typed, ref_state))
    return tuple(sorted(found, key=lambda a: a.last, reverse=True))


def _ask(
    tellings: Sequence[_Telling],
    best: _Telling,
    next_typed: Callable[[str], str],
    ref_state: Callable[[str], Mapping | None],
) -> Ask:
    """One entry, with what is known of it apart from an answer."""
    first, last = tellings[0], tellings[-1].message.at
    typed_after = next_typed(last)
    refs = {_links.identity(u): u for t in tellings for u in t.refs}
    state, settled_at, settled_by = UNSURE, "", ""
    states = [ref_state(url) or {} for url in refs.values()]
    if _closed_after(states, last):
        if all(t.of_the_issue for t in tellings):
            state = SETTLED
            settled_at = max(str(s["closed_at"]) for s in states)
            settled_by = list(refs.values())[-1]
    elif (best.asked.replies or best.asked.commands or refs) and not typed_after:
        state = OPEN
    wordings = {_norm(t.asked.text): t.asked.text for t in tellings}
    wordings.pop(_norm(best.asked.text), None)
    return Ask(
        id=f"{first.message.id}:{first.n}",
        text=best.asked.text,
        since=first.message.at,
        last=last,
        said_in=tuple(dict.fromkeys(t.message.id for t in tellings)),
        also=tuple(reversed(wordings.values())),
        state=state,
        replies=best.asked.replies,
        commands=best.asked.commands,
        refs=tuple(refs.values()),
        settled_at=settled_at,
        settled_by=settled_by,
        typed_after=typed_after,
    )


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
