"""Moving work off an overloaded box (#635): every rule with injected readings, no second
machine needed."""

from __future__ import annotations

import shlex

import pytest

from crowsnest import offload, resources
from crowsnest.config import GuardSettings, boxes

IQB = offload.Box("iqb", ssh="iqb", paths=(("/Users/me/proj", "/root/proj"),))
TWB = offload.Box("twb", ssh="twb")


def probe_answers(answers: dict):
    """A ``run`` for :func:`offload.read_boxes`: each destination's probe line, or raise."""

    def run(dest, command, **_):
        got = answers[dest]
        if isinstance(got, Exception):
            raise got
        return got

    return run


# ------------------------------------------------------------------ reading the boxes


def test_every_box_is_read_and_an_unreachable_one_is_a_reading_not_a_crash():
    got = offload.read_boxes(
        [IQB, TWB],
        run=probe_answers({"iqb": "0.3 0.4 0.5 16\n", "twb": RuntimeError("timed out")}),
    )
    assert got[0] == {
        "box": "iqb",
        "load": {"1m": 0.3, "5m": 0.4, "15m": 0.5, "cores": 16, "per_core": 0.03},
    }
    assert got[1] == {"box": "twb", "error": "timed out"}


def test_a_box_has_room_under_half_the_threshold_emptiest_first():
    got = [
        {"box": "a", "load": {"per_core": 1.9}},
        {"box": "b", "load": {"per_core": 2.0}},  # half of 4: no room
        {"box": "c", "load": {"per_core": 0.2}},
    ]
    assert [r["box"] for r in offload.with_room(got, per_core_above=4)] == ["c", "a"]
    assert offload.with_room(got, per_core_above=0) == []


# ------------------------------------------------------------------ the guard's handover


def loaded(per_core: float):
    """A resource reading with only the load, at ``per_core`` on ten cores."""

    def read(**_):
        return {
            "load": {
                "1m": per_core * 10,
                "5m": per_core * 10,
                "15m": per_core * 10,
                "cores": 10,
                "per_core": per_core,
            },
            "top": {"by_cpu": [{"program": "node", "cpu": 900}]},
        }

    return read


def run_check(tmp_path, per_core, *, at, handover, after=30):
    settings = GuardSettings(
        resources=True,
        handler="cn-lookout",
        handover_after_minutes=after,
        propose_every_hours=0,
    )
    return resources.check(
        settings,
        read=loaded(per_core),
        handover=handover,
        state_path=tmp_path / "state.json",
        now=at,
    )


def test_a_sustained_load_crossing_is_handed_on_once(tmp_path):
    calls = []

    def hand(reading, crossed, minutes):
        calls.append(minutes)
        return {"to": "cn-lookout", "delivered": True}

    t0 = 1_000_000.0
    assert "handover" not in run_check(tmp_path, 6, at=t0, handover=hand)
    assert "handover" not in run_check(tmp_path, 6, at=t0 + 29 * 60, handover=hand)
    out = run_check(tmp_path, 6, at=t0 + 31 * 60, handover=hand)
    assert out["handover"]["delivered"] is True
    assert "handover" not in run_check(tmp_path, 6, at=t0 + 60 * 60, handover=hand)
    assert calls == [31.0]


def test_a_handover_that_did_not_go_is_tried_again_next_tick(tmp_path):
    answers = iter([{"delivered": False, "why": "busy"}, {"delivered": True}])
    t0 = 1_000_000.0
    run_check(tmp_path, 6, at=t0, handover=lambda *a: next(answers))
    first = run_check(tmp_path, 6, at=t0 + 31 * 60, handover=lambda *a: next(answers))
    again = run_check(tmp_path, 6, at=t0 + 47 * 60, handover=lambda *a: next(answers))
    assert first["handover"]["delivered"] is False
    assert again["handover"]["delivered"] is True


def test_a_new_crossing_is_handed_on_again(tmp_path):
    calls = []

    def hand(*_):
        calls.append(1)
        return {"delivered": True}

    t0 = 1_000_000.0
    run_check(tmp_path, 6, at=t0, handover=hand)
    run_check(tmp_path, 6, at=t0 + 31 * 60, handover=hand)
    run_check(tmp_path, 0.5, at=t0 + 40 * 60, handover=hand)  # the crossing ends
    later = t0 + 7 * 3600  # past alert_every_hours (6)
    run_check(tmp_path, 6, at=later, handover=hand)
    run_check(tmp_path, 6, at=later + 31 * 60, handover=hand)
    assert len(calls) == 2


