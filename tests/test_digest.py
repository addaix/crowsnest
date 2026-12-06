"""The digest (#213): what the person has to do, one card per ask, as Markdown."""

from __future__ import annotations

from crowsnest import digest, tools

REPO = "https://github.com/o/r"


def _row(label, *asks, status="idle", home="", **extra):
    return {
        "label": label,
        "session_id": f"id-{label}",
        "home": home,
        "status": status,
        "repo_url": REPO,
        "verdict": {"group": "needs_you", "asks": [{"text": a} for a in asks]},
        **extra,
    }


def _triage(*rows, others=()):
    return {
        "groups": {"needs_you": list(rows), "working": list(others)},
        "made_at": "2026-12-06T12:00:00+00:00",
    }


CLOSED = {f"{REPO}/issues/9", f"{REPO}/issues/12"}


def _state(url):
    if url in CLOSED:
        return {"state": "closed", "title": "done"}
    if url.endswith("/issues/404"):
        return None  # never cached
    return {"state": "open", "title": f"title of {url.rsplit('/', 1)[-1]}"}


def _found(*rows, others=()):
    return digest.collect(_triage(*rows, others=others), ref_state=_state)


def test_one_card_per_open_issue_with_every_session_waiting_on_it():
    found = _found(
        _row("a", "decide o/r#3 please"),
        _row("b", f"see {REPO}/issues/3 and #5"),
        _row("c", "o/r#5: run the migration"),
    )
    cards = {c["url"].rsplit("/", 1)[-1]: c for c in found["by_ref"]}
    assert set(cards) == {"3", "5"}
    assert [r["label"] for r in cards["3"]["rows"]] == ["a", "b"]
    assert [r["label"] for r in cards["5"]["rows"]] == ["b", "c"]
    assert not found["no_ref"] and not found["not_waiting"]


def test_each_line_of_an_ask_goes_only_to_the_card_it_names():
    found = _found(
        _row(
            "w",
            "skipped: o/r#3 (needs a decision)\nclosed: o/r#9 PR o/r#12\nask about the budget",
        )
    )
    (card,) = found["by_ref"]
    assert card["asks"] == ["skipped: o/r#3 (needs a decision)"]
    assert found["no_ref"][0]["ask"] == "ask about the budget"


def test_asks_for_nothing_and_asks_on_closed_issues_are_folded_away():
    found = _found(
        _row("quiet", "none (all landed)"),
        _row("stale", "waiting on o/r#9"),
    )
    assert not found["by_ref"] and not found["no_ref"]
    why = {i["row"]["label"]: i["why"] for i in found["not_waiting"]}
    assert why == {
        "quiet": "it says it asks for nothing",
        "stale": "every issue it names is closed",
    }


def test_an_issue_whose_state_is_unknown_counts_as_open_and_says_so():
    found = _found(_row("a", "o/r#404 needs you"))
    (card,) = found["by_ref"]
    assert card["state"] is None
    text = digest.render(found)
    assert "state not cached" in text


def test_blocked_sessions_come_first_from_any_group():
    found = _found(
        _row("asker", "o/r#3", status="waiting", waiting_for="permission: Bash"),
        others=[_row("worker", status="waiting", waiting_for="a question")],
    )
    assert [r["label"] for r in found["blocked"]] == ["asker", "worker"]
    assert not found["by_ref"]  # a blocked row is not also a card
    text = digest.render(found)
    assert text.index("## 1.") < text.index("**permission: Bash**") < text.index("## 2.")


def test_the_markdown_links_issues_and_sessions_and_never_hard_wraps():
    found = _found(
        _row(
            "a", "decide o/r#3", session_url="https://claude.ai/code/session_x", home="iq"
        )
    )
    text = digest.render(found, made_at="T")
    assert f"[o/r#3]({REPO}/issues/3): title of 3" in text
    assert "[a@iq](https://claude.ai/code/session_x)" in text
    assert "> decide o/r#3" in text


def test_the_finished_section_shows_the_reapers_own_commands():
    found = _found(_row("a", "decide o/r#3"))
    text = digest.render(
        found,
        finished={"finished": ["x", "y"], "command": "crowsnest close -- x y"},
    )
    assert "## 4. Finished" in text and "crowsnest close -- x y" in text
    assert "## 4." not in digest.render(found)  # only when asked for


def test_nothing_waiting_says_so():
    text = digest.digest(_triage(), ref_state=_state)
    assert "Nothing waits for you." in text


def test_the_digest_never_fetches_by_default(monkeypatch):
    """The default ref state is refstate's store, which only `refresh` fills."""
    from crowsnest import refstate

    asked = []
    monkeypatch.setattr(refstate, "state_of", lambda url: asked.append(url) or None)
    monkeypatch.setattr(
        refstate, "refresh", lambda *a, **k: (_ for _ in ()).throw(AssertionError)
    )
    monkeypatch.setattr(tools, "triage", lambda **k: _triage(_row("a", "o/r#3")))
    text = tools.digest()
    assert asked == [f"{REPO}/issues/3"] and "o/r#3" in text


def test_refresh_asks_only_about_the_repositories_the_asks_name(monkeypatch):
    from crowsnest import refstate

    seen = []
    monkeypatch.setattr(refstate, "refresh", lambda repos, **k: seen.append(list(repos)))
    monkeypatch.setattr(refstate, "state_of", lambda url: None)
    monkeypatch.setattr(
        tools, "triage", lambda **k: _triage(_row("a", "o/r#3 and x/y#1"))
    )
    tools.digest(refresh=True)
    assert seen == [["o/r", "x/y"]]
