"""The resolver behind a claim's session id (ADR 0002, *The resolver*): the link a claim
comment carries, the cards a publisher pushes, and the page the server shows."""

from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest
from test_ghclaims import ALLOW, ME, NOW, OTHER, URL, Forge

from crowsnest import ghclaims, tools
from crowsnest.ghclaims import claim, release, session_cards

RESOLVER = "https://example.org/api/crowsnest/claims/{session}"
SID = ME["session_id"]


def _last_comment(forge):
    return forge.comments[-1]["body"]


# --- the comment ----------------------------------------------------------------------


def test_a_public_claim_links_the_resolver_and_still_names_nobody():
    forge = Forge(private=False)
    claim(URL, ME, **ALLOW, resolver=RESOLVER, gh=forge, store={}, now=NOW)
    body = _last_comment(forge)
    assert f"https://example.org/api/crowsnest/claims/{SID}" in body
    for private in (ME["name"], ME["account"], "claude.ai"):
        assert private not in body
    assert body.rstrip().splitlines()[-1].startswith("<!-- crowsnest-claim")
    assert ghclaims.parse_body(body)["session"] == SID


def test_a_private_claim_gets_the_resolver_link_too():
    forge = Forge(private=True)
    claim(URL, ME, **ALLOW, resolver=RESOLVER, gh=forge, store={}, now=NOW)
    body = _last_comment(forge)
    assert ME["name"] in body and f"claims/{SID}" in body


def test_release_keeps_the_resolver_link():
    forge, store = Forge(private=False), {}
    claim(URL, ME, **ALLOW, resolver=RESOLVER, gh=forge, store=store, now=NOW)
    release(URL, ME, resolver=RESOLVER, gh=forge, store=store, now=NOW)
    body = _last_comment(forge)
    assert ghclaims.parse_body(body)["state"] == "released"
    assert f"claims/{SID}" in body


def test_no_resolver_is_the_comment_as_before():
    forge = Forge(private=False)
    claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)
    assert "who is this" not in _last_comment(forge)


@pytest.mark.parametrize(
    "template",
    [
        "http://example.org/{session}",  # not https
        "https://example.org/claims/",  # no {session}
        "https://example.org/x)[y](https://evil/{session}",  # breaks out of the link
        "https://example.org/<b>/{session}",
        "javascript:alert(1)//{session}",
    ],
)
def test_a_resolver_that_is_not_a_plain_https_url_is_never_rendered(template):
    assert ghclaims.resolver_url(template, SID) == ""
    body = ghclaims.render(
        {"session": SID, "state": "claimed", "at": "a", "until": "u"},
        private=False,
        resolver=template,
    )
    assert "who is this" not in body and "evil" not in body


def test_a_bad_resolver_is_dropped_with_a_warning_never_an_error(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[gh_claims]\nrepos = ["o/*"]\nresolver = "http://example.org/x"\n')
    from crowsnest.config import gh_claims_settings

    with pytest.warns(UserWarning, match="https URL"):
        settings = gh_claims_settings(path=cfg)
    assert settings.resolver == "" and settings.repos == ("o/*",)
    cfg.write_text(f'[gh_claims]\nresolver = "{RESOLVER}"\n')
    assert gh_claims_settings(path=cfg).resolver == RESOLVER


def test_a_bad_resolver_never_stops_a_release(tmp_path):
    forge, store = Forge(private=False), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store)
    cfg = tmp_path / "config.toml"
    cfg.write_text('[gh_claims]\nresolver = "http://example.org/x"\n')
    with pytest.warns(UserWarning):
        out = tools.release(URL, session=ME, config=cfg, gh=forge, store=store)
    assert out[0]["state"] == "released"
    assert ghclaims.parse_body(_last_comment(forge))["state"] == "released"


def test_refresh_rewrites_every_live_claim_now(tmp_path):
    forge, store = Forge(private=False), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store)  # now: claims_tick reads the clock
    assert "who is this" not in _last_comment(forge)
    out = tools.claims_tick(
        alive={SID}, gh=forge, store=store, config=_config(tmp_path, ALLOW), refresh=True
    )
    assert out["renewed"] == [URL] and len(forge.comments) == 1
    assert f"claims/{SID}" in _last_comment(forge)


