"""The relations graph: what the readers yield, what the rules derive, and the page.

Every row here is made up. The one-command test at the end is the definition of the
feature: ``crowsnest relations --page FILE`` writes a page holding a non-empty graph.
"""

from __future__ import annotations

import json
import re
import sys

import pytest
from fixtures import demo_home

from crowsnest import relations as R
from crowsnest import tools
from crowsnest.config import RelationsSettings, relations_settings
from crowsnest.relations_page import ENTRIES, inbox_answers, render_relations_page

REPO = "https://github.com/i2mint/mergeset"
AS_OF = "2026-01-01T12:00:00+00:00"


def row(sid, label, **more):
    return {
        "session_id": sid,
        "label": label,
        "status": "idle",
        "cwd": "/w/mergeset",
        "project": "mergeset",
        "repo_url": REPO,
        **more,
    }


def needs(why, text, said="2026-01-01T11:00:00+00:00"):
    return {
        "group": "needs_you",
        "why": why,
        "reason": text,
        "source": "ledger:open questions",
        "said_at": said,
    }


ROWS = [
    row("a1", "parser", verdict=needs("decision", "squash or rebase?")),
    row("b2", "docs", status="busy", verdict={"group": "working", "reason": "Bash"}),
    row(
        "c3",
        "lone",
        cwd="/w/other",
        project="other",
        repo_url="",
        verdict={"group": "safe_to_close", "reason": "done"},
        links=[
            {"type": "issue", "url": f"{REPO}/issues/7", "text": "mergeset#7"},
            {"type": "link", "url": "https://example.org/page", "text": "page"},
        ],
    ),
    row("d4", "also", links=[{"type": "issue", "url": f"{REPO}/issues/7", "text": "#7"}]),
]

FOREST = {
    "nodes": [
        {"name": "boss", "session_id": "", "alive": False},
        {"name": "parser", "session_id": "a1", "alive": True},
        {"name": "docs", "session_id": "b2", "alive": True},
    ],
    "edges": [
        {"parent": "boss", "child": "parser", "confidence": "recorded"},
        {"parent": "parser", "child": "docs", "confidence": "inferred"},
    ],
}

LOG = [
    {"event": "message", "from": "parser", "name": "docs", "at": "2026-01-01T10:00:00Z"},
    {"event": "message", "from": "docs", "name": "lone", "at": "2026-01-01T10:30:00Z"},
    {"event": "message", "from": "nobody", "name": "lone", "at": "2026-01-01T10:40:00Z"},
    {"event": "intent", "name": "docs", "at": "2026-01-01T11:00:00Z"},
    {"event": "stop", "name": "docs", "at": "2026-01-01T11:05:00Z"},
]


def graph(**kw):
    sources = R.dflt_sources(lineage=FOREST, events=LOG)
    return R.relations(ROWS, sources=sources, as_of=AS_OF, **kw)


def links_of(doc, kind):
    return [(f["source"], f["target"]) for f in doc["links"] if f["type"] == kind]


def node_of(doc, node_id):
    return next(n for n in doc["nodes"] if n["id"] == node_id)


def test_the_document_is_nodes_and_links_with_typed_ends():
    doc = graph()
    assert doc["directed"] and doc["multigraph"] and doc["graph"]["as_of"] == AS_OF
    ids = {n["id"] for n in doc["nodes"]}
    assert all(n["kind"] == "entity" and n["type"] in R.NODE_TYPES for n in doc["nodes"])
    assert all(f["type"] in R.LINK_TYPES for f in doc["links"])
    assert all(f["source"] in ids and f["target"] in ids for f in doc["links"])
    assert all(f["data"]["confidence"] in R.CONFIDENCES for f in doc["links"])
    assert doc["graph"]["counts"]["dangling"] == 0
    assert json.loads(json.dumps(doc)) == doc


def test_a_session_is_keyed_by_its_id_and_an_exited_parent_by_its_name():
    doc = graph()
    assert node_of(doc, "session:a1")["data"]["label"] == "parser"
    gone = node_of(doc, "session:~boss")
    assert gone["data"]["status"] == "exited" and gone["data"]["alive"] is False
    assert ("session:~boss", "session:a1") in links_of(doc, "spawned")


def test_what_was_read_keeps_how_it_is_known():
    doc = graph()
    by_id = {f["id"]: f["data"] for f in doc["links"]}
    assert by_id["spawned:session:~boss>session:a1"]["confidence"] == "recorded"
    assert by_id["spawned:session:a1>session:b2"]["confidence"] == "inferred"
    waits = by_id[f"waits_on_owner:session:a1>{R.OWNER_ID}"]
    assert waits["confidence"] == "recorded" and waits["why"] == "decision"
    assert links_of(doc, "waits_on_owner") == [("session:a1", R.OWNER_ID)]


def test_the_event_log_gives_messages_between_live_sessions_and_what_the_owner_asked():
    doc = graph()
    assert links_of(doc, "messaged") == [
        ("session:a1", "session:b2"),
        ("session:b2", "session:c3"),
    ]
    assert links_of(doc, "told") == [(R.OWNER_ID, "session:b2")]


def test_rules_derive_what_nobody_recorded_and_say_through_what():
    doc = graph()
    assert ("session:a1", "repo:i2mint/mergeset") in links_of(doc, "works_on")
    shared = {f["id"]: f["data"] for f in doc["links"] if f["type"] == "same_repo"}
    assert set(shared) == {
        "same_repo:session:a1>session:b2",
        "same_repo:session:a1>session:d4",
        "same_repo:session:b2>session:d4",
    }
    assert all(d["confidence"] == "inferred" for d in shared.values())
    assert shared["same_repo:session:a1>session:b2"]["via"] == ["repo:i2mint/mergeset"]
    assert links_of(doc, "same_reference") == [("session:c3", "session:d4")]
    # boss started parser, parser started docs: docs descends from boss, through parser.
    chain = [f for f in doc["links"] if f["type"] == "descends_from"]
    assert [(f["source"], f["target"], f["data"]["via"]) for f in chain] == [
        ("session:b2", "session:~boss", ["session:a1"])
    ]
    assert links_of(doc, "reaches") == [("session:a1", "session:c3")]


