"""Small things of the relations page that go wrong at one width or in one order of taps:
what is cut, what lies under something else, what does not line up."""

from __future__ import annotations

import pytest
from browsers import expect
from test_relations_first_page import PHONE, WIDE, _rows_in, opened  # noqa: F401
from test_relations_labels import served  # noqa: F401
from test_relations_touch import _rows

#: The narrowest wide window, where the open details leave the least room beside them.
LEAST_WIDE = {"width": 960, "height": 800}
#: A wide window with room for five asks.
HIGH = {"width": 1280, "height": 850}
MAP = "#lens=map"

#: What the page draws, in CSS pixels of the map's own frame; no live object is returned.
DRAWN = """() => { const b = cy.elements().renderedBoundingBox(); const f = document.querySelector('.mapbox').getBoundingClientRect();
  return {x1: b.x1, y1: b.y1, x2: b.x2, y2: b.y2, w: f.width, h: f.height}; }"""


def _settled(page):
    """The map once its marks have stopped moving."""
    page.evaluate("() => { window.cy = document.getElementById('cy')._cyreg.cy; }")
    page.wait_for_timeout(700)


def _box(page, selector):
    box = page.locator(selector).first.bounding_box()
    return {**box, "right": box["x"] + box["width"], "bottom": box["y"] + box["height"]}


@pytest.mark.parametrize("places", [2, 7, 12])
def test_the_whole_overview_is_in_its_frame_on_a_phone(opened, places):  # noqa: F811
    page = opened(MAP, rows=_rows_in(places))
    _settled(page)
    drawn = page.evaluate(DRAWN)
    assert drawn["y2"] <= drawn["h"] and drawn["y1"] >= 0
    assert drawn["x2"] <= drawn["w"] + 1 and drawn["x1"] >= -1


def test_close_leaves_the_opened_map_after_a_focus_made_in_it(opened):  # noqa: F811
    page = opened(MAP)
    _settled(page)
    page.locator("#explore").click()
    page.evaluate("() => { cy.$id('session:s1').emit('tap'); }")
    page.get_by_role("button", name="Focus here").click()
    page.locator("#explore-close").click()
    expect(page.locator("body")).not_to_have_class("exploring")
    expect(page.locator("#sheet")).to_be_hidden()
    expect(page.locator("#views")).to_contain_text("Focus on session-1")


def test_close_after_a_step_back_and_forth_leaves_the_opened_map(opened):  # noqa: F811
    page = opened(MAP)
    _settled(page)
    page.locator("#explore").click()
    page.evaluate("() => { cy.$id('session:s1').emit('tap'); }")
    page.get_by_role("button", name="Focus here").click()
    page.go_back()
    expect(page.locator("#sheet")).to_be_visible()
    page.go_forward()
    expect(page.locator("#views")).to_contain_text("Focus on session-1")
    page.locator("#explore-close").click()
    expect(page.locator("body")).not_to_have_class("exploring")
    expect(page.locator("#sheet")).to_be_hidden()


def test_a_focus_on_nothing_says_what_it_shows(opened):  # noqa: F811
    page = opened("#view=focus")
    chips = page.locator("#views .pick").all_inner_texts()
    assert chips == ["‹ Back", "Around you"]


@pytest.mark.parametrize("width", [960, 995, 1280])
def test_nothing_of_the_status_line_is_under_the_details(opened, width):  # noqa: F811
    page = opened(MAP + "&sel=session:s1", size={"width": width, "height": 800})
    left = _box(page, "#sheet")["x"]
    assert _box(page, "#fresh")["right"] <= left
    assert _box(page, "#sentence .say-end svg")["right"] <= left


@pytest.mark.parametrize("places", [2, 6])
def test_a_groups_name_is_no_larger_than_the_sentence(opened, places):  # noqa: F811
    page = opened(MAP, size=WIDE, rows=_rows_in(places))
    _settled(page)
    sizes = page.evaluate(
        "() => cy.nodes('[type = \"box\"]').map(n => parseFloat(n.style('font-size')) * cy.zoom())"
    )
    said = page.evaluate(
        "() => parseFloat(getComputedStyle(document.getElementById('sentence')).fontSize)"
    )
    assert max(sizes) <= said + 0.1 and min(sizes) >= 11


