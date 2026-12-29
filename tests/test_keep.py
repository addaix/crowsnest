"""The keeper (#561): a session kept running with backoff, a cap and pushes, never
restarted beside a live one, never in a storm."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from crowsnest import keep, tools

T0 = datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc)


class Fake:
    """A session that is up or not, a restart that works or not, and what was pushed."""

    def __init__(self, *, up=False, works=True):
        self.up, self.works = up, works
        self.restarts, self.pushes, self.store = 0, [], {}

    def live(self, name):
        return SimpleNamespace(pid=42, session_url="u") if self.up else None

    def restart(self, name):
        self.restarts += 1
        if not self.works:
            return {"action": "failed", "pid": 0, "how": "exited at once"}
        self.up = True
        return {"action": "resumed", "pid": 42, "session_url": "u"}

    def tick(self, at, **options):
        return keep.tick(
            "cn-mac",
            live=self.live,
            restart=self.restart,
            notify=lambda title, body: self.pushes.append(title),
            store=self.store,
            now=at,
            **options,
        )


def test_a_running_session_is_left_alone_and_costs_no_restart():
    f = Fake(up=True)
    out = f.tick(T0)
    assert out["action"] == "alive" and out["state"] == "up" and f.restarts == 0
    assert keep.down(f.store) == []


def test_a_session_that_is_not_running_is_restarted_once():
    f = Fake()
    out = f.tick(T0)
    assert out["action"] == "restarted" and f.restarts == 1 and out["state"] == "up"
    assert f.tick(T0 + timedelta(minutes=1))["action"] == "alive"
    assert f.pushes == []  # one quiet restart wakes nobody


def test_failures_back_off_push_once_and_then_stop():
    f = Fake(works=False)
    at, actions = T0, []
    for _ in range(200):  # three hours of minutely ticks
        actions.append(f.tick(at)["action"])
        at += timedelta(minutes=1)
    assert f.restarts == keep.DFLT_GIVE_UP_AFTER  # never a storm, never forever
    assert actions.count("waiting") > 60
    assert f.pushes == ["cn-mac is down", "cn-mac is down: stopped trying"]
    [doc] = keep.down(f.store)
    assert doc["state"] == "gave_up" and "--reset" in keep.line(doc)


def test_a_session_that_comes_up_and_dies_at_once_still_backs_off():
    f = Fake()

    def dies(name):
        f.restarts += 1
        return {"action": "resumed", "pid": 42}  # it said it started; it is not up

    at = T0
    for _ in range(30):
        keep.tick(
            "cn-mac",
            live=f.live,
            restart=dies,
            notify=lambda title, body: f.pushes.append(title),
            store=f.store,
            now=at,
        )
        at += timedelta(minutes=1)
    assert f.restarts <= 5  # 1, 2, 4, 8, 16 minutes apart: not thirty restarts
    assert "cn-mac is down" in f.pushes


def test_back_after_an_alert_says_so_once_it_has_held():
    f = Fake(works=False)
    at = T0
    while not f.pushes:
        f.tick(at)
        at += timedelta(minutes=1)
    f.works = True
    while f.restarts < 4:
        f.tick(at)
        at += timedelta(minutes=1)
    assert f.tick(at)["action"] == "alive"
    assert "cn-mac is running again" not in f.pushes  # not yet: it has to hold
    f.tick(at + timedelta(seconds=keep.DFLT_STABLE_AFTER_S + 1))
    assert f.pushes[-1] == "cn-mac is running again"
    assert keep.down(f.store) == []


def test_back_here_after_a_stay_elsewhere_nobody_was_told_of_says_so_once():
    f, sent = Fake(works=False), []

    def tick(at, *, up=False, away="", heard=True):
        f.up = up
        return keep.tick(
            "cn-mac",
            live=f.live,
            restart=f.restart,
            notify=lambda title, body: heard and (sent.append((title, body)) or True),
            elsewhere=lambda name: away,
            store=f.store,
            now=at,
        )

    at = T0
    while not sent:
        tick(at)
        at += timedelta(minutes=1)
    assert sent[0][0] == "cn-mac is down"
    at += timedelta(seconds=keep.DFLT_STABLE_AFTER_S + 60)
    assert tick(at, away="It runs in work.", heard=False)["action"] == "elsewhere"
    assert "down_since" not in f.store["cn-mac"]
    for minute in range(1, 4):
        assert tick(at + timedelta(minutes=minute), up=True)["action"] == "alive"
    assert [title for title, _ in sent[1:]] == ["cn-mac is running again"]
    assert "down from" not in sent[1][1]


def test_reset_tries_again_and_off_stops_keeping():
    f = Fake(works=False)
    at = T0
    for _ in range(300):
        f.tick(at)
        at += timedelta(minutes=1)
    assert f.tick(at)["action"] == "gave_up"
    keep.reset("cn-mac", store=f.store, now=at)
    f.works = True
    assert f.tick(at)["action"] == "restarted"
    keep.switch("cn-mac", on=False, store=f.store, now=at)
    f.up = False
    assert f.tick(at + timedelta(minutes=5))["action"] == "off"
    assert keep.down(f.store) == []  # closed on purpose is not down


def test_a_pane_that_must_stay_counts_as_a_failed_try_and_restarts_nothing():
    f = Fake()

    def keeps(name):
        raise ValueError("a claude process runs in tmux session 'cn-mac'")

    out = keep.tick(
        "cn-mac", live=f.live, restart=f.restart, set_aside=keeps, store=f.store, now=T0
    )
    assert out["action"] == "failed" and f.restarts == 0
    assert "claude process runs" in out["last_error"]


def test_a_name_that_is_not_one_is_refused():
    with pytest.raises(ValueError):
        keep.tick("../x", live=lambda n: None, restart=lambda n: {}, store={}, now=T0)


def test_set_aside_pane_never_moves_a_pane_with_claude_in_it(monkeypatch):
    calls = []

    def fake_tmux(*args):
        calls.append(args)
        out = {"display-message": f"{T0.timestamp() - 3600}\n", "list-panes": "101\n"}
        return SimpleNamespace(returncode=0, stdout=out.get(args[0], ""), stderr="")

    monkeypatch.setattr(keep, "_tmux", fake_tmux)
    monkeypatch.setattr(keep.shutil, "which", lambda name: "/usr/bin/tmux")
    with pytest.raises(ValueError, match="claude process"):
        keep.set_aside_pane("cn-mac", now=T0, claude_in=lambda pids: pids == [101])
    assert not any(a[0] == "rename-session" for a in calls)
    assert keep.set_aside_pane("cn-mac", now=T0, claude_in=lambda pids: False) == (
        "cn-mac-stale-20261209T080000"
    )
    assert calls[-1][0] == "rename-session"


def test_set_aside_pane_leaves_a_young_pane_alone(monkeypatch):
    monkeypatch.setattr(
        keep,
        "_tmux",
        lambda *a: SimpleNamespace(
            returncode=0, stdout=f"{T0.timestamp() - 30}\n", stderr=""
        ),
    )
    monkeypatch.setattr(keep.shutil, "which", lambda name: "/usr/bin/tmux")
    with pytest.raises(ValueError, match="still be registering"):
        keep.set_aside_pane("cn-mac", now=T0, claude_in=lambda pids: False)


def test_tools_keep_switches_and_the_page_says_what_is_down(tmp_path):
    store = keep.dflt_store(tmp_path / "keep")
    assert tools.keep("cn-mac", off=True, store=store)["state"] == "off"
    out = tools.keep(
        "cn-mac",
        store=store,
        on=True,
    )
    assert out["action"] == "on"
    out = tools.keep(
        "cn-mac",
        store=store,
        live=lambda n: None,
        restart=lambda n: {"action": "failed", "pid": 0, "how": "not logged in"},
        notify=lambda t, b: False,
        set_aside=lambda n: "",
    )
    assert out["action"] == "failed" and out["last_error"] == "not logged in"
    [doc] = keep.down(store)
    assert keep.line(doc).startswith("cn-mac is not running since")


def test_the_page_shows_a_kept_session_that_is_down_and_nothing_otherwise():
    from crowsnest.report import render_report

    roster = {"sessions": [], "counts": {}}
    plain = render_report(roster, made_at="2026-12-09T08:00:00Z")
    assert "kept-down" not in plain
    page = render_report(
        roster, made_at="2026-12-09T08:00:00Z", down=["cn-mac is not running <b>"]
    )
    assert "kept-down" in page and "cn-mac is not running &lt;b&gt;" in page
    assert (
        page.replace(
            page[
                page.index('<section class="kept-down"') : page.index(
                    "</section>", page.index('<section class="kept-down"')
                )
                + 10
            ],
            "",
        )
        == plain
    )


# The review's cases (#561)


def test_a_session_that_comes_up_and_dies_each_time_is_not_restarted_forever():
    f = Fake()

    def dies(name):
        f.restarts += 1
        return {"action": "resumed", "pid": 42}

    at = T0
    for _ in range(24 * 12):  # a day of five-minute ticks
        keep.tick(
            "cn-mac",
            live=f.live,
            restart=dies,
            notify=lambda title, body: f.pushes.append(title),
            store=f.store,
            now=at,
        )
        at += timedelta(minutes=5)
    assert f.restarts == keep.DFLT_GIVE_UP_AFTER
    assert f.pushes == ["cn-mac is down", "cn-mac is down: stopped trying"]


def test_revive_finding_it_alive_is_no_try_and_no_storm():
    f = Fake()
    pushes = []
    at = T0
    for _ in range(60):  # it runs under another name: our look misses it, revive not
        out = keep.tick(
            "cn-mac",
            live=lambda n: None,
            restart=lambda n: {"action": "alive", "pid": 7, "session_url": "u"},
            notify=lambda title, body: pushes.append(title),
            store=f.store,
            now=at,
        )
        assert out["action"] == "alive" and out["state"] == "up"
        at += timedelta(minutes=5)
    assert pushes == [] and keep.down(f.store) == []


def test_a_pane_is_kept_when_the_process_table_cannot_be_read():
    with pytest.raises(ValueError, match="process table"):
        keep._claude_under([10], table=list)


def test_a_pane_whose_shell_is_alive_is_no_claude():
    # macOS has no /proc: a live pid must never pass for claude (the review's case)
    rows = [(10, 1, "-zsh"), (11, 10, "sleep 100")]
    assert not keep._claude_under([10], table=lambda: rows)
    rows.append(
        (12, 10, "node /h/.npm/lib/node_modules/@anthropic-ai/claude-code/cli.js")
    )
    assert keep._claude_under([10], table=lambda: rows)


def test_tools_keep_refuses_a_fresh_start_with_nowhere_to_start(tmp_path):
    with pytest.raises(ValueError, match="cwd"):
        tools.keep("cn-mac", store=keep.dflt_store(tmp_path / "keep"))


@pytest.mark.skipif(
    __import__("importlib").util.find_spec("fcntl") is None,
    reason="no file lock without fcntl: a timer there runs one tick at a time anyway",
)
def test_two_keep_ticks_at_once_restart_once(tmp_path):
    from crowsnest import locks

    store = keep.dflt_store(tmp_path / "keep")
    with locks.held(keep.keep_dir() / ".cn-mac.lock") as mine:
        assert mine
        out = tools.keep(
            "cn-mac",
            cwd=str(tmp_path),
            store=store,
            live=lambda n: None,
            restart=lambda n: pytest.fail("restarted beside a tick still restarting"),
        )
    assert out["action"] == "busy"


# ---------------------------------------------------------------------- the login (#718)


def _login(ok, why="", method="none"):
    return lambda: {"ok": ok, "method": method, "why": why}


def test_nothing_is_started_on_an_account_that_is_not_logged_in():
    f = Fake()
    out_of_login = _login(False, "Claude Code is not logged in: run `claude auth login`")
    actions = [
        f.tick(T0 + timedelta(minutes=m), login=out_of_login)["action"]
        for m in range(180)
    ]
    assert set(actions) == {"no_login"} and f.restarts == 0
    assert f.pushes == ["cn-mac is down: not logged in"]  # one push in three hours
    [doc] = keep.down(f.store)
    assert "claude auth login" in keep.line(doc) and not doc.get("tries")

    back = f.tick(T0 + timedelta(minutes=181), login=_login(True))
    assert back["action"] == "restarted" and "no_login" not in back
    f.tick(T0 + timedelta(minutes=200), login=_login(True))
    assert f.pushes[-1] == "cn-mac is running again"
    assert "told_login" not in f.store["cn-mac"]


def test_a_push_about_the_login_that_failed_is_tried_again():
    f, sent = Fake(), []
    for minute, works in enumerate((False, True, True)):
        keep.tick(
            "cn-mac",
            live=f.live,
            restart=f.restart,
            notify=lambda t, b, works=works: sent.append(works) or works,
            login=_login(False, "log in"),
            store=f.store,
            now=T0 + timedelta(minutes=minute),
        )
    assert sent == [False, True]


@pytest.mark.parametrize("answer", [_login(None, "no answer"), dict])
def test_an_unknown_login_never_keeps_a_session_down(answer):
    f = Fake()
    assert f.tick(T0, login=answer)["action"] == "restarted"


def test_the_login_is_asked_only_before_a_try():
    asked = []

    def login():
        asked.append(1)
        return {"ok": True, "why": "", "method": "claude.ai"}

    f = Fake(up=True)
    f.tick(T0, login=login)
    assert asked == []
    f.up, f.works = False, False
    f.tick(T0 + timedelta(minutes=1), login=login)
    f.tick(T0 + timedelta(minutes=1, seconds=10), login=login)  # backing off
    assert asked == [1]


def test_a_token_login_starts_the_session_and_says_what_it_cannot_do():
    from crowsnest.login import TOKEN_ONLY

    f = Fake()
    out = f.tick(T0, login=_login(True, TOKEN_ONLY, "oauth_token"))
    assert out["action"] == "restarted" and "Remote Control" in out["warning"]


def test_only_news_is_worth_a_line():
    f = Fake(up=True)
    assert f.tick(T0)["news"] is False
    f.up = False
    out = _login(False, "log in")
    news = [f.tick(T0 + timedelta(minutes=m), login=out)["news"] for m in range(1, 63)]
    assert news[0] and news[60] and sum(news) == 2  # once an hour


# ---------------------------------------------------------- what Claude Code answers


def _claude(tmp_path, monkeypatch, body):
    fake = tmp_path / "claude"
    fake.write_text(f"#!/bin/sh\n{body}\n")
    fake.chmod(0o755)
    monkeypatch.setenv("CROWSNEST_CLAUDE_BIN", str(fake))


def _status(logged_in, method):
    return f'echo \'{{"loggedIn": {logged_in}, "authMethod": "{method}"}}\''


posix = pytest.mark.skipif(
    __import__("os").name == "nt", reason="a shell script stands in for claude"
)


@posix
@pytest.mark.parametrize(
    "body, ok, why",
    [
        (_status("true", "claude.ai"), True, ""),
        (_status("true", "oauth_token"), True, "Remote Control needs a full"),
        (_status("false", "none") + "; exit 1", False, "run `claude auth login`"),
        ("echo 'error: unknown command auth'; exit 1", None, "no answer"),
        ("exit 3", None, "no answer"),
        ("echo '[]'", None, "no answer"),
    ],
)
def test_the_login_is_what_claude_code_says(tmp_path, monkeypatch, body, ok, why):
    from crowsnest.login import login_status

    _claude(tmp_path, monkeypatch, body)
    got = login_status(env_of=lambda *, home: ({"PATH": "/usr/bin:/bin"}, True))
    assert got["ok"] is ok and why in got["why"]


@posix
def test_no_is_believed_only_where_the_environment_is_known(tmp_path, monkeypatch):
    from crowsnest.login import login_status

    _claude(tmp_path, monkeypatch, _status("false", "none"))
    env = {"PATH": "/usr/bin:/bin"}
    assert login_status(env_of=lambda *, home: (env, False))["ok"] is None


@posix
def test_a_no_on_macos_is_unknown(tmp_path, monkeypatch):
    """The keychain a scheduler cannot reach is not a session that is not logged in."""
    from crowsnest import login

    _claude(tmp_path, monkeypatch, _status("false", "none"))
    monkeypatch.setattr(login, "sys", SimpleNamespace(platform="darwin"))
    env = {"PATH": "/usr/bin:/bin"}
    assert login.login_status(env_of=lambda *, home: (env, True))["ok"] is None


def test_the_token_is_the_tmux_servers_not_this_process(monkeypatch):
    """A scheduler loads no shell rc; the running tmux server's sessions have the token."""
    import sys

    from crowsnest.login import session_env

    spawning = sys.modules["crowsnest.spawn"]
    monkeypatch.setattr(
        spawning, "default_spawner", lambda: (spawning._tmux_spawner, "tmux")
    )

    def server(stdout, code=0):
        return lambda argv, **kw: SimpleNamespace(returncode=code, stdout=stdout)

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/h/kept")
    env, _ = session_env(
        run=server(
            "HTTPS_PROXY=p\nCLAUDE_CODE_USE_BEDROCK=1\nCLAUDE_CONFIG_DIR=/h/other\nCLAUDECODE=1\n"
        )
    )
    assert env["HTTPS_PROXY"] == "p"  # any setting of the server's counts
    assert "CLAUDE_CODE_USE_BEDROCK" not in env  # but not how its account signs in
    assert env["CLAUDE_CONFIG_DIR"] == "/h/kept" and "CLAUDECODE" not in env
    name = "CLAUDE_CODE_OAUTH_TOKEN"
    monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")  # the server's own account from here on
    env, known = session_env(run=server(f"PATH=/bin\n{name}=t=1\n-GONE\n"))
    assert known and env[name] == "t=1"
    monkeypatch.setenv(name, "mine")
    assert name not in session_env(run=server("PATH=/bin\n"))[0]
    assert session_env(run=server("", 1))[0][name] == "mine"  # it starts the server


