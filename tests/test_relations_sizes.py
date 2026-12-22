"""Every control of the relations page can be hit with a thumb, on every screen of it.

The other page tests check the controls they are about. This one opens each place of the
page at phone width and measures whatever can be tapped there, so a control added later is
held to the same size without anybody thinking of it (DESIGN.md, sections 8 and 9): 44
pixels, text of 12 pixels or more, and 16 in a field, since a phone zooms the page into a
field with smaller text.
"""

from __future__ import annotations

import json
import uuid

import pytest
from browsers import expect

from crowsnest import relations as R
from crowsnest.relations_page import inbox_answers, render_relations_page

ORIGIN, STORE = "http://crowsnest.test", "/api/crowsnest"
TARGET, TEXT, FIELD = 44, 12, 16  # the least of each, in CSS pixels
AS_OF = "2026-01-01T12:00:00+00:00"

#: Each control on the screen, with the box a finger has to hit, and each small text. A
#: control inside a label is hit through the label. A link in a run of words is as tall as
#: the words (WCAG 2.5.8 leaves those out too); one that stands alone is a control. What
#: counts is what is left of the box where something it scrolls in cuts it off, and its
#: middle has to be its own, not under another control: as the screen is, and for what is
#: further down once it is scrolled to. What lies behind an open sheet (a dialog, or
#: anything fixed that fills the screen, or one of the map's own) is not to be tapped, and is left out.
MEASURE = """({target, text, field}) => {
  const open = [...document.querySelectorAll('dialog:modal')].pop();
  const cut = (box) => {
    let {left, top, right, bottom} = box.getBoundingClientRect();
    for (let el = box; el && getComputedStyle(el).position !== 'fixed';) {
      el = el.parentElement;
      if (!el || el === document.body || el === document.documentElement) break;
      const style = getComputedStyle(el), r = el.getBoundingClientRect();
      if (style.overflowX !== 'visible') [left, right] = [Math.max(left, r.left), Math.min(right, r.right)];
      if (style.overflowY !== 'visible') [top, bottom] = [Math.max(top, r.top), Math.min(bottom, r.bottom)];
    }
    return {width: Math.max(0, right - left), height: Math.max(0, bottom - top)};
  };
  const fills = (el) => {
    for (; el && el !== document.body; el = el.parentElement) {
      const r = el.getBoundingClientRect();
      if (el.matches('#sheet,#layers') || (getComputedStyle(el).position === 'fixed' && r.width >= innerWidth && r.height >= innerHeight)) return el;
    }
  };
  const over = (box) => {  // what a finger in the middle of it hits instead; '' for itself
    const r = box.getBoundingClientRect();
    const x = (Math.max(r.left, 0) + Math.min(r.right, innerWidth)) / 2;
    const y = (Math.max(r.top, 0) + Math.min(r.bottom, innerHeight)) / 2;
    const at = document.elementFromPoint(x, y);
    if (at && box.contains(at)) {
      reached += 1;
      for (const side of [Math.max(r.left, 0) + 3, Math.min(r.right, innerWidth) - 3]) {
        const lies = document.elementFromPoint(side, y);  // "More", half under "Cancel"
        if (lies && !box.contains(lies) && !lies.contains(box)) return what(lies);
      }
      return '';
    }
    const screen = fills(at);
    return screen && !screen.contains(box) ? '' : at ? what(at) : 'nothing';
  };
  const whole = (box) => {
    const r = box.getBoundingClientRect(), c = cut(box);
    return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight
      && c.width > r.width - 1 && c.height > r.height - 1;
  };
  const seen = (el) => el.checkVisibility({opacityProperty: true, visibilityProperty: true})
    && el.getClientRects().length && !el.closest('[inert],[aria-hidden="true"]');
  const name = (el) => (el.getAttribute('aria-label') || el.innerText || el.placeholder || '')
    .trim().split('\\n')[0].slice(0, 40);
  const what = (el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '')
    + [...el.classList].map((c) => '.' + c).join('') + ' "' + name(el) + '"';
  const inWords = (el) => el.tagName === 'A' && getComputedStyle(el).display === 'inline'
    && [...el.parentElement.childNodes].some((n) => n.nodeType === 3 && n.data.trim());
  const found = [], hit = new Set(), later = [];
  let count = 0, reached = 0;
  for (const el of document.querySelectorAll(
    'a[href],button,summary,input,select,textarea,[role="button"],[tabindex="0"]')) {
    if (!seen(el) || inWords(el) || el.disabled) continue;
    const box = el.closest('label') || el;
    if (hit.has(box)) continue;
    hit.add(box); count += 1;
    const {width, height} = box.getBoundingClientRect();
    if (Math.min(width, height) < target - 0.5)
      found.push(`${what(el)} is ${width.toFixed(1)} by ${height.toFixed(1)}`);
    if (!open || open.contains(el)) {
      if (!whole(box)) later.push([el, box]);
      else if (over(box)) found.push(`${what(el)} is under ${over(box)}`);
    }
    if (el.matches('select,textarea,input:not([type="checkbox"]):not([type="radio"])')) {
      const size = parseFloat(getComputedStyle(el).fontSize);
      if (size < field) found.push(`${what(el)} is a field with text of ${size}`);
    }
  }
  const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = texts.nextNode(); n; n = texts.nextNode()) {
    const el = n.parentElement;
    if (!n.data.trim() || !el.checkVisibility() || el.closest('script,style,svg')) continue;
    const size = parseFloat(getComputedStyle(el).fontSize);
    if (size < text) found.push(`${what(el)} has text of ${size}`);
  }
  const still = (box) => {  // what cuts it off and no finger scrolls, and where that stands
    const all = [];
    for (let el = box.parentElement; el && el !== document.body; el = el.parentElement) {
      const style = getComputedStyle(el);
      if (style.overflowX === 'hidden') all.push([el, 'scrollLeft', el.scrollLeft]);
      if (style.overflowY === 'hidden') all.push([el, 'scrollTop', el.scrollTop]);
    }
    return all;
  };
  for (const [el, box] of later) {
    const fixed = still(box);
    box.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
    const moved = fixed.find(([over, side, was]) => Math.abs(over[side] - was) > 1);
    if (moved) { found.push(`${what(el)} is cut off by ${what(moved[0])}`); continue; }
    const {width, height} = cut(box);
    if (Math.min(width, height) < target - 0.5)
      found.push(`${what(el)} shows ${width.toFixed(1)} by ${height.toFixed(1)}`);
    else if (over(box)) found.push(`${what(el)}, scrolled to, is under ${over(box)}`);
  }
  return {count, reached, found: [...new Set(found)]};
}"""


