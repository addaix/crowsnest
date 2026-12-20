// The crow's nest shell's service worker (#651). It makes the shell installable and lets
// it open with no network: it keeps the shell's own files and nothing else. The pages,
// maps and documents under /api/crowsnest/ are private and change every minute, so it
// never answers for them: those requests go to the network untouched, and the shell says
// when it cannot reach them ("offline: showing the last page loaded").
//
// Registered from the shell's pages as /crowsnest/sw.js with scope /crowsnest/.
const CACHE = "crowsnest-shell-v1";
const SHELL = [
  "./",
  "./all/",
  "./manifest.webmanifest",
  "./icon-192.png",
  "./icon-512.png",
  "./icon.svg",
];

function shellUrl(path) {
  return new URL(path, self.registration.scope).href;
}

// A copy is kept only of a file the shell's own origin served as it is: never a sign-in
// page that a redirect put in its place, never an error.
function keepable(response) {
  return response && response.ok && !response.redirected && response.type === "basic";
}

async function keep(cache, url, response) {
  if (keepable(response)) await cache.put(url, response.clone());
  return response;
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE);
      await Promise.all(
        SHELL.map(async (path) => {
          const url = shellUrl(path);
          try {
            await keep(cache, url, await fetch(url, { cache: "no-cache" }));
          } catch (e) {
            // Offline while installing: that file is kept the next time it is fetched.
          }
        }),
      );
      await self.skipWaiting();
    })(),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(
        names
          .filter((name) => name.startsWith("crowsnest-shell-") && name !== CACHE)
          .map((name) => caches.delete(name)),
      );
      await self.clients.claim();
    })(),
  );
});

// The network first, so a new shell shows at once; the kept copy only when the network
// fails. Anything that is not one of the shell's files is not answered here at all.
self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  url.search = "";
  url.hash = "";
  const key = url.href;
  if (!SHELL.some((path) => shellUrl(path) === key)) return;
  event.respondWith(
    (async () => {
      const cache = await caches.open(CACHE);
      try {
        return await keep(cache, key, await fetch(request));
      } catch (e) {
        return (await cache.match(key)) || Response.error();
      }
    })(),
  );
});
