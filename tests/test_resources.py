"""The resource guard (#381): load, memory, disk and the bin, one push per crossing, one
proposal for the person, and the close pass kept rare."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from crowsnest import guard, resources, tools
from crowsnest.config import GuardSettings, guard_settings

HOUR = 3600.0

CALM = {
    "load": {"1m": 2.0, "5m": 2.0, "15m": 2.0, "cores": 10, "per_core": 0.2},
    "memory": {"available_percent": 70.0, "pressure": 1},
    "disk": {"free_gb": 900.0, "free_percent": 40.0, "free_with_purgeable_gb": 950.0},
    "bin": {"items": 3, "gb": 1.0, "older_gb": 0.5, "oldest_days": 9.0, "keep_days": 7},
    "claude": {"sessions": 0, "cpu_share": 0.0, "by_memory": [], "by_cpu": []},
    "top": {"by_cpu": [], "by_memory": []},
}


def _reading(**over):
    got = json.loads(json.dumps(CALM))
    for key, value in over.items():
        got[key] = {**got[key], **value} if isinstance(value, dict) else value
    return got


def _settings(**kw):
    return GuardSettings(resources=True, **kw)


class Clock:
    """A tick at a time; ``read`` returns whatever the test set last."""

    def __init__(self, tmp_path):
        self.now = 1_000_000.0
        self.got = _reading()
        self.pushes: list[tuple[str, str]] = []
        self.passes = 0
        self.found = {"finished": [], "review": [], "archivable": [], "plan": []}
        self.state = tmp_path / "resources.json"
        self.sent = True
        self.sessions = [
            SimpleNamespace(session_id=i, status_since=1.0, pid=n)
            for n, i in enumerate(
                ("a", "b", "c", "old", "fresh", "done1", "arch", "f1", "f2")
            )
        ]

    def read(self, **_):
        return json.loads(json.dumps(self.got))

    def push(self, title, body):
        self.pushes.append((title, body))
        return self.sent

    def finished(self):
        self.passes += 1
        return self.found

    def tick(self, settings, **kw):
        out = resources.check(
            settings,
            read=self.read,
            finished=self.finished,
            notify=self.push,
            state_path=self.state,
            now=self.now,
            **{"sessions": self.sessions, **kw},
        )
        self.now += 5 * 60
        return out


def test_a_calm_machine_pushes_nothing(tmp_path):
    c = Clock(tmp_path)
    out = c.tick(_settings())
    assert out["crossed"] == {}
    assert c.pushes == []


def test_a_crossing_is_pushed_once_while_it_lasts(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(load={"5m": 61.0, "per_core": 6.1})
    first = c.tick(_settings())
    assert first["fresh"] == ["load"]
    assert len(c.pushes) == 1
    assert "6.1 per core" in c.pushes[0][0]
    for _ in range(10):
        c.tick(_settings())
    assert len(c.pushes) == 1


def test_a_crossing_that_clears_and_returns_waits_for_the_alert_interval(tmp_path):
    c = Clock(tmp_path)
    hot = _reading(load={"5m": 61.0, "per_core": 6.1})
    c.got = hot
    c.tick(_settings())
    c.got = _reading()
    c.tick(_settings())
    c.got = hot
    c.tick(_settings())  # back within alert_every_hours: no second push
    assert len(c.pushes) == 1
    c.got = _reading()
    c.tick(_settings())
    c.now += 7 * HOUR
    c.got = hot
    c.tick(_settings())
    assert len(c.pushes) == 2


def test_a_push_that_did_not_go_out_is_tried_again(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(disk={"free_gb": 60.0, "free_percent": 1.5})
    c.sent = False
    assert c.tick(_settings())["notified"] is False
    c.sent = True
    assert c.tick(_settings())["notified"] is True
    assert len(c.pushes) == 2
    c.tick(_settings())
    assert len(c.pushes) == 2


def test_two_figures_crossing_at_once_are_one_push(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(
        load={"5m": 61.0, "per_core": 6.1},
        disk={"free_gb": 60.0, "free_percent": 1.5, "free_with_purgeable_gb": 200.0},
    )
    c.tick(_settings(), causes_of=lambda got: {"largest": [], "snapshots": 24})
    assert len(c.pushes) == 1
    title, body = c.pushes[0]
    assert "load" in title and "disk" in title
    assert "200 GB with purgeable space" in body
    assert "24 local snapshots" in body


def test_a_threshold_of_zero_is_off(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(load={"5m": 61.0, "per_core": 6.1}, bin={"gb": 500.0})
    out = c.tick(_settings(load_per_core_above=0, bin_above_gb=0))
    assert out["crossed"] == {}
    assert c.pushes == []


def test_memory_uses_the_pressure_threshold(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(memory={"available_percent": 6.0})
    assert "memory" not in c.tick(_settings())["crossed"]  # pressure_below_percent 0: off
    assert "memory" in c.tick(_settings(pressure_below_percent=10))["crossed"]


def test_the_close_pass_runs_on_its_own_clock_not_every_tick(tmp_path):
    c = Clock(tmp_path)
    for _ in range(12):  # an hour of ticks
        c.tick(_settings())
    assert c.passes == 1
    c.now += 24 * HOUR
    c.tick(_settings())
    assert c.passes == 2


def test_a_pushed_crossing_runs_the_pass_early_but_not_too_often(tmp_path):
    c = Clock(tmp_path)
    s = _settings(pressure_below_percent=10)
    c.tick(s)
    assert c.passes == 1
    c.got = _reading(memory={"available_percent": 5.0})
    c.tick(s)  # pushed 5 minutes after a pass: within a quarter of the interval
    assert c.passes == 1 and len(c.pushes) == 1
    c.got = _reading()
    c.now += 7 * HOUR
    c.tick(s)
    c.got = _reading(memory={"available_percent": 5.0})
    c.tick(s)  # pushed again, 7 hours on: the pass runs early
    assert len(c.pushes) == 2 and c.passes == 2


def test_a_figure_hovering_at_its_threshold_does_not_run_the_pass_hourly(tmp_path):
    c = Clock(tmp_path)
    s = _settings(pressure_below_percent=10)
    for i in range(72):  # six hours, alternating
        c.got = _reading(memory={"available_percent": 5.0 if i % 2 else 50.0})
        c.tick(s)
    assert c.passes == 1
    assert len(c.pushes) == 1


def test_a_failed_push_is_retried_without_a_new_crossing(tmp_path):
    c = Clock(tmp_path)
    calls = []
    c.got = _reading(disk={"free_gb": 60.0, "free_percent": 1.5})
    c.sent = False
    for _ in range(24):
        c.tick(_settings(), causes_of=lambda got: calls.append(1) or {"largest": []})
    assert calls == [1]  # the causes are read once per crossing
    assert c.passes == 1
    assert len(c.pushes) == 24
    c.sent = True
    c.tick(_settings())
    c.tick(_settings())
    assert len(c.pushes) == 25


def test_a_recrossing_inside_the_window_is_pushed_when_the_window_ends(tmp_path):
    c = Clock(tmp_path)
    hot = _reading(disk={"free_gb": 60.0, "free_percent": 1.5})
    c.got = hot
    c.tick(_settings())
    c.got = _reading()
    c.tick(_settings())
    c.got = hot
    for _ in range(12):
        c.tick(_settings())
    assert len(c.pushes) == 1
    c.now += 6 * HOUR
    c.tick(_settings())
    assert len(c.pushes) == 2
    c.tick(_settings())
    assert len(c.pushes) == 2


def test_no_interval_or_no_finder_means_no_pass(tmp_path):
    c = Clock(tmp_path)
    for _ in range(3):
        c.tick(_settings(propose_every_hours=0))
    assert c.passes == 0
    d = Clock(tmp_path / "d")
    d.got = _reading(bin={"gb": 79.0, "older_gb": 60.0})
    out = resources.check(
        _settings(), read=d.read, finished=None, state_path=d.state, now=d.now
    )
    assert out["proposal"]["command"] == ""


def test_the_pass_time_is_saved_before_the_pass_runs(tmp_path):
    c = Clock(tmp_path)

    def dies():
        c.passes += 1
        assert json.loads(c.state.read_text())["passed_at"] == c.now
        raise KeyboardInterrupt

    c.finished = dies
    with pytest.raises(KeyboardInterrupt):
        c.tick(_settings())
    c.finished = Clock(tmp_path).finished
    c.tick(_settings())
    assert c.passes == 1


def test_a_state_file_of_the_wrong_shape_is_read_as_empty(tmp_path):
    c = Clock(tmp_path)
    c.state.write_text(
        json.dumps({"alerts": {"disk": "x", "load": 3}, "closed": 4, "proposal": "p"})
    )
    c.got = _reading(disk={"free_gb": 60.0, "free_percent": 1.5})
    assert c.tick(_settings())["fresh"] == ["disk"]


def test_a_proposed_session_that_did_anything_since_drops_out(tmp_path):
    c = Clock(tmp_path)
    c.found = {
        "finished": [],
        "review": ["old", "fresh"],
        "archivable": [],
        "plan": _plan(("old", "b", 100), ("fresh", "c", 100)),
    }
    assert (
        c.tick(_settings())["proposal"]["command"]
        == "crowsnest close --all-homes -- old fresh"
    )
    c.sessions = [
        SimpleNamespace(session_id="old", status_since=1.0, pid=1),
        SimpleNamespace(session_id="fresh", status_since=99.0, pid=2),
    ]
    assert (
        c.tick(_settings())["proposal"]["command"] == "crowsnest close --all-homes -- old"
    )
    c.sessions = []
    assert c.tick(_settings())["proposal"]["command"] == ""


def test_a_high_load_puts_the_pass_off_until_it_is_twice_overdue(tmp_path):
    c = Clock(tmp_path)
    c.tick(_settings())
    c.got = _reading(load={"5m": 61.0, "per_core": 6.1})
    c.now += 25 * HOUR
    out = c.tick(_settings())
    assert c.passes == 1 and "pass_deferred" in out
    c.now += 24 * HOUR
    c.tick(_settings())
    assert c.passes == 2


def test_a_pass_that_fails_is_a_result_and_waits_its_turn(tmp_path):
    c = Clock(tmp_path)

    def broken():
        c.passes += 1
        raise RuntimeError("git went away")

    c.finished = broken
    out = c.tick(_settings())
    assert "git went away" in out["pass_error"]
    c.tick(_settings())
    assert c.passes == 1


def _plan(*rows):
    return [
        {"session": {"session_id": sid, "name": name, "idle_hours": hours}}
        for sid, name, hours in rows
    ]


def test_the_proposal_closes_quiet_old_sessions_and_leaves_the_bin(tmp_path):
    c = Clock(tmp_path)
    c.found = {
        "finished": ["done1"],
        "review": ["old", "fresh"],
        "archivable": ["arch"],
        "plan": _plan(
            ("done1", "a", 30), ("old", "b", 100), ("fresh", "c", 30), ("arch", "d", 2)
        ),
    }
    c.got = _reading(
        bin={"gb": 79.0, "older_gb": 60.0}, disk={"free_gb": 9.0, "free_percent": 1.0}
    )
    out = c.tick(_settings())
    command = out["proposal"]["command"]
    assert command == (
        "crowsnest close --all-homes -- old done1; crowsnest close --all-homes --archivable -- arch"
    )
    assert [e["session_id"] for e in out["proposal"]["sessions"]] == ["old", "done1"]
    assert "fresh" not in out["proposal"]["command"]
    assert "9 GB free" in c.pushes[0][1], "a short disk is still said"
    assert "agent-trash" not in c.pushes[0][1]


def test_a_state_from_before_loses_its_bin_command(tmp_path):
    old = {
        "sessions": [],
        "archivable": [],
        "bin": {"command": "agent-trash empty --yes"},
    }
    got = resources.still_proposed(old, _reading(), _settings(), sessions=[])
    assert "bin" not in got and got["command"] == ""


def test_the_bins_size_alerts_only_when_asked():
    big = _reading(bin={"gb": 79.0})
    assert resources.crossed(big, _settings()) == {}
    assert "79 GB" in resources.crossed(big, _settings(bin_above_gb=20))["bin"]


def test_the_bins_job_alerts_once_it_has_been_overdue_for_the_grace(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(bin={"cleared_hours": 23.0})
    c.tick(_settings())
    c.got = _reading(
        bin={"cleared_hours": 60.0}
    )  # woken from a long sleep: the job is due
    c.tick(_settings())
    assert c.pushes == []
    c.now += HOUR
    c.got = _reading(bin={"cleared_hours": 0.2})  # and it ran
    c.tick(_settings())
    c.got = _reading(bin={"cleared_hours": 25.0})
    c.now += 24 * HOUR
    c.tick(_settings())
    assert c.pushes == []
    c.now += 2 * HOUR
    c.got = _reading(bin={"cleared_hours": 27.0})
    c.tick(_settings())
    assert len(c.pushes) == 1
    assert "last finished 27 h ago" in c.pushes[0][1]
    c.tick(_settings())
    assert len(c.pushes) == 1


def test_a_bins_job_that_never_ran_is_said_after_a_day(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(bin={"cleared_hours": None})
    c.tick(_settings())
    c.now += 23 * HOUR
    c.tick(_settings())
    assert c.pushes == []
    c.now += 2 * HOUR
    c.tick(_settings())
    assert len(c.pushes) == 1 and "never finished" in c.pushes[0][1]


def test_an_empty_bin_needs_no_job(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(bin={"items": 0, "cleared_hours": None})
    for _ in range(4):
        c.now += 24 * HOUR
        c.tick(_settings())
    assert c.pushes == []


def test_a_failed_reading_does_not_restart_the_bins_count(tmp_path):
    c = Clock(tmp_path)
    for n in range(4):
        c.now += HOUR
        c.got = _reading(bin={"cleared_hours": 30.0 + n})
        if n % 2:
            c.got["bin"] = None if n == 1 else {"error": "bin: TimeoutError"}
        c.tick(_settings())
    assert len(c.pushes) == 1


def test_a_bins_job_that_finished_in_the_future_is_overdue(tmp_path):
    c = Clock(tmp_path)
    for _ in range(4):
        c.now += HOUR
        c.got = _reading(bin={"cleared_hours": -500.0})
        c.tick(_settings())
    assert len(c.pushes) == 1


def test_the_bins_job_is_read_when_the_items_cannot_be():
    ran = {"finished": 0.0, "good": -3600.0}
    got = resources.bin_figure(bin_list=lambda: None, cleared=lambda: ran, now=36000.0)
    assert got == {"cleared_hours": 10.0, "good_hours": 11.0}


def test_a_bin_that_can_no_longer_be_read_is_said_after_a_day(tmp_path):
    c = Clock(tmp_path)
    for n in range(40):
        c.now += HOUR
        c.got = _reading(bin={"cleared_hours": 0.5, "good_hours": 0.5})
        if n > 4:
            c.got["bin"] = None
        c.tick(_settings())
        assert len(c.pushes) == (1 if n >= 28 else 0), n  # a tick is 65 min
    assert "cannot be read" in c.pushes[0][1]


def test_a_machine_with_no_bin_is_never_alerted(tmp_path):
    c = Clock(tmp_path)
    for _ in range(60):
        c.now += HOUR
        c.got = {**_reading(), "bin": None}
        c.tick(_settings())
    assert c.pushes == []


def test_a_failing_reading_does_not_repeat_the_alert(tmp_path):
    c = Clock(tmp_path)
    for n in range(96):
        c.now += HOUR
        c.got = _reading(bin={"cleared_hours": 30.0 + n})
        if n % 2:
            c.got["bin"] = None
        c.tick(_settings())
    assert len(c.pushes) == 1


def test_a_failing_reading_does_not_repeat_the_errors_alert(tmp_path):
    c = Clock(tmp_path)
    for n in range(96):
        c.now += HOUR
        c.got = _reading(bin={"cleared_hours": 0.5, "good_hours": 30.0 + n})
        if n % 2:
            c.got["bin"] = None
        c.tick(_settings())
    assert len(c.pushes) == 1


def test_a_bins_job_that_meets_errors_and_then_stops_is_said_twice(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(bin={"cleared_hours": 0.5, "good_hours": 30.0})
    c.tick(_settings())
    assert len(c.pushes) == 1 and "met errors" in c.pushes[0][1]
    for n in range(30):
        c.now += HOUR
        c.got = _reading(bin={"cleared_hours": 0.5 + n, "good_hours": 30.0 + n})
        c.tick(_settings())
    assert len(c.pushes) == 2 and "last finished" in c.pushes[1][1]


def test_the_bins_watch_can_be_turned_off(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(bin={"cleared_hours": 500.0})
    for _ in range(3):
        c.now += 24 * HOUR
        c.tick(_settings(bin_stale_hours=0))
    assert c.pushes == []


def test_apply_mode_closes_through_the_reaper_and_proposes_the_rest(tmp_path):
    c = Clock(tmp_path)
    c.found = {
        "finished": ["f1", "f2"],
        "review": [],
        "archivable": [],
        "plan": _plan(("f1", "a", 30), ("f2", "b", 40)),
    }
    asked = []

    def reap(ids):
        asked.append(list(ids))
        return {
            "closed": [
                {
                    "session_id": "f1",
                    "name": "a",
                    "result": "closed",
                    "at": "T",
                    "resume": "r",
                }
            ]
        }

    out = c.tick(_settings(), reap=reap)
    assert asked == [["f1", "f2"]]
    assert out["proposal"]["command"] == "crowsnest close --all-homes -- f2"
    state = json.loads(c.state.read_text())
    assert state["closed"] == [
        {"at": "T", "name": "a", "session_id": "f1", "resume": "r"}
    ]


def test_report_mode_closes_nothing(tmp_path):
    c = Clock(tmp_path)
    c.found = {
        "finished": ["f1"],
        "review": [],
        "archivable": [],
        "plan": _plan(("f1", "a", 30)),
    }
    out = c.tick(_settings())  # no reap given: report mode
    assert "reap" not in out
    assert out["proposal"]["command"] == "crowsnest close --all-homes -- f1"


def test_the_causes_are_read_once_per_disk_crossing(tmp_path):
    c = Clock(tmp_path)
    calls = []

    def causes_of(got):
        calls.append(1)
        return {"largest": [{"path": "/x/big", "gb": 40.0}], "snapshots": 3}

    c.got = _reading(disk={"free_gb": 60.0, "free_percent": 1.5})
    c.tick(_settings(), causes_of=causes_of)
    c.tick(_settings(), causes_of=causes_of)
    assert calls == [1]
    assert json.loads(c.state.read_text())["causes"]["snapshots"] == 3
    c.got = _reading()
    c.tick(_settings(), causes_of=causes_of)
    assert "causes" not in json.loads(c.state.read_text())


def test_the_page_is_static_and_escapes_what_it_shows(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(
        claude={
            "sessions": 1,
            "cpu_share": 10.0,
            "rss_share": 5.0,
            "by_memory": [
                {
                    "name": "<b>x</b>",
                    "status": "idle",
                    "rss_mb": 500,
                    "cpu": 1,
                    "processes": 2,
                }
            ],
            "by_cpu": [],
            "unregistered": [],
        }
    )
    c.tick(_settings())
    page = resources.render(json.loads(c.state.read_text()), host="box")
    assert "<script" not in page and "http" not in page.replace("http-equiv", "")
    assert "&lt;b&gt;x&lt;/b&gt;" in page
    assert "Resource guard · box" in page


# --------------------------------------------------------------------------------------
# Readers


PS = """\
    1     0   100  0.0 3-00:00:00 /sbin/launchd
   10     1 200000 5.0    1:00:00 /Users/a/.local/bin/claude --resume s1
   11    10 50000 20.0      10:00 node /x/mcp-server.js
   12    11  1000  0.0      10:00 /bin/zsh -c pytest
   20     1 300000 1.0 2-00:00:00 /Users/a/.local/bin/claude -p hello
   30     1 400000 60.0      30:00 /Applications/Dropbox.app/Contents/MacOS/Dropbox