def _config(folder, extra: dict):
    """A config file with ``[gh_claims]`` = ``extra`` plus the resolver."""
    path = folder / "config.toml"
    repos = ", ".join(f'"{r}"' for r in extra.get("repos", []))
    path.write_text(f'[gh_claims]\nrepos = [{repos}]\nresolver = "{RESOLVER}"\n')
    return path


# --- the cards ------------------------------------------------------------------------


def _store_with_claims():
    forge, store = Forge(private=False), {}
    me = {**ME, "home": "/h/.claude-iq", "cwd": "/p/repo"}
    claim(URL, me, **ALLOW, gh=forge, store=store, now=NOW)
    claim("o/other#1", OTHER, gh=forge, store=store, now=NOW)  # local only
    return forge, store


def test_cards_say_who_each_session_is_and_what_it_holds():
    _, store = _store_with_claims()
    cards = session_cards(store, status={SID: "busy"}, now=NOW)
    mine, other = cards[SID], cards[OTHER["session_id"]]
    assert (mine["name"], mine["account"], mine["live"], mine["status"]) == (
        "fixer",
        "iqc",
        True,
        "busy",
    )
    assert mine["link"] == ME["link"] and mine["cwd"] == "/p/repo"
    assert mine["claims"][0]["url"] == URL and mine["claims"][0]["live"]
    assert other["live"] is False and other["link"] == ""


def test_a_card_drops_a_link_that_is_not_claude_ai():
    store = {
        SID: {
            "link": "https://evil.example/x",
            "claims": {
                "o/r#7": {"url": URL, "state": "claimed", "at": "a", "until": "2099"}
            },
        }
    }
    assert session_cards(store, now=NOW)[SID]["link"] == ""


def test_publish_pushes_cards_beside_the_page_and_drops_stale_ones(tmp_path):
    _, store = _store_with_claims()
    config = tmp_path / "config.toml"
    config.write_text(f'[gh_claims]\nresolver = "{RESOLVER}"\n')
    site = tmp_path / "site"
    site.mkdir()
    staging = tmp_path / "staging"
    (site / "claims").mkdir()
    bystander = site / "claims" / "attention-doc.json"  # not a card: never touched
    bystander.write_text("{}")

    def push():
        return tools._send_claim_cards(
            str(site / "index.html"),
            config=config,
            store=store,
            status={},
            root=staging,
            resume=lambda card: f"resume {card['session_id']}",
        )

    sent = push()
    assert sent["cards"] == 2, sent
    landed = sorted(p.name for p in (site / "claims").glob("card-*.json"))
    assert landed == sorted(f"card-{s}.json" for s in (SID, OTHER["session_id"]))
    card = json.loads((site / "claims" / f"card-{SID}.json").read_text())
    assert card["resume"] == f"resume {SID}"
    del store[OTHER["session_id"]]
    push()
    assert [p.name for p in (site / "claims").glob("card-*.json")] == [f"card-{SID}.json"]
    assert bystander.exists()


def test_an_ended_sessions_resume_line_is_worked_out_once(tmp_path):
    _, store = _store_with_claims()
    config = tmp_path / "config.toml"
    config.write_text(f'[gh_claims]\nresolver = "{RESOLVER}"\n')
    asked = []

    def resume(card):
        asked.append(card["session_id"])
        return "line"

    for _ in range(3):
        tools._send_claim_cards(
            str(tmp_path / "site" / "index.html"),
            config=config,
            store=store,
            status={},
            root=tmp_path / "staging",
            resume=resume,
        )
    assert sorted(asked) == sorted([SID, OTHER["session_id"]])


def test_publish_reports_a_card_failure_and_still_delivers_the_page(
    tmp_path, monkeypatch
):
    config = tmp_path / "config.toml"
    config.write_text(
        f'[gh_claims]\nresolver = "{RESOLVER}"\ncards_to = "-bad"\n'
        f'[publish]\nto = "{(tmp_path / "site" / "index.html").as_posix()}"\n'
    )
    monkeypatch.setattr(
        tools, "report", lambda **kw: {"html": "<p>page</p>", "made_at": "now"}
    )
    out = tools.publish(config=config, page_path=tmp_path / "kept" / "index.html")
    assert (tmp_path / "site" / "index.html").read_text() == "<p>page</p>"
    assert "error" in out["claims"]


