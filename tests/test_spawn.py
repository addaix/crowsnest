import json
import os
import re
import shlex
import stat
import subprocess
import sys
import threading
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest
from fixtures import registry_record, write_registry

from crowsnest import registry
from crowsnest.account import CLAUDE_BIN_ENV_VAR
from crowsnest.spawn import (
    ACCOUNT_VARS,
    SESSION_VARS,
    child_env,
    claude_argv,
    default_spawner,
    env_prefix,
    local_argv,
    spawn,
)

spawn_module = sys.modules["crowsnest.spawn"]


def _resolved(path):
    """How child_env spells a home: resolved, so the same test reads on Windows."""
    return str(Path(path).expanduser().resolve())


def test_child_env_strips_every_claude_marker_but_keeps_the_rest():
    given = {
        "CLAUDECODE": "1",
        "CLAUDE_CODE_SESSION_ID": "s1",
        "CLAUDE_EFFORT": "high",
        "PATH": "/usr/bin",
        "HOME": "/home/x",
    }
    assert child_env(given) == {"PATH": "/usr/bin", "HOME": "/home/x"}


def test_child_env_keeps_the_account_of_the_spawning_session():
    """A second account's crowsnest must spawn on the second account, not the default."""
    given = {
        "CLAUDECODE": "1",
        "CLAUDE_CONFIG_DIR": "/h/.claude-iq",
        "CLAUDE_PROFILE": "iq",
        "PATH": "/usr/bin",
    }
    assert child_env(given) == {
        "CLAUDE_CONFIG_DIR": "/h/.claude-iq",
        "CLAUDE_PROFILE": "iq",
        "PATH": "/usr/bin",
    }


def test_child_env_home_puts_the_child_under_that_account_and_drops_the_old_label():
    given = {"CLAUDE_CONFIG_DIR": "/h/.claude-iq", "CLAUDE_PROFILE": "iq", "PATH": "/b"}
    assert child_env(given, home="/h/.claude-work") == {
        "CLAUDE_CONFIG_DIR": _resolved("/h/.claude-work"),
        "PATH": "/b",
    }


def test_child_env_home_keeps_the_label_when_it_is_the_account_already_in_use():
    given = {"CLAUDE_CONFIG_DIR": "/h/.claude-iq", "CLAUDE_PROFILE": "iq"}
    assert child_env(given, home="/h/.claude-iq") == {
        "CLAUDE_CONFIG_DIR": _resolved("/h/.claude-iq"),
        "CLAUDE_PROFILE": "iq",
    }


def test_child_env_default_home_is_reached_by_unsetting_not_by_setting(tmp_path):
    """Claude Code keeps the default account's state next to ~/.claude, not inside it."""
    given = {"CLAUDE_CONFIG_DIR": "/h/.claude-iq", "CLAUDE_PROFILE": "iq", "PATH": "/b"}
    default = registry.claude_home(registry.DFLT_HOME)
    assert child_env(given, home=default) == {"PATH": "/b"}
    assert child_env(given, home="~/.claude") == {"PATH": "/b"}


def test_child_env_home_is_resolved_so_the_child_and_the_poll_agree(
    tmp_path, monkeypatch
):
    """A relative or symlinked home must name one directory, the one spawn will watch."""
    real = tmp_path / "real-home"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    monkeypatch.chdir(tmp_path)
    given = {"PATH": "/b"}
    assert child_env(given, home="real-home")["CLAUDE_CONFIG_DIR"] == str(real.resolve())
    assert child_env(given, home=link)["CLAUDE_CONFIG_DIR"] == str(real.resolve())


def test_child_env_symlink_to_the_default_home_still_unsets(tmp_path, monkeypatch):
    default = registry.claude_home(registry.DFLT_HOME)
    if not default.is_dir():
        import pytest

        pytest.skip("no default home on this machine")
    link = tmp_path / "link"
    link.symlink_to(default)
    assert child_env({"CLAUDE_CONFIG_DIR": "/h/.claude-iq"}, home=link) == {}


