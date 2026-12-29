"""What a published page may know about the sessions *now*: one small document, and a recap.

A report is a snapshot. Between two publishes, a person who has the page open wants two
things it cannot give them: what each session is doing **now**, and what one that is not
running has been up to, **without waking it** (crowsnest#58). Both reach the page the only
way anything does, through its ``db`` (discussion #51, "How the pieces talk"): the watching
session writes them, the page reads them.

**Live status** is one document, ``live/roster``, written once per courier tick. It holds
per session exactly :data:`LIVE_FIELDS` and, at the top, ``as_of``:

.. code-block:: json

    {"as_of": "2026-09-15T14:02:00+00:00",
     "sessions": [{"address": "parser", "status": "busy",
                   "since": "2026-09-15T13:58:10+00:00",
                   "waiting_for": "", "in_flight": ["Bash: Run the suite"]}]}

The page matches a row to its entry by ``address`` (``label``, or ``label@home``: the name
the rest of crowsnest uses, :func:`crowsnest.lineage.address`) and paints a chip with the
entry's age. One document per tick is the whole budget (kill criterion K3): measured for 77
sessions it is 6.3 KB, and ``crowsnest live --out`` writes it to a file the ``Artifact``
tool sends as it is, so the document never passes through the watcher's context.

**A recap** is five lines about one session, read from disk: the status, the last prompt
and reply with their own times, what is in flight, and openloops' digest. The watcher
writes them as the answer to a ``recap`` intent. Nothing here sends a session anything.

**Both are sanitised here, in Python, by the page's own sanitiser** (the egress choke point
never moves into the page's script). Every string goes through
:class:`openloops.dashboard.Sanitizer` exactly as it would onto the page, so a home path is
rewritten and credential-shaped text is withheld; then it is clipped, and sanitised again,
because a clip can cut text into a shape the first pass did not match. Neither carries a
session's words unclipped: live status carries none of its prose at all, and a recap's
lines are clipped to :data:`RECAP_TEXT_LIMIT`. The ``db`` is readable by anyone who can open
the artifact, so what is not on the page is not in the ``db`` either.

>>> doc = live_roster([{'label': 'parser', 'status': 'busy', 'status_since': 1767225600,
...                     'activity': {'in_flight': ['Read: /Users/ana/secret/plan.md']}}],
...                    as_of='2026-01-01T00:05:00+00:00')
>>> sorted(doc['sessions'][0]) == sorted(LIVE_FIELDS)
True
>>> doc['sessions'][0]['since'], '/Users/ana' in str(doc)
('2026-01-01T00:00:00+00:00', False)
"""

from __future__ import annotations

import html as _html
import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import lru_cache
from itertools import islice, pairwise

from openloops.dashboard import Sanitizer as _Sanitizer

from crowsnest import said as _said
from crowsnest.egress import Sanitizer as _CutSafeSanitizer
from crowsnest.egress import before_a_cut
from crowsnest.lineage import address as _address
from crowsnest.registry import shown_status

__all__ = [
    "LIVE_FIELDS",
    "LIVE_TEXT_LIMIT",
    "RECAP_LINES",
    "RECAP_TEXT_LIMIT",
    "live_roster",
    "live_row",
    "publishable",
    "reads_in_flight",
    "recap_lines",
    "shown_line",
    "uncut",
]

#: Every field one session's entry in ``live/roster`` has, and nothing else.
LIVE_FIELDS = ("address", "status", "since", "waiting_for", "in_flight")

#: How much of ``waiting_for`` and of the call in flight an entry carries. A chip is a word
#: or two; this keeps a hundred sessions well inside one document.
LIVE_TEXT_LIMIT = 60

#: How many calls in flight an entry carries: the oldest one, as the page shows it.
LIVE_IN_FLIGHT = 1

#: How long one recap line may be. About the roster's clip of a reply, less the line's head.
RECAP_TEXT_LIMIT = 200

#: How many lines a recap has.
RECAP_LINES = 5

#: The statuses whose transcript tail is read for the call in flight. A session whose turn
#: has ended has nothing in flight, so an idle one is answered from the registry alone:
#: most of a fleet is idle, and this runs every tick.
_IN_FLIGHT_STATUSES = ("waiting", "busy", "shell")


def publishable(value, *, limit: int | None = None) -> str:
    """``value`` as the page's sanitiser puts it on the page, as text rather than markup.

    The page's :class:`openloops.dashboard.Sanitizer` scrubs and HTML-escapes; this undoes
    only the escaping, so a script that sets ``textContent`` shows exactly what the page's
    markup would. A word an earlier clip cut (one ending in an ellipsis) is dropped first
    (:mod:`crowsnest.egress`). ``limit`` clips the result's whitespace-collapsed text to
    that many characters, and the clip is sanitised again, by the plain sanitiser: its
    ellipsis follows a word that is already clean, and must not cost that word.

    >>> publishable('a < b')
    'a < b'
    >>> publishable('token=' + 'ghp_' + 'A' * 36)
    '[withheld: credential-shaped text (github_token)]'
    >>> publishable('one   two three', limit=8)
    'one two…'
    """
    judged = _judged(value)
    if not judged[1] and (read := _judged(_as_read(value)))[1]:
        judged = read
    return _clipped(judged[0], limit)


#: A name the sanitiser knows written as one word only.
_SPACED_NAME = re.compile(r"(?i)\b(api|access|auth|secret|private)[ \t]+(keys?)\b")

#: Characters no one sees that Unicode does not call format characters.
_UNSEEN = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u3164\uffa0\ufe00-\ufe0f\U000e0100-\U000e01ef]"
)


#: Control characters, but for the white space among them.
_CONTROLS = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f]")

#: A terminal's colour or cursor code.
_TERMINAL_CODE = re.compile(r"\x1b\[[0-9;?]{0,40}[A-Za-z]")

#: Any code of a terminal: a window's title or a link and a character set too. A title is
#: text, so what is left without it is only one more way to read (:func:`_notes`).
_ANY_TERMINAL_CODE = re.compile(
    r"\x1b\[[0-?]{0,40}[ -/]{0,4}[@-~]|\x1b\][^\x07\x1b]{0,2000}(?:\x07|\x1b\\)"
    r"|\x1b[()*+][0-9A-Za-z]|\x1b[=>78cDEHMNOZ]"
)


def _is_unseen(char: str) -> bool:
    return not char.isascii() and bool(
        unicodedata.category(char) == "Cf" or _UNSEEN.match(char)
    )


