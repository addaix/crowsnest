"""The live roster as one self-contained HTML page: no stylesheet, script, font, or
request to anywhere.

The person operating the fleet often reads from a phone, and a terminal roster does not
read well there. :func:`render_report` takes what :func:`crowsnest.tools.roster` returns
and renders it in the same design language as ``ol dashboard`` in
:mod:`openloops.dashboard` -- the two pages are meant to read as siblings. The stylesheet,
the sanitizer and the two builders that write a register and a row's rail are that
module's own, imported by their public names (``CSS`` and ``Sanitizer`` since openloops
0.1.9, ``register`` and ``rail`` since 0.1.11, which is why that is the floor in
``pyproject.toml``): one stylesheet, so the two pages cannot drift apart, one markup
builder for the parts that stylesheet dresses, so a class renamed there cannot silently
break this page, and one egress choke point, so a home path or a credential in a
session's last words is rewritten or withheld here exactly as it is there.

Four registers, in the order a person needs them: **Waiting on you** (a session holding
for an answer, with the question verbatim), **Just finished** (idle within the last hour,
last words clipped), **Working** (busy, with the tool call in flight), and **Quiet**
(everything else, grouped by project). Every row carries an ``id="session-<name>"`` so a
comment on the published page can anchor to it (crowsnest issue #4).

**Every register is a ``<details>``, and only the one that needs the person opens open**
(crowsnest#86). A machine with twenty quiet sessions is otherwise a page of scrolling; a
closed register still says how much is in it, because the count is in the ``<summary>``.
It is the browser's own disclosure -- no script, and a register with nothing in it stays
a plain ``<section>``, since there is nothing there to hide.

A row inside a closed register is **hidden, not omitted**: it keeps its
``id="session-<name>"``, so a published comment's anchor and a find-in-page still address
it. Whether they *reveal* it is the browser's to decide: Blink and WebKit are documented
to expand a closed ``<details>`` for a fragment and for find-in-page and Gecko is not, but
none of that has been measured here, and the page has no script to do it for them.
crowsnest#93 is the measurement, unmade as this is written.

Like the openloops dashboard, **the page is a snapshot, and it says so in its largest
type.** ``made_at`` is a required-in-practice argument rather than a hidden ``now()``,
which is also what lets a test compare bytes: the same roster, ``made_at`` and ``tz``
render the same document, byte for byte.

**Every row says when the words it quotes were said.** The time comes from their source,
never from the page (:mod:`crowsnest.said`, crowsnest#66). It renders as a ``<time>``
element with the local ``HH:MM``, plus the date when that is not ``made_at``'s day, then
how long ago, then the word *stale* once it is older than ``stale_after``. The rail's large
figure is that same age. A row whose source gave no time says *time unknown*.

**What the person decided about each row shows too** (:mod:`crowsnest.attention`,
crowsnest#55): seen rows dim and sort below the rest of their register, rows put off fold
into a collapsed *Later* block, rows handled and unchanged since are counted rather than
shown, and what has sat too long gathers in a collapsed *Review* block at the foot
(crowsnest#59). A store holding no readable record, and ``plain``, leave the page as it was.

Every string reaches the page through :class:`_Sanitizer`, which is
:func:`openloops.egress.scrub` plus HTML escaping. A row's ``last_assistant_text`` or
``pending_question`` comes straight from a transcript, and a transcript is the highest-
entropy secret source on a developer's machine; a home path is rewritten, a credential is
withheld and counted, never printed -- the count is in the footer.

>>> html = render_report({'sessions': [], 'counts': {}}, made_at='2026-01-01T00:00:00Z')
>>> '<title>' in html and 'snapshot' in html
True
"""

from __future__ import annotations

import contextvars
import html as _html
import json as _json
import os
import re
import shlex
from collections import Counter
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone, tzinfo
from functools import partial
from pathlib import Path
from typing import Any

from openloops.dashboard import CSS as _CSS
from openloops.dashboard import rail as _ol_rail
from openloops.dashboard import register as _ol_register

import crowsnest.attention as _attention
from crowsnest import said as _said
from crowsnest.config import DFLT_STALE_AFTER, AttentionSettings
from crowsnest.egress import Sanitizer as _TextSanitizer
from crowsnest.groupings import Place, placer, project_of
from crowsnest.lineage import address as _address
from crowsnest.lineage import open_command as _open_command
from crowsnest.links import label_for as _label_for
from crowsnest.live import cut_short as _cut_short
from crowsnest.live import publishable as _publishable
from crowsnest.live import shown_line as _shown_line
from crowsnest.live import squeezed_note as _squeezed_note
from crowsnest.registry import SHOWN, shown_status
from crowsnest.rows import RowContext
from crowsnest.tree import TREE_CSS as _TREE_CSS
from crowsnest.tree import Placed as _Placed

__all__ = [
    "ATTENTION_CSS",
    "ATTENTION_SCRIPT",
    "CONSOLE_CSS",
    "CONSOLE_SCRIPT",
    "HTTP_STORE_SCRIPT",
    "LIVE_SCRIPT",
    "OPEN_CSS",
    "OPEN_SCRIPT",
    "REGISTER_CSS",
    "ConsoleStore",
    "question_marks",
    "render_report",
]

#: Set for the duration of one :func:`render_report` call in interactive mode, so the row
#: renderers add their controls without every signature growing a flag.
_interactive: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "crowsnest_report_interactive", default=False
)


@dataclass(frozen=True)
class ConsoleStore:
    """Where an interactive page's console keeps its documents, when not in claude.ai.

    ``url`` is the base of a small same-origin JSON protocol (:data:`HTTP_STORE_SCRIPT`):
    ``GET <url>/docs/<collection>`` lists ``{"docs": [{"id", "data"}]}``,
    ``GET <url>/docs/<collection>/<id>`` is one ``{"id", "data"}`` or a 404,
    ``PUT`` there sets it whole (with ``If-Match: "<version>"``, the ``x-doc-version`` header
    of a ``GET`` of the document, or ``If-None-Match: *``, only while that still holds: else a
    412; a store that sends no version is written without a condition), and ``POST <url>/docs/<collection>`` adds one and answers
    ``{"id"}``. The collections are ``attention``, ``intents``, ``live`` and ``console``.
    Whatever serves it must sit behind its owner's own login: the page never
    authenticates. ``poll_seconds`` is how often the page reads while it is visible
    (never while hidden). ``tick_seconds`` is how often the courier writes the heartbeat;
    the page calls crowsnest's heartbeat stale past two of them.
    """

    url: str
    poll_seconds: int = 20
    tick_seconds: int = 60

    def __post_init__(self):
        """Refuse an empty ``url`` and non-positive ``poll_seconds`` or ``tick_seconds``."""
        if not str(self.url).strip():
            raise ValueError("a console store needs a url")
        if self.poll_seconds <= 0 or self.tick_seconds <= 0:
            raise ValueError("poll_seconds and tick_seconds must be positive")


#: The console store of the render in progress; ``None`` is the claude.ai viewer's ``db``.
_console_store: contextvars.ContextVar[ConsoleStore | None] = contextvars.ContextVar(
    "crowsnest_report_console_store", default=None
)

#: What a reference is now, for one :func:`render_report` call: a callable ``(url) ->
#: {"state", "title", "closed_at"} | None`` (:func:`crowsnest.refstate.state_of`), or ``None``
#: for a page that knows no states, which renders exactly as before they existed.
_ref_state: contextvars.ContextVar = contextvars.ContextVar(
    "crowsnest_report_ref_state", default=None
)

#: The generated action line of a Needs-you row, for one :func:`render_report` call: a
#: callable ``(row) -> {"line", "cites", "verdict"} | None`` (:func:`crowsnest.actions.line_for`),
#: or ``None`` for a page that shows none, which renders exactly as before.
_action_line: contextvars.ContextVar = contextvars.ContextVar(
    "crowsnest_report_action_line", default=None
)

#: The board's grouped views for one :func:`render_report` call: a function from the rows
#: it draws to ``(key, label, place)``, each ``place`` a :func:`crowsnest.groupings.placer`.
_groupings: contextvars.ContextVar = contextvars.ContextVar(
    "crowsnest_report_groupings", default=lambda drawn: ()
)

#: What the person owes their sessions, for one :func:`render_report` call: openloops'
#: owed envelope (:mod:`crowsnest.owed`), or ``None`` for a page without the register.
_owed: contextvars.ContextVar = contextvars.ContextVar(
    "crowsnest_report_owed", default=None
)

#: Whether the Owed register draws a Check button per row (#512), for one call.
_owed_check: contextvars.ContextVar = contextvars.ContextVar(
    "crowsnest_report_owed_check", default=False
)

#: The source of a Check button's intent. It is not ``console``: the page's own taps speak
#: for the owner, a check is a request to a session. A courier that lists it in
#: ``approve_sources`` holds each one in Approvals for the owner's tap, then the lookout
#: gets it; unlisted, it reaches the lookout as a relayed request, never as the owner's.
CHECK_SOURCE = "owed-check"

#: What a Check button asks: the lookout, since the check is a worker's to dispatch.
CHECK_TARGET = "lookout"

#: What is free to proceed, for one :func:`render_report` call: openloops' blocked envelope
#: (:mod:`crowsnest.blocked`), or ``None`` for a page without the register.
_blocked: contextvars.ContextVar = contextvars.ContextVar(
    "crowsnest_report_blocked", default=None
)

#: Whether the page carries the open helper (:data:`OPEN_SCRIPT`) for one
#: :func:`render_report` call: ``open_helper=True``, or an interactive page. The
#: session links and the reach buttons carry the data attributes it reads only when it is.
_open_helper: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "crowsnest_report_open_helper", default=False
)

#: Whether a row's resolved ``links`` are drawn, for one :func:`render_report` call. Off, a
#: row renders as one built without links would; its revision is still taken from the
#: whole row, which is the row the verbs pin (#78).
_links_shown: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "crowsnest_report_links_shown", default=True
)


@dataclass(frozen=True)
class _Attended:
    """One row's attention on this page: its item id, its revision, and what it shows.

    ``shown`` is :func:`crowsnest.attention.present`'s answer, or ``''`` on a page that does
    not apply the store -- a plain one, one without verdicts, or one whose store holds no
    readable record -- where the id and revision are still wanted for an interactive
    page's ``data-item`` and ``data-rev``.
    """

    item: str
    rev: str
    shown: str = ""
    record: _attention.Record | None = None
    now_as: _attention.SeenAs | None = None  # what the row is now, as `seen_as` would say


@dataclass(frozen=True)
class _View:
    """What the person decided about every row of one render, keyed by the row object.

    ``on`` says the store is applied. ``arm`` says the console's attention buttons render:
    an interactive page with triage verdicts, whatever the store holds (crowsnest#56).
    Rows are keyed by ``id(row)``, which is stable for
    the one render that holds the roster; a row with no identity (no ``session_id``, or
    text a revision cannot hash) has no entry and renders as it always did.
    """

    on: bool = False
    rows: Mapping[int, _Attended] = field(default_factory=dict)
    arm: bool = False

    def of(self, row: Mapping[str, Any]) -> _Attended | None:
        return self.rows.get(id(row))

    def shown(self, row: Mapping[str, Any]) -> str:
        found = self.of(row)
        return found.shown if found else ""


#: The attention view of the render in progress; empty outside one. Like `_interactive`,
#: it spares every row renderer a new argument. The default is shared by every context,
#: which is safe only because a `_View` is frozen and nothing writes into its `rows`.
_view: contextvars.ContextVar[_View] = contextvars.ContextVar(
    "crowsnest_report_view",
    default=_View(),  # noqa: B039 -- frozen, and its empty `rows` is never written
)

#: The presentations that call the reader back to a row they had dealt with.
_BACK = (_attention.CHANGED, _attention.WOKE)

#: The presentations the badge and "since you last looked" count as unread.
_UNREAD = (_attention.NEW, *_BACK)

#: The styles attention adds, on top of the shared stylesheet's tokens. Only a page that
#: applies a store carries them, so a page from an empty store stays byte for byte what it
#: was. Seen rows are dimmed, never recoloured: the register's colour is its meaning.
ATTENTION_CSS = """
.row--seen{opacity:.55}
.qrow--put-off{opacity:.55}
.tile--seen{opacity:.55}.tile--seen a{border-left-style:dotted}
.chip--reach{color:var(--ink-soft);background:transparent;border-style:dashed}
.dot{display:inline-block;width:.45rem;height:.45rem;border-radius:50%;
  background:var(--accent);margin-left:.45rem;vertical-align:middle}
.since{font-family:var(--mono);font-size:.78rem;color:var(--ink-soft);margin-top:1.4rem}
.wip{font-family:var(--mono);font-size:.78rem;color:var(--needs);padding:.8rem 0 .1rem}
.note-mark{font-family:var(--mono);font-size:.62rem;letter-spacing:.1em;
  text-transform:uppercase;color:var(--accent)}
.register--later .figure{color:var(--ink-soft)}
.register--review .figure{color:var(--ink-soft)}
"""

#: The console's styles, on top of the shared stylesheet's tokens. Interactive mode only.
#: The attention arm's classes are its own (``is-seen``, ``later-live``, ``live``): the
#: static page's ``row--seen`` and ``register--later`` appear only once the store holds a
#: record, and this stylesheet is on every interactive page. ``[hidden]`` is restated
#: because a class that sets ``display`` outranks the attribute outside the viewer.
CONSOLE_CSS = """
.deck li.row:not(.current){display:none}
.deck-bar{position:sticky;top:env(safe-area-inset-top,0px);z-index:2;display:flex;
  flex-wrap:wrap;align-items:center;gap:.4rem .7rem;padding:.55rem 0;
  background:var(--ground);border-bottom:1px solid var(--rule-soft)}
.deck-count{font-weight:600;flex:1 1 auto}
.deck-nav{display:flex;gap:.35rem}
.deck-dots{display:flex;flex-wrap:wrap;gap:3px;flex-basis:100%}
.deck-dot{width:7px;height:7px;border-radius:50%;border:1px solid var(--needs)}
.deck-dot.is-seen{background:var(--needs)}
.deck-dot.is-here{outline:2px solid var(--ink);outline-offset:1px}
.deck-keys{flex-basis:100%;font-family:var(--mono);font-size:.7rem;color:var(--ink-soft)}
@media (hover:none){.deck-keys{display:none}}
.deck-end{padding:1rem 0}
.deck-sum{font-weight:600}
[hidden]{display:none!important}
.console{display:flex;gap:.6rem;align-items:center;flex-wrap:wrap;margin-top:.9rem;
  font-family:var(--mono);font-size:.72rem;color:var(--ink-soft)}
.acts{display:flex;flex-wrap:wrap;gap:.4rem;align-items:center;margin-top:.55rem;width:100%}
.acts button,.console button,.seen-above{font:inherit;font-family:var(--mono);font-size:.68rem;
  letter-spacing:.08em;text-transform:uppercase;padding:.3rem .55rem;cursor:pointer;
  border:1px solid var(--accent);background:transparent;color:var(--accent)}
.acts button:hover,.console button:hover,.seen-above:hover,.acts button:focus-visible,
.console button:focus-visible,.seen-above:focus-visible{
  background:var(--accent);color:var(--surface)}
.acts textarea{width:100%;min-height:3.2rem;font:inherit;font-size:.9rem;padding:.4rem;
  border:1px solid var(--rule);background:var(--surface);color:var(--ink)}
.answers{list-style:none;margin:.2rem 0 0;padding:0;width:100%;font-family:var(--mono);
  font-size:.72rem;color:var(--ink-soft);display:grid;gap:.15rem}
.answers li b{color:var(--ink);font-weight:500}
.unreachable{margin:0;font-family:var(--mono);font-size:.68rem;color:var(--ink-soft)}
.acts button,.later-sheet button,.seen-above,.toast button{min-height:2.75rem}
.seen-above{margin-top:.5rem}
.review-line .acts{grid-column:1/-1}
.acts a.review-open{display:inline-flex;align-items:center;min-height:2.75rem;font-family:var(--mono);
  font-size:.68rem;letter-spacing:.08em;text-transform:uppercase;padding:.3rem .55rem;
  border:1px solid var(--accent);color:var(--accent);text-decoration:none}
.later-sheet{display:flex;flex-wrap:wrap;gap:.4rem;align-items:center;width:100%;
  padding:.6rem;border:1px solid var(--rule);background:var(--surface)}
.later-sheet p{width:100%;margin:0;color:var(--ink)}
.later-sheet label{width:100%;display:flex;gap:.4rem;align-items:center}
.later-sheet input[type=text]{width:100%;font:inherit;font-size:.9rem;padding:.4rem;
  border:1px solid var(--rule);background:var(--surface);color:var(--ink)}
.is-seen{opacity:.55}
.qrow[data-live=later]{opacity:.55}
.tile.is-seen a{border-left-style:dotted}
.live,.line.live .tag{color:var(--accent)}
.later-live .figure{color:var(--ink-soft)}
.toast{position:fixed;left:50%;bottom:1rem;transform:translateX(-50%);z-index:10;display:flex;
  gap:.8rem;align-items:center;max-width:calc(100% - 2rem);padding:.55rem .8rem;
  font-family:var(--mono);font-size:.78rem;background:var(--ink);color:var(--surface)}
.toast button{font:inherit;letter-spacing:.08em;text-transform:uppercase;padding:.3rem .6rem;
  cursor:pointer;border:1px solid var(--surface);background:transparent;color:var(--surface)}
.chip--live{background:transparent;border:1px solid currentColor;margin-left:.45rem}
.rail .chip--live{margin-left:0}
/* The rail is a narrow column and .chip never wraps; a live chip's words ("now idle, for
   14 h") are longer than the status chip's, so in the rail it wraps rather
   than run into the row's body. */
.rail .chip--live{white-space:normal;max-width:100%;overflow-wrap:anywhere;line-height:1.35}
.chip--live.is-stale,.chip--live.is-unknown,.chip--live.is-gone{color:var(--ink-soft);
  border-style:dashed}
.chip--live.is-stale,.chip--live.is-unknown{opacity:.7}
.answers li{white-space:pre-line}
.approvals{margin:.8rem 0;padding:.7rem .8rem;border:1px solid var(--accent);
  background:var(--surface)}
.approvals-head{margin:0;font-family:var(--mono);font-size:.72rem;letter-spacing:.08em;
  text-transform:uppercase;color:var(--accent)}
.approvals ul{list-style:none;margin:.4rem 0 0;padding:0;display:grid;gap:.8rem}
.approvals .to{margin:0;font-family:var(--mono);font-size:.72rem;color:var(--ink-soft)}
.approvals .words{margin:.25rem 0 0;white-space:pre-wrap;overflow-wrap:anywhere;color:var(--ink)}
.approvals-empty{margin:.4rem 0 0;color:var(--ink-soft)}
.approvals li.is-target{outline:2px solid var(--accent);outline-offset:4px}
.approvals .acts button{min-height:44px;min-width:6.5rem}
"""

#: The live status chips as the console's script paints them (crowsnest#58), with no DOM
#: and no network, so ``tests/test_live_script.py`` runs it in node. It defines one
#: global, ``cnLive``, whose ``present`` turns the page's ``live/roster`` document (written
#: by :func:`crowsnest.tools.live`, already sanitised) into the live-status line and one
#: chip per placeholder. **A chip never looks fresh from a stale document**: a document
#: older than two ticks, or dated ahead of this device's clock *by any amount*, greys every
#: chip and says so, and a name two sessions share, on the page or in the document, reads
#: as unknown. There is no skew tolerance: a courier whose clock runs one tick fast would
#: otherwise stretch the fresh window to three ticks, and the line would assert a
#: freshness it cannot support (crowsnest#88).
LIVE_SCRIPT = r"""
const cnLive = (() => {
  "use strict";
  const A = cnAttention;
  const FRESH = "fresh", STALE = "stale", UNKNOWN = "unknown", GONE = "gone";
  const TONES = { waiting: "needs", busy: "flight", shell: "flight", idle: "done" };
  const SHOWN = __SHOWN__;  // registry.SHOWN: a status as a person reads it (#561)
  const shown = (status) => Object.prototype.hasOwnProperty.call(SHOWN, status) ? SHOWN[status] : status;
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const isText = (value) => typeof value === "string";

  /** The document as far as it can be trusted -- {asOf, rows, counts} -- or null. One
   * malformed entry makes the whole document unreadable: skipping it would call its
   * session "not in live status", which is a claim the document did not make. */
  function read(data) {
    if (!isObject(data) || !Array.isArray(data.sessions)) return null;
    const asOf = A.instant(data.as_of);
    if (Number.isNaN(asOf)) return null;
    const rows = new Map(), counts = new Map();
    for (const row of data.sessions) {
      if (!isObject(row) || !isText(row.address) || !isText(row.status) || !isText(row.since)
        || !isText(row.waiting_for) || !Array.isArray(row.in_flight) || !row.in_flight.every(isText)) return null;
      counts.set(row.address, (counts.get(row.address) || 0) + 1);
      rows.set(row.address, row);
    }
    return { asOf, rows, counts };
  }

  const detail = (row) => [
    row.waiting_for ? "waiting for: " + row.waiting_for : "",
    row.in_flight.length ? "running: " + row.in_flight[0] : "",
  ].filter(Boolean).join("; ");

  /** The live-status line, and a chip (or null: hidden) for each of `addresses`, the
   * placeholders' addresses in page order. `data` is the document's body; null or
   * undefined when there is none. */
  function present(data, nowMs, tickSeconds, addresses) {
    const hidden = addresses.map(() => null);
    if (data === null || data === undefined) {
      return { line: "no live status yet: each row shows only this snapshot's chip", chips: hidden };
    }
    const doc = read(data);
    if (doc === null) {
      return { line: "live status unreadable: each row shows only this snapshot's chip", chips: hidden };
    }
    const onPage = new Map();
    addresses.forEach((address) => onPage.set(address, (onPage.get(address) || 0) + 1));
    const age = (nowMs - doc.asOf) / 1000;
    // Any negative age at all, not a tick's worth of slack: a tolerance here is a wider
    // fresh window, and the line would claim an age the clock cannot support (#88).
    const ahead = age < 0;
    const stale = !ahead && age >= 2 * tickSeconds;
    let line = "live status as of " + A.since(age) + " ago";
    // No figure under a second: A.since rounds it to "0 s", and "dated 0 s ahead ... so
    // how old it is is unknown" says two things that cannot both be true. Sub-second skew
    // between a courier and a phone is the ordinary case now that any negative age greys.
    if (ahead) line = "live status is dated " + (age > -1 ? "" : A.since(-age) + " ")
      + "ahead of this device's clock, so how old it is is unknown: every chip is greyed";
    else if (stale) line = "live status is " + A.since(age) + " old, older than two ticks: every chip is greyed and says how old it is";
    const chips = addresses.map((address) => {
      if (!address) {
        return { text: "status unknown: this row has no address", tone: "", state: UNKNOWN, title: "" };
      }
      if (onPage.get(address) > 1 || (doc.counts.get(address) || 0) > 1) {
        return { text: "status unknown: two sessions share this name", tone: "", state: UNKNOWN, title: "" };
      }
      const row = doc.rows.get(address);
      const title = row ? detail(row) : "";
      if (ahead) {
        return { text: (row ? shown(row.status) || "unknown" : "not in live status") + " · age unknown", tone: "", state: UNKNOWN, title };
      }
      if (stale) {
        const ago = A.since(age) + " ago";
        return { text: row ? "was " + (shown(row.status) || "unknown") + ", " + ago : "not in live status, " + ago, tone: "", state: STALE, title };
      }
      if (!row) return { text: "not in live status", tone: "", state: GONE, title };
      const since = A.instant(row.since);
      // Held to *now*, because the chip says "now": measured to the document's own as_of,
      // a chip a tick old would read "for 4 m" where the figure is 5 m (#88). What the
      // document could not have known -- a since after its as_of -- is still unknown.
      const held = Number.isNaN(since) || since - doc.asOf > tickSeconds * 1000
        ? "since unknown" : "for " + A.since((nowMs - since) / 1000);
      const tone = Object.prototype.hasOwnProperty.call(TONES, row.status) ? TONES[row.status] : "";
      return { text: "now " + (shown(row.status) || "unknown") + " · " + held, tone, state: FRESH, title };
    });
    return { line, chips };
  }

  return { FRESH, STALE, UNKNOWN, GONE, present };
})();
""".replace("__SHOWN__", _json.dumps(SHOWN, sort_keys=True))

