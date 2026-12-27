"""Which sessions need you, which are safe to close, and which are still going.

The roster is not the useful answer. Thirty sessions sorted by status is still thirty
things to read, and the question underneath it is always the same three: *what needs me,
what can I stop thinking about, and what is still running?* This module answers that one.

**Four groups, and the fourth is the point.**

===================  =========================================================
group                what it means
===================  =========================================================
``needs_you``        holding for a person. ``why`` says which kind: a
                     ``question`` it has actually asked, a ``decision`` only a
                     person can make, or an ``action`` only a person can take
                     (attach a file, run a command, approve a purchase).
``safe_to_close``    it said, in its own words, that nothing is outstanding.
``working``          busy, or waiting on something that is not a person.
``unclassified``     **it did not say.** Not a guess, not a default.
===================  =========================================================

``unclassified`` exists because the expensive error here is a wrong
``safe_to_close``: a person who trusts it closes a terminal on work that was not
finished, and nothing ever tells them. So a verdict is only reached on *positive*
evidence -- a session that says nothing lands in ``unclassified``, and the honest
report of a machine whose sessions keep no ledgers is that most of them are unclassified.

**A ledger is append-only prose, and append-only prose cannot express current state.**
That is the fact the whole design turns on. A session that wrote "nothing outstanding" on
Monday and described a blocker on Wednesday has a file that says both, and the file has no
way of saying which is now true. The two directions are therefore treated *differently*,
because their costs are different:

*Needing a person is read from the whole file.* A request written on Monday and never
withdrawn is still open on Wednesday; a stale one costs a person a glance. Cheap to be
wrong.

*Being finished is read only from what the session said **last*** -- the ``state`` field,
which :func:`crowsnest.ledger.update_ledger` overwrites, or the final section of the free
part with nothing asking for a person after it. An all-clear buried in the middle of a
46 KB ledger is a report about Monday, and reading it as today's verdict is how somebody
closes a terminal on live work. Expensive to be wrong, so it is made hard.

**The signals, measured rather than assumed.** Of 181 ledgers on the machine this was
written for, 180 had an empty ``state:`` field and **none** had a non-empty ``open
questions:``. Everything sessions actually write goes into the ledger's free part as
prose, under whatever heading they chose -- ``## For Thor``, ``FOR THOR:``, ``Open for
Thor:``, ``Outstanding for Thor:``, ``**Open for Thor:**``, ``DECISION FOR THOR:`` -- and
only fifteen of the 181 contained any of them. A classifier that read only the structured
fields would have called every session unclassified; one that required an exact heading
would have found eight per cent of them. So :func:`from_ledger` reads the prose *and* the
fields, and the shipped ``crowsnest-worker`` skill now teaches the field, so the signal
gets better going forward rather than staying where it is.

**Every verdict says when its reason was said.** ``said_at`` comes from the reason's own
source, and ``said_at_basis`` names that source (:mod:`crowsnest.said`). For a waiting
session it is when the registry says it began waiting. For ledger prose it is the date in
the heading of the section the words sit in, or, when that heading has no date, the
ledger's last write, which is only an upper bound. A reader never borrows another time,
so a verdict with no source time has an empty ``said_at``. That is what stops a claim
five days old from being repeated as current (crowsnest#66).

**A request carries its asks, whole.** ``reason`` quotes the start of one request, clipped
to :data:`REASON_LIMIT` so a page stays a page. A ``needs_you`` verdict's ``asks``
(:class:`Ask`) are what it asks of a person, each unclipped and dated: first the request
its reason quotes (the question, the field, a statement to the end of its sentence and
block, or a section), then every other "for <person>" section in the file. A statement
elsewhere is not an ask. :func:`crowsnest.attention.fingerprint` reads them, so a link changed
after the reason, a second section appended later, or a change past the clip is a change
to the item (crowsnest#67). That makes this module's reading of an ask part of every
stored revision: a change to where an ask begins or ends resurfaces the items it touches.

``verdicts=`` is the seam: an ordered sequence of ``(row, ledger) -> Verdict | None``,
first non-``None`` winning. The default pair is the live registry signal -- which is
authoritative for *right now*, because a session that is `waiting` is waiting whatever its
ledger last said -- and then the ledger. openloops' digest (:func:`crowsnest.tools.brief`,
whose own store is already a seam) is the reader this exists to make room for.

>>> row = {'label': 's', 'status': 'waiting', 'waiting_for': 'input needed'}
>>> verdict = classify_row(row, ledger={})
>>> verdict['group'], verdict['why']
('needs_you', 'question')
>>> classify_row({'label': 's', 'status': 'idle'}, ledger={})['group']
'unclassified'
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache, partial
from typing import NamedTuple

from crowsnest.said import (
    LEDGER_SECTION,
    LEDGER_WRITTEN,
    from_epoch,
    from_stamp,
    heading_date,
    of_activity,
    parse,
    with_said,
)

__all__ = [
    "DFLT_OWNER",
    "GROUPS",
    "REASON_LIMIT",
    "WHYS",
    "Ask",
    "Verdict",
    "asks_in",
    "classify",
    "classify_row",
    "dflt_verdicts",
    "from_assistant",
    "from_ledger",
    "from_registry",
    "latest_section",
    "ledger_asks",
    "without_code",
]

#: The groups, in the order a person needs them. ``unclassified`` is last because it is
#: the residue, not a finding.
#: ``assistant`` holds the sessions that are the model behind an application
#: (:mod:`crowsnest.assistant`): never waiting on anyone, so never in ``needs_you``.
GROUPS = ("needs_you", "safe_to_close", "working", "assistant", "unclassified")

#: Why a session needs a person, when it does. ``question`` is one it actually asked;
#: ``decision`` is a choice only a person can make; ``action`` is something only a person
#: can do -- attach a file to an issue, run a command, approve a spend.
WHYS = ("question", "decision", "action")

#: How much of the sentence that decided a verdict is quoted back. Enough to recognise
#: the thing, not enough to make the report into the ledger.
REASON_LIMIT = 200


@dataclass(frozen=True)
class Ask:
    """One thing a session asks of a person, whole: never clipped, and dated from its source.

    ``said_at`` and ``said_at_basis`` are when these words were said, as a
    :class:`Verdict`'s are for its reason (:mod:`crowsnest.said`), and empty when no
    source gives a time.

    >>> Ask('attach the GIF').text
    'attach the GIF'
    """

    text: str
    said_at: str = ""
    said_at_basis: str = ""


@dataclass(frozen=True)
class Verdict:
    """One session's classification, and the evidence for it.

    ``reason`` is the session's own words wherever possible: a triage a person cannot
    check is one they end up re-deriving by opening every session, which is the work this
    was meant to remove. ``source`` says which reader decided, so a surprising verdict can
    be traced to the thing that produced it.

    ``said_at`` is when the words in ``reason`` were said, taken from their source, and
    ``said_at_basis`` names that source (one of :data:`crowsnest.said.BASES`). Both are
    empty when no source time is known. They are never filled with the time of reading.

    ``asks`` are what a ``needs_you`` verdict asks of a person, each whole and with its own
    time (:class:`Ask`). The first is the request ``reason`` quotes. Other verdicts have
    none.

    >>> Verdict('needs_you', why='decision', reason='squash or rebase?').as_dict()['group']
    'needs_you'
    """

    group: str
    why: str = ""
    reason: str = ""
    source: str = ""
    said_at: str = ""
    said_at_basis: str = ""
    asks: tuple[Ask, ...] = ()

    def as_dict(self) -> dict:
        """JSON-ready form, the asks as a list of dicts."""
        found = asdict(self)
        found["asks"] = list(found["asks"])
        return found


def _one_line(text: str, limit: int = REASON_LIMIT) -> str:
    text = " ".join(str(text or "").split())
    from crowsnest.live import cut_short  # it reads the roster's parts, as this does

    return cut_short(text, limit)


# --------------------------------------------------------------------------------------
# What a ledger says, in the shapes sessions actually write


#: The words that may open a "for <person>" heading. The person's name is not hardcoded:
#: ``owner=`` names them, and "you" and "the user" are matched either way, which is what a
#: session writes when it does not know the name.
_OPENERS = (
    r"open|outstanding|left|remaining|needs?|decision|question|blocked|waiting|todo|to do"
)

#: A date that may open such a heading, and the separator after it. This is the shape the
#: ``crowsnest-worker`` skill teaches: ``### 2026-09-15 — Open for Thor``.
_LEADING_DATE = (
    r"(?:\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"[\s—–:,-]+)?"
)


def _person_patterns(owner: str) -> tuple[re.Pattern, ...]:
    r"""Every way the real ledger directory says "this one needs a person".

    Derived by reading the 182 ledgers on the machine this was written for, rather than
    from a convention someone imagined. ``for the user`` turned out to be the *commonest*
    variant and was missing from the first draft, which silently dropped nine sessions
    that were genuinely blocked; ``manual-task`` is the user's own tracked keyword for a
    hand-back and was not consulted at all.

    >>> p = _person_patterns('thor')
    >>> any(x.search('## Open, for Thor') for x in p)
    True
    >>> any(x.search('**Decisions for the user (nothing done):**') for x in p)
    True
    >>> any(x.search('manual-task, needs Thor: add the connector') for x in p)
    True
    >>> any(x.search('Blocked on Thor (priv#145)') for x in p)
    True
    >>> any(x.search('### 2026-02-01 — Open for Thor') for x in p)
    True
    >>> any(x.search('for thorough testing, run the suite') for x in p)
    False
    """
    who = re.escape(owner)
    person = rf"(?:{who}|you|the user|a human|the human)"
    yes = r"your\s+(?:yes|ok(?:ay)?|call|word|answer|approval|decision|choice|go-?ahead)"
    return (
        # A heading or lead-in that opens a section: "## Open, for Thor",
        # "**Decisions for the user (nothing done):**", "Outstanding for Thor:"
        re.compile(
            # `[^\S\n]`: from each line of a run of blank or quote lines, a `\s` here would
            # read the rest of the run again
            rf"(?im)^(?:[^\S\n]|[>*#_-])*{_LEADING_DATE}(?:(?:{_OPENERS})[^\n:]{{0,40}})?"
            rf"\bfor\s+{person}\b(?![\w-])"
        ),
        # A statement anywhere: "needs Thor", "blocked on the user", "only you can"
        re.compile(
            rf"(?i)\b(?:(?:needs?|blocked on|waiting on|pending on|only)\s+{person}"
            rf"|(?:needs?|blocked on|waiting (?:on|for)|pending)\s+{yes})\b(?![\w-])"
        ),
        # The user's own keyword for something handed back to them
        re.compile(r"(?i)\bmanual-task\b"),
        # "it needs a human to sign in", "I cannot do this from here"
        re.compile(r"(?i)\b(?:it )?needs a human\b"),
        # A sentence that is a request: "Please approve acme/app#12"
        re.compile(
            r"(?im)(?:^|(?<=[.!;:]))[ \t>*_-]{0,8}please[ \t]+(?:approve|confirm|pick|choose"
            r"|decide|tell[ \t]+me|send[ \t]+me|let[ \t]+me[ \t]+know)\b"
        ),
        # "## Manual tasks" over a list. Only as a heading (:data:`_AS_A_HEADING`): in a
        # sentence the plural is mostly a report ("no manual tasks were left") (#696)
        re.compile(r"(?i)\bmanual(?:[ \t]+tasks?|-tasks)\b"),
    )


#: Which of :func:`_person_patterns` asks only on an undated heading: the last.
_AS_A_HEADING = 5
#: And which are sentences that only ask politely, read after every other request.
_NOT_PLAIN = (4,)


def _for_person(owner: str) -> re.Pattern:
    """The heading form alone -- the one that opens a *section* a reason can be read from."""
    return _person_patterns(owner)[0]


#: A session saying, in its own words, that nothing is outstanding. Deliberately narrow:
#: each alternative names *the work* or *a person*, never a bare adjective, because
#: "all green" is about a test suite, "nothing is faster" is about speed, and "no
#: blockers" is what an adversarial review says about a diff.
_ALL_CLEAR = re.compile(
    r"(?i)\b("
    r"nothing (?:else |further )?(?:is )?(?:outstanding|open|left|blocked|blocking|pending)"
    # The person, named or pronouned -- never `\w+`: "Nothing needs recomputing" is not
    # a session telling you it is finished, and reading it as one closes live work.
    r"|nothing (?:needs|blocking|waiting on|for) (?:you|your|me|him|her|them|anyone|anybody)"
    r"|no (?:open|outstanding|remaining) (?:questions?|items?|blockers?|work)"
    r"|(?:all|everything) (?:is )?(?:landed|merged|done|handled|closed out|complete)"
    r"|(?:the )?work is (?:done|complete|finished)"
    r"|closed out"
    r")\b"
)

#: A word that makes the all-clear after it one about the code, not the work.
_ABOUT_THE_CODE = r"|\b(?:review|verdict|audit|lint|ci|tests?|suite|scan|diff)\b"

#: What turns an all-clear into its opposite, or into a report about something else, when
#: it sits just before the phrase. Every one of these was found in a real ledger that the
#: first draft called ``safe_to_close``.
_NOT_REALLY = re.compile(
    r"(?i)("
    r"\b(?:not|never|cannot|can't|isn't|aren't|wasn't|won't|don't|doesn't"
    r"|nothing|none|no one|nobody)\b"  # negation, including "nothing is blocked on you"
    r"|\b(?:said|says|claimed|wrote|asked|told|per|quote)\b"  # somebody else's words
    r"|[\"\u201c\u2018']\s*$"  # an opening quotation mark
    + _ABOUT_THE_CODE
    + r"|\b\w+-wise\b"  # "unmerged-branch-wise nothing outstanding"
    r")[^.!?\n]{0,40}$"
)
#: Its first half alone: "CI green, waiting on you" is about the work.
_NOT_SAID = re.compile(_NOT_REALLY.pattern.replace(_ABOUT_THE_CODE, ""))

#: A share of a count, in figures or words: "two of three", "3 out of the 4". "Three of
#: three" is the whole of it, and "a queue of 10" is a count.
_COUNT = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|a dozen)"
_SHARE = (
    rf"(?P<part>{_COUNT})[ \t]+(?:out[ \t]+)?of[ \t]+(?:the[ \t]+|its[ \t]+|my[ \t]+)?"
    rf"(?!(?P=part)\b){_COUNT}\b"
)

#: What makes an all-clear a hope, a condition or a share when it opens the clause:
#: "almost all merged", "if all merged, close me", "two of three all landed" (#819).
#: Kept apart from :data:`_NOT_REALLY`, which also decides what is *not* a request.
_HEDGED = re.compile(
    r"(?i)(?:\b(?:almost|nearly|virtually|practically)[ \t]+(?:[\w-]+[ \t]+){0,2}"
    r"|\b(?:if|unless|whether|when|once|as soon as|assuming|provided|hopefully|probably"
    r"|presumably|should be|trying to)\b[^.!?;:,\n]{0,40}"
    # "if CI is green, all merged": the condition opens the clause
    r"|(?:^|[.!?;:])[ \t*_>-]*(?:if|unless|when|once|as soon as|assuming|provided)\b"
    r"[^.!?;:\n]{0,40}"
    r"|\b(?:goal|aim|plan|target|hope)[ \t]*:[ \t]*"
    rf"|\b{_SHARE}[ \t]+(?:[\w-]+[ \t]+){{0,2}})$"
)

#: An all-clear that is asked ("everything merged? no") or waits for something ("all
#: merged, if CI passes"), read right after it (#819).
_ASKED = re.compile(
    r"(?i)[^.!;?\n]{0,200}\?(?![\w=&/])"
    r"|[ \t]*[,(\u2013\u2014-]?[ \t]*(?:if|once|when|unless|until|assuming|provided)\b"
)

#: Words that may follow an all-clear without qualifying it. Anything *else* that follows
#: turns it into a claim about something narrower -- "nothing open **in the editor**",
#: "nothing outstanding **on the parser**" -- and a claim about something narrower is not
#: a session saying it is finished.
_HARMLESS_TAIL = re.compile(r"(?i)^(?:here|now|any ?more|either|yet|at all|so far)\b")

#: What turns an all-clear into a report about *part* of the work when it follows. Real
#: examples: "all landed by other sessions before I started", "nothing outstanding on my
#: side", "unmerged-branch-wise nothing outstanding".
_ONLY_PARTLY = re.compile(
    r"(?i)^[^.!?\n]{0,40}\b(?:by (?:other|another)|on (?:my|their|his|her) (?:side|half|end)"
    r"|but|except|apart from|other than|aside from|besides)\b"
)

_FENCE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
_SECTION = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]")


def without_code(text: str) -> str:
    """``text`` with fenced code blocks blanked, lengths preserved.

    A comment inside a shell block is not the session speaking.

    >>> without_code('a\\n```\\nnothing outstanding\\n```\\nb').split()
    ['a', 'b']
    """
    return _FENCE.sub(lambda m: " " * len(m.group(0)), text or "")


def latest_section(text: str) -> str:
    """The last section of a ledger's free part -- the most recent thing it appended.

    A ledger is append-only by instruction, so the newest heading opens the only part that
    describes *now*. Everything above it is a record of what was true earlier, and reading
    an old all-clear as today's verdict is exactly the mistake this module exists to avoid.

    With no headings at all the whole thing is the latest section, which is right for a
    short ledger and harmless for a long one that never structured itself.

    >>> latest_section('## Mon\\n\\nall landed\\n\\n## Wed\\n\\nblocked on the key').strip()
    '## Wed\\n\\nblocked on the key'
    """
    found = list(_SECTION.finditer(text or ""))
    return text[found[-1].start() :] if found else (text or "")


#: A paragraph that opens with a label and a colon: ``Brief: ...``, ``For Thor: ...``.
_LABEL_LINE = re.compile(r"[ \t]*[A-Za-z][A-Za-z0-9 ._()-]{0,30}:\s")


def _latest_with_content(text: str) -> int:
    """Where the last section that says anything begins: a trailing empty ``## Notes``
    stub is not the latest word.

    >>> t = '## Mon\\n\\n- rotate the key\\n\\n## Notes\\n'
    >>> t[_latest_with_content(t):].strip()
    '## Mon\\n\\n- rotate the key\\n\\n## Notes'
    """
    end = len(text or "")
    while end:
        last = latest_section(text[:end])
        start = end - len(last)
        if last.partition("\n")[2].strip() or start == 0:
            return start
        end = start
    return 0


def _written(ledger: Mapping) -> tuple[str, str]:
    """The ledger's last write, as the time of words that carry none of their own."""
    at = from_epoch(ledger.get("updated_at"))
    return (at, LEDGER_WRITTEN) if at else ("", "")


