"""``crowsnest config get SECTION.KEY`` (#526): one value, read-only, an exit status."""

from __future__ import annotations

import json

import pytest

from crowsnest import configget
from crowsnest.__main__ import main


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    file = tmp_path / "config.toml"
    file.write_text(
        '[courier]\nowner_sources = ["console"]\n\n[courier.deliver_hosts]\nserver = "box"\n'
        "\n[guard]\nmin_available = 321\n"
        '\n[[homes]]\nname = "server"\npath = "/synced/server"\nremote = true\n'
    )
    monkeypatch.setenv("CROWSNEST_CONFIG", str(file))
    return file


def run(capsys, *argv):
    try:
        main(["config", "get", *argv])
        code = 0
    except SystemExit as exc:
        code = exc.code
    out = capsys.readouterr()
    return code, out.out.strip(), out.err.strip()


def test_a_set_mapping_prints_as_json_and_exits_0(cfg, capsys):
    code, out, _ = run(capsys, "courier.deliver_hosts")
    assert code == 0 and json.loads(out) == {"server": "box"}


def test_a_scalar_prints_as_text(cfg, capsys):
    assert run(capsys, "guard.min_available_mb")[:2] == (0, "321")


def test_a_path_goes_into_a_mapping(cfg, capsys):
    assert run(capsys, "courier.deliver_hosts.server")[:2] == (0, "box")


def test_an_unset_or_empty_value_exits_1_and_prints_nothing(cfg, capsys):
    code, out, err = run(capsys, "courier.owner_keys")  # a mapping, empty here
    assert (code, out, err) == (1, "", "")


def test_a_missing_section_or_key_exits_2_and_says_which(cfg, capsys):
    code, _, err = run(capsys, "courier.no_such_setting")
    assert code == 2 and "courier.no_such_setting" in err
    code, _, err = run(capsys, "nosuch.x")
    assert code == 2 and "nosuch" in err and "courier" in err


def test_quiet_prints_nothing_but_keeps_the_exit_status(cfg, capsys):
    assert run(capsys, "courier.deliver_hosts", "--quiet") == (0, "", "")
    assert run(capsys, "courier.owner_keys", "--quiet")[0] == 1


def test_json_makes_a_scalar_json(cfg, capsys):
    assert run(capsys, "guard.min_available_mb", "--json")[:2] == (0, "321")
    assert run(capsys, "courier.deliver_hosts.server", "--json")[:2] == (0, '"box"')


def test_it_reads_the_file_it_is_given_and_never_writes_it(cfg, tmp_path, capsys):
    before = cfg.read_text()
    other = tmp_path / "other.toml"
    other.write_text("[guard]\nmin_available = 7\n")
    assert run(capsys, "guard.min_available_mb", "--config", str(other))[:2] == (0, "7")
    assert cfg.read_text() == before and other.read_text().endswith("= 7\n")


def test_zero_and_false_are_set_values():
    assert configget.is_set(0) and configget.is_set(False)
    assert not configget.is_set(None) and not configget.is_set(())


def test_a_private_or_dunder_name_is_never_followed(cfg, capsys):
    assert run(capsys, "courier.__class__")[0] == 2


def test_an_entry_a_mapping_does_not_hold_is_unset_not_an_unknown_key(cfg, capsys):
    assert run(capsys, "courier.deliver_hosts.nobody", "--quiet") == (1, "", "")
    assert run(capsys, "courier.owner_keys.claude-ai", "--quiet") == (1, "", "")
    assert run(capsys, "courier.deliver_hosts.server", "--quiet") == (0, "", "")
