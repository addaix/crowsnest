"""A cadence: requests gathered, then one command run for all of them at most once a window.

The deploying platform repository deployed 373 times in 31 days, 46% of them less than
10 minutes after the previous one, because every session that merged ran its own deploy.
Coalesced into 30-minute windows the same month needs 174 (#304). A cadence is that
coalescing, and nothing else: it does not know what a deploy is.

Request
    A session that owes the command runs ``crowsnest cadence request <name> <item>...``
    (:func:`request`) instead of running it. The item is what it owes (an app name, or
    :data:`ALL` for everything). Off, the request is refused and the session runs its
    own command, as before the cadence existed.
Tick
    A timer runs ``crowsnest cadence tick <name>`` (:func:`tick`). When requests are
    pending and the last run is at least ``window_minutes`` old, it runs the configured
    command once for the union: ``command`` with ``{item}`` for a single item,
    ``command_all`` (a full deploy) for several or for :data:`ALL`. The command is the
    same one a session would have run, so whatever it guarantees (a deploy's lock, its
    lockfile and rollback) is unchanged; the cadence only decides when.
Failure
    A run that fails keeps its requests pending and is retried once a window, up to
    :data:`RETRIES` times (a deploy lock held elsewhere, a network blip), then held,
    with one notice through ``notify=``, until a newer request arrives (which may carry
    the fix) or a person runs ``tick --now``: a broken command is not repeated forever,
    and the requests it holds are never dropped without a word. A run that outlives its
    timeout is ended as a whole process group (SIGTERM, then SIGKILL), so a timed-out
    command never runs on beside the next one.
The switch
    One file per cadence under the data directory, ``crowsnest cadence on|off <name>``.
    The ``[cadence.<name>]`` table in the config file says how; the switch says whether.

Status is a queue document (:mod:`crowsnest.queues`, ``cadence-<name>``); each run's
output is kept under ``data_dir()/cadence/<name>/runs/``. Seams: ``runner=``
(``(argv_text, *, env, timeout, log) -> returncode``, default a shell),
``notify=`` (``(title, body) -> bool``, default the ``[guard] notify`` push),
``state_dir=``, ``queues_dir=``.
"""

from __future__ import annotations

import json
import os
import shlex
import signal
import socket
import subprocess
from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from crowsnest.config import CadenceSettings

#: The item that means "everything": always runs ``command_all``.
ALL = "*"

ON = "on"
OFF = "off"

#: Retries of a failed run, one a window, before the cadence holds and says so.
RETRIES = 3

#: Seconds a timed-out run's process group has between SIGTERM and SIGKILL.
GRACE_S = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _parse(at) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(at))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _folder(name: str, path: str | Path | None = None) -> Path:
    from crowsnest.paths import data_dir

    if not name or "/" in name or name.startswith("."):
        raise ValueError(f"not a cadence name: {name!r}")
    return (Path(path) if path else data_dir() / "cadence") / name


def is_on(name: str, *, state_dir: str | Path | None = None) -> bool:
    """Whether cadence ``name`` is switched on (no switch file: off)."""
    try:
        text = (_folder(name, state_dir) / "switch").read_text(encoding="utf-8")
    except OSError:
        return False
    return text.strip().lower() == ON


def switch(name: str, on: bool, *, state_dir: str | Path | None = None) -> dict:
    """Switch cadence ``name`` on or off. Off leaves pending requests where they are,
    and says how many: their owners deploy themselves from now on."""
    folder = _folder(name, state_dir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "switch").write_text(ON if on else OFF, encoding="utf-8")
    return {"name": name, "on": on, "pending": len(pending(name, state_dir=state_dir))}


