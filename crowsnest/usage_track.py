"""The value of a usage week that began again before its time, among readings of the week before.

A provider may reset an account's week early, with the week's end unchanged. Sessions that
were idle since then go on rendering what they last heard, so for days the log holds high
readings of the old week between the true low ones, all of one week by their ``resets_at``.
The highest reading is then wrong, and so is the last.

The true value climbs slowly and without gaps; an old reading comes back again and again,
in no order. :func:`climb` follows the first and leaves the second (the numbers are
:class:`Climb`'s): a reading is *on the climb* when it is within ``step`` points of its top,
plus ``per_h`` for each hour since the climb was last seen, and at most ``max_leap`` above it.

- A value never seen before is taken at once (nor seen for ``forget_h`` hours: an idle
  session shows its own again and again).
- One seen before is taken when the readings just before confirm it: ``confirm`` of them at
  or above it, and more than half.
- Any other reading is a candidate. Candidates take over only as a rising chain spread over
  ``lost_min`` minutes, and only when the log was quiet that long with the climb unseen since
  (the machine slept while the account was used elsewhere), or when they are values never
  seen before.

- A reading that measured the account (``source: probe``) is the truth, and the climb goes
  on from it.

What it cannot tell apart is an old reading that comes back and a true value that jumped (the
account was used on another machine). While only such readings came since the climb was last
seen, the value is theirs and said to be unsure: too high makes a paced program stop early,
too low makes it spend what is not there. So is one that a chain led to,
until it rises. A chain that was wrong is left again once the climb below it goes on
(:func:`_went_on_below`).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise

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
    #: Hours after which a value that nobody showed counts as never seen: an idle session
    #: shows its own again sooner.
    forget_h: float = 12.0
    #: A run of one low value begins a week only at or under this; a higher one has to rise.
    restart: float = 2.0


DFLT_CLIMB = Climb()


def _hours(later: datetime, earlier: datetime) -> float:
    return max(0.0, (later - earlier).total_seconds() / 3600)


class _Chains:
    """The rising chains among candidates, each as its first and last reading and its length.
    Of those that end alike only the one that starts lowest is kept: all go on alike."""

    def __init__(self, by: Climb):
        self.by, self.at = (
            by,
            {},
        )  # {(last value, last time): (first value, first time, n)}

    def add(self, now: datetime, value: float, cap: float) -> None:
        """One more candidate; one above ``cap`` is in no chain."""
        if value > cap:
            return
        begins = (value, now, 0)
        for (last, t), (first, since, n) in list(self.at.items()):
            if last <= value <= last + self.by.step + self.by.per_h * _hours(now, t):
                begins = min(begins, (first, since, n))
                del self.at[last, t]
        first, since, n = begins
        self.at[value, now] = (first, since, n + 1)

    def top(self) -> float | None:
        """The top of the lowest chain that is long enough and rose, if it lasted; a higher
        one waits behind it."""
        long = [
            (first, since, last, t)
            for (last, t), (first, since, n) in self.at.items()
            if n >= self.by.confirm and last > first
        ]
        if not long:
            return None
        _, since, last, t = min(long)
        return last if t - since >= timedelta(minutes=self.by.lost_min) else None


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
) -> tuple[float, bool]:
    """The value the week that began at ``start``, ``(value, time)``, has climbed to by the
    end of ``rows``, its readings in time order (``t`` and ``pct``, as
    :func:`crowsnest.usage.parse_line` gives them). ``before`` are the readings of the week
    before: a value among them is none that was never seen. And whether it is sure: it is not
    while every reading since the climb was last seen is above it.

    >>> at = lambda m, pct: {"t": datetime(2026, 1, 1) + timedelta(minutes=m), "pct": pct}
    >>> rows = [at(0, 0), at(5, 1), at(6, 84), at(10, 2), at(15, 84), at(20, 3), at(21, 84)]
    >>> climb(rows, start=(0, at(0, 0)["t"]), before=[at(-9, 84)])
    (3, True)
    >>> climb([*rows, *(at(700 + m, 60) for m in range(3))], start=(0, at(0, 0)["t"]))
    (60, False)
    """
    rows = list(rows)
    first, began = start
    risen = True  # to a value never seen before, since the last jump
    level, seen_at, rose_at = first, began, began
    before = list(before)
    known = {row["pct"]: row["t"] for row in before}  # when each value was last seen
    last = max((row["t"] for row in before if row["t"] <= began), default=began)
    quiet = False
    unseen = _Chains(by)  # candidates since the log was quiet
    fresh = _Chains(by)  # candidates never seen before
    stale = {row["pct"] for row in before}  # values that are known to be old readings
    beside: set[float] = set()  # those that came between two readings on the climb
    since: list[float] = []  # candidates since the climb was last seen
    past: list[tuple] = []
    jump = None  # the last chain that was believed: its row, and the climb before it
    for at, row in enumerate(rows):
        value, now = row["pct"], row["t"]
        past.append((now, value))
        if now - last >= timedelta(minutes=by.lost_min):
            if not quiet:
                stale -= {row["pct"] for row in before} - beside
            quiet = True
        last = now
        new = value not in known or _hours(now, known[value]) > by.forget_h
        known[value] = now
        if row.get("source") == "probe":
            level, seen_at, rose_at, quiet, since = value, now, now, False, []
            jump, risen = None, True
            unseen, fresh = _Chains(by), _Chains(by)
            continue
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
                    seen_at, unseen, quiet = now, _Chains(by), False
                    beside.update(since)
                    stale.update(since)
                    since = []
                if up is not None and up > level:
                    level, rose_at = up, now
                    risen = risen or new
                continue
        cap = level + by.step + by.rise_per_h * _hours(now, rose_at)
        if quiet:
            unseen.add(now, value, cap)
        if new:
            fresh.add(now, value, cap)
        tops = [unseen.top() if quiet else None, fresh.top()]
        top = max((t for t in tops if t is not None), default=level)
        if top > level:
            jump, risen = (at, top, level, seen_at), False
            level, seen_at, rose_at, quiet, since = top, now, now, False, []
            unseen, fresh = _Chains(by), _Chains(by)
        elif value > level and value not in stale:
            since.append(value)
    if jump and not risen:
        at, top, *below = jump
        if _went_on_below(rows[at:], below[0], top, [*before, *rows[: at + 1]], by):
            return climb(
                rows[at + 1 :],
                start=tuple(below),
                before=[*before, *rows[: at + 1]],
                by=by,
            )
    if len(since) >= by.confirm:
        rose = all(a <= b for a, b in pairwise(since))
        return since[-1] if rose else sorted(since)[len(since) // 2], False
    lost = last - seen_at >= timedelta(minutes=by.lost_min)
    return level, risen and not (lost and past[-1][1] > level)


def _went_on_below(
    rows: Sequence[dict], level: float, top: float, before: Iterable[dict], by: Climb
) -> bool:
    """Did a climb at ``level`` go on after the jump to ``top`` at the first of ``rows``:
    ``by.confirm`` values never seen before and under ``top``, each a little above the last?"""
    known, rises = {row["pct"] for row in before}, 0
    seen_at = rows[0]["t"]
    for row in rows[1:]:
        value, now = row["pct"], row["t"]
        reach = by.max_leap + by.per_h * _hours(now, seen_at)
        if value not in known and level < value <= min(level + reach, top):
            level, seen_at, rises = value, now, rises + 1
        known.add(value)
    return rises >= by.confirm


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
