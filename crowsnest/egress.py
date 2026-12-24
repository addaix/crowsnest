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

#: A word and the ellipsis a clip left on it. ``\S`` takes a whole credential or path, so
#: the secret goes with its cut end; ``…`` is the one character every clip appends.
_CUT_WORD = re.compile(r"\S*…")


#: A word that may be a part of a secret: it mixes letters and digits, or is very long. A
#: link and a file's name are words.
_PART = re.compile(
    r"(?=\S{6,}\Z)(?=\S*[0-9])(?=\S*[A-Za-z])(?!\S*://)(?!\S*\.\w{1,5}\Z)\S+"
    r"|[\w+/=.-]{16,}(?<!\.[a-z]{2})(?<!\.[a-z]{3})"
)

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
    for _ in range(_MOST_PARTS):
        above = text[max(0, at - 2000) : at].rstrip()
        word = re.search(r"\S+\Z", above)
        if not word or not _PART.fullmatch(word[0]):
            break
        at -= len(text[max(0, at - 2000) : at]) - word.start()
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
    for cut in _CUT_WORD.finditer(text):
        start = cut.start()
        if len(cut[0]) > 1:  # an ellipsis by itself ends no word
            start = max(done, before_a_cut(text, start))
        out.append(text[done:start])
        done = cut.end() - 1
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
