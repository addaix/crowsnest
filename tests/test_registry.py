from fixtures import alive, demo_home, registry_record, write_registry

from crowsnest.registry import live_sessions, transcript_path


def test_lists_only_living_sessions_most_urgent_first(tmp_path):
    home = demo_home(tmp_path)
    sessions = live_sessions(home=home, is_alive=alive)
    assert [s.name for s in sessions] == ["shipper", "parser", "fixer"]
    assert [s.status for s in sessions] == ["waiting", "busy", "idle"]
    assert sessions[0].waiting_for == "input needed"
    assert sessions[0].project == "other_proj"
    assert all(s.transcript.endswith(f"{s.session_id}.jsonl") for s in sessions)


def test_dead_pid_is_not_reported_even_with_a_registry_file(tmp_path):
    home = demo_home(tmp_path)
    assert "ghost" not in {s.name for s in live_sessions(home=home, is_alive=alive)}
    assert "ghost" in {
        s.name for s in live_sessions(home=home, is_alive=lambda pid: True)
    }


def test_transcript_path_falls_back_to_a_search_when_the_slug_guess_misses(tmp_path):
    home = demo_home(tmp_path)
    found = transcript_path("/some/where/else", "s3", home=home)
    assert found.is_file() and found.name == "s3.jsonl"
    missing = transcript_path("/w/demo", "nope", home=home)
    assert not missing.exists() and missing.name == "nope.jsonl"


def test_malformed_and_foreign_files_are_skipped(tmp_path):
    home = demo_home(tmp_path)
    (home / "sessions" / "notes.json").write_text("{}")
    (home / "sessions" / "104.json").write_text("not json")
    write_registry(home, {**registry_record(105, "s9"), "pid": "105"})  # wrong type
    names = {s.name for s in live_sessions(home=home, is_alive=lambda pid: True)}
    assert names == {"fixer", "parser", "shipper", "ghost"}


def test_label_falls_back_to_the_session_id_head(tmp_path):
    home = demo_home(tmp_path)
    write_registry(home, registry_record(106, "abcdef12-rest", status="idle"))
    unnamed = [
        s for s in live_sessions(home=home, is_alive=lambda pid: True) if s.pid == 106
    ]
    assert unnamed[0].label == "abcdef12"


def test_remote_home_uses_freshness_instead_of_pids(tmp_path):
    from crowsnest.registry import fresh_within

    home = demo_home(tmp_path)
    write_registry(
        home,
        registry_record(
            555, "s5", name="far-fresh", status="idle", status_at_ms=1_000_000_000
        ),
    )
    write_registry(
        home,
        registry_record(556, "s6", name="far-stale", status="idle", status_at_ms=1_000),
    )
    rule = fresh_within(3600, now=lambda: 1_000_000.0 + 60)
    names = {s.name for s in live_sessions(home=home, is_live=rule, home_name="server")}
    assert "far-fresh" in names and "far-stale" not in names
    assert all(
        s.home == "server"
        for s in live_sessions(home=home, is_live=rule, home_name="server")
    )


def test_a_remote_control_session_carries_its_claude_ai_url(tmp_path):
    home = demo_home(tmp_path)
    write_registry(
        home,
        {
            **registry_record(301, "rc1", name="remote", status="idle"),
            "bridgeSessionId": "session_01XYZ",
        },
    )
    [s] = [
        s
        for s in live_sessions(home=home, is_alive=lambda pid: True)
        if s.name == "remote"
    ]
    assert s.remote_control is True
    assert s.session_url == "https://claude.ai/code/session_01XYZ"
    assert s.as_dict()["session_url"] == s.session_url
    [plain] = [
        s
        for s in live_sessions(home=home, is_alive=lambda pid: True)
        if s.name == "fixer"
    ]
    assert plain.session_url == ""


def test_pid_domain_uses_the_machine_id_not_the_boot_id(tmp_path, monkeypatch):
    """Claude Code's Linux pidDomain carries the machine id, stable across reboots; with
    the boot id instead, every local session read as another machine's and the
    switchboard refused them all."""
    import os

    from crowsnest import registry

    monkeypatch.setattr(os, "readlink", lambda p: "pid:[42]")
    monkeypatch.setattr(registry.sys, "platform", "linux")
    machine = tmp_path / "machine-id"
    machine.write_text("08791b04666749ff80c9ae44546f11ae\n")
    boot = tmp_path / "boot_id"
    boot.write_text("b7c443b7-93b3-483a-a3c9-7ba728f05569\n")
    got = registry.pid_domain(
        id_files=(str(tmp_path / "missing"), str(machine), str(boot))
    )
    assert got == "linux:08791b04666749ff80c9ae44546f11ae:pid:[42]"
    assert registry.pid_domain(id_files=(str(boot),)) == (
        "linux:b7c443b793b3483aa3c97ba728f05569:pid:[42]"
    )
