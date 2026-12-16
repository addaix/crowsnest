"""Approvals on the relations page: the place where a held message waits for a yes.

The failure this pins: a message was held for its owner's approval, the owner was told to
approve it "on the page", opened the page, and found nothing that said so. The cards were
on another page, under another name.

A real browser at phone width against a made-up store (every request to the page's origin
is answered here), because the count, the taps and the link states are all behaviour.
Skipped where Playwright or its Chromium is not installed.
"""

from __future__ import annotations

import json
import re

import pytest

from crowsnest import relations as R
from crowsnest.relations_page import render_relations_page
from crowsnest.words import APPROVALS

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect
expect.set_options(
    timeout=20_000
)  # a loaded machine answers late; nothing here waits on a clock

PHONE = {"width": 390, "height": 844}
ORIGIN = "http://crowsnest.test"
STORE = "/api/crowsnest"
TARGET = 44


def _doc():
    rows = [
        {
            "session_id": f"s{i}",
            "label": f"session-{i}",
            "status": "idle",
            "cwd": f"/w/place{i % 3}",
            "project": f"place{i % 3}",
            "verdict": {"group": "needs_you", "why": "decision", "reason": f"choose {i}"}
            if i < 4
            else {"group": "working", "reason": "Bash"},
        }
        for i in range(8)
    ]
    return R.relations(rows, as_of="2026-01-01T12:00:00+00:00")


def held(text="Rebase the branch and tell me what broke.", *, session="parser", **more):
    """A held message as the courier writes it, expiring far in the future."""
    doc = {
        "kind": "tell",
        "session": session,
        "home": "laptop",
        "text": text,
        "source": "voice",
        "at": "2026-01-01T11:14:00Z",
        "status": "queued",
        "delivery": "approval",
        "approval": {
            "state": "pending",
            "asked_at": "2026-01-01T11:14:00Z",
            "expires_at": "2099-01-01T00:00:00Z",
        },
    }
    doc.update(more)
    return doc


class FakeStore:
    """The console store's protocol, in memory: what the page reads and what it wrote."""

    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.status = 200
        self.added: list[dict] = []

    def handle(self, route):
        request = route.request
        path = re.sub(r"^https?://[^/]+", "", request.url).split("?")[0]
        if not path.startswith(STORE + "/docs/intents"):
            return route.fulfill(status=404, body="")
        if self.status != 200:
            return route.fulfill(status=self.status, body="")
        if request.method == "POST":
            data = json.loads(request.post_data or "{}")
            name = f"20260101T120000Z-tap{len(self.added):05d}"
            self.docs[name] = data
            self.added.append(data)
            return route.fulfill(
                status=200, content_type="application/json", body=json.dumps({"id": name})
            )
        body = {"docs": [{"id": k, "data": v} for k, v in self.docs.items()]}
        return route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        )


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
    """``open(fragment="", console=STORE)`` gives a phone page; ``.store`` is its store."""
    store = FakeStore()
    context = browser.new_context(
        viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True
    )
    pages = []

    def open_(fragment="", *, console=STORE):
        html = render_relations_page(
            _doc(), entry="hybrid", nav=[("Every session", "/all/")], console=console
        )
        page = context.new_page()
        page.errors = []
        page.on("pageerror", lambda exc: page.errors.append(str(exc)))
        page.route(
            ORIGIN + "/",
            lambda route: route.fulfill(status=200, content_type="text/html", body=html),
        )
        page.route(ORIGIN + "/api/**", store.handle)
        page.goto(ORIGIN + "/" + fragment)
        expect(page.locator("#lenses .pick").first).to_be_visible()
        pages.append(page)
        return page

    open_.store = store
    yield open_
    for page in pages:
        assert page.errors == [], page.errors
    context.close()


def refresh(page):
    """Have the page read its store again now, as its 20-second poll would."""
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


def badge_is(page, text):
    """Wait until the count beside the name reads ``text`` ("" is no badge at all)."""
    page.wait_for_function(
        "t => { const b = document.getElementById('ap-badge');"
        " return !!b && (b.hidden ? '' : b.textContent) === t; }",
        arg=text,
        timeout=20_000,
    )


def lens_is(page, name):
    page.wait_for_function(
        "n => document.body.dataset.lens === n", arg=name, timeout=20_000
    )


def place(page):
    return page.locator("#approvals")


