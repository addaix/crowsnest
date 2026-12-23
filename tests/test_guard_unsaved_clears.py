"""What the guard says of a figure that clears and crosses again while its state cannot be
written (#780)."""

from __future__ import annotations

import json
import os

import pytest
from test_guard_holds_on import LOW_DISK, LOW_MEMORY, NOW, Checks, full_disk  # noqa: F401
from test_resources import CALM

from crowsnest import pressure

ON = {"pressure_below_percent": 10, "alert_every_hours": 1}


@pytest.fixture
def stuck(monkeypatch):
    """Call it with True for a state that cannot be written, with False for one that can."""
    real, now = os.replace, []

    def replace(src, dst):
        if now and str(src).endswith(".tmp"):
            raise OSError(28, "No space left on device")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    return lambda on: now.append(1) if on else now.clear()


def _short_then_calm(c, *, minutes=61):
    c.got.update(memory=CALM["memory"])
    c.tick(minutes=minutes, **ON)
    c.got.update(LOW_MEMORY)


def test_one_told_and_saved_that_crosses_again_is_said(tmp_path, stuck):
    c = Checks(tmp_path, **LOW_MEMORY)
    c.tick(**ON)
    assert len(c.pushes) == 1
    stuck(True)
    _short_then_calm(c)
    outs = [c.tick(**ON) for _ in range(5)]
    assert len(c.pushes) == 2 and "memory" in c.pushes[1]  # once, not at every tick
    assert all("state_error" in out for out in outs)
    stuck(False)
    c.tick(**ON)
    assert list(c.path.parent.glob(".*unsaved*")) == []
    held = json.loads(c.path.read_text())["alerts"]["memory"]
    assert held["pushed_at"] == pytest.approx(NOW + 60 * (5 + 61 + 5))
    assert held["since"] == held["pushed_at"]  # not from when it cleared


def test_one_said_since_it_cleared_is_said_once_however_long_it_lasts(tmp_path, stuck):
    c = Checks(tmp_path, **LOW_MEMORY)
    c.tick(**ON)
    stuck(True)
    _short_then_calm(c)
    for _ in range(4):
        c.tick(minutes=61, **ON)
    assert len(c.pushes) == 2
    _short_then_calm(c)  # and once more for the next crossing
    for _ in range(4):
        c.tick(minutes=61, **ON)
    assert len(c.pushes) == 3


def test_a_clock_set_back_after_it_was_said_hides_no_crossing(tmp_path, stuck):
    c = Checks(tmp_path, **LOW_MEMORY)
    c.tick(**ON)
    stuck(True)
    _short_then_calm(c)
    c.tick(minutes=61, **ON)
    assert len(c.pushes) == 2
    c.now -= 6 * 3600
    _short_then_calm(c, minutes=1)
    c.tick(minutes=61, **ON)
    assert len(c.pushes) == 3


def test_one_that_crosses_again_inside_the_window_waits_for_its_end(tmp_path, stuck):
    c = Checks(tmp_path, **LOW_MEMORY)
    c.tick(**ON)
    stuck(True)
    _short_then_calm(c, minutes=5)
    for _ in range(3):
        c.tick(**ON)
    assert len(c.pushes) == 1
    c.tick(minutes=60, **ON)
    assert len(c.pushes) == 2


def test_one_that_never_cleared_is_not_said_again(tmp_path, stuck):
    c = Checks(tmp_path, **LOW_MEMORY)
    c.tick(**ON)
    stuck(True)
    for _ in range(3):
        c.tick(minutes=61, **ON)
    assert len(c.pushes) == 1


def test_another_figure_that_clears_says_nothing_of_this_one(tmp_path, stuck):
    c = Checks(tmp_path, **LOW_MEMORY, **LOW_DISK)
    c.tick(**ON)
    stuck(True)
    c.got.update(disk=CALM["disk"])
    for _ in range(3):
        c.tick(minutes=61, **ON)
    assert len(c.pushes) == 1


def test_a_mark_in_the_future_does_not_hide_the_one_made_since(tmp_path):
    (tmp_path / "t").mkdir()
    said = pressure.Unsaved(tmp_path / "s.json", elsewhere=tmp_path / "t")
    first, second = said._marks("disk")
    for mark, at in ((first, NOW + 9000), (second, NOW)):
        mark.write_text("")
        os.utime(mark, (at, at))
    assert said.said_at("disk", now=NOW + 60) == NOW
    assert said.recently("disk", now=NOW + 60, hours=1)
    first.unlink()
    second.unlink()
    assert not said.recently("disk", now=NOW + 60, hours=1)


def test_a_clock_set_back_does_not_push_at_every_tick(tmp_path, full_disk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pressure.tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    c = Checks(tmp_path, **LOW_DISK)
    c.tick()
    beside = c.path.with_name(".resources.json.unsaved-disk")
    real = os.open

    def refuse(path, *a, **k):  # the first folder takes no file any more
        if str(path) == str(beside):
            raise OSError(28, "No space left on device")
        return real(path, *a, **k)

    monkeypatch.setattr(os, "open", refuse)
    c.now -= 24 * 3600
    for _ in range(5):
        c.tick()
    assert len(c.pushes) == 2
