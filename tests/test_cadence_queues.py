"""Queue status files (#201) and the coalescing cadence behind batched deploys (#304)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from crowsnest import cadence
from crowsnest.config import CadenceSettings
from crowsnest.queues import line, read_all, write_status

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)


def test_a_status_written_is_read_back_and_goes_stale_after_three_intervals(tmp_path):
    write_status(
        "lander-o-app",
        {"running": True, "interval_s": 600, "state": "idle"},
        queues_dir=tmp_path,
        now=T0,
    )
    (doc,) = read_all(queues_dir=tmp_path, now=T0 + timedelta(minutes=29))
    assert doc["name"] == "lander-o-app" and not doc["stopped"]
    (doc,) = read_all("lander-o-app", queues_dir=tmp_path, now=T0 + timedelta(minutes=31))
    assert doc["stopped"] and line(doc).startswith("lander-o-app: STOPPED")
    (tmp_path / "broken.json").write_text("[not an object")
    assert [d["name"] for d in read_all(queues_dir=tmp_path, now=T0)] == ["lander-o-app"]
    assert read_all("other", queues_dir=tmp_path) == []


S = CadenceSettings(
    command="deploy --app {item}", command_all="deploy", window_minutes=30.0
)


class Runner:
    def __init__(self, codes=()):
        self.ran: list[str] = []
        self.codes = list(codes)

    def __call__(self, command, *, env, timeout, log):
        self.ran.append(command)
        return self.codes.pop(0) if self.codes else 0


def tick(tmp_path, runner, now, **kw):
    return cadence.tick(
        "deploy",
        settings=S,
        runner=runner,
        now=now,
        state_dir=tmp_path / "c",
        queues_dir=tmp_path / "q",
        **kw,
    )


def req(tmp_path, items, now):
    return cadence.request(
        "deploy", items, by="lane", settings=S, now=now, state_dir=tmp_path / "c"
    )


def test_off_refuses_requests_so_the_requester_runs_its_own_command(tmp_path):
    out = req(tmp_path, ["app"], T0)
    assert not out["accepted"] and "off" in out["why"]
    assert tick(tmp_path, Runner(), T0)["state"] == "off"


def test_requests_in_one_window_run_one_command_for_all_of_them(tmp_path):
    cadence.switch("deploy", True, state_dir=tmp_path / "c")
    assert req(tmp_path, ["a"], T0)["accepted"]
    run = Runner()
    assert tick(tmp_path, run, T0)["state"] == "ran" and run.ran == ["deploy --app a"]
    # three more within the window: they wait, then go as one full run
    for minute, app in ((2, "b"), (5, "c"), (9, "b")):
        out = req(tmp_path, [app], T0 + timedelta(minutes=minute))
        assert out["accepted"] and out["due"] == (T0 + timedelta(minutes=30)).isoformat()
    assert tick(tmp_path, run, T0 + timedelta(minutes=10))["state"] == "waiting"
    out = tick(tmp_path, run, T0 + timedelta(minutes=31))
    assert out["state"] == "ran" and out["requests"] == 3 and run.ran[-1] == "deploy"
    assert tick(tmp_path, run, T0 + timedelta(minutes=70))["state"] == "idle"
    (doc,) = read_all(
        "cadence-deploy", queues_dir=tmp_path / "q", now=T0 + timedelta(minutes=70)
    )
    assert doc["counts"] == {"pending": 0, "runs_today": 2}


def test_a_failed_run_is_retried_a_few_windows_then_held_with_one_notice(tmp_path):
    cadence.switch("deploy", True, state_dir=tmp_path / "c")
    req(tmp_path, ["a"], T0)
    run = Runner(codes=[1] * (cadence.RETRIES + 1))
    notices = []

    def notify(title, body):
        notices.append(title)
        return True

    for k in range(cadence.RETRIES + 1):
        out = tick(tmp_path, run, T0 + timedelta(minutes=31 * k), notify=notify)
        assert out["state"] == "failed"
    assert len(run.ran) == cadence.RETRIES + 1 and len(notices) == 1
    held = tick(tmp_path, run, T0 + timedelta(hours=5), notify=notify)
    assert held["state"] == "failed" and len(run.ran) == cadence.RETRIES + 1
    req(tmp_path, ["a"], T0 + timedelta(hours=6))
    out = tick(tmp_path, run, T0 + timedelta(hours=6), notify=notify)
    assert out["state"] == "ran" and len(notices) == 1
    assert cadence.pending("deploy", state_dir=tmp_path / "c") == []


def test_everything_is_refused_without_a_command_all_and_never_blocks_the_rest(tmp_path):
    only = CadenceSettings(command="deploy --app {item}")
    cadence.switch("deploy", True, state_dir=tmp_path / "c")
    out = cadence.request(
        "deploy", ["*"], by="x", settings=only, now=T0, state_dir=tmp_path / "c"
    )
    assert not out["accepted"] and "command_all" in out["why"]
    # one accepted before the table lost its command_all
    req(tmp_path, ["*"], T0)
    req(tmp_path, ["b"], T0)
    run = Runner()
    out = cadence.tick(
        "deploy",
        settings=only,
        runner=run,
        now=T0,
        state_dir=tmp_path / "c",
        queues_dir=tmp_path / "q",
    )
    assert out["state"] == "ran" and run.ran == ["deploy --app b"] and out["dropped"]
    assert cadence.pending("deploy", state_dir=tmp_path / "c") == []


def test_a_timed_out_run_ends_its_whole_process_group(tmp_path):
    import os
    import time

    import pytest

    if not hasattr(os, "killpg"):
        pytest.skip("process groups are POSIX")

    marker = tmp_path / "child.pid"
    log = tmp_path / "run.log"
    code = cadence._shell(
        f"sh -c 'echo $$ > {marker}; sleep 60' & wait",
        env={},
        timeout=1,
        log=log,
    )
    assert code == 124
    pid = int(marker.read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        raise AssertionError("the child outlived its timed-out run")


def test_now_runs_whatever_the_window_and_off_reports_what_was_pending(tmp_path):
    cadence.switch("deploy", True, state_dir=tmp_path / "c")
    req(tmp_path, ["a"], T0)
    run = Runner()
    tick(tmp_path, run, T0)
    req(tmp_path, ["*"], T0 + timedelta(minutes=1))
    assert cadence.switch("deploy", False, state_dir=tmp_path / "c")["pending"] == 1
    cadence.switch("deploy", True, state_dir=tmp_path / "c")
    out = tick(tmp_path, run, T0 + timedelta(minutes=2), now_please=True)
    assert out["state"] == "ran" and run.ran[-1] == "deploy"


class _Vars:
    """A forge that holds only repository variables."""

    def __init__(self, **values):
        self.values = values

    def variable(self, name):
        return self.values.get(name, "")


def test_located_reads_where_a_lander_runs_off_the_repository():
    """#654: the repository's variables, not this box's status file, say where it runs."""
    from crowsnest import lander

    now = T0 + timedelta(minutes=5)
    on = {lander.SWITCH_VARIABLE: "on", lander.HEARTBEAT_VARIABLE: T0.isoformat()}
    twb = {**on, lander.HOST_VARIABLE: f"twb {T0.isoformat()}"}

    def where(**values):
        return lander.located("o/app", forge=_Vars(**values), host="iqb", now=now)

    assert where(**twb) == {
        "on": True,
        "host": "twb",
        "last_tick": T0.isoformat(),
        "where": "elsewhere",
    }
    assert where(**{**twb, lander.HOST_VARIABLE: "iqb"})["where"] == "here"
    assert where(**on)["where"] == "elsewhere"  # a crowsnest older than #635 ticks it
    assert where(**{**twb, lander.SWITCH_VARIABLE: ""})["where"] == "off"
    stale = (T0 - timedelta(hours=lander.STALE_AFTER_HOURS + 1)).isoformat()
    assert where(**{**twb, lander.HEARTBEAT_VARIABLE: stale})["where"] == "absent"
    assert where(**{lander.SWITCH_VARIABLE: "on"})["where"] == "absent"
    # Moved from this box to a crowsnest older than #635: it beats, but names no box.
    older = {**on, lander.HOST_VARIABLE: f"iqb {(T0 - timedelta(hours=1)).isoformat()}"}
    assert where(**older)["where"] == "elsewhere"
    assert where(**older)["host"] == ""
    # A repository never switched to a lander has none of the three.
    assert where()["where"] == "unknown"
    # A box name is printed on a line: anything else is dropped.
    odd = {**twb, lander.HOST_VARIABLE: f"x\nINJECT {T0.isoformat()}"}
    assert where(**odd)["host"] == ""


