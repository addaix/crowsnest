"""The tile board (the action-first pass, B1 to B3): one tile per shown session, each a
link to its row, drawn in tone, in the spec's order, above the registers.

Every roster here is a plain dict shaped like `tools.roster()` returns, so these test the
renderer alone.
"""

from __future__ import annotations

import re
from datetime import datetime

import pytest

from crowsnest.report import BOARD_SCRIPT, CONSOLE_CSS, DECK_SCRIPT, render_report

STAMP = "2026-02-01T12:00:00Z"


def since(seconds_ago: float) -> float:
    return datetime.fromisoformat(STAMP.replace("Z", "+00:00")).timestamp() - seconds_ago


def row(label, *, status="idle", ago=30, verdict=None, **activity):
    return {
        "label": label,
        "project": "demo",
        "status": status,
        "waiting_for": "",
        "status_since": since(ago),
        "activity": activity,
        "verdict": verdict,
    }


def needs(label, reason):
    return row(label, verdict={"group": "needs_you", "why": "action", "reason": reason})


def fleet():
    return [
        needs("asker", "Merge the release branch into main"),
        needs("terse", "1."),
        row("doer", status="busy", in_flight=["Bash: pytest"]),
        row("ender", last_assistant_text="All done, tests green."),
        row("silent", ago=86400 * 3, verdict={"group": "unclassified", "why": ""}),
        row(
            "closer",
            ago=86400,
            verdict={"group": "safe_to_close", "why": "", "reason": "Nothing open."},
        ),
    ]


def page(rows=None, **kw):
    return render_report(
        {"sessions": fleet() if rows is None else rows, "counts": {}},
        made_at=STAMP,
        tz="UTC",
        **kw,
    )


def board(html: str) -> str:
    return re.search(r'<section class="board".*?</section>', html, re.DOTALL).group(0)


def view(html: str, key: str = "session") -> str:
    body = board(html).split(f'<div class="view view--{key}">', 1)[1]
    return body.split('<div class="view view--', 1)[0]


def tiles(html: str, key: str = "session") -> list[tuple[str, str]]:
    """``(tile classes, session id)`` in the order the ``key`` view draws them."""
    return re.findall(
        r'<li class="(tile [^"]*)"><a href="#session-([\w-]+)">', view(html, key)
    )


def test_every_session_is_one_tile_and_every_tile_lands_on_its_row():
    html = page()
    found = tiles(html)
    assert sorted(label for _, label in found) == sorted(r["label"] for r in fleet())
    for _, label in found:
        assert html.count(f'id="session-{label}"') == 1


def test_the_board_sits_between_the_masthead_and_the_registers():
    html = page()
    assert (
        html.index("</header>")
        < html.index('class="board"')
        < html.index('id="needs-you"')
    )


def test_tiles_run_needs_you_then_what_moved_then_unknown_then_finished():
    kinds = [(label, cls.split()[1]) for cls, label in tiles(page())]
    assert kinds == [
        ("asker", "tile--card"),
        ("terse", "tile--card"),
        ("ender", "tile--pair"),
        ("doer", "tile--pair"),
        ("silent", "tile--chip"),
        ("closer", "tile--chip"),
    ]


def test_a_needs_you_tile_says_what_to_do_or_says_it_cannot():
    html = board(page())
    asker = html.split('href="#session-asker">', 1)[1].split("</li>", 1)[0]
    assert '<span class="tile-line">Merge the release branch into main</span>' in asker
    terse = html.split('href="#session-terse">', 1)[1].split("</li>", 1)[0]
    assert 'class="tile-line is-raw"' in terse and "1." not in terse


def test_a_generated_line_leads_the_tile_when_there_is_one():
    html = board(page(action_line=lambda r: {"line": "Approve the merge"}))
    asker = html.split('href="#session-asker">', 1)[1].split("</li>", 1)[0]
    assert "Approve the merge" in asker and 'title="' in asker


def test_an_unclassified_session_is_drawn_unknown_not_calm():
    found = {label: cls for cls, label in tiles(page())}
    assert "tone-unsure" in found["silent"]
    assert "tone-done" in found["closer"] or "tone-free" in found["closer"]
    assert "tone-unsure" not in found["closer"]


def test_go_through_them_counts_the_needs_you_register_and_jumps_to_it():
    html = board(page())
    assert '<a class="go-through" href="#needs-you">Go through them (2)</a>' in html
    assert "go-through" not in board(page([row("doer", status="busy")]))


def test_the_static_page_carries_no_board_script():
    assert "<script" not in page()
    assert BOARD_SCRIPT not in page()
    assert DECK_SCRIPT not in page() and ".deck-bar" not in page()


def test_the_interactive_page_opens_a_folded_register_to_land_a_jump():
    html = page(interactive=True)
    assert BOARD_SCRIPT in html
    assert 'addEventListener("hashchange"' in BOARD_SCRIPT


def test_go_through_them_is_a_deck_only_where_script_runs():
    """Without script the button is the link to the register, whose rows are the cards."""
    html = page(interactive=True)
    assert DECK_SCRIPT in html and CONSOLE_CSS in html
    assert '<a class="go-through" href="#needs-you">' in html
    assert ".deck li.row:not(.current){display:none}" in CONSOLE_CSS
    # It presses the row's own buttons, so it writes nothing they would not.
    for key in ("s: ()", "l: ()", "d: ()", "o: ()", "ArrowRight", "ArrowLeft", "Escape"):
        assert key in DECK_SCRIPT, key
    assert "localStorage" not in DECK_SCRIPT and "fetch(" not in DECK_SCRIPT


# -- the grouped views are `crowsnest groups` ---------------------------------------------