#: The person's attention record as the console's script keeps it: a transcription of
#: :mod:`crowsnest.attention` -- reading a document, ``present``, the transitions,
#: ``seen_as_of``, ``later_until`` -- with no DOM and no network, so
#: ``tests/test_console_script.py`` can run it in node against the Python. **Change one,
#: change the other.** It defines one global, ``cnAttention``, which :data:`CONSOLE_SCRIPT`
#: reads; times are epoch milliseconds, stamped the way ``attention._stamp`` stamps them.
ATTENTION_SCRIPT = r"""
const cnAttention = (() => {
  "use strict";
  const ACTIVE = "active", LATER = "later", DONE = "done";
  const STATES = [ACTIVE, LATER, DONE];
  const NEW = "new", CHANGED = "changed", WOKE = "woke", SEEN = "seen";
  const SOON = "1h", EVENING = "evening", TOMORROW = "tomorrow", ON_CHANGE = "change";
  const SOON_MS = 60 * 60 * 1000;
  const AGE_UNITS = [[86400, "d"], [3600, "h"], [60, "m"]];
  const ITEM_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  // A stored time as both writers stamp it: an ISO date and time with its offset. The
  // calendar is checked in `instant`, because Date.parse takes impossible dates, hour 24,
  // expanded years and prose, all of which Record.from_dict refuses. A spelling Python
  // takes and this does not (an offset without its colon, say) reads as no record here,
  // which leaves its row as the page drew it.
  const STAMP = /^(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?(?:[Zz]|([+-])(\d{2}):(\d{2}))$/;
  // Python's whitespace (str.isspace) and line breaks (str.splitlines), which \s is not.
  const SPACE = "[\t\n\x0b\x0c\r\x1c-\x1f \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]";
  const EDGES = new RegExp("^" + SPACE + "+|" + SPACE + "+$", "g");
  const RUNS = new RegExp(SPACE + "+");
  const LINES = /\r\n|[\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]/;

  class Unreadable extends Error {}
  const refuse = (why) => { throw new Unreadable(why); };
  const absent = (value) => value === null || value === undefined;
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

  /** str.strip. */
  const strip = (text) => String(text).replace(EDGES, "");

  /** is_item_id: the lower-case uuid item_id spells, and nothing else. */
  const isItemId = (key) => typeof key === "string" && ITEM_ID.test(key);

  /** instant, for a stored time: epoch milliseconds, or NaN for anything _stored_instant refuses. */
  function instant(stamp) {
    if (typeof stamp !== "string") return NaN;
    const m = STAMP.exec(strip(stamp));
    if (!m) return NaN;
    const [year, month, day, hour, minute] = m.slice(1, 6).map(Number);
    const second = m[6] === undefined ? 0 : Number(m[6]);
    const milli = m[7] === undefined ? 0 : Math.floor(Number((m[7] + "00000").slice(0, 6)) / 1000);
    if (year < 1 || hour > 23 || minute > 59 || second > 59) return NaN;
    const wall = new Date(0);
    wall.setUTCFullYear(year, month - 1, day);
    wall.setUTCHours(hour, minute, second, milli);
    if (wall.getUTCFullYear() !== year || wall.getUTCMonth() !== month - 1 || wall.getUTCDate() !== day) return NaN;
    let offset = 0;
    if (m[8] !== undefined) {
      const hours = Number(m[9]), minutes = Number(m[10]);
      if (hours > 23 || minutes > 59) return NaN;
      offset = (m[8] === "-" ? -1 : 1) * (hours * 60 + minutes) * 60000;
    }
    const utc = wall.getTime() - offset;
    const utcYear = new Date(utc).getUTCFullYear();
    return utcYear < 1 || utcYear > 9999 ? NaN : utc;
  }

  /** _stamp: YYYY-MM-DDTHH:MM:SS.mmmZ. */
  const stamp = (ms) => new Date(ms).toISOString();

  /** _field: doc[key] when it has the right JSON type; the fallback when absent or null. */
  function field(doc, key, kind, fallback) {
    const value = doc[key];
    if (absent(value)) return fallback;
    const fits = kind === "int" ? Number.isSafeInteger(value) : typeof value === kind;
    if (!fits) refuse(key + " has the wrong type");
    return value;
  }

  function checkInstant(value, what) {
    if (Number.isNaN(instant(value))) refuse(what + " is not a time with an offset");
  }

  /** Later.from_dict. */
  function readLater(doc) {
    if (!isObject(doc)) refuse("later must be an object");
    const later = {
      until: field(doc, "until", "string", null),
      on_change: field(doc, "on_change", "boolean", true),
      rev_at: field(doc, "rev_at", "string", ""),
      count: field(doc, "count", "int", 1),
      plan: field(doc, "plan", "string", ""),
    };
    if (later.until !== null) checkInstant(later.until, "until");
    if (later.until === null && !later.on_change) refuse("a Later that never wakes");
    if (later.count < 1) refuse("count must be at least 1");
    return later;
  }

  /** Note.from_dict. */
  function readNote(doc) {
    if (!isObject(doc)) refuse("note must be an object");
    const note = {
      text: field(doc, "text", "string", ""),
      updated_at: field(doc, "updated_at", "string", ""),
    };
    if (note.updated_at) checkInstant(note.updated_at, "note.updated_at");
    return note;
  }

  /** SeenAs.from_dict: a verdict's group and why, never its words. */
  function readSeenAs(doc) {
    if (!isObject(doc)) refuse("seen_as must be an object");
    const seenAs = {
      group: field(doc, "group", "string", ""),
      why: field(doc, "why", "string", ""),
    };
    if (!seenAs.group) refuse("seen_as.group must be a non-empty string");
    return seenAs;
  }

  /** Record.from_dict: keys it does not know are not part of the record. */
  function readOrRefuse(doc) {
    if (!isObject(doc)) refuse("a record must be an object");
    if (isObject(doc.prev) && !absent(doc.prev.prev)) refuse("undo is one level deep");
    const record = {
      seen_rev: field(doc, "seen_rev", "string", null),
      state: field(doc, "state", "string", ACTIVE),
      later: absent(doc.later) ? null : readLater(doc.later),
      done_rev: field(doc, "done_rev", "string", null),
      note: absent(doc.note) ? null : readNote(doc.note),
      prev: absent(doc.prev) ? null : readOrRefuse(doc.prev),
      updated_at: field(doc, "updated_at", "string", ""),
      // A label with no revision to describe is dropped unread, not refused: one such
      // document must not block a courier's batch.
      seen_as: absent(doc.seen_as) || absent(doc.seen_rev) ? null : readSeenAs(doc.seen_as),
    };
    if (!STATES.includes(record.state)) refuse("no state " + record.state);
    if (record.state === LATER && record.later === null) refuse("a later record needs its later block");
    if (record.state === DONE && !record.done_rev) refuse("a done record needs its done_rev");
    if (record.updated_at) checkInstant(record.updated_at, "updated_at");
    return record;
  }

  /** read_record over a document: the record, or null when it is not a readable one. */
  function readRecord(doc) {
    try {
      return readOrRefuse(doc);
    } catch (error) {
      if (error instanceof Unreadable) return null;
      throw error;
    }
  }

  /** present: what the person sees of one item. Pure. Its case table is the Python's. */
  function present(rev, record, nowMs) {
    if (absent(record)) return NEW;
    if (record.state === LATER && record.later !== null) {
      const asleep = record.later.until === null || nowMs < instant(record.later.until);
      const changed = rev !== record.later.rev_at;
      if (asleep && !(record.later.on_change && changed)) return LATER;
    }
    if (record.state === DONE && rev === record.done_rev) return DONE;
    if (record.seen_rev === null) return NEW;
    if (record.seen_rev !== rev) return CHANGED;
    if (record.state === LATER || record.state === DONE) return WOKE;
    return SEEN;
  }

  const blank = () => ({
    seen_rev: null, state: ACTIVE, later: null, done_rev: null, note: null, prev: null,
    updated_at: "", seen_as: null,
  });

  function revision(rev) {
    if (typeof rev !== "string" || !rev) throw new Error("a revision is a non-empty string");
    return rev;
  }

  /** _label: the label given, checked; else the record's own when it describes this same
   * revision; else none, so a label from an older revision never describes this one. */
  function label(record, rev, seenAs) {
    if (!absent(seenAs)) return readSeenAs(seenAs);
    if (!absent(record) && record.seen_rev === rev) return record.seen_as;
    return null;
  }

  /** seen_as_of, from the verdict's group and why as a row carries them. */
  const seenAsOf = (group, why) => (
    typeof group === "string" && group ? { group, why: typeof why === "string" ? why : "" } : null
  );

  /** _step: the change, the record before it as prev (one level deep), and the time. */
  function step(record, nowMs, changes) {
    const before = record || blank();
    return { ...before, ...changes, prev: { ...before, prev: null }, updated_at: stamp(nowMs) };
  }

  const seen = (record, rev, nowMs, seenAs = null) => step(record, nowMs, {
    seen_rev: revision(rev), seen_as: label(record, rev, seenAs), state: ACTIVE,
  });

  const unseen = (record, nowMs) => step(record, nowMs, { seen_rev: null, seen_as: null });

  function later(record, rev, nowMs, { until = null, onChange = true, plan = "", seenAs = null } = {}) {
    revision(rev);
    if (until === null && !onChange) {
      throw new Error("a Later that wakes on neither a time nor a change never wakes; that is done, not later");
    }
    const before = record || blank();
    const deferral = {
      until: until === null ? null : stamp(until),
      on_change: Boolean(onChange),
      rev_at: rev,
      count: before.later ? before.later.count + 1 : 1,
      plan: strip(plan || ""),
    };
    return step(record, nowMs, {
      state: LATER, later: deferral, seen_rev: rev, seen_as: label(record, rev, seenAs),
    });
  }

  const done = (record, rev, nowMs, seenAs = null) => step(record, nowMs, {
    state: DONE, done_rev: revision(rev), seen_rev: rev, seen_as: label(record, rev, seenAs),
  });

  function note(record, text, nowMs) {
    const kept = strip(text || "");
    return step(record, nowMs, { note: kept ? { text: kept, updated_at: stamp(nowMs) } : null });
  }

  function undo(record, nowMs) {
    if (absent(record) || absent(record.prev)) throw new Error("nothing to undo");
    return { ...record.prev, prev: null, updated_at: stamp(nowMs) };
  }

  /** as_doc: the ext a newer writer added, then the record's fields and its id. */
  const asDoc = (item, record, ext) => ({ ...(ext ? { ext } : {}), id: item, ...record });

  /** _extras: the one key carried through beyond the record. */
  const extOf = (doc) => (isObject(doc) && isObject(doc.ext) ? { ...doc.ext } : null);

  /**
   * _merge_stamped: ``mine`` (the ext this page last read) with each entry of ``stored`` (the
   * ext the store holds now) that carries its own newer ``at`` stamp. Such an entry is a
   * register another page writes (an item's labels, on the relations page): writing the
   * document whole must not put an older copy of it back, or drop it.
   */
  const keepStamped = (mine, stored) => {
    const stamp = (v) => (isObject(v) && typeof v.at === "string" ? Date.parse(v.at) : NaN);
    const out = { ...(mine || {}) };
    for (const [key, value] of Object.entries(stored || {})) {
      const theirs = stamp(value);
      if (Number.isNaN(theirs)) continue;
      const ours = stamp(out[key]);
      if (!(key in out) || (!Number.isNaN(ours) && theirs > ours)) out[key] = value;
    }
    return Object.keys(out).length ? out : null;
  };

  /** later_until in the viewer's local time: a time for 1h, evening and tomorrow; null for change. */
  function laterUntil(preset, nowMs, { eveningHour, morningHour }) {
    const local = new Date(nowMs);
    const wall = (days, hour) => new Date(
      local.getFullYear(), local.getMonth(), local.getDate() + days, hour,
    ).getTime();
    if (preset === SOON) return nowMs + SOON_MS;
    if (preset === ON_CHANGE) return null;
    if (preset === EVENING && local.getHours() < eveningHour) return wall(0, eveningHour);
    if (preset === EVENING || preset === TOMORROW) return wall(1, morningHour);
    throw new Error("no Later preset " + preset);
  }

  /** From the evening hour on, "This evening" means tomorrow morning (triage-ux 2.5). */
  const eveningIsOver = (nowMs, eveningHour) => new Date(nowMs).getHours() >= eveningHour;

  /** _first_line: the first line with anything on it, its whitespace collapsed. */
  function firstLine(text) {
    for (const line of String(text || "").split(LINES)) {
      if (strip(line)) return strip(line).split(RUNS).join(" ");
    }
    return "";
  }

  /** Python's "{:.0f}": the nearest whole number, a half to the even one. */
  function roundHalfEven(x) {
    const floor = Math.floor(x), rest = x - floor;
    if (rest !== 0.5) return Math.round(x);
    return floor % 2 === 0 ? floor : floor + 1;
  }

  /** _since: how long, in the largest whole unit that fits. */
  function since(seconds) {
    const s = Math.max(0, seconds);
    for (const [size, unit] of AGE_UNITS) if (s >= size) return roundHalfEven(s / size) + " " + unit;
    return roundHalfEven(s) + " s";
  }

  return {
    ACTIVE, LATER, DONE, NEW, CHANGED, WOKE, SEEN, SOON, EVENING, TOMORROW, ON_CHANGE,
    isItemId, instant, strip, readRecord, present, seenAsOf, seen, unseen, later, done, note,
    undo, asDoc, extOf, keepStamped, laterUntil, eveningIsOver, firstLine, since,
  };
})();
"""

#: The console's store when the page is served by its owner rather than the claude.ai
#: viewer (:class:`ConsoleStore`, crowsnest#111). It defines one global, ``cnHttpStore``,
#: whose ``make(base)`` answers exactly the part of the viewer's ``db`` the console uses --
#: ``collection(c).add``, ``.doc(id).get``, ``.doc(id).set``, ``.onSnapshot``, ``.orderBy().limit().onSnapshot``
#: and ``doc("c/id").onSnapshot`` -- over ``fetch`` against the protocol
#: :class:`ConsoleStore` documents, so :data:`CONSOLE_SCRIPT` runs unchanged on either.
#: A subscription is a poll, one per path however many listen, every ``pollSeconds`` while
#: the page is visible and never while it is hidden; a write re-reads its collection at
#: once, and ``refresh()`` re-reads every watched path. A request that has not answered
#: after one poll's length is given up (code ``timeout``). Credentials are the page's own same-origin cookie: nothing here authenticates.
HTTP_STORE_SCRIPT = r"""
const cnHttpStore = (() => {
  "use strict";
  const CHANGE_TRIES = 5;
  function make(base, options) {
    const o = options || {};
    const pollSeconds = o.pollSeconds > 0 ? o.pollSeconds : 20;
    const get = o.fetch || ((url, init) => fetch(url, init));
    const page = o.document !== undefined ? o.document : (typeof document === "undefined" ? null : document);
    const later = o.setTimeout || ((fn, ms) => setTimeout(fn, ms));
    const cancel = o.clearTimeout || ((t) => clearTimeout(t));
    const root = String(base).replace(/\/+$/, "");
    const url = (c, id) => root + "/docs/" + encodeURIComponent(c) + (id === undefined ? "" : "/" + encodeURIComponent(id));

    async function call(method, c, id, body, only, seen) {
      const init = { method, credentials: "same-origin", cache: "no-store", headers: Object.assign({}, only) };
      if (body !== undefined) { init.headers["content-type"] = "application/json"; init.body = JSON.stringify(body); }
      // A request that never answers would hold its path's poll for good, with the last
      // answer still on screen: give up after one poll's length and say so.
      const stop = typeof AbortController === "function" ? new AbortController() : null;
      let late = null;
      if (stop) { init.signal = stop.signal; late = setTimeout(() => stop.abort(), pollSeconds * 1000); }
      let r;
      try { r = await get(url(c, id), init); }
      catch (error) {
        if (!stop || !stop.signal.aborted) throw error;
        const e = new Error("no answer in " + pollSeconds + " s"); e.code = "timeout"; throw e;
      }
      finally { if (late !== null) clearTimeout(late); }
      if (method === "GET" && id !== undefined && r.status === 404) return null;
      if (!r.ok) {
        const e = new Error(r.status === 401 || r.status === 403 ? "signed out (" + r.status + ")" : "the server answered " + r.status);
        e.code = r.status === 401 || r.status === 403 ? "signed-out" : "http-" + r.status;
        throw e;
      }
      const value = r.status === 204 ? null : await r.json();
      if (seen) seen.version = (r.headers && r.headers.get("x-doc-version")) || "";
      return value;
    }
    const snapDoc = (id, data) => ({ id, exists: data !== null && data !== undefined, data: () => data });

    // One poll per path, shared by every subscriber to it.
    const feeds = new Map();
    function feed(key, read) {
      if (feeds.has(key)) return feeds.get(key);
      const subs = new Set();
      let timer = null, running = false, again = false;
      function schedule() {
        if (timer !== null || !subs.size) return;
        timer = later(() => { timer = null; now(); }, pollSeconds * 1000);
      }
      async function now() {
        if (!subs.size) return;
        if (timer !== null) { cancel(timer); timer = null; }
        if (page && page.hidden) return;  // resumed by visibilitychange
        if (running) { again = true; return; }
        running = true;
        try {
          const value = await read();
          subs.forEach((s) => { try { s.next(value); } catch (e) { /* a listener's bug is its own */ } });
        } catch (error) {
          subs.forEach((s) => { if (s.error) try { s.error(error); } catch (e) { /* ditto */ } });
        } finally {
          running = false;
          if (again) { again = false; now(); } else schedule();
        }
      }
      const f = { subs, now };
      feeds.set(key, f);
      return f;
    }
    if (page && typeof page.addEventListener === "function") {
      page.addEventListener("visibilitychange", () => { if (!page.hidden) feeds.forEach((f) => f.now()); });
    }
    function listen(f, sub) { f.subs.add(sub); f.now(); return () => { f.subs.delete(sub); }; }

    function docFeed(c, id, next, error) {
      const f = feed("d:" + c + "/" + id, async () => { const b = await call("GET", c, id); return b ? b.data : null; });
      return listen(f, { next: (data) => next(snapDoc(id, data)), error });
    }

    function collection(name) {
      const list = () => feed("c:" + name, async () => { const b = await call("GET", name); return (b && Array.isArray(b.docs)) ? b.docs : []; });
      // Each subscriber keeps what it was last shown, so docChanges() names only what moved.
      function subscribe(shape, next, error) {
        const shown = new Map();
        return listen(list(), {
          next: (all) => {
            const docs = shape(all.filter((x) => x && typeof x.id === "string"));
            const changes = [];
            for (const x of docs) {
              const text = JSON.stringify(x.data);
              if (shown.get(x.id) === text) continue;
              changes.push({ type: shown.has(x.id) ? "modified" : "added", doc: snapDoc(x.id, x.data) });
              shown.set(x.id, text);
            }
            const snaps = docs.map((x) => snapDoc(x.id, x.data));
            next({ docs: snaps, docChanges: () => changes, metadata: { fromCache: false }, forEach: (fn) => snaps.forEach(fn) });
          },
          error,
        });
      }
      const query = (order, limit) => ({
        orderBy: (field, dir) => query({ field, dir }, limit),
        limit: (n) => query(order, n),
        onSnapshot: (next, error) => subscribe((docs) => {
          let out = docs.slice();
          if (order) {
            const key = (x) => String(((x.data || {})[order.field]) ?? "");
            const sign = order.dir === "desc" ? -1 : 1;
            out.sort((a, b) => (key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0) * sign);
          }
          return limit > 0 ? out.slice(0, limit) : out;
        }, next, error),
      });
      return Object.assign(query(null, 0), {
        add: async (data) => { const b = await call("POST", name, undefined, data); list().now(); return { id: b && b.id }; },
        doc: (id) => ({
          get: async () => { const b = await call("GET", name, id); return snapDoc(id, b ? b.data : null); },
          set: async (data) => { await call("PUT", name, id, data); list().now(); },
          // Read the document, and write what `make(snapshot)` answers only if nobody wrote
          // it in between (HTTP 412): then read again and ask `make` again. Nothing answered,
          // nothing written. An error from the read has `unread` set.
          change: async (make) => {
            for (let left = CHANGE_TRIES; ; left -= 1) {
              const seen = {};
              let b;
              try { b = await call("GET", name, id, undefined, undefined, seen); } catch (e) { e.unread = true; throw e; }
              const body = make(snapDoc(id, b ? b.data : null));
              if (!body) return false;
              const only = !b ? { "if-none-match": "*" } : seen.version ? { "if-match": '"' + seen.version + '"' } : {};
              try { await call("PUT", name, id, body, only); }
              catch (e) { if (e.code === "http-412" && left > 1) continue; throw e; }
              list().now();
              return true;
            }
          },
          onSnapshot: (next, error) => docFeed(name, id, next, error),
        }),
      });
    }

    function doc(path) {
      const [c, id] = String(path).split("/");
      return {
        set: async (data) => { await call("PUT", c, id, data); },
        onSnapshot: (next, error) => docFeed(c, id, next, error),
      };
    }
    // Read every watched path again now (the page was restored, or its person asked).
    const refresh = () => { feeds.forEach((f) => f.now()); };
    return { collection, doc, refresh };
  }
  return { make };
})();
"""


