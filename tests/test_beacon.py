"""The resource guard's beacon: its figures as beaconry notices, copied where they are read."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

from crowsnest import beacon, resources
from crowsnest.config import GuardSettings, guard_settings

beaconry = pytest.importorskip("beaconry")
beaconry_tools = pytest.importorskip("beaconry.tools")

GB = 1_000_000_000

CALM = {
    "load": {"1m": 2.0, "5m": 2.0, "15m": 2.0, "cores": 10, "per_core": 0.2},
    "memory": {"available_percent": 84.0, "pressure": 1, "swap_used": 2 * GB},
    "disk": {"free_gb": 900.0, "free_percent": 40.0},
    "bin": {"items": 0, "gb": 0.0},
    "claude": {},
    "top": {},
}


def _settings(**kw):
    return GuardSettings(resources=True, **kw)


def _got(**over):
    got = json.loads(json.dumps(CALM))
    for key, value in over.items():
        got[key] = {**got[key], **value}
    return got


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("BEACONRY_HOME", str(tmp_path / "beaconry"))
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    monkeypatch.delenv("NTFY_URL", raising=False)
    return tmp_path / "beaconry"


class Copies:
    """A copy that records what it was asked, and fails while ``failing``."""

    def __init__(self):
        self.calls: list[tuple[str, str, str]] = []
        self.failing = False

    def __call__(self, src, dst, collection):
        self.calls.append((src, dst, collection))
        if self.failing:
            raise ValueError("rsync exited 255: connection refused")


def _publish(got, settings, *, last=None, copy=None, to="host:/beaconry/history"):
    return beacon.publish(
        got,
        resources.crossed(got, settings),
        source="mac",
        settings=settings,
        to=to,
        last=last,
        copy=copy,
    )


# ------------------------------------------------------------------ the swap threshold


def test_swap_crosses_only_above_its_threshold():
    got = _got(memory={"swap_used": 13.2 * GB})
    assert "swap" not in resources.crossed(got, _settings())  # 0: off, the default
    assert resources.crossed(got, _settings(swap_above_gb=8))["swap"] == (
        "swap 13.2 GB used (> 8 GB)"
    )
    assert "swap" not in resources.crossed(got, _settings(swap_above_gb=14))


def test_a_swap_crossing_is_pushed_once_like_the_others(tmp_path):
    pushes = []
    got = _got(memory={"swap_used": 13.2 * GB})
    for n in range(3):
        resources.check(
            _settings(swap_above_gb=8),
            read=lambda **_: json.loads(json.dumps(got)),
            notify=lambda title, body: pushes.append(title) or True,
            state_path=tmp_path / "state.json",
            now=1_000_000.0 + n * 300,
        )
    assert pushes == ["swap 13.2 GB used (> 8 GB)"]


# ------------------------------------------------------------------ the checks


def test_each_figure_fails_exactly_when_the_guard_crossed_it():
    s = _settings(swap_above_gb=8, disk_free_below_percent=5)
    got = _got(
        memory={"swap_used": 13.2 * GB}, disk={"free_gb": 40.0, "free_percent": 1.0}
    )
    checks = {c["key"]: c for c in beacon.checks_of(got, resources.crossed(got, s), s)}
    assert {k: c["status"] for k, c in checks.items()} == {
        "memory": "ok",
        "swap": "warn",
        "disk": "warn",
    }
    assert checks["swap"]["detail"] == "swap 13.2 GB used (> 8 GB)"
    assert checks["swap"]["remedy"] and not checks["memory"]["remedy"]
    for c in checks.values():
        beaconry.Check.from_mapping(c)  # every check is one beaconry accepts


def test_critical_memory_pressure_is_critical():
    s = _settings(pressure_below_percent=10)
    got = _got(memory={"pressure": 4})
    (memory,) = [
        c
        for c in beacon.checks_of(got, resources.crossed(got, s), s)
        if c["key"] == "memory"
    ]
    assert memory["status"] == "crit"


def test_a_figure_that_could_not_be_read_says_so():
    got = _got()
    got["disk"] = {"error": "disk: OSError: no such volume"}
    s = _settings()
    (disk,) = [c for c in beacon.checks_of(got, {}, s) if c["key"] == "disk"]
    assert (disk["status"], disk["value"]) == ("ok", "disk: OSError: no such volume")


# ------------------------------------------------------------------ recording and copying


def test_the_first_tick_records_a_test_notice_and_copies_it(home):
    copies = Copies()
    out = _publish(_got(), _settings(swap_above_gb=8), copy=copies)
    assert out["notice"].startswith("mac/") and "error" not in out
    assert beaconry_tools.show(out["notice"])["kind"] == "test"
    assert copies.calls == [(str(home / "history"), "host:/beaconry/history", "mac")]
    assert out["copied"] is True


def test_a_calm_tick_records_and_copies_nothing_new(home):
    copies = Copies()
    first = _publish(_got(), _settings(swap_above_gb=8), copy=copies)
    again = _publish(_got(), _settings(swap_above_gb=8), last=first, copy=copies)
    assert again["notice"] == "" and len(copies.calls) == 1
    assert "copied" not in again and "unsent" not in again


def test_a_crossing_is_recorded_as_an_alert_and_never_pushed_by_beaconry(home):
    copies = Copies()
    s = _settings(swap_above_gb=8)
    first = _publish(_got(), s, copy=copies)
    out = _publish(_got(memory={"swap_used": 13.2 * GB}), s, last=first, copy=copies)
    notice = beaconry_tools.show(out["notice"])
    assert notice["kind"] == "alert"
    assert [c["key"] for c in notice["checks"]] == ["swap"]
    assert notice["delivery"] == {"ok": True, "channel": beacon.CHANNEL, "error": ""}
    assert len(copies.calls) == 2


def test_a_failed_copy_is_tried_again_next_tick(home):
    copies = Copies()
    copies.failing = True
    s = _settings()
    first = _publish(_got(), s, copy=copies)
    assert "connection refused" in first["error"] and first["unsent"] is True
    still = _publish(_got(), s, last=first, copy=copies)
    assert still["unsent"] is True  # a calm tick still owes the copy
    copies.failing = False
    again = _publish(_got(), s, last=still, copy=copies)
    assert "error" not in again and again["copied"] is True
    assert len(copies.calls) == 3
    calm = _publish(_got(), s, last=again, copy=copies)
    assert len(copies.calls) == 3 and "unsent" not in calm


def test_a_new_destination_gets_the_history_at_once(home):
    copies = Copies()
    s = _settings()
    first = _publish(_got(), s, copy=copies, to="")
    assert copies.calls == []
    _publish(_got(), s, last=first, copy=copies, to="host:/b")
    assert [c[1] for c in copies.calls] == ["host:/b"]


def test_without_a_destination_it_only_records(home):
    copies = Copies()
    out = _publish(_got(), _settings(), copy=copies, to="")
    assert out["notice"] and copies.calls == []


def test_without_beaconry_the_tick_says_how_to_get_it(home, monkeypatch):
    monkeypatch.setitem(sys.modules, "beaconry", None)
    out = _publish(_got(), _settings(), copy=Copies())
    assert "crowsnest[beacon]" in out["error"]


# ------------------------------------------------------------------ in the guard's tick


def test_no_beacon_leaves_the_state_as_it_was(tmp_path):
    out = resources.check(
        _settings(),
        read=lambda **_: _got(),
        state_path=tmp_path / "state.json",
        now=1_000_000.0,
    )
    state = json.loads((tmp_path / "state.json").read_text())
    assert "beacon" not in out and "beacon" not in state


def test_the_beacon_gets_its_last_result_and_a_failing_one_stops_nothing(tmp_path):
    seen = []

    def kept(got, over, *, last):
        seen.append(last)
        return {"copied": "x"}

    def broken(got, over, *, last):
        raise RuntimeError("boom")

    path = tmp_path / "state.json"
    for b in (kept, kept, broken):
        out = resources.check(
            _settings(), read=lambda **_: _got(), beacon=b, state_path=path, now=1e6
        )
    assert seen == [None, {"copied": "x"}]
    assert out["beacon"] == {"copied": "x", "error": "RuntimeError: boom"}
    assert json.loads(path.read_text())["reading"]  # the tick still saved its state


# ------------------------------------------------------------------ settings


@pytest.mark.parametrize(
    ("table", "wrong"),
    [
        ('beacon = "Mac"', "beacon must be"),
        ('beacon = "a/b"', "beacon must be"),
        ('beacon_to = "host:/x"', "needs beacon"),
        ("swap_above_gb = -1", "swap_above_gb must be"),
        ('beacon = "mac"', "needs resources"),
        ('resources = true\nbeacon = "mac"\nbeacon_to = "host:"', "beacon_to must be"),
        ('resources = true\nbeacon = "mac"\nbeacon_to = "rel/dir"', "beacon_to must be"),
        ('resources = true\nbeacon = "mac"\nbeacon_to = "-e sh"', "beacon_to must be"),
    ],
)
def test_bad_beacon_settings_are_refused(tmp_path, table, wrong):
    path = tmp_path / "config.toml"
    path.write_text(f"[guard]\n{table}\n")
    with pytest.raises(ValueError, match=wrong):
        guard_settings(path=path)


def test_beacon_settings_are_read(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[guard]\nresources = true\nbeacon = "mac"\nbeacon_to = "host:/b/history"\n'
        "swap_above_gb = 8\n"
    )
    s = guard_settings(path=path)
    assert (s.beacon, s.beacon_to, s.swap_above_gb) == ("mac", "host:/b/history", 8)


# ------------------------------------------------------------------ the review's cases


def test_sustained_critical_pressure_is_recorded_once_not_every_tick(home):
    """beaconry repeats a critical check every run until acknowledged, and an ack made
    where the notices are read never comes back: every beacon check is needs-action."""
    copies = Copies()
    s = _settings(pressure_below_percent=10)
    last = _publish(_got(), s, copy=copies)
    recorded = []
    for n in range(5):
        last = _publish(_got(memory={"pressure": 4}), s, last=last, copy=copies)
        recorded.append(last["notice"])
    assert len([r for r in recorded if r]) == 1
    assert beaconry_tools.show(recorded[0])["checks"][0]["status"] == "crit"
    assert len(copies.calls) == 2  # the test notice, then the one alert


def test_a_test_notice_left_by_a_failing_tick_is_still_owed(home):
    def broken(*a, **k):
        raise RuntimeError("store full")

    copies = Copies()
    first = beacon.publish(
        _got(),
        {},
        source="mac",
        settings=_settings(),
        to="host:/b",
        tick=broken,
        copy=copies,
    )
    assert first["notice"] and first["unsent"] is True and copies.calls == []
    again = _publish(_got(), _settings(), last=first, copy=copies, to="host:/b")
    assert again["copied"] is True


def test_the_sender_is_a_seam(home):
    sent = []

    def send(notice):
        sent.append(notice.kind)
        return True, ""

    beacon.publish(_got(), {}, source="mac", settings=_settings(), send=send)
    assert sent == ["test"]


def test_a_damaged_beacon_state_stops_nothing(tmp_path, home):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"beacon": ["not", "a", "dict"]}))
    calls = []

    def wired(got, over, *, last):
        calls.append(last)
        return beacon.publish(
            got, over, source="mac", settings=_settings(), last=last, copy=Copies()
        )

    out = resources.check(
        _settings(), read=lambda **_: _got(), beacon=wired, state_path=path, now=1e6
    )
    assert calls == [None] and "error" not in out["beacon"]


def test_the_guard_copies_into_a_local_folder(tmp_path, home, monkeypatch):
    """The wiring the guard tick uses, with the courier's own directory copy."""
    from crowsnest import guard

    far = tmp_path / "far" / "history"
    s = GuardSettings(resources=True, swap_above_gb=8, beacon="mac", beacon_to=str(far))
    got = _got(memory={"swap_used": 13.2 * GB})
    out = guard._beacon(s)(got, resources.crossed(got, s), last=None)
    assert out["copied"] is True
    monkeypatch.setenv("BEACONRY_HOME", str(far.parent))
    kinds = sorted(n["kind"] for n in beaconry_tools.list_notices("mac"))
    assert kinds == ["alert", "test"]


def test_the_rsync_copy_puts_the_source_folder_under_the_destination(home, monkeypatch):
    from crowsnest import courier

    seen = []

    def attempt(argv, **_):
        seen.append(argv)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(courier, "attempt", attempt)
    monkeypatch.setattr(courier.shutil, "which", lambda name: "/usr/bin/" + name)
    out = _publish(_got(), _settings(), to="me@box:/srv/beaconry/history")
    assert out["copied"] is True
    src, dst = seen[0][-2:]
    assert src == f"{home / 'history'}/mac/"  # rsync's own separator, on any OS
    assert dst == "me@box:/srv/beaconry/history/mac/"


def test_the_tick_says_what_the_beacon_did():
    from crowsnest.resources import beacon_line

    assert beacon_line(
        {"beacon": {"source": "mac", "notice": "mac/1", "copied": True}}
    ) == ("Beacon mac: recorded mac/1, copied")


def test_a_memory_remedy_frees_the_machine_not_one_account():
    """#608 review: run by a session, `close --finished` looks only in its own home."""
    for figure in ("memory", "swap"):
        assert "close --finished --all-homes" in beacon.REMEDIES[figure]
