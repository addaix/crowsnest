"""A gate's failure told apart from the machine's (#717)."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from crowsnest import gatehost


def _said(log, *, returncode=1, **more):
    outcome = SimpleNamespace(ok=False, stdout_tail=log, returncode=returncode, **more)
    return gatehost.machine_failure(outcome)


@pytest.mark.parametrize(
    "log",
    [
        "FAILED tests/test_a.py::test_x - OSError: [Errno 28] No space left on device",
        "E   OSError: [Errno 28] No space left on device: '/tmp/x'",
        "Error: ENOSPC: no space left on device, write",
        "npm error code ENOSPC\nnpm error nospc ENOSPC: no space left on device, write",
        "Error: spawn ENOMEM",
        "fork: Cannot allocate memory",
        "Error: ENOSPC: System limit for number of file watchers reached, watch '/x'",
        'Error: [vitest-worker]: Timeout calling "onTaskUpdate"',
    ],
)
def test_a_log_whose_every_error_is_the_machines(log):
    assert _said(log)


@pytest.mark.parametrize(
    "log",
    [
        "AssertionError: expected 1 to be 2",
        "FAILED t.py::a - OSError: No space left on device\nFAILED t.py::b - assert 1 == 2",
        "E   assert 1 == 2\nE   OSError: [Errno 28] No space left on device",
        "src/a.ts(3,1): error TS2322: Type 'x' is not assignable\nwrite ENOSPC",
        "Error: ENOSPC: no space left\nTypeError: x is not a function",
        "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory",
        "Error: ENOSPC: no space left on device\n[mergeset] timed out after 60s",
        "make: *** [gate] Error 1",
        "",
    ],
)
def test_a_log_that_says_something_of_the_code(log):
    assert _said(log) == ""


def test_a_killed_run_is_the_machines_only_when_no_test_failed():
    assert "memory" in _said("Killed", returncode=137)
    assert "memory" in _said("", returncode=-9)
    assert _said("Killed", returncode=137, failing_tests=["t.py::a"]) == ""
    assert _said("AssertionError: x", returncode=137) == ""
    assert _said("[mergeset] timed out after 5s", returncode=-9) == ""


def test_the_words_name_no_folder():
    said = _said("Error: ENOSPC: no space left on device, open '/srv/secret/x'")
    assert said and "/" not in said


def test_a_folder_in_memory_is_told_by_its_deepest_mount(tmp_path):
    mounts = tmp_path / "mounts"
    mounts.write_text(
        "/dev/sda1 / ext4 rw 0 0\ntmpfs /tmp tmpfs rw 0 0\n/dev/sdb /tmp/disk ext4 rw 0 0\n"
        "tmpfs /tmpfoo tmpfs rw 0 0\n"
    )
    held = {
        p: gatehost.held_in_memory(p, mounts=mounts)
        for p in ("/tmp", "/tmp/x/y", "/tmp/disk/z", "/tmpother", "/srv")
    }
    if os.path.realpath("/tmp") == "/tmp":  # macOS links it
        assert held == {
            "/tmp": True,
            "/tmp/x/y": True,
            "/tmp/disk/z": False,
            "/tmpother": False,
            "/srv": False,
        }
    assert not gatehost.held_in_memory("/tmp", mounts=tmp_path / "none")


def test_the_own_folder_is_short_and_one_per_repository(tmp_path, monkeypatch):
    monkeypatch.setattr(gatehost, "held_in_memory", lambda folder: True)
    a = gatehost.dflt_tmpdir("Me/App", root=tmp_path)
    assert a == gatehost.dflt_tmpdir("me/app", root=tmp_path)
    assert a != gatehost.dflt_tmpdir("me/other", root=tmp_path)
    assert a.parent == tmp_path and len(a.name) == 8
    monkeypatch.setattr(gatehost, "held_in_memory", lambda folder: False)
    assert gatehost.dflt_tmpdir("me/app", root=tmp_path) is None


def test_emptying_removes_links_and_never_what_they_point_to(tmp_path):
    kept = tmp_path / "kept"
    kept.mkdir()
    (kept / "file").write_text("x")
    own = tmp_path / "own"
    (own / "sub").mkdir(parents=True)
    (own / "sub" / "f").write_text("x")
    try:
        (own / "link").symlink_to(kept)
    except OSError:
        pytest.skip("no symbolic links here")
    with gatehost.gate_tmpdir(own, empty=True):
        assert list(own.iterdir()) == [] and os.environ["TMPDIR"] == str(own)
    assert (kept / "file").exists()


def test_room_is_asked_of_the_nearest_folder_that_exists(tmp_path):
    asked = []

    def usage(path):
        asked.append(path)
        return SimpleNamespace(free=0)

    said = gatehost.room_problem([tmp_path / "a" / "b"], min_free_gb=1, usage=usage)
    assert asked == [str(tmp_path)] and said == "the disk has 0.0 GB free (under 1)"
    assert gatehost.room_problem([tmp_path], min_free_gb=0, usage=usage) == ""
