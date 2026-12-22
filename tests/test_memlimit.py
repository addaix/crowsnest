"""A session held to a memory limit by the kernel (#723)."""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from crowsnest import config, guard, memlimit, tools
from crowsnest.lineage import record_spawn, spawn_records

spawn_module = sys.modules["crowsnest.spawn"]  # the package exports the function
GB = 1024**3


@pytest.mark.parametrize(
    "said, size",
    [("8G", 8 * GB), ("1500M", 1500 * 1024**2), ("1.5g", GB * 3 // 2), ("0", 0)],
)
def test_sizes_are_read_as_systemd_reads_them(said, size):
    assert memlimit.parse_size(said) == size


@pytest.mark.parametrize("said", ["lots", "50%", "-1G", "infinity", "100M", "8", "0.5"])
def test_a_size_that_is_none_or_too_small_is_refused(said):
    with pytest.raises(ValueError):
        memlimit.parse_size(said)


def _says(text="", code=0, err=""):
    seen = []

    def run(argv, **kwargs):
        seen.append(argv)
        return SimpleNamespace(stdout=text, stderr=err, returncode=code)

    run.seen = seen
    return run


def test_the_scope_is_used_only_once_it_was_seen_to_hold(monkeypatch):
    monkeypatch.setattr(memlimit.shutil, "which", lambda name: "/usr/bin/" + name)
    asked = {"platform": "linux", "user": False}
    run = _says(f"{GB}\n{memlimit._LITERAL}\n")
    argv = memlimit.checked_scope(GB, run=run, **asked)
    assert argv == memlimit.scope_argv(GB) and run.seen[0][: len(argv)] == argv
    for run in (_says("max\n"), _says("", 1, "Access denied"), _says(f"{2 * GB}\n")):
        with pytest.raises(ValueError, match="does not hold.*nothing was started"):
            memlimit.checked_scope(GB, run=run, **asked)
    with pytest.raises(ValueError, match="rewrites a command's"):
        memlimit.checked_scope(GB, run=_says(f"{GB}\n/home/me /home/me $\n"), **asked)


def test_a_machine_without_systemd_refuses_with_the_reason(monkeypatch):
    with pytest.raises(ValueError, match="needs Linux's systemd"):
        memlimit.checked_scope(GB, platform="darwin", run=_says())
    monkeypatch.setattr(memlimit.shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="not on PATH"):
        memlimit.checked_scope(GB, platform="linux", run=_says())


def test_a_person_who_is_not_root_asks_their_own_manager(monkeypatch):
    monkeypatch.setattr(memlimit.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/7")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/x")
    asked = {"platform": "linux", "user": True}
    asked["run"] = _says(f"{GB}\n{memlimit._LITERAL}\n")
    argv = memlimit.checked_scope(GB, **asked)
    assert argv[:4] == ["env", "XDG_RUNTIME_DIR=/run/user/7", "systemd-run", "--user"]
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    argv = memlimit.checked_scope(GB, **asked)
    assert argv[:2] == ["env", "DBUS_SESSION_BUS_ADDRESS=unix:path=/x"]


def test_a_scheduler_that_hands_on_no_manager_finds_it_where_systemd_puts_it(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(memlimit.shutil, "which", lambda name: name)
    monkeypatch.setattr(memlimit.os, "geteuid", lambda: 7, raising=False)
    monkeypatch.setattr(memlimit, "RUNTIME_DIRS", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/of/the/adder")

    def run(argv, **kw):
        out = f"{GB}\n{argv[-1]}\n"
        return memlimit.subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    asked = {"platform": "linux", "user": True, "run": run, "environ": {}}
    assert memlimit.checked_scope(GB, **asked)[0] == "systemd-run"
    (tmp_path / "7").mkdir()
    argv = memlimit.checked_scope(GB, **asked)
    assert argv[:2] == ["env", f"XDG_RUNTIME_DIR={tmp_path}/7"]


def test_the_limit_this_process_runs_under(tmp_path):
    cgroup = tmp_path / "cgroup"
    scope = tmp_path / "sys" / "user.slice" / memlimit.SLICE / "run-1.scope"
    scope.mkdir(parents=True)
    (scope / "memory.max").write_text(f"{GB}\n")

    def own(path):
        cgroup.write_text(f"0::{path}\n")
        return memlimit.own_limit(proc=cgroup, root=tmp_path / "sys")

    inside = f"/user.slice/{memlimit.SLICE}/run-1.scope"
    assert own(inside) == own(inside + "/below") == GB
    assert own("/user.slice/session-1.scope") == own(f"/{memlimit.SLICE}/gone") == 0
    (scope / "memory.max").write_text("max\n")
    assert own(inside) == 0
    assert memlimit.own_limit(proc=tmp_path / "none") == 0


def test_how_much_of_its_limit_a_session_uses(tmp_path):
    scope = tmp_path / "sys" / memlimit.SLICE / "run-1.scope"
    scope.mkdir(parents=True)
    (scope / "memory.max").write_text(f"{GB}\n")
    cgroup = tmp_path / "cgroup"
    cgroup.write_text(f"0::/{memlimit.SLICE}/run-1.scope\n")
    asked = {"proc": cgroup, "root": tmp_path / "sys"}
    assert memlimit.usage(**asked) == {"limit": GB}
    (scope / "memory.current").write_text("4096\n")
    assert memlimit.usage(**asked) == {"limit": GB, "used": 4096}
    cgroup.write_text("0::/user.slice\n")
    assert memlimit.usage(**asked) == {}


def test_what_decides_the_limit_of_a_spawn(tmp_path):
    cfg, lineage = tmp_path / "config.toml", tmp_path / "lineage.jsonl"
    cfg.write_text("")
    pick = spawn_module.pick_memory_max
    given = {"config": cfg, "lineage_path": lineage, "own": lambda: 3 * GB}
    assert pick(**given) == 3 * GB  # a limited session's own spawns
    cfg.write_text('spawn_memory_max = "2G"\n')
    assert pick(**given) == 2 * GB
    record_spawn(
        "kid", child_session_id="s1", lineage_path=lineage, work={"memory_max": str(GB)}
    )
    record_spawn("kid", child_session_id="s2", lineage_path=lineage, work={"cwd": "/w"})
    assert pick(resume="s1", **given) == GB  # a revive does not lift it
    assert pick(resume="s2", **given) == 2 * GB
    assert pick("4G", resume="s1", **given) == 4 * GB and pick("", **given) == 0


def test_a_limit_is_found_by_name_when_no_line_has_the_id(tmp_path):
    lineage = tmp_path / "lineage.jsonl"
    kept = spawn_module.recorded_memory_max
    record_spawn(  # it registered late: its line has no id
        "kid", child_session_id="", lineage_path=lineage, work={"memory_max": str(GB)}
    )
    assert kept("new-id", name="kid", lineage_path=lineage) == GB
    assert (
        kept("new-id", name="other", lineage_path=lineage)
        == 0
        == kept("", lineage_path=lineage)
    )
    record_spawn("kid", child_session_id="s2", lineage_path=lineage, work={"cwd": "/w"})
    assert kept("s2", name="kid", lineage_path=lineage) == 0  # its own line decides
    with lineage.open("a") as lines:  # a line nobody can read stops no revive
        lines.write(
            '{"event": "spawn", "name": "odd", "session_id": "s3", "work": "x"}\n'
        )
        lines.write(
            '{"event": "spawn", "name": "odd", "session_id": "s4", '
            '"work": {"memory_max": "abc"}}\n'
        )
    assert kept("s3", lineage_path=lineage) == kept("s4", lineage_path=lineage) == 0


def test_a_fresh_restart_with_a_callers_spawner_is_given_no_limit(tmp_path, monkeypatch):
    """`spawn` refuses a limit there: the restart would fail where it used to work."""
    seen = {}
    last = {"session_id": "s1", "cwd": str(tmp_path), "active_at": 0.0}
    monkeypatch.setattr(guard, "last_session", lambda name, home=None: last)
    monkeypatch.setattr(spawn_module, "recorded_memory_max", lambda *a, **k: GB)
    monkeypatch.setattr(
        spawn_module,
        "spawn",
        lambda name, **kw: (
            seen.update(kw) or {"pid": 0, "session_id": "", "how": "a stub"}
        ),
    )
    for spawner in (None, lambda argv, **kw: None):
        seen.clear()
        tools.revive("kid", cwd=str(tmp_path), spawner=spawner, home=tmp_path)
        assert seen.get("memory_max") == (str(GB) if spawner is None else None)


def test_the_config_key_is_checked(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('spawn_memory_max = "8 gigs"\n')
    with pytest.raises(ValueError, match="spawn_memory_max"):
        config.spawn_memory_max_setting(path=cfg)
    cfg.write_text("spawn_memory_max = 8\n")
    with pytest.raises(TypeError, match="spawn_memory_max"):
        config.spawn_memory_max_setting(path=cfg)


def _spawned(tmp_path, monkeypatch, **more):
    """The command line ``spawn`` runs, what it answers, and the lineage file."""
    seen, lineage = [], tmp_path / "lineage.jsonl"
    monkeypatch.setattr(
        spawn_module,
        "default_spawner",
        lambda: (spawn_module._subprocess_spawner, "sub"),
    )
    monkeypatch.setattr(
        spawn_module.subprocess, "Popen", lambda argv, **kw: seen.append(argv)
    )
    monkeypatch.setattr(memlimit, "checked_scope", lambda n: ["held", str(n)])
    monkeypatch.setattr(memlimit, "own_limit", lambda: 0)
    result = spawn_module.spawn(
        "kid", cwd=str(tmp_path), home=tmp_path, wait=0.05, binary="claude-x",
        lineage_path=lineage, gate=lambda *a, **k: None, **more,
    )  # fmt: skip
    return seen[0], result, lineage


def test_a_limited_spawn_puts_the_scope_before_claude_and_records_it(
    tmp_path, monkeypatch
):
    argv, _, lineage = _spawned(tmp_path, monkeypatch, memory_max="1G")
    assert argv[:3] == ["held", str(GB), "claude-x"]
    (line,) = spawn_records(lineage_path=lineage)
    assert line["work"]["memory_max"] == str(GB)


def test_without_a_limit_the_command_line_and_the_record_are_as_before(
    tmp_path, monkeypatch
):
    argv, result, lineage = _spawned(tmp_path, monkeypatch)
    assert argv[0] == "claude-x" and "memory_max" not in result
    assert "memory_max" not in spawn_records(lineage_path=lineage)[0]["work"]


def test_a_limit_that_would_not_hold_starts_nothing(tmp_path, monkeypatch):
    def refuse(limit):
        raise ValueError("does not hold")

    calls = []
    monkeypatch.setattr(memlimit, "checked_scope", refuse)
    monkeypatch.setattr(
        spawn_module, "default_spawner", lambda: calls.append(1) or (None, "")
    )
    with pytest.raises(ValueError, match="does not hold"):
        spawn_module.spawn(
            "kid", cwd=str(tmp_path), home=tmp_path, memory_max="1G",
            gate=lambda *a, **k: None,
        )  # fmt: skip
    assert not calls


def test_a_callers_spawner_takes_no_limit(tmp_path):
    with pytest.raises(ValueError, match="own spawners"):
        spawn_module.spawn(
            "kid", cwd=str(tmp_path), spawner=lambda *a, **k: None, memory_max="1G"
        )


def test_the_kernel_stops_what_goes_over_and_only_that():
    """For real, where this machine can: a child that takes too much dies, and the shell
    that started it carries on."""
    try:
        before = memlimit.checked_scope(memlimit.MIN_LIMIT)
    except ValueError as exc:
        pytest.skip(str(exc)[:80])
    grab = "b = []\nfor _ in range(80): b.append(bytearray(b'x') * (10 * 2**20))"
    script = f'"{sys.executable}" -c "{grab}"; echo "child $?"; echo "alive $1"'
    said = "in ${HOME} and $HOME, kill $$ now"
    done = subprocess.run(
        [*before, "sh", "-c", script, "sh", said],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "child 137" in done.stdout and f"alive {said}" in done.stdout, done
