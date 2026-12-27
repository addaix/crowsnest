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


def says(page):
    return page.locator(".log-says").first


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
    newest = site.docs["log-s1.json"]["days"][0]["document"]
    assert sorted(site.asked) == sorted(["log-checked.json", "log-s1.json", newest])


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
    expect(says(site)).to_contain_text("Only answers: 1 of 2 answers shown")
    expect(site.locator(".log-row")).to_have_count(1)
    chip(site, "Write-backs").click()
    expect(says(site)).to_contain_text("answers or write-backs")
    expect(site.locator(".log-row")).to_have_count(2)
    link = site.url
    site.go_back()
    expect(says(site)).to_contain_text("Only answers:")
    site.go_back()
    expect(says(site)).not_to_contain_text("Only")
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
    expect(site.locator(".log-row .log-whole")).to_contain_text('<b id="bad">')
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
    expect(says(site)).to_contain_text("No log for this session yet")
    expect(site.locator("#log a.btn")).to_have_text("Open session")
    expect(site.locator(".log-failed")).to_have_count(0)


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
        """least => [...document.querySelectorAll('#log button, #log a.btn, #log a.iconbtn, #log a.log-go, #log summary')]
        .filter(e => e.offsetParent && e.getBoundingClientRect().height < least - .5)
        .map(e => e.textContent)""",
        TARGET,
    )
    assert small == []
    assert site.evaluate("document.documentElement.scrollWidth") == PHONE["width"]
    top = site.locator(".log-ask").first.bounding_box()["y"]
    assert top <= PHONE["height"] * 0.3


def edited(docs, **head):
    return {**docs, "log-s1.json": {**docs["log-s1.json"], **head}}


def asks(docs, **change):
    return [{**a, **change} for a in docs["log-s1.json"]["asks"]]


def test_older_asks_are_said_when_none_is_listed_and_no_zero_is_shown(site):
    site.docs = edited(site.docs, asks=[], older=12)
    site.log()
    expect(site.locator(".log-older")).to_contain_text("12 older asks may still wait")
    expect(chip(site, "Waits on you")).to_have_text("Waits on you+")
    expect(site.locator("#log")).not_to_contain_text("No open ask found")


def test_the_first_words_say_what_waits(site):
    site.log()
    expect(says(site)).to_contain_text("1 thing waits on you. 7 messages since")


def test_a_message_with_an_open_ask_says_so_where_it_stands(site):
    site.log()
    row_ = site.locator(".log-row.waits").first
    expect(row_).to_contain_text("Still waits on you")
    site.goto("about:blank")
    site.docs = edited(
        site.docs, asks=asks(site.docs, state="answered", settled_at=at(100))
    )
    site.log()
    expect(
        site.locator(".log-row", has_text="You answered at 10:20").first
    ).to_be_visible()
    expect(site.locator(".log-row.waits")).to_have_count(0)


def test_what_is_still_open_comes_before_what_was_answered(site):
    (ask,) = site.docs["log-s1.json"]["asks"]
    other = {**ask, "id": "x", "state": "answered", "settled_at": at(100)}
    site.docs = edited(site.docs, asks=[ask, other])
    for doc in site.docs.values():
        for m in doc.get("messages") or ():
            if m["asks"]:
                m["asks"] = [*m["asks"], "x"]
    site.log()
    row_ = site.locator(".log-row.waits").first
    expect(row_.locator("b")).to_have_text("Part of it still waits on you")
    expect(row_.locator(".log-note")).to_have_text("Another part: you answered at 10:20.")


def test_an_ask_says_what_to_do_with_its_words_and_shows_its_message(site):
    site.log()
    card = site.locator(".log-ask")
    expect(card.locator(".log-copy")).to_contain_text("Reply with")
    expect(card.locator("a", has_text="Open session")).to_be_visible()
    card.locator("summary").click()
    expect(card.locator(".log-whole")).to_contain_text("a test holds it now")


def test_a_day_that_is_not_there_is_named_and_can_be_asked_for_again(site):
    older = site.docs["log-s1.json"]["days"][-1]["document"]
    good = site.docs.pop(older)
    site.log()
    site.locator("button", has_text="earlier message").click()
    expect(site.locator(".log-lost")).to_contain_text("2 messages")
    site.docs[older] = good
    site.locator(".log-lost button").click()
    expect(site.locator(".log-lost")).to_have_count(0)
    expect(site.locator(".log-row", has_text="The menu is drawn")).to_be_visible()


def test_oldest_first_starts_at_the_oldest(site):
    site.log("&oldest=1")
    expect(site.locator(".log-row").first).to_contain_text("The menu is drawn")
    site.locator("button", has_text="later message").click()
    expect(site.locator(".log-row", has_text="stay as they are")).to_be_visible()


def without_answers(docs, day):
    day["kinds"]["answers"] = 0
    for m in docs[day["document"]]["messages"]:
        m["answers"] = False


def test_a_filter_goes_on_to_the_day_that_has_some_and_then_offers_no_more(site):
    newest, oldest = site.docs["log-s1.json"]["days"]
    without_answers(site.docs, newest)
    site.log("&kinds=answers")
    expect(says(site)).to_contain_text("1 of 1 answer shown")
    expect(site.locator(".log-row")).to_have_count(1)
    expect(site.locator(".log-foot button")).to_have_count(0)
    without_answers(site.docs, oldest)
    site.goto("about:blank")
    site.log("&kinds=answers")
    expect(site.locator(".log-part")).to_contain_text("None found since")


