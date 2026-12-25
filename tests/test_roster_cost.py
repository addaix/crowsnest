"""What a full roster and ``close --finished`` cost (#808): counts of files, git calls and
readings, never seconds."""

from __future__ import annotations

import contextlib
import functools
import json
import os
import random
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest
from fixtures import user

from crowsnest import guard, ownwork, tools
from crowsnest.config import GuardSettings
from crowsnest.guard import ReapContext
from crowsnest.ledger import ledger_path, update_ledger
from crowsnest.registry import LiveSession

BEGAN = "2026-01-01T00:00:00Z"
NOW = guard._epoch("2026-01-03T00:00:00Z")


@pytest.fixture(autouse=True)
def git_env(monkeypatch):
    for key, value in {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }.items():
        monkeypatch.setenv(key, value)


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _clone(tmp_path, name):
    """A checkout whose ``main`` is pushed."""
    remote, work = tmp_path / f"{name}.git", tmp_path / name
    _git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    _git("init", "-q", "-b", "main", str(work), cwd=tmp_path)
    (work / "a.txt").write_text("a\n")
    _git("add", "a.txt", cwd=work)
    _git("commit", "-qm", "a", cwd=work)
    _git("remote", "add", "origin", str(remote), cwd=work)
    _git("push", "-q", "-u", "origin", "main", cwd=work)
    return work


def _call(command, k=0):
    block = {"type": "tool_use", "id": f"c{k}", "name": "Bash"}
    return {
        "type": "assistant",
        "timestamp": BEGAN,
        "message": {"content": [{**block, "input": {"command": command}}]},
    }


def _edit(path):
    block = {"type": "tool_use", "id": f"e-{path}", "name": "Write"}
    given = {"file_path": str(path), "content": "x"}
    return {
        "type": "assistant",
        "timestamp": BEGAN,
        "message": {"content": [{**block, "input": given}]},
    }


def _transcript(folder, name, cwd, *records):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.jsonl"
    rows = [user("go", at=BEGAN), *records]
    rows = [{**row, "cwd": str(cwd)} for row in rows]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def _session(pid, transcript, cwd, **kw):
    return LiveSession(
        pid=pid,
        session_id=transcript.stem,
        name=transcript.stem,
        cwd=str(cwd),
        kind="interactive",
        status="idle",
        waiting_for="",
        status_since=NOW - 48 * 3600,
        started_at=guard._epoch(BEGAN),
        remote_control=True,
        version="2",
        transcript=str(transcript),
        **kw,
    )


def _ctx(tmp_path, **kw):
    kw.setdefault("prs", lambda slug, branch: [])
    return ReapContext(
        settings=GuardSettings(), now=NOW, touched_cache=tmp_path / "touched", **kw
    )


def _claims(tmp_path, *sessions):
    """Each one's word that it can be archived, its ledger saying so too."""
    folder, out = tmp_path / "ledgers", {}
    for s in sessions:
        update_ledger(s.name, ledger_dir=folder, state="done")
        out[s.session_id] = {
            "session_id": s.session_id,
            "name": s.name,
            "ledger": str(ledger_path(s.name, ledger_dir=folder)),
            "state": "done",
            "at": "2026-01-01T00:01:00Z",
        }
    return out


_watching: list[Counter] = []  # an audit hook stays for good: it counts for whoever asks


def _audit(event, args):
    if _watching and event == "open" and str(args[0]).endswith(".jsonl"):
        path = Path(str(args[0]))
        if "projects" in path.parts:
            _watching[-1][path.name] += 1


@functools.cache
def _hook():
    sys.addaudithook(_audit)


@contextlib.contextmanager
def _opened():
    """Every transcript opened while the block runs, in any thread and by any call."""
    _hook()
    _watching.append(Counter())
    try:
        yield _watching[-1]
    finally:
        _watching.pop()


@pytest.fixture
def git_calls(monkeypatch):
    """Every ``git`` the guard runs: ``(first word, folder)``."""
    calls, real = [], guard._git

    def noted(args, *, cwd):
        calls.append((args[0], str(cwd)))
        return real(args, cwd=cwd)

    monkeypatch.setattr(guard, "_git", noted)
    return calls


@pytest.fixture
def readings(monkeypatch):
    """How many times a session's transcripts were read for what it did."""
    seen, real = [], ownwork.own_work

    def noted(files):
        files = list(files)
        seen.append(Path(files[0]).stem)
        return real(files)

    monkeypatch.setattr(ownwork, "own_work", noted)
    return seen


# How much is read ------------------------------------------------------------------------


