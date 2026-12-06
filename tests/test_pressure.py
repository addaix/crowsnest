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
    assert out["proposed"] == "crowsnest close -- old mid new"
    assert out["notified"] and len(sent) == 1
    title, body = sent[0]
    assert "3 finished" in title and body.endswith("crowsnest close -- old mid new")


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


def test_strain_with_nothing_finished_pushes_nothing_and_does_not_cool(tmp_path):
    out, sent = _check(tmp_path, TIGHT, _found())
    assert out["proposed"] == "" and not sent
    assert not (tmp_path / "pressure.json").exists()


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
        if name == "ps.memory" or name.startswith("ps"):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_ps)
    monkeypatch.setattr(
        guard, "meminfo", lambda: {"MemTotal": 100, "MemAvailable": 7, "SwapFree": 0}
    )
    got = pressure.dflt_read()
    assert got["source"] == "meminfo" and got["available_percent"] == 7.0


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