def _without_unseen(value):
    """``value`` without the characters that are never seen: Unicode's format characters
    (``Cf``), the variation selectors and the fillers.

    >>> _without_unseen("pass\\u200bword"), _without_unseen(3)
    ('password', 3)
    """
    if not isinstance(value, str) or value.isascii():
        return value
    return "".join(c for c in value if not _is_unseen(c))


def _as_read(value):
    """``value`` as a person reads it: without a terminal's codes, control characters and
    what is never seen. Judged beside the text as it is, never instead of it: a code may
    cut a secret, and may be all that parts one from the word before it (#788).

    >>> _as_read("a\\x1b[1mb\\x07c"), _as_read(3)
    ('abc', 3)
    """
    if not isinstance(value, str):
        return value
    return _without_unseen(_CONTROLS.sub("", _TERMINAL_CODE.sub("", value)))


def _judged(value) -> tuple[str, bool]:
    """``value`` as the page shows it, and whether the sanitiser withheld it: asked of the
    sanitiser, since a person can type its note. Characters nobody sees (a zero-width
    space in a key, a direction mark in its label) are judged as if they were not there,
    and shown as they are when nothing is withheld."""
    seen = _without_unseen(value)
    if isinstance(seen, str):
        seen = _SPACED_NAME.sub(r"\1_\2", seen)
    if seen != value and (judged := _judged(seen))[1]:
        return judged
    safe = _CutSafeSanitizer()
    clean = _html.unescape(safe.text(value))
    return clean, bool(safe.withheld)


def _clipped(clean: str, limit: int | None) -> str:
    """Clean text cut to ``limit`` characters, and sanitised again when that cut it."""
    if limit is None:
        return clean
    clipped = _clip(clean, limit)
    return clipped if clipped == clean else _html.unescape(_Sanitizer().text(clipped))


#: The three shapes openloops' ``private_key_block`` knows: PEM, PGP and ssh.com's SSH2.
_KEY_BLOCK = re.compile(
    r"-{4,5} ?BEGIN [A-Z0-9 ]{0,40}(?:PRIVATE|SECRET) KEY[A-Z0-9 ]{0,40}-{4,5}"
    r".*?(?:-{4,5} ?END [^-\n]*-{4,5}|\Z)",
    re.DOTALL,
)


#: What stands where a private key was.
_BLOCK_NOTE = "[withheld: private key]"


def withhold_blocks(text: str) -> str:
    """``text`` with each private-key block replaced by a note. The sanitiser reads a line
    at a time (a whole reply would be withheld for one secret), and a key's body lines
    are no credential-shaped line by themselves.

    >>> withhold_blocks("a\\n-----BEGIN PRIVATE KEY-----\\nMIIE\\n-----END PRIVATE KEY-----\\nb")
    'a\\n[withheld: private key]\\nb'
    """
    text = str(text or "")
    text = _KEY_BLOCK.sub(_BLOCK_NOTE, text)
    seen = _without_unseen(_CONTROLS.sub("", text))
    if seen != text and _KEY_BLOCK.search(seen):
        # found without what is never seen, and cut out of the text as it is
        at = [i for i, c in enumerate(text) if not (_CONTROLS.match(c) or _is_unseen(c))]
        for block in reversed(list(_KEY_BLOCK.finditer(seen))):
            start, end = at[block.start()], at[block.end() - 1] + 1
            text = text[:start] + _BLOCK_NOTE + text[end:]
    return text


#: The marks a line may carry around a secret or its label: emphasis, code, a table's bars
#: (a terminal's box too), curly quotes, a terminal's colours, a tag, a line break's backslash.
_INLINE_MARKS = re.compile(
    r"[`*|\u2502\u201c\u201d]+|\x1b\[[0-9;]*m|(?<!\w)[_~]+|[_~]+(?!\w)|</?[a-zA-Z]{1,10} ?/?>|\\$"
)

#: What a line may open with before its words: a bullet, a box to tick, a number or a
#: letter, a quote, a heading; and a comment's mark, a listing's line number.
_LIST_MARKS = r"[-+*\u2022>]|\[[ xX]\]|(?:\d{1,3}|[a-zA-Z])[.)]"
_NUMBER_MARKS = r"[%;]+|\d{1,6}(?:[:|]|(?=\t))"
_LEAD_MARKS = re.compile(rf"^(?:\s*(?:{_LIST_MARKS}|{_NUMBER_MARKS}|(#+))\s+)+")


@dataclass(frozen=True)
class _Marks:
    """What a line (``lead``), a part of a secret on it (``opens``) and a word of a
    squeezed line (``word``) may open with, for one way to read a text."""

    lead: re.Pattern
    opens: re.Pattern
    word: re.Pattern


#: A code fence, and what stands on its line: a language, or text.
_FENCE = re.compile(r"\s*(?:`{3,}|~{3,})\s*(.*)")

#: The line under a table's header, and the one under a heading.
_TABLE_RULE = re.compile(r"\s*\|?(?:\s*:?-{2,}:?\s*\|)*\s*:?(?:-{2,}:?)?\s*")
#: The same with one dash a column, which a row of empty cells is too.
_SHORT_RULE = re.compile(_TABLE_RULE.pattern.replace("-{2,}", "-+"))
_UNDERLINE = re.compile(r"\s*(?:={3,}|-{3,})\s*")

#: How many lines back a label may stand from its value.
_LOOK_BACK = 3


def _unmarked(line: str, marks: _Marks | None = None) -> str:
    """``line`` without its markdown, to be judged and never shown; a heading reads as a
    label. A line of marks alone (a code fence, a rule) is ``""``.

    >>> _unmarked("> - `abc`"), _unmarked("## Old key"), _unmarked("```text"), _unmarked("---")
    ('abc', 'Old key:', '', '')
    """
    if _UNDERLINE.fullmatch(line):
        return ""
    if fence := _FENCE.match(line):
        if re.fullmatch(r"[\w+.#-]*", fence[1]) and not _is_opaque(fence[1]):
            return ""  # its language
        line = fence[1]
    lead = (marks or _MARKS).lead.match(line)
    text = line[lead.end() :] if lead else line
    text = " ".join(_INLINE_MARKS.sub(" ", text).split())
    text = re.sub(r"(?<=:) ?>?[-+]?$", "", text)  # YAML's block marks
    if not re.search(r"\w|[:=]", text):
        return ""
    return f"{text}:" if lead and lead[1] and text[-1] not in ":=" else text


def _squeezed(line: str, marks: _Marks | None = None) -> str:
    """:func:`_unmarked`, for a line made of several: the marks that opened each go too.

    >>> _squeezed("the key: - `abc` 2) then this")
    'the key: abc then this'
    """
    inner = r"(?<=\s)(?:[-+>\u2022]|#+|\d{1,3}[.)])(?=\s)"
    return _unmarked(re.sub(inner, " ", line), marks)


