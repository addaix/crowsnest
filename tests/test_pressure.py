"""Memory pressure (#216): a strained machine proposes closing its finished sessions."""

from __future__ import annotations

import builtins

import pytest

from crowsnest import guard, pressure
from crowsnest.config import GuardSettings, guard_settings

TIGHT = {"available_percent": 6.0, "pressure": 2, "swap_used": 0, "total": 1}
EASY = {"available_percent": 70.0, "pressure": 1, "swap_used": 9 * 10**10, "total": 1}


def _found(*ids_idle, archivable=()):
    return {
        "finished": [i for i, _ in ids_idle],
        "archivable": list(archivable),
        "plan": [{"session": {"session_id": i, "idle_hours": h}} for i, h in ids_idle],
    }


def _check(tmp_path, read, found=None, *, now=1_000_000.0, sent=None):
    sent = [] if sent is None else sent

    def notify(title, body):
        sent.append((title, body))
        return True

    out = pressure.check(
        below_percent=10,
        every_hours=6,
        read=lambda: read,
        finished=lambda: found if found is not None else _found(),
        notify=notify,
        state_path=tmp_path / "pressure.json",
        now=now,
    )
    return out, sent


def test_strain_proposes_the_finished_sessions_oldest_idle_first(tmp_path):
    out, sent = _check(tmp_path, TIGHT, _found(("new", 1), ("old", 40), ("mid", 9)))
    assert out["proposed"] == "crowsnest close --all-homes -- old mid new"
    assert out["notified"] and len(sent) == 1
    title, body = sent[0]
    assert "3 finished" in title and body.endswith(
        "crowsnest close --all-homes -- old mid new"
    )


def test_a_second_strain_within_the_period_cools_and_finds_nothing(tmp_path):
    calls = []

    def found():
        calls.append(1)
        return _found(("a", 30))

    first = pressure.check(
        below_percent=10, every_hours=6, read=lambda: TIGHT, finished=found,
        notify=lambda t, b: True, state_path=tmp_path / "p.json", now=0.0,
    )  # fmt: skip
    again = pressure.check(
        below_percent=10, every_hours=6, read=lambda: TIGHT, finished=found,
        notify=lambda t, b: True, state_path=tmp_path / "p.json", now=3600.0,
    )  # fmt: skip
    later = pressure.check(
        below_percent=10, every_hours=6, read=lambda: TIGHT, finished=found,
        notify=lambda t, b: True, state_path=tmp_path / "p.json", now=7 * 3600.0,
    )  # fmt: skip
    assert first["proposed"] and again["cooling"] and later["proposed"]
    assert len(calls) == 2  # finished() is never run while cooling: it reads git


def test_high_swap_alone_is_not_strain(tmp_path):
    out, sent = _check(tmp_path, EASY, _found(("a", 30)))
    assert out["strained"] is None and "proposed" not in out and not sent


def test_strain_with_nothing_finished_pushes_nothing_and_looks_again_in_an_hour(tmp_path):
    out, sent = _check(tmp_path, TIGHT, _found())
    assert out["proposed"] == "" and not sent
    # recorded: a sustained strain does not re-plan every five minutes
    again, _ = _check(tmp_path, TIGHT, _found(("a", 3)), now=1_000_000.0 + 600)
    assert again["cooling"]
    later, sent = _check(
        tmp_path, TIGHT, _found(("a", 3)), now=1_000_000.0 + pressure.RECHECK_HOURS * 3600
    )
    assert later["proposed"] == "crowsnest close --all-homes -- a" and sent


def test_a_failed_push_is_tried_again_soon_not_in_every_hours(tmp_path):
    def run(now, ok):
        return pressure.check(
            below_percent=10, every_hours=6, read=lambda: TIGHT,
            finished=lambda: _found(("a", 3)), notify=lambda t, b: ok,
            state_path=tmp_path / "p.json", now=now,
        )  # fmt: skip

    assert run(0.0, False)["notified"] is False
    assert run(pressure.RECHECK_HOURS * 3600, True)["notified"] is True


def test_a_bad_state_file_or_a_future_time_never_blocks_or_fails(tmp_path):
    path = tmp_path / "pressure.json"
    for text in ("null", "[]", "1", '"x"', "{not json", '{"proposed_at": 1e20}'):
        path.write_text(text)
        out = pressure.check(
            below_percent=10, every_hours=6, read=lambda: TIGHT,
            finished=lambda: _found(("a", 3)), notify=lambda t, b: True,
            state_path=path, now=1000.0,
        )  # fmt: skip
        assert out["proposed"] == "crowsnest close --all-homes -- a", text


