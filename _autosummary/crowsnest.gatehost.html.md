# crowsnest.gatehost

What a gate run needs of the machine, and whether the machine is what failed it (#717).

The standing lander ([`crowsnest.lander`](crowsnest.lander.html.md#module-crowsnest.lander)) reads a failing gate as a fact about the
code. A full disk, a refused allocation or a killed process is a fact about the machine:
read as the code’s, it marks the default branch red and holds every ready change.

* [`machine_failure()`](#crowsnest.gatehost.machine_failure) tells the two apart from a gate run’s outcome;
* [`room_problem()`](#crowsnest.gatehost.room_problem) says when the disk is too full to start a run;
* [`gate_tmpdir()`](#crowsnest.gatehost.gate_tmpdir) gives a run a temporary folder on disk where the system’s is held in
  memory, emptied as each run starts.

Every sentence this module makes is fit for a public pull request: it names no folder.

### Module Attributes

| [`ON_DISK`](#crowsnest.gatehost.ON_DISK)       | the place for temporary files that is kept on disk.                                         |
|----------------------------------------------------------------|---------------------------------------------------------------------------------------------|
| [`MACHINE_MARKS`](#crowsnest.gatehost.MACHINE_MARKS) | What a gate's log says when the machine failed it, with the words for it, first match wins. |

### Functions

| [`clear_leftovers`](#crowsnest.gatehost.clear_leftovers)(folder)                         | Empty a gate's own `folder` ([`dflt_tmpdir()`](#crowsnest.gatehost.dflt_tmpdir)) if it is there: a run that was killed could not, and what it left may be what keeps the next one from starting.                                                                                         |
|--------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`dflt_tmpdir`](#crowsnest.gatehost.dflt_tmpdir)(name, \*[, root])                   | The folder a gate run of `name` (a repository) gets as its `TMPDIR`: one of its own on disk ([`ON_DISK`](#crowsnest.gatehost.ON_DISK)) when the system's is held in memory, else `None` (the system's).                                                                              |
| [`gate_tmpdir`](#crowsnest.gatehost.gate_tmpdir)(folder, \*, empty)                  | Run a gate with `TMPDIR` set to `folder` (`None`: left as it is).                                                                                                                                                                                                                                    |
| [`held_in_memory`](#crowsnest.gatehost.held_in_memory)(folder, \*[, mounts])            | Whether `folder` is on a file system kept in memory (a `tmpfs`).                                                                                                                                                                                                                                     |
| [`machine_failure`](#crowsnest.gatehost.machine_failure)(outcome)                        | Why a failing gate `outcome` is the machine's failure, or `''` when it says something about the code: every error its log states carries one of [`MACHINE_MARKS`](#crowsnest.gatehost.MACHINE_MARKS), or it was killed outright (the kernel, out of memory) with no test reported failing. |
| [`room_problem`](#crowsnest.gatehost.room_problem)(folders, \*, min_free_gb[, usage]) | Why the disk under one of `folders` has too little room for a gate run, or `''`.                                                                                                                                                                                                                     |

### crowsnest.gatehost.MACHINE_MARKS *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Pattern](https://docs.python.org/3/library/re.html#re.Pattern)], ...]* *= (('its file-watch limit was reached', re.compile('ENOSPC[^\\\\n]\*file watchers')), ('its disk or temporary folder is full', re.compile('\\\\bENOSPC\\\\b|\\\\bEDQUOT\\\\b|(?i:no space left on device|disk quota exceeded|database or disk is full)')), ('it is out of memory', re.compile('\\\\bENOMEM\\\\b|(?i:cannot allocate memory)')), ('its test runner lost a worker', re.compile('\\\\[vitest-(?:worker|pool(?:-runner)?)\\\\]: (?:Timeout|Failed to)|Worker exited unexpectedly')))*

What a gate’s log says when the machine failed it, with the words for it, first match
wins. Only what no change to the code is likely to cause: a heap limit
(`JavaScript heap out of memory`) or a segfault may well be the code’s.

### crowsnest.gatehost.ON_DISK *= '/var/tmp'*

the
place for temporary files that is kept on disk.

* **Type:**
  Where a gate’s own temporary folder goes when the system’s is held in memory

### crowsnest.gatehost.clear_leftovers(folder)

Empty a gate’s own `folder` ([`dflt_tmpdir()`](#crowsnest.gatehost.dflt_tmpdir)) if it is there: a run that was
killed could not, and what it left may be what keeps the next one from starting.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.gatehost.dflt_tmpdir(name, `*`, root=None)

The folder a gate run of `name` (a repository) gets as its `TMPDIR`: one of its
own on disk ([`ON_DISK`](#crowsnest.gatehost.ON_DISK)) when the system’s is held in memory, else `None` (the
system’s).

Its path is short, since a Unix socket’s may hold about 100 characters and browsers
and test servers open theirs under `TMPDIR`, and like any temporary folder’s it goes
through no hidden folder and no application’s data, which some code treats apart.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.gatehost.gate_tmpdir(folder, `*`, empty)

Run a gate with `TMPDIR` set to `folder` (`None`: left as it is).

`empty` clears it before and after (not while another lander’s gate runs in it), and is only for a folder that is the caller’s
own (it is made private): what a run left there is what fills the disk for the next
one. A process a run left behind loses its files too. A folder that cannot be made
leaves `TMPDIR` as it is: the gate still runs.

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterator)[[`None`](https://docs.python.org/3/builtins/constants.html#None)]

### crowsnest.gatehost.held_in_memory(folder, `*`, mounts='/proc/mounts')

Whether `folder` is on a file system kept in memory (a `tmpfs`). False where
there is no mount table to read (macOS, whose temporary folder is on disk).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.gatehost.machine_failure(outcome)

Why a failing gate `outcome` is the machine’s failure, or `''` when it says
something about the code: every error its log states carries one of
[`MACHINE_MARKS`](#crowsnest.gatehost.MACHINE_MARKS), or it was killed outright (the kernel, out of memory) with no
test reported failing. One error of another kind makes the failure the code’s.

Read from the end of the log, which is all mergeset keeps.

```pycon
>>> from types import SimpleNamespace as N
>>> full = "Error: ENOSPC: no space left on device, open '/tmp/x/web/ab'"
>>> machine_failure(N(ok=False, stdout_tail=full, returncode=1))
'its disk or temporary folder is full'
>>> machine_failure(N(ok=False, stdout_tail=full + "\nAssertionError: 1 != 2", returncode=1))
''
>>> machine_failure(N(ok=False, stdout_tail="Killed", returncode=137))
'it is out of memory'
>>> machine_failure(N(ok=True, stdout_tail=full, returncode=0))
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.gatehost.room_problem(folders, \*, min_free_gb, usage=<function disk_usage>)

Why the disk under one of `folders` has too little room for a gate run, or
`''`. `min_free_gb` of 0 asks nothing; a folder it cannot read says nothing.

```pycon
>>> from types import SimpleNamespace as N
>>> room_problem(["/a"], min_free_gb=1, usage=lambda p: N(free=GB // 2))
'the disk has 0.5 GB free (under 1)'
>>> room_problem(["/a"], min_free_gb=1, usage=lambda p: N(free=2 * GB))
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
