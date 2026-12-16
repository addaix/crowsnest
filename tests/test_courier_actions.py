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
from contextlib import ExitStack, contextmanager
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

# Held actions are POSIX-only (refused on Windows: tests/test_courier_actions_windows.py)
pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="held actions are POSIX-only"
)

from crowsnest import ownermark  # after the skip: it needs cryptography

PRIVATE, PUBLIC = ownermark.new_key()
#: A command that exists everywhere: the stand-in runner never starts it.
TOOL = "/bin/sh"
ACTIONS = {"post": (TOOL, "release")}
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


def _keys(remote):
    return courier.action_keys_dir(remote)


def _no_keys(remote):
    """No key file in ``remote``'s key folder: only the courier's marker and id."""
    return {p.name for p in _keys(remote).iterdir()} <= {
        courier.ACTION_MARKER,
        courier.ACTION_COURIER_FILE,
    }


def _hold(remote, *, name="post", key=KEY, text=TEXT, **kw):
    """Hold, as a tool does once the courier carrying ``remote`` has said it runs
    ``ACTIONS``."""
    courier.mark_courier(remote, ACTIONS, now=NOW)
    return intents.hold_action(name, key, text, store=remote, now=NOW, **kw)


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
        ("action_timeout = 121\n", "at most 120 seconds .the tick"),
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
        "action": {"name": "post", "courier": courier.courier_id(remote)},
        "at": "2026-02-01T12:00:00.000Z",
        "status": "queued",
        "source": intents.ACTION_SOURCE,
    }
    kept = _keys(remote) / got["id"]
    assert kept.read_text() == KEY
    assert kept.stat().st_mode & 0o777 == 0o600
    assert kept.parent.stat().st_mode & 0o777 == 0o700
    assert kept.parent.parent.stat().st_mode & 0o777 == 0o700
    _nowhere_but_its_file(remote, tmp_path)


def test_the_key_folder_is_under_home_whatever_the_data_dir_and_private_whatever_the_umask(
    remote, tmp_path, monkeypatch
):
    import hashlib

    folder = courier.action_keys_dir(remote)
    want = hashlib.sha256(str(Path(remote).resolve()).encode()).hexdigest()[:16]
    assert folder.name == want and folder.parent.parts[-4:] == (
        ".local",
        "share",
        "crowsnest",
        "action-keys",
    )
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "elsewhere2"))
    assert courier.action_keys_dir(remote) == folder  # no environment moves it
    old = os.umask(0)
    try:
        got = _hold(remote)
    finally:
        os.umask(old)
    assert (folder / got["id"]).stat().st_mode & 0o777 == 0o600
    assert folder.stat().st_mode & 0o777 == 0o700
    assert folder.parent.stat().st_mode & 0o777 == 0o700


def test_the_key_folder_is_the_home_folders_by_default(remote, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "h"))
    real = courier.action_keys_dir.__wrapped__  # the conftest keeps every test's apart
    assert real(remote).parent == tmp_path / "h/.local/share/crowsnest/action-keys"


def test_holding_it_again_finds_the_first_and_another_text_is_refused(remote):
    first = _hold(remote)
    again = _hold(remote)
    assert again["reused"] is True and again["id"] == first["id"]
    with pytest.raises(intents.ActionTextDiffers, match="with another text") as err:
        _hold(remote, text="Something else entirely.")
    assert KEY not in str(err.value)
    assert read(remote, "intents", first["id"])["text"] == TEXT  # nothing changed
    assert _hold(remote, key="draft-13")["id"] != first["id"]


def test_hold_needs_a_courier_here_that_carries_the_store_with_that_action(remote):
    with pytest.raises(ValueError, match="no courier on this machine is carrying"):
        intents.hold_action("post", KEY, TEXT, store=remote, now=NOW)  # no marker
    courier.mark_courier(remote, ACTIONS, now=NOW - timedelta(minutes=11))
    with pytest.raises(ValueError, match=r"carrying .* \(last seen 11 min ago\)"):
        intents.hold_action("post", KEY, TEXT, store=remote, now=NOW)  # stale
    courier.mark_courier(remote, ACTIONS, now=NOW - timedelta(minutes=2))
    with pytest.raises(
        ValueError, match="the courier carrying this store has no action mail"
    ):
        intents.hold_action("mail", KEY, TEXT, store=remote, now=NOW)
    courier.mark_courier(remote, {"post": ("/no/such/tool",)}, now=NOW)
    with pytest.raises(ValueError, match="not an executable file on this machine"):
        intents.hold_action("post", KEY, TEXT, store=remote, now=NOW)
    assert not (remote / "intents").exists() or not list((remote / "intents").iterdir())
    assert _no_keys(remote)
    courier.mark_courier(remote, ACTIONS, now=NOW - timedelta(minutes=2))
    assert (
        intents.hold_action("post", KEY, TEXT, store=remote, now=NOW)["status"]
        == "queued"
    )


def test_the_courier_says_which_actions_it_carries_at_each_tick(remote, tmp_path):
    _tick(remote, tmp_path, actions={**ACTIONS, "gone": ("/no/such/tool",)})
    said = json.loads((_keys(remote) / courier.ACTION_MARKER).read_text())
    assert said == {
        "at": "2026-02-01T12:00:00Z",
        "actions": {"post": True, "gone": False},
        "courier": courier.courier_id(remote),
    }
    assert courier.ACTION_COURIER.match(said["courier"])
    assert (_keys(remote) / courier.ACTION_MARKER).stat().st_mode & 0o777 == 0o600


def test_only_a_fair_key_and_some_text_is_held(remote):
    for key in ("-rf", "", "a b", "x" * 201, "k;rm"):
        with pytest.raises(ValueError, match="key") as err:
            _hold(remote, key=key)
        assert not key or key not in str(err.value)
    with pytest.raises(ValueError, match="text on stdin"):
        _hold(remote, text="  ")
    assert not list((remote / "intents").glob("*.json"))
    assert _no_keys(remote)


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


def _config(tmp_path, remote, *, url=True):
    config = tmp_path / "config.toml"
    config.write_text(
        f"[courier]\nremote = '{remote}'\npage_key = '{PUBLIC}'\n"
        + ("approve_url = 'https://example.com/crowsnest/'\n" if url else "")
        + f"\n[courier.actions]\npost = ['{TOOL}', 'release']\n"
    )
    return config


def _cli_hold(monkeypatch, *args, text=TEXT):
    """``crowsnest intent hold ARGS``, ``text`` on stdin; its exit code."""
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    try:
        main(["intent", "hold", *args])
    except SystemExit as exc:
        return exc.code
    return 0


@pytest.fixture
def carried(remote, tmp_path, monkeypatch):
    """A config naming ``remote``, and a courier that carried it with ``ACTIONS`` a
    moment ago."""
    from datetime import datetime, timezone

    monkeypatch.setenv("CROWSNEST_CONFIG", str(_config(tmp_path, remote)))
    courier.mark_courier(remote, ACTIONS, now=datetime.now(timezone.utc))
    return remote


