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
scrubs. A clip always cuts the last word it kept, so that is the only word that can be a
fragment. The price is that a word a person wrote before an ellipsis of their own is lost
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
    return _CUT_WORD.sub("…", text) if "…" in text else text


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
