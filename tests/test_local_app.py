"""The local app (#582): its routes, manifest and icons, and its loopback-only bind."""

import struct

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from crowsnest import local_app
from crowsnest.__main__ import main

LOCAL = "http://127.0.0.1:8765"
PAGE = "<!doctype html><html><head><title>{}</title></head><body>{}</body></html>"


def stub_annals():
    """Like annals' own app: its routes carry its base path."""
    app = FastAPI()

    @app.get("/annals/")
    def home():
        return PlainTextResponse("annals home")

    @app.get("/annals/d/{doc}")
    def doc(doc: str):
        return PlainTextResponse(f"annals doc {doc}")

    return app


def at_once(work):
    work()


def client(**kw):
    kw.setdefault("relations", lambda: PAGE.format("relations", "the map"))
    kw.setdefault("loops", lambda: PAGE.format("loops", "the loops"))
    kw.setdefault("annals", stub_annals())
    kw.setdefault("start", at_once)
    return TestClient(local_app.mk_app(**kw), base_url=LOCAL)


def test_each_route_serves_its_tool_s_page_with_the_manifest_in_its_head():
    c = client()
    root = c.get("/")
    assert root.status_code == 200 and "the map" in root.text
    head = root.text[: root.text.index("</head>")]
    assert '<link rel="manifest" href="/manifest.webmanifest">' in head
    loops = c.get("/loops/")
    assert "the loops" in loops.text and 'rel="manifest"' in loops.text
    assert c.get("/annals/").text == "annals home"
    assert c.get("/annals/d/x1").text == "annals doc x1"  # mounted, not copied


def test_the_manifest_and_its_icons_make_it_installable():
    c = client()
    got = c.get("/manifest.webmanifest")
    assert got.headers["content-type"].startswith("application/manifest+json")
    doc = got.json()
    assert doc["start_url"] == "/" and doc["display"] == "standalone"
    for icon in doc["icons"]:
        served = c.get(icon["src"])
        assert served.status_code == 200
        assert served.headers["content-type"] == icon["type"]
        if icon["type"] == "image/png":
            body = served.content
            assert body[:8] == local_app.PNG_SIGNATURE
            width, height = struct.unpack(">II", body[16:24])
            assert f"{width}x{height}" == icon["sizes"]


def test_pages_are_made_per_request_and_loops_are_kept_a_while():
    made = {"relations": 0, "loops": 0}
    now = [0.0]

    def relations():
        made["relations"] += 1
        return PAGE.format("r", f"made {made['relations']}")

    def loops():
        made["loops"] += 1
        return PAGE.format("l", f"made {made['loops']}")

    c = client(relations=relations, loops=loops, loops_cache_s=60, clock=lambda: now[0])
    assert "made 1" in c.get("/").text and "made 2" in c.get("/").text  # live
    assert "made 1" in c.get("/loops/").text
    now[0] = 59
    assert "made 1" in c.get("/loops/").text  # kept: it asks GitHub
    now[0] = 61
    assert "made 2" in c.get("/loops/").text


def test_a_page_that_fails_or_a_tool_not_installed_answers_its_route_alone():
    def broken():
        raise RuntimeError("gh is not signed in")

    def absent():
        raise ImportError("No module named 'openloops'")

    c = client(relations=broken, loops=absent, annals=False)
    root = c.get("/")
    assert root.status_code == 500 and "gh is not signed in" in root.text
    loops = c.get("/loops/")
    assert loops.status_code == 503 and "pip install openloops" in loops.text
    annals = c.get("/annals/")
    assert annals.status_code == 503 and "pip install annals" in annals.text
    assert c.get("/manifest.webmanifest").status_code == 200  # the rest still serves


def test_a_page_s_error_is_escaped():
    def broken():
        raise RuntimeError("<script>x</script>")

    got = client(relations=broken).get("/")
    assert "<script>x" not in got.text and "&lt;script&gt;x" in got.text