def test_a_handover_that_raises_never_stops_the_tick(tmp_path):
    def broken(*_):
        raise OSError("no socket")

    t0 = 1_000_000.0
    out = run_check(tmp_path, 6, at=t0, handover=broken, after=0)
    assert out["handover"] == {
        "delivered": False,
        "error": "OSError: no socket",
        "at": t0,
    }
    page = resources.render(
        __import__("json").loads((tmp_path / "state.json").read_text())
    )
    assert "Load handed on" in page and "no socket" in page


def test_the_handover_names_every_box_the_one_with_room_and_the_movable_work():
    told = []
    got = offload.handover(
        loaded(6)(),
        {"load": "load 6 per core (above 4)"},
        42,
        to="cn-lookout",
        host="mac",
        per_core_above=4,
        boxes=[IQB, TWB],
        landers=["me/app"],
        read=lambda bx: offload.read_boxes(
            bx, run=probe_answers({"iqb": "0.3 0.3 0.3 16", "twb": "30 30 30 8"})
        ),
        tell=lambda to, text: told.append((to, text)),
    )
    assert got["delivered"] is True and got["room"] == "iqb"
    [(to, text)] = told
    assert to == "cn-lookout"
    assert "iqb: load 0.3 on 16 cores" in text and "twb: load 30.0 on 8 cores" in text
    assert "Box with room: iqb" in text
    assert "crowsnest lander tick me/app --dry-run` on iqb" in text
    assert "node 900%" in text
    assert "Running sessions stay" in text


def test_with_no_box_with_room_nothing_is_proposed_to_move():
    got = offload.handover(
        loaded(6)(),
        {"load": "load 6"},
        40,
        to="h",
        host="mac",
        per_core_above=4,
        boxes=[TWB],
        landers=["me/app"],
        read=lambda bx: [{"box": "twb", "error": "down"}],
        tell=lambda *_: None,
    )
    assert got["room"] == ""
    assert "No box has room" in got["text"] and "lander tick" not in got["text"]


def test_a_refused_tell_is_not_delivered():
    def refuse(*_):
        raise RuntimeError("no live session named h")

    got = offload.handover(
        loaded(6)(),
        {},
        40,
        to="h",
        host="mac",
        per_core_above=4,
        boxes=[],
        read=lambda bx: [],
        tell=refuse,
    )
    assert got["delivered"] is False and "no live session" in got["why"]


def test_a_load_that_crosses_and_clears_is_handed_on_once_per_alert_window(tmp_path):
    calls = []

    def hand(*_):
        calls.append(1)
        return {"delivered": True}

    t0 = 1_000_000.0
    for minute in (0, 31, 40, 41, 72, 80, 81, 112):  # over, over, clear, over...
        run_check(
            tmp_path, 0.5 if minute in (40, 80) else 6, at=t0 + minute * 60, handover=hand
        )
    assert len(calls) == 1  # alert_every_hours (6) has not passed


def test_a_failed_handover_waits_before_it_is_tried_again(tmp_path):
    calls = []

    def hand(*_):
        calls.append(1)
        return {"delivered": False, "why": "not live"}

    t0 = 1_000_000.0
    for minute in (0, 31, 36, 41, 47):
        run_check(tmp_path, 6, at=t0 + minute * 60, handover=hand)
    assert len(calls) == 2  # at 31 and 47, not every tick


def test_without_a_handover_the_state_is_what_it_was(tmp_path):
    t0 = 1_000_000.0
    settings = GuardSettings(resources=True, propose_every_hours=0)
    for at in (t0, t0 + 3600):
        out = resources.check(
            settings, read=loaded(6), state_path=tmp_path / "state.json", now=at
        )
    assert "handover" not in out
    assert "handover" not in (tmp_path / "state.json").read_text()


# ------------------------------------------------------------------ config


def test_boxes_are_read_from_the_config(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[[boxes]]\nname = "iqb"\nssh = "root@iqb"\ncommand = "/root/.local/bin/crowsnest"\n'
        'paths = { "/Users/me/proj" = "/root/proj" }\n'
    )
    [box] = boxes(path=cfg)
    assert box.ssh == "root@iqb" and box.where("/Users/me/proj/t/x") == "/root/proj/t/x"


@pytest.mark.parametrize(
    "entry, words",
    [
        ('name = "a"', "ssh destination"),
        ('name = "a"\nssh = "-oProxyCommand=x"', "ssh destination"),
        ('name = "a"\nssh = "a"\npaths = { "/x" = "relative" }', "absolute"),
        ('name = "a"\nssh = "a"\nhost = "a"', "has no host"),
    ],
)
def test_a_bad_box_is_refused(tmp_path, entry, words):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"[[boxes]]\n{entry}\n")
    with pytest.raises(ValueError, match=words):
        boxes(path=cfg)


