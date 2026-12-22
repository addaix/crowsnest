# crowsnest.cloudevent

An event line as a CloudEvent, and back (#180).

The event log’s lines are flat JSON objects ([`crowsnest.eventlog`](crowsnest.eventlog.html.md#module-crowsnest.eventlog)). With
`[event_log] cloudevents = true` [`crowsnest.hook.append_event()`](crowsnest.hook.html.md#crowsnest.hook.append_event) writes each one in the
[CloudEvents 1.0](https://github.com/cloudevents/spec) JSON form instead, the same envelope
equerry’s log has: `specversion`, `id`, `source`, `type`, `subject`, `time`,
`datacontenttype` and `data`. `id` is unique per line and `source` names the machine,
so logs gathered from several machines are deduplicated on `(source, id)`.

**Readers take both.** [`unwrap()`](#crowsnest.cloudevent.unwrap) turns an envelope into the flat record everything here
reads, and passes any other line through, so one file may hold both and every older line
stays readable. The switch is off by default because a *running* reader of an older version
(a `crowsnest watch`, or a program that imports [`crowsnest.watch`](crowsnest.watch.html.md#module-crowsnest.watch)) does not know the
envelope: restart those first.

```pycon
>>> flat = {'event': 'stop', 'at': '2026-02-01T10:00:00+00:00', 'session_id': 's1', 'detail': 'done'}
>>> event = wrap(flat, id='e1', machine='m1')
>>> event['type'], event['source'], event['subject'], event['data']
('crowsnest.stop', '/crowsnest/m1', 's1', {'session_id': 's1', 'detail': 'done'})
>>> unwrap(event) == {**flat, 'id': 'e1', 'origin': '/crowsnest/m1'}
True
>>> unwrap(flat) == flat
True
```

### Functions

| [`unwrap`](#crowsnest.cloudevent.unwrap)(line)                    | The flat record a log line stands for: a CloudEvent's data with `event`, `at`, `id` and `origin` (its `source`: a flat record has a `source` of its own); any other line as it is.   |
|----------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`wrap`](#crowsnest.cloudevent.wrap)(record, \*[, id, machine]) | `record` as a CloudEvent: its `event` is the type, its `at` the time, its session (else its name) the subject, and everything else the data.                                         |

### crowsnest.cloudevent.unwrap(line)

The flat record a log line stands for: a CloudEvent’s data with `event`, `at`,
`id` and `origin` (its `source`: a flat record has a `source` of its own); any
other line as it is.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.cloudevent.wrap(record, `*`, id='', machine='')

`record` as a CloudEvent: its `event` is the type, its `at` the time, its
session (else its name) the subject, and everything else the data.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]
