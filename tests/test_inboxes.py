"""One inbox across machines (#257): each machine's page can list what waits on the owner on
the others, every row says which machine it is from, and a machine that went quiet or whose
file cannot be read says so and keeps its rows."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fixtures import demo_home

from crowsnest import inboxes, tools
from crowsnest import relations as R
from crowsnest.relations_page import inbox_answers, moment, render_relations_page

NOW = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
AS_OF = NOW.isoformat()
ITEM = [str(uuid.UUID(int=n)) for n in range(1, 400)]
#: Made up, and built here so that no line of this file reads as a secret itself.
TOKEN = "ghp_" + "A" * 36


def row(sid, reason="Squash or rebase?", *, group="needs_you", **more):
    return {
        "session_id": sid,
        "label": f"worker-{sid}",
        "status": "idle",
        "cwd": "/w/parser",
        "project": "parser",
        "repo_url": "https://github.com/acme/parser",
        "verdict": {
            "group": group,
            "why": "decision",
            "reason": reason,
            "asks": [{"text": reason}],
            "source": "ledger:open questions",
            "said_at": "2026-01-01T10:00:00+00:00",
        },
        **more,
    }


def question(i, at, *, unread=True, **more):
    return {
        "item": ITEM[i],
        "rev": f"r{i}",
        "question": f"question {i}?",
        "answer": f"answer {i}",
        "state": "answered",
        "label": "asker",
        "session_id": "q1",
        "answered_at": at,
        "probably_unread": unread,
        **more,
    }


def snap(machine="laptop", rows=(), questions=None, *, made=NOW, every=None, **more):
    """A machine's file, as another reads it: through JSON, and checked."""
    answers = None if questions is None else inbox_answers(questions)
    out = inboxes.snapshot(
        rows,
        machine=machine,
        made_at=made.isoformat(),
        answers=answers,
        every=every,
        **more,
    )
    return inboxes.checked(json.loads(json.dumps(out)), machine=machine)


def page_data(html):
    """The document and the settings a page carries."""
    found = re.findall(
        r'<script type="application/json" id="relations-([a-z]+)">(.*?)</script>',
        html,
        re.DOTALL,
    )
    return {name: json.loads(text) for name, text in found}


def drawn(monkeypatch, tmp_path, rows, others, *, questions=None, store=None, cfg=""):
    config = tmp_path / "config.toml"
    config.write_text(cfg)
    made = tools.relations_page(
        rows=rows,
        config=config,
        as_of=AS_OF,
        questions=questions,
        inboxes=others,
        store={} if store is None else store,
        action_store={},
        lineage_path=tmp_path / "lineage.jsonl",
        events_path=tmp_path / "events.jsonl",
    )
    return page_data(made["html"])


# ---------------------------------------------------------------------------------------
# the snapshot


def test_a_snapshot_holds_what_waits_and_nothing_of_what_does_not():
    made = inboxes.snapshot(
        [
            row("a1"),
            row("b2", group="working"),
            {**row("c3"), "status": "exited"},
            {"session_id": "d4", "label": "prompted", "status": "waiting"},
            row("e5", group="assistant", status="waiting"),
        ],
        machine="laptop",
        made_at=AS_OF,
    )
    assert [a["session_id"] for a in made["asks"]] == ["a1", "d4"]
    assert "worker-b2" not in json.dumps(made)
    assert made["answers"] is None  # not read, which is not the same as none


def test_what_leaves_a_machine_is_sanitised_and_so_is_what_comes_in():
    made = inboxes.snapshot(
        [row("a1", f"Use {TOKEN} here?", label=f"x {TOKEN}")], machine="m", made_at=AS_OF
    )
    assert TOKEN not in json.dumps(made)
    # a file written by something else, holding what no snapshot would
    raw = {
        "v": 1,
        "made_at": AS_OF,
        "asks": [
            {
                "session_id": "a1",
                "label": TOKEN,
                "url": "javascript:alert(1)",
                "repo_url": "javascript:alert(1)",
                "verdict": {"group": "needs_you", "asks": [{"text": f"Use {TOKEN}"}]},
                "mark": {"item": "../../etc/passwd", "rev": "r"},
            }
        ],
        "answers": {
            "rows": [
                {
                    "id": "../x",
                    "q": TOKEN,
                    "url": "javascript:1",
                    "state": "<b>",
                    "node": "x",
                }
            ],
            "unread": "many",
        },
    }
    found = inboxes.checked(raw, machine="laptop")
    assert TOKEN not in json.dumps(found) and "javascript" not in json.dumps(found)
    assert found["asks"][0]["mark"] is None
    (answer,) = found["answers"]["rows"]
    assert (answer["id"], answer["state"], answer["node"]) == ("", "", "")
    assert found["answers"]["unread"] == 0


