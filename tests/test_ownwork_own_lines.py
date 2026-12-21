# ruff: noqa: F811 -- the fixtures are test_ownwork's, imported by name
"""A shared file another session left dirty is not this session's when its own lines
are not among the dirt (#641)."""

from __future__ import annotations

from tests.test_ownwork import _found, _git, _tool, _work, git_env, repo  # noqa: F401


def _edit(path, old, new):
    return _tool("Edit", file_path=str(path), old_string=old, new_string=new)


def _land_mine(repo):
    """The session's line, committed and pushed to main (landed)."""
    (repo / "a.txt").write_text("a\nmine = 1\n")
    _git("commit", "-qam", "mine", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)


def test_its_landed_line_beside_another_sessions_dirt_keeps_nothing(repo, tmp_path):
    _land_mine(repo)
    (repo / "a.txt").write_text("a\nmine = 1\ntheirs = 2\n")  # another session's line
    work = _work(tmp_path, _edit(repo / "a.txt", "a", "a\nmine = 1"), cwd=repo)
    assert _found(work, repo) == []


def test_its_own_line_still_uncommitted_keeps_it(repo, tmp_path):
    (repo / "a.txt").write_text("a\nmine = 1\ntheirs = 2\n")
    work = _work(tmp_path, _edit(repo / "a.txt", "a", "a\nmine = 1"), cwd=repo)
    assert "a.txt" in _found(work, repo)[0]


def test_a_line_it_removed_still_uncommitted_keeps_it(repo, tmp_path):
    (repo / "a.txt").write_text("b = 1\n")
    work = _work(tmp_path, _edit(repo / "a.txt", "a", "b = 1"), cwd=repo)
    assert "a.txt" in _found(work, repo)[0]


def test_a_file_a_shell_command_also_wrote_is_judged_by_its_path(repo, tmp_path):
    _land_mine(repo)
    (repo / "a.txt").write_text("a\nmine = 1\ntheirs = 2\n")
    work = _work(
        tmp_path,
        _edit(repo / "a.txt", "a", "a\nmine = 1"),
        _tool("Bash", command=f"sed -i 's/x/y/' {repo / 'a.txt'}"),
        cwd=repo,
    )
    assert "a.txt" in _found(work, repo)[0]


def test_an_edit_whose_lines_are_not_known_keeps_it(repo, tmp_path):
    _land_mine(repo)
    (repo / "a.txt").write_text("a\nmine = 1\ntheirs = 2\n")
    work = _work(
        tmp_path,
        _edit(repo / "a.txt", "a", "a\nmine = 1"),
        _tool("MultiEdit", file_path=str(repo / "a.txt"), edits="garbled"),
        cwd=repo,
    )
    assert "a.txt" in _found(work, repo)[0]


def test_a_deletion_proves_nothing_and_keeps_it(repo, tmp_path):
    _land_mine(repo)
    (repo / "a.txt").write_text("a\nmine = 1\ntheirs = 2\n")
    work = _work(tmp_path, _edit(repo / "a.txt", "a\nmine = 1", "a"), cwd=repo)
    assert "a.txt" in _found(work, repo)[0]


def test_a_new_file_it_wrote_keeps_it(repo, tmp_path):
    write = _tool("Write", file_path=str(repo / "new.txt"), content="hello\n")
    (repo / "new.txt").write_text("hello\n")
    work = _work(tmp_path, write, cwd=repo)
    assert "new.txt" in _found(work, repo)[0]


def test_its_line_among_the_dirt_keeps_it_though_it_landed(repo, tmp_path):
    _land_mine(repo)
    (repo / "a.txt").write_text("a\nmine = 1\nmine = 1\n")  # the same line, added again
    work = _work(tmp_path, _edit(repo / "a.txt", "a", "a\nmine = 1"), cwd=repo)
    assert "a.txt" in _found(work, repo)[0]


def test_a_binary_change_keeps_it(repo, tmp_path):
    (repo / "b.bin").write_bytes(b"\x00\x01")
    _git("add", "b.bin", cwd=repo)
    _git("commit", "-qm", "bin", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    (repo / "b.bin").write_bytes(b"\x00\x02")
    work = _work(
        tmp_path, _tool("Write", file_path=str(repo / "b.bin"), content="x"), cwd=repo
    )
    assert "b.bin" in _found(work, repo)[0]