def test_an_odd_reading_is_no_strain_and_never_raises(tmp_path):
    for odd in ({"available_percent": "5", "pressure": [2]}, {"pressure": float("nan")}):
        out, sent = _check(tmp_path, odd, _found(("a", 3)))
        assert out["strained"] is None and not sent


def test_a_dataclass_reading_is_read_like_a_mapping():
    import dataclasses

    @dataclasses.dataclass
    class Mem:
        available_percent: float = 4.0
        pressure: int = 1

    assert pressure.reading(read=Mem)["available_percent"] == 4.0


def test_the_push_names_the_sessions(tmp_path):
    found = _found(("a", 3))
    found["plan"][0]["session"]["name"] = "shipper"
    _, sent = _check(tmp_path, TIGHT, found)
    assert "shipper" in sent[0][1]


def test_from_reap_drops_what_the_reaper_closed_this_tick():
    reaped = {
        "plan": [
            {"session": {"session_id": "a", "name": "a"}, "close": True},
            {"session": {"session_id": "b", "name": "b"}, "close": True},
            {"session": {"session_id": "c", "name": "c"}, "close": False},
        ],
        "closed": [
            {"session_id": "a", "result": "closed"},
            {"session_id": "b", "result": "not closed: gone"},
        ],
    }
    assert guard.from_reap(reaped)["finished"] == ["b"]


def test_the_tick_proposes_from_its_own_reap_plan_after_the_reaper(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: [])
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    order = []
    plan = [{"session": {"session_id": "s1", "name": "done-one", "idle_hours": 5},
             "close": True}]  # fmt: skip

    def fake_reap(**k):
        order.append("reap")
        return {"applied": False, "would_close": ["done-one"], "closed": [], "plan": plan}

    monkeypatch.setattr(guard, "reap", fake_reap)
    monkeypatch.setattr(
        guard, "finished", lambda **k: pytest.fail("the reaper's plan is enough")
    )
    monkeypatch.setattr(pressure, "dflt_read", lambda: dict(TIGHT))
    sent = []
    monkeypatch.setattr(guard, "notify", lambda url, t, b, **k: sent.append(url) or True)
    out = guard.tick(
        settings=GuardSettings(
            reap="report", pressure_below_percent=10, notify="https://ntfy.example/t"
        )
    )
    assert order == ["reap"] and list(out)[-1] == "pressure"
    assert out["pressure"]["proposed"] == "crowsnest close --all-homes -- s1"
    assert sent == ["https://ntfy.example/t"]


def test_archivable_sessions_are_left_to_their_own_line(tmp_path):
    out, _ = _check(tmp_path, TIGHT, _found(("a", 3), ("b", 5), archivable=["b"]))
    assert out["sessions"] == ["a"]


def test_an_unreadable_machine_or_finished_never_fails_the_tick(tmp_path):
    def boom():
        raise OSError("no sysctl")

    got = pressure.check(
        below_percent=10, every_hours=6, read=boom, finished=dict,
        notify=None, state_path=tmp_path / "p.json",
    )  # fmt: skip
    assert got["strained"] is None and "OSError" in got["reading"]["error"]

    def broken():
        raise RuntimeError("git timed out")

    got = pressure.check(
        below_percent=10, every_hours=6, read=lambda: TIGHT, finished=broken,
        notify=None, state_path=tmp_path / "p.json",
    )  # fmt: skip
    assert "git timed out" in got["error"] and "proposed" not in got


def test_without_ps_linux_reads_proc_meminfo(monkeypatch):
    real = builtins.__import__

    def no_ps(name, *args, **kwargs):
        if name == "ps" or name.startswith("ps."):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_ps)
    monkeypatch.setattr(
        guard, "meminfo", lambda: {"MemTotal": 100, "MemAvailable": 7, "SwapFree": 0}
    )
    got = pressure.dflt_read(sysctl=lambda: "")
    assert got["source"] == "meminfo" and got["available_percent"] == 7.0
    assert "unavailable" not in got
    monkeypatch.setattr(guard, "meminfo", dict)  # a Mac: no /proc/meminfo
    assert "crowsnest[memory]" in pressure.dflt_read(sysctl=lambda: "")["unavailable"]


