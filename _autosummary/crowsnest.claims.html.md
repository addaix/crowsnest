# crowsnest.claims

A session’s own “I can be archived” signal, kept by session id (#303).

A session that has finished says so with `crowsnest archivable "<evidence>"`, run from
inside it. That does two things:

* writes its ledger’s `state` as `done — <evidence>`, which triage already reads as
  `safe_to_close`, so every surface that reads the ledger sees it;
* records a **claim**, `{session_id, name, ledger, state, at}`, under
  `data_dir()/claims/`, one JSON file per session id.

The claim exists because the ledger alone cannot carry this signal. A ledger is keyed by
name, so a new session that takes the name inherits its `state`. Also, its file is
rewritten by the Stop hook every turn, so the file’s time says nothing about when
`state` was written. The claim has its own time and its writer’s id. It is withdrawn
without anyone deleting it: the session is prompted after it (its time is older than the
last prompt), or its ledger’s `state` no longer reads what it claimed.

The claim is the session’s word; [`crowsnest.guard.archive_state()`](crowsnest.guard.html.md#crowsnest.guard.archive_state) is the verifier,
which runs the closing checks and keeps a session with unlanded work of its own.

```pycon
>>> store = {}
>>> doc = record({'session_id': 's1', 'name': 'w'}, ledger='/l/w.md',
...              state='done — PR merged', at='2026-01-01T00:00:00Z', store=store)
>>> sorted(store['s1'])
['at', 'ledger', 'name', 'session_id', 'state']
```

### Functions

| [`dflt_store`](#crowsnest.claims.dflt_store)()                                    | The claims under `data_dir()/claims/`.                             |
|--------------------------------------------------------------------------------------------------|--------------------------------------------------------------------|
| [`record`](#crowsnest.claims.record)(session, \*, ledger, state[, at, store]) | Keep `session`'s claim (`session_id` and `name`) and return it.    |
| [`state_for`](#crowsnest.claims.state_for)([evidence])                           | The ledger `state` a claim writes: `done`, or `done — <evidence>`. |

### Classes

| [`ClaimStore`](#crowsnest.claims.ClaimStore)(folder)   | One JSON file per session id in a folder; a key that is not an id is refused.   |
|-----------------------------------------------------------------------|---------------------------------------------------------------------------------|

### *class* crowsnest.claims.ClaimStore(folder)

Bases: [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)

One JSON file per session id in a folder; a key that is not an id is refused.

### crowsnest.claims.dflt_store()

The claims under `data_dir()/claims/`.

* **Return type:**
  [`ClaimStore`](#crowsnest.claims.ClaimStore)

### crowsnest.claims.record(session, `*`, ledger, state, at='', store=None)

Keep `session`’s claim (`session_id` and `name`) and return it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.claims.state_for(evidence='')

The ledger `state` a claim writes: `done`, or `done — <evidence>`.

```pycon
>>> state_for(), state_for('  PR #3 merged  ')
('done', 'done — PR #3 merged')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