@pytest.mark.parametrize("places", [6, 8, 10])
def test_rows_of_as_many_groups_line_up(opened, places):  # noqa: F811
    page = opened(MAP, size=WIDE, rows=_rows_in(places))
    _settled(page)
    middles = page.evaluate(
        "() => cy.nodes('[type = \"box\"]').map(n => { const b = n.boundingBox({includeLabels: false}); return [Math.round(b.y1 / 8), (b.x1 + b.x2) / 2]; })"
    )
    rows: dict = {}
    for top, middle in middles:
        rows.setdefault(top, []).append(middle)
    first, *others = (sorted(row) for _, row in sorted(rows.items()))
    assert others, "the drawing has one row: nothing to line up"
    for row in others:
        if len(row) == len(first):
            assert row == pytest.approx(first, abs=1.5)


def test_details_closed_give_their_room_to_the_drawing(opened):  # noqa: F811
    page = opened(MAP + "&sel=session:s1", size=WIDE)
    _settled(page)
    page.locator("#sheet-close").click()
    expect(page.locator("#sheet")).to_be_hidden()
    page.wait_for_timeout(700)
    drawn = page.evaluate(DRAWN)
    assert drawn["w"] == WIDE["width"]
    assert drawn["x1"] == pytest.approx(drawn["w"] - drawn["x2"], abs=3)


def test_a_drawing_that_was_moved_stays_when_details_close(opened):  # noqa: F811
    page = opened(MAP + "&sel=session:s1", size=WIDE)
    _settled(page)
    page.evaluate("() => { cy.panBy({x: -40, y: 25}); }")
    was = page.evaluate("() => ({...cy.pan(), z: cy.zoom()})")
    page.locator("#sheet-close").click()
    page.wait_for_timeout(700)
    assert page.evaluate("() => ({...cy.pan(), z: cy.zoom()})") == was


def test_a_row_of_views_that_goes_on_fades_where_it_is_cut(opened):  # noqa: F811
    page = opened(MAP + "&sel=session:s1", size=LEAST_WIDE)
    views = page.locator("#views")
    cut = views.evaluate("e => e.scrollWidth - e.clientWidth")
    assert cut > 2, "the row fits: nothing to say"
    assert "gradient" in views.evaluate("e => getComputedStyle(e).maskImage")
    page.locator("#sheet-close").click()
    expect(page.locator("#sheet")).to_be_hidden()
    assert views.evaluate("e => e.scrollWidth - e.clientWidth") <= 2
    expect(views).to_have_css("mask-image", "none")  # a moment after the row grew


@pytest.mark.parametrize(
    "address", ["", "#lens=inbox&sel=session:s1"], ids=["list", "details"]
)
@pytest.mark.parametrize("width", [960, 1280, 1700])
def test_the_inboxs_chips_start_where_its_cards_do(opened, width, address):  # noqa: F811
    page = opened(address, size={"width": width, "height": 900})
    chip, card = _box(page, "#boxes .pick"), _box(page, "#asks .item")
    assert chip["x"] == pytest.approx(card["x"], abs=1)


@pytest.mark.parametrize("touch", [True, False], ids=["phone", "wide"])
def test_select_stands_on_its_headings_line_and_ends_with_the_cards(served, touch):  # noqa: F811
    page = served(touch=touch)
    lines = page.evaluate(
        """() => ['#asks h2', '#pick-on'].map(at => { const text = document.querySelector(at).firstChild;
          const line = document.createElement('span'), mark = document.createElement('span');
          mark.style.cssText = 'display:inline-block;width:0;height:0';
          text.replaceWith(line); line.append(text, mark); return mark.getBoundingClientRect().bottom; })"""
    )
    assert lines[0] == pytest.approx(lines[1], abs=1)  # the same baseline
    assert _box(page, "#pick-on")["right"] == pytest.approx(
        _box(page, "#asks .item")["right"], abs=1
    )


def test_an_ask_shows_its_choices_on_a_phone(opened):  # noqa: F811
    rows = _rows()
    ask = "Which way for the export: (a) one file for each month, (b) one file for the whole year, or (c) none until somebody asks for one?"
    rows[0]["verdict"]["reason"] = ask
    page = opened(rows=rows)
    said = page.locator("#asks .row-say", has_text="Which way").first
    assert said.evaluate("e => e.scrollHeight - e.clientHeight") <= 1