def no_alias(text):
    """The older words for an approval are read, never printed."""
    for alias in APPROVALS["aliases"]:
        assert not re.search(rf"\b{re.escape(alias)}\b", text, re.IGNORECASE), (
            alias,
            text,
        )


def test_a_page_made_without_a_store_has_no_approvals_place(served):
    page = served("#approvals/20260101T111400Z-3f9a1c2e", console=None)
    assert page.locator("#lens-approvals").count() == 0
    lens_is(page, "map")
    assert served.store.added == []


def test_with_nothing_waiting_the_name_stays_and_the_badge_goes(served):
    page = served()
    first = page.locator("#lenses .pick").first
    assert first.inner_text().strip() == APPROVALS["label"]
    first.tap()
    lens_is(page, "approvals")
    expect(place(page)).to_contain_text(APPROVALS["empty"])  # the store has answered
    no_alias(place(page).inner_text())
    badge_is(page, "")
    assert page.locator("#lens-approvals").get_attribute("aria-label") == "Approvals"
    assert page.locator(".ap-card").count() == 0


def test_the_count_is_the_number_of_cards_even_behind_many_newer_intents(served):
    served.store.docs["20260101T111400Z-3f9a1c2e"] = held()
    served.store.docs["20260101T112200Z-b71c0d2e"] = held(
        "Raise the hourly limit to 10.",
        kind="limit",
        limit={"source": "voice", "per_hour": 10},
    )
    # past its expiry and not yet settled by the courier: it still waits, as the command
    # line's list says too, and its card says the time has passed
    served.store.docs["20260101T100000Z-0ld00000"] = held(
        "too late",
        approval={
            "state": "pending",
            "asked_at": "2026-01-01T10:00:00Z",
            "expires_at": "2026-01-01T10:30:00Z",
        },
    )
    for i in range(70):  # newer intents that are not held
        served.store.docs[f"20260101T12{i:04d}Z-plain{i:03d}"] = {
            "kind": "tell",
            "session": "x",
            "text": f"note {i}",
            "status": "done",
            "at": f"2026-01-01T12:{i % 60:02d}:00Z",
        }
    page = served()
    badge_is(page, "3")
    assert (
        page.locator("#lens-approvals").get_attribute("aria-label")
        == "Approvals, 3 waiting"
    )
    assert page.locator(".badge").count() == 1  # the page's only filled badge
    page.locator("#lens-approvals").tap()
    expect(page.locator(".ap-card")).to_have_count(3)
    expect(page.locator(".ap-head")).to_contain_text("3 waiting")
    text = place(page).inner_text()
    assert "Message to parser@laptop" in text and "Limit raise for voice" in text
    assert "Rebase the branch and tell me what broke." in text
    assert "too late" in text and "Expired at" in text and "by this device" in text
    no_alias(text)
    assert "3f9a" in text  # the short id a person can say
    # Back returns to where one was: opening the place was going somewhere
    page.go_back()
    lens_is(page, "map")


def test_it_fits_a_phone(served):
    served.store.docs["20260101T111400Z-3f9a1c2e"] = held()
    page = served("#lens=approvals")
    expect(page.locator(".ap-card")).to_have_count(1)
    assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    boxes = {}
    for name in ("Approve", "Decline", "Copy link"):
        box = boxes[name] = page.get_by_role("button", name=name).bounding_box()
        assert box["height"] >= TARGET, (name, box)
    # Decline cannot be taken back: it is not a slip of the thumb away from Approve
    yes, no = boxes["Approve"], boxes["Decline"]
    assert no["x"] - (yes["x"] + yes["width"]) >= 20, (yes, no)
    assert no["y"] == yes["y"], "both on one line at phone width"
    card = page.locator(".ap-card").bounding_box()
    assert card["y"] < 0.3 * PHONE["height"], card  # the first card starts in the top 30%
    for lens in ("inbox", "map", "board"):
        page.goto(ORIGIN + "/#lens=" + lens)
        lens_is(page, lens)
        assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"], (
            lens
        )
        bar = page.locator(".bar").bounding_box()
        menu = page.locator("#nav-open").bounding_box()
        assert menu["x"] + menu["width"] <= PHONE["width"] and bar["height"] < 60, lens
        assert page.locator("#fresh").is_visible(), lens