def _requests(folder: Path) -> list[dict]:
    rows = []
    try:
        lines = (folder / "requests.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("item"):
            rows.append(row)
    return rows


def _state(folder: Path) -> dict:
    try:
        doc = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _write_state(folder: Path, state: Mapping) -> None:
    tmp = folder / f"state.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, folder / "state.json")


def pending(name: str, *, state_dir: str | Path | None = None) -> list[dict]:
    """The requests not yet covered by a successful run, oldest first."""
    folder = _folder(name, state_dir)
    done = int(_state(folder).get("consumed", 0))
    return _requests(folder)[done:]


def request(
    name: str,
    items: Iterable[str],
    *,
    by: str = "",
    state_dir: str | Path | None = None,
    settings: CadenceSettings | None = None,
    now: datetime | None = None,
) -> dict:
    """Ask cadence ``name`` to run for ``items``; ``{"accepted", "why", "due"}``.

    Refused when the cadence is off, or this machine's config has no command for it:
    then the requester runs its own command.
    """
    from crowsnest.config import cadence_settings

    items = [str(i).strip() for i in items if str(i).strip()]
    if not items:
        raise ValueError("name at least one item (an app, or * for everything)")
    out = {"name": name, "items": items, "accepted": False}
    if not is_on(name, state_dir=state_dir):
        out["why"] = f"the {name} cadence is off: run your own command"
        return out
    settings = settings or cadence_settings(name)
    if not (settings.command or settings.command_all):
        out["why"] = (
            f"this machine's config has no [cadence.{name}] command: run your own"
        )
        return out
    if ALL in items and not settings.command_all:
        out["why"] = (
            f"[cadence.{name}] has no command_all, so it cannot run for everything: "
            "name the items, or run your own"
        )
        return out
    now = now or _now()
    if not by:
        from crowsnest.lineage import current_session

        me = current_session()
        by = str(me.get("name") or me.get("session_id") or "")
    folder = _folder(name, state_dir)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "requests.jsonl").open("a", encoding="utf-8") as f:
        for item in items:
            row = {"at": _iso(now), "item": item, "by": by, "host": socket.gethostname()}
            f.write(json.dumps(row, sort_keys=True) + "\n")
    last = _parse(_state(folder).get("last_run_at"))
    due = (
        now
        if last is None
        else max(now, last + timedelta(minutes=settings.window_minutes))
    )
    out.update(
        accepted=True,
        due=_iso(due),
        why=(
            f"queued for the {name} cadence: it runs at the first tick after {_iso(due)}; "
            "nothing more is owed from this session"
        ),
    )
    return out


def command_for(items: Iterable[str], settings: CadenceSettings) -> list[str]:
    """The command lines one run executes for ``items``.

    One item and a ``command``: that command for it. Several, or :data:`ALL`:
    ``command_all`` once, else ``command`` once per item.

    >>> s = CadenceSettings(command='deploy --app {item}', command_all='deploy')
    >>> command_for(['a'], s), command_for(['b', 'a', 'a'], s), command_for(['*'], s)
    (['deploy --app a'], ['deploy'], ['deploy'])
    >>> command_for(['b', 'a'], CadenceSettings(command='deploy --app {item}'))
    ['deploy --app a', 'deploy --app b']
    """
    unique = sorted(set(items))
    if not unique:
        return []
    if settings.command_all and (
        len(unique) > 1 or ALL in unique or not settings.command
    ):
        return [settings.command_all]
    if ALL in unique:
        raise ValueError("an everything request needs a command_all")
    return [settings.command.replace("{item}", shlex.quote(i)) for i in unique]


def _shell(command: str, *, env: Mapping[str, str], timeout: float, log: Path) -> int:
    """Run ``command`` in a shell of its own process group; past ``timeout`` the whole
    group gets SIGTERM, then SIGKILL after :data:`GRACE_S`, and the code is 124."""
    with log.open("a", encoding="utf-8") as out:
        out.write(f"$ {command}\n")
        out.flush()
        proc = subprocess.Popen(
            command,
            shell=True,
            env={**os.environ, **env},
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=hasattr(os, "killpg"),
        )
        try:
            return proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            out.write(f"\n[timed out after {timeout:.0f} s: ending its process group]\n")
            end_group(proc)
            return 124


