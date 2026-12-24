"""What a finished-looking session may still have to do, and that nothing decides by it."""

import json
import os
import subprocess
import time
from types import SimpleNamespace

import pytest

from crowsnest import closeout, refstate
from crowsnest.config import CloseoutSettings, closeout_settings
from crowsnest.ownwork import Command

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
        (tmp_path / f"{at[:10]}.lock").write_text(json.dumps(doc))

    deployed(sha, "2026-01-02")
    return SimpleNamespace(
        repo=repo, sha=sha, deployed=deployed, records=str(tmp_path / "*.lock")
    )


def _session(tmp_path, *blocks, name="s1"):
    began = time.time() - 60  # what its fixture commits comes after it began
    now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(began))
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
        started_at=began,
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


def test_a_claimed_issue_still_open_is_a_step_and_a_closed_or_labelled_one_is_not(
    tmp_path,
):
    claims = [{"session_id": "s1", "target": f"{URL}{n}"} for n in (1, 2, 3, 4)]
    claims.append({"session_id": "another", "target": f"{URL}5"})
    claims.append({"session_id": "s1", "target": "https://github.com/o/app/pull/6"})
    refs = _store(
        n1={"state": "open"},
        n2={"state": "closed"},
        n3={"state": "open", "labels": ["Manual-Task"]},
        n5={"state": "open"},
        n6={"state": "open"},
        n7={"state": "open", "labels": ["later"]},
    )
    claims.append({"session_id": "s1", "target": f"{URL}7"})
    labels = ("manual-task", "Later")
    found = _look(_session(tmp_path), refs=refs, claims=claims, handoff_labels=labels)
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
        tmp_path,
        ("Bash", {"command": f"cd {app.repo.as_posix()} && git commit -m 'Fixes #1'"}),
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
    named = {
        "me/chores": _store(n1={"state": "open", "title": "[o/app] needs-deploy"})[
            "o/app"
        ]
    }
    other = {
        "me/chores": _store(n1={"state": "open", "title": "[o/b] needs-deploy"})["o/app"]
    }
    assert steps(named)  # not a repository it was told to look in
    assert steps(named, trackers=("me/chores",)) == []
    assert steps(other, trackers=("me/chores",))


def test_an_app_that_cannot_be_read_is_unknown_never_deployed(app, tmp_path):
    app.deployed("f" * 40, "2026-01-05")  # a commit this checkout does not have
    file = str(app.repo / "web" / "a.ts")
    session = _session(tmp_path, ("Write", {"file_path": file, "content": "x"}))
    assert _look(session, records=[app.records]) == {
        "steps": [],
        "unknown": ["whether app is deployed: its checkout cannot be read"],
    }


def test_a_record_that_cannot_be_read_is_said_and_so_is_a_pattern_that_matches_none(
    app, tmp_path
):
    (tmp_path / "x.lock").write_text("not json")
    (tmp_path / "y.lock").write_text(
        '{"deployed_at": "2027-01-01", "sources": {"app/z": 3}}'
    )
    none = str(tmp_path / "none" / "*.lock")
    apps, unread = closeout.deploys([app.records, none])
    assert [a["sha"] for a in apps] == [app.sha]
    assert unread == [str(tmp_path / "x.lock"), none]
    given = {"file_path": str(tmp_path / "f"), "content": "x"}
    said = _look(_session(tmp_path, ("Write", given)), records=[none])["unknown"]
    assert said == [f"what is deployed, by {none}"]
    assert _look(_session(tmp_path), records=[none])["unknown"] == []  # it wrote nothing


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
    for doc in kept.values():
        doc["v"] -= 1  # kept by an older reader
    _look(session, refs=refs, derived=kept)
    assert len(reads) == 3


