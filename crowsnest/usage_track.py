"""The value of a usage week that began again before its time, among readings of the week before.

A provider may reset an account's week early, with the week's end unchanged. Sessions that
were idle since then go on rendering what they last heard, so for days the log holds high
readings of the old week between the true low ones, all of one week by their ``resets_at``.
The highest reading is then wrong, and so is the last.

The true value climbs slowly and without gaps; an old reading comes back again and again,
in no order. :func:`climb` follows the first and leaves the second (the numbers are
:class:`Climb`'s): a reading is *on the climb* when it is within ``step`` points of its top,
plus ``per_h`` for each hour since the climb was last seen, and at most ``max_leap`` above it.

- A value never seen before is taken at once.
- One seen before is taken when the readings just before confirm it: ``confirm`` of them at
  or above it, and more than half.
- Any other reading is a candidate. Candidates take over only as a rising chain spread over
  ``lost_min`` minutes, and only when the log was quiet that long with the climb unseen since
  (the machine slept while the account was used elsewhere), or when they are values never
  seen before.

What it cannot tell apart is a true value that climbs faster than ``step`` a line through
values that old readings keep showing: it then reads late.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

__all__ = ["DFLT_CLIMB", "Climb", "climb", "climb_began"]

#: How many readings back :func:`climb` looks for those that confirm one.
_LOOK_BACK = 500


@dataclass(frozen=True)
class Climb:
    """How a true value may move; every number is a seam."""

    #: Points between two true readings, minutes apart.
    step: float = 3.0
    #: Points an hour that are added to ``step`` while the climb is not seen.
    per_h: float = 12.0
    #: The most the value moves in one reading, however long the log was quiet.
    max_leap: float = 10.0
    #: Points an hour above which not even a chain of candidates is believed.
    rise_per_h: float = 20.0
    #: Minutes: a log quiet this long loses the climb, and a chain has to last as long.
    lost_min: float = 30.0
    #: Readings that confirm a value seen before, or make a chain.
    confirm: int = 3
    #: The minutes in which they are looked for.
    confirm_min: float = 10.0
    #: How far the first readings of a week may be apart in value: sessions of different age.
    jitter: float = 10.0
    #: Minutes between two low readings of a new week, at most: an old low comes back hourly.
    low_gap_min: float = 30.0


DFLT_CLIMB = Climb()


def _hours(later: datetime, earlier: datetime) -> float:
    return max(0.0, (later - earlier).total_seconds() / 3600)


def _top_of_a_chain(found: Sequence[tuple], cap: float, by: Climb) -> float | None:
    """The top of the lowest rising chain in ``found``, ``(time, value)`` in time order, if
    it is long enough; a higher chain waits behind it."""

    def chain(start: int) -> list[tuple]:
        out = [found[start]]
        for t, value in found[start + 1 :]:
            before, low = out[-1]
            if low <= value <= min(low + by.step + by.per_h * _hours(t, before), cap):
                out.append((t, value))
        return out

    chains = [chain(i) for i, (_, value) in enumerate(found) if value <= cap]
    chains = [c for c in chains if len(c) >= by.confirm and c[-1][1] > c[0][1]]
    if not chains:
        return None
    lowest = min(chains, key=lambda c: c[0][1])
    lasted = lowest[-1][0] - lowest[0][0]
    return lowest[-1][1] if lasted >= timedelta(minutes=by.lost_min) else None


def _confirmed(
    past: Sequence[tuple], now: datetime, level: float, bound: float, by: Climb
) -> float | None:
    """The highest value up to ``step`` above ``level`` that the latest readings near the
    climb confirm. A sparse log is read back for as many as could."""
    near: list[float] = []
    for t, value in reversed(past[-_LOOK_BACK:]):
        recent = now - t <= timedelta(minutes=by.confirm_min)
        if not recent and len(near) >= 2 * by.confirm - 1:
            break
        if level - by.step <= value <= bound:
            near.append(value)
    for value in sorted({v for v in near if level < v <= level + by.step}, reverse=True):
        above = sum(v >= value for v in near)
        if above >= by.confirm and 2 * above > len(near):
            return value
    return None


def climb(
    rows: Iterable[dict],
    *,
    start: tuple[float, datetime],
    before: Iterable[dict] = (),
    by: Climb = DFLT_CLIMB,
) -> float:
    """The value the week that began at ``start``, ``(value, time)``, has climbed to by the
    end of ``rows``, its readings in time order (``t`` and ``pct``, as
    :func:`crowsnest.usage.parse_line` gives them). ``before`` are the readings of the week
    before: a value among them is none that was never seen.

    >>> at = lambda m, pct: {"t": datetime(2026, 1, 1) + timedelta(minutes=m), "pct": pct}
    >>> rows = [at(0, 0), at(5, 1), at(6, 84), at(10, 2), at(15, 84), at(20, 3), at(21, 84)]
    >>> climb(rows, start=(0, at(0, 0)["t"]), before=[at(-9, 84)])
    3
    """
    first, began = start
    level, seen_at, rose_at = first, began, began
    before = list(before)
    known = {row["pct"] for row in before}
    last = max((row["t"] for row in before if row["t"] <= began), default=began)
    quiet = False
    unseen: list[tuple] = []  # candidates since the log was quiet
    fresh: list[tuple] = []  # candidates never seen before
    past: list[tuple] = []
    for row in rows:
        value, now = row["pct"], row["t"]
        past.append((now, value))
        quiet = quiet or now - last >= timedelta(minutes=by.lost_min)
        last = now
        new = value not in known
        known.add(value)
        starting = level <= first + by.jitter
        reach = min(by.step + by.per_h * _hours(now, seen_at), by.max_leap)
        near = value <= level + reach or (starting and value <= first + by.jitter)
        if near and (new or value <= level + by.step):
            if new:
                up = value
            else:
                up = (
                    _confirmed(past, now, level, level + reach, by)
                    if value > level
                    else None
                )
            if value <= level or up is not None:
                if value >= level - (by.jitter if starting else by.step):
                    seen_at, unseen, quiet = now, [], False
                if up is not None and up > level:
                    level, rose_at = up, now
                continue
        if quiet:
            unseen.append((now, value))
        if new:
            fresh.append((now, value))
        cap = level + by.step + by.rise_per_h * _hours(now, rose_at)
        tops = [_top_of_a_chain(unseen, cap, by) if quiet else None]
        tops.append(_top_of_a_chain(fresh, cap, by))
        top = max((t for t in tops if t is not None), default=level)
        if top > level:
            level, seen_at, rose_at, unseen, quiet = top, now, now, [], False
            fresh = [c for c in fresh if c[1] > level]
    return level


def climb_began(
    rows: Iterable[dict], said: datetime, *, by: Climb = DFLT_CLIMB
) -> datetime:
    """When a week that is ``said`` to have begun at a time really did: then, or earlier when
    it was said late. From each reading shortly before, back along readings each a little
    below the one after it: a new week steps down to its first low reading, and an old
    high does not.

    >>> at = lambda m, pct: {"t": datetime(2026, 1, 1, 12, m), "pct": pct}
    >>> climb_began([at(0, 97), at(5, 0), at(9, 98), at(14, 2)], datetime(2026, 1, 1, 12, 20))
    datetime.datetime(2026, 1, 1, 12, 5)
    """
    gap = timedelta(minutes=by.low_gap_min)
    earlier = sorted((r for r in rows if r["t"] < said), key=lambda r: r["t"])
    began = said
    for i in range(len(earlier) - 1, -1, -1):
        value, at = earlier[i]["pct"], earlier[i]["t"]
        if said - at > gap:
            break
        low = at if value <= by.jitter else None
        for row in reversed(earlier[:i]):
            if at - row["t"] > gap:
                break
            if value - by.jitter <= row["pct"] <= value:
                value, at = row["pct"], row["t"]
                low = at if value <= by.jitter else low
        if low is not None:
            began = min(began, low)
    return began
