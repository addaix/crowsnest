# crowsnest.locks

One process at a time: a non-blocking file lock for a tick (the lander, a cadence).

`held(path)` yields `True` when this process holds the lock at `path`, `False`
when another does. Without `fcntl` (not POSIX) there is no lock to take and it yields
`True`, as the courier’s lock does: a timer on such a machine runs one tick at a time
anyway.

### Functions

| [`held`](#crowsnest.locks.held)(path)   | Yield whether this process holds the exclusive lock on `path` (made if absent).   |
|---------------------------------------------------------------|-----------------------------------------------------------------------------------|

### crowsnest.locks.held(path)

Yield whether this process holds the exclusive lock on `path` (made if absent).

```pycon
>>> import tempfile, os
>>> where = os.path.join(tempfile.mkdtemp(), 'tick.lock')
>>> with held(where) as mine:
...     mine
True
```
