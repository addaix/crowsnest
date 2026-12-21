"""``tell --home``: a typo is refused, a ``[[homes]]`` name reads that home, and a name a
local and a remote home share is refused rather than read as elsewhere (#589)."""

from __future__ import annotations

import json
from functools import partial

import pytest
from fixtures import alive, demo_home

from crowsnest import switchboard, tools
from crowsnest.__main__ import main


@pytest.fixture
def sent(monkeypatch):
    from crowsnest.registry import live_sessions

    monkeypatch.setattr(tools, "live_sessions", partial(live_sessions, is_alive=alive))
    got = []
    monkeypatch.setattr(switchboard, "socket_post", lambda s, text: got.append(s.label))
    return got


def _config(tmp_path, monkeypatch, body):
    path = tmp_path / "config.toml"
    path.write_text(body)
    monkeypatch.setenv("CROWSNEST_CONFIG", str(path))
    return path


def run(capsys, *argv):
    try:
        main(["tell", *argv])
        code = 0
    except SystemExit as exc:
        code = exc.code
    return code, capsys.readouterr().out.strip()


@pytest.mark.parametrize("given", ["nosuchword", "./no-such-folder", "/no/such/home"])
def test_a_home_that_is_no_name_and_no_folder_is_refused_not_no_session(
    tmp_path, monkeypatch, capsys, sent, given
):
    _config(tmp_path, monkeypatch, "")
    code, out = run(capsys, "fixer", "--text", "hi", "--home", given, "--json")
    got = json.loads(out)
    assert (code, got["reason"]) == (2, "refused")
    assert given in got["why"] and sent == []


def test_a_homes_name_reads_that_home(tmp_path, monkeypatch, capsys, sent):
    home = demo_home(tmp_path)
    _config(
        tmp_path, monkeypatch, f'[[homes]]\nname = "main"\npath = "{home.as_posix()}"\n'
    )
    code, out = run(capsys, "fixer", "--text", "hi", "--home", "main", "--json")
    assert code == 0 and json.loads(out)["to"] == "fixer@main" and sent == ["fixer"]


def test_a_path_still_reads_that_folder(tmp_path, monkeypatch, capsys, sent):
    home = demo_home(tmp_path)
    _config(tmp_path, monkeypatch, "")
    code, _ = run(capsys, "fixer", "--text", "hi", "--home", str(home), "--json")
    assert code == 0 and sent == ["fixer"]


def test_a_name_shared_by_a_local_and_a_remote_home_is_refused(
    tmp_path, monkeypatch, capsys, sent
):
    home = demo_home(tmp_path)
    synced = tmp_path / "synced" / ".claude"
    synced.mkdir(parents=True)
    local = tmp_path / "local" / ".claude"
    local.parent.mkdir()
    home.rename(local)
    _config(
        tmp_path,
        monkeypatch,
        f'[[homes]]\npath = "{local.as_posix()}"\n\n[[homes]]\npath = "{synced.as_posix()}"\nremote = true\n',
    )
    code, out = run(capsys, "fixer@.claude", "--text", "hi", "--all-homes", "--json")
    got = json.loads(out)
    assert (code, got["reason"]) == (2, "refused"), got
    assert "own name" in got["why"] and sent == []


def test_a_session_at_a_home_with_the_same_home_given(
    tmp_path, monkeypatch, capsys, sent
):
    home = demo_home(tmp_path)
    _config(
        tmp_path, monkeypatch, f'[[homes]]\nname = "main"\npath = "{home.as_posix()}"\n'
    )
    code, _ = run(capsys, "fixer@main", "--text", "hi", "--home", "main", "--json")
    assert code == 0 and sent == ["fixer"]
    code, out = run(capsys, "fixer@other", "--text", "hi", "--home", "main", "--json")
    assert (code, json.loads(out)["reason"]) == (2, "refused")


def test_a_bare_word_naming_a_folder_here_says_how_to_name_it(
    tmp_path, monkeypatch, capsys, sent
):
    _config(tmp_path, monkeypatch, "")
    (tmp_path / "claude").mkdir()
    monkeypatch.chdir(tmp_path)
    code, out = run(capsys, "fixer", "--text", "hi", "--home", "claude", "--json")
    assert code == 2 and "./claude" in json.loads(out)["why"]
