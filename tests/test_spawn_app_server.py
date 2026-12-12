"""A machine that serves apps (`[guard] serves_apps`) takes a new session only when the
session says why it runs there: it services an app, or the owner asked for it."""

from __future__ import annotations

import sys

import pytest

from crowsnest import guard
from crowsnest.config import GuardSettings, guard_settings
from crowsnest.guard import SpawnRefused, app_server_gate
from crowsnest.spawn import spawn

spawn_module = sys.modules["crowsnest.spawn"]


class Started(Exception):
    """Raised by the fake spawner: the gates let the spawn through."""


def _app_server(tmp_path, monkeypatch, *, serves_apps=True):
    config = tmp_path / "config.toml"
    config.write_text(
        f'[guard]\nprotect = ["lookout"]\nserves_apps = {str(serves_apps).lower()}\n'
    )
    monkeypatch.setattr(guard, "gate", lambda *a, **k: None)

    def started(*a, **k):
        raise Started

    monkeypatch.setattr(spawn_module, "default_spawner", lambda: (started, "tmux"))
    monkeypatch.setattr(spawn_module, "tmux_session_exists", lambda name: False)
    return config


def _spawn(config, tmp_path, name="worker", **kw):
    return spawn(
        name, cwd=str(tmp_path), home=tmp_path / "h", config=config, wait=0.1, **kw
    )


def test_the_gate_refuses_a_session_with_no_reason_only_on_an_app_server():
    on = GuardSettings(serves_apps=True, protect=frozenset({"lookout"}))
    with pytest.raises(SpawnRefused, match="serves apps"):
        app_server_gate("worker", settings=on)
    app_server_gate("worker", settings=on, for_app="nightly import")
    app_server_gate("worker", settings=on, owner_asked="run it here")
    app_server_gate("lookout", settings=on)
    app_server_gate("worker", settings=GuardSettings())
    with pytest.raises(SpawnRefused):
        app_server_gate("worker", settings=on, for_app="   ", owner_asked=" ")


def test_a_new_session_without_a_reason_is_refused_before_anything_starts(
    tmp_path, monkeypatch
):
    config = _app_server(tmp_path, monkeypatch)
    with pytest.raises(SpawnRefused, match="--for-app"):
        _spawn(config, tmp_path)


def test_a_session_that_says_why_it_runs_there_goes_ahead(tmp_path, monkeypatch):
    config = _app_server(tmp_path, monkeypatch)
    with pytest.raises(Started):
        _spawn(config, tmp_path, owner_asked="run it here")


def test_a_resume_and_the_lookout_are_not_asked(tmp_path, monkeypatch):
    config = _app_server(tmp_path, monkeypatch)
    with pytest.raises(Started):
        _spawn(config, tmp_path, resume="0123")
    with pytest.raises(Started):
        _spawn(config, tmp_path, name="lookout")


def test_off_by_default(tmp_path, monkeypatch):
    config = _app_server(tmp_path, monkeypatch, serves_apps=False)
    with pytest.raises(Started):
        _spawn(config, tmp_path)
    assert GuardSettings().serves_apps is False


def test_a_caller_with_its_own_spawner_is_not_asked(tmp_path, monkeypatch):
    config = _app_server(tmp_path, monkeypatch)

    def own(*a, **k):
        raise Started

    with pytest.raises(Started):
        _spawn(config, tmp_path, spawner=own)


def test_the_config_reads_serves_apps(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[guard]\nserves_apps = "yes"\n')
    with pytest.raises(ValueError, match="serves_apps must be true or false"):
        guard_settings(path=path)


def test_the_cli_passes_its_reasons_through(monkeypatch):
    from crowsnest import __main__ as cli

    got = {}

    def fake(name, **kw):
        got.update(kw)
        return {"name": name, "pid": 1, "session_id": "s", "how": "tmux", "home": ""}

    monkeypatch.setattr(cli, "_spawn", fake)
    monkeypatch.setattr(cli.tools, "dispatch_overlap", lambda *a, **k: {})
    cli.spawn("n", cwd="/x", for_app="nightly import", owner_asked="yes, run it here")
    assert (got["for_app"], got["owner_asked"]) == ("nightly import", "yes, run it here")


def test_a_callers_own_gate_does_not_skip_the_machines_role(tmp_path, monkeypatch):
    """A restart gate (revive's) measures memory; it must not let a new session past."""
    config = _app_server(tmp_path, monkeypatch)
    with pytest.raises(SpawnRefused, match="serves apps"):
        _spawn(config, tmp_path, gate=lambda *a, **k: None)


def test_a_schedule_carries_its_reason_into_each_run():
    from crowsnest.schedule import spawn_argv

    argv = spawn_argv("w", cwd="/w", prompt="p", for_app="nightly import")
    assert "--for-app=nightly import" in argv and argv[-1] == "--prompt=p"
    assert not any(a.startswith("--owner-asked") for a in argv)


def test_a_schedule_on_an_app_server_needs_a_reason_when_added(tmp_path, monkeypatch):
    from crowsnest import tools

    config = _app_server(tmp_path, monkeypatch)
    with pytest.raises(SpawnRefused, match="serves apps"):
        tools.schedule_add("w", cwd=str(tmp_path), prompt="p", every="1d", config=config)
