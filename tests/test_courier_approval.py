"""A voice message held for the owner's tap on the page (crowsnest#137), end to end through
the courier's tick against a store in a directory.

The connector's ``tell`` is held (``delivery: approval``) and announced once without its
text; only a ``console`` document of kind ``approve`` that repeats the held session and
text delivers it, as if typed on the page. Everything else (a decline, an expiry, a forged
or stale tap, a document that carries its own ``approved`` state) sends nothing.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

from datetime import timedelta

import pytest
from test_courier import (  # noqa: F401  (the fixtures are used by name)
    NOW,
    _accepting_home,
    _board,
    _session,
    _tell,
    events,
    put,
    read,
    remote,
    run,
)

from crowsnest import courier, intents
from crowsnest.config import courier_settings

HELD = {"approve_sources": ("claude-ai",)}


def _tap(remote, doc_id, target, kind="approve", **fields):
    doc = {
        "kind": kind,
        "of": target,
        "session": "fixer",
        "home": "",
        "text": "ship it",
        "status": "queued",
        "source": "console",
    }
    put(remote, "intents", doc_id, {**doc, **fields})


def _pushes():
    sent = []

    def announce(title, body):
        sent.append((title, body))
        return True

    return sent, announce


def _hold(remote, tmp_path, *, doc_id="v1", text="ship it", **options):
    _tell(remote, doc_id, source="claude-ai", text=text)
    sent, announce = _pushes()
    board = _board({"fixer": _session("fixer")})
    find, delivered, deliver = board
    moved = run(
        remote, tmp_path, find=find, deliver=deliver, announce=announce, **HELD, **options
    )
    return moved, sent, delivered


def test_a_connector_tell_is_held_and_announced_without_its_text(remote, tmp_path):
    moved, pushed, delivered = _hold(remote, tmp_path, text="rm -rf the thing")
    got = read(remote, "intents", "v1")
    assert delivered == [] and moved["awaiting"] == 1
    assert got["status"] == "handed" and got["delivery"] == "approval"
    assert got["approval"]["state"] == "pending"
    assert got["approval"]["expires_at"] == "2026-02-02T00:00:00Z"
    assert "waiting for your yes" in got["answer"] and "00:00 UTC" in got["answer"]
    assert len(pushed) == 1 and pushed[0][0] == courier.APPROVAL_TITLE
    assert "fixer" in pushed[0][1] and "rm -rf" not in " ".join(pushed[0])
    assert events(tmp_path) == []  # the watching session is not woken either
    assert intents.status("v1", store=remote)["status"] == "handed"
    (row,) = intents.held(store=remote)
    assert row["id"] == "v1" and row["text"] == "rm -rf the thing"
    assert set(row) == set(intents.HELD_FIELDS)


def test_a_second_tick_does_not_announce_again(remote, tmp_path):
    _hold(remote, tmp_path)
    sent, announce = _pushes()
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    run(remote, tmp_path, find=find, deliver=deliver, announce=announce, **HELD)
    assert sent == [] and delivered == []


def test_a_failed_push_is_retried_next_tick_and_the_page_still_has_it(remote, tmp_path):
    _tell(remote, "v1", source="claude-ai")
    calls = []
    run(remote, tmp_path, announce=lambda t, b: calls.append(1) or False, **HELD)
    run(remote, tmp_path, announce=lambda t, b: calls.append(1) or True, **HELD)
    run(remote, tmp_path, announce=lambda t, b: calls.append(1) or True, **HELD)
    assert len(calls) == 2 and read(remote, "intents", "v1")["delivery"] == "approval"


def test_approve_delivers_as_typed_on_the_page(remote, tmp_path):
    _hold(remote, tmp_path)
    _tap(remote, "tap1", "v1")
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    moved = run(remote, tmp_path, find=find, deliver=deliver, **HELD)
    assert moved["delivered"] == 1 and len(delivered) == 1
    text = delivered[0][1]
    assert "ship it" in text and courier.CONSOLE_NOTE in text
    assert text.splitlines()[1].startswith("From the crowsnest console, through")
    got = read(remote, "intents", "v1")
    assert got["delivery"] == "delivered" and got["approval"]["state"] == "approved"
    assert "delivered to fixer" in got["answer"]
    assert read(remote, "intents", "tap1")["status"] == "done"
    assert intents.held(store=remote) == []
    # and never twice
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    run(remote, tmp_path, find=find, deliver=deliver, **HELD)
    assert delivered == []


def test_approve_works_without_deliver_intents_and_for_a_busy_session_it_holds(
    remote, tmp_path
):
    _hold(remote, tmp_path)
    _tap(remote, "tap1", "v1")
    find, delivered, deliver = _board({"fixer": _session("fixer", status="busy")})
    moved = run(remote, tmp_path, find=find, deliver=deliver, **HELD)
    assert delivered == [] and moved["held"] == 1
    assert read(remote, "intents", "v1")["delivery"] == "pending"
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    run(remote, tmp_path, find=find, deliver=deliver, **HELD)
    assert len(delivered) == 1 and "ship it" in delivered[0][1]


def test_decline_sends_nothing(remote, tmp_path):
    _hold(remote, tmp_path)
    _tap(remote, "tap1", "v1", kind="decline")
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    run(remote, tmp_path, find=find, deliver=deliver, **HELD)
    got = read(remote, "intents", "v1")
    assert delivered == [] and got["status"] == "failed" and got["delivery"] == "declined"
    assert "declined" in got["answer"] and got["approval"]["state"] == "declined"
    # a later approve cannot undo it
    _tap(remote, "tap2", "v1")
    run(remote, tmp_path, find=find, deliver=deliver, **HELD)
    assert delivered == [] and read(remote, "intents", "tap2")["status"] == "failed"


@pytest.mark.parametrize(
    "fields",
    [
        {"text": "ship it, and also push to main"},  # not the text that was held
        {"session": "someone-else"},
        {"source": "claude-ai"},  # not from the page
        {"source": ""},
        {"of": "no-such-intent"},
        {"of": "../x"},
    ],
)
def test_a_forged_or_stale_tap_delivers_nothing(remote, tmp_path, fields):
    _hold(remote, tmp_path)
    _tap(remote, "tap1", "v1", **fields)
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    run(remote, tmp_path, find=find, deliver=deliver, **HELD)
    assert delivered == []
    assert read(remote, "intents", "tap1")["status"] == "failed"
    assert read(remote, "intents", "v1")["approval"]["state"] == "pending"


def test_a_document_cannot_carry_its_own_approval_in(remote, tmp_path):
    _tell(
        remote,
        "sly",
        source="claude-ai",
        status="handed",
        delivery="approval",
        approval={"state": "approved", "expires_at": "2026-02-02T00:00:00Z"},
    )
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    run(remote, tmp_path, find=find, deliver=deliver, deliver_intents=True, **HELD)
    assert delivered == []


def test_an_undecided_hold_expires_and_a_late_tap_is_refused(remote, tmp_path):
    _hold(remote, tmp_path)
    later = NOW + timedelta(hours=13)
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    _tap(remote, "tap1", "v1")
    courier.tick(
        str(remote),
        mirror=tmp_path / "mirror",
        copy=courier.dir_copy,
        recap=lambda *a, **k: {},
        live=lambda **k: {"sessions": []},
        events_path=tmp_path / "events.jsonl",
        now=later,
        find=find,
        deliver=deliver,
        **HELD,
    )
    got = read(remote, "intents", "v1")
    assert delivered == [] and got["delivery"] == "expired" and got["status"] == "failed"
    assert "not approved in time" in got["answer"]


def test_an_ask_with_no_text_and_a_start_skip_the_hold(remote, tmp_path):
    put(
        remote,
        "intents",
        "status",
        {
            "kind": "ask",
            "session": "fixer",
            "text": "",
            "status": "queued",
            "source": "claude-ai",
        },
    )
    put(
        remote,
        "intents",
        "go",
        {
            "kind": "start",
            "session": "x",
            "text": "do",
            "status": "queued",
            "source": "claude-ai",
        },
    )
    moved = run(remote, tmp_path, **HELD)
    assert moved["handed"] == 2 and "awaiting" not in moved


def test_a_source_not_listed_and_the_page_own_intents_are_unchanged(remote, tmp_path):
    _tell(remote, "page", source="console")
    _tell(remote, "other", source="slack")
    moved = run(remote, tmp_path, **HELD)
    assert moved["handed"] == 2 and "awaiting" not in moved


def test_approval_wins_over_deliver_sources_and_the_watcher(remote, tmp_path):
    _tell(remote, "v1", source="claude-ai")
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    moved = run(
        remote,
        tmp_path,
        find=find,
        deliver=deliver,
        deliver_intents=True,
        deliver_sources=("console", "claude-ai"),
        watcher=("cn",),
        **HELD,
    )
    assert delivered == [] and moved["awaiting"] == 1 and events(tmp_path) == []


def test_the_courier_table_reads_the_approval_keys(tmp_path):
    config = tmp_path / "c.toml"
    config.write_text(
        "[courier]\napprove_sources = ['claude-ai']\napprove_hours = 6\n"
        "approve_url = ' https://example.com/crowsnest/ '\n"
    )
    got = courier_settings(path=config)
    assert got.approve_sources == ("claude-ai",) and got.approve_hours == 6
    assert got.approve_url == "https://example.com/crowsnest/"
    config.write_text("[courier]\napprove_sources = ['Bad Name']\n")
    with pytest.raises(ValueError, match="approve_sources"):
        courier_settings(path=config)


def test_tools_courier_pushes_to_the_guard_url_with_the_page_link(
    remote, tmp_path, monkeypatch
):
    from crowsnest import guard, tools

    config = tmp_path / "c.toml"
    config.write_text(
        f"[courier]\nremote = '{remote}'\napprove_sources = ['claude-ai']\n"
        "approve_url = 'https://example.com/crowsnest/all/'\n"
        "[guard]\nnotify = 'https://ntfy.example.com/topic'\n"
    )
    seen = []
    monkeypatch.setattr(
        guard,
        "notify",
        lambda url, title, body, **kw: seen.append((url, title, kw)) or True,
    )
    _tell(remote, "v1", source="claude-ai")
    tools.courier(
        config=config,
        mirror=tmp_path / "mirror",
        copy=courier.dir_copy,
        events_path=tmp_path / "events.jsonl",
    )
    assert seen == [
        (
            "https://ntfy.example.com/topic",
            courier.APPROVAL_TITLE,
            {"click": "https://example.com/crowsnest/all/#approvals"},
        )
    ]


def test_notify_sends_the_click_header(monkeypatch):
    from crowsnest import guard

    got = {}

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(req, timeout):
        got["headers"] = dict(req.header_items())
        return Reply()

    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    assert guard.notify("https://ntfy.example.com/t", "T", "b", click="https://x/y")
    assert got["headers"]["Click"] == "https://x/y" and got["headers"]["Title"] == "T"


def test_the_cli_lists_held_intents_newest_first(remote, tmp_path, capsys):
    from crowsnest.__main__ import intent_held

    assert intent_held(store=str(remote)) == "no held intents"
    _hold(remote, tmp_path, text="first\nline " + "x" * 200)
    line = intent_held(store=str(remote))
    assert line.startswith(
        "v1  12:00 UTC  to fixer  (tell, from claude-ai): first line x"
    )
    assert len(line.split(": ", 1)[1]) == 100
    import json

    (row,) = json.loads(intent_held(store=str(remote), json=True))
    assert row["id"] == "v1"
