"""The resource guard's figures as beaconry notices, copied to where they are read.

`beaconry <https://github.com/addaix/beaconry>`_ keeps a machine's monitoring notices
(what was said, which checks failed, their remedies) and answers "what did this machine
last say?" from its history. With ``[guard] beacon = "<source>"`` the guard's tick hands
it three checks, memory, swap and disk, each failing exactly when the guard's own
threshold is crossed (:func:`crowsnest.resources.crossed`), so beaconry records a notice
when one crosses, clears, or is still out at a reminder. Its sender only records: the
guard already pushes each crossing (``[guard] notify``), and the person must not get two
pushes for one.

``[guard] beacon_to = "[user@]host:path"`` names the beaconry history folder of the
machine that reads it (another machine's ``~/.local/share/beaconry/history``): the
source's notices are copied there, by the courier's rsync: on a tick that recorded one,
on the first tick, when the destination changes, and after a copy that failed. A source's first tick records a "monitoring is live" test notice, so it
is listed before anything crosses. Only the history travels: a silence or an
acknowledgement made on the reading machine stays there, and the guard's push does not
read it.

``beaconry`` is the ``beacon`` extra; without it the tick says so in its result and goes
on.

>>> from crowsnest.config import GuardSettings
>>> s = GuardSettings(resources=True, swap_above_gb=8)
>>> got = {'memory': {'available_percent': 84.0, 'pressure': 1, 'swap_used': 13.2e9},
...        'disk': {'free_gb': 224.8, 'free_percent': 5.6}}
>>> for c in checks_of(got, {'swap': 'swap 13.2 GB used (> 8 GB)'}, s):
...     print(c['key'], c['status'], '|', c['value'])
memory ok | 84% available, pressure level 1
swap warn | 13.2 GB used
disk ok | 224.8 GB free (5.6%)
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

#: The figures a beacon reports, in the order its checks are listed.
FIGURES = ("memory", "swap", "disk")

#: What a failing check suggests; a notice carries it to whoever reads it.
REMEDIES = {
    "memory": (
        "List finished sessions with `crowsnest close --finished --all-homes` and "
        "close them; "
        "quit apps and browser tabs that are not in use."
    ),
    "swap": (
        "Swap shrinks only as processes exit: close finished sessions "
        "(`crowsnest close --finished --all-homes`), quit large apps, and restart when "
        "convenient."
    ),
    "disk": (
        "See the guard's page for the disk's largest folders. Where `agent-trash trim` is "
        "scheduled the agents' bin clears itself, sooner while the disk is short."
    ),
}

#: The pressure level macOS calls critical: that memory check is ``crit``, not ``warn``.
CRITICAL_PRESSURE = 4

#: How much a failing check matters to beaconry, whatever its status. beaconry repeats a
#: *critical* check on every run until it is acknowledged, and an acknowledgement made
#: where the notices are read never comes back here: so every check is needs-action
#: (recorded once, reminded with backoff, resolved when it clears). Urgency is the
#: guard's own push.
LEVEL = "needs-action"

#: The beaconry channel name a recorded notice carries: the guard pushed it, not beaconry.
CHANNEL = "crowsnest-guard"

GB = 1_000_000_000

Tick = Callable[..., Any]
Copy = Callable[[str, str, str], None]


def _number(value: Any) -> float | None:
    from crowsnest.pressure import number

    return number(value)


def _value(name: str, got: Mapping) -> str:
    """One figure's reading as a short value, or why it could not be read."""
    part = got.get("disk" if name == "disk" else "memory") or {}
    if part.get("error"):
        return str(part["error"])
    if name == "memory":
        avail, level = (
            _number(part.get("available_percent")),
            _number(part.get("pressure")),
        )
        bits = [f"{avail:g}% available" if avail is not None else ""]
        bits.append(f"pressure level {level:g}" if level is not None else "")
        return ", ".join(b for b in bits if b) or "not read"
    if name == "swap":
        used = _number(part.get("swap_used"))
        return f"{used / GB:.1f} GB used" if used is not None else "not read"
    free, percent = _number(part.get("free_gb")), _number(part.get("free_percent"))
    if free is None:
        return "not read"
    return f"{free:g} GB free" + (f" ({percent:g}%)" if percent is not None else "")