def _is_opaque(text: str) -> bool:
    """Whether ``text`` is one word no person would write: what follows a withheld line is
    then the rest of the secret, wrapped. A link, a file and a version are words.

    >>> _is_opaque("x7Kq9" + "Zp2Lm4"), _is_opaque("yesterday"), _is_opaque("is old")
    (True, False, False)
    >>> _is_opaque("v0.0.412"), _is_opaque("tests/test_a1.py"), _is_opaque("https://a.org/27")
    (False, False, False)
    """
    return bool(
        re.fullmatch(r"\S{6,}", text)
        and re.search(r"[A-Za-z]", text)
        and re.search(r"\d", text)
        and "://" not in text
        and not re.search(r"\.\w{1,5}$", text)
    )


def _cells(line: str) -> list[str]:
    """The cells of a table's row, without their marks; ``[]`` for a line that is none."""
    if "|" not in line or not (line.strip().startswith("|") or " | " in line):
        return []
    return [_unmarked(cell) for cell in line.strip().strip("|").split("|")]


#: How many of a line's last words may begin a secret that the next line ends: a scheme
#: (``Authorization: Bearer``) and the first part of its token.
_TAIL_WORDS = 3

#: How many ways of gluing several lines are kept for the next one.
_MOST_TAILS = 9


class _LineJudge:
    """Says of each line of a text, in order, whether it shows a secret: by itself, without
    its markdown, or read with the lines before it."""

    def __init__(self, marks: _Marks) -> None:
        self.marks = marks
        self.raw = ""  # the line above, as written
        self.before: list[str] = []  # the bare words of the lines above, the nearest last
        self.held = ""  # the note of the line just above, when it was withheld
        self.row: list[str] = []  # the table row just above
        self.header: list[str] = []  # the header of the table this line is in
        #: What may be the first part of a secret that this line ends, and how many of the
        #: lines above it takes: the end of the line above, and that line glued to those
        #: before it when it is a single word, so may be a middle part.
        self.tails: list[tuple[str, int]] = []
        #: How many lines above the last one judged are withheld with it: the first parts
        #: of a secret that only reads as one with its last part.
        self.with_above = 0

    def note(self, line: str) -> str:
        """The sanitiser's note for ``line`` when it must be withheld, else ``""``."""
        bare = _unmarked(line, self.marks)
        self.with_above = 0
        found = _note(line)
        if bare:
            broken, self.with_above = self._broken(line, bare)
            found = found or broken or self._beside(line, bare)
        self._remember(line, bare, found)
        return found

    def _broken(self, line: str, bare: str) -> tuple[str, int]:
        """The note of a secret cut by a line break, and how many lines above hold its
        first parts: the end of what is above and this line's first word, with nothing
        between them (#749). A blank line between the two parts them."""
        firsts = {
            text.split(maxsplit=1)[0]
            for text in _ways_to_read(line, bare, self.marks)
            if text and not _note(text.split(maxsplit=1)[0])
        }
        for tail, lines in self.tails:
            if _note(tail):
                # withheld already, for a secret that may be another one, or the whole
                # of what a pattern asks for with its rest on this line
                end = tail.split()[-1]
                if _note(end):
                    if self.held and any(map(_is_opaque, firsts)):
                        return self.held, 0
                    continue
                tail = end
            for first in firsts:
                if found := _cut_secret(tail, first):
                    # a label may be shown: only its value is withheld
                    return found, 0 if tail[-1] in ":=" else lines
        if "<br" in line.lower():  # a line break inside a table's cell
            return _glued_words(bare), 0
        return "", 0

    def _beside(self, line: str, bare: str) -> str:
        opaque = _is_opaque(bare) or _is_opaque(line.strip())
        if self.held and opaque and not self.marks.lead.match(line):
            return self.held
        cells = _cells(line)
        alone = [bare, _squeezed(line, self.marks), ": ".join(cells)]
        under = [*zip(self.header, cells)]
        if len(self.header) != len(cells):  # words before the header, on its own line
            under += zip(reversed(self.header), reversed(cells))
        alone += [f"{name}: {cell}" for name, cell in under if cell]
        for text in alone:
            if text != line.strip() and (found := _note(text)):
                return found
        with_raw = f"{self.raw} {line.strip()}"
        if self.raw and not _note(self.raw) and (found := _note(with_raw)):
            return found
        # the lines above, whole: a pattern found in none of it is in no part of it
        near = self.before if _note(" ".join([*self.before, bare])) else []
        aboves = [" ".join(near[i:]) for i in range(len(near) - 1, -1, -1)]
        # and a label by itself, whatever stands between it and here, or before it
        ends = [text for text in self.before if text[-1] in ":="]
        aboves += [*ends, *(" ".join(text.split()[-2:]) for text in ends)]
        for above in aboves:
            if not _note(above) and (found := _note(f"{above} {bare}")):
                return found
        return ""

    def _remember(self, line: str, bare: str, found: str) -> None:
        rule = _TABLE_RULE if self.header else _SHORT_RULE
        if self.row and "|" in line and rule.fullmatch(line):
            self.header = self.row
        elif "|" not in line:
            self.header = []
        self.row = _cells(line)
        self.held = found
        if bare:
            self.before = [*self.before, bare][-_LOOK_BACK:]
        if self.before and _UNDERLINE.fullmatch(line) and self.before[-1][-1] not in ":=":
            self.before[-1] += ":"  # it was a heading
        self.raw = line.strip() or self.raw
        self._remember_tail(line, bare)

    def _remember_tail(self, line: str, bare: str) -> None:
        if not bare:
            self.tails = []
            return
        texts = _ways_to_read(line, bare, self.marks)
        tails = [(" ".join(text.split()[-_TAIL_WORDS:]), 1) for text in texts]
        # a part of a string (`"ab" +`) is one word too, once its marks are off
        middles = [text for text in texts if len(text.split()) == 1]
        tails += [
            (tail + text, lines + 1)
            for tail, lines in self.tails
            for text in middles
            if lines < _LOOK_BACK
        ][:_MOST_TAILS]
        self.tails = tails


#: What a line may open with before a part of a secret: a line number, a comment's or a
#: diff's mark, a quote and the letters of a string's kind; and the marks one may close with.
_STRING_KIND = r"(?:[fFrRbBuU]{1,2}(?=[\"']\S))?"
_OPENS = re.compile(
    rf"^(?:\d{{1,6}}[:|]\s*(?=\S))?(?:(?://+|--?|[%;]+|[+#>])\s*(?=\S))?{_STRING_KIND}[\"'`]*"
)
_CLOSING_MARKS = "\"'`,;\\ "