def _state_written(ledger: Mapping) -> tuple[str, str]:
    """When the ``state`` field's words were written: its own stamp, never the file's time.

    The Stop hook rewrites the ledger every turn, so the file's time is the last turn's
    whatever day ``state`` was written (#312). A ``state`` with no stamp (a ledger written
    before the stamp existed, or by hand) is undated: ``('', '')``, and the reaper keeps it.

    >>> _state_written({'fields': {'state_at': '2026-12-01T10:00:00+00:00'}})
    ('2026-12-01T10:00:00+00:00', 'ledger section')
    >>> _state_written({'fields': {}, 'updated_at': 1767225600})
    ('', '')
    """
    from crowsnest.ledger import state_stamp

    stamp = from_stamp(state_stamp(ledger.get("fields") or {}))
    return (stamp, LEDGER_SECTION) if stamp else ("", "")


def _said_in(ledger: Mapping, text: str, offset: int) -> tuple[str, str]:
    """When the ledger words at ``offset`` in ``text`` were written.

    Only the headings of the sections the words sit in count. First the section's own
    heading, then each heading that encloses it: a request under ``### Open for Thor``
    inside ``## 2026-02-01`` was written that day. A sibling section's date belongs to
    other words, so it is not borrowed. With no dated heading around them, the words take
    the ledger's last write, which is an upper bound, and the basis says so.

    >>> _said_in({}, '## Mon\\n\\n## 2026-02-01 handoff\\n\\nattach the GIF', 30)
    ('2026-02-01', 'ledger section')
    >>> _said_in({}, '## 2026-02-01 start\\n\\n## Later\\n\\nattach the GIF', 30)
    ('', '')
    >>> _said_in({}, '## 2026-02-01\\n\\n### Open for Thor\\n\\nattach the GIF', 30)
    ('2026-02-01', 'ledger section')
    """
    chain: list[tuple[int, str]] = []  # the enclosing headings, outermost first
    for found in _SECTION.finditer(text or ""):
        if found.start() > offset:
            break
        end = text.find("\n", found.start())
        line = text[found.start() : end if end >= 0 else len(text)].lstrip(" \t")
        level = len(line) - len(line.lstrip("#"))
        chain = [(depth, head) for depth, head in chain if depth < level]
        chain.append((level, line))
    for _, heading in reversed(chain):
        dated = heading_date(heading)
        if dated and not _after_the_write(dated, ledger):
            return dated, LEDGER_SECTION
    return _written(ledger)


#: How far past the ledger's last write a heading's date may fall and still be the day
#: its words were written. The writer's zone can run up to a day ahead of UTC.
_ZONE_SLACK = timedelta(days=1)


def _after_the_write(dated: str, ledger: Mapping) -> bool:
    """Is ``dated`` later than the ledger's last write? Then it cannot be when the words
    were written: "### Release planned 2026-10-01" names a plan or a deadline. Taking
    that date would make the item newer than the file holding it, and never stale.

    >>> _after_the_write('2026-10-01', {'updated_at': 1767225600})  # written 2026-01-01
    True
    >>> _after_the_write('2026-01-01', {'updated_at': 1767225600})
    False
    >>> _after_the_write('2026-10-01', {})  # no last write to check against
    False
    """
    written = parse(from_epoch(ledger.get("updated_at")))
    found = parse(dated)
    if not isinstance(written, datetime) or found is None:
        return False
    if not isinstance(found, datetime):
        found = datetime.combine(found, time(), tzinfo=timezone.utc)
    return found > written + _ZONE_SLACK


#: How much of a line before a phrase is read for what turns it round. The patterns read
#: at most 40 characters and a word or two, all at the end, so the rest of a long line is
#: only a cost, paid again for every phrase in it (#696).
_BEFORE = 200


def _just_before(text: str, pos: int) -> str:
    """The end of the line before ``pos``, from a word's start.

    >>> _just_before("a line\\nis not closed out", 14)
    'is not '
    >>> _just_before("cannot " + "x" * 197, 204).startswith("not")
    False
    """
    start = max(text.rfind("\n", 0, pos) + 1, pos - _BEFORE)
    before = text[start:pos]
    if start and text[start - 1] != "\n":  # cut: "cannot" must not become "not"
        before = re.sub(r"^\S+", "", before)
    return before


def _is_hedged(text: str, found: re.Match) -> bool:
    """Is the all-clear ``found`` in ``text`` a hope, a share, a condition or a question?

    >>> [_is_hedged(t, _ALL_CLEAR.search(t)) for t in ('nearly all merged', 'all merged?')]
    [True, True]
    >>> _is_hedged('all merged, see #12', _ALL_CLEAR.search('all merged, see #12'))
    False
    """
    before = _just_before(text, found.start())
    return bool(_HEDGED.search(before) or _ASKED.match(text, found.end()))


def _is_a_real_all_clear(text: str, *, hedges: bool = True) -> re.Match | None:
    """The first all-clear in ``text`` that is not negated, quoted, or partial, nor, with
    ``hedges``, a hope, a condition or a question.

    >>> bool(_is_a_real_all_clear('Nothing outstanding.'))
    True
    >>> bool(_is_a_real_all_clear('This is NOT closed out.'))
    False
    >>> bool(_is_a_real_all_clear('all landed by other sessions before I started'))
    False
    >>> bool(_is_a_real_all_clear('There is nothing open in the editor.'))
    False
    >>> bool(_is_a_real_all_clear('the review said no blockers'))
    False
    >>> bool(_is_a_real_all_clear('almost all merged'))
    False
    >>> bool(_is_a_real_all_clear('Everything merged? No.'))
    False
    """
    for found in _ALL_CLEAR.finditer(text or ""):
        before = _just_before(text, found.start())
        after = text[found.end() :].split("\n", 1)[0]
        if _NOT_REALLY.search(before) or _ONLY_PARTLY.search(after):
            continue
        if hedges and _is_hedged(text, found):
            continue
        # The phrase has to *end the clause*. A word continuing it makes the claim about
        # something narrower than the work: "nothing open in the editor" is about an
        # editor, and no reading of it means this session is finished.
        tail = after.lstrip(" \t)*_\u2019'\"")
        if tail and not tail[0] in ".,;:!?\u2014-" and not _HARMLESS_TAIL.match(tail):
            continue
        return found
    return None


#: The ``state`` field's own vocabulary: a status token, alone or followed by a separator
#: and the evidence (``done — PR #19 merged, CI green``). Only the structured field is
#: read this way; prose in the free part keeps :func:`_is_a_real_all_clear`'s rules.
#: The token has to end where a separator starts: "done with phase 1" is a claim about
#: phase 1, not about the session. A leading bullet and markdown emphasis are allowed.
_STATE_TOKEN = re.compile(
    r"(?i)^[\s*_`>-]*(?P<token>done|safe[ _-]to[ _-]close)[*_`]*"
    r"(?:[ \t]*(?:\n|$)|[ \t]*[—–:;,.(!·]|[ \t]+-+[ \t])"
)

#: What names a piece of work: "#13", "the parser", "issue 4", "o/r#5", a link.
_TO_A_REF = (
    r"[ \t]+(?:(?:the|a|an|issue|pr|step|phase)\b|[\w.-]*(?:/[\w.-]+)?#\d|https?://)"
)
#: The next step as an order: "then rebase #12". "then merged" is over.
_THEN = (
    r"then[ \t]+(?:rebase|merge|land|fix|review|close|deploy|publish|test|open|start"
    r"|move|work|write|add|update|check|run|look)\b"
)
#: After "now", how the finished thing behaves: "now passing", "now using the new store".
_BEHAVES = (
    r"(?:pass|work|us|match|show|return|render|serv|build|compil|support|follow|read"
    r"|point|report|handl|send|gett|answer|liv|track|exist|includ|noth|anyth|morn"
    r"|even)ing\b(?![ \t]+on[ \t]+(?:#|the\b|a\b))"
)

#: Work in hand, as the word that opens a clause: "deploying", "rebasing #14" (#819).
_AT_WORK = (
    r"(?:(?:(?:re)?(?:deploy|publish|releas|bas|upload|migrat|build|test|push)|clean"
    rf"|writ|monitor|finish|resolv)ing\b|landing\b(?={_TO_A_REF}))"
)
#: ... unless the clause says that it is over: "testing #12 passed", "testing: green",
#: "#12 testing guide landed". Not "uploading the finished video".
_NOT_OVER = (
    r"(?!:?[ \t]+(?:showed|confirmed|covered|added)\b)"
    r"(?!:?[ \t]+(?:(?!(?:that|if|whether|how|what|until|now|since|as|before|after|once"
    r"|my)\b)[\w#./-]+[ \t]+){0,4}?"
    r"(?:passed|succeeded"
    r"|(?<!\bthe )(?<!\ba )(?:finished|worked)"
    r"|(?:done|complete|green|merged|landed)(?=[ \t]*(?:[.,;)\n]|$))"
    r"|(?:is|are|was|were)[ \t]+(?:done|finished|fixed|green|complete|automated))\b)"
)

#: A later line or clause of the evidence that says the work goes on: "done\nworking on
#: Y now", "done\n- now investigating Y" (#611). Only where it opens a line or clause,
#: so "done — verified working on staging" still reads as done.
_GOES_ON = re.compile(
    # a bullet, a checkbox, a quote and emphasis may open the line: "- [ ] **Working on**"
    # one emphasis run per position: two in a row would backtrack quadratically
    r"(?im)(?:^|[;.])[ \t]*(?:[-*+\u2022>][ \t]+)?(?:\[[ xX]?\][ \t]+)?[*_`]*"
    r"(?:(?:now[ \t]+|i'?m[ \t]+|currently:?[ \t]+)[*_`]*)?"
    r"(?:working[ \t]+on|now[ \t]+on|moving[ \t]+(?:on[ \t]+)?to"
    r"|starting(?![ \t]+(?:from|with|at)\b)(?:[ \t]+on)?"
    r"|continuing(?:[ \t]+with)?|looking[ \t]+into|implementing|picking[ \t]+up"
    r"|investigating(?![ \t]+(?:it[ \t]+)?(?:showed|found|turned)\b)"
    rf"|focus+ing[ \t]+on|switching[ \t]+to|(?:on|back)[ \t]+to(?={_TO_A_REF})|{_THEN})\b"
    # "now debugging": any verb but those that say how the finished thing behaves
    rf"|(?:^|[;.,—])[ \t]*now[ \t]+(?!{_BEHAVES})[a-z]+ing\b"
    # after a comma or a dash only with what is worked on: "merged #12, working on #13",
    # never "deployed — working on staging"
    r"|[,—–][ \t]*(?:now[ \t]+)?(?:working[ \t]+on|moving[ \t]+(?:on[ \t]+)?to|starting"
    r"|continuing(?:[ \t]+with)?|looking[ \t]+into|investigating|implementing"
    r"|picking[ \t]+up|focus+ing[ \t]+on|switching[ \t]+to|on[ \t]+to|back[ \t]+to)"
    rf"(?={_TO_A_REF})"
    rf"|[,—–][ \t]*{_THEN}(?={_TO_A_REF})"
    # a clause that opens with what goes on: "all merged; deploying to staging" (#819)
    rf"|(?:^|[;.])[ \t]*(?:[-*+\u2022>][ \t]+)?[*_`]*{_AT_WORK}{_NOT_OVER}"
    # after a comma, a dash or a colon only with what it goes on with, or nothing: "merged,
    # rebasing #14", never "deployed — testing the parser was quick"
    rf"|(?:[,—–:]|[ \t]-)[ \t]*{_AT_WORK}(?=[ \t]*(?:[.;!)…]|$)|[ \t]+now\b|{_TO_A_REF})"
    rf"{_NOT_OVER}"
    # what it is that goes on: "#14 rebasing", "CI building", "lane B testing"
    rf"|(?:#\d+|\bci|\blane[ \t]+[\w-]+|\bprs?)[ \t]+(?:(?:is|are)[ \t]+)?{_AT_WORK}{_NOT_OVER}"
)

#: Where a pattern below names the person whose attention is asked: :func:`_words_for`
#: puts their name in.
_WHO = "<owner>"

