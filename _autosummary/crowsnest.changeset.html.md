# crowsnest.changeset

Cross-repository change sets: validate the set together before any of it lands (#314).

A change that needs a change in another repository says so (`Depends-On:`, mergeset’s
`mergeset.depends`), and the merge hook ([`crowsnest.dependsguard`](crowsnest.dependsguard.html.md#module-crowsnest.dependsguard)) refuses to
land it before what it needs. That fixes the *order*. It does not prove the *set*: the
library change can land and release, and the consumer still fail against it. This module
proves it first.

The set
: [`collect()`](#crowsnest.changeset.collect) walks from one change to every change it needs (its `Depends-On`
  lines, transitively) and every open change that needs it (`dependents=`: by
  default a GitHub search for the change in open pull request bodies, kept only when
  the hit itself declares the change), and orders them with
  `mergeset.depends.landing_order()`, which refuses a cycle.

Trust
: It runs the code it reaches, so it reaches only so far. A change must live under a
  **trusted owner** (the asking change’s owner, the owners of the config file’s
  `[lander."owner/name"]` repositories, and `[changeset] owners`), and an open one
  must be by the repository’s owner, a member or a collaborator. A search hit outside
  is ignored; a declared dependency outside, an outside author, a change closed without
  landing, an unreadable change or line, a cycle, two open changes of one repository
  that do not stack: each is an **error of the set**, and a set with errors is never
  run, nor answered from the store.

The run
: [`validate()`](#crowsnest.changeset.validate) installs one tree per repository into one fresh `uv` environment,
  editable, so each consumer imports the others’ heads, not their releases: an open
  change’s head (`refs/pull/N/head`; of a stack in one repository, its tip), else a
  merged change’s merge commit (several merged: the default branch). Each consumer also
  gets its test extras and groups ([`TEST_EXTRAS`](#crowsnest.changeset.TEST_EXTRAS)) and `pytest`. Then the gate of
  every change that needs another runs in its own tree, in that environment, with a
  `HOME` of its own: `[changeset.gates] "owner/name"` when the config file names
  one, else `python -m pytest -q`. A step past its time ends with its whole process
  group. A clone or a fetch that fails is `environment`, on the set: nobody’s change.
  An install the resolver refuses (the trees do not fit together) is `fail`: that is
  what a set is checked for.

The verdict
: Kept per *plan* ([`plan()`](#crowsnest.changeset.plan): what is installed at which commit, and each consumer’s
  gate) under `data_dir()/changesets/`, so the same plan is not run twice
  (`again=True` runs anyway). `environment` is never kept.

Nothing here merges, and nothing calls it on its own: `crowsnest changeset show` and
`crowsnest changeset validate` do, and a lander may. Python repositories only in this
slice. Seams: `read=` (mergeset’s `StateOf` shape: a `ChangeRef` in, a mapping
out), `dependents=`, `owners=`, `run=`, `gate_of=`, `clone_url=`, `store=`.

### Module Attributes

| [`PASS`](#crowsnest.changeset.PASS)            | per consumer `pass`/`fail`; for the set also `environment` (the workspace could not be made, nobody's change) and `nothing` (no change needs another).   |
|------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`FAIL`](#crowsnest.changeset.FAIL)            | per consumer `pass`/`fail`; for the set also `environment` (the workspace could not be made, nobody's change) and `nothing` (no change needs another).   |
| [`ENVIRONMENT`](#crowsnest.changeset.ENVIRONMENT)     | per consumer `pass`/`fail`; for the set also `environment` (the workspace could not be made, nobody's change) and `nothing` (no change needs another).   |
| [`NOTHING`](#crowsnest.changeset.NOTHING)         | per consumer `pass`/`fail`; for the set also `environment` (the workspace could not be made, nobody's change) and `nothing` (no change needs another).   |
| [`TRUSTED_AUTHORS`](#crowsnest.changeset.TRUSTED_AUTHORS) | The authors whose open change may be run.                                                                                                                |
| [`TEST_EXTRAS`](#crowsnest.changeset.TEST_EXTRAS)     | The extras and dependency groups a consumer's tests are installed with, when it has them.                                                                |
| [`STEP_TIMEOUT_S`](#crowsnest.changeset.STEP_TIMEOUT_S)  | Seconds one clone, fetch or install may take, and one gate.                                                                                              |
| [`MAX_CHANGES`](#crowsnest.changeset.MAX_CHANGES)     | How many changes a set may hold before [`collect()`](#crowsnest.changeset.collect) stops walking.                                         |
| [`DFLT_GATE`](#crowsnest.changeset.DFLT_GATE)       | The gate when the config file names none.                                                                                                                |
| [`TAIL_CHARS`](#crowsnest.changeset.TAIL_CHARS)      | How much of a failing step's output is kept.                                                                                                             |
| [`MAX_SKIPPED`](#crowsnest.changeset.MAX_SKIPPED)     | How many ignored hits a set names one by one (#407).                                                                                                     |
| [`SEARCH_LIMIT`](#crowsnest.changeset.SEARCH_LIMIT)    | How many search hits one query asks for; a full page is an error of the set (#423).                                                                      |

### Functions

| [`collect`](#crowsnest.changeset.collect)(ref, \*[, read, dependents, owners, ...])   | Every change reachable from `ref` through `Depends-On` lines, both ways, with its landing order; `dependents=None` walks one way only.                                                                                                                      |
|------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`dflt_gate_of`](#crowsnest.changeset.dflt_gate_of)(repo, \*[, path])                      | `[changeset.gates] "<repo>"` from the config file, else [`DFLT_GATE`](#crowsnest.changeset.DFLT_GATE).                                                                                                                                         |
| [`dflt_store`](#crowsnest.changeset.dflt_store)([root])                                  | One JSON file per plan under `root` (default `<data dir>/changesets`).                                                                                                                                                                                      |
| [`gh_dependents`](#crowsnest.changeset.gh_dependents)(ref)                                  | The default `dependents`: open pull requests whose body names `ref` (as `owner/name#N` or its URL).                                                                                                                                                         |
| [`gh_read`](#crowsnest.changeset.gh_read)(ref)                                        | The default `read`: a pull request's state (`OPEN`, `MERGED`, `CLOSED`), head, merge commit, title, body and author association, in one REST call.                                                                                                          |
| [`heads_of`](#crowsnest.changeset.heads_of)(found, \*[, head_of, clone_url])           | The default-branch commit of each repository the set installs from its default branch (two or more merged changes and no open one); a repository it cannot read is left out.                                                                                |
| [`parse`](#crowsnest.changeset.parse)(text)                                         | One change reference (a pull request URL or `owner/name#N`) as a mergeset `ChangeRef`; `ValueError` for anything else, or a repository name GitHub would not accept (mergeset is an optional dependency, so the examples are in `tests/test_changeset.py`). |
| [`plan`](#crowsnest.changeset.plan)(found, \*[, gate_of, heads])                   | What a run installs and gates, without running anything.                                                                                                                                                                                                    |
| [`requirements_of`](#crowsnest.changeset.requirements_of)(tree)                               | `tree`'s editable install argument with its test extras, then the requirements of its test dependency groups, then `pytest`.                                                                                                                                |
| [`trusted_owners`](#crowsnest.changeset.trusted_owners)(repo, \*[, path])                    | The owners whose repositories a set may reach from a change in `repo`: its own owner, the owners of `[lander."owner/name"]` repositories, `[changeset] owners`.                                                                                             |
| [`validate`](#crowsnest.changeset.validate)(found, \*[, workspace, run, ...])          | Install the set's trees into one environment and run each consumer's gate in it (see the module docstring).                                                                                                                                                 |
| [`validated`](#crowsnest.changeset.validated)(found, \*[, store, again, now, ...])      | [`validate()`](#crowsnest.changeset.validate), unless this plan already has a verdict (`again` runs it anyway).                                                                                                                               |

### Classes

| [`Change`](#crowsnest.changeset.Change)(repo, number[, state, head, title, ...])   | One change of a set: where it is, and what it needs.                        |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------|
| [`ChangeSet`](#crowsnest.changeset.ChangeSet)([changes, order, errors, carried, ...]) | The changes reachable from one change through `Depends-On` lines both ways. |

### *class* crowsnest.changeset.Change(repo, number, state='', head='', title='', needs=(), author='', merge_commit='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One change of a set: where it is, and what it needs.

#### *property* is_merged *: [bool](https://docs.python.org/3/builtins/functions.html#bool)*

Whether the change has landed (its merge commit is what is installed).

#### *property* is_open *: [bool](https://docs.python.org/3/builtins/functions.html#bool)*

Whether the change is still open (its head is what would land).

#### *property* ref *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

`owner/name#N`, the key the change is known by in a set.

### *class* crowsnest.changeset.ChangeSet(changes=dict(), order=(), errors=list(), carried=dict(), skipped=list(), \_skipped_n=0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The changes reachable from one change through `Depends-On` lines both ways.

`changes` maps `owner/name#N` to its [`Change`](#crowsnest.changeset.Change); `order` is the landing
order; `errors` are what make the set untrustworthy (a set with any is never run
nor answered from the store); `carried` and `skipped` are described below.
[`to_jdict()`](#crowsnest.changeset.ChangeSet.to_jdict) is the JSON form `crowsnest changeset show` prints.

#### carried *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [str](https://docs.python.org/3/builtins/stdtypes.html#str)]*

`{lower: tip}`.

* **Type:**
  An open change carried by the tip of its repository’s stack

#### skip(text)

Record an ignored change; past [`MAX_SKIPPED`](#crowsnest.changeset.MAX_SKIPPED) they are only counted.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### skipped *: [list](https://docs.python.org/3/builtins/stdtypes.html#list)[[str](https://docs.python.org/3/builtins/stdtypes.html#str)]*

Changes a search found mentioning one of the set and that were ignored (an outside
author, or a repository outside the trusted owners), so a set cannot read as
complete while one that needs it was left out (#407). At most
[`MAX_SKIPPED`](#crowsnest.changeset.MAX_SKIPPED) are named; the rest are counted in the last entry.

#### to_jdict()

The set as plain JSON-able data: order, changes, errors and what was skipped.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.changeset.DFLT_GATE *= 'python -m pytest -q'*

The gate when the config file names none.

### crowsnest.changeset.ENVIRONMENT *= 'environment'*

per consumer `pass`/`fail`; for the set also `environment` (the
workspace could not be made, nobody’s change) and `nothing` (no change needs another).

* **Type:**
  Verdicts

### crowsnest.changeset.FAIL *= 'fail'*

per consumer `pass`/`fail`; for the set also `environment` (the
workspace could not be made, nobody’s change) and `nothing` (no change needs another).

* **Type:**
  Verdicts

### crowsnest.changeset.MAX_CHANGES *= 20*

How many changes a set may hold before [`collect()`](#crowsnest.changeset.collect) stops walking.

### crowsnest.changeset.MAX_SKIPPED *= 20*

How many ignored hits a set names one by one (#407).

### crowsnest.changeset.NOTHING *= 'nothing'*

per consumer `pass`/`fail`; for the set also `environment` (the
workspace could not be made, nobody’s change) and `nothing` (no change needs another).

* **Type:**
  Verdicts

### crowsnest.changeset.PASS *= 'pass'*

per consumer `pass`/`fail`; for the set also `environment` (the
workspace could not be made, nobody’s change) and `nothing` (no change needs another).

* **Type:**
  Verdicts

### crowsnest.changeset.SEARCH_LIMIT *= 50*

How many search hits one query asks for; a full page is an error of the set (#423).

### crowsnest.changeset.STEP_TIMEOUT_S *= 600*

Seconds one clone, fetch or install may take, and one gate.

### crowsnest.changeset.TAIL_CHARS *= 4000*

How much of a failing step’s output is kept.

### crowsnest.changeset.TEST_EXTRAS *= ('test', 'tests', 'testing', 'dev')*

The extras and dependency groups a consumer’s tests are installed with, when it has them.

### crowsnest.changeset.TRUSTED_AUTHORS *= frozenset({'COLLABORATOR', 'MEMBER', 'OWNER'})*

The authors whose open change may be run.

### crowsnest.changeset.collect(ref, \*, read=<function gh_read>, dependents=<function gh_dependents>, owners=None, max_changes=20)

Every change reachable from `ref` through `Depends-On` lines, both ways, with
its landing order; `dependents=None` walks one way only. `owners` defaults to
[`trusted_owners()`](#crowsnest.changeset.trusted_owners). See the module docstring for what is an error of the set.

* **Return type:**
  [`ChangeSet`](#crowsnest.changeset.ChangeSet)

### crowsnest.changeset.dflt_gate_of(repo, `*`, path=None)

`[changeset.gates] "<repo>"` from the config file, else [`DFLT_GATE`](#crowsnest.changeset.DFLT_GATE).

Not the lander’s `validate`: that is written for its own checkout, and may build
its own environment against the releases (`uv run`), which would test nothing here.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.changeset.dflt_store(root=None)

One JSON file per plan under `root` (default `<data dir>/changesets`).

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.changeset.gh_dependents(ref)

The default `dependents`: open pull requests whose body names `ref` (as
`owner/name#N` or its URL). Only candidates: [`collect()`](#crowsnest.changeset.collect) keeps one only when
it declares `ref` itself. A pull request in the same repository may say `#N`,
which a search cannot tell from any other, so it is not looked for.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.changeset.gh_read(ref)

The default `read`: a pull request’s state (`OPEN`, `MERGED`, `CLOSED`),
head, merge commit, title, body and author association, in one REST call.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.changeset.heads_of(found, \*, head_of=<function \_dflt_head_of>, clone_url=<function <lambda>>)

The default-branch commit of each repository the set installs from its default
branch (two or more merged changes and no open one); a repository it cannot read is
left out.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.changeset.parse(text)

One change reference (a pull request URL or `owner/name#N`) as a mergeset
`ChangeRef`; `ValueError` for anything else, or a repository name GitHub would
not accept (mergeset is an optional dependency, so the examples are in
`tests/test_changeset.py`).

### crowsnest.changeset.plan(found, \*, gate_of=<function dflt_gate_of>, heads=None)

What a run installs and gates, without running anything.

`installs`: one `{repo, ref, commit, fetch}` per repository (`commit` `''` is
its default branch, with the merge commits it must hold under `merged`; `fetch`
the pull request to fetch first, or `0`). `consumers`: `{ref, repo, gate,
needs}` for each installed open change that needs another (itself or a change it
carries). `carries`: `{tip, ref, head, fetch}` for each lower change a tip must
contain. `heads`: the commit each default-branch install is pinned to (`heads_of`);
`key`: the plan’s store key, which holds the carried heads and those commits, so
code that was not tested never answers for the set (#407).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.changeset.requirements_of(tree)

`tree`’s editable install argument with its test extras, then the requirements
of its test dependency groups, then `pytest`.

```pycon
>>> requirements_of(Path('/no/such/tree'))[-1]
'pytest'
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.changeset.trusted_owners(repo, `*`, path=None)

The owners whose repositories a set may reach from a change in `repo`: its own
owner, the owners of `[lander."owner/name"]` repositories, `[changeset] owners`.

* **Return type:**
  [`frozenset`](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.changeset.validate(found, \*, workspace=None, run=<function \_dflt_run>, gate_of=<function dflt_gate_of>, clone_url=<function <lambda>>, heads=None)

Install the set’s trees into one environment and run each consumer’s gate in it
(see the module docstring). Returns `{"verdict", "key", "installs", "consumers":
{ref: {"verdict", "gate", "needs", "tail"}}, "install": tail | None,
"environment": {"step", "tail"} | None}`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.changeset.validated(found, \*, store=None, again=False, now=None, gate_of=<function dflt_gate_of>, head_of=<function \_dflt_head_of>, \*\*validate_kw)

[`validate()`](#crowsnest.changeset.validate), unless this plan already has a verdict (`again` runs it
anyway). A set with errors is never answered from the store, and an `environment`
verdict is never kept: it is no verdict on the changes.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