"""


def test_the_claude_trees_are_split_by_session_with_the_orphans():
    procs = resources.parse_ps(PS)
    session = SimpleNamespace(pid=10, label="parser", session_id="s1", status="idle")
    got = resources.claude_usage(procs, [session])
    assert got["sessions"] == 1
    (row,) = got["by_memory"]
    assert (row["name"], row["processes"], row["cpu"]) == ("parser", 3, 25.0)
    assert row["rss_mb"] == round((200000 + 50000 + 1000) / 1024)
    (stray,) = got["unregistered"]
    assert stray["pid"] == 20 and stray["orphan"] is True and stray["age_hours"] == 48.0
    assert got["orphans"] == [stray]
    top = resources.top_processes(procs, top=1)
    assert top["by_cpu"][0]["program"] == "Dropbox"


def test_the_disk_reads_both_free_figures():
    usage = SimpleNamespace(total=4000 * resources.GB, used=0, free=67 * resources.GB)
    got = resources.disk_figure(
        "/d", usage=lambda p: usage, important=lambda p: 204 * resources.GB
    )
    assert (got["free_gb"], got["free_with_purgeable_gb"], got["purgeable_gb"]) == (
        67.0,
        204.0,
        137.0,
    )
    off_mac = resources.disk_figure("/d", usage=lambda p: usage, important=lambda p: None)
    assert off_mac["free_with_purgeable_gb"] is None


def test_a_reading_never_raises():
    def boom(*_, **__):
        raise RuntimeError("no")

    got = resources.reading(ps=boom, load=boom, memory=boom, disk=boom, bin_list=boom)
    assert "error" in got["load"] and "error" in got["disk"]
    assert got["claude"]["sessions"] == 0


# --------------------------------------------------------------------------------------
# The tick and the surfaces


def test_with_resources_off_a_tick_is_what_it_was(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [])
    monkeypatch.setattr(guard, "oom_pass", lambda **kw: {"set": [], "errors": []})
    monkeypatch.setattr(guard, "reap", lambda **kw: {"plan": [], "closed": []})
    out = guard.tick(settings=GuardSettings())
    assert "resources" not in out and "reap" in out


def test_with_resources_on_the_reaper_runs_only_in_the_close_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [])
    monkeypatch.setattr(guard, "oom_pass", lambda **kw: {"set": [], "errors": []})

    def no_reap(**kw):
        raise AssertionError("the every-tick reaper ran")

    monkeypatch.setattr(guard, "reap", no_reap)
    monkeypatch.setattr(
        guard,
        "finished",
        lambda **kw: {"finished": [], "review": [], "archivable": [], "plan": []},
    )
    monkeypatch.setattr(resources, "reading", lambda **kw: _reading())
    out = guard.tick(settings=GuardSettings(resources=True))
    assert out["resources"]["crossed"] == {}
    assert "reap" not in out
    assert (guard.data_dir() / "guard" / guard.RESOURCES_PAGE).is_file()


def test_the_report_renders_and_sends(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [])
    sent = []
    out = tools.guard_report(
        to="box:/srv/guard.html",
        publisher=lambda page, to: sent.append((page, to)) or to,
        read=lambda **kw: _reading(load={"5m": 61.0, "per_core": 6.1}),
    )
    assert sent and sent[0][1] == "box:/srv/guard.html"
    assert "load" in out["crossed"]
    assert "Resource guard" in Path(out["path"]).read_text()


def test_the_report_reads_the_queues_of_the_config_it_was_given(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [])
    given = []
    monkeypatch.setattr(
        resources, "reading", lambda **kw: given.append(kw.get("config")) or _reading()
    )
    path = tmp_path / "config.toml"
    path.write_text("[guard]\n")
    tools.guard_report(config=path)
    assert given == [path]


def test_the_config_reads_the_resource_keys(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[guard]\nresources = true\nload_per_core_above = 3\nbin_above_gb = 50\n"
        'scratch_roots = ["~/x"]\nbin_keep_days = 30\nbin_stale_hours = 12\n'
    )
    got = guard_settings(path=path)
    assert (got.resources, got.load_per_core_above, got.bin_above_gb) == (True, 3, 50)
    assert got.scratch_roots == ("~/x",) and got.bin_keep_days == 30
    assert got.bin_stale_hours == 12
    path.write_text("[guard]\ndisk_free_below_percent = 120\n")
    with pytest.raises(ValueError, match="disk_free_below_percent"):
        guard_settings(path=path)
    path.write_text('[guard]\nresources = "yes"\n')
    with pytest.raises(ValueError, match="resources must be true or false"):
        guard_settings(path=path)


def test_with_resources_off_the_pressure_check_runs_as_before(monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [])
    monkeypatch.setattr(guard, "oom_pass", lambda **kw: {"set": [], "errors": []})
    monkeypatch.setattr(guard, "reap", lambda **kw: {"plan": [], "closed": [], **kw})
    seen = {}
    monkeypatch.setattr(
        guard, "_pressure", lambda settings, **kw: seen.update(kw) or {"strained": None}
    )
    out = guard.tick(settings=GuardSettings(pressure_below_percent=10, reap="report"))
    assert out["pressure"] == {"strained": None}
    assert seen["reaped"] is out["reap"]
    assert out["reap"]["apply"] is False


def test_apply_mode_hands_the_reaper_fresh_sessions_of_the_finished_ids(monkeypatch):
    first = [
        SimpleNamespace(session_id="f1", pid=1),
        SimpleNamespace(session_id="x", pid=2),
    ]
    later = [SimpleNamespace(session_id="f1", pid=1, status="idle")]
    reads = iter([first, later])
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: next(reads))
    monkeypatch.setattr(guard, "oom_pass", lambda **kw: {"set": [], "errors": []})
    monkeypatch.setattr(
        guard,
        "finished",
        lambda **kw: {"finished": ["f1"], "review": [], "archivable": [], "plan": []},
    )
    asked = {}

    def reap(**kw):
        asked.update(kw)
        return {"closed": [], "plan": []}

    monkeypatch.setattr(guard, "reap", reap)
    monkeypatch.setattr(resources, "reading", lambda **kw: _reading())
    guard.tick(settings=GuardSettings(resources=True, reap="apply"))
    assert asked["apply"] is True and asked["why"] == "resources"
    assert asked["sessions"] == later


def test_reap_off_runs_no_close_pass(monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [])
    monkeypatch.setattr(guard, "oom_pass", lambda **kw: {"set": [], "errors": []})

    def no_pass(**kw):
        raise AssertionError("the close pass ran")

    monkeypatch.setattr(guard, "finished", no_pass)
    monkeypatch.setattr(resources, "reading", lambda **kw: _reading())
    guard.tick(settings=GuardSettings(resources=True, reap="off"))


def test_a_folder_destination_gets_the_guard_page_name(monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [])
    sent = []
    tools.guard_report(
        to="box:/srv/pages/",
        publisher=lambda page, to: sent.append(to) or to,
        read=lambda **kw: _reading(),
    )
    assert sent == ["box:/srv/pages/guard.html"]


def _queue(name, *, stopped, state="waiting"):
    return {
        "name": name,
        "kind": "lander",
        "stopped": stopped,
        "state": state,
        "last_tick": "2026-12-09T08:00:00+00:00",
        "interval_s": 900,
    }


def test_a_lander_that_stopped_ticking_is_pushed_once_and_shown(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(
        queues=[
            _queue("lander-o-app", stopped=True),
            _queue("cadence-deploy", stopped=True, state="off"),
        ]
    )
    out = c.tick(_settings())
    assert list(out["crossed"]) == ["queues"]
    assert "lander-o-app" in out["crossed"]["queues"]
    assert "cadence-deploy" not in out["crossed"]["queues"]
    for _ in range(5):
        c.tick(_settings())
    assert len(c.pushes) == 1
    page = resources.render(json.loads(c.state.read_text()))
    assert "Landers and cadences" in page and "1 stopped" in page
    c.got = _reading(queues=[_queue("lander-o-app", stopped=False)])
    assert "queues" not in c.tick(_settings())["crossed"]


def test_watch_queues_off_never_alerts_on_a_queue(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading(queues=[_queue("lander-o-app", stopped=True)])
    assert c.tick(_settings(watch_queues=False))["crossed"] == {}


def test_a_lander_this_box_no_longer_carries_is_not_its_stalled_queue(tmp_path):
    """#659: a lander moved to another box leaves its last status here, read as stopped."""
    from datetime import datetime

    from crowsnest import queues

    folder = tmp_path / "queues"
    old = "2026-12-01T08:00:00+00:00"
    for repo in ("me/moved", "me/kept"):
        queues.write_status(
            f"lander-{repo.replace('/', '-')}",
            {"kind": "lander", "repo": repo, "state": "waiting", "interval_s": 60},
            queues_dir=folder,
            now=datetime.fromisoformat(old),
        )
    queues.write_status(
        "cadence-deploy",
        {"kind": "cadence", "state": "waiting", "interval_s": 60},
        queues_dir=folder,
        now=datetime.fromisoformat(old),
    )

    def read():
        return queues.read_all(queues_dir=folder)

    got = resources.dflt_queues(read=read, local_repos=lambda: ["Me/Kept"])
    assert [d["name"] for d in got] == ["cadence-deploy", "lander-me-kept"]
    assert all(d["stopped"] for d in got)
    c = Clock(tmp_path)
    c.got = _reading(queues=got)
    crossed = c.tick(_settings())["crossed"]["queues"]
    assert "lander-me-kept" in crossed and "lander-me-moved" not in crossed

    def unreadable():
        raise ValueError("[lander] must be a table")

    # a config it cannot read hides nothing: a stall must not go unseen
    assert len(resources.dflt_queues(read=read, local_repos=unreadable)) == 3