def test_the_cli_prints_the_link_then_the_id(carried, monkeypatch, capsys):
    assert _cli_hold(monkeypatch, "post", KEY) == 0
    out = capsys.readouterr().out
    link, intent = out.strip().splitlines()
    assert intent == intents.action_id("post", KEY)
    assert link == f"https://example.com/crowsnest/#approvals/{intent}"
    assert KEY not in out and read(carried, "intents", intent)["text"] == TEXT
    assert _cli_hold(monkeypatch, "post", KEY, "--json") == 0
    said = capsys.readouterr()
    assert json.loads(said.out) == {
        "id": intent,
        "link": link,
        "reused": True,
        "status": "queued",
    }
    assert KEY not in said.out + said.err


def test_the_cli_takes_no_source(carried, monkeypatch):
    assert _cli_hold(monkeypatch, "post", "k1", "--source", "claude-ai") != 0


def test_the_cli_without_a_page_prints_the_id_twice(
    remote, tmp_path, monkeypatch, capsys
):
    from datetime import datetime, timezone

    monkeypatch.setenv("CROWSNEST_CONFIG", str(_config(tmp_path, remote, url=False)))
    courier.mark_courier(remote, ACTIONS, now=datetime.now(timezone.utc))
    assert _cli_hold(monkeypatch, "post", KEY, "--store", str(remote)) == 0
    first, second = capsys.readouterr().out.strip().splitlines()
    assert first == second == intents.action_id("post", KEY)


@pytest.mark.parametrize(
    "marker, args, said",
    [
        (None, ("post", KEY), "no courier on this machine is carrying this store"),
        (4, ("post", KEY), "with actions (last seen 4 min ago): nothing was queued"),
        (0, ("mail", KEY), "the courier carrying this store has no action mail"),
        (0, ("post", "a b"), "an action's key is"),
    ],
)
def test_the_cli_refuses_with_exit_2_in_one_line_and_holds_nothing(
    remote, tmp_path, monkeypatch, capsys, marker, args, said
):
    from datetime import datetime, timezone

    monkeypatch.setenv("CROWSNEST_CONFIG", str(_config(tmp_path, remote)))
    if marker is not None:
        at = datetime.now(timezone.utc) - timedelta(minutes=marker)
        courier.mark_courier(remote, ACTIONS, now=at)
    assert _cli_hold(monkeypatch, *args) == 2
    err = capsys.readouterr().err.strip()
    assert len(err.splitlines()) == 1 and said in err and KEY not in err
    assert not (remote / "intents").exists() or not list((remote / "intents").iterdir())


def test_the_cli_exits_4_when_a_card_waits_with_another_text(
    carried, monkeypatch, capsys
):
    assert _cli_hold(monkeypatch, "post", KEY) == 0
    capsys.readouterr()
    assert _cli_hold(monkeypatch, "post", KEY, text="Something else.") == 4
    said = capsys.readouterr()
    assert said.out == "" and "with another text: nothing was changed" in said.err
    assert KEY not in said.err
    intent = intents.action_id("post", KEY)
    assert read(carried, "intents", intent)["text"] == TEXT


def test_the_cli_says_when_the_action_is_already_settled_and_exits_3(
    carried, tmp_path, monkeypatch, capsys
):
    intent = _approved(carried, tmp_path, Runner())
    assert read(carried, "intents", intent)["status"] == "done"
    for text in (TEXT, "Another text altogether."):  # settled first, whatever the text
        assert _cli_hold(monkeypatch, "post", KEY, text=text) == 3
        (line,) = capsys.readouterr().out.strip().splitlines()
        assert line == f"already done: approved {intent}: posted as 7"
    assert _cli_hold(monkeypatch, "post", KEY, "--json") == 3
    assert json.loads(capsys.readouterr().out)["status"] == "done"
    assert not (_keys(carried) / intent).exists()  # not kept again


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
    assert runner.calls == [([TOOL, "release", KEY], TEXT, 60.0)]
    doc = read(remote, "intents", intent)
    assert doc["status"] == "done" and doc["approval"]["state"] == "approved"
    assert doc["answer"] == f"approved {intent}: posted as 7"
    assert read(remote, "intents", "tap1")["status"] == "done"
    assert intents.status(intent, store=remote)["status"] == "done"
    assert pushes == [("An approved action ran", "An approved action ran")]
    assert not (_keys(remote) / intent).exists()  # settled: key forgotten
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
    assert not (_keys(remote) / intent).exists()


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
        (" ".join(KEY.split(":")[1][i : i + 4] for i in range(0, 32, 4)), "", 0),
        ("key " + "-".join(KEY.split(":")[1][i : i + 4] for i in range(0, 16, 4)), "", 0),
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
    assert not (_keys(remote) / intent).exists()


def test_decline_runs_nothing_and_forgets_the_key(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent, kind="decline", signed=False)
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    doc = read(remote, "intents", intent)
    assert runner.calls == [] and doc["status"] == "failed"
    assert doc["delivery"] == "declined" and "nothing was run" in doc["answer"]
    assert not (_keys(remote) / intent).exists()
    _nowhere_but_its_file(remote, tmp_path)


def test_expiry_runs_nothing(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    runner = Runner()
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(hours=13))
    doc = read(remote, "intents", intent)
    assert runner.calls == [] and doc["delivery"] == "expired"
    assert not (_keys(remote) / intent).exists()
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
    (_keys(remote) / got["id"]).unlink()  # held where another courier runs
    pushes: list = []
    _tick(remote, tmp_path, pushes=pushes)
    doc = read(remote, "intents", got["id"])
    assert doc["status"] == "failed" and doc["answer"] == courier.KEY_GONE
    assert pushes == []


def test_a_key_gone_by_run_time_runs_nothing(remote, tmp_path):
    intent, _ = _held(remote, tmp_path)
    _tap(remote, "tap1", intent)
    (_keys(remote) / intent).unlink()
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
    doc = read(remote, "intents", intent)
    assert doc["approval"]["state"] == "approved"
    assert doc["answer"] == courier.ACTION_SOON  # never "tap Approve or Decline"
    assert intents.status(intent, store=remote)["answer"] == courier.ACTION_SOON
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
    assert runner.calls == [([TOOL, "release", KEY], TEXT, 60.0)]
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


def _died_mid_run(remote, tmp_path, pid, *, start=None, actions=ACTIONS):
    """An approved action whose run was started by a courier that then stopped, its
    process ``pid`` (started at ``start``, by default as the system says): what the next
    tick finds."""
    from crowsnest.memory import dflt_started

    intent, _ = _held(remote, tmp_path, actions=actions)
    _tap(remote, "tap1", intent)
    with pytest.raises(Died):
        _tick(remote, tmp_path, runner=Runner(raises=Died()), actions=actions)
    path = tmp_path / "mirror" / courier.STATE_FILE
    state = json.loads(path.read_text())
    assert state["running"][intent]["tries"] == 1
    state["running"][intent].update(
        pid=pid, start=dflt_started(pid) if start is None else start
    )
    path.write_text(json.dumps(state))
    return intent


