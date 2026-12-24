"""What a hand-off comment, a gate's line on a pull request and a push say of the session,
the machine and its programs."""

from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from crowsnest import guard, lander
from crowsnest.lineage import current_session
from crowsnest.registry import LiveSession
from crowsnest.resources import program_of

TITLE = "Prepare the notes for the board"


def _session(name=TITLE, source="ai", sid="abcdef0123"):
    return LiveSession(
        1, sid, name, "/w/demo", "interactive", "idle", "", 0, 0, False, "2", "",
        name_source=source,
    )  # fmt: skip


@pytest.mark.parametrize(
    "source, said", [("ai", "demo abcdef01"), ("user", TITLE), ("derived", TITLE)]
)
def test_a_hand_off_names_a_session_as_a_push_does(source, said, monkeypatch):
    monkeypatch.setattr(
        "crowsnest.lineage.live_sessions", lambda home=None: [_session(source=source)]
    )
    me = current_session(environ={"CLAUDE_CODE_SESSION_ID": "abcdef0123"})
    mark = lander._host_mark("box-9", "abcdef0123")
    body = lander.handoff_comment(session=me, host=mark, at="2026-01-01T00:00:00Z")
    assert f"handed off by {said}." in body
    assert (TITLE in body) is (said == TITLE) and "box-9" not in body
    read = lander.parse_handoff([body])
    assert read["session"] == "abcdef0123" and read["at"] == "2026-01-01T00:00:00Z"


@pytest.mark.parametrize(
    "session, said",
    [({}, "a person"), ({"name": TITLE, "session_id": "abcdef0123"}, "abcdef01")],
)
def test_a_hand_off_of_a_session_nobody_can_name(session, said):
    body = lander.handoff_comment(session=session, host="box-9", at="now")
    assert f"handed off by {said}." in body and "board" not in body


def test_a_hand_off_says_its_machine_only_to_the_machine_itself(monkeypatch):
    said = []
    forge = SimpleNamespace(
        pr=lambda n: {"state": "OPEN", "title": "t"},
        add_label=lambda n, label: None,
        comment=lambda n, body: said.append(body),
    )
    monkeypatch.setattr(lander, "accepting", lambda *a, **k: (True, ""))
    monkeypatch.setattr(socket, "gethostname", lambda: "box-9")
    assert lander.hand_off(1, "o/app", forge=forge, session={"session_id": "s1"})[
        "queued"
    ]
    assert "box-9" not in said[0]
    assert lander.parse_handoff(said)["host"] == lander._host_mark("box-9", "s1")


@pytest.mark.parametrize("mark", [lambda host, session: host, lander._host_mark])
def test_only_the_machine_a_change_was_handed_off_on_tells_its_session(mark, monkeypatch):
    """By its name too, as an older crowsnest wrote it."""
    told = []
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [_session()])
    monkeypatch.setattr("crowsnest.conflictwarn._accepts", lambda s: True)
    monkeypatch.setattr("crowsnest.switchboard.tell", lambda s, *a, **k: told.append(s))
    here = {"session": "abcdef0123", "host": mark(socket.gethostname(), "abcdef0123")}
    assert lander._tell_session(here, "Landed") == "told" and len(told) == 1
    there = {**here, "host": mark("another-box", "abcdef0123")}
    assert lander._tell_session(there, "Landed") == "handed off on another machine"
    assert len(told) == 1


@pytest.mark.parametrize(
    "line, said",
    [
        ("\x1b[1m/srv/ana/work/src/a.js\x1b[0m failed", "…/a.js failed"),
        ("at \x1b[36m/srv/ana/a.js\x1b[39m:3", "at …/a.js:3"),
        ("open /srv//ana/work//a.js: no", "open …/a.js: no"),
        ("open //srv/ana/a.js", "open …/a.js"),
        ("\x1b[38:5:1m/srv/ana/work/a.js\x1b(B", "…/a.js"),
        ("\\u001b[1m/srv/ana/work/a.js", "…/a.js"),
        ("[1m/srv/ana/work/a.js", "…/a.js"),
        ("cwd /home/ana", "cwd …"),
        ("in /home/ana.", "in …."),
        ("/home/anabel is not it", "…/anabel is not it"),
        ("\\" * 60_000 + " x", "\\" * 60_000 + " x"),
        ("see https://example.org//a/b", "see https://example.org//a/b"),
    ],
)
def test_a_gates_line_names_no_folder(line, said):
    assert lander.without_folders(line, home="/home/ana") == said


ODD = "a1B2c3D4" * 3