#: What a word may open with when lines were squeezed into one.
_OPENS_A_WORD = re.compile(rf"^(?:\d{{1,6}}[:|])?[*|>#+%;-]*{_STRING_KIND}[\"'`*|>#+-]*")

#: A text is read twice: without all these marks, and with the comments' marks, the line
#: numbers and the letters of a string's kind left in. One of those may be a part of a
#: secret, and what is withheld in either reading is withheld (#801).
_MARKS = _Marks(lead=_LEAD_MARKS, opens=_OPENS, word=_OPENS_A_WORD)
_FEWER_MARKS = _Marks(
    lead=re.compile(rf"^(?:\s*(?:{_LIST_MARKS}|(#+))\s+)+"),
    opens=re.compile(r"^(?:(?://+|--?|[+#>])\s*(?=\S))?[\"'`]*"),
    word=re.compile(r"^[\"'`*|>#+-]*"),
)

#: How many kinds of mark in a row may close a line.
_MOST_CLOSINGS = 4


def _without_closing(text: str) -> str:
    """``text`` without what a line closes with around a part of a secret: a quote, a
    comma, a string's ``+``, a hyphen added where a word was cut.

    >>> _without_closing('ab" +'), _without_closing("ab-"), _without_closing("a - +")
    ('ab', 'ab', 'a -')
    """
    for _ in range(_MOST_CLOSINGS):
        text = text.rstrip(_CLOSING_MARKS)
        if text.endswith(" +") or re.search(r"\w-\Z", text[-2:]):
            text = text[:-1]
        else:
            break
    return text.rstrip()


def _ways_to_read(line: str, bare: str, marks: _Marks = _MARKS) -> list[str]:
    """``line`` as it may continue the line above or go on in the next: without what
    opens it (a bullet, a quote) or breaks a shell line, but with its own marks, since
    one may be a part of a secret; ``bare``; and without the marks that hold a string.

    >>> _ways_to_read("> - ghp_ \\\\", "ghp_"), _ways_to_read('// "ab" +', '// "ab" +')
    (['ghp_'], ['// "ab" +', 'ab'])
    """
    lead = marks.lead.match(line)
    plain = line[lead.end() :] if lead else line
    plain = plain.strip().removesuffix("\\").rstrip()
    core = _without_closing(marks.opens.sub("", plain, count=1))
    return [t for t in dict.fromkeys((plain, bare.removesuffix("\\"), core)) if t]


#: A URL up to a port, and what a secret's part looks like: a digit, or letters of mixed
#: case; and the rest of one, of no word's or name's shape.
_TO_A_PORT = re.compile(r"\w://[^/@\s:]{1,255}:\d{1,5}\Z")
_SECRET_PART = re.compile(r"\d|[a-z][A-Z]")
_SECRET_REST = re.compile(r"(?=[A-Za-z+]*\d)(?=[\d+]*[A-Za-z])[A-Za-z0-9+]{6,}={0,2}")

#: A word of ordinary text, a small number, a date, "30-day", or a path of plain words that
#: may end in a number. A short list on purpose: whatever is not on it may be a secret's part.
_PLAIN_WORD = re.compile(
    r"(?:[A-Za-z]?[a-z]*|\d{1,3}|\d{4}-\d\d-\d\d|\d{1,3}-[a-z]{2,8}"
    r"|(?:[a-z]{2,12}/)+[a-z]{2,12}(?:-\d{1,6})?(?:\.[a-z]{1,4})?)[.,;?!]?"
)

#: No secret is shorter than this, its two parts together.
_SHORTEST_CUT = 8


def _ends_in_a_port(word: str) -> bool:
    return bool(_TO_A_PORT.search(word[-270:]))


def _cut_secret(tail: str, first: str) -> str:
    """The note of the secret that ``tail`` begins and ``first`` ends, else ``""``.

    A label with an ordinary word for its value ("Password: reset") at a line's end is
    no first part of the name the next line opens with, nor is a URL's port.

    >>> _cut_secret("the pass" "word: reset", "issue-1234-follow-up")
    ''
    >>> bool(_cut_secret("the pass" "word: hunter", "2madeupvalue9"))
    True
    """
    end = tail.split()[-1]
    if len(end) + len(first) < _SHORTEST_CUT or _ends_in_a_port(end):
        return ""
    found = _note(tail + first)
    if "(secret_assignment)" in found and tail[-1] not in ":=":
        value = re.split(r"[:=]", end)[-1]
        if not _SECRET_PART.search(value) and not _SECRET_REST.fullmatch(first):
            return ""
    return found


def _is_a_cut_value(found: str, words: list[str]) -> bool:
    """Whether ``words``, withheld as ``found`` once glued, may be one cut secret. After a
    label they are not when each is a plain word, a date or a path of plain words
    (:data:`_PLAIN_WORD`: "the token: expires 2026-12-30").

    >>> _is_a_cut_value("(secret_assignment)", ["token:", "expires", "2026-12-30"])
    False
    >>> _is_a_cut_value("(secret_assignment)", ["token:", "expires", "madeup872"])
    True
    """
    if "(secret_assignment)" not in found:
        return True
    label = next((k for k, w in enumerate(words) if re.search("[:=]", w)), 0)
    after = [re.split("[:=]", words[label])[-1], *words[label + 1 :]]
    return not all(_PLAIN_WORD.fullmatch(w) for w in after)


def _glued_words(text: str) -> str:
    """The note of a secret that spaces cut in ``text``, else ``""``: what line breaks
    leave of one when the lines are squeezed into one, each with its own marks or none."""
    raw = text.split()
    bare, fewer = (
        [w for w in (_without_closing(marks.word.sub("", w)) for w in raw) if w]
        for marks in (_MARKS, _FEWER_MARKS)
    )
    for words in dict.fromkeys(map(tuple, (raw, bare, fewer))):
        ports = [_ends_in_a_port(w) for w in words]
        for i in range(len(words) - 1):
            for n in range(2, _LOOK_BACK + 2):
                glued = "".join(words[i : i + n])
                if (
                    len(glued) > 2 * _SHORTEST_CUT
                    and re.search(r"\d", glued)
                    and not any(ports[i : i + n])
                    and (found := _note(glued))
                    and _is_a_cut_value(found, words[i : i + n])
                ):
                    return found
    for words in (bare, fewer) if fewer != bare else (bare,):
        for note in _wrapped_runs(words).values():
            return note
    return ""


