"""The hourly limit queues instead of refusing (#288), end to end through the
courier's tick against a store in a directory.

A connector's messages carry their sender's hourly limit (``rate``). The courier releases
at most that many per source in any hour, oldest first, and the rest wait, ``queued``, with
their place as their status line. A ``limit`` document changes a source's limit: lower (or
0, pause) at once, higher only on the page's Approve.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

import json
import re
from datetime import timedelta

import pytest
from test_courier import (  # noqa: F401  (the fixtures are used by name)
    NOW,
    _accepting_home,
    _board,
    _session,
    fake_live,
    fake_recap,
    put,
    read,
    remote,
)

from crowsnest import courier, intents

OWNER = {
    "deliver_intents": True,
    "deliver_sources": ("console", "claude-ai"),
    "owner_sources": ("claude-ai",),
}


def _page_limit(remote, source, per_hour, **kw):
    """A limit as the page writes it (its own ``console`` source), which the command line
    no longer can (#501)."""
    got = intents.limit(source, per_hour, store=remote, **kw)
    path = remote / "intents" / f"{got['id']}.json"
    doc = {**json.loads(path.read_text()), "source": "console"}
    path.write_text(json.dumps(doc))
    return {**got, "doc": doc}


def _msg(remote, doc_id, at, *, per_hour=2, source="claude-ai", text=None):
    put(
        remote,
        "intents",
        doc_id,
        {
            "kind": "tell",
            "session": "fixer",
            "text": text or f"payload-{doc_id}",
            "status": "queued",
            "source": source,
            "at": at,
            "rate": {"per_hour": per_hour},
        },
    )


def _tick(remote, tmp_path, at=NOW, **options):
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    pushes = []
    moved = courier.tick(
        str(remote),
        mirror=tmp_path / "mirror",
        copy=courier.dir_copy,
        recap=fake_recap,
        live=fake_live,
        events_path=tmp_path / "events.jsonl",
        now=at,
        find=find,
        deliver=deliver,
        announce=lambda title, body, **_: pushes.append((title, body)) or True,
        **{**OWNER, **options},
    )
    return moved, delivered, pushes


def _texts(delivered):
    return [m.group(1) for _, t in delivered if (m := re.search(r"payload-([\w-]+)", t))]


def test_past_the_limit_messages_wait_oldest_first_and_go_when_there_is_room(
    remote, tmp_path
):
    # ids out of time order: the queue goes by when they were sent, not by id
    _msg(remote, "z-first", "2026-02-01T11:00:00Z")
    _msg(remote, "a-second", "2026-02-01T11:00:01Z")
    _msg(remote, "m-third", "2026-02-01T11:00:02Z")
    _msg(remote, "b-fourth", "2026-02-01T11:00:03Z")
    moved, delivered, _ = _tick(remote, tmp_path)
    assert _texts(delivered) == ["z-first", "a-second"]
    assert moved["waiting"] == 2
    third, fourth = (
        read(remote, "intents", "m-third"),
        read(remote, "intents", "b-fourth"),
    )
    assert third["status"] == fourth["status"] == "queued"
    assert intents.QUEUE_MARK in third["answer"] and "next in line" in third["answer"]
    assert "1 ahead of it" in fourth["answer"]
    status = intents.status("b-fourth", store=remote)
    assert status["status"] == "queued" and intents.QUEUE_MARK in status["answer"]
    # within the hour: nothing more
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(minutes=30))
    assert delivered == []
    # an hour after the first two: the next two, in order
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(hours=1, minutes=1))
    assert _texts(delivered) == ["m-third", "b-fourth"]


def test_a_new_message_never_overtakes_one_already_waiting(remote, tmp_path):
    _msg(remote, "m1", "2026-02-01T11:00:00Z", per_hour=1)
    _msg(remote, "m2", "2026-02-01T11:00:01Z", per_hour=1)
    _tick(remote, tmp_path)
    _msg(remote, "m3", "2026-02-01T12:59:00Z", per_hour=1)
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(hours=1, minutes=1))
    assert _texts(delivered) == ["m2"]
    assert "next in line" in read(remote, "intents", "m3")["answer"]


def test_other_sources_and_unrated_messages_are_not_limited(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"c{i}", f"2026-02-01T11:00:0{i}Z", per_hour=1)
    put(
        remote,
        "intents",
        "page",
        {
            "kind": "tell",
            "session": "fixer",
            "text": "payload-page",
            "status": "queued",
            "source": "console",
            "at": "2026-02-01T11:00:00Z",
        },
    )
    _, delivered, _ = _tick(remote, tmp_path)
    assert sorted(_texts(delivered)) == ["c0", "page"]


