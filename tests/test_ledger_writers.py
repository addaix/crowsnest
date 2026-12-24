"""Several writers of one ledger page: a session's Stop hook, its ``crowsnest archivable``,
and the session itself, which edits the file."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from crowsnest import ledger, locks
from crowsnest.ledger import read_ledger, record_session, update_ledger

needs_a_lock = pytest.mark.skipif(
    os.name == "nt", reason="there is no fcntl to lock with"
)


@pytest.fixture
def meanwhile(monkeypatch):
    """Start ``write`` in another thread once a page was read and before it is written,
    and give it time to finish then if nothing holds it back."""
    threads = []

    def during(write):
        split = ledger._split

        def read_then_wait(text):
            monkeypatch.setattr(ledger, "_split", split)
            threads.append(threading.Thread(target=write))
            threads[0].start()
            threads[0].join(0.3)
            return split(text)

        monkeypatch.setattr(ledger, "_split", read_then_wait)

    during.settled = lambda: [thread.join(10) for thread in threads]
    yield during
    during.settled()


@needs_a_lock
def test_two_writers_at_once_both_land(tmp_path, meanwhile):
    update_ledger("w", state="working", ledger_dir=tmp_path)
    meanwhile(lambda: update_ledger("w", state="done — merged", ledger_dir=tmp_path))
    update_ledger("w", last_said="hello", ledger_dir=tmp_path)
    meanwhile.settled()
    fields = read_ledger("w", ledger_dir=tmp_path)["fields"]
    assert (fields["state"], fields["last_said"]) == ("done — merged", "hello")


@needs_a_lock
def test_a_session_recorded_while_the_page_is_written_is_kept(tmp_path, meanwhile):
    update_ledger("w", state="working", ledger_dir=tmp_path)
    meanwhile(lambda: record_session("w", "aaaa-1", home="main", ledger_dir=tmp_path))
    update_ledger("w", decisions=["ship on green"], ledger_dir=tmp_path)
    meanwhile.settled()
    fields = read_ledger("w", ledger_dir=tmp_path)["fields"]
    assert "aaaa-1@main" in fields["sessions"]
    assert "ship on green" in fields["decisions"]


def test_an_edit_by_hand_while_the_page_is_written_is_kept(tmp_path, monkeypatch):
    update_ledger("w", state="working", ledger_dir=tmp_path)
    page, split = tmp_path / "w.md", ledger._split

    def edited_meanwhile(text):
        monkeypatch.setattr(ledger, "_split", split)
        page.write_text(text.replace("state: working", "state: done"), encoding="utf-8")
        return split(text)

    monkeypatch.setattr(ledger, "_split", edited_meanwhile)
    update_ledger("w", last_said="hello", ledger_dir=tmp_path)
    fields = read_ledger("w", ledger_dir=tmp_path)["fields"]
    assert (fields["state"], fields["last_said"]) == ("done", "hello")


def test_a_page_that_keeps_changing_is_written_all_the_same(tmp_path, monkeypatch):
    update_ledger("w", state="working", ledger_dir=tmp_path)
    page, split, reads = tmp_path / "w.md", ledger._split, []

    def edited_each_time(text):
        reads.append(text)
        page.write_text(text + f"line {len(reads)}\n", encoding="utf-8")
        return split(text)

    with monkeypatch.context() as patched:
        patched.setattr(ledger, "_split", edited_each_time)
        ledger._rewrite("w", {"last_said": "hello"}, ledger_dir=tmp_path)
    assert len(reads) == ledger._MOST_READS
    assert read_ledger("w", ledger_dir=tmp_path)["fields"]["last_said"] == "hello"


@pytest.mark.parametrize("failing", [1, 2, 3])
def test_a_page_not_read_once_keeps_the_sessions_it_names(tmp_path, monkeypatch, failing):
    record_session("w", "aaaa-1", home="main", ledger_dir=tmp_path)
    read_text, reads = Path.read_text, []

    def refuses_once(self, *args, **kwargs):
        if self.name == "w.md":
            reads.append(self)
            if len(reads) == failing:
                raise PermissionError(13, "in use", str(self))
        return read_text(self, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "read_text", refuses_once)
        try:
            record_session("w", "bbbb-2", home="main", ledger_dir=tmp_path)
        except PermissionError:
            pass
    assert len(reads) >= failing
    record_session("w", "bbbb-2", home="main", ledger_dir=tmp_path)
    sessions = read_ledger("w", ledger_dir=tmp_path)["fields"]["sessions"]
    assert "aaaa-1@main" in sessions and "bbbb-2@main" in sessions


def test_an_earlier_page_with_a_byte_that_is_no_text_stops_no_record(tmp_path):
    (tmp_path / "old.md").write_bytes(
        "# old\n\nsessions:\n- aaaa-1@main as old · first seen 2026-01-01T00:00Z\n"
        "renamed to: new\nnext: caf".encode()
        + b"\xe9\n"
    )
    record_session("new", "aaaa-1", home="main", ledger_dir=tmp_path)
    fields = read_ledger("new", ledger_dir=tmp_path)["fields"]
    assert "aaaa-1@main" in fields["sessions"] and fields["renamed_from"] == "old"


@pytest.mark.skipif(os.name == "nt", reason="a whole path is no longer than that")
def test_a_page_with_a_name_as_long_as_a_file_may_have(tmp_path):
    name = "n" * 235
    update_ledger(name, state="working", ledger_dir=tmp_path)
    assert read_ledger(name, ledger_dir=tmp_path)["fields"]["state"] == "working"


def test_each_write_moves_its_own_text_into_place(tmp_path, monkeypatch):
    page, replace = tmp_path / "w.md", os.replace

    def another_write_first(src, dst):
        monkeypatch.setattr(os, "replace", replace)
        ledger._write(page, "theirs\n")
        assert page.read_text(encoding="utf-8") == "theirs\n"
        replace(src, dst)

    monkeypatch.setattr(os, "replace", another_write_first)
    ledger._write(page, "mine\n")
    assert page.read_text(encoding="utf-8") == "mine\n"
    assert [p.name for p in tmp_path.iterdir()] == ["w.md"]


def test_a_write_that_fails_leaves_the_page_and_nothing_else(tmp_path, monkeypatch):
    page = tmp_path / "w.md"
    ledger._write(page, "before\n")

    def fails(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fails)
    with pytest.raises(OSError, match="disk full"):
        ledger._write(page, "after\n")
    assert [p.name for p in tmp_path.iterdir()] == ["w.md"]
    assert page.read_text(encoding="utf-8") == "before\n"


def test_a_page_that_cannot_be_read_is_not_begun_again(tmp_path, monkeypatch):
    update_ledger("w", decisions=["ship on green"], ledger_dir=tmp_path)
    page = tmp_path / "w.md"
    before, read_text = page.read_bytes(), Path.read_text

    def refuses(self, *args, **kwargs):
        if self.name == "w.md":
            raise PermissionError(13, "in use", str(self))
        return read_text(self, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "read_text", refuses)
        with pytest.raises(PermissionError):
            update_ledger("w", state="working", ledger_dir=tmp_path)
    assert page.read_bytes() == before


@needs_a_lock
def test_a_writer_that_hangs_is_waited_for_and_not_for_ever(tmp_path):
    with locks.waited(tmp_path / ".lock") as mine:
        assert mine
        with locks.waited(tmp_path / ".lock", timeout=0.05) as again:
            assert not again
    with locks.waited(tmp_path / ".lock", timeout=0) as after:
        assert after


def test_where_the_lock_cannot_be_made_the_block_still_runs(tmp_path):
    (tmp_path / "a file").write_text("")
    with locks.waited(tmp_path / "a file" / ".lock") as mine:
        assert mine is (os.name == "nt")
