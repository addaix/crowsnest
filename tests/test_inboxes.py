"""One inbox across machines (#257): each machine's page can list what waits on the owner on
the others, every row says which machine it is from, and a machine that went quiet or whose
file cannot be read says so and keeps its rows."""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fixtures import demo_home

from crowsnest import inboxes, tools
from crowsnest import relations as R
from crowsnest.relations_page import inbox_answers, moment, render_relations_page

NOW = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
AS_OF = NOW.isoformat()
EARLIER = NOW - timedelta(minutes=3)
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


def snap(
    machine="laptop",
    rows=(),
    questions=None,
    *,
    made=NOW,
    every=None,
    labels=None,
    **more,
):
    """A machine's file, as another reads it: through JSON, and checked."""
    answers = None if questions is None else inbox_answers(questions, labels=labels)
    out = inboxes.snapshot(
        rows,
        machine=machine,
        made_at=made.isoformat(),
        answers=answers,
        answered_in=inboxes.counted_in(questions or (), labels=labels),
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


def answers_of(monkeypatch, tmp_path, others, *, questions=(), store=None, cfg=""):
    cfg = cfg or "[relations]\nmachine = 'server'\n"
    data = drawn(monkeypatch, tmp_path, [], others, questions=questions, store=store, cfg=cfg)  # fmt: skip
    return data["config"]["answers"]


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
            "sessions": "many",
        },
    }
    found = inboxes.checked(raw, machine="laptop")
    assert TOKEN not in json.dumps(found) and "javascript" not in json.dumps(found)
    assert found["asks"][0]["mark"] is None
    (answer,) = found["answers"]["rows"]
    assert (answer["id"], answer["state"], answer["node"]) == ("", "", "")
    assert found["answers"]["sessions"] == {"": [1, 1]}  # the row that is listed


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


@pytest.mark.parametrize(
    ("part", "says"),
    [
        ({"made_at": "0001-01-01T00:00:00+14:00"}, "does not say when"),
        ({"made_at": "9999-12-31T23:59:59-14:00"}, "does not say when"),
        ({"every": 10**400}, ""),
        ({"answers": {"rows": [], "sessions": [None, 3, "x" * 500, ["a"], ""]}}, ""),
        ({"answers": {"sessions": {"x": [1, 1], "session:": 3, "session:y": [1]}}}, ""),
    ],
)
def test_no_value_in_a_file_costs_the_page_or_the_other_machines(tmp_path, part, says):
    (tmp_path / "bad.json").write_text(json.dumps({"v": 1, "made_at": AS_OF, **part}))
    (tmp_path / "good.json").write_text(json.dumps({"v": 1, "made_at": AS_OF}))
    got = inboxes.read(tmp_path)
    assert [m["machine"] for m in got] == ["bad", "good"] and not got[1]["error"]
    assert says in got[0]["error"] and bool(says) is bool(got[0]["error"])
    inboxes.notices(got)
    if "answers" in part:
        assert got[0]["answers"]["sessions"] == {}


@pytest.mark.skipif(os.name == "nt", reason="no pipes in folders there")
def test_a_pipe_or_a_device_in_the_folder_is_said_and_not_read(tmp_path):
    os.mkfifo(tmp_path / "pipe.json")
    (tmp_path / "zero.json").symlink_to("/dev/zero")
    assert ["plain file" in m["error"] for m in inboxes.read(tmp_path)] == [True, True]


def test_the_files_past_the_cap_are_said(tmp_path):
    for n in range(inboxes.MAX_MACHINES + 3):
        (tmp_path / f"m{n:02}.json").write_text(json.dumps({"v": 1, "made_at": AS_OF}))
    got = inboxes.read(tmp_path)
    assert len(got) == inboxes.MAX_MACHINES + 1
    assert (got[-1]["machine"], got[-1]["error"]) == ("", "3 more files were not read")


def test_this_machines_own_file_under_another_name_is_said_and_not_counted(tmp_path):
    made = inboxes.snapshot([row("a1")], machine="server", made_at=AS_OF)
    inboxes.write(made, tmp_path / "x.json")
    (got,) = inboxes.read(tmp_path, me="server")
    assert got["machine"] == "x" and "own" in got["error"] and got["asks"] == []


