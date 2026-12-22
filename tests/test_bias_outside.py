"""An outside memory hog moved ahead of the sessions in the OOM order (#646, point 2)."""

from __future__ import annotations

import json

import pytest

from crowsnest import guard, resources

# The bias is Linux's (/proc, flock); the fake /proc runs anywhere flock does.
pytestmark = pytest.mark.skipif(
    __import__("importlib").util.find_spec("fcntl") is None, reason="no fcntl here"
)
from crowsnest.config import DFLT_OOM_TIERS, GuardSettings, guard_settings

GB_KB = 1024 * 1024
ME = 1000
LOGIN = "0::/user.slice/user-1000.slice/session-12.scope\n"
SYSTEM = "0::/system.slice/postgresql.service\n"
USER_SERVICE = (
    "0::/user.slice/user-1000.slice/user@1000.service/app.slice/ollama.service\n"
)


class Proc:
    """A fake ``/proc``."""

    def __init__(self, tmp_path):
        self.root = tmp_path / "proc"
        self.root.mkdir()
        self.journal = tmp_path / "biased"

    def add(
        self,
        pid,
        *,
        ppid=1,
        gb=9.0,
        uid=ME,
        cgroup=LOGIN,
        adj=0,
        argv=("python",),
        start=None,
        sid=7,
    ):
        d = self.root / str(pid)
        d.mkdir()
        self.stat(pid, ppid=ppid, start=1000 + pid if start is None else start, sid=sid)
        (d / "status").write_text(
            f"Name:\tx\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\nVmRSS:\t{int(gb * GB_KB)} kB\n"
        )
        (d / "cgroup").write_text(cgroup)
        (d / "oom_score_adj").write_text(f"{adj}\n")
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")

    def stat(self, pid, *, ppid=1, start, sid=7):
        rest = ["S", str(ppid), "0", str(sid)] + ["0"] * 15 + [str(start), "0"]
        (self.root / str(pid) / "stat").write_text(
            f"{pid} (py) thon) " + " ".join(rest) + "\n"
        )

    def entries(self):
        return sorted(p.name for p in self.journal.glob("[0-9]*"))

    def adj(self, pid):
        return int((self.root / str(pid) / "oom_score_adj").read_text())

    def bias(self, pids, *, short=True, gb=8, value=900):
        rows = [{"pid": p} for p in pids]
        return guard.bias_outside(
            rows,
            gb=gb,
            value=value,
            short=short,
            journal=self.journal,
            proc=self.root,
            uid=ME,
        )


@pytest.fixture
def proc(tmp_path):
    return Proc(tmp_path)


def test_a_logins_hog_is_moved_ahead_and_put_back_after(proc):
    proc.add(20, adj=100)
    proc.add(21, gb=3)
    got = proc.bias([20, 21])
    assert got["set"] == {20: 900} and got["skipped"] == {}
    assert (proc.adj(20), proc.adj(21)) == (900, 0)
    again = proc.bias([20, 21])  # a second tick: the journal keeps the first old value
    assert again["skipped"] == {20: "already 900"}
    back = proc.bias([20], short=False)
    assert back["restored"] == {20: 100} and proc.adj(20) == 100
    assert proc.entries() == []


def test_a_child_that_inherited_the_bias_gets_the_old_value_too(proc):
    proc.add(20)
    proc.bias([20])
    proc.add(22, ppid=20, gb=1, adj=900)  # forked after the write
    proc.add(23, ppid=20, gb=1, adj=300)  # someone set its own
    back = proc.bias([], short=False)
    assert back["restored"] == {20: 0, 22: 0}
    assert proc.adj(23) == 300


@pytest.mark.parametrize(
    ("kw", "why"),
    [
        ({"cgroup": SYSTEM}, "not a login's process"),
        ({"cgroup": USER_SERVICE}, "not a login's process"),
        ({"cgroup": ""}, "not a login's process"),
        ({"uid": 1001}, "another user's process"),
        ({"adj": -500}, "protected (-500)"),
        ({"adj": 950}, "already 950"),
    ],
)
def test_what_is_never_touched(proc, kw, why):
    proc.add(30, **kw)
    before = proc.adj(30)
    got = proc.bias([30])
    assert got["set"] == {} and got["skipped"] == {30: why}
    assert proc.adj(30) == before
    assert proc.entries() == []