def test_the_table_turns_it_off_and_refuses_a_key_it_does_not_know(tmp_path):
    file = tmp_path / "c.toml"
    file.write_text("[closeout]\nenabled = false\ntrackers = ['o/r']\n")
    assert closeout_settings(path=file) == CloseoutSettings(
        enabled=False, trackers=("o/r",)
    )
    file.write_text("[closeout]\nrecords = ['x']\n")
    with pytest.raises(ValueError, match="records"):
        closeout_settings(path=file)


def test_an_open_issues_labels_are_kept_and_a_pull_request_is_not_asked_for_them(
    monkeypatch,
):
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


# --- which repository, and which command ----------------------------------------------------


def _cited(text, *, cwd="/w", at=0.0, repos=None):
    cites = list(closeout._cites(Command(text, cwd, at=at, ended=at)))
    repos = {"/w": "o/here", "/a/b": "o/there"} if repos is None else repos
    urls, unknown = closeout.cited_issues(cites, repo_of=lambda f: repos.get(f, ""))
    return [u.removeprefix("https://github.com/") for u in urls], unknown


@pytest.mark.parametrize(
    ("text", "cited"),
    [
        ('cd /a/b && git commit -m "Fixes #1"', ["o/there/issues/1"]),
        ('cd ~/repos/foo/bar; cd /a/b; git commit -m "Fixes #1"', ["o/there/issues/1"]),
        ('git -C /a/b -c x=y commit -m "Fixes #1"', ["o/there/issues/1"]),
        ('cp -R src/a dst/b && git commit -m "Fixes #3"', ["o/here/issues/3"]),
        ('X=1 git commit -m "a; b\n\nCloses #3" && ls', ["o/here/issues/3"]),
        ("git commit -F - <<'E'\nit's in\n\nFixes #4\nE\nls", ["o/here/issues/4"]),
        ('git \\\n commit -m "Fixes #5"', ["o/here/issues/5"]),
        ("# it's one\ngit status; git commit -m 'Fixes #5'", ["o/here/issues/5"]),
        ("if ls; then cd /a/b; fi; git commit -m 'Fixes #5'", ["o/there/issues/5"]),
        ('git commit -m "Fixes o/z#9"', ["o/z/issues/9"]),
        ('D=/a; E=${D}/b; cd $E && git commit -m "Fixes #5"', ["o/there/issues/5"]),
        ('export R=o/r\ngh pr create -R "$R" -b "Fixes #5"', ["o/r/issues/5"]),
        ('git commit -m "Fixes https://github.com/o/z/issues/9"', ["o/z/issues/9"]),
        (
            'gh pr create -R o/a -b "Closes #1" && gh pr create --repo=o/b -b "Closes #2"',
            ["o/a/issues/1", "o/b/issues/2"],
        ),
        ('U=$(gh pr create -b "Closes #1" -R o/a)', ["o/a/issues/1"]),
        ('gh pr create -R github.com/o/r -b "Closes #1"; ls', ["o/r/issues/1"]),
        ('gh pr create --repo https://github.com/o/r -b "Closes #1"', ["o/r/issues/1"]),
        ('gh pr edit https://github.com/o/r/pull/8 -b "Closes #1"', ["o/r/issues/1"]),
        ("gh api repos/o/r/pulls/8 -X PATCH -f body='Closes #1'", ["o/r/issues/1"]),
        (
            'gh pr create -R o/r -b "$(cat <<\'EOF\'\na "b; c\nCloses #3\nEOF\n)"',
            ["o/r/issues/3"],
        ),
        ('gh pr comment 5 --body "does not fix #3 yet"', []),
        ("gh pr view 5 | rg 'closes #3'", []),
        ("gh api repos/o/r/issues/5/comments -f body='fixes #3'", []),
        ("gh api repos/o/r/pulls/8 --jq '.body' | rg 'fixes #3'", []),
        ("gh api repos/o/r/pulls/8 --jq 'test(\"fixes #3\")'", []),
        ("U=\"$(gh pr create -R o/r --body 'Closes #3')\"", ["o/r/issues/3"]),
        ("X=$(cat <<'E'\nCloses #3\nE\n)\ngh pr new -R o/r -b \"$X\"", ["o/r/issues/3"]),
        ('X="$(cat <<\'E\'\nCloses #3\nE\n)"\ngh pr create -b "$X"', ["o/here/issues/3"]),
        ("wc <<< 'foo'\ngit commit -m 'Closes #3'", ["o/here/issues/3"]),
        ("echo $((1 << 4))\ngit commit -m 'Closes #3'", ["o/here/issues/3"]),
        ("(cd /a/b && ls); git commit -m 'Closes #3'", ["o/here/issues/3"]),
        ("(cd /a/b && git commit -m 'Closes #3')", ["o/there/issues/3"]),
        ("pushd /a/b; git commit -m 'Closes #3'", ["o/there/issues/3"]),
        ("git merge --no-ff x -m 'Closes #3'", ["o/here/issues/3"]),
        ("git --git-dir /g commit -m 'Closes #3'", ["o/here/issues/3"]),
        ("gh pr create -Ro/r -b 'Closes #3'", ["o/r/issues/3"]),
        ("gh pr create -R=o/r -b 'Closes #3'", ["o/r/issues/3"]),
        ("gh -R o/r pr create -b 'Closes #3'", ["o/r/issues/3"]),
        ("gh api repos/{owner}/{repo}/pulls -f body='Closes #3'", ["o/here/issues/3"]),
        ("gh api repos/o/r/pulls -X GET -f head='closes #3'", []),
        ("# git commit -m 'Closes #3'", []),
        ("echo 'git commit fixes #3'", []),
        ("echo git commit fixes #3", []),
        ("git log --grep 'fixes #3'; git commit -m x", []),
        ("cat > notes.md <<'E'\ngit commit -m 'Fixes #3'\nE", []),
    ],
)
def test_an_issue_is_cited_by_the_command_that_writes_a_commit_or_a_pull_request(
    text, cited
):
    assert _cited(text) == (cited, [])


