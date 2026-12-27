"""The documents a page loads for each session's log. Invented sessions only."""

from __future__ import annotations

import json
import os
import stat

import pytest
from fixtures import assistant, user, write_transcript

from crowsnest import session_logs as logs
from crowsnest import told

SID = "aaaa1111"
ROW = {"session_id": SID, "home": "", "label": "parser", "session_url": "", "cwd": "/w"}
MENU = "The menu is drawn. Reply `yes to the menu`."


def transcript(tmp_path, *turns):
    records = []
    for n, (day, prompt, text) in enumerate(turns):
        records += [
            user(prompt, at=f"2026-01-0{day}T10:00:00Z", session=SID, uuid=f"p{n}"),
            assistant(text, at=f"2026-01-0{day}T10:01:00Z", session=SID, uuid=f"a{n}"),
        ]
    return write_transcript(tmp_path / "home", "/w", SID, records)


@pytest.fixture
def read(tmp_path):
    def read(path, **kw):
        return logs.read(path, cache_dir=tmp_path / "read", **kw)

    return read


def made(found, since="2026-01-01"):
    return logs.documents(ROW, found, told.asks_of(found.messages), since=since)


def test_a_session_has_a_head_and_a_document_for_each_day(tmp_path, read):
    path = transcript(tmp_path, (1, "Draw it.", MENU), (2, "And now?", "Merged."))
    docs = made(read(path))
    head = docs[f"log-{SID}.json"]
    assert [d["day"] for d in head["days"]] == ["2026-01-02", "2026-01-01"]
    assert set(docs) == {f"log-{SID}.json", *(d["document"] for d in head["days"])}
    (message,) = docs[f"log-{SID}.2026-01-02.json"]["messages"]
    assert (message["asked"], message["parts"][0]["text"]) == ("And now?", "Merged.")


def test_an_open_ask_is_in_the_head_when_its_day_is_not(tmp_path, read):
    path = transcript(tmp_path, (1, "Draw it.", MENU))
    docs = made(read(path), since="2026-01-05")
    assert list(docs) == [f"log-{SID}.json"]
    (ask,) = docs[f"log-{SID}.json"]["asks"]
    assert ask["state"] == told.OPEN


def test_a_secret_wrapped_over_two_lines_reaches_no_document(tmp_path, read):
    # judged by part or by line, neither half looks like one
    secret = "a1B2c3D4" * 4
    text = f"The password:\n{secret}\n\n> **Recap:** Reply `yes to the menu`."
    docs = made(read(transcript(tmp_path, (1, "Go on.", text))))
    assert secret not in json.dumps(docs)
    assert "yes to the menu" in json.dumps(docs)


def test_a_transcript_that_did_not_change_is_not_read_again(tmp_path, read, monkeypatch):
    path = transcript(tmp_path, (1, "Draw it.", MENU))
    first = read(path)
    monkeypatch.setattr(told, "told", lambda *a, **k: pytest.fail("read again"))
    assert read(path) == first


def test_only_new_messages_are_judged(tmp_path, read):
    judged = []

    def clean(text):
        judged.append(text)
        return text.replace("menu", "list")

    read(transcript(tmp_path, (1, "Draw it.", MENU)), clean=clean)
    path = transcript(tmp_path, (1, "Draw it.", MENU), (2, "And now?", "Merged it all."))
    found = read(path, clean=clean)
    assert judged == [MENU, "Merged it all."]
    assert "list" in found.messages[0].parts[0].text


def test_a_new_sanitiser_judges_every_message_again(tmp_path, read, monkeypatch):
    path = transcript(tmp_path, (1, "Draw it.", MENU))
    read(path)
    monkeypatch.setattr(logs, "_judge_version", lambda: "another")
    judged = []
    read(path, clean=lambda text: judged.append(text) or text)
    assert judged == [MENU]


def test_a_transcript_that_is_not_there_told_nothing(tmp_path, read):
    assert read(tmp_path / "gone.jsonl") == logs.Told()


def test_the_folder_holds_exactly_what_was_made(tmp_path):
    root = tmp_path / "documents"
    logs.write([{"log-a.json": {"v": 1}}, {"log-b.json": {"v": 1}}], root=root)
    (root / "notes.json").write_text("mine")
    assert logs.write([{"log-a.json": {"v": 1}}], root=root)["removed"] == 1
    assert {p.name for p in root.glob("*.json")} == {"log-a.json", "notes.json"}


def test_a_document_that_did_not_change_is_not_rewritten(tmp_path):
    logs.write([{"log-a.json": {"v": 1}}], root=tmp_path)
    before = (tmp_path / "log-a.json").stat().st_mtime_ns
    logs.write([{"log-a.json": {"v": 1}}], root=tmp_path)
    assert (tmp_path / "log-a.json").stat().st_mtime_ns == before


@pytest.mark.skipif(os.name == "nt", reason="no file modes")
def test_the_documents_and_what_was_read_are_their_owners_alone(tmp_path, read):
    read(transcript(tmp_path, (1, "Draw it.", MENU)))
    logs.write([{"log-a.json": {}}], root=tmp_path / "documents")
    files = [*(tmp_path / "read").glob("*.json"), tmp_path / "documents" / "log-a.json"]
    assert [stat.S_IMODE(f.stat().st_mode) for f in files] == [0o600, 0o600]


