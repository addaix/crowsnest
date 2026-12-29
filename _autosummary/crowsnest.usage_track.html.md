# crowsnest.usage_track

The value of a usage week that began again before its time, among readings of the week before.

A provider may reset an account’s week early, with the week’s end unchanged. Sessions that
were idle since then go on rendering what they last heard, so for days the log holds high
readings of the old week between the true low ones, all of one week by their `resets_at`.
The highest reading is then wrong, and so is the last.

The true value climbs slowly and without gaps; an old reading comes back again and again,
in no order. [`climb()`](#crowsnest.usage_track.climb) follows the first and leaves the second (the numbers are
[`Climb`](#crowsnest.usage_track.Climb)’s): a reading is *on the climb* when it is within `step` points of its top,
plus `per_h` for each hour since the climb was last seen, and at most `max_leap` above it.

- A value never seen before is taken at once (nor seen for `forget_h` hours: an idle
  session shows its own again and again).
- One seen before is taken when the readings just before confirm it: `confirm` of them at
  or above it, and more than half.
- Any other reading is a candidate. Candidates take over only as a rising chain spread over
  `lost_min` minutes, and only when the log was quiet that long with the climb unseen since
  (the machine slept while the account was used elsewhere), or when they are values never
  seen before.
- A reading that measured the account (`source: probe`) is the truth, and the climb goes
  on from it.

What it cannot tell apart is an old reading that comes back and a true value that jumped (the
account was used on another machine). While only such readings came since the climb was last
seen, the value is theirs and said to be unsure: too high makes a paced program stop early,
too low makes it spend what is not there. So is one that a chain led to,
until it rises. A chain that was wrong is left again once the climb below it goes on
(`_went_on_below()`).

### Functions

| [`climb`](#crowsnest.usage_track.climb)(rows, \*, start[, before, by])   | The value the week that began at `start`, `(value, time)`, has climbed to by the end of `rows`, its readings in time order (`t` and `pct`, as [`crowsnest.usage.parse_line()`](crowsnest.usage.html.md#crowsnest.usage.parse_line) gives them).   |
|-----------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`climb_began`](#crowsnest.usage_track.climb_began)(rows, said, \*[, by])      | When a week that is `said` to have begun at a time really did: then, or earlier when it was said late.                                                                                                                                                                |

### Classes

| [`Climb`](#crowsnest.usage_track.Climb)([step, per_h, max_leap, rise_per_h, ...])   | How a true value may move; every number is a seam.   |
|----------------------------------------------------------------------------------------------------|------------------------------------------------------|

### *class* crowsnest.usage_track.Climb(step=3.0, per_h=12.0, max_leap=10.0, rise_per_h=20.0, lost_min=30.0, confirm=3, confirm_min=10.0, jitter=10.0, low_gap_min=30.0, forget_h=12.0, restart=2.0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

How a true value may move; every number is a seam.

#### confirm *: [int](https://docs.python.org/3/builtins/functions.html#int)* *= 3*

Readings that confirm a value seen before, or make a chain.

#### confirm_min *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 10.0*

The minutes in which they are looked for.

#### forget_h *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 12.0*

an idle session
shows its own again sooner.

* **Type:**
  Hours after which a value that nobody showed counts as never seen

#### jitter *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 10.0*

sessions of different age.

* **Type:**
  How far the first readings of a week may be apart in value

#### lost_min *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 30.0*

a log quiet this long loses the climb, and a chain has to last as long.

* **Type:**
  Minutes

#### low_gap_min *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 30.0*

an old low comes back hourly.

* **Type:**
  Minutes between two low readings of a new week, at most

#### max_leap *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 10.0*

The most the value moves in one reading, however long the log was quiet.

#### per_h *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 12.0*

Points an hour that are added to `step` while the climb is not seen.

#### restart *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 2.0*

A run of one low value begins a week only at or under this; a higher one has to rise.

#### rise_per_h *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 20.0*

Points an hour above which not even a chain of candidates is believed.

#### step *: [float](https://docs.python.org/3/builtins/functions.html#float)* *= 3.0*

Points between two true readings, minutes apart.

### crowsnest.usage_track.climb(rows, `*`, start, before=(), by=Climb(step=3.0, per_h=12.0, max_leap=10.0, rise_per_h=20.0, lost_min=30.0, confirm=3, confirm_min=10.0, jitter=10.0, low_gap_min=30.0, forget_h=12.0, restart=2.0))

The value the week that began at `start`, `(value, time)`, has climbed to by the
end of `rows`, its readings in time order (`t` and `pct`, as
[`crowsnest.usage.parse_line()`](crowsnest.usage.html.md#crowsnest.usage.parse_line) gives them). `before` are the readings of the week
before: a value among them is none that was never seen. And whether it is sure: it is not
while every reading since the climb was last seen is above it.

```pycon
>>> at = lambda m, pct: {"t": datetime(2026, 1, 1) + timedelta(minutes=m), "pct": pct}
>>> rows = [at(0, 0), at(5, 1), at(6, 84), at(10, 2), at(15, 84), at(20, 3), at(21, 84)]
>>> climb(rows, start=(0, at(0, 0)["t"]), before=[at(-9, 84)])
(3, True)
>>> climb([*rows, *(at(700 + m, 60) for m in range(3))], start=(0, at(0, 0)["t"]))
(60, False)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`float`](https://docs.python.org/3/builtins/functions.html#float), [`bool`](https://docs.python.org/3/builtins/functions.html#bool)]

### crowsnest.usage_track.climb_began(rows, said, `*`, by=Climb(step=3.0, per_h=12.0, max_leap=10.0, rise_per_h=20.0, lost_min=30.0, confirm=3, confirm_min=10.0, jitter=10.0, low_gap_min=30.0, forget_h=12.0, restart=2.0))

When a week that is `said` to have begun at a time really did: then, or earlier when
it was said late. From each reading shortly before, back along readings each a little
below the one after it: a new week steps down to its first low reading, and an old
high does not.

```pycon
>>> at = lambda m, pct: {"t": datetime(2026, 1, 1, 12, m), "pct": pct}
>>> climb_began([at(0, 97), at(5, 0), at(9, 98), at(14, 2)], datetime(2026, 1, 1, 12, 20))
datetime.datetime(2026, 1, 1, 12, 5)
```

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)
