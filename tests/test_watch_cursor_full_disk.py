"""What `watch --once` leaves behind on a full disk (#788)."""

import errno
import json
import os

import pytest

from crowsnest import watch as _watch


def test_a_cursor_that_cannot_be_written_leaves_nothing_behind(tmp_path, monkeypatch):
    path = tmp_path / "w" / "cursor.json"
    _watch.write_cursor(path, {"at": 1})

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(_watch.json, "dump", full)
    with pytest.raises(OSError, match="No space"):
        _watch.write_cursor(path, {"at": 2})
    assert [p.name for p in path.parent.iterdir()] == ["cursor.json"]
    assert json.loads(path.read_text()) == {"at": 1}