def test_a_handler_needs_the_resource_check():
    with pytest.raises(ValueError, match="needs resources"):
        GuardSettings(handler="h")


# ------------------------------------------------------------------ spawn


def test_a_spawn_on_a_box_runs_that_boxs_crowsnest_in_the_same_folder_there():
    ran = []

    def run(dest, command, **kw):
        ran.append((dest, shlex.split(command)))
        return 0, "s1  pid 9  session abc\n", ""

    code, out, _ = offload.spawn_there(
        IQB,
        "s1",
        cwd="/Users/me/proj/t/app",
        prompt="do it; rm -rf /",
        options=["--model=sonnet"],
        run=run,
    )
    assert code == 0 and out.startswith("s1")
    [(dest, argv)] = ran
    assert dest == "iqb"
    assert argv == [
        "crowsnest",
        "spawn",
        "s1",
        "--cwd=/root/proj/t/app",
        "--prompt=do it; rm -rf /",  # one argument there, never a second command
        "--model=sonnet",
    ]


def test_the_boxs_command_is_used_as_configured_so_a_tilde_still_expands():
    box = offload.Box(
        "iqb", ssh="iqb", command="~/.local/bin/crowsnest", paths=(("/", "/"),)
    )
    sent = []
    offload.spawn_there(
        box, "s1", cwd="/x", run=lambda d, c, **k: sent.append(c) or (0, "", "")
    )
    assert sent[0].startswith("~/.local/bin/crowsnest spawn s1 ")


def test_a_prompt_too_long_for_one_argument_is_refused():
    with pytest.raises(ValueError, match="too long"):
        offload.spawn_there(
            IQB,
            "s1",
            cwd="/Users/me/proj",
            prompt="x" * 200_000,
            run=lambda *a, **k: (0, "", ""),
        )


def test_a_root_mapping_places_every_folder():
    assert offload.box_path("/Users/x/a", [("/", "/srv")]) == "/srv/Users/x/a"


def test_a_folder_with_no_place_on_the_box_is_refused():
    with pytest.raises(ValueError, match="no folder on twb"):
        offload.spawn_there(
            TWB, "s1", cwd="/Users/me/proj/x", run=lambda *a, **k: (0, "", "")
        )


@pytest.fixture
def over_config(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        "[guard]\nload_per_core_above = 4\n\n"
        '[[boxes]]\nname = "twb"\nssh = "twb"\n\n'
        '[[boxes]]\nname = "iqb"\nssh = "iqb"\npaths = { "/Users/me/proj" = "/root/proj" }\n'
    )
    monkeypatch.setenv("CROWSNEST_CONFIG", str(cfg))


def test_spawn_reads_other_boxes_only_when_this_box_is_over(over_config):
    from crowsnest import __main__ as cli

    reads = []

    def read(bx):
        reads.append(1)
        return [{"box": "iqb", "load": {"per_core": 0.1}}]

    assert (
        cli._box_with_room(
            "/Users/me/proj/a", local_load=lambda: {"per_core": 1.0}, read=read
        )
        is None
    )
    assert reads == []  # no ssh on the normal path
    over = cli._box_with_room(
        "/Users/me/proj/a", local_load=lambda: {"per_core": 6.0}, read=read
    )
    assert over["box"].name == "iqb" and over["here"] == 6.0 and over["there"] == 0.1


def test_spawn_picks_the_emptiest_box_that_has_a_place_for_the_folder(over_config):
    from crowsnest import __main__ as cli

    both = lambda bx: [
        {"box": "twb", "load": {"per_core": 0.05}},  # emptier, but no paths
        {"box": "iqb", "load": {"per_core": 0.1}},
    ]
    over = cli._box_with_room(
        "/Users/me/proj/a", local_load=lambda: {"per_core": 6.0}, read=both
    )
    assert over["box"].name == "iqb"
    full = lambda bx: [{"box": "iqb", "load": {"per_core": 3.0}}]
    assert (
        cli._box_with_room(
            "/Users/me/proj/a", local_load=lambda: {"per_core": 6.0}, read=full
        )
        is None
    )


