"""One local web app for the fleet's pages, live, installable as an app (#582).

``crowsnest serve`` runs :func:`mk_app` on ``127.0.0.1``: the relations page at ``/``,
annals' own app at ``/annals/``, the openloops dashboard at ``/loops/``, and a web-app
manifest with its icons, so the browser's "Install as app" makes it a shortcut. Each page
is the other tool's own, made by its public function per request: nothing is copied, and
none of those tools knows this one exists.

* ``/`` -- :func:`crowsnest.tools.relations_page`, rendered per request, its navigation
  pointing at the two pages below.
* ``/annals/`` -- ``annals.api.mk_app(base_path="/annals", links=...)``, mounted at the
  root (its routes carry their base path), after this app's own routes.
* ``/loops/`` -- ``openloops.tools.dashboard()``, kept :data:`LOOPS_CACHE_S` seconds,
  since it asks GitHub; it takes about a minute to make, so a stale copy is served while
  a fresh one is made, and a first visit waits :data:`LOOPS_FIRST_WAIT_S` at most.
* ``/manifest.webmanifest``, ``/icon-192.png``, ``/icon-512.png``, ``/icon.svg``.

Every renderer is a seam (``relations=``, ``annals=``, ``loops=``); a tool that is not
installed answers its route with a page saying how to install it, never a crash. The app
listens on loopback only: :func:`check_host` refuses any other address unless asked in so
many words (``crowsnest serve --beyond-loopback``), since the pages hold the words of the
owner's sessions and nothing here asks who is reading. Needs the ``local`` extra
(``pip install crowsnest[local]``).

>>> check_host("127.0.0.1"), check_host("::1"), check_host("localhost")
('127.0.0.1', '::1', 'localhost')
>>> PNG_SIGNATURE == png_icon(8)[:8]
True
"""

from __future__ import annotations

import html
import ipaddress
import json
import math
import struct
import threading
import time
import zlib
from collections.abc import Callable
from functools import cache
from pathlib import Path

DFLT_HOST = "127.0.0.1"
DFLT_PORT = 8765
#: How long the openloops dashboard is kept: it asks GitHub, and a reload should not.
LOOPS_CACHE_S = 60.0
#: How long a first visit waits for it before being told it is on its way.
LOOPS_FIRST_WAIT_S = 5.0
#: How often a page that is being made reloads itself.
MAKING_RELOAD_S = 10
#: How long a page may take to make before a new try starts beside it (a hung ``gh``).
MAKE_DEADLINE_S = 600.0
APP_NAME = "crow's nest"
#: Where annals' routes live; its answers keep its own headers.
ANNALS_PATH = "/annals"
#: Why ``/annals/`` is empty when this app was built without it.
ANNALS_OFF = (
    "annals is not served here: beyond loopback it needs its own login (annals serve)"
)
#: The pages' links to each other, as the relations page's ``nav`` takes them.
NAV = (("annals", "/annals/"), ("open loops", "/loops/"), ("relations", "/"))
ICON_SIZES = (192, 512)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
#: The icon's two colours: a ring on a dark field, a lookout's eye.
_FIELD = (0x1B, 0x26, 0x3B)
_RING = (0xF2, 0xB7, 0x05)


def _hex(colour: tuple[int, int, int]) -> str:
    """``#rrggbb``.

    >>> _hex((0x1B, 0x26, 0x3B))
    '#1b263b'
    """
    return "#" + "".join(f"{c:02x}" for c in colour)


def check_host(host: str, *, beyond_loopback: bool = False) -> str:
    """``host`` when it is a loopback address, or when ``beyond_loopback`` says so; a
    ``ValueError`` otherwise.

    >>> check_host("0.0.0.0")
    Traceback (most recent call last):
    ...
    ValueError: crowsnest serve listens on loopback only: '0.0.0.0' would let others on the network read your sessions' pages, and nothing here asks who they are. Pass --beyond-loopback to mean it.
    >>> check_host("0.0.0.0", beyond_loopback=True)
    '0.0.0.0'
    """
    if _is_loopback(host) or beyond_loopback:
        return host
    raise ValueError(
        f"crowsnest serve listens on loopback only: {host!r} would let others on the "
        "network read your sessions' pages, and nothing here asks who they are. "
        "Pass --beyond-loopback to mean it."
    )