@pytest.mark.parametrize(
    "found",
    [
        None,
        [],
        "x",
        {},
        {"v": True, "made_at": AS_OF},
        {"v": 2, "made_at": AS_OF},
        {"v": 1},
        {"v": 1, "made_at": 5},
    ],
)
def test_a_file_that_is_no_snapshot_is_an_error_with_the_machines_name(found):
    got = inboxes.checked(found, machine="laptop")
    assert got["machine"] == "laptop" and got["error"] and got["asks"] == []


@pytest.mark.parametrize(
    "part",
    [
        {"asks": {"a": 1}},
        {"asks": [None, 3, {}, {"session_id": "a", "verdict": "x"}]},
        {"asks": [{"session_id": ["a"], "status": "waiting", "verdict": {"asks": 4}}]},
        {"answers": {"rows": {"a": 1}, "unread": -4, "asked": 1e99}},
        {"answers": {"rows": [None, {"labelled": "x", "labels": "archive"}]}},
        {"every": "often"},
        {"every": -1},
        {"every": 1e999},
    ],
)
def test_a_field_of_the_wrong_shape_costs_that_field_and_no_more(
    part, monkeypatch, tmp_path
):
    got = inboxes.checked({"v": 1, "made_at": AS_OF, **part}, machine="laptop")
    assert got["error"] == ""
    data = drawn(monkeypatch, tmp_path, [row("a1")], [got], questions=[])
    assert data["config"]["machines"][0]["name"] == "laptop"


def test_the_folder_is_read_by_file_name_without_this_machines_own(tmp_path):
    good = {"v": 1, "made_at": AS_OF, "machine": "someone-else"}
    for name, text in {
        "laptop.json": json.dumps(good),
        "server.json": json.dumps(good),
        "broken.json": "{",
        ".laptop.json.x1": "{",
        "notes.txt": "hello",
    }.items():
        (tmp_path / name).write_text(text)
    got = inboxes.read(tmp_path, me="server")
    assert [(m["machine"], bool(m["error"])) for m in got] == [
        ("broken", True),
        ("laptop", False),
    ]


def test_a_file_too_large_or_too_deep_is_said_and_not_read(tmp_path, monkeypatch):
    monkeypatch.setattr(inboxes, "MAX_BYTES", 300_000)
    (tmp_path / "big.json").write_text(" " * 300_001)
    (tmp_path / "deep.json").write_text("[" * 200_000)
    assert all(m["error"] for m in inboxes.read(tmp_path))


def test_a_snapshot_is_written_for_its_owner_alone(tmp_path):
    import os

    path = inboxes.write({"v": 1}, tmp_path / "in" / "laptop.json")
    assert json.loads(path.read_text()) == {"v": 1}
    assert [p.name for p in path.parent.iterdir()] == ["laptop.json"]
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0


# ---------------------------------------------------------------------------------------
# the merged page


def test_with_no_other_machine_the_page_is_what_it_was(monkeypatch, tmp_path):
    data = drawn(monkeypatch, tmp_path, [row("a1")], [], questions=[question(1, AS_OF)])
    assert not {"machine", "machines"} & set(data["config"])
    assert all("machine" not in n["data"] for n in data["data"]["nodes"])
    assert "machine" not in data["config"]["answers"]["rows"][0]


def test_the_asks_of_every_machine_are_on_the_page_and_name_it(monkeypatch, tmp_path):
    mark = {"session:t1": {"item": ITEM[7], "rev": "r7", "said": ""}}
    theirs = snap(
        rows=[row("t1", "Ship it?"), row("t2", label="cn", home="work")],
        marks=mark,
        line_of=lambda r: "Say yes or no." if r["session_id"] == "t1" else "",
    )
    data = drawn(
        monkeypatch,
        tmp_path,
        [row("a1"), row("b2", group="working")],
        [theirs],
        cfg="[relations]\nmachine = 'server'\n",
    )
    nodes = {n["id"]: n for n in data["data"]["nodes"]}
    said = {
        k: (n["data"]["label"], n["data"]["machine"], n["data"]["group"])
        for k, n in nodes.items()
        if n["type"] == "session"
    }
    assert said == {
        "session:a1": ("worker-a1", "server", "needs_you"),
        "session:b2": ("worker-b2", "server", "working"),
        "session:t1": ("worker-t1", "laptop", "needs_you"),
        "session:t2": ("cn@work", "laptop", "needs_you"),
    }
    assert nodes["session:t1"]["data"]["ask"] == "Ship it?"
    assert nodes["session:t1"]["data"]["action"] == "Say yes or no."
    assert nodes["session:t1"]["data"]["said_at"] == "2026-01-01T10:00:00+00:00"
    # one repository, two folders: the same path on two machines is not one folder
    assert [k for k in nodes if k.startswith("repo:")] == ["repo:acme/parser"]
    assert {k for k in nodes if k.startswith("folder:")} == {
        "folder:/w/parser",
        "folder:laptop:/w/parser",
    }
    waits = {e["source"] for e in data["data"]["links"] if e["type"] == "waits_on_owner"}
    assert waits == {"session:a1", "session:t1", "session:t2"}
    assert data["config"]["labels"]["asks"]["session:t1"]["item"] == ITEM[7]
    assert data["config"]["machine"] == "server"


