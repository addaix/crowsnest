# crowsnest.find

Find one item by what one remembers of it: a word, a name, an id’s start, a day (#332).

The page’s search box and this module rank alike: a scan of every record, in tiers and not
by one blended score. An exact id first, then the start of an id, a title or name at its
start, at a word’s start, inside a word, then the words themselves; within a tier what
waits on the person first, then the newest. `crowsnest find` runs it over
[`crowsnest.records.records()`](crowsnest.records.html.md#crowsnest.records.records), in the terminal and for an assistant that has no page.

A time term is taken out of the words: `2h`, `3d`, `1w`, `today`, `yesterday`.

```pycon
>>> rows = [
...     {"id": "session:0a1b2c3d-1", "kind": "ask", "short_id": "0a1b2c3d", "title": "parser",
...      "session": "parser", "text": "parser\nkeep the old grammar?",
...      "time": "2026-01-01T11:00:00Z"},
...     {"id": "session:9f8e7d6c-2", "kind": "session", "short_id": "9f8e7d6c",
...      "title": "docs-sweep", "session": "docs-sweep", "text": "docs-sweep\nparser notes",
...      "time": "2026-01-01T12:00:00Z"}]
>>> [r["title"] for r in find("parser", rows)]
['parser', 'docs-sweep']
>>> [r["title"] for r in find("9f8e", rows)], [r["title"] for r in find("sweep", rows)]
(['docs-sweep'], ['docs-sweep'])
>>> find("parser nothing", rows)
[]
```

### Functions

| [`asks`](#crowsnest.find.asks)(row)                     | What an ask says, on one line, without its session's name and project around it; `""` for a record of another kind.   |
|--------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------|
| [`find`](#crowsnest.find.find)(query, rows, \*[, now])  | The records of `rows` that match every word of `query`, best first.                                                   |
| [`parse_query`](#crowsnest.find.parse_query)(query, \*[, now]) | `(words, since, until)`: the words to match, and the window a time term names.                                        |

### crowsnest.find.asks(row)

What an ask says, on one line, without its session’s name and project around it;
`""` for a record of another kind. The page titles an ask by these words, so they rank as one.

```pycon
>>> asks({"kind": "ask", "title": "parser", "text": "parser\nkeep the old grammar?"})
'keep the old grammar?'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.find.find(query, rows, `*`, now=None)

The records of `rows` that match every word of `query`, best first.

A time term keeps only the records of that window; one that says no time is then left
out. An empty query matches nothing.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)

### crowsnest.find.parse_query(query, `*`, now=None)

`(words, since, until)`: the words to match, and the window a time term names.
The last time term wins, and a day is the reader’s own (local time).

```pycon
>>> at = datetime(2026, 1, 2, 15, 0, tzinfo=timezone.utc)
>>> parse_query("Grammar 2h", now=at)[0], (at - parse_query("2h", now=at)[1]).seconds
(['grammar'], 7200)
>>> parse_query("0h", now=at)
(['0h'], None, None)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None), [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)]