def _is_loopback(host: str) -> bool:
    """``localhost`` or a loopback address, as annals reads one (brackets, a scope and an
    IPv4-mapped form allowed).

    >>> [_is_loopback(h) for h in ("LOCALHOST", "[::1]", "::1%lo", "::ffff:127.0.0.1")]
    [True, True, True, True]
    >>> [_is_loopback(h) for h in ("0.0.0.0", "attacker.example", "")]
    [False, False, False]
    """
    host = host.strip().lower()
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host.strip("[]").partition("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback


#: Characters no ``Host`` header holds. Starlette builds ``request.url`` from the Host,
#: so ``Host: 127.0.0.1:P/annals`` would move the path a header rule reads (#600).
_NOT_IN_A_HOST = frozenset("/?#@\\")


def host_of(header: str) -> str:
    """The name in a ``Host`` header, without its port or brackets, lower-cased; ``""``
    for a header holding a path, query, fragment, user or backslash.

    >>> host_of("[::1]:8765"), host_of("LocalHost:80"), host_of("a.example"), host_of("")
    ('::1', 'localhost', 'a.example', '')
    >>> host_of("127.0.0.1:8765/annals"), host_of("127.0.0.1:8765?"), host_of("u@localhost")
    ('', '', '')
    """
    host = header.strip().lower()
    if any(c in host for c in _NOT_IN_A_HOST):
        return ""  # a path, query, fragment or user in the Host header: no host (#600)
    if host.startswith("["):
        return host[1 : host.find("]")] if "]" in host else ""
    return host.rpartition(":")[0] if host.count(":") == 1 else host


def host_allowed(header: str, allowed: tuple[str, ...] = ()) -> bool:
    """Whether a request naming ``header`` as its host is one this app answers: a loopback
    name or address, or one of ``allowed``. Any other name is a page elsewhere that made
    its own name point here (DNS rebinding) and would read the sessions' words.

    >>> host_allowed("127.0.0.1:8765"), host_allowed("rebind.attacker.example:8765")
    (True, False)
    >>> host_allowed("box.lan:8765", ("box.lan",))
    True
    """
    host = host_of(header)
    return bool(host) and (_is_loopback(host) or host in {h.lower() for h in allowed})


#: This app's own answers' headers (annals' keep annals' own): the pages hold the
#: sessions' words, so no browser keeps them on disk and no other site may frame them.
PRIVATE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
}


@cache
def png_icon(size: int) -> bytes:
    """A ``size`` square PNG of the app's icon, drawn with the standard library alone."""
    middle = (size - 1) / 2
    outer, inner = size * 0.36, size * 0.24
    rows = bytearray()
    for y in range(size):
        rows.append(0)  # no filter on this row
        for x in range(size):
            rows.extend(
                _RING if inner <= math.hypot(x - middle, y - middle) <= outer else _FIELD
            )

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)  # 8-bit RGB
    return (
        PNG_SIGNATURE
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(rows), 9))
        + chunk(b"IEND", b"")
    )


def svg_icon() -> str:
    """The same icon as SVG, for a browser that takes any size."""
    field, ring = _hex(_FIELD), _hex(_RING)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f'<rect width="100" height="100" fill="{field}"/>'
        f'<circle cx="50" cy="50" r="30" fill="none" stroke="{ring}" stroke-width="12"/>'
        "</svg>"
    )


def manifest(*, name: str = APP_NAME, base: str = "/") -> dict:
    """The web-app manifest: what "Install as app" reads.

    ``base`` is the path the app and its icons are served under: ``/`` here, the
    published shell's ``/crowsnest/`` (:func:`shell_assets`).

    >>> [i["sizes"] for i in manifest()["icons"]]
    ['192x192', '512x512', 'any']
    >>> manifest(base="/crowsnest/")["icons"][0]["src"]
    '/crowsnest/icon-192.png'
    """
    icons = [
        {"src": f"{base}icon-{s}.png", "sizes": f"{s}x{s}", "type": "image/png"}
        for s in ICON_SIZES
    ]
    icons.append({"src": f"{base}icon.svg", "sizes": "any", "type": "image/svg+xml"})
    return {
        "name": name,
        "short_name": name,
        "start_url": base,
        "scope": base,
        "display": "standalone",
        "background_color": _hex(_FIELD),
        "theme_color": _hex(_FIELD),
        "icons": icons,
    }


#: Where the published shell (``crowsnest/data/page_shell``) is served, and its name.
SHELL_BASE = "/crowsnest/"
SHELL_NAME = "Crow's nest"


