"""A push names no session by a title made from the conversation (#768)."""

import dataclasses
import importlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from crowsnest import guard, keep, pressure, resources, vanished
from crowsnest.config import GuardSettings
from crowsnest.registry import LiveSession

spawn_module = importlib.import_module(
    "crowsnest.spawn"
)  # the package exports the function

TITLE = "Rotate the bank key"
SID = "0a1b2c3d-1111-4222-8333-444455556666"
PUBLIC = "demo 0a1b2c3d"


def _s(i=0, *, name=TITLE, source="auto", **kw) -> LiveSession:
    sid = SID[:-1] + str(i)
    return LiveSession(
        pid=100 + i,
        session_id=sid,
        name=name,
        cwd="/w/demo",
        kind="interactive",
        status="idle",
        waiting_for="",
        status_since=0.0,
        started_at=0.0,
        remote_control=False,
        version="2",
        transcript=f"/h/.claude/projects/p/{sid}.jsonl",
        name_source=source,
        **kw,
    )


@pytest.mark.parametrize("source", ["user", "derived", "auto", ""])
def test_a_pushed_resume_line_gives_no_name_rather_than_another(source):
    """``-n`` renames a session for good, and its ledger is found by its name."""
    s = _s(source=source)
    line = guard.resume_line(s)
    said = guard.public_line(s, line)
    if source in ("user", "derived"):
        assert said == line and f"-n '{TITLE}'" in said
    else:
        assert said == line.replace(f" -n '{TITLE}'", "") and " -n " not in said
        assert said.endswith(f" --resume {s.session_id}")
    folder = dataclasses.replace(s, name="sonnet", cwd="/w/a -n sonnet")
    if s.name != s.public_label:
        line = guard.public_line(folder, guard.resume_line(folder))
        assert f"cd '{folder.cwd}'" in line and line.count(" -n ") == 1
    nameless = dataclasses.replace(s, name="")
    assert guard.public_line(nameless, "claude -n x") == "claude -n x"


@pytest.fixture
def pushes(monkeypatch):
    sent = []

    def notify(url, title, body, **kw):
        sent.append(f"{title}\n{body}")
        return True

    monkeypatch.setattr(guard, "notify", notify)
    return sent


@pytest.mark.parametrize("source", ["auto", "user"])
def test_a_close_pushes_the_public_label_and_logs_the_name(tmp_path, pushes, source):
    mine, stays, named = _s(0, source=source), _s(1), _s(2, name="w2", source="user")
    log = tmp_path / "reaped.jsonl"
    closed = guard._close_each(
        [mine, stays, named],
        settings=GuardSettings(),
        closer=lambda s: "not closed: busy" if s is stays else "closed",
        log_path=log,
        by="close",
    )
    (said,) = pushes
    assert "closed 2 session(s)" in said and stays.session_id not in said
    lines = said.splitlines()[1:]
    assert len(lines) == 2 and lines[1].startswith("w2: ") and "-n w2 " in lines[1]
    assert mine.session_id in lines[0]
    if source == "auto":
        assert TITLE not in said and lines[0].startswith(f"{PUBLIC}: ")
        assert " -n " not in lines[0]
    else:
        assert lines[0].startswith(f"{TITLE}: ") and f"-n '{TITLE}' " in lines[0]
    # the log and the answer stay on this machine: whole
    assert closed[0]["name"] == TITLE and TITLE in closed[0]["resume"]
    assert TITLE in json.loads(log.read_text().splitlines()[0])["resume"]


def test_a_collapse_push_leaves_a_title_out_and_the_tick_keeps_it(tmp_path):
    sent = []

    def tick(sessions, now):
        return vanished.check(
            sessions,
            state_path=tmp_path / "seen.json",
            left=lambda row: True,
            closed=lambda since: (),
            killed=lambda since: {},
            booted=lambda: 0.0,
            notify=lambda title, body: sent.append(f"{title}\n{body}") or True,
            now=now,
        )

    named = _s(5, name="w5", source="user")
    tick([*(_s(i) for i in range(5)), named], 1000.0)
    got = tick([], 1300.0)
    assert [r["name"] for r in got["lost"]] == [TITLE] * 5 + ["w5"]
    (said,) = sent
    assert TITLE not in said and said.count(f"{PUBLIC}: ") == 5
    assert said.count(" -n ") == 1 and "w5: " in said and " -n w5 " in said
    assert SID[:-1] + "3" in said


def test_a_pressure_push_leaves_a_title_out(tmp_path):
    sent = []
    s, named = _s(0), _s(1, name="w1", source="user")
    ctx = guard.ReapContext(settings=GuardSettings())
    plan = guard.plan(sessions=[s, named], ctx=ctx, checks=())
    assert [r["session"]["name"] for r in plan] == [TITLE, "w1"]
    got = pressure.check(
        below_percent=50,
        every_hours=1,
        read=lambda: {"available_percent": 1.0},
        finished=lambda: guard.from_reap({"plan": plan, "closed": []}),
        notify=lambda title, body: sent.append(f"{title}\n{body}") or True,
        state_path=tmp_path / "pressure.json",
    )
    assert got["notified"]
    assert TITLE not in sent[0] and f"{PUBLIC}, w1" in sent[0]


def test_a_resource_push_leaves_a_title_out():
    procs = [
        resources.Proc(
            pid=100 + i, ppid=1, rss_kb=2048, cpu=0.0, age_s=1.0, command="claude"
        )
        for i in range(2)
    ]
    usage = resources.claude_usage(procs, [_s(0), _s(1, name="w1", source="user")])
    assert {r["name"] for r in usage["by_memory"]} == {TITLE, "w1"}
    said = resources._push_body(
        {"claude": usage}, {"memory": "memory is short"}, {}, fresh=["memory"]
    )
    assert TITLE not in said and f"{PUBLIC} 2 MB" in said and "w1 2 MB" in said


def test_a_damaged_row_costs_its_name_and_not_the_alarm(tmp_path):
    row = {"session_id": SID, "name": TITLE, "name_source": "auto", "kind": "x"}
    lost = {"name": TITLE, "session_id": SID, "resume": f"claude -n '{TITLE}'"}
    got = vanished._for_push(lost, row)
    assert got == {"name": "", "session_id": SID, "resume": f"claude --resume {SID}"}
    said = vanished.push_body([got], gone=6, seen=6, since=0)
    assert f"0a1b2c3d: claude --resume {SID}" in said


def test_a_push_that_finds_no_public_name_says_the_id():
    heavy = {"by_memory": [{"name": TITLE, "session_id": SID, "rss_mb": 2}]}
    said = resources._push_body({"claude": heavy}, {"memory": "m"}, {}, fresh=["memory"])
    assert TITLE not in said and "0a1b2c3d 2 MB" in said


def test_a_keepers_push_quotes_no_terminal(tmp_path):
    sent = []
    pane = f"> {TITLE}\nReading the vault export"
    how = f"it did not register; {spawn_module.pane_state(pane)}"
    assert TITLE in how

    def restart(*args, **kwargs):
        return {"result": "failed", "how": how}

    store = {}
    for i in range(12):
        keep.tick(
            "lookout",
            live=lambda name: None,
            restart=restart,
            notify=lambda title, body, **k: sent.append(f"{title}\n{body}") or True,
            store=store,
            now=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(hours=i),
        )
    assert len(sent) == 2 and "stopped trying" in sent[1]
    assert all("did not register" in s and TITLE not in s for s in sent)
    assert TITLE in json.dumps(store["lookout"])  # the document stays here, whole