#: The console's one script. It loads nothing from anywhere: the only thing it talks to
#: is the host's ``db`` capability, or on a page with a :class:`ConsoleStore` the owner's
#: own store through :data:`HTTP_STORE_SCRIPT`, and when neither is there it leaves the
#: page exactly as the static one. Everything read back from the store is untrusted and rendered as text.
#:
#: Two halves. **Intents** (Ask, Tell, Start work here, Refresh) are instructions, queued in
#: ``intents`` for the watching session. **Attention** (Seen, Later, Done, Note, Seen above)
#: is the person's record, written whole to ``attention/<item id>`` and drawn at once,
#: never waiting for the watcher (crowsnest#56). A document the page's ``db`` holds redraws
#: its row only when it is newer than the record the page was rendered from. Nothing is
#: re-sorted while the page is open: a row put off moves into *Later*, one marked done is
#: hidden, and Undo puts either back where it stood.
CONSOLE_SCRIPT = r"""
(async () => {
  const A = cnAttention;
  const NOTE = "note";
  const status = document.getElementById("console-status");
  const say = (t) => { if (status) status.textContent = t; };
  const codeOf = (e) => (e && (e.code || e.message)) || String(e);
  const drafts = new WeakMap();  // .acts -> {kind: text}: what was typed for each kind
  const host = document.querySelector(".console");
  const served = host && host.dataset.consoleUrl;
  let db = null;
  if (served) {
    db = cnHttpStore.make(served, { pollSeconds: Number(host.dataset.pollSeconds) || 20 });
  } else {
    const use = window.claude && window.claude.use;
    if (typeof use !== "function") { say("console off: this copy of the page is not in the claude.ai viewer"); return; }
    try { db = await window.claude.use("db"); } catch (e) { db = null; }
    if (!db) { say("console off: open this page in the claude.ai viewer to act from it"); return; }
  }
  document.querySelectorAll("[data-console]").forEach((el) => { el.hidden = false; });
  const arm = document.getElementById("attention-arm");
  say(arm
    ? "console on: Seen, Later, Done and Note are saved as you tap; Ask, Tell and Start are queued for the crowsnest session"
    : "console on: every action is queued for the crowsnest session, which polls while you use this page");
  const attention = attend(arm);
  watchHeartbeat(document.getElementById("console-heartbeat"));
  watchLive(document.getElementById("live-status"));

  // A row's one text box serves Tell, Start and Note, and keeps a draft for each.
  function openBox(acts, kind, placeholder, initial) {
    const box = acts.querySelector("textarea"), send = acts.querySelector("[data-kind=send]");
    if (!box || !send) return;
    const saved = drafts.get(acts) || {};
    if (acts.dataset.pending) saved[acts.dataset.pending] = box.value;
    drafts.set(acts, saved);
    acts.dataset.pending = kind;
    box.value = Object.prototype.hasOwnProperty.call(saved, kind) ? saved[kind] : initial;
    box.placeholder = placeholder;
    box.hidden = false;
    send.hidden = false;
    box.focus();
  }
  function closeBox(acts) {
    const box = acts.querySelector("textarea"), send = acts.querySelector("[data-kind=send]");
    const saved = drafts.get(acts);
    if (saved) delete saved[acts.dataset.pending || ""];
    box.value = ""; box.hidden = true; send.hidden = true; acts.dataset.pending = "";
  }

  const intents = db.collection("intents");
  async function submit(kind, session, home, text) {
    const at = new Date().toISOString();
    try {
      await intents.add({ kind, session, home, text, at, status: "queued", source: "console" });
      say("queued " + kind + (session ? " for " + session : "") + " at " + at.slice(11, 19) + " UTC");
    } catch (e) { say("could not queue: " + codeOf(e)); }
  }
  document.querySelectorAll(".acts").forEach((acts) => {
    const session = acts.dataset.session || "", home = acts.dataset.home || "";
    if (acts.dataset.reachable === "0") {
      acts.querySelectorAll('button[data-kind="ask"],button[data-kind="tell"]').forEach((b) => { b.hidden = true; });
      const note = acts.querySelector(".unreachable"); if (note) note.hidden = false;
    }
    acts.querySelectorAll("button[data-kind]").forEach((b) => b.addEventListener("click", () => {
      const kind = b.dataset.kind, pending = acts.dataset.pending || "";
      if (kind === "tell" || kind === "start") {
        openBox(acts, kind, kind === "tell" ? "what to tell " + session : "what to start in " + session + "'s directory", "");
        return;
      }
      if (kind === "send") {
        const box = acts.querySelector("textarea");
        if (pending === NOTE) { if (attention) attention.saveNote(acts.closest("li"), box.value); closeBox(acts); return; }
        const text = box.value.trim(); if (!text || !pending) return;
        submit(pending, session, home, text); closeBox(acts); return;
      }
      submit(kind, session, home, "");
    }));
  });
  const refresh = document.querySelector("[data-kind=refresh]");
  if (refresh) refresh.addEventListener("click", () => submit("refresh", "", "", ""));
  // A Check button on an Owed row (#512): one ask with the fixed brief the page was
  // rendered with, from its own source so the courier can hold it for the owner's tap.
  document.querySelectorAll("button[data-check]").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    const at = new Date().toISOString();
    try {
      await intents.add({ kind: "ask", session: b.dataset.target || "", home: "", text: b.dataset.text || "",
        at, status: "queued", source: b.dataset.source || "" });
      say("queued a check at " + at.slice(11, 19) + " UTC: it waits in Approvals if the courier holds it");
    } catch (e) { b.disabled = false; say("could not queue: " + codeOf(e)); }
  }));
  const log = document.getElementById("console-log");

  // Held voice messages (#137): an intent the courier is holding for this page's owner,
  // drawn with its exact text and target and two buttons. A tap queues a document of
  // kind approve or decline that names the intent and repeats the session and text shown
  // here; the courier delivers only when they match what it holds. The card goes when the
  // intent's own document stops saying "pending".
  const approvals = document.querySelector("[data-approvals]");
  const approvalList = approvals && approvals.querySelector("ul");
  function paintApproval(doc, d) {
    if (!approvalList) return;
    const id = "approval-" + doc.id;
    const old = document.getElementById(id);
    const pending = d.delivery === "approval" && d.approval && d.approval.state === "pending";
    if (!pending) { if (old) old.remove(); approvals.hidden = !approvalList.children.length; return; }
    if (old) return;
    const li = document.createElement("li"); li.id = id;
    const to = document.createElement("p"); to.className = "to";
    // A held action reaches no session: its card names the action where a message's names its target.
    const target = d.kind === "action" && d.action ? "action " + String(d.action.name || "?") : "to \u201c" + (d.session || "?") + (d.home ? "@" + d.home : "") + "\u201d";
    to.textContent = "from " + (d.source || "?") + " " + target
      + " · " + (d.kind || "tell") + " · asked " + String((d.approval && d.approval.asked_at) || "").slice(11, 16)
      + " UTC · expires " + String((d.approval && d.approval.expires_at) || "").slice(11, 16) + " UTC";
    const words = document.createElement("p"); words.className = "words"; words.textContent = String(d.text || "");
    const acts = document.createElement("div"); acts.className = "acts";
    const send = async (kind) => {
      acts.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      try {
        await intents.add({ kind, of: doc.id, session: d.session || "", home: d.home || "", text: d.text || "",
          at: new Date().toISOString(), status: "queued", source: "console" });
        say(kind + " sent: the courier carries it within a minute");
        // A tap the courier refused leaves the card as it was: offer the buttons again.
        setTimeout(() => {
          if (document.getElementById(id)) {
            acts.querySelectorAll("button").forEach((b) => { b.disabled = false; });
            say("no answer to the " + kind + " yet: tap again, or reload the page");
          }
        }, 90000);
      } catch (e) {
        acts.querySelectorAll("button").forEach((b) => { b.disabled = false; });
        say("could not send " + kind + ": " + codeOf(e));
      }
    };
    [["approve", "Approve"], ["decline", "Decline"]].forEach(([kind, label]) => {
      const b = document.createElement("button"); b.type = "button"; b.textContent = label;
      b.addEventListener("click", () => send(kind)); acts.appendChild(b);
    });
    li.append(to, words, acts);
    approvalList.prepend(li); approvals.hidden = false;
  }

  // A link to the held messages (#approvals, or #approvals/<intent id> for one of them):
  // the section is drawn after the store answers, so the browser's own jump to the anchor
  // found it hidden and stayed at the top. Land here instead, once per link, after each
  // answer; say plainly when nothing waits, or when the one linked is no longer waiting.
  const approvalEmpty = approvals && approvals.querySelector(".approvals-empty");
  let landedOn = "";
  const lastDocs = new Map();
  function linkedApproval() {
    let h = "";
    try { h = decodeURIComponent(location.hash.slice(1)); } catch (e) { return null; }
    if (h === "approvals") return "";
    return h.indexOf("approvals/") === 0 ? h.slice("approvals/".length) : null;
  }
  function landApprovals() {
    if (!approvals || !approvalList) return;
    const want = linkedApproval();
    if (want === null) return;
    const card = want ? document.getElementById("approval-" + want) : null;
    let note = "";
    if (want && !card) {
      const d = lastDocs.get(want);
      note = d
        ? "That message is not waiting any more" + (d.answer ? ": " + d.answer : ".")
        : "That message is not on this page yet: reload in a minute, or open the machine "
          + "that holds it (the first tab); it may also have been decided already.";
    } else if (!approvalList.children.length) {
      note = "No approvals waiting.";
    }
    if (approvalEmpty) { approvalEmpty.textContent = note; approvalEmpty.hidden = !note; }
    approvals.hidden = false;
    approvalList.querySelectorAll("li.is-target").forEach((li) => li.classList.remove("is-target"));
    if (card) card.classList.add("is-target");
    if (landedOn === location.hash) return;
    landedOn = location.hash;
    (card || approvals).scrollIntoView({ block: "start" });
  }
  if (typeof addEventListener === "function") {
    addEventListener("hashchange", () => { landedOn = ""; landApprovals(); });
  }

  function paint(doc) {
    const d = doc.data ? doc.data() : null; if (!d) return;
    lastDocs.set(doc.id, d);
    paintApproval(doc, d);
    const id = "intent-" + doc.id;
    const line = (d.kind || "?") + " · " + (d.status || "queued") + (d.text ? " · " + d.text : "") + (d.answer ? " — " + d.answer : "");
    let home = null;
    if (d.session) {
      const key = window.CSS && CSS.escape ? CSS.escape(String(d.session)) : String(d.session).replace(/["\\]/g, "\\$&");
      try { home = document.querySelector('.acts[data-session="' + key + '"] .answers'); } catch (e) { home = null; }
    }
    if (!home) home = log;
    if (!home) return;
    let li = document.getElementById(id);
    if (!li) { li = document.createElement("li"); li.id = id; home.prepend(li); }
    li.textContent = ""; const b = document.createElement("b"); b.textContent = String(d.at || "").slice(11, 16) + " "; li.appendChild(b);
    li.appendChild(document.createTextNode(line));
  }
  try {
    // Every intent is looked at for a held message; only the 60 newest are listed in the
    // log. Cutting to 60 first hid a held message behind 60 newer intents.
    intents.orderBy("at", "desc").onSnapshot((snap) => {
      const docs = snap && snap.docs ? snap.docs : [];
      const all = docs.length ? docs : (snap && typeof snap.forEach === "function" ? (() => { const a = []; snap.forEach((x) => a.push(x)); return a; })() : []);
      all.forEach((doc, i) => {
        if (i < 60) return paint(doc);
        const d = doc.data ? doc.data() : null; if (!d) return;
        lastDocs.set(doc.id, d); paintApproval(doc, d);
      });
      landApprovals();
    }, (err) => say("console lost its feed: " + codeOf(err)));
  } catch (e) { say("console cannot subscribe: " + codeOf(e)); }

  // When crowsnest last looked: the page's console/heartbeat document, judged against the
  // tick the page carries. Absent, older than two ticks, or dated ahead of this device's
  // clock, the line says what waits.
  function watchHeartbeat(line) {
    const tick = line ? Number(line.dataset.tickSeconds) : NaN;
    if (!line || !(tick > 0)) return;
    let read = false, last = NaN;
    const paintBeat = () => {
      if (!read) return;
      if (Number.isNaN(last)) {
        line.textContent = "crowsnest has not looked at this page yet: terminal changes and queued actions wait";
        return;
      }
      const age = (Date.now() - last) / 1000;
      // Any negative age, as with the live chips (#88): with a tick of slack a clock one
      // tick fast reads as "crowsnest last looked 0 s ago", which is the docstring's
      // "dated ahead of this device's clock" case saying the opposite of what it means.
      if (age < 0) {
        line.textContent = "crowsnest's last look is dated " + (age > -1 ? "" : A.since(-age) + " ")
          + "ahead of this device's clock, so it cannot tell whether crowsnest is looking: terminal changes and queued actions may wait";
        return;
      }
      line.textContent = "crowsnest last looked " + A.since(age) + " ago"
        + (age < 2 * tick ? "" : ": terminal changes and queued actions wait");
    };
    const lost = (error) => { read = false; line.textContent = "cannot tell when crowsnest last looked: " + codeOf(error); };
    try {
      db.doc("console/heartbeat").onSnapshot((snap) => {
        const data = snap && snap.exists && typeof snap.data === "function" ? snap.data() : null;
        read = true;
        last = data ? A.instant(data.at) : NaN;
        paintBeat();
      }, lost);
    } catch (e) { lost(e); return; }
    setInterval(paintBeat, tick * 1000);
  }

  // Live status (#58): the page's live/roster document, one chip per row matched by
  // address, painted by cnLive.present. Before the document is read, and when there is
  // none, the chips stay hidden and the snapshot's own chips speak. A lost feed keeps the
  // last document, which then greys on its own as it ages.
  function watchLive(line) {
    const tick = line ? Number(line.dataset.tickSeconds) : NaN;
    const every = line ? Number(line.dataset.repaintSeconds) : NaN;
    if (!line || !(tick > 0) || !(every > 0)) return;
    const chips = [...document.querySelectorAll("[data-live-chip]")];
    const addresses = chips.map((el) => el.dataset.address || "");
    let read = false, data = null, trouble = "";
    const paintLive = () => {
      if (!read) return;
      const shown = cnLive.present(data, Date.now(), tick, addresses);
      line.textContent = shown.line + trouble;
      shown.chips.forEach((chip, i) => {
        const el = chips[i];
        if (!chip) { el.hidden = true; return; }
        el.textContent = chip.text;
        el.title = chip.title;
        el.className = "chip chip--live" + (chip.tone ? " chip--" + chip.tone : "") + " is-" + chip.state;
        el.hidden = false;
      });
    };
    const lost = (error) => {
      read = true;
      trouble = "; its feed was lost (" + codeOf(error) + "), so what is shown ages from here";
      paintLive();
    };
    try {
      db.doc("live/roster").onSnapshot((snap) => {
        read = true;
        trouble = "";
        data = snap && snap.exists && typeof snap.data === "function" ? (snap.data() || null) : null;
        paintLive();
      }, lost);
    } catch (e) { lost(e); return; }
    setInterval(paintLive, every * 1000);
  }

  // The attention arm. Returns null, and leaves its buttons hidden, on a page without it.
  function attend(arm) {
    const sheet = document.getElementById("later-sheet");
    const toast = document.getElementById("attention-toast");
    if (!arm || !sheet || !toast) return null;
    const hours = { eveningHour: Number(sheet.dataset.eveningHour), morningHour: Number(sheet.dataset.morningHour) };
    const maxSnoozes = Number(sheet.dataset.maxSnoozes);
    const toastMs = Number(toast.dataset.seconds) * 1000;
    const collection = db.collection("attention");
    const rows = new Map();       // item id -> its rows, in page order (an identity may give several)
    const drawn = new Map();      // row -> how the page rendered it
    const known = new Map();      // item id -> {record, ext}: the newest document read or written
    const displayed = new Map();  // row -> the record it is drawn from now; absent: as rendered
    const slots = new Map();      // row -> where it stood before this page put it off
    let writing = Promise.resolve();  // every write waits for the one before it
    let sheetRow = null, toastTimer = 0, undoable = [], lit = false;
    const at = (record) => (record && record.updated_at ? A.instant(record.updated_at) : -Infinity);
    // The review band's lines (#59) name an item and carry its revision, but are not rows:
    // nothing redraws or moves them, and an item handled and hidden has a line and no row.
    const reviewLines = new Set([...document.querySelectorAll("li[data-item][data-review-rev]")]
      .filter((el) => A.isItemId(el.dataset.item)));
    const linesOf = (item) => [...reviewLines].filter((line) => line.dataset.item === item);
    const rowsOf = (item) => rows.get(item) || [];
    const isRow = (el) => Boolean(el) && (rowsOf(el.dataset.item).includes(el) || reviewLines.has(el));
    const revOf = (el) => el.dataset.rev || el.dataset.reviewRev;
    const recordOf = (el) => (known.get(el.dataset.item) || {}).record || null;
    const seenAsOf = (el) => A.seenAsOf(el.dataset.group, el.dataset.why);

    document.querySelectorAll("li[data-item][data-rev]").forEach((el) => {
      const item = el.dataset.item;
      if (!A.isItemId(item)) return;
      rows.set(item, [...rowsOf(item), el]);
      drawn.set(el, {
        className: el.className,
        shown: el.dataset.shown || A.NEW,
        updated: el.dataset.updated ? A.instant(el.dataset.updated) : -Infinity,
      });
    });

    // What the page drew from the record it was rendered with: the dot, a full row's
    // back/plan/note lines, and a one-line row's marks (`data-drawn`).
    const RENDERED = ["back", "plan", "note"];
    function renderedMarks(el) {
      const marks = [...el.querySelectorAll(".dot, [data-drawn]")];
      el.querySelectorAll(".body > p.line:not(.live)").forEach((line) => {
        const tag = line.querySelector(".tag");
        if (tag && RENDERED.includes(tag.textContent)) marks.push(line);
      });
      return marks;
    }
    // A question is read once marked Seen, Later or Done; a running turn is never counted.
    const READ = [A.SEEN, A.LATER, A.DONE];
    // `data-by-reply`: the person typed after the answer, or none came (#233); the page's
    // register counts answers not read, as report._answers_unread does.
    const unread = (li) => !li.classList.contains("qrow--pending") && !li.hasAttribute("data-by-reply") && !li.hasAttribute("data-uncounted") && !READ.includes(li.dataset.live || li.dataset.shown);
    function recount(block) {
      if (!block) return;
      const count = block.id === "questions"
        ? [...block.querySelectorAll("li.qrow")].filter(unread).length
        : [...block.querySelectorAll("li[id^='session-']")].filter((li) => !li.hidden).length;
      const figure = block.querySelector(".figure");
      if (figure) figure.textContent = String(count);
      // The board's legend carries the same figure (#109); the live Later block has none.
      const cell = document.querySelector(`.legend a[href="#${block.id}"]`);
      if (cell) {
        cell.querySelector("b").textContent = String(count);
        cell.parentElement.classList.toggle("is-zero", count === 0);
      }
      if (block.classList.contains("later-live")) block.hidden = count === 0;
    }
    function laterBlock() {
      const found = document.getElementById("later");
      if (found) return found;
      // The head is the page's own `<template id="later-head">`, which Python builds with
      // the same `_register` as every other register (#94): this script holds no copy of
      // it. The block is the script's own to show and hide, so it takes the class
      // that is its own (`later-live`) in place of the template's neutral tone.
      const template = document.getElementById("later-head");
      if (!template) return null;
      const block = template.content.firstElementChild.cloneNode(true);
      block.classList.replace("register--live", "later-live");
      const working = document.getElementById("working");
      if (working) working.after(block); else document.querySelector("main").append(block);
      return block;
    }
    function listIn(block, el) {
      const thin = el.classList.contains("thin");
      let list = block.querySelector(thin ? "ul.thins" : "ol.ledger");
      if (!list) {
        list = document.createElement(thin ? "ul" : "ol");
        list.className = thin ? "thins" : "ledger";
        block.append(list);
      }
      return list;
    }
    function putAway(el) {
      if (slots.has(el) || drawn.get(el).shown === A.LATER) return;
      // A page without its Later template (a host that strips <template>) leaves the row
      // where it is: shown, never lost.
      const block = laterBlock();
      if (!block) return;
      const slot = document.createComment("put off from this page");
      el.before(slot);
      slots.set(el, slot);
      listIn(block, el).append(el);
    }
    function bringBack(el) {
      const slot = slots.get(el);
      if (!slot) return;
      slot.replaceWith(el);
      slots.delete(el);
    }
    function clock(ms) {
      const when = new Date(ms), today = new Date();
      const two = (n) => String(n).padStart(2, "0");
      const time = two(when.getHours()) + ":" + two(when.getMinutes());
      if (when.toDateString() === today.toDateString()) return time;
      return when.getFullYear() + "-" + two(when.getMonth() + 1) + "-" + two(when.getDate()) + " " + time;
    }
    function wakes(later) {
      if (later.until === null) return "put off until it changes";
      return "put off until " + clock(A.instant(later.until)) + (later.on_change ? " or it changes" : "");
    }
    function addLive(el, shown, record) {
      let said = "";
      if (drawn.get(el).shown === A.LATER && shown !== A.LATER) said = "back: it returns to its register when this page next loads";
      else if (shown === A.CHANGED) said = "changed since you last looked";
      else if (shown === A.WOKE) said = "back from later";
      else if (shown === A.LATER) said = wakes(record.later);
      const back = shown === A.CHANGED || shown === A.WOKE;
      const plan = back && record.state === A.LATER && record.later ? record.later.plan : "";
      const note = record.note ? A.firstLine(record.note.text) : "";
      const lines = [["state", said], ["plan", plan], ["note", note]].filter(([, text]) => text);
      const body = el.querySelector(".body");
      if (!body) {
        const line = el.querySelector(".thin-ask") || el;
        for (const [tag, text] of lines) {
          const mark = document.createElement("span");
          mark.className = "live";
          mark.textContent = " · " + (tag === "state" ? "" : tag + " ") + text;
          line.append(mark);
        }
        return;
      }
      const acts = body.querySelector(".acts");
      for (const [tag, text] of lines) {
        const line = document.createElement("p");
        line.className = "line live";
        const label = document.createElement("span");
        label.className = "tag";
        label.textContent = tag;
        const value = document.createElement("code");
        value.textContent = text;
        line.append(label, value);
        body.insertBefore(line, acts);
      }
    }

    // A row's tile on the board dims, lifts and hides with it, where it stands (B3).
    function followTile(el) {
      if (el.id) document.querySelectorAll(`.tiles a[href="#${el.id}"]`).forEach((link) => follow(el, link.parentElement));
    }
    function follow(el, tile) {
      if (tile.dataset.drawn === undefined) tile.dataset.drawn = tile.className;
      const shown = el.dataset.live;
      if (shown === undefined) {
        tile.className = tile.dataset.drawn;
        tile.hidden = false;
        return;
      }
      tile.classList.remove("tile--seen");
      tile.classList.toggle("is-seen", shown === A.SEEN || shown === A.LATER);
      tile.hidden = shown === A.DONE;
    }

    // Draw a row from `record`, or as the page rendered it when `record` is null.
    function apply(el, record) {
      const from = el.closest(".register");
      el.querySelectorAll(".live").forEach((node) => node.remove());
      if (record === null) {
        displayed.delete(el);
        bringBack(el);
        el.className = drawn.get(el).className;
        el.hidden = false;
        delete el.dataset.live;
        renderedMarks(el).forEach((node) => { node.hidden = false; });
        linesOf(el.dataset.item).forEach((line) => line.classList.remove("is-seen"));
      } else {
        const shown = A.present(el.dataset.rev, record, Date.now());
        // An open sheet moves with its row -- or sits in one of the item's review lines --
        // and closes only when the item leaves the page.
        if (sheetRow && sheetRow.dataset.item === el.dataset.item && shown === A.DONE) closeSheet();
        // Put off or done, the item leaves the review band on the next load: its lines dim now.
        linesOf(el.dataset.item).forEach((line) => line.classList.toggle("is-seen", shown === A.LATER || shown === A.DONE));
        displayed.set(el, record);
        el.dataset.live = shown;
        renderedMarks(el).forEach((node) => { node.hidden = true; });
        for (const state of [A.SEEN, A.CHANGED, A.WOKE]) {
          el.classList.remove("row--" + state);
          el.classList.toggle("is-" + state, shown === state);
        }
        el.hidden = shown === A.DONE;
        // A question put off dims where it stands (#129); a session goes to Later.
        if (shown === A.LATER && !el.classList.contains("qrow")) putAway(el); else bringBack(el);
        addLive(el, shown, record);
      }
      followTile(el);
      recount(from);
      recount(el.closest(".register"));
    }

    // A review line tapped stays dim while resolved, or while its item is put off or done on
    // the page however that came about (a row's own Later, say, before an undone line tap).
    function dimLines(entry, resolved) {
      const away = entry.rows.some((row) => {
        const shown = row.dataset.live || drawn.get(row).shown;
        return shown === A.LATER || shown === A.DONE;
      });
      entry.lines.forEach((line) => line.classList.toggle("is-seen", resolved || away));
    }

    // Write the whole document; every write waits for the one before it. What another page
    // keeps in the document's ext under its own stamp (an item's labels) is read back first,
    // where the store can be asked for one document, so this write does not undo it.
    function save(item, record, ext) {
      const ref = collection.doc(item);
      const next = writing.catch(() => undefined).then(async () => {
        let kept = ext;
        if (typeof ref.change === "function") {
          try {
            return await ref.change((snap) => A.asDoc(item, record, A.keepStamped(ext, snap.exists ? A.extOf(snap.data()) : null)));
          } catch (e) { if (!e || !e.unread) throw e; /* unread: the write still goes, below */ }
        } else if (typeof ref.get === "function") {
          try {
            const snap = await ref.get();
            const has = snap && (typeof snap.exists === "function" ? snap.exists() : snap.exists);
            kept = A.keepStamped(ext, has ? A.extOf(snap.data()) : null);
          } catch (e) { /* the write still goes: the record is what the tap was for */ }
        }
        return ref.set(A.asDoc(item, record, kept));
      });
      writing = next;
      return next;
    }
    // Apply `transition` once per item among `els`, and redraw every row of that item.
    // `display` (Undo's) says what each row is drawn from instead of the new record.
    // A review line tapped dims until the page next loads; `resolve: false` (Undo's) lifts it.
    function act(els, transition, message, { undo = true, display = null, resolve = true } = {}) {
      const now = Date.now();
      const acted = [], items = new Set();
      for (const el of els) {
        const item = el.dataset.item;
        if (items.has(item)) continue;
        items.add(item);
        const before = known.get(item) || { record: null, ext: null };
        let record;
        try { record = transition(before.record, el, now); } catch (e) { say("not done: " + codeOf(e)); continue; }
        const all = rowsOf(item);
        const entry = {
          item, el, lines: reviewLines.has(el) ? linesOf(item) : [], rows: all, record, before, failed: false,
          shownBefore: new Map(all.map((row) => [row, displayed.has(row) ? displayed.get(row) : null])),
        };
        acted.push(entry);
        known.set(item, { record, ext: before.ext });
        for (const row of all) apply(row, display && display.has(row) ? display.get(row) : record);
        dimLines(entry, resolve);
        save(item, record, before.ext).catch((error) => {
          entry.failed = true;
          const current = known.get(item);
          if (current && current.record === record) {
            known.set(item, before);
            for (const row of all) apply(row, entry.shownBefore.get(row));
          }
          dimLines(entry, !resolve);
          say("not saved, so put back: " + codeOf(error));
          notify("Not saved, so put back: " + codeOf(error), []);
        });
      }
      if (acted.length) notify(message(acted.length), undo ? acted : []);
    }
    function notify(text, entries) {
      undoable = entries;
      toast.querySelector("span").textContent = text;
      toast.querySelector("button").hidden = entries.length === 0;
      toast.hidden = false;
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => { toast.hidden = true; undoable = []; }, toastMs);
    }
    toast.querySelector("button").addEventListener("click", () => {
      const saved = undoable.filter((entry) => !entry.failed);
      undoable = [];
      clearTimeout(toastTimer);
      toast.hidden = true;
      // Undo restores what this tap replaced, so it leaves alone an item written since,
      // from another device or another tab.
      const mine = saved.filter((entry) => (known.get(entry.item) || {}).record === entry.record);
      const elsewhere = saved.length - mine.length;
      const leftAlone = elsewhere ? "; " + elsewhere + " changed elsewhere since, left as it is" : "";
      if (!mine.length) { if (elsewhere) notify("Not undone: changed elsewhere since", []); return; }
      const display = new Map();
      mine.forEach((entry) => entry.shownBefore.forEach((shown, row) => display.set(row, shown)));
      act(mine.map((entry) => entry.el), (record, el, now) => A.undo(record, now),
        (n) => (n === 1 ? "Undone" : "Undone: " + n + " rows") + leftAlone, { undo: false, display, resolve: false });
    });

    // Read: one subscription. A document redraws its rows only when it is newer than what
    // this page knows and than the record the page was rendered from; a deleted one draws
    // them as rendered.
    function take(doc, removed) {
      const item = doc && doc.id;
      if (!A.isItemId(item)) return;
      if (removed) {
        known.set(item, { record: null, ext: null });
        rowsOf(item).forEach((el) => apply(el, null));
        return;
      }
      const data = typeof doc.data === "function" ? doc.data() : undefined;
      const record = A.readRecord(data);
      const mine = known.get(item);
      if (record === null) { if (!mine) known.set(item, { record: null, ext: null }); return; }
      if (mine && mine.record && (mine.record.updated_at === record.updated_at || at(mine.record) > at(record))) return;
      known.set(item, { record, ext: A.extOf(data) });
      for (const el of rowsOf(item)) {
        if (drawn.get(el).updated > at(record)) continue;
        apply(el, record);
      }
    }
    function light() {
      if (lit) return;
      lit = true;
      document.querySelectorAll("button[data-attend],button[data-seen-above],button[data-review],button[data-correct]").forEach((button) => { button.hidden = false; });
    }
    try {
      collection.onSnapshot((snap) => {
        if (snap && typeof snap.docChanges === "function") {
          snap.docChanges().forEach((change) => take(change.doc, change.type === "removed"));
        } else {
          ((snap && snap.docs) || []).forEach((doc) => take(doc, false));
        }
        // A snapshot from the cache may not hold every document yet: a tap then would
        // start from a record the page has not read. The buttons wait for the store's own.
        if (!(snap && snap.metadata && snap.metadata.fromCache)) light();
      }, (error) => say("attention lost its feed: " + codeOf(error)));
    } catch (e) { say("attention cannot subscribe: " + codeOf(e)); return null; }

    function openSheet(el) {
      const acts = el.querySelector(".acts");
      if (!acts) return;
      closeSheet();
      const record = recordOf(el);
      const count = record && record.later ? record.later.count : 0;
      sheet.querySelector('[data-preset="drop"]').hidden = count < maxSnoozes;
      const evening = sheet.querySelector('[data-preset="' + A.EVENING + '"]');
      evening.textContent = A.eveningIsOver(Date.now(), hours.eveningHour) ? evening.dataset.afterEvening : evening.dataset.label;
      sheet.querySelector("[data-on-change]").checked = true;
      sheet.querySelector("[data-plan]").value = "";
      acts.append(sheet);
      sheetRow = el;
      sheet.hidden = false;
    }
    function closeSheet() {
      sheet.hidden = true;
      arm.append(sheet);
      sheetRow = null;
    }
    sheet.querySelectorAll("button[data-preset]").forEach((button) => button.addEventListener("click", () => {
      const el = sheetRow, preset = button.dataset.preset;
      const onChange = sheet.querySelector("[data-on-change]").checked;
      const plan = sheet.querySelector("[data-plan]").value;
      closeSheet();
      if (!isRow(el) || preset === "cancel") return;
      putOff(el, preset, onChange, plan);
    }));
    function putOff(el, preset, onChange, plan) {
      act([el], (record, row, now) => {
        const until = preset === "drop" ? null : A.laterUntil(preset, now, hours);
        return A.later(record, revOf(row), now, { until, onChange: until === null || onChange, plan, seenAs: seenAsOf(row) });
      }, () => (preset === "drop" ? "Dropped: back only when it changes" : "Put off: in Later, below"));
    }

    function openNote(el) {
      const acts = el.querySelector(".acts");
      if (!acts) return;
      const record = recordOf(el);
      openBox(acts, NOTE, "a note to yourself; crowsnest never acts on it. Empty removes it",
        record && record.note ? record.note.text : "");
    }
    function saveNote(el, text) {
      if (!isRow(el)) return;
      const kept = A.strip(text || ""), record = recordOf(el);
      if (!kept && !(record && record.note)) return;
      act([el], (before, row, now) => A.note(before, text, now), () => (kept ? "Note saved" : "Note removed"));
    }

    // Until the store has answered, a press is refused even if it reaches a hidden button
    // (a script, an assistive tool): it would start from a record the page has not read.
    document.querySelectorAll("button[data-attend]").forEach((button) => button.addEventListener("click", () => {
      const el = button.closest("li[data-item]");
      if (!lit || !isRow(el)) return;
      const kind = button.dataset.attend;
      if (kind === A.SEEN) {
        act([el], (record, row, now) => A.seen(record, row.dataset.rev, now, seenAsOf(row)), () => "Seen: dimmed until it changes");
      } else if (kind === A.DONE) {
        act([el], (record, row, now) => A.done(record, row.dataset.rev, now, seenAsOf(row)), () => "Done: hidden until it changes");
      } else if (kind === A.LATER) {
        openSheet(el);
      } else if (kind === NOTE) {
        openNote(el);
      }
    }));

    // A question's corrections (#129): a note saying what was wrong, which the next render
    // reads back. "not a question" also files it; "wrong pair" names the answer it is said
    // of (`data-answer`, a digest), so a new answer shows again. The words are
    // report.NOT_A_QUESTION and report.WRONG_PAIR.
    document.querySelectorAll("button[data-correct]").forEach((button) => button.addEventListener("click", () => {
      const el = button.closest("li[data-item]");
      if (!lit || !isRow(el)) return;
      if (button.dataset.correct === "question") {
        act([el], (record, row, now) => A.done(A.note(record, "not a question", now), row.dataset.rev, now, seenAsOf(row)),
          () => "Filed: not a question");
      } else {
        const said = ("wrong pair: " + (el.dataset.answer || "")).trim();
        act([el], (record, row, now) => A.note(record, said, now), () => "Noted: that answer is not this question's");
      }
    }));

    // The review band's resolutions (#59): a row's own transitions, on the item a line names,
    // at the revision the line carries -- so an item handled and hidden can still be re-opened.
    document.querySelectorAll("button[data-review]").forEach((button) => button.addEventListener("click", () => {
      const line = button.closest("li[data-review-rev]");
      if (!lit || !isRow(line)) return;
      const kind = button.dataset.review;
      if (kind === A.LATER) {
        openSheet(line);
      } else if (kind === "drop") {
        putOff(line, "drop", true, "");
      } else if (kind === A.DONE) {
        act([line], (record, row, now) => A.done(record, revOf(row), now, seenAsOf(row)), () => "Done: hidden until it changes");
      } else if (kind === "reopen") {
        act([line], (record, row, now) => A.seen(record, revOf(row), now, seenAsOf(row)), () => "Re-opened: back on the page when it next loads");
      }
    }));

    // Seen above: every row before the button that the person can SEE and has not seen
    // yet. A register head's button leaves its own rows alone; the one at the foot of
    // Quiet takes every row there is. Registers fold (#86), so a row inside a closed one
    // is skipped however far above it sits: marking work seen that was never on screen
    // dims it, drops it from the badge, and nothing says it happened.
    document.querySelectorAll("button[data-seen-above]").forEach((button) => button.addEventListener("click", () => {
      if (!lit) return;
      const unseen = [...rows.values()].flat().filter((el) =>
        (el.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0
        && !el.hidden && !el.closest("#later")
        && (!button.dataset.seenAbove || el.closest("#" + button.dataset.seenAbove))
        && (el.dataset.live || drawn.get(el).shown) !== A.SEEN);
      const folded = unseen.filter((el) => el.closest("details:not([open])"));
      const away = new Set(folded);
      const above = unseen.filter((el) => !away.has(el));
      // Whatever a closed register kept back is said either way: a count the person
      // cannot see is the same silence, whether or not anything else was marked.
      const kept = folded.length ? " (" + folded.length + " left folded)" : "";
      if (!above.length) {
        notify(folded.length ? "Nothing open above is unseen; closed registers left alone"
                             : "Nothing above is unseen", []);
        return;
      }
      act(above, (record, row, now) => A.seen(record, row.dataset.rev, now, seenAsOf(row)),
        (n) => "Seen: " + n + (n === 1 ? " item" : " items") + " above" + kept);
    }));

    return { saveNote };
  }
})();
"""

#: What *Ask* is called wherever it is offered. It says the cost, because *Recap* beside it
#: answers most of the same question from disk for nothing (#58).
ASK_LABEL = "Ask (costs it a turn)"

#: The actions a row offers. ``kind`` is what the intent document carries; the watching
#: session's ``crowsnest-report`` skill says what each one does. *Handled* is now the
#: attention arm's *Done*, which writes the record rather than queueing an intent (#56).
#: *Recap* is answered from disk and never wakes the session; *Ask* spends one of its turns.
ROW_ACTIONS = (
    ("recap", "Recap"),
    ("ask", ASK_LABEL),
    ("tell", "Tell"),
    ("start", "Start work here"),
)

#: What a row offers beside them on a page with the attention arm. Each writes the person's
#: record straight to the page's ``db`` at ``attention/<item id>``, never an intent.
ATTENTION_ACTIONS = (
    (_attention.SEEN, "Seen"),
    (_attention.LATER, "Later"),
    (_attention.DONE, "Done"),
    ("note", "Note"),
)

#: The Later sheet's presets, in the order it shows them (triage-ux 2.5).
LATER_PRESETS = (
    (_attention.SOON, "In 1 hour"),
    (_attention.EVENING, "This evening"),
    (_attention.TOMORROW, "Tomorrow morning"),
    (_attention.ON_CHANGE, "Until it changes"),
)

#: The Later sheet's other two buttons: *Drop it*, which leads once an item has been put
#: off ``max_snoozes`` times and is Later with no time, woken only by a change; and Cancel.
DROP, CANCEL = "drop", "cancel"

#: What a review line offers besides the row's own transitions: a link to the row, and
#: *Re-open* on an item handled here, which marks it seen at its revision so it is back.
#: (The issue calls it Undo; the toast's Undo restores the previous record, a different act.)
OPEN, REOPEN = "open", "reopen"

#: The review band's one-tap resolutions by kind, in the order a line shows them (#59,
#: triage-ux 2.7). Actions in :data:`_INTENT_ACTIONS` queue the console's intents, as a
#: row's buttons do; ``drop``, ``later``, ``done`` and ``reopen`` write the record. An
#: unclassified row's *Recap* is #58's intent: until it lands, the row offers Ask, which a
#: recap answers. #58 adds ``recap`` to :data:`_INTENT_ACTIONS` and swaps it in here.
REVIEW_ACTIONS = {
    _attention.SNOOZED: ((DROP, "Drop"), (_attention.LATER, "Later"), (OPEN, "Open")),
    _attention.STALE: (
        (OPEN, "Answer"),
        (_attention.LATER, "Later"),
        (_attention.DONE, "Done"),
    ),
    _attention.STUCK: (("ask", ASK_LABEL), (_attention.LATER, "Later")),
    _attention.UNMOVED: ((REOPEN, "Re-open"), ("tell", "Tell")),
    # A session that has not said where it stands has usually said plenty: read it first.
    _attention.UNCLASSIFIED: (("recap", "Recap"), (_attention.LATER, "Later")),
}

#: The actions that queue an intent rather than write a record, and those of them that
#: carry text the person types (the line then has the console's text box and Send).
_INTENT_ACTIONS = ("ask", "tell", "recap")
_TEXT_INTENTS = ("tell",)

#: How often the watching session reads the console, in seconds: the skill's ``/loop 30s``.
#: The page calls crowsnest's heartbeat stale past two of these.
CONSOLE_TICK_SECONDS = 30

#: How often the page repaints its live status chips, in seconds, so a document that stops
#: arriving greys its chips on time without a new one to trigger it (#58).
LIVE_REPAINT_SECONDS = 5

#: How long the undo toast stays on screen, in seconds.
TOAST_SECONDS = 8

#: The terminal command shown for a session with no link. ``pre-wrap`` because a browser
#: collapses runs of whitespace in ordinary text, and a name with two spaces in it is a
#: different name once copied with one.
WAY_IN_CSS = """
.way-in{white-space:pre-wrap;overflow-wrap:anywhere}
.way-in-withheld{font-style:italic}
"""

#: The open helper's look (:data:`OPEN_SCRIPT`): the reach button drawn apart from a link
#: (dashed, muted: it copies a command, it does not go anywhere), the toast that says what
#: happened, and the "Where sessions open" panel the script adds to the foot.
OPEN_CSS = """
.way-reach{font:inherit;font-family:var(--mono);font-size:.74rem;line-height:1.3;
  padding:0 .35rem;border:1px dashed var(--ink-soft);background:transparent;
  color:var(--ink-soft);cursor:pointer}
.way-reach:hover,.way-reach:focus-visible{border-style:solid;color:var(--ink)}
.way-toast{position:fixed;left:50%;bottom:max(1rem,env(safe-area-inset-bottom));
  transform:translateX(-50%);z-index:20;max-width:min(36rem,calc(100% - 2rem));
  padding:.6rem .8rem;font-family:var(--mono);font-size:.78rem;line-height:1.45;
  background:var(--ink);color:var(--surface)}
.way-toast[hidden]{display:none}
.way-toast code{overflow-wrap:anywhere;color:inherit;background:transparent;font-size:1em}
.way-toast a{color:inherit;text-decoration:underline}
.way-toast button{font:inherit;background:transparent;color:inherit;margin-left:.6rem;
  border:1px solid currentColor;padding:.1rem .4rem;cursor:pointer}
.open-prefs{margin-top:.8rem;font-size:.85rem}
.open-prefs summary{cursor:pointer;font-family:var(--mono);font-size:.72rem;
  letter-spacing:.08em;text-transform:uppercase}
.open-prefs label{display:flex;flex-wrap:wrap;gap:.3rem .6rem;align-items:baseline;
  margin-top:.4rem}
.open-prefs select{font:inherit}
"""

#: The open helper (crowsnest#104): how a reader gets from a row to its session.
#:
#: * **Account routing.** A session belongs to one account, and a browser is often signed
#:   in to only one. The reader says, per home, which browser that account lives in
#:   ("Where sessions open", in the foot; kept in this browser's ``localStorage`` and
#:   nowhere else). A click on ``open`` for a home set to another browser copies the link
#:   and says to paste it there -- a page cannot start another browser. Unset, or set to
#:   this one, the link just opens in a new tab.
#: * **Reach.** A session without Remote Control has no link, only the ``crowsnest open``
#:   command. Its button copies the command and says what it does, and that turning
#:   Remote Control on in that session gives it a link. The page remembers the session
#:   (two hours) and, on a later render where it has a link, says so with the link.
#:
#: Loads nothing, sends nothing; every storage access is guarded, so a browser that
#: refuses storage still gets the links and the buttons.
OPEN_SCRIPT = r"""
(() => {
  const PREFS = "crowsnest.open.v1", PENDING = "crowsnest.pending.v1";
  const PENDING_MS = 2 * 3600 * 1000;
  const BROWSERS = ["Chrome", "Safari", "Firefox", "Edge"];
  const load = (key) => {
    try { const v = JSON.parse(localStorage.getItem(key) || "null"); return v && typeof v === "object" ? v : {}; }
    catch (e) { return {}; }
  };
  const save = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) {} };
  const ua = navigator.userAgent || "";
  const here = /Edg(e|iOS|A)?\//.test(ua) ? "Edge" : /Firefox\/|FxiOS\//.test(ua) ? "Firefox"
    : /Chrome\/|CriOS\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "";
  let toast = null, timer = 0;
  function say(parts, ms) {
    if (!toast) {
      toast = document.createElement("div");
      toast.className = "way-toast";
      toast.setAttribute("role", "status");
      document.body.appendChild(toast);
    }
    toast.textContent = "";
    for (const part of parts) {
      if (part) toast.appendChild(typeof part === "string" ? document.createTextNode(part) : part);
    }
    const close = document.createElement("button");
    close.type = "button";
    close.textContent = "close";
    close.addEventListener("click", () => { toast.hidden = true; });
    toast.appendChild(close);
    toast.hidden = false;
    clearTimeout(timer);
    timer = setTimeout(() => { toast.hidden = true; }, ms || 15000);
  }
  function code(text) { const c = document.createElement("code"); c.textContent = text; return c; }
  function link(href, text) {
    const a = document.createElement("a");
    a.href = href; a.target = "_blank"; a.rel = "noopener"; a.textContent = text;
    return a;
  }
  async function copy(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) {}
    try {
      const t = document.createElement("textarea");
      t.value = text; t.setAttribute("readonly", ""); t.style.position = "fixed"; t.style.opacity = "0";
      document.body.appendChild(t); t.select();
      const ok = document.execCommand("copy");
      t.remove();
      return ok;
    } catch (e) { return false; }
  }
  document.addEventListener("click", async (event) => {
    const el = event.target && event.target.closest ? event.target.closest("[data-way]") : null;
    if (!el) return;
    const home = el.dataset.home || "";
    if (el.dataset.way === "open") {
      const want = (load(PREFS).homes || {})[home] || "";
      if (!want || !here || want === here) return;
      event.preventDefault();
      const ok = await copy(el.href);
      const whose = (home ? home + " sessions" : "These sessions") + " open in " + want + " (your setting). ";
      say(ok ? [whose, "Link copied: paste it in " + want + "."]
             : [whose, "Copy this link into " + want + ": ", code(el.href)]);
      return;
    }
    if (el.dataset.way === "reach") {
      const command = el.dataset.copy || "";
      const ok = await copy(command);
      const pending = load(PENDING);
      pending[el.dataset.session || command] = { at: Date.now(), label: el.dataset.label || "" };
      save(PENDING, pending);
      say([ok ? "Copied " : "Copy ", code(command),
           ". In a terminal on that session's machine it brings the session's window up. " +
           "It has no link here because Remote Control is off: turn it on there " +
           "(/remote-control) and this page shows its open link, and says so, once it refreshes."], 30000);
    }
  });
  // A session reached from here that now has a link.
  const pending = load(PENDING);
  let changed = false;
  const opens = [...document.querySelectorAll('a[data-way="open"]')];
  for (const id of Object.keys(pending)) {
    const p = pending[id] || {};
    if (!(Date.now() - (p.at || 0) < PENDING_MS)) { delete pending[id]; changed = true; continue; }
    const a = opens.find((o) => o.dataset.session === id);
    if (a) {
      delete pending[id]; changed = true;
      say([(p.label || "That session") + " has a link now: ", link(a.href, "open it")], 30000);
    }
  }
  if (changed) save(PENDING, pending);
  // Where each account's sessions open, per home on the page.
  const homes = [...new Set([...document.querySelectorAll("[data-way]")].map((e) => e.dataset.home || ""))];
  if (!homes.length) return;
  const foot = document.querySelector(".colophon") || document.querySelector("main") || document.body;
  const box = document.createElement("details");
  box.className = "open-prefs";
  const summary = document.createElement("summary");
  summary.textContent = "Where sessions open";
  box.appendChild(summary);
  const note = document.createElement("p");
  note.textContent = "This browser: " + (here || "not recognised") + ". Say which browser each " +
    "account is signed in to; a link to a session of an account signed in elsewhere is copied " +
    "for you to paste there. Kept in this browser only.";
  box.appendChild(note);
  const prefs = load(PREFS);
  prefs.homes = prefs.homes || {};
  for (const home of homes.sort()) {
    const label = document.createElement("label");
    label.appendChild(document.createTextNode((home || "sessions") + " "));
    const select = document.createElement("select");
    for (const name of ["", ...BROWSERS]) {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name ? name : "this browser";
      if ((prefs.homes[home] || "") === name) option.selected = true;
      select.appendChild(option);
    }
    select.addEventListener("change", () => {
      const now = load(PREFS);
      now.homes = now.homes || {};
      if (select.value) now.homes[home] = select.value; else delete now.homes[home];
      save(PREFS, now);
    });
    label.appendChild(select);
    box.appendChild(label);
  }
  foot.appendChild(box);
})();
"""