def shell_assets(*, base: str = SHELL_BASE, name: str = SHELL_NAME) -> dict[str, bytes]:
    """The files that make the published shell installable (#651), by file name: the
    manifest and the icons, the same ones this app serves. They are kept in
    ``crowsnest/data/page_shell`` beside the shell, which tw_platform copies as static
    files; ``tests/test_page_shell.py`` fails when they drift from this function, and
    :func:`write_shell_assets` rewrites them.

    >>> sorted(shell_assets())
    ['icon-192.png', 'icon-512.png', 'icon.svg', 'manifest.webmanifest']
    """
    out = {
        "manifest.webmanifest": (
            json.dumps(manifest(name=name, base=base), indent=1, sort_keys=True) + "\n"
        ).encode("utf-8"),
        "icon.svg": svg_icon().encode("utf-8"),
    }
    out.update({f"icon-{s}.png": png_icon(s) for s in ICON_SIZES})
    return out


def write_shell_assets(folder: str | Path | None = None) -> list[str]:
    """Write :func:`shell_assets` into ``folder`` (default: the package's shell); the names."""
    from importlib.resources import files

    target = (
        Path(folder) if folder else Path(str(files("crowsnest") / "data" / "page_shell"))
    )
    for file_name, data in shell_assets().items():
        (target / file_name).write_bytes(data)
    return sorted(shell_assets())


#: What the served pages get in their ``<head>``: the manifest and the icon.
HEAD_LINKS = (
    '<link rel="manifest" href="/manifest.webmanifest">'
    '<link rel="icon" href="/icon.svg" type="image/svg+xml">'
    '<link rel="apple-touch-icon" href="/icon-192.png">'
)


def with_head_links(page: str, links: str = HEAD_LINKS) -> str:
    """``page`` with ``links`` just before its ``</head>``, else after ``<head>``, else first.

    >>> with_head_links("<html><head><title>t</title></head></html>", "<L>")
    '<html><head><title>t</title><L></head></html>'
    >>> with_head_links("<p>no head</p>", "<L>")
    '<L><p>no head</p>'
    """
    lower = page.lower()
    at = lower.find("</head>")
    if at < 0:
        opened = lower.find("<head")
        at = lower.find(">", opened) + 1 if opened >= 0 else 0
    return page[:at] + links + page[at:]


def missing_page(tool: str, *, extra: str, why: str = "") -> str:
    """A page for a route whose tool is not installed here, saying how to install it."""
    said = f"<p><code>{html.escape(why)}</code></p>" if why else ""
    return (
        f"<!doctype html><html><head><title>{html.escape(tool)}</title></head><body>"
        f"<h1>{html.escape(tool)} is not available here</h1>{said}"
        f"<p>Install it beside crowsnest: <code>pip install {html.escape(extra)}</code>, "
        'then restart <code>crowsnest serve</code>. <a href="/">Back</a></p></body></html>'
    )


def making_page(tool: str, *, every: int = MAKING_RELOAD_S) -> str:
    """A page saying ``tool``'s page is being made; it reloads itself every ``every`` s."""
    shown = html.escape(tool)
    return (
        f'<!doctype html><html><head><meta http-equiv="refresh" content="{every}">'
        f"<title>{shown}</title></head><body><h1>Making the {shown} page</h1>"
        "<p>It asks GitHub, which can take a minute. This page reloads itself.</p>"
        "</body></html>"
    )


def dflt_relations() -> str:
    """The relations page, made now, its navigation pointing at this app's pages."""
    from crowsnest import tools

    return tools.relations_page(nav=NAV)["html"]


def dflt_loops() -> str:
    """The openloops dashboard, made now (it asks GitHub through ``gh``)."""
    from openloops import tools as loops_tools

    return loops_tools.dashboard()["html"]


def dflt_annals():
    """annals' own app, mounted at ``/annals``, linking back to the other pages; ``None``
    when annals is not installed."""
    try:
        from annals.api import mk_app as annals_app
    except ImportError:
        return None
    links = [{"label": label, "href": href} for label, href in NAV if href != "/annals/"]
    return annals_app(base_path="/annals", links=links)


def _under_annals(path: str) -> bool:
    """Whether a request path is annals' (``/annals`` or below, never ``/annalsx``)."""
    return path == ANNALS_PATH or path.startswith(ANNALS_PATH + "/")


#: The most given-up runs of one page that may still be running (#600): each holds a
#: thread and maybe a ``gh``; past this, a new try waits for one to end. More than one,
#: so two runs that never end (a ``gh`` hung for good) do not freeze the page: it takes
#: this many before the kept page stays as it is until one ends or the app restarts.
MAX_HUNG = 3


def _in_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True, name="crowsnest-serve-page").start()


