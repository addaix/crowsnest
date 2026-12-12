"""``crowsnest usage``: the weekly reading from the status-line log (#207)."""

import json
from datetime import datetime

import pytest

from crowsnest import tools, usage
from crowsnest.__main__ import main

WEEK = 1796688000  # an arbitrary reset time, epoch seconds
NOW = datetime(2026, 12, 5, 18, 10, 0)


def _line(pct, *, t="2026-12-05 18:00:00", resets=WEEK, five=None):
    limits = {"seven_day": {"used_percentage": pct, "resets_at": resets}}
    if five is not None:
        limits["five_hour"] = {"used_percentage": five}
    return json.dumps({"t": t, "rate_limits": limits})


def _homed(pct, home, **kw):
    return json.dumps({**json.loads(_line(pct, **kw)), "home": str(home)})


def _log(tmp_path, profile, *lines):
    (tmp_path / f"{profile}.jsonl").write_text("\n".join(lines) + "\n")
    return tmp_path


def test_a_stale_line_does_not_lower_the_reading(tmp_path):
    """Sessions of different ages interleave stale readings: take the max, not the last."""
    _log(tmp_path, "tw", _line(40), _line(46), _line(43), _line(44))
    got = usage.read_usage("tw", usage_dir_=tmp_path, now=NOW)
    assert got.pct == 46 and not got.reset_suspected
    assert got.age_min == 10.0 and got.five_hour is None


def test_only_the_newest_weeks_lines_count(tmp_path):
    _log(tmp_path, "tw", _line(95, resets=WEEK - 604800), _line(5), _line(7))
    assert usage.read_usage("tw", usage_dir_=tmp_path, now=NOW).pct == 7


def test_an_off_cycle_reset_is_flagged_and_reads_the_low_values(tmp_path):
    lines = [_line(96), _line(0), _line(1), _line(95), _line(0), _line(2)]
    got = usage.read_usage("tw", usage_dir_=tmp_path_with(tmp_path, lines), now=NOW)
    assert got.reset_suspected and got.pct == 2


def test_a_run_of_mid_readings_under_one_week_is_not_a_reset(tmp_path):
    """Another account's lines interleave mid readings: a reset restarts near zero."""
    lines = [_line(p) for p in (81, 82, 52, 82, 52, 53, 52, 82)]
    got = usage.read_usage("tw", usage_dir_=tmp_path_with(tmp_path, lines), now=NOW)
    assert not got.reset_suspected and got.pct == 82
    # the floor is a seam: with it raised the same run reads as a reset
    raised = usage.read_usage(
        "tw", usage_dir_=tmp_path, now=NOW, reset_floor=60, reset_drop=25
    )
    assert raised.reset_suspected and raised.pct == 53


def tmp_path_with(tmp_path, lines):
    return _log(tmp_path, "tw", *lines)


def test_a_missing_log_names_the_fix(tmp_path):
    with pytest.raises(FileNotFoundError, match="--snippet"):
        usage.read_usage("tw", usage_dir_=tmp_path)


def test_five_hour_is_read_when_present_and_said_absent_otherwise(tmp_path):
    _log(tmp_path, "a", _line(10, five=30.0))
    _log(tmp_path, "b", _line(10))
    assert "five_hour=30%" in usage.read_usage("a", usage_dir_=tmp_path, now=NOW).line(
        now=NOW
    )
    assert "five_hour=absent" in usage.read_usage("b", usage_dir_=tmp_path, now=NOW).line(
        now=NOW
    )


def test_headroom_per_remaining_day_ranks_two_accounts(tmp_path):
    soon = int(datetime(2026, 12, 7, 18, 10).timestamp())  # 2 days away
    _log(tmp_path, "full", _line(85, resets=soon))
    _log(tmp_path, "free", _line(9, resets=soon))
    full = usage.read_usage("full", usage_dir_=tmp_path, now=NOW)
    free = usage.read_usage("free", usage_dir_=tmp_path, now=NOW)
    assert (
        full.headroom_per_day(now=NOW) == 7.5 and free.headroom_per_day(now=NOW) == 45.5
    )