def test_lowering_applies_at_once_and_zero_pauses(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"m{i}", f"2026-02-01T11:00:0{i}Z", per_hour=10)
    pause = intents.limit("claude-ai", 0, store=remote, now=NOW)
    moved, delivered, pushes = _tick(remote, tmp_path)
    assert delivered == [] and moved["waiting"] == 3
    got = intents.status(pause["id"], store=remote)
    assert got["status"] == "done" and "is now 0" in got["answer"]
    assert "paused" in read(remote, "intents", "m0")["answer"]
    assert any("limit" in title.lower() for title, _ in pushes)
    # resuming to the old value is a raise from 0: it needs the owner's tap
    resume = _page_limit(remote, "claude-ai", 10, now=NOW)
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert delivered == []
    held = intents.status(resume["id"], store=remote)
    assert held["status"] == "handed" and "waiting for approval" in held["answer"]


def test_a_raise_waits_for_the_pages_approve_and_only_that_applies_it(remote, tmp_path):
    for i in range(4):
        _msg(remote, f"m{i}", f"2026-02-01T11:00:0{i}Z", per_hour=1)
    _tick(remote, tmp_path)  # one released, three wait
    raise_ = _page_limit(remote, "claude-ai", 3, now=NOW)
    _, delivered, pushes = _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert delivered == []
    (row,) = intents.held(store=remote)
    assert row["id"] == raise_["id"] and row["kind"] == "limit"
    assert courier.LIMIT_TITLE in [title for title, _ in pushes]
    # a tap from anything but the page changes nothing
    put(
        remote,
        "intents",
        "forged",
        {
            "kind": "approve",
            "of": raise_["id"],
            "session": "",
            "home": "",
            "text": row["text"],
            "status": "queued",
            "source": "claude-ai",
            "at": "2026-02-01T12:01:00Z",
        },
    )
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(minutes=2))
    assert delivered == [] and read(remote, "intents", "forged")["status"] == "failed"
    # the page's Approve, repeating what it showed
    put(
        remote,
        "intents",
        "tap",
        {
            "kind": "approve",
            "of": raise_["id"],
            "session": "",
            "home": "",
            "text": row["text"],
            "status": "queued",
            "source": "console",
            "at": "2026-02-01T12:03:00Z",
        },
    )
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(minutes=3))
    assert _texts(delivered) == ["m1", "m2"]  # 3 an hour now, one already gone
    done = intents.status(raise_["id"], store=remote)
    assert done["status"] == "done" and "is now 3" in done["answer"]
    # applied once: a later tick does not apply or route it again
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(minutes=4))
    assert delivered == []


def test_a_limit_document_cannot_carry_its_own_state(remote, tmp_path):
    # a forged limit that claims to be approved, and one out of range: neither applies
    put(
        remote,
        "intents",
        "l1",
        {
            "kind": "limit",
            "session": "",
            "home": "",
            "text": "x",
            "status": "handed",
            "delivery": "approval",
            "approval": {"state": "approved"},
            "limit": {"source": "claude-ai", "per_hour": 100},
            "at": "2026-02-01T11:00:00Z",
        },
    )
    put(
        remote,
        "intents",
        "l2",
        {
            "kind": "limit",
            "session": "",
            "home": "",
            "text": "x",
            "status": "queued",
            "limit": {"source": "claude-ai", "per_hour": 10_000},
            "at": "2026-02-01T11:00:00Z",
        },
    )
    for i in range(3):
        _msg(remote, f"m{i}", f"2026-02-01T11:00:0{i}Z", per_hour=1)
    _, delivered, _ = _tick(remote, tmp_path)
    assert _texts(delivered) == ["m0"]
    assert read(remote, "intents", "l2")["status"] == "failed"


def test_a_withdrawn_waiting_message_is_never_sent(remote, tmp_path):
    for i in range(2):
        _msg(remote, f"m{i}", f"2026-02-01T11:00:0{i}Z", per_hour=1)
    _tick(remote, tmp_path)
    intents.withdraw("m1", store=remote, source="claude-ai", now=NOW)
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(hours=2))
    assert delivered == [] and read(remote, "intents", "m1")["delivery"] == "withdrawn"


def test_a_risky_message_is_still_screened_when_its_turn_comes(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:00:00Z", per_hour=1)
    _msg(
        remote, "m1", "2026-02-01T11:00:01Z", per_hour=1, text="git push --force to main"
    )
    _tick(remote, tmp_path)
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(hours=1, minutes=1))
    assert delivered == []
    assert read(remote, "intents", "m1")["delivery"] == "approval"


