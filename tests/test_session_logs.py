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