@pytest.mark.parametrize("ask", ["roster", "finished"])
def test_what_is_read_depends_on_the_live_sessions_not_on_the_history(
    tmp_path, monkeypatch, readings, ask
):
    work = _clone(tmp_path, "work")
    projects = tmp_path / "home" / "projects" / "-work"
    live = [
        _session(
            n,
            _transcript(
                projects,
                f"live{n}",
                work,
                _call("make > out.txt"),
                _call("crowsnest archivable done", 2),
            ),
            work,
        )
        for n in (1, 2)
    ]
    monkeypatch.setattr(tools, "sessions", lambda **k: live)
    monkeypatch.setattr(tools, "_session_model", lambda pid, **k: ("", ""))
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: live)
    monkeypatch.setattr(guard, "sweep_home", lambda *a, **k: (None, "all homes"))
    monkeypatch.setattr(guard, "managers_elsewhere", lambda *a, **k: [])
    claims = _claims(tmp_path, *live)

    def read(run):
        """The transcripts opened by one cold run, and how often each."""
        ctx = _ctx(tmp_path / run, claims=claims)
        monkeypatch.setattr(guard, "archive_context", lambda **k: ctx)
        monkeypatch.setattr(guard, "_context", lambda **k: ctx)
        monkeypatch.setattr(guard, "derived_store", dict)
        with _opened() as opened:
            if ask == "roster":
                got = tools.roster(archive=True, home=tmp_path / "home")
                assert len(got["sessions"]) == 2
                assert all(row["archive"]["archivable"] for row in got["sessions"]), got
            else:
                assert len(tools.finished()["plan"]) == 2
        return opened

    few = read("few")
    assert set(few) == {"live1.jsonl", "live2.jsonl"} == {f"{r}.jsonl" for r in readings}
    for n in range(200):
        _transcript(projects, f"old{n}", work, _call("make > out.txt"))
        _transcript(projects.parent / f"-p{n}", f"other{n}", work)
    many = read("many")
    assert set(many) == set(few) and many.total() <= few.total()


# How often git is asked ------------------------------------------------------------------


def test_git_is_asked_once_per_checkout_however_many_folders_it_was_named_by(
    tmp_path, git_calls
):
    work, other = _clone(tmp_path, "work"), _clone(tmp_path, "other")
    folders = []
    for n in range(20):
        for root in (work, other):
            (root / f"p{n}" / "q").mkdir(parents=True)
            folders += [root / f"p{n}", root / f"p{n}" / "q", root / f"p{n}" / "gone"]
    lone = tmp_path / "none" / "a"
    lone.mkdir(parents=True)
    memo: dict = {}
    found = guard._checkouts([str(f) for f in (*folders, lone)], memo=memo)
    assert {Path(c).parent.name: {Path(r).name for r in roots} for c, roots in found.items()} == {
        "work": {"work"},
        "other": {"other"},
    }  # fmt: skip
    assert [verb for verb, _ in git_calls] == ["rev-parse"] * 2
    assert guard._checkouts([str(work / "p3")], memo=memo) and len(git_calls) == 2


def test_a_worktree_costs_two_git_calls_and_its_repository_two(tmp_path, git_calls):
    """Which checkout it is and its status; the worktrees and the branches (#822)."""
    work = _clone(tmp_path, "work")
    trees = [work.parent / f"tree{n}" for n in range(4)]
    for n, tree in enumerate(trees):
        _git("worktree", "add", "-q", "-b", f"b{n}", str(tree), cwd=work)
        (tree / "theirs.txt").write_text("x")
    looks = [_call(f"cd {tree} && git log -3 && ls", n) for n, tree in enumerate(trees)]
    s = _session(1, _transcript(tmp_path / "t", "s", tmp_path, *looks), tmp_path)
    assert guard.check_nothing_unlanded(s, _ctx(tmp_path)) is None
    assert Counter(verb for verb, _ in git_calls) == {
        "rev-parse": len(trees),
        "status": len(trees),
        "worktree": 1,
        "for-each-ref": 1,
    }


def _as_git_says(dirs):
    """:func:`guard._checkouts` with git asked about every folder."""
    out: dict = {}
    for d in dirs:
        said = subprocess.run(
            ["git", "rev-parse", "--show-toplevel", "--git-common-dir"],
            cwd=d,
            capture_output=True,
            text=True,
        )
        if said.returncode == 0:
            top, common = said.stdout.splitlines()[:2]
            out.setdefault(str((Path(d) / common).resolve()), set()).add(top)
    return out