@pytest.mark.parametrize(
    "text",
    [
        'cd /gone && git commit -m "Fixes #1"',
        'cd "$X" && git commit -m "Fixes #1"',
        "cd - && git commit -m 'Fixes #1'",
        'git -C /gone commit -m "Fixes #1"',
        'gh pr create -R "$REPO" -b "Fixes #1"',
        'gh pr create -R corp.example/o/r -b "Fixes #1"',
    ],
)
def test_an_issue_whose_repository_cannot_be_told_is_unknown_never_left_out(text):
    urls, unknown = _cited(text)
    assert urls == [] and len(unknown) == 1 and unknown[0].startswith("#1, in ")


def test_a_text_file_counts_while_it_is_the_one_that_was_sent(tmp_path):
    body = tmp_path / "body.md"
    body.write_text("Closes #3")
    then, at = time.time(), body.as_posix()
    for given in (
        "--body-file body.md",
        '-b "$(cat body.md)"',
        f"-F {at}",
        f"-F{at}",
    ):
        text = f"gh pr create -R o/r {given}"
        assert _cited(text, cwd=str(tmp_path), at=then) == (["o/r/issues/3"], [])
    text = f"gh pr create -R o/r -F {at}"
    itself = Command(f"make {at}; {text}", at=then - 60, ended=then)  # it wrote the file
    assert list(closeout._cites(itself)) == [("o/r", "3", "")]
    assert _cited(f"git commit -aF {at}", at=then) == (["o/here/issues/3"], [])
    changed_since = _cited(text, at=then - 3600)
    body.unlink()
    assert (
        changed_since == _cited(text, at=then) == ([], [f"what the text in {at} closes"])
    )


