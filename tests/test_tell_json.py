"""``crowsnest tell --json`` and its exit statuses (#564): a caller acts on the outcome
without reading English."""

from __future__ import annotations

import json
from functools import partial
from types import SimpleNamespace

import pytest
from fixtures import alive, demo_home

from crowsnest import switchboard, tools
from crowsnest.__main__ import main


@pytest.fixture
def home(tmp_path, monkeypatch):
    from crowsnest.registry import live_sessions

    monkeypatch.setattr(tools, "live_sessions", partial(live_sessions, is_alive=alive))
    sent = []
    monkeypatch.setattr(switchboard, "socket_post", lambda s, text: sent.append(s.label))
    return SimpleNamespace(path=str(demo_home(tmp_path)), sent=sent)


def run(capsys, *argv):
    try:
        out = main(["tell", *argv])
        code = 0
    except SystemExit as exc:
        code = exc.code
        out = None
    captured = capsys.readouterr()
    return code, (captured.out + (out or "")).strip(), captured.err.strip()


def test_told_prints_what_tools_tell_returns(home, capsys):
    code, out, _ = run(capsys, "fixer", "--text", "hi", "--home", home.path, "--json")
    got = json.loads(out)
    assert code == 0 and got["told"] is True
    assert {"to", "status", "sender", "at", "inbound"} <= set(got)
    assert got["to"] == "fixer" and got["status"] == "idle" and home.sent == ["fixer"]


@pytest.mark.parametrize(
    "name, reason, status",
    [
        ("nobody", "no_session", 67),
        ("parser", "busy", 75),
        ("shipper", "waiting", 80),
    ],
)
def test_each_refusal_has_its_reason_and_exit_status(home, capsys, name, reason, status):
    code, out, err = run(capsys, name, "--text", "hi", "--home", home.path, "--json")
    got = json.loads(out)
    assert code == status
    assert got["told"] is False and got["reason"] == reason and got["to"] == name
    assert got["why"] and not err and home.sent == []
    code, out, err = run(capsys, name, "--text", "hi", "--home", home.path)
    assert code == status and not out and err.startswith("crowsnest: ")


def test_busy_ok_delivers_to_a_busy_session(home, capsys):
    code, out, _ = run(
        capsys, "parser", "--text", "hi", "--home", home.path, "--busy-ok", "--json"
    )
    assert code == 0 and json.loads(out)["status"] == "busy"


def test_another_machine_is_elsewhere(home, capsys, monkeypatch):
    def far(session, text):
        raise switchboard.Refused("runs on another machine", reason=switchboard.ELSEWHERE)

    monkeypatch.setattr(switchboard, "socket_post", far)
    code, out, _ = run(capsys, "fixer", "--text", "hi", "--home", home.path, "--json")
    assert code == 68 and json.loads(out)["reason"] == "elsewhere"


def test_any_other_refusal_exits_2(home, capsys):
    code, out, _ = run(capsys, "fixer", "--text", " ", "--home", home.path, "--json")
    assert code == 2 and json.loads(out)["reason"] == "refused"


def test_the_plain_answer_is_unchanged(home, capsys):
    code, out, _ = run(
        capsys, "fixer", "--text", "hi", "--home", home.path, "--sender", "cn"
    )
    assert code == 0 and out.startswith("told fixer (idle), as cn")


def test_an_ambiguous_name_is_not_no_session():
    from crowsnest.__main__ import _tell_refusal

    assert _tell_refusal(tools.AmbiguousSession("x")) == ("ambiguous", 2)
    assert _tell_refusal(tools.NoSuchSession("x")) == ("no_session", 67)
    assert _tell_refusal(KeyError("unknown home")) == ("refused", 2)
    assert _tell_refusal(switchboard.MarkRefused("no")) == ("mark", switchboard.EX_NOPERM)


def test_the_transport_names_another_machine():
    from dataclasses import replace

    from crowsnest.registry import LiveSession

    s = LiveSession(1, "id", "w", "/w", "interactive", "idle", "", 0, 0, False, "", "")
    other = replace(s, socket="/x.sock", pid_domain="linux:someboot:pid:[1]")
    if switchboard.is_local(other.pid_domain):
        pytest.skip("this host is the other machine")
    with pytest.raises(switchboard.Refused) as got:
        switchboard.socket_post(other, "x", confirm=lambda s: True)
    assert got.value.reason == switchboard.ELSEWHERE
