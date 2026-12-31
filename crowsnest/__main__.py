"""The ``crowsnest`` command: the one surface v0 builds.

Every verb is a thin renderer over a function in :mod:`crowsnest.tools`, the single list
all surfaces dispatch from. The core prints nothing and exits nothing; the formatting is
here so that a later MCP or HTTP adapter needs no change to the core.

Bare ``crowsnest`` prints the roster, because the fewest keystrokes have to produce the
useful thing.
"""

# PYTHON_ARGCOMPLETE_OK

from __future__ import annotations

import contextlib
import json as _json
import os as _os
import posixpath
import sys
import threading
import time as _time
import warnings
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from cw.compat import arg as _arg

from crowsnest import conflictwarn as _conflictwarn
from crowsnest import dependsguard as _dependsguard
from crowsnest import hook as _hook
from crowsnest import init as _init
from crowsnest import ledger as _ledger
from crowsnest import said as _said
from crowsnest import skills as _skills
from crowsnest import tools
from crowsnest import watch as _watch
from crowsnest import words as _words
from crowsnest.open import open_session as _open_session
from crowsnest.registry import markdown_link, shown_status
from crowsnest.rows import RowContext
from crowsnest.spawn import DFLT_WAIT, unexpanded_vars
from crowsnest.spawn import spawn as _spawn

__all__ = ["main"]

DEFAULT_COMMAND = "roster"


def _age(epoch: float | None) -> str:
    if not epoch:
        return "?"
    seconds = max(0.0, datetime.now(timezone.utc).timestamp() - epoch)
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds / size:.0f}{unit}"
    return f"{seconds:.0f}s"


def _one_line(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _local(stamp: str) -> str:
    """An ISO timestamp as local ``HH:MM``, or the raw value when unparseable."""
    try:
        return (
            datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            .astimezone()
            .strftime("%H:%M")
        )
    except ValueError:
        return stamp


def _local_day(stamp: str) -> str:
    """An ISO timestamp as local ``HH:MM`` today, with its day before that."""
    try:
        at = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return stamp
    if at.date() == datetime.now(timezone.utc).astimezone().date():
        return f"{at:%H:%M}"
    return f"{at:%Y-%m-%d %H:%M}"


def _age_of(stamp: str) -> str:
    """How long ago an ISO timestamp was, or '?' when it cannot be read."""
    try:
        then = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return "?"
    return _age(then.timestamp())


def _when(said_at: str) -> str:
    """When an item's words were said, from its ``said_at``: ``(14:02, 2h)``, with the date
    when it is not today, the date alone when the source gave only a day, or
    ``(time unknown)``. A time later than now also reads as unknown, since it names a
    plan and not when anything was said. :func:`crowsnest.said.when_said` decides, as it
    does for the page."""
    parts = _said_parts(said_at)
    if parts is None:
        return "(time unknown)"
    shown, age = parts
    return f"({shown}, {age})"


def _said_parts(said_at: str) -> tuple[str, str] | None:
    """``(when, age)`` for an item's ``said_at``, the two halves :func:`_when` joins:
    local ``HH:MM`` (dated when not today) or the bare date, and how long ago. ``None``
    when the time is unknown."""
    now = datetime.now(timezone.utc)
    found = _said.when_said(said_at, now=now.timestamp())
    if found is None:
        return None
    epoch, day = found
    today = now.astimezone().date()
    if day is not None:
        return day.isoformat(), f"{max(0, (today - day).days)}d"
    local = datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone()
    shown = local.strftime("%H:%M" if local.date() == today else "%Y-%m-%d %H:%M")
    return shown, _age(epoch)


def _row_detail(row: dict, limit: int) -> str:
    act = row.get("activity") or {}
    status = row["status"]
    if status == "waiting":
        cause = act.get("pending_question") or "; ".join(act.get("in_flight") or ())
        if not cause and act.get("last_text_at"):
            # Its last words are from an earlier turn: say how old they are rather than
            # print them as if they were the reason it waits.
            cause = f"last said {_age_of(act['last_text_at'])} ago"
        parts = [row.get("waiting_for") or "waiting", cause]
        return _one_line(" · ".join(p for p in parts if p), limit)
    if status in ("busy", "shell"):
        running = "; ".join(act.get("in_flight") or ())
        if running:
            return _one_line("→ " + running, limit)
        if status == "shell":
            # Not "in a shell": a reader took that to mean claude had exited to its
            # terminal (#188). The turn is over and a task of its own runs on (#561).
            return "a background task is running"
        return _one_line("asked: " + act.get("last_user_prompt", ""), limit)
    said = act.get("last_assistant_text", "")
    if not said and row.get("kind") == "bg":
        return "(background session)"
    mark = "⚠ " if act.get("errored") else ""
    return _one_line(f'{mark}"{said}"' if said else "", limit)


def roster(
    *,
    home: str | None = None,
    all_homes: bool = False,
    brief: bool = False,
    width: int = 110,
    json: bool = False,
    links: bool = False,
    md: bool = False,
    memory: bool = False,
):
    """Who is alive, most urgent first: waiting on you, then busy, then idle.

    `--memory` adds each session's memory (`rss_mb` in `--json`, `[512 MB]` after the row):
    the resident size of its process tree, from one `ps` call (#516).

    `--links` puts each session's claude.ai (Remote Control) link under its row, for a
    reader on a phone or in the desktop app, which have no search by name (#252), with
    its home's `link_scheme` (#563); `--md` writes it as `[name](link)`, to paste as is.

    `--brief` answers from the registry alone, without reading any transcript.
    `--all-homes` reads every home in the config file (accounts, synced machines) and
    adds a column saying which -- which is also where a session spawned under another
    account shows up.

    When any session's model is known, a column shows it (#160): the `--model` it was
    started with, or the account's default it inherited, marked `*`.

    The age after the status is how long the session has been in it. The `(HH:MM, age)`
    before a row's last words, or before the call it has in flight, is when those were
    said, from the transcript. A waiting row has no second time: it began waiting on its
    question when its status changed, so the status age already is that time. `--json`
    prints the rows, each with its time as `said_at` and `said_at_basis`.

    A session that said it can be archived (`crowsnest archivable`) is marked
    `[archivable]` when the closing check agrees, and `[said archivable; kept: ...]`
    when it keeps the session, for instance for unlanded work of its own (#303).
    `--brief` judges none. A session holding a claim on GitHub (`crowsnest claim`) is
    marked `[on owner/name#N]`, from this machine's record. A session whose standing
    watch is overdue (`crowsnest standing ls`) is marked `[watch late: NAME]`.

    A background session (`claude --bg`) that waits on you but holds no process is not in
    the registry; with no `--home`, the roster adds those from `claude agents --json`
    (of every configured local home with `--all-homes`), under the rows, with the command
    that attaches to each (#187).
    """
    # `claude agents` reads one account at a time: the default roster asks this
    # process's own, `--all-homes` asks each configured local home, and a named home keeps
    # the registry reader alone (#187, #402).
    from crowsnest import agents as _agents

    result = tools.roster(
        home=home,
        all_homes=all_homes,
        activity=not brief,
        archive=not brief,
        memory=memory,
        watches=not brief,
        background=(
            None
            if home
            else _agents.blocked_in_homes
            if all_homes
            else _agents.blocked_background
        ),
    )
    if json:
        return _json.dumps(result, indent=2)
    lines = []
    tagged = any(row.get("home") for row in result["sessions"])
    modelled = any(row.get("model") for row in result["sessions"])
    for row in result["sessions"]:
        where = f"{row['home'][:10]:<11}" if tagged else ""
        head = (
            f"{shown_status(row['status'], short=True):<8}"
            f"{_age(row['status_since']):>4}  {where}"
            f"{row['label'][:26]:<27}{row['project'][:16]:<17}"
            + (f"{_model_cell(row):<14}" if modelled else "")
        )
        detail = ""
        if not brief:
            # A registry time is the status change the age column already shows.
            registry = row.get("said_at_basis") == _said.REGISTRY
            when = "" if registry else f"{_when(row.get('said_at', ''))} "
            mark = _archive_mark(row) + _claims_mark(row) + _watch_mark(row)
            if row.get("rss_mb") is not None:
                mark += f" [{row['rss_mb']:.0f} MB]"
            room = max(20, width - len(head) - len(when) - len(mark))
            quoted = _row_detail(row, room)
            detail = mark + (when + quoted if quoted else "")
        lines.append((head + detail).rstrip())
        if links and row.get("session_url"):
            shown = row.get("session_link") or row["session_url"]
            if md:
                named = str(row.get("session_id") or "")[:8] or "session"
                shown = markdown_link(row["label"], shown, fallback=named)
            lines.append(f"{'':<8}{shown}")
    if result.get("archive_error"):
        lines.append(
            f"!! archivable marks skipped: {_one_line(result['archive_error'], 100)}"
        )
    counts = result["counts"]
    summary = ", ".join(
        f"{n} {shown_status(k, short=True)}" for k, n in counts.items() if n
    )
    lines.append(f"-- {len(result['sessions'])} live: {summary or 'none'}")
    waiting = result.get("background_blocked") or []
    if waiting:
        lines.append(
            f"!! {len(waiting)} background session(s) wait on you and hold no process "
            "(not listed above):"
        )
        for b in waiting:
            lines.append(
                f"   {b['state']:<8}{_age(b['started_at']):>4}  {b['name'][:26]:<27}"
                f"{b['attach']}"
            )
    alarm = _ledger_alarm()
    if alarm:
        lines.append(alarm)
    return "\n".join(lines)


#: How much of what keeps a self-declared done session the roster shows.
ARCHIVE_WHY_SHOWN = 60


def _archive_mark(row: dict) -> str:
    """``[archivable] `` for a session that said so and the closing check agrees (#303);
    ``[said archivable; kept: <why>] `` for one at rest that it keeps; else ``""``. A
    busy or waiting claimer shows nothing: its status already says why."""
    state = row.get("archive")
    if not state:
        return ""
    if state.get("archivable"):
        return "[archivable] "
    if row.get("status") != "idle":
        return ""
    why = _one_line(state.get("why") or "?", ARCHIVE_WHY_SHOWN)
    return f"[said archivable; kept: {why}] "


def _watch_mark(row: dict) -> str:
    """``[watch late: name] `` for a session whose standing watch is overdue (#373).

    >>> _watch_mark({'watch_overdue': ['standing-cn-mac']})
    '[watch late: standing-cn-mac] '
    >>> _watch_mark({})
    ''
    """
    late = row.get("watch_overdue") or ()
    return f"[watch late: {', '.join(late)}] " if late else ""


def _claims_mark(row: dict) -> str:
    """``[on o/r#7] `` for the issues a session holds a live claim on (ADR 0002).

    >>> _claims_mark({'claims': ['https://github.com/o/r/issues/7']})
    '[on o/r#7] '
    >>> _claims_mark({})
    ''
    """
    from crowsnest.ghclaims import parse_target

    refs = []
    for url in row.get("claims") or ():
        try:
            refs.append(parse_target(url).ref)
        except ValueError:
            continue
    return f"[on {', '.join(refs)}] " if refs else ""


def _ledger_alarm(*, config: str | None = None, ledger_dir: str | None = None) -> str:
    """One line when ledgers are not reaching their page, else ``""``.

    Silent until a ``[ledgers]`` mirror is configured; then it names how many ledgers
    changed since the last push that worked, and why the last one failed.
    """
    from crowsnest import ledger_mirror
    from crowsnest.config import ledger_settings

    try:
        mirror = ledger_settings(path=config).mirror
        if not mirror:
            return ""
        late = ledger_mirror.stale(
            mirror=mirror,
            ledger_dir=tools._configured_ledgers(ledger_dir, config=config),
        )
    except (OSError, ValueError) as e:
        return f"!! ledgers: {_one_line(str(e), 120)}"
    if not late["names"]:
        return ""
    since = (
        "never pushed" if late["never"] else f"last push {_age_of(late['last_ok'])} ago"
    )
    why = f": {_one_line(late['error'], 80)}" if late["error"] else ""
    shown = ", ".join(late["names"][:4]) + (" …" if len(late["names"]) > 4 else "")
    return (
        f"!! {len(late['names'])} ledgers not on their page ({since}{why}): {shown}"
        " -- `crowsnest ledger --push`"
    )


def _model_cell(row: dict) -> str:
    """The roster's model column: ``*`` marks one inherited from the account's settings.

    >>> _model_cell({'model': 'fable', 'model_source': 'settings'})
    'fable*'
    >>> _model_cell({'model': 'claude-opus-5-5', 'model_source': 'flag'})
    'opus-5-5'
    """
    model = row.get("model", "").removeprefix("claude-")[:12]
    return f"{model}*" if model and row.get("model_source") == "settings" else model


def serve(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    beyond_loopback: bool = False,
    allow_host: str = "",
):
    """Serve the fleet's pages live on this machine, installable as an app (#582).

    `/` is the relations page, made per request; `/annals/` is annals' own app; `/loops/`
    is the openloops dashboard, kept a minute. Open the address it prints and use the
    browser's "Install as app". It listens on loopback only and answers only requests
    naming a loopback host. Another `--host` needs `--beyond-loopback`; it then answers
    that host and the names in `--allow-host` (comma-separated), and leaves annals out,
    since nothing here asks who is reading. Needs the `local` extra (`pip install 'crowsnest[local]'`); the
    annals and loops pages need those packages.
    """
    from crowsnest import local_app

    local_app.serve(
        host=host,
        port=port,
        beyond_loopback=beyond_loopback,
        allowed_hosts=tuple(_csv(allow_host)),
        announce=lambda line: print(line, flush=True),
    )


def link(
    session: str, *, home: str | None = None, all_homes: bool = False, md: bool = False
) -> str:
    """Print SESSION's claude.ai link and its account: `<name>  <home>  <url>`.

    For finding a session by its crowsnest name from the Claude app, which has no search
    by name. A session running with the bridge off has no link, and the line says so
    (exit status 1). The link has its home's `link_scheme` (`[[homes]]`, #563), so it
    opens in the browser signed in to that account; `--md` prints `[name](link)  <home>`,
    to paste as it is.
    """
    got = tools.link(session, home=home, all_homes=all_homes)
    where = f"  {got['home']}" if got["home"] else ""
    if not got["url"]:
        print(f"{got['name']}{where}  {got['note']}")
        raise SystemExit(1)
    if md:
        return f"{got['markdown']}{where}"
    return f"{got['name']}{where}  {got['link']}"


def show(
    session: str,
    *,
    home: str | None = None,
    all_homes: bool = False,
    recent: int = 8,
    json: bool = False,
):
    """One session in full: what it was asked, what it said, what it is running now.

    `session` is a registry name, a unique prefix of one, a session-id prefix, or a pid;
    with `--all-homes`, `name@home` picks one home.
    """
    result = tools.show(session, home=home, all_homes=all_homes, recent=recent)
    if json:
        return _json.dumps(result, indent=2)
    s, act = result["session"], result["activity"]
    since = _age(s["status_since"])
    out = [
        f"# {s['label']}  ({shown_status(s['status'])} for {since}"
        + (f", {s['waiting_for']}" if s["waiting_for"] else "")
        + ")"
    ]
    out.append(
        f"pid {s['pid']} · session {s['session_id'][:8]} · {s['cwd']}"
        + (f" · home {s['home']}" if s.get("home") else "")
        + (f" · branch {act['git_branch']}" if act["git_branch"] else "")
        + (" · remote control on" if s["remote_control"] else "")
    )
    if held := result.get("memory"):
        used = f"{held['used'] / 1024**3:.1f} of " if "used" in held else ""
        out.append(f"memory: {used}{held['limit'] / 1024**3:.1f} GB (its limit)")
    if act["pending_question"]:
        out += ["", "## Waiting on you", act["pending_question"]]
    if act["in_flight"]:
        out += ["", "## In flight", *[f"- {t}" for t in act["in_flight"]]]
    out += [
        "",
        f"## Last asked ({_local(act['last_prompt_at'])})",
        act["last_user_prompt"] or "(none in the tail)",
    ]
    out += [
        "",
        f"## Last said ({_local(act['last_text_at'])})",
        act["last_assistant_text"] or "(none in the tail)",
    ]
    if act["recent_tools"]:
        out += ["", "## Recent tools", *[f"- {t}" for t in act["recent_tools"]]]
    if result.get("links"):
        out += [
            "",
            "## References",
            *[
                f"- [{link['text'] or link['url']}]({link['url']})  ({link['type']})"
                for link in result["links"]
            ],
        ]
    flags = [k for k in ("turn_open", "errored") if act[k]]
    if flags or not act["tail_complete"]:
        out += [
            "",
            "flags: "
            + ", ".join(flags + ([] if act["tail_complete"] else ["tail only"])),
        ]
    floor = "" if act["tail_complete"] else "at least "
    out += ["", f"turns: {floor}{act['tail_turns']}"]
    return "\n".join(out)


def turns(
    session: str,
    *,
    last: int = 5,
    before: int | None = None,
    home: str | None = None,
    all_homes: bool = False,
    json: bool = False,
):
    """The last few turns of a session, oldest first. `--before N` pages back from turn N."""
    # The parser reads `int | None` (CLI_CONVENTION resolves the hints); a direct caller
    # may still hand over the text typed (#63), so coerce it here too.
    before = int(before) if before is not None else None
    result = tools.turns(
        session, last=last, before=before, home=home, all_homes=all_homes
    )
    if json:
        return _json.dumps(result, indent=2)
    out = [f"# {result['session']['label']} — turns"]
    for t in result["turns"]:
        out += [
            "",
            f"## turn {t['index']}  ({_local(t['prompt_at'])})",
            f"> {t['prompt']}",
        ]
        if t["tools"]:
            out.append(
                f"tools ({len(t['tools'])}): "
                + "; ".join(t["tools"][:8])
                + (" …" if len(t["tools"]) > 8 else "")
            )
        out.append(t["reply"] or "(no final text)")
    if not result["turns"]:
        out.append("(no turns)")
    return "\n".join(out)


#: What a node's status looks like in the text tree. The page has colour; a terminal has
#: eight characters, and they have to survive being read on a phone over ssh.
#: How wide the name column is in the text tree, stem included. A deep tree eats into it,
#: so it is a floor rather than a width: the name is the address you type into
#: `crowsnest show`, and truncating it would cost more than a ragged column.
_LINEAGE_NAME_COLUMN = 34

#: What a node's status looks like in the text tree. The page has colour; a terminal has
#: eight characters, and they have to survive being read on a phone over ssh.
_LINEAGE_MARKS = {
    "waiting": "! waiting",
    "busy": "> busy",
    "shell": "> bg task",
    "idle": ". idle",
    "gone": "x gone",
}


def _lineage_lines(found: dict) -> list[str]:
    """One indented line per node, depth-first, children in name order."""
    by_name = {n["name"]: n for n in found["nodes"]}
    out: list[str] = []

    def walk(node_name: str, pad: str, last: bool, top: bool) -> None:
        node = by_name.get(node_name)
        if node is None:
            return
        stem = "" if top else f"{pad}{'`-- ' if last else '|-- '}"
        mark = _LINEAGE_MARKS.get(node["status"], f"? {node['status']}")
        guess = " ~" if node["confidence"] == "inferred" else ""
        room = max(0, _LINEAGE_NAME_COLUMN - len(stem) - len(node["name"]))
        where = node["project"] or ""
        out.append(f"{stem}{node['name']}{' ' * room} {mark:<10}{where}{guess}".rstrip())
        kids = node["children"]
        below = pad if top else pad + ("    " if last else "|   ")
        for i, kid in enumerate(kids):
            walk(kid, below, i == len(kids) - 1, False)

    for i, root in enumerate(found["roots"]):
        walk(root, "", i == len(found["roots"]) - 1, True)
    return out


def relations(
    *,
    home: str | None = None,
    all_homes: bool = False,
    page: str = "",
    entry: str = "",
    since: str = "",
    json: bool = False,
):
    """What relates to what: the sessions, the places they work in and what they refer to,
    as one typed graph, with who waits on you, who started whom and who messaged whom.

    Prints how many nodes and links of each kind there are. `--json` prints the whole
    document: nodes and links, each link saying how it is known (recorded, observed,
    inferred) and, when a rule derived it, through which nodes. `--page FILE` writes the
    relations page instead: one self-contained HTML file with an inbox of what waits on
    you, a map, and a board of places. `--entry inbox|map|board` chooses what
    that page opens on, and `--since 3d` how far back messages are read; both default to
    the config file's `[relations]` table, which can also have `crowsnest publish` send
    the page beside the report (`to = "..."`, or a `command`) and name links to your other pages
    (`[relations.nav]`).
    """
    read = {"since": since} if since else {}
    if page:
        made = tools.relations_page(
            home=home, all_homes=all_homes, entry=entry or None, **read
        )
        path = Path(page).expanduser()
        path.write_text(made["html"], encoding="utf-8")
        nodes = sum(made["counts"]["nodes"].values())
        links = sum(made["counts"]["links"].values())
        return f"wrote the relations page ({nodes} nodes, {links} links, as of {made['made_at']}) to {path}"
    doc = tools.relations(home=home, all_homes=all_homes, **read)
    if json:
        return _json.dumps(doc, indent=2, ensure_ascii=False)
    counts, types = doc["graph"]["counts"], doc["graph"]["types"]["link"]
    lines = [f"as of {doc['graph']['as_of']}", "", "nodes"]
    lines += [f"  {n:>5}  {kind}" for kind, n in sorted(counts["nodes"].items())]
    lines += ["", "links"]
    for kind, n in sorted(
        counts["links"].items(), key=lambda kv: (types[kv[0]]["how"], kv[0])
    ):
        lines.append(
            f"  {n:>5}  {kind:<16} {types[kind]['how']:<8} {types[kind]['says']}"
        )
    for left in doc["graph"]["skipped"]:
        lines.append(
            f"  not paired: {left['rule']} through {left['node']} ({left['fanout']} members)"
            if "fanout" in left
            else f"  cut short: {left['rule']} after {left['depth'] + 1} steps, from "
            f"{left['node']}"
            + (f" and {left['nodes'] - 1} more" if left["nodes"] > 1 else "")
        )
    return "\n".join(lines)


def lineage(
    *,
    home: str | None = None,
    all_homes: bool = False,
    backfill: bool = False,
    dry_run: bool = False,
    json: bool = False,
):
    """Who started whom: the live sessions as a spawn tree, roots first.

    A session records its own children from now on, so the tree fills in as sessions are
    spawned. `--backfill` recovers what older sessions left behind, by scanning every
    transcript on this machine for the `crowsnest spawn` commands that created them, and
    writes what it finds into the event log so it is there next time. That is inference,
    marked `~` in the tree; run it once. `--dry-run` says what it would add and writes
    nothing.
    """
    import json as _json

    if backfill:
        done = tools.backfill_lineage(home=home, all_homes=all_homes, write=not dry_run)
        if json:
            return _json.dumps(done, indent=2)
        found = done["graph"]
        verb = "would add" if dry_run else "added"
        head = [
            (
                f"backfill: {done['found']} spawn command(s) in transcripts, "
                f"{verb} {done['added']}, skipped {done['skipped']}"
            )
        ]
    else:
        found, head = tools.lineage(home=home, all_homes=all_homes), []
        if json:
            return _json.dumps(found, indent=2)
    counts = found["counts"]
    tail = [
        "",
        (
            f"{counts['nodes']} session(s), {counts['edges']} edge(s), "
            f"{counts['roots']} root(s), {counts['orphans']} orphan(s), "
            f"{counts['gone']} parent(s) no longer alive"
        ),
    ]
    if not found["nodes"]:
        return "\n".join([*head, "nothing alive"])
    return "\n".join([*head, *_lineage_lines(found), *tail])


#: What each triage group is called on one line of a terminal, and in which order.
_TRIAGE_HEADINGS = (
    ("needs_you", "NEEDS YOU"),
    ("safe_to_close", "SAFE TO CLOSE"),
    ("working", "WORKING"),
    ("assistant", "ASSISTANTS — embedded in an application, never waiting on you"),
    ("unclassified", "UNCLASSIFIED — has not said where it stands"),
)


def _triage_line(row: dict, *, group: str, why: str) -> str:
    """One triage item as the Markdown line a watcher relays: the time its words were
    said in bold, the session name in bold, then the project and age, a colon, the
    reason. Unknown reads `**time unknown**`; an unclassified item has no time at all."""
    verdict = row["verdict"]
    name = f"**{row['label']}**"
    reason = _one_line(f"{why}{verdict['reason']}", 160)
    if group == "unclassified":
        return f"{name} ({row['project']}): {reason}"
    parts = _said_parts(verdict["said_at"])
    if parts is None:
        return f"**time unknown** {name} ({row['project']}): {reason}"
    when, age = parts
    return f"**{when}** {name} ({row['project']}, {age}): {reason}"


def digest(
    *,
    home: str | None = None,
    all_homes: bool = False,
    finished: bool = False,
    refresh: bool = False,
    cards: bool = False,
    out: str = "",
) -> str:
    """What you have to do, as Markdown: one card per ask, deduplicated by issue.

    The sessions `triage` marks *needs you*, regrouped by what they ask: (1) the ones
    blocked on an open prompt, (2) one card per open issue or pull request their asks
    name, with every session waiting on it, (3) asks that name no open issue, (4) with
    `--finished`, the reaper's close line for the finished sessions (slower: it reads
    git), and (5), folded, the rows that ask for nothing or whose issues are all closed.
    Issue states come from the refs store `crowsnest publish --refs` fills; `--refresh`
    asks GitHub first about the repositories the asks name (one listing each), and
    without it an issue whose state is unknown counts as open. `--cards` also makes, for
    the issues with the most sessions waiting, what to do, the recommendation and the
    command copied from the issue (`gh` and a local `claude -p`, cached until the issue
    or the asks change). `--out PATH` writes the
    file, replacing it (then `annals publish PATH`, or any publisher).
    """
    text = tools.digest(
        home=home,
        all_homes=all_homes,
        with_finished=finished,
        refresh=refresh,
        cards=cards,
    )["markdown"]
    return _written(text, out)


def _written(text: str, out: str) -> str:
    """``text``, or, with ``--out PATH``, the line that says it was written there."""
    if not out:
        return text
    target = Path(out).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return f"wrote {target} ({len(text.splitlines())} lines; replaces any earlier copy)"


def day(
    *,
    since: str = "today",
    until: str = "",
    mirrors: str = "",
    github: bool = False,
    json: bool = False,
    out: str = "",
) -> str:
    """What your sessions did since a time, as Markdown: shipped, left open, decided.

    `crowsnest day`, `crowsnest day --since 24h`, `--since 2026-11-13 --until 2026-11-14`.
    Read from the ledgers written in the window: this machine's, and every machine's that
    pushes its ledgers here (`--mirrors DIR`, else `[ledgers] mirrors` in the config
    file). `--github` adds your pull requests that were merged and the issues you opened,
    private repositories' too (two `gh` searches). `--json` prints the records, `--out PATH`
    writes the page, replacing it. `today`, and a time without a zone, are on this
    machine's clock.
    """
    import json as _json

    got = tools.day(since, until=until, mirrors=mirrors or None, github=github)
    text = _json.dumps(got["found"], indent=2) if json else got["markdown"]
    return _written(text, out)


def _landers_lines(landers: Mapping) -> list[str]:
    """What ``triage`` says of :func:`crowsnest.tools.stopped_landers`, if anything."""
    from crowsnest.queues import line

    out = []
    if stopped := landers.get("stopped"):
        out.append(f"\nLANDERS THAT STOPPED ({len(stopped)}): what they hold waits")
        out += [f"  {line(doc)}" for doc in stopped]
    if unread := landers.get("unread"):
        out.append(f"\nLANDERS NOT CHECKED ({len(unread)}): they may run elsewhere")
        out += [f"  {doc.get('name')}: {doc.get('located_error')}" for doc in unread]
    if landers.get("error"):
        out.append(f"\nLANDERS NOT CHECKED: {landers['error']}")
    return out


def triage(
    *,
    home: str | None = None,
    all_homes: bool = False,
    quiet: bool = False,
    json: bool = False,
    plain: bool = False,
    history: str = "",
):
    """What needs you, what is safe to close, what is still working.

    The three-line answer to "where are we", read from each session's ledger and its live
    status. A session that has not said where it stands is reported as `unclassified`
    rather than guessed into "safe to close" -- closing a terminal on unfinished work is
    the expensive mistake, and `--quiet` hides that group when you already know.

    Each item is a Markdown line in the shape every message about a session takes: the
    time its words were said in bold, the session name in bold, a colon, then one line --
    `**14:02** **shipper** (proj, 2h): [question] Squash or rebase?` -- so a watcher can
    relay it as it is. An unclassified item quotes nobody, so it carries no time.
    `--plain` prints the aligned columns instead; `--json` the rows.

    `--history SINCE` (`7d`, `24h`, `all`) shows instead how the unclassified share went,
    per day: the guard's history keeps the group counts each tick (`guard tick` with
    `[guard] resources = true`), so sessions that stop saying where they stand show as
    a rising share rather than as verdicts quietly losing their value (#599).

    A merge lander that is switched on while nothing ticks it is said last: the changes
    handed to it wait, and no session says so (#655).
    """
    import json as _json

    if history:
        if home or all_homes or quiet or plain:
            raise ValueError(
                "--history reads the guard's history, kept per machine: it takes "
                "only --json"
            )
        return _triage_history(history, json=json)
    found = tools.triage(home=home, all_homes=all_homes, landers=tools.stopped_landers)
    if json:
        return _json.dumps(found, indent=2)
    out = []
    for group, heading in _TRIAGE_HEADINGS:
        rows = found["groups"][group]
        if quiet and group == "unclassified":
            out.append(f"\n{heading}: {len(rows)}")
            continue
        out.append(f"\n{heading} ({len(rows)})")
        for row in rows:
            verdict = row["verdict"]
            why = f"[{verdict['why']}] " if verdict["why"] else ""
            # The reason's own time, from its source. An unclassified reason quotes nobody:
            # it is crowsnest saying the session has not said.
            if plain:
                when = "" if group == "unclassified" else f"{_when(verdict['said_at'])} "
                detail = _one_line(f"{when}{why}{verdict['reason']}", 88 + len(when))
                out.append(f"  {row['label'][:26]:<27}{row['project'][:14]:<15}{detail}")
                continue
            out.append(_triage_line(row, group=group, why=why))
        if not rows:
            out.append("  (none)")
    counts = found["counts"]
    wants = ", ".join(
        f"{counts[f'needs_you_{why}']} to {verb}"
        for why, verb in (
            ("decision", "decide"),
            ("action", "do"),
            ("question", "answer"),
        )
        if counts.get(f"needs_you_{why}")
    )
    out.append(
        f"\n-- {counts['needs_you']} need you"
        + (f" ({wants})" if wants else "")
        + f", {counts['safe_to_close']} safe to close, {counts['working']} working, "
        f"{counts['unclassified']} unclassified"
    )
    out += _landers_lines(found.get("landers") or {})
    return "\n".join(out).lstrip("\n")


def groups(
    *,
    by: str = "theme",
    home: str | None = None,
    all_homes: bool = False,
    json: bool = False,
):
    """Every live session under a theme or a project, as the page's board groups them.

    Themes come from the `[themes]` table in the config file, then are inferred: the
    repository's owner, the session that started it, what its references point at, else
    `unthemed`. `--by project` groups by repository instead, and `--by session` puts each
    session under the live one that started it. `crowsnest synopsis NAME` says what is up
    in one group.
    """
    import json as _json

    found = tools.groups(by=by, home=home, all_homes=all_homes)
    if json:
        return _json.dumps(found, indent=2)
    out = []
    for group in found["groups"]:
        how = (
            f"  [{group['how']}: rule {', '.join(map(str, group['rules']))}]"
            if group["how"]
            else ""
        )
        out.append(f"{group['name']} ({len(group['sessions'])}){how}")
        out.extend(f"  {tag}" for tag in group["sessions"])
    return "\n".join(out)


def synopsis(
    group: str,
    *,
    by: str = "theme",
    home: str | None = None,
    all_homes: bool = False,
    ledger_dir: str | None = None,
    json: bool = False,
):
    """A few lines on one group from `crowsnest groups`: what needs you, then what is
    working, what finished and what has not said, each with when it was said.

    `--by session` groups a session with the ones it started (`project`, `theme` as in
    `crowsnest groups`). Built from the sessions' ledgers and asks, never a transcript.
    """
    import json as _json

    found = tools.synopsis(
        group, by=by, home=home, all_homes=all_homes, ledger_dir=ledger_dir
    )
    if json:
        return _json.dumps(found, indent=2)
    head = f"# {found['group']} ({len(found['sessions'])} sessions, by {found['by']})"
    body = [f"{_when(line['said_at'])} {line['text']}" for line in found["lines"]]
    return "\n".join([head, *(body or ["nothing to say"])])


def handoff(
    *,
    home: str | None = None,
    all_homes: bool = False,
    ledger_dir: str | None = None,
    out: str = "",
    json: bool = False,
):
    """The page a fresh watcher starts from: what needs you, who is alive with which
    brief, and the watch filter, from files rather than a session's memory.

    `--out FILE` writes it there (Markdown) and prints the path; otherwise it prints it.
    Replacing a long-lived watcher is then: `crowsnest handoff --out FILE`, start the new
    one, and have it read FILE first.
    """
    import json as _json

    found = tools.handoff(home=home, all_homes=all_homes, ledger_dir=ledger_dir)
    if json:
        return _json.dumps(found, indent=2)
    page = _handoff_page(found)
    if not out:
        return page
    target = Path(out).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page, encoding="utf-8")
    return f"wrote {target}"


