"""Search on the relations page: one box over everything the page holds.

The failure this pins: an assistant could give its person an item's text, time and id,
and none of the three led to the item, because the page had no way to look anything up.

A real browser at phone width (the search control, the keyboard's focus, Back) against the
made-up store of the approvals tests. Skipped where Playwright or its Chromium is missing.
"""

# ruff: noqa: F811  (the fixtures imported below are used by name)
from __future__ import annotations

import pytest
from test_relations_approvals import (  # noqa: F401  (the fixtures are used by name)
    ORIGIN,
    PHONE,
    TARGET,
    browser,
    expect,
    held,
    lens_is,
    served,
)

sync_api = pytest.importorskip("playwright.sync_api")

HERE = "20260101T111400Z-3f9a1c2e"


def rows(page):
    return page.locator("#find-list .find-row")


def open_search(page):
    page.locator("#find-open").tap()
    expect(page.locator("#finder")).to_be_visible()


def type_(page, text):
    page.locator("#find-q").fill(text)


def test_the_search_control_is_always_in_the_bar_and_one_tap_puts_the_cursor_in_the_field(
    served,
):
    served.store.docs[HERE] = held()
    page = served()
    button = page.locator("#find-open")
    box = button.bounding_box()
    assert box["width"] >= TARGET and box["height"] >= TARGET
    assert box["x"] + box["width"] <= PHONE["width"]
    assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    open_search(page)
    # the field has the cursor from the tap itself, and is large enough not to zoom a phone
    assert page.evaluate("document.activeElement.id") == "find-q"
    assert (
        page.evaluate("parseFloat(getComputedStyle(document.activeElement).fontSize)")
        >= 16
    )
    # nothing typed: what must not be missed is first, then what waits, then where to go
    heads = page.locator("#find-list h3").all_inner_texts()
    assert heads[0].upper().startswith("APPROVALS") and "NEEDS YOU" in heads[1].upper()
    assert "GO TO" in heads[-1].upper()
    assert "Message to parser" in rows(page).first.inner_text()
    # Back closes the box and leaves the page where it was
    page.go_back()
    expect(page.locator("#finder")).to_be_hidden()
    lens_is(page, "map")


def test_words_find_items_of_every_kind_grouped_and_capped(served):
    page = served()
    open_search(page)
    type_(page, "session")
    # eight sessions: four ask something, four work; each group shows three and says how many
    heads = page.locator("#find-list h3").all_inner_texts()
    # (and the page's own Sessions, and the other page named "Every session", are places to go to)
    assert [h.split("\n")[0].upper() for h in heads] == ["ASKS", "SESSIONS", "GO TO"]
    assert page.locator("#find-list .to-all").all_inner_texts() == [
        "Show all 4",
        "Show all 4",
    ]
    expect(rows(page)).to_have_count(8)
    # the group's count is its chip: choosing it lists that kind alone
    page.locator("#find-list .to-all").first.tap()
    expect(rows(page)).to_have_count(4)
    assert (
        page.locator("#find-chips .pick[aria-pressed='true']")
        .inner_text()
        .startswith("Asks")
    )
    # Enter guesses nothing when several match: the box stays, the keyboard leaves
    page.locator("#find-q").press("Enter")
    expect(page.locator("#finder")).to_be_visible()
    assert page.evaluate("document.activeElement.id") != "find-q"
    # opening one and coming back returns to the list as it was: the same kind, the same rows
    rows(page).first.tap()
    expect(page.locator("#sheet")).to_be_visible()
    expect(page.locator("#finder")).to_be_hidden()
    page.go_back()
    expect(page.locator("#finder")).to_be_visible()
    expect(page.locator("#sheet")).to_be_hidden()
    expect(rows(page)).to_have_count(4)
    pressed = page.locator("#find-chips .pick[aria-pressed='true']")
    assert pressed.inner_text().startswith("Asks")
    assert page.locator("#find-q").input_value() == "session"
    # a name hit comes before a body hit, and what waits before what does not
    type_(page, "place1")
    first = rows(page).first.inner_text()
    assert "place1" in first
    # nothing matches: said, never an empty list
    type_(page, "zzzz-nothing")
    expect(page.locator("#find-list .find-none")).to_contain_text(
        "Nothing on this page matches"
    )