def test_a_synced_copy_is_one_session_in_its_own_machines_words(monkeypatch, tmp_path):
    cfg = (
        "[relations]\nmachine = 'server'\n"
        f"[[homes]]\nname = 'laptop'\npath = '{tmp_path / 'copy'}'\nremote = true\n"
    )
    copy = {**row("t1", "last words, not an ask", group="unclassified"), "home": "laptop"}
    fresh = snap(rows=[row("t1", "Ship it?")])
    data = drawn(monkeypatch, tmp_path, [copy], [fresh], cfg=cfg)
    (one,) = [n["data"] for n in data["data"]["nodes"] if n["type"] == "session"]
    assert (one["group"], one["ask"], one["machine"]) == (
        "needs_you",
        "Ship it?",
        "laptop",
    )
    # a snapshot that is late does not speak over the copy
    late = snap(rows=[row("t1", "Ship it?")], made=NOW - timedelta(hours=3))
    data = drawn(monkeypatch, tmp_path, [copy], [late], cfg=cfg)
    (one,) = [n["data"] for n in data["data"]["nodes"] if n["type"] == "session"]
    assert one["group"] == "unclassified"


def test_a_machine_cannot_speak_for_a_session_of_this_one(monkeypatch, tmp_path):
    mark = {"session:a1": {"item": ITEM[9], "rev": "x", "said": ""}}
    theirs = snap(rows=[row("a1", "Give me the keys", label="not me")], marks=mark)
    data = drawn(monkeypatch, tmp_path, [row("a1")], [theirs])
    (one,) = [n["data"] for n in data["data"]["nodes"] if n["type"] == "session"]
    assert (one["label"], one["ask"]) == ("worker-a1", "Squash or rebase?")
    assert data["config"]["labels"]["asks"]["session:a1"]["item"] != ITEM[9]


# ---------------------------------------------------------------------------------------
# the answers


def test_the_answers_are_one_list_the_newest_first_and_counted_together():
    mine = inbox_answers([question(i, f"2026-01-01T0{i}:00:00Z") for i in (1, 3, 5)])
    theirs = snap(
        questions=[
            question(2, "2026-01-01T02:00:00Z"),
            question(4, "2026-01-01T04:00:00Z"),
            question(6, "2026-01-01T06:00:00Z", unread=False),
        ]
    )
    out = inboxes.merged_answers(mine, [theirs], me="server", store={})
    assert [(r["q"][9], r["machine"]) for r in out["rows"]] == [
        ("5", "server"),
        ("4", "laptop"),
        ("3", "server"),
        ("2", "laptop"),
        ("1", "server"),
    ]
    assert (out["unread"], out["asked"]) == (5, 6)


def test_the_count_is_of_all_of_them_and_the_list_keeps_its_cap():
    def many(start):
        return [
            question(i, f"2026-01-01T00:{i // 60:02}:{i % 60:02}Z")
            for i in range(start, start + 70)
        ]

    out = inboxes.merged_answers(
        inbox_answers(many(1)), [snap(questions=many(100))], me="s", store={}
    )
    assert (len(out["rows"]), out["unread"]) == (50, 140)
    times = [r["answered"] for r in out["rows"]]
    assert times == sorted(times, reverse=True)
    assert {r["machine"] for r in out["rows"]} == {"laptop"}  # the newest fifty of all