def end_group(proc: subprocess.Popen) -> None:
    """End a run's whole process group: SIGTERM, then SIGKILL after a grace period
    (the shell alone where there are no process groups)."""
    if not hasattr(os, "killpg"):  # not POSIX: the shell alone
        proc.kill()
        proc.wait()
        return
    for sig, wait in ((signal.SIGTERM, GRACE_S), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _dflt_notify(title: str, body: str) -> bool:
    """The ``[guard] notify`` push; ``False`` when none is set or it fails."""
    try:
        from crowsnest import guard
        from crowsnest.config import guard_settings

        url = guard.notify_url(guard_settings().notify)
        return bool(url) and guard.notify(url, title, body)
    except Exception:  # noqa: BLE001 -- a notice that cannot be sent is not a failed tick
        return False


@contextmanager
def _one_at_a_time(folder: Path):
    """Yield True when this process holds the tick lock in ``folder``, else False."""
    from crowsnest.locks import held

    with held(Path(folder) / "tick.lock") as mine:
        yield mine


def tick(
    name: str,
    *,
    now_please: bool = False,
    settings: CadenceSettings | None = None,
    runner: Callable[..., int] = _shell,
    notify: Callable[[str, str], bool] = _dflt_notify,
    now: datetime | None = None,
    state_dir: str | Path | None = None,
    queues_dir: str | Path | None = None,
) -> dict:
    """Run cadence ``name`` once if it is due; what it did, JSON-able.

    ``state`` is ``off``, ``busy``, ``idle``, ``waiting``, ``failed`` or ``ran``.
    ``now_please`` ignores the window and a held failure (a person asked).
    """
    from crowsnest.config import cadence_settings
    from crowsnest.queues import write_status

    now = now or _now()
    folder = _folder(name, state_dir)
    settings = settings or cadence_settings(name)
    status = {
        "kind": "cadence",
        "running": True,
        "interval_s": int(settings.window_minutes * 60),
    }
    result: dict = {"name": name}

    def finish(state: str, waiting_on: str = "", **extra) -> dict:
        result.update(state=state, **extra)
        waiting = pending(name, state_dir=state_dir)
        st = _state(folder)
        status.update(
            state=state,
            waiting_on=waiting_on,
            running=state != "off",
            counts={
                "pending": len(waiting),
                "runs_today": st.get("runs_today", {}).get(now.date().isoformat(), 0),
            },
            held=[
                {
                    "id": r["item"],
                    "why": f"requested by {r.get('by') or '?'} at {r['at']}",
                }
                for r in waiting
            ][:20],
            note=str(st.get("last_result") or ""),
        )
        try:
            write_status(f"cadence-{name}", status, queues_dir=queues_dir, now=now)
        except OSError as exc:
            result["status_error"] = str(exc)
        if waiting_on:
            result["waiting_on"] = waiting_on
        return result

    if not is_on(name, state_dir=state_dir):
        return finish("off")
    with _one_at_a_time(folder) as mine:
        if not mine:
            return {"name": name, "state": "busy"}
        rows = _requests(folder)
        state = _state(folder)
        done = int(state.get("consumed", 0))
        waiting = rows[done:]
        if not waiting:
            return finish("idle")
        last = _parse(state.get("last_run_at"))
        if not now_please:
            newer = any((_parse(r["at"]) or now) > (last or now) for r in waiting)
            failures = int(state.get("failures", 0))
            if state.get("last_ok") is False and not newer and failures > RETRIES:
                return finish(
                    "failed", "a new request or `tick --now` after the failed runs"
                )
            if last is not None and now - last < timedelta(
                minutes=settings.window_minutes
            ):
                due = last + timedelta(minutes=settings.window_minutes)
                return finish("waiting", f"the window to close at {_iso(due)}")
        items = [r["item"] for r in waiting]
        if ALL in items and not settings.command_all:
            # Accepted before the table lost its command_all: it can never run, so it
            # must not hold back the requests behind it.
            waiting = [r for r in waiting if r["item"] != ALL]
            items = [r["item"] for r in waiting]
            result["dropped"] = "a request for everything: no command_all to run it"
        commands = command_for(items, settings)
        if not commands:
            state["consumed"] = len(rows)
            _write_state(folder, state)
            return finish("idle")
        runs = folder / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        log = runs / f"{now.strftime('%Y%m%dT%H%M%SZ')}.log"
        env = dict(e.split("=", 1) for e in settings.env if "=" in e)
        codes = []
        for command in commands:
            codes.append(
                runner(command, env=env, timeout=settings.timeout_minutes * 60, log=log)
            )
            if codes[-1]:
                break
        ok = not any(codes)
        today = now.date().isoformat()
        runs_today = state.get("runs_today", {})
        state.update(
            last_run_at=_iso(now),
            last_ok=ok,
            last_result=(
                f"{'ok' if ok else 'FAILED (exit ' + str(codes[-1]) + ')'}: "
                f"{len(waiting)} requests, {len(commands)} command(s), log {log.name}"
            ),
            runs_today={today: runs_today.get(today, 0) + 1},
        )
        if ok:
            state["consumed"] = len(rows)
            state["failures"] = 0
        else:
            state["failures"] = int(state.get("failures", 0)) + 1
            if state["failures"] == RETRIES + 1:
                result["notified"] = notify(
                    f"crowsnest: the {name} cadence failed {state['failures']} times",
                    f"{len(waiting)} requests wait ({', '.join(sorted(set(items)))}). "
                    f"Log: {log}. `crowsnest cadence tick {name} --now` runs it again.",
                )
        _write_state(folder, state)
        with (folder / "runs.jsonl").open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "at": _iso(now),
                        "ok": ok,
                        "codes": codes,
                        "commands": commands,
                        "requests": len(waiting),
                        "items": sorted({r["item"] for r in waiting}),
                        "log": str(log),
                    },
                    sort_keys=True,
                )
                + "\n"
            )
        result.update(commands=commands, codes=codes, log=str(log), requests=len(waiting))
        return finish("ran" if ok else "failed", "" if ok else "a fix: the run failed")
