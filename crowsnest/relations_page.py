"""The relations graph as a page: one self-contained file, three lenses over one document.

:mod:`crowsnest.relations` says what relates to what, as data. This module is the half a
person looks at: it puts that document into a page that opens on what waits on that
person (the inbox) and lets everything else be reached from there.

**Three lenses, one document.** The *inbox* lists what waits on the person: the sessions
that ask something of them, most pressing first, and the answers to their own questions
they have not read (:func:`inbox_answers`). The *map* draws the nodes and links; the
*board* gives one card per place (a repository or a folder). They are three readings of the same
nodes-and-links document, so they never disagree, and a view that cannot be read as a
picture (a small screen, a screen reader) has the same content as a list.

**What the map opens on.** An overview: every live session as a small mark, boxed by
the place it works on (its repository, else the repository its references are about,
else its folder), in alphabetical order so that a place stays where it was. The marks'
colours say which need the owner, which are working and which are done or quiet, so
where the asks are is read at a glance and no name is needed until a mark is tapped or
the view is zoomed. Five more views answer one question each (who waits on the owner is
the Inbox's *Asks*, not a view: #332): which sessions share a place (*Places*), who started whom (*Family*), who messaged whom (*Talk*), what
clusters around what (*Free*, the one force layout), and *Focus*, which puts any node in
the middle with what is linked to it around it. *Important*, *More* and *Everything*
set how much the views that select show. Derived links are drawn dotted and are off
until switched on.

**On a phone the map is a picture, not a trap.** Under 60rem the page is an ordinary
scrolling document: a layer over the map takes the touches, so a swipe that starts on it
scrolls the page and a tap is passed to the mark under it. *Expand* gives the map the
screen and the gestures (a history entry: Back leaves it). In a wide window the page fits
the window, cannot scroll, and the map takes gestures directly. The rule: the map takes a
gesture only where the page has none to lose. ``DESIGN.md`` at the repository root is
this page's design contract, and ``tests/test_relations_touch.py`` holds it to that with
real touch gestures in a browser.

**Reload asks before it reloads.** The control that shows the snapshot's time asks the
page's own address when the copy there was written (the ``Last-Modified`` its server
sends), and only that. A newer copy is loaded at the same view and place; when there is
none the page says so, with when the one shown was published and how often a new one
usually arrives, in place of reloading the same page and looking broken. Served over
http(s) it also asks once a minute while it is in view, and says when a newer snapshot is
ready. That request to itself is the only one the page makes on its own; a page made
with a console store reads that store (Approvals), and one made with the owner's phone
board (``pile=``) reads that board's pile for the count beside its link to the Pile app,
both on the same site.

**The contract** is the report's: one file, nothing fetched from anywhere else, every string
already sanitised where the document was made (the script only sets text). The drawing
library (Cytoscape.js, MIT, :data:`LIBRARY`) ships in the package and is inlined, with
its licence. Colours are the report's own tokens, light and dark.

``entry=`` is which lens the page opens on (:data:`ENTRIES`; the inbox when it is not
given), and ``nav=`` the links to the owner's other pages: both are the embedding's to
choose, so they are arguments and never read from a global.

>>> from crowsnest.relations import relations
>>> doc = relations([{'session_id': 'a1', 'label': 'parser', 'cwd': '/w/x', 'project': 'x'}])
>>> page = render_relations_page(doc, nav=[('Everything', '/all/')], entry='inbox')
>>> page.startswith('<!doctype html>'), '"entry": "inbox"' in page, 'href="/all/"' in page
(True, True, True)
>>> '<script src' in page or 'https://' in page.split('<script', 1)[0]
False
"""

from __future__ import annotations

import html as _html
import json
import re
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from openloops.dashboard import CSS as _CSS

from crowsnest.config import is_page_address

__all__ = [
    "ANSWERS_SHOWN",
    "DFLT_STALE_MINUTES",
    "ENTRIES",
    "KEPT_SHOWN",
    "LABELS_LIBRARY",
    "LIBRARY",
    "TOAST_LIBRARY",
    "inbox_answers",
    "moment",
    "render_relations_page",
]

