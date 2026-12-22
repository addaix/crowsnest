"""An event line as a CloudEvent, and back (#180).

The event log's lines are flat JSON objects (:mod:`crowsnest.eventlog`). With
``[event_log] cloudevents = true`` :func:`crowsnest.hook.append_event` writes each one in the
`CloudEvents 1.0 <https://github.com/cloudevents/spec>`_ JSON form instead, the same envelope
equerry's log has: ``specversion``, ``id``, ``source``, ``type``, ``subject``, ``time``,
``datacontenttype`` and ``data``. ``id`` is unique per line and ``source`` names the machine,
so logs gathered from several machines are deduplicated on ``(source, id)``.

**Readers take both.** :func:`unwrap` turns an envelope into the flat record everything here
reads, and passes any other line through, so one file may hold both and every older line
stays readable. The switch is off by default because a *running* reader of an older version
(a ``crowsnest watch``, or a program that imports :mod:`crowsnest.watch`) does not know the
envelope: restart those first.

>>> flat = {'event': 'stop', 'at': '2026-02-01T10:00:00+00:00', 'session_id': 's1', 'detail': 'done'}
>>> event = wrap(flat, id='e1', machine='m1')
>>> event['type'], event['source'], event['subject'], event['data']
('crowsnest.stop', '/crowsnest/m1', 's1', {'session_id': 's1', 'detail': 'done'})
>>> unwrap(event) == {**flat, 'id': 'e1', 'origin': '/crowsnest/m1'}
True
>>> unwrap(flat) == flat
True
"""

from __future__ import annotations

import os
import socket
import uuid
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

__all__ = ["SPECVERSION", "unwrap", "wrap"]

SPECVERSION = "1.0"

#: What every ``type`` starts with; the rest is the flat line's ``event``.
TYPE_PREFIX = "crowsnest."


def _machine() -> str:
    """This machine's short name, ``$CROWSNEST_MACHINE`` first (as its ledger mirror's is)."""
    return os.environ.get("CROWSNEST_MACHINE") or socket.gethostname().split(".")[0]


def wrap(record: Mapping, *, id: str = "", machine: str = "") -> dict[str, Any]:
    """``record`` as a CloudEvent: its ``event`` is the type, its ``at`` the time, its
    session (else its name) the subject, and everything else the data."""
    data = {k: v for k, v in record.items() if k not in ("event", "at")}
    event = {
        "specversion": SPECVERSION,
        "id": id or uuid.uuid4().hex,
        "source": f"/crowsnest/{quote(machine or _machine(), safe='')}",
        "type": f"{TYPE_PREFIX}{record.get('event') or 'unknown'}",
        "time": record.get("at"),
        "datacontenttype": "application/json",
        "data": data,
    }
    if subject := str(record.get("session_id") or record.get("name") or ""):
        event["subject"] = subject
    return event


def unwrap(line: dict) -> dict:
    """The flat record a log line stands for: a CloudEvent's data with ``event``, ``at``,
    ``id`` and ``origin`` (its ``source``: a flat record has a ``source`` of its own); any
    other line as it is."""
    data = line.get("data")
    if "specversion" not in line or not isinstance(data, dict):
        return line
    return {
        **data,
        "event": str(line.get("type") or "").removeprefix(TYPE_PREFIX),
        "at": line.get("time") or "",
        "origin": line.get("source") or "",
        **({"id": line["id"]} if line.get("id") else {}),
    }