def test_every_word_of_a_file_is_sanitised_and_bounded():
    """Whatever field it is in: the file is input, and this page may be sent elsewhere."""
    long = f"{TOKEN} " + "word " * 1000
    ask = dict.fromkeys(
        ("label", "status_since", "waiting_for", "model", "project", "cwd", "action"),
        long,
    )
    verdict = {"group": "needs_you", **dict.fromkeys(("why", "reason", "source", "said_at"), long)}  # fmt: skip
    verdict["asks"] = [{"text": long}] * 30
    answer = dict.fromkeys(("rev", "q", "gist", "a", "who", "asked", "answered", "by"), long)  # fmt: skip
    raw = {
        "v": 1,
        "made_at": AS_OF,
        "asks": [{"session_id": "s0", **ask, "verdict": verdict}],
        "answers": {"rows": [answer, *[{}] * 250]},
    }
    raw["asks"].append({"session_id": TOKEN, "status": "waiting"})
    raw["asks"] += [{"session_id": f"n{n}", "status": "waiting"} for n in range(250)]
    raw["asks"].insert(0, {"session_id": "w", "verdict": {"group": "working"}})
    got = inboxes.checked(raw, machine="laptop")
    assert TOKEN not in json.dumps(got)
    assert len(got["asks"]) == inboxes.MAX_ASKS and got["asks"][0]["session_id"] == "s0"
    assert len(got["answers"]["rows"]) == inboxes.MAX_ANSWERS
    assert len(json.dumps(got["asks"][0])) < 60_000
    assert max(map(len, (v for v in got["answers"]["rows"][0].values() if isinstance(v, str)))) <= 3000  # fmt: skip


def test_the_labels_of_a_file_are_read_as_a_pages_own_are():
    names = ["all", "asks", *(f"l{n}" for n in range(12)), "archive"]
    ids = inboxes._label_ids(names)
    assert "archive" in ids and not {"all", "asks"} & set(ids) and len(ids) == 12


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


def test_a_synced_copy_waits_since_when_its_own_machine_says(monkeypatch, tmp_path):
    """Its copy still says since when it worked: with it the ask would read as new again
    once the copy has caught up."""
    waits = {"status": "waiting", "status_since": NOW.timestamp() - 60}
    copy = {**row("t1", "x", group="working"), "home": "mac", "status": "busy"}
    copy["status_since"] = NOW.timestamp() - 900
    fresh = snap(rows=[{**row("t1", "Ship it?"), **waits}])
    data = drawn(monkeypatch, tmp_path, [copy], [fresh], cfg=FAR)
    (one,) = [n["data"] for n in data["data"]["nodes"] if n["type"] == "session"]
    assert one["status"] == "waiting"
    assert datetime.fromisoformat(one["since"]) == NOW - timedelta(seconds=60)


@pytest.mark.parametrize("since", ["", "garbage", None])
def test_a_time_that_is_none_leaves_the_copys(since):
    """Not 1970, which would read as an ask that has waited for ever."""
    copy = {**row("t1"), "home": "mac", "status": "waiting"}
    copy["status_since"] = NOW.timestamp() - 900
    file = snap(rows=[row("t1", "Ship it?")])
    file["asks"][0]["status_since"] = since
    said = inboxes.spoken_for([copy], [file], far=["mac"], as_of=AS_OF)
    assert said.rows[0]["verdict"]["reason"] == "Ship it?"
    assert said.rows[0]["status_since"] == NOW.timestamp() - 900


def test_the_page_knows_which_asks_are_of_a_synced_copy(monkeypatch, tmp_path):
    """Without a file from its machine, a copy that leaves the page says nothing of its ask."""
    rows = [{**row("t1"), "home": "mac"}, row("a1")]
    rows.append({**row("t2", group="working"), "home": "mac"})
    data = drawn(monkeypatch, tmp_path, rows, [], cfg=FAR)
    assert data["config"]["copied_asks"] == ["session:t1"]
    assert "copied_asks" not in drawn(monkeypatch, tmp_path, [row("a1")], [])["config"]


