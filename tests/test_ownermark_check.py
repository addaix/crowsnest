"""``ownermark.check`` on its own: each reason it refuses, without a courier around it."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from crowsnest import ownermark

PRIVATE, PUBLIC = ownermark.new_key()
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
DOC = {"kind": "tell", "session": "s", "home": "", "text": "hi", "source": "claude-ai"}


def _signed(**kw) -> dict:
    return {**DOC, "mark": ownermark.sign(DOC, PRIVATE, now=NOW), **kw}


def test_a_good_mark_checks_and_carries_its_nonce():
    doc = _signed()
    got = ownermark.check(doc, PUBLIC, now=NOW)
    assert got and got.nonce == ownermark.nonce_of(doc["mark"])


@pytest.mark.parametrize("mark", [None, ""])
def test_no_mark_is_said_plainly(mark):
    assert ownermark.check({**DOC, "mark": mark}, PUBLIC, now=NOW).why == "no owner mark"


@pytest.mark.parametrize("mark", ["garbage", "2." + "x" * 40, 7])
def test_a_mark_of_another_shape_cannot_be_read(mark):
    got = ownermark.check({**DOC, "mark": mark}, PUBLIC, now=NOW)
    assert not got and "cannot read" in got.why


def test_a_mark_with_an_impossible_date_cannot_be_read():
    good = _signed()["mark"].split(".")
    good[1] = "20261399T250000Z"  # matches the shape, is not a time
    got = ownermark.check({**DOC, "mark": ".".join(good)}, PUBLIC, now=NOW)
    assert not got and "cannot read" in got.why


def test_a_mark_from_the_future_or_the_past_is_refused_with_its_nonce():
    mark = _signed()["mark"]
    future = ownermark.check({**DOC, "mark": mark}, PUBLIC, now=NOW - timedelta(hours=1))
    stale = ownermark.check(
        {**DOC, "mark": mark}, PUBLIC, now=NOW + ownermark.MAX_AGE + timedelta(seconds=1)
    )
    assert "future" in future.why and "too old" in stale.why
    assert future.nonce == stale.nonce == ownermark.nonce_of(mark)


def test_another_keys_signature_does_not_match_the_message():
    _, other_public = ownermark.new_key()
    got = ownermark.check(_signed(), other_public, now=NOW)
    assert not got and "does not match" in got.why


def test_a_changed_message_does_not_match_its_mark():
    got = ownermark.check(_signed(text="something else"), PUBLIC, now=NOW)
    assert not got and "does not match" in got.why


@pytest.mark.parametrize("key", ["not base64!", "AAAA", ""])
def test_an_unreadable_public_key_is_said_not_raised(key):
    got = ownermark.check(_signed(), key, now=NOW)
    assert not got and "cannot read" in got.why


def test_without_the_marks_extra_it_says_how_to_get_it(monkeypatch):
    doc = _signed()  # signing needs the package too: sign first

    def missing():
        raise ImportError("no cryptography")

    monkeypatch.setattr(ownermark, "_ed25519", missing)
    got = ownermark.check(doc, PUBLIC, now=NOW)
    assert not got and "crowsnest[marks]" in got.why


def test_the_time_defaults_to_now():
    mark = ownermark.sign(DOC, PRIVATE)
    assert ownermark.check({**DOC, "mark": mark}, PUBLIC)
