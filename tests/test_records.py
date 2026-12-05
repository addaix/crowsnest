"""crowsnest's items as records for a retrieval index (:mod:`crowsnest.records`)."""

from __future__ import annotations

import json

from crowsnest import courier, intents
from crowsnest.records import METADATA_KEYS, item_link, records

PAGE = "https://example.com/crowsnest/"
DOC = {
    "nodes": [
        {
            "id": "session:0a1b2c3d-1111",
            "type": "session",
            "data": {
                "label": "parser",
                "group": "needs_you",
                "ask": "keep the old grammar?",
                "project": "toolkit",
                "said_at": "2026-01-01T11:00:00Z",
            },
        },
        {"id": "repo:acme/toolkit", "type": "repo", "data": {"label": "toolkit"}},
    ]
}


def _store(tmp_path):
    """A store as the courier leaves it: one message waiting, one declined."""
    folder = tmp_path / "intents"
    folder.mkdir(parents=True)
    waiting = {
        "kind": "tell",
        "session": "parser",
        "text": "Rebase the branch.",
        "source": "voice",
        "at": "2026-01-01T11:13:00Z",
        "status": "handed",
        "delivery": "approval",
        "approval": {
            "state": "pending",
            "asked_at": "2026-01-01T11:14:00Z",
            "expires_at": "2026-01-01T23:14:00Z",
        },
    }
    settled = {
        **waiting,
        "text": "An older one.",
        "status": "failed",
        "delivery": "declined",
        "approval": {
            "state": "declined",
            "asked_at": "2026-01-01T09:00:00Z",
            "decided_at": "2026-01-01T09:05:00Z",
        },
    }
    plain = {"kind": "tell", "session": "x", "text": "no approval here", "status": "done"}
    for name, doc in (
        ("20260101T111300Z-3f9a1c2e", waiting),
        ("20260101T090000Z-aaaa1111", settled),
        ("20260101T080000Z-bbbb2222", plain),
    ):
        (folder / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
    return tmp_path


def test_every_record_has_the_same_fields_and_its_own_link():
    rows = list(records(page=PAGE, doc=DOC, approvals=[]))
    assert [r["kind"] for r in rows] == ["ask"]  # a repository is not an item of ours
    (row,) = rows
    assert set(row) == {"id", "text", *METADATA_KEYS}
    assert row["link"] == PAGE + "#sel=session%3A0a1b2c3d-1111"
    assert row["short_id"] == "0a1b2c3d" and row["text"].splitlines()[0] == "parser"
    # without the page's address there is no link, and nothing is composed in its place
    assert [r["link"] for r in records(page="", doc=DOC, approvals=[])] == [""]


def test_an_approval_is_found_after_it_was_settled_and_held_lists_only_what_waits(
    tmp_path, monkeypatch
):
    store = _store(tmp_path)
    assert [r["id"] for r in intents.held(store=store)] == ["20260101T111300Z-3f9a1c2e"]
    assert set(intents.held(store=store)[0]) == set(intents.HELD_FIELDS)
    both = intents.approvals(store=store, page=PAGE)
    assert [(r["state"], r["delivery"]) for r in both] == [
        ("declined", "declined"),
        ("pending", "approval"),
    ]
    # the export reads the courier's own copy of the store on this machine
    monkeypatch.setattr(courier, "dflt_mirror", lambda: store)
    rows = [r for r in records(page=PAGE, doc={"nodes": []})]
    assert [(r["kind"], r["state"], r["short_id"]) for r in rows] == [
        ("approval", "declined", "aaaa"),
        ("approval", "pending", "3f9a"),
    ]
    assert rows[1]["link"] == PAGE + "#approvals/20260101T111300Z-3f9a1c2e"
    assert rows[1]["link"] == item_link(PAGE, "approval", rows[1]["id"])
    assert (
        "Rebase the branch." in rows[1]["text"]
        and rows[1]["title"] == "Message to parser"
    )
    # a machine that keeps no copy of the store has no approvals to export, and says nothing
    monkeypatch.setattr(courier, "dflt_mirror", lambda: tmp_path / "nowhere")
    assert list(records(page=PAGE, doc={"nodes": []})) == []
