"""What is new since the owner last looked at the relations page (#220).

The page keeps, in the browser, which asks its Inbox has shown. These open the same page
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
KEY = "crowsnest.looked.v1:/"
ITEM = [str(uuid.UUID(int=n)) for n in range(1, 13)]
ASKS = "#lens=inbox"
START = 1_770_000_000_000  # the browser's clock at the first visit, in ms


def _page(asks, *, archived=(), waits=None, broken=False, entry="inbox", as_of=None):
    """The page with one ask per ``{session number: revision}``, and a session at work.
    ``waits``: ``{number: since}`` for a session that waits at a prompt; ``broken``:
    another machine's file could not be read."""
    waits = waits or {}
    rows = [
        {
            "session_id": f"s{i}",
            "label": f"session-{i}",
            "status": "waiting" if i in waits else "idle",
            "status_since": waits.get(i, 0),
            "cwd": "/w/place",
            "verdict": {
                "group": "needs_you" if i in asks else "working",
                "why": "decision",
                "reason": f"choose thing {i}, {asks.get(i, '')}",
                "said_at": "2026-01-01T09:00:00+00:00",
            },
        }
        for i in range(12)
    ]
    held = {i: {"ids": ["archive/done"], "at": "2026-01-01T10:00:00Z"} for i in archived}
    laptop = {"name": "laptop", "as_of": "2026-01-01T12:00:00+00:00"}
    return render_relations_page(
        R.relations(rows, as_of=as_of or "2026-01-01T12:00:00+00:00"),
        entry=entry,
        machines=[{**laptop, "error": "its file is damaged"}] if broken else (),
        asks={
            f"session:s{i}": {"item": ITEM[i], "rev": rev, **held.get(i, {})}
            for i, rev in asks.items()
        },
    )


class Visits:
    """One browser profile, whose clock moves only when a visit says so."""

    def __init__(self, browser):
        self.context = browser.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
        )
        self.now, self.pages, self.errors = START, [], []

    def later(self, minutes):
        self.now += minutes * 60_000
        self.context.clock.set_fixed_time(self.now / 1000)  # it takes seconds

    def __call__(self, asks, *, after=0, at=ASKS, beside=False, behind=False, **page):
        """The page opened ``after`` minutes, in place of the one that was open
        (``beside`` it: in another tab; ``behind``: in a tab nobody looks at)."""
        self.later(after)
        for old in [] if beside else self.pages:
            old.close()
        self.pages = self.pages if beside else []
        made = self.context.new_page()
        made.on("pageerror", lambda exc: self.errors.append(str(exc)))
        html = _page(asks, **page)
        made.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html))
        if behind:
            made.add_init_script(HIDE)
        self.pages.append(made)
        made.goto(f"{ORIGIN}/{at}")
        expect(made.locator("#lenses .pick").first).to_be_visible()
        return made

    def leave(self, page):
        page.evaluate(HIDE + SAY)

    def come_back(self, page, *, after):
        self.later(after)
        page.evaluate(HIDE.replace("=> true", "=> false") + SAY)

    def stored(self, page, value=None):
        if value is not None:
            page.evaluate("([k, v]) => localStorage.setItem(k, v)", [KEY, value])
        return page.evaluate("k => localStorage.getItem(k)", KEY)


HIDE = "Object.defineProperty(document, 'hidden', {get: () => true, configurable: true});"
SAY = "document.dispatchEvent(new Event('visibilitychange'));"


@pytest.fixture
def visit(browser):
    visits = Visits(browser)
    yield visits
    visits.context.close()
    assert not visits.errors


def _new(page):
    """The numbers of the sessions whose ask says New."""
    rows = page.locator("#asks .row:has(.row-new) .row-meta b").all_inner_texts()
    return sorted(int(text.rsplit("-", 1)[1]) for text in rows)


def _moved(page):
    """What the line under Asks says moved, without when."""
    said = page.locator("#asks .moved").all_inner_texts()
    return said[0].strip(" ·").split(" since ")[0] if said else ""


# What is new, and what is gone ------------------------------------------------------------


def test_a_first_visit_calls_nothing_new(visit):
    page = visit({0: "a", 1: "a"})
    assert _new(page) == [] and _moved(page) == ""


def test_a_later_visit_says_what_came_what_changed_and_what_went(visit):
    visit({0: "a", 1: "a", 2: "a"})
    page = visit({0: "a", 1: "b", 3: "a"}, after=120)
    assert _new(page) == [1, 3]
    assert _moved(page) == "2 new, 1 cleared"


def test_a_visit_where_nothing_moved_says_nothing(visit):
    visit({0: "a"})
    page = visit({0: "a"}, after=120)
    assert _new(page) == [] and _moved(page) == ""


def test_a_session_that_waits_again_in_the_same_words_is_new(visit):
    visit({0: "a", 1: "a"}, waits={0: 1000, 1: 1000})
    assert _new(visit({0: "a", 1: "a"}, waits={0: 9000, 1: 1000}, after=120)) == [0]


def test_an_ask_put_away_is_neither_new_nor_cleared(visit):
    visit({0: "a", 1: "a"})
    assert _moved(visit({0: "a", 1: "a"}, archived=[1], after=120)) == ""
    assert _moved(visit({0: "a"}, after=120)) == ""  # and when its session moves on


def test_the_last_ask_cleared_is_said_in_the_empty_list(visit):
    visit({0: "a"})
    said = visit({}, after=120).locator("#asks .calm").inner_text()
    assert "No session waits on you: 1 cleared since" in said


