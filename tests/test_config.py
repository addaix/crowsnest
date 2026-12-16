import sys

import pytest

from crowsnest.config import Home, claude_bin_setting, config_path, homes


def test_default_is_one_local_home_when_no_config(tmp_path):
    [home] = homes(path=tmp_path / "missing.toml")
    assert home.name == "local" and home.remote is False


def test_config_lists_homes_in_order_with_defaults(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[[homes]]\nname = "main"\npath = "~/.claude"\n\n'
        '[[homes]]\npath = "/srv/other"\n\n'
        '[[homes]]\nname = "server"\npath = "/cache/server"\nremote = true\nfresh_seconds = 120\n'
    )
    found = homes(path=cfg)
    assert [h.name for h in found] == ["main", "other", "server"]
    assert found[0].path.is_absolute() and found[0].path.name == ".claude"
    assert found[2] == Home("server", found[2].path, remote=True, fresh_seconds=120.0)


def test_entry_without_a_path_is_an_error(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[[homes]]\nname = "nowhere"\n')
    with pytest.raises(ValueError):
        homes(path=cfg)


def test_config_path_honours_the_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("CROWSNEST_CONFIG", str(tmp_path / "x.toml"))
    assert config_path() == tmp_path / "x.toml"


def test_claude_bin_setting_is_empty_when_the_file_does_not_name_one(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[[homes]]\nname = "main"\npath = "~/.claude"\n')
    assert claude_bin_setting(path=cfg) == ""


def test_claude_bin_setting_reads_the_top_level_key(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('claude_bin = "claude-next"\n[[homes]]\nname = "m"\npath = "~/.c"\n')
    assert claude_bin_setting(path=cfg) == "claude-next"
    assert [h.name for h in homes(path=cfg)] == ["m"]


def test_claude_bin_setting_survives_a_file_with_no_homes_at_all(tmp_path):
    """`claude_bin` alone is a legitimate config file; it must not read as "no file"."""
    cfg = tmp_path / "config.toml"
    cfg.write_text('claude_bin = "claude-next"\n')
    assert claude_bin_setting(path=cfg) == "claude-next"
    assert len(homes(path=cfg)) == 1


def test_claude_bin_under_a_homes_entry_is_refused_not_ignored(tmp_path):
    """The silent mistake: TOML gives every key after a table header to that table, so a
    `claude_bin` at the bottom of the file becomes a field of the last home and does
    nothing at all."""
    cfg = tmp_path / "config.toml"
    cfg.write_text('[[homes]]\nname = "main"\npath = "~/.c"\nclaude_bin = "x"\n')
    with pytest.raises(ValueError) as exc:
        claude_bin_setting(path=cfg)
    assert "main" in str(exc.value) and "above the first" in str(exc.value)


def test_a_non_string_claude_bin_is_refused(tmp_path):
    """Otherwise `claude_bin = 12` produces an error telling you to run `type -a 12`."""
    cfg = tmp_path / "config.toml"
    cfg.write_text("claude_bin = 12\n")
    with pytest.raises(TypeError) as exc:
        claude_bin_setting(path=cfg)
    assert "must be a string" in str(exc.value)


def test_mirror_home_is_live_while_its_stamp_is_fresh(tmp_path):
    import json
    import os
    import time

    from crowsnest.config import homes, liveness_rule
    from crowsnest.registry import MIRROR_STAMP, live_sessions

    mirror = tmp_path / "mac"
    (mirror / "sessions").mkdir(parents=True)
    old = time.time() - 6 * 3600  # idle for hours: a freshness rule would drop it
    (mirror / "sessions" / "4242.json").write_text(
        json.dumps(
            {
                "pid": 4242,
                "sessionId": "abc",
                "cwd": "/w",
                "name": "w",
                "status": "idle",
                "updatedAt": old * 1000,
                "statusUpdatedAt": old * 1000,
            }
        )
    )
    cfg = tmp_path / "c.toml"
    # A TOML literal string (single quotes), so a Windows path's backslashes stay as written.
    cfg.write_text(
        f'[[homes]]\nname = "mac"\npath = \'{mirror}\'\nliveness = "mirror"\nfresh_seconds = 300\n'
    )
    (home,) = homes(path=cfg)
    assert home.remote and home.liveness == "mirror"
    rule = liveness_rule(home)
    assert live_sessions(home=home.path, is_live=rule) == []  # no stamp: nobody is live
    (mirror / MIRROR_STAMP).touch()
    assert [s.pid for s in live_sessions(home=home.path, is_live=rule)] == [4242]
    os.utime(mirror / MIRROR_STAMP, (old, old))  # the other machine stopped pushing
    assert live_sessions(home=home.path, is_live=rule) == []


def test_unknown_liveness_is_refused(tmp_path):
    import pytest

    from crowsnest.config import homes

    cfg = tmp_path / "c.toml"
    cfg.write_text('[[homes]]\nname = "x"\npath = "/x"\nliveness = "psychic"\n')
    with pytest.raises(ValueError, match="liveness"):
        homes(path=cfg)


@pytest.mark.parametrize("zone", ["~", "/", "proj", "../x", "~/.."])
def test_a_drop_zone_that_holds_the_home_folder_or_is_relative_is_refused(tmp_path, zone):
    """#394: a zone exempts every checkout under it from the unlanded-work check."""
    from crowsnest.config import guard_settings

    cfg = tmp_path / "config.toml"
    cfg.write_text(f'[guard]\ndrop_zones = ["{zone}"]\n')
    with pytest.raises(ValueError, match="drop_zones"):
        guard_settings(path=cfg)
    cfg.write_text('[guard]\ndrop_zones = ["~/deploys/site"]\n')
    assert guard_settings(path=cfg).drop_zones == ("~/deploys/site",)


def _repo(path):
    (path / ".git").mkdir(parents=True)


def test_a_drop_zone_that_holds_other_checkouts_is_refused(tmp_path):
    """#414: a folder of many repositories would exempt each from the unlanded check."""
    from crowsnest.config import guard_settings

    for name in ("a", "b"):
        _repo(tmp_path / "many" / name)
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'[guard]\ndrop_zones = ["{(tmp_path / "many").as_posix()}"]\n')
    with pytest.raises(ValueError, match="2 other git checkouts"):
        guard_settings(path=cfg)


def test_a_drop_zone_that_is_one_checkout_or_holds_one_is_accepted(tmp_path):
    from crowsnest.config import guard_settings

    _repo(tmp_path / "site")
    _repo(tmp_path / "parent" / "only")
    cfg = tmp_path / "config.toml"
    for zone in (tmp_path / "site", tmp_path / "parent"):
        cfg.write_text(f'[guard]\ndrop_zones = ["{zone.as_posix()}"]\n')
        assert guard_settings(path=cfg).drop_zones == (zone.as_posix(),)


def test_a_checkout_that_holds_another_is_refused_and_home_parents_are_too(tmp_path):
    from crowsnest.config import guard_settings

    _repo(tmp_path / "site")
    _repo(tmp_path / "site" / "vendor" / "lib")
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'[guard]\ndrop_zones = ["{(tmp_path / "site").as_posix()}"]\n')
    with pytest.raises(ValueError, match="other git checkouts"):
        guard_settings(path=cfg)
    if sys.platform == "win32":
        return  # the home parents below are POSIX paths
    for zone in ("/home", "/Users", "/root"):
        cfg.write_text(f'[guard]\ndrop_zones = ["{zone}"]\n')
        with pytest.raises(ValueError, match="drop_zones"):
            guard_settings(path=cfg)


def test_a_drop_zone_whose_submodule_points_into_its_own_git_is_accepted(tmp_path):
    """A submodule is part of the zone's checkout, not another one (#472); a nested
    checkout of its own, or a .git file pointing elsewhere, is still refused."""
    from crowsnest.config import guard_settings

    site = tmp_path / "site"
    _repo(site)
    (site / ".git" / "modules" / "lib").mkdir(parents=True)
    (site / "vendor" / "lib").mkdir(parents=True)
    (site / "vendor" / "lib" / ".git").write_text("gitdir: ../../.git/modules/lib\n")
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'[guard]\ndrop_zones = ["{site.as_posix()}"]\n')
    assert guard_settings(path=cfg).drop_zones == (site.as_posix(),)
    _repo(site / "vendor" / "lib" / "inner")  # a real clone inside the submodule
    with pytest.raises(ValueError, match="other git checkouts"):
        guard_settings(path=cfg)
    inner_git = site / "vendor" / "lib" / "inner" / ".git"
    inner_git.rename(site / "vendor" / "lib" / "inner" / "was-git")
    assert guard_settings(path=cfg).drop_zones == (site.as_posix(),)
    (site / ".git" / "worktrees" / "wt").mkdir(parents=True)  # a linked worktree
    (site / "wt").mkdir()
    (site / "wt" / ".git").write_text("gitdir: ../.git/worktrees/wt\n")
    with pytest.raises(ValueError, match="other git checkouts"):
        guard_settings(path=cfg)
    (site / "wt" / ".git").rename(site / "wt" / "was-git")
    (site / "vendor" / "lib" / ".git").write_text(f"gitdir: {tmp_path}/elsewhere/.git\n")
    with pytest.raises(ValueError, match="other git checkouts"):
        guard_settings(path=cfg)


