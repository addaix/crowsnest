# crowsnest.pressure

Memory pressure: when the machine runs short, propose closing the finished sessions (#216).

Each idle Claude Code session holds a few hundred megabytes. When the machine runs
short, the sessions that are finished ([`crowsnest.guard.finished()`](crowsnest.guard.html.md#crowsnest.guard.finished): resting, idle,
nothing unlanded, a ledger that says done) are the memory that costs nothing to free.
This module notices the shortage and *proposes* the one
`crowsnest close --all-homes -- <ids>` line, oldest idle first (it reads every local
home, and a bare `close` run by a session looks only in its own, #181). It closes nothing: closing is the person’s, or the reaper’s in
`apply` mode.

The reading
: [`reading()`](#crowsnest.pressure.reading) asks `ps.memory.system_memory()` (the `memory` extra): on macOS
  `kern.memorystatus_level` and the pressure level (1 normal, 2 warn, 4 critical), on
  Linux `MemAvailable / MemTotal`. Without `ps` it falls back to `/proc/meminfo`
  ([`crowsnest.guard.meminfo()`](crowsnest.guard.html.md#crowsnest.guard.meminfo)), so Linux needs no extra, and on a Mac to
  `sysctl -n kern.memorystatus_level hw.memsize` (`sysctl=` seam), so neither needs one. Swap in use is **not** a
  signal: on macOS it stays high for hours after the pressure that filled it.

Strained
: [`strained()`](#crowsnest.pressure.strained): available memory below `[guard] pressure_below_percent`, or a
  pressure level of warn or worse. `0` (the default) turns the whole check off, and
  `crowsnest guard tick` is then what it was.

The proposal
: [`check()`](#crowsnest.pressure.check) asks `finished` (in `guard tick`: the reaper’s own plan of the same
  tick, so no second pass over git) and, when it finds sessions to close, pushes the
  line through `notify=` (default the `[guard] notify` URL), at most once per
  `[guard] pressure_every_hours`. A strain with nothing to close, or a `finished`
  that fails, is recorded too and not asked again for [`RECHECK_HOURS`](#crowsnest.pressure.RECHECK_HOURS). State is
  `data_dir()/guard/pressure.json`, written atomically; a time in it that lies in the
  future counts as expired.

Seams: `read=` (`() -> mapping` or a dataclass like `ps.memory.SystemMemory`),
`finished=` (`() -> finished()'s dict`), `notify=` (`(title, body) -> bool`),
`state_path=`.

### Module Attributes

| [`STRAINED_LEVELS`](#crowsnest.pressure.STRAINED_LEVELS)   | macOS pressure levels (`kern.memorystatus_vm_pressure_level`) that count as strain.   |
|--------------------------------------------------------------------|---------------------------------------------------------------------------------------|
| [`FIELDS`](#crowsnest.pressure.FIELDS)            | The fields a reading carries.                                                         |
| [`SYSCTL_TIMEOUT_S`](#crowsnest.pressure.SYSCTL_TIMEOUT_S)  | Seconds before a `sysctl` read is given up on.                                        |
| [`RECHECK_HOURS`](#crowsnest.pressure.RECHECK_HOURS)     | Hours before a strain that found nothing to close (or failed to look) looks again.    |

### Functions

| [`check`](#crowsnest.pressure.check)(\*, below_percent, every_hours[, read, ...])   | One pressure check, for `guard tick`: the reading, the strain, and any proposal.                                                                                                                                                                              |
|-------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`close_line`](#crowsnest.pressure.close_line)(found)                                    | `finished()`'s finished, not archivable sessions as one close line, oldest idle first.                                                                                                                                                                        |
| [`dflt_read`](#crowsnest.pressure.dflt_read)(\*[, sysctl])                              | This machine's reading: `ps.memory` when it imports and reads, else `/proc/meminfo`, else on a Mac `sysctl` (`kern.memorystatus_level`, which needs no extra, so the spawn gate works out of the box there); `unavailable` says why when none gives a figure. |
| [`number`](#crowsnest.pressure.number)(value)                                        | `value` as a finite float, or `None` (a bool, a string, NaN, an integer too large for one are no figure).                                                                                                                                                     |
| [`reading`](#crowsnest.pressure.reading)(\*[, read])                                  | One reading, never an exception: `{"error": ...}` when it cannot be read.                                                                                                                                                                                     |
| [`strained`](#crowsnest.pressure.strained)(got, \*, below_percent)                     | Why the machine is short of memory, or `None`.                                                                                                                                                                                                                |
| [`write_state`](#crowsnest.pressure.write_state)(path, state, \*\*dumps)                  | Write `state` atomically (a temporary file, then `os.replace`); never raises: why it could not be written, else `""`.                                                                                                                                         |

### Classes

| [`Unsaved`](#crowsnest.pressure.Unsaved)(path, \*[, elsewhere])   | What was said while the state at `path` could not be written, so that it is not said again at every tick: one empty file per `what`, whose date is when.   |
|-----------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------|

### crowsnest.pressure.FIELDS *= ('available_percent', 'pressure', 'swap_used', 'total')*

The fields a reading carries.

### crowsnest.pressure.RECHECK_HOURS *= 1.0*

Hours before a strain that found nothing to close (or failed to look) looks again.

### crowsnest.pressure.STRAINED_LEVELS *= frozenset({2, 4})*

macOS pressure levels (`kern.memorystatus_vm_pressure_level`) that count as strain.

### crowsnest.pressure.SYSCTL_TIMEOUT_S *= 5.0*

Seconds before a `sysctl` read is given up on.

### *class* crowsnest.pressure.Unsaved(path, `*`, elsewhere=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What was said while the state at `path` could not be written, so that it is not
said again at every tick: one empty file per `what`, whose date is when. It stands
beside the state, else in the system’s temporary folder: a full disk often still
takes an empty file, and not always. Where neither does, nothing is remembered and
the alarm comes again, since an alarm too many costs less than none.

#### forget()

Once the state could be written: it remembers from here on.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### note(what, `*`, now)

Remember that `what` was said at `now`; whether that could be kept.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### recently(what, `*`, now, hours)

Whether `what` was said within `hours` before `now`.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### said_at(what, `*`, now=inf)

When [`note()`](#crowsnest.pressure.Unsaved.note) last kept `what`; `None` when it did not. Another user’s
file, or a link, says nothing, and neither does a mark later than `now`: after
the clock was set back it would hide the one made since.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.pressure.check(`*`, below_percent, every_hours, read=None, finished, notify=None, state_path, now=None)

One pressure check, for `guard tick`: the reading, the strain, and any proposal.

`proposed` is the close line when one was made this time (`notified` says whether
the push went out); `cooling` when a proposal was made within `every_hours`.
`archive` is [`crowsnest.guard.finished()`](crowsnest.guard.html.md#crowsnest.guard.finished)’s `archive_command` (#381): the
sessions that said they can be archived, closed with `close --archivable` so their
claim is checked again when the person runs it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.pressure.close_line(found)

`finished()`’s finished, not archivable sessions as one close line, oldest idle first.

```pycon
>>> plan = [{'session': {'session_id': 'a', 'idle_hours': 2}},
...         {'session': {'session_id': 'b', 'idle_hours': 30}},
...         {'session': {'session_id': 'c', 'idle_hours': 9}}]
>>> close_line({'finished': ['a', 'b', 'c'], 'archivable': ['c'], 'plan': plan})
('crowsnest close --all-homes -- b a', ['b', 'a'])
>>> close_line({'finished': [], 'plan': []})
('', [])
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.pressure.dflt_read(`*`, sysctl=None)

This machine’s reading: `ps.memory` when it imports and reads, else
`/proc/meminfo`, else on a Mac `sysctl` (`kern.memorystatus_level`, which needs
no extra, so the spawn gate works out of the box there); `unavailable` says why when
none gives a figure.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.pressure.number(value)

`value` as a finite float, or `None` (a bool, a string, NaN, an integer too
large for one are no figure).

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.pressure.reading(`*`, read=None)

One reading, never an exception: `{"error": ...}` when it cannot be read.

```pycon
>>> reading(read=lambda: {'available_percent': 5.0})['available_percent']
5.0
>>> 'error' in reading(read=lambda: 1 / 0)
True
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.pressure.strained(got, `*`, below_percent)

Why the machine is short of memory, or `None`. `below_percent <= 0` is off.

```pycon
>>> strained({'available_percent': 8.0, 'pressure': 1}, below_percent=10)
'available memory 8.0% < 10%'
>>> strained({'available_percent': 60.0, 'pressure': 4}, below_percent=10)
'memory pressure level 4 (critical)'
>>> strained({'available_percent': 60.0, 'pressure': 1, 'swap_used': 9e10}, below_percent=10) is None
True
>>> strained({'available_percent': 1.0}, below_percent=0) is None
True
>>> strained({'available_percent': 7.446808, 'pressure': [2]}, below_percent=10)
'available memory 7.4% < 10%'
>>> strained({'available_percent': '5', 'pressure': '4'}, below_percent=10) is None
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.pressure.write_state(path, state, \*\*dumps)

Write `state` atomically (a temporary file, then `os.replace`); never raises:
why it could not be written, else `""`. `dumps` goes to [`json.dumps()`](https://docs.python.org/3/library/json.html#json.dumps).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
