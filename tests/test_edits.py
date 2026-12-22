"""The repositories a session changes besides its folder's own (#387)."""

import json
import os
import subprocess
import time

import fixtures as fx
import pytest

from crowsnest import edits, relations, tools


def edited(path, *, day=1):
    """The record of a finished edit of ``path``."""
    result = {"filePath": str(path), "structuredPatch": [], "originalFile": "WORDS"}
    return {"type": "user", "timestamp": fx.stamp(day), "toolUseResult": result}


def ran(command, *, cwd="/w", day=1):
    call = {"type": "tool_use", "name": "Bash", "input": {"command": command}}
    return {"type": "assistant", "timestamp": fx.stamp(day), "cwd": str(cwd),
            "message": {"content": [call]}}  # fmt: skip


def write(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        out.writelines(json.dumps(r) + "\n" for r in records)
    return path


@pytest.mark.parametrize(
    ("command", "folders"),
    [
        ("cd /w/app && git add -A && git commit -qm 'x'", {"/w/app"}),
        ("git -C /w/app status", set()),
        ("git -C /w/app -c user.name=x commit -m y", {"/w/app"}),
        ("cd /w/app && GIT_EDITOR=true git commit --amend", {"/w/app"}),
        ("cat > /w/app/n.md <<'E'\ngit commit -m x\nE", set()),
        ("cd /w/app && git add -A\ngit commit -m x", {"/w/app"}),
        ("cd /w/app && git log --grep x || git commit-graph write", set()),
        ("cd /w/app && git commit --dry-run", set()),
        ('cd "$W" && git commit -m x', set()),
        ("if true; then (cd /w/app; env A=1 git commit -m x); fi", {"/w/app"}),
        ("gh pr create --body \"$(cat <<'E'\ngit commit -m x\nE\n)\"", set()),
        ("x=$((1<<20))\ncd /w/app && git commit -m x", {"/w/app"}),
        ("git tag -m 'one\ngit commit two\nthree'", set()),
        ("cd /w/app && git pull", set()),
        ("cd /w/app && git log --grep commit", set()),
        ("cd /w/app; git commit -m x\ncd /w/lib && git commit --amend", {"/w/lib"}),
    ],
)
def test_where_a_command_commits(command, folders, tmp_path):
    real = {os.path.realpath(f"{tmp_path}{f}") for f in folders}
    said = command.replace("/w/", f"{tmp_path}/w/")
    found = edits.folders_in(ran(said, cwd=tmp_path))
    assert real <= found and (found if real else not found)


@pytest.fixture
def repos(tmp_path):
    """Two checkouts and a folder that is in none."""
    made = {}
    for name in ("app", "lib"):
        root = tmp_path / name
        root.mkdir()
        remote = "https://" + "me:made-up" + f"@github.com/Someone/{name}.git"
        for args in (["init", "-q"], ["remote", "add", "origin", remote]):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
        made[name] = root
    made["none"] = tmp_path / "notes"
    made["none"].mkdir()
    return made


def test_only_other_repositories_are_told_with_the_last_time(repos, tmp_path):
    talk = write(
        tmp_path / "t" / "a1.jsonl",
        [
            edited(repos["app"] / "x.py"),
            edited(repos["lib"] / "gone" / "deep" / "y.py", day=2),
            edited(repos["lib"] / "z.py", day=3),
            edited(repos["none"] / "n.md"),
        ],
    )
    row = {"session_id": "a1", "repo_url": "https://github.com/someone/app"}
    read = lambda **kw: edits.changed_elsewhere(
        [row], locate=lambda r: talk, cache_dir=tmp_path / "cache", **kw
    )
    lib = "https://github.com/Someone/lib"
    assert list(read()["a1"]) == [lib]  # no name, no password from its remote
    assert read()["a1"][lib].startswith(fx.stamp(3)[:10])
    assert read(since=fx.stamp(4)) == {}
    kept = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "cache").iterdir())
    assert "made-up" not in kept and "WORDS" not in kept and "z.py" not in kept


