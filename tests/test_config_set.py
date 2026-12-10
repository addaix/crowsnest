"""``crowsnest config set`` / ``unset`` (#581, #565): one line, checked by the real reader."""

from __future__ import annotations

import io
import json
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
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    return file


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


def test_replace_keeps_the_lines_comment(cfg, capsys):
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
    code, _, _ = run(capsys, "set", "report.ledger_dir", "/tmp/ledgers")
    assert code == 0
    assert cfg.read_text().endswith(
        'remote = true\n\n[report]\nledger_dir = "/tmp/ledgers"\n'
    )
    assert str(config.report_settings().ledger_dir) == "/tmp/ledgers"


def test_no_file_yet_makes_one_readable_by_the_owner_only(tmp_path, monkeypatch, capsys):
    file = tmp_path / "sub" / "config.toml"
    monkeypatch.setenv("CROWSNEST_CONFIG", str(file))
    code, _, _ = run(capsys, "set", "guard.swap_above_gb", "4")
    assert code == 0
    assert file.read_text() == "[guard]\nswap_above_gb = 4\n"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600


def test_a_top_level_key_goes_above_the_first_header(cfg, capsys):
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


def test_unset_removes_the_line_and_again_is_a_no_op(cfg, capsys):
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


# -- trust anchors ---------------------------------------------------------------------


def test_a_trust_anchor_is_refused_without_a_persons_yes(cfg, capsys):
    for key, value in [
        ("trust.roots", '["/x"]'),
        ("courier.watcher", '["lookout"]'),
        ("spawn_permission_mode", "bypass"),
    ]:
        code, _, err = run(capsys, "set", key, value)
        assert code == 2 and "trust anchor" in err
    assert cfg.read_text() == START


def test_a_trust_anchor_is_written_when_confirmed(cfg):
    seen = []
    configset.change(
        "guard.reap", "apply", confirm=lambda diff: seen.append(diff) or True
    )
    assert '+reap = "apply"' in seen[0]
    assert config.guard_settings().reap == "apply"


def test_a_trust_anchor_declined_leaves_the_file(cfg):
    with pytest.raises(configset.ConfigRefused):
        configset.change("guard.reap", "apply", confirm=lambda diff: False)
    assert cfg.read_text() == START and leftovers(cfg) == []


def test_a_file_changed_meanwhile_is_left_alone(cfg):
    def meddle(diff):
        cfg.write_text(START + "\n# someone else\n")
        return True

    with pytest.raises(configset.ConfigRefused, match="changed while"):
        configset.change("guard.reap", "apply", confirm=meddle)
    assert cfg.read_text().endswith("# someone else\n") and leftovers(cfg) == []


class _Tty(io.StringIO):
    def isatty(self):
        return True


def test_only_a_person_at_a_terminal_outside_a_session_is_asked():
    tty = _Tty()
    assert configset.person_at_terminal(environ={}, stdin=tty)
    assert not configset.person_at_terminal(environ={"CLAUDECODE": "1"}, stdin=tty)
    assert not configset.person_at_terminal(
        environ={"CLAUDE_CODE_SESSION_ID": "s"}, stdin=tty
    )
    assert not configset.person_at_terminal(environ={}, stdin=io.StringIO())


def test_the_cli_asks_a_person_at_a_terminal(cfg, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", _Tty("y\n"))
    code, out, err = run(capsys, "set", "guard.reap", "apply")
    assert code == 0 and '"report" -> "apply"' not in out  # it was unset, not "report"
    assert '(unset) -> "apply"' in out and '+reap = "apply"' in err
    assert config.guard_settings().reap == "apply"
