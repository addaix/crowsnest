"""The CLI reads its functions' type hints, though every module defers them as strings."""

from __future__ import annotations

import argparse
import typing

from crowsnest import __main__ as cli


def _parse(*argv):
    return cli.mk_parser().parse_args(list(argv))


def test_numeric_options_arrive_as_numbers():
    assert _parse("close", "--idle-hours", "2", "x").idle_hours == 2.0
    assert _parse("turns", "s", "--before", "7").before == 7
    assert _parse("land", "12", "13").numbers == [12, 13]
    # These two crashed on the text before (timedelta(hours="2"), a slice by "5").
    assert _parse("claim", "x", "--hours", "2").hours == 2.0
    assert _parse("usage", "--window", "5").window == 5


def _subparsers(parser):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                yield name, sub
                for deeper, subsub in _subparsers(sub):
                    yield f"{name} {deeper}", subsub


def test_every_number_hint_is_the_options_type():
    """Whatever the cw version: an option whose hint is int or float parses as one."""
    parser = cli.mk_parser()
    funcs = {
        getattr(f, "__name__", "").replace("_", "-"): f
        for f in cli._commands
        if callable(f)
    }
    checked = 0
    for name, sub in _subparsers(parser):
        func = funcs.get(name)
        if func is None:
            continue
        hints = typing.get_type_hints(func)
        for action in sub._actions:
            hint = hints.get(action.dest)
            wanted = {t for t in typing.get_args(hint) or (hint,) if t in (int, float)}
            if wanted and action.type is not None:
                assert action.type in wanted, (name, action.dest, action.type)
                checked += 1
    assert checked >= 8
