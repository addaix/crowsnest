"""What the sessions did in a window (#186): ledgers here, mirrored ones, GitHub."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import pytest

from crowsnest import day, tools
from crowsnest.day import Window

NOW = datetime(2026, 2, 1, 12, tzinfo=timezone.utc)
WINDOW = Window.of("2026-02-01T00:00:00Z", until="2026-02-01T12:00:00Z")
INSIDE, BEFORE = (
    datetime(2026, 2, 1, 9, tzinfo=timezone.utc).timestamp(),
    datetime(2026, 1, 30, tzinfo=timezone.utc).timestamp(),
)

LEDGER = """# fixer

state: done
last said: 2026-02-01T08:59:00+00:00 · Merged; the parser is fixed.
open questions:
- squash or rebase?
decisions:
- keep the old flag
sessions: 5ef2882a@main as fixer · first seen {first}

## Notes

- closed: o/r#4 https://github.com/o/r/pull/9
needs-check: watch the first run
needs-deploy: none
"""


def ledger(folder, name="fixer", *, at=INSIDE, first="2026-02-01T08:00Z", text=LEDGER):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.md"
    path.write_text(text.format(first=first), encoding="utf-8")
    os.utime(path, (at, at))
    return path


def stamp(folder, machine, pushed):
    (folder / "_mirror.json").write_text(
        json.dumps({"machine": machine, "pushed_at": pushed})
    )


def test_a_ledger_written_in_the_window_is_one_record(tmp_path):
    ledger(tmp_path)
    ledger(tmp_path, "older", at=BEFORE)
    got = day.collect(WINDOW, sources={"l": day.from_ledgers(tmp_path, machine="m1")})
    (one,) = got["sessions"]
    assert (one["name"], one["machine"], one["state"]) == ("fixer", "m1", "done")
    assert one["last_said"] == "Merged; the parser is fixed."
    assert one["shipped"] == ["closed: o/r#4 https://github.com/o/r/pull/9"]
    assert one["open_questions"] == ["squash or rebase?"]
    assert one["decisions"] == ["keep the old flag"]
    assert one["needs"] == ["needs-check: watch the first run"]
    assert one["started_before"] is False and got["failed"] == {}


def test_a_ledger_begun_before_the_window_says_so(tmp_path):
    ledger(tmp_path, first="2026-01-20T08:00Z")
    got = day.collect(WINDOW, sources={"l": day.from_ledgers(tmp_path, machine="m1")})
    assert got["sessions"][0]["started_before"] is True
    assert "some may be older" in day.render(got)


def test_mirrors_are_read_by_machine_and_a_silent_one_is_named(tmp_path):
    for machine, pushed in (
        ("near", "2026-02-01T11:55:00+00:00"),
        ("far", "2026-02-01T03:00:00+00:00"),
        ("here", "2026-02-01T11:55:00+00:00"),
    ):
        ledger(tmp_path / f"dir-{machine}")
        stamp(tmp_path / f"dir-{machine}", machine, pushed)
    ledger(tmp_path / "unstamped")
    (tmp_path / "a-file").write_text("x")
    source = day.from_mirrors(tmp_path, skip=["here"])
    got = day.collect(WINDOW, sources={"m": source})
    assert sorted(s["machine"] for s in got["sessions"]) == ["far", "near", "unstamped"]
    assert sorted(r["machine"] for r in got["late"]) == ["far", "unstamped"]
    page = day.render(got)
    assert "far last sent its ledgers 2026-02-01T03:00:00+00:00" in page


def test_a_missing_mirror_folder_costs_the_other_sources_nothing(tmp_path):
    ledger(tmp_path / "own")
    got = day.collect(
        WINDOW,
        sources={
            "mirrors": day.from_mirrors(tmp_path / "nowhere"),
            "ledgers": day.from_ledgers(tmp_path / "own", machine="m1"),
        },
    )
    assert len(got["sessions"]) == 1 and list(got["failed"]) == ["mirrors"]
    assert "mirrors could not be read" in day.render(got)


def test_github_is_asked_for_the_window_and_a_full_answer_says_it_was_cut():
    asked = []

    def search(argv):
        asked.append(argv)
        n = day.GH_LIMIT if argv[0] == "issues" else 1
        return [{"url": f"https://github.com/o/r/{i}", "title": "T"} for i in range(n)]

    got = day.collect(WINDOW, sources={"gh": day.from_github(search=search)})
    assert "--merged-at=2026-02-01T00:00:00Z..2026-02-01T12:00:00Z" in asked[0]
    assert (len(got["merged"]), len(got["opened"])) == (1, day.GH_LIMIT)
    assert [r["what"] for r in got["cut"]] == ["opened"]


def test_the_page_cannot_be_broken_by_what_a_ledger_or_a_title_says(tmp_path):
    text = LEDGER.replace("squash or rebase?", "<img src=x> [x](javascript:alert(1))")
    ledger(tmp_path, text=text)
    evil = {"kind": "merged", "url": "https://e.org", "title": "a](javascript:x) <b>"}
    got = day.collect(
        WINDOW,
        sources={
            "l": day.from_ledgers(tmp_path, machine="m1"),
            "gh": lambda w: [evil],
        },
    )
    page = day.render(got)
    assert "<img" not in page and "<b>" not in page
    assert "](javascript:" not in page.replace("\\](javascript:", "")


@pytest.mark.parametrize(
    ("since", "until"), [("", ""), ("yesterdayish", ""), ("1h", "2h"), ("1h", "1h")]
)
def test_a_window_that_is_none_is_refused(since, until):
    with pytest.raises(ValueError):
        Window.of(since, until=until, now=NOW)


def test_the_verb_reads_the_mirrors_the_config_names(tmp_path):
    mirrors = tmp_path / "hosts"
    ledger(mirrors / "m2", at=datetime.now(timezone.utc).timestamp())
    config = tmp_path / "config.toml"
    config.write_text(f"[ledgers]\nmirrors = '{mirrors.as_posix()}'\n")
    got = tools.day("1h", config=config, ledger_dir=tmp_path / "none")
    assert [s["machine"] for s in got["found"]["sessions"]] == ["m2"]
    assert "**fixer** (m2)" in got["markdown"]
    assert tools.day("1h", ledger_dir=tmp_path / "none")["found"]["sessions"] == []
