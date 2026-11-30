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
        assistant(f"Because the cache was cold. {secret}", at=ago(29), session=sid, uuid="r1"),
    ]
    if bridge:
        records.insert(0, {"type": "bridge-session", "sessionId": sid, "bridgeSessionId": bridge})
    transcript(home, sid, *records)


def config(tmp_path, *, pages=True, to=None, href="/cn/sessions/"):
    out = tmp_path / "sent"
    cfg = tmp_path / "config.toml"
    lines = [f"[publish]\nto = '{tmp_path / 'out' / 'index.html'}'\nquestions = true\n", "[questions]\n"]
    if pages:
        lines.append(f"pages = true\npages_to = '{to or out}'\npages_href = '{href}'\n")
    cfg.write_text("".join(lines))
    return cfg, out


def run(tmp_path, monkeypatch, cfg):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    return tools.publish(
        config=cfg, home=tmp_path / "claude", page_path=tmp_path / "kept.html", tz="UTC",
        pages_root=tmp_path / "staged",
    )


def test_a_card_opens_its_session_on_the_turn_of_the_question(tmp_path, monkeypatch):
    unread_session(tmp_path / "claude")
    cfg, out = config(tmp_path)
    result = run(tmp_path, monkeypatch, cfg)
    assert result["pages"]["written"] == 1 and result["pages"]["removed"] == 0
    sent = (out / "away.html").read_text()
    assert 'id="t-p1"' in sent and "<script" not in sent
    card = (tmp_path / "out" / "index.html").read_text()
    assert 'href="/cn/sessions/away.html#t-p1"' in card and ">read at the answer</a>" in card


def test_a_session_with_nothing_unread_has_no_page_and_loses_it_when_read(tmp_path, monkeypatch):
    home = tmp_path / "claude"
    unread_session(home)
    cfg, out = config(tmp_path)
    run(tmp_path, monkeypatch, cfg)
    assert (out / "away.html").exists()
    # the person types again in that session: its answer is probably read
    path = next((home / "projects").glob("*/away.jsonl"))
    with path.open("a") as f:
        f.write(
            '{"type":"user","sessionId":"away","cwd":"/w/demo","timestamp":"'
            + ago(5)
            + '","uuid":"p2","message":{"role":"user","content":"thanks"}}\n'
        )
    again = run(tmp_path, monkeypatch, cfg)
    assert again["pages"]["written"] == 0 and again["pages"]["removed"] == 1
    assert not (out / "away.html").exists()
    assert "read at the answer" not in (tmp_path / "out" / "index.html").read_text()


def test_nothing_is_rendered_unless_pages_are_on(tmp_path, monkeypatch):
    unread_session(tmp_path / "claude")
    cfg, out = config(tmp_path, pages=False)
    result = run(tmp_path, monkeypatch, cfg)
    assert "pages" not in result and not out.exists() and not (tmp_path / "staged").exists()


def test_a_page_of_a_session_needs_a_destination_and_an_address(tmp_path):
    from crowsnest.config import questions_settings

    cfg = tmp_path / "c.toml"
    for body in ("pages = true\n", "pages = true\npages_to = '/x'\n", "pages = true\npages_href = '/a/'\n"):
        cfg.write_text("[questions]\n" + body)
        with pytest.raises(ValueError, match="pages = true needs pages_to"):
            questions_settings(path=cfg)
    cfg.write_text("[questions]\npages = true\npages_to = '/x'\npages_href = 'javascript:1'\n")
    with pytest.raises(ValueError, match="pages_href must be"):
        questions_settings(path=cfg)


def test_a_credential_in_the_session_never_reaches_the_page(tmp_path, monkeypatch):
    secret = "ghp_" + "c" * 36
    unread_session(tmp_path / "claude", secret=secret)
    cfg, out = config(tmp_path)
    run(tmp_path, monkeypatch, cfg)
    assert secret not in (out / "away.html").read_text()


def test_a_card_of_an_exited_session_links_to_claude_ai_from_its_transcript(tmp_path):
    unread_session(tmp_path / "claude", bridge="cse_01Vz")
    found = questions.scan([_Home(tmp_path / "claude")], now=datetime.now(timezone.utc).timestamp(), cache_dir=tmp_path / "c")
    (row,) = questions.question_rows(found, now=datetime.now(timezone.utc).timestamp())
    assert row["session_url"] == "https://claude.ai/code/session_01Vz" and not row["alive"]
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
    (dest / "old.html").write_text("stale")
    from crowsnest import publish

    question_pages.write(
        {"s1": {"transcript": "t", "focus": "p1"}}, root=root, render=lambda path, focus: f"<p>{focus}</p>"
    )
    publish.sync_dir(root, str(dest))
    assert (dest / "s1.html").read_text() == "<p>p1</p>"
    assert not (dest / "old.html").exists() and (dest / "keep.txt").read_text() == "not mine"
    assert oct((root / "s1.html").stat().st_mode & 0o777) == "0o600"


def test_a_hostile_session_id_is_not_a_file_name(tmp_path):
    rows = [{"session_id": "../../etc/x", "prompt_uuid": "p1", "home": ""}]
    marks = [{"probably_unread": True, "shown": ""}]
    assert question_pages.wanted(rows, marks, locate=lambda r: tmp_path) == {}


def test_the_rsync_command_deletes_only_what_it_filters_in(tmp_path):
    from crowsnest import publish

    argv = publish.rsync_dir_argv(tmp_path, "box:/srv/s")
    assert "--delete" in argv and "--include=*.html" in argv and "--exclude=*" in argv
    assert argv.index("--include=*.html") < argv.index("--exclude=*")
    assert argv[-1] == "box:/srv/s/" and demo_home  # the source and the target are directories
