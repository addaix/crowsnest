import json

import pytest
from fixtures import (
    ALIVE,
    assistant,
    demo_home,
    stamp,
    tool_result,
    tool_use,
    user,
    write_transcript,
)

from crowsnest import registry, tools
from crowsnest.__main__ import main


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = demo_home(tmp_path)
    monkeypatch.setattr(registry, "pid_alive", lambda pid: pid in ALIVE)
    monkeypatch.setattr(
        tools,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: pid in ALIVE, **kw),
    )
    return home


def test_roster_is_the_default_and_leads_with_waiting(home, capsys):
    main(["--home", str(home)])
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert (
        lines[0].startswith("waiting")
        and "shipper" in lines[0]
        and "Squash or rebase?" in lines[0]
    )
    assert lines[1].startswith("busy") and "→ Bash: Run the suite" in lines[1]
    assert lines[2].startswith("idle") and "Fixed and merged" in lines[2]
    assert lines[-1].startswith("-- 3 live: 1 waiting, 1 busy, 1 idle")


def test_show_resolves_by_prefix_and_prints_the_question(home, capsys):
    main(["show", "ship", "--home", str(home)])
    out = capsys.readouterr().out
    assert "# shipper  (waiting" in out and "input needed" in out
    assert "## Waiting on you\nSquash or rebase?" in out


def test_show_says_how_much_of_its_memory_limit_a_session_uses(home, capsys, monkeypatch):
    from crowsnest import memlimit

    monkeypatch.setattr(
        memlimit, "usage", lambda **kw: {"limit": 8 * 1024**3, "used": 3 * 1024**3}
    )
    main(["show", "ship", "--home", str(home)])
    assert "memory: 3.0 of 8.0 GB (its limit)" in capsys.readouterr().out


def test_show_reads_no_local_process_for_a_session_of_another_machine(home, monkeypatch):
    from crowsnest import memlimit, tools

    monkeypatch.setattr(memlimit, "usage", lambda **kw: {"limit": 1})
    assert tools.show("ship", home=str(home))["memory"] == {"limit": 1}
    monkeypatch.setattr(tools, "_elsewhere", lambda session, config=None: True)
    assert "memory" not in tools.show("ship", home=str(home))


