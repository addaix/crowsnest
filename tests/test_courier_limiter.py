"""The limits a waiting message passes, behind one seam (#435).

``courier.tick(limiter=...)`` takes rules that each decide, for one source's queue, which
messages wait and with what line. The hourly limit and the burst are the last rule and
always apply, so no rule can widen them. :func:`courier.per_session` is the first rule
built on the seam: at most K messages to one session in W minutes, and at most N new
sessions a minute, so a fan-out is spread out. Also from #288's review: a release whose
message is then refused or fails gives its room back, a message held for a busy session
spends no burst room until it goes, and a tick reads the intents folder once.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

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
    "screen": courier.no_screen,  # as this courier runs with owner_screen = false
}
SESSIONS = ("fixer", "tester", "writer", "reader")


def _msg(remote, doc_id, at, *, to="fixer", per_hour=10, text=None):
    put(
        remote,
        "intents",
        doc_id,
        {
            "kind": "tell",
            "session": to,
            "text": text or f"payload-{doc_id}",
            "status": "queued",
            "source": "claude-ai",
            "at": at,
            "rate": {"per_hour": per_hour},
        },
    )


def _tick(remote, tmp_path, at=NOW, *, status="idle", find=None, deliver=None, **options):
    board_find, delivered, board_deliver = _board(
        {name: _session(name, status=status) for name in SESSIONS}
    )
    moved = courier.tick(
        str(remote),
        mirror=tmp_path / "mirror",
        copy=courier.dir_copy,
        recap=fake_recap,
        live=fake_live,
        events_path=tmp_path / "events.jsonl",
        now=at,
        find=find or board_find,
        deliver=deliver or board_deliver,
        announce=lambda *a, **k: True,
        **{**OWNER, **options},
    )
    return moved, _texts(delivered)


def _texts(delivered):
    return [m.group(1) for _, t in delivered if (m := re.search(r"payload-([\w-]+)", t))]


def _state(tmp_path):
    import json

    return json.loads((tmp_path / "mirror" / courier.STATE_FILE).read_text())


# --- The seam -----------------------------------------------------------------------------


def test_a_rule_holds_back_what_it_names_and_the_rest_go(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"m{i}", f"2026-02-01T11:59:0{i}Z")

    def not_m1(source, queue, ledger):
        assert source == "claude-ai" and [w.intent for w in queue] == ["m0", "m1", "m2"]
        return {"m1": f"{intents.QUEUE_MARK}: m1 waits"}

    moved, sent = _tick(remote, tmp_path, limiter=(not_m1,))
    assert sent == ["m0", "m2"] and moved["waiting"] == 1
    held = read(remote, "intents", "m1")
    assert (
        held["status"] == "queued" and held["answer"] == f"{intents.QUEUE_MARK}: m1 waits"
    )


def test_a_rule_can_never_widen_the_hourly_limit(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"m{i}", f"2026-02-01T11:59:0{i}Z", per_hour=1)
    _, sent = _tick(remote, tmp_path, limiter=(lambda source, queue, ledger: {},))
    assert sent == ["m0"]
    assert "1 an hour" in read(remote, "intents", "m1")["answer"]


def test_the_hourly_limit_counts_only_what_a_rule_let_through(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"m{i}", f"2026-02-01T11:59:0{i}Z", per_hour=1)
    rule = lambda source, queue, ledger: {"m0": "m0 waits"}
    _, sent = _tick(remote, tmp_path, limiter=(rule,))
    # m0 is held back, so m1 takes the hour's one place, and m2 is next in line after it
    assert sent == ["m1"]
    assert "next in line" in read(remote, "intents", "m2")["answer"]
    # a rule's line always carries the mark the canary and `intent queued` look for
    assert read(remote, "intents", "m0")["answer"] == f"{intents.QUEUE_MARK}: m0 waits"


def test_a_rule_that_fails_holds_its_source_back_and_the_tick_goes_on(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:59:00Z")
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
            "at": "2026-02-01T11:59:00Z",
        },
    )

    def broken(source, queue, ledger):
        raise RuntimeError("boom")

    moved, sent = _tick(remote, tmp_path, limiter=(broken,))
    assert sent == ["page"] and moved["waiting"] == 1
    assert intents.QUEUE_MARK in read(remote, "intents", "m0")["answer"]


def test_without_a_rule_the_state_keeps_no_targets(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:59:00Z")
    _tick(remote, tmp_path)
    assert not {"targets", "known", "introduced"} & set(_state(tmp_path))


def test_a_limiter_that_is_not_a_collection_of_rules_is_refused(remote, tmp_path):
    with pytest.raises(TypeError, match="limiter"):
        _tick(remote, tmp_path, limiter=lambda source, queue, ledger: {})


# --- The per-session rule -----------------------------------------------------------------


def test_at_most_k_messages_to_one_session_in_w_minutes(remote, tmp_path):
    for i in range(4):
        _msg(remote, f"f{i}", f"2026-02-01T11:59:0{i}Z", to="fixer")
    _msg(remote, "t0", "2026-02-01T11:59:09Z", to="tester")
    rule = courier.per_session(2, minutes=10)
    moved, sent = _tick(remote, tmp_path, limiter=(rule,))
    # the third to fixer waits, and does not hold up the one to tester behind it
    assert sent == ["f0", "f1", "t0"] and moved["waiting"] == 2
    line = read(remote, "intents", "f2")["answer"]
    assert line.startswith(intents.QUEUE_MARK)
    assert "2 to one session in 10 minutes" in line
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=5), limiter=(rule,))
    assert sent == []
    # f0 and f1 have gone now: the line says when their ten minutes are up
    assert "room from about 12:10 UTC" in read(remote, "intents", "f2")["answer"]
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=10), limiter=(rule,))
    assert sent == ["f2", "f3"]


def test_a_home_the_courier_does_not_use_to_find_a_session_does_not_split_it(
    remote, tmp_path
):
    # reading one home, the courier finds "fixer" whatever home a message names
    _msg(remote, "f0", "2026-02-01T11:59:00Z", to="fixer")
    put(
        remote,
        "intents",
        "f1",
        {
            **read(remote, "intents", "f0"),
            "text": "payload-f1",
            "home": "elsewhere",
            "at": "2026-02-01T11:59:01Z",
        },
    )
    _, sent = _tick(remote, tmp_path, limiter=(courier.per_session(1, minutes=10),))
    assert sent == ["f0"]


def test_one_waiting_behind_another_to_the_same_session_is_told_so(remote, tmp_path):
    for i in range(2):
        _msg(remote, f"f{i}", f"2026-02-01T11:59:0{i}Z", per_hour=1)
    rule = courier.per_session(1, minutes=10)
    _, sent = _tick(remote, tmp_path, limiter=(rule,))
    assert sent == ["f0"]
    # the rule held f1 behind f0 before f0 had gone: no time it could stand behind
    assert read(remote, "intents", "f1")["answer"].endswith(
        "next after the one ahead of it to that session"
    )


def test_the_rule_names_no_time_for_one_behind_another_not_yet_gone():
    ledger = courier.Ledger(
        now=NOW,
        per_hour=lambda s: 10,
        per_minute=lambda s: 0,
        released={},
        bursts={},
        targets={},
        known={},
        introduced={},
    )
    queue = [courier.Waiting(f"f{i}", {"session": "fixer"}, "fixer") for i in range(2)]
    said = courier.per_session(1, minutes=10)("claude-ai", queue, ledger)
    assert list(said) == ["f1"]
    assert said["f1"].endswith("next after the one ahead of it to that session")


def test_a_fan_out_to_new_sessions_goes_one_new_session_a_minute(remote, tmp_path):
    for i, to in enumerate(("fixer", "tester", "writer")):
        _msg(remote, f"n{i}", f"2026-02-01T11:59:0{i}Z", to=to)
    rule = courier.per_session(new_per_minute=1)
    _, sent = _tick(remote, tmp_path, limiter=(rule,))
    assert sent == ["n0"]
    line = read(remote, "intents", "n1")["answer"]
    assert line.startswith(intents.QUEUE_MARK) and "1 new session a minute" in line
    # a session it has messaged is not new: it goes at once
    _msg(remote, "k0", "2026-02-01T12:00:10Z", to="fixer")
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(seconds=20), limiter=(rule,))
    assert sent == ["k0"]
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(seconds=61), limiter=(rule,))
    assert sent == ["n1"]
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(seconds=122), limiter=(rule,))
    assert sent == ["n2"]


def test_the_per_session_rule_never_holds_the_pages_own_messages(remote, tmp_path):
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
    _, sent = _tick(remote, tmp_path, limiter=(courier.per_session(1, minutes=10),))
    assert sorted(sent) == ["p0", "p1", "p2"]


def test_a_per_session_rule_that_limits_nothing_is_refused():
    for bad in (
        {},
        {"messages": -1},
        {"messages": 2, "minutes": 0},
        {"new_per_minute": 1.5},
    ):
        with pytest.raises(ValueError, match="per_session"):
            courier.per_session(**bad)


def test_a_new_session_counts_as_one_a_minute_from_a_tick_a_little_under_a_minute_on(
    remote, tmp_path
):
    for i, to in enumerate(("fixer", "tester")):
        _msg(remote, f"n{i}", f"2026-02-01T11:59:0{i}Z", to=to)
    rule = courier.per_session(new_per_minute=1)
    _, sent = _tick(remote, tmp_path, limiter=(rule,))
    assert sent == ["n0"]
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(seconds=57), limiter=(rule,))
    assert sent == ["n1"]


def test_a_rule_cannot_loosen_a_limit_by_changing_what_it_reads(remote, tmp_path):
    for i in range(2):
        _msg(remote, f"m{i}", f"2026-02-01T11:59:0{i}Z", per_hour=1)
    _tick(remote, tmp_path)

    def forgets(source, queue, ledger):
        ledger.released[source].clear()  # read-only: this fails, so the queue waits
        return {}

    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=1), limiter=(forgets,))
    assert sent == []
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=2))
    assert sent == []  # the hour is still spent


def test_an_answer_that_is_not_a_line_waits(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:59:00Z")
    _, sent = _tick(remote, tmp_path, limiter=(lambda source, queue, ledger: {"m0": 1},))
    assert sent == []
    assert intents.QUEUE_MARK in read(remote, "intents", "m0")["answer"]


def test_a_refused_release_leaves_its_session_known_when_another_went_to_it(
    remote, tmp_path
):
    screen = lambda doc: "refuse" if "refuse" in doc.get("text", "") else "deliver"
    rule = courier.per_session(new_per_minute=1)
    _msg(remote, "a", "2026-02-01T11:59:00Z", to="tester", text="refuse me")
    _msg(remote, "b", "2026-02-01T11:59:01Z", to="tester")
    _, sent = _tick(remote, tmp_path, limiter=(rule,), screen=screen)
    assert sent == ["b"]
    # tester was introduced this minute (b reached it), so writer, new too, waits
    _msg(remote, "c", "2026-02-01T12:00:10Z", to="writer")
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=20), limiter=(rule,), screen=screen
    )
    assert sent == []
    assert "id-tester" in _state(tmp_path)["known"]["claude-ai"]


# --- From #288's review: what a release counts --------------------------------------------


def test_a_message_the_screen_refuses_gives_its_hour_back(remote, tmp_path):
    _msg(remote, "bad", "2026-02-01T11:59:00Z", per_hour=1, text="refuse me")
    _msg(remote, "good", "2026-02-01T11:59:01Z", per_hour=1)
    screen = lambda doc: "refuse" if "refuse" in doc.get("text", "") else "deliver"
    _, sent = _tick(remote, tmp_path, screen=screen)
    assert sent == [] and read(remote, "intents", "bad")["status"] == "failed"
    # the refused one sent nothing, so the next goes a minute later, not an hour
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=1), screen=screen)
    assert sent == ["good"]


def test_a_release_whose_routing_fails_gives_its_room_back(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:59:00Z", per_hour=1)
    _msg(remote, "m1", "2026-02-01T11:59:01Z", per_hour=1)

    def broken(session, text):
        raise RuntimeError("the transport broke")

    _tick(remote, tmp_path, deliver=broken)
    assert read(remote, "intents", "m0")["status"] == "failed"
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert sent == ["m1"]


def test_a_message_held_for_its_session_keeps_its_hour(remote, tmp_path):
    _msg(remote, "m0", "2026-02-01T11:59:00Z", per_hour=1)
    _msg(remote, "m1", "2026-02-01T11:59:01Z", per_hour=1)
    _tick(remote, tmp_path, status="waiting")
    assert read(remote, "intents", "m0")["delivery"] == courier.PENDING
    # it will go when its session is free, so the hour stays spent for m1
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert sent == ["m0"]
    assert intents.QUEUE_MARK in read(remote, "intents", "m1")["answer"]


def test_a_message_held_for_a_busy_session_spends_no_burst_room_until_it_goes(
    remote, tmp_path
):
    _msg(remote, "m0", "2026-02-01T11:59:00Z")
    _tick(remote, tmp_path, status="waiting", burst=2)
    _msg(remote, "m1", "2026-02-01T12:00:10Z")
    # twenty seconds on, the session is free: both go, two in the minute the burst allows
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(seconds=20), burst=2)
    assert sorted(sent) == ["m0", "m1"]


def test_a_message_held_for_the_watcher_spends_burst_room_when_it_is_handed(
    remote, tmp_path
):
    def tick(at, watcher_status):
        find, delivered, deliver = _board({"cn": _session("cn", status=watcher_status)})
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
            watcher=("cn",),
            burst=2,
            **OWNER,
        )
        return delivered

    _msg(remote, "m0", "2026-02-01T11:59:00Z", to="ghost")  # no such session
    tick(NOW, "waiting")  # the watcher cannot take it: held for it
    assert read(remote, "intents", "m0")["delivery"] == courier.PENDING
    assert not _state(tmp_path).get("bursts", {}).get("claude-ai")
    assert tick(NOW + timedelta(seconds=20), "idle")  # handed to the watcher
    assert len(_state(tmp_path)["bursts"]["claude-ai"]) == 1


# --- From #288's review: one read of the intents folder a tick ----------------------------


def test_a_tick_reads_the_intents_folder_once(remote, tmp_path, monkeypatch):
    for i in range(3):
        _msg(remote, f"m{i}", f"2026-02-01T11:59:0{i}Z", per_hour=3)
    intents.limit("claude-ai", 2, store=remote, now=NOW)  # a lowering: applies at once
    reads = []
    real = courier._docs

    def counting(mirror, collection):
        reads.append(collection)
        return real(mirror, collection)

    monkeypatch.setattr(courier, "_docs", counting)
    _, sent = _tick(remote, tmp_path)
    assert reads.count("intents") == 1
    assert sent == ["m0", "m1"]  # the limit change applied in the same tick


# --- The config file ----------------------------------------------------------------------


def test_the_courier_table_turns_the_per_session_rule_on_and_tools_pass_it(
    remote, tmp_path, monkeypatch
):
    from crowsnest import tools
    from crowsnest.config import courier_settings

    config = tmp_path / "c.toml"
    config.write_text(f"[courier]\nremote = '{remote}'\n")
    seen = {}
    monkeypatch.setattr(courier, "tick", lambda remote, **kw: seen.update(kw) or {})
    tools.courier(config=config, events_path=tmp_path / "e.jsonl")
    assert seen["limiter"] == ()  # off by default: no rule, a tick as before
    # a window set while the count is off stops nothing
    config.write_text(f"[courier]\nremote = '{remote}'\nper_session_minutes = 90\n")
    assert courier_settings(path=config).per_session == 0
    for bad in (
        "per_session = -1",
        "per_session_minutes = 0",
        "new_sessions_per_minute = 1.5",
    ):
        config.write_text(f"[courier]\nremote = '{remote}'\n{bad}\n")
        with pytest.raises(ValueError, match="per_session|new_sessions"):
            courier_settings(path=config)
    config.write_text(
        f"[courier]\nremote = '{remote}'\nper_session = 3\nnew_sessions_per_minute = 1\n"
    )
    settings = courier_settings(path=config)
    assert (settings.per_session, settings.per_session_minutes) == (3, 10)
    tools.courier(config=config, events_path=tmp_path / "e.jsonl")
    (rule,) = seen["limiter"]
    assert rule.messages == 3 and rule.new_per_minute == 1


def test_a_rules_line_naming_the_mark_later_is_listed_by_intent_queued(remote, tmp_path):
    """``intent queued`` lists a line that starts with the mark, so one that only names it
    later gets the mark in front (#454)."""
    _msg(remote, "m0", "2026-02-01T11:59:00Z")

    def policy(source, queue, ledger):
        return {"m0": f"policy hold, {intents.QUEUE_MARK} later"}

    _tick(remote, tmp_path, limiter=(policy,))
    assert [r["id"] for r in intents.queued(store=remote)] == ["m0"]


# --- #454 item 3: one session under several names counts once -----------------------------


def _aliased(names):
    """A ``find`` where every name in ``names`` (a ``{name: session}`` map) is the board's."""
    _, delivered, deliver = _board(names)

    def find(name):
        if name not in names:
            raise KeyError(f"no live session matches {name!r}")
        return names[name]

    return find, delivered, deliver


def test_per_session_counts_one_session_once_whatever_the_name_it_is_addressed_by(
    remote, tmp_path
):
    fixer = _session("fixer")
    find, delivered, deliver = _aliased({"fixer": fixer, "fixer@h": fixer})
    _msg(remote, "f0", "2026-02-01T11:59:00Z", to="fixer")
    _msg(remote, "f1", "2026-02-01T11:59:01Z", to="fixer")
    put(
        remote,
        "intents",
        "f1",
        {**read(remote, "intents", "f1"), "home": "h"},
    )
    _tick(
        remote,
        tmp_path,
        find=find,
        deliver=deliver,
        all_homes=True,
        limiter=(courier.per_session(1, minutes=10),),
    )
    assert _texts(delivered) == ["f0"]


def test_per_session_counts_the_lookout_under_each_of_its_names_once(remote, tmp_path):
    real = _session("watcher-real")
    find, delivered, deliver = _aliased({"watcher-real": real})
    names = ("lookout", "the lookout", "bosun", "watcher-real")
    for i, name in enumerate(names):
        _msg(remote, f"l{i}", f"2026-02-01T11:59:0{i}Z", to=name)
    _tick(
        remote,
        tmp_path,
        find=find,
        deliver=deliver,
        watcher=("watcher-real",),
        limiter=(courier.per_session(1, minutes=10),),
    )
    assert _texts(delivered) == ["l0"]


# --- #454 item 5: the off path, pinned -----------------------------------------------------


GOLDEN: dict = {}


def _answers(remote):
    return {i: read(remote, "intents", i).get("answer") for i in ("m0", "m1", "m2")}


def _assert_golden():
    """#476: with no rule and no burst every status line, summary and state key is pinned,
    not just which messages went out (a mutated answer must fail)."""
    for name, (moved, answers, state) in GOLDEN.items():
        assert set(state) <= {
            "exported",
            "ticked",
            "screened",
            "posted",
            "released",
            "notified",
            "approved",
            "bursts",
            "hopped",
        }, name
        assert "targets" not in state and "known" not in state, name  # no rule: none kept
    assert GOLDEN["first"][1]["m0"].startswith("refused by the courier's screen")
    assert GOLDEN["second"][1]["m1"].startswith("delivered to fixer at 12:00 UTC")
    assert GOLDEN["third"][1]["m2"].startswith("delivered to fixer at 13:01 UTC")
    for name, (moved, _, _) in GOLDEN.items():
        assert moved["delivered"] == {"first": 0, "second": 1, "third": 1}[name], moved
    GOLDEN.clear()


def test_off_the_hourly_limit_alone_decides_and_a_refused_release_gives_its_slot_back(
    remote, tmp_path
):
    # No rule, no burst: only the hourly limit (1 an hour). A release the screen refuses
    # gives its slot back (#288's review), so the next message goes in the same hour: this
    # is the one difference from before the settlement, and what the notes now say.
    _msg(remote, "m0", "2026-02-01T11:59:00Z", per_hour=1)
    _msg(remote, "m1", "2026-02-01T11:59:01Z", per_hour=1)
    _msg(remote, "m2", "2026-02-01T11:59:02Z", per_hour=1)

    def refuse_m0(doc):
        return "refuse" if "payload-m0" in str(doc.get("text")) else "deliver"

    moved, sent = _tick(remote, tmp_path, screen=refuse_m0)
    assert sent == []  # m0 was released and refused; its slot came back at the end
    assert read(remote, "intents", "m0")["delivery"] == "refused"
    GOLDEN.update(first=(moved, _answers(remote), _state(tmp_path)))
    # before the settlement m1 would have waited for the hour; now it goes next tick
    moved, again = _tick(
        remote, tmp_path, at=NOW + timedelta(seconds=30), screen=refuse_m0
    )
    assert again == ["m1"]
    GOLDEN.update(second=(moved, _answers(remote), _state(tmp_path)))
    assert intents.QUEUE_MARK in read(remote, "intents", "m2")["answer"]
    moved, later = _tick(remote, tmp_path, at=NOW + timedelta(minutes=61))
    assert later == ["m2"]
    GOLDEN.update(third=(moved, _answers(remote), _state(tmp_path)))
    _assert_golden()


# --- #453: the per-session rule bounds deliveries, not releases ----------------------------


def test_a_session_busy_across_windows_gets_one_message_a_window_when_free(
    remote, tmp_path
):
    rule = courier.per_session(1, minutes=10)
    for i in range(6):  # one message every ten minutes while fixer stays busy
        at = NOW + timedelta(minutes=10 * i)
        _msg(remote, f"m{i}", f"{at:%Y-%m-%dT%H:%M:%S}Z")
        _, sent = _tick(remote, tmp_path, at=at, status="waiting", limiter=(rule,))
        assert sent == []
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=51), limiter=(rule,))
    assert sent == ["m0"]  # K in the window, never the whole backlog
    held = read(remote, "intents", "m1")
    assert held["delivery"] == courier.PENDING and "per-session limit" in held["answer"]
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=55), limiter=(rule,))
    assert sent == []
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=61), limiter=(rule,))
    assert sent == ["m1"]