def test_nothing_is_cleared_while_a_machine_cannot_be_read(visit):
    visit({0: "a", 1: "a"})
    assert _moved(visit({0: "a"}, broken=True, after=120)) == ""
    assert _moved(visit({0: "a", 1: "a"}, after=120)) == ""


# What was seen ----------------------------------------------------------------------------


@pytest.mark.parametrize("at", ["#approvals/x", "#lens=map", "#lens=board"])
def test_a_page_opened_elsewhere_has_shown_no_ask(visit, at):
    visit({0: "a"})
    visit({0: "a", 1: "a"}, after=120, at=at, entry="map")
    assert _new(visit({0: "a", 1: "a"}, after=80)) == [1]


def test_an_ask_behind_more_is_new_until_it_is_shown(visit):
    visit({0: "a"})
    many = dict.fromkeys(range(8), "a")
    page = visit(many, after=120)
    shown = _new(page)
    assert _moved(page) == "7 new" and 0 < len(shown) < 7
    page = visit(many, after=120)
    assert _new(page) == [] and _moved(page) == f"{7 - len(shown)} new"
    page.locator("#asks").get_by_role("button", name="more asks").tap()
    assert _new(page) == sorted(set(range(1, 8)) - set(shown))
    page = visit(many, after=120)
    assert _new(page) == [] and _moved(page) == ""


def test_a_page_opened_in_a_tab_behind_is_seen_when_it_is_looked_at(visit):
    visit({0: "a"})
    page = visit({0: "a", 1: "a"}, after=120, behind=True)
    assert _new(visit({0: "a", 1: "a"}, after=120)) == [1]
    page = visit({0: "a", 1: "a", 2: "a"}, after=120, behind=True)
    visit.come_back(page, after=1)
    assert _new(page) == [2]
    assert _new(visit({0: "a", 1: "a", 2: "a"}, after=120)) == []


def test_an_older_page_in_another_tab_does_not_bring_new_back(visit):
    old = visit({0: "a"})
    later = {"as_of": "2026-01-01T13:00:00+00:00"}
    visit({0: "a", 1: "a"}, beside=True, after=1, **later)
    visit.leave(old)
    visit.come_back(old, after=60)
    assert _new(old) == [] and _moved(old) == ""
    assert _new(visit({0: "a", 1: "a", 2: "a"}, after=60, **later)) == [2]


# How long a visit lasts -------------------------------------------------------------------


def test_a_reload_is_the_same_visit(visit):
    visit({0: "a"})
    visit({0: "a", 1: "a"}, after=120)
    assert _new(visit({0: "a", 1: "a"}, after=5)) == [1]
    page = visit({0: "a", 1: "a", 2: "a"}, after=5)  # and what came meanwhile is new too
    assert _new(page) == [1, 2]
    assert _new(visit({0: "a", 1: "a", 2: "a"}, after=120)) == []


def test_looking_again_and_again_does_not_keep_the_visit_going(visit):
    visit({0: "a"})
    asks = {0: "a", 1: "a"}
    assert [_new(visit(asks, after=m)) for m in (120, 25, 25)] == [[1], [1], []]


def test_a_page_in_sight_for_hours_and_reloaded_is_another_visit(visit):
    visit({0: "a"})
    page = visit({0: "a", 1: "a"}, after=120)
    visit.later(300)
    visit.leave(page)  # what a reload does first
    assert _new(visit({0: "a", 1: "a"})) == []


def test_coming_back_to_a_page_left_open_clears_what_was_new(visit):
    visit({0: "a"})
    page = visit({0: "a", 1: "a"}, after=120)
    visit.leave(page)
    visit.come_back(page, after=5)
    assert _new(page) == [1]
    visit.leave(page)
    visit.come_back(page, after=300)
    assert _new(page) == [] and _moved(page) == ""
    assert _new(visit({0: "a", 1: "a", 2: "a"})) == [2]


# What the browser kept --------------------------------------------------------------------


@pytest.mark.parametrize(
    "stored",
    [
        "",
        "nonsense",
        "[]",
        "7",
        {"at": "x"},
        {"seen": []},
        {"at": START * 2, "began": START * 2},  # a clock that was ahead
        {"at": -1e20},
        {"began": -1e20},
        {"since": 1e20},
        {"since": -1e20},
        {"base": 3},
    ],
)
def test_what_cannot_be_read_is_a_first_visit(visit, stored):
    page = visit({0: "a"})
    if isinstance(stored, dict):
        good = {"at": START, "began": START, "since": START - 1, "base": {}, "seen": {}}
        stored = json.dumps({**good, **stored})
    visit.stored(page, stored)
    page.route(
        "**/*", lambda r: r.fulfill(content_type="text/html", body=_page({0: "a"}))
    )
    page.reload()
    assert page.locator("#asks .row").count() == 1
    assert _new(page) == [] and _moved(page) == ""
    assert json.loads(visit.stored(page))["seen"]


def test_a_page_made_by_a_clock_ahead_does_not_stop_the_record(visit):
    visit({0: "a"})
    visit({0: "a", 1: "a"}, after=120, as_of="2036-01-01T12:00:00+00:00")
    assert _new(visit({0: "a", 1: "a", 2: "a"}, after=120)) == [2]


def test_two_pages_of_one_site_keep_their_own(visit):
    visit({0: "a"}, at="one/" + ASKS)
    visit({1: "a"}, at="two/" + ASKS, after=120)
    page = visit({0: "a"}, at="one/" + ASKS, after=120)
    assert _new(page) == [] and _moved(page) == ""


def test_nothing_a_session_said_is_kept(visit):
    kept = visit.stored(visit({0: "a"}))
    assert "choose" not in kept and "session-0" not in kept