def test_spawn_anywhere_refuses_what_it_cannot_carry(over_config):
    from crowsnest import __main__ as cli

    with pytest.raises(ValueError, match="cannot carry --profile, --reports-to"):
        cli.spawn(
            "s1", cwd="/Users/me/proj/a", anywhere=True, profile="iq", reports_to="x"
        )


ROOMY = {"box": IQB, "here": 6.0, "there": 0.1}


def test_spawn_anywhere_starts_the_session_on_the_box_and_says_so():
    from crowsnest import __main__ as cli

    ran = []
    out = cli._spawn_on_box(
        ROOMY,
        "s1",
        cwd="/Users/me/proj/t/app",
        prompt="go",
        add_dirs=["/Users/me/proj/t/lib"],
        run=lambda dest, command, **kw: (
            ran.append(shlex.split(command)) or (0, "s1 row", "")
        ),
    )
    assert out.startswith("started on iqb, not here")
    assert "--add-dirs=/root/proj/t/lib" in ran[0]
    with pytest.raises(ValueError, match="no folder on iqb"):
        cli._spawn_on_box(
            ROOMY,
            "s1",
            cwd="/Users/me/proj/t/app",
            prompt="go",
            add_dirs=["/elsewhere"],
            run=lambda *a, **k: (0, "", ""),
        )


def test_a_far_spawn_that_did_not_register_or_answer_is_never_a_plain_failure(capsys):
    from crowsnest import __main__ as cli

    with pytest.raises(SystemExit) as stop:
        cli._spawn_on_box(
            ROOMY,
            "s1",
            cwd="/Users/me/proj/a",
            prompt="go",
            run=lambda *a, **k: (cli.EX_UNREGISTERED, "s1: not confirmed", ""),
        )
    assert stop.value.code == cli.EX_UNREGISTERED
    assert "before trying again" in capsys.readouterr().out

    def slow(*a, **k):
        raise offload.FarTimeout("no answer from iqb in 180 s")

    with pytest.raises(SystemExit) as stop:
        cli._spawn_on_box(ROOMY, "s1", cwd="/Users/me/proj/a", prompt="go", run=slow)
    assert stop.value.code == cli.EX_UNREGISTERED
    assert "may have started on iqb" in capsys.readouterr().out
    with pytest.raises(SystemExit) as stop:
        cli._spawn_on_box(
            ROOMY,
            "s1",
            cwd="/Users/me/proj/a",
            prompt="go",
            run=lambda *a, **k: (75, "", "the machine is full"),
        )
    assert stop.value.code == 75  # still "try later"
    with pytest.raises(SystemExit) as stop:
        cli._spawn_on_box(
            ROOMY,
            "s1",
            cwd="/Users/me/proj/a",
            prompt="go",
            run=lambda *a, **k: (255, "", "Connection reset"),
        )
    assert stop.value.code == cli.EX_UNREGISTERED


def test_spawn_anywhere_always_states_the_permission_mode(over_config, monkeypatch):
    from crowsnest import __main__ as cli

    monkeypatch.setattr(cli, "_box_with_room", lambda cwd: ROOMY)
    sent = {}
    monkeypatch.setattr(
        cli, "_spawn_on_box", lambda roomy, name, **kw: sent.update(kw) or "ok"
    )
    cli.spawn("s1", cwd="/Users/me/proj/a", anywhere=True, permission_mode="")
    assert "--permission-mode=" in sent["options"]  # never left to the far box's default
    assert sent["add_dirs"] == []
    cli.spawn(
        "s1", cwd="/Users/me/proj/a", anywhere=True, permission_mode="", add_dirs="../lib"
    )
    assert sent["add_dirs"] == ["/Users/me/proj/a/../lib"]  # against --cwd, not here


def test_spawn_anywhere_states_this_boxs_memory_limit(over_config, monkeypatch):
    from crowsnest import __main__ as cli
    from crowsnest import memlimit

    monkeypatch.setattr(cli, "_box_with_room", lambda cwd: ROOMY)
    sent = {}
    monkeypatch.setattr(
        cli, "_spawn_on_box", lambda roomy, name, **kw: sent.update(kw) or "ok"
    )

    def limits(**given):
        cli.spawn("s1", cwd="/Users/me/proj/a", anywhere=True, **given)
        return [o for o in sent["options"] if o.startswith("--memory-max")]

    assert limits() == []  # none here: the far box's own rule
    assert limits(memory_max="2G") == ["--memory-max=2G"]
    assert limits(memory_max="") == ["--memory-max="]
    monkeypatch.setattr(memlimit, "own_limit", lambda: 1 << 30)
    assert limits() == [f"--memory-max={1 << 30}"]
