"""The unclassified share kept over time (#599): the guard's history line carries
triage's group counts, and ``crowsnest triage --history`` reads them back per day."""

from __future__ import annotations

import json

from crowsnest import guard, history, tools
from crowsnest.config import GuardSettings

DAY = 86400.0


def _line(t, host="box", **counts):
    return {"v": history.VERSION, "t": t, "host": host, "triage": counts}


def test_the_history_store_adds_the_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(
        guard, "_triage_counts", lambda: {"unclassified": 2, "working": 1}
    )
    kept = []
    monkeypatch.setattr(history, "appender", lambda *a, **k: kept.append)
    store = guard._history_store(GuardSettings(history=True))
    store({"v": 1, "t": 0.0, "host": "box"})
    assert kept[0]["triage"] == {"unclassified": 2, "working": 1}
    assert kept[0]["host"] == "box"


def test_a_count_that_fails_is_an_error_not_a_raise(monkeypatch):
    def broken(**_):
        raise OSError("no registry")

    monkeypatch.setattr(tools, "triage", broken)
    assert guard._triage_counts() == {"error": True}


def test_counts_are_read_from_every_local_home_without_transcripts(monkeypatch):
    seen = []

    def triage(*, home, activity):
        seen.append((home, activity))
        return {"groups": {"unclassified": [1], "working": [1, 2]}}

    monkeypatch.setattr(tools, "triage", triage)
    monkeypatch.setattr(guard, "_local_roots", lambda **_: ["/a", "/b"])
    got = guard._triage_counts()
    assert got["unclassified"] == 2 and got["working"] == 4
    assert seen == [("/a", False), ("/b", False)]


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
