"""What the relations page opens on, and where the links made before still lead.

The page opens on the Inbox. The map used to open with the first few asks above it (the
brief); the Inbox lists them, so nothing stands above the map any more.
"""

from __future__ import annotations

import pytest
from browsers import expect
from test_relations_touch import _answers, _rows

from crowsnest import relations as R
from crowsnest.relations_page import ENTRIES, render_relations_page

PHONE = {"width": 390, "height": 844}
WIDE = {"width": 1280, "height": 800}
#: What the page wrote in its address as soon as anything was pressed on the old first page.
OLD_FIRST_PAGE = "#lens=map&view=all&show=key"


@pytest.fixture
def opened(browser, tmp_path):
    """The page at an address: ``opened("#lens=map", entry="map", size=WIDE)``."""
    contexts, errors = [], []

    def open_(address="", *, size=PHONE, rows=None, **page_kw):
        page_kw = {"answers": _answers(), **page_kw}
        doc = R.relations(rows or _rows(), as_of="2026-01-01T12:00:00+00:00")
        target = tmp_path / "relations.html"
        html = render_relations_page(doc, **page_kw)
        target.write_text(html, encoding="utf-8")
        phone = size is PHONE
        context = browser.new_context(viewport=size, is_mobile=phone, has_touch=phone)
        contexts.append(context)
        page = context.new_page()
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(target.as_uri() + address)
        expect(page.locator("#lenses .pick").first).to_be_visible()
        return page

    yield open_
    for context in contexts:
        context.close()
    assert not errors


def lens_is(page, lens):
    expect(page.locator("body")).to_have_attribute("data-lens", lens)


def go(page, place):
    page.locator("#lenses .pick", has_text=place).click()


@pytest.mark.parametrize("size", [PHONE, WIDE], ids=["phone", "wide"])
def test_the_page_opens_on_the_inbox_when_told_nothing(opened, size):
    page = opened(size=size)
    lens_is(page, "inbox")
    pressed = page.locator("#lenses [aria-pressed='true']").all_inner_texts()
    assert pressed == ["Inbox"]
    # both halves of what the brief led to are on the first screen, with their counts
    chips = page.locator("#boxes .pick").all_inner_texts()
    assert [c.replace("\n", "") for c in chips] == ["All", "Asks14", "Answers7"]
    first = page.locator("#asks .item").first.bounding_box()
    assert first["y"] < size["height"] / 4
    assert page.locator("#asks .to-all").inner_text() == "11 more asks"
    assert page.locator("#answers").bounding_box()["y"] < size["height"]


@pytest.mark.parametrize("entry", ENTRIES)
def test_what_each_entry_opens_on(opened, entry):
    """``docket`` and ``hybrid`` are former names of the Inbox: a config file that still
    holds one opens it."""
    lens_is(opened(entry=entry), entry if entry in ("map", "board") else "inbox")


@pytest.mark.parametrize(
    "link, lens",
    [
        (OLD_FIRST_PAGE, "map"),
        ("#lens=map", "map"),
        ("#lens=board", "board"),
        ("#lens=docket", "inbox"),
        # made by hand or cut short: what it names is the map's, so the map it is
        ("#view=places", "map"),
        ("#only=quiet", "map"),
        ("#explore=1", "map"),
        ("#view=focus&focus=session:s1", "map"),
        # the map's former list of who waits, and a place no page ever had
        ("#view=needs", "inbox"),
        ("#lens=brief", "inbox"),
        ("#lens=brief&view=places", "map"),
    ],
)
def test_a_link_made_before_leads_where_it_did(opened, link, lens):
    page = opened(link)
    lens_is(page, lens)
    assert f"lens={lens}" in page.evaluate("location.hash")


def test_a_link_to_a_session_opens_its_details_over_the_first_page(opened):
    page = opened("#sel=session:s1")
    lens_is(page, "inbox")
    expect(page.locator("#sheet h3")).to_have_text("session-1")


def test_a_focus_opened_from_a_link_and_left_leaves_no_empty_one(opened):
    page = opened("#sel=session:s1", size=WIDE)
    page.locator("#sheet .btn", has_text="Focus here").click()
    expect(page.locator("#views")).to_contain_text("Focus on")
    page.go_back()
    lens_is(page, "inbox")
    go(page, "Sessions")
    lens_is(page, "map")
    expect(page.locator("#views")).not_to_contain_text("Focus on")
    assert "view=all" in page.evaluate("location.hash")


