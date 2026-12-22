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

    def open_(address, *, rows=None, width=390, height=844, **more):
        doc = R.relations(rows or _rows(), as_of="2026-01-01T12:00:00+00:00", **more)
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


@pytest.mark.parametrize("width", [390, 360, 320])
def test_the_opened_map_shows_a_filter_as_one_chip(opened, width):
    """It has no room for the strip; and Close stays where it is, so a second tap where the
    filter was cleared never closes the map."""
    page = opened("#lens=map", width=width)
    chip, shut = page.locator("#only-chip"), page.locator("#explore-close")
    page.locator("#explore").tap()
    expect(shut).to_be_visible()
    expect(page.locator("#strip")).to_be_hidden()
    expect(chip).to_be_hidden()
    place = shut.bounding_box()
    shut.tap()
    part(page, "needs").tap()
    expect(chip).to_be_hidden()  # the strip says it here
    page.locator("#explore").tap()
    expect(
        page.get_by_role("button", name="Only the 14 that need you: show all")
    ).to_be_visible()
    expect(page.locator("#strip")).to_be_hidden()
    assert shut.bounding_box() == place
    views, own = page.locator("#views").bounding_box(), chip.bounding_box()
    assert (
        views["y"] == own["y"] and views["width"] > 150
    )  # one row, still a row of views
    chip.tap()
    expect(chip).to_be_hidden()
    assert shut.bounding_box() == place and on_the_map(page)[1] == sorted(COUNTS)
    shut.tap()
    expect(page.locator("#strip")).to_be_visible()
    assert chosen(page) == []


def test_the_chosen_part_carries_the_way_out(opened):
    page = opened("#lens=map")
    crosses = page.locator("#strip .strip-part svg:visible")
    assert crosses.count() == 0
    part(page, "quiet").tap()
    assert crosses.count() == 1 and part(page, "quiet").locator("svg").is_visible()


def test_a_filtered_board_ends_with_the_way_out(opened):
    page = opened("#lens=board")
    assert page.get_by_role("button", name="Show all").count() == 0
    part(page, "closable").tap()
    end = page.locator("#board .only-end")
    assert end.inner_text().startswith("Only the 6 that can be closed.")
    end.get_by_role("button", name="Show all").tap()
    assert chosen(page) == [] and board(page)[1] == sum(COUNTS.values())
    assert page.evaluate("[scrollY, document.activeElement.dataset.only]") == [
        0,
        "closable",
    ]


def test_the_group_names_count_the_chosen_state(opened):
    page = opened("#lens=map")
    names = "() => document.getElementById('cy')._cyreg.cy.nodes('[type=\"box\"]').map(n => n.data('label')).sort()"
    before = page.evaluate(names)
    assert before[0] == "place0 \u00b7 3"
    part(page, "closable").tap()
    assert sum(int(name.split(" \u00b7 ")[1]) for name in page.evaluate(names)) == 6
    part(page, "closable").tap()
    assert page.evaluate(names) == before


def _linked(rows):
    """Four of the sessions started by each of the first ones, and a few that talk."""
    for i in range(1, 29):
        yield R.link(
            "spawned", f"session:s{(i - 1) // 4}", f"session:s{i}", confidence="recorded"
        )
        if i % 2:
            yield R.link("messaged", f"session:s{i}", f"session:s{(i * 7) % 30}")


@pytest.mark.parametrize(
    "view, state, said",
    [
        ("family", "quiet", "1 of the 6 quiet has no family."),
        ("talk", "closable", "3 of the 6 that can be closed have no message."),
    ],
)
def test_family_and_talk_light_the_chosen_and_count_the_rest(opened, view, state, said):
    sources = (R.from_sessions, R.from_verdicts, _linked)
    page = opened(f"#lens=map&view={view}", sources=sources)
    part(page, state).tap()
    assert page.locator("#view-note").inner_text() == said
    lit = page.evaluate(
        "() => document.getElementById('cy')._cyreg.cy.nodes('[type=\"session\"]').filter(n => !n.hasClass('off')).length"
    )
    assert lit == COUNTS[state] - int(said.split()[0])  # none left inside a bundle
    assert on_the_map(page)[1] == [state] and len(on_the_map(page)[0]) > 1
    part(page, state).tap()
    expect(page.locator("#view-note")).to_be_hidden()