def test_the_guards_tick_reads_the_queues_with_the_config_it_was_given(
    tmp_path, monkeypatch
):
    """#683: ``guard tick --config F`` must not judge the landers by the default file."""
    from crowsnest import guard, queues, resources

    given, dflt = tmp_path / "given.toml", tmp_path / "dflt.toml"
    given.write_text('[lander."me/app"]\ncheckout = "/x"\n')
    dflt.write_text("")
    monkeypatch.setenv("CROWSNEST_CONFIG", str(dflt))
    status = {"name": "lander-me-app", "kind": "lander", "repo": "me/app"}
    monkeypatch.setattr(queues, "read_all", lambda *a, **k: [dict(status)])
    seen = {}

    def check(settings, *, read, **_):
        seen["queues"] = read(sessions=(), settings=settings, now=None)["queues"]
        return {}

    monkeypatch.setattr(resources, "check", check)
    guard._resources(_settings(), sessions=[], home=None, config=given)
    assert [q["name"] for q in seen["queues"]] == ["lander-me-app"]
    guard._resources(_settings(), sessions=[], home=None, config=dflt)
    assert seen["queues"] == []


@pytest.mark.parametrize(
    "toml, kept",
    [
        ('[lander."ME/Kept"]\ncheckout = "/x"\n', ["lander-me-kept"]),
        # a broken entry is still a lander this box means to carry: its stall shows
        ('[lander]\n"me/kept" = "x"\n', ["lander-me-kept"]),
        ("[lander\n", ["lander-me-kept", "lander-me-moved"]),  # unreadable: keep all
        ("", []),
    ],
)
def test_the_config_file_decides_which_landers_this_box_carries(
    tmp_path, monkeypatch, toml, kept
):
    config = tmp_path / "config.toml"
    config.write_text(toml)
    monkeypatch.setenv("CROWSNEST_CONFIG", str(config))
    docs = [
        {"name": "lander-me-kept", "kind": "lander", "repo": "me/kept", "stopped": True},
        {
            "name": "lander-me-moved",
            "kind": "lander",
            "repo": "me/moved",
            "stopped": True,
        },
    ]
    got = resources.dflt_queues(read=lambda: [dict(d) for d in docs])
    assert [d["name"] for d in got] == kept
    # a config file that is not there says nothing: every queue is kept
    config.unlink()
    got = resources.dflt_queues(read=lambda: [dict(d) for d in docs])
    assert [d["name"] for d in got] == ["lander-me-kept", "lander-me-moved"]