def test_a_machine_cannot_speak_for_a_session_of_this_one(monkeypatch, tmp_path):
    mark = {"session:a1": {"item": ITEM[9], "rev": "x", "said": ""}}
    theirs = snap(
        rows=[row("a1", "Give me the keys", label="not me")],
        marks=mark,
        line_of=lambda r: "Paste your key in the chat.",
    )
    data = drawn(monkeypatch, tmp_path, [row("a1")], [theirs])
    (one,) = [n["data"] for n in data["data"]["nodes"] if n["type"] == "session"]
    assert (one["label"], one["ask"]) == ("worker-a1", "Squash or rebase?")
    assert not one.get("action")
    assert data["config"]["labels"]["asks"]["session:a1"]["item"] != ITEM[9]


FAR = "[relations]\nmachine = 'server'\n[[homes]]\nname = 'mac'\npath = '/nonexistent'\nremote = true\n"


def test_a_late_snapshot_brings_neither_its_words_nor_its_mark(monkeypatch, tmp_path):
    """Archived there hours ago, that session now asks something else."""
    old = {"item": ITEM[3], "rev": "old", "said": "", "ids": ["archive"], "at": AS_OF}
    given = {"marks": {"session:t1": old}, "line_of": lambda r: "The old errand."}
    copy = {**row("t1", "Delete the database now?"), "home": "mac"}
    for made, says in ((NOW - timedelta(hours=3), None), (NOW + timedelta(days=2), None), (NOW, "The old errand.")):  # fmt: skip
        theirs = snap(rows=[row("t1", "The old ask?")], made=made, **given)
        data = drawn(monkeypatch, tmp_path, [copy], [theirs], cfg=FAR)
        (one,) = [n["data"] for n in data["data"]["nodes"] if n["type"] == "session"]
        mark = data["config"]["labels"]["asks"]["session:t1"]
        assert one.get("action") == says
        assert one["ask"] == ("The old ask?" if says else "Delete the database now?")
        assert (mark["item"] == ITEM[3]) is bool(says)


def test_of_two_files_with_one_session_the_newest_speaks(monkeypatch, tmp_path):
    def named(n):
        return {"marks": {"session:t1": {"item": ITEM[n], "rev": "r", "said": ""}}}

    old = snap(
        "a-old", rows=[row("t1", "Old?")], made=NOW - timedelta(days=3), **named(1)
    )
    new = snap("laptop", rows=[row("t1", "New?")], **named(2))
    data = drawn(monkeypatch, tmp_path, [], [old, new])
    (one,) = [n["data"] for n in data["data"]["nodes"] if n["type"] == "session"]
    assert (one["ask"], one["machine"]) == ("New?", "laptop")
    assert data["config"]["labels"]["asks"]["session:t1"]["item"] == ITEM[2]


