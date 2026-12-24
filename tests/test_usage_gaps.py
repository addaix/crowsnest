"""``crowsnest.usage`` edges the main suite does not reach: an unknown reset, a mixed week,
the probe's subprocess runner, a stream with no reading, and the account-name guess."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime

import pytest

from crowsnest import usage

NOW = datetime(2026, 12, 5, 18, 10, 0)


def _line(pct, *, resets, t="2026-12-05 18:00:00"):
    return json.dumps(
        {
            "t": t,
            "rate_limits": {"seven_day": {"used_percentage": pct, "resets_at": resets}},
        }
    )


def _reading(**kw):
    base = {"profile": "a", "pct": 40.0, "resets_at": None, "t": None, "age_min": None}
    return usage.Reading(**{**base, **kw})


def test_an_unknown_reset_has_no_hours_and_no_headroom():
    r = _reading()
    assert r.hours_to_reset() is None and r.headroom_per_day() is None


def test_hours_and_headroom_when_the_reset_is_known():
    r = _reading(pct=40.0, resets_at=datetime(2026, 12, 7, 18, 0, 0))
    assert r.hours_to_reset(now=NOW) == 47.83
    assert r.headroom_per_day(now=NOW) == round(60 / (47.83 / 24), 1)


def test_a_reading_whose_week_has_reset_claims_no_headroom():
    """90 % of the week before says nothing of the new one: it read as 240 points a day."""
    r = _reading(pct=90.0, resets_at=datetime(2026, 12, 5, 15, 0, 0))
    assert r.hours_to_reset(now=NOW) < 0 and r.headroom_per_day(now=NOW) is None
    assert r.line(now=NOW).endswith(
        "  OUT OF DATE (this reading is of the week before)"
    )


def test_spawn_note_never_sends_work_to_an_account_with_an_old_reading():
    old = _reading(profile="old", pct=90.0, resets_at=datetime(2026, 12, 5, 15, 0, 0))
    here = _reading(profile="here", pct=80.0, resets_at=datetime(2026, 12, 9, 18, 0, 0))
    line, warning = usage.spawn_note(
        [r.to_dict(now=NOW) for r in (old, here)], target="here"
    )
    assert "more headroom" not in line and "old unknown (its week reset " in line
    assert warning.startswith("here is at 80%") and "old" not in warning
    assert usage.spawn_note([old.to_dict(now=NOW)], target="old") == ("", "")


def test_a_reset_under_an_hour_away_counts_as_an_hour():
    r = _reading(pct=76.0, resets_at=datetime(2026, 12, 5, 18, 40, 0))
    assert r.headroom_per_day(now=NOW) == 576.0  # 24 points left over one hour, per day


def test_a_log_line_with_a_bad_time_still_gives_its_reading():
    row = usage.parse_line(
        json.dumps(
            {
                "t": "not a time",
                "rate_limits": {"seven_day": {"used_percentage": 3, "resets_at": 5}},
            }
        )
    )
    assert row["pct"] == 3.0 and row["t"] is None


def test_current_with_no_reset_time_anywhere_takes_the_highest_reading():
    rows = [
        {"pct": p, "resets_at": None, "t": None, "five_hour": None} for p in (10, 30, 20)
    ]
    pct, _suspected, week = usage.current(rows)
    assert pct == 30 and week is None


def test_current_of_nothing_is_an_error():
    with pytest.raises(ValueError, match="no readings"):
        usage.current([])


def test_lines_without_a_time_are_kept_beside_timed_ones(tmp_path):
    (tmp_path / "a.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "rate_limits": {
                            "seven_day": {"used_percentage": 50, "resets_at": 9}
                        }
                    }
                ),
                _line(52, resets=9),
            ]
        )
        + "\n"
    )
    got = usage.read_usage("a", usage_dir_=tmp_path, now=NOW, home=tmp_path)
    assert got.pct == 52


def test_a_log_with_no_weekly_reading_is_an_error(tmp_path):
    (tmp_path / "a.jsonl").write_text(json.dumps({"t": "2026-12-05 18:00:00"}) + "\n")
    with pytest.raises(ValueError, match="no weekly reading"):
        usage.read_usage("a", usage_dir_=tmp_path, now=NOW, home=tmp_path)


def test_read_all_reports_a_profile_it_cannot_read_as_text(tmp_path):
    (tmp_path / "bad.jsonl").write_text("{}\n")
    (tmp_path / "ok.jsonl").write_text(_line(10, resets=9) + "\n")
    got = usage.read_all(usage_dir_=tmp_path, now=NOW, home=tmp_path)
    assert isinstance(got["bad"], str) and got["ok"].pct == 10


def test_the_subprocess_runner_returns_stdout_from_an_empty_directory():
    code = "import os,sys; print(len(os.listdir('.')), sys.argv[1:])"
    out = usage._subprocess_runner(
        [sys.executable, "-c", code, "x"], {**os.environ}, 30.0
    )
    assert out.strip() == "0 ['x']"


@pytest.mark.parametrize(
    "stream",
    [
        "",
        "not json\n",
        json.dumps(
            {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {}}}
        ),
        json.dumps(
            {
                "type": "rate_limit_event",
                "rate_limit_info": {
                    "unifiedWindows": {"seven_day": {"utilization": "x"}}
                },
            }
        ),
    ],
)
def test_a_stream_without_a_usable_seven_day_event_is_an_error(stream):
    with pytest.raises(ValueError, match="no seven_day"):
        usage.parse_probe(stream)


def _event(util, resets):
    return json.dumps(
        {
            "type": "rate_limit_event",
            "rate_limit_info": {
                "unifiedWindows": {
                    "seven_day": {
                        "utilization": util,
                        "resetsAt": resets,
                        "status": "allowed",
                    }
                }
            },
        }
    )


def test_a_probe_records_one_line_and_reads_it_back(tmp_path):
    seen = {}

    def runner(argv, env, timeout):
        seen.update(argv=argv, env=env, timeout=timeout)
        return _event(0.5, 1796688000)

    r = usage.probe("a", usage_dir_=tmp_path, runner=runner, binary="claude", now=NOW)
    assert r.pct == 50.0 and r.source == "probe" and r.age_min == 0
    assert seen["env"]["CROWSNEST_QUIET_HOOKS"] == "1" and seen["argv"][0] == "claude"
    assert (tmp_path / "a.jsonl").read_text().count("\n") == 1
    assert json.loads((tmp_path / "a.json").read_text())["source"] == "probe"


def test_a_probe_with_record_off_writes_nothing(tmp_path):
    r = usage.probe(
        "a",
        usage_dir_=tmp_path,
        runner=lambda *a: _event(0.1, 0),
        binary="claude",
        now=NOW,
        record=False,
    )
    assert r.pct == 10.0 and r.resets_at is None and not list(tmp_path.iterdir())


def test_the_account_is_found_by_its_home_in_the_config(tmp_path, monkeypatch):
    from crowsnest import registry

    home = tmp_path / "home-b"
    home.mkdir()
    cfg = tmp_path / "crowsnest.toml"
    cfg.write_text(f'[[homes]]\nname = "b"\npath = "{home.as_posix()}"\n')
    monkeypatch.delenv("CLAUDE_PROFILE", raising=False)
    monkeypatch.setenv(registry.HOME_ENV_VAR, str(home))
    assert usage.default_profile(usage_dir_=tmp_path, config=cfg) == "b"


def test_strict_never_guesses_from_the_only_log(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_PROFILE", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "nowhere"))
    (tmp_path / "only.jsonl").write_text("\n")
    cfg = tmp_path / "none.toml"
    assert usage.default_profile(usage_dir_=tmp_path, config=cfg) == "only"
    with pytest.raises(ValueError, match="which account"):
        usage.default_profile(usage_dir_=tmp_path, config=cfg, strict=True)


def test_homes_that_resolve_the_same_are_the_same_even_when_one_is_missing(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert usage._same_home(tmp_path / "link", tmp_path / "real")
    assert not usage._same_home(tmp_path / "real", tmp_path / "other")


def test_same_home_falls_back_to_the_text_when_a_path_cannot_be_resolved(monkeypatch):
    from pathlib import Path

    def boom(self, *a, **k):
        raise OSError("loop")

    monkeypatch.setattr(Path, "resolve", boom)
    assert usage._same_home("/a", "/a") and not usage._same_home("/a", "/b")


def test_an_unreadable_config_only_narrows_the_guess(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_PROFILE", raising=False)
    cfg = tmp_path / "bad.toml"
    cfg.write_text("[[homes]\nthis is not toml")
    (tmp_path / "only.jsonl").write_text("\n")
    assert usage.default_profile(usage_dir_=tmp_path, config=cfg) == "only"


def test_a_newest_line_without_a_time_keeps_every_line(tmp_path):
    no_time = json.dumps(
        {"rate_limits": {"seven_day": {"used_percentage": 60, "resets_at": 9}}}
    )
    (tmp_path / "a.jsonl").write_text(_line(55, resets=9) + "\n" + no_time + "\n")
    assert usage.read_usage("a", usage_dir_=tmp_path, now=NOW, home=tmp_path).pct == 60
