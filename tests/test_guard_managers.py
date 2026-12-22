"""A session in another home that is acting on its sessions is named (#613)."""

import json
import time
from dataclasses import replace

import pytest

from crowsnest import guard, tools
from crowsnest.lineage import SpawnEdge
from crowsnest.registry import LiveSession

NOW = 1_800_000_000.0


def _at(minutes_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - 60 * minutes_ago))


def _session(sid, home):
    import dataclasses

    known = {"session_id": sid, "name": f"n-{sid}", "home": home, "pid": 1, "cwd": "/srv"}
    fields = {f.name for f in dataclasses.fields(LiveSession)}
    missing = {
        f.name: ""
        for f in dataclasses.fields(LiveSession)
        if f.default is dataclasses.MISSING
        and f.default_factory is dataclasses.MISSING
        and f.name not in known
    }
    return LiveSession(**missing, **{k: v for k, v in known.items() if k in fields})


SESSIONS = [_session("me", "tw"), _session("mate", "tw"), _session("lead", "iq")]


def _starts(sid, count, *, ago=10):
    return [
        SpawnEdge(child=f"c{n}", parent="x", at=_at(ago + n), parent_session_id=sid)
        for n in range(count)
    ]


def _found(starts=(), closes=(), me="me"):
    return guard.managers(SESSIONS, me=me, starts=starts, closes=closes, now=NOW)


def test_a_session_that_just_restored_another_home_s_sessions_is_named():
    (row,) = _found(_starts("lead", 12))
    assert (row["name"], row["home"], row["started"]) == ("n-lead", "iq", 12)
    assert row["since"] == _at(21)


def test_starts_and_closes_count_together():
    closes = [{"at": _at(5), "by_session": {"session_id": "lead", "name": "x"}}]
    (row,) = _found(_starts("lead", 2), closes)
    assert (row["started"], row["closed"]) == (2, 1)


@pytest.mark.parametrize(
    "starts",
    [
        _starts("lead", 2),  # any session starts one or two
        _starts("lead", 12, ago=200),  # long ago
        _starts("mate", 12),  # the caller's own home
        _starts("me", 12),
        _starts("gone", 12),  # no longer live
    ],
)
def test_nobody_else_is_named(starts):
    assert _found(starts) == []


def test_from_a_shell_every_home_s_manager_is_named():
    assert {r["name"] for r in _found(_starts("mate", 3), me="")} == {"n-mate"}


def test_a_close_records_the_session_that_ran_it(tmp_path, monkeypatch):
    monkeypatch.setattr(
        guard, "_acting_session", lambda: {"name": "lead", "session_id": "lead"}
    )
    monkeypatch.setattr(guard, "resume_line", lambda s: "claude --resume x")
    log = tmp_path / "reaped.jsonl"
    settings = replace(guard.guard_settings(path=tmp_path / "none.toml"), notify="")
    guard._close_each(
        SESSIONS[:1],
        settings=settings,
        closer=lambda s: "closed",
        log_path=log,
        by="close",
    )
    assert json.loads(log.read_text())["by_session"]["session_id"] == "lead"


def test_a_note_that_cannot_be_read_never_stops_the_verb(monkeypatch):
    def broken(*a, **k):
        raise OSError("no registry")

    monkeypatch.setattr(guard, "_local_sessions", broken)
    assert guard.managers_elsewhere(None) == []


def test_the_verbs_say_it_only_when_there_is_one(monkeypatch):
    out = {"plan": [], "would_close": [], "closed": []}
    monkeypatch.setattr(guard, "reap", lambda **k: dict(out))
    monkeypatch.setattr(guard, "managers_elsewhere", lambda home, config=None: [])
    assert "managers" not in tools.reap()
    monkeypatch.setattr(guard, "managers_elsewhere", lambda home, config=None: [{"a": 1}])
    assert tools.reap()["managers"] == [{"a": 1}]