# ------------------------------------------------------------------- the config file


def test_a_keeper_takes_what_it_starts_from_the_config_file(tmp_path, monkeypatch):
    brief, cfg = tmp_path / "brief.md", tmp_path / "config.toml"
    brief.write_text("THE BRIEF")
    cfg.write_text(
        f"[keep.lookout]\ncwd = '{tmp_path}'\nprompt_file = '{brief}'\nmodel = 'sonnet'\n"
    )
    seen = {}
    monkeypatch.setattr(
        tools,
        "revive",
        lambda name, **kw: seen.update(kw) or {"action": "fresh", "pid": 3},
    )
    given = {
        "config": cfg,
        "store": keep.dflt_store(tmp_path / "keep"),
        "live": lambda n: None,
        "notify": lambda t, b: True,
        "set_aside": lambda n: "",
        "login": _login(True),
    }
    assert tools.keep("lookout", **given)["action"] == "restarted"
    assert (seen["cwd"], seen["prompt"](), seen["model"]) == (
        str(tmp_path),
        "THE BRIEF",
        "sonnet",
    )
    with pytest.raises(ValueError, match=r"\[keep.other\]"):
        tools.keep("other", **given)


def test_a_mistake_in_the_file_never_stops_a_keeper_told_enough(tmp_path, monkeypatch):
    from crowsnest.config import keep_settings

    cfg = tmp_path / "config.toml"
    cfg.write_text("[keep.lookout]\nfolder = 'x'\n")
    with pytest.raises(ValueError, match="has no folder"):
        keep_settings("lookout", path=cfg)
    assert keep_settings("other", path=cfg) == keep_settings("x", path=tmp_path / "no")
    monkeypatch.setattr(tools, "revive", lambda name, **kw: {"action": "fresh", "pid": 3})
    given = {
        "config": cfg,
        "store": keep.dflt_store(tmp_path / "keep"),
        "live": lambda n: None,
        "notify": lambda t, b: True,
        "set_aside": lambda n: "",
        "login": _login(True),
    }
    assert tools.keep("lookout", cwd=str(tmp_path), **given)["action"] == "restarted"
    with pytest.raises(ValueError, match="has no folder"):
        tools.keep("lookout", **given)