def _graph(*edges):
    names = [r["label"] for r in fleet()]
    parents = dict(edges)
    return {
        "nodes": [
            {"name": n, "session_id": f"id-{n}", "parent": parents.get(n)} for n in names
        ]
    }


def _identified():
    return [{**r, "session_id": f"id-{r['label']}"} for r in fleet()]


def grouped(html: str, key: str) -> list[tuple[str, list[str]]]:
    """``(head, sessions)`` in the order the ``key`` view draws its groups."""
    return [
        (
            re.search(r'class="view-head"><b>([^<]*)</b>', part).group(1),
            sorted(re.findall(r'href="#session-([\w-]+)"', part)),
        )
        for part in view(html, key).split('<div class="view-group">')[1:]
    ]


def test_sessions_stand_under_the_one_that_started_them():
    graph = _graph(("doer", "ender"), ("silent", "doer"), ("asker", "gone"))
    html = render_report(
        {"sessions": _identified(), "counts": {}, "lineage": graph},
        made_at=STAMP,
        tz="UTC",
    )
    assert '<label for="board-by-starter">Started by</label>' in board(html)
    assert grouped(html, "starter") == [
        ("ender", ["doer", "ender", "silent"]),
        (
            "On their own",
            ["asker", "closer", "terse"],
        ),  # last, though two need the person
    ]


@pytest.mark.parametrize("lineage", [None, _graph()])
def test_with_no_session_started_by_another_the_view_is_not_offered(lineage):
    html = render_report(
        {"sessions": _identified(), "counts": {}, "lineage": lineage},
        made_at=STAMP,
        tz="UTC",
    )
    assert "board-by-starter" not in board(html)
    assert "board-by-starter" not in board(page())  # rows without an id are not one fleet


@pytest.mark.parametrize(("by", "key"), [("project", "project"), ("session", "starter")])
def test_the_page_and_the_command_group_alike(monkeypatch, by, key):
    from crowsnest import tools

    repos = ("acme/app", "other/app", "acme/app", "", "", "acme/lib")
    rows = [
        {**r, "repo_url": f"https://github.com/{repo}" if repo else "", "project": "proj"}
        for r, repo in zip(_identified(), repos, strict=True)
    ]
    graph = _graph(("doer", "ender"), ("closer", "silent"))
    monkeypatch.setattr(tools, "roster", lambda **kw: {"sessions": rows})
    monkeypatch.setattr(tools, "lineage", lambda **kw: graph)
    said = [g["sessions"] for g in tools.groups(by=by)["groups"]]
    html = render_report(
        {"sessions": rows, "counts": {}, "lineage": graph}, made_at=STAMP, tz="UTC"
    )
    drawn = [found for head, found in grouped(html, key) if head != "On their own"]
    assert sorted(drawn) == sorted(g for g in said if by == "project" or len(g) > 1)


def test_a_view_is_offered_for_what_the_board_draws():
    """A session marked Done is off the board: the one that started it stands alone."""
    from crowsnest import attention
    from crowsnest.rows import dflt_row_context

    sessions = [r for r in _identified() if r["label"] in ("asker", "doer")]
    roster = {"sessions": sessions, "counts": {}, "lineage": _graph(("asker", "doer"))}
    store = {}
    html = render_report(roster, made_at=STAMP, tz="UTC", store=store)
    assert "board-by-starter" in board(html)
    context = dflt_row_context()
    asker = next(r for r in sessions if r["label"] == "asker")
    now = datetime.fromisoformat(STAMP.replace("Z", "+00:00"))
    attention.update(
        context.item(asker),
        lambda record: attention.done(record, context.rev(asker), now=now),
        store=store,
    )
    html = render_report(roster, made_at=STAMP, tz="UTC", store=store)
    assert "session-asker" not in board(html) and "board-by-starter" not in board(html)


def test_two_heads_of_one_name_are_told_apart_and_a_name_stays_text():
    lead = "<i>lead"
    rows = [
        {**fleet()[n], "label": name, "session_id": sid, "home": home}
        for n, (name, sid, home) in enumerate(
            [
                (lead, "l1", "mac"),
                ("w1", "s1", "mac"),
                (lead, "l2", "box"),
                ("w2", "s2", "box"),
            ]
        )
    ]
    nodes = [
        {"name": f"{r['label']}@{r['home']}", "session_id": r["session_id"], "parent": up}
        for r, up in zip(rows, (None, f"{lead}@mac", None, f"{lead}@box"), strict=True)
    ]
    html = render_report(
        {"sessions": rows, "counts": {}, "lineage": {"nodes": nodes}},
        made_at=STAMP,
        tz="UTC",
    )
    heads = re.findall(r'class="view-head"><b>(.*?)</b>', view(html, "starter"))
    assert sorted(heads) == ["&lt;i&gt;lead@box", "&lt;i&gt;lead@mac"]


def test_the_views_of_one_page_do_not_outlive_it():
    from crowsnest import report

    before = report._groupings.get()
    page()
    assert report._groupings.get() is before


def test_the_styles_show_one_view_at_a_time():
    html = page()
    for key in ("project", "theme", "starter"):
        assert f"#board-by-{key}:checked~.view--{key}" in html
        assert f"#board-by-{key}:checked~.view--session" in html
    assert re.search(
        r"\.view--project,\.view--theme,\.view--starter\{display:none\}", html
    )


def test_a_circle_of_starts_still_has_one_head_each():
    from crowsnest.groupings import live_roots

    rows = [{"session_id": s} for s in "abc"]
    roots = live_roots(rows, {"a": "b", "b": "c", "c": "a"})
    assert set(roots) == set("abc") and live_roots(rows, {"a": "a"})["a"] == "a"
