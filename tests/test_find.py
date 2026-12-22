"""``crowsnest find`` and the ``?<kind>=<id>`` links of the page (#332)."""

# ruff: noqa: F811  (the fixtures imported below are used by name)
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from test_relations_approvals import (  # noqa: F401  (the fixtures are used by name)
    ORIGIN,
    PHONE,
    STORE,
    FakeStore,
    _doc,
    browser,
    expect,
    held,
    lens_is,
)

from crowsnest import tools
from crowsnest.find import find
from crowsnest.records import records
from crowsnest.relations_page import render_relations_page

NOW = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)


def row(id, title, *, kind="session", text="", state="working", hours=1.0, **more):
    at = (NOW - timedelta(hours=hours)).isoformat()
    return {
        "id": f"session:{id}",
        "short_id": id[:8],
        "title": title,
        "session": title,
        "project": "",
        "kind": kind,
        "text": f"{title}\n{text}",
        "state": state,
        "time": at,
        "link": "",
        **more,
    }


def titles(query, rows):
    return [r["title"] for r in find(query, rows, now=NOW)]


def test_an_id_comes_first_then_a_name_then_the_words():
    rows = [
        row("11111111-a", "notes", text="see beef0000"),
        row("22222222-a", "x-beef0000"),
        row("33333333-a", "beef0000 plan"),
        row("beef0000-a", "other"),
        row("beef0000", "whole"),
    ]
    assert titles("beef0000", rows) == [
        "other",  # its short id is the word
        "whole",
        "beef0000 plan",
        "x-beef0000",
        "notes",
    ]
    assert titles("bee", rows)[0] == "beef0000 plan"  # three letters start no id


def test_what_waits_comes_before_the_rest_and_then_the_newest():
    rows = [
        row("1a", "csv one", hours=1),
        row("2a", "csv two", hours=5, kind="ask", state="needs_you"),
        row("3a", "csv three", hours=0.5),
        row("4a", "csv four", hours=0.1, kind="approval", state="declined"),
    ]
    assert titles("csv", rows) == ["csv two", "csv four", "csv three", "csv one"]


def test_every_word_must_match_and_a_time_keeps_its_window():
    rows = [
        row("1a", "parser", text="grammar", hours=1),
        row("2a", "parser old", hours=30),
        row("3a", "parser undated", time=""),
    ]
    assert titles("parser grammar", rows) == ["parser"]
    assert titles("parser 2h", rows) == ["parser"]
    assert titles("2d", rows) == ["parser", "parser old"]
    assert titles("parser", rows) == ["parser", "parser old", "parser undated"]
    assert titles("", rows) == []


def test_find_refuses_an_empty_query_and_a_kind_there_is_not():
    with pytest.raises(ValueError, match="nothing to look for"):
        tools.find("  ", records=[])
    with pytest.raises(ValueError, match="no kind note"):
        tools.find("x", kinds=["note"], records=[])


def test_the_command_says_what_where_and_what_else(monkeypatch):
    from crowsnest import __main__ as cli

    rows = [row(f"{i}{i}aaaaaa-b", f"csv {i}", link=f"https://x/#{i}") for i in range(3)]
    monkeypatch.setattr("crowsnest.records.records", lambda **kw: iter(rows))
    said = cli.find("csv", limit=2)
    assert "session  00aaaaaa  csv 0" in said and "https://x/#0" in said
    assert "1 more" in said
    assert json.loads(cli.find("csv", json=True))["count"] == 3
    assert "crowsnest recent zebra" in cli.find("zebra")
    with pytest.raises(SystemExit, match="no kind"):
        cli.find("csv", kind="note")


def test_answers_are_read_only_when_named_and_the_output_says_so(monkeypatch):
    from crowsnest import __main__ as cli

    asked = []

    def records(*, kinds, config=None):
        asked.append(tuple(kinds))
        return iter([row("aaaaaaaa-1", "csv")] if "session" in kinds else [])

    monkeypatch.setattr("crowsnest.records.records", records)
    assert "--kind answer" in cli.find("csv") and "answer" not in asked[-1]
    assert "--kind answer" in cli.find("zebra")
    assert "--kind answer" not in cli.find("csv", kind="session,answer")
    assert asked[-1] == ("session", "answer")
    # any iterable of kinds is looked through, one that is used up by a look too
    assert tools.find("csv", kinds=(k for k in ["session"]))["count"] == 1


