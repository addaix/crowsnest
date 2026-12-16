"""Held actions: a tool's hold, approved on the page, run by the courier.

A tool on the machine holds something for the owner (a post it will not publish unasked)
with ``crowsnest intent hold NAME KEY``. The courier holds it for the owner's tap like a
message, and on Approve runs the command the owner configured for NAME in
``[courier.actions]``, once, with KEY as its last argument and the approved text on stdin.
Decline, expiry and withdrawal run nothing. No real process is started: the runner is the
``run_action=`` seam.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

import io
import json
import subprocess
from datetime import timedelta

import pytest
from test_approval_e2e import _the_pages_approve
from test_courier import (  # noqa: F401  (the fixtures are used by name)
    NOW,
    fake_live,
    fake_recap,
    put,
    read,
    remote,
)

from crowsnest import courier, intents
from crowsnest.__main__ import main
from crowsnest.config import courier_settings

ACTIONS = {"post": ("sometool", "release")}
TEXT = "Publish the draft about tides.\nIt links to the chart."


class Runner:
    """A stand-in for the command: records each call, answers as it is told."""

    def __init__(self, *, code=0, out="posted as 7\nmore\n", err="", raises=None):
        self.calls: list[tuple[list[str], str, float]] = []
        self.code, self.out, self.err, self.raises = code, out, err, raises

    def __call__(self, argv, *, stdin, timeout):
        self.calls.append((list(argv), stdin, timeout))
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(argv, self.code, self.out, self.err)


def _hold(remote, *, name="post", key="draft-12", text=TEXT, **kw):
    return intents.hold_action(
        name, key, text, store=remote, actions=ACTIONS, now=NOW, **kw
    )


def _tick(remote, tmp_path, *, runner=None, pushes=None, at=NOW, **options):
    sent = [] if pushes is None else pushes
    options = {"actions": ACTIONS, **options}
    return courier.tick(
        str(remote),
        mirror=tmp_path / "mirror",
        copy=courier.dir_copy,
        recap=fake_recap,
        live=fake_live,
        events_path=tmp_path / "events.jsonl",
        now=at,
        run_action=runner or Runner(),
        announce=lambda title, body, **_: sent.append((title, body)) or True,
        **options,
    )


def _tap(remote, doc_id, of, *, kind="approve", key=None, **fields):
    """The page's tap for the held action ``of``, as its own script writes it."""
    doc = {**_the_pages_approve(of, read(remote, "intents", of)), "kind": kind, **fields}
    if key:
        from crowsnest import ownermark

        doc["mark"] = ownermark.sign(doc, key, now=NOW)
    put(remote, "intents", doc_id, doc)


def _held(remote, tmp_path, **options):
    got = _hold(remote)
    pushes: list = []
    _tick(remote, tmp_path, pushes=pushes, **options)
    return got["id"], pushes


# --- the config ---------------------------------------------------------------------


