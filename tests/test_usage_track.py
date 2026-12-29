"""A week that restarted early is read off its slow climb, not off the highest line (the
sessions that were idle since go on showing the old week's readings)."""

from __future__ import annotations

import json
import random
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
        got = climb(rows, start=(0.0, BEGAN), before=before)
        assert top - 1 <= got <= top