def test_a_backlog_freed_with_a_burst_still_meets_the_per_session_limit(remote, tmp_path):
    rule = courier.per_session(1, minutes=10)
    for i in range(4):
        at = NOW + timedelta(minutes=10 * i)
        _msg(remote, f"m{i}", f"{at:%Y-%m-%dT%H:%M:%S}Z")
        _tick(remote, tmp_path, at=at, status="waiting", limiter=(rule,), burst=3)
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(minutes=31), limiter=(rule,), burst=3
    )
    assert sent == ["m0"]


def test_a_new_message_never_goes_beside_a_held_one_freed_in_the_same_tick(
    remote, tmp_path
):
    rule = courier.per_session(1, minutes=10)
    _msg(remote, "m0", "2026-02-01T11:59:00Z")
    _tick(remote, tmp_path, status="waiting", limiter=(rule,))
    _msg(remote, "m1", "2026-02-01T12:00:30Z")
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=1), limiter=(rule,))
    assert sent == ["m0"]  # the older one, and only it
    assert read(remote, "intents", "m1")["answer"].startswith(intents.QUEUE_MARK)


def test_a_fan_out_to_busy_new_sessions_reaches_one_new_session_a_minute_when_free(
    remote, tmp_path
):
    rule = courier.per_session(new_per_minute=1)
    for i, to in enumerate(("fixer", "tester", "writer")):
        _msg(remote, f"n{i}", f"2026-02-01T11:59:0{i}Z", to=to)
    for minute in range(3):  # each released in its minute, each held: all are busy
        at = NOW + timedelta(minutes=minute)
        _, sent = _tick(remote, tmp_path, at=at, status="waiting", limiter=(rule,))
        assert sent == []
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=5), limiter=(rule,))
    assert sent == ["n0"]
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=6), limiter=(rule,))
    assert sent == ["n1"]


