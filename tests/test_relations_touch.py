"""The relations page on a phone: the map never takes the page's scroll.

A real browser with touch emulation and real touch gestures (through the DevTools
protocol), because that is the only way to see what a finger does. Skipped where
Playwright or its Chromium is not installed, so it runs on a developer's machine and
not in a bare CI job.

The failure this pins: the map filled the rest of the screen and took every touch, so a
swipe that began on it panned or zoomed the graph and nothing below it could be reached.
"""

from __future__ import annotations

import pytest
from browsers import missing

from crowsnest import relations as R
from crowsnest.relations_page import inbox_answers, render_relations_page

PHONE = {"width": 390, "height": 844}
TARGET = 44  # the least a thumb can hit, in CSS pixels


def _rows():
    def row(i, **more):
        return {
            "session_id": f"s{i}",
            "label": f"session-{i}",
            "status": "idle",
            "cwd": f"/w/place{i % 5}",
            "project": f"place{i % 5}",
            "repo_url": f"https://github.com/acme/place{i % 5}",
            **more,
        }

    rows = []
    for i in range(30):
        if i < 14:
            verdict = {
                "group": "needs_you",
                "why": ("decision", "action", "question")[i % 3],
                "reason": f"choose between the two ways of doing thing {i}",
                "source": "ledger:open questions",
                "said_at": "2026-01-01T11:00:00+00:00",
            }
        elif i < 18:
            verdict = {"group": "working", "reason": "Bash"}
        elif i < 24:
            verdict = {"group": "safe_to_close", "reason": "done"}
        else:
            verdict = {"group": "unclassified", "reason": ""}
        rows.append(row(i, verdict=verdict, status="busy" if 14 <= i < 18 else "idle"))
    return rows


@pytest.fixture(scope="module")
def finger(browser):
    """Skips where a made-up finger moves nothing at all (some headless builds): there a
    page that scrolls and one that does not look the same."""
    context = browser.new_context(viewport=PHONE, is_mobile=True, has_touch=True)
    page = context.new_page()
    page.set_content("<body style='margin:0'><div style='height:4000px'></div>")
    swipe(page, 195, 500)
    moved = page.evaluate("() => window.scrollY")
    context.close()
    if not moved:
        missing("a made-up finger scrolls nothing, not even a plain page")


