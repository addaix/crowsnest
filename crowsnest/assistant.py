"""Embedded assistants: sessions that are the model behind an application, not work.

A program that embeds an assistant (a chat box on a page, a voice loop) starts Claude Code
sessions that answer one person's questions and never wait on anyone. In the roster they
are noise in the list whose job is to say what needs the owner. The starter marks the
session's working folder with one file, :data:`MARKER`, holding JSON such as
``{"host": "speakingtube", "profile": "desk-assistant"}``; crowsnest reads it here, once,
and every surface takes it from the roster row's ``assistant`` field:

- triage puts the session in its own group, ``assistant``, never in ``needs_you``;
- ``revive`` does not offer to resume one a reboot killed (its host opens its own);
- the transcript is untouched, so tools that read past sessions still see what was asked.

>>> import json, tempfile
>>> from pathlib import Path
>>> d = Path(tempfile.mkdtemp())
>>> assistant_marker(str(d)) is None
True
>>> _ = (d / MARKER).write_text(json.dumps({"host": "speakingtube", "profile": "desk"}))
>>> assistant_marker(str(d))
{'host': 'speakingtube', 'profile': 'desk'}
"""

from __future__ import annotations

import json
from pathlib import Path

#: The file, in a session's working folder, that says the session is an embedded assistant.
MARKER = ".crowsnest-assistant"


def assistant_marker(cwd: str | None) -> dict | None:
    """``{"host", "profile"}`` when ``cwd`` holds the marker, else ``None``.

    A marker that is not a JSON object still marks the folder (``host`` is then ``""``):
    the file's presence is the claim, its content only names who made it.
    """
    if not cwd:
        return None
    path = Path(cwd) / MARKER
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    try:
        # bytes: JSON in any of its encodings; one that is not JSON, or not text at all,
        # still marks the folder
        data = json.loads(raw)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        data = {}
    return {
        "host": str(data.get("host") or ""),
        "profile": str(data.get("profile") or ""),
    }
