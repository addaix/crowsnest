"""The crow's nest page server: the pages each machine pushes, and the page's document store.

``mk_app(...)`` returns a self-contained FastAPI app (needs the ``server`` extra:
``pip install crowsnest[server]``). It renders nothing: each machine runs ``crowsnest
publish`` on a schedule and puts its page into a data directory; this app hands the files
back and says how old each is, so a frontend can tell "nothing changed" from "that machine
is asleep". Authentication is the host's concern (enlace mounts it behind its own); pass
``auth=`` (a FastAPI dependency) to guard every route here instead.

Two layouts, one per generation:

* the **legacy host** (``legacy_host``, default ``mac``): the page at ``<root>/index.html``
  and its store at ``<root>/db``, served at the unprefixed routes. The Mac's launchd job
  writes there, and its rendered pages carry ``/api/crowsnest`` as their store URL.
* **every other host**: ``<hosts>/<host>/index.html`` and ``<hosts>/<host>/db``, served
  under ``/hosts/<host>/``. A host exists once its directory does: the machine's own
  publisher creates it, never a web request. Each host keeps its own store, so attention
  ids never need a host in them.

The store is plain JSON files at ``<store>/<collection>/<id>.json`` (the Mac's courier
rsyncs the same tree both ways). The page may only write what the reader does:
``attention`` by id (PUT, rewritten in place, and only over the ``version`` it read when
it says so with ``If-Match``: a check that holds between the requests of one server
process, so run one) and ``intents`` by append (POST); ``live``
and ``console`` are written only by the courier. The protocol is
:class:`crowsnest.report.ConsoleStore`.

Beside its page a machine may push ``relations.html`` (the map of its sessions), served at
``/relations``. It may also push a folder of read-only session pages, one per session
(``<session id>.html``, no script), to ``<root>/sessions/``; they are served at
``/sessions/<session id>.html`` and every answer of that route, 404 included, carries
:data:`SESSION_PAGE_HEADERS`: they are the words of the owner's sessions. There is no
listing, share or token route.

Beside its page a machine may also push ``claims/card-<session id>.json``, one **card** per
session that claimed an issue (``crowsnest publish`` with ``[gh_claims] resolver`` set,
ADR 0002). ``/claims/<session id>`` is the resolver a public claim comment links to: it
finds the card on whichever host pushed it and shows who the session is, where it runs,
what it holds, and the commands that check on it, message it or resume it. Its answers
carry :data:`SESSION_PAGE_HEADERS` too.

Data directories resolve at request time: an explicit keyword argument wins, then the
environment variable (``CROWSNEST_PAGE``, ``CROWSNEST_STORE``, ``CROWSNEST_HOSTS``,
``CROWSNEST_SESSIONS``, ``CROWSNEST_LEGACY_HOST``), then ``~/.local/share/crowsnest_page``.

Endpoints: GET /health · GET /hosts · GET /stamp · GET /page · GET /relations ·
GET /docs/{c} · GET /docs/{c}/{id} · PUT /docs/{c}/{id} · POST /docs/{c} · GET
/sessions/{name} · GET /logs/{name} · GET /claims/{session_id}, and the seven stamp-to-POST ones again under ``/hosts/{host}/``.

>>> sorted(COLLECTIONS)
['attention', 'console', 'intents', 'live']
>>> bool(SESSION_PAGE_RE.match('abc-1.html')), bool(SESSION_PAGE_RE.match('../x.html'))
(True, False)
"""

import hashlib
import html
import json
import os
import re
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

DFLT_ROOT = Path.home() / ".local" / "share" / "crowsnest_page"
DFLT_LEGACY_HOST = "mac"
HOST_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

COLLECTIONS = ("attention", "intents", "live", "console")
# What the page itself may write; everything else is the courier's (rsync, not HTTP).
WEB_PUT = frozenset({"attention"})  # the reader's marks, rewritten in place by id
WEB_POST = frozenset({"intents"})  # the reader's requests, appended and never rewritten
ID_RE = re.compile(r"^(?!\.\.?$)[A-Za-z0-9_.:@+-]{1,200}$")
MAX_BODY_BYTES = 64 * 1024
MAX_DOCS_PER_COLLECTION = 5000
#: How long a document that only says "no label any more" is kept when the store is full. A
#: machine that has not read the store for longer keeps the label it knew, so: a season.
SPENT_AFTER = timedelta(days=90)
#: Where a read says the document's version. Not ``ETag``: a proxy that compresses the
#: answer rewrites that one, and the next ``If-Match`` would never hold.
VERSION_HEADER = "x-doc-version"
RELATIONS_NAME = "relations.html"