def test_without_a_rule_a_freed_backlog_goes_as_before(remote, tmp_path):
    for i in range(3):
        _msg(remote, f"m{i}", f"2026-02-01T11:59:0{i}Z")
    _tick(remote, tmp_path, status="waiting")
    _, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert sent == ["m0", "m1", "m2"]


def test_a_held_message_a_rule_keeps_back_says_so_without_the_queues_mark(
    remote, tmp_path
):
    # It has left the queue: `intent queued` and `withdraw` read only queued messages.
    rule = courier.per_session(1, minutes=10)
    _msg(remote, "m0", "2026-02-01T11:59:00Z")
    _msg(remote, "m1", "2026-02-01T11:59:01Z")
    for minute in range(2):  # each released in turn and held: fixer is busy
        at = NOW + timedelta(minutes=minute)
        _tick(remote, tmp_path, at=at, status="waiting", limiter=(rule,))
    assert read(remote, "intents", "m1")["delivery"] == courier.PENDING
    moved, sent = _tick(remote, tmp_path, at=NOW + timedelta(minutes=2), limiter=(rule,))
    assert sent == ["m0"] and moved["waiting"] == 1
    line = read(remote, "intents", "m1")["answer"]
    assert line.startswith("held for fixer by the per-session limit (1 to one session")


