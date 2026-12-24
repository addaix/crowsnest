"""What a finished-looking session may still have to do, and that nothing decides by it."""

import json
import os
import subprocess
import time
from types import SimpleNamespace

import pytest

from crowsnest import closeout, refstate
from crowsnest.config import CloseoutSettings, closeout_settings

URL = "https://github.com/o/app/issues/"


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _out(*args, cwd):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo, name, text):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text)
    _git("add", "-A", cwd=repo)
    _git("-c", "user.name=a", "-c", "user.email=a@b.c", "commit", "-qm", text, cwd=repo)
    _git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=repo)
    return _out("rev-parse", "HEAD", cwd=repo)


@pytest.fixture
def app(tmp_path):
    """An app's checkout named ``app``, whose first commit is deployed; and its records."""
    repo = tmp_path / "app"
    repo.mkdir()
    _git("init", "-q", "-b", "main", cwd=repo)
    _git("remote", "add", "origin", "https://github.com/o/app.git", cwd=repo)
    sha = _commit(repo, "web/a.ts", "one")

    def deployed(sha, at, name="app/app"):
        source = {"local_path": str(repo), "git_sha": sha}
        doc = {"deployed_at": at, "sources": {name: source}}
        (tmp_path / f"{at}.lock").write_text(json.dumps(doc))

    deployed(sha, "2026-01-02")
    return SimpleNamespace(
        repo=repo, sha=sha, deployed=deployed, records=str(tmp_path / "*.lock")
    )


def _session(tmp_path, *blocks, name="s1"):
    now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    lines = [
        {
            "type": "assistant",
            "sessionId": name,
            "cwd": str(tmp_path),
            "timestamp": now,
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": f"t{i}", "name": tool, "input": given}
                ],
            },
        }
        for i, (tool, given) in enumerate(blocks)
    ]
    path = tmp_path / f"{name}.jsonl"
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return SimpleNamespace(
        session_id=name,
        transcript=path,
        home="local",
        started_at=time.time(),
        status_since=time.time(),
        cwd=str(tmp_path),
    )


def _store(**items):
    now = refstate._stamp(refstate.datetime.now(refstate.timezone.utc))
    return {"o/app": {"fetched_at": now, "items": {k[1:]: v for k, v in items.items()}}}


def _look(session, *, refs=None, claims=(), records=(), derived=None, **settings):
    asked = CloseoutSettings(deploy_records=tuple(records), **settings)
    look = closeout.looker(asked, refs=refs or {}, claims=claims, derived=derived)
    return look(session)


def _nexts(found):
    return [s["next"] for s in found["steps"]]


# --- issues --------------------------------------------------------------------------------


def test_a_claimed_issue_still_open_is_a_step_and_a_closed_or_labelled_one_is_not(tmp_path):
    claims = [{"session_id": "s1", "target": f"{URL}{n}"} for n in (1, 2, 3, 4)]
    claims.append({"session_id": "another", "target": f"{URL}5"})
    refs = _store(
        n1={"state": "open"},
        n2={"state": "closed"},
        n3={"state": "open", "labels": ["Manual-Task"]},
        n5={"state": "open"},
    )
    found = _look(_session(tmp_path), refs=refs, claims=claims)
    assert _nexts(found) == [f"close or label {URL}1"]
    assert found["unknown"] == [f"{URL}4"]  # never read as done


def test_an_issue_its_pull_request_said_it_closes_counts_and_one_it_searched_for_does_not(
    tmp_path,
):
    session = _session(
        tmp_path,
        ("Bash", {"command": 'gh pr create -R o/app --title x --body "Closes #1"'}),
        ("Bash", {"command": 'rg "Closes #2" .'}),
    )
    refs = _store(n1={"state": "open"}, n2={"state": "open"})
    assert _nexts(_look(session, refs=refs)) == [f"close or label {URL}1"]


def test_a_bare_number_is_read_in_the_repository_the_commit_was_made_in(app, tmp_path):
    session = _session(
        tmp_path, ("Bash", {"command": f"cd {app.repo} && git commit -m 'Fixes #1'"})
    )
    session.cwd = str(app.repo)
    text = session.transcript.read_text().replace(
        json.dumps(str(tmp_path)), json.dumps(str(app.repo))
    )
    session.transcript.write_text(text)
    found = _look(session, refs=_store(n1={"state": "open"}))
    assert _nexts(found) == [f"close or label {URL}1"]


# --- deploys -------------------------------------------------------------------------------


def test_a_landed_change_of_its_own_that_no_deploy_holds_is_a_step(app, tmp_path):
    made = _commit(app.repo, "web/a.ts", "two")
    worktree = tmp_path / "worktrees" / "app" / "fix" / "web" / "a.ts"  # gone since
    session = _session(tmp_path, ("Write", {"file_path": str(worktree), "content": "x"}))
    found = _look(session, records=[app.records])
    assert _nexts(found) == ["deploy app, or file a needs-deploy issue for it"]
    assert found["steps"][0]["commits"] == [made]


@pytest.mark.parametrize("wrote", ["app/web/b.ts", "other/web/a.ts", "app/a.ts"])
def test_another_sessions_change_is_not_its_step(app, tmp_path, wrote):
    _commit(app.repo, "web/a.ts", "two")
    file = str(tmp_path / "worktrees" / wrote)
    session = _session(tmp_path, ("Write", {"file_path": file, "content": "x"}))
    assert _look(session, records=[app.records]) == {"steps": [], "unknown": []}