def test_a_hub_is_reported_not_paired():
    many = [row(f"s{i}", f"w{i}") for i in range(6)]
    doc = R.relations(many, max_fanout=4, as_of=AS_OF)
    assert not links_of(doc, "same_repo") and not links_of(doc, "same_folder")
    assert {
        "rule": "same_repo",
        "node": "repo:i2mint/mergeset",
        "fanout": 6,
    } in doc["graph"]["skipped"]


def test_rules_are_data_and_none_means_only_what_was_read():
    doc = graph(rules=())
    assert not [
        f
        for f in doc["links"]
        if f["data"]["confidence"] == "inferred" and f["type"] != "spawned"
    ]
    only = graph(rules=[R.Rule("works_on", ("works_in", "in_repo"))])
    assert links_of(only, "works_on") and not links_of(only, "same_repo")


def test_interest_puts_the_owner_first_then_what_needs_them():
    doc = graph()

    def score(node_id):
        return node_of(doc, node_id)["data"]["interest"]

    assert score(R.OWNER_ID) == 1.0
    assert (
        score("session:a1")
        > score("session:b2")
        > score("session:d4")
        > score("session:c3")
    )
    # Where a session works is nearly as interesting as the session; a reference less so,
    # unless two sessions point at it.
    assert score("repo:i2mint/mergeset") > score("issue:i2mint/mergeset#7") > 0
    assert score("issue:i2mint/mergeset#7") > score("doc:https://example.org/page")


def test_an_embedded_assistant_never_waits_on_the_owner_and_is_the_least_interesting():
    # triage's ``assistant`` group: the model behind an application, whatever its status
    rows = [
        {
            "session_id": "bot",
            "label": "desk-bot",
            "status": "waiting",
            "assistant": {"host": "speakingtube", "profile": "desk"},
            "verdict": {
                "group": "assistant",
                "reason": "embedded assistant: speakingtube desk",
                "source": "assistant",
            },
        },
        {
            "session_id": "idle",
            "label": "idler",
            "status": "idle",
            "verdict": {"group": "safe_to_close", "reason": "done"},
        },
    ]
    doc = R.relations(rows, as_of="2026-01-01T12:00:00+00:00")
    by_id = {n["id"]: n["data"] for n in doc["nodes"]}
    bot = by_id["session:bot"]
    assert (bot["group"], bot["state"]) == (
        "assistant",
        "embedded assistant: speakingtube desk",
    )
    assert links_of(doc, "waits_on_owner") == []
    assert bot["interest"] == 0.1 < by_id["session:idle"]["interest"]


def test_interest_is_a_seam():
    doc = graph(interest=lambda node: 0.5)
    assert {n["data"]["interest"] for n in doc["nodes"] if n["type"] == "session"} == {
        0.5
    }


def test_a_source_is_added_by_passing_it():
    def docs_published(rows):
        yield R.node("doc", "annals:x", "Report")
        yield R.link(
            "mentions", "session:a1", "doc:annals:x", confidence="recorded", by="annals"
        )

    readers = [*R.dflt_sources(), docs_published]
    doc = R.relations(ROWS, sources=readers, as_of=AS_OF)
    assert ("session:a1", "doc:annals:x") in links_of(doc, "mentions")


def test_every_string_goes_through_the_page_sanitiser():
    secret = "ghp_" + "A" * 36
    rows = [
        row("a1", "parser", verdict=needs("action", f"paste token={secret} then run"))
    ]
    assert secret not in json.dumps(R.relations(rows, as_of=AS_OF))


def test_no_field_reaches_the_document_unsanitised():
    secret = "ghp_" + "B" * 36
    rows = [
        row(
            "a1",
            f"parser {secret}",
            status=f"idle {secret}",
            model=f"m {secret}",
            session_url=f"https://example.org/s?token={secret}",
            repo_url="https://github.com/i2mint/mergeset",
            said_at=f"2026-01-01T10:00:00+00:00 {secret}",
            verdict={**needs("action", "run it"), "why": f"action {secret}"},
            links=[
                {
                    "type": "link",
                    "url": f"https://example.org/p?key={secret}",
                    "text": secret,
                },
                {"type": "link", "url": "javascript:alert(1)", "text": "x"},
            ],
        )
    ]
    forest = {"nodes": [{"name": f"boss {secret}", "alive": False}], "edges": []}
    log = [{"event": "intent", "name": "parser", "at": f"2026-01-01T10:00:00Z {secret}"}]
    doc = R.relations(
        rows, sources=R.dflt_sources(lineage=forest, events=log), as_of=AS_OF
    )
    text = json.dumps(doc)
    assert secret not in text and "javascript:" not in text


def test_neighbourhood_is_the_part_around_one_node():
    near = R.neighbourhood(graph(), "session:c3", types=["mentions", "works_in"])
    ids = {n["id"] for n in near["nodes"]}
    assert ids == {
        "session:c3",
        "folder:/w/other",
        "issue:i2mint/mergeset#7",
        "doc:https://example.org/page",
    }
    # Two links out, the other session that refers to the same issue comes in.
    wider = R.neighbourhood(graph(), "session:c3", hops=2, types=["mentions"])
    assert "session:d4" in {n["id"] for n in wider["nodes"]}
    assert all(f["source"] in ids and f["target"] in ids for f in near["links"])


def test_link_refuses_an_unknown_confidence():
    with pytest.raises(ValueError, match="confidence"):
        R.link("spawned", "a", "b", confidence="certain")


# --------------------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------------------


