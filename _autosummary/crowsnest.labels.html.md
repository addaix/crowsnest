# crowsnest.labels

Labels on inbox items: put an ask or an answer out of view, or keep it close, without deleting it.

The owner’s record of an item ([`crowsnest.attention`](crowsnest.attention.html.md#module-crowsnest.attention)) carries, in its `ext` object, one
more thing a page may write: `labels`, an entry `{"ids": [...], "rev": ..., "at": ...}`.

- `ids` are label ids. A label is a path: `archive/done` belongs to the family `archive`
  by its first segment, so a specific label carries its family without anything else stored.
  A family of [`SCHEME`](#crowsnest.labels.SCHEME) may *hide* its items (they leave the inbox’s lists and are kept)
  and may share a *slot* with others (an item is archived or saved, not both). Ids outside
  every family are free labels; `copied` is one the page sets itself.
- `rev` is the item’s revision when it was labelled. A hiding label holds only while the item
  stays as it was: when a session asks something new, or an answer changes, the item comes back
  ([`effective()`](#crowsnest.labels.effective)), the same rule as `done` in the attention record.
- `at` is when the entry was written, an ISO instant. [`crowsnest.attention.import_docs()`](crowsnest.attention.html.md#crowsnest.attention.import_docs)
  keeps the newer entry whichever document wins, so a label is not lost to a mark made
  elsewhere in the same minute.

The scheme here is crowsnest’s own and travels one way: the page’s label component is built
with it; Python reads it only to know which families hide. The page’s
side is `crowsnest/data/relations/page.js`; the component is `@zodal/ui-vanilla`’s
labelled rows, vendored beside it.

```pycon
>>> effective({"ids": ["archive/done", "copied"], "rev": "r1", "at": "2026-12-12T10:00:00Z"}, rev="r1")
['archive/done', 'copied']
>>> effective({"ids": ["archive/done", "copied"], "rev": "r1", "at": "2026-12-12T10:00:00Z"}, rev="r2")
['copied']
>>> hidden(["archive"]), hidden(["saved/pinned"])
(True, False)
```

### Module Attributes

| [`LABELS_KEY`](#crowsnest.labels.LABELS_KEY)         | The key of the labels entry in an attention document's `ext` object.                                                                                                                                                                                                                                                                                  |
|---------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`SEPARATOR`](#crowsnest.labels.SEPARATOR)          | The separator between a family and its specific label.                                                                                                                                                                                                                                                                                                |
| [`DELETED`](#crowsnest.labels.DELETED)            | it is on no list of the page any more, and still in its session, which nothing here ever deletes.                                                                                                                                                                                                                                                     |
| [`MAX_LABELS`](#crowsnest.labels.MAX_LABELS)         | what a page wrote is input.                                                                                                                                                                                                                                                                                                                           |
| [`MAX_SEGMENT_LENGTH`](#crowsnest.labels.MAX_SEGMENT_LENGTH) | The longest segment of a label id (the label component's own limit), and so the longest id: a family, the separator, a specific label.                                                                                                                                                                                                                |
| [`NO_RECORD_AT`](#crowsnest.labels.NO_RECORD_AT)       | The `updated_at` a page gives a document it makes to hold an item's labels where its store has no record of the item: older than any record, so the first real record of the item wins the import, and takes the labels with it ([`crowsnest.attention.import_docs()`](crowsnest.attention.html.md#crowsnest.attention.import_docs)). |
| [`RESERVED`](#crowsnest.labels.RESERVED)           | the names of the inbox's own lists.                                                                                                                                                                                                                                                                                                                   |
| [`SCHEME`](#crowsnest.labels.SCHEME)             | Archive puts an item out of view and keeps it, Saved keeps it close, Copied marks that its text or its reference was taken elsewhere.                                                                                                                                                                                                                 |

### Functions

| [`effective`](#crowsnest.labels.effective)(entry, \*[, rev, said_at])   | The labels an item holds now: a hiding label lapses once the item says something new.                                                                                     |
|-----------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`gone`](#crowsnest.labels.gone)(ids)                              | Whether an item holding `ids` is on no list at all: the owner deleted it.                                                                                                 |
| [`head`](#crowsnest.labels.head)(label)                            | A label's first segment: its family's id when it has a family.                                                                                                            |
| [`hidden`](#crowsnest.labels.hidden)(ids)                            | Whether an item holding `ids` is out of the inbox's lists.                                                                                                                |
| [`hiding`](#crowsnest.labels.hiding)()                               | The ids of the families whose items leave the inbox's lists.                                                                                                              |
| [`is_label_id`](#crowsnest.labels.is_label_id)(label)                     | Whether `label` is a label id: one or two lowercase segments, each starting with a letter or a digit and made of letters (with their combining marks), digits and `-_+#`. |
| [`of_items`](#crowsnest.labels.of_items)(items, \*[, store])           | The labels entry of each of `items` that has one, read from the attention store.                                                                                          |
| [`read_entry`](#crowsnest.labels.read_entry)(doc)                        | The labels entry of an attention document, or `None` when it has none worth reading.                                                                                      |

### crowsnest.labels.DELETED *= 'deleted'*

it is on no list of the page
any more, and still in its session, which nothing here ever deletes. Like a hiding label
it holds only while the item stays as it was.

* **Type:**
  The label of an item the owner deleted from the archive

### crowsnest.labels.LABELS_KEY *= 'labels'*

The key of the labels entry in an attention document’s `ext` object.

### crowsnest.labels.MAX_LABELS *= 12*

what a page wrote is input.

* **Type:**
  The most labels one item may hold

### crowsnest.labels.MAX_SEGMENT_LENGTH *= 40*

The longest segment of a label id (the label component’s own limit), and so the longest
id: a family, the separator, a specific label.

### crowsnest.labels.NO_RECORD_AT *= '1970-01-01T00:00:00.000Z'*

The `updated_at` a page gives a document it makes to hold an item’s labels where its
store has no record of the item: older than any record, so the first real record of the
item wins the import, and takes the labels with it ([`crowsnest.attention.import_docs()`](crowsnest.attention.html.md#crowsnest.attention.import_docs)).

### crowsnest.labels.RESERVED *= ('asks', 'answers', 'all', 'main')*

the names of the inbox’s own lists. The
page’s label component refuses them (its scheme’s `reserved`), and so does
[`read_entry()`](#crowsnest.labels.read_entry), since a page wrote what it reads.

* **Type:**
  Ids a label typed by the owner may not take

### crowsnest.labels.SCHEME *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Any](https://docs.python.org/3/library/typing.html#typing.Any)]* *= {'families': [{'appliedText': 'Archived', 'description': 'Out of the inbox, kept', 'hides': True, 'icon': 'archive', 'id': 'archive', 'labels': [{'description': 'Handled', 'icon': 'circle-check', 'id': 'archive/done', 'name': 'Done'}, {'description': 'No longer relevant', 'icon': 'circle-x', 'id': 'archive/stale', 'name': 'Stale'}, {'description': 'Kept for reference', 'icon': 'library', 'id': 'archive/filed', 'name': 'Filed'}, {'description': 'Never needed it', 'icon': 'bell-off', 'id': 'archive/noise', 'name': 'Noise'}], 'name': 'Archive', 'removedText': 'Back in the inbox', 'side': 'trailing', 'slot': 'disposition', 'undoIcon': 'archive-restore', 'undoVerb': 'Unarchive', 'verb': 'Archive'}, {'appliedText': 'Saved', 'description': 'Worth coming back to', 'icon': 'bookmark', 'id': 'saved', 'labels': [{'description': 'Stays at the top', 'icon': 'pin', 'id': 'saved/pinned', 'name': 'Pinned'}, {'description': 'I have to act on it', 'icon': 'flag', 'id': 'saved/follow-up', 'name': 'Follow up'}], 'name': 'Saved', 'removedText': 'Unsaved', 'side': 'leading', 'slot': 'disposition', 'undoIcon': 'bookmark-minus', 'undoVerb': 'Unsave', 'verb': 'Save'}], 'marks': [{'description': 'Taken elsewhere', 'icon': 'copy-check', 'id': 'copied', 'name': 'Copied'}, {'icon': 'trash', 'id': 'deleted', 'name': 'Deleted'}], 'reserved': ['asks', 'answers', 'all', 'main']}*

Archive puts an item out of view and keeps it,
Saved keeps it close, Copied marks that its text or its reference was taken elsewhere.
The same shape as `TRIAGE_LABEL_SCHEME` of `@zodal/ui` (`LabelScheme`).

* **Type:**
  The families and names the inbox offers

### crowsnest.labels.SEPARATOR *= '/'*

The separator between a family and its specific label.

### crowsnest.labels.effective(entry, `*`, rev='', said_at='')

The labels an item holds now: a hiding label lapses once the item says something new.

`rev` is the item’s revision today and `said_at` when it last spoke (an ask’s own
time, an answer’s). The item said something new when its revision differs from the
entry’s, or when it spoke after the entry was written: a session that asks the same
words again has the same revision, and still asks again. An entry written before that
keeps its other labels (a saved item stays saved); only what took it out of view goes.

```pycon
>>> held = {"ids": ["archive/done", "saved"], "rev": "r1", "at": "2026-12-12T09:00:00Z"}
>>> effective(held, rev="r1"), effective(held, rev="r2")
(['archive/done', 'saved'], ['saved'])
>>> effective(held, rev="r1", said_at="2026-12-12T10:00:00Z")
['saved']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.labels.gone(ids)

Whether an item holding `ids` is on no list at all: the owner deleted it.

```pycon
>>> gone(["archive/done", "deleted"]), gone(["archive/done"])
(True, False)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.labels.head(label)

A label’s first segment: its family’s id when it has a family.

```pycon
>>> head("archive/done"), head("urgent")
('archive', 'urgent')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.labels.hidden(ids)

Whether an item holding `ids` is out of the inbox’s lists.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.labels.hiding()

The ids of the families whose items leave the inbox’s lists.

```pycon
>>> sorted(hiding())
['archive']
```

* **Return type:**
  [`frozenset`](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.labels.is_label_id(label)

Whether `label` is a label id: one or two lowercase segments, each starting with a
letter or a digit and made of letters (with their combining marks), digits and `-_+#`.

```pycon
>>> [is_label_id(x) for x in ("archive/done", "wait-for-bob", "c++", "Archive", "a/b/c", "", 3)]
[True, True, True, False, False, False, False]
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.labels.of_items(items, `*`, store=None)

The labels entry of each of `items` that has one, read from the attention store.

An item with no record, no entry or an unreadable document is left out. An entry whose
labels were all taken off is kept: its `at` says the item was cleared, and when.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.labels.read_entry(doc)

The labels entry of an attention document, or `None` when it has none worth reading.

A page wrote it, so it is input: ids that are not label ids or that name one of the
inbox’s own lists ([`RESERVED`](#crowsnest.labels.RESERVED)) are dropped, and so is anything past
[`MAX_LABELS`](#crowsnest.labels.MAX_LABELS), the labels that take the item out of view being kept first.

```pycon
>>> read_entry({"ext": {"labels": {"ids": ["saved", "No Good", 3, "asks"], "rev": "ab", "at": "t"}}})
{'ids': ['saved'], 'rev': 'ab', 'at': 't'}
>>> read_entry({"ext": {"session_id": "x"}}) is None
True
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)