@pytest.mark.parametrize("burst", [0, 1])
def test_a_text_rewritten_after_it_was_screened_is_screened_again_not_delivered(
    remote, tmp_path, burst
):
    # #455 item 3: a screen verdict belongs to the text it saw, not to the intent id.
    def tick(at, status):
        find, delivered, deliver = _board({"fixer": _session("fixer", status=status)})
        courier.tick(
            str(remote),
            mirror=tmp_path / "mirror",
            copy=courier.dir_copy,
            recap=fake_recap,
            live=fake_live,
            events_path=tmp_path / "events.jsonl",
            now=at,
            find=find,
            deliver=deliver,
            announce=lambda *a, **k: True,
            burst=burst,
            **OWNER,
        )
        return delivered

    _msg(remote, "m0", "2026-02-01T11:59:00Z", per_hour=30)
    assert tick(NOW, "waiting") == []  # screened, passed, held for the busy session
    doc = read(remote, "intents", "m0")
    assert doc["delivery"] == "pending"
    put(remote, "intents", "m0", {**doc, "text": "git push --force origin main"})
    assert tick(NOW + timedelta(seconds=20), "idle") == []
    assert read(remote, "intents", "m0")["delivery"] == "approval"


def test_an_unchanged_text_still_goes_to_its_session_once_it_is_free(remote, tmp_path):
    find, delivered, deliver = _board({"fixer": _session("fixer", status="waiting")})
    kw = dict(
        mirror=tmp_path / "mirror",
        copy=courier.dir_copy,
        recap=fake_recap,
        live=fake_live,
        events_path=tmp_path / "events.jsonl",
        announce=lambda *a, **k: True,
        **OWNER,
    )
    _msg(remote, "m0", "2026-02-01T11:59:00Z", per_hour=30)
    courier.tick(str(remote), now=NOW, find=find, deliver=deliver, **kw)
    find, delivered, deliver = _board({"fixer": _session("fixer", status="idle")})
    courier.tick(
        str(remote), now=NOW + timedelta(seconds=20), find=find, deliver=deliver, **kw
    )
    assert _texts(delivered) == ["m0"]


# --- the adversarial review's findings -------------------------------------------------


def _limit_doc(remote, doc_id, per_hour, at, **fields):
    put(
        remote,
        "intents",
        doc_id,
        {
            "kind": "limit",
            "session": "",
            "home": "",
            "text": intents.limit_text("claude-ai", per_hour),
            "limit": {"source": "claude-ai", "per_hour": per_hour},
            "status": "queued",
            "at": at,
            **fields,
        },
    )


def test_a_message_carrying_a_higher_rate_cannot_widen_the_cap(remote, tmp_path):
    for i in range(5):
        _msg(remote, f"m{i}", f"2026-02-01T11:00:0{i}Z", per_hour=2)
    _msg(remote, "wide", "2026-02-01T11:00:09Z", per_hour=120)
    _, delivered, _ = _tick(remote, tmp_path)
    assert _texts(delivered) == ["m0", "m1"]  # the smallest rate decides


def test_a_high_rate_in_the_store_cannot_turn_a_raise_into_a_lower(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:00:00Z", per_hour=10)
    _msg(remote, "wide", "2026-02-01T11:00:01Z", per_hour=120)
    raise_ = intents.limit("claude-ai", 100, store=remote, by="claude-ai", now=NOW)
    _tick(remote, tmp_path)
    assert intents.status(raise_["id"], store=remote)["status"] == "handed"  # held


def test_a_pause_holds_messages_that_carry_no_rate(remote, tmp_path):
    intents.limit("claude-ai", 0, store=remote, now=NOW)
    put(
        remote,
        "intents",
        "bare",
        {
            "kind": "tell",
            "session": "fixer",
            "text": "payload-bare",
            "status": "queued",
            "source": "claude-ai",
            "at": "2026-02-01T11:59:00Z",
        },
    )
    _, delivered, _ = _tick(remote, tmp_path)
    assert delivered == [] and "paused" in read(remote, "intents", "bare")["answer"]


def test_a_limit_rewritten_after_its_card_is_not_applied(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:00:00Z", per_hour=1)
    raise_ = _page_limit(remote, "claude-ai", 15, now=NOW)
    _tick(remote, tmp_path)
    path = remote / "intents" / f"{raise_['id']}.json"
    held = read(remote, "intents", raise_["id"])
    put(
        remote,
        "intents",
        raise_["id"],
        {**held, "limit": {"source": "claude-ai", "per_hour": 120}},
    )
    put(
        remote,
        "intents",
        "tap",
        {
            "kind": "approve",
            "of": raise_["id"],
            "session": "",
            "home": "",
            "text": held["text"],
            "status": "queued",
            "source": "console",
            "at": "2026-02-01T12:01:00Z",
        },
    )
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert "is now" not in str(read(remote, "intents", raise_["id"]).get("answer"))
    assert path.exists()
    # words that do not match the limit are never applied either
    _limit_doc(
        remote,
        "lie",
        0,
        "2026-02-01T12:02:00Z",
        text="set claude-ai's hourly message limit to 1",
    )
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=2))
    assert read(remote, "intents", "lie")["status"] == "failed"


