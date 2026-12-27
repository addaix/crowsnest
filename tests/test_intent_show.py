"""The whole text of an intent, for a session that was handed it as one clipped line."""

import json

import pytest

from crowsnest import courier, intents, tools, watch
from crowsnest.__main__ import intent_show, intent_status
from crowsnest.config import CONFIG_ENV_VAR
from crowsnest.courier import dflt_mirror
from crowsnest.switchboard import CONNECTOR_NOTE

LONG = "Review the pull request.\n" + "\n".join(
    f"- point {i}: read docs/notes/{i}.md first" for i in range(40)
)


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """A machine whose store is elsewhere: its courier's mirror, and its event log."""
    cfg = tmp_path / "config.toml"
    cfg.write_text('[courier]\nremote = "someone@elsewhere:/srv/console"\n')
    monkeypatch.setenv(CONFIG_ENV_VAR, str(cfg))
    return tmp_path / "events.jsonl"


def _handed(events, text=LONG, kind="tell"):
    return courier.hand(kind, "docs-writer", text, events_path=events)["id"]


def _line(events):
    record = json.loads(events.read_text(encoding="utf-8").splitlines()[-1])
    return watch.hook_event(record)["detail"]


def test_a_clipped_line_says_how_to_read_all_of_it(machine):
    intent = _handed(machine)
    detail = _line(machine)
    assert detail.endswith(f"… (whole: `crowsnest intent show {intent}`)")
    assert detail.startswith(f"tell {intent}")
    shown = intent_show(intent)
    assert shown.endswith("\n\n" + LONG)  # every line of it, as it was written


def test_a_line_that_holds_it_all_says_nothing_more(machine):
    intent = _handed(machine, "Review the pull request.")
    assert _line(machine).endswith("Review the pull request.")
    # an id that is none is never put in a command
    record = {"event": "intent", "intent": "x; echo y", "detail": "tell " + "a" * 300}
    assert "intent show" not in watch.hook_event(record)["detail"]
    assert intent_show(intent).splitlines()[-1] == "Review the pull request."


def test_the_status_of_an_intent_this_machine_handed_out_is_found(machine):
    intent = _handed(machine)
    assert intent_status(intent).startswith("handed: handed to the crowsnest session")
    courier.answer(intent, "passed on")
    assert intent_status(intent) == "done: passed on"
    assert "\ndone: passed on\n" in intent_show(intent)


def test_it_is_found_where_the_store_is_here_but_no_longer_has_it(
    monkeypatch, tmp_path, machine
):
    store = tmp_path / "store"
    (store / "intents").mkdir(parents=True)
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"[courier]\nremote = '{store}'\n")
    intent = _handed(machine)
    assert (dflt_mirror(str(store)) / "intents" / f"{intent}.json").is_file()
    assert intent_status(intent).startswith("handed:")
    assert tools.intent_show(intent)["text"] == LONG
    # a store that is named is the only one asked
    assert intent_status(intent, store=str(store)).startswith("missing:")
    with pytest.raises(KeyError, match="no intent"):
        tools.intent_show(intent, store=store)
    # one the courier has not pulled yet is in the store alone
    queued = intents.put("tell", "docs-writer", LONG, store=store)["id"]
    assert tools.intent_show(queued)["text"] == LONG
    assert intent_status(queued).startswith("queued:")


def test_it_says_whose_words_they_are(machine):
    intent = _handed(machine)
    path = next(m / "intents" / f"{intent}.json" for m in courier.all_mirrors())
    doc = json.loads(path.read_text(encoding="utf-8"))
    for source, said, noted in (
        ("claude-ai", "from claude-ai", True),
        (None, "from an unknown source", True),
        ("console", "from console", False),
    ):
        path.write_text(
            json.dumps({**doc, "source": source, "text": "a\x1b[31m\nb\u202e"}),
            encoding="utf-8",
        )
        head, _, text = intent_show(intent).partition("\n\n")
        assert head.startswith(f"tell to docs-writer, {said}, asked 20")
        assert (CONNECTOR_NOTE in head) is noted
        assert (
            text.splitlines()[1] == "b" and "\x1b" not in text
        )  # nothing a terminal obeys
    got = json.loads(intent_show(intent, json=True))
    assert (got["kind"], got["source"], got["status"]) == ("tell", "console", "handed")


def test_an_id_that_is_none_or_unknown_is_said(machine, tmp_path):
    for ask in (tools.intent_show, tools.intent_status):
        with pytest.raises(ValueError, match="not an intent id"):
            ask("../config")
    with pytest.raises(KeyError, match="on the one whose `crowsnest watch` printed it"):
        tools.intent_show("20260101120000-ab12cd34")
    with pytest.raises(ValueError, match="on another machine"):  # as before
        tools.intent_status("20260101120000-ab12cd34")
