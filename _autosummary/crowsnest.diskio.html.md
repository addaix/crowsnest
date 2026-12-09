# crowsnest.diskio

How much each process has written to disk, and how much disk swap takes (#381).

A full disk’s question is “what is writing?”, and a folder walk answers it slowly and only
for the folders it walks. The system already counts every process’s bytes written: on
macOS `proc_pid_rusage` (`ri_diskio_byteswritten`), on Linux `/proc/<pid>/io`
(`write_bytes`). Read twice, the difference names the writers in between, in well under
a second for a thousand processes.

Two limits: a counter is bytes *written*, rewrites included, so a process rewriting one
small database names itself without growing anything (the free-space change says what
grew); and a process that starts and exits between two readings is never seen. Only the
processes this user may read are counted (on macOS, not root’s daemons).

```pycon
>>> counters = {1: (100, 5 * 10**9), 2: (200, 10**9)}
>>> later = {1: (100, 8 * 10**9), 2: (999, 10**9), 3: (300, 10**8)}
>>> grew(counters, later)
{1: 3000000000, 2: 1000000000, 3: 100000000}
```

### Module Attributes

| [`RUSAGE_INFO_V2`](#crowsnest.diskio.RUSAGE_INFO_V2)   | `proc_pid_rusage`'s flavour holding the disk counters.   |
|-------------------------------------------------------------------|----------------------------------------------------------|
| [`SYSCTL_TIMEOUT_S`](#crowsnest.diskio.SYSCTL_TIMEOUT_S) | How long `sysctl` may take.                              |

### Functions

| [`grew`](#crowsnest.diskio.grew)(before, after)   | Bytes each process in `after` wrote since `before`: its whole counter when it is new (or its pid was reused), never a negative figure.                   |
|------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`swap_bytes`](#crowsnest.diskio.swap_bytes)(\*[, run]) | The disk macOS swap files take (`vm.swapusage`'s total); `None` elsewhere, where swap is a partition or a file of fixed size that never eats free space. |
| [`written`](#crowsnest.diskio.written)(pids)         | `{pid: (start, bytes written)}` for each of `pids` this user may read; `start` tells a reused pid from the process that had it.                          |

### crowsnest.diskio.RUSAGE_INFO_V2 *= 2*

`proc_pid_rusage`’s flavour holding the disk counters.

### crowsnest.diskio.SYSCTL_TIMEOUT_S *= 5.0*

How long `sysctl` may take.

### crowsnest.diskio.grew(before, after)

Bytes each process in `after` wrote since `before`: its whole counter when it
is new (or its pid was reused), never a negative figure.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`int`](https://docs.python.org/3/builtins/functions.html#int)]

### crowsnest.diskio.swap_bytes(\*, run=<function run>)

The disk macOS swap files take (`vm.swapusage`’s total); `None` elsewhere, where
swap is a partition or a file of fixed size that never eats free space.

```pycon
>>> done = lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=(
...     'total = 17408.00M  used = 16068.31M  free = 1339.69M  (encrypted)\n'))
>>> swap_bytes(run=done) if sys.platform == 'darwin' else 17408 * 1024 * 1024
18253611008
```

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.diskio.written(pids)

`{pid: (start, bytes written)}` for each of `pids` this user may read; `start`
tells a reused pid from the process that had it. Empty where the system has no such
counter.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`int`](https://docs.python.org/3/builtins/functions.html#int)]]