#: The least a full line of a wrapped secret holds, and the most lines of one read together.
_WRAPPED_LINE = 20
_LONGEST_WRAP = 80
#: How many characters of the parts after one are read with it: each start reads them again.
_MOST_GLUED = 8000


def _wrapped_runs(parts: list[str]) -> dict[int, str]:
    """``{place: note}`` for a secret wrapped over more parts than :data:`_LOOK_BACK`
    reaches: a run of parts of one long word each, the last maybe shorter, after a part
    that may only end in the secret's beginning (``Authorization: Bearer eyJ...``).

    >>> _wrapped_runs(["see", "a" * 30, "b" * 30, "c" * 30, "d" * 30, "then"])
    {}
    """

    def is_word(at: int) -> bool:
        return at < len(parts) and bool(parts[at]) and " " not in parts[at]

    notes: dict[int, str] = {}
    start = 0
    while start < len(parts):
        end = start + 1
        while is_word(end) and len(parts[end]) >= _WRAPPED_LINE:
            end += 1
        if parts[start] and end - start > _LOOK_BACK:
            end += is_word(end)
            head = " ".join(parts[start].split()[-_TAIL_WORDS:])
            # each place it may begin at; a very long run is read from its first two only
            begins = range(start, end - _LOOK_BACK)[
                : _LONGEST_WRAP if end - start <= _LONGEST_WRAP else 2
            ]
            for at in begins:
                rest = "".join(parts[at + 1 : min(end, at + _LONGEST_WRAP)])[:_MOST_GLUED]
                if note := _note(
                    (head if at == start else parts[at])[-_MOST_GLUED:] + rest
                ):
                    # a label may be shown: only its value is withheld
                    at += at == start and head[-1] in ":="
                    notes.update(dict.fromkeys(range(at, end), note))
                    break
        start = end if end - start > 1 else start + 1
    return notes


def _note(text: str) -> str:
    """The sanitiser's note when it withholds ``text``, else ``""``."""
    shown, withheld = _judged(text)
    return shown if withheld else ""


def _notes(lines: list[str], *, ahead: int = 0) -> list[str]:
    """For each of ``lines`` the note that stands in its place, or ``""`` for one that may
    be shown: judged by itself, without its markdown, and with the lines around it. The
    last ``ahead`` are only read for a wrapped secret that began above them."""
    notes = [""] * len(lines)
    for ways in _readings(lines):
        notes = _noted(notes, ways, ahead=ahead)
    return _squeezed_too(notes, lines, ahead=ahead)


def _readings(lines: list[str]) -> tuple[list[list[str]], list[list[str]]]:
    """The ways ``lines`` are read, each once: as they are and without their markdown, then
    also without what a listing or a terminal puts around a line."""
    read = [_as_read(line) for line in lines]
    # a colour may cut a secret, and may mark one: judged both ways; so may a line's number
    ways = [lines, read]
    for marked in (read, [_without_codes(line) for line in lines]):
        ways += [marked, [_unlisted(line) for line in marked]]
    first = [lines] if read == lines else [lines, read]
    return first, [w for at, w in enumerate(ways) if at > 1 and w not in ways[:at]]


def _noted(notes: list[str], ways: list[list[str]], *, ahead: int = 0) -> list[str]:
    """``notes``, and one for each line that any of ``ways`` finds a secret in."""
    for given in ways:
        for marks in _marks_of(given):
            found = _notes_as_written(given, ahead=ahead, marks=marks)
            notes = [x or y for x, y in zip(notes, found)]
    return notes


def _squeezed_too(notes: list[str], lines: list[str], *, ahead: int = 0) -> list[str]:
    """``notes``, and one for each line that may be several squeezed into one before this."""
    shown = zip(notes[: len(lines) - ahead], lines)
    return [x or squeezed_note(line) for x, line in shown] + notes[len(lines) - ahead :]


#: More that a line may open with: a listing's number (``12 | ``, ``12\u2192``, ``[12] ``), a
#: file and its line (``a.py:12:``), a prompt, a comment's opening; and what closes a comment.
_LISTED = (
    r"\d{1,6}(?:[ \t]{1,3}[|\u2502](?=\s|$)|\u2192)|\[\d{1,6}\](?=\s)|(?:>>>|\.\.\.|\$)(?=\s)"
    r"|[\w./+-]{1,200}\.\w{1,8}([:-])\d{1,6}\1|[A-Za-z][\w./+-]{0,200}:\d{1,6}:|/\*+|<!--"
)
_LISTS_A_LINE = re.compile(rf"^\s*(?:[-+*>$%]\s+|[+>])?(?:{_LISTED})\s*")
_LISTS_A_WORD = re.compile(rf"(?<!\S)[+>]?(?:{_LISTED})|(?<!\*)\*+/(?!\S)|-->(?!\S)")
_CLOSES_A_COMMENT = re.compile(r"(?<!\s)\s*(?:(?<!\*)\*+/|-->)\s*$")
#: How many of these marks may stand before one line: ``> 12 | /* ab */``.
_MARKS_IN_A_ROW = 4
#: A shell's string with escapes, ``$'ab'``: only its quote may be a mark.
_SHELL_STRING = re.compile(r"(?<![\w$])\$(?=')")


def _unlisted(line: str) -> str:
    """``line`` without what a listing, a prompt or a comment puts around it. Judged beside
    the line as it is, never instead of it: a number may be a part of a secret.

    >>> _unlisted("  12\u2192\tab"), _unlisted("src/a.py:7:ab"), _unlisted("/* ab */")
    ('ab', 'ab', 'ab')
    >>> _unlisted("12 of them"), _unlisted("[ab] c"), _unlisted("$'ab'")
    ('12 of them', '[ab] c', "'ab'")
    """
    for _ in range(_MARKS_IN_A_ROW):
        if (shorter := _LISTS_A_LINE.sub("", line, count=1)) == line:
            break
        line = shorter
    return _SHELL_STRING.sub("", _CLOSES_A_COMMENT.sub("", line))


def _without_codes(text: str) -> str:
    """:func:`_as_read`, without any code of a terminal."""
    return (
        _as_read(_ANY_TERMINAL_CODE.sub("", text)) if "\x1b" in text else _as_read(text)
    )


def _marks_of(lines: list[str]) -> tuple[_Marks, ...]:
    """The ways to read ``lines`` that differ."""

    def read(marks: _Marks) -> list[list[str]]:
        return [_ways_to_read(x, _unmarked(x, marks), marks) for x in lines]

    return (_MARKS, _FEWER_MARKS) if read(_MARKS) != read(_FEWER_MARKS) else (_MARKS,)


