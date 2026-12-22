# crowsnest.increments

Facts read from a transcript once, then only from what was appended to it.

A transcript grows by whole lines and can be hundreds of megabytes, and the pages made on a
schedule want a few small facts out of each: which messages it sent
([`crowsnest.messages`](crowsnest.messages.html.md#module-crowsnest.messages)), which folders it edited in ([`crowsnest.edits`](crowsnest.edits.html.md#module-crowsnest.edits)). A reader
says which lines are worth decoding (`marks`) and what one record says (`take`);
[`facts_of()`](#crowsnest.increments.facts_of) keeps the facts and how far it read, one small file per transcript, and
next time reads on from there.

What is kept is only what `take` returns: a reader that must never keep a person’s words
returns none.

```pycon
>>> import tempfile
>>> folder = Path(tempfile.mkdtemp())
>>> _ = (folder / "t.jsonl").write_text('{"n": 1, "at": "2026-01-01"}\n{"m": 2}\n')
>>> facts_of(folder / "t.jsonl", cache_dir=folder, version=1, kinds=("n",), marks=(b'"n"',),
...          take=lambda record: [("n", str(record["n"]), record["at"])])
{'n': {'1': '2026-01-01'}}
```

### Module Attributes

| [`Fact`](#crowsnest.increments.Fact)   | its kind, its key, and a value (a time, most often).   |
|---------------------------------------------------------|--------------------------------------------------------|

### Functions

| [`facts_of`](#crowsnest.increments.facts_of)(path, \*, cache_dir, version, kinds, ...)   | `{kind: {key: value}}` of one transcript.                             |
|-------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------|
| [`first`](#crowsnest.increments.first)(old, new)                                      | Of two values of one fact, the one read first.                        |
| [`instant`](#crowsnest.increments.instant)(text)                                        | An ISO time as the event log writes it (UTC, whole seconds), or `""`. |

### crowsnest.increments.Fact

its kind, its key, and a value (a time, most often).

* **Type:**
  One fact of a record

alias of [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.increments.facts_of(path, \*, cache_dir, version, kinds, marks, take, merge=<function first>)

`{kind: {key: value}}` of one transcript.

`take(record)` gives the facts of a record whose line holds one of `marks`;
`merge(old, new)` decides between two values of one fact. Another `version` than
the one kept (bump it with `take`) reads the transcript again from its start.

Raises `OSError` for a transcript that cannot be read. A cache that cannot be
written costs the next call a whole read, nothing else.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.increments.first(old, new)

Of two values of one fact, the one read first.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.increments.instant(text)

An ISO time as the event log writes it (UTC, whole seconds), or `""`.

```pycon
>>> instant("2026-01-01T10:00:00.123Z"), instant("soon")
('2026-01-01T10:00:00+00:00', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
