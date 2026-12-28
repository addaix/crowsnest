"""The canary's cases: each message checked for where it landed and as whose words.

The owner's rule is one yes: a message from claude.ai, signed with the owner's mark, is
taken as theirs wherever its name sends it, and a message without the mark is weighed and
confirmed by the session that gets it (a second yes, the protection). The courier now keeps
the note it delivered under on the intent (``delivered_as``) and ``intent status`` shows it,
so the canary can count the second yeses. Every session here is invented.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import pytest
from test_courier import (  # noqa: F401  (the fixtures are used by name)
    NOW,
    _accepting_home,
    _board,
    _session,
    fake_live,
    fake_recap,
    read,
    remote,
)
from test_owner_mark_kept import KEYED, PRIVATE, WATCHER_SOCK, _doc, _signed, put

pytest.importorskip("cryptography")

from crowsnest import canary, courier, guard, intents, switchboard, tools


def _tick(remote, tmp_path, *, board=None, now=NOW):
    find, delivered, deliver = _board(
        board
        or {
            "sink": _session("sink"),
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
        now=now,
        find=find,
        deliver=deliver,
        watcher=("cn-mac",),
        **KEYED,
    )
    return delivered


# --- the courier keeps the note it delivered under ---------------------------------------


@pytest.mark.parametrize(
    "session, signed, delivery, as_",
    [
        ("sink", True, "delivered", "owner"),
        ("crowsnest", True, "delivered", "owner"),  # a lookout's name: to the lookout
        ("nobody-has-this", True, "watcher", "owner"),
        ("sink", False, "watcher", "connector"),  # no mark: weighed, never the owner's
        ("nobody-has-this", False, "watcher", "connector"),
    ],
)
def test_the_courier_keeps_where_and_as_whose_words_it_delivered(
    remote, tmp_path, session, signed, delivery, as_
):
    doc = _signed(session=session) if signed else _doc(session=session)
    put(remote, "intents", "k1", doc)
    _tick(remote, tmp_path)
    got = intents.status("k1", store=remote)
    assert (got["delivery"], got["as"]) == (delivery, as_)
    assert read(remote, "intents", "k1")["delivered_as"] == as_


def test_a_message_not_yet_delivered_says_nothing_of_how(remote, tmp_path):
    put(remote, "intents", "k1", _doc(session="sink"))
    assert set(intents.status("k1", store=remote)) == {"id", "status", "answer"}


def test_a_note_word_the_status_does_not_know_is_not_shown(remote):
    put(
        remote,
        "intents",
        "k1",
        _doc(status="handed", delivery="delivered", delivered_as="<b>yours</b>"),
    )
    got = intents.status("k1", store=remote)
    assert got["delivery"] == "delivered" and "as" not in got


def test_the_status_knows_every_note_word_the_switchboard_writes():
    assert set(intents._NOTE_WORDS) == set(switchboard.NOTE_KINDS.values())
    assert intents._DELIVERED_BY == (courier.POSTED, courier.WATCHER)


# --- the canary, end to end through the store and the courier ----------------------------


def _path(remote, tmp_path):
    """``(send, unsigned, status)`` as the gate would run them on this store: ``intent put``
    with the mark the connector makes, a courier tick, ``intent status --json``."""

    def put_as_gate(signed):
        def send(session, text):
            mark = (
                intents.mark(
                    "tell", session, text, source="claude-ai", private=PRIVATE, now=NOW
                )
                if signed
                else None
            )
            got = intents.put(
                "tell",
                session,
                text,
                store=remote,
                source="claude-ai",
                mark=mark,
                now=NOW,
            )
            _tick(remote, tmp_path)
            return got["id"]

        return send

    def status(intent):
        return json.dumps(intents.status(intent, store=remote, now=NOW))

    return put_as_gate(True), put_as_gate(False), status


def test_every_case_passes_on_a_path_that_keeps_one_yes(remote, tmp_path):
    send, unsigned, status = _path(remote, tmp_path)
    got = canary.run_cases(
        ["wrong-name", "gone", "ended", "unmarked"],
        session="sink",
        send=send,
        unsigned=unsigned,
        status=status,
        ended="fixer-old",
        wait=0,
        sleep=lambda s: None,
    )
    assert [(r["case"], r["ok"], r["yeses"]) for r in got] == [
        ("wrong-name", True, 0),
        ("gone", True, 0),
        ("ended", True, 0),
        ("unmarked", True, 1),  # the control: the second yes is the protection
    ]


def test_a_signed_message_that_lands_as_a_connectors_fails_and_counts_a_second_yes(
    remote, tmp_path
):
    _, unsigned, status = _path(remote, tmp_path)
    # a regression: the signed sender loses its mark on the way
    (got,) = canary.run_cases(
        ["gone"],
        session="sink",
        send=unsigned,
        unsigned=unsigned,
        status=status,
        wait=0,
        sleep=lambda s: None,
    )
    assert (got["ok"], got["stage"], got["yeses"]) == (False, "landed", 1)
    assert "a connector's request" in got["detail"]


def test_an_unmarked_message_taken_as_the_owners_fails_the_control(remote, tmp_path):
    send, _, status = _path(remote, tmp_path)
    # a regression the other way: what carries no mark must never pass as the owner's
    (got,) = canary.run_cases(
        ["unmarked"],
        session="sink",
        send=send,
        unsigned=send,
        status=status,
        wait=0,
        sleep=lambda s: None,
    )
    assert (got["ok"], got["stage"]) == (False, "landed")


def test_the_direct_case_waits_for_the_word(remote, tmp_path):
    send, _, status = _path(remote, tmp_path)

    def answering(intent):
        doc = json.loads(status(intent))
        if doc["status"] == "handed":
            word = (
                read(remote, "intents", intent)["text"]
                .split("single word ")[1]
                .split()[0]
            )
            courier.answer(intent, word, mirror=tmp_path / "mirror")
            _tick(remote, tmp_path)  # the next tick carries the answer to the store
        return status(intent)

    (got,) = canary.run_cases(
        ["direct"],
        session="sink",
        send=send,
        status=answering,
        wait=5,
        sleep=lambda s: None,
    )
    assert (got["ok"], got["delivery"], got["as"], got["yeses"]) == (
        True,
        "delivered",
        "owner",
        0,
    )


def test_a_case_that_cannot_run_here_raises_before_anything_is_sent():
    sent = []
    with pytest.raises(ValueError, match="ended"):
        canary.run_cases(
            ["gone", "ended"], session="s", send=lambda *a: sent.append(a), status=str
        )
    with pytest.raises(ValueError, match="without the mark"):
        canary.run_cases(["unmarked"], session="s", send=str, status=str)
    with pytest.raises(ValueError, match="no canary case"):
        canary.run_cases(["sideways"], session="s", send=str, status=str)
    assert sent == []


def test_a_held_message_is_a_second_yes(remote):
    said = iter(['{"status": "handed", "answer": "waiting for your yes: open the page"}'])
    (got,) = canary.run_cases(
        ["gone"],
        session="s",
        send=lambda s, t: "i1",
        status=lambda i: next(said),
        sleep=lambda s: None,
    )
    assert (got["stage"], got["yeses"]) == ("held", 1)


def test_a_gate_that_shows_no_delivery_cannot_pass_a_case():
    (got,) = canary.run_cases(
        ["gone"],
        session="s",
        send=lambda s, t: "i1",
        status=lambda i: "done: canary-1",
        sleep=lambda s: None,
    )
    assert (got["ok"], got["stage"]) == (False, "landed")
    assert "--json" in got["detail"]


# --- the gate runner: signed as the connector signs, and --json with a fallback ---------


def test_the_gate_runner_signs_as_the_connector_does(remote, tmp_path):
    import shlex
    import subprocess

    def run(argv, **kw):
        # the gate's message_session rule: `intent put tell --source claude-ai` + the request
        words = shlex.split(argv[argv.index("--request") + 1])
        mark = words[words.index("--mark") + 1]
        text = words[words.index("--text") + 1]
        got = intents.put(
            "tell", words[5], text, store=remote, source="claude-ai", mark=mark, now=NOW
        )
        return subprocess.CompletedProcess(argv, 0, got["id"] + "\n", "")

    send, _ = canary.gate_runner(profile="claude-ai", private=PRIVATE, run=run)
    intent = send("nobody-has-this", "say ok")
    _tick(remote, tmp_path, now=datetime.now(timezone.utc))  # signed now, by the clock
    assert intents.status(intent, store=remote)["as"] == "owner"


def test_the_status_falls_back_to_the_plain_line_once_the_gate_refuses_json():
    import subprocess

    calls = []

    def run(argv, **kw):
        calls.append(argv)
        request = argv[argv.index("--request") + 1]
        if "--json" in request:
            return subprocess.CompletedProcess(argv, 1, "", "hatchway: refused: --json")
        return subprocess.CompletedProcess(argv, 0, "queued: queued\n", "")

    _, status = canary.gate_runner(profile="p", run=run)
    assert status("i1") == "queued: queued"
    assert status("i1") == "queued: queued"
    assert len(calls) == 3  # one refused --json, then the plain line each time


# --- a failure reaches the lookout ------------------------------------------------------


def test_a_failure_is_told_to_the_first_watcher_that_takes_it(monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "notify", lambda *a, **kw: True)
    config = tmp_path / "config.toml"
    config.write_text('[courier]\nwatcher = ["cn-gone", "cn-mac"]\n', encoding="utf-8")
    told = []

    def teller(name, text, **kw):
        if name == "cn-gone":
            raise switchboard.Refused("no such session")
        told.append((name, text, kw["sender"]))

    said = iter(
        ['{"status": "handed", "answer": "x", "delivery": "watcher", "as": "connector"}']
    )
    got = tools.canary(
        "s",
        profile="p",
        cases=["gone"],
        config=config,
        notify="",
        runner=(lambda s, t: "i1", lambda i: next(said)),
        teller=teller,
        wait=0,
    )
    assert not got["ok"] and got["told"] == "cn-mac" and got["yeses"] == 1
    assert told[0][0] == "cn-mac" and "Canary failed: landed" in told[0][1]


def test_a_pass_tells_no_one(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[courier]\nwatcher = ["cn-mac"]\n', encoding="utf-8")
    said = iter(
        ['{"status": "handed", "answer": "x", "delivery": "watcher", "as": "owner"}']
    )
    got = tools.canary(
        "s",
        profile="p",
        cases=["gone"],
        config=config,
        notify="",
        runner=(lambda s, t: "i1", lambda i: next(said)),
        teller=lambda *a, **kw: pytest.fail("told"),
        wait=0,
    )
    assert got["ok"] and got["yeses"] == 0 and not got["told"]


def test_a_signed_case_without_the_key_is_refused_before_sending(tmp_path):
    with pytest.raises(ValueError, match="key-file"):
        tools.canary("s", profile="p", cases=["gone"], config=tmp_path / "none.toml")


# --- a carried word never speaks for a delivery that did not make it (review of #895) ----


@pytest.mark.parametrize("session", ["sink", "nobody-has-this"])
def test_a_delivered_as_written_into_the_document_never_survives_the_courier(
    remote, tmp_path, session
):
    # a local writer puts `owner` on an unmarked message: the courier says what it did
    put(remote, "intents", "k1", _doc(session=session, delivered_as="owner"))
    _tick(remote, tmp_path)
    assert intents.status("k1", store=remote)["as"] == "connector"


def test_a_message_held_for_a_waiting_session_shows_no_note_though_one_was_written(
    remote, tmp_path
):
    put(remote, "intents", "k1", _signed(session="sink") | {"delivered_as": "owner"})
    _tick(
        remote,
        tmp_path,
        board={
            "sink": _session("sink", status="waiting"),
            "cn-mac": _session("cn-mac", socket_path=WATCHER_SOCK),
        },
    )
    doc = read(remote, "intents", "k1")
    assert "delivered_as" not in doc
    assert "as" not in intents.status("k1", store=remote)


def test_a_failed_document_shows_no_delivery_whatever_it_holds(remote):
    put(
        remote,
        "intents",
        "k1",
        _doc(status="failed", delivery="delivered", delivered_as="owner"),
    )
    assert set(intents.status("k1", store=remote)) == {"id", "status", "answer"}


def test_a_gate_call_that_fails_for_another_reason_keeps_asking_for_json():
    import subprocess

    answers = iter(
        [
            (255, "ssh: connect to host box: timed out"),
            (255, "ssh: connect to host box port 22: Connection refused"),
            (0, '{"status": "queued"}'),
        ]
    )

    def run(argv, **kw):
        code, said = next(answers)
        return subprocess.CompletedProcess(argv, code, said if code == 0 else "", said)

    _, status = canary.gate_runner(profile="p", run=run)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            status("i1")
    assert status("i1") == '{"status": "queued"}'


def test_a_failed_status_is_failed_even_when_its_answer_speaks_of_a_yes():
    said = iter(['{"status": "failed", "answer": "refused: was waiting for your yes"}'])
    (got,) = canary.run_cases(
        ["gone"],
        session="s",
        send=lambda s, t: "i1",
        status=lambda i: next(said),
        sleep=lambda s: None,
    )
    assert got["stage"] == "failed"


def test_a_busy_case_never_hides_a_real_failure_after_it(tmp_path):
    from crowsnest.intents import QUEUE_MARK

    said = iter(
        [
            f'{{"status": "queued", "answer": "{QUEUE_MARK}"}}',
            json.dumps(
                {
                    "status": "handed",
                    "answer": "x",
                    "delivery": "watcher",
                    "as": "connector",
                }
            ),
        ]
    )
    got = tools.canary(
        "s",
        profile="p",
        cases=["gone", "wrong-name"],
        config=tmp_path / "none.toml",
        notify="",
        runner=(lambda s, t: "i1", lambda i: next(said)),
        teller=lambda *a, **kw: None,
        wait=0,
    )
    assert got["stage"] == "landed" and "wrong-name" in got["detail"]


@pytest.mark.skipif(os.name != "posix", reason="file modes and links are POSIX's")
def test_the_key_is_refused_when_others_can_read_it_or_it_is_a_link(tmp_path):
    key = tmp_path / "k"
    key.write_text("secret\n")
    key.chmod(0o644)
    with pytest.raises(PermissionError, match="readable by others"):
        canary.read_private(str(key))
    key.chmod(0o600)
    assert canary.read_private(str(key)) == "secret"
    link = tmp_path / "link"
    link.symlink_to(key)
    with pytest.raises(OSError):
        canary.read_private(str(link))


def test_every_note_the_switchboard_can_write_has_a_kind():
    """A note is what a session is told about whose words it reads: each is a guard, and
    the one list of guards (kept with the connector) checks it by its kind."""
    assert set(switchboard.NOTES) <= set(
        switchboard.NOTE_KINDS
    )  # a retired note keeps its kind


def test_a_forced_gate_is_sent_the_request_alone_with_the_key_it_names():
    """A connector's key runs the gate as its forced command, which reads the request from
    the ssh command line: the canary sends the request itself, through that key."""
    import subprocess

    calls = []

    def fake(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "i1\n", "")

    reach = canary.ssh_command(identity="/k/id", known_hosts="/k/known")
    send, status = canary.gate_runner(
        host="root@box", profile="p", ssh=reach, forced=True, run=fake
    )
    send("sink", "say ok")
    status("i1")
    sent, asked = calls
    assert sent[: len(reach)] == list(reach) and sent[len(reach) : len(reach) + 2] == [
        "--",
        "root@box",
    ]
    assert sent[-1].startswith(canary._labelled("crowsnest intent put sink", "canary"))
    assert "hatchway gate" not in sent[-1]
    assert "-i" in sent and "StrictHostKeyChecking=yes" in sent
    assert asked[-1] == canary._labelled("crowsnest intent status --json i1", "canary")
    with pytest.raises(ValueError):
        canary.gate_runner(profile="p", forced=True, run=fake)