def test_child_env_reads_the_current_account_from_environ_not_the_process(monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/h/.claude-iq")
    given = {"CLAUDE_PROFILE": "tw"}
    # environ says default account; home names another: the label goes
    assert child_env(given, home="/h/.claude-iq") == {
        "CLAUDE_CONFIG_DIR": _resolved("/h/.claude-iq")
    }


def _runnable_file(path):
    """A file this platform will actually execute: an exec bit, or a PATHEXT suffix."""
    if os.name == "nt":
        path = path.with_suffix(".exe")
    path.write_text("#!/bin/sh\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _unset(tokens):
    """The names ``tokens`` unsets, in order."""
    return [k for flag, k in pairwise(tokens) if flag == "-u"]


def test_env_prefix_states_the_account_absolutely_and_unsets_the_markers():
    tokens = env_prefix(
        {"CLAUDE_CONFIG_DIR": "/h/.claude-iq", "PATH": "/b"},
        environ={"CLAUDECODE": "1", "CLAUDE_EFFORT": "high", "PATH": "/b"},
    )
    assert tokens == [
        "env",
        *(t for k in SESSION_VARS for t in ("-u", k)),
        "-u",
        "CLAUDE_PROFILE",
        "-u",
        "ANTHROPIC_API_KEY",
        "CLAUDE_CONFIG_DIR=/h/.claude-iq",
    ]


def test_env_prefix_for_the_default_account_unsets_the_account_variables_too():
    tokens = env_prefix({"PATH": "/b"}, environ={"PATH": "/b"})
    assert tokens == [
        "env",
        *(t for k in SESSION_VARS for t in ("-u", k)),
        "-u",
        "CLAUDE_CONFIG_DIR",
        "-u",
        "CLAUDE_PROFILE",
        "-u",
        "ANTHROPIC_API_KEY",
    ]


def test_session_vars_names_the_markers_that_actually_identify_a_session():
    """Pinned literally, on purpose. `SESSION_VARS` *is* the change, so a test that
    builds its expectation out of `SESSION_VARS` says nothing about its contents -- and
    the characteristic failure of a transcribed constant is a typo in one name."""
    for name in (
        "CLAUDECODE",
        "CLAUDE_CODE_SESSION_ID",
        "CLAUDE_CODE_SESSION_KIND",
        "CLAUDE_CODE_SESSION_NAME",
        "CLAUDE_CODE_MESSAGING_SOCKET",
        "CLAUDE_CODE_MESSAGING_TOKEN",
        "CLAUDE_CODE_BRIDGE_SESSION_ID",
        "CLAUDE_CODE_ENTRYPOINT",
        "CLAUDE_CODE_EXECPATH",
        "CLAUDE_CODE_CHILD_SESSION",
        "CLAUDE_CODE_SSE_PORT",
        "CLAUDE_BG_BACKEND",
        "CLAUDE_BG_SOURCE",
        "CLAUDE_BG_RENDEZVOUS_SOCK",
        "CLAUDE_JOB_DIR",
        "CLAUDE_EFFORT",
        "CLAUDE_PID",
        # what a starting session is told by the one that started it (#724)
        "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS",
        "CLAUDE_CODE_PERSONS_COREDUMP_FILTER",
        "CLAUDE_CODE_RESUME_FROM_SESSION",
    ):
        assert name in SESSION_VARS, name


def test_settings_that_look_like_markers_are_inherited():
    """A person exports these; a spawned session must still get them."""
    for name in (
        "CLAUDE_CODE_TASK_LIST_ID",
        "CLAUDE_CODE_EFFORT_LEVEL",
        "CLAUDE_CODE_RESUME_THRESHOLD_MINUTES",
        "CLAUDE_CODE_USE_BEDROCK",
    ):
        assert name not in SESSION_VARS and child_env({name: "x"}) == {name: "x"}


def test_session_vars_is_well_formed_and_leaves_the_account_alone():
    assert len(set(SESSION_VARS)) == len(SESSION_VARS), "duplicate name"
    assert all(re.fullmatch(r"CLAUDE[A-Z0-9_]*", n) for n in SESSION_VARS)
    assert not set(SESSION_VARS) & set(ACCOUNT_VARS), "the account is stated, not unset"


#: ``CLAUDE*`` variables seen in a live session that are the person's configuration, not
#: the session's identity or account: a spawned child should inherit them (#433).
#: ``CLAUDE_CODE_MAX_WEB_SEARCHES_PER_SESSION`` is a limit the person sets (the binary
#: names it only in its "raise it" messages); ``CLAUDE_USAGE_DIR`` is crowsnest's own
#: (``crowsnest.usage`` reads it for the status-line log), so every account shares it.
CONFIGURATION_VARS = frozenset(
    {
        "CLAUDE_CODE_MAX_WEB_SEARCHES_PER_SESSION",
        "CLAUDE_USAGE_DIR",
    }
)


def test_the_configuration_variables_are_inherited_not_unset():
    env = child_env(
        {v: "x" for v in CONFIGURATION_VARS} | {"CLAUDE_CODE_SESSION_ID": "s"}
    )
    assert set(env) == set(CONFIGURATION_VARS)  # kept; the marker went
    assert not CONFIGURATION_VARS & (set(SESSION_VARS) | set(ACCOUNT_VARS))


@pytest.mark.skipif(
    "CLAUDECODE" not in os.environ,
    reason="only a live Claude Code session carries the markers to check against",
)
def test_session_vars_covers_every_marker_this_live_session_carries():
    """The tripwire for drift. `SESSION_VARS` is derived from one version of the `claude`
    binary, so the failure mode is a family it grew later going quietly un-unset. Inside
    a real session the environment is the oracle."""
    uncovered = (
        {k for k in os.environ if k.startswith("CLAUDE")}
        - set(SESSION_VARS)
        - set(ACCOUNT_VARS)
        - CONFIGURATION_VARS
    )
    assert not uncovered, (
        f"this session carries {sorted(uncovered)}, which SESSION_VARS does not name. "
        f"If they identify the session, add them (see SESSION_VARS for the derivation). "
        f"If they are your own configuration rather than Claude Code's, they belong in "
        f"neither list and this test needs an exemption."
    )


def test_env_prefix_unsets_the_session_markers_this_process_does_not_have():
    """The gap a fixed list closes.

    A tmux server started once from inside a session keeps that session's markers in its
    global environment and hands them to every window it opens afterwards. Spawn from a
    plain terminal hours later and this process has no marker to see -- but the shell
    tmux runs the command line in does, and the new session would register as a child of
    a session that ended long ago. So the names are stated, not discovered.
    """
    tokens = env_prefix({"PATH": "/b"}, environ={"PATH": "/b"})
    assert set(SESSION_VARS) <= set(_unset(tokens))
    assert "CLAUDECODE" in SESSION_VARS
    assert "CLAUDE_CODE_SESSION_ID" in SESSION_VARS


def test_settings_stay_and_are_never_written_on_the_command_line():
    """#182: a token or ``CLAUDE_CODE_USE_BEDROCK`` is configuration, not identity."""
    given = {
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CODE_OAUTH_TOKEN": "tok-secret",
        "CLAUDE_CODE_SESSION_ID": "s1",
        "PATH": "/b",
    }
    env = child_env(given)
    assert env == {
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CODE_OAUTH_TOKEN": "tok-secret",
        "PATH": "/b",
    }
    tokens = env_prefix(env, environ=given)
    assert "CLAUDE_CODE_USE_BEDROCK" not in _unset(tokens)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in _unset(tokens)
    assert not any("tok-secret" in t or "BEDROCK" in t for t in tokens)
    assert "CLAUDE_CODE_SESSION_ID" in _unset(tokens)


def test_env_prefix_never_unsets_what_it_is_about_to_set():
    """`markers` may name an account variable; `env` still wins, or the child would be
    handed `-u CLAUDE_CONFIG_DIR` and `CLAUDE_CONFIG_DIR=...` in the same command."""
    tokens = env_prefix(
        {"CLAUDE_CONFIG_DIR": "/h/.claude-iq"},
        environ={},
        markers=("CLAUDE_CONFIG_DIR", "CLAUDECODE"),
    )
    assert _unset(tokens) == ["CLAUDECODE", "CLAUDE_PROFILE", "ANTHROPIC_API_KEY"]
    assert tokens[-1] == "CLAUDE_CONFIG_DIR=/h/.claude-iq"


def test_env_prefix_states_an_inherited_api_key_instead_of_leaving_it_to_the_shell():
    """`child_env(drop=())` means "inherit it after all" -- from the *spawner*. The shell
    that runs the command line may hold a different key, or none, so the value travels
    explicitly rather than by omission."""
    env = child_env({"ANTHROPIC_API_KEY": "sk-mine", "PATH": "/b"}, drop=())
    tokens = env_prefix(env, environ={"PATH": "/b"}, drop=())
    assert "ANTHROPIC_API_KEY=sk-mine" in tokens
    assert "ANTHROPIC_API_KEY" not in _unset(tokens)


def test_claude_argv_states_no_permission_mode_unless_told_named_and_remote_controlled():
    # crowsnest#105: the builder no longer hard-codes --dangerously-skip-permissions;
    # `spawn` picks the mode (`pick_permission_mode`) and hands it in.
    assert claude_argv("demo") == ["claude", "--remote-control", "-n", "demo"]


def test_claude_argv_bypass_is_the_flag_spawns_always_used():
    # byte for byte the line every spawn produced before the mode became a choice
    assert claude_argv("demo", permission_mode="bypass") == [
        "claude",
        "--remote-control",
        "--dangerously-skip-permissions",
        "-n",
        "demo",
    ]


def test_claude_argv_carries_model_effort_and_prompt_last():
    argv = claude_argv(
        "demo", prompt="go", model="opus", effort="high", permission_mode="bypass"
    )
    assert argv == [
        "claude",
        "--remote-control",
        "--dangerously-skip-permissions",
        "-n",
        "demo",
        "--model",
        "opus",
        "--effort",
        "high",
        "--",
        "go",
    ]


def test_claude_argv_omits_remote_control_flag_when_disabled():
    argv = claude_argv("demo", remote_control=False)
    assert "--remote-control" not in argv


def test_claude_argv_never_puts_remote_control_right_before_the_prompt():
    """`--remote-control` takes an optional value and would swallow the prompt."""
    argv = claude_argv("demo", prompt="go")
    idx = argv.index("--remote-control")
    assert argv[idx + 1].startswith("-")


def test_default_spawner_picks_tmux_when_on_path(monkeypatch):
    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/tmux" if name == "tmux" else None
    )
    _, how = default_spawner()
    assert how == "tmux"


def test_default_spawner_falls_back_to_iterm_on_macos(monkeypatch):
    monkeypatch.setattr(
        "shutil.which",
        lambda name: "/usr/bin/osascript" if name == "osascript" else None,
    )
    monkeypatch.setattr("sys.platform", "darwin")
    _, how = default_spawner()
    assert how == "iterm"


def test_default_spawner_falls_back_to_subprocess(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setattr("sys.platform", "linux")
    _, how = default_spawner()
    assert how == "subprocess"


def test_spawn_returns_pid_and_session_id_once_the_registry_sees_it(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    home = tmp_path / "claude"
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "parent-session")
    calls = []

    def fake_spawner(argv, *, cwd, name, home):
        calls.append((argv, cwd, name, home))
        timer = threading.Timer(
            0.1,
            lambda: write_registry(
                home, registry_record(4242, "sess-abcdef", name=name, status="busy")
            ),
        )
        timer.start()

    result = spawn("demo", cwd="/some/repo", spawner=fake_spawner, home=home, wait=5.0)

    assert result == {
        "name": "demo",
        "pid": 4242,
        "session_id": "sess-abcdef",
        "session_url": "",
        "how": "custom",
        "home": str(home),
        # `spawn` records who asked for the session; the environment above is the caller.
        "parent": {"name": "parent-s", "session_id": "parent-session", "pid": 0},
        "model": "sonnet",  # the default a spawn names no model gets (#160)
        "effort": "",
        "model_source": "default",
        "effort_source": "default",
    }
    assert calls and calls[0][1] == "/some/repo" and calls[0][2] == "demo"
    assert calls[0][3] == home


def test_tmux_spawner_puts_the_account_on_the_command_line_and_in_the_env(
    monkeypatch, tmp_path
):
    """A running tmux server ignores the client's env, so the command line must carry it."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "parent-session")
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(spawn_module.subprocess, "run", fake_run)
    exe = str(tmp_path / "claude-2.1.263")
    monkeypatch.setattr(spawn_module, "claude_bin", lambda **_: exe)
    home = tmp_path / ".claude-iq"
    spawn_module._tmux_spawner(
        ["claude", "-n", "demo"], cwd="/some/repo", name="demo", home=home
    )

    assert captured["env"]["CLAUDE_CONFIG_DIR"] == str(home.resolve())
    assert "CLAUDE_CODE_SESSION_ID" not in captured["env"]
    command = captured["argv"][-1]
    assert command.startswith("env ")
    assert "-u CLAUDE_CODE_SESSION_ID" in command
    assert f"CLAUDE_CONFIG_DIR={home.resolve()}" in command
    assert command.endswith(f" {shlex.quote(exe)} -n demo")


@pytest.mark.skipif(sys.platform != "darwin", reason="the iTerm spawner is macOS only")
def test_iterm_spawner_puts_the_account_on_the_command_line(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "parent-session")
    captured = {}

    def fake_run(argv, **kwargs):
        captured["script"] = argv[-1]
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(spawn_module.subprocess, "run", fake_run)
    exe = str(tmp_path / "claude-2.1.263")
    monkeypatch.setattr(spawn_module, "claude_bin", lambda **_: exe)
    home = tmp_path / ".claude-iq"
    spawn_module._iterm_spawner(
        ["claude", "-n", "demo"], cwd="/some/repo", name="demo", home=home
    )

    script = captured["script"]
    assert "cd /some/repo && env -u " in script
    assert "-u CLAUDE_CODE_SESSION_ID" in script
    assert f"CLAUDE_CONFIG_DIR={home.resolve()} {shlex.quote(exe)} -n demo" in script


def test_iterm_spawner_escapes_the_applescript_string(monkeypatch):
    """A quote or backslash in the cwd or prompt must not end the AppleScript literal."""
    captured = {}

    def fake_run(argv, **kwargs):
        captured["script"] = argv[-1]
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(spawn_module.subprocess, "run", fake_run)
    prompt = 'say "hi" \\ bye'
    cwd = '/some/"repo"'
    monkeypatch.setattr(spawn_module, "claude_bin", lambda **_: "claude")
    spawn_module._iterm_spawner(["claude", prompt], cwd=cwd, name="demo", home=None)
    line = next(l for l in captured["script"].splitlines() if "write text" in l)
    body = line.split('write text "', 1)[1][:-1]
    unescaped = body.replace('\\"', '"').replace("\\\\", "\\")
    expected = f"cd {shlex.quote(cwd)} && " + shlex.join(
        spawn_module.env_prefix(child_env()) + ["claude", prompt]
    )
    assert unescaped == expected
    assert line.count('"') - line.count('\\"') == 2


def test_subprocess_spawner_runs_under_the_env_it_is_given(monkeypatch):
    monkeypatch.setenv("CLAUDE_EFFORT", "high")
    captured = {}

    captured_argv = []

    def fake_popen(argv, **kwargs):
        captured_argv.append(argv)
        captured.update(kwargs)

        class _Proc:
            pass

        return _Proc()

    monkeypatch.setattr(spawn_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(spawn_module, "claude_bin", lambda **_: "/v/claude")
    spawn_module._subprocess_spawner(["claude"], cwd="/some/repo", name="demo", home=None)
    assert captured_argv == [["/v/claude"]]

    assert captured["env"] == child_env()
    assert "CLAUDE_EFFORT" not in captured["env"]


def test_spawn_reports_when_the_registry_never_sees_it(tmp_path, monkeypatch):
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    home = tmp_path / "claude"

    def silent_spawner(argv, *, cwd, name, home):
        pass

    result = spawn("ghost", cwd="/some/repo", spawner=silent_spawner, home=home, wait=0.2)

    assert result["pid"] == 0
    assert result["session_id"] == ""
    assert "ghost" in result["how"]


def test_spawn_refuses_a_name_that_a_live_session_already_carries(tmp_path, monkeypatch):
    import pytest

    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    home = tmp_path / "claude"
    write_registry(home, registry_record(777, "sess-taken", name="demo", status="idle"))
    calls = []

    def fake_spawner(argv, *, cwd, name, home):
        calls.append(name)

    with pytest.raises(ValueError) as exc:
        spawn("demo", cwd="/some/repo", spawner=fake_spawner, home=home, wait=0.1)
    assert "already named 'demo'" in str(exc.value) and "777" in str(exc.value)
    assert calls == []


def test_claude_argv_add_dirs_come_before_a_flag_never_before_the_prompt():
    argv = claude_argv("demo", prompt="go", add_dirs=["/a", "/b"])
    i = argv.index("--add-dir")
    assert argv[i + 1 : i + 3] == ["/a", "/b"]
    assert argv[i + 3].startswith("-")
    assert argv[-1] == "go"
    assert "--add-dir" not in claude_argv("demo")


# --- the account, the binary and what must not travel, end to end -------------


def test_child_env_drops_the_api_key_so_the_child_signs_in_as_its_home_says():
    given = {"ANTHROPIC_API_KEY": "sk-x", "CLAUDE_CONFIG_DIR": "/h/iq", "PATH": "/b"}
    assert child_env(given) == {"CLAUDE_CONFIG_DIR": "/h/iq", "PATH": "/b"}


def test_child_env_keeps_the_api_key_when_told_to():
    given = {"ANTHROPIC_API_KEY": "sk-x", "PATH": "/b"}
    assert child_env(given, drop=()) == given


def test_env_prefix_unsets_the_api_key_absolutely_not_only_when_we_have_one():
    """The login shell running the command line may set it even when this process does not."""
    tokens = env_prefix({"PATH": "/b"}, environ={"PATH": "/b"})
    assert tokens[tokens.index("ANTHROPIC_API_KEY") - 1] == "-u"


def test_spawn_hands_the_spawner_a_portable_command_line(tmp_path, monkeypatch):
    """`argv[0]` stays the bare name: a spawner may run it on another machine, where an
    absolute local path names nothing. Resolving it is the spawner's, per target."""
    exe = tmp_path / ("claude-2.1.263.exe" if os.name == "nt" else "claude-2.1.263")
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setenv("CLAUDE_CODE_EXECPATH", str(exe))
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    seen = []

    def fake_spawner(argv, *, cwd, name, home):
        seen.append(argv)

    spawn("demo", cwd="/some/repo", spawner=fake_spawner, home=tmp_path / "h", wait=0.1)
    assert seen[0][0] == "claude"
    # and a local spawner turns that into this session's own executable
    assert local_argv(seen[0])[0] == str(exe)


def test_local_argv_leaves_an_explicitly_named_binary_alone(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_EXECPATH", "/somewhere/claude-2.1.263")
    assert local_argv(["/opt/claude-next", "-n", "d"]) == [
        "/opt/claude-next",
        "-n",
        "d",
    ]


def test_spawn_takes_a_binary_over_the_one_it_would_have_picked(tmp_path, monkeypatch):
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    seen = []

    def fake_spawner(argv, *, cwd, name, home):
        seen.append(argv)

    spawn(
        "demo",
        cwd="/some/repo",
        spawner=fake_spawner,
        home=tmp_path / "h",
        binary="/opt/claude-next",
        wait=0.1,
    )
    assert seen[0][0] == "/opt/claude-next"


def test_spawn_resolves_a_profile_name_to_the_home_it_watches_and_starts_under(
    tmp_path, monkeypatch
):
    cfg = tmp_path / "config.toml"
    other = tmp_path / "other-home"
    cfg.write_text(f'[[homes]]\nname = "other"\npath = "{other.as_posix()}"\n')
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    seen = []

    def fake_spawner(argv, *, cwd, name, home):
        seen.append(home)

    result = spawn(
        "demo",
        cwd="/some/repo",
        spawner=fake_spawner,
        profile="other",
        config=cfg,
        wait=0.1,
    )
    assert seen == [other]
    assert result["home"] == str(other)


def test_spawn_refuses_a_profile_it_cannot_resolve(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[[homes]]\nname = "other"\npath = "/h/other"\n')
    monkeypatch.setattr("shutil.which", lambda cmd, **kw: None)
    called = []

    with pytest.raises(ValueError) as exc:
        spawn(
            "demo",
            cwd="/some/repo",
            spawner=lambda *a, **k: called.append(1),
            profile="typo",
            config=cfg,
            wait=0.1,
        )
    assert "typo" in str(exc.value) and called == []


def test_spawn_says_nothing_about_a_home_when_it_used_its_own_account(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "h"))
    monkeypatch.delenv("CROWSNEST_PROFILE", raising=False)
    result = spawn("demo", cwd="/some/repo", spawner=lambda *a, **k: None, wait=0.1)
    assert result["home"] == ""


def test_the_tmux_command_line_carries_a_second_accounts_identity_with_no_home_given(
    monkeypatch, tmp_path
):
    """The bug this exists for: a running tmux server hands a new session *its*
    environment, so an account inherited only through `os.environ` never reaches the
    child and its login shell rebinds it to the default one."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / ".claude-iq"))
    monkeypatch.setenv("CLAUDE_PROFILE", "iq")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "parent-session")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-parent")
    monkeypatch.setattr(spawn_module, "claude_bin", lambda **_: "/v/claude")
    captured = {}

    def fake_run(argv, **kwargs):
        captured["command"] = argv[-1]
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(spawn_module.subprocess, "run", fake_run)
    spawn_module._tmux_spawner(
        ["claude", "-n", "demo"], cwd="/some/repo", name="demo", home=None
    )

    command = captured["command"]
    assert f"CLAUDE_CONFIG_DIR={tmp_path / '.claude-iq'}" in command
    assert "CLAUDE_PROFILE=iq" in command
    assert "-u CLAUDE_CODE_SESSION_ID" in command
    assert "-u ANTHROPIC_API_KEY" in command
    assert "ANTHROPIC_API_KEY=sk-parent" not in command
    assert command.endswith(" /v/claude -n demo")


def test_local_argv_uses_the_configured_binary(tmp_path, monkeypatch):
    """End of the chain: what a person configures is what tmux is actually handed."""
    exe = tmp_path / ("cclaude.exe" if os.name == "nt" else "cclaude")
    exe.write_text("#!/bin/sh\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv(CLAUDE_BIN_ENV_VAR, str(exe))
    assert local_argv(["claude", "-n", "demo"]) == [str(exe), "-n", "demo"]


def test_a_named_binary_survives_a_configured_one(tmp_path, monkeypatch):
    """`--binary /some/path` is the narrower statement and is left alone.

    Only a *bare* `claude` is substituted, so `--binary claude` means "the bare name"
    and a local spawner still resolves it through the configured launcher. That is
    deliberate, and the one place where "--binary wins" would be too glib.
    """
    exe = _runnable_file(tmp_path / "cclaude")
    monkeypatch.setenv(CLAUDE_BIN_ENV_VAR, str(exe))
    assert local_argv(["/opt/claude-next", "-n", "demo"])[0] == "/opt/claude-next"
    assert local_argv(["claude", "-n", "demo"])[0] == str(exe)


def test_spawn_config_selects_the_launcher_too_not_only_the_homes(tmp_path, monkeypatch):
    """`config=` names one file; it should not name half of one.

    The ambient config must lose to the explicit one, or a caller pinning a config file
    silently gets whichever launcher the machine happens to be configured with -- the
    binary being the one half that used to be read from the ambient file.
    """

    ambient = tmp_path / "ambient.toml"
    ambient.write_text(f'claude_bin = "{_runnable_file(tmp_path / "amb").as_posix()}"\n')
    monkeypatch.setenv("CROWSNEST_CONFIG", str(ambient))
    chosen = _runnable_file(tmp_path / "chosen")
    explicit = tmp_path / "explicit.toml"
    explicit.write_text(f'claude_bin = "{chosen.as_posix()}"\n')

    seen = []
    monkeypatch.setattr(
        spawn_module,
        "default_spawner",
        lambda: (spawn_module._subprocess_spawner, "sub"),
    )
    monkeypatch.setattr(
        spawn_module.subprocess, "Popen", lambda argv, **kw: seen.append(argv)
    )
    result = spawn("s", cwd=str(tmp_path), config=explicit, home=tmp_path, wait=0.05)
    assert seen and seen[0][0] == str(chosen)
    assert result["pid"] == 0  # nothing registers; the command line is the point


# --- trust (#138) -------------------------------------------------------------------


def _home_with_trust(tmp_path, projects):
    import json

    home = tmp_path / "acct"
    home.mkdir(exist_ok=True)
    (home / ".claude.json").write_text(json.dumps({"projects": projects}))
    return home


def _noop_builtin(monkeypatch, calls):
    monkeypatch.setattr(spawn_module, "tmux_session_exists", lambda name: False)
    monkeypatch.setattr(
        spawn_module,
        "default_spawner",
        lambda: (lambda argv, **k: calls.append(argv), "tmux"),
    )


def test_spawn_refuses_an_untrusted_folder_with_the_fix(tmp_path, monkeypatch):
    home = _home_with_trust(tmp_path, {})
    calls = []
    _noop_builtin(monkeypatch, calls)
    with pytest.raises(spawn_module.UntrustedFolder, match="--trust"):
        spawn("demo", cwd=str(tmp_path / "repo"), home=home, wait=0.05)
    assert calls == []


def test_spawn_accepts_a_folder_trusted_directly_or_by_an_ancestor(tmp_path, monkeypatch):
    repo = tmp_path / "work" / "repo"
    home = _home_with_trust(
        tmp_path, {str(_resolved(tmp_path / "work")): {"hasTrustDialogAccepted": True}}
    )
    calls = []
    _noop_builtin(monkeypatch, calls)
    spawn("demo", cwd=str(repo), home=home, wait=0.05)
    assert len(calls) == 1


def test_spawn_trust_flag_records_the_folder(tmp_path, monkeypatch):
    import json

    home = _home_with_trust(tmp_path, {})
    repo = tmp_path / "repo"
    calls = []
    _noop_builtin(monkeypatch, calls)
    spawn("demo", cwd=str(repo), home=home, wait=0.05, trust=True)
    saved = json.loads((home / ".claude.json").read_text())["projects"]
    assert saved[str(_resolved(repo))]["hasTrustDialogAccepted"] is True
    assert len(calls) == 1


def test_spawn_checks_add_dirs_too(tmp_path, monkeypatch):
    ok = tmp_path / "ok"
    home = _home_with_trust(
        tmp_path, {str(_resolved(ok)): {"hasTrustDialogAccepted": True}}
    )
    _noop_builtin(monkeypatch, [])
    with pytest.raises(spawn_module.UntrustedFolder, match="other"):
        spawn(
            "demo", cwd=str(ok), add_dirs=[str(tmp_path / "other")], home=home, wait=0.05
        )


def test_spawn_does_not_check_a_callers_spawner_or_an_unknown_account(tmp_path):
    home = _home_with_trust(tmp_path, {})
    spawn("demo", cwd="/some/repo", spawner=lambda *a, **k: None, home=home, wait=0.05)
    assert spawn_module.trusted("/x", home=tmp_path / "no-config") is None


def test_a_registration_timeout_says_what_the_pane_shows(tmp_path):
    home = tmp_path / "h"
    home.mkdir(exist_ok=True)
    result = spawn(
        "ghost",
        cwd="/some/repo",
        spawner=lambda *a, **k: None,
        peek=lambda name: _dialog(False),
        home=home,
        wait=0.05,
    )
    assert result["pid"] == 0 and "trust dialog" in result["how"]


def test_a_trusted_ancestor_does_not_reach_into_a_git_repository(tmp_path, monkeypatch):
    """crowsnest#154: Claude Code stops the ancestor walk at the git root, so must we."""
    import json

    repo = tmp_path / "work" / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "sub").mkdir()
    home = _home_with_trust(
        tmp_path, {str(_resolved(tmp_path / "work")): {"hasTrustDialogAccepted": True}}
    )
    assert spawn_module.trusted(repo, home=home) is False
    assert spawn_module.trusted(tmp_path / "work" / "plain", home=home) is True
    calls = []
    _noop_builtin(monkeypatch, calls)
    with pytest.raises(spawn_module.UntrustedFolder):
        spawn("demo", cwd=str(repo / "sub"), home=home, wait=0.05)
    spawn("demo", cwd=str(repo / "sub"), home=home, wait=0.05, trust=True)
    saved = json.loads((home / ".claude.json").read_text())["projects"]
    assert saved[str(_resolved(repo / "sub"))]["hasTrustDialogAccepted"] is True
    assert spawn_module.trusted(repo / "sub", home=home) is True
    assert len(calls) == 1


def _dialog(yes_focused):
    no, yes = ("  ", "\u276f ") if yes_focused else ("\u276f ", "  ")
    return (
        "Do you trust the files in this folder?\n"
        f"\u2502 {no}No, exit\n\u2502 {yes}Yes, I trust this folder\n"
    )


def test_trust_dialog_key_walks_to_yes_and_ignores_a_quoted_dialog():
    assert spawn_module.trust_dialog_key(_dialog(False)) == "Down"
    assert spawn_module.trust_dialog_key(_dialog(True)) == "Enter"
    quoted = "> it sat at the dialog (No, exit / Yes, I trust this folder) for a day"
    assert spawn_module.trust_dialog_key(quoted) is None


def test_spawn_with_trust_answers_a_dialog_that_appears_anyway(tmp_path, monkeypatch):
    monkeypatch.setattr(spawn_module, "_POLL_INTERVAL", 0.01)
    _noop_builtin(monkeypatch, [])
    pressed = []
    screens = {0: _dialog(False), 1: _dialog(True)}
    spawn(
        "demo",
        cwd=str(tmp_path),
        home=tmp_path,
        wait=0.3,
        trust=True,
        peek=lambda name: screens.get(len(pressed), "> "),
        press=lambda name, key: pressed.append(key),
        close=lambda name: pytest.fail("a --trust spawn never closes its session"),
    )
    assert pressed == ["Down", "Enter"]


def test_spawn_without_trust_closes_a_session_stuck_at_the_dialog(tmp_path, monkeypatch):
    monkeypatch.setattr(spawn_module, "_POLL_INTERVAL", 0.01)
    _noop_builtin(monkeypatch, [])
    pressed, closed = [], []
    with pytest.raises(spawn_module.UntrustedFolder, match="--trust") as err:
        spawn(
            "stuck",
            cwd=str(tmp_path),
            home=tmp_path,
            wait=0.3,
            peek=lambda name: _dialog(False),
            press=lambda name, key: pressed.append(key),
            close=closed.append,
        )
    assert closed == ["stuck"] and pressed == [] and "closed" in str(err.value)


def _imports_dialog(yes_focused):
    no, yes = ("  ", "\u276f ") if yes_focused else ("\u276f ", "  ")
    return (
        "Allow external CLAUDE.md file imports?\n"
        "Important: Only use Claude Code with files you trust.\n"
        f"{no}No, disable external imports\n{yes}Yes, allow external imports\n"
    )


def _add_dir_dialog(yes_focused):
    no, yes = ("  ", "\u276f ") if yes_focused else ("\u276f ", "  ")
    return (
        "Adding a new directory\nIs this a directory you created or one you trust?\n"
        f"{no}No, exit\n{yes}Yes, add it\n"
    )


def test_the_add_directory_dialog_is_answered_towards_yes():
    """crowsnest#217: an --add-dirs folder the account never opened stops at this dialog."""
    dialog, key = spawn_module.startup_dialog(_add_dir_dialog(False))
    assert dialog.name == "add directory" and key == "Down"
    assert spawn_module.startup_dialog(_add_dir_dialog(True))[1] == "Enter"
    assert spawn_module.trust_dialog_key(_add_dir_dialog(False)) is None


def test_the_imports_dialog_is_not_named_a_trust_dialog():
    """crowsnest#157: its warning says "trust", which the old needle took for the trust dialog."""
    state = spawn_module.pane_state(_imports_dialog(False))
    assert "external-imports" in state and "trust dialog" not in state
    assert spawn_module.trust_dialog_key(_imports_dialog(False)) is None


def test_spawn_with_trust_answers_a_sequence_of_dialogs(tmp_path, monkeypatch):
    monkeypatch.setattr(spawn_module, "_POLL_INTERVAL", 0.01)
    _noop_builtin(monkeypatch, [])
    pressed = []
    screens = [
        _dialog(False),
        _dialog(True),
        _imports_dialog(False),
        _imports_dialog(True),
    ]
    spawn(
        "demo",
        cwd=str(tmp_path),
        home=tmp_path,
        wait=0.3,
        trust=True,
        peek=lambda name: screens[len(pressed)] if len(pressed) < len(screens) else "> ",
        press=lambda name, key: pressed.append(key),
        close=lambda name: pytest.fail("a --trust spawn never closes its session"),
    )
    assert pressed == ["Down", "Enter", "Down", "Enter"]


def test_spawn_keeps_answering_dialogs_after_the_session_registers(tmp_path, monkeypatch):
    """The imports dialog can follow registration; spawn returns only once it is gone."""
    monkeypatch.setattr(spawn_module, "_POLL_INTERVAL", 0.01)
    _noop_builtin(monkeypatch, [])
    monkeypatch.setattr(
        spawn_module,
        "_find_by_name",
        lambda *a, **k: SimpleNamespace(pid=7, session_id="s7", session_url=""),
    )
    pressed = []
    screens = [_imports_dialog(False), _imports_dialog(True)]
    monkeypatch.setattr("crowsnest.lineage.record_spawn", lambda *a, **k: {})
    result = spawn(
        "demo",
        cwd=str(tmp_path),
        home=tmp_path,
        wait=0.3,
        trust=True,
        peek=lambda name: screens[len(pressed)] if len(pressed) < len(screens) else "> ",
        press=lambda name, key: pressed.append(key),
    )
    assert pressed == ["Down", "Enter"]
    assert result["pid"] == 7


def test_spawn_without_trust_closes_a_session_at_the_imports_dialog(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(spawn_module, "_POLL_INTERVAL", 0.01)
    _noop_builtin(monkeypatch, [])
    closed = []
    with pytest.raises(spawn_module.UntrustedFolder, match="external imports") as err:
        spawn(
            "stuck",
            cwd=str(tmp_path),
            home=tmp_path,
            wait=0.3,
            peek=lambda name: _imports_dialog(False),
            press=lambda name, key: pytest.fail("no key without --trust"),
            close=closed.append,
        )
    assert closed == ["stuck"] and "--trust" in str(err.value)


def test_pane_state_names_blockers_and_falls_back_to_the_tail():
    assert "login" in spawn_module.pane_state("Please run /login")
    assert "root" in spawn_module.pane_state(
        "--dangerously-skip-permissions cannot be used with root/sudo"
    )
    assert "boom" in spawn_module.pane_state("a\n\nboom\n")
    assert spawn_module.pane_state("") == ""


# --- permission mode (crowsnest#105) --------------------------------------------


def test_claude_argv_passes_a_named_mode_as_permission_mode():
    argv = claude_argv("demo", prompt="go", permission_mode="acceptEdits")
    assert argv == [
        "claude",
        "--remote-control",
        "--permission-mode",
        "acceptEdits",
        "-n",
        "demo",
        "--",
        "go",
    ]
    for alias in ("bypass", "bypassPermissions", "dangerously-skip-permissions"):
        assert "--dangerously-skip-permissions" in claude_argv("d", permission_mode=alias)
    assert "--dangerously-skip-permissions" in claude_argv("d", permission_mode="Bypass")
    for bad in ("--evil", "two words", "yolo"):
        with pytest.raises(ValueError, match="not a permission mode"):
            claude_argv("d", permission_mode=bad)


def _argv_of(table):
    return lambda pid: table.get(pid)


def test_spawner_permission_mode_reads_the_spawning_sessions_command_line():
    from crowsnest.spawn import spawner_permission_mode

    lookout = [
        "/root/.local/bin/claude",
        "--remote-control",
        "--add-dir",
        "/a",
        "/b",
        "--dangerously-skip-permissions",
        "-n",
        "cn-tw",
        "--model",
        "opus",
    ]
    assert (
        spawner_permission_mode({"CLAUDE_PID": "42"}, argv_of=_argv_of({42: lookout}))
        == "bypassPermissions"
    )
    normal = ["claude", "--permission-mode", "plan", "-n", "x", "a prompt"]
    assert (
        spawner_permission_mode({"CLAUDE_PID": "7"}, argv_of=_argv_of({7: normal}))
        == "plan"
    )
    assert (
        spawner_permission_mode(
            {"CLAUDE_PID": "7"},
            argv_of=_argv_of({7: ["claude", "--permission-mode=acceptEdits"]}),
        )
        == "acceptEdits"
    )
    # a prompt that merely mentions the flag is one argument, not the flag
    talky = ["claude", "-n", "x", "please never pass --dangerously-skip-permissions"]
    assert (
        spawner_permission_mode({"CLAUDE_PID": "7"}, argv_of=_argv_of({7: talky})) == ""
    )
    # outside a session, unreadable, garbage pid: unknown (None), not "no mode"
    assert spawner_permission_mode({}, argv_of=_argv_of({})) is None
    assert spawner_permission_mode({"CLAUDE_PID": "9"}, argv_of=_argv_of({})) is None
    assert spawner_permission_mode({"CLAUDE_PID": "nope"}, argv_of=_argv_of({})) is None


@pytest.mark.skipif(sys.platform == "win32", reason="no /proc and no ps on Windows")
def test_spawner_permission_mode_reads_this_process_for_real():
    import os

    from crowsnest.spawn import _process_argv, spawner_permission_mode

    me = _process_argv(os.getpid())
    assert me and any("pytest" in a for a in me)
    assert spawner_permission_mode({"CLAUDE_PID": str(os.getpid())}) == ""


def test_the_options_of_a_session_end_before_its_prompt(tmp_path):
    """Read as ``ps`` gives a line, every word an argument: the prompt's are not options."""
    from crowsnest.spawn import session_model, spawner_permission_mode

    def mode(line):
        return spawner_permission_mode(
            {"CLAUDE_PID": "7"}, argv_of=lambda pid: line.split()
        )

    asked = "say what --dangerously-skip-permissions and --permission-mode plan do"
    assert mode(f"claude -n x -- {asked}") == ""
    assert mode(f"claude --permission-mode acceptEdits -n x -- {asked}") == "acceptEdits"
    assert mode("claude --dangerously-skip-permissions -- hi") == "bypassPermissions"
    line = "claude -n x -- compare --model opus and --model=haiku"
    read = session_model(7, home=tmp_path, argv_of=lambda pid: line.split())
    assert read == ("", "")


@pytest.mark.parametrize("option", ["-n", "--name", "--append-system-prompt"])
def test_an_option_may_take_two_dashes_as_its_value(tmp_path, option):
    from crowsnest.spawn import session_model, spawner_permission_mode

    argv = ["claude", option, "--", "--permission-mode", "plan", "--model", "opus"]
    read = {"argv_of": lambda pid: [*argv, "--", "--model haiku"]}
    assert spawner_permission_mode({"CLAUDE_PID": "7"}, **read) == "plan"
    assert session_model(7, home=tmp_path, **read) == ("opus", "flag")


@pytest.mark.parametrize("pid", [-1, 0, 2**32 + 1, 2**64 + 1])
def test_a_number_no_process_has_is_not_asked_of_the_kernel(monkeypatch, pid):
    monkeypatch.setattr(spawn_module, "_asked_of_sysctl", lambda pid: ["claude"])
    assert spawn_module._darwin_argv(pid) is None
    assert spawn_module._darwin_argv(77) == ["claude"]


def test_where_the_kernel_cannot_be_asked_ps_answers(monkeypatch):
    def broken(pid):
        raise ModuleNotFoundError("ctypes")

    said = SimpleNamespace(stdout="claude --model opus\n")
    monkeypatch.setattr(spawn_module, "_asked_of_sysctl", broken)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: said)
    monkeypatch.setattr(sys, "platform", "darwin")
    # a number too large for any `/proc` to hold
    assert spawn_module._process_argv(2**30) == ["claude", "--model", "opus"]


@pytest.mark.skipif(sys.platform == "win32", reason="no /proc and no sysctl on Windows")
def test_each_argument_of_a_process_is_read_whole():
    from crowsnest.spawn import _process_argv, spawner_permission_mode

    prompt = "explain  --dangerously-skip-permissions\nand --permission-mode plan"
    code = "import sys; print('up', flush=True); sys.stdin.read()"
    argv = [sys.executable, "-c", code, "--tools", "", "--add-dir", "/a b/ç", prompt]
    with subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as child:
        assert child.stdout.readline() == "up\n"
        assert _process_argv(child.pid)[1:] == argv[1:]
        assert spawner_permission_mode({"CLAUDE_PID": str(child.pid)}) == ""
        child.stdin.close()


def test_pick_permission_mode_order(tmp_path):
    from crowsnest.spawn import pick_permission_mode

    env = {"CLAUDE_PID": "1"}
    bypassing = _argv_of({1: ["claude", "--dangerously-skip-permissions"]})
    normal = _argv_of({1: ["claude", "-n", "x"]})
    none_cfg = tmp_path / "none.toml"
    cfg = tmp_path / "config.toml"
    cfg.write_text('spawn_permission_mode = "bypass"\n')
    # 1. inside a session: its own mode, whatever the config says
    assert (
        pick_permission_mode(None, environ=env, config=none_cfg, argv_of=bypassing)
        == "bypassPermissions"
    )
    assert (
        pick_permission_mode(None, environ=env, config=cfg, argv_of=normal) == ""
    )  # never implied
    # 2. outside any session (a watchdog's cron job): the config file
    assert pick_permission_mode(None, environ={}, config=cfg) == "bypassPermissions"
    # an unreadable command line counts as outside
    assert (
        pick_permission_mode(None, environ=env, config=cfg, argv_of=_argv_of({}))
        == "bypassPermissions"
    )
    # 3. neither: claude's own default
    assert pick_permission_mode(None, environ={}, config=none_cfg) == ""
    # an explicit argument outranks everything ("" included), and is canonicalized
    assert (
        pick_permission_mode("PLAN", environ=env, config=cfg, argv_of=bypassing) == "plan"
    )
    assert pick_permission_mode("", environ=env, config=none_cfg, argv_of=bypassing) == ""
    cfg.write_text("spawn_permission_mode = 3\n")
    with pytest.raises(TypeError, match="spawn_permission_mode"):
        pick_permission_mode(None, environ={}, config=cfg)
    cfg.write_text('spawn_permission_mode = "yolo"\n')
    with pytest.raises(ValueError, match="not a permission mode"):
        pick_permission_mode(None, environ={}, config=cfg)


def test_a_misplaced_spawn_permission_mode_is_refused(tmp_path):
    from crowsnest.config import spawn_permission_mode_setting

    cfg = tmp_path / "config.toml"
    cfg.write_text('[publish]\nto = "x"\nspawn_permission_mode = "bypass"\n')
    with pytest.raises(ValueError, match="inside the \\[publish\\] table"):
        spawn_permission_mode_setting(path=cfg)


def test_the_watchdog_path_keeps_bypass_through_the_config(monkeypatch, tmp_path):
    """tw's cron watchdog restarts the lookout with `crowsnest spawn` from outside any
    session; tw's config file says `bypass`, so it comes up exactly as it always did."""
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    cfg = tmp_path / "config.toml"
    cfg.write_text('spawn_permission_mode = "bypass"\n')
    argv = _record_spawn(monkeypatch, tmp_path, config=cfg, model="opus")
    assert argv == [
        "claude",
        "--remote-control",
        "--dangerously-skip-permissions",
        "-n",
        "probe",
        "--model",
        "opus",
    ]


def _record_spawn(monkeypatch, tmp_path, **spawn_kwargs):
    """Run `spawn` with a recording spawner: argv only, nothing is started."""
    started = []

    def spawner(argv, *, cwd, name, home):
        started.append(argv)

    monkeypatch.setattr(spawn_module, "_find_by_name", lambda *a, **k: None)
    monkeypatch.setattr(spawn_module, "_refuse_taken_name", lambda *a, **k: None)
    spawn_kwargs.setdefault("config", tmp_path / "no-config.toml")
    # "" is the account's default: the lines these tests pin predate #160's default model
    spawn_kwargs.setdefault("model", "")
    spawn(
        "probe",
        cwd=str(tmp_path),
        spawner=spawner,
        wait=0,
        lineage_path=tmp_path / "lineage.jsonl",
        peek=lambda name: "",
        **spawn_kwargs,
    )
    return started[0]


def test_a_bypass_spawner_spawns_exactly_the_line_it_always_did(monkeypatch, tmp_path):
    """tw today: the lookout runs as root under --dangerously-skip-permissions (with
    IS_SANDBOX=1); its workers must come up with the very same flag, not a new one."""
    monkeypatch.setenv("CLAUDE_PID", "4242")
    monkeypatch.setattr(
        spawn_module,
        "_process_argv",
        lambda pid: ["claude", "--dangerously-skip-permissions", "-n", "cn-tw"],
    )
    argv = _record_spawn(
        monkeypatch, tmp_path, model="opus", effort="high", add_dirs=["/x"]
    )
    assert argv == [
        "claude",
        "--remote-control",
        "--add-dir",
        "/x",
        "--dangerously-skip-permissions",
        "-n",
        "probe",
        "--model",
        "opus",
        "--effort",
        "high",
    ]


def test_a_normal_mode_spawner_never_implies_bypass(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_PID", "4242")
    monkeypatch.setattr(spawn_module, "_process_argv", lambda pid: ["claude", "-n", "me"])
    argv = _record_spawn(monkeypatch, tmp_path)
    assert "--dangerously-skip-permissions" not in argv
    assert "--permission-mode" not in argv
    monkeypatch.delenv("CLAUDE_PID")
    assert "--dangerously-skip-permissions" not in _record_spawn(monkeypatch, tmp_path)


def test_spawn_explicit_permission_mode_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_PID", "4242")
    monkeypatch.setattr(
        spawn_module,
        "_process_argv",
        lambda pid: ["claude", "--dangerously-skip-permissions"],
    )
    argv = _record_spawn(monkeypatch, tmp_path, permission_mode="acceptEdits")
    assert argv[argv.index("--permission-mode") + 1] == "acceptEdits"
    assert "--dangerously-skip-permissions" not in argv
    assert "--dangerously-skip-permissions" not in _record_spawn(
        monkeypatch, tmp_path, permission_mode=""
    )


@pytest.fixture(autouse=True)
def _not_root(monkeypatch):
    """The suite may run as root (a server); the bypass tests assume a normal user."""
    monkeypatch.setattr("os.geteuid", lambda: 1000, raising=False)


def test_root_refuses_an_explicit_bypass_and_drops_an_inherited_one(tmp_path):
    from crowsnest.spawn import pick_permission_mode

    cfg = tmp_path / "config.toml"
    cfg.write_text('spawn_permission_mode = "bypass"\n')
    with pytest.raises(ValueError, match="root"):
        pick_permission_mode("bypass", euid=0)
    assert pick_permission_mode("plan", euid=0) == "plan"
    with pytest.warns(UserWarning, match="root"):
        assert pick_permission_mode(None, environ={}, config=cfg, euid=0) == ""
    assert pick_permission_mode(None, environ={}, config=cfg, euid=1000) == (
        "bypassPermissions"
    )


def test_the_default_euid_is_the_process_own(monkeypatch, tmp_path):
    from crowsnest.spawn import pick_permission_mode

    cfg = tmp_path / "config.toml"
    cfg.write_text('spawn_permission_mode = "bypass"\n')
    monkeypatch.setattr("os.geteuid", lambda: 0, raising=False)
    with pytest.warns(UserWarning, match="root"):
        assert pick_permission_mode(None, environ={}, config=cfg) == ""


def test_root_may_bypass_where_the_sandbox_variable_says_so(tmp_path):
    # #161: Claude Code accepts the bypass flag from root when IS_SANDBOX=1, which a
    # server's launcher (or the spawning session's own environment) may set.
    from crowsnest.spawn import pick_permission_mode

    cfg = tmp_path / "config.toml"
    cfg.write_text('spawn_permission_mode = "bypass"\n')
    sandbox = {"IS_SANDBOX": "1"}
    assert pick_permission_mode("bypass", environ=sandbox, euid=0) == (
        "bypassPermissions"
    )
    assert pick_permission_mode(None, environ=sandbox, config=cfg, euid=0) == (
        "bypassPermissions"
    )
    inherited = {"IS_SANDBOX": "1", "CLAUDE_PID": "1"}
    bypassing = _argv_of({1: ["claude", "--dangerously-skip-permissions"]})
    assert (
        pick_permission_mode(None, environ=inherited, argv_of=bypassing, euid=0)
        == "bypassPermissions"
    )
    # only "1" counts, as in Claude Code
    with pytest.raises(ValueError, match="root"):
        pick_permission_mode("bypass", environ={"IS_SANDBOX": "0"}, euid=0)


def test_root_may_bypass_where_the_config_says_the_launcher_allows_it(tmp_path):
    from crowsnest.spawn import pick_permission_mode

    cfg = tmp_path / "config.toml"
    cfg.write_text('spawn_permission_mode = "bypass"\nroot_bypass_ok = true\n')
    assert pick_permission_mode("bypass", environ={}, config=cfg, euid=0) == (
        "bypassPermissions"
    )
    assert pick_permission_mode(None, environ={}, config=cfg, euid=0) == (
        "bypassPermissions"
    )
    cfg.write_text('spawn_permission_mode = "bypass"\nroot_bypass_ok = false\n')
    with pytest.warns(UserWarning):
        assert pick_permission_mode(None, environ={}, config=cfg, euid=0) == ""
    cfg.write_text('root_bypass_ok = "yes"\n')
    with pytest.raises(TypeError, match="root_bypass_ok"):
        pick_permission_mode("bypass", environ={}, config=cfg, euid=0)
    cfg.write_text("[report]\nroot_bypass_ok = true\n")
    with pytest.raises(ValueError, match="root_bypass_ok"):
        pick_permission_mode("bypass", environ={}, config=cfg, euid=0)


def test_root_says_so_when_it_drops_a_bypass_and_how_to_keep_it(tmp_path):
    from crowsnest.spawn import pick_permission_mode

    cfg = tmp_path / "config.toml"
    cfg.write_text('spawn_permission_mode = "bypass"\n')
    with pytest.warns(UserWarning, match="IS_SANDBOX=1.*root_bypass_ok"):
        assert pick_permission_mode(None, environ={}, config=cfg, euid=0) == ""
    with pytest.raises(ValueError, match="IS_SANDBOX=1.*root_bypass_ok"):
        pick_permission_mode("bypass", environ={}, config=cfg, euid=0)


def test_no_warning_when_nothing_is_dropped(tmp_path, recwarn):
    from crowsnest.spawn import pick_permission_mode

    cfg = tmp_path / "config.toml"
    cfg.write_text('spawn_permission_mode = "acceptEdits"\n')
    assert pick_permission_mode(None, environ={}, config=cfg, euid=0) == "acceptEdits"
    assert pick_permission_mode(None, environ={}, config=cfg, euid=1000) == "acceptEdits"
    assert not [w for w in recwarn if issubclass(w.category, UserWarning)]


def test_env_prefix_carries_the_sandbox_variable_the_guard_relied_on():
    # The guard trusts IS_SANDBOX=1 in this process's environment, so the child, which a
    # tmux server starts with *its* environment, must be handed it explicitly.
    tokens = env_prefix({"IS_SANDBOX": "1", "PATH": "/b"}, environ={"PATH": "/b"})
    assert "IS_SANDBOX=1" in tokens
    # and it is never unset: a launcher that sets it itself is left to do so
    tokens = env_prefix({"PATH": "/b"}, environ={"PATH": "/b"})
    assert "IS_SANDBOX" not in " ".join(tokens)


def test_the_cli_prints_a_warning_as_one_plain_line():
    from crowsnest.__main__ import _cli_warning

    line = _cli_warning(UserWarning("kept the default"), UserWarning, "spawn.py", 9)
    assert line == "crowsnest: warning: kept the default\n"


def test_a_spawn_without_a_model_starts_on_the_cheap_default(monkeypatch, tmp_path):
    # #160: an unstated --model used to inherit the account's default (Fable on tw).
    from crowsnest.spawn import DFLT_SPAWN_MODEL

    argv = _record_spawn(monkeypatch, tmp_path, model=None)
    assert argv[argv.index("--model") + 1] == DFLT_SPAWN_MODEL == "sonnet"


def test_the_config_file_names_the_spawn_model(monkeypatch, tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('spawn_model = "haiku"\n')
    argv = _record_spawn(monkeypatch, tmp_path, model=None, config=cfg)
    assert argv[argv.index("--model") + 1] == "haiku"
    # "" there means: inherit the account's default, as before #160
    cfg.write_text('spawn_model = ""\n')
    assert "--model" not in _record_spawn(monkeypatch, tmp_path, model=None, config=cfg)
    # an explicit model, "" included, outranks the file
    cfg.write_text('spawn_model = "haiku"\n')
    argv = _record_spawn(monkeypatch, tmp_path, model="opus", config=cfg)
    assert argv[argv.index("--model") + 1] == "opus"
    assert "--model" not in _record_spawn(monkeypatch, tmp_path, model="", config=cfg)


def test_a_bad_spawn_model_setting_is_refused(tmp_path):
    from crowsnest.config import spawn_model_setting

    cfg = tmp_path / "config.toml"
    cfg.write_text("spawn_model = 3\n")
    with pytest.raises(TypeError, match="spawn_model"):
        spawn_model_setting(path=cfg)
    cfg.write_text('[report]\nspawn_model = "haiku"\n')
    with pytest.raises(ValueError, match="spawn_model"):
        spawn_model_setting(path=cfg)
    assert spawn_model_setting(path=tmp_path / "none.toml") is None


def test_session_model_reads_the_flag_then_the_account_default(tmp_path):
    from crowsnest.spawn import session_model

    flagged = {7: ["claude", "-n", "x", "--model", "opus"]}
    assert session_model(7, home=tmp_path, argv_of=flagged.get) == ("opus", "flag")
    assert session_model(
        7, home=tmp_path, argv_of={7: ["claude", "--model=haiku"]}.get
    ) == ("haiku", "flag")
    bare = {7: ["claude", "-n", "x"]}.get
    assert session_model(7, home=tmp_path, argv_of=bare) == ("", "")
    (tmp_path / "settings.json").write_text('{"model": "fable"}')
    assert session_model(7, home=tmp_path, argv_of=bare) == ("fable", "settings")
    # a prompt that mentions the flag is one argument, not the flag
    prompt = {7: ["claude", "-n", "x", "rerun with --model opus"]}.get
    assert session_model(7, home=tmp_path, argv_of=prompt) == ("fable", "settings")
    # an unreadable command line falls back to the account default too
    assert session_model(7, home=tmp_path, argv_of={}.get) == ("fable", "settings")


def test_spawn_records_the_prompt_head_in_the_lineage(monkeypatch, tmp_path):
    import json

    _record_spawn(monkeypatch, tmp_path, prompt="Fix #7, then read ~/notes/a.md.")
    rec = json.loads((tmp_path / "lineage.jsonl").read_text(encoding="utf-8"))
    assert rec["brief"] == {
        "head": "Fix #7, then read ~/notes/a.md.",
        "refs": ["~/notes/a.md"],
    }


def test_child_env_keeps_the_oauth_token_of_an_unattended_job():
    """The token is the account: without it `claude -p` falls back to an expired login (tw_platform#563)."""
    given = {"CLAUDECODE": "1", "CLAUDE_CODE_OAUTH_TOKEN": "tok", "PATH": "/usr/bin"}
    assert child_env(given) == {"CLAUDE_CODE_OAUTH_TOKEN": "tok", "PATH": "/usr/bin"}


def test_child_env_drops_the_oauth_token_for_another_account_home(tmp_path):
    given = {"CLAUDE_CODE_OAUTH_TOKEN": "tok", "PATH": "/usr/bin"}
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in child_env(given, home=tmp_path / "other")


def _transcript(home, sid, *models_efforts):
    import json

    d = home / "projects" / "-some-repo"
    d.mkdir(parents=True)
    rows = [
        {"type": "api-request", "params": {"model": m, "output_config": {"effort": e}}}
        for m, e in models_efforts
    ]
    (d / f"{sid}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")


def test_original_settings_reads_the_newest_request(tmp_path):
    from crowsnest.spawn import original_settings

    _transcript(
        tmp_path, "s1", ("claude-opus-5-5", "high"), ("claude-fable-5-2", "xhigh")
    )
    assert original_settings("s1", cwd="/some/repo", home=tmp_path) == (
        "claude-fable-5-2",
        "xhigh",
    )
    assert original_settings("nope", cwd="/some/repo", home=tmp_path) == ("", "")


def test_a_resumed_session_keeps_its_model_and_effort_not_the_default(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    _transcript(tmp_path, "s1", ("claude-opus-5-5", "high"))
    seen = []

    def fake_spawner(argv, *, cwd, name, home):
        seen.append(argv)
        write_registry(home, registry_record(4243, "s1", name=name, status="busy"))

    spawn(
        "demo",
        cwd="/some/repo",
        resume="s1",
        spawner=fake_spawner,
        home=tmp_path,
        wait=5.0,
    )
    argv = seen[0]
    assert argv[argv.index("--model") + 1] == "claude-opus-5-5"
    assert argv[argv.index("--effort") + 1] == "high"


def test_a_resumed_session_with_no_record_passes_neither(tmp_path, monkeypatch):
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    seen = []

    def fake_spawner(argv, *, cwd, name, home):
        seen.append(argv)
        write_registry(home, registry_record(4244, "s9", name=name, status="busy"))

    spawn(
        "demo",
        cwd="/some/repo",
        resume="s9",
        spawner=fake_spawner,
        home=tmp_path,
        wait=5.0,
    )
    assert "--model" not in seen[0] and "--effort" not in seen[0]


def test_a_resume_that_recorded_no_model_cannot_poison_the_next_one(tmp_path):
    """Requests after a pre-fix revive are the default's (sonnet/medium), not the session's."""
    import json

    from crowsnest.spawn import original_settings

    d = tmp_path / "projects" / "-some-repo"
    d.mkdir(parents=True)

    def req(ts, m, e):
        return {
            "type": "api-request",
            "timestamp": ts,
            "params": {"model": m, "output_config": {"effort": e}},
        }

    rows = [
        req("2026-11-30T08:00:00.000Z", "claude-opus-5-5", "high"),
        req("2026-11-30T08:30:00.000Z", "claude-opus-5-5", "high"),
        req(
            "2026-11-30T11:00:00.000Z", "claude-sonnet-5-5", "medium"
        ),  # after the revive
    ]
    (d / "s1.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    lineage = tmp_path / "lineage.jsonl"
    start = {"event": "spawn", "session_id": "s1", "at": "2026-11-30T08:00:30+00:00"}
    revive = {"event": "spawn", "session_id": "s1", "at": "2026-11-30T10:55:00+00:00"}
    lineage.write_text(json.dumps(start) + "\n" + json.dumps(revive) + "\n")
    kw = {"cwd": "/some/repo", "home": tmp_path, "lineage_path": lineage}
    assert original_settings("s1", **kw) == ("claude-opus-5-5", "high")
    # a later resume that recorded its model is deliberate: the newest request counts again
    fixed = {
        **revive,
        "at": "2026-11-30T12:00:00+00:00",
        "model": "claude-opus-5-5",
        "effort": "high",
    }
    lineage.write_text(lineage.read_text() + json.dumps(fixed) + "\n")
    rows.append(req("2026-11-30T12:05:00.000Z", "claude-opus-5-5", "high"))
    (d / "s1.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    assert original_settings("s1", **kw) == ("claude-opus-5-5", "high")


def test_a_prompt_starting_with_a_dash_follows_double_dash_and_is_never_a_flag():
    """#190: claude must read a prompt such as ``--model x`` as the prompt."""
    argv = claude_argv("demo", prompt='--settings={"a": 1}', add_dirs=["/a"])
    assert argv[-2:] == ["--", '--settings={"a": 1}']
    assert "--" not in argv[:-2]


def test_dir_list_survives_a_list_longer_than_a_file_name_can_be(tmp_path):
    """#189: ``Path(spec).is_file()`` raised OSError (File name too long)."""
    from crowsnest.__main__ import _dir_list

    dirs = [f"/some/long/directory/name/number/{i:04d}" for i in range(400)]
    assert _dir_list(",".join(dirs)) == dirs
    listing = tmp_path / "dirs.txt"
    listing.write_text("\n".join(dirs[:3]) + "\n")
    assert _dir_list(str(listing)) == dirs[:3]


def test_unexpanded_vars_names_stray_variables_but_not_path_placeholders():
    """#247."""
    from crowsnest.spawn import unexpanded_vars

    assert unexpanded_vars("rules: $COMMON") == ["COMMON"]
    assert unexpanded_vars("see $PP/t/x and $HOME/y and ${PP}") == []
    assert unexpanded_vars("") == []


def test_cli_spawn_warns_on_a_stray_variable_and_refuses_under_strict(monkeypatch):
    import warnings

    from crowsnest import __main__ as cli

    monkeypatch.setattr(
        cli,
        "_spawn",
        lambda *a, **k: {"name": "n", "pid": 0, "session_id": "", "how": "x", "home": ""},
    )
    monkeypatch.setattr(cli.tools, "dispatch_overlap", lambda *a, **k: {})
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cli.spawn("n", cwd="/x", prompt="rules: $COMMON")
    assert any("$COMMON" in str(w.message) for w in caught)
    with pytest.raises(ValueError, match="COMMON"):
        cli.spawn("n", cwd="/x", prompt="rules: $COMMON", strict=True)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cli.spawn("n", cwd="/x", prompt="see $PP/t/x")
    assert not caught


def _tmux_fake(monkeypatch, exists):
    monkeypatch.setattr(spawn_module, "tmux_session_exists", lambda name: exists)
    monkeypatch.setattr(
        spawn_module, "default_spawner", lambda: (lambda *a, **k: None, "tmux")
    )
    monkeypatch.setattr(spawn_module, "_BUILTIN_SPAWNERS", ())


def test_a_slow_start_is_reported_as_started_not_registered(tmp_path, monkeypatch):
    """#227: the tmux session is there, only the registry has not seen it."""
    calls = iter([False, True])  # absent before the start, present after
    monkeypatch.setattr(spawn_module, "tmux_session_exists", lambda name: next(calls))
    monkeypatch.setattr(
        spawn_module, "default_spawner", lambda: (lambda *a, **k: None, "tmux")
    )
    monkeypatch.setattr(spawn_module, "gate", lambda *a, **k: None, raising=False)
    result = spawn(
        "slow",
        cwd="/some/repo",
        home=tmp_path / "h",
        wait=0.1,
        peek=lambda n: "",
        press=lambda n, k: None,
        gate=lambda *a, **k: None,
    )
    assert result["pid"] == 0 and result["started"] is True
    assert "not registered yet" in result["how"] and "do not retry" in result["how"]


def test_spawn_refuses_a_name_whose_tmux_session_already_exists(tmp_path, monkeypatch):
    """#227: a retry after a slow start must not start a second session."""
    monkeypatch.setattr(spawn_module, "tmux_session_exists", lambda name: True)
    monkeypatch.setattr(
        spawn_module, "default_spawner", lambda: (lambda *a, **k: None, "tmux")
    )
    with pytest.raises(ValueError, match="tmux session named 'slow' already exists"):
        spawn(
            "slow",
            cwd="/some/repo",
            home=tmp_path / "h",
            wait=0.1,
            gate=lambda *a, **k: None,
        )


def test_cli_exits_with_its_own_code_when_a_session_started_but_not_registered(
    monkeypatch, capsys
):
    from crowsnest import __main__ as cli

    monkeypatch.setattr(
        cli,
        "_spawn",
        lambda *a, **k: {
            "name": "n",
            "pid": 0,
            "session_id": "",
            "how": "tmux: slow",
            "home": "",
            "started": True,
        },
    )
    monkeypatch.setattr(cli.tools, "dispatch_overlap", lambda *a, **k: {})
    with pytest.raises(SystemExit) as err:
        cli.spawn("n", cwd="/x")
    assert err.value.code == cli.EX_UNREGISTERED
    assert "not confirmed" in capsys.readouterr().out


def test_mcp_prompt_is_told_by_its_heading_line_only():
    from crowsnest.spawn import mcp_prompt

    assert mcp_prompt(
        "│ New MCP server found in .mcp.json: demo\n  1. Use this MCP server"
    )
    assert not mcp_prompt("> tell me about a new MCP server")


@pytest.mark.parametrize("trust", [False, True])
def test_spawn_closes_and_refuses_at_the_new_mcp_server_dialog_even_with_trust(
    tmp_path, monkeypatch, trust
):
    """#294: a spawn never answers it (``--trust`` is for folders), and never hangs on it."""
    monkeypatch.setattr(spawn_module, "_POLL_INTERVAL", 0.01)
    _noop_builtin(monkeypatch, [])
    pressed, closed = [], []
    with pytest.raises(
        spawn_module.McpServerPrompt, match="never approves an MCP server"
    ):
        spawn(
            "demo",
            cwd=str(tmp_path),
            home=tmp_path,
            wait=0.3,
            trust=trust,
            peek=lambda n: "New MCP server found in .mcp.json: x\n1. Use this MCP server",
            press=lambda n, k: pressed.append(k),
            close=closed.append,
        )
    assert pressed == [] and closed == ["demo"]


def _mcp_home(tmp_path, record, *, settings=None):
    home = tmp_path / "acct"
    home.mkdir(exist_ok=True)
    (home / ".claude.json").write_text(json.dumps({"projects": record}))
    if settings is not None:
        (home / "settings.json").write_text(json.dumps(settings))
    return home


def _mcp_project(tmp_path, *names):
    proj = tmp_path / "grp" / "repo"
    proj.mkdir(parents=True)
    (tmp_path / "grp" / ".mcp.json").write_text(
        json.dumps({"mcpServers": {n: {"command": "x"} for n in names}})
    )
    return proj


def test_unapproved_mcp_servers_reads_the_ancestors_mcp_json_against_the_record(tmp_path):
    """#294: a group folder's ``.mcp.json`` reaches a repo below it."""
    from crowsnest.spawn import unapproved_mcp_servers

    proj = _mcp_project(tmp_path, "a", "b")
    home = _mcp_home(tmp_path, {})
    assert unapproved_mcp_servers(proj, home=home) == ["a", "b"]
    home = _mcp_home(
        tmp_path,
        {
            str(proj.resolve()): {
                "enabledMcpjsonServers": ["a"],
                "disabledMcpjsonServers": ["b"],
            }
        },
    )
    assert unapproved_mcp_servers(proj, home=home) == []
    home = _mcp_home(
        tmp_path, {str(proj.resolve()): {"enableAllProjectMcpServers": True}}
    )
    assert unapproved_mcp_servers(proj, home=home) == []
    home = _mcp_home(tmp_path, {}, settings={"enableAllProjectMcpServers": True})
    assert unapproved_mcp_servers(proj, home=home) == []


def test_unapproved_mcp_servers_is_empty_without_an_mcp_json_and_unknown_without_a_record(
    tmp_path,
):
    from crowsnest.spawn import unapproved_mcp_servers

    plain = tmp_path / "plain"
    plain.mkdir()
    assert unapproved_mcp_servers(plain, home=tmp_path / "nohome") == []
    proj = _mcp_project(tmp_path, "a")
    assert unapproved_mcp_servers(proj, home=tmp_path / "nohome") is None


def test_spawn_refuses_before_starting_when_an_mcp_server_is_undecided(
    tmp_path, monkeypatch
):
    from crowsnest.spawn import McpServerPrompt

    proj = _mcp_project(tmp_path, "demo-server")
    home = _mcp_home(tmp_path, {})
    started = []
    _noop_builtin(monkeypatch, started)
    monkeypatch.setattr(spawn_module, "trusted", lambda *a, **k: True)
    with pytest.raises(McpServerPrompt, match="demo-server"):
        spawn("demo", cwd=str(proj), home=home, wait=0.1)
    assert started == []


def test_reports_to_with_a_home_names_that_home_not_the_label_alone(monkeypatch):
    """#410.1: `--reports-to lookout@iq` must not record the lookout of this home."""
    import importlib

    _spawn = importlib.import_module("crowsnest.spawn")
    from crowsnest import tools

    calls = []

    def resolve(name, **kw):
        calls.append((name, kw))
        raise KeyError("none")

    monkeypatch.setattr(tools, "resolve", resolve)
    assert _spawn._session_id_named("lookout@iq") == ""
    assert calls == [("lookout@iq", {"all_homes": True, "exact": True})]

    class Found:
        session_id = "L-iq"

    monkeypatch.setattr(tools, "resolve", lambda name, **kw: Found())
    assert _spawn._session_id_named("lookout@iq") == "L-iq"


# --- coverage lane: the tmux helpers and the id a spawn records for a name -----------


def test_the_tmux_helpers_name_the_exact_session(monkeypatch):
    import importlib

    _spawn = importlib.import_module("crowsnest.spawn")
    seen = []
    monkeypatch.setattr(
        _spawn.subprocess, "run", lambda argv, **kw: seen.append(argv) or None
    )
    _spawn._tmux_press("cn", "Enter")
    _spawn._tmux_close("cn")
    assert seen == [
        ["tmux", "send-keys", "-t", "=cn:", "Enter"],  # a pane target, never a prefix
        ["tmux", "kill-session", "-t", "=cn"],
    ]


def test_the_id_recorded_for_a_name_is_never_a_guess_between_two(monkeypatch):
    import importlib
    from types import SimpleNamespace

    _spawn = importlib.import_module("crowsnest.spawn")
    from crowsnest import registry, tools

    def live(*ids, label="lookout"):
        return lambda home=None: [SimpleNamespace(session_id=i, label=label) for i in ids]

    monkeypatch.setattr(registry, "live_sessions", live("only"))
    assert _spawn._session_id_named("lookout") == "only"
    assert _spawn._session_id_named("someone-else") == ""  # no such label
    monkeypatch.setattr(registry, "live_sessions", live("a", "b"))
    assert _spawn._session_id_named("lookout") == ""  # two: no guess

    def broken(home=None):
        raise OSError("registry unreadable")

    monkeypatch.setattr(registry, "live_sessions", broken)
    assert _spawn._session_id_named("lookout") == ""  # a lost id may not cost a session

    def boom(name, **kw):
        raise RuntimeError("anything")

    monkeypatch.setattr(tools, "resolve", boom)
    assert _spawn._session_id_named("lookout@iq") == ""


def test_tmux_probes_say_no_without_tmux_and_read_the_pane_when_there_is_one(monkeypatch):
    import importlib

    _spawn = importlib.import_module("crowsnest.spawn")

    def no_tmux(*a, **k):
        raise FileNotFoundError("tmux")

    monkeypatch.setattr(_spawn.subprocess, "run", no_tmux)
    assert _spawn.tmux_session_exists("cn") is False
    assert _spawn._tmux_peek("cn") == ""

    def done(code, out=""):
        return lambda argv, **k: SimpleNamespace(returncode=code, stdout=out)

    monkeypatch.setattr(_spawn.subprocess, "run", done(0, "hello"))
    assert _spawn.tmux_session_exists("cn") and _spawn._tmux_peek("cn") == "hello"
    monkeypatch.setattr(_spawn.subprocess, "run", done(1, "ignored"))
    assert not _spawn.tmux_session_exists("cn") and _spawn._tmux_peek("cn") == ""


def test_the_oom_tier_is_best_effort(monkeypatch, tmp_path):
    import importlib

    from crowsnest import guard

    _spawn = importlib.import_module("crowsnest.spawn")
    calls = []
    monkeypatch.setattr(guard, "PROC", tmp_path / "no-proc")
    monkeypatch.setattr(guard, "oom_pass", lambda **kw: calls.append(kw))
    _spawn._set_tier(SimpleNamespace(), config=None)
    assert calls == []  # no /proc: nothing to set
    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(guard, "PROC", tmp_path / "proc")
    _spawn._set_tier(SimpleNamespace(), config=None)
    assert len(calls) == 1

    def broken(**kw):
        raise OSError("read-only")

    monkeypatch.setattr(guard, "oom_pass", broken)
    _spawn._set_tier(SimpleNamespace(), config=None)  # never raises


def test_unapproved_mcp_servers_reads_the_projects_own_settings(tmp_path):
    """#553: an approval in the project's ``.claude/settings*.json`` is a decision."""
    from crowsnest.spawn import unapproved_mcp_servers

    proj = _mcp_project(tmp_path, "a", "b")
    home = _mcp_home(tmp_path, {})
    claude_dir = proj / ".claude"
    claude_dir.mkdir()
    local = claude_dir / "settings.local.json"
    local.write_text(json.dumps({"enabledMcpjsonServers": ["a"]}))
    assert unapproved_mcp_servers(proj, home=home) == ["b"]
    (claude_dir / "settings.json").write_text(
        json.dumps({"disabledMcpjsonServers": ["b"]})
    )
    assert unapproved_mcp_servers(proj, home=home) == []
    # the group folder's settings reach a repo below it, as its .mcp.json does
    (claude_dir / "settings.json").unlink()
    local.unlink()
    group = tmp_path / "grp" / ".claude"
    group.mkdir()
    (group / "settings.local.json").write_text(
        json.dumps({"enableAllProjectMcpServers": True})
    )
    assert unapproved_mcp_servers(proj, home=home) == []
    # decided by the project alone: no account record needed
    assert unapproved_mcp_servers(proj, home=tmp_path / "nohome") == []


def test_project_settings_that_decide_nothing_leave_the_server_undecided(tmp_path):
    from crowsnest.spawn import unapproved_mcp_servers

    proj = _mcp_project(tmp_path, "a")
    (proj / ".claude").mkdir()
    (proj / ".claude" / "settings.local.json").write_text(
        json.dumps({"enableAllProjectMcpServers": False, "enabledMcpjsonServers": "a"})
    )
    (proj / ".claude" / "settings.json").write_text("[1, 2]")
    assert unapproved_mcp_servers(proj, home=_mcp_home(tmp_path, {})) == ["a"]
    assert unapproved_mcp_servers(proj, home=tmp_path / "nohome") is None


def test_the_home_directorys_claude_folder_is_never_project_settings(
    tmp_path, monkeypatch
):
    """``~/.claude`` is an account's home: its settings approve nothing for a project."""
    from crowsnest.spawn import unapproved_mcp_servers

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"enableAllProjectMcpServers": True})
    )
    proj = _mcp_project(tmp_path, "a")
    assert unapproved_mcp_servers(proj, home=_mcp_home(tmp_path, {})) == ["a"]


def test_spawn_starts_a_folder_whose_own_settings_approved_the_server(
    tmp_path, monkeypatch
):
    """#553: the refused spawn of 2026-12-08, now started."""
    proj = _mcp_project(tmp_path, "demo-server")
    (proj / ".claude").mkdir()
    (proj / ".claude" / "settings.local.json").write_text(
        json.dumps(
            {"enableAllProjectMcpServers": True, "enabledMcpjsonServers": ["demo-server"]}
        )
    )
    home = _mcp_home(tmp_path, {})
    started = []
    _noop_builtin(monkeypatch, started)
    monkeypatch.setattr(spawn_module, "trusted", lambda *a, **k: True)
    spawn("demo", cwd=str(proj), home=home, wait=0.1)
    assert started


@pytest.mark.parametrize(
    "argv, mode",
    [
        (["-n", "--dangerously-skip-permissions"], ""),
        (
            ["-n", "--permission-mode=plan", "--permission-mode", "acceptEdits"],
            "acceptEdits",
        ),
        (["--append-system-prompt", "--permission-mode", "plan"], ""),
        (["-n", "--model", "--", "--permission-mode", "plan"], ""),
        (["--tools", "", "--", "--permission-mode=plan"], ""),
        (["--max-turns", "3", "--permission-mode", "plan"], "plan"),
        (["--model=opus", "--permission-mode=plan"], "plan"),
        (["-pn", "--permission-mode=plan"], ""),
        (["-cn", "x", "--permission-mode=plan"], "plan"),
        (["-rn", "--permission-mode=plan"], "plan"),  # resumes a session called "n"
        (["--agent-color", "--permission-mode=plan"], ""),
    ],
)
def test_what_an_option_takes_as_its_value_is_no_option(argv, mode):
    found = spawn_module.spawner_permission_mode(
        {"CLAUDE_PID": "7"}, argv_of=lambda pid: ["claude", *argv]
    )
    assert found == mode


def test_a_model_is_read_from_an_option_and_not_from_a_value():
    argv = ["claude", "-n", "--model", "--model", "haiku", "--model", "opus"]
    assert spawn_module.session_model(7, home="/none", argv_of=lambda pid: argv) == (
        "opus",
        "flag",
    )


@pytest.mark.parametrize(
    "line, mode",
    [
        ("claude --permission-mode plan", "plan"),
        ("claude -n my session --dangerously-skip-permissions", ""),
        ("claude --permission-mode bypassPermissions", ""),
        ("claude --permission-mode acceptEdits", ""),
        ("claude --permission-mode auto", ""),
        ("claude --permission-mode is what it says", ""),
    ],
)
def test_a_line_whose_arguments_are_a_guess_gives_no_wider_mode(line, mode):
    joined = spawn_module._Joined(line.split())
    found = spawn_module.spawner_permission_mode(
        {"CLAUDE_PID": "7"}, argv_of=lambda pid: joined
    )
    assert found == mode