def _notes_as_written(lines: list[str], *, ahead: int, marks: _Marks) -> list[str]:
    """:func:`_notes` of lines as they stand, their marks read one way."""
    notes, judge = [], _LineJudge(marks)
    for line in lines[: len(lines) - ahead]:
        note = judge.note(line)
        if note and judge.with_above:
            notes[-judge.with_above :] = [note] * judge.with_above
        notes.append(note)
    notes += [""] * ahead
    bare = [
        min(_ways_to_read(x, b, marks), key=len) if (b := _unmarked(x, marks)) else ""
        for x in lines
    ]
    for at, note in _wrapped_runs(bare).items():
        notes[at] = notes[at] or note
    return notes


def withhold_lines(value) -> str:
    """``value`` with each line that shows a secret, by itself or read with the lines
    around it, replaced by the sanitiser's note; every other line stays as it was. What a
    text of several lines passes before anything reads its lines one at a time.

    >>> withhold_lines("one\\n  two")
    'one\\n  two'
    """
    lines = withhold_blocks(value).splitlines()
    return "\n".join(note or line for note, line in zip(_notes(lines), lines))


def publishable_lines(value, limit: int) -> str:
    """``value`` sanitised line by line (:func:`publishable`), its line breaks kept,
    clipped at about ``limit`` characters.

    A line is also judged without its markdown, and read after the lines before it (up to
    :data:`_LOOK_BACK`): "the password:", then the password, in a code fence, a list or a
    table, is withheld, and so is the rest of a secret that was wrapped
    (:class:`_LineJudge`). One that a line break cut in two is withheld with the lines
    above that hold its first parts.

    >>> publishable_lines("Two things:\\n\\n- one\\n- two", 200)
    'Two things:\\n\\n- one\\n- two'
    >>> publishable_lines("first\\nsecond\\nthird", 8)
    'first\\ns\u2026\\n\u2026'
    """
    lines = withhold_blocks(value).splitlines()
    shown, room = 0, limit
    while shown < len(lines) and room > 0:
        room -= len(lines[shown]) + 1
        shown += 1
    # read past what is shown too: a secret whose first parts are the last thing shown
    read = lines[: shown + _LONGEST_WRAP]
    notes = _notes(read, ahead=max(0, len(read) - shown - _LOOK_BACK))
    out, left = [], limit
    for line, note in zip(lines[:shown], notes):
        clean = note or publishable(line)
        # cut where it must be, else as written: the spaces of code and of lists count
        fits = bool(note) or len(clean) <= left
        out.append(clean if fits else publishable(line, limit=left))
        left -= len(line) + 1
    if shown < len(lines):
        out.append("\u2026")
    return "\n".join(out)


def publishable_line(value, *, limit: int | None = None) -> str:
    """Text that was squeezed onto one line, as :func:`publishable`, also judged without
    the markdown it still carries: "**password:** x", or a list's marks between words;
    and a secret that a line break cut, whose parts a space now separates.

    >>> publishable_line("merge `a_b` - then **ship**")
    'merge `a_b` - then **ship**'
    """
    text = withhold_blocks(value)
    return squeezed_note(text) or publishable(text, limit=limit)


@lru_cache(maxsize=4096)
def squeezed_note(text: str) -> str:
    """The sanitiser's note for a text that was squeezed onto one line and shows a secret,
    as :func:`publishable_line` judges it, else ``""``.

    >>> squeezed_note("merge `a_b` - then **ship**")
    ''
    """
    read = _as_read(text)
    ways = [read, text]
    for marked in (read, _without_codes(text)):
        listed = marked
        for _ in range(_MARKS_IN_A_ROW):
            listed = _LISTS_A_WORD.sub(" ", listed)
        ways += [marked, _SHELL_STRING.sub("", listed)]
    for given in dict.fromkeys(ways):  # each, as in _notes
        bare = [_squeezed(given, marks) for marks in (_MARKS, _FEWER_MARKS)]
        ways = list(dict.fromkeys((given, *bare)))
        for judged in (_note, _glued_words):
            if note := next(filter(None, map(judged, ways)), ""):
                return note
        if note := _squeezed_table(given) or _squeezed_heading(given):
            return note
    return ""


#: A heading's marks, and how many words after them may name a secret and hold it.
_HEADING = re.compile(r"(?:^|(?<=\s))#{1,6}\s")
_HEADING_WORDS = 10


def _squeezed_heading(text: str) -> str:
    """The note of a secret that stood under a heading that names it, else ``""``."""
    for found in _HEADING.finditer(text) if "#" in text else ():
        label: list[str] = []
        near = text[found.end() : found.end() + 400]
        for said in near.split(None, _HEADING_WORDS)[:_HEADING_WORDS]:
            word = _unmarked(said).strip("-+>#:")
            if not _is_opaque(word):
                label += [word] if word else []
                continue
            named = " ".join(label)
            if named and _is_a_label(named) and (note := _note(f"{named}: {word}")):
                return note
            label.append(word)
    return ""


#: The line under a table's header, on one line with the rest of the table.
_SQUEEZED_RULE = re.compile(r"\|?(?:\s*:?-{2,}:?\s*\|)+(?:\s*:?-{2,}:?(?=\s|$))?")


#: The same with one dash a column, with bars at its ends or none: a row of a table may
#: read so too, so it is looked for by itself, after the others.
_SQUEEZED_SHORT_RULE = re.compile(
    r"\|(?:\s*:?-:?\s*\|)+|(?<=\s):?-:?(?:\s*\|\s*:?-:?)+(?=\s)"
)


def _squeezed_table(text: str) -> str:
    """The note of a secret in a table that was squeezed onto one line, else ``""``: each
    cell is read after its column's head, and after the cell before it. Where the rows
    cannot be told apart any more (no bar at their ends), after every column's head."""
    if "|" not in text:
        return ""
    text = " ".join(text.split())
    rules = list(_SQUEEZED_RULE.finditer(text)) if "--" in text else []
    if note := _table_note(text, rules):
        return note
    short = list(islice(_SQUEEZED_SHORT_RULE.finditer(text), _MOST_SHORT_RULES))
    if not short:
        return ""
    # the first of each table: one alone, then with the rules that are told for sure
    both = sorted([*rules, *short], key=lambda rule: rule.start())
    return _table_note(text, short[:1]) or _table_note(text, both)


#: How many rows of single dashes are read as the rule under a table's header.
_MOST_SHORT_RULES = 40