def test_folds_stay_open_when_more_is_loaded(site):
    site.log()
    site.locator(".log-quiet > summary").click()
    site.locator(".log-quiet .log-row").first.locator("summary").click()
    site.locator("button", has_text="earlier message").click()
    expect(site.locator(".log-row", has_text="The menu is drawn")).to_be_visible()
    expect(site.locator(".log-quiet .log-row .log-whole")).to_be_visible()


def test_a_log_that_is_no_longer_kept_up_says_so(site):
    now = datetime.now(timezone.utc)
    checks = (
        ({"at": now.isoformat(), "behind": []}, "Checked "),
        ({"at": now.isoformat(), "behind": ["log-s1"]}, "This log is behind"),
        ({"at": (now - timedelta(hours=5)).isoformat()}, "5 hours ago"),
    )
    for doc, words in checks:
        site.goto("about:blank")
        site.docs["log-checked.json"] = {"v": 1, **doc}
        site.log()
        expect(site.locator(".log-says").nth(1)).to_contain_text(words)


def test_an_opened_message_begins_with_the_words_that_were_tapped(site):
    site.log()
    message = site.locator(".log-row", has_text="An index fixes it.")
    message.locator("summary").click()
    text = message.locator(".log-whole").inner_text()
    assert text.index("An index fixes it") < text.index("It opens every file")


def test_every_wording_joined_to_an_ask_is_read_on_its_card(site):
    site.docs = edited(site.docs, asks=asks(site.docs, also=["May I delete the lot?"]))
    site.log()
    site.locator(".log-ask summary").click()
    expect(site.locator(".log-ask details")).to_contain_text("May I delete the lot?")
    expect(site.locator(".log-ask .log-whole")).to_be_visible()


def test_an_order_turned_while_a_day_loads_starts_at_its_own_end(site):
    newest = site.docs["log-s1.json"]["days"][0]["document"]
    held = []
    site.route(f"**/{newest}", lambda route: held.append(route))
    site.log()
    chip(site, "Newest first").click()
    expect(site.locator(".log-row").first).to_contain_text("The menu is drawn")
    held[0].fulfill(body=json.dumps(site.docs[newest]), content_type="application/json")
    site.wait_for_timeout(200)
    expect(site.locator(".log-lost")).to_have_count(0)
    expect(site.locator(".log-row")).to_have_count(2)
    expect(site.locator("button", has_text="later message")).to_be_visible()


def test_a_missing_day_that_fails_again_says_why_in_its_own_place(site):
    older = site.docs["log-s1.json"]["days"][-1]["document"]
    site.docs.pop(older)
    site.log()
    site.locator("button", has_text="earlier message").click()
    site.docs[older] = 503
    site.locator(".log-lost button").click()
    expect(site.locator(".log-lost")).to_contain_text("the server answered 503")
    expect(site.locator("button", has_text="Try again")).to_have_count(1)


def test_a_log_with_no_word_of_when_it_was_checked_says_that(site):
    site.log()
    expect(site.locator(".log-says").nth(1)).to_contain_text("is not known")


def test_a_long_list_of_asks_is_told_in_a_few_and_read_a_page_at_a_time(site):
    (ask,) = site.docs["log-s1.json"]["asks"]
    many = [
        {**ask, "id": f"{state}{n}", "state": state, "last": at(100 + n)}
        for state, count in (("open", 9), ("unsure", 50))
        for n in range(count)
    ]
    site.docs = edited(site.docs, asks=many, older=5)
    site.log()
    expect(says(site)).to_contain_text("9 things wait on you, others may.")
    expect(chip(site, "Waits on you")).to_have_text("Waits on you9+")
    expect(site.locator(".log-ask")).to_have_count(7 + 3)
    expect(site.locator(".log-rest").first).to_contain_text("2 more that wait on you")
    site.locator(".log-rest", has_text="47 more that may").locator("summary").click()
    expect(site.locator(".log-ask")).to_have_count(7 + 3 + 20)
    site.locator("button", has_text="Show 20 more of 27").click()
    site.locator("button", has_text="Show 7 more of 7").click()
    expect(site.locator(".log-ask")).to_have_count(7 + 50)


def test_a_link_to_a_session_is_a_link_in_bold_and_with_safaris_scheme(site):
    url = "x-safari-https://claude.ai/code/session_y"
    text = f"**[menu-bar]({url}) is done** and [the page]({url}) waits. See {url}."
    site.docs = documents([(20, "", text)])
    site.log()
    message = site.locator(".log-row")
    expect(message.locator(".log-say")).to_contain_text("menu-bar is done and the page")
    message.locator("summary").click()
    links = message.locator(".log-whole a")
    expect(links).to_have_count(3)
    assert links.first.inner_text() == "menu-bar"
    # Playwright's phone here is no iPhone: the scheme is taken off where nothing knows it
    assert {a.get_attribute("href") for a in links.all()} == {url[len("x-safari-") :]}
    assert message.locator(".log-whole b a").count() == 1