def _handoff_page(found: dict) -> str:
    """:func:`tools.handoff`'s dict as Markdown, one line per item, no hard wraps."""
    lines = [f"# Handoff {_when(found['made_at'])}", ""]
    asks = found["needs_you"]
    lines.append(f"## Needs you ({len(asks)})")
    lines += [
        f"- {_when(a['said_at'])} **{a['session']}**: {a['text']}" for a in asks
    ] or ["- nothing"]
    sessions = found["sessions"]
    lines += ["", f"## Sessions ({len(sessions)} live)"]
    for s in sessions:
        head = " · ".join(
            p for p in (shown_status(s["status"]), s["project"], s["model"]) if p
        )
        brief = s["brief"]
        said = f" — brief: {brief['head']}" if brief.get("head") else ""
        refs = f" ({', '.join(brief['refs'])})" if brief.get("refs") else ""
        lines.append(f"- **{s['session']}** {head}{said}{refs}")
    kinds = found["watch"]["kinds"]
    mute = found["watch"]["mute"]
    lines += [
        "",
        "## Watch filter",
        f"- kinds: {', '.join(kinds) if kinds else 'all'}",
        f"- mute: {', '.join(mute) if mute else 'none'}",
        *(
            f"- {key}: {', '.join(f'`{p}`' for p in found['watch'][key])}"
            for key in ("drop", "keep")
            if found["watch"].get(key)
        ),
        "",
        "Each session's ledger: `crowsnest ledger <name>`.",
    ]
    return "\n".join(lines) + "\n"


#: How an ask's state reads, what waits first. Never "nothing waits on you": the reading can miss one.
_ASK_STATES = {
    "open": "Waits on you since {since}",
    "unsure": "May still wait on you, asked {last}",
    "answered": "You answered at {settled}",
    "settled": "Settled {settled}: what it names is closed",
}


def second_yeses(*, hours: float = 24.0, json: bool = False):
    """Where a session asked you again for a yes you gave elsewhere, in the last HOURS.

    One line per ask, `SESSION  HH:MM UTC  TEXT`: a session asking you to type, in that
    session, a yes you already gave (by voice to your assistant, in a marked message),
    from what each live session told you (`crowsnest told`). Exits 1 when it finds one,
    so a schedule can say so before you meet it; `none in the last N h (M sessions)`
    and 0 otherwise. `--json` prints `{since_hours, sessions, found, failed}`.
    """
    got = tools.second_yeses(hours=float(hours))
    if json:
        print(_json.dumps(got, ensure_ascii=False))
    else:
        lines = [
            f"{f['name'] or f['session'][:8]}  {f['last'][11:16]} UTC  "
            + " ".join(f["text"].split())[:160]
            for f in got["found"]
        ]
        lines += [f"(not read: {f['session'][:8]}: {f['why']})" for f in got["failed"]]
        print(
            "\n".join(lines)
            or f"none in the last {got['since_hours']:g} h ({got['sessions']} sessions)"
        )
    if got["found"]:
        raise SystemExit(1)


def told(
    session: str,
    *,
    home: str | None = None,
    all_homes: bool = False,
    hours: float = tools.DFLT_TOLD_HOURS,
    only: str = "",
    here: bool = False,
    json: bool = False,
):
    """What one session told you, newest first, with its asks on top.

    An ask said many times is listed once, with how often and since when. `--only` keeps
    one kind of message: `asks`, `answers`, `recaps` or `write-backs`. `--here` does not
    look for your answers in other sessions, which is quicker. `session` is named as for
    `crowsnest show`.
    """
    from crowsnest.told import FILTERS

    if only and only not in FILTERS:
        raise ValueError(f"--only is one of {', '.join(FILTERS)}")
    result = tools.told(
        session,
        home=home,
        all_homes=all_homes,
        hours=float(hours),
        said_elsewhere={} if here else None,
    )
    found = result["log"]
    rows = [m for m in found["messages"] if not only or FILTERS[only](m)]
    if json:
        return _json.dumps({**result, "log": {**found, "messages": rows}}, indent=2)
    out = [f"# {result['session']['label']}, the last {float(hours):g} h"]
    order = list(_ASK_STATES)
    for ask in sorted(found["asks"], key=lambda a: order.index(a["state"])):
        words = _ASK_STATES[ask["state"]].format(
            since=_local_day(ask["since"]),
            last=_local_day(ask["last"]),
            settled=_local_day(ask["settled_at"]),
        )
        if ask["state"] == "unsure" and ask["typed_after"]:
            words += f"; you typed here at {_local_day(ask['typed_after'])}"
        times = len(ask["said_in"])
        again = f" (asked {times} times)" if times > 1 else ""
        out.append(f"- {words}{again}: {_one_line(ask['text'], 200)}")
        out.extend(f"    {way}" for way in (*ask["replies"], *ask["commands"]))
        out.extend(f"    also: {_one_line(text, 160)}" for text in ask["also"])
    if not any(a["state"] in ("open", "unsure") for a in found["asks"]):
        until = _local_day(found["read_to"]) if found["read_to"] else "now"
        out.append(f"No open ask found, read up to {until}. This reading can miss one.")
    if older := result["older"]:
        out.append(f"{older} older may still wait: --hours reads further back.")
    for m in rows:
        out.append(f"\n{_local_day(m['at'])}")
        for part in m["parts"]:
            about = f" [{part['about']}]" if part["about"] else ""
            out.append(f"{part['part']}{about}: {part['text']}")
    if not rows:
        out.append(f"\nNo {only or 'messages'} in the last {float(hours):g} h.")
    return "\n".join(out)


def questions(
    *,
    home: str | None = None,
    all_homes: bool = False,
    unanswered: bool = False,
    unread: bool = False,
    json: bool = False,
):
    """What you asked your sessions in the last two weeks, and what each answered.

    Newest first, one line per question: when, the session, the question, and the first
    words of the answer (`--unanswered` for those no turn answered). `--unread` keeps
    the answers probably unread (nothing typed after it, and not marked Seen, Later or
    Done) and prints only short forms: the question's and the answer's gists, never the
    reply. `--json` gives each row whole, with the message it was in, the full reply and
    `probably_unread`.
    """
    import json as _json

    found = tools.questions(
        home=home, all_homes=all_homes, unanswered=unanswered, unread=unread
    )
    if json:
        return _json.dumps(found, indent=2)
    out = []
    for row in found["questions"]:
        when = _when(row["asked_at"])
        if unread:
            asked = row.get("q_gist") or row["question"]
            said = row.get("a_gist") or "(no short form of the answer yet)"
        else:
            asked = row["question"]
            said = row["answer"] if row["answer"] else f"({row['state']})"
        out.append(f"{when} {row['label'][:20]:<21}{_one_line(asked, 70)}")
        out.append(f"{'':>{len(when) + 22}}-> {_one_line(said, 70)}")
    counts = found["counts"]
    out.append(
        f"-- {counts.get('asked', 0)} asked, {counts.get('unanswered', 0)} unanswered, "
        f"{counts.get('pending', 0)} still running, "
        f"{counts.get('probably_unread', 0)} answers probably unread"
    )
    return "\n".join(out)


def item(item_id: str, *, home: str | None = None, json: bool = False):
    """One inbox item by its id: a question you asked with its answer, or a session's ask.

    ITEM_ID is what *Copy reference* on a row of the relations page gives (the id, or
    its first eight characters or more). Prints who, when, the full question and answer
    (or what the session asks), its labels and where to open it; `--json` gives the
    record whole. Every home is searched unless `--home` names one.

    What it prints is your own sessions' text: keep it out of public issues and commits.
    """
    import json as _json

    try:
        found = tools.item(item_id, home=home)
    except (KeyError, ValueError) as exc:
        raise SystemExit(f"crowsnest item: {exc.args[0] if exc.args else exc}") from None
    if json:
        return _json.dumps(found, indent=2)
    lines = [f"{found['kind']} {found['item']}", f"session: {found['session']}"]
    if found["kind"] == "answer":
        lines += [
            f"asked: {_when(found['asked_at'])}",
            f"answered: {_when(found['answered_at']) if found['answered_at'] else '(' + (found['state'] or 'no answer yet') + ')'}",
            "",
            "Question:",
            found["question"],
            "",
            "Answer:",
            found["answer"] or f"({found['state'] or 'no answer yet'})",
        ]
    else:
        said = f" ({_when(found['said_at'])})" if found.get("said_at") else ""
        lines += [
            f"status: {found['status']}{said}",
            "",
            "Asks:",
            found["ask"] or "(nothing now)",
        ]
    lines.append("")
    if found["labels"]:
        lines.append("labels: " + ", ".join(found["labels"]))
    if found["url"]:
        lines.append(f"open: {found['url']}")
    return "\n".join(lines).rstrip() + "\n"


def report(
    *,
    out: str | None = None,
    home: str | None = None,
    all_homes: bool = False,
    fragment: bool = False,
    interactive: bool = False,
    no_triage: bool = False,
    no_lineage: bool = False,
    ledger_dir: str | None = None,
    tz: str | None = None,
    plain: bool = False,
    open_helper: bool = False,
    console_url: str | None = None,
    owed: bool = False,
    blocked: bool = False,
):
    """Render the roster as one phone-readable HTML page: no stylesheet, script, or
    request to anywhere.

    Every row shows when the words it quotes were said, from their source, and says
    *stale* once that is older than the config file's `[attention] stale_after` (default
    24h). `--tz Europe/Paris` shows the times in that zone rather than this machine's.

    Writes to `--out FILE`, or prints to stdout so you can pipe it:
    `crowsnest report > roster.html`. `--all-homes` reads every home in the config file
    (accounts, synced machines); each row shows which when it does not match `home`.
    `--fragment` leaves out the document wrapper, which is what publishing the page as
    a claude.ai artifact wants (the publisher wraps it itself). `--interactive` adds the
    console: Recap, Ask, Tell and Start work here on each row, and on a triaged page Seen,
    Later, Done and Note too, Seen above on the registers, a Refresh, and a live status
    chip per row read from the page's `live/roster` document (`crowsnest live`). It works
    when the page is published with the `db` capability; without it the page is the
    static one. `--console-url /api/crowsnest` points the console at a store your own
    server keeps behind your login instead (`crowsnest courier` carries it, no LLM).

    The page leads with what needs you and what is safe to close, read from each session's
    ledger. `--no-triage` renders the older page, organised by status alone, which is also
    what you get from a session that keeps no ledger. `--ledger-dir` reads them elsewhere.

    It ends with the spawn forest, drawn: who started whom, as inline SVG with the layout
    computed here rather than by a script. `--no-lineage` leaves it out, which also skips
    the one `ps` the page runs.

    What you marked shows too (`crowsnest seen|later|done|note`): seen rows dimmed below
    the rest of their register, rows put off folded into a closed *Later* block, rows
    handled and unchanged since left out and counted at the foot, and the title counting
    what is new in *Needs you*; a closed *Review* block at the very foot gathers what has sat
    too long, under the `[attention]` table's thresholds. `--plain` leaves all of that out,
    for a copy to share.

    Every link opens in a new tab. `--open-helper` adds one small script for a page you
    open in a browser: set which browser each account is signed in to ("Where sessions
    open", at the foot; kept in that browser) and a session of another account has its
    link copied for you to paste there; a session with no link gets a button that copies
    its `crowsnest open` command. `crowsnest publish` and `--interactive` always add it.

    `--owed` adds an *Owed* register (the open manual-task issues, as openloops lists them)
    and `--blocked` a *Free to proceed* register (issues whose `blocked_by` issues are
    closed, as openloops resolves them). Both call GitHub through `gh`, so both are off by
    default, the page says when it fetched and that this costs network calls, and what
    openloops could not resolve reads `?`. Without them the page is exactly as before.
    """
    result = tools.report(
        home=home,
        all_homes=all_homes,
        triage=not no_triage,
        with_lineage=not no_lineage,
        row_context=_row_context(ledger_dir),
        fragment=fragment,
        interactive=interactive,
        tz=tz,
        plain=plain,
        open_helper=open_helper,
        console=console_url or None,
        owed=owed,
        blocked=blocked,
    )
    if not out:
        return result["html"]
    path = Path(out).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result["html"], encoding="utf-8")
    return f"wrote {len(result['html'].encode('utf-8'))} bytes to {path}"


def publish(
    *,
    to: str | None = None,
    home: str | None = None,
    all_homes: bool = False,
    ledger_dir: str | None = None,
    tz: str | None = None,
    plain: bool = False,
    console_url: str | None = None,
    refs: bool = False,
    actions: bool = False,
    owed: bool = False,
    blocked: bool = False,
    questions: bool = False,
) -> str:
    """Render the report page and send it where you can open it from a phone.

    `--to` is a local path (written atomically, e.g. a synced folder) or `host:path`
    (rsync over ssh, never prompting). Without it, the config file's `[publish]` table
    says where: `to = "..."`, or `command = ["...", "{page}", ...]` for any other route.
    Run it from cron, launchd or a systemd timer and the page stays as fresh as that
    schedule, with no Claude session awake. The page names your sessions and quotes what
    they said, so send it only where you alone can read it.

    `--console-url` (or `console = "..."` in `[publish]`) is the base URL of a store the
    destination serves behind your login: the page then carries the console's buttons,
    and `crowsnest courier` carries what they write. `--console-url ""` publishes the
    static page whatever the config file says.

    The relations page (`crowsnest relations --help`) goes out on the same run when the
    config file's `[relations]` table says where: `to = "..."`, or a `command`.

    `--refs` (or `refs = true` in `[publish]`) first asks GitHub, through the `gh` CLI, what
    the referenced issues and pull requests are now, a few repositories per run: each row
    then lists its open references first with their titles, and its closed ones muted.

    `--actions` (or `actions = true` in `[publish]`) writes a few generated action lines
    per run, with `claude -p` and the cheapest model: each Needs-you row then leads with
    what you must do, in at most eight words, labelled *generated*.
    `--owed` (or `owed = true` in `[publish]`) adds an *Owed* register after *Needs you*:
    the open manual-task issues openloops lists (`ol owed`), one tap each to open them.
    `--blocked` (or `blocked = true`) adds *Free to proceed* after it: the issues waiting on
    another, `ready` once every blocker is closed (`ol blocked`). Either reaches GitHub.
    `--questions` (or `questions = true` in `[publish]`) adds *Your questions*: what you
    asked your sessions in the last two weeks, each with its answer, read or unread.

    When the config file has a `[ledgers]` table with a `mirror`, every run first pushes
    this machine's ledger folder there (newer wins, nothing deleted), so the ledgers' page
    stays as fresh as this schedule without any session publishing its own.

    One publish runs at a time: while one holds the lock, another prints `skipped: ...`
    and exits 0, so a scheduler's next tick never piles on a slow run (#226). Run
    `crowsnest courier` as its own job, so a slow publish never holds it up.
    """
    from crowsnest.paths import data_dir
    from crowsnest.publish import PUBLISH_LOCK, try_lock

    # One publish at a time (#226): a tick that starts while a slow one runs skips itself
    # rather than piling a second render and upload on a machine that is already late.
    with try_lock(data_dir() / "publish" / PUBLISH_LOCK) as taken:
        if not taken:
            return "skipped: another publish is still running"
        return _publish_locked(
            to=to,
            home=home,
            all_homes=all_homes,
            ledger_dir=ledger_dir,
            tz=tz,
            plain=plain,
            console_url=console_url,
            refs=refs,
            actions=actions,
            owed=owed,
            blocked=blocked,
            questions=questions,
        )


def _publish_locked(
    *,
    to: str | None,
    home: str | None,
    all_homes: bool,
    ledger_dir: str | None,
    tz: str | None,
    plain: bool,
    console_url: str | None,
    refs: bool,
    actions: bool,
    owed: bool,
    blocked: bool,
    questions: bool,
) -> str:
    """The body of :func:`publish`, run while its lock is held."""
    import time

    began = time.monotonic()
    try:  # the ledgers never stop the page: a failure is said, and the roster flags it
        pushed = tools.push_ledgers(ledger_dir=ledger_dir)
    except (OSError, ValueError) as e:
        pushed = {"ok": False, "error": f"ledger push: {e}"}
    if pushed and not pushed["ok"]:
        print(f"crowsnest: {pushed['error']}", file=sys.stderr)
    ledgers_took = time.monotonic() - began
    result = tools.publish(
        to=to,
        home=home,
        all_homes=all_homes,
        tz=tz,
        plain=plain,
        row_context=_row_context(ledger_dir),
        console=console_url,
        refs=refs or None,
        actions=actions or None,
        owed=owed or None,
        blocked=blocked or None,
        questions=questions or None,
    )
    # A generated line that failed is said, not swallowed: under a scheduler it is most
    # often a `claude` its PATH cannot find (set `claude_bin` in the config file).
    failed = {
        k: v.get("failed") for k, v in result["generated"].items() if v.get("failed")
    }
    if failed:
        said = ", ".join(f"{n} {kind}" for kind, n in failed.items())
        print(
            f"crowsnest: generating failed ({said}); is `claude` on this PATH? "
            "set claude_bin in the config file",
            file=sys.stderr,
        )
    spent = result.get("generation_budget") or {}
    if spent.get("skipped"):
        # Said, so the page's missing lines are explained in the scheduler's log (#221).
        why = spent.get("unavailable") or f"the {spent['budget_s']:.0f}s budget was spent"
        print(
            f"crowsnest: skipped {spent['skipped']} generated lines this run ({why})",
            file=sys.stderr,
        )
    logs = result.get("logs") or {}
    if logs.get("error"):
        print(f"crowsnest: the logs were not sent: {logs['error']}", file=sys.stderr)
    if logs.get("skipped"):
        print(f"crowsnest: the logs were not sent: {logs['skipped']}", file=sys.stderr)
    if logs.get("failed"):
        print(
            f"crowsnest: {len(logs['failed'])} logs kept as they were "
            f"({', '.join(logs['failed'][:3])})",
            file=sys.stderr,
        )
    if logs.get("waiting"):
        print(f"crowsnest: {logs['waiting']} logs wait for the next run", file=sys.stderr)
    from crowsnest.publish import span

    took = f" in {span(result['seconds'])}" if "seconds" in result else ""
    # Each phase's time, so a slow one is named in the scheduler's log (#226).
    phases = f" (ledgers {span(ledgers_took)})" if pushed is not None else ""
    beside = "".join(
        f"\n  the {page} page: {result[page]['bytes']} bytes to {result[page]['to']}"
        for page in ("relations", "questions")
        if result.get(page)
    )
    return f"published {result['bytes']} bytes to {result['to']}{took}{phases}{beside}"


def usage(
    *,
    profile: str | None = None,
    all: bool = False,
    json: bool = False,
    snippet: bool = False,
    usage_dir: str | None = None,
    window: int | None = None,
    probe: bool = False,
) -> str:
    """The weekly usage a token burn paces on, read from the status-line log (#207).

    `crowsnest usage` prints one line for the current account: the weekly percentage
    (the max over the last readings of the current week, never the last line alone, so
    the log's stale lines do not flap it; after an early reset, what the new week has
    climbed to), `five_hour` (or `absent`, which is what every
    payload logged so far shows), the reset time with the hours left, and the age of the
    newest reading. The log advances only while a session of that account renders its
    status line, so an old reading says so. A reading that fell with the reset time
    unchanged is flagged as a suspected off-cycle reset; say it was one in
    `<profile>.reset.json` beside the log, `{"reset_at": "2026-12-05 14:50"}` in local
    time, and the new week is read from there, whatever old sessions go on showing.

    `--profile P` names an account (not a machine); `--all` lists every logged one;
    `--json` prints the readings, with `hours_to_reset` and `headroom_per_day` (points
    left per remaining day: the account with more takes new work). `--snippet` prints
    the status-line block that writes the log, for a machine that has none. `--usage-dir`
    (or `$CLAUDE_USAGE_DIR`) is where the logs are; `--window N` is how many of the last
    lines it reads. `--probe` measures with a headless no-tools `claude -p` call instead (a
    few hundred tokens), for when no one is at a terminal and the log is old: it appends the
    reading to the log and says `source=probe` in `--json`. The utilization counts the whole
    point, so a probe of a small run is an upper bound (#350).
    """
    from crowsnest import usage as _usage

    if snippet:
        return _usage.LOGGER_SNIPPET.rstrip("\n")
    got = tools.usage(
        profile, all_profiles=all, usage_dir=usage_dir, window=window, probe=probe
    )
    if json:
        return _doc(got)
    lines = [_usage.format_line(r) for r in got["readings"]]
    lines += [f"{name}: {why}" for name, why in got["errors"].items()]
    if not got["readings"]:
        raise ValueError(
            "\n".join(lines) or "no usage logs here (crowsnest usage --snippet)"
        )
    return "\n".join(lines)


