"""What a message to the person says, read by rules: its parts, and the kinds of each.

A session's message is one text with several parts: what it says itself (``body``), what a
lookout relays about another session (``telling``, a paragraph that opens with a time and
the session's link), and the footer's ``writeback`` and ``recap``. :func:`parts` splits it.
:func:`kinds_of` reads which kinds of thing a part holds, by the rules in :data:`RULES`,
and :func:`reading` joins the parts into what a list of messages needs.

**A rule is data**: a kind, a version and patterns. A new kind is a new row, and its version
lets it be run alone over old text; a reader that keeps what a rule said keeps the version
beside it (:data:`READER_VERSION` is all of them together).

**Whether a message needs the person has three answers, never two** (:data:`ASKS`,
:data:`CLEAR`, :data:`SILENT`): it asks, it says that nothing is needed, or it does not
say. The rules miss some asks, and a missed one costs far more than one shown needlessly
(:data:`COSTS`), so *does not say* is never shown as *nothing is needed*.

**What asks is a sentence, not a part** (:func:`asked_in`): two asks of one paragraph are
two, each with the reply it gives, and only the alternatives of one choice stay together.
A phrase that says nothing is needed, or that something was answered, covers the words it
matches and no others: "nothing needs you except the release" asks.

Pure: no file, no network, no model.

>>> found = parts("Merged and live.\\n\\n> **Write-back:** none: no correction.\\n>\\n"
...               "> **Recap:** The parser is live. Reply `go on` to start the next one.")
>>> [(p.part, p.text) for p in found]
[('body', 'Merged and live.'), ('writeback', 'none: no correction.'), ('recap', 'The parser is live. Reply `go on` to start the next one.')]
>>> reading(found).asks, reading(found).replies
('asks', ('go on',))
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

__all__ = [
    "ASKS",
    "BODY",
    "CLEAR",
    "COSTS",
    "NEED",
    "READER_VERSION",
    "RECAP",
    "RULES",
    "SILENT",
    "TELLING",
    "WRITEBACK",
    "Asked",
    "Part",
    "Reading",
    "Rule",
    "ask_sentences",
    "asked_in",
    "content_words",
    "kinds_of",
    "parts",
    "reading",
    "replies_in",
]

#: The parts of a message.
BODY, TELLING, WRITEBACK, RECAP = "body", "telling", "writeback", "recap"

#: Whether a message needs the person: it asks, it says nothing is needed, or neither.
ASKS, CLEAR, SILENT = "asks", "clear", "silent"

#: The kind the three answers are about.
NEED = "need"

#: What each error of the reading costs, relative to one row shown needlessly. PROPOSED:
#: the person whose attention it is decides. A missed ask waits unseen until somebody asks
#: again; a message read as *nothing is needed* that did ask is worse, since the page then
#: says so in words. Rules are judged by these, never by a plain accuracy.
COSTS: Mapping[str, float] = MappingProxyType(
    {"ask_shown_needlessly": 1.0, "ask_not_seen": 20.0, "ask_read_as_clear": 50.0}
)

#: The longest reply or command offered to copy. Longer is a passage, not a reply.
MAX_REPLY = 160


@dataclass(frozen=True)
class Part:
    """One part of a message. ``about`` is the session a telling names, with its link."""

    part: str
    text: str
    about: str = ""
    about_url: str = ""


@dataclass(frozen=True)
class Asked:
    """One thing asked in a text. ``text`` is what asks it, as written, links and all;
    ``replies`` are the alternatives of one choice: any of them answers it."""

    text: str
    replies: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rule:
    """How one kind is read: any of ``when`` in a sentence, once the words that an
    ``unless`` matches are taken out of it."""

    kind: str
    version: int
    when: tuple[str, ...]
    unless: tuple[str, ...] = ()


@dataclass(frozen=True)
class Reading:
    """What one message says, for a list of messages."""

    asks: str = SILENT
    kinds: frozenset[str] = field(default_factory=frozenset)
    ask: tuple[str, ...] = ()
    replies: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()


# --------------------------------------------------------------------------------------
# The rules

#: Words that say nothing is needed. They cover what they match, and the rest of the
#: sentence can still ask.
_NOTHING = (
    (
        r"\bnothing (?:new |here |else |more |there |about it )?"
        r"(?:needs?|waits? (?:on|for)|is needed from|is waiting (?:on|for)|for|you need)\b"
        r"[^.,;:?\n]{0,20}(?:\byou\w*|the owner|to do)"
    ),
    r"\bneeds? nothing from (?:you\b|the owner)",
    r"\bnothing is needed\b(?: from you\b)?",
    r"\bno (?:action|reply) needed\b(?: from you\b)?",
    r"\bwithout anything from you\b",
    r"\bnothing you need to do\b",
    r"\bdon't run it yet\b",
)

#: The whole of a sentence that says it, with nothing that qualifies it ("nothing *else*",
#: "nothing *new*", "nothing needs you *now*").
_PLAINLY_NOTHING = re.compile(
    r"\W*(?:(?:so|ok|and),? )?(?:nothing (?:needs|waits (?:on|for)|is waiting (?:on|for)) you|"
    r"(?:nothing|no (?:action|reply))(?: is)? needed(?: from you)?|(?:it|this) needs nothing "
    r"from you|nothing (?:for you|you need) to do|nothing is needed from you)\W*",
    re.IGNORECASE,
)
#: Words of something that is not finished. A message with one is never read as *nothing is
#: needed*: it may be the person who is waited for.
_UNFINISHED = re.compile(
    r"\b(?:still|open|blocked|urgent|undecided|unanswered|expired|yours?|you|wait\w*|until|"
    r"unless|please|only|due|gone|fail\w*|not|cannot|can't|no access|pending|stuck|held|missing|needs?|decide|decision|before)\b",
    re.IGNORECASE,
)
#: Nothing is needed, less something: that something is asked.
_EXCEPT = re.compile(
    r"\b(?:except|apart from|aside from|other than|besides|beyond|but (?:the|your|this|that)|"
    r"(?:until|unless) you)\b",
    re.IGNORECASE,
)

#: Words about an answer already given, which read like an ask ("your yes is in").
_ALREADY = (
    (
        r"\byour (?:yes|answers?|choice|approval)\b[^.,;\n]{0,60}"
        r"\b(?:is|are|was|were|has|have been)\b"
        r"(?![^.\n]{0,20}\b(?:needed|missing|wanted|due|open|required|all I need)\b)[^.,;\n]{0,20}"
        r"\b(?:recorded|built|carried|saved|in|on|written|out|set)\b"
    ),
    r"\bcarrying out[^.,;\n]{0,60}",
    r"\bas you\b",
    r"\byou (?:approved|said|answered|chose|asked|decided)\b",
)

_COUNT = r"(?:one|two|three|four|five|a|short)"

RULES: tuple[Rule, ...] = (
    Rule(
        NEED,
        4,
        when=(
            (
                rf"\b{_COUNT} (?:\w+[ -]){{0,2}}"
                r"(?:repl(?:y|ies)|yes|answers?|word|commands?|sitting|sign-in)\b[^.\n]{0,40}"
                r"\b(?:from you|here|starts?|gets?|settles?|covers?|sends?|for you|is open|are open)"
            ),
            r"\bfrom you\b",
            r"\bquestions? (?:is |are |still )?(?:for|to) you\b",
            r"\buntil your\b",
            r"\byour (?:yes\b|answers?\b|ok\b|go-ahead|approval|phone test|sign-in|word\b)",
            r"\bstill yours\b",
            r"\bphone test\b",
            r"\bopen decision",
            r"\byou can (?:decide|settle)\b",
            r"\bon your list\b",
            r"\bthe same (?:yes|\w+ test|two \w+ steps|question)\b",
            r"\b(?:first thing|thing to do first|next step for you)\b",
            r"\bif you agree\b",
            r"\bopen for you\b",
            r"\bfor you\b[^.\n]{0,12}`",
            r"\bstill (?:open|waiting)\b[^.\n]{0,40}\byou\b",
            (
                r"\bstill the (?:main|only|new|first)?[^.\n]{0,20}\b(?:thing|question)"
                r"[^.\n]{0,20}\b(?:waiting|open|for you)"
            ),
            (
                r"\b(?:reply|answer|type|say|tell (?:me|that session|it|them))\b"
                r"[^.\n]{0,60}`[^`\n]+`"
            ),
            r"`[^`\n]+`[^.\n]{0,60}\b(?:settles|starts|sends|when(?:ever)? you)",
            r"\bwait(?:s|ing)?(?: still)? (?:for|on) (?:you\b|your\b|the owner)",
            r"\bneeds? you\b",
            r"\bneeds? your\b",
            r"\bstill need from you\b",
            (
                r"\byour (?:one |two |three |\w+ )?"
                r"(?:step|steps|part|call|choice|move|turn|decision to make)\b"
            ),
            r"\byours to (?:decide|make)\b",
            r"\b(?:are|is) yours\b",
            r"\bstays with you\b",
            r"\bheld for you\b",
            r"\bplease (?:check|open|run|listen|try|tell|answer|don't)\b",
            r"\bready to (?:listen|try|read)\b",
            r"\bfor you to (?:decide|answer|run|try|read|listen|do)\b",
            r"\bone command (?:switches|here|publishes|for you)\b",
            r"\bonly you can\b",
            r"\bwhen you have (?:time|a minute)\b",
            r"\bmay (?:I|we)\b[^?\n]{0,120}\?",
            r"\b(?:shall|should|do you want|would you like|can you|could you)\b[^?\n]{3,160}\?",
            r"\bbefore you start\b",
            r"\bstill (?:open )?(?:for|with) you\b",
            r"\bneeds a yes\b",
            r"\bonce you(?:'ve| have)? sa(?:y|id)\b",
            r"\b(?:let me know|tell me)\b",
            r"\b(?:do you (?:want|prefer)|would you (?:like|prefer))\b",
            r"\bI need (?:an? |the )?[^.\n]{0,60}\bbefore I\b",
            r"\b(?:pick|choose) (?:one|a|the|between)\b",
            r"\b(?:waits?|waiting) for (?:an? )?(?:approval|go-ahead|yes|answer|decision)\b",
            # a question; it is found by its mark, so a long line without one is cheap
            r"(?<=[^\s?])\?[\")*_”]{0,4}$",
        ),
        unless=_NOTHING,
    ),
)

#: The version of the whole reading: what a cache of readings is stamped with.
READER_VERSION = "1:" + ",".join(f"{r.kind}{r.version}" for r in RULES)


#: Words that ask, or that any ask may hold: they tell no two asks apart.
_COMMON = """
needed wanted waited still a about above after again agree all also am an and answer any anything approval approve
are as ask asks at be been before being both but by call can choice come command could
decision do does done each else first for from get give go going has have here how i if
in into is it its just know last let like ll me minute minutes more my need needs new
next no not nothing now of ok okay on once one only open or other out owner per please
prefer question questions re ready reply run s say see settle should so some start step
steps still sure t take tell than that the them then there these they thing things think
this three time to too try two type until up use ve wait waiting waits want was way we
were what when whenever where whether which whichever while who will with without word
would yes yet you your yours
"""
_COMMON_WORDS = frozenset(_COMMON.split())


def _any(patterns: Iterable[str]) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE)


_COMPILED = {r.kind: (_any(r.when), _any(r.unless) if r.unless else None) for r in RULES}
_SAYS_ALREADY = _any(_ALREADY)

# --------------------------------------------------------------------------------------
# The parts

_FENCE = re.compile(r"^[ \t]*```.*?(?:^[ \t]*```|\Z)", re.DOTALL | re.MULTILINE)
_SESSION_URL = r"[^)\s]*claude\.ai/code/[^)\s]*"
#: "**09:15** **[parser](https://claude.ai/code/...)** (main): ...": a lookout's telling.
_TELLING = re.compile(
    r"^\W{0,3}(?:\d{1,2} \w{3,9}[ ,]+)?[0-2]?\d:[0-5]\d(?: ?UTC)?\*{0,2}[ :,]*\*{0,2}"
    rf"\[(?P<about>[^\]\n]{{2,60}})\]\((?P<url>{_SESSION_URL})\)",
    re.MULTILINE,
)
#: "**09:15** ...": a telling that names no session, or names it without a link.
_TIMED = re.compile(
    r"^\W{0,3}\*\*[0-2]?\d:[0-5]\d\*\*\s+(?:\*\*(?P<about>[a-z0-9][\w.-]{2,40})\*\*)?",
    re.MULTILINE,
)
_WRITEBACK = re.compile(r"^>?[ \t]*\*\*Write-?back:?\*\*:?", re.MULTILINE | re.IGNORECASE)
_RECAP = re.compile(r"^>?[ \t]*\*\*Recap:?\*\*:?", re.MULTILINE | re.IGNORECASE)
_MARKERS = (
    (_TELLING, TELLING),
    (_TIMED, TELLING),
    (_WRITEBACK, WRITEBACK),
    (_RECAP, RECAP),
)
_QUOTED = re.compile(r"^>[ \t]?", re.MULTILINE)


def _less_rule(text: str) -> str:
    """A text without the rule that ends it."""
    text = text.strip()
    head, _, last = text.rpartition("\n")
    return head.rstrip() if len(last.strip()) >= 3 and not last.strip(" -") else text


def parts(text: str) -> tuple[Part, ...]:
    """The parts of a message, in order; what is before the first marker is the body.

    A marker inside a code block is text. A footer loses its quote marks and its rule.

    >>> [(p.part, p.about) for p in parts(
    ...     "**09:15** **[parser](https://claude.ai/code/session_1)**: merged.\\n\\n"
    ...     "**09:16** The build is green.")]
    [('telling', 'parser'), ('telling', '')]
    >>> parts("  ")
    ()
    """
    text = str(text or "")
    code = [m.span() for m in _FENCE.finditer(text)]
    cuts: dict[int, tuple[str, int, str, str]] = {}
    for pattern, part in _MARKERS:
        for m in pattern.finditer(text):
            start = text.rfind("\n", 0, m.start() + 1) + 1 if m.start() else 0
            k = bisect_right(code, (m.start(), len(text) + 1)) - 1
            if start in cuts or (k >= 0 and m.start() < code[k][1]):
                continue
            named = m.groupdict()
            cuts[start] = (
                part,
                m.end(),
                named.get("about") or "",
                named.get("url") or "",
            )
    starts = sorted(cuts)
    found = []
    if not starts or text[: starts[0]].strip():
        head = text[: starts[0]] if starts else text
        found.append(Part(BODY, _less_rule(head)))
    for start, end in zip(starts, [*starts[1:], len(text)]):
        part, after, about, url = cuts[start]
        footer = part in (WRITEBACK, RECAP)
        said = text[after if footer else start : end]
        said = _QUOTED.sub("", said) if footer else said
        found.append(Part(part, _less_rule(said), about, url))
    return tuple(p for p in found if p.text)


# --------------------------------------------------------------------------------------
# The reading

#: The address of a link: one level of brackets in it, as in ``.../Menu_(food)``.
_LINKED = re.compile(r"\]\((?:[^()\n]|\([^()\n]*\))*\)")
_BOUNDARY = re.compile(r"(?<=[.!?;])[)\"*_”]{0,3}\s+")
_COMMAND_BLOCK = re.compile(
    r"\s*```(?:bash|sh|shell|console|text)?[ \t]*\n(.*?)(?:```|\Z)", re.DOTALL
)
_ASKS_TO_SAY = re.compile(
    r"\b(?:repl(?:y|ies|ying)|answer|typ(?:e|ing)|say|yes to|wait(?:s|ing)? for|"
    r"until your|the reply)\b",
    re.IGNORECASE,
)
#: What follows a reply that is offered for what it does.
_DOES = re.compile(
    r"\W{0,4}(?:\w+ )?(?:settles?|starts?|sends?|covers?)\b", re.IGNORECASE
)
#: How far before a reply the word may stand that asks to say it.
_REACH = 80
_CODE_SPAN = re.compile(rf"`([^`\n]{{2,{MAX_REPLY}}})`")
_ALONE = re.compile(rf"\W{{0,8}}`[^`\n]{{2,{MAX_REPLY}}}`\W{{0,8}}")
#: A code span that is a name, a path or a flag, not words to say.
_IS_CODE = re.compile(r"[/_=<>{}$]|\.(?:py|js|ts|md|txt|json|toml)\b|^\W|\(\)")
_RUNS = re.compile(r"^cd \S")
_ITEM = re.compile(r"^\s{0,12}(?:[-*+]|\d{1,3}[.)])\s+(?:\[[ x]\]\s+)?")
_ROW = re.compile(r"^\s{0,12}\|")
_ROW_RULE = re.compile(r"^[\s|:-]+$")
#: What stands between two replies that are alternatives: "or", and commas before it.
_OR = re.compile(r"\W*(?:or|/)(?: just| simply| else)?\W*", re.IGNORECASE)
_COMMA = re.compile(r"\W*,\W*")
#: What stands between two replies of one list.
_LISTED = re.compile(r"[^.;\n]{0,24}")
#: A line that offers alternatives, and one that wants them all whatever else it says.
_ONE_OF = re.compile(
    r"\b(?:either|one of|pick|choose|which (?:one|(?:do|would|should|shall) (?:you|I|we)|"
    r"(?!(?:i|we|you|he|she|it|they|is|are|was|were|has|have|had|can|can't|could|will|would|"
    r"should|must|may|might|do|does|did|of|waits?|needs?|starts?|sends?|the|a|an)\b)\w+))\b",
    re.IGNORECASE,
)
_ALL_OF = re.compile(
    r"\b(?:both|all|each|every|these|those|things?|two|three|four|five|six|\d+)\b",
    re.IGNORECASE,
)
#: A line that only counts what follows it, or leads into it.
_LEADS_IN = re.compile(
    r":\W*$|\b(?:things?|one|two|three|four|five|six|\d+|these|following)\b",
    re.IGNORECASE,
)
#: The most alternatives of one choice.
_MOST_OPTIONS = 12


def _is_a_choice(line: str) -> bool:
    return bool(_ONE_OF.search(line)) and not _ALL_OF.search(line)


def _split(line: str) -> list[str]:
    """The sentences of a line; a stop inside a code span or a link ends none."""
    held = _CODE_SPAN.sub(lambda m: "x" * len(m.group()), line)
    held = _LINKED.sub(lambda m: "x" * len(m.group()), held)
    found, start = [], 0
    for m in _BOUNDARY.finditer(held):
        found.append(line[start : m.end()])
        start = m.end()
    return [s.strip() for s in (*found, line[start:]) if s.strip()]


def _sentences(text: str) -> list[str]:
    """The sentences of a text, links cut to their words."""
    return [_LINKED.sub("]", s) for line in text.splitlines() for s in _split(line)]


def _asks(sentence: str) -> bool:
    """Whether a sentence asks, by the rule for :data:`NEED`."""
    sentence = _LINKED.sub("]", sentence).replace("\u2019", "'")
    when, unless = _COMPILED[NEED]
    rest = unless.sub(" ", sentence)
    if rest != sentence and _EXCEPT.search(rest):
        return True
    return bool(when.search(_SAYS_ALREADY.sub(" ", rest).strip()))


def _is_clear(sentences: Iterable[str]) -> bool:
    """Whether a message says plainly that nothing is needed, and nothing else in it may."""
    plain = [bool(_PLAINLY_NOTHING.fullmatch(s)) for s in sentences]
    return any(plain) and not any(
        _UNFINISHED.search(s) for s, says in zip(sentences, plain) if not says
    )


def ask_sentences(text: str) -> tuple[str, ...]:
    """The sentences that ask something of the person, links cut to their words.

    >>> ask_sentences("Merged. The release needs your yes. Nothing else needs you.")
    ('The release needs your yes.',)
    >>> ask_sentences("Your yes is recorded.")
    ()
    """
    return tuple(s for s in _sentences(text) if _asks(s))


def _pasted(sentence: str, *, asks: bool = False) -> tuple[list[str], list[str], bool]:
    """``(replies, commands, alternatives)`` in the code spans of a sentence. A reply is one
    the sentence asks to say: the word that asks stands before it. ``asks`` says that what
    is around the sentence asks."""
    replies, commands, between = [], [], []
    end = None
    for m in _CODE_SPAN.finditer(sentence):
        said = m.group(1).strip().rstrip(".")
        if _RUNS.match(said):
            commands.append(said)
            continue
        before = _CODE_SPAN.sub(
            "\u2026", sentence[max(0, m.start() - _REACH) : m.start()]
        )
        listed = end is not None and _LISTED.fullmatch(sentence[end : m.start()])
        offered = _ASKS_TO_SAY.search(before) or _DOES.match(sentence[m.end() :][:40])
        if (asks or listed or offered) and _is_words(said):
            if end is not None:
                between.append(sentence[end : m.start()])
            replies.append(said)
            end = m.end()
    either = bool(between) and bool(_OR.fullmatch(between[-1]))
    return (
        replies,
        commands,
        either and all(_OR.fullmatch(b) or _COMMA.fullmatch(b) for b in between),
    )


def _one_each(
    text: str, replies: Iterable[str], commands: Iterable[str], *, either: bool
) -> list[Asked]:
    """A sentence as what it asks: once when its replies are alternatives, else once per
    reply and per command, since pasting one of them leaves the others open."""
    replies, commands = tuple(dict.fromkeys(replies)), tuple(dict.fromkeys(commands))
    if either or len(replies) + len(commands) < 2:
        return [Asked(text, replies, commands)]
    return [
        *(Asked(text, replies=(r,)) for r in replies),
        *(Asked(text, commands=(c,)) for c in commands),
    ]


def content_words(text: str) -> frozenset[str]:
    """The words that tell one ask from another, a plural read as its singular.

    >>> sorted(content_words("Your two phone tests are still yours: `yes to the menu`."))
    ['menu', 'phone', 'test']
    """
    return frozenset(
        w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        for w in re.findall(r"[^\W_]+", _LINKED.sub("]", text).casefold())
        if w not in _COMMON_WORDS
    )


@dataclass
class _Block:
    """A line of a text with what belongs to it: the items under it, and the code."""

    line: str = ""
    #: The head of the table under it.
    header: str = ""
    #: ``("item" | "code" | "command", text)``, in order.
    under: list[tuple[str, str]] = field(default_factory=list)


def _blocks(text: str) -> list[_Block]:
    """The lines of a text, each with the items, the table rows and the code under it."""
    found = [_Block()]

    def lines(piece: str) -> None:
        held = list(filter(str.strip, piece.splitlines()))
        for line, following in zip(held, [*held[1:], ""]):
            item = _ITEM.match(line)
            words = line[item.end() :].strip() if item else line.strip()
            if _ROW.match(line):
                if _ROW_RULE.match(line):
                    continue
                if _ROW.match(following) and _ROW_RULE.match(following):
                    found[-1].header = words
                else:
                    found[-1].under.append(("item", words.strip("| ")))
            elif _ALONE.fullmatch(words) and any(_pasted(words, asks=True)[:2]):
                found[-1].under.append(("code", words))
            elif item:
                found[-1].under.append(("item", words))
            else:
                found.append(_Block(words))

    at = 0
    for m in _FENCE.finditer(text):
        lines(text[at : m.start()])
        command = _COMMAND_BLOCK.match(m.group())
        if command and command.group(1).strip():
            found[-1].under.append(("command", command.group(1).strip()))
        at = m.end()
    lines(text[at:])
    return found


def _asked_of_line(line: str, before: str) -> list[Asked]:
    """What the sentences of one line ask. One that only points ("it needs your yes") is
    told with the sentence before it, which says what of."""
    found = []
    for sentence in _split(line):
        replies, commands, either = _pasted(sentence)
        if replies or commands or _asks(sentence):
            told = sentence if content_words(sentence) else f"{before} {sentence}".strip()
            found += _one_each(told, replies, commands, either=either)
        before = sentence
    return found


def _with_code(found: list[Asked], code: str, *, command: bool, before: str) -> None:
    """Give a reply or a command on a line of its own to the ask above it."""
    replies, commands = ([], [code]) if command else _pasted(code, asks=True)[:2]
    above = found.pop() if found else Asked(before or code)
    more = _is_a_choice(above.text) and len(above.replies) < _MOST_OPTIONS
    if replies and above.replies and not more:
        found.append(above)
        above = Asked(above.text)
    found.append(
        Asked(above.text, (*above.replies, *replies), (*above.commands, *commands))
    )


def _points(asked: Asked) -> bool:
    """Whether an ask only says that something waits: "two things wait on you"."""
    return not (asked.replies or asked.commands or content_words(asked.text))


def _is_lead_in(asked: Asked) -> bool:
    """Whether what follows an ask says what it asks: "one thing waits on you"."""
    said = asked.text
    heading = said.startswith(("**", "#"))
    leads = heading or bool(_LEADS_IN.search(said))
    return "?" not in said and leads and _points(asked)


def _asked_of_block(block: _Block, before: str) -> list[Asked]:
    found = _asked_of_line(block.line, before)
    before = block.line or before
    has_items = any(kind == "item" for kind, _ in block.under)
    a_choice = bool(found) and _is_a_choice(block.line)
    announces = (
        bool(_ASKS_TO_SAY.search(block.header))
        or _asks(block.header)
        or (
            bool(found)
            and not a_choice
            and (_points(found[-1]) or block.line.rstrip("*_ ").endswith(":"))
        )
    )
    if announces and has_items and found and _is_lead_in(found[-1]):
        found.pop()  # its items say what it announces
    for kind, text in block.under:
        if kind != "item":
            _with_code(found, text, command=kind == "command", before=before)
            continue
        code = _CODE_SPAN.match(text)
        if a_choice and code:
            _with_code(found, code.group(), command=False, before=before)
            found += _asked_of_line(text[code.end() :], before)
        elif asked := _asked_of_line(text, before):
            found += asked
        elif announces or (code and found):
            replies, commands, either = _pasted(text, asks=True)
            found += _one_each(text, replies, commands, either=either)
        before = text
    return found


def asked_in(text: str) -> tuple[Asked, ...]:
    """What a text asks of the person, one entry per thing asked, in order.

    A sentence asks by the rules, or by giving a reply or a command to paste. The items of
    a list that a line announces ("two things wait on you:") are asked one by one; under a
    line that offers a choice they are its alternatives.

    >>> [(a.text, a.replies) for a in asked_in(
    ...     "Two things wait on you:\\n- The menu: reply `yes to the menu`.\\n- The phone test.")]
    [('The menu: reply `yes to the menu`.', ('yes to the menu',)), ('The phone test.', ())]
    >>> [a.replies for a in asked_in("Reply `menu: left` or `menu: right`.")]
    [('menu: left', 'menu: right')]
    >>> [a.replies for a in asked_in("Reply `yes to the menu` and `yes to the release`.")]
    [('yes to the menu',), ('yes to the release',)]
    """
    found: list[Asked] = []
    before, just_said = "", False
    for block in _blocks(text):
        asked = _asked_of_block(block, before)
        if asked and found and just_said and _is_lead_in(found[-1]):
            found.pop()  # "One thing waits on you.", and the next line says which
        found += asked
        just_said = bool(asked)
        before = block.under[-1][1] if block.under else block.line
    return tuple(dict.fromkeys(found))


def replies_in(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(replies, commands)`` a text gives the person to paste, as written.

    A reply is a code span in a sentence that asks to say it, or alone on its line, and
    reads as words: a name, a path or a flag in code is none. A command starts with its
    ``cd`` or is a shell block.

    >>> replies_in("Reply `yes to both`. The fix is in `parser.py` and `main`.")
    (('yes to both',), ())
    >>> replies_in("Run this:\\n```bash\\ncd ~ && make it\\n```")
    ((), ('cd ~ && make it',))
    """
    asked = asked_in(text)
    return (
        tuple(dict.fromkeys(r for a in asked for r in a.replies)),
        tuple(dict.fromkeys(c for a in asked for c in a.commands)),
    )


