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
import math
import struct
import threading
import time
import zlib
from collections.abc import Callable
from functools import cache

DFLT_HOST = "127.0.0.1"
DFLT_PORT = 8765
#: How long the openloops dashboard is kept: it asks GitHub, and a reload should not.
LOOPS_CACHE_S = 60.0
#: How long a first visit waits for it before being told it is on its way.
LOOPS_FIRST_WAIT_S = 5.0
#: How often a page that is being made reloads itself.
MAKING_RELOAD_S = 10
APP_NAME = "crow's nest"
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
    if host == "localhost" or _is_loopback(host) or beyond_loopback:
        return host
    raise ValueError(
        f"crowsnest serve listens on loopback only: {host!r} would let others on the "
        "network read your sessions' pages, and nothing here asks who they are. "
        "Pass --beyond-loopback to mean it."
    )


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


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


def manifest(*, name: str = APP_NAME) -> dict:
    """The web-app manifest: what "Install as app" reads.

    >>> [i["sizes"] for i in manifest()["icons"]]
    ['192x192', '512x512', 'any']
    """
    icons = [
        {"src": f"/icon-{s}.png", "sizes": f"{s}x{s}", "type": "image/png"}
        for s in ICON_SIZES
    ]
    icons.append({"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"})
    return {
        "name": name,
        "short_name": name,
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": _hex(_FIELD),
        "theme_color": _hex(_FIELD),
        "icons": icons,
    }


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


def _in_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True, name="crowsnest-serve-page").start()


def _kept(
    make: Callable[[], str],
    *,
    seconds: float,
    clock: Callable[[], float],
    wait_s: float,
    start: Callable[[Callable[[], None]], None] = _in_thread,
) -> Callable[[], str | None]:
    """``make``'s page, kept ``seconds``, and never a long wait (#582: the openloops
    dashboard took 56 s to make). Past ``seconds`` the kept page is still served while
    ``start`` makes a fresh one, one at a time. With no page yet a request waits up to
    ``wait_s`` for the first, then gets ``None`` (its route says the page is being made).
    A failure with no page to show is raised to the request that finds it, once; with a
    page, the page stays and the next request past ``seconds`` tries again."""
    lock = threading.RLock()
    state: dict = {"page": None, "at": None, "error": None, "making": None}

    def refresh(done: threading.Event) -> None:
        try:
            page = make()
        except Exception as exc:  # noqa: BLE001 -- shown to the next request
            with lock:
                state["error"] = exc
        else:
            with lock:
                state.update(page=page, at=clock(), error=None)
        finally:
            with lock:
                state["making"] = None
            done.set()

    def making() -> threading.Event:
        if state["making"] is None:
            done = state["making"] = threading.Event()
            start(lambda: refresh(done))
        return state["making"] or threading.Event()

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
):
    """The local app (#582). ``relations`` and ``loops`` are ``() -> html`` (defaults:
    :func:`dflt_relations`, :func:`dflt_loops`); ``annals`` is an ASGI app to mount at
    ``/annals`` (default :func:`dflt_annals`; ``False``: none). A renderer that raises
    answers its route with a 500 page naming the error, never a crash of the app."""
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

    app = FastAPI(title=name, docs_url=None, redoc_url=None, openapi_url=None)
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

    @app.get("/", response_class=HTMLResponse)
    def relations_route():
        return page_of(make_relations, "relations", "crowsnest")

    @app.get("/loops", include_in_schema=False)
    def loops_bare():
        return RedirectResponse("/loops/")

    @app.get("/loops/", response_class=HTMLResponse)
    def loops_route():
        return page_of(make_loops, "open loops", "openloops")

    @app.get("/manifest.webmanifest")
    def manifest_route():
        return JSONResponse(manifest(name=name), media_type="application/manifest+json")

    @app.get("/icon.svg")
    def svg_route():
        return Response(svg_icon(), media_type="image/svg+xml")

    for size in ICON_SIZES:

        def png_route(size: int = size):
            return Response(png_icon(size), media_type="image/png")

        app.add_api_route(f"/icon-{size}.png", png_route, methods=["GET"])

    mounted = dflt_annals() if annals is None else annals or None
    if mounted is None:

        @app.get("/annals/", response_class=HTMLResponse)
        def annals_missing():
            return HTMLResponse(missing_page("annals", extra="annals"), 503)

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
    app=None,
    run: Callable | None = None,
) -> None:
    """Run the app until interrupted. ``run`` is ``uvicorn.run`` unless given (a test
    passes its own)."""
    host = check_host(host, beyond_loopback=beyond_loopback)
    if run is None:
        try:
            import uvicorn
        except ImportError as exc:
            raise ValueError(
                "crowsnest serve needs the local extra: pip install 'crowsnest[local]'"
            ) from exc
        run = uvicorn.run
    run(app or mk_app(), host=host, port=port, log_level="warning")
