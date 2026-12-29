"""Start a new named Claude Code session, the one write crowsnest performs.

Every other module in this package only reads what Claude Code already writes. This is
the exception the operating model needs: the watching session must be able to *create*
the sessions it will then watch and message with :mod:`crowsnest.tools`, including from
a phone over Remote Control. It never kills a session -- closing one is
:mod:`crowsnest.guard`'s reaper, under its own checks -- and resumes one only when asked
(``resume=``, which keeps the session's Remote Control link); it starts one somewhere a
person can find it, and waits for :mod:`crowsnest.registry` to see it.
(:func:`crowsnest.spawn.spawn` is the seam ``xa spawn`` replaces.)

**The gate.** Before anything starts, :func:`crowsnest.guard.gate` may refuse the spawn
(:class:`crowsnest.guard.SpawnRefused`) because the machine is at its session cap or its
memory floor (#171); ``gate=`` replaces it, and a caller's own ``spawner`` -- which may
start the session on another host -- is not gated unless it passes one.

A spawned session runs, by default, as the session that spawned it: the same *account*
and the same *binary*. Claude Code picks its account by ``CLAUDE_CONFIG_DIR``, so
:func:`child_env` carries that variable (with the ``CLAUDE_PROFILE`` label a shell may
pair with it) into the child while stripping every other ``CLAUDE*`` marker, and
:func:`local_argv` starts the child with :func:`crowsnest.account.claude_bin` -- this
session's own executable -- rather than leaving a login shell's ``PATH`` to pick one.
That substitution is each *local* spawner's, not :func:`claude_argv`'s, so the command
line a remote spawner is handed stays runnable where it is going.
``home=`` puts the child under another home, ``profile=`` names one
(:mod:`crowsnest.account`), and :data:`crowsnest.account.DROPPED_VARS` never travels.

**Permissions.** A spawned session starts in the *spawning* session's permission mode
by default -- read off its command line (:func:`spawner_permission_mode`) -- so a lookout
running with ``--dangerously-skip-permissions`` spawns workers that do too, and one
running in a normal mode spawns workers in that mode. A spawn from outside any session
(a watchdog's cron job, a shell) takes ``spawn_permission_mode`` from the config file,
else claude's default; ``permission_mode=`` overrides both. :func:`pick_permission_mode`
is the order. Bypass is never implied by anything else.

>>> claude_argv('demo', prompt='hello')
['claude', '--remote-control', '-n', 'demo', '--', 'hello']
>>> claude_argv('demo', permission_mode='bypass', remote_control=False)
['claude', '--dangerously-skip-permissions', '-n', 'demo']
"""

from __future__ import annotations

import functools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path

from crowsnest.account import CLAUDE_BIN, DROPPED_VARS, account_home, claude_bin
from crowsnest.registry import (
    DFLT_HOME,
    HOME_ENV_VAR,
    LiveSession,
    claude_home,
    live_sessions,
)

__all__ = [
    "ACCOUNT_VARS",
    "BYPASS_MODES",
    "CLAUDE_BIN",
    "DFLT_SPAWN_MODEL",
    "KNOWN_MODES",
    "SANDBOX_VAR",
    "SESSION_VARS",
    "STARTUP_DIALOGS",
    "McpServerPrompt",
    "StartupDialog",
    "UntrustedFolder",
    "canonical_permission_mode",
    "child_env",
    "claude_argv",
    "credential_vars",
    "default_spawner",
    "env_prefix",
    "git_root",
    "local_argv",
    "pane_state",
    "pick_memory_max",
    "pick_model",
    "pick_permission_mode",
    "recorded_memory_max",
    "session_model",
    "spawn",
    "spawner_permission_mode",
    "startup_dialog",
    "tokens_to_unset",
    "trust_config_path",
    "trust_dialog_key",
    "trusted",
    "unapproved_mcp_servers",
]

#: The variables that select which account a session runs under. ``CLAUDE_CONFIG_DIR`` is
#: Claude Code's own (its config, credentials and registry all move with it); a shell
#: profile scheme commonly pairs it with a ``CLAUDE_PROFILE`` label and re-derives one
#: from the other, so the two travel together or not at all.
ACCOUNT_VARS = (HOME_ENV_VAR, "CLAUDE_PROFILE")

_PROFILE_VAR = "CLAUDE_PROFILE"

#: How long the tmux server may take to say what it hands its sessions.
TMUX_TIMEOUT_S = 10.0

#: The ``CLAUDE*`` variables that identify *one running session* -- who it is, what
#: started it, how to talk to it -- named so that :func:`env_prefix` can unset them
#: whether or not *this* process has them.
#:
#: :func:`child_env` can test its own environment, because it hands the child a complete
#: one. A command *line* cannot: it is run by a shell whose environment is that shell's
#: own. A tmux server first started from inside a session keeps that session's markers in
#: its global environment and gives them to every window it opens afterwards -- including
#: one spawned much later from a plain terminal, where this process has no marker to see
#: and so nothing to unset. The markers visible here are therefore not the markers the
#: child will meet, and a list that must be stated rather than discovered is a list.
#:
#: *Identity, not configuration.* Claude Code reads some seven hundred ``CLAUDE*``
#: variables, nearly all of them settings a person may deliberately export (proxies,
#: token ceilings, feature switches). Those are none of our business and stay. What must
#: go is the session's own identity: it is what makes the child register as a *child* of
#: the spawner rather than as the standalone session `spawn` asked for. Hence the
#: families below -- the session and background-job plumbing, the messaging and bridge
#: sockets, the job and project directories -- and nothing else.
#:
#: Derived by matching those families against the name table of the ``claude`` binary
#: (``strings $(crowsnest.account.claude_bin()) | grep -oE 'CLAUDE[A-Z0-9_]*'``) rather
#: than typed out, because a hand-copied constant's characteristic failure is a typo that
#: nothing detects. Last against 2.1.354 (#724), which added the starter's hand-off
#: (``CLAUDE_CODE_STARTER_*``), what a session gives its children (a notes folder, a
#: coredump filter), identity tokens, and what a session hands the one that replaces it
#: (``*_REATTACH_*``, ``*_RESUME_*``, ``*_RELAUNCH_*``). Names of those families that read
#: as settings are left out: ``CLAUDE_CODE_TASK_LIST_ID`` (one task list shared across
#: sessions), the resume thresholds and ``*_REATTACH_NO_BACKFILL``. The same list as
#: ``xa.claude_env.SESSION_VARS``. Re-derive it when Claude Code grows a new family;
#: ``test_session_vars_covers_every_marker_this_live_session_carries`` is the tripwire.
#:
#: Account variables are deliberately absent: they are :data:`ACCOUNT_VARS`, which
#: :func:`env_prefix` states outright rather than merely unsetting.
SESSION_VARS = (
    "CLAUDECODE",
    "CLAUDE_AGENT_SDK_VERSION",
    "CLAUDE_BG_AUTH_SNAPSHOT_PATH",
    "CLAUDE_BG_AUTO_MEMORY_OFF",
    "CLAUDE_BG_BACKEND",
    "CLAUDE_BG_CARRIED_PROMPTS_SHA256",
    "CLAUDE_BG_CLAIM_AUTH",
    "CLAUDE_BG_DISPATCHER_RATE_LIMIT_TIER",
    "CLAUDE_BG_DISPATCHER_SUBSCRIPTION_TYPE",
    "CLAUDE_BG_DISPATCH_ENTRYPOINT",
    "CLAUDE_BG_GATEWAY_WITHHELD",
    "CLAUDE_BG_ISOLATION",
    "CLAUDE_BG_LAUNCH_MODEL_REQUEST",
    "CLAUDE_BG_LEAD_JOB_DIR",
    "CLAUDE_BG_MEMORY_TOGGLED_OFF",
    "CLAUDE_BG_POST_CLEAR_RESPAWN",
    "CLAUDE_BG_PTY_AUTH",
    "CLAUDE_BG_RELOAD_NETWORK_RULES",
    "CLAUDE_BG_RENDEZVOUS_SOCK",
    "CLAUDE_BG_RV_AUTH",
    "CLAUDE_BG_SESSION_CREDENTIAL",
    "CLAUDE_BG_SESSION_PERMISSION_RULES",
    "CLAUDE_BG_SOCKET_TOKENS_PATH",
    "CLAUDE_BG_SOURCE",
    "CLAUDE_BG_STARTUP_WEDGE_MS",
    "CLAUDE_BG_TCC_DISCLAIMED",
    "CLAUDE_BG_WORKSPACE_TRUSTED",
    "CLAUDE_BRIDGE_REATTACH_OWNER_ACCT",
    "CLAUDE_BRIDGE_REATTACH_OWNER_ORG",
    "CLAUDE_BRIDGE_REATTACH_SEQ",
    "CLAUDE_BRIDGE_REATTACH_SESSION",
    "CLAUDE_CODE_BRIDGE_SESSION_ID",
    "CLAUDE_CODE_CCR_WORKER_SOCKET",
    "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_CLOUD_SESSION_ID",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_HOST_SESSION_ID",
    "CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_PERSONS_COREDUMP_FILTER",
    "CLAUDE_CODE_RELAUNCH_BYPASS_SWITCH",
    "CLAUDE_CODE_RELAUNCH_FOLDERS_LEFT_OUT",
    "CLAUDE_CODE_RELAUNCH_HOME_TRUST",
    "CLAUDE_CODE_RELAUNCH_PROACTIVITY_BASELINE",
    "CLAUDE_CODE_RELAUNCH_PROACTIVITY_DECIDED",
    "CLAUDE_CODE_RELAUNCH_PROACTIVITY_EVER_ON",
    "CLAUDE_CODE_RELAUNCH_PROACTIVITY_LEVEL",
    "CLAUDE_CODE_RELAUNCH_RESUME_HINT_FLAGS",
    "CLAUDE_CODE_RELAUNCH_SANDBOX_HOLD",
    "CLAUDE_CODE_RELAUNCH_SEAT_LAUNCH",
    "CLAUDE_CODE_RELAUNCH_TERMINAL_SIZE",
    "CLAUDE_CODE_REMOTE_SESSION_ID",
    "CLAUDE_CODE_REMOTE_SESSION_ORIGIN",
    "CLAUDE_CODE_REMOTE_SESSION_UUID",
    "CLAUDE_CODE_RESUME_FROM_SESSION",
    "CLAUDE_CODE_RESUME_REASON",
    "CLAUDE_CODE_RESUME_SOURCE_ALIVE",
    "CLAUDE_CODE_RESUME_TRANSCRIPT_PATH",
    "CLAUDE_CODE_RUNNER_MODEL_SOCKET",
    "CLAUDE_CODE_SESSION_ACCESS_TOKEN",
    "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_SESSION_BEGAN_AS_COPY",
    "CLAUDE_CODE_SESSION_CREATED_AT_MS",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_SESSION_IDENTITY_TOKEN",
    "CLAUDE_CODE_SESSION_KIND",
    "CLAUDE_CODE_SESSION_LOG",
    "CLAUDE_CODE_SESSION_NAME",
    "CLAUDE_CODE_SESSION_NAMED_BY_PERSON",
    "CLAUDE_CODE_SESSION_ORIGIN",
    "CLAUDE_CODE_SESSION_OWNER",
    "CLAUDE_CODE_SPAWN_TIMESTAMP_MS",
    "CLAUDE_CODE_SSE_PORT",
    "CLAUDE_CODE_STARTER_HOLDS_CHAT_TEXT",
    "CLAUDE_CODE_STARTER_MAY_HOLD_CONNECTOR_FILE",
    "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS",
    "CLAUDE_CODE_STARTER_RETRY_SAVINGS",
    "CLAUDE_CODE_STARTER_SAVES_NOTHING",
    "CLAUDE_CODE_TMUX_PREFIX_CONFLICTS",
    "CLAUDE_CODE_TMUX_SESSION",
    "CLAUDE_CODE_TRIGGER_ID",
    "CLAUDE_CODE_WORKER_EPOCH",
    "CLAUDE_EFFORT",
    "CLAUDE_INTERNAL_SESSION_TASK_LIST_ID",
    "CLAUDE_JOB_DIR",
    "CLAUDE_PID",
    "CLAUDE_PROJECT_DIR",
    "CLAUDE_PROJECT_UUID",
    "CLAUDE_RELAUNCH_SESSION_ADD_DIRS",
    "CLAUDE_RUNNER_SESSION_ID",
    "CLAUDE_RUNNER_SESSION_UUID",
    "CLAUDE_SESSION_ID",
    "CLAUDE_SESSION_IDENTITY_TOKEN_FILE",
    "CLAUDE_SESSION_INGRESS_TOKEN_FILE",
)