def pace(*, json: bool = False) -> str:
    """Compare each account's weekly usage with its even line, and pause or resume lanes (#249).

    Reads `crowsnest usage` for every logged account, draws the even line from the week's
    start to `resets_at` (`[pace] target`, minus `reserve`), and says per account whether it
    is over, under or on it. A script, no model. It only reports, unless `[pace] act =
    "apply"`: then an account `ahead` points over its line has each idle lane
    (`[pace] lanes`, names of live sessions in that account's home) told to land what is
    landable, write a `resume from:` line in its ledger and stop; the paused list is kept in
    the data dir; once the account is `resume` points under the line, or the week resets,
    each paused lane is told to resume from that line. A busy or waiting lane is never
    interrupted, only tried again next run, and a reading older than two hours (the log
    advances only while a session of that account renders its status line) is never acted
    on. `--json` prints the whole result.
    """
    from crowsnest import pace as _pace

    got = tools.pace()
    if json:
        return _doc(got)
    mode = "acting" if got["applied"] else 'report only ([pace] act = "apply" to act)'
    lines = [_pace.report_line(r) for r in got["accounts"]]
    if not lines:
        raise ValueError(
            "no usage logs here: `crowsnest usage --snippet` prints the logger"
        )
    return "\n".join([*lines, f"({mode})"])


def _doc(doc: dict) -> str:
    return _json.dumps(doc, indent=2)


def _row_context(ledger_dir: str | None) -> RowContext | None:
    """What a `--ledger-dir` flag says about how rows are built: the config file's context
    with that directory, or `None` without the flag, which leaves the config file's whole.
    """
    return RowContext.from_config(ledger_dir=ledger_dir) if ledger_dir else None


def seen(
    session: str,
    *,
    home: str | None = None,
    all_homes: bool = False,
    ledger_dir: str | None = None,
):
    """Mark a session's item seen: dimmed on the page until what it asks for changes.

    Prints the stored attention record. `seen` also wakes an item you had put off.

    A verb pins the revision of the row the report builds, and a row triaged from other
    ledgers reads as changed on the page. So every verb, the report and `crowsnest watch`
    read the ledger directory from `[report] ledger_dir` in the config file, and agree
    with no flag. `--ledger-dir` overrides it for one command, and must then be the one
    the page was rendered with (`crowsnest report --ledger-dir`).
    """
    return _doc(
        tools.seen(
            session,
            home=home,
            all_homes=all_homes,
            row_context=_row_context(ledger_dir),
        )
    )


def unseen(
    session: str,
    *,
    home: str | None = None,
    all_homes: bool = False,
    ledger_dir: str | None = None,
):
    """Mark a session's item unread, so it shows as new again. Prints the stored record.

    `--ledger-dir` overrides `[report] ledger_dir`, as for `seen`.
    """
    return _doc(
        tools.unseen(
            session,
            home=home,
            all_homes=all_homes,
            row_context=_row_context(ledger_dir),
        )
    )


def _one_preset(words: tuple) -> str:
    """The preset word of ``later``, which a CLI takes as zero or one positional (so that
    ``--until`` can stand in for it): an optional positional would be read as a flag."""
    if len(words) > 1:
        raise ValueError(f"later takes one preset, not {len(words)}: {' '.join(words)}")
    return words[0] if words else ""


def later(
    session: str,
    *preset: str,
    until: str = "",
    plan: str = "",
    ignore_changes: bool = False,
    home: str | None = None,
    all_homes: bool = False,
    ledger_dir: str | None = None,
):
    """Put a session's item off: `1h`, `evening`, `tomorrow`, or `change` (no time).

    It comes back at that time, or sooner if what it asks for changes -- unless
    `--ignore-changes`. `--plan "after the deploy"` records the next step, shown when it
    comes back. The hours are `[attention]` in the config file. Prints the stored record.
    `--until <ISO time>` takes an absolute wake time in place of a preset, stored as given
    (one already past is due at once). `--ledger-dir` overrides `[report] ledger_dir`, as
    for `seen`.
    """
    return _doc(
        tools.later(
            session,
            _one_preset(preset),
            until=until or None,
            plan=plan,
            on_change=not ignore_changes,
            home=home,
            all_homes=all_homes,
            row_context=_row_context(ledger_dir),
        )
    )


def done(
    session: str,
    *,
    home: str | None = None,
    all_homes: bool = False,
    ledger_dir: str | None = None,
):
    """Mark a session's item handled: hidden until what it asks for changes.

    `--ledger-dir` overrides `[report] ledger_dir`, as for `seen`.
    """
    return _doc(
        tools.done(
            session,
            home=home,
            all_homes=all_homes,
            row_context=_row_context(ledger_dir),
        )
    )


def note(
    session: str,
    text: str,
    *,
    home: str | None = None,
    all_homes: bool = False,
    ledger_dir: str | None = None,
):
    """Write a note on a session's item; `""` removes it. A note never changes its state.

    `--ledger-dir` overrides `[report] ledger_dir`, as for `seen`.
    """
    return _doc(
        tools.note(
            session,
            text,
            home=home,
            all_homes=all_homes,
            row_context=_row_context(ledger_dir),
        )
    )


def undo(
    session: str,
    *,
    home: str | None = None,
    all_homes: bool = False,
    ledger_dir: str | None = None,
):
    """Undo the last seen, unseen, later, done or note on a session's item. One level.

    `--ledger-dir` overrides `[report] ledger_dir`, as for `seen`.
    """
    return _doc(
        tools.undo(
            session,
            home=home,
            all_homes=all_homes,
            row_context=_row_context(ledger_dir),
        )
    )


def attention_export(*, since: str = ""):
    """Every attention record as JSON, oldest change first.

    `--since` (an ISO time or date) keeps only the records changed after it.
    """
    return _json.dumps(tools.attention_export(since=since or None), indent=2)


def attention_import():
    """Read attention records as JSON on stdin -- a list, or one record -- into the store.

    Each is kept unless the copy already here is as new or newer. A batch with one bad
    record writes nothing.
    """
    raw = sys.stdin.read()
    try:
        docs = _json.loads(raw) if raw.strip() else []
    except ValueError as exc:
        raise ValueError(f"attention import: stdin is not JSON ({exc})") from None
    if isinstance(docs, dict):
        docs = [docs]
    if not isinstance(docs, list):
        # ValueError, not TypeError: `main` reports bad input cleanly only as ValueError.
        raise ValueError(  # noqa: TRY004
            "attention import: expected a JSON list of records, or one record"
        )
    counts = tools.attention_import(docs)
    return (
        f"imported {counts['total']}: {counts['written']} written, "
        f"{counts['kept']} kept (the copy here was as new or newer)"
    )


def courier(
    *,
    remote: str | None = None,
    home: str | None = None,
    all_homes: bool = False,
    every: float | None = None,
):
    """Carry the page's own console store both ways once, with no LLM.

    Run it right after `crowsnest publish`, on the same schedule, when the page is
    published with a console store (`[publish] console`). It pulls what the page's buttons
    wrote (`--remote HOST:PATH`, or `remote` in the config file's `[courier]` table: the
    store's root on the server), takes Seen / Later / Done / Note into this machine's
    attention store and writes back what changed here, answers Recap and Refresh from
    disk, and writes the live status and the heartbeat. Ask, Tell and Start need a
    session: each becomes an `intent` line in `crowsnest watch`, and the session that acts
    on it answers with `crowsnest intent answer`.

    `--every N` (seconds, at least 2; or `every` in `[courier]`; default off) keeps this
    running instead of ticking once: each N seconds it lists what the store holds, and
    runs a full tick when the page wrote something new, else about once a minute for the
    heartbeat. A message queued with `intent put` then waits seconds, not a minute. Run it
    as one long job (launchd KeepAlive, a systemd service) in place of the per-minute one;
    an overlap with a scheduled tick is a no-op, as ever.
    """
    from crowsnest.config import courier_settings

    settings = courier_settings()
    seconds = settings.every if every is None else float(every)
    if seconds:
        from crowsnest import courier as _courier

        where = remote or settings.remote
        if not where:
            raise ValueError(
                "the courier needs --remote HOST:PATH or `remote` in [courier]"
            )

        def tick_once():
            moved = tools.courier(remote=where, home=home, all_homes=all_homes)
            if any(moved.get(k) for k in _courier.SUMMARY_KEYS if k != "skipped"):
                print(_courier_line(moved), flush=True)

        _courier.run(tick_once, remote=where, every=seconds)
        return ""
    moved = tools.courier(remote=remote, home=home, all_homes=all_homes)
    return _courier_line(moved)


def _courier_line(moved: dict) -> str:
    """One tick's summary as the line `crowsnest courier` prints."""
    if moved.get("locked"):
        return "courier: another tick is carrying this store; nothing done"
    return (
        f"courier: {moved['imported']} in, {moved['exported']} out, "
        f"{moved['answered']} answered, {moved['handed']} handed to a session"
        + (f", {moved['delivered']} delivered" if moved.get("delivered") else "")
        + (f", {moved['held']} held for a busy session" if moved.get("held") else "")
        + (f", {moved['recorded']} registry events" if moved.get("recorded") else "")
        + (f", {moved['skipped']} unreadable skipped" if moved["skipped"] else "")
    )


def intent_answer(intent: str, text: str, *, failed: bool = False):
    """Answer an intent the courier handed to this session, in one line the page shows.

    Say what happened in the page's own terms (the session, what was done, what the user
    can do next), never a command's output: whoever can open the page reads it. The next
    `crowsnest courier` tick carries it. `--failed` marks it failed instead of done.
    """
    doc = tools.intent_answer(intent, text, status="failed" if failed else "done")
    return f"answered {intent}: {doc['status']}"


def _intent_text() -> str:
    """An intent's text from stdin, bounded and UTF-8; empty when stdin is a terminal."""
    from crowsnest.intents import MAX_DOC_BYTES

    if sys.stdin is None or sys.stdin.isatty():
        return ""
    stream = getattr(sys.stdin, "buffer", None)
    raw = stream.read(MAX_DOC_BYTES + 1) if stream else sys.stdin.read(MAX_DOC_BYTES + 1)
    if len(raw) > MAX_DOC_BYTES:
        raise ValueError(f"an intent's text is at most {MAX_DOC_BYTES} bytes")
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("an intent's text must be UTF-8") from None
    return raw


def intent_mark(
    kind: str, session: str, *, source: str = "", key_file: str = "", dest: str = ""
):
    """Print the owner's mark for a message, made with the private key in KEY_FILE (#486).

    What an owner source's own writer (the connector's process, which holds the key)
    runs before `crowsnest intent put KIND SESSION --source SOURCE --mark M`, with the
    same text on stdin. The courier checks the mark with the public key in
    `[courier] owner_keys`; it holds no private key, so it can never make one.
    `--dest NAME` makes it for the courier whose `[courier] mark_destination` is NAME,
    and for no other (#510).
    """
    from crowsnest.intents import mark

    if not source or not key_file:
        raise ValueError("`intent mark` needs --source and --key-file")
    path = Path(key_file).expanduser()
    if _os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError(f"{path} is readable by others: chmod 600 it first")
    private = path.read_text(encoding="utf-8").strip()
    return mark(kind, session, _intent_text(), source=source, private=private, dest=dest)


def config_get(key: str, *, quiet: bool = False, json: bool = False, config: str = ""):
    """Print one value from the config file: `crowsnest config get courier.deliver_hosts`.

    KEY is `SECTION.FIELD` (a dotted path goes on into a mapping: `courier.owner_keys.NAME`).
    FIELD is the settings field, which is the file's key for nearly every setting (a few
    carry a unit: `[guard] min_available` is `guard.min_available_mb`; either spelling is
    read). A top-level key is named alone: `crowsnest config get spawn_model`.
    The value is what the running code sees (defaults applied, validated), never the raw
    file. Exit 0 when it is set, 1 when it is unset or empty (nothing is printed; an entry a mapping does not hold is
    unset), 2 when the section or field does not exist. `--quiet` prints nothing, for a check in a script
    or a runbook step; `--json` prints JSON. Read-only (#526).
    """
    from crowsnest import configget as _configget

    value = _configget.get(key, path=config or None)
    if not _configget.is_set(value):
        raise SystemExit(1)
    return None if quiet else _configget.render(value, as_json=json)


def _config_change(
    key: str,
    value,
    *,
    remove: bool,
    replace: bool,
    dry_run: bool,
    json: bool,
    config: str,
):
    """The shared body of `config set` and `config unset`: change, then report."""
    from crowsnest import configset as _configset

    why_not: list[str] = []

    def confirm(diff: str) -> bool:
        why = _configset.no_person()
        if why:
            why_not.append(why)
            return False
        print(diff, end="", file=sys.stderr)
        print(
            f"{key} is a protected setting. Write this change? [y/N] ",
            end="",
            file=sys.stderr,
            flush=True,
        )
        try:
            answer = sys.stdin.readline()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() in ("y", "yes"):
            return True
        why_not.append("not confirmed")
        return False

    try:
        done = _configset.change(
            key,
            value,
            remove=remove,
            replace=replace,
            dry_run=dry_run,
            path=config or None,
            confirm=confirm,
        )
    except _configset.NeedsPerson as exc:
        from crowsnest.switchboard import EX_NOPERM

        because = f" (asked no one: {why_not[0]})" if why_not else ""
        print(f"crowsnest: {exc}{because}", file=sys.stderr)
        raise SystemExit(EX_NOPERM) from None
    if json:
        return _json.dumps(done, default=str, sort_keys=True)
    if dry_run:
        return done["diff"] or f"{key}: no change"
    if not done["changed"]:
        return f"{key}: no change ({'unset' if remove else 'already ' + _configset.toml_value(done['after'])})"

    def shown(v):
        return "(unset)" if v is None else _configset.toml_value(v)

    lines = [
        f"{key}: {shown(done['before'])} -> {shown(done['after'])}  ({done['file']})"
    ]
    if done["backup"]:
        lines.append(f"backup: {done['backup']}")
    return "\n".join(lines)


def config_set(
    key: str,
    value: str,
    *,
    replace: bool = False,
    dry_run: bool = False,
    json: bool = False,
    config: str = "",
):
    """Set one setting in the config file: `crowsnest config set guard.beacon mac` (#581).

    KEY is `SECTION.KEY` as the file spells it (`guard.min_available`, not get's
    `min_available_mb`), or a top-level key (`spawn_permission_mode`). VALUE is read as
    TOML (`8`, `true`, `["a", "b"]`), else as a string; quote a string that reads as
    another type (`'"8"'`). A key already set to another value is refused unless
    `--replace`; the same value is a no-op. The edited file must pass the section's own
    settings reader before it replaces the old one (written atomically, the old one kept
    as `config.toml.bak`); comments and layout stay. `--dry-run` prints the diff and
    writes nothing; `--dry-run --json` prints the result, whose `protected` says whether
    the key needs a person (the probe for a runbook). Only thresholds, schedules and display settings are written freely
    (`crowsnest.configset.SAFE`); any other key (the courier, `[trust]`, where data is
    sent, what runs, the guard's closing) is written only by a person at a terminal who
    confirms the diff, never from a Claude Code session. Prints the value before and
    after. Exit 0 on success or no change, 77 when a protected key had no person's yes, 2
    when refused otherwise (the file is unchanged).
    """
    from crowsnest import configset as _configset

    return _config_change(
        key,
        _configset.parse_value(value),
        remove=False,
        replace=replace,
        dry_run=dry_run,
        json=json,
        config=config,
    )


def config_unset(
    key: str, *, dry_run: bool = False, json: bool = False, config: str = ""
):
    """Remove one setting from the config file: `crowsnest config unset guard.beacon` (#565).

    The reverse of `config set`, with its checks: the file without the key must pass the
    section's settings reader, the change is atomic with a `.bak`, a protected key needs a
    person at a terminal (exit 77). A key that is not set is a no-op. Exit 0, or 2 when
    refused.
    """
    return _config_change(
        key, None, remove=True, replace=False, dry_run=dry_run, json=json, config=config
    )


def intent_mark_key(*, out: str = ""):
    """Make an owner-mark key pair: the private key goes to OUT (made 0600, never
    overwritten), and the public key is printed, for `[courier] owner_keys` (#486).

    Keep OUT where only the source's writer reads it; the courier needs only the public key.
    """
    from crowsnest.ownermark import new_key

    if not out:
        raise ValueError("`intent mark-key` needs --out FILE for the private key")
    target = Path(out).expanduser()
    private, public = new_key()
    fd = _os.open(target, _os.O_WRONLY | _os.O_CREAT | _os.O_EXCL, 0o600)
    with _os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(private + "\n")
    return public


def intent_put(
    kind: str,
    session: str,
    *,
    store: str | None = None,
    idempotency_key: str | None = None,
    source: str | None = None,
    max_per_hour: int | None = None,
    approve_url: str | None = None,
    mark: str | None = None,
):
    """Queue an intent in the console store, as a page button does; prints its id.

    KIND is ask, tell, start, recap or refresh; SESSION is the session's name (or
    `name@home`), `''` for refresh. The text is read from stdin, never from the command
    line (tell and start need some). `--store DIR` is the store's root on this machine,
    else `remote` in the config file's `[courier]` table. The next `crowsnest courier`
    tick carries it. `--idempotency-key K` makes a retry print the first call's id.
    `--source NAME` says who wrote it (a confined surface pins its own, e.g. `claude-ai`):
    with `[courier] deliver_intents` on, only the sources in `deliver_sources` reach their
    session directly, the rest go to the watching session first. `--max-per-hour N` is
    that source's hourly limit: past it the message waits its turn (the courier releases
    the oldest first) and a second line says so; it is refused only when three hours'
    worth already wait. The answer's last line is the budget: how many are left this
    hour (against the limit the owner set, as the courier publishes it), when the next
    frees up, and, when few are left, a word to warn the owner or offer to batch.
    `intent limit` changes the limit. `--approve-url URL` (the
    page's approvals link, e.g. `https://host/crowsnest/all/#approvals`) adds a second line
    with the link to this message's own card, for a sender whose messages wait for a tap;
    with a `--source` and no flag, the config file's `[courier] approve_url` gives it.
    `--mark M` is the owner's mark the source's own writer made for this message with
    `crowsnest intent mark` (#486): a source named in `[courier] owner_keys` is taken as
    the owner's only with a mark that checks.
    """
    from crowsnest.courier import approval_link
    from crowsnest.intents import QUEUE_MARK, budget_line

    text = _intent_text()
    put = tools.intent_put(
        kind,
        session,
        text,
        store=store,
        idempotency_key=idempotency_key,
        source=source,
        max_per_hour=None if max_per_hour is None else int(max_per_hour),
        mark=mark,
    )
    if put["reused"]:
        print(
            f"crowsnest: that idempotency key already queued {put['id']}; nothing new",
            file=sys.stderr,
        )
    if not approve_url and source and _held_here(source, store):
        approve_url = _approvals_page()
    # The last line says how much of the hourly limit is left (tw_platform#742).
    tail = f"\n{budget_line(put['budget'])}" if put.get("budget") else ""
    if put.get("waits"):
        cap = put["budget"]["per_hour"] if put.get("budget") else max_per_hour
        return (
            f"{put['id']}\n"
            f"Queued, {QUEUE_MARK}: {source} sent {cap} in the last hour. It "
            "goes in turn, oldest first; intent status says its place, withdraw takes it back."
            + tail
        )
    if approve_url and not put["reused"]:
        link = approval_link(approve_url, put["id"])
        return (
            f"{put['id']}\n"
            "Waiting for the owner's approval: it is in Approvals on the crowsnest page, "
            "and the push opens it. Its link, to show on screen (not to read aloud): "
            f"{link}" + tail
        )
    return put["id"] + tail


#: The exit codes of ``intent hold`` besides 0 (a card waits for this key with this text)
#: and 2 (refused, no card): already settled, whatever the text; a card waits for this
#: key with another text, and nothing was changed.
EX_SETTLED = 3
EX_OTHER_TEXT = 4


def intent_hold(name: str, key: str, *, store: str | None = None, json: bool = False):
    """Hold an action for the owner's Approve on the crowsnest page; prints its link.

    NAME is one of the actions the courier carrying the store on this machine runs (it
    says which at each tick; `[courier.actions]` in its config, each a name and a
    command); KEY is what it is about, the command's last argument, and a secret: it is
    kept in a folder under your home folder, never in the store (so the store and the
    courier must be on this machine). The text the owner reads, and the command gets on
    stdin, is read from stdin. The first line printed is the approval's link
    (`[courier] approve_url`), or the id when no page is named; the second is the id.
    Exit 0: a card waits for this key with this text (new, or the one already held).
    Exit 3: that action is already settled, whatever the text: one line, `already
    STATUS: ANSWER`. Exit 4: a card waits for this key with another text; nothing was
    changed. Exit 2: refused (no courier here carries the store with that action, a bad
    name or key, no text); no card. `--json` prints `{"id", "link", "reused",
    "status"}`. `intent status ID` says what became of it.
    """
    from crowsnest.intents import ActionTextDiffers

    try:
        got = tools.intent_hold(name, key, _intent_text(), store=store)
    except ActionTextDiffers as exc:
        print(f"crowsnest: {exc}", file=sys.stderr)
        raise SystemExit(EX_OTHER_TEXT) from None
    status = got["status"]
    if json:
        print(
            _json.dumps(
                {
                    "id": got["id"],
                    "link": got["link"],
                    "reused": got["reused"],
                    "status": status,
                },
                ensure_ascii=False,
            )
        )
    elif status in ("done", "failed"):
        said = tools.intent_status(got["id"], store=store)["answer"]
        print(f"already {status}: {said}")
    else:
        if got["reused"]:
            print(f"crowsnest: already held as {got['id']}; nothing new", file=sys.stderr)
        print(f"{got['link'] or got['id']}\n{got['id']}")
    if status in ("done", "failed"):
        raise SystemExit(EX_SETTLED)


def _held_here(source: str, store: str | None = None) -> bool:
    """Whether ``source``'s messages wait for the owner's tap: what the courier carrying
    the store last published (``approve_sources``), else this machine's own ``[courier]
    approve_sources``. A machine whose store another one's courier carries, with no list
    of its own and nothing published, says nothing about an approval: once it said one
    for every message, and the owner was sent to tap a card that did not exist (#561)."""
    from crowsnest.config import courier_settings
    from crowsnest.intents import approvals_in_force

    try:
        published = approvals_in_force(tools._console_root(store, None))
    except (OSError, ValueError):
        published = None
    if published is not None:
        return source in published
    try:
        return source in courier_settings().approve_sources
    except (OSError, ValueError):
        return False


def _approvals_page() -> str:
    """The page's approvals link from this machine's ``[courier] approve_url``, or ``""``."""
    from crowsnest.config import courier_settings

    try:
        url = courier_settings().approve_url
    except (OSError, ValueError):
        return ""
    return f"{url.rstrip('/')}/#approvals" if url else ""


def intent_status(intent: str, *, store: str | None = None, json: bool = False):
    """One line: what became of an intent, as `STATUS: ANSWER`.

    STATUS is one of queued, handed, done, failed, unknown, missing; ANSWER is one
    sanitised line. `--json` prints `{"id", "status", "answer"}` instead, plus `delivery` and
    `as` once a message was delivered (to its session or the watcher, and under which note).
    """
    got = tools.intent_status(intent, store=store)
    if json:
        return _json.dumps(got, ensure_ascii=False)
    return f"{got['status']}: {got['answer']}"


def intent_show(intent: str, *, store: str | None = None, json: bool = False):
    """One intent whole, for the session that was handed it as a clipped line.

    The first line says what it is (`KIND from SOURCE, asked AT, to "SESSION"`), the second
    what became of it, then, when a connector sent it or nothing says who did, whose words
    they are: when its owner mark checks here (as `intent verify` checks it, #912), that it
    does, the owner's note it calls for and the verify line; otherwise that its words are
    to be weighed.
    Every line of the text follows, each after `> `, so none can pass for one of those. It
    is read from the store when that is a folder here, else from this machine's copy, so it
    works where `crowsnest watch` printed the line. `--json` prints `{id, kind, session,
    home, source, asked_at, text, status, answer}`.
    """
    from crowsnest.config import CONSOLE_SOURCE
    from crowsnest.courier import ACTION
    from crowsnest.intents import _shown
    from crowsnest.switchboard import FENCE

    got = tools.intent_show(intent, store=store)
    if json:
        return _json.dumps(got, ensure_ascii=False)
    session, home = (got[k].replace('"', "'") for k in ("session", "home"))
    asked = f", asked {got['asked_at']}" * bool(got["asked_at"])
    to = f', to "{session}"' * bool(session) + f' in "{home}"' * bool(home)
    source = got["source"] or "an unknown source"
    lines = [
        f"{got['kind']} from {source}{asked}{to}",
        f"{got['status']}: {got['answer']}",
    ]
    text = got["text"]
    if got["source"] != CONSOLE_SOURCE and got["kind"] != ACTION:
        said, checked = _mark_lines(intent, store)
        lines.extend(said)
        if checked is not None:
            # a valid mark: what it was and the words it covers, from the one reading
            # that checked them, never from another
            kind = " ".join(_shown(checked["kind"]).split()) or got["kind"]
            lines[0] = f"{kind} from {source}{asked}, to {_shown_for(checked)}"
            text = checked["text"]
    return "\n".join([*lines, *(f"{FENCE}{ln}" for ln in text.split("\n"))])


def _mark_lines(intent: str, store: str | None) -> tuple[list[str], dict | None]:
    """What `intent show` says about whose words an intent's are (#912), and the text to
    show under it: its owner mark, checked here as `intent verify` checks it, and the note
    that result calls for. A mark that holds gets the owner's note (the yes note when it
    carries their yes to a read-back and `read_back_yes` is on), the verify line and the
    words the mark covers, read once with the check; anything else, the connector's note
    and ``None`` (the shown text, as before). A store named on the command line is never
    checked: it need not be this account's."""

    from crowsnest.switchboard import CONNECTOR_NOTE, OWNER_NOTE, YES_NOTE, verify_line

    moved = "a store was named" if store else _verify_env_moved()
    try:
        got = {"verified": False, "why": moved} if moved else tools.intent_verify(intent)
    except (KeyError, OSError, ValueError) as exc:
        got = {"verified": False, "why": f"it could not be checked ({exc})"}
    if got["verified"]:
        return [
            f"owner mark: valid, checked here (signed {got['signed_at']})",
            YES_NOTE if got["agreed"] else OWNER_NOTE,
            verify_line(intent),
        ], got
    # As before: `intent verify ID` says why not.
    return [CONNECTOR_NOTE], None


def _shown_for(got: dict) -> str:
    """The session an intent was signed for, as `intent verify` names it: quoted, with its
    home, one plain line."""
    from crowsnest.intents import _shown

    name = " ".join(_shown(str(got.get("session") or "")).split()).replace('"', "'")
    home = " ".join(_shown(str(got.get("home") or "")).split()).replace('"', "'")
    return (f'"{name}"' if name else "no named session") + (
        f' in "{home}"' if home else ""
    )


