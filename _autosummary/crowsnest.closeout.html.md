# crowsnest.closeout

What a session that looks finished may still have to do: shown, never acted on.

`crowsnest close --finished` lists the sessions whose work is landed. Landed is not
always done. Two more things can be left, and each is named here with its next step:

* **issues**: an issue the session claimed (`crowsnest claim`), or said it closes
  (`Closes #N` in a `git commit` or `merge`, a `gh pr create`, `edit` or
  `merge`, or a `gh api` write of a pull request), that is still open, not claimed by
  another session now, and with no label handing it on (`[closeout] handoff_labels`);
* **deploy**: a commit on the default branch of an app that its last deploy does not hold,
  made while the session worked or up to a day later, changing a file the session wrote,
  with no open `needs-deploy` issue.

**Nothing decides by them.** They are read after the sessions are sorted, no check of the
reaper asks for them, no `crowsnest close` line changes with them, and a look that fails
costs its own lines only. Nor is anything fetched: an issue’s state comes from
[`crowsnest.refstate`](crowsnest.refstate.html.md#module-crowsnest.refstate)’s store, the default branch is the one the checkout last fetched.

What was looked at and could not be told is listed as `unknown`, never as done: an issue
whose state or repository is not known, a pull request’s text in a file that is gone or was
changed since, an app whose checkout, record or trackers cannot be read.

**Not looked at**, and so not said: a pull request made by a tool other than the shell, a
file written by a shell command rather than an edit tool, a command inside a script, a
repository named by `GH_REPO`, and a change made in a checkout that is gone, or whose
`origin` is not on GitHub, when no folder of its path has the name of the app’s checkout.

A deploy record is a JSON file, `{"deployed_at": "...", "sources": {"app/NAME":
{"local_path": "...", "git_sha": "..."}}}`, one per deploy; `[closeout]
deploy_records` names the files (`*` matches). An app no record names is not known to
be one, and says nothing.

### Functions

| [`cited_issues`](#crowsnest.closeout.cited_issues)(cites, \*, repo_of)                   | `(urls, unknown)` for what `_cites()` found: a number with no repository is in `repo_of(folder)`, and is unknown when that cannot be told.                                                                                               |
|-----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`configured`](#crowsnest.closeout.configured)(\*[, config, derived])                  | The [`looker()`](#crowsnest.closeout.looker) of the config file's `[closeout]` table, `None` when that turns it off.                                                                                                    |
| [`deploy_steps`](#crowsnest.closeout.deploy_steps)(written, \*, between, apps, ...)      | `(steps, unknown)`: a step for each of `apps` whose default branch holds a commit made `between` the two times, changing a file of `written`, that its last deploy does not; and what could not be told of the apps `written` may be in. |
| [`deploys`](#crowsnest.closeout.deploys)(patterns)                                  | `(apps, unread)`: each app's last deploy, `{"name", "folder", "sha", "at", "dirty"}`, out of the deploy records the `patterns` match; and the records that could not be read, with the patterns that match nothing.                      |
| [`issue_steps`](#crowsnest.closeout.issue_steps)(urls, \*, ref_state[, handoff_labels]) | `(steps, unknown)` for the issues at `urls`: a step for each one still open with no label of `handoff_labels`, and the ones whose state is not known.                                                                                    |
| [`looker`](#crowsnest.closeout.looker)(settings, \*[, ref_state, refs, ...])       | `(session) -> {"steps": [...], "unknown": [...]}`, for one run over many sessions.                                                                                                                                                       |

### crowsnest.closeout.cited_issues(cites, `*`, repo_of)

`(urls, unknown)` for what `_cites()` found: a number with no repository is in
`repo_of(folder)`, and is unknown when that cannot be told.

```pycon
>>> from crowsnest.ownwork import Command
>>> said = [Command(t, '/w') for t in (
...     'gh pr create -R o/r --body "Closes #3, fixes o/s#4"', 'rg "Closes #6"',
...     'cd /gone && git commit -m "Resolves #5"', 'git commit -m "Fixes #7"')]
>>> urls, unknown = cited_issues([c for s in said for c in _cites(s)],
...                              repo_of={'/w': 'o/here', '/gone': ''}.get)
>>> [u.removeprefix('https://github.com/') for u in urls]
['o/here/issues/7', 'o/r/issues/3', 'o/s/issues/4']
>>> unknown
['#5, in the repository of /gone']
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.closeout.configured(`*`, config=None, derived=None)

The [`looker()`](#crowsnest.closeout.looker) of the config file’s `[closeout]` table, `None` when that turns
it off. It never raises: a table, a record or a store that cannot be read is the
answer’s own failure at each session, since what is only shown must not stop the list.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`LiveSession`](crowsnest.registry.html.md#crowsnest.registry.LiveSession)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.closeout.deploy_steps(written, `*`, between, apps, undeployed, same_repo, handed_off)

`(steps, unknown)`: a step for each of `apps` whose default branch holds a commit
made `between` the two times, changing a file of `written`, that its last deploy
does not; and what could not be told of the apps `written` may be in.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)], [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.closeout.deploys(patterns)

`(apps, unread)`: each app’s last deploy, `{"name", "folder", "sha", "at",
"dirty"}`, out of the deploy records the `patterns` match; and the records that
could not be read, with the patterns that match nothing.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)], [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.closeout.issue_steps(urls, `*`, ref_state, handoff_labels=())

`(steps, unknown)` for the issues at `urls`: a step for each one still open with
no label of `handoff_labels`, and the ones whose state is not known.

```pycon
>>> known = {'https://github.com/o/r/issues/1': {'state': 'open'},
...          'https://github.com/o/r/issues/2': {'state': 'closed'},
...          'https://github.com/o/r/issues/3': {'state': 'open', 'labels': ['later']}}
>>> urls = [*known, 'https://github.com/o/r/issues/4']
>>> steps, unknown = issue_steps(urls, ref_state=known.get, handoff_labels=['later'])
>>> [s['next'] for s in steps], unknown
(['close or label https://github.com/o/r/issues/1'], ['https://github.com/o/r/issues/4'])
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)], [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.closeout.looker(settings, `*`, ref_state=None, refs=None, claims=None, derived=None)

`(session) -> {"steps": [...], "unknown": [...]}`, for one run over many sessions.

`ref_state` and `refs` are [`crowsnest.refstate`](crowsnest.refstate.html.md#module-crowsnest.refstate)’s reader and store, `claims`
[`crowsnest.ghclaims.local_claims()`](crowsnest.ghclaims.html.md#crowsnest.ghclaims.local_claims), `derived` where what a transcript says is
kept while it is unchanged (`crowsnest.guard.derived_store()`).

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`LiveSession`](crowsnest.registry.html.md#crowsnest.registry.LiveSession)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]