#: Evidence after a status token that takes the status back. A wrong ``safe_to_close``
#: is the expensive error (the reaper acts on it), so this list is wide and errs towards
#: ``unclassified``: a negation; a wait; something open, running or still to come; a
#: remainder or a part ("phase 1 of 3", "mostly", "only"); a failure; work left for a
#: person. Each was found in a real ledger or by the adversarial review of this rule.
_UNSAID = (
    r"(?i)\b(?:not|never|cannot|can't|isn't|aren't|wasn't|won't|don't|doesn't|haven't"
    r"|hasn't|didn't|pending|blocked|blocking|waiting|awaiting|until|still|once|being"
    r"|un(?:merged|landed|committed|pushed|reviewed|tested|finished|resolved)|draft|dirty"
    r"|wip|checkpoint(?:ed)?|in (?:progress|review|flight)|to ?do|todo|left|remains?"
    r"|remaining|yet|but|except|(?:re-?)?open(?:ed)?|running|will|to be|after|partial(?:ly)?"
    r"|partly|mostly|(?<!\bread-)(?<!\bappend-)only"
    r"|only(?=[ \t]+(?:half|part|side|piece|lane|step|phase|version|mode)\b)|phase \d+|\d+ of \d+|\d+/\d+|next|needs?|needed|for now|later"
    r"|tbd|follow-?up|fail(?:s|ed|ing|ures?)?|red|abandon(?:ed)?|revert(?:ed)?|gave up"
    r"|manual|sign-?here|the (?:user|owner)|for (?:you|<owner>)"
    # work still in a hand: "I'm fixing it now", "#13 is mine", "held", "blocks the merge" (#356)
    r"|fixing|i'm|i'll|mine|held|blocks|tomorrow"
    # an exception after an all-clear, and a wait the all-clear used to hide (#656's
    # review): "no open PRs left, apart from #44", "no PRs open; #12 awaits review"
    r"|apart from|other than|aside|besides|excluding"
    r"|(?:bar|save)(?=[ \t]+(?:#|the|one|a|an|for)\b)"
    r"|awaits?|queued|in (?:the|a) queue|merge queue|auto-?merg(?:e|ing)|merging|on hold"
    r"|to come|rejected|decides?|approves?|must|follow up|going"
    # waits and leftovers after an answered all-clear (#662): "no PRs open; CI should go
    # green on the rerun", "#46 parked", "one stash kept", "Alice reviews #45". Each in
    # the form that waits: "kept the old API", "should be fine", "tests rerun green",
    # "the stuck worker bug is fixed" and "was under review" are finished, and read so.
    r"|should[ \t]+(?:go[ \t]+green|turn[ \t]+green|pass|land|merge|deploy"
    r"|be[ \t]+(?:merged|landed|green|deployed|reviewed))"
    r"|scheduled(?![ \t]+(?:jobs?|tasks?|runs?)[ \t]+(?:ran|passed|finished|completed))"
    r"|tonight(?!['\u2019]s)"
    r"|re-?run(?:s|ning)?(?!(?:[ \t]*:)?[ \t]+(?:green|clean|pass(?:es|ed)?|ok)\b)"
    r"|retry(?:ing)?(?![ \t]+pass(?:es|ed)?\b)|re-?triggered"
    r"|(?<!was )(?<!were )under review|reviewing|review requested"
    r"|to (?:review|merge|land|deploy)|stuck[ \t]+(?:on|in|at|behind)"
    r"|(?:is|are|got|gets)[ \t]+stuck"
    r"|(?:\d+|prs?|branch(?:es)?|ci|deploy\w*|build|job|run)[ \t]+stuck"
    r"|parked|deferred|shelved|postponed"
    r"|gets?[ \t]+merged[ \t]+on green|(?<!merged )(?<!landed )on green|when green|auto[ \t]merg(?:e|ing)"
    r"|(?<!\bto main )(?<!\bto master )without a pr|lives on(?![ \t]+(?:main|master)\b)|just (?:the|one)(?! commit)"
    r"|(?:stash(?:es)?|branch(?:es)?|worktrees?)[ \t]+(?:(?:was|were|is|are)[ \t]+)?kept"
    r"|kept[ \t]+(?:(?:a|one|the|my|its)[ \t]+)?(?:stash|branch|worktree)"
    r"|(?:reviews|merges|lands|deploys|holds)(?=[ \t]+(?:the[ \t]+)?(?:(?:pr|issue"
    r"|pull[ \t]+request)[ \t]+)?(?:[\w.-]+/[\w.-]+)?#\d|[ \t]+it\b"
    r"|[ \t]+(?:the[ \t]+)?(?:pr|pull[ \t]+request)\b)"
    # still under way, or in conflict (#819)
    r"|under[ \t-]?way|ongoing|(?<!finished )(?<!fixed )(?<!done )deploying"
    r"|(?:deploy|rebase|migration)[ \t]+started|almost|nearly(?![ \t]+\d)"
    r"|conflict(?:ed|ing)|(?:in|has|have|got|hits?)[ \t]+(?:(?:a|merge|new)[ \t]+){0,2}conflicts?"
    r"|conflicts?(?=[ \t]+(?:with|on|in|remain)\b|[ \t]*(?:[.;,:!)…\n]|$)))\b"
    rf"|\b{_SHARE}"
)

#: Evidence that asks a person something: "PR #3 merged. Should I delete the bucket?",
#: "merged; Thor to rotate the key", "report published, pick an option". A question the
#: evidence answers at once ("regressions? none.") asks nothing, and neither does one that
#: is over ("the owner's question answered", "one question settled").
_ASKS_A_PERSON = (
    r"(?i)[^.;!?\n]{0,60}\?!?(?=[\s)*_\"'\u201d\u2019]|$)"
    r"(?![\s)*_\"'\u201d\u2019]*(?:(?:none|no|nope|nothing|yes)[ \t]*(?:[.,;:)!\n\u2014\u2013]|$)|no new\b))"
    r"|(?<![\"'\u201c\u2018])\bplease\b|\bshall[ \t]+I\b|\bover to you\b|(?<!\bto )\b<owner>[ \t]*:"
    r"|\b(?:one|two|three|a|an|my|\d+)[ \t]+(?:(?:open|last|more)[ \t]+)?(?:questions?|decisions?|asks?)"
    r"(?=[ \t]*(?::(?![ \t]*(?:answered|settled|kept|none|done|resolved|closed)\b)|for\b|to\b|below\b|outstanding\b|$))"
    r"|\b(?:questions?|decisions?|asks?)[ \t]+(?:for|to)[ \t]+(?:<owner>|you)\b"
    r"|(?<!\bper )(?<!\bwith )(?<!\bas )(?<!\bafter )(?<!implemented )(?<!addressed )"
    r"(?<!followed )(?<!applied )(?<!\bon )(?<!\bgot )(?<!\bhad )(?<!recorded )"
    r"\byour[ \t]+(?:turn|yes|call|ok(?:ay)?|approval|decision|review|word|go-?ahead|answer|choice)\b"
    r"(?![ \t]+(?:is[ \t]+|was[ \t]+)?(?:addressed|recorded|applied|done|settled))"
    r"|\b(?:needs?|waiting|waits?|blocked|pending|hangs?|depends?)[ \t]+(?:on[ \t]+|for[ \t]+)?your\b"
    r"|\b(?:can|could|would|will)[ \t]+you\b|\bwhich[ \t]+(?:one[ \t]+)?(?:do|would|should)[ \t]+(?:you|I|we)\b"
    r"|(?<![\w-])(?:send|give|get)[ \t]+me\b"
    r"|\b(?:ready|up|out|waits?)[ \t]+for[ \t]+(?:(?:your|a|the)[ \t]+)?(?:review|approval)\b"
    r"|\b(?:<owner>|you)[ \t]+(?:to|has[ \t]+to|have[ \t]+to|should|can)[ \t]+"
    # "you can now pass --foo", "as you can see": what the change lets anyone do
    r"(?!date\b|(?:(?:now|also|still)[ \t]+)?(?:see|pass|use|set|run|call|read|find|view|try"
    r"|install|open|archive|close[ \t]+(?:this|the|it|me)\b(?![ \t]+(?:pr|issue)))\b)[a-z]+"
    # an order, as the word that opens a clause or a line of a list
    # ... though not the title of a change: "#14: choose the account at spawn time"
    r"|(?:^|[.;,!(\n\u2014\u2013]|(?<!\d):|[ \t]-|[ \t](?=\d{1,2}[.)][ \t]))"
    r"[ \t>*_\[\]-]{0,12}(?:\d{1,2}[.)][ \t]*)?"
    r"(?:just[ \t]+)?(?:pick|choose"
    r"|decide|confirm(?![ \t]+(?:dialog|button|box|step))|approve|rotate|merge[ \t]+it"
    r"|delete[ \t]+(?:the|that|it)|tell[ \t]+me|let[ \t]+me[ \t]+know|say[ \t]+(?:yes|which|if|so|the[ \t]+word))\b"
)

#: A conflict the evidence says is gone, or never was: "no conflicts with main", "resolved
#: the conflicts", "#14 conflicts resolved" (#819).
_CONFLICT_GONE = re.compile(
    r"(?i)\b(?:no|without|zero)[ \t]+(?:(?:merge|new|more)[ \t]+)?conflicts?\b"
    r"(?:[ \t]+(?:with|on|in)\b)?"
    r"|\b(?:resolved|fixed|solved|settled|handled)[ \t]+"
    r"(?:(?:the|a|an|all|its|both|merge|#?\d+|one|two|three|four|five)[ \t]+){0,3}"
    r"conflicts?\b(?:[ \t]+(?:with|on|in)\b)?"
    r"|\bconflicts?(?:[ \t]+(?:with|on|in)[ \t]+[\w./#-]+"
    r"(?:(?:,|[ \t]+and)[ \t]+(?=[\w-]*[./#])[\w./#-]+){0,4})?[ \t]+"
    r"(?:(?:is|are|was|were|now|all|already)[ \t]+){0,3}(?:resolved|fixed|solved|handled|gone)\b"
)

#: Work the evidence says is set aside (#781): a stash entry it names, a stash that holds
#: something, or commits on no branch; :data:`_STASH_GONE` is taken out first.
_SET_ASIDE = re.compile(
    r"(?i)\bstash@\{\d+\}"
    r"|\bin[ \t]+(?:a|the|my|its|one)[ \t]+stash\b"
    r"|\bstash(?:es)?[ \t]+(?:holds?|has|have|keeps?|contains?|carr(?:y|ies))\b"
    r"|\bcommit(?:s|ted)?\b[^.;\n]{0,200}\bon[ \t]+(?:a|the|its)[ \t]+detached[ \t]+head\b"
)

#: A stash the evidence says is gone or empty: "stash@{0} already dropped", "popped
#: stash@{0}", "nothing left in the stash", "the stash has no entries".
_STASH_GONE = re.compile(
    r"(?i)\b(?:dropped|popped|applied|cleared|removed|deleted)[ \t]+"
    r"(?:(?:the|my|its)[ \t]+)?stash@\{\d+\}"
    r"|\bstash(?:es|@\{\d+\})?[ \t(]+(?:(?:is|are|was|were|has|have|been|now|already|since)"
    r"[ \t]+){0,3}(?:dropped|popped|applied|cleared|removed|deleted|gone|empty|emptied)\b"
    r"|\bstash(?:es)?[ \t]+(?:holds?|has|have|keeps?|contains?)[ \t]+(?:no|nothing|none)\b"
    r"|\b(?:no|nothing|none)(?:[ \t]+(?:is|are|left|remains?|kept))?[ \t]+"
    r"(?:in[ \t]+(?:a|the|my|its)[ \t]+)?stash(?:es)?\b"
    r"(?:[ \t]+(?:holds?|has|have|keeps?|contains?)\b)?"
)

#: A "no" that is a clause of its own answers the token itself (#781): "done: actually
#: no", "done — well, no, wait". One after a colon inside the evidence answers what the
#: colon follows ("regressions: no"), and so does one after a question mark, one a dash
#: gives as the whole answer ("regressions — no."), and one that "no" goes on from ("no,
#: nothing pending").
_BARE_NO = re.compile(
    r"(?i)(?:\A[\s:,;.\u2014\u2013-]*|[.;!][ \t]*|(?<!\?)\n[ \t]*"
    r"|[\u2014\u2013][ \t]*(?=[^.;\n]{0,200},))"
    r"(?:(?:actually|well|hmm+|oh|sorry|wait|but|in fact|really|honestly)\b[ \t,]*){0,4}"
    r"(?:no|nope|nah)(?=[ \t]*(?:[.,;!\n\u2014\u2013]|$))"
    r"(?![ \t]*,[ \t]*(?:no|nothing|none)\b)"
)

#: "No" or "nothing" in front of a word answers it: "no open PRs", "nothing pending",
#: "nothing left". Removed before :data:`_UNSAID` reads the evidence. A bare ``not`` is
#: never removed: "not blocking this session" still names something.
_ANSWERED = re.compile(
    # the head stays on its line too: "PRs: none\nleft to do: rebase #46" is a wait
    r"(?i)\b(?:no|nothing|none|zero)[ \t]+"
    r"(?:(?:is|are|else|further)[ \t]+)?"
    r"(?:open|pending|left|remaining|blocking|blocked|waits?|waiting|failing|red|unmerged"
    r"|unlanded|uncommitted|unpushed|draft|wip|manual|follow-?ups?|needs?|todo"
    r"|under[ \t-]?way|ongoing|deploying|in conflict|conflict(?:ed|ing)"
    # the waits of #662 answered: "nothing stuck", "nothing scheduled", "no stash kept"
    r"|stuck|parked|deferred|shelved|postponed|scheduled|kept"
    r"|reopened(?![ \t]+(?:for|on|to)\b))\b"
    # the tails stay on the line: "nothing pending\nto merge: #46" is a wait (#662)
    r"(?:[ \t]+(?:for|on)[ \t]+(?:the (?:user|owner)|you))?"
    r"(?:[ \t]+to[ \t]+(?:review|merge|land|deploy|do)\b)?"
)

#: A failure the evidence hands to a filed issue is answered: "the night-time red is filed
#: as #1892", "the audio failure is tracked in acme/app#12". The failure word has to be
#: followed at once by a hand-off verb phrase (filed as/in/under, tracked in/as/by, owned by), the reference, and the end of the clause, so "red, will file an
#: issue" and "failing; see #12" still read as unfinished (#322). Removed, like
#: :data:`_ANSWERED`, before :data:`_UNSAID` reads the evidence.
_HAND_OFF_HEAD = (
    r"\b(?:fail(?:s|ed|ing|ures?)?|red)\s+(?:(?:is|are|was|were|has been|have been)\s+)?"
    r"(?:filed\s+(?:as|in|under)|tracked\s+(?:in|as|by)|owned\s+by)\s+"
)
_REFS = r"(?:[\w.-]+/[\w.-]+)?#\d+(?:\s*(?:,|and)\s*(?:[\w.-]+/[\w.-]+)?#\d+)*"
_HANDED_OFF = re.compile(
    rf"(?i){_HAND_OFF_HEAD}{_REFS}"
    # The clause has to end at the reference: "filed as #12 and blocks the merge" is not a
    # hand-off, and neither is "filed as #12, and blocks the merge" (#392): after a comma,
    # semicolon or dash only the end of the text or another hand-off may follow.
    rf"(?=\s*(?:[.)]|$)|\s*[,;\u2014]\s*(?:$|[\w\s]{{0,40}}?{_HAND_OFF_HEAD}))"
)

#: One item of a negated list: a word or two, never a word that brings a remainder back.
_ITEM = r"(?!(?:yet|still|until|only|but|except|though)\b)[\w'#/-]+"

#: What a finished session says it has none of: its own PRs, branches, worktrees,
#: changes, steps or asks. A closed list on purpose (#656's review): "no tokens left", "no
#: time remaining" and "PR No 12 open" are not answers, and an open-ended phrase let a
#: "no" reach across a clause ("no merge as CI pending").
_NOTHING_NOUN = (
    r"(?:(?:further|more)[ \t]+)?(?:open[ \t]+)?(?:prs?|pull[ \t]+requests?|branch(?:es)?|worktrees?|issues?"
    r"|changes?|commits?|stash(?:es)?|edits?|manual(?:[ \t-]+(?:steps?|tasks?))?"
    r"|follow-?ups?|actions?|asks?|questions?|blockers?|tasks?|steps?|work)"
    r"(?:[ \t]+(?:of[ \t]+)?mine)?"
)

#: A list of those nouns: "PRs/worktrees", "branch, worktree or open PR", "PRs and
#: branches". Joined on one line only, so a "no" on one bullet never reaches the next.
_NOTHING_LIST = (
    rf"{_NOTHING_NOUN}(?:(?:[ \t]*/[ \t]*|,[ \t]*|,?[ \t]+(?:or|and|nor)[ \t]+)"
    rf"{_NOTHING_NOUN})*"
)

#: A negator that is a word of its own: not the "no" of "yes/no", "go/no-go" or "no-op".
_NEGATOR = r"(?<![/\w-])(?:no|nothing|none|zero)(?![/-])"

#: Where the clause must end for the "no" to answer it: punctuation, a dash, the end of
#: the line, or an aside in brackets. "no PR open but CI running" goes on, and reads so.
_CLAUSE_ENDS = r"(?=[ \t]*(?:[.,;:)!—–…(]|[ \t]-[ \t]|$))"

