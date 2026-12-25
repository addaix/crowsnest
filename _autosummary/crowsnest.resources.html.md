# crowsnest.resources

The resource guard (#381): load, memory and disk, with the Claude sessions’ share of each.

A machine running dozens of Claude Code sessions runs short of three things, often at
once: CPU (a load average of 60 to 145 on a ten-core Mac held up a merge queue), memory
(each idle session keeps a few hundred megabytes) and disk (a data volume at 99%, with an
agents’ recycle bin larger than the free space). Nothing alerted on any of them. This
module reads all three every `crowsnest guard tick` when `[guard] resources = true`,
pushes once when one crosses its threshold, and keeps one proposal for the person.

The reading ([`reading()`](#crowsnest.resources.reading)), cheap enough for every tick (about a second)

> * **load**: the 1, 5 and 15-minute load averages and the 5-minute figure per core;
> * **memory**: [`crowsnest.pressure.reading()`](crowsnest.pressure.html.md#crowsnest.pressure.reading) (available percent, pressure level);
> * **disk**: the data volume’s `free` space (what `df` shows and what a program can
>   count on) and, on macOS, `free_with_purgeable` (what Finder shows: free plus what
>   the system can purge on demand, local snapshots and caches;
>   `NSURLVolumeAvailableCapacityForImportantUsageKey`, read through `osascript`).
>   The two differ by tens of gigabytes on a full Mac, and only `free` is certain;
> * **bin**: the agents’ recycle bin (`agent-trash list --json`): items, size, oldest;
> * **processes**: one `ps` read, grouped into Claude process trees (each `claude`
>   process and everything under it). Each live session’s tree is its share of memory
>   (resident size) and CPU; the trees no live session owns are listed as
>   `unregistered` (a headless `claude -p`, a scheduled agent) and, when their parent
>   is gone (`ppid` 1), as orphans. The top processes overall come with them, so a
>   load that is not Claude’s (a sync client, an indexer) is named too.

Thresholds (`[guard]`, see [`crowsnest.config.GuardSettings`](crowsnest.config.html.md#crowsnest.config.GuardSettings))
: `load_per_core_above`, `pressure_below_percent` (memory, the key the older pressure
  check used), `disk_free_below_percent` / `disk_free_below_gb` (on `free`),
  `bin_stale_hours` (the job that clears the agents’ bin has not finished well for that
  long) and `bin_above_gb` (the bin’s size, off by default: the job sees to it);
  `0` turns one off. A figure is pushed when it crosses, once, and
  again only after it has cleared and crossed anew, at most every
  `alert_every_hours`: never one push per tick. A disk alert names its causes: the
  bin, the local snapshots, what is purgeable, and the largest folders under
  `scratch_roots` (`du`, bounded, only when the disk crosses).

What it may do on its own
: Read, list, and, through the reaper, close what the reaper already calls safe
  (`[guard] reap = "apply"`, at most `max_closes`). The close pass reads git for
  every idle session (measured: six minutes of CPU for eighty-five sessions), so it runs
  at most every `propose_every_hours`, put off while the load is over its threshold
  (until twice that), and when memory, swap or disk newly crosses. Everything else is one
  **proposal**, a single command line for the person, closing the sessions the reaper
  may not close alone (finished ones over `max_closes`, ones that said they can be
  archived, and ones idle for `propose_idle_days` whose ledger says nothing: `crowsnest
  close` checks each again when it runs, and each can be resumed). It never proposes
  emptying the agents’ bin: `agent-trash trim`, on a schedule, deletes what has expired.

State is `data_dir()/guard/resources.json`; `crowsnest guard report` renders it
([`render()`](#crowsnest.resources.render)). Seams: `ps=`, `load=`, `memory=`, `disk=`, `bin_list=`,
`du=`, `snapshots=` on the readers, `finished=` / `reap=` / `notify=` /
`state_path=` / `now=` on [`check()`](#crowsnest.resources.check).

### Module Attributes

| [`GB`](#crowsnest.resources.GB)                     | Bytes in a gigabyte, as Finder and `df -H` count them.                                                                                                      |
|-------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`READ_TIMEOUT_S`](#crowsnest.resources.READ_TIMEOUT_S)         | Seconds a `ps`, `osascript`, `agent-trash` or `tmutil` read may take.                                                                                       |
| [`DU_BUDGET_S`](#crowsnest.resources.DU_BUDGET_S)            | Seconds all the `du` reads of one disk alert may take together.                                                                                             |
| [`TOP`](#crowsnest.resources.TOP)                    | How many sessions, processes and folders a reading, a push and the page name.                                                                               |
| [`DFLT_SCRATCH_ROOTS`](#crowsnest.resources.DFLT_SCRATCH_ROOTS)     | Folders whose largest children a disk alert names when `[guard] scratch_roots` is empty: the caches every Mac and Linux user has.                           |
| [`PROPOSE_RETRY_HOURS`](#crowsnest.resources.PROPOSE_RETRY_HOURS)    | How long after a figure crossed the close pass may run again for it (a new crossing right after a pass does not start another).                             |
| [`BIAS_UNKNOWN_HOURS`](#crowsnest.resources.BIAS_UNKNOWN_HOURS)     | How long a bias stays while the figure memory was short by cannot be read.                                                                                  |
| [`FIGURES`](#crowsnest.resources.FIGURES)                | The figures, in the order a push and the page give them.                                                                                                    |
| [`BIAS_ON`](#crowsnest.resources.BIAS_ON)                | The crossed figures under which an outside memory hog is biased (#646).                                                                                     |
| [`CLOSED_KEPT`](#crowsnest.resources.CLOSED_KEPT)            | How many closes the page lists.                                                                                                                             |
| [`HANDOVER_RETRY_MINUTES`](#crowsnest.resources.HANDOVER_RETRY_MINUTES) | Minutes between two tries of a load handover that did not reach its handler (#635): each try reads every box over ssh, on a box that is already overloaded. |
| [`EARLY_PASS`](#crowsnest.resources.EARLY_PASS)             | closing sessions frees memory (and, slowly, swap) and the disk's space.                                                                                     |
| [`BIN_GRACE_HOURS`](#crowsnest.resources.BIN_GRACE_HOURS)        | a machine that wakes from a long sleep reads as overdue until the job's next hourly run.                                                                    |
| [`INTERPRETERS`](#crowsnest.resources.INTERPRETERS)           | `python` alone says nothing about the load.                                                                                                                 |

### Functions

| [`beacon_line`](#crowsnest.resources.beacon_line)(state)                                | One line on the beacon (`[guard] beacon`) when it has something to say: a failure, a copy still owed, or a notice recorded this tick; else `""`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`bin_cleared`](#crowsnest.resources.bin_cleared)(root)                                 | When the job of the bin at `root` last ran to its end (`finished`) and last did so with no error (`good`), in epoch seconds: its `trim-last.json`, else the time of its first run (`trim-since`).                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| [`bin_figure`](#crowsnest.resources.bin_figure)(\*[, bin_list, cleared, ...])          | The bin's items, size and oldest item, how much has been there `keep_days`, and how many hours ago its job last finished, and last did with no error (`cleared()`, as [`bin_cleared()`](#crowsnest.resources.bin_cleared); `None`: it never ran here).                                                                                                                                                                                                                                                                                                                                                                       |
| [`carried_queues`](#crowsnest.resources.carried_queues)(docs, landers)                     | `docs` less a lander status whose repository has no `[lander]` table here (#659).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| [`causes`](#crowsnest.resources.causes)(got, \*[, roots, du, snapshots, ...])      | What fills the disk: the bin, what is purgeable, the local snapshots, and the largest folders under `roots` (default [`DFLT_SCRATCH_ROOTS`](#crowsnest.resources.DFLT_SCRATCH_ROOTS)), within `budget_s`.                                                                                                                                                                                                                                                                                                                                                                                                                           |
| [`cgroup_path`](#crowsnest.resources.cgroup_path)(pid, \*[, proc])                      | The whole cgroup path a process runs in (the unified line's, else the first v1 line's), so a caller can tell a user's process (`/user.slice/...`) from a system service (`/system.slice/...`); `''` where there is none.                                                                                                                                                                                                                                                                                                                                                                                                                |
| [`check`](#crowsnest.resources.check)(settings, \*[, sessions, read, ...])        | One resource check: read, decide which figures crossed, run the close pass when it is due, push once per crossing, and keep the state the page renders.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| [`claude_trees`](#crowsnest.resources.claude_trees)(procs, \*[, claude, roots])          | Each process tree a Claude process heads, with everything under it.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`claude_usage`](#crowsnest.resources.claude_usage)(procs, sessions, \*[, claude, top])  | The Claude trees' share of memory and CPU, by live session, with the trees no live session owns.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| [`command_of`](#crowsnest.resources.command_of)(prop)                                  | The proposal as the one line the person runs (its parts joined with <br/><br/>```<br/>``<br/>```<br/><br/>; <br/><br/>```<br/>``<br/>```<br/><br/>).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| [`count_snapshots`](#crowsnest.resources.count_snapshots)(text)                             | The snapshots `tmutil listlocalsnapshots` lists, under its header line.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| [`crossed`](#crowsnest.resources.crossed)(got, settings)                            | Each figure past its threshold, with why; a threshold of `0` is off.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| [`data_volume`](#crowsnest.resources.data_volume)()                                     | The folder whose volume holds the person's data: `/System/Volumes/Data` on a Mac (`/` there is the sealed system volume), else the home folder.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| [`dflt_bin_cleared`](#crowsnest.resources.dflt_bin_cleared)()                                | What the bin's own job (`agent-trash trim`) says of its runs ([`bin_cleared()`](#crowsnest.resources.bin_cleared)); `None` where it has never run, or there is no bin tool.                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| [`dflt_bin_list`](#crowsnest.resources.dflt_bin_list)()                                   | `agent-trash list --json`; `None` when there is no bin tool or it fails.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| [`dflt_du`](#crowsnest.resources.dflt_du)(root, \*, timeout)                        | `root`'s children and their sizes in bytes (`du -sk` one level down), largest first; `[]` when `du` fails or outlasts `timeout`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| [`dflt_important`](#crowsnest.resources.dflt_important)(path)                              | Finder's free space for `path`'s volume, in bytes (free plus purgeable); `None` off macOS or on any failure.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| [`dflt_ps`](#crowsnest.resources.dflt_ps)()                                         | This machine's process table, one `ps` call; `""` on any failure.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| [`dflt_queues`](#crowsnest.resources.dflt_queues)(\*[, read, local_repos, config])      | This machine's landers and cadences (`read`, default [`crowsnest.queues.read_all()`](crowsnest.queues.html.md#crowsnest.queues.read_all)), each with `stopped` set, less the landers this box no longer carries ([`carried_queues()`](#crowsnest.resources.carried_queues) over `local_repos`, default every key of `[lander]` in the `config` file, `crowsnest.config.lander_repos()`: a local read, no forge call on a tick).                                                                                                                                                                              |
| [`dflt_snapshots`](#crowsnest.resources.dflt_snapshots)()                                  | How many local Time Machine snapshots the data volume holds (macOS); `None` elsewhere.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| [`disk_figure`](#crowsnest.resources.disk_figure)([path, usage, important])             | The volume's free space two ways: `free_gb` (certain) and `free_with_purgeable_gb` (what Finder shows), with `purgeable_gb` between them.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| [`is_claude`](#crowsnest.resources.is_claude)(command)                                | Whether a command line runs Claude Code (`crowsnest.guard._is_claude()`).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| [`load_figure`](#crowsnest.resources.load_figure)(\*[, getloadavg, cores])              | The load averages and the 5-minute one per core.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| [`login_unit`](#crowsnest.resources.login_unit)(pid)                                   | The systemd unit a process runs in, the last part of its cgroup path (`session-12.scope` for an ssh login, `crowsnest-guard.service`), so an outside process says where it came from; `''` where there is none (macOS, a gone pid).                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`outside_claude`](#crowsnest.resources.outside_claude)(procs[, sessions, claude, ...])    | The largest processes in no Claude tree, by memory (#646): the ones that can fill memory while every session, biased by the OOM tiers, is killed first.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| [`parse_ps`](#crowsnest.resources.parse_ps)(text)                                    | The lines of `ps -axww -o pid=,ppid=,rss=,pcpu=,etime=,command=`; a line it cannot read is skipped.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`program_of`](#crowsnest.resources.program_of)(command)                               | A command line's program, and for an interpreter the script or module it runs.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| [`proposal`](#crowsnest.resources.proposal)(found, got, settings, \*[, ...])         | The proposal for the person: close the sessions the reaper did not ([`command_of()`](#crowsnest.resources.command_of) makes it one line).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| [`reading`](#crowsnest.resources.reading)(\*[, sessions, settings, ps, load, ...])  | One reading of the machine: `load`, `memory`, `disk`, `bin`, `queues` (its landers and cadences, `queue_list()`, default [`dflt_queues()`](#crowsnest.resources.dflt_queues) over the `config` file), `claude` (the sessions' share), `top` (all processes), `outside` (the largest processes in no Claude tree, #646), and `writes`: each process's bytes written so far (`writes(pids)`, default [`crowsnest.diskio.written()`](crowsnest.diskio.html.md#crowsnest.diskio.written)), which [`check()`](#crowsnest.resources.check) turns into the biggest writers since the last tick. |
| [`render`](#crowsnest.resources.render)(state, \*[, host])                         | The guard's page: the figures, the sessions and processes by memory and CPU, what was closed and what is proposed.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| [`stalled_queues`](#crowsnest.resources.stalled_queues)(docs)                              | The queues that stopped ticking on their own: `stopped`, and not switched off.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| [`still_proposed`](#crowsnest.resources.still_proposed)(prop, got, settings, \*, sessions) | A stored proposal brought up to date without a pass: a session is kept only while it is live with the registry status time it had at the pass (one that has done anything since, or is gone, drops out).                                                                                                                                                                                                                                                                                                                                                                                                                                |
| [`top_processes`](#crowsnest.resources.top_processes)(procs, \*[, top])                   | The busiest and largest processes of all, by program name only.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| [`unit_of_cgroup`](#crowsnest.resources.unit_of_cgroup)(text)                              | The unit in a `/proc/<pid>/cgroup` text: the unified (v2) line's path, else the first v1 line's, last part (each line is `id:controllers:path`; a path may hold a colon).                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| [`writers`](#crowsnest.resources.writers)(state, got, \*, now, hours)               | The biggest writers since the last tick and over the last `hours`, and how free space and swap changed over those hours; it moves the reading's raw counters into `state` (`write_counters`) and keeps a short history there (`writes_window`, `free_history`).                                                                                                                                                                                                                                                                                                                                                                         |

### Classes

| [`Proc`](#crowsnest.resources.Proc)(pid, ppid, rss_kb, cpu, age_s, command)   | One line of `ps`: sizes in kilobytes, `cpu` in percent of one core.   |
|-------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------|

### crowsnest.resources.BIAS_ON *= ('memory', 'swap')*

The crossed figures under which an outside memory hog is biased (#646).

### crowsnest.resources.BIAS_UNKNOWN_HOURS *= 1.0*

How long a bias stays while the figure memory was short by cannot be read.

### crowsnest.resources.BIN_GRACE_HOURS *= 2.0*

a machine that wakes from
a long sleep reads as overdue until the job’s next hourly run.

* **Type:**
  How long the bin’s job must be seen overdue before it is said

### crowsnest.resources.CLOSED_KEPT *= 20*

How many closes the page lists.

### crowsnest.resources.DFLT_SCRATCH_ROOTS *= ('~/Library/Caches', '~/.cache')*

Folders whose largest children a disk alert names when `[guard] scratch_roots` is
empty: the caches every Mac and Linux user has.

### crowsnest.resources.DU_BUDGET_S *= 90.0*

Seconds all the `du` reads of one disk alert may take together.

### crowsnest.resources.EARLY_PASS *= ('memory', 'swap', 'disk')*

closing sessions frees
memory (and, slowly, swap) and the disk’s space.

* **Type:**
  The figures whose pushed crossing runs the close pass early

### crowsnest.resources.FIGURES *= ('load', 'memory', 'swap', 'disk', 'bin', 'bin_errors', 'queues')*

The figures, in the order a push and the page give them.

### crowsnest.resources.GB *= 1000000000*

Bytes in a gigabyte, as Finder and `df -H` count them.

### crowsnest.resources.HANDOVER_RETRY_MINUTES *= 15.0*

Minutes between two tries of a load handover that did not reach its handler (#635):
each try reads every box over ssh, on a box that is already overloaded.

### crowsnest.resources.INTERPRETERS *= ('python', 'node', 'ruby', 'perl', 'bash', 'sh', 'zsh', 'uv', 'deno', 'bun')*

`python` alone says nothing about the load.

* **Type:**
  Programs named by what they run

### crowsnest.resources.PROPOSE_RETRY_HOURS *= 1.0*

How long after a figure crossed the close pass may run again for it (a new crossing
right after a pass does not start another).

### *class* crowsnest.resources.Proc(pid, ppid, rss_kb, cpu, age_s, command)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One line of `ps`: sizes in kilobytes, `cpu` in percent of one core.

#### *property* program *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The program’s file name, without its arguments or folder; for an interpreter,
the script or module it runs too ([`program_of()`](#crowsnest.resources.program_of)).

### crowsnest.resources.READ_TIMEOUT_S *= 20.0*

Seconds a `ps`, `osascript`, `agent-trash` or `tmutil` read may take.

### crowsnest.resources.TOP *= 5*

How many sessions, processes and folders a reading, a push and the page name.

### crowsnest.resources.beacon_line(state)

One line on the beacon (`[guard] beacon`) when it has something to say: a
failure, a copy still owed, or a notice recorded this tick; else `""`.

```pycon
>>> beacon_line({'beacon': {'source': 'mac', 'notice': '', 'unsent': True,
...                         'error': 'copy to h:/b: ValueError: refused'}})
'Beacon mac: copy to h:/b: ValueError: refused (a copy is owed)'
>>> beacon_line({}), beacon_line({'beacon': {'source': 'mac', 'notice': ''}})
('', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.resources.bin_cleared(root)

When the job of the bin at `root` last ran to its end (`finished`) and last did so
with no error (`good`), in epoch seconds: its `trim-last.json`, else the time of its
first run (`trim-since`).

```pycon
>>> import tempfile
>>> root = Path(tempfile.mkdtemp())
>>> bin_cleared(root) is None
True
>>> _ = (root / 'trim-since').write_text('100.0')
>>> bin_cleared(root)
{'finished': 100.0, 'good': 100.0}
>>> _ = (root / 'trim-last.json').write_text('{"finished": 200.0, "good": 150.0}')
>>> bin_cleared(root)
{'finished': 200.0, 'good': 150.0}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.resources.bin_figure(\*, bin_list=<function dflt_bin_list>, cleared=<function <lambda>>, keep_days=7, now=None)

The bin’s items, size and oldest item, how much has been there `keep_days`, and how
many hours ago its job last finished, and last did with no error (`cleared()`, as
[`bin_cleared()`](#crowsnest.resources.bin_cleared); `None`: it never ran here).
When the items cannot be listed the job’s figure is still given: it may be what is wrong.

```pycon
>>> day = 86400
>>> got = bin_figure(bin_list=lambda: [{'size': 3 * GB, 'deleted': '2026-01-01T00:00:00'},
...                                    {'size': GB, 'deleted': '2026-01-09T00:00:00'}],
...                  keep_days=7, now=_epoch('2026-01-10T00:00:00'))
>>> got['items'], got['gb'], got['oldest_days'], got['older_gb']
(2, 4.0, 9.0, 3.0)
>>> bin_figure(bin_list=lambda: None) is None
True
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.resources.carried_queues(docs, landers)

`docs` less a lander status whose repository has no `[lander]` table here (#659).

A lander that moved to another box leaves its last status file on this one; read
as stopped, it would alert about a lander ticking fine elsewhere, again after every
`alert_every_hours`. Cadences, and anything that is not a lander, are kept.

```pycon
>>> docs = [{'kind': 'lander', 'repo': 'Me/App'}, {'kind': 'lander', 'repo': 'me/gone'},
...         {'kind': 'cadence', 'name': 'deploy'}, {'kind': 'lander'}]
>>> carried_queues(docs, ['me/app'])
[{'kind': 'lander', 'repo': 'Me/App'}, {'kind': 'cadence', 'name': 'deploy'},
 {'kind': 'lander'}]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.resources.causes(got, \*, roots=(), du=<function dflt_du>, snapshots=<function dflt_snapshots>, budget_s=90.0, top=5)

What fills the disk: the bin, what is purgeable, the local snapshots, and the largest
folders under `roots` (default [`DFLT_SCRATCH_ROOTS`](#crowsnest.resources.DFLT_SCRATCH_ROOTS)), within `budget_s`.

```pycon
>>> causes({'bin': {'gb': 79.0}, 'disk': {'purgeable_gb': 137.0}}, roots=['/r'],
...        du=lambda r, timeout: [('/r/big', 40 * GB), ('/r/small', GB)],
...        snapshots=lambda: 24, top=1)['largest']
[{'path': '/r/big', 'gb': 40.0}]
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.resources.cgroup_path(pid, `*`, proc=PosixPath('/proc'))

The whole cgroup path a process runs in (the unified line’s, else the first
v1 line’s), so a caller can tell a user’s process (`/user.slice/...`) from a
system service (`/system.slice/...`); `''` where there is none.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.resources.check(settings, `*`, sessions=(), read=None, finished=None, reap=None, notify=None, causes_of=None, beacon=None, history=None, handover=None, bias=None, state_path, host='', now=None)

One resource check: read, decide which figures crossed, run the close pass when it
is due, push once per crossing, and keep the state the page renders.

`finished` (`() -> crowsnest.guard.finished()`) is the close pass; `None` runs
none (`reap = "off"`), and nothing is then proposed. `reap` (`(session ids)
-> crowsnest.guard.reap()`), given only in `reap = "apply"` mode, closes what the
reaper itself calls safe among the finished ones. `notify(title, body) -> bool` is
the push. `causes_of(reading)` names a full disk’s causes, once per crossing.
`beacon(reading, crossed, last=<its previous result>) -> result` hands the tick to
another monitor ([`crowsnest.beacon.publish()`](crowsnest.beacon.html.md#crowsnest.beacon.publish), `[guard] beacon`); `None`
(the default) hands it nowhere, and the state then carries no `beacon` key.
`history(row)` keeps one line per tick ([`crowsnest.history.sample()`](crowsnest.history.html.md#crowsnest.history.sample) of the
reading, the live sessions’ statuses and the crossed figures; default store
[`crowsnest.history.appender()`](crowsnest.history.html.md#crowsnest.history.appender)); `None` keeps none. It runs after the state is
saved, and a failure is `history_error` in the result, never the tick’s.
`handover(reading, crossed, minutes) -> {"delivered": bool, ...}` hands a load
crossing that has lasted `handover_after_minutes` to an agent (#635,
`[guard] handler`): once per crossing, tried again each tick until it is delivered.
Its result is `handover` in the result and the state; `None` hands nothing on.
`bias(reading, short=) -> {"set", "restored", "skipped", "errors"}` runs each tick,
`short` while memory or swap is crossed ([`BIAS_ON`](#crowsnest.resources.BIAS_ON)): it moves an outside
memory hog ahead of the sessions in the OOM order then, and puts it back after (#646,
`[guard] bias_outside_gb`, `crowsnest.guard.bias_outside()`, which keeps its
own journal). Its result is `biased` when it did or found anything; a failure is
`biased: {"error": ...}`, never the tick’s; `None` biases nothing. It runs before
everything slow, and not at all when the figure memory was short by cannot be read.

A state that cannot be written (a full disk) is `state_error`: no close pass and no
handover run, and the pushes say so. What was pushed is then remembered by
[`crowsnest.pressure.Unsaved`](crowsnest.pressure.html.md#crowsnest.pressure.Unsaved), or, where that cannot be, pushed again. One whose values stop
the check is kept beside it as `.damaged` and begun again (`state_reset` says why).

The pass runs every `propose_every_hours` (`0`: never), waits while the load is
over its threshold until it is twice overdue, and runs early when a memory, swap or disk
crossing is pushed ([`EARLY_PASS`](#crowsnest.resources.EARLY_PASS)), at most every quarter of that interval (and never within
[`PROPOSE_RETRY_HOURS`](#crowsnest.resources.PROPOSE_RETRY_HOURS)), and not while the load waits it. Its time is saved
before it starts, so a tick killed during it does not run it again at once.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.resources.claude_trees(procs, \*, claude=<function is_claude>, roots=())

Each process tree a Claude process heads, with everything under it.

A tree’s head is a registered session’s pid (`roots`), whatever its command line
says, or a Claude process no other head is above. A tree stops where another head’s
begins, so a session started from inside another one is its own tree.

```pycon
>>> procs = parse_ps(' 1 0 1 0 1:00 launchd\n 10 1 100 1 1:00 claude\n'
...                  ' 11 10 50 2 1:00 node mcp\n 12 11 5 0 1:00 claude -p\n'
...                  ' 13 10 7 0 1:00 claude --resume y\n 20 1 70 0 1:00 zsh\n')
>>> is_c = lambda c: c.startswith('claude')
>>> {r: [p.pid for p in t] for r, t in claude_trees(procs, claude=is_c).items()}
{10: [10, 11, 13, 12]}
>>> {r: [p.pid for p in t] for r, t in claude_trees(procs, claude=is_c, roots={10, 13}).items()}
{10: [10, 11, 12], 13: [13]}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Proc`](#crowsnest.resources.Proc)]]

### crowsnest.resources.claude_usage(procs, sessions, \*, claude=<function is_claude>, top=5)

The Claude trees’ share of memory and CPU, by live session, with the trees no live
session owns. `sessions` are [`crowsnest.registry.LiveSession`](crowsnest.registry.html.md#crowsnest.registry.LiveSession)-like (`pid`,
`label`, `session_id`, `status`).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.resources.command_of(prop)

The proposal as the one line the person runs (its parts joined with 

```
``
```

; 

```
``
```

).

```pycon
>>> command_of({'sessions': [{'session_id': 'a b'}], 'archivable': [{'session_id': 'c'}]})
"crowsnest close --all-homes -- 'a b'; crowsnest close --all-homes --archivable -- c"
>>> command_of({})
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.resources.count_snapshots(text)

The snapshots `tmutil listlocalsnapshots` lists, under its header line.

```pycon
>>> count_snapshots('Snapshots for volume group containing disk /:\n'
...                 'com.apple.TimeMachine.2026-12-08-162408.local\n'
...                 'com.apple.TimeMachine.2026-12-08-172408.local\n')
2
```

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### crowsnest.resources.crossed(got, settings)

Each figure past its threshold, with why; a threshold of `0` is off.

```pycon
>>> from crowsnest.config import GuardSettings
>>> s = GuardSettings(resources=True, pressure_below_percent=10)
>>> got = crossed({'load': {'per_core': 6.1, '5m': 61, 'cores': 10},
...                'memory': {'available_percent': 72.0},
...                'disk': {'free_gb': 67.0, 'free_percent': 1.7,
...                         'free_with_purgeable_gb': 204.0},
...                'bin': {'gb': 79.0, 'overdue': 'last finished 27 h ago (> 24 h)',
...                        'overdue_hours': 3.0, 'overdue_wait': 2.0}}, s)
>>> for why in got.values():
...     print(why)
load 61 on 10 cores (6.1 per core > 4)
disk 67 GB free (1.7% < 5%); 204 GB with purgeable space
the job that clears the agents' bin last finished 27 h ago (> 24 h)
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.resources.data_volume()

The folder whose volume holds the person’s data: `/System/Volumes/Data` on a Mac
(`/` there is the sealed system volume), else the home folder.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.resources.dflt_bin_cleared()

What the bin’s own job (`agent-trash trim`) says of its runs ([`bin_cleared()`](#crowsnest.resources.bin_cleared));
`None` where it has never run, or there is no bin tool.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.resources.dflt_bin_list()

`agent-trash list --json`; `None` when there is no bin tool or it fails.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.resources.dflt_du(root, `*`, timeout)

`root`’s children and their sizes in bytes (`du -sk` one level down), largest
first; `[]` when `du` fails or outlasts `timeout`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)]]

### crowsnest.resources.dflt_important(path)

Finder’s free space for `path`’s volume, in bytes (free plus purgeable); `None`
off macOS or on any failure.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.resources.dflt_ps()

This machine’s process table, one `ps` call; `""` on any failure.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.resources.dflt_queues(`*`, read=None, local_repos=None, config=None)

This machine’s landers and cadences (`read`, default
[`crowsnest.queues.read_all()`](crowsnest.queues.html.md#crowsnest.queues.read_all)), each with `stopped` set, less the landers this
box no longer carries ([`carried_queues()`](#crowsnest.resources.carried_queues) over `local_repos`, default every key
of `[lander]` in the `config` file, `crowsnest.config.lander_repos()`: a local
read, no forge call on a tick).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.resources.dflt_snapshots()

How many local Time Machine snapshots the data volume holds (macOS); `None` elsewhere.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.resources.disk_figure(path=None, \*, usage=<function disk_usage>, important=<function dflt_important>)

The volume’s free space two ways: `free_gb` (certain) and `free_with_purgeable_gb`
(what Finder shows), with `purgeable_gb` between them.

```pycon
>>> from collections import namedtuple
>>> U = namedtuple('U', 'total used free')
>>> got = disk_figure('/d', usage=lambda p: U(4000 * GB, 3933 * GB, 67 * GB),
...                   important=lambda p: 204 * GB)
>>> got['free_gb'], got['free_percent'], got['free_with_purgeable_gb'], got['purgeable_gb']
(67.0, 1.7, 204.0, 137.0)
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.resources.is_claude(command)

Whether a command line runs Claude Code (`crowsnest.guard._is_claude()`).

```pycon
>>> is_claude('/Users/a/.local/bin/claude --resume x'), is_claude('/bin/zsh -c claude')
(True, False)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.resources.load_figure(\*, getloadavg=<function \_getloadavg>, cores=<built-in function cpu_count>)

The load averages and the 5-minute one per core.

```pycon
>>> load_figure(getloadavg=lambda: (60.0, 40.0, 20.0), cores=lambda: 10)['per_core']
4.0
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.resources.login_unit(pid)

The systemd unit a process runs in, the last part of its cgroup path
(`session-12.scope` for an ssh login, `crowsnest-guard.service`), so an outside
process says where it came from; `''` where there is none (macOS, a gone pid).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.resources.outside_claude(procs, sessions=(), \*, claude=<function is_claude>, unit_of=<function login_unit>, top=5)

The largest processes in no Claude tree, by memory (#646): the ones that can fill
memory while every session, biased by the OOM tiers, is killed first. `unit_of`
says where each came from ([`login_unit()`](#crowsnest.resources.login_unit)).

```pycon
>>> procs = parse_ps(' 10 1 100 1 1:00 claude\n 11 10 50 2 1:00 node mcp\n'
...                  ' 20 1 9000 3 1:00 python big.py\n 21 1 70 0 1:00 zsh\n')
>>> [(r['pid'], r['program'], r['rss_mb']) for r in outside_claude(
...     procs, claude=lambda c: c.startswith('claude'), unit_of=lambda pid: '', top=2)]
[(20, 'python big.py', 9), (21, 'zsh', 0)]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.resources.parse_ps(text)

The lines of `ps -axww -o pid=,ppid=,rss=,pcpu=,etime=,command=`; a line it cannot
read is skipped.

```pycon
>>> [p.program for p in parse_ps('  1 0 100 0.0 3-00:00:00 /sbin/launchd\n'
...                              ' 42 1 2048 12.5 05:00 /usr/bin/claude --resume x\n'
...                              'junk\n')]
['launchd', 'claude']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Proc`](#crowsnest.resources.Proc)]

### crowsnest.resources.program_of(command)

A command line’s program, and for an interpreter the script or module it runs.

```pycon
>>> program_of('/usr/bin/python3.12 /x/bin/crowsnest publish --all-homes')
'python3.12 crowsnest publish'
>>> program_of('python -m pytest -q'), program_of('/Applications/Dropbox.app/Contents/MacOS/Dropbox /x')
('python -m pytest', 'Dropbox')
>>> program_of('node (vitest 2)')
'node (vitest 2)'
```

Its name goes into a push, so an argument is named only where it reads as a script’s
or a subcommand’s name, and code given on the command line (`-c`) never is:

```pycon
>>> program_of('node https://ana:pw@example.org'), program_of('sh -c "deploy x"')
('node', 'sh')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.resources.proposal(found, got, settings, `*`, sessions=(), closed=())

The proposal for the person: close the sessions the reaper did not
([`command_of()`](#crowsnest.resources.command_of) makes it one line).

`found` is [`crowsnest.guard.finished()`](crowsnest.guard.html.md#crowsnest.guard.finished)’s answer (`None`: not looked at this
time). Proposed for closing: its finished sessions the reaper did not close, the ones
idle `propose_idle_days` or more that it lists for review (their ledger does not say
they are done), oldest first, and, as a part of its own, the ones that said they can
be archived. `closed` (ids the reaper just closed) are left out. Each entry keeps
the session’s registry status time from `sessions`: [`still_proposed()`](#crowsnest.resources.still_proposed) drops one
that has done anything since, and a session not live now is not proposed.

```pycon
>>> from types import SimpleNamespace as S
>>> from crowsnest.config import GuardSettings
>>> s = GuardSettings(resources=True)
>>> plan = [{'session': {'session_id': i, 'name': n, 'idle_hours': h}}
...         for i, n, h in (('a', 'x', 100), ('b', 'y', 10), ('c', 'z', 200))]
>>> live = [S(session_id=i, status_since=1.0) for i in 'abc']
>>> got = proposal({'finished': [], 'review': ['a', 'b', 'c'], 'archivable': [],
...                 'plan': plan}, {}, s, sessions=live)
>>> command_of(got)
'crowsnest close --all-homes -- c a'
>>> [(e['name'], e['idle_days']) for e in got['sessions']]
[('z', 8.3), ('x', 4.2)]
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.resources.reading(\*, sessions=(), settings=None, ps=<function dflt_ps>, load=<function load_figure>, memory=None, disk=<function disk_figure>, bin_list=<function dflt_bin_list>, bin_cleared=<function dflt_bin_cleared>, queue_list=None, writes=None, swap=None, config=None, now=None)

One reading of the machine: `load`, `memory`, `disk`, `bin`, `queues`
(its landers and cadences, `queue_list()`, default [`dflt_queues()`](#crowsnest.resources.dflt_queues) over the
`config` file), `claude` (the sessions’ share), `top` (all
processes), `outside` (the largest processes in no Claude tree, #646), and `writes`: each process’s bytes written so far (`writes(pids)`,
default [`crowsnest.diskio.written()`](crowsnest.diskio.html.md#crowsnest.diskio.written)), which [`check()`](#crowsnest.resources.check) turns into the biggest
writers since the last tick. The disk figure adds `swap_gb`, the disk swap takes
(`swap()`, default [`crowsnest.diskio.swap_bytes()`](crowsnest.diskio.html.md#crowsnest.diskio.swap_bytes)). A figure that cannot be read
carries an `error` (or is `None` for a missing bin tool); a reading never raises.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.resources.render(state, `*`, host='')

The guard’s page: the figures, the sessions and processes by memory and CPU, what
was closed and what is proposed. Self-contained: no script, no request anywhere.

```pycon
>>> page = render({'reading': {'load': {'1m': 1, '5m': 2, '15m': 3, 'cores': 4,
...                'per_core': 0.5}}, 'crossed': {}, 'at': 0})
>>> '<script' in page, 'Load' in page
(False, True)
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.resources.stalled_queues(docs)

The queues that stopped ticking on their own: `stopped`, and not switched off.

```pycon
>>> stalled_queues([{'name': 'a', 'stopped': True, 'state': 'validating'},
...                 {'name': 'b', 'stopped': True, 'state': 'off'},
...                 {'name': 'c', 'stopped': False}, 'junk'])
[{'name': 'a', 'stopped': True, 'state': 'validating'}]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.resources.still_proposed(prop, got, settings, `*`, sessions)

A stored proposal brought up to date without a pass: a session is kept only while
it is live with the registry status time it had at the pass (one that has done
anything since, or is gone, drops out).

```pycon
>>> from types import SimpleNamespace as S
>>> from crowsnest.config import GuardSettings
>>> prop = {'sessions': [{'session_id': 'a', 'status_since': 1.0},
...                      {'session_id': 'b', 'status_since': 1.0},
...                      {'session_id': 'c', 'status_since': 1.0}], 'archivable': []}
>>> live = [S(session_id='a', status_since=1.0), S(session_id='b', status_since=9.0)]
>>> still_proposed(prop, {}, GuardSettings(), sessions=live)['command']
'crowsnest close --all-homes -- a'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.resources.top_processes(procs, `*`, top=5)

The busiest and largest processes of all, by program name only.

```pycon
>>> got = top_processes(parse_ps(' 1 0 10 90 1:00 /a/sync\n 2 0 900 1 1:00 /b/db\n'), top=1)
>>> got['by_cpu'][0]['program'], got['by_memory'][0]['program']
('sync', 'db')
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.resources.unit_of_cgroup(text)

The unit in a `/proc/<pid>/cgroup` text: the unified (v2) line’s path, else the
first v1 line’s, last part (each line is `id:controllers:path`; a path may hold a
colon).

```pycon
>>> unit_of_cgroup('0::/user.slice/user-0.slice/session-12.scope\n')
'session-12.scope'
>>> unit_of_cgroup('12:pids:/system.slice/a:b.service\n1:name=systemd:/x.scope\n')
'a:b.service'
>>> unit_of_cgroup('0::/\n'), unit_of_cgroup('')
('', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.resources.writers(state, got, `*`, now, hours)

The biggest writers since the last tick and over the last `hours`, and how free
space and swap changed over those hours; it moves the reading’s raw counters into
`state` (`write_counters`) and keeps a short history there (`writes_window`,
`free_history`). The first tick has nothing to compare with.

```pycon
>>> state = {}
>>> got = {'writes': {'counters': {'7': [1, 5 * GB, 'sync']}},
...        'disk': {'free_gb': 60.0, 'swap_gb': 10.0}}
>>> writers(state, got, now=0, hours=3)['since_last']
[]
>>> got = {'writes': {'counters': {'7': [1, 9 * GB, 'sync'], '8': [2, GB, 'db']}},
...        'disk': {'free_gb': 50.0, 'swap_gb': 13.0}}
>>> w = writers(state, got, now=600, hours=3)
>>> w['since_last'], w['free_change_gb'], w['swap_change_gb']
([{'program': 'sync', 'gb': 4.0}, {'program': 'db', 'gb': 1.0}], -10.0, 3.0)
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
