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
        "Error: [vitest-pool-runner]: Timeout waiting for worker to respond",
        "sqlite3.OperationalError: database or disk is full",
        "  ● cache › writes\n\n    ENOSPC: no space left on device, write\n\n      at a.js:3",
        "  1) [chromium] › a.spec.ts:3:1 › home\n\n    Error: ENOSPC: no space left on device",
        "--- FAIL: TestA (0.00s)\n    --- FAIL: TestA/b (0.00s)\n"
        "        a_test.go:9: write /tmp/x: no space left on device\nFAIL",
        "thread 'a' panicked at src/lib.rs:5:5:\ncalled `Result::unwrap()` on an `Err` "
        'value: Os { code: 28, message: "No space left on device" }\n'
        "error: test failed, to rerun pass `--lib`",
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


#: What pytest prints for a full disk at 80 columns, ``-q``: the summary's error is cut.
PYTEST_FULL_DISK = """
    def test_writes():
>       raise OSError(28, "No space left on device", "/tmp/x")
E       OSError: [Errno 28] No space left on device: '/tmp/x'

tests/test_the_real_suite.py:4: OSError
=========================== short test summary info ============================
FAILED tests/test_the_real_suite.py::test_writes_a_file_in_the_real_suite - OSE...
1 failed in 0.02s
"""


def test_pytests_cut_summary_is_read_with_the_error_in_full():
    names = {"failing_tests": ["tests/test_the_real_suite.py::test_writes"]}
    assert "disk" in _said(PYTEST_FULL_DISK, **names)
    assert "disk" in _said(PYTEST_FULL_DISK.replace(" - OSE...", ""), **names)
    other = "FAILED tests/test_b.py::test_b - Ass...\n"
    assert _said(PYTEST_FULL_DISK + other, **names) == ""


@pytest.mark.parametrize(
    "log",
    [
        "  ● sum › adds\n\n    expect(received).toBe(expected)\n\n    Expected: 3",
        "--- FAIL: TestSum (0.00s)\n    sum_test.go:9: got 4 want 3\nFAIL",
        "/w/a.js\n  3:1  error  'x' is not defined\n\n✖ 1 problem (1 error, 0 warnings)",
        "thread 'a' panicked at src/lib.rs:5:5:\nassertion `left == right` failed",
        "a.py:3:1: F821 Undefined name `x`\nFound 1 error.",
        "  1) [chromium] › a.spec.ts:3:1 › home\n    Test timeout of 30000ms exceeded.",
        "FAILED tests/t.py::test_a\n1 failed",
        # the reason is below the heading, and the mark is not part of it
        "--- FAIL: TestSum (0.00s)\n    sum_test.go:9: got 4 want 3\nwrite: ENOSPC",
        "--- FAIL: TestA (0.00s)\n    a_test.go:9: no space left on device\n"
        "--- FAIL: TestB (0.00s)\n    a_test.go:19: got 4 want 3",
    ],
)
def test_a_mark_in_passing_does_not_excuse_a_failed_check(log):
    assert _said("stderr: cache write skipped: ENOSPC\n" + log) == ""


def test_a_summary_line_that_carries_the_mark_states_the_error():
    names = {"failing_tests": ["t.py::a"]}
    summary = "FAILED t.py::a - OSError: [Errno 28] No space left on device"
    assert "disk" in _said(summary + "\n1 failed", **names)
    assert "disk" in _said("\n".join([summary] * 80), **names)
    assert _said(summary + "\nFAILED t.py::b - assert 1 == 2", **names) == ""


def test_a_named_failing_test_needs_the_mark_on_an_error():
    log = "stderr: cache write skipped: ENOSPC\n1 failed"
    assert _said(log) and _said(log, failing_tests=["t.py::a"]) == ""


@pytest.mark.parametrize(
    "log",
    [
        "error: failed to write `/w/x`: No space left on device\n"
        "error: could not compile `foo` (lib) due to 1 previous error",
        "ld: final link failed: No space left on device\ncollect2: error: ld returned 1 exit status",
        "Error: [vitest-pool]: Worker forks emitted error.\n"
        "Caused by: Error: Worker exited unexpectedly",
    ],
)
def test_an_error_that_only_follows_another_decides_nothing(log):
    assert _said(log)


def test_a_worker_lost_to_a_heap_limit_is_the_codes():
    heap = "FATAL ERROR: Reached heap limit - JavaScript heap out of memory\n"
    assert _said(heap + "Error: Worker exited unexpectedly") == ""


def test_a_killed_stage_is_read_by_its_own_exit_code():
    stages = [SimpleNamespace(returncode=0), SimpleNamespace(returncode=-9)]
    names = {"failing_tests": ["gate: <gate failed>"], "stages": stages}
    assert "memory" in _said("[gate]\n", **names)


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


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="POSIX owners and modes")
def test_the_own_folder_is_private_and_someone_elses_is_not_used(tmp_path):
    own = tmp_path / "crowsnest-1" / "abcd"
    with gatehost.gate_tmpdir(own, empty=True):
        assert os.environ["TMPDIR"] == str(own)
    assert own.stat().st_mode & 0o777 == own.parent.stat().st_mode & 0o777 == 0o700
    own.parent.chmod(0o777)
    (own / "kept").write_text("x")
    before = os.environ.get("TMPDIR")
    with gatehost.gate_tmpdir(own, empty=True):
        assert os.environ.get("TMPDIR") == before
    assert (own / "kept").exists()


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


