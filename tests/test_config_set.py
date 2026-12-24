"""``crowsnest config set`` / ``unset`` (#581, #565): one line, checked by the real reader."""

from __future__ import annotations

import io
import json
import os
import stat

import pytest

from crowsnest import config, configset
from crowsnest.__main__ import main

START = (
    "# my settings\n"
    'spawn_model = "sonnet"\n'
    "\n"
    "[guard]\n"
    "# the floor\n"
    "min_available = 300  # MB\n"
    "\n"
    "# the next table\n"
    "[[homes]]\n"
    'name = "server"\n'
    'path = "/synced/server"\n'
    "remote = true\n"
)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    file = tmp_path / "config.toml"
    file.write_text(START)
    monkeypatch.setenv("CROWSNEST_CONFIG", str(file))
    for var in configset.SESSION_VARS:
        monkeypatch.delenv(var, raising=False)
    return file


class _Tty(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def person(monkeypatch):
    """A person at a terminal who answers yes, for the mechanics of a protected key."""
    monkeypatch.setattr(configset, "no_person", lambda **kw: "")
    monkeypatch.setattr("sys.stdin", _Tty("y\n" * 20))


def run(capsys, verb, *argv):
    try:
        out = main(["config", verb, *argv])
        code = 0
    except SystemExit as exc:
        code = exc.code
        out = None
    captured = capsys.readouterr()
    return code, (captured.out + (out or "")).strip(), captured.err.strip()


def leftovers(file):
    return sorted(p.name for p in file.parent.iterdir() if p.name.endswith(".new"))


def test_a_key_goes_under_its_table_and_the_reader_sees_it(cfg, capsys):
    code, out, _ = run(capsys, "set", "guard.swap_above_gb", "8")
    assert code == 0
    assert "guard.swap_above_gb: (unset) -> 8" in out
    assert config.guard_settings().swap_above_gb == 8
    text = cfg.read_text()
    assert text == START.replace(
        "min_available = 300  # MB\n", "min_available = 300  # MB\nswap_above_gb = 8\n"
    )
    assert (cfg.parent / "config.toml.bak").read_text() == START


def test_setting_the_value_it_has_is_a_no_op(cfg, capsys):
    code, out, _ = run(capsys, "set", "guard.min_available", "300")
    assert code == 0 and "no change" in out
    assert cfg.read_text() == START
    assert not (cfg.parent / "config.toml.bak").exists()


def test_a_key_already_set_is_refused_without_replace(cfg, capsys):
    code, _, err = run(capsys, "set", "guard.min_available", "500")
    assert code == 2 and "--replace" in err
    assert cfg.read_text() == START


def test_replace_keeps_the_lines_comment(cfg, capsys, person):
    code, out, _ = run(capsys, "set", "guard.min_available", "500", "--replace")
    assert code == 0 and "300 -> 500" in out
    assert "min_available = 500  # MB\n" in cfg.read_text()
    assert config.guard_settings().min_available_mb == 500


@pytest.mark.parametrize(
    "key, value, says",
    [
        ("guard.no_such_key", "1", "has no no_such_key"),
        ("guard.swap_above_gb", '"x"', "swap_above_gb"),
        ("guard.beacon", "mac", "resources"),
    ],
)
def test_what_the_reader_refuses_leaves_the_file_as_it_was(cfg, capsys, key, value, says):
    code, _, err = run(capsys, "set", key, value)
    assert code == 2 and says in err and "file unchanged" in err
    assert str(cfg) in err and ".new" not in err
    assert cfg.read_text() == START
    assert leftovers(cfg) == []


@pytest.mark.parametrize(
    "key", ["nosuch.key", "nosuch", "courier.owner_keys.claude-ai", "lander.x"]
)
def test_a_key_it_does_not_write_exits_2(cfg, capsys, key):
    code, _, _ = run(capsys, "set", key, "1")
    assert code == 2
    assert cfg.read_text() == START


def test_a_new_table_is_appended(cfg, capsys):
    code, _, _ = run(capsys, "set", "attention.evening_hour", "20")
    assert code == 0
    assert cfg.read_text().endswith("remote = true\n\n[attention]\nevening_hour = 20\n")
    assert config.attention_settings().evening_hour == 20


def test_no_file_yet_makes_one_readable_by_the_owner_only(tmp_path, monkeypatch, capsys):
    file = tmp_path / "sub" / "config.toml"
    monkeypatch.setenv("CROWSNEST_CONFIG", str(file))
    code, _, _ = run(capsys, "set", "guard.swap_above_gb", "4")
    assert code == 0
    assert file.read_text() == "[guard]\nswap_above_gb = 4\n"
    if os.name != "nt":  # Windows keeps no POSIX mode
        assert stat.S_IMODE(file.stat().st_mode) == 0o600


def test_a_top_level_key_goes_above_the_first_header(cfg, capsys, person):
    cfg.write_text(START.replace('spawn_model = "sonnet"\n', ""))
    before = cfg.read_text()
    code, _, _ = run(capsys, "set", "spawn_model", "haiku")
    assert code == 0
    assert config.spawn_model_setting() == "haiku"
    assert cfg.read_text() == before.replace(
        "\n[guard]", '\nspawn_model = "haiku"\n\n[guard]', 1
    )


def test_dry_run_prints_the_diff_and_writes_nothing(cfg, capsys):
    code, out, _ = run(capsys, "set", "guard.swap_above_gb", "8", "--dry-run")
    assert code == 0 and "+swap_above_gb = 8" in out
    assert cfg.read_text() == START and leftovers(cfg) == []


def test_unset_removes_the_line_and_again_is_a_no_op(cfg, capsys, person):
    code, out, _ = run(capsys, "unset", "guard.min_available")
    assert code == 0 and "300 -> (unset)" in out
    assert "min_available" not in cfg.read_text()
    assert "# the floor" in cfg.read_text()
    code, out, _ = run(capsys, "unset", "guard.min_available")
    assert code == 0 and "no change" in out


def test_json_answer(cfg, capsys):
    code, out, _ = run(capsys, "set", "guard.swap_above_gb", "8", "--json")
    got = json.loads(out)
    assert code == 0 and got["before"] is None and got["after"] == 8 and got["changed"]


def test_a_value_over_several_lines_is_left_to_a_person(cfg, capsys):
    cfg.write_text('[guard]\nprotect = [\n  "lookout",\n]\n')
    with pytest.raises(configset.ConfigRefused, match="by hand"):
        configset.change("guard.protect", ["x"], replace=True, confirm=lambda d: True)
    assert cfg.read_text() == '[guard]\nprotect = [\n  "lookout",\n]\n'


def test_a_quoted_number_is_a_string():
    assert configset.parse_value('"8"') == "8"
    assert configset.parse_value("user@host:/srv/x") == "user@host:/srv/x"


def test_a_symlinked_file_is_edited_where_it_points(tmp_path, monkeypatch):
    real = tmp_path / "dotfiles" / "config.toml"
    real.parent.mkdir()
    real.write_text(START)
    link = tmp_path / "config.toml"
    link.symlink_to(real)
    monkeypatch.setenv("CROWSNEST_CONFIG", str(link))
    configset.change("guard.swap_above_gb", 8)
    assert link.is_symlink() and "swap_above_gb = 8" in real.read_text()


# -- protected keys --------------------------------------------------------------------


def test_only_the_safe_keys_go_without_a_person(cfg, capsys):
    for key, value in [
        ("trust.roots", '["/x"]'),
        ("courier.watcher", '["lookout"]'),
        ("spawn_permission_mode", "bypass"),
        ("publish.command", '["sh", "-c", "x {page}"]'),
        ("guard.require_done", "false"),
        ("depends_on.enabled", "false"),
        # the spawn gate, the close pass, the bin, every spawn's spend (#581 review 2)
        ("guard.max_sessions", "100000"),
        ("guard.session_mb", "1"),
        ("guard.reserve", "0"),
        ("guard.resources", "true"),
        ("guard.propose_every_hours", "0"),
        ("guard.bin_keep_days", "0"),
        ("guard.bin_stale_hours", "0"),
        # what a copy writes into, retention, the close proposal, unbounded budgets (#581 review 3)
        ("guard.recent_days", "1"),
        ("guard.propose_idle_days", "0"),
    ]:
        code, out, err = run(capsys, "set", key, value)
        assert code == 77 and "protected" in err, key
    assert cfg.read_text() == START
    assert configset.protected("guard.beacon")  # its history is where a copy writes
    code, out, _ = run(capsys, "set", "guard.reap", "apply", "--dry-run", "--json")
    assert code == 0 and json.loads(out)["protected"] is True and cfg.read_text() == START
    code, _, err = run(capsys, "unset", "guard.min_available")
    assert code == 77 and "min_available" in cfg.read_text()  # the spawn gate
    code, _, err = run(capsys, "set", "spawn_model", "opus", "--replace")
    assert code == 77 and "asked no one" in err
    cfg.write_text(START.replace("[guard]\n", '[guard]\nreap = "apply"\n'))
    code, _, err = run(capsys, "unset", "guard.reap")
    assert code == 77 and "reap" in cfg.read_text()


def test_the_two_budgets_are_safe_and_their_readers_refuse_past_a_cap(cfg, capsys):
    """#587: `inf` passed `> 0`, then made `spawn` crash after its session started
    (`dispatch_overlap.budget`) or every questions scan read every transcript ever
    written (`questions.keep_days`). Their readers cap them, so they are safe again."""
    for key, bad in [
        ("dispatch_overlap.budget", "inf"),
        ("dispatch_overlap.budget", "1e9"),
        ("dispatch_overlap.budget", "nan"),
        ("questions.keep_days", "inf"),
        ("questions.keep_days", "1e12"),
        ("questions.keep_days", "nan"),
        # the caps and floors (#605 review): a year of transcripts and gists, a spawn
        # that outlasts its caller's tool call, a register emptied without a word
        ("dispatch_overlap.budget", "61"),
        ("dispatch_overlap.budget", "0.5"),
        ("questions.keep_days", "61"),
        ("questions.keep_days", "0.5"),
    ]:
        code, _, err = run(capsys, "set", key, bad)
        assert code != 0 and "protected" not in err, (key, bad)
        if bad != "nan":  # `nan` is refused before its reader: it is no TOML number
            assert "finite" in err or "from 1" in err, (key, bad, err)  # what it takes
        assert cfg.read_text() == START, (key, bad)
    for key, good in [
        ("dispatch_overlap.budget", "60"),
        ("dispatch_overlap.budget", "1"),
        ("questions.keep_days", "60"),
        ("questions.keep_days", "1"),
    ]:
        assert not configset.protected(key)
        code, _, err = run(capsys, "set", key, good, "--replace")
        assert code == 0, (key, err)


def test_every_safe_key_is_one_its_reader_knows(tmp_path):
    """A safe key that no reader knows is a typo or a key that was renamed."""
    from crowsnest.configget import TOP_LEVEL

    for dotted in configset.SAFE:
        if dotted in TOP_LEVEL:
            continue
        section, key = dotted.split(".")
        file = tmp_path / f"{section}.toml"
        file.write_text(f"[{section}]\nzzz_not_a_key = 1\n")
        with pytest.raises(ValueError) as got:
            configset.SECTIONS[section](path=file)
        assert key in str(got.value).split("it knows", 1)[1], dotted


def test_a_protected_key_is_written_when_confirmed(cfg):
    seen = []
    configset.change(
        "guard.reap", "apply", confirm=lambda diff: seen.append(diff) or True
    )
    assert '+reap = "apply"' in seen[0]
    assert config.guard_settings().reap == "apply"


def test_a_protected_key_declined_leaves_the_file(cfg):
    with pytest.raises(configset.NeedsPerson):
        configset.change("guard.reap", "apply", confirm=lambda diff: False)
    assert cfg.read_text() == START and leftovers(cfg) == []


def test_a_file_changed_meanwhile_is_left_alone(cfg):
    def meddle(diff):
        cfg.write_text(START + "\n# someone else\n")
        return True

    with pytest.raises(configset.ConfigRefused, match="changed while"):
        configset.change("guard.reap", "apply", confirm=meddle)
    assert cfg.read_text().endswith("# someone else\n") and leftovers(cfg) == []


def test_only_a_person_at_a_terminal_with_no_agent_in_sight_is_asked():
    tty, none = _Tty(), (lambda: False)
    assert configset.person_at_terminal(environ={}, stdin=tty, under_claude=none)
    for var in configset.SESSION_VARS:
        assert not configset.person_at_terminal(
            environ={var: "1"}, stdin=tty, under_claude=none
        ), var
    assert not configset.person_at_terminal(
        environ={}, stdin=io.StringIO(), under_claude=none
    )
    assert not configset.person_at_terminal(
        environ={}, stdin=tty, under_claude=lambda: True
    )


#: Added to every made-up pid, above any real one: the runner's parent is never among them.
FAR = 10**7


def test_a_claude_ancestor_is_found_up_the_process_tree():
    import os

    me = os.getppid()

    def argv_of(pid, cmd):  # as /proc or `ps -o comm=` would give the executable
        exe = {
            FAR + 40: "/srv/me/.local/bin/claude",
            FAR
            + 41: "/Users/x/Library/Application Support/Claude/claude-code/2.1.0/claude",
        }
        return [exe.get(pid, cmd.split()[0]).encode()]

    rows = [
        (me, FAR + 50, "bash"),
        (FAR + 50, FAR + 40, "/usr/bin/script -qec x"),
        (FAR + 40, 1, "claude ..."),
    ]
    assert configset._claude_ancestor(rows, argv_of=argv_of)
    assert configset._claude_ancestor(
        [(me, FAR + 41, "bash"), (FAR + 41, 1, "x")], argv_of=argv_of
    )
    assert not configset._claude_ancestor(
        [(me, FAR + 50, "bash"), (FAR + 50, 1, "sshd: root")], argv_of=argv_of
    )
    assert not configset._claude_ancestor([], argv_of=argv_of)
    # claude only among an ancestor's arguments: a tmux server spawn started, an editor
    tmux = "tmux new-session -d -s w env -u X /root/.local/bin/claude --resume x"
    first_word = lambda pid, cmd: [w.encode() for w in cmd.split()[:1]]  # noqa: E731
    for cmd in (tmux, "vim /root/notes/claude", "bash /root/.claude/hooks/x.sh"):
        rows = [(me, FAR + 60, "-bash"), (FAR + 60, 1, cmd)]
        assert not configset._claude_ancestor(rows, argv_of=first_word), cmd
        # what the whole command line would have said: claude is among its words
        assert configset._claude_ancestor(
            rows, argv_of=lambda pid, c: [w.encode() for w in c.split()][-1:]
        ) == cmd.endswith("claude"), cmd


def test_an_ancestors_argv_comes_from_proc_else_ps(monkeypatch):
    """#581 review: the default reader gives the executable, and node's script with it."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    if Path(f"/proc/{os.getpid()}/cmdline").exists():
        argv = configset._argv_of(os.getpid(), "")
        assert Path(argv[0].decode()).name == Path(sys.orig_argv[0]).name

    def no_proc(self):
        raise OSError("no /proc")

    monkeypatch.setattr(Path, "read_bytes", no_proc)
    npm = "node /usr/lib/node_modules/@anthropic-ai/claude-code/cli.js --resume x"
    ps = subprocess.CompletedProcess([], 0, stdout="/usr/local/bin/node\n")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: ps)
    argv = configset._argv_of(FAR + 70, npm)
    assert argv[0] == b"/usr/local/bin/node" and b"claude-code" in argv[1]
    me = os.getppid()
    up = [(me, FAR + 70, "bash"), (FAR + 70, 1, npm)]
    assert configset._claude_ancestor(up)
    # an npm Claude Code titles itself: ps gives `claude` for the line and node for the file
    titled = [(me, FAR + 70, "bash"), (FAR + 70, 1, "claude")]
    assert configset._claude_ancestor(titled)
    for title in ("my web server", "claude-web-terminal: listening"):
        assert not configset._claude_ancestor([*titled[:1], (FAR + 70, 1, title)])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError))
    assert configset._claude_ancestor(up)  # first word


def test_a_refusal_says_why_no_one_was_asked():
    tty, none = _Tty(), (lambda: False)
    assert "CLAUDE_PID" in configset.no_person(
        environ={"CLAUDE_PID": "1"}, stdin=tty, under_claude=none
    )
    assert "terminal" in configset.no_person(environ={}, stdin=io.StringIO())
    assert "claude" in configset.no_person(
        environ={}, stdin=tty, under_claude=lambda: True
    )


def test_a_trailing_comment_makes_the_value_text():
    assert configset.parse_value("true # c") == "true # c"
    assert configset.parse_value('"x#y"') == "x#y"


def test_the_cli_asks_a_person_at_a_terminal(cfg, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", _Tty("y\n"))
    monkeypatch.setattr(configset, "_claude_ancestor", lambda: False)
    code, out, err = run(capsys, "set", "guard.reap", "apply")
    assert code == 0
    assert '(unset) -> "apply"' in out and '+reap = "apply"' in err
    assert config.guard_settings().reap == "apply"


# -- the review's edge cases (#581) ---------------------------------------------------


def test_crlf_line_endings_are_kept(cfg, capsys):
    cfg.write_bytes(b"[guard]\r\nmin_available = 300\r\n")
    code, _, _ = run(capsys, "set", "guard.swap_above_gb", "8")
    assert code == 0
    assert cfg.read_bytes() == b"[guard]\r\nmin_available = 300\r\nswap_above_gb = 8\r\n"


def test_a_reader_warning_is_a_refusal(cfg, monkeypatch):
    import warnings

    def warns(*, path=None):
        warnings.warn("dropped a bad value", stacklevel=1)

    readers = {**configset.SECTIONS, "guard": warns}
    with pytest.raises(configset.ConfigRefused, match="dropped a bad value"):
        configset.change("guard.swap_above_gb", 8, readers=readers)
    assert cfg.read_text() == START


def test_a_value_is_one_toml_value_or_text():
    assert configset.parse_value("8\nmax_closes = 99") == "8\nmax_closes = 99"
    with pytest.raises(configset.ConfigRefused, match="quote it"):
        configset.toml_value(configset.parse_value("2026-01-01"))
    assert configset.toml_value("a\x7fb") == '"a\\u007fb"'
    with pytest.raises(configset.ConfigRefused, match="UTF-8"):
        configset.toml_value("x\udcff")


def test_an_int_and_its_float_are_the_same_value(cfg, capsys):
    cfg.write_text("[guard]\nidle_hours = 24\n")
    assert (
        configset.change("guard.idle_hours", 24.0, confirm=lambda d: True)["changed"]
        is False
    )
    assert configset.change("guard.swap_above_gb", 4)["changed"] is True
    cfg.write_text("[guard]\nmax_sessions = 3\n")  # an int field: 3.0 is no "no change"
    with pytest.raises(configset.ConfigRefused, match="max_sessions"):
        configset.change("guard.max_sessions", 3.0, confirm=lambda d: True)
    assert not configset._same(True, 1) and configset._same([1, 2.0], [1.0, 2])
    cfg.write_text(
        "[guard]\nprotect = [1]\n"
    )  # [1.0] over [1] is checked by the reader too
    with pytest.raises(configset.ConfigRefused):
        configset.change("guard.protect", [1.0], confirm=lambda d: True)


def test_a_replaced_line_keeps_its_indent(cfg):
    cfg.write_text("[guard]\n  min_available = 300\n")
    configset.change("guard.min_available", 400, replace=True, confirm=lambda d: True)
    assert cfg.read_text() == "[guard]\n  min_available = 400\n"


def test_set_then_get_reads_it_back_by_either_spelling(cfg, capsys, person):
    from crowsnest import configget

    configset.change("guard.reserve_mb", 2000, confirm=lambda d: True)
    assert "reserve = 2000" in cfg.read_text()
    assert configget.get("guard.reserve") == configget.get("guard.reserve_mb") == 2000
    assert configget.get("spawn_model") == "sonnet"
    assert configget.get("guard.min_available") == 300
    code, _, _ = run(capsys, "set", "spawn_model", "haiku", "--replace")
    assert code == 0
    try:
        main(["config", "get", "spawn_model", "--quiet"])
    except SystemExit as exc:
        assert not exc.code
