"""Hold the weekly usage to an even line, pausing and resuming lanes (#249).

A token burn spends the week's allowance on purpose, and a burn that races ahead of the
clock hits the limit with days left. ``crowsnest pace`` is the script that watches
(no model): per account it reads the usage (:mod:`crowsnest.usage`), computes the even
line from the week's start to ``resets_at``, and says whether the account is over or under
it. With ``[pace] act = "apply"`` it also acts:

1. **Over its line** (``ahead`` points): every idle *lane* of that account (a live session of
   its home whose name matches ``[pace] lanes``) gets a "land what is landable, write a
   ``resume from`` line in your ledger, stop" message, through :func:`crowsnest.switchboard.tell`.
   A busy or waiting lane is never interrupted: it is tried again on the next run.
2. **The paused lanes are kept** in ``<data dir>/pace/paused.json``, per account.
3. **Back under the line** (``resume`` points), or after the reset (the ``resets_at`` changed),
   each paused lane gets "resume from your ledger's resume line". An account with room may take
   new lanes meanwhile: the report says which accounts are under their line.

Report-only by default. A reading older than ``STALE_MINUTES`` is reported and never acted on:
the log advances only while a session of that account renders its status line.

Seams (keyword arguments of :func:`tick`): ``readings`` (the usage readings), ``lanes_of``
(an account's live lanes), ``tell`` (``(session, text) -> None``, raising on refusal),
``store_dir`` and ``now``.
"""

# ruff: noqa: DTZ005, DTZ007
# Usage readings carry local wall-clock times (crowsnest.usage): this module compares in local time.

from __future__ import annotations

import fnmatch
import json
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path

from crowsnest.config import PaceSettings, pace_settings

#: What a lane over its line is told. A lane writes its own resume point: only it knows it.
PAUSE_MESSAGE = (
    "Pace guard: this account is over its even line for the week. Land what is landable, "
    "write a `resume from:` line in your ledger saying where to pick up, and stop."
)

#: What a paused lane is told when the account has room again.
RESUME_MESSAGE = (
    "Pace guard: this account is back under its line (or its week reset). Resume from your "
    "ledger's `resume from:` line."
)

#: A reading older than this many minutes is reported but never acted on.
STALE_MINUTES = 120.0

PAUSED_FILE = "paused.json"


def even_line(resets_at: datetime, now: datetime, *, settings: PaceSettings) -> float:
    """Usage the even line asks for at ``now``: 0 at the week's start, ``target - reserve`` at the reset.

    >>> reset = datetime(2026, 12, 8, 12, 0)
    >>> even_line(reset, reset - timedelta(hours=84), settings=PaceSettings())
    45.0
    >>> even_line(reset, reset + timedelta(hours=1), settings=PaceSettings())
    90.0
    """
    start = (resets_at - _hours(settings.week_hours)).timestamp()
    span = resets_at.timestamp() - start
    frac = min(1.0, max(0.0, (now.timestamp() - start) / span)) if span > 0 else 1.0
    return round((settings.target - settings.reserve) * frac, 2)


def _hours(h: float) -> timedelta:
    return timedelta(hours=h)


def assess(reading: dict, now: datetime, *, settings: PaceSettings) -> dict:
    """One account against its line: ``{profile, pct, line, over, state, stale}``.

    ``state`` is ``over`` (``ahead`` points or more over the line), ``under`` (``resume`` or
    more under it) or ``on line``; ``unknown`` when the reading has no reset time.
    """
    when = reading.get("resets_at")
    out = {
        "profile": reading["profile"],
        "pct": reading["pct"],
        "resets_at": when,
        "stale": (reading.get("age_min") or 0) > STALE_MINUTES,
    }
    if not when:
        return {**out, "line": None, "over": None, "state": "unknown"}
    line = even_line(datetime.strptime(when, "%Y-%m-%d %H:%M"), now, settings=settings)
    over = round(reading["pct"] - line, 2)
    state = (
        "over"
        if over >= settings.ahead
        else "under"
        if over <= -settings.resume
        else "on line"
    )
    return {**out, "line": line, "over": over, "state": state}


