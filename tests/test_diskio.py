"""Per-process bytes written and swap (crowsnest.diskio): synthetic /proc only."""

from crowsnest import diskio


def _proc(tmp_path, pid, *, start, written):
    d = tmp_path / str(pid)
    d.mkdir()
    (d / "io").write_text(f"rchar: 1\nwchar: 2\nwrite_bytes: {written}\n")
    rest = " ".join(["0"] * 18 + [str(start)] + ["0"] * 5)
    (d / "stat").write_text(f"{pid} (a (b) c) S {rest}\n")


def test_linux_reads_write_bytes_and_start(tmp_path):
    _proc(tmp_path, 10, start=555, written=4096)
    (tmp_path / "11").mkdir()  # unreadable: skipped
    assert diskio._linux([10, 11, 12], proc=tmp_path) == {10: (555, 4096)}


def test_a_reused_pid_counts_from_zero():
    assert diskio.grew({5: (1, 900)}, {5: (2, 100)}) == {5: 100}
    assert diskio.grew({5: (1, 900)}, {5: (1, 900)}) == {}


def test_swap_is_none_when_sysctl_says_nothing(monkeypatch):
    monkeypatch.setattr(diskio.sys, "platform", "darwin")
    done = lambda *a, **k: diskio.subprocess.CompletedProcess(a, 0, stdout="")  # noqa: E731
    assert diskio.swap_bytes(run=done) is None
