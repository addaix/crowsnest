# crowsnest.day

What every session did since a time, on every machine, as data and as Markdown (#186).

`crowsnest digest` says what the person has to do now; this says what happened: which
sessions wrote in the window, what each shipped, what it left open and what it needs. It
only gathers. The prose (a summary, a spoken overview) is the caller’s.

**Sources** are callables `(window) -> records`, run in order, each in its own `try`: one
that fails is named in the result and costs nothing else. A record is a dict with a
`kind`: `session` (what a ledger says), `merged` or `opened` (a pull request or an
issue). The defaults read this machine’s ledgers and the mirrors other machines push here
([`crowsnest.ledger_mirror`](crowsnest.ledger_mirror.html.md#module-crowsnest.ledger_mirror)); [`from_github()`](#crowsnest.day.from_github) asks `gh`, and only when named.

**A ledger’s lines carry no date**, so what a session shipped is everything its ledger lists.
A ledger that covers more than the window says so, in the data (`started_before`,
`written_since`) and on the page. And only the last writing of a ledger is dated: for a
window that is over, a session that wrote again since is listed when a time inside its
ledger falls in the window, and is otherwise named as one that may have worked then.

```pycon
>>> window = Window.of('2026-02-01T00:00:00Z', until='2026-02-02T00:00:00Z')
>>> one = lambda w: [{'kind': 'session', 'name': 'fixer', 'machine': 'm1', 'shipped': ['o/r#1']}]
>>> def broken(w): raise OSError('no route')
>>> got = collect(window, sources={'ledgers': one, 'far': broken})
>>> [s['name'] for s in got['sessions']], got['failed']
(['fixer'], {'far': 'no route'})
```

### Module Attributes

| [`SHIPPED`](#crowsnest.day.SHIPPED)   | The ledger lines that say what a session shipped, by their label, each naming what (`closed: owner/repo#4 <url>`); the ones that say what it landed in part; and the ones that say what is left for somebody else.   |
|------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|

### Functions

| [`collect`](#crowsnest.day.collect)(window, \*, sources)        | Every source's records for `window`, by kind: `{since, until, sessions, merged, opened, unsure, unread, late, skipped, cut, failed}`, newest first.                                                                                                    |
|--------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`from_github`](#crowsnest.day.from_github)([author, search])       | The pull requests `author` merged and the issues they opened in the window, private repositories' included: two `gh` searches.                                                                                                                         |
| [`from_ledgers`](#crowsnest.day.from_ledgers)([ledger_dir, machine]) | This machine's ledgers written in the window, or since.                                                                                                                                                                                                |
| [`from_mirrors`](#crowsnest.day.from_mirrors)(folder, \*[, skip])    | The ledgers other machines push here: one folder per machine under `folder`, each named by its stamp ([`crowsnest.ledger_mirror.MIRROR_STAMP`](crowsnest.ledger_mirror.html.md#crowsnest.ledger_mirror.MIRROR_STAMP)), else by its folder. |
| [`render`](#crowsnest.day.render)(found)                       | `found` ([`collect()`](#crowsnest.day.collect)'s result) as Markdown: the counts, what needs somebody, what shipped, then each session's last words.                                                                              |

### Classes

| [`Window`](#crowsnest.day.Window)(since, until[, to_now])   | The time a digest covers, `since` up to `until`, both aware.   |
|-----------------------------------------------------------------------------------|----------------------------------------------------------------|

### crowsnest.day.SHIPPED *= ('closed', 'noissue')*

The ledger lines that say what a session shipped, by their label, each naming what
(`closed: owner/repo#4 <url>`); the ones that say what it landed in part; and the ones
that say what is left for somebody else.

### *class* crowsnest.day.Window(since, until, to_now=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The time a digest covers, `since` up to `until`, both aware. `to_now`: it was
given no end, so what is written while it is read is in it too.

#### *classmethod* of(since='today', `*`, until='', now=None)

From what a person types: `today` (this machine’s midnight), a span back
(`90m`, `24h`, `3d`) or an ISO time, on this machine’s clock when it names no
zone. Both ends are kept on this machine’s clock.

```pycon
>>> now = datetime(2026, 2, 1, 12, tzinfo=timezone.utc)
>>> Window.of('2h', now=now).since == datetime(2026, 2, 1, 10, tzinfo=timezone.utc)
True
```

### crowsnest.day.collect(window, `*`, sources)

Every source’s records for `window`, by kind: `{since, until, sessions, merged,
opened, unsure, unread, late, skipped, cut, failed}`, newest first. `failed` maps a source to why it gave
nothing more; what it gave before failing is kept.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.day.from_github(author='@me', \*, search=<function \_gh_search>)

The pull requests `author` merged and the issues they opened in the window, private
repositories’ included: two `gh` searches.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`Window`](#crowsnest.day.Window)], [`Iterable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterable)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]]

### crowsnest.day.from_ledgers(ledger_dir=None, `*`, machine='')

This machine’s ledgers written in the window, or since.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`Window`](#crowsnest.day.Window)], [`Iterable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterable)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]]

### crowsnest.day.from_mirrors(folder, `*`, skip=None)

The ledgers other machines push here: one folder per machine under `folder`, each
named by its stamp ([`crowsnest.ledger_mirror.MIRROR_STAMP`](crowsnest.ledger_mirror.html.md#crowsnest.ledger_mirror.MIRROR_STAMP)), else by its folder.

`skip` (default: this machine) are machines read some other way; each folder left out
for it yields a `skipped` record, since two machines may share a name. A mirror last
pushed well before the window’s end yields a `late` record: its silence is not news.
Links are not followed: a machine may only say what is in its own folder.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`Window`](#crowsnest.day.Window)], [`Iterable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterable)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]]

### crowsnest.day.render(found)

`found` ([`collect()`](#crowsnest.day.collect)’s result) as Markdown: the counts, what needs somebody,
what shipped, then each session’s last words.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
