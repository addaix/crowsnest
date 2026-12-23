"""A disk that fills while a batch is landing, and what the lander clears before it asks for
room (#771)."""

from __future__ import annotations

import pytest
from test_lander import (  # noqa: F401
    FakeForge,
    _mergeset_data,
    run_tick,
    settings,
    sh,
    world,
)

from crowsnest import lander
from crowsnest.__main__ import _lander_line


def _full_once_landed(monkeypatch, forge):
    """The lander's own files take nothing more from the first squash on."""
    landed, real = [], forge.squash

    def squash(*args, **kwargs):
        landed.append(1)
        return real(*args, **kwargs)

    forge.squash = squash
    for name in ("_update_state", "_append_run"):
        write = getattr(lander, name)

        def maybe(*args, _write=write, **kwargs):
            if landed:
                raise OSError(28, "No space left on device")
            return _write(*args, **kwargs)

        monkeypatch.setattr(lander, name, maybe)


def test_a_disk_that_fills_while_landing_still_sends_the_bad_change_back(
    world,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "fine\n"}))
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "bad\n"}))
    _full_once_landed(monkeypatch, forge)
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    assert [x["id"] for x in out["landed"]] == ["#1"]
    assert [x["id"] for x in out["sent_back"]] == ["#2"]
    assert "**Landed**" in forge.said(1) and lander.LABEL not in forge.labels[2]
    assert "No space left" in out["state_error"]
    assert "; not written down: " in _lander_line(out)


def test_nor_when_the_base_was_trusted_and_has_to_be_checked_again(
    world,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """The base's last check stands, so the change that fails alone is not blamed yet."""
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "fine\n"}))
    assert run_tick(world, forge, tmp_path)[0]["state"] == "landed"
    forge.add_pr(2, "f2", world.branch("f2", {"c.txt": "fine\n"}))
    forge.add_pr(3, "f3", world.branch("f3", {"b.txt": "bad\n"}))
    with monkeypatch.context() as full:
        _full_once_landed(full, forge)
        out, _ = run_tick(world, forge, tmp_path)
    assert (out["state"], out["sent_back"]) == ("landed", []), out
    assert [x["id"] for x in out["landed"]] == ["#2"] and out["state_error"]
    assert [x["id"] for x in out["held"]] == ["#3"]
    out, _ = run_tick(world, forge, tmp_path)  # there is room again
    assert [x["id"] for x in out["sent_back"]] == ["#3"] and "state_error" not in out


@pytest.fixture
def cleared(world, tmp_path):  # noqa: F811
    """``(worktree) -> result`` of a tick put off for want of room, which has cleared it."""

    def tick(worktree):
        forge = FakeForge(world)
        forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "fine\n"}))
        limits = settings(world, min_free_gb=1e9, worktree=str(worktree))
        out, _ = run_tick(world, forge, tmp_path, settings=limits)
        return out

    return tick


def _checkout(world, where):  # noqa: F811
    """A checkout as a gate run leaves it: an ignored install, and a report."""
    sh(world.checkout, "worktree", "add", "-q", "--detach", str(where), "origin/main")
    exclude = where / sh(where, "rev-parse", "--git-path", "info/exclude")
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("node_modules\n")
    for path in ("node_modules/kept.js", "report/left.html"):
        (where / path).parent.mkdir()
        (where / path).write_text("x\n")
    return where


def test_the_clean_before_room_keeps_what_git_ignores(world, tmp_path, cleared):  # noqa: F811
    where = _checkout(world, tmp_path / "gate")
    out = cleared(where)
    assert out["waiting_on"] == "room on the disk"
    assert not (where / "report").exists()  # what the last gate run left
    assert (
        where / "node_modules" / "kept.js"
    ).exists()  # an install, hours to make again


def test_a_checkout_git_cannot_clean_is_no_error(world, tmp_path, cleared):  # noqa: F811
    where = tmp_path / "gate"
    where.mkdir()
    (where / ".git").write_text("gitdir: /nowhere\n")
    out = cleared(where)
    assert (out["state"], out["waiting_on"]) == ("waiting", "room on the disk"), out


def test_a_folder_that_is_no_checkout_is_never_cleaned(world, tmp_path, cleared):  # noqa: F811
    """Git would take the repository it stands in for its own, and clear that."""
    outer = _checkout(world, tmp_path / "outer")
    where = outer / "gate"
    where.mkdir()
    (where / "mine.txt").write_text("x\n")
    out = cleared(where)
    assert out["waiting_on"] == "room on the disk"
    assert (where / "mine.txt").exists()