def test_the_page_is_one_file_that_asks_for_nothing():
    page = render_relations_page(graph(), title="nest", nav=[("Everything", "/all/")])
    assert page.startswith("<!doctype html>") and "<title>nest</title>" in page
    assert "<script src" not in page and "<link" not in page and "@import" not in page
    assert 'href="/all/" target="_top"' in page
    # the library's notice travels with it, into every page
    assert "Cytoscape Consortium" in page and "Permission is hereby granted" in page


def test_a_page_given_its_store_has_an_approvals_place_and_one_without_asks_nothing():
    """The one place that reads anything while the page is open exists only when the
    page is made with its console store; the word for it comes from one definition."""
    from crowsnest.report import ConsoleStore
    from crowsnest.words import APPROVALS

    plain = render_relations_page(graph())
    assert "const cnHttpStore" not in plain and "console" not in config_of(plain)
    assert "approvals" not in config_of(plain)
    for store in ("/api/nest", ConsoleStore("/api/nest", poll_seconds=7)):
        page = render_relations_page(graph(), console=store)
        config = config_of(page)
        assert config["console"]["url"] == "/api/nest"
        assert config["approvals"]["label"] == APPROVALS["label"] == "Approvals"
        assert config["approvals"]["empty"] == APPROVALS["empty"]
        assert "aliases" not in config["approvals"]  # accepted as input, never printed
        assert "const cnHttpStore" in page and "<script src" not in page
        # the store's script is declared before the page's own, which looks for it
        assert page.index("const cnHttpStore") < page.index("var APPROVALS_ON")
    assert config["console"]["poll"] == 7
    with pytest.raises(ValueError):
        render_relations_page(graph(), console="")


def test_the_words_for_a_held_message_are_inputs_and_only_one_is_printed():
    """Older spellings name the same place when read, and none of them is in the page's
    own text: the label, the sentence under it and the empty state use the one word."""
    from pathlib import Path

    from crowsnest import words

    assert words.names("Held") is words.APPROVALS
    assert words.names("waiting for your yes") is words.APPROVALS
    assert words.names("approval card") is words.APPROVALS and words.names("map") is None
    # the courier's own "pending" is another thing (approved, waiting for its session)
    assert words.names("pending") is None
    assert words.waiting(2) == "2 approvals waiting"
    script = (Path(tools.__file__).parent / "data" / "relations" / "page.js").read_text()
    shown = " ".join(re.findall(r"'([^'\\]*(?:\\.[^'\\]*)*)'", script)).lower()
    for alias in ("waiting for your yes", "held message", "held intent", "approval card"):
        assert alias not in shown, alias
    assert "stays held" not in shown


def test_the_page_carries_the_document_and_no_text_can_close_its_script():
    rows = [
        row("a1", "</script><b>x", verdict=needs("question", "<!-- hm --> </script>"))
    ]
    page = render_relations_page(R.relations(rows, as_of=AS_OF))
    _, _, rest = page.partition('<script type="application/json" id="relations-data">')
    data, _, _ = rest.partition("</script>")
    assert "<" not in data
    found = json.loads(data)
    assert node_of(found, "session:a1")["data"]["label"] == "</script><b>x"


@pytest.mark.parametrize("entry", ENTRIES)
def test_the_page_opens_on_the_lens_it_is_told(entry):
    assert f'"entry": "{entry}"' in render_relations_page(graph(), entry=entry)


def config_of(page):
    return json.loads(page.split('id="relations-config">', 1)[1].split("</script>", 1)[0])


def test_the_inbox_carries_the_newest_unread_answers_and_counts_them_all():
    asked = [
        {
            "question": f"Why {i}?",
            "answer": "Because </script><b>x " + "word " * 900,
            "a_gist": "" if i else "It was the cache.",
            "state": "answered",
            "label": "worker",
            "session_url": "javascript:alert(1)" if i else "https://claude.ai/code/s1",
            "answered_at": f"2026-01-0{i + 1}T10:00:00Z",
            "unread": i != 3,
            "item": f"item-{i}",
            "rev": f"rev-{i}",
        }
        for i in range(5)
    ]
    found = inbox_answers(asked, shown=2, answer_limit=200)
    assert (found["unread"], found["asked"]) == (4, 5)
    assert [row["id"] for row in found["rows"]] == ["item-4", "item-2"]
    assert all(len(row["a"]) <= 200 and row["cut"] for row in found["rows"])
    kept = inbox_answers([{"answer": "One.\n\n- two\n- three", "unread": True}])
    assert kept["rows"][0]["a"] == "One.\n\n- two\n- three" and not kept["rows"][0]["cut"]
    assert found["rows"][0]["url"] == ""  # not a web address: never a link
    page = render_relations_page(
        graph(), entry="inbox", answers=found, questions_href="/all/#questions"
    )
    config = config_of(page)
    assert config["answers"]["unread"] == 4 and len(config["answers"]["rows"]) == 2
    assert config["questions_href"] == "/all/#questions"
    assert "<" not in page.split('id="relations-config">', 1)[1].split("</script>", 1)[0]


def test_the_inbox_lists_by_time_and_shows_what_the_report_would():
    def row(i, at, **more):
        return {
            "question": f"q{i}",
            "answer": f"a{i}",
            "state": "answered",
            "answered_at": at,
            "unread": True,
            "session_id": f"s{i}",
            **more,
        }

    found = inbox_answers(
        [
            row(1, "2026-01-01T10:00:00Z"),
            row(
                2, "2026-01-01T12:30:00+01:00"
            ),  # 11:30 UTC: the newest, whatever it sorts as text
            row(3, "not a time"),
            row(4, "2026-01-01T09:00:00.5Z", noted="pair", a_gist="gist"),
            row(
                5,
                "2026-01-01T08:00:00Z",
                state="elsewhere",
                answered_by="other",
                answered_url="https://claude.ai/code/other",
                session_url="https://claude.ai/code/s5",
            ),
            row(6, "2026-01-01T07:00:00Z", state="<b>made up"),
        ]
    )
    rows = found["rows"]
    assert [r["q"] for r in rows] == ["q2", "q1", "q4", "q5", "q6", "q3"]
    refused = rows[2]  # the person said this answer is not the question's: none is shown
    assert (refused["a"], refused["gist"], refused["state"]) == ("", "", "unanswered")
    assert (rows[3]["by"], rows[3]["url"]) == ("other", "https://claude.ai/code/other")
    assert rows[0]["by"] == "" and rows[4]["state"] == ""
    assert rows[0]["node"].startswith("session:") and "session" not in rows[0]


