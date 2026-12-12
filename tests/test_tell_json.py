"""``crowsnest tell --json`` and its exit statuses (#564): a caller acts on the outcome
without reading English."""

from __future__ import annotations

import json
import time
from functools import partial
from types import SimpleNamespace

import pytest
from fixtures import alive, demo_home, registry_record, write_registry

from crowsnest import switchboard, tools
from crowsnest.__main__ import main


@pytest.fixture
def home(tmp_path, monkeypatch):
    from crowsnest.registry import live_sessions

    extra = {104, 105}  # the sessions a test adds to the demo home

    def is_alive(pid):
        return alive(pid) or pid in extra

    monkeypatch.setattr(tools, "live_sessions", partial(live_sessions, is_alive=is_alive))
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
    # the text answer keeps exit 2 for every refusal: callers read it (#564 review)
    code, out, err = run(capsys, name, "--text", "hi", "--home", home.path)
    assert code == 2 and not out and err.startswith("crowsnest: ")


def test_busy_ok_delivers_to_a_busy_session(home, capsys):
    code, out, _ = run(
        capsys, "parser", "--text", "hi", "--home", home.path, "--busy-ok", "--json"
    )
    assert code == 0 and json.loads(out)["status"] == "busy"


def test_another_machine_is_elsewhere_before_its_status(home, capsys):
    """A far session waiting on its person is elsewhere, not "here, try later"."""
    from pathlib import Path

    rec = registry_record(104, "s9", name="faraway", status="waiting")
    write_registry(Path(home.path), {**rec, "pidDomain": "plan9:another-host"})
    code, out, _ = run(capsys, "faraway", "--text", "hi", "--home", home.path, "--json")
    assert code == 68 and json.loads(out)["reason"] == "elsewhere" and home.sent == []


def test_a_bad_mark_is_refused_as_a_mark_even_far_away(home, capsys):
    """Plain text keeps main's exit 77 for a mark that does not check (#564 review 2)."""
    from pathlib import Path

    rec = registry_record(104, "s9", name="faraway")
    write_registry(Path(home.path), {**rec, "pidDomain": "plan9:another-host"})
    argv = ["s9", "--text", "hi", "--home", home.path, "--busy-ok", "--mark", "1.a.b.c"]
    code, _, err = run(capsys, *argv, "--source", "claude-ai")
    assert code == switchboard.EX_NOPERM and "another machine" not in err


def test_a_remote_homes_session_is_elsewhere_whatever_its_domain(tmp_path):
    from crowsnest.registry import LiveSession

    config = tmp_path / "config.toml"
    config.write_text('[[homes]]\nname = "far"\npath = "/synced/far"\nremote = true\n')
    s = LiveSession(1, "id", "w", "/w", "interactive", "idle", "", 0, 0, False, "", "")
    from dataclasses import replace

    assert tools._elsewhere(replace(s, home="far"), config=config)
    assert not tools._elsewhere(replace(s, home="local"), config=config)


def test_an_ambiguous_name_answers_ambiguous(home, capsys):
    from pathlib import Path

    write_registry(Path(home.path), registry_record(105, "s5", name="fixer"))
    code, out, _ = run(capsys, "fixer", "--text", "hi", "--home", home.path, "--json")
    assert code == 2 and json.loads(out)["reason"] == "ambiguous" and home.sent == []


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
    assert _tell_refusal(ValueError("a config error")) == ("refused", 2)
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


def test_a_name_not_in_the_callers_home_is_found_in_another(tmp_path, monkeypatch):
    """#602: a worker on one account reports to its dispatcher on the other by its bare
    name; exactly one live session of that name in any configured home is told, and the
    answer says which home."""
    from crowsnest.registry import live_sessions

    mine, theirs = tmp_path / "main", tmp_path / "iq"
    write_registry(mine, registry_record(201, "m1", name="worker"))
    write_registry(theirs, registry_record(202, "i1", name="dispatcher"))
    config = tmp_path / "config.toml"
    config.write_text(
        f"[[homes]]\nname = 'main'\npath = '{mine}'\n\n"
        f"[[homes]]\nname = 'iq'\npath = '{theirs}'\n"
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(mine))
    monkeypatch.setattr(
        tools, "live_sessions", partial(live_sessions, is_alive=lambda p: p in (201, 202))
    )
    sent = []

    def deliver(s, text):
        sent.append((s.label, s.home))

    got = tools.tell("dispatcher", "done", config=config, deliver=deliver)
    assert sent == [("dispatcher", "iq")] and got["found_in"] == "iq"
    # Its own home's session is told as before, with no found_in.
    got = tools.tell("worker", "hi", config=config, deliver=deliver)
    assert "found_in" not in got and sent[-1][0] == "worker"
    # An explicit home is never widened.
    with pytest.raises(tools.NoSuchSession):
        tools.tell("dispatcher", "x", home=mine, config=config, deliver=deliver)
    # Several sessions of that name elsewhere: refused, naming each one to re-run with.
    write_registry(theirs, registry_record(204, "i2", name="twin"))
    write_registry(theirs, registry_record(205, "i3", name="twin"))
    monkeypatch.setattr(tools, "live_sessions", partial(live_sessions, is_alive=bool))
    with pytest.raises(tools.AmbiguousSession, match="i2, i3"):
        tools.tell("twin", "x", config=config, deliver=deliver)