@pytest.mark.parametrize("argv", [("claude",), ("node", "/x/claude-code/cli.js")])
def test_a_process_hosting_a_claude_session_is_never_touched(proc, argv):
    proc.add(40, argv=("code-server",))
    proc.add(41, ppid=40, gb=0.1, argv=("bash",))
    proc.add(42, ppid=41, gb=0.2, argv=argv)
    got = proc.bias([40])
    assert got["skipped"] == {40: "hosts a Claude session"} and proc.adj(40) == 0


def test_the_reading_is_only_a_candidate_list(proc):
    proc.add(20, gb=2)  # shrank since the reading said 9 GB
    assert proc.bias([20]) == {"set": {}, "restored": {}, "skipped": {}, "errors": []}
    assert proc.adj(20) == 0


@pytest.mark.parametrize("pid", [0, 1, True, "20", None, -3])
def test_init_and_malformed_rows_are_skipped(proc, pid):
    proc.add(1)
    got = proc.bias([pid])
    assert got == {"set": {}, "restored": {}, "skipped": {}, "errors": []}
    assert proc.adj(1) == 0


def test_a_process_gone_since_the_reading_is_skipped(proc):
    assert proc.bias([50]) == {"set": {}, "restored": {}, "skipped": {}, "errors": []}


def test_a_reused_pid_or_a_changed_bias_is_never_put_back(proc):
    proc.add(20)
    proc.add(21)
    proc.bias([20, 21])
    proc.stat(20, start=5555, sid=99)  # a new process of another session took pid 20
    (proc.root / "21" / "oom_score_adj").write_text("950")  # someone else changed 21
    back = proc.bias([], short=False)
    assert back["restored"] == {}
    assert (proc.adj(20), proc.adj(21)) == (900, 950)
    assert proc.entries() == []


def test_a_restore_that_fails_stays_journalled(proc):
    proc.add(20)
    proc.bias([20])
    (proc.root / "20" / "oom_score_adj").unlink()
    (proc.root / "20" / "oom_score_adj").mkdir()  # reads and writes now fail
    back = proc.bias([], short=False)
    assert back["errors"] and proc.entries() == ["20-1020"]


def test_with_the_size_set_to_zero_it_only_puts_back(proc):
    proc.add(20)
    proc.bias([20])
    back = proc.bias([20], gb=0)  # short, but the setting was turned off
    assert back["restored"] == {20: 0} and back["set"] == {}


def test_no_proc_biases_nothing(tmp_path):
    got = guard.bias_outside([{"pid": 20}], gb=8, value=900, proc=tmp_path / "none")
    assert got == {"set": {}, "restored": {}, "skipped": {}, "errors": []}


def test_the_cgroup_path_reads_the_unified_line_first(proc):
    proc.add(7, cgroup="12:pids:/system.slice/a.service\n0::/user.slice/u\n")
    assert resources.cgroup_path(7, proc=proc.root) == "/user.slice/u"
    assert resources.cgroup_path(8, proc=proc.root) == ""


# the tick's seam


CALM = {
    "load": {"1m": 1.0, "5m": 1.0, "15m": 1.0, "cores": 8, "per_core": 0.1},
    "memory": {"available_percent": 70.0, "pressure": 1},
    "outside": [{"pid": 20, "rss_mb": 9 * 1024}],
}
SHORT = {**CALM, "memory": {"available_percent": 4.0, "pressure": 1}}


def _check(tmp_path, got, bias):
    return resources.check(
        GuardSettings(resources=True, propose_every_hours=0, pressure_below_percent=10),
        read=lambda **_: json.loads(json.dumps(got)),
        bias=bias,
        state_path=tmp_path / "state.json",
        now=1_000_000.0,
    )


def test_the_tick_says_short_only_while_memory_or_swap_is_crossed(tmp_path):
    calls = []

    def bias(reading, *, short):
        calls.append(short)
        return {"set": {20: 900}} if short else {"restored": {}}

    calm = _check(tmp_path, CALM, bias)
    assert calls == [False] and "biased" not in calm  # nothing done, nothing said
    out = _check(tmp_path, SHORT, bias)
    assert calls == [False, True] and out["biased"] == {"set": {20: 900}}


def test_a_failing_bias_is_the_results_never_the_ticks(tmp_path):
    def bias(reading, *, short):
        raise OSError("nope")

    out = _check(tmp_path, SHORT, bias)
    assert out["biased"] == {"error": "OSError: nope"}
    assert out["crossed"]["memory"]


ON = GuardSettings(resources=True, pressure_below_percent=10, bias_outside_gb=8)
ON_TOML = "[guard]\nbias_outside_gb = 8\nresources = true\npressure_below_percent = 10\n"


