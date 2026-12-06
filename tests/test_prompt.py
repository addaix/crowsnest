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
    assert prompt.unsent_text(old + "\n" + _pane("❯ ")) == ""


def _session(pid=4242):
    return SimpleNamespace(pid=pid, label="s", session_id="id-s")


def test_the_pane_is_found_by_the_process_or_its_parent_shell():
    calls = []

    def tmux(*args):
        calls.append(args[0])
        if args[0] == "list-panes":
            return "100 %1\n200 %2\n"
        return _pane("❯ typed") if args[-1] == "%2" else None

    memo = {}
    direct = prompt.dflt_peek(_session(200), memo=memo, tmux=tmux, parent=lambda p: 1)
    via_shell = prompt.dflt_peek(
        _session(999), memo=memo, tmux=tmux, parent=lambda p: 200
    )
    assert prompt.unsent_text(direct) == prompt.unsent_text(via_shell) == "typed"
    assert calls.count("list-panes") == 1  # one listing per run
    assert prompt.dflt_peek(_session(5), memo=memo, tmux=tmux, parent=lambda p: 6) is None


def test_a_pane_that_cannot_be_captured_raises_so_the_check_keeps():
    def tmux(*args):
        return "300 %3\n" if args[0] == "list-panes" else None

    with pytest.raises(OSError):
        prompt.dflt_peek(_session(300), tmux=tmux, parent=lambda p: None)


def test_no_tmux_means_no_pane():
    assert (
        prompt.dflt_peek(_session(1), tmux=lambda *a: None, parent=lambda p: None) is None
    )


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
