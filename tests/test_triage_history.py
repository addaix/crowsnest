"""The unclassified share kept over time (#599): the guard's history line carries
triage's group counts, and ``crowsnest triage --history`` reads them back per day."""

from __future__ import annotations

import json

from crowsnest import guard, history, tools
from crowsnest.config import GuardSettings

DAY = 86400.0


def _line(t, host="box", **counts):
    return {"v": history.VERSION, "t": t, "host": host, "triage": counts}


def _sessions(tmp_path):
    from fixtures import registry_record, write_registry

    from crowsnest.registry import live_sessions

    home = tmp_path / "claude"
    write_registry(home, registry_record(101, "s1", name="busy-one", status="busy"))
    write_registry(home, registry_record(102, "s2", name="quiet-one"))
    return live_sessions(home=home, is_alive=lambda pid: True)


def test_the_history_store_adds_the_counts_of_the_ticks_own_sessions(
    tmp_path, monkeypatch
):
    kept = []
    monkeypatch.setattr(history, "appender", lambda *a, **k: kept.append)
    store = guard._history_store(
        GuardSettings(history=True), sessions=_sessions(tmp_path)
    )
    store({"v": 1, "t": 0.0, "host": "box"})
    counts = kept[0]["triage"]
    assert sum(counts.values()) == 2 and set(counts) == set(history.TRIAGE_GROUPS)
    assert kept[0]["host"] == "box"


def test_the_counts_read_no_transcript_and_run_no_git(tmp_path, monkeypatch):
    import subprocess

    from crowsnest import activity

    def no(*a, **k):
        raise AssertionError("not on the tick's path")

    monkeypatch.setattr(subprocess, "run", no)
    monkeypatch.setattr(activity, "read_activity", no)
    monkeypatch.setattr(tools, "repo_url", no)
    got = guard._triage_counts(_sessions(tmp_path))
    assert "error" not in got and sum(got.values()) == 2


def test_a_count_that_fails_is_an_error_not_a_raise(monkeypatch):
    from crowsnest import triage

    def broken(*a, **k):
        raise OSError("no ledger")

    monkeypatch.setattr(triage, "classify", broken)
    assert guard._triage_counts([]) == {"error": True}


def test_the_share_is_per_day_and_host_and_skips_lines_without_counts():
    rows = [
        _line(10, unclassified=1, working=3),
        _line(20, unclassified=3, working=1),
        {"v": 1, "t": 30, "host": "box"},
        {"v": 1, "t": 40, "host": "box", "triage": {"error": True}},
        _line(DAY + 5, unclassified=0, working=0),
        _line(50, host="other", unclassified=2, working=2),
    ]
    got = history.triage_share(rows)
    assert [(d["host"], d["samples"], d["unclassified_share"]) for d in got] == [
        ("box", 2, 0.5),
        ("other", 1, 0.5),
        ("box", 1, None),
    ]


def test_triage_history_reads_the_guard_history(tmp_path, monkeypatch, capsys):
    from crowsnest.__main__ import main

    now = 1797060000.0
    line = _line(now - 3600, unclassified=3, working=1, needs_you=0)
    history.appender()({**line, "at": "2026-12-12T00:00:00Z"})
    out = tools.triage_share(since="1d", now=now)
    assert out["days"][0]["unclassified_share"] == 0.75
    main(["triage", "--history", "all"])
    assert "75%" in capsys.readouterr().out
    main(["triage", "--history", "all", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["days"][0]["samples"] == 1


def test_triage_history_refuses_options_it_does_not_take(capsys):
    import pytest

    from crowsnest.__main__ import main

    with pytest.raises(SystemExit) as stopped:
        main(["triage", "--history", "7d", "--quiet"])
    assert stopped.value.code and "only --json" in capsys.readouterr().err


def test_the_groups_are_triages():
    from crowsnest.triage import GROUPS

    assert history.TRIAGE_GROUPS == GROUPS


def test_a_line_with_no_usable_time_is_skipped():
    rows = [
        {"t": "x", "host": "a", "triage": {"unclassified": 1}},
        {"t": float("nan"), "host": "a", "triage": {"unclassified": 1}},
    ]
    assert history.triage_share(rows) == []


def test_a_marker_that_is_not_utf8_still_marks_the_folder(tmp_path):
    from crowsnest.assistant import MARKER, assistant_marker

    (tmp_path / MARKER).write_bytes(b"\xff\xfe\x00\x81")
    assert assistant_marker(str(tmp_path)) == {"host": "", "profile": ""}
    (tmp_path / MARKER).write_bytes('{"host": "h"}'.encode("utf-16"))
    assert assistant_marker(str(tmp_path))["host"] == "h"


def test_the_guard_tick_counts_the_sessions_it_counts_by_status(tmp_path, monkeypatch):
    from crowsnest import resources

    sessions = _sessions(tmp_path)
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: sessions)
    monkeypatch.setattr(guard, "oom_pass", lambda **kw: {"set": [], "errors": []})
    monkeypatch.setattr(
        guard,
        "finished",
        lambda **kw: {"finished": [], "review": [], "archivable": [], "plan": []},
    )
    monkeypatch.setattr(resources, "reading", lambda **kw: {})
    guard.tick(settings=GuardSettings(resources=True))
    [line] = list(history.rows())
    assert sum(line["triage"].values()) == sum(line["sessions"].values()) == 2