def test_the_report_names_the_biggest_writers_and_the_free_space_change(tmp_path):
    c = Clock(tmp_path)
    GBs = resources.GB

    def at(free, swap, **counts):
        c.got = _reading(disk={"free_gb": free, "free_percent": 40.0, "swap_gb": swap})
        c.got["writes"] = {
            "counters": {
                str(pid): [1, n * GBs, name]
                for pid, (name, n) in enumerate(counts.items(), start=1)
            }
        }

    at(900.0, 10.0, vm=1, sync=2)
    assert c.tick(_settings())["reading"]["writes"]["since_last"] == []
    c.now += 300
    at(890.0, 13.0, vm=6, sync=3)
    w = c.tick(_settings())["reading"]["writes"]
    assert w["since_last"] == [
        {"program": "vm", "gb": 5.0},
        {"program": "sync", "gb": 1.0},
    ]
    c.now += 300
    at(880.0, 14.0, vm=8, sync=3)
    w = c.tick(_settings())["reading"]["writes"]
    assert w["window"][0] == {"program": "vm", "gb": 7.0}
    assert (w["free_change_gb"], w["swap_change_gb"]) == (-20.0, 4.0)
    page = resources.render(json.loads(c.state.read_text()))
    assert "Biggest writers" in page and "free space -20 GB" in page
    c.now += 4 * HOUR  # past the window: the history starts again
    at(870.0, 14.0, vm=8, sync=3)
    w = c.tick(_settings())["reading"]["writes"]
    assert w["window"] == [] and w["free_change_gb"] is None