def _verify_env_moved() -> str:
    """Why `intent verify` must not run in this environment (``""``: it may): a variable
    that moves the config or the data folder, so the keys it would read are not the
    account's own. The account's config is found by the account's home from the password
    database, never by ``$HOME`` or ``$XDG_CONFIG_HOME``, which a command line can set."""
    import os

    from crowsnest.config import config_path
    from crowsnest.paths import data_dir

    moved = [name for name in MARK_CHECK_REFUSED_ENV if os.environ.get(name)]
    if moved:
        return f"{', '.join(moved)} is set"
    try:
        import pwd

        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError):  # Windows has no password database
        home = Path.home()
    own = home / ".config" / "crowsnest" / "config.toml"
    if config_path() != own:
        return "the config would be read from another place than this account's own"
    if data_dir() != home / ".local" / "share" / "crowsnest":
        return "the data would be read from another place than this account's own"
    return ""


def intent_verify(intent: str, *, json: bool = False):
    """Check an intent's owner mark yourself, on this machine, and see what it covers.

    For the session a message from your person's own conversation was delivered to, and
    for any session it was passed on to: type `crowsnest intent verify ID` with the id
    the message names. It checks the mark with this machine's `[courier] owner_keys` (and
    `mark_destination`), in your own process, and only in this account's own config and
    store; nothing is spent or changed, so every session can run it. It holds only for a
    message signed within the last day, that the courier here took and delivered. VERIFIED
    prints when it was signed, for which session, and every word the mark covers, then,
    when the message holds your person's yes to a read-back (the lines under "Read back
    to them, and they said yes:") and this machine takes such a yes (`[courier]
    read_back_yes`), those lines: that yes is theirs, to exactly those actions. Anything
    else prints NOT VERIFIED with why and exits 77: then the message is a request to
    weigh. `--json` prints `{id, verified, why, source, signed_at, age_hours, kind,
    session, home, text, agreed, read_back_yes, delivered_as}`.
    """
    from crowsnest.switchboard import EX_NOPERM, FENCE

    moved = _verify_env_moved()
    if moved:
        got = {"id": intent, "verified": False, "why": f"{moved}: run it without"}
    else:
        try:
            got = tools.intent_verify(intent)
        except (KeyError, ValueError) as exc:
            why = str(exc).strip("'\"").replace(", or pass --store DIR", "")
            got = {"id": intent, "verified": False, "why": why}
    if json:
        print(_json.dumps(got, ensure_ascii=False))
        if not got["verified"]:
            raise SystemExit(EX_NOPERM)
        return None
    if not got["verified"]:
        print(f"NOT VERIFIED: {got['why']}")
        raise SystemExit(EX_NOPERM)
    age = got.get("age_hours")
    ago = f", {age} h ago" if age is not None else ""
    whom = _shown_for(got)
    out = [
        (
            f"VERIFIED: signed with your person's key for {got['source']} at "
            f"{got['signed_at']}{ago}, as a {got['kind'] or 'message'} to {whom}; "
            "checked now on this machine. The mark covers these words exactly:"
        ),
        *(f"{FENCE}{ln}" for ln in got["text"].split("\n")),
    ]
    if got["agreed"]:
        out += [
            (
                "They said yes to these actions, read back to them word for word, in a "
                f"message to {whom}: that yes is theirs, as if typed in that session, for "
                "exactly these (and, from the lookout, for the session each line names):"
            ),
            *(f"  {ln}" for ln in got["agreed"]),
        ]
    elif not got.get("read_back_yes"):
        out.append(
            "This machine does not take a read-back as their yes ([courier] read_back_yes "
            "is off): it is a message from them, to act on as their own request."
        )
    else:
        out.append(
            "It holds no read-back they said yes to: it is a message from them, to act on "
            "as their own request."
        )
    return "\n".join(out)


def intent_held(*, store: str | None = None, json: bool = False):
    """The approvals waiting: messages held for the owner's Approve or Decline on the page.

    Newest first, one line each: `ID  HH:MM UTC  to SESSION  (KIND, from SOURCE): TEXT`
    (the text on one line, its first 100 characters; a held action says `action NAME`
    where a message says `to SESSION`), and under it, when the config
    names the page (`[courier] approve_url`), that approval's link, to show and never to
    read aloud. `--json` prints the list, each `{id, short, kind, session, home, text,
    source, asked_at, expires_at, link, action}`. `no approvals waiting` when there are
    none.
    Nothing is sent or changed: only the owner's tap in Approvals on the page, behind
    their login, decides. `crowsnest intent approvals` is the same command.
    """
    rows = tools.intent_held(store=store)
    if json:
        return _json.dumps(rows, ensure_ascii=False)
    if not rows:
        return _words.waiting(0).lower()
    return "\n".join(
        f"{r['id']}  {r['asked_at'][11:16]} UTC  "
        + (f"action {r['action']}" if r.get("action") else f"to {r['session']}")
        + f"  ({r['kind']}, from {r['source'] or 'unknown'}): "
        f"{' '.join(r['text'].split())[:100]}" + (f"\n  {r['link']}" if r["link"] else "")
        for r in reversed(rows)
    )


def intent_queued(
    *, source: str | None = None, store: str | None = None, json: bool = False
):
    """The messages waiting behind a rate limit (the hourly one, or the burst), oldest
    first, one line each: `ID  HH:MM UTC  to SESSION  (KIND, from SOURCE): STATUS LINE`.

    `intent held` lists only what waits for a tap; this lists what waits its turn, so a
    sender that lost an id can find it and `crowsnest intent withdraw ID`. `--source`
    limits it to one source. `--json` prints the list, each `{id, short, kind, session,
    source, asked_at, answer}`. Nothing is sent or changed.
    """
    rows = tools.intent_queued(source=source, store=store)
    if json:
        return _json.dumps(rows, ensure_ascii=False)
    if not rows:
        return "no messages waiting for a limit"
    return "\n".join(
        f"{r['id']}  {r['asked_at'][11:16]} UTC  to {r['session']}  "
        f"({r['kind']}, from {r['source'] or 'unknown'}): {r['answer']}"
        for r in rows
    )


def intent_limit(
    source: str, per_hour: int, *, store: str | None = None, by: str | None = None
):
    """Set SOURCE's hourly message limit to PER_HOUR (0 pauses it); prints the request's id.

    The next `crowsnest courier` tick applies it. A lower limit, or 0, applies at once: past
    it, messages from SOURCE wait in their queue (oldest first) instead of failing. A higher
    one is held for the owner's Approve on the crowsnest page, as a held message is, so
    nothing a session or a connector sends can raise it alone. `intent status ID` says what
    became of it; `--by NAME` names who asked (shown on the card).
    """
    got = tools.intent_limit(source, int(per_hour), store=store, by=by)
    return (
        f"{got['id']}\n"
        f"Queued for the courier's next tick (about a minute): lowering applies then; "
        f"raising waits for the owner's Approve on the page. `crowsnest intent status "
        f"{got['id']}` says which."
    )


def intent_withdraw(intent: str, *, store: str | None = None, source: str | None = None):
    """Take back a message that is still waiting: queued, or held for the owner's tap.

    Writes a withdraw document the next `crowsnest courier` tick applies: the intent is
    then `failed` with "withdrawn by its sender", and nothing is sent. Only the source
    that queued it (`--source`, as given to `intent put`) or the page may withdraw it; a
    message already delivered cannot be. `intent status ID` then says what became of
    it. With no `--source` it withdraws as the message's own sender (never as the page, which
    only the page's buttons are).
    """
    got = tools.intent_withdraw(intent, store=store, source=source)
    if got["reused"] and got["doc"].get("status") not in (None, "queued"):
        said = got["doc"].get("answer") or got["doc"].get("status")
        return f"already asked to withdraw {intent}: {said}"
    return (
        f"withdrawal of {intent} queued for the courier's next tick (about a minute); "
        f"`intent status {intent}` then says 'withdrawn by its sender'"
    )


def watch(
    *,
    interval: float = _watch.DFLT_INTERVAL,
    home: str | None = None,
    all_homes: bool = False,
    json: bool = False,
    plain: bool = False,
    ledger_dir: str | None = None,
    kinds: str | None = None,
    mute: str | None = None,
    include_self: bool = False,
    exclude_lookouts: bool = False,
    once: bool = False,
    cursor: str = "",
    drop: str = "",
    keep: str = "",
):
    """Print one line per change, forever: started, exited, idle, busy, waiting, error.

    Each line is Markdown in the shape every message about a session takes -- the
    event's own time in bold, the session name in bold, a colon, then one line:
    `**14:12** **sweep2-qh**: waiting (crowsnest) — Squash or rebase?` -- so a watcher
    can relay it as it is. `--plain` prints the unformatted line instead; `--json` the
    event itself.

    `--all-homes` watches every home in the config file; a row then reads `name@home`.
    A `woke` is computed on the row the verbs pinned, triaged from `[report] ledger_dir`
    in the config file, as they and the report are. `--ledger-dir` overrides it, and must
    then be the one the verbs and the report were given.

    Plus `needs-you` and `stopped`, pushed by Claude Code's own hooks the moment they
    happen, when `crowsnest hook` is installed on them, and `ask` when a turn ended
    asking you for something; one that only says again "The only thing waiting on you
    is ..." comes once in 6 hours, until something is said to that session, and a
    `held` line says how many repeats were kept back. A wait gets one line, `waiting` or `needs-you`, whichever
    comes first.

    Plus `woke`: an item a `later` put off whose time passed, or that changed while
    `on_change` -- computed, not scheduled, once a tick, from the attention store.

    `--kinds` prints only those kinds (comma-separated; `loud` is waiting, error,
    needs-you, woke, intent and ask; `all` is everything), and `--mute a,b` never mentions
    those sessions (a name, or `name@home`). Each defaults to the config file's `[watch]`
    table, else everything (#141): the filter is configuration, not a `grep` kept in a
    watcher's context. `--kinds all` and `--mute ""` undo the table for one run.

    The session that runs `watch` never hears about itself: a line about the watcher
    wakes it, and answering ends a turn that emits the next line, an endless loop of
    paid empty turns (#348). `--include-self` undoes that. `--exclude-lookouts` also drops
    every line *about* a session named in the config file's `[courier] watcher` or
    `[guard] protect` (the lookouts of every account), but never an intent or ask addressed
    to one.

    `--drop FILE` and `--keep FILE` are pattern files (one regular expression a line,
    `#` comments): a printed line matching a `--drop` pattern is not printed, and when
    `--keep` patterns are given a line must match one. They add to the config file's
    `[watch] drop` and `keep` lists.

    The patterns read the printed line: the Markdown one, the `--plain` one, or with
    `--json` the JSON text.

    `--once` exits 0 at the end of the first tick that printed a line (with every other
    line of that tick): run it in the background (`run_in_background`), handle what it
    printed, and start it again. A lookout then wakes once per event, with no Monitor to
    re-arm every 30 minutes and no wake for a line it would drop (#627). It exits
    non-zero only on an error. Nothing is lost between two runs: each keeps a cursor (the
    hook log's position, the last snapshot, what it already woke for) after every tick,
    and the next run starts from it, so a session that started waiting in between is
    told. The cursor is named for the calling session (its name and home, which a
    `/clear` or a revive keep; its id when that one is another live session's), else
    `--cursor NAME`, else `default`; a renamed session goes on from its old one. It is
    resumed for a day,
    and is for one scope (`--home`, `--all-homes`). A cursor that is missing, older or of
    another scope starts from a fresh baseline, as `watch` always does. A change that
    begins and ends between two runs (a session that starts and exits) shows only
    through the hooks' lines. A second run on a cursor another run holds exits 75 at
    once: one is already watching.

    Without `--once` it is built for Claude Code's `Monitor` tool: each line becomes a
    notification in the watching session. Stop with Ctrl-C.
    """
    from crowsnest.config import watch_settings

    table = watch_settings()
    picked = table.kinds if kinds is None else _watch.kinds_of(kinds)
    muted = (
        table.mute if mute is None else {m.strip() for m in mute.split(",") if m.strip()}
    )
    lookouts: set[str] = set()
    if exclude_lookouts:
        from crowsnest.config import courier_settings, guard_settings

        lookouts = set(courier_settings().watcher) | set(guard_settings().protect)
    from crowsnest import lineage as _lineage

    try:
        passes = _watch.line_filter(
            drop=(*table.drop, *(_watch.read_patterns(drop) if drop else ())),
            keep=(*table.keep, *(_watch.read_patterns(keep) if keep else ())),
        )
    except (OSError, ValueError) as exc:
        raise SystemExit(f"crowsnest watch: {exc}") from None
    from crowsnest.registry import claude_home

    caller = _lineage.current_session(home=home)
    own = "" if include_self else caller["session_id"]
    kept, holding, resume = None, None, None
    scope = _watch.cursor_scope(home, all_homes)
    if once:
        # by name, not id: a /clear gives the lookout a new id, and its first run
        # after one would otherwise start blind (#627's review)
        by_name = f"{caller['name']}@{claude_home(home)}" if caller["name"] else ""
        kept = _watch.cursor_path(cursor or by_name or caller["session_id"] or "default")
        with contextlib.suppress(OSError):
            _watch.prune_cursors(kept.parent)

        def pick() -> _watch.PickedCursor:
            if cursor:
                return _watch.PickedCursor(
                    kept, resume=_watch.read_cursor(kept, scope=scope)
                )
            return _watch.pick_cursor(
                kept,
                _watch.cursor_path(f"{caller['session_id']}@{claude_home(home)}"),
                session_id=caller["session_id"],
                session_pid=caller["pid"],
                scope=scope,
                live=_watch.live_here(home),
            )

        # one taken between the choice and the hold: choose again, once its holder has
        # had the moment it needs to write whose it is
        for wait in (0, 0.05, 0.2):
            _time.sleep(wait)
            picked_cursor = pick()
            if picked_cursor.busy is None:
                holding = _watch.hold_cursor(
                    picked_cursor.path,
                    session_pid=0 if cursor else caller["pid"],
                    scope="" if cursor else scope,
                )
            if holding is not None or picked_cursor.busy is not None:
                break
        kept, resume = picked_cursor.path, picked_cursor.resume
        resume = resume or _watch.held_over(kept, scope=scope)
        if holding is None:
            pid = _watch.cursor_holder(kept)
            wait = (
                f": wait for it to end (while kill -0 {pid}; do sleep 5; done), then "
                "start --once again"
                if pid
                else ""
            )
            print(
                f"crowsnest watch --once: another run (pid {pid or 'unknown'}) is "
                f"watching with {kept.name}; do not start a second one{wait}",
                file=sys.stderr,
            )
            raise SystemExit(75)
        if not cursor:  # whatever it goes on from: it writes over what is there
            _watch.leave_place(
                kept,
                session_id=caller["session_id"],
                session_pid=caller["pid"],
                path_of=lambda sid: _watch.cursor_path(f"{sid}@{claude_home(home)}"),
                live=_watch.live_here(home),
            )
    import os

    parent = os.getppid()

    def shown(event) -> str | None:
        """The line this run prints for ``event``; none when a filter drops it."""
        line = _json.dumps(event) if json else _watch.line(event, plain=plain)
        held = event.get("kind") == _watch.HELD_KIND
        return line if held or passes(line) else None

    def picks(events):
        return _watch.selected(
            events, kinds=picked, mute=muted, skip_ids=[own], mute_lookouts=lookouts
        )

    stream = _watch.events(
        interval=interval,
        home=home,
        all_homes=all_homes,
        row_context=_row_context(ledger_dir),
        resume=resume,
        tick_ends=once,
        shows=lambda event: any(shown(e) is not None for e in picks([event])),
    )
    try:
        printed = unsaved = False
        last: dict = {}
        for event in picks(stream):
            if isinstance(event, _watch.TickEnd):
                if _watch.orphaned(parent=parent, session_pid=caller["pid"]):
                    return  # the session it watched for is gone: its next life re-arms
                same = {k: v for k, v in event.state.items() if k != "at"}
                try:
                    if same == last and kept.exists():
                        os.utime(kept)  # unchanged: a 74 KB rewrite every tick is waste
                    else:
                        marked = event.state
                        if not cursor:
                            marked = _watch.owned(
                                marked,
                                session_id=caller["session_id"],
                                session_pid=caller["pid"],
                                live=_watch.live_here(home),
                            )
                        _watch.write_cursor(kept, marked)
                    last = same
                except OSError as exc:
                    if not unsaved:  # once: the next run repeats lines, loses none
                        print(f"crowsnest watch: cursor not kept: {exc}", file=sys.stderr)
                    unsaved = True
                if printed:
                    return
                continue
            line = shown(event)
            if line is not None:
                print(line, flush=True)
                printed = True
    except KeyboardInterrupt:
        pass


#: `-s` was `--sender`'s until `--source` (#572) shared its first letter and cw dropped
#: both; callers in jobs and briefs still pass it, so it is declared, never inferred.
@_arg("--sender", "-s")
#: `-r` is declared, not inferred: an inferred short flag is dropped once a new parameter
#: shares its first letter, as `-s` was
@_arg("--require-accept", "-r")
def tell(
    session: str,
    text: str = "",
    *,
    busy_ok: bool = False,
    sender: str | None = None,
    home: str | None = None,
    all_homes: bool = False,
    exact: bool = False,
    expects_reply: bool = False,
    mark: str = "",
    source: str = "",
    require_accept: bool = False,
    json: bool = False,
):
    """Message a live session through its inbox socket, from any session or script.

    SESSION is a whole name, `name@home` (with `--all-homes`), or a whole id: a prefix
    is refused, naming the sessions it begins, so a message never reaches a session
    whose name it merely starts. `--text` is the message;
    without it, stdin is read. The session reads it as from `--sender` (default: the
    session running this command, else "a crowsnest script"). Costs no model turn here.

    Refused, with the reason and exit 2: a session waiting on its person; a busy one
    unless `--busy-ok` (it then reads the message between two tool calls); one on another
    machine; a name or id no live session has here. Without `--home`, a name your own home
    does not have is looked up in every configured home and told there when exactly one
    session has it (the answer says which home; `found_in` in JSON). `--json` prints the answer as JSON on
    stdout, refusals too, and exits by the reason (#564): `{"told": true, "to", "status",
    "sender", "at", "inbound", "held_likely"}`, or `{"told": false, "to", "reason", "why"}`
    with exit 67 for `no_session`, 68 `elsewhere`, 69 `not_accepting`, 75 `busy`, 80
    `waiting`, 77 `mark`, and 2 for `ambiguous` or `refused`. A `--home` is a
    `[[homes]]` name or a path (`./x`, `~/x`, `/x`); one that is neither is `refused`,
    never `no_session` (#589). Exit 2 with nothing on stdout is not crowsnest's answer:
    the command line itself was refused (an unknown option, a missing argument).
    Each message sent is a `message` line in the event log (`crowsnest log`).
    Whether the session takes it is its own home's `crossSessionInbound` setting: unless
    it is `accept`, the session may hold the message for its person or drop it unread,
    and nothing tells you (#618). Only the home's user-level `settings.json` is read, not
    a project's own settings, so a project that sets `accept` under an unset home is still
    refused. The answer then warns, and `held_likely` is true in
    JSON; `--require-accept` refuses such a session instead and sends nothing, for a
    script that cannot wait for a person and would rather take another path. `--exact`
    is accepted for older scripts and changes nothing. `--expects-reply` says you wait on an answer: the relations graph then draws you as
    waiting on that session until it messages you back.

    Only a checked owner mark makes a message speak for the person (#572). `--mark M
    --source S`: the owner mark source S's own writer made, with its private key, over
    `{"kind": "direct", "session": SESSION, "home": HOME or "", "text": the stripped text,
    "source": S}`, where SESSION is the session's whole id. It is checked against `[courier] owner_keys` and spent, and the session
    is told to run `crowsnest mark-check` before acting on it as its person's; a mark that
    does not hold delivers nothing and exits 77. `crowsnest.switchboard.mark_direct` makes
    such a mark.
    """
    from crowsnest import switchboard

    if not text and sys.stdin is not None and not sys.stdin.isatty():
        text = sys.stdin.read(switchboard.MAX_TEXT * 4 + 1)
    try:
        sent = tools.tell(
            session,
            text,
            busy_ok=busy_ok,
            sender=sender,
            home=home,
            all_homes=all_homes,
            exact=exact,
            expects_reply=expects_reply,
            mark=mark,
            source=source,
            require_accept=require_accept,
        )
    except (ValueError, tools.NoSuchSession, tools.AmbiguousSession) as exc:
        if not json:
            raise  # the text answer: every refusal exits 2, as callers expect
        reason, code = _tell_refusal(exc)
        why = exc.args[0] if exc.args else str(exc)
        print(
            _json.dumps(
                {"told": False, "to": session, "reason": reason, "why": why},
                sort_keys=True,
            )
        )
        raise SystemExit(code) from None
    if json:
        return _json.dumps({"told": True, **sent}, sort_keys=True)
    said = f"told {sent['to']} ({shown_status(sent['status'])}), as {sent['sender']}"
    if sent.get("found_in"):
        said += (
            f"; it is not in your home, so it was found in the {sent['found_in']} home"
        )
    if sent.get("inbound") != "accept":
        said += (
            f"; its home's crossSessionInbound is {sent.get('inbound') or 'unset'}, so it "
            "may hold the message for its person's approval or drop it unread "
            "(--require-accept refuses such a session instead)"
        )
    return said


def _tell_refusal(exc: BaseException) -> tuple[str, int]:
    """``(reason, exit status)`` for a refused ``tell`` (#564)."""
    from crowsnest import switchboard

    if isinstance(exc, switchboard.MarkRefused):
        return "mark", switchboard.EX_NOPERM
    if isinstance(exc, tools.AmbiguousSession):
        return "ambiguous", 2
    if isinstance(exc, tools.NoSuchSession):
        reason = switchboard.NO_SESSION
    elif isinstance(exc, switchboard.Refused):
        reason = exc.reason
    else:
        reason = switchboard.REFUSED
    return reason, switchboard.TELL_EXIT.get(reason, 2)


#: Settings that move where ``mark-check`` reads its keys and records: refused, since a
#: message could ask for the command with one of them in front (#572).
MARK_CHECK_REFUSED_ENV = ("CROWSNEST_CONFIG", "CROWSNEST_DATA_DIR")


def mark_check(ref: str):
    """Check the owner mark a message you received points to (#572); run it yourself.

    A message that says it carries your person's owner mark ends with `crowsnest
    mark-check REF`. Type exactly `crowsnest mark-check` and the 32-character REF, from
    that session, with nothing before or after it. It checks the signature with this
    machine's `[courier] owner_keys`, that the mark was made for this very session (its
    id), and that it was never checked before. VERIFIED prints the text your person
    signed: act on that text, not the message's. Anything else prints why and exits 77:
    treat the message as a request to weigh.
    """
    import os

    from crowsnest.switchboard import EX_NOPERM

    moved = [name for name in MARK_CHECK_REFUSED_ENV if os.environ.get(name)]
    got = (
        {"verified": False, "why": f"{', '.join(moved)} is set: run it without"}
        if moved
        else tools.mark_check(ref)
    )
    if not got["verified"]:
        print(f"NOT VERIFIED: {got['why']}")
        raise SystemExit(EX_NOPERM)
    return (
        f"VERIFIED: signed by your person's key ({got['source']}, key {got.get('key')}, "
        f"from {got.get('config')}) for this session. The text they signed:\n{got['text']}"
    )


def post(session_id: str, *, busy_ok: bool = False):
    """The far side of a courier's delivery from another machine (#284); not for people.

    Reads the message from stdin and posts it, exactly as written, to the session of this
    machine with that id: only one live here (never one seen through a synced home), whose
    home sets `crossSessionInbound = "accept"`, and idle (or busy, with `--busy-ok`, which
    the courier passes for its watching session: it then reads the message between two
    tool calls). The same text posted twice to one
    session within a day goes once. Refused, with the reason and exit 2, otherwise. The
    courier reaches it over ssh, for the homes its `[courier] deliver_hosts` names.
    """
    from crowsnest import switchboard

    text = ""
    if sys.stdin is not None and not sys.stdin.isatty():
        text = sys.stdin.read(switchboard.MAX_POSTED + 1)
    got = switchboard.post_here(session_id, text, busy_ok=busy_ok)
    return f"posted to {got['to']}" if got["posted"] else f"already posted to {got['to']}"


def log(
    *,
    since: str = "1h",
    session: str | None = None,
    events: str | None = None,
    limit: int = 0,
    json: bool = False,
    path: bool = False,
):
    """The event log: what happened across the fleet, one line per event, oldest first.

    One plain JSON-lines file, `events.jsonl` in crowsnest's data directory (`--path`
    prints where), rotated to `events-<time>.jsonl` beside it and never pruned: open it in
    any editor. Read it before messaging a session, to see what it and the others did.

    `--since` is a span back from now (`90m`, `2h`, `3d`) or an ISO time, `all` for the
    whole log (default `1h`). `--session a,b` keeps those sessions (name, `name@home`,
    or id; a message counts for its sender too). `--events stop,message` keeps those
    events. `--limit N` keeps the newest N (0: all). `--json` prints the records themselves.
    """
    from crowsnest.eventlog import line

    if path:
        return tools.log(since=None, limit=0)["path"]
    got = tools.log(
        since=None if since in ("all", "") else since,
        sessions=_split(session),
        events=_split(events),
        limit=int(limit) or None,
    )
    if json:
        return "\n".join(_json.dumps(r, ensure_ascii=False) for r in got["records"])
    if not got["records"]:
        return f"(nothing in the event log since {since}: {got['path']})"
    return "\n".join(line(r) for r in got["records"])


def _split(spec: str | None) -> list[str] | None:
    """A comma-separated option as a list, ``None`` when not given.

    >>> _split('a, b,'), _split(None)
    (['a', 'b'], None)
    """
    if spec is None:
        return None
    return [part.strip() for part in spec.split(",") if part.strip()]


