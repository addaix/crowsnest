"""One session's log on the relations page (``data/relations/log.js``), in a real browser.

An invented session, its documents made by :mod:`crowsnest.session_logs` as a publish makes
them, on a site that is only here (every request is answered by the test)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from browsers import expect

from crowsnest import relations as R
from crowsnest import session_logs as logs
from crowsnest import told
from crowsnest.relations_page import render_relations_page
from crowsnest.tellings import parts

SITE = "http://crow.test"
PHONE = {"width": 390, "height": 844}
TARGET = 44
#: Noon, so that no message of "today" falls on another day.
NOW = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
HOSTILE = '<b id="bad">x</b> and [a link](javascript:alert(1)) stay as they are.'

TURNS = [  # minutes ago, what was typed before it, what was told
    (1500, "Draw the menu.", "The menu is drawn. Reply `yes to the menu`."),
    (1440, "", "The menu still waits on you: reply `yes to the menu`."),
    (300, "Why is it slow?", "It opens every file.\n\n> **Recap:** An index fixes it."),
    (200, "", "Building the index."),
    (190, "", "The index is built."),
    (120, "", "Reply `yes to the menu`.\n\n> **Write-back:** a test holds it now."),
    (20, "", HOSTILE),
]


def at(minutes):
    return (NOW - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def row(**more):
    return {
        "session_id": "s1",
        "home": "",
        "label": "parser",
        "session_url": "https://claude.ai/code/session_x",
        "status": "idle",
        "cwd": "/w/parser",
        "verdict": {"group": "needs_you", "why": "decision", "reason": "the menu"},
        **more,
    }


def documents(turns=TURNS):
    said = [
        told.Typed(f"p{n}", at(ago + 1), words)
        for n, (ago, words, _) in enumerate(turns)
        if words
    ]
    messages = [
        told.Message(
            id=f"a{n}",
            at=at(ago),
            turn=f"p{n}",
            answers=bool(words),
            parts=parts(text),
        )
        for n, (ago, words, text) in enumerate(turns)
    ]
    found = logs.Told(tuple(messages), tuple(said))
    asks = told.asks_of(messages, said=said)
    return logs.documents(row(), found, asks, since="2000-01-01")


@pytest.fixture
def site(browser):
    """Opens the page on a phone; ``site.docs`` is what its log folder answers."""
    context = browser.new_context(
        viewport=PHONE, is_mobile=True, has_touch=True, timezone_id="UTC"
    )
    html = render_relations_page(
        R.relations([row(), row(session_id="s2", label="other")]),
        entry="inbox",
        logs="/logs/",
    )
    page = context.new_page()
    page.docs, page.asked, page.errors = documents(), [], []

    def answer(route):
        name = route.request.url.split("#")[0].rpartition("/")[2]
        if name == "":
            return route.fulfill(body=html, content_type="text/html")
        page.asked.append(name)
        found = page.docs.get(name)
        if isinstance(found, int):
            return route.fulfill(status=found, body="no")
        if isinstance(found, str):
            return route.fulfill(body=found, content_type="text/html")
        if found is None:
            return route.fulfill(status=404, body="no")
        return route.fulfill(body=json.dumps(found), content_type="application/json")

    context.route("**/*", answer)
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.log = lambda more="": page.goto(f"{SITE}/#lens=log&log=session:s1{more}")
    yield page
    assert page.errors == []
    context.close()


def chip(page, words):
    return page.locator(".log-chip", has_text=words)


def test_it_opens_from_the_sessions_details_and_back_returns(site):
    site.goto(f"{SITE}/#lens=map&sel=session:s1")
    site.locator("#to-log").click()
    expect(site.locator("#log h1")).to_have_text("parser")
    expect(site.locator(".log-row").first).to_be_visible()
    assert "log=session" in site.url
    site.locator(".log-back").click()
    expect(site.locator("#log")).to_be_hidden()


def test_no_document_is_read_before_a_log_is_opened(site):
    site.goto(f"{SITE}/")
    expect(site.locator("#inbox")).to_be_visible()
    assert site.asked == []
    site.log()
    expect(site.locator(".log-row").first).to_be_visible()
    assert len(site.asked) == 2  # the head and the newest day, not every day


def test_an_ask_said_three_times_is_one_card_with_its_reply(site):
    site.log()
    card = site.locator(".log-ask")
    expect(card).to_have_count(1)
    expect(card).to_contain_text("Waits on you since")
    expect(card).to_contain_text("Asked 3 times")
    expect(card.locator(".log-copy")).to_have_count(1)


def test_a_filter_is_one_step_of_back_and_a_link_reopens_it(site):
    site.log()
    chip(site, "Answers").click()
    expect(site.locator(".log-says")).to_contain_text("Only answers")
    expect(site.locator(".log-row")).to_have_count(1)
    chip(site, "Write-backs").click()
    expect(site.locator(".log-says")).to_contain_text("answers or write-backs")
    expect(site.locator(".log-row")).to_have_count(2)
    link = site.url
    site.go_back()
    expect(site.locator(".log-says")).to_contain_text("Only answers:")
    site.go_back()
    expect(site.locator(".log-says")).not_to_contain_text("Only")
    site.goto("about:blank")
    site.goto(link)
    expect(chip(site, "Write-backs")).to_have_attribute("aria-pressed", "true")
    site.locator(".log-link", has_text="Clear").click()
    expect(chip(site, "Write-backs")).to_have_attribute("aria-pressed", "false")


def test_the_order_is_not_a_step_of_back(site):
    site.log()
    expect(site.locator(".log-row").first).to_be_visible()
    before = site.evaluate("history.length")
    chip(site, "Newest first").click()
    expect(chip(site, "Oldest first")).to_be_visible()
    assert site.evaluate("history.length") == before
    times = site.locator(".log-row > summary time").evaluate_all(
        "all => all.map(t => t.dateTime)"
    )
    assert times == sorted(times)


def test_what_a_session_wrote_is_text_and_never_markup(site):
    site.log()
    site.locator(".log-row", has_text="stay as they are").locator("summary").click()
    expect(site.locator(".log-whole")).to_contain_text('<b id="bad">')
    assert site.locator("#bad").count() == 0
    assert site.locator('#log a[href^="javascript" i]').count() == 0


def test_short_updates_fold_into_one_line(site):
    site.log()
    expect(site.locator(".log-quiet > summary")).to_contain_text("2 short updates")
    chip(site, "Recaps").click()
    expect(site.locator(".log-quiet")).to_have_count(0)


def test_with_nothing_found_it_says_what_was_read_and_never_that_nothing_waits(site):
    site.docs = documents([(20, "", "The index is built.")])
    site.log()
    line = site.locator(".log-part").first
    expect(line).to_contain_text("No open ask found, read up to")
    expect(line).to_contain_text("can miss one")


def test_a_log_that_cannot_be_read_says_so_and_shows_no_count(site):
    good = site.docs
    for bad, says in (
        ({"log-s1.json": 500}, "the server answered 500"),
        ({"log-s1.json": "<p>Sign in</p>"}, "signed out"),
        ({"log-s1.json": 401}, "signed out"),
    ):
        site.goto("about:blank")
        site.docs = bad
        site.log()
        expect(site.locator(".log-failed")).to_contain_text(says)
        expect(site.locator(".log-chip")).to_have_count(0)
    site.docs = good
    site.locator("button", has_text="Try again").click()
    expect(site.locator(".log-ask")).to_have_count(1)


def test_a_day_that_fails_keeps_what_was_loaded(site):
    head = site.docs["log-s1.json"]
    older = head["days"][-1]["document"]
    good = site.docs[older]
    site.docs[older] = 503
    site.log()
    expect(site.locator(".log-row").first).to_be_visible()
    seen = site.locator(".log-row").count()
    site.locator("button", has_text="earlier message").click()
    expect(site.locator(".log-failed")).to_contain_text("503")
    assert site.locator(".log-row").count() == seen
    site.docs[older] = good
    site.locator("button", has_text="Try again").click()
    expect(site.locator(".log-foot")).to_contain_text("all the log holds")
    assert site.locator(".log-row").count() > seen


def test_a_session_without_a_log_says_so(site):
    site.goto(f"{SITE}/#lens=log&log=session:s2")
    expect(site.locator(".log-failed")).to_contain_text("no log yet")


def test_a_page_made_without_logs_offers_none(browser):
    page = browser.new_page()
    page.set_content(render_relations_page(R.relations([row()]), entry="map"))
    page.evaluate("location.hash = '#lens=log&log=session:s1'")
    expect(page.locator("#log")).to_be_hidden()
    assert page.locator("#to-log").count() == 0
    page.close()


def test_a_thumb_can_hit_everything_and_the_first_ask_is_near_the_top(site):
    site.log()
    expect(site.locator(".log-row").first).to_be_visible()
    small = site.evaluate(
        """least => [...document.querySelectorAll('#log button, #log a.btn, #log a.iconbtn, #log summary')]
        .filter(e => e.offsetParent && e.getBoundingClientRect().height < least - .5)
        .map(e => e.textContent)""",
        TARGET,
    )
    assert small == []
    assert site.evaluate("document.documentElement.scrollWidth") == PHONE["width"]
    top = site.locator(".log-ask").first.bounding_box()["y"]
    assert top <= PHONE["height"] * 0.3