#: The lens a page may open on. ``inbox`` is what waits on the owner. ``hybrid`` (the
#: first few asks above the map, which the inbox lists itself) and ``docket`` are former
#: names of it, still accepted so that a config file which holds one opens the inbox.
ENTRIES = ("inbox", "map", "hybrid", "docket", "board")

#: How much of one answer the page carries. The whole answer is in its session; the page
#: is read on a phone and holds every unread answer at once.
ANSWER_LIMIT = 3000

#: How much of one question the page carries.
QUESTION_LIMIT = 400

#: What a question's state may be on the page (:mod:`crowsnest.questions`); anything else
#: is sent as no state at all.
_STATES = ("answered", "partly", "elsewhere", "unanswered", "pending")

#: How many unread answers the page carries, the newest first. The count it shows is of
#: all of them; the older ones are in the full record the inbox links to.
ANSWERS_SHOWN = 50

#: How many labelled answers the page carries beside the unread ones: what the owner saved
#: or archived stays reachable from the inbox's label filters after it has been read.
KEPT_SHOWN = 100

#: The drawing library inlined into the page, and where its licence is kept.
LIBRARY = "cytoscape.min.js"

#: The label component (swipe rows, the row menu, the label logic) and the undo toast,
#: inlined like the drawing library; ``VENDORED.md`` beside them says where each is from.
LABELS_LIBRARY = "labelled-rows.iife.js"
TOAST_LIBRARY = "undo-toast.global.js"
TOAST_STYLES = "undo-toast.css"

#: After how many minutes the page says its document is stale. The page is rendered on a
#: schedule; one that has not been replaced in this long is not showing the present.
DFLT_STALE_MINUTES = 10

_DATA = Path(__file__).parent / "data" / "relations"

#: The colour and type tokens of the report's stylesheet (everything before its first
#: rule), so this page and the report are one palette, light and dark.
_TOKENS = _CSS.split("*{box-sizing", 1)[0]

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="referrer" content="no-referrer">
<title>{title}</title>
<style>{tokens}{css}{log_css}{toast_css}</style></head>
<body data-lens="map">
<header class="top">
<div class="bar"><span class="brand">{title}</span>
<div id="lenses" class="seg" role="group" aria-label="How to look at it"></div>
<button id="find-open" class="iconbtn" type="button" aria-label="Search">{icon_search}</button>
<button id="nav-open" class="iconbtn" type="button" aria-label="Other pages" aria-expanded="false"{nav_hidden}>{icon_menu}</button></div>
<nav id="nav" aria-label="Other pages">{nav}</nav>
</header>
<div class="under"><div id="boxes" class="picks boxes" role="group" aria-label="What to list" hidden></div>
<div id="pickbar" class="pickbar" role="toolbar" aria-label="What is selected" hidden></div>
<p id="pick-note" class="pick-note" role="status" hidden></p>
<p id="sentence" class="sentence" role="status"></p>
<button id="fresh" class="fresh" type="button"></button></div>
<main>
<section id="approvals" aria-label="{approvals}"></section>
<section id="lens-map" aria-label="Sessions">
<div class="stage">
<div id="strip" class="strip" role="group" aria-label="Show only the sessions that" hidden></div>
<div class="maphead"><button id="explore-close" class="iconbtn" type="button" aria-label="Close the map" hidden>{icon_x}</button>
<button id="only-chip" class="tool only-chip" type="button" hidden></button>
<div id="forms" class="formsbox"></div>
<div id="views" class="picks" role="group" aria-label="View"></div>
<button id="zoom-out" class="iconbtn" type="button" aria-label="Zoom out" hidden>{icon_minus}</button>
<button id="zoom-in" class="iconbtn" type="button" aria-label="Zoom in" hidden>{icon_plus}</button>
<button id="fit" class="tool" type="button" hidden>Fit</button>
<button id="layers-open" class="iconbtn" type="button" aria-label="Layers and key">{icon_layers}</button></div>
<section id="board" aria-label="Board"></section>
<p id="view-note" hidden></p>
<div class="mapbox"><div id="cy" role="img" aria-label="The sessions and what they relate to. The inbox and the board list the same sessions."></div>
<div id="touch" class="touch"></div><p id="map-empty" hidden></p>
<button id="explore" class="tool expand" type="button">{icon_expand}Expand</button></div>
<div id="rest" class="rest" hidden></div>
</div></section>
<section id="inbox" aria-label="Inbox"></section>
<section id="log" aria-label="Log"></section>
</main>
<footer id="foot" class="foot"></footer>
<div id="backdrop" class="backdrop" hidden></div>
<aside id="sheet" aria-label="Details" hidden><button id="sheet-close" class="iconbtn shut" type="button" aria-label="Close">{icon_x}</button><div id="sheet-body"></div></aside>
<aside id="layers" aria-label="Layers and key" hidden><button id="layers-close" class="iconbtn shut" type="button" aria-label="Close">{icon_x}</button><div id="layers-body"></div></aside>
<div id="find-shade" class="find-shade" hidden></div>
<div id="finder" class="finder" role="dialog" aria-modal="true" aria-label="Search" hidden>
<div class="finder-bar"><button id="find-close" class="iconbtn" type="button" aria-label="Close search">{icon_back}</button>
<input id="find-q" class="find" type="search" autocomplete="off" autocapitalize="off" spellcheck="false" enterkeyhint="search" placeholder="a session, an id, what it said" aria-label="Search this page"></div>
<div id="find-chips" class="picks finder-chips" role="group" aria-label="Narrow the results" hidden></div>
<div id="find-list" class="finder-list"></div></div>
<script type="application/json" id="relations-data">{data}</script>
<script type="application/json" id="relations-config">{config}</script>
<script>{library}</script>{store}{pile_kit}
<script>{labels_library}</script>
<script>{toast_library}</script>
<script>{log}</script>
<script>{script}</script>
</body></html>
"""


#: How often the Pile place reads the board's events and receipts while it is shown.
DFLT_PILE_POLL_SECONDS = 60  # the count beside the link: a minute old at most


def _pile_kit() -> tuple[str, int]:
    """openloops' pile state as one ``<script>`` that defines ``cnPileKit`` (the names
    :func:`openloops.board.pile_kit` promises), and the board's event schema."""
    from openloops.board import pile_kit

    kit = pile_kit()
    if "</" in kit["script"]:  # it goes inside a <script> element as it is
        raise ValueError("openloops' pile kit holds '</': it cannot be inlined")
    names = ", ".join(f"{n}: {n}" for n in kit["names"])
    script = (
        f'\n<script>var cnPileKit = (function () {{ "use strict";\n{kit["script"]}\n'
        f"return {{ {names} }};\n}})();</script>"
    )
    return script, int(kit["schema"])