@needs_posix
def test_an_earlier_run_still_alive_is_waited_for_never_signalled_nor_run_beside(
    remote, tmp_path
):
    alive = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        intent = _died_mid_run(remote, tmp_path, alive.pid)
        runner = Runner()
        for later in (timedelta(seconds=30), timedelta(minutes=59)):  # however old
            _tick(remote, tmp_path, runner=runner, at=NOW + later)
            assert runner.calls == [] and alive.poll() is None
            doc = read(remote, "intents", intent)
            assert doc["status"] == "handed" and doc["approval"]["state"] == "approved"
            assert doc["answer"] == courier.ACTION_RUNNING
        # past ACTION_ORPHAN_WAIT_S: settled as it may have run, still without a signal
        _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=61))
        doc = read(remote, "intents", intent)
        assert doc["status"] == "failed" and doc["answer"] == courier.ACTION_UNKNOWN
        assert runner.calls == [] and alive.poll() is None
    finally:
        alive.kill()
        alive.wait()


@needs_posix
def test_an_orphaned_run_is_tried_again(remote, tmp_path):
    gone = subprocess.Popen(["true"], start_new_session=True)
    gone.wait()  # it no longer exists
    intent = _died_mid_run(remote, tmp_path, gone.pid)
    runner = Runner()
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    assert len(runner.calls) == 1
    assert read(remote, "intents", intent)["status"] == "done"


def _locking_tool(tmp_path):
    """A stand-in for a tool's ``release KEY``: a per-key lock, exit 75 when it is held,
    idempotent for a key (a second release says so and does nothing)."""
    return _script(
        tmp_path,
        "release-tool",
        "import fcntl, os, sys, time\n"
        "folder, wait, key = sys.argv[1], float(sys.argv[3]), sys.argv[-1]\n"
        "with open(os.path.join(folder, 'lock-' + key.replace(':', '_')), 'a') as fh:\n"
        "    try:\n"
        "        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "    except OSError:\n"
        "        print('another release of this draft is running', file=sys.stderr)\n"
        "        sys.exit(75)\n"
        "    if wait:\n"
        "        open(os.path.join(folder, 'holding'), 'w').write('lock held')\n"
        "    time.sleep(wait)\n"
        "    done = os.path.join(folder, 'published')\n"
        "    if os.path.exists(done):\n"
        "        print('already published')\n"
        "        sys.exit(0)\n"
        "    open(done, 'w').write('published once')\n"
        "    print('published')\n",
    )


@needs_posix
def test_a_courier_killed_mid_run_never_reads_failed_for_what_ran(remote, tmp_path):
    # The sequence: the courier dies during run 1, which lives on holding the tool's
    # lock; the next tick must neither start beside it nor take a busy exit as final.
    tool, folder = _locking_tool(tmp_path), tmp_path / "tool"
    folder.mkdir()
    actions = {"post": (str(tool), str(folder), "release", "0")}
    run1 = subprocess.Popen(
        [str(tool), str(folder), "release", "2", KEY], start_new_session=True
    )
    try:
        assert _wait_for((folder / "holding").exists)  # run 1 holds the tool's lock
        intent = _died_mid_run(remote, tmp_path, run1.pid, actions=actions)
        tick = {"runner": courier.run_command, "actions": actions}
        _tick(remote, tmp_path, at=NOW + timedelta(minutes=1), **tick)
        doc = read(remote, "intents", intent)
        assert doc["status"] == "handed" and doc["answer"] == courier.ACTION_RUNNING
        assert run1.wait(timeout=20) == 0  # run 1 ran, unseen by any courier
        _tick(remote, tmp_path, at=NOW + timedelta(minutes=2), **tick)
        doc = read(remote, "intents", intent)
        assert doc["status"] == "done"
        assert doc["answer"] == f"approved {intent}: already published"
        assert (folder / "published").read_text() == "published once"
    finally:
        if run1.poll() is None:
            run1.kill()
            run1.wait()


@needs_posix
def test_a_reused_pid_is_not_waited_for_and_a_busy_exit_is_never_final(remote, tmp_path):
    tool, folder = _locking_tool(tmp_path), tmp_path / "tool"
    folder.mkdir()
    actions = {"post": (str(tool), str(folder), "release", "0")}
    run1 = subprocess.Popen(
        [str(tool), str(folder), "release", "2", KEY], start_new_session=True
    )
    try:
        assert _wait_for((folder / "holding").exists)  # run 1 holds the tool's lock
        # the state names run 1's pid with another start: some other process's, once
        intent = _died_mid_run(
            remote, tmp_path, run1.pid, start="another-start", actions=actions
        )
        tick = {"runner": courier.run_command, "actions": actions}
        _tick(remote, tmp_path, at=NOW + timedelta(minutes=1), **tick)
        doc = read(remote, "intents", intent)  # run 2 met run 1's lock: exit 75
        assert doc["status"] == "handed" and doc["answer"] == courier.ACTION_SOON
        assert run1.poll() is None  # never signalled
        assert run1.wait(timeout=20) == 0
        _tick(remote, tmp_path, at=NOW + timedelta(minutes=2), **tick)
        doc = read(remote, "intents", intent)
        assert doc["status"] == "done"  # run 3, the last of the attempts
        assert (folder / "published").read_text() == "published once"
    finally:
        if run1.poll() is None:
            run1.kill()
            run1.wait()


def test_exit_75_is_retried_then_settled_as_unknown(remote, tmp_path):
    runner = Runner(code=courier.EX_TEMPFAIL, err="busy")
    intent = _approved(remote, tmp_path, runner)
    doc = read(remote, "intents", intent)
    assert doc["status"] == "handed" and doc["answer"] == courier.ACTION_SOON
    for minute in (1, 2):
        _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=minute))
    assert len(runner.calls) == courier.ACTION_ATTEMPTS
    doc = read(remote, "intents", intent)
    assert doc["status"] == "failed" and doc["answer"] == courier.ACTION_UNKNOWN


def _age(path, seconds):
    then = time.time() - seconds
    os.utime(path, (then, then))


