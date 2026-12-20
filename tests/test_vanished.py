"""Sessions that vanished between two guard ticks (#646)."""

from __future__ import annotations

import json

from crowsnest import vanished
from crowsnest.registry import LiveSession


def _s(i: int) -> LiveSession:
    return LiveSession(
        pid=100 + i,
        session_id=f"sid-{i}",
        name=f"w{i}",
        cwd="/r",
        kind="interactive",
        status="busy",
        waiting_for="",
        status_since=0.0,
        started_at=0.0,
        remote_control=False,
        version="2",
        transcript=f"/h/.claude/projects/p/sid-{i}.jsonl",
    )


def _tick(tmp_path, sessions, *, closed=(), pushes=None, now=1000.0):
    return vanished.check(
        sessions,
        state_path=tmp_path / "seen.json",
        closed=lambda since: closed,
        resume_of=lambda row: f"claude --resume {row['session_id']}",
        notify=(lambda t, b: pushes.append((t, b)) or True)
        if pushes is not None
        else None,
        now=now,
    )


def test_a_collapse_names_every_lost_session_and_pushes_once(tmp_path):
    pushes: list = []
    all_six = [_s(i) for i in range(6)]
    first = _tick(tmp_path, all_six, pushes=pushes)
    assert first == {"seen": 0, "now": 6} and pushes == []
    got = _tick(tmp_path, all_six[:1], pushes=pushes, now=1300.0)
    assert [row["name"] for row in got["lost"]] == ["w1", "w2", "w3", "w4", "w5"]
    assert got["lost"][0]["resume"] == "claude --resume sid-1"
    assert got["pushed"] is True
    ((title, body),) = pushes
    assert title == "5 of 6 sessions vanished"
    assert "w5: claude --resume sid-5" in body
    again = _tick(tmp_path, all_six[:1], pushes=pushes, now=1600.0)
    assert "lost" not in again and len(pushes) == 1  # said once


def test_sessions_crowsnest_closed_itself_are_not_lost(tmp_path):
    all_six = [_s(i) for i in range(6)]
    _tick(tmp_path, all_six)
    got = _tick(tmp_path, all_six[:1], closed={"sid-1", "sid-2", "sid-3"})
    assert "lost" not in got


def test_a_small_or_partial_drop_is_not_a_collapse(tmp_path):
    _tick(tmp_path, [_s(i) for i in range(3)])
    assert "lost" not in _tick(tmp_path, [])  # three are too few
    _tick(tmp_path, [_s(i) for i in range(6)])
    assert "lost" not in _tick(tmp_path, [_s(i) for i in range(3)])  # half, not more


def test_the_state_file_keeps_this_ticks_sessions_and_a_bad_one_is_none(tmp_path):
    (tmp_path / "seen.json").write_text("not json")
    got = _tick(tmp_path, [_s(1)], now=42.0)
    assert got == {"seen": 0, "now": 1}
    kept = json.loads((tmp_path / "seen.json").read_text())
    assert kept["at"] == 42.0 and kept["sessions"][0]["session_id"] == "sid-1"


def test_closed_since_reads_the_reapers_log(tmp_path):
    log = tmp_path / "reaped.jsonl"
    log.write_text(
        "\n".join(
            json.dumps(r)
            for r in (
                {"at": "2026-01-01T00:00:00Z", "session_id": "old", "result": "closed"},
                {"at": "2026-01-02T00:00:00Z", "session_id": "new", "result": "closed"},
                {
                    "at": "2026-01-02T00:00:00Z",
                    "session_id": "kept",
                    "result": "not closed",
                },
            )
        )
        + "\nnot json\n"
    )
    from datetime import datetime, timezone

    since = datetime(2026, 1, 1, 12, tzinfo=timezone.utc).timestamp()
    assert vanished.closed_since(since, log_path=log) == {"new"}
    assert vanished.closed_since(since, log_path=tmp_path / "none") == set()


def test_the_resume_line_is_rebuilt_from_the_saved_record(tmp_path, monkeypatch):
    import dataclasses

    from crowsnest import guard

    seen = {}

    def fake(session, **kw):
        seen["session"] = session
        return "claude --resume sid-1"

    monkeypatch.setattr(guard, "resume_line", fake)
    row = {**dataclasses.asdict(_s(1)), "unknown_field": 1}
    assert vanished._resume(row) == "claude --resume sid-1"
    assert seen["session"] == _s(1)


def test_the_tick_line_names_each_vanished_session(monkeypatch):
    from crowsnest import __main__ as cli

    lost = [{"name": "w1", "session_id": "sid-1", "resume": "claude --resume sid-1"}]
    out = {"at": "t", "sessions": 1, "cap": 0, "mode": "off", "memory": {}}
    out |= {
        "oom": {"set": [], "errors": []},
        "vanished": {"seen": 6, "now": 1, "lost": lost},
    }
    monkeypatch.setattr(cli.tools, "guard_tick", lambda **k: out)
    monkeypatch.setattr(cli._os, "nice", lambda steps: 0, raising=False)
    said = cli.guard_tick().splitlines()
    assert (
        "  1 of 6 sessions vanished since the last tick, not closed by crowsnest:" in said
    )
    assert "    w1: claude --resume sid-1" in said


def test_the_guard_tick_counts_and_pushes_through_notify(tmp_path, monkeypatch):
    from crowsnest import guard
    from crowsnest.config import GuardSettings

    pushes = []
    monkeypatch.setattr(
        guard, "notify", lambda url, t, b, **k: pushes.append((t, k)) or True
    )
    settings = GuardSettings(notify="https://example.invalid/topic")
    assert guard._vanished(settings, [_s(i) for i in range(5)]) == {"seen": 0, "now": 5}
    got = guard._vanished(settings, [])
    assert len(got["lost"]) == 5 and got["pushed"] is True
    assert pushes == [("5 of 5 sessions vanished", {"priority": "high"})]
