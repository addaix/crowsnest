"""One yes is enough (#892): a message the owner marked keeps their
yes whatever name it was sent to, and a message without a valid mark is exactly as before.

A message for a session that is not live goes to the watching session. Before this, such a
message lost the owner's note there and read as a stranger's request, though its mark
checked. Every session here is invented.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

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

from crowsnest import courier, ledger, ownermark, switchboard

PRIVATE, PUBLIC = ownermark.new_key()
OWNER = {
    "deliver_intents": True,
    "deliver_sources": ("console", "claude-ai"),
    "owner_sources": ("claude-ai",),
}
KEYED = {**OWNER, "owner_keys": {"claude-ai": PUBLIC}}
WATCHER_SOCK = "/tmp/cn-mac.sock"


def _doc(**fields) -> dict:
    return {
        "kind": "tell",
        "session": "fixer",
        "home": "",
        "text": "dispatch issue 12",
        "status": "queued",
        "source": "claude-ai",
        **fields,
    }


def _signed(**fields) -> dict:
    doc = _doc(**fields)
    return {**doc, "mark": ownermark.sign(doc, PRIVATE, now=NOW)}


def _tick(remote, tmp_path, options=KEYED, *, watcher=("cn-mac",), **more):
    find, delivered, deliver = _board(
        {
            "fixer": _session("fixer"),
            "cn-mac": _session("cn-mac", socket_path=WATCHER_SOCK),
        }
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
        watcher=watcher,
        **options,
        **more,
    )
    return delivered


def _to_watcher(delivered) -> list[str]:
    return [text for sock, text in delivered if sock == WATCHER_SOCK]


def _intent_details(tmp_path) -> list[str]:
    return [e["detail"] for e in events(tmp_path) if e["event"] == "intent"]


# --- (a) the names that mean the lookout ------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["crowsnest", "Crowsnest", "crow's nest", "Crow\u2019s  Nest", "CN", "lookout"],
)
def test_a_marked_message_to_a_lookout_name_reaches_the_lookout_as_the_owners(
    remote, tmp_path, name
):
    put(remote, "intents", "k1", _signed(session=name))
    (text,) = _to_watcher(_tick(remote, tmp_path))
    assert courier.OWNER_NOTE in text and courier.CONNECTOR_NOTE not in text
    doc = read(remote, "intents", "k1")
    assert doc["delivery"] == "delivered" and "(the lookout)" in doc["answer"]


def test_the_watchers_own_name_counts_as_the_lookout_once_it_is_replaced(
    remote, tmp_path
):
    put(remote, "intents", "k1", _signed(session="cn-old"))
    (text,) = _to_watcher(_tick(remote, tmp_path, watcher=("cn-old", "cn-mac")))
    assert courier.OWNER_NOTE in text
    assert read(remote, "intents", "k1")["delivery"] == "delivered"


def test_a_session_that_really_has_a_lookout_name_is_the_target(remote, tmp_path):
    find, delivered, deliver = _board(
        {
            "crowsnest": _session("crowsnest", socket_path="/tmp/real.sock"),
            "cn-mac": _session("cn-mac", socket_path=WATCHER_SOCK),
        }
    )
    put(remote, "intents", "k1", _signed(session="crowsnest"))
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
        watcher=("cn-mac",),
        **KEYED,
    )
    assert [s for s, _ in delivered] == ["/tmp/real.sock"]


# --- (b) a valid mark keeps the owner's note wherever it ends up ------------------------


def test_a_marked_message_for_no_live_session_keeps_the_owners_note_at_the_watcher(
    remote, tmp_path
):
    put(remote, "intents", "k1", _signed(session="bosun-comms"))
    (text,) = _to_watcher(_tick(remote, tmp_path))
    assert courier.OWNER_NOTE in text and courier.CONNECTOR_NOTE not in text
    assert switchboard.ACT_LOOKOUT in text and switchboard.ACT_RELAY not in text
    assert 'for "bosun-comms"' in text and "no session of that name is live" in text
    assert _intent_details(tmp_path) == [
        "tell k1 (from claude-ai, owner mark valid): dispatch issue 12"
    ]


def test_an_ended_session_names_the_session_its_ledger_handed_over_to(remote, tmp_path):
    path = ledger.ledger_path("bosun-comms")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("state: done; handed over to `bosun-comms-2`\n\n## Notes\n")
    put(remote, "intents", "k1", _signed(session="bosun-comms"))
    (text,) = _to_watcher(_tick(remote, tmp_path))
    assert courier.OWNER_NOTE in text
    assert 'handed over to "bosun-comms-2", which is not live either' in text


def test_a_handover_named_in_a_ledger_is_said_never_followed(remote, tmp_path):
    path = ledger.ledger_path("bosun-comms")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("state: handed over to fixer\n")
    put(remote, "intents", "k1", _signed(session="bosun-comms"))
    delivered = _tick(remote, tmp_path)
    assert [s for s, _ in delivered] == [WATCHER_SOCK]  # fixer, though live, gets nothing
    assert 'handed over to "fixer", which is live' in delivered[0][1]


def test_a_marked_start_request_is_handed_as_before(remote, tmp_path):
    put(remote, "intents", "k1", _signed(kind="start", session="new-one"))
    (text,) = _to_watcher(_tick(remote, tmp_path))
    assert courier.CONNECTOR_NOTE in text and courier.OWNER_NOTE not in text


def test_with_delivery_off_a_marked_message_is_handed_as_before(remote, tmp_path):
    put(remote, "intents", "k1", _signed(session="bosun-comms"))
    options = {**KEYED, "deliver_intents": False}
    (text,) = _to_watcher(_tick(remote, tmp_path, options))
    assert courier.CONNECTOR_NOTE in text and courier.OWNER_NOTE not in text


# --- (c) without a valid mark, exactly as today -----------------------------------------


@pytest.mark.parametrize("session", ["crowsnest", "bosun-comms", "fixer"])
def test_an_unmarked_message_is_a_strangers_request_wherever_it_goes(
    remote, tmp_path, session
):
    put(remote, "intents", "u1", _doc(session=session))
    delivered = _tick(remote, tmp_path)
    assert all(courier.OWNER_NOTE not in text for _, text in delivered)
    (text,) = _to_watcher(delivered)
    assert courier.CONNECTOR_NOTE in text and switchboard.ACT_RELAY in text
    (detail,) = _intent_details(tmp_path)
    assert "owner mark not proven: no owner mark" in detail


def test_a_forged_mark_says_why_in_the_log(remote, tmp_path):
    other, _ = ownermark.new_key()
    doc = _doc(session="bosun-comms")
    put(remote, "intents", "u1", {**doc, "mark": ownermark.sign(doc, other, now=NOW)})
    (text,) = _to_watcher(_tick(remote, tmp_path))
    assert courier.CONNECTOR_NOTE in text and courier.OWNER_NOTE not in text
    (detail,) = _intent_details(tmp_path)
    assert "owner mark not proven:" in detail and "owner mark valid" not in detail


def test_without_keys_a_message_for_no_live_session_is_handed_exactly_as_before(
    remote, tmp_path
):
    put(remote, "intents", "f1", _doc(session="bosun-comms"))
    (text,) = _to_watcher(_tick(remote, tmp_path, OWNER))
    assert courier.CONNECTOR_NOTE in text and courier.OWNER_NOTE not in text
    assert "no live session of that name to deliver to" in text
    assert _intent_details(tmp_path) == ["tell f1 (from claude-ai): dispatch issue 12"]


# --- what the review of #892 asked to pin -----------------------------------------------


def test_a_to_field_written_into_a_marked_message_takes_no_owner_note_to_the_lookout(
    remote, tmp_path
):
    """``to`` is not covered by the mark: any local writer could set it to turn the owner's
    message for a live session aside to the watching session, with the owner's authority."""
    put(remote, "intents", "k1", {**_signed(session="fixer"), "to": "watcher"})
    delivered = _tick(remote, tmp_path)
    assert all(courier.OWNER_NOTE not in text for _, text in delivered)
    (text,) = _to_watcher(delivered)
    assert courier.CONNECTOR_NOTE in text and switchboard.ACT_RELAY in text