def test_it_binds_to_loopback_by_default_and_refuses_another_address_unless_meant():
    ran, said = [], []

    def run(app, **kw):
        ran.append(kw)

    local_app.serve(app=FastAPI(), run=run, announce=said.append)
    assert ran[-1]["host"] == "127.0.0.1" and said == [
        "crowsnest: serving http://127.0.0.1:8765/ (Ctrl-C stops it)"
    ]
    for host in ("0.0.0.0", "192.168.1.5", "example.org", "::"):
        with pytest.raises(ValueError, match="loopback only"):
            local_app.serve(host=host, app=FastAPI(), run=run, announce=said.append)
    assert len(ran) == 1
    for host in ("127.0.0.2", "LOCALHOST", "[::1]", "::ffff:127.0.0.1"):
        assert local_app.check_host(host) == host


def test_beyond_loopback_answers_only_named_hosts_and_leaves_annals_out():
    ran = []
    local_app.serve(
        host="0.0.0.0",
        beyond_loopback=True,
        allowed_hosts=("box.lan",),
        run=lambda app, **kw: ran.append(app),
        announce=lambda line: None,
    )
    c = TestClient(ran[0], base_url="http://box.lan:8765")
    annals = c.get("/annals/")
    assert annals.status_code == 503 and "own login" in annals.text
    other = TestClient(ran[0], base_url="http://elsewhere.example:8765")
    assert other.get("/manifest.webmanifest").status_code == 400


def test_a_page_elsewhere_that_points_its_name_here_is_refused():
    """Review of #582: DNS rebinding would read the sessions' words, and write annals."""
    c = client()
    for host in ("rebind.attacker.example:8765", "127.0.0.1.attacker.example", ""):
        for path in ("/", "/loops/", "/annals/", "/manifest.webmanifest"):
            got = c.get(path, headers={"host": host})
            assert got.status_code == 400, (host, path)
    for host in ("127.0.0.1:8765", "localhost:8765", "[::1]:8765", "LOCALHOST"):
        assert c.get("/", headers={"host": host}).status_code == 200, host


def test_every_answer_of_its_own_is_kept_off_disk_and_out_of_frames():
    c = client()
    for path in ("/", "/loops/", "/icon-192.png", "/manifest.webmanifest"):
        got = c.get(path)
        assert got.headers["cache-control"] == "no-store", path
        assert got.headers["x-frame-options"] == "DENY", path
        assert "frame-ancestors 'none'" in got.headers["content-security-policy"]
    own = (
        "/",
        "/loops/",
        "/loops",
        "/manifest.webmanifest",
        "/icon.svg",
        "/icon-192.png",
    )
    for path in own:
        assert c.head(path, follow_redirects=False).status_code in (200, 307), path


def test_annals_answers_keep_annals_own_headers():
    """#582 review 2: a raw document's sandbox replaced by ours ran its scripts unsandboxed
    in this origin, and annals' viewer could no longer frame it."""
    app = stub_annals()
    sandbox = "sandbox allow-scripts; default-src 'none'"

    @app.get("/annals/api/raw/{doc}/index.html")
    def raw(doc: str):
        return PlainTextResponse(
            "<p>doc</p>", headers={"Content-Security-Policy": sandbox}
        )

    got = client(annals=app).get("/annals/api/raw/d1/index.html")
    assert got.headers["content-security-policy"] == sandbox
    assert "x-frame-options" not in got.headers
    off = client(annals=False).get("/annals/")  # annals left out: the page is ours
    assert off.headers["x-frame-options"] == "DENY"


