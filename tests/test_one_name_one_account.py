"""A machine runs one session of a name: ``keep`` and ``revive`` of one account say when it
runs in another, start nothing, and count no try (#788)."""

from __future__ import annotations

import os
from datetime import timedelta

import pytest
from fixtures import registry_record, write_registry
from test_keep import T0, Fake

from crowsnest import guard, keep, tools
from crowsnest.__main__ import keep as cli_keep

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


def test_revive_finds_its_own_beside_another_name(homes, tmp_path):
    config = homes(a="lookout", b="other")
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


def test_the_command_says_which_account(homes, tmp_path, monkeypatch):
    homes(b="lookout")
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
    for m, works in enumerate((False, True, True)):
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


def test_one_that_registered_there_since_the_look_is_no_try():
    f = Fake()
    f.restart = lambda name: {"action": "elsewhere", "pid": 0, "how": "it runs in 'b'"}
    out = f.tick(T0)
    assert out["action"] == "elsewhere" and "tries" not in out
    assert keep.down(f.store) == []