@pytest.mark.parametrize(
    "command, said",
    [
        (f"python {ODD}", "python"),
        (f"node server.js {ODD}", "node server.js"),
        (f"node server.js {'q' * 40}", "node server.js"),
        ("bash https://ana:pw@example.org/x.sh", "bash"),
        (f"python -m {ODD}", "python"),
        (f"API_KEY={ODD} serve", "API_KEY"),
        (ODD, "a program"),
        ("/usr/lib/postgresql/16/bin/postgres -D /x", "postgres"),
        (f"python3 -c print('{ODD}')", "python3"),
        (f"bash -lc 'curl -u ana:{ODD}'", "bash"),
        (f"node --eval={ODD}", "node"),
        (f"node -e {ODD}", "node"),
        (f"perl -ne {ODD}", "perl"),
        ("bash -e /x/deploy.sh now", "bash deploy.sh now"),
        (f"uv run --token={ODD} serve", "uv run"),
        (
            "/usr/bin/python3.12 /x/bin/crowsnest publish --all",
            "python3.12 crowsnest publish",
        ),
        ("python -m pytest -q", "python -m pytest"),
        ("node /x/node_modules/.bin/vitest run", "node vitest run"),
        ("python -u big_job_2.py", "python big_job_2.py"),
    ],
)
def test_a_program_is_named_without_what_it_was_given(command, said):
    assert program_of(command) == said


TOKEN = "gh" + "p_" + "a1B2c3D4e5F6" * 3
LOGIN = "https://ana:" + "hunter2" + "madeup9" + "@example.org/x"


@pytest.mark.parametrize("secret", [TOKEN, LOGIN])
@pytest.mark.parametrize("lead", [0, 150, 175])
def test_a_failing_gates_words_show_no_secret(secret, lead):
    """On the pull request, in the failure's line and in a test's name."""
    said = "FAILED tests/test_a.py - " + ("x " * lead)[:lead] + secret
    for outcome in (
        SimpleNamespace(ok=False, failing_tests=(), failing_files=(), stdout_tail=said),
        SimpleNamespace(
            ok=False,
            failing_tests=(f"test_a[{secret}]",),
            failing_files=(),
            stdout_tail="",
        ),
    ):
        row = SimpleNamespace(subset=("#1",), validation=outcome)
        shown = lander._failure_of(
            SimpleNamespace(log=SimpleNamespace(rows=[row])), ("#1",)
        )
        assert shown and secret[:16] not in shown and "madeup" not in shown


def test_the_forges_words_show_no_secret():
    assert TOKEN[:9] not in lander._quotable(f"remote: {TOKEN} is not allowed")
    assert lander._quotable("Not mergeable (HTTP 405)") == "Not mergeable (HTTP 405)"


KEY_BODY = "Ab3dEf6h" * 8


@pytest.mark.parametrize(
    "tail, secret",
    [
        (f"Error: bad token {TOKEN[:20]}\n{TOKEN[20:]}", TOKEN[20:]),
        ("Error: the pass" + f"word:\n{ODD}", ODD),
        ("| who | pass" + f"word |\n|---|---|\n| ana | {ODD} |", ODD),
        (f"Error: key {TOKEN[:15]}\\u001b[0m{TOKEN[15:]}", TOKEN[15:]),
        (f"Error: key {TOKEN[:15]}\x1b(B{TOKEN[15:]}", TOKEN[15:]),
        (f"FAIL {KEY_BODY}\n{KEY_BODY}\n-----END " + "PRIVATE KEY-----\nend", KEY_BODY),
    ],
)
def test_a_log_is_judged_whole_before_a_line_of_it_is_quoted(tail, secret):
    outcome = SimpleNamespace(
        ok=False,
        failing_tests=(),
        failing_files=(),
        stdout_tail=tail,
    )
    row = SimpleNamespace(subset=("#1",), validation=outcome)
    log = SimpleNamespace(rows=[row])
    assert secret not in lander._failure_of(SimpleNamespace(log=log), ("#1",))


def test_a_forge_message_that_is_cut_loses_the_cut_word():
    said = "remote: " + "x " * 190 + TOKEN
    with pytest.raises(lander.LanderError) as failed:
        lander._run(["sh"], input=f"echo '{said}' >&2; exit 1")
    shown = lander._quotable(str(failed.value))
    assert "x x" in shown and TOKEN[:9] not in shown


def test_a_cut_token_is_judged_before_its_cut_end_goes():
    first = "gh" + "p_" + "abcdefghijkl"
    for rest in (f"{TOKEN[4:20]} {TOKEN[4:12]}", TOKEN[4:20]):  # whole, and cut
        said = f"Error: {first} {rest} a1b2c3d4e5\u2026"
        assert first not in lander._quotable(said)


def test_a_log_that_only_names_a_keys_end_keeps_its_line():
    end = "-----END " + "PRIVATE KEY-----"
    tail = f"FAIL test_a reads a key\nexpected {end}\n1 failed"
    assert lander.failure_line(tail) == "FAIL test_a reads a key"


def test_a_log_of_one_long_word_is_read_in_a_moment():
    import time

    began = time.process_time()
    lander.failure_line("aB" * 15_000 + "\n")
    lander.failure_line("aB aB " * 5_000 + "\n")
    assert time.process_time() - began < 12