OTHER = "bbbb2222"


@pytest.fixture
def refresh(tmp_path):
    paths = {SID: transcript(tmp_path, (1, "Draw it.", MENU))}
    records = [
        user("Go on.", at="2026-01-01T10:00:00Z", session=OTHER, uuid="q"),
        assistant("Built.", at="2026-01-01T10:01:00Z", session=OTHER, uuid="b"),
    ]
    paths[OTHER] = write_transcript(tmp_path / "home", "/w", OTHER, records)

    def refresh(sessions=(SID, OTHER), **kw):
        kw = {"typed": {}, "since": "2026-01-01", **kw}
        return logs.refresh(
            [{**ROW, "session_id": s, "label": s} for s in sessions],
            locate=lambda row: paths[row["session_id"]],
            root=tmp_path / "docs",
            cache_dir=tmp_path / "read",
            **kw,
        )

    refresh.head = lambda: json.loads((tmp_path / f"docs/log-{SID}.json").read_text())
    refresh.names = lambda: {
        p.name.split(".")[0] for p in (tmp_path / "docs").glob("log-*")
    }
    refresh.paths = paths
    return refresh


def test_a_session_nothing_changed_for_is_not_worked_out_again(refresh):
    assert refresh()["made"] == 2
    again = refresh()
    assert (again["made"], again["unchanged"]) == (0, 2)
    assert again["documents"] == 4  # held, not only those written now
    assert refresh.head()["asks"][0]["state"] == told.OPEN


def test_an_answer_typed_in_another_session_is_seen(refresh):
    refresh()
    yes = told.Typed("t1", "2026-01-01T11:00:00Z", "yes to the menu")
    refresh(typed={"cccc3333": [yes]})
    assert refresh.head()["asks"][0]["state"] == told.ANSWERED


def test_an_issue_that_was_closed_is_seen(refresh, tmp_path):
    url = "https://github.com/acme/app/issues/7"
    refresh.paths[SID] = transcript(
        tmp_path, (1, "Go on.", f"[acme/app#7]({url}) needs your review.")
    )
    states = {}
    refresh(ref_state=states.get)
    assert refresh.head()["asks"][0]["state"] == told.OPEN
    states[url] = {"state": "closed", "closed_at": "2026-01-02T00:00:00Z"}
    assert refresh(ref_state=states.get)["made"] == 1
    assert refresh.head()["asks"][0]["state"] == told.SETTLED


def test_a_run_out_of_time_leaves_the_rest_as_it_was_for_the_next(refresh):
    refresh()
    ticks = iter(range(0, 1000, 10))
    late = refresh(since="2025-12-31", seconds=15, clock=lambda: next(ticks))
    assert (late["made"], late["waiting"]) == (1, 1)
    assert refresh.names() == {f"log-{SID}", f"log-{OTHER}"}
    assert refresh(since="2025-12-31")["made"] == 1


def test_one_that_cannot_be_read_keeps_what_it_had_and_costs_no_other(
    refresh, monkeypatch
):
    refresh()
    real = logs.read

    def read(path, **kw):
        if SID in str(path):
            raise ValueError("no")
        return real(path, **kw)

    monkeypatch.setattr(logs, "read", read)
    found = refresh(since="2025-12-31")
    assert (found["failed"], found["made"]) == ([f"{SID}: ValueError"], 1)
    assert refresh.names() == {f"log-{SID}", f"log-{OTHER}"}


def test_the_documents_of_a_session_that_is_gone_are_taken_away(refresh):
    refresh()
    assert refresh([SID])["removed"] == 2
    assert refresh.names() == {f"log-{SID}"}


@pytest.fixture
def only_here(tmp_path, monkeypatch):
    """No home of the person who runs the tests is read, nor their config."""
    config = tmp_path / "config.toml"
    here = (tmp_path / "home").as_posix()
    config.write_text(f'[relations]\n\n[[homes]]\nname = "main"\npath = "{here}"\n')
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", here)
    return config


def test_logs_are_sent_only_when_the_config_names_a_place(tmp_path, only_here):
    from crowsnest import tools
    from crowsnest.config import relations_settings

    assert relations_settings(path=only_here).logs_to == ""
    path = transcript(tmp_path, (1, "Draw it.", MENU))
    out = tmp_path / "out"
    out.mkdir()
    (out / "notes.json").write_text("mine")
    sent = tools._send_session_logs(
        str(out),
        rows=[ROW],
        home=path.parents[2],
        config=only_here,
        root=tmp_path / "docs",
    )
    assert (sent["to"], sent["failed"]) == (str(out), [])
    assert {p.name for p in out.iterdir()} == {f"log-{SID}.json", "notes.json"}


def test_logs_that_cannot_be_sent_are_a_result(tmp_path, only_here):
    from crowsnest import tools

    sent = tools._send_session_logs(
        "/", rows=[], home=tmp_path, config=only_here, root=tmp_path / "docs"
    )
    assert "error" in sent
