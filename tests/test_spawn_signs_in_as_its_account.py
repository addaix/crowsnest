"""A spawned session signs in as the account it is started for, whatever login token the
shell or the tmux server that runs its command line holds."""

import shlex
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
        if "show-environment" not in argv:
            return subprocess.CompletedProcess(argv, 0, "", "")
        # what every session gets, in any locale, and no hang
        assert argv[-1] == "-g" and "-u" in argv and kw["timeout"]
        if isinstance(held, Exception):
            raise held
        if held is None:
            return subprocess.CompletedProcess(argv, 1, "", "no server running")
        shown = b"".join(
            b"%s=%s\n" % (k.encode(), v.encode("utf-8", "surrogateescape"))
            for k, v in held.items()
        )
        shown = (shown + b"-GONE\n").decode(kw["encoding"], kw["errors"])
        return subprocess.CompletedProcess(argv, 0, shown, "")

    return run


def _tmux_line(monkeypatch, held, home):
    """The words of the command line tmux is handed, with a server that holds ``held``."""
    calls = []
    monkeypatch.setattr(spawn_module.subprocess, "run", _server(held, calls))
    spawn_module._tmux_spawner(["claude"], cwd="/repo", name="demo", home=home)
    argv, kw = calls[-1]
    assert argv[:2] == ["tmux", "new-session"]
    return shlex.split(argv[-1]), kw["env"]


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
def test_with_no_answer_from_a_server_the_spawners_own_token_decides(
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


def test_a_token_that_both_hold_stays_for_either_account(monkeypatch, tmp_path):
    """The server holds the very token this process has, under another home. Whose it is
    cannot be told, so neither account loses what may be its only login."""
    monkeypatch.setenv(TOKEN, "mine")
    monkeypatch.setenv(HOME, str(tmp_path / "work"))
    for home, unset in ((None, False), (tmp_path / ".claude", False), ("other", True)):
        home = tmp_path / home if home == "other" else home
        words, _ = _tmux_line(monkeypatch, {TOKEN: "mine"}, home)
        assert _unsets(words, TOKEN) is unset


def test_a_home_spelled_otherwise_keeps_the_spawners_token(monkeypatch, tmp_path):
    (tmp_path / "work").mkdir()
    monkeypatch.setenv(TOKEN, "mine")
    monkeypatch.setenv(HOME, str(tmp_path / "work"))
    other = tmp_path / "WORK"
    if not other.exists():  # a disk that tells letter case apart
        pytest.skip("needs a disk that takes both letter cases for one folder")
    assert spawn_module.child_env(home=other)[TOKEN] == "mine"


def test_one_home_in_two_spellings_is_one_account(monkeypatch, tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "work", target_is_directory=True)
    homes = [tmp_path / "link"]
    if (tmp_path / "WORK").exists():  # a disk that does not tell letter case apart
        homes.append(tmp_path / "WORK")
    for home in homes:
        held = {TOKEN: "t", HOME: str(home)}
        words, _ = _tmux_line(monkeypatch, held, tmp_path / "work")
        assert not _unsets(words, TOKEN)


@pytest.mark.parametrize("odd", [{"ODD": "caf\udce9"}, {HOME: "~nobody-x/h"}])
def test_an_odd_value_on_the_server_stops_no_spawn(monkeypatch, tmp_path, odd):
    words, _ = _tmux_line(monkeypatch, {**odd, TOKEN: "t"}, tmp_path / "work")
    assert _unsets(words, TOKEN)


def test_a_terminal_tab_takes_no_token_into_another_account(monkeypatch, tmp_path):
    """The tab's shell may read a token from its own files: the default account's."""
    scripts = []

    def run(argv, **kw):
        scripts.append(argv[-1])
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(spawn_module.subprocess, "run", run)

    def line(home):
        spawn_module._iterm_spawner(["claude"], cwd="/repo", name="demo", home=home)
        return scripts[-1]

    assert f"-u {TOKEN}" in line(tmp_path / "work")
    assert TOKEN not in line(None)
    monkeypatch.setenv(HOME, str(tmp_path / "work"))  # started by a session of "work"
    assert f"-u {TOKEN}" in line(None)
    assert TOKEN not in line(tmp_path / ".claude")
    monkeypatch.setenv(TOKEN, "mine")  # which has a token of its own
    assert TOKEN not in line(None)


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


@pytest.mark.parametrize("name", spawn_module.credential_vars())
def test_what_picks_an_account_stays_with_it(monkeypatch, tmp_path, name):
    """Every name of the one list, on the line and in what the session would get."""
    held, work = {name: "secret-x", HOME: str(tmp_path / "work")}, tmp_path / "work"
    for home, unset in ((None, True), (tmp_path / "other", True), (work, False)):
        words, _ = _tmux_line(monkeypatch, held, home)
        assert _unsets(words, name) is unset
        assert not any("secret-x" in w for w in words)
        given = spawn_module.child_env(held, home=home)
        assert (name in given) is (home in (None, work))  # `None`: the spawner's own


@pytest.mark.parametrize(
    "name", ["HTTPS_PROXY", "AWS_PROFILE", "CLAUDE_CODE_EFFORT_LEVEL"]
)
def test_what_is_every_sessions_travels_to_any_account(monkeypatch, tmp_path, name):
    held = {name: "x", HOME: str(tmp_path / "work")}
    words, _ = _tmux_line(monkeypatch, held, tmp_path / "other")
    assert not _unsets(words, name)
    assert spawn_module.child_env(held, home=tmp_path / "other")[name] == "x"


def test_the_list_is_the_one_xa_keeps():
    from xa.claude_env import CREDENTIAL_VARS

    assert spawn_module.credential_vars() == tuple(CREDENTIAL_VARS)
    assert {"CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN"} <= set(CREDENTIAL_VARS)