def test_an_applied_limit_is_never_applied_again(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"m{i}", f"2026-02-01T11:00:0{i}Z", per_hour=1)
    raise_ = _page_limit(remote, "claude-ai", 3, now=NOW)
    _tick(remote, tmp_path)
    held = read(remote, "intents", raise_["id"])
    put(
        remote,
        "intents",
        "tap",
        {
            "kind": "approve",
            "of": raise_["id"],
            "session": "",
            "home": "",
            "text": held["text"],
            "status": "queued",
            "source": "console",
            "at": "2026-02-01T12:01:00Z",
        },
    )
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    intents.limit("claude-ai", 1, store=remote, now=NOW + timedelta(minutes=2))
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=2))
    # replay: the applied raise rewritten to look approved and handed again
    put(
        remote,
        "intents",
        raise_["id"],
        {
            **read(remote, "intents", raise_["id"]),
            "status": "handed",
            "delivery": "approval",
        },
    )
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=3))
    _msg(remote, "late", "2026-02-01T12:03:30Z", per_hour=1)
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(minutes=4))
    assert delivered == []  # still 1 an hour, not 3


def test_one_raise_waits_at_a_time_and_a_later_change_supersedes_it(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:00:00Z", per_hour=1)
    first = intents.limit("claude-ai", 50, store=remote, by="claude-ai", now=NOW)
    second = intents.limit(
        "claude-ai", 60, store=remote, by="claude-ai", now=NOW + timedelta(seconds=1)
    )
    _, _, pushes = _tick(remote, tmp_path)
    assert intents.status(first["id"], store=remote)["status"] == "handed"
    assert intents.status(second["id"], store=remote)["status"] == "failed"
    assert [t for t, _ in pushes].count(courier.LIMIT_TITLE) == 1
    intents.limit("claude-ai", 0, store=remote, now=NOW + timedelta(minutes=1))
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    got = intents.status(first["id"], store=remote)
    assert got["status"] == "failed" and "superseded" in got["answer"]


def test_a_pending_raise_can_be_withdrawn_by_who_asked(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:00:00Z", per_hour=1)
    raise_ = intents.limit("claude-ai", 50, store=remote, by="claude-ai", now=NOW)
    _tick(remote, tmp_path)
    intents.withdraw(raise_["id"], store=remote, source="claude-ai", now=NOW)
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert read(remote, "intents", raise_["id"])["delivery"] == "withdrawn"
    assert intents.held(store=remote) == []


def test_put_also_bounds_an_hour_for_a_courier_that_predates_the_limit(
    remote, monkeypatch
):
    import pytest

    monkeypatch.setattr(intents, "MAX_LIMIT", 6)  # the hourly bound, whatever the limit
    for i in range(6):
        intents.put(
            "tell",
            "fixer",
            f"t{i}",
            store=remote,
            source="claude-ai",
            max_per_hour=2,
            now=NOW,
        )
        # an old courier released it at once: it is no longer queued
        for q in (remote / "intents").glob("*.json"):
            q.write_text(q.read_text().replace('"queued"', '"handed"'))
    with pytest.raises(ValueError, match=intents.QUEUE_MARK):
        intents.put(
            "tell",
            "fixer",
            "t6",
            store=remote,
            source="claude-ai",
            max_per_hour=2,
            now=NOW,
        )
    with pytest.raises(ValueError):
        intents.put(
            "tell",
            "fixer",
            "x",
            store=remote,
            source="claude-ai",
            max_per_hour=7,
            now=NOW,
        )


def test_an_unrated_message_from_a_limited_source_waits_its_turn(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"m{i}", f"2026-02-01T11:00:0{i}Z", per_hour=1)
    put(
        remote,
        "intents",
        "bare",
        {
            "kind": "tell",
            "session": "fixer",
            "text": "payload-bare",
            "status": "queued",
            "source": "claude-ai",
            "at": "2026-02-01T11:00:09Z",
        },
    )
    _, delivered, _ = _tick(remote, tmp_path)
    assert _texts(delivered) == ["m0"]


def test_the_pages_own_messages_are_never_limited(remote, tmp_path):
    import pytest

    with pytest.raises(ValueError, match="never limited"):
        intents.limit("console", 0, store=remote, now=NOW)
    put(
        remote,
        "intents",
        "forged",
        {
            "kind": "limit",
            "session": "",
            "home": "",
            "status": "queued",
            "text": intents.limit_text("console", 0),
            "limit": {"source": "console", "per_hour": 0},
            "at": "2026-02-01T11:00:00Z",
        },
    )
    put(
        remote,
        "intents",
        "page",
        {
            "kind": "tell",
            "session": "fixer",
            "text": "payload-page",
            "status": "queued",
            "source": "console",
            "at": "2026-02-01T11:00:01Z",
        },
    )
    _, delivered, _ = _tick(remote, tmp_path)
    assert _texts(delivered) == ["page"]
    assert read(remote, "intents", "forged")["status"] == "failed"


def test_no_message_can_raise_the_floor_above_the_default(remote, tmp_path):
    # only a high-rate message in the store: the default still decides, and 120 is a raise
    _msg(remote, "wide", "2026-02-01T11:00:00Z", per_hour=100)
    raise_ = intents.limit("claude-ai", 120, store=remote, by="claude-ai", now=NOW)
    _tick(remote, tmp_path)
    assert intents.status(raise_["id"], store=remote)["status"] == "handed"
    # an old delivered message at rate 1 does not hold the source at 1
    put(
        remote,
        "intents",
        "old",
        {
            "kind": "tell",
            "session": "fixer",
            "text": "payload-old",
            "status": "done",
            "source": "claude-ai",
            "at": "2026-02-01T09:00:00Z",
            "rate": {"per_hour": 1},
        },
    )
    for i in range(3):
        _msg(remote, f"n{i}", f"2026-02-01T11:30:0{i}Z", per_hour=10)
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert len(_texts(delivered)) == 3


def test_the_owners_request_replaces_a_waiting_card_and_a_failed_apply_says_so(
    remote, tmp_path
):
    _msg(remote, "m0", "2026-02-01T11:00:00Z", per_hour=1)
    theirs = intents.limit("claude-ai", 50, store=remote, by="claude-ai", now=NOW)
    _tick(remote, tmp_path)
    mine = _page_limit(remote, "claude-ai", 30, now=NOW + timedelta(minutes=1))
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert "superseded" in intents.status(theirs["id"], store=remote)["answer"]
    assert intents.status(mine["id"], store=remote)["status"] == "handed"
    # the connector lowering does not supersede the owner's waiting raise
    intents.limit(
        "claude-ai", 1, store=remote, by="claude-ai", now=NOW + timedelta(minutes=2)
    )
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=2))
    assert intents.status(mine["id"], store=remote)["status"] == "handed"
    # a tap on a card whose words no longer match: the tap itself says it failed
    held = read(remote, "intents", mine["id"])
    put(
        remote,
        "intents",
        mine["id"],
        {**held, "text": "set claude-ai's hourly message limit to 31"},
    )
    put(
        remote,
        "intents",
        "tap",
        {
            "kind": "approve",
            "of": mine["id"],
            "session": "",
            "home": "",
            "text": "set claude-ai's hourly message limit to 31",
            "status": "queued",
            "source": "console",
            "at": "2026-02-01T12:03:00Z",
        },
    )
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=3))
    assert read(remote, "intents", "tap")["status"] == "failed"