class _AllVars(_Vars):
    """A forge that reads every variable in one call, as GhForge does."""

    def variable(self, name):
        raise AssertionError("one call, not one per variable")

    def variables(self):
        return self.values


def test_located_reads_every_variable_in_one_call_when_the_forge_can():
    from crowsnest import lander

    found = lander.located(
        "o/app",
        forge=_AllVars(**{lander.SWITCH_VARIABLE: "off"}),
        host="iqb",
        now=T0,
    )
    assert found["where"] == "off"


def test_queue_asks_the_repository_only_about_a_lander_that_is_not_this_boxs(tmp_path):
    """#654, #655: a moved lander's old status says where it runs now; this box's
    current lander costs no forge call; a failed read keeps the rest."""
    from crowsnest import tools

    old = datetime.now(timezone.utc) - timedelta(days=3)
    for repo in ("o/moved", "o/mine", "o/killed", "o/broken"):
        write_status(
            "lander-" + repo.replace("/", "-"),
            {
                "kind": "lander",
                "repo": repo,
                "running": True,
                "interval_s": 900,
                "state": "validating",
                "counts": {"ready": 3},
            },
            now=old if repo != "o/mine" else None,
        )
    write_status("cadence-deploy", {"kind": "cadence", "interval_s": 60}, now=old)
    asked = []

    def locate(repo):
        asked.append(repo)
        if repo == "o/broken":
            raise RuntimeError("gh: HTTP 502")
        if repo == "o/moved":
            return {"where": "elsewhere", "host": "twb", "last_tick": "T1"}
        return {"where": "here", "host": "iqb", "last_tick": old.isoformat()}

    docs = {
        d["name"]: d
        for d in tools.queue(locate=locate, local_repos=lambda: ["o/mine", "o/killed"])
    }
    assert sorted(asked) == ["o/broken", "o/killed", "o/moved"]
    moved = line(docs["lander-o-moved"])
    assert moved.startswith("lander-o-moved: runs on twb; last tick T1 (the status here")
    assert "ready" not in moved and "STOPPED" not in moved
    assert line(docs["lander-o-killed"]).startswith("lander-o-killed: STOPPED")
    assert "where it runs is unknown (gh: HTTP 502)" in line(docs["lander-o-broken"])
    assert "located" not in docs["lander-o-mine"]
    assert "located" not in docs["cadence-deploy"]


