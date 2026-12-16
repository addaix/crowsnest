"""Held actions: a tool's hold, approved on the page, run by the courier.

A tool on the machine holds something for the owner (a post it will not publish unasked)
with ``crowsnest intent hold NAME KEY``. The courier holds it for the owner's tap like a
message, and on the page's signed Approve runs the command the owner configured for NAME
in ``[courier.actions]``, with KEY as its last argument and the approved text on stdin.
Decline, expiry and the page's withdrawal run nothing. The key is a secret: it never
enters the store, the mirror, the courier's state or the answers.

Most tests use a stand-in runner (the ``run_action=`` seam); the last ones run small
scripts through the real :func:`crowsnest.courier.run_command`.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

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

pytest.importorskip("cryptography")

from crowsnest import ownermark  # after the skip: it needs cryptography

PRIVATE, PUBLIC = ownermark.new_key()
ACTIONS = {"post": ("/usr/local/bin/sometool", "release")}
#: A key shaped as a tool's would be: whoever holds it can make the tool act.
KEY = "d7:" + "ab12" * 8
TEXT = "Publish the draft about tides.\nIt links to the chart."


class Runner:
    """A stand-in for the command: records each call, answers as it is told."""

    def __init__(self, *, code=0, out="posted as 7\nmore\n", err="", raises=None):
        self.calls: list[tuple[list[str], str, float]] = []
        self.code, self.out, self.err, self.raises = code, out, err, raises

    def __call__(self, argv, *, stdin, timeout, started=None):
        self.calls.append((list(argv), stdin, timeout))
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(argv, self.code, self.out, self.err)


def _hold(remote, *, name="post", key=KEY, text=TEXT, **kw):
    return intents.hold_action(
        name, key, text, store=remote, actions=ACTIONS, now=NOW, **kw
    )


def _tick(remote, tmp_path, *, runner=None, pushes=None, at=NOW, **options):
    sent = [] if pushes is None else pushes
    options = {"actions": ACTIONS, "page_key": PUBLIC, **options}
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


def _tap(remote, doc_id, of, *, kind="approve", signed=True, **fields):
    """The page's tap for the held action ``of``, as its script writes it, signed by its
    server unless ``signed`` is false."""
    doc = {**_the_pages_approve(of, read(remote, "intents", of)), "kind": kind, **fields}
    if signed:
        doc["mark"] = ownermark.sign(doc, PRIVATE, now=NOW)
    put(remote, "intents", doc_id, doc)


def _held(remote, tmp_path, **options):
    got = _hold(remote)
    pushes: list = []
    _tick(remote, tmp_path, pushes=pushes, **options)
    return got["id"], pushes


def _approved(remote, tmp_path, runner, **options):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent)
    _tick(remote, tmp_path, runner=runner, **options)
    return intent


def _files(*roots):
    """Every file under ``roots``, with its text."""
    for root in roots:
        for path in Path(root).rglob("*") if Path(root).is_dir() else [Path(root)]:
            if path.is_file():
                yield path, path.read_text(encoding="utf-8", errors="replace")


def _nowhere_but_its_file(remote, tmp_path, key=KEY):
    """The key, and the part after its ``:``, are in no file of the store, the mirror
    (the courier's state included), the event log, nor what the page and the listings
    are given."""
    from crowsnest.records import records

    shown = json.dumps(
        [
            intents.approvals(store=remote),
            intents.held(store=remote),
            list(
                records(
                    page="", doc={"nodes": []}, approvals=intents.approvals(store=remote)
                )
            ),
        ]
    )
    for part in (key, key.split(":", 1)[-1]):
        found = [
            str(p) for p, text in _files(remote, tmp_path / "mirror") if part in text
        ]
        assert found == [], found
        assert part not in shown
        events = tmp_path / "events.jsonl"
        assert not events.exists() or part not in events.read_text()


# --- the config ---------------------------------------------------------------------


def _courier_table(lines: str, *, page_key=True) -> str:
    return (
        "[courier]\nremote = '/x'\n"
        + (f"page_key = '{PUBLIC}'\n" if page_key else "")
        + lines
    )


def test_the_actions_table_is_read_and_checked(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("[courier]\nremote = '/x'\n")
    got = courier_settings(path=config)
    assert got.actions == {} and got.action_timeout == 60  # off by default
    config.write_text(
        _courier_table(
            "action_timeout = 30\n\n[courier.actions]\n"
            "post = ['/usr/local/bin/sometool', 'release']\nre-index = ['/opt/indexer']\n"
        )
    )
    got = courier_settings(path=config)
    assert got.actions == {
        "post": ("/usr/local/bin/sometool", "release"),
        "re-index": ("/opt/indexer",),
    }
    assert got.action_timeout == 30


@pytest.mark.parametrize(
    "lines, said",
    [
        ("\n[courier.actions]\nPost = ['/x']\n", "a name is"),
        ("\n[courier.actions]\n'9post' = ['/x']\n", "a name is"),
        ("\n[courier.actions]\npost = []\n", "non-empty list"),
        ("\n[courier.actions]\npost = ['/x', '']\n", "non-empty list"),
        ("\n[courier.actions]\npost = '/x release'\n", "non-empty list"),
        ("\n[courier.actions]\npost = ['/x', 3]\n", "non-empty list"),
        ("\n[courier.actions]\npost = ['sometool']\n", "absolute path"),
        ("action_timeout = 0\n", "positive"),
        ("action_timeout = 7200\n", "at most 3600"),
    ],
)
def test_a_bad_action_is_a_config_error(tmp_path, lines, said):
    config = tmp_path / "config.toml"
    config.write_text(_courier_table(lines))
    with pytest.raises(ValueError, match=said) as err:
        courier_settings(path=config)
    assert "[courier" in str(err.value)


def test_actions_without_the_pages_key_are_a_config_error_that_says_why(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        _courier_table("\n[courier.actions]\npost = ['/x']\n", page_key=False)
    )
    with pytest.raises(
        ValueError, match="needs \\[courier\\] page_key: .*any local process"
    ):
        courier_settings(path=config)
    with pytest.raises(ValueError, match="page_key"):
        _tick(tmp_path, tmp_path, page_key="")


# --- holding ------------------------------------------------------------------------


def test_hold_action_writes_one_document_and_keeps_the_key_out_of_it(remote, tmp_path):
    got = _hold(remote, approve_url="https://example.com/crowsnest/")
    assert got["reused"] is False and got["id"] == intents.action_id("post", KEY)
    assert got["link"] == f"https://example.com/crowsnest/#approvals/{got['id']}"
    assert got["status"] == "queued"
    doc = read(remote, "intents", got["id"])
    assert doc == {
        "kind": "action",
        "session": "",
        "home": "",
        "text": TEXT,
        "action": {"name": "post"},
        "at": "2026-02-01T12:00:00.000Z",
        "status": "queued",
        "source": intents.ACTION_SOURCE,
    }
    kept = courier.action_keys_dir() / got["id"]
    assert kept.read_text() == KEY
    assert kept.stat().st_mode & 0o777 == 0o600
    assert kept.parent.stat().st_mode & 0o777 == 0o700
    _nowhere_but_its_file(remote, tmp_path)


def test_holding_it_again_finds_the_first_and_another_text_is_refused(remote):
    first = _hold(remote)
    again = _hold(remote)
    assert again["reused"] is True and again["id"] == first["id"]
    with pytest.raises(ValueError, match="already held .* with another text") as err:
        _hold(remote, text="Something else entirely.")
    assert KEY not in str(err.value)
    assert _hold(remote, key="draft-13")["id"] != first["id"]


def test_only_a_configured_name_with_a_fair_key_and_some_text_is_held(remote):
    with pytest.raises(ValueError, match="no action mail .* configured ones are post"):
        _hold(remote, name="mail")
    with pytest.raises(ValueError, match=r"none is \(\[courier.actions\]"):
        intents.hold_action("post", "k", "x", store=remote, actions=())
    for key in ("-rf", "", "a b", "x" * 201, "k;rm"):
        with pytest.raises(ValueError, match="key") as err:
            _hold(remote, key=key)
        assert not key or key not in str(err.value)
    with pytest.raises(ValueError, match="text on stdin"):
        _hold(remote, text="  ")
    assert not list((remote / "intents").glob("*.json"))
    assert not courier.action_keys_dir().exists() or not any(
        courier.action_keys_dir().iterdir()
    )


def test_put_and_limit_can_never_write_an_action_or_pass_for_one(remote):
    with pytest.raises(ValueError, match="kind is one of"):
        intents.put("action", "post", "go", store=remote)
    assert "action" not in intents.KINDS
    with pytest.raises(ValueError, match="held actions' own source"):
        intents.put("tell", "fixer", "go", store=remote, source="action")
    with pytest.raises(ValueError, match="held actions' own source"):
        intents.limit("claude-ai", 5, store=remote, by="action")
    with pytest.raises(ValueError, match="held actions' own source"):
        intents.limit("action", 5, store=remote)


def _tool(tmp_path):
    tool = tmp_path / "bin" / "sometool"
    tool.parent.mkdir(exist_ok=True)
    tool.write_text("#!/bin/sh\necho posted\n")
    tool.chmod(0o755)
    return tool


def _config(tmp_path, remote, *, url=True, command=None):
    config = tmp_path / "config.toml"
    config.write_text(
        f"[courier]\nremote = '{remote}'\npage_key = '{PUBLIC}'\n"
        + ("approve_url = 'https://example.com/crowsnest/'\n" if url else "")
        + f"\n[courier.actions]\npost = ['{command or _tool(tmp_path)}', 'release']\n"
    )
    return config


def test_the_cli_prints_the_link_then_the_id(remote, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CROWSNEST_CONFIG", str(_config(tmp_path, remote)))
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    main(["intent", "hold", "post", KEY])
    out = capsys.readouterr().out
    link, intent = out.strip().splitlines()
    assert intent == intents.action_id("post", KEY)
    assert link == f"https://example.com/crowsnest/#approvals/{intent}"
    assert KEY not in out and read(remote, "intents", intent)["text"] == TEXT
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    main(["intent", "hold", "post", KEY, "--json"])
    said = capsys.readouterr()
    assert json.loads(said.out) == {
        "id": intent,
        "link": link,
        "reused": True,
        "status": "queued",
    }
    assert KEY not in said.out + said.err


def test_the_cli_takes_no_source(remote, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CROWSNEST_CONFIG", str(_config(tmp_path, remote)))
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    with pytest.raises(SystemExit) as code:
        main(["intent", "hold", "post", "k1", "--source", "claude-ai"])
    assert code.value.code != 0


def test_the_cli_without_a_page_prints_the_id_twice_and_refuses_in_one_line(
    remote, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("CROWSNEST_CONFIG", str(_config(tmp_path, remote, url=False)))
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    main(["intent", "hold", "post", KEY, "--store", str(remote)])
    first, second = capsys.readouterr().out.strip().splitlines()
    assert first == second == intents.action_id("post", KEY)
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    with pytest.raises(SystemExit) as code:
        main(["intent", "hold", "mail", KEY])
    assert code.value.code != 0
    err = capsys.readouterr().err.strip()
    assert len(err.splitlines()) == 1 and "no action mail" in err and KEY not in err


def test_the_cli_refuses_a_command_that_is_not_executable_here(
    remote, tmp_path, monkeypatch, capsys
):
    config = _config(tmp_path, remote, command=tmp_path / "missing-tool")
    monkeypatch.setenv("CROWSNEST_CONFIG", str(config))
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    with pytest.raises(SystemExit) as code:
        main(["intent", "hold", "post", KEY])
    assert code.value.code != 0
    assert "not an executable file" in capsys.readouterr().err
    assert not (remote / "intents").exists() or not list((remote / "intents").iterdir())


def test_the_cli_says_when_the_action_is_already_settled_and_exits_3(
    remote, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("CROWSNEST_CONFIG", str(_config(tmp_path, remote)))
    intent = _approved(remote, tmp_path, Runner())
    assert read(remote, "intents", intent)["status"] == "done"
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    with pytest.raises(SystemExit) as code:
        main(["intent", "hold", "post", KEY])
    assert code.value.code == 3
    (line,) = capsys.readouterr().out.strip().splitlines()
    assert line == f"already done: approved {intent}: posted as 7"
    monkeypatch.setattr("sys.stdin", io.StringIO(TEXT))
    with pytest.raises(SystemExit) as code:
        main(["intent", "hold", "post", KEY, "--json"])
    assert code.value.code == 3
    assert json.loads(capsys.readouterr().out)["status"] == "done"
    assert not (courier.action_keys_dir() / intent).exists()  # not kept again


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
    _nowhere_but_its_file(remote, tmp_path)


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
    assert runner.calls == [(["/usr/local/bin/sometool", "release", KEY], TEXT, 60.0)]
    doc = read(remote, "intents", intent)
    assert doc["status"] == "done" and doc["approval"]["state"] == "approved"
    assert doc["answer"] == f"approved {intent}: posted as 7"
    assert read(remote, "intents", "tap1")["status"] == "done"
    assert intents.status(intent, store=remote)["status"] == "done"
    assert pushes == [("An approved action ran", "An approved action ran")]
    assert not (courier.action_keys_dir() / intent).exists()  # settled: key forgotten
    _nowhere_but_its_file(remote, tmp_path)
    # the next tick, and a second tap, never run it again
    _tap(remote, "tap2", intent)
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert len(runner.calls) == 1
    assert read(remote, "intents", "tap2")["status"] == "failed"


def test_an_unsigned_approve_runs_nothing_and_a_signed_one_runs_it(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent, signed=False)  # any local process can write this
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    assert runner.calls == []
    assert "not the page's own approval" in read(remote, "intents", "tap1")["answer"]
    _tap(remote, "tap2", intent, at="2026-02-01T12:00:40.000Z")
    _tick(remote, tmp_path, runner=runner)
    assert len(runner.calls) == 1
    assert read(remote, "intents", intent)["status"] == "done"


def test_an_empty_output_answers_done(remote, tmp_path):
    intent = _approved(remote, tmp_path, Runner(out="\n"))
    assert read(remote, "intents", intent)["answer"] == f"approved {intent}: done"


def test_a_non_zero_exit_is_the_tools_answer_and_final(remote, tmp_path):
    runner = Runner(code=3, err="warming up\nno such draft\n")
    intent = _approved(remote, tmp_path, runner)
    doc = read(remote, "intents", intent)
    assert doc["status"] == "failed"
    assert doc["answer"] == "the action failed (exit 3): no such draft"
    assert _hold(remote)["status"] == "failed"  # holding it again finds the failed one
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert len(runner.calls) == 1
    assert not (courier.action_keys_dir() / intent).exists()


def test_a_failure_with_no_error_output_says_its_first_output_line(remote, tmp_path):
    intent = _approved(remote, tmp_path, Runner(code=2, out="\nnot today\nlater\n"))
    assert read(remote, "intents", intent)["answer"] == (
        "the action failed (exit 2): not today"
    )


@pytest.mark.parametrize(
    "out, err, code",
    [
        (f"released {KEY.upper()}", "", 0),
        (f"released {KEY[5:17]} ok", "", 0),
        ("", f"Traceback\nValueError: no draft for key {KEY}", 1),
        ("", f"bad {KEY.split(':')[1][:12].upper()}", 4),
    ],
)
def test_a_command_that_prints_its_key_gets_a_generic_answer(
    remote, tmp_path, out, err, code
):
    intent = _approved(remote, tmp_path, Runner(code=code, out=out, err=err))
    said = read(remote, "intents", intent)["answer"]
    assert said == (
        f"approved {intent}: done" if code == 0 else f"the action failed (exit {code})"
    )
    _nowhere_but_its_file(remote, tmp_path)


def test_control_format_and_direction_characters_never_reach_the_answer(remote, tmp_path):
    out = "posted \x1b[31m7\u202e evil\u200b"
    intent = _approved(remote, tmp_path, Runner(out=out))
    said = read(remote, "intents", intent)["answer"]
    assert said == f"approved {intent}: posted [31m7 evil"
    assert not any(c in said for c in "\x1b\u202e\u200b")


def test_an_unknown_outcome_is_tried_again_then_failed_after_three(remote, tmp_path):
    runner = Runner(raises=subprocess.TimeoutExpired("action", 60))
    intent = _approved(remote, tmp_path, runner)
    doc = read(remote, "intents", intent)
    assert doc["status"] == "handed" and doc["approval"]["state"] == "approved"
    for minute in (1, 2, 3):
        _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=minute))
    assert len(runner.calls) == courier.ACTION_ATTEMPTS
    doc = read(remote, "intents", intent)
    assert doc["status"] == "failed" and doc["answer"] == courier.ACTION_UNKNOWN
    assert not (courier.action_keys_dir() / intent).exists()


def test_decline_runs_nothing_and_forgets_the_key(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent, kind="decline", signed=False)
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    doc = read(remote, "intents", intent)
    assert runner.calls == [] and doc["status"] == "failed"
    assert doc["delivery"] == "declined" and "nothing was run" in doc["answer"]
    assert not (courier.action_keys_dir() / intent).exists()
    _nowhere_but_its_file(remote, tmp_path)


def test_expiry_runs_nothing(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    runner = Runner()
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(hours=13))
    doc = read(remote, "intents", intent)
    assert runner.calls == [] and doc["delivery"] == "expired"
    assert not (courier.action_keys_dir() / intent).exists()
    _tap(remote, "tap1", intent)  # a tap after it expired runs nothing either
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(hours=14))
    assert runner.calls == []


def test_only_the_page_withdraws_an_action_and_that_runs_nothing(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    with pytest.raises(ValueError, match="only the page withdraws"):
        intents.withdraw(intent, store=remote)
    withdraw = {"kind": "withdraw", "of": intent, "status": "queued", "at": "x"}
    put(remote, "intents", f"withdraw-{intent}", {**withdraw, "source": "action"})
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    said = read(remote, "intents", f"withdraw-{intent}")["answer"]
    assert "only the page can withdraw a held action" in said
    assert read(remote, "intents", intent)["approval"]["state"] == "pending"
    put(remote, "intents", "w2", {**withdraw, "source": "console"})
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    doc = read(remote, "intents", intent)
    assert doc["delivery"] == "withdrawn" and "nothing was run" in doc["answer"]
    _tap(remote, "tap1", intent)
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=2))
    assert runner.calls == []


def test_an_approve_of_other_words_runs_nothing(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent, text="Publish everything.")
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    assert runner.calls == []
    assert "not the text held" in read(remote, "intents", "tap1")["answer"]
    assert read(remote, "intents", intent)["approval"]["state"] == "pending"


def test_a_name_this_courier_has_no_command_for_is_failed_not_held(remote, tmp_path):
    got = _hold(remote)
    pushes: list = []
    runner = Runner()
    _tick(
        remote,
        tmp_path,
        runner=runner,
        pushes=pushes,
        actions={"mail": ("/usr/bin/mailer",)},
    )
    doc = read(remote, "intents", got["id"])
    assert doc["status"] == "failed" and "approval" not in doc
    assert doc["answer"] == "no action post is configured here: nothing was run"
    assert pushes == [] and runner.calls == []


def test_an_action_whose_key_is_not_on_this_machine_is_failed_not_held(remote, tmp_path):
    got = _hold(remote)
    (courier.action_keys_dir() / got["id"]).unlink()  # held where another courier runs
    pushes: list = []
    _tick(remote, tmp_path, pushes=pushes)
    doc = read(remote, "intents", got["id"])
    assert doc["status"] == "failed" and doc["answer"] == courier.KEY_GONE
    assert pushes == []


def test_a_key_gone_by_run_time_runs_nothing(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent)
    (courier.action_keys_dir() / intent).unlink()
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    doc = read(remote, "intents", intent)
    assert runner.calls == [] and doc["status"] == "failed"
    assert doc["answer"] == courier.KEY_GONE


def test_a_document_that_carries_a_key_or_another_id_is_not_held(remote, tmp_path):
    doc = read(remote, "intents", _hold(remote)["id"])
    forged = "20260201T120000Z-f0f0f0f0"  # an id the page's server could have given
    put(remote, "intents", forged, doc)
    other = intents.action_id("post", "other")
    put(remote, "intents", other, {**doc, "action": {"name": "post", "key": "other"}})
    pushes: list = []
    _tick(remote, tmp_path, pushes=pushes)
    for intent in (forged, other):
        got = read(remote, "intents", intent)
        assert got["status"] == "failed" and "do not match" in got["answer"]
    assert len(pushes) == 1  # the genuine one only


def test_an_action_never_counts_toward_a_sources_hourly_limit(remote, tmp_path):
    for n in range(3):
        _hold(remote, key=f"draft-{n}")
    assert intents.budget("action", store=remote, pinned=1, now=NOW)["used"] == 0
    sent = intents.put(
        "tell", "fixer", "go", store=remote, source="claude-ai", max_per_hour=1, now=NOW
    )
    assert sent["waits"] is False and sent["budget"]["used"] == 1
    assert intents.queued(store=remote) == []
    moved = _tick(remote, tmp_path)
    assert moved["awaiting"] == 3


def test_no_action_starts_once_the_ticks_time_for_actions_is_spent(
    remote, tmp_path, monkeypatch
):
    monkeypatch.setattr(courier, "ACTION_TICK_BUDGET_S", 0.0)
    runner = Runner()
    intent = _approved(remote, tmp_path, runner)
    assert runner.calls == []
    assert read(remote, "intents", intent)["approval"]["state"] == "approved"
    monkeypatch.setattr(courier, "ACTION_TICK_BUDGET_S", 120.0)
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert len(runner.calls) == 1


def test_a_document_rewritten_after_its_run_gets_its_outcome_back(remote, tmp_path):
    runner = Runner()
    intent = _approved(remote, tmp_path, runner)
    done = read(remote, "intents", intent)
    # rewritten in the store as approved and not yet run, then as freshly queued
    put(remote, "intents", intent, {**done, "status": "handed", "answer": ""})
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert read(remote, "intents", intent)["answer"] == done["answer"]
    put(remote, "intents", intent, {**done, "status": "queued", "answer": ""})
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=2))
    again = read(remote, "intents", intent)
    assert again["status"] == "done" and again["answer"] == done["answer"]
    assert len(runner.calls) == 1


class Died(BaseException):
    """The courier's process dying mid-tick (a power cut), not an error it handles."""


def test_a_tick_that_dies_mid_run_runs_it_again_as_commands_are_idempotent_per_key(
    remote, tmp_path
):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent)
    with pytest.raises(Died):
        _tick(remote, tmp_path, runner=Runner(raises=Died()))
    state = json.loads((tmp_path / "mirror" / courier.STATE_FILE).read_text())
    assert state["running"][intent]["tries"] == 1
    runner = Runner()
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert runner.calls == [(["/usr/local/bin/sometool", "release", KEY], TEXT, 60.0)]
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


