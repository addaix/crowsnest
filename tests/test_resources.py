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
        got[key] = {**got[key], **value}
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
            **kw,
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


def test_a_new_crossing_runs_the_pass_unless_one_just_ran(tmp_path):
    c = Clock(tmp_path)
    c.tick(_settings())
    assert c.passes == 1
    c.got = _reading(memory={"available_percent": 5.0})
    c.tick(_settings(pressure_below_percent=10))  # 5 minutes after a pass
    assert c.passes == 1
    c.got = _reading()
    c.tick(_settings(pressure_below_percent=10))
    c.now += 2 * HOUR
    c.got = _reading(memory={"available_percent": 5.0})
    c.tick(_settings(pressure_below_percent=10))
    assert c.passes == 2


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


def test_the_proposal_closes_quiet_old_sessions_and_empties_the_bin(tmp_path):
    c = Clock(tmp_path)
    c.found = {
        "finished": ["done1"],
        "review": ["old", "fresh"],
        "archivable": ["arch"],
        "plan": _plan(
            ("done1", "a", 30), ("old", "b", 100), ("fresh", "c", 30), ("arch", "d", 2)
        ),
    }
    c.got = _reading(bin={"gb": 79.0, "older_gb": 60.0})
    out = c.tick(_settings())
    command = out["proposal"]["command"]
    assert command == (
        "crowsnest close -- old done1; crowsnest close --archivable -- arch; "
        "agent-trash empty --older-than 7 --yes"
    )
    assert [e["session_id"] for e in out["proposal"]["sessions"]] == ["old", "done1"]
    assert "agent-trash empty" in c.pushes[0][1]


def test_the_bin_is_proposed_only_when_it_or_the_disk_crossed(tmp_path):
    s = _settings()
    calm = resources.proposal(None, _reading(), s)
    assert calm["command"] == ""
    short = resources.proposal(
        None, _reading(disk={"free_gb": 9.0, "free_percent": 1.0}), s
    )
    assert short["command"] == "agent-trash empty --older-than 7 --yes"
    nothing_old = resources.proposal(None, _reading(bin={"gb": 79.0, "older_gb": 0.0}), s)
    assert nothing_old["command"] == ""
    everything = resources.proposal(
        None, _reading(bin={"gb": 79.0}), _settings(bin_keep_days=0)
    )
    assert everything["command"] == "agent-trash empty --yes"


def test_the_bin_part_follows_the_figures_between_passes(tmp_path):
    c = Clock(tmp_path)
    c.found = {
        "finished": [],
        "review": ["old"],
        "archivable": [],
        "plan": _plan(("old", "b", 100)),
    }
    c.tick(_settings())
    c.got = _reading(bin={"gb": 79.0, "older_gb": 60.0})
    out = c.tick(_settings())
    assert c.passes == 1
    assert out["proposal"]["command"] == (
        "crowsnest close -- old; agent-trash empty --older-than 7 --yes"
    )
    c.got = _reading()
    assert c.tick(_settings())["proposal"]["command"] == "crowsnest close -- old"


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
    assert out["proposal"]["command"] == "crowsnest close -- f2"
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
    assert out["proposal"]["command"] == "crowsnest close -- f1"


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
    monkeypatch.setattr(guard.os, "nice", lambda n: 0)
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


def test_the_config_reads_the_resource_keys(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[guard]\nresources = true\nload_per_core_above = 3\nbin_above_gb = 50\n"
        'scratch_roots = ["~/x"]\nbin_keep_days = 30\n'
    )
    got = guard_settings(path=path)
    assert (got.resources, got.load_per_core_above, got.bin_above_gb) == (True, 3, 50)
    assert got.scratch_roots == ("~/x",) and got.bin_keep_days == 30
    path.write_text("[guard]\ndisk_free_below_percent = 120\n")
    with pytest.raises(ValueError, match="disk_free_below_percent"):
        guard_settings(path=path)
    path.write_text('[guard]\nresources = "yes"\n')
    with pytest.raises(ValueError, match="resources must be true or false"):
        guard_settings(path=path)