def test_the_sweep_never_takes_a_waiting_cards_key(remote, tmp_path):
    waiting, _ = _held(remote, tmp_path)
    settled = _hold(remote, key="draft-9")["id"]
    _tick(remote, tmp_path)
    _tap(remote, "tap9", settled, kind="decline")
    _tick(remote, tmp_path)
    assert read(remote, "intents", settled)["status"] == "failed"
    courier.save_action_key(remote, settled, "draft-9")  # as if left behind
    missing = intents.action_id("post", "its-document-is-gone")
    unreadable = intents.action_id("post", "its-document-is-garbled")
    lost = intents.action_id("post", "a-day-and-more-ago")
    for intent in (missing, unreadable, lost):
        courier.save_action_key(remote, intent, "k-1")
    put(remote, "intents", unreadable, {"kind": "action"})
    (remote / "intents" / f"{unreadable}.json").write_text("{not json")
    tmp = _keys(remote) / f".{missing}.0a1b2c3d.tmp"
    tmp.write_text("k-1")
    for intent in (waiting, settled, missing, unreadable):
        _age(_keys(remote) / intent, courier.ACTION_KEY_SWEEP_AGE_S + 60)
    _age(tmp, courier.ACTION_KEY_SWEEP_AGE_S + 60)
    window = courier.DFLT_APPROVE_HOLD.total_seconds() + courier.ACTION_ORPHAN_WAIT_S
    _age(_keys(remote) / lost, window + 60)
    _tick(remote, tmp_path, at=NOW + timedelta(minutes=1))
    names = {p.name for p in _keys(remote).iterdir()}
    assert {waiting, missing, unreadable} <= names  # a card waits, or may: kept
    assert settled not in names and lost not in names and tmp.name not in names


def test_a_tick_without_actions_says_no_courier_carries_the_store(remote, tmp_path):
    _tick(remote, tmp_path)
    assert (_keys(remote) / courier.ACTION_MARKER).exists()
    _tick(remote, tmp_path, actions={}, page_key="")
    assert not (_keys(remote) / courier.ACTION_MARKER).exists()
    with pytest.raises(ValueError, match="no courier on this machine is carrying"):
        intents.hold_action("post", KEY, TEXT, store=remote, now=NOW)


def test_hold_removes_the_key_it_wrote_when_the_document_cannot_be_saved(
    remote, monkeypatch
):
    def cannot(path, body):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(intents, "_create", cannot)
    with pytest.raises(ValueError, match="could not queue the action"):
        _hold(remote)
    assert _no_keys(remote)


def test_action_timeout_is_capped_at_the_ticks_time_for_actions(remote, tmp_path):
    with pytest.raises(ValueError, match="at most 120 seconds"):
        _tick(remote, tmp_path, action_timeout=courier.ACTION_TICK_BUDGET_S + 1)


def test_a_retry_waits_action_timeout_after_the_previous_start(remote, tmp_path):
    runner = Runner(code=courier.EX_TEMPFAIL, err="busy")
    intent = _approved(remote, tmp_path, runner)  # first start at NOW
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(seconds=30))
    assert len(runner.calls) == 1  # too soon: not started again
    assert read(remote, "intents", intent)["answer"] == courier.ACTION_SOON
    _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(seconds=60))
    assert len(runner.calls) == 2


@needs_posix
def test_a_run_whose_start_time_could_not_be_read_is_still_waited_for(remote, tmp_path):
    alive = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        intent = _died_mid_run(remote, tmp_path, alive.pid, start="")
        runner = Runner()
        _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=5))
        assert runner.calls == [] and alive.poll() is None
        assert read(remote, "intents", intent)["answer"] == courier.ACTION_RUNNING
        _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=61))
        doc = read(remote, "intents", intent)
        assert doc["status"] == "failed" and doc["answer"] == courier.ACTION_UNKNOWN
        assert runner.calls == [] and alive.poll() is None
    finally:
        alive.kill()
        alive.wait()


@pytest.mark.parametrize(
    "line, key, leaks",
    [
        ("posted for 2026-02-01", "2026-02-01:9f8e7d6c5b4a", False),
        ("posted draft d7-1234567890", "d7-1234567890:9f8e7d6c5b4a", False),
        ("bad 9F8E 7D6C 5B4A", "2026-02-01:9f8e7d6c5b4a", True),
        ("bad 9f8e7d6c5b4a", "9f8e7d6c5b4a", True),
    ],
)
def test_redaction_compares_against_the_secret_part_of_the_key(line, key, leaks):
    assert courier.leaks_key(line, key) is leaks
    assert (courier.said_by_command(line, key) == "") is leaks


# --- two couriers, one store (``[courier] actions_store``) --------------------------
#
# Machine A's courier carries the store's messages (through its mirror); machine B,
# where the store's files live, holds an action in it and carries that action in an
# actions-only pass. Each machine has its own key folder, so its own courier id.


@contextmanager
def _on(tmp_path, machine):
    """Run as ``machine``: its own home, so its own key folders and courier ids."""
    real = courier.action_keys_dir.__wrapped__

    def keys_dir(store, *, home_=None):
        return real(store, home=tmp_path / f"home-{machine}")

    keys_dir.__wrapped__ = real
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(courier, "action_keys_dir", keys_dir)
        yield


def _tick_a(remote, tmp_path, *, at=NOW, actions=None, copy=None, **options):
    """Machine A: carries the store's messages, with no actions (or ``actions``)."""
    with _on(tmp_path, "a"):
        return courier.tick(
            str(remote),
            mirror=tmp_path / "mirror-a",
            copy=copy or courier.dir_copy,
            recap=fake_recap,
            live=fake_live,
            events_path=tmp_path / "events-a.jsonl",
            now=at,
            page_key=PUBLIC,
            actions=actions or {},
            run_action=Runner(),
            announce=lambda *a, **k: True,
            **options,
        )


def _pass_b(remote, tmp_path, *, runner=None, at=NOW, pushes=None, hold=None):
    """Machine B: the actions-only pass over the same store, with ``ACTIONS``."""
    sent = [] if pushes is None else pushes
    with _on(tmp_path, "b"):
        return courier.tick(
            str(remote),
            mirror=tmp_path / "mirror-b",
            copy=courier.dir_copy,
            events_path=tmp_path / "events-b.jsonl",
            now=at,
            page_key=PUBLIC,
            actions=ACTIONS,
            run_action=runner or Runner(),
            announce=lambda title, body, **_: sent.append((title, body)) or True,
            only_actions=True,
            **({"approve_hold": hold} if hold else {}),
        )


def _hold_b(remote, tmp_path, *, key=KEY):
    with _on(tmp_path, "b"):
        return intents.hold_action("post", key, TEXT, store=remote, now=NOW)


def _bytes(remote, doc_id):
    return (remote / "intents" / f"{doc_id}.json").read_bytes()