# --- [courier] actions_store: a local store whose held actions this courier carries ---


_PAGE_KEY = "A" * 43 + "="  # 32 bytes in base64: any public key will do


def _actions_store_config(tmp_path, line, *, page_key=True):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        "[courier]\nremote = 'box:/srv/db'\n"
        + (f"page_key = '{_PAGE_KEY}'\n" if page_key else "")
        + line
    )
    return cfg


def test_actions_store_is_unset_by_default_and_read_when_set(tmp_path, monkeypatch):
    from crowsnest import courier
    from crowsnest.config import courier_settings

    monkeypatch.setattr(courier, "actions_supported", lambda: True)
    assert courier_settings(path=_actions_store_config(tmp_path, "")).actions_store == ""
    store = (tmp_path / "db").as_posix()
    cfg = _actions_store_config(tmp_path, f"actions_store = '{store}'\n")
    assert courier_settings(path=cfg).actions_store == store


@pytest.mark.parametrize(
    "where", ["box:/srv/db", "me@box:/srv/db", "https://example.com/db", "s3://bucket/db"]
)
def test_actions_store_must_be_a_local_path(tmp_path, monkeypatch, where):
    from crowsnest import courier
    from crowsnest.config import courier_settings

    monkeypatch.setattr(courier, "actions_supported", lambda: True)
    cfg = _actions_store_config(tmp_path, f"actions_store = '{where}'\n")
    with pytest.raises(ValueError, match=r"\[courier\] actions_store is a local path"):
        courier_settings(path=cfg)