def test_an_ask_is_shown_and_ranked_by_what_it_asks(monkeypatch):
    from crowsnest import __main__ as cli

    ask = row("bbbbbbbb-1", "worker-1", kind="ask", project="tables")
    ask["text"] = "worker-1\nWhich csv dialect do we keep?\x1b[2J\ntables"
    said = row("cccccccc-1", "worker-2")
    said["text"] = "worker-2\nread the csv dialect notes"
    rows = [said, ask]
    monkeypatch.setattr("crowsnest.records.records", lambda **kw: iter(rows))
    shown = cli.find("dialect").splitlines()
    assert shown[0].startswith("ask  bbbbbbbb  Which csv dialect do we keep?")
    assert "worker-1" in shown[1] and "\x1b" not in "".join(shown)


def test_no_name_in_a_record_skips_the_sanitiser():
    from crowsnest import records as R

    secret = "ghp_" + "A" * 36
    held = {"id": "i1", "session": f"tok {secret}", "source": secret, "text": "go"}
    answer = {**ASKED, "label": f"tok {secret}"}
    for made in (
        R._approval(held, ""),
        R._approval({**held, "kind": "limit"}, ""),
        R._answer(answer, ""),
    ):
        assert secret not in json.dumps(made)


ASKED = {
    "question": "Which csv dialect?",
    "answer": "Semicolons. token ghp_" + "A" * 36,
    "item": "0f0f0f0f-1111-5222-8333-444444444444",
    "label": "parser",
    "state": "answered",
    "probably_unread": True,
    "answered_at": "2026-01-01T11:00:00Z",
}


def test_answers_are_records_only_when_asked_for():
    given = {"page": "https://x/c/", "doc": {"nodes": []}, "approvals": []}
    assert list(records(**given, answers=[ASKED])) == []
    (one,) = records(**given, answers=[ASKED, {**ASKED, "item": ""}], kinds=["answer"])
    assert one["kind"] == "answer" and one["state"] == "unread"
    assert one["link"] == f"https://x/c/?answer={ASKED['item']}"
    assert "ghp_" not in json.dumps(one)  # the page's own check on what is published


@pytest.fixture
def linked(browser):
    """``open(query)``: the page at ``/<query>``, with one answer and one held message."""
    store = FakeStore()
    store.docs["20260101T111400Z-3f9a1c2e"] = held()
    context = browser.new_context(
        viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True
    )
    answer = {"id": ASKED["item"], "q": ASKED["question"], "a": "Semicolons.",
              "who": "parser", "asked": "2026-01-01T10:00:00Z",
              "answered": "2026-01-01T11:00:00Z", "read": False}  # fmt: skip
    html = render_relations_page(
        _doc(), entry="hybrid", answers={"rows": [answer]}, console=STORE
    )
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route(
        re.compile(re.escape(ORIGIN) + r"/(\?.*)?$"),
        lambda route: route.fulfill(status=200, content_type="text/html", body=html),
    )
    page.route(ORIGIN + "/api/**", store.handle)

    def open_(query):
        page.goto(ORIGIN + "/" + query)
        expect(page.locator("#lenses .pick").first).to_be_visible()
        return page

    yield open_
    assert errors == []
    context.close()


def _session_id():
    nodes = [n for n in _doc()["nodes"] if n["type"] == "session"]
    return nodes[0]["id"], nodes[0]["data"]["label"]


@pytest.mark.parametrize("kind", ["session", "ask"])
@pytest.mark.parametrize("form", ["whole", "node id", "start"])
def test_a_link_to_a_session_opens_it(linked, kind, form):
    node, label = _session_id()
    plain = node.split(":", 1)[1]
    given = {"whole": plain, "node id": node, "start": plain[:8]}[form]
    if (
        form == "start"
        and sum(n["id"].split(":", 1)[-1].startswith(given) for n in _doc()["nodes"]) > 1
    ):
        pytest.skip("the made-up ids start alike")
    page = linked(f"?host=a&{kind}={given}")
    expect(page.locator("#sheet")).to_be_visible()
    expect(page.locator("#sheet")).to_contain_text(label)
    assert page.evaluate("location.search") == "?host=a"  # the item once, the rest kept


def test_a_link_to_an_answer_opens_it(linked):
    page = linked(f"?answer={ASKED['item'][:8]}")
    lens_is(page, "inbox")
    expect(page.locator("#inbox details.ans[open]")).to_contain_text("Semicolons.")


def test_a_link_to_an_approval_opens_its_card(linked):
    page = linked("?approval=20260101T111400Z-3f9a1c2e")
    lens_is(page, "approvals")
    expect(page.locator(".ap-card.is-target")).to_be_visible()


def test_a_link_to_what_is_not_here_says_so(linked):
    page = linked("?answer=deadbeef-0000")
    expect(page.locator("#finder")).to_be_visible()
    expect(page.locator("#find-list")).to_contain_text("Nothing on this page matches")
    expect(page.locator("#find-list")).to_contain_text("deadbeef-0000")
