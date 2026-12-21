# ruff: noqa: F811
"""Round-3 review of #641: each case asserts the safe outcome (the session is kept)."""

from __future__ import annotations

from tests.test_ownwork import _found, _git, _tool, _work, git_env, repo  # noqa: F401


def _edit(path, old, new, name="a.txt"):
    return _tool("Edit", file_path=str(path), old_string=old, new_string=new)


def _base(repo, text, name="a.txt"):
    (repo / name).write_text(text)
    _git("add", name, cwd=repo)
    _git("commit", "-qm", "base", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)


def test_hook_formatter_wrapped_a_copied_call(repo, tmp_path):
    # HEAD has a call black left in hanging form; the session inserts the same call
    # on one line into another function, and a PostToolUse format hook (no tool call
    # in the transcript) wraps it the same way. Its line is uncommitted.
    call = (
        "    result = compute(\n        alpha, beta, gamma, delta, epsilon, zeta\n    )\n"
    )
    _base(repo, "def f():\n" + call + "\n\ndef g():\n    return 2\n")
    (repo / "a.txt").write_text(
        "def f():\n" + call + "\n\ndef g():\n" + call + "    return 2\n"
    )
    work = _work(
        tmp_path,
        _edit(
            repo / "a.txt",
            "def g():\n",
            "def g():\n    result = compute(alpha, beta, gamma, delta, epsilon, zeta)\n",
        ),
        cwd=repo,
    )
    assert _found(work, repo), "its (wrapped) call is uncommitted: must keep"


def test_substring_accident_plus_unrecorded_rewrite(repo, tmp_path):
    # "retries=3" is in HEAD only inside "max_retries=3"; a hook appends a type hint.
    _base(repo, "max_retries = 3\n")
    (repo / "a.txt").write_text("max_retries = 3\nretries: int = 3\n")
    work = _work(
        tmp_path,
        _edit(repo / "a.txt", "max_retries = 3", "max_retries = 3\nretries = 3"),
        cwd=repo,
    )
    assert _found(work, repo)


def test_count_neutral_move_by_another(repo, tmp_path):
    # Another session deleted "x" at the top (its own Edit; it is kept), this one adds
    # "x" at the end. Myers may align the x's and show "a" moved instead.
    _base(repo, "x\na\n")
    (repo / "a.txt").write_text("a\nx\n")
    work = _work(tmp_path, _edit(repo / "a.txt", "a", "a\nx"), cwd=repo)
    print(_git("diff", "HEAD", "-U0", cwd=repo))
    assert _found(work, repo)


def test_lone_cr_splits_diff_line(repo, tmp_path):
    _base(repo, "a\nfoo\n")
    (repo / "a.txt").write_bytes(b"a\nnew\rfoo\n")
    work = _work(tmp_path, _edit(repo / "a.txt", "a", "a\nnew\rfoo"), cwd=repo)
    assert _found(work, repo)
