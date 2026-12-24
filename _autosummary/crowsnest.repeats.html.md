# crowsnest.repeats

An ask said again, with nothing said to the session in between, is not news (#810).

A session that waits on its person often ends every later turn with the same request, and
each of those turns ends because a background task reported, not because anyone answered.
The watch tells such an ask once, and says with its next line, or by itself after
[`REPEAT_WINDOW_S`](#crowsnest.repeats.REPEAT_WINDOW_S), how many repeats it held back and of which sessions.

Only one sentence can be a repeat, or be what another repeats, whatever report stands
around it: the one that says what the *only* thing is, and names it by a link or an
issue’s address:

```default
The only thing waiting on you is the yes for acme/app#12.
```

**What decides**, all of it needed: the sentence is word for word the last one told of
that session ([`ask_key()`](#crowsnest.repeats.ask_key): “still” and the opening’s own variants aside, so a link, a
number, a command or a file it did not name makes it new); the session was told nothing
in between ([`last_told()`](#crowsnest.repeats.last_told)); every turn since ended with it; and the text around it
asks nothing (`_MAY_ASK`) and says nothing of the thing the sentence names.
Whatever is not known (no key, a line written by an older hook) counts as new.

**What an error costs** is [`COSTS`](#crowsnest.repeats.COSTS), and it sets how alike two sentences must be:
word for word.

```pycon
>>> told = "The only thing waiting on you is the yes for acme/app#12."
>>> again = "The only thing waiting on you is still the yes for acme/app#12."
>>> ask_key(told) == ask_key("Merged two.\n\n" + again) != ask_key(again.replace("#12", "#13"))
True
>>> ask_key("Which port?\n\n" + told)
''
```

### Module Attributes

| [`COSTS`](#crowsnest.repeats.COSTS)           | What each error costs, in lines a watcher reads for nothing.   |
|------------------------------------------------------------------|----------------------------------------------------------------|
| [`REPEAT_WINDOW_S`](#crowsnest.repeats.REPEAT_WINDOW_S) | How long an ask that was told stays told.                      |
| [`SHOWN_LIMIT`](#crowsnest.repeats.SHOWN_LIMIT)     | what was cut off was not told.                                 |

### Functions

| [`ask_key`](#crowsnest.repeats.ask_key)(said[, asks])             | What the final message `said` asks, as a hash of all that follows "The only thing waiting on you is" in its one ask; `""` when that ask does not open so, names nothing or is longer than the line the watch shows, or when the text around it may ask too or speaks of the thing named.   |
|------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`last_told`](#crowsnest.repeats.last_told)(transcript, \*, before) | The last thing the session of `transcript` was told, by its person or by another session, before it said `before` (its final message): that record's id, or its time.                                                                                                                      |

### Classes

| [`ToldAsks`](#crowsnest.repeats.ToldAsks)([state, window])   | The last ask a watch told of each session, and the repeats it held back since its last line.   |
|------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------|

### crowsnest.repeats.COSTS *= {'a new ask held back': 50, 'a repeat told again': 1}*

What each error costs, in lines a watcher reads for nothing. An ask held back waits for
the next line the watch prints, or for the window’s end, while its person hears
nothing of it. So two sentences that are only alike are a repeat once as many judged pairs of
that likeness hold no new ask. Over the 203 asks of three days, sentences that name
nothing new and are less than word for word alike were 3 pairs: far too few to say.

### crowsnest.repeats.REPEAT_WINDOW_S *= 21600*

How long an ask that was told stays told. Past it, one said again is told again, and
repeats held back that nothing else brought up get a line of their own.

### crowsnest.repeats.SHOWN_LIMIT *= 200*

what was cut
off was not told.

* **Type:**
  How much of an ask the watch’s line shows. A longer one is never a repeat

### *class* crowsnest.repeats.ToldAsks(state=None, `*`, window=21600)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The last ask a watch told of each session, and the repeats it held back since its
last line.

`state` is what [`as_dict()`](#crowsnest.repeats.ToldAsks.as_dict) gave, kept in the `--once` cursor; whatever of it
does not read as that is no memory at all.

```pycon
>>> told = ToldAsks()
>>> ask = {"session_id": "s1", "name": "docs", "at": "2026-01-05T12:00:00+00:00",
...        "ask_key": "k", "last_told": "u1"}
>>> told.is_repeat(ask), told.is_repeat({**ask, "at": "2026-01-05T12:30:00+00:00"})
(False, True)
>>> told.is_repeat({**ask, "last_told": "u2"})
False
>>> told.take_held(), told.take_held()
('docs 1', '')
```

#### as_dict(`*`, now)

What still counts at `now` (epoch seconds), as JSON-able values.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

#### is_overdue(`*`, now)

Were repeats held back of an ask told longer than the window before `now`
(epoch seconds), with no line to say so? Whatever became of the ask since.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### is_repeat(record, `*`, shown=True)

Is this ask (an `ask` line of the event log) nothing but the last one told of
its session? Then it is counted as held back. One that is not is remembered as
told now, unless the watcher’s own filters keep it from being `shown`.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### take_held()

How many repeats of which session were held back since this was last asked
(“docs 3, parser 1”), the most first and as many as a line shows; `""` when none
was.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### turn_ended(record)

A turn ended (a `stop` line, which precedes the turn’s own `ask` line). One
that ends without repeating what was told closes it: the ask was answered or
dropped, and the same words later are a new one.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.repeats.ask_key(said, asks=None)

What the final message `said` asks, as a hash of all that follows “The only thing
waiting on you is” in its one ask; `""` when that ask does not open so, names
nothing or is longer than the line the watch shows, or when the text around it may ask
too or speaks of the thing named. `asks` is [`crowsnest.triage.asks_in()`](crowsnest.triage.html.md#crowsnest.triage.asks_in) of it.

```pycon
>>> bool(ask_key("CI is green.\n\n**The only thing that needs you is the yes in acme/app#4.**"))
True
>>> ask_key("The only thing waiting on you is the review of #4."), ask_key("CI is red.")
('', '')
>>> ask_key("I rebased #4.\n\nThe only thing waiting on you is acme/app#4.")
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