def test_the_own_folder_is_emptied_when_a_run_ends_or_was_killed(tmp_path):
    own = tmp_path / "ours" / "app"
    with gatehost.gate_tmpdir(own, empty=True):
        (own / "left").write_text("x")
    assert list(own.iterdir()) == []
    (own / "left").write_text("x")  # as a killed run leaves it
    gatehost.clear_leftovers(own)
    assert list(own.iterdir()) == []
    gatehost.clear_leftovers(tmp_path / "ours" / "none")
    gatehost.clear_leftovers(None)
    assert not (tmp_path / "ours" / "none").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_a_folder_others_can_write_to_is_left_alone(tmp_path):
    own = tmp_path / "ours" / "app"
    own.mkdir(parents=True)
    (own / "keep").write_text("x")
    own.chmod(0o777)
    gatehost.clear_leftovers(own)
    assert (own / "keep").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX paths")
def test_what_is_mounted_in_the_folder_is_never_emptied(tmp_path, monkeypatch):
    own = tmp_path / "ours" / "app"
    (own / "a" / "data").mkdir(parents=True)
    (own / "a" / "data" / "precious").write_text("x")
    (own / "b").mkdir()
    table = tmp_path / "mounts"
    table.write_text(f"/dev/sda1 {own}/a/data ext4 rw 0 0\n/dev/sda1 / ext4 rw 0 0\n")
    real = gatehost._mounts_under
    monkeypatch.setattr(gatehost, "_mounts_under", lambda f: real(f, mounts=table))
    gatehost._empty(own)
    assert (own / "a" / "data" / "precious").exists() and not (own / "b").exists()


@pytest.mark.parametrize(
    "name, written",
    [
        ("sp ace", b"sp\\040ace"),
        ("ta\tb", b"ta\\011b"),
        ("new\nline", b"new\\012line"),
        ("back\\slash", b"back\\134slash"),
        ("nb\u00a0sp", "nb\u00a0sp".encode()),
        ("ls\u2028x", "ls\u2028x".encode()),
    ],
)
@pytest.mark.skipif(os.name == "nt", reason="POSIX paths and modes")
def test_a_mount_is_told_whatever_its_name_holds(tmp_path, name, written):
    table = tmp_path / "mounts"
    where = os.fsencode(os.path.realpath(tmp_path)) + b"/own/"
    table.write_bytes(b"/dev/sda1 / ext4 rw 0 0\ntmpfs " + where + written + b" tmpfs\n")
    found = gatehost._mounts_under(tmp_path / "own", mounts=table)
    assert [at.name for at in found] == [name]


@pytest.mark.skipif(os.name == "nt", reason="POSIX paths and modes")
def test_nothing_is_emptied_when_the_mounts_cannot_be_read(tmp_path, monkeypatch):
    own = tmp_path / "own" / "app"
    own.mkdir(parents=True, mode=0o700)
    own.parent.chmod(0o700)
    (own / "left").write_text("x")

    def unreadable(folder):
        raise PermissionError("no")

    monkeypatch.setattr(gatehost, "_mounts_under", unreadable)
    gatehost.clear_leftovers(own)
    assert (own / "left").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX paths and modes")
def test_another_landers_running_gate_keeps_its_files(tmp_path):
    own = tmp_path / "own" / "app"
    with gatehost.gate_tmpdir(own, empty=True):
        (own / "in use").write_text("x")
        gatehost.clear_leftovers(own)
        with gatehost.gate_tmpdir(own, empty=True):
            pass
        assert (own / "in use").exists()
    assert list(own.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX paths and modes")
def test_a_read_only_leftover_goes_too(tmp_path):
    own = tmp_path / "own" / "app"
    with gatehost.gate_tmpdir(own, empty=True):
        kept = own / "mod" / "cache"
        kept.mkdir(parents=True)
        (kept / "f").write_text("x")
        kept.chmod(0o555)
    assert list(own.iterdir()) == []


@pytest.mark.parametrize(
    "log",
    [
        "FAILED t.py::test_a[ENOSPC] - assert 1 == 2",
        '  ● a › b\n\n    thrown: "nope"\n\n      console.warn ENOSPC',
        "  1) [chromium] › a.spec.ts:3:1 › home\n\n    Test timeout of 30000ms exceeded.\n"
        "\n    [WebServer] ENOSPC: no space left on device",
        "thread 'a' panicked at src/l.rs:5:5:\nassertion failed: x\n"
        "warn: No space left on device",
    ],
)
def test_a_mark_beside_the_reason_or_in_a_name_is_not_the_reason(log):
    assert _said(log, failing_tests=["t"]) == ""
