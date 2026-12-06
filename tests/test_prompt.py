"""Unsent prompt text keeps a session from the reaper (#377)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from crowsnest import guard, prompt
from crowsnest.config import GuardSettings

ESC = "\x1b"
RULE = f"{ESC}[38;5;244m" + "─" * 70 + f" cn-x ─{ESC}[39m"
BOTTOM = f"{ESC}[38;5;244m" + "─" * 80 + f"{ESC}[39m"
FOOTER = f"  {ESC}[1m● ok{ESC}[0m  -- INSERT --"


def _pane(*box: str, above: str = "✻ done") -> str:
    return "\n".join([above, "", RULE, *box, BOTTOM, FOOTER])


def test_a_dim_suggestion_is_not_typed_text():
    pane = _pane(f'{ESC}[39m❯ {ESC}[2mTry "land the PR"{ESC}[0m')
    assert prompt.unsent_text(pane) == ""


def test_typed_text_is_read_whole_over_several_lines():
    pane = _pane(f"{ESC}[39m❯ please merge {ESC}[1mnow{ESC}[0m", "  and tell me")
    assert prompt.unsent_text(pane) == "please merge now\nand tell me"


def test_typed_text_before_a_dim_tail_is_still_typed():
    pane = _pane(f"❯ fix{ESC}[2m the rest is a suggestion{ESC}[22m")
    assert prompt.unsent_text(pane) == "fix"


def test_an_empty_box_and_no_box():
    assert prompt.unsent_text(_pane("❯ ")) == ""
    assert prompt.unsent_text("Do you trust this folder?\n❯ 1. Yes") is None
    # rule lines in the transcript above do not make a box without the prompt mark
    assert prompt.unsent_text(f"{RULE}\nsome output\n{BOTTOM}") is None


def test_the_last_box_on_the_pane_is_the_one_read():
    old = f"{RULE}\n❯ an old box scrolled up\n{BOTTOM}"
    assert prompt.unsent_text(old + "\n" + _pane("❯\u00a0")) == ""


def _session(pid=4242, status="idle", domain=""):
    return SimpleNamespace(
        pid=pid, label="s", session_id="id-s", status=status, pid_domain=domain
    )


def _tmux(capture=None, listing="/dev/ttys001 %1 100\n/dev/ttys002 %2 200\n"):
    calls = []

    def tmux(*args):
        calls.append(args[0])
        if args[0] == "list-panes":
            return listing
        return capture(args[-1]) if capture else _pane("❯ typed")

    tmux.calls = calls
    return tmux


def test_the_pane_is_found_by_the_sessions_terminal_at_any_depth():
    tmux = _tmux(lambda pane: _pane("❯ typed") if pane == "%2" else None)
    memo = {}
    # a claude started through a wrapper: its pid is no pane's, its tty is
    got = prompt.dflt_peek(
        _session(999), memo=memo, tmux=tmux, terminal=lambda p: ("ttys002", 7, 7)
    )
    assert prompt.unsent_text(got) == "typed"
    again = prompt.dflt_peek(
        _session(998), memo=memo, tmux=tmux, terminal=lambda p: ("ttys002", 7, 7)
    )
    assert again == got and tmux.calls.count("list-panes") == 1  # one listing per run


def test_no_pane_for_a_terminal_that_is_not_tmux_or_no_terminal_or_another_machine():
    tmux = _tmux()
    for term in (lambda p: ("ttys009", 1, 1), lambda p: None):
        assert prompt.dflt_peek(_session(), tmux=tmux, terminal=term) is None
    remote = _session(domain="linux:other:pid:[1]")
    assert (
        prompt.dflt_peek(remote, tmux=tmux, terminal=lambda p: ("ttys001", 1, 1)) is None
    )


def test_a_session_behind_another_program_in_its_pane_raises():
    with pytest.raises(OSError, match="foreground"):
        prompt.dflt_peek(_session(), tmux=_tmux(), terminal=lambda p: ("ttys001", 5, 9))


def test_a_pane_that_cannot_be_captured_raises_so_the_check_keeps():
    tmux = _tmux(lambda pane: None)
    with pytest.raises(OSError, match="capture"):
        prompt.dflt_peek(_session(), tmux=tmux, terminal=lambda p: ("ttys001", 1, 1))


def test_no_tmux_or_no_server_means_no_pane_but_any_other_failure_raises(monkeypatch):
    assert (
        prompt.dflt_peek(_session(), tmux=lambda *a: None, terminal=lambda p: None)
        is None
    )
    monkeypatch.setattr(prompt, "tmux_binary", lambda: None)
    assert prompt.dflt_tmux("list-panes") is None
    monkeypatch.setattr(prompt, "tmux_binary", lambda: "/bin/tmux")

    def ran(stderr, code=1):
        return lambda argv: SimpleNamespace(returncode=code, stdout="", stderr=stderr)

    monkeypatch.setattr(prompt, "_run", ran("no server running on /tmp/tmux-501/default"))
    assert prompt.dflt_tmux("list-panes") is None
    monkeypatch.setattr(prompt, "_run", ran("lost server"))
    with pytest.raises(OSError):
        prompt.dflt_tmux("list-panes")


def test_tmux_is_found_off_path_in_the_usual_places(monkeypatch, tmp_path):
    fake = tmp_path / "tmux"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setattr(prompt.shutil, "which", lambda name: None)
    monkeypatch.setattr(prompt, "TMUX_PLACES", (str(tmp_path / "nope"), str(fake)))
    assert prompt.tmux_binary() == str(fake)


def test_truecolor_and_palette_colours_never_hide_typed_text():
    for before in ("38;2;153;153;153", "48;2;0;0;2", "38:2::1:2:2", "38;5;2"):
        pane = _pane(f"{ESC}[{before}m❯\u00a0{ESC}[39mplease land it")
        assert prompt.unsent_text(pane) == "please land it", before
    # a colour code with a 0 in it does not end a dim span
    pane = _pane(f"❯ {ESC}[2mTry {ESC}[38;5;0mthis{ESC}[0m")
    assert prompt.unsent_text(pane) == ""


def test_only_the_bottom_box_is_read():
    older = f"{RULE}\n❯ an old prompt echoed\n{BOTTOM}\nreply text"
    bash_mode = f"{RULE}\n! ls\n{BOTTOM}"
    assert prompt.unsent_text(older + "\n" + bash_mode) is None


def test_a_hyperlink_in_the_box_is_not_text():
    link = f"{ESC}]8;;https://e.org{ESC}\\"
    pane = _pane(f"❯ {link}{ESC}[2mTry it{ESC}[0m{ESC}]8;;{ESC}\\")
    assert prompt.unsent_text(pane) == ""


def _ctx(peek):
    return guard.ReapContext(settings=GuardSettings(), peek=peek)


def test_the_check_keeps_typed_text_and_an_unreadable_box_and_passes_the_rest():
    s = _session()
    check = guard.check_prompt_empty
    assert "unsent text (5 characters)" in check(s, _ctx(lambda x: _pane("❯ hello")))
    assert "could not be read" in check(s, _ctx(lambda x: "a dialog, no box"))
    assert check(s, _ctx(lambda x: _pane("❯ "))) is None
    assert check(s, _ctx(lambda x: None)) is None  # no pane: nothing to read
    assert check(s, guard.ReapContext(settings=GuardSettings())) is None  # default
    busy = _session(status="busy")
    assert (
        check(busy, _ctx(lambda x: pytest.fail("no capture for a busy session"))) is None
    )


def test_every_way_of_closing_inherits_the_check():
    for checks in (
        guard.DFLT_CHECKS,
        guard.NAMED_CHECKS,
        guard.SELECT_CHECKS,
        guard.ARCHIVE_CHECKS,
    ):
        assert guard.check_prompt_empty in checks
        assert checks[-1] is guard.check_nothing_unlanded  # git stays last


def test_a_check_whose_peek_raises_keeps_the_session():
    def boom(session):
        raise OSError("tmux gone")

    reasons = guard._reasons(
        _session(), _ctx(boom), (guard.check_prompt_empty, guard.check_nothing_unlanded)
    )
    assert reasons and "could not tell" in reasons[0]