def test_an_owner_message_a_rule_keeps_back_past_its_hold_is_a_dead_letter(
    remote, tmp_path
):
    # Time a rule held it counts against the hold: never delivered stale, never stranded.
    rule = courier.per_session(1, minutes=60)
    hold = timedelta(minutes=30)
    _msg(remote, "m0", "2026-02-01T11:59:00Z")
    _msg(remote, "m1", "2026-02-01T11:59:01Z")
    for minute in range(2):
        at = NOW + timedelta(minutes=minute)
        _tick(remote, tmp_path, at=at, status="waiting", limiter=(rule,), hold=hold)
    assert read(remote, "intents", "m1")["delivery"] == courier.PENDING
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(minutes=5), limiter=(rule,), hold=hold
    )
    assert sent == ["m0"]
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(minutes=31), limiter=(rule,), hold=hold
    )
    assert sent == []
    doc = read(remote, "intents", "m1")
    # the owner's message is a dead letter, pushed, never demoted to the watcher (#561)
    assert doc["delivery"] == courier.UNDELIVERED and "past its hold" in doc["answer"]


def test_a_rule_that_fails_strands_no_held_message(remote, tmp_path):
    def broken(source, queue, ledger):
        raise RuntimeError("no ledger")

    hold = timedelta(minutes=30)
    _msg(remote, "m0", "2026-02-01T11:59:00Z")
    _tick(remote, tmp_path, status="waiting", hold=hold)  # held for its busy session
    _, sent = _tick(
        remote, tmp_path, at=NOW + timedelta(minutes=5), limiter=(broken,), hold=hold
    )
    assert sent == []  # fails closed
    assert "could not be checked" in read(remote, "intents", "m0")["answer"]
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=31), limiter=(broken,), hold=hold)
    # stranded nowhere: a broken rule is crowsnest's fault, so the watching session
    # rescues the owner's message instead of a dead letter (#561)
    assert read(remote, "intents", "m0")["delivery"] == courier.WATCHER