def test_each_kind_of_checkout_is_found_as_git_finds_it(tmp_path, monkeypatch):
    work = _clone(tmp_path, "work")
    _git("worktree", "add", "-q", "-b", "b1", str(work / "trees" / "b1"), cwd=work)
    inner = work / "vendor" / "inner"
    inner.mkdir(parents=True)
    _git("init", "-q", "-b", "main", cwd=inner)
    # its work tree is one of its folders: git finds none from the folder beside it
    moved = _clone(tmp_path, "moved")
    (moved / "tree" / "deep").mkdir(parents=True)
    (moved / "beside").mkdir()
    _git("config", "core.worktree", str(moved / "tree"), cwd=moved)
    # a `.git` that is none, inside a checkout: git looks further up
    (work / "odd" / ".git").mkdir(parents=True)
    (work / "odd" / "deep").mkdir()
    for name in ("trees/b1/sub", "vendor/inner/sub", "src/HEAD"):
        (work / name).mkdir(parents=True)
    _git("init", "-q", "--bare", str(work / "bare"), cwd=work)
    link = tmp_path / "link"
    link.symlink_to(work / "src")
    folders = [
        *(work / p for p in ("", "src", "trees", "trees/b1", "trees/b1/sub")),
        *(work / p for p in ("vendor", "vendor/inner/sub", "odd", "odd/deep", ".git")),
        *(work / ".git" / p for p in ("refs", "worktrees/b1")),
        *(moved / p for p in ("", "tree", "tree/deep", "beside")),
        *(tmp_path, tmp_path / "work.git", tmp_path / "work.git" / "refs", link),
        *(work / "src" / "HEAD", work / "bare", work / "bare" / "refs"),
    ]
    for folder in folders:
        assert dict(guard._checkouts([str(folder)])) == _as_git_says([folder]), folder
    assert dict(guard._checkouts(map(str, folders))) == _as_git_says(folders)
    monkeypatch.setenv("GIT_DIR", str(work / ".git"))
    assert dict(guard._checkouts([str(tmp_path)])) == _as_git_says([tmp_path])


# How often a session's work is read ------------------------------------------------------


@pytest.fixture
def spread(tmp_path):
    """A session with an uncommitted change in ``mine`` that also looked at ``theirs``."""
    mine, theirs = _clone(tmp_path, "mine"), _clone(tmp_path, "theirs")
    (mine / "wip.py").write_text("x")
    records = (_edit(mine / "wip.py"), _call(f"ls {theirs}", 1))
    s = _session(1, _transcript(tmp_path / "t", "s", mine, *records), mine)
    return s, mine, theirs


def _commit(repo, name):
    (repo / name).write_text(name)
    _git("add", name, cwd=repo)
    _git("commit", "-qm", name, cwd=repo)


def test_a_keep_stands_while_the_checkout_it_names_is_unchanged(
    tmp_path, spread, readings
):
    s, mine, theirs = spread
    store: dict = {}
    look = lambda: guard.check_nothing_unlanded(s, _ctx(tmp_path, derived=store))  # noqa: E731
    why = look()
    assert "wip.py" in why
    readings.clear()
    _commit(theirs, "b.txt")  # by anyone, in a checkout the verdict does not rest on
    assert look() == why and readings == []
    _commit(mine, "c.txt")
    assert look().startswith(why.rstrip()) and readings == ["s"]


def test_a_keep_past_its_window_is_looked_for_where_it_was(tmp_path, spread, git_calls):
    s, mine, theirs = spread
    store: dict = {}
    ctx = _ctx(tmp_path, derived=store)
    why = guard.check_nothing_unlanded(s, ctx)
    git_calls.clear()
    later = NOW + 2 * guard.UNLANDED_REUSE_S + 1

    def look():
        again = _ctx(tmp_path, derived=store)
        again.now = later
        return guard.check_nothing_unlanded(s, again)

    assert look() == why
    assert git_calls and not [c for c in git_calls if str(theirs) in c[1]]
    git_calls.clear()
    assert look() == why and git_calls == []  # its window began again


@pytest.mark.parametrize("gone", [False, True])
def test_a_keep_whose_reason_went_is_looked_for_everywhere(tmp_path, spread, gone):
    s, mine, theirs = spread
    store: dict = {}
    assert guard.check_nothing_unlanded(s, _ctx(tmp_path, derived=store))
    (mine / "wip.py").unlink()
    if gone:
        mine.rename(tmp_path / "elsewhere")
    ctx = _ctx(tmp_path, derived=store)
    ctx.now += 2 * guard.UNLANDED_REUSE_S + 1
    fresh = guard.check_nothing_unlanded(s, _ctx(tmp_path))
    assert fresh is None
    assert guard.check_nothing_unlanded(s, ctx) == fresh