#: "No" in front of a list of :data:`_NOTHING_NOUN` that ends its clause on a state
#: word answers the state: "no PRs open", "no open PRs/worktrees left", "no branch/
#: worktree/open PR left", "no follow-up needed" (#656), "nothing of mine uncommitted"
#: (#836).
_ANSWERED_ALONE = re.compile(
    rf"(?im){_NEGATOR}[ \t]+{_NOTHING_LIST}[ \t]+(?:(?:is|are)[ \t]+)?"
    r"(?:left(?:[ \t]+behind)?|remain(?:s|ing)?|open|outstanding|pending|unmerged"
    r"|unlanded|uncommitted|unpushed|needed|required|kept|parked|reopened|in conflict"
    rf"|conflicted|conflicting|under[ \t-]?way|ongoing){_CLAUSE_ENDS}"
    # "nothing of mine uncommitted" (#836); not "of mine kept", which says it was lost
    r"|(?<![/\w-])(?:nothing|none)[ \t]+of[ \t]+mine[ \t]+(?:(?:is|are)[ \t]+)?"
    r"(?:left(?:[ \t]+behind)?|open|outstanding|pending|unmerged|unlanded|uncommitted"
    rf"|unpushed){_CLAUSE_ENDS}"
    # one of these by itself, never one of a list ("no deploy, release pending"), and only
    # with a word that says none is owed: not "scheduled", not "pending approval"
    rf"|{_NEGATOR}[ \t]+(?:deploys?|releases?|builds?|migrations?)[ \t]+"
    rf"(?:(?:is|are)[ \t]+)?(?:pending|left|waiting|ongoing|under[ \t-]?way){_CLAUSE_ENDS}"
)

#: "Nothing owed to the owner", "no manual step for the user", "nothing needed from
#: you": a "no" that says nothing is owed a person answers the person (#656), when the
#: clause ends there. Only owing words: "no reply from the owner", "no PR merged waiting
#: on the owner" and "no merge for the owner to approve" are waits, and read as ones.
_ANSWERED_FOR = (
    rf"(?im){_NEGATOR}(?:[ \t]+{_NOTHING_LIST})?[ \t]+"
    r"(?:(?:owed|due|needed|required|left)[ \t]+(?:to|for|from|of)|for)[ \t]+"
    rf"(?:the[ \t]+(?:user|owner)|you|<owner>)(?!['’]s){_CLAUSE_ENDS}"
)

#: "No" in front of a *list* answers every item in it: "no branch, worktree or open PR of
#: mine left", "no branches, PRs or uncommitted changes". The list must be a list -- items
#: joined by commas and closed by ``or``/``and``/``nor``, or two items joined by ``or`` --
#: so "no PRs, CI running" answers only "PRs". The last item is at most five words and
#: ends at punctuation, at ``and``/``with``/``while``, or at a word that brings a
#: remainder back: "no tests yet, but PR open" answers only "tests".
_ANSWERED_LIST = re.compile(
    rf"(?i)\b(?:no|nothing|none)[ \t]+{_ITEM}(?:[ \t]+{_ITEM})?"
    rf"(?:(?:,[ \t]*{_ITEM}(?:[ \t]+{_ITEM})?)+,?[ \t]+(?:or|and|nor)|[ \t]+(?:or|nor))[ \t]+"
    rf"{_ITEM}(?:[ \t]+(?!(?:and|with|while)\b){_ITEM}){{0,4}}"
)


#: An "after" that tells what came first, not what is waited for (#836): something landed,
#: and what was over by then, at the end of the clause: "merged after their gates passed",
#: "made public after a privacy review". Never "done after the review" (what is done may be
#: all but that), "pushed after the review" (an open PR is pushed to), nor "merged after CI
#: passes".
_DONE_AFTER = (
    r"(?im)(?<![\w-])(?:merged|landed|released|published|deployed|shipped"
    r"|made[ \t]+public)[ \t]+(?P<after>after)[ \t]+"
    r"(?:(?:(?!(?:your|you|owner|user|<owner>|is|are|be|gets?|no|not|next|if|when)\b"
    r"|(?:owner|user|<owner>)['\u2019])[\w#/'\u2019-]+[ \t]+){1,4}?"
    r"(?:passed|landed|merged|finished|succeeded|(?:went|turned)[ \t]+green)"
    r"|(?:a|an|the|its|their)[ \t]+"
    r"(?:(?:privacy|security|code|independent|adversarial|second|third|last)[ \t]+)?"
    rf"(?:review|rebase|audit)){_CLAUSE_ENDS}"
)

#: What makes such an "after" a plan, wherever the evidence says it: "can be merged after a
#: review", "#12 is ready. Merged after the review", "merged after the review, if it goes
#: well"; or not the whole: "none merged after the review", "the rest merged after ...".
#: Wide on purpose: evidence it refuses wrongly costs one more try.
_PLANNED = re.compile(
    r"(?i)\b(?:be|being|gets?|getting|is|are|to|can|could|may|might|shall|should|would"
    r"|will|must|if|when|once|unless|ready|soon|plan\w*|want\w*|wish\w*|hope\w*"
    r"|expect\w*|none|neither|nor|half|some|rest|others?|first|part"
    r"|then|goal|target|aim|order|sequence|queue|propos\w*|suggest\w*|recommend\w*|idea"
    r"|like|prefers?|please|let|has|have|assuming|provided|whether|unclear|probably"
    r"|supposed|due|eventually|most|one|two|several|zero|0|nobody|hardly)\b"
    r"|\b(?:no|nothing)[ \t]+(?:[\w#/-]+[ \t]+){0,3}?(?:merged|landed|released|published"
    r"|deployed|shipped|made)\b"
    r"|n['\u2019]t\b|\[[ \t]*\]"
)


class _Words(NamedTuple):
    """The patterns of a state's evidence that name a person, for one person."""

    unsaid: re.Pattern
    asks_a_person: re.Pattern
    answered_for: re.Pattern
    done_after: re.Pattern


@lru_cache(maxsize=16)
def _words_for(owner: str) -> _Words:
    """:data:`_UNSAID` and the other three with ``owner``'s name in them.

    >>> bool(_words_for('alice').unsaid.search('merged, a look for Alice'))
    True
    >>> bool(_words_for('alice').unsaid.search('merged, a look for Bob'))
    False
    """
    who = re.escape(owner)
    return _Words(
        *(
            re.compile(pattern.replace(_WHO, who))
            for pattern in (_UNSAID, _ASKS_A_PERSON, _ANSWERED_FOR, _DONE_AFTER)
        )
    )


def _without_past_afters(said: str, *, owner: str = "") -> str:
    """``said`` with each "after" that is over (:data:`_DONE_AFTER`) taken out, unless
    something in it is planned; the words around it are read like any others.

    >>> _without_past_afters('#12 merged after its gate passed, CI green')
    '#12 merged  its gate passed, CI green'
    >>> _without_past_afters('#12 is ready. Merged after a review')
    '#12 is ready. Merged after a review'
    """
    if _PLANNED.search(said):
        return said
    done_after = _words_for(owner or DFLT_OWNER).done_after
    return done_after.sub(lambda hit: hit.group(0).replace(hit["after"], "", 1), said)


def _paragraph(text: str) -> str:
    """``text`` up to its first blank line.

    A field as `crowsnest ledger` writes it has no blank line inside it, so what follows
    one is prose that was never the field's.

    >>> _paragraph('done\\n- merged\\n\\nsummary: later notes')
    'done\\n- merged'
    """
    return re.split(r"(?:\A|\n)[ \t]*\n", text or "", maxsplit=1)[0]


def _stated_status(text: str, *, asks: bool = True, owner: str = "") -> re.Match | None:
    """The status token the ``state`` field opens with, unless its evidence takes it back.

    >>> _stated_status('done — PR #19 merged, CI green').group('token')
    'done'
    >>> _stated_status('safe_to_close').group('token')
    'safe_to_close'
    >>> bool(_stated_status('safe_to_close — PR #282 merged, no open PRs, nothing pending'))
    True
    >>> bool(_stated_status('done — not merged yet'))
    False
    >>> bool(_stated_status('done with phase 1, phase 2 next'))
    False
    >>> bool(_stated_status('done — merged, except the docs PR'))
    False
    >>> bool(_stated_status('done — PR #12 opened; CI running'))
    False

    The evidence may run onto the lines below, and every line of it is read:

    >>> bool(_stated_status('safe_to_close\\n- PR #279 merged (closes #259)'))
    True
    >>> bool(_stated_status('safe_to_close\\n- PR #279 merged\\n- #280 still open'))
    False
    >>> bool(_stated_status('done\\nworking on Y now'))
    False
    >>> bool(_stated_status('done\\n- now investigating Y'))
    False
    >>> bool(_stated_status('done — verified working on staging'))
    True

    A blank line ends it; a "no" in front of a list answers the whole list:

    >>> bool(_stated_status('safe_to_close\\n\\nsummary: Open questions were answered'))
    True
    >>> bool(_stated_status('safe_to_close — merged; no branch, worktree or open PR left'))
    True
    >>> bool(_stated_status('done — no PRs, CI running'))
    False
    >>> bool(_stated_status('done — no tests yet, but PR open'))
    False

    A failure handed to a filed issue is answered; one that is not still takes it back (#322):

    >>> bool(_stated_status('done — the night-time red is filed as #1892'))
    True
    >>> bool(_stated_status('done — the audio failure is tracked in acme/app#12'))
    True
    >>> bool(_stated_status('done — red, will file an issue'))
    False
    >>> bool(_stated_status('done — failing; see #12'))
    False
    >>> bool(_stated_status('done — failure is #1 priority'))
    False
    >>> bool(_stated_status('done — the red is #340 regression'))
    False
    >>> bool(_stated_status('done — failure is tracked in #12 and blocks the merge'))
    False
    >>> bool(_stated_status('done — failures tracked in #12'))
    True
    """
    found, obstacle = _state_and_obstacle(text, asks=asks, owner=owner)
    return None if obstacle else found


def _state_and_obstacle(
    text: str, *, asks: bool = True, owner: str = ""
) -> tuple[re.Match | None, str]:
    """``(token match, obstacle)``: the status token the field opens with, and the first
    word or phrase of its evidence that takes it back (``''`` when none does).

    >>> _state_and_obstacle('done — not merged yet')[1]
    'not'
    >>> _state_and_obstacle('done — the audio failure is tracked in #1892')[1]
    ''
    >>> _state_and_obstacle('done — red, will file an issue')[1]
    'red'
    >>> _state_and_obstacle('done — failing; see #12')[1]
    'failing'
    >>> _state_and_obstacle('done: no branch left; stash@{0} holds the fix')[1]
    'stash@{0}'
    >>> _state_and_obstacle('done: actually no')[1]
    'actually no'
    """
    found = _STATE_TOKEN.match(text or "")
    if not found:
        return None, ""
    return found, _obstacle(_paragraph(text[found.end() :]), asks=asks, owner=owner)


#: The longest evidence that is read. The rules cost the square of a list's length, and
#: no real ``state`` of 1,900 is past 2,500 characters.
_MOST_EVIDENCE = 8_000


def _obstacle(said: str, *, asks: bool = True, owner: str = "") -> str:
    """The first word or phrase of ``said``, a state's evidence, that takes back what the
    state says (``''`` when none does). ``asks=False``: an ask of a person is none.
    ``owner`` is that person's name (default :data:`DFLT_OWNER`) as ledgers write it, one
    that opens and ends with a letter or digit: "J.R." is not seen, "J.R" is.

    >>> _obstacle('PR #12 merged; #13 still open'), _obstacle('merged, no open PRs')
    ('still', '')

    Evidence too long to read bears nothing out:

    >>> _obstacle('merged. ' * 5_000)
    'too long to check'
    """
    if len(said) > _MOST_EVIDENCE:
        return "too long to check"
    words = _words_for(owner or DFLT_OWNER)
    evidence = _without_past_afters(said, owner=owner)
    for answered in (_ANSWERED_LIST, _ANSWERED_ALONE, words.answered_for, _ANSWERED):
        evidence = answered.sub(" ", evidence)
    evidence = _CONFLICT_GONE.sub(" ", _HANDED_OFF.sub(" ", evidence))
    hedged = (hit for hit in _ALL_CLEAR.finditer(said) if _is_hedged(said, hit))
    hit = (
        next(hedged, None)
        or words.unsaid.search(evidence)
        or _ONLY_PARTLY.search(evidence)
        or _SET_ASIDE.search(_STASH_GONE.sub(" ", said))
        or _BARE_NO.search(said)
        or (asks and _asks_a_person(said, words))
    )
    if hit:
        return hit.group(0).strip()
    going = _GOES_ON.search(evidence)
    return going.group(0).strip(" \t;.-*") if going else ""


def _asks_a_person(said: str, words: _Words) -> re.Match | None:
    orders = map(_AN_ORDER.match, _SENTENCE_END.split(said))
    return words.asks_a_person.search(said) or next(filter(None, orders), None)


def _borne_out(state: str, *, asks: bool = True, owner: str = "") -> re.Match | None:
    """The all-clear a ``state`` written as a sentence holds, unless the rest of the field
    takes it back: it needs the evidence a status word needs.

    >>> bool(_borne_out('all merged, nothing outstanding'))
    True
    >>> bool(_borne_out('in progress: lane A all merged; lane B still running'))
    False
    """
    found = _is_a_real_all_clear(state)
    if not found:
        return None
    rest = f"{state[: found.start()]}; {state[found.end() :]}"
    return None if _obstacle(rest, asks=asks, owner=owner) else found


#: Words that make a request a *decision* rather than an errand -- a choice between named
#: alternatives, or a question put to a person.
#: A choice only a person can make. Deliberately *without* a bare ``?``: a ledger is full
#: of URLs with query strings and rhetorical asides, and under the earliest-match rule
#: below a stray question mark beat every real signal after it. A question mark only
#: counts when it ends a clause.
_DECISION = re.compile(
    r"(?i)\b(decide|decision|which|whether|should (?:i|we)|or\s+(?:rebase|squash|not)"
    r"|prefer|choose|sign off|your call|up to you)\b|\?(?=\s|$)"
)

#: Words that make it an errand only a person can run.
#: An errand only a person can run. ``approve`` lives here rather than in ``_DECISION``
#: because the module's own taxonomy says so -- "approve a purchase" is the worked example
#: of an action -- and the verbs are spelled as verbs: bare ``run`` matched "the analysis
#: **run is** finished" and "has not **run in** a live notebook" on the real fleet, and
#: chipped two sessions "do" that had no errand in them at all.
_ACTION = re.compile(
    r"(?i)\b(attach|upload|paste|install|purchase|buy|pay|grant|rotate|approve"
    r"|credential|token|secret|api key|log ?in|authorise|authorize|permission"
    r"|click|download|reboot|restart|plug|screenshot|gif)\b"
    r"|\b(?:please |you (?:can|could|need to|have to) |can you )?run\s+(?:the |this |it\b|`)"
)


def _sentence_at(text: str, match: re.Match, *, limit: int | None = None) -> str:
    """The sentence a mid-paragraph statement sits in, so the reason reads as one.

    A heading opens a section; "blocked on Thor (priv#145)" opens nothing, and quoting
    from the match forward gives a reason beginning mid-clause. ``limit`` cuts it where
    the statement's block ends, so it never runs on into a list or a log below it.
    """
    start = max(
        text.rfind(".", 0, match.start()) + 1,
        text.rfind("\n", 0, match.start()) + 1,
    )
    end = _sentence_end(text, match)
    return text[start : end if limit is None else min(end, limit)].strip()


def _sentence_end(text: str, match: re.Match) -> int:
    """Where the sentence holding ``match`` ends: after its full stop, or at a blank line."""
    end = len(text)
    for stop in (text.find(". ", match.end()), text.find("\n\n", match.end())):
        if 0 <= stop < end:
            end = stop + 1
    return end


#: Which of :func:`_person_patterns` is the "for <person>" lead-in, the one form that
#: opens a section rather than a sentence.
_LEAD_IN = 0

