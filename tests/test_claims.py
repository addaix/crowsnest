"""The claim store (``claims.py``): one JSON file per session id, and the claim a session leaves."""

from __future__ import annotations

import pytest

from crowsnest import claims


def test_the_store_keeps_one_file_per_id_and_refuses_a_key_that_is_not_one(tmp_path):
    store = claims.ClaimStore(tmp_path / "claims")
    assert list(store) == [] and len(store) == 0  # no folder yet
    store["s1"] = {"state": "done"}
    store["s2"] = {"state": "done — x"}
    assert store["s1"] == {"state": "done"}
    assert list(store) == ["s1", "s2"] and len(store) == 2
    assert not list((tmp_path / "claims").glob("*.tmp"))  # written atomically
    del store["s1"]
    assert list(store) == ["s2"]
    for bad in ("../x", ".hidden", "a/b", "", 3):
        with pytest.raises(KeyError):
            store[bad]
        with pytest.raises(KeyError):
            store[bad] = {}
    with pytest.raises(KeyError):
        del store["missing"]
    (tmp_path / "claims" / "s3.json").write_text("{not json")
    with pytest.raises(KeyError):
        store["s3"]


def test_record_needs_a_session_id_and_stamps_the_claim(tmp_path):
    store = claims.ClaimStore(tmp_path)
    with pytest.raises(ValueError):
        claims.record({"name": "x"}, ledger="l.md", state="done", store=store)
    doc = claims.record(
        {"session_id": "s1", "name": "w"},
        ledger=tmp_path / "l.md",
        state="done",
        store=store,
    )
    assert store["s1"] == doc and doc["name"] == "w" and doc["at"].endswith("Z")
    again = claims.record(
        {"session_id": "s1"}, ledger="l", state="done", at="T", store=store
    )
    assert again["at"] == "T" and again["name"] == ""


def test_the_default_store_is_under_the_data_dir():
    from crowsnest.paths import data_dir

    assert claims.dflt_store().folder == data_dir() / "claims"