def test_approve_writes_the_same_tap_and_the_count_drops_at_once(served):
    name = "20260101T111400Z-3f9a1c2e"
    served.store.docs[name] = held()
    served.store.docs["20260101T112200Z-b71c0d2e"] = held("Second.", session="other")
    page = served("#lens=approvals")
    card = page.locator(f"[id='approval-{name}']")
    card.get_by_role("button", name="Approve").tap()
    expect(card).to_contain_text("Approved. It goes out within a minute.")
    assert served.store.added == [
        {
            "kind": "approve",
            "of": name,
            "session": "parser",
            "home": "laptop",
            "text": "Rebase the branch and tell me what broke.",
            "at": served.store.added[0]["at"],
            "status": "queued",
            "source": "console",
        }
    ]
    assert card.get_by_role("button", name="Approve").count() == 0
    badge_is(page, "1")
    expect(page.locator(".ap-head")).to_contain_text("1 waiting")
    # a reload does not offer the buttons again while the courier has the tap
    page.reload()
    badge_is(page, "1")
    expect(card).to_contain_text("Approved. It goes out within a minute.")
    assert card.get_by_role("button", name="Approve").count() == 0
    # the courier settles it: the card goes, and the place says what became of it
    served.store.docs[name]["approval"] = {
        "state": "approved",
        "asked_at": "2026-01-01T11:14:00Z",
        "decided_at": page.evaluate("new Date().toISOString()"),
    }
    served.store.docs[name]["status"] = "done"
    served.store.docs[name]["delivery"] = "delivered"  # as the courier writes it
    refresh(page)
    expect(card).to_have_count(0)
    expect(place(page)).to_contain_text("Settled today (1)")
    no_alias(place(page).inner_text())


def test_a_tap_the_courier_refused_brings_the_buttons_back_with_its_reason(served):
    name = "20260101T111400Z-3f9a1c2e"
    served.store.docs[name] = held()
    served.store.docs["20260101T115900Z-tap00000"] = {
        "kind": "decline",
        "of": name,
        "at": "2026-01-01T11:59:00Z",
        "status": "failed",
        "answer": "the text shown is not the text held",
        "source": "console",
    }
    page = served("#lens=approvals")
    card = page.locator(f"[id='approval-{name}']")
    expect(card).to_contain_text(
        "The courier did not take that: the text shown is not the text held"
    )
    assert card.get_by_role("button", name="Approve").count() == 1
    badge_is(page, "1")
    # tapping again counts: the tap just sent is newer than the refused one in the store
    card.get_by_role("button", name="Approve").tap()
    expect(card).to_contain_text("Approved. It goes out within a minute.")
    badge_is(page, "")
    assert [d["kind"] for d in served.store.added] == ["approve"]


def test_a_tap_that_cannot_be_sent_says_so_and_keeps_the_card(served):
    name = "20260101T111400Z-3f9a1c2e"
    served.store.docs[name] = held()
    page = served("#lens=approvals")
    expect(page.locator(".ap-card")).to_have_count(1)
    served.store.status = 403
    page.locator(".ap-card").get_by_role("button", name="Decline").tap()
    expect(page.locator(".ap-card")).to_contain_text(
        "Not sent: you are signed out. Sign in and tap again."
    )
    assert served.store.added == []
    assert page.locator(".ap-card").get_by_role("button", name="Decline").count() == 1


def test_a_count_that_cannot_be_read_never_reads_as_none(served):
    served.store.status = 403
    page = served()
    badge_is(page, "?")
    assert "unsure" in page.locator("#ap-badge").get_attribute("class")
    assert (
        page.locator("#lens-approvals").get_attribute("aria-label")
        == "Approvals, could not check"
    )
    page.locator("#lens-approvals").tap()
    expect(place(page)).to_contain_text(
        "Could not check for approvals: you are signed out."
    )
    assert APPROVALS["empty"] not in place(page).inner_text()
    no_alias(place(page).inner_text())
    # signed out is mended by signing in, not by asking again: the button says which
    assert page.get_by_role("button", name="Sign in").count() == 1
    assert page.get_by_role("button", name="Try again").count() == 0
    # another failure offers Try again, which reads the store and the count is true again
    served.store.status = 500
    refresh(page)
    expect(page.get_by_role("button", name="Try again")).to_have_count(1)
    served.store.status = 200
    served.store.docs["20260101T111400Z-3f9a1c2e"] = held()
    page.get_by_role("button", name="Try again").tap()
    badge_is(page, "1")
    # and when it goes away after a good read, the last known count stays, marked
    served.store.status = 500
    refresh(page)
    badge_is(page, "1?")
    expect(place(page)).to_contain_text("1 was waiting then")


