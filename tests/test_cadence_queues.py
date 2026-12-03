"""Queue status files (#201) and the coalescing cadence behind batched deploys (#304)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from crowsnest import cadence
from crowsnest.config import CadenceSettings
from crowsnest.queues import line, read_all, write_status

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)


def test_a_status_written_is_read_back_and_goes_stale_after_three_intervals(tmp_path):
    write_status(
        "lander-o-app",
        {"running": True, "interval_s": 600, "state": "idle"},
        queues_dir=tmp_path,
        now=T0,
    )
    (doc,) = read_all(queues_dir=tmp_path, now=T0 + timedelta(minutes=29))
    assert doc["name"] == "lander-o-app" and not doc["stopped"]
    (doc,) = read_all("lander-o-app", queues_dir=tmp_path, now=T0 + timedelta(minutes=31))
    assert doc["stopped"] and line(doc).startswith("lander-o-app: STOPPED")
    (tmp_path / "broken.json").write_text("[not an object")
    assert [d["name"] for d in read_all(queues_dir=tmp_path, now=T0)] == ["lander-o-app"]
    assert read_all("other", queues_dir=tmp_path) == []


S = CadenceSettings(
    command="deploy --app {item}", command_all="deploy", window_minutes=30.0
)


class Runner:
    def __init__(self, codes=()):
        self.ran: list[str] = []
        self.codes = list(codes)

    def __call__(self, command, *, env, timeout, log):
        self.ran.append(command)
        return self.codes.pop(0) if self.codes else 0


def tick(tmp_path, runner, now, **kw):
    return cadence.tick(
        "deploy",
        settings=S,
        runner=runner,
        now=now,
        state_dir=tmp_path / "c",
        queues_dir=tmp_path / "q",
        **kw,
    )


def req(tmp_path, items, now):
    return cadence.request(
        "deploy", items, by="lane", settings=S, now=now, state_dir=tmp_path / "c"
    )


def test_off_refuses_requests_so_the_requester_runs_its_own_command(tmp_path):
    out = req(tmp_path, ["app"], T0)
    assert not out["accepted"] and "off" in out["why"]
    assert tick(tmp_path, Runner(), T0)["state"] == "off"


def test_requests_in_one_window_run_one_command_for_all_of_them(tmp_path):
    cadence.switch("deploy", True, state_dir=tmp_path / "c")
    assert req(tmp_path, ["a"], T0)["accepted"]
    run = Runner()
    assert tick(tmp_path, run, T0)["state"] == "ran" and run.ran == ["deploy --app a"]
    # three more within the window: they wait, then go as one full run
    for minute, app in ((2, "b"), (5, "c"), (9, "b")):
        out = req(tmp_path, [app], T0 + timedelta(minutes=minute))
        assert out["accepted"] and out["due"] == (T0 + timedelta(minutes=30)).isoformat()
    assert tick(tmp_path, run, T0 + timedelta(minutes=10))["state"] == "waiting"
    out = tick(tmp_path, run, T0 + timedelta(minutes=31))
    assert out["state"] == "ran" and out["requests"] == 3 and run.ran[-1] == "deploy"
    assert tick(tmp_path, run, T0 + timedelta(minutes=70))["state"] == "idle"
    (doc,) = read_all(
        "cadence-deploy", queues_dir=tmp_path / "q", now=T0 + timedelta(minutes=70)
    )
    assert doc["counts"] == {"pending": 0, "runs_today": 2}


def test_a_failed_run_is_not_repeated_until_a_new_request_or_now(tmp_path):
    cadence.switch("deploy", True, state_dir=tmp_path / "c")
    req(tmp_path, ["a"], T0)
    run = Runner(codes=[1])
    assert tick(tmp_path, run, T0)["state"] == "failed"
    assert tick(tmp_path, run, T0 + timedelta(hours=2))["state"] == "failed"
    assert len(run.ran) == 1
    req(tmp_path, ["a"], T0 + timedelta(hours=3))
    out = tick(tmp_path, run, T0 + timedelta(hours=3))
    assert out["state"] == "ran" and len(run.ran) == 2
    assert cadence.pending("deploy", state_dir=tmp_path / "c") == []


def test_now_runs_whatever_the_window_and_off_reports_what_was_pending(tmp_path):
    cadence.switch("deploy", True, state_dir=tmp_path / "c")
    req(tmp_path, ["a"], T0)
    run = Runner()
    tick(tmp_path, run, T0)
    req(tmp_path, ["*"], T0 + timedelta(minutes=1))
    assert cadence.switch("deploy", False, state_dir=tmp_path / "c")["pending"] == 1
    cadence.switch("deploy", True, state_dir=tmp_path / "c")
    out = tick(tmp_path, run, T0 + timedelta(minutes=2), now_please=True)
    assert out["state"] == "ran" and run.ran[-1] == "deploy"