def _kept(
    make: Callable[[], str],
    *,
    seconds: float,
    clock: Callable[[], float],
    wait_s: float,
    start: Callable[[Callable[[], None]], None] = _in_thread,
    deadline_s: float = MAKE_DEADLINE_S,
) -> Callable[[], str | None]:
    """``make``'s page, kept ``seconds``, and never a long wait (#582: the openloops
    dashboard took 56 s to make). Past ``seconds`` the kept page is still served while
    ``start`` makes a fresh one, one at a time; one that has run ``deadline_s`` is given
    up for a new try (a hung ``gh`` must not freeze the page). With no page yet a request
    waits up to ``wait_s`` for the first, then gets ``None`` (its route says the page is
    being made). A failure with no page to show is raised to the request that finds it,
    once; with a page, the page stays and the next request past ``seconds`` tries again.
    The page states when it was made, so a kept copy never passes for a new one."""
    lock = threading.RLock()
    state: dict = {
        "page": None,
        "at": None,
        "error": None,
        "making": None,
        "since": 0.0,
        "runs": 0,  # runs started so far: each run's number orders its page
        "page_run": 0,  # the number of the run that made the kept page
    }
    hung: set[threading.Event] = set()  # given-up runs still running

    def refresh(done: threading.Event, run: int) -> None:
        try:
            page = make()
        except BaseException as exc:  # noqa: BLE001 -- a thread's SystemExit would vanish
            with lock:
                if state["making"] is done:
                    state["error"] = (
                        exc
                        if isinstance(exc, Exception)
                        else RuntimeError(f"{type(exc).__name__} while making the page")
                    )
        else:
            with lock:
                # a run given up for a newer one must not put an older page back, and
                # one that started after the kept page's run is newer (#600)
                if run > state["page_run"]:
                    state.update(page=page, at=clock(), error=None, page_run=run)
        finally:
            with lock:
                if state["making"] is done:
                    state["making"] = None
                hung.discard(done)
            done.set()

    def making() -> threading.Event:
        running = state["making"]
        if running is not None and clock() - state["since"] < deadline_s:
            return running
        if running is not None:
            if len(hung) >= MAX_HUNG:
                return running  # enough hung tries at once: no thread pile-up
            hung.add(running)
        done = state["making"] = threading.Event()
        state["since"] = clock()
        state["runs"] = run = state["runs"] + 1
        start(lambda: refresh(done, run))
        return done

    def failed() -> Exception | None:
        error, state["error"] = state["error"], None
        return error if state["page"] is None else None

    def page() -> str | None:
        with lock:
            if state["at"] is not None and clock() - state["at"] < seconds:
                return state["page"]
            if (error := failed()) is not None:
                raise error
            done = making()
            if state["page"] is not None:
                return state["page"]
        done.wait(wait_s)
        with lock:
            if (error := failed()) is not None:
                raise error
            return state["page"]

    return page