def test_a_layer_ticked_on_the_overview_draws_the_free_view(opened):
    """It threw since the view it was built on went away (#612), and drew nothing."""
    page = opened("#lens=map")
    page.locator("#layers-open").tap()
    page.locator("#layers input[type=checkbox]").first.check()
    page.locator("#layers-close").tap()
    assert "view=free" in page.evaluate("location.hash")
    assert "needs" in on_the_map(page)[0]
    part(page, "quiet").tap()
    assert on_the_map(page) == [["quiet"], ["quiet"]]


@pytest.mark.parametrize("beside", ["", "&sel=session:s0"])  # the details pane open
@pytest.mark.parametrize("width", [960, 1024, 1100, 1201, 1280])
def test_a_wide_window_holds_the_strip_in_one_row(opened, width, beside):
    page = opened(f"#lens=map{beside}", width=width, height=760)
    assert page.locator("#sheet").is_visible() == bool(beside)
    part(page, "closable").click()
    row = page.locator("#strip > *").evaluate_all(
        "all => all.map(e => { const b = e.getBoundingClientRect(); return [b.top + b.height / 2, b.right, b.width]; })"
    )
    middles = [middle for middle, _, _ in row]
    assert len(row) == 5 and max(middles) - min(middles) < 2
    assert all(right <= width and wide > 30 for _, right, wide in row)


def test_where_all_are_in_one_state_there_is_nothing_to_choose(opened):
    rows = [row for row in _rows() if row["status"] == "busy"]
    page = opened("#lens=map&only=working", rows=rows)
    assert page.locator("#strip").inner_text().split() == ["4", "working"]
    assert page.locator("#strip button, #strip .strip-bar").count() == 0
    assert "only=" not in page.evaluate("location.hash")


def test_there_is_no_strip_where_no_session_lives(opened):
    gone = {"session_id": "s1", "label": "gone", "status": "exited", "cwd": "/w/place0"}
    page = opened("#lens=map", rows=[gone])
    expect(page.locator("#strip")).to_be_hidden()


# returns nothing: `emit` gives the graph back, and copying that out takes gigabytes
TAP = "id => { document.getElementById('cy')._cyreg.cy.getElementById(id).emit('tap'); }"
LINKED = (R.from_sessions, R.from_verdicts, _linked)


@pytest.mark.parametrize("lens", ["map", "board"])
@pytest.mark.parametrize("start, after", [("", ["quiet"]), ("&only=quiet", [])])
def test_closing_the_details_keeps_what_was_chosen_beside_them(
    opened, lens, start, after
):
    page = opened(f"#lens={lens}{start}", width=1280, height=760)
    if lens == "map":
        page.evaluate(TAP, "session:s0")
    else:
        if not start:
            page.locator("#board summary").first.click()
        page.locator("#board .card .row").first.click()
    expect(page.locator("#sheet")).to_be_visible()
    part(page, "quiet").click()
    assert chosen(page) == after
    page.locator("#sheet-close").click()
    expect(page.locator("#sheet")).to_be_hidden()
    assert chosen(page) == after
    assert ("only=" in page.evaluate("location.hash")) == bool(after)


def beside(page, name="s0"):
    page.evaluate(TAP, f"session:{name}")
    expect(page.locator("#sheet")).to_be_visible()


def closed(page, how="x"):
    page.locator("#sheet-close").click() if how == "x" else page.go_back()
    expect(page.locator("#sheet")).to_be_hidden()


def forward(page):
    page.go_forward()
    expect(page.locator("#sheet")).to_be_visible()