#: The names that mean "skip every permission check". Claude Code calls the mode
#: ``bypassPermissions``; its flag is ``--dangerously-skip-permissions``, and that flag
#: is what :func:`claude_argv` emits for it -- the exact line spawns used before the mode
#: became a choice, so a bypass spawn starts byte for byte as it always did.
BYPASS_MODES = frozenset({"bypass", "bypassPermissions", "dangerously-skip-permissions"})
_BYPASS_FLAG = "--dangerously-skip-permissions"

#: The variable under which Claude Code accepts :data:`_BYPASS_FLAG` from root (``"1"``).
#: :func:`env_prefix` hands it on, since :func:`pick_permission_mode` trusts it (#161).
SANDBOX_VAR = "IS_SANDBOX"
_ROOT_BYPASS_FIX = (
    f"set {SANDBOX_VAR}=1 where the session starts, or root_bypass_ok = true in the "
    "config file if its claude_bin launcher sets it"
)
_MODE_FLAG = "--permission-mode"

#: The modes ``claude --permission-mode`` accepts (2.1.x ``--help``; ``default`` is the
#: older name of ``manual``). A name outside it is refused here, because claude refuses
#: it too -- after tmux has already swallowed the error (#101), so the spawn would only
#: ever read "not confirmed". A mode a newer claude adds goes here.
KNOWN_MODES = frozenset(
    {"acceptEdits", "auto", "bypassPermissions", "default", "dontAsk", "manual", "plan"}
)

#: The model a spawn starts on when neither the caller nor the config file names one
#: (#160). Left to the account, it was whatever settings.json said -- on one server the
#: most expensive model, for seven workers in a day. ``spawn_model`` in the config file
#: changes it; ``""`` there (or ``model=""``) is the account's default again.
DFLT_SPAWN_MODEL = "sonnet"
_MODEL_FLAG = "--model"

#: How long `spawn` waits, by default, for the registry to notice the new session.
DFLT_WAIT = 20.0
_POLL_INTERVAL = 0.5


def canonical_permission_mode(mode: str) -> str:
    """``mode`` spelled as claude spells it; ``''`` stays ``''`` (claude's own default).

    Case-insensitive, and every bypass alias (:data:`BYPASS_MODES`) is
    ``'bypassPermissions'``. An unknown name raises ``ValueError`` listing the known
    ones (:data:`KNOWN_MODES`).

    >>> canonical_permission_mode('Bypass'), canonical_permission_mode('acceptedits')
    ('bypassPermissions', 'acceptEdits')
    """
    mode = (mode or "").strip()
    if not mode:
        return ""
    folded = mode.lower()
    if folded in {m.lower() for m in BYPASS_MODES}:
        return "bypassPermissions"
    for known in KNOWN_MODES:
        if known.lower() == folded:
            return known
    raise ValueError(
        f"not a permission mode: {mode!r}; use one of {sorted(KNOWN_MODES)} or 'bypass'"
    )


def _mode_args(mode: str) -> list[str]:
    """The flags that start a session in permission ``mode`` (``''``: none)."""
    mode = canonical_permission_mode(mode)
    if not mode:
        return []
    if mode == "bypassPermissions":
        return [_BYPASS_FLAG]
    return [_MODE_FLAG, mode]


#: The options of ``claude`` that always take the next argument, whatever it is: those that
#: ``claude --help`` shows with ``<...>``, then those it has and does not show.
_VALUED = """
--add-dir --agent --agents --allowed-tools --allowedTools --append-system-prompt
--append-system-prompt-file --autocompact --betas --debug-file --disallowed-tools
--disallowedTools --effort --environment --fallback-model --file --input-format
--json-schema --max-budget-usd --mcp-config --model --name -n --output-format
--permission-mode --permission-prompt-tool --permission-prompts --plugin-dir
--plugin-url --remote-control-session-name-prefix --session-id --setting-sources
--settings --system-prompt --system-prompt-file --system-prompt-snapshot --tools
--advisor --agent-color --agent-id --agent-name --agent-type
--append-subagent-system-prompt --append-subagent-system-prompt-file --channels
--client-data-url --dangerously-load-development-channels --fast-mode
--inherit-permission-mode --initialize-fields --instruction-dirs --managed-settings
--max-thinking-tokens --max-turns --messaging-socket-path --metadata --on-branch
--parent-session-id --plan-mode-instructions --plugin-dir-no-mcp --prefill --prefill-b64
--proactivity --project-config-root --ref --resume-drops-turn --resume-session-at
--rewind-files --sdk-url --task-budget --team-name --teammate-mode --thinking
--thinking-display --tree-ready-file --watch-artifact --workload
"""
_TAKES_A_VALUE = frozenset(_VALUED.split())

#: Several one-letter options in one word, the last of them ``-n``, which takes the next
#: argument; behind another that takes a value, the rest of the word is that value.
_ENDS_IN_NAME = re.compile(r"-[^-=nrdw]+n")


def _options(argv: Sequence[str]) -> Iterator[tuple[str, str]]:
    """``(option, value)`` for each option of a command line, in order, up to the ``--``
    that ends them (``''`` for an option that takes no value). What an option takes as its
    value is never an option itself, whatever it says.

    >>> list(_options(['claude', '--model', 'opus', '--', 'compare --model a and b']))
    [('--model', 'opus')]
    >>> list(_options(['claude', '-n', '--', '--model=opus', '-n', '--model']))
    [('-n', '--'), ('--model', 'opus'), ('-n', '--model')]
    """
    args = iter(argv)
    next(args, None)  # what was run
    for arg in args:
        if arg == "--":
            return
        name, given, value = arg.partition("=")
        if arg in _TAKES_A_VALUE or _ENDS_IN_NAME.fullmatch(arg):
            yield arg, next(args, "")
        elif arg.startswith("--") and given:
            yield name, value
        elif arg.startswith("-"):
            yield arg, ""


def _mode_in(argv: Sequence[str]) -> str:
    """The permission mode a ``claude`` command line asks for (``''``: none stated)."""
    mode = ""
    for option, value in _options(argv):
        if option == _BYPASS_FLAG:
            return "bypassPermissions"  # wins over any --permission-mode, as in claude
        if option == _MODE_FLAG:
            mode = value
    return mode


#: The modes a line whose arguments are a guess is taken at its word for: none of them lets
#: a session do more than the account's own setting.
_NEVER_WIDER = frozenset({"default", "dontAsk", "manual", "plan"})


class _Joined(list):
    """A command line that was one text, split at its spaces: where an argument ends, and
    so what is an option, is a guess."""


#: ``sysctl``'s name for a process's arguments, from ``<sys/sysctl.h>``: ``CTL_KERN``,
#: ``KERN_PROCARGS2``; and for the most bytes they may take, ``KERN_ARGMAX``.
_CTL_KERN, _KERN_ARGMAX, _KERN_PROCARGS2 = 1, 8, 49


def _args_in(raw: bytes) -> list[str] | None:
    """The arguments in what ``KERN_PROCARGS2`` answers: how many there are, the path that
    was run, NULs, then each argument and each variable of the environment, NUL-ended.
    ``None`` for an answer that is cut short. A process whose own name (its first
    argument) is empty reads one argument off, since NULs pad the path too.

    >>> _args_in((2).to_bytes(4, sys.byteorder) + b'/bin/x\\0\\0\\0x\\0a b\\0KEY=1\\0')
    ['x', 'a b']
    >>> _args_in(b'') is None
    True
    """
    count = int.from_bytes(raw[:4], sys.byteorder)
    args = raw[4:].partition(b"\0")[2].lstrip(b"\0").split(b"\0", count)
    if not 0 < count < len(args):
        return None
    return [a.decode(errors="replace") for a in args[:count]]


def _darwin_argv(pid: int) -> list[str] | None:
    """The arguments of process ``pid`` as macOS keeps them, each whole; ``None`` for a
    process this user may not read, and where they cannot be asked for at all."""
    if not 0 < pid < 1 << 31:
        return None  # it would wrap round to another process's number
    try:
        return _asked_of_sysctl(pid)
    except Exception:  # noqa: BLE001 -- no `ctypes` here, say: `ps` is asked instead
        return None


def _asked_of_sysctl(pid: int) -> list[str] | None:
    import ctypes

    libc = ctypes.CDLL(None)
    sizes = ctypes.POINTER(ctypes.c_size_t)
    libc.sysctl.argtypes = [
        ctypes.POINTER(ctypes.c_int), ctypes.c_uint, ctypes.c_void_p, sizes,
        ctypes.c_void_p, ctypes.c_size_t,
    ]  # fmt: skip
    libc.sysctl.restype = ctypes.c_int

    def ask(*name: int, into) -> int | None:
        size = ctypes.c_size_t(ctypes.sizeof(into))
        mib = (ctypes.c_int * len(name))(*name)
        failed = libc.sysctl(
            mib, len(name), ctypes.byref(into), ctypes.byref(size), None, 0
        )
        return None if failed else size.value

    most = ctypes.c_int()
    if ask(_CTL_KERN, _KERN_ARGMAX, into=most) is None or most.value <= 0:
        return None
    raw = ctypes.create_string_buffer(most.value)
    size = ask(_CTL_KERN, _KERN_PROCARGS2, pid, into=raw)
    return None if size is None else _args_in(raw.raw[:size])


