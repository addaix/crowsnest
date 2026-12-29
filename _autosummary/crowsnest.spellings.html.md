# crowsnest.spellings

The same shell command, spelled so that the folders it reached can be read off it.

[`crowsnest.ownwork`](crowsnest.ownwork.html.md#module-crowsnest.ownwork) reads a session’s shell commands line by line, and takes a word
for a path only when it stands there in full. `R=/x/b` on one line and `sed -i ... $R/a`
on the next, a `for` loop over checkouts, `(cd /x/b` or `pushd /x/b` say as much to
a shell and nothing to that reader. [`spellings()`](#crowsnest.spellings.spellings) gives the other ways to write a
command that say it: each variable put in, once per value it is given in the command, each
`cd` on its own, each glob as the files it names. Nothing is run; what only running the
command would tell (`$(...)`, `read`, an environment variable) stays as it was.

The caller judges the command as it was written *and* each spelling, so a spelling that is
wrong (a value taken too late, a `cd` whose subshell has ended) can only add a folder.

### Module Attributes

| [`MAX_SPELLINGS`](#crowsnest.spellings.MAX_SPELLINGS)   | The most ways one command is spelled.   |
|------------------------------------------------------------------|-----------------------------------------|
| [`HIDDEN_SPACE`](#crowsnest.spellings.HIDDEN_SPACE)    | a private-use character no path holds.  |

### Functions

| [`long_words`](#crowsnest.spellings.long_words)(text, parts, \*[, cwd, may_look])      | Each word of `parts`, pieces of the command `text`, that a name with more than [`MAX_SPELLINGS`](#crowsnest.spellings.MAX_SPELLINGS) values is a part of, once per value: [`spellings()`](#crowsnest.spellings.spellings) puts in only the values that name a folder, and `fix-$n` may be a branch for each of them.   |
|----------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`spellings`](#crowsnest.spellings.spellings)(text, \*[, cwd, may_look, most, every]) | The other ways to write `text`, a shell command run in `cwd`; `[]` when they say nothing more.                                                                                                                                                                                                                                               |

### crowsnest.spellings.HIDDEN_SPACE *= '\\ue000'*

a private-use
character no path holds. Whoever makes a path of a word puts the space back.

* **Type:**
  Stands for a space inside a path, so that the path stays one word

### crowsnest.spellings.MAX_SPELLINGS *= 64*

The most ways one command is spelled. Past it a folder would be left out, so
[`spellings()`](#crowsnest.spellings.spellings) raises, and a check that raises keeps the session. For a command that
surely only looks, the check asks for more (`crowsnest.ownwork.surely_only_looks()`).

### crowsnest.spellings.long_words(text, parts, \*, cwd='', may_look=<function <lambda>>)

Each word of `parts`, pieces of the command `text`, that a name with more than
[`MAX_SPELLINGS`](#crowsnest.spellings.MAX_SPELLINGS) values is a part of, once per value: [`spellings()`](#crowsnest.spellings.spellings) puts in
only the values that name a folder, and `fix-$n` may be a branch for each of them.

```pycon
>>> text = "for n in " + " ".join(map(str, range(70))) + "; do git branch fix-$n; done"
>>> words = long_words(text, [text])
>>> len(words), words[-1]
(70, 'fix-69')
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.spellings.spellings(text, \*, cwd='', may_look=<function <lambda>>, most=64, every=False)

The other ways to write `text`, a shell command run in `cwd`; `[]` when they
say nothing more. `may_look(folder)` is asked before a glob is looked up there.
Raises a `RuntimeError` when there are more than `most`. Of a loop over many values
those that name no folder are left out, but with `every`, where two such loops raise.

```pycon
>>> spellings("R=/x/b\nsed -i s/1/2/ $R/a.py")
['R=/x/b\nsed -i s/1/2/ /x/b/a.py']
>>> spellings("for r in a b; do\n  cd /x/$r && git commit -am y\ndone")[1]
'for r in a b; do\n  cd /x/b && git commit -am y\ndone'
>>> spellings("(cd /x/b  # the other one\ngit stash)")
[' cd /x/b\ngit stash)']
>>> spellings("pushd /x/b >/dev/null\ngit stash\npopd")
['cd /x/b\ngit stash\ncd -']
>>> spellings("cd /x/b && git status"), spellings("cd $(mktemp -d) && make")
([], [])
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
