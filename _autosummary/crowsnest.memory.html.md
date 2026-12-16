# crowsnest.memory

What each live session holds in memory: its process tree’s resident size (#516).

The number of sessions left open is the steady cost of a machine running many of them,
and the short-lived processes they start are the spiky one. This module measures both from
one `ps` listing: for each live session on this machine, the `claude` process, its
descendants, their total and the largest descendants by command name. It is read-only: it
closes nothing and starts nothing, and it makes the cost of each open session visible
where the decision to close it is made (`crowsnest close --finished`).

Seams
: `ps=` `() -> text` (default one `ps -axo pid=,ppid=,rss=,comm=` call per run);
  `sessions=` `() -> [LiveSession]` (default the registry’s live sessions of this
  machine); `machine=` `() -> mapping` (default [`crowsnest.pressure.reading()`](crowsnest.pressure.html.md#crowsnest.pressure.reading)).

A session on another machine has no process here and is left out: a pid means something
only where it runs (`crowsnest.registry.is_local()`).

```pycon
>>> text = '1 0 100 launchd\n10 1 2048 claude\n11 10 1024 node\n12 10 512 node'
>>> procs = parse_ps(text)
>>> tree_of(10, procs)['rss_kb'], tree_of(10, procs)['children'][0]
(3584, {'name': 'node', 'count': 2, 'rss_kb': 1536})
```

### Module Attributes

| [`TOP_CHILDREN`](#crowsnest.memory.TOP_CHILDREN)   | How many of a session's largest descendants (by command name) are listed.   |
|-----------------------------------------------------------------|-----------------------------------------------------------------------------|

### Functions

| [`dflt_env`](#crowsnest.memory.dflt_env)(pid)                                   | A process's environment as text, `""` when it cannot be read (another user's, gone, or no reader on this system).        |
|--------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------|
| [`dflt_ps`](#crowsnest.memory.dflt_ps)()                                       | The process listing: pid, parent pid, resident kilobytes and command, per line.                                          |
| [`measure`](#crowsnest.memory.measure)(\*[, ps, sessions, machine, top])       | The memory each live session of this machine holds, largest first.                                                       |
| [`orphan_lines`](#crowsnest.memory.orphan_lines)(report)                            | `report` ([`orphans()`](#crowsnest.memory.orphans)) as text: one line per process, then the kill line. |
| [`orphans`](#crowsnest.memory.orphans)(\*[, ps, env, names, me, command, ...]) | The processes a session left running after it exited, largest first (#518).                                              |
| [`parse_ps`](#crowsnest.memory.parse_ps)(text)                                  | `{pid: {ppid, rss_kb, name}}` from a listing; a line that is not one is skipped.                                         |
| [`tree_of`](#crowsnest.memory.tree_of)(root, procs, \*[, top])                 | A process and its descendants: `{rss_kb, self_kb, children_kb, children}`.                                               |

### crowsnest.memory.TOP_CHILDREN *= 3*

How many of a session’s largest descendants (by command name) are listed.

### crowsnest.memory.dflt_env(pid)

A process’s environment as text, `""` when it cannot be read (another user’s,
gone, or no reader on this system). Linux reads `/proc/PID/environ`; macOS asks
`ps -wwE` (which appends the environment to the command, for your own processes).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.memory.dflt_ps()

The process listing: pid, parent pid, resident kilobytes and command, per line.

Empty text when `ps` is missing or fails: a measure never raises.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.memory.measure(`*`, ps=None, sessions=None, machine=None, top=3)

The memory each live session of this machine holds, largest first.

`{"sessions": [{session_id, label, pid, rss_mb, self_mb, children_mb, children}],
"total_mb", "machine"}`. `machine` is [`crowsnest.pressure.reading()`](crowsnest.pressure.html.md#crowsnest.pressure.reading)’s mapping
(never an exception: `{"error": ...}` when it cannot be read). A session whose
process is not in the listing is listed with `rss_mb` 0 and `gone: true`; a listing
that could not be read at all says so in `error` and lists no sizes.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.memory.orphan_lines(report)

`report` ([`orphans()`](#crowsnest.memory.orphans)) as text: one line per process, then the kill line.

```pycon
>>> orphan_lines({'orphans': [{'pid': 60, 'name': 'node', 'rss_mb': 3.0,
...     'session_id': 'abcdef12-0000', 'session': 'w1'}], 'total_mb': 3.0, 'kill': 'k'})[0]
'60  node  3 MB  from w1 (abcdef12)'
```

* **Return type:**
  [`Sequence`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Sequence)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.memory.orphans(`*`, ps=None, env=None, names=None, me=None, command=None, started=None)

The processes a session left running after it exited, largest first (#518).

A process counts when its parent is init/launchd (it was adopted: whoever started it
is gone), its environment still names a Claude Code session (`CLAUDE_PID`), and
that pid is no longer a live Claude Code here (a versioned install and node/bun
running it count). Never listed (#547): Claude Code itself, a terminal multiplexer
server (tmux, screen), and any process with a live Claude Code among its
descendants, so the kill line can never end a running session. Its size is its whole
process tree, and the `kill` line names every process in it (a SIGTERM to the top
alone leaves its children re-adopted and running). Nothing is killed: a dev server that outlived its
session may be wanted, so the line (SIGTERM) is for a person to run or not.

`{"orphans": [{pid, name, rss_mb, session_id, session}], "total_mb", "kill"}`;
`session` is the closed session’s name from the recent-sessions record, `""` when
it holds none. Seams: `ps` (the listing), `env` (`pid -> environment text`),
`names` (`session id -> name`), `me` (this process: neither it nor any process
above it is listed), `command` (`pid -> full command line`, read when the
listing’s name does not settle whether a process is Claude Code).

```pycon
>>> listing = '1 0 1 launchd\n50 1 9 claude\n60 1 2048 node\n61 60 1024 node\n70 1 512 python'
>>> envs = {60: 'PATH=/x CLAUDE_PID=40 CLAUDE_CODE_SESSION_ID=abcdef12-0000', 70: 'CLAUDE_PID=50'}
>>> got = orphans(ps=lambda: listing, env=lambda p: envs.get(p, ''), names=lambda s: 'w1',
...               command=lambda p: 'node server.js', started=lambda p: '')
>>> [(o['pid'], o['rss_mb'], o['session']) for o in got['orphans']], got['kill']
([(60, 3.0, 'w1')], 'crowsnest memory --orphans --kill 60:abcdef12,61:abcdef12')
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.memory.parse_ps(text)

`{pid: {ppid, rss_kb, name}}` from a listing; a line that is not one is skipped.

The name is the command’s last path part, so `/usr/bin/node` and `node` are one.

```pycon
>>> parse_ps('5 1 10 /usr/bin/node\nbad line\n6 5 x y')[5]['name']
'node'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.memory.tree_of(root, procs, `*`, top=3)

A process and its descendants: `{rss_kb, self_kb, children_kb, children}`.

`children` is the `top` largest descendant command names, each
`{name, count, rss_kb}`, biggest first. A root that is not in the listing counts 0.
A cycle in a (corrupt) listing is walked once.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
