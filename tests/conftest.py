"""Guards for the whole suite.

No test may post to a live Claude Code session: the switchboard's real transport is
refused for any socket that exists in Claude Code's own socket folder, so a test that forgets to pass
a fake ``deliver`` (or reads the real roster) fails loudly instead of messaging whoever
is running on the machine. ``test_switchboard`` exercises the transport on sockets of its
own, elsewhere, and is unaffected.
"""

from pathlib import Path

import pytest

#: Where Claude Code keeps its sessions' sockets.
LIVE_SOCKETS = "/tmp/cc-socks/"


@pytest.fixture(autouse=True)
def _no_post_to_a_live_session(monkeypatch):
    from crowsnest import switchboard

    real = switchboard.socket_post

    def guarded(session, *args, **kwargs):
        sock = str(getattr(session, "socket", "") or "")
        if sock.startswith(LIVE_SOCKETS) and Path(sock).exists():
            raise AssertionError(
                f"a test tried to post to a live session's socket ({session.socket}): "
                "pass a fake deliver"
            )
        return real(session, *args, **kwargs)

    monkeypatch.setattr(switchboard, "socket_post", guarded)


@pytest.fixture(autouse=True)
def _no_lander_switch_from_the_forge(monkeypatch):
    """The merge hook asks the forge whether a repository lands through its lander (#304):
    no test reaches the forge for that; a test that wants it on passes ``lander_on``."""
    from crowsnest import dependsguard

    monkeypatch.setattr(dependsguard, "_lander_on", lambda repo_spec: False)


@pytest.fixture(autouse=True)
def _no_real_usage_log(monkeypatch, tmp_path):
    """The status-line usage logs are the machine's own: a test reads a folder of its own."""
    monkeypatch.setenv("CLAUDE_USAGE_DIR", str(tmp_path / "usage-logs"))


@pytest.fixture(autouse=True)
def _no_reading_the_developers_tmux(monkeypatch):
    """The reaper reads each session's tmux pane (#377): no test reads the panes of the
    machine running it; a test of the reader passes its own ``tmux=``."""
    from crowsnest import guard

    monkeypatch.setattr(guard, "peek_tmux", lambda: lambda session: None)


@pytest.fixture(autouse=True)
def _no_reading_the_developers_memory(monkeypatch):
    """The spawn gate reads memory where there is no ``/proc`` (#381): a test sees no
    figure from ``ps.memory`` unless it passes ``read=``, so it never depends on how full
    the machine running it is."""
    import functools

    from crowsnest import guard

    monkeypatch.setattr(
        guard, "memory_now", functools.partial(guard.memory_now, read=lambda: {})
    )


@pytest.fixture(autouse=True)
def _no_gate_folder_outside_the_tests(monkeypatch, tmp_path_factory):
    """Where ``/tmp`` is held in memory a lander's gate gets a folder on disk (#717), and
    empties it: in a test, never the machine's own."""
    from crowsnest import gatehost

    monkeypatch.setattr(gatehost, "ON_DISK", str(tmp_path_factory.getbasetemp()))


@pytest.fixture(autouse=True)
def _no_reading_the_runners_memory_limit(monkeypatch):
    """A spawn takes on the limit it runs under (#723): a suite run inside a limited
    session behaves as one run outside. A test of the reader passes its own ``proc=``."""
    from crowsnest import memlimit

    real = memlimit.own_limit
    monkeypatch.setattr(
        memlimit,
        "own_limit",
        lambda *, proc=None, **kw: real(proc=proc, **kw) if proc else 0,
    )


@pytest.fixture(autouse=True)
def _no_real_action_keys(monkeypatch, tmp_path):
    """Held actions' keys are secrets kept in the courier's own folder: every test keeps
    them in a folder of its own, never the machine's."""
    from crowsnest import courier

    real = courier.action_keys_dir
    home = tmp_path / "home"

    def keys_dir(store, *, home_=None):
        return real(store, home=home)

    keys_dir.__wrapped__ = real  # the real one, for the test of its default
    monkeypatch.setattr(courier, "action_keys_dir", keys_dir)


def pytest_collection_modifyitems(items):
    """Every test that opens a page is marked ``browser``: ``pytest -m browser``."""
    for item in items:
        if "browser" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.browser)


@pytest.fixture(scope="module")
def browser():
    """A headless Chromium for the tests of one file (``browsers.py``)."""
    from browsers import chromium

    with chromium() as found:
        yield found
