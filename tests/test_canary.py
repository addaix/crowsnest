"""The canary stops at the first stage of the message path that fails, and pushes then."""

import subprocess

import pytest

from crowsnest import canary, guard, tools


def _run(lines, *, send=None, wait=30.0):
    lines = iter(lines)
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    return canary.run_canary(
        "sink",
        send=send or (lambda s, t: "i1\n"),
        status=lambda i: next(lines),
        word="w1",
        wait=wait,
        every=10.0,
        sleep=sleep,
        clock=lambda: now[0],
    )


@pytest.mark.parametrize(
    "lines, stage, ok",
    [
        (["queued: queued", "handed: delivered", "done: w1"], "done", True),
        (["done: something else"], "answer", False),
        (["handed: waiting for your yes: open the page"], "held", False),
        (["failed: refused by the courier's screen"], "failed", False),
        (["queued: queued"] * 10, "delivery", False),
        (["handed: delivered to sink; no answer yet"] * 10, "answer", False),
    ],
)
def test_each_stage(lines, stage, ok):
    got = _run(lines)
    assert (got["stage"], got["ok"], got["intent"]) == (stage, ok, "i1")


def test_a_refused_send_is_the_send_stage():
    def send(session, text):
        raise RuntimeError("refused: over the per-hour limit")

    got = _run([], send=send)
    assert got["stage"] == "send" and "per-hour" in got["detail"]


def test_the_message_asks_only_for_the_word():
    sent = []
    _run(["done: w1"], send=lambda s, t: sent.append((s, t)) or "i1")
    assert sent == [("sink", canary.canary_text("w1"))]


def test_the_gate_gets_one_quoted_line_over_ssh():
    calls = []

    def fake(argv, **kw):
        calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, 0, "i9\n", "")

    send, status = canary.gate_runner(host="box", profile="claude-ai-x", run=fake)
    assert send("sink", "it's one line; $HOME stays text") == "i9"
    remote = calls[0][0][-1]
    assert calls[0][0][:2] == ["ssh", "-o"] and calls[0][0][-2] == "box"
    assert remote.startswith(
        "hatchway gate --agent canary --profile claude-ai-x --request "
    )
    assert "'\"'\"'" in remote  # the text's quote survives two shells
    status("i9")
    assert calls[1][0][-1].endswith("'crowsnest intent status i9'")


def test_a_failure_is_pushed_and_a_pass_is_not(monkeypatch):
    pushed = []
    monkeypatch.setattr(
        guard, "notify", lambda url, title, body, **kw: pushed.append(title) or True
    )
    monkeypatch.setattr(canary, "DFLT_WAIT", 0.0)
    fail = (lambda s, t: "i1", lambda i: "queued: queued")
    got = tools.canary("sink", profile="p", notify="https://ntfy.example/t", runner=fail)
    assert (
        got["stage"] == "delivery"
        and got["pushed"]
        and pushed == ["Canary failed: delivery"]
    )

    def ok_status(intent):
        return "done: " + ok_status.word

    def ok_send(session, text):
        ok_status.word = text.split("single word ")[1].split()[0]
        return "i2"

    got = tools.canary(
        "sink", profile="p", notify="https://ntfy.example/t", runner=(ok_send, ok_status)
    )
    assert got["ok"] and not got["pushed"] and len(pushed) == 1


def test_a_used_up_limit_is_busy_and_never_pushed(monkeypatch):
    pushed = []
    monkeypatch.setattr(guard, "notify", lambda *a, **kw: pushed.append(a) or True)

    def send(session, text):
        raise RuntimeError(
            "crowsnest: claude-ai already queued 6 intents in the last hour"
        )

    got = tools.canary(
        "sink", profile="p", notify="https://ntfy.example/t", runner=(send, None)
    )
    assert got["stage"] == "busy" and not got["ok"] and pushed == []
