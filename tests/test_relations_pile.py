"""The Pile on the relations page: the owner's captures, read and written through their
phone board (openloops), on the same site.

The failure this pins: the owner looked for their pile on this page, where they should be
able to see it, and found nothing; the pile showed only as GitHub issues or in another
page's tab. Now the bar holds Pile, the place lists the open captures oldest first with
their age and words, and each tap is the board's own Pile-tab event (openloops ADR-023),
built by openloops' script, so the board's receiver plans it as it plans any other.

A real browser at phone width against a made-up board (every request to the page's origin
is answered here, with invented captures). Skipped where Playwright or its Chromium is not
installed.
"""

from __future__ import annotations

import json
import re

import pytest

from crowsnest import relations as R
from crowsnest.config import relations_settings
from crowsnest.relations_page import render_relations_page

ORIGIN = "http://crowsnest.test"
BOARD = "/api/openloops"
PHONE = {"width": 390, "height": 844}
TARGET = 44


def _doc():
    rows = [
        {
            "session_id": f"s{i}",
            "label": f"session-{i}",
            "status": "idle",
            "cwd": f"/w/place{i % 2}",
            "project": f"place{i % 2}",
            "verdict": {"group": "working", "reason": "Bash"},
        }
        for i in range(3)
    ]
    return R.relations(rows, as_of="2026-01-01T12:00:00+00:00")


def _items():
    """Three invented captures, out of order: the place must list them oldest first."""
    return [
        {
            "number": 12,
            "title": "buy string",
            "words": "buy string for the kite",
            "hint": None,
            "source": "voice",
            "created": "2025-12-30T09:00:00Z",
            "copy": "Pile item 12: buy string for the kite",
            "key": "a" * 16,
        },
        {
            "number": 7,
            "title": "lamp",
            "words": "fix the reading lamp\nthe switch sticks",
            "hint": "home",
            "source": "voice",
            "created": "2025-12-20T09:00:00Z",
            "copy": "Pile item 7: fix the reading lamp",
            "key": "b" * 16,
        },
        {
            "number": 15,
            "title": "tea",
            "words": "try the green tea from the market",
            "hint": None,
            "source": "typed",
            "created": "2026-01-01T08:00:00Z",
            "copy": "Pile item 15: try the green tea",
            "key": "c" * 16,
        },
    ]


# ---------------------------------------------------------------- without a browser


def test_a_page_without_the_board_has_no_pile():
    html = render_relations_page(_doc())
    assert "var cnPileKit =" not in html and '"pile": {' not in html


def test_the_page_inlines_openloops_own_pile_state():
    from openloops.board import pile_kit

    html = render_relations_page(_doc(), pile=BOARD)
    kit = pile_kit()
    assert kit["script"] in html  # the board's own rules, never a copy
    config = json.loads(
        re.search(r'id="relations-config">(.*?)</script>', html, re.DOTALL).group(1)
    )
    assert config["pile"]["api"] == BOARD and config["pile"]["schema"] == kit["schema"]


@pytest.mark.parametrize(
    "bad", ["https://elsewhere.example/api", "//elsewhere.example", "/a/../b", "api"]
)
def test_the_pile_must_be_a_path_on_this_site(tmp_path, bad):
    path = tmp_path / "config.toml"
    path.write_text(f'[relations]\npile = "{bad}"\n')
    with pytest.raises(ValueError, match="pile"):
        relations_settings(path=path)
    with pytest.raises(ValueError, match="pile"):
        render_relations_page(_doc(), pile=bad)


