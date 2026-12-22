"""A session that is acting on a home's sessions is named before they are closed (#613)."""

import json
import os
import time
from dataclasses import replace

import pytest

from crowsnest import guard, tools
from crowsnest.lineage import SpawnEdge
from crowsnest.registry import LiveSession

NOW = 1_800_000_000.0
TW, IQ = "/srv/tw", "/srv/iq"


def _at(minutes_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - 60 * minutes_ago))


def _session(sid, home):
    return LiveSession(
        pid=sum(map(ord, sid)),
        session_id=sid,
        name=f"n-{sid}",
        cwd="/srv",
        kind="interactive",
        status="idle",
        waiting_for="",
        status_since=0.0,
        started_at=0.0,
        remote_control=False,
        version="",
        home=home,
        transcript=f"/srv/{home}/projects/p/{sid}.jsonl",
    )


HOMES = {
    TW: [_session(s, "tw") for s in ("me", "mate", "t1", "t2", "t3")],
    IQ: [_session(s, "iq") for s in ("lead", "i1", "i2", "i3")],
}


def _starts(who, *children, ago=10):
    return [
        SpawnEdge(
            child="c", parent="x", at=_at(ago), parent_session_id=who, child_session_id=c
        )
        for c in children
    ]


def _closes(who, home, *closed, ago=5):
    return [
        {"at": _at(ago), "session_id": c, "home": home, "by_session": {"session_id": who}}
        for c in closed
    ]


def _found(starts=(), closes=(), me="me", **given):
    return guard.managers(HOMES, me=me, starts=starts, closes=closes, now=NOW, **given)


def test_a_session_that_just_restored_its_home_s_sessions_is_named():
    (row,) = _found(_starts("lead", "i1", "i2", "i3"))
    assert (row["name"], row["home"], row["of"]) == ("n-lead", "iq", "iq")
    assert (row["started"], row["closed"], row["since"]) == (3, 0, _at(10))


def test_acts_count_for_the_home_acted_on():
    """A session of one home that restores another's is named for that other."""
    starts = _starts("mate", "i1", "i2", "i3")
    (row,) = _found(starts, covers={IQ})
    assert (row["name"], row["home"], row["of"]) == ("n-mate", "tw", "iq")
    assert _found(starts, covers={TW}) == []


def test_starts_and_closes_count_together_each_session_once():
    starts = _starts("lead", "i1", "i2")
    (row,) = _found(starts, _closes("lead", IQ, "gone"))
    assert (row["started"], row["closed"]) == (2, 1)
    assert _found(starts, _closes("lead", IQ, "i1")) == []  # closed, then revived


def test_a_manager_that_ran_clear_since_is_still_named():
    pid = _session("lead", "iq").pid
    starts = [
        replace(e, parent_session_id="before-clear", parent_pid=pid)
        for e in _starts("x", "i1", "i2")
    ]
    closes = [
        {**c, "by_session": {"session_id": "before-clear", "pid": pid}}
        for c in _closes("x", IQ, "gone")
    ]
    (row,) = _found(starts, closes)
    assert (row["name"], row["started"], row["closed"]) == ("n-lead", 2, 1)


def test_the_lineage_reader_knows_the_parent_s_process():
    from crowsnest.lineage import _edge_from_record

    record = {"event": "spawn", "name": "c", "parent": {"name": "p", "pid": 7}}
    edge = _edge_from_record(record)
    assert edge.parent_pid == 7 and "parent_pid" not in edge.as_dict()


def test_a_home_that_cannot_be_told_costs_no_close_its_log_line():
    assert guard._root_of(replace(HOMES[IQ][0], transcript="a\0b/c/d/e/f")) == ""


@pytest.mark.parametrize(
    "starts",
    [
        _starts("lead", "i1", "i2"),  # any session starts one or two
        _starts("lead", "i1", "i1", "i1"),  # one session, restarted
        _starts("lead", "i1", "i2", "i3", ago=200),  # long ago
        _starts("mate", "t1", "t2", "t3"),  # the caller's own home, by one of its own
        _starts("me", "i1", "i2", "i3"),
        _starts("gone", "i1", "i2", "i3"),  # no longer live
        _starts("lead", "x", "y", "z"),  # started where nobody can tell
    ],
)
def test_nobody_is_named(starts):
    assert _found(starts) == []


def test_from_a_shell_every_manager_is_named():
    starts = _starts("mate", "t1", "t2", "t3")
    assert [r["name"] for r in _found(starts, me="")] == ["n-mate"]


def test_two_homes_without_a_name_are_told_apart(tmp_path, monkeypatch):
    """Read from real registry files, neither home in ``[[homes]]``."""
    mine, theirs = (tmp_path / "a").resolve(), (tmp_path / "b").resolve()
    for root, sids in ((mine, ["me"]), (theirs, ["lead", "i1", "i2", "i3"])):
        (root / "sessions").mkdir(parents=True)
        for sid in sids:
            pid = 1000 + len(list(tmp_path.glob("*/sessions/*")))
            record = {"pid": pid, "sessionId": sid, "name": sid, "cwd": "/srv"}
            (root / "sessions" / f"{pid}.json").write_text(json.dumps(record))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(mine))
    monkeypatch.setattr(guard, "claude_alive", lambda pid: True)
    monkeypatch.setattr(guard, "_acting_session", lambda: {"session_id": "me"})
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    edges = [replace(e, at=now) for e in _starts("lead", "i1", "i2", "i3")]
    monkeypatch.setattr("crowsnest.lineage.from_records", lambda: edges)
    none = tmp_path / "none.toml"
    (row,) = guard.managers_elsewhere(str(theirs), config=none)
    assert (row["name"], row["of"]) == ("lead", str(theirs))
    assert guard.managers_elsewhere(str(mine), config=none) == []


def test_a_close_records_who_ran_it_and_the_home(tmp_path, monkeypatch):
    who = {"name": "lead", "session_id": "lead"}
    monkeypatch.setattr(guard, "_acting_session", lambda: who)
    log = tmp_path / "reaped.jsonl"
    transcript = tmp_path / "h" / "projects" / "p" / "s.jsonl"
    session = replace(HOMES[IQ][1], transcript=str(transcript))
    guard._close_each(
        [session],
        settings=guard.GuardSettings(),
        closer=lambda s: "closed",
        log_path=log,
        by="close",
    )
    entry = json.loads(log.read_text())
    assert entry["by_session"] == who
    assert entry["home"] == os.path.realpath(tmp_path / "h")


def test_a_note_that_cannot_be_read_never_stops_the_verb(monkeypatch):
    def broken(*a, **k):
        raise OSError("no registry")

    monkeypatch.setattr(guard, "_local_roots", broken)
    assert guard.managers_elsewhere(None) == []


def test_the_verbs_say_it_only_when_there_is_one(monkeypatch):
    out = {"plan": [], "would_close": [], "closed": []}
    monkeypatch.setattr(guard, "reap", lambda **k: dict(out))
    monkeypatch.setattr(guard, "managers_elsewhere", lambda home, config=None: [])
    assert "managers" not in tools.reap()
    found = [{"a": 1}]
    monkeypatch.setattr(guard, "managers_elsewhere", lambda home, config=None: found)
    assert tools.reap()["managers"] == found