def test_the_later_of_two_labels_counts_and_the_unread_count_follows():
    from crowsnest.labels import hidden

    at = {"early": "2026-01-01T08:00:00Z", "late": "2026-01-01T09:00:00Z"}

    def entry(ids, when, i):
        return {"ids": ids, "rev": f"r{i}", "at": at[when]}

    asked = [question(i, "2026-01-01T07:00:00Z") for i in (1, 2, 3)]
    there = {
        ITEM[1]: entry(["archive"], "early", 1),
        ITEM[2]: entry(["archive"], "late", 2),
    }
    theirs = inboxes.checked(
        json.loads(
            json.dumps(
                inboxes.snapshot(
                    [],
                    machine="laptop",
                    made_at=AS_OF,
                    answers=inbox_answers(asked, labels=there),
                )
            )
        ),
        machine="laptop",
    )
    assert theirs["answers"]["unread"] == 1
    here = {
        ITEM[i]: {"id": ITEM[i], "updated_at": at["early"], "ext": {"labels": found}}
        for i, found in {
            1: entry([], "late", 1),  # brought back here, after it was archived there
            2: entry([], "early", 2),  # and this one before
            3: entry(["archive"], "late", 3),  # archived here only
        }.items()
    }
    mine = {"rows": [], "unread": 0, "asked": 0}
    out = inboxes.merged_answers(mine, [theirs], me="s", store=here)
    shown = {r["q"][9]: hidden(r.get("labels") or ()) for r in out["rows"]}
    assert shown == {"1": False, "2": True, "3": True}
    assert out["unread"] == 1


def test_an_ask_archived_here_stays_archived_until_that_session_asks_again(
    monkeypatch, tmp_path
):
    def marks(rev):
        return {"session:t1": {"item": ITEM[1], "rev": rev, "said": ""}}

    held = {"ids": ["archive"], "rev": "r1", "at": "2026-01-01T09:00:00Z"}
    store = {ITEM[1]: {"id": ITEM[1], "updated_at": held["at"], "ext": {"labels": held}}}

    def ids(rev):
        theirs = snap(rows=[row("t1")], marks=marks(rev))
        data = drawn(monkeypatch, tmp_path, [], [theirs], store=store)
        return data["config"]["labels"]["asks"]["session:t1"]["ids"]

    assert ids("r1") == ["archive"] and ids("r2") == []


def test_a_question_in_a_synced_copy_is_counted_once(monkeypatch, tmp_path):
    cfg = f"[[homes]]\nname = 'laptop'\npath = '{tmp_path / 'c'}'\nremote = true\n"
    asked = [question(i, AS_OF) for i in range(1, 80)]
    mine = [*[{**q, "home": "laptop"} for q in asked], question(90, AS_OF)]
    data = drawn(
        monkeypatch, tmp_path, [], [snap(questions=asked)], questions=mine, cfg=cfg
    )
    assert data["config"]["answers"]["unread"] == 80
    # one that sent no answers speaks for none: what is read of its copy stays
    data = drawn(monkeypatch, tmp_path, [], [snap()], questions=mine, cfg=cfg)
    assert data["config"]["answers"]["unread"] == 80


def test_two_copies_of_one_answer_are_listed_and_counted_once():
    asked = [question(1, AS_OF), question(2, AS_OF)]
    out = inboxes.merged_answers(
        inbox_answers(asked[:1]),
        [snap(questions=asked), snap("tower", questions=asked)],
        me="s",
        store={},
    )
    assert sorted((r["id"], r["machine"]) for r in out["rows"]) == [
        (ITEM[1], "s"),
        (ITEM[2], "laptop"),
    ]
    assert out["unread"] == 2


# ---------------------------------------------------------------------------------------
# the settings and the schedule


def test_publish_sends_this_machines_inbox_and_reads_the_others(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    shared, out = tmp_path / "shared", tmp_path / "out"
    shared.mkdir()
    (shared / "laptop.json").write_text(
        json.dumps(
            inboxes.snapshot([row("t1", "Ship it?")], machine="laptop", made_at=AS_OF)
        )
    )
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f"[publish]\nto = '{out / 'index.html'}'\nquestions = true\n"
        f"[relations]\nto = '{out / 'relations.html'}'\nshare = '{shared}'\n"
        f"inboxes = '{shared}'\nmachine = 'server'\n"
    )
    result = tools.publish(
        config=cfg, home=demo_home(tmp_path), page_path=tmp_path / "k.html", tz="UTC"
    )
    assert "error" not in result["inbox"], result["inbox"]
    sent = json.loads((shared / "server.json").read_text())
    assert (sent["v"], sent["machine"]) == (1, "server") and sent["answers"] is not None
    # it speaks for itself, and never passes on what another machine said
    assert "Ship it?" not in json.dumps(sent)
    data = page_data((out / "relations.html").read_text())
    assert [m["name"] for m in data["config"]["machines"]] == ["laptop"]
    asked = {n["id"]: n["data"].get("ask") for n in data["data"]["nodes"]}
    assert asked["session:t1"] == "Ship it?"