@pytest.mark.parametrize(
    "size, shown",
    [(PHONE, 3), ({"width": 1280, "height": 700}, 3), (WIDE, 4), (HIGH, 5)],
    ids=["phone", "low", "wide", "high"],
)
def test_as_many_asks_as_there_is_room_for(opened, size, shown):  # noqa: F811
    page = opened(size=size)
    assert page.locator("#asks .item").count() == shown
    assert _box(page, "#answers h2")["bottom"] < size["height"]


def test_a_window_turned_wide_lists_as_many_asks_as_a_wide_one(opened):  # noqa: F811
    page = opened(size=HIGH)
    page.set_viewport_size({"width": 800, "height": 800})
    expect(page.locator("#asks .item")).to_have_count(3)
    page.set_viewport_size(HIGH)
    expect(page.locator("#asks .item")).to_have_count(5)


@pytest.mark.parametrize(
    "size",
    [HIGH, WIDE, {"width": 960, "height": 740}, {"width": 960, "height": 700}],
    ids=["high", "wide", "lower", "low"],
)
def test_both_lanes_are_on_the_first_screen_with_long_asks(opened, size):  # noqa: F811
    rows = _rows()
    for row in rows[:14]:
        row["verdict"]["reason"] = "Which way for the export of the monthly report? " * 5
    page = opened(size=size, rows=rows)
    assert _box(page, "#answers h2")["bottom"] < size["height"]


def test_what_is_open_stays_open_when_the_window_is_turned(opened):  # noqa: F811
    page = opened(size={"width": 820, "height": 1180})
    page.locator("#answers details.ans summary").first.click()
    page.set_viewport_size({"width": 1180, "height": 820})
    page.wait_for_timeout(300)
    assert page.locator("#answers details.ans[open]").count() == 1


def test_back_leaves_a_focus_the_map_was_opened_over(opened):  # noqa: F811
    page = opened(MAP)
    _settled(page)
    page.evaluate("() => { cy.$id('session:s1').emit('tap'); }")
    page.get_by_role("button", name="Focus here").click()
    page.locator("#explore").click()
    page.evaluate("() => { cy.$id('session:s1').emit('tap'); }")
    page.locator("#sheet-close").click()
    expect(page.locator("#sheet")).to_be_hidden()
    page.locator("#explore-close").click()
    expect(page.locator("body")).not_to_have_class("exploring")
    page.locator("#views .pick", has_text="Back").click()
    expect(page.locator("#views")).not_to_contain_text("Focus on")


def test_back_from_a_focus_made_in_the_opened_map_leaves_it_closed(opened):  # noqa: F811
    page = opened(MAP)
    _settled(page)
    page.locator("#explore").click()
    page.evaluate("() => { cy.$id('session:s1').emit('tap'); }")
    page.get_by_role("button", name="Focus here").click()
    page.locator("#explore-close").click()
    page.locator("#views .pick", has_text="Back").click()
    expect(page.locator("#views")).not_to_contain_text("Focus on")
    expect(page.locator("body")).not_to_have_class("exploring")
    expect(page.locator("#sheet")).to_be_hidden()


def test_a_map_moved_right_after_the_details_closed_stays(opened):  # noqa: F811
    page = opened(MAP + "&sel=session:s1", size=WIDE)
    _settled(page)
    page.locator("#sheet-close").click()
    page.wait_for_timeout(120)
    page.evaluate("() => { cy.panBy({x: 120, y: 0}); }")
    was = page.evaluate("() => ({...cy.pan(), z: cy.zoom()})")
    page.wait_for_timeout(700)
    assert page.evaluate("() => ({...cy.pan(), z: cy.zoom()})") == was


def test_a_small_drawing_is_never_larger_than_it_ends(opened):  # noqa: F811
    page = opened(MAP + "&sel=session:s1", size=WIDE, rows=_rows_in(7))
    _settled(page)
    page.evaluate(
        "() => { window.most = 0; cy.on('zoom', () => { most = Math.max(most, cy.zoom()); }); }"
    )
    page.locator("#sheet-close").click()
    page.locator("#fit").click()
    page.wait_for_timeout(800)
    assert page.evaluate("() => most <= cy.zoom() + 0.01")
