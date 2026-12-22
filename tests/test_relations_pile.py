"""The Pile in the relations page's bar: a link to the Pile app, with its count.

The failure this pins: the owner looked for their pile on this page and found nothing.
The Pile is an app of its own (openloops' Pile page, tested there); this page's bar ends
with a link to it that carries the way back here, beside a count read from the owner's
phone board by openloops' own script, and search finds the pile's items. The page also
tells its frame where it is, so the address bar names what is shown.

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
PHONE_LINE = 200  # the bar's words in a phone's font, at most, in CSS pixels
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
    assert config["pile"]["app"] == BOARD + "/pile/"  # the board's own app serves it
    assert '<section id="pile"' not in html  # the page draws no pile of its own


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
    path.write_text('[relations]\npile = "/api/openloops/"\npile_app = "/pile/"\n')
    got = relations_settings(path=path)
    assert (got.pile, got.pile_app) == ("/api/openloops", "/pile/")
    path.write_text('[relations]\npile_app = "https://elsewhere.example/"\n')
    with pytest.raises(ValueError, match="pile_app"):
        relations_settings(path=path)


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

    def open_(fragment="", *, pile=BOARD, console=None, pile_app="", wait=True):
        html = render_relations_page(
            _doc(),
            entry="inbox",
            title="Crow's nest",
            nav=[("Every session", "/all/")],
            pile=pile,
            pile_app=pile_app,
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
        page.route(
            ORIGIN + "/pile/**",
            lambda route: route.fulfill(
                status=200, content_type="text/html", body="<p>the pile app</p>"
            ),
        )
        page.route(
            ORIGIN + "/host",
            lambda route: route.fulfill(
                status=200,
                content_type="text/html",
                body='<script>window.__told=[];addEventListener("message",e=>window.__told.push(e.data))</script>'
                '<iframe src="/" style="width:390px;height:800px"></iframe>',
            ),
        )
        page.goto(ORIGIN + "/" + fragment)
        if wait:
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


def test_the_bar_ends_with_a_link_to_the_pile_app_and_its_count(served):
    page = served(pile_app="/pile/")
    link = page.locator("#lens-pile")
    expect(link).to_have_attribute("aria-label", "Pile, 3 open, opens the Pile app")
    assert link.evaluate("a => a.tagName") == "A"
    assert link.bounding_box()["height"] >= TARGET
    texts = [t.strip() for t in page.locator("#lenses .pick").all_inner_texts()]
    assert texts[0] == "Inbox" and texts[-1].startswith("Pile")


def test_the_link_carries_the_way_back(served):
    page = served(pile_app="/pile/")
    expect(page.locator("#lens-pile")).to_have_attribute(
        "aria-label", re.compile("3 open")
    )
    page.locator("#lens-pile").tap()
    page.wait_for_url(re.compile(r"/pile/\?back="))
    from urllib.parse import parse_qs, urlsplit

    query = parse_qs(urlsplit(page.url).query)
    assert query["back"][0].startswith("/") and query["from"] == ["Crow's nest"]


def test_a_page_without_the_board_shows_no_pile(served):
    page = served(pile="")
    assert page.locator("#lens-pile").count() == 0


def test_an_old_link_to_the_pile_opens_the_app(served):
    page = served("#pile", pile_app="/pile/", wait=False)
    page.wait_for_url(re.compile(r"/pile/\?back="))


def test_search_finds_a_pile_item_and_opens_it_in_the_app(served):
    page = served(pile_app="/pile/")
    expect(page.locator("#lens-pile")).to_have_attribute(
        "aria-label", re.compile("3 open")
    )
    page.locator("#find-open").tap()
    page.locator("#find-q").fill("kite")
    row = page.locator(".find-row[data-kind='pile']")
    expect(row).to_have_count(1)
    row.tap()
    page.wait_for_url(re.compile(r"/pile/\?back=.*#12$"))


def test_signed_out_is_said_on_the_link(served):
    served.board.status = 401
    page = served()
    expect(page.locator("#lens-pile")).to_have_attribute(
        "aria-label", "Pile, could not check, opens the Pile app"
    )


def test_every_place_fits_a_390_bar_with_approvals_on(served):
    """With Approvals in the bar too (the owner's real page), Pile is whole on screen."""
    page = served(console="/api/crowsnest")
    page.wait_for_function(
        "() => document.getElementById('ap-badge') && !document.getElementById('ap-badge').hidden"
    )
    picks = [pick.bounding_box() for pick in page.locator("#lenses .pick").all()]
    assert len(picks) >= 4 and all(box["height"] >= TARGET for box in picks)
    # A phone's font sets this line in at most 200 px (Roboto, Helvetica, San Francisco);
    # a machine with only a wide fallback font cannot say whether the bar fits a phone.
    wide = page.evaluate(
        "() => { const c = document.createElement('canvas').getContext('2d');"
        " c.font = '14px -apple-system, Roboto, \"Helvetica Neue\", Arial, sans-serif';"
        " return c.measureText('Inbox Sessions Approvals Pile').width; }"
    )
    if wide > PHONE_LINE:
        pytest.skip(f"no phone-like font here: the bar's words take {wide:.0f} px")
    seg = page.locator("#lenses").bounding_box()
    for box in picks:
        assert box["x"] >= seg["x"] - 1
        assert box["x"] + box["width"] <= seg["x"] + seg["width"] + 1


def test_the_frame_is_told_where_the_page_is(served):
    """The app's shell keeps the address bar in step with the place shown: the page
    posts its address to the window around it whenever it changes."""
    page = served()
    page.goto(ORIGIN + "/host")
    frame = page.frame_locator("iframe")
    frame.locator("#lenses .pick", has_text="Sessions").tap()
    page.wait_for_function(
        "window.__told.some(m => m && m.type === 'place' && /lens=(map|board)/.test(m.hash))"
    )
