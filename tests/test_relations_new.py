"""What is new since the owner last looked at the relations page (#220).

The page keeps, in the browser, which asks its last visit showed. These open the same page
again in one browser profile, with other asks and at a later time.
"""

from __future__ import annotations

import json
import uuid

import pytest
from browsers import expect

from crowsnest import relations as R
from crowsnest.relations_page import render_relations_page

ORIGIN = "http://crowsnest.test"
KEY = "crowsnest.looked.v1"
ITEM = [str(uuid.UUID(int=n)) for n in range(1, 9)]


def _page(asks, *, labels=None, as_of="2026-01-01T12:00:00+00:00"):
    """The page with one ask per ``{session number: revision}``, and a session at work."""
    rows = [
        {
            "session_id": f"s{i}",
            "label": f"session-{i}",
            "status": "idle",
            "cwd": "/w/place",
            "verdict": {
                "group": "needs_you" if i in asks else "working",
                "why": "decision",
                "reason": f"choose thing {i}, {asks.get(i, '')}",
                "said_at": "2026-01-01T09:00:00+00:00",
            },
        }
        for i in range(6)
    ]
    held = {
        i: {"ids": ["archive/done"], "at": "2026-01-01T10:00:00Z"} for i in labels or ()
    }
    return render_relations_page(
        R.relations(rows, as_of=as_of),
        entry="inbox",
        asks={
            f"session:s{i}": {"item": ITEM[i], "rev": rev, **held.get(i, {})}
            for i, rev in asks.items()
        },
    )


@pytest.fixture
def visit(browser):
    """``visit(asks, after=minutes)``: the page opened that long after the visit before."""
    context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
    errors, opened = [], []

    def open_(asks, *, after=0, stored=None, beside=False, behind=False, **kwargs):
        if not beside:
            for old in opened:
                old.close()
            opened.clear()
        page = context.new_page()
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        html = _page(asks, **kwargs)
        page.route(ORIGIN + "/", lambda r: r.fulfill(content_type="text/html", body=html))
        page.route(
            ORIGIN + "/blank", lambda r: r.fulfill(content_type="text/html", body="-")
        )
        if after or stored is not None:  # time passes by making what was kept older
            page.goto(ORIGIN + "/blank")
            page.evaluate(
                """([key, ms, stored]) => {
                  if (stored !== null) return localStorage.setItem(key, stored);
                  const v = JSON.parse(localStorage.getItem(key));
                  v.at -= ms; if (v.since) v.since -= ms;
                  localStorage.setItem(key, JSON.stringify(v));
                }""",
                [KEY, after * 60_000, stored],
            )
        opened.append(page)
        if behind:
            page.add_init_script(
                "Object.defineProperty(document, 'hidden', {get: () => true})"
            )
        page.goto(ORIGIN + "/#lens=inbox&box=asks")
        expect(page.locator("#asks")).to_be_visible()
        return page

    yield open_
    context.close()
    assert not errors


def _new(page):
    """The numbers of the sessions whose ask says New."""
    rows = page.locator("#asks .row:has(.row-new) .row-meta b").all_inner_texts()
    return sorted(int(text.rsplit("-", 1)[1]) for text in rows)


def _moved(page):
    return page.locator("#asks .moved").all_inner_texts()


def test_a_first_visit_calls_nothing_new(visit):
    page = visit({0: "a", 1: "a"})
    assert _new(page) == [] and _moved(page) == []


def test_a_later_visit_says_what_came_what_changed_and_what_went(visit):
    visit({0: "a", 1: "a", 2: "a"})
    page = visit({0: "a", 1: "b", 3: "a"}, after=120)
    assert _new(page) == [1, 3]
    assert "2 new, 1 cleared since" in _moved(page)[0]


def test_a_visit_where_nothing_moved_says_nothing(visit):
    visit({0: "a"})
    page = visit({0: "a"}, after=120)
    assert _new(page) == [] and _moved(page) == []


def test_a_reload_is_the_same_visit(visit):
    visit({0: "a"})
    visit({0: "a", 1: "a"}, after=120)
    assert _new(visit({0: "a", 1: "a"}, after=5)) == [1]
    page = visit({0: "a", 1: "a", 2: "a"}, after=5)  # and what came meanwhile is new too
    assert _new(page) == [1, 2]
    assert _new(visit({0: "a", 1: "a", 2: "a"}, after=120)) == []


def _come_back(page, *, after):
    """Leave the open page, and look at it again ``after`` minutes later."""
    page.evaluate(
        """ms => {
          let hidden = true;
          Object.defineProperty(document, 'hidden', {get: () => hidden, configurable: true});
          document.dispatchEvent(new Event('visibilitychange'));
          const now = Date.now;
          Date.now = () => now() + ms;
          hidden = false;
          document.dispatchEvent(new Event('visibilitychange'));
          Date.now = now;
          const v = JSON.parse(localStorage.getItem('crowsnest.looked.v1'));
          v.at -= ms; v.since -= ms;
          localStorage.setItem('crowsnest.looked.v1', JSON.stringify(v));
        }""",
        after * 60_000,
    )


@pytest.mark.parametrize("after, new", [(120, [2]), (5, [1, 2])])
def test_coming_back_to_a_page_left_open_is_a_visit_too(visit, after, new):
    """Else a tab that is only ever reloaded would call the same asks new for good."""
    visit({0: "a"})
    page = visit({0: "a", 1: "a"}, after=120)
    _come_back(page, after=after)
    assert _new(visit({0: "a", 1: "a", 2: "a"})) == new


def test_an_older_page_in_another_tab_does_not_bring_new_back(visit):
    old = visit({0: "a"})
    newer = visit({0: "a", 1: "a"}, beside=True, as_of="2026-01-01T13:00:00+00:00")
    newer.close()
    _come_back(old, after=0)
    page = visit({0: "a", 1: "a"}, after=120, as_of="2026-01-01T14:00:00+00:00")
    assert _new(page) == []


def test_a_page_opened_in_a_tab_behind_was_not_looked_at(visit):
    visit({0: "a"})
    visit({0: "a", 1: "a"}, after=120, behind=True)
    assert _new(visit({0: "a", 1: "a"}, after=120)) == [1]


def test_an_ask_put_away_is_neither_new_nor_cleared(visit):
    visit({0: "a", 1: "a"})
    page = visit({0: "a", 1: "a"}, after=120, labels=[1])
    assert _moved(page) == []


def test_the_last_ask_cleared_is_said_in_the_empty_list(visit):
    visit({0: "a"})
    page = visit({}, after=120)
    assert (
        "No session waits on you: 1 cleared since"
        in page.locator("#asks .calm").inner_text()
    )


@pytest.mark.parametrize(
    "stored",
    ["", "nonsense", "[]", "7", '{"at": "x", "seen": {}}', '{"at": 1, "seen": []}', '{"at": 9e15, "seen": {}, "base": {}, "since": 5}'],
)  # fmt: skip
def test_what_cannot_be_read_is_a_first_visit(visit, stored):
    page = visit({0: "a"}, stored=stored)
    assert _new(page) == [] and _moved(page) == []
    assert json.loads(page.evaluate("key => localStorage.getItem(key)", KEY))["seen"]


def test_nothing_a_session_said_is_kept(visit):
    page = visit({0: "a"})
    kept = page.evaluate("key => localStorage.getItem(key)", KEY)
    assert "choose" not in kept and "session-0" not in kept