def test_a_held_session_named_by_name_and_by_id_is_one_session_when_it_frees(
    remote, tmp_path
):
    # #454's resolved target is the key on the again-path too (#453).
    from test_courier import _session

    def board(status):
        fixer = _session("fixer", status=status)
        found = {"fixer": fixer, fixer.session_id: fixer}
        delivered = []

        def find(name):
            if name not in found:
                raise KeyError(f"no live session matches {name!r}")
            return found[name]

        return find, delivered, lambda session, text: delivered.append((0, text))

    rule = courier.per_session(1, minutes=10)
    _msg(remote, "m0", "2026-02-01T11:59:00Z", to="fixer")
    _msg(remote, "m1", "2026-02-01T11:59:01Z", to="id-fixer")
    for minute in range(2):
        find, _, deliver = board("waiting")
        at = NOW + timedelta(minutes=minute)
        _tick(remote, tmp_path, at=at, find=find, deliver=deliver, limiter=(rule,))
    find, delivered, deliver = board("idle")
    _tick(
        remote,
        tmp_path,
        at=NOW + timedelta(minutes=2),
        find=find,
        deliver=deliver,
        limiter=(rule,),
    )
    assert _texts(delivered) == ["m0"]


def test_a_retried_far_hop_counts_for_the_per_session_rule(remote, tmp_path, monkeypatch):
    """A far hop that failed is retried without asking the rule again, but its delivery
    is counted (#476): the next message to that session waits its window."""
    import dataclasses

    from test_courier import _session

    from crowsnest import switchboard

    monkeypatch.setattr(switchboard, "via_hosts", lambda hosts, local, command: local)
    _msg(remote, "m0", "2026-02-01T11:59:00Z")
    _msg(remote, "m1", "2026-02-01T11:59:01Z")
    fails, sent = {"m0"}, []

    def find(name):
        return dataclasses.replace(_session(name.split("@")[0]), home="far")

    def deliver(session, text):
        doc_id = re.search(r"payload-([\w-]+)", text).group(1)
        if doc_id in fails:
            fails.discard(doc_id)
            raise switchboard.Refused("hop failed")
        sent.append(doc_id)

    rule = courier.per_session(1, minutes=10)
    for minute in range(3):
        _tick(remote, tmp_path, NOW + timedelta(minutes=minute), find=find,
              deliver=deliver, limiter=(rule,), deliver_hosts={"far": "box"})  # fmt: skip
    assert sent == ["m0"]
    assert read(remote, "intents", "m1")["status"] == "queued"