def test_a_missing_brief_stops_no_resume_and_fails_a_fresh_start(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f"[keep.lookout]\ncwd = '{tmp_path.as_posix()}'\nprompt_file = '/nonexistent/b.md'\n"
    )
    pushes = []
    given = {
        "config": cfg,
        "store": keep.dflt_store(tmp_path / "keep"),
        "live": lambda n: None,
        "notify": lambda t, b: pushes.append(t) or True,
        "set_aside": lambda n: "",
        "login": _login(True),
    }
    monkeypatch.setattr(
        tools, "revive", lambda name, **kw: {"action": "resumed", "pid": 3}
    )
    assert tools.keep("lookout", **given)["action"] == "restarted"

    def fresh(name, *, prompt, **kw):
        return {"action": "fresh", "pid": 3, "read": prompt()}

    monkeypatch.setattr(tools, "revive", fresh)
    actions = [
        tools.keep("lookout", now=T0 + timedelta(days=400, hours=h), **given)["action"]
        for h in range(4)
    ]
    assert actions == ["failed"] * 4 and len(pushes) == 1


def test_a_clock_set_back_silences_nothing():
    f, out = Fake(), _login(False, "log in")
    f.tick(T0 + timedelta(days=30), login=out)
    assert f.tick(T0, login=out)["news"] is True