# The page changes every minute and is private: never cache it anywhere. Caddy's and
# enlace's HTML revalidation rules cover static mounts, not an API response.
NO_STORE = {"Cache-Control": "no-store"}

# A session page is the most private thing this platform serves: no cache anywhere, no
# framing, no indexing, no referrer, and a CSP that forbids every script and subresource
# (the pages carry none), so a script planted in one cannot run.
SESSION_PAGE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; sandbox; frame-ancestors 'none'"
    ),
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
SESSION_PAGE_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}\.html$")
#: A session's log, or one day of it (:mod:`crowsnest.session_logs`).
LOG_RE = re.compile(r"log-[A-Za-z0-9_-]{1,150}(?:\.\d{4}-\d\d-\d\d)?\.json", re.ASCII)
CARD_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{3,63}")
CARDS_DIR = "claims"
CARD_PREFIX = "card-"
_CLAUDE_LINK = re.compile(r"https://claude\.ai/code/session_[A-Za-z0-9]+")
_GITHUB_REF = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/(issues|pull)/(\d+)")
_CARD_CSS = (
    "body{font:16px/1.5 system-ui,sans-serif;max-width:42rem;margin:2rem auto;"
    "padding:0 1rem;color:#1d1d1f}h1{font-size:1.5rem;margin:0 0 .25rem}"
    "h2{font-size:1rem;margin:1.5rem 0 .5rem}.meta,.small{color:#6e6e73}"
    ".small{font-size:.85rem}.btn{display:inline-block;padding:.5rem 1rem;"
    "border-radius:.5rem;background:#0b57d0;color:#fff;text-decoration:none}"
    "code{background:#f2f2f2;padding:.1rem .3rem;border-radius:.25rem;"
    "font-size:.85rem;word-break:break-all}li{margin:.35rem 0}"
    "@media(prefers-color-scheme:dark){body{background:#111;color:#eee}"
    "code{background:#222}}"
)