def mk_app(
    *,
    relations: Callable[[], str] | None = None,
    loops: Callable[[], str] | None = None,
    annals=None,
    loops_cache_s: float = LOOPS_CACHE_S,
    loops_wait_s: float = LOOPS_FIRST_WAIT_S,
    start: Callable[[Callable[[], None]], None] = _in_thread,
    clock: Callable[[], float] = time.monotonic,
    name: str = APP_NAME,
    allowed_hosts: tuple[str, ...] = (),
):
    """The local app (#582). ``relations`` and ``loops`` are ``() -> html`` (defaults:
    :func:`dflt_relations`, :func:`dflt_loops`); ``annals`` is annals' app, whose routes
    carry ``/annals`` (default :func:`dflt_annals`; ``False``: none). A renderer that
    raises answers its route with a 500 page naming the error, never a crash of the app.

    Every request, annals' included, must name a loopback host or one of
    ``allowed_hosts`` (:func:`host_allowed`: a page elsewhere that points its own name
    here gets 400), and this app's own answers carry :data:`PRIVATE_HEADERS` (annals'
    keep annals' headers, decided on the request's own path, never one the Host built)."""
    from fastapi import FastAPI
    from fastapi.responses import (
        HTMLResponse,
        JSONResponse,
        PlainTextResponse,
        RedirectResponse,
        Response,
    )

    app = FastAPI(title=name, docs_url=None, redoc_url=None, openapi_url=None)
    allowed = tuple(allowed_hosts)
    mounted = dflt_annals() if annals is None else annals or None
    annals_why = "" if annals is not False else ANNALS_OFF

    @app.middleware("http")
    async def private(request, call_next):
        refused = not host_allowed(request.headers.get("host", ""), allowed)
        if refused:
            answer = PlainTextResponse("not a host this app answers to", 400)
        else:
            answer = await call_next(request)
        path = request.scope.get("path", "")
        if refused or not (mounted is not None and _under_annals(path)):
            # annals' answers keep annals' own headers: it frames its documents, and its
            # raw files carry a sandbox that must not be replaced (#582 review 2)
            answer.headers.update(PRIVATE_HEADERS)
        return answer

    make_relations = relations or dflt_relations
    make_loops = _kept(
        loops or dflt_loops,
        seconds=loops_cache_s,
        clock=clock,
        wait_s=loops_wait_s,
        start=start,
    )

    def page_of(make: Callable[[], str], tool: str, extra: str) -> HTMLResponse:
        try:
            page = make()
        except ImportError as exc:
            return HTMLResponse(missing_page(tool, extra=extra, why=str(exc)), 503)
        except Exception as exc:  # noqa: BLE001 -- one page failing is that page's answer
            said = html.escape(f"{type(exc).__name__}: {exc}")
            return HTMLResponse(
                with_head_links(
                    f"<!doctype html><html><head><title>{html.escape(tool)}</title>"
                    f"</head><body><h1>{html.escape(tool)} could not be made</h1>"
                    f"<p><code>{said}</code></p></body></html>"
                ),
                500,
            )
        if page is None:
            return HTMLResponse(with_head_links(making_page(tool)), 202)
        return HTMLResponse(with_head_links(page))

    @app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
    def relations_route():
        return page_of(make_relations, "relations", "crowsnest")

    @app.api_route("/loops", methods=["GET", "HEAD"], include_in_schema=False)
    def loops_bare():
        return RedirectResponse("/loops/")

    @app.api_route("/loops/", methods=["GET", "HEAD"], response_class=HTMLResponse)
    def loops_route():
        return page_of(make_loops, "open loops", "openloops")

    @app.api_route("/manifest.webmanifest", methods=["GET", "HEAD"])
    def manifest_route():
        return JSONResponse(manifest(name=name), media_type="application/manifest+json")

    @app.api_route("/icon.svg", methods=["GET", "HEAD"])
    def svg_route():
        return Response(svg_icon(), media_type="image/svg+xml")

    for size in ICON_SIZES:

        def png_route(size: int = size):
            return Response(png_icon(size), media_type="image/png")

        app.add_api_route(f"/icon-{size}.png", png_route, methods=["GET", "HEAD"])

    if mounted is None:

        @app.get("/annals/", response_class=HTMLResponse)
        def annals_missing():
            return HTMLResponse(
                missing_page("annals", extra="annals", why=annals_why), 503
            )

        @app.get("/annals", include_in_schema=False)
        def annals_bare():
            return RedirectResponse("/annals/")

    else:
        # annals' app routes under its own base path (``/annals/...``), so it is mounted
        # at the root, last: this app's routes above answer first, and every other path
        # is annals'.
        app.mount("", mounted)
    return app


def address(host: str, port: int) -> str:
    """Where the app answers.

    >>> address("127.0.0.1", 8765), address("::1", 80)
    ('http://127.0.0.1:8765/', 'http://[::1]:80/')
    """
    shown = f"[{host}]" if ":" in host else host
    return f"http://{shown}:{port}/"


def serve(
    *,
    host: str = DFLT_HOST,
    port: int = DFLT_PORT,
    beyond_loopback: bool = False,
    allowed_hosts: tuple[str, ...] = (),
    app=None,
    run: Callable | None = None,
    announce: Callable[[str], None] = print,
) -> None:
    """Run the app until interrupted; ``announce`` says where first. ``run`` is
    ``uvicorn.run`` unless given (a test passes its own).

    Beyond loopback (``beyond_loopback``) the app answers only the names in
    ``allowed_hosts`` besides loopback ones, and annals is left out: annals refuses to be
    served open beyond loopback without its own login, and this app has none."""
    host = check_host(host, beyond_loopback=beyond_loopback)
    if allowed_hosts and _is_loopback(host):
        raise ValueError(
            "--allow-host is for --beyond-loopback with another --host; a proxy in front "
            "of a loopback bind should send Host: 127.0.0.1 (annals would otherwise be "
            "open to it without a login)"
        )
    if run is None:
        try:
            import uvicorn
        except ImportError as exc:
            raise ValueError(
                "crowsnest serve needs the local extra: pip install 'crowsnest[local]'"
            ) from exc
        run = uvicorn.run
    if app is None:
        here = _is_loopback(host)
        app = mk_app(
            annals=None if here else False,
            allowed_hosts=() if here else (host, *allowed_hosts),
        )
    announce(f"crowsnest: serving {address(host, port)} (Ctrl-C stops it)")
    run(app, host=host, port=port, log_level="warning")
