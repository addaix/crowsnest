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
a `/exit` or crowsnest’s SIGTERM removes that file, a kill leaves it. When the gone
are more than [`COLLAPSE_SHARE`](#crowsnest.vanished.COLLAPSE_SHARE) of the sessions seen in the window (at least
[`COLLAPSE_MIN`](#crowsnest.vanished.COLLAPSE_MIN) of those), the tick names the ones not yet told, with their
`claude --resume` lines, and pushes once. A collapse spread over several ticks still
counts, since the window holds them all; after a push, another needs a collapse of its
own among the sessions gone since ([`collapse()`](#crowsnest.vanished.collapse)). The state is written, with the
told ones marked, *before* the push: a state that cannot be written pushes nothing, so a
full disk never repeats the push every tick. A push that fails is tried again at the
next tick, within the window.

Everything is a seam of [`check()`](#crowsnest.vanished.check): `state_path`, `homes` (the homes this tick
read), `left` (whether a session’s registry file was left behind), `closed` (the ids
crowsnest closed since a time), `resume_of` (a lost session’s resume line), `notify`
and `now`.

```pycon
>>> COLLAPSE_SHARE, COLLAPSE_MIN, WINDOW_S
(0.5, 4, 1800.0)
```

### Module Attributes

| [`COLLAPSE_SHARE`](#crowsnest.vanished.COLLAPSE_SHARE)   | More than this share of the window's sessions gone unexplained is a collapse.                                                                          |
|-------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`COLLAPSE_MIN`](#crowsnest.vanished.COLLAPSE_MIN)     | two of three closing is a person tidying up.                                                                                                           |
| [`WINDOW_S`](#crowsnest.vanished.WINDOW_S)         | How long a session seen is remembered, in seconds; a state older than this, from a guard that did not tick, is a fresh start rather than a comparison. |
| [`CLOCK_SLACK_S`](#crowsnest.vanished.CLOCK_SLACK_S)    | How far ahead of this tick's clock a saved time may be (a clock set back) and still be kept.                                                           |
| [`PUSH_NAMES`](#crowsnest.vanished.PUSH_NAMES)       | How many lost sessions a push names; the tick's result names them all.                                                                                 |
| [`PUSH_CHARS`](#crowsnest.vanished.PUSH_CHARS)       | ntfy shows about 4 KB.                                                                                                                                 |

### Functions

| [`check`](#crowsnest.vanished.check)(sessions, \*[, homes, state_path, ...])   | Fold this tick's live `sessions` into the window, and say what vanished: `{"seen", "now", "gone"}` and, on a collapse, `lost` (name, id and resume line of each not told before) and `pushed`.                                           |
|--------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`closed_since`](#crowsnest.vanished.closed_since)(since, \*[, log_path])             | The ids of the sessions crowsnest closed (`reaped.jsonl`, `result: closed`) at or after `since` (epoch seconds); an unreadable log is none.                                                                                              |
| [`collapse`](#crowsnest.vanished.collapse)(window, \*[, share, least])            | The ids to tell about: the window's `gone` sessions not yet `told`, when the gone are more than `share` of the window and the window holds at least `least`; else `[]`.                                                                  |
| [`home_of`](#crowsnest.vanished.home_of)(row)                                    | The account home a session's record belongs to, from its transcript's path (`<home>/projects/<project>/<id>.jsonl`); `''` when it has none.                                                                                              |
| [`push_body`](#crowsnest.vanished.push_body)(lost, \*, gone, seen, since)          | The push: how many vanished in the window, and the resume line of each one not told before (the first [`PUSH_NAMES`](#crowsnest.vanished.PUSH_NAMES)), under [`PUSH_CHARS`](#crowsnest.vanished.PUSH_CHARS).   |
| [`registry_left`](#crowsnest.vanished.registry_left)(row)                              | Whether the session's registry file (`<home>/sessions/<pid>.json`) is still there under its id: Claude Code removes it on a clean exit and on SIGTERM, so a file left behind by a dead process is a kill (the OOM killer's, or a crash). |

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

### crowsnest.vanished.PUSH_CHARS *= 3800*

ntfy shows about 4 KB.

### crowsnest.vanished.PUSH_NAMES *= 12*

How many lost sessions a push names; the tick’s result names them all.

### crowsnest.vanished.WINDOW_S *= 1800.0*

How long a session seen is remembered, in seconds; a state older than this, from a
guard that did not tick, is a fresh start rather than a comparison.

### crowsnest.vanished.check(sessions, \*, homes=None, state_path=None, left=None, closed=<function closed_since>, resume_of=<function \_resume>, notify=None, now=None)

Fold this tick’s live `sessions` into the window, and say what vanished:
`{"seen", "now", "gone"}` and, on a collapse, `lost` (name, id and resume line of
each not told before) and `pushed`. `homes` are the homes this tick read: a
remembered session of another home is carried, never counted as gone (`None`:
every home was read). A state it cannot write is `error`, and then nothing is
pushed; it never raises past that.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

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

### crowsnest.vanished.push_body(lost, `*`, gone, seen, since)

The push: how many vanished in the window, and the resume line of each one not
told before (the first [`PUSH_NAMES`](#crowsnest.vanished.PUSH_NAMES)), under [`PUSH_CHARS`](#crowsnest.vanished.PUSH_CHARS).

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
