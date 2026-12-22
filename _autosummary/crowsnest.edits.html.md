# crowsnest.edits

Which repositories a session changes besides the one it was started in (#387).

A session’s working folder says where it began. One started in a folder that holds many
repositories, or in a shared checkout and working in a worktree elsewhere, changes others,
and nothing on the roster says so. Its transcript does: the result of every edit names the
file, and a commit is a shell command that runs somewhere (`crowsnest.ownwork.Command
.part_cwds()` reads where). [`repos_changed()`](#crowsnest.edits.repos_changed) gives those repositories, each with the last
time.

Read as [`crowsnest.increments`](crowsnest.increments.html.md#module-crowsnest.increments) reads: a transcript once, then what was appended to it.
Kept under `<data dir>/edits/`: repository addresses and times, never a file’s name, a
command or a word. A folder is looked up when its line is first read, so a worktree
removed since still counts; one already gone by then does not. A file changed by a shell
command and never committed is not seen.

### Module Attributes

| [`CACHE_VERSION`](#crowsnest.edits.CACHE_VERSION)   | every transcript is read again.   |
|------------------------------------------------------------------|-----------------------------------|

### Functions

| [`changed_elsewhere`](#crowsnest.edits.changed_elsewhere)(rows, \*, locate[, since])     | `{session id: {repository url: last time}}`: what each session of `rows` changed since `since` (ISO) in repositories other than its folder's own.   |
|---------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------|
| [`dflt_cache_dir`](#crowsnest.edits.dflt_cache_dir)()                                 | `<data dir>/edits`: one JSON file per transcript read.                                                                                              |
| [`folders_in`](#crowsnest.edits.folders_in)(record)                               | The folders one transcript record changes something in: a finished edit's, and those a `git commit` runs in.                                        |
| [`repo_at`](#crowsnest.edits.repo_at)(folder)                                  | The GitHub address of the repository `folder` is in, or `""`: owner and name alone, whatever else its remote's address holds.                       |
| [`repos_changed`](#crowsnest.edits.repos_changed)(transcripts, \*[, cache_dir, ...]) | `{repository url: last time}` over a session's transcripts (its own and its subagents').                                                            |

### crowsnest.edits.CACHE_VERSION *= 1*

every transcript is read again.

* **Type:**
  The version of what is kept. Bump it with `_taken()`

### crowsnest.edits.changed_elsewhere(rows, `*`, locate, since='', \*\*reading)

`{session id: {repository url: last time}}`: what each session of `rows`
changed since `since` (ISO) in repositories other than its folder’s own.

`locate(row)` is where a session’s transcript is; `None` for one whose folders are
not on this machine, since only here can a folder be told to be a repository’s.
`reading` goes to [`repos_changed()`](#crowsnest.edits.repos_changed).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.edits.dflt_cache_dir()

`<data dir>/edits`: one JSON file per transcript read.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.edits.folders_in(record)

The folders one transcript record changes something in: a finished edit’s, and
those a `git commit` runs in.

```pycon
>>> folders_in({"toolUseResult": {"filePath": "/w/lib/a.py", "structuredPatch": []}})
{'/w/lib'}
>>> folders_in({"toolUseResult": {"file": {"filePath": "/w/lib/a.py"}}})
set()
>>> call = {"type": "tool_use", "input": {"command": "cd /w/app && git commit -m x"}}
>>> [Path(f).name for f in folders_in({"cwd": "/w", "message": {"content": [call]}})]
['app']
```

* **Return type:**
  [`set`](https://docs.python.org/3/builtins/stdtypes.html#set)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.edits.repo_at(folder)

The GitHub address of the repository `folder` is in, or `""`: owner and name
alone, whatever else its remote’s address holds. The folder may be gone while the
checkout is still there.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.edits.repos_changed(transcripts, \*, cache_dir=None, repo_of=<function repo_at>)

`{repository url: last time}` over a session’s transcripts (its own and its
subagents’). One that cannot be read is passed over.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