def test_the_courier_publishes_the_limits_the_owner_set(remote, tmp_path):
    # tw_platform#742: a sender on the store's machine counts against the owner's limit
    put(
        remote,
        "intents",
        "lower",
        {
            "kind": "limit",
            "session": "",
            "home": "",
            "text": intents.limit_text("claude-ai", 1),
            "limit": {"source": "claude-ai", "per_hour": 1},
            "status": "queued",
            "source": "console",
            "at": "2026-02-01T11:59:00Z",
        },
    )
    _tick(remote, tmp_path)
    assert intents.limits_in_force(remote) == {"claude-ai": 1}
    got = intents.put(
        "tell", "fixer", "go", store=remote, source="claude-ai", max_per_hour=10, now=NOW
    )
    assert got["budget"]["per_hour"] == 1 and got["budget"]["left"] == 0


# --- The burst limit (#290): at most B a minute, the rest wait in the same queue ---------


def test_the_burst_limit_spreads_a_rapid_series_over_minutes_oldest_first(
    remote, tmp_path
):
    for i in range(5):
        _msg(remote, f"b{i}", f"2026-02-01T11:59:0{i}Z", per_hour=10)
    moved, delivered, _ = _tick(remote, tmp_path, burst=2)
    assert _texts(delivered) == ["b0", "b1"] and moved["waiting"] == 3
    line = read(remote, "intents", "b2")["answer"]
    assert line == (
        f"{intents.QUEUE_MARK} (10 an hour and 2 a minute from claude-ai): "
        "next in line; room from about 12:01 UTC"
    )
    assert "1 ahead of it" in read(remote, "intents", "b3")["answer"]
    # within the minute: nothing more, however much hourly room is left
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(seconds=30), burst=2)
    assert delivered == []
    # a minute on: the next two, in order; another minute: the last
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(seconds=61), burst=2)
    assert _texts(delivered) == ["b2", "b3"]
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(seconds=122), burst=2)
    assert _texts(delivered) == ["b4"]


