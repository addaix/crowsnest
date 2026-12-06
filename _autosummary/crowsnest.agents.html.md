# crowsnest.agents

Background sessions that wait on the person but hold no process (#187).

`claude agents --json` is the supported way to read session state from outside Claude
Code. A background session (`claude --bg`) whose process exited while it was `blocked`
has no entry in the live-process registry, so the roster never showed it: a session that
waits on the person and is invisible is the case the roster exists to prevent. This module
reads that command and keeps those entries only. Interactive sessions stay with the
registry reader.

Agent view is a research preview, so nothing here trusts a shape: a command that is
missing, fails, times out or prints something else yields `None` (not “no sessions”), and
an entry missing a field it needs is skipped. The `runner=` seam (`argv, timeout -> str`)
stands for the command, so tests and another host’s reader replace it.

```pycon
>>> blocked([{"kind": "background", "state": "blocked", "name": "n", "sessionId": "s",
...           "cwd": "/w", "startedAt": 1_700_000_000_000}])[0]["attach"]
'claude attach n'
```

### Module Attributes

| [`WAITING_STATES`](#crowsnest.agents.WAITING_STATES)   | The states of a background session that wait on the person.   |
|-------------------------------------------------------------------|---------------------------------------------------------------|

### Functions

| [`blocked`](#crowsnest.agents.blocked)(entries)                    | The background sessions waiting on the person, as `{name, session_id, cwd, state, started_at, attach}` (`started_at` in epoch seconds), longest waiting first.   |
|--------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`blocked_background`](#crowsnest.agents.blocked_background)(\*\*read_kw)     | [`blocked()`](#crowsnest.agents.blocked) over [`read()`](#crowsnest.agents.read); `None` when the command cannot be read. |
| [`read`](#crowsnest.agents.read)(\*[, binary, runner, timeout]) | The entries of `claude agents --json`, or `None` when they cannot be read.                                                                                       |

### crowsnest.agents.WAITING_STATES *= ('blocked', 'failed')*

The states of a background session that wait on the person.

### crowsnest.agents.blocked(entries)

The background sessions waiting on the person, as `{name, session_id, cwd, state,
started_at, attach}` (`started_at` in epoch seconds), longest waiting first.

An entry that is not a background one, is in another state, or lacks its name and id
is left out.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.agents.blocked_background(\*\*read_kw)

[`blocked()`](#crowsnest.agents.blocked) over [`read()`](#crowsnest.agents.read); `None` when the command cannot be read.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.agents.read(\*, binary=None, runner=<function \_run>, timeout=15.0)

The entries of `claude agents --json`, or `None` when they cannot be read.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)