def test_the_newest_record_says_what_is_deployed(app, tmp_path):
    made = _commit(app.repo, "web/a.ts", "two")
    file = str(app.repo / "web" / "a.ts")
    session = _session(tmp_path, ("Write", {"file_path": file, "content": "x"}))
    app.deployed(app.sha, "2026-01-01")
    assert _look(session, records=[app.records])["steps"]
    app.deployed(made, "2026-01-03", name="platform")  # the platform's line is no app's
    assert _look(session, records=[app.records])["steps"]
    app.deployed(made, "2026-01-03")
    assert _look(session, records=[app.records])["steps"] == []


def test_a_commit_from_before_the_session_is_not_its_step(app, tmp_path):
    env = {**os.environ, "GIT_COMMITTER_DATE": "2026-01-02T00:00:00Z"}
    (app.repo / "web" / "a.ts").write_text("old")
    subprocess.run(
        ["git", "-c", "user.name=a", "-c", "user.email=a@b.c", "commit", "-qam", "old"],
        cwd=app.repo,
        check=True,
        env=env,
    )
    _git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=app.repo)
    file = str(app.repo / "web" / "a.ts")
    session = _session(tmp_path, ("Write", {"file_path": file, "content": "x"}))
    assert _look(session, records=[app.records])["steps"] == []


def test_an_open_needs_deploy_issue_hands_the_deploy_over(app, tmp_path):
    _commit(app.repo, "web/a.ts", "two")
    file = str(app.repo / "web" / "a.ts")
    session = _session(tmp_path, ("Write", {"file_path": file, "content": "x"}))

    def steps(refs, **settings):
        return _look(session, records=[app.records], refs=refs, **settings)["steps"]

    assert steps(_store(n1={"state": "open", "labels": ["needs-deploy"]})) == []
    assert steps(_store(n1={"state": "open", "title": "Needs-deploy: the page"})) == []
    assert steps(_store(n1={"state": "closed", "title": "needs-deploy: the page"}))
    assert steps(_store(n1={"state": "open", "title": "the page"}))
    named = {"me/chores": _store(n1={"state": "open", "title": "[o/app] needs-deploy"})["o/app"]}
    other = {"me/chores": _store(n1={"state": "open", "title": "[o/b] needs-deploy"})["o/app"]}
    assert steps(named)  # not a repository it was told to look in
    assert steps(named, trackers=("me/chores",)) == []
    assert steps(other, trackers=("me/chores",))


def test_an_app_that_cannot_be_read_is_unknown_never_deployed(app, tmp_path):
    app.deployed("f" * 40, "2026-01-05")  # a commit this checkout does not have
    file = str(app.repo / "web" / "a.ts")
    session = _session(tmp_path, ("Write", {"file_path": file, "content": "x"}))
    assert _look(session, records=[app.records]) == {"steps": [], "unknown": ["app"]}


def test_a_file_that_is_no_record_is_passed_over(app, tmp_path):
    (tmp_path / "x.lock").write_text("not json")
    (tmp_path / "y.lock").write_text('{"deployed_at": "2027", "sources": {"app/z": 3}}')
    assert [a["sha"] for a in closeout.deploys([app.records]).values()] == [app.sha]


# --- one read per transcript, and nothing decided ------------------------------------------


def test_an_unchanged_transcript_is_read_once(tmp_path, monkeypatch):
    from crowsnest import ownwork

    reads = []
    real = ownwork.own_work
    monkeypatch.setattr(ownwork, "own_work", lambda f: reads.append(1) or real(f))
    session = _session(
        tmp_path, ("Bash", {"command": 'gh pr create -R o/app --body "Closes #1"'})
    )
    kept, refs = {}, _store(n1={"state": "open"})
    first = _look(session, refs=refs, derived=kept)
    assert _look(session, refs=refs, derived=kept) == first and len(reads) == 1
    with session.transcript.open("a") as f:
        f.write("{}\n")
    _look(session, refs=refs, derived=kept)
    assert len(reads) == 2


def test_the_table_turns_it_off_and_refuses_a_key_it_does_not_know(tmp_path):
    file = tmp_path / "c.toml"
    file.write_text("[closeout]\nenabled = false\ntrackers = ['o/r']\n")
    assert closeout_settings(path=file) == CloseoutSettings(enabled=False, trackers=("o/r",))
    file.write_text("[closeout]\nrecords = ['x']\n")
    with pytest.raises(ValueError, match="records"):
        closeout_settings(path=file)


def test_an_open_issues_labels_are_kept_and_a_pull_request_is_not_asked_for_them(monkeypatch):
    asked = []

    def run(argv, **_):
        asked.append(argv)
        got = [
            {"number": 1, "state": "OPEN", "title": "a", "labels": [{"name": "later"}]},
            {"number": 2, "state": "CLOSED", "title": "b", "labels": [{"name": "x"}]},
            {"number": 3, "state": "OPEN", "title": "c", "labels": []},
        ]
        found = got if argv[1] == "issue" else []
        return SimpleNamespace(returncode=0, stdout=json.dumps(found), stderr="")

    monkeypatch.setattr(refstate.subprocess, "run", run)
    monkeypatch.setattr(refstate.shutil, "which", lambda name: name)
    items = refstate.gh_fetch("o", "app")
    assert [items[n].get("labels") for n in "123"] == [["later"], None, None]
    assert ["labels" in argv[-1] for argv in asked] == [True, False]
    store = _store(**{f"n{k}": v for k, v in items.items()})
    assert refstate.state_of(f"{URL}1", store=store)["labels"] == ["later"]
    assert "labels" not in refstate.state_of(f"{URL}3", store=store)
