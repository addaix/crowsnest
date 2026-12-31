"""A session asking its person again for a yes they gave elsewhere is found
(crowsnest.secondyes), so a check fails before the person meets it. Invented asks only."""

from __future__ import annotations

import pytest

from crowsnest import secondyes, tools

ASKED_AGAIN = [
    "The list still needs one sentence from you, typed here.",
    "I need one typed sentence from you.",
    "It waits for his own typed yes before the last step.",
    "It needs your own yes, here or through the lookout.",
    "Waiting for 'Yes to 3' typed in this session.",
    "a relayed yes does not count here",
    "I will confirm with him first.",
]
NOT_ASKED = [
    "Go ahead whenever you like.",
    "Reply 'yes' if you want the report.",
    "Merged and deployed; nothing waits on you.",
    "Which of the two designs do you prefer?",
]


@pytest.mark.parametrize("text", ASKED_AGAIN)
def test_an_ask_for_a_second_yes_is_found(text):
    assert secondyes.is_second_yes(text)


@pytest.mark.parametrize("text", NOT_ASKED)
def test_an_ordinary_ask_is_not(text):
    assert not secondyes.is_second_yes(text)


def _told(*asks, label="worker"):
    return {"session": {"label": label}, "log": {"asks": list(asks)}}


def test_a_wording_joined_to_an_ask_counts_too():
    ask = {"id": "m:0", "text": "Bosun needs one yes from you.", "also": [ASKED_AGAIN[0]]}
    (hit,) = secondyes.second_yeses(_told(ask))
    assert hit["ask"] == "m:0" and hit["text"] == ASKED_AGAIN[0]


def test_the_scan_names_each_session_and_keeps_going_past_one_it_cannot_read():
    def told_of(session_id):
        if session_id == "bad":
            raise OSError("gone")
        return _told(
            {"id": "m:1", "text": ASKED_AGAIN[1], "last": "2026-12-31T18:35:00Z"}
        )

    got = tools.second_yeses(sessions=["a", "bad"], told_of=told_of)
    assert got["sessions"] == 2 and [f["session"] for f in got["found"]] == ["a"]
    assert got["found"][0]["name"] == "worker"
    assert got["failed"] == [{"session": "bad", "why": "gone"}]


def test_nothing_found_is_said_and_exits_zero(monkeypatch, capsys):
    from crowsnest import __main__ as cli

    monkeypatch.setattr(
        tools,
        "second_yeses",
        lambda hours: {"since_hours": hours, "sessions": 3, "found": [], "failed": []},
    )
    cli.second_yeses(hours=6)
    assert capsys.readouterr().out.strip() == "none in the last 6 h (3 sessions)"
