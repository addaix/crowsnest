"""An ask on the relations page (#256): its line starts at a sentence, what to do comes
first when the report wrote it, and the whole of it is in the details."""

from __future__ import annotations

import pytest

from crowsnest import relations as R
from crowsnest.relations_page import render_relations_page

LONG = (
    "Two things to settle:\n\n- the first, "
    + "with its reasons, " * 20
    + "\n- the last one"
)


def _row(i, reason, *, asks=(), group="needs_you"):
    return {
        "session_id": f"s{i}",
        "label": f"worker-{i}",
        "status": "idle",
        "cwd": "/w/parser",
        "home": "server",
        "verdict": {
            "group": group,
            "why": "decision",
            "reason": reason,
            "asks": [{"text": a} for a in asks],
            "source": "ledger:open questions",
            "said_at": "2026-01-01T10:00:00+00:00",
        },
    }


def _data(rows, **more):
    doc = R.relations(rows, as_of="2026-01-01T12:00:00+00:00", **more)
    return {n["id"]: n["data"] for n in doc["nodes"]}


def test_a_line_cut_out_of_a_longer_one_starts_at_a_sentence():
    found = _data([_row(1, "/ the committee) - go or no-go for step 1 of the plan")])
    assert found["session:s1"]["ask"] == "go or no-go for step 1 of the plan"


@pytest.mark.parametrize(
    "line",
    [
        "Approve the plan (the short one) today",
        "(1) merge it",
        "a) merge it, b) leave it",
        "1. merge it",
        "`git push` from your machine",
        "@me: which of the two?",
        "/srv/me/report.md needs a look",
        "see owner/repo#4 (it is ready)",
        "...",
        "",
    ],
)
def test_a_line_that_starts_where_it_starts_is_left_alone(line):
    assert R._from_its_start(line) == line


def test_the_whole_ask_is_carried_once_and_only_when_the_line_is_not_all_of_it():
    found = _data(
        [
            _row(1, "Two things to settle:", asks=[LONG]),
            _row(2, "run it", asks=["run it"]),
            _row(3, "resting", asks=["never shown"], group="working"),
        ]
    )
    assert found["session:s1"]["whole"].splitlines()[0] == "Two things to settle:"
    assert found["session:s1"]["whole"].endswith("- the last one")
    assert "whole" not in found["session:s2"] and "whole" not in found["session:s3"]


def test_the_whole_ask_goes_through_the_sanitiser_and_is_bounded():
    secret = "ghp_" + "A" * 36
    ask = f"first line\ntoken={secret}\n" + "word " * 1000
    whole = _data([_row(1, "first line", asks=[ask])])["session:s1"]["whole"]
    assert secret not in whole and "first line" in whole
    assert len(whole) < R.WHOLE_ASK_LIMIT + 200


def test_the_action_line_is_for_what_the_session_asks_now(tmp_path):
    from crowsnest import tools
    from crowsnest.rows import dflt_row_context

    config = tmp_path / "config.toml"
    config.write_text("")
    rows = [_row(1, "Two things to settle:", asks=[LONG]), _row(2, "which one?")]
    ctx = dflt_row_context(config=config)
    store = {
        ctx.item(rows[0]): {"rev": ctx.rev(rows[0]), "line": "Settle the two things."},
        ctx.item(rows[1]): {"rev": "an older one", "line": "Something it asked before."},
    }
    made = tools.relations_page(
        rows=rows,
        config=config,
        store={},
        action_store=store,
        as_of="2026-01-01T12:00:00Z",
    )
    assert "Settle the two things." in made["html"]
    assert "Something it asked before." not in made["html"]


sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as play:
        try:
            found = play.chromium.launch(args=["--mute-audio"])
        except Exception as exc:  # noqa: BLE001 -- no browser on this machine
            pytest.skip(f"no Chromium for Playwright here: {exc}")
        yield found
        found.close()


def test_the_row_says_what_to_do_and_the_details_say_all_of_it(browser, tmp_path):
    rows = [_row(1, "Two things to settle:", asks=[LONG])]
    action = R.from_action_lines(lambda row: "Settle the two things.")
    doc = R.relations(
        rows, sources=[*R.dflt_sources(), action], as_of="2026-01-01T12:00:00+00:00"
    )
    target = tmp_path / "relations.html"
    target.write_text(render_relations_page(doc, entry="inbox"), encoding="utf-8")
    page = browser.new_page(viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(target.as_uri())
    row = page.locator("#inbox .row.ask")
    assert row.locator(".row-say").inner_text() == "Settle the two things."
    row.click()
    sheet = page.locator("#sheet")
    assert "Settle the two things." in sheet.locator(".todo").inner_text()
    assert "not its words" in sheet.locator(".todo").inner_text()
    said = sheet.locator(".said.whole").inner_text()
    assert "\n- the first, with its reasons" in said and said.endswith("- the last one")
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
    assert not errors
    page.close()
