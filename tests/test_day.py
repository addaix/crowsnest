"""What the sessions did in a window (#186): ledgers here, mirrored ones, GitHub."""

from __future__ import annotations

import json
import os
import time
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
    assert day.WIDER_SAYS in day.render(got)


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


# -- a time zone, and the ends of a day --------------------------------------------------


@pytest.fixture
def on_the_clock_of(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("this system cannot change its time zone in a process")

    def there(zone):
        monkeypatch.setenv("TZ", zone)
        time.tzset()

    yield there
    monkeypatch.undo()
    time.tzset()


def utc(moment):
    return moment.astimezone(timezone.utc).strftime("%m-%dT%H:%M")


@pytest.mark.parametrize(
    ("zone", "now", "midnight"),
    [
        ("America/Los_Angeles", (2026, 2, 2, 5), "02-01T08:00"),
        ("Asia/Kolkata", (2026, 2, 1, 20), "02-01T18:30"),
        ("America/New_York", (2026, 11, 1, 20), "11-01T04:00"),  # the clocks went back
        ("America/New_York", (2026, 3, 8, 20), "03-08T05:00"),  # the clocks went forward
    ],
)
def test_today_begins_at_midnight_on_the_wall_clock(on_the_clock_of, zone, now, midnight):
    on_the_clock_of(zone)
    window = Window.of("today", now=datetime(*now, tzinfo=timezone.utc))
    assert utc(window.since) == midnight
    page = day.render(day.collect(window, sources={}))
    first, last = page.splitlines()[2].split(" to ")
    assert first.split()[1] == "00:00" and first.split()[0] <= last.split()[0]


def test_a_time_without_a_zone_is_on_this_machines_clock(on_the_clock_of):
    on_the_clock_of("America/Los_Angeles")
    window = Window.of("2026-02-01", until="2026-02-02", now=NOW)
    assert (utc(window.since), utc(window.until)) == ("02-01T08:00", "02-02T08:00")
    page = day.render(day.collect(window, sources={}))
    assert "2026-02-01 00:00 to 2026-02-02 00:00 UTC-08:00" in page
    assert Window.of("2026-01-31", until="today", now=NOW).until.hour == 0


def test_a_window_over_a_clock_change_says_the_zone_at_both_ends(on_the_clock_of):
    on_the_clock_of("America/New_York")
    window = Window.of("2026-10-31", until="2026-11-02")
    page = day.render(day.collect(window, sources={}))
    assert "2026-10-31 00:00 UTC-04:00 to 2026-11-02 00:00 UTC-05:00" in page


def test_a_span_longer_than_time_is_refused():
    with pytest.raises(ValueError, match="longer ago"):
        Window.of("99999999999d")


# -- what a ledger can and cannot say about a window -------------------------------------

AFTER = datetime(2026, 2, 3, tzinfo=timezone.utc).timestamp()
SILENT = "state: working\nsessions: a1@main as x · first seen {first}\n"


def read(folder, **kwargs):
    source = day.from_ledgers(folder, machine="m1", **kwargs)
    return day.collect(WINDOW, sources={"l": source})


def test_a_session_that_wrote_again_since_is_not_dropped_in_silence(tmp_path):
    ledger(tmp_path, at=AFTER)  # first seen inside the window
    ledger(tmp_path, "maybe", at=AFTER, first="2026-01-01T08:00Z", text=SILENT)
    ledger(tmp_path, "undated", at=AFTER, first="t", text=SILENT)
    ledger(tmp_path, "later", at=AFTER, first="2026-02-02T08:00Z", text=SILENT)
    got = read(tmp_path)
    assert [(s["name"], s["written_since"]) for s in got["sessions"]] == [("fixer", True)]
    assert [r["name"] for r in got["unsure"]] == ["maybe", "undated"]
    page = day.render(got)
    assert "2 sessions wrote again since" in page and "maybe (m1), undated (m1)" in page
    assert "later (m1)" not in page and "**later**" not in page


@pytest.mark.parametrize(
    "line", ["last said: 2026-02-01T09:00:00+00:00 · x", "state at: 2026-02-01T09:00:00Z"]
)
def test_a_time_inside_the_ledger_places_it_in_the_window(tmp_path, line):
    text = SILENT + line + "\n"
    ledger(tmp_path, at=AFTER, first="2026-01-01T08:00Z", text=text)
    assert [s["name"] for s in read(tmp_path)["sessions"]] == ["fixer"]


@pytest.mark.parametrize(
    ("first", "at", "started_before", "marked"),
    [
        ("2026-02-01T08:00Z", INSIDE, False, False),
        ("2026-01-20T08:00Z", INSIDE, True, True),
        ("once", INSIDE, None, True),
        ("2026-02-01T08:00Z", AFTER, False, True),
    ],
)
def test_a_ledger_that_covers_more_is_marked_everywhere_it_shows(
    tmp_path, first, at, started_before, marked
):
    ledger(tmp_path, first=first, at=at)
    got = read(tmp_path)
    assert got["sessions"][0]["started_before"] is started_before
    page = day.render(got)
    assert (day.WIDER_SAYS in page) is marked
    shown = [x for x in page.splitlines() if "**fixer**" in x]
    assert len(shown) >= 5 and all((day.WIDER in x) is marked for x in shown)


def test_only_a_line_that_names_what_landed_is_shipped(tmp_path):
    text = """state: done
open questions:
- squash,
  or rebase
  the lot?
- none

## Notes

closed: o/r#4
closed: not yet
closed: no, o/r#5 is still open
noissue: https://github.com/o/r/pull/9
partial: o/r#6, the parser half
partial: nothing landed yet
```
closed: o/r#7
```
"""
    ledger(tmp_path, text=text)
    got = read(tmp_path)
    (one,) = got["sessions"]
    assert one["shipped"] == ["closed: o/r#4", "noissue: https://github.com/o/r/pull/9"]
    assert one["partial"] == ["partial: o/r#6, the parser half"]
    assert one["open_questions"] == ["squash, or rebase the lot?"]
    page = day.render(got)
    assert "| m1 | 1 | 2 | 1 |" in page and "## Landed in part" in page


# -- files that are not what they seem ---------------------------------------------------


def test_the_listed_file_is_the_one_read_and_what_is_no_ledger_is_named(tmp_path):
    ledger(tmp_path, "my notes")
    ledger(tmp_path, "._fixer")
    (tmp_path / "folder.md").mkdir()
    os.utime(tmp_path / "folder.md", (INSIDE, INSIDE))
    got = read(tmp_path)
    assert [(s["name"], s["state"]) for s in got["sessions"]] == [("my notes", "done")]
    assert [r["name"] for r in got["unread"]] == ["folder.md"]
    assert "folder.md (m1) was not read: it is not a file" in day.render(got)


def test_one_bad_ledger_or_stamp_costs_no_other(tmp_path, monkeypatch):
    from crowsnest import ledger as ledgers

    ledger(tmp_path / "a", "a-far", first="9999999999d")
    ledger(tmp_path / "a", "b-bad")
    ledger(tmp_path / "a", "c-good")
    stamp(tmp_path / "a", "a", "99999999999d")
    ledger(tmp_path / "b", "good")
    real = ledgers.read_ledger_file

    def reading(path, **kwargs):
        if path.stem == "b-bad":
            raise OverflowError("too large")
        return real(path, **kwargs)

    monkeypatch.setattr(ledgers, "read_ledger_file", reading)
    got = day.collect(WINDOW, sources={"m": day.from_mirrors(tmp_path, skip=())})
    assert sorted(s["name"] for s in got["sessions"]) == ["a-far", "c-good", "good"]
    assert [r["why"] for r in got["unread"]] == ["too large"] and not got["failed"]


@pytest.mark.skipif(os.name == "nt", reason="making a link needs a privilege there")
def test_a_mirror_cannot_point_outside_its_own_folder(tmp_path):
    secret = ledger(tmp_path / "elsewhere", "secret")
    mirrors = tmp_path / "hosts"
    ledger(mirrors / "box")
    (mirrors / "box" / "link.md").symlink_to(secret)
    (mirrors / "other").symlink_to(tmp_path / "elsewhere")
    got = day.collect(WINDOW, sources={"m": day.from_mirrors(mirrors)})
    assert [s["name"] for s in got["sessions"]] == ["fixer"]
    assert [r["name"] for r in got["unread"]] == ["link.md", "its folder"]
    # this machine's own ledger folder is the person's to arrange
    (tmp_path / "own").mkdir()
    (tmp_path / "own" / "link.md").symlink_to(secret)
    assert [s["name"] for s in read(tmp_path / "own")["sessions"]] == ["link"]


def test_a_mirror_with_this_machines_name_is_left_out_and_said(tmp_path):
    from crowsnest.ledger_mirror import machine_name

    ledger(tmp_path / "twin")
    stamp(tmp_path / "twin", machine_name(), "2026-02-01T11:55:00+00:00")
    got = day.collect(WINDOW, sources={"m": day.from_mirrors(tmp_path)})
    assert got["sessions"] == [] and got["skipped"][0]["folder"] == "twin"
    assert "`twin` was left out" in day.render(got)


# -- the page ----------------------------------------------------------------------------


def test_the_page_holds_no_control_or_direction_characters(tmp_path):
    text = "state: \x1b[31mred\x1b]0;title\x07 \u202egnp.exe\n"
    ledger(tmp_path / "x", text=text)
    stamp(tmp_path / "x", "m|x\x1b[2J", "2026-02-01T11:55:00+00:00")
    got = day.collect(WINDOW, sources={"m": day.from_mirrors(tmp_path)})
    page = day.render(got)
    assert not {"\x1b", "\x07", "\u202e"} & set(page)
    assert "| m\\|x[2J | 1 | 0 | 0 |" in page


def test_the_newest_is_first_and_a_title_cannot_end_its_link(tmp_path):
    ledger(tmp_path, "early", at=INSIDE - 60)
    ledger(tmp_path, "late", at=INSIDE)
    assert [s["name"] for s in read(tmp_path)["sessions"]] == ["late", "early"]
    pr = {"kind": "merged", "url": "https://e.org/1", "title": "a](https://evil.org) b"}
    page = day.render(day.collect(WINDOW, sources={"gh": lambda w: [pr]}))
    assert "[a\\](https://evil.org) b](https://e.org/1)" in page


def test_the_end_of_the_window_counts():
    assert WINDOW.holds(INSIDE) and not WINDOW.holds(AFTER) and not WINDOW.holds(BEFORE)


def test_the_verb_asks_github_only_when_told_and_reads_the_configured_ledgers(
    tmp_path, monkeypatch
):
    ledger(tmp_path / "mine", at=datetime.now(timezone.utc).timestamp())
    config = tmp_path / "config.toml"
    config.write_text(f"[report]\nledger_dir = '{(tmp_path / 'mine').as_posix()}'\n")
    pr = {"kind": "merged", "url": "https://e.org/1", "title": "T"}
    monkeypatch.setattr(day, "from_github", lambda: lambda window: [pr])
    got = tools.day("1h", config=config)["found"]
    assert [s["name"] for s in got["sessions"]] == ["fixer"] and got["merged"] == []
    assert tools.day("1h", config=config, github=True)["found"]["merged"] == [pr]


# -- what a second reading found -----------------------------------------------------------


def _session(tmp_path, text, *, at=INSIDE, window=WINDOW):
    ledger(tmp_path, text=text, at=at)
    got = day.collect(window, sources={"l": day.from_ledgers(tmp_path, machine="m1")})
    return (got["sessions"] or [None])[0], got


def test_questions_without_bullets_are_each_one(tmp_path):
    asks = "\n".join(f"{n}. question {n}, {'long ' * 20}?" for n in range(1, 7))
    one, got = _session(tmp_path, f"open questions:\n{asks}\n")
    assert len(one["open_questions"]) == 6
    page = day.render(got)
    assert "| m1 | 1 | 0 | 6 |" in page and "question 6" in page
    plain, _ = _session(
        tmp_path, "open questions:\nsquash?\nwhich key?\n* rebase\n  it?\n"
    )
    assert plain["open_questions"] == ["squash?", "which key?", "rebase it?"]


def test_fences_that_never_close_cost_no_time(tmp_path):
    text = "closed: o/r#4\n" + ("`" * 60 + "x\n") * 2000 + "closed: o/r#5\n"
    began = time.monotonic()
    one, _ = _session(tmp_path, text.replace("{", "").replace("}", ""))
    assert one["shipped"] == ["closed: o/r#4", "closed: o/r#5"]
    assert time.monotonic() - began < 5


def test_a_line_that_starts_with_no_can_still_have_shipped(tmp_path):
    text = (
        "~~~\nclosed: o/r#1\n~~~\nnoissue: No more flicker, https://e.org/pull/9\n"
        "closed: No-op release fixed o/r#3\nclosed: No, o/r#4 is open\n"
        "closed: no - o/r#5 is open\nclosed: no (o/r#6 is open)\n"
        "closed: no\u2014 o/r#7 is open\nclosed: No- o/r#8 is open\n"
        "noissue: No --verify flag any more, o/r#9\nnoissue: No (more) hangs, o/r#10\n"
    )
    one, _ = _session(tmp_path, text)
    assert one["shipped"] == [
        "noissue: No more flicker, https://e.org/pull/9",
        "closed: No-op release fixed o/r#3",
        "noissue: No --verify flag any more, o/r#9",
        "noissue: No (more) hangs, o/r#10",
    ]


def test_a_window_without_an_end_holds_what_is_written_while_it_is_read(tmp_path):
    ahead = NOW.timestamp() + 30
    window = Window.of("12h", now=NOW)
    one, got = _session(tmp_path, "state: done\n", at=ahead, window=window)
    assert one["written_since"] is False and not got.get("unsure")


@pytest.mark.parametrize(
    ("line", "listed"),
    [
        ("last asked: 2026-02-01T09:00:00+00:00 · go on\n", True),
        ("sessions: 5ef2882a@main as x · first seen 2026-02-01T09:00Z\n", True),
        ("last asked: 2026-01-20T09:00:00+00:00 · go on\n", False),
    ],
)
def test_what_places_a_ledger_written_since(tmp_path, line, listed):
    one, got = _session(tmp_path, line, at=AFTER)
    assert (one is not None) is listed and bool(got.get("unsure")) is not listed


def _begun(*entries):
    listed = "\n".join(f"- 5ef2882{n}@main as x · {e}" for n, e in enumerate(entries))
    return f"state: done\nsessions:\n{listed}\n"


@pytest.mark.parametrize(
    ("entries", "before"),
    [
        (["first seen 2026-02-01T09:00Z", "first seen 2026-01-02T09:00Z"], True),
        (["first seen 2026-02-01T08:00Z", "first seen 2026-02-01T09:00Z"], False),
        (["first seen some day", "first seen 2026-02-01T09:00Z"], None),
        (["first seen some day", "first seen 2026-01-02T09:00Z"], True),
    ],
)
def test_the_earliest_session_says_when_it_began(tmp_path, entries, before):
    one, _ = _session(tmp_path, _begun(*entries))
    assert one["started_before"] is before


def test_a_long_line_is_cut_on_the_page_only(tmp_path):
    one, got = _session(tmp_path, f"closed: o/r#4 {'word ' * 200}end\n")
    assert one["shipped"][0].endswith("end")
    assert "word" in day.render(got) and "end" not in day.render(got).split("## ")[1]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no pipes in folders here")
def test_a_stamp_that_is_a_pipe_does_not_hang(tmp_path):
    ledger(tmp_path / "m2")
    os.mkfifo(tmp_path / "m2" / "_mirror.json")
    got = day.collect(WINDOW, sources={"m": day.from_mirrors(tmp_path)})
    assert [s["machine"] for s in got["sessions"]] == ["m2"]


def test_a_mirror_folder_is_read_for_what_it_is(tmp_path):
    ledger(tmp_path / ".tmp")
    ledger(tmp_path / "listed")
    (tmp_path / "listed" / "_mirror.json").write_text("[1]")
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text('{"machine": "other", "pushed_at": "2026-02-01T11:55:00Z"}')
    ledger(tmp_path / "linked")
    try:
        (tmp_path / "linked" / "_mirror.json").symlink_to(elsewhere)
    except OSError:
        pytest.skip("no symlinks here")
    got = day.collect(WINDOW, sources={"m": day.from_mirrors(tmp_path)})
    assert {s["machine"] for s in got["sessions"]} == {"listed", "linked"}
    assert {r["machine"] for r in got["late"]} == {"listed", "linked"}


@pytest.mark.parametrize(
    "says",
    [
        "no ([o/r#6](https://e.org/6) is open)",
        "no (o/r#6 is open), waits on CI",
        "no (o/r#6 is open) yet",
        "no (see o/r#6 (draft))",
        "no (o/r#6 is open): blocked",
        "no (o/r#6 is open)!",
        "no (o/r#6 is open",
        "no (still open), o/r#6",
        "no -> o/r#6 is open",
        "no! o/r#6 is open",
        "no (still open) o/r#6",
        "no (CI red) until o/r#6 lands",
        "no (needs review) PR https://e.org/pull/6",
        "none yet, o/r#6 is open",
        "none (o/r#6 is open)",
    ],
)
def test_a_no_with_its_reason_ships_nothing(says):
    assert day._landed(f"closed: {says}", ["closed"]) == []


@pytest.mark.parametrize(
    "says",
    [
        "No (more) hangs, o/r#10",
        "No (more) `hang`, o/r#10",
        "No ( longer ) /tmp writes, o/r#10",
        "No --flag, o/r#1",
        "No -v flag any more, o/r#2",
    ],
)
def test_a_change_named_for_what_it_takes_away_is_shipped(says):
    assert day._landed(f"closed: {says}", ["closed"]) == [f"closed: {says}"]
