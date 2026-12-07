"""``crowsnest.courier`` helpers the tick suites do not reach: the copy and probe choices,
rsync with and without the program, the probe loop, the mirror reader, and the arguments
``tick`` refuses before it does anything."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone

import pytest

from crowsnest import courier


class Done:
    def __init__(self, code=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def _no_rsync(monkeypatch):
    monkeypatch.setattr(courier.shutil, "which", lambda name: None)


def _rsync_says(monkeypatch, done):
    monkeypatch.setattr(courier.shutil, "which", lambda name: "/usr/bin/rsync")
    seen = []

    def attempt(argv, *a, **k):
        seen.append(argv)
        return done

    monkeypatch.setattr(courier, "attempt", attempt)
    return seen


def test_the_copy_and_the_probe_follow_whether_the_store_is_remote():
    assert courier.dflt_copy("host:/srv/db") is courier.rsync_copy
    assert courier.dflt_copy("/srv/db") is courier.dir_copy
    assert courier.dflt_probe("host:/srv/db") is courier.rsync_pending
    assert courier.dflt_probe("/srv/db") is courier.dir_pending


def test_rsync_copy_without_rsync_says_what_to_install(monkeypatch, tmp_path):
    _no_rsync(monkeypatch)
    with pytest.raises(ValueError, match="needs rsync"):
        courier.rsync_copy("host:/db", str(tmp_path), "intents")


def test_rsync_copy_ignores_a_collection_the_far_side_lacks_but_not_other_failures(
    monkeypatch, tmp_path
):
    _rsync_says(monkeypatch, Done(23, "", "rsync: No such file or directory (2)"))
    courier.rsync_copy("host:/db", str(tmp_path), "intents")  # nothing to pull
    _rsync_says(monkeypatch, Done(12, "", "line one\nconnection refused"))
    with pytest.raises(ValueError, match="exited 12: connection refused"):
        courier.rsync_copy("host:/db", str(tmp_path), "intents")
    _rsync_says(monkeypatch, Done(12, "", ""))
    with pytest.raises(ValueError, match="no output"):
        courier.rsync_copy("host:/db", str(tmp_path), "intents")
    _rsync_says(monkeypatch, Done(0))
    courier.rsync_copy("host:/db", str(tmp_path), "intents")
    assert (tmp_path / "intents").is_dir()  # the local side is made before copying


def test_rsync_pending_reads_the_dry_run_listing(monkeypatch, tmp_path):
    _no_rsync(monkeypatch)
    assert courier.rsync_pending("host:/db", tmp_path) is True  # cannot tell: tick
    seen = _rsync_says(monkeypatch, Done(0, ">f+++++++++ intents/a.json\n"))
    assert courier.rsync_pending("host:/db", tmp_path) is True
    assert "-q" not in seen[0] and "-n" in seen[0]
    _rsync_says(monkeypatch, Done(0, ".d..t...... intents/\n"))
    assert courier.rsync_pending("host:/db", tmp_path) is False
    _rsync_says(monkeypatch, Done(23, "", "No such file or directory"))
    assert courier.rsync_pending("host:/db", tmp_path) is False
    _rsync_says(monkeypatch, Done(255, "", "ssh: could not resolve host"))
    assert courier.rsync_pending("host:/db", tmp_path) is True  # the tick reports it


def test_dir_pending_sees_a_newer_or_missing_copy_only(tmp_path):
    remote, mirror = tmp_path / "db", tmp_path / "mirror"
    (remote / "intents").mkdir(parents=True)
    assert courier.dir_pending(str(remote), mirror) is False  # nothing there
    doc = remote / "intents" / "20260201T120000Z-abcd1234.json"
    doc.write_text("{}")
    (remote / "intents" / "not an id.json").write_text("{}")
    assert courier.dir_pending(str(remote), mirror) is True  # not mirrored yet
    (mirror / "intents").mkdir(parents=True)
    copy = mirror / "intents" / doc.name
    copy.write_text("{}")
    assert courier.dir_pending(str(remote), mirror) is False  # mirrored, same age
    newer = doc.stat().st_mtime + 10
    import os

    os.utime(doc, (newer, newer))
    assert courier.dir_pending(str(remote), mirror) is True


def _loop(*, rounds=4, busy=False):
    ticks, probes = [], []
    clock_now = [0.0]

    def clock():
        return clock_now[0]

    def sleep(seconds):
        clock_now[0] += seconds

    calls = {"n": 0}

    def stop():
        calls["n"] += 1
        return calls["n"] > rounds

    def probe(remote, mirror):
        probes.append(remote)
        return busy

    n = courier.run(
        lambda: ticks.append(clock_now[0]),
        remote="/db",
        every=5,
        mirror="/tmp/m",
        probe=probe,
        full_every=12,
        sleep=sleep,
        clock=clock,
        stop=stop,
    )
    return n, ticks, probes


def test_the_loop_ticks_at_once_then_only_when_probed_or_due():
    n, ticks, probes = _loop(rounds=8)
    assert n == len(ticks) and ticks[0] == 0.0
    assert probes  # it asked before ticking again
    assert ticks == [0.0, 15.0]  # the heartbeat comes due after 12 quiet seconds


def test_the_loop_ticks_again_when_the_probe_says_there_is_something():
    n, ticks, _ = _loop(rounds=6, busy=True)
    assert n == 3 and ticks == [0.0, 5.0, 10.0]


def test_the_loop_refuses_an_interval_shorter_than_a_probe_is_worth():
    with pytest.raises(ValueError, match="at least"):
        courier.run(lambda: None, remote="/db", every=0.1)


def test_the_mirror_reader_skips_what_is_not_a_document(tmp_path):
    folder = tmp_path / "intents"
    folder.mkdir()
    (folder / "20260201T120000Z-abcd1234.json").write_text(json.dumps({"kind": "tell"}))
    (folder / "20260201T120001Z-abcd1234.json").write_text("not json")
    (folder / "20260201T120002Z-abcd1234.json").write_text(json.dumps(["a list"]))
    (folder / "ignored id.json").write_text(json.dumps({"kind": "tell"}))
    got = list(courier._docs(tmp_path, "intents"))
    assert [(i, d) for i, d, _ in got] == [
        ("20260201T120000Z-abcd1234", {"kind": "tell"})
    ]
    assert list(courier._docs(tmp_path, "nowhere")) == []


def test_iso_times_round_trip_and_a_bad_one_is_none():
    moment = datetime(2026, 2, 1, 12, 30, 5, tzinfo=timezone.utc)
    assert courier._parse_iso(courier._iso(moment)) == moment
    assert courier._parse_iso("2026-02-01T12:00:00") == datetime(
        2026, 2, 1, 12, 0, tzinfo=timezone.utc
    )
    assert courier._parse_iso("not a time") is None


def test_one_line_collapses_whitespace_and_cuts_with_an_ellipsis():
    assert courier._one_line("a\n  b\tc") == "a b c"
    cut = courier._one_line("word " * 100, limit=20)
    assert len(cut) <= 20 and cut.endswith("…")


@pytest.mark.parametrize(
    "bad, match",
    [
        ({"deliver_sources": "claude-ai"}, "deliver_sources"),
        ({"watcher": "cn"}, "watcher"),
        ({"approve_sources": "claude-ai"}, "approve_sources"),
        ({"owner_sources": "claude-ai"}, "owner_sources"),
        ({"owner_keys": {"claude-ai": 5}}, "owner_keys"),
        ({"limiter": lambda s, q, l: None}, "limiter"),
        ({"limiter": ("not callable",)}, "limiter"),
    ],
)
def test_tick_refuses_a_misshapen_setting(tmp_path, bad, match):
    with pytest.raises(TypeError, match=match):
        courier.tick(str(tmp_path / "db"), mirror=tmp_path / "m", **bad)


def test_the_real_attempt_runs_a_program_and_reports_its_result():
    done = courier.attempt(["python3", "-c", "print('hi')"])
    assert isinstance(done, subprocess.CompletedProcess) and "hi" in done.stdout
