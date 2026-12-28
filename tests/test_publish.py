"""`crowsnest publish`: the route is the person's (a flag or `[publish]`), never the code's."""

from __future__ import annotations

import subprocess
import sys

import pytest
from fixtures import demo_home

from crowsnest import publish, tools
from crowsnest.config import PublishSettings, publish_settings


def test_remote_shapes():
    assert publish.is_remote("me@box:/srv/index.html")
    assert publish.is_remote("box:index.html")
    assert not publish.is_remote("~/Sync/index.html")
    assert not publish.is_remote("C:/page.html")
    assert not publish.is_remote("./a:b")
    assert publish.dflt_publisher("box:x") is publish.to_rsync
    assert publish.dflt_publisher("/tmp/x.html") is publish.to_path


def test_rsync_never_prompts():
    argv = publish.rsync_argv("/p/index.html", "box:/srv/x.html")
    assert argv[0] == "rsync" and argv[-2:] == ["/p/index.html", "box:/srv/x.html"]
    assert "BatchMode=yes" in argv[argv.index("-e") + 1]


def test_to_path_writes_whole_file_and_fills_a_directory(tmp_path):
    page = tmp_path / "page.html"
    page.write_text("<p>roster</p>")
    dest = tmp_path / "out" / "roster.html"
    assert publish.to_path(page, str(dest)) == str(dest)
    assert dest.read_text() == "<p>roster</p>"
    folder = tmp_path / "folder"
    folder.mkdir()
    assert publish.to_path(page, str(folder)) == str(folder / "index.html")
    assert not [p for p in folder.iterdir() if p.name.startswith(".")]


def test_command_publisher_substitutes_the_page(tmp_path):
    page = tmp_path / "page.html"
    page.write_text("x")
    dest = tmp_path / "copied.html"
    code = "import shutil,sys; shutil.copy(sys.argv[1], sys.argv[2])"
    send = publish.command_publisher([sys.executable, "-c", code, "{page}", str(dest)])
    send(page, "")
    assert dest.read_text() == "x"


def test_command_publisher_refuses_one_without_the_page():
    with pytest.raises(ValueError, match=r"\{page\}"):
        publish.command_publisher(["true"])


def test_a_failing_command_is_a_value_error(tmp_path):
    send = publish.command_publisher(
        [sys.executable, "-c", "import sys; sys.exit(3)", "{page}"]
    )
    with pytest.raises(ValueError, match="exited 3"):
        send(tmp_path / "p.html", "")


def test_publish_settings(tmp_path):
    cfg = tmp_path / "config.toml"
    assert publish_settings(path=cfg) == PublishSettings()
    cfg.write_text('[publish]\nto = "box:/srv/x.html"\n')
    assert publish_settings(path=cfg).to == "box:/srv/x.html"
    cfg.write_text('[publish]\ncommand = ["cp", "{page}", "/x"]\n')
    assert publish_settings(path=cfg).command == ("cp", "{page}", "/x")
    cfg.write_text('[publish]\nto = "a"\ncommand = ["cp", "{page}", "/x"]\n')
    with pytest.raises(ValueError, match="both"):
        publish_settings(path=cfg)
    cfg.write_text('[publish]\ndest = "a"\n')
    with pytest.raises(ValueError, match="has no dest"):
        publish_settings(path=cfg)