def test_two_couriers_one_store_each_keeps_to_its_own(remote, tmp_path):
    from test_courier import _HOME, _board, _session

    _HOME[0] = tmp_path / "claude-home"  # a home that takes messages, as test_courier's
    _HOME[0].mkdir()
    (_HOME[0] / "settings.json").write_text('{"crossSessionInbound": "accept"}')

    put(
        remote,
        "intents",
        "m1",
        {"kind": "tell", "session": "fixer", "text": "rebase", "status": "queued"}
        | {"source": "console"},
    )
    find, sent, deliver = _board({"fixer": _session("fixer")})
    a = {"deliver_intents": True, "find": find, "deliver": deliver}
    _pass_b(remote, tmp_path)  # says it carries the store, with ACTIONS
    assert (
        _bytes(remote, "m1")
        == json.dumps(
            {"kind": "tell", "session": "fixer", "text": "rebase", "status": "queued"}
            | {"source": "console"}
        ).encode()
    )  # never touched by B's pass
    _tick_a(remote, tmp_path, **a)  # A delivers its message
    assert read(remote, "intents", "m1")["delivery"] == "delivered" and len(sent) == 1
    message = _bytes(remote, "m1")

    intent = _hold_b(remote, tmp_path)["id"]
    with _on(tmp_path, "b"):
        assert read(remote, "intents", intent)["action"] == {
            "name": "post",
            "courier": courier.courier_id(remote),
        }
    held = _bytes(remote, intent)
    _tick_a(remote, tmp_path, at=NOW + timedelta(seconds=10), **a)
    assert _bytes(remote, intent) == held  # A never writes B's action

    pushes: list = []
    _pass_b(remote, tmp_path, at=NOW + timedelta(seconds=20), pushes=pushes)
    doc = read(remote, "intents", intent)
    assert doc["status"] == "handed" and doc["approval"]["state"] == "pending"
    assert pushes == [(courier.ACTION_TITLE, courier.PUSH_BODY)]
    assert _bytes(remote, "m1") == message  # B never writes A's message
    pending = _bytes(remote, intent)
    _tick_a(remote, tmp_path, at=NOW + timedelta(seconds=30), **a)
    assert _bytes(remote, intent) == pending

    _tap(remote, "tap1", intent)
    tap = _bytes(remote, "tap1")
    _tick_a(remote, tmp_path, at=NOW + timedelta(seconds=40), **a)
    assert _bytes(remote, "tap1") == tap  # still queued, for B
    assert _bytes(remote, intent) == pending

    runner = Runner()
    _pass_b(remote, tmp_path, runner=runner, at=NOW + timedelta(seconds=50))
    assert runner.calls == [([TOOL, "release", KEY], TEXT, 60.0)]
    doc = read(remote, "intents", intent)
    assert doc["status"] == "done" and doc["answer"] == f"approved {intent}: posted as 7"
    assert read(remote, "intents", "tap1")["status"] == "done"
    assert _bytes(remote, "m1") == message
    done = _bytes(remote, intent)
    _tick_a(remote, tmp_path, at=NOW + timedelta(seconds=60), **a)
    _pass_b(remote, tmp_path, runner=runner, at=NOW + timedelta(seconds=70))
    assert _bytes(remote, intent) == done and len(runner.calls) == 1
    assert len(sent) == 1  # A delivered its message once


def test_a_courier_with_other_actions_leaves_another_couriers_action_alone(
    remote, tmp_path
):
    _pass_b(remote, tmp_path)
    intent = _hold_b(remote, tmp_path)["id"]
    held = _bytes(remote, intent)
    other = {"mail": (TOOL, "send")}
    _tick_a(remote, tmp_path, actions=other)  # A carries actions of its own
    assert _bytes(remote, intent) == held
    with _on(tmp_path, "a"):
        a_id = courier.courier_id(remote)
    with _on(tmp_path, "b"):
        assert courier.courier_id(remote) != a_id  # two machines, two couriers


def test_a_forged_courier_id_is_not_this_couriers_even_with_its_key_here(
    remote, tmp_path
):
    _pass_b(remote, tmp_path)
    forged = intents.action_id("post", "draft-77")
    doc = {
        "kind": "action",
        "session": "",
        "home": "",
        "text": TEXT,
        "action": {"name": "post", "courier": "f" * 16},
        "at": "2026-02-01T12:00:00.000Z",
        "status": "queued",
        "source": "action",
    }
    put(remote, "intents", forged, doc)
    with _on(tmp_path, "b"):
        courier.save_action_key(remote, forged, "draft-77")
    before = _bytes(remote, forged)
    runner = Runner()
    _pass_b(remote, tmp_path, runner=runner)
    assert _bytes(remote, forged) == before  # not its own: untouched
    put(remote, "intents", forged, {**doc, "status": "handed", "delivery": "approval"})
    put(
        remote,
        "intents",
        forged,
        {
            **doc,
            "status": "handed",
            "delivery": "approval",
            "approval": {
                "state": "pending",
                "asked_at": "2026-02-01T12:00:00Z",
                "expires_at": "2026-02-02T00:00:00Z",
            },
        },
    )
    _tap(remote, "tap1", forged)
    tap = _bytes(remote, "tap1")
    _pass_b(remote, tmp_path, runner=runner, at=NOW + timedelta(minutes=1))
    _tick_a(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert runner.calls == [] and _bytes(remote, "tap1") == tap


def test_an_action_naming_no_courier_is_carried_as_before(remote, tmp_path):
    legacy = intents.action_id("post", KEY)
    put(
        remote,
        "intents",
        legacy,
        {
            "kind": "action",
            "session": "",
            "home": "",
            "text": TEXT,
            "action": {"name": "post"},
            "at": "2026-02-01T12:00:00.000Z",
            "status": "queued",
            "source": "action",
        },
    )
    courier.save_action_key(remote, legacy, KEY)
    before = _bytes(remote, legacy)
    _pass_b(remote, tmp_path)  # an actions-only pass takes only what names it
    assert _bytes(remote, legacy) == before
    _tick(remote, tmp_path)  # the courier carrying the store as before holds it
    assert read(remote, "intents", legacy)["approval"]["state"] == "pending"
    _tap(remote, "tap1", legacy)
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)
    assert len(runner.calls) == 1
    assert read(remote, "intents", legacy)["status"] == "done"


def test_an_actions_only_pass_writes_nothing_but_its_own_actions(remote, tmp_path):
    _pass_b(remote, tmp_path)
    for collection in ("live", "console", "attention"):
        assert not (remote / collection).exists()
    state = json.loads((tmp_path / "mirror-b" / courier.STATE_FILE).read_text())
    assert "exported" in state  # its own state, in its own mirror


def test_a_push_carries_back_only_what_the_tick_wrote(remote, tmp_path):
    # B rewrites its action in the store while A's tick runs, with a clock behind A's:
    # A, which only read that document, must never push its copy over B's.
    _pass_b(remote, tmp_path)
    intent = _hold_b(remote, tmp_path)["id"]
    _tick_a(remote, tmp_path)
    path = remote / "intents" / f"{intent}.json"
    seen = path.stat().st_mtime
    b_wrote = {**read(remote, "intents", intent), "answer": "B's word"}

    def copy(src, dst, collection):
        if dst == str(remote) and not getattr(copy, "done", False):
            copy.done = True
            path.write_text(json.dumps(b_wrote), encoding="utf-8")
            os.utime(path, (seen - 100, seen - 100))  # B's clock is behind
        courier.dir_copy(src, dst, collection)

    _tick_a(remote, tmp_path, at=NOW + timedelta(minutes=1), copy=copy)
    assert copy.done and read(remote, "intents", intent) == b_wrote