@pytest.mark.parametrize("address", ["#lens=map&view=places", "#lens=map"])
def test_an_address_followed_beside_the_details_brings_its_own_choice(opened, address):
    page = opened("#lens=map", width=1280, height=760)
    beside(page)
    part(page, "quiet").click()
    page.evaluate("to => { location.hash = to; }", address)
    expect(page.locator("#sheet")).to_be_hidden()
    assert chosen(page) == []
    beside(page)  # and a pane over what was followed is a pane like any other
    part(page, "working").click()
    closed(page)
    assert chosen(page) == ["working"]


@pytest.mark.parametrize("how", ["x", "back"])
def test_the_details_opened_again_by_forward_are_a_pane_again(opened, how):
    page = opened("#lens=map", width=1280, height=760)
    beside(page)
    part(page, "quiet").click()
    closed(page, how)
    forward(page)
    assert chosen(page) == ["quiet"]
    part(page, "quiet").click()  # cleared beside them, the second time
    closed(page, how)
    assert chosen(page) == []


def test_what_is_cleared_on_the_map_is_not_brought_back_by_the_details(opened):
    page = opened("#lens=map&view=all&show=key", width=1280, height=760)
    beside(page)
    part(page, "quiet").click()
    closed(page)
    part(page, "quiet").click()
    forward(page)
    closed(page, "back")
    assert chosen(page) == []


@pytest.mark.parametrize("cleared_there", [False, True])
def test_back_from_another_place_gives_the_map_its_own_filter(opened, cleared_there):
    page = opened("#lens=map&only=quiet", width=1280, height=760)
    page.locator("#brief .onward .all").first.click()
    expect(page.locator("#strip")).to_be_hidden()
    if cleared_there:
        page.locator("#lenses .pick", has_text="Sessions").click()
        part(page, "quiet").click()
        assert chosen(page) == []
    else:
        page.go_back()
        assert chosen(page) == ["quiet"]
        page.go_forward()
        expect(page.locator("#strip")).to_be_hidden()
    page.go_back()
    expect(page.locator("#strip")).to_be_visible()
    assert chosen(page) == ["quiet"] and "only=quiet" in page.evaluate("location.hash")


@pytest.mark.parametrize("between", ["reload", "inbox"])
def test_a_choice_beside_the_details_outlives_a_reload_and_another_place(opened, between):
    page = opened("#lens=map", width=1280, height=760)
    beside(page)
    part(page, "quiet").click()
    if between == "reload":
        page.reload()
    else:
        page.locator("#brief .onward .all").first.click()
        expect(page.locator("#strip")).to_be_hidden()
        page.go_back()
    expect(page.locator("#sheet")).to_be_visible()
    closed(page, "back")
    assert chosen(page) == ["quiet"]


@pytest.mark.parametrize("again", [False, True])
def test_a_part_tapped_beside_the_details_leaves_focus_for_good(opened, again):
    page = opened("#lens=map", width=1280, height=760, sources=LINKED)
    beside(page)
    page.locator("#sheet .btn", has_text="Focus here").click()
    expect(page.locator("#views")).to_contain_text("Focus on")
    beside(page, "s1")
    part(page, "working").click()
    if again:  # Focus once more, over them: closing it is not closing them
        page.locator("#sheet .btn", has_text="Focus here").click()
        expect(page.locator("#views")).to_contain_text("Focus on")
        page.go_back()
        expect(page.locator("#sheet")).to_be_visible()
    closed(page)
    expect(page.locator("#views")).not_to_contain_text("Focus on")
    assert chosen(page) == ["working"]
    assert "focus=" not in page.evaluate("location.hash")


def test_the_details_closed_over_focus_give_focus_back(opened):
    page = opened("#lens=map", width=1280, height=760, sources=LINKED)
    beside(page)
    page.locator("#sheet .btn", has_text="Focus here").click()
    beside(page, "s1")
    closed(page)
    expect(page.locator("#views")).to_contain_text("Focus on")


