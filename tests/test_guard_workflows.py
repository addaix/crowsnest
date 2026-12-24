"""What a session's workflows did is its own work (#814)."""

import pytest
from test_roster_cost import _clone, _commit, _ctx, _edit, _git, _session, _transcript

from crowsnest import guard


@pytest.fixture(autouse=True)
def git_env(monkeypatch, tmp_path):
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "t")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "none"))


def _workflow_agent(transcript, cwd, *records):
    folder = transcript.with_suffix("") / "subagents" / "workflows" / "wf_1"
    return _transcript(folder, "agent-1", cwd, *records)


@pytest.mark.parametrize("derived", [None, {}], ids=["afresh", "kept answers"])
def test_a_session_whose_workflow_left_an_unmerged_branch_is_kept(tmp_path, derived):
    work = _clone(tmp_path, "work")
    tree = tmp_path / "tree"
    _git("worktree", "add", "-q", "-b", "feat", str(tree), cwd=work)
    session = _session(1, _transcript(tmp_path / "t", "s", work), work)
    ctx = _ctx(tmp_path, derived=derived)
    assert guard.check_nothing_unlanded(session, ctx) is None

    _commit(tree, "new.py")
    _workflow_agent(tmp_path / "t" / "s.jsonl", tree, _edit(tree / "new.py"))
    ctx = _ctx(tmp_path, derived=derived)
    assert "feat" in guard.check_nothing_unlanded(session, ctx)


def test_an_edit_a_workflow_left_uncommitted_keeps_the_session(tmp_path):
    work = _clone(tmp_path, "work")
    transcript = _transcript(tmp_path / "t", "s", work)
    (work / "wip.py").write_text("x")
    session = _session(1, transcript, work)
    assert guard.check_nothing_unlanded(session, _ctx(tmp_path)) is None
    _workflow_agent(transcript, work, _edit(work / "wip.py"))
    assert "wip.py" in guard.check_nothing_unlanded(session, _ctx(tmp_path))