def test_a_host_that_holds_a_path_is_no_host_and_moves_no_header_rule():
    """#600: Starlette builds ``request.url`` from the Host, so ``Host: 127.0.0.1:P?``
    once put this app's headers on an annals raw file, and ``Host: 127.0.0.1:P/annals``
    took them off ``/``. Such a Host is refused, and the rule reads the request's path."""
    c = client()
    for host in (
        "127.0.0.1:8765?",
        "127.0.0.1:8765/annals",
        "u@localhost",
        "localhost#x",
        # a loopback name with a port, then `#` or `@`: only the path rule refuses these
        "localhost:8765#x",
        "localhost:8765@x",
        "[::1]#x",
    ):
        for path in ("/", "/annals/d/1"):  # a refusal is ours, under annals' path too
            got = c.get(path, headers={"host": host})
            assert got.status_code == 400, (host, path)
            assert got.headers["x-frame-options"] == "DENY", (host, path)
    assert c.get("/annalsx").headers["x-frame-options"] == "DENY"  # not annals'
    assert "x-frame-options" not in c.get("/annals/").headers


def test_a_given_up_run_that_started_after_the_kept_page_s_run_is_kept():
    """#600: run 1 made the kept page; run 2 is given up for run 3, then finishes first
    with a page fresher than the kept one, which is no longer thrown away."""
    pending, now, pages = [], [0.0], iter(["page1", "page3"])
    c = client(
        loops=lambda: PAGE.format("l", next(pages)),
        start=pending.append,
        loops_wait_s=0,
        loops_cache_s=10,
        clock=lambda: now[0],
    )
    c.get("/loops/")
    pending.pop()()  # run 1 makes page1
    now[0] = 20  # stale: run 2 starts
    c.get("/loops/")
    run2 = pending.pop()
    now[0] = 20 + local_app.MAKE_DEADLINE_S + 1
    c.get("/loops/")  # run 2 given up, run 3 started
    assert len(pending) == 1
    run2()  # finishes with page3, fresher than page1
    assert "page3" in c.get("/loops/").text


def test_hung_runs_are_capped_across_successes():
    """#600: a hang, then a success, then a hang no longer leaks a thread each cycle:
    given-up runs still running count until they end, up to ``MAX_HUNG``; below it, two
    runs that hang for good do not freeze the page (#606 review)."""
    pending, now = [], [0.0]
    c = client(
        loops=lambda: PAGE.format("l", "x"),
        start=pending.append,
        loops_wait_s=0,
        loops_cache_s=1,
        clock=lambda: now[0],
    )
    deadline = local_app.MAKE_DEADLINE_S
    assert local_app.MAX_HUNG >= 2  # one hung run must not freeze the page (#606 review)
    c.get("/loops/")  # run 1, which hangs for good
    for k in range(local_app.MAX_HUNG):
        now[0] += deadline + 1
        c.get("/loops/")  # the running try is given up, a new one starts
        pending[-1]()  # and succeeds
        now[0] += 2  # stale again: the next try starts and hangs for good
        c.get("/loops/")
        assert len(pending) == 2 * k + 3, k  # each cycle still starts a try
    now[0] += deadline + 1
    started = len(pending)
    c.get("/loops/")  # MAX_HUNG tries hang: no new thread
    assert len(pending) == started
    pending[0]()  # one ends at last
    c.get("/loops/")
    assert len(pending) == started + 1


def test_allow_host_needs_a_bind_beyond_loopback():
    with pytest.raises(ValueError, match="allow-host"):
        local_app.serve(
            allowed_hosts=("proxy.example",),
            app=FastAPI(),
            run=lambda app, **kw: None,
            announce=lambda line: None,
        )


def test_the_cli_goes_through_the_one_serve_path(monkeypatch, capsys):
    import sys
    import types

    served = []
    fake = types.SimpleNamespace(run=lambda app, **kw: served.append(kw))
    monkeypatch.setitem(sys.modules, "uvicorn", fake)
    monkeypatch.setattr(local_app, "mk_app", lambda **kw: FastAPI())
    with pytest.raises(SystemExit) as stopped:
        main(["serve", "--host", "0.0.0.0"])
    assert stopped.value.code != 0 and not served
    assert "loopback only" in capsys.readouterr().err
    main(["serve", "--port", "9001"])
    assert served == [{"host": "127.0.0.1", "port": 9001, "log_level": "warning"}]
    assert "http://127.0.0.1:9001/" in capsys.readouterr().out


