"""Generated action lines: made ahead of time, per revision, never at render.

The synthesiser is a stand-in; nothing here runs a model.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

import pytest

from crowsnest import actions, hook
from crowsnest.report import render_report

NOW = datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc)
ITEMS = {
    "a": "00000000-0000-0000-0000-00000000000a",
    "b": "00000000-0000-0000-0000-00000000000b",
    "c": "00000000-0000-0000-0000-00000000000c",
}


def needs(label, ask, *, said_at="2026-02-01T11:00:00Z", rev="r1"):
    return {
        "label": label,
        "rev": rev,
        "said_at": said_at,
        "verdict": {"group": "needs_you", "why": "decision", "asks": [{"text": ask}]},
    }


def item(row):
    return ITEMS[row["label"]]


def rev(row):
    return row["rev"]


def fake(calls, answer=None, fail=False):
    def synthesise(brief):
        calls.append(brief["asks"][0])
        if fail:
            raise ValueError("model down")
        return answer or {
            "line": f"Decide {brief['asks'][0]}",
            "cites": [],
            "verdict": "ok",
        }

    return synthesise


def test_a_line_is_made_once_per_revision_freshest_first_at_most_limit():
    store, calls = {}, []
    rows = [
        needs("a", "the old one", said_at="2026-02-01T08:00:00Z"),
        needs("b", "the new one", said_at="2026-02-01T11:00:00Z"),
        {"label": "c", "rev": "r1", "verdict": {"group": "unclassified"}},
    ]
    got = actions.refresh(
        rows, item=item, rev=rev, store=store, synthesiser=fake(calls), limit=1, now=NOW
    )
    assert calls == ["the new one"] and got == {"made": 1, "failed": 0, "current": 0}
    got = actions.refresh(
        rows, item=item, rev=rev, store=store, synthesiser=fake(calls), limit=5, now=NOW
    )
    assert calls == ["the new one", "the old one"] and got["current"] == 1
    rows[1]["rev"] = "r2"  # the ask changed materially
    actions.refresh(
        rows, item=item, rev=rev, store=store, synthesiser=fake(calls), now=NOW
    )
    assert calls[-1] == "the new one"
    assert actions.line_for(rows[1], item=item, rev=rev, store=store)["rev"] == "r2"


def test_a_failing_model_leaves_the_store_as_it_was():
    store, calls = {}, []
    got = actions.refresh(
        [needs("a", "x")],
        item=item,
        rev=rev,
        store=store,
        synthesiser=fake(calls, fail=True),
        now=NOW,
    )
    assert got["failed"] == 1 and store == {}


def test_a_line_that_breaks_the_rules_is_kept_as_none():
    assert (
        actions.kept(
            {"line": "one two three four five six seven eight nine", "verdict": "ok"}
        )["line"]
        is None
    )
    assert actions.kept({"line": "Say yes\nand more", "verdict": "ok"})["line"] is None
    assert actions.kept({"line": "anything", "verdict": "no_ask"}) == {
        "line": None,
        "cites": [],
        "verdict": "no_ask",
    }
    assert actions.kept({"line": "x", "verdict": "bogus"})["verdict"] == "null"


def test_a_line_is_shown_only_for_the_revision_it_was_made_for():
    store = {ITEMS["a"]: {"line": "Approve it", "rev": "r1", "verdict": "ok"}}
    assert (
        actions.line_for(needs("a", "x"), item=item, rev=rev, store=store)["line"]
        == "Approve it"
    )
    assert (
        actions.line_for(needs("a", "x", rev="r2"), item=item, rev=rev, store=store)
        is None
    )


def test_the_file_store_keeps_only_item_ids(tmp_path):
    store = actions.dflt_store(tmp_path)
    store[ITEMS["a"]] = {"line": "x"}
    assert list(store) == [ITEMS["a"]]
    with pytest.raises(KeyError):
        store["../etc"] = {}


def test_a_session_crowsnest_starts_for_itself_records_no_hook(monkeypatch, tmp_path):
    monkeypatch.setenv(hook.QUIET_ENV_VAR, "1")
    got = hook.handle("stop", {"session_id": "s1"}, events_path=tmp_path / "events.jsonl")
    assert got["skipped"] == hook.QUIET_ENV_VAR
    assert not (tmp_path / "events.jsonl").exists()


# --------------------------------------------------------------------------------------
# On the page


def page(**options):
    row = {
        "label": "asker",
        "project": "r",
        "status": "idle",
        "waiting_for": "",
        "status_since": NOW.timestamp() - 60,
        "activity": {},
        "verdict": {
            "group": "needs_you",
            "why": "decision",
            "reason": "npm scope or not",
            "asks": [],
        },
    }
    return render_report(
        {"sessions": [row], "counts": {}},
        made_at="2026-02-01T12:00:00Z",
        tz="UTC",
        **options,
    )


def test_a_needs_you_row_leads_with_its_line_labelled_generated():
    html = page(
        action_line=lambda row: {"line": "Decide <scoped> npm names", "verdict": "ok"}
    )
    assert '<p class="action" title=' in html
    assert "Decide &lt;scoped&gt; npm names" in html
    assert '<span class="gen-tag" aria-hidden="true">generated</span>' in html
    assert html.index('class="action"') < html.index("npm scope or not")


def test_a_page_with_no_line_renders_as_before():
    assert page() == page(action_line=None) == page(action_line=lambda row: None)
    assert page() == page(action_line=lambda row: {"line": None, "verdict": "null"})


# --------------------------------------------------------------------------------------
# The card: what to do first, the source one fold away


def card(html):
    return html.split('id="session-asker"', 1)[1].split("</li>", 1)[0]


def test_the_card_leads_with_its_line_and_folds_the_source():
    html = page(action_line=lambda row: {"line": "Decide npm scope", "verdict": "ok"})
    c = card(html)
    assert (
        c.index('class="action"')
        < c.index('class="where"')
        < c.index('<details class="source">')
    )
    assert '<p class="said-clip">It said: npm scope or not</p>' in c
    fold = c.split('<details class="source">', 1)[1]
    assert "npm scope or not" in fold and 'class="line when"' in fold


def test_without_a_line_the_first_clause_stands_in_marked_raw():
    c = card(page())
    assert (
        '<p class="action is-raw">npm scope or not <span class="gen-tag">raw</span></p>'
        in c
    )
    assert "said-clip" not in c


def test_a_clause_that_cannot_stand_alone_points_to_the_source():
    from crowsnest.report import _first_clause, _raw_action, _Sanitizer

    assert "open the source below" in _raw_action(
        _Sanitizer(), "py` — needs you | safe |"
    )
    assert "open the source below" in _raw_action(
        _Sanitizer(), "com/o/r/issues/1) — asking"
    )
    assert "gen-tag" in _raw_action(_Sanitizer(), "npm scope or unscoped names")
    assert _first_clause("Set it. Then more.") == "Set it."


# --------------------------------------------------------------------------------------
# The run's generation budget (#221)


def _script(tmp_path, body):
    path = tmp_path / "claude"
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)
    return str(path)


@pytest.mark.skipif(
    sys.platform == "win32", reason="the stand-in claude is a shell script"
)
def test_a_spent_budget_skips_the_rest_without_starting_claude(tmp_path):
    ran = tmp_path / "ran"
    binary = _script(
        tmp_path,
        f'echo x >> {ran}; echo \'{{"result": "{{\\"line\\": \\"Say yes\\", '
        f'\\"cites\\": [], \\"verdict\\": \\"ok\\"}}"}}\'',
    )
    clock = iter([0.0, 1.0, 400.0, 400.0, 400.0])
    synth = actions.claude_synthesiser(binary=binary)
    brief = {"asks": ["x"], "refs": [], "kind": ""}
    with actions.generation_budget(300, clock=lambda: next(clock)) as budget:
        assert synth(brief)["line"] == "Say yes"
        with pytest.raises(actions.GenerationSkipped):
            synth(brief)
    assert ran.read_text().count("x") == 1  # the second call never started claude
    assert budget.skipped == 1 and budget.report()["spent"] is True


def test_a_claude_that_cannot_start_is_not_tried_again_in_the_run(tmp_path):
    synth = actions.claude_synthesiser(binary=str(tmp_path / "no-such-claude"))
    brief = {"asks": ["x"], "refs": [], "kind": ""}
    with actions.generation_budget(300) as budget:
        with pytest.raises(FileNotFoundError):
            synth(brief)
        with pytest.raises(actions.GenerationSkipped, match="cannot start"):
            synth(brief)
    assert budget.unavailable and budget.skipped == 1


def test_refresh_under_a_spent_budget_counts_failures_and_leaves_the_store(tmp_path):
    store = {}
    synth = actions.claude_synthesiser(binary=str(tmp_path / "no-such-claude"))
    rows = [needs("a", "one"), needs("b", "two")]
    with actions.generation_budget(300):
        counts = actions.refresh(
            rows, item=item, rev=rev, store=store, synthesiser=synth, now=NOW
        )
    assert counts["made"] == 0 and counts["failed"] == 2 and store == {}


def test_outside_a_budget_nothing_changes(tmp_path):
    assert actions._ACTIVE is None
    with actions.generation_budget(0) as budget:  # 0: no bound
        assert not budget.spent
    assert actions._ACTIVE is None