@pytest.mark.parametrize("fails", ["is down", "stopped trying"])
def test_a_push_that_failed_is_tried_again_and_then_not_repeated(fails):
    f, sent = Fake(works=False), []

    def notify(title, body):
        kind = "stopped trying" if "stopped" in title else "is down"
        sent.append(kind)
        return not (kind == fails and sent.count(kind) == 1)

    for n in range(60):
        at = T0 + timedelta(hours=n)
        keep.tick(
            "cn-mac", live=f.live, restart=f.restart, notify=notify, store=f.store, now=at
        )
    other = "is down" if fails == "stopped trying" else "stopped trying"
    assert sent.count(fails) == 2 and sent.count(other) == 1
    f.up = True  # an outage that is over forgets it
    f.tick(T0 + timedelta(hours=70))
    assert "told_gave_up" not in f.store["cn-mac"]


def test_a_push_that_keeps_failing_is_tried_less_and_less_often():
    f, sent = Fake(works=False), []
    for n in range(24 * 60):
        keep.tick(
            "cn-mac",
            live=f.live,
            restart=f.restart,
            notify=lambda title, body: sent.append(title) or False,
            store=f.store,
            now=T0 + timedelta(minutes=n),
        )
    assert 40 < len(sent) < 60


def test_a_push_that_failed_holds_back_no_other():
    """Not logged in, then stopped trying: the second is new."""
    f, sent, out = Fake(works=False), [], [True]

    def notify(title, body):
        sent.append((title, n))
        return not out[0]

    for n in range(200):
        out[0] = 70 <= n < 160
        ok = {"ok": n not in range(70, 160), "why": "not logged in"}
        keep.tick(
            "cn-mac",
            live=f.live,
            restart=f.restart,
            notify=notify,
            store=f.store,
            login=lambda: ok,
            now=T0 + timedelta(minutes=n),
        )
    told = [at for title, at in sent if "stopped trying" in title]
    tried = [at for title, at in sent if "not logged in" in title]
    assert tried and told and told[0] <= 161


