"""The strip over the sessions: every live one by its state, each part a filter (#220)."""

from __future__ import annotations

import pytest
from browsers import expect
from test_relations_touch import _rows

from crowsnest import relations as R
from crowsnest.relations_page import render_relations_page

COUNTS = {"needs": 14, "working": 4, "closable": 6, "quiet": 6}  # what `_rows` holds


@pytest.fixture
def opened(browser, tmp_path):
    """The page at an address: ``opened("#lens=map", rows=…, width=…)``."""
    contexts, errors = [], []

    def open_(address, *, rows=None, width=390, height=844):
        doc = R.relations(rows or _rows(), as_of="2026-01-01T12:00:00+00:00")
        target = tmp_path / "relations.html"
        target.write_text(render_relations_page(doc, entry="hybrid"), encoding="utf-8")
        phone = width < 600
        context = browser.new_context(
            viewport={"width": width, "height": height}, is_mobile=phone, has_touch=phone
        )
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


def part(page, state):
    return page.locator(f'#strip [data-only="{state}"]')


def chosen(page):
    return page.locator('#strip [aria-pressed="true"]').evaluate_all(
        "all => all.map(b => b.dataset.only)"
    )


def on_the_map(page):
    """The states of the sessions the map draws, and of those it does not fade."""
    return page.evaluate(
        """() => {
          const all = document.getElementById('cy')._cyreg.cy.nodes('[type="session"]');
          const states = (some) => [...new Set(some.map(n => n.data('cls')))].sort();
          return [states(all), states(all.filter(n => !n.hasClass('off')))];
        }"""
    )


def settled(page):
    """Where the map is looked at from, once it has stood still for half a second."""
    eye = "() => { const d = document.getElementById('cy').dataset; return [d.zoom, d.pan]; }"
    last, still = page.evaluate(eye), 0
    for _ in range(100):
        page.wait_for_timeout(100)
        now = page.evaluate(eye)
        still = still + 1 if now == last else 0
        last = now
        if still == 5:
            return last
    raise AssertionError("the map never stands still")


def board(page):
    """The sessions the board's cards say they hold, by their states, and how many rows."""
    return page.locator("#board .card-dots").all_inner_texts(), page.locator(
        "#board .card .row"
    ).count()


def test_the_strip_counts_each_live_session_once(opened):
    gone = {"session_id": "s99", "label": "gone", "status": "exited", "cwd": "/w/place0"}
    page = opened("#lens=map", rows=[*_rows(), gone])
    said = page.locator("#strip [data-only]").evaluate_all(
        "all => all.map(b => [b.dataset.only, b.textContent])"
    )
    assert dict(said) == {
        "needs": "14 need you",
        "working": "4 working",
        "closable": "6 can be closed",
        "quiet": "6 quiet",
    }
    wide = page.locator("#strip [data-part]").evaluate_all(
        "all => all.map(p => [p.dataset.part, p.getBoundingClientRect().width])"
    )
    one = dict(wide)["needs"] / COUNTS["needs"]
    assert all(abs(w / one - COUNTS[c]) < 0.2 for c, w in wide), wide
    # the sentence above does not say the same three counts again
    assert "quiet" not in page.locator("#sentence").inner_text()


@pytest.mark.parametrize("width", [390, 320])
def test_its_parts_are_on_one_row_of_a_phone(opened, width):
    page = opened("#lens=map", width=width)
    tops = page.locator("#strip [data-only]").evaluate_all(
        "all => all.map(b => b.getBoundingClientRect().top)"
    )
    assert len(tops) == 4 and len(set(tops)) == 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_a_part_fades_the_others_on_the_overview_and_moves_nothing(opened):
    page = opened("#lens=map")
    where = "() => document.getElementById('cy')._cyreg.cy.nodes('[type=\"session\"]').map(n => [n.id(), n.position()])"
    before = page.evaluate(where)
    part(page, "working").tap()
    assert chosen(page) == ["working"]
    assert on_the_map(page) == [sorted(COUNTS), ["working"]]
    assert page.evaluate(where) == before
    part(page, "working").tap()  # again: all
    assert chosen(page) == [] and on_the_map(page) == [sorted(COUNTS)] * 2