@pytest.fixture
def phone(browser, tmp_path):
    doc = R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00")
    html = render_relations_page(doc, entry="hybrid", nav=[("Every session", "/all/")])
    target = tmp_path / "relations.html"
    target.write_text(html, encoding="utf-8")
    context = browser.new_context(
        viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(target.as_uri() + "#view=places")
    page.wait_for_timeout(900)
    page.errors = errors
    yield page
    context.close()


def swipe(page, x, y, *, up=300):
    """One finger down at ``(x, y)``, dragged up by ``up`` pixels, lifted."""
    cdp = page.context.new_cdp_session(page)

    def finger(kind, *points):
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": list(points)})

    # its own moves: `Input.synthesizeScrollGesture` scrolls nothing in newer builds
    finger("touchStart", {"x": x, "y": y})
    for step in range(1, 21):
        finger("touchMove", {"x": x, "y": y - up * step / 20})
        page.wait_for_timeout(16)
    finger("touchEnd")
    page.wait_for_timeout(400)


def centre(page, selector):
    box = page.locator(selector).bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def where(page):
    return page.evaluate(
        "() => ({y: window.scrollY, zoom: document.getElementById('cy').dataset.zoom,"
        " pan: document.getElementById('cy').dataset.pan})"
    )


@pytest.mark.parametrize("view", ["places", "all", "family"])
def test_a_swipe_that_starts_on_the_map_scrolls_the_page(finger, phone, view):
    # A short screen (a phone with its toolbars showing), so that every view has
    # something below the fold and a scroll can be told from no scroll.
    phone.set_viewport_size({"width": 390, "height": 560})
    phone.goto(phone.url.split("#")[0] + f"#view={view}")
    phone.reload()
    phone.wait_for_timeout(900)
    phone.locator("#cy").scroll_into_view_if_needed()
    before = where(phone)
    room = phone.evaluate(
        "() => document.documentElement.scrollHeight - window.innerHeight - window.scrollY"
    )
    assert room > 40, (
        "the page must have somewhere to scroll to for this to mean anything"
    )
    swipe(phone, *centre(phone, "#cy"))
    after = where(phone)
    assert after["y"] - before["y"] >= min(150, room - 2), (before, after, room)
    assert (after["zoom"], after["pan"]) == (before["zoom"], before["pan"])
    assert not phone.errors


def test_everything_below_the_map_can_be_reached(finger, phone):
    for _ in range(8):
        swipe(phone, 195, 500, up=400)
    edge = phone.evaluate(
        "() => [window.scrollY + window.innerHeight, document.documentElement.scrollHeight]"
    )
    assert edge[0] >= edge[1] - 1


def test_every_control_around_the_map_can_be_hit(phone):
    wide = phone.evaluate("() => document.documentElement.scrollWidth")
    assert wide <= PHONE["width"]
    names = phone.evaluate(
        """() => [...document.querySelectorAll('.restb, #forms .pick, #views .pick, #explore, #layers-open')]
            .filter(e => e.offsetParent).map(e => {
              e.scrollIntoView({block: 'center'});
              const r = e.getBoundingClientRect();
              const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
              return {what: e.id || e.textContent.trim().slice(0, 20), h: r.height,
                      inside: r.top >= 0 && r.bottom <= window.innerHeight,
                      hit: top === e || e.contains(top)};
            })"""
    )
    assert len(names) >= 6
    assert all(n["h"] >= TARGET and n["inside"] and n["hit"] for n in names), names


def zoom_at(page, view):
    """The map's zoom when the page is opened directly on ``view``."""
    page.goto(page.url.split("#")[0] + f"#view={view}")
    page.reload()
    page.wait_for_timeout(900)
    return float(where(page)["zoom"])


def chip(page, name):
    page.locator("#views .pick", has_text=name).tap()
    page.wait_for_timeout(900)
    return float(where(page)["zoom"])


def test_a_view_looks_the_same_however_it_was_reached(phone):
    """The Overview's frame is tall on a phone; the view after it must not be laid out
    for that frame, nor the Overview fitted to where the last view's marks were."""
    direct = {view: zoom_at(phone, view) for view in ("places", "all")}
    zoom_at(phone, "all")
    assert chip(phone, "Places") == pytest.approx(direct["places"], rel=0.05)
    assert chip(phone, "Overview") == pytest.approx(direct["all"], rel=0.05)
    assert chip(phone, "Places") == pytest.approx(direct["places"], rel=0.05)
    assert chip(phone, "Overview") == pytest.approx(direct["all"], rel=0.05)
    chip(phone, "Places")
    # back in a bounded frame, whatever height the Overview took
    assert phone.locator(".mapbox").bounding_box()["height"] <= 400


def test_what_was_chosen_while_expanded_stays_chosen_after_closing(phone):
    phone.locator("#explore").scroll_into_view_if_needed()
    phone.locator("#explore").tap()
    phone.wait_for_timeout(500)
    chip(phone, "Family")
    phone.locator("#explore-close").tap()
    phone.wait_for_timeout(600)
    assert "view=family" in phone.url and "explore" not in phone.url
    assert phone.locator('#views .pick[aria-pressed="true"]').inner_text() == "Family"


def test_a_tap_on_the_map_opens_a_mark_and_back_closes_it(phone):
    # nothing in focus: the map is drawn around you
    phone.goto(phone.url.split("#")[0] + "#view=focus")
    phone.reload()
    phone.wait_for_timeout(900)
    phone.locator("#cy").scroll_into_view_if_needed()
    y = phone.evaluate("() => window.scrollY")
    you = phone.evaluate(
        """() => { const box = document.getElementById('cy'), r = box.getBoundingClientRect();
                   const p = box._cyreg.cy.$id('owner:me').renderedPosition();
                   return [r.left + p.x, r.top + p.y]; }"""
    )
    phone.touchscreen.tap(*you)  # the mark that stands for you
    phone.wait_for_timeout(300)
    assert phone.locator("#sheet").is_visible() and "sel=" in phone.url
    assert phone.locator("#sheet h3").inner_text() == "you"  # the mark that was tapped
    phone.go_back()
    phone.wait_for_timeout(300)
    assert not phone.locator("#sheet").is_visible()
    assert abs(phone.evaluate("() => window.scrollY") - y) <= 1


def test_expand_gives_the_map_the_screen_until_back(phone):
    phone.locator("#explore").scroll_into_view_if_needed()
    y = phone.evaluate("() => window.scrollY")
    phone.locator("#explore").tap()
    phone.wait_for_timeout(500)
    box = phone.locator(".stage").bounding_box()
    assert (box["x"], box["y"], box["width"], box["height"]) == (0, 0, 390, 844)
    assert "explore=1" in phone.url
    assert phone.locator("#explore-close").bounding_box()["height"] >= TARGET
    phone.go_back()
    phone.wait_for_timeout(500)
    assert "explore" not in phone.url
    assert not phone.evaluate("() => document.body.classList.contains('exploring')")
    assert abs(phone.evaluate("() => window.scrollY") - y) <= 1
    assert not phone.errors


def test_expanded_the_map_takes_the_gestures(finger, phone):
    phone.locator("#explore").scroll_into_view_if_needed()
    phone.locator("#explore").tap()
    phone.wait_for_timeout(500)
    before = where(phone)
    swipe(phone, *centre(phone, "#cy"), up=160)
    after = where(phone)
    assert after["pan"] != before["pan"] and after["y"] == before["y"]
    assert not phone.errors


# --------------------------------------------------------------------------------------
# Navigation (#332): the bar's destinations, and Map and Board as forms of Sessions
# --------------------------------------------------------------------------------------


def lens_picks(page):
    return page.evaluate(
        "() => [...document.querySelectorAll('#lenses .pick')].map(e =>"
        " [e.textContent.trim(), e.getAttribute('aria-pressed')])"
    )


def form(page, name):
    page.locator(".forms .pick:visible", has_text=name).tap()
    page.wait_for_timeout(500)


def test_the_bar_holds_the_destinations_and_sessions_holds_map_and_board(phone):
    assert lens_picks(phone) == [["Inbox", "false"], ["Sessions", "true"]]
    switch = phone.locator(".maphead .forms .pick")
    assert switch.all_inner_texts() == ["Map", "Board"]
    assert all(e.bounding_box()["height"] >= TARGET for e in switch.all())

    def spot():
        box = phone.locator("#forms").bounding_box()
        return box["x"], round(box["y"] + phone.evaluate("() => window.scrollY"))

    on_map = spot()
    form(phone, "Board")
    assert (
        phone.get_attribute("body", "data-lens") == "board" and "lens=board" in phone.url
    )
    assert lens_picks(phone)[1] == ["Sessions", "true"]  # still the same place
    assert phone.locator("#forms .pick[aria-pressed=true]").inner_text() == "Board"
    assert spot() == on_map  # the switch stays under the finger (design review)
    assert phone.locator("#board details.card").count() > 0
    # Sessions brings back the form last used
    phone.locator("#lenses .pick", has_text="Inbox").tap()
    phone.wait_for_timeout(300)
    assert phone.get_attribute("body", "data-lens") == "inbox"
    phone.locator("#lenses .pick", has_text="Sessions").tap()
    phone.wait_for_timeout(300)
    assert phone.get_attribute("body", "data-lens") == "board"
    form(phone, "Map")
    assert phone.get_attribute("body", "data-lens") == "map"
    assert phone.locator("#views .pick", has_text="Needs you").count() == 0
    assert not phone.errors


def test_a_link_to_the_former_needs_you_view_opens_the_inbox_asks(inbox):
    """The map's Needs-you view listed what Inbox › Asks lists, and is gone (#332)."""
    inbox.goto(inbox.target.as_uri() + "#lens=map&view=needs")
    inbox.reload()
    inbox.wait_for_timeout(400)
    assert inbox.get_attribute("body", "data-lens") == "inbox"
    pressed = inbox.locator('#boxes .pick[aria-pressed="true"]').inner_text()
    assert pressed.startswith("Asks")
    # a link that opened a session's details keeps the map, in the Overview
    inbox.goto(inbox.target.as_uri() + "#lens=map&view=needs&sel=session:s1")
    inbox.reload()
    inbox.wait_for_timeout(600)
    assert inbox.get_attribute("body", "data-lens") == "map"
    assert inbox.locator('#views .pick[aria-pressed="true"]').inner_text() == "Overview"
    assert not inbox.errors


# --------------------------------------------------------------------------------------
# Reload: it asks whether a newer snapshot exists before it reloads
# --------------------------------------------------------------------------------------


def _answers(count=7):
    return inbox_answers(
        [
            {
                "question": f"Why is thing {i} slow?",
                "answer": f"Because of cause {i}. "
                + (
                    "\n\nIt is **the cache**: see [the run](https://example.org/run), "
                    "https://example.org/log. Not [this](javascript:alert(1)).\n\n"
                    "- first item\n- second item"
                    if i == 0
                    else "More words follow here. " * 30
                ),
                "a_gist": f"Cause {i}.",
                "state": "answered",
                "label": f"session-{i}",
                "session_url": f"https://claude.ai/code/s{i}",
                # two today, three this week, the rest older
                "answered_at": f"{'2026-01-01' if i < 2 else '2025-12-29' if i < 5 else '2025-12-01'}T10:{59 - i:02}:00+00:00",
                "unread": True,
                "item": f"item-{i}",
                "rev": f"rev-{i}",
            }
            for i in range(count)
        ],
        shown=5,
    )


@pytest.fixture
def inbox(browser, tmp_path):
    doc = R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00")
    html = render_relations_page(
        doc, entry="inbox", answers=_answers(), questions_href="/all/#questions"
    )
    target = tmp_path / "relations.html"
    target.write_text(html, encoding="utf-8")
    context = browser.new_context(
        viewport=PHONE,
        device_scale_factor=2,
        is_mobile=True,
        has_touch=True,
        timezone_id="UTC",
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(target.as_uri())
    page.wait_for_timeout(400)
    page.errors, page.target = errors, target
    yield page
    context.close()


def box(page, name):
    page.locator("#boxes .pick", has_text=name).tap()
    page.wait_for_timeout(250)


def counted(page):
    """The number each chip shows, by its name."""
    return page.evaluate(
        "() => Object.fromEntries([...document.querySelectorAll('#boxes .pick')].map("
        "(e) => [e.firstChild.textContent, e.querySelector('.n') ? "
        "Number(e.querySelector('.n').textContent) : null]))"
    )


def test_the_inbox_opens_on_what_waits_and_starts_high_on_a_phone(inbox):
    page = inbox
    assert page.get_attribute("body", "data-lens") == "inbox"
    # All has no number: things to do and things to read do not add up
    assert counted(page) == {"All": None, "Asks": 14, "Answers": 7}
    top = page.evaluate(
        "() => document.querySelector('#asks .row').getBoundingClientRect().top"
    )
    assert top < PHONE["height"] * 0.25, f"the first ask starts at {top} px"
    # both lanes are on the first screen, and the sentence the chips replace is not said
    assert page.locator("#answers h2").bounding_box()["y"] < PHONE["height"]
    assert not page.locator("#sentence").is_visible()
    assert page.locator("#asks .row").count() == 3
    assert page.locator("#answers .ans").count() == 2
    # the row that opens the rest says what a tap gives, and where the others are
    assert page.locator("#answers .to-all").inner_text() == "3 more answers on this page"
    assert "2 older unread answers" in page.locator("#answers .reg-note").inner_text()
    # what does not wait is there, folded, behind headings a thumb can hit
    folds = page.locator("#not-waiting details.fold")
    assert folds.count() == 3 and page.locator("#not-waiting details[open]").count() == 0
    assert all(b["height"] >= 44 for b in (f.bounding_box() for f in folds.all()))
    assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    assert page.errors == []


def test_an_empty_list_with_answers_left_elsewhere_does_not_say_there_are_none(
    browser, tmp_path
):
    doc = R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00")
    left = {"rows": [], "unread": 31, "asked": 40, "elsewhere": {"laptop": 30}}
    target = tmp_path / "relations.html"
    context = browser.new_context(viewport=PHONE)
    page = context.new_page()

    def shown(answers):
        html = render_relations_page(doc, entry="inbox", answers=answers)
        target.write_text(html, encoding="utf-8")
        page.goto(target.as_uri())
        return page.locator("#answers").inner_text()

    said = shown(left)
    assert "31 unread answers are not on this page: 30 on laptop." in said
    assert "No unread answers" not in said
    assert "No unread answers" in shown({"rows": [], "unread": 0, "asked": 40})
    context.close()


def test_each_chip_lists_what_it_counts(inbox):
    page = inbox
    entries = page.evaluate("history.length")
    page.locator("#asks .to-all").tap()  # "11 more asks" is the Asks chip
    page.wait_for_timeout(250)
    assert page.locator("#boxes .pick[aria-pressed=true]").inner_text().startswith("Asks")
    assert page.locator("#asks .row").count() == counted(page)["Asks"]
    assert page.locator("#answers").count() == 0
    assert page.evaluate("window.scrollY") == 0
    box(page, "Answers")
    assert "box=answers" in page.evaluate("location.hash")
    # the page carries the five newest; it counts all seven and says where the others are
    assert page.locator("#answers .ans").count() == 5
    assert page.locator("#answers h2 .count").inner_text() == "7 unread"
    assert page.locator("#answers h3").all_inner_texts() == ["TODAY", "THIS WEEK"]
    assert (
        "2 older unread answers are not on this page"
        in page.locator("#answers .reg-note").inner_text()
    )
    link = page.locator("#answers a.to-all")
    assert link.get_attribute("href") == "/all/#questions"
    assert link.get_attribute("target") == "_top"
    # a filter is the same screen: Back does not walk through them
    assert page.evaluate("history.length") == entries


def test_an_answer_opens_in_place_and_an_ask_opens_its_session(inbox):
    page = inbox
    first = page.locator("#answers .ans").first
    assert "You asked: Why is thing 0 slow?" in first.inner_text()
    assert first.locator(".ans-a").inner_text() == "Cause 0."
    first.locator("summary").tap()
    page.wait_for_timeout(200)
    assert first.locator(".ans-full").is_visible()
    words = first.locator(".ans-full")
    assert words.inner_text().startswith("Because of cause 0.")
    # what the session wrote reads as it was written, and only web addresses are links
    assert words.locator("b").inner_text() == "the cache"
    assert words.locator(".ans-item").all_inner_texts() == [
        "- first item",
        "- second item",
    ]
    assert [a.get_attribute("href") for a in words.locator("a").all()] == [
        "https://example.org/run",
        "https://example.org/log",
    ]
    assert "[this](javascript:alert(1))" in words.inner_text()
    # a link a session wrote says where it goes, beside its words
    assert words.locator(".goes").inner_text().strip() == "(example.org)"
    assert "**" not in first.locator("summary").inner_text()
    opened = first.locator(".ans-links a")
    assert opened.get_attribute("href") == "https://claude.ai/code/s0"
    assert opened.get_attribute("target") == "_blank"
    page.locator("#asks .row").first.tap()
    page.wait_for_timeout(300)
    assert page.locator("#sheet").is_visible()
    page.go_back()
    page.wait_for_timeout(300)
    assert not page.locator("#sheet").is_visible()
    assert page.get_attribute("body", "data-lens") == "inbox"


def test_a_link_to_the_docket_opens_the_inbox_and_no_questions_means_no_lane(
    browser, tmp_path
):
    doc = R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00")
    target = tmp_path / "relations.html"
    target.write_text(render_relations_page(doc, entry="map"), encoding="utf-8")
    context = browser.new_context(viewport=PHONE, is_mobile=True, has_touch=True)
    page = context.new_page()
    page.goto(target.as_uri() + "#lens=docket&box=answers")
    page.wait_for_timeout(400)
    assert page.get_attribute("body", "data-lens") == "inbox"
    # one lane: nothing to filter, so no chips; the lane's heading carries the count
    assert not page.locator("#boxes").is_visible()
    assert page.locator("#asks h2 .count").inner_text() == "14"
    assert page.locator("#asks .row").count() == 3  # an unknown box is "All"
    assert page.locator("#answers").count() == 0
    context.close()


def test_the_brief_leads_on_to_the_asks_it_left_out_and_to_the_unread_answers(
    browser, tmp_path
):
    doc = R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00")
    target = tmp_path / "relations.html"
    target.write_text(
        render_relations_page(doc, entry="hybrid", answers=_answers()), encoding="utf-8"
    )
    context = browser.new_context(viewport=PHONE, is_mobile=True, has_touch=True)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(target.as_uri())
    page.wait_for_timeout(400)
    assert page.get_attribute("body", "data-lens") == "map"
    ways = page.locator("#brief .onward .all")
    assert ways.all_inner_texts() == ["11 more asks", "7 unread answers"]
    # both on one line, each a full touch target, and the map still starts on screen
    tops = {round(ways.nth(i).bounding_box()["y"]) for i in range(2)}
    assert len(tops) == 1
    assert all(ways.nth(i).bounding_box()["height"] >= 44 for i in range(2))
    assert page.locator("#cy").bounding_box()["y"] < PHONE["height"]
    ways.nth(1).tap()
    page.wait_for_timeout(250)
    assert page.get_attribute("body", "data-lens") == "inbox"
    assert (
        page.locator("#boxes .pick[aria-pressed=true]").inner_text().startswith("Answers")
    )
    assert page.locator("#asks").count() == 0
    page.go_back()  # going on from the brief is an entry: Back is the brief again
    page.wait_for_timeout(250)
    assert page.get_attribute("body", "data-lens") == "map"
    assert not errors
    context.close()


def test_a_brief_with_nothing_more_to_lead_to_ends_at_its_asks(phone):
    # no questions were given: the one way on is to the rest of the asks, by its old name
    assert phone.locator("#brief .onward .all").all_inner_texts() == [
        "11 more in the inbox"
    ]


def test_an_embedded_assistant_at_its_prompt_is_not_an_ask(browser, tmp_path):
    bot = {
        "session_id": "bot",
        "label": "desk-bot",
        "status": "waiting",  # at its prompt: it waits on its application
        "cwd": "/w/place0",
        "project": "place0",
        "verdict": {
            "group": "assistant",
            "reason": "embedded assistant: speakingtube desk",
            "source": "assistant",
        },
    }
    doc = R.relations([*_rows(), bot], as_of="2026-01-01T12:00:00+00:00")
    target = tmp_path / "relations.html"
    target.write_text(render_relations_page(doc, entry="inbox"), encoding="utf-8")
    context = browser.new_context(viewport=PHONE, is_mobile=True, has_touch=True)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(target.as_uri() + "#sel=session:bot")
    page.wait_for_timeout(500)
    assert page.locator("#asks h2 .count").inner_text() == "14"  # the 14 asks, no more
    assert page.locator("#asks .row", has_text="desk-bot").count() == 0
    quiet = page.locator("#not-waiting .row", has_text="desk-bot")
    assert quiet.count() == 1
    # (in a folded list, so read what it holds, not what is drawn)
    assert "embedded assistant: speakingtube desk" in quiet.text_content()
    # its details name it for what it is, and draw no link to the owner
    assert page.locator("#sheet .sheet-head .chip").inner_text() == "assistant"
    assert "waits on you" not in page.locator("#sheet").inner_text().lower()
    assert not errors
    context.close()


@pytest.fixture
def served(browser, tmp_path):
    """The page behind a real HTTP server (one that says when the file was written)."""
    import functools
    import http.server
    import os
    import threading

    def write(as_of, *, later=0):
        doc = R.relations(_rows(), as_of=as_of)
        target = tmp_path / "relations.html"
        target.write_text(
            render_relations_page(doc, entry="hybrid", every=240), encoding="utf-8"
        )
        if later:
            stamp = target.stat().st_mtime + later
            os.utime(target, (stamp, stamp))

    write("2026-01-01T12:00:00+00:00")
    handler = functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(tmp_path)
    )
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    context = browser.new_context(
        viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True
    )
    page = context.new_page()
    page.goto(f"http://127.0.0.1:{server.server_address[1]}/relations.html#view=places")
    page.wait_for_timeout(900)
    page.write = write
    yield page
    context.close()
    server.shutdown()


def test_reload_says_so_when_there_is_nothing_newer_and_loads_what_is(served):
    page = served
    page.evaluate("() => { window.__same_document = true; }")
    page.locator("#fresh").tap()
    page.wait_for_timeout(700)
    # nothing newer: the page did not reload, and says why and when to expect one
    assert page.evaluate("() => window.__same_document") is True
    foot = page.locator("#foot").inner_text()
    assert "this is the latest snapshot there is" in foot
    assert "about every 4 min" in foot
    assert not page.locator("#fresh").get_attribute("data-pending")
    # a newer copy arrives: the page notices when it comes back into view, and says so
    page.write("2026-01-01T12:30:00+00:00", later=5)
    page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(700)
    assert page.locator("#fresh").inner_text() == "New snapshot"
    assert page.evaluate("() => window.__same_document") is True  # never on its own
    # and the tap now loads it, at the same view
    page.locator("#fresh").tap()
    page.wait_for_timeout(1200)
    assert page.evaluate("() => window.__same_document") is None
    assert "view=places" in page.url
    assert "this is the latest" not in page.locator("#foot").inner_text()


def test_the_switch_stays_put_and_keeps_the_keyboard_from_a_scrolled_board(phone):
    """#612 review: a change of form is the same place, so the page does not jump."""
    form(phone, "Board")
    phone.evaluate(
        "() => window.scrollTo(0, 60)"
    )  # within what the map's page can scroll
    phone.wait_for_timeout(200)
    before = phone.locator("#forms").bounding_box()["y"]
    phone.locator("#forms .pick", has_text="Map").focus()
    phone.keyboard.press("Enter")
    phone.wait_for_timeout(500)
    assert phone.get_attribute("body", "data-lens") == "map"
    assert abs(phone.locator("#forms").bounding_box()["y"] - before) <= 1
    assert phone.evaluate("() => document.activeElement.textContent") == "Map"


def test_an_old_needs_you_link_opens_the_asks_whatever_the_page_opens_on(inbox):
    inbox.goto(inbox.target.as_uri() + "#lens=board")
    inbox.goto("about:blank")  # so the link is opened anew, not followed on the page
    inbox.goto(inbox.target.as_uri() + "#view=needs")
    inbox.wait_for_timeout(400)
    assert inbox.get_attribute("body", "data-lens") == "inbox"
    assert (
        inbox.locator('#boxes .pick[aria-pressed="true"]').inner_text().startswith("Asks")
    )
    assert "needs" not in inbox.url.split("#")[1]  # the address says where the page is


@pytest.mark.parametrize("width", [1440, 1000])
def test_beside_an_open_sheet_the_board_still_takes_a_click_when_wide(
    browser, tmp_path, width
):
    """#612 fix check: a wide window has no backdrop; a click on the page beside the
    docked sheet opens what was clicked, it does not only close the sheet."""
    doc = R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00")
    target = tmp_path / "relations.html"
    target.write_text(render_relations_page(doc, entry="hybrid"), encoding="utf-8")
    context = browser.new_context(viewport={"width": width, "height": 900})
    page = context.new_page()
    page.goto(target.as_uri() + "#lens=board")
    page.wait_for_timeout(400)
    cards = page.locator("#board details.card")
    cards.nth(0).locator("summary").click()
    cards.nth(0).locator(".row").first.click()
    page.wait_for_timeout(300)
    first = page.locator("#sheet h3").inner_text()
    cards.nth(1).locator("summary").click()
    cards.nth(1).locator(".row").first.click()
    page.wait_for_timeout(300)
    assert page.locator("#sheet").is_visible()
    assert page.locator("#sheet h3").inner_text() != first
    context.close()


# --------------------------------------------------------------------------- #614


def _wide(browser, tmp_path, width=1440, **page_kw):
    doc = R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00")
    target = tmp_path / "relations.html"
    target.write_text(
        render_relations_page(doc, entry="inbox", answers=_answers(), **page_kw),
        encoding="utf-8",
    )
    context = browser.new_context(viewport={"width": width, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.errors, page.target = errors, target
    return context, page


def _open(page, hash_):
    page.goto(page.target.as_uri() + hash_)
    page.wait_for_timeout(500)


def test_an_old_explore_link_on_a_wide_window_leaves_no_explore_in_the_address(
    browser, tmp_path
):
    context, page = _wide(browser, tmp_path)
    _open(page, "#view=needs&explore=1")
    assert "explore" not in page.url.split("#")[1]
    assert page.get_attribute("body", "data-lens") == "map"
    assert not page.errors
    context.close()


def test_an_approvals_link_on_a_page_without_approvals_opens_the_asks(browser, tmp_path):
    context, page = _wide(browser, tmp_path)
    _open(page, "#view=needs&lens=approvals")
    assert page.get_attribute("body", "data-lens") == "inbox"
    pressed = page.locator('#boxes .pick[aria-pressed="true"]').inner_text()
    assert pressed.startswith("Asks")
    assert not page.errors
    context.close()


def test_a_link_to_a_session_gone_since_opens_the_asks_and_drops_it(browser, tmp_path):
    context, page = _wide(browser, tmp_path)
    _open(page, "#view=needs&sel=session:no-such")
    assert page.get_attribute("body", "data-lens") == "inbox"
    assert "sel=" not in page.url.split("#")[1]
    assert not page.errors
    context.close()


def test_a_sheet_on_a_middle_width_window_keeps_the_drawing_still(browser, tmp_path):
    """Between 60 and 75rem a sheet hides the brief and moves the map's left edge: the
    refit pans the drawing back so it stays where it was on the screen (#614)."""
    doc = R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00")
    target = tmp_path / "relations.html"
    target.write_text(render_relations_page(doc, entry="hybrid"), encoding="utf-8")
    context = browser.new_context(viewport={"width": 1100, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(target.as_uri() + "#lens=map")
    page.wait_for_timeout(600)
    on_screen = (
        "() => { const box = document.getElementById('cy');"
        " return box.getBoundingClientRect().left + Number(box.dataset.pan.split(',')[0]); }"
    )
    left = "() => document.getElementById('cy').getBoundingClientRect().left"
    before, edge = page.evaluate(on_screen), page.evaluate(left)
    opener = page.locator("#brief button.row, .restb").first  # opens a sheet, no redraw
    assert opener.count(), "no row opens a sheet without redrawing the map"
    opener.click()
    page.wait_for_timeout(600)
    assert page.locator("#sheet").is_visible()
    moved = page.evaluate(left) != edge
    assert abs(page.evaluate(on_screen) - before) <= 1 or not moved
    assert moved, "the brief did not hide: this width no longer tests the refit"
    assert not errors
    context.close()


def test_a_sheet_on_a_middle_width_window_opens_without_errors(browser, tmp_path):
    """Between 60 and 75rem a sheet narrows the map: the refit keeps the drawing where
    it was on the screen and the selected node in view (#614)."""
    context, page = _wide(browser, tmp_path, width=1100)
    _open(page, "#lens=map&sel=session:s1")
    assert page.locator("#sheet").is_visible()
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    _open(page, "#lens=map&sel=session:s1")
    assert page.get_attribute("body", "data-lens") == "map"
    assert not page.errors
    context.close()