def test_a_lander_switched_off_that_never_wrote_a_status_is_not_stopped(tmp_path):
    from crowsnest import tools

    (doc,) = tools.queue(
        locate=lambda repo: {"where": "off"}, local_repos=lambda: ["o/quiet"]
    )
    assert doc["state"] == "no status" and not doc["stopped"]


@pytest.mark.parametrize(
    "where, stopped",
    [("off", False), ("elsewhere", False), ("absent", True), ("unknown", True)],
)
@pytest.mark.parametrize("wrote", [True, False])
def test_a_queue_is_stopped_by_what_its_repository_says(tmp_path, where, stopped, wrote):
    """One rule, whether a status file was left here (long stale) or never written."""
    from crowsnest import tools

    if wrote:
        doc = {
            "kind": "lander",
            "repo": "o/quiet",
            "last_tick": "2020-01-01T00:00:00+00:00",
        }
        write_status("lander-o-quiet", {**doc, "interval_s": 60, "running": False})
    (doc,) = tools.queue(
        locate=lambda repo: {"where": where}, local_repos=lambda: ["o/quiet"]
    )
    assert doc["stopped"] is stopped and doc["located"] == {"where": where}


@pytest.mark.parametrize(
    "where, told",
    [
        ("absent", True),
        ("here", False),  # its heartbeat is fresh, whatever this box's file says
        ("elsewhere", False),
        ("off", False),
        ("unknown", False),
    ],
)
def test_triage_tells_a_lander_that_no_box_ticks(tmp_path, monkeypatch, where, told):
    """#655: on, and nothing ticks it: the changes handed to it wait on a person."""
    from crowsnest import __main__ as cli
    from crowsnest import lander

    monkeypatch.setattr("crowsnest.config.lander_repos", lambda **_: ["o/quiet"])
    monkeypatch.setattr(lander, "located", lambda repo, **_: {"where": where})
    shown = cli.triage(home=str(tmp_path / "none"))
    assert ("LANDERS THAT STOPPED (1)" in shown) is told
    assert ("lander-o-quiet: STOPPED" in shown) is told
    found = json.loads(cli.triage(home=str(tmp_path / "none"), json=True))
    assert [d["repo"] for d in found["landers"]["stopped"]] == ["o/quiet"] * told
    assert found["landers"]["unread"] == []


