# crowsnest.standing

Standing watches: a session’s recurring prompt, kept by whenthen instead of the session.

A session told “keep the watch running until I say otherwise” used to keep it with a
session-only `CronCreate` job. That job lives in the session’s memory: it was lost after
about 31 hours (a context compaction), and recurring ones expire after 7 days anyway,
with nothing to say it had stopped (#245).

A standing watch is a whenthen job (the fleet’s durable scheduler: one launchd or cron
clock, run records, catch-up after sleep) whose command is `crowsnest tell <session>
--exact --busy-ok --text <prompt>`. whenthen owns *when*; crowsnest owns the delivery
([`crowsnest.switchboard.tell()`](crowsnest.switchboard.html.md#crowsnest.switchboard.tell), so the session’s `crossSessionInbound` setting
still decides) and the reading ([`watches()`](#crowsnest.standing.watches)): each watch, its target, its last good
run and whether it is overdue.

The watch follows the session’s *name*, on purpose: a lookout revived by its watchdog
keeps its name, and its watch keeps reaching it. `--exact` makes a tick refuse a name
that only begins another session’s, rather than reach the wrong one.

Any whenthen job whose command is a `crowsnest tell` is read as a watch, so one added
by hand (`whenthen add ... --command "crowsnest tell ..."`, as whenthen’s agent-tasks
reference teaches) shows up too; [`add()`](#crowsnest.standing.add) only names it `standing-<session>[-label]`.

Seam: `scheduler=`, an object with whenthen’s `add`/`ls`/`show`/`rm` (and,
optionally, `runs`) functions
(default: the `whenthen` module, imported only when used; the `schedule` extra).

### Module Attributes

| [`PREFIX`](#crowsnest.standing.PREFIX)             | The prefix of the jobs [`add()`](#crowsnest.standing.add) names.                                                 |
|---------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------|
| [`SENDER`](#crowsnest.standing.SENDER)             | Who a tick says it is from, as the session reads it.                                                                                 |
| [`MIN_GRACE`](#crowsnest.standing.MIN_GRACE)          | a clock that fires each minute, a Mac that slept through a tick and caught up.                                                       |
| [`GRACE_SHARE`](#crowsnest.standing.GRACE_SHARE)        | a 2h watch is overdue after 3h without a good run.                                                                                   |
| [`RUNS_READ`](#crowsnest.standing.RUNS_READ)          | `show` gives three, and three refused ticks (a session waiting on its person) would hide an older success.                           |
| [`COMPACT_REMINDER`](#crowsnest.standing.COMPACT_REMINDER)   | What a compacted session is told about the timers a compaction may have lost (#373).                                                 |
| [`TICK_RETRIES`](#crowsnest.standing.TICK_RETRIES)       | the session waits on its person) is tried again this many times within its period, so a watch is not lost for a whole period (#373). |
| [`TICK_RETRY_ON`](#crowsnest.standing.TICK_RETRY_ON)      | `crowsnest tell` exits 2 when it was refused and sent nothing (the session waiting on its person, not found).                        |
| [`TICK_RETRY_AFTER_S`](#crowsnest.standing.TICK_RETRY_AFTER_S) | The longest wait before such a retry; a short period waits a third of itself instead.                                                |

### Functions

| [`add`](#crowsnest.standing.add)(session, text, \*, every[, label, home, ...])   | Keep a standing watch: tell `session` `text` every `every` (`30m`, `2h`).                                                                                                                                                                                                           |
|------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`compact_note`](#crowsnest.standing.compact_note)(session, \*[, scheduler, now])         | What a `SessionStart` hook on `compact` tells `session`: its standing watches (which survive a compaction) and [`COMPACT_REMINDER`](#crowsnest.standing.COMPACT_REMINDER); `""` when it has none or whenthen cannot be read, so a session without watches is told nothing.   |
| [`crowsnest_args`](#crowsnest.standing.crowsnest_args)(argv)                                | The arguments after `crowsnest` in a command line that runs it, else `None`.                                                                                                                                                                                                        |
| [`dflt_scheduler`](#crowsnest.standing.dflt_scheduler)([what])                              | The `whenthen` module, or an error saying how to get it.                                                                                                                                                                                                                            |
| [`grace_of`](#crowsnest.standing.grace_of)(period)                                    | How late a good run may be before the watch counts as overdue.                                                                                                                                                                                                                      |
| [`home_of`](#crowsnest.standing.home_of)(argv)                                       | The Claude Code home a watch's tick pins (`--home`), `""` when none.                                                                                                                                                                                                                |
| [`job_name`](#crowsnest.standing.job_name)(session[, label])                          | The whenthen job name of a session's standing watch.                                                                                                                                                                                                                                |
| [`job_notes`](#crowsnest.standing.job_notes)(program, scheduler, \*[, running])        | What the person adding a job should know of its runs: that `program` may move, that it is not the crowsnest they are running (`running`, default [`running_program()`](#crowsnest.standing.running_program)), and that nothing would report its failures.                   |
| [`job_rows`](#crowsnest.standing.job_rows)(scheduler, row_of)                         | `row_of(shown, runs)` for every whenthen job it does not return `None` for.                                                                                                                                                                                                         |
| [`last_ok`](#crowsnest.standing.last_ok)(runs)                                       | When the newest successful run started (whenthen's runs come newest first).                                                                                                                                                                                                         |
| [`lasting_program`](#crowsnest.standing.lasting_program)([name, path])                       | The `name` a job made now should run for months: the first on `path` (default: `PATH`, then `~/.local/bin`, where `uv tool` and pipx put commands) that [`why_it_may_move()`](#crowsnest.standing.why_it_may_move) has nothing against, else the first at all, else `name`. |
| [`listed_watches`](#crowsnest.standing.listed_watches)(\*[, session, scheduler, now])       | [`watches()`](#crowsnest.standing.watches), read the cheap way: one `ls` (it carries each job's command), then `show` and `runs` only for the jobs that tell `session` (any session when `None`).                                                                   |
| [`overdue`](#crowsnest.standing.overdue)(job, runs, \*[, now])                       | By how much a watch has gone without a good run past its period and grace.                                                                                                                                                                                                          |
| [`overdue_by_session`](#crowsnest.standing.overdue_by_session)(\*[, scheduler, now])            | `{session: [overdue watch names]}` for the roster's mark (#373); `{}` when whenthen is not installed or cannot be read, since a mark must never cost the roster.                                                                                                                    |
| [`period_of`](#crowsnest.standing.period_of)(trigger)                                  | A whenthen trigger's period when it has a fixed one (`every`), else `None`.                                                                                                                                                                                                         |
| [`remove`](#crowsnest.standing.remove)(name, \*[, scheduler])                       | Stop a standing watch (whenthen keeps its definition aside).                                                                                                                                                                                                                        |
| [`retry_after`](#crowsnest.standing.retry_after)(every)                                  | How long a refused tick waits before its retry: a third of the period, at most [`TICK_RETRY_AFTER_S`](#crowsnest.standing.TICK_RETRY_AFTER_S) and at least a minute; `None` when `every` is not a plain period (then no retry is asked for).                                   |
| [`running_program`](#crowsnest.standing.running_program)()                                   | The `crowsnest` command this process runs, or `""` (a library, `python -m`).                                                                                                                                                                                                        |
| [`slug`](#crowsnest.standing.slug)(text)                                          | `text` as whenthen key characters.                                                                                                                                                                                                                                                  |
| [`target_of`](#crowsnest.standing.target_of)(argv)                                     | The session a `crowsnest tell` command line addresses, else `None`.                                                                                                                                                                                                                 |
| [`tell_argv`](#crowsnest.standing.tell_argv)(session, text, \*[, home, binary])        | The command a watch runs at each tick.                                                                                                                                                                                                                                              |
| [`watch_of`](#crowsnest.standing.watch_of)(shown, \*[, runs, now])                    | A watch's row from whenthen's `show` of one job, or `None` if not a watch.                                                                                                                                                                                                          |
| [`watches`](#crowsnest.standing.watches)(\*[, session, scheduler, now])              | Every standing watch whenthen keeps on this machine, overdue first.                                                                                                                                                                                                                 |
| [`why_it_may_move`](#crowsnest.standing.why_it_may_move)(program)                            | Why the file `program` may be gone one day (`""`: no reason seen): it is in the temporary folder, a git worktree or a virtual environment, each removed as a whole once its work is done.                                                                                           |

### crowsnest.standing.COMPACT_REMINDER *= 'A compaction can lose timers this session armed itself (CronCreate, /loop, a Monitor): re-arm any you still need, and keep recurring work as \`crowsnest standing add\` instead.'*

What a compacted session is told about the timers a compaction may have lost (#373).

### crowsnest.standing.GRACE_SHARE *= 0.5*

a 2h watch is overdue after 3h without a good run.

* **Type:**
  Slack as a share of the period

### crowsnest.standing.MIN_GRACE *= datetime.timedelta(seconds=600)*

a clock that fires each minute,
a Mac that slept through a tick and caught up.

* **Type:**
  The least slack before a watch counts as overdue

### crowsnest.standing.PREFIX *= 'standing-'*

The prefix of the jobs [`add()`](#crowsnest.standing.add) names.

### crowsnest.standing.RUNS_READ *= 50*

`show` gives three,
and three refused ticks (a session waiting on its person) would hide an older success.

* **Type:**
  How many of a watch’s newest runs are read for its last good one

### crowsnest.standing.SENDER *= 'a standing watch (whenthen)'*

Who a tick says it is from, as the session reads it.

### crowsnest.standing.TICK_RETRIES *= 2*

the session waits on its person) is tried again this many
times within its period, so a watch is not lost for a whole period (#373).

* **Type:**
  A tick refused (exit 2

### crowsnest.standing.TICK_RETRY_AFTER_S *= 600*

The longest wait before such a retry; a short period waits a third of itself instead.

### crowsnest.standing.TICK_RETRY_ON *= '2'*

`crowsnest tell` exits 2 when it was refused and
sent nothing (the session waiting on its person, not found). Any other failure may
come after the message went out, so it is not retried: a retry would send it twice
(#547). whenthen’s `retry_on` (addaix/whenthen#102) also leaves a timeout alone.

* **Type:**
  The exit code a tick is retried on

### crowsnest.standing.add(session, text, `*`, every, label='', home='', replace=False, dry_run=False, scheduler=None, binary='crowsnest')

Keep a standing watch: tell `session` `text` every `every` (`30m`, `2h`).

Returns whenthen’s answer (its `echo` line says when it next fires; its
`warnings` say when nothing will run it) plus `name` and `session`. `home`
is the session’s Claude Code home, pinned into each tick. `replace` overwrites a
watch of the same name, never another session’s (`_check_not_anothers()`);
`dry_run` checks and stores nothing. A refused tick (exit 2, nothing sent) is
retried within its period ([`TICK_RETRIES`](#crowsnest.standing.TICK_RETRIES), [`retry_after()`](#crowsnest.standing.retry_after) apart); any other
failure is not, since the message may have gone ([`TICK_RETRY_ON`](#crowsnest.standing.TICK_RETRY_ON)). `binary` is
the program each tick runs ([`lasting_program()`](#crowsnest.standing.lasting_program) finds one that stays); the answer’s
`warnings` also carry [`job_notes()`](#crowsnest.standing.job_notes).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.standing.compact_note(session, `*`, scheduler=None, now=None)

What a `SessionStart` hook on `compact` tells `session`: its standing watches
(which survive a compaction) and [`COMPACT_REMINDER`](#crowsnest.standing.COMPACT_REMINDER); `""` when it has none
or whenthen cannot be read, so a session without watches is told nothing.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.standing.crowsnest_args(argv)

The arguments after `crowsnest` in a command line that runs it, else `None`.

```pycon
>>> crowsnest_args(['/v/bin/python', '-m', 'crowsnest', 'tell', 'x'])
['tell', 'x']
>>> crowsnest_args(['C:/py/Scripts/crowsnest.exe', 'spawn'])
['spawn']
>>> crowsnest_args(['/bin/rsync', '-a']) is None
True
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.standing.dflt_scheduler(what='standing watches')

The `whenthen` module, or an error saying how to get it.

### crowsnest.standing.grace_of(period)

How late a good run may be before the watch counts as overdue.

```pycon
>>> grace_of(timedelta(hours=2))
datetime.timedelta(seconds=3600)
>>> grace_of(timedelta(minutes=5))
datetime.timedelta(seconds=600)
```

* **Return type:**
  [`timedelta`](https://docs.python.org/3/library/datetime.html#datetime.timedelta)

### crowsnest.standing.home_of(argv)

The Claude Code home a watch’s tick pins (`--home`), `""` when none.

```pycon
>>> home_of(tell_argv('cn', 'x', home='/h/.claude')), home_of(tell_argv('cn', 'x'))
('/h/.claude', '')
>>> home_of(['crowsnest', 'tell', 'cn', '--home', '/h2', '--text', 'x'])
'/h2'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.standing.job_name(session, label='')

The whenthen job name of a session’s standing watch.

```pycon
>>> job_name('cn-mac')
'standing-cn-mac'
>>> job_name('Burn TW/addaix', 'queue scan')
'standing-burn-tw-addaix-queue-scan'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.standing.job_notes(program, scheduler, `*`, running=None)

What the person adding a job should know of its runs: that `program` may move,
that it is not the crowsnest they are running (`running`, default
[`running_program()`](#crowsnest.standing.running_program)), and that nothing would report its failures. whenthen
reports a job that fails several runs in a row (a refused tick and its retries are
one run), to the one command set with `whenthen on-failure`; with none set, only a
look finds out.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.standing.job_rows(scheduler, row_of)

`row_of(shown, runs)` for every whenthen job it does not return `None` for.

A job that cannot be read (removed meanwhile, a damaged record) is skipped, never
the whole listing; `runs` is up to [`RUNS_READ`](#crowsnest.standing.RUNS_READ) runs when the scheduler can
say them, else `None` (`show`’s few).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.standing.last_ok(runs)

When the newest successful run started (whenthen’s runs come newest first).

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.standing.lasting_program(name='crowsnest', `*`, path=None)

The `name` a job made now should run for months: the first on `path` (default:
`PATH`, then `~/.local/bin`, where `uv tool` and pipx put commands) that
[`why_it_may_move()`](#crowsnest.standing.why_it_may_move) has nothing against, else the first at all, else `name`.

whenthen keeps the absolute path of the program a job runs, so a job added from a
worktree’s own environment stopped at every tick once that was removed (#373).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.standing.listed_watches(`*`, session=None, scheduler=None, now=None)

[`watches()`](#crowsnest.standing.watches), read the cheap way: one `ls` (it carries each job’s command),
then `show` and `runs` only for the jobs that tell `session` (any session when
`None`). A job that cannot be read is skipped. Raises what the scheduler raises.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.standing.overdue(job, runs, `*`, now=None)

By how much a watch has gone without a good run past its period and grace.

`None` when it is on time, paused, or has no fixed period. A watch that never ran
is measured from when it was made.

```pycon
>>> t0 = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
>>> job = {'trigger': {'kind': 'every', 'seconds': 7200}, 'created_at': t0.isoformat()}
>>> overdue(job, [], now=t0 + timedelta(hours=2)) is None
True
>>> overdue(job, [], now=t0 + timedelta(hours=4))
datetime.timedelta(seconds=3600)
>>> ran = [{'status': 'failed', 'started_at': (t0 + timedelta(hours=4)).isoformat()},
...        {'status': 'ok', 'started_at': (t0 + timedelta(hours=2)).isoformat()}]
>>> overdue(job, ran, now=t0 + timedelta(hours=4, minutes=30)) is None
True
```

* **Return type:**
  [`timedelta`](https://docs.python.org/3/library/datetime.html#datetime.timedelta) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.standing.overdue_by_session(`*`, scheduler=None, now=None)

`{session: [overdue watch names]}` for the roster’s mark (#373); `{}` when
whenthen is not installed or cannot be read, since a mark must never cost the roster.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.standing.period_of(trigger)

A whenthen trigger’s period when it has a fixed one (`every`), else `None`.

```pycon
>>> period_of({'kind': 'every', 'seconds': 7200})
datetime.timedelta(seconds=7200)
>>> period_of({'kind': 'cron', 'expr': '0 * * * *'}) is None
True
```

* **Return type:**
  [`timedelta`](https://docs.python.org/3/library/datetime.html#datetime.timedelta) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.standing.remove(name, `*`, scheduler=None)

Stop a standing watch (whenthen keeps its definition aside).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.standing.retry_after(every)

How long a refused tick waits before its retry: a third of the period, at most
[`TICK_RETRY_AFTER_S`](#crowsnest.standing.TICK_RETRY_AFTER_S) and at least a minute; `None` when `every` is not a
plain period (then no retry is asked for).

```pycon
>>> retry_after('30m'), retry_after('5m'), retry_after('2h'), retry_after('1m'), retry_after('x')
('600s', '100s', '600s', None, None)
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.standing.running_program()

The `crowsnest` command this process runs, or `""` (a library, `python -m`).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.standing.slug(text)

`text` as whenthen key characters.

```pycon
>>> slug(' Burn TW/addaix ')
'burn-tw-addaix'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.standing.target_of(argv)

The session a `crowsnest tell` command line addresses, else `None`.

```pycon
>>> target_of(['/usr/local/bin/crowsnest', 'tell', 'cn-mac', '--text', 'hi'])
'cn-mac'
>>> target_of(['crowsnest', 'tell', '--busy-ok', 'cn-mac', '--text', 'hi'])
'cn-mac'
>>> target_of(['crowsnest', 'tell', '-s', 'bot', '-t', 'hi', 'cn-mac'])
'cn-mac'
>>> target_of(['/v/bin/python', '-m', 'crowsnest', 'tell', '--text=hi', 'cn-mac'])
'cn-mac'
>>> target_of(['C:/py/Scripts/crowsnest.exe', 'tell', '--text=hi', 'cn-mac'])
'cn-mac'
>>> target_of(['crowsnest', 'roster']) is None
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.standing.tell_argv(session, text, `*`, home='', binary='crowsnest')

The command a watch runs at each tick.

Values are joined to their flags (`--text=-x` stays a value), and `home` pins the
account the session lives in: a scheduled run gets no `CLAUDE_CONFIG_DIR`.

```pycon
>>> tell_argv('cn-mac', '-x', home='/h/.claude')
['crowsnest', 'tell', 'cn-mac', '--exact', '--busy-ok', '--home=/h/.claude',
 '--sender=a standing watch (whenthen)', '--text=-x']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.standing.watch_of(shown, `*`, runs=None, now=None)

A watch’s row from whenthen’s `show` of one job, or `None` if not a watch.

`runs` (newest first) replaces the few `show` carries.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.standing.watches(`*`, session=None, scheduler=None, now=None)

Every standing watch whenthen keeps on this machine, overdue first.

`session` keeps only the watches addressed to that name. A job that cannot be read
(removed meanwhile, a damaged record) is skipped, never the whole listing.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.standing.why_it_may_move(program)

Why the file `program` may be gone one day (`""`: no reason seen): it is in the
temporary folder, a git worktree or a virtual environment, each removed as a whole
once its work is done.

```pycon
>>> why_it_may_move("/w/worktrees/a/bin/crowsnest")
'a git worktree'
>>> why_it_may_move("/usr/local/bin/crowsnest")
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