#: Lines that open a markdown block of their own, and so end any block above them.
_OPENS_A_BLOCK = (
    re.compile(r"^[ \t]{0,3}#{1,6}(?:[ \t]|$)"),  # a heading
    re.compile(
        r"^[ \t]{0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$"
    ),  # rule
    re.compile(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+\S"),  # a list item
    re.compile(r"^[ \t]*\|"),  # a table row
    re.compile(r"^[ \t]{0,3}>"),  # a quote
)
_HEADING, _RULE, _LIST_ITEM, _TABLE_ROW, _QUOTE = _OPENS_A_BLOCK

#: Where a "for <person>" section ends: at a heading, whatever decorates it, read where
#: code is blanked so a ``# comment`` in a fence is not one; or at two blank lines outside
#: a fence, read where code is not, so a blanked fence is not two and the blank lines in
#: a fence end nothing. A rule or another lead-in ends it as well (:func:`_section_ask`).
_HEADING_RUN = re.compile(r"\n[\s>*#_-]*")
_SECTION_GAP_STOP = re.compile(r"\n\s*\n\s*\n")

#: A request right after "no" or "without" is the absence of one: "no manual-task needed",
#: "no longer blocked on Thor". One word may sit between; two ("no reply yet; blocked on
#: Thor") and it is a request again. A word starts with a letter: in "No - only Thor can
#: push tags" the dash is punctuation, the "No" answers a question, and the request stands.
_NO_SUCH = re.compile(r"(?i)\b(?:no|without)\s+(?:[^\W\d_][\w'-]*\s+)?$")

#: How a "for <person>" line opens a section rather than naming a person in passing: a
#: heading, a bold phrase still open where the person is named, or a colon soon after --
#: not the colon of a URL or a clock time. "- Opened pull/46 for Thor to review." is none
#: of them, and neither is "... for Thor to review https://..." or "... for Thor at 10:02":
#: log lines, not requests.
_HEADING_LEAD = re.compile(r"^[ \t>]*#")
_BOLD_LEAD = re.compile(r"^[ \t>]*(?:[-*+][ \t]+)?(\*\*|__)(?:(?!\1).)*$")
_COLON_LEAD = re.compile(r"[^\n:]{0,40}:(?!//|\d)")


def _is_a_lead_in(text: str, found: re.Match) -> bool:
    """Does the "for <person>" match ``found`` open a section?

    >>> p = _for_person('thor')
    >>> [_is_a_lead_in(t, p.search(t)) for t in (
    ...     '## For Thor', '**For Thor - do not reinstall.**', 'Outstanding for Thor: x',
    ...     '- Opened pull/46 for Thor to review.', '- **Opened** pull/46 for Thor')]
    [True, True, True, False, False]
    """
    start, _ = _line_bounds(text, found.end() - 1)
    head = text[start : found.end()]
    return bool(
        _HEADING_LEAD.match(head)
        or _BOLD_LEAD.match(head)
        or _COLON_LEAD.match(text, found.end())
    )


def _on_an_undated_heading(text: str, pos: int) -> bool:
    """Is ``pos`` on an undated heading line? A request named there names the section
    below it.

    A dated heading is a log entry: "### 2026-09-16 — still blocked on Thor" reports on
    the day, and the notes under it are not a request. (A "for <person>" lead-in on a
    dated heading is another matter -- that is the form the ``crowsnest-worker`` skill
    teaches for one, and :func:`_is_a_lead_in` reads it.)

    >>> text = '## Manual (only the user can do)'
    >>> _on_an_undated_heading(text, text.index('only'))
    True
    >>> dated = '### 2026-09-16 — still blocked on Thor'
    >>> _on_an_undated_heading(dated, dated.index('blocked'))
    False
    >>> _on_an_undated_heading('only you can', 0)
    False
    """
    start, end = _line_bounds(text, pos)
    return bool(_HEADING_LEAD.match(text[start:pos])) and not heading_date(
        text[start:end]
    )


class _Page(NamedTuple):
    """A ledger's free part, read two ways over one set of offsets.

    Patterns and block boundaries read ``shown``, where code is blanked, so nothing in a
    code block is taken for a request or a heading. An ask's text is cut from ``raw``, so
    a command it asks a person to run is part of it: :func:`without_code` keeps lengths.
    """

    raw: str
    shown: str
    lead_ins: frozenset[int]  # where each line opening a "for <person>" section starts
    fences: tuple[tuple[int, int], ...]  # where each fenced code block lies
    ends: dict[tuple[int, bool], int]  # what :func:`_block_end` found, by line


def _page_of(free, owner: str) -> _Page:
    """``free`` as a :class:`_Page`, its line endings made ``\\n`` first."""
    raw = str(free or "").replace("\r\n", "\n").replace("\r", "\n")
    shown = without_code(raw)
    lead_ins = frozenset(
        _line_bounds(shown, found.end() - 1)[0]
        for found in _for_person(owner).finditer(shown)
        if _is_a_lead_in(shown, found)
    )
    fences = tuple(m.span() for m in _FENCE.finditer(raw))
    return _Page(raw, shown, lead_ins, fences, {})


def _in_fence(page: _Page, pos: int) -> bool:
    return any(start <= pos < end for start, end in page.fences)


def _is_blank(page: _Page, start: int, end: int) -> bool:
    """Is the line ``[start, end)`` blank as written? A blank line in a fence is code."""
    return not page.raw[start:end].strip() and not _in_fence(page, start)


def _line_bounds(text: str, pos: int) -> tuple[int, int]:
    """Where the line holding ``pos`` starts and ends, its newline left out."""
    end = text.find("\n", pos)
    return text.rfind("\n", 0, pos) + 1, len(text) if end < 0 else end


def _opens_a_block(page: _Page, start: int, end: int) -> bool:
    line = page.shown[start:end]
    return start in page.lead_ins or any(p.match(line) for p in _OPENS_A_BLOCK)


def _block_end(page: _Page, pos: int) -> int:
    """Where the block holding ``pos`` ends: before a blank line or a line opening a block.

    When the line holding ``pos`` ends in ``:``, the list under it belongs to it: "Blocked
    on Thor for two things:" is followed by the two things. Only that line: a "Done so
    far:" further down opens a progress list, not part of the request.

    >>> text = 'Blocked on Thor. Approve pull/45.\\nand the tag\\n- Committed 7d30838.'
    >>> text[: _block_end(_page_of(text, 'thor'), 0)]
    'Blocked on Thor. Approve pull/45.\\nand the tag'
    >>> text = 'Blocked on Thor for two things:\\n- approve pull/45\\n- rotate it\\n\\nnotes'
    >>> text[: _block_end(_page_of(text, 'thor'), 0)]
    'Blocked on Thor for two things:\\n- approve pull/45\\n- rotate it'
    """
    shown = page.shown
    line_start, end = _line_bounds(shown, pos)
    listing = shown[:end].rstrip().endswith(":")
    # Every line of a block has the block's end, so each line is looked at once however
    # many statements stand in it.
    passed = []
    while (line_start, listing) not in page.ends:
        passed.append((line_start, listing))
        if end >= len(shown):
            break
        start, after = _line_bounds(shown, end + 1)
        line = shown[start:after]
        if _is_blank(page, start, after):
            break
        if not (listing and _LIST_ITEM.match(line)) and _opens_a_block(
            page, start, after
        ):
            break
        line_start, end = start, after
    else:
        end = page.ends[line_start, listing]
    page.ends.update(dict.fromkeys(passed, end))
    return end


def _statement_ask(page: _Page, opened: re.Match) -> tuple[int, int]:
    """A statement's ask: from its sentence to the end of its block.

    "Blocked on Thor. Please approve pull/45." asks in its second sentence, so the sentence
    alone is not the ask. The lines after it are not part of it once a blank line, a list
    item, a table row, a heading or a rule begins: that is where a log grows. A statement
    on a heading line -- "## Manual (only the user can do)" -- names the section below
    it, and its ask runs to that section's end (:func:`_section_ask`).
    """
    shown = page.shown
    start = max(shown.rfind(".", 0, opened.start()), shown.rfind("\n", 0, opened.start()))
    # The reason is the sentence cut at this same end (`_requests`), so the ask holds it.
    if _on_an_undated_heading(shown, opened.start()):
        return start + 1, _section_ask(page, opened)[1]
    return start + 1, _block_end(page, opened.start())


def _heading_stop(text: str, start: int) -> re.Match | None:
    """The line end before the first heading after ``start``, with the blank and quote
    lines above it. Each run of them is read once: a heading that is not in the run from
    its first line is not in what is left of it either.

    >>> _heading_stop('ask\\n>\\n\\n## Next\\n', 0).start()
    3
    >>> _heading_stop('ask\\n- a list\\n#12 is a number\\n', 0)
    """
    runs = _HEADING_RUN.finditer(text, start)
    return next((run for run in runs if re.search(r"#\s", run[0])), None)


def _section_ask(page: _Page, opened: re.Match) -> tuple[int, int]:
    """A "for <person>" section's ask: what its lead-in opens, up to the next heading, rule
    or lead-in, or two blank lines.

    A request section is often more than one block, and the ledgers this was measured on
    show it: an "**Open for Thor (2 items):**" lead-in over a numbered list, a "## For
    Thor" heading over bold numbered paragraphs with gaps between. Ending the ask at its
    first gap cut three of four of them short. The cost is that prose appended under a
    request section with no heading of its own becomes part of the ask. Sessions append
    under dated headings, and a heading ends the section.

    >>> text = '## For Thor\\n\\nTwo things:\\n\\n- attach the GIF\\n\\n---\\n\\nCommitted.'
    >>> page = _page_of(text, 'thor')
    >>> text[slice(*_section_ask(page, _for_person('thor').search(text)))]
    'Two things:\\n\\n- attach the GIF\\n'
    """
    shown = page.shown
    start = opened.end()
    end = len(shown)
    gaps = _SECTION_GAP_STOP.finditer(page.raw, start)
    for found in (
        _heading_stop(shown, start),
        next((gap for gap in gaps if not _in_fence(page, gap.start())), None),
    ):
        if found and found.start() < end:
            end = found.start()
    line_start = shown.find("\n", start) + 1
    while 0 < line_start < end:
        line_end = shown.find("\n", line_start)
        line_end = len(shown) if line_end < 0 else line_end
        if line_start in page.lead_ins or _RULE.match(shown[line_start:line_end]):
            end = line_start - 1
            break
        line_start = line_end + 1
    # The heading's own trailing punctuation and decoration is not the section:
    # `**Open for Thor:** attach the GIF` should read back as `attach the GIF`. Measured
    # on the text as written, so a fence opening the section is not stripped as blank.
    body = page.raw[start:end]
    return start + len(body) - len(body.lstrip(":*_)-— \t\r\n")), end


class _Request(NamedTuple):
    """One request for a person in a ledger's free part."""

    wanted: str  # the section or sentence a reason quotes
    at: int  # where its words begin, for when they were said
    span: tuple[int, int]  # its ask: the section, or the sentence to its block's end
    opens_a_section: bool  # a lead-in (`_is_a_lead_in`) or a heading naming a request
    plain: bool = True  # told whatever stands beside it: never behind one that is not


#: An issue reference: ``owner/repo#N``, an issue URL, or a bare ``#N``. Each starts at a
#: word character, so a run of dashes or dots is never tried as one (#616's cost probe).
_REF = (
    # a repository has a letter in its name: "step/1#1" is no reference (#696)
    r"(?:(?<![\w.-])\w[\w.-]*/(?=[\d._-]*[^\W\d_])[\w.-]+#\d+"
    r"|https?://github\.com/[\w.-]+/[\w.-]+/issues/\d+"
    r"|(?<![\w/&])#\d+)\b"
)
_ISSUE_REF = re.compile(_REF)
_REF_LIST = rf"{_REF}(?:\s*\([^()\n]{{0,40}}\))?(?:\s*(?:,\s*and|,|and|&)\s*{_REF}(?:\s*\([^()\n]{{0,40}}\))?)*"
#: What a filed ask may say of itself: at most six words, no comma, no clause.
_SHORT = r"[\w'`][\w'/.`-]*(?: [\w'`][\w'/.`-]*){0,5}"
_FILING = (
    r"(?:filed|opened|tracked|logged|raised)(?:\s+(?:as|in|under|at))?(?:\s+an?)?"
    r"(?:\s+manual[- ]task)?(?:\s+issues?)?"
)
_MARK = r"[\s>*_-]*(?:\d+[.)]\s*)?"
#: A short label before a colon ("For Thor: filed as o/r#1"): the lead-in a statement's
#: sentence starts with.
_LABEL = r"(?:[\w ]{1,30}:\s+)?"
_SEP = r"\s*(?::|\u2014|\u2013|-)\s*"
_TAIL = r"(?:\s*\([^()\n]{0,40}\))?\s*\.?\s*"
#: A unit that is a filing and nothing else (#616): "rotate the key: filed as
#: manual-task o/r#1", "o/r#1 manual-task: rotate the key", "filed as o/r#1 (the key)".
_FILED_UNIT = re.compile(
    rf"(?i){_MARK}{_LABEL}(?:{_SHORT}(?:{_SEP}|\s+))?{_FILING}:?\s*{_REF_LIST}{_TAIL}"
    rf"|{_MARK}{_REF_LIST}\s*\(?manual[- ]task\)?(?:{_SEP}|\s+){_SHORT}{_TAIL}"
)
#: Under a lead-in that says its items are filed: a reference with a short label.
_CARRIED_UNIT = re.compile(
    rf"(?i){_MARK}{_REF_LIST}(?:(?:{_SEP}|\s+){_SHORT})?{_TAIL}"
    rf"|{_MARK}{_SHORT}{_SEP}{_REF_LIST}{_TAIL}"
)
#: A carried item names its issue in full: a bare ``#1`` under a list heading is a step.
_FULL_REF = re.compile(
    r"(?<![\w.-])\w[\w.-]*/[\w.-]+#\d+\b|https?://github\.com/[\w.-]+/[\w.-]+/issues/\d+"
)
#: What a carrying lead-in must say it did, besides ``manual-task``.
_FILED_ACT = re.compile(r"(?i)\b(?:filed|opened|tracked|logged|raised)\b")
_FILED_WORD = re.compile(
    r"(?i)\b(?:filed|opened|manual[- ]task|tracked\s+(?:in|as|by)|logged\s+as|raised\s+as)\b"
)
#: The kind of issue that tracks an ask for a person: ``ol needs-me`` lists it. A bug
#: "tracked as o/r#5" is not one (#616's last review).
_MANUAL_TASK = re.compile(r"(?i)\bmanual[- ]tasks?\b")
#: A unit about a pull request, a review or a merge still asks for a reading, filed or not.
_NOT_FILED = re.compile(r"(?i)\bPRs?\b|pull request|/pull/\d|\breview|\bmerge")
#: A unit that asks something of its own, says it is not (yet) filed, or goes on to a
#: second thing, is never filed: a false ``safe_to_close`` closes live work.
_STILL_ASKS = re.compile(
    r"(?i)\?|\bplease\b|\byou|\b(?:decide|answer|confirm|choose|reply|respond)"
    r"|\b(?:blocked|waiting|until|needs?|must|should|cannot|can't|before|then|also)\b"
    r"|\b(?:not|never|yet|no|nothing|none|without|will|later|soon)\b|\bto be\b"
    r"|\bgoing to\b|n't\b|\(\s*(?:and|plus|or)\b|\btoo\b|\bas well\b"
)


#: Where one ask ends inside a line: a sentence or a clause after ``;``.
_UNIT_END = re.compile(r"(?<=[.;!?])\s+")
#: Where an ask's paragraph ends for :func:`_all_filed`: a blank line or a heading.
_PARAGRAPH_END = re.compile(r"\n[ \t]*\n|\n[ \t]*#")


#: A heading that only names a request section ("## For Thor", "## Needs you",
#: "## Open questions", "## Manual tasks"): it asks nothing itself.
_PLAIN_HEAD = re.compile(
    r"(?i)#+\s*(?:for\s+\w+|needs?\s+you|open\s+questions|asks?(?:\s+for\s+\w+)?"
    r"|manual[- ]tasks?)\s*:?\s*$"
)


#: The one shape of a lead-in that carries "filed" to the items under it (#616): a closed
#: phrase, never a heading that also asks ("## Wipe prod today (filed manual-task
#: issues)"). Read with its ``#``, ``*`` and ``_`` stripped.
_CARRYING_LEAD_IN = re.compile(
    r"(?i)(?:(?:all|both)\s+)?(?:(?:the\s+)?(?:asks?|items?|tasks?|questions?|requests?)"
    r"(?:\s+for\s+\w+)?,?\s+)?(?:(?:all|both)\s+)?(?:were\s+)?"
    r"(?:filed|opened|tracked)(?:\s+(?:as|in))?(?:\s+an?)?\s+manual[- ]tasks?"
    r"(?:\s+issues?)?\s*:?"
)


def _is_a_head(unit: str) -> bool:
    """A heading that only names a request section (:data:`_PLAIN_HEAD`), or a lead-in
    that is exactly :data:`_CARRYING_LEAD_IN` ("Asks for Thor, filed as manual-task
    issues:"), which carries "filed" to the items under it. Nothing else is a head: a
    heading or a bold line that asks ("## Wipe the prod bucket today", "**Sign the DPA
    today**") is an ask, and "Two things:" over filed items keeps the session (a cheap
    error). A closed phrase, because every rule that refused asking shapes one at a time
    let another through (#616's reviews).
    """
    text = unit.strip()
    if _ISSUE_REF.search(text):
        return False
    if text.startswith("#") and _PLAIN_HEAD.match(text):
        return True  # "## For Thor", "## Needs you": a request's own heading
    return bool(_CARRYING_LEAD_IN.fullmatch(text.strip("#*_ \t")))


def _all_filed(text: str) -> bool:
    """Every ask in ``text`` is handed to an issue the session filed (#616).

    An ask filed as a ``manual-task`` issue is tracked there (``ol needs-me`` lists it),
    so a session that filed all of its asks needs nothing more from its person. Read per
    unit (a line, or a sentence or ``;`` clause of one), and each unit must be a filing
    and nothing else (:data:`_FILED_UNIT`): at most six words of what it is, a filing
    word (``filed``, ``opened``, ``tracked``; ``manual-task`` right after the issue) and
    the issues, saying ``manual-task`` (a bug "tracked as o/r#5" is not in ``ol
    needs-me``), or, under a lead-in that says its items are filed as ``manual-task``
    issues, an issue with a short label (:data:`_CARRIED_UNIT`). A unit with a comma clause, a question mark, an ask
    word, a negation ("not", "yet", "nothing", "to be") or a pull request is never filed,
    and neither is a section with one such unit: a false ``safe_to_close`` closes live
    work, a false ``needs_you`` costs a glance. The issue's state is not read (``triage``
    never fetches).

    >>> _all_filed("- rotate the key: filed as manual-task o/r#191")
    True
    >>> _all_filed("Asks filed as manual-task issues:\\n- o/r#1 rotate\\n- o/r#2 pay")
    True
    >>> _all_filed("- rotate the key: filed as o/r#191\\n- approve the deploy")
    False
    >>> _all_filed("I filed o/r#5 for the key. Also approve the deploy.")
    False
    >>> _all_filed("filed PR #12 for you to review")
    False
    >>> _all_filed("filed o/r#5 as a bug, please decide the rollout")
    False
    >>> _all_filed("step #2 is filed: rotate the key")
    False
    >>> _all_filed("## For Thor")
    False
    """
    carried = found = False
    for line in text.splitlines():
        if not line.strip():
            carried = False  # a lead-in carries to its own paragraph only
            continue
        for unit in _UNIT_END.split(line):
            if not unit.strip():
                continue
            if _is_a_head(unit):
                # a lead-in carries only when it says its items were filed as
                # manual-task issues: "## Manual tasks" over "- #1 wipe prod" is a list
                carried = bool(_MANUAL_TASK.search(unit) and _FILED_ACT.search(unit))
                continue
            if _NOT_FILED.search(unit) or _STILL_ASKS.search(unit):
                return False
            if (_MANUAL_TASK.search(unit) and _FILED_UNIT.fullmatch(unit)) or (
                carried
                and _FULL_REF.search(unit)
                and (_FILED_UNIT.fullmatch(unit) or _CARRIED_UNIT.fullmatch(unit))
            ):
                found = True
                continue
            return False
    return found


#: What a clause beside an all-clear reports, when it asks nothing: "#12 merged".
_REPORTS = re.compile(
    r"(?i)\b(?:merged|landed|closed|done|released|deployed|published|shipped|pushed|fixed"
    r"|pass(?:es|ed)?|filed|answered|settled|green|live|clean|complete|removed|updated"
    r"|written|archived)\b"
)
#: What such a clause may not hold, besides :data:`_STILL_ASKS`: a condition, a remainder.
_NOT_JUST_A_REPORT = re.compile(
    r"(?i)\b(?:if|when|once|unless|only|but|except|remain(?:s|ing)?|left|open|waits?"
    r"|review|to)\b"
)
#: An order, as what opens a clause or follows its label: "merge #12 (green)", "check the
#: page", "go live". The words after it tell it from a report: "merge conflicts fixed".
_AN_ORDER = re.compile(
    r"(?i)(?:^|[:(\u2014\u2013]|[ \t]-)[\s>*_\[\]()-]{0,12}(?:\d{1,2}[.)][ \t]*)?[*_]{0,2}"
    r"(?:(?:now|then|next|also|just|so|and)[ \t]+){0,2}"
    r"(?:(?:merge|check|test|look|read|delete|remove|publish|release|deploy|close|open|send"
    r"|set|add|move|restore|revoke|review|sign|start|stop|use|write|watch|try|run|update"
    r"|verify|tell|mark|rotate|approve|confirm|ask|give|make|press|click|turn|switch|answer"
    r"|install|enable|disable|accept|reject|renew|pay|call)"
    r"[ \t]+[*_]{0,2}(?:(?:the|a|an|this|that|these|those|it|them|both|all|my|your|on|at|in"
    r"|out|up|with|me)\b|[#`\d]|https?://|[\w.-]+/[\w.-]+|(?:PR|pull)\b)"
    r"|(?:tell|ask)[ \t]+\w+[ \t]+(?:that|to|if|whether|about|for)\b"
    r"|go[ \t]+(?:live|ahead|on|to)\b)"
)
#: Where the next sentence or list item of a ``state`` starts, which may be an order.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|[;\n]")
#: Reports whose words look like a request's: "no action needed", "0 failed", "write-back:
#: none", "this session can be archived".
_NEEDS_NOTHING = re.compile(
    r"(?i)[\s>*_-]{0,8}(?:(?:no|0|zero)[ \t]+(?:[\w-]+[ \t]+){0,3}(?:needed|open|left|required"
    r"|pending|failed|failures?|errors?|PRs|branches)|[\w -]{1,24}:[ \t]*(?:none|0)"
    r"|nothing[ \t]+(?:more[ \t]+|else[ \t]+)?to[ \t]+do|(?:it[ \t]+is[ \t]+)?safe[ \t]+to[ \t]+close"
    r"|(?:both[ \t]+|the[ \t]+)?reviews?[ \t]+(?:passed|done|landed|clean)"
    r"|(?:this|the) session (?:can|may) be (?:archived|closed))[\s.!*_]*"
)
#: Where something went, which is no "to" of a request: "deployed to production".
_WENT_TO = re.compile(
    r"(?i)\b(merged|landed|released|deployed|published|shipped|pushed)[ \t]+to\b"
)
#: How many all-clears inside one another are read; past it the text counts as an ask.
_MOST_NESTED = 8
#: How long a text of reports is read; a longer one counts as an ask, unread.
_MOST_REPORTS = 4_000
#: An aside that wants no answer: "unless you object", "once CI was green".
_WANTS_NO_ANSWER = re.compile(
    r"(?i)\s*(?:unless you object|(?:once|when|after)\s+[\w ]{1,40}\s(?:was|were|had)"
    r"\s[\w ]{1,40})[\s.!]*"
)
_CLAUSE_END = re.compile(r"(?<=[.!?])\s+|[;,\n]")
#: A heading that names a request section and asks nothing itself.
_SECTION_NAME = re.compile(
    r"(?i)\s*#+\s*(?:(?:for|needs?)\s+(?:the\s+)?\w+|open\s+questions|asks?"
    r"|manual[- ]tasks?)\s*:?\s*"
)
#: The label a line may open with: "Lane A:", "- **State**:".
_LINE_LABEL = re.compile(r"(?:\w[\w .-]{0,30})?[\s*_]{0,4}:?")
#: What stands around a label and says nothing, taken off first: one run for each end, not
#: three next to each other in :data:`_LINE_LABEL`, which a long blank would go through in
#: every way there is.
_AROUND_A_LABEL = " \t\r\n>*_.!-"


def _is_a_report(clause: str) -> bool:
    """Does one clause say what is done, or nothing, and ask for nothing?

    >>> _is_a_report('#12 landed'), _is_a_report('merge #12'), _is_a_report('a bigger disk')
    (True, False, False)
    """
    if _SECTION_NAME.fullmatch(clause) or _WANTS_NO_ANSWER.fullmatch(clause):
        return True
    bare = clause.strip(_AROUND_A_LABEL)
    if not bare or _NEEDS_NOTHING.fullmatch(clause):
        return True
    if _AN_ORDER.search(clause):
        return False
    if ":" in bare and _LINE_LABEL.fullmatch(bare):
        return True
    clause = _WENT_TO.sub(r"\1", clause)
    asks = any(found.search(clause) for found in (_STILL_ASKS, _DECISION, _ACTION))
    if asks or _NOT_JUST_A_REPORT.search(clause):
        return _opens_with_nothing(clause) or bool(_NOTHING_REALLY.match(clause))
    return bool(_REPORTS.search(clause))


def _only_reports(text: str) -> bool:
    """Does a request's ``text`` hold an all-clear, and nothing beside it that may ask?

    A session often says what is done before it asks, so the all-clear answers the
    request only when each other clause is a report (:data:`_REPORTS`), another
    all-clear, a "nothing", or a line's label. Any other clause asks: a stale request
    costs a glance, a lost one is never seen.

    >>> _only_reports('All merged. #12 landed, CI green.')
    True
    >>> _only_reports('Lane A: all merged.\\n1. Rotate the staging key')
    False
    >>> _only_reports('Nothing blocking. When you have a minute, pick a name.')
    False
    >>> _only_reports('rotate the staging key')
    False
    >>> _only_reports('All merged. Merge #12 (green).')
    False
    """

    if len(text) > _MOST_REPORTS:
        return False
    left = [text]
    for _ in range(_MOST_NESTED):
        within = []
        for one in left:
            # not `hedges`: whether a text is an ask is stored, and does not move
            found = _is_a_real_all_clear(one, hedges=False)
            if not found:
                return False
            rest = f"{one[: found.start()]}\n{one[found.end() :]}"
            within += [c for c in _CLAUSE_END.split(rest) if not _is_a_report(c)]
        if not within:
            return True
        left = within
    return False


def _ask_reach(free: str, span: tuple[int, int]) -> int:
    """The end of an ask's span, or of the paragraph it starts in (to a blank line or a
    heading, list items included: :func:`_block_end` stops at them) when that runs
    further: a list under a filed statement ("Filed as manual-task: o/r#1" over "- also approve X")
    is read with it, though only the statement formed a request."""
    found = _PARAGRAPH_END.search(free, span[0])
    return max(span[1], found.start() if found else len(free))


def _requests(page: _Page, owner: str) -> list[_Request]:
    """Every request for a person in the free part: lead-ins first, then statements, each
    in file order -- the order the reason is chosen by.

    Needing a person is read from the WHOLE file: a request written on Monday and never
    withdrawn is still open on Wednesday, and a stale one costs a glance.

    One that is told only for what stands beside an all-clear, a "nothing" or a word about
    the code comes after every plain one (``_Request.plain``): the first is what the
    reason quotes, and a guess never takes that place from an ask.
    """
    free = page.shown
    found = []
    known: dict[tuple[int, int], bool] = {}
    judged: dict[tuple[str, bool], int] = {}

    def asks_something(wanted: str, span: tuple[int, int]) -> int:
        """0 when it asks nothing, 2 when it does whatever stands beside it, else 1."""
        # code beside an all-clear is a command to run: blanked here, it asks no less
        code = any(start < span[1] and span[0] < end for start, end in page.fences)
        # once per text: every statement of a long line quotes the whole line (#696)
        if (wanted, code) not in judged:
            nothing = _says_nothing_first(wanted)
            if not _substantive(wanted) or (nothing and _opens_with_nothing(wanted)):
                asks = 0
            elif not nothing and not _is_a_real_all_clear(wanted, hedges=False):
                asks = 2
            else:
                asks = int(code or not _only_reports(wanted))
            judged[wanted, code] = asks
        return judged[wanted, code]

    blocks: dict[int, str] = {}

    def below_an_all_clear(wanted: str, span: tuple[int, int]) -> str:
        """The rest of the paragraph a statement stands in, list items included, when the
        statement's own sentence is an all-clear and the rest asks; read once for each
        paragraph, from its first statement on."""
        end = _ask_reach(free, span)
        if end not in blocks:
            whole = free[span[0] : end].strip()
            seen = whole != wanted and _is_a_real_all_clear(wanted, hedges=False)
            blocks[end] = whole if seen and asks_something(whole, span) else ""
        return blocks[end]

    def filed_from(span: tuple[int, int]) -> bool:
        # read from the start of the paragraph the ask opens in, once per paragraph:
        # every statement of a long one would read it again (#616's cost probe), and
        # more text only keeps more
        start = 0
        for gap in _PARAGRAPH_END.finditer(free, 0, span[0]):
            # a heading starts its paragraph; a blank line ends the one before
            start = gap.end() - 1 if free[gap.end() - 1] == "#" else gap.end()
        key = (start, _ask_reach(free, span))
        if key not in known:
            known[key] = _all_filed(free[key[0] : key[1]])
        return known[key]

    for form, pattern in enumerate(_person_patterns(owner)):
        for opened in pattern.finditer(free):
            if form == _AS_A_HEADING and not _on_an_undated_heading(free, opened.start()):
                continue
            before = _just_before(free, opened.start())
            if _NOT_SAID.search(before) or _NO_SUCH.search(before):
                continue  # "so no manual-task issue" is the absence of one
            plain = form not in _NOT_PLAIN and not _NOT_REALLY.search(before)
            # a lead-in's words before "for <person>" say nothing of how it asks
            polite = form != _LEAD_IN and "your" in opened.group(0).lower()
            plain = plain and not polite
            line_start = free.rfind("\n", 0, opened.start()) + 1
            if free[line_start : opened.start()].lstrip().startswith("|"):
                continue  # a table row names a person as data, it asks nothing
            # A lead-in opens a section: its ask, which the reason quotes from the start.
            # A statement mid-paragraph opens a sentence, which the reason quotes, and
            # its ask runs on to the end of the block.
            if form == _LEAD_IN:
                span = _section_ask(page, opened)
                wanted = free[span[0] : span[1]]
            else:
                span = _statement_ask(page, opened)
                wanted = _sentence_at(free, opened, limit=span[1])
            # A section headed "For Thor" whose content is itself an all-clear is a
            # session reporting that it needs nothing, in the place it would have said
            # what it needed. Reading that as a request is the same error as reading
            # silence as completion, pointing the other way.
            if form == _AS_A_HEADING:
                # the heading says what the list is; the list says whether there is one
                below = free[_line_bounds(free, opened.start())[1] : span[1]].strip()
                if not below or not (asked := asks_something(below, span)):
                    continue
                plain = plain and asked == 2
            asked = asks_something(wanted, span)
            if not asked and (whole := below_an_all_clear(wanted, span)):
                wanted, asked = whole, 1
                span = span[0], _ask_reach(free, span)
            if asked and not filed_from(span):
                # `end`, not `start`: a heading pattern may begin on the blank lines
                # above its own line, which belong to the section before.
                opens = (
                    _is_a_lead_in(free, opened)
                    if form == _LEAD_IN
                    else _on_an_undated_heading(free, opened.start())
                )
                plain = plain and asked == 2
                found.append(_Request(wanted, opened.end(), span, opens, plain))
    return sorted(found, key=lambda request: not request.plain)


def _asks(page: _Page, requests: Sequence[_Request], ledger: Mapping) -> tuple[Ask, ...]:
    """What the session asks: the request its reason quotes, then every other "for
    <person>" section in file order, each once.

    A statement -- "blocked on Thor", "manual-task", "only you can" -- is an ask only when
    it is the request the reason quotes. Sessions *mention* requests in statements: they
    restate them, quote a brief, say no manual-task was needed, and every one of those in
    a growing file would make the item change (K2 in discussion #51). A "for <person>"
    section is how a session *makes* a request, which is what a second ask is -- when a
    heading, a bold phrase or a colon opens it (:func:`_is_a_lead_in`), or a heading names
    the request ("## Manual (only the user can do)"). "- Opened pull/46 for Thor to
    review." under a dated log heading mentions a person; it opens nothing.
    """
    chosen = [requests[0], *(r for r in requests[1:] if r.opens_a_section)]
    found: dict[str, Ask] = {}
    for request in chosen:
        start, end = request.span
        text = page.raw[start:end].strip() or request.wanted.strip()
        said_at, basis = _said_in(ledger, page.shown, request.at)
        found.setdefault(" ".join(text.split()).casefold(), Ask(text, said_at, basis))
    return tuple(found.values())


def asks_in(text: str, *, owner: str = "") -> list[str]:
    """What free ``text`` -- a turn's final message, say -- asks of a person, each whole.

    Read exactly as a ledger's free part is (:func:`from_ledger`): the first request, then
    every other one that opens a "for <person>" section; a statement that only mentions a
    person ("blocked on the user" restating it, "no manual-task needed") is not a second
    ask. ``owner`` defaults to :data:`DFLT_OWNER`. This reads text; it changes nothing
    about where a ledger's asks are bounded, so no stored revision moves (#141).

    >>> asks_in('Merged.\\n\\n**For the user:** pick a name.')
    ['pick a name.']
    >>> asks_in('Merged. Nothing is pending.')
    []
    """
    owner = owner or DFLT_OWNER
    page = _page_of(text, owner)
    requests = _requests(page, owner)
    if not requests:
        return []
    return [ask.text for ask in _asks(page, requests, {})]


def ledger_asks(ledger: Mapping, *, owner: str = "") -> str:
    """What a ledger, read whole, still asks of its person, as one line; ``''`` when it
    asks nothing. What ``crowsnest archivable`` answers as ``asks``, and what then keeps
    the session from being closed.

    >>> ledger_asks({'fields': {'state': 'done', 'open_questions': 'squash or rebase?'}})
    'squash or rebase?'
    >>> ledger_asks({'fields': {'state': 'done', 'open_questions': 'none'}})
    ''
    """
    verdict = from_ledger({}, ledger, owner=owner)
    asks = verdict is not None and verdict.group == "needs_you"
    return verdict.reason if asks else ""


def _why(text: str) -> str:
    """Which kind of needing this is: whichever the session asked for **first**.

    Earliest match rather than a fixed precedence, because a section that opens *"attach
    the two GIFs to #604"* and mentions a question three paragraphs later is an errand
    with a question in it, not a decision -- and calling it a decision sends a person
    looking for a choice that is not there.

    >>> _why('squash or rebase for the release?')
    'decision'
    >>> _why('attach the GIF to the issue')
    'action'
    >>> _why('attach the GIF to #604. Separately, which base branch?')
    'action'
    >>> _why('have a look when you can')
    'question'
    """
    found = [
        (m.start(), kind)
        for kind, m in (
            ("decision", _DECISION.search(text)),
            ("action", _ACTION.search(text)),
        )
        if m
    ]
    return min(found)[1] if found else "question"


# --------------------------------------------------------------------------------------
# The readers


def from_assistant(row: Mapping, ledger: Mapping) -> Verdict | None:
    """An embedded assistant's session (the roster row's ``assistant`` field) is in its own
    group, whatever its status says: it waits on its application, not on the owner.

    >>> from_assistant({'assistant': {'host': 'speakingtube', 'profile': 'desk'}}, {}).group
    'assistant'
    >>> from_assistant({'status': 'waiting'}, {}) is None
    True
    """
    marker = row.get("assistant")
    if not isinstance(marker, Mapping):
        return None
    who = " ".join(x for x in (marker.get("host"), marker.get("profile")) if x)
    return Verdict(
        "assistant",
        reason=f"embedded assistant{': ' + who if who else ''}",
        source="assistant",
    )


def from_registry(row: Mapping, ledger: Mapping) -> Verdict | None:
    """What the registry says *right now*, which outranks anything written earlier.

    A session whose status is ``waiting`` is holding for its human at this moment,
    whatever its ledger last said -- the registry is live and the ledger is a memory. When
    the transcript caught the question it asked, that question is the reason, verbatim.

    Everything else running is ``working``: busy is busy. Idle says nothing here, and is
    left to the ledger.

    The time is :func:`crowsnest.said.of_activity`'s. For a waiting session that is when
    it began waiting. For a busy one it is the transcript's latest event while a call is
    in flight.
    """
    status = str(row.get("status") or "")
    said_at, basis = of_activity(row)
    if status == "waiting":
        act = row.get("activity") or {}
        asked = str(act.get("pending_question") or "") if isinstance(act, Mapping) else ""
        said = asked or str(row.get("waiting_for") or "")
        reason = said or "waiting for input"
        return Verdict(
            "needs_you",
            _why(reason) if asked else "question",
            _one_line(reason),
            "registry",
            said_at,
            basis,
            asks=(Ask(said, said_at, basis),) if said else (),
        )
    if status in ("busy", "shell"):
        act = row.get("activity") or {}
        running = (
            "; ".join(act.get("in_flight") or ()) if isinstance(act, Mapping) else ""
        )
        return Verdict(
            "working",
            reason=_one_line(running),
            source="registry",
            said_at=said_at,
            said_at_basis=basis,
        )
    return None


#: A ``state:`` line written into the free part, with the lines of its paragraph.
_STATE_LINE = re.compile(r"(?mi)^[ \t]*state:[ \t]*((?:.+)(?:\n(?![ \t]*\n).+)*)")


def _addressed_to(text: str, owner: str) -> list[str]:
    """The paragraphs of ``text`` that open with the person's name and a colon, and say
    something: what a session wrote to them under a "none" (#696).

    >>> _addressed_to('Brief: x\\n\\nThor: wipe prod today\\n\\nThor: none', 'thor')
    ['Thor: wipe prod today']
    """
    label = re.compile(rf"(?i)[ \t]*@?{re.escape(owner)}:[ \t]*(?=\S)")
    found = []
    for part in re.split(r"\n[ \t]*\n", text):
        opened = label.match(part)
        said = part[opened.end() :] if opened else ""
        if _substantive(said) and not _says_nothing_first(said):
            found.append(part.strip())
    return found


#: Labels under which a session tells what it did, or where something is. Labels are free
#: words, so a line under any other is taken as an ask, and one under these still asks when
#: it says so (:data:`_ASKS_ANYWHERE`): a false ask costs a glance, and a missed one lets a
#: session be closed over its question.
_TELLING_LABELS = re.compile(
    r"brief|lane|scope|context|dispatched by|project folder|folder|"
    r"working folder|scratch|docs|file|files|url|links|repo|plan|log|"
    r"ledger|handoff|branch|branches|branch at start|worktree|worktrees|"
    r"commit|commits|pr|prs|backlog|session|sessions|started|ended|resume|"
    r"to resume|resume from|resume prompt|how to resume|closed|partial|"
    r"noissue|skipped|not started|needs-deploy|needs-pull|side-effects|"
    r"write-back|recap|done|landed|merged|shipped|released|deployed|"
    r"published|fixed|filed|approved|answered|asked|last asked|"
    r"original ask|decided|decided by|decision taken|decisions taken|"
    r"reviewed by|changed|updated|tests|ci|gate|checks|checked|verified|"
    r"baseline|cost|version|result|results|last result|root cause|report|"
    r"summary|note|notes|state|status"
)
#: What makes a line under a label that tells an ask all the same.
_ASKS_ANYWHERE = re.compile(
    r"(?i)\?(?=\s|$)|\bplease\b|\byou(?:rs?)?\b|\b(?:needs?|must|awaits?|awaiting)\b"
    r"|\b(?:waits?|waiting|blocked)[ \t]+(?:on|for)\b(?![ \t]+\S*#\d)"  # an issue's turn
)
#: A line that opens with a label, in a list, a quote, a heading or bold too: the label, and
#: the rest.
_LABELLED = re.compile(
    r"[ \t>*_+#\u2022\u2192-]{0,12}(?:\[ ?\][ \t]*)?(?:\(?(?:\d{1,2}|[a-z])[.)][ \t]*)?[*_`]{0,2}"
    r"(?P<label>[^\W\d_][\w .'\u2019/&-]{0,60})(?:\([^()\n]{0,60}\))?[*_`]{0,2}"
    r":[*_]{0,2}(?P<said>(?=[^\W\d_]|\s).*|)"
)
#: A clause that says the matter is over, and nothing else: "already merged", "fixed in
#: #12". A report's word may be part of an ask too ("sign: the merged contract", "blocker:
#: solved with a bigger disk").
_IT_IS_OVER = re.compile(
    r"(?i)\s*(?:(?:all|both|already|now)[ \t]+){0,2}"
    r"(?:merged|landed|closed|done|released|deployed|published|shipped|pushed|fixed"
    r"|answered|settled|resolved|solved|cleared|granted|given|gone)"
    r"(?:[ \t]+(?:in|by|with|as)[ \t]+(?:[\w./-]*#\d+|https?://\S{1,300}|v?\d+\.\d\S{0,40}))?[\s.!]*"
)


def _asked_under_a_label(text: str) -> list[str]:
    """What the lines of ``text`` that open with a label ask, each with the lines below it
    up to the next label or a blank line, code as "(code)". Under a label that tells
    (:data:`_TELLING_LABELS`), only what has a word that asks, or an order on a line of its
    own; under any other, all but a "none", an ask filed as a ``manual-task`` issue, and a
    report that the matter is over.

    >>> _asked_under_a_label('Brief: x\\n\\ndecision: squash or rebase the branch')
    ['decision: squash or rebase the branch']
    >>> _asked_under_a_label('blocker: none left\\n\\nblocker: fixed in #12\\n\\nstatus: green')
    []
    >>> _asked_under_a_label('status: the deploy needs a card')
    ['status: the deploy needs a card']
    """

    def asks(label: str, said: str) -> bool:
        if not _substantive(said) or _ONLY_NONE.fullmatch(said) or _all_filed(said):
            return False
        if _TELLING_LABELS.fullmatch(label):
            below = said.split("\n")[1:]
            return bool(_ASKS_ANYWHERE.search(said) or any(map(_AN_ORDER.match, below)))
        if len(said) > _MOST_REPORTS:
            return True
        first, *rest = _CLAUSE_END.split(said)
        over = _opens_with_nothing(said) or _IT_IS_OVER.fullmatch(first)
        return not over or not all(map(_is_a_report, rest))

    found = []
    for part in re.split(r"\n[ \t]*\n", _FENCE.sub("(code)", text)):
        opened: list[tuple[str, list[str], list[str]]] = []
        for line in part.splitlines():
            if label := _LABELLED.fullmatch(line):
                name = " ".join(label["label"].lower().split())
                opened.append((name, [line.strip()], [label["said"].strip()]))
            elif opened:
                opened[-1][1].append(line.strip())
                opened[-1][2].append(line)
        for name, lines, said in opened:
            if asks(name, "\n".join(said).strip()):
                found.append("\n".join(lines).strip())
    return found


def _asked_below_a_nothing(questions: str) -> list[str]:
    """What ``open questions`` asks under a label (:func:`_asked_under_a_label`) in the
    paragraphs below a first one that asks nothing, or whose asks are filed."""
    parts = [p for p in re.split(r"\n[ \t]*\n", questions) if p.strip()]
    first, *rest = parts or [""]
    if _substantive(first) and not _says_nothing_first(first) and not _all_filed(first):
        return []
    labelled = (p for p in rest if _LABEL_LINE.match(p.lstrip("\n")))
    return _asked_under_a_label("\n\n".join(labelled))


def _asked_after_a_nothing(questions: str, owner: str) -> str:
    """What ``open questions`` asks in a paragraph that opens with "none"; ``""`` when none
    of them does.

    >>> _asked_after_a_nothing('none\\n\\nThor: nothing; should I squash?', 'thor')
    'nothing; should I squash?'
    >>> _asked_after_a_nothing('none; all merged', 'thor')
    ''
    """
    label = re.compile(
        rf"(?i)[ \t>*_-]*(?:for[ \t]+)?(?:{re.escape(owner)}|the user|you):[ \t*_]*"
    )
    for part in re.split(r"\n[ \t]*\n", questions):
        opened = label.match(part)
        said = (part[opened.end() :] if opened else part).strip()
        if _says_nothing_first(said) and not _opens_with_nothing(said):
            return said
    return ""


def from_ledger(row: Mapping, ledger: Mapping, *, owner: str = "") -> Verdict | None:
    """What the session wrote down for a person to read.

    Read in the order the evidence is worth: the structured ``open questions`` field
    first, because a session that filled it in meant to; then a "for <person>" section in
    the free part, which is how sessions actually write today; then an all-clear
    statement, which is the only thing that produces ``safe_to_close``.

    Returns ``None`` when the ledger says none of those -- and that ``None`` is the whole
    reason this is honest. Inferring "finished" from silence would be inferring it from
    exactly what an interrupted session leaves behind.

    Each verdict carries the time of the words it quotes (:func:`_said_in`). The fields
    carry no date of their own, so they take the ledger's last write.

    A request's ``asks`` are the one its reason quotes and every other "for <person>"
    section in the file (:func:`_asks`): a section appended after the first is still
    something the session needs. What an ``open questions`` that opens with "none" asks
    after all (:func:`_asked_after_a_nothing`), and under a label below it
    (:func:`_asked_below_a_nothing`), comes last, and hides none of them.
    """
    fields = ledger.get("fields") or {}
    owner = owner or DFLT_OWNER
    said = _from_ledger(ledger, fields, owner)
    questions = str(fields.get("open_questions") or "")
    asks = said.asks if said is not None and said.group == "needs_you" else ()
    known = len(asks)
    if late := _asked_after_a_nothing(questions, owner):
        asks = (*asks, Ask(late, *_written(ledger)))
    told = {line.strip() for ask in asks for line in ask.text.splitlines()}
    before = frozenset(told)
    for text in _asked_below_a_nothing(questions):
        # an ask that another reader quotes, with or without its label, is told once
        whole, bare = text.splitlines(), text.partition(":")[2].strip().splitlines()
        if not (told.issuperset(whole) or before.issuperset(bare)):
            asks = (*asks, Ask(text, *_written(ledger)))
            told.update(whole)
    if known:
        return replace(said, asks=asks)
    if not asks:
        return said
    return Verdict(
        "needs_you",
        _why(asks[0].text),
        _one_line(asks[0].text),
        "ledger:open questions",
        asks[0].said_at,
        asks[0].said_at_basis,
        asks=asks,
    )


#: Labels a session puts on a line of its own that asks nobody anything when it is a "none".
#: Under any other, a "none" or a "no" may say what is missing ("API key: none").
_OWN_LABELS = frozenset(
    ("resume from", "resume prompt", "branch", "branches", "worktree", "worktrees")
    + ("backlog", "blocker", "blockers")
)
#: A "none", with at most a word or two that say of what, and nothing after it.
_ONLY_NONE = re.compile(
    r"(?i)\s*(?:none|nothing|nobody|no one|n/a|0)"
    r"(?:\s+(?:left|known|needed|pending|remaining|so far|to resume|at the moment))?[\s.!]*"
)


def _asks_nothing(line: str) -> bool:
    """Whether ``line`` is one of the session's own labels (:data:`_OWN_LABELS`) and a
    "none", with nothing after it.

    >>> _asks_nothing('resume from: nothing to resume'), _asks_nothing('Blocker: none')
    (True, True)
    >>> _asks_nothing('branch: none, squash or rebase'), _asks_nothing('API key: none')
    (False, False)
    """
    label, _, value = line.partition(":")
    return label.strip().lower() in _OWN_LABELS and bool(_ONLY_NONE.fullmatch(value))


def _apart_from_a_nothing(questions: str) -> str:
    """``questions`` with a blank line after a first line that is only "none", when every
    line below it is one of the session's own that asks nothing (:func:`_asks_nothing`):
    the ledger does not know them as fields, and they are no part of the answer (#846).

    >>> _apart_from_a_nothing('none\\nresume from: nothing to resume')
    'none\\n\\nresume from: nothing to resume'
    >>> _apart_from_a_nothing('none\\n\\nblocker: none')
    'none\\n\\nblocker: none'
    >>> _apart_from_a_nothing('none\\none thing: squash or rebase?')
    'none\\none thing: squash or rebase?'
    >>> _apart_from_a_nothing('none\\nchoice: squash or rebase')
    'none\\nchoice: squash or rebase'
    """
    first, _, below = questions.partition("\n")
    if (
        first.strip()
        and not _substantive(first)
        and below.strip()
        and all(_asks_nothing(line) for line in below.splitlines() if line.strip())
    ):
        return f"{first}\n\n{below.lstrip()}"
    return questions


def _from_ledger(ledger: Mapping, fields: Mapping, owner: str) -> Verdict | None:
    """:func:`from_ledger`, but for a "none" that asks after all."""
    page = _page_of(ledger.get("free"), owner)
    free = page.shown
    questions = _apart_from_a_nothing(str(fields.get("open_questions") or ""))

    # The field's paragraphs. One that opens with a ``Label:`` line (``Brief: ...``,
    # ``For Thor: ...``) is the session's own prose that landed under the field: it is read
    # for requests as free text is (:func:`from_ledger` reads what its labels ask). Every
    # other paragraph is the field's answer, so ``- none`` + ``Brief: ...`` is not one long
    # question, and ``- none yet`` + a real question below it still asks.
    raw_asked, *rest = [
        part for part in re.split(r"\n[ \t]*\n", questions) if part.strip()
    ] or [""]
    stray = "\n\n".join(part for part in rest if _LABEL_LINE.match(part))
    more = "\n\n".join(part for part in rest if not _LABEL_LINE.match(part))
    asked = _substantive(raw_asked)
    if asked and _says_nothing_first(asked):
        asked = ""  # "- none for the user yet; ..." answers the field with nothing
    # Every question filed as an issue, which tracks it (#616). Not a "none": it does not
    # withdraw older free-text requests below.
    filed = bool(asked) and _all_filed(asked)
    if filed:
        asked = ""
        if stray and not _all_filed(stray):
            asked = stray  # "Thor: wipe prod today" after the filed ones still asks
    if not asked and more and not _says_nothing_first(more):
        asked = _substantive(more)
        if asked and _all_filed(asked):
            asked, filed = "", True
    if asked:
        said_at, basis = _written(ledger)
        return Verdict(
            "needs_you",
            _why(asked),
            _one_line(asked),
            "ledger:open questions",
            said_at,
            basis,
            asks=(Ask(asked, said_at, basis),),
        )

    # Being finished is read only from what the session said LAST. See the module
    # docstring: an all-clear in the middle of an append-only file is a report about
    # Monday, and today is not Monday.
    state = str(fields.get("state") or "")
    # The old rule first, so a verdict it already made keeps its reason, and with it the
    # attention revision (a changed reason would resurface the item). A status token's
    # reason is the whole field: the evidence is the point.
    claimed = _is_a_real_all_clear(state)
    stated = _borne_out(state, owner=owner) or _stated_status(state, owner=owner)

    def closed_by_state() -> Verdict:
        said_at, basis = _state_written(ledger)
        return Verdict(
            "safe_to_close",
            reason=_one_line(claimed.group(0) if claimed else _paragraph(state)),
            source="ledger:state",
            said_at=said_at,
            said_at_basis=basis,
        )

    stray_asks = (
        [r.wanted for r in _requests(_page_of(stray, owner), owner) if r.plain]
        or _addressed_to(stray, owner)
        if stray
        else []
    )
    if stray_asks:
        said_at, basis = _written(ledger)
        return Verdict(
            "needs_you",
            _why(stray_asks[0]),
            _one_line(stray_asks[0]),
            "ledger:open questions",
            said_at,
            basis,
            asks=(Ask(stray_asks[0], said_at, basis),),
        )

    requests = _requests(page, owner)
    # A session that answered ``open questions`` with "none" and whose ``state`` holds a
    # status token its evidence bears out has withdrawn the asks in its OLDER free-text
    # sections: an earlier "stop and discuss with the user" is a report about Monday. The
    # latest section is never withdrawn (the fields carry no date, so a "none" written at
    # the start cannot outrank an ask appended since).
    # Trade-off, accepted: an older "For Thor" section the session never answered is
    # withdrawn too, guarded only by the state's evidence (which refuses "needs", "the
    # user", "manual" and the like).
    # A state that says done and asks beside it withdraws none, but puts them after the
    # latest section's.
    done = (
        stated
        or _borne_out(state, asks=False, owner=owner)
        or _stated_status(state, asks=False, owner=owner)
    )
    if requests and raw_asked and not asked and not filed and done:
        newest = _latest_with_content(free)
        older = [] if stated else [r for r in requests if r.at < newest]
        requests = [r for r in requests if r.at >= newest] + older
    if requests:
        first = requests[0]
        return Verdict(
            "needs_you",
            _why(first.wanted),
            _one_line(first.wanted),
            "ledger:for a person",
            *_said_in(ledger, free, first.at),
            asks=_asks(page, requests, ledger),
        )

    if stated:
        return closed_by_state()
    if _ALL_CLEAR.search(state) or _obstacle(state, owner=owner):
        # The state takes its own all-clear back, or says that something is unfinished: a
        # section below does not say the opposite, with another date (the file's last
        # write) than the state's.
        return None
    latest = latest_section(free)
    if not state.strip():
        # A session that wrote its `state:` line below a heading put the field in its
        # notes. Read it there only from the latest section (what is true now, as for
        # prose), only when the field itself is empty, and only by the token rule.
        lines = list(_STATE_LINE.finditer(latest))
        if lines and _obstacle(_paragraph(lines[-1].group(1)), owner=owner):
            return None
        token = lines and _stated_status(lines[-1].group(1), owner=owner)
        if token:
            at = len(free) - len(latest) + lines[-1].start()
            said_at, basis = _said_in(ledger, free, at)
            return Verdict(
                "safe_to_close",
                reason=_one_line(_paragraph(lines[-1].group(1))),
                source="ledger:state in last section",
                said_at=said_at,
                said_at_basis=basis,
            )
    ending = _is_a_real_all_clear(latest)
    if ending:
        said_at, basis = _said_in(ledger, free, len(free) - len(latest))
        return Verdict(
            "safe_to_close",
            reason=_one_line(ending.group(0)),
            source="ledger:last section",
            said_at=said_at,
            said_at_basis=basis,
        )
    return None


#: Answers that fill a field without saying anything. A session told to write
#: ``open questions`` and having none writes one of these, and treating that as a request
#: puts it in front of a person forever -- which is the habit that teaches people to stop
#: looking at the list at all.
_NOTHING_REALLY = re.compile(
    r"(?i)^[\s\u2014*_>-]*(?:none|n/?a|nothing|no)"
    r"(?:\s+(?:blocking|outstanding|open|pending|left|for now|yet|right now))?"
    r"[\s.!\u2014-]*$|^[\s*_>-]{1,4}$"
)


#: A request that opens by saying there is none. "Nothing -- all handled" under a
#: "For Thor" heading is a session reporting that it needs nothing, in the place it would
#: have written what it needed; the opening word is the answer and the rest is the
#: explanation.
_OPENS_WITH_NOTHING = re.compile(
    r"(?i)^[\s>*#_(\u2014-]*(?:none|nothing|n/?a)\b"
    r"(?:\s+(?:yet|for now|for (?:the user|you)))*"
    r"[ \t]*(?:[\u2014\u2013:,.;!()_\-]|$)"
)

#: A field that is one parenthesis opening with "no longer": "(no longer needs the owner,
#: ...: triaged to automation)" is a session saying the ask is withdrawn (#223).
_NO_LONGER = re.compile(r"(?is)^[\s>*_-]*\(\s*no longer\b.*\)[\s_.]*$")

#: What makes the rest of a line that opens with "nothing" a request after all, as the
#: digest reads it too: "Nothing: please send me the token", "none; should I squash?".
_THEN_ASKS = re.compile(
    r"(?i)\bplease\b|\b(?:send|tell|give)[ \t]+me\b"
    r"|\blet[ \t]+me[ \t]+know\b(?![ \t]+if[ \t]+(?:any|some|you))"
    r"|\b(?:should|shall)[ \t]+(?:I|we)\b|\b(?:can|could|would)[ \t]+you\b|\?(?=\s|$)"
    r"|\b(?:waiting|waits|blocked)[ \t]+(?:on|for)[ \t]+your\b"
    r"|^\W{0,8}(?:approve|rotate|pay|confirm|pick|choose|decide|sign|grant)\b"
    r"(?![ \t]+(?:dialog|button|box|step|page)\b)"
)


def _says_nothing_first(text: str) -> bool:
    """Is the first word "nothing", whatever comes after it? See :func:`_opens_with_nothing`.

    >>> _says_nothing_first("Nothing: please send me the token")
    True
    """
    text = str(text or "")
    return bool(_OPENS_WITH_NOTHING.match(text) or _NO_LONGER.match(text))


def _opens_with_nothing(text: str) -> bool:
    """Does this section answer "nothing" before it says anything else?

    The word has to *be* the answer, not begin a sentence: "Nothing -- all handled" is a
    session reporting it needs nothing, and "Nothing works until the key is rotated" is a
    session that very much needs something.

    >>> _opens_with_nothing('Nothing \u2014 all handled, no blockers.')
    True
    >>> _opens_with_nothing('Nothing works until the key is rotated.')
    False
    >>> _opens_with_nothing('attach the GIF to #604')
    False

    Written in parentheses, or saying "not yet" or "not for you", it is the same answer:

    >>> _opens_with_nothing('(none)'), _opens_with_nothing('(none yet)_')
    (True, True)
    >>> _opens_with_nothing('- none for the user yet; #182 stays open')
    True
    >>> _opens_with_nothing('None blocking. The runbook is your call.')
    False

    A parenthesis after it explains rather than asks, and a field that is one parenthesis
    opening "no longer" says the ask is withdrawn (#223); "none of ..." is still a sentence:

    >>> _opens_with_nothing("none (optional, nothing blocked on it: the issue asks whether)")
    True
    >>> _opens_with_nothing("(no longer needs the owner, 2026-01-21: triaged to automation)")
    True
    >>> _opens_with_nothing("none of the three branches is merged, which do I keep?")
    False
    >>> _opens_with_nothing("Nothing: please send me the token")
    False
    """
    text = str(text or "")
    found = _OPENS_WITH_NOTHING.match(text)
    if found and not found.group(0).endswith("("):
        rest = text[found.end() :].split("\n", 1)[0]
        return not (_THEN_ASKS.search(rest) or _AN_ORDER.match(rest))
    return bool(found or _NO_LONGER.match(text))


def _substantive(value) -> str:
    """``value`` as text when it says something, else ``''``.

    >>> _substantive('- squash or rebase?')
    '- squash or rebase?'
    >>> _substantive('- none'), _substantive('n/a'), _substantive('  ')
    ('', '', '')
    """
    text = str(value or "").strip()
    if not text:
        return ""
    lines = [line for line in text.splitlines() if line.strip()]
    if all(_NOTHING_REALLY.match(line.strip()) for line in lines):
        return ""
    return text


#: Whose attention the "for <person>" family is about, when a caller does not say. "you"
#: is matched either way, so a session that does not know the name still classifies.
DFLT_OWNER = "thor"


def dflt_verdicts(
    owner: str = "",
) -> tuple[Callable[[Mapping, Mapping], Verdict | None], ...]:
    """The readers :func:`classify` uses when a caller names none, strongest first.

    An embedded assistant's marker comes first: it says what the session *is*, which no
    status changes. Then the registry, because it is the only one that is true *now*:
    :func:`crowsnest.tools.brief`'s openloops digest is the reader this order leaves room
    for, and it belongs after both.

    ``owner`` is whose attention "for <person>" is about, for a machine whose sessions
    write a different name. It reaches :func:`from_ledger` by binding rather than by
    another parameter on the reader signature, so the seam stays ``(row, ledger)``.
    """
    if not owner:
        return (from_assistant, from_registry, from_ledger)
    return (from_assistant, from_registry, partial(from_ledger, owner=owner))


# --------------------------------------------------------------------------------------
# The classification


def _whatever_it_said(
    reader: Callable[[Mapping, Mapping], Verdict | None],
    row: Mapping,
    ledger: Mapping,
) -> Verdict | None:
    """One reader's verdict, or none of it: a reader that raises is a reader that declines.

    Swallowed rather than raised because this runs once per session on a page whose job is
    to be readable, and because the fallback is honest: a reader that cannot answer leaves
    the session to the next one, and then to ``unclassified``, which is exactly what "we
    do not know" is supposed to look like here.
    """
    try:
        return reader(row, ledger)
    except Exception:  # noqa: BLE001 -- any reader, any failure; the others still count
        return None


def classify_row(
    row: Mapping,
    *,
    ledger: Mapping | None = None,
    verdicts: Sequence[Callable[[Mapping, Mapping], Verdict | None]] | None = None,
    owner: str = "",
) -> dict:
    """One session's verdict, as a JSON-able dict. Never guesses.

    ``verdicts`` is the seam (see the module docstring): readers in order, the first
    non-``None`` winning. When none of them reaches a verdict the answer is
    ``unclassified``, which is a finding rather than a failure -- it says *this session
    has not told anyone where it stands*, and that is actionable in a way a guess is not.
    """
    ledger = {} if ledger is None else ledger
    for reader in dflt_verdicts(owner) if verdicts is None else verdicts:
        found = _whatever_it_said(reader, row, ledger)
        if found is not None:
            return found.as_dict()
    return Verdict(
        "unclassified", reason="nothing said where it stands", source=""
    ).as_dict()


def classify(
    rows: Sequence[Mapping],
    *,
    ledgers: Mapping[str, Mapping] | None = None,
    verdicts: Sequence[Callable[[Mapping, Mapping], Verdict | None]] | None = None,
    owner: str = "",
) -> dict:
    """Every session, grouped by what it needs. The three-line answer to "where are we".

    ``ledgers`` maps a session's label to its ledger page
    (:func:`crowsnest.ledger.read_ledger`'s shape); a session with no entry is classified
    from the registry alone, which is right for one that is waiting and honestly
    ``unclassified`` for one that is idle.

    Returns ``{"groups": {...}, "counts": {...}}`` where each group holds the rows that
    fell into it, each with a ``verdict``. Rows keep the order they arrived in, which is
    the roster's own -- most urgent first. Each row's ``said_at`` and ``said_at_basis``
    are set again once its verdict is known (:func:`crowsnest.said.with_said`), so a row
    and its verdict never disagree about when the thing it quotes was said.

    ``owner`` is whose attention "for <person>" is about (:func:`dflt_verdicts`), passed
    to every row as :func:`classify_row` takes it; readers given as ``verdicts`` bind
    their own.
    """
    ledgers = {} if ledgers is None else ledgers
    groups: dict[str, list[dict]] = {group: [] for group in GROUPS}
    for row in rows:
        label = str(row.get("label") or "")
        verdict = classify_row(
            row, ledger=ledgers.get(label) or {}, verdicts=verdicts, owner=owner
        )
        groups[verdict["group"] if verdict["group"] in groups else "unclassified"].append(
            with_said({**row, "verdict": verdict})
        )
    counts = {group: len(found) for group, found in groups.items()}
    counts["needs_you_decision"] = sum(
        1 for r in groups["needs_you"] if r["verdict"]["why"] == "decision"
    )
    # One counter per `why`, so the summary line adds up. It said "5 need you (1 to
    # decide, 3 to do)" and 1 + 3 is not 5: the questions had nowhere to be counted.
    for why in WHYS:
        counts[f"needs_you_{why}"] = sum(
            1 for r in groups["needs_you"] if r["verdict"]["why"] == why
        )
    return {"groups": groups, "counts": counts}