def _load(store_dir: Path) -> dict:
    try:
        data = json.loads((store_dir / PAUSED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(store_dir: Path, data: dict) -> None:
    store_dir.mkdir(parents=True, exist_ok=True)
    tmp = store_dir / (PAUSED_FILE + ".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    tmp.replace(store_dir / PAUSED_FILE)


def dflt_store_dir() -> Path:
    """Where the paused-lane list is kept: ``<data dir>/pace``."""
    from crowsnest.paths import data_dir

    return data_dir() / "pace"


def lanes_of(
    profile: str, *, patterns: Iterable[str], config: str | Path | None = None
) -> list:
    """The live sessions of ``profile``'s home whose name matches one of ``patterns``."""
    from crowsnest.config import configured_homes
    from crowsnest.registry import live_sessions

    patterns = tuple(patterns)
    if not patterns:
        return []
    found = []
    for h in configured_homes(path=config):
        if profile not in (h.name, getattr(h, "account", "")):
            continue
        for s in live_sessions(home=h.path, home_name=h.name):
            if any(fnmatch.fnmatchcase(s.name or "", p) for p in patterns):
                found.append(s)
    return found


def _send(session, text: str, tell: Callable) -> str:
    """``'sent'``, or why the lane was left for the next run."""
    from crowsnest import switchboard

    why = switchboard.deliverable(session)
    if why:
        return why
    try:
        tell(session, text)
    except (switchboard.Refused, OSError) as exc:
        return str(exc)
    return "sent"


def tick(
    *,
    settings: PaceSettings | None = None,
    readings: Callable[[], list[dict]] | None = None,
    lanes_for: Callable[[str], list] | None = None,
    tell: Callable | None = None,
    store_dir: str | Path | None = None,
    now: datetime | None = None,
    config: str | Path | None = None,
) -> dict:
    """Assess every account once, and act on it when ``settings.act == "apply"``.

    Returns ``{"applied": bool, "accounts": [{..., "paused": [...], "resumed": [...],
    "pending": {lane: why}}]}``. A lane already paused is not told again; a paused lane whose
    session is gone is forgotten. Nothing is sent for a stale reading.
    """
    settings = settings or pace_settings(path=config)
    now = now or datetime.now()
    if readings is None:
        from crowsnest import tools

        def readings():
            return tools.usage(all_profiles=True, now=now)["readings"]

    if lanes_for is None:

        def lanes_for(profile):
            return lanes_of(profile, patterns=settings.lanes, config=config)

    if tell is None:
        from crowsnest import switchboard

        def tell(session, text):
            switchboard.tell(session, text, sender="pace")

    folder = Path(store_dir) if store_dir else dflt_store_dir()
    kept = _load(folder)
    apply = settings.act == "apply"
    accounts = []
    for reading in readings():
        row = {
            **assess(reading, now, settings=settings),
            "paused": [],
            "resumed": [],
            "pending": {},
        }
        profile = row["profile"]
        held = kept.setdefault(profile, {})
        acting = apply and not row["stale"] and row["state"] != "unknown"
        live = {s.session_id: s for s in lanes_for(profile)} if acting or held else {}
        new_week = bool(held) and any(
            v.get("resets_at") != row["resets_at"] for v in held.values()
        )
        if acting and row["state"] == "over":
            for sid, session in live.items():
                if sid in held:
                    continue
                result = _send(session, PAUSE_MESSAGE, tell)
                if result == "sent":
                    held[sid] = {
                        "name": session.name,
                        "paused_at": now.isoformat(timespec="seconds"),
                        "resets_at": row["resets_at"],
                    }
                    row["paused"].append(session.name)
                else:
                    row["pending"][session.name] = result
        elif acting and (row["state"] == "under" or new_week):
            for sid in list(held):
                session = live.get(sid)
                if session is None:  # the lane is gone: nothing to resume
                    del held[sid]
                    continue
                result = _send(session, RESUME_MESSAGE, tell)
                if result == "sent":
                    del held[sid]
                    row["resumed"].append(session.name)
                else:
                    row["pending"][session.name] = result
        row["still_paused"] = sorted(v["name"] for v in held.values())
        accounts.append(row)
    if apply:
        _save(folder, {k: v for k, v in kept.items() if v})
    return {
        "applied": apply,
        "accounts": accounts,
        "at": now.isoformat(timespec="seconds"),
    }


def report_line(row: dict) -> str:
    """One account's line: ``tw  62% against a line of 50% (+12): over; paused 2, resumed 0``."""
    if row["state"] == "unknown":
        return f"{row['profile']}  {row['pct']:g}%, reset time unknown: nothing to hold it to"
    line = (
        f"{row['profile']}  {row['pct']:g}% against a line of {row['line']:g}% "
        f"({row['over']:+g}): {row['state']}"
    )
    if row["stale"]:
        line += "; reading is stale, nothing sent"
    for key in ("paused", "resumed"):
        if row[key]:
            line += f"; {key} {', '.join(row[key])}"
    if row["pending"]:
        line += "; waiting for " + ", ".join(
            f"{n} ({w})" for n, w in row["pending"].items()
        )
    if row["still_paused"] and not row["resumed"]:
        line += f"; paused: {', '.join(row['still_paused'])}"
    return line
