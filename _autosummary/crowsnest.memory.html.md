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

| [`dflt_ps`](#crowsnest.memory.dflt_ps)()                                 | The process listing: pid, parent pid, resident kilobytes and command, per line.   |
|--------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`measure`](#crowsnest.memory.measure)(\*[, ps, sessions, machine, top]) | The memory each live session of this machine holds, largest first.                |
| [`parse_ps`](#crowsnest.memory.parse_ps)(text)                            | `{pid: {ppid, rss_kb, name}}` from a listing; a line that is not one is skipped.  |
| [`tree_of`](#crowsnest.memory.tree_of)(root, procs, \*[, top])           | A process and its descendants: `{rss_kb, self_kb, children_kb, children}`.        |

### crowsnest.memory.TOP_CHILDREN *= 3*

How many of a session’s largest descendants (by command name) are listed.

### crowsnest.memory.dflt_ps()

The process listing: pid, parent pid, resident kilobytes and command, per line.

Empty text when `ps` is missing or fails: a measure never raises.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.memory.measure(, ps=None, sessions=None, machine=None, top=3)

The memory each live session of this machine holds, largest first.

`{"sessions": [{session_id, label, pid, rss_mb, self_mb, children_mb, children}],
"total_mb", "machine"}`. `machine` is [`crowsnest.pressure.reading()`](crowsnest.pressure.html.md#crowsnest.pressure.reading)’s mapping
(never an exception: `{"error": ...}` when it cannot be read). A session whose
process is not in the listing is listed with `rss_mb` 0 and `gone: true`; a listing
that could not be read at all says so in `error` and lists no sizes.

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

### crowsnest.memory.tree_of(root, procs, , top=3)

A process and its descendants: `{rss_kb, self_kb, children_kb, children}`.

`children` is the `top` largest descendant command names, each
`{name, count, rss_kb}`, biggest first. A root that is not in the listing counts 0.
A cycle in a (corrupt) listing is walked once.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