def _process_argv(pid: int) -> list[str] | None:
    """The command line of process ``pid``, or ``None`` when it cannot be read.

    ``/proc`` (Linux) and ``sysctl`` (macOS, :func:`_darwin_argv`) keep each argument
    whole, an empty one too. ``ps``, asked when neither answers, gives the line joined
    with spaces: a :class:`_Joined`.
    """
    proc = Path(f"/proc/{pid}/cmdline")
    try:
        raw = proc.read_bytes()
    except OSError:
        raw = None
    if raw:
        args = raw.removesuffix(b"\0").split(b"\0")
        return [a.decode(errors="replace") for a in args]
    if sys.platform == "darwin" and (argv := _darwin_argv(pid)):
        return argv
    try:
        out = subprocess.run(
            ["ps", "-ww", "-o", "args=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return _Joined(out.split()) or None


def spawner_permission_mode(
    environ: dict[str, str] | None = None,
    *,
    argv_of: Callable[[int], list[str] | None] | None = None,
) -> str | None:
    """The permission mode the *spawning* session was started in.

    Read from the command line of the session ``$CLAUDE_PID`` names, which Claude Code
    sets for everything a session runs: ``--dangerously-skip-permissions`` reads as
    ``'bypassPermissions'``, ``--permission-mode X`` as ``X``, and a line with neither as
    ``''`` -- the child, started without a mode flag on the same account, then gets the
    same default from the same settings. ``None`` means *unknown*: not inside a session
    (a cron job, a shell) or a command line that cannot be read. (A mode switched
    *during* the session, shift-tab, is on no command line and is not seen.) ``argv_of``
    is the seam a test or another host replaces.

    >>> spawner_permission_mode({'CLAUDE_PID': '7'}, argv_of=lambda pid: [
    ...     'claude', '-n', 'lookout', '--dangerously-skip-permissions'])
    'bypassPermissions'
    >>> spawner_permission_mode({'CLAUDE_PID': '7'}, argv_of=lambda pid: [
    ...     'claude', '--permission-mode', 'acceptEdits'])
    'acceptEdits'
    >>> spawner_permission_mode({}) is None
    True
    """
    env = os.environ if environ is None else environ
    try:
        pid = int(env.get("CLAUDE_PID", ""))
    except ValueError:
        return None
    if pid <= 0:
        return None
    argv = (argv_of or _process_argv)(pid)
    if not argv:
        return None
    mode = _mode_in(argv)
    if isinstance(argv, _Joined) and mode not in _NEVER_WIDER:
        return ""  # the word may stand in a prompt
    return mode


def pick_model(model: str | None = None, *, config: str | Path | None = None) -> str:
    """The model a new session starts on; ``''`` lets the account's settings decide.

    ``model`` when given (``''`` included), else ``spawn_model`` in the config file
    (:func:`crowsnest.config.spawn_model_setting`), else :data:`DFLT_SPAWN_MODEL`.

    >>> pick_model('opus'), pick_model(''), pick_model(config='/no/such/config.toml')
    ('opus', '', 'sonnet')
    """
    if model is not None:
        return model.strip()
    from crowsnest.config import spawn_model_setting

    configured = spawn_model_setting(path=config)
    return DFLT_SPAWN_MODEL if configured is None else configured


def recorded_memory_max(
    session_id: str, *, name: str = "", lineage_path: str | Path | None = None
) -> int:
    """The memory limit session ``session_id`` was last started with, as its ``spawn``
    line says; for an id no line names (a session that registered late, or took a new id),
    the newest line of ``name``. ``0`` for none, or one that cannot be read."""
    from crowsnest.lineage import spawn_records
    from crowsnest.memlimit import parse_size

    lines = list(reversed(spawn_records(lineage_path=lineage_path)))
    found = [r for r in lines if session_id and r.get("session_id") == session_id]
    found = found or [r for r in lines if name and r.get("name") == name]
    work = found[0].get("work") if found else None
    try:
        return parse_size(work.get("memory_max") or "") if isinstance(work, dict) else 0
    except ValueError:
        return 0


def pick_memory_max(
    limit: str | None = None,
    *,
    resume: str = "",
    name: str = "",
    config: str | Path | None = None,
    lineage_path: str | Path | None = None,
    own: Callable[[], int] | None = None,
) -> int:
    """The hard memory limit of a new session in bytes, ``0`` for none (#723).

    The first that says anything: ``limit`` (``''`` is no limit); for a resume, the one
    the session was started with (:func:`recorded_memory_max`, by id, else by ``name``),
    so that a revive does not lift it; ``spawn_memory_max``
    in the config file; the limit this process itself runs under (``own``), so that a
    limited session does not start one without.

    >>> pick_memory_max('1G'), pick_memory_max('')
    (1073741824, 0)
    """
    from crowsnest.config import spawn_memory_max_setting
    from crowsnest.memlimit import own_limit, parse_size

    if limit is not None:
        return parse_size(limit)
    if resume:
        kept = recorded_memory_max(resume, name=name, lineage_path=lineage_path)
        if kept:
            return kept
    configured = spawn_memory_max_setting(path=config)
    if configured is not None:
        return parse_size(configured)
    return (own or own_limit)()


def session_model(
    pid: int,
    *,
    home: str | Path | None = None,
    argv_of: Callable[[int], list[str] | None] | None = None,
) -> tuple[str, str]:
    """The model session ``pid`` was started on, and where that was read: ``(model, source)``.

    ``source`` is ``'flag'`` for a ``--model`` on its command line, ``'settings'`` for the
    ``model`` in the account's ``settings.json`` (under ``home``) that a session started
    without one inherits, and ``''`` with ``model`` ``''`` when neither says. A model
    switched *during* the session (``/model``) is on neither and is not seen. Local
    processes only: a synced home's pids belong to another machine. ``argv_of`` is the
    seam a test or another host replaces.

    >>> session_model(7, home='/no/such/home', argv_of=lambda pid: ['claude', '--model', 'opus'])
    ('opus', 'flag')
    """
    options = _options((argv_of or _process_argv)(pid) or [])
    named = [value for option, value in options if option == _MODEL_FLAG and value]
    if named:
        return named[-1], "flag"  # the last one counts, as in claude
    configured = _settings_model(home)
    return (configured, "settings") if configured else ("", "")


def _settings_model(home: str | Path | None) -> str:
    """The ``model`` in the account's ``settings.json``; ``""`` for none."""
    settings = claude_home(home) / "settings.json"
    try:
        configured = json.loads(settings.read_text()).get("model", "")
    except (OSError, ValueError, AttributeError):
        return ""
    return configured if isinstance(configured, str) else ""


def _in_its_variant(model: str, chosen: str) -> str:
    """``model``, as a reply names it, with the ``[1m]`` that no reply holds when what was
    ``chosen`` for the session is that variant of it: its alias, or its id with or without
    a date.

    >>> _in_its_variant('claude-opus-5-5', 'opus[1m]')
    'claude-opus-5-5[1m]'
    >>> _in_its_variant('claude-opus-5-5', 'claude-opus-5[1m]')
    'claude-opus-5-5'
    """
    plain = chosen.removesuffix("[1m]")
    if plain == chosen:
        return model
    alias = plain.isalpha() and plain in model.split("-")[1:]
    dated = re.fullmatch(re.escape(plain) + r"(-\d{8})?", model)
    return f"{model}[1m]" if alias or dated else model


def _chosen_model(
    session_id: str, *, home: str | Path | None, lineage_path: str | Path | None
) -> str:
    """The model session ``session_id`` was last started with, as its newest ``spawn``
    line that names one says; else the one its account is set to."""
    from crowsnest.lineage import spawn_records

    for rec in reversed(spawn_records(lineage_path=lineage_path)):
        model = rec.get("model")
        if rec.get("session_id") == session_id and model and isinstance(model, str):
            return model
    return _settings_model(home)


def pick_permission_mode(
    mode: str | None = None,
    *,
    environ: dict[str, str] | None = None,
    config: str | Path | None = None,
    argv_of: Callable[[int], list[str] | None] | None = None,
    euid: int | None = None,
) -> str:
    """The permission mode a new session starts in; ``''`` lets claude decide.

    The first that says anything:

    1. ``mode`` -- an explicit choice (``''`` is one too: claude's own default);
    2. the spawning session's own mode (:func:`spawner_permission_mode`), when this runs
       inside a session whose command line can be read -- so a session in a normal mode
       never spawns a bypassed one, and a bypassed one spawns its like;
    3. ``spawn_permission_mode`` in the config file
       (:func:`crowsnest.config.spawn_permission_mode_setting`) -- the mode for spawns
       from *outside* any session: a watchdog's cron job, a shell;
    4. nothing.

    ``'bypass'`` (or ``'bypassPermissions'``) is the only way to skip permissions; the
    fallbacks reach it only from a spawner that itself runs bypassed, or from a config
    file that says so.

    Claude Code refuses the bypass flag to root (#101) unless ``IS_SANDBOX=1`` is in its
    environment, and the refusal is invisible behind tmux. So under ``euid`` 0 (default:
    this process's) the flag is passed only where it will work: ``environ`` has
    ``IS_SANDBOX=1`` (:func:`env_prefix` hands it on), or the config file says
    ``root_bypass_ok = true`` (:func:`crowsnest.config.root_bypass_ok_setting`), for a
    launcher that sets it itself (#161). Elsewhere an *explicit* bypass raises
    ``ValueError``, and one that was only inherited or configured degrades to ``''`` with
    a ``UserWarning``: the machine's own settings decide, as they would for a person there.

    >>> pick_permission_mode('plan')
    'plan'
    >>> pick_permission_mode(None, environ={}, config='/no/such/config.toml')
    ''
    >>> pick_permission_mode('bypass', environ={'IS_SANDBOX': '1'}, euid=0)
    'bypassPermissions'
    >>> pick_permission_mode('bypass', environ={}, config='/no/such.toml', euid=0)
    Traceback (most recent call last):
      ...
    ValueError: Claude Code refuses --dangerously-skip-permissions to root; set IS_SANDBOX=1 where the session starts, or root_bypass_ok = true in the config file if its claude_bin launcher sets it, or pick another --permission-mode (or none).
    """
    from crowsnest.config import root_bypass_ok_setting, spawn_permission_mode_setting

    if euid is None:
        euid = os.geteuid() if hasattr(os, "geteuid") else -1
    env = os.environ if environ is None else environ

    def refused(picked: str) -> bool:
        """Whether claude would refuse ``picked`` here: bypass, as root, unsandboxed."""
        return (
            euid == 0
            and _mode_args(picked)[:1] == [_BYPASS_FLAG]
            and env.get(SANDBOX_VAR) != "1"
            and not root_bypass_ok_setting(path=config)
        )

    if mode is not None:
        picked = canonical_permission_mode(mode)
        if refused(picked):
            raise ValueError(
                f"Claude Code refuses {_BYPASS_FLAG} to root; {_ROOT_BYPASS_FIX}, or "
                "pick another --permission-mode (or none)."
            )
        return picked
    own = spawner_permission_mode(environ, argv_of=argv_of)
    if own is None:
        own = spawn_permission_mode_setting(path=config)
    picked = canonical_permission_mode(own or "")
    if refused(picked):
        warnings.warn(
            f"not passing {_BYPASS_FLAG}: Claude Code refuses it to root, so the new "
            f"session starts in this machine's default mode. To keep bypass, "
            f"{_ROOT_BYPASS_FIX}.",
            stacklevel=2,
        )
        return ""
    return picked


#: A ``spawn`` line is written once the session registers, which can be after its first
#: request; a line this close to the first request is the original start, not a resume.
_START_SLACK = timedelta(minutes=10)


def _when(stamp) -> datetime | None:
    """An ISO timestamp (``Z`` or an offset) as an aware datetime; ``None`` if unreadable."""
    try:
        t = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _dict(value) -> dict:
    """``value`` when it is a dict, else an empty one: a record may hold anything."""
    return value if isinstance(value, dict) else {}


def _is_1m(params: dict) -> bool:
    """A request made on the 1M-context variant: its model id is the plain one, the beta says so.

    >>> _is_1m({'betas': ['oauth-x', 'context-1m-2025-08-07']}), _is_1m({'betas': []}), _is_1m({})
    (True, False, False)
    """
    betas = params.get("betas")
    return isinstance(betas, list) and any(
        isinstance(b, str) and b.startswith("context-1m") for b in betas
    )


def original_record(
    session_id: str,
    *,
    cwd: str = "",
    home: str | Path | None = None,
    tail_bytes: int = 4 << 20,
    lineage_path: str | Path | None = None,
) -> dict:
    """What session ``session_id`` last ran on: ``{model, effort, source}``, ``''`` for each unknown.

    ``source`` is ``'api-request'`` or ``'assistant'`` (see below), ``''`` when nothing is
    recorded. A session on the 1M-context variant gets ``[1m]`` after its model (the request's
    model id is the plain one; its ``context-1m`` beta tells). Read from the newest ``api-request`` record in the tail of its transcript
    (``params.model``, ``params.output_config.effort``), so a ``/model`` or ``/effort``
    during the session counts and the reviver's own defaults never do. Of those, the
    newest of the main thread (``querySource`` ``repl_main_thread``) wins, since a side
    request (a title, an SDK call) may use another model; with none, the newest of any
    kind. A transcript with no request at all falls back to the newest assistant message's
    ``message.model`` (no effort is recorded there, nor the 1M-context variant: it is
    kept when the session was started with that variant, or, where no ``spawn`` line says,
    when the account's ``settings.json`` names it). So does one whose requests name none.

    A resume that recorded no model (``lineage.jsonl``'s ``spawn`` line has none: every
    revive before the model was recorded) made the session run on the resumer's default,
    so requests after it are not the session's choice: the newest one *before* the latest
    such resume wins. A line within ten minutes of the transcript's first request is the original
    start, no resume. Lines that carry a model are deliberate, so later requests count.

    >>> original_record('no-such-id', home='/no/such/home')
    {'model': '', 'effort': '', 'source': ''}
    """
    from crowsnest.registry import transcript_path

    none = {"model": "", "effort": "", "source": ""}
    path = transcript_path(cwd, session_id, home=home)
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - tail_bytes))
            lines = f.read().splitlines()
    except OSError:
        return none
    requests = []
    replies = []
    for line in lines:
        # The key order is Claude Code's to choose: ``type`` may stand after the message.
        if b'"api-request"' not in line and b'"assistant"' not in line:
            continue
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get("type") == "api-request":
            params = _dict(rec.get("params"))
            if isinstance(params.get("model"), str) and params["model"]:
                main = rec.get("querySource") == "repl_main_thread"
                requests.append((_when(rec.get("timestamp")), params, main))
            continue
        if rec.get("type") != "assistant" or rec.get("isSidechain"):
            continue
        m = _dict(rec.get("message")).get("model")
        if isinstance(m, str) and m and not m.startswith("<"):
            replies.append((_when(rec.get("timestamp")), m))
    times = [r[0] for r in (*requests, *replies) if r[0] is not None]
    from crowsnest.lineage import unrecorded_since

    marks = [
        t
        for t in map(_when, unrecorded_since(session_id, lineage_path=lineage_path))
        if t is not None and times and t - min(times) > _START_SLACK
    ]
    if marks:
        # a resume's first request can precede its line
        cut = max(marks) - _START_SLACK / 5
        requests = [r for r in requests if r[0] is not None and r[0] < cut]
        replies = [r for r in replies if r[0] is not None and r[0] < cut]
    if requests:
        _, params, _ = ([r for r in requests if r[2]] or requests)[-1]
        model = params["model"]
        if _is_1m(params) and "[1m]" not in model:
            model += "[1m]"  # the request's model id drops the variant; its beta keeps it
        effort = _dict(params.get("output_config")).get("effort")
        effort = effort if isinstance(effort, str) else ""
        return {"model": model, "effort": effort, "source": "api-request"}
    if replies:
        chosen = _chosen_model(session_id, home=home, lineage_path=lineage_path)
        model = _in_its_variant(replies[-1][1], chosen)
        return {"model": model, "effort": "", "source": "assistant"}
    return none


