"""A mark names the courier it is for (#510): with ``[courier]
mark_destination`` set, a courier takes only marks made for that name, so a mark made
for one courier cannot be replayed into another that holds the same public key.

Off by default: with no destination, a courier checks marks exactly as before, and a
mark made with no destination has the bytes it always had.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

import pytest
from test_courier import (  # noqa: F401  (the fixtures are used by name)
    NOW,
    _accepting_home,
    events,
    fake_live,
    fake_recap,
    put,
    read,
    remote,
)

pytest.importorskip("cryptography")

from test_owner_mark import (
    KEYED,
    PRIVATE,
    PUBLIC,
    _cli,
    _doc,
    _not_the_owners,
    _tick,
    _to_fixer_as_owner,
)

from crowsnest import intents, ownermark

MAC = {**KEYED, "mark_destination": "mac"}


def _for(dest, **fields):
    doc = _doc(**fields)
    return {**doc, "mark": ownermark.sign(doc, PRIVATE, now=NOW, dest=dest)}


# --- the core: what a mark is for -----------------------------------------------------


def test_a_mark_for_this_courier_is_the_owners(remote, tmp_path):
    put(remote, "intents", "m1", _for("mac"))
    assert len(_to_fixer_as_owner(_tick(remote, tmp_path, options=MAC))) == 1


def test_a_mark_made_for_another_courier_is_not_the_owners_here(remote, tmp_path):
    """The replay #25 names: a mark made for one courier, copied into another's store."""
    put(remote, "intents", "m1", _for("iq"))
    delivered = _tick(remote, tmp_path, options=MAC)
    _not_the_owners(remote, tmp_path, delivered, "m1", "does not match")


def test_a_mark_that_names_no_destination_is_refused_by_a_courier_that_has_one(
    remote, tmp_path
):
    put(remote, "intents", "m1", _for(""))
    delivered = _tick(remote, tmp_path, options=MAC)
    _not_the_owners(remote, tmp_path, delivered, "m1", "names no destination")


def test_a_courier_with_no_destination_refuses_a_mark_made_for_one(remote, tmp_path):
    """Fails closed: a signer that names a courier this one is not is never taken."""
    put(remote, "intents", "m1", _for("mac"))
    delivered = _tick(remote, tmp_path)
    _not_the_owners(remote, tmp_path, delivered, "m1", "does not match")


def test_with_no_destination_a_mark_is_the_bytes_it_always_was():
    doc = _doc()
    assert ownermark.payload(doc, at="t", nonce="n") == ownermark.payload(
        doc, at="t", nonce="n", dest=""
    )
    assert b'"dest"' not in ownermark.payload(doc, at="t", nonce="n")
    assert b'"dest":"mac"' in ownermark.payload(doc, at="t", nonce="n", dest="mac")


def test_check_names_the_destination_it_checks_for():
    doc = _for("mac")
    assert ownermark.check(doc, PUBLIC, now=NOW, dest="mac")
    assert not ownermark.check(doc, PUBLIC, now=NOW, dest="iq")
    assert not ownermark.check(doc, PUBLIC, now=NOW)
    plain = _for("")
    assert ownermark.check(plain, PUBLIC, now=NOW)
    assert (
        "names no destination" in ownermark.check(plain, PUBLIC, now=NOW, dest="mac").why
    )


@pytest.mark.parametrize("bad", ["Mac", "a b", "x" * 65, "-x", "a\nb", "mac\n"])
def test_a_destination_is_a_plain_name(bad):
    with pytest.raises(ValueError, match="destination"):
        ownermark.sign(_doc(), PRIVATE, dest=bad)


# --- the writers: intents.mark and the command line -------------------------------------


def test_intents_mark_and_the_cli_sign_for_a_destination(
    remote, tmp_path, monkeypatch, capsys
):
    made = intents.mark(
        "tell",
        "fixer",
        "work on issue 12",
        source="claude-ai",
        private=PRIVATE,
        dest="mac",
    )
    assert ownermark.check({**_doc(), "mark": made}, PUBLIC, dest="mac")
    key = tmp_path / "k"
    key.write_text(PRIVATE + "\n")
    key.chmod(0o600)
    _cli(
        monkeypatch,
        "intent",
        "mark",
        "tell",
        "fixer",
        "--source",
        "claude-ai",
        "--key-file",
        str(key),
        "--dest",
        "mac",
        stdin="work on issue 12",
    )
    printed = capsys.readouterr().out.strip().splitlines()[-1]
    assert ownermark.check({**_doc(), "mark": printed}, PUBLIC, dest="mac")
    assert not ownermark.check({**_doc(), "mark": printed}, PUBLIC)


