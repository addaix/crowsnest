"""Held actions are refused where they cannot run: Windows (no POSIX process groups or
file modes). These run on every platform, the platform check stood in for."""

import io

import pytest

from crowsnest import courier, intents
from crowsnest.__main__ import main
from crowsnest.config import courier_settings


@pytest.fixture
def on_windows(monkeypatch):
    monkeypatch.setattr(courier, "actions_supported", lambda: False)


def test_actions_are_a_config_error_and_hold_refuses_on_windows(
    on_windows, tmp_path, monkeypatch, capsys
):
    config = tmp_path / "config.toml"
    config.write_text(
        f"[courier]\nremote = '{tmp_path / 'db'}'\n\n"
        "[courier.actions]\npost = ['/usr/local/bin/sometool', 'release']\n"
    )
    with pytest.raises(ValueError, match="held actions run on Linux and macOS only"):
        courier_settings(path=config)
    with pytest.raises(ValueError, match="held actions run on Linux and macOS only"):
        intents.hold_action("post", "draft-12", "Publish it.", store=tmp_path / "db")
    config.write_text(f"[courier]\nremote = '{tmp_path / 'db'}'\n")
    monkeypatch.setenv("CROWSNEST_CONFIG", str(config))
    monkeypatch.setattr("sys.stdin", io.StringIO("Publish it."))
    with pytest.raises(SystemExit) as code:
        main(["intent", "hold", "post", "draft-12"])
    assert code.value.code == 2
    (line,) = capsys.readouterr().err.strip().splitlines()
    assert courier.ACTIONS_POSIX_ONLY in line
    assert not (tmp_path / "db" / "intents").exists()