def original_settings(session_id: str, **kw) -> tuple[str, str]:
    """The ``(model, effort)`` of :func:`original_record`, same arguments.

    >>> original_settings('no-such-id', home='/no/such/home')
    ('', '')
    """
    r = original_record(session_id, **kw)
    return r["model"], r["effort"]


def claude_argv(
    name: str,
    *,
    prompt: str = "",
    model: str = "",
    effort: str = "",
    remote_control: bool = True,
    add_dirs: Sequence[str] = (),
    binary: str = CLAUDE_BIN,
    permission_mode: str = "",
    resume: str = "",
) -> list[str]:
    """The ``claude`` command line for a new named session.

    ``add_dirs`` are extra directories the session may work in (``--add-dir``, which
    takes several values and so is placed where a flag follows it, never the prompt).

    ``binary`` is what actually runs. It stays the bare name unless a caller names one:
    the local spawners substitute :func:`local_argv` when they run the line here, and a
    spawner that sends it elsewhere keeps a command line its target can resolve.

    ``permission_mode`` is passed as ``--permission-mode <mode>``, except a bypass mode
    (:data:`BYPASS_MODES`), which is ``--dangerously-skip-permissions``; ``''`` adds
    neither. This builder states only what it is told -- :func:`spawn` is what picks the
    mode (:func:`pick_permission_mode`). ``--remote-control`` takes an *optional* value and so would swallow
    the prompt if it came right before it; it goes first instead, where the next token
    is always another flag. Empty strings mean "let claude decide" and are omitted.

    ``resume`` is a session id to continue (``--resume``), which keeps its transcript and
    its Remote Control link; ``prompt`` is then the next message to it.

    >>> claude_argv('demo', resume='f94b442c', remote_control=False)
    ['claude', '--resume', 'f94b442c', '-n', 'demo']

    >>> claude_argv('demo', model='opus', effort='high', remote_control=False,
    ...             permission_mode='bypass')
    ['claude', '--dangerously-skip-permissions', '-n', 'demo', '--model', 'opus', '--effort', 'high']
    >>> claude_argv('demo', remote_control=False, permission_mode='acceptEdits')
    ['claude', '--permission-mode', 'acceptEdits', '-n', 'demo']
    >>> claude_argv('demo', remote_control=False, prompt='--model x')[-2:]
    ['--', '--model x']
    >>> claude_argv('demo', binary='/v/2.1.263')[0]
    '/v/2.1.263'
    """
    argv = [binary or CLAUDE_BIN]
    if remote_control:
        argv.append("--remote-control")
    if add_dirs:
        argv += ["--add-dir", *[str(d) for d in add_dirs]]
    if resume:
        argv += ["--resume", resume]
    argv += [*_mode_args(permission_mode), "-n", name]
    if model:
        argv += ["--model", model]
    if effort:
        argv += ["--effort", effort]
    if prompt:
        # ``--`` ends the options, so a prompt starting with ``-`` stays the prompt and
        # is never read as a claude flag (#190).
        argv += ["--", prompt]
    return argv


#: Variables a brief may name literally: path placeholders agents resolve themselves (#247).
KNOWN_PLACEHOLDERS = ("PP", "HOME")

_SHELL_VAR = re.compile(r"\$\{?([A-Z_][A-Z0-9_]{2,})\}?")


def unexpanded_vars(
    prompt: str, *, known: Sequence[str] = KNOWN_PLACEHOLDERS
) -> list[str]:
    """Shell-variable-looking tokens in ``prompt`` that are not ``known`` placeholders.

    A brief built in a shell with an escaped ``\\$COMMON`` reaches the session as that
    literal text, and nothing else flags it (#247).

    >>> unexpanded_vars("rules: $COMMON, see $PP/t/x and ${HOME}")
    ['COMMON']
    >>> unexpanded_vars("no variables here")
    []
    """
    found = dict.fromkeys(m.group(1) for m in _SHELL_VAR.finditer(prompt or ""))
    return [v for v in found if v not in known]


@functools.cache
def credential_vars() -> tuple[str, ...]:
    """The variables that pick an account over the home's own login, or are part of how one
    account is set up: :data:`xa.claude_env.CREDENTIAL_VARS`, the one list of them.

    The long-lived token of an unattended job (``claude setup-token``) *is* the account:
    ``claude`` reads it ahead of any stored login, so a child that loses it falls back to
    the home's interactive login, which expires and cannot be renewed headlessly. A
    gateway's address or a cloud's switch says how one account reaches Claude; a home that
    needs one can have it in the ``env`` of its ``settings.json``. So each travels with the
    spawner's own account and no further (:func:`child_env`, :func:`tokens_to_unset`). What
    belongs to every session is not among them and always stays: a network proxy
    (``HTTPS_PROXY``), a cloud's general settings (``AWS_PROFILE``).

    >>> 'CLAUDE_CODE_OAUTH_TOKEN' in credential_vars(), 'HTTPS_PROXY' in credential_vars()
    (True, False)
    """
    from xa.claude_env import CREDENTIAL_VARS  # here: only a spawn needs it

    return tuple(CREDENTIAL_VARS)


def child_env(
    environ: dict[str, str] | None = None,
    *,
    home: str | Path | None = None,
    drop: Sequence[str] = DROPPED_VARS,
) -> dict[str, str]:
    """``environ`` (default ``os.environ``) as a new session should inherit it.

    Every identity marker of the *spawning* session goes (:data:`SESSION_VARS`:
    ``CLAUDECODE``, ``CLAUDE_CODE_SESSION_ID``, ``CLAUDE_EFFORT``, the messaging socket,
    ...); every other ``CLAUDE*`` variable is a setting the person exported and stays (#182). Claude Code reads the markers to register the new process as a *child* of the spawning session, under its
    name and effort, rather than as the standalone session `spawn` asked for.

    The account stays, with the variables that go with it (:func:`credential_vars`: a
    ``CLAUDE_CODE_OAUTH_TOKEN``, ``CLAUDE_CODE_USE_BEDROCK``), unless ``home`` is another one. Claude Code picks its account by ``CLAUDE_CONFIG_DIR``, so without
    it a session spawned from a second account would open under the default one, in a
    registry the spawner is not watching. With ``home`` the child runs under that home
    instead: ``CLAUDE_CONFIG_DIR`` set to it, or *unset* when it is the default home,
    which Claude Code reaches only by the variable's absence. The ``CLAUDE_PROFILE``
    label travels only with the account it labels.

    ``drop`` goes too, and for the opposite reason: a variable that would *override* the
    account the home selects (:data:`crowsnest.account.DROPPED_VARS`, an API key that
    bills elsewhere). Pass ``drop=()`` to inherit them after all.

    >>> child_env({'CLAUDECODE': '1', 'CLAUDE_CONFIG_DIR': '/h/iq', 'PATH': '/bin'})
    {'CLAUDE_CONFIG_DIR': '/h/iq', 'PATH': '/bin'}
    >>> child_env({'CLAUDE_CODE_USE_BEDROCK': '1'})
    {'CLAUDE_CODE_USE_BEDROCK': '1'}
    >>> child_env({'CLAUDE_CODE_USE_BEDROCK': '1', 'AWS_PROFILE': 'dev'}, home='/h/work')
    {'AWS_PROFILE': 'dev', 'CLAUDE_CONFIG_DIR': '/h/work'}
    >>> child_env({'ANTHROPIC_API_KEY': 'sk-x', 'PATH': '/bin'})
    {'PATH': '/bin'}
    >>> env = child_env({'CLAUDE_CONFIG_DIR': '/h/iq', 'CLAUDE_PROFILE': 'iq'}, home='/h/work')
    >>> sorted(env), env['CLAUDE_CONFIG_DIR'].endswith('work')
    (['CLAUDE_CONFIG_DIR'], True)
    """
    environ = os.environ if environ is None else environ
    dropped = set(drop)
    markers = set(SESSION_VARS)
    env = {k: v for k, v in environ.items() if k not in markers and k not in dropped}
    if home is None:
        return env
    target = _resolved(home)
    if not _one_home(target, _account_of(environ)):
        env.pop(_PROFILE_VAR, None)
        for k in credential_vars():  # one account's: not the other home's
            env.pop(k, None)
    if target == _resolved(DFLT_HOME):
        env.pop(HOME_ENV_VAR, None)
    else:
        env[HOME_ENV_VAR] = str(target)
    return env


