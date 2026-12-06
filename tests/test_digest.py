"""The digest (#213): what the person has to do, one card per ask, as Markdown."""

from __future__ import annotations

import re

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


def test_merged_and_closed_issues_are_done():
    def state(url):
        return {"state": "merged" if url.endswith("/6") else "open", "title": "t"}

    found = digest.collect(_triage(_row("a", "land o/r#6")), ref_state=state)
    assert not found["by_ref"]
    assert found["not_waiting"][0]["why"] == "every issue it names is closed"


def test_one_card_for_an_issue_named_as_issue_pull_fragment_or_other_case():
    found = _found(
        _row("a", "o/r#5"),
        _row("b", f"{REPO}/pull/5/files"),
        _row("c", f"{REPO}/issues/5#issuecomment-1"),
        _row("d", "O/R#5"),
    )
    (card,) = found["by_ref"]
    assert [r["label"] for r in card["rows"]] == ["a", "b", "c", "d"]


def test_a_line_naming_many_issues_puts_every_one_on_a_card():
    found = _found(_row("a", " ".join(f"o/r#{n}" for n in range(100, 140))))
    assert len(found["by_ref"]) == 40


def test_a_line_that_goes_on_to_ask_is_never_folded_away():
    found = _found(
        _row("a", "nothing works without your token"),
        _row("b", "N/A for now but pay the invoice"),
        _row("c", "none (all landed)"),
        _row("d", "Nothing: please send me the PyPI token"),
        _row("e", "none - but you must rotate the key today"),
        _row("f", "n/a; I need your OK to delete the bucket"),
        _row("g", "n/a: done"),
        _row("h", "None. Pay the invoice."),
        _row("i", "Nothing. Can I delete the bucket?"),
        _row("j", "none — run `tw-edit-secret KEY`"),
        _row("k", "none — all PRs merged, CI green"),
    )
    assert [i["row"]["label"] for i in found["no_ref"]] == list("abdefhij")
    assert [i["row"]["label"] for i in found["not_waiting"]] == ["c", "g", "k"]


def test_a_blocked_needs_you_row_still_waits_on_its_issues():
    found = _found(_row("a", "o/r#3", status="waiting", waiting_for="permission"))
    assert [r["label"] for r in found["blocked"]] == ["a"]
    assert [r["label"] for r in found["by_ref"][0]["rows"]] == ["a"]


def test_published_text_is_sanitised():
    token = "ghp_" + "A" * 36
    found = _found(
        _row("a", f"use {token} please"),
        _row("b", "edit /Users/someone/x.py </details><script>x</script>"),
        _row("c", "click [here](javascript:alert(1)) about o/r#3"),
    )
    text = digest.render(found)
    assert token not in text and "/Users/someone" not in text
    assert "<script>" not in text and "</details><" not in text
    assert "](javascript:" not in text


def test_two_sessions_with_one_label_in_two_homes_are_both_listed():
    found = _found(_row("a", "o/r#3", home="mac"), _row("a", "o/r#3", home="iq"))
    assert len(found["by_ref"][0]["rows"]) == 2


def test_the_cli_writes_the_file_whole_and_says_where(tmp_path, monkeypatch):
    from crowsnest import __main__ as cli

    monkeypatch.setattr(tools, "triage", lambda **k: _triage(_row("a", "o/r#3")))
    target = tmp_path / "new" / "d.md"
    said = cli.digest(out=str(target))
    assert str(target.resolve()) in said and target.read_text().startswith("# What")


def test_blocked_sessions_come_first_from_any_group():
    found = _found(
        _row("asker", "o/r#3", status="waiting", waiting_for="permission: Bash"),
        others=[_row("worker", status="waiting", waiting_for="a question")],
    )
    assert [r["label"] for r in found["blocked"]] == ["asker", "worker"]
    text = digest.render(found)
    assert text.index("## 1.") < text.index("`permission: Bash`") < text.index("## 2.")


def test_the_markdown_links_issues_and_sessions():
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
    text = tools.digest()["markdown"]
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


def test_a_blocked_rows_ask_that_names_no_issue_is_not_dropped():
    """#404: it used to show only the prompt the session waits on, never the ask."""
    row = _row(
        "a", "I need your AWS token to continue", status="waiting", waiting_for="a prompt"
    )
    found = _found(row)
    assert [i["ask"] for i in found["no_ref"]] == ["I need your AWS token to continue"]
    text = digest.render(found)
    assert "AWS token" in text and "## 1." in text


def _live_definitions(text: str) -> list[str]:
    """Lines that still read as a link reference definition: an unescaped `]:` after a `[`."""
    return [ln for ln in text.splitlines() if re.search(r"\[[^\n]*(?<!\\)\]:", ln)]


def test_reference_style_links_to_anything_but_http_are_defused():
    text = "see [the guide][g]\n[g]: javascript:alert(1)\n[h]: https://ok.example.org\n   [i]:data:x"
    got = digest.clean(text)
    assert _live_definitions(got) == [
        "[h]: https://ok.example.org"
    ]  # http(s) is left alone


def test_definitions_are_defused_inside_lists_quotes_and_escaped_labels():
    for text in (
        "- [g]: javascript:x",
        "1. [g]: javascript:x",
        "> [g]: javascript:x",
        "* [g]:\n  javascript:x",
        "[a\\]b]: javascript:x",
    ):
        assert _live_definitions(digest.clean(text)) == [], text
    assert (
        digest.clean("![a](https://e.org/i.png) and [b](https://e.org)").count("!\\[")
        == 1
    )


def test_an_issue_title_cannot_embed_an_image():
    state = lambda url: {
        "state": "open",
        "title": "Fix ![](https://evil.example/t.png?u=me)",
    }
    found = digest.collect(_triage(_row("a", "o/r#3")), ref_state=state)
    text = digest.render(found)
    assert "![" not in text and "!\\[" in text


def test_the_finished_figure_counts_only_what_its_command_closes():
    found = _found(_row("a", "decide o/r#3"))
    text = digest.render(
        found,
        finished={
            "finished": ["a", "b", "c"],
            "archivable": ["c"],
            "command": "crowsnest close -- a b",
            "archive_command": "crowsnest close --archivable -- c",
        },
    )
    assert "2 finished, by the reaper's own checks" in text


def test_a_short_order_after_none_is_an_ask_whatever_its_verb():
    """#422: the verb need not be one `_ASKING` lists."""
    from crowsnest.digest import asks_nothing

    for text in ("N/A - Grant me access", "None. Deploy prod.", "Nothing: token pls",
                 "none: ship it", "none (provide the token)"):  # fmt: skip
        assert not asks_nothing(text), text
    for text in ("none (all landed)", "none: waiting on CI", "n/a: done"):
        assert asks_nothing(text), text


def test_a_reason_with_a_name_or_an_unlisted_verb_is_an_ask():
    """#422, review: one done-word is not enough."""
    from crowsnest.digest import asks_nothing

    for text in ("None. Deploy prod once CI is green.", "None: the PR is green, merge it",
                 "None. Done, ship it", "none: merged; Thor to deploy",
                 "None (waiting for Thor to sign)", "none: pending Thor"):  # fmt: skip
        assert not asks_nothing(text), text
