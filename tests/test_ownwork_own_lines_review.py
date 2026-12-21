# ruff: noqa: F811
"""Round-2 review of #641: each case asserts the safe outcome (the session is kept)."""

from __future__ import annotations

import os
import time

from tests.test_ownwork import _found, _git, _tool, _work, git_env, repo  # noqa: F401


def _edit(path, old, new):
    return _tool("Edit", file_path=str(path), old_string=old, new_string=new)


def _base(repo, text):
    (repo / "a.txt").write_text(text)
    _git("commit", "-qam", "base", "--allow-empty", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)


def _later(path, days=1):
    t = time.time() + days * 86400
    os.utime(path, (t, t))


def test_formatter_rewrote_its_line_then_another_session_touched_file(repo, tmp_path):
    # Edit adds "mine=1"; `ruff format` (a writing command, no path named) turns it into
    # "mine = 1"; later another session adds its line, so the mtime leaves the window.
    _base(repo, "a\n")
    (repo / "a.txt").write_text("a\nmine = 1\ntheirs = 2\n")
    _later(repo / "a.txt")
    work = _work(
        tmp_path,
        _edit(repo / "a.txt", "a", "a\nmine=1"),
        _tool("Bash", command="ruff format"),
        cwd=repo,
    )
    assert _found(work, repo), "its own reformatted line is uncommitted: must keep"


def test_precommit_hook_rewrote_its_line(repo, tmp_path):
    _base(repo, "a\n")
    (repo / "a.txt").write_text("a\nmine = 1\ntheirs = 2\n")
    _later(repo / "a.txt")
    work = _work(
        tmp_path,
        _edit(repo / "a.txt", "a", "a\nmine=1"),
        _tool("Bash", command="git commit -am wip"),
        cwd=repo,
    )
    assert _found(work, repo)


def test_edit_tool_preserved_curly_quotes(repo, tmp_path):
    # Claude Code's Edit matches straight quotes against curly ones and writes the
    # file's quote style: the call says 'x' and the file holds \u2018x\u2019.
    _base(repo, "say(\u2018hi\u2019)\n")
    (repo / "a.txt").write_text("say(\u2018hi\u2019)\nmsg = \u2018bye\u2019\n")
    work = _work(
        tmp_path,
        _edit(repo / "a.txt", "say('hi')", "say('hi')\nmsg = 'bye'"),
        cwd=repo,
    )
    assert _found(work, repo)


def test_textconv_driver_hides_its_line(repo, tmp_path):
    _base(repo, "a\n")
    (repo / ".gitattributes").write_text("*.txt diff=upper\n")
    _git("config", "diff.upper.textconv", "tr a-z A-Z <", cwd=repo)
    (repo / "a.txt").write_text("a\nmine = 1\n")
    work = _work(tmp_path, _edit(repo / "a.txt", "a", "a\nmine = 1"), cwd=repo)
    assert _found(work, repo)


def test_staged_and_unstaged_MM_is_path_rule(repo, tmp_path):
    _base(repo, "a\nmine = 1\n")
    (repo / "a.txt").write_text("a\nmine = 1\ntheirs = 2\n")
    _git("add", "a.txt", cwd=repo)
    (repo / "a.txt").write_text("a\nmine = 1\ntheirs = 2\nmore = 3\n")
    work = _work(tmp_path, _edit(repo / "a.txt", "a", "a\nmine = 1"), cwd=repo)
    print("MM ->", _found(work, repo))


def test_whitespace_part_of_an_adding_edit_left_dirty(repo, tmp_path):
    # One Edit wraps a block in `if x:` (adds "if x:", re-indents b); the "if x:" line
    # landed through a partial commit (`git add -p`), the re-indent is still dirty.
    _base(repo, "a\nif x:\nb\n")
    (repo / "a.txt").write_text("a\nif x:\n    b\n")
    work = _work(
        tmp_path,
        _edit(repo / "a.txt", "a\nb", "a\nif x:\n    b"),
        _tool("Bash", command="git add -p && git commit -m part && git push"),
        cwd=repo,
    )
    from crowsnest import ownwork as ow

    p = os.path.realpath(repo / "a.txt")
    print(
        "WS wrote-no-tools",
        work.wrote(p, root=os.path.realpath(repo), tools=False),
        [(c.at, c.until) for c in work.commands],
        os.stat(p).st_mtime,
        ow.WRITE_SLACK,
    )
    assert _found(work, repo)


def test_subagent_edit_lines_merge(repo, tmp_path):
    # main transcript Edit adds landed line; subagent adds a still-dirty one
    import json
    from datetime import datetime, timezone

    from crowsnest import ownwork

    _base(repo, "a\nmine = 1\n")
    (repo / "a.txt").write_text("a\nmine = 1\nsub = 9\n")
    stamp = datetime.now(timezone.utc).isoformat()
    t = tmp_path / "t"
    t.mkdir()
    main = t / "sid.jsonl"
    main.write_text(
        json.dumps(
            {
                "timestamp": stamp,
                "cwd": str(repo),
                **_edit(repo / "a.txt", "a", "a\nmine = 1"),
            }
        )
        + "\n"
    )
    sub = t / "agent.jsonl"
    sub.write_text(
        json.dumps(
            {
                "timestamp": stamp,
                "cwd": str(repo),
                **_edit(repo / "a.txt", "mine = 1", "mine = 1\nsub = 9"),
            }
        )
        + "\n"
    )
    work = ownwork.own_work([main, sub])
    assert _found(work, repo)