def test_the_actions_table_is_read_and_checked(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("[courier]\nremote = '/x'\n")
    assert courier_settings(path=config).actions == {}  # off by default
    config.write_text(
        "[courier]\nremote = '/x'\n\n[courier.actions]\n"
        "post = ['sometool', 'release']\nre-index = ['/usr/bin/indexer']\n"
    )
    assert courier_settings(path=config).actions == {
        "post": ("sometool", "release"),
        "re-index": ("/usr/bin/indexer",),
    }


@pytest.mark.parametrize(
    "line, said",
    [
        ("Post = ['x']", "a name is"),
        ("'9post' = ['x']", "a name is"),
        ("post = []", "non-empty list"),
        ("post = ['x', '']", "non-empty list"),
        ("post = 'sometool release'", "non-empty list"),
        ("post = ['x', 3]", "non-empty list"),
    ],
)
def test_a_bad_action_is_a_config_error(tmp_path, line, said):
    config = tmp_path / "config.toml"
    config.write_text(f"[courier]\nremote = '/x'\n\n[courier.actions]\n{line}\n")
    with pytest.raises(ValueError, match=said) as err:
        courier_settings(path=config)
    assert "[courier]" in str(err.value)


# --- queueing -----------------------------------------------------------------------


def test_hold_action_writes_one_document_under_an_id_from_its_name_and_key(remote):
    got = _hold(remote, approve_url="https://example.com/crowsnest/")
    assert got["reused"] is False and got["id"] == intents.action_id("post", "draft-12")
    assert got["link"] == f"https://example.com/crowsnest/#approvals/{got['id']}"
    doc = read(remote, "intents", got["id"])
    assert doc == {
        "kind": "action",
        "session": "",
        "home": "",
        "text": TEXT,
        "action": {"name": "post", "key": "draft-12"},
        "at": "2026-02-01T12:00:00.000Z",
        "status": "queued",
        "source": intents.ACTION_SOURCE,
    }
    assert intents.status(got["id"], store=remote)["status"] == "queued"


def test_holding_it_again_finds_the_first_and_another_text_is_refused(remote):
    first = _hold(remote)
    again = _hold(remote)
    assert again["reused"] is True and again["id"] == first["id"]
    with pytest.raises(ValueError, match="already queued .* with another text"):
        _hold(remote, text="Something else entirely.")
    assert _hold(remote, key="draft-13")["id"] != first["id"]


def test_only_a_configured_name_with_a_fair_key_and_some_text_is_held(remote):
    with pytest.raises(ValueError, match="no action mail .* configured ones are post"):
        _hold(remote, name="mail")
    with pytest.raises(ValueError, match=r"none is \(\[courier.actions\]"):
        intents.hold_action("post", "k", "x", store=remote, actions=())
    for key in ("-rf", "", "a b", "x" * 201, "k;rm"):
        with pytest.raises(ValueError, match="key"):
            _hold(remote, key=key)
    with pytest.raises(ValueError, match="text on stdin"):
        _hold(remote, text="  ")
    with pytest.raises(ValueError, match="page's own source"):
        _hold(remote, source="console")
    assert not list((remote / "intents").glob("*.json"))


def test_put_can_never_write_an_action(remote):
    with pytest.raises(ValueError, match="kind is one of"):
        intents.put("action", "post", "go", store=remote)
    assert "action" not in intents.KINDS


def _config(tmp_path, remote, *, url=True):
    config = tmp_path / "config.toml"
    config.write_text(
        f"[courier]\nremote = '{remote}'\n"
        + ("approve_url = 'https://example.com/crowsnest/'\n" if url else "")
        + "\n[courier.actions]\npost = ['sometool', 'release']\n"
    )
    return config


def test_the_cli_prints_the_link_then_the_id(remote, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CROWSNEST_CONFIG", str(_config(tmp_path, remote)))
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    main(["intent", "hold", "post", "draft-12"])
    link, intent = capsys.readouterr().out.strip().splitlines()
    assert intent == intents.action_id("post", "draft-12")
    assert link == f"https://example.com/crowsnest/#approvals/{intent}"
    assert read(remote, "intents", intent)["text"] == TEXT
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    main(["intent", "hold", "post", "draft-12", "--json"])
    assert json.loads(capsys.readouterr().out) == {
        "id": intent,
        "link": link,
        "reused": True,
    }


def test_the_cli_without_a_page_prints_the_id_twice_and_refuses_in_one_line(
    remote, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("CROWSNEST_CONFIG", str(_config(tmp_path, remote, url=False)))
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    main(["intent", "hold", "post", "draft-12", "--store", str(remote)])
    first, second = capsys.readouterr().out.strip().splitlines()
    assert first == second == intents.action_id("post", "draft-12")
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    with pytest.raises(SystemExit) as code:
        main(["intent", "hold", "mail", "draft-12"])
    assert code.value.code != 0
    err = capsys.readouterr().err.strip()
    assert len(err.splitlines()) == 1 and "no action mail" in err


# --- the courier --------------------------------------------------------------------


def test_a_queued_action_is_held_and_announced_without_its_text(remote, tmp_path):
    intent, pushes = _held(remote, tmp_path, approve_reveal=True)
    doc = read(remote, "intents", intent)
    assert doc["status"] == "handed" and doc["delivery"] == "approval"
    assert doc["approval"]["state"] == "pending"
    assert doc["text"] == TEXT  # shown as written, its line break kept
    assert pushes == [(courier.ACTION_TITLE, courier.PUSH_BODY)]  # even with reveal
    assert intents.status(intent, store=remote)["answer"].startswith(
        "waiting for approval"
    )
    (row,) = intents.held(store=remote, page="https://example.com/crowsnest/")
    assert row["kind"] == "action" and row["action"] == "post"
    assert row["link"].endswith(f"#approvals/{intent}")


def test_the_held_listing_names_the_action_not_a_session(
    remote, tmp_path, monkeypatch, capsys
):
    _held(remote, tmp_path)
    monkeypatch.setenv("CROWSNEST_CONFIG", str(_config(tmp_path, remote)))
    main(["intent", "held"])
    head, link = capsys.readouterr().out.strip().splitlines()
    assert "action post  (action, from action): Publish the draft" in head
    assert " UTC  to " not in head
    assert link.strip().endswith("#approvals/" + head.split()[0])


def test_approve_runs_the_command_once_with_the_key_and_the_text(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent)
    runner, pushes = Runner(), []
    _tick(remote, tmp_path, runner=runner, pushes=pushes)
    assert runner.calls == [
        (["sometool", "release", "draft-12"], TEXT, courier.ACTION_TIMEOUT_S)
    ]
    doc = read(remote, "intents", intent)
    assert doc["status"] == "done" and doc["approval"]["state"] == "approved"
    assert doc["answer"] == f"approved {intent}: posted as 7"
    assert read(remote, "intents", "tap1")["status"] == "done"
    assert intents.status(intent, store=remote)["status"] == "done"
    assert pushes == [("An approved action ran", "An approved action ran")]
    # the next tick, and a second tap, never run it again
    _tap(remote, "tap2", intent)
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert len(runner.calls) == 1
    assert read(remote, "intents", "tap2")["status"] == "failed"


def test_an_empty_output_answers_done(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent)
    _tick(remote, tmp_path, runner=Runner(out="\n"))
    assert read(remote, "intents", intent)["answer"] == f"approved {intent}: done"


@pytest.mark.parametrize(
    "runner, said",
    [
        (Runner(code=3, err="warming up\nno such draft\n"), "(exit 3): no such draft"),
        (Runner(raises=subprocess.TimeoutExpired("x", 120)), "timed out after 120 s"),
        (Runner(raises=FileNotFoundError("sometool")), "command not found"),
    ],
)
def test_a_failed_run_is_settled_failed_with_one_line(remote, tmp_path, runner, said):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent)
    _tick(remote, tmp_path, runner=runner)
    doc = read(remote, "intents", intent)
    assert doc["status"] == "failed" and said in doc["answer"]
    assert doc["answer"].startswith("the action failed")
    assert "\n" not in doc["answer"]
    # final: holding it again finds the failed one, and nothing runs again
    assert _hold(remote)["reused"] is True
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert len(runner.calls) == 1


def test_decline_runs_nothing(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent, kind="decline")
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    doc = read(remote, "intents", intent)
    assert runner.calls == [] and doc["status"] == "failed"
    assert doc["delivery"] == "declined" and "nothing was run" in doc["answer"]


def test_expiry_runs_nothing(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    runner = Runner()
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(hours=13))
    doc = read(remote, "intents", intent)
    assert runner.calls == [] and doc["delivery"] == "expired"
    _tap(remote, "tap1", intent)  # a tap after it expired runs nothing either
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(hours=14))
    assert runner.calls == []


def test_a_withdrawn_action_runs_nothing(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    got = intents.withdraw(intent, store=remote)  # as the action's own source
    assert got["doc"]["source"] == intents.ACTION_SOURCE
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    doc = read(remote, "intents", intent)
    assert doc["delivery"] == "withdrawn" and "nothing was run" in doc["answer"]
    _tap(remote, "tap1", intent)
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert runner.calls == []


def test_an_approve_of_other_words_runs_nothing(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent, text="Publish everything.")
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    assert runner.calls == []
    assert "not the text held" in read(remote, "intents", "tap1")["answer"]
    assert read(remote, "intents", intent)["approval"]["state"] == "pending"


def test_with_the_pages_key_only_its_signed_approve_runs_it(remote, tmp_path):
    pytest.importorskip("cryptography")
    from crowsnest import ownermark

    private, public = ownermark.new_key()
    intent, _ = _held(remote, tmp_path, page_key=public)
    _tap(remote, "tap1", intent)  # any local process can write this
    runner = Runner()
    _tick(remote, tmp_path, runner=runner, page_key=public)
    assert runner.calls == []
    assert "not the page's own approval" in read(remote, "intents", "tap1")["answer"]
    _tap(remote, "tap2", intent, key=private, at="2026-02-01T12:00:40.000Z")
    _tick(remote, tmp_path, runner=runner, page_key=public)
    assert len(runner.calls) == 1
    assert read(remote, "intents", intent)["status"] == "done"


def test_a_name_this_courier_has_no_command_for_is_failed_not_held(remote, tmp_path):
    got = _hold(remote)
    pushes: list = []
    runner = Runner()
    _tick(remote, tmp_path, runner=runner, pushes=pushes, actions={})
    doc = read(remote, "intents", got["id"])
    assert doc["status"] == "failed" and "approval" not in doc
    assert doc["answer"] == "no action post is configured here: nothing was run"
    assert pushes == [] and runner.calls == []


def test_a_document_whose_id_is_not_its_name_and_keys_is_not_held(remote, tmp_path):
    doc = read(remote, "intents", _hold(remote)["id"])
    forged = "20260201T120000Z-f0f0f0f0"  # an id the page's server could have given
    put(remote, "intents", forged, {**doc, "action": {"name": "post", "key": "other"}})
    pushes: list = []
    _tick(remote, tmp_path, pushes=pushes)
    got = read(remote, "intents", forged)
    assert got["status"] == "failed" and "do not match" in got["answer"]
    assert len(pushes) == 1  # the genuine one only


def test_an_action_never_counts_toward_its_sources_hourly_limit(remote, tmp_path):
    for n in range(3):
        _hold(remote, key=f"draft-{n}", source="claude-ai")
    sent = intents.put(
        "tell", "fixer", "go", store=remote, source="claude-ai", max_per_hour=1, now=NOW
    )
    assert sent["waits"] is False and sent["budget"]["used"] == 1
    assert intents.queued(store=remote) == []
    moved = _tick(remote, tmp_path)
    assert moved["awaiting"] == 3
    assert "waiting for the hourly limit" not in str(
        read(remote, "intents", sent["id"]).get("answer")
    )


def test_a_document_rewritten_after_its_run_never_runs_it_again(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent)
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    done = read(remote, "intents", intent)
    # rewritten in the store as approved and not yet run, then as freshly queued
    put(remote, "intents", intent, {**done, "status": "handed", "answer": ""})
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert read(remote, "intents", intent)["answer"] == done["answer"]
    put(remote, "intents", intent, {**done, "status": "queued"})
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=2))
    assert "already ran once" in read(remote, "intents", intent)["answer"]
    assert len(runner.calls) == 1


class Died(BaseException):
    """The courier's process dying mid-tick (a power cut), not an error it handles."""


def test_a_tick_that_dies_before_the_run_is_kept_runs_it_again_as_commands_are_idempotent_per_key(
    remote, tmp_path
):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent)
    with pytest.raises(Died):
        _tick(remote, tmp_path, runner=Runner(raises=Died()))
    runner = Runner()
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert runner.calls == [
        (["sometool", "release", "draft-12"], TEXT, courier.ACTION_TIMEOUT_S)
    ]
    assert read(remote, "intents", intent)["status"] == "done"
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=2))
    assert len(runner.calls) == 1


def test_a_held_actions_record_is_titled_by_its_name(remote, tmp_path):
    from crowsnest.records import records

    _held(remote, tmp_path)
    rows = list(
        records(page="", doc={"nodes": []}, approvals=intents.approvals(store=remote))
    )
    (row,) = rows
    assert row["title"] == "Held action: post" and TEXT.splitlines()[0] in row["text"]
