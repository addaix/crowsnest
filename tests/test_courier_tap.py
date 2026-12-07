"""A new session's first message held for the owner's tap where one can be tapped (#445).

The per-session rule (#435) only makes a message wait. With ``tap_new`` (``[courier]
new_sessions_tap``) and a source that can be tapped (an owner source, its screen on), the
first message to a session the source has not messaged is held for the page's Approve
instead: at most ``new_per_minute`` such holds are asked a minute, a further message to
that session waits rather than asking again, and an approved session is known afterwards.
Where a tap is impossible, the rule is what #435 built.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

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
from test_courier_limiter import _msg, _state, _tick

from crowsnest import courier, intents

TAPPABLE = {"screen": None}  # the owner screen on: a hold can be tapped on the page


def _rule(n=1, **kw):
    return courier.per_session(new_per_minute=n, tap_new=True, **kw)


def _approve(remote, tap_id, of, kind="approve"):
    held = read(remote, "intents", of)
    put(
        remote,
        "intents",
        tap_id,
        {
            "kind": kind,
            "of": of,
            "session": held["session"],
            "home": held.get("home", ""),
            "text": held["text"],
            "status": "queued",
            "source": "console",
            "at": "2026-02-01T12:00:30Z",
        },
    )


def _is_held_for_a_tap(remote, doc_id):
    doc = read(remote, "intents", doc_id)
    return doc.get("delivery") == "approval" and doc["approval"]["state"] == "pending"


def test_the_first_message_to_a_new_session_is_held_for_a_tap(remote, tmp_path):
    _msg(remote, "n0", "2026-02-01T11:59:00Z", to="fixer")
    _, sent = _tick(remote, tmp_path, limiter=(_rule(),), **TAPPABLE)
    assert sent == [] and _is_held_for_a_tap(remote, "n0")


def test_at_most_n_taps_are_asked_a_minute(remote, tmp_path):
    for i, to in enumerate(("fixer", "tester", "writer")):
        _msg(remote, f"n{i}", f"2026-02-01T11:59:0{i}Z", to=to)
    _, sent = _tick(remote, tmp_path, limiter=(_rule(),), **TAPPABLE)
    assert sent == [] and _is_held_for_a_tap(remote, "n0")
    for later in ("n1", "n2"):
        line = read(remote, "intents", later)["answer"]
        assert line.startswith(intents.QUEUE_MARK) and "1 new session a minute" in line
    # the next minute asks for the next one, and only that one
    _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=61), limiter=(_rule(),), **TAPPABLE
    )
    assert _is_held_for_a_tap(remote, "n1")
    assert read(remote, "intents", "n2")["status"] == "queued"


def test_a_further_message_to_a_session_whose_tap_waits_waits_and_asks_no_second_tap(
    remote, tmp_path
):
    _msg(remote, "a", "2026-02-01T11:59:00Z", to="fixer")
    _msg(remote, "b", "2026-02-01T11:59:01Z", to="fixer")
    _tick(remote, tmp_path, limiter=(_rule(3),), **TAPPABLE)
    assert _is_held_for_a_tap(remote, "a")
    doc = read(remote, "intents", "b")
    assert doc["status"] == "queued" and "tap" in doc["answer"]
    # a minute on, still no second card for the same session
    _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=61), limiter=(_rule(3),), **TAPPABLE
    )
    assert read(remote, "intents", "b")["status"] == "queued"


def test_an_approved_session_is_known_and_its_next_message_goes(remote, tmp_path):
    _msg(remote, "a", "2026-02-01T11:59:00Z", to="fixer")
    _msg(remote, "b", "2026-02-01T11:59:01Z", to="fixer")
    _tick(remote, tmp_path, limiter=(_rule(),), **TAPPABLE)
    _approve(remote, "t1", "a")
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=30), limiter=(_rule(),), **TAPPABLE
    )
    assert sent == ["a", "b"]  # the approved one, then the one that waited for it
    assert "id-fixer" in _state(tmp_path)["known"]["claude-ai"]
    _msg(remote, "c", "2026-02-01T12:00:40Z", to="fixer")
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=50), limiter=(_rule(),), **TAPPABLE
    )
    assert sent == ["c"]


def test_a_declined_first_message_asks_again_for_the_next(remote, tmp_path):
    _msg(remote, "a", "2026-02-01T11:59:00Z", to="fixer")
    _msg(remote, "b", "2026-02-01T11:59:01Z", to="fixer")
    _tick(remote, tmp_path, limiter=(_rule(),), **TAPPABLE)
    _approve(remote, "t1", "a", kind="decline")
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=61), limiter=(_rule(),), **TAPPABLE
    )
    assert sent == [] and read(remote, "intents", "a")["delivery"] == "declined"
    assert _is_held_for_a_tap(remote, "b")
    assert "id-fixer" not in _state(tmp_path).get("known", {}).get("claude-ai", {})


def test_where_no_tap_can_be_made_the_rule_is_what_435_built(remote, tmp_path):
    for i, to in enumerate(("fixer", "tester")):
        _msg(remote, f"n{i}", f"2026-02-01T11:59:0{i}Z", to=to)
    # the owner screen off (the limiter tests' default): no page tap, so no hold
    _, sent = _tick(remote, tmp_path, limiter=(_rule(),))
    assert sent == ["n0"] and read(remote, "intents", "n1")["status"] == "queued"
    assert not _state(tmp_path).get("tapping")


def test_the_hourly_limit_still_decides_before_a_tap_is_asked(remote, tmp_path):
    _msg(remote, "n0", "2026-02-01T11:59:00Z", to="fixer", per_hour=1)
    _msg(remote, "n1", "2026-02-01T11:59:01Z", to="tester", per_hour=1)
    _tick(remote, tmp_path, limiter=(_rule(5),), **TAPPABLE)
    assert _is_held_for_a_tap(remote, "n0")
    # the tap spent the hour's room, so the second waits for the hour, not for a tap
    doc = read(remote, "intents", "n1")
    assert doc["status"] == "queued" and "hourly limit" in doc["answer"]


def test_a_message_the_screen_refuses_asks_no_tap_and_takes_no_new_session(
    remote, tmp_path
):
    _msg(remote, "bad", "2026-02-01T11:59:00Z", to="fixer", text="git push origin +main")
    _tick(remote, tmp_path, limiter=(_rule(),), screen=lambda doc: "refuse")
    assert read(remote, "intents", "bad")["delivery"] == "refused"
    assert not _state(tmp_path).get("introduced", {}).get("claude-ai")
    assert not _state(tmp_path).get("tapping")


def test_tap_new_needs_the_new_sessions_bound():
    with pytest.raises(ValueError, match="new_per_minute"):
        courier.per_session(3, tap_new=True)
    assert courier.per_session(new_per_minute=1).tap_new is False


def test_the_courier_table_turns_taps_on(remote, tmp_path, monkeypatch):
    from crowsnest import tools
    from crowsnest.config import courier_settings

    config = tmp_path / "c.toml"
    seen = {}
    monkeypatch.setattr(courier, "tick", lambda remote, **kw: seen.update(kw) or {})
    config.write_text(f"[courier]\nremote = '{remote}'\nnew_sessions_per_minute = 1\n")
    assert courier_settings(path=config).new_sessions_tap is False
    tools.courier(config=config, events_path=tmp_path / "e.jsonl")
    assert seen["limiter"][0].tap_new is False
    config.write_text(
        f"[courier]\nremote = '{remote}'\nnew_sessions_per_minute = 1\n"
        "new_sessions_tap = true\n"
    )
    tools.courier(config=config, events_path=tmp_path / "e.jsonl")
    assert seen["limiter"][0].tap_new is True
    config.write_text(f"[courier]\nremote = '{remote}'\nnew_sessions_tap = true\n")
    with pytest.raises(ValueError, match="new_sessions"):
        courier_settings(path=config)


# --- From the review of #473 ----------------------------------------------------------------


def _unpinned(remote, doc_id, at, *, to="fixer", kind="tell"):
    put(
        remote,
        "intents",
        doc_id,
        {
            "kind": kind,
            "session": to,
            "text": f"payload-{doc_id}",
            "status": "queued",
            "source": "claude-ai",
            "at": at,
        },
    )


def test_a_message_without_a_rate_pin_meets_the_tap_too(remote, tmp_path):
    _unpinned(remote, "n0", "2026-02-01T11:59:00Z")
    _, sent = _tick(remote, tmp_path, limiter=(_rule(),), **TAPPABLE)
    assert sent == [] and _is_held_for_a_tap(remote, "n0")
    _unpinned(remote, "n1", "2026-02-01T12:00:10Z")  # while that tap waits
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=30), limiter=(_rule(),), **TAPPABLE
    )
    assert sent == [] and read(remote, "intents", "n1")["status"] == "queued"


@pytest.mark.parametrize("pinned", [False, True])
def test_a_held_message_rewritten_in_the_store_is_held_again(remote, tmp_path, pinned):
    _msg(remote, "a", "2026-02-01T11:59:00Z", to="fixer")
    _tick(remote, tmp_path, limiter=(_rule(),), **TAPPABLE)
    held = read(remote, "intents", "a")
    forged = {k: v for k, v in held.items() if k != "approval"}
    if not pinned:
        forged.pop("rate", None)
    forged.update(status="handed", delivery="pending", held_since="2026-01-01T00:00:00Z")
    put(remote, "intents", "a", forged)
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=30), limiter=(_rule(),), **TAPPABLE
    )
    assert sent == [] and _is_held_for_a_tap(remote, "a")
    assert "a" in _state(tmp_path)["tapping"]


def test_the_approved_first_message_counts_for_its_session(remote, tmp_path):
    rule = courier.per_session(1, minutes=10, new_per_minute=1, tap_new=True)
    _msg(remote, "a", "2026-02-01T11:59:00Z", to="fixer")
    _tick(remote, tmp_path, limiter=(rule,), **TAPPABLE)
    _approve(remote, "t1", "a")
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=30), limiter=(rule,), **TAPPABLE
    )
    assert sent == ["a"]
    _msg(remote, "b", "2026-02-01T12:00:40Z", to="fixer")
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=50), limiter=(rule,), **TAPPABLE
    )
    assert sent == []  # one to a session in 10 minutes: a reached it


def test_a_message_to_no_live_session_costs_no_card(remote, tmp_path):
    _msg(remote, "g", "2026-02-01T11:59:00Z", to="fixr")
    _tick(remote, tmp_path, limiter=(_rule(),), **TAPPABLE)
    assert read(remote, "intents", "g").get("delivery") != "approval"
    assert not _state(tmp_path).get("tapping")


def test_a_start_is_never_held_for_a_tap(remote, tmp_path):
    _unpinned(remote, "s", "2026-02-01T11:59:00Z", to="fixer", kind="start")
    doc = read(remote, "intents", "s")
    put(remote, "intents", "s", {**doc, "rate": {"per_hour": 10}})
    _tick(remote, tmp_path, limiter=(_rule(),), **TAPPABLE)
    assert read(remote, "intents", "s").get("delivery") != "approval"
