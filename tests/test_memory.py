"""``crowsnest memory`` (#516): RSS per session process tree, read-only, from one ps call."""

from __future__ import annotations

import sys

import pytest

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
    kw.setdefault("command", lambda pid: "node server.js")
    kw.setdefault("started", lambda pid: "")
    return _orph.orphans(**kw)


def test_an_adopted_process_whose_session_is_gone_is_listed_with_its_whole_tree():
    got = _orphans()
    assert [o["pid"] for o in got["orphans"]] == [60]
    row = got["orphans"][0]
    assert row["rss_mb"] == 3.0 and row["session"] == "cn-burn"
    assert row["session_id"].startswith("0e4a606e")
    assert (
        got["kill"] == "crowsnest memory --orphans --kill 60:0e4a606e,61:0e4a606e"
    )  # the whole tree, not only its top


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
    assert (
        lines[-1] == "  crowsnest memory --orphans --kill 60:0e4a606e,61:0e4a606e"
        and "nothing was killed" in lines[-2]
    )


def test_an_environment_without_a_session_id_still_counts_by_pid():
    got = _orphans(env=lambda pid: "CLAUDE_PID=30" if pid == 60 else "")
    assert got["orphans"][0]["session_id"] == "" and got["orphans"][0]["session"] == ""


def test_a_look_alike_variable_is_not_claude_pid():
    got = _orphans(env=lambda pid: "MY_CLAUDE_PID=30" if pid == 60 else "")
    assert got["orphans"] == []


# --- #547: the kill line can never end a live session ---------------------------------

_TMUX = """1 0 1 launchd
100 1 2048 tmux
101 100 100 -zsh
102 101 300000 /Users/u/.local/bin/claude
103 100 100 -zsh
104 103 300000 /Users/u/.local/share/claude/versions/2.1.9
110 1 512 node
111 110 64 node
112 111 300000 claude"""
_TMUX_ENVS = {100: "CLAUDE_PID=30", 110: "CLAUDE_PID=30"}


def test_a_tmux_server_holding_live_sessions_is_never_listed():
    # the reproduction from #547: a server started inside a session that has exited
    got = _orphans(ps=lambda: _TMUX, env=lambda pid: _TMUX_ENVS.get(pid, ""))
    assert got["orphans"] == [] and got["kill"] == ""


def test_a_multiplexer_is_skipped_even_with_no_session_in_it():
    listing = "1 0 1 launchd\n100 1 2048 tmux\n200 1 64 screen"
    envs = {100: "CLAUDE_PID=30", 200: "CLAUDE_PID=30"}
    got = _orphans(ps=lambda: listing, env=lambda pid: envs.get(pid, ""))
    assert got["orphans"] == []


def test_a_versioned_install_or_node_running_claude_is_a_live_session():
    listing = """1 0 1 launchd
40 1 9 /Users/u/.local/share/claude/versions/2.1.9
41 1 9 node
60 1 2048 python
70 1 2048 python"""
    envs = {60: "CLAUDE_PID=40", 70: "CLAUDE_PID=41"}
    cmds = {
        41: "node /x/@anthropic-ai/claude-code/cli.js",
        60: "python a.py",
        70: "python b.py",
    }
    got = _orphans(
        ps=lambda: listing, env=lambda pid: envs.get(pid, ""), command=cmds.get
    )
    assert got["orphans"] == []


def test_a_node_that_cannot_be_read_counts_as_claude():
    listing = "1 0 1 launchd\n41 1 9 node\n60 1 2048 python"
    got = _orphans(
        ps=lambda: listing,
        env=lambda pid: "CLAUDE_PID=41" if pid == 60 else "",
        command=lambda pid: "",
    )
    assert got["orphans"] == []  # doubt keeps a process off the kill line


def test_a_dead_sessions_dev_server_is_still_listed_with_its_children():
    listing = "1 0 1 launchd\n60 1 2048 node\n61 60 1024 node\n62 61 10 esbuild"
    got = _orphans(
        ps=lambda: listing, env=lambda pid: "CLAUDE_PID=30" if pid == 60 else ""
    )
    assert [o["pid"] for o in got["orphans"]] == [60]
    assert got["kill"].endswith("--kill 60:p30,61:p30,62:p30")


# Linux shows a versioned install as its bare version (#547 review, seen on a server).
_LINUX = """1 0 1 systemd
100 1 64 dtach
101 100 300000 2.1.331
40 1 300000 2.1.331
60 1 2048 node
50 1 300000 2.1.331"""
_LINUX_CMDS = {
    101: "/root/.local/share/claude/versions/2.1.331 --resume a",
    40: "/root/.local/share/claude/versions/2.1.331",
    50: "/root/.local/share/claude/versions/2.1.331",
    60: "node server.js",
}
_LINUX_ENVS = {100: "CLAUDE_PID=30", 60: "CLAUDE_PID=40", 50: "CLAUDE_PID=50"}


def test_linux_versioned_sessions_are_live_and_never_on_the_kill_line():
    got = _orphans(
        ps=lambda: _LINUX,
        env=lambda pid: _LINUX_ENVS.get(pid, ""),
        command=_LINUX_CMDS.get,
    )
    assert got["orphans"] == [] and got["kill"] == ""