def test_actions_store_needs_the_pages_key(tmp_path, monkeypatch):
    from crowsnest import courier
    from crowsnest.config import courier_settings

    monkeypatch.setattr(courier, "actions_supported", lambda: True)
    store = (tmp_path / "db").as_posix()
    cfg = _actions_store_config(tmp_path, f"actions_store = '{store}'\n", page_key=False)
    with pytest.raises(ValueError, match=r"actions_store needs \[courier\] page_key"):
        courier_settings(path=cfg)


def test_actions_store_is_refused_where_held_actions_cannot_run(tmp_path, monkeypatch):
    from crowsnest import courier
    from crowsnest.config import courier_settings

    monkeypatch.setattr(courier, "actions_supported", lambda: False)
    store = (tmp_path / "db").as_posix()
    cfg = _actions_store_config(tmp_path, f"actions_store = '{store}'\n")
    with pytest.raises(ValueError, match="held actions run on Linux and macOS only"):
        courier_settings(path=cfg)


@pytest.mark.parametrize(
    "store, said",
    [
        ("rel/db", "actions_store is an absolute path"),
        ("box:/srv/db", "actions_store is the store remote already names"),
    ],
)
def test_actions_store_is_absolute_and_not_remote(tmp_path, monkeypatch, store, said):
    from crowsnest import courier
    from crowsnest.config import courier_settings

    monkeypatch.setattr(courier, "actions_supported", lambda: True)
    cfg = _actions_store_config(tmp_path, f"actions_store = '{store}'\n")
    if store == "box:/srv/db":  # the same store, local on both sides
        local = (tmp_path / "db").as_posix()
        cfg.write_text(cfg.read_text().replace("'box:/srv/db'", f"'{local}'"))
    with pytest.raises(ValueError, match=said):
        courier_settings(path=cfg)