def test_the_setting_is_read(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[relations]\npile = "/api/openloops/"\n')
    assert relations_settings(path=path).pile == "/api/openloops"


# ---------------------------------------------------------------------- in a browser

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect
expect.set_options(timeout=20_000)


class FakeBoard:
    """The board's files and store, in memory: what the page reads and what it wrote."""

    def __init__(self):
        self.pile = {"repo": "someone/_pile", "items": _items(), "held": 0}
        self.outbox: dict[str, dict] = {}
        self.receipts: dict[str, dict] = {}
        self.status = 200
        self.written: list[dict] = []

    def handle(self, route):
        request = route.request
        path = re.sub(r"^https?://[^/]+", "", request.url).split("?")[0]
        if self.status != 200:
            return route.fulfill(status=self.status, body="")
        if path == BOARD + "/board/pile.json":
            return route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(self.pile),
                headers={"Last-Modified": "Thu, 01 Jan 2026 11:00:00 GMT"},
            )
        listing = re.fullmatch(re.escape(BOARD) + r"/board-store/(outbox|receipts)", path)
        if listing and request.method == "GET":
            docs = self.outbox if listing.group(1) == "outbox" else self.receipts
            body = {"docs": [{"id": k, "data": v} for k, v in docs.items()]}
            return route.fulfill(
                status=200, content_type="application/json", body=json.dumps(body)
            )
        put = re.fullmatch(re.escape(BOARD) + r"/board-store/outbox/([^/]+)", path)
        if put and request.method == "PUT":
            data = json.loads(request.post_data or "{}")
            self.outbox[data["id"]] = data
            self.written.append(data)
            return route.fulfill(
                status=200, content_type="application/json", body='{"created": true}'
            )
        return route.fulfill(status=404, body="")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as play:
        try:
            found = play.chromium.launch(args=["--mute-audio"])
        except Exception as exc:  # noqa: BLE001 -- no browser on this machine
            pytest.skip(f"no Chromium for Playwright here: {exc}")
        yield found
        found.close()


@pytest.fixture
def served(browser):
    board = FakeBoard()
    context = browser.new_context(
        viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True
    )
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=ORIGIN)
    pages = []

    def open_(fragment="", *, pile=BOARD, console=None):
        html = render_relations_page(
            _doc(),
            entry="inbox",
            nav=[("Every session", "/all/")],
            pile=pile,
            console=console,
        )
        page = context.new_page()
        page.errors = []
        page.on("pageerror", lambda exc: page.errors.append(str(exc)))
        page.route(
            ORIGIN + "/",
            lambda route: route.fulfill(status=200, content_type="text/html", body=html),
        )
        page.route(ORIGIN + "/api/**", board.handle)
        page.goto(ORIGIN + "/" + fragment)
        expect(page.locator("#lenses .pick").first).to_be_visible()
        pages.append(page)
        return page

    open_.board = board
    yield open_
    for page in pages:
        assert page.errors == [], page.errors
    context.close()


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def place(page):
    return page.locator("#pile")


def open_pile(page):
    page.locator("#lens-pile").tap()
    page.wait_for_function("document.body.dataset.lens === 'pile'")
    expect(place(page).locator(".pl-card").first).to_be_visible()


def test_the_bar_holds_the_pile_with_its_count(served):
    page = served()
    button = page.locator("#lens-pile")
    expect(button).to_have_attribute("aria-label", "Pile, 3 open")
    assert button.bounding_box()["height"] >= TARGET
    texts = [t.strip() for t in page.locator("#lenses .pick").all_inner_texts()]
    assert texts[0] == "Inbox" and texts[-1].startswith("Pile")


def test_a_page_without_the_board_shows_no_pile(served):
    page = served(pile="")
    assert page.locator("#lens-pile").count() == 0
    page.goto(ORIGIN + "/#pile")
    assert page.evaluate("document.body.dataset.lens") != "pile"


def test_the_place_lists_the_captures_oldest_first_with_age_and_words(served):
    page = served()
    open_pile(page)
    firsts = place(page).locator(".pl-card .pl-first").all_inner_texts()
    assert firsts == [
        "fix the reading lamp",
        "buy string for the kite",
        "try the green tea from the market",
    ]
    meta = (
        place(page)
        .locator(".pl-card .row-meta")
        .first.inner_text()
        .replace("\u00a0", " ")
    )
    assert meta.startswith("#7 · captured ") and " d ago" in meta and "hint: home" in meta
    head = place(page).locator(".ap-head").inner_text()
    assert "3 open" in head and "oldest" in head
    # the content starts high on a phone: one bar, no snapshot row on a live place
    top = place(page).locator(".pl-card").first.bounding_box()["y"]
    assert top < PHONE["height"] * 0.45, top


def test_a_link_opens_the_pile(served):
    page = served("#pile")
    page.wait_for_function("document.body.dataset.lens === 'pile'")
    expect(place(page).locator(".pl-card")).to_have_count(3)


