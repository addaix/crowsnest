"""The push when a session waits for its person: off by default, once per wait, no request in it."""

import contextlib
import dataclasses
import sys

import pytest
from fixtures import alive, demo_home, hook_payload, registry_record, write_registry

from crowsnest import guard, hook, registry, waitpush
from crowsnest.registry import LiveSession

NOW = 1_800_000_000.0


@pytest.fixture(autouse=True)
def beaconry_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BEACONRY_HOME", str(tmp_path / "beaconry"))


@pytest.fixture(params=["with beaconry", "without"])
def either(request, monkeypatch):
    """The rules hold whether or not the `beacon` extra is installed."""
    if request.param == "without":
        monkeypatch.setitem(sys.modules, "beaconry", None)
    else:
        pytest.importorskip("beaconry")


def waiting(since=NOW - 10, **changes):
    s = LiveSession(
        1,
        "s-1",
        "my fixer",
        "/w/demo",
        "",
        "waiting",
        "",
        since,
        0,
        False,
        "",
        "",
        name_source="user",
    )
    return dataclasses.replace(s, **changes)


class Phone:
    def __init__(self, works=True):
        self.got, self.works = [], works

    def __call__(self, title, body, link):
        self.got.append((title, body, link))
        return self.works


def push(phone, tmp_path, session, kind="permission_prompt", now=NOW):
    return waitpush.push_wait(
        session, kind, push=phone, folder=tmp_path / "waits", now=now
    )


def test_one_push_per_wait(tmp_path, either):
    phone = Phone()
    first = waiting(bridge_session_id="session_01")
    assert push(phone, tmp_path, first) == "pushed"
    assert phone.got == [
        ("my fixer waits for you", "It needs a permission.", first.session_url)
    ]
    assert push(phone, tmp_path, first, "agent_needs_input", NOW + 9000) == "told"
    later = waiting(since=NOW + 60)
    assert push(phone, tmp_path, later, "elicitation_dialog", NOW + 70) == "pushed"
    assert phone.got[1][1] == "It needs an answer."
    assert push(phone, tmp_path, waiting(session_id="s-2")) == "pushed"
    assert len(list((tmp_path / "waits").iterdir())) == 2  # one mark per session


def test_a_failed_push_is_tried_again(tmp_path, either):
    phone = Phone(works=False)
    assert push(phone, tmp_path, waiting()) == "failed"
    phone.works = True
    assert push(phone, tmp_path, waiting()) == "pushed"
    assert len(phone.got) == 2

    def broken(*_):
        raise OSError("no network")

    with contextlib.suppress(OSError):
        push(broken, tmp_path, waiting(session_id="s-2"))
    assert push(phone, tmp_path, waiting(session_id="s-2")) == "pushed"


def test_a_wait_the_registry_does_not_date_is_pushed_once_in_a_while(tmp_path):
    phone, undated = Phone(), waiting(status="busy")
    assert push(phone, tmp_path, undated) == "pushed"
    assert push(phone, tmp_path, undated, now=NOW + waitpush.UNDATED_S - 1) == "told"
    assert push(phone, tmp_path, undated, now=NOW + waitpush.UNDATED_S + 1) == "pushed"
    # the record caught up: still the wait that was pushed
    assert push(phone, tmp_path, waiting(since=NOW + 1700), now=NOW + 1900) == "told"


def test_a_mark_left_by_a_session_long_gone_goes(tmp_path):
    push(Phone(), tmp_path, waiting(session_id="gone"))
    later = NOW + waitpush.KEEP_S + 1
    push(Phone(), tmp_path, waiting(since=later - 5), now=later)
    assert [m.name.split(".")[0] for m in (tmp_path / "waits").iterdir()] == ["s-1"]


def test_two_hooks_at_once_make_one_mark(tmp_path, monkeypatch):
    """The second one listed the folder before the first one's mark was there."""
    folder = tmp_path / "waits"
    monkeypatch.setattr(type(folder), "iterdir", lambda self: iter(()))
    assert waitpush._mark(folder, "s-1", NOW - 10, NOW) is not None
    assert waitpush._mark(folder, "s-1", NOW - 10, NOW) is None


@pytest.mark.parametrize("kind", sorted(waitpush.WAITS))
def test_every_kind_of_wait_the_hooks_reference_names_is_pushed(tmp_path, kind):
    named = {
        "permission_prompt",
        "elicitation_dialog",
        "elicitation_url_dialog",
        "agent_needs_input",
    }
    assert set(waitpush.WAITS) == named
    assert push(Phone(), tmp_path, waiting(), kind) == "pushed"


@pytest.mark.parametrize(
    ("source", "said"),
    [
        ("user", "my fixer"),
        ("derived", "my fixer"),
        ("auto", "demo s-1"),
        ("collision", "demo s-1"),
        ("hook", "demo s-1"),
        ("peer", "demo s-1"),
        ("", "demo s-1"),
    ],
)
def test_a_title_made_from_the_conversation_never_leaves(tmp_path, source, said):
    phone = Phone()
    push(phone, tmp_path, waiting(name_source=source))
    assert phone.got[0][0] == f"{said} waits for you"


@pytest.mark.parametrize("kind", ["idle_prompt", "auth_success", "agent_completed", ""])
def test_a_notification_that_is_no_wait_pushes_nothing(tmp_path, kind):
    phone = Phone()
    assert push(phone, tmp_path, waiting(), kind) == "" and not phone.got
    assert not (tmp_path / "waits").exists()


