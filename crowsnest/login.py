"""Is Claude Code logged in, as a session started from here would be? (#718)

A keeper that restarts a session on an account that is not logged in starts nothing, over
and over. Reading ``~/.claude/.credentials.json`` to find out is wrong as soon as the
account is a long-lived token in the environment: the file goes stale and the answer is
*no* while every session works. So this asks Claude Code itself (``claude auth status``),
with the binary and in the environment a spawned session gets.

That environment is the spawner's, not this process's: a running tmux server gives a new
session *its* variables, so they are read from the server (:func:`session_env`); a
terminal tab starts from the person's shell, which cannot be read from here. On macOS the
login is in the keychain, which a scheduler's process may not reach though the session
would, so a *no* there is taken as unknown.

:func:`login_status` never raises, and answers *no* only when Claude Code says so where
the environment is known: an answer it cannot read is ``ok: None``, and the caller goes on
as if it had not asked.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

__all__ = ["TOKEN_ONLY", "login_status", "session_env"]

#: How long Claude Code may take to answer.
STATUS_TIMEOUT_S = 30.0

#: What a login by a long-lived token cannot do.
TOKEN_ONLY = (
    "logged in with a long-lived token: sessions run, but Remote Control needs a full "
    "claude.ai login (`claude auth login`), so the Claude app cannot reach this one"
)


def session_env(
    *,
    home: str | Path | None = None,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> tuple[dict[str, str], bool]:
    """The environment a session spawned now under account ``home`` would get, and whether
    that is known (``False``: a terminal tab, whose shell sets its own)."""
    from crowsnest.account import DROPPED_VARS
    from crowsnest.spawn import (
        ACCOUNT_VARS,
        SANDBOX_VAR,
        SESSION_VARS,
        _iterm_spawner,
        _tmux_spawner,
        child_env,
        default_spawner,
    )

    controlled = {*SESSION_VARS, *ACCOUNT_VARS, *DROPPED_VARS, SANDBOX_VAR}
    env = child_env(home=home)
    spawner, _how = default_spawner()
    if spawner is _tmux_spawner:
        try:
            shown = run(
                ["tmux", "show-environment", "-g"],
                capture_output=True,
                text=True,
                timeout=STATUS_TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return env, False
        if shown.returncode == 0:  # else no server runs: the spawn starts one with env
            held = dict(
                line.split("=", 1) for line in shown.stdout.splitlines() if "=" in line
            )
            # The session gets the server's whole environment (a token, a cloud
            # provider's switch, a proxy), less what `env_prefix` sets or unsets.
            env = {
                **{k: v for k, v in held.items() if k not in controlled},
                **{k: v for k, v in env.items() if k in controlled},
            }
    return env, spawner is not _iterm_spawner


def login_status(
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    env_of: Callable[..., tuple[dict[str, str], bool]] = session_env,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> dict:
    """``{"ok", "method", "why"}``: whether a session started now would be logged in.

    ``ok`` is ``True``, ``False`` (Claude Code says it is not) or ``None`` (it cannot be
    told). ``method`` is Claude Code's word for how (``claude.ai``, ``oauth_token``).
    ``why`` is a sentence when there is something to say: how to log in, or
    :data:`TOKEN_ONLY`. ``env_of`` and ``run`` are the seams a test replaces."""
    from crowsnest.account import claude_bin

    try:
        env, known = env_of(home=home)
        done = run(
            [claude_bin(config=config), "auth", "status", "--json"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=STATUS_TIMEOUT_S,
            env=env,
            check=False,
        )
        said = json.loads(done.stdout)
        logged_in, method = said["loggedIn"], str(said.get("authMethod") or "")
        elsewhere = said.get("apiProvider", "firstParty") != "firstParty"
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
        return {
            "ok": None,
            "method": "",
            "why": f"claude auth status gave no answer ({type(exc).__name__})",
        }
    if logged_in is True or elsewhere:  # a cloud provider's own login is not asked about
        why = TOKEN_ONLY if method == "oauth_token" else ""
        return {"ok": True, "method": method, "why": why}
    if logged_in is not False or not known or sys.platform == "darwin":
        return {"ok": None, "method": method, "why": ""}
    return {
        "ok": False,
        "method": method,
        "why": "Claude Code is not logged in on this account: run `claude auth login`",
    }
