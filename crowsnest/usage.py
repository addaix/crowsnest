"""Read the weekly usage a token burn paces on, from the status-line log (#207).

A status-line script appends one JSON line to ``<usage_dir>/<profile>.jsonl`` whenever the
reading changes, and keeps the latest in ``<profile>.json``::

    {"t": "2026-11-22 08:44:12", "rate_limits": {"seven_day": {"used_percentage": 25, "resets_at": 1795478400}}}

``t`` is local time, ``resets_at`` epoch seconds. The profile names an *account*, not a
machine. Only ``seven_day`` has ever been logged; ``five_hour`` is reported when present,
and said to be absent when not. ``crowsnest usage --snippet`` prints the logger.

Two traps the reader handles, both seen in past burns:

- **Flapping.** Sessions render the status line from payloads of different ages, so the
  raw log interleaves stale readings, up to ~18 points low. The current value is the max
  over the recent lines of the current week (the newest ``resets_at``), never the last
  line alone.
- **Off-cycle reset.** A reading fell from 96 to 0 with ``resets_at`` unchanged, and stale
  highs may keep interleaving for days. The value of the new week is then the top of its slow
  climb, never the highest reading (:mod:`crowsnest.usage_track`). A run of ``reset_confirm``
  readings at least ``reset_drop`` points below the max, *after* it, is taken as such a reset,
  and ``reset_suspected`` is set. Once the climb is within ``reset_drop`` of the old max
  nothing in the log tells the two apart, so a reset can be declared: ``<profile>.reset.json``
  beside the log, ``{"reset_at": "2026-12-05 14:50"}`` in local time. The week is then read
  from there on, is not ``reset_suspected``, and the file counts for nothing once that week
  has ended.

The log only advances while a session of that profile renders its status line, so a stale
file looks like a flat curve: :attr:`Reading.age_min` says how old the newest line is.

A headless run carries the number too (#350): ``probe`` runs a no-tools ``claude -p`` call
and reads the ``rate_limit_event`` of its stream, so an unattended night need not wait for a
status line to render. The reading is appended to the log in the log's own form, so
``read_usage``, ``pace`` and a burn see it like any other line.

Seams (keyword arguments): ``usage_dir`` (default ``$CLAUDE_USAGE_DIR`` or
``~/.local/state/claude-usage``), ``window``, ``max_age_h``, ``reset_drop``,
``reset_floor``, ``reset_confirm``, ``now``; for ``probe``: ``runner`` (``(argv, env) -> stdout``, default
a subprocess), ``model``, ``binary``, ``timeout``.
"""

# The log's ``t`` is the status line's local wall-clock time and the reader compares it with
# local time: naive datetimes are the log's own convention, not an oversight.

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from itertools import takewhile
from pathlib import Path

from crowsnest.usage_track import DFLT_CLIMB, Climb, climb, climb_began

#: The folder the logger writes, when ``$CLAUDE_USAGE_DIR`` does not say another.
DFLT_USAGE_DIR = "~/.local/state/claude-usage"

#: How many of the log's last lines a reading looks at, within :data:`DFLT_MAX_AGE_H`: a few
#: true readings may stand among many stale ones.
DFLT_WINDOW = 1000

#: How long the week is that ends at ``resets_at``.
WEEK = timedelta(days=7)

#: How much older than the newest line a line may be and still count, in hours.
DFLT_MAX_AGE_H = 6.0

#: A reading this many points under the max (and after it) is a candidate for a reset.
DFLT_RESET_DROP = 30.0

#: A reset restarts the week near zero: the first low reading of a run has to be at or
#: under this to count as one. Mid readings (52 among 82s) are another account's lines
#: or stale payloads, not a reset.
DFLT_RESET_FLOOR = 20.0

#: How many such readings confirm an off-cycle reset.
DFLT_RESET_CONFIRM = 3

