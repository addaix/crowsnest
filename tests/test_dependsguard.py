"""Land in order across repositories (#309): which merge, when to refuse, the switch.

Synthetic repositories and a fake forge only: the checker stands in for mergeset's
reading of a PR's ``Depends-On`` lines and its dependencies' state.
"""

import json
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("mergeset.depends")

from mergeset.depends import (
    BLOCKED,
    READY,
    WAITING,
    ChangeRef,
    DependencyState,
    DependsReport,
)

from crowsnest.dependsguard import (
    PRE_MERGE,
    handle,
    hook_output,
    merge_targets,
    resolve_target,
)
from crowsnest.init import HOOKS, merged_hooks

LIB = ChangeRef("o/lib", 12)


def _config(tmp_path, body=""):
    path = tmp_path / "config.toml"
    path.write_text(body)
    return path


def _checkout(path: Path, remote: str, branch: str = "main") -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", branch, str(path)], check=True)
    subprocess.run(
        ["git", "-C", str(path), "remote", "add", "origin", remote], check=True
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(path),
            "-c",
            "user.email=t@example.com",
            "-c",
            "user.name=T",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "start",
        ],
        check=True,
    )
    return path


def _bash(command, cwd=""):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _checker(statuses):
    """A checker over ``{(repo, number): [dependency status, ...]}``; unknown PRs declare none."""
    asked = []

    def checker(repo_spec, number):
        asked.append((repo_spec, number))
        deps = tuple(
            DependencyState(ChangeRef("o/lib", 12 + i), status, status)
            for i, status in enumerate(statuses.get((repo_spec, number), ()))
        )
        return DependsReport(f"{repo_spec}#{number}", deps)

    checker.asked = asked
    return checker


# --- which PR a command merges ------------------------------------------------------


@pytest.mark.parametrize(
    "command, targets",
    [
        ("gh pr merge 5 --squash --delete-branch", [{"pr": "5", "repo": ""}]),
        ("gh pr merge --squash -R o/app 5", [{"pr": "5", "repo": "o/app"}]),
        ("gh pr merge --repo=o/app 5", [{"pr": "5", "repo": "o/app"}]),
        ('gh pr merge 5 --squash --subject "fix 7" --body x', [{"pr": "5", "repo": ""}]),
        ("gh pr merge feature-x", [{"pr": "feature-x", "repo": ""}]),
        (
            "gh pr merge 5 -R o/a && gh pr merge 6 -R o/b",
            [{"pr": "5", "repo": "o/a"}, {"pr": "6", "repo": "o/b"}],
        ),
        ("gh pr view 5 && gh pr checks 5", []),
    ],
)
def test_merge_targets(command, targets):
    assert merge_targets(command) == targets


def test_a_url_names_the_repository_and_the_number():
    target = {"pr": "https://github.com/o/app/pull/9", "repo": ""}
    assert resolve_target(target, []) == ("o/app", 9)


def test_a_bare_number_takes_the_repository_of_the_checkout(tmp_path):
    app = _checkout(tmp_path / "app", "https://github.com/o/app.git")
    assert resolve_target({"pr": "5", "repo": ""}, [str(app)]) == ("o/app", 5)


def test_no_argument_is_the_open_pr_of_the_checkouts_branch(tmp_path):
    app = _checkout(tmp_path / "app", "git@github.com:o/app.git", branch="feature-x")
    asked = []

    def find_pr(repo_spec, branch):
        asked.append((repo_spec, branch))
        return 41

    assert resolve_target({"pr": "", "repo": ""}, [str(app)], find_pr=find_pr) == (
        "o/app",
        41,
    )
    assert asked == [("o/app", "feature-x")]


# --- when the merge is refused ------------------------------------------------------


def test_a_merge_whose_dependency_is_not_in_is_refused(tmp_path):
    checker = _checker({("o/app", 5): [READY, WAITING]})
    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/app --squash"),
        config=_config(tmp_path),
        checker=checker,
    )
    assert "Refused" in result["deny"] and "o/lib#13" in result["deny"]
    assert "--wait" in result["deny"] and "background" in result["deny"]
    out = hook_output(result)["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse"
    assert out["permissionDecision"] == "deny"
    assert json.loads(json.dumps(out)) == out


def test_a_blocked_dependency_says_no_wait_will_land_it(tmp_path):
    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/app"),
        config=_config(tmp_path),
        checker=_checker({("o/app", 5): [BLOCKED]}),
    )
    assert "closed without landing" in result["deny"]


def test_a_merge_whose_dependencies_are_ready_goes_ahead_silently(tmp_path):
    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/app"),
        config=_config(tmp_path),
        checker=_checker({("o/app", 5): [READY]}),
    )
    assert "deny" not in result and hook_output(result) is None


def test_a_pr_that_declares_nothing_goes_ahead(tmp_path):
    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/app"),
        config=_config(tmp_path),
        checker=_checker({}),
    )
    assert "deny" not in result and result["ok"][0]["ready"] is True


def test_one_refused_merge_in_a_chain_refuses_the_command(tmp_path):
    checker = _checker({("o/b", 6): [WAITING]})
    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/a && gh pr merge 6 -R o/b"),
        config=_config(tmp_path),
        checker=checker,
    )
    assert checker.asked == [("o/a", 5), ("o/b", 6)]
    assert "o/b#6" in result["deny"]