def _resolved(home: str | Path) -> Path:
    """One spelling per home, so a relative path or a symlink still names the same account."""
    return Path(home).expanduser().resolve()


def _account_of(environ: Mapping[str, str]) -> Path:
    """The home of the account an environment selects."""
    home = environ.get(HOME_ENV_VAR) or DFLT_HOME
    try:
        return _resolved(home)
    except (RuntimeError, OSError):  # a "~name" nobody has, links in a circle
        return Path(home)


def _one_home(home: Path, other: Path) -> bool:
    """Whether two paths are one folder, in whatever letter case the disk takes for one."""
    if home == other:
        return True
    try:
        return os.path.samefile(home, other)
    except OSError:  # one is not there yet
        return False


def env_prefix(
    env: dict[str, str],
    *,
    environ: dict[str, str] | None = None,
    drop: Sequence[str] = DROPPED_VARS,
    markers: Sequence[str] = SESSION_VARS,
) -> list[str]:
    """The ``env -u ... K=V ...`` tokens that make a fresh shell run a command under ``env``.

    For the spawners that hand a command *line* to another program (tmux, a terminal
    tab): the shell that runs it is not this process's child and starts with whatever
    ``CLAUDE*`` variables its own login put there. So each name this function *controls*
    -- ``markers`` (:data:`SESSION_VARS`), :data:`ACCOUNT_VARS`, ``drop`` and :data:`crowsnest.account.DROPPED_VARS` -- is
    stated either way round: set when ``env`` has it, unset when it does not. Nothing
    controlled is left to the shell.

    Stated, rather than "whatever this process has", because the two differ exactly when
    it matters: a tmux server started once from inside a session hands that session's
    markers to every window it opens afterwards, so a spawn run later from a plain
    terminal -- nothing to see, nothing to unset -- would put its new session under the
    name and effort of a session that has long since ended. The list is what covers
    that case, so a marker missing from it is missing, full stop -- see
    :data:`SESSION_VARS` for how to re-derive it. Any other ``CLAUDE*`` variable is a
    setting, left to the shell whether or not ``env`` has it (``environ`` is kept for
    callers and no longer read).

    ``drop`` is unset for the neighbouring reason: this process not having an API key
    says nothing about the shell that will run the command. Conversely ``drop=()`` --
    ``child_env``'s "inherit it after all" -- puts the key in ``env``, and it is then
    passed explicitly rather than left to whatever the shell happens to hold.

    >>> env_prefix({'CLAUDE_CONFIG_DIR': '/h/iq'}, environ={}, markers=('CLAUDECODE',))
    ['env', '-u', 'CLAUDECODE', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_API_KEY', 'CLAUDE_CONFIG_DIR=/h/iq']

    A marker only the *shell* will have is unset all the same:

    >>> env_prefix({}, environ={}, markers=('CLAUDECODE',), drop=())
    ['env', '-u', 'CLAUDECODE', '-u', 'CLAUDE_CONFIG_DIR', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_API_KEY']
    """
    environ = os.environ if environ is None else environ
    controlled: list[str] = []
    for k in (*markers, *ACCOUNT_VARS, *drop, *DROPPED_VARS):
        if k not in controlled:
            controlled.append(k)
    unset = [k for k in controlled if k not in env]
    stated = {*controlled, SANDBOX_VAR}  # handed on, never unset: a launcher may set it
    # Only the names controlled here are written on the command line, where ``ps`` and
    # tmux show them. Every other value, a token included, is left to the shell (#182).
    assignments = [f"{k}={v}" for k, v in env.items() if k in stated]
    if not unset and not assignments:
        return []
    tokens = ["env"]
    for k in unset:
        tokens += ["-u", k]
    return tokens + assignments


def tokens_to_unset(
    env: Mapping[str, str], held: Mapping[str, str] | None
) -> tuple[str, ...]:
    """The login variables (:func:`credential_vars`) that a session of ``env`` (:func:`child_env`)
    must not take from the shell or tmux server that starts it, whose environment is
    ``held`` (``None``: not known).

    One belongs to the account ``held`` selects, and stays for a session of that
    account, which may have no other login; one that is this process's own as well stays
    where :func:`child_env` kept it too. One that is not seen (a server that does not
    answer, a terminal's own files) is taken for the default account's, so it stays for
    that one, and where :func:`child_env` kept a token; a session of another account then
    signs in by its home alone, even if the token was its own. Only the homes tell whose
    a token is: a server with one account's home and another's token is taken at its home.

    >>> token, b = {'CLAUDE_CODE_OAUTH_TOKEN': 't'}, {'CLAUDE_CONFIG_DIR': '/h/b'}
    >>> 'CLAUDE_CODE_OAUTH_TOKEN' in tokens_to_unset(b, token)
    True
    >>> 'CLAUDE_CODE_OAUTH_TOKEN' in tokens_to_unset(b, {**b, **token})
    False
    >>> tokens_to_unset(b, None) == credential_vars(), tokens_to_unset({}, None)
    (True, ())
    """

    def stays(name: str) -> bool:
        theirs = (held or {}).get(name)
        if not theirs:
            return name in env or _one_home(_account_of(env), _account_of({}))
        if name in env and theirs == os.environ.get(name):
            return True
        return _one_home(_account_of(env), _account_of(held))

    return tuple(name for name in credential_vars() if not stays(name))


def _line_prefix(env: dict[str, str], held: Mapping[str, str] | None) -> list[str]:
    """:func:`env_prefix` with :func:`tokens_to_unset` unset as well."""
    unset = tokens_to_unset(env, held)
    env = {k: v for k, v in env.items() if k not in unset}  # else it would be written
    return env_prefix(env, drop=(*DROPPED_VARS, *unset))


def tmux_environment(
    *, run: Callable[..., subprocess.CompletedProcess] | None = None
) -> dict[str, str] | None:
    """What the running tmux server hands every session it opens; ``None`` when tmux says
    it cannot tell, as when no server runs. One that does not answer raises, as ``run`` (``subprocess.run``) does."""
    shown = (run or subprocess.run)(
        ["tmux", "-u", "show-environment", "-g"],  # -u: values as they are, in any locale
        capture_output=True,
        encoding="utf-8",
        errors="surrogateescape",  # a value may be any bytes
        timeout=TMUX_TIMEOUT_S,
        check=False,
    )
    if shown.returncode != 0:
        return None
    return dict(line.split("=", 1) for line in shown.stdout.split("\n") if "=" in line)


def local_argv(argv: list[str], *, config: str | Path | None = None) -> list[str]:
    """``argv`` with the bare ``claude`` replaced by the one *this machine* should run
    (:func:`crowsnest.account.claude_bin`): what a person configured, else this session's
    own executable.

    For the spawners that start a session on this machine. It is deliberately not done in
    :func:`claude_argv`: a command line is built once and a spawner may send it somewhere
    else entirely (``xa spawn`` runs it over ssh), where an absolute local path names
    nothing. So ``argv`` stays portable, each spawner resolves it for its own target, and
    a caller who named a binary explicitly is left alone.

    >>> local_argv(['/opt/claude-next', '-n', 'demo'])
    ['/opt/claude-next', '-n', 'demo']
    """
    if not argv or argv[0] != CLAUDE_BIN:
        return argv
    return [claude_bin(config=config), *argv[1:]]


def tmux_exact(name: str, *, pane: bool = False) -> str:
    """A tmux target naming exactly the session ``name``.

    A bare ``-t name`` is matched as a *prefix* (then as a pattern) when no session has
    that exact name, so closing a stuck ``cn`` would kill a live ``cn-report``. ``=``
    makes tmux accept only an exact match; a pane target adds the ``:`` that ends the
    session part.

    >>> tmux_exact('cn'), tmux_exact('cn', pane=True)
    ('=cn', '=cn:')
    """
    return f"={name}:" if pane else f"={name}"


def _tmux_spawner(
    argv: list[str],
    *,
    cwd: str,
    name: str,
    home: str | Path | None,
    config: str | Path | None = None,
    before: Sequence[str] = (),
) -> None:
    # A running tmux server gives a new session *its* environment, not this client's, so
    # the account goes into the command line; ``env=`` still matters when this call is
    # what starts the server.
    env = child_env(home=home)
    try:
        held = tmux_environment()
    except (OSError, subprocess.SubprocessError):
        held = None
    command = shlex.join(
        _line_prefix(env, held) + [*before, *local_argv(argv, config=config)]
    )
    result = subprocess.run(
        ["tmux", "new-session", "-d", "-s", name, "-c", cwd, command],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"tmux new-session failed: {result.stderr.strip()}")


