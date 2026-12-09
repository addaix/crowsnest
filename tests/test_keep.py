"""The keeper (#561): a session kept running with backoff, a cap and pushes, never
restarted beside a live one, never in a storm."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from crowsnest import keep, tools

T0 = datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc)


class Fake:
    """A session that is up or not, a restart that works or not, and what was pushed."""

    def __init__(self, *, up=False, works=True):
        self.up, self.works = up, works
        self.restarts, self.pushes, self.store = 0, [], {}

    def live(self, name):
        return SimpleNamespace(pid=42, session_url="u") if self.up else None

    def restart(self, name):
        self.restarts += 1
        if not self.works:
            return {"action": "failed", "pid": 0, "how": "exited at once"}
        self.up = True
        return {"action": "resumed", "pid": 42, "session_url": "u"}

    def tick(self, at, **options):
        return keep.tick(
            "cn-mac",
            live=self.live,
            restart=self.restart,
            notify=lambda title, body: self.pushes.append(title),
            store=self.store,
            now=at,
            **options,
        )


def test_a_running_session_is_left_alone_and_costs_no_restart():
    f = Fake(up=True)
    out = f.tick(T0)
    assert out["action"] == "alive" and out["state"] == "up" and f.restarts == 0
    assert keep.down(f.store) == []


def test_a_session_that_is_not_running_is_restarted_once():
    f = Fake()
    out = f.tick(T0)
    assert out["action"] == "restarted" and f.restarts == 1 and out["state"] == "up"
    assert f.tick(T0 + timedelta(minutes=1))["action"] == "alive"
    assert f.pushes == []  # one quiet restart wakes nobody


def test_failures_back_off_push_once_and_then_stop():
    f = Fake(works=False)
    at, actions = T0, []
    for _ in range(200):  # three hours of minutely ticks
        actions.append(f.tick(at)["action"])
        at += timedelta(minutes=1)
    assert f.restarts == keep.DFLT_GIVE_UP_AFTER  # never a storm, never forever
    assert actions.count("waiting") > 60
    assert f.pushes == ["cn-mac is down", "cn-mac is down: stopped trying"]
    [doc] = keep.down(f.store)
    assert doc["state"] == "gave_up" and "--reset" in keep.line(doc)


def test_a_session_that_comes_up_and_dies_at_once_still_backs_off():
    f = Fake()

    def dies(name):
        f.restarts += 1
        return {"action": "resumed", "pid": 42}  # it said it started; it is not up

    at = T0
    for _ in range(30):
        keep.tick(
            "cn-mac",
            live=f.live,
            restart=dies,
            notify=lambda title, body: f.pushes.append(title),
            store=f.store,
            now=at,
        )
        at += timedelta(minutes=1)
    assert f.restarts <= 5  # 1, 2, 4, 8, 16 minutes apart: not thirty restarts
    assert "cn-mac is down" in f.pushes


def test_back_after_an_alert_says_so_once_it_has_held():
    f = Fake(works=False)
    at = T0
    while not f.pushes:
        f.tick(at)
        at += timedelta(minutes=1)
    f.works = True
    while f.restarts < 4:
        f.tick(at)
        at += timedelta(minutes=1)
    assert f.tick(at)["action"] == "alive"
    assert "cn-mac is running again" not in f.pushes  # not yet: it has to hold
    f.tick(at + timedelta(seconds=keep.DFLT_STABLE_AFTER_S + 1))
    assert f.pushes[-1] == "cn-mac is running again"
    assert keep.down(f.store) == []


def test_reset_tries_again_and_off_stops_keeping():
    f = Fake(works=False)
    at = T0
    for _ in range(300):
        f.tick(at)
        at += timedelta(minutes=1)
    assert f.tick(at)["action"] == "gave_up"
    keep.reset("cn-mac", store=f.store, now=at)
    f.works = True
    assert f.tick(at)["action"] == "restarted"
    keep.switch("cn-mac", on=False, store=f.store, now=at)
    f.up = False
    assert f.tick(at + timedelta(minutes=5))["action"] == "off"
    assert keep.down(f.store) == []  # closed on purpose is not down


def test_a_pane_that_must_stay_counts_as_a_failed_try_and_restarts_nothing():
    f = Fake()

    def keeps(name):
        raise ValueError("a claude process runs in tmux session 'cn-mac'")

    out = keep.tick(
        "cn-mac", live=f.live, restart=f.restart, set_aside=keeps, store=f.store, now=T0
    )
    assert out["action"] == "failed" and f.restarts == 0
    assert "claude process runs" in out["last_error"]


def test_a_name_that_is_not_one_is_refused():
    with pytest.raises(ValueError):
        keep.tick("../x", live=lambda n: None, restart=lambda n: {}, store={}, now=T0)


def test_set_aside_pane_never_moves_a_pane_with_claude_in_it(monkeypatch):
    calls = []

    def fake_tmux(*args):
        calls.append(args)
        out = {"display-message": f"{T0.timestamp() - 3600}\n", "list-panes": "101\n"}
        return SimpleNamespace(returncode=0, stdout=out.get(args[0], ""), stderr="")

    monkeypatch.setattr(keep, "_tmux", fake_tmux)
    monkeypatch.setattr(keep.shutil, "which", lambda name: "/usr/bin/tmux")
    with pytest.raises(ValueError, match="claude process"):
        keep.set_aside_pane("cn-mac", now=T0, claude_in=lambda pids: pids == [101])
    assert not any(a[0] == "rename-session" for a in calls)
    assert keep.set_aside_pane("cn-mac", now=T0, claude_in=lambda pids: False) == (
        "cn-mac-stale-20261209T080000"
    )
    assert calls[-1][0] == "rename-session"


def test_set_aside_pane_leaves_a_young_pane_alone(monkeypatch):
    monkeypatch.setattr(
        keep,
        "_tmux",
        lambda *a: SimpleNamespace(
            returncode=0, stdout=f"{T0.timestamp() - 30}\n", stderr=""
        ),
    )
    monkeypatch.setattr(keep.shutil, "which", lambda name: "/usr/bin/tmux")
    with pytest.raises(ValueError, match="still be registering"):
        keep.set_aside_pane("cn-mac", now=T0, claude_in=lambda pids: False)


def test_tools_keep_switches_and_the_page_says_what_is_down(tmp_path):
    store = keep.dflt_store(tmp_path / "keep")
    assert tools.keep("cn-mac", off=True, store=store)["state"] == "off"
    out = tools.keep(
        "cn-mac",
        store=store,
        on=True,
    )
    assert out["action"] == "on"
    out = tools.keep(
        "cn-mac",
        store=store,
        live=lambda n: None,
        restart=lambda n: {"action": "failed", "pid": 0, "how": "not logged in"},
        notify=lambda t, b: False,
        set_aside=lambda n: "",
    )
    assert out["action"] == "failed" and out["last_error"] == "not logged in"
    [doc] = keep.down(store)
    assert keep.line(doc).startswith("cn-mac is not running since")


def test_the_page_shows_a_kept_session_that_is_down_and_nothing_otherwise():
    from crowsnest.report import render_report

    roster = {"sessions": [], "counts": {}}
    plain = render_report(roster, made_at="2026-12-09T08:00:00Z")
    assert "kept-down" not in plain
    page = render_report(
        roster, made_at="2026-12-09T08:00:00Z", down=["cn-mac is not running <b>"]
    )
    assert "kept-down" in page and "cn-mac is not running &lt;b&gt;" in page
    assert (
        page.replace(
            page[
                page.index('<section class="kept-down"') : page.index(
                    "</section>", page.index('<section class="kept-down"')
                )
                + 10
            ],
            "",
        )
        == plain
    )


# The review's cases (#561)


def test_a_session_that_comes_up_and_dies_each_time_is_not_restarted_forever():
    f = Fake()

    def dies(name):
        f.restarts += 1
        return {"action": "resumed", "pid": 42}

    at = T0
    for _ in range(24 * 12):  # a day of five-minute ticks
        keep.tick(
            "cn-mac",
            live=f.live,
            restart=dies,
            notify=lambda title, body: f.pushes.append(title),
            store=f.store,
            now=at,
        )
        at += timedelta(minutes=5)
    assert f.restarts == keep.DFLT_GIVE_UP_AFTER
    assert f.pushes == ["cn-mac is down", "cn-mac is down: stopped trying"]


def test_revive_finding_it_alive_is_no_try_and_no_storm():
    f = Fake()
    pushes = []
    at = T0
    for _ in range(60):  # it runs under another name: our look misses it, revive not
        out = keep.tick(
            "cn-mac",
            live=lambda n: None,
            restart=lambda n: {"action": "alive", "pid": 7, "session_url": "u"},
            notify=lambda title, body: pushes.append(title),
            store=f.store,
            now=at,
        )
        assert out["action"] == "alive" and out["state"] == "up"
        at += timedelta(minutes=5)
    assert pushes == [] and keep.down(f.store) == []


def test_a_pane_is_kept_when_the_process_table_cannot_be_read():
    with pytest.raises(ValueError, match="process table"):
        keep._claude_under([10], table=list)


def test_a_pane_whose_shell_is_alive_is_no_claude():
    # macOS has no /proc: a live pid must never pass for claude (the review's case)
    rows = [(10, 1, "-zsh"), (11, 10, "sleep 100")]
    assert not keep._claude_under([10], table=lambda: rows)
    rows.append(
        (12, 10, "node /h/.npm/lib/node_modules/@anthropic-ai/claude-code/cli.js")
    )
    assert keep._claude_under([10], table=lambda: rows)


def test_tools_keep_refuses_a_fresh_start_with_nowhere_to_start(tmp_path):
    with pytest.raises(ValueError, match="cwd"):
        tools.keep("cn-mac", store=keep.dflt_store(tmp_path / "keep"))


@pytest.mark.skipif(
    __import__("importlib").util.find_spec("fcntl") is None,
    reason="no file lock without fcntl: a timer there runs one tick at a time anyway",
)
def test_two_keep_ticks_at_once_restart_once(tmp_path):
    from crowsnest import locks

    store = keep.dflt_store(tmp_path / "keep")
    with locks.held(keep.keep_dir() / ".cn-mac.lock") as mine:
        assert mine
        out = tools.keep(
            "cn-mac",
            cwd=str(tmp_path),
            store=store,
            live=lambda n: None,
            restart=lambda n: pytest.fail("restarted beside a tick still restarting"),
        )
    assert out["action"] == "busy"
