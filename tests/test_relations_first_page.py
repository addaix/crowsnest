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

    def open_(address="", *, size=PHONE, **page_kw):
        doc = R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00")
        target = tmp_path / "relations.html"
        html = render_relations_page(doc, answers=_answers(), **page_kw)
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
