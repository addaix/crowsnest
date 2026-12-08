"""``crowsnest memory`` (#516): RSS per session process tree, read-only, from one ps call."""

from __future__ import annotations

from crowsnest import memory, tools
from crowsnest.registry import LiveSession

PS = """\
1 0 100 launchd
10 1 2048 claude
11 10 1024 /usr/bin/node
12 10 512 node
13 12 256 python
20 1 4096 claude
30 1 999 node
garbage"""
# session a is pid 10 (2 MB, three descendants), session b is pid 20 (4 MB, none), and
# pid 30 is an orphan nobody owns


def session(pid, name):
    return LiveSession(
        pid, f"id-{name}", name, "/w", "interactive", "idle", "", 0, 0, False, "", ""
    )


def ps():
    return PS


def listed(**over):
    return memory.measure(
        ps=ps,
        sessions=lambda: [session(10, "a"), session(20, "b"), session(99, "gone")],
        machine=lambda: {"available_percent": 40.0},
        **over,
    )


def test_a_tree_sums_the_process_and_every_descendant():
    procs = memory.parse_ps(PS)
    got = memory.tree_of(10, procs)
    assert got["rss_kb"] == 2048 + 1024 + 512 + 256 and got["self_kb"] == 2048
    assert [c["name"] for c in got["children"]] == ["node", "python"]
    assert got["children"][0] == {"name": "node", "count": 2, "rss_kb": 1536}


def test_the_orphan_is_nobodys_and_a_cycle_is_walked_once():
    procs = memory.parse_ps(PS)
    assert memory.tree_of(20, procs)["rss_kb"] == 4096
    loop = {
        1: {"ppid": 2, "rss_kb": 5, "name": "a"},
        2: {"ppid": 1, "rss_kb": 7, "name": "b"},
    }
    assert memory.tree_of(1, loop)["rss_kb"] == 12


def test_the_report_is_largest_first_with_total_machine_and_a_gone_session():
    got = listed()
    assert [r["label"] for r in got["sessions"]] == ["b", "a", "gone"]
    assert got["total_mb"] == round((4096 + 3840) / 1024, 1)
    gone = got["sessions"][-1]
    assert gone["rss_mb"] == 0 and gone["gone"] is True
    assert got["machine"]["available_percent"] == 40.0 and "error" not in got


def test_a_listing_that_cannot_be_read_says_so_and_lists_no_sizes():
    got = memory.measure(ps=lambda: "", sessions=lambda: [session(10, "a")], machine=dict)
    assert got["error"] and got["sessions"][0]["rss_mb"] == 0


def test_a_ps_that_fails_is_an_empty_listing_never_a_raise(monkeypatch):
    def boom(*a, **k):
        raise OSError("no ps")

    monkeypatch.setattr(memory.subprocess, "run", boom)
    assert memory.dflt_ps() == ""


def test_the_roster_has_rss_mb_only_when_asked_for(monkeypatch):
    monkeypatch.setattr(
        tools, "sessions", lambda **kw: [session(10, "a"), session(20, "b")]
    )
    monkeypatch.setattr(memory, "dflt_ps", ps)
    plain = tools.roster(activity=False)
    assert all("rss_mb" not in r for r in plain["sessions"])
    with_mem = tools.roster(activity=False, memory=True)
    by = {r["label"]: r["rss_mb"] for r in with_mem["sessions"]}
    assert by == {"a": 3.8, "b": 4.0}


def test_the_text_lines_end_with_the_total():
    out = memory.lines(listed(), limit=1)
    assert out[0].startswith("b  4 MB") and out[-2].startswith("total 8 MB over 3")


def test_the_roster_measures_no_session_of_another_machine(monkeypatch):
    """A remote home's pid is another machine's: this process table says nothing of it
    (review of #521)."""
    from dataclasses import replace

    far = replace(session(10, "far"), pid_domain="linux:boot0:pid:[1]")
    monkeypatch.setattr(tools, "sessions", lambda **kw: [far, session(20, "b")])
    monkeypatch.setattr(memory, "dflt_ps", ps)
    by = {
        r["label"]: r.get("rss_mb")
        for r in tools.roster(activity=False, memory=True)["sessions"]
    }
    assert by == {"far": None, "b": 4.0}


# --------------------------------------------------------------------------------------
# Orphans (#518)

from crowsnest import memory as _orph

# pid ppid rss command:
#   40 a live session; 60 left by session 30 (gone), 61 its child (counted in its size);
#   70 its session (40) still runs; 80 never started by a session; 90 still has its
#   parent; 95 a claude process is never an orphan.
_LISTING = """1 0 1 launchd
40 1 9 claude
60 1 2048 node
61 60 1024 node
70 1 512 python
80 1 256 postgres
90 5 128 node
95 1 64 claude"""
_ENVS = {
    60: "PATH=/x CLAUDE_PID=30 CLAUDE_CODE_SESSION_ID=0e4a606e-4440-4408-9f34-571f1f59ef46",
    70: "CLAUDE_PID=40",
    90: "CLAUDE_PID=30",
    95: "CLAUDE_PID=30",
}


def _orphans(**kw):
    kw.setdefault("ps", lambda: _LISTING)
    kw.setdefault("env", lambda pid: _ENVS.get(pid, ""))
    kw.setdefault("names", lambda sid: "cn-burn")
    kw.setdefault("me", 999)
    return _orph.orphans(**kw)


def test_an_adopted_process_whose_session_is_gone_is_listed_with_its_whole_tree():
    got = _orphans()
    assert [o["pid"] for o in got["orphans"]] == [60]
    row = got["orphans"][0]
    assert row["rss_mb"] == 3.0 and row["session"] == "cn-burn"
    assert row["session_id"].startswith("0e4a606e")
    assert got["kill"] == "kill 60"


def test_nothing_left_behind_gives_no_kill_line():
    got = _orphans(env=lambda pid: "")
    assert got["orphans"] == [] and got["kill"] == ""
    assert _orph.orphan_lines(got) == ["no process left behind by an exited session"]


def test_the_caller_itself_is_never_listed():
    assert _orphans(me=60)["orphans"] == []


def test_a_session_with_no_record_is_said_so():
    got = _orphans(names=lambda sid: "")
    lines = _orph.orphan_lines(got)
    assert "from a session no record names (0e4a606e)" in lines[0]
    assert lines[-1] == "  kill 60" and "nothing was killed" in lines[-2]


def test_an_environment_without_a_session_id_still_counts_by_pid():
    got = _orphans(env=lambda pid: "CLAUDE_PID=30" if pid == 60 else "")
    assert got["orphans"][0]["session_id"] == "" and got["orphans"][0]["session"] == ""


def test_a_look_alike_variable_is_not_claude_pid():
    got = _orphans(env=lambda pid: "MY_CLAUDE_PID=30" if pid == 60 else "")
    assert got["orphans"] == []
