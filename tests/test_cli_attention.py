"""The attention verbs, end to end: a live session, the report's row, the store, the CLI."""

import contextlib
import io
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from fixtures import ALIVE, demo_home

from crowsnest import attention, registry, tools
from crowsnest.__main__ import main
from crowsnest.ledger import ledger_path
from crowsnest.paths import data_dir
from crowsnest.rows import RowContext


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = demo_home(tmp_path)
    monkeypatch.setattr(registry, "pid_alive", lambda pid: pid in ALIVE)
    monkeypatch.setattr(
        tools,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: pid in ALIVE, **kw),
    )
    return home


def _report_row(home, label):
    """The row `tools.report` renders for `label`, built the way it builds them."""
    pin = tools._home_to_pin(home=home, all_homes=False, config=None)
    rows = RowContext().rows(tools.sessions(home=home), home_dir=pin)
    return next(r for r in rows if r["label"] == label)


def _documents():
    return sorted((data_dir() / "attention").glob("*.json"))


def test_a_verb_given_the_reports_ledger_dir_pins_the_row_that_page_shows(
    home, tmp_path, capsys
):
    # #74: `crowsnest report --ledger-dir D` triages from D, and the verbs had no such
    # flag, so they pinned the row triaged from the default ledgers instead.
    idle = next(
        r["label"]
        for r in tools.roster(home=home, activity=False)["sessions"]
        if r["status"] == "idle"
    )
    ledgers = tmp_path / "other-ledgers"
    path = ledger_path(idle, ledger_dir=ledgers)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"# {idle}\n\n## For Thor\n\nPick the base branch.\n", encoding="utf-8"
    )
    main(["seen", idle, "--home", str(home), "--ledger-dir", str(ledgers)])
    printed = json.loads(capsys.readouterr().out)
    shown = RowContext(ledger_dir=ledgers).row(idle, home=home)
    assert shown["verdict"]["group"] == "needs_you", shown["verdict"]
    assert printed["seen_rev"] == attention.fingerprint(shown)
    assert printed["seen_rev"] != attention.fingerprint(RowContext().row(idle, home=home))


@pytest.mark.parametrize(
    "command, switches",
    [("report", ("triage", "lineage"))],
)
def test_a_switch_that_turns_something_off_is_spelled_no(command, switches, capsys):
    # #74: `triage: bool = True` rendered as `--triage`, a flag that turned triage OFF,
    # while the help text promised `--no-triage`.
    with contextlib.suppress(SystemExit):  # the CLI swallows --help's exit; argh may not
        main([command, "--help"])
    usage = capsys.readouterr().out
    for switch in switches:
        assert f"--no-{switch}" in usage, usage
        assert not re.search(rf"(?<![\w-])--{switch}\b", usage), usage


def test_the_revision_a_verb_pins_is_the_one_the_report_row_carries(home):
    doc = tools.seen("shipper", home=home)
    shown = _report_row(home, "shipper")
    assert doc["id"] == attention.item_id(shown)
    assert doc["seen_rev"] == attention.fingerprint(shown)
    record = attention.Record.from_dict(doc)
    assert attention.present(attention.fingerprint(shown), record) == "seen"


def test_later_1h_writes_one_document_and_prints_it(home, capsys):
    before = datetime.now(timezone.utc)
    main(["later", "shipper", "1h", "--plan", "after the deploy", "--home", str(home)])
    printed = json.loads(capsys.readouterr().out)
    assert len(_documents()) == 1
    assert printed["state"] == "later" and printed["later"]["plan"] == "after the deploy"
    until = attention.instant(printed["later"]["until"])
    # Stamps are written to the millisecond, as JavaScript writes them.
    slack = timedelta(milliseconds=1)
    assert (
        before + timedelta(hours=1) - slack
        <= until
        <= datetime.now(timezone.utc) + timedelta(hours=1)
    )


def test_later_until_stores_the_given_time_unchanged(home, capsys):
    """#183: a caller that carries an earlier tap says when it wakes."""
    main(["later", "shipper", "--until", "2031-05-06T22:30:00Z", "--home", str(home)])
    printed = json.loads(capsys.readouterr().out)
    assert printed["state"] == "later"
    assert attention.instant(printed["later"]["until"]) == datetime(
        2031, 5, 6, 22, 30, tzinfo=timezone.utc
    )


def test_later_until_in_the_past_is_due_at_once_and_bad_input_is_refused(home, capsys):
    main(
        ["later", "shipper", "--until", "2001-01-01T00:00:00+00:00", "--home", str(home)]
    )
    past = json.loads(capsys.readouterr().out)
    assert attention.instant(past["later"]["until"]) < datetime.now(timezone.utc)
    from crowsnest import tools

    for args in (
        {"preset": "1h", "until": "2031-01-01T00:00:00Z"},
        {},
        {"until": "tomorrow-ish"},
    ):
        with pytest.raises(ValueError):
            tools.later("shipper", home=str(home), **args)


def test_the_acceptance_later_export_undo(home, capsys):
    main(["later", "shipper", "1h", "--plan", "after the deploy", "--home", str(home)])
    capsys.readouterr()
    main(["attention", "export"])
    (doc,) = json.loads(capsys.readouterr().out)
    assert doc["state"] == "later" and doc["later"]["plan"] == "after the deploy"
    main(["undo", "shipper", "--home", str(home)])
    restored = json.loads(capsys.readouterr().out)
    assert restored["state"] == "active" and restored["id"] == doc["id"]


def test_each_verb_through_the_cli(home, capsys):
    main(["done", "fixer", "--home", str(home)])
    assert json.loads(capsys.readouterr().out)["state"] == "done"
    main(["note", "fixer", "ask Ana first", "--home", str(home)])
    assert json.loads(capsys.readouterr().out)["note"]["text"] == "ask Ana first"
    main(["seen", "parser", "--home", str(home)])
    assert json.loads(capsys.readouterr().out)["seen_rev"]
    main(["unseen", "parser", "--home", str(home)])
    assert json.loads(capsys.readouterr().out)["seen_rev"] is None
    assert len(_documents()) == 2


def test_import_reads_stdin_and_says_what_it_kept(home, capsys, monkeypatch):
    main(["done", "fixer", "--home", str(home)])
    capsys.readouterr()
    main(["attention", "export", "--since", "2026-01-01"])
    exported = capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO(exported))
    main(["attention", "import"])
    assert "imported 1: 0 written, 1 kept" in capsys.readouterr().out


def test_an_unknown_preset_is_a_clean_error(home, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["later", "shipper", "next-week", "--home", str(home)])
    assert (
        exc.value.code == 2 and "no Later preset 'next-week'" in capsys.readouterr().err
    )
    assert _documents() == []


def test_undo_with_nothing_to_undo_is_a_clean_error(home, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["undo", "shipper", "--home", str(home)])
    assert exc.value.code == 2 and "nothing to undo" in capsys.readouterr().err


def test_bad_json_on_stdin_is_a_clean_error(capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("{nope"))
    with pytest.raises(SystemExit) as exc:
        main(["attention", "import"])
    assert exc.value.code == 2 and "stdin is not JSON" in capsys.readouterr().err