def test_a_push_that_fails_is_carried_by_the_next_tick(remote, tmp_path):
    put(
        remote,
        "intents",
        "n0",
        {"kind": "recap", "session": "fixer", "status": "queued"},
    )

    def down(src, dst, collection):
        if dst == str(remote):
            raise ValueError("the store is out of reach")
        courier.dir_copy(src, dst, collection)

    with pytest.raises(ValueError, match="out of reach"):
        _tick_a(remote, tmp_path, copy=down)
    assert read(remote, "intents", "n0")["status"] == "queued"
    _tick_a(remote, tmp_path, at=NOW + timedelta(minutes=1))
    assert read(remote, "intents", "n0")["status"] == "done"
    assert not any((tmp_path / "mirror-a" / courier.OUTBOX).rglob("*.json"))


def test_each_store_has_its_own_mirror(remote, tmp_path, monkeypatch):
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    other = tmp_path / "server" / "db2"
    other.mkdir(parents=True)
    assert courier.dflt_mirror(remote) != courier.dflt_mirror(other)
    put(
        remote, "intents", "n0", {"kind": "recap", "session": "fixer", "status": "queued"}
    )
    for store in (remote, other):
        courier.tick(
            str(store),
            copy=courier.dir_copy,
            recap=fake_recap,
            live=fake_live,
            events_path=tmp_path / "events.jsonl",
            now=NOW,
        )
    assert read(remote, "intents", "n0")["status"] == "done"
    assert not (other / "intents" / "n0.json").exists()  # never copied across
    assert (courier.dflt_mirror(remote) / "intents" / "n0.json").exists()
    assert not (courier.dflt_mirror(other) / "intents" / "n0.json").exists()


def _legacy(tmp_path, monkeypatch, state=None):
    """The mirror the courier kept before mirrors were per store, with its state."""
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    legacy = tmp_path / "data" / "courier" / "mirror"
    (legacy / "intents").mkdir(parents=True)
    (legacy / courier.STATE_FILE).write_text(json.dumps(state or {"posted": ["n1"]}))
    return legacy


def test_the_old_shared_mirror_goes_to_the_first_store_that_ticks(tmp_path, monkeypatch):
    legacy = _legacy(tmp_path, monkeypatch)
    first = courier.dflt_mirror("box:/srv/db")
    assert json.loads((first / courier.STATE_FILE).read_text()) == {"posted": ["n1"]}
    assert legacy.is_symlink() and legacy.resolve() == first.resolve()
    second = courier.dflt_mirror("box:/srv/other")  # a link is never taken over
    assert second != first and not (second / courier.STATE_FILE).exists()
    assert legacy.resolve() == first.resolve()


@needs_posix
def test_the_old_mirror_is_not_taken_while_a_tick_holds_it(tmp_path, monkeypatch):
    # A courier of the old code ticks in the old mirror: the new one waits for it.
    legacy = _legacy(tmp_path, monkeypatch)
    with courier._locked(legacy) as old_tick:
        assert old_tick
        assert courier.dflt_mirror("box:/srv/db") == legacy  # its lock decides
        assert not legacy.is_symlink()
        got = courier.tick("box:/srv/db", copy=lambda *a: None, now=NOW)
        assert got["locked"] == 1  # no second tick on the same store
    mine = courier.dflt_mirror("box:/srv/db")  # free: taken over now
    assert mine != legacy and legacy.is_symlink()


@needs_posix
def test_an_old_courier_still_running_shares_the_new_mirrors_lock(tmp_path, monkeypatch):
    legacy = _legacy(tmp_path, monkeypatch)
    mine = courier.dflt_mirror("box:/srv/db")
    with courier._locked(mine) as new_tick, courier._locked(legacy) as old_tick:
        assert new_tick and not old_tick  # one lock: never two ticks on one store


def test_a_write_the_old_code_could_not_push_is_pushed_after_the_move(
    remote, tmp_path, monkeypatch
):
    legacy = _legacy(tmp_path, monkeypatch, state={})
    put(
        remote, "intents", "n0", {"kind": "recap", "session": "fixer", "status": "queued"}
    )
    os.utime(remote / "intents" / "n0.json", (1_000_000, 1_000_000))
    (legacy / "intents" / "n0.json").write_text(  # answered, then the push failed
        json.dumps({"kind": "recap", "session": "fixer", "status": "done", "answer": "x"})
    )
    courier.tick(
        str(remote),
        copy=courier.dir_copy,
        recap=fake_recap,
        live=fake_live,
        events_path=tmp_path / "e.jsonl",
        now=NOW,
    )
    assert read(remote, "intents", "n0")["status"] == "done"


def test_a_page_document_the_store_lost_is_put_back(remote, tmp_path):
    _tick(remote, tmp_path, actions={})
    limits = remote / "console" / "limits.json"
    assert limits.exists()
    os.rename(limits, tmp_path / "gone-limits.json")  # the store was restored
    _tick(remote, tmp_path, actions={}, at=NOW + timedelta(minutes=1))
    assert limits.exists()


def test_answers_and_approvals_look_only_in_the_configured_stores_mirrors(
    remote, tmp_path, monkeypatch
):
    from crowsnest import records

    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    config = tmp_path / "config.toml"
    config.write_text("[courier]\nremote = 'box:/srv/db2'\n")
    monkeypatch.setenv("CROWSNEST_CONFIG", str(config))
    for store in ("box:/srv/db2", "box:/srv/elsewhere"):
        mirror = courier.dflt_mirror(store)
        (mirror / "intents").mkdir(parents=True)
    mirror = courier.dflt_mirror("box:/srv/db2")
    (mirror / "intents" / "n7.json").write_text(json.dumps({"kind": "ask"}))
    other = courier.dflt_mirror("box:/srv/elsewhere")
    (other / "intents" / "n8.json").write_text(json.dumps({"kind": "ask"}))
    assert courier.all_mirrors() == [mirror]
    courier.answer("n7", "green")
    assert json.loads((mirror / "intents" / "n7.json").read_text())["answer"] == "green"
    assert (mirror / courier.OUTBOX / "intents" / "n7.json").exists()  # to be pushed
    with pytest.raises(KeyError):
        courier.answer("n8", "green")  # a store this machine no longer carries
    assert records._approvals("x") == []


# --- what no courier will run is settled, never left waiting ------------------------


def test_a_card_held_here_before_the_actions_moved_is_failed_with_its_taps(
    remote, tmp_path
):
    intent, _ = _held(remote, tmp_path)  # held, pending, for this courier
    _tap(remote, "tap1", intent)
    queued = _hold(remote, key="d7:" + "cd34" * 8)["id"]  # held, never ticked
    runner = Runner()
    _tick(remote, tmp_path, actions={}, runner=runner, at=NOW + timedelta(minutes=1))
    for doc_id in (intent, queued):
        doc = read(remote, "intents", doc_id)
        assert doc["status"] == "failed" and doc["answer"] == courier.ACTION_MOVED
    assert read(remote, "intents", "tap1")["status"] == "failed"
    assert runner.calls == []
    assert read(remote, "intents", intent)["approval"]["state"] == "failed"
    assert intents.held(store=remote) == []  # no longer waits in Approvals


