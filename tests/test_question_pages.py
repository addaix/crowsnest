"""Read-only pages of the sessions that hold an unread answer (#235)."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, "tests")

from fixtures import assistant, demo_home, user
from test_questions import page, register, transcript

from crowsnest import question_pages, questions, tools


def ago(minutes):
    then = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return then.isoformat().replace("+00:00", "Z")


def unread_session(home, sid="away", *, bridge=None, secret=""):
    records = [
        user("Why is CI slow?", at=ago(30), session=sid, uuid="p1"),
        assistant(
            f"Because the cache was cold. {secret}", at=ago(29), session=sid, uuid="r1"
        ),
    ]
    if bridge:
        records.insert(
            0, {"type": "bridge-session", "sessionId": sid, "bridgeSessionId": bridge}
        )
    transcript(home, sid, *records)


def config(tmp_path, *, pages=True, to=None, href="/cn/sessions/"):
    out = tmp_path / "sent"
    cfg = tmp_path / "config.toml"
    lines = [
        f"[publish]\nto = '{tmp_path / 'out' / 'index.html'}'\nquestions = true\n",
        "[questions]\n",
    ]
    if pages:
        lines.append(f"pages = true\npages_to = '{to or out}'\npages_href = '{href}'\n")
    cfg.write_text("".join(lines))
    return cfg, out


def run(tmp_path, monkeypatch, cfg):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    return tools.publish(
        config=cfg,
        home=tmp_path / "claude",
        page_path=tmp_path / "kept.html",
        tz="UTC",
        pages_root=tmp_path / "staged",
    )


def test_a_card_opens_its_session_on_the_turn_of_the_question(tmp_path, monkeypatch):
    unread_session(tmp_path / "claude")
    cfg, out = config(tmp_path)
    result = run(tmp_path, monkeypatch, cfg)
    assert result["pages"]["written"] == 1
    sent = (out / "session-away.html").read_text()
    assert 'id="t-p1"' in sent and "<script" not in sent
    card = (tmp_path / "out" / "index.html").read_text()
    assert (
        'href="/cn/sessions/session-away.html#t-p1"' in card
        and ">read at the answer</a>" in card
    )


def test_a_session_with_nothing_unread_has_no_page_and_loses_it_when_read(
    tmp_path, monkeypatch
):
    home = tmp_path / "claude"
    unread_session(home)
    cfg, out = config(tmp_path)
    run(tmp_path, monkeypatch, cfg)
    assert (out / "session-away.html").exists()
    # the person types again in that session: its answer is probably read
    path = next((home / "projects").glob("*/away.jsonl"))
    with path.open("a") as f:
        f.write(
            '{"type":"user","sessionId":"away","cwd":"/w/demo","timestamp":"'
            + ago(5)
            + '","uuid":"p2","message":{"role":"user","content":"thanks"}}\n'
        )
    again = run(tmp_path, monkeypatch, cfg)
    assert again["pages"]["written"] == 0
    assert not (out / "session-away.html").exists()
    assert "read at the answer" not in (tmp_path / "out" / "index.html").read_text()


def test_nothing_is_rendered_unless_pages_are_on(tmp_path, monkeypatch):
    unread_session(tmp_path / "claude")
    cfg, out = config(tmp_path, pages=False)
    result = run(tmp_path, monkeypatch, cfg)
    assert (
        "pages" not in result and not out.exists() and not (tmp_path / "staged").exists()
    )


def test_a_page_of_a_session_needs_a_destination_and_an_address(tmp_path):
    from crowsnest.config import questions_settings

    cfg = tmp_path / "c.toml"
    for body in (
        "pages = true\n",
        "pages = true\npages_to = '/x'\n",
        "pages = true\npages_href = '/a/'\n",
    ):
        cfg.write_text("[questions]\n" + body)
        with pytest.raises(ValueError, match="pages = true needs pages_to"):
            questions_settings(path=cfg)
    cfg.write_text(
        "[questions]\npages = true\npages_to = '/x'\npages_href = 'javascript:1'\n"
    )
    with pytest.raises(ValueError, match="pages_href must be"):
        questions_settings(path=cfg)


def test_a_credential_in_the_session_never_reaches_the_page(tmp_path, monkeypatch):
    secret = "ghp_" + "c" * 36
    unread_session(tmp_path / "claude", secret=secret)
    cfg, out = config(tmp_path)
    run(tmp_path, monkeypatch, cfg)
    assert secret not in (out / "session-away.html").read_text()


def test_a_card_of_an_exited_session_links_to_claude_ai_from_its_transcript(tmp_path):
    unread_session(tmp_path / "claude", bridge="cse_01Vz")
    found = questions.scan(
        [_Home(tmp_path / "claude")],
        now=datetime.now(timezone.utc).timestamp(),
        cache_dir=tmp_path / "c",
    )
    (row,) = questions.question_rows(found, now=datetime.now(timezone.utc).timestamp())
    assert (
        row["session_url"] == "https://claude.ai/code/session_01Vz" and not row["alive"]
    )
    html = register(page([row]))
    assert 'href="https://claude.ai/code/session_01Vz"' in html and "exited" not in html
    assert questions.bridge_url("cse_<x>") == "" and questions.bridge_url("") == ""


class _Home:
    name = "main"

    def __init__(self, path):
        self.path = path


def test_the_pages_folder_is_replaced_whole_and_only_html_is_touched(tmp_path):
    root, dest = tmp_path / "staged", tmp_path / "dest"
    dest.mkdir()
    (dest / "keep.txt").write_text("not mine")
    (dest / "session-old.html").write_text("stale")
    (dest / "index.html").write_text("the report")
    from crowsnest import publish

    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}")
    question_pages.write(
        {"session-s1": {"transcript": str(transcript), "focus": "p1"}},
        root=root,
        render=lambda path, focus: f"<p>{focus}</p>",
    )
    publish.sync_dir(root, str(dest), pattern=question_pages.PATTERN)
    assert (dest / "session-s1.html").read_text() == "<p>p1</p>"
    assert not (dest / "session-old.html").exists()
    # the report beside the pages, and anything else, is never touched
    assert (dest / "index.html").read_text() == "the report"
    assert (dest / "keep.txt").read_text() == "not mine"
    if sys.platform != "win32":  # Windows has no owner-only mode bits to read back
        for made in (root / "session-s1.html", dest / "session-s1.html"):
            assert oct(made.stat().st_mode & 0o777) == "0o600"


def test_a_hostile_session_id_is_not_a_file_name(tmp_path):
    rows = [{"session_id": "../../etc/x", "prompt_uuid": "p1", "home": ""}]
    marks = [{"probably_unread": True, "shown": ""}]
    assert question_pages.wanted(rows, marks, locate=lambda r: tmp_path) == {}


def test_the_rsync_command_deletes_only_what_it_filters_in(tmp_path):
    from crowsnest import publish

    argv = publish.rsync_dir_argv(tmp_path, "box:/srv/s")
    assert "--delete" in argv and "--include=*.html" in argv and "--exclude=*" in argv
    assert argv.index("--include=*.html") < argv.index("--exclude=*")
    assert (
        argv[-1] == "box:/srv/s/" and demo_home
    )  # the source and the target are directories
    assert argv[-3] == "--"


def test_a_pages_destination_that_is_not_a_folder_of_its_own_is_refused(tmp_path):
    from crowsnest import publish

    for bad in ("", "-e", "host:", "host:/", "host:~", "/", "~"):
        with pytest.raises(ValueError, match="folder of its own"):
            publish.sync_dir(tmp_path, bad)


def test_pages_are_named_by_home_so_two_homes_never_share_one():
    assert question_pages.page_name("", "s") != question_pages.page_name("work", "s")
    assert question_pages.PATTERN == "session-*.html"


def test_only_a_page_that_was_made_gets_a_link(tmp_path):
    rows = [
        {"session_id": "a", "prompt_uuid": "p1", "home": ""},
        {"session_id": "b", "prompt_uuid": "p2", "home": ""},
    ]
    linked = question_pages.link(rows, ["session-a"], href="/s")
    assert (
        linked[0]["read_url"] == "/s/session-a.html#t-p1" and "read_url" not in linked[1]
    )


def test_a_shared_copy_carries_no_link_and_makes_no_page(tmp_path, monkeypatch):
    unread_session(tmp_path / "claude")
    cfg, _out = config(tmp_path)
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    made = tools.report(
        home=tmp_path / "claude",
        config=cfg,
        plain=True,
        questions=True,
        pages=True,
        pages_root=tmp_path / "staged",
        tz="UTC",
    )
    assert made["pages"] is None and "read at the answer" not in made["html"]
    assert not (tmp_path / "staged").exists()


def test_turning_pages_off_takes_the_old_ones_away(tmp_path, monkeypatch):
    unread_session(tmp_path / "claude")
    cfg, out = config(tmp_path)
    run(tmp_path, monkeypatch, cfg)
    (out / "index.html").write_text("kept")
    assert (out / "session-away.html").exists()
    cfg.write_text(
        f"[publish]\nto = '{tmp_path / 'out' / 'index.html'}'\nquestions = true\n"
        f"[questions]\npages_to = '{out}'\n"
    )
    off = run(tmp_path, monkeypatch, cfg)
    assert (
        not (out / "session-away.html").exists()
        and (out / "index.html").read_text() == "kept"
    )
    assert "read at the answer" not in (tmp_path / "out" / "index.html").read_text()
    assert off["pages"]["written"] == 0


def test_a_transcript_that_breaks_the_renderer_costs_one_page_not_the_run(tmp_path):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}")

    def render(path, focus):
        raise RecursionError("too deep")

    made = question_pages.write(
        {"session-a": {"transcript": str(transcript), "focus": ""}},
        root=tmp_path / "r",
        render=render,
    )
    assert made == {"written": [], "removed": 0, "failed": 1}
    assert not list((tmp_path / "r").glob("*.tmp"))


def test_an_unchanged_transcript_is_not_rendered_again(tmp_path):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}")
    calls = []

    def render(path, focus):
        calls.append(path)
        return "<p>x</p>"

    info = {"session-a": {"transcript": str(transcript), "focus": "p1"}}
    question_pages.write(info, root=tmp_path / "r", render=render)
    question_pages.write(info, root=tmp_path / "r", render=render)
    assert len(calls) == 1
    transcript.write_text("{} ")
    question_pages.write(info, root=tmp_path / "r", render=render)
    assert len(calls) == 2


def test_the_pages_address_must_be_https_or_a_path_and_the_destination_a_folder(tmp_path):
    from crowsnest.config import questions_settings

    cfg = tmp_path / "c.toml"
    for href in ("http://e.org/s/", "#x", "//e.org/s/", "javascript:1"):
        cfg.write_text(
            f"[questions]\npages = true\npages_to = '/x'\npages_href = '{href}'\n"
        )
        with pytest.raises(ValueError, match="pages_href must be"):
            questions_settings(path=cfg)
    cfg.write_text("[questions]\npages = true\npages_to = '-e'\npages_href = '/a/'\n")
    with pytest.raises(ValueError, match="pages_to must name a folder"):
        questions_settings(path=cfg)


def test_an_odd_remote_control_id_is_no_link():
    assert questions.bridge_url("cse_") == "" and questions.bridge_url("x_y") == ""
    assert questions.bridge_url("session_01Vz") == "https://claude.ai/code/session_01Vz"
