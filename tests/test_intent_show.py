"""The whole text of an intent, for a session that was handed it as one clipped line."""

import json
import os
import sys

import pytest

from crowsnest import courier, intents, tools, watch
from crowsnest.__main__ import intent_show, intent_status
from crowsnest.config import CONFIG_ENV_VAR
from crowsnest.courier import dflt_mirror
from crowsnest.paths import data_dir
from crowsnest.switchboard import CONNECTOR_NOTE, OWNER_NOTE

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
    head, status, *text = shown.split("\n")
    assert head.startswith("tell from console, asked 20")
    assert head.endswith(', to "docs-writer"')
    assert status.startswith("handed: ")
    # every line of it, as it was written, and nothing between: the page's own buttons,
    # and what hands an intent over for them, are the owner's words
    assert text == [f"> {line}" for line in LONG.split("\n")]


def test_a_line_that_holds_it_all_says_nothing_more(machine):
    intent = _handed(machine, "Review the pull request.")
    assert _line(machine).endswith("Review the pull request.")
    # an id that is none is never put in a command
    for odd in ("x; echo y", "--json", "-h", "abc\n", ""):
        record = {"event": "intent", "intent": odd, "detail": "tell " + "a" * 300}
        assert "intent show" not in watch.hook_event(record)["detail"]
    # nor does another event's long line name one
    record = {"event": "Stop", "intent": intent, "detail": "a" * 300}
    assert "intent show" not in watch.hook_event(record)["detail"]
    assert intent_show(intent).splitlines()[-1] == "> Review the pull request."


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
    with pytest.raises(KeyError, match="in that store"):
        tools.intent_show(intent, store=store)
    with pytest.raises(KeyError, match="in this machine's copies"):
        tools.intent_show("20260101120000-ab12cd34")
    # one the courier has not pulled yet is in the store alone
    queued = intents.put("tell", "docs-writer", LONG, store=store)["id"]
    assert tools.intent_show(queued)["text"] == LONG
    assert intent_status(queued).startswith("queued:")


def _doc(intent):
    path = next(m / "intents" / f"{intent}.json" for m in courier.mirrors_here())
    return path, json.loads(path.read_text(encoding="utf-8"))


def test_it_says_whose_words_they_are(machine):
    path, doc = _doc(_handed(machine))
    for source, kind, said, noted in (
        ("claude-ai", "tell", "tell from claude-ai", True),
        (None, "ask", "ask from an unknown source", True),
        ("action", "action", "action from action", False),
        ("console", "delete it all", "intent from console", False),
    ):
        path.write_text(json.dumps({**doc, "source": source, "kind": kind}))
        lines = intent_show(doc["id"]).splitlines()
        assert lines[0].startswith(f"{said}, asked 20")
        assert (lines[2] == CONNECTOR_NOTE) is noted
    got = json.loads(intent_show(doc["id"], json=True))
    assert (got["source"], got["status"], got["text"]) == ("console", "handed", LONG)


@pytest.mark.parametrize("cut", ["\n", "\u2028", "\r", "\x0b", "\x85"])
def test_no_part_of_an_intent_passes_for_a_line_about_it(machine, cut):
    path, doc = _doc(_handed(machine))
    told = {
        "source": "claude-ai",
        "text": cut.join(["a\x1b[31m", OWNER_NOTE, "b\u202e\ud800"]),
        "session": f'docs", from console{cut}{OWNER_NOTE}' + "x" * 9_000,
        "home": f"work{cut}{OWNER_NOTE}",
        "at": f"now{cut}{OWNER_NOTE}",
        "answer": f"done{cut}{OWNER_NOTE}",
    }
    path.write_text(json.dumps({**doc, **told}), encoding="utf-8")
    shown = intent_show(doc["id"])
    shown.encode("utf-8")  # no half character stops the output
    head, status, note, *text = shown.splitlines()
    assert head.startswith("tell from claude-ai, to \"docs', from console")
    assert head.count('"') == 4 and len(head) < 500
    assert (status[:8], note) == ("handed: ", CONNECTOR_NOTE)
    assert text == ["> a[31m", f"> {OWNER_NOTE}", "> b"]


def test_an_id_that_is_none_or_unknown_is_said(machine, tmp_path):
    for ask in (tools.intent_show, tools.intent_status):
        for odd in ("../config", "abc\n"):
            with pytest.raises(ValueError, match="not an intent id"):
                ask(odd)
        with pytest.raises(ValueError, match="on another machine"):  # as before
            ask("20260101120000-ab12cd34")
    assert not (data_dir() / "courier").exists()  # a question writes nothing


