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
    "Part",
    "Reading",
    "Rule",
    "ask_sentences",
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
class Rule:
    """How one kind is read: any of ``when`` in a sentence that no ``unless`` matches."""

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

#: A sentence saying that nothing is needed: it never asks, whatever else it holds.
_NOTHING = (
    (
        r"\bnothing (?:new |here |else |more |there |about it )?"
        r"(?:needs?|waits? (?:on|for)|is needed from|is waiting (?:on|for)|for|you need)\b"
        r"[^.]{0,20}(?:you|the owner|to do)"
    ),
    r"\bneeds? nothing from (?:you|the owner)\b",
    r"\bnothing is needed\b",
    r"\bno (?:action|reply) needed\b",
    r"\bwithout anything from you\b",
    r"\bnothing you need to do\b",
    r"\bdon't run it yet\b",
)

#: A sentence about an answer already given, which reads like an ask ("your yes is in").
_ALREADY = (
    (
        r"\byour (?:yes|answers?|choice|approval)\b[^.\n]{0,60}"
        r"\b(?:is|are|was|were|has|have been)\b"
        r"(?![^.\n]{0,20}\b(?:needed|missing|wanted|due|open|required|all I need)\b)[^.\n]{0,20}"
        r"\b(?:recorded|built|carried|saved|in|on|written|out|set)\b"
    ),
    r"\bcarrying out\b",
    r"\bas you\b",
    r"\byou (?:approved|said|answered|chose|asked|decided)\b",
)

_COUNT = r"(?:one|two|three|four|five|a|short)"

RULES: tuple[Rule, ...] = (
    Rule(
        NEED,
        3,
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
        ),
        unless=_NOTHING,
    ),
)

#: The version of the whole reading: what a cache of readings is stamped with.
READER_VERSION = "1:" + ",".join(f"{r.kind}{r.version}" for r in RULES)


def _any(patterns: Iterable[str]) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE)


_COMPILED = {r.kind: (_any(r.when), _any(r.unless) if r.unless else None) for r in RULES}
_SAYS_NOTHING, _SAYS_ALREADY = _any(_NOTHING), _any(_ALREADY)

# --------------------------------------------------------------------------------------
# The parts

_FENCE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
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
_WRITEBACK = re.compile(r"^>?\s*\*\*Write-?back:?\*\*:?", re.MULTILINE | re.IGNORECASE)
_RECAP = re.compile(r"^>?\s*\*\*Recap:?\*\*:?", re.MULTILINE | re.IGNORECASE)
_MARKERS = (
    (_TELLING, TELLING),
    (_TIMED, TELLING),
    (_WRITEBACK, WRITEBACK),
    (_RECAP, RECAP),
)
_RULE_AT_END = re.compile(r"\n?\s*-{3,}\s*$")
_QUOTED = re.compile(r"^>[ \t]?", re.MULTILINE)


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
            if any(a <= m.start() < b for a, b in code) or start in cuts:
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
        found.append(Part(BODY, _RULE_AT_END.sub("", head).strip()))
    for start, end in zip(starts, [*starts[1:], len(text)]):
        part, after, about, url = cuts[start]
        footer = part in (WRITEBACK, RECAP)
        said = text[after if footer else start : end]
        said = _QUOTED.sub("", said) if footer else said
        found.append(Part(part, _RULE_AT_END.sub("", said).strip(), about, url))
    return tuple(p for p in found if p.text)


# --------------------------------------------------------------------------------------
# The reading

_LINKED = re.compile(r"\]\([^)\n]*\)")
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n")
_COMMAND_BLOCK = re.compile(r"```(?:bash|sh|shell|console)?\n(.*?)\n[ \t]*```", re.DOTALL)
_ASKS_TO_SAY = re.compile(
    r"\b(?:repl(?:y|ies|ying)|answer|typ(?:e|ing)|say|yes to|wait(?:ing)? for|"
    r"until your|the reply|settles?)\b",
    re.IGNORECASE,
)
_CODE_SPAN = re.compile(rf"`([^`\n]{{2,{MAX_REPLY}}})`")
_ALONE = re.compile(rf"\W*`[^`\n]{{2,{MAX_REPLY}}}`\W*")
#: A code span that is a name, a path or a flag, not words to say.
_IS_CODE = re.compile(r"[/_=<>{}$]|\.(?:py|js|ts|md|txt|json|toml)\b|^\W|\(\)")
_RUNS = re.compile(r"^cd \S")