def test_a_subagents_edits_are_its_sessions(repos, tmp_path):
    talk = write(tmp_path / "t" / "a1.jsonl", [{"type": "user"}])
    write(
        tmp_path / "t" / "a1" / "subagents" / "s.jsonl", [edited(repos["lib"] / "z.py")]
    )
    found = edits.changed_elsewhere(
        [{"session_id": "a1"}], locate=lambda r: talk, cache_dir=tmp_path / "cache"
    )
    assert list(found["a1"]) == ["https://github.com/Someone/lib"]


def test_a_transcript_that_is_not_there_changes_nothing(tmp_path):
    found = edits.changed_elsewhere(
        [{"session_id": "a1"}, {"session_id": "b2"}],
        locate=lambda r: tmp_path / "no.jsonl" if r["session_id"] == "a1" else None,
        cache_dir=tmp_path / "cache",
    )
    assert found == {}


def test_the_relations_document_links_the_session_to_the_repository(repos, tmp_path):
    home = fx.demo_home(tmp_path)
    fx.write_transcript(home, "/w", "a1", [edited(repos["lib"] / "z.py", day=2)])
    rows = [{"session_id": "a1", "label": "cn", "cwd": "/w", "status": "idle"}]
    doc = tools.relations(
        rows=rows,
        home=home,
        since="",
        lineage_path=tmp_path / "lineage.jsonl",
        events_path=tmp_path / "events.jsonl",
    )
    (link,) = [e for e in doc["links"] if e["type"] == "changes"]
    assert (link["source"], link["target"]) == ("session:a1", "repo:someone/lib")
    assert link["data"]["confidence"] == "recorded" and link["data"]["at"]
    assert "changes" in relations.LINK_TYPES


@pytest.mark.parametrize(
    "said",
    [
        "git" + " -c" * 5000 + " commit-",
        "git" + ' -C "a"' * 5000 + " commit-",
        "git" + " -C -c" * 5000 + " commit-",
        "cd a; " * 5000 + "git commit",
        "git commit " + "x" * 20_000_000,
    ],
    ids=["-c", "-C", "both", "cd", "long"],
)
def test_no_command_takes_long(said):
    began = time.perf_counter()
    edits.folders_in(ran(said))
    assert time.perf_counter() - began < 5


@pytest.mark.parametrize(
    "odd",
    [
        {"timestamp": "0001-01-01T00:00:00+05:00"},
        {"timestamp": "9999-12-31T23:59:59-05:00"},
        {
            "toolUseResult": {
                "filePath": "/w/" + "n" * 300 + "/x.py",
                "structuredPatch": [],
            }
        },
        {"toolUseResult": {"filePath": "/w" + "/n" * 60_000, "structuredPatch": []}},
        {"toolUseResult": {"filePath": "/w/\x00/x.py", "structuredPatch": []}},
        {"toolUseResult": {"filePath": 3, "structuredPatch": []}},
    ],
    ids=["first day", "last day", "long name", "deep", "nul", "number"],
)
def test_an_odd_record_costs_nothing_beside_it(odd, repos, tmp_path):
    good = edited(repos["lib"] / "z.py")
    talk = write(tmp_path / "t" / "a1.jsonl", [{**good, **odd}, good])
    found = edits.changed_elsewhere(
        [{"session_id": "a1"}], locate=lambda r: talk, cache_dir=tmp_path / "cache"
    )
    assert list(found["a1"]) == ["https://github.com/Someone/lib"]


@pytest.mark.parametrize(
    "own", ["http://github.com/Someone/LIB", "https://www.github.com/someone/lib/"]
)
def test_its_own_repository_is_its_own_however_it_is_written(own, repos, tmp_path):
    talk = write(tmp_path / "t" / "a1.jsonl", [edited(repos["lib"] / "z.py")])
    row = {"session_id": "a1", "repo_url": own}
    assert not edits.changed_elsewhere(
        [row], locate=lambda r: talk, cache_dir=tmp_path / "cache"
    )


@pytest.mark.parametrize(
    "address",
    ["ssh://{}@github.com/o/r", "{}@github.com:o/r.git", "HTTPS://{}@github.com/o/r/",
     "git://{}@github.com/o/r.git/", "https://github.com/o/r?token={}"],
)  # fmt: skip
def test_a_remotes_credentials_never_reach_its_link(address):
    link = tools._normalise_remote(address.format("me:made/up"))
    assert link == "https://github.com/o/r"