def test_triage_does_not_say_stopped_of_a_lander_it_could_not_ask_about(
    tmp_path, monkeypatch
):
    """It may have moved, or be off on purpose: only its repository knows."""
    from crowsnest import __main__ as cli
    from crowsnest import lander

    def located(repo, **_):
        if repo == "o/broken":
            raise RuntimeError("gh: HTTP 502")
        return {"where": "here"}

    repos = ["o/broken", "o/fine"]
    monkeypatch.setattr("crowsnest.config.lander_repos", lambda **_: repos)
    monkeypatch.setattr(lander, "located", located)
    shown = cli.triage(home=str(tmp_path / "none"))
    assert "STOPPED" not in shown and "LANDERS NOT CHECKED (1)" in shown
    assert "lander-o-broken: " in shown and "HTTP 502" in shown
    found = json.loads(cli.triage(home=str(tmp_path / "none"), json=True))["landers"]
    assert found["stopped"] == []
    assert [d["repo"] for d in found["unread"]] == ["o/broken"]


def test_what_goes_wrong_with_the_landers_costs_nothing_else_of_triage(
    tmp_path, monkeypatch
):
    from crowsnest import __main__ as cli
    from crowsnest import tools

    def queue(**_):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(tools, "queue", queue)
    shown = cli.triage(home=str(tmp_path / "none"))
    assert "safe to close" in shown
    assert "LANDERS NOT CHECKED: can't start new thread" in shown


def test_a_triage_not_asked_about_landers_asks_no_repository(tmp_path, monkeypatch):
    from crowsnest import tools

    monkeypatch.setattr(tools, "queue", lambda **_: pytest.fail("asked"))
    assert "landers" not in tools.triage(home=tmp_path / "none")


def test_queue_lists_a_lander_of_this_box_that_never_wrote_a_status(tmp_path):
    """#655: a [lander] table here and a paused job: queue lists it, and where it runs."""
    from crowsnest import tools

    def locate(repo):
        return {"where": "here", "host": "iqb", "last_tick": "T9"}

    (doc,) = tools.queue(locate=locate, local_repos=lambda: ["o/quiet"])
    assert doc["name"] == "lander-o-quiet" and doc["stopped"]
    assert line(doc) == (
        "lander-o-quiet: STOPPED (no status written here yet); its heartbeat says T9"
    )
    (offline,) = tools.queue(locate=False, local_repos=lambda: ["o/quiet"])
    assert offline["state"] == "no status" and "located" not in offline
    named = tools.queue(
        "lander-o-quiet", locate=False, local_repos=lambda: ["o/quiet", "o/b"]
    )
    assert [d["repo"] for d in named] == ["o/quiet"]


def test_queue_matches_a_config_key_to_its_status_whatever_the_case(tmp_path):
    """A [lander] key is looked up case-blind, so a status file in lower case is its own."""
    from crowsnest import tools

    write_status("lander-me-app", {"kind": "lander", "repo": "me/app", "interval_s": 900})
    asked = []
    docs = tools.queue(locate=asked.append, local_repos=lambda: ["Me/App"])
    assert [d["name"] for d in docs] == ["lander-me-app"] and asked == []