def test_the_tree_this_command_runs_in_is_never_listed():
    listing = "1 0 1 launchd\n100 1 64 weird-host\n101 100 10 python"
    got = _orphans(
        ps=lambda: listing,
        env=lambda pid: "CLAUDE_PID=30" if pid == 100 else "",
        command=lambda pid: "weird-host",
        me=101,
    )
    assert got["orphans"] == []


def test_the_kill_line_says_it_checks_again():
    lines = _orph.orphan_lines(_orphans())
    assert "lists them again first" in lines[-2]


def test_node_with_flags_or_a_spaced_path_running_claude_is_a_live_session():
    listing = "1 0 1 launchd\n100 1 64 bash\n101 100 300000 node\n102 100 9 node"
    cmds = {
        100: "bash",
        101: "node --no-warnings /x/@anthropic-ai/claude-code/cli.js",
        102: "/Users/u/Application Support/X/node /x/claude-code/cli.js",
    }
    got = _orphans(
        ps=lambda: listing,
        env=lambda pid: "CLAUDE_PID=30" if pid == 100 else "",
        command=cmds.get,
    )
    assert got["orphans"] == []


# --- #547 item 4: --kill lists again before it signals ---------------------------------


def _kill(targets, **kw):
    kw.setdefault("ps", lambda: _LISTING)
    kw.setdefault("env", lambda pid: _ENVS.get(pid, ""))
    kw.setdefault("names", lambda sid: "")
    kw.setdefault("command", lambda pid: "node server.js")
    kw.setdefault("me", 999)
    kw.setdefault("started", lambda pid: "")
    return _orph.kill_orphans(targets, **kw)


def test_kill_signals_only_what_is_still_the_listed_orphan():
    sent = []
    got = _kill(
        [(60, "0e4a606e"), (61, "0e4a606e"), (40, "p30"), (95, "p30")],
        signal_with=lambda pid, sig: sent.append(pid),
    )
    assert sent == [60, 61]  # 40 is a live session, 95 is Claude Code
    assert set(got["kept"]) == {40, 95}


def test_kill_keeps_a_pid_reused_by_another_sessions_leftover():
    # the line said 60 was session 0e4a606e's; now 60 is another gone session's server
    sent = []
    got = _kill(
        [(60, "deadbeef"), (61, "")],
        signal_with=lambda pid, sig: sent.append(pid),
    )
    assert sent == []
    assert "now a different process" in got["kept"][60]
    assert "no token" in got["kept"][61]


def test_a_token_from_an_older_crowsnest_is_named_as_such():
    got = _kill(
        [(60, "0e4a606e")], signal_with=lambda pid, sig: None, started={60: "aa1"}.get
    )
    assert "older crowsnest" in got["kept"][60]


def test_kill_reports_a_pid_already_gone():
    def gone(pid, sig):
        raise ProcessLookupError

    got = _kill([(60, "0e4a606e")], signal_with=gone)
    assert got == {"killed": [], "kept": {60: "already gone"}}


def test_the_cli_kill_needs_orphans_and_goes_through_the_recheck(monkeypatch, capsys):
    from crowsnest import tools
    from crowsnest.__main__ import main

    asked = []
    monkeypatch.setattr(
        tools,
        "memory_kill_orphans",
        lambda pids: asked.append(pids) or {"killed": [p for p, _ in pids], "kept": {}},
    )
    main(["memory", "--orphans", "--kill", "60:0e4a606e,61:p30"])
    assert asked == [[(60, "0e4a606e"), (61, "p30")]]
    assert "sent SIGTERM to 60 61" in capsys.readouterr().out
    with pytest.raises((ValueError, SystemExit)):
        main(["memory", "--kill", "60"])


# --- #552: the token names the process, not only its session -------------------------


def test_the_kill_line_carries_each_processs_start():
    stamps = {60: "aa1", 61: "bb2"}
    got = _orphans(started=stamps.get)
    assert got["kill"].endswith("--kill 60:0e4a606e.aa1,61:0e4a606e.bb2")


def test_kill_keeps_a_pid_reused_by_the_same_session():
    # 61 was listed as started at bb2; it is now another process of the same session
    sent = []
    got = _kill(
        [(60, "0e4a606e.aa1"), (61, "0e4a606e.bb2")],
        signal_with=lambda pid, sig: sent.append(pid),
        started={60: "aa1", 61: "cc3"}.get,
    )
    assert sent == [60]
    assert "now a different process" in got["kept"][61]


def test_kill_rereads_the_start_just_before_the_signal():
    reads = {60: iter(["aa1", "zz9"])}  # listed as aa1, replaced before the signal

    def started(pid):
        return next(reads[pid], "zz9") if pid in reads else ""

    sent = []
    got = _kill(
        [(60, "0e4a606e.aa1")],
        signal_with=lambda pid, sig: sent.append(pid),
        started=started,
    )
    assert sent == [] and "changed while this ran" in got["kept"][60]


def test_a_start_that_cannot_be_read_falls_back_to_the_session_token():
    sent = []
    _kill(
        [(60, "0e4a606e")],
        signal_with=lambda pid, sig: sent.append(pid),
        started=lambda pid: "",
    )
    assert sent == [60]


@pytest.mark.skipif(sys.platform == "win32", reason="no ps start time on Windows")
def test_the_start_reader_names_this_process_and_nothing_for_a_missing_pid():
    import os

    mine = _orph.dflt_started(os.getpid())
    assert mine and mine == _orph.dflt_started(os.getpid())
    assert _orph.dflt_started(2**22 + 12345) == ""