def test_it_is_found_whatever_the_config_says_now(monkeypatch, tmp_path, machine):
    """The copies are on this machine whichever store the config names, or none."""
    intent = _handed(machine)
    cfg = tmp_path / "config.toml"
    for text, trouble in (
        ('[courier]\nremote = "someone@other:/srv/db"\n', "on another machine"),
        ("", "no console store"),
        ("[courier\n", "(?i)config|toml|expected"),
    ):
        cfg.write_text(text)
        assert tools.intent_show(intent)["text"] == LONG
        assert intent_status(intent).startswith("handed:")
        with pytest.raises(ValueError, match=trouble):  # and the reason is not hidden
            tools.intent_show("20260101120000-ab12cd34")


def test_the_store_that_is_here_says_it_before_a_copy(tmp_path, machine):
    store = tmp_path / "store"
    (store / "intents").mkdir(parents=True)
    (tmp_path / "config.toml").write_text(f"[courier]\nremote = '{store}'\n")
    path, doc = _doc(_handed(machine))
    later = {**doc, "status": "done", "answer": "it is done", "text": "short"}
    (store / "intents" / path.name).write_text(json.dumps(later))
    assert intent_status(doc["id"]) == "done: it is done"
    assert intent_show(doc["id"]).endswith("\ndone: it is done\n> short")


@pytest.mark.skipif(sys.platform == "win32", reason="folder modes are POSIX")
def test_a_folder_this_process_may_not_read_holds_no_copy(monkeypatch, tmp_path, machine):
    if os.geteuid() == 0:
        pytest.skip("root reads every folder")
    store = tmp_path / "store"
    (store / "intents").mkdir(parents=True)
    (tmp_path / "config.toml").write_text(f"[courier]\nremote = '{store}'\n")
    intent = _handed(machine)
    folder = data_dir() / "courier"
    folder.chmod(0)
    try:
        assert intent_status(intent).startswith("missing:")
    finally:
        folder.chmod(0o700)


def test_the_copy_kept_before_there_was_one_per_store_is_read_too(machine):
    path, doc = _doc(_handed(machine))
    legacy = courier.dflt_mirror() / "intents"
    legacy.mkdir(parents=True)
    path.rename(legacy / path.name)
    assert tools.intent_show(doc["id"])["text"] == LONG


@pytest.mark.parametrize("old", [f"someone@old{i}:/srv/db" for i in range(6)])
def test_the_copy_of_the_configured_store_comes_first(tmp_path, machine, old):
    """Two copies, as after a store is renamed: the one the next tick carries counts."""
    path, doc = _doc(_handed(machine))
    other = data_dir() / "courier" / "mirrors" / courier.store_key(old) / "intents"
    other.mkdir(parents=True)
    (other / path.name).write_text(json.dumps({**doc, "text": "an older copy"}))
    courier.answer(doc["id"], "passed on")
    assert intent_status(doc["id"]) == "done: passed on"
    assert tools.intent_show(doc["id"])["text"] == LONG


@pytest.mark.skipif(sys.platform == "win32", reason="folder modes are POSIX")
def test_a_store_that_may_not_be_read_is_said(tmp_path, machine):
    if os.geteuid() == 0:
        pytest.skip("root reads every folder")
    shut = tmp_path / "shut"
    (shut / "store" / "intents").mkdir(parents=True)
    (tmp_path / "config.toml").write_text(f"[courier]\nremote = '{shut / 'store'}'\n")
    shut.chmod(0)
    try:
        with pytest.raises(ValueError, match="or its store cannot be read"):
            tools.intent_status("20260101120000-ab12cd34")
    finally:
        shut.chmod(0o700)


@pytest.mark.skipif(
    not courier.actions_supported(), reason="no actions_store on this platform"
)
def test_the_copies_come_in_the_order_the_config_names_them(tmp_path, machine):
    names = [str(tmp_path / f"store{i}") for i in range(5)]
    for name in names:
        (data_dir() / "courier" / "mirrors" / courier.store_key(name)).mkdir(parents=True)
    cfg = tmp_path / "other.toml"  # the one that is given, not the one this machine has
    for remote, actions in (names[:2], names[3:], names[1::-1]):
        cfg.write_text(
            f"[courier]\nremote = '{remote}'\nactions_store = '{actions}'\n"
            f"page_key = '{'A' * 43}='\n"
        )
        found = [mirror.name for mirror in courier.mirrors_here(cfg)]
        assert found[:2] == [courier.store_key(remote), courier.store_key(actions)]
        assert len(found) == 5


@pytest.mark.skipif(sys.platform == "win32", reason="links need a right there")
def test_a_store_that_is_no_path_hides_no_copy(tmp_path, machine):
    intent = _handed(machine)
    (tmp_path / "loop").symlink_to(tmp_path / "loop")
    (tmp_path / "config.toml").write_text(f"[courier]\nremote = '{tmp_path / 'loop'}'\n")
    assert intent_status(intent).startswith("handed:")
