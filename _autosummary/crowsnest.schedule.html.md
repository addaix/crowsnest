# crowsnest.schedule

Scheduled sessions: a named session started on a calendar, by whenthen (#225).

Some recurring work needs an agent, not a command: a weekly review round, say. whenthen
(the fleet’s durable scheduler) owns *when*: one launchd or cron clock, run records,
catch-up after sleep. crowsnest owns *what a run is*: a `crowsnest spawn NAME --scheduled`
command, which

- names each run `NAME-YYYYMMDD-HHMM` ([`run_name()`](#crowsnest.schedule.run_name)), so runs never collide and the
  roster shows which run is which;
- starts nothing (exit [`EX_SKIPPED`](#crowsnest.schedule.EX_SKIPPED), so whenthen records the run as failed and it
  shows) while an earlier run of the same schedule is still at work or waiting on its
  person, or while [`MAX_LIVE`](#crowsnest.schedule.MAX_LIVE) runs of it are open at all ([`blocked()`](#crowsnest.schedule.blocked)). An
  earlier run that finished and sits idle does not block the next: a Claude Code
  session never exits on its own, and the schedule must not stop after its first run;
- carries what was decided when the schedule was made: the account (`--home`) and the
  permission mode, since a scheduled run has neither a `CLAUDE_CONFIG_DIR` nor a
  spawning session to inherit them from. The machine’s own cap (`guard.gate`, exit 75)
  still applies on top.

A run is found afterwards as a roster row named `NAME-...`, by its whenthen run record
(`whenthen runs schedule-NAME`, whose log holds the spawn’s printed row), and by
[`schedules()`](#crowsnest.schedule.schedules), which lists each schedule with its last run and its open runs.

Seam: `scheduler=`, the same whenthen-shaped object as [`crowsnest.standing`](crowsnest.standing.html.md#module-crowsnest.standing).

### Module Attributes

| [`PREFIX`](#crowsnest.schedule.PREFIX)         | The prefix of the whenthen jobs [`add()`](#crowsnest.schedule.add) names.    |
|-----------------------------------------------------------------|--------------------------------------------------------------------------------------------------|
| [`TIMEOUT`](#crowsnest.schedule.TIMEOUT)        | spawn waits for the session to register.                                                         |
| [`SCHEDULED_WAIT`](#crowsnest.schedule.SCHEDULED_WAIT) | a cold start from launchd (a new tmux server, MCP servers) takes longer than an interactive one. |
| [`MAX_LIVE`](#crowsnest.schedule.MAX_LIVE)       | Open runs of one schedule past which no new run starts, idle ones included.                      |
| [`EX_SKIPPED`](#crowsnest.schedule.EX_SKIPPED)     | non-zero, so whenthen records it as failed.                                                      |

### Functions

| [`add`](#crowsnest.schedule.add)(name, \*, cwd, prompt[, every, cron, ...])   | Start session `name` in `cwd` with `prompt` every `every` (or on `cron`).         |
|---------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`blocked`](#crowsnest.schedule.blocked)(name, sessions, \*[, max_live])          | Why no new run of `name` should start now, or `None`.                             |
| [`check_name`](#crowsnest.schedule.check_name)(name)                                 | `name` if a run name built from it can be a session name and read back.           |
| [`is_run_of`](#crowsnest.schedule.is_run_of)(label, name)                           | Whether a session label is a run of schedule `name` (or the bare name itself).    |
| [`job_name`](#crowsnest.schedule.job_name)(name)                                   | The whenthen job of schedule `name`; an existing job name is kept as it is.       |
| [`open_runs`](#crowsnest.schedule.open_runs)(name, sessions)                        | The live sessions that are runs of `name`: `[{label, status}]`.                   |
| [`remove`](#crowsnest.schedule.remove)(name, \*[, scheduler])                    | Stop schedule `name` (or its job, `schedule-NAME`); whenthen keeps it aside.      |
| [`run_name`](#crowsnest.schedule.run_name)(name, \*[, now])                        | The name of one run of schedule `name`, stamped with the local time.              |
| [`schedule_of`](#crowsnest.schedule.schedule_of)(shown, \*[, runs, sessions_of])      | A schedule's row from whenthen's `show` of one job, or `None` if not one.         |
| [`schedules`](#crowsnest.schedule.schedules)(\*[, scheduler, sessions_of])          | Every scheduled session whenthen keeps on this machine, by name.                  |
| [`spawn_argv`](#crowsnest.schedule.spawn_argv)(name, \*, cwd, prompt[, home, ...])   | The command one run executes.                                                     |
| [`target_of`](#crowsnest.schedule.target_of)(argv)                                  | The schedule a `crowsnest spawn NAME --scheduled` command line runs, else `None`. |

### crowsnest.schedule.EX_SKIPPED *= 79*

non-zero, so whenthen records it as failed.

* **Type:**
  The exit of a run that started nothing

### crowsnest.schedule.MAX_LIVE *= 2*

Open runs of one schedule past which no new run starts, idle ones included.

### crowsnest.schedule.PREFIX *= 'schedule-'*

The prefix of the whenthen jobs [`add()`](#crowsnest.schedule.add) names.

### crowsnest.schedule.SCHEDULED_WAIT *= 180.0*

a cold start from
launchd (a new tmux server, MCP servers) takes longer than an interactive one.

* **Type:**
  How long a scheduled spawn waits for its session to register

### crowsnest.schedule.TIMEOUT *= '15m'*

spawn waits for the session to register.

* **Type:**
  How long a run’s command may take

### crowsnest.schedule.add(name, `*`, cwd, prompt, every='', cron='', home='', permission_mode=None, model=None, effort='', add_dirs='', confirmed_by='', max_live=0, for_app='', owner_asked='', replace=False, dry_run=False, scheduler=None, binary='crowsnest')

Start session `name` in `cwd` with `prompt` every `every` (or on `cron`).
`max_live` (0: [`MAX_LIVE`](#crowsnest.schedule.MAX_LIVE)) caps the runs open at once.

A schedule starts an agent unattended, so a real one (not `dry_run`) needs
`confirmed_by`: who asked for it. Returns whenthen’s answer (`echo`,
`warnings`, with [`crowsnest.standing.job_notes()`](crowsnest.standing.html.md#crowsnest.standing.job_notes)) plus `name` and `job`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.schedule.blocked(name, sessions, `*`, max_live=2)

Why no new run of `name` should start now, or `None`.

```pycon
>>> s = lambda label, status: {'label': label, 'status': status}
>>> blocked('w', [s('w-20261130-0900', 'idle')]) is None
True
>>> blocked('w', [s('w-20261130-0900', 'waiting')])
'w-20261130-0900, an earlier run of w, is still waiting'
>>> blocked('w', [s('w-20261123-0900', 'idle'), s('w-20261130-0900', 'idle')])
'2 runs of w are still open (w-20261123-0900, w-20261130-0900); close the finished ones'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.schedule.check_name(name)

`name` if a run name built from it can be a session name and read back.

```pycon
>>> check_name('weekly-review')
'weekly-review'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.schedule.is_run_of(label, name)

Whether a session label is a run of schedule `name` (or the bare name itself).

```pycon
>>> is_run_of('weekly-review-20261207-0900', 'weekly-review')
True
>>> is_run_of('weekly-review', 'weekly-review')
True
>>> is_run_of('weekly-review-notes', 'weekly-review')
False
>>> is_run_of('weekly-20261207-0900', 'weekly-review')
False
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.schedule.job_name(name)

The whenthen job of schedule `name`; an existing job name is kept as it is.

```pycon
>>> job_name('Weekly Review')
'schedule-weekly-review'
>>> job_name('schedule-weekly-review')
'schedule-weekly-review'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.schedule.open_runs(name, sessions)

The live sessions that are runs of `name`: `[{label, status}]`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.schedule.remove(name, `*`, scheduler=None)

Stop schedule `name` (or its job, `schedule-NAME`); whenthen keeps it aside.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.schedule.run_name(name, `*`, now=None)

The name of one run of schedule `name`, stamped with the local time.

```pycon
>>> run_name('weekly-review', now=datetime(2026, 12, 7, 9, 0))
'weekly-review-20261207-0900'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.schedule.schedule_of(shown, \*, runs=None, sessions_of=<function <lambda>>)

A schedule’s row from whenthen’s `show` of one job, or `None` if not one.

`sessions_of(home)` gives the live sessions of the home the schedule runs in
(`None`: the default one), for the row’s `open_runs`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.schedule.schedules(\*, scheduler=None, sessions_of=<function <lambda>>)

Every scheduled session whenthen keeps on this machine, by name.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.schedule.spawn_argv(name, `*`, cwd, prompt, home='', permission_mode=None, model=None, effort='', add_dirs='', max_live=0, for_app='', owner_asked='', binary='crowsnest')

The command one run executes. Values are joined to their flags. `max_live` (0:
[`MAX_LIVE`](#crowsnest.schedule.MAX_LIVE)) is how many runs may be open at once (#375).

```pycon
>>> spawn_argv('weekly-review', cwd='/w', prompt='-review', home='/h',
...            permission_mode='')
['crowsnest', 'spawn', 'weekly-review', '--scheduled', '--cwd=/w', '--home=/h',
 '--permission-mode=', '--prompt=-review']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.schedule.target_of(argv)

The schedule a `crowsnest spawn NAME --scheduled` command line runs, else `None`.

```pycon
>>> target_of(['/bin/crowsnest', 'spawn', 'w', '--scheduled', '--cwd=/x'])
'w'
>>> target_of(['/bin/crowsnest', 'spawn', 'w', '--cwd=/x']) is None
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)