# --- the page's approvals carry the same destination ------------------------------------


def test_the_page_server_signs_its_approve_for_the_destination(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from crowsnest.page_server import mk_app

    (tmp_path / "db" / "intents").mkdir(parents=True)
    body = {"kind": "approve", "of": "v1", "session": "fixer", "home": "", "text": "hi"}
    app = mk_app(
        root=tmp_path, store=tmp_path / "db", page_key=PRIVATE, mark_destination="mac"
    )
    client = TestClient(app)
    posted = client.post("/docs/intents", json=body)
    stored = client.get(f"/docs/intents/{posted.json()['id']}").json()["data"]
    assert ownermark.check(stored, PUBLIC, dest="mac")
    assert not ownermark.check(stored, PUBLIC)
    monkeypatch.setenv("CROWSNEST_MARK_DEST", "mac")
    client = TestClient(mk_app(root=tmp_path, store=tmp_path / "db", page_key=PRIVATE))
    posted = client.post("/docs/intents", json=body)
    stored = client.get(f"/docs/intents/{posted.json()['id']}").json()["data"]
    assert ownermark.check(stored, PUBLIC, dest="mac")


# --- the courier checks the page's approvals for its destination ------------------------


def _approve_for(remote, dest):
    doc = {
        "kind": "approve",
        "of": "v1",
        "session": "fixer",
        "home": "",
        "text": "ship it",
        "status": "queued",
        "source": "console",
    }
    put(
        remote,
        "intents",
        "tap1",
        {**doc, "mark": ownermark.sign(doc, PRIVATE, now=NOW, dest=dest)},
    )


def _held(remote, tmp_path, **options):
    from test_courier import _board, _session, _tell, run

    _tell(remote, "v1", source="claude-ai", text="ship it")
    find, _delivered, deliver = _board({"fixer": _session("fixer")})
    run(remote, tmp_path, find=find, deliver=deliver, **options)
    assert read(remote, "intents", "v1")["delivery"] == "approval"

    def tick(**more):
        find, delivered, deliver = _board({"fixer": _session("fixer")})
        run(remote, tmp_path, find=find, deliver=deliver, **{**options, **more})
        return delivered

    return tick


PAGE = {"approve_sources": ("claude-ai",), "page_key": PUBLIC, "mark_destination": "mac"}


def test_the_pages_approve_for_this_courier_sends_the_held_message(remote, tmp_path):
    tick = _held(remote, tmp_path, **PAGE)
    _approve_for(remote, "mac")
    assert len(tick()) == 1


@pytest.mark.parametrize("dest", ["iq", ""])
def test_the_pages_approve_for_another_courier_or_none_is_refused(remote, tmp_path, dest):
    tick = _held(remote, tmp_path, **PAGE)
    _approve_for(remote, dest)
    assert tick() == []
    got = read(remote, "intents", "tap1")
    assert got["status"] == "failed" and "not the page's own approval" in got["answer"]
    assert read(remote, "intents", "v1")["delivery"] == "approval"  # still held


def test_an_approval_taken_before_the_switch_is_asked_again_after_it(remote, tmp_path):
    """The send-time check (an approval is re-proven every tick) uses the destination too:
    an approve that proved the hold for a courier with no name proves nothing for "mac"."""
    tick = _held(remote, tmp_path, **PAGE)
    _approve_for(remote, "")
    from test_courier import _board, _session, run

    # approved with no destination while the session waits on its person, so the message waits (#561)
    find, delivered, deliver = _board({"fixer": _session("fixer", status="waiting")})
    run(remote, tmp_path, find=find, deliver=deliver, **{**PAGE, "mark_destination": ""})
    assert delivered == []
    # the courier gets its name: the waiting approval no longer proves the hold
    assert tick() == []


# --- the switch ----------------------------------------------------------------------


def test_the_config_reads_and_checks_the_destination(tmp_path):
    from crowsnest.config import courier_settings

    config = tmp_path / "c.toml"
    base = f'[courier]\nremote = "{tmp_path.as_posix()}"\n'
    config.write_text(base)
    assert courier_settings(path=config).mark_destination == ""
    config.write_text(base + 'mark_destination = "mac"\n')
    assert courier_settings(path=config).mark_destination == "mac"
    config.write_text(base + 'mark_destination = "Not A Name"\n')
    with pytest.raises(ValueError, match="mark_destination"):
        courier_settings(path=config)