def test_publish_renders_and_delivers_through_the_seam(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    sent = {}

    def publisher(page, to):
        sent["html"] = page.read_text()
        return "somewhere"

    out = tools.publish(
        publisher=publisher,
        home=demo_home(tmp_path),
        page_path=tmp_path / "page.html",
        tz="UTC",
    )
    assert out["to"] == "somewhere" and out["bytes"] > 0
    assert sent["html"].lstrip().lower().startswith("<!doctype html")
    # The run's generation budget is said in the result, nothing skipped here (#221).
    assert out["generation_budget"]["skipped"] == 0


def test_publish_reads_the_config_file(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    cfg = tmp_path / "config.toml"
    dest = tmp_path / "synced" / "index.html"
    # A TOML literal string: a Windows path's backslashes are not escapes there.
    cfg.write_text(f"[publish]\nto = '{dest}'\n")
    out = tools.publish(
        config=cfg, home=demo_home(tmp_path), page_path=tmp_path / "page.html", tz="UTC"
    )
    assert out["to"] == str(dest) and dest.is_file()


def test_publish_without_a_destination_says_how_to_give_one(tmp_path):
    with pytest.raises(ValueError, match=r"\[publish\]"):
        tools.publish(config=tmp_path / "none.toml")


def test_a_console_url_publishes_the_page_with_its_buttons(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    cfg = tmp_path / "config.toml"
    cfg.write_text('[publish]\nconsole = " /api/crowsnest "\n')
    assert publish_settings(path=cfg).console == "/api/crowsnest"
    sent = {}

    def publisher(page, to):
        sent["html"] = page.read_text()
        return "somewhere"

    def send(**options):
        tools.publish(
            publisher=publisher,
            config=cfg,
            home=demo_home(tmp_path),
            page_path=tmp_path / "page.html",
            tz="UTC",
            **options,
        )
        return sent["html"]

    assert 'data-console-url="/api/crowsnest"' in send()
    assert 'data-console-url="/elsewhere"' in send(console="/elsewhere")
    static = send(console="")
    assert "data-console-url" not in static and 'class="console"' not in static
    cfg.write_text("[publish]\nconsole = 3\n")
    with pytest.raises(ValueError, match="console must be a string"):
        publish_settings(path=cfg)


def test_a_dropped_connection_is_tried_once_more_and_a_wrong_command_is_not(monkeypatch):
    codes, slept = [255, 0], []

    def fake_run(args, **_):
        return subprocess.CompletedProcess(
            args, codes.pop(0), "", "unexpected end of file"
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert publish.attempt(["rsync"], sleep=slept.append).returncode == 0
    assert slept == [publish.RETRY_PAUSE]
    codes[:] = [23, 0]
    assert (
        publish.attempt(["rsync"], sleep=slept.append).returncode == 23
    )  # not transient
    codes[:] = [255, 255, 0]
    assert publish.attempt(["rsync"], sleep=lambda s: None).returncode == 255  # one retry


@pytest.mark.skipif(sys.platform == "win32", reason="no ssh control sockets on Windows")
def test_ssh_shares_one_connection_under_the_data_dir(tmp_path):
    ssh = publish.ssh_command(control_dir=tmp_path / "ssh")
    assert "BatchMode=yes" in ssh and "ControlMaster=auto" in ssh
    assert f"ControlPath={tmp_path / 'ssh'}/%C" in ssh
    assert (tmp_path / "ssh").is_dir()
    spaced = publish.ssh_command(control_dir=tmp_path / "a b")
    assert "ControlMaster" not in spaced


def test_a_run_leaves_a_record_of_how_long_it_took_and_what_moment_it_shows(
    tmp_path, monkeypatch
):
    import json

    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    out = tools.publish(
        to=str(tmp_path / "index.html"),
        home=demo_home(tmp_path),
        page_path=tmp_path / "kept" / "index.html",
        tz="UTC",
    )
    run = json.loads((tmp_path / "kept" / publish.STATUS_NAME).read_text())
    assert run["made_at"] == out["made_at"] and run["seconds"] == out["seconds"] >= 0
    found = publish.state(tmp_path / "kept")
    assert found["known"] and not found["stale"]


def test_a_stale_page_is_said_once_and_loudly_and_its_recovery_once(tmp_path):
    from datetime import datetime, timedelta, timezone

    from crowsnest import watch

    at = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    publish.record_run(
        tmp_path,
        made_at="2026-01-01T08:42:00+00:00",
        started_at=at - timedelta(hours=3, minutes=18),
        finished_at=at,
    )
    said = publish.staleness_event(tmp_path, now=at + timedelta(minutes=1))
    assert said["event"] == "page_stale" and "3 h 19 min ago" in said["detail"]
    assert "its last run took 3 h 18 min" in said["detail"]
    # until the line is in the log it is offered again; once told, it is not
    assert publish.staleness_event(tmp_path, now=at + timedelta(minutes=2)) is not None
    publish.told(tmp_path, said)
    assert publish.staleness_event(tmp_path, now=at + timedelta(minutes=2)) is None
    # the lookout's stream carries it as a loud line
    line = watch.hook_event(said)
    assert line["kind"] == "stale" and "stale" in watch.LOUD_KINDS
    assert watch.kinds_of("loud") >= {"stale"}
    # a run that catches up is said once too, and is not loud
    publish.record_run(
        tmp_path,
        made_at="2026-01-01T12:05:00+00:00",
        started_at=at + timedelta(minutes=5),
        finished_at=at + timedelta(minutes=6),
    )
    back = publish.staleness_event(tmp_path, now=at + timedelta(minutes=7))
    assert back["event"] == "page_fresh"
    assert watch.hook_event(back)["kind"] == "fresh" and "fresh" not in watch.LOUD_KINDS
    publish.told(tmp_path, back)
    assert publish.staleness_event(tmp_path, now=at + timedelta(minutes=8)) is None


def test_nothing_published_yet_is_not_called_stale(tmp_path):
    assert publish.staleness_event(tmp_path) is None
    assert publish.state(tmp_path) == {"known": False, "stale": False}


def test_slow_runs_back_to_back_are_stale_once_not_at_every_run(tmp_path):
    """Runs of forty minutes each: the page is never current. That is one stale line,
    not a stale and a fresh at every run."""
    from datetime import datetime, timedelta, timezone

    at = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    lines = []
    for run in range(4):
        began = at + timedelta(minutes=40 * run)
        publish.record_run(
            tmp_path,
            made_at=began.isoformat(),
            started_at=began,
            finished_at=began + timedelta(minutes=40),
        )
        for minute in range(40, 80, 2):  # the courier ticks while the next run goes on
            said = publish.staleness_event(
                tmp_path, now=began + timedelta(minutes=minute)
            )
            if said:
                publish.told(tmp_path, said)
                lines.append(said["event"])
    assert lines == ["page_stale"]
    # and quick runs back to back are never stale at all
    quick = tmp_path / "quick"
    for run in range(6):
        began = at + timedelta(minutes=12 * run)
        publish.record_run(
            quick,
            made_at=began.isoformat(),
            started_at=began,
            finished_at=began + timedelta(minutes=12),
        )
        for minute in range(12, 24, 2):
            assert (
                publish.staleness_event(quick, now=began + timedelta(minutes=minute))
                is None
            )


def test_a_record_of_the_wrong_shape_is_unknown_not_a_crash(tmp_path):
    for text in (
        "[]",
        "{}",
        '{"made_at": null}',
        '{"made_at": "soon", "seconds": "x"}',
        "not json",
    ):
        (tmp_path / publish.STATUS_NAME).write_text(text)
        assert publish.state(tmp_path)["known"] is False
        assert publish.staleness_event(tmp_path) is None


def test_the_courier_writes_the_stale_line_into_the_event_log_once(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timedelta, timezone

    from crowsnest import courier
    from crowsnest.paths import data_dir

    monkeypatch.setattr(courier, "tick", lambda remote, **kw: {"in": 0})
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"[courier]\nremote = '{tmp_path / 'db'}'\n")
    long_ago = datetime.now(timezone.utc) - timedelta(hours=5)
    publish.record_run(
        data_dir() / "publish",
        made_at=long_ago.isoformat(),
        started_at=long_ago,
        finished_at=long_ago + timedelta(minutes=1),
    )
    log = tmp_path / "events.jsonl"
    first = tools.courier(config=cfg, events_path=log)
    second = tools.courier(config=cfg, events_path=log)
    assert first["page"] == "page_stale" and "page" not in second
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    assert [line["event"] for line in lines] == ["page_stale"]
    assert "5 h" in lines[0]["detail"]


# --- coverage lane: a failed copy leaves no half page, and the helpers fail soft ------


def test_a_failed_copy_leaves_neither_a_partial_page_nor_its_temp_file(tmp_path):
    dest = tmp_path / "out" / "page.html"
    missing = (
        tmp_path / "no-such-page.html"
    )  # reading it fails after the temp file exists
    with pytest.raises(OSError):
        publish.to_path(missing, str(dest))
    assert not dest.exists()
    assert list((tmp_path / "out").iterdir()) == []


@pytest.mark.skipif(
    sys.platform == "win32", reason="no ssh control sockets or fcntl locks on Windows"
)
def test_ssh_keeps_one_connection_per_host_except_where_it_cannot(tmp_path):
    ctrl = tmp_path / "ssh"
    assert "ControlMaster" in publish.ssh_command(control_dir=ctrl) and ctrl.is_dir()
    spaced = tmp_path / "a b"
    assert "ControlMaster" not in publish.ssh_command(
        control_dir=spaced
    )  # rsync splits -e
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert "ControlMaster" not in publish.ssh_command(control_dir=blocker / "sub")


def test_publishing_over_rsync_names_the_missing_tool(tmp_path, monkeypatch):
    monkeypatch.setattr(publish.shutil, "which", lambda name: None)
    page = tmp_path / "p.html"
    page.write_text("x")
    with pytest.raises(ValueError, match="needs rsync"):
        publish.to_rsync(page, "me@host:/srv/p.html")
    with pytest.raises(ValueError, match="needs rsync"):
        publish.sync_dir(tmp_path, "me@host:/srv/pages")


@pytest.mark.skipif(
    sys.platform == "win32", reason="no ssh control sockets or fcntl locks on Windows"
)
def test_a_held_lock_is_not_taken_twice(tmp_path):
    lock = tmp_path / "sub" / publish.PUBLISH_LOCK
    with publish.try_lock(lock) as first:
        assert first is True
        with publish.try_lock(lock) as second:
            assert second is False  # a slow run is still going: this one skips itself
    with publish.try_lock(lock) as again:
        assert again is True  # released when the first ended


def test_rsync_publishing_runs_rsync_and_returns_where_it_went(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(publish.shutil, "which", lambda name: "/usr/bin/rsync")
    monkeypatch.setattr(publish, "_run", lambda argv, *, what: ran.append((argv, what)))
    page = tmp_path / "p.html"
    page.write_text("x")
    assert publish.to_rsync(page, "me@host:/srv/p.html") == "me@host:/srv/p.html"
    assert publish.sync_dir(tmp_path, "me@host:/srv/pages") == "me@host:/srv/pages"
    assert [what for _, what in ran] == [
        "rsync to me@host:/srv/p.html",
        "rsync to me@host:/srv/pages",
    ]
    assert ran[0][0][0] == "rsync"


def test_the_file_that_vouches_for_the_others_goes_last(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(publish.shutil, "which", lambda name: "/usr/bin/rsync")
    monkeypatch.setattr(publish, "_run", lambda argv, *, what: ran.append(argv))
    publish.sync_dir(
        tmp_path, "me@host:/srv/logs", pattern="log-*.json", last="log-c.json"
    )
    first, second = ran
    assert first.index("--exclude=log-c.json") < first.index("--include=log-*.json")
    assert "--include=log-c.json" in second and "--include=log-*.json" not in second

    def refuse(argv, *, what):
        ran.append(argv)
        raise ValueError("cut")

    ran.clear()
    monkeypatch.setattr(publish, "_run", refuse)
    with pytest.raises(ValueError):
        publish.sync_dir(tmp_path, "me@host:/srv/logs", last="log-c.json")
    assert len(ran) == 1


def test_in_a_folder_here_too_it_goes_last_and_a_day_before_its_head(
    tmp_path, monkeypatch
):
    ours = tmp_path / "ours"
    ours.mkdir()
    names = ["log-checked.json", "log-x.json", "log-x.2026-01-01.json", "log-a.json"]
    for name in names:
        (ours / name).write_text("new")
    put, order = publish.Path.replace, []
    monkeypatch.setattr(
        publish.Path, "replace", lambda a, b: order.append(b.name) or put(a, b)
    )
    there = str(tmp_path / "theirs")
    publish.sync_dir(ours, there, pattern="log-*.json", last="log-checked.json")
    assert order == [
        "log-a.json",
        "log-x.2026-01-01.json",
        "log-x.json",
        "log-checked.json",
    ]


@pytest.mark.skipif(not publish.shutil.which("rsync"), reason="needs rsync")
def test_rsync_neither_sends_nor_removes_the_one_it_leaves(tmp_path):
    """The real program, between two folders here: what its filters do with the names."""
    ours, theirs = tmp_path / "ours", tmp_path / "theirs"
    ours.mkdir(), theirs.mkdir()
    for name in ("log-a.json", "log-c.json"):
        (ours / name).write_text("new")
    for name in ("log-c.json", "log-gone.json", "page.html"):
        (theirs / name).write_text("old")
    argv = publish.rsync_dir_argv(
        ours, "me@host:/x", pattern="log-*.json", leaving="log-c.json"
    )
    at = argv.index("-e")
    publish._run([*argv[:at], f"{ours}/", f"{theirs}/"], what="rsync")
    assert {f.name: f.read_text() for f in theirs.iterdir()} == {
        "log-a.json": "new",
        "log-c.json": "old",
        "page.html": "old",
    }


def test_a_run_record_with_a_garbled_length_still_reads(tmp_path):
    (tmp_path / publish.STATUS_NAME).write_text(
        '{"made_at": "2026-01-01T12:00:00+00:00", "seconds": "slow"}'
    )
    got = publish.state(tmp_path, now=publish._moment("2026-01-01T12:05:00+00:00"))
    assert got["known"] is True and got["seconds"] == 0.0


def test_a_program_that_does_not_start_is_said_as_any_other_failure(tmp_path):
    send = publish.command_publisher(["no-such-program-here", "{page}"])
    with pytest.raises(ValueError, match="no-such-program-here did not start"):
        send(tmp_path / "page.html", "")


def test_the_logs_go_with_the_configured_page_and_not_with_a_try(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    sent = []
    monkeypatch.setattr(
        tools, "_send_session_logs", lambda to, **kw: sent.append(to) or {"to": to}
    )
    cfg = tmp_path / "config.toml"
    page = tmp_path / "synced" / "index.html"
    cfg.write_text(f"[publish]\nto = '{page}'\n[relations]\nlogs_to = '/srv/logs'\n")
    run = {"config": cfg, "home": demo_home(tmp_path), "tz": "UTC"}
    run["page_path"] = tmp_path / "page.html"
    for elsewhere in (
        {"to": str(tmp_path / "try.html")},
        {"publisher": lambda page, to: "x"},
    ):
        assert list(tools.publish(**elsewhere, **run)["logs"]) == ["skipped"]
    assert sent == []
    assert tools.publish(**run)["logs"] == {"to": "/srv/logs"}


def test_logs_that_were_not_sent_are_said(monkeypatch, capsys):
    from crowsnest import __main__ as cli

    result = {"bytes": 1, "to": "/x", "generated": {}}
    result["logs"] = {"error": "ValueError: no", "failed": ["a: OSError"], "waiting": 3}
    result["logs"]["skipped"] = "elsewhere"
    monkeypatch.setattr(tools, "publish", lambda **kw: result)
    monkeypatch.setattr(tools, "push_ledgers", lambda **kw: None)
    cli.publish()
    said = capsys.readouterr().err
    assert "not sent: ValueError: no" in said and "not sent: elsewhere" in said
    assert "1 logs kept as they were (a: OSError)" in said
    assert "3 logs wait for the next run" in said