#: The status-line block that writes the log. ``jq`` reads the payload on stdin (the
#: status-line script's own input) and ``PROFILE`` names the account.
LOGGER_SNIPPET = """\
# crowsnest usage logger: add to your status-line script, where $input is its JSON payload
# and PROFILE names the account this status line runs under (an account, not a machine).
PROFILE="${CLAUDE_PROFILE:-main}"
# the config dir this status line really runs under, recorded per line (#490): a reader
# drops lines whose home is not the profile's, so a wrong label cannot mix accounts
HOME_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
USAGE_DIR="${CLAUDE_USAGE_DIR:-$HOME/.local/state/claude-usage}"
limits=$(printf '%s' "$input" | jq -c '.rate_limits // empty')
if [ -n "$limits" ]; then
  mkdir -p "$USAGE_DIR"
  line=$(jq -nc --arg t "$(date '+%Y-%m-%d %H:%M:%S')" --arg h "$HOME_DIR" --argjson r "$limits" '{t:$t, home:$h, rate_limits:$r}')
  if [ "$line" != "$(cat "$USAGE_DIR/$PROFILE.json" 2>/dev/null)" ]; then
    printf '%s\\n' "$line" > "$USAGE_DIR/$PROFILE.json"
    printf '%s\\n' "$line" >> "$USAGE_DIR/$PROFILE.jsonl"
  fi
fi
"""


def usage_dir(path: str | Path | None = None) -> Path:
    """Where the logs are: ``path``, else ``$CLAUDE_USAGE_DIR``, else :data:`DFLT_USAGE_DIR`."""
    return Path(path or os.environ.get("CLAUDE_USAGE_DIR") or DFLT_USAGE_DIR).expanduser()


@dataclass(frozen=True)
class Reading:
    """The current weekly usage of one account, with how fresh and how trustworthy it is."""

    profile: str
    pct: float
    resets_at: datetime | None  # local time
    t: datetime | None  # local time of the newest line read
    age_min: float | None  # minutes since that line
    reset_suspected: bool = False
    five_hour: float | None = None
    lines: int = 0
    source: str = "status_line"  # or "probe" (#350)

    def hours_to_reset(self, *, now: datetime | None = None) -> float | None:
        """Hours from ``now`` (default: now) to the weekly reset, ``None`` when unknown."""
        if self.resets_at is None:
            return None
        return round(
            ((self.resets_at - (now or datetime.now())).total_seconds()) / 3600, 2
        )

    def headroom_per_day(self, *, now: datetime | None = None) -> float | None:
        """Points left under 100 per remaining day: the account with more takes the work (#298).

        ``None`` when the reset time is unknown, or past: the reading is then of the week
        before, and says nothing of this one. A reset under an hour away counts as an hour.
        """
        hours = self.hours_to_reset(now=now)
        if hours is None or hours <= 0:
            return None
        return round((100 - self.pct) / (max(hours, 1.0) / 24), 1)

    def to_dict(self, *, now: datetime | None = None) -> dict:
        """The window as JSON-ready data: times as ``YYYY-MM-DD HH:MM`` text, with ``hours_to_reset`` and ``headroom_per_day`` as of ``now``."""
        d = asdict(self)
        for k in ("resets_at", "t"):
            d[k] = d[k].strftime("%Y-%m-%d %H:%M") if d[k] else None
        d["hours_to_reset"] = self.hours_to_reset(now=now)
        d["headroom_per_day"] = self.headroom_per_day(now=now)
        return d

    def line(self, *, now: datetime | None = None) -> str:
        """The one-line form (:func:`format_line`)."""
        return format_line(self.to_dict(now=now))


def format_line(d: dict) -> str:
    """``tw  seven_day=63%  five_hour=absent  resets_at=2026-11-24 09:00 (61h)  reading 4m old``.

    From a reading's :meth:`Reading.to_dict`, so a JSON-able result prints the same way.

    >>> format_line({'profile': 'tw', 'pct': 63.0, 'five_hour': None, 'resets_at': '2026-11-24 09:00',
    ...              'hours_to_reset': 61.0, 'age_min': 4.0, 'reset_suspected': False})
    'tw  seven_day=63%  five_hour=absent  resets_at=2026-11-24 09:00 (61h)  reading 4m old'
    """
    hours = d.get("hours_to_reset")
    reset = (
        f"resets_at={d['resets_at']} ({hours:g}h)"
        if d.get("resets_at") and hours is not None
        else "resets_at=unknown"
    )
    five = "absent" if d.get("five_hour") is None else f"{d['five_hour']:g}%"
    age = "" if d.get("age_min") is None else f"  reading {_span(d['age_min'])} old"
    flag = (
        "  RESET SUSPECTED (the reading fell with the reset time unchanged)"
        if d.get("reset_suspected")
        else ""
    )
    if hours is not None and hours <= 0:
        flag += "  OUT OF DATE (this reading is of the week before)"
    return (
        f"{d['profile']}  seven_day={d['pct']:g}%  five_hour={five}  {reset}{age}{flag}"
    )


