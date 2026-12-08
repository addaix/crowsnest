# crowsnest.autotrust

Opt-in trust roots (#559): a spawn or revive trusts the person’s own repositories.

Claude Code asks once per folder and account whether to trust it. The question guards
against a folder’s own `.claude` settings, hooks and MCP servers running code: a
real risk for other people’s repositories and downloaded data, none for the person’s
own. `[trust] roots` names where their own repositories live. A spawn or revive
(`crowsnest.spawn.spawn()`) into a folder this module vouches for records the trust
itself, exactly as `--trust` does.

**Off by default.** Only the person turns it on, in their own config file; an agent
never edits that line. A folder is vouched for only when every one of these holds:

- it lies under one of `roots`;
- no `exclude` path (relative to that root; default `forks`, `_tmp`, `misc`;
  compared without regard to letter case) is a prefix of its path;
- it is inside a git working tree that also lies under the root, and is that tree’s
  root or a folder holding files the tree tracks (a downloaded folder dropped inside a
  repository is not the repository’s);
- that tree has an `origin`, and **every** remote of it (`git remote -v`: a fork’s
  `upstream` too) is a GitHub repository of one of `owners`. The default owners
  are the rendered owners table (`$PRIV_OWNERS`, else
  `~/.config/priv/owners.json`): every owner whose `merge` kind is not `no`.
  No table and no key means no owners, so nothing is vouched for.

A tree with no `origin`, a remote that cannot be read, or one outside GitHub is never
vouched for. With `--trust` a spawn answers every startup dialog; vouching answers
only the trust dialog for `cwd` and the add-directory one when every added folder is
vouched for, never the external-imports dialog, and no spawn ever approves an MCP
server. [`audit()`](#crowsnest.autotrust.audit) (`crowsnest trust --audit`) lists, read-only, the trees under
the roots that each local account has not trusted yet.

### Module Attributes

| [`OWNERS_ENV`](#crowsnest.autotrust.OWNERS_ENV)   | Where the owners table is rendered for tools outside the package that keeps it.                         |
|---------------------------------------------------------------|---------------------------------------------------------------------------------------------------------|
| [`MAX_DEPTH`](#crowsnest.autotrust.MAX_DEPTH)    | How deep below a root [`audit()`](#crowsnest.autotrust.audit) looks for working trees. |

### Functions

| [`audit`](#crowsnest.autotrust.audit)(\*[, config, roots, owners, depth, ...])   | The working trees under the roots that each local account has not trusted.                                                                                                                   |
|---------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`checker`](#crowsnest.autotrust.checker)(\*[, config, settings, remotes_of])      | `(folder) -> reason`: why `folder` is vouched for, `""` when it is not.                                                                                                                      |
| [`is_tracked`](#crowsnest.autotrust.is_tracked)(tree, folder)                         | Whether `folder` is `tree`'s root or holds a file `tree` tracks.                                                                                                                             |
| [`remote_owners`](#crowsnest.autotrust.remote_owners)(tree)                              | Each remote of `tree` to its GitHub owner, from the fetch and push URLs as `git remote -v` resolves them; `""` for one that is not a GitHub repository, or whose URLs name different owners. |
| [`rendered_owners`](#crowsnest.autotrust.rendered_owners)([path])                          | The owners whose `merge` kind is not `no` in the rendered owners table; `()` when there is no readable table.                                                                                |
| [`verdict`](#crowsnest.autotrust.verdict)(folder, \*, settings, owners[, ...])     | Whether `folder` is vouched for, and why (or why not).                                                                                                                                       |

### crowsnest.autotrust.MAX_DEPTH *= 4*

How deep below a root [`audit()`](#crowsnest.autotrust.audit) looks for working trees.

### crowsnest.autotrust.OWNERS_ENV *= 'PRIV_OWNERS'*

Where the owners table is rendered for tools outside the package that keeps it.

### crowsnest.autotrust.audit(\*, config=None, roots=None, owners=None, depth=4, remotes_of=<function remote_owners>)

The working trees under the roots that each local account has not trusted.

Read-only: it writes no trust record. `roots` and `owners` stand in for the
config’s, so the person can look before turning the setting on. Each untrusted
tree says whether the setting would trust it (`auto`) and why or why not. An
account with no trust record on this machine is `unknown`, not “all trusted”.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.autotrust.checker(\*, config=None, settings=None, remotes_of=<function remote_owners>)

`(folder) -> reason`: why `folder` is vouched for, `""` when it is not.

Reads the settings once. Off (no `roots`), every answer is `""`.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)], [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.autotrust.is_tracked(tree, folder)

Whether `folder` is `tree`’s root or holds a file `tree` tracks.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.autotrust.remote_owners(tree)

Each remote of `tree` to its GitHub owner, from the fetch and push URLs as
`git remote -v` resolves them; `""` for one that is not a GitHub repository, or
whose URLs name different owners. `{}` when there is none or git cannot say.

```pycon
>>> remote_owners('/no/such/tree')
{}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.autotrust.rendered_owners(path=None)

The owners whose `merge` kind is not `no` in the rendered owners table; `()`
when there is no readable table.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### crowsnest.autotrust.verdict(folder, \*, settings, owners, remotes_of=<function remote_owners>, tracked=<function is_tracked>)

Whether `folder` is vouched for, and why (or why not).

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`bool`](https://docs.python.org/3/builtins/functions.html#bool), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
