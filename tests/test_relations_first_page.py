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
    left = 11 if size is PHONE else 10  # a wide window has room for four
    assert page.locator("#asks .to-all").inner_text() == f"{left} more asks"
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


@pytest.mark.parametrize("answers", [None, _answers()], ids=["asks", "and answers"])
@pytest.mark.parametrize("asks", [1, 14])
def test_the_arrow_is_never_alone_on_a_line(opened, asks, answers):
    page = opened("#lens=map", rows=_rows()[14 - asks :], answers=answers)
    page.wait_for_timeout(300)
    for width in range(312, 420, 6):
        page.set_viewport_size({"width": width, "height": 844})
        words, arrow = page.evaluate(
            """() => { const e = document.querySelector('.say-end'), r = document.createRange();
              r.selectNodeContents(e.firstChild);
              const a = r.getBoundingClientRect(), b = e.querySelector('svg').getBoundingClientRect();
              return [[a.top, a.bottom], (b.top + b.bottom) / 2]; }"""
        )
        assert words[0] < arrow < words[1], width


def test_with_nothing_waiting_the_sentence_leads_nowhere(opened):
    calm = [r for r in _rows() if r["verdict"]["group"] != "needs_you"]
    page = opened("#lens=map", rows=calm, answers=None)
    expect(page.locator("#sentence")).to_have_text("Nothing waits on you.")
    assert page.locator("#sentence button").count() == 0


CY = "document.getElementById('cy')._cyreg.cy"


def _rows_in(places):
    """The same sessions, in this many places."""
    return [
        {
            **row,
            "cwd": f"/w/place{i % places}",
            "project": f"place{i % places}",
            "repo_url": f"https://github.com/acme/place{i % places}",
        }
        for i, row in enumerate(_rows())
    ]


@pytest.mark.parametrize("places", [2, 6, 24])
def test_the_overview_is_drawn_as_large_as_a_wide_window_lets_it(opened, places):
    page = opened("#lens=map", rows=_rows_in(places), size=WIDE)
    page.wait_for_timeout(700)  # the fit is animated
    drawn = page.evaluate(
        f"() => {{ const c = {CY}, b = c.elements().renderedBoundingBox();"
        " return { zoom: c.zoom(), x1: b.x1, y1: b.y1, x2: b.x2, y2: b.y2, w: c.width(), h: c.height() }; }"
    )
    assert drawn["x1"] >= 0 and drawn["y1"] >= 0
    assert drawn["x2"] <= drawn["w"] and drawn["y2"] <= drawn["h"]
    less, more = sorted(
        [
            (drawn["x2"] - drawn["x1"]) / drawn["w"],
            (drawn["y2"] - drawn["y1"]) / drawn["h"],
        ]
    )
    # one long row would fill the width too, and leave the height empty
    full = more > 0.85 and less > 0.55
    assert drawn["zoom"] == pytest.approx(1.8, abs=0.01) or full, drawn


