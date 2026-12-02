"""An embedded assistant's session: its own triage group, never "needs you", never revived."""

import json

from crowsnest.assistant import MARKER, assistant_marker
from crowsnest.triage import GROUPS, classify


def test_a_marked_waiting_session_is_an_assistant_not_a_need(tmp_path):
    (tmp_path / MARKER).write_text(
        json.dumps({"host": "speakingtube", "profile": "desk"})
    )
    rows = [
        {
            "label": "desk-bot",
            "status": "waiting",
            "cwd": str(tmp_path),
            "assistant": assistant_marker(str(tmp_path)),
        },
        {"label": "work", "status": "waiting", "cwd": "/nowhere"},
    ]
    found = classify(rows)
    assert "assistant" in GROUPS
    assert [r["label"] for r in found["groups"]["assistant"]] == ["desk-bot"]
    assert "desk-bot" not in [r["label"] for r in found["groups"]["needs_you"]]
    assert found["counts"]["assistant"] == 1
    assert (
        found["groups"]["assistant"][0]["verdict"]["reason"]
        == "embedded assistant: speakingtube desk"
    )


def test_a_marker_that_is_not_json_still_marks(tmp_path):
    (tmp_path / MARKER).write_text("yes")
    assert assistant_marker(str(tmp_path)) == {"host": "", "profile": ""}
    assert assistant_marker(None) is None