def checks_of(got: Mapping, over: Mapping[str, str], settings: Any) -> list[dict]:
    """The beacon's checks for one reading: each figure ``warn`` when ``over`` (the
    guard's crossings) names it, with the guard's own words as its detail; memory at the
    critical pressure level is ``crit``. A figure the guard does not watch (its threshold
    is 0) is still listed, ok, with its value: the notice then shows it beside the others."""
    del settings  # the thresholds already decided `over`; kept for a richer mapping later
    out = []
    for name in FIGURES:
        status = "warn" if name in over else "ok"
        level = _number((got.get("memory") or {}).get("pressure"))
        if name == "memory" and status == "warn" and level == CRITICAL_PRESSURE:
            status = "crit"
        out.append(
            {
                "key": name,
                "label": {"memory": "Memory", "swap": "Swap", "disk": "Disk"}[name],
                "status": status,
                "value": _value(name, got),
                "detail": over.get(name, ""),
                "remedy": REMEDIES[name] if status != "ok" else "",
                "cause": f"{name} past its threshold" if status != "ok" else "",
                "volatile": True,
                "level": LEVEL,
            }
        )
    return out


def _record_only(notice: Any) -> tuple[bool, str]:
    """beaconry's sender for the guard: record, push nothing (the guard pushes)."""
    del notice
    return True, ""


_record_only.channel = CHANNEL  # type: ignore[attr-defined]


def _history_root() -> Path:
    from beaconry import beaconry_home

    return beaconry_home() / "history"


def _has_history(root: Path, source: str) -> bool:
    folder = root / source
    return folder.is_dir() and any(folder.glob("*.json"))


def publish(
    got: Mapping,
    over: Mapping[str, str],
    *,
    source: str,
    settings: Any,
    to: str = "",
    last: Mapping | None = None,
    tick: Tick | None = None,
    test: Tick | None = None,
    send: Callable[[Any], Any] | None = None,
    copy: Copy | None = None,
    root: str | Path | None = None,
) -> dict:
    """Record this reading as beaconry notices for ``source`` and copy them to ``to``.

    ``last`` is the previous tick's result. The history is copied when this tick recorded a
    notice, when there is no ``last`` or it named another ``to``, and when its copy failed
    (``unsent``), so a failed copy is tried again next tick; a ``last`` that is not a
    mapping (a damaged state) counts as none. ``tick``/``test`` default to beaconry's
    :func:`~beaconry.tick` and :func:`~beaconry.send_test`, ``send`` (beaconry's
    ``notice -> (ok, error)``) to recording only, since the guard pushes; ``copy`` to
    :func:`crowsnest.courier.dflt_copy`'s for ``to``, ``root`` to beaconry's history
    folder. Never raises: a failure is the result's ``error``.

    Returns ``{source, notice, to}``, ``notice`` being the id recorded this tick (``""``:
    nothing new), plus ``copied: true`` when the history was copied, ``unsent: true``
    while a copy is owed, and ``error`` when something failed.
    """
    out: dict = {"source": source, "notice": "", "to": to}
    if not isinstance(last, Mapping):
        last = None
    send = send or _record_only
    try:
        import beaconry
    except ImportError:
        out["error"] = "beaconry is not installed: pip install 'crowsnest[beacon]'"
        return out
    try:
        here = Path(root) if root is not None else _history_root()
        if not _has_history(here, source):
            made = (test or beaconry.send_test)(source, send=send)
            out["notice"] = getattr(made, "id", "") or ""
        notice = (tick or beaconry.tick)(
            checks_of(got, over, settings), source=source, send=send
        )
        if notice is not None:
            out["notice"] = getattr(notice, "id", "") or ""
    except Exception as exc:  # noqa: BLE001 -- a beacon that fails must not stop the tick
        out["error"] = f"beaconry: {type(exc).__name__}: {exc}"
        # A test notice recorded before the failure is owed a copy too.
        out["unsent"] = bool(out["notice"]) or bool((last or {}).get("unsent"))
        return out
    owed = (
        bool(out["notice"])
        or last is None
        or last.get("to") != to
        or bool(last.get("unsent"))
    )
    if to and owed and _has_history(here, source):
        from crowsnest import courier

        try:
            (copy or courier.dflt_copy(to))(str(here), to, source)
            out["copied"] = True
        except Exception as exc:  # noqa: BLE001 -- tried again next tick
            out["error"] = f"copy to {to}: {type(exc).__name__}: {exc}"
            out["unsent"] = True
    return out
