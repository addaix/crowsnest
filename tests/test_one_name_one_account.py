"""A machine runs one session of a name: ``keep`` and ``revive`` of one account say when it
runs in another, start nothing, and count no try (#788)."""

from __future__ import annotations

import functools
import os
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fixtures import registry_record, write_registry
from test_keep import T0, Fake

from crowsnest import guard, keep, tools
from crowsnest.__main__ import keep as cli_keep
from crowsnest.__main__ import revive as cli_revive

WHY = "lookout is running in the account 'b', and a machine runs one session of a name: nothing was started."


@pytest.fixture
def homes(tmp_path, monkeypatch):
    """Accounts ``a`` and ``b`` on this machine; ``homes(b="lookout")`` runs one there."""
    monkeypatch.setattr(guard, "claude_alive", lambda pid: True)
    config = tmp_path / "config.toml"
    config.write_text(
        "".join(
            f"[[homes]]\nname = '{n}'\npath = '{(tmp_path / n).as_posix()}'\n"
            for n in ("a", "b")
        )
    )
    monkeypatch.setenv("CROWSNEST_CONFIG", str(config))

    def running(**names):
        for home, pid in (("a", os.getppid()), ("b", os.getpid())):
            (tmp_path / home / "sessions").mkdir(parents=True)
            if home in names:
                session = f"{home * 8}-1111-2222-3333-444444444444"
                rec = registry_record(pid, session, cwd=str(tmp_path), name=names[home])
                write_registry(tmp_path / home, rec)
        return config

    return running


def _never(*args, **kwargs):
    pytest.fail("started one")


def test_revive_of_one_account_does_not_take_anothers_for_it(homes, tmp_path):
    config = homes(b="lookout")
    ask = {"cwd": str(tmp_path), "config": config, "spawner": _never}
    out = tools.revive("lookout", home="a", **ask)
    assert (out["action"], out["pid"], out["how"]) == ("elsewhere", 0, WHY)
    # in its own account, or with none named, it is the one
    for home in ("b", None):
        assert tools.revive("lookout", home=home, **ask)["action"] == "alive"


@pytest.mark.parametrize("other", ["other", "lookout"])
def test_revive_finds_its_own_beside_anothers(homes, tmp_path, other):
    config = homes(a="lookout", b=other)
    here, elsewhere = guard.running_as("lookout", home="a", config=config)
    assert here.pid == os.getppid() and elsewhere is None
    out = tools.revive(
        "lookout", home="a", cwd=str(tmp_path), config=config, spawner=_never
    )
    assert out["action"] == "alive"


def test_keep_of_one_account_starts_nothing_beside_anothers(homes, tmp_path):
    config, pushes = homes(b="lookout"), []
    ask = {
        "cwd": str(tmp_path),
        "config": config,
        "restart": _never,
        "set_aside": _never,
        "notify": lambda title, body: pushes.append((title, body)),
    }
    out = tools.keep("lookout", home="a", rewatch_too=True, **ask)
    assert out["action"] == "elsewhere" and out["elsewhere"]["why"] == WHY
    assert "tries" not in out and "rewatch" not in out and tools.kept_down() == []
    ((title, body),) = pushes
    assert title == "lookout runs in another account" and body.startswith(WHY)
    assert tools.keep("lookout", home="b", **ask)["action"] == "alive"


def test_a_dead_record_with_the_others_pid_is_not_its_own(homes, tmp_path, monkeypatch):
    from crowsnest import vanished

    config = homes(b="lookout")
    dead = registry_record(os.getpid(), "dead", cwd=str(tmp_path), name="lookout")
    write_registry(tmp_path / "a", {**dead, "procStart": "long ago"})
    monkeypatch.setattr(vanished, "pid_reused", lambda pid, start: start == "long ago")
    here, elsewhere = guard.running_as("lookout", home="a", config=config)
    assert here is None and elsewhere.home == "b"


def test_a_callers_own_look_is_the_only_one(homes, tmp_path):
    out = tools.keep(
        "lookout",
        home="a",
        cwd=str(tmp_path),
        config=homes(b="lookout"),
        live=lambda name: None,
        restart=lambda name: {"action": "resumed", "pid": 42},
        set_aside=lambda name: "",
    )
    assert out["action"] == "restarted"


def test_the_command_says_which_account(homes, tmp_path, monkeypatch):
    homes(b="lookout")
    assert (
        cli_revive("lookout", cwd=str(tmp_path), home="a")
        == f"lookout: not started. {WHY}"
    )
    monkeypatch.setattr(guard, "notify", lambda *a, **k: True)
    said = cli_keep("lookout", cwd=str(tmp_path), home="a", quiet=True)
    assert said == f"lookout: not started. {WHY}"
    assert cli_keep("lookout", cwd=str(tmp_path), home="a", quiet=True) is None


