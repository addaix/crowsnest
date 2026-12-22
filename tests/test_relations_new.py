"""What is new since the owner last looked at the relations page (#220).

The page keeps, in the browser, which asks its Inbox has shown. These open the same page
again in one browser profile, with other asks and at a later time.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta

import pytest
from browsers import expect

from crowsnest import inboxes
from crowsnest import relations as R
from crowsnest.relations_page import render_relations_page

ORIGIN = "http://crowsnest.test"
KEY = "crowsnest.looked.v1:/"
ITEM = [str(uuid.UUID(int=n)) for n in range(1, 13)]
ASKS = "#lens=inbox"
START = 1_770_000_000_000  # the browser's clock at the first visit, in ms


def _page(
    asks,
    *,
    archived=(),
    saved=(),
    said=None,
    waits=None,
    theirs=(),
    heard=0,
    copied=(),
    since=0,
    entry="inbox",
    as_of=None,
):
    """The page with one ask per ``{session number: revision}``, and a session at work.
    ``said``: ``{number: when}``, what an archived one said last; ``waits``: ``{number:
    since}`` for a session at a prompt; ``theirs``: the sessions of the laptop, last
    ``heard`` from that many minutes ago (``None``: its file cannot be read); ``copied``:
    those of a synced copy that has no file."""
    waits = waits or {}
    rows = [
        {
            "session_id": f"s{i}",
            "label": f"session-{i}",
            "status": "waiting" if i in waits else "idle",
            "status_since": waits.get(i, since),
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
    held.update({i: {"ids": ["saved"], "at": "2026-01-01T10:00:00Z"} for i in saved})
    for i, when in (said or {}).items():
        held[i] = {"ids": [], "at": "2026-01-01T10:00:00Z", "said": when}
    as_of = as_of or "2026-01-01T12:00:00+00:00"
    made = datetime.fromisoformat(as_of) - timedelta(minutes=heard or 0)
    laptop = {"name": "laptop", "as_of": made.isoformat(), "late_after": 30}
    laptop["error"] = "its file is damaged" if heard is None else ""

    def machines(rows):
        for row in rows:
            i = int(row["session_id"][1:])
            on = "laptop" if i in theirs else "server"
            yield R.node("session", row["session_id"], machine=on)

    known = (R.from_sessions, R.from_verdicts)
    return render_relations_page(
        R.relations(rows, as_of=as_of, sources=(*known, machines) if theirs else known),
        entry=entry,
        machine="server",
        machines=[laptop] if theirs else (),
        copied_asks=[f"session:s{i}" for i in copied],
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
    rows = page.locator(
        "#asks .row:has(.row-new:not([hidden])) .row-meta b"
    ).all_inner_texts()
    return sorted(int(text.rsplit("-", 1)[1]) for text in rows)


def _moved(page):
    """What the line under Asks says moved, without when."""
    said = page.locator("#asks .moved:not([hidden])").all_inner_texts()
    return said[0].strip(" ·:").split(" since ")[0] if said else ""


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


@pytest.mark.parametrize("heard", [None, 45, -45])
def test_nothing_is_cleared_on_a_machine_that_is_not_heard_from(visit, heard):
    visit({0: "a", 1: "a", 2: "a"}, theirs=[1])
    assert _moved(visit({0: "a"}, theirs=[1], heard=heard, after=120)) == "1 cleared"
    page = visit({0: "a", 1: "a"}, theirs=[1], after=120)
    assert _new(page) == [] and _moved(page) == ""  # it never left
    assert _moved(visit({0: "a"}, theirs=[1], after=120)) == "1 cleared"


def test_an_ask_of_a_synced_copy_is_never_called_cleared(visit):
    visit({0: "a", 1: "a"}, copied=[1])
    assert _moved(visit({0: "a"}, after=120)) == ""
    assert _new(visit({0: "a", 1: "a"}, copied=[1], after=120)) == []


def test_a_change_of_status_alone_makes_nothing_new(visit):
    visit({0: "a"})
    page = visit({0: "a"}, after=120, since=5000)
    assert _new(page) == []


def test_an_archived_ask_that_comes_back_in_the_same_words_is_new(visit):
    visit({0: "a", 1: "a"}, archived=[1])
    back = {"said": {1: "2026-01-01T11:00:00+00:00"}}
    assert _new(visit({0: "a", 1: "a"}, after=120, **back)) == [1]
    assert _new(visit({0: "a", 1: "a"}, after=5, **back)) == [1]
    assert _new(visit({0: "a", 1: "a"}, after=120, **back)) == []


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


def test_coming_back_closes_nothing_and_moves_nothing(visit):
    asks = dict.fromkeys(range(8), "a")
    visit({0: "a"})
    page = visit(asks, after=120)
    page.locator("#asks").get_by_role("button", name="more asks").tap()
    row = page.locator("#asks .row").nth(6)
    row.focus()
    page.evaluate("document.querySelector('#asks').dataset.same = '1'")
    page.evaluate("window.scrollTo(0, 90)")
    visit.leave(page)
    visit.come_back(page, after=300)
    assert _new(page) == []
    assert page.locator("#asks[data-same]").count() == 1
    assert page.evaluate("[scrollY, document.activeElement.className]") == [
        90,
        row.get_attribute("class"),
    ]


@pytest.mark.parametrize("lens", ["map", "board"])
def test_coming_back_elsewhere_ends_the_visit_when_the_asks_are_shown(visit, lens):
    visit({0: "a"})
    page = visit({0: "a", 1: "a"}, after=120)
    _go(page, lens)
    visit.leave(page)
    visit.come_back(page, after=300)
    kept = json.loads(visit.stored(page))
    assert kept["at"] == visit.now - 300 * 60_000  # the asks were not looked at
    _go(page, "inbox")
    assert _new(page) == [] and _moved(page) == ""


def test_a_tab_on_another_lens_does_not_bring_new_back(visit):
    asks = {0: "a", 1: "a"}
    visit({0: "a"})
    old = visit(asks, after=120)
    _go(old, "map")
    visit.leave(old)
    visit(asks, beside=True, after=120)
    visit.come_back(old, after=1)
    assert _new(visit(asks, after=5)) == []


# With labels ------------------------------------------------------------------------------


def _go(page, lens):
    page.evaluate("lens => { location.hash = '#lens=' + lens; }", lens)
    page.wait_for_function("lens => document.body.dataset.lens === lens", arg=lens)


def _archive(page, i, *, back=False):
    page.locator(f'[data-labelled-id="{ITEM[i]}"] button.row').focus()
    page.keyboard.press("e")
    expect(page.locator(f'#asks [data-labelled-id="{ITEM[i]}"]')).to_have_count(0)
    if back:
        page.keyboard.press("z")
        expect(page.locator(f'#asks [data-labelled-id="{ITEM[i]}"]')).to_have_count(1)


def test_the_list_of_what_was_archived_shows_no_ask(visit):
    visit({0: "a", 1: "a"}, archived=[1])
    asks = {0: "a", 1: "a", 2: "a"}
    page = visit(asks, archived=[1], after=120, at="#lens=inbox&box=archive")
    expect(page.locator("#kept .row")).to_have_count(1)
    assert json.loads(visit.stored(page))["at"] == START
    assert _new(visit(asks, archived=[1], after=120)) == [2]


@pytest.mark.parametrize("after", [5, 120])
def test_an_ask_archived_on_this_page_is_never_called_cleared(visit, after):
    visit({0: "a", 1: "a", 2: "a"})
    page = visit({0: "a", 1: "a", 2: "a"}, after=120)
    _archive(page, 1)
    assert _new(page) == [] and _moved(page) == ""
    assert _moved(visit({0: "a"}, after=after)) == "1 cleared"  # the other one


def test_an_archive_undone_is_as_if_it_had_not_been(visit):
    visit({0: "a", 1: "a"})
    page = visit({0: "a", 1: "a"}, after=120)
    _archive(page, 1, back=True)
    assert _new(page) == []
    assert _moved(visit({0: "a"}, after=120)) == "1 cleared"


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
        {"seen": {"session:s0": None, "session:gone": None}, "base": None},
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


# What the review of the first version left --------------------------------------------------


def test_an_ask_archived_elsewhere_is_not_new_in_the_archived_list(visit):
    """It came and was put away on another device, before this one ever showed it."""
    visit({0: "a"})
    page = visit({0: "a", 1: "a"}, archived=[1], after=120, at="#lens=inbox&box=archive")
    expect(page.locator("#kept .row")).to_have_count(1)
    assert page.locator("#kept .row-new:not([hidden])").count() == 0


def test_an_ask_archived_from_another_list_is_never_called_cleared(visit):
    """The Saved list draws no lane of asks; what is put away there is kept all the same."""
    visit({0: "a", 1: "a"}, saved=[1])
    page = visit({0: "a", 1: "a"}, saved=[1], after=120)
    page.locator('#boxes [data-box="saved"]').click()
    page.locator(f'#kept [data-labelled-id="{ITEM[1]}"] button.row').focus()
    page.keyboard.press("e")
    page.wait_for_function(
        "([key, id]) => JSON.parse(localStorage.getItem(key)).seen[id].away",
        arg=[KEY, "session:s1"],
    )
    assert _moved(visit({0: "a"}, after=120)) == ""


def test_what_one_tab_saw_is_not_new_in_a_later_visit_of_another(visit):
    many = dict.fromkeys(range(8), "a")
    visit({0: "a"})
    first = visit(many, after=120)
    second = visit(many, after=60, beside=True)  # a visit of its own, begun later
    second.locator("#asks").get_by_role("button", name="more asks").tap()
    _archive(first, 0)  # the older tab writes last
    kept = json.loads(visit.stored(first))
    assert len(kept["seen"]) == 8 and kept["began"] == START + 180 * 60_000
    assert _moved(visit(many, after=120)) == ""


@pytest.mark.parametrize("home", ["laptop", "another-name"])
def test_a_synced_home_of_another_name_still_says_what_was_cleared(
    visit, monkeypatch, home
):
    """The machine is heard through its own file, whatever this one calls its folder."""

    def page(asking, hour):
        base = {"session_id": "s1", "label": "p", "home": home, "cwd": "/w/x"}
        base.update(status="idle", status_since=1.0)
        quiet = {"group": "unclassified", "why": "", "reason": ""}
        waits = {"group": "needs_you", "why": "decision", "reason": "Go?", "asks": []}
        made = inboxes.snapshot(
            [{**base, "verdict": waits}] if asking else [],
            machine="laptop",
            made_at=f"2026-01-01T{hour}:00:00+00:00",
            every=600,
            marks={"session:s1": {"item": ITEM[1], "rev": "r", "said": ""}},
        )
        as_of = f"2026-01-01T{hour}:01:00+00:00"
        voices = inboxes.spoken_for(
            [{**base, "verdict": quiet}],
            [inboxes.checked(made, machine="laptop")],
            far=[home],
            as_of=as_of,
        )
        theirs = inboxes.elements(voices.found, me="server", machine_of=voices.machine_of)
        return render_relations_page(
            R.relations(
                voices.rows,
                as_of=as_of,
                sources=(R.from_sessions, R.from_verdicts, theirs),
            ),
            entry="inbox",
            machine="server",
            machines=inboxes.notices(voices.found),
            asks=inboxes.merged_marks({}, voices.found, store={}),
        )

    monkeypatch.setitem(globals(), "_page", lambda asks, **more: page(True, "10"))
    assert _new(visit({})) == []
    monkeypatch.setitem(globals(), "_page", lambda asks, **more: page(False, "12"))
    said = visit({}, after=120).locator("#asks .calm").inner_text()
    assert "1 cleared since" in said
