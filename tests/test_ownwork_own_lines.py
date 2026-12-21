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


def test_a_part_of_a_line_it_changed_keeps_it(repo, tmp_path):
    (repo / "a.txt").write_text("run(cmd, timeout=30)\n")
    _git("commit", "-qam", "base", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    (repo / "a.txt").write_text("run(cmd, timeout=60)\n")
    work = _work(tmp_path, _edit(repo / "a.txt", "timeout=30", "timeout=60"), cwd=repo)
    assert "a.txt" in _found(work, repo)[0]


def test_a_write_over_a_tracked_file_is_judged_by_its_path(repo, tmp_path):
    (repo / "a.txt").write_text("a\nb\nc\n")
    _git("commit", "-qam", "base", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    (repo / "a.txt").write_text("a\nc\n")  # the Write only dropped a line
    work = _work(
        tmp_path,
        _tool("Write", file_path=str(repo / "a.txt"), content="a\nc\n"),
        cwd=repo,
    )
    assert "a.txt" in _found(work, repo)[0]


def test_a_notebook_edit_is_judged_by_its_path(repo, tmp_path):
    nb = repo / "n.ipynb"
    nb.write_text('{"cells": [{"source": ["x = 1\\n"]}]}\n')
    _git("add", "n.ipynb", cwd=repo)
    _git("commit", "-qm", "nb", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    nb.write_text('{"cells": [{"source": ["x = 2\\n"]}]}\n')
    edit = _tool("NotebookEdit", notebook_path=str(nb), new_source="x = 2")
    work = _work(tmp_path, edit, cwd=repo)
    assert "n.ipynb" in _found(work, repo)[0]


def test_a_removed_sql_comment_line_is_read_as_a_change(repo, tmp_path):
    (repo / "q.sql").write_text("select 1;\n-- old note\n")
    _git("add", "q.sql", cwd=repo)
    _git("commit", "-qm", "sql", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    (repo / "q.sql").write_text("select 1;\n-- new note\n")
    edit = _edit(repo / "q.sql", "-- old note", "-- new note")
    work = _work(tmp_path, edit, cwd=repo)
    assert "q.sql" in _found(work, repo)[0]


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