def test_a_worktree_that_is_gone_is_said_and_asked_again_when_it_is_back(tmp_path):
    """What a folder is a checkout of is never kept with what the transcript says."""
    there = tmp_path / "wt"
    session = _session(
        tmp_path,
        ("Bash", {"command": f"cd {there.as_posix()} && git commit -m 'Fixes #1'"}),
    )
    refs, kept = _store(n1={"state": "open"}), {}
    found = _look(session, refs=refs, derived=kept)
    assert found["steps"] == [] and "#1" in found["unknown"][0]
    there.mkdir()
    _git("init", "-q", cwd=there)
    _git("remote", "add", "origin", "https://github.com/o/app.git", cwd=there)
    assert _nexts(_look(session, refs=refs, derived=kept)) == [f"close or label {URL}1"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no pipes here")
def test_a_text_file_that_is_a_pipe_is_not_waited_on(tmp_path):
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    cited = _cited(f"git commit -F {pipe}", at=time.time())
    assert cited == ([], [f"what the text in {pipe} closes"])


def test_what_its_subagents_said_is_its_own(tmp_path):
    session = _session(tmp_path)
    helper = _session(
        tmp_path, ("Bash", {"command": 'gh pr create -R o/app -b "Closes #1"'}), name="a"
    )
    folder = tmp_path / "s1" / "subagents"
    folder.mkdir(parents=True)
    helper.transcript.rename(folder / "agent-a.jsonl")
    assert _nexts(_look(session, refs=_store(n1={"state": "open"}))) == [
        f"close or label {URL}1"
    ]


def test_an_issue_another_session_holds_now_is_not_its_step(tmp_path):
    claims = [
        {"session_id": "s1", "target": f"{URL}1"},
        {"session_id": "s2", "target": f"{URL}1", "live": True},
    ]
    refs = _store(n1={"state": "open"})
    assert _look(_session(tmp_path), refs=refs, claims=claims)["steps"] == []
    claims[1]["live"] = False
    assert _look(_session(tmp_path), refs=refs, claims=claims)["steps"]


# --- which app ------------------------------------------------------------------------------


@pytest.fixture
def two_apps(app, tmp_path):
    """One checkout with an app in each of two folders, both changed since their deploy."""
    sha = _commit(app.repo, "apps/foo/index.html", "1")
    sha = _commit(app.repo, "apps/bar/index.html", "1")
    sources = {
        f"app/{n}": {"local_path": str(app.repo / "apps" / n), "git_sha": sha}
        for n in ("foo", "bar")
    }
    doc = {"deployed_at": "2026-01-02", "sources": sources}
    (tmp_path / "two.lock").write_text(json.dumps(doc))
    _commit(app.repo, "apps/foo/index.html", "2")
    _commit(app.repo, "apps/bar/index.html", "2")
    _commit(app.repo, "README.md", "2")
    return SimpleNamespace(repo=app.repo, records=str(tmp_path / "two.lock"))


@pytest.mark.parametrize("there", [True, False])
def test_a_file_is_one_apps_however_many_have_one_of_that_name(two_apps, tmp_path, there):
    at = two_apps.repo if there else tmp_path / "worktrees" / "app" / "fix"
    file = at / "apps" / "bar" / "index.html"
    session = _session(tmp_path, ("Write", {"file_path": str(file), "content": "x"}))
    found = _look(session, records=[two_apps.records])
    assert _nexts(found) == ["deploy bar, or file a needs-deploy issue for it"]


@pytest.mark.parametrize("file", ["docs/README.md", "apps/README.md"])
def test_a_file_of_the_same_name_in_another_folder_is_not_it(app, tmp_path, file):
    _commit(app.repo, "README.md", "2")
    for at in (app.repo, tmp_path / "worktrees" / "app" / "fix"):
        given = {"file_path": str(at / file), "content": "x"}
        found = _look(_session(tmp_path, ("Write", given)), records=[app.records])
        # of a checkout that is gone, the place of the file cannot be told for sure
        doubt = ["whether app has a change of it to deploy"] if at != app.repo else []
        assert found == {"steps": [], "unknown": doubt}


def test_a_checkout_whose_repository_cannot_be_told_is_unknown(app, tmp_path):
    _commit(app.repo, "web/a.ts", "two")
    clone = tmp_path / "clones" / "app"
    _git("clone", "-q", str(app.repo), str(clone), cwd=tmp_path)  # its origin is a folder
    given = {"file_path": str(clone / "web" / "a.ts"), "content": "x"}
    found = _look(_session(tmp_path, ("Write", given)), records=[app.records])
    assert found == {"steps": [], "unknown": ["whether app has a change of it to deploy"]}


def test_another_repository_with_a_folder_of_that_name_is_not_it(app, tmp_path):
    _commit(app.repo, "README.md", "2")
    other = tmp_path / "else" / "app"
    other.mkdir(parents=True)
    _git("init", "-q", cwd=other)
    _git("remote", "add", "origin", "https://github.com/o/else.git", cwd=other)
    given = {"file_path": str(other / "README.md"), "content": "x"}
    found = _look(_session(tmp_path, ("Write", given)), records=[app.records])
    assert found == {"steps": [], "unknown": []}


def test_a_worktree_of_any_name_that_is_there_is_told_by_its_repository(app, tmp_path):
    _commit(app.repo, "web/a.ts", "two")
    clone = tmp_path / "elsewhere"
    _git("clone", "-q", str(app.repo), str(clone), cwd=tmp_path)
    _git("remote", "set-url", "origin", "git@github.com:O/app.git", cwd=clone)
    given = {"file_path": str(clone / "web" / "a.ts"), "content": "x"}
    found = _look(_session(tmp_path, ("Write", given)), records=[app.records])
    assert _nexts(found) == ["deploy app, or file a needs-deploy issue for it"]


def test_a_gone_file_whose_place_cannot_be_told_is_unknown(app, tmp_path):
    _commit(app.repo, "README.md", "2")
    given = {"file_path": "/zzz/src/app/README.md", "content": "x"}
    found = _look(_session(tmp_path, ("Write", given)), records=[app.records])
    assert found == {"steps": [], "unknown": ["whether app has a change of it to deploy"]}
    given["file_path"] = "/zzz/src/app/OLD-README.md"  # a longer name is another file
    found = _look(_session(tmp_path, ("Write", given)), records=[app.records])
    assert found == {"steps": [], "unknown": []}


def test_a_worktree_kept_inside_the_checkout_is_read_from_its_own_root(app, tmp_path):
    _commit(app.repo, "web/a.ts", "two")
    gone = app.repo / ".claude" / "worktrees" / "fix" / "web" / "a.ts"
    given = {"file_path": str(gone), "content": "x"}
    assert _look(_session(tmp_path, ("Write", given)), records=[app.records])["steps"]


def test_a_folder_recorded_by_another_name_is_the_same_one(app, tmp_path):
    _commit(app.repo, "web/a.ts", "two")
    (tmp_path / "link").symlink_to(app.repo, target_is_directory=True)
    source = {"local_path": str(tmp_path / "link"), "git_sha": app.sha}
    doc = {"deployed_at": "2026-02-01", "sources": {"app/app": source}}
    (tmp_path / "l.lock").write_text(json.dumps(doc))
    _git(
        "remote", "remove", "origin", cwd=app.repo
    )  # only the folder tells them the same
    _git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=app.repo)
    given = {"file_path": str(app.repo / "web" / "a.ts"), "content": "x"}
    assert _look(_session(tmp_path, ("Write", given)), records=[app.records])["steps"]