def test_the_start_of_an_id_goes_to_that_item_and_enter_opens_it(served):
    served.store.docs[HERE] = held()
    served.store.docs["20260101T112200Z-b71c0d2e"] = held("Second.", session="other")
    page = served()
    open_search(page)
    type_(page, "3f9a")  # the short id a person was told
    expect(rows(page).first).to_contain_text("Go to")
    expect(rows(page).first).to_contain_text("Message to parser")
    page.locator("#find-q").press("Enter")
    lens_is(page, "approvals")
    expect(page.locator(f"[id='approval-{HERE}']")).to_be_visible()
    expect(page.locator("#finder")).to_be_hidden()
    # Back returns to the list, with what was typed
    page.go_back()
    expect(page.locator("#finder")).to_be_visible()
    assert page.locator("#find-q").input_value() == "3f9a"
    # the text of a message finds it too
    type_(page, "second")
    expect(rows(page).first).to_contain_text("Message to other")
    # one more Back leaves the box, not the page
    page.go_back()
    expect(page.locator("#finder")).to_be_hidden()
    assert page.url.startswith(ORIGIN)


def test_a_time_term_becomes_a_chip_that_says_what_it_meant(served):
    served.store.docs[HERE] = held(
        approval={
            "state": "pending",
            "asked_at": "2020-01-01T00:00:00Z",
            "expires_at": "2099-01-01T00:00:00Z",
        }
    )
    page = served()
    open_search(page)
    type_(page, "message 2h")
    chip = page.locator("#find-chips .pick").first
    expect(chip).to_contain_text("last 2 hours")
    # asked years ago: not in the last two hours
    expect(page.locator("#find-list .find-none")).to_contain_text("from last 2 hours")
    # removing the chip removes the term from what is typed: one state, two ways in
    chip.tap()
    assert page.locator("#find-q").input_value() == "message"
    expect(rows(page).first).to_contain_text("Message to parser")


def test_a_result_opens_what_it_names_and_the_keys_open_the_box_on_a_wide_window(
    served,
):
    page = served()
    page.set_viewport_size({"width": 1280, "height": 800})
    page.keyboard.press("/")
    expect(page.locator("#finder")).to_be_visible()
    assert page.evaluate("document.activeElement.id") == "find-q"
    page.keyboard.type("session-5")
    rows(page).first.click()
    # a session opens its details, and the box is gone
    expect(page.locator("#sheet")).to_be_visible()
    expect(page.locator("#sheet h3")).to_contain_text("session-5")
    expect(page.locator("#finder")).to_be_hidden()
    # closing the details returns to the list as it was; the key puts the cursor back in it
    page.keyboard.press("Escape")
    expect(page.locator("#finder")).to_be_visible()
    assert page.locator("#find-q").input_value() == "session-5"
    page.keyboard.press("Control+k")
    assert page.evaluate("document.activeElement.id") == "find-q"
    page.keyboard.type("inbox")  # the old words were selected: typing replaces them
    expect(rows(page).first).to_contain_text("Inbox")
    page.keyboard.press("Enter")
    lens_is(page, "inbox")
    # nothing stays open over what was found, and storage holding something else breaks nothing
    expect(page.locator("#sheet")).to_be_hidden()
    page.evaluate("sessionStorage.setItem('crowsnest:relations:found', '{}')")
    page.keyboard.press("Control+k")
    expect(page.locator("#find-list h3").first).to_be_visible()
    page.keyboard.press("Escape")
    # typing a slash into the field is typing, not a command
    page.keyboard.press("Control+k")
    page.keyboard.type("a/b")
    assert page.locator("#find-q").input_value() == "a/b"
    page.keyboard.press("Escape")
    expect(page.locator("#finder")).to_be_hidden()


def test_the_bar_s_places_are_found_by_their_names_and_sessions_by_map_and_board(served):
    """#612 review: search taught the old lenses (Map, Board) and could not find Sessions."""
    page = served()
    open_search(page)
    goes = page.locator("#find-list .find-row", has_text="on this page")
    assert [t.split("\n")[0] for t in goes.all_inner_texts()][-2:] == [
        "Inbox",
        "Sessions",
    ]
    for words in ("sessions", "board"):
        type_(page, words)
        expect(rows(page).first).to_contain_text("Sessions")
    page.locator("#find-q").press("Enter")
    lens_is(page, "map")  # the form last used, which is the map on a fresh page
