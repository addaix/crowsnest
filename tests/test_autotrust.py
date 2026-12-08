"""Opt-in trust roots (#559): spawn and revive trust the person's own repositories under
a root, as ``--trust`` does. Off by default; never a folder outside a root, under an
excluded path, without a git origin, or whose origin is not one of the owners.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from test_spawn import _dialog, _home_with_trust, _noop_builtin

from crowsnest import autotrust
from crowsnest.config import TrustSettings, trust_settings
from crowsnest.spawn import _resolved, spawn

spawn_module = sys.modules["crowsnest.spawn"]


def _repo(path, origin="https://github.com/me/thing.git"):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if origin:
        subprocess.run(
            ["git", "-C", str(path), "remote", "add", "origin", origin], check=True
        )
    return path


def _config(tmp_path, body):
    config = tmp_path / "crowsnest.toml"
    config.write_text(body)
    return config


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    return root


def _on(tmp_path, root, extra=""):
    return _config(
        tmp_path,
        f'[trust]\nroots = ["{root.as_posix()}"]\nowners = ["me", "Org"]\n{extra}',
    )


# --- the setting ---------------------------------------------------------------------


def test_off_by_default():
    assert TrustSettings().roots == ()
    assert TrustSettings().exclude == ("forks", "_tmp", "misc")
    assert not TrustSettings().enabled


def test_the_config_reads_and_checks_the_table(tmp_path, root):
    got = trust_settings(path=_on(tmp_path, root))
    assert got.enabled and got.owners == ("me", "Org")
    for bad in (
        'roots = "x"',
        "roots = [1]",
        'roots = ["/"]',
        'exclude = ["../up"]',
        'owners = "me"',
        "colour = 1",
    ):
        with pytest.raises(ValueError):
            trust_settings(path=_config(tmp_path, f"[trust]\n{bad}\n"))


# --- the verdict ----------------------------------------------------------------------


def test_a_repository_of_an_owner_under_a_root_is_trusted(tmp_path, root):
    repo = _repo(root / "t" / "thing")
    (repo / "sub").mkdir()
    check = autotrust.checker(config=_on(tmp_path, root))
    assert check(str(repo))
    assert check(str(repo / "sub"))


def test_owner_names_match_whatever_their_case(tmp_path, root):
    repo = _repo(root / "t" / "x", origin="git@github.com:org/x.git")
    assert autotrust.checker(config=_on(tmp_path, root))(str(repo))


@pytest.mark.parametrize(
    "where, origin, why",
    [
        ("forks/theirs", "https://github.com/me/theirs.git", "excluded"),
        ("_tmp/x", "https://github.com/me/x.git", "excluded"),
        ("misc/x", "https://github.com/me/x.git", "excluded"),
        ("t/stranger", "https://github.com/someone/x.git", "not one of"),
        ("t/nogit", None, "no GitHub origin"),
        ("t/elsewhere", "https://gitlab.com/me/x.git", "no GitHub origin"),
    ],
)
def test_what_is_never_trusted(tmp_path, root, where, origin, why):
    repo = _repo(root / where, origin=origin)
    settings = trust_settings(path=_on(tmp_path, root))
    ok, reason = autotrust.verdict(str(repo), settings=settings, owners=settings.owners)
    assert not ok and why in reason
    assert autotrust.checker(config=_on(tmp_path, root))(str(repo)) == ""


def test_a_folder_outside_every_root_or_in_no_repository_is_never_trusted(tmp_path, root):
    outside = _repo(tmp_path / "elsewhere" / "x")
    plain = root / "t" / "plain"
    plain.mkdir(parents=True)
    check = autotrust.checker(config=_on(tmp_path, root))
    assert check(str(outside)) == "" and check(str(plain)) == ""


def test_off_nothing_is_trusted(tmp_path, root):
    repo = _repo(root / "t" / "thing")
    assert autotrust.checker(config=_config(tmp_path, ""))(str(repo)) == ""


def test_owners_default_to_the_rendered_table_minus_merge_no(tmp_path, root, monkeypatch):
    table = tmp_path / "owners.json"
    table.write_text(
        json.dumps(
            {
                "owners": {
                    "me": {"merge": "yes"},
                    "org": {"merge": "if-no-outside-collaborators"},
                    "client": {"merge": "no"},
                }
            }
        )
    )
    monkeypatch.setenv("PRIV_OWNERS", str(table))
    assert autotrust.rendered_owners() == ("me", "org")
    config = _config(tmp_path, f'[trust]\nroots = ["{root.as_posix()}"]\n')
    check = autotrust.checker(config=config)
    assert check(str(_repo(root / "a" / "mine")))
    assert check(str(_repo(root / "a" / "c", origin="https://github.com/client/c"))) == ""
    monkeypatch.setenv("PRIV_OWNERS", str(tmp_path / "missing.json"))
    assert autotrust.rendered_owners() == ()
    assert autotrust.checker(config=config)(str(root / "a" / "mine")) == ""


# --- spawn and revive use it ----------------------------------------------------------


def test_spawn_records_trust_for_an_auto_trusted_folder(tmp_path, root, monkeypatch):
    repo = _repo(root / "t" / "thing")
    home = _home_with_trust(tmp_path, {})
    calls = []
    _noop_builtin(monkeypatch, calls)
    spawn("demo", cwd=str(repo), home=home, wait=0.05, config=_on(tmp_path, root))
    saved = json.loads((home / ".claude.json").read_text())["projects"]
    assert saved[str(_resolved(repo))]["hasTrustDialogAccepted"] is True
    assert len(calls) == 1


def test_spawn_still_refuses_what_auto_trust_does_not_cover(tmp_path, root, monkeypatch):
    repo = _repo(root / "forks" / "theirs")
    home = _home_with_trust(tmp_path, {})
    _noop_builtin(monkeypatch, [])
    with pytest.raises(spawn_module.UntrustedFolder):
        spawn("demo", cwd=str(repo), home=home, wait=0.05, config=_on(tmp_path, root))
    ok = _repo(root / "t" / "ok")
    with pytest.raises(spawn_module.UntrustedFolder, match="other"):
        spawn(
            "demo",
            cwd=str(ok),
            add_dirs=[str(tmp_path / "other")],
            home=home,
            wait=0.05,
            config=_on(tmp_path, root),
        )


def test_spawn_answers_the_dialog_in_the_pane_for_an_auto_trusted_cwd(
    tmp_path, root, monkeypatch
):
    monkeypatch.setattr(spawn_module, "_POLL_INTERVAL", 0.01)
    _noop_builtin(monkeypatch, [])
    repo = _repo(root / "t" / "thing")
    pressed = []
    screens = {0: _dialog(False), 1: _dialog(True)}
    spawn(
        "demo",
        cwd=str(repo),
        home=tmp_path,
        wait=0.3,
        config=_on(tmp_path, root),
        peek=lambda name: screens.get(len(pressed), "> "),
        press=lambda name, key: pressed.append(key),
        close=lambda name: pytest.fail("an auto-trusted spawn never closes its session"),
    )
    assert pressed == ["Down", "Enter"]


def test_off_spawn_refuses_as_before(tmp_path, root, monkeypatch):
    repo = _repo(root / "t" / "thing")
    home = _home_with_trust(tmp_path, {})
    _noop_builtin(monkeypatch, [])
    with pytest.raises(spawn_module.UntrustedFolder, match="--trust"):
        spawn("demo", cwd=str(repo), home=home, wait=0.05, config=_config(tmp_path, ""))


# --- the audit ------------------------------------------------------------------------


def test_the_audit_lists_untrusted_trees_per_home_and_writes_nothing(tmp_path, root):
    mine = _repo(root / "t" / "mine")
    trusted = _repo(root / "t" / "done")
    _repo(root / "t" / "stranger", origin="https://github.com/someone/x")
    _repo(root / "forks" / "theirs")
    home = _home_with_trust(
        tmp_path, {str(_resolved(trusted)): {"hasTrustDialogAccepted": True}}
    )
    before = (home / ".claude.json").read_text()
    config = _config(
        tmp_path,
        f'[[homes]]\nname = "a"\npath = "{home.as_posix()}"\n\n'
        f'[trust]\nroots = ["{root.as_posix()}"]\nowners = ["me"]\n',
    )
    got = autotrust.audit(config=config)
    (acct,) = got["homes"]
    listed = {row["folder"]: row for row in acct["untrusted"]}
    assert set(listed) == {str(_resolved(mine)), str(_resolved(root / "t" / "stranger"))}
    assert listed[str(_resolved(mine))]["auto"] is True
    assert listed[str(_resolved(root / "t" / "stranger"))]["auto"] is False
    assert got["excluded"] == 1 and got["enabled"] is True
    assert (home / ".claude.json").read_text() == before


def test_the_audit_takes_roots_before_the_setting_is_on(tmp_path, root):
    _repo(root / "t" / "mine")
    home = _home_with_trust(tmp_path, {})
    config = _config(tmp_path, f'[[homes]]\nname = "a"\npath = "{home.as_posix()}"\n')
    got = autotrust.audit(config=config, roots=[str(root)], owners=["me"])
    assert got["enabled"] is False and len(got["homes"][0]["untrusted"]) == 1


def test_the_cli_says_only_the_person_turns_it_on(tmp_path, root, capsys):
    from crowsnest import __main__ as cli

    assert "never" in (cli.trust.__doc__ or "") and "agent" in cli.trust.__doc__