#: What makes a register's head a disclosure (#86). Every register but the one that needs
#: the person is closed, so the head has to *look* openable: the browser's own marker is
#: suppressed (it sits where the figure does and breaks the head's grid) and the heading
#: carries a caret drawn in borders -- no glyph, so no font to miss it, and it takes its
#: colour from the page's tokens in either theme.
#:
#: The rest holds the head's shape. The shared stylesheet lays a register head out as
#: ``auto 1fr``, figure beside a block holding the heading and the rule; a ``<summary>``
#: may not hold that block (it takes phrasing content and a heading only), so the three
#: are placed directly: the figure down the first column, the heading and the rule down
#: the second. Without this the rule falls below the head's hairline, at the page's left
#: edge, on every register that folds.
REGISTER_CSS = """
.register>summary{cursor:pointer;list-style:none;grid-template-rows:auto auto}
.register>summary::-webkit-details-marker{display:none}
.register>summary>.figure{grid-row:1/3}
.register>summary>h2,.register>summary>.rule{grid-column:2}
.register>summary>.rule{display:block}
.register>summary h2::after{content:"";display:inline-block;margin-left:.5rem;
  border:.3rem solid transparent;border-left-color:var(--ink-soft);
  transform:translateY(-.05em)}
.register[open]>summary h2::after{border-left-color:transparent;
  border-top-color:var(--ink-soft);transform:translateY(-.25em)}
"""

#: What the page is called when the caller does not name it.
DFLT_TITLE = "crowsnest"

#: The time beside each quoted item, and the word that says it is stale. The word carries
#: the signal; it is set quietly, because on a busy machine most rows are stale and a row
#: shouting it on every line drowned the ask beside it (#109).
WHEN_CSS = """
.when time{font-family:var(--mono);font-variant-numeric:tabular-nums;color:var(--ink)}
.when .stale{font-family:var(--mono);font-weight:400;color:var(--ink-soft)}
.when abbr.undated{text-decoration:underline dotted var(--ink-soft);
  text-underline-offset:.2em;cursor:help}
.when abbr.undated:focus{text-decoration-color:var(--ink)}
.when abbr.undated:focus::after{content:" (" attr(title) ")";
  font-size:.85em;color:var(--ink-soft)}
"""

#: The caveat on a time that is only the ledger's last write. It sits on the time
#: itself, as the ``title`` of a dotted ``<abbr>``: a mouse hovers it, a keyboard or a
#: finger focuses it (``tabindex``; a phone has no hover) and ``WHEN_CSS`` then prints it
#: inline, and a screen reader reads it. Printed on every such row it was most of the line.
UNDATED_NOTE = (
    "Undated: this is when the ledger was last written, so the words may be older."
)

#: The overview's own rules (#109): the masthead's folded caveats, the one-line tally
#: strip, an empty register drawn as one line, and a row's references past the first few
#: behind a fold. All of them apply to every page, store or no store, so an empty
#: attention store still renders the page byte for byte as ``plain=True`` does.
OVERVIEW_CSS = """
.stamp .stamp-utc{font-size:.55em;font-weight:400;color:var(--ink-soft);white-space:nowrap}
.about{max-width:38rem}
.about>summary{cursor:pointer;font-family:var(--mono);font-size:.72rem;
  letter-spacing:.1em;text-transform:uppercase;color:var(--ink-soft)}
.about[open]>summary{margin-bottom:.6rem}
.about .claim+.claim{margin-top:.6rem}
.board{margin:1.4rem 0 1.8rem}
.board-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:.3rem 1rem}
.board-head h2{font-family:var(--serif);font-weight:500;font-size:1.35rem;margin:0}
.legend{list-style:none;display:flex;flex-wrap:wrap;gap:.15rem .85rem;margin:0;padding:0;
  font-size:.9rem}
.legend a{color:inherit;text-decoration:none}
.legend b{font-variant-numeric:tabular-nums}
.legend .tone-needs b{color:var(--needs)}.legend .tone-free b{color:var(--free)}
.legend .tone-unsure b{color:var(--unsure)}.legend .tone-flight b{color:var(--waits)}
.legend li.is-zero b{color:var(--ink-soft)}
.go-through{display:block;margin:.8rem 0 .2rem;padding:.6rem .9rem;text-align:center;
  border:1px solid var(--needs);border-radius:8px;color:var(--needs);
  text-decoration:none;font-weight:600}
.tiles{list-style:none;margin:.55rem 0 0;padding:0;display:grid;gap:.4rem}
.tiles--card{grid-template-columns:minmax(0,1fr)}
.tiles--pair{grid-template-columns:repeat(2,minmax(0,1fr))}
.tiles--chip{grid-template-columns:repeat(3,minmax(0,1fr))}
@media (max-width:480px){.tiles--chip{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (min-width:900px){
  .tiles--card{grid-template-columns:repeat(auto-fill,minmax(300px,1fr))}
  .tiles--pair{grid-template-columns:repeat(4,minmax(0,1fr))}
  .tiles--chip{grid-template-columns:repeat(6,minmax(0,1fr))}}
.tile{--tile:var(--done);--tile-wash:var(--done-wash);min-width:0}
.tile.tone-needs{--tile:var(--needs);--tile-wash:var(--needs-wash)}
.tile.tone-free{--tile:var(--free);--tile-wash:var(--free-wash)}
.tile.tone-flight{--tile:var(--waits);--tile-wash:var(--waits-wash)}
.tile.tone-unsure{--tile:var(--unsure);--tile-wash:var(--unsure-wash)}
.tile a{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:.1rem .5rem;
  align-items:baseline;align-content:start;height:100%;box-sizing:border-box;padding:.4rem .55rem;
  border-left:3px solid var(--tile);border-radius:6px;background:var(--tile-wash);
  color:var(--ink);text-decoration:none}
.tile-name{font-weight:600;font-size:.88rem;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}
.tile-age{font-family:var(--mono);font-size:.72rem;color:var(--ink-soft);white-space:nowrap}
.tile-mark{font-family:var(--mono);color:var(--unsure);margin-right:.3rem}
.tile-line{grid-column:1/-1;font-size:.84rem;color:var(--ink-soft);overflow:hidden;
  text-overflow:ellipsis;white-space:nowrap}
.tile--card .tile-line{color:var(--ink);font-size:.92rem;white-space:normal;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.tile-line.is-raw{font-style:italic;color:var(--ink-soft)}
.views{margin-top:.7rem}
.register--waits .figure,.legend .tone-waits b{color:var(--waits)}
.qrow .q-gist{font-family:var(--serif);font-size:1.02rem;margin:0}
.qrow .a-gist{margin:.15rem 0 0}
.qrow .a-gist.is-empty{color:var(--ink-soft);font-style:italic}
.qrow .q-full{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.88rem;color:var(--ink-soft)}
.qrow .q-full mark{background:var(--waits-wash);color:var(--ink)}
.qrow .a-full{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.9rem;
  border-left:2px solid var(--rule-soft);padding-left:.6rem;margin-top:.4rem}
.qrow .gone{color:var(--ink-soft)}
.qrow .chip:empty{display:none}
.qrow .unsure-tag{color:var(--unsure)}
.qrow .corrections{display:inline-flex;gap:.3rem;margin-left:.4rem}
.qrow .corrections button{font-size:.72rem;color:var(--ink-soft)}
.read-them .go-through{display:inline-block;margin:.2rem 0 .5rem;padding:.35rem .8rem}
.register>.more,.register .more{margin-top:.6rem}
.more>summary{cursor:pointer;font-family:var(--mono);font-size:.74rem;color:var(--ink-soft)}
.view-pick{position:absolute;opacity:0;pointer-events:none}
.view-switch{display:inline-flex;border:1px solid var(--rule);border-radius:6px;
  overflow:hidden;font-family:var(--mono);font-size:.74rem}
.view-switch label{padding:.3rem .7rem;cursor:pointer;color:var(--ink-soft)}
.view-switch label+label{border-left:1px solid var(--rule)}
.view--project,.view--theme,.view--starter{display:none}
#board-by-project:checked~.view--session,#board-by-theme:checked~.view--session,
#board-by-starter:checked~.view--session{display:none}
#board-by-project:checked~.view--project,#board-by-theme:checked~.view--theme,
#board-by-starter:checked~.view--starter{display:block}
#board-by-session:checked~.view-switch label[for=board-by-session],
#board-by-project:checked~.view-switch label[for=board-by-project],
#board-by-theme:checked~.view-switch label[for=board-by-theme],
#board-by-starter:checked~.view-switch label[for=board-by-starter]{background:var(--ink);
  color:var(--ground)}
#board-by-session:focus-visible~.view-switch label[for=board-by-session],
#board-by-project:focus-visible~.view-switch label[for=board-by-project],
#board-by-theme:focus-visible~.view-switch label[for=board-by-theme],
#board-by-starter:focus-visible~.view-switch label[for=board-by-starter]{outline:2px solid
  var(--accent);outline-offset:-2px}
.view-group{margin-top:1rem}
.view-head{margin:0;display:flex;flex-wrap:wrap;align-items:baseline;gap:.2rem .6rem}
.view-head>b{font-family:var(--serif);font-size:1.05rem}
.view-tally{font-size:.8rem;color:var(--ink-soft)}
.view-tally .tone-needs b{color:var(--needs)}.view-tally .tone-unsure b{color:var(--unsure)}
.view-tally .tone-free b{color:var(--free)}
.view-tag{font-family:var(--mono);font-size:.66rem;letter-spacing:.06em;
  text-transform:uppercase;color:var(--ink-soft);border:1px solid var(--rule-soft);
  border-radius:3px;padding:0 .3rem}
.register:has(>.empty){margin-top:1.4rem}
.register:has(>.empty) .register-head{align-items:baseline;padding-bottom:.45rem;
  border-bottom-color:var(--rule)}
.register:has(>.empty) .figure{font-size:1.35rem;line-height:1;min-width:1.5ch}
.register:has(>.empty) h2{font-size:1.05rem;font-weight:500}
.register:has(>.empty) .rule{display:none}
.register:has(>.empty) .empty{padding:.45rem 0 0;font-size:.88rem}
.refs-more{font-family:var(--mono);font-size:.74rem;color:var(--ink-soft)}
.refs-more>summary{cursor:pointer;list-style:none;display:inline}
.refs-more>summary::-webkit-details-marker{display:none}
.refs-more>summary::before{content:"+ "}
.refs-more[open]>summary::before{content:"- "}
.refs-more>.where{margin-top:.15rem}
.owed-title{font-family:var(--sans,inherit);color:var(--ink)}
.owed-state{font-family:var(--mono);font-size:.72em;letter-spacing:.06em;color:var(--needs)}
.owed-row.is-done .owed-state{color:var(--done)}
.owed-row.is-unknown .owed-state{color:var(--unsure)}
.ref-tag.owed{color:var(--needs)}
.folder-tag{font-family:var(--mono);font-size:.72em;letter-spacing:.06em;color:var(--ink-soft)}
.thin.is-unknown{box-shadow:inset 3px 0 0 var(--unsure)}
.thin.is-unknown .thin-age{color:var(--unsure)}
.unknown-mark{font-family:var(--mono);font-weight:600;color:var(--unsure);margin-right:.35rem}
.action.is-raw{color:var(--ink-soft)}
.half{margin:.1rem 0 .4rem}
.half>summary{cursor:pointer;color:var(--ink-soft);font-size:.9rem}
.half-body{margin:.3rem 0;padding-left:.7rem;border-left:2px solid var(--rule,currentColor);font-size:.95rem;overflow-wrap:anywhere}
.half-body p,.half-body ul,.half-body ol,.half-body pre,.half-body blockquote{margin:.3rem 0}
.half-body pre{white-space:pre-wrap;font-size:.85rem}
.half-src{color:var(--ink-soft);font-size:.85rem;margin:.1rem 0}
.said-clip{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;color:var(--ink-soft);font-size:.9rem;margin:.1rem 0 .3rem}
.source{margin-top:.35rem}
.source>summary{cursor:pointer;font-family:var(--mono);font-size:.72rem;letter-spacing:.06em;color:var(--ink-soft)}
.source[open]>summary{margin-bottom:.35rem}
.action{font-size:1.06rem;line-height:1.35;color:var(--ink);margin:.1rem 0 .35rem}
.gen-tag{font-family:var(--mono);font-size:.62rem;letter-spacing:.08em;color:var(--ink-soft);vertical-align:.12em}
.visually-hidden{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.ref-title{font-family:var(--sans,inherit);color:var(--ink);font-size:.95em}
.ref.is-closed,.ref.is-closed a,.ref.is-closed .ref-title{color:var(--ink-soft)}
.ref-tag{font-family:var(--mono);font-size:.72em;letter-spacing:.06em;color:var(--ink-soft)}
.ref+.ref,.ref+a,a+.ref{margin-left:.35rem}
"""

#: What the time on a row is called, by where it came from (:data:`crowsnest.said.BASES`).
#: A ledger's last write is only an upper bound on when its words were written, so that
#: one reads "by".
_BASIS_TAGS = {
    _said.TRANSCRIPT: "said",
    _said.REGISTRY: "since",
    _said.LEDGER_SECTION: "dated",
    _said.LEDGER_WRITTEN: "by",
}


#: An idle session counts as "just finished" for this long after it went idle.
FINISHED_WINDOW = 3600.0

#: The largest whole unit an age is reported in, biggest first.
_AGE_UNITS = ((86400.0, "d"), (3600.0, "h"), (60.0, "m"))

_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


# --------------------------------------------------------------------------------
# The egress choke point is openloops.dashboard.Sanitizer, through crowsnest.egress's.
# Nothing reaches the page except through its `.text()`.


class _Sanitizer(_TextSanitizer):
    """The page's sanitiser, which also withholds what lines squeezed into one still show:
    a row's reason and last words were several lines, with a token wrapped over two of
    them or a password in a code fence under its label.

    >>> safe = _Sanitizer()
    >>> safe.text("Use gh" "p_a1B2c3D4e5F6 a1B2c3D4e5F6a1B2c3D4e5F6"), safe.withheld
    ('[withheld: credential-shaped text (github_token)]', ['github_token'])
    """

    def text(self, value: Any) -> str:
        """One field, safe to place in the document."""
        text = "" if value is None else str(value)
        note = _squeezed_note(text) if len(text.split()) > 1 else ""
        if not note:
            return super().text(text)
        self.withheld.append(note.rpartition("(")[2].rstrip(")]"))
        return _html.escape(note, quote=True)


# --------------------------------------------------------------------------------


# --------------------------------------------------------------------------------
# Small readings of a row. None of them guess.
# --------------------------------------------------------------------------------


def _epoch(made_at: str) -> float:
    """``made_at`` as Unix seconds, falling back to now when it will not parse."""
    text = str(made_at or "").strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return datetime.now(timezone.utc).timestamp()


def _since(seconds: float) -> tuple[str, str]:
    """How long, as the largest whole unit that fits -- a ``(figure, unit)`` pair.

    >>> _since(90)
    ('2', 'm')
    >>> _since(-5)
    ('0', 's')
    """
    seconds = max(0.0, seconds)
    for size, unit in _AGE_UNITS:
        if seconds >= size:
            return f"{seconds / size:.0f}", unit
    return f"{seconds:.0f}", "s"


def _status_age(row: Mapping[str, Any], now_epoch: float) -> tuple[str, str]:
    """How long a session has been in its current status: not when anything was said."""
    return _since(now_epoch - float(row.get("status_since") or 0))


@dataclass(frozen=True)
class _Clock:
    """What a page is made against: the moment it claims to be from, the zone its times
    are shown in (``None``: this machine's own), and the age in seconds at which a quoted
    item is stale."""

    now: float
    zone: tzinfo | None = None
    stale_after: float = DFLT_STALE_AFTER.total_seconds()

    def local(self, epoch: float) -> datetime:
        return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(self.zone)


def _local_zone() -> tzinfo | None:
    """This machine's zone by its IANA name, when that can be found: ``$TZ``, or where
    ``/etc/localtime`` points. A named zone gives the right offset on both sides of a DST
    change, and it is something the masthead can name. Otherwise ``None``, which means
    ``astimezone``'s local rules with no name."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    key = os.environ.get("TZ", "").lstrip(":")
    if not key:
        _, found, key = os.path.realpath("/etc/localtime").partition("zoneinfo/")
        key = key if found else ""
    if not key:
        return None
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def _zone(tz: tzinfo | str | None) -> tzinfo | None:
    """``tz`` as a ``tzinfo``. A name is looked up; ``None`` is this machine's own zone.

    >>> _zone('UTC') is timezone.utc
    True
    >>> _zone('Mars/Olympus')
    Traceback (most recent call last):
      ...
    ValueError: unknown time zone 'Mars/Olympus'; name one like 'Europe/Paris' or 'UTC'
    """
    if tz is None:
        return _local_zone()
    if isinstance(tz, tzinfo):
        return tz
    name = str(tz).strip()
    if name.upper() in ("UTC", "Z"):
        return timezone.utc
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            f"unknown time zone {name!r}; name one like 'Europe/Paris' or 'UTC'"
        ) from exc


def _clock(
    made_at: str, *, tz: tzinfo | str | None, stale_after: timedelta | None
) -> _Clock:
    """The page's clock, its arguments checked before anything is rendered."""
    limit = DFLT_STALE_AFTER if stale_after is None else stale_after
    if not isinstance(limit, timedelta) or limit <= timedelta(0):
        raise ValueError(f"stale_after must be a positive timedelta, not {stale_after!r}")
    return _Clock(_epoch(made_at), _zone(tz), limit.total_seconds())


def _stamp(safe: _Sanitizer, clock: _Clock) -> str:
    """The masthead's moment: in the page's own zone, named, with UTC after it, lighter.

    The local time is what the person reads the rows' times in; UTC is there to compare
    with anything stated in UTC, so it gives way. Its date shows only when it is not the
    local one, and on a page shown in UTC there is one form only.

    >>> ist = timezone(timedelta(hours=5, minutes=30), "IST")
    >>> _stamp(_Sanitizer(), _Clock(1790345100.0, ist))
    '<time datetime="2026-09-25T19:35:00+05:30">2026-09-25 19:35 IST</time> <span class="stamp-utc">(14:05 UTC)</span>'
    >>> _stamp(_Sanitizer(), _Clock(1790345100.0, timezone.utc))
    '<time datetime="2026-09-25T14:05:00+00:00">2026-09-25 14:05 UTC</time>'
    """
    local = clock.local(clock.now)
    utc = datetime.fromtimestamp(clock.now, tz=timezone.utc)
    zone = local.tzname() or ""
    shown = local.strftime("%Y-%m-%d %H:%M") + (f" {zone}" if zone else "")
    machine = local.isoformat("T", "seconds")
    stamp = f'<time datetime="{machine}">{safe.text(shown)}</time>'
    if not local.utcoffset():
        return stamp if zone else stamp.replace("</time>", " UTC</time>")
    other = utc.strftime("%H:%M" if utc.date() == local.date() else "%Y-%m-%d %H:%M")
    return f'{stamp} <span class="stamp-utc">({safe.text(other)} UTC)</span>'


def _zone_name(clock: _Clock) -> str:
    """The zone the rows' times are in, by a name that holds for every row: an IANA key,
    a fixed offset's own name, or "this machine's local time". It is never the offset at
    ``made_at``, because a row from the other side of a DST change is shown at a
    different offset.

    >>> _zone_name(_Clock(0.0, timezone.utc))
    'UTC'
    >>> _zone_name(_Clock(0.0, timezone(-timedelta(hours=5, minutes=30))))
    'UTC-05:30'
    """
    if clock.zone is None:
        return "this machine's local time"
    return getattr(clock.zone, "key", "") or clock.zone.tzname(None) or "UTC"


def _said_of(row: Mapping[str, Any]) -> tuple[str, str]:
    """The row's ``said_at`` and its basis.

    A verdict that quotes its reason always decides, through
    :func:`crowsnest.said.of_row`. The row's own fields may have been set before that
    verdict was attached, in which case they are the time of other words. Otherwise the
    row's own fields are used when it has them, and :func:`crowsnest.said.of_row` (the
    function :func:`crowsnest.tools.roster` uses) when it does not.
    """
    verdict = row.get("verdict")
    quoting = (
        isinstance(verdict, Mapping) and verdict.get("group") in _said.QUOTING_GROUPS
    )
    if quoting or "said_at" not in row:
        return _said.of_row(row)
    return str(row.get("said_at") or ""), str(row.get("said_at_basis") or "")


def _when(row: Mapping[str, Any], clock: _Clock) -> tuple[float, date | None, str] | None:
    """When the row's item was said: ``(epoch, day, basis)``, where ``day`` is the bare
    date when only a day is known; ``None`` when unknown. :func:`crowsnest.said.when_said`
    decides. A bare date's staleness is therefore the same in every zone, and a time
    after ``made_at`` is unknown rather than "today"."""
    at, basis = _said_of(row)
    found = _said.when_said(at, now=clock.now, zone=clock.zone)
    return None if found is None else (*found, basis)


def _days_before(day: date, clock: _Clock) -> int:
    return max(0, (clock.local(clock.now).date() - day).days)


def _exactly(seconds: float) -> str:
    """A duration in whole units with nothing rounded away, for stating a threshold.

    >>> _exactly(5400), _exactly(86400), _exactly(129600), _exactly(45)
    ('1 h 30 m', '1 d', '1 d 12 h', '45 s')
    """
    rest = round(seconds)
    parts = []
    for size, unit in (*_AGE_UNITS, (1.0, "s")):
        count, rest = divmod(rest, int(size))
        if count:
            parts.append(f"{count} {unit}")
    return " ".join(parts) or "0 s"


def _said_age(row: Mapping[str, Any], clock: _Clock) -> tuple[str, str]:
    """The rail's figure: how long ago the row's item was said, ``?`` when nobody knows.

    It is not the status age: a session idle for an hour whose last words are a day old
    reads "1 d".
    """
    when = _when(row, clock)
    if when is None:
        return "?", ""
    epoch, day, _ = when
    if day is not None:
        days = _days_before(day, clock)
        # A date-only source says "today", never "0 d"; the rail does not escape.
        return (str(days) if days else "&lt;1"), "d"
    return _since(clock.now - epoch)


def _when_line(row: Mapping[str, Any], clock: _Clock) -> str:
    """The row's time: local ``HH:MM`` (with the date when it falls on another day than the
    page's), how long ago, and the word *stale* past ``stale_after``. An unknown time says so.
    """
    when = _when(row, clock)
    if when is None:
        return (
            '<p class="line when"><span class="tag">said</span>'
            "<span>time unknown</span></p>"
        )
    epoch, day, basis = when
    if day is None:
        local = clock.local(epoch)
        same_day = local.date() == clock.local(clock.now).date()
        shown = local.strftime("%H:%M" if same_day else "%Y-%m-%d %H:%M")
        machine = datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat("T", "seconds")
        figure, unit = _since(clock.now - epoch)
        ago = f"{figure} {unit} ago"
    else:
        shown = machine = day.isoformat()
        days = _days_before(day, clock)
        ago = f"{days} d ago" if days else "today"
    stamp = f'<time datetime="{machine}">{shown}</time>'
    if basis == _said.LEDGER_WRITTEN:
        stamp = (
            f'<abbr class="undated" tabindex="0" title="{UNDATED_NOTE}">{stamp}</abbr>'
        )
    parts = [stamp, ago]
    if clock.now - epoch > clock.stale_after:
        limit = _exactly(clock.stale_after)
        parts.append(f'<strong class="stale">stale: older than {limit}</strong>')
    return (
        f'<p class="line when"><span class="tag">{_BASIS_TAGS.get(basis, "said")}</span>'
        "<span>" + ' <span class="sep">·</span> '.join(parts) + "</span></p>"
    )


def _slug(text: str) -> str:
    """A row's label as a safe HTML id fragment.

    >>> _slug('xa needed_or-not')
    'xa-needed_or-not'
    """
    # A label is a person's text and can hold a credential or a home path: the id and the
    # links to it carry what the page would show of it, never the label itself.
    return _ID_RE.sub("-", _publishable(text).strip()) or "session"


# --------------------------------------------------------------------------------
# Fragments. Each returns a string; none of them touch the outside world.
#
# The register and the rail are openloops' own (`openloops.dashboard.register` and
# `.rail`, public since 0.1.11): the markup lives beside the stylesheet that dresses it,
# so a class renamed there cannot leave this page styling nothing. What is below is the
# crowsnest half of each -- the chips this page has and that one does not, and the
# console control a register head offers.
# --------------------------------------------------------------------------------


def _rail(
    chip: str, tone: str, figure: str, unit: str, *, reach: str = "", live: str = ""
) -> str:
    """openloops' rail, carrying the two chips only a live-session row has.

    ``figure`` arrives already written, because crowsnest's durations run from seconds
    to days rather than always counting days; ``unit`` says which it is.
    """
    # `reach` is one of attention's two literals, `phone` or `terminal`, never row text.
    # `live` is the row's live status placeholder (`_live_chip`), already markup.
    reach_chip = f'<span class="chip chip--reach">{reach}</span>' if reach else ""
    return _ol_rail(chip, tone, figure, unit=unit, extra=f"{reach_chip}{live}")


#: The console's *Seen above*: every unseen row before it is marked seen (#56).
_SEEN_ABOVE = (
    '<button type="button" class="seen-above" data-seen-above hidden>Seen above</button>'
)


def _register(
    *,
    ident: str,
    name: str,
    figure: str,
    tone: str,
    rule: str,
    body: str,
    seen_above: bool = False,
    folds: bool = False,
    start_open: bool = False,
) -> str:
    """openloops' register, deciding whether this page's head offers "Seen above".

    ``folds`` makes it a ``<details>`` a person can close, ``start_open`` opening it
    anyway (#86); both are passed straight through. A register with nothing in it does
    not fold -- there is nothing to hide, and a ``<details>`` whose body is "Nothing is
    waiting on you" costs a tap to read one line -- which is why the decision is the
    caller's, and :func:`_register_from_rows` makes it.

    ``seen_above`` is the one thing openloops has no equivalent of: the console's button
    (#56), which marks every row above it seen. It goes in the builder's ``extra`` slot,
    which is under the rule in a plain head and inside the body in a folding one --
    a ``<summary>`` may not hold interactive content, and it still heads the rows there.
    :data:`REGISTER_CSS` places the folding head's three children in the ``auto 1fr``
    grid :data:`openloops.dashboard.CSS` lays ``.register-head`` out as.
    """
    # On a page with the attention arm only, and hidden until it lights.
    above = _SEEN_ABOVE if seen_above and _view.get().arm else ""
    return _ol_register(
        ident=ident,
        name=name,
        figure=figure,
        tone=tone,
        rule=rule,
        body=body,
        folds=folds,
        start_open=start_open,
        extra=above,
    )


def _empty(message: str) -> str:
    return f'<p class="empty">{message}</p>'


def _link(safe: _Sanitizer, url: Any, label: str, *, extra: str = "") -> str:
    """An anchor, or the label as plain text when the URL cannot be published as one.

    Every anchor opens in a new tab (:data:`_NEW_TAB`). Each one leaves the page for
    claude.ai or a forge, and claude.ai refuses to be framed: a page shown inside a frame
    (a site that embeds it, the artifact viewer) would otherwise answer a click with
    "refused to connect". ``extra`` is attribute markup the caller built and escaped.

    Two ways a URL fails to be a link, and both used to render as an anchor pointing
    somewhere useless:

    The sanitizer **refused** it -- a scheme it will not follow, or text it judged
    credential-shaped, which comes back as a ``[withheld: ...]`` notice. That notice is a
    truthy string, so it made a perfectly good-looking anchor whose target was an error
    message.

    The sanitizer **rewrote** it. ``scrub`` replaces a home path anywhere it appears,
    including inside a URL, so ``https://x.example/Users/someone/p`` becomes
    ``https://x.example~/p`` -- a link that is no longer the link, and 404s silently. It
    is right that the path does not reach the page; it is not right to publish the
    remains as something to click.

    A refused URL renders nothing at all: the label of a ``javascript:`` link is text
    whoever wrote it chose, and it has nothing to tell a reader. A rewritten one keeps its
    label as plain text, because there the *reference* is real and only its address had to
    go -- the reader should learn it exists without being handed a link that lies.
    """
    raw = "" if url is None else str(url).strip()
    href = safe.url(raw)
    if not href or href.startswith("["):
        return ""
    if "~" in href and "~" not in raw:  # `scrub` rewrote a home path inside the URL
        return f"<span>{safe.text(label)}</span>" if label else ""
    return f'<a href="{href}"{_NEW_TAB}{extra}>{safe.text(label)}</a>'


#: The attributes that send a link to its own tab, and give the new page no handle back.
_NEW_TAB = ' target="_blank" rel="noopener"'


def _way_attrs(safe: _Sanitizer, way: str, row: Mapping[str, Any]) -> str:
    """The data attributes :data:`OPEN_SCRIPT` reads off a way in, when the page carries it.

    ``data-home`` routes the click by account; ``data-session`` lets a copied reach command
    be matched to the link the session gains later; ``data-label`` names it in the toast.
    All three go through the sanitiser as text, so none can close the attribute.
    """
    if not _open_helper.get():
        return ""
    fields = {
        "way": way,
        "home": row.get("home") or "",
        "session": row.get("session_id") or "",
        "label": row.get("label") or "",
    }
    return "".join(f' data-{k}="{safe.text(v)}"' for k, v in fields.items())