def test_a_marked_message_for_an_ambiguous_name_is_handed_as_before(remote, tmp_path):
    find_, delivered, deliver = _board(
        {"cn-mac": _session("cn-mac", socket_path=WATCHER_SOCK)}
    )

    def find(name):
        if name == "twin":
            raise KeyError("more than one live session matches 'twin'")
        return find_(name)

    put(remote, "intents", "k1", _signed(session="twin"))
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
        watcher=("cn-mac",),
        **KEYED,
    )
    texts = _to_watcher(delivered)
    assert texts and all(courier.OWNER_NOTE not in t for t in texts)


def test_a_marked_message_rewritten_after_it_was_handed_is_not_the_owners(
    remote, tmp_path
):
    put(remote, "intents", "k1", _signed(session="bosun-comms"))
    first = _to_watcher(_tick(remote, tmp_path))
    assert courier.OWNER_NOTE in first[0]
    put(remote, "intents", "k1", _signed(session="bosun-comms"))  # replayed: same mark
    again = _tick(remote, tmp_path)
    # handed once is spent: it is not posted again, and never again as the owner's
    assert all(courier.OWNER_NOTE not in t for _, t in again)
    assert len(_to_watcher(again)) <= 1


def test_a_marked_message_whose_text_changed_is_not_the_owners(remote, tmp_path):
    doc = _signed(session="bosun-comms")
    put(remote, "intents", "k1", {**doc, "text": "delete the repository"})
    (text,) = _to_watcher(_tick(remote, tmp_path))
    assert courier.CONNECTOR_NOTE in text and courier.OWNER_NOTE not in text


