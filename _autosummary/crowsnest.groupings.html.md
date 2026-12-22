# crowsnest.groupings

Which group a session belongs to: its theme, its project, or the session that started it.

One answer for every surface (#108): `crowsnest groups` prints it and the report’s board
draws it. [`placer()`](#crowsnest.groupings.placer) reads the rows once and returns a
function from a row to its [`Place`](#crowsnest.groupings.Place). Nothing is maintained by hand but the person’s
`[themes]` table ([`crowsnest.themes`](crowsnest.themes.html.md#module-crowsnest.themes)).

```pycon
>>> rows = [{'session_id': 's1', 'label': 'lead'}, {'session_id': 's2', 'label': 'w1'}]
>>> graph = {'nodes': [{'name': 'lead', 'session_id': 's1', 'parent': None},
...                    {'name': 'w1', 'session_id': 's2', 'parent': 'lead'}]}
>>> of = placer('session', rows, lineage=graph)
>>> [of(row).name for row in rows]
['lead', 'lead']
```

### Module Attributes

| [`KINDS`](#crowsnest.groupings.KINDS)   | What sessions can be grouped by.   |
|----------------------------------------------------------|------------------------------------|

### Functions

| [`live_roots`](#crowsnest.groupings.live_roots)(rows, parents)               | Each row's session id to the id of its furthest ancestor among `rows` (itself, if none).                    |
|------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------|
| [`placer`](#crowsnest.groupings.placer)(by, rows, \*[, lineage, themes]) | What places one of `rows` in its group, for `by` in [`KINDS`](#crowsnest.groupings.KINDS). |
| [`project_of`](#crowsnest.groupings.project_of)(row)                         | `(key, name, is_folder)`: the repository behind the session's directory, else its folder.                   |
| [`tag_of`](#crowsnest.groupings.tag_of)(row)                             | A session as the commands address it: its label, `label@home` in a named home.                              |

### Classes

| [`Place`](#crowsnest.groupings.Place)(key, name, full[, tag, why, rule])   | The group of one row.   |
|---------------------------------------------------------------------------------------------|-------------------------|

### crowsnest.groupings.KINDS *= ('theme', 'project', 'session')*

What sessions can be grouped by.

### *class* crowsnest.groupings.Place(key, name, full, tag='', why='', rule=0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The group of one row. `key` tells groups apart, `name` is what a head shows,
`full` a longer name, for when two groups share one. `tag` and `why` say what kind of placing it
was, and `rule` is the theme rule that placed the row (0: not a theme).

### crowsnest.groupings.live_roots(rows, parents)

Each row’s session id to the id of its furthest ancestor among `rows` (itself, if
none). An ancestor that has exited ends the climb.

```pycon
>>> sorted(live_roots([{'session_id': 'a'}, {'session_id': 'c'}], {'c': 'b', 'b': 'a'}).items())
[('a', 'a'), ('c', 'c')]
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.groupings.placer(by, rows, `*`, lineage=None, themes=None)

What places one of `rows` in its group, for `by` in [`KINDS`](#crowsnest.groupings.KINDS).

`theme` is [`crowsnest.themes.infer()`](crowsnest.themes.html.md#crowsnest.themes.infer) over the person’s `themes` table;
`project` the repository, else the folder; `session` the live session furthest up
`lineage` ([`crowsnest.lineage.graph()`](crowsnest.lineage.html.md#crowsnest.lineage.graph)) from the row’s own.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]], [`Place`](#crowsnest.groupings.Place)]

### crowsnest.groupings.project_of(row)

`(key, name, is_folder)`: the repository behind the session’s directory, else its
folder.

A session’s `project` is the name of the directory it runs in, so sessions started
in a parent folder were grouped as `proj` or `t`: directories, not work. The
`origin` of that directory names the work, and keying by `owner/name` puts two
accounts’ sessions on one repository together. Without one, the folder stands, said
to be a folder.

```pycon
>>> project_of({'repo_url': 'https://github.com/o/mergeset', 'project': 'mergeset'})
('o/mergeset', 'mergeset', False)
>>> project_of({'repo_url': '', 'project': 'proj'})
('folder:proj', 'proj', True)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`bool`](https://docs.python.org/3/builtins/functions.html#bool)]

### crowsnest.groupings.tag_of(row)

A session as the commands address it: its label, `label@home` in a named home.

```pycon
>>> tag_of({'label': 'w1', 'home': 'mac'}), tag_of({'label': 'w1'})
('w1@mac', 'w1')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
