"""Small gaps of one inbox across machines and of the day digest (#777)."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from test_inboxes import (
    AS_OF,
    FAR,
    ITEM,
    NOW,
    TOKEN,
    answers_of,
    drawn,
    question,
    row,
    snap,
)

from crowsnest import day, inboxes

SERVER = "[relations]\nmachine = 'server'\n"
LATE = NOW - timedelta(days=3)


def test_a_no_with_more_in_its_brackets_ships_nothing():
    for says in ("no (further checks pending), o/r#6", "no (more tests to run), o/r#6"):
        assert day._landed(f"closed: {says}", ["closed"]) == []
    kept = "closed: No (more) hangs, o/r#10"
    assert day._landed(kept, ["closed"]) == [kept]


# whose ask stands ----------------------------------------------------------------------


def _said(monkeypatch, tmp_path, files, *, rows=(), questions=(), cfg=SERVER):
    data = drawn(monkeypatch, tmp_path, list(rows), files, questions=list(questions), cfg=cfg)  # fmt: skip
    return json.dumps(data)


def test_a_late_laptop_still_asks_for_a_session_that_moved_to_it(monkeypatch, tmp_path):
    """The machine it left counts its old answers for good, and is always on."""
    was = question(1, "2026-01-01T01:00:00Z", session_id="s1", unread=False)
    left = snap("tower", rows=[row("s9", group="working")], questions=[was])
    laptop = snap("laptop", rows=[row("s1", "Ship it?")], questions=[was], made=LATE)
    assert "Ship it?" in _said(monkeypatch, tmp_path, [left, laptop])


def test_a_renamed_machine_silences_its_old_ask_without_any_answer(monkeypatch, tmp_path):
    old = snap("a-old", rows=[row("s1", "Old ask?")], questions=[], made=LATE)
    new = snap("laptop", rows=[row("s1", group="working")], questions=[])
    assert "Old ask?" in _said(monkeypatch, tmp_path, [old])
    assert "Old ask?" not in _said(monkeypatch, tmp_path, [old, new])
    exited = snap("laptop", rows=[row("s1", group="working", status="exited")], questions=[])  # fmt: skip
    assert "Old ask?" in _said(monkeypatch, tmp_path, [old, exited])


def _idle(machine, **more):
    return snap(machine, rows=[row("s1", group="working")], questions=[], **more)


def _asks(machine, **more):
    return snap(machine, rows=[row("s1", "Ship it?")], questions=[], **more)


def test_a_file_that_says_quiet_silences_only_what_was_asked_before_it(
    monkeypatch, tmp_path
):
    # neither is late: the session may have moved to the one that asks
    for made in (NOW - timedelta(minutes=9), NOW - timedelta(minutes=1)):
        files = [_idle("tower", made=NOW - timedelta(minutes=5)), _asks("laptop", made=made)]  # fmt: skip
        assert "Ship it?" in _said(monkeypatch, tmp_path, files)
    # an hourly machine is not late yet when a laptop that asked after it is
    tower = _idle("tower", made=NOW - timedelta(minutes=150), every=3600)
    laptop = _asks("laptop", made=NOW - timedelta(minutes=60))
    assert "Ship it?" in _said(monkeypatch, tmp_path, [tower, laptop])
    # a clock that is ahead comes last, after a late file's
    ahead = _asks("laptop", made=NOW + timedelta(days=1))
    assert "Ship it?" in _said(monkeypatch, tmp_path, [_idle("tower", made=LATE), ahead])


def test_the_last_file_that_says_quiet_counts(monkeypatch, tmp_path):
    asks = _asks("laptop", made=LATE)
    before = _idle("old", made=LATE - timedelta(days=1))
    since = _idle("new", made=LATE + timedelta(days=1))
    for files in ([asks, before, since], [since, before, asks]):
        assert "Ship it?" not in _said(monkeypatch, tmp_path, files)
    assert "Ship it?" in _said(monkeypatch, tmp_path, [asks, before])


def test_a_file_of_an_older_crowsnest_silences_what_was_asked_after_it_too(
    monkeypatch, tmp_path
):
    """It says of nobody when they were quiet: read as before the field."""
    asked = question(1, "2026-01-01T01:00:00Z", session_id="s1")
    tower = {**snap("tower", questions=[asked], made=NOW - timedelta(minutes=150), every=3600), "quiet": None}  # fmt: skip
    laptop = _asks("laptop", made=NOW - timedelta(minutes=60))
    assert "Ship it?" not in _said(monkeypatch, tmp_path, [tower, laptop])


def test_a_file_of_an_older_crowsnest_silences_as_it_did(monkeypatch, tmp_path):
    asked = question(1, "2026-01-01T01:00:00Z", session_id="s1")
    old = snap("a-old", rows=[row("s1", "Old ask?")], questions=[asked], made=LATE)
    new = {**snap("laptop", questions=[asked]), "quiet": None}
    assert "Old ask?" not in _said(monkeypatch, tmp_path, [old, new])


@pytest.mark.parametrize("quiet", ["x", {"a": 1}, [1, None, "s1", "session:s1", TOKEN]])
def test_what_a_file_says_is_quiet_is_checked(quiet):
    made = {"v": inboxes.VERSION, "made_at": AS_OF, "quiet": quiet}
    found = inboxes.checked(made, machine="laptop")["quiet"]
    assert found == (["session:s1"] if isinstance(quiet, list) else None)


def test_a_session_known_here_by_a_synced_copy_asks_from_where_it_runs(
    monkeypatch, tmp_path
):
    """It moved from here to a machine whose home is synced here too: its old questions are
    of this machine, its row is the copy's."""
    was = question(1, "2026-01-01T01:00:00Z", session_id="s1", unread=False)
    copy = {**row("s1", group="working"), "home": "mac"}
    asks = snap("tower", rows=[row("s1", "Ship it?")], questions=[])
    data = drawn(monkeypatch, tmp_path, [copy], [asks], questions=[was], cfg=FAR)
    assert "Ship it?" in json.dumps(data)
    nodes = {n["id"]: n["data"] for n in data["data"]["nodes"]}
    assert nodes["session:s1"]["machine"] == "tower"
    # its old answer, unread, is still in this machine's record
    unread = {**was, "probably_unread": True}
    data = drawn(monkeypatch, tmp_path, [copy], [asks], questions=[unread], cfg=FAR)
    (answer,) = data["config"]["answers"]["rows"]
    assert answer["machine"] == "server"
    mine = {**row("s1", group="working"), "home": ""}
    assert "Ship it?" not in _said(monkeypatch, tmp_path, [asks], rows=[copy, mine], questions=[was], cfg=FAR)  # fmt: skip


