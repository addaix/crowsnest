# crowsnest.vanished

Sessions that vanished without crowsnest closing them (#646).

The guard’s OOM tiers make the kernel kill every unprotected Claude session before an
ordinary process. That is the intent when the sessions themselves fill memory; when an
outside process does, the kernel’s OOM killer can take every session in minutes, and the
next tick would just count fewer of them.

So each guard tick remembers every session it saw in the last [`WINDOW_S`](#crowsnest.vanished.WINDOW_S)
(`data_dir()/guard/seen.json`). A remembered session is *gone* when it is no longer
live, in a home this tick read, crowsnest did not close it (`reaped.jsonl`) and its
registry file is still there under the same id ([`registry_left()`](#crowsnest.vanished.registry_left)): a clean exit,
a `/exit` or crowsnest’s SIGTERM removes that file, a kill leaves it. So does closing
its terminal: measured on 2026-12-21 with Claude Code 2.1.353 on Linux, a `tmux
kill-session` (SIGHUP) removed the file, so closing panes is never a collapse. A kill
leaves it only until the next session starts: measured the same day, starting a new
session removed a SIGKILLed session’s file within seconds. So where the file is gone, the
kernel’s log is asked for its own record of killing that pid since the session was last
seen ([`kernel_kills()`](#crowsnest.vanished.kernel_kills), Linux, #687); a kill it does not hold (a person’s `kill
-9`) before any start still reads as a clean exit, never a false alarm. When the gone
are more than [`COLLAPSE_SHARE`](#crowsnest.vanished.COLLAPSE_SHARE) of the sessions seen in the window (at least
[`COLLAPSE_MIN`](#crowsnest.vanished.COLLAPSE_MIN) of those), the tick names the ones not yet told, with their
`claude --resume` lines, and pushes once. A collapse spread over several ticks still
counts, since the window holds them all; after a push, another needs a collapse of its
own among the sessions gone since ([`collapse()`](#crowsnest.vanished.collapse)). The state is written, with the
told ones marked, *before* the push: a state that cannot be written pushes nothing, so a
full disk never repeats the push every tick. A push that fails is tried again at the
next tick, within the window.

A guard that did not tick for a while (a long memory thrash) still compares: a state up
to [`SILENT_LIMIT_S`](#crowsnest.vanished.SILENT_LIMIT_S) old keeps the sessions of its own last window, so a collapse
during the silence is seen at the first tick after it (#668). A live session whose pid
another process has taken, proven by a different kernel start time (Linux only:
[`pid_reused()`](#crowsnest.vanished.pid_reused)), is not counted live: a dead session’s registry file whose pid
another `claude` took is not that session alive. Anything short of that proof counts
it live, as before. When the machine started after the lost sessions were last seen
([`machine_started()`](#crowsnest.vanished.machine_started)), the push says so: a restart ended them, not the OOM killer.

Everything is a seam of [`check()`](#crowsnest.vanished.check): `state_path`, `homes` (the homes this tick
read), `left` (whether a session’s registry file was left behind), `killed` (the pids
the kernel killed since a time), `booted` (when the machine started), `closed` (the ids
crowsnest closed since a time), `resume_of` (a lost session’s resume line), `notify`
and `now`.

```pycon
>>> COLLAPSE_SHARE, COLLAPSE_MIN, WINDOW_S
(0.5, 4, 1800.0)
```

### Module Attributes

| [`COLLAPSE_SHARE`](#crowsnest.vanished.COLLAPSE_SHARE)    | More than this share of the window's sessions gone unexplained is a collapse.                                                                          |
|--------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`COLLAPSE_MIN`](#crowsnest.vanished.COLLAPSE_MIN)      | two of three closing is a person tidying up.                                                                                                           |
| [`WINDOW_S`](#crowsnest.vanished.WINDOW_S)          | How long a session seen is remembered, in seconds; a state older than this, from a guard that did not tick, is a fresh start rather than a comparison. |
| [`SILENT_LIMIT_S`](#crowsnest.vanished.SILENT_LIMIT_S)    | a guard silent this long (ticks skipped in a memory thrash) still sees the sessions it last saw; an older one is a fresh start.                        |
| [`CLOCK_SLACK_S`](#crowsnest.vanished.CLOCK_SLACK_S)     | How far ahead of this tick's clock a saved time may be (a clock set back) and still be kept.                                                           |
| [`PUSH_NAMES`](#crowsnest.vanished.PUSH_NAMES)        | How many lost sessions a push names; the tick's result names them all.                                                                                 |
| [`PUSH_CHARS`](#crowsnest.vanished.PUSH_CHARS)        | ntfy shows about 4 KB.                                                                                                                                 |
| [`JOURNAL_TIMEOUT_S`](#crowsnest.vanished.JOURNAL_TIMEOUT_S) | How long the kernel's log may take to read.                                                                                                            |

### Functions

| [`check`](#crowsnest.vanished.check)(sessions, \*[, homes, state_path, ...])   | Fold this tick's live `sessions` into the window, and say what vanished: `{"seen", "now", "gone"}` and, on a collapse, `lost` (name, id and resume line of each not told before), `since` (when the first of the window was last seen), `restarted` (when the machine started again, if that is what ended them) and `pushed`.   |
|--------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`closed_at`](#crowsnest.vanished.closed_at)(since, \*[, log_path])                | [`closed_since()`](#crowsnest.vanished.closed_since) with when: `{session id: its last close}` (epoch seconds).                                                                                                                                                                                                       |
| [`closed_since`](#crowsnest.vanished.closed_since)(since, \*[, log_path])             | The ids of the sessions crowsnest closed (`reaped.jsonl`, `result: closed`) at or after `since` (epoch seconds); an unreadable log is none.                                                                                                                                                                                      |
| [`collapse`](#crowsnest.vanished.collapse)(window, \*[, share, least])            | The ids to tell about: the window's `gone` sessions not yet `told`, when the gone are more than `share` of the window and the window holds at least `least`; else `[]`.                                                                                                                                                          |
| [`home_of`](#crowsnest.vanished.home_of)(row)                                    | The account home a session's record belongs to, from its transcript's path (`<home>/projects/<project>/<id>.jsonl`); `''` when it has none.                                                                                                                                                                                      |
| [`kernel_kills`](#crowsnest.vanished.kernel_kills)(since, \*[, run, platform])        | `{pid: when}` for each process the kernel's OOM killer ended since `since` (epoch seconds), its latest kill of that pid; `{}` where there is no such log to read (no systemd journal, no right to it, another system).                                                                                                           |
| [`machine_started`](#crowsnest.vanished.machine_started)(\*[, stat])                     | When this machine started, in epoch seconds; `0.0` where it cannot be told.                                                                                                                                                                                                                                                      |
| [`pid_reused`](#crowsnest.vanished.pid_reused)(pid, proc_start, \*[, proc])         | Is `pid` *proven* to be another process than the one whose record says it started at `proc_start` (clock ticks since boot on Linux, `ps`'s start time on macOS)? Only when both starts were read in the same form and differ; anything it cannot tell (no `/proc`, another format, an unreadable stat) is `False`.               |
| [`push_body`](#crowsnest.vanished.push_body)(lost, \*, gone, seen, since[, ...])   | The push: how many vanished in the window, and the resume line of each one not told before (the first [`PUSH_NAMES`](#crowsnest.vanished.PUSH_NAMES)), under [`PUSH_CHARS`](#crowsnest.vanished.PUSH_CHARS).                                                                                           |
| [`registry_left`](#crowsnest.vanished.registry_left)(row)                              | Whether the session's registry file (`<home>/sessions/<pid>.json`) is still there under its id: Claude Code removes it on a clean exit and on SIGTERM, so a file left behind by a dead process is a kill (the OOM killer's, or a crash).                                                                                         |
| [`utc`](#crowsnest.vanished.utc)(at)                                         | `at` (epoch seconds) as a person reads it.                                                                                                                                                                                                                                                                                       |

### crowsnest.vanished.CLOCK_SLACK_S *= 60.0*

How far ahead of this tick’s clock a saved time may be (a clock set back) and still
be kept.

### crowsnest.vanished.COLLAPSE_MIN *= 4*

two of three closing is a
person tidying up.

* **Type:**
  Fewer sessions than this in the window is never a collapse

### crowsnest.vanished.COLLAPSE_SHARE *= 0.5*

More than this share of the window’s sessions gone unexplained is a collapse.

### crowsnest.vanished.JOURNAL_TIMEOUT_S *= 10.0*

How long the kernel’s log may take to read.

### crowsnest.vanished.PUSH_CHARS *= 3800*

ntfy shows about 4 KB.

### crowsnest.vanished.PUSH_NAMES *= 12*

How many lost sessions a push names; the tick’s result names them all.

### crowsnest.vanished.SILENT_LIMIT_S *= 21600.0*

a guard silent this long
(ticks skipped in a memory thrash) still sees the sessions it last saw; an older one
is a fresh start. Bounded because *gone* needs a registry file left behind, and a
crash days ago is not today’s collapse.

* **Type:**
  How old a saved state may be and still be compared (#668)

### crowsnest.vanished.WINDOW_S *= 1800.0*

How long a session seen is remembered, in seconds; a state older than this, from a
guard that did not tick, is a fresh start rather than a comparison.

### crowsnest.vanished.check(sessions, \*, homes=None, state_path=None, left=None, closed=<function closed_at>, resume_of=<function \_resume>, notify=None, now=None, reused=<function pid_reused>, killed=None, booted=None)

Fold this tick’s live `sessions` into the window, and say what vanished:
`{"seen", "now", "gone"}` and, on a collapse, `lost` (name, id and resume line of
each not told before), `since` (when the first of the window was last seen),
`restarted` (when the machine started again, if that is what ended them) and
`pushed`. `homes` are the homes this tick read: a
remembered session of another home is carried, never counted as gone (`None`:
every home was read). A state it cannot write is `error`, and then nothing is
pushed; it never raises past that. `reused(pid, proc_start)` says whether a live
session’s pid is proven to be another process now (default [`pid_reused()`](#crowsnest.vanished.pid_reused));
one that is, is not counted live. `closed(since)` are the ids crowsnest closed;
given with when (a mapping, the default), a session resumed since is not one.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.vanished.closed_at(since, `*`, log_path=None)

[`closed_since()`](#crowsnest.vanished.closed_since) with when: `{session id: its last close}` (epoch seconds).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`float`](https://docs.python.org/3/builtins/functions.html#float)]

### crowsnest.vanished.closed_since(since, `*`, log_path=None)

The ids of the sessions crowsnest closed (`reaped.jsonl`, `result: closed`)
at or after `since` (epoch seconds); an unreadable log is none.

* **Return type:**
  [`set`](https://docs.python.org/3/builtins/stdtypes.html#set)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.vanished.collapse(window, `*`, share=0.5, least=4)

The ids to tell about: the window’s `gone` sessions not yet `told`, when the
gone are more than `share` of the window and the window holds at least `least`;
else `[]`. Once some were told, the untold must make a collapse of their own: at
least `least` of them, more than `share` of themselves and the sessions not gone.

```pycon
>>> w = {str(i): {'gone': i > 1} for i in range(6)}
>>> collapse(w)
['2', '3', '4', '5']
>>> collapse({str(i): {'gone': i > 2} for i in range(6)})  # half is not more
[]
>>> collapse({str(i): {'gone': True} for i in range(3)})  # too few
[]
>>> told = {str(i): {'gone': True, 'told': True} for i in range(6)}
>>> collapse({**told, 'a': {}, 'b': {'gone': True}})  # one more after a push: wait
[]
>>> sorted(collapse({**told, **{c: {'gone': True} for c in 'abcd'}, 'e': {}}))
['a', 'b', 'c', 'd']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.vanished.home_of(row)

The account home a session’s record belongs to, from its transcript’s path
(`<home>/projects/<project>/<id>.jsonl`); `''` when it has none.

```pycon
>>> home_of({'transcript': '/h/.claude-iq/projects/p/abc.jsonl'})
'/h/.claude-iq'
>>> home_of({'transcript': ''})
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.vanished.kernel_kills(since, \*, run=<function run>, platform=None)

`{pid: when}` for each process the kernel’s OOM killer ended since `since`
(epoch seconds), its latest kill of that pid; `{}` where there is no such log to
read (no systemd journal, no right to it, another system).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`float`](https://docs.python.org/3/builtins/functions.html#float)]

### crowsnest.vanished.machine_started(`*`, stat='/proc/stat')

When this machine started, in epoch seconds; `0.0` where it cannot be told.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### crowsnest.vanished.pid_reused(pid, proc_start, `*`, proc=PosixPath('/proc'))

Is `pid` *proven* to be another process than the one whose record says it
started at `proc_start` (clock ticks since boot on Linux, `ps`’s start time on
macOS)? Only when both starts were read in the same form and differ; anything it
cannot tell (no `/proc`, another format, an unreadable stat) is `False`. The
opposite default to `crowsnest.guard.same_process()`, which keeps on doubt: here
a wrong `True` would raise a collapse alarm (#668’s review).

```pycon
>>> pid_reused(1, '', proc=Path('/nonexistent'))
False
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.vanished.push_body(lost, `*`, gone, seen, since, restarted=0.0)

The push: how many vanished in the window, and the resume line of each one not
told before (the first [`PUSH_NAMES`](#crowsnest.vanished.PUSH_NAMES)), under [`PUSH_CHARS`](#crowsnest.vanished.PUSH_CHARS). `restarted`:
when the machine started again, if that is what ended them.

```pycon
>>> print(push_body([{'name': 'w1', 'session_id': 'a', 'resume': 'claude --resume a'}],
...                 gone=3, seen=5, since=0))
3 of 5 sessions seen since 1970-01-01 00:00 UTC vanished, not closed by crowsnest (an OOM kill?). Resume:
w1: claude --resume a
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.vanished.registry_left(row)

Whether the session’s registry file (`<home>/sessions/<pid>.json`) is still
there under its id: Claude Code removes it on a clean exit and on SIGTERM, so a file
left behind by a dead process is a kill (the OOM killer’s, or a crash).

```pycon
>>> registry_left({'transcript': '/nonexistent/projects/p/a.jsonl', 'pid': 1,
...                'session_id': 'a'})
False
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.vanished.utc(at)

`at` (epoch seconds) as a person reads it.

```pycon
>>> utc(0)
'1970-01-01 00:00 UTC'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
