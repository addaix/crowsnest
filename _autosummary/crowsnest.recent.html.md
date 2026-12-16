# crowsnest.recent

Recent sessions (#514): one record per closed session, to find it again and go back.

A session closed by the reaper or by name (`crowsnest.guard._close_each()`, the one
loop that ends sessions) is recorded here once every close of the run is logged, when
`[guard] recent_days` is above 0: who and where it was, what its ledger says it did and
left open (only when the ledger names this session last: a ledger is keyed by name, and
a new session inherits it), and how to get back to it (the resume line, the resume id,
the claude.ai link). Records older than the window are dropped once per run. A finder reads this small window ([`find()`](#crowsnest.recent.find), `crowsnest
recent QUERY`) before any deep search over transcripts.

The store is a `MutableMapping[str, dict]` keyed by session id (`store=` on every
function), by default one JSON file per session under `data_dir()/recent/`. A record
holds the session’s own ledger judgements (`state`, `open_questions`) and metadata,
never transcript text: not the ledger’s `last_said`, which the hook copies from the
last reply. Off by default (`recent_days = 0`): nothing is written.

### Module Attributes

| [`DFLT_DAYS`](#crowsnest.recent.DFLT_DAYS)   | The window a reader uses when the config names none.   |
|--------------------------------------------------------------|--------------------------------------------------------|
| [`MAX_DAYS`](#crowsnest.recent.MAX_DAYS)    | The longest window `[guard] recent_days` takes.        |

### Functions

| [`dflt_store`](#crowsnest.recent.dflt_store)([root])                             | The records on this machine: one JSON file per session id under [`recent_dir()`](#crowsnest.recent.recent_dir).                               |
|-------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`find`](#crowsnest.recent.find)([query, days, store, now, limit])         | The records closed within `days`, newest first; with a `query`, only those holding at least one of its words, most words first, each with its `match` count. |
| [`prune`](#crowsnest.recent.prune)(store, \*, days[, now])                  | Drop the records closed more than `days` ago; the keys dropped.                                                                                              |
| [`recent_dir`](#crowsnest.recent.recent_dir)([root])                             | Where the default store keeps its files: `data_dir()/recent`.                                                                                                |
| [`record_of`](#crowsnest.recent.record_of)(session, closed, \*[, repo_of, ...]) | The record for `session`, closed as `closed` says (an entry of `reaped.jsonl`).                                                                              |
| [`remember`](#crowsnest.recent.remember)(session, closed, \*[, store])         | Write `session`'s record ([`record_of()`](#crowsnest.recent.record_of)); the record.                                                         |
| [`stamp`](#crowsnest.recent.stamp)(epoch)                                   | `epoch` as the UTC text a record keeps.                                                                                                                      |
| [`words`](#crowsnest.recent.words)(text)                                    | The words of `text` a query matches by: lower case, two letters or more.                                                                                     |

### crowsnest.recent.DFLT_DAYS *= 30*

The window a reader uses when the config names none.

### crowsnest.recent.MAX_DAYS *= 365*

The longest window `[guard] recent_days` takes.

### crowsnest.recent.dflt_store(root=None)

The records on this machine: one JSON file per session id under [`recent_dir()`](#crowsnest.recent.recent_dir).

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.recent.find(query='', `*`, days=30, store=None, now=None, limit=None)

The records closed within `days`, newest first; with a `query`, only those
holding at least one of its words, most words first, each with its `match` count.

A record that cannot be read or dated, or is dated in the future, is skipped. A query
with no word of two letters or more matches nothing (it never lists everything).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.recent.prune(store, `*`, days, now=None)

Drop the records closed more than `days` ago; the keys dropped. A record whose
time cannot be read is kept: it is never guessed old.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.recent.recent_dir(root=None)

Where the default store keeps its files: `data_dir()/recent`.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.recent.record_of(session, closed, \*, repo_of=<function \_repo>, ledger_of=<function \_ledger>)

The record for `session`, closed as `closed` says (an entry of `reaped.jsonl`).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.recent.remember(session, closed, `*`, store=None, \*\*record_kwargs)

Write `session`’s record ([`record_of()`](#crowsnest.recent.record_of)); the record. [`prune()`](#crowsnest.recent.prune) is the
caller’s, once per run.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.recent.stamp(epoch)

`epoch` as the UTC text a record keeps.

```pycon
>>> stamp(0)
'1970-01-01T00:00:00Z'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.recent.words(text)

The words of `text` a query matches by: lower case, two letters or more.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