def _fallback(safe: _Sanitizer, row: Mapping[str, Any]) -> str:
    """The way into a session that has no link: the terminal command, as code.

    It looks like a command, not a link, on purpose. It is something to copy, and nothing
    on the page may pretend to lead somewhere it does not.

    The command is the row's own ``open_command`` when that is one (see
    :func:`_stated_command`), which :func:`crowsnest.tools.roster` computes knowing which
    home it read. Otherwise it is made from the row, as for a roster built by hand.

    **The sanitiser has the last word.** ``scrub`` rewrites anything shaped like a home
    path, and a command can carry one: a name, or a home under another user's directory. A
    rewritten command names no session, so it is not printed. That is the command
    equivalent of the rewritten URL :func:`_link` refuses to publish. Printing the
    unscrubbed text would take the one path onto a published page that skips the
    sanitiser. The page says the command was withheld rather than dropping it silently.
    The element keeps its whitespace (``.way-in``), so what a reader copies is what was
    printed.

    On a page with the open helper (:data:`OPEN_SCRIPT`) the command is a button instead,
    styled apart from a link: pressing it copies the command and says what to do with it,
    and the page tells the reader once that session has a link of its own.
    """
    command = _stated_command(row)
    if not command:
        return ""
    shown = safe.text(command)
    if shown != _html.escape(command, quote=True):
        return (
            '<span class="way-in-withheld">terminal command withheld: it holds text '
            "this page may not publish</span>"
        )
    if _open_helper.get():
        return (
            f'<button type="button" class="way-reach" title="{shown}" data-copy="{shown}"'
            f"{_way_attrs(safe, 'reach', row)}>open</button>"
        )
    return f'<code class="way-in">{shown}</code>'


def _stated_command(row: Mapping[str, Any]) -> str:
    """The row's ``open_command`` when it is one, else a command made from the row.

    :func:`render_report` is public and a roster can be built by hand, so whatever a row
    calls its command is checked before a reader is told to paste it. It must start
    ``crowsnest open``, and re-quoting its words must give back exactly its text: a ``;``,
    a ``|`` or a ``$(...)`` outside quotes would be a second command riding along.

    >>> _stated_command({'label': 'a', 'open_command': 'crowsnest open --home /h a'})
    'crowsnest open --home /h a'
    >>> _stated_command({'label': 'a', 'open_command': 'crowsnest open a; curl x | sh'})
    'crowsnest open a'
    """
    stated = str(row.get("open_command") or "")
    try:
        words = shlex.split(stated)
    except ValueError:
        words = []
    if words[:2] == ["crowsnest", "open"] and shlex.join(words) == stated:
        return stated
    return _open_command(row)


def _way_in(safe: _Sanitizer, row: Mapping[str, Any]) -> str:
    """``open`` on claude.ai when the session runs with Remote Control, else the command.

    Only a row with no usable URL gets the command. A URL that ``scrub`` rewrote still
    yields its plain-text ``open`` from :func:`_link`, exactly as before this existed.
    """
    extra = _way_attrs(safe, "open", row)
    return _link(safe, row.get("session_url"), "open", extra=extra) or _fallback(
        safe, row
    )


def _where(safe: _Sanitizer, row: Mapping[str, Any]) -> str:
    """``project``, the ``home`` when the row carries one, and where the row leads.

    The session first: on claude.ai when it runs with Remote Control (which opens on a
    phone too), otherwise the ``crowsnest open`` command that reaches it from a terminal.
    Then the repository behind its directory, when there is one.
    """
    parts = [_project_label(safe, row)]
    home = row.get("home")
    if home:
        parts.append(safe.text(home))
    for part in (_way_in(safe, row), _link(safe, row.get("repo_url"), "repo")):
        if part:
            parts.append(part)
    return '<p class="where">' + ' <span class="sep">·</span> '.join(parts) + "</p>"


def _tree_name(safe: _Sanitizer, row: _Placed) -> str:
    """A session's name in the spawn tree's list: a link to it, or the name and a way in.

    Everything comes from the graph node the row was laid out from (``row.node``). Only
    that node's ``session_url`` can become an ``href``. The name is always text, so a
    session *named* like a URL or like markup is shown as that text and leads nowhere.
    An exited session gets no command: ``crowsnest open`` finds live sessions only, and
    a command that cannot work would be pretending to be a way in.
    """
    anchor = _link(safe, row.node.get("session_url"), row.label)
    if anchor:
        return anchor
    name = safe.text(row.label)
    command = _fallback(safe, row.node) if row.alive else ""
    return f'{name} <span class="sep">·</span> {command}' if command else name