@pytest.mark.parametrize("sessions, slower", [(30, 1), (150, 6)])
def test_a_window_turned_wide_gets_the_wide_overview(opened, sessions, slower):
    """The turn draws the map twice in a row; every mark must end where it belongs."""
    where = (
        f"() => {CY}.nodes('[type=\"session\"]')"
        ".map(n => [n.id(), Math.round(n.position('x')), Math.round(n.position('y'))]).sort()"
    )
    rows = [
        {**r, "session_id": f"{r['session_id']}-{n}", "label": f"{r['label']}-{n}"}
        for n in range(sessions // 30)
        for r in _rows_in(7)
    ]
    wide = {"width": 1180, "height": 820}
    fresh = opened("#lens=map", rows=rows, size=wide)
    fresh.wait_for_timeout(700)
    expected = fresh.evaluate(where)
    page = opened("#lens=map", rows=rows, size={"width": 820, "height": 1180})
    page.wait_for_timeout(700)
    assert page.evaluate(where) != expected
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setCPUThrottlingRate", {"rate": slower})
    page.set_viewport_size(wide)
    page.wait_for_timeout(900 if slower == 1 else 3500)
    assert page.evaluate(where) == expected


NAMES = (
    f"() => {CY}.nodes('[?dot]').filter(n => n.style('label'))"
    ".map(n => [n.data('label'), Math.round(parseFloat(n.renderedStyle('font-size')))])"
)


def point_at(page, session):
    page.mouse.move(
        *page.evaluate(
            f"id => {{ const p = {CY}.getElementById('session:' + id).renderedPosition(),"
            " b = document.getElementById('cy').getBoundingClientRect(); return [b.x + p.x, b.y + p.y]; }",
            session,
        )
    )


def test_a_mark_of_the_overview_is_named_when_pointed_at(opened):
    """The marks stand closer than names are long: all named at once, none can be read."""
    page = opened("#lens=map", size=WIDE)
    page.wait_for_timeout(700)
    named = f"{CY}.nodes('.named').length === 1"
    assert page.evaluate(NAMES) == []
    point_at(page, "s1")
    page.wait_for_function(named)
    assert page.evaluate(NAMES) == [["session-1", 12]]
    point_at(page, "s7")  # one name at a time
    page.wait_for_function(f"{CY}.getElementById('session:s7').hasClass('named')")
    assert page.evaluate(NAMES) == [["session-7", 12]]
    at = page.locator("#cy").bounding_box()
    page.mouse.move(at["x"] + 8, at["y"] + 8)  # the bare map
    page.wait_for_function(f"{CY}.nodes('.named').length === 0")
    point_at(page, "s1")
    page.wait_for_function(named)
    page.mouse.move(640, 20)  # straight out of the map, and straight back
    page.wait_for_function(f"{CY}.nodes('.named').length === 0")
    point_at(page, "s1")
    page.wait_for_function(named)
    page.locator("#zoom-in").click()
    assert page.evaluate(NAMES) == []


def test_the_mark_whose_details_are_open_keeps_its_name_at_any_zoom(opened):
    page = opened("#lens=map", size=WIDE)
    page.wait_for_timeout(700)
    # in braces, so that it returns nothing: see browsers.LAUNCH_ARGS
    page.evaluate(f"() => {{ {CY}.getElementById('session:s1').emit('tap'); }}")
    expect(page.locator("#sheet")).to_be_visible()
    page.wait_for_timeout(400)
    assert page.evaluate(NAMES) == [["session-1", 12]]
    page.locator("#zoom-in").click()
    page.wait_for_timeout(400)
    assert page.evaluate(NAMES) == [["session-1", 12]]


@pytest.mark.parametrize("zoom", [0.5, 1.8])
def test_a_long_name_is_whole_at_the_edges_of_the_map(opened, zoom):
    long = "a-session-with-a-rather-long-name"
    rows = [{**r, "label": long} for r in _rows_in(6)]
    page = opened("#lens=map", rows=rows, size=WIDE)
    page.wait_for_timeout(700)
    for edge in ("left", "right"):
        page.evaluate(
            f"""([edge, zoom]) => {{
              const cy = {CY}, n = cy.getElementById('session:s1');
              cy.zoom(zoom);
              cy.pan({{ x: (edge === 'left' ? 30 : cy.width() - 30) - n.position('x') * zoom, y: 200 }});
              n.select();
            }}""",
            [edge, zoom],
        )
        page.wait_for_timeout(200)  # a name is measured when it is drawn
        spans = page.evaluate(
            f"""() => {{
              const cy = {CY}, b = cy.getElementById('session:s1').renderedBoundingBox({{ includeOverlays: false }});
              return [b.x1, b.x2, cy.width()];
            }}"""
        )
        assert spans[0] >= 0 and spans[1] <= spans[2], (edge, spans)
        assert spans[1] - spans[0] > 180, (edge, spans)  # and it is not cut short
