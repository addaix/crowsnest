"""How a timed-out call's process group is ended (#684, #686)."""

import os
import signal
import subprocess
import sys
import time

import pytest

from crowsnest import lander

pytestmark = pytest.mark.skipif(
    not hasattr(os, "killpg"), reason="Windows has no process groups"
)

HELPER = """
import signal, sys, time
def tidy(*_):
    time.sleep(0.3)
    open(sys.argv[1], "w").write("tidy")
    sys.exit(0)
signal.signal(signal.SIGTERM, tidy)
open(sys.argv[1] + ".up", "w").close()
time.sleep(30)
"""

LEADER = """
import os, subprocess, sys, time
subprocess.Popen([sys.executable, "-c", sys.argv[1], sys.argv[2]])
while not os.path.exists(sys.argv[2] + ".up"):
    time.sleep(0.01)
time.sleep(30)
"""


def _timed_out(argv, *, timeout):
    began = time.monotonic()
    with pytest.raises(lander.LanderError, match="timed out"):
        lander.run_in_group(argv, timeout=timeout)
    return time.monotonic() - began


def test_a_call_that_dies_on_term_costs_no_grace(monkeypatch):
    monkeypatch.setattr(lander._end_own_group, "__kwdefaults__", {"grace": 10.0})
    argv = [sys.executable, "-c", "import time; time.sleep(30)"]
    assert _timed_out(argv, timeout=1.0) < 6


def test_a_helper_cleaning_up_has_the_rest_of_the_grace(tmp_path, monkeypatch):
    monkeypatch.setattr(lander._end_own_group, "__kwdefaults__", {"grace": 10.0})
    mark = tmp_path / "mark"
    argv = [sys.executable, "-c", LEADER, HELPER, str(mark)]
    assert _timed_out(argv, timeout=3.0) < 10
    assert mark.read_text() == "tidy"


def test_a_group_seen_gone_is_sent_nothing(monkeypatch):
    sent = []
    real = os.killpg
    monkeypatch.setattr(os, "killpg", lambda p, s: (sent.append(int(s)), real(p, s)))
    argv = [sys.executable, "-c", "import time; time.sleep(30)"]
    _timed_out(argv, timeout=0.5)
    assert 9 not in sent and 15 in sent


def test_ending_many_groups_kills_only_those_still_there(monkeypatch):
    gone = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True
    )
    sent = []
    real = os.killpg

    def killpg(pgid, sig):
        real(pgid, sig)
        if sig == signal.SIGTERM:
            gone.wait()  # reaped at once, as its own thread does
        if sig:
            sent.append(int(sig))

    monkeypatch.setattr(os, "killpg", killpg)
    lander.end_groups([gone.pid], grace=5)
    assert sent == [signal.SIGTERM]