def test_a_disk_push_names_the_writers(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading()
    c.got["writes"] = {"counters": {"1": [1, 0, "vm"]}}
    c.tick(_settings())
    c.now += 300
    c.got = _reading(disk={"free_gb": 60.0, "free_percent": 1.5})
    c.got["writes"] = {"counters": {"1": [1, 30 * resources.GB, "vm"]}}
    c.tick(_settings())
    assert "written most: vm 30 GB" in c.pushes[-1][1]


def test_a_writes_reading_that_failed_is_shown_not_raised(tmp_path):
    c = Clock(tmp_path)
    c.got = _reading()
    c.got["writes"] = {"error": "writes: OSError: no"}
    out = c.tick(_settings())
    assert out["reading"]["writes"] == {"error": "writes: OSError: no"}
    assert "writes: OSError" in resources.render(json.loads(c.state.read_text()))


# --------------------------------------------------------------------------------------
# A memory hog outside Claude (#646)


def test_the_largest_processes_outside_every_claude_tree_are_named():
    procs = resources.parse_ps(PS)
    session = SimpleNamespace(pid=10, label="parser", session_id="s1", status="idle")
    got = resources.outside_claude(
        procs, [session], unit_of=lambda pid: f"unit-{pid}", top=2
    )
    # Dropbox is outside; the session's tree (10, 11, 12) and the stray claude -p are not.
    assert [(r["pid"], r["program"], r["unit"]) for r in got] == [
        (30, "Dropbox", "unit-30"),
        (1, "launchd", "unit-1"),
    ]


def test_a_memory_push_names_the_largest_process_outside_claude(tmp_path):
    c = Clock(tmp_path)
    hog = [
        {
            "pid": 4242,
            "program": "python big.py",
            "rss_mb": 29389,
            "unit": "session-5.scope",
        }
    ]
    c.got = _reading(memory={"available_percent": 3.0}, outside=hog)
    c.tick(_settings(pressure_below_percent=10))
    (title, body) = c.pushes[0]
    assert (
        "Largest outside Claude: python big.py 28.7 GB (pid 4242, session-5.scope)"
        in body
    )
    page = resources.render(json.loads(c.state.read_text()), host="box")
    assert "Largest outside Claude" in page and "session-5.scope" in page


def test_a_load_push_alone_does_not_name_the_memory_hog(tmp_path):
    c = Clock(tmp_path)
    hog = [{"pid": 4242, "program": "python big.py", "rss_mb": 29389, "unit": ""}]
    c.got = _reading(load={"5m": 61.0, "per_core": 6.1}, outside=hog)
    c.tick(_settings())
    assert "outside Claude" not in c.pushes[0][1]


def test_login_unit_is_the_last_part_of_the_cgroup_path(tmp_path, monkeypatch):
    import os

    if not os.path.exists(f"/proc/{os.getpid()}/cgroup"):
        assert resources.login_unit(os.getpid()) == ""
        return
    assert "/" not in resources.login_unit(os.getpid())
    assert resources.login_unit(2**31 - 1) == ""  # no such process