def test_a_place_gone_forward_to_has_its_own_filter(opened):
    page = opened("#lens=map", width=1280, height=760)
    beside(page)
    page.locator("#brief .onward .all").first.click()
    page.locator("#lenses .pick", has_text="Sessions").click()
    part(page, "quiet").click()
    page.go_back()
    expect(page.locator("#sheet")).to_be_visible()
    part(page, "working").click()
    page.go_forward()
    expect(part(page, "quiet")).to_have_attribute("aria-pressed", "true")
    closed(page)  # the details are part of that place: closing them stays there
    expect(page.locator("#strip")).to_be_visible()
    assert chosen(page) == ["quiet"]


def in_inbox(page):
    page.locator("#brief .onward .all").first.click()
    expect(page.locator("#strip")).to_be_hidden()


def in_sessions(page):
    page.locator("#lenses .pick", has_text="Sessions").click()
    expect(page.locator("#strip")).to_be_visible()


def test_an_ask_read_in_the_inbox_leaves_the_maps_filter_alone(opened):
    page = opened("#lens=map&view=all&show=key", width=1280, height=760)
    part(page, "quiet").click()
    page.locator("#lenses .pick", has_text="Inbox").click()
    page.locator("#asks .row").first.click()
    expect(page.locator("#sheet")).to_be_visible()
    closed(page)
    in_sessions(page)
    assert chosen(page) == ["quiet"]


def test_what_shows_over_a_place_closes_there(opened):
    """The details, or Focus, opened before the place: closing them is no way back."""
    page = opened("#lens=map", width=1280, height=760)
    beside(page)
    in_inbox(page)
    closed(page)
    expect(page.locator("#strip")).to_be_hidden()  # still the Inbox
    in_sessions(page)
    beside(page)
    page.locator("#sheet .btn", has_text="Focus here").click()
    in_inbox(page)
    in_sessions(page)
    page.locator("#views .pick").first.click()
    expect(page.locator("#views")).not_to_contain_text("Focus on")
    expect(page.locator("#strip")).to_be_visible()


def test_the_opened_map_closed_by_its_button_keeps_the_filter(opened):
    page = opened("#lens=map")
    part(page, "quiet").tap()
    page.locator("#explore").tap()
    page.locator("#explore-close").tap()
    expect(page.locator("#strip")).to_be_visible()
    assert chosen(page) == ["quiet"]


def test_details_opened_by_forward_close_by_going_back(opened):
    page = opened("#lens=map", width=1280, height=760)
    beside(page)
    closed(page)
    forward(page)
    closed(page)
    page.go_forward()  # so there is still something to go forward to
    expect(page.locator("#sheet")).to_be_visible()


def test_a_part_tapped_in_focus_is_kept_on_back(opened):
    page = opened("#lens=map", width=1280, height=760, sources=LINKED)
    beside(page)
    page.locator("#sheet .btn", has_text="Focus here").click()
    expect(page.locator("#views")).to_contain_text("Focus on")
    part(page, "working").click()
    page.go_back()
    expect(page.locator("#sheet")).to_be_visible()
    assert chosen(page) == ["working"]


def test_a_part_tapped_beside_search_is_kept_and_focus_stays_left(opened):
    page = opened("#lens=map", width=1280, height=760, sources=LINKED)
    beside(page)
    page.locator("#sheet .btn", has_text="Focus here").click()
    expect(page.locator("#views")).to_contain_text("Focus on")
    page.locator("#find-open").click()
    page.locator("#find-q").fill("session-1")
    page.locator("#find-list .find-row, #find-list button").first.click()
    expect(page.locator("#sheet")).to_be_visible()
    part(page, "working").click()
    closed(page)
    expect(page.locator("#finder")).to_be_visible()
    page.go_back()
    expect(page.locator("#finder")).to_be_hidden()
    expect(page.locator("#views")).not_to_contain_text("Focus on")
    assert chosen(page) == ["working"]


