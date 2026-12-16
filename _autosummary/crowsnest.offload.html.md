# crowsnest.offload

Moving work off an overloaded box (#635).

When one machine of a fleet stays overloaded while another sits idle, the cure is to
move work, and the guard can say where. This module holds the parts that do not depend
on the guard’s tick:

- [`Box`](#crowsnest.offload.Box) and [`read_boxes()`](#crowsnest.offload.read_boxes): the other boxes the config’s `[[boxes]]` names,
  and each one’s load, read over ssh next to this box’s own.
- [`with_room()`](#crowsnest.offload.with_room): the boxes whose load per core leaves room, emptiest first.
- [`handover_text()`](#crowsnest.offload.handover_text): the message the guard hands its handler session when the load
  stays over its threshold, with every box’s reading, the top consumers and the movable
  work (this box’s standing landers) with how to move each and how to move it back.
- [`box_path()`](#crowsnest.offload.box_path) and [`spawn_there()`](#crowsnest.offload.spawn_there): a new session started on a box with room
  (`crowsnest spawn --anywhere`), its folder translated through the box’s `paths`.

Running sessions are never moved: they finish where they are, and the reaper closes the
finished ones. Every reader is a keyword seam (`run=`), so no rule needs a second
machine to test.

### Module Attributes

| [`LOAD_PROBE`](#crowsnest.offload.LOAD_PROBE)        | the 1-, 5- and 15-minute averages, then its cores.                                                                                                              |
|--------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`CONNECT_TIMEOUT_S`](#crowsnest.offload.CONNECT_TIMEOUT_S) | Seconds an ssh connection may take to open, one load reading to finish, and a far spawn (which waits for its session to register) to answer.                    |
| [`ROOM_SHARE`](#crowsnest.offload.ROOM_SHARE)        | A box has room when its load per core is under this share of the alert threshold, so work moved there does not put it over at once and move back (a ping-pong). |
| [`MAX_FAR_PROMPT`](#crowsnest.offload.MAX_FAR_PROMPT)    | it travels as one argument through the far shell, and Linux refuses one argument over 128 KiB.                                                                  |

### Functions

| [`box_path`](#crowsnest.offload.box_path)(path, paths)                            | `path` with the longest matching local prefix of `paths` swapped for the box's.                                                                                                 |
|---------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`handover`](#crowsnest.offload.handover)(reading, crossed, minutes, \*, to, ...) | Hand a sustained load crossing to session `to`: read every box, pick the one with room, compose [`handover_text()`](#crowsnest.offload.handover_text) and `tell` it. |
| [`handover_text`](#crowsnest.offload.handover_text)(\*, host, figures, crossed, ...)   | The guard's message to its handler: what is wrong, every box's load, and the work that may move, by rule, with how to move it back.                                             |
| [`parse_probe`](#crowsnest.offload.parse_probe)(text)                                | [`LOAD_PROBE`](#crowsnest.offload.LOAD_PROBE)'s line read as the guard's load figure.                                                                             |
| [`read_box`](#crowsnest.offload.read_box)(box, \*[, run])                         | `{"box", "load"}` for one box, or `{"box", "error"}`: never raises.                                                                                                             |
| [`read_boxes`](#crowsnest.offload.read_boxes)(boxes, \*[, run])                     | Every box's reading, read at once, in the order given.                                                                                                                          |
| [`spawn_there`](#crowsnest.offload.spawn_there)(box, name, \*, cwd[, prompt, ...])   | Start session `name` on `box` with its own `crowsnest spawn`, in `cwd`'s folder there: `(exit code, stdout, stderr)` of the far spawn, whose codes mean what they mean here.    |
| [`ssh_call`](#crowsnest.offload.ssh_call)(dest, command, \*[, timeout])           | `(exit code, stdout, stderr)` of `command` on `dest`; [`FarTimeout`](#crowsnest.offload.FarTimeout) past `timeout`, `RuntimeError` when ssh cannot run at all.    |
| [`ssh_run`](#crowsnest.offload.ssh_run)(dest, command, \*[, timeout])            | `command`'s output on `dest`; `RuntimeError` naming why when it fails.                                                                                                          |
| [`with_room`](#crowsnest.offload.with_room)(readings, \*, per_core_above[, share]) | The readings of boxes with room, emptiest first: per-core load under `share` of the threshold.                                                                                  |

### Classes

| [`Box`](#crowsnest.offload.Box)(name, ssh[, command, probe, paths])   | One `[[boxes]]` entry: another machine work may move to.   |
|--------------------------------------------------------------------------------------------|------------------------------------------------------------|

### Exceptions

| [`FarTimeout`](#crowsnest.offload.FarTimeout)   | The far command did not answer in time: it may still have done its work.   |
|---------------------------------------------------------------|----------------------------------------------------------------------------|

### *class* crowsnest.offload.Box(name, ssh, command='crowsnest', probe="python3 -c 'import os; print(\*os.getloadavg(), os.cpu_count())'", paths=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One `[[boxes]]` entry: another machine work may move to.

`ssh` is the destination (`[user@]host` or an ssh alias); `command` the
`crowsnest` command there (a full path when a non-interactive shell does not find
it); `probe` what prints its load ([`LOAD_PROBE`](#crowsnest.offload.LOAD_PROBE)); `paths` pairs a folder
prefix here with the same folder there, so a session’s folder can be found on it.

```pycon
>>> Box('twb', ssh='twb').where('/srv/x')
''
>>> Box('twb', ssh='twb', paths=(('/Users/me/proj', '/root/proj'),)).where('/Users/me/proj/a')
'/root/proj/a'
```

#### where(path)

`path`’s folder on this box, or `''` when no `paths` prefix holds it.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.offload.CONNECT_TIMEOUT_S *= 5*

Seconds an ssh connection may take to open, one load reading to finish, and a far
spawn (which waits for its session to register) to answer.

### *exception* crowsnest.offload.FarTimeout

Bases: [`RuntimeError`](https://docs.python.org/3/builtins/exceptions.html#RuntimeError)

The far command did not answer in time: it may still have done its work.

### crowsnest.offload.LOAD_PROBE *= "python3 -c 'import os; print(\*os.getloadavg(), os.cpu_count())'"*

the 1-, 5- and 15-minute averages, then its cores.
Python, so it reads the same on Linux and macOS (`/proc/loadavg` is Linux only).

* **Type:**
  What a box runs to report its load

### crowsnest.offload.MAX_FAR_PROMPT *= 100000*

it travels as one argument through the far
shell, and Linux refuses one argument over 128 KiB.

* **Type:**
  The longest prompt a far spawn carries

### crowsnest.offload.ROOM_SHARE *= 0.5*

A box has room when its load per core is under this share of the alert threshold, so
work moved there does not put it over at once and move back (a ping-pong).

### crowsnest.offload.box_path(path, paths)

`path` with the longest matching local prefix of `paths` swapped for the box’s.

A prefix matches a whole folder only, never part of a name:

```pycon
>>> box_path('/a/bc/d', [('/a/b', '/x')])
''
>>> box_path('/a/b', [('/a/b', '/x')])
'/x'
>>> box_path('/a/b/c/d', [('/a', '/y'), ('/a/b', '/x')])
'/x/c/d'
>>> box_path('/a/b', [('/', '/srv')])
'/srv/a/b'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.offload.handover(reading, crossed, minutes, \*, to, host, per_core_above, boxes, landers=(), read=<function read_boxes>, tell)

Hand a sustained load crossing to session `to`: read every box, pick the one with
room, compose [`handover_text()`](#crowsnest.offload.handover_text) and `tell` it. Returns what was done, JSON-able:
`to`, `delivered`, `room` (the box’s name, or `''`), `boxes` (each reading),
`text`, and `why` when the message did not go.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.offload.handover_text(`*`, host, figures, crossed, minutes, boxes, room, landers, top=())

The guard’s message to its handler: what is wrong, every box’s load, and the work
that may move, by rule, with how to move it back.

```pycon
>>> print(handover_text(host='mac', figures=['Load 60 / 60 / 50 on 10 cores'],
...     crossed='load 6 per core', minutes=40, boxes=[{'box': 'iqb', 'load':
...     {'5m': 0.3, 'cores': 16, 'per_core': 0.02}}], room=[{'box': 'iqb'}],
...     landers=['me/app']).splitlines()[0])
The guard on mac: load 6 per core for 40 minutes. Move movable work to a box with room.
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.offload.parse_probe(text)

[`LOAD_PROBE`](#crowsnest.offload.LOAD_PROBE)’s line read as the guard’s load figure.

```pycon
>>> parse_probe('0.3 0.5 0.4 16')['per_core']
0.03
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.offload.read_box(box, \*, run=<function ssh_run>)

`{"box", "load"}` for one box, or `{"box", "error"}`: never raises.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.offload.read_boxes(boxes, \*, run=<function ssh_run>)

Every box’s reading, read at once, in the order given.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.offload.spawn_there(box, name, \*, cwd, prompt='', options=(), wait=0, run=<function ssh_call>)

Start session `name` on `box` with its own `crowsnest spawn`, in `cwd`’s
folder there: `(exit code, stdout, stderr)` of the far spawn, whose codes mean what
they mean here. `ValueError` when `cwd` has no place on the box or the prompt is
too long to carry; [`FarTimeout`](#crowsnest.offload.FarTimeout) when the box did not answer, so the session
may have started. `options` are further `crowsnest spawn` arguments; the box’s
`command` is put first as configured (it is the person’s, `~` included).

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.offload.ssh_call(dest, command, `*`, timeout=15.0)

`(exit code, stdout, stderr)` of `command` on `dest`; [`FarTimeout`](#crowsnest.offload.FarTimeout)
past `timeout`, `RuntimeError` when ssh cannot run at all.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.offload.ssh_run(dest, command, `*`, timeout=15.0)

`command`’s output on `dest`; `RuntimeError` naming why when it fails.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.offload.with_room(readings, `*`, per_core_above, share=0.5)

The readings of boxes with room, emptiest first: per-core load under `share` of
the threshold. An unreadable box never has room.

```pycon
>>> got = [{'box': 'a', 'load': {'per_core': 3.0}}, {'box': 'b', 'load': {'per_core': 0.1}},
...        {'box': 'c', 'error': 'down'}, {'box': 'd', 'load': {'per_core': 1.0}}]
>>> [r['box'] for r in with_room(got, per_core_above=4)]
['b', 'd']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]
