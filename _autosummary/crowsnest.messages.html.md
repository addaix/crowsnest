# crowsnest.messages

Messages one session sent another with Claude Code’s own `SendMessage` (#218).

The event log knows the messages sent through `crowsnest tell`. A native message is in
the two transcripts only: the sender’s holds the tool’s result, the receiver’s the record
of what arrived, and both hold the same `msg_id`. [`native_messages()`](#crowsnest.messages.native_messages) joins them on
it, so a message is counted once, both ends are known by session id, and no name is
guessed at. One sent to a subagent has no `msg_id`, one from `crowsnest tell` has no
sender’s result, and one not yet read has no receiver’s record: none of them is here. Nor
is one that two sessions hold the same end of: a forked session starts with copies of
another’s records, and nothing says which of the two it was.

What it returns has the shape of the event log’s `message` lines, so
[`crowsnest.relations.from_events()`](crowsnest.relations.html.md#crowsnest.relations.from_events) reads both alike: counts add up, and a native
reply ends a `waits_on`.

A transcript is read once, then only past where it was last read
([`crowsnest.increments`](crowsnest.increments.html.md#module-crowsnest.increments)). What is kept, one file per transcript under
`<data dir>/messages/`, is ids and times, never a word of a message.

### Module Attributes

| [`CACHE_VERSION`](#crowsnest.messages.CACHE_VERSION)   | The shape of a cache file.   |
|------------------------------------------------------------------|------------------------------|

### Functions

| [`dflt_cache_dir`](#crowsnest.messages.dflt_cache_dir)()                                | `<data dir>/messages`: one JSON file per transcript read.                                                                       |
|--------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------|
| [`ends_of`](#crowsnest.messages.ends_of)(path, \*[, cache_dir])                  | `{"sent": {msg_id: time}, "received": {msg_id: time}}` of one transcript.                                                       |
| [`ids_in`](#crowsnest.messages.ids_in)(record)                                  | `("sent" | "received", msg_id)` for a transcript record that is one end of a native message, else `None`.                       |
| [`native_messages`](#crowsnest.messages.native_messages)(rows, \*, locate[, since, ...]) | The native messages between the sessions `rows` describe, as `message` lines: `{event, from_id, session_id, at}`, oldest first. |

### crowsnest.messages.CACHE_VERSION *= 1*

The shape of a cache file. A file of another version is read again from the start.

### crowsnest.messages.dflt_cache_dir()

`<data dir>/messages`: one JSON file per transcript read.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.messages.ends_of(path, `*`, cache_dir=None)

`{"sent": {msg_id: time}, "received": {msg_id: time}}` of one transcript.

Raises `OSError` for a transcript that cannot be read.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.messages.ids_in(record)

`("sent" | "received", msg_id)` for a transcript record that is one end of a
native message, else `None`.

```pycon
>>> mid = "0f8fad5b-d9cb-469f-a165-70867728950e"
>>> ids_in({"toolUseResult": {"success": True, "msg_id": mid}}) == ("sent", mid)
True
>>> came = {"kind": "peer", "msg_id": mid}
>>> ids_in({"origin": came}) == ("received", mid)
True
>>> ids_in({"attachment": {"type": "queued_command", "origin": came}})[0]
'received'
>>> ids_in({"toolUseResult": {"success": True, "msg_id": "some words"}})
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.messages.native_messages(rows, `*`, locate, since='', cache_dir=None)

The native messages between the sessions `rows` describe, as `message` lines:
`{event, from_id, session_id, at}`, oldest first. `at` is when it was sent: a
message written before a question does not answer it, however late it was read.

`locate(row)` is where a session’s transcript is (`None`: nowhere here).
`since` (ISO) leaves out the ones sent earlier. A transcript that cannot be
read is skipped, and its messages with it.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]
