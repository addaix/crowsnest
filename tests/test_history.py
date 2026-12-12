"""The guard's metrics history (#310 S1): one line per resource tick, per host and month."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from crowsnest import guard, history, resources, tools
from crowsnest.config import GuardSettings, guard_settings

DEC_12 = 1797060000.0  # 2026-12-12, in the month the file is named for

READING = {
    "load": {"1m": 2.0, "5m": 3.0, "15m": 1.0, "cores": 4, "per_core": 0.75},
    "memory": {
        "available_percent": 40.0,
        "pressure": 1,
        "swap_used": 3 * 1024**3,
        "total": 8 * 1024**3,
        "claude_mb": 900,
        "source": "meminfo",
    },
    "disk": {"free_gb": 9.5, "free_percent": 25.0, "total_gb": 38.0, "path": "/"},
    "bin": {"gb": 0.4, "items": 3, "oldest_days": 2.0},
    "claude": {
        "sessions": 2,
        "rss_mb": 900,
        "cpu": 12.0,
        "by_memory": [
            {"name": "big", "session_id": "s1", "status": "busy", "rss_mb": 700},
            {"name": "", "session_id": "abcdef0123", "status": "idle", "rss_mb": 200},
        ],
    },
    "top": {"by_cpu": [{"program": "x", "cpu": 1.0}], "by_memory": []},
}


def test_a_line_holds_figures_and_no_text():
    row = history.sample(
        READING, host="box", now=DEC_12, statuses=["busy", "idle", None], crossed={"swap"}
    )
    assert row["v"] == history.VERSION and row["host"] == "box"
    assert row["at"].startswith("2026-12-12T")
    assert row["mem"] == {
        "available_percent": 40.0,
        "pressure": 1,
        "claude_mb": 900,
        "swap_gb": 3.0,
        "total_gb": 8.0,
    }
    assert row["disk"] == {"free_gb": 9.5, "free_percent": 25.0, "total_gb": 38.0}
    assert row["sessions"] == {"busy": 1, "idle": 1, "unknown": 1}
    assert row["top"] == [
        {"session_id": "s1", "name": "big", "rss_mb": 700, "status": "busy"},
        {"session_id": "abcdef0123", "name": "", "rss_mb": 200, "status": "idle"},
    ]
    assert row["crossed"] == ["swap"]
    assert "path" not in json.dumps(row["disk"]) and "program" not in json.dumps(row)


def test_a_figure_that_failed_is_marked_not_dropped():
    row = history.sample(
        {**READING, "disk": {"error": "disk: OSError: gone"}, "bin": None},
        host="box",
        now=DEC_12,
    )
    assert row["disk"] == {"error": True} and row["bin"] == {}
    assert "OSError" not in json.dumps(row)


def test_lines_go_to_one_file_per_host_and_month(tmp_path):
    append = history.appender(tmp_path)
    first = append(history.sample(READING, host="box", now=DEC_12))
    append(history.sample(READING, host="box", now=DEC_12 + 300))
    jan = append(history.sample(READING, host="box", now=DEC_12 + 31 * 86400))
    other = append(history.sample(READING, host="../evil", now=DEC_12))
    assert first == tmp_path / "box" / "2026-12.jsonl"
    assert jan.name == "2027-01.jsonl"
    assert other.parent.parent == tmp_path and other.parent.name == "_.._evil"
    assert len(first.read_text().splitlines()) == 2


def test_the_reader_filters_by_time_and_host_and_skips_torn_lines(tmp_path):
    append = history.appender(tmp_path)
    for i in range(3):
        append(history.sample(READING, host="a", now=DEC_12 + i * 300))
    append(history.sample(READING, host="b", now=DEC_12))
    with (tmp_path / "a" / "2026-12.jsonl").open("a") as f:
        f.write('{"torn": ')
    assert len(list(history.rows(tmp_path))) == 4
    assert [r["t"] for r in history.rows(tmp_path, host="a", since=DEC_12 + 300)] == [
        DEC_12 + 300,
        DEC_12 + 600,
    ]
    assert list(history.rows(tmp_path / "nothing")) == []


def test_flat_rows_are_the_csv_columns():
    got = history.flat(
        history.sample(READING, host="box", now=DEC_12, crossed=["a", "b"])
    )
    assert list(got) == list(history.COLUMNS)
    assert got["mem.swap_gb"] == 3.0 and got["crossed"] == "a+b"
    assert got["sessions.waiting"] == ""


def _check(tmp_path, **kw):
    settings = GuardSettings(resources=True)
    return resources.check(
        settings,
        sessions=[SimpleNamespace(session_id="s1", status="busy", pid=1)],
        read=lambda **_: json.loads(json.dumps(READING)),
        state_path=tmp_path / "resources.json",
        host="box",
        now=DEC_12,
        **kw,
    )


def test_each_check_appends_one_line_after_its_state_is_saved(tmp_path):
    lines = []

    def keep(row):
        assert (tmp_path / "resources.json").is_file()
        lines.append(row)

    out = _check(tmp_path, history=keep)
    assert len(lines) == 1 and lines[0]["sessions"] == {"busy": 1}
    assert lines[0]["host"] == "box" and "history_error" not in out


def test_a_history_that_fails_never_stops_the_tick(tmp_path):
    def broken(row):
        raise OSError("disk full")

    out = _check(tmp_path, history=broken)
    assert out["history_error"] == "history: OSError: disk full"
    assert json.loads((tmp_path / "resources.json").read_text())["at"] == DEC_12


def test_without_a_history_the_check_is_what_it_was(tmp_path):
    out = _check(tmp_path)
    assert "history_error" not in out
    assert not (tmp_path / "history").exists()


def _tick(monkeypatch, settings):
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [])
    monkeypatch.setattr(guard, "oom_pass", lambda **kw: {"set": [], "errors": []})
    monkeypatch.setattr(
        guard,
        "finished",
        lambda **kw: {"finished": [], "review": [], "archivable": [], "plan": []},
    )
    monkeypatch.setattr(
        resources, "reading", lambda **kw: json.loads(json.dumps(READING))
    )
    return guard.tick(settings=settings)


def test_the_guard_tick_keeps_history_by_default(monkeypatch):
    _tick(monkeypatch, GuardSettings(resources=True))
    got = list(history.rows())
    assert len(got) == 1 and got[0]["host"] == history.host_folder(guard.host_label())


def test_history_off_writes_nothing(monkeypatch):
    _tick(monkeypatch, GuardSettings(resources=True, history=False))
    assert list(history.rows()) == []


def test_the_config_reads_history(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[guard]\nresources = true\nhistory = false\n")
    assert guard_settings(path=path).history is False
    assert GuardSettings().history is True
    path.write_text('[guard]\nhistory = "no"\n')
    with pytest.raises(ValueError, match="history must be true or false"):
        guard_settings(path=path)


def test_the_tool_reads_the_history_back(tmp_path):
    append = history.appender(tmp_path)
    for i in range(3):
        append(history.sample(READING, host="box", now=DEC_12 + i * 3600))
    got = tools.guard_history(since=DEC_12 + 3600, root=tmp_path)
    assert [r["t"] for r in got["rows"]] == [DEC_12 + 3600, DEC_12 + 7200]
    assert got["hosts"] == ["box"]


def test_a_line_from_a_newer_writer_is_skipped_not_misread(tmp_path):
    append = history.appender(tmp_path)
    append(history.sample(READING, host="box", now=DEC_12))
    newer = history.sample(READING, host="box", now=DEC_12 + 300)
    append({**newer, "v": history.VERSION + 1})
    append({**history.sample(READING, host="box", now=DEC_12 + 600), "v": "1"})
    assert [r["t"] for r in history.rows(tmp_path)] == [DEC_12]


def test_the_folder_is_named_by_the_beacon_source_when_one_is_set(monkeypatch):
    _tick(monkeypatch, GuardSettings(resources=True, beacon="mac"))
    assert [r["host"] for r in history.rows()] == ["mac"]