def test_the_check_is_off_by_default_and_the_tick_is_unchanged(tmp_path, monkeypatch):
    assert GuardSettings().pressure_below_percent == 0
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: [])
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    called = []
    monkeypatch.setattr(guard, "_pressure", lambda *a, **k: called.append(1) or {})
    out = guard.tick(settings=GuardSettings(reap="off"))
    assert "pressure" not in out and not called
    out = guard.tick(settings=GuardSettings(reap="off", pressure_below_percent=10))
    assert "pressure" in out and called == [1]


def test_the_settings_are_read_and_checked(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("[guard]\npressure_below_percent = 12.5\npressure_every_hours = 2\n")
    got = guard_settings(path=cfg)
    assert got.pressure_below_percent == 12.5 and got.pressure_every_hours == 2
    for bad in ("pressure_below_percent = 150", "pressure_below_percent = -1",
                'pressure_every_hours = "often"', "pressure_every_hours = true"):  # fmt: skip
        cfg.write_text(f"[guard]\n{bad}\n")
        with pytest.raises(ValueError, match="pressure_"):
            guard_settings(path=cfg)


def _without_ps(monkeypatch):
    real = builtins.__import__

    def no_ps(name, *args, **kwargs):
        if name == "ps" or name.startswith("ps."):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_ps)
    monkeypatch.setattr(guard, "meminfo", lambda *a, **k: {})  # a Mac: no /proc/meminfo


def test_a_mac_without_the_extra_reads_the_free_percentage_from_sysctl(monkeypatch):
    _without_ps(monkeypatch)
    got = pressure.dflt_read(sysctl=lambda: "37\n17179869184\n")
    assert got["source"] == "sysctl" and got["available_percent"] == 37.0
    assert got["total"] == 17179869184 and "unavailable" not in got


@pytest.mark.parametrize("text", ["", "x\ny", "150\n17179869184", "5", "1\n2\n3"])
def test_a_sysctl_answer_that_is_not_two_sane_numbers_is_no_figure(monkeypatch, text):
    _without_ps(monkeypatch)
    got = pressure.dflt_read(sysctl=lambda: text)
    assert got["available_percent"] is None and "crowsnest[memory]" in got["unavailable"]


def test_sysctl_is_not_run_off_macos_or_when_it_fails(monkeypatch):
    monkeypatch.setattr(pressure.sys, "platform", "linux")
    assert pressure._run_sysctl() == ""
    monkeypatch.setattr(pressure.sys, "platform", "darwin")

    def boom(*a, **k):
        raise OSError("no sysctl")

    monkeypatch.setattr(pressure.subprocess, "run", boom)
    assert pressure._run_sysctl() == ""


def test_the_spawn_gate_refuses_on_a_mac_with_only_sysctl(monkeypatch):
    _without_ps(monkeypatch)
    real = (
        guard.memory_now.func if hasattr(guard.memory_now, "func") else guard.memory_now
    )
    got = real(
        path="/nonexistent",
        read=lambda: pressure.dflt_read(sysctl=lambda: "2\n17179869184"),
    )
    assert got["MemAvailable"] == int(17179869184 * 0.02)


def _with_archive(found, ids):
    return {
        **found,
        "archive_command": "crowsnest close --archivable -- " + " ".join(ids),
    }


def test_strain_also_proposes_the_archive_line_for_sessions_that_said_so(tmp_path):
    found = _with_archive(_found(("a", 3), ("b", 5), archivable=["b"]), ["b"])
    out, sent = _check(tmp_path, TIGHT, found)
    assert out["proposed"] == "crowsnest close --all-homes -- a"
    assert out["archive"] == "crowsnest close --archivable -- b"
    assert out["archivable"] == ["b"]
    title, body = sent[0]
    assert "2 finished" in title
    assert "crowsnest close --archivable -- b" in body and body.endswith(
        "crowsnest close --all-homes -- a"
    )


def test_only_archivable_sessions_still_make_a_proposal(tmp_path):
    found = _with_archive(_found(("b", 5), archivable=["b"]), ["b"])
    out, sent = _check(tmp_path, TIGHT, found)
    assert out["proposed"] == "" and out["archive"] == "crowsnest close --archivable -- b"
    assert len(sent) == 1 and "1 finished" in sent[0][0]


def test_an_archive_line_without_archivable_sessions_is_not_proposed(tmp_path):
    found = {**_found(), "archive_command": "crowsnest close --archivable -- stale"}
    out, sent = _check(tmp_path, TIGHT, found)
    assert out["archive"] == "" and sent == []