def test_off_the_burst_limit_changes_nothing(remote, tmp_path):
    for i in range(5):
        _msg(remote, f"b{i}", f"2026-02-01T11:59:0{i}Z", per_hour=10)
    moved, delivered, _ = _tick(remote, tmp_path, burst=0)
    assert len(delivered) == 5 and moved["waiting"] == 0


def test_the_burst_binds_first_then_the_hourly_limit_and_each_line_says_so(
    remote, tmp_path
):
    for i in range(5):
        _msg(remote, f"h{i}", f"2026-02-01T11:59:0{i}Z", per_hour=3)
    _, delivered, _ = _tick(remote, tmp_path, burst=2)
    assert _texts(delivered) == ["h0", "h1"]  # the burst binds: 2 of 3 an hour
    assert read(remote, "intents", "h2")["answer"].endswith(
        "next in line; room from about 12:01 UTC"
    )
    # h2 takes the burst's room at 12:01, the hourly limit is then spent until h0 and h1
    # age out, and both h3 and h4 fit in that minute's burst
    assert read(remote, "intents", "h4")["answer"].endswith(
        "2 ahead of it; room from about 13:00 UTC"
    )
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(seconds=61), burst=2)
    assert _texts(delivered) == ["h2"]  # burst room for 2, hourly room for 1
    line = read(remote, "intents", "h3")["answer"]
    assert "3 an hour and 2 a minute" in line and line.endswith("13:00 UTC")
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(minutes=5), burst=2)
    assert delivered == []


def test_a_tick_a_little_under_a_minute_later_still_finds_burst_room(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"e{i}", f"2026-02-01T11:59:0{i}Z", per_hour=10)
    _, delivered, _ = _tick(remote, tmp_path, at=NOW + timedelta(seconds=1), burst=1)
    assert _texts(delivered) == ["e0"]
    # a scheduler's next tick, started 59.9 s after the last one's whole-second stamp
    later = NOW + timedelta(seconds=60, milliseconds=900)
    _, delivered, _ = _tick(remote, tmp_path, at=later, burst=1)
    assert _texts(delivered) == ["e1"]


def test_messages_held_for_a_busy_session_are_delivered_at_the_burst_rate_too(
    remote, tmp_path
):
    def tick(at, status):
        find, delivered, deliver = _board({"fixer": _session("fixer", status=status)})
        courier.tick(
            str(remote),
            mirror=tmp_path / "mirror",
            copy=courier.dir_copy,
            recap=fake_recap,
            live=fake_live,
            events_path=tmp_path / "events.jsonl",
            now=at,
            find=find,
            deliver=deliver,
            announce=lambda *a, **k: True,
            burst=3,
            **OWNER,
        )
        return _texts(delivered)

    for i in range(9):
        _msg(remote, f"b{i}", f"2026-02-01T11:59:0{i}Z", per_hour=30)
    # released three a minute into "held for the busy session"
    for k in range(4):
        assert tick(NOW + timedelta(seconds=61 * k), "waiting") == []
    # the session is free: they still go three a minute, oldest first
    sent = []
    for k in range(4, 8):
        got = tick(NOW + timedelta(seconds=61 * k), "idle")
        assert len(got) <= 3
        sent += got
    assert sent == [f"b{i}" for i in range(9)]


def test_a_message_held_for_a_busy_session_is_not_overtaken_by_a_newer_one(
    remote, tmp_path
):
    # #446: released new messages used to take the minute's burst room before the
    # messages held for their (now free) session were retried.
    def tick(at, status):
        find, delivered, deliver = _board({"fixer": _session("fixer", status=status)})
        courier.tick(
            str(remote),
            mirror=tmp_path / "mirror",
            copy=courier.dir_copy,
            recap=fake_recap,
            live=fake_live,
            events_path=tmp_path / "events.jsonl",
            now=at,
            find=find,
            deliver=deliver,
            announce=lambda *a, **k: True,
            burst=1,
            **OWNER,
        )
        return _texts(delivered)

    _msg(remote, "m0", "2026-02-01T11:59:00Z", per_hour=30)
    assert tick(NOW, "waiting") == []  # released, and held for the busy session
    _msg(remote, "m1", "2026-02-01T11:59:30Z", per_hour=30)
    # the session is free again: the older message goes first, the newer one waits
    assert tick(NOW + timedelta(seconds=20), "idle") == ["m0"]
    assert intents.QUEUE_MARK in read(remote, "intents", "m1")["answer"]
    assert tick(NOW + timedelta(seconds=81), "idle") == ["m1"]


def test_the_burst_limit_never_holds_the_pages_own_messages(remote, tmp_path):
    for i in range(3):
        put(
            remote,
            "intents",
            f"p{i}",
            {
                "kind": "tell",
                "session": "fixer",
                "text": f"payload-p{i}",
                "status": "queued",
                "source": "console",
                "at": f"2026-02-01T11:59:0{i}Z",
            },
        )
    _, delivered, _ = _tick(remote, tmp_path, burst=1)
    assert sorted(_texts(delivered)) == ["p0", "p1", "p2"]


