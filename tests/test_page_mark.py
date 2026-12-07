"""The page's mark on an approve (#494): a held message goes out under the owner's note only
when the approve was made by the page server, which holds the key; a document any local
process wrote into the store, even one that says ``source: console``, is not the page's.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

import pytest
from test_courier import (  # noqa: F401  (the fixtures are used by name)
    NOW,
    _accepting_home,
    fake_live,
    fake_recap,
    _board,
    _session,
    _tell,
    put,
    read,
    remote,
    run,
)

pytest.importorskip("cryptography")

from crowsnest import courier, ownermark

PRIVATE, PUBLIC = ownermark.new_key()
OTHER_PRIVATE, _ = ownermark.new_key()
HELD = {"approve_sources": ("claude-ai",), "page_key": PUBLIC}


def _hold(remote, tmp_path):
    _tell(remote, "v1", source="claude-ai", text="ship it")
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    run(remote, tmp_path, find=find, deliver=deliver, **HELD)
    assert read(remote, "intents", "v1")["delivery"] == "approval"


def _approve(remote, doc_id, *, key=None, **fields):
    doc = {
        "kind": "approve",
        "of": "v1",
        "session": "fixer",
        "home": "",
        "text": "ship it",
        "status": "queued",
        "source": "console",
        **fields,
    }
    if key:
        doc["mark"] = ownermark.sign(doc, key, now=NOW)
    put(remote, "intents", doc_id, doc)


def _tick(remote, tmp_path, **options):
    find, delivered, deliver = _board({"fixer": _session("fixer")})
    run(remote, tmp_path, find=find, deliver=deliver, **{**HELD, **options})
    return delivered


def test_an_unsigned_approve_does_not_send_a_held_message(remote, tmp_path):
    _hold(remote, tmp_path)
    _approve(remote, "tap1")  # any local process can write this
    sent = _tick(remote, tmp_path)
    assert sent == []
    got = read(remote, "intents", "tap1")
    assert got["status"] == "failed" and "not the page's own approval" in got["answer"]
    assert read(remote, "intents", "v1")["delivery"] == "approval"  # still held


def test_an_approve_signed_by_another_key_is_refused(remote, tmp_path):
    _hold(remote, tmp_path)
    _approve(remote, "tap1", key=OTHER_PRIVATE)
    assert _tick(remote, tmp_path) == []
    assert read(remote, "intents", "tap1")["status"] == "failed"


def test_the_pages_signed_approve_sends_the_message_under_the_approved_note(
    remote, tmp_path
):
    _hold(remote, tmp_path)
    _approve(remote, "tap1", key=PRIVATE)
    sent = _tick(remote, tmp_path)
    assert len(sent) == 1 and courier.APPROVED_NOTE.split(":")[0] in sent[0][1]


def test_a_mark_does_not_carry_to_another_intent_or_text(remote, tmp_path):
    _hold(remote, tmp_path)
    doc = {
        "kind": "approve",
        "of": "v2",
        "session": "fixer",
        "home": "",
        "text": "ship it",
    }
    other = {**doc, "source": "console", "status": "queued"}
    other["mark"] = ownermark.sign({**doc, "source": "console"}, PRIVATE, now=NOW)
    put(remote, "intents", "tap1", {**other, "of": "v1"})  # signed for v2, aimed at v1
    assert _tick(remote, tmp_path) == []
    assert read(remote, "intents", "tap1")["status"] == "failed"


def test_a_copied_approve_is_a_replay_and_never_approves_later(remote, tmp_path):
    """Review of #494: the nonce is spent when the mark first checks, even when the tap
    failed, so a copy cannot undo a later decline."""
    _hold(remote, tmp_path)
    _approve(remote, "tap1", key=PRIVATE, text="not the held text")  # fails: text differs
    assert _tick(remote, tmp_path) == []
    first = read(remote, "intents", "tap1")
    assert first["status"] == "failed" and "text shown" in first["answer"]
    put(remote, "intents", "tap2", {**first, "status": "queued", "answer": ""})
    assert _tick(remote, tmp_path) == []
    again = read(remote, "intents", "tap2")
    assert again["status"] == "failed" and "already used" in again["answer"]


def test_without_a_page_key_an_approve_is_taken_as_before(remote, tmp_path):
    _hold(remote, tmp_path)
    _approve(remote, "tap1")
    sent = _tick(remote, tmp_path, page_key="")
    assert len(sent) == 1


def test_a_decline_needs_no_mark_since_it_only_stops(remote, tmp_path):
    _hold(remote, tmp_path)
    _approve(remote, "tap1", kind="decline")
    assert _tick(remote, tmp_path) == []
    assert read(remote, "intents", "v1")["approval"]["state"] == "declined"


def test_the_config_checks_the_page_key(tmp_path):
    from crowsnest.config import courier_settings

    config = tmp_path / "c.toml"
    config.write_text(
        f'[courier]\nremote = "{tmp_path.as_posix()}"\npage_key = "{PUBLIC}"\n'
    )
    assert courier_settings(path=config).page_key == PUBLIC
    config.write_text(f'[courier]\nremote = "{tmp_path.as_posix()}"\npage_key = "nope"\n')
    with pytest.raises(ValueError, match="page_key"):
        courier_settings(path=config)


def test_the_page_server_signs_an_approve_and_only_an_approve(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from crowsnest.page_server import mk_app

    (tmp_path / "db" / "intents").mkdir(parents=True)
    app = mk_app(root=tmp_path, store=tmp_path / "db", page_key=PRIVATE)
    client = TestClient(app)
    body = {"kind": "approve", "of": "v1", "session": "fixer", "home": "", "text": "hi"}
    posted = client.post("/docs/intents", json={**body, "mark": "forged"})
    assert posted.status_code == 200
    stored = client.get(f"/docs/intents/{posted.json()['id']}").json()["data"]
    assert stored["source"] == "console"
    assert ownermark.check(stored, PUBLIC).why == ""
    other = client.post("/docs/intents", json={"kind": "decline", "of": "v1"})
    got = client.get(f"/docs/intents/{other.json()['id']}").json()["data"]
    assert "mark" not in got
    # no key, nothing signed
    plain = TestClient(mk_app(root=tmp_path, store=tmp_path / "db"))
    posted = plain.post("/docs/intents", json=body)
    assert "mark" not in plain.get(f"/docs/intents/{posted.json()['id']}").json()["data"]