def test_show_json_is_the_tools_dict(home, capsys):
    main(["show", "102", "--home", str(home), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["session"]["name"] == "parser"
    assert data["activity"]["in_flight"] == ["Bash: Run the suite"]


def test_turns_prints_prompts_and_replies(home, capsys):
    main(["turns", "fixer", "--home", str(home)])
    out = capsys.readouterr().out
    assert "## turn 1" in out and "> fix the widget" in out and "Fixed and merged" in out


def test_turns_before_pages_back_through_the_cli(home, capsys):
    # Regression for #63: `--before` has no default, so cw hands it over as the raw
    # string typed on the command line. A prior version crashed with a TypeError
    # comparing an int turn index to that string.
    write_transcript(
        home,
        "/w/demo",
        "s1",
        [
            user("fix the widget", at=stamp(1, 9, 0), session="s1"),
            assistant(
                at=stamp(1, 9, 1),
                session="s1",
                blocks=[tool_use("Bash", {"command": "pytest"}, call_id="c1")],
            ),
            tool_result("c1", at=stamp(1, 9, 2), session="s1"),
            assistant("Fixed and merged.", at=stamp(1, 9, 3), session="s1"),
            user("now the other widget", at=stamp(1, 9, 4), session="s1"),
            assistant("Also fixed.", at=stamp(1, 9, 5), session="s1"),
        ],
    )
    main(["turns", "fixer", "--home", str(home), "-l", "1", "--before", "2"])
    out = capsys.readouterr().out
    assert "## turn 1" in out and "> fix the widget" in out
    assert "turn 2" not in out


def test_unknown_session_is_a_clean_error(home, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["show", "nobody", "--home", str(home)])
    assert exc.value.code == 2
    assert "no live session matches 'nobody'" in capsys.readouterr().err


def test_report_prints_html_to_stdout(home, capsys):
    main(["report", "--home", str(home)])
    out = capsys.readouterr().out
    assert out.startswith("<!doctype html>")
    assert "shipper" in out and "Squash or rebase?" in out


def test_report_out_writes_a_file(home, tmp_path, capsys):
    target = tmp_path / "page.html"
    main(["report", "--home", str(home), "--out", str(target)])
    summary = capsys.readouterr().out
    assert "wrote" in summary and str(target) in summary
    assert target.read_text(encoding="utf-8").startswith("<!doctype html>")


def test_report_all_homes_shows_which_home_each_row_came_from(
    tmp_path, monkeypatch, capsys
):
    from fixtures import (
        finished_session,
        registry_record,
        write_registry,
        write_transcript,
    )

    home_a = demo_home(tmp_path / "a")
    home_b = tmp_path / "b" / "claude"
    write_transcript(home_b, "/w/demo", "s1", finished_session("s1"))
    write_registry(
        home_b,
        registry_record(201, "s1", name="fixer", status="idle", status_at_ms=1_000_000),
    )
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        # TOML literal (single-quoted) strings, not basic ones -- a Windows path's
        # backslashes would otherwise be read as escapes.
        f"[[homes]]\nname = \"one\"\npath = '{home_a}'\n\n[[homes]]\nname = \"two\"\npath = '{home_b}'\n"
    )
    monkeypatch.setenv("CROWSNEST_CONFIG", str(cfg))
    alive = ALIVE | {201}
    monkeypatch.setattr(registry, "pid_alive", lambda pid: pid in alive)
    monkeypatch.setattr(
        tools,
        "live_sessions",
        lambda **kw: registry.live_sessions(
            **{"is_alive": lambda pid: pid in alive, **kw}
        ),
    )
    main(["report", "--all-homes"])
    html = capsys.readouterr().out
    assert "one" in html and "two" in html


def test_install_skills_dry_run_names_every_asset(tmp_path, capsys):
    main(["install-skills", "--dry-run", "--target", str(tmp_path / "host")])
    out = capsys.readouterr().out
    # Discovered from the directories, so a new skill needs no change here but this one
    # line: the worker skill in particular installs by default, on every machine.
    for name in (
        "crowsnest",
        "crowsnest-dispatch",
        "crowsnest-report",
        "crowsnest-worker",
        "crowsnest-scout",
    ):
        assert name in out
    assert "would install" in out
    assert not (tmp_path / "host").exists()


def test_init_dry_run_shows_the_plan_and_the_hook_lines(tmp_path, capsys):
    main(
        [
            "init",
            "--directory",
            str(tmp_path / "cn"),
            "--home",
            str(tmp_path / "claude"),
            "--dry-run",
        ]
    )
    out = capsys.readouterr().out
    assert "would set up" in out and "CLAUDE.md" in out
    assert "crowsnest hook stop" in out and "crowsnest --brief" in out
    assert "startup|clear|compact" in out
    assert not (tmp_path / "cn").exists()


def test_shell_sorts_with_busy_and_bg_rows_are_not_blank(tmp_path, monkeypatch, capsys):
    from fixtures import registry_record, write_registry

    home = demo_home(tmp_path)
    write_registry(
        home,
        registry_record(
            107, "s7", name="sheller", status="shell", status_at_ms=9_000_000
        ),
    )
    write_registry(
        home, {**registry_record(108, "s8", name="worker", status="idle"), "kind": "bg"}
    )
    alive = ALIVE | {107, 108}
    monkeypatch.setattr(registry, "pid_alive", lambda pid: pid in alive)
    monkeypatch.setattr(
        tools,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: pid in alive, **kw),
    )
    main(["--home", str(home)])
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    order = [ln.split()[0] for ln in lines[:-1]]
    # shell is shown as what it is, busy with a background task (#561)
    assert order == ["waiting", "busy", "bg", "idle", "idle"]
    assert "sheller" in lines[2] and "a background task is running" in lines[2]
    assert "shell" not in lines[2].replace("sheller", "")  # reads as a dead pane (#188)
    assert any("worker" in ln and "(background session)" in ln for ln in lines)
    assert "1 bg task" in lines[-1]


def test_waiting_row_without_a_cause_shows_the_age_of_its_last_words(
    tmp_path, monkeypatch, capsys
):
    from fixtures import (
        finished_session,
        registry_record,
        write_registry,
        write_transcript,
    )

    home = demo_home(tmp_path)
    write_transcript(home, "/w/demo", "s9", finished_session("s9"))
    write_registry(
        home,
        registry_record(
            109, "s9", name="stalled", status="waiting", waiting_for="input needed"
        ),
    )
    alive = ALIVE | {109}
    monkeypatch.setattr(registry, "pid_alive", lambda pid: pid in alive)
    monkeypatch.setattr(
        tools,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: pid in alive, **kw),
    )
    main(["--home", str(home)])
    [row] = [ln for ln in capsys.readouterr().out.splitlines() if "stalled" in ln]
    assert "input needed · last said" in row and "ago" in row
    assert "Fixed and merged" not in row