def test_a_card_opens_to_its_actions(served):
    page = served()
    open_pile(page)
    card = place(page).locator("#pile-7")
    card.locator(".pl-head").tap()
    expect(card.locator(".pl-rest")).to_have_text("the switch sticks")
    names = card.locator(".pl-acts .btn").all_inner_texts()
    assert names == ["Edit", "Drop…", "Copy for a session", "Delete"]
    for box in card.locator(".pl-acts .btn").evaluate_all(
        "bs => bs.map(b => b.getBoundingClientRect().height)"
    ):
        assert box >= TARGET


def test_a_capture_is_one_board_event(served):
    page = served()
    open_pile(page)
    place(page).locator(".pl-capture textarea").fill("call the plumber about the tap")
    place(page).locator(".pl-capture .btn").tap()
    expect(place(page).locator(".pl-card.new")).to_have_count(1)
    page.wait_for_function("() => document.querySelector('.pl-card.new .row-meta')")
    (event,) = served.board.written
    assert event["action"] == "pile_capture" and event["task_id"] == "pile:new"
    assert event["text"] == "call the plumber about the tap"
    assert event["kind"] == "pile" and event["schema"] >= 3 and event["device"]
    assert re.fullmatch(r"\d+-[0-9a-f]{8}-[0-9a-z]{6}", event["id"])
    expect(place(page).locator(".pl-capture textarea")).to_have_value("")


def test_a_drop_takes_a_reason_and_can_be_undone(served):
    page = served()
    open_pile(page)
    card = place(page).locator("#pile-12")
    card.locator(".pl-head").tap()
    card.get_by_role("button", name="Drop…").tap()
    card.get_by_role("button", name="Not needed").tap()
    expect(place(page).locator("#pile-12")).to_have_count(0)
    (drop,) = served.board.written
    assert (drop["action"], drop["task_id"], drop["reason"]) == (
        "pile_drop",
        "pile:12",
        "Not needed",
    )
    assert drop["words"] == "buy string for the kite"
    removed = place(page).locator(".pl-removed")
    removed.locator("summary").tap()
    removed.get_by_role("button", name="Undo").tap()
    undo = served.board.written[-1]
    assert (undo["action"], undo["undoes"], undo["undoes_action"]) == (
        "undo",
        drop["id"],
        "pile_drop",
    )
    expect(place(page).locator("#pile-12")).to_have_count(1)


def test_an_edit_names_the_words_it_was_made_from(served):
    page = served()
    open_pile(page)
    card = place(page).locator("#pile-15")
    card.locator(".pl-head").tap()
    card.get_by_role("button", name="Edit").tap()
    card.locator("textarea").fill("try the green tea from the corner shop")
    card.get_by_role("button", name="Save").tap()
    (edit,) = served.board.written
    assert edit["action"] == "pile_edit" and edit["base_key"] == "c" * 16
    expect(place(page).locator("#pile-15 .pl-first")).to_have_text(
        "try the green tea from the corner shop"
    )


def test_a_delete_offers_undo_at_once(served):
    page = served()
    open_pile(page)
    card = place(page).locator("#pile-7")
    card.locator(".pl-head").tap()
    card.get_by_role("button", name="Delete").tap()
    expect(place(page).locator("#pile-7")).to_have_count(0)
    page.get_by_role("button", name="Undo").first.tap()
    actions = [e["action"] for e in served.board.written]
    assert actions == ["pile_delete", "undo"]
    expect(place(page).locator("#pile-7")).to_have_count(1)


def test_a_receipt_says_what_the_mac_did(served):
    page = served()
    open_pile(page)
    place(page).locator(".pl-capture textarea").fill("new thought")
    place(page).locator(".pl-capture .btn").tap()
    (event,) = served.board.written
    served.board.receipts[event["id"]] = {
        "status": "posted",
        "at": _now(),
        "result": {"number": 20},
    }
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(place(page).locator(".pl-card.new .row-meta")).to_have_text(
        "new capture · #20"
    )


def test_signed_out_is_said_never_an_empty_pile(served):
    served.board.status = 401
    page = served()
    expect(page.locator("#lens-pile")).to_have_attribute(
        "aria-label", "Pile, could not check"
    )
    page.locator("#lens-pile").tap()
    warn = place(page).locator(".ap-warn")
    expect(warn).to_contain_text("you are signed out")
    expect(warn.get_by_role("button", name="Sign in")).to_be_visible()
    assert place(page).locator(".calm").count() == 0