def test_a_name_git_would_quote_is_found(app, tmp_path):
    _commit(app.repo, "web/café.ts", "two")
    given = {"file_path": str(app.repo / "web" / "café.ts"), "content": "x"}
    assert _look(_session(tmp_path, ("Write", given)), records=[app.records])["steps"]


def test_deploys_are_ordered_by_the_moment_and_one_app_has_one(app):
    app.deployed("a" * 40, "2026-01-05T09:00:00Z")
    app.deployed("b" * 40, "2026-01-06T00:30:00+02:00")  # 22:30 the day before, later
    app.deployed("c" * 40, "2026-01-04T23:59:00Z")
    assert [d["sha"] for d in closeout.deploys([app.records])[0]] == ["b" * 40]


def test_a_deploy_with_uncommitted_changes_is_not_told_by_its_commit(app, tmp_path):
    _commit(app.repo, "web/a.ts", "two")
    source = {"local_path": str(app.repo), "git_sha": app.sha, "dirty": True}
    doc = {"deployed_at": "2026-02-01", "sources": {"app/app": source}}
    (tmp_path / "d.lock").write_text(json.dumps(doc))
    given = {"file_path": str(app.repo / "web" / "a.ts"), "content": "x"}
    found = _look(_session(tmp_path, ("Write", given)), records=[app.records])
    assert (
        found["steps"] == [] and "its last deploy was not a commit" in found["unknown"][0]
    )