def render_card(card: dict, *, host: str) -> str:
    """The resolver page for one session's card (``crowsnest.ghclaims.session_cards``).

    Every string is escaped; the only links are a claude.ai session link and GitHub issue
    or PR URLs of the exact shapes expected, so a card cannot carry a link elsewhere.

    >>> page = render_card({'session_id': 'abcd-1', 'name': '<b>fixer</b>', 'live': True,
    ...     'status': 'busy', 'link': 'javascript:alert(1)', 'claims': [
    ...     {'url': 'https://github.com/o/r/issues/7', 'state': 'claimed', 'live': True,
    ...      'until': '2026-12-09T10:00:00Z'}]}, host='mac')
    >>> '&lt;b&gt;fixer' in page, 'javascript' in page, 'o/r#7' in page
    (True, False, True)
    """
    e = html.escape
    sid = str(card.get("session_id") or "")
    name = str(card.get("name") or "") or "(unnamed session)"
    account = str(card.get("account") or "")
    live = bool(card.get("live"))
    state = f"live, {card.get('status') or 'running'}" if live else "ended"
    meta = " · ".join(x for x in (account, f"on {host}", state) if x)
    link = str(card.get("link") or "")
    open_it = (
        f"<p><a class='btn' href='{e(link)}'>Open it in claude.ai</a></p>"
        if _CLAUDE_LINK.fullmatch(link)
        else "<p class='small'>No claude.ai link: it ran without Remote Control.</p>"
    )
    items = []
    for c in card.get("claims") or []:
        if not isinstance(c, dict):
            continue
        url = str(c.get("url") or "")
        m = _GITHUB_REF.fullmatch(url)
        ref = f"{m[1]}/{m[2]}#{m[4]}" if m else url
        label = f"<a href='{e(url)}'>{e(ref)}</a>" if m else e(ref)
        if c.get("state") == "claimed" and c.get("live"):
            how = f"working on it, claimed until {e(str(c.get('until') or '?'))}"
        elif c.get("state") == "claimed":
            how = f"claim lapsed at {e(str(c.get('until') or '?'))}"
        else:
            how = f"released {e(str(c.get('released_at') or ''))}".rstrip()
        items.append(f"<li>{label}: {how}</li>")
    held = "<ul>" + "".join(items) + "</ul>" if items else "<p>Nothing.</p>"
    q = e(sid)
    home = str(card.get("home") or "")
    on_home = f" --home {e(home)}" if home else " --all-homes"
    if live:
        steps = [
            (
                f"<li>What it was asked and said, on {e(host)}: "
                f"<code>crowsnest show{on_home} {q}</code></li>"
            ),
            (
                f"<li>Tell it something, on {e(host)}: "
                f"<code>crowsnest tell{on_home} {q} -t '...'</code>; from claude.ai, "
                f"ask the Bosun to message <b>{e(name)}</b></li>"
            ),
        ]
    else:
        resume = str(card.get("resume") or "")
        steps = [
            (
                f"<li>Its transcript and link, on {e(host)}: "
                f"<code>crowsnest claims --recover {q}</code></li>"
            ),
            (
                f"<li>Resume it, on {e(host)}: <code>{e(resume)}</code></li>"
                if resume
                else f"<li>Resume it on {e(host)} with <code>claude --resume {q}</code>"
                " under the account it ran in</li>"
            ),
        ]
    steps.append(
        "<li>Before taking one of its issues: "
        "<code>crowsnest claims &lt;issue URL&gt;</code>; if it is held, coordinate "
        "with this session instead of duplicating its work</li>"
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{e(name)}: agent session</title><style>{_CARD_CSS}</style></head>"
        f"<body><h1>{e(name)}</h1><p class='meta'>{e(meta)}</p>{open_it}"
        f"<h2>Claims</h2>{held}"
        f"<h2>Check on it, or coordinate</h2><ul>{''.join(steps)}</ul>"
        f"<p class='small'>Session <code>{q}</code> · card as of "
        f"{e(str(card.get('as_of') or '?'))}, pushed by {e(host)}'s publisher</p>"
        "</body></html>"
    )


def _pushed_at(path: Path) -> str | None:
    """The file's mtime as a UTC ISO time, or None if there is no file."""
    if not path.is_file():
        return None
    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return mtime.isoformat(timespec="seconds")