def test_the_github_connectors_merge_is_checked_too(tmp_path):
    payload = {
        "tool_name": "mcp__github__merge_pull_request",
        "tool_input": {"owner": "o", "repo": "app", "pullNumber": 5},
    }
    result = handle(
        PRE_MERGE,
        payload,
        config=_config(tmp_path),
        checker=_checker({("o/app", 5): [WAITING]}),
    )
    assert "deny" in result


# --- failing open on the merge, never on a dependency --------------------------------


def test_a_pr_that_cannot_be_read_lets_the_merge_go(tmp_path):
    def broken(repo_spec, number):
        raise RuntimeError("gh is down")

    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/app"),
        config=_config(tmp_path),
        checker=broken,
    )
    assert "deny" not in result


def test_a_merge_whose_pr_cannot_be_found_is_skipped(tmp_path):
    result = handle(
        PRE_MERGE,
        _bash("gh pr merge", cwd=tmp_path),
        config=_config(tmp_path),
        checker=_checker({}),
    )
    assert "skipped" in result


def test_other_commands_are_not_answered(tmp_path):
    checker = _checker({})
    result = handle(
        PRE_MERGE, _bash("gh pr view 5"), config=_config(tmp_path), checker=checker
    )
    assert "skipped" in result and checker.asked == []


# --- the switch and the hook registration ----------------------------------------------


def test_it_is_on_by_default_and_the_config_turns_it_off(tmp_path):
    checker = _checker({("o/app", 5): [WAITING]})
    off = _config(tmp_path, "[depends_on]\nenabled = false\n")
    result = handle(
        PRE_MERGE, _bash("gh pr merge 5 -R o/app"), config=off, checker=checker
    )
    assert result == {"skipped": "off: [depends_on] enabled is false"}
    assert checker.asked == []


def test_the_hooks_start_python_only_for_a_merge():
    pre = [h for h in HOOKS if "pre-merge" in h["command"]]
    assert {h.get("if") for h in pre if h["matcher"] == "Bash"} == {
        "Bash(*gh pr merge*)",
        "Bash(*gh api*merge*)",
    }
    assert not any(h["async"] for h in pre)
    assert any("merge_pull_request" in h["matcher"] for h in pre)


def test_init_installs_every_merge_hook():
    # The review of #309: one command under two specs was registered once, so the
    # connector's merge went unchecked.
    settings, added = merged_hooks({}, HOOKS)
    commands = [e["command"] for g in settings["hooks"]["PreToolUse"] for e in g["hooks"]]
    assert sorted(c for c in commands if "pre-merge" in c) == [
        "crowsnest hook pre-merge",
        "crowsnest hook pre-merge-api",
        "crowsnest hook pre-merge-tool",
    ]
    assert len(added) == len(HOOKS)
    matchers = {g["matcher"] for g in settings["hooks"]["PreToolUse"]}
    assert any("merge_pull_request" in m for m in matchers)


def test_a_merge_on_a_second_line_is_checked(tmp_path):
    checker = _checker({("o/b", 6): [WAITING]})
    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/a\ngh pr merge 6 -R o/b"),
        config=_config(tmp_path),
        checker=checker,
    )
    assert checker.asked == [("o/a", 5), ("o/b", 6)] and "deny" in result


def test_a_declaration_that_cannot_be_read_refuses(tmp_path):
    def unreadable(repo_spec, number):
        return DependsReport(f"{repo_spec}#{number}", (), ("cannot read 'x'",))

    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/app"),
        config=_config(tmp_path),
        checker=unreadable,
    )
    assert "cannot read" in result["deny"]


def test_a_check_past_its_deadline_refuses(tmp_path):
    import threading

    release = threading.Event()

    def slow(repo_spec, number):
        release.wait(5)
        return DependsReport(f"{repo_spec}#{number}")

    try:
        result = handle(
            PRE_MERGE,
            _bash("gh pr merge 5 -R o/app"),
            config=_config(tmp_path),
            checker=slow,
            deadline=0.2,
        )
    finally:
        release.set()
    assert "did not finish" in result["deny"]


def test_a_pr_only_the_shell_knows_is_let_go(tmp_path):
    checker = _checker({})
    result = handle(
        PRE_MERGE,
        _bash('for n in 1 2; do gh pr merge "$n" -R o/app; done'),
        config=_config(tmp_path),
        checker=checker,
    )
    assert "skipped" in result and checker.asked == []


# --- a repository that lands through its standing lander (#304) -----------------------


def test_a_merge_in_a_repository_with_a_lander_is_refused_with_the_hand_off(tmp_path):
    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/app --squash"),
        config=_config(tmp_path),
        checker=_checker({("o/app", 5): [READY]}),
        lander_on=lambda repo: repo == "o/app",
    )
    assert "standing lander" in result["deny"]
    assert "crowsnest land 5 --repo o/app" in result["deny"]
    assert "crowsnest lander off o/app" in result["deny"]


def test_the_lander_refusal_holds_even_with_depends_on_off(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("[depends_on]\nenabled = false\n")
    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/app"),
        config=config,
        checker=_checker({}),
        lander_on=lambda repo: True,
    )
    assert "standing lander" in result["deny"]


def test_a_repository_without_a_lander_is_checked_as_before(tmp_path):
    result = handle(
        PRE_MERGE,
        _bash("gh pr merge 5 -R o/app"),
        config=_config(tmp_path),
        checker=_checker({("o/app", 5): [READY]}),
        lander_on=lambda repo: False,
    )
    assert "deny" not in result