def test_a_late_read_never_holds_the_process_at_exit(tmp_path):
    """A hung gh call outlives the deadline in a daemon thread, not in the exit."""
    import os
    import subprocess
    import sys
    import time

    script = tmp_path / "late.py"
    script.write_text(
        "import time\n"
        "from crowsnest import tools\n"
        "from crowsnest.queues import write_status\n"
        "write_status('lander-o-x', {'kind': 'lander', 'repo': 'o/x', 'running': False})\n"
        "out = tools.queue(locate=lambda r: time.sleep(30), local_repos=lambda: [],\n"
        "                  deadline_s=0.2)\n"
        "print(out[0]['located_error'])\n",
        encoding="utf-8",
    )
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        timeout=25,
        env={**os.environ, "CROWSNEST_DATA_DIR": str(tmp_path / "data")},
        check=True,
    )
    assert done.stdout.strip() == "not read within 0.2 s"
    assert time.monotonic() - started < 15


def test_ghforge_reads_every_variable_in_one_call():
    from crowsnest import lander

    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return '[{"name": "CROWSNEST_LANDER", "value": "on"}, {"name": "X"}]'

    found = lander.GhForge("o/app", run=run).variables()
    assert found == {"CROWSNEST_LANDER": "on", "X": ""}
    assert calls == [["gh", "variable", "list", "-R", "o/app", "--json", "name,value"]]


def test_queue_gives_the_repositories_a_deadline_in_all(tmp_path):
    import threading

    from crowsnest import tools

    write_status("lander-o-slow", {"kind": "lander", "repo": "o/slow", "running": False})
    release = threading.Event()

    def slow(repo):
        release.wait(5)
        return {"where": "here"}

    try:
        (doc,) = tools.queue(locate=slow, local_repos=list, deadline_s=0.1)
    finally:
        release.set()
    assert doc["located_error"] == "not read within 0.1 s"
    assert "located" not in doc


@pytest.mark.skipif(os.name == "nt", reason="a POSIX shell script stands in for gh")
def test_no_gh_call_outlives_crowsnest_queue(tmp_path):
    """#664: a gh call still running at the deadline, and anything it started, is ended
    before ``queue`` returns, so none outlives the process (whose daemon threads are
    frozen at exit before their own timeouts could end them)."""
    import subprocess
    import sys
    import time

    data = tmp_path / "data"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    pids = tmp_path / "pids"
    gh = bin_dir / "gh"
    # gh and a helper it starts, both recorded, both hanging
    gh.write_text(f"#!/bin/sh\nsleep 30 &\necho $! >> {pids}\necho $$ >> {pids}\nwait\n")
    gh.chmod(0o755)
    script = (
        "from crowsnest import tools\n"
        "from crowsnest.queues import write_status\n"
        "for r in ('o/a', 'o/b', 'o/c'):\n"
        "    write_status('lander-' + r.replace('/', '-'),"
        " {'kind': 'lander', 'repo': r, 'running': False})\n"
        "docs = tools.queue(local_repos=lambda: [], deadline_s=3)\n"
        "assert all(d.get('located_error') for d in docs), docs\n"
    )
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "CROWSNEST_DATA_DIR": str(data),
        "PYTHONPATH": os.pathsep.join(sys.path),
    }
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    took = time.monotonic() - started
    found = [int(p) for p in pids.read_text().split()] if pids.exists() else []

    def running(pid: int) -> bool:
        # a killed helper is a zombie until whoever adopted it reaps it: not running
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
        except OSError:
            return True
        return stat.rsplit(")", 1)[-1].split()[0] != "Z"

    alive = [pid for pid in found if running(pid)]
    for _ in range(30):  # a moment for the signals to land
        if not alive:
            break
        time.sleep(0.1)
        alive = [pid for pid in alive if running(pid)]
    for pid in alive:  # never leave one behind, whatever the asserts say
        os.kill(pid, 9)
    assert done.returncode == 0, done.stderr
    assert found and len(found) % 2 == 0  # each gh call recorded with its helper
    assert alive == []
    assert took < 3 + 1 + 6  # the deadline, the grace, and a margin for a busy box


def test_a_call_after_the_close_is_never_started():
    from crowsnest.lander import Groups, LanderError

    groups = Groups()
    assert groups.close() == []
    started = []
    with pytest.raises(LanderError, match="not started"):
        groups.start(lambda: started.append(1))
    assert started == []


