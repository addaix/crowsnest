"""Two accounts of one machine that keep a session of the same name (#788)."""

from __future__ import annotations

import errno
import importlib
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fixtures import registry_record, write_registry

from crowsnest import guard, keep, tools
from crowsnest import watch as _watch

spawn_module = importlib.import_module("crowsnest.spawn")


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    """Homes ``a`` and ``b``, both configured, with ``cn`` running in ``b`` alone."""
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: True)
    a, b = tmp_path / "a", tmp_path / "b"
    (a / "sessions").mkdir(parents=True)
    write_registry(b, registry_record(os.getpid(), "sb", name="cn"))
    config = tmp_path / "config.toml"
    config.write_text(
        "".join(
            f"[[homes]]\nname = '{h.name}'\npath = '{h.as_posix()}'\n" for h in (a, b)
        )
    )
    return a, b, config


def test_revive_with_a_home_does_not_take_another_accounts_session(
    accounts, tmp_path, monkeypatch
):
    a, _, config = accounts
    calls = []

    def spawn(name, **k):
        calls.append(k["home"])
        return {"pid": 0, "session_id": "", "how": "a test"}

    monkeypatch.setattr(spawn_module, "spawn", spawn)
    monkeypatch.setattr(guard, "notify", lambda *a, **k: True)
    given = {"cwd": str(tmp_path), "config": config, "spawner": lambda *a, **k: None}
    assert tools.revive("cn", home="b", **given)["action"] == "alive" and not calls
    assert tools.revive("cn", home="a", **given)["action"] == "failed"
    assert [c.name for c in calls] == ["a"]
    # with no home named, a session of the name anywhere here is it, as before
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(a))
    assert tools.revive("cn", **given)["action"] == "alive" and len(calls) == 1


def test_keep_with_a_home_restarts_its_own_accounts_session(accounts, tmp_path):
    a, _, config = accounts
    started = []

    def restart(name):
        started.append(name)
        return {"action": "failed", "pid": 0, "how": "a test"}

    given = {
        "cwd": str(tmp_path),
        "config": config,
        "store": keep.dflt_store(tmp_path / "keep"),
        "restart": restart,
        "notify": lambda *a: True,
        "set_aside": lambda name: "",
    }
    assert tools.keep("cn", home="b", **given)["action"] == "alive" and not started
    assert tools.keep("cn", home="a", **given)["action"] == "failed"
    assert started == ["cn"]
    # b's session running does not end a's outage: a's tries still back off
    assert tools.keep("cn", home="b", **given)["action"] == "alive"
    assert tools.keep("cn", home="a", **given)["action"] == "waiting"
    (down,) = keep.down(given["store"])
    assert down["home"] == str(a.resolve()) and down["tries"] == 1
    # and closing one on purpose leaves the other kept
    assert tools.keep("cn", home="a", off=True, **given)["action"] == "off"
    assert tools.keep("cn", home="a", **given)["action"] == "off"
    assert tools.keep("cn", home="b", **given)["action"] == "alive"


def test_a_session_kept_with_no_home_keeps_its_document(tmp_path):
    store = {"cn": {"state": "gave_up", "tries": 8, "down_since": "2026-01-01T00:00:00Z"}}
    out = keep.tick("cn", live=lambda n: None, restart=lambda n: {}, store=store)
    assert out["action"] == "gave_up" and list(store) == ["cn"]
    assert "home" not in store["cn"]
    assert keep.line(store["cn"]).endswith("--reset")
    # the first tick that names an account goes on with the document that is there
    out = keep.tick(
        "cn", live=lambda n: None, restart=lambda n: {}, store=store, home="/a"
    )
    assert out["action"] == "gave_up" and list(store) == ["cn"]
    assert "--home" in keep.line(store["cn"]) and "/a" not in keep.line(store["cn"])


def test_the_longest_name_has_a_key_in_a_second_account(tmp_path):
    store = keep.dflt_store(tmp_path)
    name = "n" * 64
    for home in ("/a", "/b"):
        keep.switch(name, on=False, store=store, home=home)
    assert len(store) == 2


def test_a_cursor_that_cannot_be_written_leaves_nothing_behind(tmp_path, monkeypatch):
    path = tmp_path / "w" / "cursor.json"
    _watch.write_cursor(path, {"at": 1})

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(_watch.json, "dump", full)
    with pytest.raises(OSError, match="No space"):
        _watch.write_cursor(path, {"at": 2})
    assert [p.name for p in path.parent.iterdir()] == ["cursor.json"]
    assert json.loads(path.read_text()) == {"at": 1}


def test_an_outage_that_ends_is_noted_in_its_own_document():
    store = {}
    kept = {"store": store, "home": "/h/a", "restart": lambda name: {"how": "no"}}
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    keep.tick("cn", live=lambda name: None, now=at, **kept)
    keep.tick(
        "cn", live=lambda name: SimpleNamespace(pid=7), now=at + timedelta(days=1), **kept
    )
    assert set(store) == {"cn"} and "down_since" not in store["cn"]
