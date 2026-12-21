"""A lander tick past its deadline (#645): stopped, deferred, and said so."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from crowsnest import lander, queues
from crowsnest.lander import LanderSettings


def test_a_deadline_while_landing_stops_nothing():
    stopped = []
    with lander._Deadline(0.05, stop=lambda: stopped.append(1) or [], every=0.02) as dl:
        dl.land_ready()
        time.sleep(0.3)
    assert stopped == [] and not dl.overran.is_set() and dl.over == "the tick"
    dl.check()  # a landing under way is never deferred


def test_a_status_past_its_deadline_reads_stopped_and_says_so():
    now = datetime(2026, 12, 3, 16, 16, tzinfo=timezone.utc)
    doc = {
        "name": "lander-o-app",
        "state": "validating",
        "running": True,
        "last_tick": "2026-12-03T10:00:00+00:00",
        "interval_s": 60000,
        "deadline": "2026-12-03T16:15:00+00:00",
        "stage": "validating",
    }
    assert queues.stopped(doc, now=now)
    assert not queues.stopped(doc, now=now - timedelta(minutes=2))
    line = queues.line({**doc, "stopped": True})
    assert "STOPPED" in line and "validating when last written, past its deadline" in line


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="process groups")
def test_stop_descendants_ends_a_group_of_its_own_and_its_children():
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import subprocess,time; subprocess.Popen(['sleep','60']); time.sleep(60)",
        ],
        start_new_session=True,
    )
    try:
        time.sleep(0.5)
        tree = lander.descendants(child.pid) + [(child.pid, os.getpgid(child.pid))]
        assert len(tree) >= 2

        def listing():
            gone = []
            for pid, group in tree:
                try:
                    os.kill(pid, 0)
                    with open(f"/proc/{pid}/stat") as f:
                        if f.read().rsplit(")", 1)[-1].split()[0] == "Z":
                            continue
                    gone.append((pid, group))
                except (OSError, FileNotFoundError):
                    pass
            return gone

        began = time.monotonic()
        signalled = lander.stop_descendants(grace=2.0, listing=listing)
        assert set(signalled) == {pid for pid, _ in tree}
        assert time.monotonic() - began < 5
        child.wait(timeout=5)
        assert listing() == []
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()


def test_descendants_reads_nothing_when_ps_fails():
    def broken():
        raise OSError("no ps")

    assert lander.descendants(1, ps=broken) is None  # unread, not "none left"


def test_the_deadline_is_the_settings_longest_tick():
    s = LanderSettings(
        timeout_minutes=60, retries=2, max_evaluations=3, interval_minutes=10
    )
    assert lander.tick_deadline_s(s) == (60 * 4 + 60 * 3 + 10) * 60 + lander.RUN_GRACE_S
    assert json.dumps(lander.TICK_RUNNING)


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="process groups")
def test_a_listing_that_fails_mid_stop_still_ends_in_sigkill():
    stubborn = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "print(1, flush=True); time.sleep(60)"
            ),
        ],
        start_new_session=True,
        stdout=subprocess.PIPE,
    )
    try:
        stubborn.stdout.readline()  # SIGTERM is ignored from here
        first = [(stubborn.pid, os.getpgid(stubborn.pid))]
        listings = iter([first])
        lander.stop_descendants(grace=0.5, listing=lambda: next(listings, None))
        assert stubborn.wait(timeout=5) == -signal.SIGKILL
    finally:
        if stubborn.poll() is None:
            os.killpg(stubborn.pid, signal.SIGKILL)
            stubborn.wait()