def test_every_place_fits_a_390_bar_with_approvals_on(served):
    """With Approvals in the bar too (the owner's real page), Pile is whole on screen:
    the place one could not find must not be the one cut off."""
    page = served(
        console="/api/crowsnest"
    )  # unreadable here: Approvals shows its widest, "?"
    page.wait_for_function(
        "() => document.getElementById('ap-badge') && !document.getElementById('ap-badge').hidden"
    )
    seg = page.locator("#lenses").bounding_box()
    for pick in page.locator("#lenses .pick").all():
        box = pick.bounding_box()
        assert (
            box["x"] >= seg["x"] - 1
            and box["x"] + box["width"] <= seg["x"] + seg["width"] + 1
        ), pick.inner_text()
        assert box["height"] >= TARGET


def test_a_closed_card_shows_that_it_opens(served):
    page = served()
    open_pile(page)
    head = place(page).locator("#pile-7 .pl-head")
    expect(head).to_have_attribute("aria-expanded", "false")
    assert head.locator(".turn svg").count() == 1
    head.tap()
    expect(head).to_have_attribute("aria-expanded", "true")


def test_search_finds_a_pile_item_and_opens_it(served):
    page = served()
    page.locator("#find-open").tap()
    page.locator("#find-q").fill("kite")
    row = page.locator(".find-row[data-kind='pile']")
    expect(row).to_have_count(1)
    row.tap()
    page.wait_for_function("document.body.dataset.lens === 'pile'")
    expect(place(page).locator("#pile-12 .pl-head")).to_have_attribute(
        "aria-expanded", "true"
    )


def test_several_items_go_at_once_with_one_undo(served):
    page = served()
    open_pile(page)
    place(page).locator(".pl-select").tap()
    place(page).locator("#pile-7 .pl-head").tap()
    place(page).locator("#pile-15 .pl-head").tap()
    expect(place(page).locator(".pl-k")).to_have_text("2 selected")
    place(page).locator(".pl-selbar").get_by_role("button", name="Delete").tap()
    expect(place(page).locator(".pl-card:not(.new)")).to_have_count(1)
    deletes = list(served.board.written)
    assert [e["action"] for e in deletes] == ["pile_delete", "pile_delete"]
    assert deletes[0]["batch"] and deletes[0]["batch"] == deletes[1]["batch"]
    page.get_by_role("button", name="Undo").first.tap()
    expect(place(page).locator(".pl-card:not(.new)")).to_have_count(3)
    undos = served.board.written[2:]
    assert sorted(u["undoes"] for u in undos) == sorted(e["id"] for e in deletes)


def test_a_drop_for_several_takes_one_reason(served):
    page = served()
    open_pile(page)
    place(page).locator(".pl-select").tap()
    place(page).locator(".pl-selbar").get_by_role("button", name="All").tap()
    place(page).locator(".pl-selbar").get_by_role("button", name="Drop…").tap()
    place(page).locator(".pl-selbar").get_by_role("button", name="Duplicate").tap()
    reasons = {e["reason"] for e in served.board.written}
    assert reasons == {"Duplicate"} and len(served.board.written) == 3
    expect(place(page).locator(".pl-removed summary")).to_have_text("Removed today (3)")


def test_a_narrower_bar_says_more_places_lie_beyond(served):
    """Below the width that holds every place, the row fades at its end from the first
    draw (not only after a tap), and a place opened by link is scrolled into sight."""
    page = served(console="/api/crowsnest")
    page.set_viewport_size({"width": 340, "height": 800})
    page.reload()
    page.wait_for_function(
        "document.getElementById('lenses').classList.contains('fade-end')"
    )
    page.goto(ORIGIN + "/#pile")
    page.reload()
    page.wait_for_function("document.body.dataset.lens === 'pile'")
    page.wait_for_function(
        "() => { const s = document.getElementById('lenses').getBoundingClientRect(),"
        " b = document.getElementById('lens-pile').getBoundingClientRect();"
        " return b.right <= s.right + 1 && b.left >= s.left - 1; }"
    )