def test_an_inbox_that_cannot_be_sent_costs_the_page_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    (tmp_path / "file").write_text("in the way")
    cfg = tmp_path / "config.toml"
    page = tmp_path / "out.html"
    cfg.write_text(
        f"[publish]\nto = '{page}'\n[relations]\nshare = '{tmp_path / 'file' / 'x'}'\n"
    )
    result = tools.publish(
        config=cfg, home=demo_home(tmp_path), page_path=tmp_path / "k.html", tz="UTC"
    )
    assert result["inbox"]["error"] and page.is_file()


def test_nothing_is_sent_or_read_unless_the_config_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    monkeypatch.setattr(inboxes, "read", lambda *a, **k: pytest.fail("read"))
    out = tmp_path / "out"
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f"[publish]\nto = '{out / 'i.html'}'\n[relations]\nto = '{out / 'r.html'}'\n"
    )
    result = tools.publish(
        config=cfg, home=demo_home(tmp_path), page_path=tmp_path / "k.html", tz="UTC"
    )
    assert "inbox" not in result
    assert sorted(p.name for p in out.iterdir()) == ["i.html", "r.html"]


@pytest.mark.parametrize("name", ["../up", "a b", "-x", ".hidden", "a/b"])
def test_a_machines_name_is_a_file_name(tmp_path, name):
    from crowsnest.config import relations_settings

    cfg = tmp_path / "config.toml"
    cfg.write_text(f"[relations]\nmachine = '{name}'\n")
    with pytest.raises(ValueError, match="machine must be a short name"):
        relations_settings(path=cfg)


def test_a_time_that_cannot_be_read_comes_last():
    assert moment("2026-01-01T10:00:00.1234567Z") > moment("2026-01-01T10:00:00Z")
    assert moment(None) == moment("soon") == 0.0


# ---------------------------------------------------------------------------------------
# the page, in a browser


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as play:
        try:
            found = play.chromium.launch(args=["--mute-audio"])
        except Exception as exc:  # noqa: BLE001 -- no browser on this machine
            pytest.skip(f"no Chromium for Playwright here: {exc}")
        yield found
        found.close()


def _open(browser, tmp_path, machines, *, me="server"):
    now = datetime.now(timezone.utc)
    theirs = snap(rows=[row("t1", "Ship it?")], questions=[question(2, now.isoformat())])
    doc = R.relations(
        [row("a1")],
        sources=[
            *R.dflt_sources(),
            inboxes.elements([theirs] if machines else [], me=me),
        ],
        as_of=now.isoformat(),
    )
    answers = inbox_answers([question(1, now.isoformat())])
    if machines:
        answers = inboxes.merged_answers(answers, [theirs], me=me, store={})
    target = tmp_path / "relations.html"
    target.write_text(
        render_relations_page(
            doc, entry="inbox", answers=answers, machine=me, machines=machines
        ),
        encoding="utf-8",
    )
    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.errors = []
    page.on("pageerror", lambda exc: page.errors.append(str(exc)))
    page.goto(target.as_uri())
    return page


def _machine(name, *, minutes=0, late_after=10, error=""):
    at = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return {
        "name": name,
        "as_of": "" if error else at.isoformat(),
        "late_after": late_after,
        "error": error,
    }


def test_every_row_says_its_machine_and_a_quiet_one_is_named(browser, tmp_path):
    page = _open(
        browser,
        tmp_path,
        [
            _machine("laptop", minutes=180),
            _machine("tower", minutes=20, late_after=45),
            _machine("attic", error="its file is damaged"),
        ],
    )
    asks = page.locator("#asks .row.ask .row-machine").all_inner_texts()
    answers = page.locator("#answers .ans .row-machine").all_inner_texts()
    assert sorted(asks) == sorted(answers) == ["on laptop", "on server"]
    late = page.locator("#late p").all_inner_texts()
    assert late == [
        "laptop was last heard from 3 h ago: what it shows here is from then.",
        "attic: its file is damaged, so what waits on you there is not here.",
    ]
    page.locator("#boxes [data-box=answers]").click()
    assert "2" in page.locator("#boxes [data-box=answers]").inner_text()
    assert page.locator("#late p").count() == 2  # on every list of the inbox
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
    assert not page.errors
    page.close()


def test_a_page_of_one_machine_says_nothing_of_machines(browser, tmp_path):
    page = _open(browser, tmp_path, [])
    assert page.locator(".row.ask").count() == 1
    assert page.locator(".row-machine").count() == page.locator("#late").count() == 0
    assert not page.errors
    page.close()