@pytest.mark.parametrize("lens", ["map", "board"])
@pytest.mark.parametrize("size", [PHONE, WIDE], ids=["phone", "wide"])
def test_nothing_stands_above_or_beside_the_sessions(opened, lens, size):
    page = opened(f"#lens={lens}", entry="hybrid", size=size)
    lens_is(page, lens)
    stage = page.locator(".stage").bounding_box()
    under = page.locator(".under").bounding_box()
    assert (stage["x"], stage["width"]) == (0, size["width"])
    assert stage["y"] == pytest.approx(under["y"] + under["height"], abs=1)
    # what waits is still said there, in one line
    expect(page.locator("#sentence")).to_contain_text("wait on you")


def test_back_goes_from_the_sessions_to_the_inbox_the_page_opened_on(opened):
    page = opened()
    go(page, "Sessions")
    lens_is(page, "map")
    # the other form of the same place is no step of its own
    page.locator("#forms .pick", has_text="Board").click()
    lens_is(page, "board")
    page.go_back()
    lens_is(page, "inbox")
    page.go_forward()
    lens_is(page, "board")
    go(page, "Inbox")
    go(page, "Inbox")  # already there: no second step
    page.go_back()
    lens_is(page, "board")


@pytest.mark.parametrize("size", [PHONE, WIDE], ids=["phone", "wide"])
def test_what_waits_is_said_over_the_sessions_and_leads_to_the_inbox(opened, size):
    page = opened("#lens=map&only=quiet", size=size)
    says = page.locator("#sentence button")
    expect(says).to_contain_text("wait on you")
    expect(says).to_contain_text("7 unread answers.")
    assert says.bounding_box()["height"] >= 44
    says.click()
    lens_is(page, "inbox")
    page.go_back()
    lens_is(page, "map")
    assert page.locator("#strip [aria-pressed='true']").count() == 1


def test_with_nothing_waiting_the_sentence_leads_nowhere(opened):
    calm = [r for r in _rows() if r["verdict"]["group"] != "needs_you"]
    page = opened("#lens=map", rows=calm, answers=None)
    expect(page.locator("#sentence")).to_have_text("Nothing waits on you.")
    assert page.locator("#sentence button").count() == 0


CY = "document.getElementById('cy')._cyreg.cy"


@pytest.mark.parametrize("places", [2, 6, 24])
def test_the_overview_is_drawn_as_large_as_a_wide_window_lets_it(opened, places):
    rows = [{**r, "cwd": f"/w/place{i % places}"} for i, r in enumerate(_rows())]
    page = opened("#lens=map", rows=rows, size=WIDE)
    page.wait_for_timeout(700)  # the fit is animated
    drawn = page.evaluate(
        f"() => {{ const c = {CY}, b = c.elements().renderedBoundingBox();"
        " return { zoom: c.zoom(), x1: b.x1, y1: b.y1, x2: b.x2, y2: b.y2, w: c.width(), h: c.height() }; }"
    )
    assert drawn["x1"] >= 0 and drawn["y1"] >= 0
    assert drawn["x2"] <= drawn["w"] and drawn["y2"] <= drawn["h"]
    fills = max(
        (drawn["x2"] - drawn["x1"]) / drawn["w"],
        (drawn["y2"] - drawn["y1"]) / drawn["h"],
    )
    assert drawn["zoom"] == pytest.approx(1.8, abs=0.01) or fills > 0.85, drawn


def test_a_mark_of_the_overview_is_named_when_pointed_at(opened):
    """The marks stand closer than names are long: all named at once, none can be read."""
    page = opened("#lens=map", size=WIDE)
    page.wait_for_timeout(700)
    names = (
        f"() => {CY}.nodes('[?dot]').filter(n => n.style('label'))"
        ".map(n => [n.data('label'), Math.round(parseFloat(n.renderedStyle('font-size')))])"
    )
    assert page.evaluate(names) == []
    at = page.evaluate(
        f"() => {{ const p = {CY}.getElementById('session:s1').renderedPosition(),"
        " b = document.getElementById('cy').getBoundingClientRect(); return [b.x + p.x, b.y + p.y]; }"
    )
    page.mouse.move(*at)
    page.wait_for_function(f"{CY}.nodes('.named').length === 1")
    assert page.evaluate(names) == [["session-1", 12]]
    page.locator("#zoom-in").click()  # the pointer has left the map
    assert page.evaluate(names) == []
    # and the one whose details are open keeps its name, at the same size on the screen
    page.evaluate(f"() => {CY}.getElementById('session:s1').emit('tap')")
    expect(page.locator("#sheet")).to_be_visible()
    page.locator("#zoom-in").click()
    page.wait_for_timeout(400)
    assert page.evaluate(names) == [["session-1", 12]]