def test_a_clock_set_back_does_not_hold_the_next_try():
    f = Fake(works=False)
    f.tick(T0)
    tried = f.restarts
    f.tick(T0 - timedelta(hours=6))
    assert f.restarts == tried + 1
    f.tick(T0 - timedelta(hours=6) + timedelta(seconds=1))
    assert f.restarts == tried + 1  # and the wait holds from there


def test_quiet_prints_only_news(monkeypatch, capsys):
    """Through the command itself: an empty log, not one of empty lines."""
    from crowsnest import __main__ as cli

    out = {"name": "a", "action": "alive", "news": False, "pid": 1}
    monkeypatch.setattr(cli.tools, "keep", lambda name, **kw: out)

    def said(*argv):
        cli.main(["keep", "a", *argv])
        return capsys.readouterr().out

    assert said("--quiet") == "" and "alive" in said()
    out |= {"action": "no_login", "news": True, "no_login": "log in"}
    assert "log in" in said("--quiet")


def test_a_mistake_in_its_settings_is_pushed_once(tmp_path):
    """A scheduler's error line is read by no one (#743)."""
    cfg, store, said = tmp_path / "config.toml", keep.dflt_store(tmp_path / "keep"), []
    went = [False, True, True, True]
    given = {
        "config": cfg,
        "store": store,
        "notify": lambda title, body: said.append(body) or went.pop(0),
        "live": lambda n: type("S", (), {"pid": 3}),
    }
    start = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)

    def keep_it(text, hours=0):
        cfg.write_text(text)
        with pytest.raises(ValueError, match="keep"):
            tools.keep("lookout", now=start + timedelta(hours=hours), **given)

    keep_it("[keep.lookout]\nfolder = 'x'\n")  # the push fails, so it is said again
    keep_it("[keep.lookout]\nfolder = 'x'\n")
    keep_it("[keep.lookout]\nfolder = 'x'\n")
    assert len(said) == 2 and "has no folder" in said[-1]
    keep_it("[keep.lookout]\n")  # another mistake
    assert len(said) == 3 and "needs cwd" in said[-1]
    cfg.write_text(f"[keep.lookout]\ncwd = '{tmp_path}'\n")
    assert tools.keep("lookout", now=start, **given)["action"] == "alive"
    assert "cannot" not in store["lookout"]
    # its table is gone: a bare `keep` typed beside a scheduler that says enough is no
    # news, and one that no tick works beside any more is
    keep_it("", hours=0.5)
    assert len(said) == 3
    keep_it("", hours=2)
    assert len(said) == 4