def test_show_prints_the_turn_count(home, capsys):
    main(["show", "fixer", "--home", str(home)])
    assert "\nturns: 1" in capsys.readouterr().out


def test_all_homes_reads_every_configured_home_with_a_column(
    tmp_path, monkeypatch, capsys
):
    from fixtures import (
        finished_session,
        registry_record,
        write_registry,
        write_transcript,
    )

    home_a = demo_home(tmp_path / "a")
    home_b = tmp_path / "b" / "claude"
    write_transcript(home_b, "/w/demo", "s1", finished_session("s1"))
    write_registry(
        home_b,
        registry_record(201, "s1", name="fixer", status="idle", status_at_ms=1_000_000),
    )
    cfg = tmp_path / "config.toml"
    # TOML literal strings (single quotes) take a Windows path's backslashes as they are.
    cfg.write_text(
        f"[[homes]]\nname = 'one'\npath = '{home_a}'\n\n[[homes]]\nname = 'two'\npath = '{home_b}'\n"
    )
    monkeypatch.setenv("CROWSNEST_CONFIG", str(cfg))
    alive = ALIVE | {201}
    monkeypatch.setattr(registry, "pid_alive", lambda pid: pid in alive)
    monkeypatch.setattr(
        tools,
        "live_sessions",
        lambda **kw: registry.live_sessions(
            **{"is_alive": lambda pid: pid in alive, **kw}
        ),
    )
    main(["--all-homes"])
    out = capsys.readouterr().out
    rows = [ln for ln in out.splitlines() if ln.strip() and not ln.startswith("--")]
    assert len(rows) == 4
    assert sum("one " in ln for ln in rows) == 3 and sum("two " in ln for ln in rows) == 1
    # the same name in two homes is ambiguous without a home, and picked with one
    with pytest.raises(SystemExit):
        main(["show", "fixer", "--all-homes"])
    assert "fixer@one, fixer@two" in capsys.readouterr().err
    main(["show", "fixer@two", "--all-homes"])
    assert "home two" in capsys.readouterr().out


def test_two_sessions_sharing_a_name_in_one_home_each_get_a_candidate(
    tmp_path, monkeypatch, capsys
):
    """An ambiguity answers with one candidate per session, and each one pasteable (#88).

    Names are not unique *within* a home either (#42's family), and the candidates used
    to be a set of ``label@home``, so the two sessions here collapsed to the single
    candidate ``fixer`` -- an ambiguity answered by repeating the word that caused it.
    Where the name does not separate them the session id does, and it is given bare,
    because a candidate is an argument the person is about to re-run.
    """
    from fixtures import (
        finished_session,
        registry_record,
        write_registry,
        write_transcript,
    )

    home = demo_home(tmp_path)
    write_transcript(home, "/w/demo", "s4", finished_session("s4"))
    write_registry(home, registry_record(104, "s4", name="fixer", status="idle"))
    alive = ALIVE | {104}
    monkeypatch.setattr(registry, "pid_alive", lambda pid: pid in alive)
    monkeypatch.setattr(
        tools,
        "live_sessions",
        lambda **kw: registry.live_sessions(
            **{"is_alive": lambda pid: pid in alive, **kw}
        ),
    )
    with pytest.raises(SystemExit):
        main(["show", "fixer", "--home", str(home)])
    err = capsys.readouterr().err
    assert "'fixer' is ambiguous: s1, s4" in err
    # and each candidate, pasted back, resolves to exactly one session
    for candidate in ("s1", "s4"):
        assert tools.resolve(candidate, home=home).session_id == candidate


def test_spawn_profile_picks_the_home_and_says_which(tmp_path, monkeypatch, capsys):
    import sys

    spawn_module = sys.modules["crowsnest.spawn"]

    other = tmp_path / "other-home"
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"[[homes]]\nname = 'other'\npath = '{other}'\n")
    monkeypatch.setenv("CROWSNEST_CONFIG", str(cfg))
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    seen = []
    monkeypatch.setattr(
        spawn_module,
        "default_spawner",
        lambda: ((lambda argv, *, cwd, name, home: seen.append(home)), "fake"),
    )
    main(["spawn", "demo", "--cwd", "/some/repo", "--profile", "other", "--wait", "0.1"])
    out = capsys.readouterr().out
    assert seen == [other]
    assert "not confirmed" in out and str(other) in out


