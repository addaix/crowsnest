# crowsnest.halves

The half-page answer of a question card (#234): the reply itself, or a condensed one.

A card has a one-line gist ([`crowsnest.gists`](crowsnest.gists.html.md#module-crowsnest.gists)) and the reply as plain text cut at a
fixed length. In between sits the size a person reads on a phone, about half a page:

- a reply that fits ([`HALF_PAGE_CHARS`](#crowsnest.halves.HALF_PAGE_CHARS)) is shown as it is, its markdown drawn
  ([`crowsnest.mdlite`](crowsnest.mdlite.html.md#module-crowsnest.mdlite)); nothing is made;
- a longer one is condensed to at most [`MAX_WORDS`](#crowsnest.halves.MAX_WORDS) words by the local `claude -p`,
  the runner the gists use, keeping every number, link and code span of the original, and
  shown labelled `generated` with the source one tap away;
- with generation off, failed, or refused (it dropped a link, a number or a code span), the
  card shows the first half page of the reply, labelled `raw`.

**Keyed by the reply, not the session.** The store keeps one document per reply text (a
digest of it), so a reply that reaches two questions is condensed once, and a reply that
changes is condensed again. What the model sees is the reply sanitised with the page’s
sanitiser first ([`crowsnest.live.publishable()`](crowsnest.live.html.md#crowsnest.live.publishable)), run on this machine under the person’s
own account, with no session kept and hooks quiet. What it returns is stored under the data
directory and nowhere else: a document holds the condensed text, never an id of anything
but its digest.

### Module Attributes

| [`HALF_PAGE_CHARS`](#crowsnest.halves.HALF_PAGE_CHARS)   | about half a page on a phone.         |
|--------------------------------------------------------------------|---------------------------------------|
| [`MAX_WORDS`](#crowsnest.halves.MAX_WORDS)         | The longest a condensed reply may be. |

### Functions

| [`brief_of`](#crowsnest.halves.brief_of)(reply)                                 | What the model is shown: the reply, sanitised whole and clipped.                                                                                                                                                                         |
|--------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`cut`](#crowsnest.halves.cut)(reply, \*[, limit])                         | The first half page of `reply`: whole, if it fits, else cut at the last paragraph, line or sentence that keeps at least half of the limit, else at a word.                                                                               |
| [`dflt_store`](#crowsnest.halves.dflt_store)([root])                              | One JSON file per reply under `root` (default `<data dir>/questions/halves`).                                                                                                                                                            |
| [`fits`](#crowsnest.halves.fits)(reply)                                     | Whether the reply is short enough to show whole.                                                                                                                                                                                         |
| [`half_of`](#crowsnest.halves.half_of)(store, reply)                           | The half page of `reply`: `{"kind", "text"}`.                                                                                                                                                                                            |
| [`kept`](#crowsnest.halves.kept)(answer, source)                            | The model's condensed text when it keeps to the rules, else `""` (never trusted): a string of at most [`MAX_WORDS`](#crowsnest.halves.MAX_WORDS) words that lost no link, code span or number of the (sanitised) source. |
| [`key_of`](#crowsnest.halves.key_of)(reply)                                   | The store key of a reply: a uuid, so it is a safe file name.                                                                                                                                                                             |
| [`lost`](#crowsnest.halves.lost)(source, text)                              | What the condensed `text` dropped of `source`: its links, its code spans and its numbers (the first `MAX_NUMBERS`), each compared as a whole, never as a part of something longer.                                                       |
| [`refresh`](#crowsnest.halves.refresh)(replies, \*[, store, synthesiser, ...]) | Condense each reply (newest first, as given) that has no document yet, at most `limit`, `workers` at a time.                                                                                                                             |
| [`revision_of`](#crowsnest.halves.revision_of)(reply)                              | A digest of the reply: what a condensed text was made from.                                                                                                                                                                              |

### crowsnest.halves.HALF_PAGE_CHARS *= 1800*

about half a page on a phone.

* **Type:**
  A reply this long or shorter is shown whole

### crowsnest.halves.MAX_WORDS *= 250*

The longest a condensed reply may be.

### crowsnest.halves.brief_of(reply)

What the model is shown: the reply, sanitised whole and clipped.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.halves.cut(reply, `*`, limit=1800)

The first half page of `reply`: whole, if it fits, else cut at the last paragraph,
line or sentence that keeps at least half of the limit, else at a word.

```pycon
>>> cut("a" * 10, limit=20)
'aaaaaaaaaa'
>>> cut("Some words here.\n\nTwo is longer than the rest of it.", limit=22)
'Some words here.'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.halves.dflt_store(root=None)

One JSON file per reply under `root` (default `<data dir>/questions/halves`).

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.halves.fits(reply)

Whether the reply is short enough to show whole.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.halves.half_of(store, reply)

The half page of `reply`: `{"kind", "text"}`.

`kind` is `"full"` (it fits: `text` is `""`, the reply is the text),
`"generated"` (`text` is the condensed one) or `"raw"` (`text` is its first
half page).

```pycon
>>> half_of({}, "short")
{'kind': 'full', 'text': ''}
>>> half_of({}, "word " * 400)["kind"]
'raw'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.halves.kept(answer, source)

The model’s condensed text when it keeps to the rules, else `""` (never trusted):
a string of at most [`MAX_WORDS`](#crowsnest.halves.MAX_WORDS) words that lost no link, code span or number of
the (sanitised) source.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.halves.key_of(reply)

The store key of a reply: a uuid, so it is a safe file name.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.halves.lost(source, text)

What the condensed `text` dropped of `source`: its links, its code spans and its
numbers (the first `MAX_NUMBERS`), each compared as a whole, never as a part of
something longer.

```pycon
>>> lost("Run `make test` (12 tests, https://e.org/x).", "Run `make test`: 12 tests.")
['https://e.org/x']
>>> lost("It took 3 s.", "It was quick.")
['3']
>>> lost("It took 3 s and 2023 runs.", "2023 runs.")
['3']
>>> lost("see https://e.org/x", "see https://e.org/xyz")
['https://e.org/x']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.halves.refresh(replies, `*`, store=None, synthesiser=None, limit=4, workers=4, now=None)

Condense each reply (newest first, as given) that has no document yet, at most
`limit`, `workers` at a time. A reply the model fails on is asked again next time;
one it condensed badly is stored empty, so it falls back to [`cut()`](#crowsnest.halves.cut) and is not asked
again until the reply changes. A failure is stored too, with the moment and a count, and
asked again after an hour, then two, up to a day. A reply skipped for the run’s time
budget (`GenerationSkipped`) is neither stored nor counted as
a failure: it is `waiting` and the next run asks it at once (#401). Returns `{"made", "failed", "current", "waiting"}`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.halves.revision_of(reply)

A digest of the reply: what a condensed text was made from.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