def _icon(*paths: str) -> str:
    """One inline icon (24 by 24, drawn with strokes): no icon font, nothing fetched."""
    drawn = "".join(f'<path d="{d}"/>' for d in paths)
    return f'<svg class="i" viewBox="0 0 24 24" aria-hidden="true">{drawn}</svg>'


#: The page's icons, from the standard vocabulary: a menu, search, close, layers
#: (sliders), expand. Every button that shows one alone carries its name as its ``aria-label``.
ICONS = {
    "icon_menu": _icon("M4 6h16", "M4 12h16", "M4 18h16"),
    "icon_back": _icon("M15 18l-6-6 6-6"),
    "icon_search": _icon("M11 4a7 7 0 1 0 0 14a7 7 0 0 0 0-14z", "M21 21l-4.3-4.3"),
    "icon_x": _icon("M18 6 6 18", "M6 6l12 12"),
    "icon_layers": _icon(
        "M21 4h-7",
        "M10 4H3",
        "M21 12h-9",
        "M8 12H3",
        "M21 20h-5",
        "M12 20H3",
        "M14 2v4",
        "M8 10v4",
        "M16 18v4",
    ),
    "icon_expand": _icon("M15 3h6v6", "M9 21H3v-6", "M21 3l-7 7", "M3 21l7-7"),
    "icon_plus": _icon("M12 5v14", "M5 12h14"),
    "icon_minus": _icon("M5 12h14"),
}


_HALF_PAIR = re.compile("[\ud800-\udfff]")


def _embedded(value) -> str:
    """``value`` as JSON that is safe inside a ``<script>`` element: no ``<`` survives, so
    no text can close the element or open a comment in it. Half of a character's pair,
    which cannot be written as UTF-8 and would cost the whole page, is written escaped.

    >>> _embedded('</b> \\ud800 é')
    '"\\\\u003c/b> \\\\ud800 é"'
    """
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    text = _HALF_PAIR.sub(lambda half: f"\\u{ord(half[0]):04x}", text)
    return text.replace("<", "\\u003c")