def _two_homes(tmp_path, monkeypatch, *, remote=False):
    from crowsnest.registry import live_sessions

    mine, theirs = tmp_path / "main", tmp_path / "iq"
    write_registry(mine, registry_record(201, "m1", name="worker"))
    now_ms = int(time.time() * 1000)  # a remote home's record lives while fresh
    write_registry(
        theirs, registry_record(202, "i1", name="lookout", status_at_ms=now_ms)
    )
    config = tmp_path / "config.toml"
    config.write_text(
        f"[[homes]]\nname = 'main'\npath = '{mine}'\n\n"
        f"[[homes]]\nname = 'iq'\npath = '{theirs}'\n"
        + ("remote = true\n" if remote else "")
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(mine))
    monkeypatch.setattr(
        tools, "live_sessions", partial(live_sessions, is_alive=lambda p: p in (201, 202))
    )
    return config


def test_a_name_that_lived_in_the_callers_home_is_not_sent_to_its_namesake(
    tmp_path, monkeypatch
):
    """#604 review: the caller's own `lookout` has just exited (or is being revived);
    the other account's `lookout` is not the one meant, so nothing is sent."""
    from crowsnest.ledger import record_session

    config = _two_homes(tmp_path, monkeypatch)
    record_session("lookout", "m0", home="main", at="2026-12-01T00:00Z")
    sent = []
    with pytest.raises(tools.NoSuchSession):
        tools.tell("lookout", "x", config=config, deliver=lambda s, t: sent.append(s))
    assert sent == []


def test_the_callers_home_is_known_by_every_label_the_hook_may_have_written(
    tmp_path, monkeypatch
):
    """#604 review: the Stop hook labels a home by its configured name, else the folder's
    name as given (spaces joined by '-'); a home reached through a link of another name
    is still the caller's own."""
    from crowsnest.ledger import record_session

    config = _two_homes(tmp_path, monkeypatch)
    alias = tmp_path / "my home"
    alias.symlink_to(tmp_path / "main")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(alias))
    # the folder as given, the configured name; never the other account's
    for name, label in [("a", "my-home"), ("b", "main"), ("c", "iq")]:
        record_session(name, f"s-{name}", home=label, at="2026-12-01T00:00Z")
    assert [tools._lived_in_own_home(n, config=config) for n in "abc"] == [
        True,
        True,
        False,
    ]
    record_session("lookout", "m0", home="my-home", at="2026-12-01T00:00Z")
    sent = []
    with pytest.raises(tools.NoSuchSession):
        tools.tell("lookout", "x", config=config, deliver=lambda s, t: sent.append(s))
    assert sent == []


def test_an_unreadable_config_leaves_the_local_answer(tmp_path, monkeypatch):
    config = _two_homes(tmp_path, monkeypatch)
    config.write_text("[[homes]]\nname = 'broken'\n")  # no path
    with pytest.raises(tools.NoSuchSession):
        tools.tell("lookout", "x", config=config, deliver=lambda s, t: None)


def test_a_session_on_another_machine_is_not_a_fallback(tmp_path, monkeypatch):
    config = _two_homes(tmp_path, monkeypatch, remote=True)
    assert [s.label for s in tools.sessions(all_homes=True, config=config)] == [
        "worker",
        "lookout",
    ]  # it is live in the remote home: only the rule keeps it out
    with pytest.raises(tools.NoSuchSession):
        tools.tell("lookout", "x", config=config, deliver=lambda s, t: None)