@pytest.mark.parametrize("bad", ["../../x", "F" * 16, 7, ""])
def test_an_action_whose_courier_is_not_a_courier_id_is_nobodys(remote, tmp_path, bad):
    intent = intents.action_id("post", KEY)
    doc = {
        "kind": "action",
        "session": "",
        "home": "",
        "text": TEXT,
        "action": {"name": "post", "courier": bad},
        "at": "2026-02-01T12:00:00.000Z",
        "status": "handed",
        "delivery": "approval",
        "approval": {"state": "pending", "expires_at": "2026-02-02T00:00:00Z"},
        "source": "action",
    }
    put(remote, "intents", intent, doc)
    courier.save_action_key(remote, intent, KEY)
    _tap(remote, "tap1", intent)
    before = _bytes(remote, intent)
    _pass_b(remote, tmp_path)  # an actions-only pass takes only its own
    assert _bytes(remote, intent) == before
    runner = Runner()
    _tick(remote, tmp_path, runner=runner)  # a normal tick fails it at once
    got = read(remote, "intents", intent)
    assert got["status"] == "failed" and got["answer"] == courier.NOT_AN_ACTION
    assert intents.held(store=remote) == []  # no longer waits in Approvals
    assert read(remote, "intents", "tap1")["status"] == "failed"
    assert runner.calls == []


def test_another_couriers_card_expires_only_past_its_owners_deadline_and_a_margin(
    remote, tmp_path
):
    # The owner (B) holds for 72 h; A, carrying the same store, holds for 1 h: A's own
    # window never decides B's card, only B's deadline (in the document) and a margin.
    owners = timedelta(hours=72)
    _pass_b(remote, tmp_path, hold=owners)
    intent = _hold_b(remote, tmp_path)["id"]
    _pass_b(remote, tmp_path, hold=owners)  # held: pending until NOW + 72 h; B is gone
    _tap(remote, "tap1", intent)
    pending, tap = _bytes(remote, intent), _bytes(remote, "tap1")
    a_hold = timedelta(hours=1)  # and A's margin: max(1 h, 1 h)
    for at in (NOW + timedelta(hours=2), NOW + owners + a_hold - timedelta(minutes=1)):
        _tick_a(remote, tmp_path, at=at, approve_hold=a_hold)
        assert _bytes(remote, intent) == pending and _bytes(remote, "tap1") == tap
    _tick_a(
        remote,
        tmp_path,
        at=NOW + owners + a_hold + timedelta(minutes=1),
        approve_hold=a_hold,
    )
    doc = read(remote, "intents", intent)
    assert doc["status"] == "failed" and doc["approval"]["state"] == "expired"
    assert read(remote, "intents", "tap1")["answer"] == f"{intent} was already expired"


def _foreign(remote, **fields):
    """An action another courier holds, written as its ``intent hold`` would."""
    intent = intents.action_id("post", KEY)
    put(
        remote,
        "intents",
        intent,
        {
            "kind": "action",
            "session": "",
            "home": "",
            "text": TEXT,
            "action": {"name": "post", "courier": "0123456789abcdef"},
            "at": "2026-02-01T12:00:00.000Z",
            "status": "queued",
            "source": "action",
            **fields,
        },
    )
    return intent


def test_another_couriers_card_with_no_time_is_left(remote, tmp_path):
    intent = _foreign(remote, at="soon")
    before = _bytes(remote, intent)
    _tick_a(remote, tmp_path, at=NOW + timedelta(days=400))
    assert _bytes(remote, intent) == before


def test_another_couriers_card_never_held_waits_the_longest_window(remote, tmp_path):
    intent = _foreign(remote)
    before = _bytes(remote, intent)
    longest = timedelta(hours=courier.MAX_APPROVE_HOURS)
    margin = courier.DFLT_APPROVE_HOLD  # A's: max(12 h, 1 h)
    _tick_a(remote, tmp_path, at=NOW + longest + margin - timedelta(minutes=1))
    assert _bytes(remote, intent) == before
    _tick_a(remote, tmp_path, at=NOW + longest + margin + timedelta(minutes=1))
    assert read(remote, "intents", intent)["approval"]["state"] == "expired"


@pytest.mark.parametrize("state", ["approved", "declined", "expired"])
def test_another_couriers_card_no_longer_pending_is_left(remote, tmp_path, state):
    intent = _foreign(
        remote,
        status="handed",
        delivery="approval",
        approval={"state": state, "expires_at": "2026-02-01T13:00:00Z"},
    )
    before = _bytes(remote, intent)
    _tick_a(remote, tmp_path, at=NOW + timedelta(days=30))
    assert _bytes(remote, intent) == before


def test_an_owner_alive_expires_its_own_card_first(remote, tmp_path):
    _pass_b(remote, tmp_path)
    intent = _hold_b(remote, tmp_path)["id"]
    _pass_b(remote, tmp_path)
    late = NOW + courier.DFLT_APPROVE_HOLD + timedelta(minutes=1)
    _tick_a(remote, tmp_path, at=late)
    assert read(remote, "intents", intent)["approval"]["state"] == "pending"
    _pass_b(remote, tmp_path, at=late)  # its owner's window: it expires it
    expired = _bytes(remote, intent)
    assert read(remote, "intents", intent)["approval"]["state"] == "expired"
    _tick_a(remote, tmp_path, at=late + 2 * courier.DFLT_APPROVE_HOLD)
    assert _bytes(remote, intent) == expired


def test_a_card_whose_courier_lost_its_id_expires_and_never_runs(remote, tmp_path):
    intent = _hold(remote)["id"]
    _tick(remote, tmp_path)
    idf = courier.action_keys_dir(remote) / courier.ACTION_COURIER_FILE
    os.rename(idf, tmp_path / "moved-courier-id")  # a home restored without it
    _tap(remote, "tap1", intent)
    runner = Runner()
    for hours in (0, 30):
        _tick(remote, tmp_path, runner=runner, at=NOW + timedelta(hours=hours, minutes=1))
    assert runner.calls == []
    assert read(remote, "intents", intent)["approval"]["state"] == "expired"
    assert read(remote, "intents", "tap1")["status"] == "failed"


def test_hold_never_reuses_a_card_another_courier_holds(remote, tmp_path):
    _pass_b(remote, tmp_path)
    _hold_b(remote, tmp_path)  # B's card waits for this key
    with _on(tmp_path, "a"):
        courier.mark_courier(remote, ACTIONS, now=NOW)  # A carries it with post too
        with pytest.raises(intents.ActionTextDiffers, match="another courier"):
            intents.hold_action("post", KEY, TEXT, store=remote, now=NOW)