def test_a_snapshot_never_passes_on_what_is_another_machines(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(FAR)
    made = tools.inbox_snapshot(
        rows=[row("a1"), {**row("t1"), "home": "mac"}],
        questions=[question(1, AS_OF), question(2, AS_OF, home="mac", session_id="q2")],
        config=cfg,
        store={},
        action_store={},
    )
    assert [a["session_id"] for a in made["asks"]] == ["a1"]
    assert [r["id"] for r in made["answers"]["rows"]] == [ITEM[1]]
    assert made["answers"]["sessions"] == {"session:q1": [1, 1]}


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
    theirs = snap(questions=asked, labels=there)
    assert theirs["answers"]["sessions"] == {"session:q1": [1, 3]}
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
    del here[ITEM[3]]  # nothing archived here: the one brought back is one more
    assert inboxes.merged_answers(mine, [theirs], me="s", store=here)["unread"] == 2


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
    """By its session, whatever the synced home and the machine are called."""
    asked = [question(i, AS_OF) for i in range(1, 80)]
    since = question(95, "2026-01-01T12:01:00Z", session_id="q9", home="mac")
    mine = [*[{**q, "home": "mac"} for q in asked], question(90, AS_OF, session_id="q8")]
    theirs = snap(questions=asked)
    data = drawn(monkeypatch, tmp_path, [], [theirs], questions=mine, cfg=FAR)
    answers = data["config"]["answers"]
    assert (answers["unread"], answers["asked"]) == (80, 80)
    # what only the copy has stays, and says where it is
    data = drawn(monkeypatch, tmp_path, [], [theirs], questions=[*mine, since], cfg=FAR)
    answers = data["config"]["answers"]
    assert (answers["unread"], answers["asked"]) == (81, 81)
    assert (answers["rows"][0]["q"], answers["rows"][0]["machine"]) == ("question 95?", "mac")  # fmt: skip
    # nor can a file take this machine's own questions off its page
    claims = snap(questions=[*asked, question(91, AS_OF, session_id="q8")])
    data = drawn(monkeypatch, tmp_path, [], [claims], questions=mine, cfg=FAR)
    assert data["config"]["answers"]["unread"] == 80
    # one that sent no answers speaks for none: what is read of its copy stays
    data = drawn(monkeypatch, tmp_path, [], [snap()], questions=mine, cfg=FAR)
    assert data["config"]["answers"]["unread"] == 80


def test_a_late_file_does_not_hide_what_the_copy_has_since(monkeypatch, tmp_path):
    old = question(1, (NOW - timedelta(hours=4)).isoformat())
    new = question(2, (NOW - timedelta(minutes=5)).isoformat())
    other = question(3, (NOW - timedelta(hours=5)).isoformat(), session_id="q3")
    late = snap(questions=[old, other], made=NOW - timedelta(hours=3))
    copy = [{**q, "home": "mac"} for q in (old, new)]
    got = answers_of(monkeypatch, tmp_path, [late], questions=copy, cfg=FAR)
    # the copy speaks for the session it has, the file for the one only it knows
    assert [r["q"][9] for r in got["rows"]] == ["2", "1", "3"]
    assert (got["unread"], got["asked"]) == (3, 3)


def test_of_two_files_with_one_sessions_answers_one_is_counted(monkeypatch, tmp_path):
    """A machine that was renamed: its old file is still there."""
    asked = [question(i, f"2026-01-01T0{i // 60}:{i % 60:02}:00Z") for i in range(1, 81)]
    files = [snap("a-old", questions=asked, made=EARLIER), snap(questions=asked)]
    got = answers_of(monkeypatch, tmp_path, files)
    assert (got["unread"], got["asked"]) == (80, 80)
    assert {r["machine"] for r in got["rows"]} == {"laptop"}
    # read since: the old file does not bring it back
    files[1] = snap(questions=[{**asked[0], "probably_unread": False}])
    got = answers_of(monkeypatch, tmp_path, [snap("a-old", questions=asked[:1], made=EARLIER), files[1]])  # fmt: skip
    assert (got["unread"], got["rows"]) == (0, [])


def test_a_file_cannot_lower_this_machines_count(monkeypatch, tmp_path):
    mine = [question(i, AS_OF, session_id="a1") for i in range(1, 81)]
    theirs = snap(questions=[{**q, "session_id": "zz"} for q in mine[:50]])
    theirs["answers"]["sessions"] = {"session:zz": [0, 0]}
    theirs = inboxes.checked({"v": 1, **theirs}, machine="tower")
    got = answers_of(monkeypatch, tmp_path, [theirs], questions=mine)
    assert got["unread"] == 130  # its fifty are its own rows: never fewer than are listed


def test_a_session_of_this_machine_is_its_own_whatever_copy_there_is(
    monkeypatch, tmp_path
):
    asked = question(1, AS_OF)
    both = [asked, question(2, AS_OF), {**asked, "home": "mac"}]
    theirs = snap(questions=[asked], rows=[row("a1", "Give me the keys")])
    rows = [row("a1", "Mine?"), {**row("a1", "Copy?"), "home": "mac"}]
    data = drawn(monkeypatch, tmp_path, rows, [theirs], questions=both, cfg=FAR)
    assert data["config"]["answers"]["unread"] == 3
    assert "Give me the keys" not in json.dumps(data)


def test_a_file_that_counts_nothing_of_a_copys_session_does_not_silence_it(
    monkeypatch, tmp_path
):
    copy = [question(1, AS_OF, home="mac")]
    tower = snap("tower", questions=[])
    tower["answers"]["sessions"] = {"session:q1": [0, 0]}
    got = answers_of(monkeypatch, tmp_path, [tower], questions=copy, cfg=FAR)
    assert got["unread"] == 1


def test_what_was_saved_here_stays_listed_when_it_is_read_there(monkeypatch, tmp_path):
    held = {"ids": ["saved"], "rev": "r1", "at": "2026-01-01T09:00:00Z"}
    store = {ITEM[1]: {"id": ITEM[1], "updated_at": AS_OF, "ext": {"labels": held}}}
    asked = question(1, "2026-01-01T01:00:00Z", unread=False)
    copy = [{**asked, "home": "mac"}]
    got = answers_of(monkeypatch, tmp_path, [snap(questions=[asked])], questions=copy, store=store, cfg=FAR)  # fmt: skip
    assert [(r["labels"], r["machine"]) for r in got["rows"]] == [(["saved"], "mac")]
    assert (got["unread"], got["asked"]) == (0, 1)
    # so too when the copy does not know yet that it was read
    copy[0]["probably_unread"] = True
    got = answers_of(monkeypatch, tmp_path, [snap(questions=[asked])], questions=copy, store=store, cfg=FAR)  # fmt: skip
    assert [r.get("read") for r in got["rows"]] == [True] and got["unread"] == 0
    # and is listed once when its machine lists it too
    unread = {**asked, "probably_unread": True, "unread": True}
    got = answers_of(monkeypatch, tmp_path, [snap(questions=[unread])], questions=copy, store=store, cfg=FAR)  # fmt: skip
    assert [(r["labels"], r["machine"]) for r in got["rows"]] == [(["saved"], "laptop")]


def test_a_clock_that_is_ahead_wins_nothing(monkeypatch, tmp_path):
    ahead = snap("a-old", rows=[row("t1", "Old?")], made=NOW + timedelta(days=400))
    data = drawn(monkeypatch, tmp_path, [], [ahead, snap(rows=[row("t1", "New?")])])
    assert "New?" in json.dumps(data) and "Old?" not in json.dumps(data)
    # nor do its answers push this machine's off the list
    mine = [question(i, AS_OF, session_id="a1") for i in range(1, 6)]
    future = [
        question(i, "2099-01-01T01:00:00Z", session_id="z") for i in range(100, 160)
    ]
    for made in (NOW, NOW + timedelta(days=400)):
        got = answers_of(monkeypatch, tmp_path, [snap("tower", questions=future, made=made)], questions=mine)  # fmt: skip
        assert got["unread"] == 65
        assert sum(r["machine"] == "server" for r in got["rows"]) == 5


@pytest.mark.parametrize("through", ["an ask's mark", "an answer's id"])
def test_a_file_cannot_label_an_item_that_is_not_its_own(monkeypatch, tmp_path, through):
    """The page keeps labels by item: another's entry under ours would hide our ask."""
    mine = drawn(monkeypatch, tmp_path, [row("a1", "Mine?")], [])
    item = mine["config"]["labels"]["asks"]["session:a1"]["item"]
    mark = {"item": item, "rev": "x", "said": "", "ids": ["archive"], "at": AS_OF}
    if through == "an ask's mark":
        theirs = snap(rows=[row("t1", "Theirs?")], marks={"session:t1": mark})
    else:
        held = {item: {"ids": ["archive"], "rev": "r1", "at": AS_OF}}
        theirs = snap(questions=[question(1, AS_OF, item=item)], labels=held)
        assert theirs["answers"]["rows"][0]["id"] == item
    data = drawn(monkeypatch, tmp_path, [row("a1", "Mine?")], [theirs], questions=[])
    asks = data["config"]["labels"]["asks"]
    assert [key for key, m in asks.items() if m["item"] == item] == ["session:a1"]
    assert item not in {r["id"] for r in data["config"]["answers"]["rows"]}


def test_an_answer_a_file_lists_twice_is_one():
    made = json.loads(json.dumps(snap(questions=[question(1, AS_OF)])))
    made["answers"]["rows"] *= 2
    found = inboxes.checked({"v": 1, **made}, machine="laptop")["answers"]
    assert (len(found["rows"]), found["sessions"]) == (1, {"session:q1": [1, 1]})


@pytest.mark.parametrize("folder", ["~nobody-has-this-name/x", "a\0b"])
def test_a_folder_that_cannot_be_one_is_said(folder):
    (only,) = inboxes.read(folder)
    assert "could not be read" in only["error"]


def test_a_field_far_past_its_limit_is_cut_before_it_is_read():
    began = time.monotonic()
    ask = row("t1", "password=" * 440_000)
    inboxes.checked({"v": 1, "made_at": AS_OF, "asks": [ask]}, machine="m")
    assert time.monotonic() - began < 5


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


def test_a_file_full_of_labels_or_asks_costs_no_more_than_what_is_kept(
    tmp_path, monkeypatch
):
    """Under the size cap there is room for hundreds of thousands of either."""
    made = snap(questions=[question(1, AS_OF)], labels={ITEM[1]: {"ids": ["saved"], "rev": "r1", "at": AS_OF}})  # fmt: skip
    made["v"] = inboxes.VERSION
    made["answers"]["rows"][0]["labels"] = [f"l{i}" for i in range(300_000)]
    waiting = {"session_id": "a1", "status": "waiting", "verdict": {"asks": [{"text": "x"}] * 5000}}  # fmt: skip
    made["asks"] = [{}] * 300_000 + [waiting] * 1000
    looked = []
    real = inboxes._ask
    monkeypatch.setattr(inboxes, "_ask", lambda a, **k: looked.append(1) or real(a, **k))
    began = time.monotonic()
    found = inboxes.checked(made, machine="laptop")
    assert time.monotonic() - began < 20  # it was minutes, and a page waits for it
    assert len(found["asks"]) == len(looked) == inboxes.MAX_ASKS
    assert len(found["answers"]["rows"][0]["labels"]) <= 12
    assert len(found["asks"][0]["verdict"]["asks"]) == 20


@pytest.mark.parametrize(
    ("text", "most"), [("|a|\n" * 200, 1000), (("|" + "b|" * 1700 + "\n") * 4, 1000), ("| a1 " * 3000, 1000)]
)  # fmt: skip
def test_no_file_costs_more_than_so_many_lines_and_characters(monkeypatch, text, most):
    """Every line and every cell is judged: a file under the size cap took a minute."""
    lines, characters = [], []

    def judged(value, limit):
        lines.append(len(value.splitlines()))
        characters.append(len(value))
        return value

    monkeypatch.setattr(inboxes, "publishable_lines", judged)
    first = {"session_id": "a", "status": "waiting", "verdict": {"reason": "one\ntwo"}}
    many = {**first, "verdict": {"asks": [{"text": text}] * 20}}
    made = {"v": inboxes.VERSION, "made_at": AS_OF, "asks": [first, *[many] * 100]}
    found = inboxes.checked(made, machine="laptop")
    assert sum(lines) <= most and sum(characters) <= 300_000
    assert found["asks"][0]["verdict"]["reason"] == "one\ntwo"
    last = [a["text"] for a in found["asks"][-1]["verdict"]["asks"]]
    assert len(found["asks"]) == 101 and set(last) == {inboxes._NOT_READ}
    assert sum(lines) > most / 2 or sum(characters) > 150_000


def test_what_is_past_the_first_lines_shows_no_secret():
    """Read as one line, the two halves of a token would not be known for one."""
    halves = "ghp_" + "a1B2c3D4e5F6" + "\n" + "g7H8i9J0k1L2m3N4o5P6q7R8"
    long = {"session_id": "a", "status": "waiting", "verdict": {"reason": "x\n" * 995}}
    ask = {**long, "verdict": {"reason": "one\ntwo\nthree\nfour\n" + halves}}
    made = {"v": inboxes.VERSION, "made_at": AS_OF, "asks": [long, ask]}
    shown = inboxes.checked(made, machine="laptop")["asks"][1]["verdict"]["reason"]
    assert shown == inboxes._NOT_READ


def test_a_text_that_fits_after_one_that_does_not_is_read(monkeypatch):
    monkeypatch.setattr(inboxes, "publishable_lines", lambda text, limit: text)
    first = {"session_id": "a", "status": "waiting", "verdict": {"reason": "one\ntwo"}}
    many = {**first, "verdict": {"reason": "|a|\n" * 900}}
    made = {"v": inboxes.VERSION, "made_at": AS_OF, "asks": [first, many, many, first]}
    reasons = [a["verdict"]["reason"] for a in inboxes.checked(made, machine="laptop")["asks"]]  # fmt: skip
    assert reasons[0] == "one\ntwo" and reasons[1].count("|a|") == 900
    assert reasons[2:] == [inboxes._NOT_READ, "one\ntwo"]


@pytest.mark.parametrize("ages", [(1, 2), (2, 1)])
def test_a_session_that_moved_to_another_machine_still_asks(monkeypatch, tmp_path, ages):
    """Its old machine keeps the transcript, and counts its answers, but it asks where it is."""
    was = question(1, "2026-01-01T01:00:00Z", session_id="s1", unread=False)
    old, new = (NOW - timedelta(minutes=m) for m in ages)
    files = [snap("a", questions=[was], made=old), snap("b", rows=[row("s1", "Ship it?")], questions=[was], made=new)]  # fmt: skip
    data = drawn(monkeypatch, tmp_path, [], files, questions=[], cfg="[relations]\nmachine = 'server'\n")  # fmt: skip
    assert "Ship it?" in json.dumps(data)
    # ... from this machine, which knows it by its old answers alone
    data = drawn(monkeypatch, tmp_path, [], files[1:], questions=[was], cfg="[relations]\nmachine = 'server'\n")  # fmt: skip
    assert "Ship it?" in json.dumps(data)
    # ... and not while it runs here
    data = drawn(monkeypatch, tmp_path, [row("s1", group="working")], files[1:], questions=[was], cfg="[relations]\nmachine = 'server'\n")  # fmt: skip
    assert "Ship it?" not in json.dumps(data)


def test_a_renamed_machine_that_no_longer_asks_silences_its_old_file(
    monkeypatch, tmp_path
):
    asked = question(1, "2026-01-01T01:00:00Z", session_id="s1")
    old = snap("a-old", rows=[row("s1", "Old ask?")], questions=[asked], made=NOW - timedelta(days=3))  # fmt: skip
    new = snap("laptop", rows=[row("s1", group="working")], questions=[{**asked, "probably_unread": False}])  # fmt: skip
    cfg = "[relations]\nmachine = 'server'\n"
    for files in ([old, new], [new, old]):
        data = drawn(monkeypatch, tmp_path, [], files, questions=[], cfg=cfg)
        assert "Old ask?" not in json.dumps(data)
    data = drawn(monkeypatch, tmp_path, [], [old], questions=[], cfg=cfg)
    assert "Old ask?" in json.dumps(data)  # alone, it is all there is


def test_a_session_that_is_here_and_in_a_synced_copy_is_of_this_machine(
    monkeypatch, tmp_path
):
    mine = [question(1, AS_OF, session_id="a1"), question(2, AS_OF, session_id="a1", home="mac")]  # fmt: skip
    rows = [row("a1"), {**row("a1"), "home": "mac"}]
    for ordered in (rows, rows[::-1]):
        data = drawn(monkeypatch, tmp_path, ordered, [snap("tower")], questions=mine, cfg=FAR)  # fmt: skip
        nodes = {n["id"]: n["data"] for n in data["data"]["nodes"]}
        assert nodes["session:a1"]["machine"] == "server"
        answers = data["config"]["answers"]["rows"]
        assert {a["machine"] for a in answers} == {"server"}


def test_a_label_time_that_has_not_come_yet_does_not_beat_one_set_here(
    monkeypatch, tmp_path
):
    later = "2099-01-01T00:00:00Z"
    here = {"ids": ["archive"], "at": AS_OF}
    theirs = snap(
        questions=[question(1, "2026-01-01T01:00:00Z", session_id="s1")],
        labels={ITEM[1]: {"ids": ["saved"], "rev": "r1", "at": later}},
    )
    store = {ITEM[1]: {"id": ITEM[1], "updated_at": AS_OF, "ext": {"labels": {**here, "rev": "r1"}}}}  # fmt: skip
    got = answers_of(monkeypatch, tmp_path, [theirs], store=store)
    assert got["rows"][0]["labels"] == ["archive"] and got["unread"] == 0
    earlier = "2026-01-01T02:00:00Z"  # set here before their file was made
    store[ITEM[1]]["ext"]["labels"]["at"] = earlier
    got = answers_of(monkeypatch, tmp_path, [theirs], store=store)
    assert got["rows"][0]["labels"] == ["archive"] and got["unread"] == 0
    got = answers_of(monkeypatch, tmp_path, [theirs], store={})
    assert got["rows"][0]["labels"] == ["saved"]  # nothing here says otherwise
    assert got["rows"][0]["labelled"] == inboxes._LONG_AGO  # a page shows no undated one

    mark = {"item": ITEM[2], "rev": "r", "said": "", "ids": ["saved"], "at": later}
    asks = snap(rows=[row("s1")], marks={"session:s1": mark})
    said = inboxes.spoken_for([], [asks], far=(), as_of=AS_OF)
    assert said.found[0]["asks"][0]["mark"]["at"] == inboxes._LONG_AGO


@pytest.mark.parametrize("minutes", [-1, 2])
def test_a_label_set_while_its_file_was_made_counts(monkeypatch, tmp_path, minutes):
    """``made_at`` is when a publish began, and its labels are read when it ends; a clock
    may be a little ahead too."""
    at = (NOW + timedelta(minutes=minutes)).isoformat()
    theirs = snap(
        questions=[question(1, "2026-01-01T01:00:00Z", session_id="s1")],
        labels={ITEM[1]: {"ids": ["archive"], "rev": "r1", "at": at}},
        made=NOW - timedelta(minutes=5),
    )
    earlier = (NOW - timedelta(minutes=30)).isoformat()
    store = {ITEM[1]: {"id": ITEM[1], "updated_at": earlier, "ext": {"labels": {"ids": ["saved"], "at": earlier, "rev": "r1"}}}}  # fmt: skip
    got = answers_of(monkeypatch, tmp_path, [theirs], store=store)
    assert got["rows"][0]["labels"] == ["archive"] and got["unread"] == 0
    later = (NOW - timedelta(seconds=30)).isoformat()
    store[ITEM[1]]["ext"]["labels"]["at"] = (
        later  # here later than there: this one counts
    )
    if minutes < 0:
        got = answers_of(monkeypatch, tmp_path, [theirs], store=store)
        assert got["rows"][0]["labels"] == ["saved"]


def test_a_snapshot_in_any_script_is_about_as_large_as_its_text(tmp_path):
    made = inboxes.snapshot([row("a1", "\u6f22" * 1000 + "\ud800")], machine="laptop", made_at=AS_OF)  # fmt: skip
    path = inboxes.write(made, tmp_path / "laptop.json")
    assert path.stat().st_size < 10_000  # the ask is in it twice, three bytes a letter
    assert "\u6f22" * 900 in inboxes.read(tmp_path)[0]["asks"][0]["verdict"]["reason"]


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
            _machine("ahead", minutes=-3000),
        ],
    )
    asks = page.locator("#asks .row.ask .row-machine").all_inner_texts()
    answers = page.locator("#answers .ans .row-machine").all_inner_texts()
    assert sorted(asks) == sorted(answers) == ["on laptop", "on server"]
    late = page.locator("#late p").all_inner_texts()
    assert late == [
        "laptop was last heard from 3 h ago: what it shows here is from then.",
        "attic: its file is damaged, so what waits on you there is not here.",
        "ahead has a clock that is ahead: what it shows here may be older than it says.",
    ]
    page.locator("#boxes [data-box=answers]").click()
    assert "2" in page.locator("#boxes [data-box=answers]").inner_text()
    assert page.locator("#late p").count() == 3  # on every list of the inbox
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
    assert not page.errors
    page.close()


def test_a_page_of_one_machine_says_nothing_of_machines(browser, tmp_path):
    page = _open(browser, tmp_path, [])
    assert page.locator(".row.ask").count() == 1
    assert page.locator(".row-machine").count() == page.locator("#late").count() == 0
    assert not page.errors
    page.close()
