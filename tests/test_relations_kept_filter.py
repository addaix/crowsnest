"""The map's filter while one is in the Inbox: it waits there, and its address says it (#789)."""

from __future__ import annotations

import pytest
from browsers import expect
from test_relations_strip import (  # noqa: F401
    LINKED,
    beside,
    chosen,
    closed,
    in_inbox,
    in_sessions,
    on_the_map,
    opened,
    part,
)
from test_relations_touch import _rows

WIDE = {"width": 1280, "height": 760}


def ask(page):
    """The details of an ask, opened in the Inbox."""
    page.locator("#asks .row").first.click()
    expect(page.locator("#sheet")).to_be_visible()


def there(page, *, inbox):
    (expect(page.locator("#strip")).to_be_hidden if inbox else expect(page.locator("#strip")).to_be_visible)()  # fmt: skip


def test_a_reload_in_the_inbox_keeps_the_maps_filter(opened):  # noqa: F811
    page = opened("#lens=map", **WIDE)
    part(page, "quiet").click()
    in_inbox(page)
    page.reload()
    there(page, inbox=True)
    in_sessions(page)
    assert chosen(page) == ["quiet"]


@pytest.mark.parametrize("how", ["reload", "two steps back"])
def test_the_details_closed_in_the_inbox_leave_the_filter(opened, how):  # noqa: F811
    page = opened("#lens=map", **WIDE)
    part(page, "quiet").click()
    in_inbox(page)
    ask(page)
    if how == "reload":
        page.reload()
    else:
        page.locator("#sheet .btn", has_text="Focus here").click()
        in_inbox(page)
        page.evaluate("history.go(-2)")
    expect(page.locator("#sheet")).to_be_visible()
    there(page, inbox=True)
    closed(page)
    in_sessions(page)
    assert chosen(page) == ["quiet"]


@pytest.mark.parametrize("details", [False, True])
def test_a_filter_cleared_on_the_map_stays_so_after_the_inbox(opened, details):  # noqa: F811
    """Forward to the Inbox, a reload there, and back; or on to the sessions."""
    page = opened("#lens=map", **WIDE)
    part(page, "quiet").click()
    in_inbox(page)
    if details:
        ask(page)
        page.go_back()
        expect(page.locator("#sheet")).to_be_hidden()
    page.go_back()
    there(page, inbox=False)
    part(page, "quiet").click()
    page.go_forward()
    there(page, inbox=True)
    if details:
        page.go_forward()
        expect(page.locator("#sheet")).to_be_visible()
    page.reload()
    there(page, inbox=True)
    if details:
        closed(page, "back")
    page.go_back()
    there(page, inbox=False)
    assert chosen(page) == []
    page.go_forward()
    there(page, inbox=True)
    in_sessions(page)
    assert chosen(page) == []


@pytest.mark.parametrize("to", ["quiet", "working"])
@pytest.mark.parametrize("reloaded", [False, True])
def test_one_cleared_or_changed_in_a_focus_from_the_inbox_stays_so(opened, to, reloaded):  # noqa: F811
    page = opened("#lens=map", sources=LINKED, **WIDE)
    part(page, "quiet").click()
    in_inbox(page)
    ask(page)
    page.locator("#sheet .btn", has_text="Focus here").click()
    expect(page.locator("#views")).to_contain_text("Focus on")
    part(page, to).click()  # around one session none is chosen, so this chooses it
    if to == "quiet":
        part(page, to).click()  # and this clears it
    after = [] if to == "quiet" else [to]
    assert chosen(page) == after
    page.go_back()
    expect(page.locator("#sheet")).to_be_visible()
    if reloaded:
        page.reload()
        expect(page.locator("#sheet")).to_be_visible()
    closed(page, "back")
    there(page, inbox=True)
    in_sessions(page)
    assert chosen(page) == after


def test_a_state_nobody_is_in_any_more_waits_for_nothing(opened):  # noqa: F811
    rows = [r for r in _rows() if r["status"] != "busy"]
    page = opened("#lens=inbox&kept=working", rows=rows, **WIDE)
    there(page, inbox=True)
    assert "kept=" not in page.evaluate("location.hash")
    in_sessions(page)
    drawn, lit = on_the_map(page)
    assert chosen(page) == [] and drawn == lit


def test_what_was_chosen_last_is_what_waits(opened):  # noqa: F811
    page = opened("#lens=map", **WIDE)
    in_inbox(page)
    page.go_back()
    there(page, inbox=False)
    part(page, "quiet").click()
    page.go_forward()
    there(page, inbox=True)
    in_sessions(page)
    assert chosen(page) == ["quiet"]


def test_an_inbox_link_brings_its_own_filter_or_none(opened):  # noqa: F811
    page = opened("#lens=map", **WIDE)
    part(page, "quiet").click()
    page.evaluate("location.hash = '#lens=inbox'")
    there(page, inbox=True)
    in_sessions(page)
    assert chosen(page) == []


@pytest.mark.parametrize("last", ["cleared", "chosen"])
def test_the_inboxs_address_says_what_was_chosen_since(opened, last):  # noqa: F811
    """Forward to the Inbox, a reload there, and straight on to the sessions."""
    page = opened("#lens=map", **WIDE)
    if last == "cleared":
        part(page, "quiet").click()
    in_inbox(page)
    page.go_back()
    there(page, inbox=False)
    part(page, "quiet").click()
    page.go_forward()
    there(page, inbox=True)
    page.reload()
    there(page, inbox=True)
    in_sessions(page)
    assert chosen(page) == (["quiet"] if last == "chosen" else [])


@pytest.mark.parametrize(
    "link, says",
    [("#lens=map&kept=quiet", "only=quiet"), ("#lens=inbox&only=quiet", "kept=quiet")],
)
def test_an_address_holds_one_word_for_the_filter(opened, link, says):  # noqa: F811
    page = opened(link, **WIDE)
    held = page.evaluate("location.hash")
    assert says in held and ("only=" in held) != ("kept=" in held)


@pytest.mark.parametrize("over", ["the opened map", "search"])
def test_a_place_gone_to_from_what_was_open_closes_nothing_later(opened, over):  # noqa: F811
    """What was open went with the place left: Escape in the new one does not take the
    page back. (The click is a script's: what is open covers the link.)"""
    page = opened("#lens=map")
    if over == "search":
        page.keyboard.press("/")
    else:
        page.locator("#explore").tap()
    assert page.evaluate("history.state") == {"at": 1, "pane": True, "had": ""}
    page.evaluate("document.querySelector('#brief .onward .all').click()")
    there(page, inbox=True)
    before = page.evaluate("history.state.at")
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    assert page.evaluate("history.state.at") == before


@pytest.mark.parametrize("state", ["'x'", "{pane: true}", "{at: 'z', pane: true}"])
def test_back_to_an_entry_with_somebody_elses_state(opened, state):  # noqa: F811
    page = opened("#lens=map", **WIDE)
    page.evaluate(
        f"""() => {{
          history.pushState({state}, '', '#lens=map&view=places');
          history.pushState({{at: 2, pane: false}}, '', '#lens=map&view=family');
        }}"""
    )
    page.go_back()
    page.wait_for_function("typeof (history.state || {}).at === 'number'")
    assert page.evaluate("!history.state.pane || location.hash.includes('places')")
    beside(page)
    part(page, "quiet").click()
    closed(page)
    assert chosen(page) == ["quiet"]
