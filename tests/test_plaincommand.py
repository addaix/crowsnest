"""A command that Claude Code may hold for a person is refused at once, and plain ones run
(#857): each shape by itself, the hook as Claude Code calls it, and its registration."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from crowsnest.config import PlainCommandSettings, plain_command_settings
from crowsnest.init import HOOKS, OPT_IN_HOOKS, init
from crowsnest.plaincommand import DFLT_ALLOWED, PREFILTER, RULES, handle, refused

NOTE = "cat > n.py <<'E'\nx = 1\nE\n"

REFUSED = {
    "zsh": [
        "for x in ${(f)lines}; do echo $x; done",
        'echo "${(j:,:)names}"',
        "ls -d *(/)",
        "cp logs/*(.om[1]) /tmp/last",
        "cp logs/*(.om[1,3]) /tmp",
        "ls file?(N)",
        "for w in ${=words}; do echo $w; done",
    ],
    "sed": [
        r"""sed -i 's/<a href=\"x\">/<b>/' f.html && git diff""",
        r"git pull && sed -i 's/v1\.2/v1.3/' setup.cfg && git commit -qam x",
        r"cd web; sed -i '' -e 's/\/old/\/new/' a.ts; npm test",
        r"sed --in-place 's/a\+/b/' f | cat",
        r"sed -Ei 's/a\.b/c/' f && git diff",
        r"sed -ri.bak 's/a\.b/c/' f && git diff",
    ],
    "heredoc": [
        NOTE + "python3 n.py && rm n.py",
        NOTE + "python3 n.py\nsed -i s/a/b/ f.txt",
        "cd a && python3 - <<'E' && git clean -fd\nprint(1)\nE",
        "cat <<A > a; cat <<B > b\n1\nA\n2\nB\nfind . -name x -delete",
    ],
    "rm": [
        'rm -rf "$OUT"',
        "cd /tmp && rm -rf $BUILD/*",
        "x=$(cat where); rm -r $x/old",
        "ls; sudo rm -f ${name}.txt",
        'E=; rm -rf "$E/x"',
        'rm\t-rf "$X"',
        'rm \\\n -rf "$X"',
        '# do not ask, it\'s fine\nrm -rf "$X"',
        'case $a in x) rm -rf "$X";; esac',
        "y=$(rm -rf $X/y)",
        'timeout 5 rm -rf "$X"; env A=b rm "$Y"; sudo -n rm "$Z"',
    ],
}

PLAIN = [
    "git status -sb && git log --oneline -3",
    "ls *.py | head; wc -l $(git ls-files)",
    NOTE,
    NOTE + "python3 n.py && git add n.py",
    "git commit -F - <<'E'\nrm -rf $x and ${(f)y}, then *(.)\nE",
    "sed -i 's/a/b/' f && git diff",
    r"sed -i 's/a\.b/c/' f",
    r"sed -n 's/a\.b/c/p' f && ls",
    "rm -rf build dist",
    'rm -rf "${OUT:?}/x"',
    'D=/tmp/x; mkdir -p "$D"; rm -rf "$D"',
    'T=$(mktemp -d) && cd "$T" && make; rm -rf "$T"',
    'for f in a b; do rm "$f.txt"; done',
    "echo 'rm $x' > note; grep 'sed -i' note",
    'case "$1" in a*) ls;; (b) pwd;; esac',
    "f() { ls; }; f; arr=(a b); echo ${arr[0]} $((1<<20))",
    "python3 -c 'print([f(x) for x in y])'",
    "bash /tmp/steps.sh",
    'n="$(python3 -c "print(2*(3))")"; echo "$n"',
    "echo $((5*(10-3))); sleep $((N*(60-5)))",
    "sed -i 's/a\\.b/c/' \\\n f.txt",
    'for f in $(git ls-files "*.orig"); do rm "$f"; done; for f in "$@"; do rm "$f"; done',
    'ls | while read -r f; do rm "$f"; done',
    '[ -n "$D" ] && rm -rf "$D"; rm -rf "$HOME/.cache/foo"',
    "git checkout clean && git commit -F - <<'E' && git push\nwords\nE",
    "",
    "echo 'never closed",
]


@pytest.mark.parametrize(
    "rule, command", [(rule, c) for rule, commands in REFUSED.items() for c in commands]
)
def test_a_command_that_may_be_held_is_refused(rule, command):
    assert rule in refused(command)
    assert rule not in refused(command, allow=[rule])


@pytest.mark.parametrize("command", PLAIN)
def test_a_plain_command_runs(command):
    assert refused(command) == []


def test_every_heredoc_with_more_after_it_only_where_the_config_asks(tmp_path):
    command = NOTE + "python3 n.py"
    assert refused(command) == []
    assert refused(command, allow=[]) == ["any-heredoc"]
    config = tmp_path / "config.toml"
    config.write_text("[plain_commands]\nallow = []\n")
    assert plain_command_settings(path=config).allow == ()
    assert set(DFLT_ALLOWED) < set(RULES)


def _payload(command, tool="Bash"):
    return {"tool_name": tool, "tool_input": {"command": command}, "session_id": "s1"}


EVERYWHERE = PlainCommandSettings(sessions="all", allow=())


@pytest.mark.parametrize(
    "payload",
    [{}, {"tool_name": "Bash"}, _payload(None), _payload('rm "$x"', tool="Monitor")],
)
def test_what_is_no_bash_command_is_let_through(payload):
    assert handle(payload, settings=EVERYWHERE) == ""


def _hook(given, tmp_path, sessions="all"):
    config = tmp_path / "config.toml"
    if sessions:
        config.write_text(f'[plain_commands]\nsessions = "{sessions}"\n')
    return subprocess.run(
        [sys.executable, "-m", "crowsnest", "hook", "plain-command"],
        input=given,
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "CROWSNEST_CONFIG": str(config),
            "CROWSNEST_DATA_DIR": str(tmp_path / "data"),
        },
    )


def test_the_hook_refuses_by_its_exit_code_and_says_what_to_do(tmp_path):
    done = _hook(json.dumps(_payload('rm -rf "$OUT"')), tmp_path)
    assert (done.returncode, done.stdout) == (2, "")
    for said in ("may be empty", "script", "bash"):
        assert said in done.stderr
    assert "$OUT" not in done.stderr


@pytest.mark.parametrize("sessions", ["", "none", "spawned"])
def test_a_session_somebody_started_is_refused_nothing_unless_the_config_says_all(
    tmp_path, sessions
):
    done = _hook(json.dumps(_payload('rm -rf "$OUT"')), tmp_path, sessions)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.mark.parametrize("sessions, refuses", [("spawned", True), ("none", False)])
def test_a_session_crowsnest_started_is_refused_where_the_config_asks(
    tmp_path, sessions, refuses
):
    from crowsnest.lineage import record_spawn, spawned_sessions

    lines = tmp_path / "lineage.jsonl"
    record_spawn("work", child_session_id="s1", lineage_path=lines)
    said = handle(
        _payload('rm -rf "$OUT"'),
        settings=PlainCommandSettings(sessions=sessions),
        spawned=lambda: spawned_sessions(lineage_path=lines),
    )
    assert bool(said) is refuses


@pytest.mark.parametrize("given", [json.dumps(_payload("ls -la")), "not json", "[]", ""])
def test_the_hook_says_nothing_of_any_other(tmp_path, given):
    done = _hook(given, tmp_path)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.mark.skipif(not shutil.which("sh"), reason="needs a POSIX shell")
def test_the_registered_line_starts_python_for_every_command_a_rule_refuses(tmp_path):
    """And for few others: it stands in for `crowsnest` with a script that says so."""
    fake = tmp_path / "bin" / "crowsnest"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\ncat; echo " $*"\n')
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}"}

    def started(command):
        payload = json.dumps({**_payload(command), "permission_mode": "default"})
        done = subprocess.run(
            ["sh", "-c", PREFILTER], input=payload, capture_output=True, text=True,
            check=False, env=env,
        )  # fmt: skip
        assert (done.returncode, done.stderr) == (0, "")
        assert done.stdout in ("", f"{payload} hook plain-command\n")
        return bool(done.stdout)

    for commands in REFUSED.values():
        assert all(started(command) for command in commands)
    assert not any(
        started(c) for c in ("ls -la", "git log $x", "npm run format", "echo $HOME")
    )


@pytest.mark.parametrize(
    "config, registered",
    [
        ("", False),
        ('[plain_commands]\nallow = ["sed"]\n', False),
        ('[plain_commands]\nsessions = "none"\n', False),
        ('[plain_commands]\nsessions = "spawned"\n', True),
        ('[plain_commands]\nsessions = "all"\n', True),
    ],
)
def test_init_registers_the_hook_only_where_the_config_asks(
    tmp_path, monkeypatch, config, registered
):
    path = tmp_path / "config.toml"
    path.write_text(config)
    monkeypatch.setenv("CROWSNEST_CONFIG", str(path))
    plan = init(
        directory=tmp_path / "w", home=tmp_path / "h", store=tmp_path / "d", hooks=True
    )
    settings = json.loads((tmp_path / "h" / "settings.json").read_text())
    pre = settings["hooks"]["PreToolUse"]
    commands = [entry["command"] for group in pre for entry in group["hooks"]]
    assert (PREFILTER in commands) is registered
    assert any(h["command"] == PREFILTER for h in plan["hooks"]) is registered
    assert not any(h["command"] == PREFILTER for h in HOOKS)
    (hook,) = [h for h in OPT_IN_HOOKS if h["command"] == PREFILTER]
    assert (hook["matcher"], hook["scope"], hook["async"]) == ("Bash", "user", False)


def test_a_config_that_cannot_be_read_stops_init_before_it_writes(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('[plain_commands]\nsessions = "some"\n')
    monkeypatch.setenv("CROWSNEST_CONFIG", str(path))
    with pytest.raises(ValueError, match="none, spawned, all"):
        init(directory=tmp_path / "w", home=tmp_path / "h", store=tmp_path / "d")
    assert not (tmp_path / "w").exists() and not (tmp_path / "d").exists()