def test_the_guards_bias_is_off_unless_set_or_something_is_journalled(tmp_path):
    journal = tmp_path / "biased"
    assert guard._bias(GuardSettings(), journal=journal) is None
    assert callable(guard._bias(ON, journal=journal))
    journal.mkdir()
    (journal / "20-1020").write_text('{"was": 0, "value": 900}')
    assert callable(guard._bias(GuardSettings(), journal=journal))


# config


def test_the_outside_tier_defaults_above_every_session():
    tiers = GuardSettings().oom
    assert (
        tiers["outside"]
        == DFLT_OOM_TIERS["outside"]
        > max(v for k, v in tiers.items() if k != "outside")
    )


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (
            "[guard]\nbias_outside_gb = 8\n[guard.oom]\noutside = 800\n",
            "oom outside must be above",
        ),
        (
            "[guard]\nbias_outside_gb = 8\n[guard.oom]\nidle = 950\n",
            "oom outside must be above",
        ),
        ("[guard]\nbias_outside_gb = -1\n", "bias_outside_gb"),
        ("[guard.oom]\noutside = 700\n", "may not be 700"),
    ],
)
def test_a_bad_outside_setting_is_refused(tmp_path, text, error):
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(ValueError, match=error):
        guard_settings(path=path)


def test_a_high_idle_tier_still_reads_while_the_bias_is_off(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[guard.oom]\nidle = 950\n")
    assert guard_settings(path=path).oom["idle"] == 950


def test_the_setting_is_read(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(f"{ON_TOML}[guard.oom]\noutside = 950\n")
    s = guard_settings(path=path)
    assert (s.bias_outside_gb, s.oom["outside"]) == (8, 950)


# the second reading


def test_a_journalled_process_that_now_hosts_a_session_is_put_back_at_once(proc):
    proc.add(40, argv=("code",))
    proc.bias([40])
    assert proc.adj(40) == 900
    proc.add(41, ppid=40, gb=0.2, argv=("claude",))
    got = proc.bias([40])  # still short
    assert got["restored"] == {40: 0} and got["skipped"] == {40: "hosts a Claude session"}
    assert proc.adj(40) == 0


def test_the_restore_matches_the_value_journalled_not_todays(proc):
    proc.add(20)
    proc.bias([20], value=900)
    back = proc.bias([], short=False, value=950)
    assert back["restored"] == {20: 0}


def test_children_that_inherited_the_bias_are_put_back_after_the_hog_is_killed(proc):
    import shutil

    proc.add(20)
    proc.bias([20])
    proc.add(22, ppid=20, gb=1, adj=900)
    proc.bias([20])  # a short tick journals the child
    shutil.rmtree(proc.root / "20")  # the kernel took the hog
    proc.stat(22, ppid=1, start=1022)
    back = proc.bias([], short=False)
    assert back["restored"] == {22: 0} and proc.adj(22) == 0


def test_an_unreadable_entry_puts_the_process_back_to_zero(proc):
    proc.add(20, adj=100)
    proc.bias([20])
    next(p for p in proc.journal.iterdir() if p.name[0].isdigit()).write_text("")
    back = proc.bias([], short=False)
    assert back["restored"] == {20: 0}


def test_a_stray_file_in_the_journal_is_ignored(proc):
    proc.journal.mkdir()
    (proc.journal / "20-notes").write_text("{}")
    assert proc.bias([], short=False) == {
        "set": {},
        "restored": {},
        "skipped": {},
        "errors": [],
    }
    assert guard._bias(GuardSettings(), journal=proc.journal) is None


def test_an_oom_table_without_outside_is_a_clear_error():
    with pytest.raises(ValueError, match="oom needs busy, outside"):
        GuardSettings(
            resources=True,
            pressure_below_percent=10,
            bias_outside_gb=8,
            oom={"idle": 800},
        )


# the third reading


def test_a_child_forked_after_the_last_tick_is_put_back_after_the_hog_dies(proc):
    import shutil

    proc.add(20, sid=20)
    proc.bias([20])
    proc.add(22, ppid=20, gb=1, adj=900, sid=20)  # forked after the last short tick
    proc.add(23, gb=1, adj=900, sid=99)  # someone else's 900, another session
    shutil.rmtree(proc.root / "20")  # the kernel took the hog before the next tick
    proc.stat(22, ppid=1, start=1022, sid=20)
    back = proc.bias([], short=False)
    assert back["restored"] == {22: 0}
    assert (proc.adj(22), proc.adj(23)) == (0, 900)


def test_a_tier_raised_since_the_bias_is_still_put_back(proc):
    proc.add(20, adj=100)
    proc.bias([20], value=900)
    proc.bias([20], value=950)  # the owner raised [guard.oom] outside
    assert proc.adj(20) == 950
    back = proc.bias([], short=False, value=950)
    assert back["restored"] == {20: 100}


def test_an_unreadable_hog_entry_still_journals_its_inherited_children(proc):
    proc.add(20)
    proc.bias([20])
    next(proc.journal.glob("20-*")).write_text("")
    proc.add(22, ppid=20, gb=1, adj=900)
    proc.add(24, ppid=20, gb=1, adj=0)  # never biased
    proc.bias([])
    assert "22-1022" in proc.entries() and not any(
        e.startswith("24-") for e in proc.entries()
    )


def test_a_hog_in_a_tmux_pane_is_a_logins(proc):
    proc.add(
        20, cgroup="0::/user.slice/user-1000.slice/user@1000.service/tmux-spawn-1.scope\n"
    )
    assert proc.bias([20])["set"] == {20: 900}


def test_a_held_journal_skips_the_tick_instead_of_waiting(proc):
    import fcntl

    proc.add(20)
    proc.journal.mkdir()
    with open(proc.journal / ".lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        got = proc.bias([20])
    assert got["errors"] == ["journal: another tick holds it"] and proc.adj(20) == 0


# the fourth reading


def test_nested_hogs_keep_the_session_so_a_late_childs_leftovers_are_found(proc):
    import shutil

    proc.add(20, sid=20)
    proc.add(21, ppid=20, sid=20)
    proc.bias([20, 21])
    proc.bias([20, 21])  # a second short tick rewrites the child's entry
    entry = json.loads(next(proc.journal.glob("21-*")).read_text())
    assert (entry["sid"], entry["uid"]) == (20, ME)
    proc.add(40, ppid=21, gb=1, adj=900, sid=20)  # forked after the last tick
    shutil.rmtree(proc.root / "21")
    proc.stat(40, ppid=1, start=1040, sid=20)
    back = proc.bias([], short=False)
    assert back["restored"].get(40) == 0 and proc.adj(40) == 0


def test_a_raised_tier_that_fails_to_write_keeps_the_entry_at_the_old_value(
    proc, monkeypatch
):
    from pathlib import Path

    proc.add(20)
    proc.bias([20], value=900)
    real = Path.write_text

    def refuse(self, text, *a, **kw):
        if self.name == "oom_score_adj":
            raise PermissionError("refused")
        return real(self, text, *a, **kw)

    monkeypatch.setattr(Path, "write_text", refuse)
    got = proc.bias([20], value=950)
    monkeypatch.undo()
    assert got["errors"]
    entry = json.loads(next(proc.journal.glob("20-*")).read_text())
    assert entry["value"] == 900
    back = proc.bias([], short=False, value=950)
    assert back["restored"] == {20: 0}


def test_a_gone_hogs_leftovers_never_take_another_hogs_value(proc):
    import shutil

    proc.add(20, sid=7)
    proc.add(30, adj=500, sid=7)
    proc.bias([20, 30])
    shutil.rmtree(proc.root / "20")
    back = proc.bias([], short=False)
    assert back["restored"] == {30: 500} and proc.adj(30) == 500


def test_the_user_managers_own_scope_is_not_a_login(proc):
    proc.add(20, cgroup="0::/user.slice/user-1000.slice/user@1000.service/init.scope\n")
    assert proc.bias([20])["skipped"] == {20: "not a login's process"}


# the fifth reading


def test_a_childs_own_entry_keeps_its_own_session(proc):
    proc.add(20, sid=20)
    proc.add(21, ppid=20, sid=21)  # a big child that started its own session
    proc.bias([20, 21])
    proc.bias([20, 21])  # the hog's inherited pass must not take the child's entry over
    entry = json.loads(next(proc.journal.glob("21-*")).read_text())
    assert entry["sid"] == 21


def test_a_raised_tier_not_journalled_is_undone(proc, monkeypatch):
    proc.add(20)
    proc.bias([20], value=900)
    real = guard._keep

    def full(journal, name, entry):
        if entry.get("value") == 950:
            raise OSError("disk full")
        return real(journal, name, entry)

    monkeypatch.setattr(guard, "_keep", full)
    got = proc.bias([20], value=950)
    assert got["errors"] and proc.adj(20) == 900


# ---------------------------------------------------------- rare leftovers (#691)


def _boot(proc, value):
    folder = proc.root / "sys/kernel/random"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "boot_id").write_text(value + "\n")


def test_a_child_s_unreadable_entry_is_written_again(tmp_path):
    """Its hog killed after the tier changed, the child is still put back."""
    proc = Proc(tmp_path)
    proc.add(50, adj=100)
    proc.bias([50])
    proc.add(51, ppid=50, gb=0.1, adj=900)
    proc.bias([50])
    [entry] = proc.journal.glob("51-*")
    entry.write_text("{damaged")
    proc.bias([50])
    assert json.loads(entry.read_text())["was"] == 100
    import shutil

    shutil.rmtree(proc.root / "50")
    proc.stat(51, ppid=1, start=1051)
    proc.bias([], short=False, value=950)  # the tier was changed since
    assert proc.adj(51) == 100


def test_a_journal_that_is_gone_is_an_error_not_an_exit(tmp_path, monkeypatch):
    proc = Proc(tmp_path)
    proc.add(50)

    def gone(*a, **k):
        raise FileNotFoundError(2, "No such file", "biased/50-1050")

    monkeypatch.setattr(guard, "_keep_entry", gone)
    out = proc.bias([50])
    assert out["errors"] and "journal" in out["errors"][0] and proc.adj(50) == 0


def test_an_entry_of_an_earlier_boot_is_dropped_and_touches_nothing(tmp_path):
    proc = Proc(tmp_path)
    _boot(proc, "one")
    proc.add(50, adj=100)
    proc.bias([50])
    assert json.loads((proc.journal / "50-1050").read_text())["boot"] == "one"
    _boot(proc, "two")  # the same pid and start time, another process
    out = proc.bias([], short=False)
    assert proc.entries() == [] and out["restored"] == {} and proc.adj(50) == 900


def test_an_entry_without_a_boot_is_still_put_back(tmp_path):
    proc = Proc(tmp_path)
    proc.add(50, adj=100)
    proc.bias([50])  # written where no boot id could be read
    _boot(proc, "two")
    assert proc.bias([], short=False)["restored"] == {50: 100}


def test_only_old_temporary_files_are_swept(tmp_path):
    import os
    import time

    proc = Proc(tmp_path)
    proc.journal.mkdir()
    old, new = proc.journal / ".50-1.9.9.tmp", proc.journal / ".51-1.9.9.tmp"
    for file in (old, new):
        file.write_text("{}")
    os.utime(old, (time.time() - 2 * 86400,) * 2)
    proc.bias([])
    assert not old.exists() and new.exists()


def test_a_box_without_proc_says_the_setting_does_nothing(tmp_path, monkeypatch):
    settings = GuardSettings(bias_outside_gb=8, resources=True, swap_above_gb=1)
    given = {"journal": tmp_path / "j"}
    monkeypatch.setattr(guard, "PROC", tmp_path / "none")
    done = guard._bias(settings, **given)({}, short=True)
    assert "does nothing here" in done["unsupported"]
    (tmp_path / "there").mkdir()
    monkeypatch.setattr(guard, "PROC", tmp_path / "there")
    assert "unsupported" not in guard._bias(settings, **given)({}, short=True)


@pytest.mark.parametrize("through_a_child", [False, True])
def test_a_process_someone_else_put_at_the_value_is_not_a_leftover(
    tmp_path, through_a_child
):
    import shutil

    proc = Proc(tmp_path)
    proc.add(50, adj=100)
    proc.add(60, gb=0.1, adj=900)  # the same session, biased by another tool
    proc.bias([50])
    if through_a_child:
        proc.add(61, ppid=50, gb=0.1, adj=900)
        proc.bias([50])
        shutil.rmtree(proc.root / "61")
    shutil.rmtree(proc.root / "50")
    proc.add(62, gb=0.1, adj=900)  # forked by the hog after the last tick
    restored = proc.bias([], short=False)["restored"]
    assert restored == {62: 100} and proc.adj(60) == 900


def test_a_damaged_entry_is_never_lost_while_it_is_written_again(tmp_path, monkeypatch):
    """The disk is full just then: the damaged entry stays, so a later restore still
    finds the process, which left the hog's session."""
    import shutil

    proc = Proc(tmp_path)
    proc.add(50)
    proc.bias([50])
    proc.add(51, ppid=50, gb=0.1, adj=900, sid=8)
    proc.bias([50])
    entry = proc.journal / "51-1051"
    entry.write_text("{damaged")
    real = guard.os.replace

    def full(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(guard.os, "replace", full)
    assert proc.bias([50])["errors"] and entry.exists()
    monkeypatch.setattr(guard.os, "replace", real)
    shutil.rmtree(proc.root / "50")
    proc.bias([], short=False)
    assert proc.adj(51) == 0


def test_an_entry_that_cannot_be_read_just_now_is_left_alone(tmp_path, monkeypatch):
    from pathlib import Path

    proc = Proc(tmp_path)
    proc.add(50, adj=100)
    proc.bias([50])
    entry = proc.journal / "50-1050"
    before, real = entry.read_text(), Path.read_text

    def busy(self, *a, **k):
        if self == entry:
            raise OSError(5, "Input/output error")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", busy)
    assert proc.bias([50])["errors"]
    monkeypatch.setattr(Path, "read_text", real)
    assert entry.read_text() == before


@pytest.mark.parametrize("killed", [False, True])
def test_a_hog_s_own_child_someone_else_biased_keeps_its_value(tmp_path, killed):
    import shutil

    proc = Proc(tmp_path)
    proc.add(50, adj=100)
    proc.add(55, ppid=50, gb=0.1, adj=900)  # before the hog was biased
    proc.bias([50])
    proc.bias([50])
    if killed:
        shutil.rmtree(proc.root / "50")
        proc.stat(55, ppid=1, start=1055)
    proc.bias([], short=False)
    assert proc.adj(55) == 900


def test_a_hog_s_own_damaged_entry_survives_a_change_of_tier(tmp_path):
    proc = Proc(tmp_path)
    proc.add(50)
    proc.bias([50])
    (proc.journal / "50-1050").write_text("")
    proc.bias([50])
    assert json.loads((proc.journal / "50-1050").read_text())["value"] == 900
    proc.bias([], short=False, value=950)
    assert proc.adj(50) == 0


@pytest.mark.parametrize("again", ["another hog", "the same hog"])
def test_a_hog_s_leftover_is_never_taken_for_someone_else_s(tmp_path, again):
    """A process the first hog forked, whose parent is gone, holds the bias when a hog
    of that session is biased next: it is ours to put back."""
    import shutil

    proc = Proc(tmp_path)
    proc.add(50, adj=100)
    proc.bias([50])
    proc.add(80, gb=0.1, adj=900)  # forked by 50, its shell gone: init's child now
    if again == "another hog":
        proc.add(70, adj=100)
        proc.bias([50, 70])
        shutil.rmtree(proc.root / "70")
    else:
        (proc.root / "50" / "oom_score_adj").write_text("200")  # lowered by someone
        proc.bias([50])
        shutil.rmtree(proc.root / "50")
    proc.bias([], short=False)
    assert proc.adj(80) == 100 and proc.entries() == []


@pytest.mark.parametrize("why", ["memory came back", "it hosts a session"])
def test_what_a_live_hog_left_is_put_back_with_it(tmp_path, why):
    """Once its entry is dropped nobody knows a daemon it forked holds our bias, and the
    next shortage would take that daemon for someone else's."""
    import shutil

    proc = Proc(tmp_path)
    proc.add(50, adj=100)
    proc.add(90, gb=0.1, adj=900)  # someone else's, before any bias of ours
    proc.bias([50])
    proc.add(80, ppid=1, gb=0.1, adj=900)  # forked by 50, then a daemon
    if why == "memory came back":
        proc.bias([], short=False)
    else:
        proc.add(51, ppid=50, gb=0.1, adj=900, argv=("claude",))
        proc.bias([])
    assert (proc.adj(50), proc.adj(80), proc.adj(90)) == (100, 100, 900)
    if why != "memory came back":
        shutil.rmtree(proc.root / "51")
    proc.bias([50])
    shutil.rmtree(proc.root / "50")
    proc.bias([], short=False)
    assert (proc.adj(80), proc.adj(90)) == (100, 900) and proc.entries() == []


def test_another_hog_s_child_is_not_a_leftover_of_this_one(tmp_path):
    proc = Proc(tmp_path)
    proc.add(50, adj=100)
    proc.add(70, adj=300)
    proc.bias([50, 70])
    proc.add(71, ppid=70, gb=0.1, adj=900)  # forked by 70 since the last tick
    proc.bias([], short=False)
    assert (proc.adj(50), proc.adj(70), proc.adj(71)) == (100, 300, 300)
