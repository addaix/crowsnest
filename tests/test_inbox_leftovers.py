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
    assert "Ship it?" in _said(monkeypatch, tmp_path, [asks], rows=[copy], questions=[was], cfg=FAR)  # fmt: skip
    mine = {**row("s1", group="working"), "home": ""}
    assert "Ship it?" not in _said(monkeypatch, tmp_path, [asks], rows=[copy, mine], questions=[was], cfg=FAR)  # fmt: skip


# counts and words ----------------------------------------------------------------------


def test_a_label_that_hides_nothing_takes_nothing_off_the_count(monkeypatch, tmp_path):
    labels = {ITEM[1]: {"ids": ["archive"], "rev": "r1", "at": "2099-01-01T00:00:00Z"}}
    asked = [question(i, "2026-01-01T01:00:00Z", session_id="s1") for i in (1, 2)]
    got = answers_of(monkeypatch, tmp_path, [snap(questions=asked, labels=labels)])
    assert got["unread"] == 2
    labels[ITEM[1]]["at"] = AS_OF  # one that does hide it
    got = answers_of(monkeypatch, tmp_path, [snap(questions=asked, labels=labels)])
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
