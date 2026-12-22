"""What the unlanded check reads once: a session's commands, a shared checkout (#642)."""

import subprocess
import threading
import time

import pytest

from crowsnest import ownwork


def _run(git):
    return dict(git=git, is_landed=lambda repo, rev: True, prs=lambda slug, branch: [])


def test_sessions_that_share_a_checkout_wait_for_one_scan():
    calls, memo = [], {}

    def git(args, *, cwd):
        calls.append(args[0])
        time.sleep(0.1)
        return "said"

    said = []

    def ask():
        run = ownwork._Run(**_run(git), memo=memo)  # a session's own, one memo for all
        said.append(run.ask(["status"], cwd="/srv/app"))

    threads = [threading.Thread(target=ask) for _ in range(6)]
    [t.start() for t in threads]
    [t.join(5) for t in threads]
    assert said == ["said"] * 6 and calls == ["status"]


def test_a_scan_that_timed_out_is_not_tried_again_by_the_next():
    calls, memo = [], {}

    def git(args, *, cwd):
        calls.append(args[0])
        raise subprocess.TimeoutExpired("git", 1)

    for _ in range(2):
        with pytest.raises(subprocess.TimeoutExpired):
            ownwork._Run(**_run(git), memo=memo).ask(["status"], cwd="/srv/app")
    assert calls == ["status"]


def test_another_failure_is_asked_again():
    answers = [RuntimeError("index.lock"), "said"]

    def git(args, *, cwd):
        got = answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    run = ownwork._Run(**_run(git), memo={})
    with pytest.raises(RuntimeError):
        run.ask(["status"], cwd="/srv/app")
    assert run.ask(["status"], cwd="/srv/app") == "said"


def test_commands_are_split_once_however_many_worktrees_ask(monkeypatch):
    seen = []
    real = ownwork.split_parts

    def counted(text):
        seen.append(text)
        return real(text)

    monkeypatch.setattr(ownwork, "_SPLITS", (counted, ownwork._PARTS.split))
    commands = tuple(
        ownwork.Command(text=f"cd /srv/w{n} && make x{n}", cwd="/srv") for n in range(9)
    )
    work = ownwork.OwnWork(commands=commands)
    for n in range(30):
        assert work.worked_in(f"/srv/w{n}") == (n < 9)
        work.stashed_in([f"/srv/w{n}"])
    assert len(seen) == 9