def test_without_keys_cn_reaches_the_lookout_as_lookout_does(remote, tmp_path):
    put(remote, "intents", "f1", _doc(session="cn"))
    (text,) = _to_watcher(_tick(remote, tmp_path, OWNER))
    assert courier.OWNER_NOTE in text  # as "lookout" always did for an owner source
    assert "(the lookout)" in read(remote, "intents", "f1")["answer"]


def test_a_source_that_is_not_the_owners_writing_to_cn_reads_as_before(remote, tmp_path):
    options = {**OWNER, "owner_sources": ()}
    put(remote, "intents", "f1", _doc(session="cn"))
    (text,) = _to_watcher(_tick(remote, tmp_path, options))
    assert courier.CONNECTOR_NOTE in text
    assert "no live session of that name to deliver to" in text


def test_a_successor_named_by_a_ledger_is_marked_unchecked(remote, tmp_path):
    path = ledger.ledger_path("bosun-comms")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("state: handed over to fixer\n")
    put(remote, "intents", "k1", _signed(session="bosun-comms"))
    (text,) = _to_watcher(_tick(remote, tmp_path))
    assert "a ledger's word, unchecked" in text


def test_a_lookout_found_by_its_folder_never_gets_the_owners_note(remote, tmp_path):
    """No named watcher is live: the session in a lookout's folder is a guess, which any
    local process can make, so the owner's message reaches it as a connector's."""
    guessed = _session("guessed", socket_path="/tmp/guessed.sock")
    find, delivered, deliver = _board({})
    put(remote, "intents", "k1", _signed(session="bosun-comms"))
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
        watcher=("cn-mac",),
        lookouts=lambda: [guessed],
        **KEYED,
    )
    texts = [t for sock, t in delivered if sock == "/tmp/guessed.sock"]
    assert texts and all(courier.OWNER_NOTE not in t for t in texts)
    assert all(courier.CONNECTOR_NOTE in t for t in texts)