def test_a_tracker_listed_long_ago_or_never_hands_nothing_over_and_is_said(app, tmp_path):
    _commit(app.repo, "web/a.ts", "two")
    given = {"file_path": str(app.repo / "web" / "a.ts"), "content": "x"}
    session = _session(tmp_path, ("Write", given))
    old = _store(n1={"state": "open", "labels": ["needs-deploy"]})
    old["o/app"]["fetched_at"] = "2025-01-01T00:00:00+00:00"
    for refs in (old, {}, {"o/app": {**_store()["o/app"], "items": None}}):
        found = _look(session, records=[app.records], refs=refs)
        assert len(found["steps"]) == 1
        said = ["whether an issue in o/app hands on the deploy of app"]
        assert found["unknown"] == ([] if refs and refs is not old else said)


def test_an_issue_about_an_app_whose_name_starts_the_same_hands_nothing_over(
    app, tmp_path
):
    _commit(app.repo, "web/a.ts", "two")
    given = {"file_path": str(app.repo / "web" / "a.ts"), "content": "x"}
    session = _session(tmp_path, ("Write", given))

    def steps(title):
        doc = _store(n1={"state": "open", "title": title})["o/app"]
        refs = {"me/chores": doc, "o/app": _store()["o/app"]}
        found = _look(session, records=[app.records], refs=refs, trackers=("me/chores",))
        return found["steps"]

    for title in (
        "[o/app-two] needs-deploy",
        "[o/app.js] needs-deploy",
        "foo/app needs-deploy",
    ):
        assert steps(title), title
    for title in ("[O/App] Needs-Deploy", "needs-deploy: o/app."):
        assert steps(title) == [], title


@pytest.mark.parametrize(("ago", "steps"), [(0, 1), (-25 * 3600, 0), (-23 * 3600, 1)])
def test_a_commit_long_after_the_session_ended_is_not_its_step(app, tmp_path, ago, steps):
    _commit(app.repo, "web/a.ts", "two")
    given = {"file_path": str(app.repo / "web" / "a.ts"), "content": "x"}
    session = _session(tmp_path, ("Write", given))
    text = session.transcript.read_text()
    stamp = json.loads(text)["timestamp"]
    then = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - 60 + ago))
    session.transcript.write_text(text.replace(stamp, then))
    session.status_since = session.started_at = time.time() - 60 + ago
    os.utime(session.transcript, (session.started_at, session.started_at))
    assert len(_look(session, records=[app.records])["steps"]) == steps


def test_a_checkout_with_no_remote_branch_is_unknown(app, tmp_path):
    _commit(app.repo, "web/a.ts", "two")
    _git("update-ref", "-d", "refs/remotes/origin/main", cwd=app.repo)
    given = {"file_path": str(app.repo / "web" / "a.ts"), "content": "x"}
    found = _look(_session(tmp_path, ("Write", given)), records=[app.records])
    assert found["steps"] == [] and "cannot be read" in found["unknown"][0]


