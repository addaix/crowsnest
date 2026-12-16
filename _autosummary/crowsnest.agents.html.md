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

| [`blocked`](#crowsnest.agents.blocked)(entries, \*[, home])              | The background sessions waiting on the person, as `{name, session_id, cwd, state, started_at, attach}` (`started_at` in epoch seconds), longest waiting first.   |
|--------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`blocked_background`](#crowsnest.agents.blocked_background)(\*\*read_kw)           | [`blocked()`](#crowsnest.agents.blocked) over [`read()`](#crowsnest.agents.read); `None` when the command cannot be read. |
| [`blocked_in_homes`](#crowsnest.agents.blocked_in_homes)([homes])                 | [`blocked()`](#crowsnest.agents.blocked) over every local home (`claude agents` reads one account at a time); `None` when none could be read.  |
| [`read`](#crowsnest.agents.read)(\*[, binary, runner, timeout, home]) | The entries of `claude agents --json`, or `None` when they cannot be read.                                                                                       |

### crowsnest.agents.WAITING_STATES *= ('blocked', 'failed')*

The states of a background session that wait on the person.

### crowsnest.agents.blocked(entries, `*`, home=None)

The background sessions waiting on the person, as `{name, session_id, cwd, state,
started_at, attach}` (`started_at` in epoch seconds), longest waiting first.

An entry that is not a background one, is in another state, or lacks its name and id
is left out. `home` (a [`crowsnest.config.Home`](crowsnest.config.html.md#crowsnest.config.Home)) marks the entries of another
account: each gets `home` (its name) and an `attach` that names that account’s
config directory, since `claude attach` would otherwise look in the pasting
terminal’s own.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.agents.blocked_background(\*\*read_kw)

[`blocked()`](#crowsnest.agents.blocked) over [`read()`](#crowsnest.agents.read); `None` when the command cannot be read.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.agents.blocked_in_homes(homes=None, \*\*read_kw)

[`blocked()`](#crowsnest.agents.blocked) over every local home (`claude agents` reads one account at a
time); `None` when none could be read. A home that cannot be read is left out, a
remote one (a synced copy: its processes are not here) and a folder that does not
exist are never asked (the command would create it), and a session listed by two
homes is listed once. `homes` defaults to the config file’s, else the default home.

```pycon
>>> blocked_in_homes([]) is None
True
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.agents.read(\*, binary=None, runner=<function \_run>, timeout=15.0, home=None)

The entries of `claude agents --json`, or `None` when they cannot be read.

`home` is another account’s config directory: the command reads the account it runs
under, so a background session of another home is seen only through that home. The
`runner` then gets `home=` too (one that takes none yields `None`). It *runs*
`claude` under that home, which may create files there.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)