def test_tools_usage_reads_every_profile_and_reports_the_ones_it_cannot(tmp_path):
    _log(tmp_path, "tw", _line(46))
    (tmp_path / "bad.jsonl").write_text("garbage\n")
    got = tools.usage(all_profiles=True, usage_dir=tmp_path, now=NOW)
    assert [r["profile"] for r in got["readings"]] == ["tw"]
    assert "bad" in got["errors"]


def test_the_cli_prints_one_line_and_the_snippet(tmp_path, capsys):
    _log(tmp_path, "tw", _line(46))
    main(["usage", "--profile", "tw", "--usage-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert out.startswith("tw  seven_day=46%  five_hour=absent  resets_at=")
    main(["usage", "--snippet"])
    assert "rate_limits" in capsys.readouterr().out


def test_the_profile_defaults_to_the_only_log_and_refuses_to_guess_among_several(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("CLAUDE_PROFILE", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "no-such-home"))
    monkeypatch.setenv("CROWSNEST_CONFIG", str(tmp_path / "none.toml"))
    _log(tmp_path, "tw", _line(46))
    assert usage.default_profile(usage_dir_=tmp_path) == "tw"
    _log(tmp_path, "iq", _line(10))
    with pytest.raises(ValueError, match="--profile"):
        usage.default_profile(usage_dir_=tmp_path)


def test_spawn_note_ranks_accounts_and_warns_only_on_a_far_along_target():
    far = {"profile": "tw", "pct": 85, "hours_to_reset": 60.0, "headroom_per_day": 6.0}
    free = {"profile": "iq", "pct": 9, "hours_to_reset": 60.0, "headroom_per_day": 36.4}
    line, warning = usage.spawn_note([far, free], target="tw")
    assert line == "usage: tw 85% (60h to reset), iq 9% (60h to reset; more headroom)"
    assert "iq has more headroom" in warning
    assert usage.spawn_note([far, free], target="iq")[1] == ""
    # close to its reset, the high percentage is not a problem
    soon = {**far, "hours_to_reset": 10.0}
    assert usage.spawn_note([soon, free], target="tw")[1] == ""
    assert usage.spawn_note([], target="tw") == ("", "")


def test_the_spawn_row_names_both_accounts_and_never_fails_without_a_log(
    tmp_path, monkeypatch
):
    from crowsnest import __main__ as cli

    monkeypatch.setenv("CLAUDE_USAGE_DIR", str(tmp_path))
    assert cli._usage_note("tw") == ""  # no log: nothing to say
    soon = int(datetime.now().timestamp()) + 3 * 86400
    _log(
        tmp_path,
        "tw",
        _line(85, resets=soon, t=datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    _log(
        tmp_path,
        "iq",
        _line(9, resets=soon, t=datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    note = cli._usage_note("tw")
    assert "usage: tw 85%" in note and "iq 9%" in note and "warning: tw is at 85%" in note
    assert cli._usage_note("tw", resume="abc") == ""


def _stream(util=0.59, resets=WEEK):
    ev = {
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
    return json.dumps({"type": "system"}) + "\n" + json.dumps(ev) + "\n"


def test_a_probe_reads_the_stream_and_logs_the_reading(tmp_path):
    """#350: the headless stream's seven_day window, in points, appended in the log's own form."""
    seen = {}

    def runner(argv, env, timeout):
        seen["argv"], seen["env"] = argv, env
        return _stream()

    got = usage.probe("tw", usage_dir_=tmp_path, runner=runner, binary="claude", now=NOW)
    assert (got.pct, got.source, got.age_min) == (59.0, "probe", 0.0)
    assert (
        "--no-session-persistence" in seen["argv"]
        and seen["env"]["CROWSNEST_QUIET_HOOKS"] == "1"
    )
    # the log now reads the same through the ordinary reader
    again = usage.read_usage("tw", usage_dir_=tmp_path, now=NOW)
    assert again.pct == 59.0 and again.source == "status_line"
    assert json.loads((tmp_path / "tw.json").read_text())["source"] == "probe"


def test_a_stream_without_the_event_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="rate_limit_event"):
        usage.probe("tw", usage_dir_=tmp_path, runner=lambda *a: "{}\n", binary="claude")
    assert not (tmp_path / "tw.jsonl").exists()


def test_tools_usage_probe_reports_a_failure_per_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROFILE", "tw")

    def boom(argv, env, timeout):
        raise OSError("no claude")

    got = tools.usage("tw", usage_dir=tmp_path, probe=True, runner=boom, now=NOW)
    assert got["readings"] == [] and "probe failed" in got["errors"]["tw"]
    assert (
        "unknown profile" in got["errors"]["tw"] or "probe failed" in got["errors"]["tw"]
    )
    ok = tools.usage(
        "tw", usage_dir=tmp_path, probe=True, runner=lambda *a: _stream(0.6), now=NOW
    )
    assert ok["errors"] == {}, ok
    assert ok["readings"][0]["pct"] == 60.0 and ok["readings"][0]["source"] == "probe"


def test_a_probe_never_writes_into_a_log_it_only_guessed_at(tmp_path, monkeypatch):
    """#396: with no CLAUDE_PROFILE and an unconfigured home, "the only log there is" is a
    guess; measuring this account into another account's log would corrupt its pace."""
    monkeypatch.delenv("CLAUDE_PROFILE", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "account-b"))
    monkeypatch.setenv("PATH", "")  # no claude-profile to resolve a name
    log = tmp_path / "usage"
    log.mkdir()
    (log / "tw.jsonl").write_text(
        json.dumps({"used_percentage": 66.0, "resets_at": NOW.timestamp() + 86400}) + "\n"
    )
    before = (log / "tw.jsonl").read_text()
    ran = []

    def runner(argv, env, timeout):
        ran.append(argv)
        return _stream(0.05)

    got = tools.usage(
        None,
        usage_dir=log,
        probe=True,
        runner=runner,
        now=NOW,
        config=tmp_path / "x.toml",
    )
    assert ran == [] and got["readings"] == []
    assert "which account?" in got["errors"]["tw"]
    assert (log / "tw.jsonl").read_text() == before
    # the name the process itself states is still probed in place
    monkeypatch.setenv("CLAUDE_PROFILE", "tw")
    ok = tools.usage(None, usage_dir=log, probe=True, runner=runner, now=NOW)
    assert ok["errors"] == {} and len(ran) == 1


def test_lines_written_under_another_accounts_home_are_dropped(tmp_path, monkeypatch):
    """#490: a status line with a wrong label wrote its account's reading into this log."""
    mine, other = tmp_path / "mine", tmp_path / "other"
    mine.mkdir(), other.mkdir()
    lines = [_homed(p, h) for p, h in ((40, mine), (82, other), (41, mine), (81, other))]
    _log(tmp_path, "tw", *lines)
    got = usage.read_usage("tw", usage_dir_=tmp_path, now=NOW, home=mine)
    assert got.pct == 41 and got.lines == 2
    # lines without a home (the older logger) are kept, and so is everything when the
    # profile's home is not known
    _log(tmp_path, "old", _line(40), _line(46))
    assert usage.read_usage("old", usage_dir_=tmp_path, now=NOW, home=mine).pct == 46
    # "not known" must not depend on the machine running the test, whose own config or
    # `claude-profile` may well know a "tw" home
    monkeypatch.setattr(usage, "_profile_home", lambda profile, config: None)
    assert usage.read_usage("tw", usage_dir_=tmp_path, now=NOW).pct == 82


def test_the_profiles_home_is_read_from_the_configured_homes(tmp_path):
    mine, other = tmp_path / "mine", tmp_path / "other"
    mine.mkdir(), other.mkdir()
    config = tmp_path / "config.toml"
    config.write_text(f'[[homes]]\nname = "tw"\npath = "{mine.as_posix()}"\n')
    _log(tmp_path, "tw", _homed(40, mine), _homed(82, other))
    got = usage.read_usage("tw", usage_dir_=tmp_path, now=NOW, config=config)
    assert got.pct == 40


def test_the_logger_records_the_config_dir_it_runs_under():
    assert 'HOME_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"' in usage.LOGGER_SNIPPET
    assert "home:$h" in usage.LOGGER_SNIPPET