def test_no_resolver_pushes_no_cards(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("[gh_claims]\n")
    assert tools._send_claim_cards(str(tmp_path / "index.html"), config=config) is None


def test_a_failed_push_is_a_result(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(f'[gh_claims]\nresolver = "{RESOLVER}"\ncards_to = "-bad"\n')
    out = tools._send_claim_cards(
        "", config=config, store={}, status={}, root=tmp_path / "s"
    )
    assert "error" in out


# --- the page -------------------------------------------------------------------------


def _client(root):
    from fastapi.testclient import TestClient

    from crowsnest.page_server import mk_app

    return TestClient(mk_app(root=root))


def _put_card(folder, card, name=None):
    folder.mkdir(parents=True, exist_ok=True)
    name = name or f"card-{card['session_id']}.json"
    (folder / name).write_text(json.dumps(card))


def test_the_resolver_finds_a_card_on_any_host(tmp_path):
    pytest.importorskip("fastapi")
    _, store = _store_with_claims()
    cards = session_cards(store, status={}, now=NOW)
    _put_card(tmp_path / "claims", cards[SID])
    _put_card(tmp_path / "hosts" / "tw" / "claims", cards[OTHER["session_id"]])
    c = _client(tmp_path)
    mac = c.get(f"/claims/{SID}")
    assert mac.status_code == 200
    assert "fixer" in mac.text and "on mac" in mac.text and "o/r#7" in mac.text
    assert "Open it in claude.ai" in mac.text and "--recover" in mac.text
    assert "default-src 'none'" in mac.headers["content-security-policy"]
    tw = c.get(f"/claims/{OTHER['session_id']}")
    assert tw.status_code == 200 and "on tw" in tw.text


def test_the_resolver_shows_the_newest_card_when_two_hosts_have_one(tmp_path):
    pytest.importorskip("fastapi")
    old = {"session_id": SID, "name": "old", "as_of": "2026-12-01T00:00:00Z"}
    new = {"session_id": SID, "name": "new", "as_of": "2026-12-08T00:00:00Z"}
    _put_card(tmp_path / "claims", old)
    _put_card(tmp_path / "hosts" / "tw" / "claims", new)
    assert "<h1>new</h1>" in _client(tmp_path).get(f"/claims/{SID}").text


def test_an_unknown_or_bad_id_is_a_strict_404(tmp_path):
    pytest.importorskip("fastapi")
    bad_ids = ("a.b", "-lead", "x" * 80) + (("abcd\n",) if os.name != "nt" else ())
    for bad in bad_ids:  # each would be found if the id were allowed
        _put_card(
            tmp_path / "claims", {"session_id": bad, "name": "x"}, f"card-{bad}.json"
        )
    c = _client(tmp_path)
    for sid in ("nobody-here", "a.b", "-lead", "x" * 80, "abcd%0A"):
        got = c.get(f"/claims/{sid}")
        assert got.status_code == 404, sid
        assert got.headers["cache-control"] == "private, no-store"


def test_a_symlinked_card_is_not_served(tmp_path):
    pytest.importorskip("fastapi")
    secret = tmp_path / "secret.json"
    secret.write_text(json.dumps({"session_id": SID, "name": "leak"}))
    (tmp_path / "claims").mkdir()
    (tmp_path / "claims" / f"card-{SID}.json").symlink_to(secret)
    assert _client(tmp_path).get(f"/claims/{SID}").status_code == 404


def test_a_live_card_offers_no_resume_and_says_its_state(tmp_path):
    pytest.importorskip("fastapi")
    _, store = _store_with_claims()
    card = session_cards(store, status={SID: "busy"}, now=NOW)[SID]
    _put_card(tmp_path / "claims", card)
    text = _client(tmp_path).get(f"/claims/{SID}").text
    assert "live, busy" in text and "--resume" not in text
    assert f"crowsnest tell --home /h/.claude-iq {SID}" in text


def test_a_lapsed_claim_reads_as_lapsed():
    from crowsnest.page_server import render_card

    _, store = _store_with_claims()
    card = session_cards(store, status={}, now=NOW + timedelta(days=2))[SID]
    assert "claim lapsed" in render_card(card, host="mac")