def _nav(nav: Sequence[Sequence[str]] | Mapping[str, str], current: str) -> str:
    """The links to the owner's other pages, the one named ``current`` marked as here."""
    items = list(nav.items()) if isinstance(nav, Mapping) else [tuple(i) for i in nav]
    out = []
    for label, href in items:
        # A page of one's own site or a web address; anything else is not a link.
        if not str(href).lower().startswith(("/", "./", "#", "http://", "https://")):
            continue
        here = ' aria-current="page"' if label == current else ""
        out.append(
            f'<a href="{_html.escape(str(href), quote=True)}" target="_top"{here}>'
            f"{_html.escape(str(label))}</a>"
        )
    return "".join(out)


def moment(text) -> float:
    """An ISO time in Unix seconds, 0 for one that cannot be read, so that a row with no
    readable time is listed last and never ahead of today's.

    >>> moment("1970-01-01T00:01:00Z"), moment("1970-01-01T00:01:00.5"), moment("soon")
    (60.0, 60.5, 0.0)
    """
    text = str(text or "").strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    # Python 3.10 reads a fraction of seconds only as 3 or 6 digits: pad it.
    text = re.sub(r"\.(\d{1,6})\d*", lambda m: "." + m.group(1).ljust(6, "0"), text)
    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        return 0.0
    if found.tzinfo is None:
        found = found.replace(tzinfo=timezone.utc)
    return found.timestamp()