def _table_note(text: str, rules: list[re.Match]) -> str:
    """:func:`_squeezed_table`, the rules under its tables' headers told."""
    for at, rule in enumerate(rules):
        above = text[rules[at - 1].end() if at else 0 : rule.start()].rstrip(" |")
        end = rules[at + 1].start() if at + 1 < len(rules) else len(text)
        columns = len(re.findall(r"-+", rule[0]))
        heads = [_unmarked(cell) for cell in above.split("|")][-columns:]
        cells = [_unmarked(cell) for cell in text[rule.end() : end].split("|")]
        by_row = len(cells) > columns and not any(cells[:: columns + 1])
        labels = [n for n, head in enumerate(heads) if head and _is_a_label(head)]
        under = [cells[1 + n :: columns + 1] for n in labels] if by_row else [cells]
        # any label will do to judge a value by, so each cell is read once
        said = [
            f"{heads[n]}: {x}" for n in labels[:1] for one in under for x in _values(one)
        ]
        beside = pairwise(cells)
        said += [f"{one}: {two}" for one, two in beside if one and any(_values([two]))]
        if note := next(filter(None, map(_note, said)), ""):
            return note
    return ""


#: An issue of a repository, or a file in a folder: no secret, whatever digits it has.
_A_REFERENCE = re.compile(r"[\w.-]+/[\w.-]+#\d{1,6}|(?:[\w.-]+/)+[\w-]+\.[a-z]{1,4}")


def _values(cells: Iterable[str]) -> Iterator[str]:
    """What of ``cells`` may be a secret's value: each cell, and each of its words."""
    for cell in cells:
        words = (w for w in cell.split() if not _A_REFERENCE.fullmatch(w))
        for said in dict.fromkeys((cell, *words)):
            if len(said) >= _SHORTEST_CUT and re.search(r"\d", said):
                yield said


def _is_a_label(head: str) -> bool:
    return bool(_note(f"{head}: {_LIKE_A_SECRET}"))


#: What the sanitiser withholds after any label of a secret.
_LIKE_A_SECRET = "a1b2c3d4" * 3


def shown_line(value, *, limit: int | None = None) -> str:
    """What a session said, as it came, for a place that shows one line of at most
    ``limit`` characters: the one entry for it. Judged while its lines are together, then
    as the one line it becomes, then cut where no secret is cut. A caller that splits,
    squeezes or cuts a text before it is judged can hide what makes a secret one.

    >>> shown_line("merge the first one\\nthen the second", limit=20)
    'merge the first …'
    >>> shown_line("one\\n  two"), shown_line(None)
    ('one two', '')
    """
    text = withhold_blocks(value)
    if limit is not None:
        text = _first_of(text, limit + _READ_ON)
    lines = text.splitlines()
    notes, one = [""] * len(lines), ""
    for ways in _readings(lines):
        # a note in place of a secret's first lines may hide what the rest of it is: so
        # the line is judged with fewer of them first
        notes = _squeezed_too(_noted(notes, ways), lines)
        one = " ".join(" ".join(note or x for note, x in zip(notes, lines)).split())
        if note := squeezed_note(one):
            return note
    if limit is None or len(one) <= limit:
        return publishable(one)
    cut = cut_short(one, limit)
    # without the word the cut fell in, unless that is most of it and no secret
    shown = publishable(cut)
    last = cut.rsplit(None, 1)[-1]
    if len(shown) > limit // 2 or not _LONG_NAME.fullmatch(last):
        return shown
    return _html.unescape(_Sanitizer().text(cut))


#: A long word that is cut and still shown: a link, letters alone, a branch's name.
_LONG_NAME = re.compile(r"\S*://\S*|[^\W\d_]+\u2026?|[a-z]+(?:[-_/][a-z]*)*\u2026?")

#: How far past what a line shows of a text the text is judged.
_READ_ON = 2000


def _first_of(text: str, wanted: int) -> str:
    """The beginning of ``text``, at least ``wanted`` characters once it is squeezed: up to
    the end of a word that is no secret's first part, then an ellipsis for the rest."""
    read = wanted
    while read < len(text) and len(" ".join(text[:read].split())) < wanted:
        read *= 2
    if read >= len(text):
        return text
    # a word is read to its end, for what gives it away may stand there
    word = _REST_OF_A_WORD.match(text, read)
    return uncut(text[: word.end()].rstrip() + "\u2026")


#: The rest of a word, as far as one is read.
_REST_OF_A_WORD = re.compile(r"\S{0,20000}")


#: How far past a clip a text is read for a secret that the clip would cut.
_PAST_A_CLIP = 400


def cut_short(text: str, limit: int) -> str:
    """``text``, one line, at most ``limit`` characters. A secret the clip would cut leaves
    a first part that no sanitiser knows any more, so where one stands at the clip or soon
    after it, the clip ends before the word it begins at (#788). One that the clip leaves
    whole stays, for the sanitiser to withhold.

    >>> cut_short("merge the first one, then the second", 20)
    'merge the first one\u2026'
    >>> cut_short("short", 20)
    'short'
    """
    if len(text) <= limit:
        return text
    shown = text[: limit - 1].rstrip()
    window = text[: limit + _PAST_A_CLIP]
    if squeezed_note(window) and not squeezed_note(shown.rpartition(" ")[0]):
        # no further than the first secret there: behind a second one, where the first
        # begins would not be seen (#801)
        ends = (at.end() for at in re.finditer(r"\S+", window) if at.end() >= limit - 1)
        window = next((w for n in ends if squeezed_note(w := window[:n])), window)
        words = shown.split(" ")
        keep = len(words) - 1
        while keep and not squeezed_note(window[len(" ".join(words[:keep])) :].strip()):
            keep -= 1
        shown = " ".join(words[:keep])
    return shown + "\u2026"


#: A sentence's end inside a clip window: where a clip would rather stop.
_SENTENCE_END = re.compile(r"[.!?](?=\s+[A-Z0-9\[(\"'`*_#-])")


def _clip(text: str, limit: int) -> str:
    """``text`` on one line, at most ``limit`` characters, ending on a whole sentence.

    A clip that stops mid-sentence is read aloud as if the sentence ended there (a recap
    is often spoken). So it stops after the last full sentence in the window, when that
    keeps at least half of it, and otherwise after the last whole word. The ellipsis says
    something was left out either way.

    >>> _clip('Merged the fix. Then the release went out to everyone.', 30)
    'Merged the fix. …'
    >>> _clip('one two three four', 12)
    'one two…'
    >>> _clip('short', 10)
    'short'

    "e.g. the" is not a sentence's end, and a long last word (a URL) is cut hard rather
    than dropped when dropping it would lose more than half the window:

    >>> _clip('Use e.g. the long form of everything here please', 20)
    'Use e.g. the long…'
    >>> _clip('see https://example.com/a/very/long/path/indeed', 20)
    'see https://example…'
    """
    if limit < 1:
        raise ValueError(
            f"a clip's limit is a positive number of characters, not {limit}"
        )
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    window = text[: limit - 1]
    half = (limit - 1) // 2
    ends = [m.end() for m in _SENTENCE_END.finditer(window)]
    if ends and ends[-1] >= half:
        return window[: ends[-1]] + (" …" if limit - ends[-1] >= 2 else "…")
    whole = text[limit - 1] == " " or " " not in window  # the window ends on a word
    cut = window if whole else window.rsplit(" ", 1)[0]
    if len(cut) < half:  # one long word (a URL, a path) would take the line with it
        cut = window
    return cut.rstrip() + "…"