def test_the_deadline_is_shared_and_an_error_stays_on_one_line(tmp_path):
    import threading
    import time

    from crowsnest import tools

    for repo in ("o/a", "o/b", "o/c"):
        write_status(
            "lander-" + repo.replace("/", "-"),
            {"kind": "lander", "repo": repo, "running": False},
        )
    release = threading.Event()

    def locate(repo):
        if repo == "o/c":
            raise RuntimeError("gh: not logged in\n  run gh auth login")
        release.wait(5)
        return {"where": "here"}

    started = time.monotonic()
    try:
        docs = tools.queue(locate=locate, local_repos=list, deadline_s=0.3)
    finally:
        release.set()
    assert time.monotonic() - started < 1.5  # one deadline for all, not one each
    assert [d.get("located_error") for d in docs] == [
        "not read within 0.3 s",
        "not read within 0.3 s",
        "gh: not logged in run gh auth login",
    ]
    assert all("\n" not in line(d) for d in docs)


def test_a_status_file_without_its_repo_is_not_listed_twice(tmp_path):
    from crowsnest import tools

    write_status("lander-o-a", {"kind": "lander", "interval_s": 900})
    docs = tools.queue(locate=False, local_repos=lambda: ["o/a"])
    assert [d["name"] for d in docs] == ["lander-o-a"]


def test_queue_with_a_broken_config_asks_about_every_lander(tmp_path):
    from crowsnest import tools

    write_status("lander-o-a", {"kind": "lander", "repo": "o/a", "interval_s": 900})

    def broken():
        raise ValueError("[lander] must be a table")

    (doc,) = tools.queue(locate=lambda repo: {"where": "off"}, local_repos=broken)
    assert line(doc) == "lander-o-a: off (switched off on the repository)"


def test_queue_lists_a_lander_this_box_handed_off_to_though_it_never_ran_here(tmp_path):
    """#674: `land` accepted the hand-off, so `queue` must not say the lander is gone."""
    from crowsnest import tools
    from crowsnest.queues import line

    asked = []

    def locate(repo):
        asked.append(repo)
        return {"where": "elsewhere", "host": "twb", "last_tick": "2026-12-21T02:00:00Z"}

    (doc,) = tools.queue(locate=locate, local_repos=list, known_repos=lambda: ["Me/App"])
    assert asked == ["Me/App"] and doc["state"] == "not here"
    assert line(doc) == "lander-me-app: runs on twb; last tick 2026-12-21T02:00:00Z"
    (offline,) = tools.queue(
        locate=False, local_repos=list, known_repos=lambda: ["me/app"]
    )
    assert line(offline) == "lander-me-app: never ran on this box"
    assert tools.queue(
        "lander-me-app",
        locate=False,
        local_repos=list,
        known_repos=lambda: ["me/app"],
    )
    assert not tools.queue(
        "lander-me-other",
        locate=False,
        local_repos=list,
        known_repos=lambda: ["me/app"],
    )


def test_a_known_lander_with_a_status_here_or_a_table_is_listed_once(tmp_path):
    from crowsnest import tools

    write_status("lander-o-a", {"kind": "lander", "repo": "o/a", "running": False})
    docs = tools.queue(
        locate=False,
        local_repos=lambda: ["o/b"],
        known_repos=lambda: ["O/A", "o/b", "o/c"],
    )
    assert [(d["name"], d.get("state")) for d in docs] == [
        ("lander-o-a", None),  # its status file, as written
        ("lander-o-b", "no status"),
        ("lander-o-c", "not here"),
    ]


def test_an_unreadable_known_list_hides_nothing_else(tmp_path):
    from crowsnest import tools

    def broken():
        raise ValueError("bad [queue]")

    (doc,) = tools.queue(locate=False, local_repos=lambda: ["o/b"], known_repos=broken)
    assert doc["name"] == "lander-o-b"