def test_a_deploy_that_cannot_be_looked_at_costs_none_of_the_issues(
    tmp_path, monkeypatch
):
    def broken(*_, **__):
        raise ValueError("no time")

    monkeypatch.setattr("crowsnest.guard._last_active", broken)
    claims = [{"session_id": "s1", "target": f"{URL}1"}]
    found = _look(_session(tmp_path), refs=_store(n1={"state": "open"}), claims=claims)
    assert len(found["steps"]) == 1
    assert found["unknown"] == ["whether what it changed is deployed"]


def test_a_repository_is_asked_once_a_run(app, tmp_path, monkeypatch):
    from crowsnest import guard

    _commit(app.repo, "web/a.ts", "two")
    given = {"file_path": str(app.repo / "web" / "a.ts"), "content": "x"}
    asked, real = [], guard._git
    monkeypatch.setattr(guard, "_git", lambda a, **k: asked.append(a) or real(a, **k))
    settings = CloseoutSettings(deploy_records=(app.records,))
    look = closeout.looker(settings, refs={}, claims=())
    assert look(_session(tmp_path, ("Write", given)))["steps"]
    first = len(asked)
    assert look(_session(tmp_path, ("Write", given), name="s2"))["steps"]
    assert first and len(asked) == first


# --- shown only: it stops nothing -----------------------------------------------------------


@pytest.mark.parametrize(
    "table", ['deploy_records = "x.lock"', "nonsense = 1", "enabled = 3"]
)
def test_a_table_it_cannot_read_fails_each_look_and_not_the_list(tmp_path, table):
    file = tmp_path / "c.toml"
    file.write_text(f"[closeout]\n{table}\n")
    look = closeout.configured(config=file, derived={})
    with pytest.raises(RuntimeError, match="closeout"):
        look(_session(tmp_path))


def test_a_store_that_raises_fails_each_look_and_off_is_no_look(tmp_path, monkeypatch):
    file = tmp_path / "c.toml"
    file.write_text("[closeout]\nenabled = false\n")
    assert closeout.configured(config=file) is None
    file.write_text("")

    def broken():
        raise OSError("no store")

    monkeypatch.setattr("crowsnest.ghclaims.local_claims", broken)
    with pytest.raises(RuntimeError, match="no store"):
        closeout.configured(config=file)(_session(tmp_path))


def test_a_record_naming_no_folder_that_can_be_is_passed_over(app, tmp_path):
    for k, bad in enumerate(["a\0b", "", 3, None]):
        sources = {
            "app/z": {"local_path": bad, "git_sha": "a" * 40},
            "app/y": {"local_path": str(app.repo), "git_sha": "--output=x"},
        }
        doc = {"deployed_at": "2026-03-01", "sources": sources}
        (tmp_path / f"bad{k}.lock").write_text(json.dumps(doc))
    assert [d["name"] for d in closeout.deploys([app.records])[0]] == ["app"]


def test_the_looks_of_one_run_end(tmp_path, monkeypatch):
    look = closeout.looker(CloseoutSettings(), refs={}, claims=())
    session = _session(tmp_path)
    assert look(session) == {"steps": [], "unknown": []}
    monkeypatch.setattr(closeout.time, "monotonic", lambda: float("inf"))
    with pytest.raises(RuntimeError, match="not looked at"):
        look(session)


def test_no_git_call_starts_once_the_time_is_over(app, tmp_path, monkeypatch):
    look = closeout.looker(CloseoutSettings(), refs={}, claims=())
    text = f"cd {app.repo.as_posix()} && git commit -m 'Fixes #1'"
    clock = iter([0.0, 0.0])  # the look starts in time, and what comes after is late
    monkeypatch.setattr(closeout.time, "monotonic", lambda: next(clock, float("inf")))
    found = look(_session(tmp_path, ("Bash", {"command": text})))
    assert found["unknown"] == [f"#1, in the repository of {app.repo.as_posix()}"]