def _new_id() -> str:
    """Sortable by time, unique enough for one reader: 20260925T071500Z-1a2b3c4d."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(4)}"


def _read_doc(path: Path):
    """The document in ``path``, or None if it is unreadable or not an object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _version(path: Path) -> str:
    """What identifies the document in ``path`` as it is now; ``""`` when there is none."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:20]
    except OSError:
        return ""


def _is_spent(data: dict | None, *, before: datetime) -> bool:
    """Whether a document holds nothing any more: made by the page for an item's labels
    alone (stamped with the oldest time there is), and its labels all taken off before
    ``before``.

    >>> doc = {"id": "k", "updated_at": "1970-01-01T00:00:00.000Z",
    ...        "ext": {"labels": {"ids": [], "at": "2026-01-01T00:00:00.000Z"}}}
    >>> now = datetime(2026, 2, 1, tzinfo=timezone.utc)
    >>> _is_spent(doc, before=now), _is_spent({**doc, "state": "done"}, before=now)
    (True, False)
    >>> _is_spent({**doc, "ext": {"labels": {"ids": ["saved"], "at": "2026-01-01T00:00:00Z"}}}, before=now)
    False
    """
    if not data or set(data) - {"id", "updated_at", "ext"}:
        return False
    ext = data.get("ext")
    if not str(data.get("updated_at") or "").startswith("1970-01-01"):
        return False
    labels = (
        ext.get("labels") if isinstance(ext, dict) and set(ext) == {"labels"} else None
    )
    if not isinstance(labels, dict) or labels.get("ids") != []:
        return False
    try:
        at = datetime.fromisoformat(str(labels.get("at")).replace("Z", "+00:00"))
        return at < before
    except (TypeError, ValueError):  # no time, or one with no zone: it cannot be dated
        return False


def mk_app(
    *,
    root: str | os.PathLike | None = None,
    page: str | os.PathLike | None = None,
    store: str | os.PathLike | None = None,
    hosts: str | os.PathLike | None = None,
    sessions: str | os.PathLike | None = None,
    logs: str | os.PathLike | None = None,
    legacy_host: str | None = None,
    auth: Callable | None = None,
    max_body_bytes: int = MAX_BODY_BYTES,
    max_docs_per_collection: int = MAX_DOCS_PER_COLLECTION,
    session_page_headers: dict[str, str] | None = None,
    title: str = "crow's nest",
    page_key: str | None = None,
    mark_destination: str | None = None,
):
    """The page server, as a FastAPI app.

    Every data directory is a keyword; ``None`` means the environment variable, else the
    default under ``root`` (itself ``~/.local/share/crowsnest_page``). They resolve per
    request, so a test or a running process may change the environment.

    :param root: the data root; the others default beneath it.
    :param page: the legacy host's page file (``$CROWSNEST_PAGE``, ``<root>/index.html``).
    :param store: the legacy host's store (``$CROWSNEST_STORE``, ``<root>/db``).
    :param hosts: one subdirectory per other host (``$CROWSNEST_HOSTS``, ``<root>/hosts``).
    :param sessions: the folder of session pages (``$CROWSNEST_SESSIONS``, ``<root>/sessions``).
    :param logs: the folder of the sessions' logs (``$CROWSNEST_LOGS``, ``<root>/logs``),
        which ``[relations] logs_to`` fills.
    :param legacy_host: the host served at the unprefixed routes (``$CROWSNEST_LEGACY_HOST``, ``mac``).
    :param auth: a FastAPI dependency run before every route (raise ``HTTPException`` to refuse).
    :param max_body_bytes: the largest request body accepted (413 above it).
    :param max_docs_per_collection: the most documents a collection may hold (507 past it).
    :param session_page_headers: the headers on every session-page answer (ADR-0033 by default).
    :param title: the app's title.
    :param page_key: the page's private key (``$CROWSNEST_PAGE_KEY``), 32 bytes in base64.
        With one, an ``approve`` posted to ``intents`` is signed with it (an
        :mod:`crowsnest.ownermark` mark over its fields and the intent it names), which a
        courier configured with ``[courier] page_key`` requires before it sends a held
        message under the owner's note (#494). The key never leaves this process; without
        it nothing is signed. Signing needs the ``marks`` extra (``crowsnest[server,marks]``), and
        the key protects only if no session user can read this process's environment.
    :param mark_destination: the courier its approvals are for (``$CROWSNEST_MARK_DEST``),
        that courier's ``[courier] mark_destination``: a mark made for it counts nowhere
        else (#510). Empty: made for none, as before.
    """
    from fastapi import Depends, FastAPI, HTTPException, Request, Response
    from fastapi.responses import FileResponse, HTMLResponse

    hosts_arg, page_arg, store_arg, sessions_arg = hosts, page, store, sessions
    logs_arg = logs
    signing_key = (
        page_key if page_key is not None else os.environ.get("CROWSNEST_PAGE_KEY")
    )
    if signing_key:
        from crowsnest import ownermark

        ownermark.public_key_of(signing_key)  # refuses a key that is not one, or no extra
    dest = (
        mark_destination
        if mark_destination is not None
        else os.environ.get("CROWSNEST_MARK_DEST", "")
    )
    if dest:
        from crowsnest import ownermark

        ownermark.destination(dest)  # a name that is not one fails at start
    data_root = Path(root).expanduser() if root is not None else DFLT_ROOT
    session_headers = dict(
        SESSION_PAGE_HEADERS if session_page_headers is None else session_page_headers
    )

    def _path(explicit, env_name: str, default: Path) -> Path:
        value = explicit if explicit is not None else os.environ.get(env_name, default)
        return Path(value).expanduser()

    def _legacy() -> str:
        if legacy_host is not None:
            return legacy_host
        return os.environ.get("CROWSNEST_LEGACY_HOST", DFLT_LEGACY_HOST)

    def _hosts_root() -> Path:
        return _path(hosts_arg, "CROWSNEST_HOSTS", data_root / "hosts")

    def _host_dir(host: str) -> Path:
        """The directory of a non-legacy host, which must already exist (404 otherwise)."""
        if not HOST_RE.match(host):
            raise HTTPException(400, "bad host")
        d = _hosts_root() / host
        if not d.is_dir():
            raise HTTPException(404, "no such host")
        return d

    def _page_path(host: str | None = None) -> Path:
        if host is None or host == _legacy():
            return _path(page_arg, "CROWSNEST_PAGE", data_root / "index.html")
        return _host_dir(host) / "index.html"

    def _pushed_page(name: str | None, host: str | None, missing: str):
        path = _page_path(host)
        if name is not None:
            path = path.with_name(name)
        if not path.is_file():
            return HTMLResponse(missing.format(who=host or _legacy()), headers=NO_STORE)
        return FileResponse(path, media_type="text/html", headers=NO_STORE)

    no_page = (
        "<p style='font:16px system-ui;padding:2rem'>No page yet: "
        "{who} has not pushed one. Its scheduled job renders and sends it every "
        "minute while it is awake.</p>"
    )
    no_map = (
        "<p style='font:16px system-ui;padding:2rem'>No map yet: "
        "{who} has not pushed one. Its publisher sends it beside the page once its "
        "config file has a [relations] table. "
        "<a href='/crowsnest/all/' target='_top'>Every session</a></p>"
    )

    # -- the page's document store ------------------------------------------------

    def _store_root(host: str | None = None) -> Path:
        """That host's store, with its collection dirs (the Mac's courier rsyncs the
        whole tree, so they exist even before the first write)."""
        if host is None or host == _legacy():
            root_ = _path(store_arg, "CROWSNEST_STORE", data_root / "db")
        else:
            root_ = _host_dir(host) / "db"
        for c in COLLECTIONS:
            (root_ / c).mkdir(parents=True, exist_ok=True)
        return root_

    def _collection_dir(c: str, *, host: str | None = None) -> Path:
        if c not in COLLECTIONS:
            raise HTTPException(404, "no such collection")
        return _store_root(host) / c

    def _doc_path(c: str, doc_id: str, *, host: str | None = None) -> Path:
        if not ID_RE.match(doc_id):
            raise HTTPException(400, "bad id")
        return _collection_dir(c, host=host) / f"{doc_id}.json"

    async def _json_object_body(request: Request) -> dict:
        too_big = HTTPException(413, f"body over {max_body_bytes} bytes")
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > max_body_bytes:
            raise too_big
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > max_body_bytes:
                raise too_big
        try:
            data = json.loads(body)
        except ValueError:
            raise HTTPException(400, "body is not JSON") from None
        if not isinstance(data, dict):
            raise HTTPException(400, "body must be a JSON object")
        return data

    def _drop_spent(folder: Path) -> int:
        """Remove the documents that hold nothing any more (:func:`_is_spent`); how many."""
        before = datetime.now(timezone.utc) - SPENT_AFTER
        spent = [
            p for p in folder.glob("*.json") if _is_spent(_read_doc(p), before=before)
        ]
        for p in spent:
            p.unlink(missing_ok=True)
        return len(spent)

    def _check_unchanged(path: Path, request: Request) -> None:
        """412 when the document is not the one the writer read (``If-Match``), or is there
        though the writer found none (``If-None-Match: *``). Called with nothing awaited
        before the write, so no other request of this process comes in between."""
        wanted = request.headers.get("if-match")
        now = _version(path)
        if wanted is not None and wanted.strip() != "*":
            tags = {t.strip().removeprefix("W/").strip('"') for t in wanted.split(",")}
            if now not in tags - {""}:
                raise HTTPException(412, "the document changed since it was read")
        elif wanted is not None and not now:
            raise HTTPException(412, "there is no such document")
        if request.headers.get("if-none-match", "").strip() != "*":
            return
        if _read_doc(path) is not None:  # an unreadable file reads as none (404)
            raise HTTPException(412, "the document is there already")

    def _write_doc(path: Path, data: dict, *, new: bool) -> None:
        """Write atomically (tmp + replace), refusing a new file past the collection cap."""
        if new or not path.exists():
            count = sum(1 for _ in path.parent.glob("*.json"))
            if count >= max_docs_per_collection and path.parent.name in WEB_PUT:
                count -= _drop_spent(path.parent)
            if count >= max_docs_per_collection:
                raise HTTPException(507, "collection is full")
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)  # gone already after a successful replace

    def _list_docs(c: str, *, host: str | None = None) -> dict:
        d = _collection_dir(c, host=host)
        docs = []
        for path in sorted(d.glob("*.json")):
            data = _read_doc(path)
            if data is not None:
                docs.append({"id": path.stem, "data": data})
        return {"docs": docs}

    def _get_doc(
        c: str, doc_id: str, response: Response, *, host: str | None = None
    ) -> dict:
        path = _doc_path(c, doc_id, host=host)
        version = _version(path)  # before the read: a write in between fails the match
        data = _read_doc(path)
        if data is None:
            raise HTTPException(404, "no such document")
        response.headers[VERSION_HEADER] = version
        return {"id": doc_id, "data": data}

    async def _put_doc(
        c: str, doc_id: str, request: Request, *, host: str | None = None
    ) -> dict:
        if c in COLLECTIONS and c not in WEB_PUT:  # refuse before touching the store
            raise HTTPException(403, "the page may not write here")
        path = _doc_path(c, doc_id, host=host)
        body = await _json_object_body(request)
        _check_unchanged(path, request)
        _write_doc(path, body, new=False)
        return {"id": doc_id}

    async def _post_doc(c: str, request: Request, *, host: str | None = None) -> dict:
        if c in COLLECTIONS and c not in WEB_POST:  # refuse before touching the store
            raise HTTPException(403, "the page may not write here")
        d = _collection_dir(c, host=host)
        doc_id = _new_id()
        body = await _json_object_body(request)
        if signing_key and c == "intents" and body.get("kind") == "approve":
            from crowsnest import ownermark

            # the page's path says so: its own source, and the mark that proves it (#494)
            body = {**body, "source": "console"}
            body["mark"] = ownermark.sign(body, signing_key, dest=dest)
        _write_doc(d / f"{doc_id}.json", body, new=True)
        return {"id": doc_id}

    # -- routes -------------------------------------------------------------------

    app = FastAPI(title=title, dependencies=[Depends(auth)] if auth is not None else None)

    @app.get("/health")
    def health_endpoint() -> dict:
        """Cheap liveness probe."""
        return {"ok": True}

    @app.get("/hosts")
    def hosts() -> dict:
        """Every host that has pushed or may push a page, the legacy one first, with its age.

        ``base`` is where that host's routes are, relative to this API.
        """
        legacy = _legacy()
        found = [{"host": legacy, "base": "", "pushed_at": _pushed_at(_page_path())}]
        root_ = _hosts_root()
        if root_.is_dir():
            for d in sorted(root_.iterdir()):
                if d.is_dir() and HOST_RE.match(d.name) and d.name != legacy:
                    found.append(
                        {
                            "host": d.name,
                            "base": f"/hosts/{d.name}",
                            "pushed_at": _pushed_at(d / "index.html"),
                        }
                    )
        return {"hosts": found}

    @app.get("/sessions/{name}", response_class=HTMLResponse)
    def session_page(name: str):
        """One session page, with the strict headers on every answer, 404 included."""
        path = _path(sessions_arg, "CROWSNEST_SESSIONS", data_root / "sessions") / name
        if not SESSION_PAGE_RE.match(name) or not path.is_file() or path.is_symlink():
            return HTMLResponse("Not found", status_code=404, headers=session_headers)
        return FileResponse(path, media_type="text/html", headers=session_headers)

    @app.get("/logs/{name}")
    def session_log(name: str):
        """One document of a session's log. A session that has none is a 404, which the
        page tells apart from a server it cannot reach."""
        path = _path(logs_arg, "CROWSNEST_LOGS", data_root / "logs") / name
        headers = {**NO_STORE, "X-Content-Type-Options": "nosniff"}
        if not LOG_RE.fullmatch(name) or not path.is_file() or path.is_symlink():
            raise HTTPException(404, "no such log", headers=headers)
        return FileResponse(path, media_type="application/json", headers=headers)

    def _card_dirs():
        """``(host, folder)`` for every place a card may be: the legacy host's beside its
        page, then each other host's."""
        yield _legacy(), _page_path().parent / CARDS_DIR
        root_ = _hosts_root()
        if root_.is_dir():
            for d in sorted(root_.iterdir()):
                if d.is_dir() and HOST_RE.match(d.name) and d.name != _legacy():
                    yield d.name, d / CARDS_DIR

    @app.get("/claims/{session_id}", response_class=HTMLResponse)
    def claim_card(session_id: str):
        """The resolver: who the session a claim comment names is (ADR 0002)."""
        found = []
        if CARD_ID_RE.fullmatch(session_id):
            for host, folder in _card_dirs():
                path = folder / f"{CARD_PREFIX}{session_id}.json"
                if path.is_file() and not path.is_symlink():
                    card = _read_doc(path)
                    if card is not None:
                        found.append((str(card.get("as_of") or ""), host, card))
        if not found:
            body = (
                "<p style='font:16px system-ui;padding:2rem'>No card for this session. "
                "Its machine may not publish cards yet, or its claims ended more than a "
                "week ago. On the machine it ran on, <code>crowsnest claims --recover "
                f"{html.escape(session_id)}</code> finds its transcript and link.</p>"
            )
            return HTMLResponse(body, status_code=404, headers=session_headers)
        _, host, card = max(found, key=lambda f: f[0])
        return HTMLResponse(render_card(card, host=host), headers=session_headers)

    # The legacy host's routes (unprefixed: the Mac's pages carry /api/crowsnest) ...
    @app.get("/stamp")
    def stamp() -> dict:
        return {"pushed_at": _pushed_at(_page_path())}

    @app.get("/page", response_class=HTMLResponse)
    def page():
        return _pushed_page(None, None, no_page)

    @app.get("/relations", response_class=HTMLResponse)
    def relations():
        return _pushed_page(RELATIONS_NAME, None, no_map)

    @app.get("/docs/{c}")
    def list_docs(c: str) -> dict:
        return _list_docs(c)

    @app.get("/docs/{c}/{doc_id}")
    def get_doc(c: str, doc_id: str, response: Response) -> dict:
        return _get_doc(c, doc_id, response)

    @app.put("/docs/{c}/{doc_id}")
    async def put_doc(c: str, doc_id: str, request: Request) -> dict:
        return await _put_doc(c, doc_id, request)

    @app.post("/docs/{c}")
    async def post_doc(c: str, request: Request) -> dict:
        return await _post_doc(c, request)

    # ... and every other host's, the same six under /hosts/{host}.
    @app.get("/hosts/{host}/stamp")
    def host_stamp(host: str) -> dict:
        return {"pushed_at": _pushed_at(_page_path(host))}

    @app.get("/hosts/{host}/page", response_class=HTMLResponse)
    def host_page(host: str):
        return _pushed_page(None, host, no_page)

    @app.get("/hosts/{host}/relations", response_class=HTMLResponse)
    def host_relations(host: str):
        return _pushed_page(RELATIONS_NAME, host, no_map)

    @app.get("/hosts/{host}/docs/{c}")
    def host_list_docs(host: str, c: str) -> dict:
        return _list_docs(c, host=host)

    @app.get("/hosts/{host}/docs/{c}/{doc_id}")
    def host_get_doc(host: str, c: str, doc_id: str, response: Response) -> dict:
        return _get_doc(c, doc_id, response, host=host)

    @app.put("/hosts/{host}/docs/{c}/{doc_id}")
    async def host_put_doc(host: str, c: str, doc_id: str, request: Request) -> dict:
        return await _put_doc(c, doc_id, request, host=host)

    @app.post("/hosts/{host}/docs/{c}")
    async def host_post_doc(host: str, c: str, request: Request) -> dict:
        return await _post_doc(c, request, host=host)

    return app