# --- the real runner ----------------------------------------------------------------

needs_posix = pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")


def _script(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(0o755)
    return path


def _wait_for(predicate, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


@needs_posix
def test_a_timeout_kills_the_whole_group_grandchildren_too(tmp_path):
    mark = tmp_path / "grandchild-wrote"
    late = _script(
        tmp_path,
        "late",
        f"import time\ntime.sleep(3)\nopen({str(mark)!r}, 'w').write('x')\n",
    )
    tool = _script(
        tmp_path,
        "hang",
        f"import subprocess, time\nsubprocess.Popen([{str(late)!r}])\ntime.sleep(30)\n",
    )
    seen = []
    began = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as err:
        courier.run_command([str(tool), KEY], stdin="x", timeout=1, started=seen.append)
    assert KEY not in str(err.value) and time.monotonic() - began < 10
    assert len(seen) == 1 and _wait_for(lambda: not courier.group_alive(seen[0]))
    time.sleep(3.5)
    assert not mark.exists()  # the grandchild was killed with its group


@needs_posix
def test_a_quick_success_with_a_background_child_still_writing_is_a_success(tmp_path):
    mark = tmp_path / "background-wrote"
    late = _script(
        tmp_path,
        "late",
        "import time\ntime.sleep(2)\n"
        f"print('late', flush=True)\nopen({str(mark)!r}, 'w').write('x')\n",
    )
    tool = _script(
        tmp_path,
        "quick",
        f"import subprocess\nsubprocess.Popen([{str(late)!r}])\nprint('posted 7', flush=True)\n",
    )
    began = time.monotonic()
    got = courier.action_result(
        courier.run_command, [str(tool)], KEY, "the text", timeout=10
    )
    assert got == ("done", "posted 7") and time.monotonic() - began < 2
    assert _wait_for(mark.exists, 10)  # its own background work went on


@needs_posix
def test_the_real_runner_gives_the_key_last_and_the_text_on_stdin(tmp_path):
    seen = tmp_path / "seen.json"
    tool = _script(
        tmp_path,
        "echoer",
        "import json, sys\n"
        f"json.dump([sys.argv[1:], sys.stdin.read()], open({str(seen)!r}, 'w'))\n"
        "print('ok')\n",
    )
    got = courier.action_result(
        courier.run_command, [str(tool), "release"], KEY, TEXT, timeout=10
    )
    assert got == ("done", "ok")
    assert json.loads(seen.read_text()) == [["release", KEY], TEXT]


@needs_posix
def test_a_command_that_cannot_start_is_tried_again_then_failed(remote, tmp_path):
    actions = {"post": (str(tmp_path / "no-such-tool"), "release")}
    intent, _ = _held(remote, tmp_path, actions=actions)
    _tap(remote, "tap1", intent)
    for minute in range(courier.ACTION_ATTEMPTS):
        _tick(
            remote,
            tmp_path,
            runner=courier.run_command,
            actions=actions,
            at=NOW + timedelta(minutes=minute),
        )
        state = json.loads((tmp_path / "mirror" / courier.STATE_FILE).read_text())
        if minute < courier.ACTION_ATTEMPTS - 1:
            assert state["running"][intent]["tries"] == minute + 1
    doc = read(remote, "intents", intent)
    assert doc["status"] == "failed" and doc["answer"] == courier.ACTION_UNKNOWN


def _died_mid_run(remote, tmp_path, pgid):
    """An approved action whose run was started by a courier that then stopped, its
    process group ``pgid``: what the next tick finds."""
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent)
    with pytest.raises(Died):
        _tick(remote, tmp_path, runner=Runner(raises=Died()))
    path = tmp_path / "mirror" / courier.STATE_FILE
    state = json.loads(path.read_text())
    assert state["running"][intent]["tries"] == 1
    state["running"][intent]["pgid"] = pgid
    path.write_text(json.dumps(state))
    return intent


@needs_posix
def test_a_run_whose_group_still_lives_is_never_started_twice_nor_signalled(
    remote, tmp_path
):
    alive = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        intent = _died_mid_run(remote, tmp_path, alive.pid)
        runner = Runner()
        _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(seconds=30))
        assert runner.calls == [] and alive.poll() is None  # young: wait for it
        doc = read(remote, "intents", intent)
        assert doc["status"] == "handed" and doc["approval"]["state"] == "approved"
        # past its timeout and grace: an unknown outcome, started again, never killed
        # (its group id may name another process by now)
        _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=5))
        assert len(runner.calls) == 1 and alive.poll() is None
        assert read(remote, "intents", intent)["status"] == "done"
    finally:
        if alive.poll() is None:
            alive.kill()
            alive.wait()


@needs_posix
def test_an_orphaned_run_is_tried_again(remote, tmp_path):
    gone = subprocess.Popen(["true"], start_new_session=True)
    gone.wait()  # its group no longer exists
    intent = _died_mid_run(remote, tmp_path, gone.pid)
    runner = Runner()
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert len(runner.calls) == 1
    assert read(remote, "intents", intent)["status"] == "done"
