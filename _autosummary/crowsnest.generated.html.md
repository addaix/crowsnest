# crowsnest.generated

One loop for the texts a model makes: ask for what is out of date, keep what comes back.

The action lines ([`crowsnest.actions`](crowsnest.actions.html.md#module-crowsnest.actions)), the questions’ gists and pairings
([`crowsnest.gists`](crowsnest.gists.html.md#module-crowsnest.gists)) and the half-page answers ([`crowsnest.halves`](crowsnest.halves.html.md#module-crowsnest.halves)) are made alike:
each has a store key, a revision of what it is made from, a brief for the model and a rule
for what of the answer is kept. A caller says those four for each [`Job`](#crowsnest.generated.Job), in the
order they matter; [`refresh()`](#crowsnest.generated.refresh) does the rest. The digest’s cards
([`crowsnest.cards`](crowsnest.cards.html.md#module-crowsnest.cards)) have a loop of their own: whether one is out of date is known only
after a fetch, and a failed fetch is a case of its own.

```pycon
>>> store = {"a": {"rev": "1"}}
>>> jobs = [Job("a", "1", dict), Job("b", "1", lambda: {"text": "b"})]
>>> got = refresh(jobs, store=store, synthesiser=lambda brief: {"line": brief["text"] * 2},
...               kept=lambda job, answer: {"line": answer["line"]}, limit=5)
>>> got["made"], got["current"], store["b"]["line"]
(1, 1, 'bb')
```

### Module Attributes

| [`DFLT_WORKERS`](#crowsnest.generated.DFLT_WORKERS)   | How many times a job is asked about at once, unless the caller says more.   |
|-----------------------------------------------------------------|-----------------------------------------------------------------------------|

### Functions

| [`refresh`](#crowsnest.generated.refresh)(jobs, \*, store, synthesiser, kept, limit)   | Ask about the first `limit` jobs whose stored document is for another revision, `workers` at a time, and store what `kept(job, answer)` keeps with the revision, the model's name and the time.   |
|-------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|

### Classes

| [`Job`](#crowsnest.generated.Job)(key, rev, brief[, about])   | One text to have: where it is kept, what it is made from, and how to ask for it.   |
|----------------------------------------------------------------------------------|------------------------------------------------------------------------------------|

### crowsnest.generated.DFLT_WORKERS *= 1*

How many times a job is asked about at once, unless the caller says more.

### *class* crowsnest.generated.Job(key, rev, brief, about=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One text to have: where it is kept, what it is made from, and how to ask for it.

#### about *: [object](https://docs.python.org/3/builtins/functions.html#object)* *= None*

Whatever `kept` needs to judge the answer by.

#### brief *: [Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[], [Mapping](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)]*

What the model is shown, built only when the job is asked about.

#### key *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

Its key in the store.

#### rev *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

another one, and it is made again.

* **Type:**
  The revision of what it is made from

### crowsnest.generated.refresh(jobs, \*, store, synthesiser, kept, limit, workers=1, now=None, due=<function <lambda>>, failed_doc=None)

Ask about the first `limit` jobs whose stored document is for another revision,
`workers` at a time, and store what `kept(job, answer)` keeps with the revision,
the model’s name and the time.

`due(doc, now)` makes a current document asked about again (one that records a
failure long enough ago). A synthesiser that fails leaves the store as it was, or
stores `failed_doc(stored document, now)`. One that is skipped for the run’s time
budget (`GenerationSkipped`) is no failure of the job: nothing
is stored and it is `waiting`, for the next run to ask at once (#401).

Returns the counts `{"made", "failed", "current", "waiting"}`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
