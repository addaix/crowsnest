# crowsnest.memlimit

A hard memory limit for a whole session, held by the kernel (#723).

The guard acts between ticks and on the whole machine: a process that takes gigabytes in
seconds falls between two ticks, and the kernel then picks a victim among every session.
A limit on the session’s own cgroup acts at once and only inside it. [`scope_argv()`](#crowsnest.memlimit.scope_argv) is
the `systemd-run --scope` line a spawner puts before `claude`: the session and
everything it starts, subagents’ shells included, share the limit. At the limit the kernel
stops the largest process inside: the runaway one, and the session carries on; where many
small processes fill it together, that can be `claude` itself, and the session ends.

* [`parse_size()`](#crowsnest.memlimit.parse_size) reads a size (`8G`, `1500M`);
* [`checked_scope()`](#crowsnest.memlimit.checked_scope) is the line, after proving on this machine that it holds;
* [`own_limit()`](#crowsnest.memlimit.own_limit) is the limit this process runs under, which a spawn hands on.

A process that systemd or a tmux server starts for the session is that server’s child,
not the session’s, and is outside the limit.

### Module Attributes

| [`SLICE`](#crowsnest.memlimit.SLICE)   | The slice every limited session runs in, so that one limit can be set on all of them together (`systemctl set-property crowsnest.slice MemoryMax=...`).   |
|----------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------|

### Functions

| [`checked_scope`](#crowsnest.memlimit.checked_scope)(limit, \*[, platform, user, run])   | [`scope_argv()`](#crowsnest.memlimit.scope_argv) for this machine, proven: a scope is started with it, reads its own limit back and returns an argument unchanged.   |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`own_limit`](#crowsnest.memlimit.own_limit)(\*[, proc, root])                       | The limit in bytes of the [`SLICE`](#crowsnest.memlimit.SLICE) scope this process runs in, `0` when it is in none.                                              |
| [`parse_size`](#crowsnest.memlimit.parse_size)(text)                                  | `text` in bytes, units of 1024 as systemd reads them; `0` for none.                                                                                                               |
| [`scope_argv`](#crowsnest.memlimit.scope_argv)(limit, \*[, swap, user])               | What to put before a command to run it, and all it starts, within `limit` bytes.                                                                                                  |

### crowsnest.memlimit.SLICE *= 'crowsnest.slice'*

The slice every limited session runs in, so that one limit can be set on all of them
together (`systemctl set-property crowsnest.slice MemoryMax=...`).

### crowsnest.memlimit.checked_scope(limit, \*, platform=None, user=None, run=<function run>)

[`scope_argv()`](#crowsnest.memlimit.scope_argv) for this machine, proven: a scope is started with it, reads
its own limit back and returns an argument unchanged. `ValueError` with the reason where the limit would not hold (no
systemd, no cgroup v2, a service manager that may not limit memory), since a session
started without the limit it was asked for is what the limit is there to prevent.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.memlimit.own_limit(`*`, proc='/proc/self/cgroup', root='/sys/fs/cgroup')

The limit in bytes of the [`SLICE`](#crowsnest.memlimit.SLICE) scope this process runs in, `0` when it
is in none.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### crowsnest.memlimit.parse_size(text)

`text` in bytes, units of 1024 as systemd reads them; `0` for none.

```pycon
>>> parse_size('1500M'), parse_size('8G') == 8 * 1024**3, parse_size('')
(1572864000, True, 0)
>>> parse_size('10M')
Traceback (most recent call last):
    ...
ValueError: a memory limit of '10M' would stop Claude Code itself: give at least 512M
```

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### crowsnest.memlimit.scope_argv(limit, `*`, swap=134217728, user=False)

What to put before a command to run it, and all it starts, within `limit` bytes.

`OOMPolicy=continue`: the process that goes over is stopped, not the whole scope.
`--expand-environment=no` (systemd 254): the command’s own `$` stays as written.
`user` asks the person’s own service manager, for one who is not root.

```pycon
>>> scope_argv(2**30)[:3], scope_argv(2**30, user=True)[-7]
(['systemd-run', '--scope', '--quiet'], '-p')
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