def hook(event: str, *, home: str | None = None):
    """Record one Claude Code hook event. Reads the hook's JSON on stdin.

    Two lines in `~/.claude/settings.json` install it -- a `Stop` hook running
    `crowsnest hook stop`, and a `Notification` hook running `crowsnest hook
    notification` (`crowsnest init` writes them for you). Prints nothing and always
    exits 0: a crowsnest that is broken must not break the session it is watching.

    `pr-opened` and `pushed` are the early conflict warning (#305), `PostToolUse` hooks
    on `gh pr create` and `git push`: in a repository listed in `[conflict_warn] repos`
    they print the collisions for the session to read, and tell the sessions working on
    the other PRs. Off by default.

    `compacted` is a `SessionStart` hook on `compact` (#373): it names the session's
    standing watches, which survive a compaction, and reminds it that its own timers
    (CronCreate, a Monitor) may not have. It prints nothing for a session with no watch.

    `pre-merge`, `pre-merge-api` and `pre-merge-tool` land in order across
    repositories (#309), `PreToolUse` hooks on `gh pr merge`, a `gh api` merge and the
    GitHub connector's merge tool: a PR whose description says
    `Depends-On: owner/repo#N` is refused until that change has landed (and been
    released, where its repository makes releases). On by default (`[depends_on]`).

    `plain-command` is a `PreToolUse` hook on `Bash` (#857): a command that Claude Code
    may hold for a person is refused at once, exit code 2, and the reason tells the
    session to put the steps in a script. Nobody has it by default: `init --hooks` adds
    it only where the config file has `[plain_commands] sessions = "spawned"` (it acts in
    the sessions crowsnest started) or `"all"`. `allow` leaves rules out.
    """
    try:
        try:
            payload = _json.loads(sys.stdin.read() or "{}")
        except ValueError:
            payload = {}  # `handle` logs the why; the hook still exits 0
        payload = payload if isinstance(payload, dict) else {}
        if event == "compacted":
            # A SessionStart hook on `compact`: its output reaches the session (#373).
            text = _hook.compacted(payload, home=home)
            if text:
                print(text)
            return
        if event == "plain-command":
            # A PreToolUse hook that may refuse a command (#857). Claude Code reads the
            # reason on stderr where the exit code is 2; any failure lets the command run.
            from crowsnest import plaincommand

            why = plaincommand.handle(payload)
            if why:
                print(why, file=sys.stderr)
                sys.exit(2)
            return
        if event in _dependsguard.KINDS:
            # A PreToolUse hook that may refuse a merge: land in order (#309).
            out = _dependsguard.hook_output(_dependsguard.handle(event, payload))
            if out:
                print(_json.dumps(out))
            if _dependsguard.abandoned:
                # A check past its deadline left `gh` calls running in worker threads,
                # which an ordinary exit would wait for, past the hook's own timeout.
                sys.stdout.flush()
                _os._exit(0)
            return
        if event in _conflictwarn.KINDS:
            # A PostToolUse hook whose output the model reads: the conflict warning (#305).
            out = _conflictwarn.hook_output(
                _conflictwarn.handle(event, payload, home=home)
            )
            if out:
                print(_json.dumps(out))
            return
        _hook.handle(event, payload, home=home)
    except Exception:  # noqa: BLE001, S110 -- `handle` logged it; exiting 0 is the job
        pass


def _live_ids() -> set[str]:
    """Every live session id across the configured homes; empty when they cannot be read."""
    try:
        from crowsnest.tools import sessions

        return {s.session_id for s in sessions(all_homes=True)}
    except Exception:  # noqa: BLE001 -- a listing without conflict marks beats none
        return set()


#: A ``crowsnest ledger`` argument that names no ledger is tried as a session id (or a
#: prefix of one) when it is at least this long, so a short typo is not a search.
_MIN_ID_PREFIX = 6


def ledger(
    *name: str,
    ledger_dir: str | None = None,
    json: bool = False,
    push: bool = False,
    stale: bool = False,
    link: bool = False,
):
    """One session's ledger, or -- with no name -- every ledger with its age.

    `--link` prints a ledger's page instead (the config file's `[ledgers] url`): the link a
    reply names beside the ledger's path. `--push` copies every ledger to the `[ledgers]
    mirror` now (`crowsnest publish` does it on its schedule); `--stale` lists the ledgers
    changed since the last push that worked, and exits non-zero when there are any.

    A ledger is the durable page a session leaves behind: what it was last asked and
    said, what it decided, what it is still waiting on you for. Printed verbatim,
    because it is markdown a human wrote and a human reads. A session id (or a prefix of
    one) finds the ledger(s) that session wrote. Ledgers written by two live sessions
    at once, or by two names that share one file, are flagged ``!!`` (crowsnest#42).
    """
    if push or stale or link:
        return _ledger_mirror_verb(
            name, ledger_dir=ledger_dir, json=json, push=push, stale=stale, link=link
        )
    if not name:
        rows = _ledger.list_ledgers(ledger_dir=ledger_dir)
        live = _live_ids()
        for row in rows:
            row["conflicts"] = _ledger.ledger_conflicts(
                {"fields": {"sessions": row["sessions"]}}, live_ids=live
            )
        if json:
            return _json.dumps(rows, indent=2)
        lines = [
            f"{_age(row['updated_at']):>4}  {row['name'][:26]:<27}"
            f"{(row['state'] or '-')[:16]:<17}"
            f"{_one_line(_ledger.split_stamp(row['last_said'])[1], 60)}".rstrip()
            for row in rows
        ]
        lines += [
            f"!! {row['name']}: {problem}" for row in rows for problem in row["conflicts"]
        ]
        lines.append(f"-- {len(rows)} in {_ledger.ledger_dir(ledger_dir)}")
        alarm = _ledger_alarm(ledger_dir=ledger_dir)
        if alarm:
            lines.append(alarm)
        return "\n".join(lines)
    pages = []
    for one in name:
        page = _ledger.read_ledger(one, ledger_dir=ledger_dir)
        if not page["exists"] and len(one) >= _MIN_ID_PREFIX:
            pages += [
                _ledger.read_ledger(found, ledger_dir=ledger_dir)
                for found in _ledger.find_ledgers(one, ledger_dir=ledger_dir)
            ] or [page]
        else:
            pages.append(page)
    if json:
        return _json.dumps(pages if len(pages) > 1 else pages[0], indent=2)
    known = ", ".join(row["name"] for row in _ledger.list_ledgers(ledger_dir=ledger_dir))
    live = _live_ids()

    def shown(page: dict) -> str:
        if not page["exists"]:
            return f"(no ledger for {page['name']!r}; known: {known or 'none'})"
        flags = [f"!! {p}" for p in _ledger.ledger_conflicts(page, live_ids=live)]
        return "\n".join([page["text"].rstrip(), *flags])

    return "\n\n".join(shown(page) for page in pages)


def _ledger_mirror_verb(
    names: tuple[str, ...],
    *,
    ledger_dir: str | None,
    json: bool,
    push: bool,
    stale: bool,
    link: bool,
):
    """`crowsnest ledger --push / --stale / --link`: the ledgers' page, from the config file."""
    from crowsnest import ledger_mirror
    from crowsnest.config import ledger_settings

    settings = ledger_settings()
    if link:
        if not settings.url:
            raise SystemExit(
                'no ledger page: add url = "https://.../{name}.md" to [ledgers] in the '
                "config file"
            )
        if not names:
            return settings.page or settings.url
        return "\n".join(ledger_mirror.link(n, settings.url) for n in names)
    if push:
        result = tools.push_ledgers(ledger_dir=ledger_dir)
        if result is None:
            raise SystemExit(
                'nowhere to push: add mirror = "..." to [ledgers] in the config file'
            )
        if json:
            return _json.dumps(result, indent=2)
        if not result["ok"]:
            raise SystemExit(f"crowsnest: {result['error']}")
        return f"pushed {result['files']} ledgers to {result['to']}"
    late = ledger_mirror.stale(
        mirror=settings.mirror, ledger_dir=tools._configured_ledgers(ledger_dir)
    )
    if json:
        return _json.dumps(late, indent=2)
    if not settings.mirror:
        raise SystemExit("no [ledgers] mirror configured: ledgers reach no page")
    if late["names"]:
        print(_ledger_alarm(ledger_dir=ledger_dir))
        raise SystemExit(1)
    return f"every ledger is on its page (last push {_age_of(late['last_ok'])} ago)"


def brief(
    session: str,
    *,
    home: str | None = None,
    all_homes: bool = False,
    json: bool = False,
):
    """openloops' digest for one session: what it has been doing, dated, in its own words.

    Reads no transcript and costs the session nothing. Empty until openloops has digested
    that session; `ol sync` is what fills it.
    """
    result = tools.brief(session, home=home, all_homes=all_homes)
    if json:
        return _json.dumps(result, indent=2)
    s = result["session"]
    out = [f"# {s['label']} — digest  ({s['status']}, {s['cwd']})"]
    if result["digest"] is None:
        out += [
            "",
            f"(no openloops digest yet: {result['why']})",
            "Run `ol sync` first.",
        ]
    else:
        out += ["", result["digest"]["text"].strip()]
    return "\n".join(out)