class Two(Fake):
    """``cn-mac`` runs in another account while ``away``."""

    away = True

    def tick(self, at, **options):
        there = lambda name: "it runs in 'b'" if self.away else ""
        return super().tick(at, elsewhere=there, **options)


def test_a_name_in_another_account_is_no_try_and_no_storm():
    f = Two()
    outs = [f.tick(T0 + timedelta(minutes=m)) for m in range(150)]
    assert {o["action"] for o in outs} == {"elsewhere"} and f.restarts == 0
    assert sum(o["news"] for o in outs) == 3  # once an hour
    assert f.pushes == ["cn-mac runs in another account"]
    f.away = False  # the other one has ended: this one starts at once
    assert f.tick(T0 + timedelta(minutes=151))["action"] == "restarted"


def test_the_two_accounts_keepers_do_not_set_each_other_off():
    """They share one document: the other's finds its own running each minute."""
    f, b = Two(), Fake(up=True)
    b.store, b.pushes = f.store, f.pushes
    news = 0
    for m in range(50):
        news += f.tick(T0 + timedelta(minutes=m))["news"]
        assert b.tick(T0 + timedelta(minutes=m, seconds=30))["action"] == "alive"
    assert news == 1 and f.pushes == ["cn-mac runs in another account"]
    assert keep.down(f.store) == []


def test_two_keepers_of_a_session_that_dies_each_time_still_back_off():
    """Up for 45 seconds after each start, in whichever account started it."""
    a, up = Two(), {"where": "", "till": T0}

    def tick(me, at):
        def restart(name):
            a.restarts += 1
            up.update(where=me, till=at + timedelta(seconds=45))
            return {"action": "resumed", "pid": 42, "session_url": "u"}

        where = up["where"] if at < up["till"] else ""
        running = SimpleNamespace(pid=42, session_url="u")
        return keep.tick(
            "cn-mac",
            live=lambda n: running if where == me else None,
            elsewhere=lambda n: "it runs there" if where and where != me else "",
            restart=restart,
            notify=lambda title, body: a.pushes.append(title),
            store=a.store,
            now=at,
        )

    for m in range(180):
        tick("a", T0 + timedelta(minutes=m))
        tick("b", T0 + timedelta(minutes=m, seconds=30))
    assert a.restarts == keep.DFLT_GIVE_UP_AFTER
    assert a.store["cn-mac"]["state"] == "gave_up"
    assert {"cn-mac is down", "cn-mac is down: stopped trying"} <= set(a.pushes)


def test_a_keeper_that_looks_each_hour_says_it_once():
    f = Two()
    for h in range(24):
        f.tick(T0 + timedelta(hours=h))
    f.tick(T0 + timedelta(hours=35))  # and after a night asleep
    assert len(f.pushes) == 1
    f.tick(T0 + timedelta(hours=80))
    assert len(f.pushes) == 2


def test_another_account_and_a_clock_set_back_are_news():
    f = Two()
    f.tick(T0)
    assert f.tick(T0 - timedelta(hours=9))["news"]  # not silent until it catches up
    assert not f.tick(T0 - timedelta(hours=8, minutes=59))["news"]
    out = keep.tick(
        "cn-mac",
        live=lambda n: None,
        restart=_never,
        notify=lambda title, body: f.pushes.append(body),
        elsewhere=lambda n: "it runs in 'c'",
        store=f.store,
        now=T0 - timedelta(hours=8, minutes=58),
    )
    assert out["news"] and f.pushes[-1].startswith("it runs in 'c'")


def _look(me, where, at, *, store, notify, starts=False, login=None):
    """One tick of the keeper of ``me``, while ``n`` runs in the account ``where``."""
    return keep.tick(
        "n",
        live=lambda n: SimpleNamespace(pid=4) if where == me else None,
        elsewhere=lambda n: f"in {where}" if where and where != me else "",
        restart=lambda n: {"action": "resumed" if starts else "x", "pid": 4},
        notify=notify,
        login=login,
        store=store,
        now=at,
    )


def _hours(where_at, *, hours, keepers="a", login=None, sends=None):
    """The titles pushed by keepers that look each minute at a name running in
    ``where_at(minute)``, and never starting again. ``sends(minute, title)`` says whether
    a push goes out (each does without it); one that does not is not listed."""
    pushes, store = [], {}

    def notify(m, title, body):
        out = sends(m, title) if sends else True
        if out:
            pushes.append(title)
        return out

    for m in range(hours * 60):
        for k, me in enumerate(keepers):
            _look(
                me,
                where_at(m),
                T0 + timedelta(minutes=m, seconds=20 * k),
                store=store,
                notify=functools.partial(notify, m),
                login=functools.partial(login, m) if login else None,
            )
    return pushes


