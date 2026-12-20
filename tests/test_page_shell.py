"""The published shell is installable (#651): manifest, icons, and a shell-only service worker.

The shell (``crowsnest/data/page_shell``) is copied as static files by the deployment, so
its manifest and icons are files kept beside it, made by :func:`local_app.shell_assets`;
the first test fails when they drift. The service worker runs in ``node`` against a stub
of the browser when node is on ``PATH``, and the test skips otherwise.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path

import pytest

from crowsnest.local_app import SHELL_BASE, shell_assets

SHELL = Path(str(files("crowsnest") / "data" / "page_shell"))
NODE = shutil.which("node")


def test_the_manifest_and_icons_beside_the_shell_are_the_ones_the_package_makes():
    for name, data in shell_assets().items():
        assert (SHELL / name).read_bytes() == data, (
            f"{name} drifted: run crowsnest.local_app.write_shell_assets()"
        )
    found = json.loads((SHELL / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert found["start_url"] == found["scope"] == SHELL_BASE
    assert {i["src"] for i in found["icons"]} == {
        f"{SHELL_BASE}{n}" for n in ("icon-192.png", "icon-512.png", "icon.svg")
    }


@pytest.mark.parametrize("page", ["index.html", "all/index.html"])
def test_each_shell_page_links_the_manifest_and_registers_the_worker(page):
    text = (SHELL / page).read_text(encoding="utf-8")
    assert f'<link rel="manifest" href="{SHELL_BASE}manifest.webmanifest">' in text
    assert f'<link rel="apple-touch-icon" href="{SHELL_BASE}icon-192.png">' in text
    assert f'register("{SHELL_BASE}sw.js", {{ scope: "{SHELL_BASE}" }})' in text


#: A stub of what a service worker sees, then three fetches and a failed network. Prints
#: one JSON object: which requests the worker answered, and with what.
HARNESS = r"""
const handlers = {};
const stores = new Map();
let online = true;
let served = 0;
globalThis.self = {
  registration: { scope: "https://h.test/crowsnest/" },
  addEventListener: (type, fn) => { handlers[type] = fn; },
  skipWaiting: async () => {},
  clients: { claim: async () => {} },
};
globalThis.caches = {
  open: async (name) => {
    if (!stores.has(name)) stores.set(name, new Map());
    const m = stores.get(name);
    return {
      put: async (url, res) => { m.set(String(url), await res.text()); },
      match: async (url) => (m.has(String(url)) ? new Response(m.get(String(url))) : undefined),
    };
  },
  keys: async () => [...stores.keys()],
  delete: async (name) => stores.delete(name),
};
globalThis.fetch = async (input) => {
  if (!online) throw new TypeError("offline");
  served += 1;
  const url = typeof input === "string" ? input : input.url;
  const res = new Response("v" + served + " " + url, { status: 200 });
  Object.defineProperty(res, "type", { value: "basic" });
  return res;
};
require(process.argv[2]);

async function ask(url) {
  let answer = null;
  const event = {
    request: new Request(url),
    respondWith: (p) => { answer = p; },
  };
  handlers.fetch(event);
  if (!answer) return null;
  const res = await answer;
  return res.type === "error" ? "error" : await res.text();
}

(async () => {
  let done;
  handlers.install({ waitUntil: (p) => { done = p; } });
  await done;
  const out = {};
  out.api = await ask("https://h.test/api/crowsnest/page");
  out.labs = await ask("https://h.test/crowsnest/labs/");
  out.shellOnline = await ask("https://h.test/crowsnest/all/?x=1");
  online = false;
  out.shellOffline = await ask("https://h.test/crowsnest/all/");
  out.apiOffline = await ask("https://h.test/api/crowsnest/hosts");
  out.kept = [...stores.get("crowsnest-shell-v1").keys()].sort();
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.skipif(NODE is None, reason="no node on PATH to run the worker")
def test_the_worker_keeps_the_shell_and_never_answers_for_a_page(tmp_path):
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    done = subprocess.run(
        [NODE, str(harness), str(SHELL / "sw.js")],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    out = json.loads(done.stdout)
    assert out["api"] is None and out["apiOffline"] is None  # private: the network's
    assert out["labs"] is None  # not one of the shell's files
    assert out["shellOnline"].endswith("https://h.test/crowsnest/all/?x=1")
    assert out["shellOffline"] == out["shellOnline"]  # the copy the network last gave
    assert out["kept"] == sorted(
        f"https://h.test/crowsnest/{p}"
        for p in (
            "",
            "all/",
            "manifest.webmanifest",
            "icon-192.png",
            "icon-512.png",
            "icon.svg",
        )
    )
    assert not any("/api/" in url for url in out["kept"])


@pytest.mark.skipif(NODE is None, reason="no node on PATH to check the worker")
def test_the_worker_is_valid_javascript():
    subprocess.run([NODE, "--check", str(SHELL / "sw.js")], check=True, timeout=60)