def live(
    *,
    home: str | None = None,
    all_homes: bool = False,
    brief: bool = False,
    out: str = "",
    json: bool = False,
):
    """What every session is doing now, as the report page's `live/roster` document.

    Per session its address, status, since when, what it waits for and the call in
    flight, every string sanitised as the page sanitises it. The courier writes it into
    the page's `db` each tick, and the page paints a status chip per row from it.

    `--out FILE` writes the document there and prints one line, so a watcher hands the
    file to `write_db` and the document never enters its context. `--json` prints it.
    `--brief` reads no transcript: every `in_flight` is empty. Use the same `--home` or
    `--all-homes` as the page, or its rows will not find their sessions.
    """
    doc = tools.live(home=home, all_homes=all_homes, activity=not brief)
    if out:
        path = Path(out).expanduser()
        path.write_text(_json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return f"wrote live status for {len(doc['sessions'])} sessions, as of {doc['as_of']}, to {path}"
    if json:
        return _json.dumps(doc, indent=2, ensure_ascii=False)
    lines = []
    for row in doc["sessions"]:
        since = _said.parse(row["since"])
        age = _age(since.timestamp()) if isinstance(since, datetime) else "?"
        doing = row["waiting_for"] or "; ".join(row["in_flight"])
        status = shown_status(row["status"], short=True)
        lines.append(f"{status:<8}{age:>4}  {row['address']}  {doing}".rstrip())
    lines.append(f"-- {len(doc['sessions'])} live, as of {_local(doc['as_of'])}")
    return "\n".join(lines)


def recap(
    session: str,
    *,
    home: str | None = None,
    all_homes: bool = False,
    json: bool = False,
    limit: int = 0,
):
    """Five lines about one session, read from disk, without costing it a turn.

    Its status, what it was asked last and what it said last (each with its own time),
    what is in flight, and openloops' digest. Every line is sanitised as the report page
    sanitises it: this is what a watcher writes as the answer to the page's Recap.
    `--limit N` lets a line run to N characters instead of the page's 200 (a long
    reply, read to its owner alone); a clipped line still ends on a whole sentence.
    """
    result = tools.recap(
        session, home=home, all_homes=all_homes, text_limit=limit or None
    )
    if json:
        return _json.dumps(result, indent=2, ensure_ascii=False)
    return "\n".join(result["lines"])


def init(
    *,
    directory: str | None = None,
    home: str | None = None,
    hooks: bool = False,
    force: bool = False,
    dry_run: bool = False,
):
    """Set this directory up as a watching session's home: its CLAUDE.md, data dir, hooks.

    Writes `CLAUDE.md` from the bundled template (never over a different one without
    `--force`, nor into a directory with git repositories beneath it: every session in
    them would load the lookout's rules), creates the data directory, and prints the
    hook lines. `--hooks` adds
    them to your settings for you, after a timestamped backup, removing nothing. The
    `plain-command` hook, which can refuse a command, is added only where the config file
    asks for it (`[plain_commands] sessions = "spawned"`).
    """
    plan = _init.init(
        directory=directory, home=home, hooks=hooks, force=force, dry_run=dry_run
    )
    verb = "would set up" if plan["dry_run"] else "set up"
    lines = [f"{verb} {plan['directory']}"]
    if plan["repos_beneath"]:
        lines.append(
            f"warning: {plan['repos_beneath']} repositories lie beneath this directory, "
            "and every session started in one loads its CLAUDE.md. A lookout belongs in a "
            "directory with none beneath it (#116)."
        )
    for label, row in (
        ("CLAUDE.md", plan["claude_md"]),
        ("data dir", plan["data_dir"]),
        ("user hooks", plan["settings"]),
        ("proj hooks", plan["project_settings"]),
    ):
        lines.append(f"{row['action']:<9}{label:<11}{row['path']}  ({row['reason']})")
    for label, row in (
        ("user", plan["settings"]),
        ("project", plan["project_settings"]),
    ):
        if row["backup"]:
            lines.append(f"backup    {label:<11}{row['backup']}")
    if plan["settings"]["action"] == "skipped":
        for label, row, scope in (
            ("user", plan["settings"], "user"),
            ("project", plan["project_settings"], "project"),
        ):
            lines += [
                "",
                f"## Add these to {row['path']} yourself, or re-run with --hooks",
                _json.dumps(
                    _init.settings_snippet(_init.hooks_for(scope, _init.chosen_hooks())),
                    indent=2,
                ),
                "",
                *[
                    f"- {h['event']}: {h['why']}"
                    for h in _init.hooks_for(scope, _init.chosen_hooks())
                ],
            ]
    else:
        added = plan["settings"]["added"] + plan["project_settings"]["added"]
        if added:
            lines += ["", "## Hooks added"] + [
                f"- {h['event']} ({h['matcher'] or 'any'}, {h['scope']}): {h['command']}"
                + (" [async]" if h["async"] else "")
                for h in added
            ]
    return "\n".join(lines)


def install_skills(
    *,
    target: str | None = None,
    only: str | None = None,
    force: bool = False,
    dry_run: bool = False,
):
    """Link the bundled skills and the subagent into ~/.claude (or `--target`). Idempotent."""
    names = [n for n in (only or "").split(",") if n.strip()] or None
    plan = _skills.install_skills(target=target, only=names, force=force, dry_run=dry_run)
    lines = [f"{'would install' if dry_run else 'installed'} into {plan['target']}"]
    for row in plan["actions"]:
        how = f" ({row['method']})" if row["method"] else ""
        lines.append(
            f"{row['action']:<9}{row['kind']:<7}{row['name']:<18}{row['reason']}{how}"
        )
    return "\n".join(lines)


def _dir_list(spec: str | None) -> list[str]:
    """Directories from a comma-separated list, or from a file with one per line."""
    if not spec:
        return []
    if "," not in spec:
        path = Path(spec).expanduser()
        try:
            is_file = path.is_file()
        except OSError:  # a name too long to stat is not a file (#189)
            is_file = False
        if is_file:
            return [ln.strip() for ln in path.read_text().splitlines() if ln.strip()]
    return [d.strip() for d in spec.split(",") if d.strip()]


def spawn(
    name: str,
    *,
    cwd: str = "",
    prompt: str = "",
    model: str | None = None,
    effort: str = "",
    remote_control: bool = True,
    home: str | None = None,
    profile: str = "",
    binary: str = "",
    add_dirs: str | None = None,
    wait: float = DFLT_WAIT,
    trust: bool = False,
    permission_mode: str | None = None,
    resume: str = "",
    touches: str = "",
    strict: bool = False,
    scheduled: bool = False,
    max_live: int = 0,
    close_finished: bool = False,
    reports_to: str = "",
    for_app: str = "",
    owner_asked: str = "",
    anywhere: bool = False,
    memory_max: str | None = None,
) -> str:
    """Start a named session in `--cwd`; waits for it to register, then prints its row.

    The session runs as this one does: same account (its `CLAUDE_CONFIG_DIR`) and same
    `claude` binary. `--profile NAME` picks another account by name -- a `[[homes]]` name
    from the config file, else a name your `claude-profile` command knows -- and
    `$CROWSNEST_PROFILE` is that choice made once; `--home DIR` spells the home out
    instead, and is then also the registry watched for the new session.

    `--binary PATH` runs a different `claude` for this one spawn, verbatim and unchecked
    -- a spawner may run the line on another machine, where this one's PATH means nothing.
    `$CROWSNEST_CLAUDE_BIN` says it for a shell and `claude_bin` in the config file says
    it once; those two are claims about *this* machine, so they are checked. Each has to
    be a command that exists -- a script on PATH or an absolute path. A shell alias is not
    one: aliases live only in an interactive shell, and a session is started by tmux or a
    bare subprocess, which read no startup files.

    `--add-dirs a,b,c` (or a file path with one directory per line) grants the session
    those directories too, which is how a fleet manager gets every repository of its fleet.

    A `--prompt` holding `$NAME` text the shell did not expand (an escaped `\\$COMMON`) is
    warned about, `$PP` and `$HOME` excepted; `--strict` refuses it instead (#247).

    A `--cwd` or `--add-dirs` folder the account has never trusted is refused with the
    one-time fix (a session there would sit at the trust dialog); `--trust` records it as
    trusted instead -- pass it only when you mean it. Inside a git repository only a record
    up to the repository's root counts, as in Claude Code (#154). If the dialog shows up
    anyway, `--trust` answers it in the tmux pane, and so the external CLAUDE.md imports
    dialog after it (#157); without `--trust` a session stuck at either is closed and the
    command fails with the fix.

    `--permission-mode MODE` starts the session in that Claude Code permission mode
    (`acceptEdits`, `plan`, ..., or `bypass` for `--dangerously-skip-permissions`; `""`
    for claude's own default). Left out: the mode this session itself was started in -- a
    lookout running with `--dangerously-skip-permissions` spawns workers that skip
    permissions too, and one in a normal mode spawns them in that mode; from outside any
    session (cron, a shell), `spawn_permission_mode` from the config file. Skipping
    permissions is never implied.

    `--model` and `--effort` are worth stating on every spawn. Left out, `--model` is
    `spawn_model` from the config file, else `sonnet` (#160); `--model ""` passes none, so
    the session inherits the account's default, which is the expensive one exactly when
    nobody was thinking about cost. Procedural work -- a sweep, a migration, applying a skill across
    repositories -- belongs on a small model at moderate effort; the big models are for
    design, architecture and novel debugging. The printed row echoes what was chosen.

    `--remote-control` **turns Remote Control off** -- the flag inverts its own name
    (`remote_control` defaults `True`; cw renders a `bool = True` keyword as a
    `store_false` switch that keeps the parameter's name). Pass it when you want the new
    session unreachable from claude.ai; leave it out for the default, Remote Control on.
    See #79 for why the obvious rename (`--no-remote-control`) is not a clean fix: it
    would also grab `-n`, which `claude -n NAME` (session naming) already needs.

    `--resume SESSION_ID` continues that session instead of starting a new one: same
    transcript, same Remote Control link; `--prompt` is then its next message.

    The machine's limits come first (#171): a spawn is refused (exit 75) when the machine
    already runs its cap of sessions, or one more would leave too little memory -- the
    config file's `[guard]`. A name in `[guard] protect` (the lookout) is never refused.

    `--memory-max 8G` holds the session, and everything it starts, to that much memory
    (#723): a test that runs away is stopped at the limit, and no other session pays for
    it. Left out: `spawn_memory_max` from the config file, else the limit of the session
    spawning it, else none; `--memory-max ""` is none. It needs Linux's systemd, and a
    machine where the limit would not hold refuses the spawn.

    Once it has started, the work is compared with the work in flight (#306): the files the
    brief names, and `--touches a.py,pkg/*.py` (the files it will touch, globs allowed),
    against the repository's open changes and the live sessions' branches and `files
    touched` fields. A second line then says `overlap: stack on <branch>`, `wait for
    <session>` or `batch with <set>`. Advice, never a refusal; `crowsnest overlap` asks
    the same question without spawning, and `[dispatch_overlap] enabled = false` in the
    config file turns it off.

    `--reports-to NAME` records whom the session reports to, when that is not the session
    spawning it (#219); `crowsnest relations` draws it, and the folders it was started in
    stay on the graph after it exits.

    `--scheduled` makes this one run of schedule NAME (`crowsnest schedule add`, #225): the
    session is named `NAME-YYYYMMDD-HHMM`, and nothing starts (exit 79, `skipped: ...`)
    while an earlier run of NAME in that account is still at work or waiting, or while
    two runs of it are open at all (`--max-live N` raises that, as the schedule says).
    `--close-finished` first closes the earlier runs that can be archived.

    On a machine that serves apps (`[guard] serves_apps = true`), a new session is
    refused unless it says why it runs there: `--for-app "<what it services>"` (open
    loops, an import) or `--owner-asked "<the owner's words>"`. The reason is recorded
    with the spawn. Other work runs on another machine.

    When this box's load is over `[guard] load_per_core_above` and a `[[boxes]]` entry
    has room (#635), the row names that box; `--anywhere` starts the session there
    instead, with that box's own `crowsnest spawn`, in the same folder translated through
    the entry's `paths` (with the prompt, model, effort, permission mode, `--trust`,
    `--for-app` and `--owner-asked`; the account is that box's own).
    """
    if not cwd:
        raise ValueError("spawn requires --cwd <dir>")
    if anywhere:
        kept = [
            flag
            for flag, given in (
                ("--home", home),
                ("--profile", profile),
                ("--binary", binary),
                ("--reports-to", reports_to),
                ("--touches", touches),
                ("--resume", resume),
                ("--scheduled", scheduled),
            )
            if given
        ]
        if kept:
            raise ValueError(
                f"--anywhere cannot carry {', '.join(kept)} to another box: leave "
                f"{'it' if len(kept) == 1 else 'them'} out, or spawn here"
            )
    roomy = None if (resume or scheduled) else _box_with_room(cwd=cwd)

    if close_finished and not scheduled:
        raise ValueError("--close-finished closes a schedule's earlier runs: --scheduled")
    if scheduled:
        from crowsnest import schedule as _schedule
        from crowsnest.account import account_home

        if resume:
            raise ValueError("--scheduled starts a new run; it cannot --resume")
        _schedule.check_name(name)
        # One home for the check and the spawn: the check must read where it starts.
        where = account_home(home=home, profile=profile)
        home, profile = (str(where) if where is not None else None), ""
        live = tools.sessions(home=home)
        # one at work blocks the run whatever is closed: known before anything is
        why = _schedule.blocked(name, live, max_live=len(live) + 1)
        if close_finished and not why:
            try:
                _schedule.close_finished(
                    name,
                    live,
                    close=lambda ids: tools.close(ids, archivable=True, home=home),
                )
            except Exception as exc:  # noqa: BLE001 -- tidying never costs the run
                print(f"could not close finished runs: {exc}")
            live = tools.sessions(home=home)  # closing takes a while: who is there now
        why = why or _schedule.blocked(
            name, live, max_live=max_live or _schedule.MAX_LIVE
        )
        if why:
            print(f"skipped: {why}")
            raise SystemExit(_schedule.EX_SKIPPED)
        name = _schedule.run_name(name)
        wait = max(wait, _schedule.SCHEDULED_WAIT)
    stray = unexpanded_vars(prompt)
    if stray:
        note = (
            f"--prompt holds {', '.join('$' + v for v in stray)}, which the shell did not "
            "expand: the session would receive that literal text"
        )
        if strict:
            raise ValueError(note + " (--strict)")
        warnings.warn(note, stacklevel=2)
    if roomy and anywhere:
        from crowsnest.spawn import pick_memory_max, pick_model, pick_permission_mode

        limit = memory_max  # stated when this box sets one; else the far box's own rule
        if limit is None and (bytes_ := pick_memory_max()):
            limit = str(bytes_)
        mode = pick_permission_mode(permission_mode)  # this box's rule, not the far one's
        chosen = pick_model(model)
        return _spawn_on_box(
            roomy,
            name,
            cwd=cwd,
            prompt=prompt,
            add_dirs=[  # against --cwd, as a local spawn reads them
                posixpath.join(_os.path.expanduser(cwd), _os.path.expanduser(d))
                for d in _dir_list(add_dirs)
            ],
            wait=wait,
            options=[
                f"--model={chosen}",
                *((f"--effort={effort}",) if effort else ()),
                f"--permission-mode={mode}",  # '' too: the far box's default may bypass
                *(("--trust",) if trust else ()),
                *(
                    () if remote_control else ("--remote-control",)
                ),  # the flag turns it off
                *(("--strict",) if strict else ()),
                f"--wait={wait}",
                *((f"--memory-max={limit}",) if limit is not None else ()),
                *((f"--for-app={for_app}",) if for_app else ()),
                *((f"--owner-asked={owner_asked}",) if owner_asked else ()),
            ],
        )
    result = _spawn(
        name,
        cwd=cwd,
        prompt=prompt,
        model=model,
        effort=effort,
        remote_control=remote_control,
        home=home,
        profile=profile,
        binary=binary,
        wait=wait,
        add_dirs=_dir_list(add_dirs),
        trust=trust,
        permission_mode=permission_mode,
        resume=resume,
        reports_to=reports_to,
        for_app=for_app,
        owner_asked=owner_asked,
        memory_max=memory_max,
    )
    # After the spawn, not before: a spawn the guard refuses costs nothing, and the
    # advice is for the dispatcher, who reads it under the row (#306).
    advice = (
        ""
        if resume
        else _overlap_line(
            tools.dispatch_overlap(cwd, files=_csv(touches), prompt=prompt, name=name)
        )
    )
    where = f" in {result['home']}" if result.get("home") else ""
    # The model is echoed because choosing it is the one decision a dispatcher makes by
    # copying the previous command line, and an unstated `--model` inherits the user's
    # default -- so the row says what this session will actually cost to run.
    how = " · ".join(
        filter(
            None,
            (
                result.get("model") or "account's default model",
                effort and f"effort {effort}",
                (limit := result.get("memory_max"))
                and f"at most {limit / 1024**3:.3g} GB of memory",
            ),
        )
    )
    if not result["pid"]:
        row = f"{result['name']}: not confirmed ({result['how']}, {how}){where}"
    else:
        row = (
            f"{result['name']:<20}pid {result['pid']:<8}"
            f"session {result['session_id'][:8]}  {how}  ({result['how']}){where}"
            + (
                f"\n{'':<20}{tools.session_link(url, home=result.get('home'))}"
                if (url := result.get("session_url"))
                else ""
            )
        )
    elsewhere = (
        f"note: this box is over its load threshold ({roomy['here']} per core) and "
        f"{roomy['box'].name} has room ({roomy['there']} per core): `--anywhere` "
        "starts a session there"
        if roomy
        else "note: --anywhere found no other box with room, so it started here"
        if anywhere and not resume
        else ""
    )
    text = "\n".join(filter(None, (row, advice, elsewhere)))
    if result.get("started") and not result["pid"]:
        # Distinct from "nothing started": a caller must wait or look, never retry (#227).
        print(text)
        raise SystemExit(EX_UNREGISTERED)
    return text


def _box_with_room(cwd: str = "", *, local_load=None, read=None) -> dict | None:
    """``{"box", "here", "there"}`` when this box's load per core is over `[guard]
    load_per_core_above` and a `[[boxes]]` entry has room (#635) and a place for ``cwd``
    (its `paths`, the folder as given or resolved), emptiest first; else ``None``. Other
    boxes are read only when this one is over; any failure is no box (advice only)."""
    from crowsnest import offload, resources
    from crowsnest.config import boxes, guard_settings

    try:
        limit = guard_settings().load_per_core_above
        here = (local_load or resources.load_figure)().get("per_core")
        if not limit or not isinstance(here, (int, float)) or here <= limit:
            return None
        known = boxes()
        room = offload.with_room(
            (read or offload.read_boxes)(known), per_core_above=limit
        )
    except Exception:  # noqa: BLE001 -- advice, never a reason to fail a spawn
        return None
    folders = {
        _os.path.expanduser(cwd),
        str(Path(cwd).expanduser().absolute()),
        str(Path(cwd).expanduser().resolve()),
    }
    by_name = {b.name: b for b in known}
    for reading in room:
        box = by_name.get(reading["box"])
        if box and (not cwd or any(box.where(f) for f in folders)):
            return {"box": box, "here": here, "there": reading["load"]["per_core"]}
    return None


def _spawn_on_box(
    roomy: dict,
    name: str,
    *,
    cwd: str,
    prompt: str,
    add_dirs: Sequence[str] = (),
    options: Sequence[str] = (),
    wait: float = 0,
    run=None,
) -> str:
    """Start ``name`` on the box with room (``spawn --anywhere``), and say so. The far
    spawn's exit codes are this one's: a session that started but did not register exits
    ``EX_UNREGISTERED`` here too (wait or look, never retry), and so does a box that did
    not answer in time, since the session may have started there."""
    from crowsnest import offload

    box = roomy["box"]

    def mapped(folder: str) -> str:
        """``folder`` as a path ``box.where`` places (as given, else resolved), or ``''``."""
        here = Path(folder).expanduser()
        for form in (
            _os.path.expanduser(folder),
            str(here.absolute()),
            str(here.resolve()),
        ):
            if box.where(form):
                return form
        return ""

    def there(folder: str) -> str:
        return box.where(mapped(folder)) if mapped(folder) else ""

    far_dirs = []
    for folder in add_dirs:
        if not there(folder):
            raise ValueError(f"--add-dirs folder {folder} has no folder on {box.name}")
        far_dirs.append(there(folder))
    extra = [f"--add-dirs={','.join(far_dirs)}"] if far_dirs else []
    head = (
        f"started on {box.name}, not here: this box is at {roomy['here']} per core, "
        f"{box.name} at {roomy['there']}"
    )
    look = f"look with `ssh {box.ssh} {box.command} show {name}` before trying again"
    try:
        code, out, err = offload.spawn_there(
            box,
            name,
            cwd=mapped(cwd) or cwd,
            prompt=prompt,
            options=[*options, *extra],
            wait=wait,
            **({"run": run} if run else {}),
        )
    except offload.FarTimeout as exc:
        print(f"{name}: {exc}; the session may have started on {box.name}: {look}")
        raise SystemExit(EX_UNREGISTERED) from None
    if code in (EX_UNREGISTERED, SSH_FAILED):
        # 255 is ssh's own: the link may have dropped after the session started
        print(f"{head}\n{out.strip()}\n(not confirmed: {look})")
        raise SystemExit(EX_UNREGISTERED)
    if code != 0:
        why = "\n".join((err or out).strip().splitlines()[-5:])
        print(f"{name}: the spawn on {box.name} exited {code}:\n{why}", file=sys.stderr)
        raise SystemExit(code)  # 75 still means try later, as it does here
    return f"{head}\n{out.strip()}"


def _usage_note(account: str | None, resume: str = "") -> str:
    """The row's usage line, and a warning when its account is far along its week (#298).

    Never fails a spawn: no log, or one it cannot read, says nothing. A resume keeps its
    account, so it says nothing either. ``account`` is the ``--profile`` name; a ``--home``
    path matches a profile only when it is a ``[[homes]]`` name's path.
    """
    if resume:
        return ""
    try:
        from crowsnest import usage as _usage

        got = tools.usage(all_profiles=True)["readings"]
        target = account if account and "/" not in account else None
        line, warning = _usage.spawn_note(got, target=target)
    except Exception:  # noqa: BLE001 -- advice, never a reason to fail a spawn
        return ""
    return "\n".join(filter(None, (line, warning and f"warning: {warning}")))


def _csv(value: str) -> list[str]:
    """``a, b,c`` as ``['a', 'b', 'c']``.

    >>> _csv(' a.py, pkg/*.py ,')
    ['a.py', 'pkg/*.py']
    """
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def _overlap_line(result: dict) -> str:
    from crowsnest.overlap import line as _line

    return _line(result)


def overlap(
    *,
    cwd: str = "",
    touches: str = "",
    prompt: str = "",
    name: str = "",
    json: bool = False,
) -> str:
    """What work about to be dispatched overlaps in flight, and what to do about it (#306).

    `--touches a.py,pkg/*.py` the files the work will touch (globs allowed); `--prompt`
    the brief, whose named files and PR URLs count too; `--cwd` the checkout it will run
    in (default: here); `--name` the session it goes to, left out of the comparison.
    Prints `overlap: stack on <branch>` (one open change shares files with it, or the
    brief links to it), `wait for <session>` (a live session with no change open yet
    touches them), `batch with <set>` (several do), or `no overlap` and why. Runs even
    when `[dispatch_overlap] enabled = false`, which only silences `crowsnest spawn`.
    """
    result = tools.dispatch_overlap(
        cwd, files=_csv(touches), prompt=prompt, name=name, force=True, fetch=True
    )
    if json:
        return _json.dumps(result, indent=2)
    text = _overlap_line(result)
    if text:
        return text
    why = result.get("skipped") or f"{len(result.get('files', []))} file(s) compared"
    notes = "; ".join(result.get("notes", ()))
    return f"no overlap ({why}{'; ' + notes if notes else ''})"


def reap(
    *,
    apply: bool = False,
    home: str | None = None,
    all_homes: bool = False,
    why: str = "",
    json: bool = False,
) -> str:
    """List the sessions safe to close, and why every other one is kept; `--apply` closes.

    A session is closed only when all of these hold: it is not in `[guard] protect`, not
    the session running this, and spawned no live session; it is idle (never busy,
    waiting or running a shell); idle for `[guard] idle_hours` (24 by default); its ledger
    says it is done (triage's *safe to close*), newer than its last prompt; and nothing it
    touched is unlanded -- no uncommitted or untracked change, no operation in progress,
    no commit or branch it made that is not merged into a remote's default branch, no
    stash newer than it. Without `--apply` nothing is closed.
    With it, at most `[guard] max_closes` sessions get SIGTERM (never SIGKILL), each
    re-checked first, and each is logged with the `claude --resume` line that brings it
    back (`crowsnest reaped` lists them). A lookout never runs `--apply` on its own
    judgment: closing sessions is the person's, or a timer's the person set up (on the
    Mac a whenthen job runs it nightly, and again when mem-guard sees memory run short).
    `--why` names what started the run (`nightly`, `memory`) and is logged with each close.

    `--home` takes a path or the name of a `[[homes]]` entry (`iq`, `main`) and covers that
    home alone. Without it, run by a Claude Code session, it covers that session's own
    home, and `--all-homes` every local home; run from a shell or a timer, every local
    home (#181: one account's lookout once closed another account's sessions). The first
    line says which.
    """
    result = tools.reap(apply=apply, home=home, why=why, all_homes=all_homes)
    if json:
        return _json.dumps(result, indent=2)
    lines = []
    for row in result["plan"]:
        s = row["session"]
        verdict = ("CLOSE" if row["close"] else "keep ") + (
            " (child)" if row.get("child") else ""
        )
        why = "" if row["close"] else "  " + "; ".join(row["keep_because"])
        lines.append(
            f"{verdict} {s['name']:<20} {shown_status(s['status'], short=True):<7} {s['idle_hours']:>6.1f}h{why}"
        )
    for c in result["closed"]:
        lines.append(f"{c['name']}: {c['result']} (resume: {c['resume']})")
    head = (
        f"{len(result['would_close'])} of {len(result['plan'])} sessions would close"
        + ("" if apply else " (dry run; --apply closes them)")
        + f"; {result['scope']}"
    )
    return "\n".join([head, *_manager_lines(result), *lines])


def _manager_lines(result: dict) -> list[str]:
    """Who else is acting on the sessions of the homes a closing verb covers (#613).

    >>> lead = {"name": "lead", "session_id": "s1", "home": "iq", "of": "iq",
    ...     "started": 12, "closed": 0, "since": "2026-01-01T10:04:00Z"}
    >>> _manager_lines({"managers": [lead]})
    ['home iq has a session acting on its sessions: lead (s1) started 12 since 10:04 UTC; ask it before closing any there']
    >>> _manager_lines({"managers": [{**lead, "home": "main"}]})[0][:75]
    'home iq has a session acting on its sessions: lead (s1, of home main) start'
    >>> _manager_lines({})
    []
    """
    out = []
    for m in result.get("managers") or []:
        did = " and ".join(
            f"{what} {m[what]}" for what in ("started", "closed") if m.get(what)
        )
        whose = "" if m["home"] == m["of"] else f", of home {m['home'] or '?'}"
        out.append(
            f"home {m['of'] or '?'} has a session acting on its sessions: "
            f"{m['name']} ({m['session_id']}{whose}) {did} since {m['since'][11:16]} "
            "UTC; ask it before closing any there"
        )
    return out


def reaped_line(result: dict, *, hours: float) -> str:
    """One sentence for :func:`tools.reaped`'s result, as a morning brief carries it."""
    done, failed = result["closed"], result["not_closed"]
    by_reaper = [c for c in done if c.get("by") == "reap"]
    whys = sorted({c.get("why") for c in by_reaper if c.get("why")})
    n = len(done)
    parts = [
        f"{len(by_reaper)} by the reaper" + (f" ({', '.join(whys)})" if whys else "")
    ]
    if n - len(by_reaper):
        parts.append(f"{n - len(by_reaper)} by name")
    head = f"{n} session{'' if n == 1 else 's'} closed in the last {hours:g}h"
    head += f": {', '.join(parts)}" if n else ""
    if failed:
        head += f"; {len(failed)} could not be closed"
    return head + "."


def trust(*roots: str, audit: bool = False, owners: str = "", json: bool = False) -> str:
    """Folders a spawn or revive trusts by itself (#559), and `--audit` of what is not yet trusted.

    The `[trust]` table of the config file names trust roots: under them, a spawn or
    revive into the person's own repository (a GitHub `origin` of one of `owners`, not
    under `exclude`, by default forks/, _tmp/ and misc/) records Claude Code's trust as
    `--trust` does. It is OFF by default, and only the person turns it on, in their own
    config file: an agent never edits that line.

    `--audit` is read-only: for each local account, the git working trees under the
    roots it has not trusted, each with whether the setting would trust it and why.
    ROOTS (and `--owners a,b`) stand in for the config's, to look before turning it on.
    """
    from crowsnest import autotrust
    from crowsnest.config import trust_settings

    if not audit and (roots or owners):
        raise ValueError("ROOTS and --owners go with --audit")
    if not audit:
        s = trust_settings()
        state = (
            "on" if s.enabled else "off (the person sets [trust] roots; never an agent)"
        )
        lines = [f"trust roots: {state}"]
        if s.enabled:
            lines.append(f"  roots: {', '.join(s.roots)}")
            lines.append(f"  exclude: {', '.join(s.exclude)}")
            shown = s.owners if s.owners is not None else autotrust.rendered_owners()
            lines.append(f"  owners: {', '.join(shown) or '(none: nothing is trusted)'}")
        lines.append("`crowsnest trust --audit` lists what each account has not trusted.")
        return "\n".join(lines)
    result = autotrust.audit(
        roots=list(roots) or None,
        owners=[o.strip() for o in owners.split(",") if o.strip()] or None,
    )
    if json:
        return _json.dumps(result, indent=2)
    if not result["roots"]:
        return "no trust roots: name some (`crowsnest trust --audit ~/projects`) or set [trust] roots."
    lines = [
        f"{result['trees']} working trees under {', '.join(result['roots'])} "
        f"({result['excluded']} excluded folders skipped); setting "
        + ("on" if result["enabled"] else "off")
    ]
    for home in result["homes"]:
        rows = home["untrusted"]
        if home["unknown"]:
            lines.append(f"{home['name']}: unknown (no trust record on this machine)")
            continue
        lines.append(f"{home['name']}: {len(rows)} not trusted")
        for row in rows:
            mark = "auto" if row["auto"] else "no  "
            lines.append(f"  {mark} {row['folder']}  ({row['why']})")
    return "\n".join(lines)


def reaped(*, hours: float = 24.0, json: bool = False) -> str:
    """What the reaper (and `close`) closed in the last HOURS, each with its resume line.

    The first line is one sentence a morning brief can carry as it is.
    """
    result = tools.reaped(hours=hours)
    if json:
        return _json.dumps(result, indent=2)
    done, failed = result["closed"], result["not_closed"]
    head = reaped_line(result, hours=hours)
    lines = [head]
    lines += [f"  {c['name']}: {c['resume']}" for c in done]
    lines += [f"  {c['name']}: {c['result']}" for c in failed]
    return "\n".join(lines)


def find(*query: str, kind: str = "", limit: int = 20, json: bool = False) -> str:
    """Find a session, an ask, an approval or an answer by what you remember of it (#332).

    QUERY is words that must all match: a name, a word that was said, the start of an id
    (four characters or more), and `2h`, `3d`, `1w`, `today` or `yesterday` for when. Best
    first, as the page's search box ranks them: an id, then a name, then the words; what
    waits on you before the rest. Each line ends with the link that opens it on the page.
    `--kind approval|ask|answer|session` (or several, `ask,answer`) says what to look
    through; the answers to your own questions only when it names them, since reading
    them takes longer. `--limit 0` shows every match.

    What it prints is your own sessions' text: keep it out of public issues and commits.
    Sessions already closed are in `crowsnest recent`.
    """
    if int(limit) < 0:
        raise SystemExit("crowsnest find: --limit is a number of at least 0")
    from crowsnest.courier import printable
    from crowsnest.find import asks as _asks

    kinds = [k.strip() for k in kind.split(",") if k.strip()]
    rest = "" if kinds else "Answers were not looked through: --kind answer."
    try:
        result = tools.find(
            " ".join(query),
            limit=int(limit) or None,
            **({"kinds": kinds} if kinds else {}),
        )
    except ValueError as exc:
        raise SystemExit(f"crowsnest find: {exc}") from None
    if json:
        return _json.dumps(result, indent=2)
    if not result["found"]:
        return (
            f"nothing matches {result['query']!r}. A session already closed: "
            f"crowsnest recent {result['query']}" + (f"\n{rest}" if rest else "")
        )
    lines = []
    for row in result["found"]:
        lines.append(
            f"{row['kind']}  {row['short_id']}  "
            f"{_one_line(_asks(row), 100) or row['title'] or '(no name)'}  "
            f"{_when(row['time'])}"
        )
        name = row["session"] if _asks(row) or row["session"] != row["title"] else ""
        about = [p for p in (name, row["project"], row["state"].replace("_", " ")) if p]
        if about:
            lines.append(f"    {' · '.join(about)}")
        if row["link"]:
            lines.append(f"    {row['link']}")
    more = result["count"] - len(result["found"])
    if more:
        lines.append(f"{more} more: another word narrows them, --limit 0 shows them all.")
    if rest:
        lines.append(rest)
    return "\n".join(printable(line) for line in lines)


def recent(*query: str, days: float = 0, limit: int = 0, json: bool = False) -> str:
    """Sessions closed recently, to find one again and go back (#514).

    Each closed session (by the reaper or by `close`) is recorded when `[guard]
    recent_days` is above 0: its name, folder, repository, what its ledger says it did
    and left open, and how to resume it. With QUERY words, only the sessions holding
    them, most first; else the window, newest first. Read this before searching every
    transcript. `--days N` widens or narrows the window (default: `recent_days`, else 30).
    """
    if float(days) < 0 or int(limit) < 0:
        raise ValueError("--days and --limit are numbers of at least 0")
    result = tools.recent(
        " ".join(query), days=float(days) if days else None, limit=int(limit) or None
    )
    if json:
        return _json.dumps(result, indent=2)
    found = result["sessions"]
    if result["query"].strip() and not result["words"]:
        return f"no words to match in {result['query']!r} (two letters or more)."
    if not found:
        where = f" matching {result['query']!r}" if result["query"] else ""
        return f"no session closed in the last {result['days']:g} days{where}."
    lines = []
    for doc in found:
        head = f"{doc.get('closed_at', '')[:16]}  {doc.get('name', '')}"
        if doc.get("repo"):
            head += f"  {doc['repo']}"
        lines.append(head)
        for label, key in (("did", "did"), ("open", "open")):
            if doc.get(key):
                lines.append(f"    {label}: {' '.join(str(doc[key]).split())[:160]}")
        lines.append(f"    resume: {doc.get('resume', '')}")
        if doc.get("link"):
            lines.append(f"    link: {doc['link']}")
    return "\n".join(lines)


def after_close(*, tell: bool = False, briefs: bool = False, json: bool = False) -> str:
    """Tell the sessions that waited on an issue that it has closed (#215).

    Reads what each live session's ledger names under `open questions` (or in a `state`
    that says it is blocked or waiting), and what those issues and pull requests are now.
    Alone it only lists them, and changes nothing. With `--tell`, each idle session is told
    once, in one message, about what closed since an earlier `--tell` run saw it open. A
    busy one is told by a later run. The notice names
    references and quotes the session's own line, never an issue's text. Nothing runs this
    on a schedule unless you add it to one.

    A session that ended while it waited cannot be told: it is listed as `brief`, and
    `--briefs` prints what somebody needs to take its work up. Nothing is started.
    """
    result = tools.after_close(tell_them=tell)
    if json:
        return _json.dumps(result, indent=2)
    ended = result.get("briefs", ())
    if briefs:
        return "\n\n".join(b["text"] for b in ended) or "no ended session's wait is over."
    lines = [
        f"brief    {b['session']:<20} {', '.join(b['refs'])}  "
        "(it ended; --briefs prints what to take up)"
        for b in ended
    ]
    for row in result["due"]:
        refs = ", ".join(row["refs"])
        lines.append(f"closed   {row['session']:<20} {refs}  ({row['result']})")
    for row in result["waiting"]:
        lines.append(f"{row['state']:<8} {row['session']:<20} {row['url']}")
    for repo, why in result["refresh"]["failed"].items():
        lines.append(f"could not list {repo}: {why}")
    return "\n".join(lines) or "no live session's ledger names an issue it waits on."


def after_comment(*, tell: bool = False, json: bool = False) -> str:
    """Wake the sessions that wait for an answer on an issue somebody commented on (#628).

    Reads what each live session's ledger names where it asks something (`open questions`,
    or a `state` that says it waits), and the comments and pull request reviews made there
    since it was last looked at, or since it ended its turn.
    Alone it only lists them, and changes nothing. With `--tell`, each idle session is told
    once, in one message with links; a busy one is told by a later run. A comment wakes and
    never authorises: it does not show who wrote it, and the message says so. Claims,
    comments by bots and by people outside the repository, and those whose id the session's
    transcript holds wake nobody. Nothing runs this on a schedule unless you add it to one.
    """
    result = tools.after_comment(tell_them=tell)
    if json:
        return _json.dumps(result, indent=2)
    lines = [
        f"comment  {row['session']:<20} {', '.join(row['refs'])}  ({row['result']})"
        for row in result["due"]
    ]
    for row in result["waiting"]:
        held = f"  ({row['held']})" if row.get("held") else ""
        word = "unknown" if row.get("unread") else "nothing"
        lines.append(f"{word}  {row['session']:<20} {row['url']}{held}")
    for repo, why in result["failed"].items():
        lines.append(f"could not read {repo}: {why}")
    return "\n".join(lines) or "no live session's ledger names an issue it waits on."


def archivable(*evidence: str, recorded: str = "", json: bool = False):
    """Say that this session can be archived: run it from inside the session (#303).

    Say it when every PR you opened is merged or held with a `Held:` line, nothing of
    yours is uncommitted, and nothing is owed. EVIDENCE is the short why ("PR #12
    merged, CI green"). It writes your ledger's state as `done — EVIDENCE` and records the
    claim under your session id. The roster marks you `[archivable]`, and `close
    --finished` lists you first, only when the closing check agrees: unlanded work of
    your own keeps you, whatever you said. Being prompted again, or rewriting the state,
    withdraws the claim, and so does any input after it: another session's message, a
    queued prompt, a background job's notice.

    EVIDENCE that says something is open, held or owed is refused. When what remains is
    not yours to finish and already stands in an issue, or in a PR with its `Held:` line,
    name it with `--recorded "owner/repo#N, <URL>"` and let EVIDENCE say what you did:
    `crowsnest archivable "PR #12 merged, CI green" --recorded owner/repo#14`.
    """
    doc = tools.archivable(" ".join(evidence), recorded=recorded)
    if json:
        return _json.dumps(doc, indent=2)
    released = "".join(
        f"\n  released {d['target']}"
        + (f" (failed: {d['error']})" if d.get("error") else "")
        for d in doc.get("released") or ()
    )
    asks = (
        f"\n  but your ledger still asks the person, which keeps you: {doc['asks']}"
        "\n  once each is in an issue, write `open questions: none` and run this again"
        if doc.get("asks")
        else ""
    )
    said = f"{doc['name']}: state: {doc['state']} (claim recorded {doc['at']})"
    return said + asks + released


def _one(given: tuple, verb: str) -> str:
    """The one optional TARGET a verb takes."""
    if len(given) > 1:
        raise ValueError(f"{verb} takes one issue or PR at a time")
    return given[0] if given else ""


def claim(
    target: str,
    *,
    take_over: bool = False,
    hours: float | None = None,
    json: bool = False,
):
    """Claim issue or PR TARGET for this session: run it before you start on it (ADR 0002).

    TARGET is its URL or owner/name#N. It sets an issue's status to In progress and
    posts one comment saying who has it: on a private repository your session's name,
    account and claude.ai link; on a public one only your session id. Where another
    session holds a live claim, or the status says someone has it and no claim says
    who, it refuses (exit 3) and names the holder: take another issue, or ask.
    `--take-over` only on the holder's or the owner's word. Running it again renews your
    claim (it lasts `[gh_claims] hours`, 24 by default). Repositories outside
    `[gh_claims] repos` (or inside `never`, a team's) get a local record only.
    """
    doc = tools.claim(target, take_over=take_over, hours=hours)
    if json:
        return _json.dumps(doc, indent=2)
    where = doc.get("comment_url") or doc.get("why") or "kept on this machine"
    local = (
        "" if doc.get("posted") else " (local only: only this machine's sessions see it)"
    )
    return (
        f"claimed {doc.get('ref') or doc['target']} until {doc['until']}: {where}{local}"
    )


def release(*target: str, json: bool = False):
    """Release this session's claim on TARGET, or, with no TARGET, every claim it holds.

    Run it when you stop working on an issue without finishing it, and when you finish
    (a merged PR that closes the issue releases it too). The comment then says released,
    and a status your claim set that still reads In progress goes back to Todo.
    """
    done = tools.release(_one(target, "release"))
    if json:
        return _json.dumps(done, indent=2)
    if not done:
        return "no live claims to release"
    return "\n".join(
        f"released {d.get('ref') or d['target']}"
        + (f" (failed: {d['error']})" if d.get("error") else "")
        for d in done
    )


def claims(
    *target: str,
    mine: bool = False,
    recover: str = "",
    tick: bool = False,
    refresh: bool = False,
    json: bool = False,
):
    """Who is working on what: TARGET's claims on GitHub, or this machine's own record.

    With TARGET (an issue's URL or owner/name#N), what GitHub says: who holds it, and
    each claim, live or released. Without, the claims this machine's sessions made,
    live first, read locally (`--mine`: this session's). `--recover ID` turns the
    session id a public claim shows into that session's transcript and claude.ai
    link, when one of this machine's homes has it. `--tick` is what a timer runs every
    few minutes: it renews the claims of this machine's live sessions before they lapse,
    and releases those of sessions that ended; with `--refresh` it renews every live
    claim now, which rewrites its comment in the current format (say, once a
    `[gh_claims] resolver` link is configured); it is a whole tick, so it also releases
    the claims of sessions that ended.

    Anyone who meets a session id in a claim comment: its "who is this?" link (the
    resolver, behind the owner's login) shows the session's name, machine, state and
    claude.ai link; on the machine it ran on, `--recover ID` does the same from here.
    """
    if (tick or refresh) and target:
        raise SystemExit(
            "--tick and --refresh act on every claim of this machine; drop the TARGET"
        )
    if tick or refresh:
        done = tools.claims_tick(refresh=refresh)
        if json:
            return _json.dumps(done, indent=2)
        return (
            f"claims: {len(done['renewed'])} renewed, {len(done['released'])} released, "
            f"{len(done['lost'])} lost, {len(done['errors'])} failed"
            + "".join(f"\n  failed {e['target']}: {e['error']}" for e in done["errors"])
        )
    target = _one(target, "claims")
    doc = tools.claims(target, mine=mine, recover_id=recover)
    if json:
        return _json.dumps(doc, indent=2)
    if recover:
        return f"{doc['session_id']}: {doc['link'] or '(no Remote Control link)'}  {doc['transcript']}"
    if target:
        head = f"{doc['ref']} ({doc['state']}, status {doc['status'] or 'none'})"
        held = doc["holders"]
        lines = [head + (": free" if not held else "")]
        for h in held:
            lines.append(
                f"  held by {h['session'] or '?'}: {h['why']}"
                + (f" until {h['until']}" if h.get("until") else "")
            )
        for c in doc["claims"]:
            lines.append(
                f"  {c['state']:8} {c['session']}  {c['at']}  {c['comment_url']}"
            )
        return "\n".join(lines)
    rows = doc["claims"]
    if not rows:
        return "no claims recorded on this machine"
    return "\n".join(
        f"{'live ' if c['live'] else c.get('state', ''):8} {c['name'] or c['session_id'][:8]}"
        f"{'@' + c['account'] if c.get('account') else ''}  {c['target']}"
        f"  until {c.get('until', '')}{'' if c.get('posted') else '  (local only)'}"
        for c in rows
    )


def _checked_on_stderr(done: int, total: int) -> None:
    """Progress for a long closing check (#228): a line every ten sessions and at the end,
    on stderr so a ``--json`` result on stdout stays clean."""
    if done == total or done % 10 == 0:
        print(f"checked {done}/{total} sessions", file=sys.stderr, flush=True)


@contextlib.contextmanager
def _said_when_slow(text: str, *, after: float = 20.0):
    """Says ``text`` once on stderr when the block takes longer than ``after`` seconds."""
    timer = threading.Timer(
        after, print, args=(text,), kwargs={"file": sys.stderr, "flush": True}
    )
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


def close(
    *names: str,
    dry_run: bool = False,
    finished: bool = False,
    archivable: bool = False,
    idle_hours: float | None = None,
    home: str | None = None,
    all_homes: bool = False,
    json: bool = False,
    with_children: bool = False,
    include_shell: bool = False,
    verified: str | None = None,
) -> str:
    """Close the sessions you name; `--finished` lists what to name, and closes nothing.

    `--verified 'WHY'` (#644) is your word, on the record, that the one session you name
    is finished: you read its ledger and checked its PRs. It skips the unlanded check,
    which keeps on any doubt, and logs WHY with the resume line. A protected session, one
    that is busy, waiting or running a shell, a parent of a live session and one with
    text in its prompt box are still kept. One name only. `--dry-run` shows what it would
    override. An agent passes it only with the person's own words for that session.

    Which home it looks in is `crowsnest reap`'s rule (#181): run by a session without
    `--home`, its own home; `--all-homes` every local home. The lines `--finished`
    proposes carry the same scope, so they run the same wherever they are pasted.

    `--include-shell` (#532) also closes a named session that is running a command of its
    own (`shell` in the roster) when its ledger says it is done: a finished session left
    with a long command (a watch, a server) otherwise stays open. The command ends with it.

    `--with-children` (#381) first closes the named sessions' live children, deepest first,
    each through the same checks (a child that a check keeps stays, and keeps its parent):
    the way to close a session that spawned others without naming each. Only you run it.

    NAMES are whole session names or ids, never a prefix (an id is safer: a name passes to
    the next session that takes it). Naming a session stands in for
    two of the reaper's checks -- how long it has been idle and whether its ledger says it
    is done -- and nothing else: a protected session, the one running this, a parent of a
    live session, one that is busy, waiting or running a shell, and one with unlanded work
    are all kept, with the reason. Each close is re-checked, sent SIGTERM (never SIGKILL),
    and logged with the `claude --resume` line that brings it back (in its own account).
    `--dry-run` only says what would happen.

    A session you name is given longer than a reap's (ten minutes, two for one git
    command) before a slow checkout keeps it, and the reason then names that checkout. Not
    when you name more than eight, nor with `--archivable`, `--with-children` or
    `--include-shell`. A
    folder that a deploy writes over is no one's unlanded work: list it in the config
    file, `[guard] drop_zones = ["~/deploys/site"]`.

    `--finished` lists first the *archivable* sessions (#303): each said so with
    `crowsnest archivable`, was not prompted since, and the closing check agrees,
    however recently it stopped. Then the sessions idle for `--idle-hours` (default
    `[guard] idle_hours`) that pass the reaper's other checks: *finished* when the ledger
    says done, *review* when it says nothing (shown with their last words, for you to
    decide); one whose last message asks you something is listed apart and kept. It prints a `crowsnest close --archivable` line for the first and a
    `crowsnest close` line for the finished, by id. `--archivable` closes only sessions
    whose claim still holds when it runs. A lookout proposes
    that line; the person runs it. Review sessions are never in it: add one by its id
    once you have read it.
    """
    if finished and names:
        raise ValueError(
            "name sessions to close, or pass --finished to list them, not both"
        )
    if verified is not None and finished:
        raise ValueError("--verified closes a session you name, not with --finished")
    if verified is not None and not verified.strip():
        raise ValueError("--verified needs the reason you checked")
    if finished:
        result = tools.finished(
            idle_hours=idle_hours,
            home=home,
            all_homes=all_homes,
            progress=_checked_on_stderr,
        )
        return _json.dumps(result, indent=2) if json else _finished_page(result)
    if not names:
        raise ValueError("name the sessions to close, or pass --finished to list them")
    with _said_when_slow("still working: a slow checkout, or a session slow to exit"):
        result = tools.close(
            names,
            apply=not dry_run,
            archivable=archivable,
            home=home,
            all_homes=all_homes,
            with_children=with_children,
            include_shell=include_shell,
            verified=verified or "",
        )
    if json:
        return _json.dumps(result, indent=2)
    lines = [f"?     {n:<20} {why}" for n, why in result["unknown"].items()]
    for row in result["plan"]:
        s = row["session"]
        verdict = "CLOSE" if row["close"] else "keep "
        why = "" if row["close"] else "  " + "; ".join(row["keep_because"])
        lines.append(
            f"{verdict} {s['name']:<20} {shown_status(s['status'], short=True):<7} {s['idle_hours']:>6.1f}h"
            f"  ledger: {row['ledger']}{why}"
        )
        if row.get("overrides"):
            lines.append(f"      overrides: {row['overrides']}")
    if result.get("verified"):
        lines.append(f"verified: {result['verified']}")
    for c in result["closed"]:
        lines.append(f"{c['name']}: {c['result']} (resume: {c['resume']})")
    extra = result.get("children") or []
    head = (
        f"{len(result['would_close']) - len(extra)} of {len(set(names))} named sessions "
        + ("closed or tried" if result["applied"] else "would close (dry run)")
    )
    if extra:
        head += f", and {len(extra)} of their children"
    head += f"; {result['scope']}"
    return "\n".join([head, *_manager_lines(result), *lines])


#: How many of a session's steps the page prints; `--json` has them all.
_STEPS_SHOWN = 5


def _closeout_lines(rows: dict, listed: list[str]) -> list[str]:
    """The steps the listed sessions may still have to take, for a person to read."""
    out: list[str] = []
    failed: dict[str, list[str]] = {}
    for sid in listed:
        found = rows[sid].get("closeout") or {}
        steps = [s["next"] for s in found.get("steps") or ()]
        said = [f"      {s}" for s in steps[:_STEPS_SHOWN]]
        if more := len(steps) - len(said):
            said.append(f"      and {more} more (--json)")
        if unknown := len(found.get("unknown") or ()):
            said.append(f"      {unknown} that could not be told (--json)")
        if found.get("error"):
            failed.setdefault(found["error"], []).append(sid)
        if said:
            out += [f"  {rows[sid]['session']['name']}  {sid}", *said]
    out += [f"  not read for {len(ids)} of them: {why}" for why, ids in failed.items()]
    if not out:
        return []
    return ["", "Maybe still to do (shown only: no list or command here uses it):", *out]


def _finished_page(result: dict) -> str:
    """`close --finished` as a person reads it: archivable, finished, review, the lines."""
    rows = {r["session"]["session_id"]: r for r in result["plan"]}
    # read across homes, each row names its home, so no reader takes another
    # account's sessions for their own (#613)
    homes = {r["session"].get("home") or "?" for r in result["plan"]}
    width = max(map(len, homes)) if len(homes) > 1 else 0

    def line(sid: str) -> str:
        s = rows[sid]["session"]
        home = f"{s.get('home') or '?':<{width}}  " if width else ""
        return f"  {home}{s['name']:<24} {sid}  {s['idle_hours']:>6.1f}h  {s['cwd']}"

    archivable = result.get("archivable") or []
    finished = [i for i in result["finished"] if i not in archivable]
    head = (
        f"{len(archivable)} archivable, {len(result['finished'])} finished, "
        f"{len(result['review'])} to review, {len(result.get('asking') or ())} asking "
        f"you, of {len(result['plan'])} live sessions "
        f"in {result.get('scope') or 'every local home'}; nothing was closed."
    )
    out = [head, *_manager_lines(result)]
    if result.get("not_checked"):
        out.append(
            f"{len(result['not_checked'])} sessions were not checked (their checks timed "
            "out, so they were kept): run it again."
        )
    if archivable:
        out += ["", "Archivable (said so, and the closing check agrees):"]
        out += [line(n) for n in archivable]
    if finished:
        out += [
            "",
            (
                f"Finished (idle {result['idle_hours']:g}h or more, nothing unlanded, "
                "the ledger says done):"
            ),
        ]
        out += [line(n) for n in finished]
    if result["review"]:
        out += [
            "",
            (
                f"Review (idle {result['idle_hours']:g}h or more, nothing unlanded, the "
                "ledger says nothing; read, then close the done ones by id):"
            ),
        ]
        for sid in result["review"]:
            out.append(line(sid))
            words = rows[sid].get("last_words") or "(no reply in view)"
            out.append(f"      {words}")
    if result.get("asking"):
        out += ["", "Asks you (kept until you answer):"]
        for sid in result["asking"]:
            out += [line(sid), f"      {rows[sid]['keep_because'][0]}"]
    out += _closeout_lines(rows, [*archivable, *finished, *result["review"]])
    if result.get("archive_command"):
        out += ["", f"To close the archivable ones: {result['archive_command']}"]
    if result["command"]:
        out += ["", f"To close the finished ones: {result['command']}"]
    return "\n".join(out)


def revive(
    name: str,
    *,
    cwd: str = "",
    prompt: str = "",
    model: str | None = None,
    effort: str = "",
    resume_within_hours: float = 168.0,
    resume_prompt: str = tools.DFLT_RESUME_PROMPT,
    home: str | None = None,
    confirm: float = tools.DFLT_CONFIRM_S,
    trust: bool = False,
) -> str:
    """Make sure a session named NAME runs: resume the last one under that name, else start one.

    For a watchdog restarting a lookout. A live session of that name is left alone.
    Otherwise the last session that had the name is resumed (when its transcript changed
    within `--resume-within-hours`), which keeps its Remote Control link, so a phone
    still open on it reconnects; it is sent `--resume-prompt`. With nothing to resume, a
    new session starts in `--cwd` with `--prompt`, and its new link is pushed to
    `[guard] notify`.

    A resumed session comes back on the model and effort it last ran on, read from its
    transcript (`-m`/`-e` override); the output says where each was read from, and a
    session whose transcript records none gets no `--model`, never the reviver's own.

    Do not repair a session's settings by typing `/model` or `/effort` into it: that saves
    the value as the account's default for every *new* session, so it is not a safe way
    to fix many sessions. Revive them instead, which passes each its own.

    `--confirm N` watches a resumed process N seconds before saying it resumed: one that
    exits is resumed once more, and one that exits again fails, saying why, and starts
    nothing fresh, so its link is kept for the next try (#347). At most 120.

    A machine runs one session of a name: with `--home`, when NAME runs in another
    account, the answer is `elsewhere`, saying which, and nothing is started.
    `--trust` accepts the folder's trust dialog, as `spawn --trust` does: a session that
    ran in a worktree under bypass permissions never recorded it.
    """
    if not cwd:
        raise ValueError("revive requires --cwd <dir>")
    r = tools.revive(
        name,
        cwd=cwd,
        prompt=prompt,
        model=model,
        effort=effort,
        resume_within_hours=resume_within_hours,
        resume_prompt=resume_prompt,
        home=home,
        confirm=confirm,
        trust=trust,
    )
    if r["action"] == "elsewhere":
        return f"{r['name']}: not started. {r['how']}"
    link = (
        tools.session_link(r["session_url"], home=r.get("home") or home)
        or "no Remote Control link"
    )
    same = " (same link)" if r["action"] == "resumed" and r["same_link"] else ""
    if r.get("retried"):
        same += f" (on a second try: pid {r['retried']} exited)"
    extra = f": {r['how']}" if r.get("how") else ""
    return (
        f"{r['name']}: {r['action']} pid {r['pid']} {link}{same}{extra}"
        + _settings_line(r)
    )


def _settings_line(r: dict) -> str:
    """` [model X (source), effort Y (source)]` for a started session; '' when not started."""
    if not r.get("pid"):
        return ""
    model = f"{r['model']} ({r['model_source']})" if r.get("model") else "no --model"
    effort = f"{r['effort']} ({r['effort_source']})" if r.get("effort") else "no --effort"
    return f"  [model {model}, effort {effort}]"


def revive_killed(
    *,
    dry_run: bool = False,
    status: str = "busy,waiting,shell",
    model: str | None = None,
    effort: str = "",
    resume_prompt: str = tools.DFLT_RESUME_PROMPT,
    home: str | None = None,
    armed: bool = False,
    confirm: float = tools.DFLT_CONFIRM_S,
    trust: bool = False,
) -> str:
    """Reboot recovery: resume every unfinished session whose process is gone, each on its own model and effort.

    Lists them first (`--status`, default busy,waiting,shell: what was in flight; idle
    ones are left), resumes each through the spawn gate with the model and effort it
    last ran on, read from its transcript (`-m`/`-e` override them all), then lists what
    is still down. A machine too full to hold them all stops at its cap; run it again.
    `--dry-run` only lists. `--home` covers one account (a path or a `[[homes]]` name).

    After a reboot the registry has no dead records left, so the event log is read too:
    five or more registry `exited` lines within three minutes of each other (needs
    `[courier] record_registry = true`) are a kill, and each such session whose transcript
    is still there is resumed from it (#347).

    `--armed` also takes an idle session whose transcript ends with a watcher still armed
    (a `Monitor` or a background task that never reported, such as a lookout's
    `crowsnest watch`): it was idle only between events, and its watcher died with it.

    `--confirm N` watches each resumed process N seconds, as `revive --confirm` does.
    `--trust` accepts each folder's trust dialog, as `revive --trust` does.
    """
    statuses = tuple(x.strip() for x in status.split(",") if x.strip())
    got = tools.revive_killed(
        home=home,
        statuses=statuses,
        dry_run=dry_run,
        model=model,
        effort=effort,
        resume_prompt=resume_prompt,
        armed=armed,
        confirm=confirm,
        trust=trust,
    )

    def row(k: dict) -> str:
        was = f"{k['model'] or '?'} / {k['effort'] or '?'}"
        watched = ", ".join(a["description"] or a["tool"] for a in k.get("armed", ()))
        shown = shown_status(k["status"])
        status = f"{shown}, watching: {watched}" if watched else shown
        return f"  {k['name']} ({status}) {was}  {k['cwd']}"

    lines = [f"killed, unfinished: {len(got['before'])}"]
    lines += [row(k) for k in got["before"]]
    if dry_run:
        return "\n".join(lines + ["(dry run: nothing started)"])
    lines.append(f"started: {len(got['started'])}")
    lines += [
        f"  {r['name']} pid {r['pid']}"
        + (f" (on a second try: pid {r['retried']} exited)" if r.get("retried") else "")
        + _settings_line(r)
        for r in got["started"]
    ]
    lines += [f"  FAILED {r['name']}: {r['how']}" for r in got["failed"]]
    lines += [f"  REFUSED {r['name']}: {r['why']}" for r in got["refused"]]
    lines.append(f"still down: {len(got['after'])}")
    lines += [row(k) for k in got["after"]]
    return "\n".join(lines)


def rewatch(
    name: str,
    *,
    min_minutes: float = 30.0,
    text: str = tools.DFLT_REWATCH_TEXT,
    home: str | None = None,
    max_nudges: int = tools.DFLT_MAX_NUDGES,
    owner_minutes: float = tools.DFLT_OWNER_MINUTES,
) -> str:
    """Wake the lookout NAME when no `crowsnest watch` runs under it (#177).

    A watch that stays off is said once. With a higher `--max-nudges` the gap doubles from
    `--min-minutes` (cap 12 h). When none is answered, the owner is told once through
    `[guard] notify`, `--owner-minutes` after the first at the earliest, and nobody is woken
    again until the watch state changes. A lookout can end the nudges with `rewatch-decline`
    (#629).

    For a watchdog, beside `revive`. Without a watcher an `ask`, `tell` or `start` intent
    waits unread. A live, idle lookout with none is sent `--text` through its inbox; a busy one is left alone and asked again next tick. Prints one
    line: the action and why.
    """
    r = tools.rewatch(
        name,
        min_minutes=min_minutes,
        text=text,
        home=home,
        max_nudges=max_nudges,
        owner_minutes=owner_minutes,
    )
    extra = f": {r['reason']}" if r.get("reason") else ""
    return f"{r['name']}: {r['action']}{extra}"


def rewatch_decline(name: str, reason: str = "", *, home: str | None = None) -> str:
    """Tell the watchdog NAME will not restart its `crowsnest watch`, and why (#629).

    Run by the lookout when a rewatch nudge arrives and restarting is not wanted or not
    possible. Nudges stop until its watch runs again or the session restarts.
    """
    r = tools.rewatch_decline(name, reason, home=home)
    return f"{r['name']}: declined: {r['reason']}"


def keep(
    name: str,
    *,
    cwd: str = "",
    prompt: str = "",
    prompt_file: str = "",
    model: str | None = None,
    home: str | None = None,
    rewatch: bool = False,
    off: bool = False,
    on: bool = False,
    reset: bool = False,
    quiet: bool = False,
    json: bool = False,
) -> str | None:
    """Keep the session NAME running on this machine: one supervisor tick (#561).

    For a scheduler, every minute or few (`whenthen add`, cron). Cheap when all is well:
    a registry read, no model. NAME is running when a live session has the name and its
    pid is a running claude, never because a tmux pane of that name exists.

    Not running: `revive` brings it back (the last session of that name resumed, which
    keeps its Remote Control link; else a fresh one in `--cwd` with `--prompt` or
    `--prompt-file`). Tries back off (1, 2, 4... minutes, at most 30); after 3 the owner
    gets one push, after 8 it stops trying and pushes again; `--reset` starts again. A
    leftover tmux session of that name with no claude in it is renamed aside, never
    killed. `--off` stops keeping it (a session closed on purpose), `--on` resumes.
    `--rewatch` also makes sure a running lookout's `crowsnest watch` runs (`rewatch`).
    Before a restart it asks `claude auth status`, as the new session would be: not logged
    in, nothing is started, one push says so, and it comes back after the login.
    A machine runs one session of a name: with `--home`, while NAME runs in another
    account, nothing is started and no try is counted; the output and one push say which.
    `--quiet` prints only what is news (a restart, a failure, no login), the same thing at
    most once an hour, so that an empty log means the session is running.
    The flags can live in the config file instead, as `[keep.NAME]` with `cwd`,
    `prompt_file`, `model`, `home` and `rewatch`.
    The crowsnest page says plainly while a kept session is not running.
    """
    if prompt_file:
        prompt = Path(prompt_file).expanduser().read_text(encoding="utf-8")
    out = tools.keep(
        name,
        cwd=cwd,
        prompt=prompt,
        model=model,
        home=home,
        rewatch_too=rewatch,
        off=off,
        on=on,
        reset=reset,
    )
    if json:
        return _json.dumps(out, indent=2)
    if quiet and not out.get("news", out["action"] != "busy"):
        return None  # not "": that prints an empty line
    from crowsnest import keep as _keep

    if out["action"] in ("alive", "off", "on", "reset"):
        line = f"{name}: {out['action']}"
        if out.get("pid"):
            line += f" (pid {out['pid']})"
        if out.get("rewatch"):
            line += f"; watch: {out['rewatch']['action']}"
        return line
    if out["action"] == "restarted":
        warned = f". Note: {out['warning']}" if out.get("warning") else ""
        return f"{name}: restarted ({out.get('restarted')}), pid {out.get('pid')}{warned}"
    if out["action"] == "busy":
        return f"{name}: another keep tick is restarting it"
    if out["action"] == "elsewhere":
        return f"{name}: not started. {out['elsewhere']['why']}"
    return f"{name}: {out['action']}. {_keep.line(out)}" + (
        f" Last error: {out['last_error']}" if out.get("last_error") else ""
    )


#: How much lower the one-shot `guard tick` runs the resource check's close pass.
GUARD_PASS_NICE = 10

#: How much lower the whole one-shot `guard tick` runs (#638): a monitor yields to the
#: sessions it watches, most of all when the machine is busy.
GUARD_TICK_NICE = 10


def _vanished_window(gone: Mapping) -> str:
    """The window a vanished check compared, in words: since when, which after a silence
    of the guard is further back than :data:`crowsnest.vanished.WINDOW_S`."""
    from crowsnest.vanished import WINDOW_S, utc

    if gone.get("since"):
        return f"since {utc(gone['since'])}"
    minutes = round(WINDOW_S / 60)
    return "in the last " + (
        f"{minutes} minutes" if minutes % 60 else f"{minutes // 60} h"
    )


def _vanished_why(gone: Mapping) -> str:
    """What ended the sessions of a vanished check, in words."""
    from crowsnest.vanished import utc

    if gone.get("restarted"):
        return f"the machine restarted at {utc(gone['restarted'])}"
    return "killed"


def guard_tick(*, home: str | None = None) -> str:
    """What the guard timer runs: OOM tiers, then the reaper in `[guard] reap`'s mode.

    Runs niced, and only one at a time: while an earlier tick still runs, it says so and
    does nothing (#638)."""
    try:  # up to GUARD_TICK_NICE, not past it: a timer may already lower it
        _os.nice(max(0, GUARD_TICK_NICE - _os.nice(0)))
    except (OSError, AttributeError):  # AttributeError: no os.nice on Windows
        pass
    from crowsnest.guard import failed

    out = tools.guard_tick(home=home, nice=GUARD_PASS_NICE)
    if out.get("skipped"):
        return f"{out['at']} skipped: {out['skipped']}"
    mem = out["memory"]
    lines = [
        f"{out['at']} sessions {out['sessions']}/{out['cap'] or '-'} "
        f"available {mem.get('MemAvailable', '-')} MB, reap mode {out['mode']}, "
        f"oom tiers set on {len(out['oom']['set'])} pids"
        + (f", {len(out['oom']['errors'])} errors" if out["oom"]["errors"] else "")
    ]
    if twice := out.get("double_runner"):
        pushed = out.get("double_runner_pushed")
        said = "" if pushed is None else (", pushed" if pushed else ", not pushed")
        lines.append(f"  two runners{said}: {twice}")
    gone = out.get("vanished") or {}
    if gone.get("lost"):
        lines.append(
            f"  {gone.get('gone')} of {gone.get('seen')} sessions seen "
            f"{_vanished_window(gone)} vanished ({_vanished_why(gone)}, not closed by "
            "crowsnest); not told before:"
        )
        lines += [
            f"    {row['name'] or row['session_id']}: {row['resume']}"
            for row in gone["lost"]
        ]
    if gone.get("error"):
        lines.append(f"  vanished check: {gone['error']}")
    reaped = out.get("reap")
    if reaped:
        for row in reaped["plan"]:
            s = row["session"]
            verdict = "CLOSE" if row["close"] else "keep"
            why = "" if row["close"] else ": " + "; ".join(row["keep_because"])
            lines.append(
                f"  {verdict} {s['name']} ({shown_status(s['status'])}, {s['idle_hours']}h){why}"
            )
        lines += [f"  {c['name']}: {c['result']}" for c in reaped["closed"]]
    checked = out.get("resources") or {}
    if checked and not checked.get("error"):
        from crowsnest.resources import _line

        lines += [f"  {line}" for line in _line(checked["reading"])]
        lines += [f"  crossed: {why}" for why in checked["crossed"].values()]
        if checked.get("notified") is not None:
            lines.append(f"  pushed: {checked['notified']}")
        from crowsnest.resources import beacon_line

        if said := beacon_line(checked):
            lines.append(f"  {said}")
        handed = checked.get("handover")
        if handed:
            room = f", box with room: {handed['room']}" if handed.get("room") else ""
            lines.append(
                f"  load handed to {handed.get('to')}{room}"
                if handed.get("delivered")
                else f"  load not handed to {handed.get('to')}: {handed.get('why')}"
            )
        biased = checked.get("biased") or {}
        if biased.get("set"):
            lines.append(
                "  outside processes moved ahead of the sessions in the OOM order: "
                + ", ".join(str(pid) for pid in biased["set"])
            )
        if biased.get("restored"):
            lines.append(
                "  outside processes given their OOM bias back: "
                + ", ".join(str(pid) for pid in biased["restored"])
            )
        if biased.get("unsupported"):
            lines.append(f"  bias: {biased['unsupported']}")
        if biased.get("error") or biased.get("errors"):
            lines.append(f"  bias: {biased.get('error') or '; '.join(biased['errors'])}")
        for key, what in _GUARD_NOTES.items():
            if checked.get(key):
                lines.append(f"  {what}: {checked[key]}")
        command = (checked.get("proposal") or {}).get("command")
        if command:
            lines.append(f"  proposed: {command}")
    if broken := failed(out):
        print("\n".join(lines))
        raise SystemExit("guard tick failed in part: " + "; ".join(broken))
    return "\n".join(lines)


#: What `guard tick` says of the resource check's own trouble, by its result's key.
_GUARD_NOTES = {
    "state_error": "its state cannot be written",
    "state_reset": "its state was damaged and begun again",
    "page_error": "its page was not written",
}


def guard_report(*, to: str = "", stale: bool = False) -> str:
    """Write the resource guard's page: load, memory and disk with the Claude sessions'
    share, the top sessions and processes, what the guard closed and what it proposes.

    It reads the figures again (about a second) unless `--stale`, and keeps the last
    tick's proposal. The page is written under the data folder; `--to PATH` or
    `--to HOST:PATH` also sends it there. It names your sessions: send it only where you
    alone can read it.
    """
    out = tools.guard_report(to=to, fresh=not stale)
    lines = [f"page: {out['path']}"]
    if out["to"]:
        lines.append(f"sent: {out['to']}")
    lines += [f"crossed: {why}" for why in out["crossed"].values()]
    command = out["proposal"].get("command")
    if command:
        lines += ["proposed (yours to run):", f"  {command}"]
    return "\n".join(lines)


def _triage_history(since: str, *, json: bool) -> str:
    """`triage --history SINCE`: the unclassified share per day (#599)."""
    out = tools.triage_share(since=None if since == "all" else since)
    if json:
        return _json.dumps(out, indent=2)
    if not out["days"]:
        return (
            f"no triage counts since {since} under {out['root']} (the guard's history "
            "keeps them: [guard] resources = true)."
        )
    lines = [
        "day (UTC)   host        samples  unclassified  needs you  working",
        "                                 (share)       (mean)     (mean)",
    ]
    for d in out["days"]:
        share = d["unclassified_share"]
        shown = "-" if share is None else f"{share:.0%}"
        n = max(d["samples"], 1)
        lines.append(
            f"{d['from'][:10]:<11} {d['host'][:11]:<11} {d['samples']:>7}  "
            f"{shown:>12}  {d['counts']['needs_you'] / n:>9.1f}  "
            f"{d['counts']['working'] / n:>7.1f}"
        )
    return "\n".join(lines)


def guard_history(
    *, since: str = "1d", host: str = "", csv: bool = False, json: bool = False
) -> str:
    """The guard's metrics history: one line of figures per tick, for capacity planning.

    Kept by `guard tick` with `[guard] resources = true` (turn it off with `[guard]
    history = false`) under the data folder, one file per machine and month: load,
    memory, swap, disk, the bin, sessions by status, the largest sessions. `--since`
    is how far back (`90m`, `24h`, `7d`; `all` for everything), `--host` one machine's
    lines, `--csv` the flat columns for a spreadsheet or a plot, `--json` the lines.
    """
    import csv as _csv_mod
    import io

    from crowsnest import history

    out = tools.guard_history(since=None if since == "all" else since, host=host or None)
    if json:
        return _json.dumps(out, indent=2)
    rows = out["rows"]
    if csv:
        buffer = io.StringIO()
        writer = _csv_mod.DictWriter(buffer, fieldnames=list(history.COLUMNS))
        writer.writeheader()
        writer.writerows(history.flat(r) for r in rows)
        return buffer.getvalue().rstrip("\n")
    if not rows:
        return f"no history since {since} under {out['root']} (it needs [guard] resources = true)."
    lines = [
        "time              host        load/core  avail%  swap GB  free GB  bin GB  sessions"
    ]
    for r in rows:
        f = history.flat(r)
        lines.append(
            f"{str(f['at'])[:16]:<17} {str(f['host'])[:11]:<11} "
            f"{f['load.per_core']!s:>9}  {f['mem.available_percent']!s:>6}  "
            f"{f['mem.swap_gb']!s:>7}  {f['disk.free_gb']!s:>7}  {f['bin.gb']!s:>6}  "
            f"{f['claude.sessions']!s:>8}"
            + (f"  crossed: {f['crossed']}" if f["crossed"] else "")
        )
    return "\n".join(lines)


def guard_schedule(
    *,
    every: str = "5m",
    confirmed_by: str = "",
    replace: bool = False,
    dry_run: bool = False,
) -> str:
    """Have whenthen run `crowsnest guard tick` every `--every` (5m): the guard on a Mac,
    where `guard units` (systemd) does not apply.

    In `[guard] reap = "apply"` mode a tick ends sessions, so the job needs
    `--confirmed-by WHO` (who asked for it); `-d` (`--dry-run`) shows the echo line first.
    `whenthen runs crowsnest-guard` lists its runs; `whenthen rm crowsnest-guard` stops it.
    """
    out = tools.guard_schedule(
        every=every, confirmed_by=confirmed_by, replace=replace, dry_run=dry_run
    )
    said = ("(dry run) " if dry_run else "") + str(out.get("echo") or out["job"])
    notes = [str(w) for w in out.get("warnings") or ()]
    lines = [said, f"  runs: {out['command']}  (reap mode now: {out['mode']})"]
    return "\n".join(lines + [f"  ! {n}" for n in notes])


def guard_units(*, to: str = "", force: bool = False) -> str:
    """Print the systemd units that run `crowsnest guard tick`; `--to DIR` writes them.

    On a server: `crowsnest guard units --to /etc/systemd/system && systemctl
    daemon-reload && systemctl enable --now crowsnest-guard.timer`. Where whenthen
    already runs the guard (`guard schedule`), two runners would double every alert:
    printing warns on stderr, and `--to` refuses unless `--force`. Under `sudo` the
    check reads root's whenthen store.
    """
    out = tools.guard_units(to=to, force=force)
    for warning in out.get("warnings") or ():
        print(f"crowsnest: warning: {warning}", file=sys.stderr)
    if out["written"]:
        return "wrote " + ", ".join(out["written"])
    return "\n".join(f"# --- {name}\n{text}" for name, text in out["units"].items())


def open(session: str, *, home: str | None = None, all_homes: bool = False) -> str:
    """Raise `session`'s terminal on the desktop, or say where it runs when none is found."""
    result = _open_session(session, home=home, all_homes=all_homes)
    return f"{result['name']}: {result['how']} ({result['detail']})"


# `--profile` collides with `--prompt` on `p`, and the parser drops the short flag from
# both rather than guess. `--prompt` is the flag this verb exists for, so it keeps `-p`
# and `--profile` gets no short form; `--cwd` keeps `-c` beside `--close-finished`. `_cw`
# is the parser's documented function-attribute tier, a plain dict so declaring this costs
# no import.
spawn._cw = {
    "params": {
        "prompt": {"flags": ["-p", "--prompt"]},
        "cwd": {"flags": ["-c", "--cwd"]},
    }
}

# `--unread` collides with `--unanswered` on `u`; `-u` was `--unanswered`'s first, and
# callers (the hatchway profiles) pass it, so it keeps it and `--unread` has none.
questions._cw = {"params": {"unanswered": {"flags": ["-u", "--unanswered"]}}}


def canary(
    session: str,
    *,
    profile: str,
    host: str = "",
    wait: float = 300.0,
    notify: str = "",
    json: bool = False,
    cases: str = "",
    key_file: str = "",
    dest: str = "",
    ended: str = "",
    no_tell: bool = False,
    identity: str = "",
    known_hosts: str = "",
    forced_gate: bool = False,
):
    """Send one canary message to SESSION through `hatchway gate --profile PROFILE` (on
    HOST over ssh) and wait for it to answer with the word it was given.

    One line: `ok: answered in the path's own words` or `FAILED at STAGE: DETAIL`, where
    STAGE is send, held, failed, delivery, landed or answer; exits 1 on a failure, after a
    push to `--notify` (default the courier's approve_notify, else [guard] notify) and a
    message to the first live `[courier] watcher` (unless `--no-tell`). Meant for a
    schedule, so a broken message path is found before a real message is lost. When the
    sender's per-hour limit is used up it prints `skipped: ...` and exits 75.

    `--cases direct,wrong-name,gone,ended,unmarked,read-back` sends one message per case instead and
    checks where each landed and as whose words, one line each, then the second yeses
    the signed cases cost (0 is the rule). The signed cases need `--key-file`, the private
    key the connector signs with (`--dest` its mark destination), so they run where that
    key is, as its owner; `ended` needs `--ended NAME`, a session that ended; `unmarked` is
    the control, which must reach the watching session as a connector's request;
    `read-back` carries the owner's yes to one harmless action read back to them, and must
    reach the lookout under the yes note.

    `--identity FILE` and `--known-hosts FILE` are the ssh key and known-hosts file for
    HOST (for a user with no home, such as a connector's). `--forced-gate`: that key's
    forced command on HOST is the gate itself, so each request is sent alone and the
    gate's own `--agent` and `--profile` apply; PROFILE is then only a label.
    """
    names = [n.strip() for n in cases.split(",") if n.strip()]
    got = tools.canary(
        session,
        profile=profile,
        host=host,
        wait=float(wait),
        notify=notify or None,
        cases=names,
        key_file=key_file,
        dest=dest,
        ended=ended,
        tell_lookout=not no_tell,
        identity=identity,
        known_hosts=known_hosts,
        forced_gate=forced_gate,
    )
    if json:
        line = _json.dumps(got, ensure_ascii=False)
    elif names:
        line = "\n".join(
            [_canary_case_line(r) for r in got["cases"]]
            + [f"second yeses (signed cases): {got['yeses']}"]
        )
    elif got["ok"]:
        line = f"ok: {session} answered {got['word']} (intent {got['intent']})"
    else:
        line = f"FAILED at {got['stage']}: {got['detail']} (intent {got['intent'] or 'none'})"
    if got["stage"] == "busy":  # nothing was checked: try later, not an alarm
        print(f"skipped: {got['detail']}")
        raise SystemExit(EX_TEMPFAIL)
    if not got["ok"]:
        print(line)
        raise SystemExit(1)
    return line


def _canary_case_line(record: dict) -> str:
    """One case of a canary run, as one line.

    >>> _canary_case_line({'case': 'gone', 'ok': True, 'to': 'x', 'delivery': 'watcher',
    ...                    'as': 'owner', 'yeses': 0, 'stage': 'done', 'detail': '', 'intent': 'i'})
    'ok gone (to x): watcher, as owner, 0 second yeses (intent i)'
    """
    head = "ok" if record["ok"] else f"FAILED at {record['stage']}"
    how = f"{record.get('delivery') or '?'}, as {record.get('as') or '?'}"
    tail = "" if record["ok"] else f": {record['detail']}"
    return (
        f"{head} {record['case']} (to {record['to']}): {how}, {record['yeses']} second "
        f"yeses{tail} (intent {record['intent'] or 'none'})"
    )


def land(*numbers: int, repo: str = "", json: bool = False) -> str:
    """Hand your ready PR to the repository's standing lander, instead of merging it (#304).

    NUMBERS default to the open PR of the branch checked out here (name several for a
    stack), `--repo` to this checkout's origin. The lander validates them with the other
    ready changes and replies on the PR, and to this session: Landed, or Sent back with
    the reason. When the repository does not land through the lander, it says so: land
    it yourself then.
    """
    outs = [tools.land(int(n), repo=repo) for n in numbers] or [
        tools.land(None, repo=repo)
    ]
    if json:
        return _json.dumps(outs, indent=2)
    return "\n".join(
        f"{o['repo']}#{o['number']}: {'queued' if o['queued'] else 'NOT queued'}: {o['why']}"
        for o in outs
    )


def _lander_line(r: dict) -> str:
    line = f"{r['repo']}: {r['state']}"
    if r.get("waiting_on"):
        line += f" (waiting on {r['waiting_on']})"
    for key in ("landed", "sent_back"):
        if r.get(key):
            line += f"; {key.replace('_', ' ')} " + ", ".join(x["id"] for x in r[key])
    if r.get("held"):
        line += "; held " + ", ".join(h["id"] for h in r["held"])
    if r.get("dry_run"):
        line += "; would land " + (", ".join(r.get("would_land", [])) or "nothing")
        line += "".join(
            f"; would send back {x['id']}: {x['why'] or 'undecided'}"
            for x in r.get("would_send_back", [])
        )
    if r.get("replied"):  # what an earlier tick could not say
        line += "; answered late " + ", ".join(x["id"] for x in r["replied"])
    if r.get("settle_errors"):
        line += "; still owed: " + "; ".join(r["settle_errors"])
    if r.get("note"):
        line += f"; {r['note']}"
    if r.get("checkout_error"):
        line += f"; git said: {r['checkout_error']}"
    if r.get("state_error"):
        line += f"; not written down: {r['state_error']}"
    return line


def lander_tick(
    repo: str = "", *prs: int, dry_run: bool = False, json: bool = False
) -> str:
    """What the lander's timer runs: one pass over REPO, or over every `[lander."o/r"]`.

    `--dry-run` validates the batch and says what would land and what would be sent
    back, writing nothing to the forge; with PRS it takes those PRs as the queue,
    labelled or not, so a repository can be measured before it is enrolled.
    """
    out = tools.lander_tick(repo, dry_run=dry_run, only=[int(n) for n in prs])
    if json:
        return _json.dumps(out, indent=2)
    return (
        "\n".join(_lander_line(r) for r in out)
        or "no [lander] repositories in the config"
    )


def lander_on(repo: str) -> str:
    """Make REPO land through the standing lander (a variable on the repository)."""
    tools.lander_switch(repo, True)
    return f"{repo}: the lander is on; sessions hand off with `crowsnest land`"


def lander_off(repo: str) -> str:
    """Stop REPO's lander: sessions land their own changes again; queued ones are sent back."""
    out = tools.lander_switch(repo, False)
    sent = ", ".join(s["id"] for s in out["sent_back"]) or "none"
    return f"{repo}: the lander is off; sent back: {sent}"


def memory(
    *, top: int = 0, json: bool = False, orphans: bool = False, kill: str = ""
) -> str:
    """What each live session on this machine holds in memory: its process tree's RSS,
    the largest children by command, the total and the machine's figure (read-only).

    `--top N` lists only the N largest sessions; `--json` prints the whole report.
    `--orphans` (#518) lists instead the processes sessions left running after they
    exited (adopted by init/launchd, still naming a session that is gone), with their
    size, the session's name when the recent-sessions record has it, and one `kill`
    line for you to run or not. Nothing is killed: a dev server may be wanted.
    `--orphans --kill 60:0e4a606e,61:0e4a606e` is that line: it lists the orphans again
    and sends SIGTERM only to a pid still among them as the same process (#547).
    """
    from crowsnest import memory as _memory

    if kill:
        if not orphans:
            raise ValueError(
                "--kill goes with --orphans: crowsnest memory --orphans --kill PIDS"
            )
        done = tools.memory_kill_orphans(_memory.parse_kill(kill))
        return (
            _json.dumps(done, indent=2) if json else "\n".join(_memory.kill_lines(done))
        )
    if orphans:
        found = tools.memory_orphans()
        return (
            _json.dumps(found, indent=2)
            if json
            else "\n".join(_memory.orphan_lines(found))
        )
    report = tools.memory()
    if json:
        return _json.dumps(report, indent=2)
    return "\n".join(_memory.lines(report, limit=top))


def queue(name: str = "", *, json: bool = False, offline: bool = False) -> str:
    """Every lander's and cadence's status: one line each; STOPPED when its tick is late (#201).

    A lander that reads as stopped, or is not this box's, is looked up on its repository
    (#654): the line then says where it runs now. ``--offline`` reads only this box's files.
    """
    from crowsnest.queues import line

    docs = tools.queue(name, locate=False if offline else None)
    if json:
        return _json.dumps(docs, indent=2)
    return "\n".join(line(d) for d in docs) or "no queues"


def cadence_request(name: str, *items: str, json: bool = False) -> str:
    """Ask cadence NAME to run for ITEMS (apps; * for everything) at its next window.

    Use it instead of deploying yourself when the deploy cadence is on: a refusal says
    the cadence is off, and then you deploy as before.
    """
    out = tools.cadence_request(name, items)
    if json:
        return _json.dumps(out, indent=2)
    return f"{name}: {'accepted' if out['accepted'] else 'REFUSED'}: {out['why']}"


def cadence_tick(name: str, *, now: bool = False, json: bool = False) -> str:
    """What the cadence's timer runs: the command once, for everything requested, when due."""
    out = tools.cadence_tick(name, now_please=now)
    if json:
        return _json.dumps(out, indent=2)
    line = f"{name}: {out['state']}"
    if out.get("waiting_on"):
        line += f" (waiting on {out['waiting_on']})"
    if out.get("commands"):
        line += f"; ran {len(out['commands'])} command(s) for {out['requests']} requests, log {out['log']}"
    return line


def cadence_on(name: str) -> str:
    """Switch cadence NAME on: sessions request instead of running the command."""
    tools.cadence_switch(name, True)
    return f"{name}: the cadence is on"


def cadence_off(name: str) -> str:
    """Switch cadence NAME off: sessions run the command themselves again."""
    out = tools.cadence_switch(name, False)
    return f"{name}: the cadence is off ({out['pending']} requests were pending; run `crowsnest cadence tick {name} --now` first to cover them)"


def standing_add(
    session: str,
    *,
    every: str,
    text: str = "",
    text_file: str = "",
    label: str = "",
    replace: bool = False,
    dry_run: bool = False,
    json: bool = False,
) -> str:
    """Keep a standing watch: whenthen tells SESSION the text every EVERY (30m, 2h, 1d).

    Use it instead of a session-only CronCreate job for anything that must outlive the
    session's memory (a compaction loses those, and recurring ones expire after 7 days).
    The text is `--text`, `--text-file`, or stdin. Each tick is `crowsnest tell SESSION
    --exact --busy-ok`; `crowsnest standing ls` says when one is overdue.
    """
    from pathlib import Path

    if text_file:
        text = Path(text_file).expanduser().read_text()
    elif not text and sys.stdin is not None and not sys.stdin.isatty():
        text = sys.stdin.read()
    out = tools.standing_add(
        session, text, every=every, label=label, replace=replace, dry_run=dry_run
    )
    if json:
        return _json.dumps(out, indent=2, default=str)
    said = ("(dry run) " if dry_run else "") + str(out.get("echo") or out["name"])
    problem = (out.get("clock") or {}).get("problem")
    notes = [*(out.get("warnings") or []), *([problem] if problem else [])]
    return "\n".join([said, *(f"warning: {n}" for n in notes)])


def standing_ls(*, session: str = "", json: bool = False) -> str:
    """Standing watches on this machine: target, period, last good tick, OVERDUE first."""
    rows = tools.standing_ls(session=session or None)
    if json:
        return _json.dumps(rows, indent=2)
    if not rows:
        return "no standing watches"

    def line(r: Mapping) -> str:
        flag = f"OVERDUE by {r['overdue_s'] // 60}m" if r["overdue"] else r["state"]
        return (
            f"{flag:>18}  {r['name']}  -> {r['session']}  ({r['when']}); "
            f"last {r['last_status'] or 'never'}, last ok {r['last_ok_at'] or 'never'}"
        )

    return "\n".join(line(r) for r in rows)


def standing_rm(name: str) -> str:
    """Stop standing watch NAME (as `standing ls` lists it); whenthen keeps it aside."""
    out = tools.standing_rm(name)
    return f"stopped {name}; its definition is kept at {out.get('kept_at')}"


def schedule_add(
    name: str,
    *,
    cwd: str = "",
    prompt: str = "",
    prompt_file: str = "",
    every: str = "",
    cron: str = "",
    model: str | None = None,
    effort: str = "",
    add_dirs: str = "",
    home: str | None = None,
    profile: str = "",
    permission_mode: str | None = None,
    confirmed_by: str = "",
    max_live: int = 0,
    close_finished: bool = False,
    for_app: str = "",
    owner_asked: str = "",
    memory_max: str | None = None,
    replace: bool = False,
    dry_run: bool = False,
    json: bool = False,
) -> str:
    """Start session NAME in `--cwd` with the prompt on a calendar (`--every 1w`, `--cron`).

    whenthen runs `crowsnest spawn NAME --scheduled` at each time: the run is named
    `NAME-YYYYMMDD-HHMM`; none starts while an earlier run is at work or waiting, or while
    two are open. What a run cannot inherit is decided now and written into it: the
    account (`--home`/`--profile`, else this one) and the permission mode (else the one
    `spawn` would pick here). `--model` defaults as `spawn`'s does. The prompt is
    `--prompt`, `--prompt-file`, or stdin. A schedule starts an agent unattended:
    `--confirmed-by WHO` says who asked for it (`-d` first to read the echo line).
    `--max-live N` lets N runs be open at once (default 2). `--close-finished` has each
    run first close the earlier ones that said they can be archived, when the checks of
    `crowsnest close --archivable` agree.
    On a machine that serves apps, `--for-app` or `--owner-asked` says why its runs
    belong there, as for `spawn`; without one, `add` refuses.
    `--memory-max 8G` holds each run to that much memory, as for `spawn`.
    `crowsnest schedule ls` lists them.
    """
    if not cwd:
        raise ValueError("schedule add requires --cwd <dir>")
    if prompt_file:
        prompt = Path(prompt_file).expanduser().read_text()
    elif not prompt and sys.stdin is not None and not sys.stdin.isatty():
        prompt = sys.stdin.read()
    out = tools.schedule_add(
        name,
        cwd=cwd,
        prompt=prompt,
        every=every,
        cron=cron,
        model=model,
        effort=effort,
        add_dirs=add_dirs,
        home=home,
        profile=profile,
        permission_mode=permission_mode,
        confirmed_by=confirmed_by,
        max_live=max_live,
        close_finished=close_finished,
        for_app=for_app,
        owner_asked=owner_asked,
        memory_max=memory_max,
        replace=replace,
        dry_run=dry_run,
    )
    if json:
        return _json.dumps(out, indent=2, default=str)
    said = ("(dry run) " if dry_run else "") + str(out.get("echo") or out["job"])
    problem = (out.get("clock") or {}).get("problem")
    notes = [*(out.get("warnings") or []), *([problem] if problem else [])]
    return "\n".join([said, *(f"warning: {n}" for n in notes)])


def changeset_show(ref: str, *, json: bool = False) -> str:
    """The changes REF (owner/name#N) belongs with: what it needs through `Depends-On`
    lines, what needs it, and the order they land in. Reads GitHub; changes nothing."""
    try:
        got = tools.changeset_show(ref)
    except ValueError as exc:
        raise SystemExit(f"crowsnest changeset: {exc}") from None
    if json:
        return _json.dumps(got, indent=2)
    lines = [f"{len(got['changes'])} changes, landing order:"]
    for k in got["order"]:
        c = got["changes"].get(k, {})
        needs = f"  needs {', '.join(c['needs'])}" if c.get("needs") else ""
        lines.append(
            f"  {k}  {c.get('state', '?').lower():<7}{needs}  {c.get('title', '')}"
        )
    lines += [f"  ! {e}" for e in got["errors"]]
    lines += [f"  - ignored: {e}" for e in got.get("skipped", ())]
    return "\n".join(lines)


def changeset_validate(ref: str, *, again: bool = False, json: bool = False) -> str:
    """Validate REF's change set together before any of it lands: check out every open
    change's head, install them into one fresh environment (each consumer against the
    others' heads, not their releases), and run the gate of each change that needs
    another (`[changeset.gates] "owner/name"`, else pytest). Only changes under trusted
    owners (this one's, the `[lander]` repositories', `[changeset] owners`) by members
    are run. Python repositories only. The verdict is kept per plan; `--again` runs it
    anyway. Exit 1 on `fail` (a gate, or the trees do not install together), 2 on
    `environment` (an error of the set, or a clone that failed: nobody's change)."""
    try:
        got = tools.changeset_validate(ref, again=again)
    except ValueError as exc:
        raise SystemExit(f"crowsnest changeset: {exc}") from None
    if json:
        text = _json.dumps(got, indent=2)
    else:
        cached = " (cached)" if got.get("cached") else ""
        lines = [f"{got['verdict']}{cached}: {len(got.get('installs') or ())} trees"]
        for k, c in got["consumers"].items():
            lines.append(f"  {c['verdict']:<5} {k}  ({c['gate']})")
            lines += [f"      {t}" for t in c["tail"].strip().splitlines()[-15:]]
        if got.get("install"):
            lines.append("  the trees do not install together:")
            lines += [
                f"      {t}" for t in str(got["install"]).strip().splitlines()[-15:]
            ]
        if got.get("environment"):
            e = got["environment"]
            lines.append(f"  environment: {e['step']}")
            lines += [f"      {t}" for t in str(e["tail"]).strip().splitlines()[-15:]]
        text = "\n".join(lines)
    code = {"fail": 1, "environment": 2}.get(got["verdict"], 0)
    if code:
        print(text)
        raise SystemExit(code)
    return text


def schedule_ls(*, json: bool = False) -> str:
    """Scheduled sessions on this machine: when, the last run, and the run live now."""
    rows = tools.schedule_ls()
    if json:
        return _json.dumps(rows, indent=2)
    if not rows:
        return "no scheduled sessions"
    return "\n".join(
        f"{r['name']}  ({r['when']}; next {r['next']}); last {r['last_status'] or 'never'}"
        + (f" ({r['last_session']['label']})" if r["last_session"] else "")
        + (
            "; open: "
            + ", ".join(
                f"{o['label']} ({shown_status(o['status'])})" for o in r["open_runs"]
            )
            if r["open_runs"]
            else ""
        )
        for r in rows
    )


def schedule_rm(name: str) -> str:
    """Stop schedule NAME (or its whenthen job, `schedule-NAME`)."""
    out = tools.schedule_rm(name)
    return f"stopped {out.get('removed')}; its definition is kept at {out.get('kept_at')}"


_commands = [
    roster,
    usage,
    pace,
    show,
    link,
    serve,
    turns,
    brief,
    recap,
    live,
    lineage,
    relations,
    triage,
    digest,
    day,
    groups,
    synopsis,
    handoff,
    told,
    questions,
    item,
    log,
    tell,
    mark_check,
    post,
    report,
    publish,
    courier,
    canary,
    seen,
    unseen,
    later,
    done,
    note,
    undo,
    watch,
    ledger,
    hook,
    spawn,
    overlap,
    revive,
    rewatch,
    rewatch_decline,
    keep,
    revive_killed,
    reap,
    reaped,
    find,
    recent,
    after_close,
    after_comment,
    trust,
    close,
    archivable,
    claim,
    release,
    claims,
    land,
    queue,
    memory,
    open,
    init,
    install_skills,
    second_yeses,
]

#: Commands under a group word. The attention verbs a person types are top-level; the
#: machine side of the store (what a courier runs) sits under `crowsnest attention`.
_groups = {
    "attention": {"export": attention_export, "import": attention_import},
    "intent": {
        "answer": intent_answer,
        "held": intent_held,
        "approvals": intent_held,
        "queued": intent_queued,
        "limit": intent_limit,
        "hold": intent_hold,
        "put": intent_put,
        "mark": intent_mark,
        "mark-key": intent_mark_key,
        "show": intent_show,
        "status": intent_status,
        "verify": intent_verify,
        "withdraw": intent_withdraw,
    },
    "config": {"get": config_get, "set": config_set, "unset": config_unset},
    "guard": {
        "tick": guard_tick,
        "units": guard_units,
        "schedule": guard_schedule,
        "report": guard_report,
        "history": guard_history,
    },
    "lander": {"tick": lander_tick, "on": lander_on, "off": lander_off},
    "standing": {"add": standing_add, "ls": standing_ls, "rm": standing_rm},
    "schedule": {"add": schedule_add, "ls": schedule_ls, "rm": schedule_rm},
    "changeset": {"show": changeset_show, "validate": changeset_validate},
    "cadence": {
        "request": cadence_request,
        "tick": cadence_tick,
        "on": cadence_on,
        "off": cadence_off,
    },
}


#: The exit code of a spawn the guard refused: try again later (sysexits' EX_TEMPFAIL).
EX_TEMPFAIL = 75

#: The exit code of a spawn that started but has not registered yet (#227): do not retry.
EX_UNREGISTERED = 76
#: ssh's own exit code: the link failed, maybe after the far command started.
SSH_FAILED = 255

#: The exit code of a claim another session holds (``crowsnest claim``, ADR 0002).
EX_HELD = 3


def _cli_warning(
    message: Warning | str,
    category: type[Warning],
    filename: str,
    lineno: int,
    line: str | None = None,
) -> str:
    """A warning as a person at the command line should read it: no file, no line.

    >>> _cli_warning(UserWarning('kept the default mode'), UserWarning, 'x.py', 1)
    'crowsnest: warning: kept the default mode\\n'
    """
    return f"crowsnest: warning: {message}\n"


def _cli_convention():
    """cw's default reading (``cw.ARGH``) with the type hints resolved: this module's
    ``from __future__ import annotations`` makes every hint a string, which cw would
    otherwise read raw, so an ``int`` or ``float`` option arrived as the text typed (#63)
    and, since cw 0.1.17, each command warned so on every run."""
    import dataclasses

    import cw

    return dataclasses.replace(cw.ARGH, resolve_hints=True)


CLI_CONVENTION = _cli_convention()


def mk_parser():
    """The ``crowsnest`` command's parser: every command and group, read under
    :data:`CLI_CONVENTION`."""
    import cw

    # A group cannot sit in a list of commands, so the tree is a mapping: the list's own
    # names, as cw derives them, plus the groups.
    return cw.mk_parser(
        {**cw.commands_from(_commands, convention=CLI_CONVENTION), **_groups},
        prog="crowsnest",
        description=__doc__.splitlines()[0],
        convention=CLI_CONVENTION,
    )


def main(argv: list[str] | None = None) -> None:
    """Dispatch the ``crowsnest`` command. Bare ``crowsnest`` runs :func:`roster`."""
    import cw

    warnings.formatwarning = _cli_warning

    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("-") and argv[0] not in ("-h", "--help"):
        argv = [DEFAULT_COMMAND, *argv]
    parser = mk_parser()
    from crowsnest.ghclaims import ClaimHeld, ForgeError
    from crowsnest.guard import SpawnRefused
    from crowsnest.switchboard import EX_NOPERM, MarkRefused

    try:
        code = cw.run(parser, argv)
    except SpawnRefused as exc:
        print(f"crowsnest: {exc}", file=sys.stderr)
        sys.exit(EX_TEMPFAIL)
    except ClaimHeld as exc:
        print(f"crowsnest: {exc}", file=sys.stderr)
        sys.exit(EX_HELD)
    except MarkRefused as exc:
        print(f"crowsnest: {exc}", file=sys.stderr)
        sys.exit(EX_NOPERM)
    except ForgeError as exc:
        print(f"crowsnest: GitHub: {exc}", file=sys.stderr)
        sys.exit(1)
    except (ValueError, KeyError) as exc:
        message = exc.args[0] if exc.args else str(exc)
        print(f"crowsnest: {message}", file=sys.stderr)
        sys.exit(2)
    if code:
        raise SystemExit(code)


if __name__ == "__main__":
    main()
