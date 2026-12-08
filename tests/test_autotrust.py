"""Opt-in trust roots (#559): spawn and revive trust the person's own repositories under
a root, as ``--trust`` does. Off by default; never a folder outside a root, under an
excluded path, without a git origin, or whose origin is not one of the owners.
"""

from __future__ import annotations

import json
import os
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
    _commit(repo, "sub/code.py")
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


# --- review round: what must never be vouched for -------------------------------------


def _commit(repo, rel="README.md"):
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x")
    subprocess.run(["git", "-C", str(repo), "add", rel], check=True)


def test_a_fork_with_a_strangers_upstream_is_not_vouched_for(tmp_path, root):
    repo = _repo(root / "t" / "forked")
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "remote",
            "add",
            "upstream",
            "https://github.com/stranger/x.git",
        ],
        check=True,
    )
    assert autotrust.checker(config=_on(tmp_path, root))(str(repo)) == ""


def test_a_remote_rewritten_by_insteadof_is_judged_as_git_resolves_it(tmp_path, root):
    repo = _repo(root / "t" / "sneaky", origin="https://github.com/me/x.git")
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "config",
            "url.https://github.com/stranger/.insteadOf",
            "https://github.com/me/",
        ],
        check=True,
    )
    assert autotrust.checker(config=_on(tmp_path, root))(str(repo)) == ""


def test_an_untracked_folder_inside_an_owned_repository_is_not_vouched_for(
    tmp_path, root
):
    repo = _repo(root / "t" / "own")
    _commit(repo, "src/code.py")
    (repo / "data" / "download" / ".claude").mkdir(parents=True)
    check = autotrust.checker(config=_on(tmp_path, root))
    assert check(str(repo)) and check(str(repo / "src"))
    assert check(str(repo / "data" / "download")) == ""


def test_a_strangers_repository_nested_in_an_owned_one_is_not_vouched_for(tmp_path, root):
    outer = _repo(root / "t" / "own")
    inner = _repo(outer / "vendor" / "theirs", origin="https://github.com/stranger/x")
    assert autotrust.checker(config=_on(tmp_path, root))(str(inner)) == ""


@pytest.mark.parametrize("case", ["Forks", "FORKS", "Misc"])
def test_exclusions_ignore_letter_case(tmp_path, root, case):
    repo = _repo(root / case / "x")
    assert autotrust.checker(config=_on(tmp_path, root))(str(repo)) == ""


def test_a_root_holding_the_home_folder_or_writable_by_all_is_refused(
    tmp_path, monkeypatch
):
    home = tmp_path / "users" / "me"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # what Windows reads for the home
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o1777)
    posix = [str(shared)] if os.name == "posix" else []
    for bad in (str(tmp_path / "users"), str(home), "~/..", *posix):
        with pytest.raises(ValueError, match="trust root"):
            TrustSettings(roots=(bad,))
    TrustSettings(roots=(str(home / "proj"),))


def test_a_malformed_trust_table_warns_and_spawns_as_if_off(tmp_path, root, monkeypatch):
    repo = _repo(root / "t" / "thing")
    home = _home_with_trust(tmp_path, {})
    _noop_builtin(monkeypatch, [])
    config = _config(tmp_path, '[trust]\nroots = "not a list"\n')
    with (
        pytest.warns(UserWarning, match=r"\[trust\]"),
        pytest.raises(spawn_module.UntrustedFolder, match="--trust"),
    ):
        spawn("demo", cwd=str(repo), home=home, wait=0.05, config=config)


def test_the_add_directory_dialog_needs_every_added_folder_vouched_for(
    tmp_path, root, monkeypatch
):
    monkeypatch.setattr(spawn_module, "_POLL_INTERVAL", 0.01)
    _noop_builtin(monkeypatch, [])
    repo = _repo(root / "t" / "thing")
    add_dialog = "Add this directory?\n❯ Yes, add it\n  No, exit\n"
    closed = []
    with pytest.raises(spawn_module.UntrustedFolder, match="add directory"):
        spawn(
            "demo",
            cwd=str(repo),
            add_dirs=[str(tmp_path / "Downloads")],
            home=tmp_path / "no-record",
            wait=0.3,
            config=_on(tmp_path, root),
            peek=lambda name: add_dialog,
            press=lambda name, key: pytest.fail("never answered"),
            close=closed.append,
        )
    assert closed == ["demo"]


def test_the_imports_dialog_is_left_to_the_trust_flag(tmp_path, root, monkeypatch):
    monkeypatch.setattr(spawn_module, "_POLL_INTERVAL", 0.01)
    _noop_builtin(monkeypatch, [])
    repo = _repo(root / "t" / "thing")
    imports = "External imports\n❯ Yes, allow external imports\n  No, disable external imports\n"
    with pytest.raises(spawn_module.UntrustedFolder, match="external imports"):
        spawn(
            "demo",
            cwd=str(repo),
            home=tmp_path / "no-record",
            wait=0.3,
            config=_on(tmp_path, root),
            peek=lambda name: imports,
            press=lambda name, key: pytest.fail("never answered"),
            close=lambda name: None,
        )


def test_off_spawn_runs_no_git(tmp_path, root, monkeypatch):
    repo = _repo(root / "t" / "thing")
    _noop_builtin(monkeypatch, [])
    monkeypatch.setattr(autotrust, "_git", lambda *a: pytest.fail("git ran while off"))
    spawn(
        "demo",
        cwd=str(repo),
        home=tmp_path / "no-record",
        wait=0.05,
        config=_config(tmp_path, ""),
    )


def test_the_audit_says_unknown_for_an_account_with_no_record(tmp_path, root):
    _repo(root / "t" / "mine")
    config = _config(
        tmp_path, f'[[homes]]\nname = "a"\npath = "{(tmp_path / "nohome").as_posix()}"\n'
    )
    (acct,) = autotrust.audit(config=config, roots=[str(root)], owners=["me"])["homes"]
    assert acct["unknown"] is True and acct["untrusted"] == []


def test_audit_roots_keep_the_configs_owners(tmp_path, root):
    _repo(root / "t" / "mine")
    home = _home_with_trust(tmp_path, {})
    config = _config(
        tmp_path,
        f'[[homes]]\nname = "a"\npath = "{home.as_posix()}"\n\n[trust]\nowners = ["me"]\n',
    )
    got = autotrust.audit(config=config, roots=[str(root)])
    assert got["owners"] == ["me"] and got["homes"][0]["untrusted"][0]["auto"] is True
