"""The ledger format: what a write changes, and everything it must leave alone."""

import os

import pytest

from crowsnest.ledger import (
    FIELDS,
    ledger_path,
    list_ledgers,
    read_ledger,
    update_ledger,
)


def test_a_new_ledger_has_every_field_and_a_notes_section(tmp_path):
    page = update_ledger("lookout", state="working", ledger_dir=tmp_path)
    text = page["text"]
    assert text.startswith("# lookout\n")
    assert "state: working" in text
    for label in ("last asked:", "last said:", "open questions:", "decisions:"):
        assert f"\n{label}" in text
    assert text.rstrip().endswith("## Notes")
    stamp = page["fields"].pop("state_at")  # written with the state (#312)
    assert stamp.split(" #")[0].endswith(
        "+00:00"
    )  # the time, then a hash of the words (#393)
    assert page["fields"] == {
        **{k: "" for k in FIELDS if k != "state_at"},
        "state": "working",
    }


def test_state_is_stamped_when_its_words_change_and_not_when_a_turn_rewrites_the_file(
    tmp_path,
):
    """#312: the Stop hook rewrites the file every turn; only a new state moves the stamp."""
    first = update_ledger("w", state="working", ledger_dir=tmp_path)["fields"]
    again = update_ledger("w", state="working", last_said="x", ledger_dir=tmp_path)[
        "fields"
    ]
    assert again["state_at"] == first["state_at"] != ""
    kept = update_ledger(
        "w",
        state="done — merged",
        state_at="2026-01-01T00:00:00+00:00",
        ledger_dir=tmp_path,
    )
    assert kept["fields"]["state_at"] == "2026-01-01T00:00:00+00:00"
    moved = update_ledger("w", state="working — more", ledger_dir=tmp_path)["fields"]
    assert moved["state_at"] > "2026-01-01"


def test_reading_a_ledger_that_does_not_exist_is_shaped_and_empty(tmp_path):
    page = read_ledger("nobody", ledger_dir=tmp_path)
    assert page["exists"] is False
    assert page["fields"] == dict.fromkeys(FIELDS, "")
    assert page["text"] == "" and page["free"] == ""


def test_a_write_changes_only_the_named_field_and_nothing_else(tmp_path):
    update_ledger(
        "lookout",
        state="working",
        last_said="09:00 · hello",
        decisions=["ship on green"],
        ledger_dir=tmp_path,
    )
    # utf-8 explicitly: the stamp separator is a middle dot, and Windows' default
    # encoding would decode the file crowsnest wrote into something else.
    before = ledger_path("lookout", ledger_dir=tmp_path).read_text(encoding="utf-8")
    after = update_ledger("lookout", state="waiting", ledger_dir=tmp_path)["text"]
    drop = lambda text: [x for x in text.splitlines() if not x.startswith("state at:")]
    # the stamp moves with the words (its hash changes), so it is the one other line
    assert drop(after) == drop(before.replace("state: working", "state: waiting"))


def test_the_notes_and_a_hand_written_preamble_survive_every_write(tmp_path):
    path = ledger_path("lookout", ledger_dir=tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# lookout\n"
        "<!-- mine, hands off -->\n"
        "\n"
        "state: working\n"
        "last said:\n"
        "\n"
        "## Notes\n"
        "\n"
        "The release is blocked on the client.\n"
        "\n"
        "## Anything else\n"
        "- even a second heading\n"
    )
    page = update_ledger("lookout", state="idle", last_said="x", ledger_dir=tmp_path)
    assert "<!-- mine, hands off -->" in page["text"]
    assert page["free"].startswith("## Notes")
    assert "The release is blocked on the client." in page["free"]
    assert "## Anything else\n- even a second heading" in page["free"]


def test_a_sequence_becomes_bullets_and_a_paragraph_stays_one_line(tmp_path):
    page = update_ledger(
        "lookout",
        open_questions=["squash or rebase?", "ship 0.0.3 today?"],
        state="waiting on you",
        ledger_dir=tmp_path,
    )
    assert "open questions:\n- squash or rebase?\n- ship 0.0.3 today?" in page["text"]
    assert "state: waiting on you" in page["text"]
    assert page["fields"]["open_questions"] == "- squash or rebase?\n- ship 0.0.3 today?"


def test_none_leaves_a_field_alone_and_empty_string_clears_it(tmp_path):
    update_ledger("lookout", state="working", decisions=["one"], ledger_dir=tmp_path)
    page = update_ledger("lookout", state=None, decisions="", ledger_dir=tmp_path)
    assert page["fields"]["state"] == "working"
    assert page["fields"]["decisions"] == ""
    assert "\ndecisions:\n" in page["text"]


