"""The page's sanitiser, made safe against text that an earlier clip has already cut (#83).

Several clips run on a row's text *before* the page sees it: a tool call's argument is cut
to 80 characters (:func:`crowsnest.activity.describe_tool`), a roster row's prompt and last
words to 240 (:func:`crowsnest.tools._clip`), a reason to 200, and the page cuts its own
tile lines and raw asks. Each cut keeps a prefix and appends an ellipsis, and a credential
or home path cut that way is a shape no pattern in :mod:`openloops.egress` recognises:
``ghp_AAAA…`` goes through :meth:`openloops.dashboard.Sanitizer.text` untouched.

The rows are not changed: their clipped text is attention's material, so cutting it
differently would resurface every item it touches. Instead the one choke point everything
reaches the page through, :class:`Sanitizer`, drops each word an ellipsis ends before it
scrubs, and with it the words right before that may be the first parts of the same secret,
wrapped before the clip (:func:`before_a_cut`). The price is that a word a person wrote before an ellipsis of their own is lost
too; a published line saying ``Let me think…`` reads ``Let me …``, which loses nothing
anyone acts on.

Not for text that this module's callers clip *after* sanitising (:func:`crowsnest.live.publishable`
does): its own ellipsis follows an already-clean word, and dropping that word would eat
every clipped line.
"""

from __future__ import annotations

import re
from typing import Any

from openloops.dashboard import Sanitizer as _Sanitizer

#: Half of a character that UTF-16 writes in two.
_HALF_PAIR = re.compile("[\ud800-\udfff]")

#: A word goes whole with its cut end: a credential or a path has no space in it.
_WORD = re.compile(r"\S+")

#: A word that may be a part of a secret: it mixes letters and digits, goes back and forth
#: between small letters and capitals, or is very long.
_PART = re.compile(
    r"(?=\S{6,}\Z)(?=\S*[0-9])(?=\S*[A-Za-z])\S+"
    r"|(?=\S{6,}\Z)(?:\S*?[a-z][A-Z]){2}\S*"
    r"|[\w+/=.-]{16,}"
)

#: A word like that which is none: a link, a file, an issue of a repository, a version, a
#: date, and small letters in short words, the last maybe a number (``issue-1234``).
_NO_PART = re.compile(
    r"\S*://\S*|\S{0,60}\.[a-z]{1,5}\d?|[\w.-]+/[\w.-]+#\d{1,6}|v?\d{1,5}(?:\.\d{1,5})+"
    r"|\d{4}-\d\d-\d\d(?:T[\d:.]+Z?)?|(?:[a-z]{1,15}[-_/.])*(?:[a-z]{1,15}|\d{1,6})"
)

#: How a token that says its kind begins: the first part of one, whatever follows.
_BEGINS = re.compile(
    r"(?:gh[pousr]_|github_pat_|glpat-|npm_|pypi-|hf_|xox[a-z]-|sk-|AKIA|AIza|eyJ)\S{3,}"
)

#: What stands beside a part, or between two of them, and is of neither: a quote's mark, a
#: bullet, a table's bar, a string's quotes and its plus sign.
_BESIDE = "`'\"*>|#\\,;()[]"
_BETWEEN = re.compile(r"[-+=:~_.\u2022%]{0,3}|\d{1,3}[.):]?")

#: The most marks between two parts.
_MOST_BETWEEN = 4

#: How many parts of one secret are looked for before a cut.
_MOST_PARTS = 8


def before_a_cut(text: str, at: int) -> int:
    """Where to end ``text`` when the word at ``at`` was cut: before the parts of a secret
    that a line break had set apart from it, where any stand there.

    >>> text = "use ghp_x7Kq9Zp2Lm4 Bn8Vc3Xz6Qw1…"
    >>> text[: before_a_cut(text, text.rindex(" ") + 1)]
    'use '
    >>> before_a_cut("merge the first on…", 16)
    16
    """
    cut = text[at : at + 40].split("\u2026")[0].strip(_BESIDE)
    small = "://" in cut or cut == cut.lower()  # `J9.ey` is no file of its own
    if len(cut) >= 8 and small and _NO_PART.fullmatch(cut):
        return at  # the word that was cut is no secret's
    here, parts, between = at, 0, 0
    while parts < _MOST_PARTS and between <= _MOST_BETWEEN:
        above = text[max(0, here - 2000) : here].rstrip()
        if not above or above[-1] == "\u2026":
            break
        word = above.rsplit(None, 1)[-1]
        here -= len(text[max(0, here - 2000) : here]) - (len(above) - len(word))
        bare = word.strip(_BESIDE)
        if _BETWEEN.fullmatch(bare):
            between += 1
        elif _BEGINS.fullmatch(bare) or (
            _PART.fullmatch(bare) and not _NO_PART.fullmatch(bare)
        ):
            at, parts, between = here, parts + 1, 0
        else:
            break
    return at


def drop_cut_words(text: Any) -> str:
    """``text`` without any word that an ellipsis ends; each ellipsis stays.

    >>> drop_cut_words('Bash: use ghp_AAAAAAAA…')
    'Bash: use …'
    >>> drop_cut_words('Bash: use ghp_AAAAAAAA…; Read: /Users/an…')
    'Bash: use …; Read: …'
    >>> drop_cut_words('Read: notes.md')
    'Read: notes.md'

    Half of a character's pair cannot be written as UTF-8 and would cost the whole page: it
    becomes the mark for a character that could not be read.

    >>> drop_cut_words('a' + chr(0xD800) + 'b') == 'a' + chr(0xFFFD) + 'b'
    True
    """
    text = "" if text is None else str(text)
    if _HALF_PAIR.search(text):
        text = _HALF_PAIR.sub("\ufffd", text)
    if "…" not in text:
        return text
    out, done = [], 0
    for word in _WORD.finditer(text):
        if "\u2026" not in word[0]:
            continue
        start = word.start()
        if word[0][0] != "\u2026":  # an ellipsis by itself ends no word
            start = max(done, before_a_cut(text, start))
        out.append(text[done:start])
        done = word.start() + word[0].rindex("\u2026")
    return "".join(out) + text[done:]


class Sanitizer(_Sanitizer):
    """:class:`openloops.dashboard.Sanitizer` that first drops the word an ellipsis ends.

    >>> Sanitizer().text('see ghp_' + 'A' * 20 + '…')
    'see …'
    >>> Sanitizer().text('a < b')
    'a &lt; b'
    """

    def text(self, value: Any) -> str:
        """One field, safe to place in the document."""
        return super().text(drop_cut_words(value))