def _applescript_string(text: str) -> str:
    """``text`` as the inside of a double-quoted AppleScript string literal."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _iterm_spawner(
    argv: list[str],
    *,
    cwd: str,
    name: str,
    home: str | Path | None,
    config: str | Path | None = None,
    before: Sequence[str] = (),
) -> None:
    prefix = _line_prefix(child_env(home=home), None)  # a tab's shell cannot be asked
    command = shlex.join(prefix + [*before, *local_argv(argv, config=config)])
    line = _applescript_string(f"cd {shlex.quote(cwd)} && {command}")
    script = (
        'tell application "iTerm2"\n'
        "  activate\n"
        "  if (count of windows) = 0 then\n"
        "    create window with default profile\n"
        "  end if\n"
        "  tell current window\n"
        "    set newTab to (create tab with default profile)\n"
        "    tell current session of newTab\n"
        f'      write text "{line}"\n'
        "    end tell\n"
        "  end tell\n"
        "end tell\n"
    )
    result = subprocess.run(
        ["osascript", "-e", script], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(f"osascript failed: {result.stderr.strip()}")


def _subprocess_spawner(
    argv: list[str],
    *,
    cwd: str,
    name: str,
    home: str | Path | None,
    config: str | Path | None = None,
    before: Sequence[str] = (),
) -> None:
    subprocess.Popen(
        [*before, *local_argv(argv, config=config)],
        cwd=cwd,
        env=child_env(home=home),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


#: The spawners this module ships. Named so :func:`spawn` can tell one of its own --
#: which takes the ``config`` naming the launcher -- from a caller's, which does not.
_BUILTIN_SPAWNERS = (_tmux_spawner, _iterm_spawner, _subprocess_spawner)


def default_spawner() -> tuple[Callable[..., None], str]:
    """The strongest spawner this machine offers, needing no new dependency, and its name.

    ``tmux`` first -- a session survives the one that spawned it and can be attached from
    any terminal later. Failing that, a new iTerm tab on macOS, which is what a person at
    the machine expects to see. A plain detached subprocess is the last resort: it runs,
    but nothing shows it to a human until :mod:`crowsnest.registry` reports it.
    """
    if shutil.which("tmux"):
        return _tmux_spawner, "tmux"
    if sys.platform == "darwin" and shutil.which("osascript"):
        return _iterm_spawner, "iterm"
    return _subprocess_spawner, "subprocess"


class UntrustedFolder(ValueError):
    """A folder the target account has never trusted: its session would stop at the dialog."""


class McpServerPrompt(UntrustedFolder):
    """A project ``.mcp.json`` server the account has not decided on: Claude Code asks.

    Never answered by a spawn, ``--trust`` included: *Use this MCP server* hands the
    session a tool server the owner did not approve (#294).
    """


def mcp_prompt(text: str) -> bool:
    """Whether ``text`` shows Claude Code's "New MCP server found" dialog.

    A whole line starting with the heading, so a prompt that merely mentions it is not one.

    >>> mcp_prompt("  New MCP server found in .mcp.json: x\\n  1. Use this MCP server")
    True
    >>> mcp_prompt("> please read about a new MCP server")
    False
    """
    return any(
        ln.strip(_OPTION_FRAME).lower().startswith("new mcp server")
        for ln in text.splitlines()
    )


def _project_mcp_servers(folder: str | Path) -> dict[str, Path]:
    """``{server name: .mcp.json}`` for the project servers Claude Code would find from ``folder``.

    Every ``.mcp.json`` in ``folder`` and its ancestors; the nearest wins a repeated name.
    An unreadable file names nothing.
    """
    path = _resolved(folder)
    found: dict[str, Path] = {}
    for p in (path, *path.parents):
        try:
            servers = json.loads((p / ".mcp.json").read_text()).get("mcpServers")
        except (OSError, ValueError, AttributeError):
            continue
        for name in servers if isinstance(servers, dict) else ():
            found.setdefault(name, p / ".mcp.json")
    return found


def unapproved_mcp_servers(
    folder: str | Path, *, home: str | Path | None = None
) -> list[str] | None:
    """Project MCP servers for ``folder`` that ``home``'s account has not decided on.

    Claude Code asks about each server of a project's ``.mcp.json`` the first time, and
    keeps the answer in the account's config file: the project's ``enabledMcpjsonServers``
    / ``disabledMcpjsonServers`` lists, or ``enableAllProjectMcpServers`` (there or in the
    home's ``settings.json``), or in the project's own ``.claude/settings.json`` and
    ``.claude/settings.local.json`` (#553, :func:`_project_settings`). Read-only, like
    :func:`trusted`. A record for ``folder`` or an ancestor counts. ``[]`` when nothing is
    pending; ``None`` when the account's record cannot be read and the project's settings
    do not decide every server (the caller falls back to the pane's dialog,
    :func:`mcp_prompt`).

    >>> unapproved_mcp_servers('/nowhere', home='/no/such/home')
    []
    """
    servers = _project_mcp_servers(folder)
    if not servers:
        return []
    own = _project_settings(folder)
    if not _undecided(servers, own):
        return []
    try:
        data = json.loads(trust_config_path(home).read_text())
        projects = data["projects"]
        if not isinstance(projects, dict):
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    settings = {}
    try:
        base = (
            _resolved(home)
            if home is not None
            else _resolved(os.environ.get(HOME_ENV_VAR) or DFLT_HOME)
        )
        settings = json.loads((base / "settings.json").read_text())
    except (OSError, ValueError):
        pass
    path = _resolved(folder)
    records = [projects.get(str(p)) or {} for p in (path, *path.parents)]
    records += [data, settings, *own]
    return _undecided(servers, records)


def _undecided(servers, records) -> list[str]:
    """The names of ``servers`` no record decides on (records that are not dicts say nothing)."""
    records = [r for r in records if isinstance(r, dict)]
    if any(r.get("enableAllProjectMcpServers") is True for r in records):
        return []
    decided = set()
    for r in records:
        for key in ("enabledMcpjsonServers", "disabledMcpjsonServers"):
            if isinstance(r.get(key), list):
                decided |= {n for n in r[key] if isinstance(n, str)}
    return [name for name in servers if name not in decided]


PROJECT_SETTINGS = ("settings.json", "settings.local.json")


def _project_settings(folder: str | Path) -> list[dict]:
    """The project settings files Claude Code keeps MCP approvals in, for ``folder``.

    ``.claude/<name>`` for each of :data:`PROJECT_SETTINGS`, in ``folder`` and each
    ancestor below the user's home directory, as :func:`_project_mcp_servers` reads
    ``.mcp.json``. The home directory and above are skipped: ``~/.claude`` is an account's
    home, and its ``settings.json`` is that account's, never a project's. An unreadable
    file, or one that is not an object, says nothing.
    """
    path = _resolved(folder)
    try:
        top = _resolved(Path.home())
    except (OSError, RuntimeError):
        top = None
    found = []
    for p in (path, *path.parents):
        if top is not None and (p == top or p in top.parents):
            break
        for name in PROJECT_SETTINGS:
            try:
                found.append(json.loads((p / ".claude" / name).read_text()))
            except (OSError, ValueError):
                continue
    return found


def trust_config_path(home: str | Path | None) -> Path:
    """The file Claude Code keeps per-folder trust in for the account ``home``.

    The default home keeps it beside the home (``~/.claude.json``); any other home, inside
    itself (``<home>/.claude.json``).
    """
    target = _resolved(
        home if home is not None else os.environ.get(HOME_ENV_VAR) or DFLT_HOME
    )
    if target == _resolved(DFLT_HOME):
        return target.parent / ".claude.json"
    return target / ".claude.json"


def _read_trust_projects(config_file: Path) -> dict | None:
    try:
        projects = json.loads(config_file.read_text()).get("projects")
    except (OSError, ValueError, AttributeError):
        return None
    return projects if isinstance(projects, dict) else None


def git_root(folder: str | Path) -> Path | None:
    """The working tree ``folder`` is inside (the nearest ancestor holding ``.git``), if any.

    >>> git_root('/') is None
    True
    """
    path = _resolved(folder)
    return next((p for p in (path, *path.parents) if (p / ".git").exists()), None)


def _trust_checker(config: str | Path | None) -> Callable[[str | Path], str] | None:
    """The ``[trust]`` checker (#559); ``None``, with a warning, when the table is
    malformed: a typo there must not stop every spawn and revive."""
    from crowsnest.autotrust import checker

    try:
        return checker(config=config)
    except ValueError as exc:
        warnings.warn(f"[trust] ignored: {exc}", UserWarning, stacklevel=3)
        return None


def trusted(
    folder: str | Path,
    *,
    home: str | Path | None = None,
    projects: Mapping | None = None,
) -> bool | None:
    """Whether Claude Code would start in ``folder`` for ``home`` without the trust dialog.

    A record for ``folder`` or an ancestor counts, **but inside a git working tree only up
    to its root**: Claude Code stops the walk there, so a trusted ``$HOME`` does not make
    every repository below it trusted (crowsnest#154). Outside any working tree, every
    ancestor counts.

    ``None`` when this machine holds no trust record for that account (no config file, or
    nothing in it to go by): the answer is unknown and the caller should not block on it.
    ``projects`` is that record already read, for a caller asking about many folders.

    >>> trusted('/nowhere', home='/no/such/home') is None
    True
    """
    if projects is None:
        projects = _read_trust_projects(trust_config_path(home))
    if projects is None:
        return None
    path = _resolved(folder)
    root = git_root(path)
    walk = (path, *path.parents)
    if root is not None:
        walk = walk[: walk.index(root) + 1]
    return any(
        (projects.get(str(p)) or {}).get("hasTrustDialogAccepted") is True for p in walk
    )


def _accept_trust(folder: str | Path, *, home: str | Path | None) -> None:
    """Record ``folder`` as trusted in ``home``'s config (atomic replace), as ``--trust`` asks."""
    config_file = trust_config_path(home)
    data = json.loads(config_file.read_text())
    entry = data.setdefault("projects", {}).setdefault(str(_resolved(folder)), {})
    entry["hasTrustDialogAccepted"] = True
    tmp = config_file.with_name(config_file.name + ".crowsnest-tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, config_file)


#: What a pane that is not a running session shows, as ``(needle, state)`` pairs. The
#: startup dialogs are not here: they are recognised by their option lines
#: (:func:`startup_dialog`), because a bare word like "trust" is also in other dialogs'
#: text and in prompts -- it named the imports dialog a trust dialog (crowsnest#157).
_PANE_SIGNS = (
    ("/login", "a login prompt (the account is not signed in)"),
    ("log in", "a login prompt (the account is not signed in)"),
    ("cannot be used with root", "an error: the flag is refused under root/sudo"),
)


#: What :func:`pane_state` puts before a pane's own words: those stay on this machine.
PANE_SHOWS = "pane shows: "


def pane_state(text: str, *, lines: int = 3) -> str:
    """One phrase for what a captured pane shows: a known blocker, else its last lines."""
    shown = startup_dialog(text)
    if shown is not None:
        return shown[0].state
    low = text.lower()
    for needle, state in _PANE_SIGNS:
        if needle in low:
            return state
    tail = [ln.strip() for ln in text.splitlines() if ln.strip()][-lines:]
    return PANE_SHOWS + " | ".join(tail) if tail else ""


def tmux_session_exists(name: str) -> bool:
    """Whether a tmux session named exactly ``name`` exists (``False`` without tmux)."""
    try:
        return (
            subprocess.run(
                ["tmux", "has-session", "-t", tmux_exact(name)],
                capture_output=True,
                check=False,
            ).returncode
            == 0
        )
    except OSError:
        return False


def _tmux_peek(name: str) -> str:
    """What the tmux session ``name`` is displaying; empty when there is none to read."""
    try:
        result = subprocess.run(
            ["tmux", "capture-pane", "-p", "-t", tmux_exact(name, pane=True)],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    return result.stdout if result.returncode == 0 else ""


@dataclass(frozen=True)
class StartupDialog:
    """A question Claude Code asks before a session starts, and how ``--trust`` answers it.

    ``yes`` and ``no`` are its option labels, lower-cased; ``state`` is the phrase a
    report uses for a pane showing it; ``fix`` is the one-time fix a refusal names.
    """

    name: str
    yes: str
    no: tuple[str, ...]
    state: str
    fix: str


#: The dialogs a ``--trust`` spawn answers, in the order Claude Code asks them (the add-directory one
#: covers ``--add-dirs`` folders, which a trust record for the cwd does not, crowsnest#217). Both list
#: *No* first and focused, with no numbers, so a bare Enter declines.
STARTUP_DIALOGS = (
    StartupDialog(
        "trust",
        "yes, i trust this folder",
        ("no, exit", "no, continue without these permissions"),
        "a workspace trust dialog (the folder is not trusted for this account)",
        "accept the trust dialog",
    ),
    StartupDialog(
        "external imports",
        "yes, allow external imports",
        ("no, disable external imports",),
        "an external-imports dialog (a CLAUDE.md imports files outside the folder)",
        "allow the external CLAUDE.md imports",
    ),
    StartupDialog(
        "add directory",
        "yes, add it",
        ("no, exit",),
        "an add-directory dialog (an --add-dir folder the account has not opened before)",
        "accept the add-directory dialog",
    ),
)

#: What may stand before an option label on its line: borders, and the focus pointer.
_OPTION_FRAME = " \t\u2502|"

#: How many keys the registration wait sends one dialog before leaving it be. A dialog
#: ignores keys for a moment after it opens, so a refused one is simply sent again.
_MAX_DIALOG_KEYS = 12


def _options_shown(text: str, labels: Sequence[str]) -> dict[str, str]:
    """``{label: what precedes it}`` for each label standing as a whole line in ``text``.

    Whole lines only, so a prompt that merely quotes a dialog never reads as one.
    """
    options = {}
    for line in text.lower().splitlines():
        body = line.strip(_OPTION_FRAME)
        for label in labels:
            if body.endswith(label) and len(body) - len(label) <= 2:
                options[label] = body[: -len(label)].strip()
    return options


def startup_dialog(
    text: str, *, dialogs: Sequence[StartupDialog] = STARTUP_DIALOGS
) -> tuple[StartupDialog, str] | None:
    """The dialog ``text`` shows and the next key towards its *Yes*, or ``None``.

    The key is ``"Down"`` until the *Yes* line carries the focus pointer, then
    ``"Enter"``.

    >>> pointer = "\N{HEAVY RIGHT-POINTING ANGLE QUOTATION MARK ORNAMENT} "
    >>> pane = "{}No, disable external imports\\n{}Yes, allow external imports"
    >>> dialog, key = startup_dialog(pane.format(pointer, "  "))
    >>> dialog.name, key
    ('external imports', 'Down')
    >>> startup_dialog(pane.format("  ", pointer))[1]
    'Enter'
    >>> startup_dialog("> hello") is None
    True
    """
    for dialog in dialogs:
        options = _options_shown(text, (dialog.yes, *dialog.no))
        if dialog.yes in options and any(no in options for no in dialog.no):
            return dialog, ("Enter" if options[dialog.yes] else "Down")
    return None


def trust_dialog_key(text: str) -> str | None:
    """The next key towards *Yes, I trust this folder* when ``text`` shows the trust dialog.

    The dialog lists *No, exit* first, focused, with no numbers, so a bare Enter exits:
    the answer is ``"Down"`` until the *Yes* line carries the focus pointer, then
    ``"Enter"``. ``None`` when the pane shows no trust dialog.

    >>> dialog = "Do you trust the files in this folder?\\n{}No, exit\\n{}Yes, I trust this folder"
    >>> trust_dialog_key(dialog.format("\N{HEAVY RIGHT-POINTING ANGLE QUOTATION MARK ORNAMENT} ", "  "))
    'Down'
    >>> trust_dialog_key(dialog.format("  ", "\N{HEAVY RIGHT-POINTING ANGLE QUOTATION MARK ORNAMENT} "))
    'Enter'
    >>> trust_dialog_key("> hello") is None
    True
    """
    shown = startup_dialog(text, dialogs=STARTUP_DIALOGS[:1])
    return shown[1] if shown else None


def _tmux_press(name: str, key: str) -> None:
    subprocess.run(
        ["tmux", "send-keys", "-t", tmux_exact(name, pane=True), key],
        capture_output=True,
        check=False,
    )


def _tmux_close(name: str) -> None:
    subprocess.run(
        ["tmux", "kill-session", "-t", tmux_exact(name)], capture_output=True, check=False
    )


def _set_tier(session: LiveSession, *, config: str | Path | None) -> None:
    """Give a new session its OOM tier now, best effort: a tmux server the lookout started
    would otherwise hand the lookout's protected value to every worker until the next tick."""
    from crowsnest import guard

    if not guard.PROC.is_dir():
        return
    try:
        guard.oom_pass(sessions=[session], config=config)
    except (OSError, ValueError):
        pass


def _find_by_name(
    name: str,
    *,
    home: str | Path | None,
    wait: float,
    on_poll: Callable[[], None] | None = None,
) -> LiveSession | None:
    deadline = time.monotonic() + wait
    while True:
        for session in live_sessions(home=home):
            if session.name == name:
                return session
        if on_poll is not None:
            on_poll()
        if time.monotonic() >= deadline:
            return None
        time.sleep(min(_POLL_INTERVAL, max(wait, 0.0)) or _POLL_INTERVAL)


def _refuse_taken_name(
    name: str,
    *,
    home: str | Path,
    config: str | Path | None = None,
    ledger_dir: str | Path | None = None,
) -> None:
    """Raise ``ValueError`` when ``name`` is live in any home, or its ledger is another's."""
    from crowsnest.config import configured_homes, liveness_rule
    from crowsnest.ledger import read_ledger, session_entries

    live = list(live_sessions(home=home))
    try:
        # The *configured* homes only: ``home`` itself is checked above, and the
        # default-home fallback would be whatever account this process runs under.
        for h in configured_homes(path=config):
            if Path(h.path).expanduser().resolve() != Path(home).expanduser().resolve():
                # A synced copy of another machine's registry: its pids mean nothing
                # here, so liveness is the roster's freshness rule, as in `sessions`.
                rule = liveness_rule(h)
                live += live_sessions(home=h.path, home_name=h.name, is_live=rule)
    except Exception:  # noqa: BLE001, S110 -- an unreadable config narrows the check to `home`
        pass
    taken = [s for s in live if s.name == name]
    if taken:
        where = f" on home {taken[0].home}" if taken[0].home else ""
        raise ValueError(
            f"a live session is already named {name!r} (pid {taken[0].pid}, in "
            f"{taken[0].cwd}{where}); pick another name, for instance {name!r} with a suffix"
        )
    page = read_ledger(name, ledger_dir=ledger_dir)
    owners = {e["name"] for e in session_entries(page["fields"]["sessions"])}
    if owners and name not in owners:
        raise ValueError(
            f"{name!r} would write the ledger {page['path']}, which belongs to "
            f"{', '.join(sorted(owners))} (the file name keeps only [A-Za-z0-9._-]); "
            "pick a name that differs in those characters"
        )


def _session_id_named(name: str, *, home=None) -> str:
    """The id of the one live session called ``name`` (``label`` or ``label@home``), in
    ``home`` and else on this machine's default home, or ``''``: never a guess between
    two. Never raises."""
    from crowsnest.registry import live_sessions

    label, _, in_home = name.partition("@")
    try:
        if in_home:
            # `label@home` names one home among several: read them all and keep that one,
            # as `tools.resolve` does, never the label alone (#410)
            from crowsnest import tools

            return tools.resolve(name, all_homes=True, exact=True).session_id
    except KeyError:
        return ""
    except Exception:  # noqa: BLE001 -- a lost id may not cost a session
        return ""
    try:
        for where in (home, None):
            ids = {s.session_id for s in live_sessions(home=where) if s.label == label}
            if ids:
                return ids.pop() if len(ids) == 1 else ""
    except Exception:  # noqa: BLE001 -- a lost id may not cost a session
        return ""
    return ""


def spawn(
    name: str,
    *,
    cwd: str,
    prompt: str = "",
    model: str | None = None,
    effort: str = "",
    remote_control: bool = True,
    spawner: Callable[..., None] | None = None,
    home: str | Path | None = None,
    profile: str = "",
    config: str | Path | None = None,
    wait: float = DFLT_WAIT,
    add_dirs: Sequence[str] = (),
    binary: str = "",
    lineage_path: str | Path | None = None,
    trust: bool = False,
    peek: Callable[[str], str] | None = None,
    permission_mode: str | None = None,
    press: Callable[[str, str], None] | None = None,
    close: Callable[[str], None] | None = None,
    resume: str = "",
    gate: Callable[..., object] | None = None,
    reports_to: str = "",
    auto_trust: Callable[[str | Path], str] | None = None,
    for_app: str = "",
    owner_asked: str = "",
    memory_max: str | None = None,
) -> dict:
    """Start a session named ``name`` in ``cwd``, and wait for the registry to see it.

    ``add_dirs`` are further directories the session is allowed to work in (a fleet
    manager gets every repository of its fleet this way).

    ``spawner`` is the seam: a callable ``(argv, *, cwd, name, home)`` that starts the
    built ``claude`` command line somewhere a person can find it -- ``argv[0]`` is the
    bare name unless the caller chose one, so a spawner resolves it for its own target
    (:func:`local_argv` does that for this machine) -- under the account
    ``home`` (``None``: the spawner's own) -- the default is :func:`default_spawner`'s
    pick, and :func:`child_env` and :func:`env_prefix` are what a spawner derives its
    environment with. ``xa spawn`` is the pointed replacement, adding hosts and a phone
    web UI; it gets the account as one path to translate, not a local environment.

    ``home`` is both the home whose registry is watched for the new session and the
    account it is started under; left out, both are the spawning session's own, so a
    crowsnest session on one account creates sessions on that account. ``profile`` names
    a home instead of spelling it (:func:`crowsnest.account.account_home`, which also
    reads ``$CROWSNEST_PROFILE``); giving both is an error. ``binary`` is the ``claude``
    to run; left out, each local spawner runs the one this session runs.

    ``reports_to`` names the session the new one reports to, when that is not the one
    spawning it; the ``spawn`` line keeps it, with where the session was started to work
    (``cwd``, ``add_dirs``, the permission mode), for ``crowsnest relations`` (#219).

    Returns ``{"name", "pid", "session_id", "session_url", "how", "home", "parent", "model"}``, ``model``
    being the one it was started on (:func:`pick_model`: ``''`` is the account's own) and ``home`` the
    account the session was started under (``""``: the spawning session's own). When the
    registry file never shows up within ``wait`` seconds, ``pid`` is ``0`` and ``how``
    says so -- the session may still be starting, or may have failed before it could
    register.

    ``parent`` is the session that asked for this one, and the reason it is here is that
    **this is the only moment anyone knows it for free**. Everything downstream -- the
    spawn graph on the report, ``crowsnest lineage``, "whose children are these six" --
    is recovery work if it is not written down now, so one ``spawn`` line goes into
    ``lineage.jsonl`` (:func:`crowsnest.lineage.record_spawn`; ``lineage_path`` is where,
    a test's ``tmp_path`` being why it is an argument), keeping the head of ``prompt``
    and the URLs and paths it names (:func:`crowsnest.lineage.brief_of`, #141). Its ``name`` is empty when this
    command was not run from inside a session -- the honest answer for a person at a shell
    prompt -- and the whole dict is ``{}`` only when the record could not be written.

    **Model.** ``model=None`` (the default) is ``spawn_model`` from the config file, else
    :data:`DFLT_SPAWN_MODEL`; ``''`` passes no ``--model``, so the account's settings
    decide, as every spawn did before #160.

    **Permissions.** ``permission_mode`` picks the new session's permission mode;
    ``None`` (the default) means the spawning session's own mode, else -- from outside
    any session -- the config file's ``spawn_permission_mode``, else claude's default
    (:func:`pick_permission_mode`). A
    session spawned by one running with ``--dangerously-skip-permissions`` therefore
    starts that way too, exactly as before this was a choice; ``'bypass'`` asks for it
    outright.

    **Trust.** A folder the account has never opened stops the new session at Claude
    Code's workspace trust dialog, where it never registers. With one of this module's
    own spawners, ``cwd`` and every ``add_dirs`` entry are checked first
    (:func:`trusted`) and an untrusted one raises :class:`UntrustedFolder` naming it and
    the one-time fix. ``trust=True`` -- only ever a person's explicit flag -- records the
    folders as trusted instead. So does ``auto_trust`` (``(folder) -> reason``, ``""``
    for none; default :func:`crowsnest.autotrust.checker` over the config file's
    ``[trust]`` table, off unless the person named trust roots, #559) for each folder
    it vouches for, and for the dialog in the pane when it vouches for ``cwd``. A
    caller's ``spawner`` is not checked: it may run
    elsewhere, where this machine's record says nothing. When the registry never sees the
    session, ``peek`` (``(name) -> str``; tmux's pane by default) says what it displays,
    and ``how`` carries that.

    A name that a live session already carries is refused (``ValueError``): the name is
    the address for everything after -- ``show``, ``open``, a message -- and two sessions
    behind one name make all of them ambiguous, and write one ledger. Every configured
    home is checked, not only the one the session starts in (crowsnest#42). So is a name
    whose ledger file already belongs to a *different* name (``cn/xa`` and ``cn:xa``
    share ``cn-xa.md``). Pick another, a suffix will do.

    **Memory.** ``gate`` (``(name, *, home, config)``) runs before anything starts and
    raises to refuse; the default, with one of this module's own spawners, is
    :func:`crowsnest.guard.gate` (a session cap and a ``MemAvailable`` floor, from the
    config file's ``[guard]``). A caller's ``spawner`` is gated only by a ``gate`` it
    passes. Once the session registers, its process gets its OOM tier at once
    (:func:`crowsnest.guard.tier_of`) rather than at the guard's next tick.

    ``memory_max`` (``"8G"``) is a hard limit on the session and all it starts, held by
    the kernel (:mod:`crowsnest.memlimit`, #723): what goes over it is stopped, and
    nothing outside the session is touched. Left out, :func:`pick_memory_max` decides.
    Where the limit cannot hold (no Linux systemd) the spawn is refused. A caller's
    ``spawner`` cannot take one: it may start the session on another machine.

    ``resume`` continues that session id instead of starting a new one: same transcript,
    same Remote Control link (measured, #171), ``prompt`` its next message.

    **A machine that serves apps.** With one of this module's own spawners, whatever the
    ``gate``, a new session on a machine whose ``[guard] serves_apps`` is true is refused
    unless ``for_app`` (what it services) or ``owner_asked`` (the owner's words) says why
    it runs there: :func:`crowsnest.guard.app_server_gate`. A resume restores a session
    that already ran and is not asked. Each reason given is recorded on the ``spawn``
    line's ``work``.
    """
    home = account_home(home=home, profile=profile, config=config)
    if spawner is not None and memory_max:
        raise ValueError("memory_max needs one of crowsnest's own spawners")
    limit = (
        pick_memory_max(
            memory_max,
            resume=resume,
            name=name,
            config=config,
            lineage_path=lineage_path,
        )
        if spawner is None
        else 0
    )
    _refuse_taken_name(name, home=home, config=config)
    if spawner is None and not resume:
        # The machine's role, apart from the memory gate: a caller's own gate= (revive's
        # restart gate) must not skip it.
        from crowsnest.guard import app_server_gate

        app_server_gate(name, for_app=for_app, owner_asked=owner_asked, config=config)
    if gate is None and spawner is None:
        from crowsnest.guard import gate
    if gate is not None:
        gate(name, home=home, config=config)
    before: list[str] = []
    if limit:
        from crowsnest.memlimit import checked_scope

        before = checked_scope(limit)
    how = "custom"
    builtin = spawner is None
    if spawner is None:
        spawner, how = default_spawner()
        if spawner in _BUILTIN_SPAWNERS:
            # Ours alone are told which config file names the launcher. The seam's
            # signature stays `(argv, *, cwd, name, home)`, so nothing else -- a
            # caller's spawner, a replaced `default_spawner` -- is handed a keyword it
            # never asked for. Anything else resolves its own binary for its own target.
            spawner = partial(spawner, config=config, before=before)
        elif limit:
            raise ValueError(f"the {how} spawner cannot hold a session to a memory limit")
    vouched: dict[str, str] = {}
    if builtin and auto_trust is None and not trust:
        auto_trust = _trust_checker(config)

    def vouch(folder: str | Path) -> str:
        """Why ``auto_trust`` trusts ``folder`` (asked once per folder), ``""`` if not."""
        if trust or auto_trust is None:
            return ""
        key = str(folder)
        if key not in vouched:
            vouched[key] = auto_trust(folder)
        return vouched[key]

    def answers(dialog: StartupDialog) -> bool:
        """Whether a startup dialog in the pane may be answered: all with ``--trust``;
        otherwise the trust dialog for a vouched ``cwd``, the add-directory one when
        every ``add_dirs`` folder is vouched for, never the external-imports one."""
        if trust:
            return True
        if dialog.name == "trust":
            return bool(vouch(cwd))
        if dialog.name == "add directory":
            return bool(add_dirs) and all(vouch(d) for d in add_dirs)
        return False

    if builtin:
        for folder in (cwd, *add_dirs):
            if trusted(folder, home=home) is False:
                if trust or vouch(folder):
                    _accept_trust(folder, home=home)
                    continue
                raise UntrustedFolder(
                    f"{folder} is not trusted for this account, so the session would "
                    "stop at Claude Code's trust dialog and never register. Open it "
                    f"once by hand (`cd {folder} && claude`, accept the dialog), or "
                    "pass --trust to record it as trusted."
                )
    if builtin and not resume:
        pending = unapproved_mcp_servers(cwd, home=home)
        if pending:
            raise McpServerPrompt(
                f"{cwd} holds project MCP server(s) this account has not decided on "
                f"({', '.join(pending)}), so the session would stop at Claude Code's "
                "new-MCP-server dialog and never register. A spawn never approves an MCP "
                f"server: open the folder once by hand (`cd {cwd} && claude`) and answer "
                "it, or remove the project's .mcp.json."
            )
    model_source = "explicit" if model is not None else "default"
    effort_source = "explicit" if effort else "default"
    if resume:
        # A resumed session keeps what it ran on; unknown means omit, never ours.
        was = original_record(resume, cwd=str(cwd), home=home, lineage_path=lineage_path)
        if model is None:
            model, model_source = was["model"], was["source"] or "none"
        if not effort:
            effort = was["effort"]
            effort_source = was["source"] if effort else "none"
    argv = claude_argv(
        name,
        prompt=prompt,
        model=(model := pick_model(model, config=config)),
        effort=effort,
        remote_control=remote_control,
        add_dirs=add_dirs,
        binary=binary,
        permission_mode=(mode := pick_permission_mode(permission_mode, config=config)),
        resume=resume,
    )
    if how == "tmux" and builtin and tmux_session_exists(name):
        raise ValueError(
            f"a tmux session named {name!r} already exists: a slow earlier start may "
            "still be registering (look with `crowsnest sessions`, or `tmux attach -t "
            f"{name}`), so starting another would make two. Pick another name, or close "
            "that tmux session first."
        )
    spawner(argv, cwd=cwd, name=name, home=home)
    where = str(home) if home is not None else ""
    reader = peek or (_tmux_peek if how == "tmux" else None)
    press = press or (_tmux_press if how == "tmux" else None)
    close = close or (_tmux_close if how == "tmux" else None)
    keys_sent: dict[str, int] = {}

    def answer_dialog() -> bool:
        """Send the next key to a dialog the pane shows; whether one is showing."""
        pane = reader(name)
        if mcp_prompt(pane):
            if close is not None:
                close(name)
            raise McpServerPrompt(
                f"session {name!r} stopped at Claude Code's new-MCP-server dialog for "
                f"{cwd}"
                + (" and was closed" if close is not None else ", where it still waits")
                + ". A spawn never approves an MCP server: open the folder once by hand "
                f"(`cd {cwd} && claude`) and answer it, or remove the project's .mcp.json."
            )
        shown = startup_dialog(pane)
        if shown is None:
            return False
        dialog, key = shown
        if not answers(dialog):
            if close is not None:
                close(name)
            raise UntrustedFolder(
                f"session {name!r} stopped at Claude Code's {dialog.name} dialog for "
                f"{cwd}"
                + (" and was closed" if close is not None else ", where it still waits")
                + f". Open it once by hand (`cd {cwd} && claude`, {dialog.fix}), "
                "or spawn again with --trust."
            )
        if keys_sent.get(dialog.name, 0) < _MAX_DIALOG_KEYS:
            keys_sent[dialog.name] = keys_sent.get(dialog.name, 0) + 1
            press(name, key)
        return True

    watch = builtin and reader is not None and press is not None
    deadline = time.monotonic() + wait
    found = _find_by_name(
        name, home=home, wait=wait, on_poll=answer_dialog if watch else None
    )
    # Registered is not settled: a dialog can follow the one that held registration up
    # (trust, then external imports), so the pane is watched until it shows none.
    while watch and found is not None and answer_dialog():
        if time.monotonic() >= deadline:
            break
        time.sleep(_POLL_INTERVAL)
    # Recorded whether or not the registry saw it: a session that started slowly still
    # has a parent, and the name is the key the edge is kept under either way.
    # `home` is the *new* session's account; the caller is registered in its own, so
    # `record_spawn` is deliberately not told one. Passing the target's would make
    # `--profile` record an 8-character session-id prefix as the parent.
    from crowsnest.lineage import record_spawn

    record = record_spawn(
        name,
        child_session_id=found.session_id if found else "",
        project=Path(cwd).name if cwd else "",
        lineage_path=lineage_path,
        brief=prompt,
        # Only what is known: a '' (account default) must not read as a deliberate
        # choice to the next resume (see lineage.unrecorded_since).
        model=model or None,
        effort=effort or None,
        # Where it was started to work and whom it reports to (#219): the relations
        # graph keeps a session's folders after it exits, and draws `reports_to`.
        # A custom spawner may start it on another host: its paths are kept as given.
        work={
            "cwd": str(getattr(found, "cwd", "") or cwd),
            "add_dirs": [
                str((Path(cwd) / d).resolve()) if builtin and cwd else str(d)
                for d in add_dirs
            ],
            "permission_mode": mode or "",
            # Only when given: these fields are stored data, and an old line has none.
            **({"memory_max": str(limit)} if limit else {}),
            **{
                k: v.strip()
                for k, v in (("for_app", for_app), ("owner_asked", owner_asked))
                if v.strip()
            },
        },
        reports_to=reports_to,
        reports_to_id=_session_id_named(reports_to, home=home) if reports_to else "",
    )
    parent = record.get("parent", {}) if record else {}
    if found is not None and builtin:
        _set_tier(found, config=config)
    if found is None:
        shown = pane_state(reader(name)) if reader else ""
        # The tmux session outlives a slow registration: say so, so a caller waits or
        # looks instead of retrying under the same name (#227).
        started = bool(how == "tmux" and builtin and tmux_session_exists(name))
        return {
            "started": started,
            "name": name,
            "pid": 0,
            "session_id": "",
            "how": f"{how}: no registry file for {name!r} within {wait:.0f}s"
            + (
                f"; started in tmux session {name!r}, not registered yet: do not retry, "
                "it may still register"
                if started
                else ""
            )
            + (
                f"; the session is showing {shown}"
                if shown
                else "; nothing is showing"
                + (
                    " (the tmux session is gone: claude likely exited at startup -- "
                    f"run `{shlex.join(argv[: -2 if prompt else None])}` by hand to see why)"
                    if how == "tmux" and reader
                    else ""
                )
            ),
            "home": where,
            "parent": parent,
            "model": model,
            "effort": effort,
            "model_source": model_source,
            "effort_source": effort_source,
        }
    return {
        "name": name,
        "pid": found.pid,
        "session_id": found.session_id,
        "session_url": found.session_url,
        "how": how,
        "home": where,
        "parent": parent,
        "model": model,
        "effort": effort,
        "model_source": model_source,
        "effort_source": effort_source,
        **({"memory_max": limit} if limit else {}),
    }
