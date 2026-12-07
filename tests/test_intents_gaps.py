"""``crowsnest.intents`` refusals and write failures the main suite does not reach.

Every case goes through the public functions (``mark``, ``put``, ``limit``, ``withdraw``,
``queued``) against a store in a temporary directory.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from crowsnest import intents

NOW = datetime(2026, 2, 1, 12, 0, 5, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "db"
    root.mkdir()
    return root


def _put(store, **kw):
    kw.setdefault("source", "tester")
    return intents.put("tell", "fixer", "hello", store=store, now=NOW, **kw)


def test_a_mark_is_made_only_for_a_message_and_a_well_formed_source():
    with pytest.raises(ValueError, match="a mark is made for a message"):
        intents.mark("refresh", "", source="tester", private="x")
    with pytest.raises(ValueError, match="a mark is made for a source"):
        intents.mark("tell", "fixer", "hi", source="Bad Source", private="x")


def test_a_refresh_takes_no_session_and_a_message_needs_one(store):
    with pytest.raises(ValueError, match="whole page"):
        intents.put("refresh", "fixer", store=store, now=NOW)
    with pytest.raises(ValueError, match="needs a session"):
        intents.put("tell", "", "hi", store=store, now=NOW)


def test_put_refuses_when_the_store_is_full(store, monkeypatch):
    monkeypatch.setattr(intents, "MAX_DOCS", 1)
    _put(store)
    with pytest.raises(ValueError, match="full"):
        _put(store)


def test_a_keyed_put_that_loses_a_race_returns_the_winners_record(store, monkeypatch):
    first = _put(store, idempotency_key="k1")
    real = intents._create

    def racing(path, body):
        real(path, body)  # the "other call" got there first...
        raise FileExistsError(path)

    monkeypatch.setattr(
        intents,
        "_read",
        lambda p: (
            None if "key-" in p.name and not p.exists() else json.loads(p.read_text())
        ),
    )
    monkeypatch.setattr(intents, "_create", racing)
    again = _put(store, idempotency_key="k1", source="tester")
    assert again["id"] == first["id"] and again["reused"] is True


def test_a_race_whose_winner_cannot_be_read_says_to_try_again(store, monkeypatch):
    def lost(path, body):
        raise FileExistsError(path)

    monkeypatch.setattr(intents, "_create", lost)
    monkeypatch.setattr(intents, "_read", lambda p: None)
    with pytest.raises(ValueError, match="try again"):
        _put(store, idempotency_key="k2")


def test_a_write_that_fails_is_a_message_not_a_traceback(store, monkeypatch):
    first = _put(store)  # a real intent to withdraw, made before writes start failing

    def broken(path, body):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(intents, "_create", broken)
    with pytest.raises(ValueError, match="could not queue the intent"):
        _put(store)
    with pytest.raises(ValueError, match="could not queue the limit"):
        intents.limit("tester", 5, store=store, now=NOW)
    with pytest.raises(ValueError, match="could not queue the withdrawal"):
        intents.withdraw(first["id"], store=store, now=NOW)


def test_limit_refuses_the_pages_source_in_either_role_and_a_full_store(
    store, monkeypatch
):
    with pytest.raises(ValueError, match="never limited"):
        intents.limit("console", 5, store=store, now=NOW)
    with pytest.raises(ValueError, match="the crowsnest page's own source"):
        intents.limit("tester", 5, store=store, by="console", now=NOW)
    with pytest.raises(ValueError, match="a source is a short lowercase name"):
        intents.limit("tester", 5, store=store, by="No Good", now=NOW)
    monkeypatch.setattr(intents, "MAX_DOCS", 0)
    with pytest.raises(ValueError, match="full"):
        intents.limit("tester", 5, store=store, now=NOW)


def test_limit_refuses_a_value_that_is_not_a_number_in_range(store):
    with pytest.raises(ValueError, match="whole number"):
        intents.limit("tester", "many", store=store, now=NOW)
    with pytest.raises(ValueError, match="0 \\(pause\\)"):
        intents.limit("tester", intents.MAX_LIMIT + 1, store=store, now=NOW)


def test_withdraw_refuses_what_is_not_an_id_a_source_or_a_message(store):
    first = _put(store)
    with pytest.raises(ValueError, match="not an intent id"):
        intents.withdraw("../etc/passwd", store=store, now=NOW)
    with pytest.raises(ValueError, match="not an intent id"):
        intents.withdraw("withdraw-" + first["id"], store=store, now=NOW)
    with pytest.raises(ValueError, match="short lowercase name"):
        intents.withdraw(first["id"], store=store, source="No Good", now=NOW)
    with pytest.raises(ValueError, match="page's own source"):
        intents.withdraw(first["id"], store=store, source="console", now=NOW)
    with pytest.raises(ValueError, match="no intent"):
        intents.withdraw("20260101T000000Z-00000000", store=store, now=NOW)
    refresh = intents.put("refresh", "", store=store, now=NOW)
    with pytest.raises(ValueError, match="not a message that can be withdrawn"):
        intents.withdraw(refresh["id"], store=store, now=NOW)


def test_only_the_sender_can_withdraw_and_twice_reuses_the_first(store):
    first = _put(store)
    with pytest.raises(ValueError, match="only its sender"):
        intents.withdraw(first["id"], store=store, source="someone-else", now=NOW)
    one = intents.withdraw(first["id"], store=store, now=NOW)
    two = intents.withdraw(first["id"], store=store, now=NOW)
    assert one["reused"] is False and two["reused"] is True and one["id"] == two["id"]


def test_withdraw_refuses_when_the_store_is_full(store, monkeypatch):
    first = _put(store)
    monkeypatch.setattr(intents, "MAX_DOCS", 1)
    with pytest.raises(ValueError, match="full"):
        intents.withdraw(first["id"], store=store, now=NOW)


def test_a_withdrawal_that_loses_a_race_returns_the_winners(store, monkeypatch):
    first = _put(store)

    def lost(path, body):
        path.write_text(body)  # someone else's withdrawal, same name
        raise FileExistsError(path)

    monkeypatch.setattr(intents, "_create", lost)
    got = intents.withdraw(first["id"], store=store, now=NOW)
    assert got["reused"] is True


def test_the_hourly_count_skips_a_document_with_an_unreadable_time(store):
    _put(store)
    bad = store / "intents" / "20260201T120006Z-deadbeef.json"
    bad.write_text(json.dumps({"kind": "tell", "source": "tester", "at": "not a time"}))
    since = datetime(2026, 2, 1, tzinfo=timezone.utc)
    assert len(intents._moments(store / "intents", "tester", since=since, until=NOW)) == 1


def test_queued_skips_what_is_not_waiting_for_the_limit(store):
    first = _put(store)
    path = store / "intents" / f"{first['id']}.json"
    doc = json.loads(path.read_text())
    doc["answer"] = "sent"  # queued, but not behind a limit
    path.write_text(json.dumps(doc))
    assert intents.queued(store=store) == []
    doc["answer"] = intents.QUEUE_MARK + ": 2nd"
    path.write_text(json.dumps(doc))
    assert [row["id"] for row in intents.queued(store=store)] == [first["id"]]
    assert intents.queued(store=store, source="other") == []


def test_a_store_whose_intents_folder_cannot_be_made_says_so(tmp_path):
    blocked = tmp_path / "db"
    blocked.mkdir()
    (blocked / "intents").write_text("a file where the folder belongs")
    with pytest.raises(ValueError, match="cannot write the store's intents"):
        _put(blocked)


def test_a_mark_made_here_is_the_one_put_stores_and_the_courier_checks(store):
    pytest.importorskip("cryptography")
    from crowsnest import ownermark

    private, public = ownermark.new_key()
    made = intents.mark(
        "tell", "fixer", "hello", source="tester", private=private, now=NOW
    )
    got = _put(store, mark=made)
    assert got["doc"]["mark"] == made
    assert ownermark.check(got["doc"], public, now=NOW)


def _publish(store, **doc):
    folder = store / "console"
    folder.mkdir(exist_ok=True)
    (folder / f"{intents.LIMITS_DOC}.json").write_text(json.dumps(doc))


def test_the_published_limits_keep_only_whole_numbers_in_range(store):
    assert intents.limits_in_force(store) == {}
    _publish(
        store,
        limits={
            "a": {"per_hour": 5},
            "b": {"per_hour": True},
            "c": {"per_hour": intents.MAX_LIMIT + 1},
            "d": {"per_hour": -1},
            "e": "5",
        },
    )
    assert intents.limits_in_force(store) == {"a": 5}
    _publish(store, limits="nonsense", bursts=["nonsense"])
    assert intents.limits_in_force(store) == {}
    assert intents.bursts_in_force(store) == {}


def test_a_burst_limit_shows_in_the_budget_and_in_its_line(store):
    _publish(store, limits={"tester": {"per_hour": 10}}, bursts={"tester": 3})
    assert intents.bursts_in_force(store) == {"tester": 3}
    _put(store)
    got = intents.budget("tester", store=store, pinned=0, now=NOW)
    assert got["per_hour"] == 10 and got["used"] == 1 and got["per_minute"] == 3
    assert "3 a minute" in intents.budget_line(got)


@pytest.mark.parametrize(
    "page, base",
    [
        ("", ""),
        ("  ", ""),
        ("https://x/crowsnest", "https://x/crowsnest/"),
        ("https://x/crowsnest/#approvals", "https://x/crowsnest/"),
        ("https://x/p?host=a#lens=map", "https://x/p?host=a"),
    ],
)
def test_page_base_takes_a_fragment_and_ends_in_a_slash(page, base):
    assert intents.page_base(page) == base


def _approval(store, intent, **fields):
    path = store / "intents" / f"{intent}.json"
    doc = json.loads(path.read_text())
    doc["approval"] = {"asked_at": "2026-02-01T12:00:00Z", "state": "pending", **fields}
    doc["delivery"] = "approval"
    path.write_text(json.dumps(doc))


def test_held_lists_pending_approvals_with_a_link_and_approvals_lists_all(store):
    one, two = _put(store), _put(store, source="other")
    _approval(store, one["id"])
    _approval(store, two["id"], state="declined", decided_at="2026-02-01T12:01:00Z")
    page = "https://x/crowsnest"
    held = intents.held(store=store, page=page)
    assert [row["id"] for row in held] == [one["id"]]
    assert held[0]["link"].startswith("https://x/crowsnest/#")
    states = {
        row["id"]: row["state"] for row in intents.approvals(store=store, page=page)
    }
    assert states == {one["id"]: "pending", two["id"]: "declined"}
    assert intents.held(store=store) and intents.held(store=store)[0]["link"] == ""