def test_a_shared_answer_rests_on_a_stamp_from_before_it(tmp_path, monkeypatch):
    """Two sessions of one run share git's answers. A commit between their checks shows in
    neither verdict, so both must be read again by the next run."""
    work = _clone(tmp_path, "work")
    _git("switch", "-qc", "feat", cwd=work)
    _commit(work, "b.txt")
    push = _call("git push origin feat")
    a, b = (
        _session(n, _transcript(tmp_path / "t", f"s{n}", work, push), work)
        for n in (1, 2)
    )
    store: dict = {}
    ctx = _ctx(tmp_path, derived=store, is_landed=lambda repo, rev: True)
    assert guard.check_nothing_unlanded(a, ctx) is None
    _commit(work, "c.txt")
    guard.check_nothing_unlanded(b, ctx)
    after = _ctx(tmp_path, derived=store, is_landed=lambda repo, rev: False)
    assert "feat" in guard.check_nothing_unlanded(b, after)


def test_a_change_during_a_run_never_leaves_a_pass_behind(tmp_path, monkeypatch):
    """The reason is gone at the look where it was, and back before the look everywhere,
    which is handed the same `git status`: what that says holds for this run alone."""
    mine, theirs = _clone(tmp_path, "mine"), _clone(tmp_path, "theirs")
    wip, aside = mine / "wip.py", tmp_path / "aside"
    wip.write_text("x")
    calls = (_edit(wip), _call(f"ls {theirs}", 1))
    s = _session(1, _transcript(tmp_path / "t", "s", mine, *calls), mine)
    store: dict = {}
    assert guard.check_nothing_unlanded(s, _ctx(tmp_path, derived=store))
    wip.rename(aside)
    real = guard._nothing_unlanded

    def noted(*a, **k):
        got = real(*a, **k)
        if aside.exists():
            aside.rename(wip)
        return got

    monkeypatch.setattr(guard, "_nothing_unlanded", noted)
    ctx = _ctx(tmp_path, derived=store)
    ctx.now += 2 * guard.UNLANDED_REUSE_S + 1
    guard.check_nothing_unlanded(s, ctx)
    after = _ctx(tmp_path, derived=store)
    after.now = ctx.now + 60
    assert "wip.py" in guard.check_nothing_unlanded(s, after)


def test_a_sessions_pass_never_rests_on_what_anothers_look_read(tmp_path):
    work = _clone(tmp_path, "work")
    (work / "a.py").write_text("x")
    a, b = (
        _session(n, _transcript(tmp_path / "t", f, work, _edit(work / f"{f}.py")), work)
        for n, f in ((1, "a"), (2, "b"))
    )
    store: dict = {}
    assert guard.check_nothing_unlanded(a, _ctx(tmp_path, derived=store))
    ctx = _ctx(tmp_path, derived=store)
    ctx.now += 2 * guard.UNLANDED_REUSE_S + 1
    assert guard.check_nothing_unlanded(a, ctx)
    (work / "b.py").write_text("x")
    guard.check_nothing_unlanded(b, ctx)
    after = _ctx(tmp_path, derived=store)
    after.now = ctx.now + 60
    assert "b.py" in guard.check_nothing_unlanded(b, after)


def test_a_root_that_could_not_be_stamped_has_no_stamp_all_run(tmp_path, monkeypatch):
    work, memo = _clone(tmp_path, "work"), {}
    checkouts = guard._checkouts([str(work)])
    with monkeypatch.context() as m:
        m.setattr(guard, "_git", lambda *a, **k: 1 / 0)
        assert guard._tree_stamp(checkouts, memo=memo) is None
    assert guard._tree_stamp(checkouts, memo=memo) is None
    assert guard._tree_stamp(checkouts, memo={})


def test_a_reason_that_landed_is_not_said_again(tmp_path):
    aa, bb = _clone(tmp_path, "aa"), _clone(tmp_path, "bb")
    (aa / "wip.py").write_text("x")
    (bb / "note.py").write_text("x")
    calls = (_edit(aa / "wip.py"), _edit(bb / "note.py"))
    s = _session(1, _transcript(tmp_path / "t", "s", aa, *calls), aa)
    store: dict = {}
    assert "note.py" in guard.check_nothing_unlanded(s, _ctx(tmp_path, derived=store))
    _commit(bb, "note.py")
    _git("push", "-q", cwd=bb)
    ctx = _ctx(tmp_path, derived=store)
    ctx.now += 2 * guard.UNLANDED_REUSE_S + 1
    fresh = guard.check_nothing_unlanded(s, _ctx(tmp_path))
    assert "note.py" not in fresh
    assert guard.check_nothing_unlanded(s, ctx) == fresh


