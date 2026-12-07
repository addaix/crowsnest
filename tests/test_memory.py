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
