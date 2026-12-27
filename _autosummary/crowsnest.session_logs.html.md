# crowsnest.session_logs

The log of each session as documents a page loads: what it told the person, by day.

A page that held every message of every session would weigh megabytes, so it loads them as
they are looked at. For each session there is one *head* (`log-<id>.json`: its asks, and
which days it has) and one document per day (`log-<id>.2026-01-31.json`: that day’s
messages, newest first). The days are UTC days: the names of the documents, not what a page
says to the person.

**A message is private, and is judged before it is split** ([`clean()`](#crowsnest.session_logs.clean)): the page’s
sanitiser reads the whole text, then [`crowsnest.told`](crowsnest.told.html.md#module-crowsnest.told) takes it apart. The judged text of
a message is remembered, since a message never changes and judging one costs more than
everything else here; [`read()`](#crowsnest.session_logs.read) keeps what a transcript told in one file, and reads the
transcript again only when it has changed.

[`write()`](#crowsnest.session_logs.write) keeps the documents in a folder of this machine, private to its owner, and
takes away those of sessions that are gone. Sending the folder is
[`crowsnest.publish.sync_dir()`](crowsnest.publish.html.md#crowsnest.publish.sync_dir)’s work, to a place that only the person can read, which
the config names and nothing here assumes.

[`refresh()`](#crowsnest.session_logs.refresh) does it for every session, on a schedule: one that nothing changed for is
not worked out again, and a run that has used its time leaves the rest as it was for the
next one.

Seams, one keyword each: `clean` (the sanitiser), `cache_dir` and `root` (the two
folders), `ref_state` (what an issue has become).

### Functions

| [`clean`](#crowsnest.session_logs.clean)(text)                                       | A message as a page may show it, judged whole, its lines kept.                                                                                                                    |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`dflt_root`](#crowsnest.session_logs.dflt_root)()                                       | `<data dir>/logs/documents`: where the documents are made before they are sent.                                                                                                   |
| [`documents`](#crowsnest.session_logs.documents)(row, found, asks, \*, since)            | `{file name: document}` for one session: its head, and a document for each day since `since` (an ISO time) that has a message.                                                    |
| [`name_of`](#crowsnest.session_logs.name_of)(home, session_id)                         | The name of a session's head, without its suffix: two homes never share one.                                                                                                      |
| [`read`](#crowsnest.session_logs.read)(transcript, \*[, briefed, cache_dir, clean]) | What a transcript told the person, cleaned, and what they typed in it.                                                                                                            |
| [`refresh`](#crowsnest.session_logs.refresh)(rows, \*, locate, typed[, briefed, ...])  | Make the documents of the sessions of `rows`, and take away those of any other.                                                                                                   |
| [`write`](#crowsnest.session_logs.write)(made, \*[, keep, root])                     | Make `root` hold exactly the documents `made` (one mapping per session), and those it has of the sessions in `keep` ([`name_of()`](#crowsnest.session_logs.name_of)). |

### Classes

| [`Told`](#crowsnest.session_logs.Told)([messages, typed])   | What one transcript holds for a log: what was told, and what the person typed.   |
|----------------------------------------------------------------------------|----------------------------------------------------------------------------------|

### *class* crowsnest.session_logs.Told(messages=(), typed=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What one transcript holds for a log: what was told, and what the person typed.

### crowsnest.session_logs.clean(text)

A message as a page may show it, judged whole, its lines kept.

```pycon
>>> clean("Merged.\n\nThe notes are in /Users/ana/notes.md")
'Merged.\n\nThe notes are in ~other/notes.md'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.session_logs.dflt_root()

`<data dir>/logs/documents`: where the documents are made before they are sent.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.session_logs.documents(row, found, asks, `*`, since)

`{file name: document}` for one session: its head, and a document for each day
since `since` (an ISO time) that has a message.

`row` is the session’s roster row. The head holds the asks last made since then, and
any that nothing answered however old; `older` counts the others that may still wait.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.session_logs.name_of(home, session_id)

The name of a session’s head, without its suffix: two homes never share one.

```pycon
>>> name_of("", "ab-1"), name_of("work", "ab-1")
('log-ab-1', 'log-work-ab-1')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.session_logs.read(transcript, \*, briefed=False, cache_dir=None, clean=<function clean>)

What a transcript told the person, cleaned, and what they typed in it.

Kept in `cache_dir` until the transcript changes; then it is read again, and only the
messages that are new are judged.

* **Return type:**
  [`Told`](#crowsnest.session_logs.Told)

### crowsnest.session_logs.refresh(rows, \*, locate, typed, briefed=(), ref_state=<function <lambda>>, since='', seconds=45.0, root=None, cache_dir=None, clock=<built-in function monotonic>)

Make the documents of the sessions of `rows`, and take away those of any other.

`locate` says where a row’s transcript is, `typed` what the person typed by session
([`crowsnest.tools.typed_by_session()`](crowsnest.tools.html.md#crowsnest.tools.typed_by_session)), `briefed` which sessions another one
started, `since` the first day to make (`DFLT_DAYS` ago).

A session is worked out again only when something it rests on changed: its transcript,
a reply it asked for typed in another session, what an issue it names has become, the
day. After `seconds` no other session is begun: those are `waiting`, keep the
documents they have, and are the first of the next run. One session with a long history
may take longer than that alone. One that cannot be read is in `failed`, and keeps
what it had.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.session_logs.write(made, `*`, keep=(), root=None)

Make `root` hold exactly the documents `made` (one mapping per session), and
those it has of the sessions in `keep` ([`name_of()`](#crowsnest.session_logs.name_of)).

A document that did not change is not rewritten, so sending the folder copies nothing
for it. Returns `{"documents": how many it holds, "removed": n}`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