def test_the_renderer_takes_only_what_an_inbox_holds_and_links_only_to_pages():
    odd = config_of(render_relations_page(graph(), answers={}))
    assert odd["answers"] == {"rows": [], "unread": 0, "asked": 0}
    short = config_of(render_relations_page(graph(), answers={"rows": [{"q": "x"}]}))
    assert short["answers"]["unread"] == 1  # never fewer than the rows it shows
    for address in ("//evil.example/x", "javascript:alert(1)", "all/#questions"):
        page = render_relations_page(graph(), questions_href=address)
        assert "questions_href" not in config_of(page)


def test_a_questions_page_that_is_not_an_address_is_refused(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("[relations]\nquestions_page = 'all/#questions'\n")
    with pytest.raises(ValueError, match="questions_page must be a page"):
        relations_settings(path=cfg)
    cfg.write_text("[relations]\nquestions_page = '/all/#questions'\nentry = 'docket'\n")
    assert relations_settings(path=cfg).questions_page == "/all/#questions"


def test_a_page_made_without_the_questions_has_no_answers_lane():
    config = config_of(render_relations_page(graph(), entry="inbox"))
    assert "answers" not in config and "questions_href" not in config
    # an address that is not a page of one's own site or a web address is not a link
    odd = render_relations_page(graph(), questions_href="javascript:alert(1)")
    assert "questions_href" not in config_of(odd)
    # no unread answer is not the same as no questions: the lane is there, and empty
    none = render_relations_page(graph(), answers=inbox_answers([]))
    assert config_of(none)["answers"] == {"rows": [], "unread": 0, "asked": 0}


def test_an_unknown_entry_is_refused():
    with pytest.raises(ValueError, match="entry"):
        render_relations_page(graph(), entry="spiral")


# --------------------------------------------------------------------------------------
# Config, the verb, and publish
# --------------------------------------------------------------------------------------


def test_relations_settings(tmp_path):
    cfg = tmp_path / "config.toml"
    assert relations_settings(path=cfg) == RelationsSettings()
    cfg.write_text(
        '[relations]\nto = "box:/srv/relations.html"\nentry = "hybrid"\n'
        '[relations.nav]\n"Every session" = "/all/"\nNotes = "https://example.org/n/"\n'
    )
    found = relations_settings(path=cfg)
    assert (found.to, found.entry) == ("box:/srv/relations.html", "hybrid")
    assert found.nav == (("Every session", "/all/"), ("Notes", "https://example.org/n/"))
    cfg.write_text('[relations]\nentry = "spiral"\n')
    with pytest.raises(ValueError, match="entry must be one of"):
        relations_settings(path=cfg)
    cfg.write_text('[relations]\nwhere = "x"\n')
    with pytest.raises(ValueError, match="has no where"):
        relations_settings(path=cfg)


def test_the_verb_takes_rows_already_read_and_reads_the_log_it_is_given(tmp_path):
    log = tmp_path / "events.jsonl"
    log.write_text("\n".join(json.dumps(e) for e in LOG) + "\n")
    doc = tools.relations(
        rows=ROWS,
        home=demo_home(tmp_path),
        since="",
        lineage_path=tmp_path / "lineage.jsonl",
        events_path=log,
        as_of=AS_OF,
    )
    assert ("session:a1", "session:b2") in links_of(doc, "messaged")
    assert doc["graph"]["counts"]["nodes"]["session"] == 4


def test_publish_sends_the_relations_page_beside_the_report(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    cfg = tmp_path / "config.toml"
    page, beside = tmp_path / "out" / "index.html", tmp_path / "out" / "relations.html"
    cfg.write_text(
        f"[publish]\nto = '{page}'\n[relations]\nto = '{beside}'\nentry = 'docket'\n"
        "[relations.nav]\nEverything = '/all/'\n"
    )
    out = tools.publish(
        config=cfg, home=demo_home(tmp_path), page_path=tmp_path / "kept.html", tz="UTC"
    )
    assert out["relations"]["to"] == str(beside) and out["relations"]["bytes"] > 0
    sent = beside.read_text()
    assert '"entry": "docket"' in sent and 'href="/all/"' in sent
    assert (tmp_path / "relations.html").is_file()  # kept beside the kept page
    # the report listed no questions, so this page has no answers lane
    assert "answers" not in config_of(sent)
    # no console store is configured, so the page has no Approvals place
    assert "console" not in config_of(sent) and "const cnHttpStore" not in sent


def test_a_command_of_its_own_sends_the_relations_page(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    cfg, page = tmp_path / "config.toml", tmp_path / "out" / "index.html"
    copy = [sys.executable, "-c", "import shutil, sys; shutil.copy(*sys.argv[1:])"]
    command = json.dumps([*copy, "{page}", str(tmp_path / "sent.html")])
    cfg.write_text(f"[publish]\nto = '{page}'\n[relations]\ncommand = {command}\n")
    out = tools.publish(
        config=cfg, home=demo_home(tmp_path), page_path=tmp_path / "kept.html", tz="UTC"
    )
    assert out["relations"]["bytes"] == (tmp_path / "sent.html").stat().st_size
    assert "relations-data" in (tmp_path / "sent.html").read_text()
    assert "relations-data" not in page.read_text()


@pytest.mark.parametrize("to", ["", "box:/srv/relations.html"])
def test_each_page_goes_to_the_publisher_given_for_it(tmp_path, monkeypatch, to):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    cfg, got = tmp_path / "config.toml", []
    cfg.write_text(f"[relations]\nto = '{to}'\n")

    def sends(what):
        return lambda page, to: got.append((what, page.name, to)) or what

    out = tools.publish(
        publisher=sends("report"),
        relations_publisher=sends("relations"),
        config=cfg,
        home=demo_home(tmp_path),
        page_path=tmp_path / "kept.html",
        tz="UTC",
    )
    assert got == [("report", "kept.html", ""), ("relations", "relations.html", to)]
    assert (out["to"], out["relations"]["to"]) == ("report", "relations")


def test_a_publisher_for_the_report_is_never_handed_the_relations_page(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    got = []
    out = tools.publish(
        publisher=lambda page, to: got.append(page.name) or "there",
        config=tmp_path / "none.toml",
        home=demo_home(tmp_path),
        page_path=tmp_path / "kept.html",
        tz="UTC",
    )
    assert got == ["kept.html"] and "relations" not in out


@pytest.mark.parametrize(
    ("table", "says"),
    [
        ("to = 'x.html'\ncommand = ['send', '{page}']", "both to and command"),
        ("command = 'send {page}'", "list of strings"),
        ("command = ['send']", "must name the page"),
        ("command = ['no-such-program-here', '{page}']", "there is no program"),
    ],
)
def test_a_relations_command_that_cannot_send_the_page_is_refused_first(
    tmp_path, monkeypatch, table, says
):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    cfg, page = tmp_path / "config.toml", tmp_path / "out" / "index.html"
    cfg.write_text(f"[publish]\nto = '{page}'\n[relations]\n{table}\n")
    with pytest.raises(ValueError, match=says):
        tools.publish(config=cfg, home=demo_home(tmp_path), page_path=tmp_path / "k.html")
    assert not page.exists()


def test_publish_gives_the_relations_page_the_reports_console_store(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    cfg = tmp_path / "config.toml"
    page, beside = tmp_path / "out" / "index.html", tmp_path / "out" / "relations.html"
    cfg.write_text(
        f"[publish]\nto = '{page}'\nconsole = '/api/nest'\n[relations]\nto = '{beside}'\n"
    )
    tools.publish(
        config=cfg, home=demo_home(tmp_path), page_path=tmp_path / "kept.html", tz="UTC"
    )
    config = config_of(beside.read_text())
    assert config["console"]["url"] == "/api/nest"
    assert config["approvals"]["label"] == "Approvals"


def test_publish_gives_the_inbox_the_questions_the_report_drew(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from fixtures import assistant, user, write_transcript

    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))

    def ago(minutes):
        then = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        return then.isoformat().replace("+00:00", "Z")

    home = demo_home(tmp_path)
    write_transcript(
        home,
        "/w/demo",
        "s9",
        [
            user("Fix the build. Why is CI slow?", at=ago(30), session="s9", uuid="p1"),
            assistant("Because the cache was cold.", at=ago(29), session="s9"),
        ],
    )
    cfg = tmp_path / "config.toml"
    page, beside = tmp_path / "out" / "index.html", tmp_path / "out" / "relations.html"
    cfg.write_text(
        f"[publish]\nto = '{page}'\nquestions = true\n"
        f"[relations]\nto = '{beside}'\nentry = 'inbox'\nquestions_page = '/all/#questions'\n"
    )
    tools.publish(config=cfg, home=home, page_path=tmp_path / "kept.html", tz="UTC")
    config = config_of(beside.read_text())
    answers = config["answers"]
    assert answers["unread"] == len(answers["rows"]) <= answers["asked"]
    asked = {row["q"]: row for row in answers["rows"]}
    assert asked["Why is CI slow?"]["a"] == "Because the cache was cold."
    assert asked["Why is CI slow?"]["id"] and asked["Why is CI slow?"]["rev"]
    assert config["questions_href"] == "/all/#questions"
    # the same number the report's own register shows
    shown = re.search(r"<b>(\d+)</b> <span>unread</span>", page.read_text())
    assert int(shown.group(1)) == answers["unread"]


def test_publish_without_the_table_sends_one_page(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    out = tools.publish(
        to=str(tmp_path / "index.html"),
        home=demo_home(tmp_path),
        page_path=tmp_path / "kept.html",
        tz="UTC",
    )
    assert "relations" not in out and not (tmp_path / "relations.html").exists()


def test_one_command_writes_a_page_with_a_graph_in_it(tmp_path, monkeypatch, capsys):
    from fixtures import ALIVE

    from crowsnest import registry
    from crowsnest.__main__ import main

    monkeypatch.setattr(registry, "pid_alive", lambda pid: pid in ALIVE)
    monkeypatch.setattr(
        tools,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: pid in ALIVE, **kw),
    )
    out = tmp_path / "map.html"
    main(["relations", "--home", str(demo_home(tmp_path)), "--page", str(out)])
    assert "wrote the relations page" in capsys.readouterr().out
    page = out.read_text()
    data = page.split('id="relations-data">', 1)[1].split("</script>", 1)[0]
    found = json.loads(data)
    labels = {n["data"]["label"] for n in found["nodes"] if n["type"] == "session"}
    assert labels == {"fixer", "parser", "shipper"}
    # `shipper` is waiting on its person in the registry: that is a link to the owner.
    waiting = next(n["id"] for n in found["nodes"] if n["data"].get("label") == "shipper")
    assert (waiting, R.OWNER_ID) in links_of(found, "waits_on_owner")
    # and the summary form of the same command names the kinds
    main(["relations", "--home", str(demo_home(tmp_path))])
    printed = capsys.readouterr().out
    assert "waits_on_owner" in printed and "session" in printed


# --------------------------------------------------------------------------------------
# What an adversarial review broke, and must stay fixed
# --------------------------------------------------------------------------------------


def test_a_chain_rule_stops_at_a_hub_on_every_hop():
    # One dispatcher messages thirty sessions and each answers: without the guard on the
    # first hop that is 30 x 29 "reaches" links through the dispatcher.
    hub = [R.link("messaged", "s:boss", f"s:w{i}") for i in range(30)]
    back = [R.link("messaged", f"s:w{i}", "s:boss") for i in range(30)]
    chain = [R.link("messaged", "s:a", "s:b"), R.link("messaged", "s:b", "s:c")]
    rule = R.Rule("reaches", ("messaged",), closure=True)
    derived, skipped = R.infer(hub + back + chain, rules=[rule])
    assert [(d["source"], d["target"]) for d in derived] == [("s:a", "s:c")]
    assert {"rule": "reaches", "node": "s:boss", "fanout": 30} in skipped


def test_a_dense_layered_graph_stays_cheap():
    import time
    from itertools import pairwise

    layers = [[f"s:{d}-{i}" for i in range(8)] for d in range(8)]
    links = [
        R.link("messaged", a, b)
        for upper, lower in pairwise(layers)
        for a in upper
        for b in lower
    ]
    began = time.perf_counter()
    derived, _ = R.infer(links, rules=[R.Rule("reaches", ("messaged",), closure=True)])
    assert time.perf_counter() - began < 5
    assert derived and all(d["data"]["paths"] <= R.TRAIL_LIMIT for d in derived)


def test_two_readers_of_one_link_make_one_link_that_keeps_both():
    def events(rows):
        yield R.link(
            "messaged",
            "session:a1",
            "session:b2",
            confidence="observed",
            by="events",
            at="2026-01-01T10:00:00Z",
            count=2,
        )

    def transcripts(rows):
        yield R.link(
            "messaged",
            "session:a1",
            "session:b2",
            confidence="recorded",
            by="transcripts",
            at="2026-01-01T11:00:00Z",
            count=3,
        )

    doc = R.relations(ROWS, sources=[*R.dflt_sources(), events, transcripts], as_of=AS_OF)
    (found,) = [f for f in doc["links"] if f["type"] == "messaged"]
    assert found["data"]["count"] == 5 and found["data"]["confidence"] == "recorded"
    assert found["data"]["at"] == "2026-01-01T11:00:00Z"
    assert found["data"]["by"] == "events+transcripts"


def test_an_old_ask_still_outranks_work_that_is_going_on():
    asked = needs("question", "which one?", said="2025-12-01T00:00:00+00:00")
    rows = [
        row("a1", "old", verdict=asked),
        row("b2", "busy", status="busy", verdict={"group": "working", "reason": "Bash"}),
    ]
    doc = R.relations(rows, as_of=AS_OF)
    old = node_of(doc, "session:a1")["data"]["interest"]
    assert old > node_of(doc, "session:b2")["data"]["interest"]


def test_a_new_link_type_from_a_rule_or_a_reader_is_described_not_dropped():
    def serves(rows):
        yield R.node("doc", "app:x", "an app")
        yield R.link("serves", "repo:i2mint/mergeset", "doc:app:x", confidence="recorded")

    rule = R.Rule("touches_app", ("works_on", "serves"))
    doc = R.relations(
        ROWS,
        sources=[*R.dflt_sources(), serves],
        rules=[*R.DFLT_RULES, rule],
        as_of=AS_OF,
    )
    types = doc["graph"]["types"]["link"]
    assert types["serves"]["how"] == "read" and types["touches_app"]["how"] == "derived"
    assert ("session:a1", "doc:app:x") in links_of(doc, "touches_app")


def test_a_callers_interest_is_final_for_every_node():
    doc = graph(interest=lambda found: 0.5 if found["type"] == "session" else 0.1)
    assert {n["data"]["interest"] for n in doc["nodes"] if n["type"] != "session"} == {
        0.1
    }


def test_a_shared_reference_is_one_two_sessions_point_at():
    doc = graph()
    shared = node_of(doc, "issue:i2mint/mergeset#7")["data"]["interest"]
    lone_rows = [ROWS[2]]
    alone = R.relations(lone_rows, as_of=AS_OF)
    assert shared > node_of(alone, "issue:i2mint/mergeset#7")["data"]["interest"]


def test_the_relations_page_never_lands_on_the_report(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    cfg = tmp_path / "config.toml"
    out = tmp_path / "out"
    out.mkdir()
    page = out / "index.html"
    # the same file: refused before anything is rendered or sent
    cfg.write_text(f"[publish]\nto = '{page}'\n[relations]\nto = '{page}'\n")
    with pytest.raises(ValueError, match="report's own destination"):
        tools.publish(config=cfg, home=demo_home(tmp_path), page_path=tmp_path / "k.html")
    assert not page.exists()
    # a directory: the relations page takes its own name there
    cfg.write_text(f"[publish]\nto = '{page}'\n[relations]\nto = '{out}'\n")
    sent = tools.publish(
        config=cfg, home=demo_home(tmp_path), page_path=tmp_path / "k.html", tz="UTC"
    )
    assert sent["relations"]["to"].endswith("relations.html")
    assert "relations-data" not in page.read_text()
    assert "relations-data" in (out / "relations.html").read_text()


def test_extra_sources_add_to_the_default_readers(tmp_path):
    def published(rows):
        yield R.node("doc", "annals:x", "Report")
        yield R.link("mentions", "session:a1", "doc:annals:x", confidence="recorded")

    doc = tools.relations(
        rows=ROWS,
        home=demo_home(tmp_path),
        since="",
        lineage_path=tmp_path / "lineage.jsonl",
        events_path=tmp_path / "events.jsonl",
        extra_sources=[published],
        as_of=AS_OF,
    )
    assert ("session:a1", "doc:annals:x") in links_of(doc, "mentions")
    assert links_of(doc, "works_in")  # the default readers still ran


def test_a_score_is_a_number_between_nought_and_one_whatever_was_returned():
    doc = graph(interest=lambda found: float("nan"))
    assert {n["data"]["interest"] for n in doc["nodes"]} == {0.0}
    json.loads(json.dumps(doc, allow_nan=False))


def test_one_repository_is_one_node_however_its_name_is_cased():
    rows = [
        row(
            "a1",
            "parser",
            links=[
                {
                    "type": "issue",
                    "url": "https://github.com/I2mint/Mergeset/issues/7",
                    "text": "#7",
                }
            ],
        )
    ]
    doc = R.relations(rows, as_of=AS_OF)
    assert [n["id"] for n in doc["nodes"] if n["type"] == "repo"] == [
        "repo:i2mint/mergeset"
    ]


def test_nav_takes_a_page_or_a_web_address_and_nothing_else():
    page = render_relations_page(
        graph(),
        nav=[
            ("All", "/all/"),
            ("Bad", "javascript:alert(1)"),
            ("Web", "https://example.org/"),
        ],
    )
    assert 'href="/all/"' in page and 'href="https://example.org/"' in page
    assert "javascript:alert" not in page.split("<script", 1)[0]


def test_a_spawn_line_records_where_a_session_works_and_whom_it_reports_to(tmp_path):
    """#219: `work` and `reports_to` on the spawn line, read back by `from_spawns`."""
    from pathlib import Path

    from crowsnest import lineage

    path = tmp_path / "lineage.jsonl"
    lineage.record_spawn(
        "w1", child_session_id="b2", lineage_path=path, environ={},
        work={"cwd": Path("/w/app"), "add_dirs": [Path("/w/lib")], "permission_mode": "plan"},
        reports_to="lead", reports_to_id="a1",
    )  # fmt: skip
    lineage.record_spawn("w2", child_session_id="c3", lineage_path=path, environ={})
    (rec,) = lineage.spawn_records(lineage_path=path)  # w2 recorded neither
    lib = str(Path("/w/lib"))  # a Path is written as its text, as the platform spells it
    assert rec["reports_to_id"] == "a1" and rec["work"]["add_dirs"] == [lib]
    live = [
        {"session_id": "a1", "label": "lead", "cwd": "/w/lead"},
        {"session_id": "b2", "label": "w1", "cwd": "/w/app"},
    ]
    rec = {**rec, "work": {**rec["work"], "add_dirs": ["/w/lib"]}}  # one spelling below
    doc = R.relations(live, sources=R.dflt_sources(spawns=[rec]), rules=R.DFLT_RULES)
    kinds = {(f["type"], f["source"], f["target"]) for f in doc["links"]}
    assert ("reports_to", "session:b2", "session:a1") in kinds
    assert ("added_dir", "session:b2", "folder:/w/lib") in kinds
    assert all(f["type"] in R.LINK_TYPES for f in doc["links"])


def test_a_revive_keeps_what_an_earlier_line_said():
    first = {"session_id": "k1", "name": "kid", "reports_to": "lead",
             "work": {"add_dirs": ["/w/lib"]}}  # fmt: skip
    revived = {"session_id": "k1", "name": "kid", "work": {"cwd": "/w/app"}}
    rows = [{"session_id": "a1", "label": "lead"}, {"session_id": "k1", "label": "kid"}]
    found = {
        (e["type"], e["target"])
        for e in R.from_spawns([first, revived])(rows)
        if "source" in e
    }
    assert found == {("reports_to", "session:a1"), ("added_dir", "folder:/w/lib")}


def test_exited_sessions_are_not_brought_back_and_busy_folders_keep_their_pairs():
    old = [
        {"session_id": f"x{n}", "name": f"old{n}", "work": {"cwd": "/w/app", "add_dirs": ["/w/s"]},
         "reports_to": "lead"}
        for n in range(15)
    ]  # fmt: skip
    rows = [
        {"session_id": "a", "label": "a", "cwd": "/w/app"},
        {"session_id": "b", "label": "b", "cwd": "/w/app"},
    ]
    as_of = "2026-01-01T00:00:00+00:00"
    with_old = R.relations(rows, sources=R.dflt_sources(spawns=old), as_of=as_of)
    without = R.relations(rows, sources=R.dflt_sources(), as_of=as_of)
    assert with_old == without


def test_an_added_folder_shared_by_many_is_no_mesh():
    rows = [{"session_id": f"s{n}", "label": f"s{n}", "cwd": f"/w/{n}"} for n in range(5)]
    recs = [{"session_id": f"s{n}", "name": f"s{n}", "work": {"add_dirs": ["/skills"]}}
            for n in range(5)]  # fmt: skip
    doc = R.relations(rows, sources=R.dflt_sources(spawns=recs))
    assert not [f for f in doc["links"] if f["type"] == "same_folder"]


def test_spawn_lines_without_the_new_fields_leave_the_graph_as_it_was(tmp_path):
    from crowsnest import lineage

    path = tmp_path / "lineage.jsonl"
    lineage.record_spawn("w2", child_session_id="c3", lineage_path=path, environ={})
    assert lineage.spawn_records(lineage_path=path) == []


def test_reports_to_is_kept_only_when_it_is_not_the_parent_and_never_guessed():
    from crowsnest import lineage

    same = lineage.spawn_event("kid", parent={"name": "boss"}, reports_to="boss")
    assert "reports_to" not in same and "work" not in same
    rec = {"session_id": "b2", "name": "w1", "reports_to": "lead"}
    two = [{"session_id": "a1", "label": "lead"}, {"session_id": "a2", "label": "lead"},
           {"session_id": "b2", "label": "w1"}]  # fmt: skip
    gone = [{"session_id": "b2", "label": "w1"}]
    for rows in (two, gone):
        assert not [
            e for e in R.from_spawns([rec])(rows) if e.get("type") == "reports_to"
        ]
    # the id resolved at spawn time wins over a name now carried by two
    with_id = {**rec, "reports_to_id": "a2"}
    (found,) = [e for e in R.from_spawns([with_id])(two) if e.get("type") == "reports_to"]
    assert found["target"] == "session:a2"


def test_waits_on_is_drawn_for_an_unanswered_ask_and_only_until_the_answer():
    rows = [row("a1", "boss"), row("b2", "w1"), row("c3", "w2")]
    ask = {"event": "message", "from": "boss", "name": "w1", "at": "2026-01-01T10:00:00Z"}
    plain = R.from_events([ask])(rows)
    assert not [e for e in plain if e["type"] == "waits_on"]  # no marker, no wait

    ask = {**ask, "expects_reply": True}
    other = {**ask, "name": "w2"}
    waits = lambda log: sorted(
        (e["source"], e["target"], e["data"]["confidence"], e["data"]["at"])
        for e in R.from_events(log)(rows)
        if e["type"] == "waits_on"
    )
    assert waits([ask, other]) == [
        ("session:a1", "session:b2", "recorded", "2026-01-01T10:00:00Z"),
        ("session:a1", "session:c3", "recorded", "2026-01-01T10:00:00Z"),
    ]
    reply = {
        "event": "message",
        "from": "w1",
        "name": "boss",
        "at": "2026-01-01T10:05:00Z",
    }
    assert [t for _, t, *_ in waits([ask, other, reply])] == ["session:c3"]
    # an answer from before the ask answers nothing; a newer ask waits again
    early = {**reply, "at": "2026-01-01T09:00:00Z"}
    assert [t for _, t, *_ in waits([early, ask])] == ["session:b2"]
    again = {**ask, "at": "2026-01-01T11:00:00Z"}
    assert [t for _, t, *_ in waits([ask, reply, again])] == ["session:b2"]
    # a session that is not live is left out, as for every event link
    assert waits([{**ask, "name": "gone"}]) == []


def test_a_reply_clears_the_ask_when_the_askers_label_is_shared():
    """#410.2: the sender's id on the message line decides which session asked."""
    from crowsnest.relations import from_events

    rows = [
        {"session_id": "L-tw", "label": "lookout", "home": "tw"},
        {"session_id": "L-iq", "label": "lookout", "home": "iq"},
        {"session_id": "w1", "label": "w1", "home": "tw"},
    ]
    ask = {"event": "message", "from": "lookout", "from_id": "L-iq", "name": "w1",
           "session_id": "w1", "expects_reply": True, "at": "2026-01-01T10:00:00Z"}  # fmt: skip
    back = {"event": "message", "from": "w1", "from_id": "w1", "name": "lookout",
            "session_id": "L-iq", "at": "2026-01-01T10:05:00Z"}  # fmt: skip
    waits = lambda log: [
        (e["source"], e["target"])
        for e in from_events(log)(rows)
        if e["type"] == "waits_on"
    ]
    assert waits([ask]) == [("session:L-iq", "session:w1")]  # not tw's lookout
    assert waits([ask, back]) == []


def test_an_id_on_the_message_line_that_is_no_row_here_is_no_one_not_the_labels_other_bearer():
    rows = [{"session_id": "L-tw", "label": "lookout", "home": "tw"},
            {"session_id": "w1", "label": "w1", "home": "tw"}]  # fmt: skip
    ask = {"event": "message", "from": "lookout", "from_id": "L-gone", "name": "w1",
           "session_id": "w1", "expects_reply": True, "at": "2026-01-01T10:00:00Z"}  # fmt: skip
    assert list(R.from_events([ask])(rows)) == []


def test_rows_with_no_id_and_no_name_are_sessions_of_their_own():
    rows = [
        {"cwd": "/a"},
        {"cwd": "/b"},
        {"cwd": "/b", "pid": 7},
        {"cwd": "/b", "pid": 7, "home": "server"},
        {"session_id": "a1", "label": "w1"},
    ]
    nameless = {"event": "message", "name": "w1", "at": AS_OF}
    doc = R.relations(rows, sources=R.dflt_sources(events=[nameless]))
    assert len([n for n in doc["nodes"] if n["type"] == "session"]) == 5
    assert not [e for e in doc["links"] if e["type"] == "messaged"]


@pytest.mark.parametrize("odd", ["needs_you", ["needs_you"], 3, None])
def test_a_malformed_field_costs_that_field_not_the_page(odd):
    ref = {"type": "issue", "url": "https://github.com/o/r/issues/1"}
    row = {"session_id": "a", "label": "a", "verdict": odd, "links": odd}
    mixed = {"session_id": "b", "label": "b", "links": [odd, ref]}
    asks = {"session_id": "c", "verdict": {"group": "needs_you", "asks": odd}}
    lines = R.from_action_lines(lambda row: "Approve it.")
    doc = R.relations([row, mixed, asks], sources=[*R.dflt_sources(), lines])
    ids = {n["id"] for n in doc["nodes"]}
    assert {"session:a", "session:b", "issue:o/r#1"} <= ids


@pytest.mark.parametrize(("length", "short"), [(18, 0), (19, 1), (40, 22)])
def test_a_chain_cut_at_the_depth_limit_is_said(length, short):
    """``MAX_CLOSURE_DEPTH`` walks after the first reach 17 up; a session 18 up is lost."""
    links = [R.link("spawned", f"s:{i:02}", f"s:{i + 1:02}") for i in range(length - 1)]
    rule = R.Rule("descends_from", ("~spawned",), closure=True)
    derived, skipped = R.infer(links, rules=[rule])
    found = {(d["source"], d["target"]) for d in derived}
    last = f"s:{length - 1:02}"
    assert ((last, "s:00") in found) == (not short)
    assert [s["nodes"] for s in skipped] == ([short] if short else [])
    assert all(s["depth"] == R.MAX_CLOSURE_DEPTH for s in skipped)


def test_half_a_character_does_not_cost_the_page():
    odd = {**row("a", "a"), "label": "x\ud800y", "cwd": "/w/\udfff"}
    doc = R.relations([odd])
    render_relations_page(doc).encode("utf-8")
    json.dumps(doc, ensure_ascii=False).encode("utf-8")
    assert "x\ufffdy" in {n["data"].get("label") for n in doc["nodes"]}