def test_spawn_refuses_an_unknown_profile_with_a_clear_error(
    tmp_path, monkeypatch, capsys
):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"[[homes]]\nname = 'other'\npath = '{tmp_path / 'o'}'\n")
    monkeypatch.setenv("CROWSNEST_CONFIG", str(cfg))
    monkeypatch.setattr("shutil.which", lambda cmd, **kw: None)
    with pytest.raises(SystemExit):
        main(["spawn", "demo", "--cwd", "/some/repo", "--profile", "typo"])
    err = capsys.readouterr().err
    assert "typo" in err and "other" in err


def test_spawn_row_echoes_the_model_it_started_with(tmp_path, monkeypatch, capsys):
    """The dispatcher's last chance to notice a model flag copied from another brief."""
    import sys

    spawn_module = sys.modules["crowsnest.spawn"]
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    monkeypatch.setattr(
        spawn_module,
        "default_spawner",
        lambda: ((lambda argv, *, cwd, name, home: None), "fake"),
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    main(
        [
            "spawn",
            "demo",
            "--cwd",
            "/some/repo",
            "--model",
            "sonnet",
            "--effort",
            "medium",
            "--wait",
            "0.1",
        ]
    )
    out = capsys.readouterr().out
    assert "sonnet" in out and "effort medium" in out

    # #160: no --model is the cheap default, echoed; --model "" is the account's own
    main(["spawn", "demo2", "--cwd", "/some/repo", "--wait", "0.1"])
    assert "sonnet" in capsys.readouterr().out
    main(["spawn", "demo3", "--cwd", "/some/repo", "--model", "", "--wait", "0.1"])
    assert "account's default model" in capsys.readouterr().out


def test_roster_shows_each_session_model_where_it_is_known(home, capsys, monkeypatch):
    # #160: an expensive inherited default should be visible at a glance.
    models = {101: ("opus", "flag"), 102: ("fable", "settings")}
    monkeypatch.setattr(
        tools, "_session_model", lambda pid, *, home=None: models.get(pid, ("", ""))
    )
    rows = {r["pid"]: r for r in tools.roster(home=home, activity=False)["sessions"]}
    assert (rows[101]["model"], rows[101]["model_source"]) == ("opus", "flag")
    assert (rows[102]["model"], rows[102]["model_source"]) == ("fable", "settings")
    assert rows[103]["model"] == ""
    main(["--home", str(home), "--brief"])
    out = capsys.readouterr().out
    assert "opus" in out and "fable*" in out  # * = inherited from the account's settings


def test_roster_has_no_model_column_when_no_model_is_known(home, capsys, monkeypatch):
    monkeypatch.setattr(tools, "_session_model", lambda pid, *, home=None: ("", ""))
    main(["--home", str(home), "--brief"])
    first = capsys.readouterr().out.splitlines()[0]
    monkeypatch.setattr(tools, "_session_model", lambda pid, *, home=None: ("x", "flag"))
    main(["--home", str(home), "--brief"])
    assert len(capsys.readouterr().out.splitlines()[0]) > len(first)


def test_a_second_publish_skips_itself_while_one_holds_the_lock(tmp_path, monkeypatch):
    """#226: a slow publish must not be piled on by the next scheduled tick."""
    pytest.importorskip("fcntl")  # no lock to take off POSIX
    from crowsnest import __main__ as cli
    from crowsnest.paths import data_dir
    from crowsnest.publish import PUBLISH_LOCK, try_lock

    monkeypatch.setattr(
        cli.tools, "publish", lambda **k: pytest.fail("a held lock means no render")
    )
    with try_lock(data_dir() / "publish" / PUBLISH_LOCK) as taken:
        assert taken
        assert cli.publish(to=str(tmp_path / "x.html")).startswith("skipped")
    # released: the next one runs
    seen = []
    monkeypatch.setattr(cli.tools, "push_ledgers", lambda **k: None)
    monkeypatch.setattr(
        cli.tools,
        "publish",
        lambda **k: seen.append(1) or {"bytes": 1, "to": "x", "generated": {}},
    )
    assert cli.publish(to=str(tmp_path / "x.html")).startswith("published")
    assert seen == [1]


def _bridge(home, pid, bridge):
    path = home / "sessions" / f"{pid}.json"
    rec = json.loads(path.read_text())
    rec["bridgeSessionId"] = bridge
    path.write_text(json.dumps(rec))


def test_link_prints_the_claude_ai_link_and_says_plainly_when_there_is_none(home, capsys):
    """#252: the apps have no search by name, so crowsnest names the link."""
    _bridge(home, 103, "session_01Abc")
    main(["link", "shipper", "--home", str(home)])
    out = capsys.readouterr().out
    assert "shipper" in out and "https://claude.ai/code/session_01Abc" in out
    with pytest.raises(SystemExit) as stopped:
        main(["link", "parser", "--home", str(home)])
    assert stopped.value.code == 1
    assert "no Remote Control link" in capsys.readouterr().out
    got = tools.link("shipper", home=str(home))
    assert got["remote_control"] and got["url"].endswith("session_01Abc")


def test_the_roster_shows_links_only_when_asked(home, capsys):
    _bridge(home, 103, "session_01Abc")
    main(["--home", str(home)])
    assert "claude.ai" not in capsys.readouterr().out
    main(["--links", "--home", str(home)])
    out = capsys.readouterr().out
    assert out.count("https://claude.ai/code/") == 1


def test_the_roster_lists_blocked_background_sessions_the_registry_cannot(
    home, capsys, monkeypatch
):
    """#187: a blocked `claude --bg` session holds no process, so it was invisible."""
    from crowsnest import agents

    def fake(**kw):
        return agents.blocked(
            [
                {
                    "kind": "background",
                    "state": "blocked",
                    "name": "printer-diagnose",
                    "sessionId": "9458fe9f",
                    "cwd": "/w",
                    "startedAt": 1_700_000_000_000,
                },
                {"kind": "background", "state": "done", "name": "finished-one"},
                {"kind": "interactive", "status": "idle", "name": "fixer"},
            ]
        )

    monkeypatch.setattr(agents, "blocked_background", fake)
    main(["--home", str(home)])
    assert (
        "background" not in capsys.readouterr().out
    )  # a named home keeps the registry alone
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    main([])
    out = capsys.readouterr().out
    assert "1 background session(s) wait on you" in out
    assert "claude attach printer-diagnose" in out and "finished-one" not in out


def test_link_names_the_home_asked_about_even_without_all_homes(home, tmp_path):
    """#400: the record of a one-home lookup has no home name; the home asked is the home."""
    got = tools.link("shipper", home=str(home))
    assert got["home"] == str(home) and got["account"] == ""
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'[[homes]]\nname = "tw"\npath = \'{home}\'\naccount = "twc"\n')
    named = tools.link("shipper", home=str(home), config=cfg)
    assert named["home"] == "tw" and named["account"] == "twc"