def inbox_answers(
    questions: Sequence[Mapping],
    *,
    shown: int = ANSWERS_SHOWN,
    answer_limit: int = ANSWER_LIMIT,
    question_limit: int = QUESTION_LIMIT,
    labels: Mapping[str, Mapping] | None = None,
    kept: int = KEPT_SHOWN,
) -> dict:
    """The owner's unread answers, as the page's inbox lists them.

    ``questions`` are question rows that say what the owner's record holds of each
    (``unread``, ``probably_unread``, ``item``, ``rev``: :func:`crowsnest.report.question_marks`). The result
    is ``{"rows", "unread", "asked"}``: the ``shown`` newest unread ones, each with its
    question, its answer (the gist when there is one, and the words with their line
    breaks, up to ``answer_limit``), its session and when; how many are unread in all; and how many
    questions there are. Every string goes through the page's sanitiser, as every string
    of the relations document does.

    >>> found = inbox_answers([
    ...     {"question": "Why so slow?", "answer": "A low priority.", "state": "answered",
    ...      "label": "cn", "answered_at": "2026-11-28T13:31:00Z", "unread": True,
    ...      "item": "q:1", "rev": "r1"},
    ...     {"question": "Read already?", "answer": "Yes.", "state": "answered"}])
    >>> found["unread"], found["asked"], found["rows"][0]["q"], found["rows"][0]["who"]
    (1, 2, 'Why so slow?', 'cn')
    >>> many = [{"question": f"q{i}", "answered_at": f"2026-11-{i:02}", "unread": True}
    ...         for i in range(1, 8)]
    >>> few = inbox_answers(many, shown=2)
    >>> few["unread"], [row["q"] for row in few["rows"]]
    (7, ['q7', 'q6'])

    ``labels`` is what the owner labelled, by item id (:func:`crowsnest.labels.of_items`).
    An answer archived at its present revision is out of the unread list and the count;
    it and every other labelled answer, read or not, is carried too (the ``kept`` newest),
    with its ``labels`` and when they were set, so the inbox's label filters still find it.

    >>> marks = {"q:6": {"ids": ["archive/done"], "rev": "r6", "at": "2026-12-01T00:00:00Z"},
    ...          "q:1": {"ids": ["saved"], "rev": "r1", "at": "2026-12-01T00:00:00Z"}}
    >>> many = [{"question": f"q{i}", "answered_at": f"2026-11-{i:02}", "unread": i > 1,
    ...          "item": f"q:{i}", "rev": f"r{i}"} for i in range(1, 8)]
    >>> few = inbox_answers(many, shown=2, labels=marks)
    >>> few["unread"], [(row["q"], row.get("labels"), row.get("read", False)) for row in few["rows"]]
    (5, [('q7', None, False), ('q5', None, False), ('q6', ['archive/done'], False), ('q1', ['saved'], True)])

    The unread rows come first, the newest first; then the labelled ones.
    """
    from crowsnest import labels as _labels
    from crowsnest.live import publishable_lines, shown_line
    from crowsnest.relations import _session_id_of, _text, _web

    def when(row) -> float:
        """When the row was answered (else asked)."""
        return moment(row.get("answered_at") or row.get("asked_at"))

    asked = list(questions)
    # An answer the owner has probably not read (#233: nothing typed after it, and not
    # marked Seen), the same count as the questions register's head. A row that does not
    # say keeps the older reading: not marked.
    marks = labels or {}

    def held(row) -> list[str]:
        """The labels the row holds now: a hiding one lapses when the answer changed."""
        entry = marks.get(str(row.get("item") or ""))
        if not entry:
            return []
        return _labels.effective(
            entry,
            rev=str(row.get("rev") or ""),
            said_at=str(row.get("answered_at") or ""),
        )

    def is_unread(row) -> bool:
        return bool(row.get("probably_unread", row.get("unread")))

    newest = sorted(asked, key=when, reverse=True)
    unread = [r for r in newest if is_unread(r) and not _labels.hidden(held(r))]
    first = unread[: max(0, shown)]
    taken = {id(r) for r in first}
    # a deleted one is carried too: the page lists it under Deleted, where it is restored
    labelled = [r for r in newest if id(r) not in taken and held(r)][: max(0, kept)]

    def beginning(text) -> tuple[str, bool]:
        """Sanitised ``text`` with its line breaks, and whether it was cut to fit: at
        the end of a line or a sentence when that keeps half of it, else of a word."""
        text = str(text or "")
        clean = publishable_lines(text, 2 * answer_limit)
        if len(clean) <= answer_limit:
            return clean, clean.endswith("\u2026") and not text.rstrip().endswith(
                "\u2026"
            )
        window = clean[:answer_limit]
        stop = max(window.rfind("\n"), window.rfind(". ") + 1)
        if stop < answer_limit // 2:
            stop = window.rfind(" ")
        return window[: stop if stop > 0 else answer_limit].rstrip(), True

    rows = []
    for row in [*first, *labelled]:
        state = str(row.get("state") or "")
        state = state if state in _STATES else ""
        # The person said the answer shown is not this question's: none is shown, as on
        # the report, until another comes.
        refused = row.get("noted") == "pair"
        words, cut = ("", False) if refused else beginning(row.get("answer"))
        elsewhere = state == "elsewhere" and not refused
        rows.append(
            {
                "id": _text(row.get("item"), limit=80),
                "rev": _text(row.get("rev"), limit=80),
                "q": shown_line(
                    row.get("q_gist") or row.get("question"), limit=question_limit
                ),
                "gist": (
                    "" if refused else shown_line(row.get("a_gist"), limit=question_limit)
                ),
                "a": words,
                "cut": cut,
                "state": "unanswered" if refused else state,
                "who": _text(row.get("label"), limit=80),
                # the node of the session it was asked in, for the place it works in
                "node": _session_id_of(row) if row.get("session_id") else "",
                "asked": _text(row.get("asked_at"), limit=40),
                "answered": _text(row.get("answered_at"), limit=40),
                # where the answer is: the session that gave it, when that is another one
                "by": _text(row.get("answered_by"), limit=80) if elsewhere else "",
                "url": _web(row.get("answered_url") if elsewhere else None)
                or _web(row.get("session_url")),
            }
        )
        entry = marks.get(str(row.get("item") or ""))
        if (
            entry
        ):  # also when every label was taken off: the page must know it was, and when
            rows[-1]["labels"] = held(row)
            rows[-1]["labelled"] = _text(entry.get("at"), limit=40)
        if not is_unread(row):
            rows[-1]["read"] = True
    return {"rows": rows, "unread": len(unread), "asked": len(asked)}


