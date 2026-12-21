"""``crowsnest tell`` and a home that does not ``accept`` peer messages (#618): the socket
takes the message, but the session may hold it for its person or drop it unread, so the
sender is told, and ``--require-accept`` refuses instead of sending."""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from fixtures import alive, demo_home

from crowsnest import switchboard, tools
from crowsnest.__main__ import main


@pytest.fixture
def home(tmp_path, monkeypatch):
    from crowsnest.registry import live_sessions

    def is_alive(pid):
        return alive(pid) or pid == 104  # the far session a test adds

    monkeypatch.setattr(tools, "live_sessions", partial(live_sessions, is_alive=is_alive))
    sent = []
    monkeypatch.setattr(switchboard, "socket_post", lambda s, text: sent.append(s.label))
    path = demo_home(tmp_path)
    return SimpleNamespace(
        path=str(path), sent=sent, settings=Path(path) / "settings.json"
    )


def run(capsys, *argv):
    try:
        out = main(["tell", *argv])
        code = 0
    except SystemExit as exc:
        code = exc.code
        out = None
    captured = capsys.readouterr()
    return code, (captured.out + (out or "")).strip(), captured.err.strip()


@pytest.mark.parametrize("settings", [None, {}, {"crossSessionInbound": "ask"}])
def test_a_home_that_does_not_accept_is_warned_about(home, capsys, settings):
    if settings is not None:
        home.settings.write_text(json.dumps(settings))
    code, out, _ = run(capsys, "fixer", "--text", "hi", "--home", home.path, "--json")
    got = json.loads(out)
    assert code == 0 and got["told"] is True and got["held_likely"] is True
    code, out, _ = run(capsys, "fixer", "--text", "hi", "--home", home.path)
    assert code == 0 and "drop it unread" in out and "--require-accept" in out
    assert home.sent == ["fixer", "fixer"]


def test_a_home_that_accepts_shows_no_warning(home, capsys):
    home.settings.write_text(json.dumps({"crossSessionInbound": "accept"}))
    code, out, _ = run(capsys, "fixer", "--text", "hi", "--home", home.path, "--json")
    got = json.loads(out)
    assert code == 0 and got["held_likely"] is False and got["inbound"] == "accept"
    code, out, _ = run(capsys, "fixer", "--text", "hi", "--home", home.path)
    assert code == 0 and "crossSessionInbound" not in out and "unread" not in out
    code, out, _ = run(
        capsys, "fixer", "--text", "hi", "--home", home.path, "-r", "--json"
    )
    assert code == 0 and json.loads(out)["told"] is True
    assert home.sent == ["fixer", "fixer", "fixer"]


def test_require_accept_refuses_and_sends_nothing(home, capsys):
    code, out, err = run(
        capsys, "fixer", "--text", "hi", "--home", home.path, "--require-accept", "--json"
    )
    got = json.loads(out)
    assert code == 69 and got["told"] is False and got["reason"] == "not_accepting"
    assert "nothing was sent" in got["why"] and not err and home.sent == []
    # the text answer keeps exit 2 for every refusal (#564)
    code, out, err = run(
        capsys, "fixer", "--text", "hi", "--home", home.path, "--require-accept"
    )
    assert code == 2 and not out and "not_accepting" not in err and "unset" in err
    assert home.sent == []


def test_a_refusal_writes_no_message_line(home, tmp_path):
    from crowsnest.registry import live_sessions

    target = next(
        s for s in live_sessions(home=home.path, is_alive=alive) if s.label == "fixer"
    )
    events = tmp_path / "events.jsonl"
    with pytest.raises(switchboard.Refused) as caught:
        switchboard.tell(
            target, "hi", require_accept=True, events_path=events, deliver=None
        )
    assert caught.value.reason == switchboard.NOT_ACCEPTING
    assert not events.exists() and home.sent == []


def test_a_busy_session_is_busy_before_it_is_not_accepting(home, capsys):
    code, out, _ = run(
        capsys,
        "parser",
        "--text",
        "hi",
        "--home",
        home.path,
        "--require-accept",
        "--json",
    )
    assert code == 75 and json.loads(out)["reason"] == "busy" and home.sent == []


