# crowsnest.configget

Read one value from the config file, from a shell, read-only (#526).

A script or a runbook step that must test a setting had only a `python -c "from
crowsnest.config import ..."` one-liner, which a command guard that refuses inline code
cannot accept. `crowsnest config get SECTION.KEY` is a plain command with an exit status:
0 when the value is set, 1 when it is unset or empty, 2 when the section or key does not
exist.

The value is what the settings loader holds ([`crowsnest.config`](crowsnest.config.html.md#module-crowsnest.config): defaults applied,
validated, the same object the courier or the guard reads), never the raw file, so a
check agrees with what the running code sees. A dotted path may go on into a mapping
(`courier.owner_keys.claude-ai`) or an attribute. Nothing is written.

Seam: `sections=`, a mapping of section name to a `(*, path) -> settings` loader
(default [`SECTIONS`](#crowsnest.configget.SECTIONS), every section that needs no further argument, and then the
top-level keys of [`TOP_LEVEL`](#crowsnest.configget.TOP_LEVEL) too). A section that takes a name (`lander`,
`cadence`) is not reachable here. [`crowsnest.configset`](crowsnest.configset.html.md#module-crowsnest.configset) writes through the same
tables.

```pycon
>>> get('guard.min_available_mb', sections={'guard': lambda *, path=None: {'min_available_mb': 300}})
300
>>> is_set(()), is_set({}), is_set(''), is_set(None), is_set(0), is_set(False)
(False, False, False, False, True, True)
```

### Module Attributes

| [`SECTIONS`](#crowsnest.configget.SECTIONS)   | Section name -> loader.                                                           |
|-------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`TOP_LEVEL`](#crowsnest.configget.TOP_LEVEL)  | The keys above every table, by their reader (`crowsnest config get spawn_model`). |
| [`FIELD_OF`](#crowsnest.configget.FIELD_OF)   | A file key -> the settings field it is read into, where the two differ.           |

### Functions

| [`get`](#crowsnest.configget.get)(dotted, \*[, path, sections])   | The value at `SECTION.KEY[.SUBKEY...]`; `KeyError` for a path that does not exist.   |
|--------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------|
| [`is_set`](#crowsnest.configget.is_set)(value)                       | Whether a value counts as set: not `None`, `""` or an empty container.               |
| [`render`](#crowsnest.configget.render)(value, \*[, as_json])        | A scalar as its text, anything else as JSON; `as_json` makes every value JSON.       |

### crowsnest.configget.FIELD_OF *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [str](https://docs.python.org/3/builtins/stdtypes.html#str)]* *= {'guard.min_available': 'guard.min_available_mb', 'guard.reserve': 'guard.reserve_mb'}*

A file key -> the settings field it is read into, where the two differ.

### crowsnest.configget.SECTIONS *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[..., [Any](https://docs.python.org/3/library/typing.html#typing.Any)]]* *= {'attention': <function attention_settings>, 'conflict_warn': <function conflict_warn_settings>, 'courier': <function courier_settings>, 'depends_on': <function depends_on_settings>, 'dispatch_overlap': <function dispatch_overlap_settings>, 'event_log': <function event_log_settings>, 'gh_claims': <function gh_claims_settings>, 'guard': <function guard_settings>, 'ledgers': <function ledger_settings>, 'pace': <function pace_settings>, 'plain_commands': <function plain_command_settings>, 'publish': <function publish_settings>, 'questions': <function questions_settings>, 'relations': <function relations_settings>, 'report': <function report_settings>, 'trust': <function trust_settings>, 'wait_push': <function wait_push_settings>, 'watch': <function watch_settings>}*

Section name -> loader. Built from the config module’s own keys and loaders, so a new
section reaches `config get` by one line here.

### crowsnest.configget.TOP_LEVEL *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[..., [Any](https://docs.python.org/3/library/typing.html#typing.Any)]]* *= {'claude_bin': <function claude_bin_setting>, 'root_bypass_ok': <function root_bypass_ok_setting>, 'spawn_memory_max': <function spawn_memory_max_setting>, 'spawn_model': <function spawn_model_setting>, 'spawn_permission_mode': <function spawn_permission_mode_setting>}*

The keys above every table, by their reader (`crowsnest config get spawn_model`).

### crowsnest.configget.get(dotted, `*`, path=None, sections=None)

The value at `SECTION.KEY[.SUBKEY...]`; `KeyError` for a path that does not exist.

A section name alone returns the whole settings object. A top-level key
([`TOP_LEVEL`](#crowsnest.configget.TOP_LEVEL)) is read by its own reader, and a file key that names its field
otherwise ([`FIELD_OF`](#crowsnest.configget.FIELD_OF), `guard.min_available`) reads that field.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### crowsnest.configget.is_set(value)

Whether a value counts as set: not `None`, `""` or an empty container.

`0` and `False` are values a person chose, so they count as set.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.configget.render(value, `*`, as_json=False)

A scalar as its text, anything else as JSON; `as_json` makes every value JSON.

```pycon
>>> render('x'), render(3), render({'a': (1, 2)})
('x', '3', '{"a": [1, 2]}')
>>> render('x', as_json=True)
'"x"'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
