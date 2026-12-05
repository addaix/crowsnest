# The crow's nest shell

`index.html` (the app's opening page: the map) and `all/index.html` (every session, one tab per machine) are the static shell that tw_platform serves at `/crowsnest/`. They render nothing of their own: they fetch what `crowsnest.page_server.mk_app` serves from `/api/crowsnest/`. This folder is their source of truth; the deployment keeps a copy in `apps/crowsnest/frontend/` (refresh it with `rsync -a --delete --exclude README.md crowsnest/data/page_shell/ <tw_platform>/apps/crowsnest/frontend/`).