def test_a_name_no_one_keeps_or_that_is_off_pushes_nothing(tmp_path):
    store, cfg = keep.dflt_store(tmp_path / "keep"), tmp_path / "config.toml"
    given = {
        "config": cfg,
        "store": store,
        "notify": lambda title, body: pytest.fail(body),
    }
    for text in ("", "keep = 3\n"):
        cfg.write_text(text)
        with pytest.raises(ValueError, match="cwd|table"):
            tools.keep("mistyped", **given)
        assert "mistyped" not in store
    cfg.write_text("")
    tools.keep("closed", off=True, now=datetime(2026, 1, 5, tzinfo=timezone.utc), **given)
    with pytest.raises(ValueError, match="cwd"):
        tools.keep("closed", **given)


def test_a_store_that_cannot_be_written_means_no_push_and_the_same_error(tmp_path):
    class Full(dict):
        def __setitem__(self, key, value):
            raise OSError("No space left on device")

    cfg = tmp_path / "config.toml"
    cfg.write_text("[keep.lookout]\nfolder = 'x'\n")
    with pytest.raises(ValueError, match="has no folder"):
        tools.keep(
            "lookout", config=cfg, store=Full(), notify=lambda t, b: pytest.fail(b)
        )


def _keeper(f, sent):
    def tick(at, *, up=False, away="", heard=True):
        f.up = up
        return keep.tick(
            "cn-mac",
            live=f.live,
            restart=f.restart,
            notify=lambda title, body: heard and (sent.append(title) or True),
            elsewhere=lambda name: away,
            store=f.store,
            now=at,
        )

    return tick


