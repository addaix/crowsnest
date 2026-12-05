"""``crowsnest pace``: the weekly line, and pausing and resuming lanes (#249)."""

# ruff: noqa: DTZ001, DTZ005  (usage readings carry naive local times by convention)

from dataclasses import dataclass
from datetime import datetime, timedelta

from crowsnest import pace
from crowsnest.config import PaceSettings

RESET = datetime(2026, 12, 8, 12, 0)
HALF = RESET - timedelta(hours=84)  # halfway through the week: the line is 45% by default


@dataclass
class Lane:
    session_id: str
    name: str
    status: str = "idle"
    waiting_for: str = ""

    @property
    def label(self):
        return self.name


def _reading(pct, *, resets=RESET, age=5.0):
    return {
        "profile": "tw",
        "pct": pct,
        "resets_at": resets.strftime("%Y-%m-%d %H:%M"),
        "age_min": age,
    }


class Rig:
    """Synthetic readings, lanes and transport: nothing real is read or messaged."""

    def __init__(self, tmp_path, lanes, **settings):
        self.sent, self.lanes, self.pct = [], lanes, 45.0
        self.reset = RESET
        self.age = 5.0
        self.settings = PaceSettings(act="apply", lanes=("burn-*",), **settings)
        self.store = tmp_path / "pace"

    def tick(self, now, *, settings=None):
        return pace.tick(
            settings=settings or self.settings,
            readings=lambda: [_reading(self.pct, resets=self.reset, age=self.age)],
            lanes_for=lambda profile: list(self.lanes),
            tell=lambda session, text: self.sent.append((session.name, text)),
            store_dir=self.store,
            now=now,
        )


def test_the_even_line_is_straight_from_zero_to_target_minus_reserve():
    s = PaceSettings()
    assert pace.even_line(RESET, HALF, settings=s) == 45.0
    assert pace.even_line(RESET, RESET - timedelta(hours=168), settings=s) == 0.0
    assert pace.even_line(RESET, RESET + timedelta(hours=5), settings=s) == 90.0


def test_over_the_line_pauses_idle_lanes_once_and_leaves_busy_ones(tmp_path):
    rig = Rig(tmp_path, [Lane("a", "burn-1"), Lane("b", "burn-2", status="busy")])
    rig.pct = 52.0  # 7 points over a line of 45
    out = rig.tick(HALF)
    row = out["accounts"][0]
    assert row["state"] == "over" and row["paused"] == ["burn-1"]
    assert "burn-2" in row["pending"] and [n for n, _ in rig.sent] == ["burn-1"]
    assert "resume from" in rig.sent[0][1]
    rig.tick(HALF + timedelta(minutes=5))  # a second run does not tell burn-1 again
    assert [n for n, _ in rig.sent] == ["burn-1"]
    rig.lanes[1].status = "idle"  # burn-2 went idle: now it is told
    rig.tick(HALF + timedelta(minutes=10))
    assert [n for n, _ in rig.sent] == ["burn-1", "burn-2"]


def test_back_under_the_line_resumes_the_paused_lanes(tmp_path):
    rig = Rig(tmp_path, [Lane("a", "burn-1")])
    rig.pct = 52.0
    rig.tick(HALF)
    rig.pct = 46.0  # 1 point over: inside the band, nothing yet
    assert not rig.tick(HALF + timedelta(hours=1))["accounts"][0]["resumed"]
    rig.pct = 52.0
    later = HALF + timedelta(
        hours=10
    )  # the line has climbed to ~49: 3 points over, still paused
    rig.tick(later)
    rig.pct = 40.0
    out = rig.tick(HALF + timedelta(hours=12))
    assert out["accounts"][0]["resumed"] == ["burn-1"]
    assert rig.sent[-1][0] == "burn-1" and "Resume" in rig.sent[-1][1]
    assert not pace._load(rig.store).get("tw")


def test_after_the_reset_paused_lanes_resume_even_at_a_high_reading(tmp_path):
    rig = Rig(tmp_path, [Lane("a", "burn-1")])
    rig.pct = 52.0
    rig.tick(HALF)
    rig.reset = RESET + timedelta(days=7)  # the week rolled over
    rig.pct = 3.0
    out = rig.tick(RESET + timedelta(hours=1))
    assert out["accounts"][0]["resumed"] == ["burn-1"]


def test_report_only_by_default_sends_nothing_and_writes_nothing(tmp_path):
    rig = Rig(tmp_path, [Lane("a", "burn-1")])
    rig.pct = 80.0
    out = rig.tick(HALF, settings=PaceSettings(lanes=("burn-*",)))
    assert out["applied"] is False and out["accounts"][0]["state"] == "over"
    assert rig.sent == [] and not rig.store.exists()


def test_a_stale_reading_is_reported_and_never_acted_on(tmp_path):
    rig = Rig(tmp_path, [Lane("a", "burn-1")])
    rig.pct, rig.age = 90.0, 600.0
    out = rig.tick(HALF)
    assert out["accounts"][0]["stale"] and rig.sent == []
    assert "stale" in pace.report_line(out["accounts"][0])


def test_a_paused_lane_that_is_gone_is_forgotten_and_no_lanes_configured_touches_nothing(
    tmp_path,
):
    rig = Rig(tmp_path, [Lane("a", "burn-1")])
    rig.pct = 52.0
    rig.tick(HALF)
    rig.lanes = []
    rig.pct = 30.0
    rig.tick(HALF + timedelta(hours=12))
    assert not pace._load(rig.store).get("tw")
    # no `lanes` patterns: the real lookup finds none
    assert pace.lanes_of("tw", patterns=()) == []


def test_the_cli_reports_without_acting(tmp_path, monkeypatch, capsys):
    import json

    from crowsnest.__main__ import main

    monkeypatch.setenv("CLAUDE_USAGE_DIR", str(tmp_path))
    soon = int((datetime.now() + timedelta(days=3)).timestamp())
    line = json.dumps(
        {
            "t": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "rate_limits": {"seven_day": {"used_percentage": 80, "resets_at": soon}},
        }
    )
    (tmp_path / "tw.jsonl").write_text(line + "\n")
    monkeypatch.setenv("CROWSNEST_CONFIG", str(tmp_path / "none.toml"))
    main(["pace"])
    out = capsys.readouterr().out
    assert out.startswith("tw  80%") and "over" in out and "report only" in out


def test_the_pace_table_validates_its_act(tmp_path):
    import pytest

    from crowsnest.config import pace_settings

    cfg = tmp_path / "c.toml"
    cfg.write_text('[pace]\nact = "pause"\n')
    with pytest.raises(ValueError, match="act must be"):
        pace_settings(path=cfg)
    cfg.write_text('[pace]\nact = "apply"\nlanes = ["burn-*"]\n')
    assert pace_settings(path=cfg).lanes == ("burn-*",)
