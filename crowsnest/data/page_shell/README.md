# The crow's nest shell

`index.html` (the app's opening page: the map) and `all/index.html` (every session, one tab per machine) are the static shell that tw_platform serves at `/crowsnest/`. They render nothing of their own: they fetch what `crowsnest.page_server.mk_app` serves from `/api/crowsnest/`. This folder is their source of truth; the deployment keeps a copy in `apps/crowsnest/frontend/` (refresh it with `rsync -a --delete --exclude README.md crowsnest/data/page_shell/ <tw_platform>/apps/crowsnest/frontend/`).

The shell is installable as an app (#651): `manifest.webmanifest` and the icons beside it are made by `crowsnest.local_app.shell_assets()` (rewrite them with `write_shell_assets()`; a test fails when they drift), and `sw.js` is a service worker that keeps the shell's own files so it opens without a network. It never keeps anything under `/api/crowsnest/`: the pages are private and change every minute.
