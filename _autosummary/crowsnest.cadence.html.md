# crowsnest.cadence

A cadence: requests gathered, then one command run for all of them at most once a window.

The deploying platform repository deployed 373 times in 31 days, 46% of them less than
10 minutes after the previous one, because every session that merged ran its own deploy.
Coalesced into 30-minute windows the same month needs 174 (#304). A cadence is that
coalescing, and nothing else: it does not know what a deploy is.

Request
: A session that owes the command runs `crowsnest cadence request <name> <item>...`
  ([`request()`](#crowsnest.cadence.request)) instead of running it. The item is what it owes (an app name, or
  [`ALL`](#crowsnest.cadence.ALL) for everything). Off, the request is refused and the session runs its
  own command, as before the cadence existed.

Tick
: A timer runs `crowsnest cadence tick <name>` ([`tick()`](#crowsnest.cadence.tick)). When requests are
  pending and the last run is at least `window_minutes` old, it runs the configured
  command once for the union: `command` with `{item}` for a single item,
  `command_all` (a full deploy) for several or for [`ALL`](#crowsnest.cadence.ALL). The command is the
  same one a session would have run, so whatever it guarantees (a deploy’s lock, its
  lockfile and rollback) is unchanged; the cadence only decides when.

Failure
: A run that fails keeps its requests pending and is retried once a window, up to
  [`RETRIES`](#crowsnest.cadence.RETRIES) times (a deploy lock held elsewhere, a network blip), then held,
  with one notice through `notify=`, until a newer request arrives (which may carry
  the fix) or a person runs `tick --now`: a broken command is not repeated forever,
  and the requests it holds are never dropped without a word. A run that outlives its
  timeout is ended as a whole process group (SIGTERM, then SIGKILL), so a timed-out
  command never runs on beside the next one.

The switch
: One file per cadence under the data directory, `crowsnest cadence on|off <name>`.
  The `[cadence.<name>]` table in the config file says how; the switch says whether.

Status is a queue document ([`crowsnest.queues`](crowsnest.queues.html.md#module-crowsnest.queues), `cadence-<name>`); each run’s
output is kept under `data_dir()/cadence/<name>/runs/`. Seams: `runner=`
(`(argv_text, *, env, timeout, log) -> returncode`, default a shell),
`notify=` (`(title, body) -> bool`, default the `[guard] notify` push),
`state_dir=`, `queues_dir=`.

### Module Attributes

| [`ALL`](#crowsnest.cadence.ALL)     | always runs `command_all`.                                                   |
|----------------------------------------------------------|------------------------------------------------------------------------------|
| [`RETRIES`](#crowsnest.cadence.RETRIES) | Retries of a failed run, one a window, before the cadence holds and says so. |
| [`GRACE_S`](#crowsnest.cadence.GRACE_S) | Seconds a timed-out run's process group has between SIGTERM and SIGKILL.     |

### Functions

| [`command_for`](#crowsnest.cadence.command_for)(items, settings)                   | The command lines one run executes for `items`.                                                                                  |
|-------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------|
| [`end_group`](#crowsnest.cadence.end_group)(proc)                                | End a run's whole process group: SIGTERM, then SIGKILL after a grace period (the shell alone where there are no process groups). |
| [`is_on`](#crowsnest.cadence.is_on)(name, \*[, state_dir])                   | Whether cadence `name` is switched on (no switch file: off).                                                                     |
| [`pending`](#crowsnest.cadence.pending)(name, \*[, state_dir])                 | The requests not yet covered by a successful run, oldest first.                                                                  |
| [`request`](#crowsnest.cadence.request)(name, items, \*[, by, state_dir, ...]) | Ask cadence `name` to run for `items`; `{"accepted", "why", "due"}`.                                                             |
| [`switch`](#crowsnest.cadence.switch)(name, on, \*[, state_dir])              | Switch cadence `name` on or off.                                                                                                 |
| [`tick`](#crowsnest.cadence.tick)(name, \*[, now_please, settings, ...])    | Run cadence `name` once if it is due; what it did, JSON-able.                                                                    |

### crowsnest.cadence.ALL *= '\*'*

always runs `command_all`.

* **Type:**
  The item that means “everything”

### crowsnest.cadence.GRACE_S *= 30*

Seconds a timed-out run’s process group has between SIGTERM and SIGKILL.

### crowsnest.cadence.RETRIES *= 3*

Retries of a failed run, one a window, before the cadence holds and says so.

### crowsnest.cadence.command_for(items, settings)

The command lines one run executes for `items`.

One item and a `command`: that command for it. Several, or [`ALL`](#crowsnest.cadence.ALL):
`command_all` once, else `command` once per item.

```pycon
>>> s = CadenceSettings(command='deploy --app {item}', command_all='deploy')
>>> command_for(['a'], s), command_for(['b', 'a', 'a'], s), command_for(['*'], s)
(['deploy --app a'], ['deploy'], ['deploy'])
>>> command_for(['b', 'a'], CadenceSettings(command='deploy --app {item}'))
['deploy --app a', 'deploy --app b']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.cadence.end_group(proc)

End a run’s whole process group: SIGTERM, then SIGKILL after a grace period
(the shell alone where there are no process groups).

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.cadence.is_on(name, `*`, state_dir=None)

Whether cadence `name` is switched on (no switch file: off).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.cadence.pending(name, `*`, state_dir=None)

The requests not yet covered by a successful run, oldest first.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.cadence.request(name, items, `*`, by='', state_dir=None, settings=None, now=None)

Ask cadence `name` to run for `items`; `{"accepted", "why", "due"}`.

Refused when the cadence is off, or this machine’s config has no command for it:
then the requester runs its own command.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.cadence.switch(name, on, `*`, state_dir=None)

Switch cadence `name` on or off. Off leaves pending requests where they are,
and says how many: their owners deploy themselves from now on.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.cadence.tick(name, \*, now_please=False, settings=None, runner=<function \_shell>, notify=<function \_dflt_notify>, now=None, state_dir=None, queues_dir=None)

Run cadence `name` once if it is due; what it did, JSON-able.

`state` is `off`, `busy`, `idle`, `waiting`, `failed` or `ran`.
`now_please` ignores the window and a held failure (a person asked).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