def test_beaconry_keeps_the_history_and_a_silence(tmp_path):
    beaconry = pytest.importorskip("beaconry")
    phone = Phone()
    push(phone, tmp_path, waiting())
    [notice] = beaconry.History().search(source=waitpush.SOURCE)
    assert notice.title == "my fixer waits for you" and notice.delivery["ok"]
    beaconry.silence(waitpush.SOURCE, "my-fixer", for_="4h", reason="here", by="me")
    assert push(phone, tmp_path, waiting(since=NOW + 1), now=NOW + 2) == "silenced"
    assert push(phone, tmp_path, waiting(name="other", session_id="s-2")) == "pushed"
    assert len(phone.got) == 2


def test_a_beaconry_that_fails_does_not_stop_the_push(tmp_path, monkeypatch):
    beaconry = pytest.importorskip("beaconry")
    monkeypatch.setattr(beaconry, "silences", lambda *a, **k: 1 / 0)
    phone = Phone()
    assert push(phone, tmp_path, waiting()) == "pushed" and len(phone.got) == 1


def test_a_beaconry_that_fails_after_the_push_does_not_push_twice(tmp_path, monkeypatch):
    beaconry = pytest.importorskip("beaconry")

    def notify(notice, *, send):
        send(notice)
        raise OSError("the history cannot be written")

    monkeypatch.setattr(beaconry, "notify", notify)
    phone = Phone()
    assert push(phone, tmp_path, waiting()) == "pushed" and len(phone.got) == 1


# The hook


@pytest.fixture
def asked(tmp_path, monkeypatch):
    """Run the notification hook of a waiting session under a config; what was pushed."""
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(
        hook, "live_sessions", lambda **kw: registry.live_sessions(is_alive=alive, **kw)
    )
    sent = []

    def notify(url, title, body, **kw):
        sent.append((url, title, body, kw))
        return run.relay()

    monkeypatch.setattr(guard, "notify", notify)
    home = demo_home(tmp_path)

    def run(config, session="s3", kind="permission_prompt"):
        file = tmp_path / "config.toml"
        file.write_text(config, encoding="utf-8")
        payload = hook_payload(
            "Notification",
            session=session,
            message="run `secret`?",
            notification_type=kind,
        )
        return hook.handle("notification", payload, home=home, config=file), sent

    run.home, run.relay = home, lambda: True
    return run


GUARD = '[guard]\nnotify = "https://ntfy.example/g"\n'
ON = "[wait_push]\nenabled = true\n"


def test_the_hook_pushes_nothing_by_default(asked, tmp_path):
    for config in ("", GUARD, '[wait_push]\nnotify = "https://ntfy.example/w"\n'):
        done, sent = asked(config)
        assert done["ok"] and done["wait_push"] == "" and not sent
    assert not (tmp_path / "data" / "waits").exists()


def test_the_hook_pushes_a_wait_once_and_never_the_request(asked):
    done, sent = asked(GUARD + ON)
    assert done["wait_push"] == "pushed"
    [(url, title, body, more)] = sent
    assert (url, title, body) == (
        "https://ntfy.example/g", "shipper waits for you", "It needs a permission.",
    )  # fmt: skip
    assert "secret" not in repr(sent) and more["priority"] == "high"
    assert asked(GUARD + ON)[0]["wait_push"] == "told" and len(sent) == 1
    write_registry(
        asked.home,
        registry_record(
            103, "s3", name="shipper", status="waiting", status_at_ms=9_000_000_000_000
        ),
    )
    assert (
        asked(GUARD + ON + 'notify = "https://ntfy.example/w"\n')[0]["wait_push"]
        == "pushed"
    )
    assert sent[1][0] == "https://ntfy.example/w"


@pytest.mark.parametrize(
    ("config", "session"),
    [
        (ON, "s3"),
        (GUARD + ON, "unknown"),
        ("[wait_push]\nenabled = 1\n", "s3"),
        ("][", "s3"),
    ],
)
def test_the_hook_records_its_event_whatever_becomes_of_the_push(
    asked, tmp_path, config, session
):
    done, sent = asked(config, session=session)
    assert done["ok"] and done["wait_push"] == "failed" and not sent
    assert "wait push" in (tmp_path / "data" / "hook.log").read_text(encoding="utf-8")


def test_a_push_that_fails_is_in_the_hooks_log_and_nothing_is_printed(
    asked, tmp_path, capsys
):
    def down():
        print("beaconry: could not record it", file=sys.stderr)
        return False

    asked.relay = down
    assert asked(GUARD + ON)[0]["wait_push"] == "failed"
    log = (tmp_path / "data" / "hook.log").read_text(encoding="utf-8")
    assert "the push failed" in log and "could not record it" in log
    assert capsys.readouterr() == ("", "")


def test_the_push_opens_the_session_that_waits(asked):
    record = registry_record(103, "s3", name="shipper", status="waiting")
    write_registry(asked.home, {**record, "bridgeSessionId": "session_01X"})
    [(_, title, _, more)] = asked(GUARD + ON)[1]
    assert more["click"].endswith("/session_01X") and title == "shipper waits for you"


def test_a_name_outside_ascii_still_makes_a_header(monkeypatch):
    """The plain post (a notify URL with a query) carries the title in a header."""
    import urllib.request
    from email.header import decode_header, make_header

    sent = []
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, **kw: sent.append(req) or contextlib.nullcontext(),
    )
    given = {"timeout": 1, "click": "", "priority": "", "actions": ""}
    for title in ("déploy → 🚀 waits for you", "fixer waits for you"):
        guard._post_ntfy("https://ntfy.example/t?auth=x", title, "It needs.", **given)
        header = sent[-1].get_header("Title")
        assert header.isascii() and "\n" not in header
        assert str(make_header(decode_header(header))) == title
    assert header == "fixer waits for you"
