"""``crowsnest courier --every``: ticking often costs one listing while the store is idle (#328)."""

import os
import time

import pytest

from crowsnest import courier


def _doc(root, collection, name, text="{}"):
    folder = root / collection
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.json"
    path.write_text(text)
    return path


def test_dir_pending_sees_a_new_or_newer_document_and_nothing_else(tmp_path):
    store, mirror = tmp_path / "store", tmp_path / "mirror"
    assert courier.dir_pending(str(store), mirror) is False
    src = _doc(store, "intents", "i1")
    assert courier.dir_pending(str(store), mirror) is True
    courier.dir_copy(str(store), str(mirror), "intents")
    assert courier.dir_pending(str(store), mirror) is False
    os.utime(src, (time.time() + 5, time.time() + 5))
    assert courier.dir_pending(str(store), mirror) is True
    # a collection the tick does not pull, and an unsafe name, are never pending
    _doc(store, "live", "x")
    _doc(store, "attention", "..bad name")
    os.utime(src, (0, 0))
    courier.dir_copy(str(store), str(mirror), "intents")
    assert courier.dir_pending(str(store), mirror) is False


def _clock():
    now = [0.0]
    return now, lambda: now[0]


def test_run_ticks_at_once_then_only_when_the_probe_says_so_or_a_minute_passes():
    now, clock = _clock()
    pending, ticks, probes = [False], [], []

    def sleep(seconds):
        now[0] += seconds
        if now[0] == 20:
            pending[0] = True
        elif now[0] == 30:
            pending[0] = False

    count = courier.run(
        lambda: ticks.append(now[0]),
        remote="store",
        every=10,
        probe=lambda r, m: probes.append(now[0]) or pending[0],
        full_every=60,
        sleep=sleep,
        clock=clock,
        stop=lambda: now[0] >= 130,
    )
    # at once; when something is pending (t=20); and by the minute since then (t=80, t=140 not reached)
    assert ticks == [0.0, 20.0, 80.0]
    assert count == 3
    assert 10.0 in probes and 0.0 not in probes  # the first tick needs no probe


def test_run_refuses_an_interval_below_the_floor():
    with pytest.raises(ValueError, match="at least"):
        courier.run(lambda: None, remote="x", every=0.5)


def test_rsync_pending_reads_the_dry_run_listing_and_falls_back_to_a_tick_on_failure(
    tmp_path, monkeypatch
):
    import subprocess

    seen = []

    def fake(stdout="", code=0, stderr=""):
        def attempt(argv, **kw):
            seen.append(argv)
            return subprocess.CompletedProcess(argv, code, stdout, stderr)

        return attempt

    monkeypatch.setattr(courier.shutil, "which", lambda name: "/usr/bin/rsync")
    monkeypatch.setattr(courier, "attempt", fake(""))
    assert courier.rsync_pending("me@host:/srv/db", tmp_path) is False
    argv = seen[0]
    assert "-n" in argv and "-i" in argv and "-q" not in argv and "--update" in argv
    monkeypatch.setattr(courier, "attempt", fake(">f+++++++++ i1.json\n"))
    assert courier.rsync_pending("me@host:/srv/db", tmp_path) is True
    monkeypatch.setattr(courier, "attempt", fake(code=255, stderr="ssh: timed out"))
    assert courier.rsync_pending("me@host:/srv/db", tmp_path) is True
    monkeypatch.setattr(
        courier,
        "attempt",
        fake(code=23, stderr="rsync: change_dir failed: No such file or directory"),
    )
    assert courier.rsync_pending("me@host:/srv/db", tmp_path) is False


def test_the_every_setting_is_off_by_default():
    from crowsnest.config import CourierSettings

    assert CourierSettings().every == 0.0