def _is_words(said: str) -> bool:
    if _IS_CODE.search(said):
        return False
    return " " in said or said.casefold() in {"yes", "no", "go", "ok", "stop"}


def kinds_of(part: Part) -> frozenset[str]:
    """The kinds of thing a part holds, by :data:`RULES`."""
    found = set()
    for rule in RULES:
        when, unless = _COMPILED[rule.kind]
        if rule.kind == NEED:
            held = bool(asked_in(part.text))
        else:
            held = any(
                when.search(unless.sub(" ", s) if unless else s)
                for s in _sentences(part.text)
            )
        if held:
            found.add(rule.kind)
    return frozenset(found)


def reading(found: Iterable[Part]) -> Reading:
    """What the parts of one message say together.

    One part that asks makes the message ask; *nothing is needed* counts only when no part
    asks, and saying neither is its own answer.

    >>> reading(parts("Nothing needs you.")).asks, reading(parts("All merged.")).asks
    ('clear', 'silent')
    >>> reading(parts("Nothing new needs you; the key is still the main thing waiting.")).asks
    'asks'
    """
    found = tuple(found)
    kinds = frozenset().union(*(kinds_of(p) for p in found)) if found else frozenset()
    asked = [a for p in found for a in asked_in(p.text)]
    clear = _is_clear([s for p in found for s in _sentences(p.text)])
    return Reading(
        asks=ASKS if NEED in kinds else CLEAR if clear else SILENT,
        kinds=kinds,
        ask=tuple(dict.fromkeys(a.text for a in asked)),
        replies=tuple(dict.fromkeys(r for a in asked for r in a.replies)),
        commands=tuple(dict.fromkeys(c for a in asked for c in a.commands)),
    )
