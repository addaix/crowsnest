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
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timezone

from openloops.dashboard import Sanitizer as _Sanitizer

from crowsnest import said as _said
from crowsnest.egress import Sanitizer as _CutSafeSanitizer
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
    clean = _html.unescape(_CutSafeSanitizer().text(value))
    if limit is None:
        return clean
    clipped = _clip(clean, limit)
    return clipped if clipped == clean else _html.unescape(_Sanitizer().text(clipped))


#: The three shapes openloops' ``private_key_block`` knows: PEM, PGP and ssh.com's SSH2.
_KEY_BLOCK = re.compile(
    r"-{4,5} ?BEGIN [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY[A-Z0-9 ]*-{4,5}"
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
    return _KEY_BLOCK.sub(_BLOCK_NOTE, str(text or ""))


#: How the sanitiser's note begins where it withheld a text.
_WITHHELD = "[withheld"


#: The marks a line may carry around a secret or its label: emphasis, code, a table's bars.
_INLINE_MARKS = re.compile(r"[`*|]+")

#: What a line may open with before its words: a bullet, a number, a quote, a heading.
_LEAD_MARKS = re.compile(r"^(?:\s*(?:[-+*\u2022>]|\d{1,3}[.)]|(#+))\s+)+")

#: How many lines back a label may stand from its value.
_LOOK_BACK = 3


def _unmarked(line: str) -> str:
    """``line`` without its markdown, to be judged and never shown; a heading reads as a
    label. A line of marks alone (a code fence, a rule) is ``""``.

    >>> _unmarked("> - `abc`"), _unmarked("## Old key"), _unmarked("```text"), _unmarked("---")
    ('abc', 'Old key:', '', '')
    """
    if re.match(r"\s*(?:```|~~~)", line):
        return ""
    lead = _LEAD_MARKS.match(line)
    text = line[lead.end() :] if lead else line
    if text.strip().startswith("|"):  # a table's row: its first cell names the next
        text = ": ".join(cell.strip() for cell in text.strip(" |").split("|"))
    text = " ".join(_INLINE_MARKS.sub(" ", text).split())
    if not re.search(r"\w|[:=]", text):
        return ""
    return f"{text}:" if lead and lead[1] and text[-1] not in ":=" else text


def _is_opaque(text: str) -> bool:
    """Whether ``text`` is one word no person would write: what follows a withheld line is
    then the rest of the secret, wrapped.

    >>> _is_opaque("x7Kq9" + "Zp2Lm4"), _is_opaque("yesterday"), _is_opaque("is old")
    (True, False, False)
    """
    return bool(
        re.fullmatch(r"\S{6,}", text)
        and re.search(r"[A-Za-z]", text)
        and re.search(r"\d", text)
    )


def publishable_lines(value, limit: int) -> str:
    """``value`` sanitised line by line (:func:`publishable`), its line breaks kept,
    clipped at about ``limit`` characters.

    A line is also judged without its markdown, and read after the lines before it (up to
    :data:`_LOOK_BACK`): "the password:", then the password, in a code fence or a list or
    not, is withheld, and so is the rest of a secret that was wrapped.

    >>> publishable_lines("Two things:\\n\\n- one\\n- two", 200)
    'Two things:\\n\\n- one\\n- two'
    >>> publishable_lines("first\\nsecond\\nthird", 8)
    'first\\ns\u2026\\n\u2026'
    """

    def note(text: str) -> str:
        """The sanitiser's note when it withholds ``text``, else ``""``."""
        shown = publishable(text)
        return shown if shown.startswith(_WITHHELD) else ""

    def beside(line: str) -> str:
        """The note a line earns from its bare words or from the lines before it."""
        bare = _unmarked(line)
        if not bare:
            return ""
        if held and _is_opaque(bare):
            return held
        found = note(bare) if bare != line.strip() else ""
        # the lines above, whole: a pattern found in none of it is in no part of it
        near = before if not found and note(" ".join([*before, bare])) else []
        for start in range(len(near) - 1, -1, -1):
            above = " ".join(near[start:])
            found = found or ("" if note(above) else note(f"{above} {bare}"))
        for label in before[:-1]:  # a label further up, whatever stands between
            if not found and label[-1] in ":=" and not note(label):
                found = note(f"{label} {bare}")
        return found

    out: list[str] = []
    before: list[str] = []  # the bare words of the lines just above, the nearest last
    held = ""  # the note, when the line just above was withheld as a secret
    left = limit
    for line in withhold_blocks(value).splitlines():
        if left <= 0:
            out.append("\u2026")
            break
        shown = publishable(line, limit=left) if line.strip() else ""
        found = shown if shown.startswith(_WITHHELD) and _WITHHELD not in line else ""
        if shown and not found:
            found = beside(line)
            shown = found or shown
        out.append(shown)
        bare = _unmarked(line.replace(_BLOCK_NOTE, ""))
        if bare:
            before, held = [*before, bare][-_LOOK_BACK:], found
        left -= len(line) + 1
    return "\n".join(out)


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


#: What an earlier clip leaves at the end of a text: the word it cut, then its ellipsis.
_CUT_WORD = re.compile(r"\S*…\s*$")


def uncut(text) -> str:
    """``text`` without its last word, when an earlier clip may have cut that word.

    Some text is clipped before it reaches a sanitiser: a tool call's argument is, in
    :func:`crowsnest.activity.describe_tool`. A token or a home path cut there is a shape
    the sanitiser no longer recognises, so publishing the cut word publishes most of the
    secret. A text ending in an ellipsis therefore loses the word the ellipsis ends; the
    ellipsis stays, to say something was left out.

    >>> uncut('Bash: use ghp_AAAAAAAA…'), uncut('Read: notes.md')
    ('Bash: use …', 'Read: notes.md')
    """
    text = str(text or "")
    return _CUT_WORD.sub("…", text) if text.rstrip().endswith("…") else text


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
        "waiting_for": publishable(row.get("waiting_for") or "", limit=text_limit),
        "in_flight": [
            publishable(uncut(call), limit=text_limit) for call in flight[:LIVE_IN_FLIGHT]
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
    return [publishable(line, limit=text_limit) for line in lines]