def test_a_background_session_the_roster_already_lists_is_not_listed_as_holding_no_process(
    home, monkeypatch
):
    """#402: a blocked entry that still has a live process is on the roster as a row."""
    from crowsnest import agents

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    live = tools.sessions(home=str(home))[0]
    entries = [
        {
            "kind": "background",
            "state": "blocked",
            "name": "x",
            "sessionId": live.session_id,
        },
        {"kind": "background", "state": "blocked", "name": "gone", "sessionId": "zzz"},
    ]
    got = tools.roster(home=str(home), background=lambda: agents.blocked(entries))
    assert [b["name"] for b in got["background_blocked"]] == ["gone"]


def test_all_homes_lists_the_blocked_background_sessions_of_each_home(
    home, capsys, monkeypatch
):
    """#402 item 4: `claude agents` reads one account, so --all-homes asks each home."""
    from crowsnest import agents

    row = {
        "name": "iq-job", "session_id": "q1", "cwd": "/w", "state": "blocked",
        "started_at": 1_700_000_000.0, "home": "iq",
        "attach": "CLAUDE_CONFIG_DIR=/h/iq claude attach iq-job",
    }  # fmt: skip
    monkeypatch.setattr(agents, "blocked_in_homes", lambda **kw: [row])
    monkeypatch.setattr(agents, "blocked_background", lambda **kw: [])
    main(["--all-homes"])
    out = capsys.readouterr().out
    assert "1 background session(s) wait on you" in out
    assert "CLAUDE_CONFIG_DIR=/h/iq claude attach iq-job" in out