def _store_config(tmp_path, remote, store):
    config = tmp_path / "config.toml"
    config.write_text(
        f"[courier]\nremote = '{remote}'\npage_key = '{PUBLIC}'\n"
        f"actions_store = '{store}'\n"
        f"\n[courier.actions]\npost = ['{TOOL}', 'release']\n"
    )
    return config


def test_intent_hold_defaults_to_the_actions_store(remote, tmp_path, monkeypatch):
    store = tmp_path / "approvals-db"
    store.mkdir()
    monkeypatch.setenv("CROWSNEST_CONFIG", str(_store_config(tmp_path, remote, store)))
    from datetime import datetime, timezone

    courier.mark_courier(store, ACTIONS, now=datetime.now(timezone.utc))
    assert _cli_hold(monkeypatch, "post", KEY) == 0
    intent = intents.action_id("post", KEY)
    assert read(store, "intents", intent)["action"]["courier"] == courier.courier_id(
        store
    )
    assert not (remote / "intents" / f"{intent}.json").exists()


def test_the_courier_carries_actions_in_the_actions_store_and_none_in_remote(
    remote, tmp_path, monkeypatch
):
    from crowsnest import tools

    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    store = tmp_path / "approvals-db"
    store.mkdir()
    config = _store_config(tmp_path, remote, store)
    stray = intents.action_id("post", "draft-9")
    put(
        remote,
        "intents",
        stray,
        {
            "kind": "action",
            "session": "",
            "home": "",
            "text": TEXT,
            "action": {"name": "post"},
            "at": "2026-02-01T12:00:00.000Z",
            "status": "queued",
            "source": "action",
        },
    )
    tools.courier(config=config, events_path=tmp_path / "events.jsonl")
    assert read(remote, "intents", stray)["status"] == "failed"
    assert read(remote, "intents", stray)["answer"].startswith(
        "no action post is configured"
    )
    said = json.loads((_keys(store) / courier.ACTION_MARKER).read_text())
    assert said["actions"] == {"post": True}  # the actions pass marked its store
    assert not (_keys(remote) / courier.ACTION_MARKER).exists()
    intent = intents.hold_action("post", KEY, TEXT, store=store)["id"]
    tools.courier(config=config, events_path=tmp_path / "events.jsonl")
    assert read(store, "intents", intent)["approval"]["state"] == "pending"
    assert not (store / "live").exists() and not (store / "console").exists()


def test_the_actions_pass_runs_when_the_main_tick_fails(remote, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from crowsnest import ownermark, tools

    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    store = tmp_path / "approvals-db"
    store.mkdir()
    ran = tmp_path / "ran"
    tool = _script(tmp_path, "tool", f"open({str(ran)!r}, 'w').write('yes')\n")
    config = tmp_path / "config.toml"
    config.write_text(
        f"[courier]\nremote = '{remote}'\npage_key = '{PUBLIC}'\n"
        f"actions_store = '{store}'\n\n[courier.actions]\npost = ['{tool}']\n"
    )

    def down(src, dst, collection):
        raise ValueError("the remote store is out of reach")

    events = tmp_path / "events.jsonl"
    tools.courier(config=config, events_path=events)
    intent = intents.hold_action("post", KEY, TEXT, store=store)["id"]
    tools.courier(config=config, events_path=events)
    approve = {**_the_pages_approve(intent, read(store, "intents", intent))}
    approve["mark"] = ownermark.sign(approve, PRIVATE, now=datetime.now(timezone.utc))
    put(store, "intents", "tap1", approve)
    with pytest.raises(ValueError, match="out of reach"):
        tools.courier(config=config, copy=down, events_path=events)
    courier.check_courier(store, "post", now=datetime.now(timezone.utc))  # fresh
    assert read(store, "intents", intent)["status"] == "done"
    assert ran.read_text() == "yes"


def _two_stores(tmp_path, remote):
    store = tmp_path / "approvals-db"
    store.mkdir()
    config = tmp_path / "config.toml"
    config.write_text(
        f"[courier]\nremote = '{remote}'\npage_key = '{PUBLIC}'\n"
        f"actions_store = '{store}'\n\n[courier.actions]\npost = ['{TOOL}']\n"
    )
    return config


@pytest.mark.parametrize(
    "fails, raised", [({"main", "pass"}, "main"), ({"pass"}, "pass"), ({"main"}, "main")]
)
def test_the_main_ticks_error_is_raised_and_the_passs_logged(
    remote, tmp_path, monkeypatch, fails, raised
):
    from crowsnest import hook, tools

    logged: list = []
    monkeypatch.setattr(hook, "log_failure", logged.append)
    calls = []

    def tick(where, **options):
        which = "pass" if options.get("only_actions") else "main"
        calls.append(which)
        if which in fails:
            raise RuntimeError(which)
        return {"answered": 1}

    monkeypatch.setattr(courier, "tick", tick)
    with pytest.raises(RuntimeError) as err:
        tools.courier(config=_two_stores(tmp_path, remote))
    assert str(err.value) == raised and calls == ["main", "pass"]
    assert [line for line in logged if "actions pass" in line] == (
        ["courier: the actions pass failed too: RuntimeError"]
        if fails == {"main", "pass"}
        else []
    )


def test_a_link_that_could_not_be_made_is_said_and_made_at_a_later_tick(
    tmp_path, monkeypatch
):
    from crowsnest import hook

    legacy = _legacy(tmp_path, monkeypatch)
    logged: list = []
    monkeypatch.setattr(hook, "log_failure", logged.append)
    real = os.rename
    old_tick = ExitStack()

    def rename(src, dst):  # a courier of the old code makes its folder again, and ticks
        real(src, dst)
        os.makedirs(src)
        assert old_tick.enter_context(courier._locked(Path(src)))

    monkeypatch.setattr(os, "rename", rename)
    with old_tick:
        mine = courier.dflt_mirror("box:/srv/db")
    monkeypatch.setattr(os, "rename", real)
    assert not legacy.is_symlink() and any("linked at" in line for line in logged)
    assert courier.dflt_mirror("box:/srv/db") == mine  # the next tick
    assert legacy.is_symlink() and legacy.resolve() == mine.resolve()


def test_an_old_mirror_in_use_again_is_said_not_replaced(tmp_path, monkeypatch):
    from crowsnest import hook

    legacy = _legacy(tmp_path, monkeypatch)
    mine = courier.dflt_mirror("box:/srv/db")
    os.rename(legacy, tmp_path / "old-link")  # an older courier made it again, and ticks
    (legacy / "intents").mkdir(parents=True)
    logged: list = []
    monkeypatch.setattr(hook, "log_failure", logged.append)
    assert courier.dflt_mirror("box:/srv/db") == mine
    assert not legacy.is_symlink() and (legacy / "intents").is_dir()
    assert any("in use again" in line for line in logged)