def _down_and_heard(tick, sent):
    at = T0
    while not sent:
        tick(at)
        at += timedelta(minutes=1)
    assert sent == ["cn-mac is down"]
    return at + timedelta(seconds=keep.DFLT_STABLE_AFTER_S + 60)


def test_that_it_runs_again_is_said_until_it_is_heard():
    f, sent = Fake(works=False), []
    tick = _keeper(f, sent)
    at = _down_and_heard(tick, sent)
    for minute in range(10):
        tick(at + timedelta(minutes=minute), up=True, heard=False)
    for minute in range(10, 120):
        tick(at + timedelta(minutes=minute), up=True)
    assert sent == ["cn-mac is down", "cn-mac is running again"]


def test_two_keepers_whose_push_fails_answer_the_alarm_once_it_goes():
    """One finds it in the other's account, the other finds it running."""
    f, sent, tried = Fake(works=False), [], []
    tick = _keeper(f, sent)
    at = _down_and_heard(tick, sent)
    for minute in range(150):
        now, heard = at + timedelta(minutes=minute), minute >= 30
        for given in ({"away": "It runs in work."}, {"up": True}):
            before = f.store["cn-mac"].get("unsent", 0)
            tick(now, heard=heard, **given)
            tried.append(f.store["cn-mac"].get("unsent", 0) > before)
    assert len(sent) > 1 and "cn-mac is down" not in sent[1:]
    assert len(sent[1:]) == len(set(sent[1:]))
    assert sum(tried) < 12  # it backs off, whichever of the two tries


