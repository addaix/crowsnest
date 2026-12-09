"""The CLI reads its functions' type hints, though every module defers them as strings."""

from __future__ import annotations

import warnings

from crowsnest import __main__ as cli


def _parse(*argv):
    return cli.mk_parser().parse_args(list(argv))


def test_numeric_options_arrive_as_numbers():
    assert _parse("close", "--idle-hours", "2", "x").idle_hours == 2.0
    assert _parse("turns", "s", "--before", "7").before == 7
    assert _parse("land", "12", "13").numbers == [12, 13]


def test_building_the_parser_warns_of_no_unread_hint():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cli.mk_parser()
    assert not [w for w in caught if "keeps no type" in str(w.message)]
