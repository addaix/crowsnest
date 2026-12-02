# crowsnest.assistant

Embedded assistants: sessions that are the model behind an application, not work.

A program that embeds an assistant (a chat box on a page, a voice loop) starts Claude Code
sessions that answer one person’s questions and never wait on anyone. In the roster they
are noise in the list whose job is to say what needs the owner. The starter marks the
session’s working folder with one file, [`MARKER`](#crowsnest.assistant.MARKER), holding JSON such as
`{"host": "speakingtube", "profile": "desk-assistant"}`; crowsnest reads it here, once,
and every surface takes it from the roster row’s `assistant` field:

- triage puts the session in its own group, `assistant`, never in `needs_you`;
- `revive` does not offer to resume one a reboot killed (its host opens its own);
- the transcript is untouched, so tools that read past sessions still see what was asked.

```pycon
>>> import json, tempfile
>>> from pathlib import Path
>>> d = Path(tempfile.mkdtemp())
>>> assistant_marker(str(d)) is None
True
>>> _ = (d / MARKER).write_text(json.dumps({"host": "speakingtube", "profile": "desk"}))
>>> assistant_marker(str(d))
{'host': 'speakingtube', 'profile': 'desk'}
```

### Module Attributes

| [`MARKER`](#crowsnest.assistant.MARKER)   | The file, in a session's working folder, that says the session is an embedded assistant.   |
|-----------------------------------------------------------|--------------------------------------------------------------------------------------------|

### Functions

| [`assistant_marker`](#crowsnest.assistant.assistant_marker)(cwd)   | `{"host", "profile"}` when `cwd` holds the marker, else `None`.   |
|--------------------------------------------------------------------------|-------------------------------------------------------------------|

### crowsnest.assistant.MARKER *= '.crowsnest-assistant'*

The file, in a session’s working folder, that says the session is an embedded assistant.

### crowsnest.assistant.assistant_marker(cwd)

`{"host", "profile"}` when `cwd` holds the marker, else `None`.

A marker that is not a JSON object still marks the folder (`host` is then `""`):
the file’s presence is the claim, its content only names who made it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)
