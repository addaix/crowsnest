# crowsnest.history

The guard’s metrics history: one JSON line per resource tick, kept for capacity planning.

The resource check ([`crowsnest.resources`](crowsnest.resources.html.md#module-crowsnest.resources)) overwrites its state every tick and keeps
only a few hours of free-space points, so a question such as “how often did swap pass
8 GB last month, and how many sessions were live then?” had no answer. With
`[guard] resources = true` and `history` left on (the default), every tick appends
one [`sample()`](#crowsnest.history.sample) of its reading to:

```default
data_dir()/guard/history/<host>/<YYYY-MM>.jsonl
```

A line holds figures only (load, memory, swap, disk, the bin, session counts by status,
the largest sessions by memory, each by session id, name, memory and status, and the
guard’s line also triage’s group counts, #599), never
transcript text. It is about half
a kilobyte; at one tick every five minutes that is under 60 MB a year per machine, so
nothing is pruned. A month is one file, which makes copying the history to another
machine (`rsync`) and dropping an old month both one-file operations.

The line is stored data: add a field only as optional, and bump [`VERSION`](#crowsnest.history.VERSION) with a
reader for the old shape.

```pycon
>>> import tempfile
>>> root = tempfile.mkdtemp()
>>> got = {'load': {'1m': 2.0, '5m': 3.0, '15m': 1.0, 'cores': 4, 'per_core': 0.75},
...        'memory': {'available_percent': 40.0, 'pressure': 1, 'swap_used': 2 * 1024**3,
...                   'total': 8 * 1024**3, 'claude_mb': 900},
...        'disk': {'free_gb': 9.5, 'free_percent': 25.0, 'total_gb': 38.0},
...        'bin': {'gb': 0.4, 'items': 3},
...        'claude': {'sessions': 2, 'rss_mb': 900, 'by_memory': [
...            {'name': 'a', 'session_id': 'x', 'status': 'busy', 'rss_mb': 600}]}}
>>> row = sample(got, host='box', now=1797060000.0, statuses=['busy', 'idle'])
>>> row['mem']['swap_gb'], row['sessions'], row['top'][0]['name']
(2.0, {'busy': 1, 'idle': 1}, 'a')
>>> path = appender(root)(row)
>>> path.name, [r['host'] for r in rows(root)]
('2026-12.jsonl', ['box'])
```

### Module Attributes

| [`VERSION`](#crowsnest.history.VERSION)       | The shape of a line; a reader for an older one is kept when this changes.                                                                                                  |
|----------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`HISTORY_DIR`](#crowsnest.history.HISTORY_DIR)   | The folder under `data_dir()/guard/` that holds one folder per host.                                                                                                       |
| [`TOP_SESSIONS`](#crowsnest.history.TOP_SESSIONS)  | How many of the largest sessions (by memory) a line names.                                                                                                                 |
| [`TRIAGE_GROUPS`](#crowsnest.history.TRIAGE_GROUPS) | The groups a line's optional `triage` field counts (#599), as [`crowsnest.triage.GROUPS`](crowsnest.triage.html.md#crowsnest.triage.GROUPS) names them. |
| [`COLUMNS`](#crowsnest.history.COLUMNS)       | what a spreadsheet or a plot reads.                                                                                                                                        |

### Functions

| [`appender`](#crowsnest.history.appender)([root])                                | The default history store: `(row) -> path` appends `row` as one line to its host's file for its month, under [`history_root()`](#crowsnest.history.history_root).                                                                                                                        |
|--------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`flat`](#crowsnest.history.flat)(row)                                       | One line as [`COLUMNS`](#crowsnest.history.COLUMNS), for CSV: nested figures as `figure.key`, the crossed figures joined with `+`, a missing figure empty.                                                                                                                          |
| [`history_root`](#crowsnest.history.history_root)([root])                            | Where the history lives: `root`, else `data_dir()/guard/history`.                                                                                                                                                                                                                                    |
| [`host_folder`](#crowsnest.history.host_folder)(host)                               | A host name made safe as one folder name.                                                                                                                                                                                                                                                            |
| [`rows`](#crowsnest.history.rows)([root, since, host])                       | The history's lines, host by host, oldest first, from `since` (epoch seconds) on.                                                                                                                                                                                                                    |
| [`sample`](#crowsnest.history.sample)(reading, \*, host[, now, statuses, ...]) | One history line from a resource reading ([`crowsnest.resources.reading()`](crowsnest.resources.html.md#crowsnest.resources.reading)).                                                                                                                                               |
| [`triage_counts`](#crowsnest.history.triage_counts)(found)                            | `{group: how many sessions}` from a [`crowsnest.tools.triage()`](crowsnest.tools.html.md#crowsnest.tools.triage) answer, the optional `triage` field of a line (#599): whether sessions still say where they stand, kept over time.                                              |
| [`triage_share`](#crowsnest.history.triage_share)(rows, \*[, bucket_s])              | The unclassified share over time (#599): per `bucket_s` (a day) and host, the lines that carry `triage` counts, the share of live sessions that had not said where they stand (the mean of each line's share, so every tick weighs the same however many sessions were live), and the counts summed. |

### crowsnest.history.COLUMNS *= ('at', 'host', 'load.5m', 'load.per_core', 'mem.available_percent', 'mem.pressure', 'mem.swap_gb', 'mem.claude_mb', 'disk.free_gb', 'disk.free_percent', 'bin.gb', 'claude.sessions', 'sessions.busy', 'sessions.idle', 'sessions.waiting', 'crossed')*

what a spreadsheet or a plot reads.

* **Type:**
  The flat columns of [`flat()`](#crowsnest.history.flat), in order

### crowsnest.history.HISTORY_DIR *= 'history'*

The folder under `data_dir()/guard/` that holds one folder per host.

### crowsnest.history.TOP_SESSIONS *= 5*

How many of the largest sessions (by memory) a line names.

### crowsnest.history.TRIAGE_GROUPS *= ('needs_you', 'safe_to_close', 'working', 'assistant', 'unclassified')*

The groups a line’s optional `triage` field counts (#599), as
[`crowsnest.triage.GROUPS`](crowsnest.triage.html.md#crowsnest.triage.GROUPS) names them.

### crowsnest.history.VERSION *= 1*

The shape of a line; a reader for an older one is kept when this changes.

### crowsnest.history.appender(root=None)

The default history store: `(row) -> path` appends `row` as one line to its
host’s file for its month, under [`history_root()`](#crowsnest.history.history_root). The line goes in one
`write()` on an `O_APPEND` descriptor (a short write is finished by more), which
on a local filesystem keeps two writers’ lines whole; a synced or network data
folder does not promise that, and [`rows()`](#crowsnest.history.rows) skips a torn line.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)], [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)]

### crowsnest.history.flat(row)

One line as [`COLUMNS`](#crowsnest.history.COLUMNS), for CSV: nested figures as `figure.key`, the crossed
figures joined with `+`, a missing figure empty.

```pycon
>>> flat({'at': 'T', 'host': 'h', 'mem': {'swap_gb': 1.5}, 'crossed': ['swap']})['mem.swap_gb']
1.5
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.history.history_root(root=None)

Where the history lives: `root`, else `data_dir()/guard/history`.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.history.host_folder(host)

A host name made safe as one folder name.

```pycon
>>> host_folder('mac.local'), host_folder('../x'), host_folder('')
('mac.local', '_.._x', 'unknown')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.history.rows(root=None, `*`, since=None, host=None)

The history’s lines, host by host, oldest first, from `since` (epoch seconds) on.

`host` keeps one host’s folder. A line that does not parse, or is not a mapping, is
skipped: a torn last line after a crash must not hide the month. This is the one
place a line’s `v` is read: a line from a newer writer (`v` above
[`VERSION`](#crowsnest.history.VERSION)) is skipped, and a reader for an older shape goes here.

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterator)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.history.sample(reading, `*`, host, now=None, statuses=(), crossed=(), top=5)

One history line from a resource reading ([`crowsnest.resources.reading()`](crowsnest.resources.html.md#crowsnest.resources.reading)).

`statuses` are the live sessions’ statuses (counted, `None` as `unknown`);
`crossed` the figures over their thresholds this tick. A figure the reading could
not read is `{"error": true}`, a figure it does not have is absent.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.history.triage_counts(found)

`{group: how many sessions}` from a [`crowsnest.tools.triage()`](crowsnest.tools.html.md#crowsnest.tools.triage) answer, the
optional `triage` field of a line (#599): whether sessions still say where they
stand, kept over time.

```pycon
>>> triage_counts({"groups": {"working": [1, 2], "unclassified": [3]}})["unclassified"]
1
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.history.triage_share(rows, `*`, bucket_s=86400)

The unclassified share over time (#599): per `bucket_s` (a day) and host, the
lines that carry `triage` counts, the share of live sessions that had not said
where they stand (the mean of each line’s share, so every tick weighs the same
however many sessions were live), and the counts summed. Lines without the field, or whose
count failed, are left out; a bucket with no session counts no share.

```pycon
>>> rows = [{"t": 0, "host": "a", "triage": {"unclassified": 1, "working": 1}},
...         {"t": 60, "host": "a", "triage": {"unclassified": 3, "working": 1}},
...         {"t": 120, "host": "a", "mem": {}}]
>>> [(b["samples"], b["unclassified_share"]) for b in triage_share(rows)]
[(2, 0.625)]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]