def test_a_marked_message_refused_for_not_accepting_leaves_no_signed_copy(
    home, tmp_path, monkeypatch
):
    """The mark is checked and kept before the switchboard refuses; the kept copy must go,
    so the same mark can be sent again once the home accepts."""
    pytest.importorskip("cryptography")
    from crowsnest import ownermark

    private, public = ownermark.new_key()
    signed = tmp_path / "signed"
    monkeypatch.setattr(switchboard, "signed_dir", lambda: signed)
    monkeypatch.setattr(switchboard, "marks_dir", lambda: tmp_path / "marks")
    config = tmp_path / "config.toml"
    config.write_text(
        f'[courier]\ndeliver_sources = ["voice"]\nowner_sources = ["voice"]\nowner_keys = {{voice = "{public}"}}\n'
    )
    session = tools.resolve("fixer", home=home.path).session_id
    doc = switchboard.direct_doc(session, "Rebase.", source="voice", home=home.path)
    mark = ownermark.sign(doc, private)
    kw = {"home": home.path, "config": config, "events_path": tmp_path / "e.jsonl"}
    with pytest.raises(switchboard.Refused) as caught:
        tools.tell(
            session, "Rebase.", mark=mark, source="voice", require_accept=True, **kw
        )
    assert caught.value.reason == switchboard.NOT_ACCEPTING
    assert not list(signed.glob("*.json")) and home.sent == []
    home.settings.write_text(json.dumps({"crossSessionInbound": "accept"}))
    sent = tools.tell(
        session, "Rebase.", mark=mark, source="voice", require_accept=True, **kw
    )
    assert sent["held_likely"] is False and home.sent == ["fixer"]


def _far(home, name="faraway", sid="s9"):
    from fixtures import registry_record, write_registry

    rec = registry_record(104, sid, name=name)
    write_registry(Path(home.path), {**rec, "pidDomain": "plan9:another-host"})


def test_a_bad_mark_to_a_far_session_is_the_marks_refusal_with_the_flag_too(home, capsys):
    """#564's order holds under --require-accept: a mark that does not check is exit 77."""
    _far(home)
    argv = ["s9", "--text", "hi", "--home", home.path, "--busy-ok", "--mark", "1.a.b.c"]
    code, _, err = run(capsys, *argv, "--source", "claude-ai", "--require-accept")
    assert code == switchboard.EX_NOPERM and "another machine" not in err


@pytest.mark.parametrize("flag", [(), ("--require-accept",)])
def test_a_good_mark_to_a_far_session_is_elsewhere_and_keeps_nothing(
    home, capsys, tmp_path, monkeypatch, flag
):
    pytest.importorskip("cryptography")
    from crowsnest import ownermark

    private, public = ownermark.new_key()
    signed = tmp_path / "signed"
    monkeypatch.setattr(switchboard, "signed_dir", lambda: signed)
    monkeypatch.setattr(switchboard, "marks_dir", lambda: tmp_path / "marks")
    config = tmp_path / "config.toml"
    config.write_text(
        f'[courier]\ndeliver_sources = ["voice"]\nowner_sources = ["voice"]\n'
        f'owner_keys = {{voice = "{public}"}}\n'
    )
    monkeypatch.setenv("CROWSNEST_CONFIG", str(config))
    _far(home)
    doc = switchboard.direct_doc("s9", "hi", source="voice", home=home.path)
    mark = ownermark.sign(doc, private)
    argv = ["s9", "--text", "hi", "--home", home.path, "--busy-ok", "--json"]
    code, out, _ = run(capsys, *argv, "--mark", mark, "--source", "voice", *flag)
    assert code == 68 and json.loads(out)["reason"] == "elsewhere"
    assert not list(signed.glob("*.json")) and home.sent == []


def test_a_given_transport_is_trusted_to_reach_a_far_session(home):
    """``deliver=`` (a hop such as ``via_hosts``) makes no far check of its own."""
    _far(home)
    got = []
    sent = tools.tell(
        "s9",
        "hi",
        home=home.path,
        busy_ok=True,
        deliver=lambda session, text: got.append(session.label),
    )
    assert got == ["faraway"] and sent["to"].startswith("faraway")
