"""An untracked path nothing changed since before the session began is not its work, though
its commands name it; anything the session may have put there still keeps it."""

import os
import time

import pytest
from test_ownwork_inspected import (  # noqa: F401 -- fixtures
    _git,
    _found,
    _tool,
    _work,
    git_env,
    repo,
)

from crowsnest import ownwork

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows keeps no change time")


@pytest.fixture
def began(repo, monkeypatch):  # noqa: F811
    """A shared checkout with a folder of old build output, and the moment after."""
    monkeypatch.setattr(ownwork, "BEFORE_SLACK_S", 0.0)
    (repo / "examples" / "demo").mkdir(parents=True)
    (repo / "examples" / "demo" / "out.mp4").write_text("old render")
    time.sleep(0.05)  # a disk's clock ticks in milliseconds
    now = time.time()
    time.sleep(0.05)
    return now


def _bash(command):
    return _tool("Bash", command=command)


def test_an_old_folder_listed_on_a_line_that_writes_elsewhere_keeps_nothing(
    repo, tmp_path, began  # noqa: F811
):  # fmt: skip
    line = f"mkdir -p {tmp_path}/scratch; ls {repo}/examples | head"
    work = _work(tmp_path, _bash(line), cwd=repo)
    assert _found(work, repo, since=began) == []
    assert _found(work, repo, since=0.0)  # when the session began is not known: kept


def test_an_old_file_moved_or_copied_in_keeps_it(repo, tmp_path, began):  # noqa: F811
    old = tmp_path / "old.txt"
    old.write_text("x")
    os.utime(old, (1, 1))
    os.replace(old, repo / "old.txt")
    work = _work(tmp_path, _bash(f"mv {old} {repo}/old.txt"), cwd=repo)
    assert "old.txt" in _found(work, repo, since=began)[0]


@pytest.mark.parametrize(
    "act",
    [
        lambda demo: (demo / "out.mp4").write_text("a new render"),
        lambda demo: (demo / "new.txt").write_text("x"),
        lambda demo: (demo / "out.mp4").rename(demo.parent.parent / "a.mp4"),
        lambda demo: os.utime(demo / "out.mp4", (1, 1)),
    ],
    ids=["rewritten", "added to", "moved out of", "backdated"],
)
def test_a_folder_it_changed_deep_inside_keeps_it(repo, tmp_path, began, act):  # noqa: F811
    act(repo / "examples" / "demo")
    work = _work(tmp_path, _bash(f"cp x {repo}/examples/demo/"), cwd=repo)
    assert _found(work, repo, since=began)


def test_a_folder_moved_in_and_partly_committed_keeps_it(repo, tmp_path, monkeypatch):  # noqa: F811
    """A move sets the folder's own ctime, never that of the files it takes along."""
    monkeypatch.setattr(ownwork, "BEFORE_SLACK_S", 0.0)
    draft = tmp_path / "draft" / "pkg"
    draft.mkdir(parents=True)
    (draft / "a.py").write_text("a")
    (draft / "b.py").write_text("b")
    time.sleep(0.05)
    began = time.time()
    time.sleep(0.05)
    os.replace(draft, repo / "pkg")
    _git("add", "pkg/a.py", cwd=repo)
    _git("commit", "-qm", "half of it", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    work = _work(tmp_path, _bash(f"mv {draft} {repo}/pkg"), cwd=repo)
    assert "b.py" in _found(work, repo, since=began)[0]


def test_an_old_link_is_judged_as_the_link_not_where_it_leads(
    repo, tmp_path, monkeypatch  # noqa: F811
):  # fmt: skip
    monkeypatch.setattr(ownwork, "BEFORE_SLACK_S", 0.0)
    there = tmp_path / "worktrees"
    there.mkdir()
    (repo / "link").symlink_to(there)
    time.sleep(0.05)
    began = time.time()
    time.sleep(0.05)
    (there / "new").write_text("x")
    work = _work(tmp_path, _bash(f"echo x > {there}/new; touch {there}"), cwd=repo)
    assert _found(work, repo, since=began) == []
    (repo / "link2").symlink_to(there)
    assert _found(work, repo, since=began)  # a link made since is its own


def test_a_tracked_file_changed_before_it_began_is_not_let_go(
    repo, tmp_path, monkeypatch
):  # noqa: F811
    monkeypatch.setattr(ownwork, "BEFORE_SLACK_S", 0.0)
    (repo / "a.txt").write_text("changed\n")
    time.sleep(0.05)
    work = _work(tmp_path, _bash(f"sed -i s/a/b/ {repo}/a.txt"), cwd=repo)
    assert _found(work, repo, since=time.time())


def test_a_folder_too_large_to_look_through_keeps_it(repo, tmp_path, began, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ownwork, "MAX_LOOKED", 2)
    work = _work(tmp_path, _bash(f"touch x; ls {repo}/examples"), cwd=repo)
    assert _found(work, repo, since=began)