def test_finished_reuses_what_the_last_run_read_and_close_never_does(
    tmp_path, spread, readings, monkeypatch
):
    s, *_ = spread
    store: dict = {}

    def finished(derived):
        return guard.finished(
            sessions=[s],
            settings=GuardSettings(idle_hours=1),
            ctx=_ctx(tmp_path, claims={}),
            words=lambda s: "",
            derived=derived,
        )["plan"][0]["keep_because"]

    why = finished(store)
    assert "wip.py" in why[0]
    readings.clear()
    assert finished(store) == why and readings == []
    assert finished(None) == why and readings == ["s"]
    readings.clear()
    got = guard.close(
        ["s"],
        sessions=[s],
        settings=GuardSettings(),
        ctx=_ctx(tmp_path, claims={}),
        closer=lambda s: pytest.fail("closed on unlanded work"),
        log_path=tmp_path / "log.jsonl",
    )
    assert readings == ["s"] and got["closed"] == []


def test_a_command_line_is_read_once_however_many_files_are_asked_about(
    tmp_path, monkeypatch
):
    lines = [f"sed -i s/a/b/ src/f{n}.py" for n in range(30)]
    commands = tuple(ownwork.Command(line, str(tmp_path), 1.0, 2.0) for line in lines)
    work = ownwork.OwnWork(commands=commands)
    asked, real = Counter(), ownwork.writes

    def noted(line, **k):
        asked[line] += 1
        return real(line, **k)

    monkeypatch.setattr(ownwork, "writes", noted)
    root = os.path.realpath(tmp_path)
    (tmp_path / "src").mkdir()
    for n in range(40):  # each there, and changed long after the commands ran
        (tmp_path / "src" / f"f{n}.py").write_text("")
    for n in range(40):
        assert work.wrote(os.path.join(root, "src", f"f{n}.py"), root=root) == (n < 30)
        work.named_by_a_write(os.path.join(root, "src", f"f{n}.py"), root=root)
    assert max(asked.values()) <= 2  # once for each of the two questions


# The same answers ------------------------------------------------------------------------


def _one_by_one(path, paths):
    """What `_Paths.holds` answers, asked of each path in turn."""
    if any(ownwork._under(p, path) for p in paths):
        return True
    path = path.rstrip(os.sep) or os.sep
    folded, depth = ownwork._folded(path), path.count(os.sep) + 1
    alike = {
        os.sep.join(p.split(os.sep)[:depth])
        for p in paths
        if ownwork._under(ownwork._folded(p), folded)
    }
    return bool(alike) and ownwork._spells(path, alike)


def test_many_paths_answer_as_each_of_them_would():
    rng = random.Random(808)
    names = ["a", "b", "ab", "A", "caf\u00e9", "cafe\u0301"]
    some = lambda: os.sep + os.sep.join(rng.choices(names, k=rng.randint(1, 4)))  # noqa: E731
    for _ in range(300):
        paths = frozenset(some() for _ in range(rng.randint(0, 5)))
        index = ownwork._Paths(paths)
        for root in (some(), some() + os.sep, os.sep, *paths):
            each = any(ownwork._under(p, root) for p in paths)
            assert index.any_under(root) == each, (paths, root)
        for path in (some(), some() + os.sep):
            assert index.holds(path) == _one_by_one(path, paths), (paths, path)


@pytest.mark.skipif(os.name == "nt", reason="posix links")
def test_a_word_is_resolved_as_realpath_does(tmp_path):
    (tmp_path / "d" / "e").mkdir(parents=True)
    (tmp_path / "f").write_text("")
    (tmp_path / "to_d").symlink_to(tmp_path / "d")
    (tmp_path / "d" / "up").symlink_to("../f")
    (tmp_path / "loop").symlink_to("loop")
    (tmp_path / "broken").symlink_to("nowhere/x")
    ownwork._real_folder.cache_clear()
    for word in (
        "d", "to_d", "to_d/e", "to_d/up", "to_d/../f", "to_d/e/..", "to_d/.", "to_d/",
        "loop", "loop/x", "broken", "broken/y", "f/x", "none/y", "d//e", ".", "..", "",
    ):  # fmt: skip
        path = f"{tmp_path}/{word}"
        assert ownwork._real(path) == os.path.realpath(path), word
    assert ownwork._real("/") == "/"
    with pytest.raises(ValueError):
        ownwork._real(f"{tmp_path}/a\0b")