def test_a_quiet_name_too_long_to_be_one_is_not_read(monkeypatch):
    monkeypatch.setattr(inboxes, "_field", lambda text, limit: text)
    long = "session:" + "x" * inboxes._NODE_LIMIT
    assert inboxes._quiet([long, "session:s1"]) == ["session:s1"]


# counts and words ----------------------------------------------------------------------


def test_a_label_that_hides_nothing_takes_nothing_off_the_count(monkeypatch, tmp_path):
    labels = {ITEM[1]: {"ids": ["archive"], "rev": "r1", "at": "2099-01-01T00:00:00Z"}}
    asked = [question(i, "2026-01-01T01:00:00Z", session_id="s1") for i in (1, 2)]
    got = answers_of(monkeypatch, tmp_path, [snap(questions=asked, labels=labels)])
    assert got["unread"] == 2
    labels[ITEM[1]]["at"] = AS_OF  # one that does hide it
    got = answers_of(monkeypatch, tmp_path, [snap(questions=asked, labels=labels)])
    assert got["unread"] == 1


def test_a_label_the_page_still_hides_by_is_off_the_count(monkeypatch, tmp_path):
    """One of a question with no time of its answer lapses never; and one whose own time is
    the oldest there is is counted once."""
    labels = {ITEM[1]: {"ids": ["archive"], "rev": "r1", "at": "2099-01-01T00:00:00Z"}}
    untimed = {**question(1, "2026-01-01T01:00:00Z", session_id="s1"), "answered_at": ""}
    got = answers_of(monkeypatch, tmp_path, [snap(questions=[untimed], labels=labels)])
    assert got["unread"] == 0
    labels[ITEM[1]]["at"] = AS_OF
    asked = question(1, "2026-01-01T01:00:00Z", session_id="s1")
    found = snap(questions=[asked], labels=labels)
    raw = {**found, "v": inboxes.VERSION, "answers": json.loads(json.dumps(found["answers"]))}  # fmt: skip
    assert raw["answers"]["rows"][0]["labels"] == ["archive"]
    raw["answers"]["rows"][0]["labelled"] = inboxes._LONG_AGO
    got = answers_of(monkeypatch, tmp_path, [inboxes.checked(raw, machine="laptop")])
    assert got["unread"] == 1


def test_a_short_ask_after_a_file_has_used_its_lines_is_read():
    long = {"session_id": "a", "status": "waiting", "verdict": {"reason": "x\n" * 1000}}
    short = {**long, "verdict": {"reason": "Ship it?", "asks": [{"text": "Ship it?"}]}}
    secret = {**long, "verdict": {"reason": f"use {TOKEN}"}}
    wide = {**long, "verdict": {"reason": "word " * 60}}
    made = {"v": 1, "made_at": AS_OF, "asks": [long, short, secret, wide]}
    said = [a["verdict"] for a in inboxes.checked(made, machine="m")["asks"]]
    assert said[1]["reason"] == "Ship it?" and said[1]["asks"] == [{"text": "Ship it?"}]
    assert TOKEN not in json.dumps(said)
    assert said[3]["reason"] == inboxes._NOT_READ


def test_the_short_ones_are_so_many(monkeypatch):
    monkeypatch.setattr(inboxes, "publishable_lines", lambda text, limit: text)
    long = {"session_id": "a", "status": "waiting", "verdict": {"reason": "x\n" * 1000}}
    many = {**long, "verdict": {"asks": [{"text": "Ship it?"}] * 20}}
    made = {"v": 1, "made_at": AS_OF, "asks": [long, *[many] * 150]}
    said = json.dumps(inboxes.checked(made, machine="m"))
    assert said.count("Ship it?") == 2 * inboxes.MAX_ASKS
