"""A week that restarted early is read off its slow climb, not off the highest line (the
sessions that were idle since go on showing the old week's readings)."""

from __future__ import annotations

import json
import random
import time
from datetime import datetime, timedelta

import pytest

from crowsnest import usage
from crowsnest.usage_track import climb

BEGAN = datetime(2026, 12, 1, 14, 50)
WEEK_ENDS = int((BEGAN + timedelta(days=5)).timestamp())
STALE = (84, 69, 98, 38)


def _log(folder, readings, *, declared=None, profile="a"):
    """The log of ``readings``, ``(minutes since the week began, points)``."""
    lines = [
        json.dumps(
            {
                "t": f"{BEGAN + timedelta(minutes=m):%Y-%m-%d %H:%M:%S}",
                "rate_limits": {
                    "seven_day": {"used_percentage": pct, "resets_at": WEEK_ENDS}
                },
            }
        )
        for m, pct in sorted(readings, key=lambda r: r[0])
    ]
    (folder / f"{profile}.jsonl").write_text("\n".join(lines) + "\n")
    if declared is not None:
        at = f"{BEGAN + timedelta(minutes=declared):%Y-%m-%d %H:%M}"
        (folder / f"{profile}.reset.json").write_text(json.dumps({"reset_at": at}))


def _read(folder, *, after, **kw):
    now = BEGAN + timedelta(minutes=after)
    return usage.read_usage("a", usage_dir_=folder, now=now, home=folder, **kw)


