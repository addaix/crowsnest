"""A connector's message, end to end through every stage crowsnest owns (#137, #175).

claude.ai's Bosun runs ``crowsnest intent put tell <session> --source claude-ai`` through a
confined gate; the courier holds it and announces it; the page draws the card first and,
on Approve, writes the document its own script writes; the next tick delivers it; the
session answers with the line it was given; the status the connector reads says so. Each
stage is the real code: only the network (a store in a directory), the push service and
the session's inbox are stand-ins. The one step no test can take is the owner's tap on
the live page; ``test_the_page_writes_exactly_the_approve_this_test_writes`` keeps this
test's approve document in step with the page's script, so the two cannot drift apart.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

import io
import json
import re

from test_courier import (  # noqa: F401  (fixtures used by name)
    NOW,
    _accepting_home,
    _board,
    _session,
    read,
    remote,
    run,
)

from crowsnest import courier, intents
from crowsnest.__main__ import main
from crowsnest.report import CONSOLE_SCRIPT, render_report

PAGE = "https://example.com/crowsnest/all/#approvals"


def _the_pages_approve(doc_id: str, held: dict) -> dict:
    """The approve document the page's Approve button writes for ``held``."""
    return {
        "kind": "approve",
        "of": doc_id,
        "session": held.get("session") or "",
        "home": held.get("home") or "",
        "text": held.get("text") or "",
        "at": "2026-02-01T12:00:30.000Z",
        "status": "queued",
        "source": "console",
    }


def test_the_page_writes_exactly_the_approve_this_test_writes():
    card = CONSOLE_SCRIPT[CONSOLE_SCRIPT.index("function paintApproval") :]
    card = card[: card.index("function landApprovals")]
    written = re.search(r"intents\.add\(\{(.*?)\}\)", card, re.DOTALL).group(1)
    # each property, whether written "name: value" or as the shorthand "name"
    fields = set(re.findall(r"(?:^|,)\s*([a-z]+)\s*(?=[:,]|$)", written.strip()))
    assert fields == {"kind", "of", "session", "home", "text", "at", "status", "source"}
    assert set(_the_pages_approve("x", {})) == fields
    assert 'source: "console"' in written and 'status: "queued"' in written


def test_a_bosun_message_is_held_shown_approved_delivered_and_answered(
    remote, tmp_path, monkeypatch, capsys
):
    # 1. claude.ai -> Bosun -> the gate's argv (the text on stdin, the source pinned)
    monkeypatch.setattr("sys.stdin", io.StringIO("reply with the single word ok"))
    main(
        [
            "intent", "put", "tell", "lookout", "--store", str(remote),
            "--source", "claude-ai", "--max-per-hour", "6", "--approve-url", PAGE,
        ]
    )  # fmt: skip
    intent, link_line, budget = capsys.readouterr().out.strip().splitlines()
    assert budget.startswith("Budget: ")  # tw_platform#742
    assert f"{PAGE}/{intent}" in link_line  # what Bosun gives the owner at once

    # 2. the courier holds it and pushes once, with the link to its card
    pushes = []
    find, inbox, deliver = _board(
        {"cn-mac": _session("cn-mac", socket_path="/cn-mac.sock")}
    )
    options = {
        "find": find,
        "deliver": deliver,
        "watcher": ("cn-mac",),
        "approve_sources": ("claude-ai",),
        "approve_url": PAGE,
    }
    run(
        remote,
        tmp_path,
        announce=lambda t, b, **k: pushes.append((t, k.get("link"))) or True,
        **options,
    )
    held = read(remote, "intents", intent)
    assert held["delivery"] == "approval" and held["approval"]["state"] == "pending"
    assert pushes == [(courier.APPROVAL_TITLE, f"{PAGE}/{intent}")]
    assert inbox == []  # no session hears of it before the tap
    status = intents.status(intent, store=remote)
    assert status["status"] == "handed" and f"{PAGE}/{intent}" in status["answer"]
    assert [r["id"] for r in intents.held(store=remote)] == [intent]

    # 3. the page: the held messages come before everything else in it, and the card
    #    the script draws reads exactly these fields of the stored document
    page = render_report({"sessions": []}, interactive=True, made_at=NOW)
    assert page.index('id="approvals"') < page.index('id="console-log"')
    for field in (
        'd.delivery === "approval"',
        'd.approval.state === "pending"',
        "d.text",
    ):
        assert field in CONSOLE_SCRIPT

    # 4. the owner taps Approve: the page writes its approve document
    (remote / "intents" / "tap1.json").write_text(
        json.dumps(_the_pages_approve(intent, held)), encoding="utf-8"
    )
    run(remote, tmp_path, **options)
    sent = read(remote, "intents", intent)
    assert sent["delivery"] == "delivered" and "cn-mac (the lookout)" in sent["answer"]
    assert len(inbox) == 1 and "reply with the single word ok" in inbox[0][1]
    assert f"crowsnest intent answer {intent}" in inbox[0][1]

    # 5. the session acts: it answers with the line it was given
    courier.answer(intent, "ok", mirror=tmp_path / "mirror")
    run(remote, tmp_path, **options)
    assert intents.status(intent, store=remote) == {
        "id": intent,
        "status": "done",
        "answer": "ok",
        "delivery": "delivered",
        "as": "approved",  # delivered under the approved note: the tap was its yes
    }
    assert intents.held(store=remote) == []