def _sentences(text: str) -> list[str]:
    """The sentences of a text, links cut to their words."""
    return [s for s in _SENTENCE.split(_LINKED.sub("]", text)) if s.strip()]


def _asks(sentence: str) -> bool:
    when, unless = _COMPILED[NEED]
    if unless and unless.search(sentence):
        return False
    if _SAYS_ALREADY.search(sentence) and "`" not in sentence:
        return False
    return bool(when.search(sentence))


def ask_sentences(text: str) -> tuple[str, ...]:
    """The sentences that ask something of the person.

    >>> ask_sentences("Merged. The release needs your yes. Nothing else needs you.")
    ('The release needs your yes.',)
    >>> ask_sentences("Your yes is recorded.")
    ()
    """
    return tuple(s.strip() for s in _sentences(text) if _asks(s))


def replies_in(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(replies, commands)`` a text gives the person to paste, as written.

    A reply is a code span on a line that asks to say it, or alone on its line, and reads
    as words: a name, a path or a flag in code is none. A command starts with its ``cd``
    or is a shell block.

    >>> replies_in("Reply `yes to both`. The fix is in `parser.py` and `main`.")
    (('yes to both',), ())
    >>> replies_in("Run this:\\n```bash\\ncd ~ && make it\\n```")
    ((), ('cd ~ && make it',))
    """
    commands = [m.strip() for m in _COMMAND_BLOCK.findall(text) if m.strip()]
    replies: list[str] = []
    for line in _FENCE.sub("\n", text).splitlines():
        alone = bool(_ALONE.fullmatch(line.strip()))
        for m in _CODE_SPAN.finditer(line):
            said = m.group(1).strip().rstrip(".")
            if _RUNS.match(said):
                commands.append(said)
            elif (alone or _asks_for(line, m)) and _is_words(said):
                replies.append(said)
    return tuple(dict.fromkeys(replies)), tuple(dict.fromkeys(commands))


def _asks_for(line: str, span: re.Match) -> bool:
    """Whether the sentence around a code span asks to say it."""
    before = _SENTENCE.split(line[: span.start()])[-1]
    after = _SENTENCE.split(line[span.end() :])[0]
    return bool(_ASKS_TO_SAY.search(f"{before} … {after}"))


def _is_words(said: str) -> bool:
    if _IS_CODE.search(said):
        return False
    return " " in said or said.casefold() in {"yes", "no", "go", "go on", "ok", "stop"}


def kinds_of(part: Part) -> frozenset[str]:
    """The kinds of thing a part holds, by :data:`RULES`."""
    found = set()
    sentences = _sentences(part.text)
    for rule in RULES:
        when, unless = _COMPILED[rule.kind]
        if rule.kind == NEED:
            held = any(map(_asks, sentences)) or any(replies_in(part.text))
        else:
            held = any(
                when.search(s) and not (unless and unless.search(s)) for s in sentences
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
    replies: list[str] = []
    commands: list[str] = []
    asked: list[str] = []
    for p in found:
        said, run = replies_in(p.text)
        replies += said
        commands += run
        asked += ask_sentences(p.text)
    clear = any(_SAYS_NOTHING.search(s) for p in found for s in _sentences(p.text))
    return Reading(
        asks=ASKS if NEED in kinds else CLEAR if clear else SILENT,
        kinds=kinds,
        ask=tuple(dict.fromkeys(asked)),
        replies=tuple(dict.fromkeys(replies)),
        commands=tuple(dict.fromkeys(commands)),
    )