def _week(minutes, *, per_h=1.2, stale_every=17, stale=STALE):
    """The old week's end at 98, then a new one that climbs, stale readings between."""
    old = [(-60 + i, 97 + i // 50) for i in range(0, 60, 5)]
    new = [(m, int(per_h * m / 60)) for m in range(0, minutes + 1, 4)]
    odd = [
        (m + 1, stale[m // stale_every % len(stale)])
        for m in range(0, minutes, stale_every)
    ]
    return old + new + odd


@pytest.mark.parametrize("hours", [2, 12, 46])
def test_a_declared_reset_is_read_off_its_climb(tmp_path, hours):
    _log(tmp_path, _week(hours * 60), declared=0)
    got = _read(tmp_path, after=hours * 60)
    assert got.pct == int(1.2 * hours) and not got.reset_suspected


def test_one_stale_line_is_not_taken_for_the_reading(tmp_path):
    """55 on every line, and one 84 of a session that was idle since before the reset."""
    minutes = 46 * 60
    _log(tmp_path, [*_week(minutes), (minutes + 1, 84)], declared=0)
    got = _read(tmp_path, after=minutes + 2)
    assert got.pct == 55


def test_a_reset_said_late_counts_from_where_the_readings_fell(tmp_path):
    _log(tmp_path, _week(180), declared=20)
    assert _read(tmp_path, after=180).pct == 3


@pytest.mark.parametrize("declared", [-8 * 24 * 60, 6 * 24 * 60, 200])
def test_a_reset_of_another_week_or_still_to_come_counts_for_nothing(tmp_path, declared):
    readings = [(m, 40 + m // 60) for m in range(0, 181, 5)]
    _log(tmp_path, readings, declared=declared)
    assert _read(tmp_path, after=180).pct == 43


@pytest.mark.parametrize("text", ["", "{}", "[]", '{"reset_at": 5}', '{"reset_at": "x"}'])
def test_a_reset_file_that_says_nothing_counts_for_nothing(tmp_path, text):
    _log(tmp_path, [(0, 40), (5, 41)])
    (tmp_path / "a.reset.json").write_text(text)
    assert _read(tmp_path, after=6).pct == 41


def test_a_reset_nobody_declared_is_read_off_its_climb_and_flagged(tmp_path):
    _log(tmp_path, _week(120, stale_every=9, stale=(84, 98, 90)))
    got = _read(tmp_path, after=120)
    assert got.pct == 2 and got.reset_suspected


def test_lows_that_showed_before_the_high_are_no_reset(tmp_path):
    climb_ = [(m, 60 + m // 20) for m in range(0, 280, 5)]
    old = [(m + 1, (14, 16, 44)[m // 25 % 3]) for m in range(0, 330, 25)]
    _log(tmp_path, [*climb_, *old, (281, 74), (331, 74)])
    got = _read(tmp_path, after=332)
    assert got.pct == 74 and not got.reset_suspected


def test_after_a_silence_a_rising_run_is_believed_and_one_high_is_not(tmp_path):
    readings = _week(120)
    _log(tmp_path, [*readings, (600, 9), (601, 84)], declared=0)
    assert _read(tmp_path, after=602).pct < 12
    later = [(600 + 8 * i, 19 + i) for i in range(6)]
    _log(tmp_path, [*readings, (601, 84), *later], declared=0)
    assert _read(tmp_path, after=650).pct == 24


def test_no_order_of_old_readings_lifts_the_value():
    rng = random.Random(7)
    before = [{"t": BEGAN - timedelta(minutes=5), "pct": p} for p in STALE]
    for _ in range(40):
        rows, top = [], 0
        for m in range(0, 600, 3):
            top = max(top, m // 60)
            pct = rng.choice(STALE) if rng.random() < 0.4 else top
            rows.append({"t": BEGAN + timedelta(minutes=m), "pct": pct})
        got, sure = climb(rows, start=(0.0, BEGAN), before=before)
        assert sure and top - 1 <= got <= top


def _flat(value, begins, lasts, *, every=5):
    return [(m, value) for m in range(begins, begins + lasts, every)]


def test_an_old_low_that_comes_back_is_no_new_week(tmp_path):
    high = _flat(80, 0, 300, every=2)
    for lows in ([61, 121, 181], [61, 61.5, 62]):
        _log(tmp_path, [*high, *((m, 14) for m in lows)])
        got = _read(tmp_path, after=300)
        assert got.pct == 80 and not got.reset_suspected


@pytest.mark.parametrize("value, begins", [(60, 1200), (32, 660), (28, 660)])
@pytest.mark.parametrize("lasts", [15, 300])
def test_a_value_that_jumped_while_the_log_was_quiet_is_read(
    tmp_path, value, begins, lasts
):
    """The account was used on another machine; the value may then stand still."""
    before = [(-60 + m, 98) for m in range(0, 60, 5)]
    climbing = [(m, m // 30) for m in range(0, 601, 5)]
    rows = [*before, *climbing, *_flat(value, begins, lasts)]
    _log(tmp_path, rows, declared=0)
    got = _read(tmp_path, after=begins + lasts)
    assert got.pct == value
    # the next reading on the climb settles it
    _log(tmp_path, [*rows, (begins + lasts, 20)], declared=0)
    if got.reset_suspected:
        assert _read(tmp_path, after=begins + lasts + 1).pct == 20


def test_a_week_first_read_hours_after_its_reset(tmp_path):
    _log(tmp_path, [(-5, 98), *_flat(25, 720, 60)], declared=0)
    assert _read(tmp_path, after=780).pct == 25


@pytest.mark.parametrize("per_h", [10, 20, 40])
@pytest.mark.parametrize("every", [1, 10])
def test_a_fast_climb_is_followed(tmp_path, per_h, every):
    rows = [(m, m * per_h // 60) for m in range(0, 121, every)]
    _log(tmp_path, [(-5, 98), *rows], declared=0)
    assert _read(tmp_path, after=121).pct == 2 * per_h


def test_a_probe_is_the_truth_at_once():
    def row(m, pct, **more):
        return {"t": BEGAN + timedelta(minutes=m), "pct": pct, **more}

    rows = [row(0, 0), row(5, 1), row(6, 84), row(10, 60, source="probe")]
    assert climb(rows, start=(0.0, BEGAN)) == (60, True)
    assert climb([*rows, row(11, 84), row(12, 61)], start=(0.0, BEGAN)) == (61, True)


def test_one_line_without_a_time_does_not_undo_a_declared_reset(tmp_path):
    _log(tmp_path, [(-9, 98), *((m, m // 30) for m in range(0, 600, 5))], declared=0)
    log = next(tmp_path.glob("*.jsonl"))
    lines = log.read_text().splitlines()
    odd = json.loads(lines[-1]) | {"t": "soon"}
    log.write_text("\n".join([*lines, json.dumps(odd), lines[-1]]) + "\n")
    assert _read(tmp_path, after=600).pct == 19


def test_a_log_of_one_value_after_a_silence_is_read_quickly(tmp_path):
    rows = [(m, m // 30) for m in range(0, 601, 5)]
    many = [(1200 + m / 10, (60, 84)[m % 3 == 0]) for m in range(4000)]
    _log(tmp_path, [*rows, *many], declared=0)
    began = time.process_time()
    assert _read(tmp_path, after=1700).pct == 60
    assert time.process_time() - began < 5  # it took minutes


def test_values_of_the_old_weeks_end_are_followed_when_the_climb_gets_there(tmp_path):
    """90 to 98 were shown before the reset, and idle sessions of this week, more of them
    than of the one at work, still show 88 and 89."""
    old = [(-60 + i, 90 + i // 7) for i in range(0, 60, 2)]
    new = [(m, m // 60) for m in range(0, 95 * 60 + 1, 4)]
    idle = [(m + 1, 88 + m % 2) for m in range(89 * 60, 95 * 60, 1)]
    _log(tmp_path, [*old, *new, *idle], declared=0)
    got = _read(tmp_path, after=95 * 60 + 1)
    assert got.pct == 95 and not got.reset_suspected


@pytest.mark.parametrize("old", [(97, 98), (69, 70), (38, 39)])
def test_old_readings_after_a_silence_are_left_again(tmp_path, old):
    """Only two idle sessions show themselves for a while; then the climb goes on below."""
    rows = [(m, m // 30) for m in range(0, 601, 5)]
    idle = [(1200 + 4 * i, old[i % 2]) for i in range(12)]
    _log(tmp_path, [*rows, *idle], declared=0)
    got = _read(tmp_path, after=1250)
    assert got.pct == old[1] and got.reset_suspected
    later = [(1250 + m, 21 + m // 60) for m in range(0, 301, 5)]
    _log(tmp_path, [*rows, *idle, *later], declared=0)
    got = _read(tmp_path, after=1551)
    assert got.pct == 26 and not got.reset_suspected


def test_lows_that_showed_once_are_no_reset_when_the_high_goes_on(tmp_path):
    flat = [(m, 80) for m in range(0, 300, 5)]
    lows = [(300, 14), (300.3, 15), (300.6, 16)]
    _log(tmp_path, [*flat, *lows, *((m, 80) for m in range(305, 361, 5))])
    got = _read(tmp_path, after=361)
    assert got.pct == 80 and not got.reset_suspected


def test_a_known_high_after_a_silence_makes_the_reading_unsure(tmp_path):
    rows = [(-9, 84), *((m, m // 30) for m in range(0, 601, 5)), (200, 84)]
    _log(tmp_path, [*rows, *((1200 + m, 84) for m in range(0, 200, 5))], declared=0)
    assert _read(tmp_path, after=1400).reset_suspected


def test_one_low_among_many_highs_after_a_silence_is_not_the_reading(tmp_path):
    rows = [(m, m // 30) for m in range(0, 601, 5)]
    late = [(1200 + m, 38 if m == 4 else 60) for m in range(12)]
    _log(tmp_path, [*rows, *late], declared=0)
    got = _read(tmp_path, after=1212)
    assert got.pct == 60 and got.reset_suspected