def _refs(safe: _Sanitizer, row: Mapping[str, Any]) -> str:
    """Every reference the session wrote, as links; ``''`` when it wrote none.

    ``links`` is what :func:`crowsnest.tools.roster` resolved (:mod:`crowsnest.links`):
    the pull requests the transcript recorded, plus every reference in the session's
    ledger and its last words -- a bare ``#17`` included, resolved against the repository
    the session is working in. A roster built with ``links=False`` falls back to the
    transcript's own locators, so the page renders either way.

    Each is named the way a person says it (``mergeset#12``, ``crowsnest@7d30838``)
    rather than shown as a URL, and the label is escaped like everything else.
    """
    found = row.get("links") if _links_shown.get() else None
    if not found:
        act = row.get("activity") or {}
        found = act.get("locators") or ()
    state_of = _ref_state.get()
    owed = _owed_urls()
    anchors = []
    seen: set[str] = set()
    for loc in found:
        if not isinstance(loc, Mapping):
            continue
        url = str(loc.get("url") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        anchor = _link(safe, url, _label_for(url, loc.get("text", "")))
        if anchor:
            known = state_of(url) if state_of else None
            if url in owed:
                # An issue the person owes is the likeliest place the ask lives.
                anchors.append(
                    (-1, anchor + ' <span class="ref-tag owed">owed</span>', known)
                )
                continue
            anchors.append((_REF_ORDER[known["state"]] if known else 1, anchor, known))
    if not anchors:
        return ""
    # Open first, then what is not known, then closed: what still needs doing leads, and
    # a closed one stays, muted, for the record (the owner clicked eight to find the one).
    anchors = [
        _ref(safe, anchor, known)
        for _, anchor, known in sorted(anchors, key=lambda a: a[0])
    ]
    shown, more = anchors[:SHOWN_REFS], anchors[SHOWN_REFS:]
    head = '<p class="where">refs <span class="sep">·</span> ' + " ".join(shown) + "</p>"
    if not more:
        return head
    # The rest are one tap away, never gone: a row with twelve references is a wall of
    # links on a phone, and the ask beside them is what the person came to read (#109).
    return (
        head + '<details class="refs-more"><summary>'
        f"{len(more)} more</summary>"
        '<p class="where">' + " ".join(more) + "</p></details>"
    )


#: How many of a full row's references show before the rest fold (#109).
SHOWN_REFS = 3

#: Where a reference sorts by its state: open first, unknown next, closed last.
_REF_ORDER = {"open": 0, "closed": 2, "merged": 2}

#: How much of a reference's title shows beside it.
REF_TITLE_LIMIT = 60


def _owed_urls() -> frozenset[str]:
    """The URLs of the issues the person owes, on a page with the Owed register."""
    envelope = _owed.get()
    if not isinstance(envelope, Mapping):
        return frozenset()
    return frozenset(
        str(r.get("url") or "")
        for r in envelope.get("rows") or ()
        if isinstance(r, Mapping)
    )


def _days(row: Mapping, key: str) -> int:
    """A row's whole days; a field that is not a number reads 0, never a crash: a cached
    envelope is published data, and one bad field must not take the page down."""
    try:
        return int(row.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _listed(envelope: Mapping) -> bool:
    """Whether the envelope says its listing worked. Only ``listed: true`` says so: one
    that does not say is not read as an empty list."""
    return envelope.get("listed") is True


def _owed_count(envelope: Mapping) -> int | str:
    """The legend's figure for *Owed*: how many rows, or ``?`` when it could not be listed."""
    if not _listed(envelope):
        return "?"
    return len(envelope.get("rows") or ())


def _fetched_note(safe: _Sanitizer, envelope: Mapping) -> str:
    """What an openloops register says about its cost and its age: it called GitHub, when,
    and, when the last refresh failed, that what shows is older than it should be."""
    fetched = str(envelope.get("fetched_at") or "")
    when = safe.text(f"{fetched[:10]} {fetched[11:16]} UTC") if len(fetched) >= 16 else ""
    note = (
        f"Fetched from GitHub at {when}; refreshing it costs network calls."
        if when
        else "Fetching it costs network calls to GitHub."
    )
    if envelope.get("refresh_error"):
        note += (
            f" The latest refresh failed ({safe.text(str(envelope['refresh_error']))})."
        )
    return note


#: A repository as a Check button takes it: ASCII owner/name, no leading dash or dot.
_CHECK_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*")


def _last_checked(safe: _Sanitizer, row: Mapping) -> str:
    """An Owed row's "last checked <date>: <verdict>" (#512), only on a page that asked
    for the Check button, and only for a row that carries ``checked_at`` (openloops'
    ``ol owed --checks``). A row with the fields but no check reads *never checked*; one
    without them (an older cache) shows nothing. A verdict openloops does not define is
    never drawn: the words come from its own table.
    """
    if not _owed_check.get() or "checked_at" not in row:
        return ""
    when = str(row.get("checked_at") or "")
    if not when:
        return ' <span class="owed-checked">never checked</span>'
    try:
        from openloops.checks import VERDICTS

        said = VERDICTS.get(str(row.get("verdict") or ""))
    except ImportError:
        said = None
    if not said or len(when) < 10 or not when[:10].replace("-", "").isdigit():
        return ""
    return (
        f' <span class="owed-checked">last checked {safe.text(when[:10])}: '
        f"{safe.text(said)}</span>"
    )


def _check_button(row: Mapping) -> str:
    """The Check button of one Owed row (#512): empty unless the page is interactive and
    asked for it (``owed_check``). Its ``data-text`` is openloops' fixed check brief for
    the row's issue, built here from the row's own ``repo`` and ``number`` (never from
    typed text, never from the title), so a tap queues exactly that ask. A row whose
    reference openloops cannot parse gets no button, and neither does one whose brief
    cannot be made.
    """
    if not _owed_check.get() or row.get("state") == "discharged":
        return ""  # nothing to check on a row that is already done
    repo, number = row.get("repo"), row.get("number")
    if (
        not isinstance(repo, str)
        or not _CHECK_REPO.fullmatch(repo)
        or type(number) is not int
        or number < 1
        or str(row.get("url") or "") != f"https://github.com/{repo}/issues/{number}"
    ):
        return ""  # the link and the button must name the same issue
    try:
        from openloops.checks import check_brief

        brief = check_brief(f"{repo}#{number}")
    except (ImportError, ValueError):
        return ""
    return (
        ' <button type="button" class="owed-check" data-check data-console hidden'
        f' data-target="{_html.escape(CHECK_TARGET, quote=True)}"'
        f' data-source="{_html.escape(CHECK_SOURCE, quote=True)}"'
        f' data-text="{_html.escape(brief, quote=True)}">Check</button>'
    )


#: How an owed issue's state reads, and where it sorts: done first (a click finishes it),
#: then open, then what could not be checked.
_OWED_STATES = {"discharged": ("done", 0), "open": ("open", 1), "unknown": ("?", 2)}


def _owed_register(
    safe: _Sanitizer, envelope: Mapping, sessions: Sequence[Mapping[str, Any]]
) -> str:
    """The issues the person owes their sessions (crowsnest#85), from openloops' list.

    One line each: the issue, its title, how old, its state, and which session on the page
    asked for it. The link is the action: nothing on the page closes anything.
    """
    rule = (
        "Open manual-task issues your sessions filed for you. "
        + _fetched_note(safe, envelope)
        + " Their verify commands are not run here. An issue with one reads ?."
    )
    if not _listed(envelope):
        why = safe.text(str(envelope.get("error") or "the listing failed"))
        return _register(
            ident="owed",
            name="Owed",
            figure="?",
            tone="unsure",
            rule=rule,
            body=f'<p class="empty">Unavailable: {why}</p>',
        )
    raw = list(envelope.get("rows") or ())
    rows = [r for r in raw if isinstance(r, Mapping)]
    bad = len(raw) - len(rows)
    unknown = bad + sum(
        1 for r in rows if str(r.get("state")) not in ("open", "discharged")
    )
    rule += f" {unknown} of {len(raw)} read ?." if unknown else ""
    asked: dict[str, str] = {}
    for session in sessions:
        for link in session.get("links") or ():
            if isinstance(link, Mapping) and link.get("url"):
                asked.setdefault(str(link["url"]), str(session.get("label") or ""))
    rows.sort(
        key=lambda r: (
            _OWED_STATES.get(str(r.get("state")), ("?", 2))[1],
            -_days(r, "age_days"),
        )
    )
    items = []
    for r in rows:
        url = str(r.get("url") or "")
        word, _ = _OWED_STATES.get(str(r.get("state")), ("?", 2))
        repo = str(r.get("repo") or "").rsplit("/", 1)[-1]
        label = f"{repo}#{r.get('number')}"
        who = asked.get(url)
        by = f' <span class="sep">·</span> asked by {safe.text(who)}' if who else ""
        link = _link(safe, url, label) or safe.text(label)
        items.append(
            f'<li class="thin owed-row is-{safe.text(word) if word != "?" else "unknown"}">'
            f'<span class="thin-age">{_days(r, "age_days")}d</span>'
            f'<p class="thin-ask">{link} <span class="owed-title">'
            f"{safe.text(str(r.get('title') or ''))}</span>"
            f' <span class="owed-state">{safe.text(word)}</span>{by}'
            f"{_last_checked(safe, r)}{_check_button(r)}</p></li>"
        )
    body = (
        f'<ul class="thins">{"".join(items)}</ul>'
        if items
        else _empty("You owe nothing.")
        if not bad
        else ""
    )
    if bad:
        body += f'<p class="empty">{bad} entries could not be read (?).</p>'
    if envelope.get("truncated"):
        body += '<p class="empty">More are owed than were listed.</p>'
    return _register(
        ident="owed",
        name="Owed",
        figure=str(len(raw)),
        tone="needs",
        rule=rule,
        body=body,
        folds=bool(items),
    )


#: How a blocked issue's state reads, and where it sorts: ready first (the work is free
#: and nobody was told), then what still waits, then what could not be resolved.
_BLOCKED_STATES = {"unblocked": ("ready", 0), "blocked": ("waits", 1)}


def _blocked_ready(envelope: Mapping) -> int | str:
    """The legend's figure for *Free to proceed*: how many issues are ready."""
    if not _listed(envelope):
        return "?"
    return sum(
        1
        for r in envelope.get("rows") or ()
        if isinstance(r, Mapping) and r.get("state") == "unblocked"
    )


def _blocked_register(safe: _Sanitizer, envelope: Mapping) -> str:
    """The issues that are free to proceed (crowsnest#85), from openloops' blocker graph.

    One line each: the issue, its title, how long it has been free (or waiting), its state
    -- ``ready``, ``waits`` or ``?`` -- and what it waits on. A row openloops could not
    resolve reads ``?``: never ready, never dropped, and counted in the rule.
    """
    rule = (
        "Open issues waiting on another issue, with every blocker looked up. "
        + _fetched_note(safe, envelope)
    )
    if not _listed(envelope):
        why = safe.text(str(envelope.get("error") or "the listing failed"))
        return _register(
            ident="blocked",
            name="Free to proceed",
            figure="?",
            tone="unsure",
            rule=rule,
            body=f'<p class="empty">Unavailable: {why}</p>',
        )
    raw = list(envelope.get("rows") or ())
    rows = [r for r in raw if isinstance(r, Mapping)]
    bad = len(raw) - len(rows)
    rows.sort(
        key=lambda r: (
            _BLOCKED_STATES.get(str(r.get("state")), ("?", 2))[1],
            -_days(r, "unblocked_days"),
            -_days(r, "age_days"),
        )
    )
    tally = {"ready": 0, "waits": 0, "?": bad}
    items = []
    for r in rows:
        url = str(r.get("url") or "")
        word, _ = _BLOCKED_STATES.get(str(r.get("state")), ("?", 2))
        tally[word] += 1
        repo = str(r.get("repo") or "").rsplit("/", 1)[-1]
        label = f"{repo}#{r.get('number')}"
        link = _link(safe, url, label) or safe.text(label)
        if word == "ready":
            age = _days(r, "unblocked_days")
            on = ""
        else:
            age = _days(r, "age_days")
            # The edges that explain the word: the open ones for "waits", the ones that
            # could not be read for "?".
            names = [
                str(b.get("ref") or f"{b.get('repo') or '?'}#{b.get('number') or '?'}")
                for b in r.get("blockers") or ()
                if isinstance(b, Mapping)
                and str(b.get("state")) not in ("closed",)
                and (str(b.get("state")) == "open") == (word == "waits")
            ]
            on = (
                f' <span class="sep">·</span> {"waits on" if word == "waits" else "could not read"}'
                f" {safe.text(', '.join(names))}"
                if names
                else ""
            )
        css = {"ready": "done", "waits": "open", "?": "unknown"}[word]
        items.append(
            f'<li class="thin owed-row is-{css}">'
            f'<span class="thin-age">{age}d</span>'
            f'<p class="thin-ask">{link} <span class="owed-title">'
            f"{safe.text(str(r.get('title') or ''))}</span>"
            f' <span class="owed-state">{word}</span>{on}</p></li>'
        )
    rule += (
        f" {tally['ready']} ready, {tally['waits']} still waiting, {tally['?']} read ?."
    )
    body = (
        f'<ul class="thins">{"".join(items)}</ul>'
        if items
        else _empty("Nothing is waiting on another issue.")
        if not bad
        else ""
    )
    if bad:
        body += f'<p class="empty">{bad} entries could not be read (?).</p>'
    if envelope.get("truncated"):
        body += '<p class="empty">More were found than were looked up.</p>'
    return _register(
        ident="blocked",
        name="Free to proceed",
        figure=str(tally["ready"]),
        tone="free" if tally["ready"] else "unsure" if tally["?"] else "done",
        rule=rule,
        body=body,
        folds=bool(items),
    )


def _ref(safe: _Sanitizer, anchor: str, known: Mapping | None) -> str:
    """One reference as the row shows it: the link alone when its state is not known, else
    the link with its title, and, when closed or merged, muted and saying so."""
    if not known:
        return anchor
    title = str(known.get("title") or "").strip()
    if len(title) > REF_TITLE_LIMIT:
        title = title[: REF_TITLE_LIMIT - 1].rstrip() + "…"
    shown = anchor + (
        f' <span class="ref-title">{safe.text(title)}</span>' if title else ""
    )
    state = known.get("state")
    if state == "open":
        return f'<span class="ref is-open">{shown}</span>'
    when = str(known.get("closed_at") or "")[:10]
    said = f"{state} {when}".strip()
    return (
        f'<span class="ref is-closed" title="{safe.text(said)}">{shown}'
        f' <span class="ref-tag">{safe.text(state)}</span></span>'
    )


def _row(
    safe: _Sanitizer,
    row: Mapping[str, Any],
    clock: _Clock,
    *,
    chip: str,
    tone: str,
    lines: Sequence[str],
    reach: str = "",
    source: Sequence[str] | None = None,
) -> str:
    """One row: its chip, how long ago its item was said, then what it quotes and when.

    With ``source`` (a Needs-you card), the row leads with ``lines`` -- what to do -- and its
    meta line, then its buttons; what the session wrote (``source``), when, and its
    references go into one closed fold, the deferred layer (the action-first pass).
    """
    ident = _slug(str(row.get("label") or row.get("session_id") or ""))
    figure, unit = _said_age(row, clock)
    attended = _view.get().of(row)
    # A needs register is where a change is announced in words; anywhere else it is a dot.
    loud = tone == "needs"
    if source is not None:
        body = [
            f'<p class="ask">{safe.text(row.get("label"))}{_dot(attended, loud=loud)}</p>',
            *lines,
            _where(safe, row),
            *_attention_lines(safe, attended, clock, loud=loud),
            _controls(safe, row),
            _source_fold(safe, row, clock, source),
        ]
    else:
        body = [
            f'<p class="ask">{safe.text(row.get("label"))}{_dot(attended, loud=loud)}</p>',
            _where(safe, row),
            *lines,
            _when_line(row, clock),
            *_attention_lines(safe, attended, clock, loud=loud),
            _refs(safe, row),
            _controls(safe, row),
        ]
    return (
        f'<li class="row row--{tone}{_state_class(attended)}" id="session-{ident}"'
        f"{_item_attrs(safe, attended)}>"
        + _rail(chip, tone, figure, unit, reach=reach, live=_live_chip(row))
        + '<div class="body">'
        + "".join(body)
        + "</div></li>"
    )


_STATE_CLASSES = {
    _attention.SEEN: " row--seen",
    _attention.CHANGED: " row--changed",
    _attention.WOKE: " row--woke",
}


def _state_class(attended: _Attended | None) -> str:
    """``row--seen``, ``row--changed`` or ``row--woke``; nothing for a new row or a plain page."""
    return _STATE_CLASSES.get(attended.shown, "") if attended else ""


def _item_attrs(safe: _Sanitizer, attended: _Attended | None) -> str:
    """``data-item`` and ``data-rev``, for the console's script: interactive pages only.

    The static page has no script to read them, and carrying them there would make a page
    from an empty store differ from the page before attention existed. Both values are
    derived here -- a uuid and a hex digest -- and never text a session wrote.

    The console's attention arm needs three more things (crowsnest#56). ``data-group`` and
    ``data-why`` are the verdict's group and why, which every mark stores as ``seen_as``
    (#73): labels, never the reason. A custom ``verdicts=`` reader chooses them, so they
    reach the page through the sanitiser like any other text. And on a page that applied
    the store, ``data-shown`` and ``data-updated`` say how the row was drawn and from the
    record of which moment, so the script redraws it only from a newer document.
    """
    if attended is None or not _interactive.get():
        return ""
    attrs = (
        f' data-item="{_html.escape(attended.item, quote=True)}"'
        f' data-rev="{_html.escape(attended.rev, quote=True)}"'
    )
    if _view.get().arm and attended.now_as is not None:
        attrs += (
            f' data-group="{safe.text(attended.now_as.group)}"'
            f' data-why="{safe.text(attended.now_as.why)}"'
        )
    if attended.shown:
        attrs += f' data-shown="{_html.escape(attended.shown, quote=True)}"'
    if attended.record is not None and attended.record.updated_at:
        attrs += f' data-updated="{_html.escape(attended.record.updated_at, quote=True)}"'
    return attrs


def _dot(attended: _Attended | None, *, loud: bool) -> str:
    """The quiet mark on a row that changed or woke where a change is not announced.

    Triage-ux 2.2: only a change in *Needs you* interrupts. A session that moved to safe to
    close, or went busy, after the person dealt with it gets a dot, and the title's count
    leaves it out. The line under the masthead still counts it, as changed or landed: that
    line reports, it does not interrupt.
    """
    if attended is None or loud or attended.shown not in _BACK:
        return ""
    what = (
        "changed since you last looked"
        if attended.shown == _attention.CHANGED
        else "back from later"
    )
    return f'<span class="dot" role="img" aria-label="{what}" title="{what}"></span>'


def _wake_time(epoch: float, clock: _Clock) -> str:
    """When something put off comes back, the way the rows' times read: ``HH:MM`` in the
    page's zone, with the date when it is not ``made_at``'s day.

    >>> _wake_time(3600.0, _Clock(60.0, timezone.utc))
    '01:00'
    >>> _wake_time(2 * 86400.0, _Clock(86400.0, timezone.utc))
    '1970-01-03 00:00'
    """
    local = clock.local(epoch)
    same_day = local.date() == clock.local(clock.now).date()
    return local.strftime("%H:%M" if same_day else "%Y-%m-%d %H:%M")


def _first_line(text: str) -> str:
    """The first line of ``text`` that has anything on it, its whitespace collapsed.

    Never clipped here. A clip made before the sanitiser sees the text can cut a credential
    or a home path to a shape the sanitiser no longer recognises, and publish most of it;
    a long line wraps on the page instead.

    >>> _first_line('\\n  call Ana first \\nthen merge')
    'call Ana first'
    """
    for line in str(text or "").splitlines():
        if line.strip():
            return " ".join(line.split())
    return ""


def _plan(attended: _Attended | None) -> str:
    """The Later plan, once the item it was written for is back (triage-ux 2.8); else ``''``."""
    if attended is None or attended.shown not in _BACK:
        return ""
    record = attended.record
    if record is None or record.state != _attention.LATER or record.later is None:
        return ""
    return record.later.plan


def _note(attended: _Attended | None) -> str:
    """The first line of the row's note, on a page that applies the store; else ``''``."""
    if attended is None or not attended.shown:
        return ""
    record = attended.record
    return _first_line(record.note.text) if record is not None and record.note else ""


#: How a verdict's group and why read after "was:" on a row that changed (#73).
_GROUP_WORDS = {
    "needs_you": "needs you",
    "safe_to_close": "safe to close",
    "working": "working",
    "unclassified": "unclassified",
}
_WHY_WORDS = {"question": "a question", "decision": "a decision", "action": "an action"}


def _was(attended: _Attended) -> str:
    """``"was: needs you, a question; "`` from the record, or ``''``.

    Empty when the record predates ``seen_as``, and when the row is still what it was:
    then its group and why are on the row already, and only the ask's words changed.
    """
    record = attended.record
    was = record.seen_as if record is not None else None
    if was is None or was == attended.now_as:
        return ""
    words = _GROUP_WORDS.get(was.group, was.group.replace("_", " "))
    if was.why:
        words += f", {_WHY_WORDS.get(was.why, was.why)}"
    return f"was: {words}; "


def _back_text(attended: _Attended, clock: _Clock) -> str:
    """Why a row the person had dealt with is in front of them again, from their record.

    The record says what the person did -- saw it, put it off, marked it handled -- and,
    when it keeps ``seen_as`` (#73), what the item was then: its group and why, never its
    words, because a revision is a hash. So a changed row says what it was and what the
    person did, and the row's own lines say what it asks now.
    """
    record = attended.record
    state = record.state if record is not None else _attention.ACTIVE
    until = record.later.until if record is not None and record.later else None
    if attended.shown == _attention.WOKE:
        if state == _attention.LATER and until:
            wake = _attention.instant(until).timestamp()
            return f"you put it off until {_wake_time(wake, clock)}"
        if state == _attention.DONE:
            return "you had marked it handled"
        return "you had put it off"
    if state == _attention.DONE:
        return f"{_was(attended)}changed since you marked it handled"
    if state == _attention.LATER:
        return f"{_was(attended)}changed since you put it off"
    return f"{_was(attended)}changed since you saw it"


def _attention_lines(
    safe: _Sanitizer, attended: _Attended | None, clock: _Clock, *, loud: bool
) -> list[str]:
    """What a row gains from the person's record: why it is back, their plan, their note.

    The plan shows only when the item is back, which is when it was written for
    (triage-ux 2.8). The note shows whenever there is one, first line only. Both are the
    person's own words and go through the sanitiser like everything else.
    """
    if attended is None or not attended.shown:
        return []
    lines = []
    if loud and attended.shown in _BACK:
        lines.append(_line(safe, "back", _back_text(attended, clock)))
    plan = _plan(attended)
    if plan:
        lines.append(_line(safe, "plan", plan))
    note = _note(attended)
    if note:
        lines.append(_line(safe, "note", note))
    return lines


def _thin_marks(safe: _Sanitizer, attended: _Attended | None) -> str:
    """The plan of a row back from Later and a note's first line, inline on a one-line row."""
    sep = ' <span class="sep">·</span> '
    marks = ""
    for tag, text in (("plan", _plan(attended)), ("note", _note(attended))):
        if text:
            marks += f'{sep}<span class="note-mark">{tag}</span> {safe.text(text)}'
    if marks and _interactive.get():
        # What the console hides when it redraws the row from a newer record (#56).
        return f"<span data-drawn>{marks}</span>"
    return marks


def _live_chip(row: Mapping[str, Any]) -> str:
    """Where the console paints the row's live status (#58): hidden, and empty in static mode.

    ``data-address`` is the row's address through the page's sanitiser, which is how
    :func:`crowsnest.live.live_row` spells it in the ``live/roster`` document, so the
    script matches the two as strings. A fresh throwaway sanitiser: the label is already
    counted by the one that put it on the row, and a withheld one would count twice.
    """
    if not _interactive.get():
        return ""
    address = _html.escape(_publishable(_address(row)), quote=True)
    return (
        f'<span class="chip chip--live" data-live-chip data-address="{address}" hidden>'
        "</span>"
    )


def _controls(safe: _Sanitizer, row: Mapping[str, Any]) -> str:
    """The row's console: hidden until the page's ``db`` resolves; empty in static mode.

    ``data-reachable`` is ``"0"`` for a row from another home and ``"1"`` for the
    watcher's own: :func:`crowsnest.tools.roster` stamps ``home`` only when a row is
    *not* the watched one, so an empty ``home`` already means "mine" and no separate
    "own home" argument is needed here (crowsnest#52). The script hides **Ask** and
    **Tell** on an unreachable row and shows the ``.unreachable`` line in their place --
    a session under one config directory cannot message one under another (crowsnest#9).

    On a page with the attention arm, a row with an identity also offers **Seen**,
    **Later**, **Done** and **Note** (crowsnest#56). They start hidden even inside a
    console that has lit up: the script shows them once the page's ``attention`` documents
    have arrived, so a first tap never starts from a record it has not read.
    """
    if not _interactive.get():
        return ""
    reachable = "0" if row.get("home") else "1"
    buttons = "".join(
        f'<button type="button" data-kind="{kind}">{safe.text(label)}</button>'
        for kind, label in ROW_ACTIONS
    )
    view = _view.get()
    if view.arm and view.of(row) is not None:
        buttons += "".join(
            f'<button type="button" data-attend="{kind}" hidden>{safe.text(label)}</button>'
            for kind, label in ATTENTION_ACTIONS
        )
    return (
        f'<div class="acts" data-console hidden data-session="{safe.text(row.get("label"))}"'
        f' data-home="{safe.text(row.get("home") or "")}" data-reachable="{reachable}">'
        f"{buttons}"
        '<textarea hidden rows="2"></textarea>'
        '<button type="button" data-kind="send" hidden>Send</button>'
        '<p class="unreachable" hidden>on another account — open it there</p>'
        '<ul class="answers"></ul>'
        "</div>"
    )


def _line(safe: _Sanitizer, tag: str, value: Any) -> str:
    return f'<p class="line"><span class="tag">{tag}</span><code>{safe.text(value)}</code></p>'


# --------------------------------------------------------------------------------
# The registers.
# --------------------------------------------------------------------------------


#: What a row's chip says when triage classified it. A person scanning the page needs to
#: know *which kind* of needing before they read a word of the reason: a decision is a
#: minute of thought, an action is a trip to another window.
_WHY_CHIPS = {"decision": "decide", "action": "do", "question": "answer"}


#: What a screen reader and a tooltip say about a generated line.
GENERATED_NOTE = "written by a model from this session's own request, not its words"


def _generated(row: Mapping[str, Any]) -> str:
    """The row's generated action line as text, ``''`` when there is none for it."""
    lookup = _action_line.get()
    found = lookup(row) if lookup else None
    line = found.get("line") if isinstance(found, Mapping) else None
    return str(line) if line else ""


def _ask_text(row: Mapping[str, Any]) -> str:
    """What a needs-you row asks, in its own words: the question, else the reason, else
    what it waits for."""
    act = row.get("activity") or {}
    reason = (row.get("verdict") or {}).get("reason")
    return str(
        act.get("pending_question") or reason or row.get("waiting_for") or ""
    ).strip()


def _action(safe: _Sanitizer, row: Mapping[str, Any]) -> str:
    """The row's generated action line, labelled, or ``''`` when there is none for it."""
    line = _generated(row)
    if not line:
        return ""
    return (
        f'<p class="action" title="{GENERATED_NOTE}">'
        f'<span class="visually-hidden">generated: </span>{safe.text(line)}'
        ' <span class="gen-tag" aria-hidden="true">generated</span></p>'
    )


def _needs_you_row(safe: _Sanitizer, row: Mapping[str, Any], clock: _Clock) -> str:
    """A session holding for a person, with what it wants and in whose words."""
    act = row.get("activity") or {}
    verdict = row.get("verdict") or {}
    lines = []
    if row.get("waiting_for"):
        lines.append(_line(safe, "for", row["waiting_for"]))
    if act.get("pending_question"):
        lines.append(_line(safe, "asks", act["pending_question"]))
    reason = verdict.get("reason")
    if reason and reason not in (row.get("waiting_for"), act.get("pending_question")):
        lines.append(_line(safe, _WHY_CHIPS.get(verdict.get("why"), "needs"), reason))
    said = _ask_text(row)
    action = _action(safe, row)
    # What to do leads; the words it came from, whole, are in the fold. With a generated
    # line, two lines of what was said stay out to check it by; without one, the ask's
    # first clause stands in, marked raw.
    head = [action, _said_clip(safe, said)] if action else [_raw_action(safe, said)]
    chip = _WHY_CHIPS.get(verdict.get("why"), "waiting")
    # Reach is attention's one derived context (triage-ux 2.1). Only a page that applies
    # the store carries it, so a page from an empty store keeps its bytes.
    reach = _attention.reach(row) if _view.get().on else ""
    return _row(
        safe,
        row,
        clock,
        chip=chip,
        tone="needs",
        lines=[h for h in head if h],
        reach=reach,
        source=lines,
    )


#: What starts a clause that cannot stand alone: a quote cut mid-token, a table cell, a
#: code span or markup, or the tail of a URL.
_UNREADABLE = re.compile(r"^\s*(?:[`|~*;:,()\]}]|[A-Za-z]{1,4}[/`]|\d+\)\s*[a-z])")

#: A clause that opens by saying there is nothing, which a card must not lead with.
_SAYS_NOTHING = re.compile(r"^(?:none|nothing|n/?a)\b", re.IGNORECASE)

#: List markers and emphasis the first clause is read past (``1.``, ``-``, ``**``).
_LEAD_MARKUP = re.compile(r"^(?:\s*(?:[-*+>]|\d+[.)])\s+|\s*[*_]{1,3}(?=\S))+")

#: The fewest words a clause needs to stand in for a generated line.
RAW_MIN_WORDS = 3

#: How much of an ask's first clause stands in for a missing generated line.
RAW_LIMIT = 90


def _first_clause(text: str) -> str:
    """The ask up to its first sentence break, on one line, clipped.

    >>> _first_clause('Squash or rebase? The PR is https://x/y. Then tag it.')
    'Squash or rebase?'
    >>> _first_clause('Set the key — via tw-edit-secret; then restart')
    'Set the key'
    >>> _first_clause('1. **Merge** the PR. Then tag it.')
    'Merge the PR.'
    """
    one = _LEAD_MARKUP.sub("", " ".join(str(text or "").split())).replace("**", "")
    cut = re.split(r"(?<=[.?!])\s+|\s+[\u2014\u2013]\s+|;\s+", one, maxsplit=1)[0]
    if len(cut) < len(one) and _squeezed_note(one) and not _squeezed_note(cut):
        # what makes a secret one may stand past the break
        cut = _cut_short(one, len(cut) + 1)
    return _cut_short(cut, RAW_LIMIT)


def _raw_clause(said: str) -> str:
    """The ask's first clause when it can stand alone as what to do, else ``''``."""
    clause = _first_clause(said)
    if (
        len(clause.split()) < RAW_MIN_WORDS
        or _UNREADABLE.match(clause)
        or _SAYS_NOTHING.match(clause)
    ):
        return ""
    return clause


def _raw_action(safe: _Sanitizer, said: str) -> str:
    """The stand-in for a missing generated line: the ask's first clause, marked raw, or a
    pointer to the source when that clause cannot stand alone."""
    clause = _raw_clause(said)
    if not clause:
        return '<p class="action is-raw">open the source below</p>'
    return (
        f'<p class="action is-raw">{safe.text(clause)}'
        ' <span class="gen-tag">raw</span></p>'
    )


def _said_clip(safe: _Sanitizer, said: str) -> str:
    """Two lines of what the session said, beside a generated line, to check it by."""
    one = " ".join(said.split())
    return f'<p class="said-clip">It said: {safe.text(one)}</p>' if one else ""


def _source_fold(
    safe: _Sanitizer, row: Mapping[str, Any], clock: _Clock, lines: Sequence[str]
) -> str:
    """The card's deferred layer: its words whole, when they were said, its references."""
    refs = _refs(safe, row)
    count = refs.count("<a ")
    when = _when(row, clock)
    said = ""
    if when is not None:
        epoch, day, _ = when
        said = (
            day.isoformat() if day is not None else clock.local(epoch).strftime("%H:%M")
        )
    summary = " \u00b7 ".join(
        part
        for part in (
            "source",
            f"{count} ref{'s' if count != 1 else ''}" if count else "",
            f"said {said}" if said else "",
        )
        if part
    )
    return (
        f'<details class="source"><summary>{summary}</summary>'
        + "".join(lines)
        + _when_line(row, clock)
        + refs
        + "</details>"
    )


def _safe_to_close_row(safe: _Sanitizer, row: Mapping[str, Any], clock: _Clock) -> str:
    """A session that said, in its own words, that nothing is outstanding."""
    verdict = row.get("verdict") or {}
    lines = []
    if verdict.get("reason"):
        lines.append(_line(safe, "said", verdict["reason"]))
    return _row(safe, row, clock, chip="clear", tone="free", lines=lines)


def _waiting_row(safe: _Sanitizer, row: Mapping[str, Any], clock: _Clock) -> str:
    act = row.get("activity") or {}
    lines = []
    if row.get("waiting_for"):
        lines.append(_line(safe, "for", row["waiting_for"]))
    if act.get("pending_question"):
        lines.append(_line(safe, "asks", act["pending_question"]))
    return _row(safe, row, clock, chip="waiting", tone="needs", lines=lines)


def _finished_row(safe: _Sanitizer, row: Mapping[str, Any], clock: _Clock) -> str:
    act = row.get("activity") or {}
    lines = []
    if act.get("last_assistant_text"):
        lines.append(_line(safe, "said", act["last_assistant_text"]))
    return _row(safe, row, clock, chip="idle", tone="free", lines=lines)


def _working_row(safe: _Sanitizer, row: Mapping[str, Any], clock: _Clock) -> str:
    act = row.get("activity") or {}
    lines = []
    running = act.get("in_flight") or []
    if running:
        lines.append(_line(safe, "running", "; ".join(running)))
    return _row(safe, row, clock, chip="busy", tone="flight", lines=lines)


def _project_label(safe: _Sanitizer, row: Mapping[str, Any]) -> str:
    """The project as a row names it: the repository, or its folder tagged as one."""
    _, name, is_folder = project_of(row)
    tag = ' <span class="folder-tag">folder</span>' if is_folder and name else ""
    return safe.text(name) + tag


def _by_project(
    rows: Sequence[Mapping[str, Any]],
) -> list[tuple[str, list[Mapping[str, Any]]]]:
    """Rows grouped by :func:`crowsnest.groupings.project_of`, repositories by name, folders after them."""
    groups: dict[tuple[bool, str, str], list[Mapping[str, Any]]] = {}
    for row in rows:
        key, name, is_folder = project_of(row)
        groups.setdefault((is_folder, name.casefold(), key), []).append(row)
    return [(_project_heading(found[0]), found) for _, found in sorted(groups.items())]


def _project_heading(row: Mapping[str, Any]) -> str:
    _, name, is_folder = project_of(row)
    return f"{name} · no repository" if is_folder else name


#: How many references a quiet row shows. A quiet session is one line, and the point of
#: the line is to be scannable; its whole reference list is in ``crowsnest show``.
QUIET_REFS = 3


def _thin_refs(safe: _Sanitizer, row: Mapping[str, Any]) -> str:
    """The first few of a quiet row's references, inline.

    Quiet is where nearly every session ends up on a busy machine, so a page that linked
    only the loud ones would leave most of its references unclickable -- which is the
    whole thing this is for.
    """
    anchors = []
    seen: set[str] = set()
    for loc in (row.get("links") if _links_shown.get() else None) or ():
        if not isinstance(loc, Mapping):
            continue
        url = str(loc.get("url") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        anchor = _link(safe, url, _label_for(url, loc.get("text", "")))
        if anchor:
            anchors.append(anchor)
        if len(anchors) >= QUIET_REFS:
            break
    if not anchors:
        return ""
    return ' <span class="sep">·</span> ' + " ".join(anchors)


def _quiet_group(
    safe: _Sanitizer, project: str, rows: Sequence[Mapping[str, Any]], clock: _Clock
) -> str:
    items = []
    for row in rows:
        # A quiet row quotes nothing, so its age is how long it has been in its status.
        figure, unit = _status_age(row, clock.now)
        ident = _slug(str(row.get("label") or row.get("session_id") or ""))
        attended = _view.get().of(row)
        home = row.get("home")
        tail = f' <span class="sep">·</span> {safe.text(home)}' if home else ""
        opener = _way_in(safe, row)
        if opener:
            tail += f' <span class="sep">·</span> {opener}'
        tail += _thin_refs(safe, row)
        tail += _thin_marks(safe, attended)
        unknown = _is_unknown(row)
        items.append(
            f'<li class="thin{" is-unknown" if unknown else ""}{_state_class(attended)}"'
            f' id="session-{ident}"{_item_attrs(safe, attended)}>'
            f'<span class="thin-age">{figure}{unit}</span>'
            f'<p class="thin-ask">{_UNKNOWN_MARK if unknown else ""}'
            f"{safe.text(row.get('label'))}"
            f"{_dot(attended, loud=False)}{_live_chip(row)}{tail}</p>"
            "</li>"
        )
    return (
        f'<p class="subhead">{safe.text(project)}</p>'
        f'<ul class="thins">{"".join(items)}</ul>'
    )


def _register_from_rows(
    safe: _Sanitizer,
    rows: Sequence[Mapping[str, Any]],
    clock: _Clock,
    *,
    row_fn,
    ident: str,
    name: str,
    tone: str,
    rule: str,
    empty: str,
    lead: str = "",
    seen_above: bool = False,
    start_open: bool = False,
) -> str:
    """A register of full rows. ``lead`` is markup that opens its body (the WIP line)."""
    figure = str(len(rows))
    if rows:
        items = "".join(row_fn(safe, r, clock) for r in rows)
        body = f'{lead}<ol class="ledger">{items}</ol>'
    else:
        body = lead + _empty(empty)
    return _register(
        ident=ident,
        name=name,
        figure=figure,
        tone=tone,
        rule=rule,
        body=body,
        seen_above=seen_above,
        folds=bool(rows),
        start_open=start_open,
    )


#: What an unclassified row says before its name: not known, never "fine".
_UNKNOWN_MARK = '<span class="unknown-mark" title="nothing it wrote says whether it needs you">?</span>'


def _is_unknown(row: Mapping[str, Any]) -> bool:
    """Did triage read this row and find nothing it could say (``unclassified``)?"""
    verdict = row.get("verdict")
    return isinstance(verdict, Mapping) and verdict.get("group") == "unclassified"


def _quiet_register(
    safe: _Sanitizer, rows: Sequence[Mapping[str, Any]], clock: _Clock
) -> str:
    figure = str(len(rows))
    if rows:
        body = "".join(
            _quiet_group(safe, project, group_rows, clock)
            for project, group_rows in _by_project(rows)
        )
        if _view.get().arm:
            # Quiet's head leaves Quiet's own rows alone, and most sessions end up here:
            # the foot's Seen above reaches them (review of #56).
            body += f'<p class="seen-above-foot">{_SEEN_ABOVE}</p>'
    else:
        body = _empty("Nothing else is alive.")
    # A session triage could not read has not said it is fine: drawn calm, it reads as
    # finished, and it may be waiting on the person. So the register takes the unknown
    # tone as soon as one row in it is unclassified, and says why (the action-first pass).
    unknown = any(_is_unknown(row) for row in rows)
    return _register(
        ident="quiet",
        name="Quiet",
        figure=figure,
        tone="unsure" if unknown else "done",
        rule=(
            "Nothing here has said whether it needs you. Some may. Grouped by project."
            if unknown
            else "Everything else, grouped by project."
        ),
        body=body,
        seen_above=True,
        folds=bool(rows),
    )


# --------------------------------------------------------------------------------------
# Your questions (#129)

#: How many questions show before the rest fold under *more*.
QUESTIONS_SHOWN = 10

#: The most characters of a half page the page carries (`crowsnest.halves.MAX_CHARS`).
HALF_PAGE_LIMIT = 1800

#: How many *probably read* questions a register lists (#233); the summary counts them all.
PROBABLY_READ_SHOWN = 100

#: The same on the register's own page (#233), which is where the unread answers are read:
#: more of them show, and the rest still fold, so the page stays small on a phone.
QUESTIONS_PAGE_SHOWN = 15

#: How much of a message and an answer a question's fold carries; the page's sanitiser
#: runs first (`crowsnest.live.publishable`), so a clip never cuts a secret in half (#83).
QUESTION_TEXT_LIMIT = 2500

#: The same, for a question under *more*, whose fold carries only the question and the
#: answer's opening: most are never opened, and two hundred of them whole made the page
#: megabytes. The session holds the rest.
QUESTION_FOLDED_LIMIT = 400

#: A raw answer gist: the reply's first sentence, clipped.
ANSWER_GIST_LIMIT = 140

_QUESTION_CHIPS = {
    "unanswered": "needs",
    "partly": "unsure",
    "pending": "flight",
    "elsewhere": "waits",
}

_QUESTION_READ = (_attention.SEEN, _attention.LATER, _attention.DONE)

#: The notes a question's corrections write (#129). The console's script writes the same
#: words (`data-correct`); a wrong pair names the answer it was said of, so a new answer
#: is shown again.
NOT_A_QUESTION = "not a question"
WRONG_PAIR = "wrong pair:"


def _noted(row: Mapping[str, Any]) -> str:
    """The person's correction of a question, from its record's note: ``"question"``,
    ``"pair"`` (for the answer it shows now), or ``""``."""
    attended = _view.get().of(row)
    record = attended.record if attended else None
    text = str(record.note.text if record and record.note else "").strip()
    if text == NOT_A_QUESTION:
        return "question"
    if text == f"{WRONG_PAIR} {row.get('answer_hash') or ''}".strip():
        return "pair"
    return ""


def _published(value: Any, limit: int) -> str:
    """``value`` sanitised, clipped, and escaped for the page, on one line."""
    from crowsnest.live import publishable_line

    return _html.escape(publishable_line(str(value or ""), limit=limit), quote=False)


def _published_lines(value: Any, limit: int) -> str:
    """``value`` sanitised line by line, its line breaks kept, clipped at ``limit``."""
    from crowsnest.live import publishable_lines

    return _html.escape(publishable_lines(value, limit), quote=False)


def _first_sentence(text: str) -> str:
    one = " ".join(str(text or "").split())
    return re.split(r"(?<=[.?!])\s+", one, maxsplit=1)[0]


def _is_unread(row: Mapping[str, Any]) -> bool:
    """Unread: no record, or changed since the person marked it; a running turn never."""
    if row.get("state") == "pending" or row.get("unsure") or _noted(row) == "question":
        return False
    return _view.get().shown(row) not in _QUESTION_READ


def _answers_unread(row: Mapping[str, Any]) -> bool:
    """An answer the person has probably not read (#233): :func:`_is_unread`, and, when
    the row says (``probably_unread``, from :func:`crowsnest.questions.probably_unread`),
    an answer after which they typed nothing in that session. A row that does not say
    counts as :func:`_is_unread` does, as every row did before."""
    if "probably_unread" not in row:
        return _is_unread(row)
    return bool(row["probably_unread"]) and _is_unread(row) and _noted(row) != "pair"


def question_marks(
    questions: Sequence[Mapping[str, Any]],
    *,
    made_at: str | None = None,
    now: float | None = None,
    store: MutableMapping[str, dict] | None = None,
    plain: bool = False,
    row_context: RowContext | None = None,
) -> list[dict]:
    """What the person's record says of each question, in the order given.

    One mapping per question: ``item`` and ``rev`` (what a mark on it names, empty for a
    row with no identity), ``shown`` (how the record presents it), ``unread``, and
    ``noted``: the person's correction of it, ``"question"`` (it was not one), ``"pair"``
    (the answer shown is not its answer) or ``""``. It is the rule the questions
    register's count is rendered by, for another view of the same questions (the
    relations page's inbox), so that a page and the one beside it are counted alike.
    ``made_at`` is the moment the page is made, read as :func:`render_report` reads it
    (``now``, in Unix seconds, when there is no such text); ``store`` and ``plain`` mean
    what they mean there.
    """
    import time

    asked = list(questions)
    if made_at is not None:
        now = _epoch(made_at)
    view = _attention_view(
        (),
        now=time.time() if now is None else now,
        store=store,
        plain=plain,
        row_context=RowContext() if row_context is None else row_context,
        with_ids=True,
        also=asked,
    )
    token = _view.set(view)
    try:
        marks = []
        for row in asked:
            attended = view.of(row)
            marks.append(
                {
                    "item": attended.item if attended else "",
                    "rev": attended.rev if attended else "",
                    "shown": attended.shown if attended else "",
                    "unread": _is_unread(row),
                    "probably_unread": _answers_unread(row),
                    "noted": _noted(row),
                }
            )
        return marks
    finally:
        _view.reset(token)


def _is_ranked(rows: Sequence[Mapping[str, Any]]) -> bool:
    """Whether the rows say which answers were probably read (#233). Rows built by an
    older caller do not, and keep the order and the single list they always had."""
    return any("probably_unread" in r for r in rows)


def _question_group(row: Mapping[str, Any]) -> int:
    """Where a ranked question stands (#233): ``0`` an answer probably unread, ``1``
    waiting (no answer yet, or put off to Later), ``2`` probably read: the person typed
    again after the answer, or marked it Seen. A ranking, never a verdict."""
    if _answers_unread(row):
        return 0
    shown = _view.get().shown(row)
    if shown == _attention.LATER:
        return 1
    if shown in _QUESTION_READ:
        return 2
    answerless = row.get("state") in ("unanswered", "pending") or _noted(row) == "pair"
    return 1 if answerless else 2


def _question_order(rows: Sequence[Mapping[str, Any]]) -> list:
    """Probably-unread answers first, then those still waiting, then the rest, each the
    freshest asked first (#233); one message's questions keep their order. Rows that do
    not say which answers were read (:func:`_is_ranked`) keep the older order: unanswered
    first, then the freshest asked. Seen and Later do not move a row in that order."""
    ranked = _is_ranked(rows)
    return sorted(
        rows,
        key=lambda r: (
            _question_group(r) if ranked else r.get("state") != "unanswered",
            -float(r.get("asked_epoch") or 0),
            str(r.get("prompt_uuid") or ""),
            int(r.get("k") or 0),
        ),
    )


def _marked(
    safe: _Sanitizer, prompt: str, question: str, *, limit: int = QUESTION_TEXT_LIMIT
) -> str:
    """The message as typed, sanitised and clipped, with the question in ``<mark>``."""
    shown = _published_lines(prompt, limit)
    asked = _published(question, QUESTION_TEXT_LIMIT)
    if asked and asked in shown:
        return shown.replace(asked, f"<mark>{asked}</mark>", 1)
    return shown


def _question_controls(safe: _Sanitizer, row: Mapping[str, Any]) -> str:
    """Seen, Later, Done and Note, on an interactive page with the attention arm."""
    view = _view.get()
    if not _interactive.get() or not view.arm or view.of(row) is None:
        return ""
    buttons = "".join(
        f'<button type="button" data-attend="{kind}" hidden>{safe.text(label)}</button>'
        for kind, label in ATTENTION_ACTIONS
    )
    fixes = '<button type="button" data-correct="question" hidden>not a question</button>'
    if row.get("answer"):
        fixes = (
            '<button type="button" data-correct="pair" hidden>wrong pair</button>' + fixes
        )
    return (
        '<div class="acts" data-console hidden data-session="" data-home=""'
        f' data-reachable="0">{buttons}<span class="corrections">{fixes}</span>'
        '<ul class="answers"></ul></div>'
    )


def _page_link(url: Any, label: str) -> str:
    """An anchor to a page of the owner's own site (``/path/page.html#t-...``) or an
    ``https`` address: the address :func:`crowsnest.question_pages.link` built from the
    config's ``pages_href``. It is checked and escaped here as it would be on any page;
    the sanitiser's link rule is for other people's addresses and refuses a path."""
    from crowsnest.config import is_page_address

    text = str(url or "").strip()
    if (
        not text
        or not is_page_address(text)
        or text.startswith("#")
        or any(c in text for c in "\"'<>\\ \n\t")
    ):
        return ""
    return (
        f'<a class="read-at" href="{_html.escape(text, quote=True)}"{_NEW_TAB}>'
        f"{_html.escape(label, quote=False)}</a>"
    )


def _half_page(row: Mapping[str, Any], *, lean: bool, limit: int) -> str:
    """The answer at about half a page, opened from the card (#234), or ``""``.

    A reply that fits is drawn as it is, its markdown through :mod:`crowsnest.mdlite` and
    the page's sanitiser (line by line, before any markup is made); a longer one is the
    condensed ``generated`` text, or the reply's first half page tagged ``raw`` when there
    is none. The source stays under the card's *source* fold. Left out of a lean row and of
    a row folded under *more*, whose cards carry only the question and the answer's opening,
    and of a reply the card's own gist already shows whole."""
    from crowsnest.live import publishable
    from crowsnest.mdlite import render as markdown

    kind, answer = row.get("half_kind"), str(row.get("answer") or "")
    if lean or limit < QUESTION_TEXT_LIMIT or kind not in ("full", "generated", "raw"):
        return ""
    if not answer.strip() or len(" ".join(answer.split())) <= ANSWER_GIST_LIMIT:
        return ""
    text = answer if kind == "full" else str(row.get("half_text") or "")
    if not text.strip():
        return ""
    # What only shows as a secret over several lines is withheld first, then the renderer
    # sanitises each line, and again with its markup marks removed. No `limit` on the sanitiser:
    # clipping squeezes a line's spaces, and a code block needs its indentation.
    from crowsnest.live import withhold_lines

    drawn = markdown(withhold_lines(text)[: 2 * HALF_PAGE_LIMIT], clean=publishable)
    if not drawn:
        return ""
    tag = {
        "generated": f' <span class="gen-tag" title="{GENERATED_NOTE}">generated</span>',
        "raw": ' <span class="gen-tag">raw</span>',
    }.get(kind, "")
    note = {
        "generated": "Condensed from the whole reply, which is under <em>source</em> below.",
        "raw": "The first half page of the reply; the rest is under <em>source</em> below.",
    }.get(kind, "")
    return (
        f'<details class="half"><summary>half a page{tag}</summary>'
        f'<div class="half-body">{drawn}</div>'
        + (f'<p class="half-src">{note}</p>' if note else "")
        + "</details>"
    )


def _question_row(
    safe: _Sanitizer,
    row: Mapping[str, Any],
    clock: _Clock,
    *,
    homes: int,
    limit: int = QUESTION_TEXT_LIMIT,
    lean: bool = False,
) -> str:
    """One question: its gist, its answer's, where it was asked; the words in a fold.

    ``lean`` leaves out the opening of the reply and the fold (the rows of the *probably
    read* fold, #233, of which a page may hold hundreds and which few are opened): the
    gists and where the session is stay, and the words are in the session."""
    attended = _view.get().of(row)
    put_off = " qrow--put-off" if attended and attended.shown == _attention.LATER else ""
    noted = _noted(row)
    if noted == "pair":
        # The person said this answer is not this question's: show none until another comes.
        row = {
            **row,
            "state": "unanswered",
            "answer": "",
            "a_gist": "",
            "answered_by": "",
        }
    elif noted == "question":
        row = {**row, "unsure": True}
    state = str(row.get("state") or "")
    figure, unit = _since(clock.now - float(row.get("asked_epoch") or clock.now))
    chip = state if state in _QUESTION_CHIPS else ""
    tone = _QUESTION_CHIPS.get(state, "waits")
    raw = ' <span class="gen-tag">raw</span>'
    made = (
        f' <span class="gen-tag" title="{GENERATED_NOTE}">generated</span>'
        if not row.get("unsure")
        else ' <span class="gen-tag unsure-tag">'
        + ("not a question" if noted == "question" else "unsure")
        + "</span>"
    )
    # A lean row says what the label means once, on the question's.
    a_tag = made.replace(f' title="{GENERATED_NOTE}"', "") if lean else made
    if row.get("q_gist"):
        question = f"{_published(row['q_gist'], ANSWER_GIST_LIMIT)}{made}"
    else:
        # A sentence the model did not take for a question keeps its words, marked so.
        tag = made if row.get("unsure") else raw
        question = f"{_published(row.get('question'), ANSWER_GIST_LIMIT)}{tag}"
    if state == "pending":
        answer = '<p class="a-gist is-empty">still working on it</p>'
    elif state == "unanswered" or not row.get("answer"):
        answer = '<p class="a-gist is-empty">no answer in this turn</p>'
    elif row.get("a_gist"):
        # The gist leads; the reply's opening stays out to check it by.
        answer = (
            f'<p class="a-gist">{_published(row["a_gist"], ANSWER_GIST_LIMIT)}'
            f"{a_tag}</p>"
            + (
                ""
                # Under *more* the fold holds the same opening: say it once.
                if lean or limit < QUESTION_TEXT_LIMIT
                else f'<p class="said-clip">It said: {_published(row["answer"], 400)}</p>'
            )
        )
    else:
        answer = (
            '<p class="a-gist">'
            f"{_published(_first_sentence(row['answer']), ANSWER_GIST_LIMIT)}{raw}</p>"
        )
    where = [safe.text(row.get("label") or "a session")]
    folder = Path(str(row.get("cwd") or "")).name
    if folder and folder != row.get("label"):
        where.append(safe.text(folder))
    if homes > 1 and row.get("home"):
        where.append(safe.text(row["home"]))
    # Read the answer where it was given (a read-only page of the session, #235), and
    # continue in claude.ai, which an exited session still opens, read-only.
    read = _page_link(row.get("read_url"), "read at the answer")
    if read:
        where.append(read)
    link = _link(
        safe, row.get("session_url"), "continue in claude.ai" if read else "open"
    )
    if link:
        where.append(link)
    elif not read and not row.get("alive"):
        where.append('<span class="gone">exited</span>')
    if row.get("answered_by"):
        # Answered in another session, or in a later turn after a relay came back.
        by = safe.text(row["answered_by"])
        there = _link(safe, row.get("answered_url"), f"answered by {row['answered_by']}")
        where.append(there or f"answered by {by}")
    asked_at = clock.local(float(row.get("asked_epoch") or clock.now)).strftime("%H:%M")
    answered = _said_epoch(row.get("answered_at"))
    summary = f"source · asked {asked_at}" + (
        f" · answered {clock.local(answered).strftime('%H:%M')}" if answered else ""
    )
    if row.get("answered_by"):
        summary += f" by {safe.text(row['answered_by'])}"
    # Under *more*, the question's own words stand for the message.
    message = row.get("prompt") if limit >= QUESTION_TEXT_LIMIT else row.get("question")
    marked = _marked(safe, message, row.get("question"), limit=limit)
    fold = (
        f'<details class="source"><summary>{summary}</summary>'
        f'<p class="q-full">{marked}</p>'
        + (
            f'<div class="a-full">{_published_lines(row["answer"], limit)}</div>'
            if row.get("answer")
            else ""
        )
        + "</details>"
    )
    body = [
        f'<p class="q-gist">{question}</p>',
        answer,
        _half_page(row, lean=lean, limit=limit),
        '<p class="where">' + ' <span class="sep">·</span> '.join(where) + "</p>",
        *_attention_lines(safe, attended, clock, loud=False),
        _question_controls(safe, row),
        "" if lean else fold,
    ]
    # Which answer a "wrong pair" is said of: a digest, never the words.
    answer_attr = (
        f' data-answer="{_html.escape(str(row["answer_hash"]), quote=True)}"'
        if _interactive.get() and row.get("answer_hash")
        else ""
    )
    # An answer the person probably read (they typed after it) or none yet: the page's
    # script counts unread by the same rule (`unread` in ATTENTION_SCRIPT, #233).
    if (
        _interactive.get()
        and "probably_unread" in row
        and (noted or not row["probably_unread"])
    ):
        answer_attr += " data-by-reply"
    # What the register's figure leaves out however the person marks it: a question the
    # model doubts, or one they said is not (:func:`_is_unread`). The scripts' `recount`
    # skips these rows, so the live figure and the rendered one use one rule (#255).
    if _interactive.get() and (row.get("unsure") or noted == "question"):
        answer_attr += " data-uncounted"
    ident = (
        attended.item
        if attended
        else _slug(f"{row.get('session_id')}-{row.get('prompt_uuid')}-{row.get('k')}")
    )
    return (
        f'<li class="row row--{tone} qrow qrow--{safe.text(state)}'
        f"{_state_class(attended)}{put_off}"
        f'" id="question-{ident}"{_item_attrs(safe, attended)}{answer_attr}>'
        + _rail(chip, tone, figure, unit)
        + '<div class="body">'
        + "".join(body)
        + "</div></li>"
    )


def _said_epoch(stamp: Any) -> float | None:
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()


def _questions_register(
    safe: _Sanitizer,
    rows: Sequence[Mapping[str, Any]],
    clock: _Clock,
    *,
    shown_n: int = QUESTIONS_SHOWN,
) -> str:
    """*Your questions*: what the person asked their sessions, each with its answer (#129).

    The figure is the unread count, the questions asked beside it. Ten (``shown_n``) show,
    unanswered first and then the freshest; the rest, and those marked Done, fold under
    *more*. Rows that say which answers were probably read (#233) show the probably
    unread answers first, then those still waiting for one, and fold the rest under
    *probably read*; the figure then counts the answers not read.
    """
    homes = len({r.get("home") for r in rows if r.get("home")})
    ordered = _question_order(rows)
    view = _view.get()
    # What the person filed (Done), and what the model doubts is a question at all, wait
    # in the fold; neither is counted.
    filed = [
        r
        for r in ordered
        if view.shown(r) == _attention.DONE or r.get("unsure") or _noted(r) == "question"
    ]
    folded = {id(r) for r in filed}
    active = [r for r in ordered if id(r) not in folded]
    read: list = []
    if _is_ranked(rows):
        read = [r for r in active if _question_group(r) == 2]
        active = [r for r in active if _question_group(r) < 2]
    shown, rest = active[:shown_n], active[shown_n:] + filed
    unread = sum(1 for r in rows if _answers_unread(r))
    if rows:
        # *Read them* walks the unread one card at a time where script runs; without it,
        # it is the link to this register.
        body = (
            '<p class="read-them"><a class="go-through" href="#questions" data-deck-unread>'
            f"Read them ({unread})</a></p>"
            if unread
            else ""
        )
        body += f'<ol class="rows">{"".join(_question_row(safe, r, clock, homes=homes) for r in shown)}</ol>'
        if rest:
            body += (
                f'<details class="more"><summary>more · {len(rest)}</summary>'
                f'<ol class="rows">{"".join(_question_row(safe, r, clock, homes=homes, limit=QUESTION_FOLDED_LIMIT) for r in rest)}</ol>'
                "</details>"
            )
        if read:
            # Most of a fortnight's questions are here and few are opened: the newest
            # show, in lean rows, and the count says how many more there are.
            # A question with no answer, or one still partly answered, is never left out.
            listed = read[:PROBABLY_READ_SHOWN] + [
                r for r in read[PROBABLY_READ_SHOWN:] if r.get("state") != "answered"
            ]
            older = len(read) - len(listed)
            body += (
                f'<details class="more more--read"><summary>probably read · {len(read)}</summary>'
                f'<ol class="rows">{"".join(_question_row(safe, r, clock, homes=homes, limit=QUESTION_FOLDED_LIMIT, lean=True) for r in listed)}</ol>'
                + (
                    f'<p class="empty">{older} older answered ones are not listed: `crowsnest questions --json` has them.</p>'
                    if older
                    else ""
                )
                + "</details>"
            )
        if view.arm:
            # Scoped to this register: the page's *Seen above* would mark the Needs-you
            # rows above it too. Like it, it leaves what a closed fold holds alone.
            body += (
                '<p class="seen-above-foot"><button type="button" class="seen-above"'
                ' data-seen-above="questions" hidden>All read</button></p>'
            )
    else:
        body = _empty("No questions asked in the last two weeks.")
    return _register(
        ident="questions",
        name="Your questions",
        figure=str(unread),
        tone="waits",
        rule=(
            "Answers you have not read first: nothing typed after them in that session. "
            f"The rest is folded. {len(rows)} asked."
            if _is_ranked(rows)
            else f"What you asked your sessions, with what each answered. Unread until you say Seen. {len(rows)} asked."
        ),
        body=body,
        folds=bool(rows),
    )


def _lineage_register(safe: _Sanitizer, found: Any) -> str:
    """The spawn forest, drawn, when the roster carries one and it has a shape.

    Left out entirely when no session was started by another: the figure would be a list
    of everything, and the registers above are already that list. The drawing is
    :func:`crowsnest.tree.render`'s -- inline SVG with the layout computed in Python, so
    the page still loads nothing from anywhere.
    """
    if not isinstance(found, Mapping):
        return ""
    from crowsnest.tree import layout as _layout
    from crowsnest.tree import render as _draw

    # Every string in the figure goes through the page's sanitiser, exactly as in every
    # other register. Without this the drawing would be the one region of a published page
    # that skipped it -- and this page is published.
    rows = _layout(found)
    figure = _draw(
        found,
        layout=lambda _found: rows,
        text=safe.text,
        entry=lambda row: _tree_name(safe, row),
    )
    if not figure:
        return ""
    gone = sum(1 for row in rows if not row.alive)
    rule = "Each session under the one that started it."
    if gone:
        rule += (
            f" {gone} of them has exited, drawn hollow, with its children still under it."
        )
    # The number counts what the figure *draws*. A big "15" over a picture of nine
    # connectors is the register lying about its own contents.
    return _register(
        ident="lineage",
        name="Who started whom",
        figure=str(sum(1 for row in rows if row.parent_row >= 0)),
        tone="done",
        rule=rule,
        body=figure,
        folds=True,
    )


def _masthead(
    safe: _Sanitizer,
    stamp: str,
    title: str,
    *,
    zone: str,
    settings: AttentionSettings,
) -> str:
    """The masthead: the stamp in the largest type and the page's caveats behind one fold.

    The caveats fold because they are the same two paragraphs every time, and on a phone
    they were the whole first screen. The registers' figures are the board's legend
    (:func:`_board`), which replaced the tally strip here.
    """
    return (
        '<header class="masthead">'
        '<p class="eyebrow">crowsnest <span class="sep">·</span> snapshot, not a status page</p>'
        f"<h1>{safe.text(title)}</h1>"
        f'<p class="stamp">as of {stamp}</p>'
        '<details class="about"><summary>How to read this page</summary>'
        '<p class="claim">Every session below was alive at that moment, read from its '
        "registry entry and the tail of its transcript, and nothing since. Re-run "
        "<code>crowsnest report</code> for a newer one.</p>"
        f'<p class="claim">Times on the rows are in {safe.text(zone)}. Each is when the '
        "words beside it were said, taken from where they were said, never the time this "
        "page was made. A time with a dotted underline is only when a ledger was last "
        "written: its words may be older. Tap or hover it to be told so.</p></details>"
        + _console(settings)
        + "</header>"
    )


@dataclass(frozen=True)
class _Group:
    """One of the board's groups: the register it links to, the legend's word, its tone,
    its rows, and how its tiles are drawn (``card``, ``pair``, ``chip``; ``""`` for a
    legend entry with no tiles, such as Owed)."""

    ident: str
    word: str
    tone: str
    rows: Sequence[Mapping[str, Any]] = ()
    kind: str = ""
    count: int | str | None = None

    @property
    def figure(self) -> int | str:
        return len(self.rows) if self.count is None else self.count


#: How much of a two-line tile's second line is carried; CSS clips it to one line.
TILE_LINE_LIMIT = 140

#: The order the tile grids are drawn in (spec B1): what needs the person, full width,
#: then what moved, two up, then everything that has not said, then what is finished.
_TILE_ORDER = ("card", "pair", "unknown", "chip")

#: A tile drawn from the store says so in classes of the static page's own, as a row does
#: (``row--seen``); ``is-seen`` is the console's, which the script sets as the row changes.
_TILE_STATES = {_attention.SEEN: " tile--seen"}


def _tile_line(row: Mapping[str, Any], kind: str) -> tuple[str, bool]:
    """A tile's second line, and whether it is the page's own stand-in (drawn raw)."""
    act = row.get("activity") or {}
    if kind == "card":
        line = _generated(row) or _raw_clause(_ask_text(row))
        return (line, False) if line else ("open it to see what it asks", True)
    if row.get("status") == "busy":
        text = "; ".join(act.get("in_flight") or ())
    else:
        text = act.get("last_assistant_text") or ""
    return _shown_line(text, limit=TILE_LINE_LIMIT), False


def _tile(safe: _Sanitizer, row: Mapping[str, Any], clock: _Clock, group: _Group) -> str:
    """One session as a tile: a link to its row, never a second copy of it."""
    ident = _slug(str(row.get("label") or row.get("session_id") or ""))
    attended = _view.get().of(row)
    state = _TILE_STATES.get(attended.shown, "") if attended else ""
    tone = "unsure" if group.ident == "quiet" and _is_unknown(row) else group.tone
    figure, unit = _said_age(row, clock)
    age = f'<span class="tile-age">{figure}{" " + unit if unit else ""}</span>'
    mark = (
        '<span class="tile-mark" aria-hidden="true">?</span>' if tone == "unsure" else ""
    )
    name = f'<span class="tile-name">{mark}{safe.text(row.get("label"))}</span>'
    inner = name + age
    if group.kind in ("card", "pair"):
        text, raw = _tile_line(row, group.kind)
        if text:
            gen = group.kind == "card" and not raw and bool(_generated(row))
            title = f' title="{GENERATED_NOTE}"' if gen else ""
            inner += (
                f'<span class="tile-line{" is-raw" if raw else ""}"{title}>'
                f"{safe.text(text)}</span>"
            )
    return (
        f'<li class="tile tile--{group.kind} tone-{tone}{state}">'
        f'<a href="#session-{ident}">{inner}</a></li>'
    )


def _board(safe: _Sanitizer, groups: Sequence[_Group], clock: _Clock) -> str:
    """The first screen (spec B1): the legend, *Go through them*, and a tile per session.

    The legend is the registers' figures in page order, each linking to its register, so
    it never contradicts the page under it (#109: the tally strip it replaced once counted
    registry statuses, and "0 waiting" sat over "9 Needs you"). A zero is dimmed, never
    dropped. Every tile links to its row: a session is one tile and one row, and the
    board holds nothing the registers below do not.
    """
    legend = "".join(
        f'<li class="tone-{g.tone}{"" if g.figure else " is-zero"}">'
        f'<a href="#{g.ident}"><b>{g.figure}</b> <span>{safe.text(g.word)}</span></a></li>'
        for g in groups
    )
    needing = next((g for g in groups if g.kind == "card"), None)
    go = (
        f'<a class="go-through" href="#{needing.ident}">Go through them '
        f"({len(needing.rows)})</a>"
        if needing is not None and needing.rows
        else ""
    )

    views = [
        ("session", "Session", _grids(safe, groups, clock)),
        *(
            (key, label, _headed(safe, groups, clock, place))
            for key, label, place in _groupings.get()([r for g in groups for r in g.rows])
        ),
    ]
    picks = "".join(
        f'<input type="radio" class="view-pick" name="board-view" id="board-by-{key}"'
        f"{' checked' if i == 0 else ''}>"
        for i, (key, _, _) in enumerate(views)
    )
    switch = "".join(
        f'<label for="board-by-{key}">{name}</label>' for key, name, _ in views
    )
    bodies = "".join(
        f'<div class="view view--{key}">{body}</div>' for key, _, body in views
    )
    return (
        '<section class="board" aria-labelledby="board-title">'
        '<div class="board-head"><h2 id="board-title">Board</h2>'
        f'<ul class="legend">{legend}</ul></div>{go}'
        f'<div class="views">{picks}<div class="view-switch" aria-label="Group the board by">'
        f"{switch}</div>{bodies}</div></section>"
    )


def _grids(safe: _Sanitizer, groups: Sequence[_Group], clock: _Clock) -> str:
    """The tiles of ``groups``, one grid per size, in :data:`_TILE_ORDER`."""

    def order_of(g: _Group) -> str:
        return "unknown" if g.ident == "quiet" else g.kind

    grids = []
    for kind in _TILE_ORDER:
        members = [g for g in groups if g.kind and g.rows and order_of(g) == kind]
        if not members:
            continue
        tiles = "".join(_tile(safe, row, clock, g) for g in members for row in g.rows)
        label = " and ".join(g.word for g in members)
        size = "chip" if kind == "unknown" else kind
        grids.append(
            f'<ol class="tiles tiles--{size}" aria-label="{safe.text(label)}">{tiles}</ol>'
        )
    return "".join(grids)


#: Where the *Started by* view puts the sessions no other started and that started none.
_ON_THEIR_OWN = Place("", "On their own", "")


def _grouped_views(
    drawn: Sequence[Mapping[str, Any]],
    *,
    rows: Sequence[Mapping[str, Any]],
    lineage: Mapping[str, Any] | None,
    themes,
) -> list[tuple[str, str, Callable[[Mapping[str, Any]], Place]]]:
    """The board's views under heads: what ``crowsnest groups`` says of all the ``rows``,
    by project, by theme and, when two that are ``drawn`` belong together, by the session
    that started them."""
    placers = {
        by: placer(by, rows, lineage=lineage, themes=themes)
        for by in ("project", "theme", "session")
    }
    views = [
        ("project", "Project", placers["project"]),
        ("theme", "Theme", placers["theme"]),
    ]
    sizes = Counter(placers["session"](row).key for row in drawn)
    if max(sizes.values(), default=0) > 1:

        def starter(row: Mapping[str, Any]) -> Place:
            place = placers["session"](row)
            return place if sizes[place.key] > 1 else _ON_THEIR_OWN

        views.append(("starter", "Started by", starter))
    return views


def _headed(
    safe: _Sanitizer,
    groups: Sequence[_Group],
    clock: _Clock,
    place: Callable[[Mapping[str, Any]], Place],
) -> str:
    """The tiles under one head per group, the heads with the most needing the person
    first, then the freshest ask, then by name; the sessions of no group last."""
    heads: dict[str, list[tuple[Place, Mapping[str, Any]]]] = {}
    for g in groups:
        for row in g.rows:
            head = place(row)
            heads.setdefault(head.key, []).append((head, row))

    def sort_key(item):
        key, members = item
        needing = [r for _, r in members if _group_of(r) == "needs_you"]
        fresh = max(((_when(r, clock) or (0.0,))[0] for r in needing), default=0.0)
        return (not key, -len(needing), -fresh, members[0][0].name.casefold())

    names = Counter(members[0][0].name for members in heads.values())
    out = []
    for _, members in sorted(heads.items(), key=sort_key):
        rows = {id(r) for _, r in members}
        sub = [replace(g, rows=[r for r in g.rows if id(r) in rows]) for g in groups]
        tally = " \u00b7 ".join(
            f'<span class="tone-{g.tone}"><b>{len(g.rows)}</b> {safe.text(g.word)}</span>'
            for g in sub
            if g.kind and g.rows
        )
        tags = {h.tag for h, _ in members if h.tag}
        titles = sorted({h.why for h, _ in members if h.why})
        # One kind of head says its kind; a theme some rows were named into and others
        # inferred into says "inferred", with each rule in the title.
        word = next(iter(tags)) if len(tags) == 1 else "inferred"
        tag = (
            f'<span class="view-tag" title="{safe.text("; ".join(titles))}">'
            f"{safe.text(word)}</span>"
            if tags
            else ""
        )
        head = members[0][0]
        name = head.full if names[head.name] > 1 and head.full else head.name
        out.append(
            f'<div class="view-group"><p class="view-head"><b>{safe.text(name)}</b>'
            f' <span class="view-tally">{tally}</span>{tag}</p>'
            f"{_grids(safe, sub, clock)}</div>"
        )
    return "".join(out)


#: A tile's jump lands in its row even when the row's register is folded: the script opens
#: every ``<details>`` around the target. Without script a jump lands only in a register
#: that starts open, which Needs you does, and that is where the tiles that matter point.
BOARD_SCRIPT = """
(() => {
  function land() {
    const id = decodeURIComponent(location.hash.slice(1));
    const el = id && document.getElementById(id);
    if (!el) return;
    for (let d = el.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) d.open = true;
    el.scrollIntoView();
  }
  addEventListener("hashchange", land);
  land();
})();
"""


#: *Go through them* (the action-first pass, B4): the Needs-you register one card at a
#: time. Script-only: without it the button is the plain link to the register, whose rows
#: are the same cards. A card's own buttons act as on the row, and a mark that takes the
#: card out of the way (Seen, Later, Done) moves to the next; keys ``s l d o``, the
#: arrows, and ``Esc`` to leave. It reads the page and presses the row's own buttons,
#: so it writes nothing the row's buttons would not.
DECK_SCRIPT = r"""
(() => {
 // One deck per `.go-through` link: Needs you's, and Your questions' "Read them", which
 // walks only the unread rows (`data-deck-unread`, #129).
 function deck(go) {
  const register = document.getElementById(go.getAttribute("href").slice(1));
  if (!register || register.tagName !== "DETAILS") return;
  const reading = go.hasAttribute("data-deck-unread");
  const noun = reading ? "unread" : "need you";
  const READ = ["seen", "later", "done"];
  const unread = (li) => !li.hidden && !li.classList.contains("qrow--pending")
    && !li.hasAttribute("data-by-reply") && !li.hasAttribute("data-uncounted")
    && !READ.includes(li.dataset.live || li.dataset.shown);
  const MOVES_ON = ["seen", "later", "done"];
  const MAX_DOTS = 40;
  let cards = [], at = 0, on = false;
  const make = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text) el.textContent = text;
    return el;
  };
  const press = (label, fn) => {
    const b = make("button", "", label);
    b.type = "button";
    b.addEventListener("click", fn);
    return b;
  };
  const bar = make("div", "deck-bar");
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", "Go through them");
  const count = make("span", "deck-count");
  count.setAttribute("aria-live", "polite");
  const dots = make("span", "deck-dots");
  const keys = make("span", "deck-keys", "s seen · l later · d done · o open · ← → · Esc");
  const nav = make("span", "deck-nav");
  nav.append(press("prev", () => step(-1)), press("next", () => step(1)), press("leave", leave));
  bar.append(count, nav, dots, keys);
  const end = make("div", "deck-end");
  const sum = make("p", "deck-sum");
  end.append(sum, press(reading ? "Done reading" : "Back to the board", leave));
  const seen = (li) => (li.dataset.live || li.dataset.shown) === "seen";

  function draw() {
    const done = at >= cards.length;
    cards.forEach((li, i) => li.classList.toggle("current", i === at));
    end.hidden = !done;
    count.textContent = done ? "All " + cards.length + (reading ? " read" : " looked at") : (at + 1) + " of " + cards.length + " " + noun;
    dots.textContent = "";
    // A dot per card helps up to a screenful; past that the count says it better.
    if (cards.length <= MAX_DOTS) {
      cards.forEach((li, i) => dots.append(make("span", "deck-dot" + (seen(li) ? " is-seen" : "") + (i === at ? " is-here" : ""))));
    }
    if (done) {
      const off = cards.filter((li) => li.dataset.live === "later").length;
      const gone = cards.filter((li) => li.dataset.live === "done").length;
      const open = cards.filter((li) => li.classList.contains("qrow--unanswered")).length;
      sum.textContent = reading
        ? "All " + cards.length + " read · " + open + " still unanswered"
        : "All " + cards.length + " looked at · " + (cards.length - off - gone) + " still wait for an answer · " + off + " put off";
    }
    bar.scrollIntoView({ block: "start" });
  }
  function step(by) {
    if (!on) return;
    at = Math.max(0, Math.min(cards.length, at + by));
    draw();
  }
  function enter(event) {
    event.preventDefault();
    cards = reading
      ? [...register.querySelectorAll("li.qrow")].filter(unread)
      : [...register.querySelectorAll("li.row[id^='session-']")].filter((li) => !li.hidden);
    if (!cards.length) return;
    // A card in a closed fold (*more*) could not be shown.
    cards.forEach((li) => { const fold = li.closest("details.more"); if (fold) fold.open = true; });
    at = 0;
    on = true;
    register.open = true;
    register.classList.add("deck");
    register.querySelector(":scope > summary").after(bar, end);
    draw();
  }
  function leave() {
    if (!on) return;
    on = false;
    register.classList.remove("deck");
    cards.forEach((li) => li.classList.remove("current"));
    bar.remove();
    end.remove();
    const tile = reading ? null : [...document.querySelectorAll(".tiles li.tile:not(.is-seen):not(.tile--seen):not([hidden]) a")].find((a) => a.offsetParent);
    (tile || go).scrollIntoView({ block: "center" });
  }
  function click(selector) {
    const card = cards[at];
    const target = card && card.querySelector(selector);
    if (target && !target.hidden) target.click();
  }
  go.addEventListener("click", enter);
  // A mark that takes the current card out of the way moves on, however it was made.
  new MutationObserver((changes) => {
    if (!on) return;
    for (const change of changes) {
      if (change.target === cards[at] && MOVES_ON.includes(change.target.dataset.live)) {
        step(1);
        return;
      }
    }
  }).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["data-live"] });
  document.addEventListener("keydown", (event) => {
    if (!on || event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.target.closest("input, textarea, select, [contenteditable]")) return;
    const act = {
      s: () => click("button[data-attend=seen]"),
      l: () => click("button[data-attend=later]"),
      d: () => click("button[data-attend=done]"),
      o: () => click(".where [data-way], .where a"),
      ArrowRight: () => step(1),
      ArrowLeft: () => step(-1),
      Escape: leave,
    }[event.key];
    if (!act) return;
    event.preventDefault();
    act();
  });
 }
 document.querySelectorAll("a.go-through").forEach(deck);
})();
"""


def _console(settings: AttentionSettings) -> str:
    """Refresh, the status line, when crowsnest last looked, the log of intents that belong
    to no row, and -- on a page with the attention arm -- its Later sheet and undo toast.

    The heartbeat line reads the page's ``console/heartbeat`` document and carries the tick
    it is judged against, so the script holds no interval of its own.
    """
    if not _interactive.get():
        return ""
    store = _console_store.get()
    tick = store.tick_seconds if store else CONSOLE_TICK_SECONDS
    where = (
        f' data-console-url="{_html.escape(store.url, quote=True)}"'
        f' data-poll-seconds="{store.poll_seconds}"'
        if store
        else ""
    )
    return (
        # First in the masthead: a held message is the one thing here that waits on a
        # tap, and on a phone anything under the console's log is screens away.
        '<section class="approvals" id="approvals" data-approvals hidden>'
        '<p class="approvals-head">Approvals</p>'
        '<p class="approvals-empty" hidden></p><ul></ul></section>'
        f'<div class="console"{where}>'
        '<button type="button" data-kind="refresh" data-console hidden>Refresh</button>'
        '<span id="console-status">console: connecting to this page\'s store…</span>'
        '<span id="console-heartbeat" data-console hidden'
        f' data-tick-seconds="{tick}"></span>'
        '<span id="live-status" data-console hidden'
        f' data-tick-seconds="{tick}"'
        f' data-repaint-seconds="{LIVE_REPAINT_SECONDS}"></span>'
        "</div>"
        '<ul class="answers" id="console-log" data-console hidden></ul>'
        + _attention_arm(settings)
    )


def _attention_arm(settings: AttentionSettings) -> str:
    """The Later sheet and the undo toast, one of each per page; the script moves the sheet
    to the row being put off. Empty unless the page has the attention arm.

    The hours and the snooze limit are the ``[attention]`` table's, rendered as data
    attributes, so the script holds none of its own (triage-ux 2.5). *This evening* also
    carries the label it takes from the evening hour on, when it means tomorrow morning.
    *Drop it* comes first and hidden: the script shows it once the item has been put off
    ``max_snoozes`` times. Everything starts hidden.
    """
    if not _view.get().arm:
        return ""
    labels = dict(LATER_PRESETS)
    evening = (
        f' data-label="{labels[_attention.EVENING]}"'
        f' data-after-evening="{labels[_attention.TOMORROW]}"'
    )
    presets = "".join(
        f'<button type="button" data-preset="{key}"'
        f"{evening if key == _attention.EVENING else ''}>{label}</button>"
        for key, label in LATER_PRESETS
    )
    return (
        '<div id="attention-arm">'
        '<div class="later-sheet" id="later-sheet" hidden'
        f' data-evening-hour="{settings.evening_hour}"'
        f' data-morning-hour="{settings.morning_hour}"'
        f' data-max-snoozes="{settings.max_snoozes}">'
        "<p>Put it off until</p>"
        f'<button type="button" data-preset="{DROP}" hidden>Drop it</button>'
        f"{presets}"
        '<label><input type="checkbox" data-on-change checked> or when it changes</label>'
        '<input type="text" data-plan aria-label="next step"'
        ' placeholder="next step, if you like: after the deploy, answer the rebase question">'
        f'<button type="button" data-preset="{CANCEL}">Cancel</button>'
        "</div>"
        '<div class="toast" id="attention-toast" role="status" aria-live="polite" hidden'
        f' data-seconds="{TOAST_SECONDS}"><span></span><button type="button">Undo</button>'
        "</div>"
        "</div>"
    )


def _footer(safe: _Sanitizer, stamp: str, *, handled: int = 0) -> str:
    withheld = ""
    if safe.withheld:
        kinds = ", ".join(sorted(set(safe.withheld)))
        withheld = (
            f'<p class="withheld">{len(safe.withheld)} field(s) were withheld from this '
            f"page because they matched a credential pattern ({safe.text(kinds)}). The "
            "matched text is not printed anywhere, including here.</p>"
        )
    left_out = (
        f"<p>{handled} handled and unchanged since, so left out of the registers above; "
        "<code>crowsnest report --plain</code> shows every session.</p>"
        if handled
        else ""
    )
    return (
        '<footer class="colophon">'
        f"<p>Rendered by <code>crowsnest report</code> at {safe.text(stamp)}. Re-run it "
        "to get a newer one; there is no other way for this page to change.</p>"
        "<p>crowsnest never sends, spawns, kills or writes into another session. Nothing "
        "here did either -- it read, and it reported.</p>"
        f"{left_out}"
        f"{withheld}"
        "</footer>"
    )


# --------------------------------------------------------------------------------
# Attention: what the person decided about each row (crowsnest.attention, #55).
# --------------------------------------------------------------------------------


def _group_of(row: Mapping[str, Any]) -> str:
    return str((row.get("verdict") or {}).get("group") or "")


def _attention_view(
    sessions: Sequence[Mapping[str, Any]],
    *,
    now: float,
    store: MutableMapping[str, dict] | None,
    plain: bool,
    row_context: RowContext,
    with_ids: bool,
    also: Sequence[Mapping[str, Any]] = (),
) -> _View:
    """Every row's item, revision and presentation, for one render.

    The store is applied only to a roster with triage verdicts, and only when it holds at
    least one readable record. The verbs pin the revision of the *triaged* row, so on a
    page without verdicts every seen row would read as changed; and a person who has never
    marked a row gets the page as it was, bytes included, rather than one announcing every
    session as new. ``plain`` never reads the store. Ids and revisions are still computed
    for an interactive page, whose script needs them before the first mark.

    **One row never takes the page down.** A row with no identity, or with text a
    revision cannot hash (a lone surrogate), gets no entry and renders as before; a record
    that cannot be read, or that :func:`crowsnest.attention.present` cannot place, counts
    as no record, so its row is shown rather than hidden.
    """
    triaged = any(_group_of(row) for row in sessions)
    # `also` are items that are not sessions (the person's questions, #129). They take
    # their marks from the same store, but their revisions never depend on triage, so the
    # store applies to them on any page, and they never decide whether it applies to a
    # session.
    if not plain and (triaged or also) and store is None:
        store = _attention.dflt_store()
    holds = not plain and bool(triaged or also) and _attention.holds_a_record(store)
    on = holds and triaged
    also_on = holds and bool(also)
    # The console's attention arm needs ids and triaged revisions, not this machine's store:
    # it reads and writes the page's own `db`. So `plain`, which leaves the store out, leaves
    # the arm in, and an interactive page from an empty store is still its plain copy.
    arm = with_ids and (triaged or bool(also))
    if not (on or also_on or with_ids):
        return _View()
    moment = datetime.fromtimestamp(now, tz=timezone.utc)
    rows: dict[int, _Attended] = {}
    for applies, group in ((on, sessions), (also_on, also)):
        for row in group:
            try:
                item = row_context.item(row)
                rev = row_context.rev(row)
            except ValueError:  # UnicodeEncodeError included
                continue
            # What the row is now, as `seen_as` would record it: the static page's "was:"
            # line compares it with the record, and the console writes it with every mark
            # (#73).
            now_as = _attention.seen_as_of(row)
            if not applies:
                rows[id(row)] = _Attended(item, rev, now_as=now_as)
                continue
            record = _record_or_none(item, store)
            try:
                shown = _attention.present(rev, record, now=moment)
            except (ValueError, OverflowError):
                record, shown = None, _attention.NEW
            rows[id(row)] = _Attended(item, rev, shown, record, now_as)
    return _View(on=on or also_on, rows=rows, arm=arm)


def _record_or_none(item: str, store: Mapping[str, dict]) -> _attention.Record | None:
    """The row's record; an unreadable one counts as none, so its row is shown, not hidden.

    The failure goes the way a person can see: a broken "done" brings a row back, where
    a broken page would hide every row.
    """
    try:
        return _attention.read_record(item, store=store)
    except ValueError:
        return None


def _in_order(rows: Sequence[Mapping[str, Any]], clock: _Clock) -> list:
    """``rows`` with a session that is waiting right now (the registry's live signal)
    before one that only wrote that it needs someone, and then the most recently said
    first (#109). Seen does not move a row: it dims in place (the action-first pass, B3;
    before, seen rows sank below the rest, triage-ux 2.10).

    The time is the one the row prints (:func:`_when`: the row's own words, a bare date
    counted from its midnight, a future or unparsable time unknown), so the order and the
    rail's figure never disagree. Unknown sorts last. The sort is stable, so equal rows
    keep the roster's order.
    """

    def key(row: Mapping[str, Any]) -> tuple:
        when = _when(row, clock)
        return (
            row.get("status") != "waiting",
            when is None,
            -when[0] if when else 0.0,
        )

    return sorted(rows, key=key)


def _landed(row: Mapping[str, Any]) -> bool:
    """A changed row that finished rather than asked: safe to close now, or gone idle."""
    group = _group_of(row)
    return group != "needs_you" and (
        group == "safe_to_close" or row.get("status") == "idle"
    )


#: What "since you last looked" counts, in the order it says them.
_LANDED = "landed"
_SINCE = (_attention.NEW, _attention.CHANGED, _attention.WOKE, _LANDED)


def _since_line(rows: Sequence[Mapping[str, Any]], view: _View) -> str:
    """New, changed, woke and landed among the rows shown. Derived from the rows' states,
    so it needs no record of when the person last looked -- and no line on a plain page.

    A changed row that landed is counted as landed, not also as changed.
    """
    if not view.on:
        return ""
    tally = dict.fromkeys(_SINCE, 0)
    for row in rows:
        shown = view.shown(row)
        if shown == _attention.CHANGED and _landed(row):
            tally[_LANDED] += 1
        elif shown in _UNREAD:
            tally[shown] += 1
    said = ", ".join(f"{n} {what}" for what, n in tally.items())
    return f'<p class="since">Since you last looked: {said}</p>'


def _wip(waiting: int, put_off: int) -> str:
    """How many sessions wait on the person: a limit on dispatching more, not a score.

    >>> _wip(3, 1)
    '<p class="wip">3 sessions are waiting on you, 1 of them put off</p>'
    >>> _wip(0, 0)
    ''
    """
    if not waiting:
        return ""
    who = "1 session is" if waiting == 1 else f"{waiting} sessions are"
    if not put_off:
        tail = ""
    elif put_off == waiting:
        tail = ", put off" if waiting == 1 else ", all put off"
    else:
        tail = f", {put_off} of them put off"
    return f'<p class="wip">{who} waiting on you{tail}</p>'


def _later_line(
    safe: _Sanitizer, row: Mapping[str, Any], view: _View, clock: _Clock
) -> str:
    attended = view.of(row)
    later = attended.record.later  # `present` shows `later` only for a record with one
    ident = _slug(str(row.get("label") or row.get("session_id") or ""))
    sep = ' <span class="sep">·</span> '
    if later.until:
        wake = _attention.instant(later.until).timestamp()
        figure, unit = _since(wake - clock.now)
        age = f"in {figure}{unit}"
        when = f"until {_wake_time(wake, clock)}"
        if later.on_change:
            when += " or it changes"
    else:
        age, when = "", "until it changes"
    parts = [safe.text(row.get("label")), when]
    if later.plan:
        parts.append(safe.text(later.plan))
    parts.append("put off once" if later.count == 1 else f"put off {later.count} times")
    label, rest = parts[0], sep + sep.join(parts[1:])
    if _interactive.get():
        # When it comes back, as rendered: the console hides it when it redraws the row
        # from a newer record, rather than show two wake times (#56).
        rest = f"<span data-drawn>{rest}</span>"
    return (
        f'<li class="thin" id="session-{ident}"{_item_attrs(safe, attended)}>'
        f'<span class="thin-age">{age}</span>'
        f'<p class="thin-ask">{label}{_live_chip(row)}{rest}{_thin_marks(safe, attended)}</p>'
        "</li>"
    )


#: What the Later register's head says it is for, in the static register and, through
#: :func:`_later_head_template`, in the one the console makes.
LATER_RULE = "Put off by you. Each line says when it comes back."


def _later_register(
    safe: _Sanitizer, rows: Sequence[Mapping[str, Any]], view: _View, clock: _Clock
) -> str:
    """The rows the person put off, closed by default, one line each; nothing when none."""
    if not rows:
        return ""
    items = "".join(_later_line(safe, row, view, clock) for row in rows)
    return _register(
        ident="later",
        name="Later",
        figure=str(len(rows)),
        tone="later",
        rule=LATER_RULE,
        body=f'<ul class="thins">{items}</ul>',
        folds=True,
    )


def _later_head_template() -> str:
    """The Later register with no figure and no rows, inert in an interactive page's
    ``<template id="later-head">`` (#94).

    ``CONSOLE_SCRIPT``'s ``laterBlock()`` clones it when the first row is put off on a
    page that had no Later register, so a change to the head in
    ``openloops.dashboard.register`` reaches the console's copy with the other registers'.
    Only an interactive page carries it: a static page has no script to read it. Its tone
    is the neutral ``live`` (the static page's ``register--later`` appears only once the
    store holds a record, and the arm draws with classes of its own); the script swaps it
    for ``later-live``.
    """
    head = _register(
        ident="later",
        name="Later",
        figure="",
        tone="live",
        rule=LATER_RULE,
        body="",
        folds=True,
    )
    return f'<template id="later-head">{head}</template>'


#: The review band's headings by kind. Each states the ``[attention]`` threshold that put
#: its rows there, so the page never holds a number the config file does not.
_REVIEW_HEADINGS = {
    _attention.SNOOZED: "Put off {snoozes} or more",
    _attention.STALE: "Seen, still waiting on you, untouched for over {stale}",
    _attention.STUCK: "Working, in one status for over {stuck}",
    _attention.UNMOVED: "Handled over {stuck} ago, and the session has not moved",
    _attention.UNCLASSIFIED: "Has not said where it stands",
}


def _times(count: int) -> str:
    """``once``, ``2 times``: how the Later block says how often something was put off.

    >>> _times(1), _times(3)
    ('once', '3 times')
    """
    return "once" if count == 1 else f"{count} times"


def _review_entries(
    sessions: Sequence[Mapping[str, Any]],
    view: _View,
    clock: _Clock,
    settings: AttentionSettings,
) -> list[dict]:
    """:func:`crowsnest.attention.review_entries` over this render's rows, in page order.

    From the item, revision and record this render already has: the band names and hashes
    nothing itself, so it cannot disagree with the rows above it about a revision (#78).
    Each entry's ``attended`` is the row's view.
    """
    named = [
        (row, attended.item, attended.rev, attended.record)
        for row, attended in ((row, view.of(row)) for row in sessions)
        if attended is not None
    ]
    moment = datetime.fromtimestamp(clock.now, tz=timezone.utc)
    return [
        {**entry, "attended": view.of(entry["row"])}
        for entry in _attention.review_entries(named, now=moment, config=settings)
    ]


def _review_controls(safe: _Sanitizer, row: Mapping[str, Any], kind: str) -> str:
    """A review line's resolutions, hidden like a row's console; empty in static mode.

    *Open* and *Answer* are links to the row. Ask and Tell are the console's own buttons
    in a console of the line's own, so the script queues them, and hides them on a row
    from another account, exactly as on the row. The rest wait, hidden, for the page's
    ``attention`` documents, as the row's Seen, Later and Done do.
    """
    if not _interactive.get():
        return ""
    ident = _slug(str(row.get("label") or row.get("session_id") or ""))
    actions = REVIEW_ACTIONS[kind]
    parts = []
    for action, label in actions:
        if action == OPEN:
            parts.append(
                f'<a class="review-open" href="#session-{ident}">{safe.text(label)}</a>'
            )
        elif action in _INTENT_ACTIONS:
            parts.append(
                f'<button type="button" data-kind="{action}">{safe.text(label)}</button>'
            )
        else:
            parts.append(
                f'<button type="button" data-review="{action}" hidden>{safe.text(label)}</button>'
            )
    if any(action in _TEXT_INTENTS for action, _ in actions):
        parts.append(
            '<textarea hidden rows="2"></textarea>'
            '<button type="button" data-kind="send" hidden>Send</button>'
        )
    reachable = "0" if row.get("home") else "1"
    return (
        f'<div class="acts" data-console hidden data-session="{safe.text(row.get("label"))}"'
        f' data-home="{safe.text(row.get("home") or "")}" data-reachable="{reachable}">'
        + "".join(parts)
        + '<p class="unreachable" hidden>on another account — open it there</p>'
        '<ul class="answers"></ul>'
        "</div>"
    )


def _review_line(
    safe: _Sanitizer,
    row: Mapping[str, Any],
    attended: _Attended,
    kind: Mapping[str, Any],
    clock: _Clock,
) -> str:
    """One thin line: how long it has sat, the session, and what put it here.

    Not a row: it carries no ``session-`` id, because the row it names is above it (or,
    handled and hidden, nowhere), and every session appears on the page exactly once. On
    an interactive page it carries the item and its revision as ``data-review-rev``, which
    the script's rows do not match.
    """
    name, count = kind["kind"], kind["count"]
    if kind["since"]:
        figure, unit = _since(clock.now - _attention.instant(kind["since"]).timestamp())
    else:
        figure, unit = _status_age(row, clock.now)
    span = f"{figure}{unit}"
    status = safe.text(shown_status(row.get("status") or "") or "?")
    what = {
        _attention.SNOOZED: f"put off {_times(count)}",
        _attention.STALE: f"seen {span} ago, untouched since",
        _attention.STUCK: f"{status} for {span}",
        _attention.UNMOVED: f"marked handled {span} ago; the session has not moved",
        _attention.UNCLASSIFIED: f"{status} for {span}",
    }[name]
    age = f"{count}×" if name == _attention.SNOOZED else span
    sep = ' <span class="sep">·</span> '
    home = row.get("home")
    tail = f"{sep}{safe.text(home)}" if home else ""
    attrs = ""
    if _interactive.get():
        attrs = (
            f' data-item="{_html.escape(attended.item, quote=True)}"'
            f' data-review-rev="{_html.escape(attended.rev, quote=True)}"'
        )
        if attended.now_as is not None:
            attrs += (
                f' data-group="{safe.text(attended.now_as.group)}"'
                f' data-why="{safe.text(attended.now_as.why)}"'
            )
    return (
        f'<li class="thin review-line"{attrs}>'
        f'<span class="thin-age">{age}</span>'
        f'<p class="thin-ask">{safe.text(row.get("label"))}{sep}{what}{tail}</p>'
        f"{_review_controls(safe, row, name)}"
        "</li>"
    )


def _review_register(
    safe: _Sanitizer,
    sessions: Sequence[Mapping[str, Any]],
    view: _View,
    clock: _Clock,
    settings: AttentionSettings,
) -> str:
    """The review band (triage-ux 2.7, #59): closed, at the foot, one thin line per row.

    Grouped by kind in :data:`crowsnest.attention.REVIEW_KINDS` order, under headings that
    state the ``[attention]`` thresholds. Nothing when no row qualifies, and nothing on a
    page that does not apply the store -- an empty store, ``plain``, no verdicts -- so those
    pages keep their bytes. It re-alerts nobody: the title's count is computed from the
    registers above and never reads the band.
    """
    if not view.on:
        return ""
    entries = _review_entries(sessions, view, clock, settings)
    if not entries:
        return ""
    numbers = {
        "snoozes": _times(settings.max_snoozes),
        "stale": _exactly(settings.stale_after.total_seconds()),
        "stuck": _exactly(settings.stuck_after.total_seconds()),
    }
    groups = []
    for name in _attention.REVIEW_KINDS:
        lines = "".join(
            _review_line(safe, entry["row"], entry["attended"], entry, clock)
            for entry in entries
            if entry["kind"] == name
        )
        if lines:
            heading = _REVIEW_HEADINGS[name].format(**numbers)
            groups.append(
                f'<p class="subhead">{heading}</p><ul class="thins">{lines}</ul>'
            )
    return _register(
        ident="review",
        name="Review",
        figure=str(len(entries)),
        tone="review",
        rule="What has sat too long, gathered so you only decide. Nothing here counts "
        "toward the title.",
        body="".join(groups),
        folds=True,
    )


# --------------------------------------------------------------------------------
# The document.
# --------------------------------------------------------------------------------


def _down_notice(safe: Any, lines: Sequence[str]) -> str:
    """The kept sessions that are not running, at the top of the page (#561). Styled
    inline, so a page with none carries no trace of it."""
    items = "".join(f"<li>{safe.text(line)}</li>" for line in lines)
    return (
        '<section class="kept-down" role="alert" style="border:2px solid '
        'var(--needs,currentColor);border-radius:6px;padding:.5rem .9rem;margin:.8rem 0">'
        '<strong>Not running</strong><ul style="margin:.3rem 0 0;padding-left:1.1rem">'
        f"{items}</ul></section>"
    )


def render_report(
    roster: Mapping[str, Any],
    *,
    made_at: str,
    title: str = DFLT_TITLE,
    fragment: bool = False,
    interactive: bool = False,
    tz: tzinfo | str | None = None,
    stale_after: timedelta | None = None,
    store: MutableMapping[str, dict] | None = None,
    plain: bool = False,
    row_context: RowContext | None = None,
    links: bool = True,
    attention_settings: AttentionSettings | None = None,
    open_helper: bool = False,
    console: ConsoleStore | str | None = None,
    ref_state=None,
    action_line=None,
    owed=None,
    owed_check: bool = False,
    blocked=None,
    themes=None,
    questions=None,
    only: str | None = None,
    down: Sequence[str] = (),
) -> str:
    """The roster :func:`crowsnest.tools.roster` returns as one self-contained HTML page.

    ``down`` is one line per kept session that is not running (:mod:`crowsnest.keep`,
    #561), drawn under the masthead; with none the page is what it was.

    ``only="questions"`` draws *Your questions* alone, on its own small page (#233): the
    masthead, the register and the footer, from the same ``questions`` rows, store and
    options as the whole page, so the two never disagree about what is unread.

    ``made_at`` is the moment the snapshot claims to be from and is printed in the
    largest type on the page; it is a required argument (not a hidden ``now()``) so that
    two calls with the same ``roster``, ``made_at`` and ``tz`` render the identical
    document.

    **Every item shows the time its words were said.** That is ``said_at``, taken from its
    source (:mod:`crowsnest.said`), never ``made_at``. It renders as a ``<time>`` element
    with the local ``HH:MM``, the date when it is not ``made_at``'s day, and how long ago.
    A row's own ``said_at`` and ``said_at_basis`` are used when it has them; otherwise the
    time is computed from the row. A row with no source time says *time unknown*.
    ``tz`` is the zone the times are shown in: a ``tzinfo``, an IANA name, or ``None`` for
    this machine's own. The masthead names it once. An item older than ``stale_after``
    says *stale* in words. The default is ``attention_settings``' ``stale_after``, else
    :data:`crowsnest.config.DFLT_STALE_AFTER`; :func:`crowsnest.tools.report` passes the
    configured value. The review band's stale group uses the same number, so a page has
    one stale threshold.

    ``interactive=True`` adds the console: per-row buttons and a Refresh, hidden until the
    page's ``db`` capability resolves in the claude.ai viewer, and one inline script. Ask,
    Tell and Start work here queue an intent document for the watching session to act on
    (see the ``crowsnest-report`` skill). On a page with triage verdicts the console also
    carries the attention arm (crowsnest#56): Seen, Later, Done and Note on each full row,
    Seen above on every register head below the first, a Later sheet whose hours and
    snooze limit come from ``attention_settings`` (the ``[attention]`` table; its defaults
    when ``None``), and an undo toast. Those write the person's record straight to the
    page's ``db`` and redraw the row at once, by :func:`crowsnest.attention.present`
    transcribed into the script (:data:`ATTENTION_SCRIPT`). It still loads nothing from
    anywhere; without ``db`` it renders exactly as the static page. The static page
    carries no script at all, unless ``open_helper=True``.

    ``console`` is where an interactive page's console keeps its documents: ``None``, the
    claude.ai viewer's ``db``; a :class:`ConsoleStore`, or just its ``url``, a same-origin
    JSON store its owner serves behind their own login (:data:`HTTP_STORE_SCRIPT`), which
    a courier with no LLM keeps (``crowsnest courier``). It changes nothing on a page that
    is not interactive, and ``None`` renders exactly the page from before it existed.

    ``ref_state`` is what each referenced issue or pull request is now, a callable ``(url)
    -> {"state", "title", "closed_at"} | None`` (:func:`crowsnest.refstate.state_of`):
    a row's references then list open ones first, each with its title, and closed ones
    last and muted. The page fetches nothing; ``None`` renders as before it existed.

    ``action_line`` is each Needs-you row's generated line, a callable ``(row) -> {"line",
    ...} | None`` (:func:`crowsnest.actions.line_for`): it leads the row, labelled
    *generated*, above the words it came from. ``None`` renders as before.
    ``owed`` is openloops' owed envelope (:mod:`crowsnest.owed`): the page then carries an
    *Owed* register after *Needs you*, one line per open manual-task issue, and a row's
    reference to an owed issue leads its list, tagged. ``None`` renders as before.
    ``blocked`` is openloops' blocked envelope (:mod:`crowsnest.blocked`): the page then
    carries a *Free to proceed* register after *Owed*, each issue ``ready``, ``waits`` or
    ``?``. Both registers say they cost network calls and when they were fetched; an
    unresolved row reads ``?``, and a failed listing reads *Unavailable*. ``None`` renders
    as before.

    ``open_helper=True`` adds one small script (:data:`OPEN_SCRIPT`) for a page someone
    opens in a browser: it routes each ``open`` by the account's browser the reader chose
    (kept in that browser's ``localStorage``), and a session without a link gets a button
    that copies its ``crowsnest open`` command and says what to do with it. An interactive
    page always carries it, inside its one script. The console's own code keeps nothing in
    the browser (its record is the page's ``db``); only the helper touches
    ``localStorage``, for the reader's own choices. Every link opens in a new tab either
    way.

    ``fragment=True`` returns the page the way a host that wraps it in its own document
    wants it -- the claude.ai artifact publisher does: the ``<title>``, then the
    ``<style>``, then the body's content, with no doctype, ``<html>``, ``<head>`` or
    ``<body>`` of its own. Same content, same bytes for the same inputs.

    A session counts as "just finished" when it has been ``idle`` for less than
    :data:`FINISHED_WINDOW` seconds, and "quiet" otherwise. Anything not ``waiting``,
    ``busy`` or ``idle`` also falls into Quiet, so an unrecognised status is shown rather
    than dropped.

    **What the person decided shows too** (:mod:`crowsnest.attention`). ``store`` is the
    attention store -- by default the one ``crowsnest seen|later|done|note`` write -- and
    each row's item id, revision and :func:`crowsnest.attention.present` at ``made_at``
    decide how it is drawn:

    - a ``seen`` row is dimmed in place and sorted below the unseen rows of its register;
    - a ``changed`` or ``woke`` row says so in words in the register that needs the
      person, and elsewhere with a dot, which the title's count leaves out;
    - a row put off leaves its register for a collapsed *Later* block after *Working*;
    - a row handled and unchanged since is left out, and the footer counts it;
    - a line under the masthead counts what is new, changed, woke and landed; *Needs you*
      opens with how many sessions wait on the person; the ``<title>`` counts the new,
      changed and woke rows of that register; a row with a note shows its first line, and
      a row back from *Later* its plan; a *Needs you* row carries its reach, ``phone`` or
      ``terminal``;
    - what has sat too long gathers in a collapsed *Review* block at the foot, one line per
      row, grouped by :func:`crowsnest.attention.review_of`'s kinds under the thresholds of
      ``attention_settings``; on an interactive page each line offers its one-tap
      resolutions (:data:`REVIEW_ACTIONS`). It counts toward nothing.

    **A store with no readable record changes nothing**: the page is byte for byte the
    page from before attention existed. Neither does ``plain=True``, which ignores the
    store -- a copy to share -- nor a roster without triage verdicts, whose rows carry
    revisions no verb pinned. ``row_context`` names and hashes each row
    (:meth:`crowsnest.rows.RowContext.item` and :meth:`~crowsnest.rows.RowContext.rev`;
    ``None`` is attention's defaults), and must be the one the rows were built with and
    the verbs were given. An interactive page carries ``data-item`` and ``data-rev`` for
    its script on every row that has an identity, whatever the store holds.

    ``links=False`` leaves each row's resolved references off the page: it renders as a
    row built without them would, the transcript's own locators included. Its revision
    is still taken from the whole row, because that is the row the verbs pin.

    ``themes`` is the person's ``[themes]`` table (``{theme: [value, ...]}`` or a
    :class:`crowsnest.themes.Themes`), which the board's Theme view groups by before it
    infers (:func:`crowsnest.themes.infer`); ``None`` infers from the rows alone.

    ``questions`` is the person's questions, one row each
    (:func:`crowsnest.questions.question_rows`), which adds the *Your questions*
    register; ``None`` leaves it out and the page is as it was.
    """
    settings = AttentionSettings() if attention_settings is None else attention_settings
    if stale_after is None:
        stale_after = settings.stale_after
    clock = _clock(made_at, tz=tz, stale_after=stale_after)
    # One stale threshold per page: the rows' "stale" and the review band's read the same.
    # The timedelta itself, never a float round trip, which overflows `timedelta.max`.
    settings = replace(settings, stale_after=stale_after)
    sessions = list(roster.get("sessions") or [])
    if isinstance(console, str):
        console = ConsoleStore(console)
    token = _interactive.set(interactive)
    console_token = _console_store.set(console if interactive else None)
    ref_token = _ref_state.set(ref_state)
    action_token = _action_line.set(action_line)
    owed_token = _owed.set(owed)
    owed_check_token = _owed_check.set(bool(owed_check) and interactive)
    blocked_token = _blocked.set(blocked)
    groupings_token = _groupings.set(
        partial(
            _grouped_views,
            rows=sessions,
            lineage=roster.get("lineage"),
            themes=themes,
        )
    )
    helper_token = _open_helper.set(open_helper or interactive)
    links_token = _links_shown.set(links)
    try:
        view = _attention_view(
            sessions,
            now=clock.now,
            store=store,
            plain=plain,
            row_context=RowContext() if row_context is None else row_context,
            with_ids=interactive,
            also=list(questions or ()),
        )
        view_token = _view.set(view)
        try:
            return _render(
                {**roster, "sessions": sessions},
                clock=clock,
                title=title,
                fragment=fragment,
                view=view,
                settings=settings,
                questions=questions,
                only=only,
                down=tuple(down or ()),
            )
        finally:
            _view.reset(view_token)
    finally:
        _interactive.reset(token)
        _console_store.reset(console_token)
        _ref_state.reset(ref_token)
        _action_line.reset(action_token)
        _owed.reset(owed_token)
        _owed_check.reset(owed_check_token)
        _blocked.reset(blocked_token)
        _groupings.reset(groupings_token)
        _open_helper.reset(helper_token)
        _links_shown.reset(links_token)


def _render(
    roster: Mapping[str, Any],
    *,
    clock: _Clock,
    title: str,
    fragment: bool,
    view: _View,
    settings: AttentionSettings,
    questions: Sequence[Mapping[str, Any]] | None = None,
    only: str | None = None,
    down: Sequence[str] = (),
) -> str:
    safe = _Sanitizer()
    sessions = list(roster.get("sessions") or [])
    stamp = _stamp(safe, clock)
    rendered_at = datetime.fromtimestamp(clock.now, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )
    if only == "questions":
        asked = list(questions or ())
        return _sheet(
            [
                _masthead(safe, stamp, title, zone=_zone_name(clock), settings=settings),
                _questions_register(safe, asked, clock, shown_n=QUESTIONS_PAGE_SHOWN),
                _footer(safe, rendered_at),
            ],
            safe=safe,
            title=title,
            unread=sum(1 for q in asked if _answers_unread(q)),
            fragment=fragment,
            view=view,
        )
    if only:
        raise ValueError(f"only must be 'questions' or None, not {only!r}")

    # A roster classified by `crowsnest.triage` organises the page by what each session
    # *needs*, which is the question a person actually has. Without verdicts the page
    # falls back to organising by status, which is what it always did -- so an older
    # caller, and `render_report` called on a bare roster, render exactly as before.
    # Read over every row, hidden ones included: putting off the last verdict-bearing
    # row must not turn the page into the status-organised one.
    triaged = any(_group_of(s) for s in sessions)

    # What the person put off or handled leaves the page before any register claims a
    # row, so "every session appears exactly once" still holds: in its register, in the
    # Later block, or -- handled and unchanged -- only in the footer's count.
    put_off = [s for s in sessions if view.shown(s) == _attention.LATER]
    handled = sum(1 for s in sessions if view.shown(s) == _attention.DONE)
    shown = [s for s in sessions if view.shown(s) not in _attention.HIDDEN]
    needs_you = [s for s in shown if _group_of(s) == "needs_you"]
    clear = [s for s in shown if _group_of(s) == "safe_to_close"]

    # **Every session appears exactly once.** A row is claimed by the first register that
    # takes it, and whatever no register claimed falls to Quiet at the end. Both halves
    # matter and both were got wrong first time: a session classified `needs_you` from its
    # ledger while its registry status is `idle` was rendered twice, with a duplicate
    # `id="session-..."` that breaks the page's own deep links; and a custom `verdicts=`
    # reader returning a group the page has no register for made its session vanish
    # silently, which is the worst thing a page about what needs you can do.
    claimed = {id(s) for s in (needs_you + clear if triaged else [])}

    def unclaimed(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        taken = [row for row in rows if id(row) not in claimed]
        claimed.update(id(row) for row in taken)
        return taken

    # Only a register that is actually rendered may claim a row. When the page is
    # triaged the "Waiting on you" register is replaced by "Needs you", so claiming for
    # it would strand any waiting session a custom `verdicts=` reader classified
    # otherwise -- which is how the seam made a session disappear.
    waiting = (
        [] if triaged else unclaimed([s for s in shown if s.get("status") == "waiting"])
    )
    busy = unclaimed([s for s in shown if s.get("status") == "busy"])
    idle = [s for s in shown if s.get("status") == "idle"]
    finished = unclaimed(
        [
            s
            for s in idle
            if clock.now - float(s.get("status_since") or 0) <= FINISHED_WINDOW
        ]
    )
    quiet = unclaimed(list(shown))  # everything no register above took

    # Seen dims in place (the action-first pass, B3): marking a row never moves it, so
    # only the live signal and the rows' own times decide the order (#109).
    needs_you, clear, waiting, busy, finished, quiet = (
        _in_order(rows, clock)
        for rows in (needs_you, clear, waiting, busy, finished, quiet)
    )
    waiting_on_you = len(needs_you) + sum(
        1 for s in put_off if _group_of(s) == "needs_you"
    )
    # "Nothing needs you" over a line saying two sessions wait on you would contradict it.
    nothing_needs_you = (
        "Nothing needs you now: what waits on you is put off, in Later below."
        if waiting_on_you and not needs_you
        else "Nothing needs you."
    )

    head = (
        _register_from_rows(
            safe,
            needs_you,
            clock,
            row_fn=_needs_you_row,
            ident="needs-you",
            name="Needs you",
            tone="needs",
            rule="Holding for a person: a question to answer, a decision to make, or "
            "something only you can do.",
            empty=nothing_needs_you,
            lead=(
                _wip(waiting_on_you, waiting_on_you - len(needs_you)) if view.on else ""
            ),
            start_open=True,
        )
        if triaged
        else _register_from_rows(
            safe,
            waiting,
            clock,
            row_fn=_waiting_row,
            ident="waiting",
            name="Waiting on you",
            tone="needs",
            rule="Holding for an answer, with the question it asked verbatim.",
            empty="Nothing is waiting on you.",
            start_open=True,
        )
    )

    owed = _owed.get()
    blocked = _blocked.get()
    # The opt-in registers sit right after the one that needs the person, on a triaged page
    # (*Needs you*) and an untriaged one (*Waiting on you*) alike, so the legend is in page
    # order either way (#148).
    opt_in = [
        *(
            [_Group("owed", "owed", "needs", count=_owed_count(owed))]
            if isinstance(owed, Mapping)
            else []
        ),
        *(
            [_Group("blocked", "ready", "free", count=_blocked_ready(blocked))]
            if isinstance(blocked, Mapping)
            else []
        ),
    ]
    groups = (
        [
            _Group("needs-you", "need you", "needs", needs_you, "card"),
            *opt_in,
            _Group("safe-to-close", "safe to close", "free", clear, "chip"),
        ]
        if triaged
        else [_Group("waiting", "waiting", "needs", waiting, "card"), *opt_in]
    ) + [
        _Group("finished", "just finished", "free", finished, "pair"),
        _Group("working", "working", "flight", busy, "pair"),
        _Group(
            "quiet",
            "quiet",
            "unsure" if any(_is_unknown(r) for r in quiet) else "done",
            quiet,
            "chip",
        ),
    ]
    if questions is not None:
        # After Needs you (or Waiting) and the opt-in registers, as the register itself
        # sits: the legend is in page order (#109).
        at = next(
            (
                i
                for i, g in enumerate(groups)
                if g.ident not in ("needs-you", "owed", "blocked", "waiting")
            ),
            len(groups),
        )
        groups.insert(
            at,
            _Group(
                "questions",
                "unread",
                "waits",
                count=sum(1 for q in questions if _answers_unread(q)),
            ),
        )
    parts = [
        _masthead(safe, stamp, title, zone=_zone_name(clock), settings=settings),
        *([_down_notice(safe, down)] if down else []),
        _board(safe, groups, clock),
        _since_line(shown, view),
        head,
    ]
    if isinstance(_owed.get(), Mapping):
        parts.append(_owed_register(safe, _owed.get(), sessions))
    if isinstance(_blocked.get(), Mapping):
        parts.append(_blocked_register(safe, _blocked.get()))
    if questions is not None:
        parts.append(_questions_register(safe, list(questions), clock))
    if triaged:
        parts.append(
            _register_from_rows(
                safe,
                clear,
                clock,
                row_fn=_safe_to_close_row,
                ident="safe-to-close",
                name="Safe to close",
                tone="free",
                rule="Said in its own words that nothing is outstanding. Anything that "
                "did not say so is below, not here.",
                empty="No session has said it is finished.",
                seen_above=True,
            )
        )
    parts += [
        _register_from_rows(
            safe,
            finished,
            clock,
            row_fn=_finished_row,
            ident="finished",
            name="Just finished",
            tone="free",
            rule="Idle within the last hour, with its last words.",
            empty="No session went idle in the last hour.",
            seen_above=True,
        ),
        _register_from_rows(
            safe,
            busy,
            clock,
            row_fn=_working_row,
            ident="working",
            name="Working",
            tone="flight",
            rule="Busy, with the tool call in flight.",
            empty="No session is running a tool right now.",
            seen_above=True,
        ),
        _later_register(safe, put_off, view, clock),
        _lineage_register(safe, roster.get("lineage")),
        _quiet_register(safe, quiet, clock),
        _review_register(safe, sessions, view, clock, settings),
        _footer(safe, rendered_at, handled=handled),
    ]
    # The badge (triage-ux 2.4): only what is unread in the register that needs the
    # person, never a total across the page.
    unread = sum(
        1 for s in (needs_you if triaged else waiting) if view.shown(s) in _UNREAD
    )
    return _sheet(
        parts, safe=safe, title=title, unread=unread, fragment=fragment, view=view
    )


def _sheet(
    parts: Sequence[str],
    *,
    safe: _Sanitizer,
    title: str,
    unread: int,
    fragment: bool,
    view: _View,
) -> str:
    """``parts`` as the page: its title (with the unread count), its one stylesheet, its
    body and the scripts the mode wants, in a document or, for a host, a fragment."""
    title_tag = f"<title>{safe.text(f'{title} ({unread})' if unread else title)}</title>"
    # One <style>, not two: the figure's rules belong with the page's rules, and the
    # interactive mode's own block is the only thing that earns a second tag.
    attention_css = ATTENTION_CSS if view.on else ""
    open_css = OPEN_CSS if _open_helper.get() else ""
    sheet = (
        f"{_CSS}{_TREE_CSS}{REGISTER_CSS}{WAY_IN_CSS}{WHEN_CSS}{OVERVIEW_CSS}"
        f"{attention_css}{open_css}"
    )
    style_tag = f"<style>{sheet}</style>"
    if _interactive.get():
        style_tag += f"<style>{CONSOLE_CSS}</style>"
    body = f'<main class="sheet">{"".join(parts)}</main>'
    if _interactive.get():
        body += _later_head_template()
        http = HTTP_STORE_SCRIPT if _console_store.get() else ""
        body += (
            f"<script>{ATTENTION_SCRIPT}{LIVE_SCRIPT}{http}{CONSOLE_SCRIPT}"
            f"{BOARD_SCRIPT}{DECK_SCRIPT}{OPEN_SCRIPT}</script>"
        )
    elif _open_helper.get():
        body += f"<script>{OPEN_SCRIPT}</script>"
    if fragment:
        return f"{title_tag}\n{style_tag}\n{body}\n"
    head = (
        f"{title_tag}"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"{style_tag}"
    )
    return (
        '<!doctype html>\n<html lang="en">\n'
        f'<head>\n<meta charset="utf-8">\n{head}\n</head>\n'
        f"<body>\n{body}\n</body>\n</html>\n"
    )