def _span(minutes: float) -> str:
    return f"{minutes:g}m" if minutes < 120 else f"{minutes / 60:.1f}h"


def parse_line(line: str) -> dict | None:
    """One log line as ``dict(t, pct, resets_at, five_hour)``, or ``None`` when it holds no weekly reading.

    >>> parse_line('{"t": "2026-11-22 08:44:12", "rate_limits": {"seven_day": {"used_percentage": 25, "resets_at": 5}}}')['pct']
    25.0
    >>> parse_line('not json') is None
    True
    """
    try:
        j = json.loads(line)
        week = j["rate_limits"]["seven_day"]
        pct = float(week["used_percentage"])
    except (ValueError, KeyError, TypeError):
        return None
    five = (j["rate_limits"].get("five_hour") or {}).get("used_percentage")
    try:
        t = datetime.strptime(j.get("t", ""), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        t = None
    home = j.get("home")
    return {
        "t": t,
        "pct": pct,
        "resets_at": week.get("resets_at"),
        "five_hour": five,
        "home": home if isinstance(home, str) and home else None,
        "source": j.get("source"),
    }


def _same_home(a: str | Path, b: str | Path) -> bool:
    """Whether two config dirs are the same folder (``~`` and links resolved)."""
    try:
        return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
    except OSError:
        return str(a) == str(b)


def _profile_home(profile: str, config: str | Path | None) -> Path | None:
    """The config dir the profile name means on this machine, ``None`` when it is unknown
    (then no line is dropped: nothing says which account the name is)."""
    try:
        from crowsnest.account import profile_home

        return profile_home(profile, config=config)
    except Exception:  # noqa: BLE001 -- an unknown name or unreadable config drops nothing
        return None


def current(
    rows: Iterable[dict],
    *,
    reset_drop: float = DFLT_RESET_DROP,
    reset_floor: float = DFLT_RESET_FLOOR,
    reset_confirm: int = DFLT_RESET_CONFIRM,
    stale_margin: float = 3,
    reset_at: datetime | None = None,
    by: Climb = DFLT_CLIMB,
) -> tuple[float, bool, int | None]:
    """``(pct, reset_suspected, resets_at)`` from parsed rows, oldest first (see the module docstring).

    Within the current week the truth only climbs, and stale lines read low, so the value
    is the max. After an off-cycle reset it is what the new week has climbed to
    (:func:`crowsnest.usage_track.climb`). That reset is ``reset_at`` where it was declared
    and falls in the current week; else it is a run of ``reset_confirm`` readings
    ``reset_drop`` below the max that come *after* it (low lines before the max are just the
    climb), of values that were no stale dip before it, the first of which is at or under
    ``reset_floor``: a week restarts near zero, so a run of mid readings is another account's
    lines or stale payloads, not a reset; and the run does not fall back by more than half of
    ``reset_floor``, as a new week only climbs. Where the readings have no times the value is
    the max of the later ones that are not old-week stale highs (within ``stale_margin`` of
    the old max); erring high only makes a guard stop early.

    >>> rows = [dict(pct=p, resets_at=9, t=None, five_hour=None) for p in (40, 36, 41, 39)]
    >>> current(rows)
    (41, False, 9)
    """
    rows = list(rows)
    if not rows:
        raise ValueError("no readings")
    stamps = [r["resets_at"] for r in rows if r["resets_at"] is not None]
    week = max(stamps) if stamps else None
    rows = [r for r in rows if r["resets_at"] == week] or rows
    jitter = max(stale_margin, min(reset_floor, DFLT_RESET_FLOOR) / 2)
    by = replace(by, confirm=reset_confirm, jitter=jitter)
    rows = _all_timed(rows)
    timed = rows[0]["t"] is not None

    def climbed(began: datetime, first: float) -> tuple[float, bool]:
        since = [r for r in rows if r["t"] >= began]
        before = [r for r in rows if r["t"] < began]
        return climb(since, start=(first, began), before=before, by=by)

    if timed and reset_at is not None and _in_week(reset_at, week):
        pct, sure = climbed(climb_began(rows, reset_at, by=by), 0.0)
        return pct, not sure, week
    pcts = [r["pct"] for r in rows]
    top = max(pcts)
    after = rows[pcts.index(top) + 1 :]
    low = [r for r in after if r["pct"] <= top - reset_drop]
    if not _is_a_new_week(low, _dips(pcts[: pcts.index(top)], by.step), reset_floor, by):
        return top, False, week
    if _is_over(after, low, top, by):
        return top, False, week
    if not timed:
        later = after[after.index(low[0]) :]
        return max(r["pct"] for r in later if r["pct"] < top - stale_margin), True, week
    first = _first_of_a_run(low, after, by)
    if first is None:
        return top, False, week
    return climbed(first["t"], first["pct"])[0], True, week


def _all_timed(rows: list[dict]) -> list[dict]:
    """``rows`` with the time of the reading before, or after, where one has none of its
    own; as they are where none has.

    >>> [r["t"] for r in _all_timed([{"t": t} for t in (None, 1, None, 2)])]
    [1, 1, 1, 2]
    """
    at = next((r["t"] for r in rows if r["t"] is not None), None)
    out = []
    for row in rows:
        at = row["t"] if row["t"] is not None else at
        out.append(row if row["t"] is not None else {**row, "t": at})
    return out


def _in_week(reset_at: datetime, week: int | None) -> bool:
    """Is ``reset_at`` in the week that ends at ``week``, epoch seconds?"""
    end = datetime.now() if week is None else datetime.fromtimestamp(week)
    return end - WEEK < reset_at < end


def _dips(pcts: Iterable[float], step: float) -> set[float]:
    """The values that showed well below the highest reading before them: stale payloads'.

    >>> _dips([40, 41, 14, 42, 40], 3)
    {14}
    """
    out, top = set(), float("-inf")
    for pct in pcts:
        top = max(top, pct)
        if pct < top - step:
            out.add(pct)
    return out


def _is_a_new_week(low: list[dict], stale: set[float], floor: float, by: Climb) -> bool:
    """Are the readings ``low``, far below an earlier max, those of a week that restarted?"""
    if sum(r["pct"] not in stale for r in low) < by.confirm or low[0]["pct"] > floor:
        return False
    top = low[0]["pct"]
    for row in low:
        if row["pct"] < top - by.jitter:
            return False
        top = max(top, row["pct"])
    return True


def _is_over(after: list[dict], low: list[dict], top: float, by: Climb) -> bool:
    """Was it no new week after all: readings at the old ``top`` alone, for longer than the
    log may be quiet, since the last ``low`` one?"""
    lows = {id(row) for row in low}
    late = list(takewhile(lambda row: id(row) not in lows, reversed(after)))
    return (
        len(late) > 2 * by.confirm
        and all(row["pct"] >= top - by.step for row in late)
        and (
            late[0]["t"] is None
            or late[0]["t"] - late[-1]["t"] >= timedelta(minutes=by.lost_min)
        )
    )


def _first_of_a_run(low: list[dict], after: list[dict], by: Climb) -> dict | None:
    """The first of ``by.confirm`` readings of ``low`` that follow each other closely among
    the readings ``after`` the max: an old low that comes back about hourly between others
    begins no week (``None``), nor does one session that shows one old value again."""
    gap = timedelta(minutes=by.low_gap_min)
    lows = {id(r) for r in low}
    run: list[dict] = []
    between = 0
    for row in after:
        if id(row) not in lows:
            between += 1
            continue
        if run and row["t"] - run[-1]["t"] > gap and between >= by.confirm:
            run = []
        run.append(row)
        between = 0
        rises = run[0]["pct"] <= by.restart or run[-1]["pct"] > run[0]["pct"]
        if len(run) >= by.confirm and rises:
            return run[0]
    return None


def declared_reset(
    profile: str, *, usage_dir_: str | Path | None = None
) -> datetime | None:
    """The off-cycle reset declared for ``profile`` (see the module docstring), ``None``
    where there is none or it cannot be read."""
    path = usage_dir(usage_dir_) / f"{profile}.reset.json"
    try:
        said = json.loads(path.read_text(encoding="utf-8"))["reset_at"]
        return datetime.strptime(said, "%Y-%m-%d %H:%M")
    except (OSError, ValueError, KeyError, TypeError):
        return None


def profiles(*, usage_dir_: str | Path | None = None) -> list[str]:
    """The accounts this machine logs usage for."""
    folder = usage_dir(usage_dir_)
    return sorted(p.stem for p in folder.glob("*.jsonl")) if folder.exists() else []


def default_profile(
    *,
    usage_dir_: str | Path | None = None,
    config: str | Path | None = None,
    strict: bool = False,
) -> str:
    """The current account's profile: ``$CLAUDE_PROFILE``, else the ``[[homes]]`` name of the
    running home, else the only log there is. ``ValueError`` names the choices when none fits.

    ``strict`` leaves out the last step, the guess: a probe measures the account this
    process runs as, so it may only take the name the process itself states (#396).
    """
    named = os.environ.get("CLAUDE_PROFILE")
    if named:
        return named
    try:
        from crowsnest.config import configured_homes
        from crowsnest.registry import DFLT_HOME, HOME_ENV_VAR

        here = Path(os.environ.get(HOME_ENV_VAR) or DFLT_HOME).expanduser().resolve()
        for h in configured_homes(path=config):
            if Path(h.path).expanduser().resolve() == here:
                return h.name
    except Exception:  # noqa: BLE001, S110 -- an unreadable config just narrows the guess
        pass
    have = profiles(usage_dir_=usage_dir_)
    if len(have) == 1 and not strict:
        return have[0]
    raise ValueError(
        f"which account? pass --profile (logged here: {', '.join(have) or 'none'})"
    )


def read_usage(
    profile: str,
    *,
    usage_dir_: str | Path | None = None,
    window: int = DFLT_WINDOW,
    max_age_h: float = DFLT_MAX_AGE_H,
    reset_drop: float = DFLT_RESET_DROP,
    reset_floor: float = DFLT_RESET_FLOOR,
    reset_confirm: int = DFLT_RESET_CONFIRM,
    now: datetime | None = None,
    home: str | Path | None = None,
    config: str | Path | None = None,
) -> Reading:
    """The current reading for ``profile`` from the last ``window`` log lines, at most
    ``max_age_h`` older than the newest; with a declared reset in force
    (:func:`declared_reset`), from every line since then and ``max_age_h`` before it.

    ``FileNotFoundError`` names the fix when no log exists: no session of that account has
    rendered the status line on this machine, or the logger is not installed
    (``crowsnest usage --snippet``).
    """
    folder = usage_dir(usage_dir_)
    path = folder / f"{profile}.jsonl"
    if not path.exists():
        raise FileNotFoundError(
            f"no usage reading for {profile!r}: {path} does not exist. It is written only "
            "while a session of that account renders its status line, by the logger "
            "`crowsnest usage --snippet` prints. "
            f"Logged here: {profiles(usage_dir_=folder) or 'none'}"
        )
    lines = path.read_text().splitlines()
    # A line that names the config dir it was written under, and not this profile's, is
    # another account's reading under a wrong label (#490). Lines without one (the older
    # logger) stay; so does everything when the profile's home is not known.
    mine = home if home is not None else _profile_home(profile, config)
    homes: dict[str | None, bool] = {None: True}

    def is_mine(row: dict) -> bool:
        if (at := row["home"]) not in homes:
            homes[at] = mine is None or _same_home(at, mine)
        return homes[at]

    def read(lines: Iterable[str]) -> list[dict]:
        return [r for r in map(parse_line, lines) if r and is_mine(r)]

    rows = read(lines[-window:])
    weeks = [r["resets_at"] for r in rows if r["resets_at"] is not None]
    reset_at = declared_reset(profile, usage_dir_=folder)
    now = now or datetime.now()
    if reset_at and (reset_at > now or not _in_week(reset_at, max(weeks, default=None))):
        reset_at = None
    if reset_at:
        rows = read(lines)
    if not rows:
        raise ValueError(f"{path}: no weekly reading in its last {window} lines")
    if from_ := reset_at or rows[-1]["t"]:
        oldest = from_ - timedelta(hours=max_age_h)
        rows = [r for r in rows if r["t"] is None or r["t"] >= oldest]
    pct, suspected, week = current(
        rows,
        reset_drop=reset_drop,
        reset_floor=reset_floor,
        reset_confirm=reset_confirm,
        reset_at=reset_at,
    )
    newest = rows[-1]
    age = round((now - newest["t"]).total_seconds() / 60, 1) if newest["t"] else None
    return Reading(
        profile=profile,
        pct=pct,
        resets_at=datetime.fromtimestamp(week) if week else None,
        t=newest["t"],
        age_min=age,
        reset_suspected=suspected,
        five_hour=newest["five_hour"],
        lines=len(rows),
    )


#: The usage at which the account a session is spawned on is warned about (#298) ...
DFLT_WARN_PCT = 75.0

#: ... when it also has more than this many hours to its reset.
DFLT_WARN_HOURS = 48.0


def spawn_note(
    readings: Iterable[dict],
    *,
    target: str | None = None,
    warn_pct: float = DFLT_WARN_PCT,
    warn_hours: float = DFLT_WARN_HOURS,
) -> tuple[str, str]:
    """``(line, warning)`` for a spawn: every account's usage, and a warning on ``target`` (#298).

    ``line`` is ``usage: tw 46% (55h to reset), iq 29% (77h to reset; more headroom)``, the
    account with more headroom per remaining day marked. ``warning`` is non-empty when
    ``target`` is past ``warn_pct`` with more than ``warn_hours`` left, and says which
    account has room. An account whose week has reset since its reading is named as such,
    and is never the one with more headroom: nothing says how much of the new week is
    used. Both are ``''`` when there is nothing to compare.

    >>> a = dict(profile='tw', pct=85, hours_to_reset=60.0, headroom_per_day=6.0)
    >>> b = dict(profile='iq', pct=9, hours_to_reset=60.0, headroom_per_day=36.4)
    >>> line, warning = spawn_note([a, b], target='tw')
    >>> line
    'usage: tw 85% (60h to reset), iq 9% (60h to reset; more headroom)'
    >>> warning.startswith('tw is at 85%')
    True
    >>> old = dict(profile='iq', pct=90, hours_to_reset=-3.0, headroom_per_day=None)
    >>> spawn_note([a, old], target='tw')[0]
    'usage: tw 85% (60h to reset), iq unknown (its week reset 3h ago, no reading of the new one)'
    """
    readings = list(readings)
    rows = [r for r in readings if r.get("headroom_per_day") is not None]
    if not rows:
        return "", ""
    left = [(r, r.get("hours_to_reset")) for r in readings]
    outdated = [r for r, hours in left if hours is not None and hours <= 0]
    best = max(rows, key=lambda r: r["headroom_per_day"])
    parts = []
    for r in sorted(rows, key=lambda r: r["profile"] != target):
        more = "; more headroom" if r is best and len(rows) > 1 else ""
        parts.append(
            f"{r['profile']} {r['pct']:g}% ({r['hours_to_reset']:g}h to reset{more})"
        )
    for r in outdated:
        ago = (
            f"its week reset {abs(r['hours_to_reset']):g}h ago, no reading of the new one"
        )
        parts.append(f"{r['profile']} unknown ({ago})")
    warning = ""
    mine = next((r for r in rows if r["profile"] == target), None)
    if mine and mine["pct"] >= warn_pct and mine["hours_to_reset"] > warn_hours:
        elsewhere = f"; {best['profile']} has more headroom" if best is not mine else ""
        warning = (
            f"{target} is at {mine['pct']:g}% of its week with "
            f"{mine['hours_to_reset']:g}h to its reset{elsewhere}"
        )
    return "usage: " + ", ".join(parts), warning


def read_all(**kw) -> dict[str, Reading | str]:
    """Every logged profile's reading, or the reason it has none (a string)."""
    folder = kw.get("usage_dir_")
    out: dict[str, Reading | str] = {}
    for name in profiles(usage_dir_=folder):
        try:
            out[name] = read_usage(name, **kw)
        except (OSError, ValueError) as exc:
            out[name] = str(exc)
    return out


#: The model a probe asks: the smallest, since only the stream's rate-limit event matters.
DFLT_PROBE_MODEL = "haiku"

#: Seconds a probe may take before it is given up on.
DFLT_PROBE_TIMEOUT = 90.0


def _subprocess_runner(argv: list[str], env: dict[str, str], timeout: float) -> str:
    """Run ``argv`` in an empty temp dir (no project settings or hooks to load), return stdout."""
    with tempfile.TemporaryDirectory() as cwd:
        done = subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    return done.stdout


def parse_probe(stream: str) -> dict:
    """``{pct, resets_at, status}`` from a ``--output-format stream-json`` stream.

    ``pct`` is in points (the event's ``utilization`` is 0 to 1), ``resets_at`` epoch seconds.
    The newest ``rate_limit_event`` that carries a ``seven_day`` window wins.
    ``ValueError`` when the stream holds none.

    >>> ev = {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"seven_day":
    ...       {"utilization": 0.59, "resetsAt": 5, "status": "allowed"}}}}
    >>> parse_probe(json.dumps(ev))
    {'pct': 59.0, 'resets_at': 5, 'status': 'allowed'}
    """
    found = None
    for line in stream.splitlines():
        if "rate_limit_event" not in line:
            continue
        try:
            week = json.loads(line)["rate_limit_info"]["unifiedWindows"]["seven_day"]
            found = {
                "pct": round(float(week["utilization"]) * 100, 2),
                "resets_at": week.get("resetsAt"),
                "status": week.get("status"),
            }
        except (ValueError, KeyError, TypeError):
            continue
    if found is None:
        raise ValueError("the probe's stream held no seven_day rate_limit_event")
    return found


def probe(
    profile: str,
    *,
    home: str | Path | None = None,
    usage_dir_: str | Path | None = None,
    model: str = DFLT_PROBE_MODEL,
    binary: str | None = None,
    timeout: float = DFLT_PROBE_TIMEOUT,
    runner=None,
    now: datetime | None = None,
    record: bool = True,
) -> Reading:
    """Measure the weekly usage with a headless call, and (``record``) append it to the log (#350).

    Runs ``claude -p`` with no tools and no session file under the account ``home`` selects
    (default: this process's own), reads the stream's ``rate_limit_event`` and returns it as a
    :class:`Reading` of age 0. A few hundred tokens a call. The utilization counts the whole
    point, so a small run reads as an upper bound: no change means under one point.
    """
    from crowsnest.account import claude_bin
    from crowsnest.spawn import child_env

    argv = [
        binary or claude_bin(),
        "-p",
        "Reply OK.",
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        model,
        "--no-session-persistence",
        "--tools",
        "",
    ]
    env = child_env(home=home)
    env["CROWSNEST_QUIET_HOOKS"] = "1"  # the probe's own hooks wake no watcher
    run = runner or _subprocess_runner
    got = parse_probe(run(argv, env, timeout))
    now = now or datetime.now()
    if record:
        folder = usage_dir(usage_dir_)
        folder.mkdir(parents=True, exist_ok=True)
        line = json.dumps(
            {
                "t": now.strftime("%Y-%m-%d %H:%M:%S"),
                "rate_limits": {
                    "seven_day": {
                        "used_percentage": got["pct"],
                        "resets_at": got["resets_at"],
                    }
                },
                "source": "probe",
            }
        )
        (folder / f"{profile}.json").write_text(line + "\n")
        with open(folder / f"{profile}.jsonl", "a") as fh:
            fh.write(line + "\n")
    return Reading(
        profile=profile,
        pct=got["pct"],
        resets_at=datetime.fromtimestamp(got["resets_at"]) if got["resets_at"] else None,
        t=now,
        age_min=0.0,
        lines=1,
        source="probe",
    )