ITEM = [str(uuid.UUID(int=n)) for n in range(1, 13)]


def _rows():
    def verdict(i):
        if i < 6:
            why = ("decision", "action", "question")[i % 3]
            said = "2026-01-01T11:00:00+00:00"
            return {"group": "needs_you", "why": why, "reason": f"choose thing {i}", "said_at": said}  # fmt: skip
        group = ("working", "safe_to_close", "unclassified")[i % 3]
        return {"group": group, "reason": "done"}

    return [
        {
            "session_id": f"s{i}",
            "label": f"session-{i}",
            "status": "busy" if i == 6 else "idle",
            "cwd": f"/w/place{i % 3}",
            "project": f"place{i % 3}",
            "repo_url": f"https://github.com/acme/place{i % 3}",
            "session_url": f"https://claude.ai/code/session_{i}",
            "links": [
                {
                    "text": f"acme/place{i % 3}#{i}",
                    "url": f"https://github.com/acme/place{i % 3}/issues/{i}",
                    "kind": "issue",
                }
            ],
            "verdict": verdict(i),
        }
        for i in range(12)
    ]


def _answers():
    text = (
        "Because of **the cache**: see [the run](https://example.org/run).\n\n- first\n"
    )
    return inbox_answers(
        [
            {
                "question": f"Why is thing {i} slow?",
                "answer": text + "More words follow here. " * 30,
                "state": "answered",
                "label": f"session-{i}",
                "session_id": f"s{i}",
                "session_url": f"https://claude.ai/code/session_{i}",
                "answered_at": f"2026-01-01T10:{30 - i:02}:00+00:00",
                "unread": True,
                "item": ITEM[i],
                "rev": f"r{i}",
            }
            for i in range(6, 12)
        ],
        shown=4,
    )


def _held():
    """A message that waits for its owner's yes, as the courier writes it."""
    until = "2099-01-01T00:00:00Z"
    return {
        "kind": "tell",
        "session": "parser",
        "home": "laptop",
        "text": "Rebase the branch and tell me what broke.",
        "source": "voice",
        "at": "2026-01-01T11:14:00Z",
        "status": "queued",
        "delivery": "approval",
        "approval": {"state": "pending", "asked_at": AS_OF, "expires_at": until},
    }