def test_leaving_one_focus_leaves_no_other(opened):
    """Focus on one session, and from there on another: a part tapped ends the second."""
    page = opened("#lens=map", width=1280, height=760, sources=LINKED)
    for name in ("s0", "s1"):
        beside(page, name)
        page.locator("#sheet .btn", has_text="Focus here").click()
        expect(page.locator("#views")).to_contain_text("Focus on")
    beside(page)
    part(page, "working").click()
    closed(page)
    expect(page.locator("#views")).not_to_contain_text("Focus on")
    page.go_back()  # the details the second was opened from, over the first
    expect(page.locator("#sheet")).to_be_visible()
    expect(page.locator("#views")).to_contain_text("Focus on")
    page.go_back()
    expect(page.locator("#sheet")).to_be_hidden()
    expect(page.locator("#views")).to_contain_text("Focus on")


@pytest.mark.parametrize("cleared", [False, True])
def test_a_reload_in_the_inbox_keeps_the_maps_filter(opened, cleared):
    page = opened("#lens=map", width=1280, height=760)
    part(page, "quiet").click()
    beside(page)
    if cleared:
        part(page, "quiet").click()
    page.locator("#lenses .pick", has_text="Inbox").click()
    page.reload()
    page.go_back()
    expect(page.locator("#strip")).to_be_visible()
    assert chosen(page) == ([] if cleared else ["quiet"])


def test_a_reload_beside_an_ask_keeps_the_maps_filter(opened):
    page = opened("#lens=map", width=1280, height=760)
    part(page, "quiet").click()
    page.locator("#lenses .pick", has_text="Inbox").click()
    page.locator("#asks .row").first.click()
    expect(page.locator("#sheet")).to_be_visible()
    page.reload()
    closed(page)
    in_sessions(page)
    assert chosen(page) == ["quiet"]


def test_two_steps_back_to_the_inbox_keep_the_maps_filter(opened):
    page = opened("#lens=map", width=1280, height=760)
    part(page, "quiet").click()
    beside(page)
    page.locator("#lenses .pick", has_text="Inbox").click()
    in_the_inbox = page.evaluate("location.hash")
    page.evaluate("location.hash = '#lens=map&view=places'")
    expect(page.locator("#strip")).to_be_visible()
    beside(page)
    page.evaluate("history.go(-2)")
    page.wait_for_function("h => location.hash === h", arg=in_the_inbox)
    page.go_back()
    expect(page.locator("#strip")).to_be_visible()
    assert chosen(page) == ["quiet"]


def test_a_place_picked_from_search_over_the_opened_map_stays(opened):
    page = opened("#lens=map")
    page.locator("#explore").tap()
    page.keyboard.press("/")
    page.locator("#find-q").fill("inbox")
    page.locator("#find-list .find-row").first.tap()
    expect(page.locator("#finder")).to_be_hidden()
    assert "lens=inbox" in page.evaluate("location.hash")
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    assert "lens=inbox" in page.evaluate("location.hash")


def test_back_from_an_address_followed_is_no_pane_closing(opened):
    page = opened("#lens=map", width=1280, height=760)
    beside(page)
    page.evaluate("location.hash = '#lens=map&view=places'")
    expect(page.locator("#sheet")).to_be_hidden()
    beside(page)
    part(page, "quiet").click()
    page.evaluate("history.go(-3)")  # over the place followed, to where the page began
    expect(page.locator("#sheet")).to_be_hidden()
    page.wait_for_function("!location.hash.includes('places')")
    assert chosen(page) == []


@pytest.mark.parametrize("state", ["'x'", "[1]", "{at: 'z', pane: true}"])
def test_a_first_entry_with_somebody_elses_state_is_a_place_like_any(opened, state):
    page = opened("#lens=map", width=1280, height=760)
    page.evaluate(f"history.replaceState({state}, '')")
    page.reload()
    beside(page)
    part(page, "quiet").click()
    closed(page)
    assert chosen(page) == ["quiet"]


