# crowsnest.inboxes

One inbox across machines: what waits on the owner elsewhere, on the page they open first.

The relations page is drawn from the sessions of the machine that renders it, so a person
who runs sessions on several machines had one inbox per machine (#257). This module is the
piece in between: every machine that publishes writes what its own inbox holds as one small
JSON file ([`snapshot()`](#crowsnest.inboxes.snapshot)), sent where `[relations] share` says, and the machine whose
page the owner opens reads the files the others left ([`read()`](#crowsnest.inboxes.read), `[relations]
inboxes`) and adds them to its own ([`elements()`](#crowsnest.inboxes.elements), [`merged_answers()`](#crowsnest.inboxes.merged_answers)).

```toml
# on a laptop
[relations]
share = "me@myserver:/srv/crowsnest-inboxes/"   # writes {machine}.json there

# on the server that renders the page the owner opens
[relations]
inboxes = "/srv/crowsnest-inboxes"
```

**What a snapshot holds**: the sessions that need the owner, with their asks, and the
unread or labelled answers, already sanitised and capped as the page shows them, with how
many questions and unread answers each session has. Of the sessions that do not wait,
only their ids (the live ones’, and those the counts are under), and never a machine’s
copy of another’s sessions:
each machine speaks for its own. It says on this page only what that machine’s own page says,
so its folder is as private as that page: readable by the owner alone.

**A machine that went quiet stays in the inbox**, with a line saying when it was last heard
from; so does one whose file cannot be read. Only removing its file takes a machine off
the page: a laptop that is shut for the night still has its questions.

**A snapshot is input.** It came over a network from another process, so everything in it
is sanitised, bounded and checked again here, as if a session had written it.

```pycon
>>> row = {"session_id": "a1", "label": "parser", "cwd": "/w/x", "status": "idle",
...        "verdict": {"group": "needs_you", "why": "decision", "reason": "Squash or rebase?"}}
>>> made = snapshot([row, {"session_id": "b2", "label": "docs", "status": "busy"}],
...                 machine="laptop", made_at="2026-01-01T12:00:00+00:00")
>>> made["machine"], [a["label"] for a in made["asks"]]
('laptop', ['parser'])
>>> found = checked(made, machine="laptop")
>>> [(n["data"]["label"], n["data"]["machine"]) for n in elements([found])([])
...  if n.get("type") == "session" and "machine" in n["data"]]
[('parser', 'laptop')]
```

### Module Attributes

| [`VERSION`](#crowsnest.inboxes.VERSION)   | add a field only as optional, and raise this with a reader for the old shape when that is not enough.   |
|------------------------------------------------------------|---------------------------------------------------------------------------------------------------------|

### Functions

| [`checked`](#crowsnest.inboxes.checked)(found, \*, machine)                        | A snapshot as this page may use it: every string sanitised and bounded again, every field of the type it should be, and `error` saying why there is nothing in it.                                                                                                                                    |
|-----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`counted_in`](#crowsnest.inboxes.counted_in)(questions, \*[, labels])                | How many answers are unread, and how many questions were asked, in each session, by its node id (`""` for the questions of none): the counts of [`crowsnest.relations_page.inbox_answers()`](crowsnest.relations_page.html.md#crowsnest.relations_page.inbox_answers), session by session. |
| [`elements`](#crowsnest.inboxes.elements)(found, \*[, me, machine_of])              | A reader ([`crowsnest.relations`](crowsnest.relations.html.md#module-crowsnest.relations)'s `sources` seam) of the other machines' asks: each waiting session with its machine, folder and repository, and `machine` on every session's node, the ones of this machine too (`me`).    |
| [`merged_answers`](#crowsnest.inboxes.merged_answers)(mine, found, \*[, me, ...])         | This machine's answers ([`crowsnest.relations_page.inbox_answers()`](crowsnest.relations_page.html.md#crowsnest.relations_page.inbox_answers)) and the other machines', as one list in the same order and under the same caps, each row naming its `machine`.                              |
| [`merged_marks`](#crowsnest.inboxes.merged_marks)(mine, found, \*[, store])             | What labelling each ask needs, the other machines' asks included.                                                                                                                                                                                                                                     |
| [`needs_owner`](#crowsnest.inboxes.needs_owner)(row)                                   | Whether a triaged roster row is in the inbox's *Asks*, by the page's own rule: the verdict says it needs its person, or it is stopped at a prompt.                                                                                                                                                    |
| [`notices`](#crowsnest.inboxes.notices)(found)                                     | What the page needs to say that a machine went quiet: its name, when its snapshot was made, after how many minutes that is late, and why there is none.                                                                                                                                               |
| [`read`](#crowsnest.inboxes.read)(folder, \*[, me])                             | The other machines' snapshots in `folder`, one per `<machine>.json`, checked.                                                                                                                                                                                                                         |
| [`snapshot`](#crowsnest.inboxes.snapshot)(rows, \*, machine, made_at[, every, ...]) | What this machine's inbox holds, for the other machines' pages.                                                                                                                                                                                                                                       |
| [`spoken_for`](#crowsnest.inboxes.spoken_for)(rows, found, \*, far, as_of[, ...])     | One voice for each session, for what it asks and for its answers.                                                                                                                                                                                                                                     |
| [`write`](#crowsnest.inboxes.write)(made, path)                                  | Keep a snapshot at `path`, whole or not at all and for its owner's eyes only.                                                                                                                                                                                                                         |

### Classes

| [`Voices`](#crowsnest.inboxes.Voices)(rows, found, questions, copied, ...)   | Who speaks for each session ([`spoken_for()`](#crowsnest.inboxes.spoken_for)).   |
|------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------|

### crowsnest.inboxes.VERSION *= 1*

add a field only as
optional, and raise this with a reader for the old shape when that is not enough.

* **Type:**
  The snapshot’s shape. Stored data that other machines read

### *class* crowsnest.inboxes.Voices(rows, found, questions, copied, machine_of)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Who speaks for each session ([`spoken_for()`](#crowsnest.inboxes.spoken_for)).

#### copied *: [list](https://docs.python.org/3/builtins/stdtypes.html#list)[[Mapping](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)]*

listed
where the owner labelled them here, never counted.

* **Type:**
  A synced copy’s questions of the sessions their own machine speaks for

#### found *: [list](https://docs.python.org/3/builtins/stdtypes.html#list)[[dict](https://docs.python.org/3/builtins/stdtypes.html#dict)]*

The other machines’ snapshots, each with only the sessions it speaks for.

#### machine_of *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [str](https://docs.python.org/3/builtins/stdtypes.html#str)]*

the
name of the copy’s home.

* **Type:**
  The machine of each session this one has only as a synced copy, by node id

#### questions *: [list](https://docs.python.org/3/builtins/stdtypes.html#list)[[Mapping](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)]*

The questions this machine counts.

#### rows *: [list](https://docs.python.org/3/builtins/stdtypes.html#list)[[dict](https://docs.python.org/3/builtins/stdtypes.html#dict)]*

This machine’s roster rows, a synced copy’s in its own machine’s words when those
are fresh.

### crowsnest.inboxes.checked(found, `*`, machine)

A snapshot as this page may use it: every string sanitised and bounded again, every
field of the type it should be, and `error` saying why there is nothing in it.

```pycon
>>> checked({"v": 99}, machine="laptop")["error"]
'its file was written by a newer crowsnest'
>>> checked({"v": 1, "made_at": "yesterday"}, machine="laptop")["error"]
'its file does not say when it was made'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.inboxes.counted_in(questions, `*`, labels=None)

How many answers are unread, and how many questions were asked, in each session, by
its node id (`""` for the questions of none): the counts of
[`crowsnest.relations_page.inbox_answers()`](crowsnest.relations_page.html.md#crowsnest.relations_page.inbox_answers), session by session.

```pycon
>>> counted_in([{"session_id": "a", "unread": True}, {"session_id": "a"}, {}])
{'session:a': (1, 2), '': (0, 1)}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`int`](https://docs.python.org/3/builtins/functions.html#int)]]

### crowsnest.inboxes.elements(found, `*`, me='', machine_of=None)

A reader ([`crowsnest.relations`](crowsnest.relations.html.md#module-crowsnest.relations)’s `sources` seam) of the other machines’
asks: each waiting session with its machine, folder and repository, and `machine`
on every session’s node, the ones of this machine too (`me`).

A folder and a machine are keyed by the machine’s name, so `/w/x` on two machines is
two folders, while one repository checked out on both is one repository. A session
this roster already has keeps its place here and gains its machine’s name. `found`
and `machine_of` are what [`spoken_for()`](#crowsnest.inboxes.spoken_for) left: whoever may not speak for a
session is out of it, and a session that is only a synced copy has its own machine,
as has one that ran here once and now asks from another.

```pycon
>>> theirs = [{"machine": "laptop", "asks": [_ask({"session_id": "a1", "label": "p",
...     "cwd": "/w/x", "verdict": {"group": "needs_you", "reason": "Go?"}})]}]
>>> read = elements(theirs, me="server")
>>> [e["id"] for e in read([{"session_id": "b2", "label": "q"}]) if "source" not in e]
['session:b2', 'session:a1', 'owner:me', 'session:a1', 'machine:laptop', 'folder:laptop:/w/x', 'session:a1']
```

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`Sequence`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Sequence)[[`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)]], [`Iterable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterable)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]]

### crowsnest.inboxes.merged_answers(mine, found, `*`, me='', machine_of=None, copied=(), store=None, shown=None, kept=None)

This machine’s answers ([`crowsnest.relations_page.inbox_answers()`](crowsnest.relations_page.html.md#crowsnest.relations_page.inbox_answers)) and the
other machines’, as one list in the same order and under the same caps, each row
naming its `machine`. The counts are of all of them; `elsewhere`, when there is
any, is how many of the unread ones are not in the list, by the machine that has them.

`found` is what [`spoken_for()`](#crowsnest.inboxes.spoken_for) left, so no session is counted twice.
`machine_of` names the machine of the rows of a synced copy, by session node id;
the others are of `me`. `copied` are rows of such a copy that its own machine
speaks for: listed when that machine does not list them, never counted. A label set
here on another machine’s answer is in this machine’s record; the later of it and that
machine’s own counts, and the unread count follows what it hides or brings back.

```pycon
>>> def row(i, at, node, **more):
...     return {"id": i, "q": i, "answered": at, "asked": at, "rev": "", "node": node, **more}
>>> mine = {"rows": [row("m1", "2026-01-02T00:00:00Z", "session:a")], "unread": 1, "asked": 4}
>>> theirs = [{"machine": "laptop", "answers": {"sessions": {"session:b": [8, 20]},
...     "rows": [row("t1", "2026-01-03T00:00:00Z", "session:b")]}}]
>>> out = merged_answers(mine, theirs, me="server", store={})
>>> [(r["id"], r["machine"]) for r in out["rows"]], out["unread"], out["asked"]
([('t1', 'laptop'), ('m1', 'server')], 9, 24)
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.inboxes.merged_marks(mine, found, `*`, store=None)

What labelling each ask needs, the other machines’ asks included.

A label set on this page is kept in this machine’s record, whichever machine the ask
is from, and one set on that machine’s page is in its own: the later of the two is
the one that counts. `found` is what [`spoken_for()`](#crowsnest.inboxes.spoken_for) left.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.inboxes.needs_owner(row)

Whether a triaged roster row is in the inbox’s *Asks*, by the page’s own rule: the
verdict says it needs its person, or it is stopped at a prompt.

```pycon
>>> needs_owner({"verdict": {"group": "needs_you"}}), needs_owner({"status": "waiting"})
(True, True)
>>> needs_owner({"status": "waiting", "verdict": {"group": "assistant"}}), needs_owner({})
(False, False)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.inboxes.notices(found)

What the page needs to say that a machine went quiet: its name, when its snapshot
was made, after how many minutes that is late, and why there is none.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.inboxes.read(folder, `*`, me='')

The other machines’ snapshots in `folder`, one per `<machine>.json`, checked.

A file that cannot be read is a machine with an `error` and nothing else, never one
left out; a folder that is not there is one such entry with no name, and so are the
files past `MAX_MACHINES`. `me` is this machine’s own name: its file, when the
folder has it too, is not read.

```pycon
>>> [(m["machine"], bool(m["error"])) for m in read("/nonexistent-for-doctest")]
[('', True)]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.inboxes.snapshot(rows, `*`, machine, made_at, every=None, answers=None, answered_in=None, marks=None, line_of=None)

What this machine’s inbox holds, for the other machines’ pages.

`rows` are this machine’s own triaged roster rows, `answers` its inbox’s answers
([`crowsnest.relations_page.inbox_answers()`](crowsnest.relations_page.html.md#crowsnest.relations_page.inbox_answers); `None` when they were not read,
which is not the same as none) and `answered_in` how many are unread and how many
were asked in each session, by its node id: a page may take one session’s count and not
another’s. `marks` is what the owner’s record needs to label each ask, by session
node id, and `line_of(row)` the generated line an ask leads with.
`every` is how many seconds usually pass between two snapshots, when known.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.inboxes.spoken_for(rows, found, `*`, far, as_of, questions=(), items=None)

One voice for each session, for what it asks and for its answers.

- A session of *this* machine (one with a row or a question in a home that is not in
  `far`) is spoken for by this machine alone.
- A machine whose Claude home is synced here (`far` names those homes) has its
  sessions on this roster already, judged without their ledgers, which are not synced.
  Its own snapshot knows better while it is not late; when it is late, the copy
  stands: it may be newer. What the copy asks stands too when that snapshot lists no
  ask of the session: an ask too many is seen, one too few is not.
- Of several snapshots with one session (a machine that was renamed) the newest that
  is not late speaks, else the newest; one whose clock is ahead comes last. One that
  says a session is live there and asks nothing silences the ask of a late one made
  before it, never that of one that is not late: the session may have moved there.
  (One that does not say which are, as an older crowsnest’s, silences those whose
  answers it counts.) A session open on two machines at once, idle on the one, is
  silenced on the other once that one is late.

`items` says which session each item of this machine’s record is of, by item id: a
snapshot that names one for another session, or one that another snapshot named
before it, has it taken out, since a label on the page is kept by item.

* **Return type:**
  [`Voices`](#crowsnest.inboxes.Voices)

### crowsnest.inboxes.write(made, path)

Keep a snapshot at `path`, whole or not at all and for its owner’s eyes only.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)