def test_a_paused_source_stays_paused_whatever_the_burst(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:00:00Z", per_hour=10)
    intents.limit("claude-ai", 0, store=remote, now=NOW)
    _, delivered, _ = _tick(remote, tmp_path, burst=5)
    assert delivered == []
    assert "paused" in read(remote, "intents", "m0")["answer"]


def test_a_burst_that_is_not_a_count_is_refused(remote, tmp_path):
    import pytest

    for bad in (-1, intents.MAX_LIMIT + 1, True, 2.5):
        with pytest.raises(ValueError, match="burst"):
            _tick(remote, tmp_path, burst=bad)


def test_the_courier_table_reads_burst_per_minute_and_tools_pass_it(
    remote, tmp_path, monkeypatch
):
    import pytest

    from crowsnest import tools
    from crowsnest.config import courier_settings

    config = tmp_path / "c.toml"
    assert courier_settings(path=config).burst_per_minute == 0
    for bad in ("-1", str(intents.MAX_LIMIT + 1), "true", "2.5"):
        config.write_text(f"[courier]\nburst_per_minute = {bad}\n")
        with pytest.raises(ValueError, match="burst_per_minute"):
            courier_settings(path=config)
    config.write_text(f"[courier]\nremote = '{remote}'\nburst_per_minute = 3\n")
    assert courier_settings(path=config).burst_per_minute == 3
    seen = {}
    monkeypatch.setattr(courier, "tick", lambda remote, **kw: seen.update(kw) or {})
    tools.courier(config=config, events_path=tmp_path / "e.jsonl")
    assert seen["burst"] == 3


# --- A per-source burst, and a budget line that knows it (#435) --------------------------


def test_a_burst_table_limits_each_source_by_its_own_entry(remote, tmp_path):
    for i in range(4):
        _msg(remote, f"a{i}", f"2026-02-01T11:59:0{i}Z", per_hour=10, source="claude-ai")
        _msg(remote, f"o{i}", f"2026-02-01T11:59:1{i}Z", per_hour=10, source="other")
    _, delivered, _ = _tick(
        remote,
        tmp_path,
        burst={"claude-ai": 1},
        deliver_sources=("console", "claude-ai", "other"),
    )
    # claude-ai: one a minute; other has no entry, so it is not burst-limited at all
    assert _texts(delivered).count("a0") == 1 and "a1" not in _texts(delivered)
    assert {"o0", "o1", "o2", "o3"} <= set(_texts(delivered))
    assert "1 a minute" in read(remote, "intents", "a1")["answer"]


def test_the_star_entry_is_the_default_and_an_entry_beats_it(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"a{i}", f"2026-02-01T11:59:0{i}Z", per_hour=10)
    _, delivered, _ = _tick(remote, tmp_path, burst={"*": 1, "claude-ai": 2})
    assert _texts(delivered) == ["a0", "a1"]


def test_a_bad_burst_table_is_refused():
    import pytest

    for bad in ({"claude-ai": -1}, {"claude-ai": True}, {"claude-ai": 2.5}, {1: 2}):
        with pytest.raises(ValueError, match="burst"):
            courier._burst_table(bad)


def test_the_courier_table_takes_a_burst_table(tmp_path):
    import pytest

    from crowsnest.config import courier_settings

    config = tmp_path / "c.toml"
    config.write_text("[courier]\nburst_per_minute = { claude-ai = 3, '*' = 1 }\n")
    assert courier_settings(path=config).burst_per_minute == {"claude-ai": 3, "*": 1}
    config.write_text("[courier.burst_per_minute]\nclaude-ai = 'x'\n")
    with pytest.raises(ValueError, match="burst_per_minute"):
        courier_settings(path=config)


def test_the_budget_line_says_messages_go_out_a_few_a_minute(remote, tmp_path):
    before = intents.put(
        "tell", "fixer", "go", store=remote, source="claude-ai", max_per_hour=10, now=NOW
    )["budget"]
    assert "per_minute" not in before
    assert "a minute" not in intents.budget_line(before)
    _tick(remote, tmp_path, burst=3)
    assert intents.bursts_in_force(remote) == {"*": 3}
    after = intents.put(
        "tell", "fixer", "go2", store=remote, source="claude-ai", max_per_hour=10, now=NOW
    )["budget"]
    assert after["per_minute"] == 3
    assert "at most 3 a minute" in intents.budget_line(after)
    _tick(remote, tmp_path, burst={"claude-ai": 2})
    assert intents.bursts_in_force(remote) == {"claude-ai": 2}


def test_a_zero_entry_turns_that_source_off_whatever_the_default(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"a{i}", f"2026-02-01T11:59:0{i}Z", per_hour=10)
    _, delivered, _ = _tick(remote, tmp_path, burst={"claude-ai": 0, "*": 1})
    assert _texts(delivered) == ["a0", "a1", "a2"]
    # published with its 0, so the sender's budget does not borrow the default (#454)
    assert intents.bursts_in_force(remote) == {"claude-ai": 0, "*": 1}
    budget = intents.budget("claude-ai", store=remote, pinned=10, now=NOW)
    assert "per_minute" not in budget
    assert "a minute" not in intents.budget_line(budget)


# --- Listing what waits for a limit, so a sender can withdraw it (#435) ------------------


def test_queued_lists_what_waits_its_turn_and_not_what_was_sent(remote, tmp_path):
    for i in range(4):
        _msg(remote, f"q{i}", f"2026-02-01T11:59:0{i}Z", per_hour=2)
    _tick(remote, tmp_path)  # two go out, two wait
    rows = intents.queued(store=remote)
    assert [r["id"] for r in rows] == ["q2", "q3"]
    assert all(r["answer"].startswith(intents.QUEUE_MARK) for r in rows)
    assert all("text" not in r for r in rows)
    assert intents.queued(store=remote, source="other") == []
    assert [r["id"] for r in intents.queued(store=remote, source="claude-ai")] == [
        "q2",
        "q3",
    ]


def test_a_lost_id_can_be_found_and_withdrawn(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"w{i}", f"2026-02-01T11:59:0{i}Z", per_hour=1)
    _tick(remote, tmp_path)
    (waiting, *_) = intents.queued(store=remote, source="claude-ai")
    intents.withdraw(waiting["id"], store=remote, source="claude-ai")
    _tick(remote, tmp_path, at=NOW + timedelta(seconds=5))
    assert waiting["id"] not in [r["id"] for r in intents.queued(store=remote)]
    assert read(remote, "intents", waiting["id"])["status"] == "failed"


def test_the_cli_lists_the_queue(remote, tmp_path, capsys):
    from crowsnest import __main__ as cli

    assert "no messages" in cli.intent_queued(store=str(remote))
    for i in range(2):
        _msg(remote, f"c{i}", f"2026-02-01T11:59:0{i}Z", per_hour=1)
    _tick(remote, tmp_path)
    out = cli.intent_queued(store=str(remote))
    assert out.startswith("c1  11:59 UTC  to fixer") and intents.QUEUE_MARK in out
    import json

    assert [
        r["id"] for r in json.loads(cli.intent_queued(store=str(remote), json=True))
    ] == ["c1"]


def test_a_clock_step_back_holds_a_burst_for_a_minute_not_for_the_step(remote, tmp_path):
    """A stamp dated after now reads as now (#454): a step back of ten minutes delays the
    next message by the burst's minute, not by the ten minutes."""
    early = NOW - timedelta(minutes=20)
    for i in range(2):
        _msg(remote, f"c{i}", courier._iso(early + timedelta(seconds=i)), per_hour=10)
    _, first, _ = _tick(remote, tmp_path, burst=1)
    assert _texts(first) == ["c0"]
    back = NOW - timedelta(minutes=10)
    _, during, _ = _tick(remote, tmp_path, at=back, burst=1)
    assert _texts(during) == []
    _, after, _ = _tick(remote, tmp_path, at=back + timedelta(seconds=61), burst=1)
    assert _texts(after) == ["c1"]


def test_a_raise_from_the_command_line_does_not_replace_the_owners_card(remote, tmp_path):
    """#501: a limit with no source is not the page's: it queues behind a waiting raise."""
    _msg(remote, "m0", "2026-02-01T11:00:00Z", per_hour=1)
    page = _page_limit(remote, "claude-ai", 30, now=NOW)
    _tick(remote, tmp_path)
    cli = intents.limit("claude-ai", 40, store=remote, now=NOW + timedelta(minutes=1))
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert intents.status(page["id"], store=remote)["status"] == "handed"
    assert "superseded" not in intents.status(page["id"], store=remote)["answer"]
    assert intents.status(cli["id"], store=remote)["status"] != "handed"


def test_a_lowering_with_no_source_leaves_the_owners_waiting_raise(remote, tmp_path):
    """The review of #501: only the page's mark makes a limit the owner's, so a command-line
    lowering (no source) is treated like a connector's: the owner's raise stands."""
    _msg(remote, "m0", "2026-02-01T11:00:00Z", per_hour=1)
    page = _page_limit(remote, "claude-ai", 30, now=NOW)
    _tick(remote, tmp_path)
    assert intents.status(page["id"], store=remote)["status"] == "handed"
    intents.limit("claude-ai", 0, store=remote, now=NOW + timedelta(minutes=1))
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    got = intents.status(page["id"], store=remote)
    assert got["status"] == "handed" and "superseded" not in got["answer"]
