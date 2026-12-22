# ruff: noqa: F811 -- the fixtures are test_ownwork's, imported by name
"""A shared file another session left dirty is not this session's when its own lines
are not among the dirt (#641)."""

from __future__ import annotations

import pytest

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


# ------------------------------------------ one file, two spellings of its name (#698)


def _two_spellings(tmp_path):
    """``Foo.py`` and ``foo.py`` naming one file, on any disk: a hard link where the
    disk tells them apart."""
    import os

    shown, typed = tmp_path / "Foo.py", tmp_path / "foo.py"
    shown.write_text("mine = 1\n")
    if not typed.exists():
        os.link(shown, typed)
    return str(shown), str(typed)


def test_a_file_written_under_another_case_is_its_own(tmp_path):
    from crowsnest.ownwork import OwnWork

    shown, typed = _two_spellings(tmp_path)
    assert OwnWork(written=frozenset({typed})).wrote(shown, root=str(tmp_path))


def test_an_opaque_write_under_another_case_leaves_its_lines_unknown(tmp_path):
    from crowsnest.ownwork import OwnWork

    shown, typed = _two_spellings(tmp_path)
    lines = ((shown, (frozenset({"mine = 1"}), frozenset())), (typed, None))
    both = OwnWork(written=frozenset({shown, typed}), lines=lines)
    assert both.owns_dirt(shown, ["theirs = 2"], [], landed="mine = 1\n")
    one = OwnWork(written=frozenset({shown}), lines=lines[:1])
    assert not one.owns_dirt(shown, ["theirs = 2"], [], landed="mine = 1\n")


def test_two_files_whose_names_differ_in_case_stay_two(tmp_path):
    from crowsnest.ownwork import OwnWork

    (tmp_path / "Foo.py").write_text("x\n")
    (tmp_path / "foo.py").write_text("y\n")
    if (tmp_path / "Foo.py").read_text() == "y\n":
        return  # this disk ignores case: they are one
    work = OwnWork(written=frozenset({str(tmp_path / "foo.py")}))
    assert not work.wrote(str(tmp_path / "Foo.py"), root=str(tmp_path))
    (tmp_path / "Foo.py").unlink()  # deleted: which one it was cannot be told
    assert work.wrote(str(tmp_path / "Foo.py"), root=str(tmp_path))


@pytest.mark.parametrize("shown, typed", [("Src", "src"), ("caf\u00e9", "cafe\u0301")])
def test_a_folder_written_in_under_another_spelling_is_its_own(tmp_path, shown, typed):
    """git reports an untracked folder whole, spelled as the disk keeps it (#743)."""
    from crowsnest.ownwork import OwnWork

    (tmp_path / shown).mkdir()
    (tmp_path / shown / "a.py").write_text("x\n")
    work = OwnWork(written=frozenset({str(tmp_path / typed / "a.py")}))
    if not (tmp_path / typed).exists():  # this disk tells them apart: two folders
        assert not work.wrote(str(tmp_path / shown), root=str(tmp_path))
        try:  # one folder of two names, as a disk that ignores the spelling has it
            (tmp_path / typed).symlink_to(tmp_path / shown, target_is_directory=True)
        except OSError:
            pytest.skip("no symbolic links here")
    assert work.wrote(str(tmp_path / shown), root=str(tmp_path))


def test_a_redirect_under_another_spelling_or_into_a_folder_is_its_own(tmp_path):
    from crowsnest.ownwork import _holds_one_of

    shown, typed = _two_spellings(tmp_path)
    assert _holds_one_of(shown, [typed]) and _holds_one_of(shown, [shown])
    assert _holds_one_of(str(tmp_path), [shown])  # git reports an untracked folder whole
    other = tmp_path / "bar.py"
    other.write_text("x\n")
    assert not _holds_one_of(shown, [str(other), str(tmp_path)])


def test_head_is_made_bare_once_for_every_session(repo, tmp_path, monkeypatch):
    from crowsnest import ownwork

    _land_mine(repo)
    (repo / "a.txt").write_text("a\nmine = 1\ntheirs = 2\n")
    made = []
    real = ownwork.BareText
    monkeypatch.setattr(ownwork, "BareText", lambda t: made.append(t) or real(t))
    memo = {}
    for n in (1, 2):
        (tmp_path / f"s{n}").mkdir()
        work = _work(
            tmp_path / f"s{n}", _edit(repo / "a.txt", "a", "a\nmine = 1"), cwd=repo
        )
        assert _found(work, repo, memo=memo) == []
    assert len(made) == 1


def test_a_piece_nowhere_in_a_large_file_is_answered_fast():
    import time

    from crowsnest.ownwork import BareText, _landed_in

    head = BareText("aaaaaaab\n" * 400_000)
    start = time.perf_counter()
    assert not _landed_in(head.text, "a" * 300 + "c", joined=head.joined)
    assert time.perf_counter() - start < 1
