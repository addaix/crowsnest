"""The repositories a session changes besides its folder's own (#387)."""

import json
import subprocess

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
        ("cd /w/app && git pull", set()),
        ("cd /w/app && git log --grep commit", set()),
        ("cd /w/app; git commit -m x\ncd /w/lib && git commit --amend", {"/w/lib"}),
    ],
)
def test_where_a_command_commits(command, folders, tmp_path):
    real = {str(tmp_path) + f for f in folders}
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
