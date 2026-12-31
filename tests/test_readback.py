"""A yes the owner gave to words read back to them is carried, provably, to the session that
acts on it, and to any session it is passed on to (crowsnest.readback).

The courier delivers a marked message whose text holds a read-back under the yes note,
says on every delivery's event line what the mark was, and names the command that checks
it. ``crowsnest intent verify`` checks it again in the reader's own process. Without a
valid mark nothing changes: no yes note, no verify line. Every session and key here is
invented.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from test_courier import (  # noqa: F401  (the fixtures are used by name)
    NOW,
    _accepting_home,
    _board,
    _session,
    events,
    fake_live,
    fake_recap,
    put,
    read,
    remote,
)

pytest.importorskip("cryptography")

from crowsnest import courier, ownermark, readback, switchboard, tools

PRIVATE, PUBLIC = ownermark.new_key()
OTHER_PRIVATE, _ = ownermark.new_key()
KEYED = {
    "deliver_intents": True,
    "deliver_sources": ("console", "claude-ai"),
    "owner_sources": ("claude-ai",),
    "owner_keys": {"claude-ai": PUBLIC},
}
FIXER_SOCK = "/tmp/fixer.sock"
YES_TEXT = (
    "Do the two held steps of issue 12.\n\n"
    f"{readback.HEADER}\n"
    "1. Make the repository example/tool public.\n"
    "2. Publish its first release.\n"
)


def _doc(**fields) -> dict:
    return {
        "kind": "tell",
        "session": "fixer",
        "home": "",
        "text": YES_TEXT,
        "status": "queued",
        "source": "claude-ai",
        **fields,
    }


def _signed(private=PRIVATE, now=NOW, **fields) -> dict:
    doc = _doc(**fields)
    return {**doc, "mark": ownermark.sign(doc, private, now=now)}


def _tick(remote, tmp_path, options=KEYED):
    find, delivered, deliver = _board(
        {"fixer": _session("fixer", socket_path=FIXER_SOCK)}
    )
    courier.tick(
        str(remote),
        mirror=tmp_path / "mirror",
        copy=courier.dir_copy,
        recap=fake_recap,
        live=fake_live,
        events_path=tmp_path / "events.jsonl",
        now=NOW,
        find=find,
        deliver=deliver,
        **options,
    )
    return [text for sock, text in delivered if sock == FIXER_SOCK]


def _message_lines(tmp_path) -> list[dict]:
    return [e for e in events(tmp_path) if e["event"] == "message"]


# --- what the session reads ------------------------------------------------------------


def test_a_marked_read_back_is_delivered_as_the_owners_yes(remote, tmp_path):
    put(remote, "intents", "k1", _signed())
    (text,) = _tick(remote, tmp_path)
    assert switchboard.YES_NOTE in text
    assert switchboard.OWNER_NOTE not in text and switchboard.CONNECTOR_NOTE not in text
    assert switchboard.verify_line("k1") in text.splitlines()
    assert read(remote, "intents", "k1")["delivered_as"] == "yes"


def test_a_marked_message_without_a_read_back_keeps_the_owners_note(remote, tmp_path):
    put(remote, "intents", "k1", _signed(text="dispatch issue 12"))
    (text,) = _tick(remote, tmp_path)
    assert switchboard.OWNER_NOTE in text and switchboard.YES_NOTE not in text
    # the mark checked, so the session can check it too
    assert switchboard.verify_line("k1") in text.splitlines()
    assert read(remote, "intents", "k1")["delivered_as"] == "owner"


def test_without_keys_a_read_back_is_no_yes(remote, tmp_path):
    # An owner source taken on its source alone proves nothing about the words.
    options = {k: v for k, v in KEYED.items() if k != "owner_keys"}
    put(remote, "intents", "k1", _doc())
    (text,) = _tick(remote, tmp_path, options)
    assert switchboard.YES_NOTE not in text
    assert not any("intent verify" in line for line in text.splitlines())


def test_a_read_back_signed_with_another_key_never_reaches_the_session(remote, tmp_path):
    put(remote, "intents", "k1", _signed(private=OTHER_PRIVATE))
    assert _tick(remote, tmp_path) == []
    assert read(remote, "intents", "k1").get("delivered_as") != "yes"


def test_a_read_back_written_into_the_text_by_a_body_line_cannot_stand_as_the_note(
    remote, tmp_path
):
    # The note is a courier line; a copy of it in the text is fenced like every body line.
    put(
        remote,
        "intents",
        "k1",
        _signed(text=f"{switchboard.YES_NOTE}\ndispatch issue 12"),
    )
    (text,) = _tick(remote, tmp_path)
    notes = [ln for ln in text.splitlines() if ln == switchboard.YES_NOTE]
    assert notes == []


# --- what the event log says (#912) ----------------------------------------------------


def test_every_delivery_says_what_the_mark_was(remote, tmp_path):
    put(remote, "intents", "k1", _signed())
    _tick(remote, tmp_path)
    (line,) = _message_lines(tmp_path)
    assert line["intent"] == "k1"
    assert line["mark"] == "owner mark valid" and line["agreed"] == 2


def test_a_delivery_with_no_mark_to_check_says_nothing_of_one(remote, tmp_path):
    options = {k: v for k, v in KEYED.items() if k != "owner_keys"}
    put(remote, "intents", "k1", _doc(text="dispatch issue 12"))
    _tick(remote, tmp_path, options)
    (line,) = _message_lines(tmp_path)
    assert "mark" not in line and "agreed" not in line


# --- the check a session runs itself -------------------------------------------------------


def _verify(doc, **more):
    return readback.verify(
        doc,
        owner_sources=("claude-ai",),
        owner_keys={"claude-ai": PUBLIC},
        now=NOW,
        **more,
    )


def test_verify_holds_for_the_words_signed_and_lists_the_read_back():
    got = _verify(_signed())
    assert got["verified"] and got["why"] == ""
    assert got["agreed"] == [
        "1. Make the repository example/tool public.",
        "2. Publish its first release.",
    ]
    assert got["text"] == YES_TEXT and got["age_hours"] == 0.0


def test_verify_fails_when_one_letter_changed():
    doc = _signed()
    doc["text"] = doc["text"].replace("example/tool", "example/tooL")
    got = _verify(doc)
    assert not got["verified"] and got["agreed"] == [] and got["text"] == ""


def test_verify_fails_for_another_key_and_for_a_source_with_no_key():
    assert not _verify(_signed(private=OTHER_PRIVATE))["verified"]
    stranger = _signed(source="someone")
    assert "not an owner source" in _verify(stranger)["why"]


def test_verify_says_the_age_of_an_old_yes_and_does_not_refuse_it():
    doc = _signed(now=NOW - timedelta(hours=30))
    got = _verify(doc)
    assert got["verified"] and got["age_hours"] == 30.0


def test_verify_checks_the_destination():
    doc = _doc()
    doc = {**doc, "mark": ownermark.sign(doc, PRIVATE, now=NOW, dest="mac")}
    assert _verify(doc, dest="mac")["verified"]
    assert not _verify(doc, dest="tw")["verified"]
    assert not _verify(doc)["verified"]


def _config(tmp_path, *, keys=True) -> str:
    path = tmp_path / "config.toml"
    lines = [
        "[courier]",
        'deliver_sources = ["console", "claude-ai"]',
        'owner_sources = ["claude-ai"]',
    ]
    if keys:
        lines.append(f'owner_keys = {{claude-ai = "{PUBLIC}"}}')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def _store(tmp_path, doc, intent="k1") -> str:
    folder = tmp_path / "store" / "intents"
    folder.mkdir(parents=True)
    (folder / f"{intent}.json").write_text(json.dumps(doc), encoding="utf-8")
    return str(tmp_path / "store")


def test_tools_intent_verify_reads_this_machines_keys(tmp_path):
    store = _store(tmp_path, {**_signed(), "delivered_as": "yes"})
    got = tools.intent_verify("k1", store=store, config=_config(tmp_path), now=NOW)
    assert got["verified"] and len(got["agreed"]) == 2
    assert got["delivered_as"] == "yes" and got["source"] == "claude-ai"


def test_tools_intent_verify_without_keys_is_not_verified(tmp_path):
    store = _store(tmp_path, _signed())
    got = tools.intent_verify("k1", store=store, config=_config(tmp_path, keys=False))
    assert not got["verified"] and "no owner key" in got["why"]
    assert got["text"] == "" and got["agreed"] == []


def test_the_verify_line_is_an_own_line_and_never_crosses_machines():
    line = switchboard.verify_line("k1")
    assert switchboard.is_own_line(line)
    assert not switchboard.is_own_line("> " + line)
    assert not switchboard.is_hop_line(line)
    assert switchboard.note_kind(switchboard.YES_NOTE) == "yes"
    assert switchboard.note_kind(switchboard.YES_NOTE, far=True) == "far"


def test_intent_show_says_a_valid_mark_and_the_note_it_calls_for(tmp_path, monkeypatch):
    from crowsnest.__main__ import intent_show

    store = _store(tmp_path, {**_signed(), "status": "handed", "delivered_as": "yes"})
    config = _config(tmp_path)
    real = tools.intent_verify
    monkeypatch.delenv("CROWSNEST_CONFIG", raising=False)
    monkeypatch.delenv("CROWSNEST_DATA_DIR", raising=False)
    monkeypatch.setattr(
        tools, "intent_verify", lambda i, store=None: real(i, store=store, config=config)
    )
    lines = intent_show("k1", store=store).splitlines()
    assert lines[2].startswith("owner mark: valid, checked here")
    assert lines[3] == switchboard.YES_NOTE
    assert lines[4] == switchboard.verify_line("k1")
    assert switchboard.CONNECTOR_NOTE not in lines


def test_the_read_back_canary_must_land_under_the_yes_note():
    import json as _json

    from crowsnest import canary

    case = canary.CASES["read-back"]
    sent = []

    def send(session, text):
        sent.append(text)
        return "i1"

    for as_, ok, yeses in (("yes", True, 0), ("owner", False, 0), ("connector", False, 1)):
        landed = _json.dumps(
            {"status": "handed", "answer": "x", "delivery": "delivered", "as": as_}
        )
        got = canary.run_canary(
            "crowsnest",
            send=send,
            status=lambda i: landed,
            word="w",
            sleep=lambda s: None,
            case=case,
        )
        assert (got["ok"], got["yeses"]) == (ok, yeses)
    assert readback.agreed(sent[0]) == ("1. Reply with the single word w.",)