def uncut(text) -> str:
    """``text`` without its last word, when an earlier clip may have cut that word.

    Some text is clipped before it reaches a sanitiser: a tool call's argument is, in
    :func:`crowsnest.activity.describe_tool`. A token or a home path cut there is a shape
    the sanitiser no longer recognises, so publishing the cut word publishes most of the
    secret. A text ending in an ellipsis therefore loses the word the ellipsis ends, and
    any parts of a secret right before it (:func:`crowsnest.egress.before_a_cut`); the
    ellipsis stays, to say something was left out.

    >>> uncut('Bash: use ghp_AAAAAAAA…'), uncut('Read: notes.md')
    ('Bash: use …', 'Read: notes.md')
    """
    text = str(text or "")
    said = text.rstrip()
    if not said.endswith("…"):
        return text
    word = said.rsplit(None, 1)[-1]
    at = len(said) - len(word)
    return text[: at if word == "…" else before_a_cut(text, at)] + "…"


def live_row(row: Mapping, *, text_limit: int = LIVE_TEXT_LIMIT) -> dict:
    """One session's entry in ``live/roster``: :data:`LIVE_FIELDS`, each sanitised.

    ``row`` is a roster row (:meth:`crowsnest.registry.LiveSession.as_dict`, with an
    ``activity`` when its tail was read). ``since`` is when the registry says the session
    entered its status, ``''`` when it does not say.
    """
    act = row.get("activity")
    act = act if isinstance(act, Mapping) else {}
    flight = act.get("in_flight") or ()
    flight = [flight] if isinstance(flight, str) else list(flight)
    return {
        "address": publishable(_address(row)),
        "status": publishable(row.get("status") or ""),
        "since": _said.from_epoch(row.get("status_since")),
        "waiting_for": publishable_line(row.get("waiting_for") or "", limit=text_limit),
        "in_flight": [
            publishable_line(uncut(call), limit=text_limit)
            for call in flight[:LIVE_IN_FLIGHT]
        ],
    }


def live_roster(
    rows: Iterable[Mapping], *, as_of: str, text_limit: int = LIVE_TEXT_LIMIT
) -> dict:
    """The ``live/roster`` document for ``rows``, stamped ``as_of`` (an ISO instant).

    ``as_of`` is when the rows were read, taken *before* reading them, so the document
    never claims to be fresher than what it holds.
    """
    return {
        "as_of": as_of,
        "sessions": [live_row(row, text_limit=text_limit) for row in rows],
    }


def reads_in_flight(status: str) -> bool:
    """Whether a session in ``status`` has its tail read for the call in flight.

    >>> reads_in_flight('busy'), reads_in_flight('idle')
    (True, False)
    """
    return status in _IN_FLIGHT_STATUSES


def _at(value) -> str:
    """When, as a reader anywhere can take it: ``2026-09-15 14:02 UTC``, a bare date, or
    ``at an unknown time``. Never an age: a recap is read long after it is written, and an
    age frozen into its text would read younger every minute.

    >>> _at('2026-09-15T14:02:31.000Z'), _at('2026-09-15'), _at('')
    ('2026-09-15 14:02 UTC', '2026-09-15', 'at an unknown time')
    """
    found = _said.parse(value)
    if isinstance(found, datetime):
        return found.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if isinstance(found, date):
        return found.isoformat()
    return "at an unknown time"


def recap_lines(
    session: Mapping,
    activity: Mapping,
    digest: Mapping | None,
    *,
    text_limit: int = RECAP_TEXT_LIMIT,
) -> list[str]:
    """Five sanitised lines about one session, each item with the time of its own source.

    ``session`` is the registry record (:meth:`crowsnest.registry.LiveSession.as_dict`),
    ``activity`` what :func:`crowsnest.activity.read_activity` read of its tail (as a dict),
    and ``digest`` openloops' digest of it (:func:`openloops.tools.show`), or ``None``.
    The lines, in order: status; what it was asked last; what it said last; what is in
    flight or what it asks; the digest.

    >>> lines = recap_lines({'label': 'fixer', 'status': 'idle', 'status_since': 0},
    ...                     {'last_assistant_text': 'Shipped.',
    ...                      'last_text_at': '2026-01-01T09:30:00Z'}, None)
    >>> len(lines), lines[2]
    (5, 'said 2026-01-01 09:30 UTC: Shipped.')
    """
    since = _said.from_epoch(session.get("status_since"))
    status = shown_status(session.get("status") or "") or "unknown"
    head = f"{_address(session)}: {status} since {_at(since)}"
    if session.get("waiting_for"):
        head += f", waiting for {session['waiting_for']}"

    # Every quoted text loses a word an upstream clip may have cut (`uncut`) before the
    # line is sanitised: a tool call's argument always arrives clipped.
    def quoted(tag: str, text, at) -> str:
        text = uncut(text).strip()
        if not text:
            return f"{tag}: nothing in the transcript's tail"
        return f"{tag} {_at(at)}: {text}"

    flight = list(activity.get("in_flight") or ())
    if flight:
        more = f" (and {len(flight) - 1} more)" if len(flight) > 1 else ""
        call = uncut(flight[0])
        doing = f"running since {_at(activity.get('last_event_at'))}: {call}{more}"
    elif activity.get("pending_question"):
        doing = f"asks: {uncut(activity['pending_question'])}"
    else:
        doing = "nothing in flight"

    if digest:
        title = digest.get("ai_title") or digest.get("title") or "untitled"
        state = digest.get("state") or "no state"
        told = (
            f"digest, as of the turn of {_at(digest.get('last_turn'))}: {state} · {title}"
        )
    else:
        told = "digest: openloops has not digested this session yet"

    lines = [
        head,
        quoted("asked", activity.get("last_user_prompt"), activity.get("last_prompt_at")),
        quoted("said", activity.get("last_assistant_text"), activity.get("last_text_at")),
        doing,
        told,
    ]
    return [publishable_line(line, limit=text_limit) for line in lines]
