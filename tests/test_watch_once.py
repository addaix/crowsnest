"""``crowsnest watch --once`` and the line filters (#627)."""

import time

import pytest

from crowsnest import watch as _watch
from crowsnest.config import watch_settings


def test_dropped_lines_do_not_end_the_watch_and_the_first_kept_one_does():
    passes = _watch.line_filter(drop=[r"\*\*idle\*\*"], keep=[r"waiting|needs-you"])
    stream = iter(
        [
            "**14:00** **a**: **idle**",
            "**14:01** **b**: busy",
            "**14:02** **c**: waiting (repo) — squash?",
            "**14:03** **d**: needs-you",
        ]
    )
    lines = (line for line in stream if passes(line))
    assert _watch.first_burst(lines, gather=0.2) == [
        "**14:02** **c**: waiting (repo) — squash?",
        "**14:03** **d**: needs-you",
    ]


def test_a_burst_ends_after_its_window_even_if_the_stream_blocks():
    def slow():
        yield "first"
        time.sleep(30)  # a stream blocks between ticks
        yield "never"

    began = time.monotonic()
    assert _watch.first_burst(slow(), gather=0.2) == ["first"]
    assert time.monotonic() - began < 5


def test_a_line_after_the_window_waits_for_the_next_run():
    def later():
        yield "first"
        time.sleep(0.6)
        yield "next run"

    assert _watch.first_burst(later(), gather=0.1) == ["first"]


def test_pattern_files_skip_comments_and_refuse_a_bad_pattern(tmp_path):
    good = tmp_path / "drop.txt"
    good.write_text("# idle ones\n\n\\*\\*idle\\*\\*\n  busy  \n")
    assert _watch.read_patterns(good) == (r"\*\*idle\*\*", "busy")
    bad = tmp_path / "bad.txt"
    bad.write_text("(unclosed\n")
    with pytest.raises(ValueError, match="unclosed"):
        _watch.read_patterns(bad)


def test_the_watch_table_takes_drop_and_keep(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[watch]\ndrop = ["idle"]\nkeep = ["waiting"]\n')
    table = watch_settings(path=config)
    assert (table.drop, table.keep) == (("idle",), ("waiting",))
    config.write_text('[watch]\ndrop = ["(bad"]\n')
    with pytest.raises(ValueError, match="drop pattern"):
        watch_settings(path=config)


def test_watch_once_prints_the_first_burst_and_exits(monkeypatch, capsys):
    from crowsnest import __main__ as cli

    def events(**_):
        yield {"kind": "idle", "name": "a"}
        yield {"kind": "waiting", "name": "b"}
        time.sleep(30)
        yield {"kind": "waiting", "name": "never"}

    monkeypatch.setattr(_watch, "events", events)
    monkeypatch.setattr(
        _watch, "line", lambda event, plain=False: f"{event['kind']} {event['name']}"
    )
    monkeypatch.setattr(_watch, "selected", lambda stream, **_: stream)
    began = time.monotonic()
    cli.watch(once=True, gather=0.2, include_self=True)
    assert capsys.readouterr().out.splitlines() == ["idle a", "waiting b"]
    assert time.monotonic() - began < 5


def test_an_error_before_any_line_is_raised_not_an_empty_exit():
    def broken():
        raise OSError("no registry")
        yield  # pragma: no cover

    with pytest.raises(OSError, match="no registry"):
        _watch.first_burst(broken(), gather=0.1)


def test_an_error_during_the_burst_keeps_what_was_gathered():
    def flaky():
        yield "first"
        raise OSError("later")

    assert _watch.first_burst(flaky(), gather=0.3) == ["first"]