def test_a_link_to_one_approval_always_ends_in_words(served):
    here, gone = "20260101T111400Z-3f9a1c2e", "20260101T101400Z-aaaa1111"
    served.store.docs[here] = held()
    served.store.docs[gone] = held(
        "old",
        delivery="declined",  # as the courier writes it: the delivery follows the state
        status="failed",
        approval={
            "state": "declined",
            "asked_at": "2026-01-01T10:14:00Z",
            "decided_at": "2026-01-01T10:20:00Z",
        },
    )
    # found: the link as it has always been written lands on the card
    page = served(f"#approvals/{here}")
    lens_is(page, "approvals")
    expect(page.locator(f"[id='approval-{here}']")).to_have_class(re.compile("is-target"))
    assert "approval=" + here in page.evaluate("location.hash")
    # settled: what happened, never the default view in silence
    page = served(f"#approvals/{gone}")
    expect(page.locator(".ap-note")).to_contain_text(
        "This approval is settled: declined at"
    )
    assert "nothing was sent" in page.locator(".ap-note").inner_text()
    # unknown: said so
    page = served("#approvals/20250101T000000Z-ffff0000")
    expect(page.locator(".ap-note")).to_contain_text("No approval with the id ffff here")
    # the store did not answer: that is not "unknown"
    served.store.status = 403
    page = served(f"#approvals/{here}")
    expect(page.locator(".ap-note")).to_contain_text(
        "Could not check this link: you are signed out."
    )


def test_copy_link_gives_the_address_of_that_approval(served):
    name = "20260101T111400Z-3f9a1c2e"
    served.store.docs[name] = held()
    page = served("#lens=approvals")
    # The test origin is not a secure one, so the page copies the older way: note what it selected.
    page.evaluate(
        "() => { const real = document.execCommand.bind(document);"
        " document.execCommand = (c) => { window.copied = document.activeElement.value; return real(c) || true; }; }"
    )
    page.get_by_role("button", name="Copy link").tap()
    expect(page.get_by_role("button", name="Link copied")).to_have_count(1)
    assert page.evaluate("window.copied") == f"{ORIGIN}/#approvals/{name}"


def test_a_held_action_is_a_card_named_for_its_action_and_approved_as_any(served):
    """A held action (``crowsnest intent hold``) reaches no session: its card says which
    action it is, shows its text, and Approve writes the same tap as for a message."""
    name = "action-8f468501e3428eb7b447db66d4a673c2"
    served.store.docs[name] = held(
        "Publish the draft about tides.",
        kind="action",
        session="",
        home="",
        source="action",
        action={"name": "post"},
    )
    page = served("#lens=approvals")
    card = page.locator(f"[id='approval-{name}']")
    expect(card).to_contain_text("Held action: post")
    expect(card).to_contain_text("Publish the draft about tides.")
    card.get_by_role("button", name="Approve").tap()
    expect(card).to_contain_text("Approved. It runs within a minute.")
    assert served.store.added == [
        {
            "kind": "approve",
            "of": name,
            "session": "",
            "home": "",
            "text": "Publish the draft about tides.",
            "at": served.store.added[0]["at"],
            "status": "queued",
            "source": "console",
        }
    ]


def test_a_settled_action_says_nothing_was_run(served):
    name = "action-0123456789abcdef0123456789abcdef"
    for state in ("declined", "withdrawn", "expired"):
        served.store.docs[name] = held(
            "Publish the draft about tides.",
            kind="action",
            session="",
            home="",
            source="action",
            action={"name": "post"},
            status="failed",
            delivery=state,
            approval={
                "state": state,
                "asked_at": "2026-01-01T11:14:00Z",
                "expires_at": "2026-01-01T12:14:00Z",
                "decided_at": "2026-01-01T11:20:00Z",
            },
        )
        page = served("#approvals/" + name)
        note = page.locator(".ap-note")
        expect(note).to_contain_text("nothing was run")
        assert "nothing was sent" not in note.inner_text()
        page.close()
