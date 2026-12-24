# crowsnest.locks

One process at a time: a file lock for a tick (the lander, a cadence), and one that
waits its turn, for a file two processes rewrite.

`held(path)` yields `True` when this process holds the lock at `path`, `False`
when another does. Without `fcntl` (not POSIX) there is no lock to take and it yields
`True`, as the courier’s lock does: a timer on such a machine runs one tick at a time
anyway. `waited(path)` is the same lock for a short read and write that must not be
skipped: it waits for the other process, up to `timeout` seconds.

### Module Attributes

| [`WAIT_S`](#crowsnest.locks.WAIT_S)   | How long [`waited()`](#crowsnest.locks.waited) waits, and how often it looks.   |
|-----------------------------------------------------------|-----------------------------------------------------------------------------------------------------|

### Functions

| [`held`](#crowsnest.locks.held)(path)                  | Yield whether this process holds the exclusive lock on `path` (made if absent).                                                |
|------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------|
| [`waited`](#crowsnest.locks.waited)(path, \*[, timeout]) | Hold the exclusive lock on `path` (made if absent) while the block runs, waiting for whoever has it; yield whether it is held. |

### crowsnest.locks.WAIT_S *= 5.0*

How long [`waited()`](#crowsnest.locks.waited) waits, and how often it looks. What it guards takes
milliseconds, so a longer wait means that the other process hangs.

### crowsnest.locks.held(path)

Yield whether this process holds the exclusive lock on `path` (made if absent).

```pycon
>>> import tempfile, os
>>> where = os.path.join(tempfile.mkdtemp(), 'tick.lock')
>>> with held(where) as mine:
...     mine
True
```

### crowsnest.locks.waited(path, `*`, timeout=5.0)

Hold the exclusive lock on `path` (made if absent) while the block runs, waiting
for whoever has it; yield whether it is held.

After `timeout`, or where the lock cannot be made or taken, the block runs without
it: a hook must neither hang nor drop what it was going to write. Not re-entrant: a
block that takes the same lock again waits the whole `timeout`.
