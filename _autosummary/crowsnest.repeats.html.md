# crowsnest.repeats

An ask said again, with nothing said to the session in between, is not news (#810).

A session that waits on its person often ends every later turn with the same request, and
each of those turns ends because a background task reported, not because anyone answered.
The watch tells such an ask once.

Only one message can be a repeat, or be what another repeats: one that is nothing but the
sentence saying what the one thing is, and naming it by a link or an issue’s address:

```default
The only thing waiting on you is the yes for acme/app#12.
```

It is held back when the last ask told of that session was the same sentence and every
turn since ended with it. A message with a report above the sentence is told every time,
since the report may ask or change something too and its line may be cut before the
sentence, and so is any other wording: whether two free texts ask the same thing is a
guess, and a wrong guess hides a question from the person.

Two facts decide, written on the ask’s own line of the event log by the `Stop` hook,
which holds the whole message and the transcript: `ask_key` ([`ask_key()`](#crowsnest.repeats.ask_key)) and
`last_told`, the last thing the session was told before it said this
([`last_told()`](#crowsnest.repeats.last_told)). [`ToldAsks`](#crowsnest.repeats.ToldAsks) is the watch’s side. The two errors do not cost the
same: a repeat let through costs the watcher one turn, an ask held back is one the person
may not hear of. So whatever is not known (no key, a line written by an older hook) counts
as new.

```pycon
>>> told = "The only thing waiting on you is the yes for acme/app#12."
>>> again = "The only thing waiting on you is still the yes for acme/app#12."
>>> ask_key(told) == ask_key(again) != ask_key(again.replace("#12", "#13"))
True
>>> ask_key("Merged two. " + told)
''
```

### Module Attributes

| [`REPEAT_WINDOW_S`](#crowsnest.repeats.REPEAT_WINDOW_S)   | How long an ask that was told stays told.   |
|--------------------------------------------------------------------|---------------------------------------------|
| [`SHOWN_LIMIT`](#crowsnest.repeats.SHOWN_LIMIT)       | what was cut off was not told.              |

### Functions

| [`ask_key`](#crowsnest.repeats.ask_key)(said)                     | What the final message `said` asks, as a hash of all that follows "The only thing waiting on you is"; `""` when it does not open with that sentence, names nothing, or holds more than the line of the ask shows: another paragraph, or a text cut short.   |
|------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`last_told`](#crowsnest.repeats.last_told)(transcript, \*, before) | The last thing the session of `transcript` was told, by its person or by another session, before it said `before` (its final message): that record's id, or its time.                                                                                       |

### Classes

| [`ToldAsks`](#crowsnest.repeats.ToldAsks)([state, window])   | The last ask a watch told of each session.   |
|------------------------------------------------------------------------------|----------------------------------------------|

### crowsnest.repeats.REPEAT_WINDOW_S *= 43200*

How long an ask that was told stays told. Past it, one still standing is told again:
a reminder a night later is worth a turn.

### crowsnest.repeats.SHOWN_LIMIT *= 200*

what was cut
off was not told.

* **Type:**
  How much of an ask the watch’s line shows. A longer one is never a repeat

### *class* crowsnest.repeats.ToldAsks(state=None, `*`, window=43200)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The last ask a watch told of each session.

`state` is what [`as_dict()`](#crowsnest.repeats.ToldAsks.as_dict) gave, kept in the `--once` cursor; anything else
is no memory at all.

```pycon
>>> told = ToldAsks()
>>> ask = {"session_id": "s1", "at": "2026-01-05T12:00:00+00:00", "ask_key": "k",
...        "last_told": "u1"}
>>> told.is_repeat(ask), told.is_repeat({**ask, "at": "2026-01-05T12:30:00+00:00"})
(False, True)
>>> told.is_repeat({**ask, "last_told": "u2"})
False
```

#### as_dict(`*`, now)

What is still remembered at `now` (epoch seconds), as JSON-able values.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

#### is_repeat(record, `*`, shown=True)

Is this ask (an `ask` line of the event log) nothing but the last one told of
its session? One that is not is remembered as told now, unless the watcher’s own
filters keep it from being `shown`.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### turn_ended(record)

Take in a `stop` line. Its turn’s `ask` line, if there is one, has the same
time. A turn that ended without the ask may have said it is settled, so after one
the ask is news.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.repeats.ask_key(said)

What the final message `said` asks, as a hash of all that follows “The only thing
waiting on you is”; `""` when it does not open with that sentence, names nothing, or
holds more than the line of the ask shows: another paragraph, or a text cut short.

```pycon
>>> bool(ask_key("**The only thing that needs you is the yes/no in acme/app#4.**"))
True
>>> ask_key("The only thing waiting on you is the review of #4."), ask_key("CI is red.")
('', '')
>>> ask_key("The only thing waiting on you is acme/app#4.\n\nShould I drop the table?")
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.repeats.last_told(transcript, `*`, before)

The last thing the session of `transcript` was told, by its person or by another
session, before it said `before` (its final message): that record’s id, or its time.

`""` when no such record is found near enough, when the message is not in the
transcript, or when something was told after it: an answer that came while the hook ran
must not read as known, and neither may the same words of an earlier turn stand for a
message not written yet.

```pycon
>>> last_told("/nonexistent-file-for-doctest", before="Done.")
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