def test_a_field_missing_from_a_hand_written_file_is_added_above_the_notes(tmp_path):
    path = ledger_path("lookout", ledger_dir=tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("state: working\n\n## Notes\n\nkeep me\n")
    page = update_ledger("lookout", decisions=["ship"], ledger_dir=tmp_path)
    assert page["text"] == "state: working\ndecisions:\n- ship\n\n## Notes\n\nkeep me\n"


def test_a_field_that_is_not_one_of_the_five_is_a_named_error(tmp_path):
    with pytest.raises(ValueError) as exc:
        update_ledger("lookout", mood="yes", ledger_dir=tmp_path)
    assert "mood" in str(exc.value) and "last_said" in str(exc.value)


def test_a_session_name_that_is_not_a_filename_still_gets_a_ledger(tmp_path):
    page = update_ledger("cn/xa needs you", state="working", ledger_dir=tmp_path)
    assert page["path"].endswith("cn-xa-needs-you.md")
    assert page["text"].startswith("# cn/xa needs you\n")


def test_list_ledgers_is_newest_first_and_carries_state_and_age(tmp_path):
    update_ledger("older", state="idle", ledger_dir=tmp_path)
    older = ledger_path("older", ledger_dir=tmp_path)
    os.utime(older, (1_000_000, 1_000_000))
    update_ledger("newer", state="busy", last_said="09:00 · done", ledger_dir=tmp_path)
    rows = list_ledgers(ledger_dir=tmp_path)
    assert [row["name"] for row in rows] == ["newer", "older"]
    assert rows[0]["state"] == "busy" and rows[0]["age_seconds"] < 60
    assert rows[1]["age_seconds"] > 60


def test_listing_a_directory_that_does_not_exist_is_empty(tmp_path):
    assert list_ledgers(ledger_dir=tmp_path / "never") == []


def test_a_multi_line_value_is_written_under_its_label_and_read_back_whole(tmp_path):
    page = update_ledger(
        "lookout", decisions="first line\nsecond line", ledger_dir=tmp_path
    )
    assert "decisions:\nfirst line\nsecond line" in page["text"]
    assert page["fields"]["decisions"] == "first line\nsecond line"


def test_the_reply_contract_fields_round_trip_and_files_touched_parses(tmp_path):
    from crowsnest.ledger import files_touched

    update_ledger(
        "w",
        files_touched=[
            "crowsnest/ledger.py",
            "crowsnest/roster.py  [also: other, third]",
        ],
        not_run=["e2e suite: needs a display"],
        stale=["the field count in the ledger docstring"],
        ledger_dir=tmp_path,
    )
    page = read_ledger("w", ledger_dir=tmp_path)
    assert files_touched(page["fields"]["files_touched"]) == [
        {"path": "crowsnest/ledger.py", "shared_with": []},
        {"path": "crowsnest/roster.py", "shared_with": ["other", "third"]},
    ]
    assert page["fields"]["not_run"] == "- e2e suite: needs a display"
    assert page["fields"]["stale"].startswith("- the field count")
    assert files_touched("none") == [] and files_touched("") == []


def test_a_hand_edited_state_loses_the_stamp_of_the_words_it_replaced(tmp_path):
    """#393: a session writes ``state:`` by hand; the old time must not date new words."""
    from crowsnest.ledger import ledger_path, state_stamp

    first = update_ledger("x", state="working", ledger_dir=tmp_path)["fields"]
    assert state_stamp(first)
    path = ledger_path("x", ledger_dir=tmp_path)
    path.write_text(path.read_text().replace("state: working", "state: done — PR merged"))
    edited = read_ledger("x", ledger_dir=tmp_path)["fields"]
    assert edited["state"].startswith("done") and edited["state_at"]
    assert state_stamp(edited) == ""  # undated, so the reaper keeps it
    # saying the same words through update_ledger dates them, as the words are now new to
    # the stamp; and restamp dates them even when the file already holds them
    same = update_ledger("x", state="done — PR merged", ledger_dir=tmp_path)["fields"]
    assert state_stamp(same) != ""  # the words are now written through us: dated again
    listed = update_ledger("y", state=["a", "b"], ledger_dir=tmp_path)["fields"]
    assert state_stamp(listed) != ""  # a list hashes as it reads back
    again = update_ledger(
        "x", state="done — PR merged", restamp=True, ledger_dir=tmp_path
    )["fields"]
    assert state_stamp(again) > state_stamp(first) or state_stamp(again) == state_stamp(
        first
    )
    assert state_stamp(again) != ""