def test_a_slow_page_never_holds_a_request_a_stale_copy_is_served_meanwhile():
    """#582's open question: the dashboard took 56 s to make, per request."""
    import time

    pending, now, made = [], [0.0], []

    def loops():
        made.append(1)
        return PAGE.format("l", f"made {len(made)}")

    c = client(loops=loops, start=pending.append, loops_wait_s=5, clock=lambda: now[0])
    asked = time.monotonic()
    first = c.get("/loops/")
    assert first.status_code == 202 and 'http-equiv="refresh"' in first.text
    assert len(pending) == 1
    pending.pop()()
    assert "made 1" in c.get("/loops/").text
    now[0] = 61
    asked = time.monotonic()
    stale = c.get("/loops/")
    assert "made 1" in stale.text and time.monotonic() - asked < 1  # not the 5 s wait
    c.get("/loops/")
    assert len(pending) == 1  # one at a time
    pending.pop()()
    assert "made 2" in c.get("/loops/").text


def test_a_make_that_hangs_is_given_up_for_a_new_try():
    pending, now = [], [0.0]
    c = client(
        loops=lambda: PAGE.format("l", "x"),
        start=pending.append,
        loops_wait_s=0,
        clock=lambda: now[0],
    )
    c.get("/loops/")
    now[0] = local_app.MAKE_DEADLINE_S - 1
    c.get("/loops/")
    assert len(pending) == 1  # still waiting on the first
    now[0] = local_app.MAKE_DEADLINE_S + 1
    c.get("/loops/")
    assert len(pending) == 2  # the first is given up
    pending[0]()  # a late answer is still a page while there is none
    got = c.get("/loops/")
    assert got.status_code == 200 and "<title>l</title>" in got.text  # not "being made"


def test_a_given_up_run_never_puts_an_older_page_back():
    pending, now, pages = [], [0.0], iter(["page1", "page2"])
    c = client(
        loops=lambda: PAGE.format("l", next(pages)),
        start=pending.append,
        loops_wait_s=0,
        clock=lambda: now[0],
    )
    c.get("/loops/")  # run 1 hangs
    now[0] = local_app.MAKE_DEADLINE_S + 1
    c.get("/loops/")  # run 2 starts beside it
    run1, run2 = pending
    run2()  # makes page1 (the first page made)
    run1()  # the given-up run finishes later, with page2
    assert "page1" in c.get("/loops/").text


def test_a_slow_page_that_fails_says_so_once_and_is_tried_again():
    pending = []

    def loops():
        raise RuntimeError("gh: not signed in")

    c = client(loops=loops, start=pending.append, loops_wait_s=0)
    c.get("/loops/")
    pending.pop()()
    failed = c.get("/loops/")
    assert failed.status_code == 500 and "not signed in" in failed.text
    assert c.get("/loops/").status_code == 202 and len(pending) == 1  # tried again


def test_a_failure_made_at_once_is_told_at_once():
    import time

    def loops():
        raise SystemExit(3)

    c = client(loops=loops, loops_wait_s=5)  # made in the request's own thread
    asked = time.monotonic()
    got = c.get("/loops/")
    assert got.status_code == 500 and "SystemExit" in got.text
    assert time.monotonic() - asked < 1


def test_the_real_annals_app_mounts_without_a_redirect_loop(tmp_path):
    api = pytest.importorskip("annals.api")
    app = api.mk_app(data_dir=tmp_path, base_path="/annals", links=[])
    c = client(annals=app)
    got = c.get("/annals/")
    # annals' own, kept: this app's pages say DENY
    assert got.headers["x-frame-options"] == "SAMEORIGIN"
    assert c.get("/").headers["x-frame-options"] == "DENY"
    assert got.status_code == 200 and "<html" in got.text.lower()
    assert c.get("/annals", follow_redirects=False).headers["location"] == "/annals/"
    assert "the map" in c.get("/").text  # this app's root, not annals' redirect