def test_the_state_chosen_before_focus_can_be_asked_for_from_it(opened):
    page = opened("#lens=map&only=quiet", width=1280, height=760, sources=LINKED)
    beside(page)
    page.locator("#sheet .btn", has_text="Focus here").click()
    expect(page.locator("#views")).to_contain_text("Focus on")
    part(page, "quiet").click()  # not pressed there, so this does not clear it
    assert chosen(page) == ["quiet"]
    assert on_the_map(page) == [sorted(COUNTS), ["quiet"]]


def test_a_filter_cleared_on_the_opened_map_stays_cleared_on_back(opened):
    """Also from a node's details over it: two panes, closed one after the other."""
    page = opened("#lens=map")
    part(page, "needs").tap()
    page.locator("#explore").tap()
    page.evaluate(TAP, "session:s0")
    expect(page.locator("#sheet")).to_be_visible()
    page.go_back()
    expect(page.locator("#sheet")).to_be_hidden()
    page.locator("#only-chip").tap()
    page.go_back()
    expect(page.locator("#strip")).to_be_visible()
    assert chosen(page) == []


def test_around_one_session_every_state_is_drawn(opened):
    page = opened("#lens=map&only=quiet", sources=LINKED)
    page.locator("#lenses .pick", has_text="Inbox").tap()
    assert "only=" not in page.evaluate("location.hash")
    assert (
        "4 working, 6 can be closed, 6 quiet." in page.locator("#sentence").inner_text()
    )
    page.locator("#asks .row").first.tap()
    page.locator("#sheet .btn", has_text="Focus here").tap()
    expect(page.locator("#views")).to_contain_text("Focus on")
    drawn, lit = on_the_map(page)
    assert drawn == lit and "needs" in lit
    assert chosen(page) == []
    part(page, "working").tap()  # asked of every session again
    assert chosen(page) == ["working"] and on_the_map(page) == [
        sorted(COUNTS),
        ["working"],
    ]
    assert page.evaluate("document.activeElement.dataset.only") == "working"
    assert "focus=" not in page.evaluate("location.hash")


@pytest.mark.parametrize("view", ["places", "free"])
def test_a_session_picked_outside_the_filter_is_drawn(opened, view):
    page = opened(f"#lens=map&view={view}&only=quiet&sel=session:s0", width=1280)
    node = page.evaluate(
        """() => {
          const n = document.getElementById('cy')._cyreg.cy.getElementById('session:s0');
          return [n.length, n.hasClass('off'), n.style('text-opacity')];
        }"""
    )
    assert node == [1, True, "1"]


def test_what_is_faded_takes_its_bundles_and_lines_with_it(opened):
    page = opened("#lens=map&view=family&show=key", sources=LINKED)
    part(page, "quiet").tap()
    faded = page.evaluate(
        """() => {
          const cy = document.getElementById('cy')._cyreg.cy, off = (n) => n.hasClass('off');
          const bundles = cy.nodes('[type="bundle"]'), ends = (e) => off(e.source()) || off(e.target());
          return [bundles.length, bundles.filter(off).length,
                  cy.edges().filter(e => ends(e) !== off(e)).length, cy.edges().filter(off).length];
        }"""
    )
    assert faded[0] == faded[1] > 0 and faded[2] == 0 < faded[3], faded


def test_the_free_view_has_a_row_for_what_it_does_not_draw(opened):
    page = opened("#lens=map&view=free")
    drawn = page.evaluate(
        "document.getElementById('cy')._cyreg.cy.nodes('[type=\"session\"]').length"
    )
    rows = page.locator("#rest .restb").all_inner_texts()
    assert drawn < 30 and drawn + sum(int(row.split()[0]) for row in rows) == 30
    part(page, "quiet").tap()
    assert on_the_map(page)[0] == ["quiet"]