AWAY, DOWN, STOPPED = (
    "n runs in another account",
    "n is down",
    "n is down: stopped trying",
)


def test_the_last_push_is_what_is_so():
    # down, five minutes in the other account, and down again: said again
    said = _hours(lambda m: "b" if 8 <= m < 13 else None, hours=4)
    assert said == [DOWN, AWAY, DOWN, STOPPED]
    # told that it runs in b; then it is down; then it runs in b again the same day
    said = _hours(lambda m: "b" if m < 60 or m >= 400 else None, hours=15)
    assert said == [AWAY, DOWN, STOPPED, AWAY]
    # the same about a login that has gone
    said = _hours(
        lambda m: "b" if 3 <= m < 8 else None,
        hours=10,
        login=lambda m: {"ok": m < 1, "why": "no login"},
    )
    lost = "n is down: not logged in"
    assert said == [lost, AWAY, lost]


def test_a_name_that_changes_account_all_day_is_said_once_for_each():
    said = _hours(lambda m: "ab"[(m // 120) % 2], hours=24, keepers="ab")
    assert said == [AWAY, AWAY]


def test_a_push_that_fails_is_not_tried_each_time_the_account_changes():
    tried = []
    out = _hours(
        lambda m: "ab"[(m // 20) % 2],
        hours=12,
        keepers="ab",
        sends=lambda m, title: bool(tried.append(title)),
    )
    assert out == [] and 5 < len(tried) < 40


@pytest.mark.parametrize("back, answer", [(65, ["n is running again"]), (1500, [])])
@pytest.mark.parametrize("lost_login", [True, False])
def test_an_alarm_whose_answer_was_never_sent_does_not_hide_the_next(
    lost_login, back, answer
):
    # told that it is down; five minutes in b with the network off; a day in a, which is
    # said once the network is back (at ``back``); down again
    first = "n is down: not logged in" if lost_login else DOWN
    said = _hours(
        lambda m: None if m < 60 else "b" if m < 65 else "a" if m < 1500 else None,
        hours=26,
        login=(lambda m: {"ok": False, "why": "no login"}) if lost_login else None,
        sends=lambda m, title: not 60 <= m < back,
    )
    assert said == [first, *answer, first]


def test_an_outage_that_began_with_the_network_off_is_said_after_it():
    # in b (told), down and then in b again with the network off, down with it back
    said = _hours(
        lambda m: "b" if m < 60 or 400 <= m < 420 else None,
        hours=8,
        sends=lambda m, title: not 60 <= m < 420,
    )
    assert said == [AWAY, DOWN]


def test_an_outage_ends_when_the_name_runs_elsewhere():
    f = Two(works=False)
    f.away = False
    for m in range(300):
        f.tick(T0 + timedelta(minutes=m))
    assert f.store["cn-mac"]["state"] == "gave_up"
    f.away = True
    assert f.tick(T0 + timedelta(minutes=301))["action"] == "elsewhere"
    assert keep.down(f.store) == []
    f.away, f.works = False, True  # and no --reset is needed after it
    assert f.tick(T0 + timedelta(minutes=302))["action"] == "restarted"


def test_a_push_that_failed_is_tried_again():
    store, sent = {}, []
    for m, works in enumerate((False, True, True, True)):
        keep.tick(
            "cn-mac",
            live=lambda n: None,
            restart=_never,
            notify=lambda t, b, works=works: sent.append(works) or works,
            elsewhere=lambda n: "it runs in 'b'",
            store=store,
            now=T0 + timedelta(minutes=m),
        )
    assert sent == [False, True]


def test_a_push_that_keeps_failing_is_tried_less_and_less_often():
    store, sent = {}, []
    for m in range(180):
        keep.tick(
            "cn-mac",
            live=lambda n: None,
            restart=_never,
            notify=lambda t, b: bool(sent.append(t)),
            elsewhere=lambda n: "it runs in 'b'",
            store=store,
            now=T0 + timedelta(minutes=m),
        )
    assert 5 < len(sent) < 15


def test_one_that_registered_there_since_the_look_is_no_try():
    f = Fake()
    f.restart = lambda name: {"action": "elsewhere", "pid": 0, "how": "it runs in 'b'"}
    out = f.tick(T0)
    assert out["action"] == "elsewhere" and "tries" not in out
    assert keep.down(f.store) == []
