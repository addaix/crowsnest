"""A spawned session signs in as the account it is started for, whatever login token the
shell or the tmux server that runs its command line holds."""

import subprocess
import sys
from itertools import pairwise

import pytest

import crowsnest.spawn  # noqa: F401  (the package's `spawn` is the function)
from crowsnest.login import session_env

spawn_module = sys.modules["crowsnest.spawn"]

TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"
HOME = "CLAUDE_CONFIG_DIR"


@pytest.fixture(autouse=True)
def _known_account(monkeypatch, tmp_path):
    """This process: the default account, no token, in a home folder of the test's."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(spawn_module, "DFLT_HOME", tmp_path / ".claude")
    monkeypatch.setattr(spawn_module, "claude_bin", lambda **_: "/v/claude")
    for name in (TOKEN, HOME, "CLAUDE_PROFILE"):
        monkeypatch.delenv(name, raising=False)


def _server(held, calls=None):
    """A fake ``run``: a tmux server whose global environment is ``held``, ``None`` for no
    server, an exception for one that does not answer."""

    def run(argv, **kw):
        if calls is not None:
            calls.append((argv, kw))
        if argv[1] != "show-environment":
            return subprocess.CompletedProcess(argv, 0, "", "")
        if isinstance(held, Exception):
            raise held
        if held is None:
            return subprocess.CompletedProcess(argv, 1, "", "no server running")
        shown = "".join(f"{k}={v}\n" for k, v in held.items()) + "-GONE\n"
        return subprocess.CompletedProcess(argv, 0, shown, "")

    return run


def _tmux_line(monkeypatch, held, home):
    """The words of the command line tmux is handed, with a server that holds ``held``."""
    calls = []
    monkeypatch.setattr(spawn_module.subprocess, "run", _server(held, calls))
    spawn_module._tmux_spawner(["claude"], cwd="/repo", name="demo", home=home)
    argv, kw = calls[-1]
    assert argv[:2] == ["tmux", "new-session"]
    return argv[-1].split(), kw["env"]


def _unsets(words, name):
    return ("-u", name) in pairwise(words)


def test_the_token_of_the_servers_account_stays_out_of_another_accounts_session(
    monkeypatch, tmp_path
):
    words, _ = _tmux_line(monkeypatch, {TOKEN: "t"}, tmp_path / "work")
    assert _unsets(words, TOKEN)
    assert f"{HOME}={(tmp_path / 'work').resolve()}" in words


def test_so_it_does_when_the_spawners_own_account_is_the_other_one(monkeypatch, tmp_path):
    """No ``home``: the child is the spawner's account, which is not the server's."""
    monkeypatch.setenv(HOME, str(tmp_path / "work"))
    words, _ = _tmux_line(monkeypatch, {TOKEN: "t"}, None)
    assert _unsets(words, TOKEN)


@pytest.mark.parametrize("spawner_home", ["", "work"])
def test_the_servers_token_stays_for_a_session_of_its_own_account(
    monkeypatch, tmp_path, spawner_home
):
    """An unattended machine may have no other login than the token its server holds."""
    if spawner_home:  # started from a session of another account
        monkeypatch.setenv(HOME, str(tmp_path / spawner_home))
    words, _ = _tmux_line(monkeypatch, {TOKEN: "t"}, tmp_path / ".claude")
    assert not _unsets(words, TOKEN) and _unsets(words, HOME)

    held = {TOKEN: "t", HOME: str(tmp_path / "work")}
    words, _ = _tmux_line(monkeypatch, held, tmp_path / "work")
    assert not _unsets(words, TOKEN)


@pytest.mark.parametrize("held", [None, subprocess.TimeoutExpired("tmux", 5), OSError()])
def test_with_no_answer_from_a_server_the_spawners_own_account_decides(
    monkeypatch, tmp_path, held
):
    monkeypatch.setenv(TOKEN, "mine")
    words, env = _tmux_line(monkeypatch, held, None)
    assert not _unsets(words, TOKEN) and env[TOKEN] == "mine"  # it starts the server
    words, env = _tmux_line(monkeypatch, held, tmp_path / "work")
    assert _unsets(words, TOKEN) and TOKEN not in env


@pytest.mark.parametrize("held", [{}, {HOME: "/h/other", TOKEN: "theirs"}, None])
@pytest.mark.parametrize("home", [None, "work"])
def test_no_token_is_ever_written_on_the_command_line(monkeypatch, tmp_path, held, home):
    monkeypatch.setenv(TOKEN, "mine")
    words, _ = _tmux_line(monkeypatch, held, home and tmp_path / home)
    assert not any("mine" in w or "theirs" in w or f"{TOKEN}=" in w for w in words)


def test_a_terminal_tab_for_another_account_unsets_the_token(monkeypatch, tmp_path):
    scripts = []

    def run(argv, **kw):
        scripts.append(argv[-1])
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(spawn_module.subprocess, "run", run)
    for home in (tmp_path / "work", None):
        spawn_module._iterm_spawner(["claude"], cwd="/repo", name="demo", home=home)
    assert f"-u {TOKEN}" in scripts[0]
    assert TOKEN not in scripts[1]


def test_the_login_that_is_asked_about_is_the_one_the_session_gets(monkeypatch, tmp_path):
    monkeypatch.setattr(
        spawn_module, "default_spawner", lambda: (spawn_module._tmux_spawner, "tmux")
    )
    run = _server({TOKEN: "t", "PATH": "/bin"})
    env, known = session_env(home=tmp_path / "work", run=run)
    assert known and TOKEN not in env and env["PATH"] == "/bin"
    env, known = session_env(home=tmp_path / ".claude", run=run)
    assert known and env[TOKEN] == "t"
    monkeypatch.setenv(TOKEN, "mine")
    env, known = session_env(home=None, run=_server({HOME: "/h/other", TOKEN: "t"}))
    assert known and TOKEN not in env  # nor the spawner's, which cannot reach it