def test_a_home_s_links_carry_its_scheme_and_can_be_printed_as_markdown(
    home, tmp_path, monkeypatch, capsys
):
    """#563: a link opens in the browser signed in to the session's account."""
    _bridge(home, 103, "session_01Abc")
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f'[[homes]]\nname = "iq"\npath = \'{home}\'\nlink_scheme = "X-Safari-HTTPS"\n'
    )
    monkeypatch.setenv("CROWSNEST_CONFIG", str(cfg))
    safari = "x-safari-https://claude.ai/code/session_01Abc"
    got = tools.link("shipper", home=str(home), config=cfg)
    assert got["url"] == "https://claude.ai/code/session_01Abc"  # the stored link stays
    assert got["link"] == safari and got["markdown"] == f"[shipper]({safari})"
    main(["link", "shipper", "--home", str(home)])
    assert capsys.readouterr().out.split() == ["shipper", "iq", safari]
    main(["link", "shipper", "--home", str(home), "--md"])
    assert capsys.readouterr().out.strip() == f"[shipper]({safari})  iq"
    main(["--links", "--home", str(home)])
    out = capsys.readouterr().out
    assert safari in out and " https://claude.ai" not in out
    main(["--links", "--md", "--home", str(home)])
    assert f"[shipper]({safari})" in capsys.readouterr().out
    rows = tools.roster(home=str(home), config=cfg)["sessions"]
    linked = [r for r in rows if r.get("session_url")]
    assert [r["session_link"] for r in linked] == [safari]


def test_a_home_without_a_scheme_prints_https_and_a_bad_one_is_refused(home, tmp_path):
    from crowsnest import config

    _bridge(home, 103, "session_01Abc")
    got = tools.link("shipper", home=str(home))
    assert got["link"] == got["url"] == "https://claude.ai/code/session_01Abc"
    for bad in ('"javascript"', '"data:"', '"not a scheme"', '"1x"', "true", "0"):
        cfg = tmp_path / "bad.toml"
        cfg.write_text(
            f"[[homes]]\nname = \"iq\"\npath = '{home}'\nlink_scheme = {bad}\n"
        )
        with pytest.raises(ValueError, match="link_scheme"):
            config.check_link_scheme(config._loaded(cfg)["homes"][0]["link_scheme"])
        # a wrong one is warned about, never a reason the homes cannot be read
        with pytest.warns(UserWarning, match="link_scheme"):
            entries = config.homes(path=cfg)
        assert [e.link_scheme for e in entries] == ["https"]
        with pytest.warns(UserWarning):
            assert tools.session_link(got["url"], home="iq", config=cfg) == got["url"]


def test_every_home_s_rows_spawn_and_revive_print_their_own_scheme(
    home, tmp_path, monkeypatch, capsys
):
    """#563 review: the two-home roster, and the lines spawn and revive print."""
    from crowsnest import __main__ as cli

    _bridge(home, 103, "session_01Abc")
    other = demo_home(tmp_path / "other")
    _bridge(other, 103, "session_02Def")
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f"[[homes]]\nname = \"tw\"\npath = '{other}'\n\n"
        f'[[homes]]\nname = "iq"\npath = \'{home}\'\nlink_scheme = "x-safari-https"\n'
    )
    monkeypatch.setenv("CROWSNEST_CONFIG", str(cfg))
    rows = tools.roster(all_homes=True, config=cfg)["sessions"]
    linked = {
        (r["label"], r["home"]): r["session_link"] for r in rows if r.get("session_url")
    }
    assert linked == {
        ("shipper", "iq"): "x-safari-https://claude.ai/code/session_01Abc",
        ("shipper", "tw"): "https://claude.ai/code/session_02Def",  # its own scheme
    }
    url = "https://claude.ai/code/session_9"
    started = {
        "name": "w",
        "pid": 7,
        "session_id": "s" * 8,
        "session_url": url,
        "how": "tmux",
        "home": str(home),
        "model": "",
        "model_source": "none",
    }
    monkeypatch.setattr(cli, "_spawn", lambda *a, **k: dict(started))
    monkeypatch.setattr(cli.tools, "dispatch_overlap", lambda *a, **k: {})
    main(["spawn", "w", "--cwd", str(tmp_path), "--prompt", "p"])
    assert "x-safari-https://claude.ai/code/session_9" in capsys.readouterr().out
    revived = {
        "name": "w",
        "action": "resumed",
        "pid": 7,
        "session_url": url,
        "same_link": True,
        "home": "iq",
        "model": "",
        "effort": "",
    }
    monkeypatch.setattr(cli.tools, "revive", lambda *a, **k: dict(revived))
    main(["revive", "w", "--cwd", str(tmp_path)])
    assert "x-safari-https://claude.ai/code/session_9" in capsys.readouterr().out
