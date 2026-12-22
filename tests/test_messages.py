"""Native messages between sessions, joined across two transcripts (#218)."""

import json

import fixtures as fx
import pytest

from crowsnest import messages, relations, tools

SECRET = "the words of the message"


def sent(mid, *, day=1, success=True):
    """The sender's record: the result of its ``SendMessage`` call."""
    return {
        "type": "user",
        "timestamp": fx.stamp(day),
        "message": {"content": [{"type": "tool_result", "content": SECRET}]},
        "toolUseResult": {"success": success, "msg_id": mid, "message": SECRET},
    }


def got(mid, *, day=1, queued=False):
    """The receiver's record; ``queued`` when it arrived while the session worked."""
    origin = {"kind": "peer", "msg_id": mid, "name": "whoever", "body": SECRET}
    rec = {"type": "user", "timestamp": fx.stamp(day)}
    if queued:
        kept = {"type": "queued_command", "prompt": SECRET, "origin": origin}
        return {**rec, "type": "attachment", "attachment": kept}
    return {**rec, "origin": origin, "message": {"content": SECRET}}


def write(path, records, *, mode="w"):
    with path.open(mode, encoding="utf-8") as out:
        out.writelines(json.dumps(r) + "\n" for r in records)


@pytest.fixture
def two(tmp_path):
    """Two sessions' transcripts, and how to read what they told each other."""
    paths = {sid: tmp_path / f"{sid}.jsonl" for sid in ("a1", "b2")}
    rows = [{"session_id": "a1", "label": "cn"}, {"session_id": "b2", "label": "w1"}]

    def read(**kw):
        return messages.native_messages(
            rows,
            locate=lambda row: paths[row["session_id"]],
            cache_dir=tmp_path / "cache",
            **kw,
        )

    read.rows, read.paths, read.cache = rows, paths, tmp_path / "cache"
    return read


def test_a_message_is_joined_on_its_id_and_counted_once(two):
    write(two.paths["a1"], [sent("m1"), sent("m2", day=2), got("m3", day=3)])
    write(two.paths["b2"], [got("m1"), got("m2", day=2, queued=True), sent("m3", day=3)])
    found = two()
    assert [(m["from_id"], m["session_id"]) for m in found] == [
        ("a1", "b2"),
        ("a1", "b2"),
        ("b2", "a1"),
    ]
    links = {
        (e["source"], e["target"]): e["data"]
        for e in relations.from_events(found)(two.rows)
        if e["type"] == "messaged"
    }
    assert links[("session:a1", "session:b2")]["count"] == 2
    assert links[("session:b2", "session:a1")]["count"] == 1


def test_one_end_alone_is_no_message(two):
    write(two.paths["a1"], [sent("lost"), sent("refused", success=False)])
    write(two.paths["b2"], [got("from-a-shell"), got("refused")])
    assert two() == []


def test_since_leaves_out_the_older_ones(two):
    write(two.paths["a1"], [sent("m1"), sent("m2", day=5)])
    write(two.paths["b2"], [got("m1"), got("m2", day=5)])
    assert len(two()) == 2 and len(two(since=fx.stamp(3))) == 1


def test_a_transcript_that_has_not_grown_is_not_opened(two, monkeypatch):
    write(two.paths["a1"], [sent("m1")])
    write(two.paths["b2"], [got("m1")])
    first = two()
    scan, scanned = messages._scan, []
    monkeypatch.setattr(
        messages,
        "_scan",
        lambda path, doc, **kw: (
            scanned.append((path.stem, doc["read_to"])) or scan(path, doc, **kw)
        ),
    )
    assert two() == first and scanned == []
    before = two.paths["b2"].stat().st_size
    write(two.paths["a1"], [sent("m2")], mode="a")
    write(two.paths["b2"], [got("m2")], mode="a")
    assert len(two()) == 2
    assert dict(scanned)["b2"] == before  # and only past where it was read to


def test_a_line_still_being_written_is_read_when_it_is_whole(two):
    write(two.paths["a1"], [sent("m1")])
    line = json.dumps(got("m1")) + "\n"
    two.paths["b2"].write_text(line[:40], encoding="utf-8")
    assert two() == []
    two.paths["b2"].write_text(line, encoding="utf-8")
    assert len(two()) == 1


def test_a_replaced_transcript_or_a_damaged_cache_is_read_again(two):
    write(two.paths["a1"], [sent("m1"), sent("m2")])
    write(two.paths["b2"], [got("m1")])
    assert len(two()) == 1
    write(two.paths["b2"], [{"type": "system", "pad": "x" * 900}, got("m2")])
    assert [m["at"] for m in two()] and len(two()) == 1
    for kept in two.cache.glob("*.json"):
        kept.write_text('{"v": 1, "read_to": "far"}', encoding="utf-8")
    assert len(two()) == 1


def test_the_cache_holds_no_word_of_a_message(two):
    write(two.paths["a1"], [sent("m1")])
    write(two.paths["b2"], [got("m1")])
    two()
    kept = [p.read_text(encoding="utf-8") for p in two.cache.iterdir()]
    assert len(kept) == 2 and not any(SECRET in k or "whoever" in k for k in kept)


def test_an_unreadable_transcript_costs_only_its_own_messages(two):
    write(two.paths["a1"], [sent("m1")])
    assert two() == []  # b2 has no transcript


def test_relations_shows_native_messages_and_a_native_reply_ends_a_wait(tmp_path):
    home = fx.demo_home(tmp_path)
    rows = [
        {"session_id": s, "label": n, "cwd": "/w", "status": "idle"}
        for s, n in (("a1", "cn"), ("b2", "w1"))
    ]
    log = tmp_path / "events.jsonl"
    ask = {"event": "message", "from_id": "a1", "from": "cn", "session_id": "b2",
           "name": "w1", "at": fx.stamp(1), "expects_reply": True}  # fmt: skip
    write(log, [ask])

    def links(kind):
        doc = tools.relations(
            rows=rows,
            home=home,
            since="",
            lineage_path=tmp_path / "lineage.jsonl",
            events_path=log,
        )
        return {
            (e["source"], e["target"]): e["data"].get("count")
            for e in doc["links"]
            if e["type"] == kind
        }

    fx.write_transcript(home, "/w", "a1", [sent("m1", day=2)])
    fx.write_transcript(home, "/w", "b2", [got("m1", day=2)])
    assert links("messaged") == {("session:a1", "session:b2"): 2}  # one told, one native
    assert links("waits_on")
    fx.write_transcript(home, "/w", "b2", [got("m1", day=2), sent("m2", day=3)])
    fx.write_transcript(home, "/w", "a1", [sent("m1", day=2), got("m2", day=3)])
    assert not {k for k in links("waits_on") if k[0] == "session:a1"}