def test_a_hand_off_is_remembered_for_a_while_and_by_repository(tmp_path):
    from datetime import datetime, timedelta, timezone

    from crowsnest import lander

    path = tmp_path / "handed"
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    lander.remember_hand_off("me/app", path=path, now=t0)
    lander.remember_hand_off("Me/App", path=path, now=t0 + timedelta(days=1))
    lander.remember_hand_off("not a repo", path=path, now=t0)
    assert lander.handed_repos(path=path, now=t0 + timedelta(days=2)) == ["Me/App"]
    late = t0 + timedelta(days=lander.HANDED_KEEP_DAYS + 2)
    assert lander.handed_repos(path=path, now=late) == []
    (path / "me--junk").write_text("not a repo")
    assert lander.handed_repos(path=path, now=t0) == ["Me/App"]  # not the junk
    assert lander.handed_repos(path=tmp_path / "none") == []


def test_land_remembers_only_a_hand_off_that_was_queued(tmp_path, monkeypatch):
    from crowsnest import lander, tools

    said = {"queued": False, "why": "no lander"}
    monkeypatch.setattr(lander, "hand_off", lambda number, repo: dict(said))
    tools.land(5, repo="me/app")
    assert lander.handed_repos() == []
    said["queued"] = True
    tools.land(5, repo="me/app")
    assert lander.handed_repos() == ["me/app"]


@pytest.mark.parametrize(
    ("toml", "expected"),
    [
        ("", []),
        ('[queue]\nlanders = ["me/b", "me/a"]\n', ["me/a", "me/b"]),
        ('[queue]\nlanders = "me/a"\n', ValueError),
        ('[queue]\nlanders = ["not a repo"]\n', ValueError),
        ("queue = 3\n", ValueError),
    ],
)
def test_the_queue_landers_config(tmp_path, toml, expected):
    from crowsnest.config import queue_landers

    path = tmp_path / "config.toml"
    path.write_text(toml)
    if expected is ValueError:
        with pytest.raises(ValueError):
            queue_landers(path=path)
    else:
        assert queue_landers(path=path) == expected


def test_hand_offs_at_once_are_all_remembered(tmp_path):
    """#674's review: 40 writers at once kept 1 record with one shared file."""
    import threading

    from crowsnest import lander

    path = tmp_path / "handed"
    threads = [
        threading.Thread(
            target=lander.remember_hand_off, args=(f"me/app{i}",), kwargs={"path": path}
        )
        for i in range(40)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(lander.handed_repos(path=path)) == 40


@pytest.mark.parametrize(
    ("located", "said"),
    [
        (
            {"where": "here", "last_tick": "T"},
            (
                "lander-me-app: runs on this box by its repository, but no status "
                "file is here (another data folder or config?); its heartbeat says T"
            ),
        ),
        (
            {"where": "absent", "last_tick": "T"},
            "lander-me-app: never ran on this box; no tick on any box since T",
        ),
        (
            {"where": "unknown"},
            "lander-me-app: never ran on this box; its repository was never switched to a lander",
        ),
        ({"where": "off"}, "lander-me-app: off (switched off on the repository)"),
    ],
)
def test_the_line_of_a_lander_that_never_ran_here(located, said):
    from crowsnest.queues import line

    doc = {
        "name": "lander-me-app",
        "kind": "lander",
        "repo": "me/app",
        "state": "not here",
        "stopped": False,
    }
    assert line({**doc, "located": located}) == said


def test_a_stray_file_hides_no_other_record(tmp_path):
    from crowsnest import lander

    path = tmp_path / "handed"
    lander.remember_hand_off("me/app", path=path)
    (path / "junk").write_bytes(b"\xff\xfe not text")
    assert lander.handed_repos(path=path) == ["me/app"]


@pytest.mark.parametrize(
    ("where", "stopped"),
    [
        ("elsewhere", False),
        ("here", False),
        ("absent", True),
        ("off", False),  # switched off is not stalled (#683)
        ("unknown", False),  # never switched to a lander
    ],
)
def test_a_known_lander_is_stopped_when_its_repository_says_nothing_ticks_it(
    tmp_path, where, stopped
):
    from crowsnest import tools

    (doc,) = tools.queue(
        locate=lambda repo: {"where": where},
        local_repos=list,
        known_repos=lambda: ["me/app"],
    )
    assert doc["stopped"] is stopped