def test_an_alarm_whose_answer_never_went_is_answered_after_the_next_outage():
    f, sent = Fake(works=False), []
    tick = _keeper(f, sent)
    at = _down_and_heard(tick, sent)
    for minute in range(14):
        tick(at + timedelta(minutes=minute), up=True, heard=False)
    tick(at + timedelta(minutes=14))  # down once more, too short for an alarm of its own
    for minute in range(15, 300):
        tick(at + timedelta(minutes=minute), up=True)
    assert sent == ["cn-mac is down", "cn-mac is running again"]
    assert not set(keep.ALARMS) & set(f.store["cn-mac"])


def _bodies(f, minutes, *, away=(), up=(), deaf=()):
    """What was pushed, ``[(title, body), ...]``, by a keeper that looks each minute: the
    name runs here in the minutes ``up``, in another account in ``away``, and no push goes
    out in ``deaf``."""
    said = []
    for minute in range(minutes):
        f.up = minute in up
        keep.tick(
            "n",
            live=f.live,
            restart=f.restart,
            notify=lambda title, body, m=minute: (
                m not in deaf and (said.append((title, body)) or True)
            ),
            elsewhere=lambda name, m=minute: "In b." if m in away else "",
            store=f.store,
            now=T0 + timedelta(minutes=minute),
        )
    return said


def test_an_answer_says_nothing_of_an_outage_it_does_not_answer():
    # heard that it is down; up three hours with the network off; one short outage more
    said = _bodies(
        Fake(works=False),
        400,
        up=set(range(20, 200)) | set(range(203, 400)),
        deaf=range(20, 200),
    )
    assert [title for title, _ in said] == ["n is down", "n is running again"]
    assert "restart" not in said[1][1]


def test_an_answer_names_the_outage_last_heard_of():
    # the same, and the second outage is long enough for an alarm of its own
    said = _bodies(
        Fake(works=False),
        500,
        up=set(range(20, 200)) | set(range(240, 500)),
        deaf=range(20, 200),
    )
    assert [t for t, _ in said] == ["n is down", "n is down", "n is running again"]
    assert f"down from {keep._hhmm(T0 + timedelta(minutes=200))}" in said[2][1]


def test_an_alarm_unanswered_in_the_other_account_is_answered_later():
    # heard that it is down; in b with the network off; one short outage more
    said = _bodies(
        Fake(works=False),
        400,
        away=range(20, 35),
        up=range(38, 400),
        deaf=range(20, 35),
    )
    assert [title for title, _ in said] == ["n is down", "n is running again"]
    assert "down from" not in said[1][1]  # that of the outage it answers is not known


def test_an_alarm_is_answered_when_a_restart_finds_it_alive():
    f, sent = Fake(works=False), []
    tick = _keeper(f, sent)
    at = _down_and_heard(tick, sent)
    f.restart = lambda name: {"action": "alive", "pid": 7}
    tick(at + timedelta(minutes=60))
    for minute in range(61, 200):
        tick(at + timedelta(minutes=minute), up=True)
    assert sent == ["cn-mac is down", "cn-mac is running again"]
