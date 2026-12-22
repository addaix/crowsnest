# crowsnest.queues

Queue status: one small JSON file per lander, and the reader behind `crowsnest queue` (#201).

A lander (a merge train, a deploy cadence) runs as a loop or a timer on one machine.
Whether it is running, what its current batch waits on, and what it holds is otherwise
visible only by reading its own logs there. So each lander writes one document per tick
under the data directory, `queues/<name>.json`, and anything that can run `crowsnest`
(a phone surface, a voice connector, another session) reads them all with
[`read_all()`](#crowsnest.queues.read_all), which marks a queue whose last tick is older than
[`STOPPED_AFTER`](#crowsnest.queues.STOPPED_AFTER) intervals as stopped.

The document (every field optional except `name`):

```default
{"name": "lander-o-app", "kind": "lander", "running": true,
 "last_tick": "2026-12-03T18:00:00+00:00", "interval_s": 900,
 "state": "validating", "waiting_on": "the gate on 3 changes",
 "batch": [{"id": "#12", "title": "..."}],
 "counts": {"ready": 3, "landed_today": 7, "held": 1},
 "held": [{"id": "#9", "why": "waits for o/lib#4 to be released"}],
 "note": "..."}
```

`queues_dir=` is the seam: a test’s `tmp_path`, or a shared folder later.

### Module Attributes

| [`STOPPED_AFTER`](#crowsnest.queues.STOPPED_AFTER)   | A queue whose last tick is older than this many intervals reads as stopped.   |
|------------------------------------------------------------------|-------------------------------------------------------------------------------|

### Functions

| [`file_name`](#crowsnest.queues.file_name)(name)                                   | The file a queue's status is kept in.                                                                                                                                                                             |
|----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`line`](#crowsnest.queues.line)(doc, \*[, now])                              | One line for a person: name, state, what it waits on, how long a tick still running has run, counts.                                                                                                              |
| [`read_all`](#crowsnest.queues.read_all)([name, queues_dir, now])                 | Every queue's document (or only `name`'s), each with `stopped` set, by name.                                                                                                                                      |
| [`status_dir`](#crowsnest.queues.status_dir)([path])                                | Where the status files live: `path`, else `<data dir>/queues`.                                                                                                                                                    |
| [`stopped`](#crowsnest.queues.stopped)(doc, \*[, now])                           | True when the queue says it is not running, its last tick is too old, or a tick still running is past its `deadline` (#645: a lander's tick validating for hours past what its settings allow is hung, not busy). |
| [`write_status`](#crowsnest.queues.write_status)(name, status, \*[, queues_dir, now]) | Write `status` as queue `name`'s document, atomically; the file written.                                                                                                                                          |

### crowsnest.queues.STOPPED_AFTER *= 3*

A queue whose last tick is older than this many intervals reads as stopped.

### crowsnest.queues.file_name(name)

The file a queue’s status is kept in.

```pycon
>>> file_name('lander:Me/App')
'lander-me-app.json'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.queues.line(doc, `*`, now=None)

One line for a person: name, state, what it waits on, how long a tick still
running has run, counts.

```pycon
>>> line({'name': 'lander-o-app', 'state': 'validating', 'stopped': False,
...       'waiting_on': 'the gate', 'counts': {'ready': 2, 'held': 1},
...       'last_tick': '2026-12-03T10:00:00+00:00'})
'lander-o-app: validating (waiting on the gate); ready 2, held 1; last tick 2026-12-03T10:00:00+00:00'
>>> line({'name': 'cadence-deploy', 'state': 'off', 'running': False, 'stopped': True})
'cadence-deploy: off'
```

A lander the repository places elsewhere (`located`, #654) says where, and this
box’s old counts are left out:

```pycon
>>> line({'name': 'lander-o-app', 'stopped': True, 'counts': {'ready': 2},
...       'last_tick': '2026-12-01T10:00:00+00:00',
...       'located': {'where': 'elsewhere', 'host': 'twb',
...                   'last_tick': '2026-12-03T10:00:00+00:00'}})
'lander-o-app: runs on twb; last tick 2026-12-03T10:00:00+00:00 (the status here is from 2026-12-01T10:00:00+00:00)'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.queues.read_all(name='', `*`, queues_dir=None, now=None)

Every queue’s document (or only `name`’s), each with `stopped` set, by name.

A file that is not a JSON object is skipped: one broken writer must not hide the
others.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.queues.status_dir(path=None)

Where the status files live: `path`, else `<data dir>/queues`.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.queues.stopped(doc, `*`, now=None)

True when the queue says it is not running, its last tick is too old, or a tick
still running is past its `deadline` (#645: a lander’s tick validating for hours
past what its settings allow is hung, not busy).

```pycon
>>> stopped({'running': True, 'last_tick': '2026-12-03T10:00:00+00:00', 'interval_s': 600},
...         now=datetime(2026, 12, 3, 10, 29, tzinfo=timezone.utc))
False
>>> stopped({'running': True, 'last_tick': '2026-12-03T10:00:00+00:00', 'interval_s': 600},
...         now=datetime(2026, 12, 3, 10, 31, tzinfo=timezone.utc))
True
>>> stopped({'running': True, 'last_tick': '2026-12-03T10:00:00+00:00', 'interval_s': 60000,
...          'deadline': '2026-12-03T16:15:00+00:00'},
...         now=datetime(2026, 12, 3, 16, 16, tzinfo=timezone.utc))
True
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.queues.write_status(name, status, `*`, queues_dir=None, now=None)

Write `status` as queue `name`’s document, atomically; the file written.

`last_tick` defaults to now, and `name` is always the one given.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)
