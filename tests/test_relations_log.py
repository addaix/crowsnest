"""One session's log on the relations page (``data/relations/log.js``), in a real browser.

An invented session, its documents made by :mod:`crowsnest.session_logs` as a publish makes
them, on a site that is only here (every request is answered by the test)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from browsers import expect

from crowsnest import local_app, told, tools
from crowsnest import relations as R
from crowsnest import session_logs as logs
from crowsnest.config import relations_settings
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


def out_of_sight(page):
    page.evaluate("Object.defineProperty(document, 'hidden', {get: () => true})")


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
    out_of_sight(site)  # so it does not find the day by itself first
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


# ---------- a log that changes while it is read ----------

EARLY = [(300, "", "The menu is drawn. Reply `yes to the menu`.")]
#: The same log a run later: the first ask was answered and made again, and there is another.
LATER = [
    *EARLY,
    (200, "yes to the menu", "The menu is in."),
    (30, "", "Rotate the key: reply `rotate the key`."),
]


def checked(docs, minutes=1):
    when = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    revs = {"log-s1": docs["log-s1.json"]["rev"]}
    return {"log-checked.json": {"v": 1, "at": when, "behind": [], "revs": revs}}


def served(turns, minutes=1):
    docs = documents(turns)
    return {**docs, **checked(docs, minutes)}


def comes_back(page):
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


def looks_until(page, seen):
    """Back in sight until ``seen()``: a look that began before the files changed may
    still be under way, and then this one is not made."""
    for _ in range(100):
        comes_back(page)
        page.wait_for_timeout(50)
        if seen():
            return
    raise AssertionError("no look found what changed")


def test_a_log_left_open_takes_what_is_new_when_it_is_back_in_sight(site):
    site.docs = served(EARLY)
    site.log()
    expect(site.locator(".log-ask")).to_have_count(1)
    site.docs = served(LATER, minutes=0)
    comes_back(site)
    expect(site.locator(".log-ask")).to_contain_text("Rotate the key")
    expect(site.locator(".log-row")).to_have_count(3)


def test_what_is_new_never_moves_what_is_being_read(site):
    site.docs = served(EARLY)
    site.log()
    site.locator(".log-row summary").click()
    site.docs = served(LATER, minutes=0)
    comes_back(site)
    offer = site.get_by_role("button", name="The log has changed. Show it")
    expect(offer).to_be_visible()
    expect(site.locator(".log-row")).to_have_count(1)
    comes_back(site)
    offer.click()
    expect(site.locator(".log-ask")).to_contain_text("Rotate the key")
    expect(offer).to_have_count(0)


def test_a_filter_shows_the_newer_log_that_was_offered(site):
    site.docs = served(EARLY)
    site.log()
    site.locator(".log-row summary").click()
    site.docs = served(LATER, minutes=0)
    comes_back(site)
    expect(site.locator(".log-new")).to_be_visible()
    chip(site, "Waits on you").click()
    expect(site.locator(".log-ask")).to_contain_text("Rotate the key")


def test_a_log_nobody_touches_is_looked_at_each_minute_and_says_when_it_is_late(site):
    site.clock.install(time=datetime.now(timezone.utc))
    site.docs = served(EARLY)
    site.log()
    expect(site.locator(".log-fresh")).to_contain_text("Checked")
    site.docs = served(LATER, minutes=0)
    site.clock.run_for(61_000)
    expect(site.locator(".log-ask")).to_contain_text("Rotate the key")
    site.docs = {}  # nothing answers any more: what is shown stays, and its age is said
    site.clock.run_for(2 * 3600_000)
    expect(site.locator(".log-fresh b")).to_contain_text("2 hours ago")
    expect(site.locator(".log-ask")).to_have_count(1)


def test_a_check_that_was_read_is_not_claimed_for_a_log_that_was_not(site):
    site.docs = served(EARLY, minutes=50)
    site.log()
    before = site.locator(".log-fresh").inner_text()
    site.docs = {**served(LATER, minutes=0), "log-s1.json": 500}
    asked = len(site.asked)
    comes_back(site)
    while "log-s1.json" not in site.asked[asked:]:
        site.wait_for_timeout(20)
    site.wait_for_timeout(100)
    assert site.locator(".log-fresh").inner_text() == before


def mixed(turns):
    """A day of a later run beside the head of an earlier one, as a page can find them
    while the files are being sent."""
    old, new = served(EARLY), served(turns)
    return {**new, "log-s1.json": old["log-s1.json"]}, new


def test_an_ask_the_head_does_not_know_yet_may_wait(site):
    site.docs, whole = mixed(LATER)
    site.log()
    asks = site.locator(".log-row", has_text="Rotate the key")
    expect(asks).to_contain_text("May still wait on you")
    site.docs = whole
    looks_until(site, lambda: "Still waits on you" in asks.inner_text())
    expect(asks).to_contain_text("Still waits on you")


def test_an_ask_made_again_after_its_answer_does_not_read_as_answered(site):
    docs = documents(
        [
            (300, "", "The menu is drawn. Reply `yes to the menu`."),
            (200, "yes to the menu", "The menu is in."),
        ]
    )
    head = docs["log-s1.json"]
    (ask,) = head["asks"]
    assert ask["state"] == "answered"
    day = docs[head["days"][0]["document"]]
    (first,) = [m for m in day["messages"] if m["asks"]]
    day["messages"].insert(0, {**first, "id": "again", "at": at(20)})
    site.docs = docs
    site.log()
    rows = site.locator(".log-row", has_text="The menu is drawn")
    expect(rows).to_have_count(2)
    told_first = site.locator(f'.log-row:has(time[datetime="{at(300)}"])')
    told_again = site.locator(f'.log-row:has(time[datetime="{at(20)}"])')
    expect(told_first).to_contain_text("You answered at")
    expect(told_again).to_contain_text("May still wait on you")
    expect(told_again).not_to_contain_text("You answered")


LONG = "\n\n".join(f"Paragraph {n}, read slowly." for n in range(80))
MORE = [*LATER, (5, "", "Pick a colour: reply `blue`.")]


def top_of(page, words):
    return page.locator(".log-row", has_text=words).bounding_box()["y"]


def offered(page):
    return page.locator(".log-new")


def test_the_offer_moves_nothing_and_neither_does_a_drawing_nobody_asked_for(site):
    site.docs = served(EARLY)
    site.log()
    site.locator(".log-row summary").click()
    before = top_of(site, "The menu is drawn")
    site.docs = served(LATER, minutes=0)
    comes_back(site)
    expect(offered(site)).to_be_visible()
    assert top_of(site, "The menu is drawn") == before
    words, button = says(site).bounding_box(), offered(site).bounding_box()
    assert button["y"] > words["y"] + words["height"]  # what waits is never covered
    site.keyboard.press("Control+k")  # the search, opened and closed again
    site.keyboard.press("Escape")
    site.wait_for_timeout(200)
    expect(offered(site)).to_be_visible()
    expect(site.locator(".log-row")).to_have_count(1)


@pytest.mark.parametrize("reading", ["scrolled", "selected"])
def test_a_log_that_is_read_without_opening_anything_is_left_alone(site, reading):
    turns = [(100 - n, "", f"Message number {n}. " * 30) for n in range(12)]
    site.docs = served(turns)
    site.log()
    expect(site.locator(".log-row")).to_have_count(12)
    if reading == "scrolled":
        site.evaluate("window.scrollTo(0, 300)")
    else:
        site.evaluate(
            "getSelection().selectAllChildren(document.querySelector('.log-say'))"
        )
    site.docs = served([*turns, (5, "", "Pick: reply `blue`.")], minutes=0)
    comes_back(site)
    expect(offered(site)).to_be_visible()
    expect(site.locator(".log-row")).to_have_count(12)


def test_loading_earlier_messages_keeps_the_place_in_a_long_open_one(site):
    site.docs = documents([(1500, "", "Older thing. " * 40), (20, "", LONG)])
    site.log()
    site.locator(".log-row summary").click()
    expect(site.locator(".log-whole")).to_be_visible()
    site.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    was = site.evaluate("window.scrollY")
    assert was > 1000
    site.locator(".log-foot .btn").click()
    expect(site.locator(".log-row")).to_have_count(2)
    assert abs(site.evaluate("window.scrollY") - was) < 2


@pytest.mark.parametrize("first", [{}, {"log-s1.json": 502}])
def test_a_log_that_was_not_there_is_looked_for_again(site, first):
    site.clock.install(time=datetime.now(timezone.utc))
    site.docs = first
    site.log()
    expect(site.locator("#log button", has_text="Try again")).to_be_visible()
    site.docs = served(EARLY)
    site.clock.run_for(61_000)
    expect(site.locator(".log-ask")).to_have_count(1)
    expect(site.locator("#log button", has_text="Try again")).to_have_count(0)


def test_an_offer_is_not_read_again_each_minute_and_a_later_one_is(site):
    site.clock.install(time=datetime.now(timezone.utc))
    site.docs = served(EARLY)
    site.log()
    site.locator(".log-row summary").click()
    site.docs = served(LATER, minutes=0)
    site.clock.run_for(61_000)
    expect(offered(site)).to_be_visible()
    asked = len(site.asked)
    for _ in range(5):
        site.clock.run_for(60_000)
        site.wait_for_timeout(50)
    assert set(site.asked[asked:]) == {"log-checked.json"}
    site.docs = served(MORE, minutes=0)
    site.clock.run_for(61_000)
    while "log-s1.json" not in site.asked[asked:]:
        site.wait_for_timeout(20)
    site.wait_for_timeout(200)
    offered(site).locator("button").click()
    expect(site.locator(".log-ask")).to_have_count(2)


def test_what_was_offered_takes_its_place_once_nobody_reads(site):
    site.docs = served(EARLY)
    site.log()
    site.locator(".log-row summary").click()
    site.docs = served(LATER, minutes=0)
    comes_back(site)
    expect(offered(site)).to_be_visible()
    site.locator(".log-row summary").click()
    looks_until(site, lambda: offered(site).count() == 0)
    expect(site.locator(".log-ask")).to_contain_text("Rotate the key")


def test_a_filter_shows_its_list_from_the_top_and_back_returns_to_the_place(site):
    turns = [(100 - n, "", f"Message number {n}. " * 30) for n in range(12)]
    site.docs = documents([(110, "Why?", "Because."), *turns])
    site.log()
    expect(site.locator(".log-row")).to_have_count(13)
    site.evaluate("window.scrollTo(0, 800)")
    chip(site, "Answers").click()
    expect(site.locator(".log-row")).to_have_count(1)
    assert site.evaluate("window.scrollY") == 0
    site.go_back()
    expect(site.locator(".log-row")).to_have_count(13)
    site.wait_for_function("Math.abs(window.scrollY - 800) < 2")


def test_a_day_asked_for_while_the_newer_log_is_read_is_shown(site):
    turns = [(1500, "", "Older thing. " * 40), *EARLY]
    site.docs = served(turns)
    site.log()
    expect(site.locator(".log-ask")).to_have_count(1)
    new = served([*turns, (30, "", "Rotate the key: reply `rotate it`.")], minutes=0)
    held = {day["document"]: [] for day in new["log-s1.json"]["days"]}
    site.context.route(
        re.compile("|".join(map(re.escape, held))),
        lambda route: held[route.request.url.rpartition("/")[2]].append(route),
    )
    site.docs = new
    comes_back(site)
    newest, older = held
    for name in (newest, older):
        while not held[name]:
            site.wait_for_timeout(20)
        if name == newest:
            site.evaluate("document.querySelector('.log-foot .btn').click()")
    for name in (newest, older):
        held[name][0].fulfill(body=json.dumps(new[name]), content_type="application/json")
        site.wait_for_timeout(200)
    site.context.unroute(re.compile("|".join(map(re.escape, held))))
    expect(site.locator(".log-row", has_text="Older thing")).to_be_visible()
    looks_until(site, lambda: site.locator(".log-ask").count() == 2)
    expect(site.locator(".log-foot")).to_contain_text("all the log holds")


def test_nothing_is_asked_for_while_the_page_is_out_of_sight(site):
    site.clock.install(time=datetime.now(timezone.utc))
    site.docs = served(EARLY)
    site.log()
    expect(site.locator(".log-ask")).to_have_count(1)
    out_of_sight(site)
    asked = len(site.asked)
    comes_back(site)
    site.clock.run_for(3 * 60_000)
    site.wait_for_timeout(200)
    assert len(site.asked) == asked


def test_a_check_made_for_another_log_than_the_one_read_is_not_claimed(site):
    """The head came from before a send and the check from after it."""
    old, new = served(EARLY), served(LATER, minutes=0)
    held = []
    site.docs = {**old, "log-checked.json": new["log-checked.json"]}
    site.context.route("**/log-checked.json", lambda route: held.append(route))
    site.log()
    expect(site.locator(".log-ask")).to_have_count(1)
    site.context.unroute("**/log-checked.json")
    site.docs = {**site.docs, "log-s1.json": 503}
    held[0].fulfill(
        body=json.dumps(new["log-checked.json"]), content_type="application/json"
    )
    while site.asked.count("log-s1.json") < 2:  # it looks at once, and cannot read it
        site.wait_for_timeout(20)
    site.wait_for_timeout(100)
    expect(site.locator(".log-fresh")).not_to_contain_text("Checked")
    site.docs = new
    looks_until(site, lambda: "Checked" in site.locator(".log-fresh").inner_text())
    expect(site.locator(".log-row", has_text="Rotate the key")).to_be_visible()


def test_a_filter_pressed_while_the_newer_log_is_read_wins(site):
    site.docs = served(EARLY)
    site.log()
    expect(site.locator(".log-ask")).to_have_count(1)
    held = []
    site.context.route("**/log-s1.json", lambda route: held.append(route))
    new = served(LATER, minutes=0)
    site.docs = new
    comes_back(site)
    while not held:
        site.wait_for_timeout(20)
    chip(site, "Newest first").click()
    held[0].fulfill(body=json.dumps(new["log-s1.json"]), content_type="application/json")
    site.wait_for_timeout(200)
    expect(chip(site, "Oldest first")).to_be_visible()
    site.context.unroute("**/log-s1.json")
    comes_back(site)
    expect(site.locator(".log-ask")).to_contain_text("Rotate the key")


def test_the_first_messages_of_an_empty_log_are_shown(site):
    docs = served(EARLY)
    empty = {**docs["log-s1.json"], "days": [], "asks": [], "rev": "empty"}
    site.docs = {"log-s1.json": empty, **checked({"log-s1.json": empty})}
    site.log()
    expect(site.locator(".log-fresh")).to_be_visible()
    site.docs = served(LATER, minutes=0)
    comes_back(site)
    expect(site.locator(".log-row")).to_have_count(3)


def test_a_day_that_arrives_after_its_head_is_found_without_a_tap(site):
    new = served(EARLY)
    day = new["log-s1.json"]["days"][0]["document"]
    site.docs = {name: doc for name, doc in new.items() if name != day}
    site.log()
    expect(site.locator(".log-lost")).to_have_count(1)
    site.docs = new
    looks_until(site, lambda: site.locator(".log-row").count() == 1)
    expect(site.locator(".log-lost")).to_have_count(0)


def test_a_log_that_comes_late_is_not_shown_in_the_place_of_another(site):
    other = documents([(20, "", "The kite flies. Reply `higher`.")])
    names = {n: n.replace("log-s1", "log-s2") for n in other}
    text = json.dumps(other).replace("log-s1", "log-s2")
    late = []
    site.docs = {**site.docs, **json.loads(text)}
    assert set(names.values()) <= set(site.docs)
    site.context.route("**/log-s1.json", lambda route: late.append(route))
    site.log()
    while not late:
        site.wait_for_timeout(20)
    site.evaluate("location.hash = '#lens=log&log=session:s2'")
    expect(site.locator(".log-ask")).to_contain_text("higher")
    late[0].fulfill(
        body=json.dumps(site.docs["log-s1.json"]), content_type="application/json"
    )
    site.wait_for_timeout(200)
    expect(site.locator(".log-ask")).to_contain_text("higher")
    expect(site.locator(".log-ask")).to_have_count(1)


# ---------- documents that are not as they should be ----------


def test_a_head_that_counts_no_kinds_claims_no_zero_and_hides_nothing(site):
    """As the version before this page wrote them."""
    docs = documents(TURNS)
    head = docs["log-s1.json"]
    del head["since"], head["rev"]
    for day in head["days"]:
        del day["kinds"], day["rev"]
    site.docs = docs
    site.log()
    expect(says(site)).not_to_contain_text("Invalid")
    expect(chip(site, "Answers")).to_have_text("Answers")
    chip(site, "Answers").click()
    expect(site.locator(".log-row")).to_have_count(1)
    expect(says(site)).to_contain_text("1 message shown")


def test_an_ask_in_a_state_this_page_does_not_know_may_wait(site):
    for state in ("held", None):
        site.goto("about:blank")
        site.docs = documents(EARLY)
        site.docs["log-s1.json"]["asks"][0]["state"] = state
        site.log()
        expect(site.locator(".log-ask")).to_contain_text("May still wait on you")


def test_a_field_that_is_missing_costs_no_more_than_itself(site):
    head = site.docs["log-s1.json"]
    for key in ("said_in", "also", "refs", "commands", "settled_by", "settled_at"):
        head["asks"][0][key] = None
    head["session"] = None
    site.log()
    expect(site.locator(".log-ask")).to_have_count(1)
    expect(site.locator(".log-row").first).to_be_visible()


def test_a_file_that_cannot_be_read_is_an_error_and_never_an_empty_log(site):
    good = site.docs
    newest = good["log-s1.json"]["days"][0]["document"]
    for name, bad, words in (
        ("log-s1.json", {"v": 1, "days": []}, "its file cannot be read"),
        ("log-s1.json", {**good["log-s1.json"], "v": 2}, "older than the log"),
        (newest, {"v": 1}, "its file cannot be read"),
        (newest, {**good[newest], "v": 2}, "older than the log"),
    ):
        site.goto("about:blank")
        site.docs = {**good, name: bad}
        site.log()
        expect(site.locator(".log-failed")).to_contain_text(words)


def test_a_check_without_a_readable_time_is_not_known(site):
    site.docs = {**site.docs, "log-checked.json": {"v": 1, "at": "soon"}}
    site.log()
    expect(site.locator(".log-fresh")).to_contain_text("is not known")


def test_a_link_to_the_log_of_a_session_that_is_gone_says_so(site):
    site.goto(f"{SITE}/#lens=log&log=session:gone")
    expect(says(site)).to_contain_text("no longer on this page")
    expect(site.locator("#log h1")).to_have_text("Log")
    assert site.asked == []
    site.locator(".log-back").click()
    expect(site.locator("#inbox")).to_be_visible()


# ---------- the asks ----------


def asks_that_may(site, **changes):
    """A log of five asks that may wait; ``changes`` are laid on the one asked first."""
    turns = [(100 - n, "", f"Reply `word number {n}`.") for n in range(5)]
    site.docs = documents(turns)
    asks = sorted(site.docs["log-s1.json"]["asks"], key=lambda a: a["last"])
    for ask in asks:
        ask.update(state="unsure", replies=[], commands=[], refs=[])
    asks[0].update(text="Rotate the key.", **changes)
    site.log()


def test_of_those_that_may_wait_one_that_says_what_to_do_comes_first(site):
    asks_that_may(site, replies=["rotate the key"])
    expect(site.locator(".log-ask").first).to_contain_text("Rotate the key.")


def test_one_that_something_typed_since_may_have_answered_does_not(site):
    asks_that_may(site, replies=["rotate the key"], typed_after=True)
    expect(site.locator(".log-ask").first).not_to_contain_text("Rotate the key.")
    site.locator(".log-rest > summary").click()
    last = site.locator(".log-ask", has_text="Rotate the key.")
    expect(last).to_contain_text("You wrote since; it may be answered.")


def test_the_last_asked_comes_first(site):
    asks_that_may(site)
    expect(site.locator(".log-ask").first).to_contain_text("word number 4")


def test_an_ask_that_was_settled_says_by_what(site):
    docs = documents(EARLY)
    docs["log-s1.json"]["asks"][0].update(
        state="settled",
        settled_at=at(100),
        settled_by="https://github.com/acme/widget/issues/7",
    )
    site.docs = docs
    site.log()
    expect(site.locator(".log-note")).to_contain_text("acme/widget#7 was closed")


def test_only_web_addresses_become_buttons(site):
    ask = site.docs["log-s1.json"]["asks"][0]
    ask["refs"] = ["javascript:alert(1)", "https://github.com/acme/widget/issues/7"]
    site.docs["log-s1.json"]["session"]["session_url"] = "javascript:alert(2)"
    site.log()
    expect(site.locator(".log-ask .log-acts a")).to_have_text(["acme/widget#7"])
    assert site.locator('#log a[href^="javascript" i]').count() == 0


def test_how_far_a_long_list_was_read_is_kept_when_the_log_is_drawn_again(site):
    turns = [(5000, "", "Begin.")]
    turns += [(900 - n, "", f"Reply `word number {n}`.") for n in range(60)]
    site.docs = documents(turns)
    site.log()
    site.locator(".log-rest > summary").click()
    site.locator(".log-rest .btn").click()
    count = site.locator(".log-ask").count()
    site.locator(".log-foot .btn").click()
    expect(site.locator(".log-foot")).to_contain_text("all the log holds")
    assert site.locator(".log-ask").count() == count


def test_a_filter_pressed_while_a_day_loads_goes_on_to_the_day_that_has_some(site):
    waiting = []
    site.docs = documents(
        [
            (1500 * 3, "Why?", "Because."),
            (1500 * 2, "", "Nothing to see. " * 30),
            (20, "", "The index is built. " * 30),
        ]
    )
    middle = site.docs["log-s1.json"]["days"][1]["document"]
    site.context.route(f"**/{middle}", lambda route: waiting.append(route))
    site.log()
    site.locator(".log-foot .btn").click()
    while not waiting:
        site.wait_for_timeout(20)
    chip(site, "Answers").click()
    waiting.pop().fulfill(
        body=json.dumps(site.docs[middle]), content_type="application/json"
    )
    expect(site.locator(".log-row")).to_have_count(1)
    expect(says(site)).to_contain_text("1 of 1 answer shown")


# ---------- links, and lines made to be slow ----------


@pytest.mark.parametrize(
    "link, where",
    [
        ("[claude.ai](https://evil.example/x)", "(evil.example)"),
        ("[claude.ai](x-safari-https://evil.example/x)", "(evil.example)"),
        ("[claude.ai](https://claude.ai@evil.example/x)", "(evil.example)"),
        ("[claude.ai](https://e.ai/x)", "(e.ai)"),
    ],
)
def test_a_label_cannot_pass_for_another_address(site, link, where):
    site.docs = documents([(20, "", f"See {link} now.")])
    site.log()
    site.locator(".log-row summary").click()
    expect(site.locator(".log-whole .goes")).to_contain_text(where)


@pytest.mark.parametrize("scheme", ["https", "x-safari-https"])
def test_an_address_with_a_backslash_is_no_link(site, scheme):
    bad = rf"[claude.ai]({scheme}://evil.example\@claude.ai/code)"
    site.docs = documents([(20, "", f"See {bad} now.")])
    site.log()
    site.locator(".log-row summary").click()
    expect(site.locator(".log-whole")).to_contain_text("claude.ai")
    for link in site.locator(".log-whole a").all():
        assert link.inner_text().startswith(f"{scheme}://evil.example")


@pytest.mark.parametrize("part", ["[", "[a ", "[a](https://b", "**", "`a"])
def test_a_line_made_to_be_slow_is_drawn_at_once(site, part):
    """The page's own work on it. How long the browser takes to lay out such a line is the
    browser's and the font's: Chromium on a Mac needs seconds for 59,000 asterisks."""
    site.docs = documents([(20, "", part * (59_000 // len(part)))])
    site.log()
    expect(site.locator(".log-row")).to_have_count(1)
    spent, drawn = site.evaluate(
        """() => { const row = document.querySelector('.log-row'), t = performance.now();
        row.open = true; row.dispatchEvent(new Event('toggle'));
        const spent = performance.now() - t, whole = row.querySelector('.log-whole');
        const drawn = whole.textContent.length;
        whole.remove(); row.open = false; return [spent, drawn]; }"""
    )
    assert drawn > 25_000 and spent < 1000


def test_an_iphone_gets_the_link_that_opens_in_safari(browser):
    url = "x-safari-https://claude.ai/code/session_y"
    docs = documents([(20, "", f"See [the page]({url}) now.")])
    agent = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)"
    with_logs = render_relations_page(R.relations([row()]), entry="map", logs="/logs")
    context = browser.new_context(user_agent=agent)

    def answer(route):
        name = route.request.url.rpartition("/")[2]
        if name in docs:
            return route.fulfill(
                body=json.dumps(docs[name]), content_type="application/json"
            )
        if name:
            return route.fulfill(status=404, body="no")
        return route.fulfill(body=with_logs, content_type="text/html")

    context.route("**/*", answer)
    page = context.new_page()
    page.goto(f"{SITE}/#lens=log&log=session:s1")
    page.locator(".log-row summary").click()
    expect(page.locator(".log-whole a")).to_have_attribute("href", url)
    context.close()


# ---------- which sessions have one ----------


def names_on(page):
    found = re.search(r'"names": ?(\{[^}]*\})', page)
    return json.loads(found[1]) if found else None


def test_only_this_machines_sessions_have_a_log():
    graph = R.relations([row(), row(session_id="s2", label="other")])
    for node in graph["nodes"]:
        if node["id"] == "session:s2":
            node["data"]["machine"] = "far"
    page = render_relations_page(graph, logs="/logs", machine="here")
    assert names_on(page) == {"session:s1": "log-s1"}
    assert names_on(render_relations_page(graph, machine="here")) is None


@pytest.mark.parametrize("bad", ["https://evil.example/logs/", "//evil.example/", "x"])
def test_logs_come_from_the_pages_own_site(tmp_path, bad):
    with pytest.raises(ValueError, match="this site"):
        render_relations_page(R.relations([row()]), logs=bad)
    config = tmp_path / "config.toml"
    config.write_text(f'[relations]\nlogs_href = "{bad}"\n')
    with pytest.raises(ValueError, match="logs_href"):
        relations_settings(path=config)


def test_the_page_this_machine_serves_itself_offers_no_log(monkeypatch):
    """It has no route for them."""
    asked = {}
    monkeypatch.setattr(
        tools, "relations_page", lambda **kw: asked.update(kw) or {"html": ""}
    )
    local_app.dflt_relations()
    assert asked["logs"] == ""