def _store(route):
    """The console store's protocol, as far as reading: one held message, no records."""
    if "/docs/intents" not in route.request.url:
        return route.fulfill(status=404, body="")
    docs = {"docs": [{"id": "20260101T111400Z-aaaaaaaa", "data": _held()}]}
    return route.fulfill(
        status=200, content_type="application/json", body=json.dumps(docs)
    )


def _open(page, *asked):
    for selector in asked:
        where = page.locator(selector).first
        where.tap(force=where.get_attribute("aria-disabled") == "true")
        page.wait_for_timeout(350)


#: Each place: its address, what is tapped once there, and what is then on the screen.
PLACES = {
    "inbox": ("#lens=inbox", [], "#inbox .to-all"),
    "asks": ("#lens=inbox&box=asks", [], "#inbox .row"),
    "an answer, open": ("#lens=inbox&box=answers", [".ans > summary"], ".ans-links a"),
    "a card's menu": ("#lens=inbox&box=asks", [".zodal-row-more"], ".zodal-sheet-item"),
    "a label not sent": ("#lens=inbox&box=asks", [".zodal-row-more", '.zodal-sheet-item[data-label="archive"]'], ".unsent button"),
    "selecting": ("#lens=inbox&box=asks", ["text=Select"], "#pickbar button"),
    "one selected": ("#lens=inbox&box=asks", ["text=Select", ".pick-row"], "#pick-more"),
    "one archived selected": ("#lens=inbox&box=archive", ["text=Select", ".pick-row"], "#pick-more"),
    "nothing ticked": ("#lens=inbox&box=archive", ["text=Select", "#pickbar [aria-disabled=true]"], "#pickbar.asks"),
    "a label's list": ("#lens=inbox&box=archive", [], "#inbox .row"),
    "approvals": ("#lens=approvals", [], ".ap-acts .btn"),
    "map": ("#lens=map&view=places", [], "#explore"),
    "map, expanded": ("#lens=map&view=places", ["#explore"], "#explore-close"),
    "what is not drawn": ("#lens=map&view=places", [".restb"], "#sheet-close"),
    "layers": ("#lens=map&view=places", ["#layers-open"], "#layers-body .check"),
    "a session's details": ("#lens=map&view=places&sel=session:s1", [], "#sheet-body .btn"),
    "a folder's details": ("#lens=map&view=places&sel=folder:/w/place1", [], "#sheet-body .rel-row"),
    "board": ("#lens=board", [], "#board .card"),
    "a board's card, open": ("#lens=board", [".card > summary"], "#board .card[open]"),
    "the menu of pages": ("#lens=inbox", ["#nav-open"], "#nav a"),
    "search": ("#lens=inbox", ["#find-open"], "#find-list .find-row"),
}  # fmt: skip


@pytest.fixture(scope="module")
def phones(browser):
    """The page at each width asked for: ``open(width)`` gives a tab with touch on it."""
    asks = {f"session:s{i}": {"item": ITEM[i], "rev": f"r{i}"} for i in range(6)}
    asks["session:s5"].update(ids=["archive/done"], at=AS_OF)
    html = render_relations_page(
        R.relations(_rows(), as_of=AS_OF),
        entry="inbox",
        nav=[("Every session", "/all/"), ("Notes", "/notes/")],
        console=STORE,
        answers=_answers(),
        questions_href="/all/#questions",
        asks=asks,
        reference="crowsnest item",
    )
    contexts = []

    def open_(width):
        context = browser.new_context(
            viewport={"width": width, "height": 844},
            device_scale_factor=2,
            is_mobile=True,
            has_touch=True,
        )
        contexts.append(context)
        page = context.new_page()
        page.route(ORIGIN + "/api/**", _store)
        page.route(ORIGIN + "/", lambda r: r.fulfill(content_type="text/html", body=html))
        return page

    yield open_
    for context in contexts:
        context.close()


@pytest.mark.parametrize("width", [390, 320])
@pytest.mark.parametrize("place", PLACES)
def test_every_control_can_be_hit_and_every_text_read(phones, place, width):
    address, taps, shows = PLACES[place]
    page = phones(width)
    page.goto(ORIGIN + "/" + address)
    expect(page.locator("#lenses .pick").first).to_be_visible()
    page.wait_for_timeout(600)
    _open(page, *taps)
    expect(page.locator(shows).first).to_be_visible()
    got = page.evaluate(MEASURE, {"target": TARGET, "text": TEXT, "field": FIELD})
    assert got["count"] >= 3 and got["reached"] >= 2
    assert not got["found"], "\n".join(got["found"])