def test_a_part_leaves_the_map_where_it_was_moved_to(opened):
    page = opened("#lens=map", width=1280, height=760)
    drawn = settled(page)
    page.locator("#zoom-in").click()
    before = settled(page)
    assert before != drawn
    part(page, "working").click()
    assert settled(page) == before and on_the_map(page)[1] == ["working"]


@pytest.mark.parametrize("show", ["key", "more", "all"])
def test_a_part_draws_its_sessions_alone_in_the_other_views(opened, show):
    page = opened(f"#lens=map&view=places&show={show}")
    assert len(on_the_map(page)[0]) > 1
    part(page, "closable").tap()
    assert on_the_map(page) == [["closable"], ["closable"]]
    left = page.locator("#rest [data-cls]:visible").evaluate_all(
        "all => all.map(r => r.dataset.cls)"
    )
    assert set(left) <= {"closable"}


def test_the_board_holds_its_sessions_alone_with_their_rows_in_sight(opened):
    page = opened("#lens=board")
    part(page, "closable").tap()
    said, rows = board(page)
    assert rows == 6 and all(text.endswith("can be closed") for text in said)
    expect(page.locator("#board .card .row").first).to_be_visible()
    part(page, "closable").tap()
    assert board(page)[1] == sum(COUNTS.values())


def test_the_choice_goes_with_the_address_and_from_map_to_board(opened):
    page = opened("#lens=map")
    part(page, "quiet").tap()
    page.get_by_role("group", name="Map or board").get_by_text("Board").tap()
    assert chosen(page) == ["quiet"] and board(page)[1] == 6
    page.reload()
    expect(page.locator("#board .card").first).to_be_visible()
    assert chosen(page) == ["quiet"] and board(page)[1] == 6
    page.evaluate("location.hash = '#lens=board'")
    expect(page.locator("#board .card .row")).to_have_count(sum(COUNTS.values()))
    assert chosen(page) == []
    page.go_back()
    expect(page.locator("#board .card .row")).to_have_count(6)
    assert chosen(page) == ["quiet"]


@pytest.mark.parametrize("state", ["working", "gone", "nonsense", "toString"])
def test_a_state_nobody_is_in_is_no_filter(opened, state):
    rows = [row for row in _rows() if row["status"] != "busy"]
    page = opened(f"#lens=board&only={state}", rows=rows)
    assert chosen(page) == [] and board(page)[1] == len(rows)
    assert part(page, "working").count() == 0
    assert "only=" not in page.evaluate("location.hash")


def test_the_key_pressed_keeps_the_keyboard(opened):
    page = opened("#lens=board", width=1280, height=760)
    part(page, "quiet").focus()
    page.keyboard.press("Enter")
    assert chosen(page) == ["quiet"]
    assert page.evaluate("document.activeElement.dataset.only") == "quiet"


def test_the_opened_map_shows_the_strip_only_while_it_filters(opened):
    page = opened("#lens=map")
    page.locator("#explore").tap()
    expect(page.locator("#explore-close")).to_be_visible()
    expect(page.locator("#strip")).to_be_hidden()
    page.locator("#explore-close").tap()
    part(page, "working").tap()
    page.locator("#explore").tap()
    expect(page.locator("#strip")).to_be_visible()
    part(page, "working").tap()
    expect(page.locator("#strip")).to_be_hidden()
    page.locator("#explore-close").tap()
    expect(page.locator("#strip")).to_be_visible()
    assert chosen(page) == [] and on_the_map(page)[1] == sorted(COUNTS)


def test_there_is_no_strip_where_no_session_lives(opened):
    gone = {"session_id": "s1", "label": "gone", "status": "exited", "cwd": "/w/place0"}
    page = opened("#lens=map", rows=[gone])
    expect(page.locator("#strip")).to_be_hidden()
