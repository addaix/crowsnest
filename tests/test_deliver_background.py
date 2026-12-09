"""A message reaches a session busy with a background task, and the owner learns what
became of it (#561): delivery, dead letters, pushes, the started receipt, the courier's
heartbeat in a status line, the approval policy a sender reads, and the words a person
reads for Claude Code's ``shell`` state."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from test_courier import (  # noqa: F401  (the fixtures are used by name)
    NOW,
    _accepting_home,
    _board,
    _session,
    fake_live,
    fake_recap,
    put,
    read,
    remote,
)

from crowsnest import courier, intents, switchboard, watch
from crowsnest.registry import shown_status


def _tick(remote, tmp_path, *, now=NOW, **options):
    return courier.tick(
        str(remote),
        mirror=tmp_path / "mirror",
        copy=courier.dir_copy,
        recap=fake_recap,
        live=fake_live,
        events_path=tmp_path / "events.jsonl",
        now=now,
        **options,
    )


def _msg(remote, doc_id="n1", *, session="fixer", source="console", **extra):
    put(
        remote,
        "intents",
        doc_id,
        {
            "kind": "tell",
            "session": session,
            "text": "go",
            "status": "queued",
            "source": source,
            **extra,
        },
    )


OWNER = {
    "deliver_intents": True,
    "deliver_sources": ("console", "claude-ai"),
    "owner_sources": ("claude-ai",),
}


# --------------------------------------------------------------------------------------
# Who takes a message


def test_a_session_busy_with_a_background_task_takes_a_message_as_an_idle_one_does():
    s = _session("lookout", status="shell")
    assert switchboard.deliverable(s) == ""
    busy = _session("w", status="busy")
    assert "busy" in switchboard.deliverable(busy)
    assert switchboard.deliverable(busy, busy_ok=True) == ""
    waiting = _session("w", status="waiting")
    assert switchboard.deliverable(waiting, busy_ok=True)  # never: its person is asked


def test_the_courier_delivers_at_once_to_a_lookout_with_its_watch_running(
    remote, tmp_path
):
    _msg(remote, session="cn")
    find, sent, deliver = _board({"cn": _session("cn", status="shell")})
    moved = _tick(remote, tmp_path, deliver_intents=True, find=find, deliver=deliver)
    assert moved["delivered"] == 1 and len(sent) == 1
    got = read(remote, "intents", "n1")
    assert got["delivery"] == "delivered" and got["delivered_to"] == "id-cn"
    assert "shell" not in got["answer"]


def test_a_hop_to_another_machine_still_asks_with_busy_ok_for_an_older_far_side():
    # TAKES and WORKING both name shell: a far side older than #561 refuses it unasked.
    assert "shell" in switchboard.TAKES and "shell" in switchboard.WORKING


def test_the_owners_message_goes_between_a_busy_sessions_tool_calls(remote, tmp_path):
    _msg(remote, source="claude-ai")
    find, sent, deliver = _board({"fixer": _session("fixer", status="busy")})
    moved = _tick(remote, tmp_path, find=find, deliver=deliver, **OWNER)
    assert moved["delivered"] == 1 and len(sent) == 1
    assert courier.OWNER_NOTE in sent[0][1]  # the owner's note, never a brief to weigh


def test_anyone_elses_message_still_waits_for_a_busy_session(remote, tmp_path):
    _msg(remote)  # console: delivered, but not one of the owner's sources here
    find, sent, deliver = _board({"fixer": _session("fixer", status="busy")})
    moved = _tick(remote, tmp_path, find=find, deliver=deliver, **OWNER)
    assert moved["held"] == 1 and sent == []
    assert read(remote, "intents", "n1")["answer"].startswith(
        "held for fixer, which is busy"
    )


def test_the_owners_message_held_past_the_hold_is_a_dead_letter_never_demoted(
    remote, tmp_path
):
    _msg(remote, source="claude-ai")
    find, sent, deliver = _board(
        {
            "fixer": _session("fixer", status="waiting"),
            "cn": _session("cn", socket_path="/tmp/cc-socks/9.sock"),
        }
    )
    for now in (NOW, NOW + timedelta(minutes=61)):
        _tick(
            remote,
            tmp_path,
            now=now,
            find=find,
            deliver=deliver,
            watcher=("cn",),
            **OWNER,
        )
        if now == NOW:
            assert read(remote, "intents", "n1")["delivery"] == "pending"
    got = read(remote, "intents", "n1")
    assert sent == []  # not handed to the watching session as a request to weigh
    assert got["status"] == "failed" and got["delivery"] == courier.UNDELIVERED
    assert got["answer"].startswith("not delivered: fixer stayed waiting")


def test_no_watching_session_taking_it_is_a_dead_letter_not_handed(remote, tmp_path):
    _msg(remote, session="ghost")
    find, sent, deliver = _board({})
    _tick(
        remote,
        tmp_path,
        deliver_intents=True,
        find=find,
        deliver=deliver,
        watcher=("cn",),
        hold=timedelta(0),
    )
    got = read(remote, "intents", "n1")
    assert got["status"] == "failed" and got["delivery"] == courier.UNDELIVERED
    assert got["answer"].startswith("not delivered: no watching session took it")


# --------------------------------------------------------------------------------------
# Pushes: one when stuck, one when dead


def _pushes():
    got = []

    def announce(title, body, *, link=""):
        got.append((title, body))
        return True

    return got, announce


def test_a_message_stuck_for_five_minutes_is_pushed_once(remote, tmp_path):
    _msg(
        remote,
        status="handed",
        delivery="pending",
        held_since=(NOW - timedelta(minutes=6)).isoformat(),
    )
    find, _sent, deliver = _board({"fixer": _session("fixer", status="busy")})
    pushed, announce = _pushes()
    for _ in range(2):
        _tick(
            remote,
            tmp_path,
            deliver_intents=True,
            find=find,
            deliver=deliver,
            announce=announce,
        )
    assert pushed == [("A message is still waiting", courier.STUCK_BODY)]


def test_a_message_held_for_a_minute_is_not_pushed(remote, tmp_path):
    _msg(remote)
    find, _sent, deliver = _board({"fixer": _session("fixer", status="busy")})
    pushed, announce = _pushes()
    _tick(
        remote,
        tmp_path,
        deliver_intents=True,
        find=find,
        deliver=deliver,
        announce=announce,
    )
    assert pushed == []


def test_a_dead_letter_is_pushed_once(remote, tmp_path):
    _msg(remote, session="ghost")
    find, _sent, deliver = _board({})
    pushed, announce = _pushes()
    for _ in range(2):
        _tick(
            remote,
            tmp_path,
            deliver_intents=True,
            find=find,
            deliver=deliver,
            watcher=("cn",),
            hold=timedelta(0),
            announce=announce,
        )
    assert pushed == [("A message was not delivered", courier.STUCK_BODY)]


# --------------------------------------------------------------------------------------
# The started receipt


def test_a_delivered_message_reads_started_once_its_session_takes_it_up(remote, tmp_path):
    _msg(remote)
    fixer = _session("fixer")
    by_name, _sent, deliver = _board({"fixer": fixer})

    def find(name):  # the courier's own finds a session by its id too
        return fixer if name == fixer.session_id else by_name(name)

    _tick(remote, tmp_path, deliver_intents=True, find=find, deliver=deliver)
    asked = []

    def started(session, intent):
        asked.append((session.name, intent))
        return len(asked) > 1  # not yet on the first look

    later = NOW + timedelta(minutes=1)
    for _ in range(3):
        _tick(
            remote,
            tmp_path,
            now=later,
            deliver_intents=True,
            find=find,
            deliver=deliver,
            started=started,
        )
    got = read(remote, "intents", "n1")
    assert asked == [("fixer", "n1"), ("fixer", "n1")]  # no more once seen
    assert got["started_at"] == "2026-02-01T12:01:00Z"
    assert got["answer"].endswith("; it started on it at 12:01 UTC; no answer yet")
    assert got["status"] == "handed"


def test_started_in_transcript_looks_for_the_intent_in_the_transcripts_end(tmp_path):
    path = tmp_path / "t.jsonl"
    import json

    def rec(**r):
        return json.dumps(r) + "\n"

    # the inbox's own records, a tool's result and the session's words do not count
    path.write_text(
        rec(type="queue-operation", operation="enqueue", content="intent answer n42")
        + rec(
            type="user",
            message={
                "role": "user",
                "content": [{"type": "tool_result", "content": "intent answer n42"}],
            },
        )
        + rec(type="assistant", message={"content": [{"type": "text", "text": "n42"}]})
    )
    session = _session("w")
    assert not courier.started_in_transcript(session, "n42")  # its own path: absent
    from dataclasses import replace

    there = replace(session, transcript=str(path))
    assert not courier.started_in_transcript(there, "n42")  # arrived, not taken up
    with path.open("a") as fh:  # fed in between two tool calls
        fh.write(
            rec(
                type="attachment",
                attachment={
                    "type": "queued_command",
                    "prompt": "msg ... intent answer n42",
                },
            )
        )
    assert courier.started_in_transcript(there, "n42")
    assert not courier.started_in_transcript(there, "n43")
    path.write_text(rec(type="user", message={"role": "user", "content": "n43 here"}))
    assert courier.started_in_transcript(there, "n43")  # a turn it started


def test_a_message_delivered_long_ago_is_not_looked_for(remote, tmp_path):
    _msg(
        remote,
        status="handed",
        delivery="delivered",
        delivered_to="id-fixer",
        delivered_at=(NOW - timedelta(hours=2)).isoformat(),
        answer="delivered to fixer at 10:00 UTC; no answer yet",
    )
    find, _sent, deliver = _board({"fixer": _session("fixer")})
    asked = []
    _tick(
        remote,
        tmp_path,
        deliver_intents=True,
        find=find,
        deliver=deliver,
        started=lambda s, i: asked.append(i) or True,
    )
    assert asked == []


# --------------------------------------------------------------------------------------
# What a sender is told


def _heartbeat(root: Path, at: str) -> None:
    (root / "console").mkdir(parents=True, exist_ok=True)
    (root / "console" / "heartbeat.json").write_text(json.dumps({"at": at}))


def test_a_waiting_message_says_when_the_courier_last_ran_once_it_is_late(tmp_path):
    root = tmp_path / "store"
    put(
        root, "intents", "20261209T081658Z-959bdd71", {"kind": "tell", "status": "queued"}
    )
    got = intents.status("20261209T081658Z-959bdd71", store=root, now=NOW)
    assert got["answer"] == intents.WAITING["queued"]  # no heartbeat: nothing to say
    _heartbeat(root, "2026-02-01T11:59:00Z")
    got = intents.status("20261209T081658Z-959bdd71", store=root, now=NOW)
    assert got["answer"] == intents.WAITING["queued"]  # on time: nothing added
    _heartbeat(root, "2026-02-01T11:40:00Z")
    got = intents.status("20261209T081658Z-959bdd71", store=root, now=NOW)
    assert "the courier last ran at 11:40 UTC, 20 min ago" in got["answer"]


def test_a_settled_message_says_nothing_about_the_courier(tmp_path):
    root = tmp_path / "store"
    put(
        root,
        "intents",
        "20261209T081658Z-959bdd71",
        {
            "kind": "tell",
            "status": "handed",
            "delivery": "delivered",
            "answer": "delivered",
        },
    )
    got = intents.status("20261209T081658Z-959bdd71", store=root, now=NOW)
    assert got["answer"] == "delivered"


def test_the_courier_publishes_which_sources_wait_for_a_tap(remote, tmp_path):
    _tick(remote, tmp_path)
    assert intents.approvals_in_force(remote) == ()
    _tick(remote, tmp_path, approve_sources=("claude-ai",))
    assert intents.approvals_in_force(remote) == ("claude-ai",)


def test_a_sender_says_waiting_for_approval_only_when_the_courier_holds_that_source(
    tmp_path, monkeypatch
):
    from crowsnest import __main__ as cli

    store = tmp_path / "store"
    monkeypatch.setenv("CROWSNEST_CONFIG", str(tmp_path / "none.toml"))
    # A hub with no list of its own and nothing published: no approval is claimed.
    assert cli._held_here("claude-ai", str(store)) is False
    (store / "console").mkdir(parents=True)
    limits = store / "console" / "limits.json"
    limits.write_text(json.dumps({"limits": {}, "approve_sources": []}))
    assert cli._held_here("claude-ai", str(store)) is False
    limits.write_text(json.dumps({"limits": {}, "approve_sources": ["claude-ai"]}))
    assert cli._held_here("claude-ai", str(store)) is True


# --------------------------------------------------------------------------------------
# The words a person reads


def test_shell_is_never_what_a_person_reads():
    assert shown_status("shell") == "busy with a background task"
    assert len(shown_status("shell", short=True)) <= 8
    event = {"at": "2026-09-28T14:12:00+00:00", "kind": "shell", "name": "x"}
    assert "shell" not in watch.line(event)
    assert "shell" not in watch.line(event, plain=True)
    assert shown_status("busy") == "busy"


def test_stuck_pushes_are_the_persons_own_and_one_per_kind(remote, tmp_path):
    long_ago = (NOW - timedelta(minutes=6)).isoformat()
    for n in ("n1", "n2"):
        _msg(remote, n, status="handed", delivery="pending", held_since=long_ago)
    _msg(
        remote,
        "n3",
        source="fixer-bot",
        status="handed",
        delivery="pending",
        held_since=long_ago,
    )
    find, _sent, deliver = _board({"fixer": _session("fixer", status="waiting")})
    pushed, announce = _pushes()
    for _ in range(2):
        _tick(
            remote,
            tmp_path,
            deliver_intents=True,
            deliver_sources=("console", "fixer-bot"),
            find=find,
            deliver=deliver,
            announce=announce,
        )
    assert pushed == [("2 messages are still waiting", courier.STUCK_BODY)]


def test_a_push_that_did_not_go_is_tried_again(remote, tmp_path):
    _msg(
        remote,
        status="handed",
        delivery="pending",
        held_since=(NOW - timedelta(minutes=6)).isoformat(),
    )
    find, _sent, deliver = _board({"fixer": _session("fixer", status="waiting")})
    tries = []

    def announce(title, body, *, link=""):
        tries.append(title)
        return len(tries) > 1  # the first push fails

    for _ in range(3):
        _tick(
            remote,
            tmp_path,
            deliver_intents=True,
            find=find,
            deliver=deliver,
            announce=announce,
        )
    assert tries == ["A message is still waiting"] * 2


def test_a_receipt_never_overwrites_an_answer_given_in_the_same_tick(remote, tmp_path):
    _msg(
        remote,
        status="handed",
        delivery="delivered",
        delivered_to=_session("fixer").session_id,
        delivered_at=(NOW - timedelta(minutes=1)).isoformat(),
        answer="delivered to fixer; no answer yet",
    )
    fixer = _session("fixer")
    by_name, _sent, deliver = _board({"fixer": fixer})

    def find(name, **kw):
        return fixer if name == fixer.session_id else by_name(name, **kw)

    def started(session, intent):
        # the session answers while the courier looks (courier.answer writes the mirror)
        courier.answer(intent, "done: fixed", mirror=tmp_path / "mirror")
        return True

    _tick(
        remote,
        tmp_path,
        deliver_intents=True,
        find=find,
        deliver=deliver,
        started=started,
    )
    doc = json.loads((tmp_path / "mirror" / "intents" / "n1.json").read_text())
    assert doc["status"] == "done" and "fixed" in doc["answer"]
    assert "started_at" not in doc