def render_relations_page(
    doc: Mapping,
    *,
    title: str = "crowsnest",
    entry: str = "inbox",
    nav: Sequence[Sequence[str]] | Mapping[str, str] = (),
    current: str = "",
    stale_minutes: int = DFLT_STALE_MINUTES,
    every: float | None = None,
    answers: Mapping | None = None,
    questions_href: str = "",
    console=None,
    asks: Mapping[str, Mapping] | None = None,
    reference: str = "",
    pile: str = "",
    pile_app: str = "",
    logs: str = "",
    machine: str = "",
    machines: Sequence[Mapping] = (),
    copied_asks: Collection[str] = (),
) -> str:
    """``doc`` (:func:`crowsnest.relations.relations`'s document) as one self-contained
    HTML page.

    ``entry`` is the lens it opens on (:data:`ENTRIES`); a lens named in the page's
    address overrides it, so a link to a view reopens that view (on a page that opens on the
    inbox, one that names a view of the map and no lens means the map). ``nav`` is the links to
    show to other pages, as ``(label, href)`` pairs or a mapping, each opened in the top
    window (the page is usually framed); ``current`` is the label of this page among
    them. ``stale_minutes`` is when the page's "as of" turns into a warning, and
    ``every`` is how many seconds usually pass between two snapshots, when that is
    known: the page says it when asked for a newer snapshot and there is none.

    ``answers`` (:func:`inbox_answers`, whose strings are sanitised: pass nothing else)
    are the owner's unread answers, listed in the inbox under what the sessions ask; ``None`` leaves that lane out, which is not the
    same as an empty one ("nothing unread"). ``questions_href`` is the address of the
    full record of the owner's questions, linked under them.

    ``console`` is the page's console store (a :class:`crowsnest.report.ConsoleStore`, or
    the base address of one): given it, the page has a place named
    :data:`crowsnest.words.APPROVALS`, first among its lenses, that reads the store's
    ``intents`` while the page is open and lists the messages waiting for the owner's
    yes, each with Approve and Decline, and a count beside its name. Without it the page
    asks nothing of anyone and has no such place.

    ``asks`` says, by session node id, what the owner's record needs to label that
    session's ask: ``{"item", "rev", "said"}`` and, when it is labelled, ``"ids"`` and ``"at"``
    (:func:`crowsnest.tools.relations_page` builds it). Every inbox row can be labelled
    either way; with ``asks`` and a console store a label is written to the owner's
    record and reaches every device, without them it stays in the browser that set it.
    ``reference`` is the command that prints one item by its id (``crowsnest item``): a
    row's *Copy reference* ends with it, so whoever is handed the line knows where to look.

    ``pile`` is where the owner's phone board (openloops) is mounted on the same site,
    such as ``/api/openloops``: given it, the page's bar ends with Pile, a link to the
    Pile app (``pile_app``, default the page the board's app serves at ``<pile>/pile/``)
    that carries the way back to this page, with a plain count of the open captures, and
    search finds them. The count is read from the board's ``pile.json``, outbox and
    receipts by openloops' own script (:func:`openloops.board.pile_kit`), inlined, never a
    copy; the page writes nothing to the pile.

    ``machines`` are the other machines whose inboxes are on this page
    (:func:`crowsnest.inboxes.notices`: each its ``name``, ``as_of``, ``late_after`` in
    minutes and ``error``), and ``machine`` is this one's name. With any, every row of the
    inbox says which machine it is from, and a line above them names each machine that has
    not been heard from in time or whose inbox could not be read. With none, the page says
    nothing of machines.

    ``copied_asks`` are the asks (by node id) of sessions this machine has only as a synced
    copy of another's home. A copy leaves the page when its last push is old, which says
    nothing of the ask, so the page never says that one was cleared.
    """
    from crowsnest import labels as _labels
    from crowsnest.relations import _text
    from crowsnest.words import APPROVALS

    if entry not in ENTRIES:
        raise ValueError(f"entry must be one of {', '.join(ENTRIES)}, not {entry!r}")
    links = _nav(nav, current)
    config = {"entry": entry, "stale_minutes": int(stale_minutes)}
    if every and every > 0:
        config["every"] = round(float(every))
    if answers is not None:
        rows = [dict(row) for row in answers.get("rows") or ()]
        # a row carried for its label alone (read, or put away) is not an unread answer
        waiting = sum(
            1
            for row in rows
            if not row.get("read") and not _labels.hidden(row.get("labels") or ())
        )
        config["answers"] = {
            "rows": rows,
            "unread": max(int(answers.get("unread") or 0), waiting),
            "asked": int(answers.get("asked") or 0),
        }
        if elsewhere := answers.get("elsewhere"):
            config["answers"]["elsewhere"] = {
                _text(name, limit=80): int(left) for name, left in elsewhere.items()
            }
    if is_page_address(questions_href):
        config["questions_href"] = str(questions_href).strip()
    config["labels"] = {
        "scheme": _labels.SCHEME,
        "asks": {
            str(node): {
                "item": _text(entry.get("item"), limit=80),
                "rev": _text(entry.get("rev"), limit=80),
                "said": _text(entry.get("said"), limit=40),
                "ids": [str(i) for i in entry.get("ids") or () if _labels.is_label_id(i)],
                "at": _text(entry.get("at"), limit=40),
                # the machine whose file spoke for it, by the name `machines` has
                **({"on": _text(entry["on"], limit=80)} if entry.get("on") else {}),
            }
            for node, entry in (asks or {}).items()
        },
        "reference": _text(reference, limit=80),
        "no_record_at": _labels.NO_RECORD_AT,
        "max": _labels.MAX_LABELS,
    }
    if machines:
        config["machine"] = _text(machine, limit=80)
        config["machines"] = [
            {
                "name": _text(m.get("name"), limit=80),
                "as_of": _text(m.get("as_of"), limit=40),
                "late_after": int(m.get("late_after") or stale_minutes),
                "error": _text(m.get("error"), limit=160),
            }
            for m in machines
        ]
    if copied_asks:
        config["copied_asks"] = sorted(_text(i, limit=200) for i in copied_asks)
    if logs:
        from crowsnest.config import is_same_site_path
        from crowsnest.session_logs import name_of

        if not is_same_site_path(logs):
            raise ValueError(f"logs must be a path on this site, not {logs!r}")
        config["logs"] = {
            "href": logs.rstrip("/") + "/",
            "names": {
                n["id"]: name_of(n["data"].get("home") or "", n["id"].partition(":")[2])
                for n in doc["nodes"]
                if n["type"] == "session"
                and n["data"].get("machine", machine) in ("", machine)
            },
        }
    store = ""
    if console is not None:
        from crowsnest.report import HTTP_STORE_SCRIPT, ConsoleStore

        if isinstance(console, str):
            console = ConsoleStore(console)
        config["console"] = {"url": console.url, "poll": int(console.poll_seconds)}
        config["approvals"] = {
            key: APPROVALS[key]
            for key in ("label", "one", "many", "slug", "says", "empty")
        }
        store = f"\n<script>{HTTP_STORE_SCRIPT}</script>"
    kit = ""
    if pile:
        from crowsnest.config import is_same_site_path

        if not is_same_site_path(pile):
            raise ValueError(f"pile must be a path on this site, not {pile!r}")
        app = pile_app or pile.rstrip("/") + "/pile/"
        if not is_same_site_path(app):
            raise ValueError(f"pile_app must be a path on this site, not {app!r}")
        kit, schema = _pile_kit()
        config["pile"] = {
            "api": pile.rstrip("/"),
            "app": app,
            "schema": schema,
            "poll": DFLT_PILE_POLL_SECONDS,
        }
    return _PAGE.format(
        title=_html.escape(title),
        tokens=_TOKENS,
        css=(_DATA / "page.css").read_text(encoding="utf-8"),
        nav=links,
        nav_hidden="" if links else " hidden",
        data=_embedded(doc),
        config=json.dumps(config).replace("<", "\\u003c"),
        library=(_DATA / LIBRARY).read_text(encoding="utf-8"),
        labels_library=(_DATA / LABELS_LIBRARY).read_text(encoding="utf-8"),
        toast_library=(_DATA / TOAST_LIBRARY).read_text(encoding="utf-8"),
        toast_css=(_DATA / TOAST_STYLES).read_text(encoding="utf-8"),
        log=(_DATA / "log.js").read_text(encoding="utf-8"),
        log_css=(_DATA / "log.css").read_text(encoding="utf-8"),
        script=(_DATA / "page.js").read_text(encoding="utf-8"),
        store=store,
        pile_kit=kit,
        approvals=_html.escape(APPROVALS["label"]),
        **ICONS,
    )
